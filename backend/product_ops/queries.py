"""product_ops 查询层 — listing_product_master 列表 + 作图状态 enrich(全只读)。

数据源对齐 Listing app 的统一产品主表。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import bindparam, text

logger = logging.getLogger("product_ops")


ORDER_BY_WHITELIST: Dict[str, str] = {
    "update_time": (
        "COALESCE(m.source_product_update_time, "
        "UNIX_TIMESTAMP(m.updated_at), UNIX_TIMESTAMP(m.created_at), 0)"
    ),
    "create_time": "UNIX_TIMESTAMP(m.created_at)",
    "sku": "m.sku",
}

MAX_PAGE_SIZE = 200
ARTWORK_FILTER_SKU_CAP = 50000



DeveloperScope = Optional[object]


def _scope_names(developer_scope: DeveloperScope) -> List[str]:
    """developer_scope(str 或 list)→ 干净的姓名列表(去空去重保序)。"""
    raw = [developer_scope] if isinstance(developer_scope, str) else list(developer_scope or [])
    out: List[str] = []
    for x in raw:
        s = str(x or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def _scope_clause(clauses: List[str], params: Dict[str, Any], developer_scope: DeveloperScope) -> None:
    """把 developer scope 追加成 WHERE 条件。

    多值时展开成 `IN (:dev_scope_0, :dev_scope_1, ...)` 逐个绑定,**不用** expanding
    bindparam —— 那要求每个调用点都记得 `.bindparams(...)`,漏一个就是运行时报错;
    这里生成的 SQL 自带参数名,任何调用点原样 execute 都对。
    """
    names = _scope_names(developer_scope)
    if not names:
        return
    if len(names) == 1:
        clauses.append("m.developer = :dev_scope")
        params["dev_scope"] = names[0]
        return
    keys = []
    for i, n in enumerate(names):
        k = f"dev_scope_{i}"
        keys.append(f":{k}")
        params[k] = n
    clauses.append(f"m.developer IN ({', '.join(keys)})")


def _build_filters(
    *,
    developer_scope: Optional[str],
    developer_choice: Optional[str],
    keyword: Optional[str],
    brand: Optional[str],
    category: Optional[str],
    open_status: Optional[int],
    created_from: str = "",
    created_to: str = "",
    sku_filter: Optional[List[str]],
    sku_filter_exclude: bool,
) -> Tuple[str, Dict[str, Any]]:
    from listing.services.product_identity import visible_sql

    clauses: List[str] = [visible_sql()]
    params: Dict[str, Any] = {}

    if developer_scope:  
        _scope_clause(clauses, params, developer_scope)
    elif developer_choice:  
        clauses.append("m.developer = :dev_choice")
        params["dev_choice"] = developer_choice
    if keyword:
        clauses.append(
            "(m.sku LIKE :kw OR m.product_name LIKE :kw OR m.spu LIKE :kw)"
        )
        params["kw"] = f"%{keyword}%"
    if brand:
        clauses.append("m.brand_name = :brand")
        params["brand"] = brand
    if category:
        clauses.append("m.category_name = :category")
        params["category"] = category
    if open_status is not None:
        clauses.append("m.open_status = :open_status")
        params["open_status"] = open_status
    
    if created_from:
        clauses.append("UNIX_TIMESTAMP(m.created_at) >= UNIX_TIMESTAMP(:created_from)")
        params["created_from"] = created_from
    if created_to:
        clauses.append(
            "UNIX_TIMESTAMP(m.created_at) < UNIX_TIMESTAMP(DATE_ADD(:created_to, INTERVAL 1 DAY))"
        )
        params["created_to"] = created_to
    if sku_filter is not None:
        
        if not sku_filter:
            clauses.append("1=1" if sku_filter_exclude else "1=0")
        else:
            clauses.append("m.sku NOT IN :skus" if sku_filter_exclude else "m.sku IN :skus")
            params["skus"] = sku_filter

    return (" AND " + " AND ".join(clauses) if clauses else ""), params


def query_products(
    conn,
    *,
    developer_scope: Optional[str],
    developer_choice: Optional[str] = None,
    keyword: Optional[str] = None,
    brand: Optional[str] = None,
    category: Optional[str] = None,
    open_status: Optional[int] = None,
    created_from: str = "",
    created_to: str = "",
    sku_filter: Optional[List[str]] = None,
    sku_filter_exclude: bool = False,
    page: int = 1,
    size: int = 50,
    order_by: str = "create_time",
    order_desc: bool = True,
) -> Tuple[List[Dict[str, Any]], int]:
    """分页查 listing_product_master,返回 (rows, total)。"""
    order_col = ORDER_BY_WHITELIST.get(order_by, ORDER_BY_WHITELIST["create_time"])
    direction = "DESC" if order_desc else "ASC"
    size = max(1, min(size, MAX_PAGE_SIZE))
    page = max(1, page)

    where, params = _build_filters(
        developer_scope=developer_scope,
        developer_choice=developer_choice,
        keyword=(keyword or "").strip() or None,
        brand=brand,
        category=category,
        open_status=open_status,
        created_from=created_from,
        created_to=created_to,
        sku_filter=sku_filter,
        sku_filter_exclude=sku_filter_exclude,
    )

    sql = f"""
        SELECT
            m.sku,
            m.spu,
            m.product_name,
            m.main_image_url AS pic_url,
            m.brand_name,
            m.category_name,
            COALESCE(m.cg_price, m.purchase_cost) AS cg_price,
            m.developer AS product_developer,
            m.open_status,
            m.product_status_text AS status_text,
            m.supplier_name,
            m.is_combo,
            m.sku_list,
            UNIX_TIMESTAMP(m.created_at) AS create_time,
            COALESCE(m.source_product_update_time, UNIX_TIMESTAMP(m.updated_at), UNIX_TIMESTAMP(m.created_at), 0) AS update_time,
            COUNT(*) OVER() AS _total,
            SUM(CASE WHEN m.created_at >= CURDATE() THEN 1 ELSE 0 END) OVER() AS _new_today
        FROM listing_product_master m
        WHERE m.sku IS NOT NULL AND m.sku <> ''
          {where}
        ORDER BY ({order_col}) IS NULL ASC, {order_col} {direction}, m.sku
        LIMIT :limit OFFSET :offset
    """
    stmt = text(sql)
    if "skus" in params:
        stmt = stmt.bindparams(bindparam("skus", expanding=True))
    rows = conn.execute(
        stmt, {**params, "limit": size, "offset": (page - 1) * size}
    ).mappings().all()

    total = int(rows[0]["_total"]) if rows else 0
    out_rows = [dict(r) for r in rows]
    _enrich_list_extras(conn, out_rows)
    return out_rows, total


def _enrich_list_extras(conn, rows: List[Dict[str, Any]]) -> None:
    """给产品列表行补 已上架店铺 + 同款变体徽章(全复用 listing 现成口径;失败降级不阻断列表)。

    - listed_shops:复用 listing._fill_lingxing_listings(领星 listing 同步表,local_sku IN 绑参,
      不与 master.sku 跨表 join → 无 collation 风险);表缺失/不可用时降级为空列表。
    - variant:复用 listing.services.artwork_dashboard.build_product_variant_badges(页内分组,
      口径对齐 products.html;家族 ≥2 个成员同页才标变体)。
    - in_mysql / has_feishu:来源徽章 —— 本页 SKU 是否在 productList(MySQL)/ fs_data(文案库)有行。
    惰性导入避免环依赖(沿用本模块 parse_combo_sku_list 的处理)。
    """
    if not rows:
        return
    try:
        from listing.queries import _fill_lingxing_listings
        _fill_lingxing_listings(conn, rows)
    except Exception as e:  
        logger.warning("listed_shops enrich 降级: %s", e)
        for r in rows:
            r.setdefault("listed_shops", [])
    try:
        from listing.services.artwork_dashboard import build_product_variant_badges
        badges = build_product_variant_badges(rows)
        for r in rows:
            r["variant"] = badges.get(r.get("sku"))
    except Exception as e:
        logger.warning("variant badge enrich 降级: %s", e)
        for r in rows:
            r.setdefault("variant", None)
    
    
    
    try:
        skus = [r["sku"] for r in rows if r.get("sku")]
        if skus:
            stmt = text(
                """
                SELECT m.sku AS sku,
                       MAX(CASE WHEN p.sku IS NOT NULL THEN 1 ELSE 0 END) AS in_mysql,
                       MAX(CASE WHEN f.sku IS NOT NULL THEN 1 ELSE 0 END) AS has_feishu
                FROM listing_product_master m
                LEFT JOIN productList p ON p.sku = m.sku COLLATE utf8mb4_0900_ai_ci
                LEFT JOIN fs_data f ON f.sku = m.sku COLLATE utf8mb4_general_ci
                WHERE m.sku IN :skus
                GROUP BY m.sku
                """
            ).bindparams(bindparam("skus", expanding=True))
            prov = {r["sku"]: r for r in conn.execute(stmt, {"skus": skus}).mappings()}
            for r in rows:
                pr = prov.get(r.get("sku"))
                r["in_mysql"] = bool(pr["in_mysql"]) if pr else False
                r["has_feishu"] = bool(pr["has_feishu"]) if pr else False
    except Exception as e:
        logger.warning("source provenance enrich 降级: %s", e)
        for r in rows:
            r.setdefault("in_mysql", False)
            r.setdefault("has_feishu", False)


def query_options(conn, *, include_developers: bool, developer_scope: Optional[str]) -> Dict[str, Any]:
    """筛选下拉项 + 数据新鲜度。非 admin 按本人 scope 收窄选项。"""
    scope_clause = ""
    params: Dict[str, Any] = {}
    if developer_scope:
        _c: List[str] = []
        _scope_clause(_c, params, developer_scope)
        if _c:
            scope_clause = " AND " + _c[0]

    def _distinct(col: str) -> List[str]:
        sql = f"""
            SELECT DISTINCT {col} FROM listing_product_master m
            WHERE {col} IS NOT NULL AND {col} <> ''{scope_clause}
            ORDER BY 1 LIMIT 2000
        """
        return [r[0] for r in conn.execute(text(sql), params).fetchall()]

    out: Dict[str, Any] = {
        "brands": _distinct("m.brand_name"),
        "categories": _distinct("m.category_name"),
        "developers": _distinct("m.developer") if include_developers else [],
    }
    as_of = conn.execute(
        text(
            """
            SELECT UNIX_TIMESTAMP(MAX(COALESCE(source_synced_at, updated_at, created_at)))
            FROM listing_product_master
            """
        )
    ).scalar()
    out["dataAsOf"] = int(as_of) if as_of else None
    return out


def query_product_by_sku(
    conn,
    *,
    sku: str,
    developer_scope: Optional[str],
) -> Optional[Dict[str, Any]]:
    """按 SKU 查一行 listing 产品,非 admin 传 developer_scope 做可见性校验。"""
    where, params = _build_filters(
        developer_scope=developer_scope,
        developer_choice=None,
        keyword=None,
        brand=None,
        category=None,
        open_status=None,
        sku_filter=[sku],
        sku_filter_exclude=False,
    )
    sql = f"""
        SELECT
            m.sku,
            m.spu,
            m.product_name,
            m.main_image_url AS pic_url,
            m.brand_name,
            m.category_name,
            COALESCE(m.cg_price, m.purchase_cost) AS cg_price,
            m.developer AS product_developer,
            m.open_status,
            m.product_status_text AS status_text,
            m.is_combo,
            m.sku_list,
            UNIX_TIMESTAMP(m.created_at) AS create_time,
            COALESCE(m.source_product_update_time, UNIX_TIMESTAMP(m.updated_at), UNIX_TIMESTAMP(m.created_at), 0) AS update_time
        FROM listing_product_master m
        WHERE m.sku IS NOT NULL AND m.sku <> ''
          {where}
        LIMIT 1
    """
    stmt = text(sql)
    if "skus" in params:
        stmt = stmt.bindparams(bindparam("skus", expanding=True))
    row = conn.execute(stmt, params).mappings().first()
    return dict(row) if row else None


def query_visible_skus(
    conn,
    skus: List[str],
    *,
    developer_scope: Optional[str],
) -> set:
    """返回 skus 中 developer_scope 名下(可见)的子集 —— 给 /ai/states 做开发人行级过滤。

    developer_scope=None(admin)→ 原样返回(全可见);否则一次批量查 listing_product_master
    的 developer 过滤,返回命中的 sku 集合。skus 上限由调用方控制(≤200)。
    """
    if not skus:
        return set()
    if developer_scope is None:
        return set(skus)
    where, params = _build_filters(
        developer_scope=developer_scope,
        developer_choice=None,
        keyword=None,
        brand=None,
        category=None,
        open_status=None,
        sku_filter=list(skus),
        sku_filter_exclude=False,
    )
    sql = f"""
        SELECT m.sku
        FROM listing_product_master m
        WHERE m.sku IS NOT NULL AND m.sku <> ''
          {where}
    """
    stmt = text(sql)
    if "skus" in params:
        stmt = stmt.bindparams(bindparam("skus", expanding=True))
    return {r["sku"] for r in conn.execute(stmt, params).mappings().all()}


def query_ai_scan_products(conn) -> List[Dict[str, Any]]:
    """AI 自动扫描用的轻量全量 SKU 列表。"""
    sql = """
        SELECT
            m.sku,
            m.product_name,
            m.main_image_url AS pic_url,
            m.developer AS product_developer,
            m.is_combo,
            m.sku_list,
            COALESCE(m.source_product_update_time, UNIX_TIMESTAMP(m.updated_at), UNIX_TIMESTAMP(m.created_at), 0) AS update_time,
            UNIX_TIMESTAMP(m.created_at) AS create_time,
            m.package_length AS cg_package_length,
            m.package_width AS cg_package_width,
            m.package_height AS cg_package_height,
            m.gross_weight AS cg_product_gross_weight
        FROM listing_product_master m
        WHERE m.sku IS NOT NULL AND m.sku <> ''
        ORDER BY create_time IS NULL ASC, create_time DESC, update_time DESC, m.sku
    """
    return [dict(r) for r in conn.execute(text(sql)).mappings().all()]


def collect_combo_children(products: List[Dict[str, Any]]) -> set:
    """从全量产品行(需含 is_combo + sku_list)汇出全部组合子件 SKU 集合。

    用组合父声明的 sku_list 作权威来源(不用 -N 后缀启发式,避免误伤正常 SKU)。
    """
    from listing.queries import parse_combo_sku_list  

    children: set = set()
    for r in products:
        if int(r.get("is_combo") or 0) != 1:
            continue
        for child in parse_combo_sku_list(r.get("sku_list")):
            c = (child or "").strip()
            if c:
                children.add(c)
    return children


def get_combo_children_detail(conn, child_skus: List[str]) -> List[Dict[str, Any]]:
    """按子件 SKU 批量取明细(品名 + 主图),保留传入顺序;查不到的给占位(无图)。

    用于审图台聚合展示子件,以及组合出图时把子件主图作参考图喂入。
    """
    skus = [s.strip() for s in (child_skus or []) if s and s.strip()]
    if not skus:
        return []
    stmt = text(
        """
        SELECT m.sku AS sku, m.product_name AS product_name, m.main_image_url AS pic_url
        FROM listing_product_master m
        WHERE m.sku IN :skus
        """
    ).bindparams(bindparam("skus", expanding=True))
    by_sku = {r["sku"]: dict(r) for r in conn.execute(stmt, {"skus": skus}).mappings().all()}
    out: List[Dict[str, Any]] = []
    for s in skus:
        row = by_sku.get(s) or {}
        out.append(
            {
                "sku": s,
                "productName": row.get("product_name") or "",
                "picUrl": row.get("pic_url") or "",
            }
        )
    return out


_MWKJ_INPUT_SQL = text("""
    SELECT
        src.sku,
        COALESCE(p.product_name, m.product_name) AS product_name,
        COALESCE(p.pic_url, m.main_image_url) AS pic_url,
        COALESCE(p.cg_package_length, m.package_length) AS cg_package_length,
        COALESCE(p.cg_package_width, m.package_width) AS cg_package_width,
        COALESCE(p.cg_package_height, m.package_height) AS cg_package_height,
        COALESCE(p.cg_product_gross_weight, m.gross_weight) AS cg_product_gross_weight,
        f.amazon_ref1 AS fs_amazon_ref1,
        f.amazon_ref2 AS fs_amazon_ref2,
        f.amazon_ref3 AS fs_amazon_ref3,
        COALESCE(m.competitor_asin, cv.competitor_asin, f.competitor_asin) AS fs_competitor_asin
    -- SKU 跨表 join 的 collation 兼容写法(2026-06-22 listing 表 unicode_ci→0900_ai_ci 迁移):
    -- src 统一对齐 productList 的 0900_ai_ci;对迁移中的统一表(m/cv)把显式 COLLATE 放在
    -- src 一侧(EXPLICIT 覆盖 IMPLICIT 列排序规则,m/cv.sku 保持裸列以便转换后走索引),
    -- 对 fs_data(始终 general_ci)显式 COLLATE 到 general。转换前(unicode)后(0900)都不报 1267。
    FROM (
        SELECT sku COLLATE utf8mb4_0900_ai_ci AS sku FROM productList WHERE sku IN :skus
        UNION
        SELECT sku COLLATE utf8mb4_0900_ai_ci AS sku FROM listing_product_master WHERE sku IN :skus
        UNION
        SELECT sku COLLATE utf8mb4_0900_ai_ci AS sku FROM fs_data WHERE sku IN :skus
    ) src
    LEFT JOIN productList p ON p.sku = src.sku
    LEFT JOIN listing_product_master m ON m.sku = src.sku COLLATE utf8mb4_0900_ai_ci
    LEFT JOIN listing_copy_versions cv ON cv.sku = src.sku COLLATE utf8mb4_0900_ai_ci AND cv.is_current = 1
    LEFT JOIN fs_data f ON f.sku = src.sku COLLATE utf8mb4_general_ci
""").bindparams(bindparam("skus", expanding=True))


def query_mwkj_ai_inputs(mwkj_engine, skus: List[str]) -> Dict[str, Dict[str, Any]]:
    """批量补 AI 自动生成所需输入字段(productList + 少量 listing 兼容字段)。"""
    if not skus:
        return {}
    with mwkj_engine.connect() as conn:
        rows = conn.execute(_MWKJ_INPUT_SQL, {"skus": skus}).mappings().all()
    return {r["sku"]: dict(r) for r in rows}






def enrich_artwork(mwkj_engine, skus: List[str]) -> Optional[Dict[str, Dict[str, Any]]]:
    """按页级 sku 列表(≤200)查作图状态(含美工真人出图完成判定 artwork_done)。

    返回 None 表示 mwkj 查询失败(页面降级);{} 表示查询成功但
    本页 sku 都不在 listing 主表(正常业态,前端按行显示「未入 listing 库」)。
    COALESCE 口径对齐 backend/listing/queries.py(task 优先,master 兜底);artwork_done
    复用 listing 的 `_artwork_done_state_expr`(上传/完成时间、task_status∈done集、图床有成功
    美工图),与 products.html「出图状态」口径一致。
    """
    if not skus:
        return {}
    try:
        
        from listing.queries import _artwork_done_state_expr
        stmt = text(f"""
            SELECT m.sku,
                   COALESCE(t.artwork_required, m.artwork_required)        AS artwork_required,
                   COALESCE(t.required_sets,  m.artwork_required_sets, 1)  AS required_sets,
                   COALESCE(t.completed_sets, m.image_completed_sets, 0)   AS completed_sets,
                   COALESCE(m.artwork_status, t.task_status)               AS artwork_status,
                   COALESCE(t.designer,  m.designer)                       AS designer,
                   COALESCE(t.developer, m.developer)                      AS listing_developer,
                   t.artwork_note                                          AS artwork_note,
                   ({_artwork_done_state_expr()})                          AS artwork_done
            FROM listing_product_master m
            LEFT JOIN listing_artwork_tasks t ON t.sku = m.sku
            WHERE m.sku IN :skus
        """).bindparams(bindparam("skus", expanding=True))
        with mwkj_engine.connect() as conn:
            rows = conn.execute(stmt, {"skus": skus}).mappings().all()
        return {
            r["sku"]: {
                "artworkRequired": (
                    int(r["artwork_required"]) if r["artwork_required"] is not None else None
                ),
                "requiredSets": int(r["required_sets"] or 1),
                "completedSets": int(r["completed_sets"] or 0),
                "artworkStatus": r["artwork_status"],
                "designer": r["designer"],
                "listingDeveloper": r["listing_developer"],
                "artworkNote": r["artwork_note"],
                "artworkDone": bool(r["artwork_done"]),
            }
            for r in rows
        }
    except Exception as e:
        logger.warning("enrich_artwork 降级(mwkj 不可用?): %s", e)
        return None


def query_artwork_request_skus(mwkj_engine, since: str) -> List[str]:
    """See the collaboration README for environment and data scope."""
    sql = text(
        """
        SELECT m.sku
        FROM listing_product_master m
        LEFT JOIN listing_artwork_tasks t ON t.sku = m.sku
        WHERE COALESCE(t.artwork_required, m.artwork_required) = 1
          AND t.confirmed_at >= :since
        """
    )
    with mwkj_engine.connect() as conn:
        return [str(row[0]) for row in conn.execute(sql, {"since": since}) if row[0]]


def query_artwork_requested_before(
    mwkj_engine, before: str, skus: List[str]
) -> List[str]:
    """See the collaboration README for environment and data scope."""
    clean = [s for s in {str(x).strip() for x in (skus or [])} if s]
    if not clean or not str(before or "").strip():
        return []
    sql = text(
        """
        SELECT m.sku
        FROM listing_product_master m
        LEFT JOIN listing_artwork_tasks t ON t.sku = m.sku
        WHERE m.sku IN :skus
          AND COALESCE(t.artwork_required, m.artwork_required) = 1
          AND t.confirmed_at < :before
        """
    ).bindparams(bindparam("skus", expanding=True))
    with mwkj_engine.connect() as conn:
        return [str(row[0]) for row in conn.execute(sql, {"skus": clean, "before": before}) if row[0]]


def query_artwork_filter_skus(mwkj_engine, status: str) -> Tuple[List[str], bool]:
    """作图状态筛选 → (sku 集合, exclude 标志)。

    required / not_required → 命中集合(include);
    unset → 已标记(0/1)的并集(exclude,天然覆盖 master 无行的 sku)。
    mwkj 不可用时异常上抛(端点转 503,不静默退化成全量)。
    """
    if status == "unset":
        cond, exclude = "COALESCE(t.artwork_required, m.artwork_required) IN (0, 1)", True
    elif status == "required":
        cond, exclude = "COALESCE(t.artwork_required, m.artwork_required) = 1", False
    elif status == "not_required":
        cond, exclude = "COALESCE(t.artwork_required, m.artwork_required) = 0", False
    else:
        raise ValueError(f"未知作图状态筛选: {status}")

    sql = f"""
        SELECT m.sku
        FROM listing_product_master m
        LEFT JOIN listing_artwork_tasks t ON t.sku = m.sku
        WHERE {cond}
    """
    with mwkj_engine.connect() as conn:
        skus = [r[0] for r in conn.execute(text(sql)).fetchall()]
    if len(skus) > ARTWORK_FILTER_SKU_CAP:
        raise ValueError("作图状态筛选命中数据量过大,请先缩小范围(品牌/关键词)")
    return skus, exclude


def query_artwork_state_filter_skus(mwkj_engine, state: str) -> Tuple[List[str], bool]:
    """美工真人「出图状态」筛选 → (sku 集合, exclude=False);口径对齐 products.html。

    state ∈ done(已出图)/ in_progress(待出图·已分配美工)/ to_assign(待分配)。
    复用 listing 的 `_artwork_done_state_expr` + `_product_artwork_state_condition`
    (依赖下方 m / t 别名),保证与 listing app 同一判定。
    mwkj 不可用时异常上抛(端点转 503,不静默退化成全量)。
    """
    from listing.queries import _artwork_done_state_expr, _product_artwork_state_condition
    cond = _product_artwork_state_condition(state, _artwork_done_state_expr())
    if cond is None:
        raise ValueError(f"未知出图状态筛选: {state}")
    sql = f"""
        SELECT m.sku
        FROM listing_product_master m
        LEFT JOIN listing_artwork_tasks t ON t.sku = m.sku
        WHERE {cond}
    """
    with mwkj_engine.connect() as conn:
        skus = [r[0] for r in conn.execute(text(sql)).fetchall()]
    if len(skus) > ARTWORK_FILTER_SKU_CAP:
        raise ValueError("出图状态筛选命中数据量过大,请先缩小范围(品牌/关键词)")
    return skus, False


def query_listing_state_filter_skus(mwkj_engine) -> List[str]:
    """有 listing 的 SKU 集合 —— 领星 Amazon 刊登同步表 `listing`(local_sku 有未删行)。

    返回 has_listing 的 sku 列表;调用方据此构造 有/无 listing 约束(stage 的"完成"总开关)。
    只 SELECT local_sku、不与 master 跨表 join → 无 collation 风险。mwkj 不可用时异常上抛。
    """
    from listing.constants import LINGXING_LISTING_TABLE
    sql = f"""
        SELECT DISTINCT local_sku
        FROM {LINGXING_LISTING_TABLE}
        WHERE local_sku IS NOT NULL AND local_sku <> ''
          AND (is_delete IS NULL OR is_delete IN ('0', ''))
    """
    with mwkj_engine.connect() as conn:
        return [r[0] for r in conn.execute(text(sql)).fetchall() if r[0]]


def probe_mwkj(mwkj_engine) -> bool:
    """探活:作图筛选/编辑是否可用。"""
    try:
        with mwkj_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
