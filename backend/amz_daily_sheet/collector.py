"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text

from .models import AmzDailySheetShop, AmzDailySheetSnapshot
from .service import get_business_engine, load_operator_folders, resolve_folder

logger = logging.getLogger(__name__)

STATUS_OK = "ok"
STATUS_FAILED = "failed"


_GRADE_RANK = {"S": 5, "A": 4, "B": 3, "C": 2, "D": 1}


def yesterday(today: Optional[date] = None) -> date:
    """统计日期 = 昨天。影刀是 `datetime.add(decrease 1 day)`,同一个意思。"""
    return (today or date.today()) - timedelta(days=1)


def _grade_rank(value: Any) -> int:
    if not value:
        return 0
    return _GRADE_RANK.get(str(value).strip().upper(), 0)


def _as_date(value: Any) -> Optional[date]:
    """驱动不同,DATE 列可能回 date 也可能回 'YYYY-MM-DD' 字符串。函数签名说返回 date,就返回 date。"""
    if value is None or isinstance(value, date):
        return value if not isinstance(value, datetime) else value.date()
    return date.fromisoformat(str(value)[:10])


def warehouse_prefix(shop_name: str) -> str:
    """`DEMO-2E96-UK` → `A89`。"""
    return str(shop_name or "").strip().split("-")[0]







_STANDALONE_SITES = ("UK", "AU", "CA")


def fba_warehouse_clause(shop_name: str) -> Tuple[str, Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    shop = str(shop_name or "").strip()
    prefix = warehouse_prefix(shop)
    suffix = shop.split("-")[-1].upper() if "-" in shop else ""
    if suffix in _STANDALONE_SITES:
        return "Warehouse LIKE :wh", {"wh": f"{shop}%"}
    return (
        "Warehouse LIKE :wh AND Warehouse NOT LIKE :wh_not_uk",
        {"wh": f"{prefix}%", "wh_not_uk": f"{prefix}-UK%"},
    )




SCOPE_SELF = "self"
SCOPE_PAN_EU = "pan_eu"


def sales_shop_clause(shop_name: str, scope: str) -> Tuple[str, Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    if scope == SCOPE_PAN_EU:
        prefix = warehouse_prefix(shop_name)
        return (
            "shop_name LIKE :shop_like AND shop_name <> :shop_uk",
            {"shop_like": f"{prefix}-%", "shop_uk": f"{prefix}-UK"},
        )
    return "shop_name = :shop", {"shop": shop_name}


def fetch_sales(
    conn, shop_name: str, stat_date: date, scope: str = SCOPE_SELF
) -> Dict[str, int]:
    """某店铺某天每个 ASIN 的销量。`Sales` 是件数(与 `Order_volume` 一致),`Revenue` 才是金额。

    店铺范围见 `sales_shop_clause`。
    """
    clause, params = sales_shop_clause(shop_name, scope)
    rows = conn.execute(
        text(
            "SELECT ASIN, SUM(Sales) AS total_sales FROM sale_all "
            "WHERE order_time = :d AND __SHOP__ "
            "  AND ASIN IS NOT NULL AND ASIN <> '' "
            "GROUP BY ASIN".replace("__SHOP__", clause)
        ),
        {"d": stat_date, **params},
    ).mappings()
    return {
        row["ASIN"]: int(row["total_sales"]) if row["total_sales"] is not None else 0
        for row in rows
    }


def _msku_exact(conn) -> str:
    """See the collaboration README for environment and data scope."""
    name = getattr(getattr(conn, "dialect", None), "name", "")
    return "COLLATE utf8mb4_0900_bin" if name == "mysql" else "COLLATE BINARY"


def fetch_fba(conn, shop_name: str, *, shop_sids: Optional[Iterable[str]] = None) -> Dict[str, List[int]]:
    """See the collaboration README for environment and data scope."""
    clause, params = fba_warehouse_clause(shop_name)
    if shop_sids is not None:
        scoped_sids = [str(value) for value in shop_sids]
        if not scoped_sids:
            return {}
        clause += " AND sid IN :fba_sids"
        params["fba_sids"] = scoped_sids
    exact = _msku_exact(conn)
    query = text(
            """
            SELECT MSKU __EXACT__ AS MSKU,
                   SUM(CAST(NULLIF(FBA_Available, '') AS DECIMAL(10,2)))          AS fba_stock,
                   SUM(CAST(NULLIF(Pending_Transfer, '') AS DECIMAL(10,2))
                     + CAST(NULLIF(In_Transfer, '') AS DECIMAL(10,2))
                     + CAST(NULLIF(Pending_Shipment, '') AS DECIMAL(10,2)))       AS reserved,
                   SUM(CAST(NULLIF(Planned_Stock_In, '') AS DECIMAL(10,2))
                     + CAST(NULLIF(In_Transit_Standard, '') AS DECIMAL(10,2))
                     + CAST(NULLIF(In_Stocking, '') AS DECIMAL(10,2)))            AS in_transit
            FROM fba
            WHERE __WAREHOUSE__
              AND MSKU IS NOT NULL AND MSKU <> ''
            GROUP BY MSKU __EXACT__
            """.replace("__WAREHOUSE__", clause).replace("__EXACT__", exact)
        )
    if shop_sids is not None:
        query = query.bindparams(bindparam("fba_sids", expanding=True))
    rows = conn.execute(query, params).mappings()
    return {
        row["MSKU"]: [
            int(row["fba_stock"] or 0),
            int(row["reserved"] or 0),
            int(row["in_transit"] or 0),
        ]
        for row in rows
    }


def fetch_grades(
    conn, shop_name: str, today: Optional[date] = None
) -> Tuple[Dict[str, List[Any]], Optional[date]]:
    """档位 + 毛利率,返回 ({asin: [档位, "25.50%"]}, 实际用的快照日期)。

    当天没快照就回退到该店铺最近一天 —— 回退了要让调用方知道用的是哪天的,所以日期一起返回。
    同一 ASIN 多条时:档位取**低**的,毛利率**独立**取低的(不是取同一行的两个值)。照搬影刀。
    """
    today = today or date.today()

    used_date = _as_date(
        conn.execute(
            text(
                "SELECT MAX(snapshot_date) FROM puhuo_listing_grade_snapshot "
                "WHERE shop_name = :shop AND snapshot_date <= :today"
            ),
            {"shop": shop_name, "today": today},
        ).scalar()
    )
    if used_date is None:
        return {}, None

    rows = conn.execute(
        text(
            "SELECT asin, grade, gross_margin_pct FROM puhuo_listing_grade_snapshot "
            "WHERE shop_name = :shop AND snapshot_date = :d "
            "  AND asin IS NOT NULL AND asin <> ''"
        ),
        {"shop": shop_name, "d": used_date},
    ).mappings()

    result: Dict[str, List[Any]] = {}
    for row in rows:
        asin, grade = row["asin"], row["grade"]
        
        margin = float(row["gross_margin_pct"] or 0) * 100
        if asin not in result:
            result[asin] = [grade, margin]
            continue
        old_grade, old_margin = result[asin]
        if _grade_rank(grade) < _grade_rank(old_grade):
            result[asin][0] = grade
        if margin < old_margin:
            result[asin][1] = margin

    for asin in result:
        result[asin][1] = f"{result[asin][1]:.2f}%"
    return result, used_date


def fetch_local_stock(
    conn, skus: Sequence[str], wid: str, *, shop_name: str
) -> Dict[str, List[str]]:
    """本地仓可用量 + 采购中:同仓库、同 SKU 的本店专属量与公共量之和。

    cangku.seller_id 对应 amz_shop_list.sid；0、空串、NULL 表示未分配店铺。
    不计入其他店的专属数量，同一归属有多条记录时求和，不再由最后一条覆盖。
    采购中仍为 product_qc_num + quantity_receive + expect_valid_num + expect_pending_num。
    查不到的 SKU 返回 ["0", "0"]；这份数据按表内 SKU 现查，不进每日快照。
    """
    wanted = [str(s).strip() for s in skus if str(s or "").strip()]
    if not wanted:
        return {}

    sids = conn.execute(
        text("SELECT DISTINCT sid FROM amz_shop_list WHERE Shop_Name = :shop"),
        {"shop": str(shop_name or "").strip()},
    ).scalars().all()
    if len(sids) != 1 or not sids[0]:
        raise ValueError(f"无法确定「{shop_name}」的唯一店铺ID，未获取本地仓库存")

    result: Dict[str, List[str]] = {sku: ["0", "0"] for sku in wanted}
    
    exact = _msku_exact(conn)
    stmt = text(
        """
        SELECT sku __EXACT__ AS sku,
               SUM(COALESCE(CAST(NULLIF(product_valid_num, '') AS DECIMAL(18,2)), 0))
                   AS product_valid_num,
               SUM(COALESCE(CAST(NULLIF(product_qc_num, '') AS DECIMAL(18,2)), 0)
                 + COALESCE(CAST(NULLIF(quantity_receive, '') AS DECIMAL(18,2)), 0)
                 + COALESCE(CAST(NULLIF(expect_valid_num, '') AS DECIMAL(18,2)), 0)
                 + COALESCE(CAST(NULLIF(expect_pending_num, '') AS DECIMAL(18,2)), 0))
                   AS total_pending_num
        FROM cangku
        WHERE wid = :wid AND sku IN :skus
          AND (seller_id = :sid OR seller_id = '0' OR seller_id = '' OR seller_id IS NULL)
        GROUP BY sku __EXACT__
        """.replace("__EXACT__", exact)
    ).bindparams(bindparam("skus", expanding=True))

    params = {"wid": str(wid), "skus": wanted, "sid": str(sids[0])}
    for row in conn.execute(stmt, params).mappings():
        key = str(row["sku"])
        if key in result:
            result[key] = [
                str(row["product_valid_num"] or 0),
                str(row["total_pending_num"] or 0),
            ]
    return result




def collect_shop(
    conn, shop_name: str, stat_date: date, *,
    today: Optional[date] = None, sales_scope: str = SCOPE_SELF,
) -> Dict[str, Any]:
    """一个店铺的三份取数。任何一条查挂了就整个店铺算 failed —— 不返回半份数据。"""
    sales = fetch_sales(conn, shop_name, stat_date, sales_scope)
    fba = fetch_fba(conn, shop_name)
    grades, grade_date = fetch_grades(conn, shop_name, today=today)
    return {
        "sales": sales,
        "fba": fba,
        "grades": grades,
        "grade_snapshot_date": grade_date,
    }


def _dump(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def upsert_snapshot(
    db,
    *,
    stat_date: date,
    shop_name: str,
    collected: Optional[Dict[str, Any]] = None,
    error: Optional[str] = None,
    collected_at: Optional[datetime] = None,
) -> AmzDailySheetSnapshot:
    """同一店铺同一天只有一行,重跑覆盖(含把上次的 failed 覆盖成 ok)。"""
    row = (
        db.query(AmzDailySheetSnapshot)
        .filter(
            AmzDailySheetSnapshot.stat_date == stat_date,
            AmzDailySheetSnapshot.shop_name == shop_name,
        )
        .first()
    )
    if row is None:
        row = AmzDailySheetSnapshot(stat_date=stat_date, shop_name=shop_name)
        db.add(row)

    row.collected_at = collected_at or datetime.now()
    if error is not None:
        row.status = STATUS_FAILED
        row.error = str(error)[:500]
        
        return row

    sales = collected["sales"]
    fba = collected["fba"]
    grades = collected["grades"]
    row.status = STATUS_OK
    row.error = None
    row.sales_json, row.sales_count = _dump(sales), len(sales)
    row.fba_json, row.fba_count = _dump(fba), len(fba)
    row.grade_json, row.grade_count = _dump(grades), len(grades)
    row.grade_snapshot_date = collected["grade_snapshot_date"]
    return row


def enabled_shops(db, *, shop_names: Optional[Iterable[str]] = None) -> List[AmzDailySheetShop]:
    q = db.query(AmzDailySheetShop).filter(AmzDailySheetShop.enabled.is_(True))
    if shop_names is not None:
        wanted = [str(s).strip() for s in shop_names if str(s or "").strip()]
        if not wanted:
            return []
        q = q.filter(AmzDailySheetShop.shop_name.in_(wanted))
    return q.order_by(AmzDailySheetShop.sort_order.asc(), AmzDailySheetShop.shop_name.asc()).all()


def run_collection(
    *,
    stat_date: Optional[date] = None,
    today: Optional[date] = None,
    shop_names: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """取数入口。定时任务和页面上的「单店 / 单运营 / 全量」都走这里,只是 shop_names 不同。

    返回的 dict 会进 `scheduler_job_run_logs.details_json`,所以只放能一眼看懂的东西。
    单个店铺查挂了不影响其它店铺 —— 记成这一行 failed 继续走,与影刀逐店铺 try/continue 同义。
    """
    import database as _db

    started = datetime.now()
    today = today or started.date()
    stat_date = stat_date or yesterday(today)

    db = _db.SessionLocal()
    try:
        shops = enabled_shops(db, shop_names=shop_names)
        if not shops:
            return {"stat_date": stat_date.isoformat(), "shops": 0, "results": []}

        
        try:
            folder_map = load_operator_folders(s.operator_name for s in shops)
        except Exception as exc:  # noqa: BLE001
            logger.warning("event=amz_daily_sheet.folders.failed err=%s", exc)
            folder_map = {}

        engine = get_business_engine()
        results: List[Dict[str, Any]] = []
        with engine.connect() as conn:
            for shop in shops:
                folder, folder_source = resolve_folder(
                    shop.folder_override, shop.operator_name, folder_map
                )
                item: Dict[str, Any] = {
                    "shop": shop.shop_name,
                    "operator": shop.operator_name,
                    "folder": folder,
                    "folder_source": folder_source,
                }
                try:
                    collected = collect_shop(
                        conn, shop.shop_name, stat_date, today=today,
                        sales_scope=shop.sales_scope or SCOPE_SELF,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.exception("event=amz_daily_sheet.collect.failed shop=%s", shop.shop_name)
                    upsert_snapshot(
                        db, stat_date=stat_date, shop_name=shop.shop_name,
                        error=f"{type(exc).__name__}: {exc}", collected_at=started,
                    )
                    item.update(status=STATUS_FAILED, error=f"{type(exc).__name__}: {exc}")
                else:
                    upsert_snapshot(
                        db, stat_date=stat_date, shop_name=shop.shop_name,
                        collected=collected, collected_at=started,
                    )
                    grade_date = collected["grade_snapshot_date"]
                    item.update(
                        status=STATUS_OK,
                        sales=len(collected["sales"]),
                        fba=len(collected["fba"]),
                        grades=len(collected["grades"]),
                        grade_snapshot_date=grade_date.isoformat() if grade_date else None,
                    )
                results.append(item)
        db.commit()
    finally:
        db.close()

    ok = [r for r in results if r["status"] == STATUS_OK]
    return {
        "stat_date": stat_date.isoformat(),
        "shops": len(results),
        "ok": len(ok),
        "failed": len(results) - len(ok),
        
        "no_sales": [r["shop"] for r in ok if not r.get("sales")],
        "unresolved_folder": [r["shop"] for r in results if not r.get("folder")],
        "duration_ms": int((datetime.now() - started).total_seconds() * 1000),
        "results": results,
    }
