"""运营看板(amz-merchandising)endpoints — /summary /rankings /sku-anomaly /charts /stores

只读 business_db,所有端点要求登录。门户原生模块:把 mwkj2 merchandising.html
(按运营人 Merchandising 的驾驶舱)改造成「按 store-scope」的运营看板 —— 数据范围切换
由 store-scope 承担,运营下拉降级为展示分组维度(dimension=team)。

聚合到 4 个端点,覆盖原页核心价值:
  E1 /summary      = mwkj2 /gmv + /gmv-cumulative + /avg-daily-sales-7days + /listing-count
  E2 /rankings     = mwkj2 /yesterday-rankings + /last-week-rankings(period 切窗 / dimension 切维度)
  E3 /sku-anomaly  = mwkj2 /shop-sku-anomaly(近7d vs 上7d 父 ASIN 环比,每店 Top3 涨/跌)
  E4 /charts       = mwkj2 /gmv-by-group + /profit-by-group + /daily-sales-trend + /sales-by-category

ACL 策略(aclKind=sid,照搬 amz_inventory / restock_board):
- 鉴权:get_current_active_user(登录即可)
- 数据 scope:走 stores.acl.get_user_visible_store_ids() 按店铺维度过滤
  - admin → 全部 active 店铺(sid_filter=None,不限制)
  - 部门组长 / 普通员工 → 仅可见店铺
- ID 翻译:门户 Store.name → amz_shop_list.Shop_Name → amz_shop_list.sid → 业务库各表 sid 字段
- 菜单可见性 = `amz` 菜单 ACL(默认仅 admin,需 admin 后台显式分配)

严禁保留 mwkj2 的 person_in_charge / Merchandising / group_type 任何数据范围过滤,
一律换成上面的 store-scope sid IN(...)。dimension=team 仅作展示分组(其可见行先被 sid scope 夹)。
口径:USD 统一(销售额 + 利润均 rate_to_usd,与门户 ads-overview 一致);销量件数不换算。
"""
import time as _time
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy import text, create_engine
from sqlalchemy.orm import Session

from db_url import build_board_db_url
from database import get_db
from auth.models import User
from auth.utils import is_admin
from auth.dependencies import get_current_active_user
from stores.acl import get_user_visible_store_ids
from stores.models import Store

from .queries import (
    translate_portal_names_to_sids,
    fetch_summary,
    fetch_rankings,
    fetch_sku_anomaly,
    fetch_charts,
)

router = APIRouter(prefix="/api/amz-merchandising", tags=["亚马逊-运营看板"])




_business_engine = None


_CACHE: Dict[tuple, tuple] = {}
_CACHE_TTL = 60.0


def _cache_get(key):
    v = _CACHE.get(key)
    if v and (_time.time() - v[0]) < _CACHE_TTL:
        return v[1]
    return None


def _cache_set(key, val):
    _CACHE[key] = (_time.time(), val)
    if len(_CACHE) > 120:
        now = _time.time()
        for k in list(_CACHE.keys()):
            if now - _CACHE[k][0] > _CACHE_TTL:
                del _CACHE[k]


def _get_engine():
    global _business_engine
    if _business_engine is None:
        _business_engine = create_engine(build_board_db_url(charset=True), pool_pre_ping=True, pool_recycle=1800)
    return _business_engine




def _resolve_user_sid_filter(
    current_user: User,
    db: Session,
    business_conn,
    explicit_store_id: Optional[int] = None,
) -> Optional[List[str]]:
    """返回业务库 sid 列表 (varchar) 用于 WHERE.

    None  = admin / 不限制
    []    = 普通员工无可见店铺 → 调用方应短路返回空
    list  = 限制
    """
    
    if explicit_store_id is not None:
        if not is_admin(current_user):
            visible_ids = get_user_visible_store_ids(current_user, db)
            if explicit_store_id not in visible_ids:
                raise HTTPException(403, "无权访问该店铺")
        store = db.query(Store).filter(Store.id == explicit_store_id).first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        sids = translate_portal_names_to_sids(business_conn, [store.name])
        return sids if sids else []

    
    if is_admin(current_user):
        return None  

    visible_ids = get_user_visible_store_ids(current_user, db)
    if not visible_ids:
        return []
    portal_names = [
        s.name for s in db.query(Store).filter(Store.id.in_(visible_ids)).all()
    ]
    if not portal_names:
        return []
    return translate_portal_names_to_sids(business_conn, portal_names)


def _scope_label(sid_filter: Optional[List[str]]) -> str:
    if sid_filter is None:
        return "全部店铺"
    if not sid_filter:
        return "无可见店铺"
    return f"我的 {len(sid_filter)} 个店铺"




@router.get("/summary")
def summary(
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """KPI(本月 GMV / 销量 / 近7天日均 / 在售或库存双模式 / 利润,均带环比)+ YTD 累计。"""
    empty = {
        "kpi": {
            "gmv_usd": 0.0, "gmv_growth": 0.0,
            "sales_qty": 0, "sales_growth": 0.0,
            "avg_daily_sales_7d": 0.0, "avg_daily_sales_7d_growth": 0.0,
            "profit_usd": 0.0, "profit_growth": 0.0,
            "listing_count": 0, "inventory": 0, "inventory_turnover_7d": 0.0,
            "has_jp": False, "has_ph": False,
        },
        "ytd": {
            "cum_gmv_usd": 0.0, "cum_profit_usd": 0.0, "cum_sales_qty": 0,
            "start_date": "2026-01-01", "end_date": "",
        },
        "scope_label": "无可见店铺",
    }
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            empty["scope_label"] = scope_label
            return empty

        cache_key = ("summary", current_user.id, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_summary(conn, sid_filter)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




@router.get("/rankings")
def rankings(
    store_id: Optional[int] = None,
    period: str = Query("yesterday", pattern="^(yesterday|last_week)$"),
    dimension: str = Query("shop", pattern="^(shop|team)$"),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """龙虎榜:销量 / 销售额(USD)/ 利润(USD)。period 切窗口,dimension 切聚合维度。

    dimension=team 按 amz_shop_list.Marketing_Team 分组(展示维度,L1b),可见行先被 sid scope 夹。
    """
    empty = {
        "date": "", "period": period, "dimension": dimension,
        "totals": {"sales_volume": 0, "sales_amount": 0.0, "profit": 0.0},
        "rankings": {"sales_volume": [], "sales_amount": [], "profit": []},
        "scope_label": "无可见店铺",
    }
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            empty["scope_label"] = scope_label
            return empty

        cache_key = ("rankings", current_user.id, store_id, period, dimension)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_rankings(conn, sid_filter, period, dimension)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




@router.get("/sku-anomaly")
def sku_anomaly(
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """按店铺 SKU 异动:近 7d vs 上 7d 父 ASIN 销量环比,每店 Top3 涨 / Top3 跌。"""
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return {"shops": [], "scope_label": scope_label}

        cache_key = ("sku-anomaly", current_user.id, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        shops = fetch_sku_anomaly(conn, sid_filter)
        result = {"shops": shops, "scope_label": scope_label}
        _cache_set(cache_key, result)
        return result




@router.get("/charts")
def charts(
    store_id: Optional[int] = None,
    range: str = Query("month", pattern="^(month|last_month|year)$"),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """图表:各店销售额占比(饼)/ 各店利润占比(饼)/ 近30天趋势(线,今年vs去年)/ 各品类销售额(柱,组感知)。"""
    empty = {
        "range": range, "sales_by_shop": [], "profit_by_shop": [],
        "daily_trend": [], "category_bar": [], "scope_label": "无可见店铺",
    }
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            empty["scope_label"] = scope_label
            return empty

        cache_key = ("charts", current_user.id, store_id, range)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_charts(conn, sid_filter, range)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




@router.get("/stores")
def stores(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """返回当前用户可见的店铺下拉。admin 看全部 stores 表;普通员工走 ACL。"""
    if is_admin(current_user):
        ss = db.query(Store).filter(Store.status == "active").order_by(Store.name).all()
    else:
        visible_ids = get_user_visible_store_ids(current_user, db)
        if not visible_ids:
            return []
        ss = db.query(Store).filter(Store.id.in_(visible_ids)).order_by(Store.name).all()
    return [{"id": s.id, "name": s.name, "code": s.code, "region": s.region} for s in ss]
