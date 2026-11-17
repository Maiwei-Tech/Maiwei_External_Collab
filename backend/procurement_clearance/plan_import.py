"""Optional purchase plan exports supplement missing creator evidence only."""
import copy
import hashlib
import uuid
from datetime import datetime
from collections import defaultdict
from sqlalchemy import select
from procurement_clearance import records, service, source, storage, workflow as w
from procurement_clearance.models import ClearanceConversion as Conversion, ClearanceReview as Review


def read_plans(content, targets):
    if any(not r.get("仓库") for r in targets):
        raise service.ConversionError("历史库存明细缺少仓库来源，请新建批次后使用采购计划补充")
    wanted = defaultdict(set)
    for row in targets:
        wanted[row["SKU"].casefold()].add(row["仓库"])
    target_names = defaultdict(set)
    for r in targets:
        target_names[(r["SKU"].casefold(), str(r["品名"]).strip())].add(r["仓库"])
    candidates = defaultdict(list)
    count = 0
    wb = service.workbook(content)
    try:
        for sheet in wb:
            sheet.reset_dimensions()
            columns = None
            for index, cells in enumerate(sheet.iter_rows(), 1):
                if columns is None:
                    headers = {service.normalized(c.value): i for i, c in enumerate(cells)}
                    time = next((k for k in ("创建时间", "时间", "计划创建时间") if k in headers), None)
                    if all(k in headers for k in ("sku", "品名", "创建人")) and time:
                        columns = headers
                        columns["时间"] = headers[time]
                    elif index >= 20:
                        break
                    continue
                count += 1
                if count > service.MAX_ROWS:
                    raise service.ConversionError("采购计划表超过15万行，请拆分")
                def value(key):
                    i = columns.get(key)
                    return cells[i].value if i is not None and i < len(cells) else None
                sku_cell = cells[columns["sku"]]
                sku = service.sku_value(sku_cell.value, sku_cell.number_format).casefold()
                if sku not in wanted:
                    continue
                if str(value("计划状态") or "").strip() in {"已作废", "已驳回", "已取消", "作废", "驳回"}:
                    continue
                creator, name = str(value("创建人") or "").strip(), str(value("品名") or "").strip()
                raw = value("时间")
                try:
                    at = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw).strip().replace("/", "-"))
                    if at.tzinfo:
                        raise ValueError()
                except (ValueError, TypeError):
                    raise service.ConversionError(f"{sheet.title}第{index}行创建时间无效") from None
                if not creator or not name:
                    raise service.ConversionError(f"{sheet.title}第{index}行缺少创建人或品名")
                if (sku, name) not in target_names:
                    continue
                remark = str(value("批次备注") or "") + "；" + str(value("商品备注") or "")
                people = source.remark_people(remark) if creator == "超级管理员" else [creator]
                candidates[(sku, name)].append(dict(create_time=at, creator_real_name=creator,
                    group_people=people, group_basis="上传采购计划表（跨仓最新）", warehouse_name=str(value("仓库") or "").strip(), plan_sn=str(value("计划编号") or ""),
                    plan_remark=remark, remark=""))
        if not any(candidates.values()) and count == 0:
            raise service.ConversionError("未识别到包含SKU、品名、创建人、创建时间的表头（前20行）")
    finally:
        wb.close()
    result = {}
    for key, plans in candidates.items():
        latest = max(p["create_time"] for p in plans)
        newest = [p for p in plans if p["create_time"] == latest]
        if len({tuple(p["group_people"]) for p in newest}) == 1:
            for warehouse in target_names[key]:
                result[(key[0], warehouse)] = newest[0]
    return result, count


def apply(uid, run_id, name, content):
    with records.SessionLocal() as db:
        run = records.own(db, uid, run_id)
        if run.summary.get("journeyStep", 2 if run.status == "succeeded" else 1) != 2:
            w.fail("请返回第二步后上传采购计划补充表")
        reviews = db.query(Review).filter_by(conversion_id=run_id, owner_id=uid).all()
        if len(reviews) != 4:
            w.fail("请先打开第二步初始化结果文件")
        versions = {r.file_key: r.version for r in reviews}
        targets = [copy.deepcopy(row) for r in reviews for rows in r.payload["sheets"].values() for row in rows]
    plans, count = read_plans(content, targets)
    identities = source.resolve_identities({r["SKU"] for r in targets}, plans) if plans else {}
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == run_id, Conversion.user_id == uid).with_for_update()).scalar_one()
        if run.summary.get("journeyStep", 2 if run.status == "succeeded" else 1) != 2:
            w.fail("处理进度已变化，请刷新后重试")
        reviews = db.execute(select(Review).where(Review.conversion_id == run_id, Review.owner_id == uid).order_by(Review.file_key).with_for_update()).scalars().all()
        matched = 0
        for review in reviews:
            if review.version != versions.get(review.file_key) or review.status in {"assigned", "finalized"}:
                w.fail("明细已变化或已分配，请刷新后重试")
            payload = copy.deepcopy(review.payload)
            changed = False
            for rows in payload["sheets"].values():
                for row in rows:
                    if row.get("planCreator") and row.get("组别"):
                        continue
                    key = (row["SKU"].casefold(), row["仓库"])
                    if key not in plans:
                        continue
                    plan = identities.get(key[0], {}).get("plans", {}).get(key[1], {})
                    if not plan or (row.get("planCreator") and row["planCreator"] != plan.get("creator_real_name")):
                        continue
                    before = copy.deepcopy(row)
                    if not row.get("planCreator"):
                        for field, value in {"planCreator": plan.get("creator_real_name", ""), "planSn": plan.get("plan_sn", ""),
                            "planSource": plan.get("plan_source", "上传采购计划表"), "planQueriedAt": plan.get("queried_at", records.now().isoformat()),
                            "planLookupError": "",
                            "planLookup": identities.get(key[0], {}).get("planLookup", {"status": "uploaded", "source": "上传采购计划表"}),
                            "planCreatedAt": str(plan.get("create_time", "")), "groupPeople": plan.get("group_people", []),
                            "groupBasis": plan.get("group_basis", ""), "planRemark": plan.get("plan_remark", "")}.items():
                            row[field] = value
                    if not row.get("组别"):
                        row["组别"] = plan.get("team", "")
                    from procurement_clearance.owner_routing import VERSION
                    if payload.get('assignmentRule') == VERSION:
                        routing = identities.get(key[0], {}).get('ownerRouting', {}).get(key[1], {})
                        row.update(routing)
                        if routing.get('resolvedGroup'): row['组别'] = routing['resolvedGroup']
                    if row != before:
                        matched += 1
                        changed = True
            if changed:
                review.status = "review"
                w.audit(payload, uid, "上传采购计划补充表，补充缺失的创建人/组别；需重新核对")
                w.touch(review, payload)
        key = str(uuid.uuid4())
        folder = storage.directory(uid, run_id) / "purchase-plans"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (key + ".xlsx")
        meta = {"id": key, "name": name.replace("\\", "/").split("/")[-1][:255], "rows": count,
                "matchedRows": matched, "sha256": hashlib.sha256(content).hexdigest(), "uploadedAt": records.now().isoformat()}
        try:
            path.write_bytes(content)
            run.summary = {**run.summary, "purchasePlanUpload": meta, "purchasePlanUploads": [*run.summary.get("purchasePlanUploads", []), meta]}
            db.commit()
        except Exception:
            path.unlink(missing_ok=True)
            raise
    return {"matchedRows": matched, "rows": count, "name": meta["name"]}
