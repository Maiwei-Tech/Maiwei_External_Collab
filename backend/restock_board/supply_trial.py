"""Owner-only replenishment rehearsal. No ERP or messaging client is imported.

Receipts reuse the existing purchase audit store under a non-executable kind.
The only handoff is a persisted preview addressed to the configured tester.
"""
import os
import uuid

from fastapi import HTTPException
from .purchase_action_models import PurchaseAction
from .purchase_actions import digest, guard, now

KIND = "supply_test"


def enabled(user_id):
    return str(user_id) == os.getenv("PH_SUPPLY_TEST_USER_ID", "").strip()


def require_tester(user_id):
    if not enabled(user_id):
        raise HTTPException(403, "补货试运行仅向指定测试账号开放，未启用正式采购")


def identity(row):
    return dict(sid=row["sid"], asin=row["asin"], seller_sku=row["sku"], local_sku=row["localSku"])


def blockers(row):
    reasons = []
    qty = row.get("suggestedQty")
    if qty is None or qty <= 0 or qty != int(qty):
        reasons.append("缺少有效正整数备货建议量，不自动猜数量")
    if row.get("stale") or row.get("restockSnapshotDate") != row.get("snapshotDate"):
        reasons.append("等级/库存与备货建议快照不新鲜或日期不一致")
    if not all(row.get(k) for k in ("sid", "asin", "sku", "localSku")):
        reasons.append("商品身份缺失")
    if row.get("purchasingQty") is None or row.get("inbound") is None:
        reasons.append("已有采购或在途数量未知")
    return reasons


def material(row):
    return {k: row.get(k) for k in ("sid", "asin", "sku", "localSku", "suggestedQty",
        "purchasingQty", "inbound", "fba", "snapshotDate", "restockSnapshotDate", "grade", "kind")}


def serialize(action):
    return dict(id=action.id, status=action.status, row=action.payload["row"],
                reasons=action.payload["reasons"], sources=action.payload["sources"],
                result=action.result, testOnly=True, externalWrites=False,
                createdAt=action.created_at.isoformat(), updatedAt=action.updated_at.isoformat())


def generate(db, user_id, rows):
    require_tester(user_id)
    
    guard(db)
    grouped = {}
    for row in rows:
        if row["kind"] not in ("second", "urgent"):
            continue
        key = digest([KIND, user_id, identity(row)])
        item = grouped.setdefault(key, {"row": row, "sources": []})
        item["sources"].append(row["kind"])
    created = updated = 0
    for key, item in grouped.items():
        action = db.query(PurchaseAction).filter_by(owner_id=user_id, kind=KIND, fingerprint=key).first()
        payload = dict(row=item["row"], sources=sorted(set(item["sources"])), reasons=blockers(item["row"]))
        if action is None:
            at = now()
            action = PurchaseAction(id=str(uuid.uuid4()), owner_id=user_id, kind=KIND,
                fingerprint=key, identity=identity(item["row"]), payload=payload,
                status="blocked" if payload["reasons"] else "pending", result={}, created_at=at, updated_at=at)
            db.add(action)
            created += 1
        elif action.status in ("pending", "blocked", "expired"):
            action.payload = payload
            action.status = "blocked" if payload["reasons"] else "pending"
            action.updated_at = now()
            updated += 1
        
    db.commit()
    return dict(created=created, updated=updated, candidates=len(grouped), testOnly=True, externalWrites=False)


def owned(db, user_id, action_id):
    require_tester(user_id)
    action = db.query(PurchaseAction).filter_by(id=action_id, owner_id=user_id, kind=KIND).first()
    if action is None:
        raise HTTPException(404, "测试补货单不存在")
    return action


def confirm(db, user_id, action_id, fresh_row):
    require_tester(user_id)
    guard(db)
    action = owned(db, user_id, action_id)
    db.refresh(action)
    if action.status in ("confirmed", "completed"):
        db.commit()
        return serialize(action)
    if fresh_row is None or blockers(fresh_row) or material(fresh_row) != material(action.payload["row"]):
        action.status = "expired"
        action.updated_at = now()
        db.commit()
        raise HTTPException(409, "数据或建议量已变化/条件不再满足，请重新生成并核对，未下发")
    if action.status != "pending":
        raise HTTPException(409, "当前补货单不能确认，请重新生成")
    action.status, action.updated_at = "confirmed", now()
    row = action.payload["row"]
    action.result = {"confirmedAt": now().isoformat(), "confirmedBy": user_id,
        "handoff": {"recipientUserId": user_id, "mode": "preview_only",
            "title": "【测试】补货单待采购执行",
            "text": f"{row['shop']} · {row['localSku']} · 建议 {int(row['suggestedQty'])} 件。运营已确认；仅测试预览，未通知采购、未向ERP下单。"}}
    db.commit()
    return serialize(action)


def receipt(db, user_id, action_id, quantity, warehouse_date, fba_date):
    require_tester(user_id)
    guard(db)
    action = owned(db, user_id, action_id)
    db.refresh(action)
    if action.status == "completed":
        db.commit()
        return serialize(action)
    if action.status != "confirmed":
        raise HTTPException(409, "须先由运营确认，不能跳过确认登记采购")
    if quantity <= 0 or quantity > action.payload["row"]["suggestedQty"]:
        raise HTTPException(422, "测试下单量须大于0且不超过已确认数量")
    if warehouse_date < now().date() or (fba_date and fba_date < warehouse_date):
        raise HTTPException(422, "到货日期不能早于今天，预计FBA可售不能早于国内到货")
    action.result = {**action.result, "receipt": {"quantity": quantity,
        "warehouseArrival": warehouse_date.isoformat(), "fbaAvailable": fba_date.isoformat() if fba_date else None,
        "recordedBy": user_id, "recordedAt": now().isoformat(), "simulated": True}}
    action.status, action.updated_at = "completed", now()
    db.commit()
    return serialize(action)
