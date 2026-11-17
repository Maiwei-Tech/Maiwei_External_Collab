"""Read-only replenishment information search, independent of physical work."""
from __future__ import annotations

import logging

from sqlalchemy import Column, MetaData, Table, and_, false, func, inspect, literal, or_, select

from auth.utils import is_admin
from purchase_warehouse.waybills import normalize_waybill

logger = logging.getLogger(__name__)
HISTORY_LIMIT = 1000
PACKAGE_LIMIT = 20
MENUS = {"warehouse_exception", "warehouse_qc", "warehouse_inbound", "warehouse_admin"}


class _MissingSchema(Exception):
    pass


class _Reads:
    """Connection SAVEPOINTs neither autoflush a Session nor abort its transaction."""

    def __init__(self, connection):
        self.connection = connection
        self.availability = dict.fromkeys(("logistics", "legacy", "history", "packages"), "available")
        self.warnings = []
        self.truncated = False
        self.tables = {}

    def table(self, name, required):
        if name not in self.tables:
            inspector = inspect(self.connection)
            if not inspector.has_table(name):
                raise _MissingSchema(name)
            columns = inspector.get_columns(name)
            self.tables[name] = Table(name, MetaData(), *[
                Column(col["name"], col["type"]) for col in columns])
        table = self.tables[name]
        if not set(required) <= set(table.c.keys()):
            raise _MissingSchema(name)
        return table

    def read(self, source, operation, fallback):
        try:
            with self.connection.begin_nested():
                return operation()
        except _MissingSchema:
            state, message = "not_deployed", f"{_LABELS[source]}尚未接入，当前结果可能不完整"
        except Exception as error:  
            logger.warning("resupply_lookup.source_failed source=%s type=%s", source, type(error).__name__)
            state, message = "unavailable", f"{_LABELS[source]}暂时读取失败，请稍后重试；不能视作没有记录"
        self.availability[source] = state
        if message not in self.warnings:
            self.warnings.append(message)
        return fallback

    def cut(self, message):
        self.truncated = True
        if message not in self.warnings:
            self.warnings.append(message)


_LABELS = {"logistics": "新补发物流资料", "legacy": "原补发资料", "history": "补发物流更正历史", "packages": "现场收货资料"}


def _scope(db, user):
    if is_admin(user):
        return "warehouse", True
    try:
        from portal.router import get_user_visible_menu_keys
        with db.connection().begin_nested():
            keys = set(get_user_visible_menu_keys(user, db) or [])
    except Exception:
        keys = set()  
    return ("warehouse" if keys & MENUS else "mine"), "warehouse_exception" in keys


def _query(value):
    value = str(value or "").strip()
    if not value or len(value) > 512 or any(c in value for c in ("\x00", "\r", "\n")) or "://" in value:
        raise ValueError("请填写快递单号、采购单号或SKU")
    if value.startswith("MMM="):
        return normalize_waybill(value)
    return value


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _base(reads, user, scope):
    exc = reads.table("warehouse_exceptions", ("id", "sku", "order_sn", "product_name", "owner_user_id", "status"))
    res = reads.table("warehouse_exception_resolutions", ("id", "exception_id", "quantity", "resupply_decision", "resupply_tracking_no", "status"))
    join = res.join(exc, res.c.exception_id == exc.c.id)
    allowed = literal(True) if scope == "warehouse" else exc.c.owner_user_id == user.id
    columns = [exc.c.id.label("exception_id"), res.c.id.label("resolution_id"), exc.c.order_sn, exc.c.sku,
        exc.c.product_name, exc.c.owner_user_id, exc.c.status.label("exception_status"),
        res.c.status.label("resolution_status"), res.c.quantity.label("allocated_quantity"),
        res.c.resupply_decision, res.c.resupply_tracking_no,
        (res.c.resupply_logistics_revision if "resupply_logistics_revision" in res.c else literal(None)).label("logistics_revision")]
    return exc, res, join, allowed, columns


def _parent_match(exc, q):
    
    value = "%" + q.replace("/", "//").replace("%", "/%").replace("_", "/_") + "%"
    return or_(exc.c.order_sn.ilike(value, escape="/"), exc.c.sku.ilike(value, escape="/"))


def _history(reads, user, scope, q):
    def operation():
        _, res, join, allowed, _ = _base(reads, user, scope)
        event = reads.table("warehouse_resupply_logistics_events", ("id", "resolution_id", "shipment_id", "before_json", "after_json"))
        before = event.c.before_json["tracking_no"].as_string()
        after = event.c.after_json["tracking_no"].as_string()
        rows = reads.connection.execute(select(event.c.shipment_id, before.label("before"), after.label("after"))
            .select_from(event.join(join, event.c.resolution_id == res.c.id))
            .where(allowed, or_(before == q, after == q)).order_by(event.c.id).limit(HISTORY_LIMIT + 1)).mappings().all()
        if len(rows) > HISTORY_LIMIT:
            reads.cut("匹配的物流历史较多，本次仅显示部分；请缩小查询范围")
        return {row["shipment_id"]: [q] for row in rows[:HISTORY_LIMIT]}
    return reads.read("history", operation, {})


def _page(reads, query, fetch):
    total = reads.connection.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = reads.connection.execute(query.order_by("resolution_id", "source_order", "source_id").limit(fetch)).mappings().all()
    return total, [dict(row) for row in rows]


def _shipments(reads, user, scope, q, historic, fetch):
    def operation():
        exc, res, join, allowed, columns = _base(reads, user, scope)
        if "resupply_logistics_revision" not in res.c:
            raise _MissingSchema("resupply_logistics_revision")
        shipment = reads.table("warehouse_resupply_shipments", ("id", "resolution_id", "tracking_no", "note", "quantity", "cancelled", "updated_by_name", "updated_at"))
        query = select(*columns, shipment.c.id.label("source_id"), literal(0).label("source_order"),
            shipment.c.tracking_no, shipment.c.note, shipment.c.quantity.label("planned_quantity"), shipment.c.cancelled,
            shipment.c.updated_by_name.label("recorded_by"), shipment.c.updated_at.label("recorded_at"))\
            .select_from(shipment.join(join, shipment.c.resolution_id == res.c.id))\
            .where(allowed, or_(_parent_match(exc, q), shipment.c.tracking_no == q,
                shipment.c.id.in_(list(historic)) if historic else false()))
        return _page(reads, query, fetch)
    return reads.read("logistics", operation, (0, []))


def _legacy(reads, user, scope, q, fetch):
    def operation():
        exc, res, join, allowed, columns = _base(reads, user, scope)
        nonempty = and_(res.c.resupply_tracking_no.is_not(None), res.c.resupply_tracking_no != "")
        
        
        pending = and_(res.c.resupply_decision.is_(True), ~nonempty)
        if reads.availability["logistics"] == "available":
            ship = reads.table("warehouse_resupply_shipments", ("resolution_id",))
            pending = and_(pending, ~select(ship.c.resolution_id).where(ship.c.resolution_id == res.c.id).exists())
        try:
            number_match = res.c.resupply_tracking_no == normalize_waybill(q)
        except ValueError:
            number_match = false()  
        query = select(*columns, res.c.id.label("source_id"), literal(1).label("source_order"))\
            .select_from(join).where(allowed, or_(nonempty, pending),
                or_(_parent_match(exc, q), and_(nonempty, number_match)))
        return _page(reads, query, fetch)
    return reads.read("legacy", operation, (0, []))


def _record(row, q, historic, can_detail):
    shipment = row["source_order"] == 0
    old = row.get("resupply_tracking_no")
    note, number, notes = row.get("note"), row.get("tracking_no"), []
    if not shipment:
        if old:
            if old == "下次采购补发":
                note = old
                notes.append("原补发说明，不作为真实运单或已到货依据")
            else:
                try:
                    number = normalize_waybill(old)
                    notes.append("旧填写号码，未核验；不代表已经到货或质检通过")
                except ValueError:
                    notes.append("原记录有未确认的补发说明，可在原记录核对")
        else:
            notes.append("原意见安排补发，尚无可显示的物流号码")
    managed = (row["logistics_revision"] or 0) > 0
    if managed and not shipment:
        notes.append("此为原记录参考，当前多票物流资料另列；不会按旧号自动挂箱")
    history_match = historic.get(row["source_id"], []) if shipment and number != q else []
    matched_on = ("tracking_no" if number == q else "historical_tracking_no" if history_match
        else "order_sn" if q.casefold() in str(row["order_sn"] or "").casefold() else "sku")
    if history_match:
        notes.append("命中的是更正前的旧号；当前填写号码见本条物流资料")
    source = "shipment" if shipment else "legacy_reference" if old else "no_tracking"
    return {"key": f"shipment:{row['source_id']}" if shipment else f"legacy:{row['resolution_id']}" if old else f"pending:{row['resolution_id']}",
        **{k: row[k] for k in ("exception_id", "resolution_id", "order_sn", "sku", "product_name", "exception_status", "resolution_status", "resupply_decision", "allocated_quantity")},
        "shipment_id": row["source_id"] if shipment else None, "source": source, "tracking_no": number,
        "note": note, "planned_quantity": row.get("planned_quantity"), "cancelled": row.get("cancelled"),
        "managed": managed, "matched_on": matched_on, "historical_tracking_nos": history_match,
        "recorded_by": row.get("recorded_by"), "recorded_at": _iso(row.get("recorded_at")), "notes": notes,
        "confirmed_packages": [], "same_number_candidates": [], "package_lookup_complete": True,
        "can_view_detail": can_detail,
        "detail_url": f"/#/warehouse-confirmation/index?tab=exception&id={row['exception_id']}" if can_detail else None}


def _packages(reads, records, scope):
    if not records:
        
        reads.read("packages", lambda: reads.table("warehouse_packages", ("id", "logistics_no", "is_resupply", "resolution_id")), None)
        return

    def operation():
        pkg = reads.table("warehouse_packages", ("id", "logistics_no", "is_resupply", "resolution_id", "status", "received_at", "staging_location"))
        numbers = {n for record in records for n in [record["tracking_no"], *record["historical_tracking_nos"]] if n}
        rids = {r["resolution_id"] for r in records}
        fields = [pkg.c[k] for k in ("id", "logistics_no", "is_resupply", "resolution_id", "status", "received_at", "staging_location")]
        for key in ("parent_logistics_no", "parent_relation_json", "registration_cancelled_at"):
            if key in pkg.c:
                fields.append(pkg.c[key])
        
        
        found, number_ids = {}, {}
        for rid in sorted(rids):
            rows = reads.connection.execute(select(*fields).where(pkg.c.is_resupply.is_(True), pkg.c.resolution_id == rid)
                .order_by(pkg.c.id).limit(PACKAGE_LIMIT + 1)).mappings().all()
            if len(rows) > PACKAGE_LIMIT:
                reads.cut("原意见已有收货关联较多，本次仅显示部分；请在原记录核对")
            for row in rows[:PACKAGE_LIMIT]:
                found[row["id"]] = dict(row)
        if scope == "warehouse":
            for number in sorted(numbers):
                match = pkg.c.logistics_no == number
                if "parent_logistics_no" in pkg.c and "parent_relation_json" in pkg.c:
                    match = or_(match, pkg.c.parent_logistics_no == number)
                rows = reads.connection.execute(select(*fields).where(match).order_by(pkg.c.id).limit(PACKAGE_LIMIT + 1)).mappings().all()
                if len(rows) > PACKAGE_LIMIT:
                    reads.cut("同号收货线索较多，本次仅显示部分，不能据此判定已到齐")
                for row in rows[:PACKAGE_LIMIT]:
                    evidence = row.get("parent_relation_json")
                    if row["logistics_no"] == number or (isinstance(evidence, dict) and evidence.get("confirmed") is True):
                        found[row["id"]] = dict(row)
                        number_ids.setdefault(number, set()).add(row["id"])
        return found, number_ids, numbers

    data = reads.read("packages", operation, None)
    if data is None:
        for record in records:
            record["package_lookup_complete"] = False
        return
    found, number_ids, numbers = data

    if scope == "warehouse" and numbers:
        def aliases():
            alias = reads.table("warehouse_package_waybill_aliases", ("package_id", "number"))
            pkg = reads.table("warehouse_packages", ("id", "logistics_no", "is_resupply", "resolution_id", "status", "received_at", "staging_location"))
            fields = [pkg.c[k] for k in ("id", "logistics_no", "is_resupply", "resolution_id", "status", "received_at", "staging_location")]
            if "registration_cancelled_at" in pkg.c:
                fields.append(pkg.c.registration_cancelled_at)
            for number in sorted(numbers):
                rows = reads.connection.execute(select(*fields, alias.c.number.label("matched_number"))
                    .select_from(pkg.join(alias, pkg.c.id == alias.c.package_id)).where(alias.c.number == number)
                    .order_by(pkg.c.id).limit(PACKAGE_LIMIT + 1)).mappings().all()
                if len(rows) > PACKAGE_LIMIT:
                    reads.cut("核实号码的收货线索较多，本次仅显示部分")
                for row in rows[:PACKAGE_LIMIT]:
                    found[row["id"]] = dict(row)
                    number_ids.setdefault(number, set()).add(row["id"])
        reads.read("packages", aliases, None)
    for record in records:
        for row in found.values():
            status = "收货登记已撤销" if row.get("registration_cancelled_at") else row["status"]
            base = {"package_id": row["id"], "logistics_no": row["logistics_no"], "status": status,
                "received_at": _iso(row["received_at"]), "staging_location": row["staging_location"]}
            if row["is_resupply"] is True and row["resolution_id"] == record["resolution_id"]:
                record["confirmed_packages"].append({**base, "relation": "saved_resolution", "needs_review": False,
                    "matched_tracking_no": None, "relation_label": "原意见已有收货关联，不代表本票已到齐"})
            for number in filter(None, [record["tracking_no"], *record["historical_tracking_nos"]]):
                if row["id"] in number_ids.get(number, set()):
                    record["same_number_candidates"].append({**base, "relation": "same_number", "needs_review": True,
                        "matched_tracking_no": number, "relation_label": "更正前旧号的收货线索，待核对" if number in record["historical_tracking_nos"] else "当前填写号码的收货线索，待核对"})
        record["package_lookup_complete"] = reads.availability["packages"] == "available" and not reads.truncated
        if scope == "mine":
            record["notes"].append("仅显示本人负责的补发资料及原意见已有收货关联")


def _work_goods(reads, records):
    """Optional schema167 facts. Show goods identity without claiming the whole box."""
    if not records:
        return
    try:
        with reads.connection.begin_nested():
            if not inspect(reads.connection).has_table("warehouse_resupply_goods"):
                return  
            goods = reads.table("warehouse_resupply_goods", ("resolution_id", "arrival_id", "snapshot_json", "cancelled"))
            arrival = reads.table("warehouse_goods_arrivals", ("id", "order_sn", "item_id", "sku", "is_void", "assignment_status"))
            rows = reads.connection.execute(select(goods.c.resolution_id, goods.c.arrival_id,
                goods.c.snapshot_json, arrival.c.order_sn, arrival.c.item_id, arrival.c.sku,
                arrival.c.is_void, arrival.c.assignment_status).select_from(goods.outerjoin(arrival,
                    goods.c.arrival_id == arrival.c.id)).where(goods.c.cancelled.is_(False),
                goods.c.resolution_id.in_({r["resolution_id"] for r in records})).limit(HISTORY_LIMIT + 1)).mappings().all()
            if len(rows) > HISTORY_LIMIT:
                reads.cut("补发实物关联较多，本次仅显示部分，请在原补发事项核对")
            for record in records:
                facts = []
                for row in rows[:HISTORY_LIMIT]:
                    if row["resolution_id"] != record["resolution_id"]:
                        continue
                    saved = row["snapshot_json"] if isinstance(row["snapshot_json"], dict) else {}
                    mismatch = row["is_void"] or row["assignment_status"] != "confirmed" or any(
                        row[k] != saved.get(k) for k in ("order_sn", "item_id", "sku"))
                    facts.append({"arrival_id": row["arrival_id"], "package_id": saved.get("package_id"),
                        "order_sn": saved.get("order_sn"), "sku": saved.get("sku"),
                        "logistics_no": saved.get("logistics_no"), "needs_review": bool(mismatch)})
                if facts:
                    record["confirmed_goods"] = facts
    except Exception as error:
        logger.warning("resupply_lookup.work_failed type=%s", type(error).__name__)
        reads.availability["work"] = "unavailable"
        reads.warnings.append("补发实物归属暂时读取失败，请重试，不能当作没有关联")


def lookup(db, q, user, limit=20, offset=0):
    """GET-only. Never resolve/create a QC unit, bind a box, or advance completion."""
    q = _query(q)
    if not 1 <= limit <= 100 or not 0 <= offset <= 10000:
        raise ValueError("查询分页范围不正确")
    with db.no_autoflush:
        scope, has_detail_menu = _scope(db, user)
        reads = _Reads(db.connection())
        historic = _history(reads, user, scope, q)
        count_new, new_rows = _shipments(reads, user, scope, q, historic, offset + limit + 1)
        count_old, old_rows = _legacy(reads, user, scope, q, offset + limit + 1)
        rows = sorted([*new_rows, *old_rows], key=lambda r: (r["resolution_id"], r["source_order"], r["source_id"]))
        records = [_record(row, q, historic, has_detail_menu or is_admin(user) or row["owner_user_id"] == user.id)
            for row in rows[offset:offset + limit]]
        _packages(reads, records, scope)
        _work_goods(reads, records)
        complete = all(v == "available" for v in reads.availability.values()) and not reads.truncated
        return {"q": q, "scope": scope, "limit": limit, "offset": offset,
            "total": count_new + count_old if complete else None, "total_complete": complete,
            "more": len(rows) > offset + limit, "complete": complete, "truncated": reads.truncated,
            "availability": reads.availability, "warnings": reads.warnings, "records": records}
