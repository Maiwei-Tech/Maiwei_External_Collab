"""经营驾驶舱(amz-bi)endpoints — /stores /teams /summary /share /trend /rankings /distribution

只读 business_db,所有端点要求登录。门户原生模块,迁自 mwkj2 routes.js 经营看板:
  MTD 核心 KPI(USD/CNY + 环比)+ 占比图 + 销售趋势(日30/周4/月4)+ 龙虎榜(组感知)
  + 国家分布 + 品类 TOP + 目标达成。

ACL 策略(照搬 amz_inventory / restock_board,aclKind=sid,与库存 pilot 同):
- 鉴权:get_current_active_user(登录即可)
- 数据 scope:走 `stores.acl.get_user_visible_store_ids()` 按店铺维度过滤
  - admin → 全部店铺(sid_filter=None,不限制)
  - 部门组长 / 普通员工 → 仅可见店铺
- ID 翻译:门户 Store.name → amz_shop_list.Shop_Name → amz_shop_list.sid → 各业务表 sid
- 菜单可见性 = `amz` 菜单 ACL(与库存总览 / 广告概览同一 ACL,默认仅 admin)

mwkj2 经营看板用 group_type(all/jp/ph)+ person + merchandising 三个 WHERE 既做 ACL 又做
展示(D3 红线)。门户**删掉作为 ACL 的数据闸门**(由 store-scope sid IN(...) 接管),
group / team / merchandising 一律保留为**展示维度**(L1b),其可见行被 store-scope 收敛。
"""
import time as _time
from typing import List, Optional, Dict, Any

from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy import create_engine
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
    parse_mtd_range,
    fetch_teams,
    fetch_summary,
    empty_summary,
    fetch_share,
    fetch_trend,
    fetch_rankings,
    fetch_distribution,
)

router = APIRouter(prefix="/api/amz-bi", tags=["亚马逊-经营驾驶舱"])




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
    if len(_CACHE) > 80:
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
    """返回业务库 sid 列表(varchar)用于 WHERE。

    None  = admin / 不限制
    []    = 普通员工无可见店铺 → 调用方应短路返回空结构(绝不裸查)
    list  = 限制 sid IN(...)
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




@router.get("/stores")
def stores(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """返回当前用户可见的店铺下拉。admin 看全部 active stores;普通员工走 ACL。"""
    if is_admin(current_user):
        ss = db.query(Store).filter(Store.status == "active").order_by(Store.name).all()
    else:
        visible_ids = get_user_visible_store_ids(current_user, db)
        if not visible_ids:
            return []
        ss = db.query(Store).filter(Store.id.in_(visible_ids)).order_by(Store.name).all()
    return [{"id": s.id, "name": s.name, "code": s.code, "region": s.region} for s in ss]




@router.get("/teams")
def teams(
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """展示维度小组下拉 + jp/ph/other 分桶标记。shop_count 随 store-scope 收敛。"""
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return {"teams": [], "scope_label": scope_label}

        cache_key = ("teams", current_user.id, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = {"teams": fetch_teams(conn, sid_filter), "scope_label": scope_label}
        _cache_set(cache_key, data)
        return data




@router.get("/summary")
def summary(
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """MTD 核心 KPI(本月销售额 USD/CNY、销量、利润 CNY、近7日均单、利润率)+ 上月同段环比。"""
    rng = parse_mtd_range()
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return empty_summary(rng, scope_label)

        cache_key = ("summary", current_user.id, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_summary(conn, rng, sid_filter)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




@router.get("/share")
def share(
    dimension: str = Query("group", pattern="^(group|merchandising)$"),
    metric: str = Query("revenue", pattern="^(revenue|volume|profit)$"),
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """占比图:按 group(小组)或 merchandising(运营)聚合 revenue(USD)/volume/profit(CNY)。

    dimension 由前端按桶决定(精铺/铺货视图→merchandising,全部视图→group,对齐 mwkj2 _shareDimension);
    每项带 bucket(组感知上色 L1c)。窗口 = 本月 MTD。
    """
    rng = parse_mtd_range()
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return {"dimension": dimension, "metric": metric, "currency": "",
                    "items": [], "scope_label": scope_label}

        cache_key = ("share", current_user.id, dimension, metric, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_share(conn, dimension, metric, rng, sid_filter)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




@router.get("/trend")
def trend(
    span: str = Query("daily30", pattern="^(daily30|weekly4|monthly4)$"),
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """销售趋势(USD):daily30(近30天 + 去年同比 compare)/ weekly4(近4周)/ monthly4(近4月)。"""
    rng = parse_mtd_range()
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return {"span": span, "currency": "USD", "points": [], "scope_label": scope_label}

        cache_key = ("trend", current_user.id, span, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_trend(conn, span, rng, sid_filter)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




@router.get("/rankings")
def rankings(
    window: str = Query("day", pattern="^(day|week)$"),
    date: Optional[str] = None,
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """龙虎榜(运营维度):销量 / 销售额(USD)/ 利润(CNY)/ 销售密度四榜 + 上期基线 totals。

    window=day(昨日,数据延迟1天)| week(近7天)。组感知 L1c:每行带 bucket,
    销售密度仅铺货(ph)行有意义(精铺无此口径,density=None,前端按行隐藏)。
    """
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return {
                "window": window, "date": "", "totals": {}, "base_totals": {},
                "rankings": {"sales_volume": [], "sales_amount": [], "profit": [], "density": []},
                "scope_label": scope_label,
            }

        cache_key = ("rankings", current_user.id, window, date or "", store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_rankings(conn, window, date, sid_filter)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




@router.get("/distribution")
def distribution(
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """分布三合一:国家(销售额USD / 利润CNY / 店铺人员数)+ 品类 TOP10(USD)+ 目标达成(JP三组)。

    窗口 = 本月 MTD。目标卡仅精铺(target 表仅 JP 三组),品类卡偏铺货(前端按视图取舍)。
    """
    rng = parse_mtd_range()
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return {"country": {"sales": [], "profit": [], "staff": []},
                    "category": [], "targets": [], "scope_label": scope_label}

        cache_key = ("distribution", current_user.id, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_distribution(conn, rng, sid_filter)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data
