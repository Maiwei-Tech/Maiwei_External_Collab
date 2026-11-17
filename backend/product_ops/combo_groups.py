"""把运营的「组合组」翻译成 AI 出图用的 (代表成员, 参考成员) 关系。

组合组 = listing_artwork_groups.group_type='combo'。代表成员 = get_group 返回
skus 的有序首个;其余成员作 reference。非代表成员不独立出图。

product_ops(Postgres)跨库调用 listing.services.artwork_groups(MySQL)的函数
拿组数据,不写跨库 SQL join。惰性 import 以避免 product_ops <-> listing 循环依赖
(与本仓库 product_ops/queries.py、router.py 里对 listing 的调用方式一致)。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from product_ops.ai_service import (  
    STATE_FAILED,
    STATE_GENERATING,
    STATE_QUEUED,
    STATE_SEEN,
    STATE_SKIPPED,
    STATE_WAITING_INPUT,
)
from product_ops.models import ProductOpsAiSkuState

logger = logging.getLogger(__name__)




_MEMBER_CLEANABLE = {STATE_SEEN, STATE_QUEUED, STATE_WAITING_INPUT, STATE_GENERATING}





_REPRESENTATIVE_ENQUEUABLE = {STATE_SEEN, STATE_SKIPPED, STATE_WAITING_INPUT, STATE_FAILED}


def _active_combo_group_for_sku(engine, sku: str) -> Optional[dict]:
    """返回包含该 sku 的活跃组(dict,含 groupType/skus);无则 None。"""
    from listing.services import artwork_groups as ag

    return ag.find_active_group_for_sku(engine, sku)


def resolve_combo_group_refs(engine, sku: str) -> tuple[Optional[int], list[str]]:
    """sku 是某活跃 combo 组的代表成员(有序首个)时返回 (group_id, other_member_skus);否则 (None, [])。"""
    sku = str(sku or "").strip()
    if not sku:
        return None, []
    group = _active_combo_group_for_sku(engine, sku)
    if not group or str(group.get("groupType") or "").lower() != "combo":
        return None, []
    members = [str(s).strip() for s in (group.get("skus") or []) if str(s).strip()]
    if not members or members[0] != sku:
        return None, []  
    return int(group["id"]), members[1:]


def is_non_representative_combo_member(engine, sku: str) -> bool:
    """sku 属于某 combo 组但不是代表成员(→ 不独立出图)。"""
    group = _active_combo_group_for_sku(engine, sku)
    if not group or str(group.get("groupType") or "").lower() != "combo":
        return False
    members = [str(s).strip() for s in (group.get("skus") or []) if str(s).strip()]
    return bool(members) and members[0] != str(sku or "").strip()


def enqueue_combo_group_job(
    db,
    engine,
    group_id,
    *,
    source: str,
    requested_by_id: Optional[int],
    requested_by_name: str,
) -> Optional[ProductOpsAiSkuState]:
    """运营派发 combo 组时,把代表成员的 SKU 状态置 queued(供自动出图路径挑走),
    其余成员置 SKIPPED。

    生成实际由 auto_ai_job.py 扫 ProductOpsAiSkuState.status == queued 驱动;
    ProductOpsAiGenerationJob 只是出图执行时的并发串行锁(run_with_generation_queue
    自插自认领),不是任务队列,这里不再往它插 job。

    非 combo 组 / 空组返回 None,不改状态。代表成员守卫:仅当当前处于「可入队」状态
    (无状态行,或 seen/skipped/waiting_input/failed)才置 queued;已在途
    (queued/generating)不动;已决策/已出图(pending_review/accepted/
    sent_to_artwork)不重复入队,返回 None。
    """
    from listing.services import artwork_groups as ag

    try:
        group = ag.get_group(engine, int(group_id))
    except LookupError:
        return None
    if not group or str(group.get("groupType") or "").lower() != "combo":
        return None
    members = [str(s).strip() for s in (group.get("skus") or []) if str(s).strip()]
    if not members:
        return None

    representative = members[0]
    now = datetime.now()

    rep_state = db.query(ProductOpsAiSkuState).filter(ProductOpsAiSkuState.sku == representative).first()
    result: Optional[ProductOpsAiSkuState] = None
    if rep_state is None:
        rep_state = ProductOpsAiSkuState(
            sku=representative,
            status=STATE_QUEUED,
            seen_at=now,
            auto_queued_at=now,
            last_error="",
        )
        db.add(rep_state)
        result = rep_state
    elif rep_state.status in _REPRESENTATIVE_ENQUEUABLE:
        rep_state.status = STATE_QUEUED
        rep_state.auto_queued_at = now
        rep_state.last_error = ""
        result = rep_state
    else:
        logger.info(
            "combo 组代表成员 %s 已处于 %s,跳过重复入队",
            representative, rep_state.status,
        )

    
    
    
    for member in members[1:]:
        state = db.query(ProductOpsAiSkuState).filter(ProductOpsAiSkuState.sku == member).first()
        if state is None:
            state = ProductOpsAiSkuState(sku=member, status=STATE_SKIPPED)
            db.add(state)
        elif state.status in _MEMBER_CLEANABLE:
            state.status = STATE_SKIPPED
        else:
            logger.warning(
                "combo 组成员 %s 已处于终态 %s,跳过置 SKIPPED(避免覆盖运营已处理结果)",
                member, state.status,
            )
            continue
        state.last_error = "组合组成员,整组合并出图(代表成员出图)"
        state.last_error_at = now
    db.commit()

    return result
