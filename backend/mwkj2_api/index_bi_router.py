"""See the collaboration README for environment and data scope."""
import os
import re
import json
import ast
import hashlib
import logging
import time
from contextvars import ContextVar
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from restock_board.snapshot_metrics import VERSION as RESTOCK_METRICS_VERSION, load_metrics, metrics_payload
from mwkj2_api.reporting_groups import reporting_team_condition, reporting_filter, PRECISION_REPORTING_SHOPS
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, Depends, Query, Request, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database import get_db
from auth.models import Role, User
from auth.utils import is_admin
from auth.dependencies import get_current_active_user
from auth.dept_head import get_head_dept_ids, get_member_full_names_under_user_as_head, get_member_ids_under_user_as_head
from stores.acl import get_user_visible_store_ids
from stores.models import Store, user_store_acl


from mwkj2_api.inventory_router import (
    _resolve_sid_filter as _resolve_base_sid_filter,  
    _resolve_restock_operator_scope,
    _sid_in_clause,        
    _in_clause,            
    _restock_operator_scope_sql,
    _restock_scope_sql,
    _ph_abandoned_product_match_sql,
    _get_engine,           
    connect_with_retry,
    _owner_ph_member_names,
    require_restock_snapshot_access,
)
from mwkj2_api.ads_overview_router import _lingxing_openapi_post, _lingxing_response_items
from mwkj2_api.ops_feedback_report_router import (
    _action_types,
    _extract_action_text,
    _extract_entities,
    _split_action_lines,
)
from amz_inventory.queries import translate_portal_names_to_sids
from portal.menu_access import require_amz_access
from perf_cache import (
    cached_endpoint,
    endpoint_cache_scope,
    invalidate_all_endpoint_caches,
    invalidate_shared_endpoint_caches,
)
from mwkj2_api.au_forecast_snapshot import aggregate_snapshot_payloads, decode_snapshot_payload
from mwkj2_api.bi_exchange_rates import requested_months, display_rates

_logger = logging.getLogger(__name__)
_marketplace_scope: ContextVar[Optional[str]] = ContextVar("mwkj2_marketplace_scope", default=None)
_active_marketplace_sid_cache: Dict[str, tuple[float, List[str]]] = {}


async def _bind_marketplace_scope(request: Request):
    marketplace = str(request.query_params.get("marketplace") or "").strip().upper()
    token = _marketplace_scope.set(marketplace if marketplace == "AU" else None)
    cache_token = endpoint_cache_scope.set(f"{endpoint_cache_scope.get() or ''}|marketplace:{marketplace}" if marketplace == "AU" else endpoint_cache_scope.get())
    try:
        yield
    finally:
        endpoint_cache_scope.reset(cache_token)
        _marketplace_scope.reset(token)


def _active_marketplace_sids(conn, marketplace: str) -> List[str]:
    cached = _active_marketplace_sid_cache.get(marketplace)
    if cached and time.monotonic() - cached[0] < 60:
        return list(cached[1])
    rows = conn.execute(text("""
        SELECT DISTINCT CAST(sid AS CHAR) AS sid
        FROM amz_shop_list
        WHERE sid IS NOT NULL
          AND TRIM(COALESCE(Store_status, '')) LIKE '%正常%'
          AND UPPER(TRIM(SUBSTRING_INDEX(Shop_Name, '-', -1))) = :marketplace
          AND TRIM(COALESCE(Marketing_Team, '')) IN ('演示业务组01', '演示业务组02', '演示业务组03', '演示业务组04', '演示业务组05', 'PH')
    """), {"marketplace": marketplace}).mappings().all()
    result = sorted({str(row["sid"]).strip() for row in rows if row.get("sid") is not None})
    _active_marketplace_sid_cache[marketplace] = (time.monotonic(), result)
    return list(result)


def _resolve_sid_filter(current_user: User, db: Session, conn) -> Optional[List[str]]:
    sid_filter = _resolve_base_sid_filter(current_user, db, conn)
    marketplace = _marketplace_scope.get()
    if marketplace != "AU":
        return sid_filter
    marketplace_sids = _active_marketplace_sids(conn, marketplace)
    if sid_filter is None:
        return marketplace_sids
    allowed = set(marketplace_sids)
    return [sid for sid in sid_filter if str(sid) in allowed]


from mwkj2_api.dashboard_shop_scope import bind_dashboard_shops

router = APIRouter(
    prefix="/api", tags=["mwkj2-index-bi"],
    dependencies=[Depends(require_amz_access), Depends(bind_dashboard_shops), Depends(_bind_marketplace_scope)],
)


@router.get("/listing-link-health")
@cached_endpoint(ttl=600)
def listing_link_health(
    group_type: Optional[str] = None, shop: Optional[str] = None,
    current_user: User = Depends(get_current_active_user), db: Session = Depends(get_db),
):
    if group_type != 'ph':
        return {'enabled': False}
    from mwkj2_api.listing_link_health import load_health
    with connect_with_retry(_get_engine()) as conn:
        scope = _resolve_sid_filter(current_user, db, conn)
        return dict(enabled=True, **load_health(conn, scope, shop, date.today()-timedelta(days=1)))


@router.get("/density-history")
@cached_endpoint(ttl=600, version="density-fixed-sample-20261102")
def density_history(
    group_type: Optional[str] = None, shop: Optional[str] = None, as_of: Optional[date] = None,
    current_user: User = Depends(get_current_active_user), db: Session = Depends(get_db),
):
    if group_type != 'ph':
        return {'enabled': False}
    from mwkj2_api.density_snapshot import roster, read_series
    from sqlalchemy.exc import ProgrammingError
    end = as_of or date.today()-timedelta(days=1)
    if end >= date.today():
        raise HTTPException(422, '请选择昨日或更早日期')
    with connect_with_retry(_get_engine()) as conn:
        scope = _resolve_sid_filter(current_user, db, conn)
        shops = roster(conn, scope, shop)
    
    sids = [str(s['sid']) for s in shops if shop or (
        s['Merchandising'] is not None and str(s['Merchandising']).strip() not in PH_MANAGER_ONLY_NAMES)]
    try:
        return dict(enabled=True, **read_series(db, sids, end))
    except ProgrammingError as exc:
        db.rollback()
        code = getattr(exc.orig, 'sqlstate', None) or getattr(exc.orig, 'pgcode', None)
        if code == '42P01' or (getattr(exc.orig, 'args', ()) and exc.orig.args[0] == 1146):
            return {'enabled': True, 'state': 'not_deployed', 'points': [], 'changePp': None}
        raise


@router.get("/bi-monthly-exchange-rates")
@cached_endpoint(ttl=600, version="native-usd-20261103")
def bi_monthly_exchange_rates(
    startDate: str = Query(...), endDate: str = Query(...),
    current_user: User = Depends(get_current_active_user),
):
    try:
        months = requested_months(startDate, endDate)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="日期范围无效，最多36个月") from exc
    first, last = months[0], months[-1]
    params = {"first": int(first[:4]) * 12 + int(first[5:]),
              "last": int(last[:4]) * 12 + int(last[5:])}
    with connect_with_retry(_get_engine()) as conn:
        rows = conn.execute(text("""
            SELECT year, month, currency_code, rate_to_cny, rate_to_usd
            FROM monthly_exchange_rate
            WHERE year * 12 + month BETWEEN :first AND :last
              AND currency_code IN ('USD', 'GBP', 'AUD', 'EUR', 'CAD', 'SEK', 'PLN', 'RON', 'HUF')
        """), params).mappings().all()
    return display_rates(months, rows)


@router.post("/mwkj2-cache/clear")
def clear_mwkj2_endpoint_cache(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    _active_marketplace_sid_cache.clear()
    return {
        "ok": True,
        "cleared": invalidate_all_endpoint_caches(),
        "shared_cleared": invalidate_shared_endpoint_caches(db),
    }





JP_GROUPS = ["演示人员005", "演示人员046", "演示人员015"]
PH_GROUPS = ["演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04", "演示业务组05", "PH"]
PH_REPORTING_GROUPS = [*PH_GROUPS, "数字化"]
OPERATOR_FIRST_SALE_OVERRIDES = {"数字化": "2026-07-30"}
PH_DEPARTED_DEVELOPERS = ["演示人员014", "演示人员030"]
PH_MISSING_ERP_PRODUCT_SKUS = [
    "PHM26O0101", "PHN26L0136", "PHN26L0137", "PHN26S0171", "PHN26S0172",
    "PHN26S0173", "PHN26X0010", "PHN26X0028", "PHQ26L0007", "DEMO-SKU-f74460d5",
]
PH_OPENING_WINDOW_DAYS = 90
PH_OPENING_EXCLUDE_RECENT_DAYS = 7
PRODUCT_DEV_GROUPS = [*PH_GROUPS, "emag", "eMAG"]
EXTRA_PRODUCT_DEV_PEOPLE = []  
INACTIVE_PH_OPERATORS = {"演示人员030", "演示人员011", "演示人员048"}
PH_SKU_ONLY_PURCHASERS = {"演示人员051", "演示人员023", "演示人员026", "演示人员041", "演示人员029", "演示人员028"}
PH_MANAGER_ONLY_NAMES = {"演示人员013", "演示人员004", "演示人员018"}
BI_HIDDEN_STAFF_NAMES = {
    *PH_DEPARTED_DEVELOPERS,
    *INACTIVE_PH_OPERATORS,
    "演示人员017",
    "演示人员049",
}
WEEKLY_REPORT_EXCLUDED_OPERATORS = ()  
WEEKLY_HEAD_WINDOW_DAYS = 30


WEEKLY_HEAD_UNITS_THRESHOLD = 30
WEEKLY_BATCH_SUCCESS_UNITS_BY_WINDOW = {
    30: {"AU": 3.0, "DEFAULT": 5.0},
    60: {"AU": 6.0, "DEFAULT": 10.0},
    90: {"AU": 9.0, "DEFAULT": 15.0},
}
WEEKLY_BATCH_HEAD_90D_UNITS_BY_SITE = {"AU": 45.0, "DEFAULT": 90.0}
WEEKLY_BATCH_PRODUCT_LOOKBACK_DAYS = 365



WEEKLY_BATCH_QUERY_CHUNK_SIZE = 5000
WEEKLY_ACTION_BUCKETS = [
    ("price", "调价/促销", ("调价", "降价", "涨价", "价格", "售价", "优惠券", "coupon")),
    ("ads", "广告", ("广告", "acos", "cpc", "竞价", "预算", "关键词", "否定", "campaign")),
    ("listing", "Listing优化", ("listing", "标题", "五点", "描述", "后台词", "文案", "a+")),
    ("image", "换图", ("换图", "图片", "主图", "副图", "视频", "模特", "场景图")),
    ("restock", "备货/库存", ("备货", "补货", "发货", "断货", "库存", "在途", "海派", "卡航", "空派")),
    ("clearance", "止损清仓", ("止损", "清仓", "移除", "弃用", "不再上架", "低价清")),
    ("other", "其他动作", ()),
]
HUYUE_OPENING_OCCUPATION = 91973
HUYUE_RECOMMENDED_LIMIT = 300000
FUND_PROFIT_THRESHOLD_CNY = 50000
FUND_PROFIT_LIMIT_MULTIPLIER = 6
FUND_OCCUPATION_POLICY_VERSION = "20260909-ph-transfer-v13"
EU_SUFFIXES = ["DE", "FR", "IT", "ES", "SE", "PL", "NL", "BE", "TR", "IE"]
DEFAULT_CNY_RATE = 7.14
MAIN_SHOP_SUFFIXES = ["UK", "DE", "FR", "AU"]
SHOP_SUFFIX_PRIORITY = {"UK": 1, "DE": 2, "AU": 3, "FR": 4, "小站点": 5, "US": 6, "JP": 7, "CA": 8}





def _to_float(v: Any) -> float:
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _to_int(v: Any) -> int:
    try:
        return int(_to_float(v))
    except (TypeError, ValueError):
        return 0


def _listing_rank_parts(seller_rank: Any, seller_category: Any, small_rank: Any) -> Dict[str, Any]:
    """把 listing 类目排名整理成驾驶舱商品卡片可直接展示的字段。"""
    big_match = re.search(r"\d+", str(seller_rank or ""))
    result: Dict[str, Any] = {
        "sellerRank": int(big_match.group()) if big_match else None,
        "sellerCategory": str(seller_category or "").strip(),
        "smallRank": None,
        "smallCategory": "",
    }
    if small_rank in (None, ""):
        return result

    parsed: Any = small_rank
    if not isinstance(parsed, dict):
        raw = str(parsed).strip()
        if raw.startswith("{"):
            for parser in (json.loads, ast.literal_eval):
                try:
                    parsed = parser(raw)
                    break
                except Exception:
                    continue
        else:
            parsed = raw
    if isinstance(parsed, dict):
        rank_match = re.search(r"\d+", str(parsed.get("rank") or ""))
        result["smallRank"] = int(rank_match.group()) if rank_match else None
        result["smallCategory"] = str(parsed.get("category") or "").strip()
    else:
        rank_match = re.search(r"\d+", str(parsed or ""))
        result["smallRank"] = int(rank_match.group()) if rank_match else None
    return result


def _clean_person_name(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "").split("|")[0])


def _load_active_bi_staff_names(conn) -> set:
    rows = conn.execute(text("""
        SELECT 姓名 AS name
        FROM user_ids
        WHERE 账号状态 = '正常'
    """)).mappings().all()
    return {
        _clean_person_name(r["name"])
        for r in rows
        if _clean_person_name(r["name"])
    }


def _is_visible_bi_staff_name(name: Any, active_staff_names: set) -> bool:
    cleaned = _clean_person_name(name)
    return bool(cleaned) and cleaned in active_staff_names and cleaned not in BI_HIDDEN_STAFF_NAMES


def _is_visible_ph_bi_staff_name(name: Any, active_staff_names: set) -> bool:
    cleaned = _clean_person_name(name)
    return _is_visible_bi_staff_name(cleaned, active_staff_names) and cleaned not in PH_MANAGER_ONLY_NAMES


def _ph_manager_exclusion_sql(params: Dict[str, Any], column: str, prefix: str) -> str:
    """PH 运营榜排除管理岗；店铺维度由调用方决定是否应用。"""
    return f" AND TRIM({column}) NOT IN ({_in_clause(sorted(PH_MANAGER_ONLY_NAMES), params, prefix)})"


def _clean_person_sql(expr: str) -> str:
    return f"REPLACE(REPLACE(TRIM({expr}), CHAR(13), ''), CHAR(10), '')"


def _fmt_date(d) -> str:
    """utils.js formatDate 等价:YYYY-MM-DD(本地)。"""
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    if isinstance(d, date):
        return d.strftime("%Y-%m-%d")
    return str(d)[:10]


def _date_floor(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()


def _dpt_date_collect_clause(params: Dict[str, Any], start: Any, end: Any, prefix: str) -> str:
    start_date = _date_floor(start)
    end_date = _date_floor(end)
    if end_date < start_date:
        start_date, end_date = end_date, start_date
    values: List[str] = []
    seen = set()
    d = start_date
    while d <= end_date:
        for value in (d.strftime("%Y-%m-%d"), f"{d.year}-{d.month}-{d.day}"):
            if value not in seen:
                seen.add(value)
                values.append(value)
        d += timedelta(days=1)
    return f"date_collect IN ({_in_clause(values, params, prefix)})"


def _yesterday() -> datetime:
    return datetime.now() - timedelta(days=1)


def _ymd(d: Any) -> str:
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    if isinstance(d, date):
        return d.strftime("%Y-%m-%d")
    return str(d)[:10]


def _iso_week_range(ref: Any) -> tuple[str, str]:
    if isinstance(ref, datetime):
        d = ref.date()
    elif isinstance(ref, date):
        d = ref
    else:
        d = datetime.strptime(str(ref)[:10], "%Y-%m-%d").date()
    monday = d - timedelta(days=d.weekday())
    sunday = monday + timedelta(days=6)
    return _ymd(monday), _ymd(sunday)


def _sum_daily(daily: Dict[str, Dict[str, int]], start: str, end: str, field: str) -> int:
    return sum(_to_int(v.get(field)) for k, v in daily.items() if start <= k <= end)


def _normalize_dev_group(name: Optional[str]) -> str:
    if str(name or "") == "eMAG":
        return "emag"
    return str(name or "未分组")


def _norm_filter(v: Optional[str]) -> Optional[str]:
    """规整 merchandising / person 入参:None / '' / 'all' → None(不收窄),否则返回去空格值。

    门户 merchandising.html / person.html 切运营/负责人时带 ?merchandising= / ?person=,
    需在 store-scope 之上叠加 AND s.Merchandising / s.person_in_charge 收窄(复现原 mwkj2 行为)。
    """
    if v is None:
        return None
    s = str(v).strip()
    if s == "" or s == "all":
        return None
    return s


def _load_record_breaker_peaks() -> Dict[str, Dict[str, Any]]:
    """Read legacy mwkj2 sales-volume record peaks, when the old BI history exists."""
    env_path = os.getenv("MWKJ2_RECORD_BREAKER_HISTORY")
    candidates = []
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend([
        Path(r"E:\html\mwkj2\.record_breaker_history.json"),
        Path(__file__).resolve().parents[2] / ".record_breaker_history.json",
    ])
    for path in candidates:
        try:
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            peaks = data.get("peaks")
            if isinstance(peaks, dict):
                return peaks
        except Exception as exc:
            print(f"[mwkj2] record breaker history skipped: {path} {exc}")
    return {}


def _legacy_sales_volume_record(group_type: Optional[str], merchandising: Optional[str], person: Optional[str]) -> Dict[str, Any]:
    if str(group_type or "").strip().lower() != "ph":
        return {}
    peaks = _load_record_breaker_peaks()
    if not peaks:
        return {}

    merch_name = _norm_filter(merchandising)
    if merch_name:
        rec = peaks.get(f"op::{merch_name}")
        return rec if isinstance(rec, dict) else {}

    person_name = _norm_filter(person)
    if person_name:
        rec = peaks.get(f"person::{person_name}")
        return rec if isinstance(rec, dict) else {}

    rec = peaks.get("overall::ph")
    return rec if isinstance(rec, dict) else {}


def _sales_volume_record(conn, sid_filter, group_type: Optional[str], shop: Optional[str],
                         end_str: str, merchandising: Optional[str], person: Optional[str]) -> Dict[str, Any]:
    """Current-scope daily sales-volume peak for the same year as end_str."""
    params: Dict[str, Any] = {
        "sd": f"{str(end_str)[:4]}-01-01 00:00:00",
        "ed": f"{end_str} 23:59:59",
    }
    cond = ""
    gt = str(group_type or "").strip().lower()
    if gt == "jp":
        cond += f" AND {reporting_team_condition('jp', 'sale_all.`group`', 'sale_all.sid', params, 'recordteam', JP_GROUPS)}"
    elif gt == "ph":
        cond += f" AND {reporting_team_condition('ph', 'sale_all.`group`', 'sale_all.sid', params, 'recordteam', PH_REPORTING_GROUPS)}"
        if not shop:
            cond += _ph_manager_exclusion_sql(params, "s.Merchandising", "recordmanager")
    cond += _sid_in_clause(sid_filter, params, "sale_all.sid", "recordscope")

    if shop:
        cond += " AND sale_all.shop_name = :recordshop"
        params["recordshop"] = shop

    merch = _norm_filter(merchandising)
    if merch:
        cond += " AND s.Merchandising = :recordmerch"
        params["recordmerch"] = merch

    pers = _norm_filter(person)
    if pers:
        cond += " AND s.person_in_charge = :recordperson"
        params["recordperson"] = pers

    try:
        row = conn.execute(text(f"""
            SELECT DATE(sale_all.order_time) AS record_date, SUM(sale_all.Sales) AS record_value
            FROM sale_all
            LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid
            WHERE sale_all.order_time >= :sd AND sale_all.order_time <= :ed {cond}
            GROUP BY DATE(sale_all.order_time)
            HAVING record_value > 0
            ORDER BY record_value DESC, record_date DESC
            LIMIT 1
        """), params).mappings().first()
        if row:
            return {
                "value": int(round(_to_float(row["record_value"]))),
                "date": _fmt_date(row["record_date"]),
            }
    except Exception as exc:
        print(f"[mwkj2] sales volume record query skipped: {exc}")

    return _legacy_sales_volume_record(group_type, merchandising, person)


def _op_narrow(params, merch, pers, merch_col, person_col, prefix="op"):
    """返回叠加在 store-scope 之上的运营/负责人收窄 SQL 片段(AND),并写入 params。

    merch / pers 已经过 _norm_filter('all'/空 → None)。merch_col / person_col 由调用方按
    所在查询的别名给出(如 's.Merchandising' / 's.person_in_charge' 或裸列名)。
    """
    sql = ""
    if merch:
        key = f"{prefix}merch"
        sql += f" AND {merch_col} = :{key}"
        params[key] = merch
    if pers:
        key = f"{prefix}person"
        sql += f" AND {person_col} = :{key}"
        params[key] = pers
    return sql


def _month_last_day(year: int, month: int) -> int:
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    return (nxt - timedelta(days=1)).day


def _fetch_exchange_rates(conn, years: List[int]) -> Dict[int, Dict[int, Dict[str, Dict[str, float]]]]:
    """utils.js fetchExchangeRates 等价:{year:{month:{cur:{usd,cny}}}}。"""
    uniq = sorted({int(y) for y in years if y})
    if not uniq:
        return {}
    params: Dict[str, Any] = {}
    ph = _in_clause(uniq, params, "yr")
    rows = conn.execute(text(f"""
        SELECT year, month, currency_code, rate_to_usd, rate_to_cny
        FROM monthly_exchange_rate WHERE year IN ({ph})
    """), params).mappings().all()
    out: Dict[int, Dict[int, Dict[str, Dict[str, float]]]] = {y: {} for y in uniq}
    for r in rows:
        y = int(r["year"])
        m = int(r["month"])
        out.setdefault(y, {})
        out[y].setdefault(m, {})
        out[y][m][r["currency_code"]] = {
            "usd": _to_float(r["rate_to_usd"]),
            "cny": _to_float(r["rate_to_cny"]),
        }
    return out


def _convert_currency(amount: Any, currency: Optional[str], target: str,
                      rate_map: Dict, year: int, month: int) -> float:
    """utils.js convertCurrency 等价。"""
    amt = _to_float(amount)
    if not amt:
        return 0.0
    month_rates = (rate_map.get(year) or {}).get(month) or {}
    if target == "USD":
        if currency == "USD":
            return amt
        if currency in month_rates:
            return amt * month_rates[currency]["usd"]
        return 0.0
    if target == "CNY":
        if currency in ("RMB", "CNY"):
            return amt
        if currency == "USD":
            usd = month_rates.get("USD")
            return amt * ((usd or {}).get("cny") or DEFAULT_CNY_RATE)
        if currency in month_rates:
            return amt * month_rates[currency]["cny"]
        return 0.0
    return 0.0


def _aggregate_group_name(name: Optional[str], dimension: Optional[str]) -> str:
    """utils.js aggregateGroupName 等价(门户不发 person/merchandising,仅 dimension=shop 触发合并)。"""
    if not name:
        return "未分配"
    if (dimension == "shop") and "-" in name:
        parts = name.split("-")
        suffix = parts[-1].upper()
        prefix = "-".join(parts[:-1])
        if suffix != "UK" and suffix in EU_SUFFIXES:
            return f"{prefix}-欧洲"
    return name


def _aggregate_shop_name(name: Optional[str]) -> str:
    """utils.js aggregateShopName 等价:主站独立 + 非主站合并 '-小站点'。"""
    if not name or "-" not in str(name):
        return name or "未分配"
    parts = str(name).split("-")
    suffix = parts[-1].upper()
    prefix = "-".join(parts[:-1])
    if suffix in MAIN_SHOP_SUFFIXES:
        return name
    return f"{prefix}-小站点"


def _shop_sort_key(name: Optional[str]):
    parts = str(name or "").split("-")
    suffix = parts[-1]
    prefix = "-".join(parts[:-1])
    return (prefix, SHOP_SUFFIX_PRIORITY.get(suffix, 99), suffix)


import functools


def _compare_shop_names(a: str, b: str) -> int:
    pa, sa, xa = _shop_sort_key(a)
    pb, sb, xb = _shop_sort_key(b)
    if pa != pb:
        return -1 if pa < pb else (1 if pa > pb else 0)
    if sa != sb:
        return sa - sb
    return -1 if xa < xb else (1 if xa > xb else 0)


def _round2(v: float) -> float:
    return float(f"{v:.2f}")


def _growth(a: float, b: float):
    """routes.js growth=(a,b)=>(!b?0:((a-b)/b*100).toFixed(1)) — 返回字符串或 0(原行为)。"""
    if not b:
        return 0
    return f"{((a - b) / b * 100):.1f}"


def _extract_variant_feature(child_name: Optional[str], parent_name: Optional[str]) -> str:
    """routes.js extractVariantFeature 逐条照搬。"""
    if not child_name:
        return ""
    name = str(child_name).strip()
    m = re.search(r"[（(]([^）)]{1,40})[)）]", name)
    if m and m.group(1):
        return m.group(1).strip()
    m = re.match(r"^((?:XXL|XL|XS|XXS|[SMLsml])码[^\d、,， ]{1,8}色)", name, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.match(r"^((?:XXL|XL|XS|XXS|[SMLsml])码)", name, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.match(r"^([^0-9、,， ]{1,8}色)", name)
    if m:
        return m.group(1)
    if parent_name and name.startswith(parent_name) and len(name) > len(parent_name):
        diff = re.sub(r"^[-\s,，、：:]+", "", name[len(parent_name):]).strip()
        if diff and len(diff) <= 30:
            return diff
    return ""


def _fetch_category_mapping(conn) -> Dict[str, str]:
    try:
        rows = conn.execute(
            text("SELECT original_category, unified_chinese FROM category_mapping")
        ).fetchall()
        return {r[0]: r[1] for r in rows if r[0]}
    except Exception:
        return {}






@router.get("/get-all-shops")
@cached_endpoint()
def get_all_shops(
    source: Optional[str] = None,
    group_type: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        if _is_dpt_source(source):
            try:
                params: Dict[str, Any] = {}
                cond = _dpt_condition(current_user, db, params, group_type, None, prefix="shops")
                rows = conn.execute(text(f"""
                    SELECT DISTINCT shop_name
                    FROM dpt_sales
                    WHERE shop_name IS NOT NULL AND shop_name != '' {cond}
                    ORDER BY shop_name
                """), params).mappings().all()
                return [r["shop_name"] for r in rows]
            except Exception as exc:
                print(f"[mwkj2:dpt] /get-all-shops fallback empty: {exc}")
                return []

        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []
        params: Dict[str, Any] = {}
        scope = _sid_in_clause(sid_filter, params, "sid", "scope")
        rows = conn.execute(text(f"""
            SELECT DISTINCT Shop_Name FROM amz_shop_list
            WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
              AND (Store_status IS NULL OR Store_status != '授权异常')
              {scope}
            ORDER BY Shop_Name
        """), params).mappings().all()
        return [r["Shop_Name"] for r in rows]






@router.get("/operator-marketplaces")
@cached_endpoint()
def operator_marketplaces(
    group_type: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {}
        params: Dict[str, Any] = {}
        group_sql = ""
        if group_type == "jp":
            group_sql = f" AND {reporting_team_condition('jp', 'Marketing_Team', 'sid', params, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            group_sql = f" AND {reporting_team_condition('ph', 'Marketing_Team', 'sid', params, 'team', PH_REPORTING_GROUPS)}"
        scope = _sid_in_clause(sid_filter, params, "sid", "scope")
        rows = conn.execute(text(f"""
            SELECT CASE
                       WHEN TRIM(Shop_Name) = 'DEMO-8CA8-DE' THEN '数字化'
                       ELSE TRIM(Merchandising)
                   END as op,
                   UPPER(TRIM(SUBSTRING_INDEX(Shop_Name, '-', -1))) as country
            FROM amz_shop_list
            WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
              AND Merchandising IS NOT NULL AND Merchandising != ''
              AND (Store_status IS NULL OR Store_status != '授权异常')
              {group_sql}{scope}
        """), params).mappings().all()
        order = ['UK', 'DE', 'FR', 'IT', 'ES', 'AU', 'US', 'CA', 'BE', 'NL', 'PL', 'SE', 'IE', 'TR']
        active_staff_names = _load_active_bi_staff_names(conn)
        mp: Dict[str, set] = {}
        for r in rows:
            op = r["op"]
            visible_fn = _is_visible_ph_bi_staff_name if group_type == "ph" else _is_visible_bi_staff_name
            if op != "数字化" and not visible_fn(op, active_staff_names):
                continue
            c = (r["country"] or "").strip()
            if not op or not c or len(c) != 2:
                continue
            mp.setdefault(op, set()).add(c)
        out: Dict[str, List[str]] = {}
        for op, s in mp.items():
            out[op] = sorted(
                s,
                key=lambda x: (order.index(x) if x in order else 99),
            )
        return out










@router.get("/operator-groups")
@cached_endpoint()
def operator_groups(
    group_type: Optional[str] = None,
    mapping_version: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {}
        params: Dict[str, Any] = {}
        group_sql = ""
        if group_type == "jp":
            group_sql = f" AND {reporting_team_condition('jp', 'Marketing_Team', 'sid', params, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            group_sql = f" AND {reporting_team_condition('ph', 'Marketing_Team', 'sid', params, 'team', PH_REPORTING_GROUPS)}"
        scope = _sid_in_clause(sid_filter, params, "sid", "scope")
        rows = conn.execute(text(f"""
            SELECT Merchandising as op, Marketing_Team as grp, COUNT(*) as n
            FROM amz_shop_list
            WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
              AND Merchandising IS NOT NULL AND Merchandising != ''
              AND Marketing_Team IS NOT NULL AND Marketing_Team != ''
              AND (Store_status IS NULL OR Store_status != '授权异常')
              {group_sql}{scope}
            GROUP BY Merchandising, Marketing_Team
            ORDER BY n DESC
        """), params).mappings().all()
        out: Dict[str, str] = {}
        for r in rows:
            raw_name = str(r["op"] or "").strip()
            clean_name = _clean_person_name(raw_name)
            if raw_name and raw_name not in out:
                out[raw_name] = r["grp"]
            if clean_name and clean_name not in out:
                out[clean_name] = r["grp"]
        return out


@router.get("/operator-shop-counts")
@cached_endpoint()
def operator_shop_counts(
    group_type: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {}
        params: Dict[str, Any] = {"normal": "正常"}
        group_sql = ""
        if group_type == "jp":
            group_sql = f" AND {reporting_team_condition('jp', 'Marketing_Team', 'sid', params, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            group_sql = f" AND {reporting_team_condition('ph', 'Marketing_Team', 'sid', params, 'team', PH_REPORTING_GROUPS)}"
        scope = _sid_in_clause(sid_filter, params, "sid", "scope")
        rows = conn.execute(text(f"""
            SELECT CASE WHEN Shop_Name = 'DEMO-8CA8-DE' THEN '数字化' ELSE Marketing_Team END AS group_name,
                   COUNT(DISTINCT Shop_Name) AS shop_count
            FROM amz_shop_list
            WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
              AND TRIM(COALESCE(Store_status, '')) = :normal
              {group_sql}{scope}
            GROUP BY Marketing_Team
        """), params).mappings().all()
        return {str(r["group_name"]): _to_int(r["shop_count"]) for r in rows if r["group_name"]}


@router.get("/merchandising-scope-options")
def merchandising_scope_options(
    group_type: str = "ph",
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    current_name = (current_user.full_name or current_user.username or "").strip()
    admin_user = is_admin(current_user)
    allowed_names: Optional[List[str]] = None
    scope_mode = "admin"

    if not admin_user:
        allowed_names = get_member_full_names_under_user_as_head(current_user, db)
        scope_mode = "team_lead" if get_head_dept_ids(current_user, db) else "self"
        if current_name and current_name not in allowed_names:
            allowed_names = [current_name, *allowed_names]

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        active_staff_names = _load_active_bi_staff_names(conn)
        ph_user_group_map = _load_ph_user_group_map(conn) if group_type == "ph" else {}
        current_clean_name = _clean_person_name(current_name)
        self_ph_group = ph_user_group_map.get(current_clean_name)
        if sid_filter == []:
            if group_type == "ph" and self_ph_group and _is_visible_ph_bi_staff_name(current_clean_name, active_staff_names):
                return {
                    "scopeMode": scope_mode,
                    "currentOperator": current_clean_name,
                    "groupType": group_type,
                    "allowedOperators": [current_clean_name],
                    "operators": [{
                        "name": current_clean_name,
                        "group_name": self_ph_group,
                        "shop_count": 0,
                        "is_self": True,
                    }],
                }
            return {
                "scopeMode": scope_mode,
                "currentOperator": current_name,
                "groupType": group_type,
                "allowedOperators": [],
                "operators": [],
            }
        params: Dict[str, Any] = {}
        group_sql = ""
        if group_type == "jp":
            group_sql = f" AND {reporting_team_condition('jp', 'Marketing_Team', 'sid', params, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            group_sql = f" AND {reporting_team_condition('ph', 'Marketing_Team', 'sid', params, 'team', PH_REPORTING_GROUPS)}"
        scope_sql = _sid_in_clause(sid_filter, params, "sid", "scope")
        allowed_sql = ""
        if scope_mode == "team_lead" and current_clean_name:
            params["scope_head"] = current_clean_name
            allowed_sql = (
                f" AND ({_clean_person_sql('person_in_charge')} = :scope_head"
                f" OR {_clean_person_sql('Merchandising')} = :scope_head)"
            )
        elif allowed_names is not None:
            if not allowed_names:
                allowed_sql = " AND 1=0"
            else:
                allowed_sql = f" AND Merchandising IN ({_in_clause(allowed_names, params, 'allow')})"

        rows = conn.execute(text(f"""
            SELECT Merchandising AS name, Marketing_Team AS group_name, COUNT(*) AS shop_count
            FROM amz_shop_list
            WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
              AND Merchandising IS NOT NULL AND Merchandising != ''
              AND (Store_status IS NULL OR Store_status != '授权异常')
              {group_sql}{scope_sql}{allowed_sql}
            GROUP BY Merchandising, Marketing_Team
            ORDER BY shop_count DESC, Merchandising
        """), params).mappings().all()
        visible_fn = _is_visible_ph_bi_staff_name if group_type == "ph" else _is_visible_bi_staff_name

    operators = []
    for r in rows:
        operator_name = _clean_person_name(r["name"])
        is_current_ph_leader = (
            group_type == "ph"
            and scope_mode == "team_lead"
            and operator_name == current_clean_name
            and operator_name in active_staff_names
        )
        if not is_current_ph_leader and not visible_fn(operator_name, active_staff_names):
            continue
        operators.append({
            "name": operator_name,
            "group_name": r["group_name"] or "",
            "shop_count": _to_int(r["shop_count"]),
            "is_self": operator_name == current_clean_name,
        })
    if current_name:
        operators.sort(key=lambda r: (0 if r["name"] == current_name else 1, -r["shop_count"], r["name"]))
    return {
        "scopeMode": scope_mode,
        "currentOperator": current_name,
        "groupType": group_type,
        "allowedOperators": [r["name"] for r in operators],
        "operators": operators,
    }






@router.get("/operator-first-sale-date")
@cached_endpoint()
def operator_first_sale_date(
    group_type: str = "ph",
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    teams = JP_GROUPS if group_type == "jp" else PH_REPORTING_GROUPS
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {}
        params: Dict[str, Any] = {}
        team_in = _in_clause(teams, params, "team")
        inner_scope = _sid_in_clause(sid_filter, params, "s.sid", "scope")
        rows = conn.execute(text(f"""
            SELECT sa.Merchandising AS name, MIN(sa.order_time) AS first_sale_date
            FROM sale_all sa
            WHERE sa.sid IN (
                SELECT s.sid FROM amz_shop_list s
                WHERE {reporting_filter(group_type, f'TRIM(s.Marketing_Team) IN ({team_in})', 's.sid')} AND s.Store_status LIKE '%正常%'
                {inner_scope}
            )
              AND sa.Merchandising IS NOT NULL AND sa.Merchandising != ''
              AND sa.order_time IS NOT NULL
            GROUP BY sa.Merchandising
        """), params).mappings().all()
        active_staff_names = _load_active_bi_staff_names(conn)
        out: Dict[str, str] = {}
        for r in rows:
            visible_fn = _is_visible_ph_bi_staff_name if group_type == "ph" else _is_visible_bi_staff_name
            if r["first_sale_date"] and visible_fn(r["name"], active_staff_names):
                out[r["name"]] = _fmt_date(r["first_sale_date"])
        if group_type == "ph":
            out.update(OPERATOR_FIRST_SALE_OVERRIDES)
        return out





@router.get("/config/fund-limit")
@cached_endpoint()
def config_fund_limit(current_user: User = Depends(get_current_active_user)):
    try:
        limit = int(float(os.environ.get("PUHUO_FUND_LIMIT") or 0)) or 180000
    except (TypeError, ValueError):
        limit = 180000
    return {"limit": limit}










def _scope_and_group(sid_filter, params, group_type, sale_sid_col="sale_all.sid"):
    """组合 group_type(`group` IN) + store-scope(sid IN) 的 sale_all WHERE 片段。"""
    sql = ""
    if group_type == "jp":
        sql += f" AND {reporting_team_condition('jp', '`group`', sale_sid_col, params, 'team', JP_GROUPS)}"
    elif group_type in ("ph", "ph-au"):
        sql += f" AND {reporting_team_condition('ph', '`group`', sale_sid_col, params, 'team', PH_REPORTING_GROUPS)}"
    if group_type == "ph-au":
        sql += " AND UPPER(TRIM(SUBSTRING_INDEX(sale_all.shop_name, '-', -1))) = 'AU'"
    sql += _sid_in_clause(sid_filter, params, sale_sid_col, "scope")
    return sql


def _resolve_sid_filter_including_archived(current_user: User, db: Session, conn) -> Optional[List[str]]:
    """Resolve store scope with archived portal stores included for historical comparisons."""
    if _marketplace_scope.get() == "AU":
        return _resolve_sid_filter(current_user, db, conn)
    if is_admin(current_user):
        return None
    member_ids = get_member_ids_under_user_as_head(current_user, db)
    if not member_ids:
        return []
    rows = (
        db.query(Store.name)
          .join(user_store_acl, Store.id == user_store_acl.c.store_id)
          .filter(user_store_acl.c.user_id.in_(member_ids))
          .all()
    )
    portal_names = sorted({name for (name,) in rows if name})
    if not portal_names:
        return []
    return translate_portal_names_to_sids(conn, portal_names)


_LINGXING_ORDER_PROFIT_PATH = "/basicOpen/finance/mreport/OrderProfit"
_LINGXING_ORDER_PROFIT_PAGE_LENGTH = 5000
_LINGXING_ORDER_PROFIT_TIMEOUT_SECONDS = 150.0


def _lingxing_number(value: Any) -> float:
    if value is None:
        return 0.0
    text_value = str(value).replace(",", "").replace("%", "").strip()
    if not text_value:
        return 0.0
    try:
        return float(text_value)
    except ValueError:
        return 0.0


def _lingxing_sid_values(sid_filter: Optional[List[str]]) -> Optional[List[int]]:
    if sid_filter is None:
        return None
    values: List[int] = []
    for sid in sid_filter:
        try:
            values.append(int(str(sid).strip()))
        except (TypeError, ValueError):
            continue
    return sorted(set(values))


def _lingxing_profit_payload_total(payload: Dict[str, Any]) -> int:
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict):
        return _to_int(data.get("total"))
    return _to_int(payload.get("total") if isinstance(payload, dict) else 0)


def _fetch_lingxing_order_profit_month(
    year: int,
    month: int,
    currency_code: str,
    sid_filter: Optional[List[str]],
    rate_map: Optional[Dict] = None,
) -> Dict[str, Any]:
    start_date = f"{year}-{month:02d}-01"
    end_date = f"{year}-{month:02d}-{_month_last_day(year, month):02d}"
    sid_values = _lingxing_sid_values(sid_filter)
    if sid_values == []:
        return {
            "month": month,
            "currency": currency_code,
            "revenue": 0.0,
            "profit": 0.0,
            "units": 0,
            "rows": 0,
            "total": 0,
        }

    offset = 0
    scanned = 0
    total = 0
    revenue = 0.0
    profit = 0.0
    units = 0
    while True:
        body: Dict[str, Any] = {
            "offset": offset,
            "length": _LINGXING_ORDER_PROFIT_PAGE_LENGTH,
            "startDate": start_date,
            "endDate": end_date,
            "currencyCode": currency_code,
        }
        if sid_values is not None:
            body["sids"] = sid_values
        payload = None
        for attempt in range(3):
            payload = _lingxing_openapi_post(
                _LINGXING_ORDER_PROFIT_PATH,
                body,
                timeout=_LINGXING_ORDER_PROFIT_TIMEOUT_SECONDS,
            )
            if payload:
                
                time.sleep(1.2)
                break
            time.sleep(1.5 * (attempt + 1))
        if not payload:
            raise RuntimeError(f"Lingxing order profit unavailable for {start_date}~{end_date} {currency_code}")
        items = _lingxing_response_items(payload)
        total = _lingxing_profit_payload_total(payload)
        scanned += len(items)
        for row in items:
            amount = _lingxing_number(row.get("amount"))
            if currency_code == "原币种":
                currency = row.get("currency_code")
                rate = (((rate_map or {}).get(year) or {}).get(month) or {}).get(currency, {}).get("usd")
                if currency != "USD" and (not rate or not Decimal(str(rate)).is_finite() or rate <= 0):
                    raise RuntimeError(f"Missing native/USD rate: {year}-{month:02d} {currency}")
                amount = _convert_currency(amount, currency, "USD", rate_map or {}, year, month)
            revenue += amount
            profit += _lingxing_number(row.get("gross_profit"))
            units += _to_int(row.get("volume"))
        if len(items) < _LINGXING_ORDER_PROFIT_PAGE_LENGTH or scanned >= total:
            break
        offset += _LINGXING_ORDER_PROFIT_PAGE_LENGTH
    return {
        "month": month,
        "currency": currency_code,
        "revenue": revenue,
        "profit": profit,
        "units": units,
        "rows": scanned,
        "total": total,
    }


_ANNUAL_YOY_CACHE_TABLE = "mwkj2_annual_yoy_monthly_cache"
_ANNUAL_YOY_LINGXING_SOURCE = "lingxing_native_sales_v2"
_ANNUAL_YOY_BI_SOURCE = "bi_db"


def _annual_yoy_default_month_count(year: int) -> int:
    now = datetime.now()
    if year >= now.year:
        return max(1, min(12, now.month - 1))
    return 12


def _annual_yoy_source_scope_key(sid_filter: Optional[List[str]]) -> str:
    if sid_filter is None:
        return "company"
    values = [str(sid).strip() for sid in sid_filter if str(sid).strip()]
    if not values:
        return "empty"
    digest = hashlib.sha1(",".join(sorted(set(values))).encode("utf-8")).hexdigest()[:24]
    return f"sid:{digest}"


def _annual_yoy_cache_dialect(db: Session) -> str:
    bind = db.get_bind()
    return bind.dialect.name if bind is not None else ""


def _ensure_annual_yoy_cache_table(db: Session) -> None:
    dialect = _annual_yoy_cache_dialect(db)
    if dialect == "mysql":
        db.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {_ANNUAL_YOY_CACHE_TABLE} (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              scope_key VARCHAR(96) NOT NULL,
              group_type VARCHAR(32) NOT NULL DEFAULT 'all',
              data_year INT NOT NULL,
              data_month INT NOT NULL,
              data_source VARCHAR(64) NOT NULL,
              revenue_usd DECIMAL(18,2) NOT NULL DEFAULT 0,
              revenue_cny DECIMAL(18,2) NOT NULL DEFAULT 0,
              profit_cny DECIMAL(18,2) NOT NULL DEFAULT 0,
              units INT NOT NULL DEFAULT 0,
              source_rows TEXT NULL,
              source_total TEXT NULL,
              complete TINYINT(1) NOT NULL DEFAULT 1,
              updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
              UNIQUE KEY uq_mwkj2_annual_yoy_monthly_cache
                (scope_key, group_type, data_year, data_month, data_source),
              KEY idx_mwkj2_annual_yoy_cache_lookup
                (scope_key, group_type, data_year, data_source)
            )
        """))
    else:
        db.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {_ANNUAL_YOY_CACHE_TABLE} (
              id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
              scope_key VARCHAR(96) NOT NULL,
              group_type VARCHAR(32) NOT NULL DEFAULT 'all',
              data_year INT NOT NULL,
              data_month INT NOT NULL,
              data_source VARCHAR(64) NOT NULL,
              revenue_usd NUMERIC(18,2) NOT NULL DEFAULT 0,
              revenue_cny NUMERIC(18,2) NOT NULL DEFAULT 0,
              profit_cny NUMERIC(18,2) NOT NULL DEFAULT 0,
              units INT NOT NULL DEFAULT 0,
              source_rows TEXT NULL,
              source_total TEXT NULL,
              complete BOOLEAN NOT NULL DEFAULT TRUE,
              updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
              CONSTRAINT uq_mwkj2_annual_yoy_monthly_cache
                UNIQUE (scope_key, group_type, data_year, data_month, data_source)
            )
        """))
        db.execute(text(f"""
            CREATE INDEX IF NOT EXISTS idx_mwkj2_annual_yoy_cache_lookup
              ON {_ANNUAL_YOY_CACHE_TABLE} (scope_key, group_type, data_year, data_source)
        """))
    db.commit()


def _json_text(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, sort_keys=True, default=str)


def _json_obj(value: Any) -> Dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(str(value))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _annual_yoy_cache_payload(row: Dict[str, Any]) -> Dict[str, Any]:
    month = _to_int(row.get("month"))
    year = _to_int(row.get("year"))
    updated = row.get("updated_at")
    if isinstance(updated, datetime):
        updated_at = updated.isoformat(sep=" ", timespec="seconds")
    else:
        updated_at = str(updated or "")
    return {
        "date": f"{year}-{month:02d}",
        "month": month,
        "revenueUsd": _round2(_to_float(row.get("revenue_usd"))),
        "revenueCny": _round2(_to_float(row.get("revenue_cny"))),
        "profitCny": _round2(_to_float(row.get("profit_cny"))),
        "units": _to_int(row.get("units")),
        "sourceRows": _json_obj(row.get("source_rows")),
        "sourceTotal": _json_obj(row.get("source_total")),
        "cached": True,
        "updatedAt": updated_at,
    }


def _read_annual_yoy_cache_rows(
    db: Session,
    *,
    scope_key: str,
    group: str,
    year: int,
    data_source: str,
    months: List[int],
) -> Dict[int, Dict[str, Any]]:
    _ensure_annual_yoy_cache_table(db)
    if not months:
        return {}
    params: Dict[str, Any] = {
        "scope_key": scope_key,
        "group_type": group,
        "data_year": year,
        "data_source": data_source,
    }
    month_clause = _in_clause(months, params, "aycachem")
    rows = db.execute(text(f"""
        SELECT data_year AS year,
               data_month AS month,
               revenue_usd,
               revenue_cny,
               profit_cny,
               units,
               source_rows,
               source_total,
               updated_at
        FROM {_ANNUAL_YOY_CACHE_TABLE}
        WHERE scope_key = :scope_key
          AND group_type = :group_type
          AND data_year = :data_year
          AND data_source = :data_source
          AND data_month IN ({month_clause})
    """), params).mappings().all()
    return {
        _to_int(row.get("month")): _annual_yoy_cache_payload(dict(row))
        for row in rows
    }


def _upsert_annual_yoy_cache_rows(
    db: Session,
    *,
    scope_key: str,
    group: str,
    year: int,
    data_source: str,
    rows: List[Dict[str, Any]],
) -> None:
    _ensure_annual_yoy_cache_table(db)
    if not rows:
        return
    dialect = _annual_yoy_cache_dialect(db)
    for row in rows:
        params = {
            "scope_key": scope_key,
            "group_type": group,
            "data_year": year,
            "data_month": _to_int(row.get("month")),
            "data_source": data_source,
            "revenue_usd": _round2(_to_float(row.get("revenueUsd"))),
            "revenue_cny": _round2(_to_float(row.get("revenueCny"))),
            "profit_cny": _round2(_to_float(row.get("profitCny"))),
            "units": _to_int(row.get("units")),
            "source_rows": _json_text(row.get("sourceRows")),
            "source_total": _json_text(row.get("sourceTotal")),
        }
        if dialect == "mysql":
            db.execute(text(f"""
                INSERT INTO {_ANNUAL_YOY_CACHE_TABLE}
                  (scope_key, group_type, data_year, data_month, data_source,
                   revenue_usd, revenue_cny, profit_cny, units, source_rows, source_total)
                VALUES
                  (:scope_key, :group_type, :data_year, :data_month, :data_source,
                   :revenue_usd, :revenue_cny, :profit_cny, :units, :source_rows, :source_total)
                ON DUPLICATE KEY UPDATE
                  revenue_usd = VALUES(revenue_usd),
                  revenue_cny = VALUES(revenue_cny),
                  profit_cny = VALUES(profit_cny),
                  units = VALUES(units),
                  source_rows = VALUES(source_rows),
                  source_total = VALUES(source_total),
                  updated_at = CURRENT_TIMESTAMP
            """), params)
        elif dialect == "postgresql":
            db.execute(text(f"""
                INSERT INTO {_ANNUAL_YOY_CACHE_TABLE}
                  (scope_key, group_type, data_year, data_month, data_source,
                   revenue_usd, revenue_cny, profit_cny, units, source_rows, source_total)
                VALUES
                  (:scope_key, :group_type, :data_year, :data_month, :data_source,
                   :revenue_usd, :revenue_cny, :profit_cny, :units, :source_rows, :source_total)
                ON CONFLICT (scope_key, group_type, data_year, data_month, data_source)
                DO UPDATE SET
                  revenue_usd = EXCLUDED.revenue_usd,
                  revenue_cny = EXCLUDED.revenue_cny,
                  profit_cny = EXCLUDED.profit_cny,
                  units = EXCLUDED.units,
                  source_rows = EXCLUDED.source_rows,
                  source_total = EXCLUDED.source_total,
                  updated_at = CURRENT_TIMESTAMP
            """), params)
        else:
            db.execute(text(f"""
                DELETE FROM {_ANNUAL_YOY_CACHE_TABLE}
                WHERE scope_key = :scope_key
                  AND group_type = :group_type
                  AND data_year = :data_year
                  AND data_month = :data_month
                  AND data_source = :data_source
            """), params)
            db.execute(text(f"""
                INSERT INTO {_ANNUAL_YOY_CACHE_TABLE}
                  (scope_key, group_type, data_year, data_month, data_source,
                   revenue_usd, revenue_cny, profit_cny, units, source_rows, source_total)
                VALUES
                  (:scope_key, :group_type, :data_year, :data_month, :data_source,
                   :revenue_usd, :revenue_cny, :profit_cny, :units, :source_rows, :source_total)
            """), params)
    db.commit()


def _annual_yoy_missing_cache_payload(year: int, month: int) -> Dict[str, Any]:
    return {
        "date": f"{year}-{month:02d}",
        "month": month,
        "revenueUsd": 0.0,
        "revenueCny": 0.0,
        "profitCny": 0.0,
        "units": 0,
        "sourceRows": {},
        "sourceTotal": {},
        "cached": False,
        "missing": True,
        "updatedAt": "",
    }


def _annual_yoy_cache_rows_or_missing(
    cached: Dict[int, Dict[str, Any]],
    *,
    year: int,
    months: List[int],
) -> List[Dict[str, Any]]:
    return [
        cached.get(month) or _annual_yoy_missing_cache_payload(year, month)
        for month in months
    ]


def _fetch_lingxing_order_profit_month_rows(
    year: int,
    months: List[int],
    sid_filter: Optional[List[str]],
    rate_map: Dict[int, Dict[int, Dict[str, Dict[str, float]]]],
) -> List[Dict[str, Any]]:
    monthly: Dict[int, Dict[str, Any]] = {
        month: {
            "month": month,
            "revenueUsd": 0.0,
            "revenueCny": 0.0,
            "profitCny": 0.0,
            "units": 0,
            "sourceRows": {"CNY": 0, "原币种": 0},
            "sourceTotal": {"CNY": 0, "原币种": 0},
        }
        for month in months
    }
    jobs = []
    with ThreadPoolExecutor(max_workers=1) as executor:
        for month in months:
            jobs.append(executor.submit(
                _fetch_lingxing_order_profit_month,
                year,
                month,
                "CNY",
                sid_filter,
            ))
            jobs.append(executor.submit(
                _fetch_lingxing_order_profit_month,
                year, month, "原币种", sid_filter, rate_map,
            ))
        for future in as_completed(jobs):
            item = future.result()
            row = monthly[item["month"]]
            currency = item["currency"]
            row["sourceRows"][currency] = item["rows"]
            row["sourceTotal"][currency] = item["total"]
            if currency == "原币种":
                row["revenueUsd"] = item["revenue"]
            else:
                row["revenueCny"] = item["revenue"]
                row["profitCny"] = item["profit"]
                row["units"] = item["units"]
    return [
        {
            **monthly[month],
            "date": f"{year}-{month:02d}",
            "revenueUsd": _round2(monthly[month]["revenueUsd"]),
            "revenueCny": _round2(monthly[month]["revenueCny"]),
            "profitCny": _round2(monthly[month]["profitCny"]),
            "units": int(monthly[month]["units"]),
        }
        for month in months
    ]


def _fetch_lingxing_order_profit_year_rows(
    year: int,
    months: int,
    sid_filter: Optional[List[str]],
    rate_map: Dict[int, Dict[int, Dict[str, Dict[str, float]]]],
) -> List[Dict[str, Any]]:
    return _fetch_lingxing_order_profit_month_rows(
        year,
        list(range(1, months + 1)),
        sid_filter,
        rate_map,
    )


def _fetch_bi_monthly_rows(
    year: int,
    months: int,
    group_type: Optional[str],
    current_user: User,
    db: Session,
) -> List[Dict[str, Any]]:
    end_month = max(1, min(12, months))
    start_date = f"{year}-01-01 00:00:00"
    end_date = f"{year}-{end_month:02d}-{_month_last_day(year, end_month):02d} 23:59:59"
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return [
                {"date": f"{year}-{month:02d}", "month": month, "revenueUsd": 0.0, "profitCny": 0.0, "units": 0}
                for month in range(1, end_month + 1)
            ]
        rate_map = _fetch_exchange_rates(conn, [year])
        rows = {
            month: {"date": f"{year}-{month:02d}", "month": month, "revenueUsd": 0.0, "profitCny": 0.0, "units": 0}
            for month in range(1, end_month + 1)
        }
        sales_params: Dict[str, Any] = {"sd": start_date, "ed": end_date}
        sales_cond = _scope_and_group(sid_filter, sales_params, group_type)
        sales_rows = conn.execute(text(f"""
            SELECT sale_all.currency AS currency,
                   YEAR(sale_all.order_time) AS y,
                   MONTH(sale_all.order_time) AS m,
                   SUM(sale_all.Revenue) AS revenue,
                   SUM(sale_all.Sales) AS units
            FROM sale_all
            WHERE sale_all.order_time >= :sd AND sale_all.order_time <= :ed {sales_cond}
            GROUP BY sale_all.currency, y, m
        """), sales_params).mappings().all()

        profit_params: Dict[str, Any] = {"sd": start_date, "ed": end_date}
        profit_cond = ""
        if group_type == "jp":
            profit_cond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', profit_params, 'yoymteam', JP_GROUPS)}"
        elif group_type == "ph":
            profit_cond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', profit_params, 'yoymteam', PH_REPORTING_GROUPS)}"
        profit_cond += _sid_in_clause(sid_filter, profit_params, "m.sid", "yoymscope")
        profit_rows = conn.execute(text(f"""
            SELECT m.Currency AS currency,
                   YEAR(m.datetime) AS y,
                   MONTH(m.datetime) AS m,
                   SUM(m.Gross_profit) AS profit
            FROM margin m
            WHERE m.datetime >= :sd AND m.datetime <= :ed {profit_cond}
            GROUP BY m.Currency, y, m
        """), profit_params).mappings().all()

        for item in sales_rows:
            month = _to_int(item.get("m"))
            if month not in rows:
                continue
            rows[month]["units"] += _to_int(item.get("units"))
            rows[month]["revenueUsd"] += _convert_currency(
                item.get("revenue"),
                item.get("currency"),
                "USD",
                rate_map,
                _to_int(item.get("y")),
                month,
            )
        for item in profit_rows:
            month = _to_int(item.get("m"))
            if month not in rows:
                continue
            rows[month]["profitCny"] += _convert_currency(
                item.get("profit"),
                item.get("currency"),
                "CNY",
                rate_map,
                _to_int(item.get("y")),
                month,
            )
        return [
            {
                **rows[month],
                "revenueUsd": _round2(rows[month]["revenueUsd"]),
                "profitCny": _round2(rows[month]["profitCny"]),
                "units": int(rows[month]["units"]),
            }
            for month in range(1, end_month + 1)
        ]


def refresh_annual_yoy_monthly_cache(
    db: Session,
    current_user: User,
    *,
    last_year: Optional[int] = None,
    this_year: Optional[int] = None,
    month_count: Optional[int] = None,
    group_type: Optional[str] = None,
) -> Dict[str, Any]:
    current_year = datetime.now().year
    target_this_year = this_year or current_year
    target_last_year = last_year or (target_this_year - 1)
    target_month_count = month_count or _annual_yoy_default_month_count(target_this_year)
    target_month_count = max(1, min(12, target_month_count))
    month_numbers = list(range(1, target_month_count + 1))
    group = _norm_filter(group_type) or "all"

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        historical_sid_filter = (
            _resolve_sid_filter_including_archived(current_user, db, conn)
            if target_last_year < current_year
            else _resolve_sid_filter(current_user, db, conn)
        )
        current_sid_filter = _resolve_sid_filter(current_user, db, conn)
        rate_map = _fetch_exchange_rates(conn, sorted({target_last_year, target_this_year}))

    last_scope_key = _annual_yoy_source_scope_key(historical_sid_filter)
    current_scope_key = _annual_yoy_source_scope_key(current_sid_filter)

    fetched_last = _fetch_lingxing_order_profit_month_rows(
        target_last_year,
        month_numbers,
        historical_sid_filter,
        rate_map,
    )
    _upsert_annual_yoy_cache_rows(
        db,
        scope_key=last_scope_key,
        group=group,
        year=target_last_year,
        data_source=_ANNUAL_YOY_LINGXING_SOURCE,
        rows=fetched_last,
    )

    fetched_this = _fetch_bi_monthly_rows(target_this_year, target_month_count, group, current_user, db)
    _upsert_annual_yoy_cache_rows(
        db,
        scope_key=current_scope_key,
        group=group,
        year=target_this_year,
        data_source=_ANNUAL_YOY_BI_SOURCE,
        rows=fetched_this,
    )

    return {
        "ok": True,
        "lastYear": target_last_year,
        "thisYear": target_this_year,
        "monthCount": target_month_count,
        "group": group,
        "lastYearRows": len(fetched_last),
        "thisYearRows": len(fetched_this),
        "lastYearScope": last_scope_key,
        "thisYearScope": current_scope_key,
        "cacheTable": _ANNUAL_YOY_CACHE_TABLE,
    }


def run_annual_yoy_monthly_refresh_job() -> Dict[str, Any]:
    from database import SessionLocal

    if SessionLocal is None:
        raise RuntimeError("database SessionLocal is not initialized")
    db = SessionLocal()
    try:
        admin_user = (
            db.query(User)
            .join(Role, User.role_id == Role.id)
            .filter(User.is_active == True, Role.code == "admin")
            .order_by(User.id)
            .first()
        )
        if admin_user is None:
            raise RuntimeError("no active admin user for annual YoY refresh")
        result = refresh_annual_yoy_monthly_cache(db, admin_user, group_type="all")
        print(f"[mwkj2-annual-yoy-refresh] done: {result}")
        return result
    finally:
        db.close()


@router.get("/annual-yoy-monthly")
def annual_yoy_monthly(
    lastYear: Optional[int] = Query(None, ge=2020, le=2100),
    thisYear: Optional[int] = Query(None, ge=2020, le=2100),
    months: Optional[int] = Query(None, ge=1, le=12),
    group_type: Optional[str] = None,
    forceRefresh: bool = Query(False),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    current_year = datetime.now().year
    this_year = thisYear or current_year
    last_year = lastYear or (this_year - 1)
    month_count = months or _annual_yoy_default_month_count(this_year)
    month_numbers = list(range(1, month_count + 1))
    months = month_count
    group = _norm_filter(group_type) or "all"
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        historical_sid_filter = (
            _resolve_sid_filter_including_archived(current_user, db, conn)
            if last_year < current_year
            else _resolve_sid_filter(current_user, db, conn)
        )
        current_sid_filter = _resolve_sid_filter(current_user, db, conn)
    last_scope_key = _annual_yoy_source_scope_key(historical_sid_filter)
    current_scope_key = _annual_yoy_source_scope_key(current_sid_filter)
    if forceRefresh:
        try:
            refresh_annual_yoy_monthly_cache(
                db,
                current_user,
                last_year=last_year,
                this_year=this_year,
                month_count=month_count,
                group_type=group,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Annual YoY cache refresh failed: {exc}",
            )

    try:
        last_cached = _read_annual_yoy_cache_rows(
            db,
            scope_key=last_scope_key,
            group=group,
            year=last_year,
            data_source=_ANNUAL_YOY_LINGXING_SOURCE,
            months=month_numbers,
        )
        missing_last_months = [m for m in month_numbers if m not in last_cached]
        last_year_rows = _annual_yoy_cache_rows_or_missing(last_cached, year=last_year, months=month_numbers)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Annual YoY cache read failed: {exc}",
        )
    this_cached = _read_annual_yoy_cache_rows(
        db,
        scope_key=current_scope_key,
        group=group,
        year=this_year,
        data_source=_ANNUAL_YOY_BI_SOURCE,
        months=month_numbers,
    )
    missing_this_months = [m for m in month_numbers if m not in this_cached]
    this_year_rows = _annual_yoy_cache_rows_or_missing(this_cached, year=this_year, months=month_numbers)
    return {
        "source": {
            "lastYear": "lingxing_openapi:/basicOpen/finance/mreport/OrderProfit",
            "lastYearNote": "cached monthly rows; native sales directly converted to USD with BI monthly rate; profit remains Lingxing CNY",
            "thisYear": "bi_db:sale_all+margin",
            "thisYearNote": "cached monthly rows; current-year BI business totals, sales converted to USD with BI monthly rate",
            "cache": _ANNUAL_YOY_CACHE_TABLE,
        },
        "lastYear": last_year,
        "thisYear": this_year,
        "monthCount": month_count,
        "monthLabels": [f"{month}月" for month in month_numbers],
        "cache": {
            "table": _ANNUAL_YOY_CACHE_TABLE,
            "lastYearScope": last_scope_key,
            "thisYearScope": current_scope_key,
            "lastYearMissing": missing_last_months,
            "thisYearMissing": missing_this_months,
            "readMode": "force_refresh" if forceRefresh else "cache_only",
            "scheduledRefresh": "monthly day 1 and 6",
        },
        "months": [f"{month}月" for month in range(1, months + 1)],
        "lastYearRows": last_year_rows,
        "thisYearRows": this_year_rows,
    }


def _dpt_condition(
    current_user: User,
    db: Session,
    params: Dict[str, Any],
    group_type: Optional[str],
    shop: Optional[str],
    *,
    prefix: str = "dpt",
) -> str:
    """DPT/多平台数据过滤:platform + shop + 门户 store ACL。

    dpt_sales / cangku 没有 sid,只能用 shop_name 做普通用户收窄。若门户店名与
    DPT shop_name 不一致,普通用户会先看到空结果,避免误裸查全量。
    """
    sql = ""
    if group_type == "jp":
        sql += " AND (LOWER(pingtai) = 'temu' OR person LIKE '%temu%' OR shop_name LIKE '%temu%')"
    elif group_type == "ph":
        sql += " AND (LOWER(pingtai) = 'shein' OR person LIKE '%shein%' OR shop_name LIKE '%shein%')"
    if shop and shop != "all":
        sql += f" AND shop_name = :{prefix}_shop"
        params[f"{prefix}_shop"] = shop
    if is_admin(current_user):
        return sql
    visible_ids = get_user_visible_store_ids(current_user, db)
    if not visible_ids:
        return sql + " AND 1=0"
    names = [
        s.name for s in db.query(Store).filter(Store.id.in_(visible_ids)).all()
        if s.name
    ]
    if not names:
        return sql + " AND 1=0"
    ph = ",".join(f":{prefix}_acl{i}" for i in range(len(names)))
    for i, name in enumerate(names):
        params[f"{prefix}_acl{i}"] = name
    return sql + f" AND shop_name IN ({ph})"


def _is_dpt_source(source: Optional[str]) -> bool:
    return str(source or "").strip().lower() in {"dpt", "zhz"}


def _dpt_empty_avg(start_date: datetime, end_date: datetime) -> Dict[str, Any]:
    return {
        "avgDailySales": "0.0",
        "prevAvgDailySales": "0.0",
        "growth": 0,
        "startDate": _fmt_date(start_date),
        "endDate": _fmt_date(end_date),
    }


@router.get("/gmv")
@cached_endpoint()
def gmv(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    source: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    merch = _norm_filter(merchandising)
    pers = _norm_filter(person)
    has_op = bool(merch) or bool(pers)
    now = _yesterday()
    year, month, day = now.year, now.month, now.day
    win_start, win_end = _date_window_or_default(startDate, endDate, datetime(year, month, 1), now)
    prev_start, prev_end = _previous_month_same_period_window(win_start, win_end)

    empty = {
        "gmvUsd": "0.00", "gmvCny": "0", "totalSales": 0, "totalProfitCny": "0",
        "gmvGrowth": 0, "salesGrowth": 0, "profitGrowth": 0,
        "usdToCnyRate": DEFAULT_CNY_RATE, "year": year, "month": month,
    }
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return empty

        if _is_dpt_source(source):
            dpt_now = datetime.now() - timedelta(days=2)
            d_start, d_end = _date_window_or_default(startDate, endDate, datetime(dpt_now.year, dpt_now.month, 1), dpt_now)
            d_prev_start, d_prev_end = _previous_month_same_period_window(d_start, d_end)
            rate_map = _fetch_exchange_rates(conn, sorted({d_start.year, d_end.year, d_prev_start.year, d_prev_end.year}))

            def get_dpt_sales(start, end):
                params: Dict[str, Any] = {
                    "sd": f"{_fmt_date(start)} 00:00:00",
                    "ed": f"{_fmt_date(end)} 23:59:59",
                }
                prefix = f"dpt{_fmt_date(start).replace('-', '')}"
                date_clause = _dpt_date_collect_clause(params, start, end, f"{prefix}date")
                cond = _dpt_condition(current_user, db, params, group_type, shop, prefix=prefix)
                row = conn.execute(text(f"""
                    SELECT
                        SUM(CAST(`Sales` AS UNSIGNED)) as vol,
                        SUM(CAST(`Sales_Revenue` AS DECIMAL(18,2))) as rev_cny
                    FROM dpt_sales
                    WHERE {date_clause} {cond}
                """), params).mappings().first()
                return {
                    "vol": _to_int(row["vol"]) if row else 0,
                    "revCny": _to_float(row["rev_cny"]) if row else 0.0,
                }

            try:
                curr = get_dpt_sales(d_start, d_end)
                prev = get_dpt_sales(d_prev_start, d_prev_end)
            except Exception as exc:
                print(f"[mwkj2:dpt] /gmv 降级为空: {exc}")
                curr = prev = {"vol": 0, "revCny": 0.0}

            usd_to_cny = ((rate_map.get(d_end.year) or {}).get(d_end.month) or {}).get("USD", {}).get("cny") or DEFAULT_CNY_RATE
            curr_usd = curr["revCny"] / usd_to_cny if curr["revCny"] else 0.0
            prev_usd = prev["revCny"] / usd_to_cny if prev["revCny"] else 0.0
            return {
                "gmvUsd": f"{curr_usd:.2f}",
                "gmvCny": f"{curr['revCny']:.0f}",
                "totalSales": curr["vol"],
                "totalProfitCny": "0",
                "gmvGrowth": _growth(curr_usd, prev_usd),
                "salesGrowth": _growth(curr["vol"], prev["vol"]),
                "profitGrowth": 0,
                "usdToCnyRate": usd_to_cny,
                "year": d_end.year,
                "month": d_end.month,
            }

        rate_map = _fetch_exchange_rates(conn, sorted({win_start.year, win_end.year, prev_start.year, prev_end.year}))

        def fetch_sales(start, end):
            params: Dict[str, Any] = {}
            params["sd"] = f"{_fmt_date(start)} 00:00:00"
            params["ed"] = f"{_fmt_date(end)} 23:59:59"
            cond = _scope_and_group(sid_filter, params, group_type)
            shop_sql = ""
            if shop:
                shop_sql = " AND sale_all.shop_name = :shop"
                params["shop"] = shop
            
            op_join = " LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if has_op else ""
            shop_sql += _op_narrow(params, merch, pers, "s.Merchandising", "s.person_in_charge")
            rows = conn.execute(text(f"""
                SELECT sale_all.currency, YEAR(order_time) as year, MONTH(order_time) as month,
                       SUM(Revenue) as rev, SUM(Sales) as vol
                FROM sale_all{op_join}
                WHERE order_time >= :sd AND order_time <= :ed {cond}{shop_sql}
                GROUP BY sale_all.currency, year, month
            """), params).mappings().all()
            return rows

        def fetch_profits(start, end):
            params: Dict[str, Any] = {}
            params["sd"] = f"{_fmt_date(start)} 00:00:00"
            params["ed"] = f"{_fmt_date(end)} 23:59:59"
            mcond = ""
            if group_type == "jp":
                mcond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', params, 'mteam', JP_GROUPS)}"
            elif group_type == "ph":
                mcond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', params, 'mteam', PH_REPORTING_GROUPS)}"
            mcond += _sid_in_clause(sid_filter, params, "m.sid", "mscope")
            shop_sql = ""
            if shop:
                shop_sql = " AND m.shop = :mshop"
                params["mshop"] = shop
            
            op_join = " LEFT JOIN amz_shop_list s ON m.sid = s.sid" if has_op else ""
            shop_sql += _op_narrow(params, merch, pers, "s.Merchandising", "s.person_in_charge", prefix="mop")
            rows = conn.execute(text(f"""
                SELECT m.Currency as c, YEAR(m.datetime) as year, MONTH(m.datetime) as month, SUM(m.Gross_profit) as p
                FROM margin m{op_join}
                WHERE m.datetime >= :sd AND m.datetime <= :ed {mcond}{shop_sql}
                GROUP BY c, year, month
            """), params).mappings().all()
            return rows

        curr_sales = fetch_sales(win_start, win_end)
        prev_sales = fetch_sales(prev_start, prev_end)
        curr_profits = fetch_profits(win_start, win_end)
        prev_profits = fetch_profits(prev_start, prev_end)

        def calc(sales, profits):
            usd = cny = vol = profit_cny = 0.0
            for s in sales:
                usd += _convert_currency(s["rev"], s["currency"], "USD", rate_map, _to_int(s["year"]), _to_int(s["month"]))
                cny += _convert_currency(s["rev"], s["currency"], "CNY", rate_map, _to_int(s["year"]), _to_int(s["month"]))
                vol += _to_int(s["vol"])
            for p in profits:
                profit_cny += _convert_currency(p["p"], p["c"], "CNY", rate_map, _to_int(p["year"]), _to_int(p["month"]))
            return {"usd": usd, "cny": cny, "vol": vol, "profitCny": profit_cny}

        curr = calc(curr_sales, curr_profits)
        prev = calc(prev_sales, prev_profits)
        usd_to_cny = ((rate_map.get(win_end.year) or {}).get(win_end.month) or {}).get("USD", {}).get("cny") or DEFAULT_CNY_RATE

        return {
            "gmvUsd": f"{curr['usd']:.2f}",
            "gmvCny": f"{curr['cny']:.0f}",
            "totalSales": int(curr["vol"]),
            "totalProfitCny": f"{curr['profitCny']:.0f}",
            "gmvGrowth": _growth(curr["usd"], prev["usd"]),
            "salesGrowth": _growth(curr["vol"], prev["vol"]),
            "profitGrowth": _growth(curr["profitCny"], prev["profitCny"]),
            "usdToCnyRate": usd_to_cny,
            "year": win_end.year, "month": win_end.month,
        }






@router.get("/avg-daily-sales-7days")
@cached_endpoint()
def avg_daily_sales_7days(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    source: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    default_end = (datetime.now() - timedelta(days=2)) if _is_dpt_source(source) else _yesterday()
    default_start = default_end - timedelta(days=6)
    start_date, end_date = _date_window_or_default(startDate, endDate, default_start, default_end)
    p_start, p_end = _previous_same_length_window(start_date, end_date)
    days = max(1, (end_date.date() - start_date.date()).days + 1)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return _dpt_empty_avg(start_date, end_date)

        if _is_dpt_source(source):
            def get_dpt_sales(s, e):
                params: Dict[str, Any] = {"sd": f"{_fmt_date(s)} 00:00:00", "ed": f"{_fmt_date(e)} 23:59:59"}
                prefix = f"dptavg{_fmt_date(s).replace('-', '')}"
                date_clause = _dpt_date_collect_clause(params, s, e, f"{prefix}date")
                cond = _dpt_condition(current_user, db, params, group_type, shop, prefix=prefix)
                row = conn.execute(text(f"""
                    SELECT SUM(CAST(`Sales` AS UNSIGNED)) as total
                    FROM dpt_sales
                    WHERE {date_clause} {cond}
                """), params).mappings().first()
                return _to_int(row["total"]) if row else 0

            try:
                total = get_dpt_sales(start_date, end_date)
                prev_total = get_dpt_sales(p_start, p_end)
            except Exception as exc:
                print(f"[mwkj2:dpt] /avg-daily-sales-7days 降级为空: {exc}")
                return _dpt_empty_avg(start_date, end_date)
            avg = total / days
            prev_avg = prev_total / days
            growth = f"{((avg - prev_avg) / prev_avg * 100):.1f}" if prev_avg > 0 else 0
            return {
                "avgDailySales": f"{avg:.1f}",
                "prevAvgDailySales": f"{prev_avg:.1f}",
                "growth": growth,
                "startDate": _fmt_date(start_date),
                "endDate": _fmt_date(end_date),
            }

        merch = _norm_filter(merchandising)
        pers = _norm_filter(person)
        has_op_filter = bool(merch) or bool(pers)
        
        op_join = " LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if has_op_filter else ""

        def get_sales(s, e):
            params: Dict[str, Any] = {"sd": f"{_fmt_date(s)} 00:00:00", "ed": f"{_fmt_date(e)} 23:59:59"}
            cond = _scope_and_group(sid_filter, params, group_type)
            shop_sql = ""
            if shop:
                shop_sql = " AND sale_all.shop_name = :shop"
                params["shop"] = shop
            
            if merch:
                shop_sql += " AND s.Merchandising = :opmerch"
                params["opmerch"] = merch
            if pers:
                shop_sql += " AND s.person_in_charge = :opperson"
                params["opperson"] = pers
            row = conn.execute(text(f"""
                SELECT SUM(Sales) as total FROM sale_all{op_join}
                WHERE order_time >= :sd AND order_time <= :ed {cond}{shop_sql}
            """), params).mappings().first()
            return _to_int(row["total"]) if row else 0

        total = get_sales(start_date, end_date)
        prev_total = get_sales(p_start, p_end)
        avg = total / days
        prev_avg = prev_total / days
        growth = f"{((avg - prev_avg) / prev_avg * 100):.1f}" if prev_avg > 0 else 0
        return {
            "avgDailySales": f"{avg:.1f}",
            "prevAvgDailySales": f"{prev_avg:.1f}",
            "growth": growth,
            "startDate": _fmt_date(start_date),
            "endDate": _fmt_date(end_date),
        }






@router.get("/local-inventory")
@cached_endpoint()
def local_inventory(
    group_type: Optional[str] = None,
    source: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if not _is_dpt_source(source):
        return {"error": "Invalid source"}
    params: Dict[str, Any] = {}
    platform = ""
    if group_type == "jp":
        platform = " AND LOWER(cangku_name) LIKE '%temu%'"
    elif group_type == "ph":
        platform = " AND LOWER(cangku_name) LIKE '%shein%'"
    else:
        platform = " AND (LOWER(cangku_name) LIKE '%temu%' OR LOWER(cangku_name) LIKE '%shein%')"

    
    
    if not is_admin(current_user):
        return {"inventory": 0}

    eng = _get_engine()
    try:
        with connect_with_retry(eng) as conn:
            row = conn.execute(text(f"""
                SELECT SUM(CAST(NULLIF(product_valid_num, '') AS UNSIGNED)) as inventory
                FROM cangku
                WHERE cangku_name LIKE '%本地%' {platform}
            """), params).mappings().first()
            return {"inventory": _to_int(row["inventory"]) if row else 0}
    except Exception as exc:
        print(f"[mwkj2:dpt] /local-inventory 降级为空: {exc}")
        return {"inventory": 0}






def _month_default_range():
    now = _yesterday()
    sd = date(now.year, now.month, 1)
    last = _month_last_day(now.year, now.month)
    ed = date(now.year, now.month, last)
    return f"{_fmt_date(sd)} 00:00:00", f"{_fmt_date(ed)} 23:59:59"


def _parse_date_floor(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip().replace("/", "-")[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def _date_window_or_default(
    start_date: Optional[str],
    end_date: Optional[str],
    default_start: datetime,
    default_end: datetime,
) -> tuple[datetime, datetime]:
    start = _parse_date_floor(start_date) or default_start
    end = _parse_date_floor(end_date) or default_end
    if end < start:
        start, end = end, start
    return start, end


def _previous_same_length_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    days = max(1, (end.date() - start.date()).days + 1)
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    return prev_start, prev_end


def _previous_month_same_period_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    def shift_prev_month(value: datetime) -> datetime:
        year = value.year
        month = value.month - 1
        if month == 0:
            year -= 1
            month = 12
        day = min(value.day, _month_last_day(year, month))
        return value.replace(year=year, month=month, day=day)

    prev_start = shift_prev_month(start)
    prev_end = shift_prev_month(end)
    if prev_end < prev_start:
        days = max(1, (end.date() - start.date()).days + 1)
        prev_end = prev_start + timedelta(days=days - 1)
    return prev_start, prev_end


def _portal_operator_scope(conn, sid_filter, current_user: User, db: Session) -> Dict[str, Any]:
    name = (current_user.full_name or current_user.username or "").strip()
    if is_admin(current_user):
        return {"role": "admin", "name": name or "管理员", "members": []}

    members = _owner_ph_member_names(conn, sid_filter, name)
    if len(members) > 1:
        return {"role": "leader", "name": name, "members": members}

    if not name:
        return {"role": "operator", "name": "", "members": []}
    return {"role": "operator", "name": name, "members": [name]}


def _portal_ops_scope_clause(scope: Dict[str, Any], params: Dict[str, Any], col: str, prefix: str) -> str:
    names = scope.get("members") or []
    if scope.get("role") == "admin":
        return ""
    if not names:
        return " AND 1=0"
    return f" AND {col} IN ({_in_clause(names, params, prefix)})"


def _portal_ops_period_totals(conn, sid_filter, scope: Dict[str, Any], start: date, end: date, rate_map: Dict, *, sales=True, profit=True) -> Dict[str, float]:
    params: Dict[str, Any] = {
        "sd": f"{_fmt_date(start)} 00:00:00",
        "ed": f"{_fmt_date(end)} 23:59:59",
    }
    sale_scope = _sid_in_clause(sid_filter, params, "sale_all.sid", "salescope")
    sale_scope += _portal_ops_scope_clause(scope, params, "s.Merchandising", "saleop")
    sale_join = "JOIN amz_shop_list s ON sale_all.sid = s.sid" if scope.get("role") != "admin" else ""
    rows = conn.execute(text(f"""
        SELECT sale_all.currency AS currency,
               YEAR(sale_all.order_time) AS year,
               MONTH(sale_all.order_time) AS month,
               SUM(sale_all.Revenue) AS revenue,
               SUM(sale_all.Sales) AS units
        FROM sale_all
        {sale_join}
        WHERE sale_all.order_time >= :sd AND sale_all.order_time <= :ed
          {sale_scope}
        GROUP BY sale_all.currency, year, month
    """), params).mappings().all() if sales else []

    sales_usd = 0.0
    units = 0.0
    for r in rows:
        y = _to_int(r.get("year"))
        m = _to_int(r.get("month"))
        sales_usd += _convert_currency(r.get("revenue"), r.get("currency"), "USD", rate_map, y, m)
        units += _to_float(r.get("units"))

    profit_params: Dict[str, Any] = {
        "sd": f"{_fmt_date(start)} 00:00:00",
        "ed": f"{_fmt_date(end)} 23:59:59",
    }
    profit_scope = _sid_in_clause(sid_filter, profit_params, "m.sid", "profitscope")
    profit_scope += _portal_ops_scope_clause(scope, profit_params, "s.Merchandising", "profitop")
    profit_join = "JOIN amz_shop_list s ON m.sid = s.sid" if scope.get("role") != "admin" else ""
    profit_rows = conn.execute(text(f"""
        SELECT m.Currency AS currency,
               YEAR(m.datetime) AS year,
               MONTH(m.datetime) AS month,
               SUM(m.Gross_profit) AS profit
        FROM margin m
        {profit_join}
        WHERE m.datetime >= :sd AND m.datetime <= :ed
          {profit_scope}
        GROUP BY m.Currency, year, month
    """), profit_params).mappings().all() if profit else []

    profit_cny = 0.0
    for r in profit_rows:
        y = _to_int(r.get("year"))
        m = _to_int(r.get("month"))
        profit_cny += _convert_currency(r.get("profit"), r.get("currency"), "CNY", rate_map, y, m)

    return {
        "sales_usd": round(sales_usd, 2),
        "profit_cny": round(profit_cny, 2),
        "units": int(round(units)),
    }


def _portal_ops_optional_growth(current, previous):
    return None if current is None or previous is None else _growth(current, previous)


def _portal_ops_year_totals(engine, db, sid_filter, scope, end, rate_map):
    """Bound each query to one month; reuse closed months across web workers.

    Cache identity includes resolved ACL and exchange rates, never just user ID.
    The final comparison month is always recomputed (including last year's).
    Each cache miss owns a short connection so a failed optional query cannot
    leave the homepage or the other year's transaction invalidated.
    """
    import hashlib
    from perf_cache import _shared_endpoint_get, _shared_endpoint_put, _SHARED_MISS

    totals = {"sales_usd": 0.0, "profit_cny": 0.0, "units": 0}
    try:
        for month in range(1, end.month + 1):
            start = date(end.year, month, 1)
            closed = month < end.month
            finish = date(end.year, month + 1, 1) - timedelta(days=1) if closed else end
            key_data = ["ops-home-month-v1", sorted(map(str, sid_filter)) if sid_filter is not None else None,
                        scope.get("role"), sorted(scope.get("members") or []),
                        str(start), str(finish), sorted((str(k), str(v)) for k, v in rate_map.items())]
            key = hashlib.sha256(json.dumps(key_data, ensure_ascii=False).encode()).hexdigest()
            part = _shared_endpoint_get(db, key) if closed else _SHARED_MISS
            if part is _SHARED_MISS:
                with connect_with_retry(engine) as conn:
                    part = _portal_ops_period_totals(conn, sid_filter, scope, start, finish, rate_map)
                if closed:
                    _shared_endpoint_put(db, key, "portal_ops_closed_month", 86400, part)
            for field in totals:
                totals[field] += part[field]
        return totals
    except (SQLAlchemyError, TimeoutError) as exc:
        _logger.warning("event=portal_ops.annual_unavailable year=%s error_type=%s", end.year, type(exc).__name__)
        return {field: None for field in totals}


def _portal_ops_daily_trend(conn, sid_filter, scope: Dict[str, Any], start: date, end: date, rate_map: Dict) -> List[Dict[str, Any]]:
    days: Dict[str, Dict[str, Any]] = {}
    cur = start
    while cur <= end:
        key = _fmt_date(cur)
        days[key] = {"date": key, "label": f"{cur.month}/{cur.day}", "sales_usd": 0.0, "profit_cny": 0.0, "units": 0}
        cur += timedelta(days=1)

    params: Dict[str, Any] = {
        "sd": f"{_fmt_date(start)} 00:00:00",
        "ed": f"{_fmt_date(end)} 23:59:59",
    }
    sale_scope = _sid_in_clause(sid_filter, params, "sale_all.sid", "trendsalescope")
    sale_scope += _portal_ops_scope_clause(scope, params, "s.Merchandising", "trendop")
    sale_join = "LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if scope.get("role") != "admin" else ""
    sales_rows = conn.execute(text(f"""
        SELECT DATE(sale_all.order_time) AS d,
               sale_all.currency AS currency,
               YEAR(sale_all.order_time) AS year,
               MONTH(sale_all.order_time) AS month,
               SUM(sale_all.Revenue) AS revenue,
               SUM(sale_all.Sales) AS units
        FROM sale_all
        {sale_join}
        WHERE sale_all.order_time >= :sd AND sale_all.order_time <= :ed
          {sale_scope}
        GROUP BY d, sale_all.currency, year, month
    """), params).mappings().all()

    for r in sales_rows:
        key = _fmt_date(r.get("d"))
        if key not in days:
            continue
        y = _to_int(r.get("year"))
        m = _to_int(r.get("month"))
        days[key]["sales_usd"] += _convert_currency(r.get("revenue"), r.get("currency"), "USD", rate_map, y, m)
        days[key]["units"] += int(round(_to_float(r.get("units"))))

    profit_params: Dict[str, Any] = {
        "sd": f"{_fmt_date(start)} 00:00:00",
        "ed": f"{_fmt_date(end)} 23:59:59",
    }
    profit_scope = _sid_in_clause(sid_filter, profit_params, "m.sid", "trendprofitscope")
    profit_scope += _portal_ops_scope_clause(scope, profit_params, "s.Merchandising", "trendprofitop")
    profit_join = "LEFT JOIN amz_shop_list s ON m.sid = s.sid" if scope.get("role") != "admin" else ""
    profit_rows = conn.execute(text(f"""
        SELECT DATE(m.datetime) AS d,
               m.Currency AS currency,
               YEAR(m.datetime) AS year,
               MONTH(m.datetime) AS month,
               SUM(m.Gross_profit) AS profit
        FROM margin m
        {profit_join}
        WHERE m.datetime >= :sd AND m.datetime <= :ed
          {profit_scope}
        GROUP BY d, m.Currency, year, month
    """), profit_params).mappings().all()

    for r in profit_rows:
        key = _fmt_date(r.get("d"))
        if key not in days:
            continue
        y = _to_int(r.get("year"))
        m = _to_int(r.get("month"))
        days[key]["profit_cny"] += _convert_currency(r.get("profit"), r.get("currency"), "CNY", rate_map, y, m)

    for item in days.values():
        item["sales_usd"] = round(item["sales_usd"], 2)
        item["profit_cny"] = round(item["profit_cny"], 2)
    return list(days.values())


def _portal_ops_ads_risk(conn, sid_filter, scope: Dict[str, Any]) -> Dict[str, Any]:
    try:
        params: Dict[str, Any] = {}
        scope_sql = _sid_in_clause(sid_filter, params, "s.sid", "adscope")
        scope_sql += _portal_ops_scope_clause(scope, params, "s.Merchandising", "adop")
        row = conn.execute(text(f"""
            SELECT
              COUNT(*) AS pending_count,
              SUM(CASE
                    WHEN COALESCE(r.risk_status, '') LIKE '%高 ACOS%'
                      OR COALESCE(r.risk_status, '') LIKE '%高ACOS%'
                      OR COALESCE(r.business_tier, '') LIKE '%高%'
                    THEN 1 ELSE 0
                  END) AS high_acos_count
            FROM ad_bid_tier_snapshot_v2 r
            LEFT JOIN amz_shop_list s ON r.shop_name COLLATE utf8mb4_0900_ai_ci = s.Shop_Name
            WHERE r.snapshot_date = (SELECT MAX(snapshot_date) FROM ad_bid_tier_snapshot_v2)
              AND NOT (COALESCE(r.business_tier, '') LIKE '%正常竞价%')
              {scope_sql}
        """), params).mappings().first()
        return {
            "pending_count": _to_int(row.get("pending_count") if row else 0),
            "high_acos_count": _to_int(row.get("high_acos_count") if row else 0),
        }
    except Exception as exc:
        _logger.warning("event=portal_ops.ads_unavailable error_type=%s", type(exc).__name__)
        return {"pending_count": None, "high_acos_count": None, "available": False}


def _portal_ops_inventory_risk(conn, sid_filter, scope: Dict[str, Any], yesterday: date) -> int:
    try:
        start30 = yesterday - timedelta(days=29)
        params: Dict[str, Any] = {
            "normal": "正常",
            "sd": f"{_fmt_date(start30)} 00:00:00",
            "ed": f"{_fmt_date(yesterday)} 23:59:59",
        }
        scope_sql = _sid_in_clause(sid_filter, params, "s.sid", "invscope")
        scope_sql += _portal_ops_scope_clause(scope, params, "s.Merchandising", "invop")
        row = conn.execute(text(f"""
            WITH base AS (
              SELECT s.sid,
                     s.Merchandising,
                     COALESCE(l.local_sku, l.sku, l.asin) AS sku_key,
                     MAX(COALESCE(f.available_quantity, 0)) AS available_qty,
                     MAX(COALESCE(f.inbound_working_quantity, 0)
                       + COALESCE(f.inbound_shipped_quantity, 0)
                       + COALESCE(f.inbound_receiving_quantity, 0)) AS inbound_qty,
                     MAX(COALESCE(f.afn_total_quantity, 0)) AS total_qty
              FROM listing l
              JOIN amz_shop_list s ON l.sid = s.sid
              LEFT JOIN fba f ON f.sid = l.sid AND f.asin = l.asin
              WHERE COALESCE(s.Store_status, '') = :normal
                AND TRIM(COALESCE(l.local_sku, l.sku, l.asin, '')) <> ''
                {scope_sql}
              GROUP BY s.sid, s.Merchandising, sku_key
            ),
            sales AS (
              SELECT sid,
                     COALESCE(local_sku, sku, asin) AS sku_key,
                     SUM(CASE WHEN order_time >= DATE_SUB(:ed, INTERVAL 6 DAY) THEN Sales ELSE 0 END) AS sales_7d,
                     SUM(Sales) AS sales_30d
              FROM sale_all
              WHERE order_time >= :sd AND order_time <= :ed
              GROUP BY sid, sku_key
            )
            SELECT COUNT(*) AS risk_count
            FROM base b
            LEFT JOIN sales a ON a.sid = b.sid AND a.sku_key = b.sku_key
            WHERE (
              COALESCE(a.sales_7d, 0) > 0
              AND COALESCE(b.available_qty, 0) / NULLIF(COALESCE(a.sales_7d, 0) / 7, 0) <= 14
            ) OR (
              COALESCE(b.total_qty, 0) > 0
              AND COALESCE(a.sales_30d, 0) <= 0
            ) OR (
              COALESCE(b.total_qty, 0) > 0
              AND COALESCE(a.sales_7d, 0) > 0
              AND COALESCE(b.total_qty, 0) / NULLIF(COALESCE(a.sales_7d, 0) / 7, 0) >= 120
            )
        """), params).mappings().first()
        return _to_int(row.get("risk_count") if row else 0)
    except Exception as exc:
        print(f"[portal-ops-summary] inventory risk skipped: {exc}")
        return 0


def _empty_portal_ops_restock_summary(snapshot_date: str = "", *, reason: str = "no_snapshot") -> Dict[str, Any]:
    return {
        "available": False,
        "metrics": metrics_payload(snapshot_date, available=False, reason=reason),
        "snapshot_date": snapshot_date,
        "sku_count": None,
        "pending_count": None,
        "stockout_risk_sku": None,
        "suggested_total_qty": None,
        "suggested_air_qty": None,
        "suggested_kahang_qty": None,
        "suggested_sea_qty": None,
        "month_profit_impact": None,
    }


def _portal_ops_restock_summary(conn, sid_filter, current_user: User, db: Session) -> Dict[str, Any]:
    try:
        
        
        try:
            require_restock_snapshot_access(current_user=current_user, db=db)
        except HTTPException as exc:
            if exc.status_code == 403:
                return _empty_portal_ops_restock_summary(reason="permission_denied")
            raise
        allowed_operator_names = _resolve_restock_operator_scope(current_user, db)
        params: Dict[str, Any] = {}
        scope_sql = _restock_scope_sql(sid_filter, params, "t")
        operator_scope_sql = _restock_operator_scope_sql(allowed_operator_names, params, "t")
        from restock_board.read_budget import snapshot_read_budget
        with snapshot_read_budget(conn):
            metrics = load_metrics(conn, scope_sql=scope_sql + operator_scope_sql, params=params)
        summary = metrics["summary"]
        return {
            "available": metrics["available"], "metrics": metrics,
            "snapshot_date": metrics["snapshotDate"],
            "sku_count": summary["skuCount"], "pending_count": summary["needProcessSku"],
            
            
            "stockout_risk_sku": summary["gapSku"],
            "suggested_total_qty": summary["suggestedTotalQty"],
            "suggested_air_qty": summary["suggestedAirQty"],
            "suggested_kahang_qty": summary["suggestedKahangQty"],
            "suggested_sea_qty": summary["suggestedSeaQty"],
        }
    except Exception as exc:
        print(f"[portal-ops-summary] restock summary skipped: {exc}")
        return _empty_portal_ops_restock_summary(reason="source_error")


def _portal_ops_opening_risk(conn, scope: Dict[str, Any], today: date) -> Dict[str, int]:
    try:
        people = None if scope.get("role") == "admin" else _clean_dev_people(scope.get("members") or [])
        series = _load_dev_daily_series(conn, people)
        if not series:
            return {"pending_count": 0, "target_gap": 0, "diagnostic_count": 0}
        payload = _build_dev_daily_payload(series, people, ref_date=today)
        kpi = payload.get("kpi") or {}
        target_gap = max(0, _to_int(kpi.get("yesterday_plan")) - _to_int(kpi.get("yesterday_done")))
        return {
            "pending_count": target_gap,
            "target_gap": target_gap,
            "diagnostic_count": 0,
        }
    except Exception as exc:
        print(f"[portal-ops-summary] opening risk skipped: {exc}")
        return {"pending_count": 0, "target_gap": 0, "diagnostic_count": 0}


def _ops_group_tone(count: int, danger_threshold: int = 10) -> str:
    if count >= danger_threshold:
        return "danger"
    if count > 0:
        return "warning"
    return "success"


def _build_portal_ops_action_groups(
    ads: Dict[str, Any],
    restock: Dict[str, Any],
    unit_delta: int,
    opening: Dict[str, int],
) -> List[Dict[str, Any]]:
    ads_pending = _to_int(ads.get("pending_count"))
    ads_available = ads.get("available", True)
    high_acos = _to_int(ads.get("high_acos_count"))
    restock_count = _to_int(restock.get("pending_count"))
    restock_available = restock.get("available", True)
    restock_metrics = restock.get("metrics") or metrics_payload(restock.get("snapshot_date"))
    restock_summary = restock_metrics["summary"]
    restock_denied = restock_metrics.get("reason") == "permission_denied"
    restock_suggested_total = _to_int(restock.get("suggested_total_qty"))
    if restock_denied:
        restock_title, restock_subtitle = "暂无备货查看权限", "当前账号无备货快照访问权限"
    elif not restock_available:
        restock_title, restock_subtitle = "备货统计暂不可用", "查询失败，不代表没有风险"
    elif restock_count:
        restock_title = f"铺货备货待处理 {restock_count} 行"
        restock_subtitle = f"FBA无可售 {restock_summary['fbaZeroSku']} / 有货不足15天 {restock_summary['lowCoverSku']} / 建议 {restock_suggested_total} 件"
    else:
        restock_title, restock_subtitle = "铺货备货暂无待处理", "暂无符合处理口径的商品行；待核项可单独查看"
    store_count = abs(_to_int(unit_delta)) if _to_int(unit_delta) < 0 else 0
    opening_count = _to_int(opening.get("pending_count"))
    opening_gap = _to_int(opening.get("target_gap"))
    opening_diagnostic = _to_int(opening.get("diagnostic_count"))

    return [
        {
            "key": "ads",
            "tone": _ops_group_tone(ads_pending) if ads_available else "warning",
            "tag": "广告",
            "count": ads_pending if ads_available else None,
            "title": (f"广告需处理 {ads_pending} 项" if ads_pending else "广告暂无异常") if ads_available else "广告风险暂不可用",
            "subtitle": "查询失败，请稍后刷新；不代表没有风险" if not ads_available else (
                f"高 ACOS {high_acos} / 待调价 {ads_pending}"
                if ads_pending
                else "暂无高 ACOS 或待调价广告"
            ),
            "action": "进入",
            "route": "/amz/merchandising",
        },
        {
            "key": "restock",
            "tone": _ops_group_tone(restock_count, danger_threshold=20) if restock_available else "warning",
            "tag": "备货",
            "count": restock_count if restock_available else None,
            "title": restock_title,
            "subtitle": restock_subtitle,
            "action": "进入",
            "route": "" if restock_denied else "/ops-terminal/restock-snapshot?risk=pending" + (
                f"&date={restock_metrics['snapshotDate']}" if restock_metrics.get("snapshotDate") else ""
            ),
        },
        {
            "key": "store",
            "tone": _ops_group_tone(store_count),
            "tag": "店铺运营",
            "count": store_count,
            "title": f"店铺运营需处理 {store_count} 项" if store_count else "店铺运营暂无异常",
            "subtitle": (
                f"昨日销量较前日减少 {store_count} 单"
                if store_count
                else "暂无销售下滑异常"
            ),
            "action": "进入",
            "route": "/amz/merchandising",
        },
        {
            "key": "opening",
            "tone": _ops_group_tone(opening_count),
            "tag": "开品",
            "count": opening_count,
            "title": f"开品需处理 {opening_count} 项" if opening_count else "开品暂无异常",
            "subtitle": (
                f"目标差额 {opening_gap} / 新品诊断异常 {opening_diagnostic}"
                if opening_count
                else "暂无开品目标差额"
            ),
            "action": "进入",
            "route": "/amz/bi",
        },
    ]


def _portal_ops_business_day() -> date:
    """A dependency value also joins the endpoint cache key at Beijing midnight."""
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


@router.get("/portal/ops-home-summary")
@cached_endpoint(ttl=600, shared=True, share_admin=False, version=RESTOCK_METRICS_VERSION)
def portal_ops_home_summary(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    business_day: date = Depends(_portal_ops_business_day),
):
    today = business_day if isinstance(business_day, date) else _portal_ops_business_day()
    yesterday = today - timedelta(days=1)
    trend_start = yesterday - timedelta(days=6)
    month_start = date(yesterday.year, yesterday.month, 1)
    year_start = date(yesterday.year, 1, 1)
    prev_year_start = date(yesterday.year - 1, 1, 1)
    try:
        prev_year_same_day = yesterday.replace(year=yesterday.year - 1)
    except ValueError:
        prev_year_same_day = date(yesterday.year - 1, 2, 28)
    prev_day = yesterday - timedelta(days=1)
    prev_month_start, prev_month_end = _previous_month_same_period_window(
        datetime.combine(month_start, datetime.min.time()),
        datetime.combine(yesterday, datetime.min.time()),
    )

    years = sorted({
        trend_start.year,
        yesterday.year,
        prev_day.year,
        prev_month_start.year,
        prev_month_end.year,
        year_start.year,
        prev_year_start.year,
        prev_year_same_day.year,
    })
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {"enabled": False, "reason": "scope_empty"}

        scope = _portal_operator_scope(conn, sid_filter, current_user, db)
        if scope.get("role") != "admin" and not scope.get("members"):
            return {"enabled": False, "reason": "operator_not_found", "scope": scope}

        rate_map = _fetch_exchange_rates(conn, years)
        yesterday_totals = _portal_ops_period_totals(conn, sid_filter, scope, yesterday, yesterday, rate_map, profit=False)
        prev_day_totals = _portal_ops_period_totals(conn, sid_filter, scope, prev_day, prev_day, rate_map, profit=False)
        month_totals = _portal_ops_period_totals(conn, sid_filter, scope, month_start, yesterday, rate_map, sales=False)
        prev_month_totals = _portal_ops_period_totals(
            conn,
            sid_filter,
            scope,
            prev_month_start.date(),
            prev_month_end.date(),
            rate_map, sales=False,
        )
        trend = _portal_ops_daily_trend(conn, sid_filter, scope, trend_start, yesterday, rate_map)
        ads = _portal_ops_ads_risk(conn, sid_filter, scope)
        restock = _portal_ops_restock_summary(conn, sid_filter, current_user, db)
        opening = _portal_ops_opening_risk(conn, scope, today)

    year_totals = _portal_ops_year_totals(eng, db, sid_filter, scope, yesterday, rate_map)
    prev_year_totals = _portal_ops_year_totals(eng, db, sid_filter, scope, prev_year_same_day, rate_map)

    unit_delta = yesterday_totals["units"] - prev_day_totals["units"]
    action_groups = _build_portal_ops_action_groups(ads, restock, unit_delta, opening)
    inventory_risk = _to_int(restock.get("pending_count")) if restock.get("available", True) else None
    actions: List[Dict[str, Any]] = []
    if ads.get("available") is False:
        actions.append({
            "tone": "warning", "tag": "广告", "title": "广告风险暂不可用",
            "subtitle": "查询失败，不代表没有风险，请稍后刷新", "action": "查看",
        })
    elif _to_int(ads.get("high_acos_count")) > 0:
        actions.append({
            "tone": "warning",
            "tag": "广告",
            "title": f"高 ACOS 产品 {ads['high_acos_count']}",
            "subtitle": "检查高花费低转化的广告产品",
            "action": "降竞价",
        })
    if inventory_risk is None:
        actions.append({
            "tone": "warning", "tag": "备货", "title": "备货统计暂不可用",
            "subtitle": "当前未取得正式快照统计，不能判断为无风险", "action": "查看",
        })
    if inventory_risk is not None and inventory_risk > 0:
        actions.append({
            "tone": "danger",
            "tag": "备货",
            "title": f"铺货备货待处理 {inventory_risk} 行",
            "subtitle": f"快照 {restock['snapshot_date']} / 建议合计 {restock['suggested_total_qty']} 件",
            "action": "看备货",
        })
    if unit_delta < 0:
        actions.append({
            "tone": "info",
            "tag": "店铺",
            "title": f"昨日销量减少 {abs(unit_delta)} 单",
            "subtitle": "对比前日，建议核查店铺与广告波动",
            "action": "查看",
        })
    if opening.get("pending_count", 0) > 0:
        actions.append({
            "tone": "warning",
            "tag": "开品",
            "title": f"开品目标差额 {opening['target_gap']}",
            "subtitle": "对比昨日开品计划与完成数",
            "action": "看开品",
        })
    if not actions:
        actions.append({
            "tone": "success",
            "tag": "运营",
            "title": "昨日核心指标正常",
            "subtitle": "暂无需要优先处理的风险项",
            "action": "继续观察",
        })

    restock_metrics = restock.get("metrics") or metrics_payload(restock.get("snapshot_date"))
    statistics_generated_at = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "enabled": True,
        "updated_at": statistics_generated_at,
        "statistics_generated_at": statistics_generated_at,
        "cache_ttl_seconds": 600,
        "restock": restock_metrics,
        "scope": scope,
        "range": {
            "yesterday": _fmt_date(yesterday),
            "sales_through_date": _fmt_date(yesterday),
            "trend_start": _fmt_date(trend_start),
            "trend_end": _fmt_date(yesterday),
            "month_start": _fmt_date(month_start),
        },
        "kpis": {
            "yesterday_sales_usd": yesterday_totals["sales_usd"],
            "yesterday_sales_growth": _growth(yesterday_totals["sales_usd"], prev_day_totals["sales_usd"]),
            "yesterday_units": yesterday_totals["units"],
            "yesterday_units_delta": unit_delta,
            "month_profit_cny": month_totals["profit_cny"],
            "month_profit_growth": _growth(month_totals["profit_cny"], prev_month_totals["profit_cny"]),
            "year_sales_usd": year_totals["sales_usd"],
            "year_sales_yoy": _portal_ops_optional_growth(year_totals["sales_usd"], prev_year_totals["sales_usd"]),
            "year_profit_cny": year_totals["profit_cny"],
            "year_profit_yoy": _portal_ops_optional_growth(year_totals["profit_cny"], prev_year_totals["profit_cny"]),
            "ads_pending_count": ads["pending_count"],
            "high_acos_count": ads["high_acos_count"],
            "inventory_risk_sku": inventory_risk,
            "restock_snapshot_date": restock["snapshot_date"],
            "restock_available": restock.get("available", True),
            "restock_generated_at_start": restock_metrics["generatedAtStart"],
            "restock_generated_at_end": restock_metrics["generatedAtEnd"],
            "restock_fba_zero_sku": restock_metrics["summary"]["fbaZeroSku"],
            "restock_low_cover_sku": restock_metrics["summary"]["lowCoverSku"],
            "restock_gap_sku": restock_metrics["summary"]["gapSku"],
            "restock_eta_unknown_sku": restock_metrics["summary"]["etaUnknownSku"],
            "restock_unestimable_sku": restock_metrics["summary"]["unestimableSku"],
            "restock_pending_sku": restock["pending_count"],
            "restock_stockout_risk_sku": restock["stockout_risk_sku"],
            "restock_suggested_total_qty": restock["suggested_total_qty"],
            "restock_suggested_air_qty": restock["suggested_air_qty"],
            "restock_suggested_kahang_qty": restock["suggested_kahang_qty"],
            "restock_suggested_sea_qty": restock["suggested_sea_qty"],
            "opening_pending_count": opening["pending_count"],
            "opening_target_gap": opening["target_gap"],
            "opening_diagnostic_count": opening["diagnostic_count"],
        },
        "trend": trend,
        "action_groups": action_groups,
        "actions": actions[:5],
    }


@router.get("/gmv-by-group")
@cached_endpoint()
def gmv_by_group(
    group_type: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    dimension: Optional[str] = None,
    shop: Optional[str] = None,
    source: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    merch = _norm_filter(merchandising)
    pers = _norm_filter(person)
    has_op = bool(merch) or bool(pers)
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []
        params: Dict[str, Any] = {}
        if startDate and endDate:
            params["sd"], params["ed"] = startDate, endDate
        else:
            params["sd"], params["ed"] = _month_default_range()

        if _is_dpt_source(source):
            try:
                date_clause = _dpt_date_collect_clause(params, params["sd"], params["ed"], "dptgroupdate")
                cond = _dpt_condition(current_user, db, params, group_type, shop, prefix="dptgroup")
                rows = conn.execute(text(f"""
                    SELECT shop_name as group_name, SUM(CAST(`Sales` AS UNSIGNED)) as total_sales
                    FROM dpt_sales
                    WHERE {date_clause} {cond}
                    GROUP BY shop_name
                """), params).mappings().all()
            except Exception as exc:
                print(f"[mwkj2:dpt] /gmv-by-group 降级为空: {exc}")
                return []
            out = [
                {"name": r["group_name"] or "未分配", "value": _to_int(r["total_sales"])}
                for r in rows
                if (r["group_name"] or "未分配") != "迈为"
            ]
            out.sort(key=lambda x: x["value"], reverse=True)
            return out

        
        group_by = "`group`"
        if dimension == "person":
            group_by = "Person_in_charge"
        elif dimension == "merchandising":
            group_by = "s.Merchandising"
        elif dimension == "shop":
            group_by = "sale_all.shop_name"

        
        need_join = (dimension == "merchandising") or has_op
        join_sql = "LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if need_join else ""
        cond = _scope_and_group(sid_filter, params, group_type)
        if shop:
            cond += " AND sale_all.shop_name = :shop"
            params["shop"] = shop
        cond += _op_narrow(params, merch, pers, "s.Merchandising", "s.person_in_charge")

        rows = conn.execute(text(f"""
            SELECT {group_by} as group_name, sale_all.currency, YEAR(order_time) as year, MONTH(order_time) as month, SUM(Revenue) as total_revenue
            FROM sale_all {join_sql}
            WHERE order_time >= :sd AND order_time <= :ed {cond}
            GROUP BY group_name, sale_all.currency, year, month
        """), params).mappings().all()

        rate_map = _fetch_exchange_rates(conn, list({r["year"] for r in rows}))
        gmv_map: Dict[str, float] = {}
        for r in rows:
            name = _aggregate_group_name(r["group_name"], dimension)
            usd = _convert_currency(r["total_revenue"], r["currency"], "USD", rate_map, r["year"], r["month"])
            gmv_map[name] = gmv_map.get(name, 0) + usd
        out = [{"name": n, "value": _round2(v)} for n, v in gmv_map.items() if n != "迈为"]
        out.sort(key=lambda x: x["value"], reverse=True)
        return out






@router.get("/sales-volume-by-group")
@cached_endpoint()
def sales_volume_by_group(
    group_type: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    dimension: Optional[str] = None,
    shop: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []
        params: Dict[str, Any] = {}
        if startDate and endDate:
            params["sd"], params["ed"] = startDate, endDate
        else:
            params["sd"], params["ed"] = _month_default_range()

        group_by = "`group`"
        if dimension == "person":
            group_by = "Person_in_charge"
        elif dimension == "merchandising":
            group_by = "s.Merchandising"
        elif dimension == "shop":
            group_by = "sale_all.shop_name"

        join_sql = "LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if dimension == "merchandising" else ""
        cond = _scope_and_group(sid_filter, params, group_type)
        if shop:
            cond += " AND sale_all.shop_name = :shop"
            params["shop"] = shop

        rows = conn.execute(text(f"""
            SELECT {group_by} as group_name, SUM(Sales) as total_sales
            FROM sale_all {join_sql}
            WHERE order_time >= :sd AND order_time <= :ed {cond}
            GROUP BY group_name
        """), params).mappings().all()
        out = [{"name": (r["group_name"] or "未分配"), "value": _to_int(r["total_sales"])} for r in rows]
        out = [x for x in out if x["name"] != "迈为"]
        out.sort(key=lambda x: x["value"], reverse=True)
        return out







def _prime_day_empty_payload(group_type: Optional[str]) -> Dict[str, Any]:
    event = date(2026, 6, 23)
    today = datetime.now().date()
    event_end = min(max(today - timedelta(days=1), event), event + timedelta(days=14))
    event_days = max(1, (event_end - event).days + 1)
    pre_start = event - timedelta(days=15)
    pre_end = event - timedelta(days=1)
    ly_start = date(event.year - 1, event.month, event.day)
    ly_end = ly_start + timedelta(days=event_days - 1)
    return {
        "eventDate": event.isoformat(),
        "groupType": group_type or "all",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "windows": [
            {"key": "pre15", "label": "会员日前15天", "start": pre_start.isoformat(), "end": pre_end.isoformat(), "days": 15},
            {"key": "event", "label": "会员日后已发生", "start": event.isoformat(), "end": event_end.isoformat(), "days": event_days},
            {"key": "lastYear", "label": "去年同期", "start": ly_start.isoformat(), "end": ly_end.isoformat(), "days": event_days},
        ],
        "totals": {"windows": {}, "liftVsPre": {}, "yoy": {}},
        "teams": [],
        "stores": [],
    }


def _prime_day_window_rows(
    conn,
    sid_filter,
    group_type: Optional[str],
    start: date,
    end: date,
    rate_map: Dict[int, Dict[int, Dict[str, Dict[str, float]]]],
) -> Dict[tuple[str, str], Dict[str, Any]]:
    params: Dict[str, Any] = {
        "sd": f"{start.isoformat()} 00:00:00",
        "ed": f"{end.isoformat()} 23:59:59",
    }
    team_expr_sales = "COALESCE(NULLIF(s.Marketing_Team, ''), NULLIF(sale_all.`group`, ''), '未分组')"
    shop_expr_sales = "COALESCE(NULLIF(s.Shop_Name, ''), NULLIF(sale_all.shop_name, ''), '未分配')"
    team_expr_profit = "COALESCE(NULLIF(s.Marketing_Team, ''), NULLIF(m.`group`, ''), '未分组')"
    shop_expr_profit = "COALESCE(NULLIF(s.Shop_Name, ''), NULLIF(m.shop, ''), '未分配')"

    def group_filter(expr: str, prefix: str, sid_column: str) -> str:
        gt = str(group_type or "").strip().lower()
        if gt == "jp":
            return ' AND ' + reporting_team_condition('jp', expr, sid_column, params, prefix, JP_GROUPS)
        if gt == "ph":
            return ' AND ' + reporting_team_condition('ph', expr, sid_column, params, prefix, PH_REPORTING_GROUPS)
        return ""

    sales_scope = _sid_in_clause(sid_filter, params, "sale_all.sid", "pds")
    profit_scope = _sid_in_clause(sid_filter, params, "m.sid", "pdm")
    sales_filter = group_filter(team_expr_sales, "pdst", "sale_all.sid")
    profit_filter = group_filter(team_expr_profit, "pdpt", "m.sid")

    sales_rows = conn.execute(text(f"""
        SELECT {team_expr_sales} AS team, {shop_expr_sales} AS shop_name,
               sale_all.currency AS currency, YEAR(sale_all.order_time) AS y,
               MONTH(sale_all.order_time) AS m, SUM(sale_all.Revenue) AS revenue,
               SUM(sale_all.Sales) AS sales
        FROM sale_all
        LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid
        WHERE sale_all.order_time >= :sd AND sale_all.order_time <= :ed
          {sales_scope}
          {sales_filter}
        GROUP BY team, shop_name, sale_all.currency, y, m
    """), params).mappings().all()

    profit_rows = conn.execute(text(f"""
        SELECT {team_expr_profit} AS team, {shop_expr_profit} AS shop_name,
               m.Currency AS currency, YEAR(m.datetime) AS y, MONTH(m.datetime) AS mo,
               SUM(m.Gross_profit) AS profit
        FROM margin m
        LEFT JOIN amz_shop_list s ON m.sid = s.sid
        WHERE m.datetime >= :sd AND m.datetime <= :ed
          {profit_scope}
          {profit_filter}
        GROUP BY team, shop_name, m.Currency, y, mo
    """), params).mappings().all()

    out: Dict[tuple[str, str], Dict[str, Any]] = {}

    def entry(team: Any, shop: Any) -> Dict[str, Any]:
        t = str(team or "未分组").strip() or "未分组"
        s = str(shop or "未分配").strip() or "未分配"
        return out.setdefault((t, s), {"team": t, "shop": s, "revenue_usd": 0.0, "sales": 0, "profit_cny": 0.0})

    for r in sales_rows:
        item = entry(r["team"], r["shop_name"])
        item["revenue_usd"] += _convert_currency(r["revenue"], r["currency"], "USD", rate_map, int(r["y"]), int(r["m"]))
        item["sales"] += _to_int(r["sales"])
    for r in profit_rows:
        item = entry(r["team"], r["shop_name"])
        item["profit_cny"] += _convert_currency(r["profit"], r["currency"] or "CNY", "CNY", rate_map, int(r["y"]), int(r["mo"]))

    return out


def _prime_day_metric_pack(base: Dict[str, Any], days: int) -> Dict[str, Any]:
    d = max(1, int(days or 1))
    return {
        "revenue_usd": _round2(base.get("revenue_usd", 0)),
        "sales": _to_int(base.get("sales", 0)),
        "profit_cny": _round2(base.get("profit_cny", 0)),
        "daily_revenue_usd": _round2(base.get("revenue_usd", 0) / d),
        "daily_sales": _round2(base.get("sales", 0) / d),
        "daily_profit_cny": _round2(base.get("profit_cny", 0) / d),
    }


def _prime_day_growth(curr: Dict[str, Any], base: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "revenue_usd": _growth(_to_float(curr.get("daily_revenue_usd")), _to_float(base.get("daily_revenue_usd"))),
        "sales": _growth(_to_float(curr.get("daily_sales")), _to_float(base.get("daily_sales"))),
        "profit_cny": _growth(_to_float(curr.get("daily_profit_cny")), _to_float(base.get("daily_profit_cny"))),
    }


@router.get("/prime-day-bi")
@cached_endpoint()
def prime_day_bi(
    group_type: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    payload = _prime_day_empty_payload(group_type)
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return payload

        windows_by_key = {w["key"]: w for w in payload["windows"]}
        years = [2025, 2026]
        rate_map = _fetch_exchange_rates(conn, years)
        window_rows = {
            key: _prime_day_window_rows(
                conn,
                sid_filter,
                group_type,
                date.fromisoformat(w["start"]),
                date.fromisoformat(w["end"]),
                rate_map,
            )
            for key, w in windows_by_key.items()
        }

        all_keys = set()
        for rows in window_rows.values():
            all_keys.update(rows.keys())

        team_acc: Dict[str, Dict[str, Any]] = {}
        stores = []
        for team, shop in sorted(all_keys):
            row_windows = {}
            for key, w in windows_by_key.items():
                row_windows[key] = _prime_day_metric_pack(window_rows[key].get((team, shop), {}), w["days"])
                acc = team_acc.setdefault(team, {}).setdefault(key, {"revenue_usd": 0.0, "sales": 0, "profit_cny": 0.0})
                raw = window_rows[key].get((team, shop), {})
                acc["revenue_usd"] += _to_float(raw.get("revenue_usd"))
                acc["sales"] += _to_int(raw.get("sales"))
                acc["profit_cny"] += _to_float(raw.get("profit_cny"))
            stores.append({
                "team": team,
                "shop": shop,
                "windows": row_windows,
                "liftVsPre": _prime_day_growth(row_windows["event"], row_windows["pre15"]),
                "yoy": _prime_day_growth(row_windows["event"], row_windows["lastYear"]),
            })

        teams = []
        totals_raw = {key: {"revenue_usd": 0.0, "sales": 0, "profit_cny": 0.0} for key in windows_by_key}
        store_count_by_team: Dict[str, int] = {}
        for s in stores:
            store_count_by_team[s["team"]] = store_count_by_team.get(s["team"], 0) + 1
        for team, raw_by_window in team_acc.items():
            row_windows = {}
            for key, w in windows_by_key.items():
                raw = raw_by_window.get(key, {})
                row_windows[key] = _prime_day_metric_pack(raw, w["days"])
                totals_raw[key]["revenue_usd"] += _to_float(raw.get("revenue_usd"))
                totals_raw[key]["sales"] += _to_int(raw.get("sales"))
                totals_raw[key]["profit_cny"] += _to_float(raw.get("profit_cny"))
            teams.append({
                "team": team,
                "storeCount": store_count_by_team.get(team, 0),
                "windows": row_windows,
                "liftVsPre": _prime_day_growth(row_windows["event"], row_windows["pre15"]),
                "yoy": _prime_day_growth(row_windows["event"], row_windows["lastYear"]),
            })

        totals_windows = {
            key: _prime_day_metric_pack(raw, windows_by_key[key]["days"])
            for key, raw in totals_raw.items()
        }
        payload["totals"] = {
            "windows": totals_windows,
            "liftVsPre": _prime_day_growth(totals_windows.get("event", {}), totals_windows.get("pre15", {})),
            "yoy": _prime_day_growth(totals_windows.get("event", {}), totals_windows.get("lastYear", {})),
        }
        teams.sort(key=lambda x: _to_float(x["windows"]["event"]["revenue_usd"]), reverse=True)
        stores.sort(key=lambda x: (x["team"], -_to_float(x["windows"]["event"]["revenue_usd"]), x["shop"]))
        payload["teams"] = teams
        payload["stores"] = stores
        return payload







MEMBER_DAY_TEAM_OVERRIDES = {
    "DEMO-2A2B-UK": "演示人员046",
}


def _member_day_date(value: Optional[str], fallback: str) -> date:
    raw = str(value or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
        return date.fromisoformat(raw)
    return date.fromisoformat(fallback)


def _member_day_activity_window(event_date: date, today: Optional[date] = None) -> tuple[date, date]:
    current_day = today or date.today()
    yesterday = current_day - timedelta(days=1)
    if yesterday < event_date:
        return event_date, event_date
    return event_date, yesterday


def _member_day_pct(now_val: Any, base_val: Any):
    a = _to_float(now_val)
    b = _to_float(base_val)
    if not b:
        return None
    return round(((a - b) / abs(b)) * 100, 1)


def _member_day_rate_fallback_converter(conn, rate_map: Dict[int, Dict[int, Dict[str, Dict[str, float]]]], current_year: int):
    rows = conn.execute(text("""
        SELECT year, month, currency_code, rate_to_usd
        FROM monthly_exchange_rate
        ORDER BY year, month
    """)).mappings().all()
    by_currency: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        cur = str(r["currency_code"] or "").strip()
        rate = _to_float(r["rate_to_usd"])
        if not cur or not rate:
            continue
        by_currency.setdefault(cur, []).append({
            "idx": int(r["year"]) * 12 + int(r["month"]),
            "year": int(r["year"]),
            "month": int(r["month"]),
            "rate": rate,
        })

    fallbacks: Dict[str, Dict[str, Any]] = {}

    def convert(amount: Any, currency: Optional[str], year: int, month: int) -> float:
        amt = _to_float(amount)
        cur = str(currency or "").strip()
        if not amt:
            return 0.0
        if cur == "USD":
            return amt
        exact = _to_float(((rate_map.get(year) or {}).get(month) or {}).get(cur, {}).get("usd"))
        if exact:
            return amt * exact
        choices = by_currency.get(cur) or []
        if not choices:
            return 0.0
        target_idx = int(year) * 12 + int(month)
        same_month = next((x for x in choices if x["year"] == current_year and x["month"] == int(month)), None)
        current_nearest = sorted(
            [x for x in choices if x["year"] == current_year],
            key=lambda x: abs(x["month"] - int(month)),
        )
        before = sorted([x for x in choices if x["idx"] <= target_idx], key=lambda x: x["idx"], reverse=True)
        picked = same_month or (current_nearest[0] if current_nearest else None) or (before[0] if before else None) or choices[0]
        if not picked or not picked["rate"]:
            return 0.0
        fallbacks[f"{year}-{month:02d}-{cur}"] = {
            "currency": cur,
            "target_year": int(year),
            "target_month": int(month),
            "used_year": picked["year"],
            "used_month": picked["month"],
            "rate_to_usd": picked["rate"],
        }
        return amt * picked["rate"]

    return convert, fallbacks


def _member_day_shop_team(shop: Any, team: Any) -> str:
    shop_name = str(shop or "").strip()
    if shop_name in MEMBER_DAY_TEAM_OVERRIDES:
        return MEMBER_DAY_TEAM_OVERRIDES[shop_name]
    return str(team or "未分组").strip() or "未分组"


def _member_day_team_filter(team: Optional[str], team_expr: str, shop_expr: str, params: Dict[str, Any]) -> str:
    selected = str(team or "").strip()
    if not selected or selected == "all":
        return ""
    override_shops = [shop for shop, mapped in MEMBER_DAY_TEAM_OVERRIDES.items() if mapped == selected]
    if override_shops:
        return f" AND ({team_expr} = :md_team OR {shop_expr} IN ({_in_clause(override_shops, params, 'md_oshop')}))"
    return f" AND {team_expr} = :md_team"


def _member_day_empty_payload(event_date: date, member_end: date, last_year_start: date, last_year_end: date) -> Dict[str, Any]:
    pre_start = event_date - timedelta(days=15)
    pre_end = event_date - timedelta(days=1)
    last_year_pre_start = last_year_start - timedelta(days=15)
    last_year_pre_end = last_year_start - timedelta(days=1)
    member_days = max(1, (member_end - event_date).days + 1)
    return {
        "ok": True,
        "date": event_date.isoformat(),
        "member_start": event_date.isoformat(),
        "member_end": member_end.isoformat(),
        "member_days": member_days,
        "pre_start": pre_start.isoformat(),
        "pre_end": pre_end.isoformat(),
        "last_year_start": last_year_start.isoformat(),
        "last_year_end": last_year_end.isoformat(),
        "last_year_days": max(1, (last_year_end - last_year_start).days + 1),
        "last_year_pre_start": last_year_pre_start.isoformat(),
        "last_year_pre_end": last_year_pre_end.isoformat(),
        "last_year_date_source": "configured_prime_day_2025",
        "totals": {
            "member": {"sales": 0, "revenue_usd": 0, "shop_count": 0, "team_count": 0},
            "pre15_avg": {"sales": 0, "revenue_usd": 0, "shop_count": 0, "team_count": 0},
            "last_year": {"sales": 0, "revenue_usd": 0, "shop_count": 0, "team_count": 0},
            "last_year_pre15_avg": {"sales": 0, "revenue_usd": 0, "shop_count": 0, "team_count": 0},
            "lift_pre_pct": None,
            "last_year_lift_pre_pct": None,
            "lift_gap_pct": None,
            "yoy_pct": None,
        },
        "timeline": {"current_year": str(event_date.year), "last_year": str(last_year_start.year), "current": [], "last_year_rows": []},
        "exchange_rate_fallbacks": [],
        "unassigned_last_year_shops": [],
        "teams": [],
        "shops": [],
    }


@router.get("/member-day-comparison")
@cached_endpoint()
def member_day_comparison(
    event_date_param: Optional[str] = Query(default=None, alias="date"),
    team: Optional[str] = None,
    last_year_start_param: Optional[str] = Query(default=None, alias="last_year_start"),
    last_year_end_param: Optional[str] = Query(default=None, alias="last_year_end"),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    event_date = _member_day_date(event_date_param, "2026-06-23")
    member_start, member_end = _member_day_activity_window(event_date)
    last_year_start = _member_day_date(last_year_start_param, "2025-07-08")
    last_year_end = _member_day_date(last_year_end_param, "2025-07-11")
    if last_year_end < last_year_start:
        last_year_end = last_year_start
    payload = _member_day_empty_payload(member_start, member_end, last_year_start, last_year_end)
    payload["last_year_date_source"] = "query" if (last_year_start_param or last_year_end_param) else "configured_prime_day_2025"

    pre_start = member_start - timedelta(days=15)
    pre_end = member_start - timedelta(days=1)
    last_year_pre_start = last_year_start - timedelta(days=15)
    last_year_pre_end = last_year_start - timedelta(days=1)
    member_days = max(1, (member_end - member_start).days + 1)
    last_year_days = max(1, (last_year_end - last_year_start).days + 1)
    current_year = member_start.year

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return payload
        years = sorted({member_start.year, member_end.year, last_year_start.year, last_year_end.year})
        rate_map = _fetch_exchange_rates(conn, years)
        convert_usd, rate_fallbacks = _member_day_rate_fallback_converter(conn, rate_map, current_year)

        team_expr = "COALESCE(NULLIF(TRIM(s.Marketing_Team), ''), NULLIF(TRIM(sa.`group`), ''), '未分组')"
        raw_team_expr = "COALESCE(NULLIF(TRIM(s.Marketing_Team), ''), NULLIF(TRIM(sa.`group`), ''), '')"
        shop_expr = "COALESCE(NULLIF(TRIM(s.Shop_Name), ''), NULLIF(TRIM(sa.shop_name), ''), '未分配')"
        op_expr = "COALESCE(NULLIF(TRIM(s.Merchandising), ''), NULLIF(TRIM(sa.Merchandising), ''), '未分配')"

        def aggregate_range(start: date, end: date, days_divisor: int):
            params: Dict[str, Any] = {
                "sd": f"{start.isoformat()} 00:00:00",
                "ed": f"{end.isoformat()} 23:59:59",
            }
            scope = _sid_in_clause(sid_filter, params, "sa.sid", "mds")
            override_scope = _in_clause(list(MEMBER_DAY_TEAM_OVERRIDES), params, "md_keep_shop")
            rows = conn.execute(text(f"""
                SELECT
                    {team_expr} AS team,
                    {op_expr} AS operator,
                    {shop_expr} AS shop,
                    sa.currency AS currency,
                    YEAR(sa.order_time) AS y,
                    MONTH(sa.order_time) AS m,
                    SUM(COALESCE(sa.Sales, 0)) AS sales,
                    SUM(COALESCE(sa.Revenue, 0)) AS revenue
                FROM sale_all sa
                LEFT JOIN amz_shop_list s ON sa.sid = s.sid
                WHERE sa.order_time >= :sd AND sa.order_time <= :ed
                  {scope}
                  AND COALESCE(s.Store_status, '') NOT IN ('已停用', '关停')
                  AND ({raw_team_expr} <> '' OR {shop_expr} IN ({override_scope}))
                  AND {raw_team_expr} <> '迈为'
                GROUP BY team, operator, shop, sa.currency, y, m
            """), params).mappings().all()

            team_map: Dict[str, Dict[str, Any]] = {}
            shop_map: Dict[str, Dict[str, Any]] = {}
            total = {"sales": 0.0, "revenue_usd": 0.0, "shops": set(), "teams": set()}
            divisor = max(1, int(days_divisor or 1))

            def add_metric(map_obj: Dict[str, Dict[str, Any]], key: str, meta: Dict[str, Any], sales: float, revenue_usd: float):
                item = map_obj.setdefault(key, {**meta, "sales": 0.0, "revenue_usd": 0.0, "shops": set()})
                item["sales"] += sales / divisor
                item["revenue_usd"] += revenue_usd / divisor
                item["shops"].add(meta.get("shop") or key)

            for r in rows:
                shop_name = str(r["shop"] or "未分配").strip() or "未分配"
                team_name = _member_day_shop_team(shop_name, r["team"])
                if str(team or "").strip() not in ("", "all") and team_name != str(team).strip():
                    continue
                operator = str(r["operator"] or "未分配").strip() or "未分配"
                sales = _to_float(r["sales"])
                revenue_usd = convert_usd(r["revenue"], r["currency"], int(r["y"]), int(r["m"]))
                add_metric(team_map, team_name, {"team": team_name, "shop": shop_name}, sales, revenue_usd)
                add_metric(shop_map, f"{team_name}||{shop_name}", {"team": team_name, "shop": shop_name, "operator": operator}, sales, revenue_usd)
                total["sales"] += sales / divisor
                total["revenue_usd"] += revenue_usd / divisor
                total["shops"].add(shop_name)
                total["teams"].add(team_name)

            return {
                "teams": team_map,
                "shops": shop_map,
                "total": {
                    "sales": _round2(total["sales"]),
                    "revenue_usd": _round2(total["revenue_usd"]),
                    "shop_count": len(total["shops"]),
                    "team_count": len(total["teams"]),
                },
            }

        def aggregate_daily(start: date, end: date):
            params: Dict[str, Any] = {
                "sd": f"{start.isoformat()} 00:00:00",
                "ed": f"{end.isoformat()} 23:59:59",
            }
            scope = _sid_in_clause(sid_filter, params, "sa.sid", "mdd")
            override_scope = _in_clause(list(MEMBER_DAY_TEAM_OVERRIDES), params, "mdd_keep_shop")
            rows = conn.execute(text(f"""
                SELECT
                    DATE_FORMAT(sa.order_time, '%Y-%m-%d') AS d,
                    {team_expr} AS team,
                    {shop_expr} AS shop,
                    sa.currency AS currency,
                    YEAR(sa.order_time) AS y,
                    MONTH(sa.order_time) AS m,
                    SUM(COALESCE(sa.Sales, 0)) AS sales,
                    SUM(COALESCE(sa.Revenue, 0)) AS revenue
                FROM sale_all sa
                LEFT JOIN amz_shop_list s ON sa.sid = s.sid
                WHERE sa.order_time >= :sd AND sa.order_time <= :ed
                  {scope}
                  AND COALESCE(s.Store_status, '') NOT IN ('已停用', '关停')
                  AND ({raw_team_expr} <> '' OR {shop_expr} IN ({override_scope}))
                  AND {raw_team_expr} <> '迈为'
                GROUP BY d, team, shop, sa.currency, y, m
                ORDER BY d ASC
            """), params).mappings().all()
            by_day: Dict[str, Dict[str, Any]] = {}
            for r in rows:
                team_name = _member_day_shop_team(r["shop"], r["team"])
                if str(team or "").strip() not in ("", "all") and team_name != str(team).strip():
                    continue
                day = str(r["d"] or "")[:10]
                item = by_day.setdefault(day, {"date": day, "sales": 0.0, "revenue_usd": 0.0})
                item["sales"] += _to_float(r["sales"])
                item["revenue_usd"] += convert_usd(r["revenue"], r["currency"], int(r["y"]), int(r["m"]))
            out = []
            d = start
            while d <= end:
                key = d.isoformat()
                item = by_day.get(key, {"date": key, "sales": 0, "revenue_usd": 0})
                out.append({
                    "date": key,
                    "sales": _round2(item["sales"]),
                    "revenue_usd": _round2(item["revenue_usd"]),
                    "is_member_day": member_start.isoformat() <= key <= member_end.isoformat() or (last_year_start.isoformat() <= key <= last_year_end.isoformat()),
                })
                d += timedelta(days=1)
            return out

        def fetch_unassigned_last_year_shops():
            params: Dict[str, Any] = {
                "sd": f"{last_year_start.isoformat()} 00:00:00",
                "ed": f"{last_year_end.isoformat()} 23:59:59",
            }
            scope = _sid_in_clause(sid_filter, params, "sa.sid", "mdu")
            rows = conn.execute(text(f"""
                SELECT
                    {shop_expr} AS shop,
                    sa.currency AS currency,
                    YEAR(sa.order_time) AS y,
                    MONTH(sa.order_time) AS m,
                    SUM(COALESCE(sa.Sales, 0)) AS sales,
                    SUM(COALESCE(sa.Revenue, 0)) AS revenue
                FROM sale_all sa
                LEFT JOIN amz_shop_list s ON sa.sid = s.sid
                WHERE sa.order_time >= :sd AND sa.order_time <= :ed
                  {scope}
                  AND COALESCE(s.Store_status, '') NOT IN ('已停用', '关停')
                  AND {raw_team_expr} = ''
                GROUP BY shop, sa.currency, y, m
            """), params).mappings().all()
            out: Dict[str, Dict[str, Any]] = {}
            for r in rows:
                shop_name = str(r["shop"] or "未分配").strip() or "未分配"
                if shop_name in MEMBER_DAY_TEAM_OVERRIDES:
                    continue
                item = out.setdefault(shop_name, {"shop": shop_name, "sales": 0.0, "revenue_usd": 0.0})
                item["sales"] += _to_float(r["sales"])
                item["revenue_usd"] += convert_usd(r["revenue"], r["currency"], int(r["y"]), int(r["m"]))
            return sorted(
                [{"shop": v["shop"], "sales": _round2(v["sales"]), "revenue_usd": _round2(v["revenue_usd"])} for v in out.values()],
                key=lambda x: (-_to_float(x["sales"]), str(x["shop"])),
            )

        member = aggregate_range(member_start, member_end, member_days)
        pre = aggregate_range(pre_start, pre_end, 15)
        last_year = aggregate_range(last_year_start, last_year_end, last_year_days)
        last_year_pre = aggregate_range(last_year_pre_start, last_year_pre_end, 15)

        def merge_rows(keys, meta_getter, map_a, map_b, map_c, map_d):
            rows = []
            for key in keys:
                meta = meta_getter(key)
                a = map_a.get(key, {"sales": 0, "revenue_usd": 0, "shops": set()})
                b = map_b.get(key, {"sales": 0, "revenue_usd": 0, "shops": set()})
                c = map_c.get(key, {"sales": 0, "revenue_usd": 0, "shops": set()})
                d = map_d.get(key, {"sales": 0, "revenue_usd": 0, "shops": set()})
                member_sales = _round2(a.get("sales", 0))
                pre_sales = _round2(b.get("sales", 0))
                ly_sales = _round2(c.get("sales", 0))
                ly_pre_sales = _round2(d.get("sales", 0))
                current_lift = _member_day_pct(member_sales, pre_sales)
                last_lift = _member_day_pct(ly_sales, ly_pre_sales)
                rows.append({
                    **meta,
                    "member_sales": member_sales,
                    "pre15_avg_sales": pre_sales,
                    "last_year_sales": ly_sales,
                    "last_year_pre15_avg_sales": ly_pre_sales,
                    "member_revenue_usd": _round2(a.get("revenue_usd", 0)),
                    "pre15_avg_revenue_usd": _round2(b.get("revenue_usd", 0)),
                    "last_year_revenue_usd": _round2(c.get("revenue_usd", 0)),
                    "last_year_pre15_avg_revenue_usd": _round2(d.get("revenue_usd", 0)),
                    "shop_count": len(a.get("shops") or []),
                    "lift_pre_pct": current_lift,
                    "last_year_lift_pre_pct": last_lift,
                    "lift_gap_pct": None if current_lift is None or last_lift is None else _round2(current_lift - last_lift),
                    "yoy_pct": _member_day_pct(member_sales, ly_sales),
                })
            return rows

        team_keys = set(member["teams"]) | set(pre["teams"]) | set(last_year["teams"]) | set(last_year_pre["teams"])
        shop_keys = set(member["shops"]) | set(pre["shops"]) | set(last_year["shops"]) | set(last_year_pre["shops"])
        teams = merge_rows(team_keys, lambda key: {"team": key}, member["teams"], pre["teams"], last_year["teams"], last_year_pre["teams"])
        shops = merge_rows(
            shop_keys,
            lambda key: {
                "team": (member["shops"].get(key) or pre["shops"].get(key) or last_year["shops"].get(key) or last_year_pre["shops"].get(key) or {}).get("team", key.split("||")[0]),
                "shop": (member["shops"].get(key) or pre["shops"].get(key) or last_year["shops"].get(key) or last_year_pre["shops"].get(key) or {}).get("shop", key.split("||")[-1]),
                "operator": (member["shops"].get(key) or pre["shops"].get(key) or last_year["shops"].get(key) or last_year_pre["shops"].get(key) or {}).get("operator", "未分配"),
            },
            member["shops"],
            pre["shops"],
            last_year["shops"],
            last_year_pre["shops"],
        )
        teams.sort(key=lambda x: (-_to_float(x["member_sales"]), -_to_float(x.get("lift_pre_pct") or -9999), str(x["team"])))
        shops.sort(key=lambda x: (-_to_float(x["member_sales"]), -_to_float(x.get("lift_pre_pct") or -9999), str(x["shop"])))

        current_lift_total = _member_day_pct(member["total"]["sales"], pre["total"]["sales"])
        last_lift_total = _member_day_pct(last_year["total"]["sales"], last_year_pre["total"]["sales"])
        payload.update({
            "compare_label": f"{member_start.isoformat()}~{member_end.isoformat()}日均 / {pre_start.isoformat()}~{pre_end.isoformat()}日均 / 去年会员日 {last_year_start.isoformat()}~{last_year_end.isoformat()}日均",
            "totals": {
                "member": member["total"],
                "pre15_avg": pre["total"],
                "last_year": last_year["total"],
                "last_year_pre15_avg": last_year_pre["total"],
                "lift_pre_pct": current_lift_total,
                "last_year_lift_pre_pct": last_lift_total,
                "lift_gap_pct": None if current_lift_total is None or last_lift_total is None else _round2(current_lift_total - last_lift_total),
                "yoy_pct": _member_day_pct(member["total"]["sales"], last_year["total"]["sales"]),
            },
            "timeline": {
                "current_year": str(member_start.year),
                "last_year": str(last_year_start.year),
                "current": aggregate_daily(pre_start, member_end),
                "last_year_rows": aggregate_daily(last_year_pre_start, last_year_end),
            },
            "exchange_rate_fallbacks": list(rate_fallbacks.values()),
            "unassigned_last_year_shops": fetch_unassigned_last_year_shops(),
            "teams": teams,
            "shops": shops,
        })
        return payload






@router.get("/country-distribution")
@cached_endpoint()
def country_distribution(
    group_type: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    shop: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {"sales": [], "profit": [], "staff": []}

        if startDate and endDate:
            s, e = startDate, endDate
        else:
            s, e = _month_default_range()

        country_sale = "UPPER(TRIM(SUBSTRING_INDEX(sale_all.shop_name, '-', -1)))"
        country_margin = "UPPER(TRIM(SUBSTRING_INDEX(m.shop, '-', -1)))"
        country_shop = "UPPER(TRIM(SUBSTRING_INDEX(Shop_Name, '-', -1)))"

        
        sp: Dict[str, Any] = {"sd": s, "ed": e}
        scond = _scope_and_group(sid_filter, sp, group_type)
        if shop:
            scond += " AND sale_all.shop_name = :shop"
            sp["shop"] = shop
        sales_rows = conn.execute(text(f"""
            SELECT {country_sale} as country, sale_all.currency, YEAR(order_time) y, MONTH(order_time) m, SUM(Revenue) rev
            FROM sale_all
            WHERE order_time >= :sd AND order_time <= :ed {scond}
              AND sale_all.shop_name IS NOT NULL AND sale_all.shop_name != ''
            GROUP BY country, sale_all.currency, y, m
        """), sp).mappings().all()
        rms = _fetch_exchange_rates(conn, list({r["y"] for r in sales_rows}))
        sales_map: Dict[str, float] = {}
        for r in sales_rows:
            code = (r["country"] or "").strip()
            if not code or len(code) != 2:
                continue
            sales_map[code] = sales_map.get(code, 0) + _convert_currency(r["rev"], r["currency"], "USD", rms, r["y"], r["m"])

        
        pp: Dict[str, Any] = {"sd": s, "ed": e}
        pcond = ""
        if group_type == "jp":
            pcond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', pp, 'mteam', JP_GROUPS)}"
        elif group_type == "ph":
            pcond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', pp, 'mteam', PH_REPORTING_GROUPS)}"
        pcond += _sid_in_clause(sid_filter, pp, "m.sid", "mscope")
        if shop:
            pcond += " AND m.shop = :mshop"
            pp["mshop"] = shop
        profit_rows = conn.execute(text(f"""
            SELECT {country_margin} as country, m.Currency as c, YEAR(m.datetime) y, MONTH(m.datetime) mn, SUM(m.Gross_profit) p
            FROM margin m
            WHERE m.datetime >= :sd AND m.datetime <= :ed {pcond}
              AND m.shop IS NOT NULL AND m.shop != ''
            GROUP BY country, c, y, mn
        """), pp).mappings().all()
        rmp = _fetch_exchange_rates(conn, list({r["y"] for r in profit_rows}))
        profit_map: Dict[str, float] = {}
        for r in profit_rows:
            code = (r["country"] or "").strip()
            if not code or len(code) != 2:
                continue
            profit_map[code] = profit_map.get(code, 0) + _convert_currency(r["p"], r["c"] or "CNY", "CNY", rmp, r["y"], r["mn"])

        
        stp: Dict[str, Any] = {}
        active_staff_names = _load_active_bi_staff_names(conn)
        staff_group = ""
        if group_type == "jp":
            staff_group = f" AND {reporting_team_condition('jp', 'Marketing_Team', 'sid', stp, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            staff_group = f" AND {reporting_team_condition('ph', 'Marketing_Team', 'sid', stp, 'team', PH_GROUPS)}"
        staff_scope = _sid_in_clause(sid_filter, stp, "sid", "scope")
        staff_base_sql = f"""
                SELECT DISTINCT Merchandising, {country_shop} as country
                FROM amz_shop_list
                WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
                  AND Merchandising IS NOT NULL AND Merchandising != ''
                  AND (Store_status IS NULL OR Store_status != '授权异常')
                  {staff_group}{staff_scope}
        """
        staff_map: Dict[str, int] = {}
        staff_unique_names = set()
        staff_country_pairs = set()
        staff_rows = conn.execute(text(staff_base_sql), stp).mappings().all()
        visible_staff_fn = _is_visible_ph_bi_staff_name if group_type == "ph" else _is_visible_bi_staff_name
        for r in staff_rows:
            staff_name = _clean_person_name(r["Merchandising"])
            if not visible_staff_fn(staff_name, active_staff_names):
                continue
            code = (r["country"] or "").strip()
            if not code or len(code) != 2:
                continue
            pair = (staff_name, code)
            if pair in staff_country_pairs:
                continue
            staff_country_pairs.add(pair)
            staff_unique_names.add(staff_name)
            staff_map[code] = staff_map.get(code, 0) + 1
        staff_country_person_total = sum(staff_map.values())
        staff_unique_total = len(staff_unique_names)

        def to_list(m):
            out = [{"name": n, "value": _round2(float(v))} for n, v in m.items()]
            out = [x for x in out if x["value"] > 0]
            out.sort(key=lambda x: x["value"], reverse=True)
            return out

        return {
            "sales": to_list(sales_map),
            "profit": to_list(profit_map),
            "staff": to_list(staff_map),
            "staffUniqueTotal": staff_unique_total,
            "staffCountryPersonTotal": staff_country_person_total,
        }





def _normalize_cat_for_sales(raw: Optional[str], mapping_dict: Dict[str, str]) -> str:
    cat = raw or "未分类"
    cat = cat.strip() if isinstance(cat, str) else "未分类"
    if cat.startswith("["):
        inner = cat.strip("[]")
        cat = (inner.split(",")[0].strip().strip('"').strip("'")) or "未分类"
    else:
        cat = cat.replace("[", "").replace("]", "").replace('"', "")
    if " in " in cat:
        cat = cat.split(" in ")[-1].strip()
    if " en " in cat:
        cat = cat.split(" en ")[-1].strip()
    if cat in mapping_dict:
        cat = mapping_dict[cat]
    return cat






@router.get("/sales-by-category")
@cached_endpoint()
def sales_by_category(
    group_type: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    shop: Optional[str] = None,
    source: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if _is_dpt_source(source):
        return []
    merch = _norm_filter(merchandising)
    pers = _norm_filter(person)
    has_op = bool(merch) or bool(pers)
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []
        params: Dict[str, Any] = {}
        if startDate and endDate:
            params["sd"], params["ed"] = startDate, endDate
        else:
            params["sd"], params["ed"] = _month_default_range()

        cond = _scope_and_group(sid_filter, params, group_type)
        if shop:
            cond += " AND sale_all.shop_name = :shop"
            params["shop"] = shop
        
        op_join = " LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if has_op else ""
        cond += _op_narrow(params, merch, pers, "s.Merchandising", "s.person_in_charge")

        rows = conn.execute(text(f"""
            SELECT seller_category, sale_all.currency, YEAR(order_time) as year, MONTH(order_time) as month, SUM(Revenue) as revenue
            FROM sale_all{op_join}
            WHERE order_time >= :sd AND order_time <= :ed {cond}
            GROUP BY seller_category, sale_all.currency, year, month
        """), params).mappings().all()

        rate_map = _fetch_exchange_rates(conn, list({r["year"] for r in rows}))
        mapping_dict = _fetch_category_mapping(conn)
        cat_map: Dict[str, float] = {}
        for r in rows:
            cat = _normalize_cat_for_sales(r["seller_category"], mapping_dict)
            cat_map[cat] = cat_map.get(cat, 0) + _convert_currency(r["revenue"], r["currency"], "USD", rate_map, r["year"], r["month"])
        out = [{"name": n, "value": _round2(v)} for n, v in cat_map.items()]
        out.sort(key=lambda x: x["value"], reverse=True)
        return out[:10]






@router.get("/profit-by-group")
@cached_endpoint()
def profit_by_group(
    group_type: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    dimension: Optional[str] = None,
    shop: Optional[str] = None,
    source: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if _is_dpt_source(source):
        return []
    merch = _norm_filter(merchandising)
    pers = _norm_filter(person)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []
        params: Dict[str, Any] = {}
        if startDate and endDate:
            params["sd"], params["ed"] = startDate, endDate
        else:
            params["sd"], params["ed"] = _month_default_range()

        
        group_by = "m.`group`"
        select_name = "m.`group`"
        if dimension == "person":
            group_by = select_name = "s.person_in_charge"
        elif dimension == "merchandising":
            group_by = select_name = "s.Merchandising"
        elif dimension == "shop" or shop:
            group_by = select_name = "m.shop"

        cond = ""
        if group_type == "jp":
            cond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', params, 'mteam', JP_GROUPS)}"
        elif group_type == "ph":
            cond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', params, 'mteam', PH_REPORTING_GROUPS)}"
        cond += _sid_in_clause(sid_filter, params, "m.sid", "mscope")
        if shop:
            cond += " AND m.shop = :shop"
            params["shop"] = shop
        
        
        
        
        cond += _op_narrow(params, merch, pers, "s.Merchandising", "s.person_in_charge")
        profit_join = " LEFT JOIN amz_shop_list s ON m.sid = s.sid" if (merch or pers or select_name.startswith("s.")) else ""
        rows = conn.execute(text(f"""
            SELECT {select_name} as group_name, m.Currency as currency, YEAR(m.datetime) as year, MONTH(m.datetime) as month, SUM(m.Gross_profit) as profit
            FROM margin m{profit_join}
            WHERE m.datetime >= :sd AND m.datetime <= :ed {cond}
            GROUP BY {group_by}, currency, year, month
        """), params).mappings().all()

        rate_map = _fetch_exchange_rates(conn, list({r["year"] for r in rows}))
        profit_map: Dict[str, float] = {}
        for r in rows:
            final_name = _aggregate_group_name(r["group_name"], dimension)
            ty, tm = r["year"], r["month"]
            if not ((rate_map.get(ty) or {}).get(tm)) and r["currency"] != "CNY":
                avail = sorted((rate_map.get(ty) or {}).keys())
                if avail:
                    tm = avail[-1]
            profit_map[final_name] = profit_map.get(final_name, 0) + _convert_currency(r["profit"], r["currency"] or "CNY", "CNY", rate_map, ty, tm)
        out = [{"name": n, "value": _round2(v)} for n, v in profit_map.items() if n != "迈为"]
        out.sort(key=lambda x: x["value"], reverse=True)
        return out








@router.get("/sales-targets")
@cached_endpoint()
def sales_targets(
    year: Optional[int] = None,
    month: Optional[int] = None,
    shop: Optional[str] = None,
    source: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if _is_dpt_source(source):
        return []
    if year and month:
        y, mo = int(year), int(month)
    else:
        now = _yesterday()
        y, mo = now.year, now.month

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        
        rate_map = _fetch_exchange_rates(conn, [y])

        def get_revenue(start, end):
            params: Dict[str, Any] = {"sd": start, "ed": end}
            scope = _sid_in_clause(sid_filter, params, "sale_all.sid", "scope")
            shop_sql = ""
            if shop:
                shop_sql = " AND sale_all.shop_name = :shop"
                params["shop"] = shop
            if sid_filter == []:
                return {}
            rows = conn.execute(text(f"""
                SELECT `group` as g, currency, YEAR(order_time) as yy, MONTH(order_time) as mm, SUM(Revenue) as r
                FROM sale_all
                WHERE order_time >= :sd AND order_time <= :ed {scope}{shop_sql}
                GROUP BY g, currency, yy, mm
            """), params).mappings().all()
            mp: Dict[str, float] = {}
            for r in rows:
                name = r["g"] or "未分配"
                tm, ty = r["mm"], r["yy"]
                if not ((rate_map.get(ty) or {}).get(tm)) and r["currency"] != "USD":
                    avail = list((rate_map.get(ty) or {}).keys())
                    if avail:
                        tm = avail[-1]
                mp[name] = mp.get(name, 0) + _convert_currency(r["r"], r["currency"], "USD", rate_map, ty, tm)
            return mp

        last_day = _month_last_day(y, mo)
        som = f"{y}-{mo:02d}-01 00:00:00"
        eom = f"{y}-{mo:02d}-{last_day} 23:59:59"
        soy = f"{y}-01-01 00:00:00"
        eoy = f"{y}-12-31 23:59:59"

        month_actual = get_revenue(som, eom)
        year_actual = get_revenue(soy, eoy)
        target_rows = conn.execute(
            text("SELECT team, month, sales_target FROM target WHERE year = :y"), {"y": y}
        ).mappings().all()

        target_map: Dict[str, Dict[str, float]] = {}
        for r in target_rows:
            tm = target_map.setdefault(r["team"], {"month": 0.0, "year": 0.0})
            val = _to_float(r["sales_target"]) * 10000
            tm["year"] += val
            if r["month"] == mo:
                tm["month"] = val

        result = []
        total_mt = total_yt = total_ma = total_ya = 0.0
        for g in JP_GROUPS:
            t = target_map.get(g, {"month": 0.0, "year": 0.0})
            ma = month_actual.get(g, 0)
            ya = year_actual.get(g, 0)
            total_mt += t["month"]
            total_yt += t["year"]
            total_ma += ma
            total_ya += ya
            if t["month"] > 0 or t["year"] > 0 or ma > 0 or ya > 0:
                result.append({
                    "name": g + "营销中心",
                    "monthTarget": t["month"], "monthActual": ma,
                    "yearTarget": t["year"], "yearActual": ya,
                    "monthRate": f"{(ma / t['month'] * 100):.1f}" if t["month"] > 0 else 0,
                    "yearRate": f"{(ya / t['year'] * 100):.1f}" if t["year"] > 0 else 0,
                })

        result.insert(0, {
            "name": "整体营销中心",
            "monthTarget": total_mt, "monthActual": total_ma,
            "yearTarget": total_yt, "yearActual": total_ya,
            "monthRate": f"{(total_ma / total_mt * 100):.1f}" if total_mt > 0 else 0,
            "yearRate": f"{(total_ya / total_yt * 100):.1f}" if total_yt > 0 else 0,
        })
        return result






def _parse_end_date(end_date_str: Optional[str], default_dt: datetime) -> datetime:
    if end_date_str:
        try:
            d = datetime.strptime(end_date_str[:10], "%Y-%m-%d")
            return d
        except (ValueError, TypeError):
            pass
    return default_dt


def _weekly_change_rate(current: Any, previous: Any) -> Optional[float]:
    current_value = _to_float(current)
    previous_value = _to_float(previous)
    if previous_value == 0:
        return None if current_value == 0 else 100.0
    return _round2((current_value - previous_value) / abs(previous_value) * 100)


def _weekly_excluded_operator_clause(
    params: Dict[str, Any],
    column: str,
    prefix: str,
) -> str:
    placeholders = []
    for index, operator in enumerate(WEEKLY_REPORT_EXCLUDED_OPERATORS):
        key = f"{prefix}_excluded_operator_{index}"
        params[key] = operator
        placeholders.append(f":{key}")
    if not placeholders:
        return ""
    return f" AND COALESCE(NULLIF(TRIM({column}), ''), '') NOT IN ({','.join(placeholders)})"


def _classify_weekly_change(
    profit: Any,
    previous_profit: Any,
    revenue: Any,
    previous_revenue: Any,
    units: Any,
    previous_units: Any,
) -> Dict[str, Any]:
    """Classify weekly movement with profit first and an 8% noise band."""
    profit_rate = _weekly_change_rate(profit, previous_profit)
    revenue_rate = _weekly_change_rate(revenue, previous_revenue)
    units_rate = _weekly_change_rate(units, previous_units)
    rates = {
        "profit_rate": profit_rate,
        "revenue_rate": revenue_rate,
        "units_rate": units_rate,
    }
    if profit_rate is not None and profit_rate > 8:
        return {"level": "good", "label": "改善", "reason": "利润环比提升", **rates}
    if profit_rate is not None and profit_rate < -8:
        return {"level": "bad", "label": "恶化", "reason": "利润环比下降", **rates}
    if (revenue_rate or 0) > 8 and (units_rate or 0) > 8:
        return {"level": "good", "label": "改善", "reason": "销售额与销量同步增长", **rates}
    if (revenue_rate or 0) < -8 and (units_rate or 0) < -8:
        return {"level": "bad", "label": "恶化", "reason": "销售额与销量同步下降", **rates}
    return {"level": "flat", "label": "持平", "reason": "核心指标变化未超过阈值", **rates}


def _weekly_periods(end_date: datetime, count: int = 4) -> List[Dict[str, str]]:
    periods = []
    end_day = end_date.date()
    for offset in reversed(range(count)):
        period_end = end_day - timedelta(days=offset * 7)
        period_start = period_end - timedelta(days=6)
        periods.append({
            "start": _ymd(period_start),
            "end": _ymd(period_end),
            "label": f"{period_start.strftime('%m/%d')}~{period_end.strftime('%m/%d')}",
        })
    return periods


def _weekly_report_meta(
    periods: List[Dict[str, str]],
    group_type: Optional[str],
    shop: Optional[str],
) -> Dict[str, Any]:
    latest_index = len(periods) - 1 if periods else None
    return {
        "latest_date": periods[-1]["end"] if periods else None,
        "group_type": group_type or "all",
        "shop": shop or "all",
        "period_type": "rolling_7_days",
        "period_label": "近7天",
        "comparison_label": "较上一周期",
        "currency": {"revenue": "USD", "profit": "CNY"},
        "exchange_rate_basis": "monthly_exchange_rate",
        "exchange_rate_label": "按月汇率",
        "excluded_operators": list(WEEKLY_REPORT_EXCLUDED_OPERATORS),
        "settlement": {
            "period_index": latest_index,
            "status": "pending" if latest_index is not None else "unknown",
            "label": "成本待结算，仅供参考" if latest_index is not None else "暂无数据",
        },
    }


def _weekly_entity_rows(
    periods: List[Dict[str, str]],
    sales_rows: List[Dict[str, Any]],
    profit_rows: List[Dict[str, Any]],
    rate_map: Dict,
    dimension: str,
) -> List[Dict[str, Any]]:
    keys = {
        "site": ("site",),
        "team": ("team",),
        "operator": ("team", "operator"),
        "shop": ("team", "operator", "shop"),
    }[dimension]
    bucket: Dict[tuple, List[Dict[str, float]]] = {}

    def ensure(key: tuple) -> List[Dict[str, float]]:
        if key not in bucket:
            bucket[key] = [
                {"units": 0.0, "revenue_usd": 0.0, "revenue_cny": 0.0, "profit_cny": 0.0}
                for _ in periods
            ]
        return bucket[key]

    for row in sales_rows:
        index = _to_int(row.get("period_index"))
        if not 0 <= index < len(periods):
            continue
        key = tuple(str(row.get(field) or "未分配").strip() for field in keys)
        values = ensure(key)[index]
        values["units"] += _to_float(row.get("units"))
        values["revenue_usd"] += _convert_currency(
            row.get("revenue"), row.get("currency"), "USD", rate_map,
            int(periods[index]["end"][:4]), int(periods[index]["end"][5:7]),
        )
        values["revenue_cny"] += _convert_currency(
            row.get("revenue"), row.get("currency"), "CNY", rate_map,
            int(periods[index]["end"][:4]), int(periods[index]["end"][5:7]),
        )

    for row in profit_rows:
        index = _to_int(row.get("period_index"))
        if not 0 <= index < len(periods):
            continue
        key = tuple(str(row.get(field) or "未分配").strip() for field in keys)
        values = ensure(key)[index]
        values["profit_cny"] += _convert_currency(
            row.get("profit"), row.get("currency"), "CNY", rate_map,
            int(periods[index]["end"][:4]), int(periods[index]["end"][5:7]),
        )

    result = []
    for key, values in bucket.items():
        rounded = [{name: _round2(value) for name, value in period.items()} for period in values]
        current = rounded[-1]
        previous = rounded[-2] if len(rounded) > 1 else current
        movement = _classify_weekly_change(
            current["profit_cny"], previous["profit_cny"],
            current["revenue_usd"], previous["revenue_usd"],
            current["units"], previous["units"],
        )
        result.append({
            **dict(zip(keys, key)),
            "weeks": rounded,
            "current": current,
            "previous": previous,
            "movement": movement,
        })
    return sorted(result, key=lambda row: row["current"]["units"], reverse=True)


def _weekly_trend_conclusion(
    overall_weeks: List[Dict[str, Any]],
    site_rows: List[Dict[str, Any]],
    settlement_pending: bool,
) -> Dict[str, Any]:
    unit_rates = [
        _weekly_change_rate(overall_weeks[index].get("units"), overall_weeks[index - 1].get("units"))
        for index in range(1, len(overall_weeks))
    ]
    current_rate = unit_rates[-1] if unit_rates else None
    if current_rate is None or current_rate == 0:
        direction = "规模基本持平"
        level = "flat"
    elif current_rate > 0:
        direction = "规模仍在增长"
        level = "good" if current_rate > 8 else "flat"
    else:
        direction = "规模正在下降"
        level = "bad" if current_rate < -8 else "flat"

    speed = "暂无足够周期判断增速"
    comparable_rates = [rate for rate in unit_rates if rate is not None]
    if len(comparable_rates) >= 2:
        delta = comparable_rates[-1] - comparable_rates[-2]
        speed = "增速持平"
        if delta > 2:
            speed = "增速加快"
        elif delta < -2:
            speed = "增速放缓"
    if len(comparable_rates) >= 3:
        latest_three = comparable_rates[-3:]
        if latest_three[0] > latest_three[1] > latest_three[2]:
            speed = "增速连续三期放缓"
        elif latest_three[0] < latest_three[1] < latest_three[2]:
            speed = "增速连续三期加快"

    contribution_rows = []
    for row in site_rows:
        current_units = _to_float(row.get("current", {}).get("units"))
        previous_units = _to_float(row.get("previous", {}).get("units"))
        contribution_rows.append({
            "site": row.get("site") or "未分配",
            "delta_units": _round2(current_units - previous_units),
            "rate": row.get("movement", {}).get("units_rate"),
        })
    positive = max(contribution_rows, key=lambda row: row["delta_units"], default=None)
    negative_candidates = [row for row in contribution_rows if row["delta_units"] < 0]
    negative = min(negative_candidates, key=lambda row: row["delta_units"], default=None)
    rates_text = " → ".join(f"{rate:+.1f}%" for rate in comparable_rates[-3:])
    return {
        "level": level,
        "direction": direction,
        "speed": speed,
        "headline": f"{direction}，{speed}" + (f"（{rates_text}）" if rates_text else ""),
        "unit_rates": comparable_rates,
        "main_contributor": positive if positive and positive["delta_units"] > 0 else None,
        "main_drag": negative,
        "settlement_warning": "本期成本尚未结算完毕，利润与毛利率暂不可比" if settlement_pending else None,
    }


def _weekly_empty_insights(reason: str = "当前范围暂无可分析数据") -> Dict[str, Any]:
    return {
        "au_attribution": {"enabled": False, "reason": reason, "drivers": [], "top_products": [], "copy_to": []},
        "new_product_batches": {"enabled": False, "reason": reason, "items": [], "definition": ""},
        "action_effectiveness": {
            "definition": "汇总运营反馈、负责人跟进与备货处理；仅对可关联 ASIN/SKU 且具备前后周期数据的动作计算改善率",
            "total_actions": 0,
            "evaluable_actions": 0,
            "improved_actions": 0,
            "improvement_rate": 0,
            "source_counts": {},
            "items": [],
        },
    }


def _weekly_pct(part: float, total: float) -> float:
    return _round2(part / total * 100) if total else 0


def _weekly_action_bucket(text_value: Any) -> Dict[str, str]:
    normalized = str(text_value or "").lower()
    for key, label, keywords in WEEKLY_ACTION_BUCKETS:
        if key == "other":
            continue
        if any(str(keyword).lower() in normalized for keyword in keywords):
            return {"key": key, "label": label}
    return {"key": "other", "label": "其他动作"}


def _build_weekly_action_effectiveness(actions: List[Dict[str, Any]]) -> Dict[str, Any]:
    bucket_map: Dict[str, Dict[str, Any]] = {
        key: {
            "key": key,
            "label": label,
            "action_count": 0,
            "evaluable_count": 0,
            "improved_count": 0,
            "operator_names": set(),
            "unit_delta": 0.0,
            "profit_delta_cny": 0.0,
            "examples": [],
        }
        for key, label, _keywords in WEEKLY_ACTION_BUCKETS
    }
    total_actions = 0
    evaluable_actions = 0
    improved_actions = 0
    source_counts: Dict[str, int] = {}
    for action in actions:
        current = action.get("current") or {}
        previous = action.get("previous") or {}
        unit_delta = _to_float(current.get("units")) - _to_float(previous.get("units"))
        profit_delta = _to_float(current.get("profit_cny")) - _to_float(previous.get("profit_cny"))
        movement = action.get("movement") or {}
        improved = (
            movement.get("level") == "good"
            or unit_delta > 0
            or profit_delta > 0
        )
        summaries = action.get("action_summary_all") or action.get("action_summaries") or []
        if not summaries:
            summaries = ["未识别动作"]
        evaluable = bool(action.get("evaluable"))
        source_label = str(action.get("source_label") or "运营反馈")
        for summary in summaries:
            bucket = _weekly_action_bucket(summary)
            item = bucket_map[bucket["key"]]
            item["action_count"] += 1
            item["operator_names"].add(str(action.get("operator") or "未分配"))
            if evaluable:
                item["evaluable_count"] += 1
                item["unit_delta"] += unit_delta
                item["profit_delta_cny"] += profit_delta
                if improved:
                    item["improved_count"] += 1
            if len(item["examples"]) < 3:
                item["examples"].append({
                    "operator": action.get("operator") or "未分配",
                    "summary": str(summary or "")[:80],
                    "source": source_label,
                })
            total_actions += 1
            source_counts[source_label] = source_counts.get(source_label, 0) + 1
            if evaluable:
                evaluable_actions += 1
                if improved:
                    improved_actions += 1
    items = []
    for item in bucket_map.values():
        if item["action_count"] <= 0:
            continue
        operator_names = sorted(item.pop("operator_names"))
        item["operator_count"] = len(operator_names)
        item["operators"] = operator_names[:6]
        item["unit_delta"] = _round2(item["unit_delta"])
        item["profit_delta_cny"] = _round2(item["profit_delta_cny"])
        item["improvement_rate"] = _weekly_pct(item["improved_count"], item["evaluable_count"])
        items.append(item)
    items.sort(key=lambda row: (row["action_count"], row["improved_count"]), reverse=True)
    return {
        "definition": "汇总运营反馈、负责人跟进与备货处理；仅对可关联 ASIN/SKU 且具备前后周期数据的动作计算改善率",
        "total_actions": total_actions,
        "evaluable_actions": evaluable_actions,
        "improved_actions": improved_actions,
        "improvement_rate": _weekly_pct(improved_actions, evaluable_actions),
        "source_counts": source_counts,
        "items": items,
    }


def _weekly_ads_operator_metrics(periods: List[Dict[str, Any]], rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Build current/previous operator ad snapshots from already-scoped weekly aggregates."""
    period_count = len(periods)
    grouped: Dict[str, List[Dict[str, float]]] = {}
    for row in rows:
        operator = str(row.get("operator") or "未分配")
        snapshots = grouped.setdefault(operator, [
            {"cost_usd": 0.0, "ad_sales_usd": 0.0, "ad_orders": 0.0, "clicks": 0.0, "impressions": 0.0}
            for _ in range(period_count)
        ])
        index = _to_int(row.get("period_index"))
        if index < 0 or index >= period_count:
            continue
        for key in snapshots[index]:
            snapshots[index][key] += _to_float(row.get(key))

    def finish(snapshot: Dict[str, float]) -> Dict[str, Any]:
        normalized = {
            "cost_usd": _to_float(snapshot.get("cost_usd")),
            "ad_sales_usd": _to_float(snapshot.get("ad_sales_usd")),
            "ad_orders": _to_float(snapshot.get("ad_orders")),
            "clicks": _to_float(snapshot.get("clicks")),
            "impressions": _to_float(snapshot.get("impressions")),
        }
        cost = normalized["cost_usd"]
        ad_sales = normalized["ad_sales_usd"]
        orders = normalized["ad_orders"]
        clicks = normalized["clicks"]
        return {
            **{key: _round2(value) for key, value in normalized.items()},
            "acos": _round2(cost / ad_sales * 100) if ad_sales else None,
            "roas": _round2(ad_sales / cost) if cost else None,
            "cvr": _round2(orders / clicks * 100) if clicks else None,
        }

    result: Dict[str, Dict[str, Any]] = {}
    for operator, snapshots in grouped.items():
        current = finish(snapshots[-1]) if snapshots else finish({})
        previous = finish(snapshots[-2]) if len(snapshots) > 1 else current
        result[operator] = {
            "current": current,
            "previous": previous,
            "movement": {
                "cost_rate": _weekly_change_rate(current["cost_usd"], previous["cost_usd"]),
                "ad_sales_rate": _weekly_change_rate(current["ad_sales_usd"], previous["ad_sales_usd"]),
                "ad_orders_rate": _weekly_change_rate(current["ad_orders"], previous["ad_orders"]),
                "acos_delta_pp": _round2(current["acos"] - previous["acos"])
                    if current["acos"] is not None and previous["acos"] is not None else None,
            },
        }
    return result


def _weekly_issue_diagnosis(row: Dict[str, Any], ads: Dict[str, Any]) -> Dict[str, str]:
    movement = row.get("movement") or {}
    current_ads = ads.get("current") or {}
    previous_ads = ads.get("previous") or {}
    ad_movement = ads.get("movement") or {}
    cost_rate = ad_movement.get("cost_rate")
    ad_sales_rate = ad_movement.get("ad_sales_rate")
    acos_delta = ad_movement.get("acos_delta_pp")
    revenue_rate = movement.get("revenue_rate")

    if not current_ads and not previous_ads:
        return {"summary": "暂无广告数据，利润下降更可能来自自然销售或成本变化", "action": "复核销量结构、售价与成本"}
    if acos_delta is not None and acos_delta >= 5:
        return {"summary": f"广告效率恶化，ACOS上升 {acos_delta:.1f} 个百分点", "action": "优先处理高花费低转化广告"}
    if cost_rate is not None and cost_rate > 10 and ad_sales_rate is not None and ad_sales_rate < 0:
        return {"summary": "广告投入增加，但广告销售下降", "action": "检查搜索词、竞价与投放结构"}
    if cost_rate is not None and cost_rate < -20 and revenue_rate is not None and revenue_rate < 0:
        return {"summary": "广告明显缩量，销售额同步下降", "action": "确认盈利广告是否预算不足或误停"}
    if ad_sales_rate is not None and ad_sales_rate < -15:
        return {"summary": "广告销售下降，是本期经营下滑的重要拖累", "action": "定位广告订单下滑的Campaign和ASIN"}
    if revenue_rate is not None and revenue_rate < 0:
        return {"summary": "销售额下降，广告侧暂未发现同幅异常", "action": "检查自然流量、转化率、价格与库存"}
    return {"summary": "利润下降但销售相对稳定，优先检查成本与产品结构", "action": "复核低毛利SKU和异常费用"}


def _weekly_ph_operator_names(conn, sid_filter, group_type: Optional[str], merch: Optional[str]) -> List[str]:
    if group_type == "jp" or sid_filter == []:
        return []
    params: Dict[str, Any] = {"normal_status": "正常"}
    team_clause = _in_clause(PH_GROUPS, params, "weeklyphopteam")
    scope_clause = _sid_in_clause(sid_filter, params, "sid", "weeklyphopscope")
    rows = conn.execute(text(f"""
        SELECT DISTINCT TRIM(Merchandising) AS name
        FROM amz_shop_list
        WHERE {reporting_filter('ph', f'Marketing_Team IN ({team_clause})', 'sid')}
          AND TRIM(COALESCE(Store_status, '')) = :normal_status
          AND COALESCE(TRIM(Shop_Name), '') NOT LIKE 'BT%'
          AND TRIM(COALESCE(Merchandising, '')) <> ''
          {scope_clause}
    """), params).mappings().all()
    names = sorted({
        str(row.get("name") or "").strip()
        for row in rows
        if str(row.get("name") or "").strip() and str(row.get("name") or "").strip() not in PH_DEPARTED_DEVELOPERS
    })
    if merch:
        return [name for name in names if name == merch]
    return names


def _weekly_sale_ph_scope(
    sid_filter,
    params: Dict[str, Any],
    group_type: Optional[str],
    shop: Optional[str],
    merch: Optional[str],
    pers: Optional[str],
    prefix: str,
) -> str:
    sql = _sid_in_clause(sid_filter, params, "sale_all.sid", f"{prefix}scope")
    if group_type == "jp":
        sql += f" AND {reporting_team_condition('jp', 'sale_all.`group`', 'sale_all.sid', params, prefix + 'team', JP_GROUPS)}"
    else:
        sql += f" AND {reporting_team_condition('ph', 'sale_all.`group`', 'sale_all.sid', params, prefix + 'team', PH_REPORTING_GROUPS)}"
    sql += " AND COALESCE(TRIM(sale_all.shop_name), '') NOT LIKE 'BT%'"
    if group_type == "ph-au":
        sql += " AND UPPER(TRIM(SUBSTRING_INDEX(sale_all.shop_name, '-', -1))) = 'AU'"
    if shop:
        sql += f" AND sale_all.shop_name = :{prefix}shop"
        params[f"{prefix}shop"] = shop
    sql += _op_narrow(params, merch, pers, "s.Merchandising", "s.person_in_charge", prefix)
    sql += _weekly_excluded_operator_clause(params, "s.Merchandising", prefix + "exclude")
    return sql


_WEEKLY_COSTUME_TERMS = (
    "costume",
    "fancy dress",
    "dress-up",
    "dress up",
    "cosplay",
    "wig",
    "tutu",
    "masquerade",
    "装扮",
    "角色扮演",
    "假发",
    "面具",
    "披风",
    "化装服",
    "戏服",
)


def _is_costume_product(category: Any, product_name: Any) -> bool:
    text_value = f"{category or ''} {product_name or ''}".strip().lower()
    return any(term in text_value for term in _WEEKLY_COSTUME_TERMS)


def _build_weekly_au_attribution(
    conn,
    periods: List[Dict[str, Any]],
    sid_filter,
    group_type: Optional[str],
    shop: Optional[str],
    merch: Optional[str],
    pers: Optional[str],
    rate_map: Dict[tuple, float],
    action_asins: List[str],
    action_skus: List[str],
) -> Dict[str, Any]:
    if group_type == "jp":
        return {"enabled": False, "reason": "精铺周报不做 AU 铺货增长归因", "drivers": [], "top_products": [], "copy_to": []}
    if len(periods) < 2:
        return {"enabled": False, "reason": "不足两个周期，无法拆解增长来源", "drivers": [], "top_products": [], "copy_to": []}
    previous_period = periods[-2]
    current_period = periods[-1]
    params: Dict[str, Any] = {
        "sd": f"{previous_period['start']} 00:00:00",
        "ed": f"{current_period['end']} 23:59:59",
        "current_start": current_period["start"],
        "site": "AU",
    }
    cond = _weekly_sale_ph_scope(sid_filter, params, group_type, shop, merch, pers, "weeklyau")
    cond += " AND UPPER(TRIM(SUBSTRING_INDEX(sale_all.shop_name, '-', -1))) = :site"
    rows = [dict(row) for row in conn.execute(text(f"""
        SELECT CASE WHEN DATE(sale_all.order_time) >= :current_start THEN 1 ELSE 0 END AS bucket,
               sale_all.sid AS sid,
               COALESCE(NULLIF(TRIM(s.Marketing_Team), ''), '未分配') AS team,
               COALESCE(NULLIF(TRIM(s.Merchandising), ''), '未分配') AS operator,
               sale_all.shop_name AS shop,
               sale_all.currency AS currency,
               UPPER(TRIM(COALESCE(sale_all.ASIN, ''))) AS asin,
               UPPER(TRIM(COALESCE(sale_all.MSKU, ''))) AS local_sku,
               MAX(COALESCE(NULLIF(TRIM(sale_all.seller_category), ''), '')) AS seller_category,
               MAX(COALESCE(NULLIF(TRIM(sale_all.product_name), ''), '')) AS sale_product_name,
               SUM(COALESCE(sale_all.Sales, 0)) AS units,
               SUM(COALESCE(sale_all.Revenue, 0)) AS revenue
        FROM sale_all
        LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid
        WHERE sale_all.order_time >= :sd AND sale_all.order_time <= :ed
          {cond}
        GROUP BY bucket, sale_all.sid, team, operator, sale_all.shop_name, sale_all.currency, asin, local_sku
    """), params).mappings().all()]
    if not rows:
        return {"enabled": False, "reason": "AU 本期暂无可拆解销售数据", "drivers": [], "top_products": [], "copy_to": []}

    product_map: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        asin = str(row.get("asin") or "").strip().upper()
        sku = str(row.get("local_sku") or "").strip().upper()
        key = asin or sku
        if not key:
            continue
        item = product_map.setdefault(key, {
            "sid": row.get("sid"),
            "asin": asin,
            "sku": sku,
            "operator": row.get("operator") or "未分配",
            "shop": row.get("shop") or "",
            "seller_category": row.get("seller_category") or "",
            "sale_product_name": row.get("sale_product_name") or "",
            "previous_units": 0.0,
            "current_units": 0.0,
            "previous_revenue_usd": 0.0,
            "current_revenue_usd": 0.0,
        })
        bucket = _to_int(row.get("bucket"))
        period = current_period if bucket == 1 else previous_period
        revenue_usd = _convert_currency(
            _to_float(row.get("revenue")),
            row.get("currency"),
            "USD",
            rate_map,
            int(period["end"][:4]),
            int(period["end"][5:7]),
        )
        if bucket == 1:
            item["current_units"] += _to_float(row.get("units"))
            item["current_revenue_usd"] += revenue_usd
        else:
            item["previous_units"] += _to_float(row.get("units"))
            item["previous_revenue_usd"] += revenue_usd

    products = list(product_map.values())
    for item in products:
        item["delta_units"] = _round2(item["current_units"] - item["previous_units"])
        item["delta_revenue_usd"] = _round2(item["current_revenue_usd"] - item["previous_revenue_usd"])
        item["current_units"] = _round2(item["current_units"])
        item["previous_units"] = _round2(item["previous_units"])
        item["current_revenue_usd"] = _round2(item["current_revenue_usd"])
        item["previous_revenue_usd"] = _round2(item["previous_revenue_usd"])
    current_units = sum(_to_float(item["current_units"]) for item in products)
    previous_units = sum(_to_float(item["previous_units"]) for item in products)
    delta_units = current_units - previous_units
    current_revenue = sum(_to_float(item["current_revenue_usd"]) for item in products)
    previous_revenue = sum(_to_float(item["previous_revenue_usd"]) for item in products)
    top_products = sorted(
        products,
        key=lambda item: (
            _is_costume_product(item.get("seller_category"), item.get("sale_product_name")),
            -_to_float(item["delta_units"]),
            -_to_float(item["current_units"]),
        ),
    )[:8]
    for item in top_products:
        item.update({"lingxing_sku": "", "image_url": "", "product_name": "", "shelf_date": ""})
    if top_products and _table_exists(conn, "listing"):
        listing_params: Dict[str, Any] = {}
        listing_pairs = []
        for index, item in enumerate(top_products):
            sid_key = f"au_top_sid_{index}"
            asin_key = f"au_top_asin_{index}"
            listing_params[sid_key] = str(item.get("sid") or "")
            listing_params[asin_key] = str(item.get("asin") or "").upper()
            listing_pairs.append(
                f"(CAST(l.sid AS CHAR) = :{sid_key} AND UPPER(TRIM(l.asin)) = :{asin_key})"
            )
        listing_rows = [dict(row) for row in conn.execute(text(f"""
            SELECT l.sid,
                   UPPER(TRIM(l.asin)) AS asin,
                   MAX(COALESCE(NULLIF(TRIM(l.local_sku), ''), NULLIF(TRIM(l.seller_sku), ''), '')) AS lingxing_sku,
                   MAX(COALESCE(NULLIF(TRIM(l.local_name), ''), NULLIF(TRIM(l.item_name), ''), NULLIF(TRIM(l.title), ''), '')) AS product_name,
                   MAX(COALESCE(NULLIF(TRIM(l.small_image_url), ''), '')) AS image_url,
                   COALESCE(
                       (
                           SELECT MIN(DATE(na.shelf_time))
                           FROM new_arrival_monitoring_history na
                           WHERE CAST(na.sid AS UNSIGNED) = CAST(l.sid AS UNSIGNED)
                             AND CONVERT(na.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci =
                                 CONVERT(l.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
                       ),
                       (
                           SELECT MIN(DATE(pg.shelf_date))
                           FROM puhuo_listing_grade_snapshot pg
                           WHERE CAST(pg.sid AS UNSIGNED) = CAST(l.sid AS UNSIGNED)
                             AND CONVERT(pg.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci =
                                 CONVERT(l.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
                       ),
                       MIN(DATE(l.listing_date))
                   ) AS shelf_date
            FROM listing l
            WHERE {' OR '.join(listing_pairs)}
            GROUP BY l.sid, l.asin
        """), listing_params).mappings().all()]
        listing_map = {
            (str(row.get("sid") or ""), str(row.get("asin") or "").upper()): row
            for row in listing_rows
        }
        for item in top_products:
            detail = listing_map.get((str(item.get("sid") or ""), str(item.get("asin") or "").upper()))
            if not detail:
                continue
            item["lingxing_sku"] = str(detail.get("lingxing_sku") or "")
            item["image_url"] = str(detail.get("image_url") or "")
            item["product_name"] = str(detail.get("product_name") or "")
            item["shelf_date"] = str(detail.get("shelf_date") or "")

    new_reactivated = [item for item in products if _to_float(item["previous_units"]) <= 0 and _to_float(item["current_units"]) > 0]
    old_growth = [item for item in products if _to_float(item["previous_units"]) > 0 and _to_float(item["current_units"]) > _to_float(item["previous_units"])]
    head_products = sorted([item for item in products if _to_float(item["current_units"]) > 0], key=lambda item: item["current_units"], reverse=True)[:10]
    action_asin_set = {str(v).upper() for v in action_asins}
    action_sku_set = {str(v).upper() for v in action_skus}
    action_products = [
        item for item in products
        if (
            str(item.get("asin") or "").upper() in action_asin_set
            or str(item.get("sku") or "").upper() in action_sku_set
        )
        and _to_float(item.get("current_units")) > _to_float(item.get("previous_units"))
    ]

    def driver_payload(key: str, label: str, items: List[Dict[str, Any]], description: str) -> Dict[str, Any]:
        return {
            "key": key,
            "label": label,
            "value": _round2(sum(_to_float(item.get("delta_units")) for item in items)),
            "product_count": len(items),
            "revenue_delta_usd": _round2(sum(_to_float(item.get("delta_revenue_usd")) for item in items)),
            "description": description,
        }

    head_units = sum(_to_float(item.get("current_units")) for item in head_products)
    head_share = _weekly_pct(head_units, current_units)
    drivers = [
        driver_payload("new_reactivated", "新品/恢复动销", new_reactivated, "上周期无销量、本周期开始出单，优先看新品批次和恢复售卖链接"),
        driver_payload("old_growth", "老品继续放量", old_growth, "上周期已有销量、本周期继续增长，说明成熟款承接了主要增量"),
        {
            "key": "head_links",
            "label": "头部链接贡献",
            "value": _round2(head_units),
            "product_count": len(head_products),
            "revenue_delta_usd": _round2(sum(_to_float(item.get("current_revenue_usd")) for item in head_products)),
            "share": head_share,
            "description": "按本周期销量 Top10 估算头部链接对 AU 的承接能力",
        },
        driver_payload("action_products", "运营动作覆盖", action_products, "反馈动作中可识别 ASIN/SKU 且本周期改善的商品"),
        {
            "key": "market",
            "label": "市场原因",
            "value": None,
            "product_count": 0,
            "revenue_delta_usd": None,
            "description": "内部库暂无关键词/类目市场数据，不能仅凭本页确认市场需求变化",
        },
    ]
    copy_to = []
    if sum(_to_float(item.get("delta_units")) for item in new_reactivated) > 0:
        copy_to.append("把 AU 本周恢复动销/新品出单的品类、价格带、图片与广告开法抽样复盘，再迁移到 UK/DE 同类 SKU。")
    if head_share >= 45:
        copy_to.append("优先复制 AU 头部链接的库存保护与广告预算策略，UK/DE 先从同类头部款试点。")
    if action_products:
        copy_to.append("把已验证的运营动作沉淀为动作清单，按生命周期匹配到 UK/DE，先小批量验证改善率。")
    if not copy_to:
        copy_to.append("本周 AU 增长暂未能拆出明确可复制动作，建议先抽样查看 Top 增长 SKU 的价格、库存和广告变化。")
    return {
        "enabled": True,
        "period": {"previous": previous_period, "current": current_period},
        "summary": {
            "current_units": _round2(current_units),
            "previous_units": _round2(previous_units),
            "delta_units": _round2(delta_units),
            "unit_rate": _weekly_change_rate(current_units, previous_units),
            "current_revenue_usd": _round2(current_revenue),
            "previous_revenue_usd": _round2(previous_revenue),
            "revenue_rate": _weekly_change_rate(current_revenue, previous_revenue),
        },
        "drivers": drivers,
        "top_products": top_products,
        "copy_to": copy_to,
    }





WEEKLY_BATCH_MIN_SAMPLE = 30
WEEKLY_BATCH_JUDGMENT_BAND_PT = 5.0
WEEKLY_BATCH_BASELINE_LOOKBACK = 3
WEEKLY_BATCH_QUALITY_MIN_SAMPLE = 30
WEEKLY_BATCH_RELATIVE_BAND = 0.15
WEEKLY_BATCH_LIFT_HIGH = 1.2
WEEKLY_BATCH_LIFT_LOW = 0.8


def _weekly_batch_metric_mean(
    rows: List[Dict[str, Any]],
    key: str,
    sample_key: Optional[str] = None,
) -> Optional[float]:
    values = [
        _to_float(item.get(key))
        for item in rows
        if item.get(key) is not None
        and (sample_key is None or int(item.get(sample_key) or 0) >= WEEKLY_BATCH_QUALITY_MIN_SAMPLE)
    ]
    return sum(values) / len(values) if values else None



def _weekly_batch_window_success(units_by_site: Dict[str, float], days: int) -> bool:
    """SKU 任一站点在固定观察窗内达到对应累计销量门槛即成功。"""
    thresholds = WEEKLY_BATCH_SUCCESS_UNITS_BY_WINDOW.get(days)
    if not thresholds:
        return False
    for site, units in (units_by_site or {}).items():
        threshold = thresholds.get(str(site or "").upper(), thresholds["DEFAULT"])
        if _to_float(units) >= threshold:
            return True
    return False


def _weekly_batch_is_90d_head(units_by_site: Dict[str, float]) -> bool:
    """SKU 上架后 90 天任一站点达到头部累计销量门槛即为头部。"""
    for site, units in (units_by_site or {}).items():
        threshold = WEEKLY_BATCH_HEAD_90D_UNITS_BY_SITE.get(
            str(site or "").upper(),
            WEEKLY_BATCH_HEAD_90D_UNITS_BY_SITE["DEFAULT"],
        )
        if _to_float(units) >= threshold:
            return True
    return False


def _weekly_batch_dedupe_sales_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Remove rows returned twice when SKU and ASIN land in different IN chunks."""
    unique: Dict[tuple, Dict[str, Any]] = {}
    for row in rows:
        key = (
            row.get("order_date"),
            str(row.get("site") or ""),
            str(row.get("asin") or ""),
            str(row.get("local_sku") or ""),
        )
        unique.setdefault(key, row)
    return list(unique.values())


def _weekly_batch_apply_judgments(rows: List[Dict[str, Any]]) -> None:
    """以固定 D30/D60/D90 观察窗生成批次诊断和总监动作。"""
    for index, row in enumerate(rows):
        row["judgment_factors"] = []
        row["judgment_tone"] = "muted"
        eligible_30d = int(row.get("eligible_30d_count") or 0)
        if eligible_30d < WEEKLY_BATCH_MIN_SAMPLE:
            row["judgment"] = "观察期不足" if int(row.get("listed_count") or 0) >= WEEKLY_BATCH_MIN_SAMPLE else "样本不足"
            row["judgment_detail"] = f"D30可评SKU为{eligible_30d}，少于{WEEKLY_BATCH_MIN_SAMPLE}，暂不下结论"
            row["director_action"] = "等待D30样本成熟，不因自然观察期不足调整业务方向"
            continue
        prior = [
            item for item in rows[:index]
            if int(item.get("eligible_30d_count") or 0) >= WEEKLY_BATCH_MIN_SAMPLE
        ][-WEEKLY_BATCH_BASELINE_LOOKBACK:]
        if not prior:
            row["judgment"] = "基准批次"
            row["judgment_detail"] = "首个D30样本充足的上架批次，用作后续比较基准"
            row["director_action"] = "固化该批次的品类、定价、首图和首周广告，作为后续批次对照组"
            continue

        base_d30 = _weekly_batch_metric_mean(prior, "success_30d_rate", "eligible_30d_count") or 0.0
        d30 = _to_float(row.get("success_30d_rate"))
        delta = d30 - base_d30
        d60 = row.get("success_60d_rate")
        d90 = row.get("success_90d_rate")
        late_gain = _to_float(d60) - d30 if d60 is not None else None
        factors: List[Dict[str, str]] = [{
            "label": f"D30{'+' if delta >= 0 else ''}{delta:.1f}pt",
            "tone": "success" if delta >= WEEKLY_BATCH_JUDGMENT_BAND_PT else "danger" if delta <= -WEEKLY_BATCH_JUDGMENT_BAND_PT else "muted",
        }]
        if late_gain is not None:
            factors.append({"label": f"D60后程+{late_gain:.1f}pt", "tone": "success" if late_gain >= 10 else "muted"})
        if d90 is not None:
            factors.append({"label": f"D90 {d90:.1f}%", "tone": "success" if d90 >= d30 else "muted"})

        if delta >= WEEKLY_BATCH_JUDGMENT_BAND_PT:
            judgment, tone = "早期成功率提升", "success"
            action = "复盘本批次高成功品类、价格带、首图和首周广告，形成可复制清单"
        elif delta <= -WEEKLY_BATCH_JUDGMENT_BAND_PT and late_gain is not None and late_gain >= 10:
            judgment, tone = "起量偏慢", "warning"
            action = "前置Listing、定价和广告冷启动，把成功订单从D60提前到D30"
        elif delta <= -WEEKLY_BATCH_JUDGMENT_BAND_PT:
            judgment, tone = "批次转化偏弱", "danger"
            action = "抽查未达标SKU的库存、Listing和广告，暂停复制低成功品类"
        else:
            judgment, tone = "表现稳定", "muted"
            action = "保持当前策略，优先扩大高成功站点和品类的上架规模"

        row["judgment"] = judgment
        row["judgment_tone"] = tone
        row["judgment_baseline"] = _round2(base_d30)
        row["judgment_factors"] = factors[:3]
        row["judgment_detail"] = "；".join(item["label"] for item in factors)
        row["director_action"] = action


def _weekly_batch_finalize_rows(
    cohort_map: Dict[str, Dict[str, Any]],
    report_end: date,
) -> List[Dict[str, Any]]:
    """把 cohort bucket 终算成前端行。纯函数，无 IO。"""
    rows: List[Dict[str, Any]] = []
    total_current_7d_units = sum(
        _to_float(bucket.get("current_7d_units")) for bucket in cohort_map.values()
    )

    for cohort in sorted(cohort_map):
        row = dict(cohort_map[cohort])
        listed = int(row.get("listed_count") or 0)
        row["opening_count"] = listed
        for days in (30, 60, 90):
            eligible = int(row.get(f"eligible_{days}d_count") or 0)
            success = int(row.get(f"success_{days}d_count") or 0)
            row[f"success_{days}d_rate"] = _weekly_pct(success, eligible) if eligible else None
        eligible_90d = int(row.get("eligible_90d_count") or 0)
        head_90d = int(row.get("head_90d_count") or 0)
        row["head_90d_rate"] = _weekly_pct(head_90d, eligible_90d) if eligible_90d else None
        row["avg_ship_days"] = (
            _round2(row["ship_days"] / row["ship_count"]) if row["ship_count"] else None
        )
        row["avg_first_sale_days"] = (
            _round2(row["first_sale_days"] / row["first_sale_count"])
            if row["first_sale_count"] else None
        )
        row["current_7d_share"] = _weekly_pct(row["current_7d_units"], total_current_7d_units)
        site_units = row.pop("current_7d_units_by_site", {}) or {}
        main_site, main_site_units = max(
            site_units.items(),
            key=lambda item: _to_float(item[1]),
            default=(None, 0.0),
        )
        row["main_sales_site"] = main_site
        row["main_sales_site_units"] = _round2(main_site_units)
        row["main_sales_site_share"] = _weekly_pct(main_site_units, row["current_7d_units"])
        if int(row.get("eligible_90d_count") or 0) >= WEEKLY_BATCH_MIN_SAMPLE:
            row["sample_status"] = "正式判断"
        elif int(row.get("eligible_60d_count") or 0) >= WEEKLY_BATCH_MIN_SAMPLE:
            row["sample_status"] = "D60可评"
        elif int(row.get("eligible_30d_count") or 0) >= WEEKLY_BATCH_MIN_SAMPLE:
            row["sample_status"] = "D30可评"
        elif listed >= WEEKLY_BATCH_MIN_SAMPLE:
            row["sample_status"] = "观察期不足"
        else:
            row["sample_status"] = "样本不足"
        row.pop("ship_days", None)
        row.pop("first_sale_days", None)
        rows.append(row)

    
    
    if total_current_7d_units > 0 and rows:
        share_residual = _round2(100.0 - sum(_to_float(row.get("current_7d_share")) for row in rows))
        leading_row = max(rows, key=lambda item: _to_float(item.get("current_7d_units")))
        leading_row["current_7d_share"] = _round2(
            _to_float(leading_row.get("current_7d_share")) + share_residual
        )
    _weekly_batch_apply_judgments(rows)
    return rows


def _weekly_batch_director_advice(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    mature = [row for row in rows if int(row.get("eligible_30d_count") or 0) >= WEEKLY_BATCH_MIN_SAMPLE]
    if not mature:
        return {
            "headline": "等待首个D30成熟批次",
            "summary": "当前没有不少于30个可评SKU的批次，不建议据此调整选品或投放方向。",
            "actions": ["继续补齐上架、库存和首周广告动作，待D30样本成熟后复盘。"],
        }
    latest = mature[-1]
    actions = [latest.get("director_action") or "复盘最近成熟批次并固化有效动作。"]
    d30 = _to_float(latest.get("success_30d_rate"))
    d60 = latest.get("success_60d_rate")
    if d60 is not None and _to_float(d60) - d30 >= 10:
        actions.append("D60较D30明显修复，重点缩短新品冷启动，而不是立即否定选品。")
    if _to_float(latest.get("current_7d_share")) >= 20:
        actions.append("该批次仍是近7天主力，优先保护库存并延续盈利广告。")
    return {
        "headline": f"{latest.get('cohort')} 上架批次：{latest.get('judgment')}",
        "summary": f"D30成功率{d30:.1f}%，可评{int(latest.get('eligible_30d_count') or 0)}个SKU。",
        "actions": actions[:3],
    }


def _build_weekly_new_product_batches(
    conn,
    report_end: date,
    sid_filter,
    group_type: Optional[str],
    shop: Optional[str],
    merch: Optional[str],
) -> Dict[str, Any]:
    if group_type == "jp":
        return {"enabled": False, "reason": "精铺周报不统计 PH 新品批次", "items": [], "definition": ""}
    if not _table_exists(conn, "productList"):
        return {"enabled": False, "reason": "productList 表不存在", "items": [], "definition": ""}
    people = _weekly_ph_operator_names(conn, sid_filter, group_type, merch)
    if not people:
        return {"enabled": False, "reason": "当前权限范围暂无有效 PH 开品人员", "items": [], "definition": ""}

    current_month_start = date(report_end.year, report_end.month, 1)
    cohort_start = date(report_end.year, 1, 1)
    cohort_end = current_month_start - timedelta(days=1)
    product_lookup_start = cohort_start - timedelta(days=WEEKLY_BATCH_PRODUCT_LOOKBACK_DAYS)
    current_7d_start = report_end - timedelta(days=6)
    product_params: Dict[str, Any] = {
        "product_lookup_start": str(product_lookup_start),
        "cohort_end_exclusive": str(current_month_start),
    }
    people_clause = _in_clause(people, product_params, "weeklybatchperson")
    missing_clause = _in_clause(PH_MISSING_ERP_PRODUCT_SKUS, product_params, "weeklybatchmissing")
    abandoned_sql, _abandoned_count, _abandoned_meta = _ph_abandoned_product_match_sql(
        "p",
        product_params,
        "weeklybatchabandoned",
        include_api_skus=False,
    )
    product_rows = [dict(row) for row in conn.execute(text(f"""
        SELECT UPPER(TRIM(p.sku)) AS sku,
               COALESCE(NULLIF(TRIM(p.product_name), ''), '') AS product_name,
               TRIM(p.product_developer) AS developer,
               DATE(FROM_UNIXTIME(p.create_time)) AS opened_date
        FROM productList p
        JOIN (
            SELECT sku, MAX(id) AS max_id
            FROM productList
            WHERE sku NOT LIKE '%-%'
              AND sku LIKE '%PH%'
              AND create_time >= UNIX_TIMESTAMP(:product_lookup_start)
              AND create_time < UNIX_TIMESTAMP(:cohort_end_exclusive)
            GROUP BY sku
        ) pick ON pick.max_id = p.id
        WHERE TRIM(p.product_developer) IN ({people_clause})
          AND UPPER(TRIM(p.sku)) NOT IN ({missing_clause})
          AND NOT {abandoned_sql}
    """), product_params).mappings().all()]
    if not product_rows:
        return {"enabled": True, "items": [], "definition": "按首次上架月份分批，固定比较D30/D60/D90成功率。"}

    products: Dict[str, Dict[str, Any]] = {}
    for row in product_rows:
        sku = str(row.get("sku") or "").strip().upper()
        opened_date = row.get("opened_date")
        if not sku or not isinstance(opened_date, date):
            continue
        products[sku] = {
            "sku": sku,
            "cohort": None,
            "developer": row.get("developer") or "未分配",
            "opened_date": opened_date,
            "units_30d": 0.0,
            "units_60d": 0.0,
            "units_90d": 0.0,
            "units_30d_by_site": {},
            "units_60d_by_site": {},
            "units_90d_by_site": {},
            "current_7d_units": 0.0,
            "current_7d_units_by_site": {},
            "ship_date": None,
            "shelf_date": None,
            "shelf_date_rank": None,
            "first_sale_date": None,
        }
    skus = sorted(products)

    if _table_exists(conn, "sku_details") and _table_exists(conn, "shipping_process"):
        for index in range(0, len(skus), WEEKLY_BATCH_QUERY_CHUNK_SIZE):
            chunk = skus[index:index + WEEKLY_BATCH_QUERY_CHUNK_SIZE]
            ship_params: Dict[str, Any] = {}
            ship_clause = _in_clause(chunk, ship_params, f"weeklybatchship{index}")
            ship_rows = conn.execute(text(f"""
                SELECT UPPER(TRIM(sd.sku_code)) AS sku,
                       MIN(DATE(sp.start_time)) AS ship_date
                FROM sku_details sd
                JOIN shipping_process sp ON sp.serial_number = sd.serial_number
                WHERE sd.sku_code IN ({ship_clause})
                  AND sp.start_time IS NOT NULL
                  AND COALESCE(sp.status, '') <> 'CANCELED'
                GROUP BY UPPER(TRIM(sd.sku_code))
            """), ship_params).mappings().all()
            for ship_row in ship_rows:
                sku = str(ship_row.get("sku") or "").strip().upper()
                ship_date = ship_row.get("ship_date")
                if sku in products and isinstance(ship_date, date):
                    products[sku]["ship_date"] = ship_date

    asin_to_skus: Dict[str, set] = {}
    sku_to_asins: Dict[str, set] = {}
    for index in range(0, len(skus), WEEKLY_BATCH_QUERY_CHUNK_SIZE):
        chunk = skus[index:index + WEEKLY_BATCH_QUERY_CHUNK_SIZE]
        listing_params: Dict[str, Any] = {}
        sku_clause = _in_clause(chunk, listing_params, f"weeklybatchsku{index}")
        listing_rows = conn.execute(text(f"""
            SELECT UPPER(TRIM(COALESCE(NULLIF(local_sku, ''), NULLIF(seller_sku, ''), ''))) AS sku,
                   UPPER(TRIM(COALESCE(asin, ''))) AS asin,
                   DATE(listing_date) AS listing_date
            FROM listing
            WHERE asin IS NOT NULL AND asin <> ''
              AND (
                UPPER(TRIM(COALESCE(local_sku, ''))) IN ({sku_clause})
                OR UPPER(TRIM(COALESCE(seller_sku, ''))) IN ({sku_clause})
              )
        """), listing_params).mappings().all()
        for listing_row in listing_rows:
            sku = str(listing_row.get("sku") or "").strip().upper()
            asin = str(listing_row.get("asin") or "").strip().upper()
            if not sku or sku not in products or not asin:
                continue
            asin_to_skus.setdefault(asin, set()).add(sku)
            sku_to_asins.setdefault(sku, set()).add(asin)
            listing_date = listing_row.get("listing_date")
            item = products[sku]
            if (
                isinstance(listing_date, date)
                and (
                    item.get("shelf_date_rank") is None
                    or item.get("shelf_date_rank") > 3
                    or (
                        item.get("shelf_date_rank") == 3
                        and (item.get("shelf_date") is None or listing_date < item["shelf_date"])
                    )
                )
            ):
                item["shelf_date"] = listing_date
                item["shelf_date_rank"] = 3

    asins = sorted(asin_to_skus)
    shelf_sources = []
    if _table_exists(conn, "new_arrival_monitoring_history"):
        shelf_sources.append((1, "new_arrival_monitoring_history", "sku", "asin", "shelf_date"))
    if _table_exists(conn, "puhuo_listing_grade_snapshot"):
        shelf_sources.append((
            2,
            "puhuo_listing_grade_snapshot",
            "COALESCE(NULLIF(local_sku, ''), NULLIF(seller_sku, ''))",
            "asin",
            "shelf_date",
        ))
    for index in range(0, max(len(skus), len(asins), 1), WEEKLY_BATCH_QUERY_CHUNK_SIZE):
        sku_chunk = skus[index:index + WEEKLY_BATCH_QUERY_CHUNK_SIZE]
        asin_chunk = asins[index:index + WEEKLY_BATCH_QUERY_CHUNK_SIZE]
        if not sku_chunk and not asin_chunk:
            continue
        shelf_params: Dict[str, Any] = {}
        shelf_queries = []
        for rank, table_name, sku_column, asin_column, date_column in shelf_sources:
            scope_parts = []
            if sku_chunk:
                scope_parts.append(
                    f"UPPER(TRIM(COALESCE({sku_column}, ''))) IN "
                    f"({_in_clause(sku_chunk, shelf_params, f'weeklybatchshelf{index}r{rank}sku')})"
                )
            if asin_chunk:
                scope_parts.append(
                    f"UPPER(TRIM(COALESCE({asin_column}, ''))) IN "
                    f"({_in_clause(asin_chunk, shelf_params, f'weeklybatchshelf{index}r{rank}asin')})"
                )
            shelf_queries.append(f"""
                SELECT {rank} AS source_rank,
                       UPPER(TRIM(COALESCE({sku_column}, ''))) AS sku,
                       UPPER(TRIM(COALESCE({asin_column}, ''))) AS asin,
                       MIN(DATE({date_column})) AS shelf_date
                FROM {table_name}
                WHERE {date_column} IS NOT NULL
                  AND ({' OR '.join(scope_parts)})
                GROUP BY UPPER(TRIM(COALESCE({sku_column}, ''))),
                         UPPER(TRIM(COALESCE({asin_column}, '')))
            """)
        if not shelf_queries:
            continue
        shelf_rows = conn.execute(
            text(" UNION ALL ".join(shelf_queries)),
            shelf_params,
        ).mappings().all()
        for shelf_row in shelf_rows:
            shelf_date = shelf_row.get("shelf_date")
            if not isinstance(shelf_date, date):
                continue
            targets = set()
            shelf_sku = str(shelf_row.get("sku") or "").strip().upper()
            shelf_asin = str(shelf_row.get("asin") or "").strip().upper()
            if shelf_sku in products:
                targets.add(shelf_sku)
            targets.update(asin_to_skus.get(shelf_asin, set()))
            source_rank = int(shelf_row.get("source_rank") or 99)
            for sku in targets:
                item = products.get(sku)
                if not item:
                    continue
                current_rank = item.get("shelf_date_rank")
                current_date = item.get("shelf_date")
                if (
                    current_rank is None
                    or source_rank < current_rank
                    or (source_rank == current_rank and (current_date is None or shelf_date < current_date))
                ):
                    item["shelf_date"] = shelf_date
                    item["shelf_date_rank"] = source_rank

    for item in products.values():
        shelf_date = item.get("shelf_date")
        if isinstance(shelf_date, date) and cohort_start <= shelf_date < current_month_start:
            item["cohort"] = shelf_date.strftime("%Y-%m")

    sales_rows: List[Dict[str, Any]] = []
    for index in range(0, max(len(skus), len(asins), 1), WEEKLY_BATCH_QUERY_CHUNK_SIZE):
        sku_chunk = skus[index:index + WEEKLY_BATCH_QUERY_CHUNK_SIZE]
        asin_chunk = asins[index:index + WEEKLY_BATCH_QUERY_CHUNK_SIZE]
        if not sku_chunk and not asin_chunk:
            continue
        sales_params: Dict[str, Any] = {
            "sd": f"{cohort_start} 00:00:00",
            "ed": f"{report_end} 23:59:59",
        }
        sales_cond = _weekly_sale_ph_scope(sid_filter, sales_params, group_type, shop, None, None, f"weeklybatch{index}")
        product_parts = []
        if sku_chunk:
            product_parts.append(f"sale_all.MSKU IN ({_in_clause(sku_chunk, sales_params, f'weeklybatchsale{index}sku')})")
        if asin_chunk:
            product_parts.append(f"sale_all.ASIN IN ({_in_clause(asin_chunk, sales_params, f'weeklybatchsale{index}asin')})")
        sales_rows.extend(dict(row) for row in conn.execute(text(f"""
            SELECT DATE(sale_all.order_time) AS order_date,
                   UPPER(TRIM(SUBSTRING_INDEX(sale_all.shop_name, '-', -1))) AS site,
                   UPPER(TRIM(COALESCE(sale_all.ASIN, ''))) AS asin,
                   UPPER(TRIM(COALESCE(sale_all.MSKU, ''))) AS local_sku,
                   SUM(COALESCE(sale_all.Sales, 0)) AS units
            FROM sale_all
            LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid
            WHERE sale_all.order_time >= :sd AND sale_all.order_time <= :ed
              {sales_cond}
              AND ({' OR '.join(product_parts)})
            GROUP BY order_date, site, asin, local_sku
        """), sales_params).mappings().all())

    for row in _weekly_batch_dedupe_sales_rows(sales_rows):
        order_date = row.get("order_date")
        if not isinstance(order_date, date):
            continue
        targets = set()
        local_sku = str(row.get("local_sku") or "").strip().upper()
        asin = str(row.get("asin") or "").strip().upper()
        if local_sku in products:
            targets.add(local_sku)
        targets.update(asin_to_skus.get(asin, set()))
        units = _to_float(row.get("units"))
        site = str(row.get("site") or "").strip().upper() or "未知"
        for sku in targets:
            item = products.get(sku)
            if not item:
                continue
            shelf_date = item.get("shelf_date")
            if not isinstance(shelf_date, date):
                continue
            days = (order_date - shelf_date).days
            if days >= 0 and (item["first_sale_date"] is None or order_date < item["first_sale_date"]):
                item["first_sale_date"] = order_date
            if 0 <= days < 30:
                item["units_30d"] += units
                item["units_30d_by_site"][site] = item["units_30d_by_site"].get(site, 0.0) + units
            if 0 <= days < 60:
                item["units_60d"] += units
                item["units_60d_by_site"][site] = item["units_60d_by_site"].get(site, 0.0) + units
            if 0 <= days < 90:
                item["units_90d"] += units
                item["units_90d_by_site"][site] = item["units_90d_by_site"].get(site, 0.0) + units
            if days >= 0 and order_date >= current_7d_start:
                item["current_7d_units"] += units
                item["current_7d_units_by_site"][site] = (
                    item["current_7d_units_by_site"].get(site, 0.0) + units
                )

    cohort_map: Dict[str, Dict[str, Any]] = {}
    for item in products.values():
        cohort = item["cohort"]
        if not cohort:
            continue
        bucket = cohort_map.setdefault(cohort, {
            "cohort": cohort,
            "listed_count": 0,
            "eligible_30d_count": 0,
            "success_30d_count": 0,
            "eligible_60d_count": 0,
            "success_60d_count": 0,
            "eligible_90d_count": 0,
            "success_90d_count": 0,
            "head_90d_count": 0,
            "ship_count": 0,
            "ship_days": 0,
            "first_sale_count": 0,
            "first_sale_days": 0,
            "current_7d_units": 0.0,
            "current_7d_active_count": 0,
            "current_7d_units_by_site": {},
        })
        bucket["listed_count"] += 1
        ship_date = item.get("ship_date")
        if isinstance(ship_date, date) and ship_date >= item["opened_date"]:
            bucket["ship_count"] += 1
            bucket["ship_days"] += (ship_date - item["opened_date"]).days
        first_sale_date = item.get("first_sale_date")
        shelf_date = item.get("shelf_date")
        if (
            isinstance(first_sale_date, date)
            and isinstance(shelf_date, date)
            and first_sale_date >= shelf_date
        ):
            bucket["first_sale_count"] += 1
            bucket["first_sale_days"] += (first_sale_date - shelf_date).days
        bucket["current_7d_units"] += item["current_7d_units"]
        for site, units in item["current_7d_units_by_site"].items():
            bucket["current_7d_units_by_site"][site] = (
                bucket["current_7d_units_by_site"].get(site, 0.0) + units
            )
        if item["current_7d_units"] > 0:
            bucket["current_7d_active_count"] += 1
        shelf_date = item.get("shelf_date")
        if isinstance(shelf_date, date) and shelf_date <= report_end - timedelta(days=29):
            bucket["eligible_30d_count"] += 1
            if _weekly_batch_window_success(item["units_30d_by_site"], 30):
                bucket["success_30d_count"] += 1
        if isinstance(shelf_date, date) and shelf_date <= report_end - timedelta(days=59):
            bucket["eligible_60d_count"] += 1
            if _weekly_batch_window_success(item["units_60d_by_site"], 60):
                bucket["success_60d_count"] += 1
        if isinstance(shelf_date, date) and shelf_date <= report_end - timedelta(days=89):
            bucket["eligible_90d_count"] += 1
            if _weekly_batch_window_success(item["units_90d_by_site"], 90):
                bucket["success_90d_count"] += 1
            if _weekly_batch_is_90d_head(item["units_90d_by_site"]):
                bucket["head_90d_count"] += 1

    rows = _weekly_batch_finalize_rows(cohort_map, report_end)
    return {
        "enabled": True,
        "window": {"start": str(cohort_start), "end": str(cohort_end)},
        "definition": "按首次上架月份分批；D30累计销量AU达到3单、其他站点达到5单，D60分别达到6/10单，D90分别达到9/15单即判定成功；D90头部为AU日均达到0.5单、其他站点日均达到1单；各观察窗只使用已满对应天数的有效上架SKU。",
        "director_advice": _weekly_batch_director_advice(rows),
        "items": rows,
    }


@router.get("/weekly-report")
@cached_endpoint()
def weekly_report(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    endDate: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    include_batches: bool = True,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Management weekly report, loaded lazily by the BI weekly-report tab."""
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {
                "success": True,
                "periods": [],
                "summary": {},
                "trend": [],
                "details": {},
                "actions": [],
                "issues": [],
                "quality": {
                    "definition": "上架满30天、Listing有效且FBA可售>0；历史从未出单计为无效在售",
                    "window": {},
                    "mature_active_count": 0,
                    "effective_sales_count": 0,
                    "ineffective_count": 0,
                    "ineffective_rate": 0,
                    "ineffective_items": [],
                    "dormant_count": 0,
                    "dormant_rate": 0,
                    "dormant_items": [],
                    "detail_truncated": False,
                    "dormant_detail_truncated": False,
                },
                **_weekly_empty_insights("当前账号权限范围无可分析店铺"),
            }

        latest = conn.execute(text("""
            SELECT LEAST(
              COALESCE((SELECT DATE(MAX(order_time)) FROM sale_all), CURRENT_DATE),
              COALESCE((SELECT DATE(MAX(datetime)) FROM margin), CURRENT_DATE)
            ) AS latest_date
        """)).scalar()
        report_end = _parse_end_date(endDate, datetime.combine(latest or date.today(), datetime.min.time()))
        periods = _weekly_periods(report_end)
        range_start = periods[0]["start"]
        range_end = periods[-1]["end"]
        merch = _norm_filter(merchandising)
        pers = _norm_filter(person)

        sales_params: Dict[str, Any] = {"sd": f"{range_start} 00:00:00", "ed": f"{range_end} 23:59:59", "period_start": range_start}
        sales_cond = _scope_and_group(sid_filter, sales_params, group_type)
        if shop:
            sales_cond += " AND sale_all.shop_name = :weeklyshop"
            sales_params["weeklyshop"] = shop
        sales_cond += _op_narrow(sales_params, merch, pers, "s.Merchandising", "s.person_in_charge", "weekly")
        sales_cond += _weekly_excluded_operator_clause(sales_params, "s.Merchandising", "weeklysales")
        sales_rows = [dict(row) for row in conn.execute(text(f"""
            SELECT FLOOR(DATEDIFF(DATE(sale_all.order_time), :period_start) / 7) AS period_index,
                   COALESCE(NULLIF(TRIM(s.Marketing_Team), ''), '未分配') AS team,
                   COALESCE(NULLIF(TRIM(s.Merchandising), ''), '未分配') AS operator,
                   UPPER(TRIM(SUBSTRING_INDEX(sale_all.shop_name, '-', -1))) AS site,
                   sale_all.shop_name AS shop, sale_all.currency AS currency,
                   SUM(sale_all.Sales) AS units, SUM(sale_all.Revenue) AS revenue
            FROM sale_all
            LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid
            WHERE sale_all.order_time >= :sd AND sale_all.order_time <= :ed {sales_cond}
            GROUP BY period_index, team, operator, site, sale_all.shop_name, sale_all.currency
        """), sales_params).mappings().all()]

        profit_params: Dict[str, Any] = {"sd": f"{range_start} 00:00:00", "ed": f"{range_end} 23:59:59", "period_start": range_start}
        profit_cond = _sid_in_clause(sid_filter, profit_params, "m.sid", "weeklymscope")
        if group_type == "jp":
            profit_cond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', profit_params, 'weeklymteam', JP_GROUPS)}"
        elif group_type in ("ph", "ph-au"):
            profit_cond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', profit_params, 'weeklymteam', PH_REPORTING_GROUPS)}"
        if group_type == "ph-au":
            profit_cond += " AND UPPER(TRIM(SUBSTRING_INDEX(m.shop, '-', -1))) = 'AU'"
        if shop:
            profit_cond += " AND m.shop = :weeklymshop"
            profit_params["weeklymshop"] = shop
        profit_cond += _op_narrow(profit_params, merch, pers, "s.Merchandising", "s.person_in_charge", "weeklym")
        profit_cond += _weekly_excluded_operator_clause(profit_params, "s.Merchandising", "weeklyprofit")
        profit_rows = [dict(row) for row in conn.execute(text(f"""
            SELECT FLOOR(DATEDIFF(DATE(m.datetime), :period_start) / 7) AS period_index,
                   COALESCE(NULLIF(TRIM(s.Marketing_Team), ''), '未分配') AS team,
                   COALESCE(NULLIF(TRIM(s.Merchandising), ''), '未分配') AS operator,
                   UPPER(TRIM(SUBSTRING_INDEX(m.shop, '-', -1))) AS site,
                   m.shop AS shop, m.Currency AS currency, SUM(m.Gross_profit) AS profit
            FROM margin m
            LEFT JOIN amz_shop_list s ON m.sid = s.sid
            WHERE m.datetime >= :sd AND m.datetime <= :ed {profit_cond}
            GROUP BY period_index, team, operator, site, m.shop, m.Currency
        """), profit_params).mappings().all()]

        rate_map = _fetch_exchange_rates(conn, sorted({int(period["end"][:4]) for period in periods}))
        site_rows = _weekly_entity_rows(periods, sales_rows, profit_rows, rate_map, "site")
        operator_rows = _weekly_entity_rows(periods, sales_rows, profit_rows, rate_map, "operator")
        shop_rows = _weekly_entity_rows(periods, sales_rows, profit_rows, rate_map, "shop")

        ads_params: Dict[str, Any] = {
            "sd": range_start,
            "ed": range_end,
            "period_start": range_start,
        }
        ads_cond = _sid_in_clause(sid_filter, ads_params, "s.sid", "weeklyadsscope")
        if group_type == "jp":
            ads_cond += f" AND {reporting_team_condition('jp', 's.Marketing_Team', 's.sid', ads_params, 'weeklyadsteam', JP_GROUPS)}"
        elif group_type in ("ph", "ph-au"):
            ads_cond += f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', ads_params, 'weeklyadsteam', PH_REPORTING_GROUPS)}"
        if group_type == "ph-au":
            ads_cond += " AND UPPER(TRIM(SUBSTRING_INDEX(d.shop_name, '-', -1))) = 'AU'"
        if shop:
            ads_cond += " AND d.shop_name = :weeklyadsshop"
            ads_params["weeklyadsshop"] = shop
        ads_cond += _op_narrow(ads_params, merch, pers, "s.Merchandising", "s.person_in_charge", "weeklyads")
        ads_cond += _weekly_excluded_operator_clause(ads_params, "s.Merchandising", "weeklyadsoperator")
        ads_rows = [dict(row) for row in conn.execute(text(f"""
            SELECT FLOOR(DATEDIFF(d.report_date, :period_start) / 7) AS period_index,
                   COALESCE(NULLIF(TRIM(s.Merchandising), ''), '未分配') AS operator,
                   SUM(d.cost * COALESCE(er.rate_to_usd, 1)) AS cost_usd,
                   SUM(d.sales * COALESCE(er.rate_to_usd, 1)) AS ad_sales_usd,
                   SUM(d.orders) AS ad_orders,
                   SUM(d.clicks) AS clicks,
                   SUM(d.impressions) AS impressions
            FROM sp_report_daily d FORCE INDEX (idx_shop_entity_date)
            JOIN amz_shop_list s ON s.Shop_Name = d.shop_name
            LEFT JOIN monthly_exchange_rate er
              ON er.currency_code = COALESCE(s.Currency, 'USD')
             AND er.year = YEAR(d.report_date) AND er.month = MONTH(d.report_date)
            WHERE d.report_date >= :sd AND d.report_date <= :ed
              AND d.entity_level = '商品广告' {ads_cond}
            GROUP BY period_index, operator
        """), ads_params).mappings().all()]
        ads_by_operator = _weekly_ads_operator_metrics(periods, ads_rows)

        overall_weeks = []
        for index in range(len(periods)):
            overall_weeks.append({
                "units": _round2(sum(row["weeks"][index]["units"] for row in shop_rows)),
                "revenue_usd": _round2(sum(row["weeks"][index]["revenue_usd"] for row in shop_rows)),
                "revenue_cny": _round2(sum(row["weeks"][index]["revenue_cny"] for row in shop_rows)),
                "profit_cny": _round2(sum(row["weeks"][index]["profit_cny"] for row in shop_rows)),
            })
        for index, values in enumerate(overall_weeks):
            values["gross_margin_rate"] = _round2(values["profit_cny"] / values["revenue_cny"] * 100) if values["revenue_cny"] else 0
            values["period"] = periods[index]
        current = overall_weeks[-1] if overall_weeks else {"units": 0, "revenue_usd": 0, "revenue_cny": 0, "profit_cny": 0, "gross_margin_rate": 0}
        previous = overall_weeks[-2] if len(overall_weeks) > 1 else current
        movement = _classify_weekly_change(current["profit_cny"], previous["profit_cny"], current["revenue_usd"], previous["revenue_usd"], current["units"], previous["units"])

        
        
        
        
        quality_end = date.fromisoformat(periods[-1]["end"])
        quality_start = quality_end - timedelta(days=29)
        quality_params: Dict[str, Any] = {
            "quality_start": quality_start,
            "quality_end": quality_end,
            "quality_normal": "正常",
        }
        quality_cond = _sid_in_clause(sid_filter, quality_params, "ml.sid", "weeklyqualityscope")
        if group_type == "jp":
            quality_cond += f" AND {reporting_team_condition('jp', 's.Marketing_Team', 's.sid', quality_params, 'weeklyqualityteam', JP_GROUPS)}"
        elif group_type in ("ph", "ph-au"):
            quality_cond += f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', quality_params, 'weeklyqualityteam', PH_REPORTING_GROUPS)}"
        if group_type == "ph-au":
            quality_cond += " AND UPPER(TRIM(SUBSTRING_INDEX(s.Shop_Name, '-', -1))) = 'AU'"
        if shop:
            quality_cond += " AND s.Shop_Name = :weeklyqualityshop"
            quality_params["weeklyqualityshop"] = shop
        quality_cond += _op_narrow(
            quality_params,
            merch,
            pers,
            "s.Merchandising",
            "s.person_in_charge",
            "weeklyquality",
        )
        quality_rows = [dict(row) for row in conn.execute(text(f"""
            SELECT ml.sid, ml.asin, ml.sku, ml.product_name,
                   s.Shop_Name AS shop, s.Merchandising AS operator,
                   UPPER(TRIM(SUBSTRING_INDEX(s.Shop_Name, '-', -1))) AS site,
                   COALESCE(sa.sales_30d, 0) AS sales_30d,
                   EXISTS (
                       SELECT 1
                       FROM sale_all history
                       WHERE history.sid = ml.sid
                         AND history.ASIN = ml.asin
                         AND COALESCE(history.Sales, 0) > 0
                       LIMIT 1
                   ) AS has_historical_sale,
                   COALESCE(DATE(na.shelf_date), DATE(pg.shelf_date), DATE(ml.listing_date)) AS shelf_date
            FROM (
                SELECT l.sid, l.asin,
                       MAX(COALESCE(NULLIF(l.local_sku, ''), NULLIF(l.seller_sku, ''), '')) AS sku,
                       MAX(COALESCE(NULLIF(l.local_name, ''), NULLIF(l.item_name, ''), NULLIF(l.title, ''), '')) AS product_name,
                       MIN(DATE(l.listing_date)) AS listing_date
                FROM listing l
                WHERE l.status = '1' AND IFNULL(l.is_delete, 0) = 0
                  AND l.asin IS NOT NULL AND l.asin <> ''
                  AND CAST(COALESCE(NULLIF(l.afn_fulfillable_quantity, ''), '0') AS DECIMAL(18,4)) > 0
                GROUP BY l.sid, l.asin
            ) ml
            JOIN amz_shop_list s ON CAST(s.sid AS UNSIGNED) = CAST(ml.sid AS UNSIGNED)
            LEFT JOIN (
                SELECT sid, asin, MIN(DATE(shelf_time)) AS shelf_date
                FROM new_arrival_monitoring_history
                WHERE shelf_time IS NOT NULL AND asin IS NOT NULL AND asin <> ''
                GROUP BY sid, asin
            ) na ON CAST(na.sid AS UNSIGNED) = CAST(ml.sid AS UNSIGNED)
                AND CONVERT(na.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci =
                    CONVERT(ml.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
            LEFT JOIN (
                SELECT sid, asin, MIN(DATE(shelf_date)) AS shelf_date
                FROM puhuo_listing_grade_snapshot
                WHERE shelf_date IS NOT NULL AND asin IS NOT NULL AND asin <> ''
                GROUP BY sid, asin
            ) pg ON CAST(pg.sid AS UNSIGNED) = CAST(ml.sid AS UNSIGNED)
                AND CONVERT(pg.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci =
                    CONVERT(ml.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
            LEFT JOIN (
                SELECT sid, ASIN AS asin, SUM(COALESCE(Sales, 0)) AS sales_30d
                FROM sale_all
                WHERE order_time >= :quality_start
                  AND order_time < DATE_ADD(:quality_end, INTERVAL 1 DAY)
                GROUP BY sid, ASIN
            ) sa ON CAST(sa.sid AS UNSIGNED) = CAST(ml.sid AS UNSIGNED)
                AND CONVERT(sa.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci =
                    CONVERT(ml.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
            WHERE TRIM(COALESCE(s.Store_status, '')) = :quality_normal
              AND COALESCE(TRIM(s.Shop_Name), '') NOT LIKE 'BT%'
              AND COALESCE(DATE(na.shelf_date), DATE(pg.shelf_date), DATE(ml.listing_date)) IS NOT NULL
              AND DATEDIFF(:quality_end, COALESCE(DATE(na.shelf_date), DATE(pg.shelf_date), DATE(ml.listing_date))) >= 30
              {quality_cond}
        """), quality_params).mappings().all()]
        ineffective_rows = [
            row for row in quality_rows
            if _to_float(row.get("sales_30d")) <= 0 and not bool(row.get("has_historical_sale"))
        ]
        dormant_rows = [
            row for row in quality_rows
            if _to_float(row.get("sales_30d")) <= 0 and bool(row.get("has_historical_sale"))
        ]
        effective_rows = [row for row in quality_rows if _to_float(row.get("sales_30d")) > 0]
        mature_active_count = len(quality_rows)
        ineffective_count = len(ineffective_rows)
        dormant_count = len(dormant_rows)

        def quality_items(rows):
            return [
                {
                    "sid": str(row.get("sid") or ""),
                    "asin": str(row.get("asin") or ""),
                    "sku": str(row.get("sku") or ""),
                    "product_name": str(row.get("product_name") or ""),
                    "shop": str(row.get("shop") or ""),
                    "operator": str(row.get("operator") or ""),
                    "site": str(row.get("site") or ""),
                    "shelf_date": str(row.get("shelf_date") or ""),
                }
                for row in rows[:200]
            ]

        quality = {
            "definition": "上架满30天、Listing有效且FBA可售>0；历史从未出单计为无效在售",
            "window": {"start": str(quality_start), "end": str(quality_end)},
            "mature_active_count": mature_active_count,
            "effective_sales_count": len(effective_rows),
            "ineffective_count": ineffective_count,
            "ineffective_rate": _round2(ineffective_count / mature_active_count * 100) if mature_active_count else 0,
            "ineffective_items": quality_items(ineffective_rows),
            "dormant_count": dormant_count,
            "dormant_rate": _round2(dormant_count / mature_active_count * 100) if mature_active_count else 0,
            "dormant_items": quality_items(dormant_rows),
            "detail_truncated": ineffective_count > 200,
            "dormant_detail_truncated": dormant_count > 200,
        }

        feedback_params: Dict[str, Any] = {"fsd": periods[-1]["start"], "fed": periods[-1]["end"]}
        visible_operators = sorted({row.get("operator") for row in operator_rows if row.get("operator") and row.get("operator") != "未分配"})
        feedback_cond = " AND 1 = 0"
        if visible_operators:
            feedback_cond = f" AND operator_name IN ({_in_clause(visible_operators, feedback_params, 'weeklyfbop')})"
        feedback_rows = conn.execute(text(f"""
            SELECT operator_name, task_detail_text, notes
            FROM ops_daily_feedback
            WHERE feedback_date >= :fsd AND feedback_date <= :fed
              AND is_current = 1 AND approval_status <> 'CANCELED' {feedback_cond}
            ORDER BY feedback_date DESC, submitted_at DESC, id DESC
        """), feedback_params).mappings().all()
        feedback_by_operator: Dict[str, Dict[str, Any]] = {}
        known_shops = sorted({str(row.get("shop") or "").strip() for row in sales_rows if row.get("shop")})
        for feedback_row in feedback_rows:
            operator_name = str(feedback_row["operator_name"] or "").strip()
            if not operator_name:
                continue
            operator_feedback = feedback_by_operator.setdefault(
                operator_name,
                {"count": 0, "summaries": [], "asins": set(), "skus": set(), "incomplete_count": 0},
            )
            operator_feedback["count"] += 1
            action_text = _extract_action_text("\n".join([
                str(feedback_row.get("task_detail_text") or ""),
                str(feedback_row.get("notes") or ""),
            ]))
            action_lines = _split_action_lines(action_text)
            if _action_types(action_text) == ["填写不完整"] or not action_lines:
                operator_feedback["incomplete_count"] += 1
                continue
            entities = _extract_entities(action_text, known_shops)
            operator_feedback["asins"].update(entities["asins"])
            operator_feedback["skus"].update(entities["skus"])
            for action_line in action_lines:
                summary = action_line if len(action_line) <= 58 else f"{action_line[:58]}…"
                if summary not in operator_feedback["summaries"]:
                    operator_feedback["summaries"].append(summary)

        action_records: List[Dict[str, Any]] = [
            {
                "source": "feedback",
                "source_label": "运营反馈",
                "operator": operator_name,
                **feedback,
            }
            for operator_name, feedback in feedback_by_operator.items()
            if feedback["summaries"]
        ]

        followup_start = f"{periods[-1]['start']} 00:00:00"
        followup_end = f"{periods[-1]['end']} 23:59:59"
        followup_params: Dict[str, Any] = {"start": followup_start, "end": followup_end}
        followup_cond = " AND 1 = 0"
        if visible_operators:
            followup_cond = f" AND operator_name IN ({_in_clause(visible_operators, followup_params, 'weeklyfollowupop')})"
        try:
            followup_rows = db.execute(text(f"""
                SELECT operator_name, action_text
                FROM puhuo_conversation_actions
                WHERE created_at >= :start AND created_at <= :end {followup_cond}
                ORDER BY created_at DESC, id DESC
            """), followup_params).mappings().all()
            followup_by_operator: Dict[str, Dict[str, Any]] = {}
            for followup_row in followup_rows:
                operator_name = str(followup_row.get("operator_name") or "").strip()
                action_text = str(followup_row.get("action_text") or "").strip()
                if not operator_name or not action_text:
                    continue
                record = followup_by_operator.setdefault(
                    operator_name,
                    {"count": 0, "summaries": [], "asins": set(), "skus": set(), "incomplete_count": 0},
                )
                record["count"] += 1
                entities = _extract_entities(action_text, known_shops)
                record["asins"].update(entities["asins"])
                record["skus"].update(entities["skus"])
                for action_line in (_split_action_lines(action_text) or [action_text]):
                    summary = action_line if len(action_line) <= 58 else f"{action_line[:58]}…"
                    if summary not in record["summaries"]:
                        record["summaries"].append(summary)
            action_records.extend({
                "source": "manager_followup",
                "source_label": "负责人跟进",
                "operator": operator_name,
                **record,
            } for operator_name, record in followup_by_operator.items() if record["summaries"])
        except Exception:
            db.rollback()
            _logger.warning("weekly report manager follow-up query failed", exc_info=True)

        restock_params: Dict[str, Any] = {"start": followup_start, "end": followup_end}
        restock_cond = " AND 1 = 0"
        if visible_operators:
            restock_cond = f" AND operator_name IN ({_in_clause(visible_operators, restock_params, 'weeklyrestockop')})"
        try:
            restock_rows = conn.execute(text(f"""
                SELECT operator_name, asin, local_sku, action, note, advice_text
                FROM restock_stage_action_log
                WHERE created_at >= :start AND created_at <= :end {restock_cond}
                ORDER BY created_at DESC, id DESC
            """), restock_params).mappings().all()
            restock_by_operator: Dict[str, Dict[str, Any]] = {}
            for restock_row in restock_rows:
                operator_name = str(restock_row.get("operator_name") or "").strip()
                if not operator_name:
                    continue
                record = restock_by_operator.setdefault(
                    operator_name,
                    {"count": 0, "summaries": [], "asins": set(), "skus": set(), "incomplete_count": 0},
                )
                record["count"] += 1
                asin = str(restock_row.get("asin") or "").strip().upper()
                sku = str(restock_row.get("local_sku") or "").strip().upper()
                if asin:
                    record["asins"].add(asin)
                if sku:
                    record["skus"].add(sku)
                summary_text = " · ".join(filter(None, [
                    str(restock_row.get("action") or "").strip(),
                    str(restock_row.get("note") or "").strip(),
                    str(restock_row.get("advice_text") or "").strip(),
                ])) or "备货处理"
                summary = summary_text if len(summary_text) <= 58 else f"{summary_text[:58]}…"
                if summary not in record["summaries"]:
                    record["summaries"].append(summary)
            action_records.extend({
                "source": "restock",
                "source_label": "备货处理",
                "operator": operator_name,
                **record,
            } for operator_name, record in restock_by_operator.items() if record["summaries"])
        except Exception:
            _logger.warning("weekly report restock action query failed", exc_info=True)

        action_asins = sorted({asin for record in action_records for asin in record["asins"]})
        action_skus = sorted({sku for record in action_records for sku in record["skus"]})
        action_sales_rows: List[Dict[str, Any]] = []
        action_profit_rows: List[Dict[str, Any]] = []
        if action_asins or action_skus:
            action_sales_params: Dict[str, Any] = {
                "sd": f"{range_start} 00:00:00", "ed": f"{range_end} 23:59:59", "period_start": range_start,
            }
            action_sales_cond = _scope_and_group(sid_filter, action_sales_params, group_type)
            if shop:
                action_sales_cond += " AND sale_all.shop_name = :weeklyactionshop"
                action_sales_params["weeklyactionshop"] = shop
            action_sales_cond += _op_narrow(action_sales_params, merch, pers, "s.Merchandising", "s.person_in_charge", "weeklyaction")
            action_sales_cond += _weekly_excluded_operator_clause(action_sales_params, "s.Merchandising", "weeklyactionsales")
            product_parts = []
            if action_asins:
                product_parts.append(f"UPPER(TRIM(COALESCE(sale_all.ASIN, ''))) IN ({_in_clause(action_asins, action_sales_params, 'weeklyactionasin')})")
            if action_skus:
                product_parts.append(f"UPPER(TRIM(COALESCE(sale_all.MSKU, ''))) IN ({_in_clause(action_skus, action_sales_params, 'weeklyactionsku')})")
            action_sales_rows = [dict(row) for row in conn.execute(text(f"""
                SELECT FLOOR(DATEDIFF(DATE(sale_all.order_time), :period_start) / 7) AS period_index,
                       COALESCE(NULLIF(TRIM(s.Marketing_Team), ''), '未分配') AS team,
                       COALESCE(NULLIF(TRIM(s.Merchandising), ''), '未分配') AS operator,
                       sale_all.shop_name AS shop, sale_all.currency AS currency,
                       UPPER(TRIM(COALESCE(sale_all.ASIN, ''))) AS asin,
                       UPPER(TRIM(COALESCE(sale_all.MSKU, ''))) AS local_sku,
                       SUM(sale_all.Sales) AS units, SUM(sale_all.Revenue) AS revenue
                FROM sale_all
                LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid
                WHERE sale_all.order_time >= :sd AND sale_all.order_time <= :ed
                  {action_sales_cond} AND ({' OR '.join(product_parts)})
                GROUP BY period_index, team, operator, sale_all.shop_name, sale_all.currency, asin, local_sku
            """), action_sales_params).mappings().all()]

            action_profit_params: Dict[str, Any] = {
                "sd": f"{range_start} 00:00:00", "ed": f"{range_end} 23:59:59", "period_start": range_start,
            }
            action_profit_cond = _sid_in_clause(sid_filter, action_profit_params, "m.sid", "weeklyactionmscope")
            if group_type == "jp":
                action_profit_cond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', action_profit_params, 'weeklyactionmteam', JP_GROUPS)}"
            elif group_type in ("ph", "ph-au"):
                action_profit_cond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', action_profit_params, 'weeklyactionmteam', PH_REPORTING_GROUPS)}"
            if group_type == "ph-au":
                action_profit_cond += " AND UPPER(TRIM(SUBSTRING_INDEX(m.shop, '-', -1))) = 'AU'"
            if shop:
                action_profit_cond += " AND m.shop = :weeklyactionmshop"
                action_profit_params["weeklyactionmshop"] = shop
            action_profit_cond += _op_narrow(action_profit_params, merch, pers, "s.Merchandising", "s.person_in_charge", "weeklyactionm")
            action_profit_cond += _weekly_excluded_operator_clause(action_profit_params, "s.Merchandising", "weeklyactionprofit")
            margin_parts = []
            if action_asins:
                margin_parts.append(f"UPPER(TRIM(COALESCE(m.ASIN, ''))) IN ({_in_clause(action_asins, action_profit_params, 'weeklyactionmasin')})")
            if action_skus:
                sku_placeholders = _in_clause(action_skus, action_profit_params, "weeklyactionmsku")
                margin_parts.append(f"UPPER(TRIM(COALESCE(NULLIF(m.SKU, ''), m.seller_sku, ''))) IN ({sku_placeholders})")
            action_profit_rows = [dict(row) for row in conn.execute(text(f"""
                SELECT FLOOR(DATEDIFF(DATE(m.datetime), :period_start) / 7) AS period_index,
                       COALESCE(NULLIF(TRIM(s.Marketing_Team), ''), '未分配') AS team,
                       COALESCE(NULLIF(TRIM(s.Merchandising), ''), '未分配') AS operator,
                       m.shop AS shop, m.Currency AS currency,
                       UPPER(TRIM(COALESCE(m.ASIN, ''))) AS asin,
                       UPPER(TRIM(COALESCE(NULLIF(m.SKU, ''), m.seller_sku, ''))) AS local_sku,
                       SUM(m.Gross_profit) AS profit
                FROM margin m
                LEFT JOIN amz_shop_list s ON m.sid = s.sid
                WHERE m.datetime >= :sd AND m.datetime <= :ed
                  {action_profit_cond} AND ({' OR '.join(margin_parts)})
                GROUP BY period_index, team, operator, m.shop, m.Currency, asin, local_sku
            """), action_profit_params).mappings().all()]

        actions = []
        operator_team = {row.get("operator"): row.get("team") for row in operator_rows}
        for action_record in action_records:
            operator_name = str(action_record.get("operator") or "").strip()
            if not operator_name or not action_record["summaries"]:
                continue
            asins = set(action_record["asins"])
            skus = set(action_record["skus"])
            scoped_sales = [
                row for row in action_sales_rows
                if row.get("operator") == operator_name
                and (str(row.get("asin") or "").upper() in asins or str(row.get("local_sku") or "").upper() in skus)
            ]
            scoped_profit = [
                row for row in action_profit_rows
                if row.get("operator") == operator_name
                and (str(row.get("asin") or "").upper() in asins or str(row.get("local_sku") or "").upper() in skus)
            ]
            scoped_rows = _weekly_entity_rows(periods, scoped_sales, scoped_profit, rate_map, "operator") if (asins or skus) else []
            scoped = scoped_rows[0] if scoped_rows else None
            actions.append({
                "team": operator_team.get(operator_name),
                "operator": operator_name,
                "source": action_record["source"],
                "source_label": action_record["source_label"],
                "action_count": action_record["count"] - action_record["incomplete_count"],
                "incomplete_count": action_record["incomplete_count"],
                "action_summaries": action_record["summaries"][:3],
                "action_summary_all": action_record["summaries"],
                "action_summary_count": len(action_record["summaries"]),
                "scope": {"asins": sorted(asins), "skus": sorted(skus)},
                "scope_label": f"动作产品 {len(asins) + len(skus)} 个" if (asins or skus) else "未识别动作产品",
                "evaluable": bool((asins or skus) and scoped),
                "current": scoped["current"] if scoped else None,
                "previous": scoped["previous"] if scoped else None,
                "movement": scoped["movement"] if scoped else None,
            })
        actions.sort(
            key=lambda row: (row["action_count"], _to_float((row.get("current") or {}).get("profit_cny"))),
            reverse=True,
        )
        incomplete_feedback = [
            {
                "operator": operator_name,
                "team": operator_team.get(operator_name),
                "count": feedback["incomplete_count"],
            }
            for operator_name, feedback in feedback_by_operator.items()
            if feedback["incomplete_count"] > 0
        ]

        issues = []
        for row in operator_rows:
            if row.get("operator") in (None, "", "未分配", "数字化"):
                continue
            profit_rate = row["movement"].get("profit_rate")
            if profit_rate is None or profit_rate >= 0:
                continue
            operator_ads = ads_by_operator.get(row.get("operator") or "", {})
            diagnosis = _weekly_issue_diagnosis(row, operator_ads)
            issues.append({
                "team": row.get("team"), "operator": row.get("operator"),
                "reason": "利润较上一周期下降", "current": row["current"], "previous": row["previous"],
                "movement": row["movement"], "ads": operator_ads,
                "diagnosis": diagnosis["summary"], "suggested_action": diagnosis["action"],
            })
        issues.sort(key=lambda row: row["movement"].get("profit_rate") if row["movement"].get("profit_rate") is not None else 0)
        insights = _weekly_empty_insights()
        insights["au_attribution"] = _build_weekly_au_attribution(
            conn,
            periods,
            sid_filter,
            group_type,
            shop,
            merch,
            pers,
            rate_map,
            action_asins,
            action_skus,
        )
        insights["new_product_batches"] = (
            _build_weekly_new_product_batches(
                conn,
                date.fromisoformat(periods[-1]["end"]),
                sid_filter,
                group_type,
                shop,
                merch,
            )
            if include_batches
            else {"enabled": False, "deferred": True, "items": []}
        )
        insights["action_effectiveness"] = _build_weekly_action_effectiveness(actions)

        return {
            "success": True,
            "periods": periods,
            "summary": {"current": current, "previous": previous, "movement": movement},
            "quality": quality,
            "conclusion": _weekly_trend_conclusion(overall_weeks, site_rows, True),
            "trend": overall_weeks,
            "details": {"site": site_rows, "operator": operator_rows, "shop": shop_rows},
            "actions": actions,
            "incomplete_feedback": incomplete_feedback,
            "issues": issues[:12],
            "au_attribution": insights["au_attribution"],
            "new_product_batches": insights["new_product_batches"],
            "action_effectiveness": insights["action_effectiveness"],
            "meta": _weekly_report_meta(periods, group_type, shop),
        }


@router.get("/weekly-report/new-product-batches")
@cached_endpoint(ttl=1800)
def weekly_report_new_product_batches(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    endDate: Optional[str] = None,
    merchandising: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Load the expensive weekly new-product cohort analysis independently."""
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {"enabled": False, "items": [], "reason": "当前账号权限范围无可分析店铺"}

        latest = conn.execute(text("""
            SELECT LEAST(
              COALESCE((SELECT DATE(MAX(order_time)) FROM sale_all), CURRENT_DATE),
              COALESCE((SELECT DATE(MAX(datetime)) FROM margin), CURRENT_DATE)
            ) AS latest_date
        """)).scalar()
        report_end = _parse_end_date(
            endDate,
            datetime.combine(latest or date.today(), datetime.min.time()),
        )
        return _build_weekly_new_product_batches(
            conn,
            report_end.date(),
            sid_filter,
            group_type,
            shop,
            _norm_filter(merchandising),
        )


@router.get("/weekly-trend-4weeks")
@cached_endpoint()
def weekly_trend_4weeks(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    endDate: Optional[str] = None,
    source: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if _is_dpt_source(source):
        now = _parse_end_date(endDate, datetime.now() - timedelta(days=2))
        weeks = []
        for i in range(5):
            end = now - timedelta(days=i * 7)
            start = end - timedelta(days=6)
            weeks.append({
                "start": _fmt_date(start),
                "end": _fmt_date(end),
                "label": f"{_fmt_date(start)[5:]}~{_fmt_date(end)[5:]}",
            })
        weeks.reverse()

        eng = _get_engine()
        with connect_with_retry(eng) as conn:
            temp = []
            for i, w in enumerate(weeks):
                params: Dict[str, Any] = {"sd": f"{w['start']} 00:00:00", "ed": f"{w['end']} 23:59:59"}
                date_clause = _dpt_date_collect_clause(params, w["start"], w["end"], f"dptweekdate{i}")
                cond = _dpt_condition(current_user, db, params, group_type, shop, prefix=f"dptweek{i}")
                rows = conn.execute(text(f"""
                    SELECT SUM(CAST(`Sales` AS UNSIGNED)) as total
                    FROM dpt_sales
                    WHERE {date_clause} {cond}
                """), params).mappings().first()
                temp.append({
                    "date": w["label"],
                    "sales_volume": _to_int(rows["total"]) if rows else 0,
                    "revenue_usd": 0,
                    "profit_cny": 0,
                    "gross_margin_rate": 0,
                })

        result = []
        for i in range(1, len(temp)):
            curr, prev = temp[i], temp[i - 1]
            vg = _round2((curr["sales_volume"] - prev["sales_volume"]) / prev["sales_volume"] * 100) if prev["sales_volume"] > 0 else 0
            result.append({**curr, "volume_growth": vg})
        return result
    merch = _norm_filter(merchandising)
    pers = _norm_filter(person)
    has_op = bool(merch) or bool(pers)
    op_join = " LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if has_op else ""

    def_now = _yesterday()
    now = _parse_end_date(endDate, def_now)
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []
        rate_map = _fetch_exchange_rates(conn, [now.year])

        weeks = []
        for i in range(5):
            end = now - timedelta(days=i * 7)
            start = end - timedelta(days=6)
            weeks.append({
                "start": _fmt_date(start), "end": _fmt_date(end),
                "label": f"{_fmt_date(start)[5:]}~{_fmt_date(end)[5:]}",
            })
        weeks.reverse()

        temp = []
        for w in weeks:
            sp: Dict[str, Any] = {"sd": f"{w['start']} 00:00:00", "ed": f"{w['end']} 23:59:59"}
            cond = _scope_and_group(sid_filter, sp, group_type)
            if shop:
                cond += " AND sale_all.shop_name = :shop"
                sp["shop"] = shop
            cond += _op_narrow(sp, merch, pers, "s.Merchandising", "s.person_in_charge")
            sales_rows = conn.execute(text(f"""
                SELECT sale_all.currency, SUM(Sales) as s, SUM(Revenue) as r FROM sale_all{op_join}
                WHERE order_time >= :sd AND order_time <= :ed {cond} GROUP BY sale_all.currency
            """), sp).mappings().all()

            pp: Dict[str, Any] = {"sd": f"{w['start']} 00:00:00", "ed": f"{w['end']} 23:59:59"}
            pcond = ""
            if group_type == "jp":
                pcond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', pp, 'mteam', JP_GROUPS)}"
            elif group_type == "ph":
                pcond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', pp, 'mteam', PH_REPORTING_GROUPS)}"
            pcond += _sid_in_clause(sid_filter, pp, "m.sid", "mscope")
            if shop:
                pcond += " AND m.shop = :mshop"
                pp["mshop"] = shop
            pcond += _op_narrow(pp, merch, pers, "s.Merchandising", "s.person_in_charge", prefix="mop")
            profit_join = " LEFT JOIN amz_shop_list s ON m.sid = s.sid" if has_op else ""
            profit_rows = conn.execute(text(f"""
                SELECT m.Currency as c, SUM(m.Gross_profit) as p
                FROM margin m{profit_join}
                WHERE m.datetime >= :sd AND m.datetime <= :ed {pcond} GROUP BY c
            """), pp).mappings().all()

            vol = rev_usd = rev_cny = prof_cny = 0.0
            for r in sales_rows:
                vol += _to_int(r["s"])
                rev_usd += _convert_currency(r["r"], r["currency"], "USD", rate_map, now.year, now.month)
                rev_cny += _convert_currency(r["r"], r["currency"], "CNY", rate_map, now.year, now.month)
            for r in profit_rows:
                prof_cny += _convert_currency(r["p"], r["c"], "CNY", rate_map, now.year, now.month)
            gm = (prof_cny / rev_cny * 100) if rev_cny > 0 else 0
            temp.append({
                "date": w["label"], "sales_volume": int(vol),
                "revenue_usd": _round2(rev_usd), "profit_cny": _round2(prof_cny),
                "gross_margin_rate": _round2(gm),
            })

        result = []
        for i in range(1, len(temp)):
            curr, prev = temp[i], temp[i - 1]
            vg = _round2((curr["sales_volume"] - prev["sales_volume"]) / prev["sales_volume"] * 100) if prev["sales_volume"] > 0 else 0
            result.append({**curr, "volume_growth": vg})
        return result






@router.get("/monthly-trend-4months")
@cached_endpoint()
def monthly_trend_4months(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    endDate: Optional[str] = None,
    source: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if _is_dpt_source(source):
        now = _parse_end_date(endDate, datetime.now() - timedelta(days=2))
        months = []
        for i in range(4):
            yy = now.year
            mm = now.month - i
            while mm <= 0:
                mm += 12
                yy -= 1
            start = f"{yy}-{mm:02d}-01"
            end = _fmt_date(now) if i == 0 else f"{yy}-{mm:02d}-{_month_last_day(yy, mm):02d}"
            months.append({"year": yy, "month": mm, "start": start, "end": end, "label": f"{yy}-{mm:02d}"})
        months.reverse()

        eng = _get_engine()
        with connect_with_retry(eng) as conn:
            result = []
            for i, m in enumerate(months):
                params: Dict[str, Any] = {"sd": f"{m['start']} 00:00:00", "ed": f"{m['end']} 23:59:59"}
                date_clause = _dpt_date_collect_clause(params, m["start"], m["end"], f"dptmonthdate{i}")
                cond = _dpt_condition(current_user, db, params, group_type, shop, prefix=f"dptmonth{i}")
                rows = conn.execute(text(f"""
                    SELECT SUM(CAST(`Sales` AS UNSIGNED)) as total
                    FROM dpt_sales
                    WHERE {date_clause} {cond}
                """), params).mappings().first()
                result.append({
                    "date": m["label"],
                    "revenue_usd": 0,
                    "revenue_cny": 0,
                    "profit_cny": 0,
                    "sales_volume": _to_int(rows["total"]) if rows else 0,
                    "gross_margin_rate": 0,
                    "volume_growth": 0,
                })
            for i in range(1, len(result)):
                prev, curr = result[i - 1], result[i]
                curr["volume_growth"] = _round2((curr["sales_volume"] - prev["sales_volume"]) / prev["sales_volume"] * 100) if prev["sales_volume"] > 0 else 0
            return result
    merch = _norm_filter(merchandising)
    pers = _norm_filter(person)
    has_op = bool(merch) or bool(pers)
    op_join = " LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if has_op else ""

    def_now = _yesterday()
    now = _parse_end_date(endDate, def_now)
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []

        months = []
        for i in range(4):
            yy = now.year
            mm = now.month - i
            while mm <= 0:
                mm += 12
                yy -= 1
            start = f"{yy}-{mm:02d}-01"
            if i == 0:
                end = _fmt_date(now)
            else:
                end = f"{yy}-{mm:02d}-{_month_last_day(yy, mm):02d}"
            months.append({"year": yy, "month": mm, "start": start, "end": end, "label": f"{yy}-{mm:02d}"})
        months.reverse()

        rate_map = _fetch_exchange_rates(conn, list({m["year"] for m in months}))
        result = []
        for m in months:
            sp: Dict[str, Any] = {"sd": f"{m['start']} 00:00:00", "ed": f"{m['end']} 23:59:59"}
            cond = _scope_and_group(sid_filter, sp, group_type)
            if shop:
                cond += " AND sale_all.shop_name = :shop"
                sp["shop"] = shop
            cond += _op_narrow(sp, merch, pers, "s.Merchandising", "s.person_in_charge")
            sales_rows = conn.execute(text(f"""
                SELECT sale_all.currency, SUM(Sales) as s, SUM(Revenue) as r FROM sale_all{op_join}
                WHERE order_time >= :sd AND order_time <= :ed {cond} GROUP BY sale_all.currency
            """), sp).mappings().all()

            pp: Dict[str, Any] = {"sd": f"{m['start']} 00:00:00", "ed": f"{m['end']} 23:59:59"}
            pcond = ""
            if group_type == "jp":
                pcond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', pp, 'mteam', JP_GROUPS)}"
            elif group_type == "ph":
                pcond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', pp, 'mteam', PH_REPORTING_GROUPS)}"
            pcond += _sid_in_clause(sid_filter, pp, "m.sid", "mscope")
            if shop:
                pcond += " AND m.shop = :mshop"
                pp["mshop"] = shop
            pcond += _op_narrow(pp, merch, pers, "s.Merchandising", "s.person_in_charge", prefix="mop")
            profit_join = " LEFT JOIN amz_shop_list s ON m.sid = s.sid" if has_op else ""
            profit_rows = conn.execute(text(f"""
                SELECT m.Currency as c, SUM(m.Gross_profit) as p
                FROM margin m{profit_join}
                WHERE m.datetime >= :sd AND m.datetime <= :ed {pcond} GROUP BY c
            """), pp).mappings().all()

            vol = rev_usd = rev_cny = prof_cny = 0.0
            for r in sales_rows:
                vol += _to_int(r["s"])
                rev_usd += _convert_currency(r["r"], r["currency"], "USD", rate_map, m["year"], m["month"])
                rev_cny += _convert_currency(r["r"], r["currency"], "CNY", rate_map, m["year"], m["month"])
            for r in profit_rows:
                prof_cny += _convert_currency(r["p"], r["c"], "CNY", rate_map, m["year"], m["month"])
            gm = (prof_cny / rev_cny * 100) if rev_cny > 0 else 0
            result.append({
                "date": m["label"], "revenue_usd": _round2(rev_usd), "revenue_cny": _round2(rev_cny),
                "profit_cny": _round2(prof_cny), "sales_volume": int(vol), "gross_margin_rate": _round2(gm),
            })

        for i in range(1, len(result)):
            prev, curr = result[i - 1], result[i]
            curr["volume_growth"] = _round2((curr["sales_volume"] - prev["sales_volume"]) / prev["sales_volume"] * 100) if prev["sales_volume"] > 0 else 0
        return result







@router.get("/daily-trend-7days")
@cached_endpoint()
def daily_trend_7days(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    source: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    include_archived_history: bool = False,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    merch = _norm_filter(merchandising)
    pers = _norm_filter(person)
    has_op = bool(merch) or bool(pers)
    op_join = " LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if has_op else ""
    start_in = startDate or start
    end_in = endDate or end

    def parse_in(v):
        if not v:
            return None
        try:
            return datetime.strptime(str(v).strip()[:10], "%Y-%m-%d")
        except (ValueError, TypeError):
            return None

    default_end = (datetime.now() - timedelta(days=2)) if _is_dpt_source(source) else _yesterday()
    end_date = parse_in(end_in) or default_end
    start_date = parse_in(start_in) or (end_date - timedelta(days=6))
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    calc_start = start_date - timedelta(days=1)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        use_archived_scope = include_archived_history and end_date.year < datetime.now().year
        sid_filter = (
            _resolve_sid_filter_including_archived(current_user, db, conn)
            if use_archived_scope
            else _resolve_sid_filter(current_user, db, conn)
        )
        if sid_filter == []:
            return []
        if _is_dpt_source(source):
            params: Dict[str, Any] = {"sd": f"{_fmt_date(calc_start)} 00:00:00", "ed": f"{_fmt_date(end_date)} 23:59:59"}
            date_clause = _dpt_date_collect_clause(params, calc_start, end_date, "dpttrenddate")
            cond = _dpt_condition(current_user, db, params, group_type, shop, prefix="dpttrend")
            try:
                rows = conn.execute(text(f"""
                    SELECT
                        DATE(date_collect) as date,
                        SUM(CAST(`Sales` AS UNSIGNED)) as sales,
                        SUM(CAST(`Sales_Revenue` AS DECIMAL(18,2))) as rev_cny
                    FROM dpt_sales
                    WHERE {date_clause} {cond}
                    GROUP BY DATE(date_collect)
                """), params).mappings().all()
            except Exception as exc:
                print(f"[mwkj2:dpt] /daily-trend-7days 降级为空: {exc}")
                rows = []
            mp: Dict[str, Dict[str, Any]] = {}
            keys: List[str] = []
            d = calc_start
            while d <= end_date:
                k = _fmt_date(d)
                keys.append(k)
                mp[k] = {"date": k, "sales_volume": 0, "revenue_usd": 0.0, "profit_cny": 0.0}
                d += timedelta(days=1)
            rate_map = _fetch_exchange_rates(conn, [end_date.year])
            usd_to_cny = ((rate_map.get(end_date.year) or {}).get(end_date.month) or {}).get("USD", {}).get("cny") or DEFAULT_CNY_RATE
            for r in rows:
                k = _fmt_date(r["date"])
                if k in mp:
                    mp[k]["sales_volume"] = _to_int(r["sales"])
                    rev_cny = _to_float(r["rev_cny"])
                    mp[k]["revenue_usd"] = rev_cny / usd_to_cny if rev_cny else 0.0
            sorted_data = [mp[k] for k in keys]
            start_key = _fmt_date(start_date)
            start_index = next((i for i, x in enumerate(sorted_data) if x["date"] == start_key), -1)
            if start_index < 1:
                start_index = 1
            result = []
            for i in range(start_index, len(sorted_data)):
                curr, prev = sorted_data[i], sorted_data[i - 1]
                result.append({
                    **curr,
                    "revenue_usd": _round2(curr["revenue_usd"]),
                    "profit_cny": 0,
                    "volume_growth": _round2((curr["sales_volume"] - prev["sales_volume"]) / prev["sales_volume"] * 100) if prev["sales_volume"] > 0 else 0,
                })
            return result
        rate_map = _fetch_exchange_rates(conn, list(range(calc_start.year, end_date.year + 1)))

        sp: Dict[str, Any] = {"sd": f"{_fmt_date(calc_start)} 00:00:00", "ed": f"{_fmt_date(end_date)} 23:59:59"}
        cond = _scope_and_group(sid_filter, sp, group_type)
        if shop:
            cond += " AND sale_all.shop_name = :shop"
            sp["shop"] = shop
        cond += _op_narrow(sp, merch, pers, "s.Merchandising", "s.person_in_charge")
        sales_rows = conn.execute(text(f"""
            SELECT order_time as date, sale_all.currency, SUM(Sales) as sales, SUM(Revenue) as revenue
            FROM sale_all{op_join}
            WHERE order_time >= :sd AND order_time <= :ed {cond}
            GROUP BY order_time, sale_all.currency
        """), sp).mappings().all()

        pp: Dict[str, Any] = {"sd": f"{_fmt_date(calc_start)} 00:00:00", "ed": f"{_fmt_date(end_date)} 23:59:59"}
        pcond = ""
        if group_type == "jp":
            pcond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', pp, 'mteam', JP_GROUPS)}"
        elif group_type == "ph":
            pcond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', pp, 'mteam', PH_REPORTING_GROUPS)}"
        pcond += _sid_in_clause(sid_filter, pp, "m.sid", "mscope")
        if shop:
            pcond += " AND m.shop = :mshop"
            pp["mshop"] = shop
        pcond += _op_narrow(pp, merch, pers, "s.Merchandising", "s.person_in_charge", prefix="mop")
        profit_join = " LEFT JOIN amz_shop_list s ON m.sid = s.sid" if has_op else ""
        profit_rows = conn.execute(text(f"""
            SELECT DATE(m.datetime) as date, m.Currency as c, SUM(m.Gross_profit) as p
            FROM margin m{profit_join}
            WHERE m.datetime >= :sd AND m.datetime <= :ed {pcond}
            GROUP BY date, c
        """), pp).mappings().all()

        mp: Dict[str, Dict[str, Any]] = {}
        keys: List[str] = []
        d = calc_start
        while d <= end_date:
            k = _fmt_date(d)
            keys.append(k)
            mp[k] = {"date": k, "sales_volume": 0, "revenue_usd": 0.0, "profit_cny": 0.0}
            d += timedelta(days=1)

        for r in sales_rows:
            k = _fmt_date(r["date"])
            if k in mp:
                mp[k]["sales_volume"] += _to_int(r["sales"])
                dt = r["date"]
                yy = dt.year if hasattr(dt, "year") else int(k[:4])
                mm = dt.month if hasattr(dt, "month") else int(k[5:7])
                mp[k]["revenue_usd"] += _convert_currency(r["revenue"], r["currency"], "USD", rate_map, yy, mm)
        for r in profit_rows:
            k = _fmt_date(r["date"])
            if k in mp:
                dt = r["date"]
                yy = dt.year if hasattr(dt, "year") else int(k[:4])
                mm = dt.month if hasattr(dt, "month") else int(k[5:7])
                mp[k]["profit_cny"] += _convert_currency(r["p"], r["c"], "CNY", rate_map, yy, mm)

        sorted_data = [mp[k] for k in keys]
        start_key = _fmt_date(start_date)
        start_index = next((i for i, x in enumerate(sorted_data) if x["date"] == start_key), -1)
        if start_index < 1:
            start_index = 1
        result = []
        for i in range(start_index, len(sorted_data)):
            curr, prev = sorted_data[i], sorted_data[i - 1]
            result.append({
                **curr,
                "revenue_usd": _round2(curr["revenue_usd"]),
                "profit_cny": _round2(curr["profit_cny"]),
                "volume_growth": _round2((curr["sales_volume"] - prev["sales_volume"]) / prev["sales_volume"] * 100) if prev["sales_volume"] > 0 else 0,
            })
        return result


@router.get("/au-sales-profit-forecast")
@cached_endpoint(ttl=1800)
def au_sales_profit_forecast(
    shop: Optional[str] = None,
    as_of: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Return precomputed AU forecasts; model execution lives in the mwkj2 scheduler."""
    if _marketplace_scope.get() != "AU":
        raise HTTPException(status_code=400, detail="This forecast is only available for marketplace=AU")

    end_date = _yesterday()
    if as_of:
        try:
            requested = datetime.strptime(str(as_of).strip()[:10], "%Y-%m-%d")
            end_date = min(requested, end_date)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="as_of must use YYYY-MM-DD")
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            raise HTTPException(status_code=403, detail="No accessible AU stores")
        params: Dict[str, Any] = {"cutoff": _fmt_date(end_date)}
        where = "scope_type = 'shop' AND snapshot_date <= :cutoff"
        if sid_filter is not None:
            where += f" AND sid IN ({_in_clause(sid_filter, params, 'aufsid')})"
        requested_shop = _norm_filter(shop)
        if requested_shop:
            where += " AND scope_key = :shop"
            params["shop"] = requested_shop
        snapshot_date = conn.execute(text(f"""
            SELECT MAX(snapshot_date) AS snapshot_date
            FROM au_sales_profit_forecast_snapshot
            WHERE {where}
        """), params).scalar()
        if not snapshot_date:
            raise HTTPException(status_code=503, detail="AU forecast snapshot is not ready; wait for the mwkj2 daily job")
        params["snapshot_date"] = snapshot_date
        rows = conn.execute(text(f"""
            SELECT payload_json
            FROM au_sales_profit_forecast_snapshot
            WHERE {where} AND snapshot_date = :snapshot_date
            ORDER BY scope_key
        """), params).mappings().all()
    try:
        payload = aggregate_snapshot_payloads(decode_snapshot_payload(row["payload_json"]) for row in rows)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=503, detail=f"Invalid AU forecast snapshot: {exc}")
    payload["snapshot_date"] = _fmt_date(snapshot_date)
    payload["data_source"] = "mwkj2_precomputed_snapshot"
    return payload







@router.get("/sales-extremes")
@cached_endpoint()
def sales_extremes(
    group_type: Optional[str] = None,
    person: Optional[str] = "all",
    shop: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        empty = {
            "historyRange": {"minDate": "", "maxDate": ""},
            "window7d": {"max": None, "min": None},
            "daily": {"max": None, "min": None},
            "monthly": {"max": None, "min": None},
        }
        if sid_filter == []:
            return empty

        params: Dict[str, Any] = {}
        cond = _scope_and_group(sid_filter, params, group_type)
        if shop:
            cond += " AND sale_all.shop_name = :shop"
            params["shop"] = shop
        rows = conn.execute(text(f"""
            SELECT order_time as d, sale_all.currency as c, SUM(Sales) as s, SUM(Revenue) as r
            FROM sale_all
            WHERE order_time IS NOT NULL {cond}
            GROUP BY order_time, c ORDER BY order_time ASC
        """), params).mappings().all()
        if not rows:
            return empty

        min_d = max_d = None
        for r in rows:
            dv = r["d"]
            ds = dv if isinstance(dv, date) else datetime.strptime(_fmt_date(dv), "%Y-%m-%d").date()
            if min_d is None or ds < min_d:
                min_d = ds
            if max_d is None or ds > max_d:
                max_d = ds
        min_date = _fmt_date(min_d)
        max_date = _fmt_date(max_d)

        rate_map = _fetch_exchange_rates(conn, list(range(min_d.year, max_d.year + 1)))

        def pick_rate_month(y, m, currency):
            if currency == "USD":
                return m
            yr = rate_map.get(y) or {}
            if yr.get(m) and (yr.get(m) or {}).get(currency):
                return m
            avail = sorted(int(n) for n in yr.keys())
            if not avail:
                return m
            chosen = avail[0]
            for am in avail:
                if am <= m:
                    chosen = am
                else:
                    break
            return chosen

        day_map: Dict[str, Dict[str, Any]] = {}
        sales_days = set()
        for r in rows:
            ds = _fmt_date(r["d"])
            sales_days.add(ds)
            if ds not in day_map:
                day_map[ds] = {"date": ds, "sales_volume": 0, "revenue_usd": 0.0}
            day_map[ds]["sales_volume"] += _to_int(r["s"])
            dv = r["d"]
            y = dv.year if hasattr(dv, "year") else int(ds[:4])
            m = dv.month if hasattr(dv, "month") else int(ds[5:7])
            rm = pick_rate_month(y, m, r["c"])
            day_map[ds]["revenue_usd"] += _convert_currency(r["r"], r["c"], "USD", rate_map, y, rm)

        days = []
        d = min_d
        while d <= max_d:
            k = _fmt_date(d)
            days.append(day_map.get(k, {"date": k, "sales_volume": 0, "revenue_usd": 0.0}))
            d += timedelta(days=1)

        day_sales_prefix = [0]
        day_rev_prefix = [0.0]
        for i in range(len(days)):
            day_sales_prefix.append(day_sales_prefix[i] + (days[i]["sales_volume"] or 0))
            day_rev_prefix.append(day_rev_prefix[i] + (days[i]["revenue_usd"] or 0))

        daily_max = daily_min = None
        for it in days:
            if it["date"] not in sales_days:
                continue
            if daily_max is None or it["sales_volume"] > daily_max["sales_volume"]:
                daily_max = it
            if it["sales_volume"] > 0 and (daily_min is None or it["sales_volume"] < daily_min["sales_volume"]):
                daily_min = it

        month_map: Dict[str, Dict[str, Any]] = {}
        for it in days:
            if it["date"] not in sales_days:
                continue
            mk = it["date"][:7]
            if mk not in month_map:
                month_map[mk] = {"month": mk, "sales_volume": 0, "revenue_usd": 0.0}
            month_map[mk]["sales_volume"] += it["sales_volume"] or 0
            month_map[mk]["revenue_usd"] += it["revenue_usd"] or 0
        month_max = month_min = None
        for mm in month_map.values():
            if month_max is None or mm["sales_volume"] > month_max["sales_volume"]:
                month_max = mm
            if mm["sales_volume"] > 0 and (month_min is None or mm["sales_volume"] < month_min["sales_volume"]):
                month_min = mm

        date_to_index = {x["date"]: i for i, x in enumerate(days)}
        win_max = win_min = None
        for end_ds in sales_days:
            end_idx = date_to_index.get(end_ds)
            if end_idx is None:
                continue
            start_idx = end_idx - 6
            if start_idx < 0:
                continue
            sum_sales = day_sales_prefix[end_idx + 1] - day_sales_prefix[start_idx]
            sum_rev = day_rev_prefix[end_idx + 1] - day_rev_prefix[start_idx]
            win = {"startDate": days[start_idx]["date"], "endDate": end_ds, "sales_volume": sum_sales, "revenue_usd": sum_rev}
            if win_max is None or win["sales_volume"] > win_max["sales_volume"]:
                win_max = win
            if win["sales_volume"] > 0 and (win_min is None or win["sales_volume"] < win_min["sales_volume"]):
                win_min = win

        def norm_day(x):
            return {"date": x["date"], "sales_volume": x["sales_volume"], "revenue_usd": _round2(x["revenue_usd"] or 0)} if x else None

        def norm_month(x):
            return {"month": x["month"], "sales_volume": x["sales_volume"], "revenue_usd": _round2(x["revenue_usd"] or 0)} if x else None

        def norm_win(x):
            return {"startDate": x["startDate"], "endDate": x["endDate"], "sales_volume": x["sales_volume"], "revenue_usd": _round2(x["revenue_usd"] or 0)} if x else None

        return {
            "historyRange": {"minDate": min_date, "maxDate": max_date},
            "window7d": {"max": norm_win(win_max), "min": norm_win(win_min)},
            "daily": {"max": norm_day(daily_max), "min": norm_day(daily_min)},
            "monthly": {"max": norm_month(month_max), "min": norm_month(month_min)},
        }








@router.get("/group-sku-anomaly")
@cached_endpoint()
def group_sku_anomaly(
    group_type: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    target_groups = ["演示人员046", "演示人员005", "演示人员015", "演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04"]
    if group_type == "jp":
        target_groups = ["演示人员046", "演示人员005", "演示人员015"]
    elif group_type == "ph":
        target_groups = ["演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04"]

    end1 = _yesterday()
    start1 = end1 - timedelta(days=6)
    end2 = start1 - timedelta(days=1)
    start2 = end2 - timedelta(days=6)
    day_before = end1 - timedelta(days=1)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []
        params: Dict[str, Any] = {
            "c_s": f"{_fmt_date(start1)} 00:00:00", "c_e": f"{_fmt_date(end1)} 23:59:59",
            "p_s": f"{_fmt_date(start2)} 00:00:00", "p_e": f"{_fmt_date(end2)} 23:59:59",
            "w_s": f"{_fmt_date(start2)} 00:00:00", "w_e": f"{_fmt_date(end1)} 23:59:59",
            "y_s": f"{_fmt_date(end1)} 00:00:00", "y_e": f"{_fmt_date(end1)} 23:59:59",
            "d_s": f"{_fmt_date(day_before)} 00:00:00", "d_e": f"{_fmt_date(day_before)} 23:59:59",
        }
        team_in = _in_clause(target_groups, params, "team")
        scope = _sid_in_clause(sid_filter, params, "sa.sid", "scope")
        raw_rows = conn.execute(text(f"""
            SELECT
                s.Marketing_Team AS team, sa.sid AS sid, sa.ASIN AS child_asin,
                COALESCE(NULLIF(li.parent_asin, ''), sa.ASIN) AS parent_asin,
                COALESCE(li.local_name, li.item_name, '未知产品') AS product_name,
                li.small_image_url AS image_url,
                COALESCE(SUM(CASE WHEN sa.order_time >= :c_s AND sa.order_time <= :c_e THEN sa.sales ELSE 0 END), 0) AS current_7d_sales,
                COALESCE(SUM(CASE WHEN sa.order_time >= :p_s AND sa.order_time <= :p_e THEN sa.sales ELSE 0 END), 0) AS prev_7d_sales,
                COALESCE(SUM(CASE WHEN sa.order_time >= :y_s AND sa.order_time <= :y_e THEN sa.sales ELSE 0 END), 0) AS yesterday_sales,
                COALESCE(SUM(CASE WHEN sa.order_time >= :d_s AND sa.order_time <= :d_e THEN sa.sales ELSE 0 END), 0) AS day_before_sales,
                MAX(li.seller_rank) AS seller_rank,
                MAX(COALESCE(NULLIF(li.seller_category, ''), NULLIF(li.seller_category_new, ''))) AS seller_category,
                MAX(li.small_rank) AS small_rank
            FROM sale_all sa
            LEFT JOIN amz_shop_list s ON sa.sid = s.sid
            LEFT JOIN listing li ON sa.sid = li.sid AND sa.ASIN = li.asin
            WHERE {reporting_filter(group_type, f's.Marketing_Team IN ({team_in})', 's.sid')}
              AND sa.order_time >= :w_s AND sa.order_time <= :w_e
              {scope}
            GROUP BY s.Marketing_Team, sa.sid, sa.ASIN
            HAVING (current_7d_sales > 0 OR prev_7d_sales > 0)
        """), params).mappings().all()

        parent_agg: Dict[str, Dict[str, Any]] = {}
        for r in raw_rows:
            key = f"{r['team']}|{r['parent_asin']}"
            curr = _to_int(r["current_7d_sales"])
            prev = _to_int(r["prev_7d_sales"])
            rank_parts = _listing_rank_parts(r["seller_rank"], r["seller_category"], r["small_rank"])
            if key not in parent_agg:
                parent_agg[key] = {
                    "team": r["team"], "parent_asin": r["parent_asin"],
                    "current_7d_sales": 0, "prev_7d_sales": 0,
                    "yesterday_sales": 0, "day_before_sales": 0,
                    "product_name": None, "image_url": None, "children": {},
                    "sellerRank": None, "sellerCategory": "", "smallRank": None, "smallCategory": "",
                }
            p = parent_agg[key]
            p["current_7d_sales"] += curr
            p["prev_7d_sales"] += prev
            p["yesterday_sales"] += _to_int(r["yesterday_sales"])
            p["day_before_sales"] += _to_int(r["day_before_sales"])
            if rank_parts["sellerRank"] is not None and (
                p["sellerRank"] is None or rank_parts["sellerRank"] < p["sellerRank"]
            ):
                p["sellerRank"] = rank_parts["sellerRank"]
                p["sellerCategory"] = rank_parts["sellerCategory"]
            if rank_parts["smallRank"] is not None and (
                p["smallRank"] is None or rank_parts["smallRank"] < p["smallRank"]
            ):
                p["smallRank"] = rank_parts["smallRank"]
                p["smallCategory"] = rank_parts["smallCategory"]
            if not p["product_name"] and r["product_name"]:
                p["product_name"] = r["product_name"]
            if not p["image_url"] and r["image_url"]:
                p["image_url"] = r["image_url"]
            cv = p["children"].get(r["child_asin"], {"currentSales": 0, "prevSales": 0, "productName": None})
            cv["currentSales"] += curr
            cv["prevSales"] += prev
            if not cv["productName"] and r["product_name"]:
                cv["productName"] = r["product_name"]
            p["children"][r["child_asin"]] = cv

        group_data: Dict[str, List[Dict[str, Any]]] = {g: [] for g in target_groups}
        for p in parent_agg.values():
            if p["team"] not in group_data:
                continue
            growth = _round2((p["current_7d_sales"] - p["prev_7d_sales"]) / p["prev_7d_sales"] * 100) if p["prev_7d_sales"] > 0 else 0
            main_asin = ""
            main_curr = main_prev = 0
            main_product_name = ""
            top_total = -1
            for asin, v in p["children"].items():
                t = (v["currentSales"] or 0) + (v["prevSales"] or 0)
                if t > top_total:
                    top_total = t
                    main_asin = asin
                    main_curr = v["currentSales"]
                    main_prev = v["prevSales"]
                    main_product_name = v["productName"] or ""
            main_growth = _round2((main_curr - main_prev) / main_prev * 100) if main_prev > 0 else 0
            yesterday_growth = (
                _round2((p["yesterday_sales"] - p["day_before_sales"]) / p["day_before_sales"] * 100)
                if p["day_before_sales"] > 0 else None
            )
            main_variant = _extract_variant_feature(main_product_name, p["product_name"])
            child_asins = ",".join(sorted(p["children"].keys()))
            group_data[p["team"]].append({
                "sku": p["parent_asin"], "parentAsin": p["parent_asin"],
                "variantCount": len(p["children"]), "childAsins": child_asins,
                "productName": p["product_name"] or "未知产品", "imageUrl": p["image_url"] or "",
                "currentSales": p["current_7d_sales"], "prevSales": p["prev_7d_sales"],
                "yesterdaySales": p["yesterday_sales"], "yesterdayGrowth": yesterday_growth,
                "sellerRank": p["sellerRank"], "sellerCategory": p["sellerCategory"],
                "smallRank": p["smallRank"], "smallCategory": p["smallCategory"],
                "growth": growth, "mainAsin": main_asin, "mainCurrent": main_curr,
                "mainPrev": main_prev, "mainGrowth": main_growth,
                "mainVariant": main_variant, "mainProductName": main_product_name,
            })

        result = []
        for g in target_groups:
            if not group_data[g]:
                continue
            curr_total_all = sum(_to_int(x["currentSales"]) for x in group_data[g])
            prev_total_all = sum(_to_int(x["prevSales"]) for x in group_data[g])
            if prev_total_all <= 0:
                continue
            comparable = [x for x in group_data[g] if _to_int(x["prevSales"]) > 0]
            prev_total = sum(_to_int(x["prevSales"]) for x in comparable)
            by_prev_share = sorted(
                [{**x, "prevShare": (_to_int(x["prevSales"]) / prev_total if prev_total > 0 else 0)} for x in comparable],
                key=lambda x: x["prevShare"], reverse=True,
            )[:10]
            decline_products = sorted([x for x in by_prev_share if x["growth"] < 0], key=lambda x: x["growth"])[:3]
            rise_products = sorted([x for x in by_prev_share if x["growth"] > 0], key=lambda x: x["growth"], reverse=True)[:3]
            group_growth = (curr_total_all - prev_total_all) / prev_total_all * 100
            result.append({
                "group": g, "groupGrowth": _round2(group_growth),
                "declineProducts": decline_products, "riseProducts": rise_products,
            })
        return result








def _rankings_core(conn, sid_filter, group_type, dimension, shop, start_str, end_str,
                   year, month, is_window_avg, merchandising=None, person=None,
                   include_static_metrics=True, rate_map=None):
    
    if rate_map is None:
        rate_map = {}
    merch = _norm_filter(merchandising)
    pers = _norm_filter(person)
    has_op_filter = bool(merch) or bool(pers)
    is_shop = (dimension == "shop") or bool(shop)
    is_merch_dim = (dimension == "merchandising")
    is_person_filtered = False  
    shop_level_view = is_shop or is_person_filtered
    
    
    is_detailed = shop_level_view or group_type == "ph" or is_merch_dim or has_op_filter
    show_density = (group_type == "ph")
    person_is_jp = False

    def op_cond(params, merch_col="s.Merchandising", person_col="s.person_in_charge",
                merch_key="merch", person_key="person"):
        """store-scope 之上叠加的运营/负责人收窄(AND),'all'/空时不收窄。"""
        sql = ""
        if merch:
            sql += f" AND {merch_col} = :{merch_key}"
            params[merch_key] = merch
        if pers:
            sql += f" AND {person_col} = :{person_key}"
            params[person_key] = pers
        return sql

    
    join_amz = "LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid"
    current_team_scope = group_type in ("jp", "ph")
    need_join = is_merch_dim or is_detailed or has_op_filter or current_team_scope
    join_sql = join_amz if need_join else ""

    sales_group = "s.Marketing_Team" if current_team_scope else "`group`"
    list_group = "s.Marketing_Team"
    if shop_level_view:
        sales_group = "sale_all.shop_name"
        list_group = "s.Shop_Name"
    elif is_merch_dim:
        sales_group = "s.Merchandising"
        list_group = "s.Merchandising"
    elif is_detailed:
        if group_type == "ph":
            sales_group = "CASE WHEN s.Shop_Name = 'DEMO-8CA8-DE' THEN '数字化' ELSE s.Merchandising END"
            list_group = "CASE WHEN s.Shop_Name = 'DEMO-8CA8-DE' THEN '数字化' ELSE s.Merchandising END"
        else:
            sales_group = "s.person_in_charge" if join_sql else "Person_in_charge"
            list_group = "s.person_in_charge"

    def group_cond(params, sale_col="sale_all.sid", op_prefix="op"):
        
        sql = ""
        if group_type == "jp":
            sql += f" AND {reporting_team_condition('jp', 's.Marketing_Team', 's.sid', params, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            sql += f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', params, 'team', PH_REPORTING_GROUPS)}"
            if not shop_level_view:
                sql += _ph_manager_exclusion_sql(params, "s.Merchandising", f"{op_prefix}manager")
        sql += _sid_in_clause(sid_filter, params, sale_col, "scope")
        
        sql += op_cond(params, merch_key=f"{op_prefix}merch", person_key=f"{op_prefix}person")
        return sql

    
    sp: Dict[str, Any] = {"sd": f"{start_str} 00:00:00", "ed": f"{end_str} 23:59:59"}
    cond = group_cond(sp)
    if shop:
        cond += " AND sale_all.shop_name = :shop"
        sp["shop"] = shop
    sales_rows = conn.execute(text(f"""
        SELECT {sales_group} as group_name, sale_all.currency, SUM(Sales) as sales, SUM(Revenue) as revenue
        FROM sale_all {join_sql}
        WHERE order_time >= :sd AND order_time <= :ed {cond}
        GROUP BY group_name, sale_all.currency
    """), sp).mappings().all()

    sales_map: Dict[str, float] = {}
    revenue_map: Dict[str, float] = {}
    first_sale_date_map: Dict[str, str] = {}
    total_sales = 0
    total_revenue = 0.0
    for r in sales_rows:
        name = r["group_name"] or "未分配"
        s = _to_int(r["sales"])
        usd = _convert_currency(r["revenue"], r["currency"], "USD", rate_map, year, month)
        sales_map[name] = sales_map.get(name, 0) + s
        revenue_map[name] = revenue_map.get(name, 0) + usd
        total_sales += s
        total_revenue += usd

    if show_density and shop_level_view and include_static_metrics:
        first_params: Dict[str, Any] = {}
        first_cond = group_cond(first_params, op_prefix="first")
        first_cond += " AND COALESCE(TRIM(sale_all.shop_name), '') NOT LIKE 'BT%'"
        if shop:
            first_cond += " AND sale_all.shop_name = :first_shop"
            first_params["first_shop"] = shop
        first_rows = conn.execute(text(f"""
            SELECT sale_all.shop_name AS g,
                   MIN(DATE(sale_all.order_time)) AS first_sale_date
            FROM sale_all {join_sql}
            WHERE sale_all.order_time IS NOT NULL
              {first_cond}
            GROUP BY sale_all.shop_name
        """), first_params).mappings().all()
        for row in first_rows:
            name = _aggregate_shop_name(row["g"])
            value = _fmt_date(row["first_sale_date"])
            if value and (name not in first_sale_date_map or value < first_sale_date_map[name]):
                first_sale_date_map[name] = value
        if any(_aggregate_shop_name(name) == "DEMO-8CA8-DE" for name in sales_map):
            first_sale_date_map["DEMO-8CA8-DE"] = OPERATOR_FIRST_SALE_OVERRIDES["数字化"]

    
    need_full_shop = (is_shop) and not person_is_jp and not shop
    if need_full_shop:
        fp: Dict[str, Any] = {}
        scope2 = _sid_in_clause(sid_filter, fp, "sid", "fscope")
        full_shop_group_cond = ""
        if group_type == "jp":
            full_shop_group_cond = f" AND {reporting_team_condition('jp', 'Marketing_Team', 'sid', fp, 'fteam', JP_GROUPS)}"
        elif group_type == "ph":
            full_shop_group_cond = f" AND {reporting_team_condition('ph', 'Marketing_Team', 'sid', fp, 'fteam', PH_REPORTING_GROUPS)}"
        
        
        op2 = op_cond(fp, merch_col="Merchandising", person_col="person_in_charge",
                      merch_key="fmerch", person_key="fperson")
        all_shops = conn.execute(text(f"""
            SELECT Shop_Name FROM amz_shop_list
            WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
              AND (Store_status IS NULL OR Store_status != '授权异常')
              {scope2}{full_shop_group_cond}{op2}
        """), fp).mappings().all()
        for r in all_shops:
            nm = r["Shop_Name"]
            if nm not in sales_map:
                sales_map[nm] = 0
            if nm not in revenue_map:
                revenue_map[nm] = 0

    
    profit_group = "s.Marketing_Team" if current_team_scope else "`group`"
    if shop_level_view:
        profit_group = "s.Shop_Name"
    elif is_merch_dim:
        profit_group = "s.Merchandising"
    elif is_detailed:
        profit_group = ("CASE WHEN s.Shop_Name = 'DEMO-8CA8-DE' THEN '数字化' ELSE s.Merchandising END"
                        if group_type == "ph" else "s.person_in_charge")

    pp: Dict[str, Any] = {"sd": f"{start_str} 00:00:00", "ed": f"{end_str} 23:59:59"}
    if is_detailed or shop or current_team_scope:
        pcond = ""
        if group_type == "jp":
            pcond += f" AND {reporting_team_condition('jp', 's.Marketing_Team', 's.sid', pp, 'mteam', JP_GROUPS)}"
        elif group_type == "ph":
            pcond += f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', pp, 'mteam', PH_REPORTING_GROUPS)}"
            if not shop_level_view:
                pcond += _ph_manager_exclusion_sql(pp, "s.Merchandising", "pmanager")
        pcond += _sid_in_clause(sid_filter, pp, "m.sid", "mscope")
        if shop:
            pcond += " AND s.Shop_Name = :pshop"
            pp["pshop"] = shop
        
        pcond += op_cond(pp, merch_key="pmerch", person_key="pperson")
        profit_rows = conn.execute(text(f"""
            SELECT {profit_group} as group_name, m.Currency as c, SUM(m.Gross_profit) as p
            FROM margin m LEFT JOIN amz_shop_list s ON m.sid = s.sid
            WHERE m.datetime >= :sd AND m.datetime <= :ed {pcond}
            GROUP BY group_name, c
        """), pp).mappings().all()
    else:
        pcond = ""
        if group_type == "jp":
            pcond += f" AND {reporting_team_condition('jp', '`group`', 'sid', pp, 'mteam', JP_GROUPS)}"
        elif group_type == "ph":
            pcond += f" AND {reporting_team_condition('ph', '`group`', 'sid', pp, 'mteam', PH_REPORTING_GROUPS)}"
        pcond += _sid_in_clause(sid_filter, pp, "sid", "mscope")
        profit_rows = conn.execute(text(f"""
            SELECT `group` as group_name, Currency as c, SUM(Gross_profit) as p
            FROM margin WHERE datetime >= :sd AND datetime <= :ed {pcond}
            GROUP BY group_name, c
        """), pp).mappings().all()

    profit_map: Dict[str, float] = {}
    total_profit = 0.0
    for r in profit_rows:
        cny = _convert_currency(r["p"], r["c"], "CNY", rate_map, year, month)
        nm = r["group_name"] or "未分配"
        profit_map[nm] = profit_map.get(nm, 0) + cny
        total_profit += cny

    
    density_map: Dict[str, float] = {}
    listing_count_map: Dict[str, int] = {}
    mature_listing_count_map: Dict[str, int] = {}
    opening_90_map: Dict[str, Dict[str, int]] = {}
    shop_opening_90_map: Dict[str, Dict[str, int]] = {}
    total_density = 0.0
    total_s7 = 0.0
    total_listing_count = 0
    total_mature_listing_count = 0
    total_opening_90_count = 0
    total_opening_90_listed = 0
    total_opening_90_sale_listed = 0
    opening_90_abandoned_label_sku_count = 0
    opening_90_abandoned_label_meta: Dict[str, Any] = {}
    if show_density:
        lp: Dict[str, Any] = {"mature_end": end_str, "normal_store_status": "正常"}
        lcond = ""
        if group_type == "jp":
            lcond += f" AND {reporting_team_condition('jp', 's.Marketing_Team', 's.sid', lp, 'lteam', JP_GROUPS)}"
        elif group_type == "ph":
            lcond += f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', lp, 'lteam', PH_REPORTING_GROUPS)}"
            if not shop_level_view:
                lcond += _ph_manager_exclusion_sql(lp, "s.Merchandising", "lmanager")
        lcond += _sid_in_clause(sid_filter, lp, "li.sid", "lscope")
        lcond += " AND COALESCE(TRIM(s.Shop_Name), '') NOT LIKE 'BT%'"
        lcond += " AND TRIM(COALESCE(s.Store_status, '')) = :normal_store_status"
        if shop:
            lcond += " AND s.Shop_Name = :lshop"
            lp["lshop"] = shop
        
        lcond += op_cond(lp, merch_key="lmerch", person_key="lperson")
        list_rows = []
        if include_static_metrics:
            list_rows = conn.execute(text(f"""
                SELECT {list_group} as g, COUNT(*) as c
                FROM (
                    SELECT sid, ASIN, MIN(DATE(listing_date)) AS listing_date
                    FROM listing
                    WHERE status = '1' AND is_delete = '0'
                      AND CAST(COALESCE(NULLIF(afn_fulfillable_quantity,''),'0') AS UNSIGNED) > 0
                    GROUP BY sid, ASIN
                ) li
                LEFT JOIN amz_shop_list s ON li.sid = s.sid
                LEFT JOIN (
                    SELECT asin, MIN(DATE(shelf_time)) AS shelf_date
                    FROM new_arrival_monitoring_history
                    WHERE shelf_time IS NOT NULL AND asin IS NOT NULL AND asin <> ''
                    GROUP BY asin
                ) na ON li.ASIN = na.asin COLLATE utf8mb4_0900_ai_ci
                LEFT JOIN (
                    SELECT asin, MIN(DATE(shelf_date)) AS shelf_date
                    FROM puhuo_listing_grade_snapshot
                    WHERE shelf_date IS NOT NULL AND asin IS NOT NULL AND asin <> ''
                    GROUP BY asin
                ) pg ON li.ASIN = pg.asin COLLATE utf8mb4_0900_ai_ci
                WHERE COALESCE(DATE(na.shelf_date), DATE(pg.shelf_date), DATE(li.listing_date)) IS NOT NULL
                  AND DATEDIFF(:mature_end, COALESCE(DATE(na.shelf_date), DATE(pg.shelf_date), DATE(li.listing_date))) >= 14
                  {lcond}
                GROUP BY g
            """), lp).mappings().all()
        active_list_rows = conn.execute(text(f"""
            SELECT {list_group} as g, COUNT(*) as c
            FROM (
                SELECT sid, ASIN
                FROM listing
                WHERE status = '1' AND is_delete = '0'
                  AND CAST(COALESCE(NULLIF(afn_fulfillable_quantity,''),'0') AS UNSIGNED) > 0
                GROUP BY sid, ASIN
            ) li
            LEFT JOIN amz_shop_list s ON li.sid = s.sid
            WHERE 1=1 {lcond}
            GROUP BY g
        """), lp).mappings().all()

        
        e7 = datetime.strptime(end_str, "%Y-%m-%d")
        s7 = e7 - timedelta(days=6)
        s7p: Dict[str, Any] = {
            "sd": f"{_fmt_date(s7)} 00:00:00",
            "ed": f"{_fmt_date(e7)} 23:59:59",
        }
        s7cond = group_cond(s7p)
        s7cond += " AND COALESCE(TRIM(sale_all.shop_name), '') NOT LIKE 'BT%'"
        if shop:
            s7cond += " AND sale_all.shop_name = :shop"
            s7p["shop"] = shop
        s7_rows = conn.execute(text(f"""
            SELECT {sales_group} as g, SUM(Sales) as s
            FROM sale_all {join_sql}
            WHERE order_time >= :sd AND order_time <= :ed
              {s7cond}
            GROUP BY g
        """), s7p).mappings().all()
        s7_map = {r["g"]: _to_float(r["s"]) for r in s7_rows}
        total_s7 = sum(_to_float(r["s"]) for r in s7_rows)

        t_list = 0
        for r in list_rows:
            c = _to_int(r["c"])
            t_list += c
            mature_listing_count_map[r["g"]] = c
        if t_list > 0:
            total_mature_listing_count = t_list

        for r in active_list_rows:
            c = _to_int(r["c"])
            listing_count_map[r["g"]] = c
            total_listing_count += c
        for name, c in listing_count_map.items():
            density_map[name] = (s7_map.get(name, 0) / 7 / c) if c > 0 else 0
        if total_listing_count > 0:
            total_density = (total_s7 / 7) / total_listing_count

        
        
        
        
        
        if include_static_metrics:
            op90: Dict[str, Any] = {
                "open_days": PH_OPENING_WINDOW_DAYS,
                "exclude_recent_days": PH_OPENING_EXCLUDE_RECENT_DAYS,
                "normal_store_status": "正常",
                "unassigned_shop": "未分配店铺",
            }
            active_cond = f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', op90, 'openphteam', PH_GROUPS)}"
            active_cond += f" AND TRIM(s.Merchandising) NOT IN ({_in_clause(PH_DEPARTED_DEVELOPERS, op90, 'opendeparted')})"
            missing_erp_sku_in = _in_clause(PH_MISSING_ERP_PRODUCT_SKUS, op90, "openerpmissing")
            abandoned_match_sql, _abandoned_label_sku_count, _abandoned_label_meta = _ph_abandoned_product_match_sql(
                "p",
                op90,
                "openabandoned",
                include_api_skus=False,
            )
            opening_90_abandoned_label_sku_count = _abandoned_label_sku_count
            opening_90_abandoned_label_meta = _abandoned_label_meta
            active_cond += _sid_in_clause(sid_filter, op90, "s.sid", "openscope")
            active_cond += " AND COALESCE(TRIM(s.Shop_Name), '') NOT LIKE 'BT%'"
            active_cond += " AND TRIM(COALESCE(s.Store_status, '')) = :normal_store_status"
            active_cond += op_cond(op90, merch_key="openmerch", person_key="openperson")
            if shop:
                active_cond += " AND s.Shop_Name = :open_shop"
                op90["open_shop"] = shop
            if shop_level_view:
                open_rows = conn.execute(text(f"""
                    WITH ship_plan_store AS (
                        SELECT DISTINCT TRIM(SUBSTRING_INDEX(SUBSTRING_INDEX(sd.delivery_store, '(', 1), '（', 1)) AS shop_name
                        FROM sku_details sd
                        WHERE sd.delivery_store IS NOT NULL
                          AND sd.delivery_store <> ''
                          AND sd.sku_code IS NOT NULL
                          AND sd.sku_code <> ''
                    ),
                    active_ph_shop AS (
                        SELECT DISTINCT TRIM(s.Merchandising) AS name,
                                        TRIM(s.Shop_Name) AS shop_name
                        FROM amz_shop_list s
                        JOIN ship_plan_store plan_store ON plan_store.shop_name = s.Shop_Name
                        WHERE s.Merchandising IS NOT NULL
                          AND TRIM(s.Merchandising) <> ''
                          {active_cond}
                    ),
                    active_ph AS (
                        SELECT DISTINCT name FROM active_ph_shop
                    ),
                    operator_preferred_store AS (
                        SELECT name,
                               SUBSTRING_INDEX(GROUP_CONCAT(
                                   shop_name
                                   ORDER BY CASE UPPER(SUBSTRING_INDEX(shop_name, '-', -1))
                                       WHEN 'UK' THEN 1
                                       WHEN 'AU' THEN 2
                                       ELSE 3
                                   END, shop_name
                               ), ',', 1) AS shop_name
                        FROM active_ph_shop
                        GROUP BY name
                    ),
                    latest_product AS (
                        SELECT p.sku,
                               p.product_developer,
                               p.create_time,
                               CASE
                                   WHEN LOWER(CONCAT_WS(' ', f.amazon_ref1, f.amazon_ref2, f.amazon_ref3)) LIKE '%amazon.co.uk%' THEN 'UK'
                                   WHEN LOWER(CONCAT_WS(' ', f.amazon_ref1, f.amazon_ref2, f.amazon_ref3)) LIKE '%amazon.com.au%' THEN 'AU'
                                   WHEN LOWER(CONCAT_WS(' ', f.amazon_ref1, f.amazon_ref2, f.amazon_ref3)) LIKE '%amazon.de%' THEN 'DE'
                                   WHEN LOWER(CONCAT_WS(' ', f.amazon_ref1, f.amazon_ref2, f.amazon_ref3)) LIKE '%amazon.fr%' THEN 'FR'
                                   WHEN LOWER(CONCAT_WS(' ', f.amazon_ref1, f.amazon_ref2, f.amazon_ref3)) LIKE '%amazon.it%' THEN 'IT'
                                   WHEN LOWER(CONCAT_WS(' ', f.amazon_ref1, f.amazon_ref2, f.amazon_ref3)) LIKE '%amazon.es%' THEN 'ES'
                                   WHEN LOWER(CONCAT_WS(' ', f.amazon_ref1, f.amazon_ref2, f.amazon_ref3)) LIKE '%amazon.ca%' THEN 'CA'
                                   WHEN LOWER(CONCAT_WS(' ', f.amazon_ref1, f.amazon_ref2, f.amazon_ref3)) LIKE '%amazon.com%' THEN 'US'
                                   ELSE NULL
                               END AS inferred_site
                        FROM productList p
                        JOIN (
                            SELECT sku, MAX(id) AS max_id
                            FROM productList
                            WHERE sku NOT LIKE '%-%'
                              AND sku LIKE '%PH%'
                              AND create_time >= UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :open_days DAY))
                              AND create_time < UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :exclude_recent_days DAY))
                            GROUP BY sku
                        ) pick ON pick.max_id = p.id
                        JOIN active_ph a ON a.name COLLATE utf8mb4_general_ci = TRIM(p.product_developer)
                        LEFT JOIN fs_data f ON f.id = (
                            SELECT MAX(f_pick.id) FROM fs_data f_pick
                            WHERE f_pick.sku = p.sku COLLATE utf8mb4_general_ci
                        )
                        WHERE p.sku NOT IN ({missing_erp_sku_in})
                          AND NOT {abandoned_match_sql}
                    ),
                    eligible_product AS (
                        -- DISTINCT keeps this one-row-per-SKU candidate set materialized.
                        -- Normalize the existing comparison collation before deriving indexes.
                        SELECT DISTINCT p.sku COLLATE utf8mb4_general_ci AS sku,
                               p.product_developer,
                               p.create_time,
                               p.inferred_site
                        FROM latest_product p
                        WHERE p.create_time >= UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :open_days DAY))
                          AND p.create_time < UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :exclude_recent_days DAY))
                    ),
                    planned_product_store AS (
                        SELECT DISTINCT
                               p.sku,
                               p.create_time,
                               TRIM(SUBSTRING_INDEX(SUBSTRING_INDEX(sd.delivery_store, '(', 1), '（', 1)) AS shop_name
                        FROM eligible_product p
                        JOIN sku_details sd ON sd.sku_code COLLATE utf8mb4_general_ci = p.sku
                        JOIN amz_shop_list s
                          ON s.Shop_Name = TRIM(SUBSTRING_INDEX(SUBSTRING_INDEX(sd.delivery_store, '(', 1), '（', 1))
                        WHERE sd.delivery_store IS NOT NULL
                          AND sd.delivery_store <> ''
                          AND TRIM(s.Merchandising) COLLATE utf8mb4_general_ci = TRIM(p.product_developer)
                          {active_cond}
                    ),
                    operator_site_store AS (
                        SELECT p.sku, MIN(active_shop.shop_name) AS shop_name
                        FROM eligible_product p
                        JOIN active_ph_shop active_shop
                          ON active_shop.name COLLATE utf8mb4_general_ci = TRIM(p.product_developer)
                         AND UPPER(SUBSTRING_INDEX(active_shop.shop_name, '-', -1)) COLLATE utf8mb4_general_ci = p.inferred_site
                        WHERE p.inferred_site IS NOT NULL
                        GROUP BY p.sku
                        HAVING COUNT(DISTINCT active_shop.shop_name) = 1
                    ),
                    product_store AS (
                        -- Preserve one row per SKU/store and prevent derived-table merging.
                        SELECT DISTINCT p.sku,
                               p.create_time,
                               COALESCE(ps.shop_name, site_shop.shop_name, preferred_shop.shop_name) AS shop_name
                        FROM eligible_product p
                        LEFT JOIN planned_product_store ps ON ps.sku = p.sku
                        LEFT JOIN operator_site_store site_shop ON site_shop.sku = p.sku
                        LEFT JOIN operator_preferred_store preferred_shop
                          ON preferred_shop.name COLLATE utf8mb4_general_ci = TRIM(p.product_developer)
                    ),
                    ship AS (
                        SELECT sd.sku_code COLLATE utf8mb4_general_ci AS sku,
                               TRIM(SUBSTRING_INDEX(SUBSTRING_INDEX(sd.delivery_store, '(', 1), '（', 1)) AS shop_name,
                               MIN(DATE(sp.start_time)) AS listing_ship_date
                        FROM eligible_product p
                        JOIN sku_details sd ON sd.sku_code COLLATE utf8mb4_general_ci = p.sku
                        JOIN shipping_process sp ON sp.serial_number = sd.serial_number
                        WHERE sd.sku_code IS NOT NULL
                          AND sd.sku_code <> ''
                          AND sd.delivery_store IS NOT NULL
                          AND sd.delivery_store <> ''
                          AND sp.start_time IS NOT NULL
                          AND COALESCE(sp.status, '') <> 'CANCELED'
                        GROUP BY sku, shop_name
                    ),
                    sale_shelf AS (
                        SELECT n.sku COLLATE utf8mb4_general_ci AS sku,
                               n.shop_name,
                               MIN(n.shelf_time) AS sale_shelf_time
                        FROM eligible_product p
                        JOIN new_arrival_monitoring_history n
                          ON n.sku COLLATE utf8mb4_general_ci = p.sku
                        WHERE n.shelf_time IS NOT NULL
                          AND n.sku IS NOT NULL
                          AND n.sku <> ''
                          AND {reporting_team_condition('ph', 'n.group_name', 'n.sid', op90, 'openshelfteam', PH_GROUPS)}
                          AND (n.shop_name IS NULL OR n.shop_name NOT LIKE 'BT%')
                        GROUP BY n.sku, n.shop_name
                    )
                    SELECT COALESCE(ps.shop_name, :unassigned_shop) AS g,
                           COUNT(*) AS opening_count,
                           SUM(CASE WHEN sh.listing_ship_date IS NOT NULL THEN 1 ELSE 0 END) AS listed_count,
                           SUM(CASE WHEN ss.sale_shelf_time IS NOT NULL THEN 1 ELSE 0 END) AS sale_listed_count
                    FROM product_store ps
                    LEFT JOIN ship sh
                      ON sh.sku COLLATE utf8mb4_general_ci = ps.sku
                     AND sh.shop_name = ps.shop_name
                     AND sh.listing_ship_date >= DATE(FROM_UNIXTIME(ps.create_time))
                    LEFT JOIN sale_shelf ss
                      ON ss.sku COLLATE utf8mb4_general_ci = ps.sku
                     AND ss.shop_name = ps.shop_name
                     AND ss.sale_shelf_time >= FROM_UNIXTIME(ps.create_time)
                    GROUP BY COALESCE(ps.shop_name, :unassigned_shop)
                """), op90).mappings().all()
            else:
                active_rows = conn.execute(text(f"""
                    WITH ship_plan_store AS (
                        SELECT DISTINCT TRIM(SUBSTRING_INDEX(SUBSTRING_INDEX(sd.delivery_store, '(', 1), '（', 1)) AS shop_name
                        FROM sku_details sd
                        WHERE sd.delivery_store IS NOT NULL
                          AND sd.delivery_store <> ''
                          AND sd.sku_code IS NOT NULL
                          AND sd.sku_code <> ''
                    )
                    SELECT DISTINCT TRIM(s.Merchandising) AS name
                    FROM amz_shop_list s
                    JOIN ship_plan_store plan_store ON plan_store.shop_name = s.Shop_Name
                    WHERE s.Merchandising IS NOT NULL
                      AND TRIM(s.Merchandising) <> ''
                      {active_cond}
                """), op90).mappings().all()
                active_names = {str(r["name"] or "").strip() for r in active_rows}

                product_rows = conn.execute(text(f"""
                    SELECT p.sku, TRIM(p.product_developer) AS g, p.create_time
                    FROM productList p
                    JOIN (
                        SELECT sku, MAX(id) AS max_id
                        FROM productList
                        WHERE sku NOT LIKE '%-%'
                          AND sku LIKE '%PH%'
                          AND create_time >= UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :open_days DAY))
                          AND create_time < UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :exclude_recent_days DAY))
                        GROUP BY sku
                    ) pick ON pick.max_id = p.id
                    WHERE p.sku NOT IN ({missing_erp_sku_in})
                      AND NOT {abandoned_match_sql}
                """), op90).mappings().all()

                ship_rows = conn.execute(text("""
                    SELECT sd.sku_code AS sku, MIN(DATE(sp.start_time)) AS listing_ship_date
                    FROM sku_details sd
                    JOIN shipping_process sp ON sp.serial_number = sd.serial_number
                    WHERE sd.sku_code IS NOT NULL
                      AND sd.sku_code <> ''
                      AND sp.start_time IS NOT NULL
                      AND COALESCE(sp.status, '') <> 'CANCELED'
                    GROUP BY sd.sku_code
                """)).mappings().all()
                ship_by_sku = {str(r["sku"]): r["listing_ship_date"] for r in ship_rows}

                shelf_team_in = _in_clause(PH_GROUPS, op90, "openshelfteam")
                shelf_rows = conn.execute(text(f"""
                    SELECT n.sku, MIN(n.shelf_time) AS sale_shelf_time
                    FROM new_arrival_monitoring_history n
                    WHERE n.shelf_time IS NOT NULL
                      AND n.sku IS NOT NULL
                      AND n.sku <> ''
                      AND {reporting_filter('ph', f'n.group_name IN ({shelf_team_in})', 'n.sid')}
                      AND (n.shop_name IS NULL OR n.shop_name NOT LIKE 'BT%')
                    GROUP BY n.sku
                """), op90).mappings().all()
                shelf_by_sku = {str(r["sku"]): r["sale_shelf_time"] for r in shelf_rows}

                opening_by_operator: Dict[str, Dict[str, int]] = {}
                for product_row in product_rows:
                    name = str(product_row["g"] or "").strip()
                    if name not in active_names:
                        continue
                    sku = str(product_row["sku"] or "")
                    created_at = datetime.fromtimestamp(_to_int(product_row["create_time"]))
                    listing_ship_date = ship_by_sku.get(sku)
                    sale_shelf_time = shelf_by_sku.get(sku)
                    item = opening_by_operator.setdefault(name, {
                        "opening_count": 0,
                        "listed_count": 0,
                        "sale_listed_count": 0,
                    })
                    item["opening_count"] += 1
                    if listing_ship_date and listing_ship_date >= created_at.date():
                        item["listed_count"] += 1
                    if sale_shelf_time and sale_shelf_time >= created_at:
                        item["sale_listed_count"] += 1
                open_rows = [{"g": name, **counts} for name, counts in opening_by_operator.items()]
            for r in open_rows:
                name = _aggregate_shop_name(r["g"]) if shop_level_view else (r["g"] or "未分配")
                opening_count = _to_int(r["opening_count"])
                listed_count = _to_int(r["listed_count"])
                sale_listed_count = _to_int(r["sale_listed_count"])
                target_map = shop_opening_90_map if shop_level_view else opening_90_map
                item = target_map.setdefault(name, {
                    "opening_count": 0,
                    "listed_count": 0,
                    "sale_listed_count": 0,
                })
                item["opening_count"] += opening_count
                item["listed_count"] += listed_count
                item["sale_listed_count"] += sale_listed_count
                total_opening_90_count += opening_count
                total_opening_90_listed += listed_count
                total_opening_90_sale_listed += sale_listed_count
            if shop_level_view:
                opening_90_map = shop_opening_90_map

    
    def aggregate_map(mp):
        if not shop_level_view:
            return mp
        agg: Dict[str, float] = {}
        for k, v in mp.items():
            nk = _aggregate_shop_name(k)
            agg[nk] = agg.get(nk, 0) + v
        return agg

    def aggregate_density(sales_mp, count_mp):
        if not shop_level_view:
            return density_map
        agg_sales: Dict[str, float] = {}
        agg_counts: Dict[str, int] = {}
        for k, v in sales_mp.items():
            nk = _aggregate_shop_name(k)
            agg_sales[nk] = agg_sales.get(nk, 0) + (v or 0)
        for k, v in count_mp.items():
            nk = _aggregate_shop_name(k)
            agg_counts[nk] = agg_counts.get(nk, 0) + _to_int(v)
        return {
            k: ((agg_sales.get(k, 0) / 7) / c if c > 0 else 0)
            for k, c in agg_counts.items()
        }

    agg_sales = aggregate_map(sales_map)
    agg_revenue = aggregate_map(revenue_map)
    agg_profit = aggregate_map(profit_map)
    agg_density = aggregate_density(s7_map, listing_count_map) if (shop_level_view and show_density) else density_map
    agg_listing_count = aggregate_map(listing_count_map) if (shop_level_view and show_density) else listing_count_map
    agg_mature_listing_count = (aggregate_map(mature_listing_count_map)
                                if (shop_level_view and show_density) else mature_listing_count_map)
    operator_map: Dict[str, str] = {}
    if shop_level_view:
        op_map_params: Dict[str, Any] = {}
        op_map_scope = _sid_in_clause(sid_filter, op_map_params, "sid", "opmapscope")
        op_map_cond = op_cond(
            op_map_params,
            merch_col="Merchandising",
            person_col="person_in_charge",
            merch_key="opmapmerch",
            person_key="opmapperson",
        )
        if shop:
            op_map_cond += " AND Shop_Name = :opmapshop"
            op_map_params["opmapshop"] = shop
        op_rows = conn.execute(text(f"""
            SELECT Shop_Name, Merchandising
            FROM amz_shop_list
            WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
              AND (Store_status IS NULL OR Store_status != '鎺堟潈寮傚父')
              {op_map_scope}{op_map_cond}
        """), op_map_params).mappings().all()
        op_values: Dict[str, List[str]] = {}
        for row in op_rows:
            name = _aggregate_shop_name(row["Shop_Name"])
            operator = str(row["Merchandising"] or "").strip()
            if operator and operator not in op_values.setdefault(name, []):
                op_values[name].append(operator)
        operator_map = {name: "、".join(values) for name, values in op_values.items()}

    prefix_priority: Dict[str, int] = {}
    if shop_level_view:
        prefix_totals: Dict[str, float] = {}
        for name, val in agg_sales.items():
            parts = str(name).split("-")
            prefix = "-".join(parts[:-1]) if len(parts) > 1 else name
            prefix_totals[prefix] = prefix_totals.get(prefix, 0) + (_to_float(val))
        for i, (p, _v) in enumerate(sorted(prefix_totals.items(), key=lambda x: x[1], reverse=True)):
            prefix_priority[p] = i

    def get_prefix(name):
        parts = str(name or "").split("-")
        return "-".join(parts[:-1]) if len(parts) > 1 else str(name or "")

    def get_top(mp, limit, as_float=True):
        entries = [{"name": n, "value": (_round2(v) if as_float else int(round(v)))} for n, v in mp.items()]
        if shop_level_view:
            entries.sort(key=functools.cmp_to_key(lambda a, b: (
                (prefix_priority.get(get_prefix(a["name"]), 999) - prefix_priority.get(get_prefix(b["name"]), 999))
                or _compare_shop_names(a["name"], b["name"])
            )))
            return entries[:limit]
        entries.sort(key=lambda x: x["value"], reverse=True)
        return entries[:limit]

    limit = max(len(agg_sales), 10)
    full_profit = [{"name": n, "value": _round2(v)} for n, v in agg_profit.items()]
    full_density = ([{"name": n, "value": float(f"{v:.4f}")} for n, v in agg_density.items() if v > 0]
                    if show_density else [])
    full_listing_count = ([{"name": n, "value": int(v)} for n, v in agg_listing_count.items()]
                          if show_density else [])
    full_mature_listing_count = ([{"name": n, "value": int(v)} for n, v in agg_mature_listing_count.items()]
                                 if show_density else [])
    full_first_sale_date = ([{"name": n, "value": v} for n, v in first_sale_date_map.items()]
                            if show_density else [])
    full_opening_90 = ([
        {
            "name": n,
            "value": int(v["opening_count"]),
            "listed": int(v["listed_count"]),
            "sale_listed": int(v.get("sale_listed_count", 0)),
            "rate": (
                round(v["listed_count"] / v["opening_count"], 4)
                if v["opening_count"] > 0 else 0
            ),
            "sale_rate": (
                round(v.get("sale_listed_count", 0) / v["opening_count"], 4)
                if v["opening_count"] > 0 else 0
            ),
        }
        for n, v in opening_90_map.items()
    ] if show_density else [])

    def rm_maiwei(arr):
        return [i for i in arr if i["name"] != "迈为"] if isinstance(arr, list) else arr

    return {
        "isPh": show_density,
        "totals": {
            "sales_volume": total_sales,
            "sales_amount": _round2(total_revenue),
            "profit": _round2(total_profit),
            "density": float(f"{total_density:.4f}"),
            "density_sales7d": total_s7 if show_density else None,
            "listing_count": total_listing_count,
            "mature_listing_count": total_mature_listing_count,
            "opening_90_count": total_opening_90_count,
            "opening_90_listed": total_opening_90_listed,
            "opening_90_sale_listed": total_opening_90_sale_listed,
            "opening_90_window_days": PH_OPENING_WINDOW_DAYS,
            "opening_90_excluded_recent_days": PH_OPENING_EXCLUDE_RECENT_DAYS,
            "opening_90_abandoned_label_sku_count": opening_90_abandoned_label_sku_count,
            "opening_90_abandoned_label_meta": opening_90_abandoned_label_meta,
            "opening_90_rate": (
                round(total_opening_90_listed / total_opening_90_count, 4)
                if total_opening_90_count > 0 else 0
            ),
            "opening_90_sale_rate": (
                round(total_opening_90_sale_listed / total_opening_90_count, 4)
                if total_opening_90_count > 0 else 0
            ),
        },
        "rankings": {
            "sales_volume": rm_maiwei(get_top(agg_sales, limit, as_float=False)),
            "sales_amount": rm_maiwei(get_top(agg_revenue, limit)),
            "profit": rm_maiwei(full_profit),
            "density": rm_maiwei(full_density),
            "opening_90": rm_maiwei(full_opening_90),
            "listing_count": rm_maiwei(full_listing_count),
            "mature_listing_count": rm_maiwei(full_mature_listing_count),
            "first_sale_date": rm_maiwei(full_first_sale_date),
        },
        "operators": operator_map,
    }


@router.get("/yesterday-rankings")
@cached_endpoint()
def yesterday_rankings(
    request: Request,
    group_type: Optional[str] = None,
    dimension: Optional[str] = None,
    shop: Optional[str] = None,
    date: Optional[str] = None,
    source: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    include_static_metrics: bool = True,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if date and re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        now = datetime.strptime(date, "%Y-%m-%d")
    else:
        now = _yesterday()
    date_str = _fmt_date(now)
    year, month = now.year, now.month

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {
                "date": date_str, "isPh": (group_type == "ph"),
                "totals": {
                    "sales_volume": 0, "sales_amount": 0, "profit": 0,
                    "density": 0, "listing_count": 0, "mature_listing_count": 0,
                    "opening_90_count": 0, "opening_90_listed": 0, "opening_90_sale_listed": 0,
                    "opening_90_abandoned_label_sku_count": 0, "opening_90_abandoned_label_meta": {},
                    "opening_90_rate": 0, "opening_90_sale_rate": 0,
                },
                "rankings": {
                    "sales_volume": [], "sales_amount": [], "profit": [],
                    "density": [], "opening_90": [], "listing_count": [], "mature_listing_count": [],
                    "first_sale_date": [],
                },
                "records": {},
            }
        if _is_dpt_source(source):
            dpt_day = datetime.now() - timedelta(days=2)
            dpt_date = _fmt_date(dpt_day)
            params: Dict[str, Any] = {"sd": f"{dpt_date} 00:00:00", "ed": f"{dpt_date} 23:59:59"}
            date_clause = _dpt_date_collect_clause(params, dpt_date, dpt_date, "dptrankdate")
            cond = _dpt_condition(current_user, db, params, group_type, shop, prefix="dptrank")
            try:
                rows = conn.execute(text(f"""
                    SELECT shop_name as name, SUM(CAST(`Sales` AS UNSIGNED)) as sales
                    FROM dpt_sales
                    WHERE {date_clause} {cond}
                    GROUP BY shop_name
                    ORDER BY sales DESC
                    LIMIT 10
                """), params).mappings().all()
            except Exception as exc:
                print(f"[mwkj2:dpt] /yesterday-rankings 降级为空: {exc}")
                rows = []
            items = [
                {
                    "name": r["name"] or "未分配",
                    "value": _to_int(r["sales"]),
                }
                for r in rows
            ]
            total_sales = sum(i["value"] for i in items)
            return {
                "date": dpt_date,
                "isPh": group_type == "ph",
                "totals": {
                    "sales_volume": total_sales, "sales_amount": 0, "profit": 0,
                    "density": 0, "listing_count": 0, "mature_listing_count": 0,
                    "opening_90_count": 0, "opening_90_listed": 0, "opening_90_sale_listed": 0,
                    "opening_90_abandoned_label_sku_count": 0, "opening_90_abandoned_label_meta": {},
                    "opening_90_rate": 0, "opening_90_sale_rate": 0,
                },
                "rankings": {
                    "sales_volume": items,
                    "sales_amount": [],
                    "profit": [],
                    "density": [],
                    "opening_90": [],
                    "listing_count": [],
                    "mature_listing_count": [],
                    "first_sale_date": [],
                },
                "records": {},
            }
        rate_map = _fetch_exchange_rates(conn, [year])
        core = _rankings_core(conn, sid_filter, group_type, dimension, shop,
                              date_str, date_str, year, month, is_window_avg=False,
                              merchandising=merchandising, person=person,
                              include_static_metrics=include_static_metrics, rate_map=rate_map)
        records: Dict[str, Any] = {}
        sales_record = _sales_volume_record(conn, sid_filter, group_type, shop, date_str, merchandising, person)
        if sales_record:
            records["sales_volume"] = sales_record
        if records:
            core["records"] = records
        return {"date": date_str, **core}


@router.get("/last-week-rankings")
@cached_endpoint()
def last_week_rankings(
    group_type: Optional[str] = None,
    dimension: Optional[str] = None,
    shop: Optional[str] = None,
    date: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if date and re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        end = datetime.strptime(date, "%Y-%m-%d")
    else:
        end = _yesterday()
    start = end - timedelta(days=6)
    start_str, end_str = _fmt_date(start), _fmt_date(end)
    year, month = end.year, end.month

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {
                "startDate": start_str, "endDate": end_str, "isPh": (group_type == "ph"),
                "totals": {
                    "sales_volume": 0, "sales_amount": 0, "profit": 0,
                    "density": 0, "listing_count": 0, "mature_listing_count": 0,
                    "opening_90_count": 0, "opening_90_listed": 0, "opening_90_sale_listed": 0,
                    "opening_90_abandoned_label_sku_count": 0, "opening_90_abandoned_label_meta": {},
                    "opening_90_rate": 0, "opening_90_sale_rate": 0,
                },
                "rankings": {
                    "sales_volume": [], "sales_amount": [], "profit": [],
                    "density": [], "opening_90": [], "listing_count": [], "mature_listing_count": [],
                    "first_sale_date": [],
                },
            }
        rate_map = _fetch_exchange_rates(conn, list({start.year, end.year}))
        core = _rankings_core(conn, sid_filter, group_type, dimension, shop,
                              start_str, end_str, year, month, is_window_avg=True,
                              merchandising=merchandising, person=person,
                              include_static_metrics=False, rate_map=rate_map)
        return {"startDate": start_str, "endDate": end_str, **core}






@router.get("/ranking-daily-sales")
@cached_endpoint()
def ranking_daily_sales(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    dimension: Optional[str] = None,
    date: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if date and re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        end = datetime.strptime(date, "%Y-%m-%d")
    else:
        end = _yesterday()
    start = end - timedelta(days=6)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        date_list = []
        d = start
        while d <= end:
            date_list.append(_fmt_date(d))
            d += timedelta(days=1)
        if sid_filter == []:
            return {"dates": date_list, "data": {}}

        merch = _norm_filter(merchandising)
        pers = _norm_filter(person)
        has_op_filter = bool(merch) or bool(pers)
        is_shop = (dimension == "shop") or bool(shop)
        is_merch_dim = (dimension == "merchandising")
        shop_level_view = is_shop  
        
        is_detailed = group_type == "ph" or shop_level_view or is_merch_dim or has_op_filter
        current_team_scope = group_type in ("jp", "ph")
        need_join = is_merch_dim or is_detailed or has_op_filter or current_team_scope
        join_sql = "LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if need_join else ""

        def _op_cond(p, merch_col, person_col, mk, pk):
            sql = ""
            if merch:
                sql += f" AND {merch_col} = :{mk}"
                p[mk] = merch
            if pers:
                sql += f" AND {person_col} = :{pk}"
                p[pk] = pers
            return sql

        sales_group = "s.Marketing_Team" if current_team_scope else "`group`"
        if shop_level_view:
            sales_group = "sale_all.shop_name"
        elif is_merch_dim:
            sales_group = "s.Merchandising"
        elif is_detailed:
            sales_group = "s.Merchandising" if group_type == "ph" else ("s.person_in_charge" if join_sql else "Person_in_charge")

        params: Dict[str, Any] = {"sd": f"{_fmt_date(start)} 00:00:00", "ed": f"{_fmt_date(end)} 23:59:59"}
        cond = ""
        if group_type == "jp":
            cond += f" AND {reporting_team_condition('jp', 's.Marketing_Team', 's.sid', params, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            cond += f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', params, 'team', PH_REPORTING_GROUPS)}"
            if not shop_level_view:
                cond += _ph_manager_exclusion_sql(params, "s.Merchandising", "dmanager")
        cond += _sid_in_clause(sid_filter, params, "sale_all.sid", "scope")
        if shop:
            cond += " AND sale_all.shop_name = :shop"
            params["shop"] = shop
        
        cond += _op_cond(params, "s.Merchandising", "s.person_in_charge", "opmerch", "opperson")

        rows = conn.execute(text(f"""
            SELECT {sales_group} as group_name, order_time as day, SUM(Sales) as sales
            FROM sale_all {join_sql}
            WHERE order_time >= :sd AND order_time <= :ed {cond}
            GROUP BY group_name, order_time
            ORDER BY group_name, order_time
        """), params).mappings().all()

        result: Dict[str, Dict[str, int]] = {}
        for r in rows:
            name = r["group_name"] or "未分配"
            result.setdefault(name, {})
            result[name][_fmt_date(r["day"])] = _to_int(r["sales"])

        
        if shop_level_view and not is_shop:
            pass  
        elif shop_level_view:
            fp: Dict[str, Any] = {}
            scope2 = _sid_in_clause(sid_filter, fp, "sid", "fscope")
            
            op2 = _op_cond(fp, "Merchandising", "person_in_charge", "fmerch", "fperson")
            all_shops = conn.execute(text(f"""
                SELECT Shop_Name FROM amz_shop_list
                WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
                  AND (Store_status IS NULL OR Store_status != '授权异常') {scope2}{op2}
            """), fp).mappings().all()
            for r in all_shops:
                result.setdefault(r["Shop_Name"], {})

        agg_result: Dict[str, Dict[str, int]] = {}
        if shop_level_view:
            for name, day_map in result.items():
                nk = _aggregate_shop_name(name)
                agg_result.setdefault(nk, {})
                for dd in date_list:
                    agg_result[nk][dd] = agg_result[nk].get(dd, 0) + (day_map.get(dd, 0))

        final = agg_result if shop_level_view else result
        data: Dict[str, List[int]] = {}
        for name, day_map in final.items():
            data[name] = [day_map.get(dd, 0) for dd in date_list]
        return {"dates": date_list, "data": data}







@router.get("/inventory-age")
@cached_endpoint()
def inventory_age(
    group_type: Optional[str] = None,
    dimension: Optional[str] = None,
    shop: Optional[str] = None,
    for_sidebar: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    merch = _norm_filter(merchandising)
    pers = _norm_filter(person)
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []
        params: Dict[str, Any] = {}
        where_sql = "1=1 AND sl.Store_status LIKE '%正常%'"
        if group_type == "jp":
            where_sql += f" AND {reporting_team_condition('jp', 'sl.Marketing_Team', 'sl.sid', params, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            where_sql += f" AND {reporting_team_condition('ph', 'sl.Marketing_Team', 'sl.sid', params, 'team', PH_REPORTING_GROUPS)}"
        if shop:
            where_sql += " AND sl.Shop_Name = :shop"
            params["shop"] = shop
        where_sql += _sid_in_clause(sid_filter, params, "sl.sid", "scope")
        
        where_sql += _op_narrow(params, merch, pers, "sl.Merchandising", "sl.person_in_charge")

        if group_type == "jp":
            from .inventory_age import aggregate_precision_age

            
            
            rows = conn.execute(text(f"""
                SELECT f.seller_group_name, f.share_type,
                    COALESCE(f.afn_fulfillable_quantity, 0)
                    + COALESCE(f.reserved_fc_transfers, 0)
                    + COALESCE(f.reserved_fc_processing, 0)
                    + COALESCE(f.reserved_customerorders, 0)
                    + COALESCE(f.afn_inbound_shipped_quantity, 0)
                    + COALESCE(f.afn_inbound_receiving_quantity, 0) AS total,
                    COALESCE(f.inv_age_181_to_270_days, 0)
                    + COALESCE(f.inv_age_271_to_330_days, 0)
                    + COALESCE(f.inv_age_331_to_365_days, 0)
                    + COALESCE(f.inv_age_365_plus_days, 0) AS over_age
                FROM fba_v2 f
                WHERE EXISTS (
                    SELECT 1 FROM amz_shop_list sl
                    WHERE {where_sql}
                      AND FIND_IN_SET(REPLACE(TRIM(sl.Shop_Name), ' ', ''),
                                      REPLACE(f.seller_group_name, ' ', '')) > 0
                )
            """), params).mappings().all()
            out = aggregate_precision_age(rows)
            out.sort(key=lambda item: item["overAge"] if for_sidebar == "1" else item["total"], reverse=True)
            return out if for_sidebar == "1" else out[:5]

        group_by = "sl.Marketing_Team"
        if dimension == "shop" or group_type == "jp" or group_type == "ph":
            group_by = "sl.Shop_Name"

        
        
        
        order_by = "`over` DESC"
        limit_clause = ""
        having_clause = "HAVING `over` > 10"
        if for_sidebar == "1":
            having_clause = ""
            limit_clause = ""
            order_by = "`over` DESC"
        elif group_type == "jp":
            order_by = "total DESC"
            limit_clause = "LIMIT 5"
            having_clause = ""

        rows = conn.execute(text(f"""
            SELECT {group_by} as name,
                SUM(CAST(fba.FBA_Available AS UNSIGNED) + CAST(fba.Pending_Transfer AS UNSIGNED) + CAST(fba.In_Transfer AS UNSIGNED) + CAST(fba.Pending_Shipment AS UNSIGNED) + CAST(fba.In_Transit_Standard AS UNSIGNED) + CAST(fba.In_Stocking AS UNSIGNED)) AS total,
                SUM(COALESCE(fba.Inventory_Age_181_270_Days, 0) + COALESCE(fba.Inventory_Age_271_330_Days, 0) +
                    COALESCE(fba.Inventory_Age_331_365_Days, 0) + COALESCE(fba.Inventory_Age_Over_365_Days, 0)) AS `over`
            FROM fba fba INNER JOIN amz_shop_list sl ON fba.sid = sl.sid
            WHERE {where_sql} GROUP BY {group_by} {having_clause} ORDER BY {order_by} {limit_clause}
        """), params).mappings().all()

        out = []
        for r in rows:
            total = _to_float(r["total"])
            over = _to_float(r["over"])
            out.append({
                "name": r["name"], "total": total, "overAge": over,
                "rate": _round2(over / total * 100) if total > 0 else 0,
            })
        return out







@router.get("/puhuo-overview")
@cached_endpoint()
def puhuo_overview(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {
                "onSale": {"total": 0, "teams": [], "sites": []},
                "overallSites": [],
                "unsold": {"count": 0, "shops": []},
                "noShopOperators": {"count": 0, "list": []},
            }
        params: Dict[str, Any] = {}
        ph_in = _in_clause(PH_REPORTING_GROUPS, params, "team")
        scope = _sid_in_clause(sid_filter, params, "s.sid", "scope")
        shop_rows = conn.execute(text(f"""
            SELECT s.id, s.sid, s.Shop_Name, s.Marketing_Team, s.Merchandising,
                (SELECT COUNT(*) FROM listing l WHERE l.sid = s.sid AND l.status='1') AS active_listings
            FROM amz_shop_list s
            WHERE {reporting_filter('ph', f'TRIM(s.Marketing_Team) IN ({ph_in})', 's.sid')}
              AND (s.Store_status LIKE '%正常%' OR s.Store_status IS NULL)
              {scope}
            ORDER BY s.Shop_Name, s.id DESC
        """), params).mappings().all()
        
        
        latest_shop_by_name: Dict[str, Any] = {}
        for row in shop_rows:
            name = (row["Shop_Name"] or "").strip()
            if not name or name in latest_shop_by_name:
                continue
            latest_shop_by_name[name] = row
        shops = list(latest_shop_by_name.values())

        active_staff_names = _load_active_bi_staff_names(conn)

        def get_country(name):
            m = re.search(r"-([A-Z]{2,3})\s*$", name or "")
            return m.group(1) if m else "其他"

        def active_merchandising(s):
            return _is_visible_ph_bi_staff_name(s["Merchandising"], active_staff_names)

        active_assigned_shops = [s for s in shops if active_merchandising(s)]
        on_sale = [s for s in active_assigned_shops if _to_int(s["active_listings"]) > 0]
        assigned_no_sale = [s for s in active_assigned_shops if _to_int(s["active_listings"]) == 0]

        
        team_map: Dict[str, Dict[str, Any]] = {}
        for s in on_sale:
            t = (s["Marketing_Team"] or "").strip()
            if t not in team_map:
                team_map[t] = {"team": t, "shopCount": 0, "sites": {}, "operators": set()}
            team_map[t]["shopCount"] += 1
            operator = (s["Merchandising"] or "").split('|')[0].strip()
            team_map[t]["operators"].add(operator)
            c = get_country(s["Shop_Name"])
            team_map[t]["sites"].setdefault(c, set()).add(operator)
        teams = sorted(
            [{"team": t["team"], "shopCount": t["shopCount"], "operatorCount": len(t["operators"]),
              "sites": sorted([{"country": k, "count": len(v)} for k, v in t["sites"].items()], key=lambda x: x["count"], reverse=True)} for t in team_map.values()],
            key=lambda x: x["operatorCount"], reverse=True,
        )

        
        site_map: Dict[str, set] = {}
        for s in on_sale:
            c = get_country(s["Shop_Name"])
            site_map.setdefault(c, set()).add((s["Merchandising"] or "").split('|')[0].strip())
        sites = sorted([{"country": k, "count": len(v)} for k, v in site_map.items()], key=lambda x: x["count"], reverse=True)

        overall_site_map: Dict[str, set] = {}
        for s in on_sale + assigned_no_sale:
            c = get_country(s["Shop_Name"])
            overall_site_map.setdefault(c, set()).add((s["Merchandising"] or "").split('|')[0].strip())
        overall_sites = sorted(
            [{"country": k, "count": len(v)} for k, v in overall_site_map.items()],
            key=lambda x: x["count"],
            reverse=True,
        )

        
        
        shipping_map: Dict[str, Any] = {}
        if assigned_no_sale:
            shop_names = [s["Shop_Name"] for s in assigned_no_sale]
            lp: Dict[str, Any] = {}
            like_parts = []
            for i, n in enumerate(shop_names):
                lp[f"eq{i}"] = n
                lp[f"lk{i}"] = n + " (%"
                like_parts.append(f"delivery_store = :eq{i} OR delivery_store LIKE :lk{i}")
            like_sql = " OR ".join(like_parts)
            ships = conn.execute(text(f"""
                SELECT delivery_store, status, delivery_date, transport_mode, start_time
                FROM shipping_process
                WHERE ({like_sql})
                  AND delivery_date IS NOT NULL
                  AND (status IS NULL OR status NOT IN ('CANCELED', '已取消', '取消'))
                ORDER BY delivery_date DESC, start_time DESC
            """), lp).mappings().all()
            for s in ships:
                base = (s["delivery_store"] or "").split(" (")[0].strip()
                if base not in shipping_map:
                    shipping_map[base] = s

        def fmt_d(d):
            return _fmt_date(d) if d else None

        def add_days(d, n):
            if not d:
                return None
            base = d if isinstance(d, (date, datetime)) else datetime.strptime(_fmt_date(d), "%Y-%m-%d")
            return _fmt_date(base + timedelta(days=n))

        unsold = []
        unsold_candidates = []
        seen_unsold = set()
        for s in assigned_no_sale:
            name = s["Shop_Name"]
            if name in seen_unsold:
                continue
            unsold_candidates.append(s)
            seen_unsold.add(name)

        for s in unsold_candidates:
            ship = shipping_map.get(s["Shop_Name"])
            unsold.append({
                "shop": s["Shop_Name"], "team": (s["Marketing_Team"] or "").strip(),
                "merchandising": s["Merchandising"],
                "shipping": ({
                    "shipOut": fmt_d(ship["delivery_date"]),
                    "eta": add_days(ship["delivery_date"], 20),
                    "onShelf": add_days(ship["delivery_date"], 24),
                    "mode": ship["transport_mode"] or "",
                    "status": ship["status"] or "",
                } if ship else None),
            })
        unsold.sort(key=lambda x: (x["team"], x["shop"]))

        
        operators_with_shops = set()
        for s in on_sale:
            operators_with_shops.add(_clean_person_name(s["Merchandising"]))
        for s in assigned_no_sale:
            operators_with_shops.add(_clean_person_name(s["Merchandising"]))
        staff_rows = conn.execute(text("""
            SELECT 姓名 AS name, 部门 AS dept, 职务 AS duty
            FROM user_ids
            WHERE 部门 LIKE '%亚马逊铺货项目部%'
              AND (职务 IS NULL OR (职务 NOT LIKE '%组长%' AND 职务 NOT LIKE '%主管%'))
              AND 账号状态 = '正常'
              AND 部门 NOT LIKE '%美工组%'
        """)).mappings().all()

        def strip_alias(s):
            return _clean_person_name(s)

        puhuo_excluded = {"演示人员049", *BI_HIDDEN_STAFF_NAMES, *PH_MANAGER_ONLY_NAMES}
        visible_staff_scope = _resolve_restock_operator_scope(current_user, db)
        visible_staff_names = (
            {strip_alias(name) for name in visible_staff_scope if strip_alias(name)}
            if visible_staff_scope is not None
            else None
        )
        no_shop_operators = sorted(
            [{"name": strip_alias(r["name"]), "dept": r["dept"] or "", "duty": r["duty"] or ""}
             for r in staff_rows
             if strip_alias(r["name"])
             and (visible_staff_names is None or strip_alias(r["name"]) in visible_staff_names)
             and strip_alias(r["name"]) not in operators_with_shops
             and strip_alias(r["name"]) not in puhuo_excluded],
            key=lambda x: (x["dept"], x["name"]),
        )

        return {
            "onSale": {"total": len(on_sale), "operatorCount": len({(s["Merchandising"] or "").split('|')[0].strip() for s in on_sale}), "teams": teams, "sites": sites},
            "overallSites": overall_sites,
            "unsold": {"count": len(unsold), "shops": unsold},
            "noShopOperators": {"count": len(no_shop_operators), "list": no_shop_operators},
        }



@router.get("/puhuo-personal-progress")
def puhuo_personal_progress(
    shop: Optional[str] = None,
    group_type: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """当月已下发正式个人目标，沿用目标留存范围及完整店铺ACL。"""
    from monthly_targets.sidebar import personal_progress
    month = (_yesterday() + timedelta(days=1)).strftime("%Y-%m")
    return personal_progress(db, current_user, month, shop=shop, group_type=group_type)


















_NATION_CURRENCY = {
    "英国": "GBP", "德国": "EUR", "法国": "EUR", "意大利": "EUR",
    "西班牙": "EUR", "荷兰": "EUR", "比利时": "EUR", "爱尔兰": "EUR",
    "波兰": "PLN", "瑞典": "SEK", "加拿大": "CAD", "澳大利亚": "AUD", "澳洲": "AUD",
}
_CURRENCY_NAME_MAP = {"英镑": "GBP", "欧元": "EUR", "美元": "USD", "加元": "CAD", "澳元": "AUD", "波兰兹罗提": "PLN", "瑞典克朗": "SEK"}


def _parse_amt(s) -> float:
    if not s:
        return 0.0
    raw = str(s).strip()
    sign = -1 if "-" in raw else 1
    cleaned = re.sub(r"[^\d,\.]", "", raw).strip()
    if not cleaned:
        return 0.0
    if "," in cleaned:
        cleaned = cleaned.replace(",", "") if "." in cleaned else cleaned.replace(",", ".")
    try:
        return sign * float(cleaned)
    except ValueError:
        return 0.0


def _round_int(v: Any) -> int:
    return int(Decimal(str(_to_float(v))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _visible_operator_names(conn, sid_filter) -> Optional[List[str]]:
    """非 admin:返回可见店铺的 Merchandising 名集合(用于收窄 caigoudan.principal_name)。
    admin(sid_filter is None)→ None(不收窄)。无可见 → []。"""
    if sid_filter is None:
        return None
    if sid_filter == []:
        return []
    p: Dict[str, Any] = {}
    scope = _sid_in_clause(sid_filter, p, "sid", "scope")
    rows = conn.execute(text(f"""
        SELECT DISTINCT Merchandising FROM amz_shop_list
        WHERE Merchandising IS NOT NULL AND Merchandising != '' {scope}
          {_non_bt_shop_condition("Shop_Name")}
    """), p).mappings().all()
    return [_clean_person_name(r["Merchandising"]) for r in rows if _clean_person_name(r["Merchandising"])]


def _load_ph_operator_group_map(conn, sid_filter) -> Dict[str, str]:
    params: Dict[str, Any] = {}
    ph_in = _in_clause(PH_GROUPS, params, "phop")
    scope = _sid_in_clause(sid_filter, params, "s.sid", "phopscope")
    rows = conn.execute(text(f"""
        SELECT TRIM(s.Merchandising) AS name,
               TRIM(s.Marketing_Team) AS group_name,
               COUNT(*) AS shop_count
        FROM amz_shop_list s
        WHERE s.Shop_Name IS NOT NULL AND s.Shop_Name <> ''
          AND s.Merchandising IS NOT NULL AND s.Merchandising <> ''
          AND s.Marketing_Team IS NOT NULL AND s.Marketing_Team <> ''
          AND {reporting_filter('ph', f'TRIM(s.Marketing_Team) IN ({ph_in})', 's.sid')}
          AND (s.Store_status IS NULL OR s.Store_status <> '授权异常')
          {_non_bt_shop_condition("s.Shop_Name")}
          {scope}
        GROUP BY TRIM(s.Merchandising), TRIM(s.Marketing_Team)
        ORDER BY shop_count DESC, name
    """), params).mappings().all()
    group_map: Dict[str, str] = {}
    for r in rows:
        name = _clean_person_name(r["name"])
        group_name = (r["group_name"] or "").strip()
        if name and group_name in PH_GROUPS and name not in group_map:
            group_map[name] = group_name
    return group_map


def _load_ph_user_group_map(conn) -> Dict[str, str]:
    rows = conn.execute(text("""
        SELECT 姓名 AS name, 部门 AS dept
        FROM user_ids
        WHERE 账号状态 = '正常'
          AND 部门 LIKE '%亚马逊铺货项目部%'
          AND 部门 NOT LIKE '%美工组%'
    """)).mappings().all()
    group_map: Dict[str, str] = {}
    for r in rows:
        name = _clean_person_name(r["name"])
        dept = str(r["dept"] or "")
        if not name or name in group_map:
            continue
        for group_name in PH_GROUPS:
            if group_name in dept:
                group_map[name] = group_name
                break
    return group_map


def _fund_scope_clause(
    sid_filter,
    op_names: Optional[List[str]],
    params: Dict[str, Any],
    *,
    sid_col: str,
    merch_col: str,
    prefix: str,
) -> str:
    """PH fund rows must use one consistent scope.

    caigoudan has no sid, so PH cost rows are scoped by operator name. Matching
    logistics/withdrawal/credit rows by sid would mix whole-operator costs with
    partial-store repayments. For non-admin users, reuse the visible operator
    set for every fund component; admin keeps the full data scope.
    """
    if op_names is not None:
        if not op_names:
            return " AND 1=0"
        return f" AND {_clean_person_sql(merch_col)} IN ({_in_clause(op_names, params, prefix)})"
    return _sid_in_clause(sid_filter, params, sid_col, prefix)


def _non_bt_shop_condition(shop_expr: str) -> str:
    return f" AND ({shop_expr} IS NULL OR UPPER(TRIM({shop_expr})) NOT LIKE 'BT%')"


def _valid_purchase_order_condition(alias: str = "c") -> str:
    
    
    return (
        f"{alias}.is_delete = 0 "
        f"AND COALESCE({alias}.status, 0) <> -1 "
        f"AND COALESCE(CAST({alias}.sub_status AS CHAR), '') <> '7'"
    )


def _non_bt_purchase_sku_condition(alias: str = "c") -> str:
    sku_expr = f"{alias}.sku COLLATE utf8mb4_0900_ai_ci"
    return f"""
                  AND NOT (
                    {alias}.sku IS NOT NULL
                    AND TRIM({alias}.sku) <> ''
                    AND (
                      EXISTS (
                        SELECT 1
                        FROM sku_details sd_bt
                        WHERE sd_bt.sku_code COLLATE utf8mb4_0900_ai_ci = {sku_expr}
                          AND UPPER(TRIM(COALESCE(sd_bt.delivery_store, ''))) LIKE 'BT%'
                      )
                      OR EXISTS (
                        SELECT 1
                        FROM listing l_bt
                        LEFT JOIN amz_shop_list lbt_shop
                          ON CAST(l_bt.sid AS CHAR) = CAST(lbt_shop.sid AS CHAR)
                        WHERE l_bt.local_sku COLLATE utf8mb4_0900_ai_ci = {sku_expr}
                          AND COALESCE(l_bt.is_delete, '0') NOT IN ('1', 'true', 'TRUE')
                          AND UPPER(TRIM(COALESCE(lbt_shop.Shop_Name, ''))) LIKE 'BT%'
                      )
                    )
                    AND NOT EXISTS (
                      SELECT 1
                      FROM sku_details sd_nonbt
                      WHERE sd_nonbt.sku_code COLLATE utf8mb4_0900_ai_ci = {sku_expr}
                        AND COALESCE(sd_nonbt.delivery_store, '') <> ''
                        AND UPPER(TRIM(COALESCE(sd_nonbt.delivery_store, ''))) NOT LIKE 'BT%'
                    )
                    AND NOT EXISTS (
                      SELECT 1
                      FROM listing l_nonbt
                      LEFT JOIN amz_shop_list lnb_shop
                        ON CAST(l_nonbt.sid AS CHAR) = CAST(lnb_shop.sid AS CHAR)
                      WHERE l_nonbt.local_sku COLLATE utf8mb4_0900_ai_ci = {sku_expr}
                        AND COALESCE(l_nonbt.is_delete, '0') NOT IN ('1', 'true', 'TRUE')
                        AND COALESCE(lnb_shop.Shop_Name, '') <> ''
                        AND UPPER(TRIM(COALESCE(lnb_shop.Shop_Name, ''))) NOT LIKE 'BT%'
                    )
                  )"""


def _ph_purchase_sku_condition(alias: str = "c") -> str:
    return f"UPPER(TRIM(COALESCE({alias}.sku, ''))) LIKE 'PH%'"


def _zyl_unassigned_precision_purchase_condition(alias: str = "c") -> str:
    """User-confirmed rule for Zhu's purchases without an assigned store."""
    return (
        f"(COALESCE({alias}.principal_name, '') = '演示人员017' "
        f"AND COALESCE({alias}.sid, '0') IN ('0', '') "
        f"AND UPPER(COALESCE({alias}.sku, '')) NOT LIKE '%PH%')"
    )


def _exclude_precision_purchase_condition(alias: str = "c") -> str:
    ids = ','.join(f"'{sid}'" for sid in PRECISION_REPORTING_SHOPS)
    return (
        f"AND COALESCE({alias}.sid, '0') NOT IN ({ids}) "
        f"AND NOT {_zyl_unassigned_precision_purchase_condition(alias)}"
    )


def _ph_sku_only_purchase_scope_clause(
    alias: str,
    names: List[str],
    params: Dict[str, Any],
    prefix: str,
) -> str:
    """Only transferred-to-PH purchasers need PH-SKU-only purchase filtering."""
    filtered = [name for name in sorted({_clean_person_name(n) for n in names}) if name in PH_SKU_ONLY_PURCHASERS]
    if not filtered:
        return ""
    return f" AND ({alias}.principal_name NOT IN ({_in_clause(filtered, params, prefix)}) OR {_ph_purchase_sku_condition(alias)})"


def _sum_shop_balance_withdrawals_cny(rows, rate_map: Dict[str, float]) -> float:
    total = 0.0
    seen = set()
    for r in rows:
        amount_text = r["withdraw_amt"]
        amount_date = r.get("withdraw_amt_date")
        if not amount_date or str(amount_date)[:10] < "2026-01-01":
            continue
        key = (r.get("shop_name") or "", amount_date, amount_text)
        if key in seen:
            continue
        seen.add(key)
        cur = _NATION_CURRENCY.get(r["shop_nation"], "EUR")
        total += _parse_amt(amount_text) * rate_map.get(cur, 1)
    return total


def _latest_shop_balance_map_cny(rows, rate_map: Dict[str, float], group_key: str) -> Dict[str, float]:
    latest_by_shop: Dict[str, Any] = {}
    for r in rows:
        shop_name = r.get("shop_name")
        if not shop_name:
            continue
        balance = _to_float(r.get("shop_balance"))
        if balance <= 0:
            continue
        order_key = (
            str(r.get("record_date") or ""),
            str(r.get("up_dateime") or ""),
            str(r.get("ins_datetime") or ""),
            _to_int(r.get("id")),
        )
        current = latest_by_shop.get(shop_name)
        if current is None or order_key > current[0]:
            latest_by_shop[shop_name] = (order_key, r)

    result: Dict[str, float] = {}
    for _, r in latest_by_shop.values():
        group_name = r.get(group_key) or "未分配"
        cur = _NATION_CURRENCY.get(r["shop_nation"], "EUR")
        result[group_name] = result.get(group_name, 0.0) + _to_float(r.get("shop_balance")) * rate_map.get(cur, 1)
    return result


def _logistics_plan_business_date_expr(alias: str = "lp") -> str:
    """Prefer logistics business dates over import time for fund occupation."""
    return (
        "COALESCE("
        f"STR_TO_DATE(REPLACE(NULLIF({alias}.sign_date, ''), '-', '/'), '%Y/%c/%e'), "
        f"STR_TO_DATE(CONCAT(:fund_year, '/', REPLACE(REPLACE(NULLIF({alias}.ship_date, ''), '月', '/'), '日', '')), '%Y/%c/%e'), "
        f"DATE({alias}.created_at)"
        ")"
    )


def _apply_ph_opening_occupation(item: Dict[str, Any]) -> None:
    """See the collaboration README for environment and data scope."""
    if item.get("name") != "演示人员036":
        return
    adjusted_net = _round_int(item.get("net_amount", 0) + HUYUE_OPENING_OCCUPATION)
    effective_limit = _round_int(item.get("recommended_limit") or HUYUE_RECOMMENDED_LIMIT)
    item.update({
        "opening_occupation": HUYUE_OPENING_OCCUPATION,
        "adjusted_net_amount": adjusted_net,
        "recommended_limit": effective_limit,
        "limit_note": item.get("limit_note") or "老店口径：2026新增净占用 + 期初占用资金",
        "over_limit": adjusted_net > effective_limit,
    })


def _completed_fund_profit_months(as_of: date) -> tuple[date, date]:
    """Return the two latest completed natural months, newest first."""
    month_start = as_of.replace(day=1)
    next_month_start = (month_start + timedelta(days=32)).replace(day=1)
    if as_of >= next_month_start - timedelta(days=1):
        latest_month = month_start
    else:
        latest_month = (month_start - timedelta(days=1)).replace(day=1)
    previous_month = (latest_month - timedelta(days=1)).replace(day=1)
    return latest_month, previous_month


def _apply_profit_based_fund_limit(
    item: Dict[str, Any],
    monthly_profit: Dict[str, float],
    latest_month: date,
    previous_month: date,
) -> None:
    latest_key = latest_month.strftime("%Y-%m")
    previous_key = previous_month.strftime("%Y-%m")
    latest_profit = _to_float(monthly_profit.get(latest_key))
    previous_profit = _to_float(monthly_profit.get(previous_key))
    qualified_month = None
    prior_key = None
    prior_profit = 0.0
    for month_key in sorted(monthly_profit):
        try:
            month_date = datetime.strptime(month_key, "%Y-%m").date()
        except (TypeError, ValueError):
            continue
        if month_date > latest_month:
            continue
        profit = _to_float(monthly_profit.get(month_key))
        if prior_key:
            prior_date = datetime.strptime(prior_key, "%Y-%m").date()
            is_consecutive = (
                (prior_date + timedelta(days=32)).replace(day=1) == month_date
            )
            if (
                is_consecutive
                and prior_profit >= FUND_PROFIT_THRESHOLD_CNY
                and profit >= FUND_PROFIT_THRESHOLD_CNY
            ):
                qualified_month = month_key
                break
        prior_key = month_key
        prior_profit = profit
    item.update({
        "fund_profit_latest_month": latest_key,
        "fund_profit_latest_cny": _round_int(latest_profit),
        "fund_profit_previous_month": previous_key,
        "fund_profit_previous_cny": _round_int(previous_profit),
        "fund_profit_limit_eligible": qualified_month is not None,
        "fund_profit_qualified_month": qualified_month,
    })
    if not item["fund_profit_limit_eligible"]:
        return
    recommended_limit = max(0, _round_int(latest_profit * FUND_PROFIT_LIMIT_MULTIPLIER))
    item.update({
        "recommended_limit": recommended_limit,
        "limit_rule": "completed_month_profit_6x",
        "limit_note": f"{latest_key}完整自然月订单利润×{FUND_PROFIT_LIMIT_MULTIPLIER}",
        "over_limit": _to_float(item.get("net_amount")) > recommended_limit,
    })


def _apply_personal_base_fund_limit(item: Dict[str, Any], as_of: date) -> None:
    
    if item.get("name") == "演示人员007" and as_of >= date(2026, 10, 26):
        item.update({
            "recommended_limit": 230000,
            "limit_rule": "personal_base_limit",
            "limit_note": "2026-10-26基础额度增加5万元",
            "over_limit": _to_float(item.get("net_amount")) > 230000,
        })


def _attach_fund_policy(item: Dict[str, Any]) -> None:
    item["fund_policy_version"] = FUND_OCCUPATION_POLICY_VERSION
    item["fund_policy_note"] = "PH fund purchase occupation counts normal PH-operator purchases; only transferred boutique purchasers are limited to PH SKUs. BT stores, BT-only purchase SKUs, cancelled/voided purchases, and latest positive shop balance as pending receivable are applied. After two completed natural months each reach CNY 50,000 order profit, the limit is the latest completed month's order profit times six."


@router.get("/fund-occupation")
@cached_endpoint(version='precision-fund-confirmed-sku-20261026')
def fund_occupation(
    group_type: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        try:
            limit = int(float(os.environ.get("PUHUO_FUND_LIMIT") or 0)) or 180000
        except (TypeError, ValueError):
            limit = 180000

        
        fund_start = date(2026, 1, 1)
        requested_end = _parse_date_floor(endDate)
        fund_end = (requested_end.date() if requested_end else date.today())

        rate_rows = conn.execute(text("""
            SELECT r.currency_code, r.rate_to_cny
            FROM monthly_exchange_rate r
            INNER JOIN (
                SELECT currency_code, MAX(year * 100 + month) AS ym
                FROM monthly_exchange_rate GROUP BY currency_code
            ) latest ON r.currency_code = latest.currency_code
                AND (r.year * 100 + r.month) = latest.ym
        """)).mappings().all()
        rate_map = {r["currency_code"]: (_to_float(r["rate_to_cny"]) or 1) for r in rate_rows}

        active_staff_names = _load_active_bi_staff_names(conn)
        ph_user_group_map = _load_ph_user_group_map(conn)
        requested_fund_person = _clean_person_name(_norm_filter(person))

        def is_visible_ph_fund_name(name: Any) -> bool:
            cleaned = _clean_person_name(name)
            if requested_fund_person and cleaned == requested_fund_person:
                return cleaned in active_staff_names
            return _is_visible_ph_bi_staff_name(cleaned, active_staff_names)

        current_clean_name = _clean_person_name(current_user.full_name or current_user.username)
        self_ph_group = ph_user_group_map.get(current_clean_name)
        if sid_filter == []:
            if group_type == "ph" and self_ph_group and _is_visible_ph_bi_staff_name(current_clean_name, active_staff_names):
                op_names = [current_clean_name]
            else:
                return []
        else:
            op_names = _visible_operator_names(conn, sid_filter)  

        if group_type == "ph" and requested_fund_person:
            target_params: Dict[str, Any] = {"target_person": requested_fund_person}
            target_teams = _in_clause(PH_GROUPS, target_params, "targetteam")
            target_scope = _sid_in_clause(sid_filter, target_params, "s.sid", "targetscope")
            target_exists = conn.execute(text(f"""
                SELECT 1
                FROM amz_shop_list s
                WHERE {reporting_filter('ph', f's.Marketing_Team IN ({target_teams})', 's.sid')}
                  AND (
                    {_clean_person_sql("s.Merchandising")} = :target_person
                    OR {_clean_person_sql("s.person_in_charge")} = :target_person
                  )
                  AND (s.Store_status IS NULL OR s.Store_status <> '授权异常')
                  {_non_bt_shop_condition("s.Shop_Name")}
                  {target_scope}
                LIMIT 1
            """), target_params).first()
            if not target_exists:
                return []
            op_names = [requested_fund_person]

        if op_names is not None:
            op_names = [name for name in op_names if is_visible_ph_fund_name(name)]
        ph_operator_group_map = _load_ph_operator_group_map(conn, sid_filter)
        ph_operator_group_map.update({
            name: group
            for name, group in ph_user_group_map.items()
            if is_visible_ph_fund_name(name)
        })
        ph_operator_group_map = {
            name: group
            for name, group in ph_operator_group_map.items()
            if is_visible_ph_fund_name(name)
        }
        if op_names is not None:
            scoped_ops = {_clean_person_name(name) for name in op_names}
            ph_operator_group_map = {
                name: group
                for name, group in ph_operator_group_map.items()
                if name in scoped_ops
            }

        if group_type == "ph":
            if op_names is not None and not op_names:
                return []
            
            cp: Dict[str, Any] = {}
            ph_in = _in_clause(PH_GROUPS, cp, "g")
            team_rows = conn.execute(text(f"""
                SELECT shop_staff, group_name
                FROM team_staff_structure
                WHERE group_name IN ({ph_in})
            """), cp).mappings().all()
            team_group_map = {
                _clean_person_name(r["shop_staff"]): (r["group_name"] or "").strip()
                for r in team_rows
                if _clean_person_name(r["shop_staff"]) and (r["group_name"] or "").strip() in PH_GROUPS
            }
            candidate_names = set(team_group_map) | set(ph_operator_group_map) | set(ph_user_group_map)
            if op_names is not None:
                scoped_ops = {_clean_person_name(name) for name in op_names}
                candidate_names &= scoped_ops
            visible_candidate_names = [
                name
                for name in sorted(candidate_names)
                if is_visible_ph_fund_name(name)
            ]
            cp["fund_start"] = fund_start
            cp["fund_end"] = fund_end
            if visible_candidate_names:
                candidate_in = _in_clause(visible_candidate_names, cp, "candidate")
                ph_sku_only_clause = _ph_sku_only_purchase_scope_clause(
                    "c", visible_candidate_names, cp, "phskuonly"
                )
                rows = conn.execute(text(f"""
                    SELECT t.group_name AS purchaser_group, c.principal_name AS purchaser_name,
                        SUM(CAST(c.amount AS DECIMAL(12,2))) AS total_purchase,
                        SUM(CAST(c.shipping_price AS DECIMAL(12,2))) AS total_shipping,
                        SUM(c.quantity_real) AS total_quantity
                    FROM caigoudan c
                    LEFT JOIN team_staff_structure t ON c.principal_name = t.shop_staff
                    LEFT JOIN amz_shop_list purchase_shop ON CAST(c.sid AS CHAR) = CAST(purchase_shop.sid AS CHAR)
                    WHERE c.create_time >= :fund_start AND c.create_time < DATE_ADD(:fund_end, INTERVAL 1 DAY)
                      AND {_valid_purchase_order_condition("c")}
                      AND c.principal_name IN ({candidate_in})
                      {ph_sku_only_clause}
                      {_exclude_precision_purchase_condition('c')}
                      {_non_bt_shop_condition("purchase_shop.Shop_Name")}
                      {_non_bt_purchase_sku_condition("c")}
                    GROUP BY t.group_name, c.principal_name
                    ORDER BY total_purchase DESC
                """), cp).mappings().all()
            else:
                rows = []
            MERGE_TO = {"演示人员045": "演示人员012"}

            latest_profit_month, previous_profit_month = _completed_fund_profit_months(fund_end)
            profit_month_end = (latest_profit_month + timedelta(days=32)).replace(day=1)
            profit_names = set(visible_candidate_names)
            profit_names.update(
                source_name
                for source_name, target_name in MERGE_TO.items()
                if target_name in profit_names
            )
            completed_profit_map: Dict[str, Dict[str, float]] = {}
            if profit_names:
                pp: Dict[str, Any] = {
                    "profit_start": fund_start,
                    "profit_end": profit_month_end,
                }
                profit_name_in = _in_clause(sorted(profit_names), pp, "profitperson")
                profit_team_in = _in_clause(PH_GROUPS, pp, "profitteam")
                profit_scope = _sid_in_clause(sid_filter, pp, "s.sid", "profitscope")
                profit_person_expr = (
                    f"COALESCE(NULLIF({_clean_person_sql('s.Merchandising')}, ''), "
                    f"{_clean_person_sql('s.person_in_charge')})"
                )
                profit_rows = conn.execute(text(f"""
                    SELECT {profit_person_expr} AS person,
                           DATE_FORMAT(m.datetime, '%Y-%m') AS month_key,
                           SUM(COALESCE(m.Gross_profit, 0) * COALESCE(er.rate_to_cny, 1)) AS profit_cny
                    FROM margin m
                    JOIN amz_shop_list s ON s.Shop_Name = m.shop
                    LEFT JOIN monthly_exchange_rate er
                      ON er.currency_code = COALESCE(m.Currency, s.Currency, 'CNY')
                     AND er.year = YEAR(m.datetime)
                     AND er.month = MONTH(m.datetime)
                    WHERE m.datetime >= :profit_start
                      AND m.datetime < :profit_end
                      AND {reporting_filter('ph', f's.Marketing_Team IN ({profit_team_in})', 's.sid')}
                      AND {profit_person_expr} IN ({profit_name_in})
                      AND (s.Store_status IS NULL OR s.Store_status <> '授权异常')
                      {_non_bt_shop_condition('s.Shop_Name')}
                      {profit_scope}
                    GROUP BY {profit_person_expr}, DATE_FORMAT(m.datetime, '%Y-%m')
                """), pp).mappings().all()
                for profit_row in profit_rows:
                    raw_name = _clean_person_name(profit_row["person"])
                    display_name = MERGE_TO.get(raw_name, raw_name)
                    month_key = str(profit_row["month_key"] or "")
                    if not display_name or not month_key:
                        continue
                    person_months = completed_profit_map.setdefault(display_name, {})
                    person_months[month_key] = (
                        person_months.get(month_key, 0.0)
                        + _to_float(profit_row["profit_cny"])
                    )

            def include_ph_purchaser(name: Any) -> bool:
                return is_visible_ph_fund_name(MERGE_TO.get(name, name))

            ph_rows = []
            for r in rows:
                row = dict(r)
                purchaser_name = _clean_person_name(row["purchaser_name"])
                group_name = (row["purchaser_group"] or "").strip()
                if group_name not in PH_GROUPS:
                    group_name = ph_operator_group_map.get(purchaser_name) or ph_user_group_map.get(purchaser_name, "")
                if group_name in PH_GROUPS and include_ph_purchaser(purchaser_name):
                    row["purchaser_group"] = group_name
                    row["purchaser_name"] = purchaser_name
                    ph_rows.append(row)

            
            op2: Dict[str, Any] = {}
            op_clause2 = ""
            if op_names is not None:
                op_clause2 = f" AND c.principal_name IN ({_in_clause(op_names, op2, 'op')})"
            op2["fund_start"] = fund_start
            op2["fund_end"] = fund_end
            transfer_people = [
                name for name in sorted(PH_SKU_ONLY_PURCHASERS)
                if name not in visible_candidate_names
            ]
            if op_names is not None:
                scoped_ops_for_transfer = {_clean_person_name(name) for name in op_names}
                transfer_people = [name for name in transfer_people if name in scoped_ops_for_transfer]
            ph_only_conditions = []
            if transfer_people:
                transfer_in = _in_clause(transfer_people, op2, "transfer")
                ph_only_conditions.append(f"(c.principal_name IN ({transfer_in}) AND {_ph_purchase_sku_condition('c')})")
            ph_only_where = " OR ".join(ph_only_conditions) or "1=0"
            ph_only_rows = [dict(r) for r in conn.execute(text(f"""
                SELECT t.group_name AS purchaser_group, c.principal_name AS purchaser_name,
                    SUM(CAST(c.amount AS DECIMAL(12,2))) AS total_purchase,
                    SUM(CAST(c.shipping_price AS DECIMAL(12,2))) AS total_shipping,
                    SUM(c.quantity_real) AS total_quantity
                FROM caigoudan c
                LEFT JOIN team_staff_structure t ON c.principal_name = t.shop_staff
                LEFT JOIN amz_shop_list purchase_shop ON CAST(c.sid AS CHAR) = CAST(purchase_shop.sid AS CHAR)
                WHERE c.create_time >= :fund_start AND c.create_time < DATE_ADD(:fund_end, INTERVAL 1 DAY)
                  AND {_valid_purchase_order_condition("c")}
                  AND ({ph_only_where}){op_clause2}
                  {_exclude_precision_purchase_condition('c')}
                  {_non_bt_shop_condition("purchase_shop.Shop_Name")}
                  {_non_bt_purchase_sku_condition("c")}
                GROUP BY t.group_name, c.principal_name
            """), op2).mappings().all()]
            PH_GROUP_OVERRIDE = {"演示人员023": "演示业务组01"}
            for r in ph_only_rows:
                if not include_ph_purchaser(r["purchaser_name"]):
                    continue
                if r["purchaser_name"] in PH_GROUP_OVERRIDE:
                    r["purchaser_group"] = PH_GROUP_OVERRIDE[r["purchaser_name"]]
                ph_rows.append(r)

            existing_display_names = {
                MERGE_TO.get(r["purchaser_name"], r["purchaser_name"])
                for r in ph_rows
            }
            for name, group_name in ph_operator_group_map.items():
                display_name = MERGE_TO.get(name, name)
                if display_name in existing_display_names or not include_ph_purchaser(name):
                    continue
                ph_rows.append({
                    "purchaser_group": group_name,
                    "purchaser_name": name,
                    "total_purchase": 0,
                    "total_shipping": 0,
                    "total_quantity": 0,
                })
                existing_display_names.add(display_name)

            
            bp: Dict[str, Any] = {}
            ph_in_b = _in_clause(PH_GROUPS, bp, "g")
            scope_b = _fund_scope_clause(
                sid_filter, op_names, bp,
                sid_col="s.sid", merch_col="s.Merchandising", prefix="scope",
            )
            bp["fund_start"] = fund_start
            bp["fund_end"] = fund_end
            bal_rows = conn.execute(text(f"""
                SELECT b.id, b.shop_name, b.shop_nation, b.record_date, b.withdraw_amt,
                       b.withdraw_amt_date, s.Merchandising AS merchandising
                FROM amz_shop_balance b
                LEFT JOIN amz_shop_list s ON b.shop_name = s.Shop_Name
                WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph_in_b})', 's.sid')}
                  AND b.withdraw_amt IS NOT NULL AND b.withdraw_amt != '' AND b.withdraw_amt != '0.00'
                  AND b.withdraw_amt_date BETWEEN :fund_start AND :fund_end
                  {_non_bt_shop_condition("b.shop_name")}
                  {scope_b}
            """), bp).mappings().all()
            withdrawal_rows_by_merch: Dict[str, List[Any]] = {}
            for r in bal_rows:
                merch = r["merchandising"] or "未分配"
                withdrawal_rows_by_merch.setdefault(merch, []).append(r)
            withdrawal_map: Dict[str, float] = {
                merch: _sum_shop_balance_withdrawals_cny(rows, rate_map)
                for merch, rows in withdrawal_rows_by_merch.items()
            }
            balance_rows = conn.execute(text(f"""
                SELECT b.id, b.shop_name, b.shop_nation, b.record_date, b.shop_balance,
                       b.ins_datetime, b.up_dateime, s.Merchandising AS merchandising
                FROM amz_shop_balance b
                LEFT JOIN amz_shop_list s ON b.shop_name = s.Shop_Name
                WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph_in_b})', 's.sid')}
                  AND b.record_date <= :fund_end
                  AND b.shop_balance IS NOT NULL
                  {_non_bt_shop_condition("b.shop_name")}
                  {scope_b}
            """), bp).mappings().all()
            shop_balance_map = _latest_shop_balance_map_cny(balance_rows, rate_map, "merchandising")

            
            lp: Dict[str, Any] = {}
            ph_in_l = _in_clause(PH_GROUPS, lp, "g")
            scope_l = _fund_scope_clause(
                sid_filter, op_names, lp,
                sid_col="s.sid", merch_col="s.Merchandising", prefix="scope",
            )
            lp["fund_start"] = fund_start
            lp["fund_end"] = fund_end
            lp["fund_year"] = fund_start.year
            logistics_date_expr = _logistics_plan_business_date_expr("lp")
            log_rows = conn.execute(text(f"""
                SELECT s.Merchandising AS merchandising,
                       SUM(CAST(lp.actual_freight AS DECIMAL(12,2))) AS total_logistics
                FROM logistics_plan lp
                JOIN amz_shop_list s ON lp.shop = s.Shop_Name
                WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph_in_l})', 's.sid')}
                  AND lp.actual_freight REGEXP '^[0-9]+(\\.[0-9]+)?$'
                  AND ({logistics_date_expr} IS NULL OR {logistics_date_expr} BETWEEN :fund_start AND :fund_end)
                  {_non_bt_shop_condition("lp.shop")}
                  {scope_l}
                GROUP BY s.Merchandising
            """), lp).mappings().all()
            logistics_map: Dict[str, int] = {}
            for r in log_rows:
                logistics_map[r["merchandising"]] = _round_int(r["total_logistics"])

            
            cc: Dict[str, Any] = {}
            ph_in_c = _in_clause(PH_GROUPS, cc, "g")
            scope_c = _fund_scope_clause(
                sid_filter, op_names, cc,
                sid_col="s.sid", merch_col="s.Merchandising", prefix="scope",
            )
            cc["fund_start"] = fund_start
            cc["fund_end"] = fund_end
            cc_rows = conn.execute(text(f"""
                SELECT cc.initiator AS name, cc.amount, cc.currency
                FROM ad_credit_card_recharge cc
                INNER JOIN amz_shop_list s ON cc.shop_name = s.Shop_Name
                WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph_in_c})', 's.sid')}
                  AND cc.approval_status = '已同意'
                  AND COALESCE(cc.recharge_date, DATE(cc.create_time)) BETWEEN :fund_start AND :fund_end
                  {_non_bt_shop_condition("cc.shop_name")}
                  {scope_c}
            """), cc).mappings().all()
            credit_card_map: Dict[str, float] = {}
            for r in cc_rows:
                cur = str(r["currency"] or "").upper()
                rate = rate_map.get(cur, 1)
                credit_card_map[r["name"]] = credit_card_map.get(r["name"], 0) + _to_float(r["amount"]) * rate

            raw_list = []
            for r in ph_rows:
                purchase = _to_float(r["total_purchase"])
                shipping = _to_float(r["total_shipping"])
                quantity = _to_int(r["total_quantity"])
                packaging = quantity * 2
                logistics = logistics_map.get(r["purchaser_name"], 0)
                credit_card = _round_int(credit_card_map.get(r["purchaser_name"], 0))
                occupation = _round_int(purchase + shipping + packaging + logistics + credit_card)
                withdrawal = _round_int(withdrawal_map.get(r["purchaser_name"], 0))
                shop_balance = _round_int(shop_balance_map.get(r["purchaser_name"], 0))
                net = occupation - withdrawal - shop_balance
                display_name = MERGE_TO.get(r["purchaser_name"], r["purchaser_name"])
                raw_list.append({
                    "name": display_name, "group": r["purchaser_group"],
                    "purchase": _round_int(purchase), "shipping": _round_int(shipping),
                    "packaging": packaging, "logistics": logistics, "credit_card": credit_card,
                    "quantity": quantity, "occupation": occupation,
                    "withdrawal_cny": withdrawal, "shop_balance_cny": shop_balance,
                    "net_amount": net, "over_limit": net > limit,
                })

            merged: Dict[str, Dict[str, Any]] = {}
            for item in raw_list:
                if item["name"] not in merged:
                    merged[item["name"]] = dict(item)
                else:
                    m = merged[item["name"]]
                    m["purchase"] += item["purchase"]
                    m["shipping"] += item["shipping"]
                    m["packaging"] += item["packaging"]
                    m["logistics"] += item["logistics"]
                    m["credit_card"] = m.get("credit_card", 0) + item.get("credit_card", 0)
                    m["quantity"] += item["quantity"]
                    m["occupation"] += item["occupation"]
                    m["withdrawal_cny"] += item["withdrawal_cny"]
                    m["shop_balance_cny"] = m.get("shop_balance_cny", 0) + item.get("shop_balance_cny", 0)
                    m["net_amount"] += item["net_amount"]
                    m["over_limit"] = m["net_amount"] > limit
            result = list(merged.values())
            for item in result:
                _attach_fund_policy(item)
                _apply_personal_base_fund_limit(item, fund_end)
                _apply_profit_based_fund_limit(
                    item,
                    completed_profit_map.get(item["name"], {}),
                    latest_profit_month,
                    previous_profit_month,
                )
                _apply_ph_opening_occupation(item)
            return result

        if group_type == "jp":
            cp: Dict[str, Any] = {}
            jp_in = _in_clause(JP_GROUPS, cp, "g")
            transferred_ids = ','.join(f"'{sid}'" for sid in PRECISION_REPORTING_SHOPS)
            transferred_name = '演示人员017·精铺'
            team_expr = f"CASE WHEN s.sid IN ({transferred_ids}) THEN '{transferred_name}' ELSE s.Marketing_Team END"
            visible_transferred = [sid for sid in PRECISION_REPORTING_SHOPS
                                   if sid_filter is None or sid in {str(value) for value in sid_filter}]
            complete_transferred_scope = len(visible_transferred) == len(PRECISION_REPORTING_SHOPS)
            
            
            rows = conn.execute(text(f"""
                SELECT t.group_name AS purchaser_group,
                    SUM(CAST(c.amount AS DECIMAL(10,2))) AS total_purchase,
                    SUM(CAST(c.shipping_price AS DECIMAL(10,2))) AS total_shipping,
                    SUM(c.quantity_real) AS total_quantity
                FROM caigoudan c
                LEFT JOIN team_staff_structure t ON c.principal_name = t.shop_staff
                LEFT JOIN amz_shop_list purchase_shop ON CAST(c.sid AS CHAR) = CAST(purchase_shop.sid AS CHAR)
                WHERE c.create_time >= '2026-01-01'
                  AND {_valid_purchase_order_condition("c")}
                  AND t.group_name IN ({jp_in})
                  AND (c.sid IS NULL OR c.sid NOT IN ({transferred_ids}))
                  AND NOT {_zyl_unassigned_precision_purchase_condition('c')}
                  {_non_bt_shop_condition("purchase_shop.Shop_Name")}
                  {_non_bt_purchase_sku_condition("c")}
                GROUP BY t.group_name
                ORDER BY total_purchase DESC
            """), cp).mappings().all()
            rows = list(rows)
            if visible_transferred:
                partial_params = {'fund_start': fund_start, 'fund_end': fund_end}
                partial_ids = _in_clause(visible_transferred, partial_params, 'partial_sid')
                
                
                confirmed_scope = (_zyl_unassigned_precision_purchase_condition('c')
                                   if complete_transferred_scope else '1=0')
                partial = conn.execute(text(f"""
                    SELECT SUM(c.amount) AS total_purchase,
                           SUM(c.shipping_price) AS total_shipping,
                           SUM(c.quantity_real) AS total_quantity
                    FROM caigoudan c
                    WHERE (c.sid IN ({partial_ids}) OR {confirmed_scope})
                      AND c.create_time >= :fund_start AND c.create_time < DATE_ADD(:fund_end, INTERVAL 1 DAY)
                      AND {_valid_purchase_order_condition('c')}
                      {_non_bt_purchase_sku_condition('c')}
                """), partial_params).mappings().one()
                rows.append({**partial, 'purchaser_group': transferred_name})

            bp: Dict[str, Any] = {}
            jp_in_b = _in_clause(JP_GROUPS, bp, "g")
            scope_b = _sid_in_clause(sid_filter, bp, "s.sid", "scope")
            bal_rows = conn.execute(text(f"""
                SELECT b.id, b.shop_name, b.shop_nation, b.record_date, b.withdraw_amt,
                       b.withdraw_amt_date, {team_expr} AS team
                FROM amz_shop_balance b
                LEFT JOIN amz_shop_list s ON b.shop_name = s.Shop_Name
                WHERE {reporting_filter('jp', f's.Marketing_Team IN ({jp_in_b})', 's.sid')}
                  AND b.withdraw_amt IS NOT NULL AND b.withdraw_amt != '' AND b.withdraw_amt != '0.00'
                  {_non_bt_shop_condition("b.shop_name")}
                  {scope_b}
            """), bp).mappings().all()
            withdrawal_rows_by_team: Dict[str, List[Any]] = {}
            for r in bal_rows:
                team = r["team"] or "未分配"
                withdrawal_rows_by_team.setdefault(team, []).append(r)
            withdrawal_map: Dict[str, float] = {
                team: _sum_shop_balance_withdrawals_cny(rows, rate_map)
                for team, rows in withdrawal_rows_by_team.items()
            }
            balance_rows = conn.execute(text(f"""
                SELECT b.id, b.shop_name, b.shop_nation, b.record_date, b.shop_balance,
                       b.ins_datetime, b.up_dateime, {team_expr} AS team
                FROM amz_shop_balance b
                LEFT JOIN amz_shop_list s ON b.shop_name = s.Shop_Name
                WHERE {reporting_filter('jp', f's.Marketing_Team IN ({jp_in_b})', 's.sid')}
                  AND b.record_date <= :fund_end
                  AND b.shop_balance IS NOT NULL
                  {_non_bt_shop_condition("b.shop_name")}
                  {scope_b}
            """), {**bp, "fund_end": fund_end}).mappings().all()
            shop_balance_map = _latest_shop_balance_map_cny(balance_rows, rate_map, "team")

            tp: Dict[str, Any] = {}
            jp_in_t = _in_clause(JP_GROUPS, tp, "g")
            scope_t = _sid_in_clause(sid_filter, tp, "s.sid", "scope")
            tx_rows = conn.execute(text(f"""
                SELECT t.receive_currency, (t.receive_amount - COALESCE(t.fee, 0)) AS net_receive, {team_expr} AS team
                FROM transaction_records t
                JOIN amz_shop_list s ON t.store_tag = s.Shop_Name
                WHERE {reporting_filter('jp', f's.Marketing_Team IN ({jp_in_t})', 's.sid')}
                  AND t.receive_amount IS NOT NULL AND t.receive_amount > 0
                  {_non_bt_shop_condition("t.store_tag")}
                  {scope_t}
            """), tp).mappings().all()
            for r in tx_rows:
                team = r["team"] or "未分配"
                cur = _CURRENCY_NAME_MAP.get(r["receive_currency"], "GBP")
                rate = rate_map.get(cur, 1)
                withdrawal_map[team] = withdrawal_map.get(team, 0) + _to_float(r["net_receive"]) * rate

            lp: Dict[str, Any] = {}
            jp_in_l = _in_clause(JP_GROUPS, lp, "g")
            scope_l = _sid_in_clause(sid_filter, lp, "s.sid", "scope")
            lp["fund_start"] = fund_start
            lp["fund_end"] = fund_end
            lp["fund_year"] = fund_start.year
            logistics_date_expr = _logistics_plan_business_date_expr("lp")
            log_rows = conn.execute(text(f"""
                SELECT {team_expr} AS team,
                       SUM(CAST(lp.actual_freight AS DECIMAL(12,2))) AS total_logistics
                FROM logistics_plan lp
                JOIN amz_shop_list s ON lp.shop = s.Shop_Name
                WHERE {reporting_filter('jp', f's.Marketing_Team IN ({jp_in_l})', 's.sid')}
                  AND lp.actual_freight REGEXP '^[0-9]+(\\.[0-9]+)?$'
                  AND ({logistics_date_expr} IS NULL OR {logistics_date_expr} BETWEEN :fund_start AND :fund_end)
                  {_non_bt_shop_condition("lp.shop")}
                  {scope_l}
                GROUP BY {team_expr}
            """), lp).mappings().all()
            logistics_map: Dict[str, int] = {}
            for r in log_rows:
                logistics_map[r["team"]] = _round_int(r["total_logistics"])

            result = []
            for r in rows:
                purchase = _to_float(r["total_purchase"])
                shipping = _to_float(r["total_shipping"])
                quantity = _to_int(r["total_quantity"])
                packaging = quantity * 2
                logistics = logistics_map.get(r["purchaser_group"], 0)
                occupation = _round_int(purchase + shipping + packaging + logistics)
                withdrawal = _round_int(withdrawal_map.get(r["purchaser_group"], 0))
                shop_balance = _round_int(shop_balance_map.get(r["purchaser_group"], 0))
                net = occupation - withdrawal - shop_balance
                result.append({
                    "name": r["purchaser_group"], "group": r["purchaser_group"],
                    "purchase": _round_int(purchase), "shipping": _round_int(shipping),
                    "packaging": packaging, "logistics": logistics, "quantity": quantity,
                    "occupation": occupation, "withdrawal_cny": withdrawal,
                    "shop_balance_cny": shop_balance,
                    "net_amount": net, "over_limit": False,
                })
            for item in result:
                _attach_fund_policy(item)
                if item['name'] == transferred_name:
                    item.update(
                        fund_scope_status='complete' if complete_transferred_scope else 'partial',
                        fund_scope_note='未填店铺采购按已确认规则：SKU含PH归铺货，其余归精铺；已指定店铺采购保留原归属。',
                        scope_shops=[PRECISION_REPORTING_SHOPS[sid] for sid in visible_transferred])
                    if not complete_transferred_scope:
                        item.update(occupation=None, net_amount=None, over_limit=False,
                                    fund_scope_note='仅可见部分精铺店铺，未指定店铺的精铺采购不按店铺分摊，暂不计入总计。')
            return result

        return []






def _table_exists(conn, table_name: str) -> bool:
    row = conn.execute(text("SHOW TABLES LIKE :table_name"), {"table_name": table_name}).first()
    return bool(row)


def _empty_dev_daily_payload(extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = {"enabled": True, "days": [], "done": [], "plan": [], "todayIdx": -1}
    if extra:
        payload.update(extra)
    return payload


def _build_dev_daily_payload(
    series: Dict[str, Any],
    people: Optional[List[str]] = None,
    ref_date: Optional[date] = None,
    weekly_target: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if people is not None and len(people) == 0:
        return _empty_dev_daily_payload({"people": []})
    raw_daily = series.get("daily") or {}
    if people is None:
        daily = raw_daily
    else:
        daily = {}
        by_person = series.get("by_person") or {}
        for name in people:
            for d, v in (by_person.get(name) or {}).items():
                row = daily.setdefault(d, {"plan": 0, "done": 0})
                row["plan"] += _to_int(v.get("plan"))
                row["done"] += _to_int(v.get("done"))

    today = ref_date or datetime.now().date()
    today_str = _ymd(today)
    tw_s, tw_e = _iso_week_range(today)
    lw_s, lw_e = _iso_week_range(today - timedelta(days=7))
    week_plan = _sum_daily(daily, tw_s, tw_e, "plan")
    if weekly_target and weekly_target.get("this_week") is not None:
        week_plan = _to_int(weekly_target.get("this_week"))

    cutoff_str = _ymd(today - timedelta(days=13))
    win = sorted(d for d in daily.keys() if cutoff_str <= d <= today_str)
    days = [f"{int(d[5:7])}/{int(d[8:10])}" for d in win]
    plan = [_to_int(daily[d].get("plan")) for d in win]
    done = [_to_int(daily[d].get("done")) for d in win]

    people_daily: Dict[str, Dict[str, Dict[str, int]]] = {}
    if people is not None:
        by_person = series.get("by_person") or {}
        for name in people:
            people_daily[name] = {}
            for d in win:
                v = (by_person.get(name) or {}).get(d) or {}
                people_daily[name][d] = {"plan": _to_int(v.get("plan")), "done": _to_int(v.get("done"))}

    group_daily: Dict[str, Dict[str, Dict[str, int]]] = {}
    if people is None:
        groups = [*PH_GROUPS, "emag"]
        seen = {_normalize_dev_group(g) for g in groups}
        by_group = series.get("by_group") or {}
        for group in by_group.keys():
            ng = _normalize_dev_group(group)
            if ng not in seen:
                seen.add(ng)
                groups.append(ng)
        for group in groups:
            group_daily[group] = {}
            by_date = by_group.get(group) or {}
            for d in win:
                v = by_date.get(d) or {}
                group_daily[group][d] = {"plan": _to_int(v.get("plan")), "done": _to_int(v.get("done"))}

    
    
    
    today_idx = win.index(today_str) if today_str in win else len([d for d in win if d < today_str])
    yest = today - timedelta(days=1)
    yest_str = _ymd(yest)
    today_plan = _to_int(daily.get(today_str, {}).get("plan"))
    yesterday_plan = _to_int(daily.get(yest_str, {}).get("plan"))
    kpi = {
        "today_done": _to_int(daily.get(today_str, {}).get("done")),
        "today_plan": today_plan,
        "yesterday_done": _to_int(daily.get(yest_str, {}).get("done")),
        "yesterday_plan": yesterday_plan,
        "yesterday_label": f"{yest.month}/{yest.day}",
        "week_done": _sum_daily(daily, tw_s, tw_e, "done"),
        "week_plan": week_plan,
        "last_week_done": _sum_daily(daily, lw_s, lw_e, "done"),
        "last_week_plan": _sum_daily(daily, lw_s, lw_e, "plan"),
    }
    return {
        "enabled": True,
        "dateKeys": win,
        "todayKey": today_str,
        "days": days,
        "done": done,
        "plan": plan,
        "todayIdx": today_idx,
        "kpi": kpi,
        "people": people,
        "peopleDaily": people_daily,
        "groupDaily": group_daily,
        "fetched_at_iso": series.get("fetched_at_iso"),
    }


def _load_dev_daily_series(conn, allowed_people: Optional[List[str]] = None, lookback_days: int = 35) -> Optional[Dict[str, Any]]:
    if not _table_exists(conn, "product_dev_daily"):
        return None
    params: Dict[str, Any] = {"lookback": lookback_days}
    group_in = _in_clause(PRODUCT_DEV_GROUPS, params, "devg")
    people_sql = ""
    if allowed_people is not None:
        if not allowed_people:
            return {"daily": {}, "by_person": {}, "by_group": {}, "fetched_at_iso": None}
        people_sql = f" AND person_name IN ({_in_clause(allowed_people, params, 'devp')})"

    plan_rows = conn.execute(text(f"""
        SELECT DATE_FORMAT(date, '%Y-%m-%d') AS d,
               person_name,
               group_name,
               SUM(plan_count) AS plan,
               SUM(done_count) AS done_seed
        FROM product_dev_daily
        WHERE date >= CURDATE() - INTERVAL :lookback DAY
          AND date <= CURDATE() + INTERVAL 14 DAY
          AND group_name IN ({group_in})
          {people_sql}
        GROUP BY d, person_name, group_name
        ORDER BY d, person_name, group_name
    """), params).mappings().all()

    ph_params: Dict[str, Any] = {}
    ph_in = _in_clause(PH_GROUPS, ph_params, "phg")
    people_filter = ""
    if allowed_people is not None:
        people_filter = f" AND Merchandising IN ({_in_clause(allowed_people, ph_params, 'php')})"
    ph_people_rows = conn.execute(text(f"""
        SELECT DISTINCT Merchandising AS name, Marketing_Team AS group_name
        FROM amz_shop_list
        WHERE {reporting_filter('ph', f'Marketing_Team IN ({ph_in})', 'sid')}
          AND Merchandising IS NOT NULL
          AND Merchandising <> ''
          {people_filter}
    """), ph_params).mappings().all()

    person_group: Dict[str, str] = {}
    for row in ph_people_rows:
        if row["name"] and row["group_name"] and row["name"] not in person_group:
            person_group[row["name"]] = row["group_name"]
    for row in plan_rows:
        if row["person_name"] and row["group_name"] and row["person_name"] not in person_group:
            person_group[row["person_name"]] = row["group_name"]
    allowed_set = set(allowed_people) if allowed_people is not None else None
    extra_people = [
        row for row in EXTRA_PRODUCT_DEV_PEOPLE
        if allowed_set is None or row["name"] in allowed_set or row["owner"] in allowed_set
    ]
    for row in extra_people:
        if row["name"] and row["group_name"] and row["name"] not in person_group:
            person_group[row["name"]] = row["group_name"]

    plan_people = [r["person_name"] for r in plan_rows if r["person_name"]]
    dev_people = sorted(set([
        *plan_people,
        *[r["name"] for r in ph_people_rows if r["name"]],
        *[r["name"] for r in extra_people if r["name"]],
    ]))
    done_by_person_date: Dict[tuple[str, str], int] = {}
    use_done_seed = True
    if dev_people:
        try:
            dp: Dict[str, Any] = {"lookback": lookback_days}
            people_in = _in_clause(dev_people, dp, "donep")
            done_rows = conn.execute(text(f"""
                SELECT DATE_FORMAT(DATE(FROM_UNIXTIME(create_time)), '%Y-%m-%d') AS d,
                       product_developer AS person_name,
                       COUNT(*) AS done
                FROM productList
                WHERE sku NOT LIKE '%-%'
                  AND sku LIKE '%PH%'
                  AND product_developer IN ({people_in})
                  AND create_time >= UNIX_TIMESTAMP(CURDATE() - INTERVAL :lookback DAY)
                  AND create_time < UNIX_TIMESTAMP(CURDATE() + INTERVAL 1 DAY)
                GROUP BY d, product_developer
                ORDER BY d, product_developer
            """), dp).mappings().all()
            done_by_person_date = {
                (r["person_name"], r["d"]): _to_int(r["done"])
                for r in done_rows
                if r["person_name"] and r["d"]
            }
            use_done_seed = False
        except Exception as exc:
            print(f"[mwkj2] productList 开品完成数读取失败,回退 product_dev_daily.done_count: {exc}")

    meta = conn.execute(text(f"""
        SELECT DATE_FORMAT(MAX(fetched_at), '%Y-%m-%d %H:%i:%s') AS fetched_at_iso
        FROM product_dev_daily
        WHERE group_name IN ({group_in})
    """), params).mappings().first()

    daily: Dict[str, Dict[str, int]] = {}
    by_person: Dict[str, Dict[str, Dict[str, int]]] = {}
    by_group: Dict[str, Dict[str, Dict[str, int]]] = {}
    consumed_done_keys = set()
    for row in plan_rows:
        d = row["d"]
        person = row["person_name"]
        group = _normalize_dev_group(row["group_name"])
        plan = _to_int(row["plan"])
        done = _to_int(row["done_seed"]) if use_done_seed else 0
        if (person, d) in done_by_person_date:
            done = done_by_person_date[(person, d)]
            consumed_done_keys.add((person, d))
        daily_row = daily.setdefault(d, {"plan": 0, "done": 0})
        daily_row["plan"] += plan
        daily_row["done"] += done
        by_person.setdefault(person, {})[d] = {"plan": plan, "done": done}
        group_row = by_group.setdefault(group, {}).setdefault(d, {"plan": 0, "done": 0})
        group_row["plan"] += plan
        group_row["done"] += done
    for (person, d), done in done_by_person_date.items():
        if (person, d) in consumed_done_keys:
            continue
        group = _normalize_dev_group(person_group.get(person))
        daily_row = daily.setdefault(d, {"plan": 0, "done": 0})
        daily_row["done"] += done
        by_person.setdefault(person, {})[d] = {"plan": 0, "done": done}
        group_row = by_group.setdefault(group, {}).setdefault(d, {"plan": 0, "done": 0})
        group_row["done"] += done

    return {
        "fetched_at_iso": meta["fetched_at_iso"] if meta else None,
        "source": "mysql product_dev_daily + productList",
        "daily": daily,
        "by_person": by_person,
        "by_group": by_group,
    }


def _dev_target_weekly_cache_paths() -> List[Path]:
    paths: List[Path] = []
    env_path = os.getenv("MWKJ2_DEV_TARGET_WEEKLY_CACHE")
    if env_path:
        paths.append(Path(env_path))
    backend_dir = Path(__file__).resolve().parents[1]
    paths.extend([
        backend_dir / "mwkj2_app" / "temp" / "dev_target_weekly.json",
        backend_dir / "temp" / "dev_target_weekly.json",
        Path(r"E:\html\mwkj2\temp\dev_target_weekly.json"),
    ])
    return paths


def _parse_dev_week_label(label: Optional[str]) -> Optional[tuple[str, str]]:
    if not label:
        return None
    m = re.search(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})\s*[-~]\s*(\d{4})[/-](\d{1,2})[/-](\d{1,2})", str(label))
    if not m:
        return None
    try:
        s = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        e = date(int(m.group(4)), int(m.group(5)), int(m.group(6)))
    except ValueError:
        return None
    return _ymd(s), _ymd(e)


def _dev_week_pack_matches(pack: Optional[Dict[str, Any]], start: str, end: str) -> bool:
    parsed = _parse_dev_week_label((pack or {}).get("label"))
    return parsed == (start, end)


def _read_dev_target_weekly_cache(people: Optional[List[str]]) -> Optional[Dict[str, Any]]:
    people_set = set(people) if people else None
    today = datetime.now().date()
    tw_s, tw_e = _iso_week_range(today)
    lw_s, lw_e = _iso_week_range(today - timedelta(days=7))
    for path in _dev_target_weekly_cache_paths():
        if not path.exists():
            continue
        try:
            cache = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue

        def sum_pack(pack):
            if not pack:
                return None
            per_person = pack.get("per_person") or {}
            if per_person:
                total = 0
                for name, value in per_person.items():
                    if people_set is not None:
                        if name not in people_set:
                            continue
                    total += _to_int(value)
                return total
            return _to_int(pack.get("total"))

        this_pack = cache.get("this_week")
        last_pack = cache.get("last_week")
        packs = [p for p in (this_pack, last_pack) if p]
        current_pack = next((p for p in packs if _dev_week_pack_matches(p, tw_s, tw_e)), None)
        previous_pack = next((p for p in packs if _dev_week_pack_matches(p, lw_s, lw_e)), None)
        return {
            "this_week": sum_pack(current_pack),
            "last_week": sum_pack(previous_pack),
            "this_week_label": (current_pack or {}).get("label"),
            "last_week_label": (previous_pack or {}).get("label"),
            "fetched_at_iso": cache.get("fetched_at_iso"),
            "source": cache.get("source") or str(path),
        }
    return None


def _read_dev_target_weekly_db(conn, people: Optional[List[str]]) -> Optional[Dict[str, Any]]:
    if not _table_exists(conn, "product_dev_weekly_target"):
        return None
    today = datetime.now().date()
    tw_s, tw_e = _iso_week_range(today)
    lw_s, lw_e = _iso_week_range(today - timedelta(days=7))
    params: Dict[str, Any] = {"tw_s": tw_s, "lw_s": lw_s}
    if people is not None:
        if not people:
            return {
                "this_week": 0,
                "last_week": 0,
                "this_week_label": f"{tw_s} ~ {tw_e}",
                "last_week_label": f"{lw_s} ~ {lw_e}",
                "fetched_at_iso": None,
                "source": "mysql product_dev_weekly_target",
            }
        people_sql = f" AND person_name IN ({_in_clause(people, params, 'devwp')})"
    else:
        people_sql = ""
    rows = conn.execute(text(f"""
        SELECT
            CASE
                WHEN week_start = :tw_s THEN 'this_week'
                WHEN week_start = :lw_s THEN 'last_week'
            END AS week_key,
            week_label,
            SUM(weekly_target) AS total,
            DATE_FORMAT(MAX(fetched_at), '%Y-%m-%d %H:%i:%s') AS fetched_at_iso,
            MAX(source) AS source
        FROM product_dev_weekly_target
        WHERE week_start IN (:tw_s, :lw_s)
          {people_sql}
        GROUP BY week_key, week_label
    """), params).mappings().all()
    if not rows:
        return None
    out: Dict[str, Any] = {
        "this_week": None,
        "last_week": None,
        "this_week_label": None,
        "last_week_label": None,
        "fetched_at_iso": None,
        "source": "mysql product_dev_weekly_target",
    }
    for row in rows:
        if row["week_key"] == "this_week":
            out["this_week"] = _to_int(row["total"])
            out["this_week_label"] = row["week_label"]
        elif row["week_key"] == "last_week":
            out["last_week"] = _to_int(row["total"])
            out["last_week_label"] = row["week_label"]
        if row["fetched_at_iso"]:
            out["fetched_at_iso"] = row["fetched_at_iso"]
        if row["source"]:
            out["source"] = row["source"]
    return out


def _allowed_dev_people(conn, sid_filter) -> Optional[List[str]]:
    if sid_filter is None:
        return None
    if sid_filter == []:
        return []
    params: Dict[str, Any] = {}
    ph_in = _in_clause(PH_GROUPS, params, "team")
    scope = _sid_in_clause(sid_filter, params, "sid", "scope")
    rows = conn.execute(text(f"""
        SELECT DISTINCT name FROM (
            SELECT Merchandising AS name FROM amz_shop_list
              WHERE {reporting_filter('ph', f'Marketing_Team IN ({ph_in})', 'sid')}
                AND Merchandising IS NOT NULL AND Merchandising <> ''
                {scope}
            UNION
            SELECT person_in_charge AS name FROM amz_shop_list
              WHERE {reporting_filter('ph', f'Marketing_Team IN ({ph_in})', 'sid')}
                AND person_in_charge IS NOT NULL AND person_in_charge <> ''
                {scope}
        ) t
    """), params).mappings().all()
    people = [r["name"] for r in rows if r["name"]]
    return sorted(set(people))


def _clean_dev_people(values: Optional[List[Any]]) -> List[str]:
    seen = set()
    out: List[str] = []
    for value in values or []:
        name = str(value or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def _merge_dev_people_scope(
    allowed_people: Optional[List[str]],
    selected_people: Optional[List[str]],
) -> Optional[List[str]]:
    if selected_people is None:
        return None if allowed_people is None else _clean_dev_people(allowed_people)
    selected = _clean_dev_people(selected_people)
    if allowed_people is None:
        return selected
    allowed = set(_clean_dev_people(allowed_people))
    return [name for name in selected if name in allowed]


def _owner_dev_people(conn, sid_filter, owner_name: Optional[str]) -> Optional[List[str]]:
    owner = _norm_filter(owner_name)
    if not owner:
        return None
    if sid_filter == []:
        return []
    params: Dict[str, Any] = {"owner": owner}
    ph_in = _in_clause(PH_GROUPS, params, "devowner")
    scope = _sid_in_clause(sid_filter, params, "s.sid", "devownerscope")
    rows = conn.execute(text(f"""
        SELECT TRIM(s.Merchandising) AS name
        FROM amz_shop_list s
        WHERE s.person_in_charge = :owner
          AND {reporting_filter('ph', f's.Marketing_Team IN ({ph_in})', 's.sid')}
          AND TRIM(COALESCE(s.Merchandising, '')) <> ''
          {scope}
        UNION
        SELECT TRIM(s.Merchandising) AS name
        FROM amz_shop_list s
        WHERE TRIM(s.Merchandising) = :owner
          AND {reporting_filter('ph', f's.Marketing_Team IN ({ph_in})', 's.sid')}
          AND TRIM(COALESCE(s.Merchandising, '')) <> ''
          {scope}
    """), params).mappings().all()
    people = [r["name"] for r in rows if r["name"]]
    for row in EXTRA_PRODUCT_DEV_PEOPLE:
        if row.get("owner") == owner or row.get("name") == owner:
            people.append(row.get("name"))
    return _clean_dev_people(people)


@router.get("/product-dev-daily")
@cached_endpoint()
def product_dev_daily(
    group_type: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if group_type != "ph":
        return {"enabled": False}
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        people = _merge_dev_people_scope(
            _allowed_dev_people(conn, sid_filter),
            _owner_dev_people(conn, sid_filter, person),
        )
        series = _load_dev_daily_series(conn, people)
        weekly_target = _read_dev_target_weekly_db(conn, people) or _read_dev_target_weekly_cache(people)
    if not series:
        return _empty_dev_daily_payload()
    return _build_dev_daily_payload(series, people, weekly_target=weekly_target)






@router.get("/product-dev-stats")
@cached_endpoint()
def product_dev_stats(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    period: str = 'week',
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if group_type != "ph":
        return {"enabled": False,
                "dev": {"yesterday": 0, "this_week": 0, "last_week": 0},
                "upload": {"yesterday": 0, "this_week": 0, "last_week": 0}}
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if shop:
            selected = conn.execute(text('SELECT DISTINCT sid FROM amz_shop_list WHERE Shop_Name=:shop'), {'shop': shop}).scalars().all()
            selected = {str(s) for s in selected}
            sid_filter = sorted(selected if sid_filter is None else selected.intersection(str(s) for s in sid_filter))
        
        def up_count(where_extra):
            p: Dict[str, Any] = {}
            ph_in = _in_clause(PH_GROUPS, p, "g")
            scope = _sid_in_clause(sid_filter, p, "sid", "scope")
            if shop:
                scope += ' AND shop_name=:selected_shop'
                p['selected_shop'] = shop
            if sid_filter == []:
                return 0
            row = conn.execute(text(f"""
                SELECT COUNT(DISTINCT sid, asin) n FROM new_arrival_monitoring_history
                WHERE {where_extra} AND {reporting_filter('ph', f'group_name IN ({ph_in})', 'sid')} {scope}
            """), p).mappings().first()
            return _to_int(row["n"]) if row else 0

        up_yest = up_count("shelf_time >= CURDATE() - INTERVAL 1 DAY AND shelf_time < CURDATE()")
        if period == 'month':
            up_this = up_count("shelf_time >= DATE_FORMAT(CURDATE(), '%Y-%m-01') AND shelf_time < CURDATE()")
            up_last = up_count("shelf_time >= DATE_FORMAT(CURDATE() - INTERVAL 1 MONTH, '%Y-%m-01') AND shelf_time < DATE_FORMAT(CURDATE(), '%Y-%m-01')")
            people = _allowed_dev_people(conn, sid_filter)
            series = _load_dev_daily_series(conn, people, lookback_days=65)
            today = date.today()
            month_start = today.replace(day=1)
            last_end = month_start - timedelta(days=1)
            daily = (series or {}).get('daily', {})
            dev = {'yesterday': _sum_daily(daily, _ymd(today-timedelta(days=1)), _ymd(today-timedelta(days=1)), 'done') if series else None,
                   'this_month': _sum_daily(daily, _ymd(month_start), _ymd(today-timedelta(days=1)), 'done') if series else None,
                   'last_month': _sum_daily(daily, _ymd(last_end.replace(day=1)), _ymd(last_end), 'done') if series else None}
            return {'enabled': True, 'dev': dev, 'upload': {'yesterday': up_yest, 'this_month': up_this, 'last_month': up_last},
                    'asOf': _ymd(today-timedelta(days=1))}
        up_this = up_count("YEARWEEK(shelf_time,1) = YEARWEEK(CURDATE(),1)")
        up_last = up_count("YEARWEEK(shelf_time,1) = YEARWEEK(CURDATE(),1) - 1")

        
        mp: Dict[str, Any] = {}
        ph_in_m = _in_clause(PH_GROUPS, mp, "g1")
        ph_in_m2 = _in_clause(PH_GROUPS, mp, "g2")
        scope_m = _sid_in_clause(sid_filter, mp, "sid", "scope")
        member_count = 0
        if sid_filter != []:
            mrow = conn.execute(text(f"""
                SELECT COUNT(*) n FROM (
                    SELECT DISTINCT name FROM (
                        SELECT Merchandising AS name FROM amz_shop_list
                          WHERE {reporting_filter('ph', f'Marketing_Team IN ({ph_in_m})', 'sid')} AND Merchandising IS NOT NULL AND Merchandising<>'' {scope_m}
                        UNION
                        SELECT person_in_charge AS name FROM amz_shop_list
                          WHERE {reporting_filter('ph', f'Marketing_Team IN ({ph_in_m2})', 'sid')} AND person_in_charge IS NOT NULL AND person_in_charge<>'' {scope_m}
                    ) t
                ) z
            """), mp).mappings().first()
            member_count = _to_int(mrow["n"]) if mrow else 0

        allowed_people = _allowed_dev_people(conn, sid_filter)
        series = _load_dev_daily_series(conn, allowed_people)
        weekly_target = _read_dev_target_weekly_db(conn, allowed_people) or _read_dev_target_weekly_cache(allowed_people)
        dev_payload = (
            _build_dev_daily_payload(series, allowed_people, weekly_target=weekly_target)
            if series else _empty_dev_daily_payload()
        )
        kpi = dev_payload.get("kpi") or {}
        today = datetime.now().date()
        tw_s, tw_e = _iso_week_range(today)
        lw_s, lw_e = _iso_week_range(today - timedelta(days=7))
        dev_stats = {
            "yesterday": _to_int(kpi.get("yesterday_done")),
            "this_week": _to_int(kpi.get("week_done")),
            "last_week": _to_int(kpi.get("last_week_done")),
        }
        target = None
        if series:
            current_week_plan = kpi.get("week_plan")
            target = {
                "this_week": _to_int(current_week_plan) if current_week_plan is not None and _to_int(current_week_plan) > 0 else None,
                "last_week": _to_int(kpi.get("last_week_plan")),
                "this_week_label": (weekly_target or {}).get("this_week_label") or f"{tw_s} ~ {tw_e}",
                "last_week_label": f"{lw_s} ~ {lw_e}",
                "fetched_at_iso": (weekly_target or {}).get("fetched_at_iso") or series.get("fetched_at_iso"),
            }

    return {
        "enabled": True,
        "dev": dev_stats,
        "upload": {"yesterday": up_yest, "this_week": up_this, "last_week": up_last},
        "target": target,
        "member_count": member_count,
    }


@router.get("/emag-bi-summary")
@cached_endpoint()
def emag_bi_summary(current_user: User = Depends(get_current_active_user), weekly_report: bool = False):
    ron_cny = _to_float(os.getenv("EMAG_RON_CNY", "1.55")) or 1.55
    ron_usd = _to_float(os.getenv("EMAG_RON_USD", "0.226")) or 0.226
    bgn_cny = _to_float(os.getenv("EMAG_BGN_CNY", "3.97")) or 3.97
    bgn_usd = _to_float(os.getenv("EMAG_BGN_USD", "0.584")) or 0.584
    eur_cny = _to_float(os.getenv("EMAG_EUR_CNY", "7.767")) or 7.767
    eur_usd = _to_float(os.getenv("EMAG_EUR_USD", "1.142")) or 1.142
    huf_cny = _to_float(os.getenv("EMAG_HUF_CNY", "0.0217")) or 0.0217
    huf_usd = _to_float(os.getenv("EMAG_HUF_USD", "0.0032")) or 0.0032
    comm = _to_float(os.getenv("EMAG_COMMISSION_RATE", "0.20")) or 0.20
    fbe_ron = _to_float(os.getenv("EMAG_RON_FBE_FEE", os.getenv("EMAG_FBE_FEE", "4.20"))) or 4.20
    fbe_bgn = _to_float(os.getenv("EMAG_BGN_FBE_FEE", os.getenv("EMAG_BG_FBE_FEE", "1.65"))) or 1.65
    fbe_eur = _to_float(os.getenv("EMAG_EUR_FBE_FEE", os.getenv("EMAG_BG_FBE_FEE", "0.85"))) or 0.85
    fbe_huf = _to_float(os.getenv("EMAG_HUF_FBE_FEE", "300")) or 300
    pack = _to_float(os.getenv("EMAG_PACK_FEE", "2.00")) or 2.00
    freight_rate = 60.0
    freight_multiplier = 1.1
    account = os.getenv("EMAG_ACCOUNT_NAME", "Wear wag")
    operator = os.getenv("EMAG_OPERATOR_NAME", "演示人员003")

    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = today - timedelta(days=1)
    report_start = today - timedelta(days=28)
    weekly = [
        {
            "start_date": _fmt_date(report_start + timedelta(days=i * 7)),
            "end_date": _fmt_date(report_start + timedelta(days=i * 7 + 6)),
            "units": 0, "sales_usd": 0, "sales_cny": 0, "profit_cny": 0,
            "sales_native_by_currency": {}, "sales_native_text": "0", "margin_pct": 0,
        }
        for i in range(4)
    ]
    empty = {
        "group": "emag", "operator": operator, "account": account, "sites": ["eMAG.ro"],
        "units_total": 0, "units_7d": 0, "units_daily_avg": 0,
        "yesterday_date": _fmt_date(_yesterday()),
        "units_yesterday": 0, "sales_usd_yesterday": 0, "profit_cny_yesterday": 0,
        "sales_native_total": 0, "sales_native_by_currency": {}, "sales_native_text": "0",
        "sales_cny_total": 0, "sales_ron_total": 0, "sales_usd_total": 0, "sales_usd_7d": 0,
        "profit_cny_total": 0, "profit_cny_7d": 0, "margin_pct": 0,
        "active_listing_count": None, "active_listing_source": "missing_emag_listing_snapshot",
        "sold_product_count": 0,
        "first_sale_date": None, "days_since_first_sale": None,
        "trend_7d": [], "daily": [], "by_product": [],
        "report_start_date": _fmt_date(report_start),
        "report_end_date": _fmt_date(yesterday), "weekly": weekly,
        "params": {
            "RON_CNY": ron_cny, "RON_USD": ron_usd,
            "BGN_CNY": bgn_cny, "BGN_USD": bgn_usd,
            "EUR_CNY": eur_cny, "EUR_USD": eur_usd,
            "HUF_CNY": huf_cny, "HUF_USD": huf_usd,
            "COMM": comm, "FBE": fbe_ron, "FBE_RON": fbe_ron,
            "FBE_BGN": fbe_bgn, "FBE_EUR": fbe_eur, "FBE_HUF": fbe_huf,
            "PACK": pack,
        },
    }

    d7 = today - timedelta(days=7 if weekly_report else 6)
    eng = _get_engine()
    try:
        with connect_with_retry(eng) as conn:
            rows = conn.execute(text("""
                SELECT i.site, DATE(i.order_date) AS d, i.part_number, i.name, i.sale_price, i.quantity,
                       COALESCE(i.currency, o.currency) currency,
                       m.cg_price, m.gross_weight, m.product_name
                FROM emag_order_items i
                LEFT JOIN emag_orders o
                  ON o.site = i.site AND o.order_id = i.order_id
                LEFT JOIN listing_product_master m
                  ON m.sku = i.part_number COLLATE utf8mb4_0900_ai_ci
                WHERE i.account = :account AND i.order_status <> 0
            """), {"account": account}).mappings().all()
    except Exception:
        if weekly_report:
            raise HTTPException(status_code=503, detail="eMAG 周报数据暂不可用")
        return empty

    def r2(v: Any) -> float:
        return round(_to_float(v) * 100) / 100

    def currency_cfg(currency: Any) -> Dict[str, Any]:
        cur = str(currency or "RON").strip().upper()
        if cur == "BGN":
            return {"currency": "BGN", "cny": bgn_cny, "usd": bgn_usd, "fbe": fbe_bgn}
        if cur == "EUR":
            return {"currency": "EUR", "cny": eur_cny, "usd": eur_usd, "fbe": fbe_eur}
        if cur == "HUF":
            return {"currency": "HUF", "cny": huf_cny, "usd": huf_usd, "fbe": fbe_huf}
        return {"currency": "RON", "cny": ron_cny, "usd": ron_usd, "fbe": fbe_ron}

    def site_currency(site: Any) -> str:
        code = str(site or "").strip().upper()
        if code == "BG":
            return "BGN"
        if code == "HU":
            return "HUF"
        return "RON"

    def add_currency(bucket: Dict[str, float], currency: Any, amount: Any) -> None:
        cur = str(currency or "RON").strip().upper() or "RON"
        bucket[cur] = bucket.get(cur, 0.0) + _to_float(amount)

    def currency_text(bucket: Dict[str, float]) -> str:
        parts = [
            f"{r2(value):g} {currency}"
            for currency, value in sorted(bucket.items())
            if abs(_to_float(value)) > 0.0001
        ]
        return " / ".join(parts) or "0"

    units_total = sales_usd_total = sales_native_total = sales_cny_total = profit_total = 0.0
    units_7d = sales_usd_7d = profit_7d = 0.0
    units_yesterday = sales_usd_yesterday = profit_yesterday = 0.0
    first_sale: Optional[str] = None
    sites: set[str] = set()
    native_totals: Dict[str, float] = {}
    trend_map: Dict[str, float] = {}
    daily_map: Dict[str, Dict[str, Any]] = {}
    prod_map: Dict[str, Dict[str, Any]] = {}

    for row in rows:
        site = str(row.get("site") or "RO").strip().upper() or "RO"
        sites.add(site)
        cinfo = currency_cfg(row.get("currency") or site_currency(site))
        currency = str(cinfo["currency"])
        cny_rate = _to_float(cinfo["cny"])
        usd_rate = _to_float(cinfo["usd"])
        fbe = _to_float(cinfo["fbe"])
        net = _to_float(row["sale_price"])
        qty = _to_float(row["quantity"])
        cg_price = _to_float(row["cg_price"])
        freight = (_to_float(row["gross_weight"]) / 1000.0) * freight_rate * freight_multiplier
        total_cost = cg_price + freight + pack
        native_line = net * qty
        sales_usd_line = native_line * usd_rate
        sales_cny_line = native_line * cny_rate
        profit_line = ((net - net * comm - fbe) * cny_rate - total_cost) * qty

        ds = _fmt_date(row["d"])
        if not first_sale or ds < first_sale:
            first_sale = ds
        dd = datetime.strptime(ds, "%Y-%m-%d")
        if weekly_report and not report_start <= dd < today:
            continue
        if dd >= d7:
            units_7d += qty
            sales_usd_7d += sales_usd_line
            profit_7d += profit_line
        if dd.date() == yesterday.date():
            units_yesterday += qty
            sales_usd_yesterday += sales_usd_line
            profit_yesterday += profit_line

        units_total += qty
        sales_usd_total += sales_usd_line
        sales_native_total += native_line
        sales_cny_total += sales_cny_line
        profit_total += profit_line
        add_currency(native_totals, currency, native_line)
        trend_map[ds] = trend_map.get(ds, 0) + qty
        drow = daily_map.setdefault(ds, {"units": 0, "sales_usd": 0, "sales_cny": 0, "native": {}, "profit_cny": 0})
        drow["units"] += qty
        drow["sales_usd"] += sales_usd_line
        drow["sales_cny"] += sales_cny_line
        drow["profit_cny"] += profit_line
        add_currency(drow["native"], currency, native_line)

        sku = row["part_number"] or "?"
        prow = prod_map.setdefault(sku, {
            "sku": sku,
            "name": row["product_name"] or row["name"] or sku,
            "units": 0,
            "native": {},
            "sales_cny": 0,
            "sales_usd": 0,
            "cg_price": cg_price,
            "freight": r2(freight),
            "profit_cny": 0,
            "total_cost": r2(total_cost),
            "sites": set(),
        })
        prow["units"] += qty
        prow["sales_cny"] += sales_cny_line
        prow["sales_usd"] += sales_usd_line
        prow["profit_cny"] += profit_line
        prow["sites"].add(site)
        add_currency(prow["native"], currency, native_line)

    for ds, values in daily_map.items():
        day = datetime.strptime(ds, "%Y-%m-%d")
        if report_start <= day < today:
            week = weekly[(day - report_start).days // 7]
            for key in ("units", "sales_usd", "sales_cny", "profit_cny"):
                week[key] += values[key]
            for cur, amount in values["native"].items():
                add_currency(week["sales_native_by_currency"], cur, amount)
    for week in weekly:
        native = week["sales_native_by_currency"]
        week["sales_native_text"] = currency_text(native)
        week["sales_native_by_currency"] = {cur: r2(amount) for cur, amount in native.items()}
        week["margin_pct"] = r2(week["profit_cny"] / week["sales_cny"] * 100) if week["sales_cny"] else 0
        for key in ("sales_usd", "sales_cny", "profit_cny"):
            week[key] = r2(week[key])
        week["units"] = _to_int(week["units"])

    trend_7d = []
    for i in range(6, -1, -1):
        ds = _fmt_date((yesterday if weekly_report else today) - timedelta(days=i))
        trend_7d.append({"date": ds, "units": _to_int(trend_map.get(ds, 0))})
    daily = []
    for ds, v in sorted(daily_map.items()):
        native = v["native"]
        daily.append({
            "date": ds,
            "units": _to_int(v["units"]),
            "sales_native": r2(sum(_to_float(amount) for amount in native.values())),
            "sales_native_by_currency": {cur: r2(amount) for cur, amount in native.items()},
            "sales_native_text": currency_text(native),
            "sales_cny": r2(v["sales_cny"]),
            "sales_ron": r2(native.get("RON", 0)),
            "sales_usd": r2(v["sales_usd"]),
            "profit_cny": r2(v["profit_cny"]),
            "margin_pct": r2(v["profit_cny"] / v["sales_cny"] * 100) if v["sales_cny"] else 0,
        })
    by_product = []
    for p in sorted(prod_map.values(), key=lambda x: x["profit_cny"], reverse=True):
        native = p["native"]
        cost_denom = _to_float(p["total_cost"]) * _to_float(p["units"])
        by_product.append({
            "sku": p["sku"],
            "name": p["name"],
            "units": _to_int(p["units"]),
            "sites": sorted(p["sites"]),
            "sales_native": r2(sum(_to_float(amount) for amount in native.values())),
            "sales_native_by_currency": {cur: r2(amount) for cur, amount in native.items()},
            "sales_native_text": currency_text(native),
            "avg_price_cny": r2(p["sales_cny"] / p["units"]) if p["units"] else 0,
            "sales_cny": r2(p["sales_cny"]),
            "sales_usd": r2(p["sales_usd"]),
            "net_ron": r2(native.get("RON", 0)),
            "cg_price": p["cg_price"],
            "freight": p["freight"],
            "total_cost": p["total_cost"],
            "profit_cny": r2(p["profit_cny"]),
            "margin_pct": r2(p["profit_cny"] / p["sales_cny"] * 100) if p["sales_cny"] else 0,
            "roi_pct": r2(p["profit_cny"] / cost_denom * 100) if cost_denom else 0,
        })

    days_since = None
    if first_sale:
        days_since = (today.date() - datetime.strptime(first_sale, "%Y-%m-%d").date()).days
    site_labels = [f"eMAG.{site.lower()}" for site in sorted(sites)] or ["eMAG.ro"]
    sold_product_count = len([sku for sku in prod_map if sku and sku != "?"])
    return {
        **empty,
        "sites": site_labels,
        "units_total": _to_int(units_total),
        "units_7d": _to_int(units_7d),
        "units_daily_avg": round(units_7d / 7, 1),
        "yesterday_date": _fmt_date(yesterday),
        "units_yesterday": _to_int(units_yesterday),
        "sales_usd_yesterday": r2(sales_usd_yesterday),
        "profit_cny_yesterday": r2(profit_yesterday),
        "sales_native_total": r2(sales_native_total),
        "sales_native_by_currency": {cur: r2(amount) for cur, amount in native_totals.items()},
        "sales_native_text": currency_text(native_totals),
        "sales_cny_total": r2(sales_cny_total),
        "sales_ron_total": r2(native_totals.get("RON", 0)),
        "sales_usd_total": r2(sales_usd_total),
        "sales_usd_7d": r2(sales_usd_7d),
        "profit_cny_total": r2(profit_total),
        "profit_cny_7d": r2(profit_7d),
        "margin_pct": r2(profit_total / sales_cny_total * 100) if sales_cny_total else 0,
        "active_listing_count": None,
        "active_listing_source": "missing_emag_listing_snapshot",
        "sold_product_count": sold_product_count,
        "first_sale_date": first_sale,
        "days_since_first_sale": days_since,
        "trend_7d": trend_7d,
        "daily": daily,
        "by_product": by_product,
    }
