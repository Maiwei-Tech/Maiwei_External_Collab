"""库存总览(amz-inventory)endpoints — /summary /list /stores

只读 business_db,所有端点要求登录。门户原生模块,只做库存健康必需的:
KPI 卡 + 每 ASIN 库存健康表 + 按品类聚合(柱状图)。

ACL 策略(照搬 restock_board):
- 鉴权:get_current_active_user(登录即可)
- 数据 scope:走 `stores.acl.get_user_visible_store_ids()` 按店铺维度过滤
  - admin → 全部 active 店铺(sid_filter=None,不限制)
  - 部门组长 / 普通员工 → 仅可见店铺
- ID 翻译:门户 Store.name → amz_shop_list.Shop_Name → amz_shop_list.sid → 业务库各表 sid 字段
- 菜单可见性 = `amz` 菜单 ACL(默认仅 admin,需 admin 后台显式分配)

严禁保留 mwkj2 的 person_in_charge / Merchandising / Marketing_Team / group_type 任何过滤,
一律换成上面的 store-scope sid IN(...)。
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
    fetch_inventory_overview,
    fetch_inventory_health_rows,
    translate_portal_names_to_sids,
    _thresholds_for_team,
    _classify_health,
)

router = APIRouter(prefix="/api/amz-inventory", tags=["亚马逊-库存总览"])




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
    """KPI 卡:总库存 / 在途 / 近30天上新 / 新品日均销量 / 超龄件数 / 超龄率。"""
    empty = {
        "total_inventory": 0,
        "inbound_inventory": 0,
        "new_product_count": 0,
        "avg_daily_sales": 0.0,
        "over_age_qty": 0,
        "over_age_rate": 0.0,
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

        data = fetch_inventory_overview(conn, sid_filter)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




def _get_or_build_health_rows(
    current_user: User,
    db: Session,
    scope: str,
    store_id: Optional[int],
    keyword: Optional[str],
) -> tuple:
    """返回 (rows, scope_label)。60s 内同一 (user,scope,store,keyword) 共享一次工作。"""
    cache_key = ("rows", current_user.id, scope, store_id, keyword or "")
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    eng = _get_engine()
    with eng.connect() as conn:
        sid_filter = _resolve_user_sid_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(sid_filter)
        if sid_filter == []:
            result = ([], scope_label)
            _cache_set(cache_key, result)
            return result
        rows = fetch_inventory_health_rows(conn, scope, sid_filter, keyword)
    result = (rows, scope_label)
    _cache_set(cache_key, result)
    return result


@router.get("/list")
def list_asins(
    scope: str = Query("new", pattern="^(new|all)$"),
    store_id: Optional[int] = None,
    category: Optional[str] = None,
    keyword: Optional[str] = None,
    health: str = Query("all", pattern="^(all|short|healthy|overstock)$"),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """每 ASIN 库存健康主表 + by_category 聚合(柱状图)。

    scope=new(近 90~7 天新品)/ all(全部在售)。category/keyword/health 过滤;
    按 available_days 升序(越缺越靠前)分页。
    """
    rows, scope_label = _get_or_build_health_rows(current_user, db, scope, store_id, keyword)
    if not rows:
        return {
            "items": [], "total": 0, "page": page, "size": size,
            "by_category": [], "scope_label": scope_label,
        }

    
    
    
    
    
    
    cat_acc: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        cat = r["category"]
        acc = cat_acc.setdefault(
            cat, {"inventory": 0, "sales_7d": 0, "count": 0, "jp": 0, "ph": 0}
        )
        acc["inventory"] += r["inventory"]
        acc["sales_7d"] += r["sales_7d"]
        acc["count"] += 1
        
        if _thresholds_for_team(r.get("marketing_team")) == (45, 120):
            acc["jp"] += 1
        else:
            acc["ph"] += 1
    by_category = []
    for name, acc in cat_acc.items():
        avg_daily = acc["sales_7d"] / 7.0
        if avg_daily > 0:
            avail = round(acc["inventory"] / avg_daily, 1)
        elif acc["inventory"] == 0:
            avail = 0.0
        else:
            avail = 999.0
        
        if acc["jp"] > acc["ph"]:
            thr_min, thr_max = (45, 120)
        else:
            thr_min, thr_max = (15, 90)
        cat_health = _classify_health(avail, thr_min, thr_max)
        by_category.append({
            "name": name,
            "available_days": avail,
            "inventory": acc["inventory"],
            "sales_7d": acc["sales_7d"],
            "count": acc["count"],
            "health": cat_health,
        })
    
    by_category.sort(key=lambda x: x["available_days"])

    
    items_view = list(rows)
    if category:
        items_view = [e for e in items_view if e["category"] == category]
    if health != "all":
        items_view = [e for e in items_view if e["health"] == health]

    
    items_view.sort(key=lambda x: x["available_days"])

    total = len(items_view)
    items = items_view[(page - 1) * size: page * size]

    return {
        "items": items,
        "total": total,
        "page": page,
        "size": size,
        "by_category": by_category,
        "scope_label": scope_label,
    }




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
