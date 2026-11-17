"""See the collaboration README for environment and data scope."""
import ast
import json
import re
from pathlib import Path
from datetime import datetime, timedelta, date
from mwkj2_api.reporting_groups import reporting_team_condition, reporting_filter
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from database import get_db
from auth.models import User
from auth.utils import is_admin
from auth.dependencies import get_current_active_user
from perf_cache import cached_endpoint
from mwkj2_api.ad_tier_evidence import build_bid_basis


from mwkj2_api.inventory_router import (
    _resolve_sid_filter,   
    _sid_in_clause,        
    _in_clause,            
    _get_engine,           
    connect_with_retry,
    _owner_ph_member_names,
)
from mwkj2_api.index_bi_router import _dpt_condition, _dpt_date_collect_clause, _is_dpt_source
from mwkj2_api.ads_overview_router import _resolve_shopname_scope
from portal.menu_access import require_amz_access

from mwkj2_api.dashboard_shop_scope import bind_dashboard_shops

router = APIRouter(
    prefix="/api", tags=["mwkj2-merchandising"],
    dependencies=[Depends(require_amz_access), Depends(bind_dashboard_shops)],
)





JP_GROUPS = ["演示人员005", "演示人员046", "演示人员015"]
PH_GROUPS = ["演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04", "演示业务组05", "PH"]
PH_REPORTING_GROUPS = [*PH_GROUPS, "数字化"]
GROUP_LEADERS = ["演示人员001", "演示人员013", "演示人员004", "演示人员018", "演示人员017"]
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
    """把 listing 的大类排名与 small_rank 兼容格式整理成前端可直接展示的字段。"""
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


def _fmt_date(d) -> str:
    """utils.js formatDate 等价:YYYY-MM-DD(本地)。"""
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    if isinstance(d, date):
        return d.strftime("%Y-%m-%d")
    return str(d)[:10]


def _yesterday() -> datetime:
    return datetime.now() - timedelta(days=1)


def _month_last_day(year: int, month: int) -> int:
    if month == 12:
        nxt = date(year + 1, 1, 1)
    else:
        nxt = date(year, month + 1, 1)
    return (nxt - timedelta(days=1)).day


def _monthly_turnover_window(now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now()
    year = now.year
    month = now.month - 1
    if month == 0:
        year -= 1
        month = 12
    return {
        "now": now,
        "year": year,
        "month": month,
        "target_month": f"{year}-{month:02d}",
        "days_in_month": _month_last_day(year, month),
    }


def _empty_monthly_turnover_payload(now: Optional[datetime] = None) -> Dict[str, Any]:
    window = _monthly_turnover_window(now)
    current = window["now"]
    return {
        "month": window["month"],
        "year": window["year"],
        "inventory_date": f"{window['target_month']}-15",
        "inventory": 0,
        "total_sales": 0,
        "avg_daily_sales": 0,
        "turnover_days": 0,
        "current_month": {
            "month": current.month,
            "year": current.year,
            "inventory_date": _fmt_date(current),
            "inventory": 0,
            "total_sales": 0,
            "days_elapsed": max(current.day, 1),
            "avg_daily_sales": 0,
            "turnover_days": 0,
        },
    }


def _decode_json_payload(raw: Any) -> Dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    else:
        data = raw
    return data if isinstance(data, dict) else {}


def _allowed_merchandising_names(conn, sid_filter: Optional[List[str]]) -> Optional[set]:
    if sid_filter is None:
        return None
    if sid_filter == []:
        return set()
    params: Dict[str, Any] = {}
    clause = _sid_in_clause(sid_filter, params, "sid", "turnover_acl")
    rows = conn.execute(text(f"""
        SELECT DISTINCT Merchandising
        FROM amz_shop_list
        WHERE Merchandising IS NOT NULL
          AND Merchandising != ''
          {clause}
    """), params).mappings().all()
    return {str(row["Merchandising"]).strip() for row in rows if str(row["Merchandising"] or "").strip()}


def _main_monthly_turnover_snapshot(
    conn,
    *,
    sid_filter: Optional[List[str]],
    group_type: Optional[str],
    person: Optional[str],
    merchandising: Optional[str],
    breakdown: Optional[str],
    owner_member_names: Optional[List[str]],
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    if sid_filter == []:
        return _empty_monthly_turnover_payload(now)

    window = _monthly_turnover_window(now)
    group_key = str(group_type or "all")
    row = conn.execute(text("""
        SELECT snapshot_date, generated_at, payload
          FROM monthly_turnover_snapshot
         WHERE target_month = :target_month
           AND group_type = :group_type
           AND section = 'merchandising_breakdown'
         ORDER BY (snapshot_date = CURDATE()) DESC, snapshot_date DESC, generated_at DESC
         LIMIT 1
    """), {"target_month": window["target_month"], "group_type": group_key}).mappings().first()
    if not row and group_key != "all":
        row = conn.execute(text("""
            SELECT snapshot_date, generated_at, payload
              FROM monthly_turnover_snapshot
             WHERE target_month = :target_month
               AND group_type = 'all'
               AND section = 'merchandising_breakdown'
             ORDER BY (snapshot_date = CURDATE()) DESC, snapshot_date DESC, generated_at DESC
             LIMIT 1
        """), {"target_month": window["target_month"]}).mappings().first()
    if not row:
        return _empty_monthly_turnover_payload(now)

    source = _decode_json_payload(row["payload"])
    source_items = source.get("items") if isinstance(source.get("items"), list) else []
    items = [dict(item) for item in source_items if isinstance(item, dict)]

    allowed_names = _allowed_merchandising_names(conn, sid_filter)
    if allowed_names is not None:
        items = [item for item in items if str(item.get("merchandising") or "").strip() in allowed_names]

    member_names = {str(name).strip() for name in (owner_member_names or []) if str(name).strip()}
    if person and person != "all":
        if member_names:
            items = [item for item in items if str(item.get("merchandising") or "").strip() in member_names]
        else:
            items = []
    if merchandising and merchandising != "all":
        items = [item for item in items if str(item.get("merchandising") or "").strip() == merchandising]

    src_year = _to_int(source.get("year")) or window["year"]
    src_month = _to_int(source.get("month")) or window["month"]
    days_in_month = _to_int(source.get("days_in_month")) or _month_last_day(src_year, src_month)
    inventory = sum(_to_int(item.get("inventory")) for item in items)
    total_sales = sum(_to_int(item.get("total_sales")) for item in items)
    avg_daily = total_sales / days_in_month if total_sales > 0 and days_in_month > 0 else 0
    turnover = inventory / avg_daily if avg_daily > 0 else 0

    cm_samples = [item.get("current_month") for item in items if isinstance(item.get("current_month"), dict)]
    current_now = window["now"]
    
    cm_days = max(current_now.day, 1) if now else max((_to_int(cm.get("days_elapsed")) for cm in cm_samples), default=max(current_now.day, 1))
    cm_inventory = sum(_to_int(cm.get("inventory")) for cm in cm_samples)
    cm_sales = sum(_to_int(cm.get("total_sales")) for cm in cm_samples)
    cm_avg = cm_sales / cm_days if cm_sales > 0 and cm_days > 0 else 0
    cm_turnover = cm_inventory / cm_avg if cm_avg > 0 else 0
    cm_inventory_date = next((cm.get("inventory_date") for cm in cm_samples if cm.get("inventory_date")), _fmt_date(current_now))

    payload = {
        "month": src_month,
        "year": src_year,
        "inventory_scope": source.get("inventory_scope") or ("ph_only" if group_type == "ph" else "default"),
        "inventory_date": source.get("inventory_date") or f"{window['target_month']}-15",
        "inventory": inventory,
        "total_sales": total_sales,
        "avg_daily_sales": _to_float(f"{avg_daily:.2f}"),
        "turnover_days": _to_float(f"{turnover:.1f}"),
        "current_month": {
            "month": current_now.month,
            "year": current_now.year,
            "inventory_date": _fmt_date(cm_inventory_date),
            "inventory": cm_inventory,
            "total_sales": cm_sales,
            "days_elapsed": cm_days,
            "avg_daily_sales": _to_float(f"{cm_avg:.2f}"),
            "turnover_days": _to_float(f"{cm_turnover:.1f}"),
        },
        "snapshot": True,
        "snapshot_date": _fmt_date(row["snapshot_date"]),
        "snapshot_generated_at": _fmt_date(row["generated_at"]),
        "expected_target_month": window["target_month"],
        "is_stale_window": _fmt_date(row["snapshot_date"]) != _fmt_date(window["now"]),
        "snapshot_source": "mwkj2.monthly_turnover_snapshot",
    }
    if breakdown == "person" and person and person != "all":
        payload["breakdown"] = "person"
        payload["items"] = sorted(items, key=lambda item: (-_to_float(item.get("turnover_days")), str(item.get("merchandising") or "")))
    elif breakdown:
        payload["breakdown"] = True
        payload["items"] = items
    return payload


def _parse_date_floor(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    s = str(value).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19] if fmt.endswith("%S") else s[:10], fmt)
        except ValueError:
            continue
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
    days = max((end.date() - start.date()).days + 1, 1)
    prev_end = start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=days - 1)
    return prev_start, prev_end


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


def _scope_and_group(sid_filter, params, group_type, sale_sid_col="sale_all.sid"):
    """组合 group_type(`group` IN) + store-scope(sid IN) 的 sale_all WHERE 片段。

    替代 mwkj2 buildGroupCondition(group_type/person/merchandising) —— person/merchandising
    的"按运营收窄"在门户层由 store-scope(sid IN)承担,group_type 阈值保留。"""
    sql = ""
    if group_type == "jp":
        sql += f" AND {reporting_team_condition('jp', '`group`', sale_sid_col, params, 'team', JP_GROUPS)}"
    elif group_type == "ph":
        sql += f" AND {reporting_team_condition('ph', '`group`', sale_sid_col, params, 'team', PH_REPORTING_GROUPS)}"
    sql += _sid_in_clause(sid_filter, params, sale_sid_col, "scope")
    return sql


def _fact_shop_sid_clause(conn, sid_filter, params, col, merchandising=None, person=None, prefix="factshop"):
    """Resolve shop status/operator filters once, then filter large fact tables by SID.

    Joining ``amz_shop_list`` while aggregating a full year of ``sale_all`` or
    ``margin`` multiplies the cost of the hot dashboard query.  Materializing
    the small shop dimension first preserves the same scope while allowing the
    fact-table date/group indexes to do the aggregation directly.
    """
    lookup_params: Dict[str, Any] = {}
    lookup_where = "(Store_status IS NULL OR Store_status != '授权异常')"
    if merchandising:
        lookup_where += " AND Merchandising = :merchandising"
        lookup_params["merchandising"] = merchandising
    if person:
        lookup_where += " AND person_in_charge = :person"
        lookup_params["person"] = person
    lookup_where += _sid_in_clause(sid_filter, lookup_params, "sid", f"{prefix}scope")

    if merchandising or person or sid_filter is not None:
        rows = conn.execute(
            text(f"SELECT DISTINCT sid FROM amz_shop_list WHERE {lookup_where}"),
            lookup_params,
        ).mappings().all()
        active_sids = [str(row["sid"]) for row in rows if row["sid"] is not None]
        return _sid_in_clause(active_sids, params, col, prefix)

    
    
    rows = conn.execute(text("""
        SELECT DISTINCT sid
        FROM amz_shop_list
        WHERE Store_status = '授权异常' AND sid IS NOT NULL
    """)).mappings().all()
    abnormal_sids = [str(row["sid"]) for row in rows]
    if not abnormal_sids:
        return ""
    placeholders = _in_clause(abnormal_sids, params, f"{prefix}bad")
    return f" AND ({col} IS NULL OR {col} NOT IN ({placeholders}))"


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


def _beijing_midnight_marks():
    """routes.js 北京零点 → UTC 锚点(cat/garden/mower 看板共用)。
    返回 (utcToday, utcYesterday, utc7DaysAgo, utc14DaysAgo, utcDayBefore) 均为 datetime。"""
    now_ms = datetime.now().timestamp() * 1000.0
    beijing_offset = 8 * 3600 * 1000
    beijing_midnight_ms = (int((now_ms + beijing_offset) // 86400000)) * 86400000 - beijing_offset
    def dt(ms):
        return datetime.utcfromtimestamp(ms / 1000.0)
    utc_today = dt(beijing_midnight_ms)
    utc_yesterday = dt(beijing_midnight_ms - 86400000)
    utc_day_before = dt(beijing_midnight_ms - 2 * 86400000)
    utc_7 = dt(beijing_midnight_ms - 7 * 86400000)
    utc_14 = dt(beijing_midnight_ms - 14 * 86400000)
    return utc_today, utc_yesterday, utc_7, utc_14, utc_day_before


def _dt_str(d: datetime) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S")








@router.get("/listing-count")
@cached_endpoint(ttl=600)
def listing_count(
    group_type: Optional[str] = None,
    person: Optional[str] = None,
    merchandising: Optional[str] = None,
    source: Optional[str] = None,
    marketplace: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if _is_dpt_source(source):
        return {"count": 0, "type": "listing"}

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if str(marketplace or "").strip().upper() == "AU":
            au_rows = conn.execute(text("""
                SELECT DISTINCT CAST(sid AS CHAR) AS sid
                FROM amz_shop_list
                WHERE sid IS NOT NULL
                  AND TRIM(COALESCE(Store_status, '')) LIKE '%正常%'
                  AND UPPER(TRIM(SUBSTRING_INDEX(Shop_Name, '-', -1))) = 'AU'
                  AND TRIM(COALESCE(Marketing_Team, '')) IN ('演示业务组01', '演示业务组02', '演示业务组03', '演示业务组04', '演示业务组05', 'PH', '数字化')
            """)).mappings().all()
            au_sids = {str(row["sid"]).strip() for row in au_rows if row.get("sid") is not None}
            sid_filter = sorted(au_sids) if sid_filter is None else [sid for sid in sid_filter if str(sid) in au_sids]
        if sid_filter == []:
            
            return {"count": 0, "type": "listing", "inventory": 0}

        
        use_inventory = False
        if group_type in ('jp', 'ph'):
            use_inventory = group_type == 'jp'
        elif person and person != "all":
            row = conn.execute(text(
                "SELECT Marketing_Team FROM amz_shop_list WHERE person_in_charge = :p LIMIT 1"
            ), {"p": person}).mappings().first()
            if row and row["Marketing_Team"] in JP_GROUPS:
                use_inventory = True
        elif merchandising and merchandising != "all":
            row = conn.execute(text(
                "SELECT Marketing_Team FROM amz_shop_list WHERE Merchandising = :m LIMIT 1"
            ), {"m": merchandising}).mappings().first()
            if row and row["Marketing_Team"] in JP_GROUPS:
                use_inventory = True
        elif group_type != "ph":
            use_inventory = True

        where_sql = "1=1" if use_inventory else "l.afn_fulfillable_quantity > 0"
        if not use_inventory:
            where_sql += " AND COALESCE(TRIM(s.Shop_Name), '') NOT LIKE 'BT%'"
        params: Dict[str, Any] = {}

        
        if person and person != "all":
            where_sql += " AND s.person_in_charge = :person"
            params["person"] = person
            if person == "演示人员001":
                where_sql += " AND s.Shop_Name != 'DEMO-763C-UK'"
        elif merchandising and merchandising != "all":
            where_sql += " AND s.Merchandising = :merch"
            params["merch"] = merchandising
        if group_type == "ph":
            where_sql += f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', params, 'team', PH_REPORTING_GROUPS)}"
        elif group_type == "jp":
            where_sql += f" AND {reporting_team_condition('jp', 's.Marketing_Team', 's.sid', params, 'team', JP_GROUPS)}"

        if not use_inventory:
            
            lp = dict(params)
            lp_scope = _sid_in_clause(sid_filter, lp, "s.sid", "lscope")
            row = conn.execute(text(f"""
                SELECT COUNT(DISTINCT l.sid, l.ASIN) as count FROM listing l
                LEFT JOIN amz_shop_list s ON l.sid = s.sid
                WHERE l.status = '1' AND l.is_delete = '0' AND {where_sql}{lp_scope}
            """), lp).mappings().first()

            inventory_count = 0
            if (group_type == "ph") or (person and person != "all") or (merchandising and merchandising != "all"):
                inv_where = "1=1 AND s.Store_status LIKE '%正常%'"
                inv_params: Dict[str, Any] = {}
                if person and person != "all":
                    inv_where += " AND s.person_in_charge = :person"
                    inv_params["person"] = person
                    if person == "演示人员001":
                        inv_where += " AND s.Shop_Name != 'DEMO-763C-UK'"
                elif merchandising and merchandising != "all":
                    inv_where += " AND s.Merchandising = :merch"
                    inv_params["merch"] = merchandising
                if group_type == "ph":
                    inv_where += f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', inv_params, 'team', PH_REPORTING_GROUPS)}"
                inv_where += _sid_in_clause(sid_filter, inv_params, "s.sid", "iscope")
                inv_row = conn.execute(text(f"""
                    SELECT SUM(CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) + CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) + CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)) as total
                    FROM fba f LEFT JOIN amz_shop_list s ON f.sid = s.sid
                    WHERE {inv_where}
                """), inv_params).mappings().first()
                inventory_count = _to_int(inv_row["total"]) if inv_row else 0

            return {"count": _to_int(row["count"]) if row else 0, "type": "listing", "inventory": inventory_count}
        else:
            where_sql += " AND s.Store_status LIKE '%正常%'"
            where_sql += _sid_in_clause(sid_filter, params, "s.sid", "fscope")
            row = conn.execute(text(f"""
                SELECT SUM(CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) + CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) + CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)) as total
                FROM fba f LEFT JOIN amz_shop_list s ON f.sid = s.sid WHERE {where_sql}
            """), params).mappings().first()
            return {"count": _to_int(row["total"]) if row else 0, "type": "inventory"}







@router.get("/operator-personal-targets")
def operator_personal_targets(
    operator: str = Query(..., min_length=1, max_length=100),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """手动导入的个人月目标，只读；完整个人目标须覆盖该运营全部店铺权限。"""
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter is not None:
            rows = conn.execute(text(
                "SELECT sid FROM amz_shop_list WHERE Merchandising = :operator "
                "AND (Store_status IS NULL OR Store_status <> '授权异常')"
            ), {"operator": operator}).fetchall()
            owned = {str(r[0]) for r in rows}
            if not owned or not owned.issubset({str(s) for s in sid_filter}):
                raise HTTPException(403, "需具备该运营完整店铺范围才能查看个人目标")
    catalog = json.loads(Path(__file__).with_name("personal_targets.json").read_text(encoding="utf-8"))
    plan = catalog["operators"].get(operator)
    return {"operator": operator, "plan": plan}


@router.get("/merchandising-target")
@cached_endpoint(ttl=600)
def merchandising_target(
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    year: Optional[int] = None,
    month: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    now = _yesterday()
    current_year = int(year) if year else now.year
    current_month = int(month) if month else now.month

    empty = {
        "merchandising": merchandising or "全部", "person": person or "全部",
        "year": current_year, "month": current_month,
        "monthTarget": 0, "monthActual": 0, "yearTarget": 0, "yearActual": 0,
        "monthRate": 0, "yearRate": 0,
    }
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return empty
        rate_map = _fetch_exchange_rates(conn, [current_year])

        
        
        allowed_merch = None
        allowed_person = None
        if sid_filter is not None:
            sc_p: Dict[str, Any] = {}
            sc_ph = _in_clause(sid_filter, sc_p, "sc")
            sc_rows = conn.execute(text(f"""
                SELECT DISTINCT Merchandising, person_in_charge
                FROM amz_shop_list WHERE sid IN ({sc_ph})
            """), sc_p).mappings().all()
            allowed_merch = {r["Merchandising"] for r in sc_rows if r["Merchandising"]}
            allowed_person = {r["person_in_charge"] for r in sc_rows if r["person_in_charge"]}

        
        
        t_params: Dict[str, Any] = {"yr": current_year}
        target_sql = "SELECT month, SUM(sales_target_usd) as target FROM target_yunying WHERE year = :yr"
        if merchandising and merchandising != "all":
            if allowed_merch is not None and merchandising not in allowed_merch:
                target_sql += " AND 1=0"  
            else:
                target_sql += " AND merchandising = :merch"
                t_params["merch"] = merchandising
        elif person and person != "all":
            if allowed_person is not None and person not in allowed_person:
                target_sql += " AND 1=0"
            else:
                target_sql += " AND Person_in_charge = :person"
                t_params["person"] = person
        elif allowed_merch is not None:
            
            if allowed_merch:
                ph = _in_clause(list(allowed_merch), t_params, "amerch")
                target_sql += f" AND merchandising IN ({ph})"
            else:
                target_sql += " AND 1=0"
        target_sql += " GROUP BY month"
        target_rows = conn.execute(text(target_sql), t_params).mappings().all()

        month_target = 0.0
        year_target = 0.0
        for r in target_rows:
            val = _to_float(r["target"])
            year_target += val
            if _to_int(r["month"]) == current_month:
                month_target += val

        
        a_params: Dict[str, Any] = {
            "yr_start": f"{current_year}-01-01 00:00:00",
            "yr_end": f"{current_year + 1}-01-01 00:00:00",
        }
        actual_sql = """
            SELECT YEAR(order_time) as y, MONTH(order_time) as m, sale_all.currency, SUM(Revenue) as revenue
            FROM sale_all
            LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid
            WHERE order_time >= :yr_start AND order_time < :yr_end
        """
        if merchandising and merchandising != "all":
            actual_sql += " AND s.Merchandising = :merch"
            a_params["merch"] = merchandising
        elif person and person != "all":
            actual_sql += " AND s.person_in_charge = :person"
            a_params["person"] = person
        actual_sql += _sid_in_clause(sid_filter, a_params, "sale_all.sid", "scope")
        actual_sql += " GROUP BY y, m, sale_all.currency"
        actual_rows = conn.execute(text(actual_sql), a_params).mappings().all()

        month_actual = 0.0
        year_actual = 0.0
        for r in actual_rows:
            usd = _convert_currency(r["revenue"], r["currency"], "USD", rate_map, _to_int(r["y"]), _to_int(r["m"]))
            year_actual += usd
            if _to_int(r["m"]) == current_month:
                month_actual += usd

        return {
            "merchandising": merchandising or "全部",
            "person": person or "全部",
            "year": current_year,
            "month": current_month,
            "monthTarget": month_target,
            "monthActual": month_actual,
            "yearTarget": year_target,
            "yearActual": year_actual,
            "monthRate": f"{(month_actual / month_target * 100):.1f}" if month_target > 0 else 0,
            "yearRate": f"{(year_actual / year_target * 100):.1f}" if year_target > 0 else 0,
        }







@router.get("/gmv-cumulative")
@cached_endpoint(ttl=600)
def gmv_cumulative(
    group_type: Optional[str] = None,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    
    merch = merchandising if (merchandising and merchandising != "all") else None
    pers = person if (person and person != "all") else None
    START_DATE = "2026-01-01 00:00:00"
    now = datetime.now()
    end_date = f"{now.year}-{now.month:02d}-{now.day:02d} 23:59:59"

    empty = {
        "cumGmvUsd": "0.00", "cumGmvCny": "0", "cumProfitCny": "0", "cumSales": 0,
        "startDate": "2026-01-01", "endDate": end_date[:10],
    }
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return empty
        years = list(range(2026, now.year + 1))
        rate_map = _fetch_exchange_rates(conn, years)

        
        
        s_params: Dict[str, Any] = {"sd": START_DATE, "ed": end_date}
        s_cond = _scope_and_group(sid_filter, s_params, group_type)
        s_cond += _fact_shop_sid_clause(
            conn, sid_filter, s_params, "sale_all.sid", merch, pers, "cumsale"
        )
        sales_rows = conn.execute(text(f"""
            SELECT YEAR(order_time) AS y, MONTH(order_time) AS m,
                   sale_all.currency AS c, SUM(Revenue) AS rev, SUM(Sales) AS vol
            FROM sale_all
            WHERE order_time >= :sd AND order_time <= :ed {s_cond}
            GROUP BY YEAR(order_time), MONTH(order_time), sale_all.currency
        """), s_params).mappings().all()

        
        p_params: Dict[str, Any] = {}
        pcond = ""
        if group_type == "jp":
            pcond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', p_params, 'mteam', JP_GROUPS)}"
        elif group_type == "ph":
            pcond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', p_params, 'mteam', PH_REPORTING_GROUPS)}"
        pcond += _fact_shop_sid_clause(
            conn, sid_filter, p_params, "m.sid", merch, pers, "cumprofit"
        )
        
        
        profit_rows = []
        cursor = datetime.strptime(START_DATE, "%Y-%m-%d %H:%M:%S")
        end_exclusive = datetime.strptime(end_date, "%Y-%m-%d %H:%M:%S") + timedelta(seconds=1)
        while cursor < end_exclusive:
            next_month = (
                datetime(cursor.year + 1, 1, 1)
                if cursor.month == 12
                else datetime(cursor.year, cursor.month + 1, 1)
            )
            window_end = min(next_month, end_exclusive)
            window_params = dict(p_params, sd=cursor, ed=window_end)
            rows = conn.execute(text(f"""
                SELECT :year AS y, :month AS m, m.Currency AS c, SUM(m.Gross_profit) AS p
                FROM margin m
                WHERE m.datetime >= :sd AND m.datetime < :ed {pcond}
                GROUP BY m.Currency
            """), dict(window_params, year=cursor.year, month=cursor.month)).mappings().all()
            profit_rows.extend(rows)
            cursor = next_month

        total_usd = total_cny = total_vol = total_profit_cny = 0.0
        for r in sales_rows:
            rev = _to_float(r["rev"])
            yy, mm = _to_int(r["y"]), _to_int(r["m"])
            total_usd += _convert_currency(rev, r["c"], "USD", rate_map, yy, mm)
            total_cny += _convert_currency(rev, r["c"], "CNY", rate_map, yy, mm)
            total_vol += _to_int(r["vol"])
        for r in profit_rows:
            total_profit_cny += _convert_currency(r["p"], r["c"], "CNY", rate_map, _to_int(r["y"]), _to_int(r["m"]))

        return {
            "cumGmvUsd": f"{total_usd:.2f}",
            "cumGmvCny": f"{total_cny:.0f}",
            "cumProfitCny": f"{total_profit_cny:.0f}",
            "cumSales": int(total_vol),
            "startDate": "2026-01-01",
            "endDate": end_date[:10],
        }






@router.get("/daily-sales-trend")
@cached_endpoint(ttl=600)
def daily_sales_trend(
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
    merch = merchandising if (merchandising and merchandising != "all") else None
    pers = person if (person and person != "all") else None
    has_op = bool(merch) or bool(pers)
    op_join = " LEFT JOIN amz_shop_list s ON sale_all.sid = s.sid" if has_op else ""
    def parse_date(value):
        if not value:
            return None
        try:
            return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d")
        except (TypeError, ValueError):
            return None

    default_end = (datetime.now() - timedelta(days=2)) if _is_dpt_source(source) else _yesterday()
    default_start = default_end - timedelta(days=29)
    start_date = parse_date(startDate) or default_start
    end_date = parse_date(endDate) or default_end
    if end_date < start_date:
        start_date, end_date = end_date, start_date
    window_days = max(1, (end_date.date() - start_date.date()).days + 1)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        result = []
        if sid_filter == []:
            for i in range(window_days - 1, -1, -1):
                d = end_date - timedelta(days=i)
                result.append({"date": _fmt_date(d), "sales": 0, "lastYearSales": 0})
            return result

        if _is_dpt_source(source):
            def fetch_dpt_trend(start, end):
                params: Dict[str, Any] = {"sd": f"{_fmt_date(start)} 00:00:00", "ed": f"{_fmt_date(end)} 23:59:59"}
                prefix = f"dptsales{_fmt_date(start).replace('-', '')}"
                date_clause = _dpt_date_collect_clause(params, start, end, f"{prefix}date")
                cond = _dpt_condition(current_user, db, params, group_type, shop, prefix=prefix)
                rows = conn.execute(text(f"""
                    SELECT DATE(date_collect) as date, SUM(CAST(`Sales` AS UNSIGNED)) as total
                    FROM dpt_sales
                    WHERE {date_clause} {cond}
                    GROUP BY DATE(date_collect)
                """), params).mappings().all()
                return {_fmt_date(r["date"]): _to_int(r["total"]) for r in rows}

            try:
                this_year_map = fetch_dpt_trend(start_date, end_date)
                ly_start = start_date.replace(year=start_date.year - 1)
                ly_end = end_date.replace(year=end_date.year - 1)
                last_year_map = fetch_dpt_trend(ly_start, ly_end)
            except Exception as exc:
                print(f"[mwkj2:dpt] /daily-sales-trend 降级为空: {exc}")
                this_year_map = {}
                last_year_map = {}

            for i in range(window_days - 1, -1, -1):
                d = end_date - timedelta(days=i)
                ld = d.replace(year=d.year - 1)
                result.append({
                    "date": _fmt_date(d),
                    "sales": this_year_map.get(_fmt_date(d), 0),
                    "lastYearSales": last_year_map.get(_fmt_date(ld), 0),
                })
            return result

        def fetch_trend(start, end):
            params: Dict[str, Any] = {"sd": f"{_fmt_date(start)} 00:00:00", "ed": f"{_fmt_date(end)} 23:59:59"}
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
            rows = conn.execute(text(f"""
                SELECT order_time as date, SUM(Sales) as total
                FROM sale_all{op_join}
                WHERE order_time >= :sd AND order_time <= :ed {cond}{shop_sql}
                GROUP BY order_time
            """), params).mappings().all()
            return {_fmt_date(r["date"]): _to_int(r["total"]) for r in rows}

        this_year_map = fetch_trend(start_date, end_date)
        ly_start = start_date.replace(year=start_date.year - 1)
        ly_end = end_date.replace(year=end_date.year - 1)
        last_year_map = fetch_trend(ly_start, ly_end)

        for i in range(window_days - 1, -1, -1):
            d = end_date - timedelta(days=i)
            ld = d.replace(year=d.year - 1)
            result.append({
                "date": _fmt_date(d),
                "sales": this_year_map.get(_fmt_date(d), 0),
                "lastYearSales": last_year_map.get(_fmt_date(ld), 0),
            })
        return result







@router.get("/sku-top")
@cached_endpoint(ttl=600)
def sku_top(
    group_type: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    person: Optional[str] = None,
    shop: Optional[str] = None,
    merchandising: Optional[str] = None,
    metric: Optional[str] = None,
    limit: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    
    metric = metric if metric in ("sales", "volume") else "profit"
    lim = max(1, min(50, _to_int(limit) or 10))

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        target_currency = "USD" if metric in ("sales", "volume") else "CNY"
        if sid_filter == []:
            return {"metric": metric, "currency": target_currency, "items": []}

        params: Dict[str, Any] = {}
        if startDate and endDate:
            date_sql = "WHERE m.datetime >= :sd AND m.datetime <= :ed"
            params["sd"] = startDate
            params["ed"] = endDate
        else:
            now = _yesterday()
            last = _month_last_day(now.year, now.month)
            params["sd"] = f"{now.year}-{now.month:02d}-01 00:00:00"
            params["ed"] = f"{now.year}-{now.month:02d}-{last:02d} 23:59:59"
            date_sql = "WHERE m.datetime >= :sd AND m.datetime <= :ed"

        
        pcond = ""
        if group_type == "jp":
            pcond += f" AND {reporting_team_condition('jp', 'm.`group`', 'm.sid', params, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            pcond += f" AND {reporting_team_condition('ph', 'm.`group`', 'm.sid', params, 'team', PH_REPORTING_GROUPS)}"
        if merchandising and merchandising != "all":
            pcond += " AND s.Merchandising = :merch"
            params["merch"] = merchandising
        elif person and person != "all":
            pcond += " AND s.person_in_charge = :person"
            params["person"] = person
        pcond += _sid_in_clause(sid_filter, params, "m.sid", "scope")

        shop_filter = ""
        if shop:
            shop_filter = " AND m.shop = :shop"
            params["shop"] = shop

        sum_field = "m.amount" if metric in ("sales", "volume") else "m.Gross_profit"
        rows = conn.execute(text(f"""
            SELECT m.ASIN as asin,
                   MAX(m.Product_Name) as product_name,
                   MAX(m.title) as title,
                   MAX(m.SKU) as sku,
                   MAX(m.shop) as shop,
                   m.Currency as currency,
                   YEAR(m.datetime) as year,
                   MONTH(m.datetime) as month,
                   SUM({sum_field}) as val,
                   SUM(COALESCE(m.volume, 0)) as volume
            FROM margin m LEFT JOIN amz_shop_list s ON m.sid = s.sid
            {date_sql} {pcond} {shop_filter}
            GROUP BY m.ASIN, m.Currency, year, month
        """), params).mappings().all()

        rate_map = _fetch_exchange_rates(conn, list({_to_int(r["year"]) for r in rows}))

        sku_map: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            key = r["asin"] or "未知"
            ty, tm = _to_int(r["year"]), _to_int(r["month"])
            
            if not ((rate_map.get(ty) or {}).get(tm)) and r["currency"] != "CNY":
                avail = list((rate_map.get(ty) or {}).keys())
                if avail:
                    tm = avail[-1]
            converted = _convert_currency(r["val"], r["currency"] or "CNY", target_currency, rate_map, ty, tm)
            if key not in sku_map:
                sku_map[key] = {
                    "asin": key,
                    "product_name": r["product_name"] or r["title"] or "",
                    "sku": r["sku"] or "",
                    "shop": r["shop"] or "",
                    "value": 0.0,
                    "volume": 0,
                }
            sku_map[key]["value"] += converted
            sku_map[key]["volume"] += _to_int(r["volume"])

        items = sorted(
            ({**o, "value": _to_float(f"{o['value']:.2f}")} for o in sku_map.values()),
            key=lambda x: (x["volume"] if metric == "volume" else x["value"]),
            reverse=True,
        )[:lim]
        return {"metric": metric, "currency": target_currency, "items": items}








@router.get("/monthly-turnover")
@cached_endpoint(ttl=600)
def monthly_turnover(
    group_type: Optional[str] = None,
    person: Optional[str] = None,
    merchandising: Optional[str] = None,
    breakdown: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    end_for_mtd = _parse_date_floor(endDate)
    start = _parse_date_floor(startDate)
    today = datetime.now()
    closed_month = bool(start and end_for_mtd
        and start.day == 1
        and (start.year, start.month) == (end_for_mtd.year, end_for_mtd.month)
        and end_for_mtd.day == _month_last_day(end_for_mtd.year, end_for_mtd.month)
        and (end_for_mtd.year, end_for_mtd.month) < (today.year, today.month))
    
    snapshot_reference = ((end_for_mtd + timedelta(days=1)).replace(day=1)
                          if closed_month else end_for_mtd)
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        owner_member_names = None
        if person and person != "all":
            owner_member_names = _owner_ph_member_names(conn, sid_filter, person)
        payload = _main_monthly_turnover_snapshot(
            conn,
            sid_filter=sid_filter,
            group_type=group_type,
            person=person,
            merchandising=merchandising,
            breakdown=breakdown,
            owner_member_names=owner_member_names,
            now=snapshot_reference,
        )
        if closed_month:
            if sid_filter != [] and not payload.get('snapshot'):
                raise HTTPException(503, '所选月份周转快照尚未就绪，请稍后刷新')
            payload['current_month'] = None
            for item in payload.get('items', []):
                item['current_month'] = None
        return payload






@router.get("/shop-ads-acos")
@cached_endpoint(ttl=600)
def shop_ads_acos(
    group_type: Optional[str] = None,
    person: Optional[str] = None,
    merchandising: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    now = datetime.now()
    t1 = now - timedelta(days=1)
    t30 = now - timedelta(days=30)
    start_date, end_date = _date_window_or_default(startDate, endDate, t30, t1)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []

        
        params: Dict[str, Any] = {
            "sd": f"{_fmt_date(start_date)} 00:00:00",
            "ed": f"{_fmt_date(end_date)} 23:59:59",
        }
        cond = ""
        if group_type == "jp":
            cond += f" AND {reporting_team_condition('jp', 's.Marketing_Team', 's.sid', params, 'team', JP_GROUPS)}"
        elif group_type == "ph":
            cond += f" AND {reporting_team_condition('ph', 's.Marketing_Team', 's.sid', params, 'team', PH_REPORTING_GROUPS)}"
        if merchandising and merchandising != "all":
            cond += " AND s.Merchandising = :merch"
            params["merch"] = merchandising
        elif person and person != "all":
            cond += " AND s.person_in_charge = :person"
            params["person"] = person
        cond += _sid_in_clause(sid_filter, params, "s.sid", "scope")

        rows = conn.execute(text(f"""
            SELECT g.shop_name, s.person_in_charge, SUM(g.cost) as total_cost, SUM(g.sales) as total_sales
            FROM guangao_dp g
            LEFT JOIN amz_shop_list s ON g.shop_name = s.Shop_Name
            WHERE g.time >= :sd AND g.time <= :ed {cond}
            GROUP BY g.shop_name, s.person_in_charge
        """), params).mappings().all()

        date_range = f"{_fmt_date(start_date)} to {_fmt_date(end_date)}"
        result = []
        for r in rows:
            cost = _to_float(r["total_cost"])
            sales = _to_float(r["total_sales"])
            acos = (cost / sales) * 100 if sales > 0 else 0.0
            result.append({
                "shop": r["shop_name"],
                "person": r["person_in_charge"] or "Unknown",
                "acos": f"{acos:.2f}",
                "is_alert": acos > 30,
                "cost": f"{cost:.2f}",
                "sales": f"{sales:.2f}",
                "date_range": date_range,
            })
        result.sort(key=lambda x: _to_float(x["acos"]), reverse=True)
        return result







@router.get("/shop-sku-anomaly")
@cached_endpoint(ttl=600)
def shop_sku_anomaly(
    merchandising: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    default_end = datetime.now() - timedelta(days=1)
    default_start = default_end - timedelta(days=6)
    start1, end1 = _date_window_or_default(startDate, endDate, default_start, default_end)
    start2, end2 = _previous_same_length_window(start1, end1)
    day_before = end1 - timedelta(days=1)

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return []

        params: Dict[str, Any] = {
            "c1s": f"{_fmt_date(start1)} 00:00:00", "c1e": f"{_fmt_date(end1)} 23:59:59",
            "p1s": f"{_fmt_date(start2)} 00:00:00", "p1e": f"{_fmt_date(end2)} 23:59:59",
            "ws": f"{_fmt_date(start2)} 00:00:00", "we": f"{_fmt_date(end1)} 23:59:59",
            "ys": f"{_fmt_date(end1)} 00:00:00", "ye": f"{_fmt_date(end1)} 23:59:59",
            "ds": f"{_fmt_date(day_before)} 00:00:00", "de": f"{_fmt_date(day_before)} 23:59:59",
        }
        where_sql = ""
        if merchandising and merchandising != "all":
            where_sql = " AND s.Merchandising = :merch"
            params["merch"] = merchandising
        scope_sql = _sid_in_clause(sid_filter, params, "sa.sid", "scope")

        raw_rows = conn.execute(text(f"""
            SELECT
                sa.shop_name AS shop, sa.sid AS sid, sa.ASIN AS child_asin,
                COALESCE(NULLIF(li.parent_asin, ''), sa.ASIN) AS parent_asin,
                COALESCE(li.local_name, li.item_name, '未知产品') AS product_name,
                li.small_image_url AS image_url,
                COALESCE(SUM(CASE WHEN sa.order_time >= :c1s AND sa.order_time <= :c1e THEN sa.sales ELSE 0 END), 0) AS current_7d_sales,
                COALESCE(SUM(CASE WHEN sa.order_time >= :p1s AND sa.order_time <= :p1e THEN sa.sales ELSE 0 END), 0) AS prev_7d_sales,
                COALESCE(SUM(CASE WHEN sa.order_time >= :ys AND sa.order_time <= :ye THEN sa.sales ELSE 0 END), 0) AS yesterday_sales,
                COALESCE(SUM(CASE WHEN sa.order_time >= :ds AND sa.order_time <= :de THEN sa.sales ELSE 0 END), 0) AS day_before_sales,
                MAX(li.seller_rank) AS seller_rank,
                MAX(COALESCE(NULLIF(li.seller_category, ''), NULLIF(li.seller_category_new, ''))) AS seller_category,
                MAX(li.small_rank) AS small_rank
            FROM sale_all sa
            LEFT JOIN amz_shop_list s ON sa.sid = s.sid
            LEFT JOIN listing li ON sa.sid = li.sid AND sa.ASIN = li.asin
            WHERE 1=1 {where_sql}{scope_sql}
              AND sa.order_time >= :ws AND sa.order_time <= :we
            GROUP BY sa.shop_name, sa.sid, sa.ASIN
            HAVING (current_7d_sales > 0 OR prev_7d_sales > 0)
        """), params).mappings().all()

        
        parent_agg: Dict[str, Dict[str, Any]] = {}
        for r in raw_rows:
            key = f"{r['shop']}|{r['sid']}|{r['parent_asin']}"
            curr = _to_int(r["current_7d_sales"])
            prev = _to_int(r["prev_7d_sales"])
            rank_parts = _listing_rank_parts(r["seller_rank"], r["seller_category"], r["small_rank"])
            if key not in parent_agg:
                parent_agg[key] = {
                    "shop": r["shop"], "sid": r["sid"], "parent_asin": r["parent_asin"],
                    "current_7d_sales": 0, "prev_7d_sales": 0,
                    "yesterday_sales": 0, "day_before_sales": 0,
                    "product_name": None, "image_url": None, "children": [],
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
            p["children"].append({
                "asin": r["child_asin"], "currentSales": curr, "prevSales": prev,
                "yesterdaySales": _to_int(r["yesterday_sales"]),
                "dayBeforeSales": _to_int(r["day_before_sales"]),
                "productName": r["product_name"] or None, "imageUrl": r["image_url"] or None,
            })

        rows = []
        for p in parent_agg.values():
            children_sorted = sorted(
                p["children"], key=lambda c: (c["currentSales"] or 0) + (c["prevSales"] or 0), reverse=True
            )
            main_child = children_sorted[0] if children_sorted else None
            asin_list = ",".join(sorted(c["asin"] for c in p["children"]))
            rows.append({
                "shop": p["shop"], "parent_asin": p["parent_asin"],
                "product_name": p["product_name"] or "未知产品",
                "image_url": p["image_url"] or "",
                "child_asins": asin_list, "variant_count": len(p["children"]),
                "current_7d_sales": p["current_7d_sales"], "prev_7d_sales": p["prev_7d_sales"],
                "yesterday_sales": p["yesterday_sales"], "day_before_sales": p["day_before_sales"],
                "sellerRank": p["sellerRank"], "sellerCategory": p["sellerCategory"],
                "smallRank": p["smallRank"], "smallCategory": p["smallCategory"],
                "main_asin": main_child["asin"] if main_child else p["parent_asin"],
                "main_current": main_child["currentSales"] if main_child else 0,
                "main_prev": main_child["prevSales"] if main_child else 0,
                "main_product_name": (main_child["productName"] or "") if main_child else "",
                "main_variant": _extract_variant_feature(main_child["productName"] or "", p["product_name"]) if main_child else "",
            })

        
        shop_data: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for r in rows:
            agg_shop = _aggregate_shop_name(r["shop"])
            shop_data.setdefault(agg_shop, {})
            key = r["parent_asin"]
            curr = _to_int(r["current_7d_sales"])
            prev = _to_int(r["prev_7d_sales"])
            if key not in shop_data[agg_shop]:
                shop_data[agg_shop][key] = {
                    "sku": r["parent_asin"], "parentAsin": r["parent_asin"],
                    "variantCount": _to_int(r["variant_count"]) or 1,
                    "childAsins": r["child_asins"] or "",
                    "productName": r["product_name"], "imageUrl": r["image_url"] or "",
                    "currentSales": 0, "prevSales": 0,
                    "yesterdaySales": 0, "dayBeforeSales": 0,
                    "sellerRank": None, "sellerCategory": "",
                    "smallRank": None, "smallCategory": "",
                    "_childMap": {},
                }
            acc = shop_data[agg_shop][key]
            acc["currentSales"] += curr
            acc["prevSales"] += prev
            acc["yesterdaySales"] += _to_int(r["yesterday_sales"])
            acc["dayBeforeSales"] += _to_int(r["day_before_sales"])
            if r["sellerRank"] is not None and (
                acc["sellerRank"] is None or r["sellerRank"] < acc["sellerRank"]
            ):
                acc["sellerRank"] = r["sellerRank"]
                acc["sellerCategory"] = r["sellerCategory"] or ""
            if r["smallRank"] is not None and (
                acc["smallRank"] is None or r["smallRank"] < acc["smallRank"]
            ):
                acc["smallRank"] = r["smallRank"]
                acc["smallCategory"] = r["smallCategory"] or ""
            if r["child_asins"]:
                merged = {x for x in (acc["childAsins"] or "").split(",") if x}
                for x in r["child_asins"].split(","):
                    merged.add(x)
                acc["childAsins"] = ",".join(sorted(merged))
                acc["variantCount"] = len(merged)
            if r["main_asin"]:
                prev2 = acc["_childMap"].get(r["main_asin"]) or {
                    "currentSales": 0, "prevSales": 0, "variant": "", "productName": "",
                }
                prev2["currentSales"] += (r["main_current"] or 0)
                prev2["prevSales"] += (r["main_prev"] or 0)
                if not prev2["variant"] and r["main_variant"]:
                    prev2["variant"] = r["main_variant"]
                if not prev2["productName"] and r["main_product_name"]:
                    prev2["productName"] = r["main_product_name"]
                acc["_childMap"][r["main_asin"]] = prev2

        import functools
        sorted_shops = sorted(
            shop_data.keys(),
            key=functools.cmp_to_key(lambda a, b: -1 if _shop_sort_key(a) < _shop_sort_key(b) else (1 if _shop_sort_key(a) > _shop_sort_key(b) else 0)),
        )

        result = []
        for shop in sorted_shops:
            all_items = []
            for it in shop_data[shop].values():
                growth = round((it["currentSales"] - it["prevSales"]) / it["prevSales"] * 100, 1) if it["prevSales"] > 0 else 0
                yesterday_growth = (
                    round((it["yesterdaySales"] - it["dayBeforeSales"]) / it["dayBeforeSales"] * 100, 1)
                    if it["dayBeforeSales"] > 0 else None
                )
                main_asin, main_curr, main_prev, main_growth, main_variant, main_product_name = "", 0, 0, 0, "", ""
                if it["_childMap"]:
                    top = None
                    for asin, v in it["_childMap"].items():
                        total = (v["currentSales"] or 0) + (v["prevSales"] or 0)
                        if not top or total > top["total"]:
                            top = {"asin": asin, **v, "total": total}
                    if top:
                        main_asin = top["asin"]
                        main_curr = top["currentSales"]
                        main_prev = top["prevSales"]
                        main_growth = round((main_curr - main_prev) / main_prev * 100, 1) if main_prev > 0 else 0
                        main_variant = top["variant"] or ""
                        main_product_name = top["productName"] or ""
                rest = {k: v for k, v in it.items() if k != "_childMap"}
                all_items.append({
                    **rest, "growth": growth, "yesterdayGrowth": yesterday_growth,
                    "mainAsin": main_asin,
                    "mainCurrent": main_curr, "mainPrev": main_prev, "mainGrowth": main_growth,
                    "mainVariant": main_variant, "mainProductName": main_product_name,
                })

            prev_total_all = sum(x["prevSales"] for x in all_items)
            curr_total_all = sum(x["currentSales"] for x in all_items)
            if prev_total_all <= 0:
                continue

            comparable = [it for it in all_items if it["prevSales"] > 0]
            prev_total = sum(x["prevSales"] for x in comparable)
            by_prev_share = sorted(
                ({**x, "prevShare": (x["prevSales"] / prev_total if prev_total > 0 else 0)} for x in comparable),
                key=lambda x: x["prevShare"], reverse=True,
            )[:10]
            decline = sorted([x for x in by_prev_share if x["growth"] < 0], key=lambda x: x["growth"])[:3]
            rise = sorted([x for x in by_prev_share if x["growth"] > 0], key=lambda x: x["growth"], reverse=True)[:3]
            if not decline and not rise:
                continue
            shop_growth = round((curr_total_all - prev_total_all) / prev_total_all * 100, 1)
            result.append({"shop": shop, "shopGrowth": shop_growth, "declineProducts": decline, "riseProducts": rise})

        return result









@router.get("/merchandising-ad-products")
@cached_endpoint(ttl=600)
def merchandising_ad_products(
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    group_type: Optional[str] = None,
    tier: Optional[str] = None,
    page: Optional[int] = None,
    page_size: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    from fastapi import HTTPException
    if (not merchandising or merchandising == "all") and (not person or person == "all"):
        raise HTTPException(status_code=400, detail="merchandising or person required")

    tier = tier or "all"
    pg = max(1, _to_int(page) or 1)
    psize = min(50, max(5, _to_int(page_size) or 20))
    offset = (pg - 1) * psize
    empty_response = {
        "merchandising": merchandising or None, "person": person or None,
        "total": 0, "page": 1, "page_size": psize, "pages": 1,
        "tier_summary": [], "data": [],
        "snapshot_date": None, "previous_snapshot_date": None,
        "generated_at_start": None, "generated_at_end": None,
        "report_date_start": None, "report_date_end": None,
    }

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)

        
        
        visible_shops: Optional[List[str]] = None
        if sid_filter == []:
            return empty_response
        if sid_filter is not None:
            vs_params: Dict[str, Any] = {}
            vs_scope = _sid_in_clause(sid_filter, vs_params, "sid", "vs")
            vrows = conn.execute(text(f"""
                SELECT DISTINCT Shop_Name FROM amz_shop_list
                WHERE Shop_Name IS NOT NULL AND Shop_Name != '' {vs_scope}
            """), vs_params).mappings().all()
            visible_shops = [r["Shop_Name"] for r in vrows]
            if not visible_shops:
                return empty_response

        
        merch_list: Optional[List[str]] = None
        person_group_shops: Optional[List[str]] = None
        if person and person != "all" and (not merchandising or merchandising == "all"):
            person_params: Dict[str, Any] = {"person": person}
            person_group_where = ""
            if group_type == "jp":
                person_group_where = f" AND {reporting_team_condition('jp', 'Marketing_Team', 'sid', person_params, 'person_team', JP_GROUPS)}"
            elif group_type == "ph":
                person_group_where = f" AND {reporting_team_condition('ph', 'Marketing_Team', 'sid', person_params, 'person_team', PH_GROUPS)}"
            mrows = conn.execute(text(f"""
                SELECT DISTINCT TRIM(Merchandising) AS m, Shop_Name AS shop_name
                FROM amz_shop_list
                WHERE person_in_charge = :person
                  AND Merchandising IS NOT NULL AND TRIM(Merchandising) <> ''
                  {person_group_where}
            """), person_params).mappings().all()
            merch_list = [r["m"] for r in mrows if r["m"]]
            if not merch_list:
                return empty_response
            if group_type in ("jp", "ph"):
                person_group_shops = list({r["shop_name"] for r in mrows if r["shop_name"]})
                if visible_shops is None:
                    visible_shops = person_group_shops
                else:
                    visible_shops = [shop for shop in visible_shops if shop in person_group_shops]
                if not visible_shops:
                    return empty_response

        
        def merch_clause(params: Dict[str, Any], prefix: str) -> str:
            if merch_list is not None:
                return f" AND r.merchandising IN ({_in_clause(merch_list, params, prefix + 'ml')})"
            params[prefix + "merch"] = merchandising
            return f" AND r.merchandising = :{prefix}merch"

        def scope_clause(params: Dict[str, Any], prefix: str) -> str:
            if visible_shops is None:
                return ""
            return f" AND r.shop_name IN ({_in_clause(visible_shops, params, prefix + 'shop')})"

        def merch_clause_for(alias: str, params: Dict[str, Any], prefix: str) -> str:
            if merch_list is not None:
                return f" AND {alias}.merchandising IN ({_in_clause(merch_list, params, prefix + 'ml')})"
            params[prefix + "merch"] = merchandising
            return f" AND {alias}.merchandising = :{prefix}merch"

        def scope_clause_for(alias: str, params: Dict[str, Any], prefix: str) -> str:
            if visible_shops is None:
                return ""
            return f" AND {alias}.shop_name IN ({_in_clause(visible_shops, params, prefix + 'shop')})"

        snapshot_params: Dict[str, Any] = {}
        snapshot_row = conn.execute(text(f"""
            SELECT MAX(m.snapshot_date) AS snapshot_date
              FROM ad_bid_tier_snapshot_v2 m
             WHERE 1=1
               {merch_clause_for('m', snapshot_params, 'snap')}
               {scope_clause_for('m', snapshot_params, 'snap')}
        """), snapshot_params).mappings().first()
        snapshot_date = snapshot_row["snapshot_date"] if snapshot_row else None
        if snapshot_date is None:
            return empty_response

        
        previous_params: Dict[str, Any] = {"snapshot_date": snapshot_date}
        previous_row = conn.execute(text(f"""
            SELECT MAX(m.snapshot_date) AS snapshot_date
              FROM ad_bid_tier_snapshot_v2 m
             WHERE m.snapshot_date < :snapshot_date
               {merch_clause_for('m', previous_params, 'prevsnap')}
               {scope_clause_for('m', previous_params, 'prevsnap')}
        """), previous_params).mappings().first()
        previous_snapshot_date = previous_row["snapshot_date"] if previous_row else None

        
        ts_params: Dict[str, Any] = {"snapshot_date": snapshot_date}
        tier_summary_sql = f"""
            SELECT r.business_tier AS tier, COUNT(*) AS sku_count,
                   MIN(r.evaluated_at) AS generated_at_start,
                   MAX(r.evaluated_at) AS generated_at_end,
                   MIN(r.latest_report_date) AS report_date_start,
                   MAX(r.latest_report_date) AS report_date_end
              FROM ad_bid_tier_snapshot_v2 r
             WHERE r.snapshot_date = :snapshot_date
               {merch_clause(ts_params, 'ts')}{scope_clause(ts_params, 'ts')}
               AND r.business_tier IN ('调价观察期', '偏低竞价', '正常竞价', '高竞价')
             GROUP BY r.business_tier
        """
        tier_rows = conn.execute(text(tier_summary_sql), ts_params).mappings().all()

        
        w_params: Dict[str, Any] = {"snapshot_date": snapshot_date}
        where = (
            "r.snapshot_date = :snapshot_date"
            " AND r.business_tier IN ('调价观察期', '偏低竞价', '正常竞价', '高竞价')"
        )
        where += merch_clause(w_params, "w")
        where += scope_clause(w_params, "w")
        if tier and tier != "all":
            where += " AND r.business_tier = :wtier"
            w_params["wtier"] = tier

        count_row = conn.execute(text(f"""
            SELECT COUNT(*) AS total FROM ad_bid_tier_snapshot_v2 r WHERE {where}
        """), w_params).mappings().first()
        total = _to_int(count_row["total"]) if count_row else 0

        page_params = dict(w_params)
        page_params["lim"] = psize
        page_params["off"] = offset
        rows = conn.execute(text(f"""
            SELECT page.*, MAX(COALESCE(NULLIF(l.local_name, ''), NULLIF(l.item_name, ''))) AS product_name,
                   MAX(NULLIF(l.local_sku, '')) AS sku,
                   MAX(l.small_image_url) AS image_url,
                   MAX(COALESCE(NULLIF(pg.grade, ''), NULLIF(l.level, ''))) AS product_grade,
                   MAX(pg.commercial_grade_reason) AS product_grade_reason,
                   MAX(pg.sales_30d_units) AS grade_sales_30d_units,
                   MAX(pg.sales_90d_per_day) AS grade_sales_90d_per_day,
                   MAX(pg.gross_margin_pct) AS grade_gross_margin_pct,
                   DATE_FORMAT(MIN(n.shelf_time), '%Y-%m-%d') AS shelf_time,
                   CASE
                       WHEN MIN(n.shelf_time) IS NULL THEN NULL
                       ELSE DATEDIFF(CURDATE(), DATE(MIN(n.shelf_time))) + 1
                   END AS shelf_days
              FROM (
                    SELECT r.run_id, r.snapshot_date, r.shop_name, r.asin, r.merchandising, r.team,
                           r.source_lane, r.rule_version, r.target_count, r.material_target_count,
                           r.reduce_target_count, r.increase_target_count, r.observe_target_count,
                           r.business_tier, r.price, r.currency,
                           r.spend_d30, r.orders_d30, r.clicks_d30,
                           r.actual_cpc_d30, r.cpc_price_ratio, r.avg_sale_price_d30,
                           r.latest_report_date
                      FROM ad_bid_tier_snapshot_v2 r
                     WHERE {where}
                     ORDER BY r.spend_d30 DESC, r.shop_name, r.asin
                     LIMIT :lim OFFSET :off
              ) page
              LEFT JOIN amz_shop_list s
                ON s.Shop_Name COLLATE utf8mb4_0900_ai_ci = page.shop_name
              LEFT JOIN listing l
                ON l.sid = s.sid AND l.asin COLLATE utf8mb4_0900_ai_ci = page.asin
               LEFT JOIN new_arrival_monitoring_history n
                 ON n.sid = s.sid AND n.asin COLLATE utf8mb4_0900_ai_ci = page.asin
               LEFT JOIN puhuo_listing_grade_snapshot pg
                 ON pg.snapshot_date = (SELECT MAX(snapshot_date) FROM puhuo_listing_grade_snapshot)
                AND pg.shop_name COLLATE utf8mb4_0900_ai_ci = page.shop_name
                AND pg.asin COLLATE utf8mb4_0900_ai_ci = page.asin
              GROUP BY page.run_id, page.snapshot_date, page.shop_name, page.asin, page.merchandising, page.team,
                       page.source_lane, page.rule_version, page.target_count, page.material_target_count,
                       page.reduce_target_count, page.increase_target_count, page.observe_target_count,
                       page.business_tier, page.price, page.currency,
                       page.spend_d30, page.orders_d30, page.clicks_d30,
                      page.actual_cpc_d30, page.cpc_price_ratio, page.avg_sale_price_d30,
                      page.latest_report_date
             ORDER BY page.spend_d30 DESC, page.shop_name, page.asin
        """), page_params).mappings().all()

        
        previous_tiers = {}
        if previous_snapshot_date is not None and rows:
            history_params: Dict[str, Any] = {"previous_snapshot_date": previous_snapshot_date}
            product_pairs = []
            for index, row in enumerate(rows):
                history_params[f"prev_shop_{index}"] = row["shop_name"]
                history_params[f"prev_asin_{index}"] = row["asin"]
                product_pairs.append(f"(:prev_shop_{index}, :prev_asin_{index})")
            history_rows = conn.execute(text(f"""
                SELECT ranked.shop_name, ranked.asin, ranked.business_tier
                  FROM (
                        SELECT h.shop_name, h.asin, h.business_tier,
                               ROW_NUMBER() OVER (
                                   PARTITION BY h.shop_name, h.asin
                                   ORDER BY h.evaluated_at DESC, h.run_id DESC
                               ) AS row_num
                          FROM ad_bid_tier_snapshot_v2 h
                         WHERE h.snapshot_date = :previous_snapshot_date
                           {merch_clause_for('h', history_params, 'hist')}
                           {scope_clause_for('h', history_params, 'hist')}
                           AND (h.shop_name, h.asin) IN ({', '.join(product_pairs)})
                  ) ranked
                 WHERE ranked.row_num = 1
            """), history_params).mappings().all()
            previous_tiers = {(r["shop_name"], r["asin"]): r["business_tier"] for r in history_rows}

        
        targets_by_product = {}
        if rows:
            target_params: Dict[str, Any] = {"snapshot_date": snapshot_date}
            target_products = []
            for index, row in enumerate(rows):
                for field in ("run_id", "shop_name", "asin"):
                    target_params[f"target_{field}_{index}"] = row[field]
                target_products.append(f"(:target_run_id_{index}, :target_shop_name_{index}, :target_asin_{index})")
            target_rows = conn.execute(text(f"""
                SELECT t.run_id, t.shop_name, t.asin, t.source_lane, t.rule_version,
                       t.target_label, t.decision_class, t.recommendation, t.reason,
                       t.spend_d30, t.sales_d30, t.clicks_d30, t.orders_d30,
                       t.current_bid, t.proposed_bid, t.product_binding_complete
                  FROM ad_target_decision_snapshot_v2 t
                 WHERE t.snapshot_date = :snapshot_date
                   AND (t.run_id, t.shop_name, t.asin) IN ({', '.join(target_products)})
                   AND t.product_binding_complete = 1
                   AND t.recommendation != 'observe_inactive'
                   {merch_clause_for('t', target_params, 'target')}
                   {scope_clause_for('t', target_params, 'target')}
            """), target_params).mappings().all()
            for target_row in target_rows:
                key = (target_row["run_id"], target_row["shop_name"], target_row["asin"])
                targets_by_product.setdefault(key, []).append(target_row)

        data = []
        for row in rows:
            asin = str(row["asin"] or "")
            spend = _to_float(row["spend_d30"])
            orders = _to_float(row["orders_d30"])
            clicks = _to_float(row["clicks_d30"])
            avg_price = None if row["avg_sale_price_d30"] is None else _to_float(row["avg_sale_price_d30"])
            sales30d = (avg_price * orders) if (avg_price is not None and orders > 0) else None
            acos = (spend / sales30d) if (sales30d is not None and sales30d > 0) else None
            shelf_days = None if row["shelf_days"] is None else _to_int(row["shelf_days"])
            is_protection = shelf_days is not None and 1 <= shelf_days <= 30
            is_tier = row["business_tier"] in ("偏低竞价", "正常竞价", "高竞价")
            previous_tier = previous_tiers.get((row["shop_name"], row["asin"]))
            data.append({
                "shop_name": row["shop_name"],
                "merchandising": row["merchandising"] or None,
                "asin_masked": f"{asin[:3]}****{asin[-3:]}" if len(asin) > 6 else "****",
                "sku": row["sku"] or "-",
                "product_name": row["product_name"] or "",
                "image_url": row["image_url"] or None,
                "product_grade": row["product_grade"] or None,
                "product_grade_reason": row["product_grade_reason"] or None,
                "grade_sales_30d_units": None if row["grade_sales_30d_units"] is None else _to_float(row["grade_sales_30d_units"]),
                "grade_sales_90d_per_day": None if row["grade_sales_90d_per_day"] is None else _to_float(row["grade_sales_90d_per_day"]),
                "grade_gross_margin_pct": None if row["grade_gross_margin_pct"] is None else _to_float(row["grade_gross_margin_pct"]),
                "business_tier": row["business_tier"],
                "source_lane": row["source_lane"],
                "rule_version": row["rule_version"],
                "bid_basis": build_bid_basis(row, targets_by_product.get((row["run_id"], row["shop_name"], row["asin"]), [])),
                "previous_business_tier": previous_tier,
                "tier_changed": None if previous_tier is None else previous_tier != row["business_tier"],
                "bid_tier_label": f"保护期-{row['business_tier']}" if (is_protection and is_tier) else row["business_tier"],
                "is_protection_period": is_protection,
                "shelf_time": row["shelf_time"],
                "shelf_days": shelf_days,
                "currency": row["currency"],
                "price": None if row["price"] is None else _to_float(row["price"]),
                "avg_sale_price_d30": avg_price,
                "clicks_d30": int(clicks),
                "orders_d30": int(orders),
                "spend_d30": spend,
                "sales_30d": sales30d,
                "acos_30d": acos,
                "cpc_d30": None if row["actual_cpc_d30"] is None else _to_float(row["actual_cpc_d30"]),
                "latest_report_date": row["latest_report_date"],
            })

        return {
            "merchandising": merchandising or None,
            "person": person or None,
            "total": total,
            "page": pg,
            "page_size": psize,
            "pages": max(1, -(-total // psize)),  
            "snapshot_date": snapshot_date,
            "previous_snapshot_date": previous_snapshot_date,
            "generated_at_start": min((r["generated_at_start"] for r in tier_rows if r["generated_at_start"] is not None), default=None),
            "generated_at_end": max((r["generated_at_end"] for r in tier_rows if r["generated_at_end"] is not None), default=None),
            "report_date_start": min((r["report_date_start"] for r in tier_rows if r["report_date_start"] is not None), default=None),
            "report_date_end": max((r["report_date_end"] for r in tier_rows if r["report_date_end"] is not None), default=None),
            "tier_summary": [{"tier": r["tier"], "sku_count": _to_int(r["sku_count"])} for r in tier_rows],
            "data": data,
        }







@router.get("/cat-suspenders-data")
@cached_endpoint(ttl=600)
def cat_suspenders_data(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        
        _nf = _resolve_shopname_scope(current_user, db, conn)
        if _nf is not None and not any('A48' in n for n in _nf):
            return {"rankingData": [], "avgDailySales": "0.0", "salesGrowth": "0.0",
                    "yesterdaySales": 0, "dateRange": "", "detailData": []}
        utc_today, utc_yesterday, utc_7, utc_14, _ = _beijing_midnight_marks()
        parent_asin = "B0DEMO25E1"
        asin = "B0DEMOCD49"

        ranking_rows = conn.execute(text("""
            SELECT MAX(li.ASIN) AS ASIN, MAX(li.local_name) AS local_name,
                   li.seller_category, li.seller_rank, li.small_rank,
                   li.parent_asin, li.small_image_url
            FROM listing li
            WHERE li.parent_asin = :pa AND li.asin = :a
            GROUP BY li.seller_rank, li.small_rank, li.parent_asin
            ORDER BY li.seller_rank ASC
        """), {"pa": parent_asin, "a": asin}).mappings().all()

        local_skus = [
            '2AMZd100777', '1109022', '1109023', '1109024', '2AMZd100778', '1109025', '1109026', '1109027',
            '2AMZd100779', '1109028', '1109029', '1109030', '2AMZd100780', '1109789', '1109791', '1109792',
            '2AMZd100781', '1109793', '1109794', '1109795', '2AMZd100782', '1109796', '1109797', '1109798',
            '2AMZd100783', '1111272', '1111273', '1111274', '2AMZd100784', '1111275', '1111276', '1111277',
            '2AMZd100785', '1111278', '1111279', '1111280', '2AMZd100761', '2AMZd100762', '2AMZd100763', '2AMZd100764',
            '2AMZd100765', '2AMZd100766', '2AMZd100767', '2AMZd100768', '2AMZd100769', '2AMZd100770', '2AMZd100771', '2AMZd100772',
            '2AMZd100773', '2AMZd100774', '2AMZd100775', '2AMZd100776',
        ]
        s_params: Dict[str, Any] = {
            "c7s": _dt_str(utc_7), "c7e": _dt_str(utc_today),
            "p7s": _dt_str(utc_14), "p7e": _dt_str(utc_7),
            "ys": _dt_str(utc_yesterday), "ye": _dt_str(utc_today),
            "floor": _dt_str(utc_14),
        }
        sku_ph = _in_clause(local_skus, s_params, "lsku")
        sales_row = conn.execute(text(f"""
            SELECT
                COALESCE(SUM(CASE WHEN sa.order_time >= :c7s AND sa.order_time < :c7e THEN sa.sales ELSE 0 END), 0) AS sales_current_7d,
                COALESCE(SUM(CASE WHEN sa.order_time >= :p7s AND sa.order_time < :p7e THEN sa.sales ELSE 0 END), 0) AS sales_prev_7d,
                COALESCE(SUM(CASE WHEN sa.order_time >= :ys AND sa.order_time < :ye THEN sa.sales ELSE 0 END), 0) AS yesterday_sales
            FROM (SELECT DISTINCT li.ASIN FROM listing li WHERE li.local_sku IN ({sku_ph})) AS asin_list
            LEFT JOIN sale_all sa ON asin_list.ASIN = sa.ASIN
            WHERE (sa.shop_name LIKE '%A48%' AND sa.shop_name != 'DEMO-D70B-UK') AND sa.order_time >= :floor
        """), s_params).mappings().first()
        sales_data = sales_row or {"sales_current_7d": 0, "sales_prev_7d": 0, "yesterday_sales": 0}

        avg_current = _to_float(sales_data["sales_current_7d"]) / 7
        avg_prev = _to_float(sales_data["sales_prev_7d"]) / 7
        growth = ((avg_current - avg_prev) / avg_prev * 100) if avg_prev > 0 else 0

        d_params: Dict[str, Any] = {
            "d7s": _dt_str(utc_7), "d7e": _dt_str(utc_today),
            "ys": _dt_str(utc_yesterday), "ye": _dt_str(utc_today),
            "floor": _dt_str(utc_7),
        }
        detail_rows = conn.execute(text("""
            SELECT ta.ASIN,
                COALESCE(f_product.Product_Name, '') AS productName,
                COALESCE(fs.total_fba_stock, 0) AS fbaStock,
                COALESCE(sa.total_7d_sales, 0) AS totalSales7d,
                COALESCE(sa.yesterday_sales, 0) AS yesterdaySales,
                ROUND(COALESCE(sa.total_7d_sales/7, 0), 2) AS avgDailySales,
                ROUND(CASE WHEN COALESCE(sa.total_7d_sales, 0) = 0 THEN 0
                           ELSE COALESCE(fs.total_fba_stock, 0) / (sa.total_7d_sales/7) END, 2) AS supplyDays,
                li.small_image_url
            FROM (SELECT 'B0DEMO75F1' AS ASIN FROM DUAL UNION ALL
                  SELECT 'B0DEMOCD49' AS ASIN FROM DUAL UNION ALL
                  SELECT 'B0DEMOC752' AS ASIN FROM DUAL UNION ALL
                  SELECT 'B0DEMO5C41' AS ASIN FROM DUAL) ta
            LEFT JOIN (
                SELECT sa.ASIN,
                    COALESCE(SUM(CASE WHEN sa.order_time >= :d7s AND sa.order_time < :d7e THEN sa.sales ELSE 0 END), 0) AS total_7d_sales,
                    COALESCE(SUM(CASE WHEN sa.order_time >= :ys AND sa.order_time < :ye THEN sa.sales ELSE 0 END), 0) AS yesterday_sales
                FROM sale_all sa
                WHERE sa.ASIN IN ('B0DEMO75F1', 'B0DEMOCD49', 'B0DEMOC752', 'B0DEMO5C41')
                  AND (sa.shop_name LIKE '%A48%' AND sa.shop_name != 'DEMO-D70B-UK')
                  AND sa.order_time >= :floor
                GROUP BY sa.ASIN) sa ON ta.ASIN = sa.ASIN
            LEFT JOIN (
                SELECT f.ASIN, SUM(CAST(COALESCE(f.FBA_Available, 0) AS UNSIGNED)) AS total_fba_stock
                FROM fba f WHERE f.ASIN IN ('B0DEMO75F1', 'B0DEMOCD49', 'B0DEMOC752', 'B0DEMO5C41')
                GROUP BY f.ASIN) fs ON ta.ASIN = fs.ASIN
            LEFT JOIN (
                SELECT f.ASIN, MAX(f.Product_Name) as Product_Name
                FROM fba f WHERE f.ASIN IN ('B0DEMO75F1', 'B0DEMOCD49', 'B0DEMOC752', 'B0DEMO5C41')
                GROUP BY f.ASIN) f_product ON ta.ASIN = f_product.ASIN
            LEFT JOIN (
                SELECT asin, MAX(small_image_url) as small_image_url FROM listing
                WHERE asin IN ('B0DEMO75F1', 'B0DEMOCD49', 'B0DEMOC752', 'B0DEMO5C41') GROUP BY asin) li ON ta.ASIN = li.asin
            ORDER BY FIELD(ta.ASIN, 'B0DEMO75F1', 'B0DEMOCD49', 'B0DEMOC752', 'B0DEMO5C41')
        """), d_params).mappings().all()

        now = datetime.now()
        end_d = now - timedelta(days=1)
        start_d = end_d - timedelta(days=6)
        return {
            "rankingData": [dict(r) for r in ranking_rows],
            "avgDailySales": f"{avg_current:.1f}",
            "salesGrowth": f"{growth:.1f}",
            "yesterdaySales": _to_int(sales_data["yesterday_sales"]),
            "dateRange": f"{_fmt_date(start_d)} ~ {_fmt_date(end_d)}",
            "detailData": [dict(r) for r in detail_rows],
        }


@router.get("/garden-gloves-data")
@cached_endpoint(ttl=600)
def garden_gloves_data(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        
        _nf = _resolve_shopname_scope(current_user, db, conn)
        if _nf is not None and not any('A48' in n for n in _nf):
            return {"detailData": []}
        utc_today, utc_yesterday, utc_7, _, _ = _beijing_midnight_marks()
        target_asins = ["B0DEMO5928", "B0DEMOD16F"]
        params: Dict[str, Any] = {
            "a0": target_asins[0], "a1": target_asins[1],
            "d7s": _dt_str(utc_7), "d7e": _dt_str(utc_today),
            "ys": _dt_str(utc_yesterday), "ye": _dt_str(utc_today),
            "floor": _dt_str(utc_7),
        }
        detail_rows = conn.execute(text("""
            SELECT ta.ASIN,
                COALESCE(f_product.Product_Name, COALESCE(li.local_name, li.item_name, '')) AS productName,
                COALESCE(fs.total_fba_stock, 0) AS fbaStock,
                COALESCE(sa.total_7d_sales, 0) AS totalSales7d,
                COALESCE(sa.yesterday_sales, 0) AS yesterdaySales,
                ROUND(COALESCE(sa.total_7d_sales/7, 0), 2) AS avgDailySales,
                ROUND(CASE WHEN COALESCE(sa.total_7d_sales, 0) = 0 THEN 0
                           ELSE COALESCE(fs.total_fba_stock, 0) / (sa.total_7d_sales/7) END, 2) AS supplyDays,
                COALESCE(li.small_image_url, '') AS small_image_url
            FROM (SELECT :a0 AS ASIN FROM DUAL UNION ALL SELECT :a1 AS ASIN FROM DUAL) ta
            LEFT JOIN (
                SELECT sa.ASIN,
                    COALESCE(SUM(CASE WHEN sa.order_time >= :d7s AND sa.order_time < :d7e THEN sa.sales ELSE 0 END), 0) AS total_7d_sales,
                    COALESCE(SUM(CASE WHEN sa.order_time >= :ys AND sa.order_time < :ye THEN sa.sales ELSE 0 END), 0) AS yesterday_sales
                FROM sale_all sa LEFT JOIN amz_shop_list s ON sa.sid = s.sid
                WHERE sa.ASIN IN (:a0, :a1) AND (s.Shop_Name LIKE 'A48%') AND sa.order_time >= :floor
                GROUP BY sa.ASIN) sa ON ta.ASIN = sa.ASIN
            LEFT JOIN (
                SELECT f.ASIN, SUM(CAST(COALESCE(f.FBA_Available, 0) AS UNSIGNED)) AS total_fba_stock
                FROM fba f LEFT JOIN amz_shop_list s ON f.sid = s.sid
                WHERE f.ASIN IN (:a0, :a1) AND (s.Shop_Name LIKE '%A48%')
                GROUP BY f.ASIN) fs ON ta.ASIN = fs.ASIN
            LEFT JOIN (
                SELECT f.ASIN, MAX(f.Product_Name) as Product_Name
                FROM fba f WHERE f.ASIN IN (:a0, :a1) GROUP BY f.ASIN) f_product ON ta.ASIN = f_product.ASIN
            LEFT JOIN (
                SELECT asin, MAX(small_image_url) as small_image_url,
                       MAX(local_name) as local_name, MAX(item_name) as item_name
                FROM listing WHERE asin IN (:a0, :a1) GROUP BY asin) li ON ta.ASIN = li.asin
            ORDER BY FIELD(ta.ASIN, :a0, :a1)
        """), params).mappings().all()
        return {"detailData": [dict(r) for r in detail_rows]}


@router.get("/mower-blades-data")
@cached_endpoint(ttl=600)
def mower_blades_data(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        
        _nf = _resolve_shopname_scope(current_user, db, conn)
        if _nf == []:
            return []
        utc_today, utc_yesterday, utc_7, _, utc_day_before = _beijing_midnight_marks()
        target_asins = ["B0DEMOD61A", "B0DEMOE4D7"]
        params: Dict[str, Any] = {
            "d7s": _dt_str(utc_7), "d7e": _dt_str(utc_today),
            "ys": _dt_str(utc_yesterday), "ye": _dt_str(utc_today),
            "bs": _dt_str(utc_day_before), "be": _dt_str(utc_yesterday),
            "floor": _dt_str(utc_7),
        }
        
        ph_ta = _in_clause(target_asins, params, "ta")
        ph_sa = _in_clause(target_asins, params, "sa")
        ph_li = _in_clause(target_asins, params, "li")
        rows = conn.execute(text(f"""
            SELECT ta.ASIN, ta.shop_name,
                CASE WHEN ta.ASIN = 'B0DEMOD61A' THEN '红色塑料割草机刀片100个装'
                     WHEN ta.ASIN = 'B0DEMOE4D7' THEN '200pcs红色割草机片'
                     ELSE COALESCE(li.local_name, li.item_name, '') END AS productName,
                COALESCE(fs.total_fba_stock, 0) AS fbaStock,
                COALESCE(sa.total_7d_sales, 0) AS totalSales7d,
                ROUND(COALESCE(sa.total_7d_sales/7, 0), 2) AS avgDailySales,
                ROUND(CASE WHEN COALESCE(sa.total_7d_sales, 0) = 0 THEN 0
                           ELSE COALESCE(fs.total_fba_stock, 0) / (sa.total_7d_sales/7) END, 2) AS supplyDays,
                COALESCE(sa.yesterday_sales, 0) AS yesterdaySales,
                COALESCE(sa.before_yesterday_sales, 0) AS beforeYesterdaySales,
                li.small_image_url
            FROM (SELECT DISTINCT l.asin AS ASIN, s.Shop_Name as shop_name
                  FROM listing l JOIN amz_shop_list s ON l.sid = s.sid
                  WHERE l.asin IN ({ph_ta})) ta
            LEFT JOIN (
                SELECT sa.ASIN, s.Shop_Name,
                    COALESCE(SUM(CASE WHEN sa.order_time >= :d7s AND sa.order_time < :d7e THEN sa.sales ELSE 0 END), 0) AS total_7d_sales,
                    COALESCE(SUM(CASE WHEN sa.order_time >= :ys AND sa.order_time < :ye THEN sa.sales ELSE 0 END), 0) AS yesterday_sales,
                    COALESCE(SUM(CASE WHEN sa.order_time >= :bs AND sa.order_time < :be THEN sa.sales ELSE 0 END), 0) AS before_yesterday_sales
                FROM sale_all sa JOIN amz_shop_list s ON sa.sid = s.sid
                WHERE sa.ASIN IN ({ph_sa}) AND sa.order_time >= :floor
                GROUP BY sa.ASIN, s.Shop_Name) sa ON ta.ASIN = sa.ASIN AND ta.shop_name = sa.Shop_Name
            LEFT JOIN (
                SELECT f.ASIN, s.Shop_Name, SUM(CAST(COALESCE(f.FBA_Available, 0) AS UNSIGNED)) AS total_fba_stock
                FROM fba f JOIN amz_shop_list s ON f.sid = s.sid
                WHERE f.ASIN IN ({ph_li}) GROUP BY f.ASIN, s.Shop_Name) fs ON ta.ASIN = fs.ASIN AND ta.shop_name = fs.Shop_Name
            LEFT JOIN (
                SELECT asin, MAX(local_name) as local_name, MAX(item_name) as item_name, MAX(small_image_url) as small_image_url
                FROM listing WHERE asin IN ({ph_li}) GROUP BY asin) li ON ta.ASIN = li.asin
            WHERE (COALESCE(sa.total_7d_sales, 0) > 0 OR COALESCE(fs.total_fba_stock, 0) > 0)
            ORDER BY COALESCE(sa.yesterday_sales, 0) DESC
        """), params).mappings().all()

        result = []
        for r in rows:
            d = dict(r)
            yesterday_sales = _to_float(d.get("yesterdaySales"))
            before_yesterday_sales = _to_float(d.get("beforeYesterdaySales"))
            if before_yesterday_sales > 0:
                growth = f"{((yesterday_sales - before_yesterday_sales) / before_yesterday_sales * 100):.1f}"
            elif yesterday_sales > 0:
                growth = 100
            else:
                growth = 0
            d["yoyGrowth"] = growth
            result.append(d)
        if _nf is not None:  
            allowed = set(_nf)
            result = [d for d in result if d.get("shop_name") in allowed]
        return result







@router.get("/listing-rank")
@cached_endpoint(ttl=600)
def listing_rank(
    asin: Optional[str] = None,
    marketplace: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
):
    from fastapi import HTTPException
    if not asin:
        raise HTTPException(status_code=400, detail="ASIN is required")
    mk = marketplace or "德国"

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        row = conn.execute(text("""
            SELECT asin, small_image_url, seller_rank, seller_category, small_rank, marketplace
            FROM listing
            WHERE asin = :asin AND marketplace = :mk AND seller_rank IS NOT NULL AND seller_rank != ''
            LIMIT 1
        """), {"asin": asin, "mk": mk}).mappings().first()

        if row is None:
            fb = conn.execute(text("""
                SELECT asin, small_image_url, seller_rank, seller_category, small_rank, marketplace
                FROM listing
                WHERE asin = :asin AND seller_rank IS NOT NULL AND seller_rank != ''
                ORDER BY CAST(seller_rank AS UNSIGNED) ASC
                LIMIT 1
            """), {"asin": asin}).mappings().first()
            if fb is None:
                return {"asin": asin, "small_image_url": "", "seller_rank": "",
                        "seller_category": "", "small_rank": "", "marketplace": mk}
            return dict(fb)
        return dict(row)
