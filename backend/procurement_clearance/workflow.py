"""Reviewed snapshots and operation plans. Lock the file before every mutation.

Original conversion artifacts remain immutable. Reviews and row plans are Portal
data; there are no writes to ERP/business source tables or approval submissions.
"""
import copy
import hashlib
import io
import math
import uuid
from collections import defaultdict, deque

from fastapi import HTTPException
from sqlalchemy import select

from auth.models import Department, User
from procurement_clearance import records, service, storage
from procurement_clearance.models import ClearanceReview as Review, ClearanceAssignment as Assignment



REMINDERS_ENABLED = True


def fail(message, code=409):
    raise HTTPException(code, message)


def audit(payload, uid, action):
    payload.setdefault("events", []).append({"at": records.now().isoformat(), "userId": uid, "action": action})


def lock(db, uid, run_id, key, version=None, *, readonly=False):
    from procurement_clearance.models import ClearanceConversion as Conversion
    from procurement_clearance.plan_sync import approval_locked
    run = db.execute(select(Conversion).where(Conversion.id == run_id).with_for_update()).scalar_one_or_none()
    if run and not readonly and approval_locked(run):
        fail("已发起审批或提交结果待核实，不能修改该审批版本")
    row = db.execute(select(Review).where(Review.conversion_id == run_id, Review.file_key == key).with_for_update()).scalar_one_or_none()
    if row is None or row.owner_id != uid:
        fail("文件流程不存在或不属于当前账号", 404)
    if row.status == "finalized" and not readonly:
        fail("第四步文件已生成，当前批次已锁定")
    if version is not None and row.version != version:
        fail("记录已更新，请刷新后重试")
    return row


def touch(row, payload):
    from sqlalchemy.orm import object_session
    from procurement_clearance import retention
    for values in payload.get("sheets", {}).values():
        for item in values: service.round_row_money(item, json_values=True)
    changed = {old["rowId"]: old for values in row.payload.get("sheets", {}).values() for old in values}
    from procurement_clearance.plan_options import apply_row
    from procurement_clearance.models import ClearanceLiveItem as Item
    db = object_session(row)
    for values in payload.get('sheets', {}).values():
        for entry in values:
            if entry.get('运营方案') == changed.get(entry['rowId'], {}).get('运营方案'):
                continue
            choice = apply_row(entry)
            if choice['kind'] in {'disposal', 'ship', 'exception'} and not entry.get('ledgerId'):
                retention.require_schema(db)
                identity = retention.key(entry.get('仓库', ''), entry['SKU'])
                item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
                if item is None:
                    item = Item(id=identity, warehouse=entry.get('仓库', ''), sku=entry['SKU'], active=0,
                        inventory={'name': entry.get('品名', ''), 'aged120': entry.get('120天以上库存', 0),
                                   'stock': entry.get('在仓库存', 0), 'isChild': bool(entry.get('isChild')),
                                   'sourceBatch': row.conversion_id, 'sourceRows': [copy.deepcopy(entry)]},
                        plan={}, version=0, fee={}, updated_at=records.now())
                    db.add(item)
                    db.flush()
                entry.update(ledgerId=identity, ledgerVersion=item.version)
    pending = [r for values in payload.get("sheets", {}).values() for r in values
               if r.get("ledgerId") and r.get("运营方案") != changed.get(r["rowId"], {}).get("运营方案")]
    if pending:
        retention.publish_batch_changes(object_session(row), {"changed": pending}, payload.get("events", [{}])[-1].get("userId", row.owner_id))
        for entry in pending:
            entry['planException'] = db.get(Item, entry['ledgerId']).plan.get('exception')
    row.payload = payload
    row.version += 1
    row.updated_at = records.now()


def members(db, sheets):
    """Exact department name; notify every configured head as coowners."""
    counts = defaultdict(int)
    for rows in sheets.values():
        for r in rows:
            counts[str(r.get("组别") or "").strip()] += 1
    result = []
    for name, count in sorted(counts.items()):
        depts = db.query(Department).filter(Department.name == name).all() if name else []
        ids = list(dict.fromkeys(depts[0].head_user_ids or [])) if len(depts) == 1 else []
        people = [db.get(User, uid) for uid in ids]
        error = ("请补齐组别" if not name else "未找到同名部门，请核对组别" if not depts else
                 "存在同名部门，请先明确部门配置" if len(depts) != 1 else
                 "部门尚未配置负责人" if not ids else
                 "部门负责人账号已停用或不存在，请核对全部负责人配置" if any(not p or not p.is_active for p in people) else "")
        result.append({"group": name, "rows": count, "userIds": ids if not error else [],
                       "name": "、".join(p.full_name for p in people) if not error else "", "error": error})
    return result


ASSIGNMENT_RULE = "warehouse_creator_v1"
FIXED_RECIPIENTS = {"澳洲": "演示人员036", "多多": "演示人员041", "希音": "演示人员029"}


def routed_members(db, key, payload):
    """Route inventory rows, independently of their department/group labels."""
    manual = [r for values in payload['sheets'].values() for r in values if r.get('assignedOwnerIds')]
    if manual:
        remaining = {**payload, 'sheets': {name: [r for r in rows if not r.get('assignedOwnerIds')] for name, rows in payload['sheets'].items()}}
        people = routed_members(db, key, remaining)
        buckets = {}
        for row in manual:
            ids = sorted(set(row['assignedOwnerIds']))
            users = [db.get(User, uid) for uid in ids]
            valid = all(p and p.is_active for p in users)
            label = '采购指定 / ' + '-'.join(map(str, ids)) + ' / ' + str(row.get('组别', ''))[:40]
            bucket = buckets.setdefault(label, dict(group=label, rows=0, rowIds=[], userIds=ids if valid else [],
                name='、'.join(p.full_name or p.username for p in users if p), error='' if valid else '指定负责人账号已失效'))
            bucket['rows'] += 1
            bucket['rowIds'].append(row['rowId'])
        return people + list(buckets.values())
    from procurement_clearance import owner_routing
    if payload.get('assignmentRule') in owner_routing.SUPPORTED_VERSIONS:
        return owner_routing.routed_members(db, payload)
    if payload.get("assignmentRule") == "department_v1":
        return members(db, payload["sheets"])
    if payload.get("assignmentRule") == "manual_test_override_v1":
        current = {r["rowId"] for rows in payload["sheets"].values() for r in rows}
        people, covered = [], set()
        for label, scope in payload.get("assignmentScopes", {}).items():
            row_ids = sorted(current.intersection(scope["rowIds"]))
            if not row_ids:
                continue
            ids = scope["userIds"]
            valid = bool(ids) and db.query(User).filter(User.id.in_(ids), User.is_active.is_(True)).count() == len(set(ids))
            people.append(dict(group=label, rows=len(row_ids), rowIds=row_ids, userIds=ids if valid else [],
                               name=scope["name"], error="" if valid else "测试填写人账号已失效"))
            covered.update(row_ids)
        if current - covered:
            people.append(dict(group="测试分配待确认", rows=len(current - covered), rowIds=sorted(current - covered),
                               userIds=[], name="", error="新增明细未配置测试填写人"))
        return people
    buckets = {}
    cache = {}
    for sheet, rows in payload["sheets"].items():
        platform = ("希音" if sheet.startswith("希音") else "多多") if key == "multi" else service.LABELS[key]
        for row in rows:
            from procurement_clearance.assignment_rules import amazon_rule
            prefix_rule = amazon_rule(key, row.get('SKU'))
            manual_id = payload.get("manualRecipients", {}).get(row["rowId"])
            if manual_id is not None and not prefix_rule:
                person = db.get(User, manual_id)
                valid = person is not None and person.is_active
                label = f"采购指定 / {person.full_name[:60] if person else '账号不存在'}（{manual_id}）"
                bucket = buckets.setdefault(label, {"group": label, "rows": 0, "rowIds": [],
                    "userIds": [manual_id] if valid else [], "name": person.full_name if person else "",
                    "error": "" if valid else "采购指定的填写人账号已失效，请重新选择"})
                bucket["rows"] += 1
                bucket["rowIds"].append(row["rowId"])
                continue
            creator = str(row.get("planCreator") or "").strip()
            names = (list(prefix_rule[1]) if prefix_rule else [FIXED_RECIPIENTS[platform]] if platform in FIXED_RECIPIENTS else
                     list(dict.fromkeys(str(n).strip() for n in row.get("groupPeople", []) if str(n).strip()))
                     if creator == "超级管理员" else [creator] if creator else [])
            names = sorted(names)
            people, problem, inactive_names = [], "", []
            if not names:
                problem = "超级管理员采购计划备注未识别到人员" if creator == "超级管理员" else "未找到同SKU同仓最新有效采购计划创建人"
            for name in names:
                if name not in cache:
                    from procurement_clearance.assignment_rules import PREFIX_ACCOUNT_IDS
                    fixed_id = PREFIX_ACCOUNT_IDS.get(name) if prefix_rule else None
                    fixed_user = db.get(User, fixed_id) if fixed_id else None
                    cache[name] = ([fixed_user] if fixed_user else []) if fixed_id else db.query(User).filter(User.full_name == name).all()
                matches = cache[name]
                if not matches:
                    problem = f"{name}未找到门户账号，请核对账号"
                else:
                    active = [person for person in matches if person.is_active]
                    people.extend(active or matches)
                    if not active:
                        inactive_names.append(name)
            label = platform + " / " + ("、".join(names) or "创建人待确认")
            if prefix_rule: label = platform + ' / ' + prefix_rule[0] + ' / ' + '、'.join(names)
            if len(label) > 100:
                label = label[:80] + " / " + hashlib.sha256(label.encode()).hexdigest()[:12]
            bucket = buckets.setdefault(label, {"group": label, "rows": 0, "rowIds": [],
                "userIds": sorted({p.id for p in people}) if not problem else [],
                "name": "、".join(names) + ("（同名账号均已停用，需采购跟进）" if inactive_names else ""), "error": problem})
            bucket["rows"] += 1
            bucket["rowIds"].append(row["rowId"])
    rows_by_id = {r["rowId"]: r for rows in payload["sheets"].values() for r in rows}
    return [dict(buckets[label], skus=sorted({str(rows_by_id[rid]['SKU']) for rid in buckets[label]['rowIds']}),
                 items=[{'rowId': rid, 'sku': str(rows_by_id[rid]['SKU']),
                         'product': rows_by_id[rid].get('品名', ''), 'warehouse': rows_by_id[rid].get('仓库', '')}
                        for rid in buckets[label]['rowIds']]) for label in sorted(buckets)]


def review_members(db, review):
    scopes = review.payload.get("assignmentScopes")
    if review.status in {"assigned", "finalized"}:
        if scopes is None:
            return members(db, review.payload["sheets"])
        return [dict(group=label, rows=len(scope["rowIds"]), userIds=scope["userIds"],
                     name=scope["name"], error="") for label, scope in scopes.items()]
    return routed_members(db, review.file_key, review.payload)


def set_scopes(payload, people):
    if payload.get("assignmentRule") != "department_v1":
        if payload.get("assignmentRule") != "manual_test_override_v1":
            payload.setdefault("assignmentRule", ASSIGNMENT_RULE)
        payload["assignmentScopes"] = {p["group"]: {"rowIds": p["rowIds"], "userIds": p["userIds"], "name": p["name"]} for p in people}


def scoped_rows(task, payload):
    scopes = payload.get("assignmentScopes")
    ids = set(scopes.get(task.group_name, {}).get("rowIds", [])) if scopes is not None else None
    return [dict(row, sheet=sheet) for sheet, rows in payload["sheets"].items() for row in rows
            if (row["rowId"] in ids if ids is not None else row["组别"] == task.group_name)]


def tasks(db, run_id, key):
    return db.query(Assignment).filter_by(conversion_id=run_id, file_key=key).order_by(Assignment.group_name).all()


def task_out(task, payload, name="", locked=False):
    rows = scoped_rows(task, payload)
    from procurement_clearance.feedback import visible
    feedback = visible(payload, [r["rowId"] for r in rows])
    return {"id": task.id, "conversionId": task.conversion_id, "file": task.file_key,
            "group": task.group_name, "groups": sorted({str(r.get("组别") or "").strip() for r in rows if r.get("组别")}), "userId": task.user_id, "name": name, "status": "finalized" if locked else task.status,
            "createdAt": task.created_at.isoformat(),
            "total": len(rows), "filled": sum(bool(str(r.get("运营方案") or "").strip()) for r in rows),
            "notification": task.notification, "notificationNote": task.notification_note,
            "feedback": feedback, "openFeedbackCount": sum(f["status"] == "open" for f in feedback),
            "returnNote": payload.get("taskReturns", {}).get(task.group_name)}


def state(uid, run_id):
    from procurement_clearance.disposal import AMOUNT_FIELD
    data = storage.load(uid, run_id)
    with records.SessionLocal() as db:
        reviews = {r.file_key: r for r in db.query(Review).filter_by(conversion_id=run_id, owner_id=uid)}
        files = []
        all_submitted = True
        for key, original in data["groups"].items():
            row = reviews.get(key)
            sheets = row.payload["sheets"] if row else original
            assignments = tasks(db, run_id, key)
            count = sum(map(len, sheets.values()))
            complete = not count or bool(assignments) and all(t.status == "submitted" for t in assignments)
            all_submitted = all_submitted and complete
            files.append({"key": key, "name": service.LABELS[key] + "库存分析.xlsx", "rows": count,
                          "version": row.version if row else 0, "status": row.status if row else "review",
                          "missingPlanRows": sum(not r.get("planCreator") or not r.get("组别") for rs in sheets.values() for r in rs),
                          "openProductExceptions": sum(str(r.get('运营方案') or '').startswith('异常｜原因：') and (r.get('planException') or {}).get('status', 'open') == 'open' for rs in sheets.values() for r in rs),
                          "source": row.payload.get("source", "generated") if row else "generated",
                          "uploadName": row.payload.get("uploadName", "") if row else "",
                          "groups": review_members(db, row) if row else [],
                          "tasks": [task_out(t, row.payload, (db.get(User, t.user_id).full_name if db.get(User, t.user_id) else "账号已移除")) for t in assignments],
                          "events": row.payload.get("events", []) if row else []})
            files[-1]["feedback"] = row.payload.get("assignmentFeedback", []) if row else []
            files[-1]["planChanges"] = row.payload.get("planChanges", []) if row else []
        return {"id": run_id, "files": files, "allSubmitted": all_submitted,
                "disposalAmountConfirmed": AMOUNT_FIELD is not None,
                "notificationWarning": notification_warning(),
                "ready": all_submitted and any(f["rows"] for f in files)}


def notification_warning():
    """Configuration presence only; never expose credentials or imply delivery."""
    if not REMINDERS_ENABLED:
        return "飞书提醒尚未启用，当前仅生成站内待办。"
    from procurement_clearance.notifications import configuration_warning
    return configuration_warning()


def initialize(uid, run_id):
    data = storage.load(uid, run_id)
    if data["summary"].get("filterRule") not in {"aged120_positive_v1", "total_stock_positive_v2"}:
        fail("此历史记录使用旧筛选规则，请重新生成")
    with records.SessionLocal() as db:
        
        from procurement_clearance.models import ClearanceConversion
        db.execute(select(ClearanceConversion).where(ClearanceConversion.id == run_id,
                   ClearanceConversion.user_id == uid).with_for_update()).scalar_one()
        for key, sheets in data["groups"].items():
            if db.get(Review, (run_id, key)):
                continue
            copied = copy.deepcopy(sheets)
            from procurement_clearance.retention import hydrate
            hydrate(db, copied)
            for sheet, rows in copied.items():
                for i, r in enumerate(rows):
                    r["rowId"] = f"{sheet}:{i}"
                    if r.get('beforeProductCorrection'):
                        r['beforeProductCorrection']['rowId'] = r['rowId']
                    r["组别"] = str(r.get("组别") or "").strip()
                    service.round_row_money(r, json_values=True)
            payload = {"sheets": copied, "source": "generated", "events": [],
                       "assignmentRule": data["summary"].get("assignmentRule", ASSIGNMENT_RULE)}
            audit(payload, uid, "进入采购核对")
            db.add(Review(conversion_id=run_id, file_key=key, owner_id=uid, version=1,
                          status="review", payload=payload, updated_at=records.now()))
        db.commit()
    return state(uid, run_id)


def mark_supplement(uid, run_id, key, version):
    with records.SessionLocal() as db:
        row = lock(db, uid, run_id, key, version)
        if row.status == "assigned":
            fail("已分配的文件不能替换，请先撤回分配")
        payload = copy.deepcopy(row.payload)
        row.status = "supplement"
        audit(payload, uid, "标记需要人工补充文件")
        touch(row, payload)
        db.commit()
    return state(uid, run_id)


def cancel_supplement(uid, run_id, key, version):
    with records.SessionLocal() as db:
        row = lock(db, uid, run_id, key, version)
        if row.status != "supplement":
            fail("当前文件不在待补充状态，请刷新")
        payload = copy.deepcopy(row.payload)
        row.status = "review"
        audit(payload, uid, "取消人工补充，返回文件核对；已有明细和方案保留")
        touch(row, payload)
        db.commit()
    return state(uid, run_id)


EDITABLE = {"组别", "单价", "运营方案"}
CALCULATED = {"在仓金额", "在途金额", "总金额", "120天以上库存金额总"}


def select_missing_recipient(uid, run_id, key, version, group, target_id, row_id=None):
    """Save a purchaser choice before tasks exist; do not send notifications."""
    with records.SessionLocal() as db:
        row = lock(db, uid, run_id, key, version)
        if row.status == "assigned" or row.payload.get("assignmentRule") in {"department_v1", "manual_test_override_v1"}:
            fail("当前文件不能在核对阶段调整，请返回第二步核对")
        scope = next((p for p in review_members(db, row) if p["group"] == group and p.get("error")), None)
        if not scope or not scope.get("rowIds"):
            fail("未匹配范围已变化，请刷新后重新选择")
        if row_id is not None and row_id not in scope['rowIds']:
            fail('该明细不属于当前未匹配范围，请刷新后重选', 422)
        selected_ids = [row_id] if row_id is not None else scope['rowIds']
        person = db.get(User, target_id)
        if not person or not person.is_active:
            fail("请选择在用的门户账号", 422)
        payload = copy.deepcopy(row.payload)
        payload.setdefault("manualRecipients", {}).update({rid: target_id for rid in selected_ids})
        audit(payload, uid, f"采购指定未匹配明细填写人：{group}，{len(selected_ids)}条（{'、'.join(selected_ids)}）→{person.full_name}（{target_id}）")
        row.status = "review"
        touch(row, payload)
        db.commit()
    return state(uid, run_id)


def edit_row(uid, run_id, key, version, row_id, group, price, plan, *, strict=False):
    with records.SessionLocal() as db:
        row = lock(db, uid, run_id, key, version)
        if row.status == "assigned":
            fail("文件已进入运营填写，请先撤回分配")
        payload = copy.deepcopy(row.payload)
        target = next((r for rows in payload["sheets"].values() for r in rows if r["rowId"] == row_id), None)
        if target is None:
            fail("明细不存在，请刷新后重试", 404)
        if strict and plan.strip() != str(target.get("运营方案") or "").strip():
            from procurement_clearance.plan_options import parse
            parse(plan, strict=True)
        try:
            value = None if price is None else service.money(price)
        except service.ConversionError as exc:
            fail(str(exc), 422)
        if value is not None and (not math.isfinite(float(value)) or value > 10**12):
            fail("单价超出允许范围（0至一万亿元）", 422)
        target["组别"], target["运营方案"] = group.strip(), plan.strip()
        target["单价"] = float(value) if value is not None else None
        for field, quantity in [("在仓金额", "在仓库存"), ("在途金额", "在途库存"),
                                ("总金额", "总库存"), ("120天以上库存金额总", "120天以上库存")]:
            target[field] = float(service.money(service.number(target[quantity], quantity) * value)) if value is not None else None
        payload["source"] = "edited"
        audit(payload, uid, "在线修改明细：" + str(target["SKU"]))
        row.status = "review"
        touch(row, payload)
        identity = target.get('ledgerId')
        db.commit()
    if identity:
        from procurement_clearance import plan_sync
        plan_sync.sync(identity, uid)
    return state(uid, run_id)


def fingerprint(row, headers):
    values = []
    for k in headers:
        if k in EDITABLE | CALCULATED:
            continue
        val = service.display_creator(row) if k == "创建人（负责人）" else row.get(k)
        if k not in {"SKU", "品名", "创建人（负责人）"}:
            val = format(service.number(val, k).normalize(), "f")
        else:
            val = str(val or "").strip()
        values.append(val)
    return tuple(values)


def supplemented(original, content):
    """Permit enrichment only; validate row multisets, sheet routing and quantities.

    Duplicate SKUs are matched by all immutable template columns and occurrence.
    Source row provenance stays intact, even if the user sorts their workbook.
    """
    wb = service.workbook(content)
    output = copy.deepcopy(original)
    try:
        if set(wb.sheetnames) != set(original):
            fail("工作表必须与本文件原表一致，不能改变平台或子体分类", 422)
        for name, source_rows in original.items():
            sheet = wb[name]
            sheet.reset_dimensions()
            it = sheet.iter_rows()
            headers = service.CHILD_HEADERS if name.endswith("子体") else service.HEADERS
            first = next(it, ())
            
            if [str(c.value or "").strip() for c in first] == [h for h in headers if h != "创建人（负责人）"]:
                headers = [h for h in headers if h != "创建人（负责人）"]
            elif [str(c.value or "").strip() for c in first] == [h for h in headers if h != "创建人（负责人）"] + ["创建人（负责人）"]:
                headers = [h for h in headers if h != "创建人（负责人）"] + ["创建人（负责人）"]
            if [str(c.value or "").strip() for c in first] != headers:
                fail(f"{name}须保留原模板的{len(headers)}列标题和顺序", 422)
            available = defaultdict(deque)
            for index, r in enumerate(source_rows):
                available[fingerprint(r, headers)].append(index)
                if str(r.get("planCreator") or "").strip() == "超级管理员":
                    
                    key = tuple("超级管理员" if k == "创建人（负责人）" else v for k, v in zip(
                        [h for h in headers if h not in EDITABLE | CALCULATED], fingerprint(r, headers)))
                    if key != fingerprint(r, headers): available[key].append(index)
            used = set()
            count = 0
            for cells in it:
                if not any(c.value is not None for c in cells):
                    continue
                count += 1
                if count > len(source_rows) or len(cells) > len(headers) and any(c.value is not None for c in cells[len(headers):]):
                    fail(f"{name}明细数量或列数改变，请使用本次下载的原文件", 422)
                values = {k: cells[i].value if i < len(cells) else None for i, k in enumerate(headers)}
                values["SKU"] = service.sku_value(cells[0].value, cells[0].number_format)
                for i, k in enumerate(headers):
                    if k not in CALCULATED and i < len(cells) and cells[i].data_type == "f":
                        fail(f"{name}第{count+1}行{k}不能是公式，请粘贴为值", 422)
                try:
                    matches = available[fingerprint(values, headers)]
                except service.ConversionError as exc:
                    fail(str(exc), 422)
                while matches and matches[0] in used: matches.popleft()
                if not matches:
                    fail(f"{name}第{count+1}行SKU、品名或库存数据有变化；补充版仅支持补充组别、单价和运营方案", 422)
                index = matches.popleft()
                used.add(index)
                r = output[name][index]
                group, plan = str(values["组别"] or "").strip(), str(values["运营方案"] or "").strip()
                from .plan_options import file_text
                
                
                if plan == file_text(r.get("运营方案")):
                    plan = str(r.get("运营方案") or "")
                if len(group) > 100 or len(plan) > 2000:
                    fail("组别最多100字，运营方案最多2000字", 422)
                r["组别"], r["运营方案"] = group, plan
                price = values["单价"]
                try:
                    price = None if price is None or str(price).strip() == "" else service.money(price)
                except service.ConversionError as exc:
                    fail(str(exc), 422)
                r["单价"] = float(price) if price is not None else None
                if price is not None and (not math.isfinite(r["单价"]) or price > 10**12):
                    fail("单价超出允许范围（0至一万亿元）", 422)
                for target, quantity in [("在仓金额", "在仓库存"), ("在途金额", "在途库存"),
                                         ("总金额", "总库存"), ("120天以上库存金额总", "120天以上库存")]:
                    r[target] = float(service.money(service.number(r[quantity], quantity) * price)) if price is not None else None
            if count != len(source_rows):
                fail(f"{name}明细有遗漏，请保持原文件全部明细", 422)
        return output
    finally:
        wb.close()


def upload(uid, run_id, key, version, name, content):
    with records.SessionLocal() as db:
        row = lock(db, uid, run_id, key, version)
        if row.status != "supplement":
            fail("请先选择需要人工补充，已分配的文件不能替换")
        payload = copy.deepcopy(row.payload)
        payload["sheets"] = supplemented(payload["sheets"], content)
        
        basename = "review-" + str(uuid.uuid4()) + ".xlsx"
        (storage.directory(uid, run_id) / basename).write_bytes(content)
        payload.update(source="uploaded", uploadName=name.replace("\\", "/").split("/")[-1][:255],
                       uploadPath=basename, sha256=hashlib.sha256(content).hexdigest())
        payload.setdefault("uploads", []).append({"name": payload["uploadName"], "path": basename,
            "sha256": payload["sha256"], "at": records.now().isoformat()})
        audit(payload, uid, "上传补充版：" + payload["uploadName"])
        row.status = "review"
        touch(row, payload)
        try:
            db.commit()
        except Exception:
            (storage.directory(uid, run_id) / basename).unlink(missing_ok=True)
            raise
    return state(uid, run_id)


def confirm(uid, run_id, key, version, expected=None):
    ids = []
    with records.SessionLocal() as db:
        row = lock(db, uid, run_id, key, version)
        if row.status == "assigned":
            return []  
        if row.status != "review":
            fail("请先上传补充好的文件，再确认")
        people = review_members(db, row)
        problems = [f'{p["group"] or "空组别"}：{p["error"]}' for p in people if p["error"]]
        if problems:
            fail("；".join(problems)[:1800], 422)
        if expected is not None and {k: sorted(v) for k, v in expected.items()} != {p["group"]: sorted(p["userIds"]) for p in people}:
            fail("填写人配置已变更，请刷新核对收件人后再确认")
        payload = copy.deepcopy(row.payload)
        set_scopes(payload, people)
        from messages.models import Message
        for p in people:
            for person_id in p["userIds"]:
                tid = str(uuid.uuid4())
                ids.append(tid)
                db.add(Assignment(id=tid, conversion_id=run_id, file_key=key, group_name=p["group"],
                    user_id=person_id, owner_id=uid, status="draft", version=1, notification="disabled", notification_note="尚未发送雅典娜提醒",
                    created_at=records.now(), updated_at=records.now()))
                db.add(Message(title=f'【采购清仓】{service.LABELS[key]} · {p["group"]}请填写运营方案'[:200],
                    content=f'共{p["rows"]}行，请在门户填写分配范围内的运营方案。\n/#/clearance-plans/index?task={tid}',
                    recipient_type="user", recipient_ids=[person_id], popup=False, push_feishu=False,
                    is_active=True, sender_id=uid))
        row.status = "assigned"
        audit(payload, uid, "采购确认文件，分配填写人：" + "、".join(p["group"] + "→" + p["name"] for p in people))
        touch(row, payload)
        db.commit()
    return ids


def withdraw(uid, run_id, key, version):
    with records.SessionLocal() as db:
        row = lock(db, uid, run_id, key, version)
        if row.status != "assigned":
            fail("文件尚未分配")
        payload = copy.deepcopy(row.payload)
        for t in tasks(db, run_id, key):
            db.delete(t)
        row.status = "review"
        audit(payload, uid, "采购撤回分配；已保存的方案保留，旧任务链接失效")
        touch(row, payload)
        db.commit()
    return state(uid, run_id)


def my_tasks(uid):
    with records.SessionLocal() as db:
        found = db.query(Assignment).filter_by(user_id=uid).order_by(Assignment.created_at.desc()).all()
        return {"items": [task_out(t, db.get(Review, (t.conversion_id, t.file_key)).payload, locked=db.get(Review, (t.conversion_id, t.file_key)).status == "finalized") for t in found]}


def task_detail(uid, task_id):
    with records.SessionLocal() as db:
        t = db.get(Assignment, task_id)
        if t is None or t.user_id != uid:
            fail("任务不存在或未分配给当前账号", 404)
        r = db.get(Review, (t.conversion_id, t.file_key))
        data = task_out(t, r.payload, locked=r.status == "finalized")
        data.update(version=t.version, rows=scoped_rows(t, r.payload))
        return data


def save_plans(uid, task_id, version, plans, submit, *, strict=False):
    with records.SessionLocal() as db:
        t = db.get(Assignment, task_id)
        if t is None or t.user_id != uid:
            fail("任务不存在或未分配给当前账号", 404)
        
        r = lock(db, t.owner_id, t.conversion_id, t.file_key)
        t = db.execute(select(Assignment).where(Assignment.id == task_id).execution_options(populate_existing=True)).scalar_one_or_none()
        if t is None or r.status != "assigned":
            fail("任务已撤回，请刷新")
        if t.version != version:
            fail("当前任务已更新，请重新打开任务后再填写")
        if t.status == "submitted":
            fail("任务已提交，请联系采购退回后修改")
        payload = copy.deepcopy(r.payload)
        allowed_ids = {row["rowId"] for row in scoped_rows(t, payload)}
        assigned = {row["rowId"]: row for rows in payload["sheets"].values() for row in rows if row["rowId"] in allowed_ids}
        from procurement_clearance.feedback import visible
        if submit and any(f["status"] == "open" for f in visible(payload, allowed_ids)):
            fail("分配反馈尚待采购处理，可先保存其他明细的草稿")
        if set(plans) - assigned.keys():
            fail("包含未分配给当前账号的明细", 403)
        for rid, value in plans.items():
            if strict and value.strip() != str(assigned[rid].get("运营方案") or "").strip():
                from procurement_clearance.plan_options import parse
                parse(value, strict=True)
            assigned[rid]["运营方案"] = value.strip()
        if submit:
            payload.get("taskReturns", {}).pop(t.group_name, None)
        for peer in tasks(db, t.conversion_id, t.file_key):
            if peer.group_name == t.group_name:
                peer.status = "submitted" if submit else "draft"
                peer.version += 1
                peer.updated_at = records.now()
        audit(payload, uid, f'{t.group_name}：' + ("提交运营方案" if submit else "保存运营方案草稿"))
        touch(r, payload)
        identities = {row.get("ledgerId") for row in assigned.values() if row.get("ledgerId")}
        db.commit()
    from procurement_clearance import plan_sync
    for identity in identities: plan_sync.sync(identity, uid)
    return task_detail(uid, task_id)


def owner_save_plan(uid, run_id, key, version, row_id, plan, note="", *, strict=False):
    identity = None
    with records.SessionLocal() as db:
        review = lock(db, uid, run_id, key, version)
        if review.status != "assigned":
            fail("请进入运营方案填写阶段后操作")
        payload = copy.deepcopy(review.payload)
        target = next((row for rows in payload["sheets"].values() for row in rows if row["rowId"] == row_id), None)
        if target is None:
            fail("明细不存在", 404)
        from procurement_clearance.feedback import visible
        if any(f["status"] == "open" for f in visible(payload, [row_id])):
            fail("该明细有待处理的分配反馈，请先确认归属")
        affected = [t for t in tasks(db, run_id, key) if row_id in {r["rowId"] for r in scoped_rows(t, payload)}]
        if not affected:
            fail("该明细尚未分配填写任务，请核对分配情况")
        before = str(target.get("运营方案") or "")
        after = plan.strip()
        if before != after:
            if strict:
                from procurement_clearance.plan_options import parse
                parse(after, strict=True)
            person = db.get(User, uid)
            target["运营方案"] = after
            payload.setdefault("planChanges", []).append({"rowId": row_id, "sku": target["SKU"],
                "before": before, "after": after, "userId": uid, "name": person.full_name,
                "note": note.strip(), "at": records.now().isoformat()})
            for task in affected:
                task.status = "draft"
                task.version += 1
                task.updated_at = records.now()
                payload.setdefault("taskReturns", {})[task.group_name] = {"note": f'采购已代填/更正{target["SKU"]}' + (f'：{note.strip()}' if note.strip() else '') + '，请核对后确认完成。', "at": records.now().isoformat()}
            audit(payload, uid, f'采购{person.full_name}代填/更正{target["SKU"]}运营方案' + (f'：{note.strip()}' if note.strip() else '') + '；对应任务重新待确认')
            touch(review, payload)
            identity = target.get('ledgerId')
            db.commit()
    if identity:
        from procurement_clearance import plan_sync
        plan_sync.sync(identity, uid)
    return state(uid, run_id)


def owner_complete(uid, task_id, version):
    with records.SessionLocal() as db:
        task = db.get(Assignment, task_id)
        if task is None or task.owner_id != uid:
            fail("任务不存在或不属于当前采购账号", 404)
        review = lock(db, uid, task.conversion_id, task.file_key, version)
        if review.status != "assigned":
            fail("任务已撤回，请刷新")
        rows = scoped_rows(task, review.payload)
        if not rows:
            fail("当前任务没有可处理的明细", 422)
        from procurement_clearance.feedback import visible
        if any(f["status"] == "open" for f in visible(review.payload, [r["rowId"] for r in rows])):
            fail("请先处理分配反馈")
        for peer in tasks(db, task.conversion_id, task.file_key):
            if peer.group_name == task.group_name:
                peer.status = "submitted"
                peer.version += 1
                peer.updated_at = records.now()
        payload = copy.deepcopy(review.payload)
        payload.get("taskReturns", {}).pop(task.group_name, None)
        audit(payload, uid, f'采购确认完成运营方案：{task.group_name}')
        touch(review, payload)
        db.commit()
    return {"ok": True}


def reopen(uid, task_id, note="", version=None):
    with records.SessionLocal() as db:
        t = db.get(Assignment, task_id)
        if t is None or t.owner_id != uid:
            fail("任务不存在或不属于当前账号", 404)
        r = lock(db, uid, t.conversion_id, t.file_key, version)
        for peer in tasks(db, t.conversion_id, t.file_key):
            if peer.group_name == t.group_name:
                peer.status = "draft"
                peer.version += 1
        payload = copy.deepcopy(r.payload)
        payload.setdefault("taskReturns", {})[t.group_name] = {"note": note.strip() or "采购退回，请重新核对并修改方案。", "at": records.now().isoformat()}
        audit(payload, uid, "退回运营方案：" + t.group_name + ("；原因：" + note.strip() if note else ""))
        touch(r, payload)
        db.commit()


def export(uid, run_id, key):
    """Current reviewed content, including saved/submitted plans; originals untouched."""
    records.get(uid, run_id)
    if key not in {*service.LABELS, "all"}:
        fail("文件不存在", 404)
    with records.SessionLocal() as db:
        reviews = {r.file_key: r for r in db.query(Review).filter_by(conversion_id=run_id, owner_id=uid)}
        if any(k not in reviews for k in (service.LABELS if key == "all" else [key])):
            fail("请先进入文件核对流程")
        if key != "all":
            return service.export_workbook(reviews[key].payload["sheets"])
        import zipfile
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for k, name in service.LABELS.items():
                archive.writestr(name + "库存分析.xlsx", service.export_workbook(reviews[k].payload["sheets"]))
        return output.getvalue()


def notify(task_id):
    """Only a persisted purchaser reminder request can send an Athena card."""
    if not REMINDERS_ENABLED:
        return
    from procurement_clearance.notifications import deliver_task
    deliver_task(task_id)


def confirm_review(uid, run_id, key, version):
    with records.SessionLocal() as db:
        row = lock(db, uid, run_id, key, version)
        if row.status not in {"review", "confirmed"}:
            fail("请先上传补充版，已进入运营填写的文件需先撤回")
        payload = copy.deepcopy(row.payload)
        row.status = "confirmed"
        audit(payload, uid, "确认核对该文件（尚未分配运营任务）")
        touch(row, payload)
        db.commit()
    return state(uid, run_id)


def advance(uid, run_id):
    """Atomically checkpoint step 3 and create portal-only tasks for all files."""
    from procurement_clearance.models import ClearanceConversion
    from messages.models import Message
    with records.SessionLocal() as db:
        conversion = db.execute(select(ClearanceConversion).where(ClearanceConversion.id == run_id,
                                ClearanceConversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if not conversion or conversion.status != "succeeded":
            fail("请先完成文件转换", 409 if conversion else 404)
        reviews = db.execute(select(Review).where(Review.conversion_id == run_id, Review.owner_id == uid)
                             .order_by(Review.file_key).with_for_update()).scalars().all()
        if len(reviews) != 4:
            fail("请先完成四个文件的核对")
        if not any(any(rows for rows in r.payload["sheets"].values()) for r in reviews):
            fail("没有120天以上待处理库存，无需进入运营填写")
        prepared = []
        for row in reviews:
            people = review_members(db, row)
            if people and row.status not in {"confirmed", "assigned"}:
                fail(service.LABELS[row.file_key] + "文件尚未核对确认")
            if row.status != "assigned":
                problems = [f'{service.LABELS[row.file_key]} / {p["group"] or "空组别"}：{p["error"]}' for p in people if p["error"]]
                if problems:
                    fail("；".join(problems)[:1800], 422)
            prepared.append((row, people))
        for row, people in prepared:
            if row.status == "assigned":
                continue
            for p in people:
                for person_id in p["userIds"]:
                    tid = str(uuid.uuid4())
                    db.add(Assignment(id=tid, conversion_id=run_id, file_key=row.file_key, group_name=p["group"],
                        user_id=person_id, owner_id=uid, status="draft", version=1, notification="disabled",
                        notification_note="尚未发送雅典娜提醒", created_at=records.now(), updated_at=records.now()))
                    db.add(Message(title=f'【滞销处理】{service.LABELS[row.file_key]} · {p["group"]}运营方案'[:200],
                        content=f'请进入门户我的待办填写分配给你的{p["rows"]}条运营方案。\n/#/clearance-plans/index?task={tid}',
                        recipient_type="user", recipient_ids=[person_id], popup=False, push_feishu=False,
                        is_active=True, sender_id=uid))
            payload = copy.deepcopy(row.payload)
            set_scopes(payload, people)
            audit(payload, uid, "进入第三步：创建运营填写待办，可手动发送雅典娜提醒")
            row.status = "assigned"
            touch(row, payload)
        conversion.summary = {**conversion.summary, "journeyStep": 3, "savedAt": records.now().isoformat()}
        db.commit()
    return records.get(uid, run_id)


def return_to_review(uid, run_id):
    """Withdraw current assignments atomically, retaining saved row data."""
    from procurement_clearance.models import ClearanceConversion
    with records.SessionLocal() as db:
        run = db.execute(select(ClearanceConversion).where(ClearanceConversion.id == run_id,
                         ClearanceConversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if run is None:
            fail("记录不存在或不属于当前账号", 404)
        if run.summary.get("journeyStep") != 3:
            fail("请在第三步返回修改明细")
        if any(a.get("instanceCode") or a.get("status") in {"uploading", "sending", "unknown"}
               for a in run.summary.get("approvals", {}).values()):
            fail("已有审批或提交结果待核实，不能返回修改")
        reviews = db.execute(select(Review).where(Review.conversion_id == run_id, Review.owner_id == uid)
                             .order_by(Review.file_key).with_for_update()).scalars().all()
        if len(reviews) != 4:
            fail("四份结果文件不完整")
        for row in reviews:
            payload = copy.deepcopy(row.payload)
            for task in tasks(db, run_id, row.file_key):
                db.delete(task)
            feedback = payload.pop("assignmentFeedback", [])
            if feedback:
                payload.setdefault("assignmentFeedbackHistory", []).extend(feedback)
            row.status = "review"
            audit(payload, uid, "返回第二步修改明细；撤回填写待办，保留已保存方案，需重新核对分配")
            touch(row, payload)
        run.summary = {**run.summary, "journeyStep": 2, "savedAt": records.now().isoformat()}
        db.commit()
    return records.get(uid, run_id)
