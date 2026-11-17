"""See the collaboration README for environment and data scope."""
import calendar
import functools
from collections import Counter
import json
import logging
import math
import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, date
from itertools import chain
from pathlib import Path
from typing import List, Optional, Dict, Any, Tuple, Iterable, Mapping
from zoneinfo import ZoneInfo
from mwkj2_api.reporting_groups import reporting_team_condition, reporting_kind, reporting_filter

logger = logging.getLogger(__name__)

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text, create_engine
from sqlalchemy.exc import DisconnectionError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from db_url import build_board_db_url
from database import get_db
from auth.models import Role, User
from auth.utils import get_password_hash, is_admin, verify_password
from auth.dependencies import get_current_active_user
from auth.dept_head import get_head_dept_ids, get_member_full_names_under_user_as_head
from stores.acl import get_user_visible_store_ids
from stores.models import Store
from perf_cache import cached_endpoint, TTLCache
from restock_board.scope_options import expand_shop_options

from amz_inventory.queries import translate_portal_names_to_sids
from portal.menu_access import require_amz_access, require_any_menu
from mwkj2_api.ops_terminal_queue import (
    OPS_DIAGNOSIS_ACTIONS,
    OPS_QUEUE_FILTER_STATES,
    build_ops_queue_page,
    diagnosis_totals,
)
from restock_board.shipping_status import (
    SHIP_ETA_DAYS_AU as _SHIP_ETA_DAYS_AU,
    SHIP_ETA_DAYS_EU as _SHIP_ETA_DAYS_EU,
    classify_shipping_progress,
    ship_eta as _ship_eta,
    ship_mode_kind as _ship_mode_kind,
)
from restock_board.shipping_receipt import fetch_shipping_receipt_evidence
from restock_board.first_available import fetch_first_available_dates, first_available_key
from restock_board.first_available_archive import load_first_available_archive
from mwkj2_api.ph_product_tag_exclusions import (
    PH_ABANDONED_PRODUCT_TAG_ID,
    PH_ABANDONED_PRODUCT_TAG_NAME,
    get_ph_abandoned_product_skus,
)
from mwkj2_api.puhuo_profit_standard import ASSESSMENT_SITES, nearest_label, tiers_for
from monthly_targets.integration import with_formal_targets

from mwkj2_api.dashboard_shop_scope import bind_dashboard_shops, narrow_dashboard_sids, dashboard_shops

router = APIRouter(
    prefix="/api", tags=["mwkj2-兼容"],
    dependencies=[Depends(require_amz_access), Depends(bind_dashboard_shops)],
)





JP_GROUPS = ["演示人员005", "演示人员046", "演示人员015"]
PH_GROUPS = ["演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04", "演示业务组05", "PH"]
PH_REPORTING_GROUPS = [*PH_GROUPS, "数字化"]
_BREAKEVEN_HIDDEN_SHOPS = ("DEMO-A3D7-UK", "DEMO-D074-DE", "DEMO-1113-UK", "DEMO-E216-AU", "DEMO-06BF-AU")
PH_DEPARTED_DEVELOPERS = ["演示人员014", "演示人员030"]
PH_MISSING_ERP_PRODUCT_SKUS = [
    "PHM26O0101", "PHN26L0136", "PHN26L0137", "PHN26S0171", "PHN26S0172",
    "PHN26S0173", "PHN26X0010", "PHN26X0028", "PHQ26L0007", "DEMO-SKU-f74460d5",
]
PH_OPENING_WINDOW_DAYS = 90
PH_OPENING_EXCLUDE_RECENT_DAYS = 7
OPS_SEARCH_MAX_TERMS = 50
OPS_SEARCH_TERM_MAX_LENGTH = 120


def _ops_search_terms(search: Optional[str]) -> List[str]:
    """把产品经营关键词拆成去重的逐行搜索词，单关键词保持兼容。"""
    terms: List[str] = []
    seen = set()
    for raw_term in str(search or "").splitlines():
        term = raw_term.strip()
        normalized = term.casefold()
        if not term or normalized in seen:
            continue
        seen.add(normalized)
        terms.append(term)
    return terms


def _ops_keyword_condition(
    *,
    terms: List[str],
    params: Dict[str, Any],
    prefix: str,
    columns: Iterable[str],
) -> str:
    """生成“任意一行命中任意字段”的参数化 LIKE 条件。"""
    groups: List[str] = []
    for index, term in enumerate(terms[:OPS_SEARCH_MAX_TERMS]):
        key = f"{prefix}_{index}"
        params[key] = f"%{term}%"
        groups.append("(" + " OR ".join(f"{column} LIKE :{key}" for column in columns) + ")")
    return "(" + " OR ".join(groups) + ")" if groups else ""


GROUP_LEADERS = ["演示人员001", "演示人员013", "演示人员004", "演示人员018", "演示人员017", "数字化"]

OPERATOR_SCORECARD_EXCLUDED_NAMES = frozenset({"数字化", "演示人员004", "演示人员013", "演示人员017"})

FILTER_OPTION_EXCLUDED_LEADERS = tuple(name for name in GROUP_LEADERS if name != "数字化")



OPERATOR_LEADER_FALLBACK: Dict[str, str] = {"演示人员036": "演示人员018"}


def _resolve_operator_leader(operator_name: str, leader: Optional[str]) -> Optional[str]:
    """运营 → 负责人。user_ids 有上级就用它,没有才查兜底表。"""
    cleaned = (leader or "").strip()
    if cleaned:
        return cleaned
    return OPERATOR_LEADER_FALLBACK.get((operator_name or "").strip())


CN_TZ = ZoneInfo("Asia/Shanghai")


def _group_types_from_team_names(team_names: List[Any]) -> List[str]:
    teams = {str(t or "").strip() for t in team_names}
    group_types: List[str] = []
    if teams & {str(t).strip() for t in JP_GROUPS}:
        group_types.append("jp")
    if teams & {str(t).strip() for t in PH_REPORTING_GROUPS}:
        group_types.append("ph")
    return group_types


def _has_explicit_amz_person_menu(current_user: User, db: Session) -> bool:
    try:
        from portal.router import get_user_visible_menu_keys
        return "amz_person" in get_user_visible_menu_keys(current_user, db)
    except Exception:
        return False


SPECIAL_NEW_ARRIVAL_ASINS: Dict[str, List[str]] = {}


OPEN_DATE_AS_DATE = (
    "COALESCE("
    "STR_TO_DATE(SUBSTRING_INDEX(l.open_date_display, ' ', 1), '%Y-%m-%d'),"
    "STR_TO_DATE(SUBSTRING_INDEX(l.open_date, ' ', 1), '%Y-%m-%d'),"
    "STR_TO_DATE(SUBSTRING_INDEX(l.open_date, ' ', 1), '%d/%m/%Y')"
    ")"
)


_KEYWORD_RULES = [
    (["狗", "猫", "宠物", "绝育服", "牵引", "狗背", "冰垫", "冰丝垫", "冰凉背心", "冰丝凉席",
      "降温围脖", "生理裙", "零食包", "尾巴保护", "安抚头套", "狗爪", "波浪形冰丝",
      "pet", "dog", "cat"], "宠物用品"),
    (["派对", "装扮", "套装", "配饰", "服饰", "头箍", "发箍", "耳环", "项链", "手环", "手链",
      "眼镜", "太阳镜", "假发", "斗篷", "蓬蓬裙", "裙子", "手套", "袜子", "袖套", "领结", "领带",
      "帽子", "头巾", "方巾", "翅膀", "皇冠", "面具", "嬉皮", "牛仔", "海盗", "1920", "摇滚",
      "埃及", "女巫", "强盗", "蜜蜂", "夏威夷", "救生员", "新娘", "毕业", "婚礼", "单身", "tutu"], "玩具和游戏"),
    (["气球", "蛋糕装饰", "蛋糕摆件", "贴纸", "泡泡棒", "钥匙扣", "礼物套装", "硅胶手环",
      "足球派对", "沙滩玩具", "玩具", "摆件"], "玩具和游戏"),
    (["抱枕", "挡风玻璃", "清洗套装", "DIY", "窗帘", "收纳", "挂钩", "理线器", "电缆夹",
      "遥控器", "开罐器"], "家居与厨房"),
    (["化妆包", "卸妆", "穿戴甲", "美甲", "粉扑", "修眉"], "美妆"),
    (["臂章", "戒指调节", "修正", "胶带", "文件夹", "缝针", "储针"], "文具与办公"),
    (["腰包", "手拿包", "编织包"], "时尚"),
    (["发夹", "发饰", "发簪", "盘发", "发梳", "造型梳", "丝巾", "袖扣"], "时尚"),
]


SITE_CCY = {
    "UK": "GBP", "DE": "EUR", "FR": "EUR", "IT": "EUR", "ES": "EUR", "NL": "EUR",
    "PL": "EUR", "SE": "EUR", "BE": "EUR", "CA": "CAD", "AU": "AUD", "JP": "JPY",
    "US": "USD", "MX": "MXN", "SA": "SAR", "AE": "AED", "SG": "SGD", "TR": "TRY", "IN": "INR",
}





_business_engine = None
_ph_leadtime_engine = None


def _get_engine():
    global _business_engine
    if _business_engine is None:
        _business_engine = create_engine(
            build_board_db_url(charset=True),
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=5,
            max_overflow=0,
            pool_timeout=5,
            connect_args={
                "connect_timeout": 5,
                
                "init_command": "SET SESSION MAX_EXECUTION_TIME=30000",
                "read_timeout": 35,
                "write_timeout": 10,
                "ssl_disabled": True,
            },
        )
    return _business_engine


def _get_ph_leadtime_engine():
    """Dedicated bounded pool so PH lead-time timeouts do not affect other BI reads."""
    global _ph_leadtime_engine
    if _ph_leadtime_engine is None:
        _ph_leadtime_engine = create_engine(
            build_board_db_url(charset=True),
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=1,
            max_overflow=0,
            pool_timeout=5,
            connect_args={
                "connect_timeout": 5,
                "read_timeout": 75,
                "write_timeout": 10,
                "ssl_disabled": True,
            },
        )
    return _ph_leadtime_engine

_RETRYABLE_MYSQL = {2003, 2006, 2013}


def connect_with_retry(engine, attempts=3, base_delay=0.4):
    """Open a board_db connection with a small retry window for transient disconnects."""
    last = None
    for i in range(attempts):
        try:
            return engine.connect()
        except (OperationalError, DisconnectionError) as exc:
            if isinstance(exc, OperationalError):
                code = exc.orig.args[0] if getattr(exc, "orig", None) and exc.orig.args else None
                if code not in _RETRYABLE_MYSQL:
                    raise
            if i == attempts - 1:
                raise
            last = exc
            time.sleep(base_delay * (2 ** i))
    raise last


def _guard_ph_listing_leadtime(fn):
    """Fail fast when the PH lead-time query is already running in this worker."""
    from resilience import guard, BulkheadFull, CircuitOpen

    @functools.wraps(fn)
    def wrapper(**kwargs):
        try:
            with guard(
                "ph_listing_leadtime",
                bulkhead_limit=1,
                cb_threshold=3,
                cb_reset=30.0,
            ):
                return fn(**kwargs)
        except BulkheadFull as exc:
            raise HTTPException(
                503,
                "PH上新时效正在计算，请稍后重试",
                headers={"Retry-After": "5"},
            ) from exc
        except CircuitOpen as exc:
            raise HTTPException(
                503,
                "PH上新时效数据源暂时繁忙，请稍后重试",
                headers={"Retry-After": str(int(exc.retry_after) + 1)},
            ) from exc
        except (SQLAlchemyError, OSError) as exc:
            raise HTTPException(
                503,
                "PH上新时效计算超时，请稍后重试",
                headers={"Retry-After": "30"},
            ) from exc

    return wrapper





def _to_float(v: Any) -> float:
    if v is None or v == "":
        return 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _rebate_credit_for_profit(expected_rebate: float, applied_rebate: float) -> float:
    expected = max(0.0, _to_float(expected_rebate))
    applied = max(0.0, _to_float(applied_rebate))
    return max(0.0, expected - applied)


def _tiered_rebate_amount(
    total_revenue: float,
    first_tier_sales_cap: Optional[float],
    total_sales_cap: Optional[float],
    reward_cap: Optional[float] = None,
) -> Optional[float]:
    """按新卖家礼包的 10% / 5% 两档规则计算累计应得奖励。"""
    revenue = max(0.0, _to_float(total_revenue))
    first_cap = _to_float(first_tier_sales_cap)
    total_cap = _to_float(total_sales_cap)
    if first_cap <= 0 or total_cap <= first_cap:
        return None

    first_tier_revenue = min(revenue, first_cap)
    second_tier_revenue = min(max(0.0, revenue - first_cap), total_cap - first_cap)
    reward = first_tier_revenue * 0.10 + second_tier_revenue * 0.05
    maximum_reward = _to_float(reward_cap)
    return min(reward, maximum_reward) if maximum_reward > 0 else reward


def _rebate_reward_stage(
    total_revenue: float,
    first_tier_sales_cap: Optional[float],
    total_sales_cap: Optional[float],
) -> Optional[str]:
    """返回当前新增销售适用的奖励阶段。"""
    first_cap = _to_float(first_tier_sales_cap)
    total_cap = _to_float(total_sales_cap)
    if first_cap <= 0 or total_cap <= first_cap:
        return None

    revenue = max(0.0, _to_float(total_revenue))
    if revenue >= total_cap:
        return "capped"
    if revenue >= first_cap:
        return "tier_2"
    return "tier_1"


def _reward_expiry_date(start_value: Any) -> Optional[date]:
    """首次可售日起一年有效，截止日为下一周年的前一天（含）。"""
    if isinstance(start_value, datetime):
        start = start_value.date()
    elif isinstance(start_value, date):
        start = start_value
    else:
        try:
            start = date.fromisoformat(str(start_value or "")[:10])
        except ValueError:
            return None

    try:
        anniversary = start.replace(year=start.year + 1)
    except ValueError:
        
        anniversary = date(start.year + 1, 3, 1)
    return anniversary - timedelta(days=1)


def _reward_day_counts(
    valid_until_value: Any,
    as_of_value: Any,
) -> Tuple[Optional[int], Optional[int]]:
    """返回（页面剩余计奖日，未来预测可计奖日）；前者包含今天。"""
    try:
        valid_until = (
            valid_until_value.date()
            if isinstance(valid_until_value, datetime)
            else valid_until_value
            if isinstance(valid_until_value, date)
            else date.fromisoformat(str(valid_until_value)[:10])
        )
        as_of = (
            as_of_value.date()
            if isinstance(as_of_value, datetime)
            else as_of_value
            if isinstance(as_of_value, date)
            else date.fromisoformat(str(as_of_value)[:10])
        )
    except (TypeError, ValueError):
        return None, None

    future_days = max(0, (valid_until - as_of).days)
    display_days = future_days + 1 if as_of <= valid_until else 0
    return display_days, future_days


def _forecast_breakeven_days(
    *,
    deficit: float,
    recent_profit: float,
    recent_revenue: float,
    recent_days: int,
    current_revenue: float,
    first_tier_sales_cap: Optional[float],
    total_sales_cap: Optional[float],
    remaining_reward_days: Optional[int] = None,
) -> Tuple[Optional[int], float]:
    """按 10% → 5% → 0% 且不越过到期日预测稳定回本。"""
    day_count = max(0, _to_int(recent_days))
    amount_needed = max(0.0, _to_float(deficit))
    if day_count <= 0 or amount_needed <= 0:
        return None, 0.0

    profit_rate = _to_float(recent_profit) / day_count
    revenue_rate = max(0.0, _to_float(recent_revenue) / day_count)
    first_cap = _to_float(first_tier_sales_cap)
    total_cap = _to_float(total_sales_cap)
    revenue = max(0.0, _to_float(current_revenue))

    
    if first_cap <= 0 or total_cap <= first_cap:
        return (
            math.ceil(amount_needed / profit_rate) if profit_rate > 0 else None,
            profit_rate,
        )

    stage = _rebate_reward_stage(revenue, first_cap, total_cap)
    current_reward_rate = 0.10 if stage == "tier_1" else 0.05 if stage == "tier_2" else 0.0
    reward_days_left = (
        None if remaining_reward_days is None
        else max(0.0, _to_float(remaining_reward_days))
    )
    if reward_days_left == 0:
        current_reward_rate = 0.0
    current_daily_rate = profit_rate + revenue_rate * current_reward_rate

    
    if profit_rate < 0:
        return None, current_daily_rate
    if revenue_rate <= 0:
        return (
            math.ceil(amount_needed / profit_rate) if profit_rate > 0 else None,
            profit_rate,
        )

    segments: List[Tuple[float, float]] = []
    if revenue < first_cap:
        segments.append((first_cap - revenue, 0.10))
    if revenue < total_cap:
        second_tier_start = max(revenue, first_cap)
        segments.append((total_cap - second_tier_start, 0.05))

    elapsed_days = 0.0
    remaining_deficit = amount_needed
    for segment_revenue, reward_rate in segments:
        if reward_days_left is not None and reward_days_left <= 0:
            break
        days_to_sales_boundary = segment_revenue / revenue_rate
        segment_days = (
            min(days_to_sales_boundary, reward_days_left)
            if reward_days_left is not None else days_to_sales_boundary
        )
        segment_daily_rate = profit_rate + revenue_rate * reward_rate
        segment_gain = segment_days * segment_daily_rate
        if segment_daily_rate > 0 and remaining_deficit <= segment_gain:
            return math.ceil(elapsed_days + remaining_deficit / segment_daily_rate), current_daily_rate
        remaining_deficit = max(0.0, remaining_deficit - segment_gain)
        elapsed_days += segment_days
        if reward_days_left is not None:
            reward_days_left -= segment_days
            if segment_days < days_to_sales_boundary:
                break

    if remaining_deficit <= 0:
        return math.ceil(elapsed_days), current_daily_rate
    if profit_rate <= 0:
        return None, current_daily_rate
    return math.ceil(elapsed_days + remaining_deficit / profit_rate), current_daily_rate


def _to_int(v: Any) -> int:
    return int(_to_float(v))


def _fmt_date(d) -> str:
    """JS formatDate 等价:YYYY-MM-DD。"""
    if d is None or str(d).strip().lower() in {"", "none", "null", "undefined", "-"}:
        return ""
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    if isinstance(d, date):
        return d.strftime("%Y-%m-%d")
    return str(d)[:10]


def _fmt_dt(d) -> Optional[str]:
    if not d:
        return None
    if isinstance(d, datetime):
        return d.isoformat()
    return str(d)


def _resolve_sid_filter(current_user, db, conn):
    return narrow_dashboard_sids(conn, _resolve_unselected_sid_filter(current_user, db, conn))


def _resolve_unselected_sid_filter(
    current_user: User,
    db: Session,
    conn,
) -> Optional[List[str]]:
    """门户 store-scope → 业务库 sid 列表。

    None = admin(不限制);[] = 普通员工无可见店铺(调用方短路返回空);list = 限制。
    替代 mwkj2 原按 person / merchandising / Person_in_charge 的过滤。
    """
    if is_admin(current_user):
        return None
    visible_ids = get_user_visible_store_ids(current_user, db)
    portal_names = (
        [s.name for s in db.query(Store).filter(Store.id.in_(visible_ids)).all()]
        if visible_ids else []
    )
    visible_sids = set(translate_portal_names_to_sids(conn, portal_names)) if portal_names else set()

    
    
    
    current_name = str(current_user.full_name or current_user.username or "").strip()
    if current_name and get_head_dept_ids(current_user, db):
        owner_rows = conn.execute(text("""
            SELECT DISTINCT sid
            FROM amz_shop_list
            WHERE REPLACE(REPLACE(TRIM(person_in_charge), CHAR(13), ''), CHAR(10), '') = :head_name
              AND sid IS NOT NULL
              AND (Store_status IS NULL OR Store_status <> '授权异常')
        """), {"head_name": current_name}).mappings().all()
        visible_sids.update(str(r["sid"]) for r in owner_rows if r["sid"] is not None)

    return sorted(visible_sids)


def _resolve_restock_operator_scope(current_user: User, db: Session) -> Optional[List[str]]:
    """运营产品看板的运营姓名数据范围。

    None 表示 admin 不限制；非 admin 继承门户部门负责人关系：
    普通运营只返回自己，负责人返回自己 + 下属组员。最终还会再叠加店铺 sid scope。
    """
    if is_admin(current_user):
        return None
    names = get_member_full_names_under_user_as_head(current_user, db) or []
    own_name = ((current_user.full_name or current_user.username or "") or "").strip()
    scoped_names: List[str] = []
    for name in names:
        clean = (name or "").strip()
        if clean and clean not in scoped_names:
            scoped_names.append(clean)
    if own_name and own_name not in scoped_names:
        scoped_names.insert(0, own_name)
    return scoped_names


def _resolve_scorecard_scope(current_user: User, db: Session, conn) -> Optional[List[str]]:
    return narrow_dashboard_sids(conn, _resolve_unselected_scorecard_scope(current_user, db, conn))


def _resolve_unselected_scorecard_scope(current_user: User, db: Session, conn) -> Optional[List[str]]:
    """铺货人员考核数据范围:按组织(负责人→自己+下属),取这些运营的所有店 sid。
    None=admin不限;[]=无范围。修复越权:原用门户 store 范围会让负责人看到跨组、非下属的运营。"""
    if is_admin(current_user):
        return None
    allowed_ops = _resolve_restock_operator_scope(current_user, db)  
    if not allowed_ops:
        return []
    p: Dict[str, Any] = {}
    op_in = _in_clause(allowed_ops, p, "scop")
    rows = conn.execute(text(f"""
        SELECT sid FROM amz_shop_list
        WHERE TRIM(REPLACE(REPLACE(Merchandising, CHAR(10), ''), CHAR(13), '')) IN ({op_in})
    """), p).mappings().all()
    sids = [str(r["sid"]) for r in rows if r["sid"] is not None]
    return sids if sids else []


def _sid_in_clause(
    sid_filter: Optional[List[str]],
    params: Dict[str, Any],
    col: str,
    prefix: str = "scope",
) -> str:
    """返回形如 ' AND s.sid IN (:scope0,:scope1)' 的片段并写入 params。

    sid_filter is None → '' (admin 不限制);[] → ' AND 1=0' (防御,调用方一般已短路)。
    """
    if sid_filter is None:
        return ""
    if not sid_filter:
        return " AND 1=0"
    ph = ",".join([f":{prefix}{i}" for i in range(len(sid_filter))])
    for i, v in enumerate(sid_filter):
        params[f"{prefix}{i}"] = str(v)
    return f" AND {col} IN ({ph})"


def _in_clause(values: List[Any], params: Dict[str, Any], prefix: str) -> str:
    """显式占位符的 IN (...) 片段(SQLAlchemy 不展开 list,需手动)。"""
    ph = ",".join([f":{prefix}{i}" for i in range(len(values))])
    for i, v in enumerate(values):
        params[f"{prefix}{i}"] = v
    return ph


def _ph_abandoned_product_match_sql(
    alias: str,
    params: Dict[str, Any],
    prefix: str,
    *,
    opening_window_days: int = PH_OPENING_WINDOW_DAYS,
    exclude_recent_days: int = PH_OPENING_EXCLUDE_RECENT_DAYS,
    include_api_skus: bool = True,
) -> tuple[str, int, Dict[str, Any]]:
    tag_name_key = f"{prefix}_tag_name_like"
    tag_id_key = f"{prefix}_tag_id_like"
    params[tag_name_key] = f"%{PH_ABANDONED_PRODUCT_TAG_NAME}%"
    params[tag_id_key] = f"%{PH_ABANDONED_PRODUCT_TAG_ID}%"
    clauses = [
        (
            f"(COALESCE(CAST({alias}.global_tags AS CHAR), '') LIKE :{tag_name_key} "
            f"OR COALESCE(CAST({alias}.global_tags AS CHAR), '') LIKE :{tag_id_key})"
        )
    ]
    api_skus: set[str] = set()
    meta: Dict[str, Any] = {
        "ok": True,
        "source": "productList.global_tags",
        "cached": True,
        "matched": 0,
    }
    if include_api_skus:
        api_skus, meta = get_ph_abandoned_product_skus(
            opening_window_days,
            exclude_recent_days,
        )
    if api_skus:
        sku_in = _in_clause(sorted(api_skus), params, f"{prefix}_sku")
        clauses.append(f"{alias}.sku IN ({sku_in})")
    return "(" + " OR ".join(clauses) + ")", len(api_skus), meta


def _normalize_category(raw: Optional[str], product_name: Optional[str],
                        mapping_dict: Dict[str, str]) -> str:
    """seller_category 原始值 → 统一中文类目(照搬 routes.js 解析链)。"""
    cat = (raw or "").strip()
    if not cat:
        cat = "未分类"
    if cat.startswith("["):
        inner = cat.strip("[]")
        first = inner.split(",")[0].strip().strip('"').strip("'")
        cat = first or "未分类"
    else:
        cat = cat.replace("[", "").replace("]", "").replace('"', "")
    if " in " in cat:
        cat = cat.split(" in ")[-1].strip()
    if " en " in cat:
        cat = cat.split(" en ")[-1].strip()
    if cat in mapping_dict:
        cat = mapping_dict[cat]
    if cat == "未分类":
        kw = _match_keyword_cat(product_name)
        if kw:
            return kw
    return cat or "未分类"


def _match_keyword_cat(name: Optional[str]) -> Optional[str]:
    if not name:
        return None
    for keywords, cat in _KEYWORD_RULES:
        for kw in keywords:
            if kw in name:
                return cat
    return None


def _fetch_category_mapping(conn) -> Dict[str, str]:
    try:
        rows = conn.execute(
            text("SELECT original_category, unified_chinese FROM category_mapping")
        ).fetchall()
        return {r[0]: r[1] for r in rows if r[0]}
    except Exception:
        return {}


def _shop_ccy(shop: Optional[str], fallback: Optional[str]) -> str:
    """routes.js shopCcy:fallback 优先,否则 -XX 后缀映射,兜底 USD。"""
    if fallback:
        return fallback
    s = str(shop or "")
    if len(s) >= 3 and s[-3] == "-" and s[-2:].isalpha() and s[-2:].isupper():
        return SITE_CCY.get(s[-2:], "USD")
    
    import re
    m = re.search(r"-([A-Z]{2})$", s)
    return (m and SITE_CCY.get(m.group(1))) or "USD"





def _mwkj_role(current_user: User) -> str:
    """把门户角色压成 mwkj2 原前端认识的 admin / leader / operator。"""
    if is_admin(current_user):
        return "admin"
    role = getattr(current_user, "role", None)
    code = (getattr(role, "code", None) or getattr(role, "name", None) or "").lower()
    if code in {"leader", "manager", "supervisor", "lead"}:
        return "leader"
    return "operator"


@router.get("/auth/me")
def auth_me(current_user: User = Depends(get_current_active_user)):
    """返回 {username, displayName, role}。role admin / operator 供原前端 header 渲染。"""
    return {
        "username": current_user.username,
        "displayName": (getattr(current_user, "full_name", None) or current_user.username),
        "role": _mwkj_role(current_user),
    }


@router.post("/auth/change-password")
def auth_change_password(
    payload: Dict[str, Any],
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """兼容 mwkj2 原前端的 POST /api/auth/change-password。

    原 shape: {oldPassword,newPassword};门户本人改密是 /api/users/me/change-password。
    这里保持旧页面零改动,但落到同一张门户 users 表。
    """
    old_password = str(payload.get("oldPassword") or payload.get("old_password") or "")
    new_password = str(payload.get("newPassword") or payload.get("new_password") or "").strip()
    if not old_password or not new_password:
        raise HTTPException(400, "oldPassword and newPassword required")
    if len(new_password) < 6:
        raise HTTPException(400, "password must be at least 6 characters")
    if not verify_password(old_password, current_user.hashed_password):
        raise HTTPException(401, "old password incorrect")
    user = db.query(User).get(current_user.id)
    user.hashed_password = get_password_hash(new_password)
    if hasattr(user, "must_change_password"):
        user.must_change_password = False
    db.commit()
    return {"ok": True}







@router.get("/filter-options")
def filter_options(
    person: Optional[str] = None,
    merchandising: Optional[str] = None,
    group_type: Optional[str] = None,
    exclude_disabled: bool = False,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        allowed_operator_names: Optional[List[str]] = None
        explicit_person_menu = False
        if not is_admin(current_user):
            explicit_person_menu = _has_explicit_amz_person_menu(current_user, db)
            if not explicit_person_menu:
                allowed_operator_names = get_member_full_names_under_user_as_head(current_user, db)
                current_name = str(current_user.full_name or current_user.username or "").strip()
                if current_name and current_name not in allowed_operator_names:
                    allowed_operator_names = [current_name, *allowed_operator_names]

        
        
        p_params: Dict[str, Any] = {}
        p_scope = "" if is_admin(current_user) else _sid_in_clause(sid_filter, p_params, "sid", "scope")
        p_names = ""
        if allowed_operator_names is not None:
            p_names = " AND 1=0" if not allowed_operator_names else f" AND person_in_charge IN ({_in_clause(allowed_operator_names, p_params, 'pname')})"
        p_in = _in_clause(GROUP_LEADERS, p_params, "gl")
        person_rows = conn.execute(text(f"""
            SELECT DISTINCT person_in_charge as name, Marketing_Team as group_name FROM amz_shop_list
            WHERE person_in_charge IN ({p_in}) {p_scope}{p_names} ORDER BY person_in_charge
        """), p_params).mappings().all()

        m_params: Dict[str, Any] = {}
        m_scope = "" if is_admin(current_user) else _sid_in_clause(sid_filter, m_params, "sid", "scope")
        m_names = ""
        if allowed_operator_names is not None:
            m_names = " AND 1=0" if not allowed_operator_names else f" AND Merchandising IN ({_in_clause(allowed_operator_names, m_params, 'mname')})"
        m_in = _in_clause(FILTER_OPTION_EXCLUDED_LEADERS, m_params, "gl")
        m_leader_exclude = "" if allowed_operator_names is not None else f"AND Merchandising NOT IN ({m_in})"
        merch_rows = conn.execute(text(f"""
            SELECT DISTINCT Merchandising FROM amz_shop_list
            WHERE Merchandising IS NOT NULL AND Merchandising != ''
            {m_scope}
            {m_names}
            {m_leader_exclude}
            AND Merchandising IN (
                SELECT DISTINCT Merchandising FROM amz_shop_list WHERE Store_status = '正常'
            )
            ORDER BY Merchandising
        """), m_params).mappings().all()

        
        shop_rows = []
        if sid_filter == []:
            shops: List[str] = []
            group_types: List[str] = []
        else:
            s_params: Dict[str, Any] = {}
            scope = _sid_in_clause(sid_filter, s_params, "sid", "scope")
            person_filter = ""
            if person and person != "all":
                person_filter += " AND person_in_charge = :person"
                s_params["person"] = person
            if merchandising and merchandising != "all":
                person_filter += " AND Merchandising = :merchandising"
                s_params["merchandising"] = merchandising
            filter_group_type = ""
            
            status_filter = " AND TRIM(COALESCE(Store_status, '')) NOT IN ('停用', '已停用', '关停', '授权异常')" if exclude_disabled else ""
            if group_type == "jp":
                filter_group_type = f" AND {reporting_team_condition('jp', 'Marketing_Team', 'sid', s_params, 'filter_team', JP_GROUPS)}"
            elif group_type == "ph":
                filter_group_type = f" AND {reporting_team_condition('ph', 'Marketing_Team', 'sid', s_params, 'filter_team', PH_REPORTING_GROUPS)}"
            shop_rows = conn.execute(text(f"""
                SELECT DISTINCT sid, Shop_Name as shop_name, Marketing_Team as team_name, Merchandising as operator_name FROM amz_shop_list
                WHERE Shop_Name IS NOT NULL AND Shop_Name != ''
                {scope}
                {person_filter}
                {filter_group_type}
                {status_filter}
                ORDER BY shop_name
            """), s_params).mappings().all()
            shops = [r["shop_name"] for r in shop_rows]
            kinds = {reporting_kind(r['team_name'], r.get('sid')) for r in shop_rows}
            group_types = [kind for kind in ('jp', 'ph') if kind in kinds]

        return {
            "persons": [{"name": r["name"], "group_name": r["group_name"]} for r in person_rows],
            "Merchandis": [r["Merchandising"] for r in merch_rows],
            "shops": shops,
            "shop_operators": {r["shop_name"]: r["operator_name"] or "" for r in shop_rows},
            "group_types": group_types,
        }





NEW_ARRIVAL_FRESHNESS_STALE_MINUTES = 180


def _build_new_arrival_freshness(
    month_stats: Optional[Mapping[str, Any]],
    *,
    has_visible_scope: bool,
) -> Dict[str, Any]:
    updated_at = month_stats.get("new_arrival_updated_at") if month_stats else None
    raw_age = month_stats.get("new_arrival_age_minutes") if month_stats else None
    age_minutes = max(0, _to_int(raw_age)) if raw_age is not None else None
    possibly_incomplete = bool(
        has_visible_scope
        and (
            updated_at is None
            or age_minutes is None
            or age_minutes > NEW_ARRIVAL_FRESHNESS_STALE_MINUTES
        )
    )
    return {
        "hasVisibleScope": has_visible_scope,
        "updatedAt": _fmt_dt(updated_at),
        "ageMinutes": age_minutes,
        "staleAfterMinutes": NEW_ARRIVAL_FRESHNESS_STALE_MINUTES,
        "possiblyIncomplete": possibly_incomplete,
    }


@router.get("/inventory-overview")
@cached_endpoint(ttl=600)  
def inventory_overview(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    empty = {
        "totalInventory": 0, "inboundInventory": 0, "newProductCount": 0,
        "avgDailySales": 0, "thisMonthCount": 0, "lastMonthCount": 0, "monthOverMonth": None,
        "newArrivalFreshness": _build_new_arrival_freshness(
            None, has_visible_scope=False
        ),
    }
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return empty

        
        
        where_params: Dict[str, Any] = {}
        group_params: Dict[str, Any] = {}
        where_sql = "1=1"
        group_filter_sql = "1=1"

        if group_type == "jp":
            ji = _in_clause(JP_GROUPS, where_params, "team")
            jig = _in_clause(JP_GROUPS, group_params, "team")
            where_sql += f" AND {reporting_filter('jp', f's.Marketing_Team IN ({ji})', 's.sid')}"
            group_filter_sql += f" AND {reporting_filter('jp', f's.Marketing_Team IN ({jig})', 's.sid')}"
        elif group_type == "ph":
            pi = _in_clause(PH_REPORTING_GROUPS, where_params, "team")
            pig = _in_clause(PH_REPORTING_GROUPS, group_params, "team")
            where_sql += f" AND {reporting_filter('ph', f's.Marketing_Team IN ({pi})', 's.sid')}"
            group_filter_sql += f" AND {reporting_filter('ph', f's.Marketing_Team IN ({pig})', 's.sid')}"
        if shop:
            where_sql += " AND s.Shop_Name = :shop"
            group_filter_sql += " AND s.Shop_Name = :shop"
            where_params["shop"] = shop
            group_params["shop"] = shop

        
        where_sql += _sid_in_clause(sid_filter, where_params, "s.sid", "wscope")
        group_filter_sql += _sid_in_clause(sid_filter, group_params, "s.sid", "gscope")

        
        new_product_where = f"n.shelf_date >= DATE_SUB(CURDATE(), INTERVAL 30 DAY) AND {group_filter_sql}"
        np_params = dict(group_params)

        
        fba_stats = conn.execute(text(f"""
            SELECT
                SUM(
                    CAST(f.FBA_Available AS UNSIGNED) +
                    CAST(f.Pending_Transfer AS UNSIGNED) +
                    CAST(f.In_Transfer AS UNSIGNED) +
                    CAST(f.Pending_Shipment AS UNSIGNED) +
                    CAST(f.In_Transit_Standard AS UNSIGNED) +
                    CAST(f.In_Stocking AS UNSIGNED)
                ) as total_inventory,
                SUM(
                    CAST(f.Pending_Transfer AS UNSIGNED) +
                    CAST(f.In_Transfer AS UNSIGNED) +
                    CAST(f.Pending_Shipment AS UNSIGNED) +
                    CAST(f.In_Transit_Standard AS UNSIGNED) +
                    CAST(f.In_Stocking AS UNSIGNED)
                ) as total_inbound
            FROM fba f
            LEFT JOIN amz_shop_list s ON f.sid = s.sid
            WHERE {where_sql}
        """), where_params).mappings().first()

        
        new_count_row = conn.execute(text(f"""
            SELECT COUNT(DISTINCT n.asin) as new_count
            FROM new_arrival_monitoring_history n
            LEFT JOIN amz_shop_list s ON n.sid = s.sid
            WHERE {new_product_where}
        """), np_params).mappings().first()

        
        new_products = conn.execute(text(f"""
            SELECT DISTINCT n.sid, n.asin
            FROM new_arrival_monitoring_history n
            LEFT JOIN amz_shop_list s ON n.sid = s.sid
            WHERE {new_product_where}
        """), np_params).mappings().all()

        avg_daily_sales: Any = 0
        if new_products:
            asin_list = list({p["asin"] for p in new_products})
            sid_list = list({p["sid"] for p in new_products})
            yesterday = datetime.now() - timedelta(days=1)
            end_date_str = _fmt_date(yesterday) + " 23:59:59"
            start_date = yesterday - timedelta(days=6)
            start_date_str = _fmt_date(start_date) + " 00:00:00"

            sp: Dict[str, Any] = {"sd": start_date_str, "ed": end_date_str}
            ain = _in_clause(asin_list, sp, "a")
            sin = _in_clause(sid_list, sp, "sid")
            sales_stats = conn.execute(text(f"""
                SELECT SUM(Sales) as total_sales
                FROM sale_all
                WHERE order_time >= :sd AND order_time <= :ed
                AND ASIN IN ({ain}) AND sid IN ({sin})
            """), sp).mappings().first()
            total_sales_7d = _to_int(sales_stats["total_sales"]) if sales_stats else 0
            avg_daily_sales = round(total_sales_7d / 7, 1)

        
        month_stats = conn.execute(text(f"""
            SELECT
                COUNT(DISTINCT CASE
                    WHEN n.shelf_date >= DATE_FORMAT(CURDATE(), '%Y-%m-01')
                     AND n.shelf_date <= CURDATE()
                    THEN n.asin END) as this_month,
                COUNT(DISTINCT CASE
                    WHEN n.shelf_date >= DATE_FORMAT(DATE_SUB(CURDATE(), INTERVAL 1 MONTH), '%Y-%m-01')
                     AND n.shelf_date < DATE_FORMAT(CURDATE(), '%Y-%m-01')
                    THEN n.asin END) as last_month_total,
                COUNT(DISTINCT CASE
                    WHEN n.shelf_date >= DATE_FORMAT(DATE_SUB(CURDATE(), INTERVAL 1 MONTH), '%Y-%m-01')
                     AND n.shelf_date <= DATE_SUB(CURDATE(), INTERVAL 1 MONTH)
                    THEN n.asin END) as last_month_same_period,
                MAX(n.updated_at) as new_arrival_updated_at,
                TIMESTAMPDIFF(MINUTE, MAX(n.updated_at), NOW()) as new_arrival_age_minutes
            FROM new_arrival_monitoring_history n
            LEFT JOIN amz_shop_list s ON n.sid = s.sid
            WHERE {group_filter_sql}
        """), group_params).mappings().first()

        this_month = _to_int(month_stats["this_month"]) if month_stats else 0
        last_month_total = _to_int(month_stats["last_month_total"]) if month_stats else 0
        last_month_same = _to_int(month_stats["last_month_same_period"]) if month_stats else 0
        mom = (
            round(((this_month - last_month_same) / last_month_same) * 100, 1)
            if last_month_same > 0 else None
        )

        return {
            "totalInventory": _to_int(fba_stats["total_inventory"]) if fba_stats else 0,
            "inboundInventory": _to_int(fba_stats["total_inbound"]) if fba_stats else 0,
            "newProductCount": (new_count_row["new_count"] if new_count_row else 0) or 0,
            "avgDailySales": avg_daily_sales or 0,
            "thisMonthCount": this_month,
            "lastMonthCount": last_month_total,
            
            "monthOverMonth": (None if mom is None else f"{mom:.1f}"),
            "newArrivalFreshness": _build_new_arrival_freshness(
                month_stats, has_visible_scope=True
            ),
        }


@router.get("/inventory-diagnosis")
@cached_endpoint(ttl=600)  
def inventory_diagnosis(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    empty = {
        "summary": {
            "status": "暂无数据", "status_tone": "neutral", "sku_count": 0,
            "total_inventory": 0, "available_inventory": 0, "sales_7d": 0, "sales_30d": 0,
            "cover_days": 0, "risk_sku_count": 0, "risk_inventory": 0, "stagnant_inventory_rate": 0,
            "diagnosis": "当前筛选范围暂无库存诊断数据。",
        },
        "buckets": [],
        "operators": [],
        "actions": [],
        "generated_at": datetime.utcnow().isoformat() + "Z",
    }
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return empty

        params: Dict[str, Any] = {}
        where_sql = "s.Store_status LIKE '%正常%' AND l.local_sku IS NOT NULL AND l.local_sku <> ''"
        if group_type == "jp":
            ji = _in_clause(JP_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('jp', f's.Marketing_Team IN ({ji})', 's.sid')}"
        elif group_type == "ph":
            pi = _in_clause(PH_REPORTING_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('ph', f's.Marketing_Team IN ({pi})', 's.sid')}"
        if shop:
            where_sql += " AND s.Shop_Name = :shop"
            params["shop"] = shop
        where_sql += _sid_in_clause(sid_filter, params, "s.sid", "scope")

        rows = conn.execute(text(f"""
            WITH product_base AS (
                SELECT
                    l.sid,
                    l.asin,
                    l.local_sku,
                    l.seller_sku,
                    COALESCE(l.local_name, l.item_name, '') AS product_name,
                    s.Shop_Name AS shop_name,
                    COALESCE(NULLIF(s.Merchandising, ''), :unassigned) AS operator_name,
                    s.Marketing_Team AS team_name,
                    COALESCE(CAST(NULLIF(f.FBA_Available, '') AS UNSIGNED), 0) AS available_inventory,
                    (
                        COALESCE(CAST(NULLIF(f.Pending_Transfer, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.In_Transfer, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.Pending_Shipment, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.Planned_Stock_In, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.In_Transit_Standard, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.In_Stocking, '') AS UNSIGNED), 0)
                    ) AS inbound_inventory,
                    (
                        COALESCE(CAST(NULLIF(f.FBA_Available, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.Pending_Transfer, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.In_Transfer, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.Pending_Shipment, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.Planned_Stock_In, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.In_Transit_Standard, '') AS UNSIGNED), 0) +
                        COALESCE(CAST(NULLIF(f.In_Stocking, '') AS UNSIGNED), 0)
                    ) AS total_inventory
                FROM listing l
                JOIN amz_shop_list s ON l.sid = s.sid
                LEFT JOIN fba f ON l.sid = f.sid AND l.local_sku = f.SKU
                WHERE {where_sql}
            ),
            sales_agg AS (
                SELECT
                    b.sid,
                    b.asin,
                    COALESCE(SUM(CASE
                        WHEN sa.order_time >= DATE_SUB(CURDATE(), INTERVAL 7 DAY)
                         AND sa.order_time < CURDATE()
                        THEN sa.Sales ELSE 0 END), 0) AS sales_7d,
                    COALESCE(SUM(CASE
                        WHEN sa.order_time >= DATE_SUB(CURDATE(), INTERVAL 14 DAY)
                         AND sa.order_time < DATE_SUB(CURDATE(), INTERVAL 7 DAY)
                        THEN sa.Sales ELSE 0 END), 0) AS sales_prev_7d,
                    COALESCE(SUM(CASE
                        WHEN sa.order_time >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
                         AND sa.order_time < CURDATE()
                        THEN sa.Sales ELSE 0 END), 0) AS sales_30d
                FROM product_base b
                LEFT JOIN sale_all sa ON sa.sid = b.sid
                    AND sa.ASIN = b.asin
                    AND sa.order_time >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
                    AND sa.order_time < CURDATE()
                GROUP BY b.sid, b.asin
            )
            SELECT b.*, a.sales_7d, a.sales_prev_7d, a.sales_30d
            FROM product_base b
            LEFT JOIN sales_agg a ON a.sid = b.sid AND a.asin = b.asin
        """), {**params, "unassigned": UNASSIGNED_NAME}).mappings().all()

    if not rows:
        return empty

    bucket_order = ["断货风险", "入库缓冲", "增长中", "持续销售", "下降中", "滞销", "库存积压", "观察"]
    buckets: Dict[str, Dict[str, Any]] = {
        name: {"name": name, "sku_count": 0, "inventory": 0, "available_inventory": 0, "sales_7d": 0}
        for name in bucket_order
    }
    operators: Dict[str, Dict[str, Any]] = {}
    actions: List[Dict[str, Any]] = []
    total_inventory = available_inventory = sales_7d_total = sales_30d_total = 0.0
    risk_sku_count = risk_inventory = stagnant_inventory = 0.0

    def classify(inv: float, available: float, inbound: float, sales_7d: float, prev_7d: float, sales_30d: float) -> tuple[str, str, int]:
        avg_daily = sales_7d / 7 if sales_7d > 0 else 0
        cover_days = available / avg_daily if avg_daily > 0 else (999 if available > 0 else 0)
        total_cover_days = inv / avg_daily if avg_daily > 0 else (999 if inv > 0 else 0)
        trend_rate = (sales_7d - prev_7d) / prev_7d if prev_7d > 0 else (1 if sales_7d > 0 else 0)
        if sales_7d > 0 and cover_days <= 14:
            if inbound > 0 and total_cover_days > 14:
                return "入库缓冲", f"可售库存约 {cover_days:.1f} 天，含入库/在途约 {total_cover_days:.1f} 天", 76
            return "断货风险", f"可售库存约 {cover_days:.1f} 天，销量仍在跑", 100
        if inv > 0 and sales_30d <= 0:
            return "滞销", "近30天无销量但仍有库存", 90
        if inv > 0 and sales_30d > 0 and cover_days >= 120:
            return "库存积压", f"库存覆盖约 {cover_days:.0f} 天", 82
        if prev_7d >= 3 and trend_rate <= -0.3:
            return "下降中", f"近7天较上7天下降 {abs(trend_rate) * 100:.0f}%", 72
        if sales_7d >= 3 and trend_rate >= 0.3:
            return "增长中", f"近7天较上7天增长 {trend_rate * 100:.0f}%", 68
        if sales_7d > 0:
            return "持续销售", "近7天持续有出单", 45
        return "观察", "销量暂弱，继续观察", 30

    action_text = {
        "断货风险": "优先确认补货或调拨，避免正在出单的链接断货。",
        "入库缓冲": "跟进入库、调拨或在途到仓进度，确保可售库存不断档。",
        "滞销": "检查价格、广告、主图与评价；必要时清库存。",
        "库存积压": "降低采购节奏，评估促销或广告消化。",
        "下降中": "排查广告、竞价、排名、价格与竞品变化。",
        "增长中": "保护库存，确认后续补货计划。",
    }

    for r in rows:
        inv = _to_float(r.get("total_inventory"))
        available = _to_float(r.get("available_inventory"))
        inbound = _to_float(r.get("inbound_inventory"))
        s7 = _to_float(r.get("sales_7d"))
        prev7 = _to_float(r.get("sales_prev_7d"))
        s30 = _to_float(r.get("sales_30d"))
        avg_daily = s7 / 7 if s7 > 0 else 0
        cover_days = round(available / avg_daily, 1) if avg_daily > 0 else (999 if available > 0 else 0)
        total_cover_days = round(inv / avg_daily, 1) if avg_daily > 0 else (999 if inv > 0 else 0)
        bucket, reason, base_score = classify(inv, available, inbound, s7, prev7, s30)

        total_inventory += inv
        available_inventory += available
        sales_7d_total += s7
        sales_30d_total += s30
        buckets[bucket]["sku_count"] += 1
        buckets[bucket]["inventory"] += inv
        buckets[bucket]["available_inventory"] += available
        buckets[bucket]["sales_7d"] += s7
        operator_name = r.get("operator_name") or UNASSIGNED_NAME
        op = operators.setdefault(operator_name, {
            "operator_name": operator_name, "sku_count": 0, "inventory": 0, "sales_7d": 0,
            "risk_sku_count": 0, "stagnant_sku_count": 0, "stockout_sku_count": 0,
            "growth_sku_count": 0, "decline_sku_count": 0,
        })
        op["sku_count"] += 1
        op["inventory"] += inv
        op["sales_7d"] += s7
        if bucket in {"断货风险", "入库缓冲", "滞销", "库存积压", "下降中"}:
            risk_sku_count += 1
            risk_inventory += inv
            op["risk_sku_count"] += 1
        if bucket == "滞销":
            stagnant_inventory += inv
            op["stagnant_sku_count"] += 1
        elif bucket == "断货风险":
            op["stockout_sku_count"] += 1
        elif bucket == "增长中":
            op["growth_sku_count"] += 1
        elif bucket == "下降中":
            op["decline_sku_count"] += 1

        if bucket in action_text:
            actions.append({
                "priority": round(base_score + min(inv / 100, 12) + min(s7, 10), 1),
                "type": bucket,
                "shop_name": r.get("shop_name") or "",
                "operator_name": operator_name,
                "sku": r.get("local_sku") or r.get("seller_sku") or "",
                "asin": r.get("asin") or "",
                "product_name": r.get("product_name") or "",
                "inventory": int(inv),
                "available_inventory": int(available),
                "inbound_inventory": int(inbound),
                "sales_7d": int(s7),
                "sales_prev_7d": int(prev7),
                "sales_30d": int(s30),
                "cover_days": cover_days,
                "total_cover_days": total_cover_days,
                "reason": reason,
                "suggestion": action_text[bucket],
            })

    cover_days_total = round(available_inventory / (sales_7d_total / 7), 1) if sales_7d_total > 0 else 0
    stagnant_rate = round((stagnant_inventory / total_inventory) * 100, 1) if total_inventory > 0 else 0
    risk_rate = (risk_sku_count / len(rows)) if rows else 0
    if risk_rate >= 0.35 or stagnant_rate >= 35:
        status, tone = "高风险", "bad"
    elif risk_rate >= 0.18 or stagnant_rate >= 20:
        status, tone = "需关注", "warn"
    else:
        status, tone = "健康", "ok"

    bucket_list = []
    for item in buckets.values():
        item["inventory"] = int(item["inventory"])
        item["available_inventory"] = int(item["available_inventory"])
        item["sales_7d"] = int(item["sales_7d"])
        bucket_list.append(item)

    operator_list = []
    for op in operators.values():
        op["inventory"] = int(op["inventory"])
        op["sales_7d"] = int(op["sales_7d"])
        op["risk_rate"] = round(op["risk_sku_count"] / op["sku_count"] * 100, 1) if op["sku_count"] else 0
        operator_list.append(op)
    operator_list.sort(key=lambda x: (x["risk_sku_count"], x["inventory"]), reverse=True)
    actions.sort(key=lambda x: x["priority"], reverse=True)

    diagnosis = (
        f"当前 {len(rows)} 个SKU，库存覆盖约 {cover_days_total} 天；"
        f"风险SKU {int(risk_sku_count)} 个，滞销库存占比 {stagnant_rate}%。"
    )

    return {
        "summary": {
            "status": status,
            "status_tone": tone,
            "sku_count": len(rows),
            "total_inventory": int(total_inventory),
            "available_inventory": int(available_inventory),
            "sales_7d": int(sales_7d_total),
            "sales_30d": int(sales_30d_total),
            "cover_days": cover_days_total,
            "risk_sku_count": int(risk_sku_count),
            "risk_inventory": int(risk_inventory),
            "stagnant_inventory_rate": stagnant_rate,
            "diagnosis": diagnosis,
        },
        "buckets": bucket_list,
        "operators": operator_list[:12],
        "actions": actions[:12],
        "generated_at": datetime.utcnow().isoformat() + "Z",
    }






@router.get("/fba-status")
def fba_status(
    group_type: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        
        
        
        if sid_filter is not None:
            return []

        
        
        
        rows = conn.execute(text("""
            SELECT shipment_status, COUNT(DISTINCT shipment_id) as count
            FROM fba_shipments
            GROUP BY shipment_status
        """)).mappings().all()

        return [{"name": r["shipment_status"], "value": r["count"]} for r in rows]










@router.get("/new-arrival-monitoring-today")
def new_arrival_monitoring_today(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    date: Optional[str] = None,
    page: int = 1,
    page_size: int = 10,
    merchandising: Optional[str] = None,
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    parsed_page = max(1, page)
    parsed_page_size = max(1, min(page_size, 200))
    offset = (parsed_page - 1) * parsed_page_size

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {"date": "近90天", "page": parsed_page, "page_size": parsed_page_size, "total": 0, "data": []}

        
        params: Dict[str, Any] = {}
        where_sql = "h.listing_time IS NOT NULL AND h.listing_time >= DATE_SUB(CURDATE(), INTERVAL 90 DAY)"
        if group_type == "jp":
            ji = _in_clause(JP_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('jp', f'h.group_name IN ({ji})', 'h.sid')}"
        elif group_type == "ph":
            pi = _in_clause(PH_REPORTING_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('ph', f'h.group_name IN ({pi})', 'h.sid')}"
        if shop:
            where_sql += " AND (h.shop_name = :shop OR h.sid = :shop)"
            params["shop"] = shop
        where_sql += (
            " AND (h.group_name != '演示业务组01' OR h.group_name IS NULL "
            "OR h.shop_name NOT LIKE 'BT%' OR h.shop_name LIKE 'BT28%')"
        )
        where_sql += _sid_in_clause(sid_filter, params, "h.sid", "scope")

        
        
        
        def _nf(v):
            if v is None:
                return None
            s = str(v).strip()
            return None if s in ("", "all") else s
        merch = _nf(merchandising)
        pers = _nf(person)
        op_join = " LEFT JOIN amz_shop_list s ON h.sid = s.sid" if (merch or pers) else ""
        if merch:
            where_sql += " AND s.Merchandising = :opmerch"
            params["opmerch"] = merch
        if pers:
            where_sql += " AND s.person_in_charge = :opperson"
            params["opperson"] = pers

        
        count_params = dict(params)
        total_row = conn.execute(text(f"""
            SELECT COUNT(*) AS total FROM (
                SELECT h.sid
                FROM new_arrival_monitoring_history h
                INNER JOIN (
                    SELECT sid, asin, MAX(event_date) as max_ed
                    FROM new_arrival_monitoring_history GROUP BY sid, asin
                ) latest ON h.sid = latest.sid AND h.asin = latest.asin AND h.event_date = latest.max_ed{op_join}
                WHERE {where_sql}
            ) t
        """), count_params).mappings().first()
        total = _to_int(total_row["total"]) if total_row else 0

        page_params = dict(params)
        page_params["lim"] = parsed_page_size
        page_params["off"] = offset
        rows = conn.execute(text(f"""
            SELECT
                h.shop_name, h.sid, h.sku, h.asin, h.msk, h.product_name, h.image_url,
                DATE_FORMAT(h.listing_time, '%Y-%m-%d') as listing_time,
                DATE_FORMAT(h.shelf_time, '%Y-%m-%d') as shelf_time,
                DATE_FORMAT(h.arrival_time, '%Y-%m-%d') as arrival_time,
                COALESCE(live_fba.live_fulfillable, h.fulfillable, 0) as fulfillable,
                COALESCE(live_fba.live_inbound, h.inbound, 0) as inbound,
                COALESCE(h.sales_7d, 0) as sales_7d,
                COALESCE(h.sales_14d, 0) as sales_14d,
                COALESCE(h.sales_21d, 0) as sales_21d,
                COALESCE(h.sales_30d, 0) as sales_30d,
                DATE_FORMAT(h.shelf_d7, '%Y-%m-%d') as d7,
                DATE_FORMAT(h.shelf_d14, '%Y-%m-%d') as d14,
                DATE_FORMAT(h.shelf_d21, '%Y-%m-%d') as d21,
                DATE_FORMAT(h.shelf_d30, '%Y-%m-%d') as d30,
                h.person_in_charge, h.group_name,
                COALESCE(recent7.recent_sales_7d, 0) as recent_sales_7d
            FROM new_arrival_monitoring_history h
            INNER JOIN (
                SELECT sid, asin, MAX(event_date) as max_ed
                FROM new_arrival_monitoring_history GROUP BY sid, asin
            ) latest ON h.sid = latest.sid AND h.asin = latest.asin AND h.event_date = latest.max_ed{op_join}
            LEFT JOIN (
                SELECT sid, ASIN, SUM(Sales) as recent_sales_7d
                FROM sale_all
                WHERE order_time >= DATE_SUB(NOW(), INTERVAL 7 DAY)
                GROUP BY sid, ASIN
            ) recent7 ON h.sid = recent7.sid AND h.asin = recent7.ASIN
            LEFT JOIN (
                SELECT sid, ASIN,
                    SUM(FBA_Available) as live_fulfillable,
                    SUM(COALESCE(Pending_Transfer,0) + COALESCE(Pending_Shipment,0) + COALESCE(Planned_Stock_In,0) + COALESCE(In_Transit_Actual,0)) as live_inbound
                FROM fba
                GROUP BY sid, ASIN
            ) live_fba ON h.sid = live_fba.sid AND h.asin = live_fba.ASIN
            WHERE {where_sql}
            ORDER BY h.shelf_time DESC, h.asin ASC, h.sid ASC
            LIMIT :lim OFFSET :off
        """), page_params).mappings().all()

        data = []
        for r in rows:
            data.append({
                "shop_name": r["shop_name"], "sid": r["sid"], "sku": r["sku"], "asin": r["asin"],
                "msk": r["msk"], "product_name": r["product_name"], "image_url": r["image_url"],
                "listing_time": r["listing_time"], "shelf_time": r["shelf_time"],
                "arrival_time": r["arrival_time"] or r["shelf_time"],
                "fulfillable": _to_int(r["fulfillable"]), "inbound": _to_int(r["inbound"]),
                "recent_sales_7d": _to_int(r["recent_sales_7d"]),
                "sales_7d": _to_int(r["sales_7d"]), "sales_14d": _to_int(r["sales_14d"]),
                "sales_21d": _to_int(r["sales_21d"]), "sales_30d": _to_int(r["sales_30d"]),
                "shelf_dates": {"d7": r["d7"], "d14": r["d14"], "d21": r["d21"], "d30": r["d30"]},
                "person_in_charge": r["person_in_charge"], "group_name": r["group_name"],
                "ai_advice": None,
                "bid_risk": None,
            })

        return {
            "date": "近90天",
            "page": parsed_page,
            "page_size": parsed_page_size,
            "total": total,
            "data": data,
        }





def _build_sku_site_map(conn, mapping_dict: Dict[str, str]) -> Dict[str, str]:
    """SKU+站点 → 已知分类(routes.js getGlobalCatRows + __buildSkuSiteEntry,不按 sid 过滤)。"""
    sku_site: Dict[str, str] = {}
    try:
        rows = conn.execute(text(f"""
            SELECT l.local_sku AS local_sku, s.Shop_Name AS shop_name,
                   COALESCE(NULLIF(l.seller_category, ''), NULLIF(l.seller_category_new, '')) AS seller_category
            FROM listing l
            LEFT JOIN amz_shop_list s ON l.sid = s.sid
            WHERE l.local_sku IS NOT NULL AND l.local_sku != ''
              AND (l.seller_category IS NOT NULL AND l.seller_category != ''
                   OR l.seller_category_new IS NOT NULL AND l.seller_category_new != '')
              AND s.Shop_Name IS NOT NULL
              AND (
                    {OPEN_DATE_AS_DATE} >= DATE_SUB(CURDATE(), INTERVAL 180 DAY)
                    OR {OPEN_DATE_AS_DATE} IS NULL
                  )
        """)).mappings().all()
    except Exception:
        return sku_site
    for r in rows:
        local_sku = r["local_sku"]
        shop_name = r["shop_name"]
        raw = r["seller_category"]
        if not local_sku or not shop_name or not raw:
            continue
        cat = (raw or "").strip()
        if cat.startswith("["):
            inner = cat.strip("[]")
            cat = inner.split(",")[0].strip().strip('"').strip("'")
        else:
            cat = cat.replace("[", "").replace("]", "").replace('"', "")
        if " in " in cat:
            cat = cat.split(" in ")[-1].strip()
        if " en " in cat:
            cat = cat.split(" en ")[-1].strip()
        if cat in mapping_dict:
            cat = mapping_dict[cat]
        if not cat or cat == "未分类":
            continue
        site = shop_name.split("-")[-1]
        key = f"{local_sku}_{site}"
        sku_site.setdefault(key, cat)
    return sku_site






@router.get("/new-product-health")
def new_product_health(
    group_type: Optional[str] = None,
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
        where_sql = ("n.shelf_date >= DATE_SUB(CURDATE(), INTERVAL 90 DAY) "
                     "AND n.shelf_date < DATE_SUB(CURDATE(), INTERVAL 6 DAY)")
        if group_type == "jp":
            ji = _in_clause(JP_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('jp', f's.Marketing_Team IN ({ji})', 's.sid')}"
        elif group_type == "ph":
            pi = _in_clause(PH_REPORTING_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('ph', f's.Marketing_Team IN ({pi})', 's.sid')}"
        if shop:
            where_sql += " AND s.Shop_Name = :shop"
            params["shop"] = shop
        where_sql += _sid_in_clause(sid_filter, params, "s.sid", "scope")

        products = conn.execute(text(f"""
            SELECT n.sid, n.asin, n.sku as local_sku, s.Shop_Name as shop_name,
            COALESCE(NULLIF(l.seller_category, ''), NULLIF(l.seller_category_new, '')) as seller_category,
            COALESCE(l.local_name, l.item_name, n.product_name, '') as product_name,
            CAST(n.fulfillable AS UNSIGNED) as total_fulfillable_quantity,
            CAST(n.sales_7d AS UNSIGNED) as sales_7d
            FROM new_arrival_monitoring_history n
            INNER JOIN (
                SELECT sid, asin, MAX(event_date) max_event
                FROM new_arrival_monitoring_history
                WHERE shelf_date >= DATE_SUB(CURDATE(), INTERVAL 90 DAY)
                  AND shelf_date < DATE_SUB(CURDATE(), INTERVAL 6 DAY)
                  AND asin IS NOT NULL AND asin != ''
                GROUP BY sid, asin
            ) latest ON latest.sid=n.sid AND latest.asin=n.asin AND latest.max_event=n.event_date
            LEFT JOIN amz_shop_list s ON n.sid = s.sid
            LEFT JOIN listing l ON l.sid = n.sid AND l.asin = n.asin
            WHERE {where_sql}
        """), params).mappings().all()

        if not products:
            return []

        mapping_dict = _fetch_category_mapping(conn)
        sku_site_map = _build_sku_site_map(conn, mapping_dict)
        sales_map = {f"{p['sid']}_{p['asin']}": _to_int(p["sales_7d"]) for p in products}

        category_stats: Dict[str, Dict[str, int]] = {}
        for p in products:
            inventory = _to_int(p["total_fulfillable_quantity"])
            if inventory <= 5:
                continue
            cat = _normalize_category(p["seller_category"], p["product_name"], mapping_dict)
            if cat == "未分类" and p["local_sku"] and p["shop_name"]:
                site = p["shop_name"].split("-")[-1]
                sku_cat = sku_site_map.get(f"{p['local_sku']}_{site}")
                if sku_cat:
                    cat = sku_cat
            acc = category_stats.setdefault(cat, {"inventory": 0, "sales_7d": 0})
            acc["inventory"] += inventory
            acc["sales_7d"] += sales_map.get(f"{p['sid']}_{p['asin']}", 0)

        result = []
        for name, stats in category_stats.items():
            avg_daily = stats["sales_7d"] / 7
            if avg_daily > 0:
                available_days = stats["inventory"] / avg_daily
            elif stats["inventory"] == 0:
                available_days = 0
            else:
                available_days = 999
            value = round(available_days, 1)
            if value <= 0:
                continue
            result.append({
                "name": name, "value": value,
                "inventory": stats["inventory"], "sales_7d": stats["sales_7d"],
            })
        result.sort(key=lambda x: x["value"])
        return result





@router.get("/all-product-health")
def all_product_health(
    group_type: Optional[str] = None,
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
        where_sql = "1 = 1 AND s.Store_status LIKE '%正常%'"
        if group_type == "jp":
            ji = _in_clause(JP_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('jp', f's.Marketing_Team IN ({ji})', 's.sid')}"
        elif group_type == "ph":
            pi = _in_clause(PH_REPORTING_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('ph', f's.Marketing_Team IN ({pi})', 's.sid')}"
        if shop:
            where_sql += " AND s.Shop_Name = :shop"
            params["shop"] = shop
        where_sql += _sid_in_clause(sid_filter, params, "s.sid", "scope")

        products = conn.execute(text(f"""
            SELECT l.sid, l.asin, l.local_sku, s.Shop_Name as shop_name,
            COALESCE(NULLIF(l.seller_category, ''), NULLIF(l.seller_category_new, '')) as seller_category,
            COALESCE(l.local_name, l.item_name, '') as product_name,
            (CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) + CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) + CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)) as total_fulfillable_quantity
            FROM listing l
            LEFT JOIN amz_shop_list s ON l.sid = s.sid
            LEFT JOIN fba f ON l.sid = f.sid AND l.local_sku = f.SKU
            WHERE l.local_sku IS NOT NULL AND l.local_sku != ''
            AND {where_sql}
        """), params).mappings().all()

        if not products:
            return []

        yesterday = datetime.now() - timedelta(days=1)
        end_date_str = _fmt_date(yesterday) + " 23:59:59"
        start_date = yesterday - timedelta(days=6)
        start_date_str = _fmt_date(start_date) + " 00:00:00"

        pair_set = set()
        for p in products:
            if p["sid"] and p["asin"]:
                pair_set.add((p["sid"], p["asin"]))
        pairs = list(pair_set)

        mapping_dict = _fetch_category_mapping(conn)
        sku_site_map = _build_sku_site_map(conn, mapping_dict)

        sales_map: Dict[str, int] = {}
        if pairs:
            BATCH = 500
            for i in range(0, len(pairs), BATCH):
                batch = pairs[i:i + BATCH]
                conds = []
                bp: Dict[str, Any] = {"sd": start_date_str, "ed": end_date_str}
                for j, (sid_v, asin_v) in enumerate(batch):
                    conds.append(f"(sa.sid = :psid{j} AND sa.ASIN = :pasin{j})")
                    bp[f"psid{j}"] = sid_v
                    bp[f"pasin{j}"] = asin_v
                cond_sql = " OR ".join(conds)
                srows = conn.execute(text(f"""
                    SELECT sa.sid, sa.ASIN, SUM(sa.Sales) as total_sales
                    FROM sale_all sa
                    WHERE sa.order_time >= :sd AND sa.order_time <= :ed
                    AND ({cond_sql})
                    GROUP BY sa.sid, sa.ASIN
                """), bp).mappings().all()
                for r in srows:
                    sales_map[f"{r['sid']}_{r['ASIN']}"] = _to_int(r["total_sales"])

        category_stats: Dict[str, Dict[str, int]] = {}
        for p in products:
            inventory = _to_int(p["total_fulfillable_quantity"])
            if inventory <= 5:
                continue
            cat = _normalize_category(p["seller_category"], p["product_name"], mapping_dict)
            if cat == "未分类" and p["local_sku"] and p["shop_name"]:
                site = p["shop_name"].split("-")[-1]
                sku_cat = sku_site_map.get(f"{p['local_sku']}_{site}")
                if sku_cat:
                    cat = sku_cat
            acc = category_stats.setdefault(cat, {"inventory": 0, "sales_7d": 0})
            acc["inventory"] += inventory
            acc["sales_7d"] += sales_map.get(f"{p['sid']}_{p['asin']}", 0)

        result = []
        for name, stats in category_stats.items():
            avg_daily = stats["sales_7d"] / 7
            if avg_daily > 0:
                available_days = stats["inventory"] / avg_daily
            elif stats["inventory"] == 0:
                available_days = 0
            else:
                available_days = 999
            value = round(available_days, 1)
            if value <= 0:
                continue
            result.append({
                "name": name, "value": value,
                "inventory": stats["inventory"], "sales_7d": stats["sales_7d"],
            })
        result.sort(key=lambda x: x["value"])
        return result







@router.get("/new-product-health-debug")
def new_product_health_debug(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    category: Optional[str] = None,
    limit: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    parsed_limit = max(1, min(limit or 200, 2000))
    wanted_cat = (category or "").strip()

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {"category": wanted_cat or None, "count": 0, "details": []}

        params: Dict[str, Any] = {}
        where_sql = (f"{OPEN_DATE_AS_DATE} >= DATE_SUB(CURDATE(), INTERVAL 90 DAY) "
                     f"AND {OPEN_DATE_AS_DATE} <= DATE_SUB(CURDATE(), INTERVAL 7 DAY)")
        if group_type == "jp":
            ji = _in_clause(JP_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('jp', f's.Marketing_Team IN ({ji})', 's.sid')}"
        elif group_type == "ph":
            pi = _in_clause(PH_REPORTING_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('ph', f's.Marketing_Team IN ({pi})', 's.sid')}"
        if shop:
            where_sql += " AND s.Shop_Name = :shop"
            params["shop"] = shop
        where_sql += _sid_in_clause(sid_filter, params, "s.sid", "scope")

        products = conn.execute(text(f"""
            SELECT l.sid, l.asin, l.seller_sku, l.local_sku, l.item_name, l.local_name, l.seller_category, s.Shop_Name,
            (CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) + CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) + CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)) as total_fulfillable_quantity
            FROM listing l
            LEFT JOIN amz_shop_list s ON l.sid = s.sid
            LEFT JOIN fba f ON l.sid = f.sid AND l.local_sku = f.SKU
            WHERE l.local_sku IS NOT NULL AND l.local_sku != ''
            AND {where_sql}
        """), params).mappings().all()

        if not products:
            return {"category": wanted_cat or None, "count": 0, "details": []}

        asin_list = list({p["asin"] for p in products if p["asin"]})
        yesterday = datetime.now() - timedelta(days=1)
        end_date_str = _fmt_date(yesterday) + " 23:59:59"
        start_date = yesterday - timedelta(days=6)
        start_date_str = _fmt_date(start_date) + " 00:00:00"

        sales_map: Dict[str, int] = {}
        if asin_list:
            sp: Dict[str, Any] = {"sd": start_date_str, "ed": end_date_str}
            ain = _in_clause(asin_list, sp, "a")
            srows = conn.execute(text(f"""
                SELECT sid, ASIN, SUM(Sales) as total_sales
                FROM sale_all
                WHERE order_time >= :sd AND order_time <= :ed
                AND ASIN IN ({ain})
                GROUP BY sid, ASIN
            """), sp).mappings().all()
            for r in srows:
                sales_map[f"{r['sid']}_{r['ASIN']}"] = _to_int(r["total_sales"])

        mapping_dict = _fetch_category_mapping(conn)

        details = []
        for p in products:
            inventory = _to_int(p["total_fulfillable_quantity"])
            if inventory <= 5:
                continue
            
            
            raw = (p["seller_category"] or "未分类")
            cat = raw.strip()
            if cat.startswith("["):
                inner = cat.strip("[]")
                cat = inner.split(",")[0].strip().strip('"').strip("'") or "未分类"
            else:
                cat = cat.replace("[", "").replace("]", "").replace('"', "")
            if " in " in cat:
                cat = cat.split(" in ")[-1].strip()
            if " en " in cat:
                cat = cat.split(" en ")[-1].strip()
            original_cat = cat
            if cat in mapping_dict:
                cat = mapping_dict[cat]
            if cat == "未分类":
                name = p["local_name"] or p["item_name"]
                kw = _match_keyword_cat(name)
                if kw:
                    cat = kw

            sales_7d = sales_map.get(f"{p['sid']}_{p['asin']}", 0)
            avg_daily = sales_7d / 7
            if avg_daily > 0:
                available_days = round(inventory / avg_daily, 1)
            else:
                available_days = 999 if inventory > 0 else 0

            details.append({
                "shop_name": p["Shop_Name"],
                "sku": p["local_sku"] or p["seller_sku"],
                "asin": p["asin"],
                "product_name": p["local_name"] or p["item_name"],
                "category": cat,
                "original_category": original_cat,
                "inventory": inventory,
                "sales_7d": sales_7d,
                "available_days": float(available_days),
            })

        if wanted_cat:
            details = [x for x in details if x["category"] == wanted_cat]
        details.sort(key=lambda x: (-x["inventory"], -x["sales_7d"]))
        return {
            "category": wanted_cat or None,
            "count": len(details),
            "details": details[:parsed_limit],
        }





@router.get("/all-product-health-debug")
def all_product_health_debug(
    group_type: Optional[str] = None,
    shop: Optional[str] = None,
    category: Optional[str] = None,
    limit: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    parsed_limit = max(1, min(limit or 200, 2000))
    wanted_cat = (category or "").strip()

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return {"category": wanted_cat or None, "count": 0, "details": []}

        params: Dict[str, Any] = {}
        where_sql = "1 = 1 AND s.Store_status LIKE '%正常%'"
        if group_type == "jp":
            ji = _in_clause(JP_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('jp', f's.Marketing_Team IN ({ji})', 's.sid')}"
        elif group_type == "ph":
            pi = _in_clause(PH_REPORTING_GROUPS, params, "team")
            where_sql += f" AND {reporting_filter('ph', f's.Marketing_Team IN ({pi})', 's.sid')}"
        if shop:
            where_sql += " AND s.Shop_Name = :shop"
            params["shop"] = shop
        where_sql += _sid_in_clause(sid_filter, params, "s.sid", "scope")

        yesterday = datetime.now() - timedelta(days=1)
        end_date_str = _fmt_date(yesterday) + " 23:59:59"
        start_date = yesterday - timedelta(days=6)
        start_date_str = _fmt_date(start_date) + " 00:00:00"

        products = conn.execute(text(f"""
            SELECT l.sid, l.asin, l.seller_sku, l.local_sku, l.item_name, l.local_name,
                   l.seller_category, l.seller_category_new, s.Shop_Name,
                   (CAST(f.FBA_Available AS UNSIGNED) + CAST(f.Pending_Transfer AS UNSIGNED) +
                    CAST(f.In_Transfer AS UNSIGNED) + CAST(f.Pending_Shipment AS UNSIGNED) +
                    CAST(f.In_Transit_Standard AS UNSIGNED) + CAST(f.In_Stocking AS UNSIGNED)) AS total_fulfillable_quantity
            FROM listing l
            LEFT JOIN amz_shop_list s ON l.sid = s.sid
            LEFT JOIN fba f ON l.sid = f.sid AND l.local_sku = f.SKU
            WHERE l.local_sku IS NOT NULL AND l.local_sku != ''
            AND {where_sql}
        """), params).mappings().all()

        if not products:
            return {"category": wanted_cat or None, "count": 0, "details": []}

        sales_rows = conn.execute(text(f"""
            SELECT sa.sid, sa.ASIN, SUM(sa.Sales) AS total_sales
            FROM sale_all sa
            INNER JOIN listing l ON l.sid = sa.sid AND l.asin = sa.ASIN
            INNER JOIN amz_shop_list s ON l.sid = s.sid
            WHERE l.local_sku IS NOT NULL AND l.local_sku != ''
            AND {where_sql}
            AND sa.order_time >= :sd AND sa.order_time <= :ed
            GROUP BY sa.sid, sa.ASIN
        """), {**params, "sd": start_date_str, "ed": end_date_str}).mappings().all()

        sales_map = {f"{r['sid']}_{r['ASIN']}": _to_int(r["total_sales"]) for r in sales_rows}
        mapping_dict = _fetch_category_mapping(conn)

        all_details = []
        for p in products:
            inventory = _to_int(p["total_fulfillable_quantity"])
            if inventory <= 5:
                continue
            raw = (p["seller_category"] or p["seller_category_new"]) or "未分类"
            cat = raw.strip()
            if cat.startswith("["):
                inner = cat.strip("[]")
                cat = inner.split(",")[0].strip().strip('"').strip("'") or "未分类"
            else:
                cat = cat.replace("[", "").replace("]", "").replace('"', "")
            if " in " in cat:
                cat = cat.split(" in ")[-1].strip()
            if " en " in cat:
                cat = cat.split(" en ")[-1].strip()
            original_cat = cat
            if cat in mapping_dict:
                cat = mapping_dict[cat]
            if cat == "未分类":
                name = p["local_name"] or p["item_name"]
                kw = _match_keyword_cat(name)
                if kw:
                    cat = kw

            sales_7d = sales_map.get(f"{p['sid']}_{p['asin']}", 0)
            avg_daily = sales_7d / 7
            if avg_daily > 0:
                available_days = round(inventory / avg_daily, 1)
            else:
                available_days = 999 if inventory > 0 else 0

            all_details.append({
                "shop_name": p["Shop_Name"],
                "sid": p["sid"],
                "sku": p["local_sku"] or p["seller_sku"],
                "asin": p["asin"],
                "product_name": p["local_name"] or p["item_name"],
                "category": cat,
                "original_category": original_cat,
                "inventory": inventory,
                "sales_7d": sales_7d,
                "available_days": float(available_days),
            })
        all_details.sort(key=lambda x: (-x["inventory"], -x["sales_7d"]))

        details = [x for x in all_details if x["category"] == wanted_cat] if wanted_cat else all_details
        return {
            "category": wanted_cat or None,
            "count": len(details),
            "details": details[:parsed_limit],
        }









@router.get("/shop-profit-breakeven")
@cached_endpoint(ttl=600, shared=True, version='zyl-precision-20261026-au-ph')  
def shop_profit_breakeven(
    group_type: str = "ph",
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    teams = JP_GROUPS if group_type == "jp" else PH_REPORTING_GROUPS

    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = (
            _resolve_scorecard_scope(current_user, db, conn)
            if group_type == "ph"
            else _resolve_sid_filter(current_user, db, conn)
        )
        if sid_filter == []:
            return {"shops": [], "generated_at": datetime.utcnow().isoformat() + "Z"}

        
        meta_params: Dict[str, Any] = {}
        team_in = _in_clause(teams, meta_params, "team")
        hidden_shop_in = _in_clause(_BREAKEVEN_HIDDEN_SHOPS, meta_params, "hidden_shop")
        meta_where_scope = _sid_in_clause(sid_filter, meta_params, "sid", "scope")
        shops = conn.execute(text(f"""
            SELECT sid, Shop_Name, Marketing_Team, Merchandising, Site_abbreviation, Currency, amz_incentives
            FROM amz_shop_list
            WHERE {reporting_filter(group_type, f'TRIM(Marketing_Team) IN ({team_in})', 'sid')}
              AND Shop_Name NOT IN ({hidden_shop_in})
              AND (Store_status LIKE '%正常%' OR Store_status IS NULL)
              {meta_where_scope}
        """), meta_params).mappings().all()
        if not shops:
            return {"shops": []}

        sids = [s["sid"] for s in shops]
        
        
        first_available_by_sid = _load_first_available_cached(sids, db)

        
        
        locked_map: Dict[str, Dict[str, Optional[str]]] = {}
        try:
            shop_names = [s["Shop_Name"] for s in shops]
            lp: Dict[str, Any] = {}
            sn_in = _in_clause(shop_names, lp, "sn")
            locked_rows = conn.execute(text(f"""
                SELECT shop,
                       DATE_FORMAT(balance_date, '%Y-%m-%d') AS balance_date,
                       DATE_FORMAT(first_observed_at, '%Y-%m-%d') AS first_observed_at
                FROM breakeven_history WHERE shop IN ({sn_in})
            """), lp).mappings().all()
            locked_map = {
                r["shop"]: {
                    "balance_date": r["balance_date"],
                    "first_observed_at": r["first_observed_at"],
                }
                for r in locked_rows
            }
        except Exception:
            locked_map = {}

        
        
        rp: Dict[str, Any] = {}
        sid_in_rev = _in_clause([str(sid) for sid in sids], rp, "sid")
        rev_rows = conn.execute(text(f"""
            SELECT s.Shop_Name AS shop, sa.order_time AS d, SUM(sa.Revenue) AS rev
            FROM sale_all sa
            JOIN amz_shop_list s ON s.sid = CAST(sa.sid AS UNSIGNED)
            WHERE sa.sid IN ({sid_in_rev})
              AND sa.order_time IS NOT NULL
            GROUP BY s.Shop_Name, sa.order_time
        """), rp).mappings().all()

        
        pp: Dict[str, Any] = {}
        sid_in_prof = _in_clause(sids, pp, "sid")
        prof_rows = conn.execute(text(f"""
            SELECT s.Shop_Name AS shop, m.datetime AS d, SUM(m.Gross_profit) AS prof
            FROM margin m
            JOIN amz_shop_list s ON s.sid = m.sid
            WHERE m.sid IN ({sid_in_prof})
              AND m.datetime IS NOT NULL
            GROUP BY s.Shop_Name, m.datetime
        """), pp).mappings().all()

        
        daily_by_shop: Dict[str, Dict[str, Dict[str, float]]] = {}

        def _upsert(shop_name, date_obj, field, val):
            if not shop_name or date_obj is None:
                return
            d_str = _fmt_date(date_obj)
            m = daily_by_shop.setdefault(shop_name, {})
            cell = m.setdefault(d_str, {"rev": 0.0, "prof": 0.0})
            cell[field] += _to_float(val)

        for r in rev_rows:
            _upsert(r["shop"], r["d"], "rev", r["rev"])
        for r in prof_rows:
            _upsert(r["shop"], r["d"], "prof", r["prof"])

        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        cutoff = today - timedelta(days=30)
        cutoff_str = cutoff.strftime("%Y-%m-%d")

        
        
        
        cap_rate_map: Dict[str, float] = {}
        usd_rate_map: Dict[str, float] = {}
        rate_period_map: Dict[str, str] = {}
        try:
            cap_rows = conn.execute(text("""
                SELECT r.currency_code, r.rate_to_cny, r.rate_to_usd, r.year, r.month
                FROM monthly_exchange_rate r
                INNER JOIN (
                    SELECT currency_code, MAX(year * 100 + month) AS ym
                    FROM monthly_exchange_rate
                    WHERE year * 100 + month <= :current_ym
                    GROUP BY currency_code
                ) latest ON r.currency_code = latest.currency_code
                    AND (r.year * 100 + r.month) = latest.ym
            """), {"current_ym": today.year * 100 + today.month}).mappings().all()
            for r in cap_rows:
                cap_rate_map[r["currency_code"]] = _to_float(r["rate_to_cny"])
                usd_rate_map[r["currency_code"]] = _to_float(r["rate_to_usd"])
                rate_period_map[r["currency_code"]] = f'{r["year"]}-{int(r["month"]):02d}'
        except Exception:
            pass

        UK_FIRST_TIER_SALES_GBP = 40000
        UK_TOTAL_SALES_GBP = 800000
        UK_REWARD_CAP_GBP = 42000
        gbp_to_cny = cap_rate_map.get("GBP", 0.0)
        rebate_schedule_by_currency: Dict[str, Dict[str, Any]] = {
            "GBP": {
                "first_tier_sales_cap": float(UK_FIRST_TIER_SALES_GBP),
                "total_sales_cap": float(UK_TOTAL_SALES_GBP),
                "reward_cap": float(UK_REWARD_CAP_GBP),
                "fx_period": rate_period_map.get("GBP"),
            }
        }
        if gbp_to_cny > 0:
            for currency_code, rate_to_cny in cap_rate_map.items():
                if currency_code == "GBP" or rate_to_cny <= 0:
                    continue
                gbp_to_local = gbp_to_cny / rate_to_cny
                rebate_schedule_by_currency[currency_code] = {
                    "first_tier_sales_cap": UK_FIRST_TIER_SALES_GBP * gbp_to_local,
                    "total_sales_cap": UK_TOTAL_SALES_GBP * gbp_to_local,
                    "reward_cap": UK_REWARD_CAP_GBP * gbp_to_local,
                    "fx_period": rate_period_map.get(currency_code),
                }

        out = []
        for s in shops:
            shop_name = s["Shop_Name"]
            ccy = _shop_ccy(shop_name, s["Currency"])
            applied = _to_float(s["amz_incentives"])
            daily_map = daily_by_shop.get(shop_name, {})
            days = sorted(daily_map.keys())

            first_available_value = (
                first_available_by_sid.get(str(s["sid"]))
                if s["sid"] is not None else None
            )
            shop_first_available = (
                _fmt_date(first_available_value) if first_available_value else None
            )
            first_revenue_date = next(
                (
                    d for d in days
                    if abs(_to_float(daily_map[d]["rev"])) > 0.000001
                ),
                None,
            )
            reward_validity_issue = None
            if not shop_first_available:
                reward_validity_issue = "missing_first_available"
            elif date.fromisoformat(shop_first_available) > today.date():
                
                reward_validity_issue = "future_first_available"
            elif first_revenue_date and first_revenue_date < shop_first_available:
                
                reward_validity_issue = "inconsistent_first_available"

            reward_valid_from = (
                date.fromisoformat(shop_first_available)
                if shop_first_available and not reward_validity_issue else None
            )
            reward_valid_until = _reward_expiry_date(reward_valid_from)
            reward_valid_from_str = _fmt_date(reward_valid_from) if reward_valid_from else None
            reward_valid_until_str = _fmt_date(reward_valid_until) if reward_valid_until else None
            reward_period_status = (
                "unavailable"
                if reward_valid_from is None else
                "not_started"
                if today.date() < reward_valid_from else
                "expired"
                if reward_valid_until and today.date() > reward_valid_until else
                "active"
            )
            reward_days_remaining, forecast_reward_days = _reward_day_counts(
                reward_valid_until,
                today,
            )

            total_rev = 0.0
            reward_period_revenue = 0.0
            total_prof = 0.0
            recent_rev = 0.0
            recent_prof = 0.0
            recent_days = 0
            daily_cum = []
            for d in days:
                rev = daily_map[d]["rev"]
                prof = daily_map[d]["prof"]
                total_rev += rev
                if (
                    reward_valid_from_str
                    and reward_valid_until_str
                    and reward_valid_from_str <= d <= reward_valid_until_str
                ):
                    reward_period_revenue += rev
                total_prof += prof
                daily_cum.append({
                    "d": d,
                    "cumRev": total_rev,
                    "cumRewardRev": reward_period_revenue,
                    "cumProf": total_prof,
                })
                if d >= cutoff_str:
                    recent_rev += rev
                    recent_prof += prof
                    recent_days += 1

            rebate_schedule = rebate_schedule_by_currency.get(ccy)
            rebate_calculation_available = (
                rebate_schedule is not None and reward_valid_from is not None
            )
            rebate_unavailable_reason = (
                reward_validity_issue
                if reward_validity_issue else
                "missing_currency_conversion"
                if rebate_schedule is None else None
            )
            first_tier_sales_cap = (
                rebate_schedule["first_tier_sales_cap"] if rebate_schedule else None
            )
            total_sales_cap = rebate_schedule["total_sales_cap"] if rebate_schedule else None
            rebate_reward_cap = rebate_schedule["reward_cap"] if rebate_schedule else None
            rebate_eligible_revenue = (
                min(max(0.0, reward_period_revenue), total_sales_cap)
                if rebate_calculation_available and total_sales_cap else None
            )
            rebate_reward_stage = _rebate_reward_stage(
                reward_period_revenue, first_tier_sales_cap, total_sales_cap
            ) if rebate_calculation_available else None
            rebate_reward_cap_reached = rebate_reward_stage == "capped"
            rebate_reward_expired = reward_period_status == "expired"
            reward_stop_reason = (
                "cap_reached" if rebate_reward_cap_reached else
                "expired" if rebate_reward_expired else
                rebate_unavailable_reason
            )
            expected_rebate = _tiered_rebate_amount(
                reward_period_revenue,
                first_tier_sales_cap,
                total_sales_cap,
                rebate_reward_cap,
            ) if rebate_calculation_available else None

            daily_nets = []
            if rebate_calculation_available:
                for c in daily_cum:
                    cum_expected_rebate = _tiered_rebate_amount(
                        c["cumRewardRev"],
                        first_tier_sales_cap,
                        total_sales_cap,
                        rebate_reward_cap,
                    )
                    cum_applied = (
                        applied * (cum_expected_rebate / expected_rebate)
                        if cum_expected_rebate is not None and expected_rebate else 0.0
                    )
                    cum_rebate_credit = (
                        _rebate_credit_for_profit(cum_expected_rebate, cum_applied)
                        if cum_expected_rebate is not None else 0.0
                    )
                    daily_nets.append({"d": c["d"], "net": c["cumProf"] + cum_rebate_credit})

            balance_date = None
            if daily_nets and daily_nets[-1]["net"] >= 0:
                last_neg_idx = -1
                for i in range(len(daily_nets) - 1, -1, -1):
                    if daily_nets[i]["net"] < 0:
                        last_neg_idx = i
                        break
                if last_neg_idx == -1:
                    balance_date = daily_nets[0]["d"]
                else:
                    balance_date = daily_nets[last_neg_idx + 1]["d"] if last_neg_idx + 1 < len(daily_nets) else None

            balance_date_locked = False
            legacy_lock = locked_map.get(shop_name)
            legacy_lock_observed_at = legacy_lock.get("first_observed_at") if legacy_lock else None
            observed_revenue = next(
                (
                    c["cumRewardRev"] for c in reversed(daily_cum)
                    if legacy_lock_observed_at and c["d"] <= legacy_lock_observed_at
                ),
                None,
            )
            legacy_lock_valid = bool(
                legacy_lock
                and first_tier_sales_cap
                and observed_revenue is not None
                and observed_revenue <= first_tier_sales_cap
                and legacy_lock_observed_at
                and legacy_lock.get("balance_date")
                and reward_valid_from_str
                and reward_valid_until_str
                and legacy_lock["balance_date"] >= reward_valid_from_str
                and legacy_lock_observed_at <= reward_valid_until_str
            )
            if legacy_lock_valid:
                balance_date = legacy_lock["balance_date"]
                balance_date_locked = True

            first_sale = shop_first_available or (days[0] if days else None)
            last_sale = days[-1] if days else None
            pending_rebate = (
                _rebate_credit_for_profit(expected_rebate, applied)
                if expected_rebate is not None else None
            )
            net_profit = total_prof + pending_rebate if pending_rebate is not None else None

            forecast = None
            if (
                (not balance_date)
                and net_profit is not None
                and net_profit < 0
                and recent_days > 0
            ):
                days_to_balance, daily_net_rate = _forecast_breakeven_days(
                    deficit=abs(net_profit),
                    recent_profit=recent_prof,
                    recent_revenue=recent_rev,
                    recent_days=recent_days,
                    current_revenue=reward_period_revenue,
                    first_tier_sales_cap=first_tier_sales_cap,
                    total_sales_cap=total_sales_cap,
                    remaining_reward_days=forecast_reward_days,
                )
                if days_to_balance is not None:
                    if days_to_balance < 3650:
                        f = today + timedelta(days=days_to_balance)
                        forecast = {"date": f.strftime("%Y-%m-%d"), "days": days_to_balance,
                                    "daily_net": round(daily_net_rate, 2)}
                    else:
                        forecast = {"date": None, "days": days_to_balance, "daily_net": round(daily_net_rate, 2)}
                else:
                    forecast = {"date": None, "days": None, "daily_net": round(daily_net_rate, 2)}

            out.append({
                "shop": shop_name,
                "team": (s["Marketing_Team"] or "").strip(),
                "merchandising": s["Merchandising"] or "",
                "currency": ccy,
                "first_sale": first_sale,
                "last_sale": last_sale,
                "reward_valid_from": reward_valid_from_str,
                "reward_valid_until": reward_valid_until_str,
                "reward_period_status": reward_period_status,
                "reward_days_remaining": reward_days_remaining,
                "reward_forecast_days_remaining": forecast_reward_days,
                "reward_validity_source": (
                    "fba_first_available" if reward_valid_from else None
                ),
                "reward_validity_issue": reward_validity_issue,
                "days_active": len(days),
                "total_revenue": round(total_rev, 2),
                "reward_period_revenue": (
                    round(reward_period_revenue, 2)
                    if rebate_calculation_available else None
                ),
                "total_profit": round(total_prof, 2),
                "expected_rebate": round(expected_rebate, 2) if expected_rebate is not None else None,
                "applied_rebate": round(applied, 2),
                "pending_rebate": round(pending_rebate, 2) if pending_rebate is not None else None,
                "rebate_calculation_available": rebate_calculation_available,
                "rebate_unavailable_reason": rebate_unavailable_reason,
                "rebate_first_tier_sales_cap": (
                    round(first_tier_sales_cap, 2) if first_tier_sales_cap else None
                ),
                "rebate_total_sales_cap": (
                    round(total_sales_cap, 2) if total_sales_cap else None
                ),
                "rebate_reward_cap": (
                    round(rebate_reward_cap, 2) if rebate_reward_cap else None
                ),
                
                "first_tier_sales_cap": (
                    round(first_tier_sales_cap, 2) if first_tier_sales_cap else None
                ),
                "total_sales_cap": (
                    round(total_sales_cap, 2) if total_sales_cap else None
                ),
                "reward_cap": (
                    round(rebate_reward_cap, 2) if rebate_reward_cap else None
                ),
                "rebate_eligible_revenue": (
                    round(rebate_eligible_revenue, 2)
                    if rebate_eligible_revenue is not None else None
                ),
                "rebate_reward_stage": rebate_reward_stage,
                "rebate_reward_cap_reached": rebate_reward_cap_reached,
                "rebate_reward_expired": rebate_reward_expired,
                "reward_stop_reason": reward_stop_reason,
                "stage": rebate_reward_stage,
                "rebate_current_rate": (
                    0.0 if rebate_reward_expired or reward_period_status == "not_started"
                    else 0.10 if rebate_reward_stage == "tier_1"
                    else 0.05 if rebate_reward_stage == "tier_2"
                    else 0.0 if rebate_reward_stage == "capped"
                    else None
                ),
                "rebate_remaining_capacity": (
                    round(
                        0.0 if rebate_reward_expired else
                        max(0.0, rebate_reward_cap - expected_rebate),
                        2,
                    )
                    if rebate_reward_cap is not None and expected_rebate is not None else None
                ),
                "rebate_fx_period": rebate_schedule.get("fx_period") if rebate_schedule else None,
                "net_profit": round(net_profit, 2) if net_profit is not None else None,
                "balance_date": balance_date,
                "balance_date_locked": balance_date_locked,
                "currently_negative": bool(
                    balance_date and net_profit is not None and net_profit < 0
                ),
                "status": (
                    "reward_unavailable"
                    if not rebate_calculation_available else
                    (("balanced_but_negative" if net_profit < 0 else "balanced")
                     if balance_date else
                     ("just_balanced" if net_profit >= 0 else "unbalanced"))
                ),
                "forecast": forecast,
            })

        
        for s in out:
            usd_rate = usd_rate_map.get(s["currency"], 0.0)
            s["revenue_usd"] = round(s["total_revenue"] * usd_rate, 2) if usd_rate > 0 else None
            s["net_profit_usd"] = (
                round(s["net_profit"] * usd_rate, 2)
                if usd_rate > 0 and s["net_profit"] is not None else None
            )

        one_year_ago = today.replace(year=today.year - 1)
        one_year_ago_str = one_year_ago.strftime("%Y-%m-%d")

        filtered = []
        for s in out:
            if not (s["total_revenue"] > 0):
                continue
            if s["first_sale"] and s["first_sale"] < one_year_ago_str:
                continue
            filtered.append(s)

        filtered.sort(key=lambda x: (x["net_profit"] is None, x["net_profit"] or 0.0))

        return {"shops": filtered, "generated_at": datetime.utcnow().isoformat() + "Z"}


UNASSIGNED_NAME = "未分配"
NEW_ARRIVAL_30D_EXCLUDED_OPERATORS = {"演示人员017", "演示人员036"}
PERFORMANCE_MONTH_PROFIT_THRESHOLD_CNY = 10000


def _json_loads(value: Any, fallback: Any) -> Any:
    if not value:
        return fallback
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return fallback


def _empty_30d_profit() -> Dict[str, Any]:
    return {
        "summary": {
            "shop_count": 0, "product_count": 0, "total_sales": 0, "total_revenue_cny": 0,
            "total_profit_cny": 0, "profitable_products": 0, "loss_products": 0,
            "achieved_shop_count": 0, "exceeded_shop_count": 0,
            "min_shelf_date": None, "max_shelf_date": None,
            "min_window_start": None, "max_window_end": None,
        },
        "byShop": [],
        "byOperator": [],
        "products": [],
        "generated_at": None,
        "cached": False,
    }


def _build_new_arrival_30d_profit_summary(product_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    summary = _empty_30d_profit()["summary"]
    summary["data_scope"] = "PH在营店；以店铺首个SKU上架日作为开售首日，统计开售后30天窗口。"
    shop_map: Dict[str, Dict[str, Any]] = {}

    def upsert(bucket: Dict[str, Dict[str, Any]], key: str, seed: Dict[str, Any], row: Dict[str, Any]) -> None:
        item = bucket.setdefault(key, {
            **seed,
            "product_count": 0, "total_sales": 0, "total_revenue_cny": 0, "total_profit_cny": 0,
            "profitable_products": 0, "loss_products": 0,
            "min_shelf_date": None, "max_shelf_date": None,
            "min_window_start": None, "max_window_end": None,
        })
        profit = _to_float(row.get("profit_cny"))
        sales = _to_float(row.get("sales_30d"))
        revenue = _to_float(row.get("revenue_cny"))
        shelf = _fmt_date(row.get("shelf_date")) if row.get("shelf_date") else None
        wstart = _fmt_date(row.get("window_start")) if row.get("window_start") else None
        wend = _fmt_date(row.get("window_end")) if row.get("window_end") else None
        item["product_count"] += 1
        item["total_sales"] += sales
        item["total_revenue_cny"] += revenue
        item["total_profit_cny"] += profit
        item["profitable_products" if profit >= 0 else "loss_products"] += 1
        for target in (item,):
            if shelf:
                if not target["min_shelf_date"] or shelf < target["min_shelf_date"]:
                    target["min_shelf_date"] = shelf
                if not target["max_shelf_date"] or shelf > target["max_shelf_date"]:
                    target["max_shelf_date"] = shelf
            if wstart and (not target["min_window_start"] or wstart < target["min_window_start"]):
                target["min_window_start"] = wstart
            if wend and (not target["max_window_end"] or wend > target["max_window_end"]):
                target["max_window_end"] = wend

    products = []
    for row in product_rows:
        operator_name = (row.get("operator_name") or row.get("merchandising") or UNASSIGNED_NAME).strip()
        shop_name = row.get("shop_name") or row.get("shop") or UNASSIGNED_NAME
        team_name = row.get("team_name") or row.get("group_name") or ""
        sales = _to_float(row.get("sales_30d"))
        revenue = _to_float(row.get("revenue_cny"))
        profit = _to_float(row.get("profit_cny"))
        if operator_name in NEW_ARRIVAL_30D_EXCLUDED_OPERATORS:
            continue
        upsert(shop_map, shop_name, {"shop": shop_name, "operator_name": operator_name, "team_name": team_name}, row)
        products.append({
            "sid": _to_int(row.get("sid")) or None,
            "asin": row.get("asin") or "",
            "sku": row.get("sku") or "",
            "shop": shop_name,
            "operator_name": operator_name,
            "team_name": team_name,
            "shelf_date": _fmt_date(row.get("shelf_date")) if row.get("shelf_date") else None,
            "window_start": _fmt_date(row.get("window_start")) if row.get("window_start") else None,
            "window_end": _fmt_date(row.get("window_end")) if row.get("window_end") else None,
            "sales_30d": sales,
            "revenue_cny": round(revenue, 2),
            "profit_cny": round(profit, 2),
        })

    def finalize_shop(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for r in rows:
            product_count = _to_int(r.get("product_count"))
            total_sales = _to_float(r.get("total_sales"))
            total_profit = _to_float(r.get("total_profit_cny"))
            base = {
                **r,
                "total_sales": total_sales,
                "total_revenue_cny": round(_to_float(r.get("total_revenue_cny")), 2),
                "total_profit_cny": round(total_profit, 2),
                "avg_profit_per_product": round(total_profit / product_count, 2) if product_count else 0,
                "avg_sales_per_product": round(total_sales / product_count, 2) if product_count else 0,
            }
            out.append({**base, **_judge_listing_loss_standard(total_sales, base["total_revenue_cny"], total_profit)})
        return out

    by_shop = sorted(finalize_shop(list(shop_map.values())), key=lambda x: x["total_profit_cny"], reverse=True)
    operator_map: Dict[str, Dict[str, Any]] = {}
    for row in by_shop:
        item = operator_map.setdefault(row["operator_name"], {
            "operator_name": row["operator_name"], "shop_count": 0, "product_count": 0,
            "total_sales": 0, "total_revenue_cny": 0, "total_profit_cny": 0,
            "profitable_products": 0, "loss_products": 0,
            "achieved_shop_count": 0, "exceeded_shop_count": 0,
            "min_shelf_date": None, "max_shelf_date": None,
            "min_window_start": None, "max_window_end": None,
        })
        item["shop_count"] += 1
        item["product_count"] += _to_int(row.get("product_count"))
        item["total_sales"] += _to_float(row.get("total_sales"))
        item["total_revenue_cny"] += _to_float(row.get("total_revenue_cny"))
        item["total_profit_cny"] += _to_float(row.get("total_profit_cny"))
        item["profitable_products"] += _to_int(row.get("profitable_products"))
        item["loss_products"] += _to_int(row.get("loss_products"))
        item["exceeded_shop_count" if row.get("exceeded") else "achieved_shop_count"] += 1
        for key, op in [("min_shelf_date", "min"), ("min_window_start", "min"), ("max_shelf_date", "max"), ("max_window_end", "max")]:
            val = row.get(key)
            if val and (not item[key] or (val < item[key] if op == "min" else val > item[key])):
                item[key] = val

    def finalize_operator(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for r in rows:
            product_count = _to_int(r.get("product_count"))
            total_sales = _to_float(r.get("total_sales"))
            total_profit = _to_float(r.get("total_profit_cny"))
            base = {
                **r,
                "total_sales": total_sales,
                "total_revenue_cny": round(_to_float(r.get("total_revenue_cny")), 2),
                "total_profit_cny": round(total_profit, 2),
                "avg_profit_per_product": round(total_profit / product_count, 2) if product_count else 0,
                "avg_sales_per_product": round(total_sales / product_count, 2) if product_count else 0,
            }
            out.append({**base, **_judge_listing_loss_standard(total_sales, base["total_revenue_cny"], total_profit)})
        return out

    by_operator = sorted(finalize_operator(list(operator_map.values())), key=lambda x: x["total_profit_cny"], reverse=True)
    for row in by_shop:
        summary["shop_count"] += 1
        summary["product_count"] += _to_int(row.get("product_count"))
        summary["total_sales"] += _to_float(row.get("total_sales"))
        summary["total_revenue_cny"] += _to_float(row.get("total_revenue_cny"))
        summary["total_profit_cny"] += _to_float(row.get("total_profit_cny"))
        summary["profitable_products"] += _to_int(row.get("profitable_products"))
        summary["loss_products"] += _to_int(row.get("loss_products"))
        summary["exceeded_shop_count" if row.get("exceeded") else "achieved_shop_count"] += 1
        for key, op in [("min_shelf_date", "min"), ("min_window_start", "min"), ("max_shelf_date", "max"), ("max_window_end", "max")]:
            val = row.get(key)
            if val and (not summary[key] or (val < summary[key] if op == "min" else val > summary[key])):
                summary[key] = val
    summary["total_revenue_cny"] = round(_to_float(summary["total_revenue_cny"]), 2)
    summary["total_profit_cny"] = round(_to_float(summary["total_profit_cny"]), 2)
    summary_rule = _judge_listing_loss_standard(summary["total_sales"], summary["total_revenue_cny"], summary["total_profit_cny"])
    summary.update({
        "total_loss_cny": summary_rule["loss_cny"],
        "loss_per_order": summary_rule["loss_per_order"],
        "loss_rate": summary_rule["loss_rate"],
        "limit_loss_cny": summary_rule["limit_loss_cny"],
        "operator_count": len(by_operator),
        "exceeded_operator_count": len([r for r in by_operator if r.get("exceeded")]),
        "achieved_operator_count": len([r for r in by_operator if not r.get("exceeded")]),
    })
    return {
        "summary": summary,
        "display_summary": summary,
        "byShop": by_shop,
        "byOperator": by_operator,
        "products": products,
    }


def _judge_listing_loss_standard(sales: Any, revenue_cny: Any, profit_cny: Any) -> Dict[str, Any]:
    sales_num = _to_float(sales)
    revenue = _to_float(revenue_cny)
    profit = _to_float(profit_cny)
    loss = max(0.0, -profit)
    loss_per_order = loss / sales_num if sales_num > 0 else loss
    limit = 1200
    if 200 < sales_num <= 500:
        limit = 1800
    elif sales_num > 500:
        limit = 2000
    exceeded = loss > limit
    return {
        "limit_loss_cny": limit,
        "limit_loss_rate_cny": round(revenue * 0.05, 2) if revenue > 0 else 0,
        "loss_cny": round(loss, 2),
        "loss_per_order": round(loss_per_order, 2),
        "loss_rate": round(loss / revenue, 4) if revenue > 0 else 0,
        "exceeded": exceeded,
        "reason": f"总亏损{round(loss):,}元>上限{limit:,}元" if exceeded else f"上架近30天亏损未超过销量段上限{limit:,}元",
    }


def _judge_after30_profit_standard(row: Dict[str, Any]) -> Dict[str, Any]:
    sales = _to_float(row.get("total_sales", row.get("sales")))
    revenue = _to_float(row.get("total_revenue_cny", row.get("revenue_cny")))
    profit = _to_float(row.get("total_profit_cny", row.get("profit_cny")))
    loss = max(0.0, -profit)
    loss_per_order = loss / sales if sales > 0 else loss
    limit_loss_rate = revenue * 0.05 if revenue > 0 else 0
    exceeded = loss_per_order >= 3 or loss > limit_loss_rate
    parts = []
    if loss_per_order >= 3:
        parts.append(f"单均亏损{loss_per_order:.2f}元≥3元")
    if loss > limit_loss_rate:
        parts.append(f"总亏损{round(loss):,}元>销售额5%")
    return {
        "loss_cny": round(loss, 2),
        "loss_per_order": round(loss_per_order, 2),
        "loss_rate": round(loss / revenue, 4) if revenue > 0 else 0,
        "limit_loss_rate_cny": round(limit_loss_rate, 2),
        "min_month_profit_cny": 0,
        "month_profit_met": True,
        "exceeded": exceeded,
        "reason": "；".join(parts) if parts else "30天后亏损在标准内",
    }


def _judge_month_performance_standard(row: Dict[str, Any]) -> Dict[str, Any]:
    profit = _to_float(row.get("total_profit_cny", row.get("profit_cny")))
    met = profit >= PERFORMANCE_MONTH_PROFIT_THRESHOLD_CNY
    return {
        "eligible": met,
        "min_month_profit_cny": PERFORMANCE_MONTH_PROFIT_THRESHOLD_CNY,
        "month_profit_met": met,
        "performance_reason": (
            f"当月利润{profit:,.2f}元，已达到{PERFORMANCE_MONTH_PROFIT_THRESHOLD_CNY:,}元绩效门槛"
            if met else
            f"当月利润{profit:,.2f}元，未达到{PERFORMANCE_MONTH_PROFIT_THRESHOLD_CNY:,}元绩效门槛"
        ),
    }


def _new_arrival_30d_rows(conn, sid_filter: Optional[List[str]]) -> List[Dict[str, Any]]:
    if sid_filter == []:
        return []
    params: Dict[str, Any] = {"normal": "正常"}
    ph = _in_clause(PH_REPORTING_GROUPS, params, "ph")
    scope = _sid_in_clause(sid_filter, params, "s.sid", "scope")
    rows = conn.execute(text(f"""
        WITH sku_base AS (
            SELECT
                CAST(n.sid AS UNSIGNED) AS sid,
                n.asin,
                MIN(DATE(n.shelf_time)) AS shelf_date,
                SUBSTRING_INDEX(GROUP_CONCAT(NULLIF(n.sku, '') ORDER BY n.shelf_time), ',', 1) AS sku,
                SUBSTRING_INDEX(GROUP_CONCAT(NULLIF(n.shop_name, '') ORDER BY n.shelf_time), ',', 1) AS shop_name,
                SUBSTRING_INDEX(GROUP_CONCAT(NULLIF(COALESCE(n.merchandising, s.Merchandising), '') ORDER BY n.shelf_time), ',', 1) AS operator_name,
                SUBSTRING_INDEX(GROUP_CONCAT(NULLIF(s.Marketing_Team, '') ORDER BY n.shelf_time), ',', 1) AS team_name
            FROM new_arrival_monitoring_history n
            JOIN amz_shop_list s ON s.sid = CAST(n.sid AS UNSIGNED)
            WHERE n.shelf_time IS NOT NULL
              AND n.asin IS NOT NULL AND n.asin <> ''
              AND {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
              AND COALESCE(s.Store_status, '') = :normal
              {scope}
            GROUP BY CAST(n.sid AS UNSIGNED), n.asin
        ),
        shop_window AS (
            SELECT sid, MIN(shelf_date) AS window_start,
                   LEAST(DATE_ADD(MIN(shelf_date), INTERVAL 29 DAY), CURDATE()) AS window_end
            FROM sku_base GROUP BY sid
        ),
        base AS (
            SELECT b.*, w.window_start, w.window_end
            FROM sku_base b
            JOIN shop_window w ON w.sid = b.sid
            WHERE b.shelf_date >= w.window_start AND b.shelf_date <= w.window_end
        ),
        metric_agg AS (
            SELECT b.sid, b.asin,
                   COALESCE(SUM(CAST(NULLIF(m.volume, '') AS DECIMAL(18, 4))), 0) AS sales_30d,
                   COALESCE(SUM(COALESCE(m.amount, 0) * COALESCE(er.rate_to_cny, 1)), 0) AS revenue_cny,
                   COALESCE(SUM(COALESCE(m.Gross_profit, 0) * COALESCE(er.rate_to_cny, 1)), 0) AS profit_cny
            FROM base b
            LEFT JOIN margin m ON m.sid = b.sid AND m.ASIN = b.asin
                AND m.datetime >= b.window_start
                AND m.datetime < DATE_ADD(b.window_end, INTERVAL 1 DAY)
            LEFT JOIN monthly_exchange_rate er ON er.currency_code = m.Currency
                AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
            GROUP BY b.sid, b.asin
        )
        SELECT b.sid, b.asin, b.shelf_date, b.window_start, b.window_end,
               b.sku, b.shop_name, b.operator_name, b.team_name,
               COALESCE(ma.sales_30d, 0) AS sales_30d,
               COALESCE(ma.revenue_cny, 0) AS revenue_cny,
               COALESCE(ma.profit_cny, 0) AS profit_cny
        FROM base b
        LEFT JOIN metric_agg ma ON ma.sid = b.sid AND ma.asin = b.asin
    """), params).mappings().all()
    return [dict(r) for r in rows]


def _get_new_arrival_30d_profit_snapshot(conn, sid_filter: Optional[List[str]]) -> Dict[str, Any]:
    if sid_filter == []:
        return _empty_30d_profit()
    try:
        row = conn.execute(text("""
            SELECT summary_json, by_shop_json, by_operator_json, product_json, generated_at
            FROM new_arrival_30d_profit_snapshot
            WHERE id = 1
            ORDER BY generated_at DESC
            LIMIT 1
        """)).mappings().first()
        if row:
            products = _json_loads(row["product_json"], [])
            if sid_filter is not None:
                allowed = {str(s) for s in sid_filter}
                products = [p for p in products if str(p.get("sid")) in allowed]
            built = _build_new_arrival_30d_profit_summary(products)
            return {**built, "generated_at": row["generated_at"], "cached": True}
    except Exception:
        pass
    rows = _new_arrival_30d_rows(conn, sid_filter)
    return {**_build_new_arrival_30d_profit_summary(rows), "generated_at": datetime.utcnow().isoformat() + "Z", "cached": False}


@router.get("/new-arrival-30d-profit")
def new_arrival_30d_profit(
    shop: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        snapshot = _get_new_arrival_30d_profit_snapshot(conn, sid_filter)
        display = _build_new_arrival_30d_profit_summary(snapshot.get("products") or [])
        by_shop = display["byShop"]
        if shop:
            by_shop = [r for r in by_shop if r.get("shop") == shop]
        by_operator = display["byOperator"]
        return {
            "summary": display["summary"],
            "display_summary": display.get("display_summary") or display["summary"],
            "by_shop": by_shop,
            "by_operator": by_operator,
            "excluded_operators": sorted(NEW_ARRIVAL_30D_EXCLUDED_OPERATORS),
            "brief": {
                "top_operators": by_operator[:3],
                "loss_operators": sorted([r for r in by_operator if _to_float(r.get("total_profit_cny")) < 0],
                                         key=lambda x: _to_float(x.get("total_profit_cny")))[:3],
            },
            "generated_at": snapshot.get("generated_at"),
            "cached": snapshot.get("cached", False),
        }


def _latest_margin_date(conn) -> date:
    row = conn.execute(text("SELECT DATE(MAX(datetime)) AS d FROM margin")).mappings().first()
    value = (row or {}).get("d")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.today()


def _parse_date_param(value: Optional[str]) -> Optional[date]:
    text_value = str(value or "").strip()
    if not text_value:
        return None
    text_value = text_value.replace("/", "-")
    try:
        return datetime.strptime(text_value[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _after30_rows(conn, sid_filter: Optional[List[str]], scope_field: Optional[str] = None,
                  scope_name: Optional[str] = None, month_offset: int = 0,
                  as_of: Optional[date] = None,
                  period_mode: str = "month") -> List[Dict[str, Any]]:
    if sid_filter == []:
        return []
    today = as_of or date.today()
    if period_mode == "all_after30":
        month_first = date(1970, 1, 1)
        month_end = today
    else:
        month_index = today.year * 12 + today.month - 1 + month_offset
        month_first = date(month_index // 12, month_index % 12 + 1, 1)
        if month_offset == 0:
            month_end = today
        else:
            next_month = (month_first + timedelta(days=32)).replace(day=1)
            month_end = next_month - timedelta(days=1)
    params: Dict[str, Any] = {"normal": "正常", "unassigned": UNASSIGNED_NAME, "start": month_first, "end": month_end}
    params["as_of"] = today
    ph = _in_clause(PH_REPORTING_GROUPS, params, "ph")
    ph2 = _in_clause(PH_REPORTING_GROUPS, params, "ph2")
    scope1 = _sid_in_clause(sid_filter, params, "s.sid", "scope")
    scope2 = _sid_in_clause(sid_filter, params, "s.sid", "scopeb")
    scope_sql = ""
    if scope_field and scope_name:
        scope_sql = f" AND s.{scope_field} = :scope_name"
        params["scope_name"] = scope_name
    rows = conn.execute(text(f"""
        WITH first_shelf AS (
            SELECT CAST(n.sid AS UNSIGNED) AS sid, MIN(DATE(n.shelf_time)) AS first_shelf_date
            FROM new_arrival_monitoring_history n
            JOIN amz_shop_list s ON s.sid = CAST(n.sid AS UNSIGNED)
            WHERE n.shelf_time IS NOT NULL
              AND {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
              AND COALESCE(s.Store_status, '') = :normal
              {scope1}
            GROUP BY CAST(n.sid AS UNSIGNED)
        ),
        shop_window AS (
            SELECT s.sid, s.Shop_Name AS shop,
                   COALESCE(NULLIF(s.Merchandising, ''), :unassigned) AS operator_name,
                   s.Marketing_Team AS team_name,
                   fs.first_shelf_date,
                   GREATEST(:start, DATE_ADD(fs.first_shelf_date, INTERVAL 30 DAY)) AS calc_start,
                   :end AS calc_end
            FROM amz_shop_list s
            JOIN first_shelf fs ON fs.sid = s.sid
            WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph2})', 's.sid')}
              AND COALESCE(s.Store_status, '') = :normal
              AND DATE_ADD(fs.first_shelf_date, INTERVAL 30 DAY) <= :end
              {scope2}
              {scope_sql}
        ),
        metric_agg AS (
            SELECT w.sid,
                   COUNT(DISTINCT NULLIF(m.ASIN, '')) AS product_count,
                   COALESCE(SUM(CAST(NULLIF(m.volume, '') AS DECIMAL(18, 4))), 0) AS total_sales,
                   COALESCE(SUM(COALESCE(m.amount, 0) * COALESCE(er.rate_to_cny, 1)), 0) AS total_revenue_cny,
                   COALESCE(SUM(COALESCE(m.Gross_profit, 0) * COALESCE(er.rate_to_cny, 1)), 0) AS total_profit_cny
            FROM shop_window w
            LEFT JOIN margin m ON m.sid = w.sid
                AND m.datetime >= w.calc_start
                AND m.datetime < DATE_ADD(w.calc_end, INTERVAL 1 DAY)
            LEFT JOIN monthly_exchange_rate er ON er.currency_code = m.Currency
                AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
            WHERE w.calc_start <= w.calc_end
            GROUP BY w.sid
        )
        SELECT w.sid, w.shop, w.operator_name, w.team_name, w.first_shelf_date, w.calc_start, w.calc_end,
               DATEDIFF(:as_of, w.first_shelf_date) + 1 AS days_since_first_shelf,
               COALESCE(ma.product_count, 0) AS product_count,
               COALESCE(ma.total_sales, 0) AS total_sales,
               COALESCE(ma.total_revenue_cny, 0) AS total_revenue_cny,
               COALESCE(ma.total_profit_cny, 0) AS total_profit_cny
        FROM shop_window w
        LEFT JOIN metric_agg ma ON ma.sid = w.sid
        WHERE w.calc_start <= w.calc_end
        ORDER BY total_profit_cny DESC, w.shop
    """), params).mappings().all()
    return [dict(r) for r in rows]


def _summarize_after30(
    rows: List[Dict[str, Any]],
    shop: Optional[str] = None,
    hide_excluded_display: bool = True,
    data_scope: Optional[str] = None,
) -> Dict[str, Any]:
    raw_by_shop = []
    for r in rows:
        operator_name = r.get("operator_name") or UNASSIGNED_NAME
        base = {
            "sid": _to_int(r.get("sid")) or None,
            "shop": r.get("shop") or UNASSIGNED_NAME,
            "operator_name": operator_name,
            "team_name": r.get("team_name") or "",
            "first_shelf_date": _fmt_date(r.get("first_shelf_date")) if r.get("first_shelf_date") else None,
            "calc_start": _fmt_date(r.get("calc_start")) if r.get("calc_start") else None,
            "calc_end": _fmt_date(r.get("calc_end")) if r.get("calc_end") else None,
            "days_since_first_shelf": _to_int(r.get("days_since_first_shelf")),
            "product_count": _to_int(r.get("product_count")),
            "total_sales": _to_float(r.get("total_sales")),
            "total_revenue_cny": round(_to_float(r.get("total_revenue_cny")), 2),
            "total_profit_cny": round(_to_float(r.get("total_profit_cny")), 2),
        }
        raw_by_shop.append({**base, **_judge_after30_profit_standard(base)})
    by_shop_all = [
        r for r in raw_by_shop
        if not hide_excluded_display or r.get("operator_name") not in NEW_ARRIVAL_30D_EXCLUDED_OPERATORS
    ]
    by_shop = [r for r in by_shop_all if r.get("shop") == shop] if shop else by_shop_all
    operator_map: Dict[str, Dict[str, Any]] = {}
    for row in by_shop_all:
        item = operator_map.setdefault(row["operator_name"], {
            "operator_name": row["operator_name"], "shop_count": 0, "product_count": 0,
            "total_sales": 0, "total_revenue_cny": 0, "total_profit_cny": 0,
            "exceeded_shop_count": 0, "min_first_shelf_date": None,
            "min_calc_start": None, "max_calc_end": None,
        })
        item["shop_count"] += 1
        item["product_count"] += _to_int(row.get("product_count"))
        item["total_sales"] += _to_float(row.get("total_sales"))
        item["total_revenue_cny"] += _to_float(row.get("total_revenue_cny"))
        item["total_profit_cny"] += _to_float(row.get("total_profit_cny"))
        if row.get("exceeded"):
            item["exceeded_shop_count"] += 1
        for src, dst, op in [("first_shelf_date", "min_first_shelf_date", "min"), ("calc_start", "min_calc_start", "min"), ("calc_end", "max_calc_end", "max")]:
            val = row.get(src)
            if val and (not item[dst] or (val < item[dst] if op == "min" else val > item[dst])):
                item[dst] = val
    by_operator = []
    for r in operator_map.values():
        base = {**r, "total_revenue_cny": round(r["total_revenue_cny"], 2), "total_profit_cny": round(r["total_profit_cny"], 2)}
        by_operator.append({**base, **_judge_after30_profit_standard(base)})
    by_operator.sort(key=lambda x: x["total_profit_cny"], reverse=True)
    summary = {
        "shop_count": 0, "product_count": 0, "total_sales": 0, "total_revenue_cny": 0,
        "total_profit_cny": 0, "achieved_shop_count": 0, "exceeded_shop_count": 0, "min_first_shelf_date": None,
        "min_calc_start": None, "max_calc_end": None,
        "data_scope": data_scope or "PH在营店；仅统计已过首个SKU开售30天的店铺；按当前自然月计算。",
    }
    
    for row in raw_by_shop:
        summary["shop_count"] += 1
        summary["product_count"] += _to_int(row.get("product_count"))
        summary["total_sales"] += _to_float(row.get("total_sales"))
        summary["total_revenue_cny"] += _to_float(row.get("total_revenue_cny"))
        summary["total_profit_cny"] += _to_float(row.get("total_profit_cny"))
        summary["exceeded_shop_count" if row.get("exceeded") else "achieved_shop_count"] += 1
        for src, dst, op in [("first_shelf_date", "min_first_shelf_date", "min"), ("calc_start", "min_calc_start", "min"), ("calc_end", "max_calc_end", "max")]:
            val = row.get(src)
            if val and (not summary[dst] or (val < summary[dst] if op == "min" else val > summary[dst])):
                summary[dst] = val
    summary["total_revenue_cny"] = round(summary["total_revenue_cny"], 2)
    summary["total_profit_cny"] = round(summary["total_profit_cny"], 2)
    rule = _judge_after30_profit_standard(summary)
    summary.update({
        "total_loss_cny": rule["loss_cny"],
        "loss_per_order": rule["loss_per_order"],
        "loss_rate": rule["loss_rate"],
        "limit_loss_rate_cny": rule["limit_loss_rate_cny"],
        "min_month_profit_cny": rule["min_month_profit_cny"],
        "month_profit_met": rule["month_profit_met"],
        "operator_count": len(by_operator),
        "exceeded_operator_count": len([r for r in by_operator if r.get("exceeded")]),
        "achieved_operator_count": len([r for r in by_operator if not r.get("exceeded")]),
    })
    return {"summary": summary, "display_summary": summary, "by_shop": by_shop, "by_operator": by_operator}


@router.get("/new-arrival-after30-profit")
def new_arrival_after30_profit(
    shop: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        built = _summarize_after30(
            _after30_rows(conn, sid_filter, period_mode="all_after30"),
            shop,
            data_scope="PH在营店；仅统计已过首个SKU开售30天的店铺；按首单满30天后至今累计。",
        )
        return {
            **built,
            "excluded_operators": sorted(NEW_ARRIVAL_30D_EXCLUDED_OPERATORS),
            "generated_at": datetime.utcnow().isoformat() + "Z",
        }


def _month_window(offset: int = 0, as_of: Optional[date] = None) -> Dict[str, Any]:
    today = as_of or date.today()
    month_index = today.year * 12 + today.month - 1 + offset
    first = date(month_index // 12, month_index % 12 + 1, 1)
    if offset == 0:
        end = today
    else:
        end = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return {
        "offset": offset,
        "month": first.strftime("%Y-%m"),
        "label": f"{first.month}月",
        "start": first.strftime("%Y-%m-%d"),
        "end": end.strftime("%Y-%m-%d"),
        "is_current_month": offset == 0,
    }


def _after30_performance(
    conn,
    sid_filter,
    scope_field: str,
    scope_name: str,
    offset: int,
    as_of: Optional[date] = None,
) -> Dict[str, Any]:
    win = _month_window(offset, as_of)
    rows = _after30_rows(conn, sid_filter, scope_field, scope_name, offset, as_of=as_of)
    built = _summarize_after30(rows, hide_excluded_display=False)
    summary = built["summary"]
    rule = _judge_after30_profit_standard(summary)
    performance_rule = _judge_month_performance_standard(summary)
    eligible = performance_rule["eligible"]
    return {
        **win,
        "status": "eligible" if eligible else "blocked",
        "eligible": eligible,
        "shop_count": _to_int(summary.get("shop_count")),
        "exceeded_shop_count": _to_int(summary.get("exceeded_shop_count")),
        "product_count": _to_int(summary.get("product_count")),
        "total_sales": _to_float(summary.get("total_sales")),
        "total_revenue_cny": _to_float(summary.get("total_revenue_cny")),
        "total_profit_cny": _to_float(summary.get("total_profit_cny")),
        "total_loss_cny": rule["loss_cny"],
        "loss_per_order": rule["loss_per_order"],
        "loss_rate": rule["loss_rate"],
        "limit_loss_rate_cny": rule["limit_loss_rate_cny"],
        "min_month_profit_cny": performance_rule["min_month_profit_cny"],
        "month_profit_met": performance_rule["month_profit_met"],
        "reason": performance_rule["performance_reason"],
        "shops": sorted(built["by_shop"], key=lambda x: _to_float(x.get("loss_cny")), reverse=True)[:5],
    }


def _build_owner_member_names(raw_names: List[Any], owner_name: str) -> List[str]:
    owner = str(owner_name or "").strip()
    seen = set()
    others = []
    has_self = False
    for value in raw_names:
        name = str(value or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if owner and name == owner:
            has_self = True
        else:
            others.append(name)
    return ([owner] if has_self else []) + others


def _owner_ph_member_names(conn, sid_filter, owner_name: str) -> List[str]:
    if sid_filter == []:
        return []
    owner = str(owner_name or "").strip()
    if not owner:
        return []
    params: Dict[str, Any] = {"normal": "正常", "owner": owner}
    ph = _in_clause(PH_REPORTING_GROUPS, params, "phmember")
    scope = _sid_in_clause(sid_filter, params, "s.sid", "memberscope")
    rows = conn.execute(text(f"""
        SELECT TRIM(s.Merchandising) AS member_name
        FROM amz_shop_list s
        WHERE s.person_in_charge = :owner
          AND {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
          AND COALESCE(s.Store_status, '') = :normal
          AND TRIM(COALESCE(s.Merchandising, '')) <> ''
          {scope}
        UNION
        SELECT TRIM(s.Merchandising) AS member_name
        FROM amz_shop_list s
        WHERE TRIM(s.Merchandising) = :owner
          AND {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
          AND COALESCE(s.Store_status, '') = :normal
          AND TRIM(COALESCE(s.Merchandising, '')) <> ''
          {scope}
    """), params).mappings().all()
    return _build_owner_member_names([r.get("member_name") for r in rows], owner)


def _member_month_status(month: Dict[str, Any]) -> str:
    if _to_int(month.get("shop_count")) <= 0:
        return "pending"
    return "achieved" if month.get("eligible") is not False else "blocked"


def _build_owner_loss_rule_payload(owner_name: str, member_performances: List[Dict[str, Any]]) -> Dict[str, Any]:
    current_summary = {
        "month": "",
        "label": "本月",
        "shop_count": 0,
        "total_sales": 0,
        "total_revenue_cny": 0,
        "total_profit_cny": 0,
    }
    members = []
    counts = {"valid_count": 0, "achieved_count": 0, "blocked_count": 0, "pending_count": 0}
    owner = str(owner_name or "").strip()
    for item in member_performances:
        name = str(item.get("name") or "").strip()
        current = dict(item.get("current_month") or {})
        previous = dict(item.get("previous_month") or {})
        if current.get("month"):
            current_summary["month"] = current.get("month")
        if current.get("label"):
            current_summary["label"] = current.get("label")
        status = _member_month_status(current)
        if status == "pending":
            counts["pending_count"] += 1
        else:
            counts["valid_count"] += 1
            counts["achieved_count" if status == "achieved" else "blocked_count"] += 1
            current_summary["shop_count"] += _to_int(current.get("shop_count"))
            current_summary["total_sales"] += _to_float(current.get("total_sales"))
            current_summary["total_revenue_cny"] += _to_float(current.get("total_revenue_cny"))
            current_summary["total_profit_cny"] += _to_float(current.get("total_profit_cny"))
        members.append({
            "name": name,
            "is_self": bool(owner and name == owner),
            "status": status,
            "current_month": current,
            "previous_month": previous,
        })
    current_summary["total_revenue_cny"] = round(current_summary["total_revenue_cny"], 2)
    current_summary["total_profit_cny"] = round(current_summary["total_profit_cny"], 2)
    summary_rule = _judge_after30_profit_standard(current_summary)
    performance_rule = _judge_month_performance_standard(current_summary)
    current_summary.update({
        "eligible": performance_rule["eligible"],
        "total_loss_cny": summary_rule["loss_cny"],
        "loss_per_order": summary_rule["loss_per_order"],
        "loss_rate": summary_rule["loss_rate"],
        "limit_loss_rate_cny": summary_rule["limit_loss_rate_cny"],
        "min_month_profit_cny": performance_rule["min_month_profit_cny"],
        "month_profit_met": performance_rule["month_profit_met"],
        "reason": performance_rule["performance_reason"],
    })
    order = {"blocked": 0, "pending": 1, "achieved": 2}
    members.sort(key=lambda m: (
        0 if m["is_self"] else 1,
        order.get(m["status"], 9),
        _to_float((m.get("current_month") or {}).get("total_profit_cny")),
    ))
    return {
        "owner_summary": {
            "owner_name": owner,
            "member_count": len(members),
            **counts,
            "summary_current_month": current_summary,
        },
        "members": members,
    }


def _has_ph_normal_scope(conn, sid_filter, scope_field: str, scope_name: str) -> bool:
    if sid_filter == []:
        return False
    if scope_field not in {"Merchandising", "person_in_charge"} or not scope_name:
        return False
    params: Dict[str, Any] = {"normal": "正常", "scope_name": scope_name}
    ph = _in_clause(PH_REPORTING_GROUPS, params, "phscope")
    scope = _sid_in_clause(sid_filter, params, "sid", "scope")
    row = conn.execute(text(f"""
        SELECT COUNT(*) AS cnt
        FROM amz_shop_list
        WHERE {reporting_filter('ph', f'Marketing_Team IN ({ph})', 'sid')}
          AND COALESCE(Store_status, '') = :normal
          AND {scope_field} = :scope_name
          {scope}
    """), params).mappings().first()
    return _to_int((row or {}).get("cnt")) > 0











OPERATOR_PROFIT_TARGETS: Dict[int, tuple] = {
    2: (-500, 2000), 3: (2000, 8000), 4: (8000, 20000),
    5: (20000, 35000), 6: (35000, 50000), 7: (50000, 65000),
    8: (65000, 80000), 9: (75000, 90000), 10: (85000, 100000),
    11: (95000, 110000), 12: (100000, 130000),
}


OPERATOR_SCORECARD_MONTH_OVERRIDES: Dict[str, int] = {
    "演示人员036": 7,
    "演示人员017": 12,
}


def _fetch_exam_total_scores(db: Session) -> Dict[str, int]:
    """§8 考试总分:Portal 主库 exam_attempts,status='graded' 取 score_total;
    同名多次取最新一次(graded_at→submitted_at→id)。按考生姓名(trim)匹配运营。"""
    if db is None:
        return {}
    rows = db.execute(
        text("""
            SELECT
                a.candidate_name,
                a.score_total,
                a.graded_at,
                a.submitted_at,
                a.id
            FROM exam_attempts AS a
            LEFT JOIN exam_papers AS p ON p.id = a.paper_id
            WHERE a.status = 'graded'
              AND a.score_objective IS NOT NULL
              AND a.score_subjective IS NOT NULL
              AND a.score_total IS NOT NULL
              AND COALESCE(NULLIF(a.content_snapshot -> 'paper' ->> 'name', ''), p.name, '') = :paper_name
        """),
        {"paper_name": "运营基础测试"},
    ).all()
    latest: Dict[str, tuple] = {}
    scores: Dict[str, int] = {}
    for name, total, graded_at, submitted_at, aid in rows:
        key = (name or "").strip()
        if not key:
            continue
        sort_key = (graded_at or submitted_at or datetime.min, aid or 0)
        if key not in latest or sort_key > latest[key]:
            latest[key] = sort_key
            scores[key] = total
    return scores


def _fetch_exam_score_histories(db: Session) -> Dict[str, List[float]]:
    """运营基础测试按新到旧返回成绩，供连续两次考试红线判断。"""
    if db is None:
        return {}
    rows = db.execute(
        text("""
            SELECT a.candidate_name, a.score_total, a.graded_at, a.submitted_at, a.id
            FROM exam_attempts AS a
            LEFT JOIN exam_papers AS p ON p.id = a.paper_id
            WHERE a.status = 'graded'
              AND a.score_total IS NOT NULL
              AND COALESCE(NULLIF(a.content_snapshot -> 'paper' ->> 'name', ''), p.name, '') = :paper_name
        """),
        {"paper_name": "运营基础测试"},
    ).all()
    ordered: Dict[str, List[tuple]] = {}
    for name, total, graded_at, submitted_at, aid in rows:
        key = (name or "").strip()
        if key:
            ordered.setdefault(key, []).append(
                ((graded_at or submitted_at or datetime.min, aid or 0), _to_float(total))
            )
    return {
        name: [score for _, score in sorted(values, key=lambda x: x[0], reverse=True)]
        for name, values in ordered.items()
    }


def _apply_exam_policy(operators: List[Dict[str, Any]], histories: Dict[str, List[float]]) -> None:
    for op in operators:
        scores = histories.get(op.get("operator_name"), [])
        if not scores:
            continue
        op["exam_recent_scores"] = scores[:2]
        if op.get("hr_class") == "试用" and scores[0] < 70:
            op["policy_status"] = "考试未通过"
            op["policy_tone"] = "bad"
            op["policy_action"] = "试用期不予转正"
            continue
        if (
            op.get("hr_class") == "转正"
            and op.get("sold")
            and len(scores) >= 2
            and all(score < 70 for score in scores[:2])
        ):
            if _to_float(op.get("profit_completion_rate")) < 1:
                op["policy_status"] = "淘汰候选"
                op["policy_tone"] = "bad"
                op["policy_action"] = "连续2次考试<70且利润未达标，进入淘汰评审"
            else:
                op["exam_exemption"] = "利润已达标，考试不作为淘汰依据，须补考"


def _next_month_first(d: date) -> date:
    """开卖起点所在月的下个月 1 号(§3③ 起算日,开售当月不算)。"""
    return date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)




OPERATOR_MONTH_AGE_ADJUST: Dict[str, int] = {"黎婷": 1}


OPERATOR_SHOP_MONTH_AGE_ADJUST: Dict[tuple, int] = {("演示人员001", "DEMO-EFAB-UK"): 1}


def _add_months(d: date, n: int) -> date:
    if not n:
        return d
    idx = d.year * 12 + (d.month - 1) + n
    return date(idx // 12, idx % 12 + 1, 1)  


def _add_calendar_months(d: date, n: int) -> date:
    if not n:
        return d
    idx = d.year * 12 + (d.month - 1) + n
    year = idx // 12
    month = idx % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(d.day, last_day))


def _as_date(v: Any) -> Optional[date]:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return _parse_date_param(str(v)) if v else None


def _apply_shop_month_age_adjust(op: str, shop_name: str, first_available: Any) -> Any:
    months = OPERATOR_SHOP_MONTH_AGE_ADJUST.get(((op or "").strip(), (shop_name or "").strip()), 0)
    if not months or not first_available:
        return first_available
    fa_d = _as_date(first_available)
    if not fa_d:
        return first_available
    return _add_calendar_months(fa_d, months)


def _merge_first_available_for_operator(current: Optional[Any], op: str, shop_name: str, first_available: Any) -> Any:
    current = _as_date(current)
    adjusted = _as_date(_apply_shop_month_age_adjust(op, shop_name, first_available))
    return adjusted if adjusted and (current is None or adjusted < current) else current


def _operator_target_pack(op: str, shops: List[Dict[str, Any]],
                          as_of: date, hire_date: Optional[date]) -> Dict[str, Any]:
    """仅用 UK/AU/DE/FR 考核店铺取档；同站点多店只取一次月龄线。"""
    shops = [shop for shop in shops if shop.get("site") in ASSESSMENT_SITES]
    if not shops:
        return {"version": "2026-10", "status": "待核", "reason": "无支持站点的考核店铺"}
    detail = []
    for shop in shops:
        site = shop.get("site")
        first = _as_date(_apply_shop_month_age_adjust(op, shop.get("shop_name") or "",
                                                        shop.get("first_available")))
        if not first:
            return {"version": "2026-10", "status": "待核",
                    "reason": f"{shop.get('shop_name') or '店铺'}首次可售待核"}
        detail.append({"sid": str(shop.get("sid") or ""), "shop": shop.get("shop_name"),
                       "site": site, "first_available": first.isoformat()})
    sites = {shop["site"] for shop in detail}
    if len(sites) != 1:
        
        totals = [0, 0, 0]
        for shop in detail:
            first = _as_date(shop["first_available"])
            sell_start = max(first, hire_date) if hire_date else first
            calc_start = _add_months(_next_month_first(sell_start), OPERATOR_MONTH_AGE_ADJUST.get(op, 0))
            if as_of < calc_start:
                return {"version": "2026-10", "status": "待核", "reason": "部分跨站点店铺尚未进入 M1",
                        "shops": detail}
            age = _scorecard_assess_month(calc_start, as_of)
            tiers = tiers_for(shop["site"], age, as_of)
            shop.update(assess_month=age, minimum=tiers[0], cultivate=tiers[1], head=tiers[2])
            for index, value in enumerate(tiers):
                totals[index] += value
        return {"version": "2026-10", "status": "ready", "minimum": totals[0],
                "cultivate": totals[1], "head": totals[2],
                "allow_head": all(shop["assess_month"] >= 4 for shop in detail), "shops": detail}
    first = min(_as_date(shop["first_available"]) for shop in detail)
    sell_start = max(first, hire_date) if hire_date else first
    calc_start = _add_months(_next_month_first(sell_start), OPERATOR_MONTH_AGE_ADJUST.get(op, 0))
    if as_of < calc_start:
        return {"version": "2026-10", "status": "待核", "reason": "尚未进入 M1", "shops": detail}
    age = _scorecard_assess_month(calc_start, as_of)
    if op in OPERATOR_SCORECARD_MONTH_OVERRIDES:
        anchor = OPERATOR_SCORECARD_MONTH_OVERRIDES[op]
        age = min(12, anchor + (as_of.year - 2026) * 12 + as_of.month - 10)
    tiers = tiers_for(next(iter(sites)), age, as_of)
    if tiers is None:
        return {"version": "2026-10", "status": "待核", "reason": "利润档位待核", "shops": detail}
    for shop in detail:
        shop["assess_month"] = age
    return {"version": "2026-10", "status": "ready", "minimum": tiers[0],
            "cultivate": tiers[1], "head": tiers[2],
            "allow_head": age >= 4, "shops": detail}


def _operator_site_assessments(op: str, shops: List[Dict[str, Any]],
                               metrics_by_site: Dict[str, Dict[str, Any]],
                               assessment_end: date, today: date, data_as_of: date,
                               hire_date: Optional[date]) -> List[Dict[str, Any]]:
    """跨站点人员分别比较本站利润与本站月龄线，不生成合并档位。"""
    sites = sorted({shop.get("site") for shop in shops if shop.get("site") in ASSESSMENT_SITES})
    if len(sites) < 2:
        return []
    month_start = data_as_of.replace(day=1)
    elapsed = (data_as_of - month_start).days + 1
    month_days = (_next_month_first(month_start) - month_start).days
    next_days = (_next_month_first(_next_month_first(month_start)) - _next_month_first(month_start)).days
    result = []
    for site in sites:
        site_shops = [shop for shop in shops if shop.get("site") == site]
        met = metrics_by_site.get(site) or {}
        settled = _operator_target_pack(op, site_shops, assessment_end, hire_date)
        current = _operator_target_pack(op, site_shops, today, hire_date)
        following = _operator_target_pack(op, site_shops, _next_month_first(today), hire_date)
        profit = _to_float(met.get("profit_cny"))
        mtd = _to_float(met.get("mtd_profit_cny"))
        daily = mtd / elapsed if elapsed else 0.0
        forecast = _month_forecast(mtd, elapsed, month_days, current.get("minimum"))
        outlook = (_next_month_outlook(
            following["minimum"], next_days, daily,
        ) if following.get("status") == "ready" and following.get("minimum") else None)

        def stage(pack: Dict[str, Any], value: Optional[float]) -> Dict[str, Any]:
            ready = pack.get("status") == "ready"
            return {
                "status": pack.get("status"), "reason": pack.get("reason"),
                "month": (pack.get("shops") or [{}])[0].get("assess_month"),
                "profit": round(value, 2) if value is not None else None,
                "minimum": pack.get("minimum"), "cultivate": pack.get("cultivate"),
                "head": pack.get("head"),
                "label": nearest_label(value, (pack["minimum"], pack["cultivate"], pack["head"]),
                                       allow_head=pack["allow_head"]) if ready and value is not None else None,
            }

        result.append({
            "site": site,
            "settled": {**stage(settled, profit), "loss_redline": "亏损超标" in
                        _operator_business_judgment(
                            (settled.get("shops") or [{}])[0].get("assess_month"),
                            settled.get("status") == "ready", profit,
                            _to_float(met.get("sales_qty")), _to_float(met.get("revenue_cny")),
                            settled,
                        )["label"]},
            "current": {**stage(current, forecast["expected"]), "actual": round(mtd, 2),
                        "verdict": forecast["verdict"], "required_daily": forecast["required_daily"]},
            "next": {**stage(following, outlook["projected_profit"] if outlook else None),
                     "at_risk": outlook["at_risk"] if outlook else None,
                     "outlook_status": outlook["status"] if outlook else None},
        })
    return result


def _operator_split_site_policy(sites: List[Dict[str, Any]]) -> Dict[str, Any]:
    """跨站点风险按各站分别判线，不能靠一站超额抵消另一站缺口。"""
    pending = [s for s in sites if s["settled"]["status"] != "ready"]
    if pending:
        return {"profit_completion_rate": None, "policy_status": "目标待核",
                "policy_tone": "muted", "policy_action": f"{pending[0]['site']}：{pending[0]['settled']['reason']}"}
    completion = min(
        (1.0 if s["settled"]["profit"] >= s["settled"]["minimum"] else 0.0)
        if s["settled"]["minimum"] <= 0 else s["settled"]["profit"] / s["settled"]["minimum"]
        for s in sites
    )
    losses = [s["site"] for s in sites if s["settled"]["loss_redline"]]
    if losses:
        return {"profit_completion_rate": completion, "policy_status": "亏损红线",
                "policy_tone": "bad", "policy_action": f"{'、'.join(losses)}亏损超标，停止盲目扩品"}
    misses = [s["site"] for s in sites if s["settled"]["month"] != 1
              and s["settled"]["profit"] < s["settled"]["minimum"]]
    if misses:
        return {"profit_completion_rate": completion, "policy_status": "利润未达标",
                "policy_tone": "bad", "policy_action": f"{'、'.join(misses)}未达最低线；停止采购新品"}
    if any(s["settled"]["month"] == 1 for s in sites):
        return {"profit_completion_rate": completion, "policy_status": "观察期",
                "policy_tone": "ok", "policy_action": "分站观察，月结后分别判断"}
    return {"profit_completion_rate": completion, "policy_status": "达标",
            "policy_tone": "ok", "policy_action": "各站分别达标"}


def _operator_business_judgment(assess_month: Optional[int], sold: bool,
                                profit: float, sales: float, revenue: float,
                                target_pack: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """§5+§6 业务判定复合标签。"""
    if not sold or assess_month is None:
        return {"label": "未开卖", "tone": "muted"}
    if target_pack and target_pack.get("version") == "2026-10":
        if target_pack.get("status") != "ready":
            return {"label": "目标待核", "tone": "muted"}
        levels = (target_pack["minimum"], target_pack["cultivate"], target_pack["head"])
        label = nearest_label(profit, levels, allow_head=target_pack["allow_head"])
        loss = max(0.0, -profit)
        if assess_month <= 1:
            limit = 1200 if sales <= 300 else (1800 if sales <= 600 else 2000)
            broken = loss > limit
        else:
            broken = loss > 0 and not ((loss / sales if sales > 0 else loss) <= 3
                                       and loss < revenue * 0.05)
        return {"label": label + ("·亏损超标" if broken else ""),
                "tone": "bad" if broken or label == "低于目标" else "ok"}
    loss = max(0.0, -profit)
    if assess_month <= 1:
        
        limit = 1200 if sales <= 300 else (1800 if sales <= 600 else 2000)
        if loss <= 0:
            return {"label": "观察期·出单", "tone": "ok"}
        if loss <= limit:
            return {"label": f"观察期·亏损可控(<={limit})", "tone": "warn"}
        return {"label": f"观察期·亏损超标(>{limit})", "tone": "bad"}
    lo, hi = OPERATOR_PROFIT_TARGETS.get(min(assess_month, 12), OPERATOR_PROFIT_TARGETS[12])
    
    pass_lo = max(lo, 0.0)
    near_lo = max(lo * 0.6, 0.0)
    if profit >= hi:
        base, tone = "超标", "ok"
    elif profit >= pass_lo:
        base, tone = "达标", "ok"
    elif profit >= near_lo and profit >= 0:
        base, tone = "接近", "warn"
    else:
        base, tone = "未达", "bad"
    
    if loss > 0:
        redline_ok = (loss / sales if sales > 0 else loss) <= 3 and loss < revenue * 0.05
        base += "·亏损可控" if redline_ok else "·亏损超标"
        tone = "warn" if redline_ok else "bad"
    return {"label": base, "tone": tone}


def _minimum_profit_target(assess_month: Optional[int]) -> Optional[float]:
    """月龄最低利润目标。第2月负下限按 0 作为严格通过线。"""
    if not assess_month or assess_month < 2:
        return None
    lo, _ = OPERATOR_PROFIT_TARGETS.get(min(assess_month, 12), OPERATOR_PROFIT_TARGETS[12])
    return max(float(lo), 0.0)


def _month_forecast(
    mtd: float,
    elapsed_days: int,
    month_days: int,
    target: Optional[float],
) -> Dict[str, Any]:
    """本月预测：已实现利润 + 本月日均利润×1.10×剩余日历天。"""
    remaining = max(month_days - elapsed_days, 0)
    daily = mtd / elapsed_days if elapsed_days > 0 else 0.0
    floor = daily * month_days
    expected = mtd + daily * 1.1 * remaining
    result: Dict[str, Any] = {"floor": floor, "expected": expected}
    if target is None:  
        result.update(required_daily=None, verdict=None)
        return result
    gap = target - mtd
    if gap <= 0:
        result.update(required_daily=0, verdict="已达标")
    elif remaining <= 0:
        result.update(required_daily=None, verdict="基本无望")
    else:
        required_daily = gap / remaining
        result["required_daily"] = required_daily
        if expected >= target:
            result["verdict"] = "冲刺可达"
        elif required_daily <= daily * 1.1 * 2:
            result["verdict"] = "需大幅提速"
        else:
            result["verdict"] = "基本无望"
    return result


def _next_month_outlook(
    next_target: float,
    next_month_days: int,
    mtd_daily: float,
) -> Dict[str, Any]:
    """下月预测固定按本月已过日历天数的日均利润增长 10%。"""
    required_daily = next_target / next_month_days
    projected_daily = mtd_daily * 1.1
    projected_profit = projected_daily * next_month_days
    completion = projected_profit / next_target if next_target > 0 else 1.0
    status = "reachable" if completion >= 1 else "watch" if completion >= 0.9 else "risk"
    return {
        "required_daily": required_daily,
        "pace_lift": (required_daily / projected_daily - 1) if projected_daily > 0 else None,
        "at_risk": status == "risk",
        "status": status,
        "projected_profit": projected_profit,
        "projection_method": "mtd_daily_plus_10pct",
    }


def _latest_week_profit_growth(weekly_profits: Optional[List[float]]) -> Optional[float]:
    """最近完整周较上一完整周的利润增速；上周非正时不强算比例。"""
    if not weekly_profits or len(weekly_profits) < 2:
        return None
    previous = _to_float(weekly_profits[-2])
    current = _to_float(weekly_profits[-1])
    if previous <= 0:
        return None
    return (current - previous) / previous


def _weekly_profit_series(
    rows: List[Dict[str, Any]],
    as_of: date,
    weeks: int = 6,
) -> List[Dict[str, Any]]:
    """Build consecutive 7-day profit buckets, oldest first, ending at ``as_of``."""
    rows_by_index = {
        _to_int(r.get("week_index")): {
            "profit": round(_to_float(r.get("profit_cny")), 2),
            "sales": round(_to_float(r.get("sales_qty")), 2),
        }
        for r in rows
        if 0 <= _to_int(r.get("week_index")) < weeks
    }
    out: List[Dict[str, Any]] = []
    for week_index in range(weeks - 1, -1, -1):
        week_end = as_of - timedelta(days=week_index * 7)
        week_start = week_end - timedelta(days=6)
        has_data = week_index in rows_by_index
        values = rows_by_index.get(week_index, {"profit": 0.0, "sales": 0.0})
        out.append({
            "period": f"{week_start:%m-%d}~{week_end:%m-%d}",
            "week_start": _fmt_date(week_start),
            "week_end": _fmt_date(week_end),
            "has_data": has_data,
            **values,
        })
    return out


def _weekly_change(previous: Any, current: Any) -> Optional[float]:
    """金额按分比较；零/负基数及未知值不伪造下降百分比。"""
    try:
        base, value = Decimal(str(previous)), Decimal(str(current))
        if not base.is_finite() or not value.is_finite():
            return None
        base = base.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        value = value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        return float((value - base) / base) if base > 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _weekly_governance_status(
    trend: List[Dict[str, Any]],
    sell_start: Any,
    as_of: date,
    previous_profit: Any,
    forecast_profit: Any,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    sell_start_date = _parse_date_param(str(sell_start or ""))
    if sell_start_date and 0 <= (as_of - sell_start_date).days < 28:
        return {
            "code": "observe", "label": "前4周观察", "tone": "neutral",
            "metric": None, "streak": 0, "latest_change": None,
            "profit_streak": 0, "sales_streak": 0,
            "action": "正常上新，只记录数据", "next_check": "第5周开始考核",
        }

    if _to_float(previous_profit) > 100000 or _to_float(forecast_profit) > 100000:
        return {
            "code": "relaxed", "label": "放宽权限", "tone": "positive",
            "metric": None, "streak": 0, "latest_change": None,
            "profit_streak": 0, "sales_streak": 0,
            "action": "正常上新，每周复核利润", "next_check": "每周更新利润后复核权限",
        }

    def trailing_streak(field: str) -> Tuple[int, Optional[float]]:
        streak = 0
        latest_change: Optional[float] = None
        for index in range(len(trend) - 1, 0, -1):
            current = trend[index]
            previous = trend[index - 1]
            if not current.get("has_data") or not previous.get("has_data"):
                break
            change = _weekly_change(previous.get(field), current.get(field))
            if index == len(trend) - 1:
                latest_change = change
            if change is None or change >= 0:
                break
            if change > -0.02:
                continue  
            streak += 1
        return streak, latest_change

    
    
    
    profit_streak, latest_change = trailing_streak("profit")
    sales_streak, _sales_change = trailing_streak("sales")
    streak = profit_streak
    metric = "利润" if streak else None

    states = {
        0: ("normal", "正常", "neutral", "正常上新，继续周度监控", "利润连续有效下降2周则重点预警"),
        1: ("normal", "正常", "neutral", "正常上新，继续周度监控", "利润连续有效下降2周则重点预警"),
        2: ("warning", "重点预警", "warning", "主管提前介入，定位利润下滑原因", "利润下降中断则回正常，再跌进整改第1周"),
        3: ("remediation_1", "整改第1周", "danger", "暂停新品采购并压缩上新，集中整改", "再跌进入整改第2周"),
        4: ("remediation_2", "整改第2周", "danger", "继续整改1周，复核首周动作", "再跌进入淘汰候选"),
    }
    code, label, tone, action, next_check = states.get(
        streak,
        ("elimination", "淘汰候选", "danger", "管理层复核，进入淘汰流程", "执行人员淘汰流程"),
    )
    def comparison_amount(value):
        try:
            amount = float(value)
            return round(amount, 2) if math.isfinite(amount) else None
        except (TypeError, ValueError, OverflowError):
            return None

    return {
        "code": code, "label": label, "tone": tone, "metric": metric,
        "streak": streak, "latest_change": latest_change,
        "profit_streak": profit_streak, "sales_streak": sales_streak,
        "action": action, "next_check": next_check,
        "comparison": {
            "previous_start": trend[-2].get("week_start"),
            "previous_end": trend[-2].get("week_end"),
            "current_start": trend[-1].get("week_start"),
            "current_end": trend[-1].get("week_end"),
            "previous_profit": comparison_amount(trend[-2].get("profit")),
            "current_profit": comparison_amount(trend[-1].get("profit")),
        } if len(trend) >= 2 else None,
    }


def _cohort_ranking(entries: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """同批(=相同考核月)内按经营结果与效率分别排名。

    rank 1 = 最好,并列取相同名次(竞赛排名);percentile 0=最好 1=最差。
    """
    buckets: Dict[Any, List[Dict[str, Any]]] = {}
    for e in entries:
        am = _to_int(e.get("assess_month"))
        if not am:
            continue
        buckets.setdefault(e.get("cohort_key") or am, []).append(e)

    out: Dict[str, Dict[str, Any]] = {}
    for cohort_key, group in buckets.items():
        n = len(group)
        am = _to_int(group[0].get("assess_month"))

        def rank_metric(field: str, *, lower_is_better: bool = False) -> Dict[str, Dict[str, Any]]:
            values = sorted((_to_float(e.get(field)) for e in group), reverse=not lower_is_better)
            median = values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2
            metric: Dict[str, Dict[str, Any]] = {}
            for item in group:
                value = _to_float(item.get(field))
                rank = next(i for i, candidate in enumerate(values) if (
                    candidate >= value if lower_is_better else candidate <= value
                )) + 1
                metric[item["operator_name"]] = {
                    "value": round(value, 2),
                    "rank": rank,
                    "median": round(median, 2),
                    "percentile": round((rank - 1) / max(n - 1, 1), 4),
                }
            return metric

        metric_defs = {
            "profit": ("mtd", False),
            "sales": ("sales_30d_daily", False),
            "density": ("mature_sales_density", False),
            "listings": ("mature_active_listing_count", False),
            "ad_coverage": ("ad_coverage", False),
        }
        ranked = {
            key: rank_metric(field, lower_is_better=lower)
            for key, (field, lower) in metric_defs.items()
        }
        ordered = sorted(group, key=lambda e: -_to_float(e.get("mtd")))
        profit_values = sorted((_to_float(e.get("mtd")) for e in group), reverse=True)
        
        
        members = [
            {"name": e["operator_name"],
             "mtd": round(_to_float(e.get("mtd")), 2),
             "rank": next(i for i, v in enumerate(profit_values) if v <= _to_float(e.get("mtd"))) + 1}
            for e in ordered
        ]
        for e in ordered:
            name = e["operator_name"]
            profit = ranked["profit"][name]
            out[e["operator_name"]] = {
                "assess_month": am,
                "cohort_label": str(cohort_key) if isinstance(cohort_key, str) else f"M{am}",
                "peers": n,
                "rank": profit["rank"],
                "median_mtd": profit["median"],
                "percentile": profit["percentile"],
                "metrics": {key: values[name] for key, values in ranked.items()},
                "members": members,
            }
    return out



WATCH_SORT_ORDER: Dict[str, int] = {
    "rescue": 0, "next_wall": 1, "declining": 2,
    "top": 3, "improving": 4, "good": 5, "normal": 6, "pending": 7, "hopeless": 8,
}

_WATCH_LABEL_PRIORITY = ("rescue", "next_wall", "hopeless", "declining", "normal")
_ACTIONABLE_WATCH_LEVELS = frozenset({"rescue", "next_wall", "declining", "hopeless"})
_POSITIVE_WATCH_LEVELS = frozenset({"top", "improving", "good"})
_COHORT_BOTTOM_PERCENTILE = 0.8
_COHORT_TOP_PERCENTILE = 0.2
_COHORT_MIN_PEERS = 3


def _watch_classify(
    verdict: Optional[str],
    next_at_risk: Optional[bool],
    next_pace_lift: Optional[float],
    trend: List[Dict[str, Any]],
    cohort: Optional[Dict[str, Any]],
    current_target: Optional[float] = None,
    next_outlook_status: Optional[str] = None,
    mtd_weekly_average: Optional[float] = None,
    overall_rank: Optional[int] = None,
    overall_peers: Optional[int] = None,
    current_week_growth: Optional[float] = None,
    stage_label: Optional[str] = None,
    new_standard: bool = False,
) -> Dict[str, Any]:
    """按预警级别分类。next_salvageable = 下月需提速幅度 ≤100%,视为还够得着。"""
    next_stalled = bool(next_at_risk) and next_pace_lift is None
    next_salvageable = bool(next_at_risk) and next_pace_lift is not None and next_pace_lift <= 1.0
    hits: Dict[str, str] = {}

    if new_standard:
        if verdict in ("需大幅提速", "基本无望"):
            hits["rescue"] = "本月预测低于完整月最低线，需复盘当前利润跑速"
        if next_outlook_status in ("watch", "risk") and verdict in ("已达标", "冲刺可达"):
            hits["next_wall"] = "下月预测低于完整月最低线，需提前调整经营动作"
    else:
        if verdict == "需大幅提速":
            hits["rescue"] = "当月未达标,但按当前跑速仍追得回"
        if next_stalled and verdict in ("已达标", "冲刺可达", "基本无望"):
            hits["next_wall"] = "下月月龄跳档,近7天无产出,下月目标存在风险"
        elif next_salvageable and verdict in ("已达标", "冲刺可达", "基本无望"):
            lift = f"{next_pace_lift:+.0%}" if next_pace_lift is not None else "—"
            reason = f"下月月龄跳档,目标需提速 {lift}"
            if current_week_growth is not None and next_pace_lift is not None:
                gap = next_pace_lift - current_week_growth
                reason += f",当前周增速 {current_week_growth:+.0%}"
                reason += f",尚差 {gap:.0%}" if gap > 0 else ",当前增速已覆盖"
            hits["next_wall"] = reason
        if verdict == "基本无望" and not next_salvageable and not next_stalled:
            hits["hopeless"] = "当月与下月均已超出可追赶范围"

    completed = [
        t for t in trend
        if t.get("has_data", True) and t.get("profit") is not None
    ]
    latest_profit = _to_float(completed[-1].get("profit")) if completed else 0.0
    average_week = _to_float(mtd_weekly_average)
    materially_below_average = average_week <= 0 or latest_profit < average_week * 0.9
    if (len(completed) >= 3
            and completed[-1]["profit"] < completed[-2]["profit"] < completed[-3]["profit"]
            and materially_below_average):
        hits["declining"] = "最近3周利润连续下滑"
    
    
    
    
    if (verdict not in ("已达标", "冲刺可达") and _to_float(current_target) > 0
            and cohort and _to_int(cohort.get("peers")) >= _COHORT_MIN_PEERS
            and _to_float(cohort.get("percentile")) >= _COHORT_BOTTOM_PERCENTILE):
        hits["declining"] = f"同批 {cohort.get('rank')}/{cohort.get('peers')},处于后 20%"

    for level in _WATCH_LABEL_PRIORITY:
        if level in hits:
            return {"level": level, "reasons": list(hits.values())}

    
    current_good = verdict in ("已达标", "冲刺可达") and _to_float(current_target) > 0
    if current_good and stage_label == "头部":
        return {"level": "top", "reasons": ["按本月预测利润接近头部档，月结后定档"]}
    if current_good and stage_label == "可培养":
        return {"level": "good", "reasons": ["按本月预测利润接近可培养档，月结后定档"]}
    overall_count = _to_int(overall_peers)
    overall_position = _to_int(overall_rank)
    overall_top_cutoff = max(1, math.ceil(overall_count * _COHORT_TOP_PERCENTILE))
    if (current_good and next_outlook_status not in ("watch", "pace_watch") and overall_count >= 5
            and 0 < overall_position <= overall_top_cutoff):
        return {
            "level": "top",
            "reasons": [f"全员当月利润 {overall_position}/{overall_count},位于前 20%"],
        }
    cohort_peers = _to_int((cohort or {}).get("peers"))
    cohort_percentile = _to_float((cohort or {}).get("percentile"))
    if (current_good and cohort_peers >= _COHORT_MIN_PEERS
            and cohort_percentile <= _COHORT_TOP_PERCENTILE):
        return {
            "level": "top",
            "reasons": [f"同批 {cohort.get('rank')}/{cohort_peers},利润位于前 20%"],
        }
    if (current_good and len(completed) >= 3
            and completed[-1]["profit"] > completed[-2]["profit"] > completed[-3]["profit"]):
        return {"level": "improving", "reasons": ["最近3周利润连续增长"]}
    if current_good and not next_at_risk and next_outlook_status not in ("watch", "pace_watch"):
        return {"level": "good", "reasons": ["当月可达标,下月预测仍可达"]}
    return {"level": "normal", "reasons": []}


def _watch_talking_point(row: Dict[str, Any]) -> str:
    """规则拼装的多维谈话点(非 LLM),同时保留一句话文本供飞书消息使用。"""
    a = row.get("absolute") or {}
    operations = row.get("operations") or {}
    cohort = row.get("cohort") or {}
    metrics = cohort.get("metrics") or {}
    parts: List[str] = []
    target, mtd = a.get("current_target"), a.get("mtd")
    if target:
        seg = f"本月 ¥{_to_float(mtd):,.0f}/¥{_to_float(target):,.0f}"
        required = a.get("required_daily")
        if required is not None and _to_float(required) <= 0:
            
            seg += ",已达标"
        elif required is not None:
            seg += f",日均需 {_to_float(required):,.0f}"
            if a.get("mtd_daily") is not None:
                seg += f"(本月日均 {_to_float(a['mtd_daily']):,.0f})"
        parts.append(seg)
    if a.get("next_at_risk") and a.get("next_target"):
        lift = a.get("next_pace_lift")
        seg = f"下月跳 M{a.get('next_assess_month')}=¥{_to_float(a['next_target']):,.0f}"
        if lift is not None:
            seg += ",需提速 >1000%" if lift > 10 else f",需提速 {lift:+.0%}"
        parts.append(seg)
    parts.append(
        f"近30天日均 {_to_float(operations.get('sales_30d_daily')):,.1f} 单；"
        f"成熟在售 {_to_int(operations.get('mature_active_listing_count'))} 条，"
        f"近7天销量 {_to_int(operations.get('mature_sales_7d'))}，"
        f"密度 {_to_float(operations.get('mature_sales_density')):.1f}%"
    )
    ad_available = bool(operations.get("ad_data_available"))
    ad_links = _to_int(operations.get("ad_active_listing_count"))
    ad_coverage = _to_float(operations.get("ad_coverage"))
    ad_acos = operations.get("ad_acos")
    if ad_available:
        ad_seg = f"近7天广告活跃链接 {ad_links} 条，覆盖 {ad_coverage:.1f}%"
        if ad_acos is not None:
            ad_seg += f"，整体 ACOS {_to_float(ad_acos):.1f}%"
        parts.append(ad_seg)

    if cohort and _to_int(cohort.get("peers")) >= 2:
        peers = _to_int(cohort.get("peers"))
        labels = [("profit", "利润"), ("sales", "销量"), ("density", "密度"),
                  ("listings", "在售")]
        if ad_available:
            labels.append(("ad_coverage", "广告覆盖"))
        ranks = [f"{label}{_to_int(metrics.get(key, {}).get('rank'))}/{peers}" for key, label in labels]
        parts.append(f"同批 M{_to_int(cohort.get('assess_month'))}：" + "、".join(ranks))

    profit_rank = _to_int(metrics.get("profit", {}).get("rank"))
    sales_rank = _to_int(metrics.get("sales", {}).get("rank"))
    density_rank = _to_int(metrics.get("density", {}).get("rank"))
    listing_rank = _to_int(metrics.get("listings", {}).get("rank"))
    peers = _to_int(cohort.get("peers"))
    if ad_acos is not None and _to_float(ad_acos) > 50:
        action = "先查高 ACOS 链接和无效花费，保留有单广告"
    elif peers >= 3 and density_rank > (peers + 1) / 2 and listing_rank <= (peers + 1) / 2:
        action = "在售规模不小但链接效率偏低，先处理低效链接与库存分配"
    elif peers >= 3 and sales_rank <= (peers + 1) / 2 and profit_rank > (peers + 1) / 2:
        action = "销量不弱但利润落后，重点复核售价、毛利和广告成本"
    elif peers >= 3 and sales_rank > (peers + 1) / 2 and ad_coverage < _to_float(metrics.get("ad_coverage", {}).get("median")):
        action = "销量与广告覆盖均偏弱，优先给高潜在售链接补曝光"
    elif a.get("next_at_risk"):
        action = "按下月利润档位倒推每周销量、密度和广告动作"
    else:
        action = "保持当前节奏，复盘高密度链接并复制有效动作"
    parts.append("建议：" + action)
    return "；".join(parts)


def _build_watchlist(
    operators: List[Dict[str, Any]],
    weekly_profit_rows: List[Dict[str, Any]],
    as_of: date,
    ad_metrics: Optional[Dict[str, Dict[str, Any]]] = None,
    cohort_operators: Optional[List[Dict[str, Any]]] = None,
    visible_names: Optional[set] = None,
) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    by_op: Dict[str, List[Dict[str, Any]]] = {}
    for r in weekly_profit_rows:
        by_op.setdefault(r.get("operator_name"), []).append(r)

    ad_metrics = ad_metrics or {}
    cohort_entries = []
    for o in (cohort_operators if cohort_operators is not None else operators):
        if o.get("assessment_configured") is False:
            continue
        target_shops = o.get("current_target_shops") or []
        cohort_key = None
        if (o.get("current_target_status") == "ready" and target_shops
                and len({shop["site"] for shop in target_shops}) == 1):
            shop = target_shops[0]
            cohort_key = f"{shop['site']} M{shop['assess_month']}"
        elif o.get("current_target_status") == "ready" and len(target_shops) > 1:
            cohort_key = f"多店:{o['operator_name']}"
        ad = ad_metrics.get(o["operator_name"], {})
        listing_count = _to_int(o.get("mature_active_listing_count"))
        ad_links = _to_int(ad.get("ad_active_listing_count"))
        cohort_entries.append({
            "operator_name": o["operator_name"],
            "assess_month": o.get("assess_month"),
            "cohort_key": cohort_key,
            "mtd": o.get("mtd_profit_cny"),
            "current_target": o.get("current_target_low"),
            "sales_30d_daily": o.get("sales_30d_daily"),
            "mature_sales_density": o.get("mature_sales_density"),
            "mature_active_listing_count": listing_count,
            "ad_coverage": ad_links / listing_count * 100 if listing_count else 0,
        })
    cohort = _cohort_ranking(cohort_entries)
    overall_entries = sorted(
        (
            entry for entry in cohort_entries
            if _to_float(entry.get("current_target")) > 0
        ),
        key=lambda entry: _to_float(entry.get("mtd")),
        reverse=True,
    )
    overall_ranks = {
        entry["operator_name"]: index + 1
        for index, entry in enumerate(overall_entries)
    }
    overall_peers = len(overall_entries)

    rows: List[Dict[str, Any]] = []
    for o in operators:
        name = o["operator_name"]
        target_ready = (all(s["current"]["status"] == "ready" for s in o.get("site_assessments") or [])
                        if o.get("site_assessments") else o.get("current_target_status") != "待核")
        target_ready = target_ready and o.get("assessment_configured") is not False
        ad = ad_metrics.get(name, {})
        listing_count = _to_int(o.get("mature_active_listing_count"))
        ad_links = _to_int(ad.get("ad_active_listing_count"))
        ad_sales = _to_float(ad.get("ad_sales_usd"))
        operations = {
            "sales_30d_daily": round(_to_float(o.get("sales_30d_daily")), 2),
            "mature_active_listing_count": listing_count,
            "mature_sales_7d": _to_int(o.get("mature_sales_7d")),
            "mature_sales_density": round(_to_float(o.get("mature_sales_density")), 2),
            "ad_active_listing_count": ad_links,
            "ad_coverage": round(ad_links / listing_count * 100, 2) if listing_count else 0,
            "ad_cost_usd": round(_to_float(ad.get("ad_cost_usd")), 2),
            "ad_sales_usd": round(ad_sales, 2),
            "ad_acos": round(_to_float(ad.get("ad_cost_usd")) / ad_sales * 100, 2) if ad_sales else None,
            "ad_data_available": bool(ad),
        }
        absolute = {
            "assessment_configured": o.get("assessment_configured", True),
            "assessment_start": o.get("calc_start"),
            "first_available": o.get("first_available"),
            "current_target": o.get("current_target_low"),
            "current_target_upper": o.get("current_target_head"),
            "current_target_cultivate": o.get("current_target_cultivate"),
            "target_status": o.get("current_target_status"),
            "target_reason": o.get("current_target_reason"),
            "target_shops": o.get("current_target_shops") or [],
            "site_assessments": o.get("site_assessments") or [],
            "settled_stage": (o.get("performance_label") if o.get("target_standard") == "2026-10"
                              and o.get("target_status") == "ready" else None),
            "settled_month": (o.get("assessment_end") or "")[:7],
            "mtd": o.get("mtd_profit_cny"),
            "personal_goal": None,  
            "verdict": o.get("forecast_verdict"),
            "required_daily": o.get("forecast_required_daily"),
            "recent_daily": o.get("profit_7d_daily"),
            "mtd_daily": _to_float(o.get("mtd_profit_cny")) / max(as_of.day, 1),
            "next_assess_month": o.get("next_assess_month"),
            "next_target": o.get("next_target_low"),
            "next_required_daily": o.get("next_required_daily"),
            "next_pace_lift": o.get("next_pace_lift"),
            "next_at_risk": o.get("next_at_risk"),
            "next_outlook_status": o.get("next_outlook_status"),
            "next_projected_profit": o.get("next_projected_profit"),
            "next_projection_method": o.get("next_projection_method"),
            "current_week_growth": o.get("current_week_growth"),
            "next_growth_gap": o.get("next_growth_gap"),
        }
        trend = _weekly_profit_series(by_op.get(name, []), as_of)
        governance = _weekly_governance_status(
            trend,
            o.get("sell_start"),
            as_of,
            o.get("mtd_profit_cny"),
            o.get("forecast_expected"),
        )
        if o.get("assessment_configured") is False:
            governance = {"code": "pending", "label": "仅展示", "tone": "neutral"}
        coh = cohort.get(name)
        if not target_ready:
            coh = None
        if coh and visible_names is not None and isinstance(coh.get("members"), list):
            
            coh = dict(coh, members=[
                m for m in coh["members"]
                if m.get("name") in visible_names or m.get("name") == name
            ])
        stage_label = None
        if target_ready and o.get("current_target_cultivate") is not None:
            
            stage_label = nearest_label(
                _to_float(o.get("forecast_expected")),
                (o["current_target_low"], o["current_target_cultivate"],
                 o["current_target_head"]),
                allow_head=all(shop["assess_month"] >= 4 for shop in absolute["target_shops"]),
            )
            absolute["forecast_stage"] = stage_label
        watch = _watch_classify(
            o.get("forecast_verdict"), o.get("next_at_risk"),
            o.get("next_pace_lift"), trend, coh,
            current_target=o.get("current_target_low"),
            next_outlook_status=o.get("next_outlook_status"),
            mtd_weekly_average=(
                _to_float(o.get("mtd_profit_cny")) / max(as_of.day, 1) * 7
            ),
            overall_rank=overall_ranks.get(name) if not o.get("current_target_shops") else None,
            overall_peers=overall_peers if not o.get("current_target_shops") else None,
            current_week_growth=o.get("current_week_growth"),
            stage_label=stage_label,
            new_standard=bool(o.get("current_target_shops")),
        ) if target_ready else {"level": "pending", "reasons": [o.get("current_target_reason") or "目标待核"]}
        if absolute["site_assessments"] and watch["level"] in ("rescue", "next_wall"):
            if watch["level"] == "rescue":
                risk_sites = [s["site"] for s in absolute["site_assessments"]
                              if s["current"]["verdict"] in ("需大幅提速", "基本无望")]
                reason = f"{'、'.join(risk_sites)}本月预测未达最低线"
            else:
                risk_sites = [s["site"] for s in absolute["site_assessments"]
                              if s["next"]["at_risk"] or s["next"]["outlook_status"] == "watch"]
                reason = f"{'、'.join(risk_sites)}下月预测未达最低线"
            watch = {**watch, "reasons": [reason] + watch["reasons"][1:]}
        row = {
            "operator_name": name,
            "team": o.get("team_name") or o.get("team"),
            "sites": o.get("sites") or [],
            "shop_names": o.get("shop_names") or [],
            "leader": _resolve_operator_leader(name, o.get("leader")),
            "month_age": o.get("month_age"),
            "assess_month": o.get("assess_month"),
            "absolute": absolute,
            "trend": trend,
            "cohort": coh,
            "operations": operations,
            "watch": watch,
            "governance": governance,
        }
        row["talking_point"] = _watch_talking_point(row)
        rows.append(row)

    rows.sort(key=lambda r: (WATCH_SORT_ORDER.get(r["watch"]["level"], 9),
                            -_to_float(r["absolute"].get("mtd"))))
    return rows


def _watch_push_post(leader: str, rows: List[Dict[str, Any]], as_of: str) -> Optional[Dict[str, Any]]:
    """组装飞书 post 正文。无人需要介入返回 None(防打扰,不发空消息)。"""
    actionable = [
        r for r in rows
        if (r.get("watch") or {}).get("level") in _ACTIONABLE_WATCH_LEVELS
    ]
    if not actionable:
        return None
    label = {"rescue": "抢救窗口", "next_wall": "下月撞墙",
             "declining": "正在变差", "hopeless": "已无望"}
    content: List[List[Dict[str, str]]] = [
        [{"tag": "text", "text": f"数据至 {as_of} · {len(actionable)}/{len(rows)} 名下属需要介入"}],
    ]
    for r in actionable:
        lv = label.get((r.get("watch") or {}).get("level"), "关注")
        if (r.get("absolute") or {}).get("target_shops"):
            lv = {"rescue": "达标风险", "next_wall": "下月风险"}.get(
                (r.get("watch") or {}).get("level"), lv)
        content.append([{"tag": "text", "text": f"【{lv}】{r.get('operator_name')}（M{r.get('assess_month')}）"}])
        content.append([{"tag": "text", "text": f"  {r.get('talking_point') or ''}"}])
    return {"title": f"{leader} · 铺货预警", "content": content}


def _profit_completion(
    profit: float,
    assess_month: Optional[int],
    target_progress: float = 1.0,
) -> Optional[float]:
    target = _minimum_profit_target(assess_month)
    if target is None:
        return None
    if target == 0:
        return 1.0 if profit >= 0 else 0.0
    progress_target = target * _scorecard_target_progress(target_progress)
    return profit / progress_target if progress_target > 0 else None


def _operator_policy_status(
    *,
    sold: bool,
    grace: bool,
    assess_month: Optional[int],
    profit: float,
    profit_redline_broken: bool,
    target_progress: float = 1.0,
    new_target: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    if new_target and new_target.get("version") == "2026-10":
        minimum = new_target.get("minimum")
        completion = (1.0 if profit >= minimum else 0.0) if minimum is not None and minimum <= 0 else (
            profit / minimum if minimum else None)
        if new_target.get("status") != "ready":
            return {"profit_completion_rate": None, "policy_status": "目标待核",
                    "policy_tone": "muted", "policy_action": new_target.get("reason") or "核对店铺月龄"}
    else:
        completion = _profit_completion(profit, assess_month, target_progress)
    if not sold:
        return {
            "profit_completion_rate": completion,
            "policy_status": "开卖首月" if grace else "未开卖",
            "policy_tone": "muted",
            "policy_action": "观察",
        }
    if assess_month == 1:
        return {
            "profit_completion_rate": completion,
            "policy_status": "观察期",
            "policy_tone": "warn" if profit_redline_broken else "ok",
            "policy_action": "停止盲目扩品" if profit_redline_broken else "正常经营",
        }
    if profit_redline_broken:
        return {
            "profit_completion_rate": completion,
            "policy_status": "亏损红线",
            "policy_tone": "bad",
            "policy_action": "停止盲目扩品",
        }
    if completion is not None and completion < 1:
        return {
            "profit_completion_rate": completion,
            "policy_status": "利润未达标",
            "policy_tone": "bad",
            "policy_action": "停止采购新品；新品由中台接管上架",
        }
    return {
        "profit_completion_rate": completion,
        "policy_status": "达标",
        "policy_tone": "ok",
        "policy_action": "正常经营",
    }








OPERATOR_VOLUME_TARGETS: Dict[int, int] = {
    1: 100, 2: 300, 3: 600, 4: 1000, 5: 1500, 6: 2000,
    7: 2500, 8: 3000, 9: 3500, 10: 4000, 11: 4500, 12: 5000,
}


_PROFIT_BANDS = {"A": ((45, 50), (55, 60)), "B": ((35, 45), (45, 55)),
                 "C": ((25, 35), (35, 45)), "D": ((10, 30), (15, 35)), "E": ((0, 10), (0, 15))}
_VOLUME_BANDS = {"A": ((28, 35), (32, 40)), "B": ((18, 27), (20, 31)), "C": ((0, 17), (0, 20))}
_EXAM_BANDS = {"A": (12, 15), "B": (7, 11), "C": (0, 6)}


def _interp(frac: float, lo: float, hi: float) -> float:
    frac = 0.0 if frac < 0 else (1.0 if frac > 1 else frac)
    return round(lo + frac * (hi - lo), 1)


def _scorecard_month_progress_factor(today: date) -> float:
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    elapsed_days = max(1, min(today.day, days_in_month))
    return elapsed_days / days_in_month


def _scorecard_assess_month(calc_start: Optional[date], as_of: date) -> Optional[int]:
    """Return the calendar-month assessment band (M1-M12).

    calc_start is always the first day of the month after selling starts. Using
    elapsed days / 30.44 can advance the band on a long month's final day, so
    assessment bands must be based on calendar month boundaries instead.
    """
    if calc_start is None or as_of < calc_start:
        return None
    month_delta = (as_of.year - calc_start.year) * 12 + as_of.month - calc_start.month
    return min(month_delta + 1, 12)


def _scorecard_assessment_window(today: date, data_as_of: date) -> tuple[date, date, float, str]:
    """利润达标只使用最近一个已结束的完整自然月。"""
    current_start = date(today.year, today.month, 1)
    previous_end = current_start - timedelta(days=1)
    previous_start = date(previous_end.year, previous_end.month, 1)
    return previous_start, previous_end, 1.0, "上月完整月"


def _scorecard_data_as_of(conn, today: date) -> date:
    latest = _as_date(_latest_margin_date(conn))
    if latest and latest.year == today.year and latest.month == today.month:
        return min(latest, today)
    return today


def _scorecard_target_progress(target_progress: float) -> float:
    try:
        progress = float(target_progress)
    except (TypeError, ValueError):
        return 1.0
    return max(0.0, min(progress, 1.0))


def _progress_target(value, target_progress: float):
    if value is None:
        return None
    return value * _scorecard_target_progress(target_progress)


def _scorecard_tier(total, score_date: Optional[date] = None) -> tuple[str, str]:
    if total is None:
        return "—", "muted"
    if total >= 70:
        return "合格", "ok"
    day = score_date.day if score_date else None
    if day is not None and day <= 5:
        return "观察", "warn"
    if day is not None and day <= 10:
        return "预警", "warn"
    if total >= 50:
        return "预警", "warn"
    return "预警·高危(<50)", "bad"  


def _score_profit(assess_month, profit, sales, lo, hi, has_exam, redline_broken, target_progress=1.0) -> float:
    band = lambda b: _PROFIT_BANDS[b][0 if has_exam else 1]
    if assess_month <= 1:  
        if redline_broken:
            pl, ph = band("E"); return _interp(0.3, pl, ph)
        if profit >= 0:
            pl, ph = band("A"); return _interp(0.6, pl, ph)
        pl, ph = band("B"); return _interp(0.5, pl, ph)
    lo = _progress_target(lo, target_progress)
    hi = _progress_target(hi, target_progress)
    if redline_broken:
        pl, ph = band("E"); return _interp(0.2, pl, ph)
    if lo is not None and lo > 0:
        r = profit / lo
        if r >= 1:     b, frac = "A", min((r - 1) / 0.5, 1.0)
        elif r >= 0.8: b, frac = "B", (r - 0.8) / 0.2
        elif r >= 0.6: b, frac = "C", (r - 0.6) / 0.2
        elif r >= 0.3: b, frac = "D", (r - 0.3) / 0.3
        else:          b, frac = "E", max(r, 0.0) / 0.3
    else:  
        if hi and profit >= hi:                b, frac = "A", 0.6
        elif profit >= 0:                      b, frac = "B", (profit / hi) if hi else 0.5
        elif lo is not None and profit >= lo:  b, frac = "C", (profit - lo) / (0 - lo)
        else:                                  b, frac = "E", 0.0
    pl, ph = band(b); return _interp(frac, pl, ph)


def _score_volume(assess_month, sales, has_exam, target_progress=1.0) -> Optional[float]:
    target = OPERATOR_VOLUME_TARGETS.get(min(assess_month, 12))
    if not target:
        return None
    target = max(target * _scorecard_target_progress(target_progress), 1e-6)
    band = lambda b: _VOLUME_BANDS[b][0 if has_exam else 1]
    r = sales / target
    if r >= 1:     b, frac = "A", min((r - 1) / 0.5, 1.0)
    elif r >= 0.6: b, frac = "B", (r - 0.6) / 0.4
    else:          b, frac = "C", r / 0.6
    pl, ph = band(b); return _interp(frac, pl, ph)


def _score_exam(exam_score) -> Optional[float]:
    if exam_score is None:
        return None
    s = _to_float(exam_score)
    if s >= 80:   pl, ph = _EXAM_BANDS["A"]; frac = min((s - 80) / 20, 1.0)
    elif s >= 70: pl, ph = _EXAM_BANDS["B"]; frac = (s - 70) / 10
    else:         pl, ph = _EXAM_BANDS["C"]; frac = s / 70
    return _interp(frac, pl, ph)


def _score_operator(assess_month, sold, profit, sales, lo, hi, exam_score, redline_broken, grace=False,
                    target_progress=1.0, score_date: Optional[date] = None) -> Dict[str, Any]:
    if not sold or assess_month is None:  
        
        return {"profit_score": None, "volume_score": None, "exam_pts": None,
                "total_score": None, "tier": "开卖首月" if grace else "未开卖", "tier_tone": "muted"}
    has_exam = exam_score is not None
    ps = _score_profit(assess_month, profit, sales, lo, hi, has_exam, redline_broken, target_progress)
    vs = _score_volume(assess_month, sales, has_exam, target_progress)
    es = _score_exam(exam_score)
    total = round(ps + vs + (es or 0), 1) if (ps is not None and vs is not None) else None
    tier, tone = _scorecard_tier(total, score_date)
    return {"profit_score": ps, "volume_score": vs, "exam_pts": es,
            "total_score": total, "tier": tier, "tier_tone": tone}


def _site_of(shop_name) -> Optional[str]:
    """店名末尾 -XX 站点码(UK/AU/DE...);无则 None。"""
    import re
    m = re.search(r"-([A-Z]{2})$", str(shop_name or "").strip())
    return m.group(1) if m else None



SCORECARD_SITE_SQL = "RIGHT(TRIM(s.Shop_Name), 3) IN ('-UK', '-AU', '-DE', '-FR')"




_FIRST_AVAIL_CACHE: Dict[str, Any] = {"data": None, "ts": 0.0}
_FIRST_AVAIL_TTL = 6 * 3600
_FIRST_AVAIL_SINGLE_FLIGHT = TTLCache(ttl=_FIRST_AVAIL_TTL, max_entries=1)
_FIRST_AVAIL_SNAPSHOT_TABLE = "mwkj2_fba_first_available_snapshot"


def _load_first_available_parallel(sids: List[Any]) -> Dict[str, Any]:
    """最多4个独立连接；保留逐店索引查询，避免全表聚合与共享连接并发。"""
    clean = sorted({str(sid).strip() for sid in sids if str(sid or '').strip()})
    if not clean:
        return {}
    chunks = [clean[i::4] for i in range(min(4, len(clean)))]

    def load(chunk):
        with connect_with_retry(_get_engine()) as worker_conn:
            return _fba_first_available_for_sids(worker_conn, chunk)

    with ThreadPoolExecutor(max_workers=4) as pool:
        return {sid: stamp for result in pool.map(load, chunks) for sid, stamp in result.items()}


def _fba_first_available_for_sids(conn, sids: List[Any]) -> Dict[str, Any]:
    """按字符串 sid 查近期库存及归档，保留每店历史最早可售时间。"""
    clean_sids = sorted({str(sid).strip() for sid in sids if str(sid or "").strip()})
    if not clean_sids:
        return {}
    data: Dict[str, Any] = {}
    for sid in clean_sids:
        row = conn.execute(text("""
        SELECT MIN(f.time) AS first_available
        FROM fba_history f
        WHERE f.sid = :fba_sid
          AND CAST(f.fba_available AS UNSIGNED) > 0
        """), {"fba_sid": sid}).mappings().first()
        if row and row["first_available"]:
            data[sid] = row["first_available"]
    for row in load_first_available_archive(conn, sids=clean_sids):
        sid = str(row["sid"])
        stamp = row["first_available_unsigned_at"]
        if stamp is not None and (sid not in data or stamp < data[sid]):
            data[sid] = stamp
    return data


def _first_available_snapshot_rows(
    db: Optional[Session], sids: List[Any]
) -> tuple[Dict[str, Any], set[str]]:
    """Read the cross-worker snapshot.  ``known`` includes checked rows with no stock yet."""
    clean_sids = sorted({str(sid).strip() for sid in sids if str(sid or "").strip()})
    if db is None or not clean_sids:
        return {}, set()
    params: Dict[str, Any] = {}
    sid_in = _in_clause(clean_sids, params, "first_snapshot_sid")
    try:
        rows = db.execute(text(f"""
            SELECT sid, first_available
            FROM {_FIRST_AVAIL_SNAPSHOT_TABLE}
            WHERE sid IN ({sid_in})
        """), params).mappings().all()
    except Exception:
        logger.warning("first-available snapshot unavailable; falling back to source", exc_info=True)
        db.rollback()
        return {}, set()
    known = {str(row["sid"]) for row in rows}
    available = {
        str(row["sid"]): row["first_available"]
        for row in rows
        if row["first_available"] is not None
    }
    return available, known


def _load_first_available_cached(sids: List[Any], db: Optional[Session]) -> Dict[str, Any]:
    """Prefer the shared Portal snapshot and query only not-yet-snapshotted shops."""
    clean_sids = sorted({str(sid).strip() for sid in sids if str(sid or "").strip()})
    snapshot, known = _first_available_snapshot_rows(db, clean_sids)
    missing = [sid for sid in clean_sids if sid not in known]
    if missing:
        snapshot.update(_load_first_available_parallel(missing))
    return snapshot


def _refresh_first_available_snapshot(db: Session, today: date) -> int:
    """Refresh missing shops and once-daily recheck shops that have not stocked yet."""
    with connect_with_retry(_get_engine()) as conn:
        params: Dict[str, Any] = {}
        ph = _in_clause(PH_REPORTING_GROUPS, params, "first_refresh_team")
        rows = conn.execute(text(f"""
            SELECT s.sid
            FROM amz_shop_list s
            WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
              AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))
        """), params).mappings().all()
    sids = sorted({str(row["sid"]).strip() for row in rows if str(row["sid"] or "").strip()})
    if not sids:
        return 0
    query_params: Dict[str, Any] = {"today": today}
    sid_in = _in_clause(sids, query_params, "first_refresh_sid")
    existing = db.execute(text(f"""
        SELECT sid, first_available, checked_at
        FROM {_FIRST_AVAIL_SNAPSHOT_TABLE}
        WHERE sid IN ({sid_in})
    """), query_params).mappings().all()
    existing_by_sid = {str(row["sid"]): row for row in existing}
    due = [
        sid for sid in sids
        if sid not in existing_by_sid
        or (
            existing_by_sid[sid]["first_available"] is None
            and (_as_date(existing_by_sid[sid]["checked_at"]) or date.min) < today
        )
    ]
    if not due:
        _FIRST_AVAIL_CACHE["data"] = {
            sid: row["first_available"]
            for sid, row in existing_by_sid.items()
            if row["first_available"] is not None
        }
        _FIRST_AVAIL_CACHE["ts"] = time.time()
        return 0
    fetched = _load_first_available_parallel(due)
    checked_at = datetime.now()
    for sid in due:
        db.execute(text(f"DELETE FROM {_FIRST_AVAIL_SNAPSHOT_TABLE} WHERE sid = :sid"), {"sid": sid})
        db.execute(text(f"""
            INSERT INTO {_FIRST_AVAIL_SNAPSHOT_TABLE}
                (sid, first_available, checked_at, updated_at)
            VALUES (:sid, :first_available, :checked_at, :checked_at)
        """), {
            "sid": sid,
            "first_available": fetched.get(sid),
            "checked_at": checked_at,
        })
    db.commit()
    cached_data = {
        sid: row["first_available"]
        for sid, row in existing_by_sid.items()
        if row["first_available"] is not None
    }
    cached_data.update(fetched)
    _FIRST_AVAIL_CACHE["data"] = cached_data
    _FIRST_AVAIL_CACHE["ts"] = time.time()
    return len(due)


def _first_available_by_sid(conn, db: Optional[Session] = None) -> Dict[str, Any]:
    """{sid(str): 最早 fba_available>0 的 time},全量 PH 活跃店,缓存 6h。"""
    now = time.time()
    c = _FIRST_AVAIL_CACHE
    if c["data"] is not None and (now - c["ts"]) < _FIRST_AVAIL_TTL:
        return c["data"]
    p: Dict[str, Any] = {}
    ph = _in_clause(PH_REPORTING_GROUPS, p, "ph")
    rows = conn.execute(text(f"""
        SELECT s.sid
        FROM amz_shop_list s
        WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
          AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))
    """), p).mappings().all()
    data = _FIRST_AVAIL_SINGLE_FLIGHT.get_or_set(
        "ph_active", lambda: _load_first_available_cached([row["sid"] for row in rows], db)
    )
    c["data"] = data
    c["ts"] = now
    return data



_BI_PROFIT_CNY_SQL = """COALESCE(m.Gross_profit, 0) * CASE
    WHEN m.Currency IN ('RMB', 'CNY') THEN 1
    WHEN m.Currency = 'USD' THEN COALESCE(NULLIF(er.rate_to_cny, 0), 7.14)
    ELSE COALESCE(er.rate_to_cny, 0) END"""


def _assessment_roster_rows(conn, sid_filter):
    """复盘展示名单与考核计算共用名册；空权限不能回退全量。"""
    if sid_filter == []:
        return []
    params = {}
    ph = _in_clause(PH_REPORTING_GROUPS, params, "ph")
    scope = _sid_in_clause(sid_filter, params, "s.sid", "scope")
    clean = "TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), ''))"
    rows = conn.execute(text(f"""
        SELECT {clean} AS operator, s.Marketing_Team AS team, s.sid, s.Shop_Name AS shop_name
        FROM amz_shop_list s
        WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
          AND {clean} <> ''
          AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))
          AND {SCORECARD_SITE_SQL} {scope}
    """), params).mappings().all()
    return [r for r in rows if r['operator'] not in OPERATOR_SCORECARD_EXCLUDED_NAMES]


@router.get("/operator-scorecard/roster")
def operator_scorecard_roster(current_user: User = Depends(get_current_active_user),
                              db: Session = Depends(get_db)):
    with connect_with_retry(_get_engine()) as conn:
        scope = _resolve_scorecard_scope(current_user, db, conn)
        rows = _assessment_roster_rows(conn, scope)
    return {"operators": sorted({r['operator'] for r in rows})}


def _compute_operator_scorecard(sid_filter: Optional[List[str]], today: date,
                                exam_scores: Optional[Dict[str, Any]] = None,
                                db: Optional[Session] = None, *,
                                lightweight: bool = False,
                                data_as_of: Optional[date] = None) -> List[Dict[str, Any]]:
    if sid_filter == []:
        return []
    eng = _get_engine()
    site_sql = SCORECARD_SITE_SQL
    with connect_with_retry(eng) as conn:
        clean_merch = "TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), ''))"
        active_cond = "(s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))"

        
        roster_rows = _assessment_roster_rows(conn, sid_filter)
        operators: Dict[str, Dict[str, Any]] = {}
        sid_to_op: Dict[str, str] = {}
        sid_to_shop: Dict[str, str] = {}
        for r in roster_rows:
            op = r["operator"]
            if not op or op in OPERATOR_SCORECARD_EXCLUDED_NAMES:
                continue
            item = operators.setdefault(op, {"operator_name": op, "team_name": r["team"] or "", "shop_count": 0, "sites": set(), "shops": []})
            item["shop_count"] += 1
            if not item.get("team_name") and r["team"]:
                item["team_name"] = r["team"]
            site = _site_of(r.get("shop_name"))
            if site:
                item["sites"].add(site)
            if r.get("sid") is not None:
                sid = str(r["sid"])
                sid_to_op[sid] = op
                sid_to_shop[sid] = r.get("shop_name") or ""
                item["shops"].append({"sid": sid, "shop_name": r.get("shop_name") or "", "site": site})
        if not operators:
            return []

        
        id_rows = conn.execute(text("""
            SELECT SUBSTRING_INDEX(`姓名`, '|', 1) AS operator, `入职日期` AS hire_date, `直属上级` AS leader
            FROM user_ids
            WHERE `入职日期` IS NOT NULL
        """)).mappings().all()
        identity: Dict[str, Dict[str, Any]] = {}
        for r in id_rows:
            op = (r["operator"] or "").strip()
            if op and op not in identity:
                identity[op] = {"hire_date": r["hire_date"], "leader": r["leader"]}

        
        first_available: Dict[str, Any] = {}
        
        sid_time = (_load_first_available_cached(list(sid_to_op), db)
                    if lightweight else _first_available_by_sid(conn, db))
        for item in operators.values():
            for shop in item["shops"]:
                shop["first_available"] = sid_time.get(shop["sid"])
        for sid, op in sid_to_op.items():
            fa = sid_time.get(sid)
            first_available[op] = _merge_first_available_for_operator(
                first_available.get(op),
                op,
                sid_to_shop.get(sid, ""),
                fa,
            )

        
        score_data_as_of = data_as_of or _scorecard_data_as_of(conn, today)
        assessment_start, assessment_end, target_progress, assessment_basis = (
            _scorecard_assessment_window(today, score_data_as_of)
        )
        sales_30d_start = score_data_as_of - timedelta(days=29)
        metric_query_start = min(assessment_start, sales_30d_start)
        p4: Dict[str, Any] = {}
        ph4 = _in_clause(PH_REPORTING_GROUPS, p4, "ph")
        scope4 = _sid_in_clause(sid_filter, p4, "s.sid", "scope")
        p4["assessment_start"] = assessment_start
        p4["assessment_end"] = assessment_end
        p4["sales30start"] = sales_30d_start
        p4["qstart"] = metric_query_start
        p4["mend"] = score_data_as_of
        
        
        mtd_start = score_data_as_of.replace(day=1)
        p4["mtdstart"] = mtd_start
        p4["p7start"] = score_data_as_of - timedelta(days=6)
        p4["w4start"] = score_data_as_of - timedelta(days=27)
        p4["w3start"] = score_data_as_of - timedelta(days=20)
        p4["w2start"] = score_data_as_of - timedelta(days=13)
        p4["w1start"] = score_data_as_of - timedelta(days=6)
        mtd_elapsed_days = (score_data_as_of - mtd_start).days + 1
        _next_first = _next_month_first(mtd_start)
        mtd_month_days = (_next_first - mtd_start).days
        next_month_days = (_next_month_first(_next_first) - _next_first).days
        m_rows = conn.execute(text(f"""
            SELECT {clean_merch} AS operator, RIGHT(TRIM(s.Shop_Name), 2) AS site,
                   COALESCE(SUM(CASE WHEN m.datetime >= :assessment_start
                       AND m.datetime < DATE_ADD(:assessment_end, INTERVAL 1 DAY)
                       THEN CAST(NULLIF(m.volume, '') AS DECIMAL(18,4)) ELSE 0 END), 0) AS sales_qty,
                   COALESCE(SUM(CASE WHEN m.datetime >= :sales30start
                       THEN CAST(NULLIF(m.volume, '') AS DECIMAL(18,4)) ELSE 0 END), 0) AS sales_30d,
                   COALESCE(SUM(CASE WHEN m.datetime >= :assessment_start
                       AND m.datetime < DATE_ADD(:assessment_end, INTERVAL 1 DAY)
                       THEN {_BI_PROFIT_CNY_SQL} ELSE 0 END), 0) AS profit_cny,
                   COALESCE(SUM(CASE WHEN m.datetime >= :mtdstart
                       THEN {_BI_PROFIT_CNY_SQL} ELSE 0 END), 0) AS mtd_profit_cny,
                   COALESCE(SUM(CASE WHEN m.datetime >= :p7start
                       THEN {_BI_PROFIT_CNY_SQL} ELSE 0 END), 0) AS profit_7d_cny,
                   COALESCE(SUM(CASE WHEN m.datetime >= :w4start AND m.datetime < :w3start
                       THEN CAST(NULLIF(m.volume, '') AS DECIMAL(18,4)) ELSE 0 END), 0) AS sales_w4,
                   COALESCE(SUM(CASE WHEN m.datetime >= :w3start AND m.datetime < :w2start
                       THEN CAST(NULLIF(m.volume, '') AS DECIMAL(18,4)) ELSE 0 END), 0) AS sales_w3,
                   COALESCE(SUM(CASE WHEN m.datetime >= :w2start AND m.datetime < :w1start
                       THEN CAST(NULLIF(m.volume, '') AS DECIMAL(18,4)) ELSE 0 END), 0) AS sales_w2,
                   COALESCE(SUM(CASE WHEN m.datetime >= :w1start
                       THEN CAST(NULLIF(m.volume, '') AS DECIMAL(18,4)) ELSE 0 END), 0) AS sales_w1,
                   COALESCE(SUM(CASE WHEN m.datetime >= :w4start AND m.datetime < :w3start
                       THEN {_BI_PROFIT_CNY_SQL} ELSE 0 END), 0) AS profit_w4_cny,
                   COALESCE(SUM(CASE WHEN m.datetime >= :w3start AND m.datetime < :w2start
                       THEN {_BI_PROFIT_CNY_SQL} ELSE 0 END), 0) AS profit_w3_cny,
                   COALESCE(SUM(CASE WHEN m.datetime >= :w2start AND m.datetime < :w1start
                       THEN {_BI_PROFIT_CNY_SQL} ELSE 0 END), 0) AS profit_w2_cny,
                   COALESCE(SUM(CASE WHEN m.datetime >= :w1start
                       THEN {_BI_PROFIT_CNY_SQL} ELSE 0 END), 0) AS profit_w1_cny,
                   COALESCE(SUM(CASE WHEN m.datetime >= :assessment_start
                       AND m.datetime < DATE_ADD(:assessment_end, INTERVAL 1 DAY)
                       THEN COALESCE(m.amount, 0) * COALESCE(er.rate_to_cny, 1) ELSE 0 END), 0) AS revenue_cny
            FROM margin m
            JOIN amz_shop_list s ON s.sid = m.sid
            LEFT JOIN monthly_exchange_rate er
              ON er.currency_code = m.Currency
             AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
            WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph4})', 's.sid')}
              AND {active_cond}
              AND {site_sql}
              AND m.datetime >= :qstart
              AND m.datetime < DATE_ADD(:mend, INTERVAL 1 DAY)
              {scope4}
            GROUP BY {clean_merch}, site
        """), p4).mappings().all()
        metrics: Dict[str, Dict[str, float]] = {}
        site_metrics: Dict[str, Dict[str, Dict[str, float]]] = {}
        metric_keys = ("sales_qty", "sales_30d", "profit_cny", "revenue_cny", "mtd_profit_cny",
                       "profit_7d_cny", "profit_w4_cny", "profit_w3_cny", "profit_w2_cny",
                       "profit_w1_cny", "sales_w4", "sales_w3", "sales_w2", "sales_w1")
        raw_metrics: Dict[str, Dict[str, float]] = {}

        def format_metrics(values: Dict[str, float]) -> Dict[str, Any]:
            return {
                "sales_qty": values["sales_qty"],
                "sales_30d_daily": round(values["sales_30d"] / 30, 2),
                "profit_cny": round(values["profit_cny"], 2),
                "revenue_cny": round(values["revenue_cny"], 2),
                "mtd_profit_cny": round(values["mtd_profit_cny"], 2),
                "profit_7d_daily": round(values["profit_7d_cny"] / 7, 2),
                "profit_4w_weekly": [round(values[f"profit_w{i}_cny"], 2) for i in (4, 3, 2, 1)],
                "sales_4w_weekly": [values[f"sales_w{i}"] for i in (4, 3, 2, 1)],
            }

        for r in m_rows:
            op = r["operator"]
            if op:
                values = {key: _to_float(r[key]) for key in metric_keys}
                site_metrics.setdefault(op, {})[r["site"]] = format_metrics(values)
                total = raw_metrics.setdefault(op, {key: 0.0 for key in metric_keys})
                for key in metric_keys:
                    total[key] += values[key]
        metrics = {op: format_metrics(values) for op, values in raw_metrics.items()}

        
        density_end = today - timedelta(days=1)
        density_start = density_end - timedelta(days=6)
        p5: Dict[str, Any] = {"density_start": density_start, "density_end": density_end}
        ph5 = _in_clause(PH_REPORTING_GROUPS, p5, "ph")
        scope5 = _sid_in_clause(sid_filter, p5, "s.sid", "scope")
        density_rows = [] if lightweight else conn.execute(text(f"""
            SELECT {clean_merch} AS operator,
                   COUNT(DISTINCT CONCAT(CAST(ml.sid AS CHAR), '|', ml.asin)) AS mature_active_listing_count,
                   COALESCE(SUM(COALESCE(sa.sales_qty, 0)), 0) AS mature_sales_7d
            FROM (
                SELECT l.sid,
                       l.asin,
                       COALESCE(na.shelf_date, pg.shelf_date) AS shelf_date
                FROM listing l
                LEFT JOIN (
                    SELECT sid, asin, MIN(DATE(shelf_time)) AS shelf_date
                    FROM new_arrival_monitoring_history
                    WHERE asin IS NOT NULL AND asin <> '' AND shelf_time IS NOT NULL
                    GROUP BY sid, asin
                ) na ON CAST(na.sid AS UNSIGNED) = CAST(l.sid AS UNSIGNED)
                    AND CONVERT(na.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci =
                        CONVERT(l.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
                LEFT JOIN (
                    SELECT sid, asin, MIN(DATE(shelf_date)) AS shelf_date
                    FROM puhuo_listing_grade_snapshot
                    WHERE asin IS NOT NULL AND asin <> '' AND shelf_date IS NOT NULL
                    GROUP BY sid, asin
                ) pg ON CAST(pg.sid AS UNSIGNED) = CAST(l.sid AS UNSIGNED)
                    AND CONVERT(pg.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci =
                        CONVERT(l.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
                WHERE l.asin IS NOT NULL AND l.asin <> ''
                  AND CAST(COALESCE(NULLIF(l.afn_fulfillable_quantity, ''), '0') AS DECIMAL(18,4)) > 0
                GROUP BY l.sid, l.asin, na.shelf_date, pg.shelf_date
            ) ml
            JOIN amz_shop_list s ON CAST(s.sid AS UNSIGNED) = CAST(ml.sid AS UNSIGNED)
            LEFT JOIN (
                SELECT sa.sid,
                       sa.ASIN AS asin,
                       SUM(COALESCE(sa.Sales, 0)) AS sales_qty
                FROM sale_all sa
                WHERE sa.order_time >= :density_start
                  AND sa.order_time < DATE_ADD(:density_end, INTERVAL 1 DAY)
                GROUP BY sa.sid, sa.ASIN
            ) sa ON CAST(sa.sid AS UNSIGNED) = CAST(ml.sid AS UNSIGNED)
                AND CONVERT(sa.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci =
                    CONVERT(ml.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
            WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph5})', 's.sid')}
              AND {clean_merch} <> ''
              AND {active_cond}
              AND {site_sql}
              AND (s.Shop_Name IS NULL OR s.Shop_Name NOT LIKE 'BT%')
              AND ml.shelf_date IS NOT NULL
              AND DATEDIFF(:density_end, ml.shelf_date) >= 14
              {scope5}
            GROUP BY {clean_merch}
        """), p5).mappings().all()
        density_metrics: Dict[str, Dict[str, float]] = {}
        for r in density_rows:
            op = r["operator"]
            if not op:
                continue
            mature_count = int(_to_float(r["mature_active_listing_count"]))
            sales_7d = _to_float(r["mature_sales_7d"])
            density_metrics[op] = {
                "mature_active_listing_count": mature_count,
                "mature_sales_7d": round(sales_7d, 2),
                "mature_sales_density": round((sales_7d / 7 / mature_count * 100) if mature_count else 0, 2),
            }

        
        _usd = conn.execute(text("""
            SELECT r.rate_to_cny FROM monthly_exchange_rate r
            INNER JOIN (SELECT currency_code, MAX(year * 100 + month) AS ym
                        FROM monthly_exchange_rate GROUP BY currency_code) l
              ON r.currency_code = l.currency_code AND (r.year * 100 + r.month) = l.ym
            WHERE r.currency_code = 'USD'
        """)).mappings().first()
        usd_rate = _to_float(_usd["rate_to_cny"]) if _usd else 0.0

        exam_scores = exam_scores or {}
        out = []
        for op, item in operators.items():
            ident = identity.get(op, {})
            hire_d = _as_date(ident.get("hire_date"))
            hr_class = None
            if hire_d:
                months_hired = (today.year - hire_d.year) * 12 + (today.month - hire_d.month)
                hr_class = "转正" if months_hired >= 3 else "试用"
            fa_d = _as_date(first_available.get(op))

            
            sell_start = None
            if fa_d and hire_d:
                sell_start = max(fa_d, hire_d)
            elif fa_d:
                sell_start = fa_d
            month_age = assess_month = calc_start = None
            sold = False
            if sell_start:
                calc_start = _add_months(_next_month_first(sell_start), OPERATOR_MONTH_AGE_ADJUST.get(op, 0))  
                if today >= calc_start:
                    sold = True
                    raw_age = (today - calc_start).days / 30.44
                    month_age = round(raw_age, 1)
                    assess_month = _scorecard_assess_month(calc_start, today)

            override_month = OPERATOR_SCORECARD_MONTH_OVERRIDES.get(op)
            if override_month:
                sold = True
                assess_month = min(12, max(1, override_month +
                    (today.year - 2026) * 12 + today.month - 10))
                month_age = float(assess_month)

            evaluation_sold = False
            evaluation_assess_month = None
            if calc_start and assessment_end >= calc_start:
                evaluation_sold = True
                evaluation_assess_month = _scorecard_assess_month(calc_start, assessment_end)
            if override_month:
                evaluation_sold = True
                evaluation_assess_month = min(12, max(1, override_month +
                    (assessment_end.year - 2026) * 12 + assessment_end.month - 10))

            met = metrics.get(op, {"sales_qty": 0.0, "sales_30d_daily": 0.0, "profit_cny": 0.0,
                                   "revenue_cny": 0.0, "mtd_profit_cny": 0.0, "profit_7d_daily": 0.0,
                                   "profit_4w_weekly": []})
            density = density_metrics.get(op, {
                "mature_active_listing_count": 0,
                "mature_sales_7d": 0.0,
                "mature_sales_density": 0.0,
            })
            assessed_pack = _operator_target_pack(op, item["shops"], assessment_end, hire_d)
            current_pack = _operator_target_pack(op, item["shops"], today, hire_d)
            next_pack = _operator_target_pack(op, item["shops"], _next_month_first(today), hire_d)
            site_assessments = _operator_site_assessments(
                op, item["shops"], site_metrics.get(op, {}), assessment_end,
                today, score_data_as_of, hire_d,
            )
            judged = _operator_business_judgment(
                evaluation_assess_month,
                evaluation_sold,
                met["profit_cny"],
                met["sales_qty"],
                met["revenue_cny"],
                assessed_pack,
            )
            if assessed_pack["version"] == "2026-10":
                target = ((assessed_pack["minimum"], assessed_pack["cultivate"], assessed_pack["head"])
                          if assessed_pack["status"] == "ready" else None)
            else:
                target = OPERATOR_PROFIT_TARGETS.get(evaluation_assess_month) if (
                    evaluation_sold and evaluation_assess_month and evaluation_assess_month >= 2
                ) else None
            if assessed_pack["version"] == "2026-10" and not target:
                target_label = "待核"
            elif evaluation_sold and evaluation_assess_month == 1 and assessed_pack["version"] != "2026-10":
                target_label = "允许亏损"
            elif target:
                target_label = " / ".join(f"{value:,}" for value in target)
            else:
                target_label = "-"

            
            
            current_target = (current_pack.get("minimum") if current_pack["version"] == "2026-10"
                              else _minimum_profit_target(assess_month) if sold else None)
            forecast = _month_forecast(
                met["mtd_profit_cny"], mtd_elapsed_days, mtd_month_days, current_target,
            )
            next_target = (next_pack.get("minimum") if next_pack["version"] == "2026-10"
                           else _minimum_profit_target(assess_month + 1) if (sold and assess_month) else None)
            trend_ready = bool(sell_start and (score_data_as_of - sell_start).days >= 27)
            next_outlook = _next_month_outlook(
                next_target,
                next_month_days,
                met["mtd_profit_cny"] / mtd_elapsed_days if mtd_elapsed_days else 0.0,
            ) if next_target else None
            current_week_growth = _latest_week_profit_growth(
                met["profit_4w_weekly"] if trend_ready else None
            )
            next_growth_gap = None

            scored = _score_operator(evaluation_assess_month, evaluation_sold, met["profit_cny"], met["sales_qty"],
                                     target[0] if target else None, target[-1] if target else None,
                                     exam_scores.get(op), "亏损超标" in judged["label"],
                                     grace=(bool(sell_start) and not evaluation_sold),
                                     target_progress=target_progress,
                                     score_date=assessment_end)
            policy = _operator_policy_status(
                sold=evaluation_sold,
                grace=bool(sell_start) and not evaluation_sold,
                assess_month=evaluation_assess_month,
                profit=met["profit_cny"],
                profit_redline_broken="亏损超标" in judged["label"],
                target_progress=target_progress,
                new_target=assessed_pack,
            )
            if site_assessments:
                policy = _operator_split_site_policy(site_assessments)
            split_verdicts = [s["current"]["verdict"] for s in site_assessments]
            split_verdict = next((value for value in ("基本无望", "需大幅提速", "冲刺可达", "已达标")
                                  if value in split_verdicts), None)
            split_next_risk = any(s["next"]["at_risk"] for s in site_assessments)
            split_next_status = ("risk" if split_next_risk else
                                 "watch" if any(s["next"]["outlook_status"] == "watch"
                                                for s in site_assessments) else
                                 "reachable" if site_assessments else None)
            settled_label = (nearest_label(met["profit_cny"], target, allow_head=assessed_pack["allow_head"])
                             if target and not site_assessments else None)

            out.append({
                "operator_name": op,
                "assessment_configured": True,
                "team_name": item["team_name"],
                "sites": sorted(item["sites"]),
                "shop_names": sorted({shop["shop_name"] for shop in item["shops"] if shop.get("shop_name")}),
                "leader": (
                    "数字化" if item["team_name"] == "数字化"
                    else (ident.get("leader") or "").split("(")[0].strip() or None
                ),
                "hire_date": _fmt_date(hire_d) if hire_d else None,
                "hr_class": hr_class,
                "first_available": _fmt_date(fa_d) if fa_d else None,
                "sell_start": _fmt_date(sell_start) if sell_start else None,
                "calc_start": _fmt_date(calc_start) if calc_start else None,
                "month_age": month_age,
                "assess_month": assess_month,
                "evaluation_assess_month": evaluation_assess_month,
                "sold": sold,
                "shop_count": item["shop_count"],
                "site_assessments": site_assessments,
                "sales_qty": met["sales_qty"],
                "sales_30d_daily": met["sales_30d_daily"],
                "mature_active_listing_count": density["mature_active_listing_count"],
                "mature_sales_7d": density["mature_sales_7d"],
                "mature_sales_density": density["mature_sales_density"],
                "profit_cny": met["profit_cny"],
                "revenue_cny": met["revenue_cny"],
                "revenue_usd": round(met["revenue_cny"] / usd_rate, 2) if usd_rate else None,
                "target_low": target[0] if target and not site_assessments else None,
                "target_high": target[-1] if target and not site_assessments else None,
                "target_cultivate": target[1] if target and len(target) == 3 and not site_assessments else None,
                "target_standard": assessed_pack["version"],
                "target_status": assessed_pack["status"],
                "target_reason": assessed_pack.get("reason"),
                "target_shops": assessed_pack.get("shops", []),
                "performance_label": settled_label,
                
                "mtd_profit_cny": met["mtd_profit_cny"],
                "profit_7d_daily": met["profit_7d_daily"],
                "current_target_low": current_target if not site_assessments else None,
                "current_target_cultivate": current_pack.get("cultivate") if not site_assessments else None,
                "current_target_head": current_pack.get("head") if not site_assessments else None,
                "current_target_status": current_pack["status"],
                "current_target_reason": current_pack.get("reason"),
                "current_target_shops": current_pack.get("shops", []),
                "current_forecast_label": (nearest_label(
                    forecast["expected"],
                    (current_pack["minimum"], current_pack["cultivate"], current_pack["head"]),
                    allow_head=current_pack["allow_head"],
                ) if current_pack.get("status") == "ready" and not site_assessments else None),
                "forecast_floor": round(forecast["floor"], 2),
                "forecast_expected": round(forecast["expected"], 2),
                "forecast_required_daily": (
                    round(forecast["required_daily"], 2)
                    if forecast["required_daily"] is not None else None
                ),
                "forecast_verdict": split_verdict if site_assessments else forecast["verdict"],
                
                "next_assess_month": (min(assess_month + 1, 12) if next_pack["version"] == "2026-10"
                                      else assess_month + 1) if (sold and assess_month) else (
                    next_pack["shops"][0]["assess_month"]
                    if next_pack.get("status") == "ready" and next_pack.get("shops") else None
                ),
                "next_target_low": next_target if not site_assessments else None,
                "next_target_status": next_pack["status"],
                "next_target_cultivate": next_pack.get("cultivate") if not site_assessments else None,
                "next_target_head": next_pack.get("head") if not site_assessments else None,
                "next_target_shops": next_pack.get("shops", []),
                "next_forecast_label": (nearest_label(
                    next_outlook["projected_profit"],
                    (next_pack["minimum"], next_pack["cultivate"], next_pack["head"]),
                    allow_head=next_pack["allow_head"],
                ) if next_outlook and next_pack.get("status") == "ready" and not site_assessments else None),
                "next_required_daily": round(next_outlook["required_daily"], 2) if next_outlook else None,
                "next_pace_lift": (
                    round(next_outlook["pace_lift"], 4)
                    if next_outlook and next_outlook["pace_lift"] is not None else None
                ),
                "next_at_risk": split_next_risk if site_assessments else next_outlook["at_risk"] if next_outlook else None,
                "next_outlook_status": split_next_status if site_assessments else next_outlook["status"] if next_outlook else None,
                "next_projected_profit": round(next_outlook["projected_profit"], 2) if next_outlook and not site_assessments else None,
                "next_projection_method": next_outlook["projection_method"] if next_outlook else None,
                "current_week_growth": round(current_week_growth, 4) if current_week_growth is not None else None,
                "next_growth_gap": round(next_growth_gap, 4) if next_growth_gap is not None else None,
                "target_label": "分站核算" if site_assessments else target_label,
                "progress_target_low": round(
                    max(0, target[0]) * target_progress, 2
                ) if target and not site_assessments else None,
                "score_target_progress": round(target_progress, 4),
                "score_data_as_of": _fmt_date(score_data_as_of),
                "assessment_start": _fmt_date(assessment_start),
                "assessment_end": _fmt_date(assessment_end),
                "assessment_basis": assessment_basis,
                "judgment": "分站核算" if site_assessments else judged["label"],
                "judgment_tone": judged["tone"],
                "exam_score": exam_scores.get(op),
            "profit_score": scored["profit_score"] if not site_assessments else None,
            "volume_score": scored["volume_score"] if not site_assessments else None,
            "exam_pts": scored["exam_pts"] if not site_assessments else None,
            "total_score": scored["total_score"] if not site_assessments else None,
            "tier": scored["tier"] if not site_assessments else None,
            "tier_tone": scored["tier_tone"] if not site_assessments else None,
                **policy,
            })

        out.sort(key=lambda x: (x["sold"], _to_float(x["profit_cny"])), reverse=True)
        return out


@router.get("/operator-scorecard")
@cached_endpoint(ttl=600, shared=True, version="assessment-de-fr-20261028-zyl-au-ph")
def operator_scorecard(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    from resilience import guard, BulkheadFull, CircuitOpen
    today = date.today()
    eng = _get_engine()
    
    
    
    try:
        with guard("operator_scorecard", bulkhead_limit=2, cb_threshold=3, cb_reset=30.0):
            with connect_with_retry(eng) as conn:
                sid_filter = _resolve_scorecard_scope(current_user, db, conn)  
            exam_scores = _fetch_exam_total_scores(db)
            exam_histories = _fetch_exam_score_histories(db)
            operators = _compute_operator_scorecard(sid_filter, today, exam_scores, db)
            _apply_exam_policy(operators, exam_histories)
            _apply_elimination_redlines(operators, today, db)
            _attach_last_week_density(operators, today)
            _attach_fund_timeline(operators, today, db)
    except BulkheadFull:
        raise HTTPException(503, "考核看板正在计算,请稍后重试", headers={"Retry-After": "5"})
    except CircuitOpen as exc:
        raise HTTPException(503, "业务库暂时繁忙,请稍后重试",
                            headers={"Retry-After": str(int(exc.retry_after) + 1)})
    return {"operators": operators, "as_of": _fmt_date(today), "generated_at": _fmt_dt(datetime.now())}


@router.get("/operator-scorecard/startup-baseline")
def operator_startup_baseline(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Deferred historical evidence; never blocks initial scorecard rendering."""
    from mwkj2_api.operator_startup_baseline import attach_startup_baselines
    scorecard = operator_scorecard(current_user=current_user, db=db)
    operators = [dict(row) for row in scorecard["operators"]
                 if row.get("assessment_configured") is not False]
    if not operators:
        return {"operators": []}
    with connect_with_retry(_get_engine()) as conn:
        sid_filter = _resolve_scorecard_scope(current_user, db, conn)
        if sid_filter == []:
            return {"operators": []}
        params = {}
        scope = _sid_in_clause(sid_filter, params, "s.sid", "baseline_scope")
        teams = _in_clause(PH_REPORTING_GROUPS, params, "baseline_team")
        roster = conn.execute(text(f"""
            SELECT s.sid, TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) AS operator
            FROM amz_shop_list s
            WHERE {reporting_filter('ph', f's.Marketing_Team IN ({teams})', 's.sid')}
              AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常')) {scope}
        """), params).mappings().all()
        sid_to_op = {str(row["sid"]): row["operator"] for row in roster if row["sid"] is not None}
        visible_names = set(sid_to_op.values())
        operators = [row for row in operators if row["operator_name"] in visible_names]
        if not operators:
            return {"operators": []}
        as_of = min(date.fromisoformat(row["score_data_as_of"]) for row in operators)
        attach_startup_baselines(conn, operators, sid_to_op, as_of)
    return {"operators": [{"operator_name": row["operator_name"], "startup_baseline": row["startup_baseline"]}
                          for row in operators]}


class PuhuoConversationActionCreate(BaseModel):
    operator_name: str = Field(..., min_length=1, max_length=80)
    action_text: str = Field(..., min_length=1, max_length=2000)


def _conversation_action_writable_names(current_user: User, db: Session) -> Optional[List[str]]:
    if is_admin(current_user):
        return None
    names: List[str] = []
    for name in get_member_full_names_under_user_as_head(current_user, db) or []:
        clean = str(name or "").strip()
        if clean and clean not in names:
            names.append(clean)
    return names


def _conversation_action_dict(row: Dict[str, Any]) -> Dict[str, Any]:
    created_at = row.get("created_at")
    return {
        "id": int(row["id"]),
        "operator_name": str(row["operator_name"]),
        "action_text": str(row["action_text"]),
        "created_by_name": str(row["created_by_name"]),
        "created_at": _fmt_dt(created_at) if isinstance(created_at, datetime) else str(created_at or ""),
    }


@router.get("/puhuo-watchlist/conversation-actions")
def list_puhuo_conversation_actions(
    operator_names: List[str] = Query(default=[]),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    requested: List[str] = []
    for name in operator_names:
        clean = str(name or "").strip()
        if clean and clean not in requested:
            requested.append(clean)

    readable = _resolve_restock_operator_scope(current_user, db)
    if readable is not None:
        readable_set = set(readable)
        requested = [name for name in requested if name in readable_set]

    writable = _conversation_action_writable_names(current_user, db)
    writable_set = set(requested if writable is None else writable)
    if not requested:
        return {"actions": {}, "writable_operators": []}

    params: Dict[str, Any] = {}
    names_sql = _in_clause(requested, params, "conversation_operator")
    rows = db.execute(text(f"""
        SELECT id, operator_name, action_text, created_by_name, created_at
        FROM (
            SELECT id, operator_name, action_text, created_by_name, created_at,
                   ROW_NUMBER() OVER (
                       PARTITION BY operator_name
                       ORDER BY created_at DESC, id DESC
                   ) AS row_num
            FROM puhuo_conversation_actions
            WHERE operator_name IN ({names_sql})
        ) ranked
        WHERE row_num <= 5
        ORDER BY operator_name, created_at DESC, id DESC
    """), params).mappings().all()
    actions: Dict[str, List[Dict[str, Any]]] = {name: [] for name in requested}
    for row in rows:
        actions.setdefault(str(row["operator_name"]), []).append(_conversation_action_dict(row))
    return {
        "actions": actions,
        "writable_operators": [name for name in requested if name in writable_set],
    }


@router.post("/puhuo-watchlist/conversation-actions")
def create_puhuo_conversation_action(
    payload: PuhuoConversationActionCreate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    operator_name = payload.operator_name.strip()
    action_text = payload.action_text.strip()
    if not operator_name or not action_text:
        raise HTTPException(422, "运营姓名和谈话后操作不能为空")

    writable = _conversation_action_writable_names(current_user, db)
    if writable is not None and operator_name not in set(writable):
        raise HTTPException(403, "只能记录本人负责范围内运营的谈话后操作")

    author_name = str(current_user.full_name or current_user.username or "").strip()
    if not author_name:
        raise HTTPException(400, "当前账号缺少姓名，无法记录填写人")
    insert_sql = """
        INSERT INTO puhuo_conversation_actions
            (operator_name, action_text, created_by_user_id, created_by_name)
        VALUES
            (:operator_name, :action_text, :created_by_user_id, :created_by_name)
    """
    params = {
        "operator_name": operator_name,
        "action_text": action_text,
        "created_by_user_id": int(current_user.id),
        "created_by_name": author_name,
    }
    if db.get_bind().dialect.name == "postgresql":
        inserted_id = db.execute(text(f"{insert_sql} RETURNING id"), params).scalar_one()
    else:
        result = db.execute(text(insert_sql), params)
        inserted_id = result.lastrowid
    db.commit()
    row = db.execute(text("""
        SELECT id, operator_name, action_text, created_by_name, created_at
        FROM puhuo_conversation_actions
        WHERE id = :id
    """), {"id": inserted_id}).mappings().one()
    return _conversation_action_dict(row)


def _combined_policy(o: Dict[str, Any], fund: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    status = str(o.get("policy_status") or "—")
    tone = str(o.get("policy_tone") or "muted")
    action = str(o.get("policy_action") or "观察")
    completion = o.get("profit_completion_rate")
    occ = None
    limit = None
    if fund:
        occ = fund.get("adjusted_net_amount")
        occ = fund.get("net_amount") if occ is None else occ
        limit = fund.get("recommended_limit") or 180000
    rate = None if occ is None else (float(occ) / float(limit) if float(limit) > 0 else (float("inf") if float(occ) > 0 else 0))
    if rate is not None and rate >= 1 and status != "淘汰":
        started = o.get("fund_over_limit_since")
        elapsed = max(1, _to_int(o.get("fund_over_limit_days")) or 1) if started else None
        if completion is not None and float(completion) >= 1.5:
            remaining = None if elapsed is None else max(15 - elapsed + 1, 0)
            if remaining is None:
                status, tone, action = "资金宽限·待起算", "warn", "尚无资金日快照；从首个有效快照日起计15天，不追溯伪造日期"
            elif remaining > 0:
                status, tone, action = "资金宽限", "warn", f"利润达成≥150%；本轮自{started}起，剩{remaining}天释放至95%以下"
            else:
                status, tone, action = "宽限到期", "bad", f"15天宽限已到期（始于{started}）；停止采购并立即释放至95%以下"
        else:
            status, tone = "资金超额", "bad"
            remaining = None if elapsed is None else max(30 - elapsed + 1, 0)
            action = ("停止采购；尚无资金日快照，从首个有效快照日起计30天" if remaining is None
                      else f"停止采购；本轮自{started}起，剩{remaining}天释放至95%以下" if remaining > 0
                      else f"30天释放期已到期（始于{started}）；立即处理")
    return {"status": status, "tone": tone, "action": action}


_CARD_SCORECARD_CACHE = TTLCache(ttl=600, max_entries=128)


def _assessment_operator_sids(conn, allowed, operator):
    """在授权范围内复用考核名册，避免无效店铺误触发历史快照不一致。"""
    rows = _assessment_roster_rows(conn, allowed)
    return sorted({str(r['sid']) for r in rows if r['operator'] == operator.strip()})


def _selected_assessment_period(conn, start_date, end_date):
    from mwkj2_api.assessment_period import assessment_period
    period = assessment_period(start_date, end_date, date.today())
    if period is None:
        return date.today(), _scorecard_data_as_of(conn, date.today()), None
    latest = _as_date(_latest_margin_date(conn))
    if latest is None or latest < period['start']:
        raise HTTPException(503, '所选月份利润数据尚未就绪，请稍后刷新')
    as_of = min(period['cutoff'], latest)
    return period['cutoff'], as_of, {
        'month': period['month'], 'start': period['start'].isoformat(),
        'end': as_of.isoformat(), 'historical': period['historical'],
        'review': period['review'],
    }


@router.get("/puhuo-assessment-card")
@with_formal_targets
@cached_endpoint(ttl=600, shared=True, version="assessment-roster-scope-20261104")
def puhuo_assessment_card(
    operator: str = Query(..., min_length=1, max_length=100),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
):
    """单人首屏：利润、目标、六周趋势；广告/同批/资金和12周明细不在首屏计算。"""
    today = date.today()
    with connect_with_retry(_get_engine()) as conn:
        allowed = _resolve_scorecard_scope(current_user, db, conn)
        today, as_of, period = _selected_assessment_period(conn, start_date, end_date)
        sids = _assessment_operator_sids(conn, allowed, operator)
    empty = {"as_of": _fmt_date(as_of), "period": period, "operator": None, "watch": None,
             "latest_week_start": _fmt_date(_natural_week_starts(as_of)[-1]),
             "params": WEEKLY_TREND_PARAMS, "company_summary": None,
             "restatement_note": "利润为当前口径，成本结算可能回溯调整历史周；正式整改/淘汰判定以主管确认为准。"}
    if not sids:
        return empty

    def compute():
        rows = _compute_operator_scorecard(sids, today, None, db, lightweight=True, data_as_of=as_of)
        return rows

    operators = _CARD_SCORECARD_CACHE.get_or_set((today.isoformat(), as_of.isoformat(), operator.strip(), tuple(sids)), compute)
    if not operators:
        return empty
    with connect_with_retry(_get_engine()) as conn:
        params = {"week_end": as_of, "week_start": as_of - timedelta(days=41)}
        scope = _sid_in_clause(sids, params, 'm.sid', 'card_sid')
        weekly = [dict(r) for r in conn.execute(text(f"""
            SELECT TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) AS operator_name,
                   FLOOR(DATEDIFF(:week_end, DATE(m.datetime)) / 7) AS week_index,
                   COALESCE(SUM({_BI_PROFIT_CNY_SQL}), 0) AS profit_cny,
                   COALESCE(SUM(CAST(NULLIF(m.volume, '') AS DECIMAL(18,4))), 0) AS sales_qty
            FROM margin m JOIN amz_shop_list s ON s.sid = m.sid
            LEFT JOIN monthly_exchange_rate er ON er.currency_code = m.Currency
              AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
            WHERE m.datetime >= :week_start AND m.datetime < DATE_ADD(:week_end, INTERVAL 1 DAY)
              {scope}
            GROUP BY operator_name, week_index
        """), params).mappings().all()]
    row = next((r for r in _build_watchlist(operators, weekly, as_of) if r['operator_name'] == operator.strip()), None)
    if row is None:
        return empty
    
    row['cohort'] = None
    row['watch'] = {"level": "pending", "reasons": []}
    row['talking_point'] = None
    if period and period['historical']:
        from mwkj2_api.assessment_period import historical_absolute
        try:
            with db.begin_nested():
                frozen = db.execute(text("""
                    SELECT target_status, target_low, target_cultivate, target_head,
                           shop_targets_json, finalized
                    FROM puhuo_operator_profit_target_monthly
                    WHERE year = :year AND month = :month AND operator_name = :operator
                """), {'year': today.year, 'month': today.month, 'operator': operator.strip()}).mappings().first()
        except SQLAlchemyError:
            logger.warning('event=assessment.historical_target_unavailable')
            frozen = None
        row['absolute'] = historical_absolute(row['absolute'], frozen, sids, as_of, period['month'])
    if period and period['review']:
        row['operations'] = {}
        if not period['historical']:
            row['absolute']['verdict'] = '月内累计，未结算'
        row['governance'] = {'code': 'normal', 'label': '历史复盘，非当前风险', 'tone': 'neutral'}
    op = next(o for o in operators if o['operator_name'] == row['operator_name'])
    if period and period['historical']:
        ages = {s.get('assess_month') for s in row['absolute']['target_shops']}
        row['assess_month'] = next(iter(ages)) if len(ages) == 1 else None
    return {**empty, "watch": row, "operator": {
        "operator_name": row['operator_name'], "team": row['team'], "leader": row['leader'],
        "assess_month": row['assess_month'], "sell_start": op.get('sell_start'),
        "last_month_profit": op.get('profit_cny'), "forecast_expected": op.get('forecast_expected'),
        "governance": row['governance'], "weeks": [],
    }}


@router.get("/puhuo-weekly-profit-verification")
def puhuo_weekly_profit_verification(
    operator: Optional[str] = Query(None, min_length=1, max_length=100),
    person: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """负责人周治理专用：读取每日快照，不读margin、不实时请求领星。"""
    with connect_with_retry(_get_engine()) as conn:
        allowed = _resolve_scorecard_scope(current_user, db, conn)
        params = {'operator': (operator or '').strip(), 'person': (person or '').strip()}
        scope = _sid_in_clause(allowed, params, 's.sid', 'verify_acl')
        ph = _in_clause(PH_REPORTING_GROUPS, params, 'verify_ph')
        roster = [dict(r) for r in conn.execute(text(f"""
            SELECT DISTINCT s.sid, s.Marketing_Team AS team,
                   TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) AS operator_name
            FROM amz_shop_list s
            WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')} AND {SCORECARD_SITE_SQL}
              AND TRIM(COALESCE(s.Merchandising,'')) <> ''
              AND (:operator = '' OR TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) = :operator)
              AND (:person = '' OR :person = 'all' OR TRIM(s.person_in_charge) = :person)
              AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))
              {scope}
        """), params).mappings().all()]
    if operator and not roster:
        raise HTTPException(404, '运营不在当前可见范围')
    try:
        from mwkj2_api.weekly_profit_verification import read_governance_snapshot
        return read_governance_snapshot(db, roster, datetime.now(ZoneInfo('Asia/Shanghai')))
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, '每日利润快照暂不可读，请确认迁移及每日更新任务已完成')


@router.get("/puhuo-watchlist")
@with_formal_targets
@cached_endpoint(ttl=600, shared=True, version="assessment-recent-daily-20261104")
def puhuo_watchlist(
    person: Optional[str] = None,
    include_policy: bool = True,
    operator: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
):
    """铺货预警队列。person 传负责人姓名时只返回其下属;不传返回范围内全部。"""
    if operator:
        
        result = puhuo_watchlist(person=person, include_policy=include_policy, operator=None,
                                current_user=current_user, db=db, start_date=start_date, end_date=end_date)
        return {**result, "operators": [r for r in result['operators'] if r['operator_name'] == operator.strip()]}
    today = date.today()
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_scorecard_scope(current_user, db, conn)
        today, as_of, period = _selected_assessment_period(conn, start_date, end_date)
        if period and period['review']:
            raise HTTPException(422, '历史复盘不使用当前库存、同批及治理分析，请查看月度考核卡片')
    operators = (_compute_operator_scorecard(sid_filter, today, _fetch_exam_total_scores(db), db)
                 if include_policy else list(_cached_watch_scorecard(sid_filter, today, db)))
    with connect_with_retry(eng) as conn:
        ad_metrics: Dict[str, Dict[str, Any]] = {}
        try:
            params: Dict[str, Any] = {
                "week_start": as_of - timedelta(days=41),
                "week_end": as_of,
                "ad_start": as_of - timedelta(days=6),
                "ad_end": as_of,
            }
            ph = _in_clause(PH_REPORTING_GROUPS, params, "watch_ph")
            scope = _sid_in_clause(sid_filter, params, "s.sid", "watch_scope")
            watch_site_sql = SCORECARD_SITE_SQL
            weekly_profit = [dict(r) for r in conn.execute(text(f"""
                SELECT
                    TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) AS operator_name,
                    FLOOR(DATEDIFF(:week_end, DATE(m.datetime)) / 7) AS week_index,
                    COALESCE(SUM({_BI_PROFIT_CNY_SQL}), 0) AS profit_cny,
                    COALESCE(SUM(CAST(NULLIF(m.volume, '') AS DECIMAL(18, 4))), 0) AS sales_qty
                FROM margin m
                JOIN amz_shop_list s ON s.sid = m.sid
                LEFT JOIN monthly_exchange_rate er
                  ON er.currency_code = m.Currency
                 AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
                WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
                  AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))
                  AND {watch_site_sql}
                  AND m.datetime >= :week_start
                  AND m.datetime < DATE_ADD(:week_end, INTERVAL 1 DAY)
                  AND TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) <> ''
                  {scope}
                GROUP BY operator_name, week_index
            """), params).mappings().all()]
        except Exception:
            logger.warning("watchlist weekly profit fetch failed, degrading to no trend", exc_info=True)
            weekly_profit = []

        try:
            ad_metrics = {
                str(r["operator_name"]): dict(r)
                for r in conn.execute(text(f"""
                    SELECT
                        TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) AS operator_name,
                        COUNT(DISTINCT CASE
                            WHEN COALESCE(d.impressions, 0) > 0 THEN CONCAT(
                                d.shop_name, '|',
                                COALESCE(NULLIF(TRIM(d.asin_info), ''), NULLIF(TRIM(d.sku), ''))
                            )
                        END) AS ad_active_listing_count,
                        COALESCE(SUM(d.cost * COALESCE(er.rate_to_usd, 1)), 0) AS ad_cost_usd,
                        COALESCE(SUM(d.sales * COALESCE(er.rate_to_usd, 1)), 0) AS ad_sales_usd,
                        COALESCE(SUM(d.orders), 0) AS ad_orders
                    FROM sp_report_daily d
                    JOIN amz_shop_list s ON s.Shop_Name = d.shop_name COLLATE utf8mb4_general_ci
                    LEFT JOIN monthly_exchange_rate er
                      ON er.currency_code = COALESCE(NULLIF(TRIM(s.Currency), ''), 'USD')
                     AND er.year = YEAR(d.report_date)
                     AND er.month = MONTH(d.report_date)
                    WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
                      AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))
                      AND {watch_site_sql}
                      AND d.entity_level = '商品广告'
                      AND d.report_date >= :ad_start
                      AND d.report_date <= :ad_end
                      AND TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) <> ''
                      {scope}
                    GROUP BY operator_name
                """), params).mappings().all()
            }
        except Exception:
            logger.warning("watchlist ad metrics fetch failed, degrading to no ad comparison", exc_info=True)
            ad_metrics = {}

    if sid_filter is None or dashboard_shops.get() is not None:
        cohort_ops, visible = None, None  
    else:
        cohort_ops = _full_scorecard_for_cohort(today, db)
        visible = {o["operator_name"] for o in operators}
    rows = _build_watchlist(operators, weekly_profit, as_of, ad_metrics,
                            cohort_operators=cohort_ops, visible_names=visible)
    
    fund_by_name: Dict[str, Dict[str, Any]] = {}
    if include_policy:
        try:
            from mwkj2_api import index_bi_router
            fund_rows = index_bi_router.fund_occupation.__wrapped__(
                group_type="ph", current_user=current_user, db=db)
            fund_by_name = {str(f.get("operator_name") or f.get("name") or ""): f
                            for f in (fund_rows or [])}
        except Exception:
            logger.warning("watchlist fund fetch failed; policy falls back to profit line",
                           exc_info=True)
        _attach_fund_timeline(operators, today, db)  
        policy_src = {o["operator_name"]: o for o in operators}
        for r in rows:
            if r["absolute"].get("assessment_configured") is False:
                r["policy"] = None
                continue
            r["policy"] = _combined_policy(policy_src.get(r["operator_name"], {}),
                                           fund_by_name.get(r["operator_name"]))
    wanted = (person or "").strip()
    if wanted and wanted.lower() != "all":
        rows = [r for r in rows if r.get("leader") == wanted]
    return {
        "as_of": _fmt_date(as_of),
        "person": wanted or None,
        "operators": rows,
    }







WEEKLY_TREND_WEEKS = 12
WEEKLY_TREND_PARAMS = {
    "effective_decline_pct": 2, "observe_weeks": 4, "relax_profit_cny": 100000,
    "remediation_trigger": 3, "weeks": WEEKLY_TREND_WEEKS,
}
_GOVERNANCE_SEVERITY = {"elimination": 0, "remediation_2": 1, "remediation_1": 2,
                        "warning": 3, "normal": 4, "observe": 5, "relaxed": 6}


def _natural_week_starts(as_of: date, weeks: int = WEEKLY_TREND_WEEKS) -> List[date]:
    """最近 N 个已结束的自然周(周一为标签,升序);as_of 所在周未过完不计入。"""
    last_monday = as_of - timedelta(days=as_of.weekday())
    if as_of < last_monday + timedelta(days=6):
        last_monday -= timedelta(days=7)
    return [last_monday - timedelta(days=7 * i) for i in range(weeks - 1, -1, -1)]


def _natural_week_series(rows_by_week: Dict[str, Dict[str, float]],
                         week_starts: List[date]) -> List[Dict[str, Any]]:
    """把按周聚合的利润/单量摆进连续自然周序列,标注环比与有效下降(≥2%)。"""
    out: List[Dict[str, Any]] = []
    prev: Optional[Dict[str, Any]] = None
    for ws in week_starts:
        we = ws + timedelta(days=6)
        values = rows_by_week.get(_fmt_date(ws))
        entry: Dict[str, Any] = {
            "week_start": _fmt_date(ws), "week_end": _fmt_date(we),
            "period": f"{ws:%m-%d}~{we:%m-%d}",
            "has_data": values is not None,
            "profit": round(_to_float((values or {}).get("profit")), 2),
            "sales": round(_to_float((values or {}).get("sales")), 2),
            "revenue": round(_to_float((values or {}).get("revenue")), 2),
            "revenue_usd": round(_to_float((values or {}).get("revenue_usd")), 2),
            "active_asins": _to_int((values or {}).get("active_asins")),
            "active_days": _to_int((values or {}).get("active_days")),
        }
        for field in ("profit", "sales"):
            change = None
            if prev is not None and prev["has_data"] and entry["has_data"]:
                change = _weekly_change(prev[field], entry[field])
            entry[f"{field}_change"] = change
            entry[f"{field}_effective_decline"] = bool(change is not None and change <= -0.02)
        out.append(entry)
        prev = entry
    return out


def _weekly_trend_operator_rows(sid_filter, today, db, as_of, week_starts, operators=None):
    """按范围构建周趋势行(考核字段 + 自然周序列 + 治理状态)。"""
    eng = _get_engine()
    
    if operators is None:
        operators = (_full_scorecard_for_cohort(today, db) if sid_filter is None
                     else _compute_operator_scorecard(sid_filter, today, None, db))
    range_start, range_end = week_starts[0], min(week_starts[-1] + timedelta(days=7), as_of + timedelta(days=1))

    weekly_rows: List[Dict[str, Any]] = []
    if operators:
        with connect_with_retry(eng) as conn:
            params: Dict[str, Any] = {"range_start": range_start, "range_end": range_end}
            ph = _in_clause(PH_REPORTING_GROUPS, params, "wt_ph")
            scope = _sid_in_clause(sid_filter, params, "s.sid", "wt_scope")
            try:
                weekly_rows = [dict(r) for r in conn.execute(text(f"""
                    SELECT
                        TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) AS operator_name,
                        DATE_SUB(DATE(m.datetime), INTERVAL WEEKDAY(m.datetime) DAY) AS week_start,
                        COALESCE(SUM(COALESCE(m.Gross_profit, 0) * COALESCE(er.rate_to_cny, 1)), 0) AS profit_cny,
                        COALESCE(SUM(CAST(NULLIF(m.volume, '') AS DECIMAL(18, 4))), 0) AS sales_qty,
                        COALESCE(SUM(COALESCE(m.amount, 0) * COALESCE(er.rate_to_cny, 1)), 0) AS revenue_cny,
                        COALESCE(SUM(COALESCE(m.amount, 0) * COALESCE(er.rate_to_usd, 1)), 0) AS revenue_usd,
                        COUNT(DISTINCT NULLIF(m.ASIN, '')) AS active_asins,
                        COUNT(DISTINCT DATE(m.datetime)) AS active_days
                    FROM margin m
                    JOIN amz_shop_list s ON s.sid = m.sid
                    LEFT JOIN monthly_exchange_rate er ON er.currency_code = m.Currency
                      AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
                    WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
                      AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))
                      AND {SCORECARD_SITE_SQL}
                      AND m.datetime >= :range_start
                      AND m.datetime < :range_end
                      AND TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), '')) <> ''
                      {scope}
                    GROUP BY operator_name, week_start
                """), params).mappings().all()]
            except Exception:
                logger.warning("weekly trend natural-week fetch failed", exc_info=True)
                weekly_rows = []

    by_op: Dict[str, Dict[str, Dict[str, float]]] = {}
    for r in weekly_rows:
        ws = r.get("week_start")
        ws_key = _fmt_date(ws) if isinstance(ws, date) else str(ws)
        by_op.setdefault(str(r.get("operator_name")), {})[ws_key] = {
            "profit": _to_float(r.get("profit_cny")),
            "sales": _to_float(r.get("sales_qty")),
            "revenue": _to_float(r.get("revenue_cny")),
            "revenue_usd": _to_float(r.get("revenue_usd")),
            "active_asins": _to_int(r.get("active_asins")),
            "active_days": _to_int(r.get("active_days")),
        }

    rows: List[Dict[str, Any]] = []
    for o in operators:
        name = o["operator_name"]
        series = _natural_week_series(by_op.get(name, {}), week_starts)
        governance = _weekly_governance_status(
            series, o.get("sell_start"), as_of,
            o.get("profit_cny"), o.get("forecast_expected"),
        )
        rows.append({
            "operator_name": name,
            "team": o.get("team_name") or o.get("team"),
            "leader": _resolve_operator_leader(name, o.get("leader")),
            "assess_month": o.get("assess_month"),
            "sell_start": o.get("sell_start"),
            "last_month_profit": o.get("profit_cny"),
            "forecast_expected": o.get("forecast_expected"),
            "governance": governance,
            "weeks": series,
        })
    rows.sort(key=lambda r: (_GOVERNANCE_SEVERITY.get(r["governance"]["code"], 9),
                             r["operator_name"]))
    return rows




_FULL_SCORECARD_CACHE = TTLCache(ttl=600, max_entries=2)


def _full_scorecard_for_cohort(today: date, db) -> List[Dict[str, Any]]:
    return _FULL_SCORECARD_CACHE.get_or_set(
        today.isoformat(), lambda: _compute_operator_scorecard(None, today, None, db))


_WATCH_SCORECARD_CACHE = TTLCache(ttl=600, max_entries=128)


def _cached_watch_scorecard(sids, today, db):
    if sids is None:
        return _full_scorecard_for_cohort(today, db)
    return _WATCH_SCORECARD_CACHE.get_or_set(
        (today.isoformat(), tuple(sorted(str(s) for s in sids))),
        lambda: _compute_operator_scorecard(sids, today, None, db))




_COMPANY_TREND_CACHE = TTLCache(ttl=600, max_entries=2)


def _company_trend_counts(sid_filter, scoped_rows, today, db, as_of, week_starts):
    if sid_filter is None:
        return {label: count for label, count in Counter(
            r["governance"]["label"] for r in scoped_rows).items()}

    def load():
        try:
            full_rows = _weekly_trend_operator_rows(None, today, db, as_of, week_starts)
        except Exception:
            logger.warning("weekly trend company counts failed", exc_info=True)
            return None  
        return {label: count for label, count in Counter(
            r["governance"]["label"] for r in full_rows).items()}

    return _COMPANY_TREND_CACHE.get_or_set(_fmt_date(as_of), load)


@router.get("/puhuo-weekly-trend")
@cached_endpoint(ttl=600)
def puhuo_weekly_trend(
    operator: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
):
    """人员周趋势考核:运营看自己,负责人看管理范围,admin 全量(同铺货人员考核范围)。"""
    today = date.today()
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_scorecard_scope(current_user, db, conn)
        today, as_of, period = _selected_assessment_period(conn, start_date, end_date)
        if period and not operator:
            raise HTTPException(422, '按月份复盘请选择具体运营')
        subject_sids = _assessment_operator_sids(conn, sid_filter, operator) if operator else None
    week_starts = _natural_week_starts(as_of)
    if operator:
        source = (_compute_operator_scorecard(subject_sids, today, None, db, lightweight=True, data_as_of=as_of)
                  if period and subject_sids else _cached_watch_scorecard(sid_filter, today, db) if subject_sids else [])
        operators = ([o for o in source
                      if o['operator_name'] == operator.strip()] if subject_sids else [])
        rows = _weekly_trend_operator_rows(subject_sids, today, db, as_of, week_starts, operators=operators)
    else:
        rows = _weekly_trend_operator_rows(sid_filter, today, db, as_of, week_starts)
    return {
        "as_of": _fmt_date(as_of),
        "latest_week_start": _fmt_date(week_starts[-1]),
        "params": WEEKLY_TREND_PARAMS,
        "restatement_note": "利润为当前口径,成本结算可能回溯调整历史周;正式整改/淘汰判定以主管确认为准。",
        "company_summary": None if operator else _company_trend_counts(
            sid_filter, rows, today, db, as_of, week_starts),
        "operators": rows,
    }









OPERATOR_SCORE_MONTHLY_TABLE = "puhuo_operator_score_monthly"
OPERATOR_PROFIT_TARGET_MONTHLY_TABLE = "puhuo_operator_profit_target_monthly"



ELIMINATION_REGIME_START = (2026, 8)


def _ensure_operator_score_monthly_table(conn) -> None:
    from mwkj2_api.operator_snapshot_schema import check_schema
    check_schema(conn, "puhuo_operator_score_monthly")


def _month_end(year: int, month: int) -> date:
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return nxt - timedelta(days=1)


def _monthly_shared_context(conn, sid_filter) -> Dict[str, Any]:
    """回填多月复用:名册(运营→团队)、入职、首次可售 —— 与月份无关,只查一次。"""
    clean_merch = "TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), ''))"
    active_cond = "(s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))"
    p1: Dict[str, Any] = {}
    ph1 = _in_clause(PH_REPORTING_GROUPS, p1, "ph"); scope1 = _sid_in_clause(sid_filter, p1, "s.sid", "scope")
    roster = conn.execute(text(f"""
        SELECT {clean_merch} AS operator, s.Marketing_Team AS team, s.sid, s.Shop_Name AS shop_name
        FROM amz_shop_list s
        WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph1})', 's.sid')} AND {clean_merch} <> '' AND {active_cond}
          AND {SCORECARD_SITE_SQL} {scope1}
    """), p1).mappings().all()
    teams: Dict[str, str] = {}
    for r in roster:
        op = r["operator"]
        if op and op not in OPERATOR_SCORECARD_EXCLUDED_NAMES and not teams.get(op):
            teams[op] = r["team"] or ""
    id_rows = conn.execute(text("""
        SELECT SUBSTRING_INDEX(`姓名`, '|', 1) AS operator, `入职日期` AS hire_date
        FROM user_ids WHERE `入职日期` IS NOT NULL
    """)).mappings().all()
    hires: Dict[str, Any] = {}
    for r in id_rows:
        op = (r["operator"] or "").strip()
        if op and op not in hires:
            hires[op] = r["hire_date"]
    sid_first_available = _first_available_by_sid(conn)
    first_av: Dict[str, Any] = {}
    shops: Dict[str, List[Dict[str, Any]]] = {}
    for r in roster:
        op = r["operator"]
        available = sid_first_available.get(str(r["sid"]))
        if op and op in teams:
            shops.setdefault(op, []).append({"sid": str(r["sid"]), "shop_name": r.get("shop_name") or "",
                                             "site": _site_of(r.get("shop_name")), "first_available": available})
        if not op or not available:
            continue
        first_av[op] = _merge_first_available_for_operator(
            first_av.get(op),
            op,
            r.get("shop_name") or "",
            available,
        )
    return {"teams": teams, "hires": hires, "first_av": first_av, "shops": shops,
            "clean_merch": clean_merch, "active_cond": active_cond}


def _monthly_rows(conn, ctx, sid_filter, year, month, exam_scores, today) -> List[Dict[str, Any]]:
    m_start = date(year, month, 1)
    latest_margin_day = _as_date(_latest_margin_date(conn))
    if latest_margin_day is None:
        return []
    as_of = min(_month_end(year, month), today, latest_margin_day)
    if as_of < m_start:
        return []
    clean_merch, active_cond = ctx["clean_merch"], ctx["active_cond"]
    p4: Dict[str, Any] = {}
    ph4 = _in_clause(PH_REPORTING_GROUPS, p4, "ph"); scope4 = _sid_in_clause(sid_filter, p4, "s.sid", "scope")
    p4["mstart"] = m_start; p4["mend"] = as_of
    m_rows = conn.execute(text(f"""
        SELECT {clean_merch} AS operator,
               COALESCE(SUM(CAST(NULLIF(m.volume, '') AS DECIMAL(18,4))), 0) AS sales_qty,
               COALESCE(SUM({_BI_PROFIT_CNY_SQL}), 0) AS profit_cny,
               COALESCE(SUM(COALESCE(m.amount, 0) * COALESCE(er.rate_to_cny, 1)), 0) AS revenue_cny
        FROM margin m JOIN amz_shop_list s ON s.sid = m.sid
        LEFT JOIN monthly_exchange_rate er
          ON er.currency_code = m.Currency
         AND er.year = YEAR(m.datetime) AND er.month = MONTH(m.datetime)
        WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph4})', 's.sid')} AND {active_cond} AND {SCORECARD_SITE_SQL}
          AND m.datetime >= :mstart AND m.datetime < DATE_ADD(:mend, INTERVAL 1 DAY) {scope4}
        GROUP BY {clean_merch}
    """), p4).mappings().all()
    metrics = {r["operator"]: {"sales_qty": _to_float(r["sales_qty"]),
                               "profit_cny": round(_to_float(r["profit_cny"]), 2),
                               "revenue_cny": round(_to_float(r["revenue_cny"]), 2)}
               for r in m_rows if r["operator"]}
    out = []
    for op, team in ctx["teams"].items():
        hire_d = _as_date(ctx["hires"].get(op)); fa_d = _as_date(ctx["first_av"].get(op))
        sell_start = max(fa_d, hire_d) if (fa_d and hire_d) else fa_d
        assess_month = None; sold = False
        if sell_start:
            calc_start = _add_months(_next_month_first(sell_start), OPERATOR_MONTH_AGE_ADJUST.get(op, 0))
            if as_of >= calc_start:
                sold = True
                assess_month = _scorecard_assess_month(calc_start, as_of)
        override_month = OPERATOR_SCORECARD_MONTH_OVERRIDES.get(op)
        if override_month:
            sold = True
            assess_month = min(12, max(1, override_month +
                (as_of.year - 2026) * 12 + as_of.month - 10))
        met = metrics.get(op, {"sales_qty": 0.0, "profit_cny": 0.0, "revenue_cny": 0.0})
        target_pack = _operator_target_pack(op, ctx["shops"].get(op, []), as_of, hire_d)
        if target_pack["version"] == "2026-10":
            target = ((target_pack["minimum"], target_pack["cultivate"], target_pack["head"])
                      if target_pack["status"] == "ready" else None)
        else:
            target = OPERATOR_PROFIT_TARGETS.get(assess_month) if (sold and assess_month and assess_month >= 2) else None
        judged = _operator_business_judgment(assess_month, sold, met["profit_cny"], met["sales_qty"], met["revenue_cny"], target_pack)
        rb = "亏损超标" in judged["label"]
        target_progress = _scorecard_month_progress_factor(as_of)
        scored = _score_operator(assess_month, sold, met["profit_cny"], met["sales_qty"],
                                 target[0] if target else None, target[-1] if target else None,
                                 exam_scores.get(op), rb,
                                 grace=(bool(sell_start) and not sold),
                                 target_progress=target_progress,
                                 score_date=as_of)
        out.append({"operator_name": op, "team_name": team, "assess_month": assess_month, "sold": sold,
                    "sales_qty": met["sales_qty"], "profit_cny": met["profit_cny"], "revenue_cny": met["revenue_cny"],
                    "exam_score": exam_scores.get(op), "profit_redline_broken": rb,
                    "target_pack": target_pack, "data_as_of": as_of, **scored})
    return out


def _upsert_monthly(conn, year, month, rows) -> int:
    for r in rows:
        conn.execute(text(f"""
            INSERT INTO {OPERATOR_SCORE_MONTHLY_TABLE}
                (`year`, `month`, operator_name, team_name, assess_month, sold, sales_qty, profit_cny,
                 revenue_cny, exam_score, profit_score, volume_score, exam_pts, total_score, tier, profit_redline_broken)
            VALUES (:year, :month, :op, :team, :am, :sold, :sales, :profit, :rev, :exam,
                    :ps, :vs, :ep, :total, :tier, :rb)
            ON DUPLICATE KEY UPDATE
                team_name=VALUES(team_name), assess_month=VALUES(assess_month), sold=VALUES(sold),
                sales_qty=VALUES(sales_qty), profit_cny=VALUES(profit_cny), revenue_cny=VALUES(revenue_cny),
                exam_score=VALUES(exam_score), profit_score=VALUES(profit_score), volume_score=VALUES(volume_score),
                exam_pts=VALUES(exam_pts), total_score=VALUES(total_score), tier=VALUES(tier),
                profit_redline_broken=VALUES(profit_redline_broken)
        """), {"year": year, "month": month, "op": r["operator_name"], "team": r["team_name"],
               "am": r["assess_month"], "sold": 1 if r["sold"] else 0, "sales": r["sales_qty"],
               "profit": r["profit_cny"], "rev": r["revenue_cny"], "exam": r["exam_score"],
               "ps": r["profit_score"], "vs": r["volume_score"], "ep": r["exam_pts"],
               "total": r["total_score"], "tier": r["tier"], "rb": 1 if r["profit_redline_broken"] else 0})
    return len(rows)


def _store_monthly_profit_targets(db: Session, year: int, month: int,
                                  rows: List[Dict[str, Any]], today: date) -> None:
    """本月可刷新；旧版已结算目标按新版追溯一次，新版定稿后冻结。"""
    finalized = (year, month) < (today.year, today.month)
    existing = db.execute(text(f"""
        SELECT operator_name, finalized, target_status, target_version FROM {OPERATOR_PROFIT_TARGET_MONTHLY_TABLE}
        WHERE year = :year AND month = :month
    """), {"year": year, "month": month}).mappings().all()
    frozen = {r["operator_name"] for r in existing if r["finalized"]
              and r["target_status"] == "ready" and r["target_version"] == "2026-10"}
    for row in rows:
        op = row["operator_name"]
        if op in frozen:
            continue
        pack = row["target_pack"]
        if pack["version"] == "2026-10":
            target_low = pack.get("minimum")
            cultivate = pack.get("cultivate")
            head = pack.get("head")
        else:
            target_low = _minimum_profit_target(row.get("assess_month"))
            cultivate = head = None
        params = {"year": year, "month": month, "op": op,
                  "version": pack["version"], "status": pack["status"],
                  "low": target_low, "cultivate": cultivate, "head": head,
                  "shops": json.dumps(pack.get("shops", []), ensure_ascii=False),
                  "as_of": row["data_as_of"],
                  "finalized": finalized and row["data_as_of"] >= _month_end(year, month)}
        db.execute(text(f"""
            DELETE FROM {OPERATOR_PROFIT_TARGET_MONTHLY_TABLE}
            WHERE year = :year AND month = :month AND operator_name = :op
        """), params)
        db.execute(text(f"""
            INSERT INTO {OPERATOR_PROFIT_TARGET_MONTHLY_TABLE}
                (year, month, operator_name, target_version, target_status, target_low,
                 target_cultivate, target_head, shop_targets_json, data_as_of, finalized)
            VALUES (:year, :month, :op, :version, :status, :low,
                    :cultivate, :head, :shops, :as_of, :finalized)
        """), params)
    db.commit()


def _run_monthly_snapshot(sid_filter, today, exam_scores, months_back: int = 6,
                          db: Optional[Session] = None) -> Dict[str, int]:
    """回填 months_back 个完整月 + 当月(部分),写入快照表。返回 {年-月: 行数}。"""
    eng = _get_engine()
    with eng.begin() as conn:
        _ensure_operator_score_monthly_table(conn)
    written: Dict[str, int] = {}
    with eng.begin() as conn:
        ctx = _monthly_shared_context(conn, sid_filter)
        base = today.year * 12 + (today.month - 1)
        for i in range(months_back, -1, -1):
            idx = base - i
            y, m = idx // 12, idx % 12 + 1
            rows = _monthly_rows(conn, ctx, sid_filter, y, m, exam_scores, today)
            written[f"{y}-{m:02d}"] = _upsert_monthly(conn, y, m, rows)
            if db is not None:
                _store_monthly_profit_targets(db, y, m, rows, today)
    return written








OPERATOR_DENSITY_WEEKLY_TABLE = "puhuo_operator_density_weekly"




OPERATOR_FUND_DAILY_TABLE = "puhuo_operator_fund_daily"
PUHUO_DEFAULT_FUND_LIMIT = 180000.0


def _fund_daily_rows(payload: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    rows: List[Dict[str, Any]] = []
    for item in payload or []:
        name = (item.get("name") or "").strip()
        if not name or name in OPERATOR_SCORECARD_EXCLUDED_NAMES:
            continue
        net = _to_float(item.get("adjusted_net_amount")
                        if item.get("adjusted_net_amount") is not None
                        else item.get("net_amount"))
        limit = _to_float(item.get("recommended_limit")) or PUHUO_DEFAULT_FUND_LIMIT
        rows.append({
            "operator_name": name,
            "net_amount": round(net, 2),
            "effective_limit": round(limit, 2),
            "occupation_rate": round(net / limit, 6) if limit > 0 else None,
        })
    return rows
DENSITY_THRESHOLD = {"UK": 20.0, "DE": 15.0, "FR": 15.0, "AU": 15.0}




DENSITY_REDLINE_ELIMINATES = False


def _density_redline_findings(
    assess_month: Optional[int],
    profit_completion: Optional[float],
    density_by_site: Dict[str, List[float]],
) -> Dict[str, Any]:
    """开卖满 3 个月(考核月>=4)且某站最近 2 个完整周密度均低于阈值时的处置。

    利润达成 >=150% 走宽限;否则按 DENSITY_REDLINE_ELIMINATES 决定进淘汰理由还是仅提示。
    """
    out: Dict[str, Any] = {"reasons": [], "warnings": [], "exemption": None}
    if not assess_month or assess_month < 4:
        return out
    for site, threshold in DENSITY_THRESHOLD.items():
        weeks = density_by_site.get(site) or []
        if len(weeks) < 2 or not all(x < threshold for x in weeks[:2]):
            continue
        if _to_float(profit_completion) >= 1.5:
            out["exemption"] = f"{site}密度低于红线，利润达成>=150%，宽限1周"
        elif DENSITY_REDLINE_ELIMINATES:
            out["reasons"].append(f"{site}连续2周销售密度<{int(threshold)}%且利润达成<150%")
        else:
            out["warnings"].append(f"{site}连续2周销售密度<{int(threshold)}%（红线未正式宣布，暂不淘汰）")
    return out


def _ensure_density_weekly_table(conn) -> None:
    from mwkj2_api.operator_snapshot_schema import check_schema
    check_schema(conn, "puhuo_operator_density_weekly")

def _run_fund_daily_snapshot(
    payload: List[Dict[str, Any]],
    today: date,
    db: Session,
) -> int:
    """把当天的 PH 资金占用落一行/人。payload 由调用方传入 /fund-occupation 的返回值 ——
    不在这里 import index_bi_router,那边已经 import 本模块,会成循环依赖。"""
    rows = _fund_daily_rows(payload)
    if not rows:
        return 0
    for r in rows:
        params = {"d": today, "op": r["operator_name"], "net": r["net_amount"],
                  "lim": r["effective_limit"], "rate": r["occupation_rate"]}
        db.execute(text(f"""
            DELETE FROM {OPERATOR_FUND_DAILY_TABLE}
            WHERE snap_date = :d AND operator_name = :op
        """), params)
        db.execute(text(f"""
            INSERT INTO {OPERATOR_FUND_DAILY_TABLE}
                (snap_date, operator_name, net_amount, effective_limit, occupation_rate)
            VALUES (:d, :op, :net, :lim, :rate)
        """), params)
    db.commit()
    return len(rows)


def _fund_episode_start(history: List[Dict[str, Any]]) -> Optional[date]:
    """Return the first >=100% day since the latest release below 95%."""
    started: Optional[date] = None
    for row in sorted(history, key=lambda item: item.get("snap_date") or date.min):
        rate = _to_float(row.get("occupation_rate"))
        if rate < 0.95:
            started = None
        elif rate >= 1.0 and started is None:
            started = row.get("snap_date")
    return started


def _attach_fund_timeline(
    operators: List[Dict[str, Any]],
    today: date,
    db: Session,
) -> None:
    names = [str(item.get("operator_name") or "").strip() for item in operators]
    names = [name for name in names if name]
    if not names:
        return
    params: Dict[str, Any] = {}
    placeholders = _in_clause(names, params, "fund_op")
    try:
        rows = db.execute(text(f"""
            SELECT snap_date, operator_name, occupation_rate
            FROM {OPERATOR_FUND_DAILY_TABLE}
            WHERE operator_name IN ({placeholders})
            ORDER BY operator_name, snap_date
        """), params).mappings().all()
    except Exception:
        logger.warning("fund timeline fetch failed; countdown unavailable", exc_info=True)
        db.rollback()
        return
    history: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        history.setdefault(str(row["operator_name"]), []).append(dict(row))
    for operator in operators:
        operator_history = history.get(str(operator.get("operator_name") or ""), [])
        started = _fund_episode_start(operator_history)
        if started is None:
            continue
        operator["fund_over_limit_since"] = _fmt_date(started)
        operator["fund_over_limit_days"] = max((today - started).days + 1, 1)
        operator["fund_snapshot_as_of"] = _fmt_date(operator_history[-1]["snap_date"])


def _recent_week_ends(today: date, n: int) -> List[date]:
    """最近 n 个"完整周"的周日(周日 <= 昨天)。窗口=[周日-6, 周日]。"""
    d = today - timedelta(days=1)
    d = d - timedelta(days=(d.weekday() + 1) % 7)  
    return [d - timedelta(days=7 * i) for i in range(n)]


def _weekly_density_rows(conn, sid_filter, week_end: date) -> List[Dict[str, Any]]:
    """某周各运营×站点的推演密度 = 周销量 / 7 / 上架满14天在售链接数。"""
    week_start = week_end - timedelta(days=6)
    clean_merch = "TRIM(REPLACE(REPLACE(s.Merchandising, CHAR(10), ''), CHAR(13), ''))"
    active_cond = "(s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))"
    p: Dict[str, Any] = {"wstart": week_start, "wend": week_end}
    ph = _in_clause(PH_REPORTING_GROUPS, p, "ph")
    scope = _sid_in_clause(sid_filter, p, "s.sid", "scope")
    rows = conn.execute(text(f"""
        SELECT {clean_merch} AS operator, s.Shop_Name AS shop_name,
               COUNT(DISTINCT CONCAT(CAST(ml.sid AS CHAR), '|', ml.asin)) AS active_listing_count,
               COALESCE(SUM(COALESCE(sa.sales_qty, 0)), 0) AS sales_7d
        FROM (
            SELECT l.sid, l.asin, COALESCE(na.shelf_date, pg.shelf_date) AS shelf_date
            FROM listing l
            LEFT JOIN (SELECT sid, asin, MIN(DATE(shelf_time)) AS shelf_date
                       FROM new_arrival_monitoring_history
                       WHERE asin IS NOT NULL AND asin <> '' AND shelf_time IS NOT NULL
                       GROUP BY sid, asin) na
                ON CAST(na.sid AS UNSIGNED) = CAST(l.sid AS UNSIGNED)
                AND CONVERT(na.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci = CONVERT(l.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
            LEFT JOIN (SELECT sid, asin, MIN(DATE(shelf_date)) AS shelf_date
                       FROM puhuo_listing_grade_snapshot
                       WHERE asin IS NOT NULL AND asin <> '' AND shelf_date IS NOT NULL
                       GROUP BY sid, asin) pg
                ON CAST(pg.sid AS UNSIGNED) = CAST(l.sid AS UNSIGNED)
                AND CONVERT(pg.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci = CONVERT(l.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
            WHERE l.asin IS NOT NULL AND l.asin <> ''
              AND CAST(COALESCE(NULLIF(l.afn_fulfillable_quantity, ''), '0') AS DECIMAL(18,4)) > 0
            GROUP BY l.sid, l.asin, na.shelf_date, pg.shelf_date
        ) ml
        JOIN amz_shop_list s ON CAST(s.sid AS UNSIGNED) = CAST(ml.sid AS UNSIGNED)
        LEFT JOIN (SELECT sa.sid, sa.ASIN AS asin, SUM(COALESCE(sa.Sales, 0)) AS sales_qty
                   FROM sale_all sa
                   WHERE sa.order_time >= :wstart AND sa.order_time < DATE_ADD(:wend, INTERVAL 1 DAY)
                   GROUP BY sa.sid, sa.ASIN) sa
            ON CAST(sa.sid AS UNSIGNED) = CAST(ml.sid AS UNSIGNED)
            AND CONVERT(sa.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci = CONVERT(ml.asin USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
        WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph})', 's.sid')}
          AND {clean_merch} <> ''
          AND {active_cond}
          AND {SCORECARD_SITE_SQL}
          AND (s.Shop_Name IS NULL OR s.Shop_Name NOT LIKE 'BT%')
          AND ml.shelf_date IS NOT NULL
          AND DATEDIFF(:wend, ml.shelf_date) >= 14
          {scope}
        GROUP BY {clean_merch}, s.Shop_Name
    """), p).mappings().all()
    agg: Dict[tuple, Dict[str, float]] = {}
    for r in rows:
        op = r["operator"]; site = _site_of(r["shop_name"])
        if not op or op in OPERATOR_SCORECARD_EXCLUDED_NAMES or site not in ASSESSMENT_SITES:
            continue
        a = agg.setdefault((op, site), {"active": 0, "sales": 0.0})
        a["active"] += int(_to_float(r["active_listing_count"]))
        a["sales"] += _to_float(r["sales_7d"])
    out = []
    for (op, site), a in agg.items():
        density = round((a["sales"] / 7 / a["active"] * 100) if a["active"] else 0.0, 2)
        out.append({"operator_name": op, "site": site, "active_listing_count": a["active"],
                    "sales_7d": round(a["sales"], 2), "density": density})
    return out


def _upsert_density_weekly(conn, week_end, rows) -> int:
    for r in rows:
        conn.execute(text(f"""
            INSERT INTO {OPERATOR_DENSITY_WEEKLY_TABLE}
                (week_end, operator_name, site, active_listing_count, sales_7d, density)
            VALUES (:we, :op, :site, :alc, :sales, :density)
            ON DUPLICATE KEY UPDATE
                active_listing_count=VALUES(active_listing_count), sales_7d=VALUES(sales_7d), density=VALUES(density)
        """), {"we": week_end, "op": r["operator_name"], "site": r["site"],
               "alc": r["active_listing_count"], "sales": r["sales_7d"], "density": r["density"]})
    return len(rows)


def _run_density_weekly_snapshot(sid_filter, today, weeks_back: int = 1) -> Dict[str, int]:
    eng = _get_engine()
    with eng.begin() as conn:
        _ensure_density_weekly_table(conn)
    written: Dict[str, int] = {}
    with eng.begin() as conn:
        for we in _recent_week_ends(today, weeks_back):
            rows = _weekly_density_rows(conn, sid_filter, we)
            written[str(we)] = _upsert_density_weekly(conn, we, rows)
    return written


def _streak_months(today: date, count: int = 2) -> List[tuple]:
    """连续N月红线要读的完整自然月(新→旧),早于模型生效月的一律不取。"""
    base = today.year * 12 + (today.month - 1)
    floor_idx = ELIMINATION_REGIME_START[0] * 12 + (ELIMINATION_REGIME_START[1] - 1)
    months = []
    for k in range(1, count + 1):
        idx = base - k
        if idx < floor_idx:
            break
        months.append((idx // 12, idx % 12 + 1))
    return months


def _history_profit_miss(row: Dict[str, Any], frozen: Optional[Dict[str, Any]]) -> bool:
    
    if (_to_int(row.get("assess_month")) <= 1 or not frozen or not frozen.get("finalized")
            or frozen.get("target_version") != "2026-10"
            or frozen.get("target_status") != "ready" or frozen.get("target_low") is None):
        return False
    target = _to_float(frozen["target_low"])
    return bool(row.get("sold")) and _to_float(row.get("profit_cny")) < target


def _apply_elimination_redlines(operators: List[Dict[str, Any]], today: date,
                                db: Optional[Session] = None) -> None:
    """See the collaboration README for environment and data scope."""
    prev_months = _streak_months(today)
    hist: Dict[str, List[Dict[str, Any]]] = {}
    try:
        eng = _get_engine()
        with connect_with_retry(eng) as conn:
            for (y, m) in prev_months:
                rows = conn.execute(text(f"""
                    SELECT operator_name, assess_month, sold, profit_cny, profit_redline_broken
                    FROM {OPERATOR_SCORE_MONTHLY_TABLE} WHERE `year` = :y AND `month` = :m
                """), {"y": y, "m": m}).mappings().all()
                for r in rows:
                    hist.setdefault(r["operator_name"], []).append({**dict(r), "year": y, "month": m})
    except Exception:
        logger.warning("elimination redline: streak history fetch failed, no streak checks will apply", exc_info=True)
        hist = {}
    frozen_targets: Dict[tuple, Dict[str, Any]] = {}
    if db is not None:
        try:
            for y, m in prev_months:
                rows = db.execute(text(f"""
                    SELECT operator_name, target_version, target_status, target_low, finalized
                    FROM {OPERATOR_PROFIT_TARGET_MONTHLY_TABLE}
                    WHERE year = :year AND month = :month
                """), {"year": y, "month": m}).mappings().all()
                frozen_targets.update({(y, m, r["operator_name"]): dict(r) for r in rows})
        except Exception:
            logger.warning("profit target snapshots unavailable; skip new-standard streak", exc_info=True)
            frozen_targets = {}
    
    dens_hist: Dict[tuple, List[float]] = {}
    try:
        with connect_with_retry(_get_engine()) as conn:
            for we in _recent_week_ends(today, 2):
                for r in conn.execute(text(f"""
                    SELECT operator_name, site, density FROM {OPERATOR_DENSITY_WEEKLY_TABLE} WHERE week_end = :we
                """), {"we": we}).mappings().all():
                    dens_hist.setdefault((r["operator_name"], r["site"]), []).append(_to_float(r["density"]))
    except Exception:
        logger.warning("elimination redline: density history fetch failed, no density checks will apply", exc_info=True)
        dens_hist = {}
    for op in operators:
        h = hist.get(op.get("operator_name"), [])
        reasons = []
        
        if len(h) >= 2 and not op.get("site_assessments"):
            misses = []
            for row in h[:2]:
                frozen = frozen_targets.get((row["year"], row["month"], op.get("operator_name")))
                misses.append(_history_profit_miss(row, frozen))
            if all(misses):
                reasons.append("连续2个完整月利润完成率<100%")
            if all(bool(row.get("profit_redline_broken")) for row in h[:2]):
                reasons.append("连续2个完整月亏损失控")
        found = _density_redline_findings(
            op.get("assess_month"),
            op.get("profit_completion_rate"),
            {site: dens_hist.get((op.get("operator_name"), site), []) for site in ASSESSMENT_SITES},
        )
        reasons.extend(found["reasons"])
        if found["exemption"]:
            op["density_exemption"] = found["exemption"]
        if found["warnings"]:
            op["density_warning"] = "；".join(found["warnings"])
        if reasons:
            op["policy_status"] = "淘汰"
            op["policy_tone"] = "bad"
            op["policy_action"] = "停止采购并办理淘汰/移交"
            op["tier"] = "淘汰"
            op["tier_tone"] = "bad"
            op["eliminate_reason"] = "；".join(reasons)


def _attach_last_week_density(operators: List[Dict[str, Any]], today: date) -> None:
    """把最近1个完整周的分站密度挂到每个运营(供前端 14天+密度 tooltip 显示"上周")。"""
    weeks = _recent_week_ends(today, 1)
    if not weeks:
        return
    we = weeks[0]
    dens: Dict[str, Dict[str, float]] = {}
    try:
        with connect_with_retry(_get_engine()) as conn:
            for r in conn.execute(text(f"""
                SELECT operator_name, site, density FROM {OPERATOR_DENSITY_WEEKLY_TABLE} WHERE week_end = :we
            """), {"we": we}).mappings().all():
                if r["site"] in ASSESSMENT_SITES:
                    dens.setdefault(r["operator_name"], {})[r["site"]] = _to_float(r["density"])
    except Exception:
        return
    for op in operators:
        d = dens.get(op.get("operator_name"))
        if d:
            op["last_week_density"] = d
            op["last_week_end"] = _fmt_date(we)


@router.post("/operator-scorecard/snapshot")
def operator_scorecard_snapshot(
    months_back: int = Query(6, ge=0, le=24),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可触发月度快照")
    today = date.today()
    first_available_written = _refresh_first_available_snapshot(db, today)
    exam_scores = _fetch_exam_total_scores(db)
    written = _run_monthly_snapshot(None, today, exam_scores, months_back, db)
    density_written = _run_density_weekly_snapshot(None, today)
    return {"written": written, "density_written": density_written,
            "first_available_written": first_available_written, "months_back": months_back,
            "as_of": _fmt_date(today), "generated_at": _fmt_dt(datetime.now())}


@router.get("/operator-loss-rule")
def operator_loss_rule(
    person: Optional[str] = None,
    merchandising: Optional[str] = None,
    startDate: Optional[str] = None,
    endDate: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    person_name = (person or "").strip()
    merchandising_name = (merchandising or "").strip()
    scope_name = merchandising_name if merchandising_name and merchandising_name != "all" else person_name
    scope_field = "Merchandising" if merchandising_name and merchandising_name != "all" else "person_in_charge"
    if not scope_name or scope_name == "all":
        return {
            "person": person_name,
            "merchandising": merchandising_name,
            "status": "no_person",
            "summary": {"shop_count": 0, "exceeded_count": 0, "eligible": True},
            "shops": [],
            "generated_at": datetime.utcnow().isoformat() + "Z",
        }
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        latest_as_of = _latest_margin_date(conn)
        requested_as_of = _parse_date_param(endDate) or _parse_date_param(startDate)
        performance_as_of = min(requested_as_of, latest_as_of) if requested_as_of else latest_as_of
        if scope_field == "person_in_charge":
            member_names = _owner_ph_member_names(conn, sid_filter, scope_name)
            if not member_names:
                return {
                    "visible": False,
                    "hide_reason": "non_puhuo_owner",
                    "person": person_name,
                    "merchandising": merchandising_name,
                    "scope_name": scope_name,
                    "scope_field": scope_field,
                    "status": "hidden",
                    "summary": {"shop_count": 0, "exceeded_count": 0, "eligible": True},
                    "performance": None,
                    "shops": [],
                    "members": [],
                    "generated_at": datetime.utcnow().isoformat() + "Z",
                }
            member_performances = [{
                "name": name,
                "current_month": _after30_performance(conn, sid_filter, "Merchandising", name, 0, as_of=performance_as_of),
                "previous_month": _after30_performance(conn, sid_filter, "Merchandising", name, -1, as_of=performance_as_of),
            } for name in member_names]
            owner_payload = _build_owner_loss_rule_payload(scope_name, member_performances)
            owner_summary = owner_payload["owner_summary"]
            current_summary = owner_summary["summary_current_month"]
            has_blocked = _to_int(owner_summary.get("blocked_count")) > 0
            return {
                "visible": True,
                "person": person_name,
                "merchandising": merchandising_name,
                "scope_name": scope_name,
                "scope_field": scope_field,
                "status": "blocked" if has_blocked else "eligible",
                "summary": {
                    **current_summary,
                    "eligible": not has_blocked,
                    "exceeded_count": _to_int(owner_summary.get("blocked_count")),
                },
                "performance": {
                    "current_month": {
                        **current_summary,
                        "eligible": not has_blocked,
                        "shop_count": _to_int(current_summary.get("shop_count")),
                    },
                    "previous_month": {},
                },
                "owner_summary": owner_summary,
                "members": owner_payload["members"],
                "shops": [],
                "generated_at": datetime.utcnow().isoformat() + "Z",
            }
        if not _has_ph_normal_scope(conn, sid_filter, scope_field, scope_name):
            return {
                "visible": False,
                "hide_reason": "non_puhuo_operator",
                "person": person_name,
                "merchandising": merchandising_name,
                "scope_name": scope_name,
                "scope_field": scope_field,
                "status": "hidden",
                "summary": {"shop_count": 0, "exceeded_count": 0, "eligible": True},
                "performance": None,
                "shops": [],
                "generated_at": datetime.utcnow().isoformat() + "Z",
            }
        current_perf = _after30_performance(conn, sid_filter, scope_field, scope_name, 0, as_of=performance_as_of)
        prev_perf = _after30_performance(conn, sid_filter, scope_field, scope_name, -1, as_of=performance_as_of)
        if scope_field == "Merchandising":
            snapshot = _get_new_arrival_30d_profit_snapshot(conn, sid_filter)
            operator_row = next((r for r in snapshot.get("byOperator", []) if r.get("operator_name") == scope_name), None)
            shop_rows = [r for r in snapshot.get("byShop", []) if r.get("operator_name") == scope_name]
            shops = []
            for r in shop_rows:
                rule = _judge_listing_loss_standard(r.get("total_sales"), r.get("total_revenue_cny"), r.get("total_profit_cny"))
                shops.append({
                    "shop": r.get("shop"),
                    "operator_name": r.get("operator_name"),
                    "team_name": r.get("team_name"),
                    "open_date": r.get("min_window_start") or r.get("min_shelf_date"),
                    "min_shelf_date": r.get("min_shelf_date"),
                    "max_shelf_date": r.get("max_shelf_date"),
                    "calc_start": r.get("min_window_start") or r.get("min_shelf_date"),
                    "calc_end": r.get("max_window_end") or r.get("max_shelf_date"),
                    "phase": "店铺开售30天窗口",
                    "product_count": _to_int(r.get("product_count")),
                    "sales": _to_float(r.get("total_sales")),
                    "revenue_cny": _to_float(r.get("total_revenue_cny")),
                    "profit_cny": _to_float(r.get("total_profit_cny")),
                    **rule,
                })
            total_sales = _to_float(operator_row.get("total_sales")) if operator_row else sum(_to_float(s.get("sales")) for s in shops)
            total_revenue = _to_float(operator_row.get("total_revenue_cny")) if operator_row else sum(_to_float(s.get("revenue_cny")) for s in shops)
            total_profit = _to_float(operator_row.get("total_profit_cny")) if operator_row else sum(_to_float(s.get("profit_cny")) for s in shops)
            aggregate_rule = _judge_listing_loss_standard(total_sales, total_revenue, total_profit)
            summary = {
                "scope_unit": "operator",
                "shop_count": len(shops),
                "product_count": _to_int(operator_row.get("product_count")) if operator_row else sum(_to_int(s.get("product_count")) for s in shops),
                "shop_exceeded_count": len([s for s in shops if s.get("exceeded")]),
                "exceeded_count": 1 if aggregate_rule["exceeded"] else 0,
                "eligible": not aggregate_rule["exceeded"],
                "total_sales": total_sales,
                "total_revenue_cny": round(total_revenue, 2),
                "total_profit_cny": round(total_profit, 2),
                "total_loss_cny": round(max(0, -total_profit), 2),
                "min_shelf_date": operator_row.get("min_shelf_date") if operator_row else None,
                "max_shelf_date": operator_row.get("max_shelf_date") if operator_row else None,
                "min_window_start": operator_row.get("min_window_start") if operator_row else None,
                "max_window_end": operator_row.get("max_window_end") if operator_row else None,
                **aggregate_rule,
            }
        else:
            summary = {
                "shop_count": current_perf["shop_count"],
                "exceeded_count": current_perf["exceeded_shop_count"],
                "eligible": current_perf["eligible"],
                "total_sales": current_perf["total_sales"],
                "total_revenue_cny": current_perf["total_revenue_cny"],
                "total_profit_cny": current_perf["total_profit_cny"],
                "total_loss_cny": current_perf["total_loss_cny"],
            }
            shops = current_perf.get("shops", [])
        return {
            "visible": True,
            "person": person_name,
            "merchandising": merchandising_name,
            "scope_name": scope_name,
            "scope_field": scope_field,
            "status": "eligible" if current_perf["eligible"] else "blocked",
            "summary": summary,
            "performance": {"current_month": current_perf, "previous_month": prev_perf},
            "shops": shops,
            "generated_at": datetime.utcnow().isoformat() + "Z",
        }


def _empty_ph_leadtime(generated_at: Optional[Any] = None) -> Dict[str, Any]:
    return {
        "summary": {
            "raw_opening_count": 0, "opening_count": 0,
            "opening_window_days": PH_OPENING_WINDOW_DAYS,
            "excluded_recent_days": PH_OPENING_EXCLUDE_RECENT_DAYS,
            "excluded_no_valid_store_count": 0, "excluded_no_valid_store_people_count": 0,
            "excluded_departed_count": 0, "excluded_departed_people_count": 0,
            "excluded_missing_erp_sku_count": 0,
            "excluded_abandoned_product_count": 0,
            "abandoned_label_sku_count": 0,
            "abandoned_label_meta": {},
            "excluded_no_shop_count": 0, "excluded_no_shop_people_count": 0,
            "listed_count": 0, "unlisted_count": 0,
            "listed_rate": 0, "unlisted_rate": 0, "sale_rate": 0,
            "sale_listed_count": 0, "shipped_unsold_count": 0, "sale_without_ship_count": 0,
            "total_hours": 0, "total_days": 0,
            "avg_hours": 0, "avg_days": 0, "min_days": None, "max_days": None,
            "wait_avg_hours": 0, "wait_avg_days": 0,
            "sale_pressure_avg_hours": 0, "sale_pressure_avg_days": 0,
            "ship_pressure_avg_hours": 0, "ship_pressure_avg_days": 0,
            "sale_total_hours": 0, "sale_total_days": 0,
            "sale_avg_hours": 0, "sale_avg_days": 0,
            "sale_min_days": None, "sale_max_days": None,
            "generated_at": generated_at,
        },
        "top10": [],
        "details": [],
    }


@router.get("/ph-listing-leadtime")
@_guard_ph_listing_leadtime
@cached_endpoint(ttl=600, max_entries=128)
def ph_listing_leadtime(
    group_type: str = "ph",
    shop: Optional[str] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    if group_type and group_type not in ("ph", "all"):
        return _empty_ph_leadtime()
    started = time.perf_counter()
    eng = _get_ph_leadtime_engine()
    with connect_with_retry(eng) as conn:
        connected = time.perf_counter()
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        if sid_filter == []:
            return _empty_ph_leadtime()
        
        
        db.close()
        params: Dict[str, Any] = {}
        where = "1=1"
        if shop:
            where += " AND COALESCE(sh.shop_name, site_shop.shop_name, preferred_shop.shop_name) = :shop"
            params["shop"] = shop
        params["normal_store_status"] = "正常"
        params["open_days"] = PH_OPENING_WINDOW_DAYS
        params["exclude_recent_days"] = PH_OPENING_EXCLUDE_RECENT_DAYS
        ph_in = _in_clause(PH_GROUPS, params, "leadph")
        departed_in = _in_clause(PH_DEPARTED_DEVELOPERS, params, "departed")
        missing_erp_in = _in_clause(PH_MISSING_ERP_PRODUCT_SKUS, params, "missingerp")
        abandoned_match_sql, abandoned_label_sku_count, abandoned_label_meta = _ph_abandoned_product_match_sql(
            "p",
            params,
            "leadabandoned",
            include_api_skus=False,
        )
        scope_join = " LEFT JOIN amz_shop_list scope_shop ON scope_shop.Shop_Name = COALESCE(sh.shop_name, site_shop.shop_name, preferred_shop.shop_name)"
        scope_sql = ""
        if sid_filter is not None:
            scope_sql = _sid_in_clause(sid_filter, params, "scope_shop.sid", "scope")
        prepared = time.perf_counter()
        try:
            rows = conn.execute(text(f"""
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
                                    s.Marketing_Team AS group_name,
                                    TRIM(s.Shop_Name) AS shop_name
                    FROM amz_shop_list s
                    JOIN ship_plan_store plan_store ON plan_store.shop_name = s.Shop_Name
                    WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph_in})', 's.sid')}
                      AND s.Merchandising IS NOT NULL
                      AND TRIM(s.Merchandising) <> ''
                      AND COALESCE(TRIM(s.Shop_Name), '') NOT LIKE 'BT%'
                      AND TRIM(COALESCE(s.Store_status, '')) = :normal_store_status
                      AND TRIM(s.Merchandising) NOT IN ({departed_in})
                ),
                active_ph AS (
                    SELECT name, MIN(group_name) AS group_name
                    FROM active_ph_shop
                    GROUP BY name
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
                latest_fs AS (
                    SELECT f.sku, f.amazon_ref1, f.amazon_ref2, f.amazon_ref3
                    FROM fs_data f
                    JOIN (
                        SELECT sku, MAX(id) AS max_id
                        FROM fs_data
                        WHERE sku IS NOT NULL AND sku <> ''
                        GROUP BY sku
                    ) fs_pick ON fs_pick.max_id = f.id
                ),
                latest_product AS (
                    SELECT p.*,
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
                          AND create_time IS NOT NULL
                        GROUP BY sku
                    ) pick ON pick.max_id = p.id
                    LEFT JOIN latest_fs f ON p.sku COLLATE utf8mb4_general_ci = f.sku
                    WHERE p.create_time >= UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :open_days DAY))
                      AND p.create_time < UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :exclude_recent_days DAY))
                      AND p.sku NOT IN ({missing_erp_in})
                      AND NOT {abandoned_match_sql}
                ),
                operator_site_store AS (
                    SELECT p.sku, MIN(active_shop.shop_name) AS shop_name
                    FROM latest_product p
                    JOIN active_ph_shop active_shop
                      ON active_shop.name COLLATE utf8mb4_general_ci = TRIM(p.product_developer)
                     AND UPPER(SUBSTRING_INDEX(active_shop.shop_name, '-', -1)) COLLATE utf8mb4_general_ci = p.inferred_site
                    WHERE p.inferred_site IS NOT NULL
                    GROUP BY p.sku
                    HAVING COUNT(DISTINCT active_shop.shop_name) = 1
                ),
                ship AS (
                    SELECT p.sku,
                           MIN(DATE(sp.start_time)) AS listing_ship_time,
                           SUBSTRING_INDEX(GROUP_CONCAT(NULLIF(sd.delivery_store, '') ORDER BY
                               DATE(sp.start_time), sd.id), ',', 1) AS shop_name,
                           SUBSTRING_INDEX(GROUP_CONCAT(NULLIF(sd.msku, '') ORDER BY
                               DATE(sp.start_time), sd.id), ',', 1) AS msk
                    FROM latest_product p
                    JOIN sku_details sd ON sd.sku_code COLLATE utf8mb4_general_ci = p.sku
                    JOIN shipping_process sp ON sp.serial_number = sd.serial_number
                    WHERE sd.sku_code IS NOT NULL
                      AND sd.sku_code <> ''
                      AND sp.start_time IS NOT NULL
                      AND COALESCE(sp.status, '') <> 'CANCELED'
                      AND DATE(sp.start_time) >= DATE(FROM_UNIXTIME(p.create_time))
                    GROUP BY p.sku
                ),
                sale_shelf AS (
                    SELECT n.sku,
                           MIN(n.shelf_time) AS sale_shelf_time,
                           SUBSTRING_INDEX(GROUP_CONCAT(NULLIF(n.asin, '') ORDER BY n.shelf_time), ',', 1) AS asin,
                           SUBSTRING_INDEX(GROUP_CONCAT(NULLIF(n.shop_name, '') ORDER BY n.shelf_time), ',', 1) AS sale_shop_name
                    FROM new_arrival_monitoring_history n
                    WHERE n.shelf_time IS NOT NULL
                      AND n.sku IS NOT NULL
                      AND n.sku <> ''
                      AND {reporting_filter('ph', f'n.group_name IN ({ph_in})', 'n.sid')}
                      AND (n.shop_name IS NULL OR n.shop_name NOT LIKE 'BT%')
                    GROUP BY n.sku
                )
                SELECT /*+ MAX_EXECUTION_TIME(60000) */ p.sku,
                       p.product_name,
                       p.product_developer,
                       DATE_FORMAT(FROM_UNIXTIME(p.create_time), '%Y-%m-%d %H:%i:%s') AS dev_time,
                       DATE_FORMAT(sh.listing_ship_time, '%Y-%m-%d') AS listing_ship_time,
                       DATE_FORMAT(ss.sale_shelf_time, '%Y-%m-%d %H:%i:%s') AS sale_shelf_time,
                       COALESCE(sh.shop_name, site_shop.shop_name, preferred_shop.shop_name) AS shop_name,
                       a.group_name,
                       ss.asin,
                       sh.msk,
                       p.pic_url AS image_url,
                       CASE
                         WHEN sh.listing_ship_time IS NULL
                           THEN GREATEST(TIMESTAMPDIFF(HOUR, FROM_UNIXTIME(p.create_time), NOW()), 0)
                         ELSE GREATEST(DATEDIFF(sh.listing_ship_time, DATE(FROM_UNIXTIME(p.create_time))), 0) * 24
                       END AS duration_hours,
                       CASE
                         WHEN sh.listing_ship_time IS NULL
                           THEN ROUND(GREATEST(TIMESTAMPDIFF(HOUR, FROM_UNIXTIME(p.create_time), NOW()), 0) / 24, 1)
                         ELSE GREATEST(DATEDIFF(sh.listing_ship_time, DATE(FROM_UNIXTIME(p.create_time))), 0)
                       END AS duration_days,
                       CASE
                         WHEN ss.sale_shelf_time IS NULL
                           THEN NULL
                         ELSE GREATEST(TIMESTAMPDIFF(HOUR, FROM_UNIXTIME(p.create_time), ss.sale_shelf_time), 0)
                       END AS sale_duration_hours,
                       CASE
                         WHEN ss.sale_shelf_time IS NULL
                           THEN NULL
                         ELSE ROUND(GREATEST(TIMESTAMPDIFF(HOUR, FROM_UNIXTIME(p.create_time), ss.sale_shelf_time), 0) / 24, 1)
                       END AS sale_duration_days,
                       NOW() AS generated_at
                FROM latest_product p
                 JOIN active_ph a ON a.name COLLATE utf8mb4_general_ci = TRIM(p.product_developer)
                 LEFT JOIN ship sh ON sh.sku COLLATE utf8mb4_general_ci = p.sku
                 LEFT JOIN operator_site_store site_shop ON site_shop.sku = p.sku
                 LEFT JOIN operator_preferred_store preferred_shop
                   ON preferred_shop.name COLLATE utf8mb4_general_ci = TRIM(p.product_developer)
                 LEFT JOIN sale_shelf ss
                   ON ss.sku COLLATE utf8mb4_general_ci = p.sku
                 AND ss.sale_shelf_time >= FROM_UNIXTIME(p.create_time)
                {scope_join}
                WHERE {where} {scope_sql}
                ORDER BY duration_hours DESC, sh.listing_ship_time DESC
            """), params).mappings().all()
        except Exception:
            raise
        queried = time.perf_counter()
        logger.info("event=ph.leadtime.query_timing connect_ms=%s prepare_ms=%s sql_ms=%s tag_source=local",
                    round((connected-started)*1000), round((prepared-connected)*1000),
                    round((queried-prepared)*1000))
        details = [{
            "sku": r["sku"],
            "product_name": r["product_name"],
            "product_developer": r["product_developer"],
            "dev_time": r["dev_time"],
            "link_status": "linked" if r["listing_ship_time"] else "unlinked",
            "shelf_time": r["listing_ship_time"],
            "listing_ship_time": r["listing_ship_time"],
            "sale_shelf_time": r["sale_shelf_time"],
            "shop_name": r["shop_name"],
            "group_name": r["group_name"],
            "asin": r["asin"],
            "msk": r["msk"],
            "image_url": r["image_url"],
            "duration_hours": _to_float(r["duration_hours"]),
            "duration_days": _to_float(r["duration_days"]),
            "sale_duration_hours": _to_float(r["sale_duration_hours"]),
            "sale_duration_days": _to_float(r["sale_duration_days"]),
        } for r in rows]
        sorted_rows = sorted(details, key=lambda x: _to_float(x["duration_hours"]), reverse=True)
        total_hours = sum(_to_float(r["duration_hours"]) for r in sorted_rows)
        listed_rows = [r for r in details if r["listing_ship_time"]]
        sale_rows = [r for r in details if r["sale_shelf_time"]]
        opening_count = len(rows)
        raw_opening_count = opening_count
        excluded_no_valid_store_count = 0
        excluded_no_valid_store_people_count = 0
        excluded_departed_count = 0
        excluded_departed_people_count = 0
        excluded_missing_erp_sku_count = 0
        excluded_abandoned_product_count = 0
        excluded_no_shop_count = 0
        excluded_no_shop_people_count = 0
        if sid_filter is None and not shop:
            try:
                excluded_summary = conn.execute(text(f"""
                    WITH ship_plan_store AS (
                        SELECT DISTINCT TRIM(SUBSTRING_INDEX(SUBSTRING_INDEX(sd.delivery_store, '(', 1), '（', 1)) AS shop_name
                        FROM sku_details sd
                        WHERE sd.delivery_store IS NOT NULL
                          AND sd.delivery_store <> ''
                          AND sd.sku_code IS NOT NULL
                          AND sd.sku_code <> ''
                    ),
                    active_ph AS (
                        SELECT DISTINCT TRIM(s.Merchandising) AS name
                        FROM amz_shop_list s
                        JOIN ship_plan_store plan_store ON plan_store.shop_name = s.Shop_Name
                        WHERE {reporting_filter('ph', f's.Marketing_Team IN ({ph_in})', 's.sid')}
                          AND s.Merchandising IS NOT NULL
                          AND TRIM(s.Merchandising) <> ''
                          AND COALESCE(TRIM(s.Shop_Name), '') NOT LIKE 'BT%'
                          AND TRIM(COALESCE(s.Store_status, '')) = :normal_store_status
                          AND TRIM(s.Merchandising) NOT IN ({departed_in})
                    ),
                    latest_product AS (
                        SELECT p.*
                        FROM productList p
                        JOIN (
                            SELECT sku, MAX(id) AS max_id
                            FROM productList
                            WHERE sku NOT LIKE '%-%'
                              AND sku LIKE '%PH%'
                              AND create_time IS NOT NULL
                            GROUP BY sku
                        ) pick ON pick.max_id = p.id
                        WHERE p.create_time >= UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :open_days DAY))
                          AND p.create_time < UNIX_TIMESTAMP(DATE_SUB(CURDATE(), INTERVAL :exclude_recent_days DAY))
                    )
                    SELECT /*+ MAX_EXECUTION_TIME(60000) */ COUNT(*) AS raw_opening_count,
                           SUM(CASE WHEN a.name IS NULL THEN 1 ELSE 0 END) AS excluded_no_valid_store_count,
                           COUNT(DISTINCT CASE WHEN a.name IS NULL THEN TRIM(p.product_developer) ELSE NULL END) AS excluded_no_valid_store_people_count,
                           SUM(CASE WHEN TRIM(p.product_developer) IN ({departed_in}) THEN 1 ELSE 0 END) AS excluded_departed_count,
                           COUNT(DISTINCT CASE WHEN TRIM(p.product_developer) IN ({departed_in}) THEN TRIM(p.product_developer) ELSE NULL END) AS excluded_departed_people_count,
                           SUM(CASE WHEN p.sku IN ({missing_erp_in}) THEN 1 ELSE 0 END) AS excluded_missing_erp_sku_count,
                           SUM(CASE WHEN {abandoned_match_sql} THEN 1 ELSE 0 END) AS excluded_abandoned_product_count
                    FROM latest_product p
                    LEFT JOIN active_ph a ON a.name COLLATE utf8mb4_general_ci = TRIM(p.product_developer)
                """), params).mappings().first()
                if excluded_summary:
                    raw_opening_count = _to_int(excluded_summary["raw_opening_count"])
                    excluded_no_valid_store_count = _to_int(excluded_summary["excluded_no_valid_store_count"])
                    excluded_no_valid_store_people_count = _to_int(excluded_summary["excluded_no_valid_store_people_count"])
                    excluded_departed_count = _to_int(excluded_summary["excluded_departed_count"])
                    excluded_departed_people_count = _to_int(excluded_summary["excluded_departed_people_count"])
                    excluded_missing_erp_sku_count = _to_int(excluded_summary["excluded_missing_erp_sku_count"])
                    excluded_abandoned_product_count = _to_int(excluded_summary["excluded_abandoned_product_count"])
                    excluded_no_shop_count = excluded_no_valid_store_count
                    excluded_no_shop_people_count = excluded_no_valid_store_people_count
            except Exception:
                raw_opening_count = opening_count
                excluded_no_valid_store_count = 0
                excluded_no_valid_store_people_count = 0
                excluded_departed_count = 0
                excluded_departed_people_count = 0
                excluded_missing_erp_sku_count = 0
                excluded_abandoned_product_count = 0
                excluded_no_shop_count = 0
                excluded_no_shop_people_count = 0
        listed_count = len(listed_rows)
        unlisted_count = max(opening_count - listed_count, 0)
        sale_listed_count = len(sale_rows)
        shipped_unsold_count = sum(1 for r in details if r["listing_ship_time"] and not r["sale_shelf_time"])
        sale_without_ship_count = sum(1 for r in details if r["sale_shelf_time"] and not r["listing_ship_time"])
        wait_avg_hours = total_hours / opening_count if opening_count else 0
        sale_pressure_avg_hours = total_hours / sale_listed_count if sale_listed_count else 0
        ship_pressure_avg_hours = total_hours / listed_count if listed_count else 0
        sale_total_hours = sum(_to_float(r["sale_duration_hours"]) for r in sale_rows)
        sale_avg_hours = sale_total_hours / sale_listed_count if sale_listed_count else 0
        sale_days = [_to_float(r["sale_duration_days"]) for r in sale_rows]
        all_days = [_to_float(r["duration_days"]) for r in sorted_rows]
        sale_min_days = min(sale_days) if sale_days else None
        sale_max_days = max(sale_days) if sale_days else None
        min_days = sale_min_days
        max_days = max(all_days) if all_days else None
        generated = rows[0]["generated_at"] if rows else None
        return {
            "summary": {
                "raw_opening_count": raw_opening_count,
                "opening_count": opening_count,
                "opening_window_days": PH_OPENING_WINDOW_DAYS,
                "excluded_recent_days": PH_OPENING_EXCLUDE_RECENT_DAYS,
                "excluded_no_valid_store_count": excluded_no_valid_store_count,
                "excluded_no_valid_store_people_count": excluded_no_valid_store_people_count,
                "excluded_departed_count": excluded_departed_count,
                "excluded_departed_people_count": excluded_departed_people_count,
                "excluded_missing_erp_sku_count": excluded_missing_erp_sku_count,
                "excluded_abandoned_product_count": excluded_abandoned_product_count,
                "abandoned_label_sku_count": abandoned_label_sku_count,
                "abandoned_label_meta": abandoned_label_meta,
                "excluded_no_shop_count": excluded_no_shop_count,
                "excluded_no_shop_people_count": excluded_no_shop_people_count,
                "listed_count": listed_count,
                "unlisted_count": unlisted_count,
                "listed_rate": round(listed_count / opening_count, 4) if opening_count else 0,
                "unlisted_rate": round(unlisted_count / opening_count, 4) if opening_count else 0,
                "sale_rate": round(sale_listed_count / opening_count, 4) if opening_count else 0,
                "sale_listed_count": sale_listed_count,
                "shipped_unsold_count": shipped_unsold_count,
                "sale_without_ship_count": sale_without_ship_count,
                "total_hours": round(total_hours),
                "total_days": round(total_hours / 24, 1),
                "avg_hours": round(sale_pressure_avg_hours, 1),
                "avg_days": round(sale_pressure_avg_hours / 24, 1),
                "min_days": round(min_days, 1) if min_days is not None else None,
                "max_days": round(max_days, 1) if max_days is not None else None,
                "wait_avg_hours": round(wait_avg_hours, 1),
                "wait_avg_days": round(wait_avg_hours / 24, 1),
                "sale_pressure_avg_hours": round(sale_pressure_avg_hours, 1),
                "sale_pressure_avg_days": round(sale_pressure_avg_hours / 24, 1),
                "ship_pressure_avg_hours": round(ship_pressure_avg_hours, 1),
                "ship_pressure_avg_days": round(ship_pressure_avg_hours / 24, 1),
                "sale_total_hours": round(sale_total_hours),
                "sale_total_days": round(sale_total_hours / 24, 1),
                "sale_avg_hours": round(sale_avg_hours, 1),
                "sale_avg_days": round(sale_avg_hours / 24, 1),
                "sale_min_days": round(sale_min_days, 1) if sale_min_days is not None else None,
                "sale_max_days": round(sale_max_days, 1) if sale_max_days is not None else None,
                "generated_at": generated,
            },
            "top10": sorted_rows[:10],
            "details": sorted_rows[:500],
        }


def _ph_snapshot_date(value: Optional[Any] = None) -> date:
    if value is None:
        return datetime.now(CN_TZ).date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _ph_snapshot_json(value: Any, fallback: Any) -> str:
    payload = fallback if value is None else value
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def save_ph_listing_leadtime_snapshot(
    db: Session,
    payload: Dict[str, Any],
    *,
    snapshot_date: Optional[Any] = None,
    scope_key: str = "company",
    group_type: str = "ph",
) -> Dict[str, Any]:
    table = "mwkj2_ph_listing_leadtime_daily_snapshot"
    summary = dict((payload or {}).get("summary") or {})
    top10 = list((payload or {}).get("top10") or [])
    details = list((payload or {}).get("details") or [])
    snapshot_day = _ph_snapshot_date(snapshot_date)
    generated_at = datetime.now(CN_TZ).replace(tzinfo=None)
    params = {
        "snapshot_date": snapshot_day,
        "scope_key": scope_key or "company",
        "group_type": group_type or "ph",
        "opening_count": _to_int(summary.get("opening_count")),
        "listed_count": _to_int(summary.get("listed_count")),
        "unlisted_count": _to_int(summary.get("unlisted_count")),
        "listed_rate": round(_to_float(summary.get("listed_rate")), 4),
        "sale_listed_count": _to_int(summary.get("sale_listed_count")),
        "total_hours": _to_int(summary.get("total_hours")),
        "total_days": round(_to_float(summary.get("total_days")), 1),
        "avg_hours": round(_to_float(summary.get("avg_hours")), 1),
        "avg_days": round(_to_float(summary.get("avg_days")), 1),
        "min_days": None if summary.get("min_days") is None else round(_to_float(summary.get("min_days")), 1),
        "max_days": None if summary.get("max_days") is None else round(_to_float(summary.get("max_days")), 1),
        "summary_json": _ph_snapshot_json(summary, {}),
        "top10_json": _ph_snapshot_json(top10, []),
        "details_json": _ph_snapshot_json(details, []),
        "generated_at": generated_at,
    }
    columns = """
        snapshot_date, scope_key, group_type,
        opening_count, listed_count, unlisted_count, listed_rate, sale_listed_count,
        total_hours, total_days, avg_hours, avg_days, min_days, max_days,
        summary_json, top10_json, details_json, generated_at
    """
    values = """
        :snapshot_date, :scope_key, :group_type,
        :opening_count, :listed_count, :unlisted_count, :listed_rate, :sale_listed_count,
        :total_hours, :total_days, :avg_hours, :avg_days, :min_days, :max_days,
        :summary_json, :top10_json, :details_json, :generated_at
    """
    update_sql = """
        opening_count = :opening_count,
        listed_count = :listed_count,
        unlisted_count = :unlisted_count,
        listed_rate = :listed_rate,
        sale_listed_count = :sale_listed_count,
        total_hours = :total_hours,
        total_days = :total_days,
        avg_hours = :avg_hours,
        avg_days = :avg_days,
        min_days = :min_days,
        max_days = :max_days,
        summary_json = :summary_json,
        top10_json = :top10_json,
        details_json = :details_json,
        generated_at = :generated_at,
        updated_at = CURRENT_TIMESTAMP
    """
    dialect = db.get_bind().dialect.name if db.get_bind() is not None else ""
    if dialect == "mysql":
        db.execute(text(f"""
            INSERT INTO {table} ({columns})
            VALUES ({values})
            ON DUPLICATE KEY UPDATE
              opening_count = VALUES(opening_count),
              listed_count = VALUES(listed_count),
              unlisted_count = VALUES(unlisted_count),
              listed_rate = VALUES(listed_rate),
              sale_listed_count = VALUES(sale_listed_count),
              total_hours = VALUES(total_hours),
              total_days = VALUES(total_days),
              avg_hours = VALUES(avg_hours),
              avg_days = VALUES(avg_days),
              min_days = VALUES(min_days),
              max_days = VALUES(max_days),
              summary_json = VALUES(summary_json),
              top10_json = VALUES(top10_json),
              details_json = VALUES(details_json),
              generated_at = VALUES(generated_at),
              updated_at = CURRENT_TIMESTAMP
        """), params)
    elif dialect == "postgresql":
        db.execute(text(f"""
            INSERT INTO {table} ({columns})
            VALUES ({values})
            ON CONFLICT (snapshot_date, scope_key, group_type)
            DO UPDATE SET {update_sql}
        """), params)
    else:
        db.execute(text(f"""
            DELETE FROM {table}
             WHERE snapshot_date = :snapshot_date
               AND scope_key = :scope_key
               AND group_type = :group_type
        """), params)
        db.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({values})"), params)
    db.commit()
    return {
        "ok": True,
        "table": table,
        "snapshot_date": snapshot_day.isoformat(),
        "scope_key": params["scope_key"],
        "group_type": params["group_type"],
        "opening_count": params["opening_count"],
        "listed_count": params["listed_count"],
        "unlisted_count": params["unlisted_count"],
        "details_count": len(details),
    }


def run_ph_listing_leadtime_snapshot_job() -> Dict[str, Any]:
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
            raise RuntimeError("no active admin user for PH listing leadtime snapshot")
        payload = ph_listing_leadtime(
            group_type="ph",
            shop=None,
            current_user=admin_user,
            db=db,
        )
        opening_count = _to_int(((payload or {}).get("summary") or {}).get("opening_count"))
        if opening_count <= 0:
            raise RuntimeError("PH listing leadtime snapshot is empty; refusing to overwrite")
        result = save_ph_listing_leadtime_snapshot(db, payload, group_type="ph")
        print(f"[mwkj2-ph-listing-leadtime-snapshot] done: {result}")
        return result
    finally:
        db.close()


RESTOCK_SUGGESTION_TABLE = "restock_suggestion_daily_snapshot"
PUHUO_GRADE_SNAPSHOT_TABLE = "puhuo_listing_grade_snapshot"
RESTOCK_STAGE_ACTION_LOG_TABLE = "restock_stage_action_log"


def _active_listing_exists_sql(alias: str = "t") -> str:
    """只保留仍在售的 offer；本地 SKU 由后续唯一身份解析纠正。

    日快照可能早于领星配对修正，不能让旧 local_sku 覆盖当前 Listing 真值。
    shop + ASIN + Seller SKU 不唯一时，解析器仍会保持不可写。
    """
    return (
        f"EXISTS (SELECT 1 FROM listing la"
        f" JOIN amz_shop_list als ON als.sid = la.sid"
        f" WHERE als.Shop_Name = {alias}.shop"
        f" AND la.asin = {alias}.asin AND la.seller_sku = {alias}.seller_sku"
        f" AND la.status = '1' AND la.is_delete = '0')"
    )


def _live_offer_for_blank_local_sku_sql(alias: str = "t") -> str:
    """See the collaboration README for environment and data scope."""
    return (
        f"(COALESCE({alias}.local_sku, '') <> ''"
        f" OR EXISTS (SELECT 1 FROM fba_v2 lf"
        f"   WHERE lf.asin = {alias}.asin AND lf.seller_sku = {alias}.seller_sku)"
        f" OR EXISTS (SELECT 1 FROM sale_all ls"
        f"   WHERE ls.ASIN = {alias}.asin AND ls.MSKU = {alias}.seller_sku"
        f"   AND ls.order_time >= DATE_SUB(CURDATE(), INTERVAL 90 DAY)))"
    )


def _active_grade_listing_exists_sql(alias: str = "pg") -> str:
    """Only expose grade snapshot rows that still resolve to the same active offer."""
    return (
        f"EXISTS (SELECT 1 FROM listing la"
        f" WHERE la.sid = {alias}.sid AND la.asin = {alias}.asin"
        f" AND la.seller_sku = {alias}.seller_sku"
        f" AND (COALESCE({alias}.local_sku, '') = '' OR la.local_sku = {alias}.local_sku)"
        f" AND la.status = '1' AND la.is_delete = '0')"
    )


def _empty_restock_suggestions(compact: bool = False) -> Dict[str, Any]:
    return {
        "snapshotDate": None,
        "generatedAt": None,
        "rows": [],
        "summary": {
            "skuCount": 0,
            "needProcessSku": 0,
            "stockoutRiskSku": 0,
            "suggestedTotalQty": 0,
            "suggestedAirQty": 0,
            "suggestedKahangQty": 0,
            "suggestedSeaQty": 0,
            "monthProfitImpact": 0,
        },
        "filterOptions": {"shops": [], "operators": [], "teams": [], "dates": []},
        "gradeSnapshotDate": None,
        "gradeRows": [],
        "actionLogs": [],
        "latestActionLogs": [],
        "gradeChangeLogs": [],
        "resultMeta": {
            "limit": 0,
            "restockTotal": 0,
            "gradeTotal": 0,
            "restockReturned": 0,
            "gradeReturned": 0,
            "truncated": False,
            "compact": compact,
        },
    }


def _iter_restock_chunks(values: List[Any], size: int = 400):
    for i in range(0, len(values), size):
        yield i // size, values[i:i + size]


def _attach_restock_images(conn, rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    for row in rows:
        row["image_url"] = ""
        row["current_product_name"] = ""

    
    local_skus = sorted({str(r.get("resolved_local_sku") or r.get("local_sku") or "").strip() for r in rows} - {""})
    product_by_local_sku: Dict[str, Dict[str, Any]] = {}
    for chunk_index, chunk in _iter_restock_chunks(local_skus):
        params: Dict[str, Any] = {}
        sku_clause = _in_clause(chunk, params, f"restockpicsku{chunk_index}_")
        product_rows = conn.execute(text(f"""
            SELECT p.sku, p.product_name, p.pic_url
            FROM productList p
            INNER JOIN (
                SELECT sku, MAX(id) AS max_id
                FROM productList
                WHERE sku IN ({sku_clause})
                GROUP BY sku
            ) latest ON latest.max_id = p.id
        """), params).mappings().all()
        for item in product_rows:
            product_by_local_sku[str(item.get("sku") or "").strip()] = item

    missing_rows = []
    for row in rows:
        local_sku = str(row.get("resolved_local_sku") or row.get("local_sku") or "").strip()
        product = product_by_local_sku.get(local_sku, {})
        image_url = product.get("pic_url") or ""
        row["image_url"] = image_url
        row["current_product_name"] = product.get("product_name") or ""
        if not image_url and all(str(row.get(key) or "").strip() for key in ("shop", "asin", "seller_sku")):
            missing_rows.append(row)
    if not missing_rows:
        return

    keys = sorted({tuple(str(r.get(key) or "").strip() for key in ("shop", "asin", "seller_sku")) for r in missing_rows})

    images_by_key: Dict[tuple, List[str]] = {}
    for chunk_index, chunk in _iter_restock_chunks(keys, 250):
        params = {}
        key_clause_parts = []
        for i, (shop_name, asin, seller_sku) in enumerate(chunk):
            shop_key = f"restockpicshop{chunk_index}_{i}"
            asin_key = f"restockpicasin{chunk_index}_{i}"
            seller_key = f"restockpicseller{chunk_index}_{i}"
            params[shop_key] = shop_name
            params[asin_key] = asin
            params[seller_key] = seller_sku
            key_clause_parts.append(f"(:{shop_key}, :{asin_key}, :{seller_key})")
        listing_rows = conn.execute(text(f"""
            SELECT s.Shop_Name AS shop, l.asin, l.seller_sku, l.small_image_url
            FROM listing l
            JOIN amz_shop_list s ON s.sid = l.sid
            WHERE (s.Shop_Name, l.asin, l.seller_sku) IN ({','.join(key_clause_parts)})
              AND l.status = '1' AND l.is_delete = '0'
        """), params).mappings().all()
        for item in listing_rows:
            key = tuple(str(item.get(field) or "").strip() for field in ("shop", "asin", "seller_sku"))
            images_by_key.setdefault(key, []).append(item.get("small_image_url") or "")

    for row in missing_rows:
        key = tuple(str(row.get(field) or "").strip() for field in ("shop", "asin", "seller_sku"))
        images = images_by_key.get(key, [])
        
        row["image_url"] = images[0] if len(images) == 1 else ""


def _attach_restock_sids(
    conn,
    rows: List[Dict[str, Any]],
    sid_filter: Optional[List[str]] = None,
) -> None:
    """用当前在售 listing 为旧备货快照补 SID；有歧义时保持为空而不猜测。"""
    for row in rows:
        row["resolved_sid"] = ""
    if sid_filter == []:
        return

    keys = sorted({
        (
            str(row.get("shop") or "").strip(),
            str(row.get("asin") or "").strip(),
            str(row.get("seller_sku") or "").strip(),
        )
        for row in rows
        if str(row.get("shop") or "").strip()
        and str(row.get("asin") or "").strip()
        and str(row.get("seller_sku") or "").strip()
    })
    if not keys:
        return

    candidates_by_base: Dict[Tuple[str, str, str], set] = {}
    candidates_by_exact: Dict[Tuple[str, str, str, str], set] = {}
    for chunk_index, chunk in _iter_restock_chunks(keys, 1000):
        params: Dict[str, Any] = {}
        tuples = []
        for i, (shop_name, asin, seller_sku) in enumerate(chunk):
            shop_key = f"restocksidshop{chunk_index}_{i}"
            asin_key = f"restocksidasin{chunk_index}_{i}"
            seller_key = f"restocksidseller{chunk_index}_{i}"
            params[shop_key] = shop_name
            params[asin_key] = asin
            params[seller_key] = seller_sku
            tuples.append(f"(:{shop_key}, :{asin_key}, :{seller_key})")
        sid_scope = _sid_in_clause(
            sid_filter,
            params,
            "l.sid",
            f"restocksidscope{chunk_index}_",
        )
        identity_rows = conn.execute(text(f"""
            SELECT s.Shop_Name AS shop, l.sid, l.asin, l.seller_sku, l.local_sku
            FROM listing l
            JOIN amz_shop_list s ON s.sid = l.sid
            WHERE l.status = '1' AND l.is_delete = '0'
              AND (s.Shop_Name, l.asin, l.seller_sku) IN ({','.join(tuples)})
              {sid_scope}
        """), params).mappings().all()
        for item in identity_rows:
            base = (
                str(item.get("shop") or "").strip(),
                str(item.get("asin") or "").strip(),
                str(item.get("seller_sku") or "").strip(),
            )
            local_sku = str(item.get("local_sku") or "").strip()
            sid = str(item.get("sid") or "").strip()
            if not all(base) or not sid:
                continue
            identity = (sid, local_sku)
            candidates_by_base.setdefault(base, set()).add(identity)
            candidates_by_exact.setdefault((*base, local_sku), set()).add(identity)

    for row in rows:
        base = (
            str(row.get("shop") or "").strip(),
            str(row.get("asin") or "").strip(),
            str(row.get("seller_sku") or "").strip(),
        )
        local_sku = str(row.get("local_sku") or "").strip()
        exact_candidates = (
            candidates_by_exact.get((*base, local_sku), set()) if local_sku else set()
        )
        candidates = exact_candidates or candidates_by_base.get(base, set())
        if len(candidates) == 1:
            resolved_sid, resolved_local_sku = next(iter(candidates))
            row["resolved_sid"] = resolved_sid
            row["resolved_local_sku"] = resolved_local_sku


def _attach_inactive_execution_offer_ids(conn, rows, sid_filter):
    """Resolve display identity for exact, undeleted inactive offers; never grant writes."""
    from sqlalchemy import bindparam
    pending = [row for row in rows if not row.get("resolved_sid")]
    keys = sorted({tuple(str(row.get(key) or "").strip() for key in
                         ("shop", "asin", "seller_sku", "local_sku")) for row in pending})
    keys = [key for key in keys if all(key)]
    if not keys or sid_filter == []:
        return
    found = {}
    for chunk_index, chunk in _iter_restock_chunks(keys, 1000):
        params = dict(identities=chunk)
        scope = _sid_in_clause(sid_filter, params, "l.sid", f"inactiveexecsid{chunk_index}_")
        statement = text(f"""
            SELECT s.Shop_Name AS shop, l.sid, l.asin, l.seller_sku, l.local_sku
            FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
            WHERE l.status='0' AND l.is_delete='0'
              AND (s.Shop_Name,l.asin,l.seller_sku,l.local_sku) IN :identities {scope}
        """).bindparams(bindparam("identities", expanding=True))
        for item in conn.execute(statement, params).mappings():
            key = tuple(str(item.get(field) or "").strip() for field in
                        ("shop", "asin", "seller_sku", "local_sku"))
            found.setdefault(key, set()).add(str(item["sid"]))
    for row in pending:
        key = tuple(str(row.get(field) or "").strip() for field in
                    ("shop", "asin", "seller_sku", "local_sku"))
        sids = found.get(key, set())
        if len(sids) == 1:
            row.update(resolved_sid=next(iter(sids)), resolved_listing_status="0")


def _attach_restock_first_available(
    conn,
    rows: List[Dict[str, Any]],
    snapshot_date: str,
) -> None:
    """用 FBA 每日历史补权威首次可售日；只查候选身份，不扫描全表。"""
    targets = [
        {**row, "sid": row.get("resolved_sid") or row.get("sid")}
        for row in rows
        if not row.get("listing_shelf_time")
    ]
    first_available = fetch_first_available_dates(conn, targets, as_of_date=snapshot_date, use_cache=True)
    end_date = _parse_date_param(snapshot_date) or date.today()
    for row in rows:
        key = first_available_key({**row, "sid": row.get("resolved_sid") or row.get("sid")})
        first_date = _parse_date_param(first_available.get(key))
        if first_date is None:
            continue
        row["listing_shelf_time"] = _fmt_date(first_date)
        row["listing_days"] = max((end_date - first_date).days + 1, 1)


def _attach_restock_listing_age(conn, rows: List[Dict[str, Any]], snapshot_date: str) -> None:
    asins = sorted({str(r.get("asin") or "").strip() for r in rows if str(r.get("asin") or "").strip()})
    shops = sorted({str(r.get("shop") or "").strip() for r in rows if str(r.get("shop") or "").strip()})
    if not asins:
        return
    params: Dict[str, Any] = {}
    asin_clause = _in_clause(asins, params, "restockageasin")
    shop_clause = ""
    if shops:
        shop_clause = f" AND n.shop_name IN ({_in_clause(shops, params, 'restockageshop')})"
    try:
        age_rows = conn.execute(text(f"""
            SELECT n.asin,
                   n.shop_name,
                   n.msk,
                   MIN(DATE(n.shelf_time)) AS shelf_time,
                   MIN(DATE(n.listing_time)) AS listing_time
            FROM new_arrival_monitoring_history n
            WHERE n.shelf_time IS NOT NULL
              AND n.asin IN ({asin_clause})
              {shop_clause}
            GROUP BY n.asin, n.shop_name, n.msk
        """), params).mappings().all()
    except SQLAlchemyError:
        return

    by_shop: Dict[tuple, Dict[str, Any]] = {}
    for r in age_rows:
        asin = str(r.get("asin") or "").strip()
        shop = str(r.get("shop_name") or "").strip()
        if not asin:
            continue
        item = {
            "shelf_time": _fmt_date(r.get("shelf_time")) if r.get("shelf_time") else "",
            "listing_time": _fmt_date(r.get("listing_time")) if r.get("listing_time") else "",
        }
        seller_sku = str(r.get("msk") or "").strip()
        if shop and seller_sku:
            by_shop[(asin, shop, seller_sku)] = item

    end_date = _parse_date_param(snapshot_date) or date.today()
    for row in rows:
        asin = str(row.get("asin") or "").strip()
        shop = str(row.get("shop") or "").strip()
        seller_sku = str(row.get("seller_sku") or "").strip()
        hit = by_shop.get((asin, shop, seller_sku))
        if not hit:
            continue
        shelf_time = hit.get("shelf_time") or ""
        row["listing_shelf_time"] = shelf_time
        row["listing_listing_time"] = hit.get("listing_time") or ""
        shelf_date = _parse_date_param(shelf_time)
        if shelf_date and shelf_date <= end_date:
            row["listing_days"] = max((end_date - shelf_date).days + 1, 1)
        else:
            row.pop("listing_shelf_time", None)


def _restock_payload(value: Any) -> Dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    try:
        return json.loads(value)
    except Exception:
        return {}


def _restock_nullable_number(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception:
        return None


def _restock_effective_qty(row: Dict[str, Any], ops_col: str, system_col: str) -> int:
    raw = row.get(ops_col)
    if raw is None:
        raw = row.get(system_col)
    return _to_int(raw)


def _restock_round1(value: Any) -> Optional[float]:
    n = _restock_nullable_number(value)
    return None if n is None else round(n, 1)


def _restock_large_image(url: Any) -> str:
    import re
    text_url = str(url or "").strip()
    if not text_url.lower().startswith(("http://", "https://")):
        return ""
    return re.sub(r"\._[^/.]+_\.(jpg|jpeg|png|webp)$", r".\1", text_url, flags=re.I)


def _restock_risk(row: Dict[str, Any]) -> str:
    available = _restock_nullable_number(row.get("fba_available"))
    days = _restock_nullable_number(row.get("stock_days"))
    if available is None or not math.isfinite(available):
        return "unknown"
    if available <= 0:
        return "oos"
    if days is None or not math.isfinite(days):
        return "unknown"
    if days < 7:
        return "critical"
    if days < 15:
        return "warning"
    if days < 30:
        return "watch"
    return "safe"


def _restock_post_suggestion_days(row: Dict[str, Any]) -> Optional[float]:
    rate = _to_float(row.get("daily_sales"))
    if rate <= 0:
        return None
    total_qty = (
        _to_float(row.get("fba_available"))
        + _to_float(row.get("fba_reserved"))
        + _to_float(row.get("local_stock"))
        + _to_float(row.get("purchasing_qty"))
        + _to_float(row.get("inbound_air"))
        + _to_float(row.get("inbound_sea"))
        + _restock_effective_qty(row, "ops_suggested_air_qty", "suggested_air_qty")
        + _restock_effective_qty(row, "ops_suggested_kahang_qty", "suggested_kahang_qty")
        + _restock_effective_qty(row, "ops_suggested_sea_qty", "suggested_sea_qty")
    )
    return round(total_qty / rate, 1)


def _normalize_restock_suggestion_row(row: Dict[str, Any]) -> Dict[str, Any]:
    from restock_board.execution_advice import execution_fields
    from restock_board.feedback_revision import feedback_version
    from restock_board.snapshot_profit import snapshot_profit_fields
    payload = _restock_payload(row.get("payload_json"))
    input_air = _restock_effective_qty(row, "ops_suggested_air_qty", "suggested_air_qty")
    input_kahang = _restock_effective_qty(row, "ops_suggested_kahang_qty", "suggested_kahang_qty")
    input_sea = _restock_effective_qty(row, "ops_suggested_sea_qty", "suggested_sea_qty")
    image_url = row.get("image_url") or ""
    has_ops_advice = row.get("ops_updated_at") is not None
    return {
        **execution_fields(row),
        "id": _to_int(row.get("id")),
        "source": "restock_snapshot",
        "canSave": _to_int(row.get("id")) > 0,
        "sid": str(row.get("resolved_sid") or row.get("sid") or ""),
        "snapshotDate": _fmt_date(row.get("snapshot_date")),
        "generatedAt": _fmt_dt(row.get("generated_at")),
        "opsUpdatedAt": _fmt_dt(row.get("ops_updated_at")),
        "feedbackVersion": feedback_version(row),
        "shop": row.get("shop") or "",
        "operator": row.get("operator_name") or "",
        "asin": row.get("asin") or "",
        "sku": row.get("seller_sku") or "",
        "localSku": row.get("resolved_local_sku") or row.get("local_sku") or "",
        "imageUrl": image_url,
        "largeImageUrl": _restock_large_image(image_url),
        "grade": row.get("grade") or "",
        "listingTime": row.get("listing_listing_time") or "",
        "shelfTime": row.get("listing_shelf_time") or "",
        "listingDays": _to_int(row.get("listing_days")),
        "seasonalFlag": payload.get("costume") or payload.get("seasonalFlag") or "",
        "name": row.get("current_product_name") or row.get("product_name") or row.get("english_name") or "",
        "englishName": row.get("english_name") or "",
        "category": row.get("category") or "",
        "price": _to_float(row.get("price_amount")),
        "s7": _to_int(row.get("sales_7d")),
        "s14": _to_int(row.get("sales_14d")),
        "s30": _to_int(row.get("sales_30d")),
        "s90": _to_int(row.get("sales_90d")),
        "rate": _to_float(row.get("daily_sales")),
        "rateSource": payload.get("rateSrc") or "",
        "rateWindow": payload.get("rateWindow") or "",
        "fba": _to_int(row.get("fba_available")),
        "reserved": _to_int(row.get("fba_reserved")),
        "local": _to_int(row.get("local_stock")),
        "buying": _to_int(row.get("purchasing_qty")),
        "airTransit": _to_int(row.get("inbound_air")),
        "seaTransit": _to_int(row.get("inbound_sea")),
        "stockDays": _restock_nullable_number(row.get("stock_days")),
        "stockAirDays": _restock_round1(payload.get("covAir")),
        "totalDays": _restock_nullable_number(row.get("total_stock_days")),
        "method": row.get("restock_method") or "",
        "suggestAir": _to_int(row.get("suggested_air_qty")),
        "suggestKahang": _to_int(row.get("suggested_kahang_qty")),
        "suggestSea": _to_int(row.get("suggested_sea_qty")),
        "suggestTotal": _to_int(row.get("suggested_total_qty")),
        "inputSuggestAir": input_air,
        "inputSuggestKahang": input_kahang,
        "inputSuggestSea": input_sea,
        "inputSuggestTotal": input_air + input_kahang + input_sea,
        "localAir": _to_int(payload.get("localAir")),
        "localKahang": _to_int(payload.get("localKahang")),
        "localSea": _to_int(payload.get("localSea")),
        "buyAir": _to_int(payload.get("buyAir")),
        "buyKahang": _to_int(payload.get("buyKahang")),
        "buySea": _to_int(payload.get("buySea")),
        "planShipDateText": row.get("plan_ship_date_text") or "",
        "planEtaDateText": row.get("plan_eta_date_text") or "",
        "inboundAirShipDate": row.get("inbound_air_ship_date") or "",
        "inboundAirEtaDate": row.get("inbound_air_eta_date") or "",
        "inboundSeaShipDate": row.get("inbound_sea_ship_date") or "",
        "inboundSeaEtaDate": row.get("inbound_sea_eta_date") or "",
        
        "planAirQty": _restock_nullable_number(payload.get("planAirQty")),
        "planSeaQty": _restock_nullable_number(payload.get("planSeaQty")),
        "purchasePlanQty": _to_int(payload.get("purchasePlanQty")),
        "operatorAdvice": (row.get("ops_actual_advice") or "") if has_ops_advice else (payload.get("operatorAdvice") or ""),
        "postSuggestionDays": _restock_post_suggestion_days(row),
        "profitCny": _restock_nullable_number(row.get("unit_profit_cny")),
        "monthProfit": _restock_nullable_number(row.get("month_profit_cny")),
        "cartonWeight": _to_int(row.get("carton_weight_g")),
        "marginSource": payload.get("profitSrc") or "",
        "airSaving": _restock_nullable_number(row.get("air_saving_cny")),
        "seaSaving": _restock_nullable_number(row.get("sea_saving_cny")),
        "trend": row.get("trend") or "",
        "tier": row.get("tier") or "",
        "risk": _restock_risk(row),
        **snapshot_profit_fields(row, payload),
    }


def _attach_purchase_plans(conn, rows: List[Dict[str, Any]]) -> None:
    """给行挂最新有效领星采购计划(erp_purchase_plans,按 localSku 匹配)。
    用于今日清单"运营已提交采购计划"的自动带入/预填:每 SKU 取近 60 天、非作废(status<>-3)、
    create_time 最新一条,写入 planSn/planQty/planTime/planCreator/planStatus。"""
    skus = sorted({(r.get("localSku") or "").strip() for r in rows if (r.get("localSku") or "").strip()})
    if not skus:
        return
    plan_by_sku: Dict[str, Any] = {}
    CHUNK = 500
    for i in range(0, len(skus), CHUNK):
        chunk = skus[i:i + CHUNK]
        params: Dict[str, Any] = {}
        in_ph = _in_clause(chunk, params, "psku")
        for r in conn.execute(text(f"""
            SELECT sku, plan_sn, quantity_plan, create_time, creator_real_name, status_text
            FROM erp_purchase_plans
            WHERE sku IN ({in_ph}) AND status <> -3
              AND create_time >= DATE_SUB(CURDATE(), INTERVAL 60 DAY)
            ORDER BY sku, create_time DESC
        """), params).mappings().all():
            plan_by_sku.setdefault(
                str(r["sku"] or "").strip().casefold(), r
            )  
    for r in rows:
        pp = plan_by_sku.get(
            str(r.get("localSku") or "").strip().casefold()
        )
        if pp:
            
            r["planEvidenceScope"] = "local_sku"
            r["planOfferAttribution"] = False
            r["planSn"] = pp["plan_sn"] or ""
            r["planQty"] = _to_int(pp["quantity_plan"])
            r["planTime"] = _fmt_dt(pp["create_time"]) or ""
            r["planCreator"] = pp["creator_real_name"] or ""
            r["planStatus"] = pp["status_text"] or ""


def _variant_parent_map(conn, sids) -> Dict[Tuple[str, str], str]:
    """Resolve only same-store parent relations within the candidate SID scope."""
    from restock_board.listing_groups import parent_identity_map
    sids = sorted({str(sid).strip() for sid in sids if str(sid).strip() not in ("", "0")})
    if not sids:
        return {}
    params = {}
    scope = _in_clause(sids, params, "variant_sid")
    rows = conn.execute(text(f"""
        SELECT DISTINCT sid, asin, parent_asin
        FROM listing
        WHERE sid IN ({scope}) AND asin <> ''
          AND COALESCE(is_delete, '0') <> '1'
    """), params).mappings().all()
    return parent_identity_map(rows)


def _attach_variant_parent(conn, *row_lists: List[Dict[str, Any]]) -> None:
    """给队列候选挂父 ASIN,供排序把同一父的变体聚在一起。

    拿不到就不挂:变体聚拢是排序优化,不该让 listing 表故障拖垮整个队列。
    """
    try:
        mapping = _variant_parent_map(conn, (
            row.get("sid") or "" for rows in row_lists for row in rows
        ))
    except SQLAlchemyError:
        return
    for rows in row_lists:
        for row in rows:
            parent = mapping.get((str(row.get("sid") or "").strip(),
                                  str(row.get("asin") or "").strip().upper()))
            if parent:
                row["variantParent"] = parent



_RECEIVING_STATS_CACHE: Dict[str, tuple] = {}


def _receiving_stats_for_sids(conn, sids: List[str]) -> Dict[str, tuple]:
    """按店铺(sid)推断「到仓后入库要多久」:近 180 天 fba_history 里
    in_stocking(入库中)>0 的**连续天数段**,每段≈一批货的入库耗时。

    诚实口径:
    - 剔除左截断段(段首=查询窗口首日,可能更早就开始)和进行中段(段尾在
      昨天及以后,还没入库完),两者都会把均值拉偏。
    - 样本 <5 段的店不出数 —— 宁可不显示,不能拿两三票冒充「平均」。
    """
    today = date.today()
    wanted = sorted({s for s in sids if s})
    missing = [s for s in wanted if _RECEIVING_STATS_CACHE.get(s, (None,))[0] != today]
    if missing:
        params: Dict[str, Any] = {}
        sid_ph = _in_clause(missing, params, "rcvsid")
        day_rows = conn.execute(text(f"""
            SELECT DISTINCT sid, asin, msku, DATE(time) AS d
            FROM fba_history
            WHERE sid IN ({sid_ph})
              AND time >= DATE_SUB(CURDATE(), INTERVAL 181 DAY)
              AND CAST(in_stocking AS UNSIGNED) > 0
            ORDER BY sid, asin, msku, d
        """), params).all()
        window_first = today - timedelta(days=181)
        runs_by_sid: Dict[str, List[tuple]] = {s: [] for s in missing}
        run_key, run_first, run_last = None, None, None
        def _close_run():
            if run_key is not None:
                runs_by_sid.setdefault(run_key[0], []).append((run_first, run_last))
        for sid_v, asin, msku, d in day_rows:
            k = (str(sid_v or ""), asin, msku)
            if k == run_key and (d - run_last).days == 1:
                run_last = d
            else:
                _close_run()
                run_key, run_first, run_last = k, d, d
        _close_run()
        for s in missing:
            lens = [
                (last - first).days + 1
                for first, last in runs_by_sid.get(s, [])
                if first > window_first and last < today - timedelta(days=1)
            ]
            if len(lens) >= 5:
                _RECEIVING_STATS_CACHE[s] = (today, round(sum(lens) / len(lens), 1), len(lens))
            else:
                _RECEIVING_STATS_CACHE[s] = (today, None, len(lens))
    return {
        s: _RECEIVING_STATS_CACHE[s][1:]
        for s in wanted
        if s in _RECEIVING_STATS_CACHE and _RECEIVING_STATS_CACHE[s][1] is not None
    }


def _attach_fba_inbound_state(conn, rows: List[Dict[str, Any]], *, include_receiving_stats: bool = True) -> None:
    """See the collaboration README for environment and data scope."""
    from restock_board.queries import normalize_offer_key

    keys = {
        normalize_offer_key(r.get("sid"), r.get("asin"), r.get("sku"))
        for r in rows
        if all(str(r.get(k) or "").strip() for k in ("sid", "asin", "sku"))
    }
    if not keys:
        return
    params: Dict[str, Any] = {}
    pairs = sorted(keys)
    ph = []
    for i, (sid, asin, sku) in enumerate(pairs):
        params[f"fi{i}"] = sid
        params[f"fa{i}"] = asin
        params[f"fs{i}"] = sku
        ph.append(f"(:fi{i}, :fa{i}, :fs{i})")
    state: Dict[tuple, Dict[str, int]] = {}
    try:
        for r in conn.execute(text(f"""
            SELECT l.sid AS target_sid, l.asin AS target_asin,
                   l.seller_sku AS target_sku,
                   SUM(COALESCE(f.afn_inbound_working_quantity, 0))   AS working,
                   SUM(COALESCE(f.afn_inbound_shipped_quantity, 0))   AS shipped,
                   SUM(COALESCE(f.afn_inbound_receiving_quantity, 0)) AS receiving
            FROM (
                SELECT DISTINCT sid, asin, seller_sku
                FROM listing
                WHERE (sid, asin, seller_sku) IN ({','.join(ph)})
            ) l
            INNER JOIN amz_shop_list s ON s.sid = l.sid
            INNER JOIN fba_v2 f
              ON f.asin = l.asin AND f.seller_sku = l.seller_sku
             AND FIND_IN_SET(
                   REPLACE(TRIM(s.Shop_Name), ' ', ''),
                   REPLACE(f.seller_group_name, ' ', '')
                 ) > 0
            GROUP BY l.sid, l.asin, l.seller_sku
        """), params).mappings().all():
            state[normalize_offer_key(r["target_sid"], r["target_asin"], r["target_sku"])] = {
                "working": _to_int(r["working"]),
                "shipped": _to_int(r["shipped"]),
                "receiving": _to_int(r["receiving"]),
            }
    except SQLAlchemyError:
        return  

    try:
        receiving_stats = _receiving_stats_for_sids(
            conn, [str(r.get("sid") or "").strip() for r in rows]
        ) if include_receiving_stats else {}
    except SQLAlchemyError:
        receiving_stats = {}  

    for r in rows:
        hit = state.get(
            normalize_offer_key(r.get("sid"), r.get("asin"), r.get("sku"))
        )
        stat = receiving_stats.get(str(r.get("sid") or "").strip())
        if stat is not None:
            r["fbaInboundAvgReceivingDays"] = stat[0]
            r["fbaInboundReceivingSamples"] = stat[1]
        if hit is None:
            continue
        r["fbaInboundWorking"] = hit["working"]
        r["fbaInboundShipped"] = hit["shipped"]
        r["fbaInboundReceiving"] = hit["receiving"]


def _attach_shipping_plans(
    conn, rows: List[Dict[str, Any]], *, include_unverified: bool = True,
) -> None:
    """给行挂发货链路证据(sku_details JOIN shipping_process,按 localSku + 店铺匹配)。

    口径来自 mwkj2 `docs/26_备货系统逻辑详解.md` §5.1/§5.3/§5.4,**按状态判定而不是时间窗口**:

      ① planned   PENDING  + actual=0   货还在本地仓,已被计划占用
      ② destocked PENDING  + actual>0   仓库已下架,物流审批未结束
      ③ transit   APPROVED + actual>0 且 预计到达 > 今天   预计在途
      ④ arrival_due 已到预计日期,短期等待核实到货；receipt_missing 长期超期且无接收证据。
      ⑤ received_inferred 单票同 FNSKU 库存变化支持全量接收，仅展示推断、不自动记账。

    刻意不设 60 天窗口:海派时效 60 天,55 天前发出的货仍在路上,窗口会把它判成"没有在途"。
    CANCELED / REJECTED 直接排除 —— 取消的计划不是证据。
    """
    keys = {((r.get("localSku") or "").strip(), (r.get("shop") or "").strip())
            for r in rows if (r.get("localSku") or "").strip() and (r.get("shop") or "").strip()}
    if not keys:
        return
    skus = sorted({k[0] for k in keys})
    _today = date.today()
    receipt_targets = [{
        "sid": r.get("sid"), "asin": r.get("asin"), "seller_sku": r.get("sku"),
        "shop": r.get("shop"), "local_sku": r.get("localSku"),
    } for r in rows if all(r.get(k) for k in ("sid", "asin", "sku", "shop", "localSku"))]
    
    receipt_evidence = fetch_shipping_receipt_evidence(conn, receipt_targets) if include_unverified and receipt_targets else {}
    sources_by_key: Dict[tuple, List[Dict[str, Any]]] = {}
    CHUNK = 500
    for i in range(0, len(skus), CHUNK):
        chunk = skus[i:i + CHUNK]
        params: Dict[str, Any] = {}
        in_ph = _in_clause(chunk, params, "shsku")
        for r in conn.execute(text(f"""
            SELECT sd.sku_code, sd.delivery_store, sd.serial_number, sd.plan_quantity,
                   sd.actual_quantity, sd.delivery_date, sd.transport_channel, sd.initiator, sd.fnsku,
                   sp.status, sp.transport_mode, sp.end_time
            FROM sku_details sd
            LEFT JOIN shipping_process sp ON sp.serial_number = sd.serial_number
            WHERE sd.sku_code IN ({in_ph})
              AND (sp.status IS NULL OR sp.status NOT IN ('CANCELED', 'REJECTED'))
            ORDER BY sd.sku_code, sd.delivery_store, sd.delivery_date DESC
        """), params).mappings().all():
            key = (str(r["sku_code"] or "").strip().casefold(), str(r["delivery_store"] or "").strip().casefold())
            sources_by_key.setdefault(key, []).append(dict(r))

    for target in rows:
        local_sku = str(target.get("localSku") or "").strip().casefold()
        shop = str(target.get("shop") or "").strip().casefold()
        bucket = {}
        for r in sources_by_key.get((local_sku, shop), []):
            store = str(r["delivery_store"] or "")
            fnsku = str(r.get("fnsku") or "").strip()
            evidence = receipt_evidence.get((shop, local_sku, fnsku.casefold()))
            if evidence and any(
                str(evidence.get(source) or "").strip().casefold() != str(target.get(field) or "").strip().casefold()
                for source, field in (("sid", "sid"), ("asin", "asin"), ("seller_sku", "sku"))
            ):
                evidence = None
            kind = _ship_mode_kind(str(r["transport_mode"] or ""), str(r["transport_channel"] or ""))
            progress = classify_shipping_progress(
                status=r["status"],
                actual_qty=r["actual_quantity"],
                plan_qty=r["plan_quantity"],
                delivery_date=r["delivery_date"],
                approved_at=r["end_time"],
                transport_mode=str(r["transport_mode"] or ""),
                transport_channel=str(r["transport_channel"] or ""),
                shop=store,
                as_of_date=_today,
                serial_number=str(r["serial_number"] or ""),
                fnsku=fnsku,
                receipt_evidence=evidence,
            )
            stage, qty = progress["stage"], progress["qty"]
            if qty <= 0 or stage in ("canceled", "rejected"):
                continue
            if not include_unverified and stage not in ("transit", "destocked", "planned"):
                continue  
            bucket.setdefault(stage, {  
                "label": progress["label"],
                "qty": qty,
                "date": _fmt_date(r["delivery_date"]) or "",
                "serial": r["serial_number"] or "",
                "channel": r["transport_channel"] or "",
                "mode": r["transport_mode"] or "",
                "store": store,
                "initiator": r["initiator"] or "",
                "eta": progress["eta"] or "",
                "date_basis": progress["date_basis"],
                "kind": kind,
                **({"receipt": progress["receipt"]} if progress.get("receipt") else {}),
            })
        if not bucket:
            continue
        r = target
        
        
        r["shipEvidenceScope"] = "shop_local_sku"
        r["shipOfferAttribution"] = False
        r["shipStages"] = [
            {"stage": s, **bucket[s]}
            for s in ("transit", "arrival_due", "receipt_missing", "destocked", "planned", "unknown", "received_inferred")
            if s in bucket
        ]
        
        head = r["shipStages"][0]
        r["shipQty"] = head["qty"]
        r["shipDate"] = head["date"]
        r["shipStore"] = head["store"]
        r["shipChannel"] = head["channel"]
        r["shipInitiator"] = head["initiator"]
        r["shipSerial"] = head["serial"]
        r["shipStage"] = head["stage"]
        r["shipStageLabel"] = head["label"]
        r["shipEta"] = head["eta"]
        
        r["shipArrived"] = False


def _normalize_grade_snapshot_row(row: Dict[str, Any]) -> Dict[str, Any]:
    restock_id = _to_int(row.get("restock_id"))
    payload = _restock_payload(row.get("payload_json"))
    
    
    restock_rate = _to_float(row.get("r_daily_sales"))
    sales_rate = restock_rate if restock_rate > 0 else _to_float(row.get("sales_90d_per_day"))
    fba_available = _to_int(row.get("fba_available"))
    in_transit = _to_int(row.get("in_transit"))
    stock_days = (round(fba_available / sales_rate, 1) if sales_rate > 0 else None)
    total_days = (round((fba_available + in_transit) / sales_rate, 1) if sales_rate > 0 else None)
    input_air = _restock_effective_qty(row, "ops_suggested_air_qty", "suggested_air_qty")
    input_kahang = _restock_effective_qty(row, "ops_suggested_kahang_qty", "suggested_kahang_qty")
    input_sea = _restock_effective_qty(row, "ops_suggested_sea_qty", "suggested_sea_qty")
    image_url = row.get("image_url") or ""
    has_ops_advice = row.get("ops_updated_at") is not None
    new_arrival_shelf_time = row.get("listing_shelf_time") or row.get("listing_listing_time")
    shelf_time = new_arrival_shelf_time or row.get("shelf_date")
    listing_days = None if new_arrival_shelf_time else row.get("rating_days")
    if listing_days in (None, ""):
        listing_days = row.get("listing_days")
    if (listing_days in (None, "", 0)) and shelf_time:
        snapshot_day = _parse_date_param(_fmt_date(row.get("snapshot_date"))) or date.today()
        shelf_day = _parse_date_param(_fmt_date(shelf_time))
        if shelf_day:
            listing_days = max((snapshot_day - shelf_day).days + 1, 1)
    return {
        "id": restock_id,
        "gradeSnapshotId": _to_int(row.get("id")),
        "sid": str(row.get("sid") or ""),
        "source": "grade_snapshot",
        **({"executionAdvice": None, "executionAdviceStatus": "not_generated",
            "executionAdviceNote": "缺少匹配的备货快照；数据维护：该商品目前仅有等级数据，未匹配同一店铺、ASIN、Amazon SKU的当日备货快照；需排查备货生成／同步，不能把缺失建议当作0"}
           if restock_id <= 0 else {}),
        "canSave": restock_id > 0 and bool(row.get("feedback_version")),
        "feedbackVersion": row.get("feedback_version"),
        "snapshotDate": _fmt_date(row.get("snapshot_date")),
        "generatedAt": _fmt_dt(row.get("updated_at") or row.get("created_at")),
        "opsUpdatedAt": _fmt_dt(row.get("ops_updated_at")),
        "shop": row.get("shop_name") or "",
        "operator": row.get("merchandising") or "",
        "team": row.get("marketing_team") or "",
        "asin": row.get("asin") or "",
        "sku": row.get("seller_sku") or "",
        "localSku": row.get("local_sku") or "",
        "imageUrl": image_url,
        "largeImageUrl": _restock_large_image(image_url),
        "grade": row.get("grade") or "",
        "listingTime": _fmt_date(shelf_time) if shelf_time else "",
        "shelfTime": _fmt_date(shelf_time) if shelf_time else "",
        "listingDays": _to_int(listing_days),
        "seasonalFlag": payload.get("costume") or payload.get("seasonalFlag") or "",
        "name": row.get("current_product_name") or row.get("local_name") or row.get("item_name") or "",
        "englishName": row.get("item_name") or "",
        "price": _to_float(row.get("current_price")),
        "s7": _to_int(row.get("sales_7d")),
        "s14": _to_int(row.get("sales_14d")),
        "s30": _to_int(row.get("sales_30d_units")),
        "s90": _to_int(row.get("sales_90d_units")),
        "rate": sales_rate,
        "fba": fba_available,
        
        
        "reserved": None,
        
        
        "local": None,
        "buying": None,
        "airTransit": in_transit,
        "seaTransit": 0,
        "stockDays": stock_days,
        "totalDays": total_days,
        "method": row.get("restock_method") or row.get("commercial_grade_reason") or "",
        "suggestAir": _to_int(row.get("suggested_air_qty")),
        "suggestKahang": _to_int(row.get("suggested_kahang_qty")),
        "suggestSea": _to_int(row.get("suggested_sea_qty")),
        "suggestTotal": _to_int(row.get("suggested_total_qty")),
        "inputSuggestAir": input_air,
        "inputSuggestKahang": input_kahang,
        "inputSuggestSea": input_sea,
        "inputSuggestTotal": input_air + input_kahang + input_sea,
        "planShipDateText": row.get("plan_ship_date_text") or "",
        "planEtaDateText": row.get("plan_eta_date_text") or "",
        "inboundAirShipDate": row.get("inbound_air_ship_date") or "",
        "inboundAirEtaDate": row.get("inbound_air_eta_date") or "",
        "inboundSeaShipDate": row.get("inbound_sea_ship_date") or "",
        "inboundSeaEtaDate": row.get("inbound_sea_eta_date") or "",
        "operatorAdvice": (row.get("ops_actual_advice") or "") if has_ops_advice else "",
        "postSuggestionDays": None,
        "profitCny": _restock_nullable_number(row.get("unit_profit_cny")),
        "monthProfit": _restock_nullable_number(row.get("month_profit_cny")),
        "trend": row.get("commercial_grade_reason") or "",
        "tier": "",
        "risk": _restock_risk({"stock_days": stock_days, "fba_available": row.get("fba_available")}),
    }


def _empty_ops_terminal_queue(
    *,
    page: int,
    size: int,
    compact: bool,
    as_of_date: str,
    search_terms=(),
) -> Dict[str, Any]:
    from mwkj2_api.ops_terminal_queue import search_match_summary
    safe_size = min(100, max(1, int(size or 25)))
    return {
        "snapshotDate": None,
        "gradeSnapshotDate": None,
        "generatedAt": None,
        "items": [],
        "searchSummary": search_match_summary([], search_terms) if search_terms else None,
        "pendingBreakdown": {"promotion": 0, "stopLoss": 0, "supply": 0, "other": 0},
        "snapshotSources": {
            "puhuo": {"snapshotDate": None, "generatedAt": None, "matchedCount": 0},
            "jingpu": {"snapshotDate": None, "generatedAt": None, "matchedCount": 0, "candidateCount": 0},
        },
        "diagnosisSnapshotDate": None,
        "diagnosisCounts": {action: 0 for action in OPS_DIAGNOSIS_ACTIONS},
        "diagnosisQueueCounts": {action: 0 for action in OPS_DIAGNOSIS_ACTIONS},
        "diagnosisCountsSource": "queue",
        "stateCounts": {
            "pending": 0,
            "review": 0,
            "tracking": 0,
            "blocked": 0,
            "quiet": 0,
            "all": 0,
        },
        "pagination": {
            "page": 1,
            "size": safe_size,
            "total": 0,
            "totalPages": 1,
            "hasPrevious": False,
            "hasNext": False,
        },
        "summary": {
            "skuCount": 0,
            "needProcessSku": 0,
            "stockoutRiskSku": 0,
            "suggestedTotalQty": 0,
            "suggestedAirQty": 0,
            "suggestedKahangQty": 0,
            "suggestedSeaQty": 0,
            "monthProfitImpact": 0,
        },
        "filterOptions": {"shops": [], "operators": [], "teams": [], "dates": []},
        "resultMeta": {
            "mode": "server_paged",
            "countsExact": True,
            "sourceComplete": True,
            "sortVersion": "work_priority_v1",
            "asOfDate": as_of_date,
            "compact": compact,
            "restockCandidates": 0,
            "gradeCandidates": 0,
        },
    }


_OPS_TERMINAL_COMPACT_ROW_KEYS = (
    "executionAdvice", "executionAdviceStatus", "executionAdviceNote", "snapshotDate", "generatedAt",
    "executionProblem", "executionStop", "restockRemark", "restockDaysSetting",
    "planAirQty", "planSeaQty", "planShipDateText", "planEtaDateText", "submittedShippingPlans",
    "feedbackVersion",
    "currentShippingStockQuantity", "currentShippingStockStatus",
    "currentShippingWarehouseQuantity", "currentShippingWarehouseStatus",
    "currentShippingSignedQuantity", "currentShippingPendingQuantity", "currentShippingReservedQuantity",
    "currentShippingStockReason", "currentShippingStockCheckedAt",
    "gradeSource", "salesSource", "listingSyncedAt", "observationEvidence", "observationCategory", "observationReason",
    "marginSource", "profitEvidence", "recommendationStale", "method",
    "id", "restockId", "kind", "gradeSnapshotId", "sid", "source", "canSave", "blockingReason", "missingIdentityFields",
    "listingStatus", "listingStatusLabel",
    "shop", "displayShop", "panEu", "panEuMembers", "panEuSalesComplete",
    "operator", "asin", "sku", "localSku", "imageUrl", "inventoryEvidence",
    "grade", "listingTime", "shelfTime", "listingDays", "name", "englishName",
    
    
    "price", "s7", "s14", "s30", "s90", "rate", "rateSource", "rateWindow",
    "fba", "reserved", "local", "buying", "airTransit",
    "seaTransit", "stockDays", "inputSuggestAir", "inputSuggestKahang",
    "inputSuggestSea", "inputSuggestTotal", "profitCny", "monthProfit", "adOn",
    "planSn", "planQty", "planTime", "planEvidenceScope", "planOfferAttribution",
    "shipQty", "shipDate", "shipSerial", "shipArrived", "shipEvidenceScope",
    "shipOfferAttribution",
    
    
    "shipChannel", "shipStage", "shipStageLabel", "shipEta", "shipStages",
    
    "fbaInboundWorking", "fbaInboundShipped", "fbaInboundReceiving",
    "fbaInboundAvgReceivingDays", "fbaInboundReceivingSamples",
    
    "variantParent",
)


def _compact_ops_terminal_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """主队列只返回实际渲染字段；单品详情仍请求完整快照。"""
    return {
        key: row[key]
        for key in _OPS_TERMINAL_COMPACT_ROW_KEYS
        if key in row
    }


def _merge_ops_terminal_payload_rows(
    grade_row: Dict[str, Any],
    restock_row: Dict[str, Any],
) -> Dict[str, Any]:
    """与前端 model.mergeSnapshotPair 保持同一覆盖顺序。"""
    return {
        **grade_row,
        **restock_row,
        "sid": restock_row.get("sid") or grade_row.get("sid") or "",
        "id": _to_int(restock_row.get("id")),
        "canSave": bool(
            restock_row.get("canSave", _to_int(restock_row.get("id")) > 0)
        ),
        "grade": grade_row.get("grade") or "",
        "gradeSnapshotId": _to_int(grade_row.get("gradeSnapshotId")),
        "source": grade_row.get("source") or restock_row.get("source"),
    }


def _ops_terminal_restock_candidate(row: Dict[str, Any]) -> Dict[str, Any]:
    from restock_board.execution_advice import execution_fields
    from mwkj2_api.ops_terminal_queue import compact_execution_fields
    fields = row.get("_queueExecutionFields")
    if fields is None:
        fields = compact_execution_fields({}, execution_fields(row, queue_only=True))
    resolved_sid = str(row.get("resolved_sid") or "").strip()
    resolved_local_sku = str(
        row.get("resolved_local_sku") or row.get("local_sku") or ""
    ).strip()
    has_complete_scope = all((
        str(row.get("shop") or "").strip(),
        str(row.get("operator_name") or "").strip(),
        str(row.get("asin") or "").strip(),
        str(row.get("seller_sku") or "").strip(),
        resolved_local_sku,
    ))
    return {
        "kind": "restock",
        **fields,
        "sourceId": _to_int(row.get("id")),
        "restockId": _to_int(row.get("id")),
        "gradeSnapshotId": 0,
        "sid": resolved_sid,
        "shop": row.get("shop") or "",
        "operator": row.get("operator_name") or "",
        "asin": row.get("asin") or "",
        "sellerSku": row.get("seller_sku") or "",
        "localSku": resolved_local_sku,
        "listingStatus": row.get("resolved_listing_status"),
        "listingStatusLabel": "非在售" if row.get("resolved_listing_status") == "0" else None,
        "blockingReason": "inactive_offer" if row.get("resolved_listing_status") == "0" else None,
        "grade": row.get("grade") or "",
        "shelfTime": row.get("listing_shelf_time") or "",
        "stockDays": _restock_nullable_number(row.get("stock_days")),
        "inputSuggestTotal": (
            _restock_effective_qty(row, "ops_suggested_air_qty", "suggested_air_qty")
            + _restock_effective_qty(row, "ops_suggested_kahang_qty", "suggested_kahang_qty")
            + _restock_effective_qty(row, "ops_suggested_sea_qty", "suggested_sea_qty")
        ),
        "canSave": (
            _to_int(row.get("id")) > 0
            and bool(resolved_sid)
            and has_complete_scope
            and row.get("resolved_listing_status") != "0"
        ),
    }


def _ops_terminal_grade_candidate(row: Dict[str, Any]) -> Dict[str, Any]:
    sales_rate = _to_float(row.get("sales_90d_per_day"))
    stock_days = (
        round(_to_float(row.get("fba_available")) / sales_rate, 1)
        if sales_rate > 0
        else None
    )
    return {
        "kind": "grade",
        "sourceId": _to_int(row.get("id")),
        "restockId": 0,
        "gradeSnapshotId": _to_int(row.get("id")),
        "sid": str(row.get("sid") or ""),
        "shop": row.get("shop_name") or "",
        "operator": row.get("merchandising") or "",
        "asin": row.get("asin") or "",
        "sellerSku": row.get("seller_sku") or "",
        "localSku": row.get("local_sku") or "",
        "grade": row.get("grade") or "",
        "shelfTime": _fmt_date(row.get("shelf_date")) if row.get("shelf_date") else "",
        "stockDays": stock_days,
        "inputSuggestTotal": 0,
        "canSave": False,
    }


def _fetch_ops_terminal_restock_candidates(
    conn,
    *,
    where_sql: str,
    params: Dict[str, Any],
    sid_filter: Optional[List[str]],
    identity_keys: Optional[List[Tuple[str, str, str, str]]] = None,
    prefix: str = "opscandidate",
    include_launch_dates: bool = True,
    include_inactive_suggestions: bool = False,
) -> List[Dict[str, Any]]:
    """Fetch skinny restock rows, optionally bounded to grade candidate identities."""
    from restock_board.queue_timing import queue_phase
    from restock_board.execution_advice import execution_fields
    from mwkj2_api.ops_terminal_queue import compact_execution_fields
    if identity_keys is not None:
        unique_keys = sorted({
            tuple(str(value or "").strip() for value in key)
            for key in identity_keys
            if all(str(value or "").strip() for value in key)
        })
        if not unique_keys:
            return []
        chunks = _iter_restock_chunks(unique_keys, 200)
    else:
        chunks = [(0, None)]

    raw_rows: List[Dict[str, Any]] = []
    for chunk_index, chunk in chunks:
        query_params = dict(params)
        identity_scope = ""
        if chunk is not None:
            identity_tuples = []
            for item_index, (shop_name, asin, seller_sku, local_sku) in enumerate(chunk):
                key_prefix = f"{prefix}key{chunk_index}_{item_index}_"
                query_params[f"{key_prefix}shop"] = shop_name
                query_params[f"{key_prefix}asin"] = asin
                query_params[f"{key_prefix}seller"] = seller_sku
                query_params[f"{key_prefix}local"] = local_sku
                identity_tuples.append(
                    f"(:{key_prefix}shop, :{key_prefix}asin, "
                    f":{key_prefix}seller, :{key_prefix}local)"
                )
            identity_scope = (
                " AND (t.shop, t.asin, t.seller_sku, t.local_sku) IN "
                f"({','.join(identity_tuples)})"
            )

        query = text(f"""
            SELECT t.id, t.shop, t.operator_name, t.asin, t.seller_sku,
                   t.snapshot_date, t.generated_at,
                   JSON_EXTRACT(t.payload_json, '$.executionAdvice') AS execution_advice_json,
                   t.local_sku, t.grade, t.stock_days,
                   t.ops_suggested_air_qty, t.ops_suggested_kahang_qty,
                   t.ops_suggested_sea_qty, t.suggested_air_qty,
                   t.suggested_kahang_qty, t.suggested_sea_qty
            FROM {RESTOCK_SUGGESTION_TABLE} t
            WHERE {where_sql}{identity_scope}
            ORDER BY t.id
        """).execution_options(stream_results=True, max_row_buffer=64)
        with queue_phase("puhuo_query"):
            result = conn.execute(query, query_params)
        try:
            with queue_phase("puhuo_decode") as metrics:
                for record in result.mappings():
                    row = dict(record)
                    
                    
                    fields = compact_execution_fields({}, execution_fields(row, queue_only=True))
                    row.pop("execution_advice_json", None)
                    row.pop("payload_json", None)
                    row["_queueExecutionFields"] = fields
                    raw_rows.append(row)
                metrics["candidate_count"] = len(raw_rows)
        finally:
            
            result.close()

    if not raw_rows:
        return []
    
    
    
    _attach_restock_sids(conn, raw_rows, sid_filter=sid_filter)
    if include_inactive_suggestions:
        _attach_inactive_execution_offer_ids(conn, raw_rows, sid_filter)
    
    
    
    age_candidates = [
        row for row in raw_rows
        if sum(
            _restock_effective_qty(row, f"ops_suggested_{mode}_qty", f"suggested_{mode}_qty")
            for mode in ("air", "kahang", "sea")
        ) <= 0
    ]
    if include_launch_dates:
        _attach_restock_first_available(
            conn,
            age_candidates,
            str(params.get("snapshot_date") or ""),
        )
    del age_candidates
    for index, row in enumerate(raw_rows):
        raw_rows[index] = _ops_terminal_restock_candidate(row)
    return raw_rows


def _hydrate_ops_terminal_queue_items(
    conn,
    *,
    descriptors: List[Dict[str, Any]],
    snapshot_date: str,
    grade_snapshot_date: Optional[str],
    sid_filter: Optional[List[str]],
    compact: bool,
) -> List[Dict[str, Any]]:
    """只读取并 enrich 当前页；全范围候选始终保持 skinny。"""
    from mwkj2_api.ops_terminal_queue import PAN_EU_FIELDS
    restock_ids = sorted({
        _to_int(item.get("restockId"))
        for item in descriptors
        if _to_int(item.get("restockId")) > 0
    })
    grade_ids = sorted({
        _to_int(item.get("gradeSnapshotId"))
        for item in descriptors
        if _to_int(item.get("gradeSnapshotId")) > 0
    })

    restock_by_id: Dict[int, Dict[str, Any]] = {}
    if restock_ids:
        params: Dict[str, Any] = {"snapshot_date": snapshot_date}
        id_clause = _in_clause(restock_ids, params, "opspagerestock")
        restock_scope = _restock_scope_sql(sid_filter, params, "t")
        raw_rows = [dict(row) for row in conn.execute(text(f"""
            SELECT t.*
            FROM {RESTOCK_SUGGESTION_TABLE} t
            WHERE t.snapshot_date = :snapshot_date
              AND t.id IN ({id_clause})
              {restock_scope}
        """), params).mappings().all()]
        _attach_restock_sids(conn, raw_rows, sid_filter=sid_filter)
        _attach_restock_images(conn, raw_rows)
        _attach_restock_listing_age(conn, raw_rows, snapshot_date)
        _attach_restock_first_available(conn, raw_rows, snapshot_date)
        restock_by_id = {
            _to_int(row.get("id")): _normalize_restock_suggestion_row(row)
            for row in raw_rows
        }

    grade_by_id: Dict[int, Dict[str, Any]] = {}
    if grade_ids and grade_snapshot_date:
        params = {"grade_snapshot_date": grade_snapshot_date}
        id_clause = _in_clause(grade_ids, params, "opspagegrade")
        grade_scope = _sid_in_clause(
            sid_filter,
            params,
            "pg.sid",
            "opspagegradesid",
        )
        raw_grade_rows = [dict(row) for row in conn.execute(text(f"""
            SELECT pg.*
            FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
            WHERE pg.snapshot_date = :grade_snapshot_date
              AND pg.id IN ({id_clause})
              {grade_scope}
        """), params).mappings().all()]
        for row in raw_grade_rows:
            row["shop"] = row.get("shop_name")
            row["restock_id"] = 0
        _attach_restock_images(conn, raw_grade_rows)
        _attach_restock_listing_age(conn, raw_grade_rows, grade_snapshot_date)
        _attach_restock_first_available(conn, raw_grade_rows, grade_snapshot_date)
        grade_by_id = {
            _to_int(row.get("id")): _normalize_grade_snapshot_row(row)
            for row in raw_grade_rows
        }

    hydrated: List[Dict[str, Any]] = []
    for descriptor in descriptors:
        kind = descriptor.get("kind")
        restock_row = restock_by_id.get(_to_int(descriptor.get("restockId")))
        grade_row = grade_by_id.get(_to_int(descriptor.get("gradeSnapshotId")))
        if kind == "merged" and restock_row and grade_row:
            row = _merge_ops_terminal_payload_rows(grade_row, restock_row)
        elif kind == "restock" and restock_row:
            row = dict(restock_row)
        elif kind == "grade" and grade_row:
            row = dict(grade_row)
        elif kind == "listing":
            row = dict(descriptor)
        else:
            raise RuntimeError("产品队列分页期间源快照发生变化，请重试")
        descriptor_sid = str(descriptor.get("sid") or "").strip()
        hydrated_sid = str(row.get("sid") or "").strip()
        if descriptor_sid and hydrated_sid and descriptor_sid != hydrated_sid:
            raise RuntimeError("queue item sid changed during hydration")
        if descriptor_sid:
            row["sid"] = descriptor_sid
        
        
        row["canSave"] = bool(descriptor.get("canSave"))
        row["blockingReason"] = descriptor.get("blockingReason")
        row["missingIdentityFields"] = descriptor.get("missingIdentityFields", [])
        row["queueState"] = descriptor.get("queueState")
        row["weeklyPriority"] = descriptor.get("weeklyPriority")
        row["latestActionLog"] = descriptor.get("latestActionLog")
        row["restockRemark"] = descriptor.get("restockRemark")
        row["reviewDate"] = descriptor.get("reviewDate")
        row["diagnosisAction"] = descriptor.get("diagnosisAction")
        if descriptor.get("executionStop"):
            row["executionStop"] = descriptor["executionStop"]
            row["executionAdviceNote"] = f"{descriptor['executionStop']['label']}；该商品按已保存的停补记录停止新增采购和发往FBA，原库存事实继续展示"
        for field in ("listingStatus", "listingStatusLabel"):
            if descriptor.get(field) is not None:
                row[field] = descriptor[field]
        for key in ("currentShippingStockQuantity", "currentShippingStockStatus",
                    "currentShippingWarehouseQuantity", "currentShippingWarehouseStatus",
                    "currentShippingSignedQuantity", "currentShippingPendingQuantity", "currentShippingReservedQuantity",
                    "currentShippingStockReason", "currentShippingStockCheckedAt"):
            if key in descriptor:
                row[key] = descriptor[key]
        
        if descriptor.get("variantParent"):
            row["variantParent"] = descriptor["variantParent"]
        if descriptor.get("panEu"):
            row.update({key: descriptor[key] for key in PAN_EU_FIELDS if key in descriptor})
        hydrated.append(row)

    jingpu_rows = [row for row in hydrated if row.get("source") == "jingpu_listing"]
    if jingpu_rows:
        from restock_board.jingpu_observation import attach_jingpu_observations
        attach_jingpu_observations(conn, jingpu_rows)
    for row in hydrated:
        row.pop('_executionQueue', None)
    snapshot_rows = [row for row in hydrated if row.get("source") not in ("jingpu_listing", "listing_search")]
    _attach_purchase_plans(conn, snapshot_rows)
    from restock_board.queue_facts import attach_queue_facts
    attach_queue_facts(conn, snapshot_rows, defer_external=True)
    from restock_board.submitted_shipping import attach_submitted_shipping
    attach_submitted_shipping(conn, hydrated)
    from restock_board.target_days import attach as attach_target_days
    attach_target_days(conn, hydrated)
    
    
    _attach_fba_inbound_state(conn, [row for row in hydrated if row.get("source") != "listing_search"
                                    and not row.get("panEu")], include_receiving_stats=False)
    
    
    for row, descriptor in zip(hydrated, descriptors):
        if descriptor.get("panEu"):
            row.update({key: descriptor[key] for key in PAN_EU_FIELDS if key in descriptor})
    if not compact:
        return hydrated
    return [{
        **_compact_ops_terminal_row(row),
        "queueState": row.get("queueState"),
        "weeklyPriority": row.get("weeklyPriority"),
        "latestActionLog": row.get("latestActionLog"),
        "reviewDate": row.get("reviewDate"),
        "diagnosisAction": row.get("diagnosisAction"),
    } for row in hydrated]


def _attach_ops_terminal_current_shipping_stock(items, stock_loader):
    """One bounded page read; receipt proposals never become stock without evidence."""
    from mwkj2_api.ops_terminal_queue import shipping_stock_key

    stock_row = lambda row: dict(row, sellerSku=row.get("sellerSku") or row.get("sku"))
    rows = {}
    for item in items:
        row = stock_row(item)
        
        
        if all(shipping_stock_key(row)):
            rows[shipping_stock_key(row)] = row
        else:
            item.update(currentShippingStockQuantity=None, currentShippingStockStatus="unknown",
                        currentShippingWarehouseQuantity=None, currentShippingWarehouseStatus="unknown",
                        currentShippingSignedQuantity=None, currentShippingPendingQuantity=None,
                        currentShippingReservedQuantity=None, currentShippingStockCheckedAt=None,
                        currentShippingStockReason="商品身份不完整，请核对店铺和链接后读取库存")
    if not rows:
        return
    unknown = dict(currentShippingStockQuantity=None, currentShippingStockStatus="unknown",
                   currentShippingWarehouseQuantity=None, currentShippingWarehouseStatus="unknown",
                   currentShippingSignedQuantity=None, currentShippingPendingQuantity=None,
                   currentShippingReservedQuantity=None, currentShippingStockCheckedAt=None,
                   currentShippingStockReason="本次库存核验没有返回完整结果，请重试")
    try:
        balances = stock_loader(list(rows.values()), current_only=True)
    except (SQLAlchemyError, RuntimeError, OSError, HTTPException):
        logger.warning("queue current shipping stock unavailable", exc_info=False)
        balances = {}
        unknown["currentShippingStockReason"] = "仓库或采购来源读取失败，请重试库存核验"
    for row in items:
        key = shipping_stock_key(stock_row(row))
        if key in rows:
            row.update(unknown)
            row.update(balances.get(key, {}))


def _restock_scope_sql(sid_filter: Optional[List[str]], params: Dict[str, Any], alias: str = "t") -> str:
    if sid_filter is None:
        return ""
    if not sid_filter:
        return " AND 1=0"
    ph = _in_clause([str(s) for s in sid_filter], params, "restocksid")
    return f" AND {alias}.shop IN (SELECT Shop_Name FROM amz_shop_list WHERE sid IN ({ph}))"


def _restock_operator_scope_sql(
    allowed_operator_names: Optional[List[str]],
    params: Dict[str, Any],
    alias: str = "t",
) -> str:
    if allowed_operator_names is None:
        return ""
    names = [(n or "").strip() for n in allowed_operator_names if (n or "").strip()]
    if not names:
        return " AND 1=0"
    return f" AND {alias}.operator_name IN ({_in_clause(names, params, 'restockop')})"


def _check_restock_stage_action_log_schema(conn) -> None:
    from restock_board.stage_action_schema import check_schema
    check_schema(conn)


def _parse_stage_action_body(body: Dict[str, Any], advice: str) -> Dict[str, str]:
    action = str(body.get("stageAction") or "").strip()
    next_date = str(body.get("stageNextDate") or "").strip()
    note = str(body.get("stageNote") or "").strip()
    if not action and "[等级处理]" in advice:
        import re
        action = (re.search(r"动作[:：]\s*([^;；]+)", advice) or [None, ""])[1].strip()
        next_date = (re.search(r"下次[:：]\s*([^;；]+)", advice) or [None, ""])[1].strip()
        note = (re.search(r"备注[:：]\s*([^;；]+)", advice) or [None, ""])[1].strip()
    if next_date == "-":
        next_date = ""
    if note == "-":
        note = ""
    return {"action": action[:40], "next_date": next_date[:20], "note": note[:255]}


def _stage_evidence_text(body: Dict[str, Any], advice: str) -> str:
    """Freeze the human-readable facts used for this decision.

    ``advice_text`` is an existing 255-character log column. New clients send a
    dedicated evidence summary while legacy clients keep their prior advice text.
    """
    evidence = str(body.get("stageEvidenceText") or "").strip()
    return (evidence or advice)[:255]


def _run_stage_autosave(today: date, dry_run: bool = False) -> Dict[str, Any]:
    """定时任务:把"动作日期早于昨天"的采购/发货动作自动入账(记录人=对应店铺运营)。
    - 幂等:只处理最新备货快照里 ops_actual_advice 为空(未保存过)的 restock 行。
    - 发货计划(sku_details)优先于采购计划(erp_purchase_plans);动作日期**严格早于昨天**才写。
    - 记录人 created_by = 该行 operator_name(对应店铺运营),不是登录人。
    - dry_run=True 只统计不写库(返回样例),用于上线前预演。
    """
    import re
    from restock_board.feedback_store import update_stage_advice
    yesterday = today - timedelta(days=1)
    eng = _get_engine()
    saved = 0
    samples: List[Dict[str, Any]] = []
    with eng.begin() as conn:
        _check_restock_stage_action_log_schema(conn)
        snap = conn.execute(text(f"SELECT MAX(snapshot_date) AS d FROM {RESTOCK_SUGGESTION_TABLE}")).mappings().first()
        snapshot_date = snap["d"] if snap else None
        if not snapshot_date:
            return {"saved": 0, "snapshot_date": None, "dry_run": dry_run, "samples": []}
        rows = conn.execute(text(f"""
            SELECT r.id, r.snapshot_date, r.shop, r.operator_name, r.asin, r.local_sku, r.grade,
                   COALESCE(pg.in_transit, 0) AS in_transit
            FROM {RESTOCK_SUGGESTION_TABLE} r
            LEFT JOIN {PUHUO_GRADE_SNAPSHOT_TABLE} pg
              ON pg.snapshot_date = (SELECT MAX(snapshot_date) FROM {PUHUO_GRADE_SNAPSHOT_TABLE})
             AND pg.local_sku = r.local_sku AND pg.shop_name = r.shop
            WHERE r.snapshot_date = :sd AND (r.ops_actual_advice IS NULL OR r.ops_actual_advice = '')
        """), {"sd": snapshot_date}).mappings().all()
        norm = [{"id": r["id"], "snapshot_date": r["snapshot_date"], "shop": r["shop"],
                 "operator_name": r["operator_name"], "asin": r["asin"],
                 "localSku": r["local_sku"], "grade": r["grade"],
                 "airTransit": _to_int(r["in_transit"])} for r in rows]
        _attach_purchase_plans(conn, norm)
        _attach_shipping_plans(conn, norm, include_unverified=False)
        for r in norm:
            action = None
            note = None
            action_date = None
            if (
                r.get("shipStage") in ("transit", "destocked", "planned")
                and _to_int(r.get("shipQty")) > 0
                and r.get("shipDate")
            ):
                sd = _parse_date_param(str(r["shipDate"])[:10])
                if sd and sd < yesterday:
                    m = re.search(r"空派|海派|卡航|陆运|铁路|快递|卡车", r.get("shipChannel") or "")
                    method = m.group(0) if m else ""
                    store = r.get("shipStore") or ""
                    suffix = ("·" + method) if method else ""
                    if r.get("shipArrived"):  
                        action = "已到货"
                        note = "已到货：%d套（%s发·%s%s，在途清零）" % (
                            _to_int(r["shipQty"]), str(r["shipDate"])[:10], store, suffix)
                    else:
                        action = "已提交发货计划"
                        note = "发货计划：%d套（%s发往%s%s）" % (
                            _to_int(r["shipQty"]), str(r["shipDate"])[:10], store, suffix)
                    action_date = sd
            if action is None and _to_int(r.get("planQty")) > 0 and r.get("planTime"):
                pt = _parse_date_param(str(r["planTime"])[:10])
                if pt and pt < yesterday:
                    action = "已提交采购计划"
                    note = "采购计划%s：%d套（%s提交）" % (
                        r.get("planSn") or "", _to_int(r["planQty"]), str(r["planTime"])[:10])
                    action_date = pt
            if action is None:
                continue
            operator = r.get("operator_name") or ""
            advice = ("[等级处理] 动作:%s; 下次:%s; 备注:%s" % (action, today.isoformat(), note))[:255]
            if not dry_run and not update_stage_advice(conn, r["id"], advice, expected_advice=None):
                continue
            saved += 1
            if len(samples) < 8:
                samples.append({"sku": r.get("localSku"), "shop": r.get("shop"),
                                "operator": operator, "action": action, "action_date": str(action_date)})
            if dry_run:
                continue
            conn.execute(text(f"""
                INSERT INTO {RESTOCK_STAGE_ACTION_LOG_TABLE}
                  (restock_id, snapshot_date, shop_name, operator_name, asin, local_sku, grade,
                   action, next_date, note, advice_text, created_by)
                VALUES (:rid, :sd, :shop, :op, :asin, :sku, :grade, :action, :nd, :note, :advice, :cb)
            """), {"rid": r["id"], "sd": r["snapshot_date"], "shop": r.get("shop") or "",
                   "op": operator, "asin": r.get("asin") or "", "sku": r.get("localSku") or "",
                   "grade": r.get("grade") or "", "action": action, "nd": today,
                   "note": note[:255], "advice": advice, "cb": operator})
    return {"saved": saved, "snapshot_date": str(snapshot_date), "dry_run": dry_run, "samples": samples}


def _correct_shipped_to_arrived(today: date, dry_run: bool = False) -> Dict[str, Any]:
    """把已记成"已提交发货计划"、但其实已到货(在途=0 且发货≥7天前)的行订正为"已到货"。
    改 restock.ops_actual_advice + 对应"已提交发货计划"动作日志。dry_run 只统计。"""
    import re
    from restock_board.feedback_store import update_stage_advice
    eng = _get_engine()
    fixed = 0
    samples: List[Dict[str, Any]] = []
    with eng.begin() as conn:
        _check_restock_stage_action_log_schema(conn)
        snap = conn.execute(text(f"SELECT MAX(snapshot_date) AS d FROM {RESTOCK_SUGGESTION_TABLE}")).mappings().first()
        snapshot_date = snap["d"] if snap else None
        if not snapshot_date:
            return {"fixed": 0, "dry_run": dry_run, "samples": []}
        rows = conn.execute(text(f"""
            SELECT r.id, r.shop, r.operator_name, r.local_sku, r.ops_actual_advice,
                   COALESCE(pg.in_transit, 0) AS in_transit
            FROM {RESTOCK_SUGGESTION_TABLE} r
            LEFT JOIN {PUHUO_GRADE_SNAPSHOT_TABLE} pg
              ON pg.snapshot_date = (SELECT MAX(snapshot_date) FROM {PUHUO_GRADE_SNAPSHOT_TABLE})
             AND pg.local_sku = r.local_sku AND pg.shop_name = r.shop
            WHERE r.snapshot_date = :sd AND r.ops_actual_advice LIKE '%%已提交发货计划%%'
        """), {"sd": snapshot_date}).mappings().all()
        norm = [{"id": r["id"], "shop": r["shop"], "operator_name": r["operator_name"],
                 "localSku": r["local_sku"], "ops_actual_advice": r["ops_actual_advice"],
                 "airTransit": _to_int(r["in_transit"])} for r in rows]
        _attach_shipping_plans(conn, norm)
        for r in norm:
            if not r.get("shipArrived"):
                continue
            m = re.search(r"空派|海派|卡航|陆运|铁路|快递|卡车", r.get("shipChannel") or "")
            method = m.group(0) if m else ""
            note = "已到货：%d套（%s发·%s%s，在途清零）" % (
                _to_int(r["shipQty"]), str(r.get("shipDate") or "")[:10], r.get("shipStore") or "",
                ("·" + method) if method else "")
            advice = ("[等级处理] 动作:已到货; 下次:%s; 备注:%s" % (today.isoformat(), note))[:255]
            if not dry_run and not update_stage_advice(
                conn, r["id"], advice, expected_advice=r["ops_actual_advice"], touch_timestamp=False,
            ):
                continue
            fixed += 1
            if len(samples) < 8:
                samples.append({"sku": r.get("localSku"), "shop": r.get("shop"), "note": note})
            if dry_run:
                continue
            conn.execute(text(f"""
                UPDATE {RESTOCK_STAGE_ACTION_LOG_TABLE}
                SET action = '已到货', note = :note, advice_text = :a
                WHERE restock_id = :id AND action = '已提交发货计划'
            """), {"note": note[:255], "a": advice, "id": r["id"]})
    return {"fixed": fixed, "dry_run": dry_run, "samples": samples}


def _fetch_restock_action_logs(
    conn,
    *,
    snapshot_date: str,
    sid_filter: Optional[List[str]],
    allowed_operator_names: Optional[List[str]],
    shop: str,
    operator: str,
    grade: str,
    search: Optional[str],
    action_asin: Optional[str] = None,
    action_local_sku: Optional[str] = None,
    latest_only: bool = False,
) -> List[Dict[str, Any]]:
    try:
        _check_restock_stage_action_log_schema(conn)
        params: Dict[str, Any] = {"snapshot_date": snapshot_date}
        where = ["l.snapshot_date <= :snapshot_date"]
        if sid_filter is not None:
            if not sid_filter:
                return []
            sid_clause = _in_clause([str(s) for s in sid_filter], params, "logsid")
            where.append(f"l.shop_name IN (SELECT Shop_Name FROM amz_shop_list WHERE sid IN ({sid_clause}))")
        if allowed_operator_names is not None:
            names = [(n or "").strip() for n in allowed_operator_names if (n or "").strip()]
            if not names:
                return []
            where.append(f"l.operator_name IN ({_in_clause(names, params, 'logop')})")
        if shop and shop != "all":
            where.append("l.shop_name = :log_shop")
            params["log_shop"] = str(shop).strip()
        if operator and operator != "all":
            where.append("l.operator_name = :log_operator")
            params["log_operator"] = str(operator).strip()
        if grade and grade != "all":
            where.append("l.grade = :log_grade")
            params["log_grade"] = str(grade).strip()
        
        
        if action_asin:
            where.append("l.asin = :action_asin")
            params["action_asin"] = str(action_asin).strip()
        if action_local_sku:
            where.append("l.local_sku = :action_local_sku")
            params["action_local_sku"] = str(action_local_sku).strip()
        
        
        
        seller_sku_expr = f"""
            COALESCE(
              NULLIF(r.seller_sku, ''),
              (
                SELECT CASE
                         WHEN COUNT(DISTINCT la.seller_sku) = 1
                         THEN MAX(la.seller_sku COLLATE utf8mb4_general_ci)
                         ELSE NULL
                       END
                FROM listing la
                JOIN amz_shop_list als
                  ON als.sid = la.sid
                 AND als.Shop_Name COLLATE utf8mb4_general_ci = l.shop_name
                WHERE la.asin COLLATE utf8mb4_general_ci = l.asin
                  AND la.local_sku COLLATE utf8mb4_general_ci = l.local_sku
                  AND la.status = '1'
                  AND la.is_delete = '0'
              )
            )
        """
        resolved_logs_sql = f"""
            SELECT l.*, {seller_sku_expr} AS resolved_seller_sku,
                   r.id AS evidence_restock_id,
                   r.snapshot_date AS evidence_snapshot_date,
                   r.grade AS evidence_grade,
                   r.price_amount AS evidence_price,
                   r.sales_30d AS evidence_sales_30d,
                   r.fba_available AS evidence_fba,
                   r.fba_reserved AS evidence_reserved,
                   r.stock_days AS evidence_stock_days,
                   (COALESCE(r.ops_suggested_air_qty, r.suggested_air_qty, 0)
                    + COALESCE(r.ops_suggested_kahang_qty, r.suggested_kahang_qty, 0)
                    + COALESCE(r.ops_suggested_sea_qty, r.suggested_sea_qty, 0))
                     AS evidence_suggested_total,
                   r.month_profit_cny AS evidence_month_profit,
                   r.unit_profit_cny AS evidence_unit_profit
            FROM {RESTOCK_STAGE_ACTION_LOG_TABLE} l
            LEFT JOIN {RESTOCK_SUGGESTION_TABLE} r ON r.id = l.restock_id
            WHERE {' AND '.join(where)}
        """
        if latest_only:
            rows = conn.execute(text(f"""
                SELECT ranked.*
                FROM (
                    SELECT resolved.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY resolved.shop_name, resolved.operator_name,
                                            resolved.asin, resolved.local_sku,
                                            resolved.resolved_seller_sku
                               ORDER BY resolved.created_at DESC, resolved.id DESC
                           ) AS identity_rank
                    FROM ({resolved_logs_sql}) resolved
                ) ranked
                WHERE ranked.identity_rank = 1
                ORDER BY ranked.created_at DESC, ranked.id DESC
            """), params).mappings().all()
        else:
            rows = conn.execute(text(f"""
                SELECT resolved.*
                FROM ({resolved_logs_sql}) resolved
                ORDER BY resolved.created_at DESC, resolved.id DESC
                LIMIT 300
            """), params).mappings().all()
        return [{
            "id": _to_int(r.get("id")),
            "restockId": _to_int(r.get("restock_id")),
            "gradeSnapshotId": _to_int(r.get("grade_snapshot_id")),
            "snapshotDate": _fmt_date(r.get("snapshot_date")),
            "shop": r.get("shop_name") or "",
            "operator": r.get("operator_name") or "",
            "asin": r.get("asin") or "",
            "sellerSku": r.get("resolved_seller_sku") or "",
            "localSku": r.get("local_sku") or "",
            "grade": r.get("grade") or "",
            "action": r.get("action") or "",
            "nextDate": _fmt_date(r.get("next_date")),
            "note": r.get("note") or "",
            "adviceText": r.get("advice_text") or "",
            "evidenceSnapshot": {
                "available": r.get("evidence_restock_id") is not None,
                "snapshotDate": _fmt_date(r.get("evidence_snapshot_date")),
                "grade": r.get("evidence_grade") or "",
                "price": _restock_nullable_number(r.get("evidence_price")),
                "sales30": _restock_nullable_number(r.get("evidence_sales_30d")),
                "fba": _restock_nullable_number(r.get("evidence_fba")),
                "reserved": _restock_nullable_number(r.get("evidence_reserved")),
                "stockDays": _restock_nullable_number(r.get("evidence_stock_days")),
                "suggestedTotal": _restock_nullable_number(r.get("evidence_suggested_total")),
                "monthProfit": _restock_nullable_number(r.get("evidence_month_profit")),
                "unitProfit": _restock_nullable_number(r.get("evidence_unit_profit")),
            },
            "createdBy": r.get("created_by") or "",
            "createdAt": _fmt_dt(r.get("created_at")),
        } for r in rows]
    except SQLAlchemyError:
        
        raise


def _fetch_ops_queue_latest_action_logs(
    conn,
    *,
    snapshot_date: str,
    sid_filter: Optional[List[str]],
    allowed_operator_names: Optional[List[str]],
    candidate_rows: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Read latest actions only for identities present in the current queue input."""
    candidate_exact = set()
    candidate_products = set()
    query_bases: Dict[
        Tuple[str, str, str, str],
        Tuple[str, str, str, str],
    ] = {}
    for row in candidate_rows:
        shop_name = str(row.get("shop") or "").strip()
        operator_name = str(row.get("operator") or "").strip()
        asin = str(row.get("asin") or "").strip()
        seller_sku = str(row.get("sellerSku") or "").strip()
        local_sku = str(row.get("localSku") or "").strip()
        if not (shop_name and asin and seller_sku and local_sku):
            continue
        product_key = (
            shop_name.casefold(),
            asin.upper(),
            seller_sku.casefold(),
            local_sku.casefold(),
        )
        candidate_products.add(product_key)
        candidate_exact.add((product_key[0], operator_name.casefold(), *product_key[1:]))
        base_key = (
            shop_name.casefold(),
            operator_name.casefold(),
            asin.upper(),
            local_sku.casefold(),
        )
        query_bases.setdefault(base_key, (shop_name, operator_name, asin, local_sku))

    if not query_bases or sid_filter == []:
        return []
    allowed_names = None
    if allowed_operator_names is not None:
        allowed_names = sorted({
            str(name or "").strip()
            for name in allowed_operator_names
            if str(name or "").strip()
        })
        if not allowed_names:
            return []

    
    
    seller_sku_expr = f"""
        COALESCE(
          NULLIF(r.seller_sku, ''),
          (
            SELECT CASE
                     WHEN COUNT(DISTINCT la.seller_sku) = 1
                     THEN MAX(la.seller_sku COLLATE utf8mb4_general_ci)
                     ELSE NULL
                   END
            FROM listing la
            JOIN amz_shop_list als
              ON als.sid = la.sid
             AND als.Shop_Name COLLATE utf8mb4_general_ci = l.shop_name
            WHERE la.asin COLLATE utf8mb4_general_ci = l.asin
              AND la.local_sku = l.local_sku COLLATE utf8mb4_0900_ai_ci
              AND la.status = '1'
              AND la.is_delete = '0'
          )
        )
    """
    latest_by_identity: Dict[Tuple[str, str, str, str, str], Dict[str, Any]] = {}
    remark_by_identity = {}
    from restock_board.restock_remark import REMARK_PREFIX, remark_from_log
    bases = list(query_bases.values())
    for chunk_index, chunk in _iter_restock_chunks(bases, 600):
        params: Dict[str, Any] = {"snapshot_date": snapshot_date,
                                  "remark_pattern": REMARK_PREFIX + "%"}
        sid_scope = ""
        if sid_filter is not None:
            sid_placeholders = _in_clause(
                [str(value) for value in sid_filter],
                params,
                f"opsactionsid{chunk_index}_",
            )
            sid_scope = (
                " AND l.shop_name IN (SELECT Shop_Name FROM amz_shop_list "
                f"WHERE sid IN ({sid_placeholders}))"
            )
        operator_scope = ""
        if allowed_names is not None:
            operator_placeholders = _in_clause(
                allowed_names,
                params,
                f"opsactionallowed{chunk_index}_",
            )
            operator_scope = (
                f" AND (l.operator_name IN ({operator_placeholders}) "
                "OR COALESCE(l.operator_name, '') = '')"
            )
        identity_tuples = []
        for item_index, (shop_name, operator_name, asin, local_sku) in enumerate(chunk):
            key_prefix = f"opsaction{chunk_index}_{item_index}_"
            params[f"{key_prefix}shop"] = shop_name
            params[f"{key_prefix}asin"] = asin
            params[f"{key_prefix}local"] = local_sku
            if operator_name:
                params[f"{key_prefix}operator"] = operator_name
                identity_tuples.append(
                    f"(:{key_prefix}shop, :{key_prefix}asin, "
                    f":{key_prefix}local, :{key_prefix}operator)"
                )
            
            identity_tuples.append(
                f"(:{key_prefix}shop, :{key_prefix}asin, :{key_prefix}local, '')"
            )

        rows = conn.execute(text(f"""
            SELECT ranked.*
            FROM (
                SELECT resolved.*,
                       ROW_NUMBER() OVER (
                           PARTITION BY resolved.shop_name, resolved.operator_name,
                                        resolved.asin, resolved.local_sku,
                                        resolved.resolved_seller_sku
                           ORDER BY resolved.created_at DESC, resolved.id DESC
                       ) AS identity_rank,
                       ROW_NUMBER() OVER (
                           PARTITION BY resolved.shop_name, resolved.operator_name,
                                        resolved.asin, resolved.local_sku,
                                        resolved.resolved_seller_sku,
                                        CASE WHEN resolved.note LIKE :remark_pattern THEN 1 ELSE 0 END
                           ORDER BY resolved.created_at DESC, resolved.id DESC
                       ) AS remark_rank
                FROM (
                    SELECT l.*, {seller_sku_expr} AS resolved_seller_sku
                    FROM {RESTOCK_STAGE_ACTION_LOG_TABLE} l
                    LEFT JOIN {RESTOCK_SUGGESTION_TABLE} r ON r.id = l.restock_id
                    WHERE l.snapshot_date <= :snapshot_date
                      {sid_scope}{operator_scope}
                      AND (l.shop_name, l.asin, l.local_sku, COALESCE(l.operator_name, ''))
                          IN ({','.join(identity_tuples)})
                ) resolved
            ) ranked
            WHERE ranked.identity_rank = 1
               OR (ranked.note LIKE :remark_pattern AND ranked.remark_rank = 1)
        """), params).mappings().all()
        for row in rows:
            payload = {
                "id": _to_int(row.get("id")),
                "restockId": _to_int(row.get("restock_id")),
                "gradeSnapshotId": _to_int(row.get("grade_snapshot_id")),
                "snapshotDate": _fmt_date(row.get("snapshot_date")),
                "shop": row.get("shop_name") or "",
                "operator": row.get("operator_name") or "",
                "asin": row.get("asin") or "",
                "sellerSku": row.get("resolved_seller_sku") or "",
                "localSku": row.get("local_sku") or "",
                "grade": row.get("grade") or "",
                "action": row.get("action") or "",
                "nextDate": _fmt_date(row.get("next_date")),
                "note": row.get("note") or "",
                "adviceText": row.get("advice_text") or "",
                "createdBy": row.get("created_by") or "",
                "createdAt": _fmt_dt(row.get("created_at")),
            }
            product_key = (
                str(payload["shop"]).strip().casefold(),
                str(payload["asin"]).strip().upper(),
                str(payload["sellerSku"]).strip().casefold(),
                str(payload["localSku"]).strip().casefold(),
            )
            operator_name = str(payload["operator"]).strip().casefold()
            exact_key = (product_key[0], operator_name, *product_key[1:])
            if (
                product_key not in candidate_products
                or (operator_name and exact_key not in candidate_exact)
            ):
                continue
            current = latest_by_identity.get(exact_key)
            remark = remark_from_log(payload)
            if remark:
                previous = remark_by_identity.get(exact_key)
                if previous is None or (remark['createdAt'], remark['id']) > (previous['createdAt'], previous['id']):
                    remark_by_identity[exact_key] = remark
            if current is None or (
                str(payload.get("createdAt") or ""), _to_int(payload.get("id"))
            ) > (
                str(current.get("createdAt") or ""), _to_int(current.get("id"))
            ):
                latest_by_identity[exact_key] = payload
    for key, payload in latest_by_identity.items():
        if key in remark_by_identity:
            payload['restockRemark'] = remark_by_identity[key]
    return list(latest_by_identity.values())


def _fetch_grade_change_logs(
    conn,
    *,
    grade_snapshot_date: Optional[str],
    sid_filter: Optional[List[str]],
    allowed_operator_names: Optional[List[str]],
    shop: str,
    operator: str,
    grade: str,
    search: Optional[str],
) -> List[Dict[str, Any]]:
    if not grade_snapshot_date:
        return []
    params: Dict[str, Any] = {"end_date": grade_snapshot_date}
    where = ["pg.snapshot_date >= DATE_SUB(:end_date, INTERVAL 90 DAY)", "pg.snapshot_date <= :end_date"]
    scope = _sid_in_clause(sid_filter, params, "pg.sid", "glogsid")
    if scope:
        where.append(scope[5:])
    if allowed_operator_names is not None:
        names = [(n or "").strip() for n in allowed_operator_names if (n or "").strip()]
        if not names:
            return []
        where.append(f"pg.merchandising IN ({_in_clause(names, params, 'glogop')})")
    if shop and shop != "all":
        where.append("pg.shop_name = :glog_shop")
        params["glog_shop"] = str(shop).strip()
    if operator and operator != "all":
        where.append("pg.merchandising = :glog_operator")
        params["glog_operator"] = str(operator).strip()
    grade_filter = str(grade).strip() if grade and grade != "all" else ""
    outer_where = ["x.old_grade IS NOT NULL", "x.old_grade <> x.new_grade"]
    if grade_filter:
        outer_where.append("(x.old_grade = :glog_grade OR x.new_grade = :glog_grade)")
        params["glog_grade"] = grade_filter
    keyword_condition = _ops_keyword_condition(
        terms=_ops_search_terms(search),
        params=params,
        prefix="glog_kw",
        columns=("pg.asin", "pg.seller_sku", "pg.local_sku", "pg.local_name", "pg.item_name"),
    )
    if keyword_condition:
        where.append(keyword_condition)
    try:
        rows = conn.execute(text(f"""
            SELECT *
            FROM (
                SELECT
                    pg.snapshot_date,
                    pg.shop_name,
                    pg.merchandising,
                    pg.asin,
                    pg.local_sku,
                    pg.local_name,
                    pg.item_name,
                    pg.grade AS new_grade,
                    NULL AS sales_14d,
                    pg.sales_30d_units,
                    pg.sales_90d_units,
                    pg.rating_days,
                    LAG(pg.grade) OVER (
                        PARTITION BY pg.shop_name, pg.asin, COALESCE(pg.local_sku, '')
                        ORDER BY pg.snapshot_date
                    ) AS old_grade,
                    LAG(pg.snapshot_date) OVER (
                        PARTITION BY pg.shop_name, pg.asin, COALESCE(pg.local_sku, '')
                        ORDER BY pg.snapshot_date
                    ) AS old_snapshot_date
                FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
                WHERE {' AND '.join(where)}
            ) x
            WHERE {' AND '.join(outer_where)}
            ORDER BY x.snapshot_date DESC, x.shop_name, x.asin
            LIMIT 600
        """), params).mappings().all()
        return [{
            "date": _fmt_date(r.get("snapshot_date")),
            "previousDate": _fmt_date(r.get("old_snapshot_date")),
            "shop": r.get("shop_name") or "",
            "operator": r.get("merchandising") or "",
            "asin": r.get("asin") or "",
            "localSku": r.get("local_sku") or "",
            "name": r.get("local_name") or r.get("item_name") or "",
            "oldGrade": r.get("old_grade") or "",
            "newGrade": r.get("new_grade") or "",
            "s14": _to_int(r.get("sales_14d")),
            "s30": _to_int(r.get("sales_30d_units")),
            "s90": _to_int(r.get("sales_90d_units")),
            "stockDays": _restock_nullable_number(r.get("rating_days")),
        } for r in rows]
    except SQLAlchemyError:
        return []


def _build_restock_where(
    *,
    snapshot_date: str,
    sid_filter: Optional[List[str]],
    allowed_operator_names: Optional[List[str]],
    query: Dict[str, Any],
    params: Dict[str, Any],
    alias: str = "t",
) -> str:
    where = [
        f"{alias}.snapshot_date = :snapshot_date",
        
        _live_offer_for_blank_local_sku_sql(alias),
    ]
    params["snapshot_date"] = snapshot_date
    scope = _restock_scope_sql(sid_filter, params, alias)
    if scope:
        where.append(scope[5:])
    operator_scope = _restock_operator_scope_sql(allowed_operator_names, params, alias)
    if operator_scope:
        where.append(operator_scope[5:])
    if query.get("shop") and query["shop"] != "all":
        where.append(f"{alias}.shop = :shop")
        params["shop"] = str(query["shop"]).strip()
    if query.get("operator") and query["operator"] != "all":
        where.append(f"{alias}.operator_name = :operator")
        params["operator"] = str(query["operator"]).strip()
    if query.get("team") and query["team"] != "all":
        where.append(
            f"EXISTS (SELECT 1 FROM amz_shop_list st "
            f"WHERE st.Shop_Name = {alias}.shop AND st.Marketing_Team = :team)"
        )
        params["team"] = str(query["team"]).strip()
    if query.get("grade") and query["grade"] != "all":
        grades = list(dict.fromkeys(g.strip() for g in str(query["grade"]).split(",") if g.strip()))
        where.append(f"{alias}.grade IN ({_in_clause(grades, params, 'grade')})" if grades else "1=0")
    if query.get("method") and query["method"] != "all":
        where.append(f"{alias}.restock_method LIKE :method")
        params["method"] = f"%{str(query['method']).strip()}%"
    suggest = query.get("suggest")
    qty_expr = (
        f"(COALESCE({alias}.ops_suggested_air_qty, {alias}.suggested_air_qty)"
        f" + COALESCE({alias}.ops_suggested_kahang_qty, {alias}.suggested_kahang_qty)"
        f" + COALESCE({alias}.ops_suggested_sea_qty, {alias}.suggested_sea_qty))"
    )
    if suggest == "yes":
        where.append(f"{qty_expr} > 0")
    elif suggest == "no":
        where.append(f"{qty_expr} = 0")
    risk = query.get("risk")
    if risk == "oos":
        where.append(f"{alias}.fba_available <= 0")
    elif risk == "critical":
        where.append(f"{alias}.fba_available > 0 AND {alias}.stock_days < 7")
    elif risk == "warning":
        where.append(f"{alias}.fba_available > 0 AND {alias}.stock_days >= 7 AND {alias}.stock_days < 15")
    elif risk == "watch":
        where.append(f"{alias}.fba_available > 0 AND {alias}.stock_days >= 15 AND {alias}.stock_days < 30")
    elif risk == "safe":
        where.append(f"{alias}.fba_available > 0 AND {alias}.stock_days >= 30")
    elif risk == "unknown":
        where.append(f"({alias}.fba_available IS NULL OR ({alias}.fba_available > 0 AND {alias}.stock_days IS NULL))")
    if query.get("min_days") not in (None, ""):
        where.append(f"{alias}.stock_days >= :min_days")
        params["min_days"] = _to_float(query["min_days"])
    if query.get("max_days") not in (None, ""):
        where.append(f"{alias}.stock_days <= :max_days")
        params["max_days"] = _to_float(query["max_days"])
    search_terms = _ops_search_terms(query.get("search"))
    if search_terms:
        direct_condition = _ops_keyword_condition(
            terms=search_terms,
            params=params,
            prefix="kw",
            columns=(
                f"{alias}.asin",
                f"{alias}.seller_sku",
                f"{alias}.product_name",
                f"{alias}.english_name",
            ),
        )
        local_sku_condition = " OR ".join(
            f"lkw.local_sku LIKE :kw_{index}"
            for index in range(min(len(search_terms), OPS_SEARCH_MAX_TERMS))
        )
        
        
        
        
        where.append(
            f"({direct_condition} OR ({alias}.shop, {alias}.asin, {alias}.seller_sku) IN "
            f"(SELECT keyword_offers.shop, keyword_offers.asin, keyword_offers.seller_sku "
            f"FROM (SELECT DISTINCT skw.Shop_Name AS shop, lkw.asin, lkw.seller_sku "
            f"FROM listing lkw JOIN amz_shop_list skw ON skw.sid = lkw.sid "
            f"WHERE ({local_sku_condition}) "
            f"AND lkw.is_delete = '0') keyword_offers))"
        )
    if query.get("include_inactive_suggestions") is True:
        
        
        
        dispatch_qty = f"COALESCE(JSON_EXTRACT({alias}.payload_json, '$.executionAdvice.shipping.localChannels.total'), 0)"
        where.append(f"EXISTS (SELECT 1 FROM listing li JOIN amz_shop_list si ON si.sid=li.sid"
            f" WHERE si.Shop_Name={alias}.shop AND li.asin={alias}.asin"
            f" AND li.seller_sku={alias}.seller_sku AND li.is_delete='0'"
            f" AND (li.status='1' OR (li.status='0' AND li.local_sku={alias}.local_sku"
            f" AND ({qty_expr} > 0 OR {dispatch_qty} > 0))))")
    else:
        where.append(_active_listing_exists_sql(alias))
    return " AND ".join(where)


def _build_ops_terminal_grade_where(
    *,
    snapshot_date: str,
    sid_filter: Optional[List[str]],
    allowed_operator_names: Optional[List[str]],
    shop: str,
    operator: str,
    team: str,
    grade: str,
    search: Optional[str],
    params: Dict[str, Any],
    alias: str = "pg",
) -> str:
    """原生终端分页承接店铺、运营、小组、等级和关键词筛选。"""
    where = [
        f"{alias}.snapshot_date = :grade_snapshot_date",
        _active_grade_listing_exists_sql(alias),
    ]
    params["grade_snapshot_date"] = snapshot_date
    scope = _sid_in_clause(sid_filter, params, f"{alias}.sid", "opsgradesid")
    if scope:
        where.append(scope[5:])
    if allowed_operator_names is not None:
        names = [
            (name or "").strip()
            for name in allowed_operator_names
            if (name or "").strip()
        ]
        if names:
            where.append(
                f"{alias}.merchandising IN "
                f"({_in_clause(names, params, 'opsgradeoperator')})"
            )
        else:
            where.append("1=0")
    if shop and shop != "all":
        where.append(f"{alias}.shop_name = :ops_grade_shop")
        params["ops_grade_shop"] = str(shop).strip()
    if operator and operator != "all":
        where.append(f"{alias}.merchandising = :ops_grade_operator")
        params["ops_grade_operator"] = str(operator).strip()
    if team and team != "all":
        where.append(
            f"EXISTS (SELECT 1 FROM amz_shop_list sgt "
            f"WHERE sgt.sid = {alias}.sid AND sgt.Marketing_Team = :ops_grade_team)"
        )
        params["ops_grade_team"] = str(team).strip()
    if grade and grade != "all":
        grades = list(dict.fromkeys(g.strip() for g in str(grade).split(",") if g.strip()))
        where.append(f"{alias}.grade IN ({_in_clause(grades, params, 'ops_grade_value')})" if grades else "1=0")
    keyword_condition = _ops_keyword_condition(
        terms=_ops_search_terms(search),
        params=params,
        prefix="ops_grade_keyword",
        columns=(
            f"{alias}.asin",
            f"{alias}.seller_sku",
            f"{alias}.local_sku",
            f"{alias}.local_name",
            f"{alias}.item_name",
        ),
    )
    if keyword_condition:
        where.append(keyword_condition)
    return " AND ".join(where)


def _empty_restock_stockout_comparison() -> Dict[str, Any]:
    return {
        "range": {"start": None, "end": None, "days": 0},
        "summary": {
            "aiCount": 0,
            "covered": 0,
            "intransit": 0,
            "prep": 0,
            "plan": 0,
            "notResponded": 0,
            "unresolved": 0,
            "fulfillRate": None,
        },
        "daily": [],
    }


def _build_restock_filter_conditions(
    *,
    sid_filter: Optional[List[str]],
    allowed_operator_names: Optional[List[str]],
    query: Dict[str, Any],
    params: Dict[str, Any],
    alias: str = "t",
) -> List[str]:
    conditions: List[str] = []
    scope = _restock_scope_sql(sid_filter, params, alias)
    if scope:
        conditions.append(scope[5:])
    operator_scope = _restock_operator_scope_sql(allowed_operator_names, params, alias)
    if operator_scope:
        conditions.append(operator_scope[5:])
    if query.get("shop") and query["shop"] != "all":
        conditions.append(f"{alias}.shop = :stockout_shop")
        params["stockout_shop"] = str(query["shop"]).strip()
    if query.get("operator") and query["operator"] != "all":
        conditions.append(f"{alias}.operator_name = :stockout_operator")
        params["stockout_operator"] = str(query["operator"]).strip()
    if query.get("grade") and query["grade"] != "all":
        conditions.append(f"{alias}.grade = :stockout_grade")
        params["stockout_grade"] = str(query["grade"]).strip()
    if query.get("method") and query["method"] != "all":
        conditions.append(f"{alias}.restock_method LIKE :stockout_method")
        params["stockout_method"] = f"%{str(query['method']).strip()}%"
    ai_qty_expr = (
        f"(COALESCE({alias}.suggested_air_qty, 0)"
        f" + COALESCE({alias}.suggested_kahang_qty, 0)"
        f" + COALESCE({alias}.suggested_sea_qty, 0))"
    )
    ops_qty_expr = (
        f"(COALESCE({alias}.ops_suggested_air_qty, {alias}.suggested_air_qty, 0)"
        f" + COALESCE({alias}.ops_suggested_kahang_qty, {alias}.suggested_kahang_qty, 0)"
        f" + COALESCE({alias}.ops_suggested_sea_qty, {alias}.suggested_sea_qty, 0))"
    )
    suggest = query.get("suggest")
    if suggest == "yes":
        conditions.append(f"{ops_qty_expr} > 0")
    elif suggest == "no":
        conditions.append(f"{ops_qty_expr} = 0")
    risk = query.get("risk")
    if risk == "oos":
        conditions.append(f"{alias}.fba_available <= 0")
    elif risk == "critical":
        conditions.append(f"{alias}.fba_available > 0 AND {alias}.stock_days < 7")
    elif risk == "warning":
        conditions.append(f"{alias}.fba_available > 0 AND {alias}.stock_days >= 7 AND {alias}.stock_days < 15")
    elif risk == "watch":
        conditions.append(f"{alias}.fba_available > 0 AND {alias}.stock_days >= 15 AND {alias}.stock_days < 30")
    elif risk == "safe":
        conditions.append(f"{alias}.fba_available > 0 AND {alias}.stock_days >= 30")
    elif risk == "unknown":
        conditions.append(f"({alias}.fba_available IS NULL OR ({alias}.fba_available > 0 AND {alias}.stock_days IS NULL))")
    if query.get("min_days") not in (None, ""):
        conditions.append(f"{alias}.stock_days >= :stockout_min_days")
        params["stockout_min_days"] = _to_float(query["min_days"])
    if query.get("max_days") not in (None, ""):
        conditions.append(f"{alias}.stock_days <= :stockout_max_days")
        params["stockout_max_days"] = _to_float(query["max_days"])
    keyword_condition = _ops_keyword_condition(
        terms=_ops_search_terms(query.get("search")),
        params=params,
        prefix="stockout_kw",
        columns=(
            f"{alias}.asin",
            f"{alias}.seller_sku",
            f"{alias}.local_sku",
            f"{alias}.product_name",
            f"{alias}.english_name",
        ),
    )
    if keyword_condition:
        conditions.append(keyword_condition)
    return conditions


@router.get("/restock-stockout-comparison")
@cached_endpoint(ttl=600, max_entries=256)
def restock_stockout_comparison(
    date_: Optional[str] = Query(None, alias="date"),
    shop: str = "all",
    operator: str = "all",
    grade: str = "all",
    method: str = "all",
    suggest: str = "all",
    risk: str = "all",
    min_days: Optional[str] = None,
    max_days: Optional[str] = None,
    search: Optional[str] = None,
    days: int = 30,
    
    
    
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        allowed_operator_names = _resolve_restock_operator_scope(current_user, db)
        if sid_filter == []:
            return _empty_restock_stockout_comparison()
        try:
            latest_params: Dict[str, Any] = {}
            latest_scope = _restock_scope_sql(sid_filter, latest_params, "t")
            latest_operator_scope = _restock_operator_scope_sql(allowed_operator_names, latest_params, "t")
            latest = conn.execute(text(f"""
                SELECT MAX(t.snapshot_date) AS snapshot_date
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE 1=1 {latest_scope}{latest_operator_scope}
            """), latest_params).mappings().first()
            latest_date = _fmt_date(latest.get("snapshot_date")) if latest and latest.get("snapshot_date") else ""
            end_date = _parse_date_param(date_ or latest_date)
            if not end_date:
                return _empty_restock_stockout_comparison()
            window_days = max(1, min(int(days or 30), 90))
            start_date = end_date - timedelta(days=window_days - 1)

            query = {
                "shop": shop, "operator": operator, "grade": grade, "method": method,
                "suggest": suggest, "risk": risk, "min_days": min_days,
                "max_days": max_days, "search": search,
            }
            params: Dict[str, Any] = {
                "start_date": start_date.strftime("%Y-%m-%d"),
                "end_date": end_date.strftime("%Y-%m-%d"),
            }
            conditions = [
                "t.snapshot_date BETWEEN :start_date AND :end_date",
                "COALESCE(t.operator_name, '') <> ''",
                "t.operator_name <> '演示人员017'",
            ]
            conditions.extend(_build_restock_filter_conditions(
                sid_filter=sid_filter,
                allowed_operator_names=allowed_operator_names,
                query=query,
                params=params,
                alias="t",
            ))
            
            conditions.append(_active_listing_exists_sql("t"))
            where = " AND ".join(conditions)
            
            ai_qty_expr = "(COALESCE(t.suggested_air_qty, 0) + COALESCE(t.suggested_kahang_qty, 0) + COALESCE(t.suggested_sea_qty, 0))"
            
            stockout_expr = "(COALESCE(t.fba_available, 0) <= 0 AND COALESCE(t.sales_7d, 0) > 0)"
            
            plan_air_expr = "COALESCE(CAST(JSON_EXTRACT(t.payload_json, '$.planAirQty') AS SIGNED), 0)"
            plan_sea_expr = "COALESCE(CAST(JSON_EXTRACT(t.payload_json, '$.planSeaQty') AS SIGNED), 0)"
            purchase_plan_expr = "COALESCE(CAST(JSON_EXTRACT(t.payload_json, '$.purchasePlanQty') AS SIGNED), 0)"
            
            
            
            
            
            intransit_expr = (
                "(COALESCE(t.inbound_air, 0) + COALESCE(t.inbound_sea, 0) > 0"
                " OR COALESCE(t.inbound_air_ship_date, '') <> '' OR COALESCE(t.inbound_sea_ship_date, '') <> '')"
            )
            prep_expr = f"(COALESCE(t.purchasing_qty, 0) > 0 OR COALESCE(t.local_stock, 0) > 0 OR {purchase_plan_expr} > 0)"
            plan_expr = f"(COALESCE(t.plan_ship_date_text, '') <> '' OR {plan_air_expr} > 0 OR {plan_sea_expr} > 0)"
            
            covered_c = f"({ai_qty_expr} > 0 AND NOT {stockout_expr})"
            intransit_c = f"({ai_qty_expr} > 0 AND {stockout_expr} AND {intransit_expr})"
            prep_c = f"({ai_qty_expr} > 0 AND {stockout_expr} AND NOT {intransit_expr} AND {prep_expr})"
            plan_c = f"({ai_qty_expr} > 0 AND {stockout_expr} AND NOT {intransit_expr} AND NOT {prep_expr} AND {plan_expr})"
            none_c = f"({ai_qty_expr} > 0 AND {stockout_expr} AND NOT {intransit_expr} AND NOT {prep_expr} AND NOT {plan_expr})"
            daily_rows = conn.execute(text(f"""
                SELECT
                  t.snapshot_date AS snapshot_date,
                  SUM(CASE WHEN {ai_qty_expr} > 0 THEN 1 ELSE 0 END) AS ai_count,
                  SUM(CASE WHEN {covered_c} THEN 1 ELSE 0 END) AS covered,
                  SUM(CASE WHEN {intransit_c} THEN 1 ELSE 0 END) AS intransit,
                  SUM(CASE WHEN {prep_c} THEN 1 ELSE 0 END) AS prep,
                  SUM(CASE WHEN {plan_c} THEN 1 ELSE 0 END) AS plan_only,
                  SUM(CASE WHEN {none_c} THEN 1 ELSE 0 END) AS not_responded
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE {where}
                GROUP BY t.snapshot_date
                ORDER BY t.snapshot_date
            """), params).mappings().all()

            def _rate(part: int, total: int):
                return round(part / total, 4) if total > 0 else None

            daily = []
            for r in daily_rows:
                ai_count = _to_int(r.get("ai_count"))
                covered = _to_int(r.get("covered"))
                intransit = _to_int(r.get("intransit"))
                prep = _to_int(r.get("prep"))
                plan_only = _to_int(r.get("plan_only"))
                not_responded = _to_int(r.get("not_responded"))
                daily.append({
                    "date": _fmt_date(r.get("snapshot_date")),
                    "aiCount": ai_count,
                    "covered": covered,
                    "intransit": intransit,
                    "prep": prep,
                    "plan": plan_only,
                    "notResponded": not_responded,
                    
                    "unresolved": intransit + prep + plan_only + not_responded,
                    
                    "fulfillRate": _rate(ai_count - not_responded, ai_count),
                })
            
            summary = dict(daily[-1]) if daily else {
                "aiCount": 0, "covered": 0, "intransit": 0, "prep": 0,
                "plan": 0, "notResponded": 0, "unresolved": 0, "fulfillRate": None,
            }
            return {
                "range": {
                    "start": start_date.strftime("%Y-%m-%d"),
                    "end": end_date.strftime("%Y-%m-%d"),
                    "days": window_days,
                },
                "summary": summary,
                "daily": daily,
            }
        except SQLAlchemyError:
            return _empty_restock_stockout_comparison()


@router.get("/puhuo-supply-alerts")
def puhuo_supply_alerts(
    operator: str = Query(..., min_length=1, max_length=80),
    shop: str = Query("all", max_length=100),
    kind: str = Query("head", pattern="^(head|second|urgent)$"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=50),
    current_user: User = Depends(require_any_menu("amz_merchandising", "amz")),
    db: Session = Depends(get_db),
):
    """复盘页铺货备货提醒：只读、按当前权限过滤、无消息或采购副作用。"""
    from mwkj2_api import inventory_router as inv
    from mwkj2_api.puhuo_supply_alerts import CACHE, load_rows
    if operator == "all":
        raise HTTPException(422, "请先选择具体铺货运营")
    today = datetime.now(CN_TZ).date()
    try:
        with connect_with_retry(_get_engine()) as conn:
            sids = _resolve_sid_filter(current_user, db, conn)
            operators = _resolve_restock_operator_scope(current_user, db)
            if operators is not None and operator not in operators:
                raise HTTPException(403, "无权查看该运营")
            if sids == []:
                raise HTTPException(403, "当前账号没有可见店铺")
            key = (current_user.id, tuple(sorted(sids)) if sids is not None else None,
                   tuple(sorted(operators)) if operators is not None else None, operator, shop, today)
            data = CACHE.get_or_set(key, lambda: load_rows(conn, inv, sid_filter=sids,
                operators=operators, operator=operator, shop=shop, today=today))
        rows = [r for r in data["rows"] if r["kind"] == kind]
        return {**{k:v for k,v in data.items() if k != "rows"},
                "counts": {k:sum(r["kind"] == k for r in data["rows"]) for k in ("head","second","urgent")},
                "rows": rows[(page-1)*size:page*size], "total": len(rows), "page": page, "size": size,
                "dailyReportEffectiveDate": "2026-10-01", "automaticDelivery": False}
    except (SQLAlchemyError, OSError, RuntimeError) as exc:
        logger.warning("PH supply alerts unavailable", exc_info=True)
        raise HTTPException(503, "备货提醒数据暂不可用，请稍后重试；不能判定为无风险") from exc


@router.get("/restock-suggestions/queue")
def restock_suggestions_queue(
    shop: str = "all",
    operator: str = "all",
    team: str = "all",
    grade: str = "all",
    search: Optional[str] = None,
    state: str = Query("pending"),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    compact: bool = True,
    include_state_pages: bool = False,
    include_weekly_execution: bool = False,
    tag: Optional[str] = None,
    diagnosis_action: str = Query("all"),
    restock_suggestion: str = "all",
    execution_view: str = "all",
    
    
    
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    search_terms = _ops_search_terms(search)
    if len(search_terms) > OPS_SEARCH_MAX_TERMS:
        raise HTTPException(status_code=422, detail=f"关键词最多 {OPS_SEARCH_MAX_TERMS} 行")
    if any(len(term) > OPS_SEARCH_TERM_MAX_LENGTH for term in search_terms):
        raise HTTPException(
            status_code=422,
            detail=f"每个关键词最多 {OPS_SEARCH_TERM_MAX_LENGTH} 个字符",
        )
    search = "\n".join(search_terms) or None
    personal_offer_keys = None
    if tag:
        from restock_board.personal_tags import normalize_tags, tagged_offer_keys
        normalized_tag = normalize_tags([tag])[0]
        try:
            personal_offer_keys = tagged_offer_keys(db, current_user.id, normalized_tag)
        except SQLAlchemyError as exc:
            db.rollback()
            raise HTTPException(503, "个人标签筛选暂不可用，请重试") from exc
    normalized_state = str(state or "all").strip().lower()
    if normalized_state not in OPS_QUEUE_FILTER_STATES:
        raise HTTPException(status_code=422, detail="不支持的产品队列状态")
    if restock_suggestion not in ("all", "yes", "no", "purchase", "shipping_stock"):
        raise HTTPException(status_code=422, detail="备货建议筛选值无效")
    from restock_board.execution_advice import VIEWS
    if execution_view not in VIEWS:
        raise HTTPException(status_code=422, detail="执行建议视图无效")
    normalized_diagnosis_action = str(diagnosis_action or "all").strip()
    if normalized_diagnosis_action != "all" and normalized_diagnosis_action not in OPS_DIAGNOSIS_ACTIONS:
        raise HTTPException(status_code=422, detail="不支持的经营动作")

    from restock_board.read_budget import snapshot_read_budget
    from restock_board.queue_timing import queue_phase

    as_of_date = datetime.now(CN_TZ).date()
    try:
        eng = _get_engine()
        connection = connect_with_retry(eng, attempts=1)
    except (SQLAlchemyError, RuntimeError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="产品运营队列暂时不可用，请稍后重试",
        ) from exc
    with queue_phase("read"), connection as conn, snapshot_read_budget(
        conn, seconds=30, statement_ms=15000,
        timeout_error=HTTPException(503, "产品经营队列暂时繁忙，请稍后重试", headers={"Retry-After": "30"}),
    ):
        try:
            sid_filter = _resolve_sid_filter(current_user, db, conn)
            allowed_operator_names = _resolve_restock_operator_scope(current_user, db)
        except (SQLAlchemyError, RuntimeError, OSError) as exc:
            raise HTTPException(
                status_code=503,
                detail="产品运营队列暂时不可用，请稍后重试",
            ) from exc
        if sid_filter == []:
            return _empty_ops_terminal_queue(
                page=page,
                size=size,
                compact=compact,
                as_of_date=as_of_date.isoformat(),
                search_terms=search_terms,
            )
        try:
            
            
            option_sid_filter = sid_filter
            from restock_board.scope_options import resolve_pan_eu_scope
            shop, sid_filter = resolve_pan_eu_scope(
                conn, shop, sid_filter, allowed_operator_names)
            latest_params: Dict[str, Any] = {}
            scope_sql = _restock_scope_sql(sid_filter, latest_params, "t")
            operator_scope_sql = _restock_operator_scope_sql(
                allowed_operator_names, latest_params, "t"
            )
            latest = conn.execute(text(f"""
                SELECT MAX(t.snapshot_date) AS snapshot_date
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE 1=1 {scope_sql}{operator_scope_sql}
            """), latest_params).mappings().first()
            snapshot_date = (
                _fmt_date(latest["snapshot_date"])
                if latest and latest.get("snapshot_date")
                else ""
            )
            from restock_board.jingpu_queue import fetch_jingpu_candidates
            listing_candidates = fetch_jingpu_candidates(
                conn, sid_filter=sid_filter, allowed_operator_names=allowed_operator_names,
                shop=shop, operator=operator, team=team, grade=grade, search=search,
                group_europe=True)
            from restock_board.offer_search import fetch_offer_search_candidates
            from restock_board.queries import normalize_offer_key
            pool_members = {normalize_offer_key(member['sid'], member['asin'], member['sellerSku'])
                            for row in listing_candidates for member in row.get('panEuMembers', [])}
            listing_candidates.extend(row for row in fetch_offer_search_candidates(
                conn, sid_filter=sid_filter, allowed_operator_names=allowed_operator_names,
                shop=shop, operator=operator, team=team, grade=grade, search=search)
                if normalize_offer_key(row.get('sid'), row.get('asin'), row.get('sellerSku')) not in pool_members)
            jingpu_candidates = [row for row in listing_candidates if row.get("source") == "jingpu_listing"]
            
            
            if jingpu_candidates:
                from restock_board.jingpu_snapshot import attach_jingpu_snapshots
                attach_jingpu_snapshots(conn, jingpu_candidates, today=as_of_date,
                                       execution_only=True, queue_only=True)
            jingpu_matched = [row for row in jingpu_candidates if row.get("snapshotDate") == as_of_date.isoformat()
                             and row.get("inputSuggestTotal") is not None]
            if not snapshot_date and not listing_candidates:
                empty_result = _empty_ops_terminal_queue(
                    page=page,
                    size=size,
                    compact=compact,
                    as_of_date=as_of_date.isoformat(),
                    search_terms=search_terms,
                )
                empty_result["filterOptions"].update(
                    expand_shop_options(conn, option_sid_filter, allowed_operator_names, [], group_europe=True)
                )
                return empty_result

            
            snapshot_date = snapshot_date or None
            restock_query = {
                "shop": shop,
                "operator": operator,
                "team": team,
                "grade": grade,
                "method": "all",
                "suggest": "all",
                "risk": "all",
                "min_days": None,
                "max_days": None,
                "search": search,
                "include_inactive_suggestions": True,
            }
            restock_params: Dict[str, Any] = {}
            restock_where = _build_restock_where(
                snapshot_date=snapshot_date,
                sid_filter=sid_filter,
                allowed_operator_names=allowed_operator_names,
                query=restock_query,
                params=restock_params,
            )
            qty_expr = (
                "(COALESCE(t.ops_suggested_air_qty, t.suggested_air_qty)"
                " + COALESCE(t.ops_suggested_kahang_qty, t.suggested_kahang_qty)"
                " + COALESCE(t.ops_suggested_sea_qty, t.suggested_sea_qty))"
            )
            summary = conn.execute(text(f"""
                SELECT COUNT(*) AS sku_count,
                       MAX(t.generated_at) AS generated_at,
                       SUM(CASE WHEN {qty_expr} > 0 OR COALESCE(t.stock_days, 99999) < 30 THEN 1 ELSE 0 END) AS need_process_sku,
                       SUM(CASE WHEN t.fba_available <= 0 OR (t.fba_available > 0 AND t.stock_days < 15) THEN 1 ELSE 0 END) AS stockout_risk_sku,
                       COALESCE(SUM({qty_expr}), 0) AS suggested_total_qty,
                       COALESCE(SUM(COALESCE(t.ops_suggested_air_qty, t.suggested_air_qty)), 0) AS suggested_air_qty,
                       COALESCE(SUM(COALESCE(t.ops_suggested_kahang_qty, t.suggested_kahang_qty)), 0) AS suggested_kahang_qty,
                       COALESCE(SUM(COALESCE(t.ops_suggested_sea_qty, t.suggested_sea_qty)), 0) AS suggested_sea_qty,
                       COALESCE(SUM(CASE WHEN {qty_expr} > 0 OR COALESCE(t.stock_days, 99999) < 30 THEN t.month_profit_cny ELSE 0 END), 0) AS month_profit_impact
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE {restock_where}
            """), restock_params).mappings().first() or {}
            summary = dict(summary)
            
            snapshot_sources = {
                "puhuo": {
                    "snapshotDate": snapshot_date if _to_int(summary.get("sku_count")) else None,
                    "generatedAt": _fmt_dt(summary.get("generated_at")),
                    "matchedCount": _to_int(summary.get("sku_count")),
                },
                "jingpu": {
                    "snapshotDate": as_of_date.isoformat() if jingpu_matched else None,
                    "generatedAt": max((str(row["generatedAt"]).replace(" ", "T")
                                        for row in jingpu_matched if row.get("generatedAt")), default=None),
                    "matchedCount": len(jingpu_matched),
                    "candidateCount": len(jingpu_candidates),
                },
            }
            for column, field in (("suggested_total_qty", "inputSuggestTotal"),
                                  ("suggested_air_qty", "inputSuggestAir"),
                                  ("suggested_kahang_qty", "inputSuggestKahang"),
                                  ("suggested_sea_qty", "inputSuggestSea")):
                summary[column] = _to_int(summary.get(column)) + sum(_to_int(row.get(field)) for row in jingpu_matched)
            summary["sku_count"] = _to_int(summary.get("sku_count")) + len(jingpu_matched)
            for row in jingpu_matched:
                advice = row.get("executionAdvice") or {}
                classification = row.get('_executionQueue') or {}
                inventory = classification.get('inventory', advice.get("inventory") or {})
                coverage = inventory.get("immediateCoverageDays")
                sellable = inventory.get("immediateSellable")
                if (row["inputSuggestTotal"] > 0 or (coverage is not None and coverage < 30)
                        or (classification.get('localTotal', advice.get("shipping", {}).get("localChannels", {}).get("total")) or 0) > 0):
                    summary["need_process_sku"] = _to_int(summary.get("need_process_sku")) + 1
                if sellable == 0 or (coverage is not None and coverage < 15):
                    summary["stockout_risk_sku"] = _to_int(summary.get("stockout_risk_sku")) + 1
            generated_times = [_fmt_dt(summary.get("generated_at")),
                               *(row.get("generatedAt") for row in jingpu_matched)]
            summary["generated_at"] = max((value.replace(" ", "T") for value in generated_times if value), default=None)

            
            
            restock_candidates = _fetch_ops_terminal_restock_candidates(
                conn,
                where_sql=restock_where,
                params=restock_params,
                sid_filter=sid_filter,
                prefix="opsdisplay",
                
                
                include_launch_dates=False,
                include_inactive_suggestions=True,
            )

            grade_latest_params: Dict[str, Any] = {"target_date": snapshot_date or as_of_date.isoformat()}
            grade_latest_scope = _sid_in_clause(
                sid_filter, grade_latest_params, "pg.sid", "opsgradelatestsid"
            )
            grade_latest_operator = ""
            if allowed_operator_names is not None:
                names = [
                    (name or "").strip()
                    for name in allowed_operator_names
                    if (name or "").strip()
                ]
                grade_latest_operator = (
                    f" AND pg.merchandising IN "
                    f"({_in_clause(names, grade_latest_params, 'opsgradelatestop')})"
                    if names
                    else " AND 1=0"
                )
            latest_grade = conn.execute(text(f"""
                SELECT MAX(pg.snapshot_date) AS snapshot_date
                FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
                WHERE pg.snapshot_date <= :target_date
                  {grade_latest_scope}{grade_latest_operator}
            """), grade_latest_params).mappings().first()
            grade_snapshot_date = (
                _fmt_date(latest_grade["snapshot_date"])
                if latest_grade and latest_grade.get("snapshot_date")
                else None
            )

            grade_candidates: List[Dict[str, Any]] = []
            grade_option_rows = []
            if grade_snapshot_date:
                grade_params: Dict[str, Any] = {}
                grade_where = _build_ops_terminal_grade_where(
                    snapshot_date=grade_snapshot_date,
                    sid_filter=sid_filter,
                    allowed_operator_names=allowed_operator_names,
                    shop=shop,
                    operator=operator,
                    team=team,
                    grade=grade,
                    search=search,
                    params=grade_params,
                )
                grade_candidate_rows = conn.execute(text(f"""
                    SELECT pg.id, pg.sid, pg.shop_name, pg.merchandising,
                           pg.asin, pg.seller_sku, pg.local_sku, pg.grade,
                           pg.shelf_date, pg.fba_available, pg.sales_90d_per_day,
                           pg.updated_at, pg.created_at
                    FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
                    WHERE {grade_where}
                    ORDER BY pg.id
                """), grade_params).mappings()
                for row in grade_candidate_rows:
                    grade_candidates.append(_ops_terminal_grade_candidate(row))

                grade_opt_params: Dict[str, Any] = {
                    "grade_snapshot_date": grade_snapshot_date
                }
                grade_opt_scope = _sid_in_clause(
                    sid_filter, grade_opt_params, "pg.sid", "opsgradeoptsid"
                )
                grade_opt_operator = ""
                if allowed_operator_names is not None:
                    names = [
                        (name or "").strip()
                        for name in allowed_operator_names
                        if (name or "").strip()
                    ]
                    grade_opt_operator = (
                        f" AND pg.merchandising IN "
                        f"({_in_clause(names, grade_opt_params, 'opsgradeoptop')})"
                        if names
                        else " AND 1=0"
                    )
                grade_option_rows = conn.execute(text(f"""
                    SELECT DISTINCT pg.shop_name AS shop,
                                    pg.merchandising AS operator_name,
                                    sgo.Marketing_Team AS team_name
                    FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
                    LEFT JOIN amz_shop_list sgo ON sgo.sid = pg.sid
                    WHERE pg.snapshot_date = :grade_snapshot_date
                      AND {_active_grade_listing_exists_sql("pg")}
                      {grade_opt_scope}{grade_opt_operator}
                    ORDER BY pg.merchandising, pg.shop_name
                """), grade_opt_params).mappings().all()
            display_filters_write_identity = (
                (grade and grade != "all")
                or bool(str(search or "").strip())
            )
            if display_filters_write_identity and grade_candidates:
                support_params: Dict[str, Any] = {}
                support_where = _build_restock_where(
                    snapshot_date=snapshot_date,
                    sid_filter=sid_filter,
                    allowed_operator_names=allowed_operator_names,
                    query={
                        **restock_query,
                        "grade": "all",
                        "search": None,
                    },
                    params=support_params,
                )
                support_keys = [
                    (
                        str(row.get("shop") or ""),
                        str(row.get("asin") or ""),
                        str(row.get("sellerSku") or ""),
                        str(row.get("localSku") or ""),
                    )
                    for row in grade_candidates
                ]
                restock_support_candidates = _fetch_ops_terminal_restock_candidates(
                    conn,
                    where_sql=support_where,
                    params=support_params,
                    sid_filter=sid_filter,
                    identity_keys=support_keys,
                    prefix="opssupport",
                    include_launch_dates=False,
                    include_inactive_suggestions=True,
                )
                del support_keys
            elif display_filters_write_identity:
                restock_support_candidates = []
            else:
                restock_support_candidates = restock_candidates

            
            
            latest_action_logs = _fetch_ops_queue_latest_action_logs(
                conn,
                snapshot_date=snapshot_date,
                sid_filter=sid_filter,
                allowed_operator_names=allowed_operator_names,
                candidate_rows=chain(restock_candidates, grade_candidates),
            )
            from restock_board.precision_feedback import attach_restock_remarks
            attach_restock_remarks(conn, chain(restock_candidates, grade_candidates, listing_candidates))
            
            _attach_variant_parent(conn, restock_candidates, grade_candidates)
            from restock_board.weekly_focus_legacy import read_weekly_offer_deadlines
            weekly_offer_priorities = {}
            weekly_offer_deadlines = read_weekly_offer_deadlines(db,
                {r.get("operator") for r in chain(restock_candidates, grade_candidates)},
                today=as_of_date, priorities=weekly_offer_priorities)
            diagnosis_snapshot_date = None
            diagnosis_rows = []
            try:
                
                
                with db.begin_nested():
                    diagnosis_snapshot_date = db.execute(text(
                        "SELECT MAX(snapshot_date) FROM ph_diag_daily_snapshot"
                    )).scalar()
                    if diagnosis_snapshot_date:
                        diagnosis_rows = [dict(row) for row in db.execute(text("""
                            SELECT sid, asin, sku, shop, operator, action
                            FROM ph_diag_daily_snapshot
                            WHERE snapshot_date = :snapshot_date
                        """), {"snapshot_date": diagnosis_snapshot_date}).mappings().all()]
            except SQLAlchemyError:
                diagnosis_snapshot_date = None
                diagnosis_rows = []
            def shipping_stock_loader(rows, *, current_only=False):
                from new_product_shipping.restock_service import load_queue_stock_balances
                from new_product_shipping.service import load_filter_options
                from new_product_shipping.signed_evidence import load_signed_orders
                options = load_filter_options(conn, sid_filter, allowed_operator_names)
                destinations = {shop["sid"]: shop for shop in options["shops"]}
                return load_queue_stock_balances(conn, destinations, rows,
                    lambda orders: load_signed_orders(conn, db, current_user.id, orders), today=as_of_date,
                    current_only=current_only)

            with queue_phase("classify"):
                queue_page = build_ops_queue_page(
                    search_terms=search_terms,
                    listing_rows=listing_candidates,
                    restock_rows=restock_candidates,
                    grade_rows=grade_candidates,
                    restock_support_rows=restock_support_candidates,
                    latest_action_logs=latest_action_logs,
                    state=normalized_state,
                    page=page,
                    size=size,
                    as_of_date=as_of_date,
                    personal_offer_keys=personal_offer_keys,
                    weekly_offer_deadlines=weekly_offer_deadlines,
                    weekly_offer_priorities=weekly_offer_priorities,
                    diagnosis_rows=diagnosis_rows,
                    diagnosis_action=normalized_diagnosis_action,
                    restock_suggestion=restock_suggestion,
                    execution_view=execution_view,
                    shipping_stock_loader=shipping_stock_loader if restock_suggestion == "shipping_stock" else None,
                    
                    
                    
                    include_state_pages=(include_state_pages and page == 1 and size <= 25
                                         and (shop not in ("all", "") or
                                              len(restock_candidates) + len(grade_candidates) + len(listing_candidates) <= 100)
                                         and normalized_state in ("pending", "review", "tracking", "blocked", "all")),
                    include_weekly_execution=include_weekly_execution,
                )
            
            
            
            
            diagnosis_queue_counts = queue_page["diagnosisCounts"]
            diagnosis_counts_source = "queue"
            diagnosis_counts = diagnosis_queue_counts
            if diagnosis_rows and not (grade and grade != "all") and not search and not tag and restock_suggestion == "all" and execution_view == "all":
                team_shops = None
                if team and team != "all":
                    team_shops = [row[0] for row in conn.execute(text(
                        "SELECT Shop_Name FROM amz_shop_list WHERE Marketing_Team = :team"
                    ), {"team": str(team).strip()}).fetchall()]
                diagnosis_counts = diagnosis_totals(
                    diagnosis_rows, sid_filter=sid_filter, operator_names=allowed_operator_names,
                    shop=shop, operator=operator, team_shops=team_shops)
                diagnosis_counts_source = "diagnosis"
            restock_candidate_count = len(restock_candidates)
            grade_candidate_count = len(grade_candidates)
            state_pages = queue_page.pop("statePages", {})
            del restock_candidates, grade_candidates, restock_support_candidates
            del latest_action_logs
            with queue_phase("hydrate"):
                items = _hydrate_ops_terminal_queue_items(
                    conn,
                    descriptors=[item for card in state_pages.values() for item in card["items"]] if state_pages else queue_page["items"],
                    snapshot_date=snapshot_date,
                    grade_snapshot_date=grade_snapshot_date,
                    sid_filter=sid_filter,
                    compact=compact,
                )
                _attach_ops_terminal_current_shipping_stock(items, shipping_stock_loader)

                from restock_board.precision_feedback import attach_feedback
                attach_feedback(conn, items)
            if state_pages:
                offset = 0
                for card in state_pages.values():
                    length = len(card["items"])
                    card["items"] = items[offset:offset + length]
                    offset += length
                items = state_pages[normalized_state]["items"]

            option_params: Dict[str, Any] = {"snapshot_date": snapshot_date}
            option_scope = _restock_scope_sql(option_sid_filter, option_params, "t")
            option_operator_scope = _restock_operator_scope_sql(
                allowed_operator_names, option_params, "t"
            )
            option_rows = conn.execute(text(f"""
                SELECT DISTINCT t.shop, t.operator_name,
                                sto.Marketing_Team AS team_name
                FROM {RESTOCK_SUGGESTION_TABLE} t
                LEFT JOIN amz_shop_list sto ON sto.Shop_Name = t.shop
                WHERE t.snapshot_date = :snapshot_date
                  {option_scope}{option_operator_scope}
                ORDER BY t.operator_name, t.shop
            """), option_params).mappings().all()
            date_params: Dict[str, Any] = {}
            date_scope = _restock_scope_sql(sid_filter, date_params, "t")
            date_operator_scope = _restock_operator_scope_sql(
                allowed_operator_names, date_params, "t"
            )
            date_rows = conn.execute(text(f"""
                SELECT DISTINCT t.snapshot_date
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE 1=1 {date_scope}{date_operator_scope}
                ORDER BY t.snapshot_date DESC
                LIMIT 14
            """), date_params).mappings().all()

            return {
                "snapshotDate": max((value for value in (snapshot_date, as_of_date.isoformat() if jingpu_matched else None)
                                     if value), default=None),
                "gradeSnapshotDate": grade_snapshot_date,
                "generatedAt": _fmt_dt(summary.get("generated_at")),
                "snapshotSources": snapshot_sources,
                "items": items,
                "stateCounts": queue_page["stateCounts"],
                "pendingBreakdown": queue_page["pendingBreakdown"],
                "weeklyExecution": queue_page.get("weeklyExecution"),
                "diagnosisSnapshotDate": _fmt_date(diagnosis_snapshot_date) if diagnosis_snapshot_date else None,
                "diagnosisCounts": diagnosis_counts,
                "diagnosisQueueCounts": diagnosis_queue_counts,
                "diagnosisCountsSource": diagnosis_counts_source,
                "statePages": state_pages,
                "pagination": queue_page["pagination"],
                "searchSummary": queue_page.get("searchSummary"),
                "summary": {
                    "skuCount": _to_int(summary.get("sku_count")),
                    "needProcessSku": _to_int(summary.get("need_process_sku")),
                    "stockoutRiskSku": _to_int(summary.get("stockout_risk_sku")) if summary.get("sku_count") else None,
                    "suggestedTotalQty": _to_int(summary.get("suggested_total_qty")) if summary.get("sku_count") else None,
                    "suggestedAirQty": _to_int(summary.get("suggested_air_qty")),
                    "suggestedKahangQty": _to_int(summary.get("suggested_kahang_qty")),
                    "suggestedSeaQty": _to_int(summary.get("suggested_sea_qty")),
                    
                    
                    "monthProfitImpact": None,
                },
                "filterOptions": {
                    **expand_shop_options(conn, option_sid_filter, allowed_operator_names,
                                          [*option_rows, *grade_option_rows], group_europe=True),
                    "dates": [
                        _fmt_date(row["snapshot_date"])
                        for row in date_rows
                        if row.get("snapshot_date")
                    ],
                },
                "resultMeta": {
                    "mode": "server_paged",
                    "countsExact": True,
                    "sourceComplete": True,
                    "sortVersion": queue_page["sortVersion"],
                    "asOfDate": queue_page["asOfDate"],
                    "compact": compact,
                    "restockCandidates": restock_candidate_count,
                    "gradeCandidates": grade_candidate_count,
                    "jingpuCandidates": len(jingpu_candidates),
                    "jingpuSnapshotMatched": len(jingpu_matched),
                    "jingpuSnapshotUnmatched": len(jingpu_candidates) - len(jingpu_matched),
                    "jingpuSnapshotDate": as_of_date.isoformat() if jingpu_matched else None,
                },
            }
        except (SQLAlchemyError, RuntimeError, OSError) as exc:
            raise HTTPException(
                status_code=503,
                detail="产品经营队列暂时不可用，请稍后重试",
            ) from exc


require_restock_snapshot_access = require_any_menu("amz_restock_workbench", "amz")


@router.get("/restock-snapshot-metrics")
def restock_snapshot_metrics(
    date_: Optional[str] = Query(None, alias="date"),
    risk: str = "pending",
    publication_version: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    current_user: User = Depends(require_restock_snapshot_access),
    db: Session = Depends(get_db),
):
    """Published puhuo facts only: same date, ACL and metric SQL as homepage.

    This endpoint is deliberately separate from the mixed live operating queue.
    It never enriches with today's listings, recalculates a timeline or writes
    the response cache. Only the requested page's saved timeline is loaded.
    """
    from restock_board.snapshot_metrics import FILTERS, load_metrics, load_metric_rows, metrics_payload

    if risk not in FILTERS:
        raise HTTPException(422, "备货快照筛选值无效")
    if date_:
        try:
            parsed = date.fromisoformat(date_)
            if parsed.isoformat() != date_ or parsed > datetime.now(CN_TZ).date():
                raise ValueError("invalid snapshot date")
        except (TypeError, ValueError):
            raise HTTPException(422, "快照日期须为不晚于今日的 YYYY-MM-DD") from None
    from restock_board.publication_version import consistent_snapshot_connection, validate_publication_version
    validate_publication_version(publication_version)
    from restock_board.read_budget import snapshot_read_budget

    try:
        with connect_with_retry(_get_engine(), attempts=1) as conn:
            consistent_snapshot_connection(conn)
            sid_filter = _resolve_sid_filter(current_user, db, conn)
            allowed_operators = _resolve_restock_operator_scope(current_user, db)
            if sid_filter == [] or allowed_operators == []:
                return {**metrics_payload(date_, available=False, reason="scope_empty"), "rows": [], "risk": risk,
                        "pagination": {"page": page, "size": size, "total": 0}}
            with snapshot_read_budget(conn):
                params: Dict[str, Any] = {}
                scope_sql = _restock_scope_sql(sid_filter, params, "t")
                scope_sql += _restock_operator_scope_sql(allowed_operators, params, "t")
                result = load_metrics(conn, scope_sql=scope_sql, params=params, snapshot_date=date_,
                                      include_publication=True, expected_publication=publication_version)
                rows, total = load_metric_rows(
                    conn, scope_sql=scope_sql, params=params, snapshot_date=result["snapshotDate"],
                    risk=risk, page=page, size=size,
                )
                return {**result, "rows": rows, "risk": risk,
                        "pagination": {"page": page, "size": size, "total": total}}
    except (SQLAlchemyError, RuntimeError, OSError) as exc:
        raise HTTPException(503, "正式备货快照暂不可用，请稍后重试", headers={"Retry-After": "15"}) from exc


@router.get("/restock-snapshot-workbench")
def restock_snapshot_workbench(
    date_: Optional[str] = Query(None, alias="date"),
    risk: str = "pending",
    publication_version: Optional[str] = None,
    shop: str = Query("all", max_length=120),
    operator: str = Query("all", max_length=120),
    search: Optional[str] = Query(None, max_length=240),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    current_user: User = Depends(require_restock_snapshot_access),
    db: Session = Depends(get_db),
):
    """Same published membership as home; offer resolution only gates review actions."""
    from restock_board.snapshot_metrics import FILTERS
    from restock_board.snapshot_workbench import business_today, empty_workbench, load_workbench
    today = business_today()
    if risk not in FILTERS:
        raise HTTPException(422, "备货快照筛选值无效")
    if date_:
        try:
            parsed = date.fromisoformat(date_)
            if parsed.isoformat() != date_ or parsed > today:
                raise ValueError("invalid snapshot date")
        except (TypeError, ValueError):
            raise HTTPException(422, "快照日期须为不晚于今日的 YYYY-MM-DD") from None
    from restock_board.publication_version import consistent_snapshot_connection, validate_publication_version
    validate_publication_version(publication_version)
    from restock_board.read_budget import snapshot_read_budget

    try:
        with connect_with_retry(_get_engine(), attempts=1) as conn:
            consistent_snapshot_connection(conn)
            sid_filter = _resolve_sid_filter(current_user, db, conn)
            allowed_operators = _resolve_restock_operator_scope(current_user, db)
            if sid_filter == [] or allowed_operators == []:
                return {**empty_workbench(business_date=today, page=page, size=size,
                                          snapshot_date=date_), "risk": risk}
            with snapshot_read_budget(conn):
                params: Dict[str, Any] = {}
                scope_sql = _restock_scope_sql(sid_filter, params, "t")
                scope_sql += _restock_operator_scope_sql(allowed_operators, params, "t")
                current_offer_scope = _sid_in_clause(sid_filter, params, "wl.sid", "workbenchcurrent")
                result = load_workbench(
                    conn, scope_sql=scope_sql, params=params, snapshot_date=date_, risk=risk,
                    page=page, size=size, business_date=today, shop=shop, operator=operator, search=search,
                    attach_identities=lambda rows: _attach_restock_sids(conn, rows, sid_filter=sid_filter),
                    normalize_row=_normalize_restock_suggestion_row,
                    current_offer_scope_sql=current_offer_scope,
                    include_publication=True, expected_publication=publication_version,
                )
                if not result["isHistorical"] and result["items"]:
                    _attach_fba_inbound_state(conn, result["items"], include_receiving_stats=False)
                return result
    except (SQLAlchemyError, RuntimeError, OSError) as exc:
        raise HTTPException(503, "今日备货暂不可用，请稍后重试", headers={"Retry-After": "15"}) from exc


@router.get("/restock-suggestions")
def restock_suggestions(
    date_: Optional[str] = Query(None, alias="date"),
    shop: str = "all",
    operator: str = "all",
    grade: str = "all",
    method: str = "all",
    suggest: str = "all",
    risk: str = "all",
    min_days: Optional[str] = None,
    max_days: Optional[str] = None,
    search: Optional[str] = None,
    action_asin: Optional[str] = None,
    action_local_sku: Optional[str] = None,
    limit: int = 10000,
    compact: bool = False,
    include_history: bool = True,
    include_grade_changes: bool = True,
    
    
    
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    eng = _get_engine()
    with connect_with_retry(eng) as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        allowed_operator_names = _resolve_restock_operator_scope(current_user, db)
        if sid_filter == []:
            return _empty_restock_suggestions(compact=compact)
        try:
            latest_params: Dict[str, Any] = {}
            scope_sql = _restock_scope_sql(sid_filter, latest_params, "t")
            operator_scope_sql = _restock_operator_scope_sql(allowed_operator_names, latest_params, "t")
            latest = conn.execute(text(f"""
                SELECT MAX(t.snapshot_date) AS snapshot_date
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE 1=1 {scope_sql}{operator_scope_sql}
            """), latest_params).mappings().first()
            snapshot_date = _fmt_date(latest["snapshot_date"]) if latest and latest["snapshot_date"] else ""
            if not snapshot_date:
                return _empty_restock_suggestions(compact=compact)

            query = {
                "shop": shop, "operator": operator, "grade": grade, "method": method,
                "suggest": suggest, "risk": risk, "min_days": min_days,
                "max_days": max_days, "search": search,
            }
            params: Dict[str, Any] = {}
            where = _build_restock_where(
                snapshot_date=snapshot_date,
                sid_filter=sid_filter,
                allowed_operator_names=allowed_operator_names,
                query=query,
                params=params,
            )
            qty_expr = (
                "(COALESCE(t.ops_suggested_air_qty, t.suggested_air_qty)"
                " + COALESCE(t.ops_suggested_kahang_qty, t.suggested_kahang_qty)"
                " + COALESCE(t.ops_suggested_sea_qty, t.suggested_sea_qty))"
            )
            summary = conn.execute(text(f"""
                SELECT COUNT(*) AS sku_count,
                       SUM(CASE WHEN {qty_expr} > 0 OR COALESCE(t.stock_days, 99999) < 30 THEN 1 ELSE 0 END) AS need_process_sku,
                       SUM(CASE WHEN t.fba_available <= 0 OR (t.fba_available > 0 AND t.stock_days < 15) THEN 1 ELSE 0 END) AS stockout_risk_sku,
                       COALESCE(SUM({qty_expr}), 0) AS suggested_total_qty,
                       COALESCE(SUM(COALESCE(t.ops_suggested_air_qty, t.suggested_air_qty)), 0) AS suggested_air_qty,
                       COALESCE(SUM(COALESCE(t.ops_suggested_kahang_qty, t.suggested_kahang_qty)), 0) AS suggested_kahang_qty,
                       COALESCE(SUM(COALESCE(t.ops_suggested_sea_qty, t.suggested_sea_qty)), 0) AS suggested_sea_qty,
                       COALESCE(SUM(CASE WHEN {qty_expr} > 0 OR COALESCE(t.stock_days, 99999) < 30 THEN t.month_profit_cny ELSE 0 END), 0) AS month_profit_impact
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE {where}
            """), params).mappings().first() or {}

            capped_limit = min(max(int(limit or 10000), 1), 10000)
            raw_rows = [dict(r) for r in conn.execute(text(f"""
                SELECT t.*
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE {where}
                ORDER BY
                  CASE WHEN {qty_expr} > 0 THEN 0 ELSE 1 END,
                  CASE WHEN t.stock_days IS NULL THEN 99999 ELSE t.stock_days END ASC,
                  t.sales_30d DESC
                LIMIT :limit
            """), {**params, "limit": capped_limit + 1}).mappings().all()]
            rows = raw_rows[:capped_limit]
            restock_total = _to_int(summary.get("sku_count"))
            restock_truncated = len(raw_rows) > capped_limit or restock_total > len(rows)
            _attach_restock_sids(conn, rows)
            _attach_restock_images(conn, rows)
            _attach_restock_listing_age(conn, rows, snapshot_date)
            _attach_restock_first_available(conn, rows, snapshot_date)

            opt_params: Dict[str, Any] = {"snapshot_date": snapshot_date}
            opt_scope = _restock_scope_sql(sid_filter, opt_params, "t")
            opt_operator_scope = _restock_operator_scope_sql(allowed_operator_names, opt_params, "t")
            option_rows = conn.execute(text(f"""
                SELECT DISTINCT t.shop, t.operator_name
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE t.snapshot_date = :snapshot_date {opt_scope}{opt_operator_scope}
                ORDER BY t.operator_name, t.shop
            """), opt_params).mappings().all()
            date_params: Dict[str, Any] = {}
            date_scope = _restock_scope_sql(sid_filter, date_params, "t")
            date_operator_scope = _restock_operator_scope_sql(allowed_operator_names, date_params, "t")
            date_rows = conn.execute(text(f"""
                SELECT DISTINCT t.snapshot_date
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE 1=1 {date_scope}{date_operator_scope}
                ORDER BY t.snapshot_date DESC
                LIMIT 14
            """), date_params).mappings().all()

            grade_snapshot_date = None
            grade_latest_params: Dict[str, Any] = {"target_date": snapshot_date}
            grade_latest_scope = _sid_in_clause(sid_filter, grade_latest_params, "pg.sid", "gradesid")
            grade_latest_operator = ""
            if allowed_operator_names is not None:
                grade_names = [(n or "").strip() for n in allowed_operator_names if (n or "").strip()]
                if grade_names:
                    grade_latest_operator = f" AND pg.merchandising IN ({_in_clause(grade_names, grade_latest_params, 'gradeop')})"
                else:
                    grade_latest_operator = " AND 1=0"
            latest_grade = conn.execute(text(f"""
                SELECT MAX(pg.snapshot_date) AS snapshot_date
                FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
                WHERE pg.snapshot_date <= :target_date {grade_latest_scope}{grade_latest_operator}
            """), grade_latest_params).mappings().first()
            if latest_grade and latest_grade.get("snapshot_date"):
                grade_snapshot_date = _fmt_date(latest_grade["snapshot_date"])

            grade_rows: List[Dict[str, Any]] = []
            grade_total = 0
            grade_truncated = False
            grade_option_rows = []
            if grade_snapshot_date:
                grade_params: Dict[str, Any] = {
                    "grade_snapshot_date": grade_snapshot_date,
                    "restock_snapshot_date": snapshot_date,
                    "limit": capped_limit + 1,
                }
                grade_where = [
                    "pg.snapshot_date = :grade_snapshot_date",
                    _active_grade_listing_exists_sql("pg"),
                ]
                grade_scope = _sid_in_clause(sid_filter, grade_params, "pg.sid", "grade_scope")
                if grade_scope:
                    grade_where.append(grade_scope[5:])
                if allowed_operator_names is not None:
                    grade_names = [(n or "").strip() for n in allowed_operator_names if (n or "").strip()]
                    if grade_names:
                        grade_where.append(f"pg.merchandising IN ({_in_clause(grade_names, grade_params, 'grade_filter_op')})")
                    else:
                        grade_where.append("1=0")
                if shop and shop != "all":
                    grade_where.append("pg.shop_name = :grade_shop")
                    grade_params["grade_shop"] = str(shop).strip()
                if operator and operator != "all":
                    grade_where.append("pg.merchandising = :grade_operator")
                    grade_params["grade_operator"] = str(operator).strip()
                if grade and grade != "all":
                    grade_where.append("pg.grade = :grade_value")
                    grade_params["grade_value"] = str(grade).strip()
                grade_keyword_condition = _ops_keyword_condition(
                    terms=_ops_search_terms(search),
                    params=grade_params,
                    prefix="grade_kw",
                    columns=("pg.asin", "pg.seller_sku", "pg.local_sku", "pg.local_name", "pg.item_name"),
                )
                if grade_keyword_condition:
                    grade_where.append(grade_keyword_condition)
                if suggest in ("yes", "no"):
                    
                    
                    grade_qty_expr = (
                        "(COALESCE(r.ops_suggested_air_qty, r.suggested_air_qty, 0)"
                        " + COALESCE(r.ops_suggested_kahang_qty, r.suggested_kahang_qty, 0)"
                        " + COALESCE(r.ops_suggested_sea_qty, r.suggested_sea_qty, 0))"
                    )
                    grade_where.append(f"{grade_qty_expr} {'> 0' if suggest == 'yes' else '= 0'}")
                grade_where_sql = " AND ".join(grade_where)
                raw_grade_rows = [dict(r) for r in conn.execute(text(f"""
                    SELECT pg.*,
                           r.id AS restock_id,
                           r.ops_updated_at,
                           r.ops_actual_advice,
                           r.ops_suggested_air_qty,
                           r.ops_suggested_kahang_qty,
                           r.ops_suggested_sea_qty,
                           r.suggested_air_qty,
                           r.suggested_kahang_qty,
                           r.suggested_sea_qty,
                           r.suggested_total_qty,
                           r.restock_method,
                           r.payload_json,
                           r.stock_days,
                           r.total_stock_days,
                           r.plan_ship_date_text,
                           r.plan_eta_date_text,
                           r.inbound_air_ship_date,
                           r.inbound_air_eta_date,
                           r.inbound_sea_ship_date,
                           r.inbound_sea_eta_date,
                           r.unit_profit_cny,
                           r.month_profit_cny,
                           r.daily_sales AS r_daily_sales,
                           COUNT(*) OVER() AS grade_total_count
                    FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
                    LEFT JOIN {RESTOCK_SUGGESTION_TABLE} r
                      ON r.snapshot_date = :restock_snapshot_date
                     AND r.shop = pg.shop_name
                     AND r.asin = pg.asin
                     -- 新工作台会把 restock_id 用作写入目标；这里只允许 Seller SKU
                     -- 与本地 SKU 同时精确关联。任一 SKU 缺失的等级行仍展示，但
                     -- restock_id=0 / canSave=false，不能把运营判断写到同店同 ASIN
                     -- 的其它 offer。
                     AND COALESCE(r.seller_sku, '') <> ''
                     AND r.seller_sku = pg.seller_sku
                     AND COALESCE(r.local_sku, '') <> ''
                     AND r.local_sku = pg.local_sku
                    WHERE {grade_where_sql}
                    ORDER BY
                      CASE
                        WHEN pg.grade = 'S' THEN 6
                        WHEN pg.grade = 'A' THEN 5
                        WHEN pg.grade = 'B' THEN 4
                        WHEN pg.grade LIKE '新%' THEN 3
                        WHEN pg.grade = 'C' THEN 2
                        WHEN pg.grade = 'D' THEN 1
                        ELSE 0
                      END DESC,
                      COALESCE(pg.sales_30d_units, 0) DESC,
                      COALESCE(pg.rating_days, 99999) ASC,
                      pg.shop_name,
                      pg.asin
                    LIMIT :limit
                """), grade_params).mappings().all()]
                grade_total = (
                    _to_int(raw_grade_rows[0].get("grade_total_count"))
                    if raw_grade_rows
                    else 0
                )
                grade_truncated = len(raw_grade_rows) > capped_limit
                grade_rows = raw_grade_rows[:capped_limit]
                for grade_row in grade_rows:
                    grade_row["shop"] = grade_row.get("shop_name")
                _attach_restock_images(conn, grade_rows)
                _attach_restock_listing_age(conn, grade_rows, grade_snapshot_date)
                _attach_restock_first_available(conn, grade_rows, grade_snapshot_date)

                grade_opt_params: Dict[str, Any] = {"grade_snapshot_date": grade_snapshot_date}
                grade_opt_scope = _sid_in_clause(sid_filter, grade_opt_params, "pg.sid", "gradeoptsid")
                grade_opt_operator = ""
                if allowed_operator_names is not None:
                    grade_names = [(n or "").strip() for n in allowed_operator_names if (n or "").strip()]
                    if grade_names:
                        grade_opt_operator = f" AND pg.merchandising IN ({_in_clause(grade_names, grade_opt_params, 'gradeoptop')})"
                    else:
                        grade_opt_operator = " AND 1=0"
                grade_option_rows = conn.execute(text(f"""
                    SELECT DISTINCT pg.shop_name AS shop, pg.merchandising AS operator_name
                    FROM {PUHUO_GRADE_SNAPSHOT_TABLE} pg
                    WHERE pg.snapshot_date = :grade_snapshot_date
                      AND {_active_grade_listing_exists_sql("pg")}
                      {grade_opt_scope}{grade_opt_operator}
                    ORDER BY pg.merchandising, pg.shop_name
                """), grade_opt_params).mappings().all()

            normalized = [_normalize_restock_suggestion_row(r) for r in rows]
            feedback_versions = {r["id"]: r["feedbackVersion"] for r in normalized}
            for grade_row in grade_rows:
                grade_row["feedback_version"] = feedback_versions.get(_to_int(grade_row.get("restock_id")))
            normalized_grade_rows = [_normalize_grade_snapshot_row(r) for r in grade_rows]
            _attach_purchase_plans(conn, normalized)
            _attach_shipping_plans(conn, normalized)
            _attach_purchase_plans(conn, normalized_grade_rows)
            _attach_shipping_plans(conn, normalized_grade_rows)
            
            
            _attach_fba_inbound_state(conn, normalized)
            _attach_fba_inbound_state(conn, normalized_grade_rows)
            action_logs = []
            if include_history:
                action_logs = _fetch_restock_action_logs(
                    conn,
                    snapshot_date=snapshot_date,
                    sid_filter=sid_filter,
                    allowed_operator_names=allowed_operator_names,
                    shop=shop,
                    operator=operator,
                    grade=grade,
                    search=search,
                    action_asin=action_asin,
                    action_local_sku=action_local_sku,
                )
            
            
            latest_action_logs = _fetch_restock_action_logs(
                conn,
                snapshot_date=snapshot_date,
                sid_filter=sid_filter,
                allowed_operator_names=allowed_operator_names,
                shop=shop,
                operator=operator,
                grade=grade,
                search=search,
                action_asin=action_asin,
                action_local_sku=action_local_sku,
                latest_only=True,
            )
            grade_change_logs = []
            if include_grade_changes:
                grade_change_logs = _fetch_grade_change_logs(
                    conn,
                    grade_snapshot_date=grade_snapshot_date,
                    sid_filter=sid_filter,
                    allowed_operator_names=allowed_operator_names,
                    shop=shop,
                    operator=operator,
                    grade=grade,
                    search=search,
                )
            response_rows = (
                [_compact_ops_terminal_row(row) for row in normalized]
                if compact
                else normalized
            )
            response_grade_rows = (
                [_compact_ops_terminal_row(row) for row in normalized_grade_rows]
                if compact
                else normalized_grade_rows
            )
            option_shops = {r["shop"] for r in option_rows if r.get("shop")}
            option_shops.update({r["shop"] for r in grade_option_rows if r.get("shop")})
            option_operators = {r["operator_name"] for r in option_rows if r.get("operator_name")}
            option_operators.update({r["operator_name"] for r in grade_option_rows if r.get("operator_name")})
            return {
                "snapshotDate": snapshot_date,
                "gradeSnapshotDate": grade_snapshot_date,
                "generatedAt": _fmt_dt(rows[0]["generated_at"]) if rows else None,
                "rows": response_rows,
                "gradeRows": response_grade_rows,
                "actionLogs": action_logs,
                "latestActionLogs": latest_action_logs,
                "gradeChangeLogs": grade_change_logs,
                "resultMeta": {
                    "limit": capped_limit,
                    "restockTotal": restock_total,
                    "gradeTotal": grade_total,
                    "restockReturned": len(normalized),
                    "gradeReturned": len(normalized_grade_rows),
                    "truncated": restock_truncated or grade_truncated,
                    "compact": compact,
                },
                "summary": {
                    "skuCount": _to_int(summary.get("sku_count")),
                    "needProcessSku": _to_int(summary.get("need_process_sku")),
                    "stockoutRiskSku": _to_int(summary.get("stockout_risk_sku")),
                    "suggestedTotalQty": _to_int(summary.get("suggested_total_qty")),
                    "suggestedAirQty": _to_int(summary.get("suggested_air_qty")),
                    "suggestedKahangQty": _to_int(summary.get("suggested_kahang_qty")),
                    "suggestedSeaQty": _to_int(summary.get("suggested_sea_qty")),
                    "monthProfitImpact": _to_float(summary.get("month_profit_impact")),
                },
                "filterOptions": {
                    "shops": sorted(option_shops),
                    "operators": sorted(option_operators),
                    "dates": [_fmt_date(r["snapshot_date"]) for r in date_rows if r.get("snapshot_date")],
                },
            }
        except SQLAlchemyError as exc:
            
            
            raise HTTPException(
                status_code=503,
                detail="产品经营数据暂时不可用，请稍后重试",
            ) from exc


@router.patch("/restock-suggestions/{row_id}")
def update_restock_suggestion(
    row_id: int,
    body: Dict[str, Any] = Body(default_factory=dict),
    
    
    
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    if row_id <= 0:
        raise HTTPException(status_code=400, detail="invalid restock suggestion id")
    from hmac import compare_digest
    from restock_board.feedback_revision import feedback_version
    from restock_board.feedback_store import feedback_write_table
    expected_version = body.get("feedbackVersion")
    if not isinstance(expected_version, str) or not expected_version:
        raise HTTPException(428, "请刷新并重新核对当前备货数据后保存；原草稿可保留参考")
    if len(expected_version) != 64 or any(c not in "0123456789abcdef" for c in expected_version):
        raise HTTPException(422, "反馈版本格式无效，请刷新后重新核对")
    air = max(0, min(999999, round(_to_float(body.get("opsSuggestedAirQty", body.get("inputSuggestAir", body.get("suggestAir", 0)))))))
    kahang = max(0, min(999999, round(_to_float(body.get("opsSuggestedKahangQty", body.get("inputSuggestKahang", body.get("suggestKahang", 0)))))))
    sea = max(0, min(999999, round(_to_float(body.get("opsSuggestedSeaQty", body.get("inputSuggestSea", body.get("suggestSea", 0)))))))
    advice = str(body.get("opsActualAdvice", body.get("operatorAdvice", "")) or "").strip()[:255]
    stage_action = _parse_stage_action_body(body, advice)
    stage_evidence_text = _stage_evidence_text(body, advice)
    eng = _get_engine()
    inserted_action_log = None
    with eng.begin() as conn:
        sid_filter = _resolve_sid_filter(current_user, db, conn)
        allowed_operator_names = _resolve_restock_operator_scope(current_user, db)
        params: Dict[str, Any] = {
            "row_id": row_id,
            "air": air,
            "kahang": kahang,
            "sea": sea,
            "advice": advice,
        }
        scope = _restock_scope_sql(sid_filter, params, "t")
        operator_scope = _restock_operator_scope_sql(allowed_operator_names, params, "t")
        try:
            current = conn.execute(text(f"""
                SELECT t.* FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE t.id = :row_id {scope}{operator_scope}
                FOR UPDATE NOWAIT
            """), params).mappings().first()
            if current is None:
                raise HTTPException(status_code=404, detail="restock suggestion row not found")
            if not compare_digest(expected_version, feedback_version(current)):
                raise HTTPException(409, "备货数据或运营反馈已更新，本次未保存；草稿已保留，请刷新核对后重新提交")
            
            
            write_table = feedback_write_table(conn, current)
            result = conn.execute(text(f"""
                UPDATE {write_table} t
                SET t.ops_suggested_air_qty = :air,
                    t.ops_suggested_kahang_qty = :kahang,
                    t.ops_suggested_sea_qty = :sea,
                    t.ops_actual_advice = :advice,
                    t.ops_updated_at = NOW()
                WHERE t.id = :row_id {scope}{operator_scope}
            """), params)
            if result.rowcount <= 0:
                raise HTTPException(status_code=404, detail="restock suggestion row not found")
            selected_row = conn.execute(text(f"""
                SELECT t.*
                FROM {RESTOCK_SUGGESTION_TABLE} t
                WHERE t.id = :row_id
                LIMIT 1
            """), {"row_id": row_id}).mappings().first()
            row = dict(selected_row) if selected_row else None
            if row:
                _attach_restock_sids(conn, [row], sid_filter=sid_filter)
            if row and advice:
                _check_restock_stage_action_log_schema(conn)
                insert_result = conn.execute(text(f"""
                    INSERT INTO {RESTOCK_STAGE_ACTION_LOG_TABLE} (
                        restock_id, snapshot_date, shop_name, operator_name, asin, local_sku,
                        grade, action, next_date, note, advice_text, created_by
                    )
                    VALUES (
                        :restock_id, :snapshot_date, :shop_name, :operator_name, :asin, :local_sku,
                        :grade, :action, :next_date, :note, :advice_text, :created_by
                    )
                """), {
                    "restock_id": row_id,
                    "snapshot_date": row.get("snapshot_date"),
                    "shop_name": row.get("shop") or "",
                    "operator_name": row.get("operator_name") or "",
                    "asin": row.get("asin") or "",
                    "local_sku": row.get("resolved_local_sku") or row.get("local_sku") or "",
                    "grade": row.get("grade") or "",
                    "action": stage_action["action"] or "观察",
                    "next_date": stage_action["next_date"] or None,
                    "note": stage_action["note"],
                    "advice_text": stage_evidence_text,
                    "created_by": current_user.full_name or current_user.username or "",
                })
                inserted_id = getattr(insert_result, "lastrowid", None)
                log_params = {"log_id": inserted_id, "row_id": row_id}
                inserted_action_log = conn.execute(text(f"""
                    SELECT *
                    FROM {RESTOCK_STAGE_ACTION_LOG_TABLE}
                    WHERE (:log_id IS NOT NULL AND id = :log_id)
                       OR (:log_id IS NULL AND restock_id = :row_id)
                    ORDER BY id DESC
                    LIMIT 1
                """), log_params).mappings().first()
        except (SQLAlchemyError, RuntimeError) as exc:
            raise HTTPException(status_code=503, detail="备货反馈保存失败，请刷新核对保存结果后重试") from exc
    return {
        "row": _normalize_restock_suggestion_row(dict(row)) if row else None,
        "actionLog": ({
            "id": _to_int(inserted_action_log.get("id")),
            "restockId": _to_int(inserted_action_log.get("restock_id")),
            "gradeSnapshotId": _to_int(inserted_action_log.get("grade_snapshot_id")),
            "snapshotDate": _fmt_date(inserted_action_log.get("snapshot_date")),
            "shop": inserted_action_log.get("shop_name") or "",
            "operator": inserted_action_log.get("operator_name") or "",
            "asin": inserted_action_log.get("asin") or "",
            "sellerSku": (row.get("seller_sku") if row else "") or "",
            "localSku": inserted_action_log.get("local_sku") or "",
            "grade": inserted_action_log.get("grade") or "",
            "action": inserted_action_log.get("action") or "",
            "nextDate": _fmt_date(inserted_action_log.get("next_date")),
            "note": inserted_action_log.get("note") or "",
            "adviceText": inserted_action_log.get("advice_text") or "",
            "evidenceSnapshot": {
                "available": bool(row),
                "snapshotDate": _fmt_date(row.get("snapshot_date")) if row else "",
                "grade": (row.get("grade") if row else "") or "",
                "price": _restock_nullable_number(row.get("price_amount")) if row else None,
                "sales30": _restock_nullable_number(row.get("sales_30d")) if row else None,
                "fba": _restock_nullable_number(row.get("fba_available")) if row else None,
                "reserved": _restock_nullable_number(row.get("fba_reserved")) if row else None,
                "stockDays": _restock_nullable_number(row.get("stock_days")) if row else None,
                "suggestedTotal": (
                    _restock_effective_qty(row, "ops_suggested_air_qty", "suggested_air_qty")
                    + _restock_effective_qty(row, "ops_suggested_kahang_qty", "suggested_kahang_qty")
                    + _restock_effective_qty(row, "ops_suggested_sea_qty", "suggested_sea_qty")
                ) if row else None,
                "monthProfit": _restock_nullable_number(row.get("month_profit_cny")) if row else None,
                "unitProfit": _restock_nullable_number(row.get("unit_profit_cny")) if row else None,
            },
            "createdBy": inserted_action_log.get("created_by") or "",
            "createdAt": _fmt_dt(inserted_action_log.get("created_at")),
        } if inserted_action_log else None),
    }






@router.post("/restock-alerts/run")
def run_restock_alerts(
    body: Dict[str, Any] = Body(default_factory=dict),
    current_user: User = Depends(get_current_active_user),
):
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可手动触发备货预警")
    
    dry_run = bool(body.get("dryRun", True))
    target_uid = (str(body.get("targetUid") or "").strip() or None)
    force = bool(body.get("force", False))
    operators = body.get("operators")
    if isinstance(operators, list):
        operators = [str(o).strip() for o in operators if str(o).strip()] or None
    else:
        operators = None
    from amz_inventory.restock_alert import run_restock_alert_job
    try:
        return run_restock_alert_job(
            _get_engine(), dry_run=dry_run, operators=operators,
            target_uid=target_uid, force=force,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/restock-alerts")
def list_restock_alerts(
    operator: Optional[str] = None,
    limit: int = 500,
    current_user: User = Depends(get_current_active_user),
):
    if not is_admin(current_user):
        raise HTTPException(status_code=403, detail="仅管理员可查看备货预警状态")
    from amz_inventory.restock_alert import fetch_alert_state
    try:
        return fetch_alert_state(_get_engine(), operator=(operator or None), limit=limit)
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
