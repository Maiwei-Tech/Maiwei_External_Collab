"""只从成功写入的原节点生成进度；外部通知由独立投递器处理。"""
from datetime import datetime
import logging

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import IntegrityError

from .assignment_models import WarehouseUrgencyAssignment as Assignment
from .models import WarehousePoUrgency as PoFlag
from .progress_models import WarehouseUrgencyProgressWatch as Watch, WarehouseUrgencyProgressNotice as Notice
from purchase_warehouse.qc.models import WarehouseQcItem as Item, WarehouseQcUnit as Unit, WarehouseQcUrgentFlag as BoxFlag

logger = logging.getLogger(__name__)


def safe_capture(db, action, *args, **kwargs):
    """可独立回滚通知，不能让通知故障丢掉已校验的实物动作。调用方负责原事务提交。"""
    try:
        with db.begin_nested():
            return globals()[action](db, *args, **kwargs)
    except Exception:
        logger.exception("urgency.progress.capture_failed action=%s", action)
        return None


def _flag(db, kind, source_id):
    return db.get(PoFlag if kind == "po" else BoxFlag, source_id)


def _origins(rows):
    result = {"i:" + str(r.id) for r in rows}
    result.update("a:" + str(r.arrival_fact_id) for r in rows if r.arrival_fact_id)
    return sorted(result)


def initialize(db, kind, source_id):
    watch = db.query(Watch).filter_by(source_kind=kind, source_id=source_id).one_or_none()
    if watch is None:
        flag = _flag(db, kind, source_id)
        if flag is None:
            return None
        try:
            with db.begin_nested():
                watch = Watch(source_kind=kind, source_id=source_id, scope_json={})
                db.add(watch)
                db.flush()
        except IntegrityError:
            watch = db.query(Watch).filter_by(source_kind=kind, source_id=source_id).one()
    watch = db.query(Watch).filter_by(id=watch.id).populate_existing().with_for_update().one()
    if kind == "package":
        flag = _flag(db, kind, source_id)
        rows = db.query(Item).filter_by(package_id=flag.package_id).all()
        
        previous = set(watch.scope_json.get("origins", []))
        aliases = _origins(rows if not previous else [r for r in rows if "i:" + str(r.id) in previous])
        if rows and previous != previous.union(aliases):
            watch.scope_json = {"origins": sorted(previous.union(aliases))}
            db.flush()
    return watch


def _unit_sources(db, unit):
    rows = db.query(Item).filter_by(unit_id=unit.id).all()
    found = []
    for flag in db.query(BoxFlag).filter(BoxFlag.package_id.in_({r.package_id for r in rows}),
                                        BoxFlag.cancelled_at.is_(None)).order_by(BoxFlag.id):
        watch = initialize(db, "package", flag.id)
        selected = [r for r in rows if r.package_id == flag.package_id
                    and set(_origins([r])).intersection(watch.scope_json.get("origins", []))]
        if selected:
            found.append(("package", flag, selected))
    sns = {r.order_sn for r in rows if r.order_sn}
    for flag in db.query(PoFlag).filter(PoFlag.order_sn.in_(sns), PoFlag.cancelled_at.is_(None)).order_by(PoFlag.id):
        linked = db.query(Notice.id).filter_by(source_kind="po", source_id=flag.id,
                    entity_kind="unit", entity_id=unit.id).first()
        if not flag.active_order_sn and not linked:
            continue
        skus = {t["sku"] for t in flag.targets}
        selected = [r for r in rows if r.order_sn == flag.order_sn and r.sku in skus]
        if selected:
            found.append(("po", flag, selected))
    return found


def _snapshot(db, kind, flag):
    assignment = db.query(Assignment).filter_by(source_kind=kind, source_id=flag.id).one_or_none()
    return {"source_label": flag.order_sn if kind == "po" else flag.logistics_no,
            "source_scope": ("整单" if flag.whole_order else "、".join(t["sku"] for t in flag.targets)) if kind == "po" else "本箱",
            "reason": flag.reason or "", "owner": assignment.assignee_name if assignment else None}


def _add(db, kind, flag, key, entity_kind, entity_id, stage, at, payload, *, state="queued"):
    if flag.cancelled_at or (flag.marked_at and flag.marked_at > at):
        return None
    existing = db.query(Notice).filter_by(source_kind=kind, source_id=flag.id, event_key=key).one_or_none()
    if existing:
        return existing
    try:
        with db.begin_nested():
            row = Notice(source_kind=kind, source_id=flag.id, event_key=key, entity_kind=entity_kind,
                entity_id=entity_id, stage=stage, recipient_id=flag.marked_by,
                recipient_name=flag.marked_by_name or "原设置人", happened_at=at, state=state,
                snapshot_json=jsonable_encoder({**_snapshot(db, kind, flag), **payload}))
            db.add(row)
            db.flush()
        return row
    except IntegrityError:
        return db.query(Notice).filter_by(source_kind=kind, source_id=flag.id, event_key=key).one()


def received(db, package):
    sns = {o.get("order_sn") for o in (package.matched_orders_json or []) if o.get("order_sn")}
    for flag in db.query(PoFlag).filter(PoFlag.active_order_sn.in_(sns), PoFlag.cancelled_at.is_(None)).order_by(PoFlag.id):
        _add(db, "po", flag, f"received:{package.id}", "package", package.id, "received", package.received_at,
             {"title": "采购关联包裹已登记", "batch": package.logistics_no,
              "quantity": "货品数量未记录；本箱具体SKU尚待核对，不代表采购全部到齐。",
              "location": package.staging_location or "暂存位未记录",
              "result": "本箱收货已登记，尚不能确认加急SKU就在本箱。",
              "next": "质检员核对本箱实物，沿原流程办理。"})


def prepare_package(db, package_id):
    for flag in db.query(BoxFlag).filter_by(package_id=package_id, cancelled_at=None).order_by(BoxFlag.id):
        initialize(db, "package", flag.id)


def qc(db, unit, *, review=False, correction_key=None):
    from purchase_warehouse.qc.quantity_models import WarehouseQcQuantityBatch
    batch = db.query(WarehouseQcQuantityBatch).filter_by(unit_id=unit.id).one_or_none()
    checked = {r["qc_item_id"]: r.get("checked_quantity") for r in batch.rows_json} if batch else {}
    at = unit.review_at if review else unit.qc_at
    at = at or datetime.now()
    stage = "correction" if correction_key else "review" if review else "qc"
    for kind, flag, rows in _unit_sources(db, unit):
        quantity = "；".join(f"{r.sku}：" + (str(checked[r.id]) + "（采购单位）"
                    if checked.get(r.id) is not None else "本批数量未记录") for r in rows)
        _add(db, kind, flag, f"{stage}:{unit.id}:{correction_key or at.isoformat()}", "unit", unit.id, stage,
             datetime.now() if correction_key else at,
             {"title": "本批资料已更正，请核对原记录" if correction_key else "本批运营确认结果" if review else "本批质检已提交",
              "batch": f"质检批次 #{unit.id} · {unit.target_sku or '货品待核'}",
              "quantity": quantity, "location": "质检区；具体台位未记录",
              "result": ("原通知是当时的快照，本次更正不改领星库存；当前状态：" if correction_key else "") + unit.status,
              "next": ("回原批次核对更正后的数量和范围，不重复办理原业务。" if correction_key else
                    "等待运营确认，通过后再交接。" if unit.status == "待运营确认" else
                    "按驳回意见回原批次处理。" if unit.status == "运营驳回" else "按原流程收板交接。")})


def assembly(db, token, event, units, table_no):
    grouped = {}
    for unit in units:
        for kind, flag, _rows in _unit_sources(db, unit):
            grouped.setdefault((kind, flag.id), [flag, []])[1].append(unit.id)
    for (kind, _), (flag, ids) in grouped.items():
        _add(db, kind, flag, f"assembly:{event.id}", "assembly", event.id, "assembly", event.happened_at,
             {"title": "本轮组装已登记完成", "batch": f"周转板 {token.board_no} · 本轮凭证 #{token.id} · 质检批次 " + "、".join(map(str, ids)),
              "quantity": "本轮实际组装数量未记录，不从采购参考或质检量推算。",
              "location": f"组装拉线 {table_no or '未记录'} · {token.board_no}",
              "result": "本轮整板完成；本卡只关联本条加急命中的货品。",
              "next": "入库员核对实际货品、货架与本笔数量，沿原入口入库。"})


def item_completed(db, item):
    unit = db.get(Unit, item.unit_id) if item.unit_id else None
    if unit is None:
        return
    for kind, flag, selected in _unit_sources(db, unit):
        if item.id not in {r.id for r in selected}:
            continue
        _add(db, kind, flag, f"qc_item:{item.id}:{item.qc_at.isoformat()}", "unit", unit.id, "qc_item", item.qc_at,
             {"title": "本行质检已登记完成", "batch": f"原点数行 #{item.id} · 质检批次 #{unit.id} · {item.sku}",
              "quantity": f"本行实收 {item.quantity_actual}（采购单位）", "location": "质检区；具体台位未记录",
              "result": "仅本行质检完成，不代表整批或整张采购单完成。",
              "next": "回原批次核对其余货品及交接状态。"})


def assembly_finished(db, token, event, events):
    from purchase_warehouse.assembly.models import WarehouseAssemblyEvent
    from purchase_warehouse.assembly.service import _plan_units
    previous = db.query(WarehouseAssemblyEvent.happened_at).filter(
        WarehouseAssemblyEvent.board_no == token.board_no, WarehouseAssemblyEvent.event == "finish",
        WarehouseAssemblyEvent.id < event.id).order_by(WarehouseAssemblyEvent.id.desc()).first()
    units, _incomplete = _plan_units(db, token.board_no, before=event.happened_at,
                                    after=previous[0] if previous else None, history=True)
    started = next((r for r in events if r.event == "start"), None)
    assembly(db, token, event, units, started.table_no if started else None)


def process_done(db, process):
    from purchase_warehouse.inbound.models import WarehouseInboundRecord
    record = db.get(WarehouseInboundRecord, process.inbound_record_id) if process.inbound_record_id else None
    if record is not None:
        inbound_result(db, record, process=process)


def inbound(db, record, *, reference=False):
    unit = db.get(Unit, record.unit_id) if record.unit_id else None
    if unit is None:
        return
    for kind, flag, rows in _unit_sources(db, unit):
        refs = {(r.order_sn, r.sku) for r in rows}
        if record.kind == "single" and (record.order_sn, record.sku) not in refs:
            continue
        if record.kind == "combo" and not any((c.get("order_sn"), c.get("sku")) in refs
                                                 for c in (record.combo_json or {}).get("children", [])):
            continue
        quantity = f"本笔交付货品良品 {record.good_num}，不良 {record.bad_num}（{'套' if record.kind == 'combo' else '采购单位'}）"
        if kind == "po":
            from .service import describe, inbound_totals
            targets = describe(flag, inbound_totals(db, [flag.order_sn]))["items"]
            quantity += "；" + "；".join(f"{t['sku']}：网站累计 {t['inbound']}/采购参考 {t['quantity']}（采购单位）" for t in targets)
        _add(db, kind, flag, f"inbound:{record.id}", "inbound", record.id, "reference" if reference else "inbound",
             datetime.now() if reference else record.created_at,
             {"title": "本笔入库已登记，领星结果另看", "batch": f"入库 #{record.id} · 质检批次 #{unit.id} · {record.sku}",
              "quantity": quantity, "location": f"货架 {record.shelf_code or '未记录'}；原板 {record.board_no or '未记录'}",
              "result": "网站原记录已保存，不代表领星入库或加工已完成。",
              "next": "等待原入库链路回写结果；失败沿原记录处理，不另记一笔。"},
             state="reference" if reference else "queued")


def inbound_result(db, record, *, manual=False, process=None):
    base_query = db.query(Notice).filter(Notice.entity_kind == "inbound", Notice.entity_id == record.id,
                                        Notice.stage.in_(("inbound", "reference")))
    base_rows = base_query.all()
    if not base_rows:
        
        inbound(db, record, reference=True)
        base_rows = base_query.all()
    state = record.lingxing_json or {}
    if process is not None:
        stage, title = "process", "本笔加工待办已办完（人工确认）"
        result = "员工在原待办确认办完；网站没有核验领星加工结果。"
        next_step = "本笔已人工确认，其他批次继续按各自记录办理。"
        key = f"process:{process.id}"
    elif manual:
        stage, title = "manual", "本笔已在领星处理（人工确认）"
        result = "员工确认已线下办理；保留原同步结果，不冒充接口核验成功。"
        next_step = "本笔网站待办已收尾，其他批次分别核对。"
        key = f"manual:{record.id}"
    else:
        if state.get("offline_completed"):
            return
        stage = "erp"
        confirmed = record.lingxing_ok and bool(record.lingxing_order_sn)
        if record.kind == "combo":
            children = (record.combo_json or {}).get("children", [])
            confirmed = bool(children) and all(c.get("ok") is True and c.get("lingxing_order_sn") for c in children)
        result_key = "confirmed" if confirmed else "accepted" if state.get("ok") else "pending"
        title = "本笔领星入库已确认" if confirmed else "本笔领星结果待核"
        result = "原入库链路已核验并保存单号。" if confirmed else "原入库链路尚未取得可确认的完整成功结果，请核对原记录。"
        next_step = "本笔结果留存，其他批次分别办理。"
        if record.kind == "combo":
            from purchase_warehouse.inbound.models import WarehouseProcessOrder
            todo = db.query(WarehouseProcessOrder).filter_by(inbound_record_id=record.id).one_or_none()
            next_step = ("本笔加工待办已人工确认办完，其他批次分别核对。" if todo and todo.status == "已完成"
                         else "本笔人工加工待办仍需核对办理。")
        if not confirmed:
            next_step = "沿原入库记录查看失败或待核原因，不重复入库。"
        key = f"erp:{record.id}:{result_key}"
    at = datetime.now()
    for base in base_rows:
        flag = _flag(db, base.source_kind, base.source_id)
        if flag is None or flag.cancelled_at:
            continue
        payload = {k: v for k, v in base.snapshot_json.items() if k != "owner"}
        payload.update(title=title, result=result, next=next_step)
        if process is not None:
            payload["quantity"] = f"本笔加工待办 {process.quantity_num}套；人工确认，不合并其他批次。"
            payload["location"] += "；加工后的实物位置请现场核对。"
        _add(db, base.source_kind, flag, key, "inbound", record.id, stage, at, payload)


def notices(db, kind, source_id, user, offset=0):
    from .assignment_service import can_manage
    flag = _flag(db, kind, source_id)
    if flag is None:
        raise HTTPException(404, "原加急不存在")
    can_retry = user.id == flag.marked_by or can_manage(db, user)
    rows = db.query(Notice).filter(Notice.source_kind == kind, Notice.source_id == source_id,
                                   Notice.stage != "reference").order_by(Notice.id.desc()).offset(offset).limit(31).all()
    return {"rows": [dict(id=r.id, stage=r.stage, snapshot=r.snapshot_json, at=r.happened_at.isoformat(),
                 recipient_name=r.recipient_name, state=r.state, version=r.version, hint=r.result_hint,
                 can_retry=bool(can_retry and not flag.cancelled_at and r.state in ("failed", "unbound", "unavailable", "unknown")))
                    for r in rows[:30]], "has_more": len(rows) > 30, "offset": offset,
            "note": "只显示新发生且已登记的节点。未登记的交接需现场核对；旧完成节点不补发。"}
