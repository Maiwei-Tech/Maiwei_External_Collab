"""mwkj 库的 SQL 查询。

设计原则:
- 全部走 `listing.db.get_db_engine()` 复用 Listing 专用 engine,**不新建 connection**
- 所有按店铺 scope 过滤的查询都接 `store_names: list[str] | None` 参数
  - `None` → admin 全开(无 WHERE)
  - `[]`   → 空可见范围 → 强制 1=0
  - `list` → AND Shop_Name IN (...)
- 用 SQLAlchemy `text()` + bound params,绝不字符串拼接
- 原 Node SQL 见 src/server.js(git history commit `06e35e6` 之前的 backend/listing_legacy/)

共享开发依据见仓库 PROJECT_DOCUMENTATION.md 及 docs/modules/ 对应模块文档；个人计划文件不作为团队依赖。
"""
from __future__ import annotations

import json
import re
import threading
import time as _time
from typing import Any, Dict, List, Optional, Tuple, Union
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine
from local_image_store import local_product_url_regexp
from listing.services.image_cos import cos_url_regexp

from listing.constants import (
    SHOPS_TABLE,
    SP_AUTH_TABLE,
    LISTING_SUBMISSION_EVENTS_TABLE,
    PRODUCTS_TABLE,
    LINGXING_LISTING_TABLE,
    LISTING_ARTWORK_TASKS_TABLE,
    LISTING_ARTWORK_GROUPS_TABLE,
    LISTING_ARTWORK_GROUP_MEMBERS_TABLE,
    LISTING_COPY_VERSIONS_TABLE,
    LISTING_PRODUCT_EVENTS_TABLE,
    LISTING_PRODUCT_IMAGES_TABLE,
    LISTING_PRODUCT_MASTER_TABLE,
    FS_IMAGE_TABLE,
    FS_DATA_TABLE,
    STORE_STATUS_ACTIVE,
    sets_num,
    business_line_filter_sql,
)
from listing.services.artwork_dashboard import (
    _artwork_required_sets_sql,
    _artwork_outstanding_sets_sql,
    _artwork_revision_pending_expr,
    _sku_revision_pending_expr,
)

PRODUCT_SKU_COLLATION = "utf8mb4_0900_ai_ci"




NEW_TODAY_EXPR = (
    "(m.created_at >= CURDATE() OR EXISTS ("
    f"SELECT 1 FROM {LISTING_PRODUCT_EVENTS_TABLE} e "
    "WHERE e.sku = m.sku AND e.event_type = 'LINGXING_UPLOAD' "
    "AND e.created_at >= CURDATE()))"
)
IMAGE_BED_URL_REGEXP = (
    r"(^https?://([^/]+\.)?"
    r"(superbed\.cc|imgdb\.cc|imgdb\.cn|imgdd\.cc|imgos\.cn)(/|$))"
    "|(?-i:" + local_product_url_regexp() + ")"
    "|(?-i:" + cos_url_regexp() + ")"
)


def parse_combo_sku_list(value: Any) -> List[str]:
    """Parse productList.sku_list into an ordered, de-duplicated SKU list."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        raw_items = value
    else:
        text_value = str(value).strip()
        if not text_value:
            return []
        parsed: Any = None
        if text_value.startswith("["):
            try:
                parsed = json.loads(text_value)
            except Exception:
                parsed = None
        raw_items = parsed if isinstance(parsed, list) else re.split(r"[\s,;，、；]+", text_value)

    skus: List[str] = []
    seen: set[str] = set()
    for item in raw_items:
        sku = str(item or "").strip().strip("\"'")
        if not sku or sku in seen:
            continue
        seen.add(sku)
        skus.append(sku)
    return skus


def product_developer_owner_names(row: Dict[str, Any]) -> set[str]:
    """Return every developer name that can make a product visible in the list scope."""
    if row.get("deadline_owner"):
        return {str(row["deadline_owner"]).strip()}
    keys = (
        "master_developer",
        "task_developer",
        "productlist_developer",
        "fs_developer",
        "mysql_product_developer",
    )
    return {
        name
        for key in keys
        if (name := str((row or {}).get(key) or "").strip())
    }


def _norm_product_name(s: Any) -> str:
    """归一化品名用于「疑似错位」比对:去数量单位词 + 标点空格,便于识别真·不同产品。"""
    t = str(s or "").strip().lower()
    t = re.sub(r"(\d+)\s*(个装|件套|套装|pairs|sets|pair|set|pcs|cps|个|双|对|套|件|pc|条|只|张|片|袋|盒|卷)", r"\1", t)
    return re.sub(r"[\(\)（）\[\]【】\+\-、,，.。·\s/:：;；＋*x×]", "", t)


def product_names_mismatch(fs_name: Any, auth_name: Any) -> bool:
    """飞书品名 vs 领星/master 品名 是否「疑似错位」(飞书选品表串行导致的整体错位信号)。

    归一化后相似度 < 0.5 判为不同产品 → 该 SKU 的飞书单来源字段(竞品链接/采购资料)大概率也错位。
    纯格式差异(个装↔pcs、去括号)归一化后相同,不误报。任一侧为空则不判(返回 False)。
    """
    import difflib
    a = _norm_product_name(fs_name)
    b = _norm_product_name(auth_name)
    if not a or not b or a == b:
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() < 0.5


def _product_sku_join(
    product_col: str,
    unified_col: str,
    dedup: bool = True,
) -> str:
    """See the collaboration README for environment and data scope."""
    base = f"{product_col} = {unified_col} COLLATE {PRODUCT_SKU_COLLATION}"
    if not dedup:
        return base
    alias = product_col.rsplit(".", 1)[0]
    
    
    
    from listing.services.product_identity import picked_id_sql

    fallback = (
        f"(SELECT MAX({alias}_dedup.id) FROM {PRODUCTS_TABLE} {alias}_dedup "
        f"WHERE {alias}_dedup.sku = {unified_col} COLLATE {PRODUCT_SKU_COLLATION})"
    )
    picked = picked_id_sql(unified_col, fallback)
    return (
        f"({base} AND ({alias}.id IS NULL OR {alias}.id = "
        f"{picked}))"
    )


MASTER_PRODUCT_SKU_JOIN_EXPR = _product_sku_join("p.sku", "m.sku")
COPY_MASTER_SKU_JOIN_EXPR = "cv.sku = m.sku"
TASK_MASTER_SKU_JOIN_EXPR = "t.sku = m.sku"
FS_TASK_SKU_JOIN_EXPR = "f.sku = t.sku COLLATE utf8mb4_general_ci"
ARTWORK_DONE_STATUS_SQL = "('done','completed','已完成','已发送')"
ARTWORK_NOT_REQUIRED_STATUS_SQL = "('not_required','无需作图','returned','已打回')"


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


_IMAGE_BED_URL_PY_RE = re.compile(IMAGE_BED_URL_REGEXP, re.IGNORECASE)


def _looks_image_bed(url: str) -> bool:
    """Public bed or controlled local delivery URL; same rule as SQL readers."""
    return bool(_IMAGE_BED_URL_PY_RE.match((url or "").strip()))


def _image_bed_url_sql(url_expr: str) -> str:
    return f"({url_expr} REGEXP '{IMAGE_BED_URL_REGEXP}')"


def _root_main_image_fallback_sql(sku_expr: str) -> str:
    """See the collaboration README for environment and data scope."""
    root = _root_sku_expr(sku_expr)
    pi_root = (
        f"(SELECT pi_root.image_url FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_root "
        f"WHERE pi_root.sku = {root} AND pi_root.image_type = 'main' "
        "AND COALESCE(pi_root.status, 'success') = 'success' "
        "AND pi_root.image_url IS NOT NULL AND CHAR_LENGTH(TRIM(pi_root.image_url)) > 0 "
        f"AND {_image_bed_url_sql('pi_root.image_url')} "
        "ORDER BY pi_root.is_primary DESC, pi_root.sort_order ASC, pi_root.id DESC LIMIT 1)"
    )
    m_root = (
        f"(SELECT m_root.main_image_url FROM {LISTING_PRODUCT_MASTER_TABLE} m_root "
        f"WHERE m_root.sku = {root} "
        f"AND ({_image_bed_url_sql('m_root.main_image_url')} OR {_display_http_url_sql('m_root.main_image_url')}) "
        "LIMIT 1)"
    )
    p_root = (
        f"(SELECT p_root.pic_url FROM {PRODUCTS_TABLE} p_root "
        f"WHERE p_root.sku = {root} COLLATE {PRODUCT_SKU_COLLATION} "
        f"AND ({_image_bed_url_sql('p_root.pic_url')} OR {_display_http_url_sql('p_root.pic_url')}) "
        "LIMIT 1)"
    )
    return (
        f"CASE WHEN {sku_expr} REGEXP '-[0-9]+$' "
        f"THEN COALESCE({pi_root}, {m_root}, {p_root}) ELSE NULL END"
    )


def _display_http_url_sql(url_expr: str) -> str:
    """See the collaboration README for environment and data scope."""
    return (
        f"({url_expr} LIKE 'http%' "
        f"AND {url_expr} NOT LIKE '%open.feishu.cn%' "
        f"AND {url_expr} NOT LIKE '%larksuite%')"
    )


def _url_eq_sql(left_expr: str, right_expr: str) -> str:
    return (
        f"(CAST({left_expr} AS CHAR CHARACTER SET utf8mb4) COLLATE utf8mb4_unicode_ci) "
        f"= (CAST({right_expr} AS CHAR CHARACTER SET utf8mb4) "
        "COLLATE utf8mb4_unicode_ci)"
    )


def _artwork_done_expr(sku_expr: str = "m.sku") -> str:
    image_match = _image_sku_match("pi_done", sku_expr)
    return (
        "("
        f"EXISTS (SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_done "
        f"WHERE {image_match} "
        "AND pi_done.image_type = 'artwork' "
        "AND COALESCE(pi_done.status, 'success') = 'success' "
        "AND pi_done.image_url IS NOT NULL AND CHAR_LENGTH(TRIM(pi_done.image_url)) > 0 "
        f"AND {_image_bed_url_sql('pi_done.image_url')} "
        "LIMIT 1)"
        ")"
    )


def _artwork_image_evidence_expr(sku_expr: str = "m.sku") -> str:
    image_match = _image_sku_match("pi_state", sku_expr)
    return (
        "("
        f"EXISTS (SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_state "
        f"WHERE {image_match} "
        "AND pi_state.image_type = 'artwork' "
        "AND COALESCE(pi_state.status, 'success') = 'success' "
        "AND pi_state.image_url IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(pi_state.image_url)) > 0 "
        f"AND {_image_bed_url_sql('pi_state.image_url')} "
        "LIMIT 1)"
        ")"
    )


def _artwork_done_state_expr(
    sku_expr: str = "m.sku",
    *,
    task_alias: str = "t",
    master_alias: str = "m",
) -> str:
    """Completion state, separate from whether a public artwork URL is ready.

    Mirror synchronization can lag behind local delivery, so explicit
    task/master completion evidence still counts. Controlled product hash URLs
    count as delivery images; arbitrary legacy `/static` cache rows do not.
    """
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


def _group_already_done_expr(sku_expr: str = "t.sku") -> str:
    """See the collaboration README for environment and data scope."""
    return (
        f"(NOT {_sku_revision_pending_expr(sku_expr)} AND EXISTS ("
        f"SELECT 1 FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm_done "
        f"JOIN {LISTING_ARTWORK_GROUPS_TABLE} g_done ON g_done.id = gm_done.group_id "
        f"WHERE gm_done.sku = {sku_expr} AND g_done.status = 'active' "
        "AND g_done.task_status = 'done' LIMIT 1"
        "))"
    )


def _artwork_timeline_expr(task_alias: str = "t", master_alias: str = "m") -> str:
    return (
        f"CASE WHEN {_artwork_revision_pending_expr(task_alias, master_alias)} "
        f"THEN COALESCE({task_alias}.confirmed_at, {task_alias}.updated_at, {master_alias}.updated_at) "
        "ELSE "
        f"COALESCE({task_alias}.assigned_at, {task_alias}.confirmed_at, "
        f"{task_alias}.created_at, {master_alias}.created_at) END"
    )


def _artwork_done_at_display_expr(
    sku_expr: str = "m.sku",
    *,
    task_alias: str = "t",
    master_alias: str = "m",
) -> str:
    """See the collaboration README for environment and data scope."""
    root = _root_sku_expr(sku_expr)
    return (
        f"COALESCE({task_alias}.image_uploaded_at, {master_alias}.image_uploaded_at, "
        f"{task_alias}.completed_at, "
        f"(SELECT MAX(g_done_at.completed_at) "
        f"FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm_done_at "
        f"JOIN {LISTING_ARTWORK_GROUPS_TABLE} g_done_at "
        f"ON g_done_at.id = gm_done_at.group_id "
        f"WHERE gm_done_at.sku = {sku_expr} AND g_done_at.status = 'active' "
        f"AND g_done_at.task_status = 'done'), "
        
        
        f"(SELECT pt_done_at.image_uploaded_at FROM {LISTING_ARTWORK_TASKS_TABLE} pt_done_at "
        f"WHERE {sku_expr} REGEXP '-[0-9]+$' AND pt_done_at.sku = {root} "
        f"AND pt_done_at.image_uploaded_at IS NOT NULL LIMIT 1), "
        f"(SELECT pm_done_at.image_uploaded_at FROM {LISTING_PRODUCT_MASTER_TABLE} pm_done_at "
        f"WHERE {sku_expr} REGEXP '-[0-9]+$' AND pm_done_at.sku = {root} "
        f"AND pm_done_at.image_uploaded_at IS NOT NULL LIMIT 1))"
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


def _product_has_designer_expr() -> str:
    return (
        "(COALESCE(t.designer, m.designer) IS NOT NULL "
        "AND TRIM(COALESCE(t.designer, m.designer)) <> '' "
        "AND COALESCE(t.designer, m.designer) NOT IN ('未分配','待分配'))"
    )


def _product_artwork_state_condition(artwork_state: str, artwork_done_expr: str) -> Optional[str]:
    if artwork_state == "done":
        return artwork_done_expr

    has_designer = _product_has_designer_expr()
    if artwork_state == "in_progress":
        return f"(NOT {artwork_done_expr} AND {has_designer})"
    if artwork_state == "to_assign":
        return (
            f"(NOT {artwork_done_expr} AND NOT {has_designer} "
            "AND COALESCE(t.artwork_required, m.artwork_required) IS NULL)"
        )
    if artwork_state == "unassigned":
        return (
            f"(NOT {artwork_done_expr} AND NOT {has_designer} "
            "AND COALESCE(t.artwork_required, m.artwork_required) = 1 "
            "AND COALESCE(t.task_status, m.artwork_status, '') NOT IN "
            "('not_required','无需作图','returned','已打回','unconfirmed'))"
        )
    return None


_VARIANT_SUFFIX_RE = re.compile(r"-\d+$")


def _arrived_skus(conn, skus) -> set:
    """See the collaboration README for environment and data scope."""
    uniq = sorted({str(s or "").strip() for s in skus if str(s or "").strip()})
    if not uniq:
        return set()
    sql = text(
        "SELECT DISTINCT sku FROM fba_v2 "
        "WHERE sku IN :sk AND CAST(NULLIF(TRIM(afn_fulfillable_quantity), '') AS DECIMAL(18,2)) > 0"
    ).bindparams(bindparam("sk", expanding=True))
    try:
        return {str(r[0]) for r in conn.execute(sql, {"sk": uniq})}
    except Exception as exc:  # noqa: BLE001  到货只是排序加成,查不动不该拖垮列表
        print(f"[artwork] _arrived_skus failed: {exc}")
        return set()


def fetch_operator_main_image(engine, sku: str) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    s = str(sku or "").strip()
    if not s:
        return None
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    f"SELECT image_url FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                    "WHERE sku = :sku AND image_type = 'main' "
                    "AND source_table IN ('product_main_upload', 'product_main_url') "
                    "AND COALESCE(status, 'success') = 'success' "
                    "AND image_url IS NOT NULL AND CHAR_LENGTH(TRIM(image_url)) > 0 "
                    "ORDER BY is_primary DESC, uploaded_at DESC, id DESC LIMIT 1"
                ),
                {"sku": s},
            ).mappings().first()
        return (row.get("image_url") or "").strip() if row else None
    except Exception as exc:  # noqa: BLE001  取不到不该让详情 500,回落领星
        print(f"[detail] fetch_operator_main_image failed: {exc}")
        return None


def fetch_xbot_upload_main_image(engine, sku: str) -> Optional[str]:
    """影刀上传时写入的产品实拍主图(listing_product_images image_type='main',
    source_table='xbot_lingxing_upload')。

    ★仅作「新品兜底」用:领星把主图回传到 productList.pic_url 之前(新品同步有几小时延迟),
    详情商品主图会因 运营换主图(op_main)与 领星 pic_url 都空而显示「暂无商品主图」。此时回落到
    影刀上传的这张——它是影刀上架时传给领星的**产品实拍主图**(不是美工作图,美工图 source_table
    不同),安全,不会重蹈「美工图当商品主图」的覆辙。领星回传后,详情会自然优先用 p.pic_url 顶替。
    """
    s = str(sku or "").strip()
    if not s:
        return None
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    f"SELECT image_url FROM {LISTING_PRODUCT_IMAGES_TABLE} "
                    "WHERE sku = :sku AND image_type = 'main' "
                    "AND source_table = 'xbot_lingxing_upload' "
                    "AND COALESCE(status, 'success') = 'success' "
                    "AND image_url IS NOT NULL AND CHAR_LENGTH(TRIM(image_url)) > 0 "
                    "ORDER BY is_primary DESC, uploaded_at DESC, id DESC LIMIT 1"
                ),
                {"sku": s},
            ).mappings().first()
        return (row.get("image_url") or "").strip() if row else None
    except Exception as exc:  # noqa: BLE001  取不到不该让详情 500
        print(f"[detail] fetch_xbot_upload_main_image failed: {exc}")
        return None


def fetch_supply_status_for_skus(engine, skus: List[str]) -> Dict[str, Dict[str, Any]]:
    """为当页 SKU 批量聚合库存、有效采购单及采购计划，计划量不能当已采购量。

    产品列表用:每个 SKU 一眼看到——已到 FBA 仓 / 已到本地仓 / 在途 / 采购单状态。
    按当页 SKU 有界查询；采购单排除作废、删除、未下单和旧商品身份。
    purchaseStatus / purchasePlanQty / purchaseEta 保留为旧采购计划字段；
    新页面只用 purchaseOrder* 展示实际采购，查询失败不能视为没有采购。
    """
    clean = list(dict.fromkeys(str(s).strip() for s in (skus or []) if str(s or "").strip()))
    if not clean:
        return {}
    out: Dict[str, Dict[str, Any]] = {
        s: {
            "fbaSellable": 0, "fbaInbound": 0, "localValid": 0, "localReceiving": 0,
            "purchaseStatus": None, "purchasePlanQty": None, "purchaseEta": None, "arrived": False,
            "purchasePlanStatus": None, "purchasePlanSn": None,
            "purchaseOrderReadStatus": "unavailable", "purchaseOrderStatus": None,
            "purchaseOrderQty": None, "purchaseOrderCount": None,
            "purchaseOrderSn": None, "purchaseOrderEta": None,
        }
        for s in clean
    }
    try:
        with engine.connect() as conn:
            
            fba_sql = text(
                "SELECT sku, "
                "CAST(COALESCE(SUM(afn_fulfillable_quantity),0) AS SIGNED) fba_sellable, "
                "CAST(COALESCE(SUM(COALESCE(afn_inbound_shipped_quantity,0)"
                "+COALESCE(afn_inbound_receiving_quantity,0)),0) AS SIGNED) fba_inbound "
                "FROM fba_v2 WHERE sku IN :skus GROUP BY sku"
            ).bindparams(bindparam("skus", expanding=True))
            for r in conn.execute(fba_sql, {"skus": clean}).mappings():
                s = str(r["sku"]).strip()
                if s in out:
                    out[s]["fbaSellable"] = int(r["fba_sellable"] or 0)
                    out[s]["fbaInbound"] = int(r["fba_inbound"] or 0)

            
            ck_sql = text(
                "SELECT sku, "
                "CAST(COALESCE(SUM(CAST(NULLIF(TRIM(product_valid_num),'') AS DECIMAL(18,0))),0) AS SIGNED) local_valid, "
                "CAST(COALESCE(SUM(CAST(NULLIF(TRIM(quantity_receive),'') AS DECIMAL(18,0))),0) AS SIGNED) local_receiving "
                "FROM cangku WHERE sku IN :skus GROUP BY sku"
            ).bindparams(bindparam("skus", expanding=True))
            for r in conn.execute(ck_sql, {"skus": clean}).mappings():
                s = str(r["sku"]).strip()
                if s in out:
                    out[s]["localValid"] = int(r["local_valid"] or 0)
                    out[s]["localReceiving"] = int(r["local_receiving"] or 0)

            
            from listing.services.product_identity import picked_id_sql
            product_id = picked_id_sql("i.sku", "(SELECT MAX(current_product.id) FROM productList current_product WHERE current_product.sku = i.sku)")
            order_sql = text(f"""
                WITH valid_orders AS (
                    SELECT i.sku, i.quantity_real, o.status, o.order_sn, i.expect_arrive_time,
                           ROW_NUMBER() OVER (PARTITION BY i.sku
                               ORDER BY o.order_time DESC, o.order_sn DESC, i.item_id DESC) AS position
                    FROM erp_purchase_order_items i
                    JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
                    WHERE i.sku IN :skus
                      AND i.is_deleted = 0 AND COALESCE(i.source_is_delete, 0) = 0
                      AND o.status IN (2, 9) AND COALESCE(o.sub_status, 0) <> 7
                      AND i.quantity_real > 0 AND o.order_time IS NOT NULL
                      AND o.order_time > '1970-01-01' AND o.order_time <= CURRENT_TIMESTAMP
                      AND i.product_id = {product_id}
                )
                SELECT sku, SUM(quantity_real) AS order_qty, COUNT(DISTINCT order_sn) AS order_count,
                       CASE WHEN MAX(CASE WHEN status = 2 THEN 1 ELSE 0 END) = 1
                            THEN '已下单' ELSE '已完成' END AS order_status,
                       MAX(CASE WHEN position = 1 THEN order_sn END) AS order_sn,
                       MAX(CASE WHEN position = 1 THEN expect_arrive_time END) AS order_eta
                FROM valid_orders GROUP BY sku
            """).bindparams(bindparam("skus", expanding=True))
            for r in conn.execute(order_sql, {"skus": clean}).mappings():
                s = str(r["sku"]).strip()
                if s in out:
                    eta = r["order_eta"]
                    out[s].update(
                        purchaseOrderStatus=r["order_status"], purchaseOrderQty=int(r["order_qty"]),
                        purchaseOrderCount=int(r["order_count"]), purchaseOrderSn=r["order_sn"],
                        purchaseOrderEta=(str(eta)[:10] if eta else None),
                    )
            for s in out:
                out[s]["purchaseOrderReadStatus"] = "ok"
                if out[s]["purchaseOrderCount"] is None:
                    out[s]["purchaseOrderCount"], out[s]["purchaseOrderQty"] = 0, 0

            
            pur_sql = text(
                "SELECT p.sku, p.plan_sn, p.status_text, p.quantity_plan, p.expect_arrive_time "
                "FROM erp_purchase_plans p "
                "JOIN (SELECT sku, MAX(id) mid FROM erp_purchase_plans "
                "      WHERE sku IN :skus AND COALESCE(status,0) NOT IN (-3,124) GROUP BY sku) pick "
                "  ON pick.mid = p.id"
            ).bindparams(bindparam("skus", expanding=True))
            for r in conn.execute(pur_sql, {"skus": clean}).mappings():
                s = str(r["sku"]).strip()
                if s in out:
                    out[s]["purchaseStatus"] = (r["status_text"] or None)
                    out[s]["purchasePlanStatus"] = (r["status_text"] or None)
                    out[s]["purchasePlanSn"] = r["plan_sn"]
                    out[s]["purchasePlanQty"] = (
                        int(r["quantity_plan"]) if r["quantity_plan"] is not None else None
                    )
                    eta = r["expect_arrive_time"]
                    out[s]["purchaseEta"] = str(eta)[:10] if eta else None

    except Exception as exc:  # noqa: BLE001  供应链只是附加信息,取不到不该让列表 500
        print(f"[products] fetch_supply_status_for_skus failed: {exc}")
    for s in out:
        out[s]["arrived"] = out[s]["fbaSellable"] > 0 or out[s]["localValid"] > 0
    return out


def _fill_artwork_images_for_rows(
    conn,
    rows: List[Dict[str, Any]],
    *,
    sku_key: str = "sku",
    target_keys: tuple = ("fs_content_images", "fs_content_images_bed"),
) -> None:
    """See the collaboration README for environment and data scope."""
    skus = [str(r.get(sku_key) or "") for r in rows]
    skus = [s for s in skus if s]
    if not skus:
        return
    roots: Dict[str, str] = {}
    for s in skus:
        root = _VARIANT_SUFFIX_RE.sub("", s)
        if root and root != s:
            roots[s] = root
    parent_ok: set = set()
    if roots:
        root_list = sorted(set(roots.values()))
        parent_sql = text(
            f"SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} WHERE sku IN :sk "
            f"UNION SELECT sku FROM {LISTING_ARTWORK_TASKS_TABLE} WHERE sku IN :sk"
        ).bindparams(bindparam("sk", expanding=True))
        parent_ok = {row[0] for row in conn.execute(parent_sql, {"sk": root_list})}
    candidates = sorted(set(skus) | parent_ok)
    img_sql = text(
        f"SELECT sku, image_url FROM {LISTING_PRODUCT_IMAGES_TABLE} "
        "WHERE sku IN :sk AND image_type = 'artwork' "
        "AND COALESCE(status, 'success') = 'success' "
        "AND image_url IS NOT NULL AND CHAR_LENGTH(TRIM(image_url)) > 0 "
        f"AND {_image_bed_url_sql('image_url')} "
        "ORDER BY CASE WHEN file_name REGEXP '^[0-9]+[.][^.]+$' THEN 0 ELSE 1 END, "
        "CASE WHEN file_name REGEXP '^[0-9]+[.][^.]+$' "
        "THEN CAST(SUBSTRING_INDEX(file_name, '.', 1) AS UNSIGNED) ELSE 0 END, "
        "sort_order, file_name, id"
    ).bindparams(bindparam("sk", expanding=True))
    by_sku: Dict[str, List[str]] = {}
    for img_row in conn.execute(img_sql, {"sk": candidates}):
        by_sku.setdefault(str(img_row[0]), []).append(str(img_row[1]))

    
    
    
    group_imgs: Dict[str, List[str]] = {}
    grp_sql = text(
        f"SELECT gm.sku, g.image_json FROM {LISTING_ARTWORK_GROUP_MEMBERS_TABLE} gm "
        f"JOIN {LISTING_ARTWORK_GROUPS_TABLE} g ON g.id = gm.group_id "
        "WHERE gm.sku IN :sk AND g.status = 'active' AND g.task_status = 'done' "
        "AND g.image_json IS NOT NULL"
    ).bindparams(bindparam("sk", expanding=True))
    for grow in conn.execute(grp_sql, {"sk": sorted(set(skus))}):
        try:
            arr = json.loads(grow[1]) if isinstance(grow[1], str) else list(grow[1] or [])
        except Exception:
            arr = []
        urls = [str(u).strip() for u in arr if str(u).strip() and _looks_image_bed(str(u))]
        if urls:
            
            if len(urls) > len(group_imgs.get(str(grow[0]), [])):
                group_imgs[str(grow[0])] = urls

    for r in rows:
        s = str(r.get(sku_key) or "")
        urls = list(by_sku.get(s) or [])
        root = roots.get(s)
        if root and root in parent_ok:
            for u in by_sku.get(root) or []:
                if u not in urls:
                    urls.append(u)
        if not urls:                      
            urls = list(group_imgs.get(s) or [])
        payload = json.dumps(urls, ensure_ascii=False) if urls else None
        for key in target_keys:
            r[key] = payload


def _artwork_images_exists_expr(sku_expr: str = "m.sku") -> str:
    root_expr = _root_sku_expr(sku_expr)
    parent_exists = _parent_sku_exists_sql(sku_expr)
    direct_match = _image_sku_match("pi_art_exists", sku_expr)
    parent_match = _image_sku_match("pi_art_parent_exists", root_expr)
    return (
        "("
        f"EXISTS (SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_art_exists "
        f"WHERE {direct_match} "
        "AND pi_art_exists.image_type = 'artwork' "
        "AND COALESCE(pi_art_exists.status, 'success') = 'success' "
        "AND pi_art_exists.image_url IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(pi_art_exists.image_url)) > 0 "
        f"AND {_image_bed_url_sql('pi_art_exists.image_url')} "
        "LIMIT 1) "
        f"OR ({parent_exists} "
        f"AND EXISTS (SELECT 1 FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_art_parent_exists "
        f"WHERE {parent_match} "
        "AND pi_art_parent_exists.image_type = 'artwork' "
        "AND COALESCE(pi_art_parent_exists.status, 'success') = 'success' "
        "AND pi_art_parent_exists.image_url IS NOT NULL "
        "AND CHAR_LENGTH(TRIM(pi_art_parent_exists.image_url)) > 0 "
        f"AND {_image_bed_url_sql('pi_art_parent_exists.image_url')} "
        "LIMIT 1))"
        ")"
    )


def _artwork_done_full_expr(
    sku_expr: str = "m.sku",
    *,
    task_alias: str = "t",
    master_alias: str = "m",
) -> str:
    """See the collaboration README for environment and data scope."""
    return (
        f"(NOT {_artwork_revision_pending_expr(task_alias, master_alias)} AND ("
        f"{_artwork_done_state_expr(sku_expr, task_alias=task_alias, master_alias=master_alias)}"
        f" OR {_artwork_images_exists_expr(sku_expr)}"
        f" OR {_group_already_done_expr(sku_expr)}"
        "))"
    )


def _main_image_url_expr(
    sku_expr: str = "m.sku",
    *,
    master_alias: str = "m",
    product_alias: str = "p",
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
        
        
        
        f"(SELECT up.imgbed_url FROM {FS_IMAGE_TABLE} up "
        f"WHERE up.sku = (CAST({sku_expr} AS CHAR CHARACTER SET utf8mb4) COLLATE utf8mb4_0900_ai_ci) "
        "AND up.status = 'success' "
        "AND up.imgbed_url IS NOT NULL AND CHAR_LENGTH(TRIM(up.imgbed_url)) > 0 "
        f"AND {_image_bed_url_sql('up.imgbed_url')} "
        f"AND ({_url_eq_sql('up.source_url', f'{master_alias}.main_image_url')} "
        f"OR {_url_eq_sql('up.source_url', f'{product_alias}.pic_url')}) "
        "ORDER BY up.updated_at DESC, up.id DESC "
        "LIMIT 1), "
        f"CASE WHEN {_image_bed_url_sql(f'{master_alias}.main_image_url')} "
        f"THEN {master_alias}.main_image_url ELSE NULL END, "
        f"CASE WHEN {_image_bed_url_sql(f'{product_alias}.pic_url')} "
        f"THEN {product_alias}.pic_url ELSE NULL END, "
        f"CASE WHEN {_display_http_url_sql(f'{master_alias}.main_image_url')} "
        f"THEN {master_alias}.main_image_url ELSE NULL END, "
        f"CASE WHEN {_display_http_url_sql(f'{product_alias}.pic_url')} "
        f"THEN {product_alias}.pic_url ELSE NULL END, "
        f"{_root_main_image_fallback_sql(sku_expr)})"
    )


def _main_image_url_fast_expr(
    sku_expr: str = "m.sku",
    *,
    master_alias: str = "m",
    product_alias: str = "p",
) -> str:
    return (
        "COALESCE("
        f"CASE WHEN {_image_bed_url_sql(f'{master_alias}.main_image_url')} "
        f"THEN {master_alias}.main_image_url ELSE NULL END, "
        f"CASE WHEN {_image_bed_url_sql(f'{product_alias}.pic_url')} "
        f"THEN {product_alias}.pic_url ELSE NULL END, "
        f"CASE WHEN {_display_http_url_sql(f'{master_alias}.main_image_url')} "
        f"THEN {master_alias}.main_image_url ELSE NULL END, "
        f"CASE WHEN {_display_http_url_sql(f'{product_alias}.pic_url')} "
        f"THEN {product_alias}.pic_url ELSE NULL END, "
        f"{_root_main_image_fallback_sql(sku_expr)})"
    )


def _main_images_json_expr(
    sku_expr: str = "m.sku",
    *,
    master_alias: str = "m",
    product_alias: str = "p",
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


def _shop_filter_clause(store_names: Optional[List[str]], alias: str = "s") -> tuple[str, Dict[str, Any]]:
    """返回 (WHERE 片段, params dict)。alias 是 amz_shop_list 的表别名。

    None  → admin → ('', {})
    []    → 空范围 → (' AND 1=0', {})
    list  → (' AND s.Shop_Name IN (:n0, :n1, ...)', {'n0': ..., 'n1': ...})
    """
    if store_names is None:
        return ("", {})
    if not store_names:
        return (" AND 1=0", {})
    placeholders = ",".join([f":n{i}" for i in range(len(store_names))])
    params = {f"n{i}": v for i, v in enumerate(store_names)}
    return (f" AND {alias}.Shop_Name IN ({placeholders})", params)




def fetch_shop_by_id(engine: Engine, shop_id: int, store_names: Optional[List[str]]) -> Optional[Dict[str, Any]]:
    """按 amz_shop_list.id 拿单个店铺(带 sp_shop_auth join),应用 user store scope。

    返回 None 表示:店铺不存在,或用户没权限看到。
    """
    where_extra, params = _shop_filter_clause(store_names, alias="s")
    sql = f"""
        SELECT s.id, s.sid, s.Merchandising, s.person_in_charge, s.Marketing_Team, s.Shop_Name,
               s.Store_status, s.Site_id, s.Amazon_Store_id, s.Store_account_name,
               s.Site_abbreviation, s.Country_name_where_the_mall_is_located AS country,
               s.Authorized_advertising, s.Currency, s.marketplace_id, s.wid,
               a.seller_id AS sp_seller_id,
               a.id AS sp_auth_id,
               a.region AS sp_region,
               (a.id IS NOT NULL AND a.is_active = 1) AS sp_has_auth
        FROM {SHOPS_TABLE} s
        LEFT JOIN {SP_AUTH_TABLE} a
          ON a.name = s.Shop_Name AND a.marketplace_id = s.marketplace_id AND a.is_active = 1
        WHERE s.Store_status = :status AND s.id = :shop_id
        {where_extra}
        LIMIT 1
    """
    with engine.connect() as conn:
        row = conn.execute(text(sql), {"status": STORE_STATUS_ACTIVE, "shop_id": shop_id, **params}).mappings().first()
    return dict(row) if row else None


def fetch_shops(engine: Engine, store_names: Optional[List[str]]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    where_extra, params = _shop_filter_clause(store_names, alias="s")
    sql = f"""
        SELECT s.id, s.sid, s.Merchandising, s.person_in_charge, s.Marketing_Team, s.Shop_Name,
               s.Store_status, s.Site_id, s.Amazon_Store_id, s.Store_account_name,
               s.Site_abbreviation, s.Country_name_where_the_mall_is_located AS country,
               s.Authorized_advertising, s.Currency, s.marketplace_id, s.wid,
               a.seller_id AS sp_seller_id,
               a.id AS sp_auth_id,
               a.region AS sp_region,
               (a.id IS NOT NULL AND a.is_active = 1) AS sp_has_auth
        FROM {SHOPS_TABLE} s
        LEFT JOIN {SP_AUTH_TABLE} a
          ON a.name = s.Shop_Name AND a.marketplace_id = s.marketplace_id AND a.is_active = 1
        WHERE s.Store_status = :status
        {where_extra}
        ORDER BY s.Shop_Name, s.id
    """
    with engine.connect() as conn:
        rows = conn.execute(text(sql), {"status": STORE_STATUS_ACTIVE, **params}).mappings().all()
    return [dict(r) for r in rows]




def _product_grant_placeholders(skus, params):
    values = sorted({str(sku).strip().upper() for sku in (skus or []) if str(sku).strip()})
    params.update({f"granted_sku_{i}": sku for i, sku in enumerate(values)})
    return ", ".join(f":granted_sku_{i}" for i in range(len(values)))


def search_products(
    engine: Engine,
    *,
    developer_scope: Optional[Union[str, List[str]]],
    legacy_sku_prefixes: Optional[List[str]] = None,
    granted_skus: Optional[List[str]] = None,
    sku_prefix: str = "",
    search: str = "",
    developer: str = "",
    image_ready: Optional[bool] = None,
    artwork_state: Optional[str] = None,
    new_today: bool = False,
    sku_list: Optional[List[str]] = None,
    created_from: str = "",
    created_to: str = "",
    page: int = 1,
    page_size: int = 30,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    offset = max(0, (page - 1) * page_size)
    from listing.services.product_identity import visible_sql

    conds: List[str] = [visible_sql()]
    params: Dict[str, Any] = {}
    developer_scope_join = ""
    developer_filter_join = ""
    if sku_prefix:
        conds.append("m.sku LIKE :sku_prefix")
        params["sku_prefix"] = f"{sku_prefix}%"

    
    
    if developer_scope is not None:
        scope_names = (
            [developer_scope] if isinstance(developer_scope, str) and developer_scope
            else [n for n in developer_scope if n]
        )
        scope_selects = []
        grant_ph = _product_grant_placeholders(granted_skus, params)
        if scope_names:
            ph = ", ".join(f":dev_scope_{i}" for i in range(len(scope_names)))
            
            
            scope_selects.append(f"""
            SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} WHERE developer IN ({ph})
            UNION
            SELECT sku FROM {LISTING_ARTWORK_TASKS_TABLE} WHERE developer IN ({ph})
            UNION
            SELECT sku FROM {PRODUCTS_TABLE} WHERE product_developer IN ({ph})
            """)
            params.update({f"dev_scope_{i}": n for i, n in enumerate(scope_names)})
            
            transfer_scope = (f"(JSON_EXTRACT(m.source_json, '$.artwork_deadline_transfer') IS NULL "
                              f"OR m.developer IN ({ph}))")
            conds.append(f"({transfer_scope} OR m.sku IN ({grant_ph}))" if grant_ph else transfer_scope)
        if grant_ph:
            scope_selects.append(f"SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} WHERE sku IN ({grant_ph})")
        for i, prefix in enumerate(legacy_sku_prefixes or []):
            scope_selects.append(
                f"SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} WHERE sku LIKE :legacy_scope_{i}"
            )
            params[f"legacy_scope_{i}"] = f"{prefix}%"
        if scope_selects:
            developer_scope_join = (
                "JOIN (" + " UNION ".join(scope_selects) + ") scope_skus ON scope_skus.sku = m.sku"
            )
        else:
            conds.append("1=0")

    if search and len(search) >= 2:
        conds.append(
            "(m.sku LIKE :search OR m.spu LIKE :search OR m.product_name LIKE :search "
            "OR p.sku LIKE :search OR p.spu LIKE :search OR p.product_name LIKE :search "
            "OR cv.title LIKE :search OR m.final_title LIKE :search)"
        )
        params["search"] = f"%{search}%"
    if developer:
        developer_filter_join = f"""
        JOIN (
            SELECT sku FROM {PRODUCTS_TABLE} WHERE product_developer = :developer
            UNION
            SELECT sku FROM {PRODUCTS_TABLE} WHERE product_developer_uid = :developer
            UNION
            SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} WHERE developer = :developer
            UNION
            SELECT sku FROM {LISTING_PRODUCT_MASTER_TABLE} WHERE developer_uid = :developer
            UNION
            SELECT sku FROM {LISTING_ARTWORK_TASKS_TABLE} WHERE developer = :developer
        ) developer_skus ON developer_skus.sku = m.sku
        """
        params["developer"] = developer
    
    
    create_time_expr = "COALESCE(p.create_time, UNIX_TIMESTAMP(m.created_at), 0)"
    if created_from:
        conds.append(f"{create_time_expr} >= UNIX_TIMESTAMP(:created_from)")
        params["created_from"] = created_from
    if created_to:
        
        conds.append(f"{create_time_expr} < UNIX_TIMESTAMP(DATE_ADD(:created_to, INTERVAL 1 DAY))")
        params["created_to"] = created_to

    
    
    
    artwork_done_expr = _artwork_done_full_expr("m.sku")
    if image_ready is True:
        conds.append(artwork_done_expr)
    elif image_ready is False:
        conds.append(f"NOT {artwork_done_expr}")
    
    
    artwork_state_condition = _product_artwork_state_condition(artwork_state or "", artwork_done_expr)
    if artwork_state_condition:
        conds.append(artwork_state_condition)
    if new_today:
        conds.append(NEW_TODAY_EXPR)
    
    
    if sku_list:
        ph = ", ".join(f":bsku_{i}" for i in range(len(sku_list)))
        conds.append(f"m.sku IN ({ph})")
        params.update({f"bsku_{i}": s for i, s in enumerate(sku_list)})

    where = " AND ".join(conds) if conds else "1=1"
    artwork_images_exists_expr = _artwork_images_exists_expr("m.sku")
    main_image_expr = _main_image_url_fast_expr("m.sku")
    needs_copy_join = bool(search and len(search) >= 2)
    needs_task_join = bool(image_ready is not None or artwork_state)
    
    needs_product_join_for_count = bool(needs_copy_join or needs_task_join or created_from or created_to)
    count_product_join = (
        f"LEFT JOIN {PRODUCTS_TABLE} p ON {MASTER_PRODUCT_SKU_JOIN_EXPR}"
        if needs_product_join_for_count
        else ""
    )
    count_copy_join = (
        f"LEFT JOIN {LISTING_COPY_VERSIONS_TABLE} cv "
        f"ON {COPY_MASTER_SKU_JOIN_EXPR} AND cv.is_current = 1"
        if needs_copy_join
        else ""
    )
    count_task_join = (
        f"LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON {TASK_MASTER_SKU_JOIN_EXPR}"
        if needs_task_join
        else ""
    )
    count_expr = (
        "COUNT(DISTINCT m.sku)"
        if (
            needs_product_join_for_count
            or needs_copy_join
            or needs_task_join
            or developer_scope_join
            or developer_filter_join
        )
        else "COUNT(*)"
    )
    page_copy_join = (
        f"LEFT JOIN {LISTING_COPY_VERSIONS_TABLE} cv "
        f"ON {COPY_MASTER_SKU_JOIN_EXPR} AND cv.is_current = 1"
        if needs_copy_join
        else ""
    )
    page_task_join = (
        f"LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON {TASK_MASTER_SKU_JOIN_EXPR}"
        if needs_task_join
        else ""
    )

    count_sql = f"""
        SELECT {count_expr} AS cnt
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        {developer_scope_join}
        {developer_filter_join}
        {count_product_join}
        {count_copy_join}
        {count_task_join}
        WHERE {where}
    """
    can_use_master_created_page = not needs_copy_join and not created_from and not created_to and not page_task_join
    if can_use_master_created_page:
        page_sql = f"""
        SELECT
            m.sku,
            COALESCE(m.source_product_update_time, UNIX_TIMESTAMP(m.updated_at), 0) AS sort_update_time,
            UNIX_TIMESTAMP(m.created_at) AS sort_create_time
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        {developer_scope_join}
        {developer_filter_join}
        WHERE {where}
        ORDER BY m.created_at DESC, m.sku
        LIMIT :limit OFFSET :offset
    """
    else:
        page_sql = f"""
        SELECT
            m.sku,
            MAX(COALESCE(m.source_product_update_time, p.update_time, UNIX_TIMESTAMP(m.updated_at), 0)) AS sort_update_time,
            MAX({create_time_expr}) AS sort_create_time
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        {developer_scope_join}
        {developer_filter_join}
        LEFT JOIN {PRODUCTS_TABLE} p ON {MASTER_PRODUCT_SKU_JOIN_EXPR}
        {page_copy_join}
        {page_task_join}
        WHERE {where}
        GROUP BY m.sku
        ORDER BY sort_create_time DESC, m.sku
        LIMIT :limit OFFSET :offset
    """
    def build_list_sql(page_skus_sql: str) -> str:
        return f"""
        SELECT
               m.sku,
               COALESCE(m.spu, p.spu) AS spu,
               COALESCE(m.product_name, p.product_name) AS product_name,
               COALESCE(m.brand_name, p.brand_name) AS brand_name,
               {main_image_expr} AS pic_url,
               -- 价格口径 2026-06-11。领星 productList 权威优先;06-08 一次坏回填把
               -- 350 行 master.purchase_cost 统一写成 0.3,故 purchase_cost 沉底兜底
               COALESCE(p.cg_price, m.cg_price, m.purchase_cost) AS cg_price,
               COALESCE(m.is_combo, p.is_combo, 0) AS is_combo,
               COALESCE(p.sku_list, m.sku_list COLLATE utf8mb4_0900_ai_ci) AS sku_list,
               -- 组合父价格兜底(2026-06-12)。领星里组合本身常无采购价(0/空),
               -- 显示用子件(-N)价格之和;仅当页 20 行、按 sku 前缀索引点查。
               -- ★SQL 注释严禁出现半角冒号(会被 SQLAlchemy text() 当绑定参数)
               CASE WHEN COALESCE(m.is_combo, p.is_combo, 0) = 1 THEN (
                 SELECT SUM(COALESCE(p2.cg_price, m2.cg_price, m2.purchase_cost))
                 FROM {LISTING_PRODUCT_MASTER_TABLE} m2
                 LEFT JOIN {PRODUCTS_TABLE} p2
                   ON {_product_sku_join('p2.sku', 'm2.sku', 'm2.lingxing_product_id')}
                 WHERE m2.sku LIKE CONCAT(m.sku, '-%') AND m2.sku REGEXP '-[0-9]+$'
               ) ELSE NULL END AS combo_children_price,
               COALESCE(m.gross_weight, p.cg_product_gross_weight) AS cg_product_gross_weight,
               COALESCE(m.package_length, p.cg_package_length) AS cg_package_length,
               COALESCE(m.package_width, p.cg_package_width) AS cg_package_width,
               COALESCE(m.package_height, p.cg_package_height) AS cg_package_height,
               page_skus.sort_update_time AS update_time,
               COALESCE(m.developer, p.product_developer) AS product_developer,
               COALESCE(NULLIF(CAST(m.supplier_quote_json AS CHAR), ''), NULLIF(CAST(p.supplier_quote AS CHAR), '')) AS supplier_quote,
               COALESCE(NULLIF(m.supplier_name, ''), NULLIF(p.supplier_name, '')) AS supplier_name,
               COALESCE(m.final_title, cv.title) AS fs_title,
               m.sku AS fs_sku,
               COALESCE(t.source_record_id, m.fs_record_id, CONCAT('db:', m.sku)) AS fs_record_id,
               COALESCE(m.final_bullets, cv.bullets) AS fs_bullets_raw,
               COALESCE(m.final_description, cv.description) AS fs_description,
               COALESCE(m.search_terms, cv.keywords) AS fs_search_terms,
               CASE
                 WHEN {_artwork_revision_pending_expr()} THEN '待出图'
                 WHEN {artwork_done_expr} THEN '已完成'
                 WHEN COALESCE(t.task_status, m.artwork_status) IN ('returned', '已打回') THEN '已打回'
                 WHEN COALESCE(t.designer, m.designer) IS NOT NULL
                   AND TRIM(COALESCE(t.designer, m.designer)) <> ''
                   AND COALESCE(t.designer, m.designer) NOT IN ('未分配','待分配')
                 THEN '待出图'
                 ELSE CASE
                  WHEN COALESCE(m.artwork_status, t.task_status) IN ('done', 'completed', '已完成', '已发送', 'assigned', 'pending', 'unconfirmed')
                  THEN '待出图'
                  ELSE COALESCE(m.artwork_status, t.task_status)
                 END
               END AS fs_image_status,
               CASE WHEN {artwork_images_exists_expr} THEN 1 ELSE 0 END AS fs_has_artwork_images,
               NULL AS fs_content_images,
               NULL AS fs_content_images_bed,
               COALESCE(t.developer, m.developer, p.product_developer) AS fs_developer,
               COALESCE(t.designer, m.designer) AS fs_artwork,
               COALESCE(t.artwork_required, m.artwork_required) AS fs_artwork_required,
               COALESCE(t.completed_sets, m.image_completed_sets, 0) AS fs_image_completed_sets,
               {_artwork_required_sets_sql()} AS fs_artwork_required_sets,
               t.source_json AS artwork_source_json,
               COALESCE(t.task_status, m.artwork_status) AS task_status,
               {_artwork_outstanding_sets_sql()} AS artwork_remaining_sets,
               COALESCE(t.confirmed_at, t.assigned_at, m.updated_at) AS fs_artwork_required_updated_at,
               -- 运营要看的两个时间(2026-08-12)—— 派给美工是什么时候、图什么时候出的。
               -- ★ 分配时间只认 t.assigned_at,不回落 confirmed_at ——
               --   confirmed_at 是「运营确认要作图」,和「派给了谁」不是一回事;
               --   混着回落会让没派人的品也显示出一个分配时间,虚报提前量。
               -- ★★ 注意 SQL 注释里**别写 `:` 后面直接跟字**(中英文都算)——
               --   text() 的占位符正则是「半角冒号 + 词字符」,而 Python 的词字符含中文,
               --   注释里的「时间:派给…」会被当成绑定参数名,整条查询报
               --   「A value is required for bind parameter」。这次就是这么炸的。
               t.assigned_at AS fs_artwork_assigned_at,
               {_artwork_done_at_display_expr()} AS fs_artwork_done_at,
               CASE WHEN COALESCE(t.task_status, m.artwork_status, '') IN ('returned', '已打回')
                    THEN 1 ELSE 0 END AS fs_artwork_returned,
               rev.occurred_at AS fs_artwork_returned_at,
               rev.actor AS fs_artwork_returned_by,
               CAST(rev.event_detail AS CHAR) AS fs_artwork_return_detail,
               -- 作图语言 + 作图备注(2026-09-01)。★ 这两列**以前根本没查**,
               --   而运营卡片模板一直在读 p.artworkNote / p.imageLanguage ——
               --   于是「有备注」的橙色高亮从上线起就没亮过,不报错、没人发现。
               --   现在语言要在「是否要作图」这一步就选,不查出来的话卡片上
               --   永远显示「未指定」,运营会以为没设过、重设一遍覆盖掉美工正在用的值。
               t.image_language AS fs_image_language,
               t.artwork_note   AS fs_artwork_note,
               -- 排期(2026-09-02)。同上一条的教训 —— 列建好了、端点写好了、
               --   前端徽标也在消费,唯独**查询没查**,于是运营卡片恒为 undefined,
               --   设置入口自然也就没人做,生产填充 0/12705。
               t.due_at   AS fs_due_at,
               t.priority AS fs_priority,
               CASE WHEN {NEW_TODAY_EXPR} THEN 1 ELSE 0 END AS is_new_today
        FROM ({page_skus_sql}) page_skus
        JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = page_skus.sku
        LEFT JOIN {PRODUCTS_TABLE} p ON {MASTER_PRODUCT_SKU_JOIN_EXPR}
        LEFT JOIN {LISTING_COPY_VERSIONS_TABLE} cv
          ON {COPY_MASTER_SKU_JOIN_EXPR} AND cv.is_current = 1 AND cv.source_type <> 'manual'
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON {TASK_MASTER_SKU_JOIN_EXPR}
        LEFT JOIN (
          SELECT sku, MAX(id) AS last_return_event_id
          FROM {LISTING_PRODUCT_EVENTS_TABLE}
          WHERE event_type = 'ARTWORK_RETURNED'
          GROUP BY sku
        ) revs ON revs.sku = m.sku
        LEFT JOIN {LISTING_PRODUCT_EVENTS_TABLE} rev ON rev.id = revs.last_return_event_id
        GROUP BY page_skus.sku, page_skus.sort_update_time, page_skus.pos
        ORDER BY page_skus.pos ASC
    """
    params_page = {**params, "limit": page_size, "offset": offset}

    
    
    
    page_cache_key = json.dumps(
        [where, params, page, page_size], sort_keys=True, ensure_ascii=False, default=str
    )
    now = _time.monotonic()
    cached_page = None
    with _products_page_cache_lock:
        hit = _products_page_cache.get(page_cache_key)
        if hit and hit[0] > now:
            cached_page = hit

    with engine.connect() as conn:
        if cached_page is not None:
            total = cached_page[1]
            page_rows = cached_page[2]
        else:
            total = conn.execute(text(count_sql), params).scalar() or 0
            page_rows = [dict(r) for r in conn.execute(text(page_sql), params_page).mappings().all()]
            with _products_page_cache_lock:
                if len(_products_page_cache) > 300:
                    _products_page_cache.clear()
                _products_page_cache[page_cache_key] = (
                    now + _PRODUCTS_PAGE_CACHE_TTL_S, total, page_rows,
                )
        if page_rows:
            page_selects: List[str] = []
            page_params: Dict[str, Any] = {}
            for idx, row in enumerate(page_rows):
                page_selects.append(
                    f"SELECT :sku_{idx} AS sku, :sort_{idx} AS sort_update_time, :pos_{idx} AS pos"
                )
                page_params[f"sku_{idx}"] = row["sku"]
                page_params[f"sort_{idx}"] = row["sort_update_time"]
                page_params[f"pos_{idx}"] = idx
            rows = conn.execute(
                text(build_list_sql(" UNION ALL ".join(page_selects))),
                page_params,
            ).mappings().all()
        else:
            rows = []
        items = [dict(r) for r in rows]
        if items:
            _fill_lingxing_listings(conn, items)
            _attach_combo_parent(conn, items)

    return {
        "items": items,
        "total": int(total),
        "page": page,
        "pageSize": page_size,
    }


def _fill_lingxing_listings(conn, items: List[Dict[str, Any]]) -> None:
    """给产品列表行补「已上架店铺」信息(领星 listing 同步表,local_sku=本地 SKU)。

    一条 IN 批量查询整页 SKU(listing 表无 local_sku 索引,2.6 万行全表扫一次
    毫秒级;严禁改写成每行相关子查询 — 见 292s 事故教训)。
    每行写入 items[i]['listed_shops'] = [{shopName, marketplace, asin, status}],
    按 (店铺, ASIN) 去重(同店多个 seller_sku 变体算一条)。
    """
    skus = [str(r.get("sku") or "") for r in items if r.get("sku")]
    if not skus:
        return
    sql = text(f"""
        SELECT l.local_sku AS sku,
               TRIM(COALESCE(NULLIF(s.Shop_Name, ''), l.sid)) AS shop_name,
               l.marketplace, l.asin, l.status
        FROM {LINGXING_LISTING_TABLE} l
        LEFT JOIN {SHOPS_TABLE} s ON s.sid = l.sid
        WHERE l.local_sku IN :skus
          AND (l.is_delete IS NULL OR l.is_delete IN ('0', ''))
    """).bindparams(bindparam("skus", expanding=True))
    by_sku: Dict[str, List[Dict[str, Any]]] = {}
    seen: set = set()
    for r in conn.execute(sql, {"skus": skus}).mappings():
        key = (str(r["sku"]), str(r["shop_name"] or ""), str(r["asin"] or ""))
        if key in seen:
            continue
        seen.add(key)
        by_sku.setdefault(str(r["sku"]), []).append({
            "shopName": r["shop_name"],
            "marketplace": r["marketplace"],
            "asin": r["asin"],
            "status": r["status"],
        })
    for it in items:
        it["listed_shops"] = by_sku.get(str(it.get("sku") or ""), [])


def _blank_to_none(value: Any) -> Optional[str]:
    text_value = str(value).strip() if value is not None else ""
    return text_value or None


def upsert_artwork_materials(engine: Engine, *, sku: str, record_id: Any = None,
                             fields: Dict[str, Any]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    sku_n = str(sku or "").strip()
    if not sku_n:
        raise ValueError("sku required")
    allow = ["product_name", "purchase_notes", "purchase_url", "supplier_url1",
             "amazon_ref1", "amazon_ref2", "amazon_ref3", "competitor_asin", "supplier_name"]
    setcols = {}
    for c in allow:
        v = fields.get(c)
        if v is not None and str(v).strip() != "":
            setcols[c] = str(v).strip()
    if not setcols:
        return {"ok": True, "sku": sku_n, "updated": []}
    with engine.begin() as conn:
        set_sql = ", ".join(f"{c} = :{c}" for c in setcols)
        r = conn.execute(
            text(f"UPDATE {FS_DATA_TABLE} SET {set_sql}, synced_at = NOW() WHERE sku = :sku"),
            {**setcols, "sku": sku_n},
        )
        if r.rowcount == 0:
            rid = str(record_id or f"db:{sku_n}")
            incols = ["record_id", "sku"] + list(setcols.keys())
            ph = ", ".join(":" + c for c in incols)
            conn.execute(
                text(f"INSERT INTO {FS_DATA_TABLE} ({', '.join(incols)}, synced_at) "
                     f"VALUES ({ph}, NOW())"),
                {"record_id": rid, "sku": sku_n, **setcols},
            )
    return {"ok": True, "sku": sku_n, "updated": list(setcols.keys())}


def update_artwork_completed_sets(engine: Engine, *, sku: str, sets: float,
                                  operator: Optional[str] = None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    sku_n = str(sku or "").strip()
    if not sku_n:
        raise ValueError("sku required")
    sets_v = float(sets)
    with engine.begin() as conn:
        row = conn.execute(text(
            f"SELECT completed_sets, source_json FROM {LISTING_ARTWORK_TASKS_TABLE} "
            "WHERE sku = :s FOR UPDATE"
        ), {"s": sku_n}).mappings().first()
        old = row.get("completed_sets") if row else None
        if old is None:
            return {"ok": False, "error": f"SKU {sku_n} 没有作图任务"}
        old_v = float(old or 0)
        if abs(old_v - sets_v) < 0.001:
            return {"ok": True, "sku": sku_n, "old": old_v, "new": sets_v, "changed": False}
        source = row.get("source_json")
        if isinstance(source, str):
            try:
                source = json.loads(source)
            except ValueError:
                source = None
        if isinstance(source, dict) and "revision_base_sets" in source:
            return {
                "ok": False,
                "error": "已有独立改图流水，不能修改累计套数，请由负责人按本次流水核对调整",
                "code": "revision_ledger_conflict",
            }
        conn.execute(text(
            f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET completed_sets = :v, updated_at = NOW() WHERE sku = :s"
        ), {"v": sets_v, "s": sku_n})
        conn.execute(text(
            f"UPDATE {LISTING_PRODUCT_MASTER_TABLE} SET image_completed_sets = :v, updated_at = NOW() WHERE sku = :s"
        ), {"v": sets_v, "s": sku_n})
        conn.execute(text(
            f"INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} "
            "(sku, event_type, source_key, actor, event_title, event_detail, occurred_at) "
            "VALUES (:sku, 'ARTWORK_SETS_EDIT', CONCAT('sets_edit:', :sku, ':', UUID()), "
            ":actor, '修正完成套数', "
            "JSON_OBJECT('prevSets', :old, 'newSets', :new), NOW())"
        ), {"sku": sku_n, "actor": (operator or "unknown"), "old": old_v, "new": sets_v})
    try:
        from listing.services.artwork_dashboard import clear_artwork_caches, clear_artwork_quota_cache
        clear_artwork_caches()
        clear_artwork_quota_cache()
    except Exception:
        pass
    return {"ok": True, "sku": sku_n, "old": old_v, "new": sets_v, "changed": True}


def restore_artwork_completed_sets(
    engine: Engine, *, sku: str, expected_sets: float, restore_sets: float,
    operator: Optional[str] = None,
) -> bool:
    """Compensate a failed review commit without overwriting newer count changes.

    This internal rollback bypasses the normal revision-ledger edit guard.
    Both task and master must still match the value written by that correction.
    """
    sku_n = str(sku or "").strip()
    if not sku_n:
        raise ValueError("sku required")
    expected_v, restore_v = float(expected_sets), float(restore_sets)
    with engine.begin() as conn:
        row = conn.execute(text(
            f"SELECT t.completed_sets, m.image_completed_sets "
            f"FROM {LISTING_PRODUCT_MASTER_TABLE} m "
            f"JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON t.sku = m.sku "
            "WHERE m.sku = :s FOR UPDATE"
        ), {"s": sku_n}).mappings().first()
        if (not row or row["completed_sets"] is None or row["image_completed_sets"] is None
                or float(row["completed_sets"]) != expected_v
                or float(row["image_completed_sets"]) != expected_v):
            return False
        if restore_v == expected_v:
            return True
        params = {"s": sku_n, "expected": expected_v, "restore": restore_v}
        conn.execute(text(
            f"UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET completed_sets = :restore, updated_at = NOW() "
            "WHERE sku = :s AND completed_sets = :expected"
        ), params)
        conn.execute(text(
            f"UPDATE {LISTING_PRODUCT_MASTER_TABLE} SET image_completed_sets = :restore, updated_at = NOW() "
            "WHERE sku = :s AND image_completed_sets = :expected"
        ), params)
        conn.execute(text(
            f"INSERT INTO {LISTING_PRODUCT_EVENTS_TABLE} "
            "(sku, event_type, source_key, actor, event_title, event_detail, occurred_at) "
            "VALUES (:sku, 'ARTWORK_SETS_RESTORE', CONCAT('sets_restore:', :sku, ':', UUID()), "
            ":actor, '回滚完成套数修正', JSON_OBJECT('prevSets', :old, 'newSets', :new), NOW())"
        ), {"sku": sku_n, "actor": operator or "unknown", "old": expected_v, "new": restore_v})
    try:
        from listing.services.artwork_dashboard import clear_artwork_caches, clear_artwork_quota_cache
        clear_artwork_caches()
        clear_artwork_quota_cache()
    except Exception:
        pass
    return True


def fetch_artwork_task_designer(engine: Engine, sku: str) -> Optional[str]:
    """该 SKU 当前分配到的美工(tasks.designer 优先,master.designer 兜底)。
    打回 ACL 用:允许该 SKU 的美工本人打回(不止负责人)。"""
    sku_n = str(sku or "").strip()
    if not sku_n:
        return None
    with engine.connect() as conn:
        row = conn.execute(
            text(f"""
                SELECT COALESCE(NULLIF(TRIM(t.designer), ''), NULLIF(TRIM(m.designer), '')) AS designer
                FROM {LISTING_ARTWORK_TASKS_TABLE} t
                LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = t.sku
                WHERE t.sku = :sku LIMIT 1
            """),
            {"sku": sku_n},
        ).mappings().first()
    d = ((row or {}).get("designer") or "").strip() if row else ""
    return d or None


def fetch_artwork_return_prev_designer(engine: Engine, sku: str) -> Optional[str]:
    """读该 SKU 最近一次「打回」事件里记录的原美工(用于补充后自动改派回原美工)。"""
    sku_n = str(sku or "").strip()
    if not sku_n:
        return None
    with engine.connect() as conn:
        row = conn.execute(
            text(f"""
                SELECT JSON_UNQUOTE(JSON_EXTRACT(event_detail, '$.previous_designer')) AS prev
                FROM {LISTING_PRODUCT_EVENTS_TABLE}
                WHERE sku = :sku AND event_type = 'ARTWORK_RETURNED'
                ORDER BY id DESC LIMIT 1
            """),
            {"sku": sku_n},
        ).mappings().first()
    prev = (row or {}).get("prev") if row else None
    prev = (str(prev).strip() if prev else "")
    return prev or None


def fetch_store_listings(
    engine: Engine,
    *,
    sid: Any,
    search: str = "",
    status: str = "",
    page: int = 1,
    page_size: int = 50,
) -> Dict[str, Any]:
    """按店铺(领星 sid)分页查询该店铺的在线 listing 目录(领星 listing 表镜像)。

    给「店铺在线 Listing」浏览页用 —— 每个店铺几百上千条,必须分页 + 服务端搜索。

    Args:
        sid:       领星店铺 id(amz_shop_list.sid)
        search:    模糊匹配 seller_sku / asin / item_name / local_sku
        status:    "1"=在售,"0"=停售,其它/空=全部(领星 status 是 0/1 码)
        page:      1-based 页码
        page_size: 每页条数(clamp 1..200)

    Returns:
        {"items": [...], "total": N, "page": p, "pageSize": ps,
         "sourceSummary": {...}}; sourceSummary covers all matching rows, not only this page.
    """
    if isinstance(sid, (list, tuple, set)):
        sid_values = [str(item or "").strip() for item in sid if str(item or "").strip()]
    else:
        sid_values = [str(sid or "").strip()] if str(sid or "").strip() else []
    sid_values = list(dict.fromkeys(sid_values))
    if not sid_values:
        from listing.services.listing_origin import empty_origin_summary

        return {"items": [], "total": 0, "page": 1, "pageSize": page_size,
                "sourceSummary": empty_origin_summary()}
    ps = max(1, min(int(page_size or 50), 200))
    pg = max(1, int(page or 1))
    offset = (pg - 1) * ps

    if len(sid_values) == 1:
        sid_clause = "l.sid = :sid"
        params: Dict[str, Any] = {"sid": sid_values[0]}
        expand_sids = False
    else:
        sid_clause = "l.sid IN :sids"
        params = {"sids": sid_values}
        expand_sids = True
    where = [sid_clause, "(l.is_delete IS NULL OR l.is_delete IN ('0', ''))"]
    st = str(status or "").strip()
    if st in ("0", "1"):
        where.append("l.status = :status")
        params["status"] = st
    kw = str(search or "").strip()
    if kw:
        where.append(
            "(l.seller_sku LIKE :kw OR l.asin LIKE :kw OR l.item_name LIKE :kw "
            "OR l.local_sku LIKE :kw)"
        )
        params["kw"] = f"%{kw}%"
    where_sql = " AND ".join(where)

    count_sql = text(f"SELECT COUNT(*) FROM {LINGXING_LISTING_TABLE} l WHERE {where_sql}")
    list_sql = text(f"""
        SELECT
            l.sid,
            s.id AS shop_id,
            TRIM(COALESCE(NULLIF(s.Shop_Name, ''), NULLIF(l.store_type, ''), l.sid)) AS shop_name,
            s.marketplace_id,
            EXISTS (
              SELECT 1 FROM {SP_AUTH_TABLE} a
              WHERE a.name = s.Shop_Name
                AND a.marketplace_id = s.marketplace_id
                AND a.is_active = 1
            ) AS sp_has_auth,
            l.store_type,
            l.marketplace,
            l.local_sku,
            l.seller_sku,
            l.asin,
            l.fnsku,
            l.parent_asin,
            l.item_name,
            l.status,
            COALESCE(NULLIF(l.price, ''), NULLIF(l.listing_price, ''), NULLIF(l.landed_price, '')) AS display_price,
            l.quantity,
            l.currency_code,
            l.fulfillment_channel_type,
            l.listing_date,
            l.open_date_display,
            l.thirty_volume,
            l.sales_day,
            l.small_image_url
        FROM {LINGXING_LISTING_TABLE} l
        LEFT JOIN {SHOPS_TABLE} s ON s.sid = l.sid
        WHERE {where_sql}
        ORDER BY
            shop_name,
            CASE WHEN l.status = '1' THEN 0 ELSE 1 END,
            l.seller_sku
        LIMIT :limit OFFSET :offset
    """)
    if expand_sids:
        count_sql = count_sql.bindparams(bindparam("sids", expanding=True))
        list_sql = list_sql.bindparams(bindparam("sids", expanding=True))
    items: List[Dict[str, Any]] = []
    with engine.connect() as conn:
        total = int(conn.execute(count_sql, params).scalar() or 0)
        rows = conn.execute(list_sql, {**params, "limit": ps, "offset": offset}).mappings()
        for row in rows:
            listing_date = row.get("listing_date")
            items.append({
                "sid": _blank_to_none(row.get("sid")),
                "shopId": row.get("shop_id"),
                "shopName": _blank_to_none(row.get("shop_name")),
                "marketplaceId": _blank_to_none(row.get("marketplace_id")),
                "hasAuth": bool(row.get("sp_has_auth")),
                "storeType": _blank_to_none(row.get("store_type")),
                "marketplace": _blank_to_none(row.get("marketplace")),
                "localSku": _blank_to_none(row.get("local_sku")),
                "sellerSku": str(row["seller_sku"]) if row.get("seller_sku") is not None else None,
                "asin": _blank_to_none(row.get("asin")),
                "fnsku": _blank_to_none(row.get("fnsku")),
                "parentAsin": _blank_to_none(row.get("parent_asin")),
                "itemName": _blank_to_none(row.get("item_name")),
                "status": _blank_to_none(row.get("status")),
                "price": _blank_to_none(row.get("display_price")),
                "quantity": _blank_to_none(row.get("quantity")),
                "currencyCode": _blank_to_none(row.get("currency_code")),
                "fulfillmentChannelType": _blank_to_none(row.get("fulfillment_channel_type")),
                "listingDate": str(listing_date) if listing_date else None,
                "openDateDisplay": _blank_to_none(row.get("open_date_display")),
                "thirtyVolume": _blank_to_none(row.get("thirty_volume")),
                "salesDay": _blank_to_none(row.get("sales_day")),
                "smallImageUrl": _blank_to_none(row.get("small_image_url")),
            })
    from listing.services.listing_origin import attach_listing_origins, fetch_origin_summary

    attach_listing_origins(engine, items)
    source_summary = fetch_origin_summary(engine, where_sql=where_sql, params=params, expand_sids=expand_sids)
    return {"items": items, "total": total, "page": pg, "pageSize": ps,
            "sourceSummary": source_summary}


def fetch_listing_success_stats(engine: Engine, *, developer: str = "", days: int = 30) -> Dict[str, Any]:
    """建 listing 成功率统计(提交事件流,近 N 天)。

    口径:
      - submit    = operation='SUBMIT' 的事件数(真实提交到 Amazon 的次数)
      - submitOk  = 其中 ok=1 的次数;rate = submitOk/submit
      - previewBlocked = VALIDATION_PREVIEW/LOCAL_VALIDATION 拦下的次数
        (预检只在失败时写历史,所以这两类事件数≈被本地/预检闸拦住的次数)
    developer 非空 → 只统计该开发人名下 SKU(productList.product_developer 归属)。
    """
    d = max(1, min(int(days or 30), 365))
    dev = str(developer or "").strip()
    
    
    
    
    
    
    dev_filter = (
        f" AND EXISTS (SELECT 1 FROM {PRODUCTS_TABLE} p "
        f"WHERE p.sku = e.sku AND TRIM(p.product_developer) = :dev)"
    ) if dev else ""
    sql = text(f"""
        SELECT
          SUM(CASE WHEN e.operation = 'SUBMIT' THEN 1 ELSE 0 END) AS submit_total,
          SUM(CASE WHEN e.operation = 'SUBMIT' AND e.ok = 1 THEN 1 ELSE 0 END) AS submit_ok,
          SUM(CASE WHEN e.operation IN ('VALIDATION_PREVIEW', 'LOCAL_VALIDATION') THEN 1 ELSE 0 END) AS preview_blocked
        FROM {LISTING_SUBMISSION_EVENTS_TABLE} e
        WHERE e.created_at >= NOW() - INTERVAL :days DAY
        {dev_filter}
    """)
    params: Dict[str, Any] = {"days": d}
    if dev:
        params["dev"] = dev
    with engine.connect() as conn:
        row = conn.execute(sql, params).mappings().first() or {}
        
        
        subs = conn.execute(text(f"""
            SELECT e.sku, e.created_at FROM {LISTING_SUBMISSION_EVENTS_TABLE} e
            WHERE e.operation = 'SUBMIT' AND e.ok = 1
              AND e.created_at >= NOW() - INTERVAL :days DAY
            {dev_filter}
        """), params).all()
        first_fail_by_sku = dict(conn.execute(text(f"""
            SELECT f.sku, MIN(f.created_at) FROM {LISTING_SUBMISSION_EVENTS_TABLE} f
            WHERE f.operation IN ('VALIDATION_PREVIEW', 'LOCAL_VALIDATION')
            GROUP BY f.sku
        """)).all())
    first_pass = sum(
        1 for sku, ts in subs
        if sku not in first_fail_by_sku or first_fail_by_sku[sku] >= ts
    )
    submit_total = int(row.get("submit_total") or 0)
    submit_ok = int(row.get("submit_ok") or 0)
    return {
        "days": d,
        "submitTotal": submit_total,
        "submitOk": submit_ok,
        "rate": round(submit_ok / submit_total, 4) if submit_total else None,
        "previewBlocked": int(row.get("preview_blocked") or 0),
        "firstPass": first_pass,
        "firstPassRate": round(first_pass / len(subs), 4) if subs else None,
    }


def fetch_artwork_image_urls(engine: Engine, sku: str) -> List[str]:
    """See the collaboration README for environment and data scope."""
    sql = text(f"""
        SELECT image_url FROM {LISTING_PRODUCT_IMAGES_TABLE}
        WHERE sku = :sku AND image_type IN ('artwork', 'content')
          AND COALESCE(status, 'success') = 'success'
          AND COALESCE(image_url, '') <> ''
          AND {_image_bed_url_sql('image_url')}
        ORDER BY sort_order, id
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"sku": str(sku or "").strip()}).all()
    out: List[str] = []
    for (url,) in rows:
        u = str(url or "").strip()
        if u and u not in out:
            out.append(u)
    return out


def fetch_local_sku_for_seller_sku(engine: Engine, *, sid: Any, seller_sku: str) -> Optional[str]:
    """seller_sku → 本地 SKU 反查(领星 listing 镜像,精确匹配)。

    在线 Listing 编辑模式用:先建的空壳链接来源 SKU 是店铺 Seller SKU,对不上内部
    SKU → 商品资料/文案库/美工图全空。这里反查出 local_sku 供工作台自动关联带出资料。
    """
    ssku = str(seller_sku or "").strip()
    sid_v = str(sid or "").strip()
    if not ssku or not sid_v:
        return None
    sql = text(f"""
        SELECT l.local_sku FROM {LINGXING_LISTING_TABLE} l
        WHERE l.sid = :sid AND l.seller_sku = :ssku
          AND (l.is_delete IS NULL OR l.is_delete IN ('0', ''))
          AND COALESCE(l.local_sku, '') <> ''
        LIMIT 1
    """)
    with engine.connect() as conn:
        row = conn.execute(sql, {"sid": sid_v, "ssku": ssku}).scalar()
    value = str(row or "").strip()
    return value or None


def fetch_existing_listings_by_local_sku(
    engine: Engine,
    sku: str,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """按本地 SKU 查询已同步到 listing 表的 Amazon 刊登记录。

    给 listing 生成页左侧提示用。这个接口只查单个 SKU,不在产品列表循环里调用。
    """
    sku_norm = str(sku or "").strip()
    if not sku_norm:
        return []
    safe_limit = max(1, min(int(limit or 50), 100))
    sql = text(f"""
        SELECT
            l.sid,
            TRIM(COALESCE(NULLIF(s.Shop_Name, ''), NULLIF(l.store_type, ''), l.sid)) AS shop_name,
            l.store_type,
            l.marketplace,
            l.seller_sku,
            l.asin,
            l.fnsku,
            l.parent_asin,
            l.item_name,
            l.status,
            COALESCE(NULLIF(l.price, ''), NULLIF(l.listing_price, ''), NULLIF(l.landed_price, '')) AS display_price,
            l.quantity,
            l.currency_code,
            l.fulfillment_channel_type,
            l.listing_date,
            l.open_date_display,
            l.thirty_volume,
            l.sales_day,
            l.small_image_url
        FROM {LINGXING_LISTING_TABLE} l
        LEFT JOIN {SHOPS_TABLE} s ON s.sid = l.sid
        WHERE l.local_sku = :sku
          AND (l.is_delete IS NULL OR l.is_delete IN ('0', ''))
        ORDER BY
            CASE WHEN LOWER(COALESCE(l.status, '')) IN ('active', '在售', '出售中') THEN 0 ELSE 1 END,
            COALESCE(NULLIF(l.marketplace, ''), NULLIF(l.store_type, ''), l.sid),
            l.seller_sku
        LIMIT :limit
    """)
    rows: List[Dict[str, Any]] = []
    with engine.connect() as conn:
        for row in conn.execute(sql, {"sku": sku_norm, "limit": safe_limit}).mappings():
            listing_date = row.get("listing_date")
            rows.append({
                "sid": _blank_to_none(row.get("sid")),
                "shopName": _blank_to_none(row.get("shop_name")),
                "storeType": _blank_to_none(row.get("store_type")),
                "marketplace": _blank_to_none(row.get("marketplace")),
                "sellerSku": _blank_to_none(row.get("seller_sku")),
                "asin": _blank_to_none(row.get("asin")),
                "fnsku": _blank_to_none(row.get("fnsku")),
                "parentAsin": _blank_to_none(row.get("parent_asin")),
                "itemName": _blank_to_none(row.get("item_name")),
                "status": _blank_to_none(row.get("status")),
                "price": _blank_to_none(row.get("display_price")),
                "quantity": _blank_to_none(row.get("quantity")),
                "currencyCode": _blank_to_none(row.get("currency_code")),
                "fulfillmentChannelType": _blank_to_none(row.get("fulfillment_channel_type")),
                "listingDate": str(listing_date) if listing_date else None,
                "openDateDisplay": _blank_to_none(row.get("open_date_display")),
                "thirtyVolume": _blank_to_none(row.get("thirty_volume")),
                "salesDay": _blank_to_none(row.get("sales_day")),
                "smallImageUrl": _blank_to_none(row.get("small_image_url")),
            })
    return rows




_NEW_TODAY_CACHE_TTL_S = 60.0
_new_today_cache: Dict[Tuple[Optional[str], Tuple[str, ...], str, str], Tuple[float, int]] = {}
_new_today_cache_lock = threading.Lock()


_PRODUCTS_PAGE_CACHE_TTL_S = 30.0
_products_page_cache: Dict[str, Tuple[float, int, List[Dict[str, Any]]]] = {}
_products_page_cache_lock = threading.Lock()





_SIZE_TOKEN_RES = [
    re.compile(r"(?:X{0,3}[SML]|2XL|3XL|4XL|XXS)码"),
    re.compile(r"(^|[-_\s])(?:XXXL|XXL|XL|XS|XXS|[SML])(?=[-_\s（(]|$)", re.IGNORECASE),
    re.compile(r"(?:均码|特大号|加大号|大号|中号|小号|加大|加长)"),
    re.compile(r"\d+(?:\.\d+)?\s*(?:cm|mm|米|寸|英寸|inch|号)", re.IGNORECASE),
    re.compile(r"\d+(?:\.\d+)?\s*[*×xX]\s*\d+(?:\.\d+)?(?:\s*[*×xX]\s*\d+(?:\.\d+)?)?"),
]
_ARTWORK_SKU_SEQUENCE_RE = re.compile(r"^(.*\D)(\d+)$")


def variant_name_key(name: Any) -> str:
    """品名剥尺码词 → 变体分组 key(空名归同一组,保守按一套算)。"""
    s = str(name or "").strip()
    if not s:
        return ""
    out = s
    for rx in _SIZE_TOKEN_RES:
        out = rx.sub("", out)
    out = re.sub(r"\s+", "", out)
    return out or s


def variant_family_required_sets(member_keys_and_sets: List[Tuple[str, Any]]):
    """非组合家族套数:按剥尺码品名分组,每组取最大套数后求和(支持 0.25 步进)。"""
    groups: Dict[str, float] = {}
    for key, sets_v in member_keys_and_sets:
        v = max(0.25, float(sets_num(sets_v)))
        groups[key] = max(groups.get(key, 0.0), v)
    total = sum(groups.values()) if groups else 1
    return sets_num(max(0.25, total))


def _sort_timestamp(value: Any) -> float:
    if not value:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if hasattr(value, "timestamp"):
        return float(value.timestamp())
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _artwork_variant_sequence(sku: Any) -> Optional[Dict[str, Any]]:
    m = _ARTWORK_SKU_SEQUENCE_RE.match(str(sku or "").strip())
    if not m:
        return None
    return {"family": m.group(1), "order": int(m.group(2))}


def _artwork_row_product_name(row: Dict[str, Any]) -> str:
    return str(row.get("fs_product_name") or row.get("pl_product_name") or "").strip()


def _variant_family_completed_sets(member_keys_and_sets: List[Tuple[str, float]]) -> float:
    groups: Dict[str, float] = {}
    for key, sets_v in member_keys_and_sets:
        try:
            v = max(0.0, float(sets_v or 0))
        except (TypeError, ValueError):
            v = 0.0
        groups[key] = max(groups.get(key, 0.0), v)
    return round(sum(groups.values()), 3) if groups else 0.0


def _artwork_family_revision_state(members: List[Dict[str, Any]], *, shared: bool = False) -> Dict[str, Any]:
    pending = [m for m in members if m.get("task_status") == "revision_pending"]
    deficits = [max(0.0, float(m.get("artwork_remaining_sets") or 0)) for m in pending]
    return {
        "fam_revision_pending": bool(pending),
        
        "fam_remaining": round(max(deficits, default=0.0) if shared else sum(deficits), 3),
    }


def _artwork_workload_group_key(row: Dict[str, Any]) -> tuple:
    """Only identical work types and frozen rates can share an upload card."""
    from listing.constants import biz_line_of
    from listing.services.artwork_workload import workload_from_source
    snapshot = row.get("artworkWorkload") or workload_from_source(row.get("artwork_source_json")) or {}
    line = biz_line_of(row.get("sku"))
    return (snapshot.get("version", 1), snapshot.get("deliverableType", "standard"),
            snapshot.get("businessLine", line), float(snapshot.get("factor", 1)), line)


def _build_artwork_sku_family_groups(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """美工个人视图分组:先合并显式组合(-N),再把只差尺码的连号 SKU 合成同款变体组。"""
    fams: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in rows:
        root = _VARIANT_SUFFIX_RE.sub("", str(r.get("sku") or ""))
        fams.setdefault((root, _artwork_workload_group_key(r)), []).append(r)

    def build_group(members: List[Dict[str, Any]], *, merged_variant: bool = False) -> Dict[str, Any]:
        members = list(members)
        if not members:
            raise ValueError("members is required")
        first_sku = str(members[0].get("sku") or "")
        members.sort(key=lambda m_: (str(m_.get("sku")) != first_sku, str(m_.get("sku"))))
        primary = members[0]
        root = _VARIANT_SUFFIX_RE.sub("", str(primary.get("sku") or ""))
        root_is_combo = str(primary.get("sku")) == root and int(primary.get("is_combo") or 0) == 1
        fam_is_combo = root_is_combo or any(int(m_.get("is_combo") or 0) == 1 for m_ in members)
        revision = _artwork_family_revision_state(members, shared=fam_is_combo and not merged_variant)
        fam_done = not revision["fam_revision_pending"] and any(int(m_.get("artwork_done_state") or 0) for m_ in members)
        if fam_is_combo and not merged_variant:
            fam_required = sets_num(primary.get("artwork_required_sets"))
            fam_completed = round(sum(float(m_.get("image_completed_sets") or 0) for m_ in members), 3)
        else:
            fam_required = variant_family_required_sets([
                (
                    variant_name_key(_artwork_row_product_name(m_)),
                    sets_num(m_.get("artwork_required_sets")),
                )
                for m_ in members
            ])
            fam_completed = _variant_family_completed_sets([
                (
                    variant_name_key(_artwork_row_product_name(m_)),
                    float(m_.get("image_completed_sets") or 0),
                )
                for m_ in members
            ])
        uploaded_ats = [m_.get("image_uploaded_at") for m_ in members if m_.get("image_uploaded_at")]
        assigned_ats = [m_.get("assigned_at") for m_ in members if m_.get("assigned_at")]
        created_ats = [_sort_timestamp(m_.get("sku_create_time")) for m_ in members]
        created_ats = [v for v in created_ats if v > 0]
        return {
            "primary": primary,
            "members": members,
            **revision,
            "fam_done": fam_done,
            "fam_is_combo": fam_is_combo,
            "fam_required": fam_required,
            "fam_completed": fam_completed,
            "uploaded_at": max(uploaded_ats) if uploaded_ats else None,
            "assigned_at": max(assigned_ats) if assigned_ats else None,
            "created_at": max(created_ats) if created_ats else 0,
        }

    base_groups: List[Dict[str, Any]] = []
    for (root, _workload_key), members in fams.items():
        members.sort(key=lambda m_: (str(m_.get("sku")) != root, str(m_.get("sku"))))
        base_groups.append(build_group(members))

    candidates: Dict[str, List[Dict[str, Any]]] = {}
    passthrough: List[Dict[str, Any]] = []
    for group in base_groups:
        primary = group["primary"]
        sku = str(primary.get("sku") or "")
        sequence = _artwork_variant_sequence(sku)
        name_key = variant_name_key(_artwork_row_product_name(primary))
        if not sequence or len(name_key) < 2:
            passthrough.append(group)
            continue
        key = (
            f"{primary.get('designer','')}\x00{primary.get('developer','')}\x00"
            f"{sequence['family']}\x00{name_key}\x00{_artwork_workload_group_key(primary)}"
        )
        candidates.setdefault(key, []).append({**group, "order": sequence["order"]})

    merged_groups: List[Dict[str, Any]] = list(passthrough)
    for entries in candidates.values():
        entries.sort(key=lambda g: g["order"])
        runs: List[List[Dict[str, Any]]] = []
        for entry in entries:
            run = runs[-1] if runs else None
            last = run[-1] if run else None
            if run is not None and last is not None and entry["order"] - last["order"] <= 2:
                run.append(entry)
            else:
                runs.append([entry])
        for run in runs:
            if len(run) == 1:
                merged_groups.append(run[0])
                continue
            members: List[Dict[str, Any]] = []
            seen: set = set()
            for group in run:
                for member in group["members"]:
                    sku = member.get("sku")
                    if sku and sku not in seen:
                        seen.add(sku)
                        members.append(member)
            merged_groups.append(build_group(members, merged_variant=True))

    return merged_groups


def _build_artwork_sku_single_groups(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    by_sku: Dict[str, Dict[str, Any]] = {
        str(r.get("sku") or "").strip(): r for r in rows
    }
    children_of: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        sku = str(r.get("sku") or "").strip()
        root = _VARIANT_SUFFIX_RE.sub("", sku)
        if root == sku:
            continue
        parent = by_sku.get(root)
        if (parent is not None and int(parent.get("is_combo") or 0) == 1
                and _artwork_workload_group_key(parent) == _artwork_workload_group_key(r)):
            children_of.setdefault(root, []).append(r)
    claimed: set = set()
    for kids in children_of.values():
        claimed.update(str(k.get("sku") or "").strip() for k in kids)

    groups: List[Dict[str, Any]] = []
    for row in rows:
        sku = str(row.get("sku") or "").strip()
        if sku in claimed:
            continue  
        kids = children_of.get(sku)
        if kids:
            members = [row] + sorted(kids, key=lambda m_: str(m_.get("sku")))
            revision = _artwork_family_revision_state(members, shared=True)
            uploaded_ats = [m_.get("image_uploaded_at") for m_ in members if m_.get("image_uploaded_at")]
            assigned_ats = [m_.get("assigned_at") for m_ in members if m_.get("assigned_at")]
            created_ats = [v for v in (_sort_timestamp(m_.get("sku_create_time")) for m_ in members) if v > 0]
            groups.append({
                "primary": row,
                "members": members,
                **revision,
                
                "fam_done": not revision["fam_revision_pending"] and any(int(m_.get("artwork_done_state") or 0) for m_ in members),
                "fam_is_combo": True,
                "fam_required": sets_num(row.get("artwork_required_sets")),
                "fam_completed": round(sum(float(m_.get("image_completed_sets") or 0) for m_ in members), 3),
                "uploaded_at": max(uploaded_ats) if uploaded_ats else None,
                "assigned_at": max(assigned_ats) if assigned_ats else None,
                "created_at": max(created_ats) if created_ats else 0,
            })
            continue
        revision = _artwork_family_revision_state([row])
        groups.append({
            "primary": row,
            "members": [row],
            **revision,
            "fam_done": not revision["fam_revision_pending"] and bool(int(row.get("artwork_done_state") or 0)),
            "fam_is_combo": False,
            "fam_required": sets_num(row.get("artwork_required_sets")),
            "fam_completed": float(row.get("image_completed_sets") or 0),
            "uploaded_at": row.get("image_uploaded_at"),
            "assigned_at": row.get("assigned_at"),
            "created_at": _sort_timestamp(row.get("sku_create_time")),
        })
    return groups


def count_new_today_products(
    engine: Engine,
    *,
    developer_scope: Optional[Union[str, List[str]]] = None,
    legacy_sku_prefixes: Optional[List[str]] = None,
    granted_skus: Optional[List[str]] = None,
    sku_prefix: str = "",
    developer: str = "",
) -> int:
    """「今日新上传」计数(产品列表顶栏提醒徽标),60s TTL 缓存。

    口径与列表行 is_new_today 完全一致(NEW_TODAY_EXPR);只受 ACL、列表前缀和显式
    开发人筛选影响,不跟随搜索/日期/出图状态等其它筛选 —— 它是"今天还有
    多少新品等你分配"的全局提醒,不是当前结果页的统计。
    """
    scope_key = (
        "|".join(sorted(developer_scope))
        if isinstance(developer_scope, (list, tuple, set))
        else str(developer_scope or "")
    )
    cache_key = (
        scope_key if developer_scope is not None else None,
        tuple(sorted(set(legacy_sku_prefixes or []))),
        tuple(sorted({str(sku).strip().upper() for sku in (granted_skus or []) if str(sku).strip()})),
        sku_prefix,
        str(developer or ""),
    )
    now = _time.monotonic()
    with _new_today_cache_lock:
        hit = _new_today_cache.get(cache_key)
        if hit and hit[0] > now:
            return hit[1]
    from listing.services.product_identity import visible_sql

    conds: List[str] = [visible_sql()]
    params: Dict[str, Any] = {}
    if sku_prefix:
        conds.append("m.sku LIKE :sku_prefix")
        params["sku_prefix"] = f"{sku_prefix}%"
    if developer_scope is not None:
        scope_names = (
            [developer_scope] if isinstance(developer_scope, str) and developer_scope
            else [n for n in developer_scope if n]
        )
        scope_conds = []
        grant_ph = _product_grant_placeholders(granted_skus, params)
        if grant_ph:
            scope_conds.append(f"m.sku IN ({grant_ph})")
        if scope_names:
            ph = ", ".join(f":dev_scope_{i}" for i in range(len(scope_names)))
            scope_conds.append(
                f"t.developer IN ({ph}) OR m.developer IN ({ph})"
            )
            params.update({f"dev_scope_{i}": n for i, n in enumerate(scope_names)})
        for i, prefix in enumerate(legacy_sku_prefixes or []):
            scope_conds.append(f"m.sku LIKE :legacy_scope_{i}")
            params[f"legacy_scope_{i}"] = f"{prefix}%"
        conds.append("(" + " OR ".join(scope_conds) + ")" if scope_conds else "1=0")
    if developer:
        conds.append(
            "(m.developer = :developer OR m.developer_uid = :developer OR t.developer = :developer)"
        )
        params["developer"] = developer
    sql = f"""
        SELECT COUNT(DISTINCT m.sku) AS cnt
        FROM (
            SELECT sku
            FROM {LISTING_PRODUCT_MASTER_TABLE}
            WHERE created_at >= CURDATE()
            UNION
            SELECT e.sku
            FROM {LISTING_PRODUCT_EVENTS_TABLE} e
            JOIN {LISTING_PRODUCT_MASTER_TABLE} m2 ON m2.sku = e.sku
            WHERE e.event_type = 'LINGXING_UPLOAD' AND e.created_at >= CURDATE()
        ) today
        JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = today.sku
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON {TASK_MASTER_SKU_JOIN_EXPR}
        WHERE {' AND '.join(conds) if conds else '1=1'}
    """
    with engine.connect() as conn:
        n = int(conn.execute(text(sql), params).scalar() or 0)
    with _new_today_cache_lock:
        if len(_new_today_cache) > 200:
            _new_today_cache.clear()
        _new_today_cache[cache_key] = (now + _NEW_TODAY_CACHE_TTL_S, n)
    return n


def _product_detail_select_sql(where_sql: str) -> str:
    from listing.services.product_identity import visible_sql

    
    
    artwork_done_expr = _artwork_done_full_expr("m.sku")
    main_images_expr = _main_images_json_expr()
    main_image_expr = _main_image_url_expr("m.sku")
    return f"""
        SELECT
            m.sku                         AS sku,
            -- 统一基础表 + productList 兼容块(给 _public_mysql_product 映射用)
            COALESCE(p.id, m.id)          AS mysql_id,
            m.sku                         AS mysql_sku,
            COALESCE(m.sku_identifier, p.sku_identifier) AS mysql_sku_identifier,
            COALESCE(m.spu, p.spu)        AS mysql_spu,
            COALESCE(m.product_name, p.product_name) AS mysql_product_name,
            {main_image_expr} AS mysql_pic_url,
            -- 商品主图专用:领星/产品目录原始图(p.pic_url),不经 main_image_expr,
            -- 避免被美工上传图(master.main_image_url 常被覆盖成 imgdd 美工图)污染。
            p.pic_url AS mysql_lingxing_pic,
            p.qc_image_urls                AS mysql_qc_image_urls,
            p.qc_images                    AS mysql_qc_images,
            -- 飞书原始品名(仅用于「疑似错位」比对:飞书品名 vs 领星/master 品名)
            (SELECT fmm.product_name FROM fs_data fmm
             WHERE fmm.sku = m.sku COLLATE utf8mb4_0900_ai_ci LIMIT 1) AS mysql_fs_product_name,
            COALESCE(m.brand_name, p.brand_name) AS mysql_brand_name,
            COALESCE(m.category_name, p.category_name) AS mysql_category_name,
            COALESCE(p.cg_price, m.cg_price, m.purchase_cost) AS mysql_cg_price,
            p.cg_delivery                 AS mysql_cg_delivery,
            p.cg_transport_costs          AS mysql_cg_transport_costs,
            -- 采购备注以领星为准(p.purchase_remark),作图资料 fs_data.purchase_notes 只做兜底。
            -- 美工工作台「采购注意事项」也同口径(领星优先)→ 两边一致、且以领星为权威。
            COALESCE(
              NULLIF(TRIM(p.purchase_remark), ''),
              (SELECT fpn.purchase_notes FROM fs_data fpn
               WHERE fpn.sku = m.sku COLLATE utf8mb4_0900_ai_ci LIMIT 1)
            ) AS mysql_purchase_remark,
            COALESCE(m.package_length, p.cg_package_length) AS mysql_cg_package_length,
            COALESCE(m.package_width, p.cg_package_width) AS mysql_cg_package_width,
            COALESCE(m.package_height, p.cg_package_height) AS mysql_cg_package_height,
            COALESCE(m.gross_weight, p.cg_product_gross_weight) AS mysql_cg_product_gross_weight,
            COALESCE(m.open_status, p.open_status) AS mysql_open_status,
            COALESCE(m.product_status, p.status) AS mysql_status,
            COALESCE(m.product_status_text, p.status_text) AS mysql_status_text,
            COALESCE(m.is_combo, p.is_combo) AS mysql_is_combo,
            COALESCE(p.sku_list, m.sku_list COLLATE utf8mb4_0900_ai_ci) AS mysql_sku_list,
            p.create_time                 AS mysql_create_time,
            COALESCE(m.source_product_update_time, p.update_time, UNIX_TIMESTAMP(m.updated_at)) AS mysql_update_time,
            COALESCE(m.developer, p.product_developer) AS mysql_product_developer,
            CASE WHEN JSON_EXTRACT(m.source_json, '$.artwork_deadline_transfer') IS NOT NULL
                 THEN m.developer_uid ELSE COALESCE(m.developer_uid, p.product_developer_uid) END AS mysql_product_developer_uid,
            m.developer                   AS master_developer,
            JSON_UNQUOTE(JSON_EXTRACT(m.source_json, '$.artwork_deadline_transfer.receiver')) AS deadline_owner,
            t.developer                   AS task_developer,
            p.product_developer           AS productlist_developer,
            COALESCE(m.purchaser, p.cg_opt_username) AS mysql_cg_opt_username,
            COALESCE(m.purchaser_uid, p.cg_opt_uid) AS mysql_cg_opt_uid,
            COALESCE(NULLIF(CAST(m.supplier_quote_json AS CHAR), ''), NULLIF(CAST(p.supplier_quote AS CHAR), '')) AS mysql_supplier_quote,
            COALESCE(NULLIF(m.supplier_name, ''), NULLIF(p.supplier_name, '')) AS mysql_supplier_name,
            p.global_tags                 AS mysql_global_tags,
            p.custom_fields               AS mysql_custom_fields,
            p.attribute                   AS mysql_attribute,
            -- 统一文案/作图块:继续用 fs_* alias 兼容前端 contract
            m.id                          AS fs_id,
            COALESCE(t.source_record_id, m.fs_record_id, CONCAT('db:', m.sku)) AS fs_record_id,
            m.sku                         AS fs_sku,
            COALESCE(t.developer, m.developer, p.product_developer) AS fs_developer,
            COALESCE(t.designer, m.designer) AS fs_designer,
            COALESCE(m.product_name, p.product_name) AS fs_product_name,
            {main_images_expr}            AS fs_main_images,
            -- 完成图两列由 _fill_artwork_images_for_rows 二段查询补(性能修复,见该函数注释)
            NULL                          AS fs_content_images,
            NULL                          AS fs_content_images_bed,
            {main_image_expr} AS fs_image_link,
            CASE
              WHEN {_artwork_revision_pending_expr()} THEN '待出图'
              WHEN {artwork_done_expr} THEN '已完成'
              WHEN COALESCE(t.task_status, m.artwork_status) IN ('returned', '已打回') THEN '已打回'
              WHEN COALESCE(t.designer, m.designer) IS NOT NULL
                AND TRIM(COALESCE(t.designer, m.designer)) <> ''
                AND COALESCE(t.designer, m.designer) NOT IN ('未分配','待分配')
              THEN '待出图'
              ELSE CASE
                WHEN COALESCE(m.artwork_status, t.task_status) IN ('done', 'completed', '已完成', '已发送', 'assigned', 'pending', 'unconfirmed')
                THEN '待出图'
                ELSE COALESCE(m.artwork_status, t.task_status)
              END
            END                           AS fs_image_status,
            COALESCE(t.image_uploaded_at, m.image_uploaded_at) AS fs_image_uploaded_at,
            COALESCE(p.cg_price, m.cg_price, m.purchase_cost) AS fs_purchase_cost,
            p.purchase_remark             AS fs_purchase_remark,
            f.purchase_notes              AS fs_purchase_notes,
            COALESCE(NULLIF(m.supplier_name, ''), NULLIF(p.supplier_name, '')) AS fs_supplier_name,
            COALESCE(m.cg_price, p.cg_price) AS fs_unit_price,
            COALESCE(p.cg_price, m.cg_price, m.purchase_cost) AS fs_unit_price_with_tax,
            f.suggested_price             AS fs_suggested_price,
            f.purchase_url                AS fs_purchase_url,
            f.supplier_url1               AS fs_supplier_url1,
            f.amazon_ref1                 AS fs_amazon_ref1,
            f.amazon_ref2                 AS fs_amazon_ref2,
            f.amazon_ref3                 AS fs_amazon_ref3,
            NULL                          AS fs_formula,
            cv.competitor_title           AS fs_competitor_title,
            cv.competitor_bullets         AS fs_competitor_bullets,
            cv.competitor_description     AS fs_competitor_description,
            COALESCE(m.competitor_asin, cv.competitor_asin) AS fs_competitor_asin,
            COALESCE(m.competitor_category, cv.competitor_category) AS fs_competitor_category,
            cv.copy_status                AS fs_copy_status,
            cv.google_copy                AS fs_google_copy,
            cv.ai_title                   AS fs_ai_title,
            cv.safe_copy                  AS fs_safe_copy,
            COALESCE(cvm.item_highlights, m.final_item_highlights, cv.item_highlights) AS fs_item_highlights,
            COALESCE(cvm.title, m.final_title, cv.title) AS fs_final_title,
            COALESCE(cvm.bullets, m.final_bullets, cv.bullets) AS fs_final_bullets,
            COALESCE(cvm.description, m.final_description, cv.description) AS fs_final_description,
            COALESCE(cvm.keywords, m.search_terms, cv.keywords) AS fs_final_keywords,
            m.listing_status              AS fs_upload_store_status,
            NULL                          AS fs_asin,
            NULL                          AS fs_upload_shop,
            NULL                          AS fs_search_keywords,
            COALESCE(cvm.keywords, m.search_terms, cv.keywords) AS fs_search_terms,
            NULL                          AS fs_keyword_screenshot,
            NULL                          AS fs_keyword_screenshot2,
            NULL                          AS fs_keyword_similarity,
            NULL                          AS fs_keyword_similarity2,
            CAST(COALESCE(cv.raw_json, m.source_json) AS CHAR) AS fs_raw_fields,
            JSON_EXTRACT(m.source_json, '$.sourcing_materials') AS sourcing_materials_json,
            COALESCE(t.artwork_required, m.artwork_required) AS fs_artwork_required,
            COALESCE(t.completed_sets, m.image_completed_sets, 0) AS fs_image_completed_sets,
            {_artwork_required_sets_sql()} AS fs_artwork_required_sets,
               t.source_json AS artwork_source_json,
            COALESCE(t.task_status, m.artwork_status) AS task_status,
            {_artwork_outstanding_sets_sql()} AS artwork_remaining_sets,
            COALESCE(t.confirmed_at, t.assigned_at, m.updated_at) AS fs_artwork_required_updated_at,
            CASE WHEN COALESCE(t.task_status, m.artwork_status, '') IN ('returned', '已打回')
                 THEN 1 ELSE 0 END AS fs_artwork_returned,
            rev.occurred_at AS fs_artwork_returned_at,
            rev.actor AS fs_artwork_returned_by,
            CAST(rev.event_detail AS CHAR) AS fs_artwork_return_detail,
            m.source_synced_at          AS fs_synced_at,
            COALESCE(cv.updated_at, t.updated_at, m.updated_at) AS fs_updated_at
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        LEFT JOIN {PRODUCTS_TABLE} p ON {MASTER_PRODUCT_SKU_JOIN_EXPR}
        LEFT JOIN {LISTING_COPY_VERSIONS_TABLE} cv
          ON {COPY_MASTER_SKU_JOIN_EXPR} AND cv.is_current = 1 AND cv.source_type <> 'manual'
        -- 运营在审图台覆盖的文案(manual 层),优先于飞书镜像;source_type 隔离,飞书同步永不碰
        LEFT JOIN {LISTING_COPY_VERSIONS_TABLE} cvm
          ON cvm.sku = m.sku COLLATE utf8mb4_0900_ai_ci AND cvm.is_current = 1 AND cvm.source_type = 'manual'
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON {TASK_MASTER_SKU_JOIN_EXPR}
        -- Amazon 参考链接只存在飞书镜像表 fs_data(统一表无此列),uk_fs_data_sku 唯一索引保证不膨胀行
        LEFT JOIN {FS_DATA_TABLE} f ON f.sku = m.sku COLLATE utf8mb4_general_ci
        LEFT JOIN (
          SELECT sku, MAX(id) AS last_return_event_id
          FROM {LISTING_PRODUCT_EVENTS_TABLE}
          WHERE event_type = 'ARTWORK_RETURNED'
          GROUP BY sku
        ) revs ON revs.sku = m.sku
        LEFT JOIN {LISTING_PRODUCT_EVENTS_TABLE} rev ON rev.id = revs.last_return_event_id
        WHERE ({where_sql}) AND {visible_sql()}
    """


def _fetch_productlist_rows_by_skus(conn, skus: List[str]) -> Dict[str, Dict[str, Any]]:
    """Fetch productList rows for combo child SKUs while preserving caller order."""
    from listing.services.product_identity import identity_sql, picked_id_sql, visible_sql

    clean_skus = [s for s in skus if s]
    if not clean_skus:
        return {}
    
    
    picked_id = picked_id_sql("p.sku", "(SELECT MAX(p_child.id) FROM productList p_child WHERE p_child.sku = p.sku)")
    sql = text(f"""
        SELECT
            p.sku,
            p.sku_identifier,
            p.product_name,
            p.pic_url,
            m.main_image_url AS master_image_url,
            -- ★ 图片版本号(2026-08-19)。美工换主图时 artwork_upload 会同时写
            --   main_image_url 和 updated_at,所以这一列「图变了才变」。前端拿它
            --   给 <img src> 加 ?v=,治「美工换了图、运营不关页面就看不到」——
            --   ★ 这段注释里**一个英文冒号都不能有** —— SQLAlchemy 的 text() 会把
            --     半角冒号后面跟的字(中文也算,词字符类在 Python3 里匹配 Unicode)当成
            --     绑定参数名,没人传值就整条查询报错。2026-08-19 我就是在这条注释里
            --     写了个冒号,把产品详情打成了 500(而且只炸详情那条冷路径)。
            --   换图后 URL 常常还是同一个,浏览器直接吃缓存,刷新列表也没用。
            m.updated_at AS master_updated_at,
            p.spu,
            p.category_name,
            p.brand_name,
            p.cg_price,
            p.cg_package_length,
            p.cg_package_width,
            p.cg_package_height,
            p.cg_product_gross_weight,
            p.supplier_name,
            p.supplier_quote,
            p.product_developer,
            p.cg_opt_username,
            p.is_combo,
            p.sku_list
        FROM {PRODUCTS_TABLE} p
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m ON m.sku = p.sku
        WHERE p.sku IN :skus
          AND p.id = {picked_id}
          AND {visible_sql()} AND {identity_sql()}
    """).bindparams(bindparam("skus", expanding=True))
    rows = {str(r["sku"]): dict(r) for r in conn.execute(sql, {"skus": clean_skus}).mappings()}
    return {sku: rows[sku] for sku in clean_skus if sku in rows}


def _attach_combo_children(conn, rows: List[Dict[str, Any]]) -> None:
    """Attach productList child rows declared by productList.sku_list."""
    if not rows:
        return
    row_child_skus: Dict[int, List[str]] = {}
    all_child_skus: List[str] = []
    seen: set[str] = set()
    for idx, row in enumerate(rows):
        child_skus = parse_combo_sku_list(row.get("mysql_sku_list") or row.get("sku_list"))
        if not child_skus:
            continue
        row_child_skus[idx] = child_skus
        row["mysql_combo_child_skus"] = child_skus
        row["combo_child_skus"] = child_skus
        for child_sku in child_skus:
            if child_sku not in seen:
                seen.add(child_sku)
                all_child_skus.append(child_sku)
    if not all_child_skus:
        return
    child_rows = _fetch_productlist_rows_by_skus(conn, all_child_skus)
    for idx, child_skus in row_child_skus.items():
        children = [child_rows[child_sku] for child_sku in child_skus if child_sku in child_rows]
        rows[idx]["mysql_combo_children"] = children
        rows[idx]["combo_children"] = children


def fetch_combo_child_materials(
    engine: Engine, parent_skus: List[str]
) -> Dict[str, List[Dict[str, Any]]]:
    """按当页组合成员批量取领星/主表/旧作图资料,不要求子件存在 fs_data。

    优先使用最新领星记录的 sku_list,主表兜底;缺成员清单才沿用旧 fs_data
    的父 SKU-N 匹配。只读展示,不把供应商报价链接写成已确认采购链接。
    """
    from listing.services.product_identity import visible_sql

    parents = list(dict.fromkeys(
        str(s).strip() for s in (parent_skus or []) if str(s or "").strip()
    ))
    if not parents:
        return {}
    parent_params = {f"parent{i}": sku for i, sku in enumerate(parents)}
    parent_targets = " UNION ALL ".join(f"SELECT :{key} AS sku" for key in parent_params)
    members: Dict[str, List[str]] = {}
    with engine.connect() as conn:
        for row in conn.execute(text(f"""
            SELECT requested.sku, COALESCE(NULLIF(p.sku_list, ''), m.sku_list) AS sku_list
            FROM ({parent_targets}) requested
            LEFT JOIN {PRODUCTS_TABLE} p ON {_product_sku_join('p.sku', 'requested.sku')}
            LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m
              ON m.sku = requested.sku COLLATE {PRODUCT_SKU_COLLATION}
        """), parent_params).mappings():
            members[row["sku"]] = [sku for sku in parse_combo_sku_list(row["sku_list"])
                                   if sku != row["sku"]]

        legacy_parents = {sku for sku in parents if not members.get(sku)}
        if legacy_parents:
            params = {f"p{i}": sku.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '-%'
                      for i, sku in enumerate(sorted(legacy_parents))}
            clauses = " OR ".join(f"f.sku LIKE :{key} ESCAPE '!'" for key in params)
            for row in conn.execute(text(
                f"SELECT f.sku FROM {FS_DATA_TABLE} f WHERE {clauses}"
            ), params).mappings():
                match = re.fullmatch(r"(.*)-(\d+)", str(row["sku"] or ""))
                if match and match.group(1) in legacy_parents:
                    members.setdefault(match.group(1), []).append(row["sku"])
            for parent in legacy_parents:
                members[parent] = sorted(members.get(parent, []), key=lambda sku: int(sku.rsplit('-', 1)[1]))

        children = list(dict.fromkeys(sku for skus in members.values() for sku in skus))
        if not children:
            return {}
        child_params = {f"child{i}": sku for i, sku in enumerate(children)}
        child_targets = " UNION ALL ".join(f"SELECT :{key} AS sku" for key in child_params)
        rows = {row["sku"]: dict(row) for row in conn.execute(text(f"""
            SELECT requested.sku,
                   COALESCE(NULLIF(p.product_name, ''), NULLIF(m.product_name, ''), f.product_name) AS product_name,
                   f.purchase_url,
                   COALESCE(NULLIF(p.purchase_remark, ''), f.purchase_notes) AS purchase_notes,
                   COALESCE(NULLIF(p.supplier_name, ''), NULLIF(m.supplier_name, ''), f.supplier_name) AS supplier_name,
                   COALESCE(NULLIF(NULLIF(NULLIF(NULLIF(TRIM(p.supplier_quote), ''), '[]'), '{{}}'), 'null'),
                            m.supplier_quote_json) AS supplier_quote,
                   f.supplier_url1, f.amazon_ref1, f.amazon_ref2, f.amazon_ref3, f.competitor_asin
            FROM ({child_targets}) requested
            LEFT JOIN {PRODUCTS_TABLE} p ON {_product_sku_join('p.sku', 'requested.sku')}
            LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m
              ON m.sku = requested.sku COLLATE {PRODUCT_SKU_COLLATION}
            LEFT JOIN {FS_DATA_TABLE} f ON f.sku = requested.sku COLLATE utf8mb4_general_ci
            WHERE (p.sku IS NOT NULL OR m.sku IS NOT NULL OR f.sku IS NOT NULL)
              AND {visible_sql()}
        """), child_params).mappings()}
    return {parent: [rows[sku] for sku in skus if sku in rows]
            for parent, skus in members.items() if any(sku in rows for sku in skus)}


def fetch_note_ref_images(engine: Engine, skus: List[str]) -> Dict[str, List[str]]:
    """See the collaboration README for environment and data scope."""
    clean = sorted({str(s).strip() for s in (skus or []) if str(s or "").strip()})
    if not clean:
        return {}
    sql = text(
        f"SELECT sku, image_url FROM {LISTING_PRODUCT_IMAGES_TABLE} "
        "WHERE sku IN :sk AND image_type = 'note_ref' "
        "AND COALESCE(status, 'success') = 'success' "
        "AND image_url IS NOT NULL AND CHAR_LENGTH(TRIM(image_url)) > 0 "
        "ORDER BY sort_order, id"
    ).bindparams(bindparam("sk", expanding=True))
    out: Dict[str, List[str]] = {}
    with engine.connect() as conn:
        for r in conn.execute(sql, {"sk": clean}):
            out.setdefault(str(r[0]), []).append(str(r[1]))
    return out


def _attach_combo_parent(conn, items: List[Dict[str, Any]]) -> None:
    """See the collaboration README for environment and data scope."""
    if not items:
        return
    cand: Dict[str, List[Dict[str, Any]]] = {}
    for it in items:
        sku = str(it.get("sku") or "").strip()
        m = re.match(r"^(.*)-(\d+)$", sku)
        if m and m.group(1):
            cand.setdefault(m.group(1), []).append(it)
    if not cand:
        return
    sql = text(f"""
        SELECT sku, product_name FROM {LISTING_PRODUCT_MASTER_TABLE}
        WHERE sku IN :skus AND is_combo = 1
    """).bindparams(bindparam("skus", expanding=True))
    for r in conn.execute(sql, {"skus": list(cand.keys())}).mappings():
        p = str(r["sku"])
        for it in cand.get(p, []):
            it["combo_parent_sku"] = p
            it["combo_parent_name"] = r.get("product_name")


def fetch_product_qc_record(engine: Engine, sku: str) -> Optional[Dict[str, Any]]:
    """Read only the image source and existing product ownership for a QC preview."""
    sql = f"""
        SELECT m.sku, m.developer AS master_developer,
               JSON_UNQUOTE(JSON_EXTRACT(m.source_json, '$.artwork_deadline_transfer.receiver')) AS deadline_owner,
               t.developer AS task_developer, p.product_developer AS productlist_developer,
               p.qc_image_urls AS mysql_qc_image_urls, p.qc_images AS mysql_qc_images
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        LEFT JOIN {PRODUCTS_TABLE} p ON {MASTER_PRODUCT_SKU_JOIN_EXPR}
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON {TASK_MASTER_SKU_JOIN_EXPR}
        WHERE m.sku = :sku
        LIMIT 1
    """
    with engine.connect() as conn:
        row = conn.execute(text(sql), {"sku": sku}).mappings().first()
    return dict(row) if row is not None else None


def fetch_product_detail(engine: Engine, sku: str) -> Optional[Dict[str, Any]]:
    """单 SKU 详情合并:listing_* unified tables + productList legacy fallback。"""
    sql = _product_detail_select_sql("m.sku = :sku") + "\n        LIMIT 1"
    with engine.connect() as conn:
        row = conn.execute(text(sql), {"sku": sku}).mappings().first()
        if not row:
            return None
        result = dict(row)
        _fill_artwork_images_for_rows(conn, [result])
        _attach_combo_children(conn, [result])
    return result




def fetch_product_details_batch(engine: Engine, skus: List[str]) -> Dict[str, Dict[str, Any]]:
    """批量拉取 SKU 详情 — 单 SQL IN (...) 一次查,返回 {sku: detail_dict}。

    Args:
        skus: 去重后的 SKU 列表(调用方负责去重 + 限长 80)

    Returns:
        {sku: {mysql_*, fs_*, sku}, ...} — 不存在的 SKU 不会出现在返回里
    """
    if not skus:
        return {}

    placeholders = ",".join([f":s{i}" for i in range(len(skus))])
    params = {f"s{i}": v for i, v in enumerate(skus)}
    sql = _product_detail_select_sql(f"m.sku IN ({placeholders})")
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text(sql), params).mappings().all()]
        _fill_artwork_images_for_rows(conn, rows)
        _attach_combo_children(conn, rows)
    return {r["sku"]: r for r in rows if r.get("sku")}




def fetch_developers(engine: Engine) -> List[str]:
    """开发员(运营)去重列表 — 来自统一 SKU 主表/作图任务。

    跟原 Node `getDevelopers()` 一致 — 过滤掉占位值('不做'/'先不做'/'无')
    + 长度 2-30(避免脏数据)。
    """
    sql = f"""
        SELECT DISTINCT developer
        FROM (
            SELECT developer FROM {LISTING_PRODUCT_MASTER_TABLE}
            UNION ALL
            SELECT developer FROM {LISTING_ARTWORK_TASKS_TABLE}
        ) x
        WHERE developer IS NOT NULL AND developer <> ''
          AND developer NOT IN ('不做', '先不做', '无')
          AND CHAR_LENGTH(developer) BETWEEN 2 AND 30
        ORDER BY developer
    """
    with engine.connect() as conn:
        return [r[0] for r in conn.execute(text(sql)).all()]


def fetch_artwork_designers(engine: Engine) -> List[str]:
    """美工去重列表(纯姓名)— 来自统一作图任务。

    `artwork_dashboard` 还用这个旧版,保留;
    新 `/artwork-designers` endpoint 走下面 `fetch_artwork_designers_with_count`。
    """
    sql = f"""
        SELECT DISTINCT designer
        FROM {LISTING_ARTWORK_TASKS_TABLE}
        WHERE designer IS NOT NULL AND designer <> ''
          AND designer NOT IN ('不做', '先不做', '无', '未分配', '待分配')
          AND CHAR_LENGTH(designer) BETWEEN 2 AND 30
        ORDER BY designer
    """
    with engine.connect() as conn:
        return [r[0] for r in conn.execute(text(sql)).all()]


def fetch_artwork_designers_with_count(engine: Engine) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    sql = f"""
        SELECT designer, COUNT(*) AS sku_count
        FROM {LISTING_ARTWORK_TASKS_TABLE}
        WHERE designer IS NOT NULL AND designer <> ''
          AND designer NOT IN ('不做', '先不做', '无', '未分配', '待分配')
          AND CHAR_LENGTH(designer) BETWEEN 2 AND 30
        GROUP BY designer
        ORDER BY sku_count DESC
    """
    with engine.connect() as conn:
        return [
            {"name": (str(r[0]) or "").strip(), "count": int(r[1] or 0)}
            for r in conn.execute(text(sql)).all()
        ]




def search_artwork_skus(
    engine: Engine,
    *,
    designer: str = "",
    search: str = "",
    status: str = "",
    sort: str = "newest",
    page: int = 1,
    page_size: int = 24,
    business_line: str = "",
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    offset = max(0, (page - 1) * page_size)
    timeline_expr = _artwork_timeline_expr("t", "m")
    
    
    
    done_expr = f"({_artwork_done_state_expr('t.sku')} OR {_group_already_done_expr('t.sku')})"
    stale_not_required_expr = _artwork_stale_not_required_expr(done_expr, timeline_expr)
    from listing.services.product_identity import visible_sql

    conds = [
        visible_sql(),
        "t.designer IS NOT NULL",
        "t.designer <> ''",
        "t.designer NOT IN ('不做','先不做','无','未分配','待分配')",
        "COALESCE(t.artwork_required, m.artwork_required, 1) = 1",
        f"COALESCE(t.task_status, m.artwork_status, '') NOT IN {ARTWORK_NOT_REQUIRED_STATUS_SQL}",
        _artwork_current_year_expr(timeline_expr),
    ]
    params: Dict[str, Any] = {}
    if designer:
        conds.append("t.designer = :designer")
        params["designer"] = designer
    if business_line:
        conds.append(business_line_filter_sql("t.sku", business_line))
    if search and len(search) >= 1:
        conds.append(
            "("
            "t.sku LIKE :search OR m.product_name LIKE :search OR pl.product_name LIKE :search "
            "OR t.developer LIKE :search OR m.developer LIKE :search OR pl.product_developer LIKE :search "
            "OR m.supplier_name LIKE :search OR pl.supplier_name LIKE :search"
            ")"
        )
        params["search"] = f"%{search}%"
    base_where = "WHERE " + " AND ".join(conds)
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    main_image_expr = (
        "COALESCE("
        f"(SELECT pi_main.image_url FROM {LISTING_PRODUCT_IMAGES_TABLE} pi_main "
        "WHERE pi_main.sku = t.sku "
        "AND pi_main.image_type = 'main' "
        "AND pi_main.source_table IN ('product_main_upload', 'product_main_url') "
        "AND COALESCE(pi_main.status, 'success') = 'success' "
        "AND pi_main.image_url IS NOT NULL AND CHAR_LENGTH(TRIM(pi_main.image_url)) > 0 "
        f"AND {_image_bed_url_sql('pi_main.image_url')} "
        "ORDER BY pi_main.is_primary DESC, pi_main.sort_order ASC, pi_main.updated_at DESC, pi_main.id DESC "
        "LIMIT 1), "
        f"CASE WHEN {_image_bed_url_sql('m.main_image_url')} THEN m.main_image_url ELSE NULL END, "
        f"CASE WHEN {_image_bed_url_sql('pl.pic_url')} THEN pl.pic_url ELSE NULL END, "
        f"CASE WHEN {_display_http_url_sql('m.main_image_url')} THEN m.main_image_url ELSE NULL END, "
        f"CASE WHEN {_display_http_url_sql('pl.pic_url')} THEN pl.pic_url ELSE NULL END, "
        f"{_root_main_image_fallback_sql('t.sku')})"
    )
    status_norm = (status or "").strip().lower()
    sort_norm = (sort or "").strip().lower()
    
    
    
    list_conds = list(conds)
    list_conds.append(f"NOT ({stale_not_required_expr})")
    where = "WHERE " + " AND ".join(list_conds)

    
    from listing.services.artwork_p0 import ensure_p0_columns as _ensure_p0
    _ensure_p0(engine)
    list_sql = f"""
        SELECT
            t.sku, t.designer,
            t.due_at, t.priority,
            COALESCE(t.developer, m.developer, pl.product_developer) AS developer,
            COALESCE(t.assigned_at, t.updated_at, m.updated_at) AS assigned_at,
            COALESCE(pl.create_time, UNIX_TIMESTAMP(t.created_at), UNIX_TIMESTAMP(m.created_at), 0) AS sku_create_time,
            m.product_name AS fs_product_name,
            pl.product_name AS pl_product_name,
            COALESCE(NULLIF(m.supplier_name, ''), NULLIF(pl.supplier_name, ''), NULLIF(f.supplier_name, '')) AS supplier_name,
            COALESCE(NULLIF(CAST(m.supplier_quote_json AS CHAR), ''), NULLIF(CAST(pl.supplier_quote AS CHAR), '')) AS supplier_quote,
            f.purchase_url,
            -- 采购备注以领星为准(pl.purchase_remark 优先),作图资料 f.purchase_notes 只做兜底 ——
            -- 与运营详情/美工组卡同口径(领星优先,2026-07-15);治「单品卡采购备注仍显示旧作图资料」。
            COALESCE(NULLIF(pl.purchase_remark, ''), NULLIF(f.purchase_notes, '')) AS purchase_notes,
            pl.purchase_remark AS purchase_remark,
            f.supplier_url1,
            f.amazon_ref1,
            f.amazon_ref2,
            f.amazon_ref3,
            COALESCE(m.competitor_asin, cv.competitor_asin, f.competitor_asin) AS competitor_asin,
            {main_image_expr} AS pl_pic_url,
            NULL AS fs_image_link,
            NULL AS fs_main_images,
            -- 完成图两列由 _fill_artwork_images_for_rows 二段查询补(性能修复,见该函数注释);
            -- fs_raw_fields(m.source_json 大 JSON)已删:router 美工组装从不读取,白走公网
            NULL AS fs_content_images,
            NULL AS fs_content_images_bed,
            COALESCE(t.image_uploaded_at, m.image_uploaded_at, t.completed_at) AS image_uploaded_at,
            t.revised_at AS revised_at,
            CASE WHEN {done_expr} THEN 1 ELSE 0 END AS artwork_done_state,
            CASE
              WHEN {_artwork_revision_pending_expr()} THEN '待出图'
              WHEN {done_expr} THEN '已完成'
              WHEN {stale_not_required_expr} THEN '无需作图'
              WHEN COALESCE(m.artwork_status, t.task_status) IN ('done', 'completed', '已完成', '已发送', 'assigned', 'pending', 'unconfirmed')
              THEN '待出图'
              ELSE COALESCE(m.artwork_status, t.task_status, '待出图')
            END AS image_status,
            cv.copy_status,
            COALESCE(t.source_record_id, m.fs_record_id, CONCAT('db:', t.sku)) AS record_id,
            COALESCE(t.completed_sets, m.image_completed_sets, 0) AS image_completed_sets,
            {_artwork_required_sets_sql()} AS artwork_required_sets,
            t.source_json AS artwork_source_json,
            COALESCE(t.task_status, m.artwork_status) AS task_status,
            {_artwork_outstanding_sets_sql()} AS artwork_remaining_sets,
            COALESCE(m.is_combo, 0) AS is_combo,
            MAX(t.artwork_note) AS artwork_note,
            MAX(t.image_language) AS image_language
        FROM {LISTING_ARTWORK_TASKS_TABLE} t
        LEFT JOIN {LISTING_PRODUCT_MASTER_TABLE} m
          ON m.sku = t.sku
        LEFT JOIN {PRODUCTS_TABLE} pl
          ON {_product_sku_join('pl.sku', 't.sku', 'm.lingxing_product_id')}
        LEFT JOIN {LISTING_COPY_VERSIONS_TABLE} cv
          ON cv.sku = t.sku AND cv.is_current = 1
        LEFT JOIN {FS_DATA_TABLE} f
          ON {FS_TASK_SKU_JOIN_EXPR}
        {where}
        GROUP BY t.sku
        -- 撞 4000 行帽时(admin 全美工视图)取最新任务且结果确定;无 ORDER BY 时
        -- LIMIT 子集由优化器随机决定,刷新间会漂移(2026-06-11 审计)
        ORDER BY MAX(t.id) DESC
        LIMIT 4000
    """

    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text(list_sql), params).mappings().all()]
        if len(rows) >= 4000:
            print("[artwork-skus] family grouping hit 4000-row safety cap, list may be truncated")

        
        groups = _build_artwork_sku_single_groups(rows)

        
        
        arrived = _arrived_skus(conn, [m_.get("sku") for g in groups for m_ in g["members"]])
        for g in groups:
            g["arrived"] = any(str(m_.get("sku") or "") in arrived for m_ in g["members"])
            
            
            import datetime as _p0dt
            _now = _p0dt.datetime.now()
            _tier = 3
            for m_ in g["members"]:
                _due = m_.get("due_at")
                if _due is not None and not isinstance(_due, _p0dt.datetime):
                    try:
                        _due = _p0dt.datetime.fromisoformat(str(_due))
                    except ValueError:
                        _due = None
                if _due is not None and _due < _now:
                    _tier = 0
                    break
                if (m_.get("priority") or "") == "urgent":
                    _tier = min(_tier, 1)
                elif _due is not None and _due < _now + _p0dt.timedelta(hours=48):
                    _tier = min(_tier, 2)
            g["sched_tier"] = _tier

        
        done_count = sum(1 for g in groups if g["fam_done"])
        pending_count = len(groups) - done_count

        
        if status_norm == "done":
            groups = [g for g in groups if g["fam_done"]]
        elif status_norm in ("pending", "assigned", "latest", "recent"):
            groups = [g for g in groups if not g["fam_done"]]

        
        
        def _arrived_priority(g):
            return 0 if (g.get("arrived") and not g["fam_done"]) else 1
        if sort_norm in ("oldest", "created_asc", "asc"):
            groups.sort(key=lambda g: (
                _arrived_priority(g),
                g.get("sched_tier", 3),
                0 if g.get("created_at") else 1,
                g.get("created_at") or 0,
                str(g["primary"].get("sku") or ""),
            ))
        else:
            groups.sort(key=lambda g: (
                _arrived_priority(g),
                g.get("sched_tier", 3),
                0 if g.get("created_at") else 1,
                -(g.get("created_at") or 0),
                str(g["primary"].get("sku") or ""),
            ))

        total = len(groups)
        page_groups = groups[offset:offset + page_size]

        
        page_member_rows = [m_ for g in page_groups for m_ in g["members"]]
        _fill_artwork_images_for_rows(conn, page_member_rows)

    items: List[Dict[str, Any]] = []
    for g in page_groups:
        primary = g["primary"]
        merged: List[str] = []
        for m_ in g["members"]:
            for u in (json.loads(m_.get("fs_content_images") or "[]") or []):
                if u not in merged:
                    merged.append(u)
        payload = json.dumps(merged, ensure_ascii=False) if merged else None
        
        family_members = [
            {
                "sku": m_.get("sku"),
                "productName": m_.get("fs_product_name") or m_.get("pl_product_name"),
                "fs_product_name": m_.get("fs_product_name"),
                "pl_product_name": m_.get("pl_product_name"),
                "developer": m_.get("developer"),
                "supplier_name": m_.get("supplier_name"),
                "supplier_quote": m_.get("supplier_quote"),
                "purchase_url": m_.get("purchase_url"),
                "purchase_notes": m_.get("purchase_notes"),
                "purchase_remark": m_.get("purchase_remark"),
                "supplier_url1": m_.get("supplier_url1"),
                "amazon_ref1": m_.get("amazon_ref1"),
                "amazon_ref2": m_.get("amazon_ref2"),
                "amazon_ref3": m_.get("amazon_ref3"),
                "competitor_asin": m_.get("competitor_asin"),
                "artwork_note": m_.get("artwork_note"),
                "artwork_source_json": m_.get("artwork_source_json"),
                "image_language": m_.get("image_language"),
                "artwork_required_sets": sets_num(m_.get("artwork_required_sets")),
                "task_status": m_.get("task_status"),
                "artwork_remaining_sets": m_.get("artwork_remaining_sets"),
                "image_completed_sets": float(m_.get("image_completed_sets") or 0),
                "artwork_done_state": int(m_.get("artwork_done_state") or 0),
                "requiredSets": sets_num(m_.get("artwork_required_sets")),
                "isDone": bool(int(m_.get("artwork_done_state") or 0)),
                "dueAt": str(m_.get("due_at")) if m_.get("due_at") else None,
                "priority": m_.get("priority") or None,
            }
            for m_ in g["members"]
        ]
        primary["fs_content_images"] = payload
        primary["fs_content_images_bed"] = payload
        primary["artwork_done_state"] = 1 if g["fam_done"] else 0
        if g["fam_revision_pending"]:
            primary["task_status"] = "revision_pending"
            primary["artwork_remaining_sets"] = g["fam_remaining"]
            primary["image_status"] = "待出图"
            primary["image_uploaded_at"] = g["uploaded_at"] or primary.get("image_uploaded_at")
        elif g["fam_done"]:
            primary["image_status"] = "已完成"
            primary["image_uploaded_at"] = g["uploaded_at"] or primary.get("image_uploaded_at")
        primary["artwork_required_sets"] = g["fam_required"]
        primary["image_completed_sets"] = g["fam_completed"]
        primary["family_sku_count"] = len(g["members"])
        primary["family_members"] = family_members
        primary["family_is_combo"] = 1 if g["fam_is_combo"] else 0
        primary["arrived"] = bool(g.get("arrived"))   
        primary["sched_tier"] = int(g.get("sched_tier", 3))   
        items.append(primary)

    visible_all_count = done_count + pending_count
    return {
        "items": items,
        "total": int(total),
        "page": page,
        "pageSize": page_size,
        "statusCounts": {
            "all": visible_all_count,
            "assigned": pending_count,
            "pending": pending_count,
            "done": done_count,
        },
    }


def fetch_shop_brands(engine: Engine, sid: Any) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    sql = """
        SELECT seller_brand AS brand, COUNT(*) AS cnt
        FROM listing
        WHERE sid = :sid AND seller_brand IS NOT NULL AND seller_brand <> ''
          AND (is_delete IS NULL OR is_delete <> '1')
        GROUP BY seller_brand
        ORDER BY cnt DESC
        LIMIT 20
    """
    with engine.connect() as conn:
        rows = conn.execute(text(sql), {"sid": str(sid)}).mappings().all()
    return [{"brand": r["brand"], "count": int(r["cnt"])} for r in rows]


def fetch_feishu_batch_by_skus(engine: Engine, skus: List[str]) -> Dict[str, Dict[str, Any]]:
    """批量取统一文案/作图数据,返回 {sku: row}。

    接口名沿用 `/feishu-batch` 仅为兼容旧前端;数据源已切到 listing_* 表。
    """
    if not skus:
        return {}
    placeholders = ",".join([f":s{i}" for i in range(len(skus))])
    params = {f"s{i}": v for i, v in enumerate(skus)}
    main_images_expr = _main_images_json_expr()
    
    
    artwork_done_expr = _artwork_done_full_expr("m.sku")
    sql = f"""
        SELECT
               m.sku,
               COALESCE(t.source_record_id, m.fs_record_id, CONCAT('db:', m.sku)) AS record_id,
               COALESCE(t.developer, m.developer, p.product_developer) AS developer,
               COALESCE(t.designer, m.designer) AS designer,
               COALESCE(m.product_name, p.product_name) AS product_name,
               {main_images_expr} AS main_images,
               NULL AS content_images,
               {_main_image_url_expr("m.sku")} AS image_link,
               COALESCE(p.cg_price, m.cg_price, m.purchase_cost) AS purchase_cost,
               COALESCE(m.cg_price, p.cg_price) AS unit_price,
               COALESCE(p.cg_price, m.cg_price, m.purchase_cost) AS unit_price_with_tax,
               COALESCE(m.final_title, cv.title) AS final_title,
               COALESCE(m.final_bullets, cv.bullets) AS final_bullets,
               COALESCE(m.final_description, cv.description) AS final_description,
               COALESCE(m.search_terms, cv.keywords) AS final_keywords,
               COALESCE(m.search_terms, cv.keywords) AS search_terms,
               cv.copy_status,
               CASE
                 WHEN {_artwork_revision_pending_expr()} THEN '待出图'
                 WHEN {artwork_done_expr} THEN '已完成'
                 WHEN COALESCE(m.artwork_status, t.task_status) IN ('done', 'completed', '已完成', '已发送', 'assigned', 'pending', 'unconfirmed')
                 THEN '待出图'
                 ELSE COALESCE(m.artwork_status, t.task_status)
               END AS image_status,
               COALESCE(t.task_status, m.artwork_status) AS task_status,
               {_artwork_outstanding_sets_sql()} AS artwork_remaining_sets,
               m.listing_status AS upload_store_status,
               m.source_synced_at AS synced_at,
               COALESCE(cv.updated_at, t.updated_at, m.updated_at) AS updated_at
        FROM {LISTING_PRODUCT_MASTER_TABLE} m
        LEFT JOIN {PRODUCTS_TABLE} p ON {MASTER_PRODUCT_SKU_JOIN_EXPR}
        LEFT JOIN {LISTING_COPY_VERSIONS_TABLE} cv
          ON {COPY_MASTER_SKU_JOIN_EXPR} AND cv.is_current = 1 AND cv.source_type <> 'manual'
        LEFT JOIN {LISTING_ARTWORK_TASKS_TABLE} t ON {TASK_MASTER_SKU_JOIN_EXPR}
        WHERE m.sku IN ({placeholders})
    """
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(text(sql), params).mappings().all()]
        _fill_artwork_images_for_rows(conn, rows, target_keys=("content_images",))
    return {r["sku"]: r for r in rows if r.get("sku")}




def ping_mysql(engine: Engine) -> bool:
    """探活 mwkj 连接"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
