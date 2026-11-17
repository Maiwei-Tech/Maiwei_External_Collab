"""仓库确认已在领星处理：结束本笔网站待办并自动留痕。"""
from copy import deepcopy
from datetime import datetime

from . import service
from .models import WarehouseInboundRecord, WarehouseInboundReconciliation


def complete_offline(db, record_id, user):
    rec = (db.query(WarehouseInboundRecord).filter_by(id=record_id)
           .populate_existing().with_for_update().one_or_none())
    if rec is None:
        raise service.InboundError("入库记录不存在")
    previous = rec.lingxing_json if isinstance(rec.lingxing_json, dict) else {}
    if previous.get("offline_completed"):
        return service._record_row(rec)
    now = datetime.now()
    actor_id, actor_name = service._who(user)
    completion = {
        "at": now.isoformat(), "by_id": actor_id, "by_name": actor_name,
    }
    
    db.add(WarehouseInboundReconciliation(
        record_id=rec.id, child_index=-1, order_sn="",
        target_json={
            "unit_id": rec.unit_id, "sku": rec.sku, "kind": rec.kind,
            "good_num": rec.good_num, "bad_num": rec.bad_num,
            "shelf_code": rec.shelf_code, "wid": rec.wid,
            "idempotent_code": rec.idempotent_code,
            "lingxing_order_sn": rec.lingxing_order_sn,
            "lingxing_ok": rec.lingxing_ok,
            "combo": deepcopy(rec.combo_json), "lingxing": deepcopy(previous),
        },
        evidence_json={"source": "warehouse_manual"},
        status="offline_done", message="已在领星处理（人工确认）",
        created_by_id=actor_id, created_by_name=actor_name or "", created_at=now,
        confirmed_by_id=actor_id, confirmed_by_name=actor_name, confirmed_at=now,
    ))
    rec.lingxing_json = dict(previous, retry_blocked="offline_completed",
                            offline_completed=completion)
    from purchase_warehouse.urgency.progress_service import safe_capture
    safe_capture(db, "inbound_result", rec, manual=True)
    db.commit()
    return service._record_row(rec)
