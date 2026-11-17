"""See the collaboration README for environment and data scope."""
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
    translate_portal_names_to_shop_names,
    parse_ads_date_range,
    fetch_teams,
    fetch_summary,
    empty_summary,
    fetch_shops,
)

router = APIRouter(prefix="/api/amz-ads-overview", tags=["亚马逊-广告概览"])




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




def _resolve_user_shop_filter(
    current_user: User,
    db: Session,
    business_conn,
    explicit_store_id: Optional[int] = None,
) -> Optional[List[str]]:
    """返回业务库 shop_name(Shop_Name 全名)列表用于 WHERE。

    None  = admin / 不限制
    []    = 普通员工无可见店铺 → 调用方应短路返回空(绝不裸查)
    list  = 限制 shop_name IN(...)
    """
    
    if explicit_store_id is not None:
        if not is_admin(current_user):
            visible_ids = get_user_visible_store_ids(current_user, db)
            if explicit_store_id not in visible_ids:
                raise HTTPException(403, "无权访问该店铺")
        store = db.query(Store).filter(Store.id == explicit_store_id).first()
        if not store:
            raise HTTPException(404, "店铺不存在")
        names = translate_portal_names_to_shop_names(business_conn, [store.name])
        return names if names else []

    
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
    return translate_portal_names_to_shop_names(business_conn, portal_names)


def _scope_label(shop_filter: Optional[List[str]]) -> str:
    if shop_filter is None:
        return "全部店铺"
    if not shop_filter:
        return "无可见店铺"
    return f"我的 {len(shop_filter)} 个店铺"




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
    """小组下拉 + jp/ph/other 分桶标记。shop_count 随 store-scope 收敛。"""
    eng = _get_engine()
    with eng.connect() as conn:
        shop_filter = _resolve_user_shop_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(shop_filter)
        if shop_filter == []:
            return {"teams": [], "scope_label": scope_label}

        cache_key = ("teams", current_user.id, store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = {"teams": fetch_teams(conn, shop_filter), "scope_label": scope_label}
        _cache_set(cache_key, data)
        return data




@router.get("/summary")
def summary(
    group: str = Query("all", pattern="^(all|jp|ph)$"),
    team: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """顶部 9 KPI 卡(全部 USD)+ baseline 环比。

    group=all|jp|ph(展示桶,team 优先级更高);start/end 默认昨日,end 钳位 ≤ 昨日;
    yesterday = 主窗口,baseline_7d = 紧邻 start 之前同长度窗口(键名沿用 mwkj2)。
    """
    rng = parse_ads_date_range(start, end)
    eng = _get_engine()
    with eng.connect() as conn:
        shop_filter = _resolve_user_shop_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(shop_filter)
        if shop_filter == []:
            return empty_summary(group, rng, scope_label)

        cache_key = ("summary", current_user.id, group, team or "", rng["start"], rng["end"], store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        data = fetch_summary(conn, group, team, rng, shop_filter)
        data["scope_label"] = scope_label
        _cache_set(cache_key, data)
        return data




@router.get("/shops")
def shops(
    group: str = Query("all", pattern="^(all|jp|ph)$"),
    team: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    store_id: Optional[int] = None,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """店铺明细表(每店一行,原币种)+ 7d cost sparkline + 利润。默认按 cost 倒序。"""
    rng = parse_ads_date_range(start, end)
    eng = _get_engine()
    with eng.connect() as conn:
        shop_filter = _resolve_user_shop_filter(current_user, db, conn, store_id)
        scope_label = _scope_label(shop_filter)
        if shop_filter == []:
            return {
                "date": rng["end"],
                "range": {
                    "start": rng["start"], "end": rng["end"], "days": rng["days"],
                    "base_start": rng["base_start"], "base_end": rng["base_end"],
                },
                "group": group,
                "shops": [],
                "scope_label": scope_label,
            }

        cache_key = ("shops", current_user.id, group, team or "", rng["start"], rng["end"], store_id)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        shop_rows = fetch_shops(conn, group, team, rng, shop_filter)
        data = {
            "date": rng["end"],
            "range": {
                "start": rng["start"], "end": rng["end"], "days": rng["days"],
                "base_start": rng["base_start"], "base_end": rng["base_end"],
            },
            "group": group,
            "shops": shop_rows,
            "scope_label": scope_label,
        }
        _cache_set(cache_key, data)
        return data
