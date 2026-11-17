"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import text

from auth.models import User
from auth.dependencies import get_current_active_user
from portal.menu_access import require_amz_access
from mwkj2_api.inventory_router import _get_engine

router = APIRouter(
    prefix="/api",
    tags=["mwkj2-选品审批"],
    dependencies=[Depends(require_amz_access)],
)


@router.get("/selection-review/pending")
def selection_review_pending(
    _user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    engine = _get_engine()
    
    img_sub = lambda col: f"""COALESCE(
        (SELECT pp.image_url FROM ai_product_pool pp
         WHERE pp.marketplace='UK' AND pp.asin={col} LIMIT 1),
        (SELECT sp.image_url FROM ai_sourcing_products sp
         WHERE sp.asin={col} AND sp.image_url IS NOT NULL AND sp.image_url<>'' LIMIT 1))"""
    with engine.connect() as conn:
        gate2 = [dict(r) for r in conn.execute(text(f"""
            SELECT id, asin, title, price, monthly_units, scene, persona, task,
                   maslow_level, scene_share, confidence, status,
                   {img_sub('selection_demand_persona.asin')} AS image_url
            FROM selection_demand_persona
            WHERE status IN ('pending_review','needs_rework')
            ORDER BY FIELD(maslow_level,'情绪','必需','浅层'), monthly_units DESC LIMIT 200
        """)).mappings().all()]
        gate3 = [dict(r) for r in conn.execute(text(f"""
            SELECT l.id, l.source_asin, l.expand_axis, l.concept_cn, l.concept_en,
                   l.rationale, l.maslow_level, l.capture_est_units, l.dedup_status,
                   l.dedup_evidence, w.suggested_price, w.cost_ceiling_cny, w.price_note,
                   p.scene, p.persona,
                   {img_sub('l.source_asin')} AS image_url
            FROM selection_lateral_candidates l
            LEFT JOIN selection_wtp_pricing w ON w.lateral_id = l.id
            LEFT JOIN selection_demand_persona p ON p.id = l.persona_id
            WHERE l.status = 'pending_review' AND l.excluded_reason IS NULL
              AND l.dedup_status IN ('new','in_pool')
            ORDER BY FIELD(l.maslow_level,'情绪','必需','浅层'), w.suggested_price DESC LIMIT 200
        """)).mappings().all()]
    return {"ok": True, "gate2": gate2, "gate3": gate3}


_GATE_TABLES = {
    2: ("selection_demand_persona", ("approved", "needs_rework", "rejected")),
    3: ("selection_lateral_candidates", ("approved", "rejected")),
}


@router.post("/selection-review/decide")
def selection_review_decide(
    payload: Dict[str, Any] = Body(...),
    user: User = Depends(get_current_active_user),
) -> Dict[str, Any]:
    try:
        gate = int(payload.get("gate"))
        row_id = int(payload.get("id"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="bad gate/id")
    decision = str(payload.get("decision") or "")
    spec = _GATE_TABLES.get(gate)
    if not spec or decision not in spec[1] or row_id <= 0:
        raise HTTPException(status_code=400, detail="bad gate/id/decision")
    table = spec[0]
    who = (user.full_name or user.username or "unknown")[:32]
    engine = _get_engine()
    with engine.begin() as conn:
        result = conn.execute(text(
            f"UPDATE {table} SET status = :st, decided_by = :who, decided_at = NOW() "
            "WHERE id = :id"), {"st": decision, "who": who, "id": row_id})
    return {"ok": True, "affected": result.rowcount}
