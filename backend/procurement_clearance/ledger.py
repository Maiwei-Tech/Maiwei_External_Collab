"""Shared row ledger. Operations never receives other assignees' rows or files."""
import io
from datetime import date
from fastapi import HTTPException
from sqlalchemy import exists, or_
import openpyxl
from auth.models import User
from procurement_clearance import records, workflow, service
from procurement_clearance.models import ClearanceConversion as Conversion, ClearanceReview as Review, ClearanceAssignment as Assignment
from procurement_clearance.visibility import can_view_all
from procurement_clearance.role_metrics import quantity_total


WAREHOUSE_MENU = "clearance_warehouse"


def warehouse_access(user, db):
    from portal.router import get_user_visible_menu_keys
    return bool(user.is_active and (can_view_all(user) or WAREHOUSE_MENU in get_user_visible_menu_keys(user, db)))


def batches(user, page=1, size=20, approved_only=False):
    with records.SessionLocal() as db:
        query = db.query(Conversion).filter(Conversion.status == "succeeded")
        if not can_view_all(user):
            mine = exists().where(Assignment.conversion_id == Conversion.id, Assignment.user_id == user.id)
            allowed = [Conversion.user_id == user.id, mine]
            if warehouse_access(user, db):
                allowed.append(Conversion.summary["approvals"]["extension"]["remoteStatus"].as_string() == "APPROVED")
            query = query.filter(or_(*allowed))
        if approved_only:
            query = query.filter(Conversion.summary["approvals"]["extension"]["remoteStatus"].as_string() == "APPROVED")
        total = query.count()
        rows = query.order_by(Conversion.created_at.desc(), Conversion.id.desc()).offset((page-1)*size).limit(size).all()
        return {"total": total, "items": [{"id": r.id, "name": r.inventory_name,
            "createdAt": r.created_at.isoformat(), "owner": db.get(User, r.user_id).full_name if db.get(User, r.user_id) else "账号已移除"} for r in rows]}


def rows(user, rid, warehouse="", outcome="", page=1, size=20, export=False, approved_only=False, attention=''):
    if attention not in {'', 'expired', 'expiring', 'unset', 'valid'}:
        raise HTTPException(422, '留仓核对类型不支持')
    from procurement_clearance.retention import today
    reference = today()
    with records.SessionLocal() as db:
        run = db.get(Conversion, rid)
        if not run or run.status != "succeeded":
            raise HTTPException(404, "记录不存在")
        wide = can_view_all(user) or run.user_id == user.id
        warehouse_view = warehouse_access(user, db)
        tasks = db.query(Assignment).filter_by(conversion_id=rid).all()
        names = {p.id: p.full_name for p in db.query(User).filter(User.id.in_({t.user_id for t in tasks})).all()}
        mine = [t for t in tasks if t.user_id == user.id]
        if not wide and not warehouse_view and not mine:
            raise HTTPException(404, "记录不存在或无查看权限")
        summary = run.summary or {}
        approval = summary.get("approvals", {})
        result = []
        reviews = db.query(Review).filter_by(conversion_id=rid).all()
        if not reviews and wide:
            from types import SimpleNamespace
            from procurement_clearance import storage
            original = storage.load(run.user_id, rid)
            reviews = [SimpleNamespace(file_key=key, payload={"sheets": {
                sheet: [dict(row, rowId=f"{sheet}:{i}") for i, row in enumerate(values)]
                for sheet, values in sheets.items()}}) for key, sheets in original["groups"].items()]
        for review in reviews:
            scoped = [(t, {r["rowId"] for r in workflow.scoped_rows(t, review.payload)})
                      for t in tasks if t.file_key == review.file_key]
            own_ids = {identity for t, ids in scoped if t.user_id == user.id for identity in ids}
            visible = None if wide or warehouse_view else {r["rowId"] for t in mine if t.file_key == review.file_key
                                                         for r in workflow.scoped_rows(t, review.payload)}
            for sheet, values in review.payload["sheets"].items():
                for row in values:
                    if visible is not None and row["rowId"] not in visible:
                        continue
                    wh = row.get("仓库") or next((name for name, (key, platform) in service.WAREHOUSES.items()
                         if key == review.file_key and (key != "multi" or sheet.startswith(platform))), "")
                    if warehouse and wh != warehouse:
                        continue
                    plan = str(row.get("运营方案") or "").strip()
                    kind = "disposal" if service.is_disposal_plan(plan) else "extension"
                    state = approval.get(kind, {})
                    status = state.get("remoteStatus") or state.get("status") or "not_submitted"
                    
                    if not wide and warehouse_view and row["rowId"] not in own_ids and not (kind == "extension" and status == "APPROVED"):
                        continue
                    if approved_only and not (kind == "extension" and status == "APPROVED"):
                        continue
                    if outcome and outcome != kind:
                        continue
                    scope = [t for t, ids in scoped if row["rowId"] in ids]
                    period = state.get("extensionPeriod") or summary.get("extensionPeriod") or {}
                    identity = review.file_key + ":" + row["rowId"]
                    deadline = (period.get("overrides", {}).get(identity) or period.get("defaultDate")) if kind == "extension" else None
                    from procurement_clearance.plan_options import parse
                    choice = parse(plan)
                    if kind == "extension" and not deadline and choice["kind"] == "ship": deadline = choice["deadline"]
                    deadline_required = choice['kind'] == 'ship' or bool(period.get('defaultDate') or period.get('overrides', {}).get(identity))
                    retention = "未批准"
                    if kind == "extension" and status == "APPROVED":
                        retention = ("期限未设置" if deadline_required else "无指定截止日期") if not deadline else "已到期" if deadline < reference.isoformat() else "有效期内"
                    result.append({"id": identity, "fileKey": review.file_key, "rowId": row["rowId"],
                        "sku": row["SKU"], "name": row["品名"], "warehouse": wh, "group": row.get("组别", ""),
                        "sellerId": row.get("sellerId"), "fnsku": row.get("fnsku"),
                        "plan": plan, "outcome": kind if plan or status == "APPROVED" else "unfilled", "status": status,
                        "assignedNames": "、".join(dict.fromkeys(names[t.user_id] for t in scope if t.user_id in names)),
                        "stock": row["在仓库存"], "aged120": row["120天以上库存"],
                        "averageAge": row.get("averageAge"),
                        "deadline": deadline, "deadlineRequired": deadline_required, "retentionStatus": retention,
                        "approvalCode": state.get("instanceCode", ""), "lastSyncedAt": state.get("lastSyncedAt"),
                        "snapshotAt": summary.get("liveInventory", {}).get("queriedAt") or run.created_at.isoformat()})
        summary = dict(total=len(result), expired=0, expiring=0, unset=0, valid=0,
                       aged120=quantity_total(r['aged120'] for r in result))
        for row in result:
            row['attention'] = ''
            if row['outcome'] == 'extension' and row['status'] == 'APPROVED':
                if not row['deadline']:
                    if row["deadlineRequired"]: row['attention'] = 'unset'
                else:
                    try:
                        days = (date.fromisoformat(row['deadline']) - reference).days
                        row['daysRemaining'] = days
                        row['attention'] = 'expired' if days < 0 else 'expiring' if days <= 7 else 'valid'
                    except (TypeError, ValueError):
                        row['attention'] = 'unset'
                if row['attention']: summary[row['attention']] += 1
        if attention:
            result = [r for r in result if r['attention'] == attention]
        return {"total": len(result), "items": result if export else result[(page-1)*size:page*size],
                "summary": summary, "warehouseView": warehouse_view, "canEdit": run.user_id == user.id}


def export(user, rid, warehouse="", outcome="", approved_only=False, attention=''):
    data = rows(user, rid, warehouse, outcome, export=True, approved_only=approved_only, attention=attention)
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "库存处理台账"
    keys = ["sku", "name", "warehouse", "group", "assignedNames", "stock", "aged120", "plan", "status", "deadline", "retentionStatus", "approvalCode", "snapshotAt", "lastSyncedAt"]
    sheet.append(["SKU", "品名", "仓库", "组别", "运营填写人", "申请时在仓库存", "申请时120天以上库存", "运营方案", "审批状态", "延长截止日期", "期限状态", "审批编号", "库存快照时间", "审批更新时间"])
    for row in data["items"]:
        sheet.append([row.get(k) for k in keys])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def live(user, rid, ids):
    from procurement_clearance import live_inventory as lx
    available = {r["id"]: r for r in rows(user, rid, export=True)["items"]}
    if not ids or len(ids) > 100 or any(key not in available for key in ids):
        raise HTTPException(404, "刷新范围不存在或无查看权限")
    warehouses, cache, result = None, {}, {}
    for key in dict.fromkeys(ids):
        row = available[key]
        if row["sellerId"] is None:
            result[key] = {"status": "unknown", "reason": "旧快照未保存库存归属，请使用申请时数据；新批次通过领星取数后可刷新"}
            continue
        if warehouses is None:
            warehouses = lx.warehouse_ids()
        target = (warehouses[row["warehouse"]], row["sku"])
        if target not in cache:
            cache[target] = list(lx.inventory_rows(*target))
        matching = [r for r in cache[target] if str(r.get("seller_id") or "0") == row["sellerId"]
                    and str(r.get("fnsku") or "") == (row["fnsku"] or "")]
        values = [lx.normalize(r, row["warehouse"]) for r in matching]
        result[key] = {"status": "available", "stock": sum(r["可用量"] + r["可用锁定量"] for r in values),
            "available": sum(r["可用量"] for r in values),
            "averageAge": values[0]["平均库龄"] if len(values) == 1 else None,
            "ages": {band: sum(r[band] for r in values) for band in service.AGES},
            "aged120": sum(r[b] for r in values for b in service.AGES[-3:]),
            "queriedAt": records.now().isoformat()}
    still_visible = {r["id"] for r in rows(user, rid, export=True)["items"]}
    if not set(ids).issubset(still_visible):
        raise HTTPException(409, "分配或审批状态已变化，请刷新台账")
    return result
