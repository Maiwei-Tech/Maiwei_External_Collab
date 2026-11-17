"""负责人看板(amz-person)endpoints — /stores /persons /summary /by-group /by-category

只读 business_db,所有端点要求登录。门户原生模块,迁自 mwkj2 person.html 驱动的端点:
  顶部 5 KPI 卡(销售额 USD/CNY + 销量 + 近7天日均单 + 在售/库存组感知 + 利润 CNY,当月 vs 上月同期)
  + 销售额/利润占比双饼图(person↔shop 下钻)+ 各品类销售额 TOP10 柱状图。
  负责人 = **展示分组维度**(5 个 GROUP_LEADERS),其选项 / 可见行被 store-scope 收敛。

ACL 策略(照搬 amz_inventory / restock_board,scope 键 = **sid**):
- 鉴权:get_current_active_user(登录即可)
- 数据 scope:走 `stores.acl.get_user_visible_store_ids()` 按店铺维度过滤
  - admin → 全部店铺(sid_filter=None,不限制)
  - 部门组长 / 普通员工 → 仅可见店铺
- ID 翻译:门户 Store.name → amz_shop_list.Shop_Name → amz_shop_list.sid → 业务库各表 sid 字段
  (sale_all.sid / margin.sid / listing.sid / fba.sid 全部按 sid JOIN,故统一 sid-scope)
- 菜单可见性 = `amz` 菜单 ACL(与库存 / 广告概览同一 ACL,默认仅 admin)

严禁保留 mwkj2 的 person_in_charge / Merchandising / Marketing_Team / group_type 任何**数据范围**
过滤(一律换 sid store-scope);但 person / dimension / group / 品类 作为**展示维度**保留(L1b)。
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
    fetch_persons,
    fetch_summary,
    empty_summary,
    fetch_by_group,
    fetch_by_category,
)

router = APIRouter(prefix="/api/amz-person", tags=["亚马逊-负责人看板"])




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
    """返回业务库 sid 列表 (varchar) 用于 WHERE.

    None  = admin / 不限制
    []    = 普通员工无可见店铺 → 调用方应短路返回空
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




@router.get("/persons")
def persons(
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """负责人下拉(展示维度,5 个 GROUP_LEADERS)。选项随 store-scope 收敛(L1b)。"""
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return {"persons": [], "scope_label": scope_label}

        cache_key = ("persons", current_user.id, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = {"persons": fetch_persons(conn, sid_filter), "scope_label": scope_label}
        _cache_set(cache_key, data)
        return data




@router.get("/summary")
def summary(
    person: Optional[str] = None,
    group: str = Query("all", pattern="^(all|jp|ph)$"),
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """顶部 5 KPI 卡(当月 vs 上月同期)。

    person(具体负责人 / None|all 全部,展示维度);group=all|jp|ph 影响 KPI 卡4 库存口径回退。
    合并 mwkj2 /gmv + /avg-daily-sales-7days + /listing-count 一次返回。
    """
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            data = empty_summary()
            data["scope_label"] = scope_label
            return data

        cache_key = ("summary", current_user.id, person or "", group, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_summary(conn, person, group, sid_filter)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




@router.get("/by-group")
def by_group(
    metric: str = Query("gmv", pattern="^(gmv|profit)$"),
    dimension: str = Query("person", pattern="^(person|shop|merchandising)$"),
    person: Optional[str] = None,
    group: str = Query("all", pattern="^(all|jp|ph)$"),
    start: Optional[str] = None,
    end: Optional[str] = None,
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """销售额(USD)或利润(CNY)占比饼图。选定具体 person 时自动 shop 下钻(动态标题)。

    metric=gmv|profit;dimension=person|shop|merchandising;start/end 默认本月。
    """
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return {"metric": metric, "dimension": dimension, "items": [], "scope_label": scope_label}

        cache_key = ("by_group", current_user.id, metric, dimension, person or "", group, start or "", end or "", store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        items = fetch_by_group(conn, metric, dimension, person, group, start, end, sid_filter)
        
        effective_dim = "shop" if (person and person != "all") else dimension
        data = {
            "metric": metric,
            "dimension": effective_dim,
            "person": person or "all",
            "items": items,
            "scope_label": scope_label,
        }
        _cache_set(cache_key, data)
        return data




@router.get("/by-category")
def by_category(
    person: Optional[str] = None,
    group: str = Query("all", pattern="^(all|jp|ph)$"),
    start: Optional[str] = None,
    end: Optional[str] = None,
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """各品类销售额(USD)TOP10 柱状图。store-scope sid IN(...);person 叠加为展示过滤。"""
    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            return {"items": [], "scope_label": scope_label}

        cache_key = ("by_category", current_user.id, person or "", group, start or "", end or "", store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        items = fetch_by_category(conn, person, group, start, end, sid_filter)
        data = {"items": items, "scope_label": scope_label}
        _cache_set(cache_key, data)
        return data
