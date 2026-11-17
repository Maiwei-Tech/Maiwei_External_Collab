"""Read-only exception summaries for trace; never execute or reconstruct a business action.

Only explicit columns are selected: an older deployment can show its original exception
and resolution facts without migration 164. Optional sources fail independently under
connection SAVEPOINTs (not Session.begin_nested, which flushes pending ORM changes).
"""
from __future__ import annotations

from datetime import datetime
import json
import logging

from sqlalchemy import column, false, inspect, literal, or_, select, table

logger = logging.getLogger(__name__)
MAX_EXCEPTIONS = 100
MAX_SOURCE_ROWS = 1000
SOURCES = {
    "exceptions": ("warehouse_exceptions", "异常信息"),
    "handling": ("warehouse_exception_resolutions", "采购处理意见"),
    "assembly_reports": ("warehouse_assembly_exception_reports", "组装异常来源"),
    "handling_events": ("warehouse_resolution_events", "仓库意见留痕"),
    "procurement_corrections": ("warehouse_procurement_corrections", "采购关联更正记录"),
}


def _json(value, default=None):
    if isinstance(value, type(default)):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, type(default)) else default
        except (TypeError, ValueError):
            pass
    return default


def _iso(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return None


def _like(value):
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class _Read:
    """One request's bounded projections, including truthful source availability."""

    def __init__(self, db):
        self.db, self.tables, self.availability, self.warnings = db, {}, {}, []
        self.truncated = False
        self.cuts = set()

    def _warn(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    def get(self, name, key=None):
        if name in self.tables:
            return self.tables[name]
        label = SOURCES.get(key, (name, "异常关联资料"))[1]
        try:
            connection = self.db.connection()
            with connection.begin_nested():
                inspector = inspect(connection)
                exists = inspector.has_table(name)
                columns = inspector.get_columns(name) if exists else []
            value = table(name, *(column(c["name"]) for c in columns)) if exists else None
            state = "available" if exists else "not_deployed"
        except Exception:  
            logger.warning("warehouse.trace.source_unavailable source=%s", name)
            value, state = None, "unavailable"
        self.tables[name] = value
        if key:
            previous = self.availability.get(key, "available")
            priority = {"available": 0, "not_deployed": 1, "unavailable": 2}
            self.availability[key] = max((previous, state), key=priority.get)
        if state != "available":
            self._warn(label + ("尚未接入，不能据此判断没有记录" if state == "not_deployed"
                               else "暂时无法读取，请重试；缺失部分不代表没有记录"))
        return value

    def rows(self, name, fields, where, *, key=None, limit=MAX_SOURCE_ROWS, descending=False):
        source = self.get(name, key)
        if source is None:
            return []
        try:
            fields = [source.c[f] if f in source.c else literal(None).label(f) for f in fields]
            query = select(*fields).where(where(source))
            if "id" in source.c:
                query = query.order_by(source.c.id.desc() if descending else source.c.id)
            with self.db.connection().begin_nested():
                rows = [dict(row) for row in self.db.connection().execute(query.limit(limit + 1)).mappings()]
            if len(rows) > limit:
                self.truncated = True
                self.cuts.add(name)
                self._warn("本次只显示部分异常资料，还有更多记录；当前结果不代表全部")
            return rows[:limit]
        except Exception:
            if key:
                self.availability[key] = "unavailable"
            self._warn(SOURCES.get(key, (name, "异常关联资料"))[1] + "暂时无法读取，请重试；缺失部分不代表没有记录")
            logger.warning("warehouse.trace.read_unavailable source=%s", name)
            return []


def _in(source, field, values):
    return source.c[field].in_(values) if values and field in source.c else false()


def _term(source, query):
    value = str((query or {}).get("value") or "").strip()
    fields = {"order_sn": ("order_sn",), "sku": ("sku",), "text": ("order_sn", "sku")}.get(
        (query or {}).get("kind"), ())
    if not value or ((query or {}).get("kind") == "text" and len(value) < 2):
        return false()
    return or_(*(source.c[f].like(_like(value), escape="\\") if query.get("fuzzy")
                 else source.c[f] == value for f in fields if f in source.c)) if fields else false()


def _opinion(row):
    parts = ["退货意见未记录" if row.get("return_decision") is None else "退货" if row["return_decision"] else "不退货",
             "补发意见未记录" if row.get("resupply_decision") is None else "要求补发" if row["resupply_decision"] else "不补发"]
    if row.get("goods_disposition") in ("退回供应商", "让步接收入库", "报废", "留仓待定"):
        parts.append(row["goods_disposition"])
    return " · ".join(parts)


def _history(event, voided):
    payload = _json(event.get("payload_json"), {})
    action = event.get("action")
    titles = {"decision": "记录采购处理意见", "receive": "质检已收到意见", "blocked": "反馈无法执行，待采购核对",
              "assign": "转交质检接手", "undo": "撤销先前记录", "result": "记录实际处理结果", "correct": "更正实际处理结果"}
    if action not in titles:
        return None
    domain = payload.get("domain") if payload.get("domain") in ("warehouse", "return", "resupply") else None
    source = "lingxing_manual" if payload.get("source") == "lingxing_manual" else "record"
    detail = None
    if action == "decision":
        decision = payload.get("decision")
        detail = _opinion(decision) if isinstance(decision, dict) else "处理意见内容未完整留存"
    elif action in ("result", "correct"):
        scope = "本条剩余范围已处理完" if payload.get("result_scope") == "all_remaining" else "部分已处理，其余继续待办"
        quantity = payload.get("quantity")
        detail = scope + (f" · 实际记录 {quantity} 件" if type(quantity) is int else " · 实际数量未记录")
        if source == "lingxing_manual":
            detail = "已在领星处理（人工补记，网站未代办或接口核验） · " + detail
    elif action == "undo":
        detail = "原记录保留；恢复对应网站待办，不撤销领星实际业务"
    elif action == "assign":
        ident = payload.get("assignee_user_id")
        detail = (f"接手用户 #{ident}；当时姓名未留存，不以当前姓名替代" if type(ident) is int
                  else "接手人当时身份未记录")
    return {"id": "event:" + str(event["id"]), "kind": action,
            "title": titles[action] + " · 意见 #" + str(event["resolution_id"]), "detail": detail,
            "at": _iso(event.get("recorded_at")), "recorded_by": event.get("actor_name"),
            "source": source, "voided": voided, "domain": domain,
            "quantity": payload.get("quantity") if type(payload.get("quantity")) is int else None,
            "actual_handler": payload.get("actual_handler") if action in ("result", "correct") and isinstance(payload.get("actual_handler"), str) else None,
            "actual_at": _iso(payload.get("actual_at")) if action in ("result", "correct") else None}


def _warehouse_state(res, manual, events, active, handoff):
    if res["warehouse_handoff_required"] is None:
        return "历史未留下本轮仓库执行留痕，不据此判断未办理"
    if res["return_decision"]:
        return "退货沿原退货办理记录跟进，不需另记仓库全部完成"
    if "warehouse" in (manual.get("review_domains") or []):
        return "已记录仓库结果，数量范围待采购核对"
    if res["warehouse_result_done"]:
        return "已记录仓库处理结果"
    partial = bool(handoff and (handoff.get("partial_unknown") or (handoff.get("completed_quantity") or 0) > 0)) or any(e["resolution_id"] == res["id"] and e["id"] in active
                  and e["action"] in ("result", "correct")
                  and _json(e.get("payload_json"), {}).get("domain", "warehouse") == "warehouse" for e in events)
    if partial:
        return "已部分记录，仍待办理" + ("；留仓待定" if res["goods_disposition"] == "留仓待定" else "")
    return "留仓待定，尚待处理" if res["goods_disposition"] == "留仓待定" else "仓库结果尚未记录"


def collect(db, packages, *, query=None, label=None, package_table="warehouse_packages"):
    """One de-duplicated exception collection shared by search, direct lookup and scan."""
    read = _Read(db)
    for key, (name, _) in SOURCES.items():
        read.get(name, key)
    package_ids = {p.id for p in packages}
    label = label or {}
    item_fields = ("id", "package_id", "unit_id", "order_sn", "item_id", "sku", "exception_id")
    items = read.rows("warehouse_qc_items", item_fields, lambda t: or_(
        _in(t, "package_id", package_ids), _in(t, "unit_id", {label["unit_id"]} if label.get("unit_id") else set()),
        _in(t, "id", {label["qc_item_id"]} if label.get("qc_item_id") else set())))
    unit_ids = {r["unit_id"] for r in items if r["unit_id"]}
    if label.get("unit_id"):
        unit_ids.add(label["unit_id"])
    item_ids = {r["id"] for r in items}
    exception_ids = {r["exception_id"] for r in items if r["exception_id"]}
    orders = {r["order_sn"] for r in items if r["order_sn"]}
    recipe_orders = {}
    units = read.rows("warehouse_qc_units", ("id", "target_sku", "combo_children_json"),
                      lambda t: _in(t, "id", unit_ids)) if unit_ids else []
    for unit in units:
        for child in _json(unit["combo_children_json"], []):
            if not isinstance(child, dict) or not isinstance(child.get("order_sns"), list):
                continue
            for order in child["order_sns"]:
                if isinstance(order, str) and order.strip():
                    recipe_orders.setdefault(order.strip(), set()).add(unit["id"])
    orders.update(recipe_orders)
    for pkg in packages:
        orders.update(o.get("order_sn") for o in (getattr(pkg, "matched_orders_json", None) or [])
                      if isinstance(o, dict) and o.get("order_sn"))
    report_fields = ("id", "exception_id", "unit_id", "inspection_round", "assembly_round_id", "board_no", "child_sku",
                     "order_sn", "item_id", "qc_item_id", "missing_quantity", "affected_sets", "reported_by_name")
    reports = read.rows(SOURCES["assembly_reports"][0], report_fields,
                        lambda t: _in(t, "unit_id", unit_ids), key="assembly_reports")
    exception_ids.update(r["exception_id"] for r in reports)
    linked_resolutions = {getattr(p, "resolution_id", None) for p in packages if getattr(p, "resolution_id", None)}
    linked = read.rows("warehouse_exception_resolutions", ("id", "exception_id"),
                       lambda t: _in(t, "id", linked_resolutions), key="handling") if linked_resolutions else []
    exception_ids.update(r["exception_id"] for r in linked)
    exceptions = read.rows(SOURCES["exceptions"][0], ("id", "source_type", "source_ref", "sku", "product_name", "order_sn", "item_id",
        "quantity_exception", "exception_type", "reported_by", "reported_at", "owner_user_id", "owner_name", "status"),
        lambda t: or_(_in(t, "id", exception_ids), _in(t, "order_sn", orders), _term(t, query),
                      (t.c.source_type == "qc") & _in(t, "source_ref", item_ids)),
        key="exceptions", limit=MAX_EXCEPTIONS, descending=True)
    ids = {e["id"] for e in exceptions}
    if not ids:
        return {"records": [], "truncated": read.truncated, "availability": read.availability, "warnings": read.warnings}
    reports = read.rows(SOURCES["assembly_reports"][0], report_fields,
                        lambda t: _in(t, "exception_id", ids), key="assembly_reports")
    extra_items = read.rows("warehouse_qc_items", item_fields, lambda t: or_(
        _in(t, "exception_id", ids), _in(t, "id", {e["source_ref"] for e in exceptions if e["source_type"] == "qc" and e["source_ref"]}
            | {r["qc_item_id"] for r in reports if r["qc_item_id"]})))
    items = list({r["id"]: r for r in items + extra_items}.values())
    res_fields = ("id", "exception_id", "quantity", "status", "return_decision", "resupply_decision", "goods_disposition",
                  "decided_by", "decided_at", "created_at", "return_done", "resupply_done", "return_handled_by_name", "return_handled_at",
                  "warehouse_handoff_required", "warehouse_result_done", "warehouse_manual_json", "resupply_tracking_no")
    resolutions = read.rows("warehouse_exception_resolutions", res_fields, lambda t: _in(t, "exception_id", ids), key="handling")
    resolution_ids = {r["id"] for r in resolutions}
    pkg_fields = ("id", "logistics_no", "resolution_id", "matched_orders_json")
    all_packages = read.rows(package_table, pkg_fields, lambda t: or_(
        _in(t, "id", package_ids | {r["package_id"] for r in items if r["package_id"]}),
        _in(t, "resolution_id", resolution_ids)))
    package_map = {p["id"]: p for p in all_packages}
    events = read.rows(SOURCES["handling_events"][0], ("id", "exception_id", "resolution_id", "action", "actor_name", "recorded_at", "payload_json", "voids_event_id"),
                       lambda t: _in(t, "exception_id", ids), key="handling_events", descending=True)
    handoffs = read.rows("warehouse_resolution_handoffs", ("resolution_id", "assignee_user_id", "assignee_name", "reply_status", "completed_quantity", "partial_unknown"),
                         lambda t: _in(t, "resolution_id", resolution_ids), key="handling_events")
    handoff_map = {h["resolution_id"]: h for h in handoffs}
    events_cut = SOURCES["handling_events"][0] in read.cuts
    corrections = read.rows(SOURCES["procurement_corrections"][0], ("id", "package_id", "status", "created_at", "created_by_name"),
                            lambda t: _in(t, "package_id", set(package_map)), key="procurement_corrections")
    user_ids = {e["reported_by"] for e in exceptions if e["reported_by"]} | {r["decided_by"] for r in resolutions if r["decided_by"]}
    names = {u["id"]: u["full_name"] or u["username"] for u in read.rows("users", ("id", "full_name", "username"), lambda t: _in(t, "id", user_ids))} if user_ids else {}
    hidden, active = set(), set()
    for event in events:  
        if event["id"] not in hidden:
            active.add(event["id"])
            if event.get("voids_event_id"):
                hidden.add(event["voids_event_id"])

    def relation(kind, label, pkg_id=None, **identity):
        pkg = package_map.get(pkg_id, {})
        review = any(isinstance(o, dict) and isinstance(o.get("assignment_review"), dict)
                     and o["assignment_review"].get("status") in ("unverified", "history_review")
                     for o in _json(pkg.get("matched_orders_json"), []))
        return {"kind": kind, "label": label, "package_id": pkg_id, "logistics_no": pkg.get("logistics_no"),
                "needs_review": review, **identity}

    records = []
    for exc in exceptions:
        own_reports = [r for r in reports if r["exception_id"] == exc["id"]]
        own_resolutions = [r for r in resolutions if r["exception_id"] == exc["id"]]
        own_events = [e for e in events if e["exception_id"] == exc["id"]]
        relations, notes, handling = [], [], []
        for row in items:
            if row["exception_id"] != exc["id"] and not (exc["source_type"] == "qc" and row["id"] == exc["source_ref"]):
                continue
            rel = relation("qc_item", "原质检行关联", row["package_id"], unit_id=row["unit_id"], qc_item_id=row["id"])
            if row["sku"] != exc["sku"] or row["order_sn"] != exc["order_sn"] or (
                    exc["item_id"] is not None and row["item_id"] is not None and exc["item_id"] != row["item_id"]):
                rel["needs_review"] = True
            relations.append(rel)
        for report in own_reports:
            item = next((r for r in items if r["id"] == report["qc_item_id"]), {})
            rel = relation("assembly_report", "原组装短缺报告关联", item.get("package_id"),
                report_id=report["id"], unit_id=report["unit_id"], qc_item_id=report["qc_item_id"],
                inspection_round=report["inspection_round"], assembly_round_id=report["assembly_round_id"], board_no=report["board_no"])
            if item and (item["sku"], item["order_sn"], item["item_id"], item["unit_id"]) != (report["child_sku"], report["order_sn"], report["item_id"], report["unit_id"]):
                rel["needs_review"] = True
            relations.append(rel)
            notes.append(f"组装报告原记录：子件短缺 {report['missing_quantity']} 件" +
                         (f"，影响 {report['affected_sets']} 套（分别记录，不互相换算）" if report["affected_sets"] is not None else "；影响套数未记录"))
        for pkg in all_packages:
            if pkg["resolution_id"] in {r["id"] for r in own_resolutions}:
                relations.append(relation("resupply_package", "关联补发收货记录", pkg["id"], resolution_id=pkg["resolution_id"]))
        if not relations:
            if exc["order_sn"] in recipe_orders:
                relations.extend(relation("order_related", "该组合配方/采购相关，未确认本箱", unit_id=uid)
                                 for uid in sorted(recipe_orders[exc["order_sn"]]))
            else:
                relations.append(relation("order_related" if exc["order_sn"] else "sku_related",
                    "仅按采购单/货品相关，具体箱及轮次未确认"))
        if any(r["needs_review"] for r in relations):
            notes.append("采购归属或原来源有差异，待核对；原异常仍按原记录保留，不搬到新批次")
        if any(c["package_id"] in {r["package_id"] for r in relations} for c in corrections):
            notes.append("关联原箱有更正记录；已有质量及交付历史保留原归属")
        if exc["status"] == "已关闭":
            notes.append("已关闭；关闭人/时间未记录，不以最近修改时间替代")
        history = [{"id": "exception:" + str(exc["id"]), "kind": "reported", "title": "登记异常",
                    "detail": None, "at": _iso(exc["reported_at"]),
                    "recorded_by": own_reports[0]["reported_by_name"] if own_reports else names.get(exc["reported_by"]),
                    "source": "record", "voided": False}]
        for res in own_resolutions:
            handoff = handoff_map.get(res["id"])
            manual = _json(res["warehouse_manual_json"], {})
            manual_return = bool(_json(manual.get("return"), {}).get("completed"))
            manual_resupply = bool(_json(manual.get("resupply"), {}).get("completed"))
            handling.append({"id": res["id"], "quantity": res["quantity"], "status": res["status"], "summary": _opinion(res),
                "return_state": "退货意见未记录" if res["return_decision"] is None else "不需退货" if not res["return_decision"] else "已在领星处理（人工补记）" if manual_return else "网站记录退货已完成" if res["return_done"] else "待退货处理",
                "resupply_state": "补发意见未记录" if res["resupply_decision"] is None else "不需补发" if not res["resupply_decision"] else "已在领星处理（人工补记，未据此核验到货或质检）" if manual_resupply else "系统原标记：补发已完成（依据未核验）" if res["resupply_done"] else "待补发处理",
                "warehouse_state": _warehouse_state(res, manual, own_events, active, handoff),
                "assignee": {"user_id": handoff["assignee_user_id"], "name": handoff["assignee_name"]} if handoff and handoff["assignee_user_id"] else None,
                "reply_state": {"received": "质检已收到意见", "blocked": "反馈无法执行，待采购核对", "pending": "意见待回复"}.get(handoff["reply_status"], "回复状态未记录") if handoff else "本条尚无本轮回复记录" if read.availability.get("handling_events") == "available" else "仓库回复和接手资料尚未读全，历史办理情况未确认",
                "legacy": res["warehouse_handoff_required"] is None})
            reference = res["resupply_tracking_no"]
            if reference == "下次采购补发":
                notes.append("原补发说明：下次采购补发（处理说明，不作为运单或到货依据）")
            elif reference:
                notes.append("原记录有补发号码或说明，可在原记录核对；填写不代表已核验或到货")
            if manual.get("review_domains"):
                notes.append("现场记录数量范围待采购核对，记录不代表本条已全部处理完")
            if not any(e["resolution_id"] == res["id"] and e["action"] == "decision" for e in own_events):
                history.append({"id": "resolution:" + str(res["id"]), "kind": "decision", "title": "处理意见记录建立 #" + str(res["id"]),
                    "detail": "当时内容及逐次变更明细未完整留存；当前保存的意见见上方摘要",
                    "at": _iso(res["created_at"]), "recorded_by": None, "source": "legacy", "voided": False})
            if res["return_done"] and res["return_handled_at"]:
                history.append({"id": "return:" + str(res["id"]), "kind": "return_done", "title": "记录退货已办理",
                    "detail": "网站退货办理记录", "at": _iso(res["return_handled_at"]),
                    "recorded_by": res["return_handled_by_name"], "source": "record", "voided": False})
        history.extend(value for e in own_events if (value := _history(e, e["id"] not in active)) is not None)
        history.sort(key=lambda e: (e["at"] is None, e["at"] or "", e["id"]))
        records.append({k: exc[k] for k in ("id", "order_sn", "sku", "product_name", "item_id", "exception_type", "quantity_exception", "status", "reported_at", "owner_user_id", "owner_name")})
        records[-1].update(reported_at=_iso(exc["reported_at"]),
            reported_by_name=own_reports[0]["reported_by_name"] if own_reports else names.get(exc["reported_by"]),
            source_type=exc["source_type"], source_label={"qc": "质检发现", "assembly": "组装发现", "stock_in": "入库复核"}.get(exc["source_type"], "发现环节未确认"),
            relations=relations, handling=handling, history=history, history_truncated=events_cut,
            notes=list(dict.fromkeys(notes)), can_view_detail=False, detail_url=None)
    return {"records": records, "truncated": read.truncated, "availability": read.availability, "warnings": read.warnings}


def detail_access(db, result, user):
    """Keep the existing exception-detail ACL separate from broader trace read access."""
    records = (result.get("exception_trace") or {}).get("records", [])
    if not records:
        return result
    from purchase_warehouse.exception_center.router import _scope
    full = _scope(db, user) == "all"
    for record in records:
        allowed = full or bool(record.get("owner_user_id") == user.id)
        record["can_view_detail"] = allowed
        record["detail_url"] = f"/#/warehouse-confirmation/index?tab=exception&id={record['id']}" if allowed else None
    return result
