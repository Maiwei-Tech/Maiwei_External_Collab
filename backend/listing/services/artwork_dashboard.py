"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from listing.services.artwork_workload import factor_sql, group_factor_sql, public_workload

import json
import re
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import threading
import time

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import OperationalError
from local_image_store import local_product_url_regexp
from listing.db import mysql_error_code
from listing.services.image_cos import cos_url_regexp

from listing import constants as _constants
from listing.services import artwork_completion_dates as completion_dates
from listing.services.product_identity import identity_sql, visible_sql
from listing.services.artwork_trend_workdays import month_average_basis, monthly_average
from company_calendar.rules import is_workday
from listing.constants import (
    LISTING_ARTWORK_GROUP_MEMBERS_TABLE,
    LISTING_ARTWORK_GROUPS_TABLE,
    LISTING_ARTWORK_TASKS_TABLE,
    LISTING_PRODUCT_IMAGES_TABLE,
    LISTING_PRODUCT_MASTER_TABLE,
    LISTING_PRODUCT_EVENTS_TABLE,
    PRODUCTS_TABLE,
    sets_num,
)






_ARTWORK_MANAGER_CACHE_TTL_S = 45
_ARTWORK_MANAGER_CACHE_MAX = 120
_ARTWORK_DESIGNERS_CACHE_TTL_S = 60


_artwork_manager_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_artwork_designers_cache: Optional[Tuple[float, List[Dict[str, Any]]]] = None
_artwork_cache_lock = threading.Lock()
_ARTWORK_MANAGER_BUILD_WAIT_TIMEOUT_S = 90
_artwork_manager_build_events: Dict[str, threading.Event] = {}




_ARTWORK_SKUS_CACHE_TTL_S = 40
_ARTWORK_SKUS_CACHE_MAX = 200
_artwork_skus_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}




_ARTWORK_QUOTA_CACHE_TTL_S = 45
_artwork_quota_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def get_cached_artwork_skus(key: str) -> Optional[Dict[str, Any]]:
    with _artwork_cache_lock:
        hit = _artwork_skus_cache.get(key)
        if hit and hit[0] > time.time():
            return hit[1]
    return None


def put_cached_artwork_skus(key: str, data: Dict[str, Any]) -> None:
    with _artwork_cache_lock:
        if len(_artwork_skus_cache) >= _ARTWORK_SKUS_CACHE_MAX:
            _artwork_skus_cache.clear()
        _artwork_skus_cache[key] = (time.time() + _ARTWORK_SKUS_CACHE_TTL_S, data)


def get_cached_artwork_quota(month: str) -> Optional[Dict[str, Any]]:
    with _artwork_cache_lock:
        hit = _artwork_quota_cache.get(month)
        if hit and hit[0] > time.time():
            return hit[1]
    return None


def put_cached_artwork_quota(month: str, data: Dict[str, Any]) -> None:
    with _artwork_cache_lock:
        if len(_artwork_quota_cache) > 36:  
            _artwork_quota_cache.clear()
        _artwork_quota_cache[month] = (time.time() + _ARTWORK_QUOTA_CACHE_TTL_S, data)


IMAGE_BED_URL_REGEXP = (
    r"(^https?://([^/]+\.)?"
    r"(superbed\.cc|imgdb\.cc|imgdb\.cn|imgdd\.cc|imgos\.cn)(/|$))"
    "|(?-i:" + local_product_url_regexp() + ")"
    "|(?-i:" + cos_url_regexp() + ")"
)


def _image_bed_url_sql(url_expr: str) -> str:
    return f"({url_expr} REGEXP '{IMAGE_BED_URL_REGEXP}')"


def _main_image_url_expr(
    sku_expr: str = "t.sku",
    *,
    master_alias: str = "m",
    product_alias: str = "pl",
) -> str:
    
    
    
    image_match = _image_sku_match("pi_main", sku_expr)
    return (
        "COALESCE("
        f"(SELECT pi_main.image_url FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_main "
        f"WHERE {image_match} "
        "AND pi_main.image_type = 'main' "
        "AND COALESCE(pi_main.status, 'success') = 'success' "
        "AND pi_main.image_url IS NOT NULL AND CHAR_LENGTH(TRIM(pi_main.image_url)) > 0 "
        f"AND {_image_bed_url_sql('pi_main.image_url')} "
        "ORDER BY pi_main.is_primary DESC, pi_main.sort_order ASC, pi_main.updated_at DESC, pi_main.id DESC "
        "LIMIT 1), "
        f"CASE WHEN {_image_bed_url_sql(f'{master_alias}.main_image_url')} "
        f"THEN {master_alias}.main_image_url ELSE NULL END, "
        f"CASE WHEN {_image_bed_url_sql(f'{product_alias}.pic_url')} "
        f"THEN {product_alias}.pic_url ELSE NULL END, "
        
        
        f"CASE WHEN ({master_alias}.main_image_url LIKE 'http%' "
        f"AND {master_alias}.main_image_url NOT LIKE '%open.feishu.cn%' "
        f"AND {master_alias}.main_image_url NOT LIKE '%larksuite%') "
        f"THEN {master_alias}.main_image_url ELSE NULL END, "
        f"CASE WHEN ({product_alias}.pic_url LIKE 'http%' "
        f"AND {product_alias}.pic_url NOT LIKE '%open.feishu.cn%' "
        f"AND {product_alias}.pic_url NOT LIKE '%larksuite%') "
        f"THEN {product_alias}.pic_url ELSE NULL END, "
        
        f"CASE WHEN {sku_expr} REGEXP '-[0-9]+$' THEN COALESCE("
        f"(SELECT pi_root.image_url FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_root "
        f"WHERE pi_root.sku = {_root_sku_expr(sku_expr)} AND pi_root.image_type = 'main' "
        "AND COALESCE(pi_root.status, 'success') = 'success' "
        "AND pi_root.image_url IS NOT NULL AND CHAR_LENGTH(TRIM(pi_root.image_url)) > 0 "
        f"AND {_image_bed_url_sql('pi_root.image_url')} "
        "ORDER BY pi_root.is_primary DESC, pi_root.sort_order ASC, pi_root.id DESC LIMIT 1), "
        f"(SELECT m_root.main_image_url FROM {LISTING_PRODUCT_MASTER_TABLE} m_root "
        f"WHERE m_root.sku = {_root_sku_expr(sku_expr)} "
        "AND m_root.main_image_url LIKE 'http%' "
        "AND m_root.main_image_url NOT LIKE '%open.feishu.cn%' "
        "AND m_root.main_image_url NOT LIKE '%larksuite%' LIMIT 1), "
        f"(SELECT p_root.pic_url FROM {PRODUCTS_TABLE} p_root "
        f"WHERE p_root.sku = {_root_sku_expr(sku_expr)} COLLATE utf8mb4_0900_ai_ci "
        "AND p_root.pic_url LIKE 'http%' "
        "AND p_root.pic_url NOT LIKE '%open.feishu.cn%' "
        "AND p_root.pic_url NOT LIKE '%larksuite%' LIMIT 1)"
        ") ELSE NULL END)"
    )


def _main_images_json_expr(
    sku_expr: str = "t.sku",
    *,
    master_alias: str = "m",
    product_alias: str = "pl",
) -> str:
    main_url_expr = _main_image_url_expr(
        sku_expr,
        master_alias=master_alias,
        product_alias=product_alias,
    )
    return (
        f"CASE WHEN {main_url_expr} IS NOT NULL "
        f"THEN CAST(JSON_ARRAY({main_url_expr}) AS CHAR) "
        "ELSE NULL END"
    )


def _artwork_cache_key(**params: Any) -> str:
    """规范化 cache key:对参数排序拼接,跨 developer/group/month/sort/page 都不同 key。"""
    ordered = sorted(params.items())
    return "|".join(f"{k}={v}" for k, v in ordered)


def get_cached_artwork_manager(key: str) -> Optional[Dict[str, Any]]:
    with _artwork_cache_lock:
        cached = _artwork_manager_cache.get(key)
        if not cached:
            return None
        expires_at, data = cached
        if expires_at <= time.time():
            _artwork_manager_cache.pop(key, None)
            return None
        return data


def set_cached_artwork_manager(key: str, data: Dict[str, Any]) -> None:
    with _artwork_cache_lock:
        _artwork_manager_cache[key] = (time.time() + _ARTWORK_MANAGER_CACHE_TTL_S, data)
        
        if len(_artwork_manager_cache) > _ARTWORK_MANAGER_CACHE_MAX:
            oldest = min(_artwork_manager_cache.items(), key=lambda x: x[1][0])[0]
            _artwork_manager_cache.pop(oldest, None)


def _begin_artwork_manager_build(key: str) -> Tuple[bool, threading.Event]:
    with _artwork_cache_lock:
        event = _artwork_manager_build_events.get(key)
        if event is None:
            event = threading.Event()
            _artwork_manager_build_events[key] = event
            return True, event
        return False, event


def _wait_for_artwork_manager_build(
    key: str,
    event: threading.Event,
    *,
    timeout_s: float = _ARTWORK_MANAGER_BUILD_WAIT_TIMEOUT_S,
) -> Optional[Dict[str, Any]]:
    event.wait(timeout_s)
    return get_cached_artwork_manager(key)


def _finish_artwork_manager_build(key: str, event: threading.Event) -> None:
    with _artwork_cache_lock:
        current = _artwork_manager_build_events.get(key)
        if current is event:
            _artwork_manager_build_events.pop(key, None)
    event.set()


def clear_artwork_caches() -> None:
    """分配 designer / 改 artwork_required / 上传完成时调用,确保下次拉到最新数据。"""
    global _artwork_designers_cache
    with _artwork_cache_lock:
        _artwork_manager_cache.clear()
        _artwork_skus_cache.clear()
        _artwork_quota_cache.clear()
        _artwork_designers_cache = None
        build_events = list(_artwork_manager_build_events.values())
        _artwork_manager_build_events.clear()
    for event in build_events:
        event.set()
    
    from listing import queries
    with queries._products_page_cache_lock:
        queries._products_page_cache.clear()


def clear_artwork_quota_cache() -> None:
    """仅失效「图片数量明细」月度缓存(手填配额 upsert/导入后调用,不动其它缓存)。"""
    with _artwork_cache_lock:
        _artwork_quota_cache.clear()



ARTWORK_EXCLUDED_DESIGNERS = {"演示人员047", "演示人员001", "演示人员018", "演示人员005"}  
ARTWORK_INVALID_DESIGNER_PLACEHOLDERS = {"不做", "先不做", "无", "未分配", "待分配"}
ARTWORK_ACTIVE_DESIGNERS = ("演示人员027", "演示人员038", "演示人员002", "演示人员034", "演示人员044")
ARTWORK_DESIGNER_DISPLAY_NAMES = {"演示人员034": "演示人员034 (Max)"}
PRODUCT_SKU_COLLATION = "utf8mb4_0900_ai_ci"


def _product_sku_join(product_col: str, unified_col: str) -> str:
    alias = product_col.rsplit(".", 1)[0]
    return (f"{product_col} = {unified_col} COLLATE {PRODUCT_SKU_COLLATION} "
            f"AND {identity_sql(alias)}")


def artwork_designer_display_name(name: str) -> str:
    return ARTWORK_DESIGNER_DISPLAY_NAMES.get(name, name)


PRODUCT_SKU_JOIN_EXPR = _product_sku_join("pl.sku", "t.sku")
INVALID_DESIGNER_SQL = "('不做','先不做','无','未分配','待分配')"
EXCLUDED_DESIGNER_SQL = "('不做','先不做','无','未分配','待分配','演示人员001','演示人员018','演示人员005')"
ARTWORK_DONE_STATUS_SQL = "('done','completed','已完成','已发送')"
ARTWORK_NOT_REQUIRED_STATUS_SQL = "('not_required','无需作图','returned','已打回')"



ARTWORK_AGED_BACKLOG_DAYS = 7


def _root_sku_expr(sku_expr: str) -> str:
    return (
        f"(CASE WHEN {sku_expr} REGEXP '-[0-9]+$' "
        f"THEN REGEXP_REPLACE({sku_expr}, '-[0-9]+$', '') "
        f"ELSE {sku_expr} END)"
    )


def _parent_sku_exists_sql(sku_expr: str) -> str:
    root_expr = _root_sku_expr(sku_expr)
    return (
        "("
        f"{sku_expr} REGEXP '-[0-9]+$' "
        f"AND {root_expr} <> {sku_expr} "
        f"AND (EXISTS (SELECT 1 FROM {LISTING_PRODUCT_MASTER_TABLE} m_parent "
        f"WHERE m_parent.sku = {root_expr} LIMIT 1) "
        f"OR EXISTS (SELECT 1 FROM {LISTING_ARTWORK_TASKS_TABLE} t_parent "
        f"WHERE t_parent.sku = {root_expr} LIMIT 1))"
        ")"
    )


def _combo_child_expr(sku_expr: str = "t.sku") -> str:
    """sku 是 -N 子件,且其 ROOT 是组合产品(master/products is_combo=1)时为真。

    旧组合共用交付只计父件；主管逐款预估的显式变体组可按独立交付计套，
    例外由 _artwork_physical_contribution_sql 校验，本函数只识别原生子件。
    变体(同款/颜色)的 -N 子件 root 非组合 → 不归零,各自照常计套。
    等值相关子查询走 sku 索引,勿改成 OR 谓词(292s 慢查询前车之鉴)。
    """
    root_expr = _root_sku_expr(sku_expr)
    return (
        "("
        f"{sku_expr} REGEXP '-[0-9]+$' AND {root_expr} <> {sku_expr} "
        f"AND (EXISTS (SELECT 1 FROM {LISTING_PRODUCT_MASTER_TABLE} m_combo "
        f"WHERE m_combo.sku = {root_expr} AND COALESCE(m_combo.is_combo, 0) = 1 LIMIT 1) "
        f"OR EXISTS (SELECT 1 FROM {PRODUCTS_TABLE} p_combo "
        f"WHERE p_combo.sku = {root_expr} COLLATE utf8mb4_0900_ai_ci "
        "AND COALESCE(p_combo.is_combo, 0) = 1 LIMIT 1))"
        ")"
    )





_PER_MEMBER_SETS_FROM = "2026-08-01"


def _artwork_completed_sets_sql() -> str:
    """See the collaboration README for environment and data scope."""
    return (
        "CASE WHEN COALESCE(t.completed_sets, m.image_completed_sets) IS NULL THEN 1 "
        "ELSE GREATEST(COALESCE(t.completed_sets, m.image_completed_sets) - COALESCE(t.credited_sets, 0), 0) END"
    )


def _variant_group_of(sku_expr: str = "t.sku") -> str:
    """See the collaboration README for environment and data scope."""
    return (
        f"(SELECT vg_m.group_id FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} vg_m "
        f"JOIN {LISTING_ARTWORK_GROUPS_TABLE} vg_g ON vg_g.id = vg_m.group_id "
        f"WHERE vg_m.sku = {sku_expr} "
        f"AND COALESCE(vg_g.status, 'active') = 'active' "
        f"AND vg_g.group_type IN ('variant', 'comboVariant', 'variant_shared') LIMIT 1)"
    )


def _variant_group_primary_sku(group_expr: str) -> str:
    """一个变体组里代表整组计套的那个成员(sort_order 最小,并列时取 sku 最小)。"""
    return (
        f"(SELECT vg_p.sku FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} vg_p "
        f"WHERE vg_p.group_id = {group_expr} "
        f"ORDER BY vg_p.sort_order, vg_p.sku LIMIT 1)"
    )


def _variant_group_is_split(group_expr: str) -> str:
    """See the collaboration README for environment and data scope."""
    return (
        f"(SELECT CASE WHEN "
        f"  ABS(COALESCE(SUM(COALESCE(vg_t.required_sets, vg_m2.artwork_required_sets)), -1) "
        f"      - COALESCE(vg_g2.required_sets, 0)) < 0.01 "
        
        
        
        
        
        
        
        
        
        
        
        
        f"  OR (COALESCE(vg_g2.completed_sets, 0) > 0 AND "
        f"      ABS(COALESCE(SUM(vg_t.completed_sets), -1) "
        f"          - COALESCE(vg_g2.completed_sets, 0)) < 0.01) "
        f"THEN 1 ELSE 0 END "
        f"FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} vg_mm "
        f"JOIN {LISTING_ARTWORK_GROUPS_TABLE} vg_g2 ON vg_g2.id = vg_mm.group_id "
        f"LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} vg_t ON vg_t.sku = vg_mm.sku "
        f"LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} vg_m2 ON vg_m2.sku = vg_mm.sku "
        f"WHERE vg_mm.group_id = {group_expr} "
        f"GROUP BY vg_g2.id, vg_g2.required_sets, vg_g2.completed_sets)"
    )
def _artwork_set_contribution_sql(sku_expr: str = "t.sku") -> str:
    """Performance only; frozen contributions and manual audits are already weighted."""
    physical = _artwork_physical_contribution_sql(sku_expr)
    return (
        "CASE WHEN t.audited_sets IS NOT NULL THEN t.audited_sets "
        "WHEN JSON_EXTRACT(t.source_json, '$.revision_base_sets') IS NOT NULL "
        "THEN CAST(JSON_EXTRACT(t.source_json, '$.revision_base_sets') AS DECIMAL(12,3)) "
        f"ELSE ({physical}) * {factor_sql()} END"
    )


def _group_only_contribution_sql(sku_expr: str) -> str:
    """Recover group-only uploads without replacing independent member quantities.

    Combos count once; a complete manager-estimated variant allocation uses its
    member shares, including zero. Matching owner, time and estimate version
    keeps unrelated history, audits, frozen revisions and credits outside it.
    """
    member_time = "COALESCE(cg_t.image_uploaded_at, cg_p.image_uploaded_at, cg_t.completed_at)"
    return (
        "(SELECT CASE WHEN cg.group_type = 'variant' "
        "THEN COALESCE(t.required_sets, m.artwork_required_sets) WHEN "
        f"{sku_expr} = (SELECT cg_rep.sku FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} cg_rep "
        "WHERE cg_rep.group_id = cg.id ORDER BY cg_rep.sort_order, cg_rep.sku LIMIT 1) "
        "THEN cg.completed_sets ELSE 0 END "
        f"FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} cg_m "
        f"JOIN {LISTING_ARTWORK_GROUPS_TABLE} cg ON cg.id = cg_m.group_id "
        f"WHERE cg_m.sku = {sku_expr} AND cg.status = 'active' "
        "AND cg.group_type IN ('combo', 'variant') AND cg.task_status = 'done' "
        "AND cg.completed_sets IS NOT NULL AND cg.completed_at IS NOT NULL "
        "AND TRIM(COALESCE(cg.designer, '')) <> '' "
        "AND (cg.group_type = 'combo' OR ("
        "JSON_EXTRACT(t.source_json, '$.artwork_estimate.pending') = false "
        "AND JSON_EXTRACT(t.source_json, '$.artwork_estimate.version') IS NOT NULL "
        "AND cg.completed_sets = cg.required_sets "
        "AND ABS((SELECT SUM(COALESCE(cg_alloc_t.required_sets, cg_alloc_p.artwork_required_sets)) "
        f"FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} cg_alloc "
        f"JOIN {LISTING_ARTWORK_TASKS_TABLE} cg_alloc_t ON cg_alloc_t.sku = cg_alloc.sku "
        f"LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} cg_alloc_p ON cg_alloc_p.sku = cg_alloc.sku "
        "WHERE cg_alloc.group_id = cg.id) - cg.completed_sets) < 0.001)) "
        "AND NOT EXISTS ("
        f"SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} cg_all "
        f"LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} cg_t ON cg_t.sku = cg_all.sku "
        f"LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} cg_p ON cg_p.sku = cg_all.sku "
        "WHERE cg_all.group_id = cg.id AND ("
        "cg_t.completed_sets IS NOT NULL OR cg_p.image_completed_sets IS NOT NULL "
        "OR cg_t.audited_sets IS NOT NULL "
        "OR JSON_EXTRACT(cg_t.source_json, '$.revision_base_sets') IS NOT NULL "
        "OR COALESCE(cg_t.credited_sets, 0) <> 0 "
        "OR TRIM(COALESCE(cg_t.designer, '')) <> TRIM(cg.designer) "
        f"OR {member_time} IS NULL OR {member_time} <> cg.completed_at"
        " OR (cg.group_type = 'variant' AND ("
        "COALESCE(cg_t.required_sets, cg_p.artwork_required_sets) IS NULL "
        "OR COALESCE(cg_t.required_sets, cg_p.artwork_required_sets) < 0 "
        "OR JSON_EXTRACT(cg_t.source_json, '$.artwork_estimate.pending') IS NULL "
        "OR JSON_EXTRACT(cg_t.source_json, '$.artwork_estimate.pending') <> false "
        "OR JSON_EXTRACT(cg_t.source_json, '$.artwork_estimate.version') IS NULL "
        "OR JSON_EXTRACT(cg_t.source_json, '$.artwork_estimate.version') "
        "<> JSON_EXTRACT(t.source_json, '$.artwork_estimate.version')))"
        ")) LIMIT 1)"
    )


def _artwork_physical_contribution_sql(sku_expr: str = "t.sku") -> str:
    """See the collaboration README for environment and data scope."""
    grp = _variant_group_of(sku_expr)
    split = _variant_group_is_split(grp)
    per_row = _artwork_completed_sets_sql()
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    group_sets = (
        f"CASE WHEN (SELECT vg_st.task_status FROM {LISTING_ARTWORK_GROUPS_TABLE} vg_st "
        f"WHERE vg_st.id = {grp}) = 'done' "
        f"THEN COALESCE(NULLIF((SELECT vg_s.completed_sets FROM {LISTING_ARTWORK_GROUPS_TABLE} vg_s "
        f"WHERE vg_s.id = {grp}), 0), "
        f"(SELECT vg_r.required_sets FROM {LISTING_ARTWORK_GROUPS_TABLE} vg_r "
        f"WHERE vg_r.id = {grp}), {per_row}) "
        f"ELSE COALESCE((SELECT vg_s2.completed_sets FROM {LISTING_ARTWORK_GROUPS_TABLE} vg_s2 "
        f"WHERE vg_s2.id = {grp}), 0) END"
    )
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    own_art = (
        f"EXISTS(SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} vg_ai "
        f"WHERE vg_ai.sku = {sku_expr} AND vg_ai.image_type = 'artwork')"
    )
    
    own_art_members = (
        f"(SELECT COUNT(*) FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} vg_cm "
        f"WHERE vg_cm.group_id = {grp} "
        f"AND EXISTS(SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} vg_ci "
        f"WHERE vg_ci.sku = vg_cm.sku AND vg_ci.image_type = 'artwork'))"
    )
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    members_differ = (
        f"(SELECT CASE WHEN COUNT(*) >= 2 "
        f"AND MIN(COALESCE(vg_dt.completed_sets, 0)) > 0 "
        f"AND MIN(COALESCE(vg_dt.completed_sets, 0)) <> MAX(COALESCE(vg_dt.completed_sets, 0)) "
        f"THEN 1 ELSE 0 END "
        f"FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} vg_dm "
        f"LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} vg_dt ON vg_dt.sku = vg_dm.sku "
        f"WHERE vg_dm.group_id = {grp} "
        f"AND EXISTS(SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} vg_di "
        f"WHERE vg_di.sku = vg_dm.sku AND vg_di.image_type = 'artwork'))"
    )
    group_has_no_number = (
        f"(SELECT CASE WHEN vg_ds.task_status <> 'done' "
        f"AND COALESCE(vg_ds.completed_sets, 0) = 0 THEN 1 ELSE 0 END "
        f"FROM {LISTING_ARTWORK_GROUPS_TABLE} vg_ds WHERE vg_ds.id = {grp})"
    )
    return (
        "CASE "
        
        
        
        
        
        
        
        
        
        
        
        
        
        
        
        
        
        
        "WHEN t.audited_sets IS NOT NULL THEN t.audited_sets "
        
        "WHEN JSON_EXTRACT(t.source_json, '$.revision_base_sets') IS NOT NULL "
        "THEN CAST(JSON_EXTRACT(t.source_json, '$.revision_base_sets') AS DECIMAL(12,3)) "
        
        
        f"ELSE COALESCE({_group_only_contribution_sql(sku_expr)}, CASE "
        
        
        f"WHEN {_combo_child_expr(sku_expr)} THEN CASE WHEN "
        "JSON_EXTRACT(t.source_json, '$.artwork_estimate.pending') = false "
        "AND JSON_EXTRACT(t.source_json, '$.artwork_estimate.version') IS NOT NULL "
        f"AND (SELECT vg_kind.group_type FROM {LISTING_ARTWORK_GROUPS_TABLE} vg_kind "
        f"WHERE vg_kind.id = {grp}) = 'variant' AND {split} = 1 "
        "AND COALESCE(t.completed_sets, m.image_completed_sets) IS NOT NULL "
        f"AND {own_art} THEN {per_row} ELSE 0 END "
        
        f"WHEN {grp} IS NULL THEN {per_row} "
        
        f"WHEN (SELECT vg_shared.group_type FROM {LISTING_ARTWORK_GROUPS_TABLE} vg_shared "
        f"WHERE vg_shared.id = {grp}) = 'variant_shared' "
        f"THEN CASE WHEN {sku_expr} = {_variant_group_primary_sku(grp)} "
        f"THEN GREATEST({group_sets} - COALESCE(t.credited_sets, 0), 0) ELSE 0 END "
        
        f"WHEN {split} = 1 THEN {per_row} "
        
        
        f"WHEN t.image_uploaded_at >= '{_PER_MEMBER_SETS_FROM}' "
        f"AND {own_art} AND {per_row} > 0 "
        f"AND ({members_differ} = 1 OR {group_has_no_number} = 1) "
        f"THEN {per_row} "
        
        f"WHEN t.image_uploaded_at >= '{_PER_MEMBER_SETS_FROM}' "
        f"AND {own_art_members} > {group_sets} AND {own_art} "
        f"THEN CASE WHEN {per_row} = 0 THEN 0 ELSE 1 END "
        
        f"WHEN {sku_expr} <> {_variant_group_primary_sku(grp)} THEN 0 "
        
        
        
        
        
        
        
        
        
        
        f"ELSE GREATEST({group_sets} - COALESCE(t.credited_sets, 0), 0) END) END"
    )


def _image_sku_match(image_alias: str, sku_expr: str) -> str:
    return f"{image_alias}.sku = {sku_expr}"


def _image_sku_match_with_parent(image_alias: str, sku_expr: str) -> str:
    root_expr = _root_sku_expr(sku_expr)
    parent_exists = _parent_sku_exists_sql(sku_expr)
    return (
        "("
        f"{image_alias}.sku = {sku_expr} "
        f"OR ({parent_exists} AND {image_alias}.sku = {root_expr})"
        ")"
    )


def _artwork_done_image_expr(sku_expr: str = "t.sku") -> str:
    image_match = _image_sku_match("pi_done", sku_expr)
    return (
        "("
        f"EXISTS (SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_done "
        f"WHERE {image_match} "
        "AND pi_done.image_type = 'artwork' "
        "AND COALESCE(pi_done.status, 'success') = 'success' "
        "AND pi_done.image_url IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(pi_done.image_url)) > 0 "
        f"AND pi_done.image_url REGEXP '{IMAGE_BED_URL_REGEXP}' LIMIT 1)"
        ")"
    )


def _artwork_image_evidence_expr(sku_expr: str = "t.sku") -> str:
    image_match = _image_sku_match("pi_state", sku_expr)
    return (
        "("
        f"EXISTS (SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_state "
        f"WHERE {image_match} "
        "AND pi_state.image_type = 'artwork' "
        "AND COALESCE(pi_state.status, 'success') = 'success' "
        "AND pi_state.image_url IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(pi_state.image_url)) > 0 "
        f"AND pi_state.image_url REGEXP '{IMAGE_BED_URL_REGEXP}' "
        "LIMIT 1)"
        ")"
    )


def _artwork_revision_pending_expr(task_alias: str = "t", master_alias: str = "m") -> str:
    """Explicit new demand vetoes old completion evidence, not historical output."""
    return f"(COALESCE({task_alias}.task_status, {master_alias}.artwork_status, '') = 'revision_pending')"


def _sku_revision_pending_expr(sku_expr: str) -> str:
    """Self-contained pending check for group queries without outer task aliases."""
    return (
        f"EXISTS (SELECT 1 FROM {LISTING_ARTWORK_TASKS_TABLE} t_rp "
        f"LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m_rp ON m_rp.sku = t_rp.sku "
        f"WHERE t_rp.sku = {sku_expr} "
        f"AND {_artwork_revision_pending_expr('t_rp', 'm_rp')} LIMIT 1)"
    )


def _combo_child_in_parent_association_expr(sku_expr: str = "t.sku") -> str:
    """Hide ungrouped components represented by an actively associated combo parent."""
    root_expr = _root_sku_expr(sku_expr)
    return (
        f"({_combo_child_expr(sku_expr)} "
        "AND EXISTS (SELECT 1 FROM listing_artwork_group_members gm_parent "
        "JOIN listing_artwork_groups g_parent ON g_parent.id = gm_parent.group_id "
        f"WHERE gm_parent.sku = {root_expr} AND g_parent.status = 'active') "
        "AND NOT EXISTS (SELECT 1 FROM listing_artwork_group_members gm_child "
        "JOIN listing_artwork_groups g_child ON g_child.id = gm_child.group_id "
        f"WHERE gm_child.sku = {sku_expr} AND g_child.status = 'active'))"
    )


def _artwork_done_state_expr(
    sku_expr: str = "t.sku",
    *,
    task_alias: str = "t",
    master_alias: str = "m",
) -> str:
    direct_done = (
        "("
        f"COALESCE({task_alias}.image_uploaded_at, {master_alias}.image_uploaded_at) IS NOT NULL "
        f"OR {task_alias}.completed_at IS NOT NULL "
        f"OR COALESCE({task_alias}.task_status, {master_alias}.artwork_status) "
        f"IN {ARTWORK_DONE_STATUS_SQL}"
        ")"
    )
    image_evidence = _artwork_image_evidence_expr(sku_expr)
    pending = _artwork_revision_pending_expr(task_alias, master_alias)
    return f"(NOT {pending} AND ({direct_done} OR {image_evidence}))"


def _artwork_timeline_expr(task_alias: str = "t", master_alias: str = "m") -> str:
    return (
        f"CASE WHEN {_artwork_revision_pending_expr(task_alias, master_alias)} "
        f"THEN COALESCE({task_alias}.confirmed_at, {task_alias}.updated_at, {master_alias}.updated_at) "
        "ELSE "
        f"COALESCE({task_alias}.assigned_at, {task_alias}.confirmed_at, "
        f"{task_alias}.created_at, {master_alias}.created_at) END"
    )


def _artwork_current_year_expr(timeline_expr: str) -> str:
    return f"({timeline_expr} IS NULL OR {timeline_expr} >= DATE_FORMAT(CURDATE(), '%Y-01-01'))"


def _artwork_stale_not_required_expr(done_expr: str, timeline_expr: str) -> str:
    return (
        "("
        f"NOT ({done_expr}) "
        f"AND NOT {_artwork_revision_pending_expr()} "
        f"AND {timeline_expr} IS NOT NULL "
        f"AND {timeline_expr} < DATE_SUB(NOW(), INTERVAL 60 DAY)"
        ")"
    )


def _group_already_done_expr(sku_expr: str = "t.sku") -> str:
    """See the collaboration README for environment and data scope."""
    return (
        f"(NOT {_sku_revision_pending_expr(sku_expr)} AND EXISTS ("
        f"SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm_done "
        f"JOIN {LISTING_ARTWORK_GROUPS_TABLE} g_done ON g_done.id = gm_done.group_id "
        f"WHERE gm_done.sku = {sku_expr} AND g_done.task_status = 'done' LIMIT 1"
        "))"
    )


def _in_any_artwork_group_expr(sku_expr: str = "t.sku") -> str:
    """SKU 是某个显式关联组的成员 —— 即美工端会给它单独出一张组卡。"""
    return (
        "EXISTS ("
        f"SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm_any "
        f"WHERE gm_any.sku = {sku_expr} LIMIT 1"
        ")"
    )


def _empty_designer_load() -> Dict[str, Any]:
    """designerLoad 的空槽位 —— 键必须与 designer_load_sql 的产出一一对应,
    否则前端会读到 undefined(加字段时这里跟着加)。"""
    return {
        "assignedTotal": 0,
        "inHand": 0,
        "inHandCards": 0,
        "inHandSets": 0,
        "monthSets": 0,
        "monthSkus": 0,
        "agedBacklog": 0,
        
        "dailyRate": 0.0,
        "rateSource": "unknown",
        "rateWorkdays": 0,
        "inHandDays": None,
    }


def _elapsed_workdays_this_month(today: Optional[date] = None) -> int:
    """本月已过去的工作日数(周一~周五,含今天)。

    ★ 只数周末,不读公司日历:节假日表在**门户 PG** 而这里是业务库 MySQL,
      跨库 JOIN 不了;而且那张表只存例外、「周末休息」这条默认规则的唯一实现
      在前端 TS 里。为了一个「大致的日均」去跨库读日历不划算 ——
      少算几天节假日只会让日均**偏低**、折算天数偏高,方向是保守的(倾向于
      判定「这个人比较忙」),不会把活往忙人身上推。
    """
    d = today or date.today()
    n = 0
    for day in range(1, d.day + 1):
        if date(d.year, d.month, day).weekday() < 5:
            n += 1
    return max(n, 1)


def _attach_throughput(designers_out: List[Dict[str, Any]]) -> None:
    """See the collaboration README for environment and data scope."""
    wd = _elapsed_workdays_this_month()
    rates = []
    for d in designers_out:
        r = float(d.get("monthSets") or 0) / wd
        if r > 0:
            rates.append(r)
    team_rate = round(sum(rates) / len(rates), 2) if rates else 0.0

    for d in designers_out:
        own = round(float(d.get("monthSets") or 0) / wd, 2)
        if wd >= 3 and own > 0:
            rate, src = own, "self"
        elif team_rate > 0:
            rate, src = team_rate, "team_avg"
        else:
            rate, src = 0.0, "unknown"
        d["dailyRate"] = rate
        d["rateSource"] = src
        d["rateWorkdays"] = wd
        sets = float(d.get("inHandSets") or 0)
        
        d["inHandDays"] = round(sets / rate, 1) if rate > 0 else None


def aged_backlog_for_designer(engine, designer: str, days: int = ARTWORK_AGED_BACKLOG_DAYS) -> int:
    """See the collaboration README for environment and data scope."""
    name = (designer or "").strip()
    if not name:
        return 0
    done = _artwork_done_state_expr("t.sku")
    timeline = _artwork_timeline_expr("t", "m")
    stale = _artwork_stale_not_required_expr(done, timeline)
    sql = text(
        f"SELECT COUNT(*) FROM {LISTING_ARTWORK_TASKS_TABLE} t "
        f"LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku "
        "WHERE t.designer = :d "
        f"AND NOT {done} AND NOT {stale} "
        f"AND NOT {_folded_into_parent_expr('t.sku')} "
        f"AND NOT {_group_already_done_expr('t.sku')} "
        "AND COALESCE(t.artwork_required, m.artwork_required, 1) = 1 "
        f"AND COALESCE(t.task_status, m.artwork_status, '') NOT IN {ARTWORK_NOT_REQUIRED_STATUS_SQL} "
        "AND t.assigned_at IS NOT NULL "
        f"AND t.assigned_at < NOW() - INTERVAL {int(days)} DAY"
    )
    try:
        with engine.connect() as conn:
            return int(conn.execute(sql, {"d": name}).scalar() or 0)
    except Exception as exc:  # noqa: BLE001
        print(f"[artwork] aged_backlog_for_designer failed: {exc}")
        return 0


def _artwork_required_sets_sql(task_alias: str = "t", master_alias: str = "m") -> str:
    """New requests show no estimate; legacy missing values keep their old fallback."""
    return (f"CASE WHEN JSON_UNQUOTE(JSON_EXTRACT({task_alias}.source_json, "
            "'$.artwork_estimate.pending')) IN ('true','1') "
            f"AND {task_alias}.required_sets IS NULL THEN 0 "
            f"ELSE COALESCE({task_alias}.required_sets, {master_alias}.artwork_required_sets, 1) END")


def _artwork_outstanding_sets_sql(task_alias: str = "t", master_alias: str = "m") -> str:
    """Pending demand uses the physical deficit, never net performance credits."""
    from listing.services.artwork_groups import _member_revision_completed_sets_sql
    required = _artwork_required_sets_sql(task_alias, master_alias)
    return (
        f"CASE WHEN {_artwork_revision_pending_expr(task_alias, master_alias)} "
        f"THEN GREATEST({required} - ({_member_revision_completed_sets_sql(task_alias, master_alias)}), 0) "
        f"ELSE {required} END"
    )


def _member_done_expr(sku_expr: str) -> str:
    """某个 SKU 是否已出图 —— **自带 JOIN 版**,可用在没有 t/m 别名的查询里。

    口径与 `artwork_groups._fetch_member_done_skus`(组卡判定的权威实现)逐条对齐:
    任务/主表有 image_uploaded_at / completed_at / done 状态,**或** 图片表有图床 artwork 图。
    revision_pending overrides both timestamps and image evidence.
    """
    return (
        f"(NOT {_sku_revision_pending_expr(sku_expr)} AND ("
        f"EXISTS (SELECT 1 FROM {LISTING_ARTWORK_TASKS_TABLE} t_md "
        f"LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m_md ON m_md.sku = t_md.sku "
        f"WHERE t_md.sku = {sku_expr} AND ("
        "COALESCE(t_md.image_uploaded_at, m_md.image_uploaded_at) IS NOT NULL "
        "OR t_md.completed_at IS NOT NULL "
        f"OR COALESCE(t_md.task_status, m_md.artwork_status) IN {ARTWORK_DONE_STATUS_SQL}"
        ") LIMIT 1)"
        f" OR {_artwork_image_evidence_expr(sku_expr)}"
        "))"
    )


def _group_revision_pending_expr(group_alias: str = "g") -> str:
    return (
        f"EXISTS (SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm_rp "
        f"WHERE gm_rp.group_id = {group_alias}.id "
        f"AND {_sku_revision_pending_expr('gm_rp.sku')} LIMIT 1)"
    )


def _group_outstanding_sets_sql(group_alias: str = "g") -> str:
    """A reopened group is one card containing its explicitly pending deficits."""
    remaining = _artwork_outstanding_sets_sql('t_gr', 'm_gr')
    independent = (
        f"{group_alias}.group_type = 'variant' AND "
        "COALESCE(JSON_EXTRACT(t_gr.source_json, '$.revision_physical_base_independent'), 0) = 1"
    )
    shared_remaining = f"CASE WHEN {independent} THEN NULL ELSE {remaining} END"
    return (
        f"CASE WHEN {_group_revision_pending_expr(group_alias)} THEN "
        
        f"(SELECT COALESCE(SUM(CASE WHEN {independent} THEN {remaining} ELSE 0 END), 0) + "
        f"CASE WHEN COALESCE({group_alias}.completed_sets, 0) > 0 "
        f"AND MIN(CASE WHEN {independent} THEN NULL "
        "ELSE COALESCE(t_gr.completed_sets, m_gr.image_completed_sets, 0) END) = 0 "
        f"THEN COALESCE(MAX({shared_remaining}), 0) ELSE COALESCE(SUM({shared_remaining}), 0) END "
        f"FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm_gr "
        f"JOIN {LISTING_ARTWORK_TASKS_TABLE} t_gr ON t_gr.sku = gm_gr.sku "
        f"LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m_gr ON m_gr.sku = t_gr.sku "
        f"WHERE gm_gr.group_id = {group_alias}.id "
        f"AND {_artwork_revision_pending_expr('t_gr', 'm_gr')}) "
        f"ELSE COALESCE({group_alias}.required_sets, 1) END"
    )


def _group_not_done_expr(group_alias: str = "g") -> str:
    """关联组尚未交图 —— 与美工端 `artwork_groups.group_done_from_members` 取反同口径:
    组行不是 done,**且**至少还有一个成员自身没出图。

    ★ 只判 `task_status <> 'done'` 不够:全员都传完图、但组行没回写 done 的,
    美工端 `group_done_from_members` 判定为已完成,这里也必须算完成,否则又对不上。
    An explicitly reopened member takes precedence over the historical group status.
    """
    return (
        f"({_group_revision_pending_expr(group_alias)} OR "
        f"({group_alias}.task_status <> 'done' AND EXISTS ("
        f"SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm_chk "
        f"WHERE gm_chk.group_id = {group_alias}.id "
        f"AND NOT {_member_done_expr('gm_chk.sku')} LIMIT 1"
        ")))"
    )


def _folded_into_parent_expr(sku_expr: str = "t.sku") -> str:
    """See the collaboration README for environment and data scope."""
    return f"({_parent_task_claim_expr(sku_expr)} AND NOT {_in_any_artwork_group_expr(sku_expr)})"


def _assignment_child_covered_expr(sku_expr: str = "t.sku") -> str:
    """A child without its own group is allocated through its existing parent, even before assignment."""
    return f"({_parent_sku_exists_sql(sku_expr)} AND NOT {_in_any_artwork_group_expr(sku_expr)})"


def _parent_task_claim_expr(sku_expr: str = "t.sku") -> str:
    root_expr = _root_sku_expr(sku_expr)
    parent_exists = _parent_sku_exists_sql(sku_expr)
    return (
        "("
        f"{parent_exists} AND EXISTS ("
        f"SELECT 1 FROM {LISTING_ARTWORK_TASKS_TABLE} t_parent "
        f"LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m_parent ON m_parent.sku = t_parent.sku "
        f"WHERE t_parent.sku = {root_expr} "
        f"AND ("
        "t_parent.designer IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(t_parent.designer)) > 0 "
        "AND t_parent.designer NOT IN ('未分配','待分配') "
        f"OR COALESCE(t_parent.task_status, m_parent.artwork_status) IN "
        f"('assigned','pending','revision_pending','unconfirmed','done','completed','not_required','已完成','已发送','无需作图') "
        "OR t_parent.image_uploaded_at IS NOT NULL "
        "OR t_parent.completed_at IS NOT NULL"
        ") LIMIT 1)"
        ")"
    )


def normalize_artwork_required_value(value: Any) -> Optional[int]:
    """规范化 artwork_required 输入:接受 1/0/null/bool/字符串(中英文 yes/no/要作图/不作图 等)。

    源 Node:server.js:929-937 normalizeArtworkRequiredValue。
    None / 空 / 无法识别 → None(代表"未确认")
    """
    if value is None or value == "":
        return None
    if value is True or value == 1 or value == "1":
        return 1
    if value is False or value == 0 or value == "0":
        return 0
    text_val = str(value).strip().lower()
    if text_val in {"required", "yes", "true", "need", "要作图", "需要作图"}:
        return 1
    if text_val in {"not_required", "no", "false", "skip", "不作图", "无需作图", "不需要作图"}:
        return 0
    return None


def artwork_required_status(value: Any) -> str:
    """三态字符串:'required' / 'not_required' / 'unset'(给前端 UI 渲染用)。

    源 Node:server.js:939-944 artworkRequiredStatus。
    """
    v = normalize_artwork_required_value(value)
    if v == 1:
        return "required"
    if v == 0:
        return "not_required"
    return "unset"


def normalize_artwork_required_sets(value: Any, *, default: float = 1):
    """作图需求为 0.25–99 套，严格按 0.25 步进，不吸附改写用户输入。"""
    if value is None or value == "":
        return default
    try:
        n = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("作图套数必须是 0.25–99(可填 0.25 的倍数)") from exc
    if isinstance(value, bool) or not 0.25 <= n <= 99 or n * 4 != int(n * 4):
        raise ValueError("作图套数必须是 0.25–99(可填 0.25 的倍数)")
    return int(n) if n == int(n) else n


def _designer_engaged(designer: Any) -> bool:
    """美工是否已接手该任务(designer 落了真实名字,非占位)。

    美工端 assign_artwork_designer 写真实 designer;return_artwork_to_operations 退回时清成 NULL。
    据此判定运营能否「撤回/取消」作图:已接手 → 必须由美工端「退回运营」,运营不能在此抽走。
    与前端 hasDesigner 同口径,但前端基于列表快照会过期失守,故服务层再兜一道权威闸门。
    """
    d = str(designer or "").strip()
    return bool(d) and d not in ("未分配", "待分配")


def _artwork_requirement_completion_status(row: Dict[str, Any], sets: float) -> Optional[str]:
    """Override only completed/reopened work, using the locked pre-edit snapshot.

    A historical short upload is still done. Only a real demand increase can
    reopen it; completion quantities, images, dates and credits are not changed.
    """
    completed = float(row.get("completed_sets") or 0)
    if row.get("task_status") == "revision_pending":
        return "revision_pending" if sets > completed else "done"
    if row.get("was_done"):
        previous = float(row.get("previous_required_sets") or 1)
        if sets > previous and sets > completed:
            return "revision_pending"
        return "done"
    return None


def _validate_family_workload_changes(conn: Any, changes: Dict[str, Dict[str, Any]]) -> None:
    """Physical root/-N families share completion; change their workload together."""
    from listing import queries as q
    roots = sorted({re.sub(r"-\d+$", "", sku) for sku in changes})
    for root in roots:
        rows = conn.execute(text(
            f"SELECT m.sku, t.source_json AS artwork_source_json "
            f"FROM {LISTING_PRODUCT_MASTER_TABLE} m "
            f"LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku=m.sku "
            "WHERE m.sku=:root OR m.sku LIKE :family ORDER BY m.sku FOR UPDATE"
        ), {"root": root, "family": root + "-%"}).mappings().all()
        keys = set()
        for row in rows:
            sku = row["sku"]
            if re.sub(r"-\d+$", "", sku) != root:
                continue
            effective = {"sku": sku, "artwork_source_json": row.get("artwork_source_json")}
            if sku in changes:
                effective["artworkWorkload"] = changes[sku]
            keys.add(q._artwork_workload_group_key(effective))
        if len(keys) > 1:
            raise ValueError(f"组合家族 {root} 共用交付记录，请选择完整父子 SKU 在批量或关联组中统一设置作图类型")


def set_artwork_required(
    engine: Engine, *, sku: str, status: Any, sets: Any = None,
    note: Any = None, language: Any = None, cascade_combo: bool = False,
    deliverable_type: Optional[str] = None,
    owner_scope: Optional[List[str]] = None,
    requester: Optional[Dict[str, Any]] = None,
    request_only: bool = False,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    for attempt in range(3):
        try:
            result, is_combo = _set_artwork_required_transaction(
                engine, sku=sku, status=status, sets=sets, note=note, language=language,
                deliverable_type=deliverable_type, owner_scope=owner_scope,
                requester=requester, request_only=request_only,
            )
            break
        except OperationalError as exc:
            
            
            if mysql_error_code(exc) != 1213 or attempt == 2:
                raise
            time.sleep(0.05 * (attempt + 1))

    clear_artwork_caches()
    if cascade_combo and is_combo:
        with engine.connect() as conn:
            kids = [
                r[0]
                for r in conn.execute(
                    text(
                        f"SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} "
                        "WHERE sku LIKE CONCAT(:base, '-%') AND sku REGEXP '-[0-9]+$'"
                    ),
                    {"base": result["sku"]},
                ).fetchall()
            ]
        for kid in kids:
            try:
                set_artwork_required(engine, sku=kid, status=status, sets=sets, cascade_combo=False,
                                     deliverable_type=deliverable_type, requester=requester,
                                     request_only=request_only)
                result["cascadedSkus"].append(kid)
            except Exception as exc:
                print(f"[artwork-required] combo cascade failed for {kid}: {exc}")
    return result


def _set_artwork_required_transaction(
    engine: Engine, *, sku: str, status: Any, sets: Any = None,
    note: Any = None, language: Any = None,
    deliverable_type: Optional[str] = None,
    owner_scope: Optional[List[str]] = None,
    requester: Optional[Dict[str, Any]] = None,
    request_only: bool = False,
) -> Tuple[Dict[str, Any], bool]:
    """One complete DB transaction; post-commit effects stay in the caller."""
    from listing.services.artwork_groups import _member_revision_completed_sets_sql
    from listing.services.artwork_workload import make_workload, workload_from_source, public_workload
    sku_norm = str(sku or "").strip()
    if not sku_norm:
        raise ValueError("sku is required")
    status_given = status is not None
    value = normalize_artwork_required_value(status)
    if request_only and sets is not None:
        raise ValueError("作图套数由美工主管在分配时填写，运营只需提交作图需求")
    set_count = normalize_artwork_required_sets(sets) if value == 1 and not request_only else None
    art_note = None if note is None else str(note).strip()
    img_lang = None if language is None else str(language).strip()[:32]
    requested_workload = make_workload(sku_norm, deliverable_type) if deliverable_type is not None else None
    with engine.begin() as conn:
        
        
        
        
        conn.execute(text("SET innodb_lock_wait_timeout = 8"))
        row = conn.execute(
            text(
                f"""
                SELECT m.sku, m.developer, m.fs_record_id, COALESCE(m.is_combo, 0) AS is_combo,
                       JSON_UNQUOTE(JSON_EXTRACT(m.source_json, '$.artwork_deadline_transfer.receiver')) AS deadline_owner,
                       {_member_revision_completed_sets_sql()} AS completed_sets,
                       m.artwork_required AS cur_required, m.artwork_required_sets AS cur_sets,
                       COALESCE(t.required_sets, m.artwork_required_sets) AS saved_sets,
                       {_artwork_required_sets_sql()} AS previous_required_sets,
                       ({_artwork_done_state_expr('m.sku')} OR {_group_already_done_expr('m.sku')}) AS was_done,
                       COALESCE(t.task_status, m.artwork_status) AS task_status, t.designer AS designer,
                       t.source_json AS artwork_source_json, t.credited_sets, t.audited_sets,
                       COALESCE(t.image_uploaded_at, m.image_uploaded_at, t.completed_at) AS uploaded_at
                FROM {LISTING_PRODUCT_MASTER_TABLE} m
                LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
                WHERE m.sku = :sku
                LIMIT 1 FOR UPDATE
                """
            ),
            {"sku": sku_norm},
        ).mappings().first()
        if not row:
            raise LookupError(f"SKU {sku_norm} not found in listing_product_master; cannot set artwork decision")
        from listing.services.artwork_deadline import assert_transfer_scope
        assert_transfer_scope(row, owner_scope)
        if request_only:
            set_count = row.get("saved_sets")

        current_workload = workload_from_source(row.get("artwork_source_json"))
        if requested_workload is not None and requested_workload != current_workload:
            previous_type = (current_workload or {}).get("deliverableType", "standard")
            if requested_workload["deliverableType"] != previous_type:
                source = row.get("artwork_source_json") or {}
                source = json.loads(source) if isinstance(source, str) else source
                history = bool(row.get("was_done") or row.get("uploaded_at")
                               or float(row.get("completed_sets") or 0) > 0
                               or float(row.get("credited_sets") or 0) > 0
                               or row.get("audited_sets") is not None
                               or any(key in source for key in ("revision_base_sets", "revision_physical_base_sets")))
                credits = conn.execute(text(
                    "SELECT id FROM listing_artwork_revision_credits WHERE sku=:sku LIMIT 1"
                ), {"sku": sku_norm}).mappings().first()
                if history or credits:
                    raise ValueError("已有交付或绩效记录，不能变更作图类型；历史套数与倍率保持不变")
                group = conn.execute(text(
                    "SELECT g.id FROM listing_artwork_groups g "
                    "JOIN listing_artwork_group_members gm ON gm.group_id=g.id "
                    "WHERE gm.sku=:sku AND COALESCE(g.status,'active')='active' LIMIT 1"
                ), {"sku": sku_norm}).mappings().first()
                if group:
                    raise ValueError("关联组成员不能单独变更作图类型，请在关联组统一设置")
                _validate_family_workload_changes(conn, {sku_norm: requested_workload})

        
        
        if status_given and value != 1 and _designer_engaged(row.get("designer")):
            raise PermissionError(
                f"SKU {sku_norm} 已派给美工「{str(row.get('designer')).strip()}」,"
                "无法在此撤回/取消 —— 请联系该美工在美工端「退回运营」"
            )

        completion_status = (
            ("revision_pending" if row.get("task_status") == "revision_pending" else "done" if row.get("was_done") else None)
            if request_only and status_given and value == 1 else
            _artwork_requirement_completion_status(row, set_count)
            if status_given and value == 1 else None
        )
        if completion_status == "revision_pending" and row.get("task_status") != "revision_pending":
            from listing.services.artwork_revision_baseline import capture_revision_baselines
            capture_revision_baselines(conn, [sku_norm])
        conn.execute(
            text(
                f"""
                UPDATE {LISTING_PRODUCT_MASTER_TABLE}
                SET artwork_required = CASE WHEN :touch = 1 THEN :v ELSE artwork_required END,
                    artwork_required_sets = CASE WHEN :touch = 1 THEN :sets ELSE artwork_required_sets END,
                    artwork_status = CASE
                        WHEN :touch = 0 THEN artwork_status
                        WHEN :completion_status IS NOT NULL THEN :completion_status
                        WHEN :v = 1 AND (
                            designer IS NOT NULL
                            AND CHAR_LENGTH(TRIM(designer)) > 0
                            AND designer NOT IN ('未分配','待分配')
                        ) THEN 'assigned'
                        WHEN :v = 1 THEN 'unassigned'
                        WHEN :v = 0 THEN 'not_required'
                        WHEN :v IS NULL AND artwork_status IN ('unassigned','not_required') THEN 'unconfirmed'
                        ELSE artwork_status
                    END,
                    updated_at = NOW()
                WHERE sku = :sku
                """
            ),
            {"v": value, "sets": set_count, "sku": sku_norm,
             "touch": int(status_given), "completion_status": completion_status},
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_ARTWORK_TASKS_TABLE} (
                    sku, task_status, developer, artwork_required, required_sets,
                    confirmed_at, source_record_id, note, artwork_note, image_language,
                    source_json
                )
                VALUES (
                    :sku,
                    CASE WHEN :completion_status IS NOT NULL THEN :completion_status
                         WHEN :v = 1 THEN 'unassigned'
                         WHEN :v = 0 THEN 'not_required'
                         ELSE 'unassigned' END,
                    :developer, :v, :sets, NOW(), :source_record_id,
                    'artwork decision from product list', :art_note, :img_lang,
                    JSON_OBJECT('source', 'artwork_required', 'sku', :sku)
                )
                ON DUPLICATE KEY UPDATE
                    task_status = CASE
                        WHEN :touch = 0 THEN {LISTING_ARTWORK_TASKS_TABLE}.task_status
                        WHEN :completion_status IS NOT NULL THEN :completion_status
                        WHEN VALUES(artwork_required) = 1 THEN
                            CASE
                                WHEN {LISTING_ARTWORK_TASKS_TABLE}.designer IS NOT NULL
                                     AND CHAR_LENGTH(TRIM({LISTING_ARTWORK_TASKS_TABLE}.designer)) > 0
                                     AND {LISTING_ARTWORK_TASKS_TABLE}.designer NOT IN ('未分配','待分配')
                                THEN 'assigned' ELSE 'unassigned' END
                        WHEN VALUES(artwork_required) = 0 THEN 'not_required'
                        WHEN VALUES(artwork_required) IS NULL AND {LISTING_ARTWORK_TASKS_TABLE}.task_status IN ('unassigned','not_required') THEN 'unconfirmed'
                        ELSE {LISTING_ARTWORK_TASKS_TABLE}.task_status
                    END,
                    developer = COALESCE({LISTING_ARTWORK_TASKS_TABLE}.developer, VALUES(developer)),
                    artwork_required = CASE WHEN :touch = 1 THEN VALUES(artwork_required)
                                            ELSE {LISTING_ARTWORK_TASKS_TABLE}.artwork_required END,
                    required_sets = CASE WHEN :touch = 1 THEN VALUES(required_sets)
                                         ELSE {LISTING_ARTWORK_TASKS_TABLE}.required_sets END,
                    confirmed_at = CASE WHEN :touch = 1 THEN VALUES(confirmed_at)
                                        ELSE {LISTING_ARTWORK_TASKS_TABLE}.confirmed_at END,
                    source_record_id = COALESCE({LISTING_ARTWORK_TASKS_TABLE}.source_record_id, VALUES(source_record_id)),
                    -- note(系统列)保持硬编码;artwork_note 仅当本次显式传入(非 NULL)才覆盖,否则保留旧备注
                    artwork_note = COALESCE(:art_note, {LISTING_ARTWORK_TASKS_TABLE}.artwork_note),
                    -- image_language 同上:None 不动旧值,"" 才清空
                    image_language = COALESCE(:img_lang, {LISTING_ARTWORK_TASKS_TABLE}.image_language),
                    updated_at = NOW()
                """
            ),
            {
                "sku": sku_norm,
                "v": value,
                "sets": set_count,
                "touch": int(status_given),
                "completion_status": completion_status,
                "developer": row.get("developer"),
                "source_record_id": row.get("fs_record_id") or f"db:{sku_norm}",
                "art_note": art_note,
                "img_lang": img_lang,
            },
        )
        if requested_workload is not None and (current_workload is None or
                requested_workload["deliverableType"] != current_workload.get("deliverableType")):
            conn.execute(text(
                f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET source_json=JSON_SET("
                "COALESCE(source_json,JSON_OBJECT()), '$.artwork_workload', JSON_EXTRACT(:workload,'$')) "
                "WHERE sku=:sku"
            ), {"sku": sku_norm, "workload": json.dumps(requested_workload, ensure_ascii=False)})
            current_workload = requested_workload
        if status_given and value == 1 and requester is not None:
            from listing.services.artwork_requester import record_requester
            record_requester(conn, [sku_norm], requester)
        if request_only and value == 1 and set_count is None:
            _mark_estimate_pending(conn, [sku_norm])
        elif request_only and value == 1:
            from listing.services.artwork_groups import reopen_requested_groups
            reopen_requested_groups(conn, [sku_norm])
    completed_sets = float(row.get("completed_sets") or 0)
    out_required = value if status_given else row.get("cur_required")
    out_sets = set_count if status_given else row.get("cur_sets")
    return {
        "ok": True,
        "sku": sku_norm,
        "artworkRequired": out_required,
        "artworkRequiredSets": out_sets,
        "imageCompletedSets": completed_sets,
        "artworkImageSets": out_sets or 0,
        "status": artwork_required_status(out_required),
        "cascadedSkus": [],
        "artworkWorkload": public_workload({"artwork_workload": current_workload}, out_sets),
    }, int(row.get("is_combo") or 0) == 1


def _mark_estimate_pending(conn, skus):
    """New requests have no estimate until a supervisor assigns them."""
    for sku in skus:
        conn.execute(text(
            f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET source_json=JSON_SET("
            "COALESCE(source_json,JSON_OBJECT()), '$.artwork_estimate', "
            "JSON_OBJECT('version',0,'pending',true)) "
            "WHERE sku=:sku AND required_sets IS NULL"
        ), {"sku": sku})
    from listing.services.artwork_groups import reopen_requested_groups
    reopen_requested_groups(conn, skus)


def set_artwork_required_batch(
    engine: Engine, *, skus: List[str], status: Any, sets: Any = None,
    note: Any = None, language: Any = None, cascade_combo: bool = False,
    preserve_existing_sets: bool = False, connection: Optional[Connection] = None,
    deliverable_type: Optional[str] = None,
    owner_scope: Optional[List[str]] = None,
    requester: Optional[Dict[str, Any]] = None,
    request_only: bool = False,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from listing.services.artwork_groups import _member_revision_completed_sets_sql
    from listing.services.artwork_workload import make_workload, workload_from_source, public_workload
    if connection is not None and cascade_combo:
        raise ValueError("共享事务内不支持组合级联")
    sku_list = [str(s).strip() for s in (skus or []) if s and str(s).strip()]
    sku_list = list(dict.fromkeys(sku_list))  
    if not sku_list:
        raise ValueError("skus is required")
    if len(sku_list) > 500:
        raise ValueError("一次最多批量设置 500 个 SKU")
    status_given = status is not None
    value = normalize_artwork_required_value(status)
    if request_only and sets is not None:
        raise ValueError("作图套数由美工主管在分配时填写，运营只需提交作图需求")
    set_count = normalize_artwork_required_sets(sets) if value == 1 and not request_only else None
    preserve_existing_sets = preserve_existing_sets or request_only
    art_note = None if note is None else str(note).strip()
    img_lang = None if language is None else str(language).strip()[:32]
    requested_workloads = {sku: make_workload(sku, deliverable_type) for sku in sku_list} if deliverable_type is not None else {}
    
    _master_sets = ("COALESCE(artwork_required_sets, :sets)"
                    if preserve_existing_sets else ":sets")
    _task_sets = (f"COALESCE({LISTING_ARTWORK_TASKS_TABLE}.required_sets, VALUES(required_sets))"
                  if preserve_existing_sets else "VALUES(required_sets)")
    _insert_sets = "COALESCE(m.artwork_required_sets, :sets)" if request_only else ":sets"
    placeholders = ",".join(f":s{i}" for i in range(len(sku_list)))
    sku_params = {f"s{i}": s for i, s in enumerate(sku_list)}
    with nullcontext(connection) if connection is not None else engine.begin() as conn:
        
        conn.execute(text("SET innodb_lock_wait_timeout = 8"))
        rows = conn.execute(
            text(
                f"""
                SELECT m.sku, m.developer, m.fs_record_id,
                       JSON_UNQUOTE(JSON_EXTRACT(m.source_json, '$.artwork_deadline_transfer.receiver')) AS deadline_owner,
                       COALESCE(t.task_status, m.artwork_status) AS task_status, t.designer,
                       t.required_sets AS task_required_sets,
                       {_member_revision_completed_sets_sql()} AS completed_sets,
                       {_artwork_required_sets_sql()} AS previous_required_sets,
                       ({_artwork_done_state_expr('m.sku')} OR {_group_already_done_expr('m.sku')}) AS was_done,
                       t.source_json AS artwork_source_json, t.credited_sets, t.audited_sets,
                       COALESCE(t.image_uploaded_at, m.image_uploaded_at, t.completed_at) AS uploaded_at
                FROM {LISTING_PRODUCT_MASTER_TABLE} m
                LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku
                WHERE m.sku IN ({placeholders})
                ORDER BY m.sku FOR UPDATE
                """
            ),
            sku_params,
        ).mappings().all()
        db_found = list(dict.fromkeys(r["sku"] for r in rows if r.get("sku")))
        from listing.services.artwork_deadline import assert_transfer_scope
        for row in rows:
            assert_transfer_scope(row, owner_scope)
        if not db_found:
            raise LookupError("所选 SKU 都没有统一产品数据，无法设置作图状态")
        
        
        blocked: List[str] = []
        if status_given and value != 1:
            engaged = {r["sku"] for r in rows if _designer_engaged(r.get("designer"))}
            blocked = [s for s in db_found if s in engaged]
        found = [s for s in db_found if s not in blocked]
        workloads = {r["sku"]: workload_from_source(r.get("artwork_source_json")) for r in rows if r["sku"] in found}
        workload_changes = {}
        for row in rows:
            sku = row["sku"]
            if sku not in found or sku not in requested_workloads:
                continue
            current = workloads[sku]
            requested = requested_workloads[sku]
            if requested["deliverableType"] != (current or {}).get("deliverableType", "standard"):
                source = row.get("artwork_source_json") or {}
                source = json.loads(source) if isinstance(source, str) else source
                history = bool(row.get("was_done") or row.get("uploaded_at")
                               or float(row.get("completed_sets") or 0) > 0
                               or float(row.get("credited_sets") or 0) > 0
                               or row.get("audited_sets") is not None
                               or any(key in source for key in ("revision_base_sets", "revision_physical_base_sets")))
                credits = conn.execute(text(
                    "SELECT id FROM listing_artwork_revision_credits WHERE sku=:sku LIMIT 1"
                ), {"sku": sku}).mappings().first()
                if history or credits:
                    raise ValueError(f"SKU {sku} 已有交付或绩效记录，不能变更作图类型")
                group = conn.execute(text(
                    "SELECT g.id FROM listing_artwork_groups g "
                    "JOIN listing_artwork_group_members gm ON gm.group_id=g.id "
                    "WHERE gm.sku=:sku AND COALESCE(g.status,'active')='active' LIMIT 1"
                ), {"sku": sku}).mappings().first()
                if group:
                    raise ValueError(f"SKU {sku} 属于关联组，请在关联组统一设置作图类型")
            if current is None or requested["deliverableType"] != current.get("deliverableType"):
                workload_changes[sku] = requested
                workloads[sku] = requested
        if any((workload_from_source(r.get("artwork_source_json")) or {}).get("deliverableType", "standard")
               != workload_changes[r["sku"]]["deliverableType"]
               for r in rows if r["sku"] in workload_changes):
            _validate_family_workload_changes(conn, workload_changes)
        if found:
            found_placeholders = ",".join(f":f{i}" for i in range(len(found)))
            found_params = {f"f{i}": s for i, s in enumerate(found)}
        else:
            
            found_placeholders = ":f_none"
            found_params = {"f_none": "\x00__no_match__"}
        completion_cases = []
        completion_params: Dict[str, Any] = {}
        revision_skus: List[str] = []
        if status_given and value == 1:
            for i, row in enumerate(rows):
                effective_sets = (row.get("task_required_sets")
                                  if preserve_existing_sets and row.get("task_required_sets") is not None
                                  else set_count)
                state = (("revision_pending" if row.get("task_status") == "revision_pending" else "done" if row.get("was_done") else None)
                         if request_only else _artwork_requirement_completion_status(row, effective_sets))
                if state == "revision_pending" and row.get("task_status") != "revision_pending":
                    revision_skus.append(row["sku"])
                if state is not None:
                    completion_cases.append(f"WHEN :cs_sku{i} THEN :cs_state{i}")
                    completion_params.update({f"cs_sku{i}": row["sku"], f"cs_state{i}": state})
        if revision_skus:
            from listing.services.artwork_revision_baseline import capture_revision_baselines
            capture_revision_baselines(conn, revision_skus)
        completion_sql = ("CASE sku " + " ".join(completion_cases) + " ELSE NULL END"
                          if completion_cases else "NULL")
        conn.execute(
            text(
                f"""
                UPDATE {LISTING_PRODUCT_MASTER_TABLE}
                SET artwork_required = CASE WHEN :touch = 1 THEN :v ELSE artwork_required END,
                    artwork_required_sets = CASE WHEN :touch = 1 THEN {_master_sets} ELSE artwork_required_sets END,
                    artwork_status = CASE
                        WHEN :touch = 0 THEN artwork_status
                        WHEN ({completion_sql}) IS NOT NULL THEN ({completion_sql})
                        WHEN :v = 1 AND (
                            designer IS NOT NULL
                            AND CHAR_LENGTH(TRIM(designer)) > 0
                            AND designer NOT IN ('未分配','待分配')
                        ) THEN 'assigned'
                        WHEN :v = 1 THEN 'unassigned'
                        WHEN :v = 0 THEN 'not_required'
                        WHEN :v IS NULL AND artwork_status IN ('unassigned','not_required') THEN 'unconfirmed'
                        ELSE artwork_status
                    END,
                    updated_at = NOW()
                WHERE sku IN ({found_placeholders})
                """
            ),
            {"v": value, "sets": set_count, "touch": int(status_given),
             **found_params, **completion_params},
        )
        conn.execute(
            text(
                f"""
                INSERT INTO {LISTING_ARTWORK_TASKS_TABLE} (
                    sku, task_status, developer, artwork_required, required_sets,
                    confirmed_at, source_record_id, note, artwork_note, image_language,
                    source_json
                )
                SELECT
                    m.sku,
                    CASE WHEN ({completion_sql}) IS NOT NULL THEN ({completion_sql})
                         WHEN :v = 1 THEN 'unassigned'
                         WHEN :v = 0 THEN 'not_required'
                         ELSE 'unassigned' END,
                    m.developer, :v, {_insert_sets}, NOW(),
                    COALESCE(m.fs_record_id, CONCAT('db:', m.sku)),
                    'artwork decision from product list batch', :art_note, :img_lang,
                    JSON_OBJECT('source', 'artwork_required_batch', 'sku', m.sku)
                FROM {LISTING_PRODUCT_MASTER_TABLE} m
                WHERE m.sku IN ({found_placeholders})
                ON DUPLICATE KEY UPDATE
                    task_status = CASE
                        WHEN :touch = 0 THEN {LISTING_ARTWORK_TASKS_TABLE}.task_status
                        WHEN VALUES(task_status) IN ('done','revision_pending') THEN VALUES(task_status)
                        WHEN VALUES(artwork_required) = 1 THEN
                            CASE
                                WHEN {LISTING_ARTWORK_TASKS_TABLE}.designer IS NOT NULL
                                     AND CHAR_LENGTH(TRIM({LISTING_ARTWORK_TASKS_TABLE}.designer)) > 0
                                     AND {LISTING_ARTWORK_TASKS_TABLE}.designer NOT IN ('未分配','待分配')
                                THEN 'assigned' ELSE 'unassigned' END
                        WHEN VALUES(artwork_required) = 0 THEN 'not_required'
                        WHEN VALUES(artwork_required) IS NULL AND {LISTING_ARTWORK_TASKS_TABLE}.task_status IN ('unassigned','not_required') THEN 'unconfirmed'
                        ELSE {LISTING_ARTWORK_TASKS_TABLE}.task_status
                    END,
                    developer = COALESCE({LISTING_ARTWORK_TASKS_TABLE}.developer, VALUES(developer)),
                    artwork_required = CASE WHEN :touch = 1 THEN VALUES(artwork_required)
                                            ELSE {LISTING_ARTWORK_TASKS_TABLE}.artwork_required END,
                    required_sets = CASE WHEN :touch = 1 THEN {_task_sets}
                                         ELSE {LISTING_ARTWORK_TASKS_TABLE}.required_sets END,
                    confirmed_at = CASE WHEN :touch = 1 THEN VALUES(confirmed_at)
                                        ELSE {LISTING_ARTWORK_TASKS_TABLE}.confirmed_at END,
                    source_record_id = COALESCE({LISTING_ARTWORK_TASKS_TABLE}.source_record_id, VALUES(source_record_id)),
                    artwork_note = COALESCE(:art_note, {LISTING_ARTWORK_TASKS_TABLE}.artwork_note),
                    image_language = COALESCE(:img_lang, {LISTING_ARTWORK_TASKS_TABLE}.image_language),
                    updated_at = NOW()
                """
            ),
            {"v": value, "sets": set_count, "art_note": art_note, "img_lang": img_lang,
             "touch": int(status_given), **found_params, **completion_params},
        )
        for sku, workload in workload_changes.items():
            conn.execute(text(
                f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET source_json=JSON_SET("
                "COALESCE(source_json,JSON_OBJECT()), '$.artwork_workload', JSON_EXTRACT(:workload,'$')) "
                "WHERE sku=:sku"
            ), {"sku": sku, "workload": json.dumps(workload, ensure_ascii=False)})
        if status_given and value == 1 and requester is not None:
            from listing.services.artwork_requester import record_requester
            record_requester(conn, found, requester)
        if request_only and value == 1:
            _mark_estimate_pending(conn, found)
    found_set = set(db_found)  
    missing = [s for s in sku_list if s not in found_set]
    if connection is None:
        clear_artwork_caches()  
    cascaded: List[str] = []
    if cascade_combo:
        with engine.connect() as conn:
            parents = [
                r[0]
                for r in conn.execute(
                    text(
                        f"SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} "
                        f"WHERE sku IN ({found_placeholders}) AND COALESCE(is_combo, 0) = 1"
                    ),
                    found_params,
                ).fetchall()
            ]
            kids: List[str] = []
            for parent in parents:
                for r in conn.execute(
                    text(
                        f"SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} "
                        "WHERE sku LIKE CONCAT(:base, '-%') AND sku REGEXP '-[0-9]+$'"
                    ),
                    {"base": parent},
                ).fetchall():
                    if r[0] not in found_set and r[0] not in kids:
                        kids.append(r[0])
        if kids:
            try:
                set_artwork_required_batch(engine, skus=kids, status=status, sets=sets, cascade_combo=False,
                                           deliverable_type=deliverable_type, requester=requester, request_only=request_only)
                cascaded = kids
            except Exception as exc:
                print(f"[artwork-required-batch] combo cascade failed: {exc}")
    return {
        "ok": len(missing) == 0 and len(blocked) == 0,
        "requested": len(sku_list),
        "updated": len(found),
        "missing": missing,
        "blocked": blocked,  
        "artworkRequired": value,
        "artworkRequiredSets": set_count,
        "imageCompletedSets": 0,
        "artworkImageSets": set_count or 0,
        "status": artwork_required_status(value),
        "cascadedSkus": cascaded,
        "items": [{"sku": r["sku"], "artworkRequiredSets": (
            r.get("previous_required_sets") if not status_given else
            r.get("task_required_sets") if preserve_existing_sets and r.get("task_required_sets") is not None else set_count),
            "artworkWorkload": public_workload({"artwork_workload": workloads[r["sku"]]},
                r.get("previous_required_sets") if not status_given else
                r.get("task_required_sets") if preserve_existing_sets and r.get("task_required_sets") is not None else set_count)}
            for r in rows if r["sku"] in workloads],
    }


def _clean_developer(value: Any) -> str:
    """See the collaboration README for environment and data scope."""
    s = str(value or "").strip()
    if s in {"无", "未填写", "-", "", "无开发", "暂无"}:
        return ""
    return s


def _artwork_month_range(month_str: Optional[str]) -> Tuple[date, date, str]:
    """parse "YYYY-MM" → (start, next, "YYYY-MM");None 时返当月。"""
    today = datetime.now(timezone(timedelta(hours=8))).date()
    if month_str:
        m = re.match(r"^(\d{4})-(\d{1,2})$", str(month_str).strip())
        if m:
            y, mo = int(m.group(1)), int(m.group(2))
            if 1 <= mo <= 12:
                start = date(y, mo, 1)
                nxt = date(y + (1 if mo == 12 else 0), 1 if mo == 12 else mo + 1, 1)
                return start, nxt, f"{y:04d}-{mo:02d}"
    
    start = date(today.year, today.month, 1)
    if today.month == 12:
        nxt = date(today.year + 1, 1, 1)
    else:
        nxt = date(today.year, today.month + 1, 1)
    return start, nxt, f"{today.year:04d}-{today.month:02d}"


def _artwork_report_date(date_str: Optional[str]) -> date:
    if date_str:
        try:
            return date.fromisoformat(str(date_str)[:10])
        except ValueError:
            pass
    return datetime.now(timezone(timedelta(hours=8))).date()


def _artwork_completion_range(
    *,
    period: str = "day",
    report_date: str = "",
    month: str = "",
) -> Tuple[date, date, str]:
    """Return [start, next) for designer completion drill-down."""
    period_norm = (period or "day").strip().lower()
    if period_norm not in {"day", "week", "month"}:
        period_norm = "day"
    day_dt = _artwork_report_date(report_date)
    if period_norm == "month":
        start_dt, next_dt, _ = _artwork_month_range(month or day_dt.isoformat()[:7])
        return start_dt, next_dt, period_norm
    if period_norm == "week":
        start_dt = day_dt - timedelta(days=day_dt.weekday())
        return start_dt, start_dt + timedelta(days=7), period_norm
    return day_dt, day_dt + timedelta(days=1), period_norm


def _to_iso(dt: Any) -> Optional[str]:
    if dt is None:
        return None
    if isinstance(dt, datetime):
        return dt.isoformat()
    if isinstance(dt, date):
        return dt.isoformat()
    return str(dt)


def _artwork_item_tag(name: Any, sku: Any = "") -> str:
    text = f"{name or ''} {sku or ''}".lower()
    rules = [
        ("女性用品", ("女性", "女士", "女用", "内衣", "内裤", "文胸", "胸罩", "bra", "panty", "panties", "lingerie")),
        ("毛绒发饰", ("毛绒", "发饰", "发夹", "发圈", "头绳", "scrunch", "hair clip", "hair accessory")),
        ("钥匙扣", ("钥匙扣", "钥匙圈", "keychain", "key ring", "keyring")),
        ("零钱包", ("零钱包", "coin purse", "coin bag", "coin wallet")),
        ("包袋", ("包袋", "手提袋", "收纳袋", "化妆包", "pouch", "bag", "tote")),
    ]
    for label, needles in rules:
        if any(n in text for n in needles):
            return label
    return "其他"





def _is_display_image_url(value: Any) -> bool:
    
    text = str(value or "").strip()
    if re.match(IMAGE_BED_URL_REGEXP, text, re.IGNORECASE):
        return True
    text = text.lower()
    return (
        text.startswith(("http://", "https://"))
        and "open.feishu.cn" not in text
        and "larksuite" not in text
    )


def _image_urls_from_value(value: Any) -> List[str]:
    """解析飞书 attachment/list/string,返回 URL 列表。"""
    cur = value
    if isinstance(cur, str) and cur.strip():
        
        for _ in range(2):
            try:
                cur = json.loads(cur)
            except (ValueError, TypeError):
                break
            if isinstance(cur, str):
                continue
            break
    urls: List[str] = []
    def add_item(item: Any) -> None:
        if isinstance(item, dict):
            for k in ("url", "tmp_url", "file_url", "src", "text"):
                v = item.get(k)
                if isinstance(v, str) and _is_display_image_url(v):
                    urls.append(v)
                    return
            token = item.get("file_token")
            if token:
                urls.append(f"https://open.feishu.cn/open-apis/drive/v1/medias/{token}/download")
        elif isinstance(item, str) and _is_display_image_url(item):
            urls.append(item)

    if isinstance(cur, list):
        for item in cur:
            add_item(item)
    elif isinstance(cur, dict):
        add_item(cur)
    elif isinstance(cur, str) and _is_display_image_url(cur):
        urls.append(cur)
    return urls


def _image_urls_from_link(value: Any) -> List[str]:
    if not isinstance(value, str):
        return []
    return [
        line.strip()
        for line in value.splitlines()
        if _is_display_image_url(line.strip())
    ]


def _unique_urls(urls: List[str]) -> List[str]:
    seen = set()
    return [u for u in urls if u and not (u in seen or seen.add(u))]


def _artwork_product_image_from_row(row: Dict[str, Any]) -> Optional[str]:
    """商品主图只取 productList.pic_url,避免和美工作图混在一起。"""
    pic = row.get("pl_pic_url") or row.get("pic_url")
    return pic if isinstance(pic, str) and _is_display_image_url(pic) else None


def _artwork_images_from_row(row: Dict[str, Any]) -> List[str]:
    """美工作图:只取飞书「图片内容」+「图片链接」。

    「主图图片」是商品主图的飞书来源,不能作为美工交付图展示。
    """
    product_main = _artwork_product_image_from_row(row)
    exclude = {product_main} if product_main else set()
    return _unique_urls(
        [
            u for u in (
                _image_urls_from_value(row.get("fs_content_images") or row.get("content_images"))
            )
            if u not in exclude
        ]
    )


def _supplier_name_from_quote(value: Any) -> str:
    quotes = value
    if isinstance(quotes, str) and quotes.strip():
        try:
            quotes = json.loads(quotes)
        except (ValueError, TypeError):
            quotes = None
    if not isinstance(quotes, list) or not quotes:
        return ""
    primary = next((q for q in quotes if str(q.get("is_primary")) == "1"), quotes[0])
    return str(primary.get("supplier_name") or "").strip()


def _supplier_name_from_row(row: Dict[str, Any]) -> str:
    return (
        _supplier_name_from_quote(row.get("pl_supplier_quote") or row.get("supplier_quote"))
        or str(row.get("pl_supplier_name") or row.get("supplier_name") or "").strip()
    )


def _artwork_main_image_from_row(row: Dict[str, Any]) -> Optional[str]:
    """兼容旧字段名:mainImage 现在代表商品主图。"""
    return _artwork_product_image_from_row(row)


def _artwork_fallback_image_from_row(row: Dict[str, Any], main_image: Optional[str]) -> Optional[str]:
    """商品主图外链加载失败时,回退到飞书「主图图片」的内部缓存图。"""
    main_key = str(main_image or "").strip()
    for url in _image_urls_from_value(row.get("fs_main_images") or row.get("main_images")):
        if url and url.strip() != main_key:
            return url
    return None













_ARTWORK_VARIANT_AGE_RE = re.compile(r"(?:\d{1,3}|[零一二三四五六七八九十百两]+)\s*周?岁")
_ARTWORK_VARIANT_SIZE_WITH_MA_RE = re.compile(r"(?:XXXL|XXL|XL|XS|S|M|L)\s*码", re.IGNORECASE)
_ARTWORK_VARIANT_PREFIX_SIZE_RE = re.compile(
    r"(^|[-_\s])(?:XXXL|XXL|XL|XS|S|M|L)(?=[-_\s（(]|$)", re.IGNORECASE
)
_ARTWORK_VARIANT_PRE_BRACKET_SIZE_RE = re.compile(
    r"(?:XXXL|XXL|XL|XS|S|M|L)(?=[（(])", re.IGNORECASE
)
_ARTWORK_VARIANT_CN_SIZE_RE = re.compile(r"(?:特大号|大号|中号|小号)")
_ARTWORK_VARIANT_NUMERIC_SIZE_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:寸|英寸|cm|厘米|mm|毫米|码|号)", re.IGNORECASE
)


_ARTWORK_VARIANT_PACK_RE = re.compile(
    r"(?:^|[\s_-])\d+\s*(?:pcs?|pce|pieces?|个|件|只|条|张|套|sets?|packs?|双|对|枚|片|支|根)\s*",
    re.IGNORECASE
)
_ARTWORK_VARIANT_COLOR_RE = re.compile(
    r"(?:米白色|米白|乳白色|奶白色|象牙白|本白|白色|咖啡色|咖色|浅咖|深咖|棕色|浅棕|深棕|褐色|驼色|"
    r"卡其色|杏色|米色|奶油色|裸色|肤色|玫瑰金|香槟金|金色|银色|深灰色|浅灰色|灰色|酒红色|玫红色|"
    r"红色|浅粉|淡粉|粉色|浅紫|淡紫|深紫|紫色|军绿色|墨绿色|浅绿|深绿|绿色|藏青色|深蓝色|浅蓝色|"
    r"天蓝色|天蓝|湖蓝|宝蓝|牛仔蓝|蓝色|黄色|浅黄|深黄|橙色|青色|黑色|彩色|多色|混色|透明色|透明)"
)
_ARTWORK_VARIANT_BRACKET_RE = re.compile(r"[（(][^）)]{1,16}[）)]")
_ARTWORK_VARIANT_STYLE_RE = re.compile(
    r"(?:[A-ZＡ-Ｚ]\s*款|[一二三四五六七八九十\d]+\s*款|"
    r"(?:钻石|花苞|珍珠|蝴蝶结|爱心|星星|月亮|皇冠|条纹|竖纹|横纹|豹纹|波点|圆点|格纹|格子|"
    r"纯色|印花|亮片|水钻|蕾丝|流苏|镂空|简约|复古|普通|基础|经典|升级|加厚|薄款|厚款|新款|老款)\s*款)"
)
_ARTWORK_VARIANT_FACET_RE = re.compile(
    r"(?:颜色|色号|款式|型号|尺码)[:：]?[A-Z0-9一二三四五六七八九十]+", re.IGNORECASE
)
_ARTWORK_VARIANT_DECORATIVE_BRACKETS_RE = re.compile(r"[【】\[\]{}<>《》]")
_ARTWORK_NAME_TRIM_RE = re.compile(r"[，,。.;；:：/\\|+＋&＆·•、\s_-]+")
_ARTWORK_COMBO_CHILD_RE = re.compile(r"^(.*)-(\d+)$")
_ARTWORK_COMBO_TRIM_RE = re.compile(r"-\d+$")
_ARTWORK_VARIANT_SEQUENCE_RE = re.compile(r"^(.*\D)(\d+)$")


def _artwork_combo_root_sku(sku: Any) -> str:
    """`ABC-1` → `ABC`;无 `-N` 后缀原样返回。"""
    return _ARTWORK_COMBO_TRIM_RE.sub("", str(sku or "").strip())


def _artwork_combo_child_suffix(sku: Any) -> Optional[Dict[str, str]]:
    """`ABC-1` → {root: ABC, suffix: '1'};无 `-N` 后缀返 None。"""
    m = _ARTWORK_COMBO_CHILD_RE.match(str(sku or "").strip())
    if not m:
        return None
    return {"root": m.group(1), "suffix": m.group(2)}


def _artwork_variant_sequence(sku: Any) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    m = _ARTWORK_VARIANT_SEQUENCE_RE.match(str(sku or "").strip())
    if not m:
        return None
    return {"family": m.group(1), "order": int(m.group(2))}


def _artwork_variant_runs(entries: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """v1 严格 run:按 order 排序后切 run,相邻差 ≤2 同 run。

    v2 (smart_runs / display_runs) 更宽松;v1 留作 fallback,目前已不再被 _group_assignment_tasks 调用。
    """
    sorted_entries = sorted(entries, key=lambda e: e["order"])
    runs: List[List[Dict[str, Any]]] = []
    for entry in sorted_entries:
        run = runs[-1] if runs else None
        last = run[-1] if run else None
        if last is None or entry["order"] - last["order"] <= 2:
            if run is not None:
                run.append(entry)
            else:
                runs.append([entry])
        else:
            runs.append([entry])
    return runs




def _artwork_text_bigrams(text_val: Any) -> List[str]:
    """字符级 2-gram 列表(用于 Dice 系数文本相似度)。"""
    v = str(text_val or "")
    if len(v) <= 1:
        return [v] if v else []
    return [v[i:i+2] for i in range(len(v) - 1)]


def _artwork_text_similarity(a: Any, b: Any) -> float:
    """Sørensen-Dice 系数(2*overlap / total_bigrams)。0..1。"""
    left = _artwork_text_bigrams(a)
    right = _artwork_text_bigrams(b)
    if not left or not right:
        return 0.0
    counts: Dict[str, int] = {}
    for item in left:
        counts[item] = counts.get(item, 0) + 1
    overlap = 0
    for item in right:
        if counts.get(item, 0) > 0:
            overlap += 1
            counts[item] -= 1
            if counts[item] == 0:
                del counts[item]
    return (2.0 * overlap) / (len(left) + len(right))


def _artwork_variant_keys_similar(a: Any, b: Any) -> bool:
    """两个 nameKey 是否"足够相似"配 smart_runs 用:相等 / 短者包含 / 长度≥5 + Dice≥0.72。"""
    left = str(a or "")
    right = str(b or "")
    if not left or not right:
        return False
    if left == right:
        return True
    shorter, longer = (left, right) if len(left) <= len(right) else (right, left)
    if len(shorter) >= 4 and shorter in longer:
        return True
    return min(len(left), len(right)) >= 5 and _artwork_text_similarity(left, right) >= 0.72


def _artwork_variant_smart_runs(entries: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """按 order 切 run:相邻 order 差 ≤2 且 nameKey 相似 → 同 run。比 v1 更宽松。"""
    sorted_entries = sorted(entries, key=lambda e: e["order"])
    runs: List[List[Dict[str, Any]]] = []
    for entry in sorted_entries:
        run = runs[-1] if runs else None
        last = run[-1] if run else None
        if (
            run is not None
            and last is not None
            and entry["order"] - last["order"] <= 2
            and _artwork_variant_keys_similar(last.get("nameKey"), entry.get("nameKey"))
        ):
            run.append(entry)
        else:
            runs.append([entry])
    return runs


def _artwork_variant_display_runs(
    entries: List[Dict[str, Any]], max_gap: int = 8
) -> List[List[Dict[str, Any]]]:
    """按 index(行序)切 run:相邻 index 差 ≤max_gap → 同 run。

    cross-family batch pass 用 — 同款产品在飞书表里多半相邻录入,但 SKU 家族号可能不同
    (新建 SKU 时跳号);用行序近邻把它们聚一起。
    """
    sorted_entries = sorted(entries, key=lambda e: e["index"])
    runs: List[List[Dict[str, Any]]] = []
    for entry in sorted_entries:
        run = runs[-1] if runs else None
        last = run[-1] if run else None
        if run is not None and last is not None and entry["index"] - last["index"] <= max_gap:
            run.append(entry)
        else:
            runs.append([entry])
    return runs


def _artwork_variant_name_key(name: Any) -> str:
    """See the collaboration README for environment and data scope."""
    t = str(name or "").strip()
    t = _ARTWORK_VARIANT_BRACKET_RE.sub("", t)
    t = _ARTWORK_VARIANT_PACK_RE.sub("", t)
    t = _ARTWORK_VARIANT_AGE_RE.sub("", t)
    t = _ARTWORK_VARIANT_SIZE_WITH_MA_RE.sub("", t)
    t = _ARTWORK_VARIANT_PREFIX_SIZE_RE.sub(r"\1", t)
    t = _ARTWORK_VARIANT_PRE_BRACKET_SIZE_RE.sub("", t)
    t = _ARTWORK_VARIANT_CN_SIZE_RE.sub("", t)
    t = _ARTWORK_VARIANT_NUMERIC_SIZE_RE.sub("", t)
    t = _ARTWORK_VARIANT_COLOR_RE.sub("", t)
    t = _ARTWORK_VARIANT_STYLE_RE.sub("", t)
    t = _ARTWORK_VARIANT_FACET_RE.sub("", t)
    t = _ARTWORK_VARIANT_DECORATIVE_BRACKETS_RE.sub("", t)
    t = _ARTWORK_NAME_TRIM_RE.sub("", t)
    return t.lower()


def _artwork_variant_name_key_usable(name_key: Any) -> bool:
    """同 family 同 nameKey 分组需要 ≥2 字符。比 v1 的 4 字符门槛低,因为有 SKU 家族号兜底。"""
    return len(str(name_key or "")) >= 2


def _artwork_variant_batch_name_key_usable(name_key: Any) -> bool:
    """cross-family batch 分组需要 ≥5 字符 — 没有 SKU 家族兜底,纯靠品名相似性,
    短名(如"T恤裙")是产品类型不是"同款"信号,容易把不相关 SKU 拉一起。
    """
    return len(str(name_key or "")) >= 5


def _artwork_variant_created_date_key(item: Dict[str, Any]) -> str:
    """createdAt 取前 10 字符(YYYY-MM-DD),用于 cross-family batch 分组键。"""
    return str(item.get("createdAt") or "")[:10]


_ARTWORK_TASK_LABELS = {
    "combo": "组合品",
    "comboVariant": "组合品变体",
    "variant": "同款变体",
}


def _artwork_required_sets_for_item(item: Dict[str, Any]) -> int:
    try:
        n = sets_num(item.get("artworkRequiredSets") or item.get("artworkImageSets"))
    except (TypeError, ValueError):
        n = 1
    return max(1, n)


def _artwork_task_required_sets(members: List[Dict[str, Any]], task_type: str) -> int:
    if not members:
        return 1
    if task_type == "combo":
        return _artwork_required_sets_for_item(members[0])
    if task_type in {"variant", "comboVariant"}:
        
        
        
        from listing.queries import variant_family_required_sets, variant_name_key
        parent_members = [
            item for item in members
            if not _artwork_combo_child_suffix(item.get("sku"))
        ] or members
        return variant_family_required_sets([
            (
                variant_name_key(item.get("productName") or item.get("product_name")),
                _artwork_required_sets_for_item(item),
            )
            for item in parent_members
        ])
    return _artwork_required_sets_for_item(members[0])


def build_product_variant_badges(items: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Build product-list variant badges from the currently returned rows.

    Grouping uses the artwork task skeleton key, which strips color and size to
    find same-style variants. Set counting uses listing.queries.variant_name_key,
    which strips size but keeps color: same-color sizes become one set, while
    different colors remain separate sets.
    """
    from listing.queries import variant_family_required_sets, variant_name_key

    groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
    for item in items or []:
        sku = str(item.get("sku") or "").strip()
        name = item.get("productName") or item.get("product_name") or ""
        if not sku:
            continue
        skeleton_key = _artwork_variant_name_key(name)
        if not _artwork_variant_name_key_usable(skeleton_key):
            continue
        developer = str(item.get("developer") or item.get("product_developer") or "").strip()
        sequence = _artwork_variant_sequence(sku)
        family_key = str(sequence["family"] if sequence else "")
        groups.setdefault((developer, skeleton_key, family_key), []).append(item)

    badges: Dict[str, Dict[str, Any]] = {}
    for group_key, members in groups.items():
        unique_members: List[Dict[str, Any]] = []
        seen_skus: set = set()
        for item in members:
            sku = str(item.get("sku") or "").strip()
            if sku and sku not in seen_skus:
                seen_skus.add(sku)
                unique_members.append(item)
        if len(unique_members) < 2:
            continue
        set_count = variant_family_required_sets([
            (
                variant_name_key(item.get("productName") or item.get("product_name")),
                _artwork_required_sets_for_item(item),
            )
            for item in unique_members
        ])
        family_size = len(unique_members)
        label = (
            f"变体 {family_size} SKU / {set_count} 套图"
            if set_count > 1
            else f"变体 {family_size} SKU / 合并 1 套"
        )
        variant_group_key = "|".join(group_key)
        for item in unique_members:
            sku = str(item.get("sku") or "").strip()
            if not sku:
                continue
            badges[sku] = {
                "isVariant": True,
                "variantGroupKey": variant_group_key,
                "variantFamilySize": family_size,
                "variantColorSetCount": set_count,
                "variantBadgeLabel": label,
            }
    return badges


def _make_artwork_assignment_task(
    rows: List[Dict[str, Any]], task_type: str, task_id: str
) -> Dict[str, Any]:
    """组装 task:首成员字段平铺到顶,补 taskId / taskType / taskLabel / skus / skuCount / members。"""
    members = [dict(item) for item in rows]
    first = members[0]
    task: Dict[str, Any] = {**first}
    task["taskId"] = task_id
    task["taskType"] = task_type
    task["taskLabel"] = _ARTWORK_TASK_LABELS.get(task_type, "")
    task["skus"] = [item.get("sku") for item in members]
    task["skuCount"] = len(members)
    required_sets = _artwork_task_required_sets(members, task_type)
    task["artworkRequiredSets"] = required_sets
    task["artworkImageSets"] = required_sets
    snapshot = next((item.get("artworkWorkload") for item in members
                     if item.get("artworkWorkload")), None)
    if snapshot:
        from .artwork_workload import public_workload
        task["artworkWorkload"] = public_workload(
            {"artwork_workload": snapshot}, required_sets)
    task["members"] = members
    return task


def _group_assignment_tasks(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    
    rows_by_sku: Dict[str, Dict[str, Any]] = {}
    for item in (items or []):
        sku = str(item.get("sku") or "").strip()
        if not sku:
            continue
        cur = rows_by_sku.get(sku)
        if cur is None or (not cur.get("mainImage") and item.get("mainImage")) \
                or (not cur.get("productName") and item.get("productName")):
            rows_by_sku[sku] = item
    rows: List[Dict[str, Any]] = list(rows_by_sku.values())

    
    from listing import queries as q
    workload_rows: Dict[tuple, List[Dict[str, Any]]] = {}
    for item in rows:
        workload_rows.setdefault(q._artwork_workload_group_key(item), []).append(item)
    if len(workload_rows) > 1:
        order = {item["sku"]: index for index, item in enumerate(rows)}
        tasks = [task for bucket in workload_rows.values()
                 for task in _group_assignment_tasks(bucket)]
        tasks.sort(key=lambda task: min(order[sku] for sku in task["skus"]))
        return tasks

    claimed: set = set()
    group_by_sku: Dict[str, Dict[str, Any]] = {}
    explicit_combo_parents = {
        item["sku"] for item in rows if item.get("isCombo") and item.get("sku")
    }
    
    rows_by_combo_root: Dict[str, List[Dict[str, Any]]] = {}
    for item in rows:
        root = _artwork_combo_root_sku(item.get("sku"))
        rows_by_combo_root.setdefault(root, []).append(item)

    def _claim_variant_run(run: List[Dict[str, Any]]) -> bool:
        """认领一个 variant run → 创建 task + 带上每个父 SKU 的显式组合 -N 子件。
        返回 True 表示成功创建 task(≥2 SKU 未被认领)。
        """
        group = [entry["item"] for entry in run if entry["item"].get("sku") not in claimed]
        if len(group) < 2:
            return False
        members: List[Dict[str, Any]] = []
        included: set = set()
        for parent in group:
            p_sku = parent.get("sku")
            if not p_sku or p_sku in included:
                continue
            included.add(p_sku)
            members.append(parent)
            
            if parent.get("isCombo"):
                for child in rows_by_combo_root.get(p_sku, []):
                    c_sku = child.get("sku")
                    if (
                        c_sku
                        and c_sku != p_sku
                        and c_sku not in included
                        and c_sku not in claimed
                    ):
                        included.add(c_sku)
                        members.append(child)
        task_type = "comboVariant" if any(it.get("isCombo") for it in group) else "variant"
        task = _make_artwork_assignment_task(
            members, task_type, f"{task_type}:{group[0].get('sku')}"
        )
        for it in members:
            sku_v = it.get("sku")
            if sku_v:
                claimed.add(sku_v)
                group_by_sku[sku_v] = task
        return True

    
    batch_candidates: Dict[str, List[Dict[str, Any]]] = {}
    for index, item in enumerate(rows):
        combo_child = _artwork_combo_child_suffix(item.get("sku"))
        
        if combo_child and combo_child["root"] in explicit_combo_parents:
            continue
        name_key = _artwork_variant_name_key(item.get("productName"))
        if not _artwork_variant_batch_name_key_usable(name_key):
            continue
        sequence_sku = combo_child["root"] if combo_child else item.get("sku")
        sequence = _artwork_variant_sequence(sequence_sku)
        if not sequence:
            continue
        created_date = _artwork_variant_created_date_key(item)
        if not created_date:
            continue
        component_key = f"component:{combo_child['suffix']}" if combo_child else "parent"
        key = (
            f"{item.get('developer','')}\x00{item.get('group','')}\x00"
            f"{component_key}\x00{created_date}\x00{name_key}"
        )
        batch_candidates.setdefault(key, []).append(
            {"item": item, "order": sequence["order"], "nameKey": name_key, "index": index}
        )
    for entries in batch_candidates.values():
        for run in _artwork_variant_display_runs(entries):
            _claim_variant_run(run)

    
    smart_candidates: Dict[str, List[Dict[str, Any]]] = {}
    for item in rows:
        if item.get("sku") in claimed:
            continue
        combo_child = _artwork_combo_child_suffix(item.get("sku"))
        if combo_child and combo_child["root"] in explicit_combo_parents:
            continue
        name_key = _artwork_variant_name_key(item.get("productName"))
        sequence_sku = combo_child["root"] if combo_child else item.get("sku")
        sequence = _artwork_variant_sequence(sequence_sku)
        if not sequence or not _artwork_variant_name_key_usable(name_key):
            continue
        component_key = f"component:{combo_child['suffix']}" if combo_child else "parent"
        key = (
            f"{item.get('developer','')}\x00{item.get('group','')}\x00"
            f"{sequence['family']}\x00{component_key}"
        )
        smart_candidates.setdefault(key, []).append(
            {"item": item, "order": sequence["order"], "nameKey": name_key}
        )
    for entries in smart_candidates.values():
        for run in _artwork_variant_smart_runs(entries):
            _claim_variant_run(run)

    
    for parent in [item for item in rows if item.get("isCombo") and item.get("sku") not in claimed]:
        p_sku = parent["sku"]
        group = [it for it in rows_by_combo_root.get(p_sku, []) if it.get("sku") not in claimed]
        if len(group) < 2:
            continue
        task = _make_artwork_assignment_task(group, "combo", f"combo:{p_sku}")
        for it in group:
            sku_v = it.get("sku")
            if sku_v:
                claimed.add(sku_v)
                group_by_sku[sku_v] = task

    
    tasks: List[Dict[str, Any]] = []
    emitted: set = set()
    for item in rows:
        sku_v = item.get("sku")
        if not sku_v:
            continue
        task = group_by_sku.get(sku_v) or _make_artwork_assignment_task(
            [item], "single", f"single:{sku_v}"
        )
        tid = task["taskId"]
        if tid in emitted:
            continue
        emitted.add(tid)
        tasks.append(task)
    return tasks





def get_artwork_manager_dashboard(
    engine: Engine,
    *,
    month: str = "",
    report_date: str = "",
    period: str = "day",
    search: str = "",
    tag_filter: str = "",
    group_filter: str = "",
    developer_filter: str = "",
    sort: str = "newest",
    limit: int = 30,
    page: int = 1,
    developer_scope: Optional[str] = None,
    designer_names: Optional[List[str]] = None,
    developer_scopes: Optional[List[str]] = None,
    pending_view: str = "recent",
    business_line: str = "",
    trend_calendar: Optional[Dict[date, str]] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    
    scope_names: Tuple[str, ...] = tuple(sorted({
        str(n or "").strip() for n in (developer_scopes or []) if str(n or "").strip()
    }))
    
    roster: Tuple[str, ...] = tuple(dict.fromkeys(
        str(n or "").strip() for n in (designer_names or []) if str(n or "").strip()
    ))
    start_dt, next_dt, month_label = _artwork_month_range(month)
    day_dt = _artwork_report_date(report_date)
    next_day_dt = day_dt + timedelta(days=1)
    period_norm = (period or "day").strip().lower()
    if period_norm not in {"day", "month"}:
        period_norm = "day"
    report_start_dt = start_dt if period_norm == "month" else day_dt
    report_next_dt = next_dt if period_norm == "month" else next_day_dt
    trend_start_dt = start_dt if period_norm == "month" else day_dt - timedelta(days=6)
    trend_next_dt = next_dt if period_norm == "month" else next_day_dt
    average_basis = (month_average_basis(start_dt, next_dt, day_dt, _artwork_report_date(None), trend_calendar)
                     if period_norm == "month" else None)
    limit_val = max(1, min(int(limit or 30), 200))
    page_val = max(1, int(page or 1))
    offset = (page_val - 1) * limit_val
    sort_norm = (sort or "newest").strip()

    
    
    
    
    
    
    scope_key = developer_scope or (("|".join(scope_names)) if scope_names else "_admin")
    cache_key = _artwork_cache_key(
        month=month_label, date=day_dt.isoformat(), period=period_norm, search=search, tag=tag_filter, group=group_filter,
        developer=developer_filter, scope=scope_key,
        sort=sort_norm, limit=limit_val, page=page_val,
        
        
        view=(pending_view or "recent").strip().lower(),
        roster=",".join(roster),  
        business_line=business_line,
        trend_calendar=(tuple(sorted((day.isoformat(), kind) for day, kind in trend_calendar.items()))
                        if trend_calendar is not None else "unavailable") if average_basis else "calendar_days",
        trend_cutoff=(average_basis['endDate'], average_basis['isCurrentMonth']) if average_basis else "",
    )
    cached = get_cached_artwork_manager(cache_key)
    if cached is not None:
        return cached

    owns_manager_build = False
    manager_build_event: Optional[threading.Event] = None
    for _ in range(2):
        owns_manager_build, manager_build_event = _begin_artwork_manager_build(cache_key)
        if owns_manager_build:
            break
        cached = _wait_for_artwork_manager_build(cache_key, manager_build_event)
        if cached is not None:
            return cached
    else:
        owns_manager_build = False
        manager_build_event = None

    timeline_expr = _artwork_timeline_expr("t", "m")
    image_done_expr = _artwork_done_state_expr("t.sku")
    stale_not_required_expr = _artwork_stale_not_required_expr(image_done_expr, timeline_expr)
    parent_task_claim_expr = _parent_task_claim_expr("t.sku")
    parent_association_expr = _combo_child_in_parent_association_expr("t.sku")
    artwork_images_expr = (
        f"(SELECT CAST(JSON_ARRAYAGG(pi_art.image_url) AS CHAR) "
        f"FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_art "
        f"WHERE {_image_sku_match('pi_art', 't.sku')} "
        "AND pi_art.image_type = 'artwork' "
        "AND COALESCE(pi_art.status, 'success') = 'success' "
        "AND pi_art.image_url IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(pi_art.image_url)) > 0 "
        f"AND pi_art.image_url REGEXP '{IMAGE_BED_URL_REGEXP}')"
    )
    main_image_expr = _main_image_url_expr("t.sku", master_alias="m", product_alias="pl")
    main_images_expr = _main_images_json_expr("t.sku", master_alias="m", product_alias="pl")

    
    
    
    unassigned_conds = [
        visible_sql(),
        
        
        
        "t.sku IS NOT NULL AND CHAR_LENGTH(TRIM(t.sku)) > 0",
        "COALESCE(t.artwork_required, m.artwork_required, 1) = 1",
        f"COALESCE(t.task_status, m.artwork_status, '') NOT IN {ARTWORK_NOT_REQUIRED_STATUS_SQL}",
        "COALESCE(t.task_status, m.artwork_status, '') <> 'unconfirmed'",
        f"({_artwork_current_year_expr(timeline_expr)} OR dispatch_release.id IS NOT NULL)",
        "(t.designer IS NULL OR CHAR_LENGTH(TRIM(t.designer)) = 0 OR t.designer IN ('未分配','待分配'))",
        f"NOT {image_done_expr}",
        f"NOT {parent_task_claim_expr}",
        f"NOT {parent_association_expr}",
        f"NOT {_assignment_child_covered_expr('t.sku')}",
    ]
    
    
    
    
    
    
    view_norm = (pending_view or "recent").strip().lower()   
    unassigned_conds.append(
        f"({timeline_expr} IS NULL OR {timeline_expr} >= DATE_SUB(NOW(), INTERVAL 30 DAY) "
        "OR dispatch_release.id IS NOT NULL)")
    unassigned_conds.append(f"(NOT {stale_not_required_expr} OR dispatch_release.id IS NOT NULL)")
    unassigned_params: Dict[str, Any] = {}
    if scope_names:
        
        _dev_keys = [f"dev_scope_{i}" for i in range(len(scope_names))]
        unassigned_conds.append(
            "TRIM(COALESCE(t.developer, m.developer)) IN ("
            + ", ".join(f":{k}" for k in _dev_keys) + ")"
        )
        for _k, _v in zip(_dev_keys, scope_names):
            unassigned_params[_k] = _v
    elif developer_scope:
        unassigned_conds.append("TRIM(COALESCE(t.developer, m.developer)) = :dev_scope")
        unassigned_params["dev_scope"] = developer_scope.strip()
    elif developer_filter:
        unassigned_conds.append("TRIM(COALESCE(t.developer, m.developer)) = :dev_filter")
        unassigned_params["dev_filter"] = developer_filter.strip()
    

    sort_sql_map = {
        "oldest": "COALESCE(t.confirmed_at, t.created_at, m.created_at) ASC, t.id ASC",
        "developer": "TRIM(COALESCE(t.developer, m.developer)) ASC, COALESCE(t.confirmed_at, t.created_at, m.created_at) ASC, t.id ASC",
        "group": "TRIM(COALESCE(t.developer, m.developer)) ASC, COALESCE(t.confirmed_at, t.created_at, m.created_at) ASC, t.id ASC",
        "sku": "t.sku ASC",
    }
    sort_sql = sort_sql_map.get(sort_norm, "COALESCE(t.confirmed_at, t.created_at, m.created_at) DESC, t.id DESC")

    
    
    unassigned_sql = text(f"""
        SELECT
            t.sku,
            t.id,
            COALESCE(t.source_record_id, m.fs_record_id, CONCAT('db:', t.sku)) AS record_id,
            COALESCE(t.developer, m.developer, pl.product_developer) AS developer,
            COALESCE(t.confirmed_at, t.created_at, m.created_at) AS feishu_created_at,
            m.product_name AS fs_product_name,
            pl.product_name AS pl_product_name,
            {main_image_expr} AS pl_pic_url,
            COALESCE(NULLIF(m.supplier_name, ''), NULLIF(pl.supplier_name, '')) AS supplier_name,
            COALESCE(NULLIF(CAST(m.supplier_quote_json AS CHAR), ''), NULLIF(CAST(pl.supplier_quote AS CHAR), '')) AS supplier_quote,
            COALESCE(NULLIF(m.supplier_name, ''), NULLIF(pl.supplier_name, '')) AS pl_supplier_name,
            COALESCE(NULLIF(CAST(m.supplier_quote_json AS CHAR), ''), NULLIF(CAST(pl.supplier_quote AS CHAR), '')) AS pl_supplier_quote,
            pl.purchase_remark AS purchase_remark,
            m.competitor_asin AS competitor_asin,
            t.artwork_note AS artwork_note,
            {main_image_expr} AS fs_image_link,
            {main_images_expr} AS fs_main_images,
            {artwork_images_expr} AS fs_content_images,
            COALESCE(t.image_uploaded_at, m.image_uploaded_at, t.completed_at) AS image_uploaded_at,
            COALESCE(t.completed_sets, m.image_completed_sets, 0) AS image_completed_sets,
            COALESCE(t.required_sets, m.artwork_required_sets, 1) AS artwork_required_sets,
            t.source_json AS artwork_source_json,
            {_artwork_outstanding_sets_sql()} AS artwork_remaining_sets,
            COALESCE(t.task_status, m.artwork_status) AS task_status,
            CAST(dispatch_release.event_detail AS CHAR) AS dispatch_release_detail,
            dispatch_release.actor AS dispatch_released_by,
            dispatch_release.occurred_at AS dispatch_released_at,
            (COALESCE(m.is_combo, 0) = 1 OR COALESCE(pl.is_combo, 0) = 1) AS pl_is_combo
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        LEFT JOIN {PRODUCTS_TABLE} pl ON {PRODUCT_SKU_JOIN_EXPR}
        LEFT JOIN {LISTING_PRODUCT_EVENTS_TABLE} dispatch_release ON dispatch_release.id = (
            SELECT MAX(release_event.id) FROM {LISTING_PRODUCT_EVENTS_TABLE} release_event
            WHERE release_event.sku = t.sku AND release_event.event_type = 'ARTWORK_RELEASED'
        )
        WHERE {' AND '.join(unassigned_conds)}
        ORDER BY {sort_sql}
    """)

    completed_at_expr = completion_dates.task_sql()
    
    stat_sql = text(f"""
        SELECT
            t.designer,
            COALESCE(t.developer, m.developer) AS developer,
            {_artwork_set_contribution_sql()} AS image_completed_sets,
            {_combo_child_expr('t.sku')} AS is_combo_child,
            {completed_at_expr} AS image_uploaded_at
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE {completed_at_expr} >= :start
          AND {completed_at_expr} < :next
          AND t.designer IS NOT NULL AND CHAR_LENGTH(TRIM(t.designer)) > 0
          AND t.designer NOT IN {INVALID_DESIGNER_SQL}
          AND {_constants.business_line_filter_sql('t.sku', business_line)}
    """)

    
    designers_sql = text(f"""
        SELECT t.designer, COUNT(DISTINCT t.sku) AS sku_count
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE t.designer IS NOT NULL AND CHAR_LENGTH(TRIM(t.designer)) > 0
          AND t.designer NOT IN {INVALID_DESIGNER_SQL}
          AND CHAR_LENGTH(t.designer) BETWEEN 2 AND 30
          AND COALESCE(t.artwork_required, m.artwork_required, 1) = 1
          AND COALESCE(t.task_status, m.artwork_status, '') NOT IN {ARTWORK_NOT_REQUIRED_STATUS_SQL}
          AND {_artwork_current_year_expr(timeline_expr)}
          AND {_constants.business_line_filter_sql('t.sku', business_line)}
        GROUP BY t.designer
        ORDER BY t.designer
    """)

    
    
    
    
    
    filter_scope_sql = ""
    filter_params: Dict[str, Any] = {}
    if scope_names:
        _fkeys = [f"f_dev_{i}" for i in range(len(scope_names))]
        filter_scope_sql = (
            "AND TRIM(COALESCE(t.developer, m.developer)) IN ("
            + ", ".join(f":{k}" for k in _fkeys) + ")"
        )
        filter_params = {k: v for k, v in zip(_fkeys, scope_names)}
    elif developer_scope:
        filter_scope_sql = "AND TRIM(COALESCE(t.developer, m.developer)) = :f_dev_scope"
        filter_params = {"f_dev_scope": developer_scope.strip()}
    if business_line:
        filter_scope_sql += " AND " + _constants.business_line_filter_sql("t.sku", business_line)
    filter_scope_sql += " AND " + visible_sql()
    filter_sql = text(f"""
        SELECT TRIM(COALESCE(t.developer, m.developer)) AS developer,
               COUNT(DISTINCT t.sku) AS sku_count
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE COALESCE(t.artwork_required, m.artwork_required, 1) = 1
          AND COALESCE(t.task_status, m.artwork_status, '') NOT IN {ARTWORK_NOT_REQUIRED_STATUS_SQL}
          AND COALESCE(t.task_status, m.artwork_status, '') <> 'unconfirmed'
          AND {_artwork_current_year_expr(timeline_expr)}
          AND (t.designer IS NULL OR CHAR_LENGTH(TRIM(t.designer)) = 0 OR t.designer IN ('未分配','待分配'))
          AND NOT {image_done_expr}
          AND NOT {stale_not_required_expr}
          AND NOT {parent_task_claim_expr}
          AND NOT {parent_association_expr}
          AND NOT {_assignment_child_covered_expr('t.sku')}
          AND COALESCE(t.developer, m.developer) IS NOT NULL
          AND CHAR_LENGTH(TRIM(COALESCE(t.developer, m.developer))) > 0
          {filter_scope_sql}
        GROUP BY TRIM(COALESCE(t.developer, m.developer))
        ORDER BY TRIM(COALESCE(t.developer, m.developer)) ASC
    """)

    
    
    
    
    
    
    
    
    
    
    
    designer_load_sql = text(f"""
        SELECT
            t.designer,
            COUNT(DISTINCT t.sku) AS assigned_total,
            SUM(CASE WHEN NOT {image_done_expr}
                      AND NOT {stale_not_required_expr}
                      AND NOT {_folded_into_parent_expr('t.sku')}
                      AND NOT {_group_already_done_expr('t.sku')}
                THEN 1 ELSE 0 END) AS in_hand,
            SUM(CASE WHEN NOT {image_done_expr}
                      AND NOT {stale_not_required_expr}
                      AND NOT {_folded_into_parent_expr('t.sku')}
                      AND NOT {_in_any_artwork_group_expr('t.sku')}
                THEN ({_artwork_outstanding_sets_sql()}) * {factor_sql()} ELSE 0 END) AS in_hand_sets_single,
            SUM(CASE WHEN NOT {image_done_expr}
                      AND NOT {stale_not_required_expr}
                      AND NOT {_folded_into_parent_expr('t.sku')}
                      AND NOT {_in_any_artwork_group_expr('t.sku')}
                THEN 1 ELSE 0 END) AS in_hand_cards_single,
            -- 积压(2026-07-21)= 在手 + 分配超 {ARTWORK_AGED_BACKLOG_DAYS} 天还没出图。
            -- 排除口径与 in_hand 完全一致(折叠子/已完成组不算),只多一条「分配够久」。
            -- ★ 注释里绝不能出现「冒号紧跟中文」—— text() 会把它当绑定参数(见上方 §1837 警告)。
            SUM(CASE WHEN NOT {image_done_expr}
                      AND NOT {stale_not_required_expr}
                      AND NOT {_folded_into_parent_expr('t.sku')}
                      AND NOT {_group_already_done_expr('t.sku')}
                      AND t.assigned_at IS NOT NULL
                      AND t.assigned_at < NOW() - INTERVAL {ARTWORK_AGED_BACKLOG_DAYS} DAY
                THEN 1 ELSE 0 END) AS aged_backlog,
            SUM(CASE WHEN {completed_at_expr} >= :start
                       AND {completed_at_expr} < :next
                THEN {_artwork_set_contribution_sql()}
                ELSE 0 END) AS month_sets,
            SUM(CASE WHEN {completed_at_expr} >= :start
                       AND {completed_at_expr} < :next
                THEN 1 ELSE 0 END) AS month_skus
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE t.designer IS NOT NULL AND CHAR_LENGTH(TRIM(t.designer)) > 0
          AND t.designer NOT IN {EXCLUDED_DESIGNER_SQL}
          AND CHAR_LENGTH(t.designer) BETWEEN 2 AND 30
          AND COALESCE(t.artwork_required, m.artwork_required, 1) = 1
          AND COALESCE(t.task_status, m.artwork_status, '') NOT IN {ARTWORK_NOT_REQUIRED_STATUS_SQL}
          AND {_artwork_current_year_expr(timeline_expr)}
          AND {_constants.business_line_filter_sql('t.sku', business_line)}
        GROUP BY t.designer
    """)

    
    
    
    
    
    
    designer_group_load_sql = text(f"""
        SELECT
            g.designer,
            COUNT(*) AS group_cards,
            COALESCE(SUM(({_group_outstanding_sets_sql('g')}) * {group_factor_sql()}), 0) AS group_sets
        FROM {LISTING_ARTWORK_GROUPS_TABLE} g
        WHERE g.designer IS NOT NULL AND CHAR_LENGTH(TRIM(g.designer)) > 0
          AND g.designer NOT IN {EXCLUDED_DESIGNER_SQL}
          AND g.status = 'active'
          AND {_group_not_done_expr('g')}
          AND ({'1=1' if not business_line else f"EXISTS (SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm_line WHERE gm_line.group_id = g.id AND {_constants.business_line_filter_sql('gm_line.sku', business_line)})"})
        GROUP BY g.designer
    """)

    daily_sql = text(f"""
        SELECT
            t.designer,
            COUNT(DISTINCT t.sku) AS sku_count,
            SUM({_artwork_set_contribution_sql()}) AS sets
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE {completed_at_expr} >= :start
          AND {completed_at_expr} < :next
          AND t.designer IS NOT NULL AND CHAR_LENGTH(TRIM(t.designer)) > 0
          AND t.designer NOT IN {EXCLUDED_DESIGNER_SQL}
          AND CHAR_LENGTH(t.designer) BETWEEN 2 AND 30
          AND {_constants.business_line_filter_sql('t.sku', business_line)}
        GROUP BY t.designer
    """)

    trend_sql = text(f"""
        SELECT
            DATE({completed_at_expr}) AS report_day,
            t.designer,
            SUM({_artwork_set_contribution_sql()}) AS sets
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        WHERE {completed_at_expr} >= :start
          AND {completed_at_expr} < :next
          AND t.designer IS NOT NULL AND CHAR_LENGTH(TRIM(t.designer)) > 0
          AND t.designer NOT IN {EXCLUDED_DESIGNER_SQL}
          AND CHAR_LENGTH(t.designer) BETWEEN 2 AND 30
          AND {_constants.business_line_filter_sql('t.sku', business_line)}
        GROUP BY DATE({completed_at_expr}), t.designer
    """)

    
    with engine.connect() as conn:
        unassigned_rows = conn.execute(unassigned_sql, unassigned_params).mappings().all()
        try:
            
            
            from listing.services.artwork_p0 import long_pending_count as _lp_count
            long_pending_count = _lp_count(
                engine, days=30,
                developer=(developer_scope or developer_filter or "").strip(),
                business_line=business_line)
        except Exception as _lp_exc:  # noqa: BLE001  计数挂了不拖垮看板
            print(f"[artwork] long-pending count failed: {_lp_exc}")
            long_pending_count = -1
        try:
            
            
            
            
            from listing.services.artwork_p0 import (
                returned_pending_count as _rp_count,
            )
            returned_pending_count = _rp_count(
                engine,
                developer=(developer_scope or developer_filter or "").strip(),
                business_line=business_line)
        except Exception as _rp_exc:  # noqa: BLE001
            print(f"[artwork] returned-pending count failed: {_rp_exc}")
            returned_pending_count = -1
        stat_rows = conn.execute(stat_sql, {"start": start_dt, "next": next_dt}).mappings().all()
        designer_rows = conn.execute(designers_sql).mappings().all()
        filter_rows = conn.execute(filter_sql, filter_params).mappings().all()
        designer_load_rows = conn.execute(
            designer_load_sql, {"start": start_dt, "next": next_dt}
        ).mappings().all()
        designer_group_load_rows = conn.execute(designer_group_load_sql).mappings().all()
        daily_rows = conn.execute(
            daily_sql, {"start": report_start_dt, "next": report_next_dt}
        ).mappings().all()
        trend_rows = conn.execute(
            trend_sql, {"start": trend_start_dt, "next": trend_next_dt}
        ).mappings().all()
        
        
        from listing.services.artwork_quota import group_only_completions_by_designer as _gonly
        gcards_report = _gonly(conn, ph_only=False, start_dt=report_start_dt, next_dt=report_next_dt, business_line=business_line or None)
        gcards_month = _gonly(conn, ph_only=False, start_dt=start_dt, next_dt=next_dt, business_line=business_line or None)
        gcards_trend = _gonly(conn, ph_only=False, start_dt=trend_start_dt, next_dt=trend_next_dt, business_line=business_line or None)
        
        from listing.services.artwork_revision_credits import credit_cards_by_designer as _rcards
        from listing.services.artwork_contributions import contribution_cards as _extra_cards
        for _win, _dst in (
            ((report_start_dt, report_next_dt), gcards_report),
            ((start_dt, next_dt), gcards_month),
            ((trend_start_dt, trend_next_dt), gcards_trend),
        ):
            for _d, _cards in _rcards(conn, start_dt=_win[0], next_dt=_win[1], business_line=business_line).items():
                _dst.setdefault(_d, []).extend(_cards)
            
            try:
                extra_cards = _extra_cards(
                    start_dt=_win[0], next_dt=_win[1], business_line=business_line, strict=True,
                )
            except Exception:
                if owns_manager_build and manager_build_event is not None:
                    _finish_artwork_manager_build(cache_key, manager_build_event)
                raise
            for _d, _cards in extra_cards.items():
                _dst.setdefault(_d, []).extend(_cards)

    
    
    from listing.services import artwork_groups as _artwork_groups

    unassigned_items: List[Dict[str, Any]] = []
    for r in unassigned_rows:
        row_dict = dict(r)
        main_img = _artwork_main_image_from_row(row_dict)
        artwork_images = _artwork_images_from_row(row_dict)
        product_name = (r.get("fs_product_name") or r.get("pl_product_name") or "") or ""
        tag = _artwork_item_tag(product_name, r.get("sku"))
        brief = _artwork_groups._product_artwork_brief(
            row_dict,
            group_note=row_dict.get("artwork_note"),
        )
        try:
            release_detail = json.loads(r.get("dispatch_release_detail") or "{}")
        except (TypeError, ValueError):
            release_detail = {}
        unassigned_items.append({
            "sku": r["sku"],
            "recordId": r.get("record_id"),
            "developer": _clean_developer(r.get("developer")) or "-",
            "group": "未分组",  
            "productName": product_name,
            "supplierName": brief.get("supplierName") or _supplier_name_from_row(row_dict),
            "supplierLinks": brief.get("supplierLinks") or [],
            "amazonLinks": brief.get("amazonLinks") or [],
            "competitorAsin": brief.get("competitorAsin"),
            "purchaseNotes": brief.get("purchaseNotes"),
            "materialMismatch": bool(brief.get("materialMismatch")),
            "artworkNote": brief.get("artworkNote"),
            "tag": tag,
            
            
            "bizLine": _constants.biz_line_of(r["sku"]),
            "bizLineLabel": _constants.biz_line_label(r["sku"]),
            "productImage": main_img,
            "mainImage": main_img,
            "artworkMainImage": artwork_images[0] if artwork_images else None,
            "artworkImages": artwork_images,
            "fallbackImage": _artwork_fallback_image_from_row(row_dict, main_img),
            "imageUploadedAt": _to_iso(r.get("image_uploaded_at")),
            "imageCompletedSets": float(r.get("image_completed_sets") or 0),
            "artworkRequiredSets": sets_num(r.get("artwork_required_sets")),
            "artworkWorkload": public_workload(r.get("artwork_source_json"), r.get("artwork_required_sets")),
            "artworkImageSets": sets_num(r.get("artwork_remaining_sets")),
            "artworkRemainingSets": sets_num(r.get("artwork_remaining_sets")),
            "taskStatus": r.get("task_status"),
            "releaseReason": release_detail.get("reason", "") if isinstance(release_detail, dict) else "",
            "releasedBy": r.get("dispatch_released_by") or "",
            "releasedAt": _to_iso(r.get("dispatch_released_at")),
            "isCombo": int(r.get("pl_is_combo") or 0) == 1,
            "createdAt": _to_iso(r.get("feishu_created_at")),
            "_rowId": int(r.get("id") or 0),
        })

    unassigned_context = unassigned_items
    
    if search:
        s_lower = search.lower()
        unassigned_items = [
            it for it in unassigned_items
            if any(s_lower in str(it.get(k) or "").lower()
                   for k in ("sku", "productName", "supplierName", "developer", "group"))
        ]

    if business_line:
        unassigned_items = [item for item in unassigned_items if item["bizLine"] == business_line]
    tag_counts: Dict[str, int] = {}
    for item in unassigned_items:
        tag_name = item.get("tag") or "其他"
        tag_counts[tag_name] = tag_counts.get(tag_name, 0) + 1
    if tag_filter:
        unassigned_items = [it for it in unassigned_items if (it.get("tag") or "其他") == tag_filter]

    
    
    
    
    
    
    
    
    if (scope_names or developer_scope) and not unassigned_items:
        all_tasks: List[Dict[str, Any]] = []
    else:
        all_tasks = _artwork_groups.build_assignment_tasks(
            engine, unassigned_items, context_rows=unassigned_context,
        )
    
    scoped_tasks = []
    for task in all_tasks:
        line = _constants.biz_line_of_skus(task.get("skus") or [task.get("sku")])
        task["bizLine"] = line
        task["bizLineLabel"] = "跨线待核对" if line == "mixed" else _constants.BIZ_LINE_LABELS[line]
        if not business_line or line in (business_line, "mixed"):
            scoped_tasks.append(task)
    all_tasks = scoped_tasks
    task_total = len(all_tasks)
    sku_total = sum(t["skuCount"] for t in all_tasks)
    paged_tasks = all_tasks[offset : offset + limit_val]
    total_pages = (task_total + limit_val - 1) // limit_val if limit_val else 1
    total_pages = max(1, total_pages)

    
    total_sets = 0
    total_skus = 0
    group_agg: Dict[str, Dict[str, Any]] = {}
    designer_agg: Dict[str, Dict[str, Any]] = {}
    for r in stat_rows:
        sets = float(r.get("image_completed_sets") or 0)
        
        grp = "未分组"
        designer = (str(r.get("designer") or "").strip()) or "未填写"
        total_sets += sets
        total_skus += 1
        g = group_agg.setdefault(grp, {"group": grp, "sets": 0, "skuCount": 0})
        g["sets"] += sets
        g["skuCount"] += 1
        d_key = f"{designer}|{grp}"
        d = designer_agg.setdefault(d_key, {"designer": designer, "group": grp, "sets": 0, "skuCount": 0})
        d["sets"] += sets
        d["skuCount"] += 1

    for designer, cards in gcards_month.items():
        for card in cards:
            if not (card.get("isRevisedWork") or card.get("isAdditionalArtwork")):
                continue
            sets = float(card.get("completedSets") or 0)
            count = len(card.get("memberSkus") or []) or 1
            total_sets += sets
            total_skus += count
            g = group_agg.setdefault("未分组", {"group": "未分组", "sets": 0, "skuCount": 0})
            g["sets"] += sets
            g["skuCount"] += count
            d = designer_agg.setdefault(f"{designer}|未分组", {
                "designer": designer, "group": "未分组", "sets": 0, "skuCount": 0,
            })
            d["sets"] += sets
            d["skuCount"] += count

    by_group = sorted(group_agg.values(), key=lambda x: (-x["sets"], x["group"]))
    by_designer = sorted(designer_agg.values(), key=lambda x: (-x["sets"], x["designer"]))

    
    load_lookup: Dict[str, Dict[str, Any]] = {}
    for r in designer_load_rows:
        name = str(r.get("designer") or "").strip()
        load_lookup[name] = {
            "assignedTotal": int(r.get("assigned_total") or 0),
            "inHand": int(r.get("in_hand") or 0),
            
            
            "inHandCards": int(r.get("in_hand_cards_single") or 0),
            "inHandSets": float(r.get("in_hand_sets_single") or 0),
            "monthSets": float(r.get("month_sets") or 0),
            "monthSkus": int(r.get("month_skus") or 0),
            "agedBacklog": int(r.get("aged_backlog") or 0),
        }
    
    for r in designer_group_load_rows:
        name = str(r.get("designer") or "").strip()
        if not name:
            continue
        slot = load_lookup.setdefault(name, _empty_designer_load())
        slot["inHandCards"] += int(r.get("group_cards") or 0)
        slot["inHandSets"] += float(r.get("group_sets") or 0)
    for slot in load_lookup.values():
        slot["inHandSets"] = round(float(slot.get("inHandSets") or 0), 3)  
    for name, cards in gcards_month.items():
        slot = load_lookup.setdefault(name, _empty_designer_load())
        slot["monthSets"] = round(slot["monthSets"] + sum(float(c.get("completedSets") or 0) for c in cards), 3)
        slot["monthSkus"] += sum(len(c.get("memberSkus") or []) or 1 for c in cards)
    designers_out: List[Dict[str, Any]] = []
    designer_count_lookup = {
        str(r.get("designer") or "").strip(): int(r.get("sku_count") or 0)
        for r in designer_rows
        if str(r.get("designer") or "").strip()
    }
    display_roster = list(roster)
    
    for name in display_roster:
        if name in ARTWORK_EXCLUDED_DESIGNERS:
            continue
        
        
        
        
        if developer_scope and name != developer_scope.strip():
            continue
        count = designer_count_lookup.get(name, 0)
        load = load_lookup.get(name) or {**_empty_designer_load(), "assignedTotal": count}
        designers_out.append({
            "name": name,
            "displayName": artwork_designer_display_name(name),
            "count": count,
            **load,
        })
    order_map = {name: idx for idx, name in enumerate(display_roster)}
    designers_out.sort(key=lambda x: order_map.get(x["name"], 999))
    
    _attach_throughput(designers_out)

    daily_lookup: Dict[str, Dict[str, int]] = {}
    for r in daily_rows:
        name = str(r.get("designer") or "").strip()
        daily_lookup[name] = {
            "todaySets": float(r.get("sets") or 0),
            "todaySkus": int(r.get("sku_count") or 0),
        }
    for name, cards in gcards_report.items():
        slot = daily_lookup.setdefault(name, {"todaySets": 0, "todaySkus": 0})
        slot["todaySets"] = round(slot["todaySets"] + sum(float(c.get("completedSets") or 0) for c in cards), 3)
        slot["todaySkus"] += sum(len(c.get("memberSkus") or []) or 1 for c in cards)
    trend_day_count = max(1, (trend_next_dt - trend_start_dt).days)
    trend_days = [trend_start_dt + timedelta(days=i) for i in range(trend_day_count)]
    weekday_labels = ["一", "二", "三", "四", "五", "六", "日"]
    trend_lookup: Dict[Tuple[str, str], int] = {}
    for r in trend_rows:
        name = str(r.get("designer") or "").strip()
        day_key = _to_iso(r.get("report_day")) or ""
        trend_lookup[(name, day_key[:10])] = float(r.get("sets") or 0)
    for name, cards in gcards_trend.items():
        for c in cards:
            day_key = str(c.get("completedAt") or "")[:10]
            if not day_key:
                continue
            key = (name, day_key)
            trend_lookup[key] = round(trend_lookup.get(key, 0) + float(c.get("completedSets") or 0), 3)

    daily_designers: List[Dict[str, Any]] = []
    trend_designers: List[Dict[str, Any]] = []
    for d in designers_out:
        name = d["name"]
        day_stats = daily_lookup.get(name, {"todaySets": 0, "todaySkus": 0})
        today_sets = float(day_stats.get("todaySets") or 0)
        daily_designers.append({
            "name": name,
            "displayName": d.get("displayName") or artwork_designer_display_name(name),
            **day_stats,
            "sets": today_sets,
            "skuCount": int(day_stats.get("todaySkus") or 0),
            "inHand": int(d.get("inHand") or 0),
            "inHandCards": int(d.get("inHandCards") or 0),
            "inHandSets": round(float(d.get("inHandSets") or 0), 3),
            "isZero": today_sets == 0,
        })
        values = [trend_lookup.get((name, item.isoformat()), 0) for item in trend_days]
        average_sets, avg = (monthly_average(trend_days, values, average_basis) if average_basis else
                             (sum(values), round(sum(values) / len(values), 1) if values else 0))
        trend_designers.append({
            "name": name,
            "displayName": d.get("displayName") or artwork_designer_display_name(name),
            "values": values,
            "average": avg,
            "averageSets": average_sets,
            "todaySets": today_sets,
            "periodSets": today_sets,
            "inHand": int(d.get("inHand") or 0),
            "inHandCards": int(d.get("inHandCards") or 0),
            "inHandSets": round(float(d.get("inHandSets") or 0), 3),
        })
    daily_designers.sort(key=lambda x: (-float(x.get("todaySets") or 0), x["name"]))
    trend_designers.sort(key=lambda x: (-float(x.get("todaySets") or 0), x["name"]))

    
    group_counts: Dict[str, int] = {}
    developer_options: List[Dict[str, Any]] = []
    for r in filter_rows:
        grp = "未分组"
        dev = _clean_developer(r.get("developer"))
        cnt = int(r.get("sku_count") or 0)
        group_counts[grp] = group_counts.get(grp, 0) + cnt
        if dev:
            developer_options.append({"name": dev, "group": grp, "count": cnt})

    groups_list = sorted(
        [{"name": k, "count": v} for k, v in group_counts.items()],
        key=lambda x: x["name"],
    )
    developer_options.sort(key=lambda x: x["name"])

    from listing.services.artwork_delivery import attach_to_tasks
    attach_to_tasks(engine, paged_tasks)
    result = {
        "month": month_label,
        "businessLine": business_line,
        "unassigned": paged_tasks,
        "pendingView": view_norm,
        "longPendingCount": long_pending_count,
        "returnedPendingCount": returned_pending_count,
        "unassignedTotal": sku_total,
        "unassignedTaskTotal": task_total,
        "unassignedTotalPages": total_pages,
        "currentPage": page_val,
        "limit": limit_val,
        "sort": sort_norm,
        "period": period_norm,
        "activeFilters": {
            "group": group_filter,
            "developer": developer_scope or developer_filter,
            "businessLine": business_line,
        },
        "filterOptions": {
            "groups": groups_list,
            "developers": developer_options,
            "tags": [
                {"name": k, "count": v}
                for k, v in sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))
            ],
        },
        "designers": designers_out,
        "daily": {
            "date": day_dt.isoformat(),
            "scope": period_norm,
            "startDate": report_start_dt.isoformat(),
            "endDate": (report_next_dt - timedelta(days=1)).isoformat(),
            "totalSets": round(sum(float(x.get("todaySets") or 0) for x in daily_designers), 3),
            "totalSkus": sum(int(x.get("todaySkus") or 0) for x in daily_designers),
            "designers": daily_designers,
        },
        "trend": {
            "scope": period_norm,
            "averageBasis": average_basis,
            "days": [
                {
                    "date": item.isoformat(),
                    "label": str(item.day) if period_norm == "month" else ("今" if item == day_dt else weekday_labels[item.weekday()]),
                    "isToday": item == _artwork_report_date(None),
                    "isReportDate": item == day_dt,
                    "isWorkday": is_workday(item, trend_calendar) if average_basis and trend_calendar is not None else None,
                }
                for item in trend_days
            ],
            "designers": trend_designers,
        },
        "stats": {
            "totalSets": round(total_sets, 3),
            "totalSkus": total_skus,
            "byGroup": by_group,
            "byDesigner": by_designer,
        },
    }
    set_cached_artwork_manager(cache_key, result)
    if owns_manager_build and manager_build_event is not None:
        _finish_artwork_manager_build(cache_key, manager_build_event)
    return result


def get_artwork_designer_completions(
    engine: Engine,
    *,
    designer: str,
    period: str = "day",
    report_date: str = "",
    month: str = "",
    search: str = "",
    limit: int = 100,
    page: int = 1,
    business_line: str = "",
    strict_business_line: bool = False,
) -> Dict[str, Any]:
    """Designer completion drill-down for the manager daily cards.

    The completed timestamp intentionally matches the manager dashboard stats:
    COALESCE(task image_uploaded_at, master image_uploaded_at, task completed_at).
    """
    designer_norm = str(designer or "").strip()
    if not designer_norm:
        raise ValueError("designer is required")
    start_dt, next_dt, period_norm = _artwork_completion_range(
        period=period,
        report_date=report_date,
        month=month,
    )
    limit_val = max(1, min(int(limit or 100), 200))
    page_val = max(1, int(page or 1))
    offset = (page_val - 1) * limit_val
    completed_at_expr = completion_dates.task_sql()
    main_image_expr = _main_image_url_expr("t.sku", master_alias="m", product_alias="pl")
    artwork_image_count_expr = (
        f"(SELECT COUNT(*) FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_art "
        f"WHERE {_image_sku_match('pi_art', 't.sku')} "
        "AND pi_art.image_type = 'artwork' "
        "AND COALESCE(pi_art.status, 'success') IN ('success', 'legacy_non_bed') "
        "AND pi_art.image_url IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(pi_art.image_url)) > 0)"
    )

    conds = [
        "TRIM(t.designer) = :designer",
        _constants.business_line_filter_sql("t.sku", business_line),
        f"t.designer NOT IN {EXCLUDED_DESIGNER_SQL}",
        f"{completed_at_expr} >= :start",
        f"{completed_at_expr} < :next",
    ]
    params: Dict[str, Any] = {
        "designer": designer_norm,
        "start": start_dt,
        "next": next_dt,
    }
    if search:
        conds.append(
            "(t.sku LIKE :search OR m.product_name LIKE :search "
            "OR pl.product_name LIKE :search OR COALESCE(t.developer, m.developer, pl.product_developer) LIKE :search)"
        )
        params["search"] = f"%{str(search).strip()}%"

    where_sql = " AND ".join(conds)
    items_sql = text(f"""
        SELECT
            t.sku,
            COALESCE(m.product_name, pl.product_name, '') AS product_name,
            COALESCE(t.developer, m.developer, pl.product_developer, '-') AS developer,
            pl.supplier_name AS supplier_name,
            {main_image_expr} AS main_image,
            {completed_at_expr} AS completed_at,
            COALESCE(t.completed_sets, m.image_completed_sets, 1) AS completed_sets,
            t.completed_sets AS task_completed_sets_raw,
            {_artwork_set_contribution_sql()} AS set_contribution,
            {_combo_child_expr('t.sku')} AS is_combo_child,
            (CASE WHEN t.sku NOT REGEXP '-[0-9]+$'
                   AND COALESCE(m.is_combo, pl.is_combo, 0) = 1 THEN 1 ELSE 0 END) AS is_combo_parent,
            {_root_sku_expr('t.sku')} AS root_sku,
            {artwork_image_count_expr} AS artwork_image_count
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        LEFT JOIN {PRODUCTS_TABLE} pl ON {PRODUCT_SKU_JOIN_EXPR}
            AND pl.id = (SELECT MAX(pl2.id) FROM {PRODUCTS_TABLE} pl2
                          WHERE pl2.sku = pl.sku)
        WHERE {where_sql}
        ORDER BY {completed_at_expr} DESC, t.sku ASC
        LIMIT {limit_val} OFFSET {offset}
    """)
    
    
    
    
    
    
    
    total_sql = text(f"""
        SELECT
            COUNT(DISTINCT t.sku) AS total_skus,
            SUM({_artwork_set_contribution_sql()}) AS total_sets
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
        LEFT JOIN {PRODUCTS_TABLE} pl ON {PRODUCT_SKU_JOIN_EXPR}
            AND pl.id = (SELECT MAX(pl2.id) FROM {PRODUCTS_TABLE} pl2
                          WHERE pl2.sku = pl.sku)
        WHERE {where_sql}
    """)

    with engine.connect() as conn:
        item_rows = conn.execute(items_sql, params).mappings().all()
        total_row = conn.execute(total_sql, params).mappings().first() or {}
        
        
        
        from listing.services.artwork_quota import group_only_completions_by_designer
        group_cards = group_only_completions_by_designer(
            conn, ph_only=False,
            start_dt=start_dt, next_dt=next_dt, designer=designer_norm,
            business_line=business_line or None,
        ).get(designer_norm, [])
        
        from listing.services.artwork_revision_credits import credit_cards_by_designer
        credit_cards = credit_cards_by_designer(
            conn, start_dt=start_dt, next_dt=next_dt, designer=designer_norm,
            business_line=business_line,
        ).get(designer_norm, [])
        from listing.services.artwork_contributions import contribution_cards
        credit_cards.extend(contribution_cards(
            start_dt=start_dt, next_dt=next_dt, designer=designer_norm,
            business_line=business_line, strict=True,
        ).get(designer_norm, []))

    if strict_business_line and business_line:
        group_cards = [card for card in group_cards
                       if all(_constants.biz_line_of(sku) == business_line
                              for sku in (card.get("memberSkus") or [card.get("sku")]))]

    
    
    
    
    items: List[Dict[str, Any]] = []
    combo_index: Dict[str, int] = {}
    for r in item_rows:
        row = dict(r)
        sku = row.get("sku") or ""
        contrib = float(row.get("set_contribution") or 0)
        img_count = int(row.get("artwork_image_count") or 0)
        is_child = bool(row.get("is_combo_child"))
        is_parent = bool(row.get("is_combo_parent"))
        if is_child or is_parent:
            root = row.get("root_sku") or sku
            idx = combo_index.get(root)
            if idx is None:
                items.append({
                    "sku": root,
                    "productName": row.get("product_name") or "",
                    "developer": _clean_developer(row.get("developer")) or "-",
                    "supplierName": row.get("supplier_name") or "",
                    "mainImage": row.get("main_image"),
                    "completedAt": _to_iso(row.get("completed_at")),
                    "completedSets": contrib,
                    "artworkImageCount": img_count,
                    "isComboGroup": True,
                    "memberSkus": [sku],
                    "_hasParent": is_parent,
                })
                combo_index[root] = len(items) - 1
            else:
                card = items[idx]
                if sku not in card["memberSkus"]:
                    card["memberSkus"].append(sku)
                card["completedSets"] += contrib
                card["artworkImageCount"] += img_count
                
                if is_parent and not card.get("_hasParent"):
                    card["sku"] = root
                    card["productName"] = row.get("product_name") or card["productName"]
                    card["mainImage"] = row.get("main_image") or card["mainImage"]
                    card["developer"] = _clean_developer(row.get("developer")) or card["developer"]
                    card["completedAt"] = _to_iso(row.get("completed_at")) or card["completedAt"]
                    card["_hasParent"] = True
        else:
            
            
            
            
            
            
            
            
            
            
            
            sets = contrib
            items.append({
                "sku": sku,
                "productName": row.get("product_name") or "",
                "developer": _clean_developer(row.get("developer")) or "-",
                "supplierName": row.get("supplier_name") or "",
                "mainImage": row.get("main_image"),
                "completedAt": _to_iso(row.get("completed_at")),
                "completedSets": sets,
                "artworkImageCount": img_count,
                "isComboGroup": False,
            })

    for card in items:
        if card.get("isComboGroup"):
            card.pop("_hasParent", None)
            card["comboSkuCount"] = len(card.get("memberSkus") or [])
            

    
    group_sets_extra = 0.0
    group_skus_extra = 0
    kw = str(search or "").strip().lower()
    for c in group_cards:
        if kw and not any(
            kw in str(v or "").lower()
            for v in [c.get("sku"), c.get("productName"), c.get("developer"), *(c.get("memberSkus") or [])]
        ):
            continue
        group_sets_extra += float(c.get("completedSets") or 0)
        group_skus_extra += len(c.get("memberSkus") or []) or 1
        if offset == 0:
            items.append({
                "sku": c.get("sku") or "",
                "productName": c.get("productName") or "",
                "developer": _clean_developer(c.get("developer")) or "-",
                "supplierName": "",
                "mainImage": c.get("mainImage"),
                "completedAt": c.get("completedAt") or "",
                "completedSets": float(c.get("completedSets") or 0),
                "artworkImageCount": 0,
                "isComboGroup": True,
                
                
                "groupId": c.get("groupId"),
                "groupLabel": c.get("groupLabel") or "关联组",
                "memberSkus": list(c.get("memberSkus") or []),
                "comboSkuCount": len(c.get("memberSkus") or []) or 1,
            })
    
    for c in credit_cards:
        if kw and not any(
            kw in str(v or "").lower()
            for v in [c.get("sku"), c.get("productName"), c.get("developer"), *(c.get("memberSkus") or [])]
        ):
            continue
        group_sets_extra += float(c.get("completedSets") or 0)
        sku_count = (len(c.get("memberSkus") or []) or 1) if (c.get("isRevisedWork") or c.get("isAdditionalArtwork")) else 1
        group_skus_extra += sku_count
        if offset == 0:
            items.append({**c, "comboSkuCount": sku_count})
    if (group_cards or credit_cards) and offset == 0:
        items.sort(key=lambda x: str(x.get("completedAt") or ""), reverse=True)

    total = int(total_row.get("total_skus") or 0) + group_skus_extra
    total_sets = round(float(total_row.get("total_sets") or 0) + group_sets_extra, 3)
    total_pages = max(1, (total + limit_val - 1) // limit_val)
    return {
        "designer": designer_norm,
        "displayName": artwork_designer_display_name(designer_norm),
        "businessLine": business_line,
        "period": period_norm,
        "startDate": start_dt.isoformat(),
        "endDate": (next_dt - timedelta(days=1)).isoformat(),
        "items": items,
        "total": total,
        "totalSets": total_sets,
        "page": page_val,
        "limit": limit_val,
        "totalPages": total_pages,
    }
