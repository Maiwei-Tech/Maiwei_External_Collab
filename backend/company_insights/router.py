"""Company insights has its own menu permission AND existing store ACL."""
from datetime import datetime, timedelta
from typing import Literal
import sqlite3
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.models import User, UserAlias
from database import get_db
from portal.menu_access import require_menu
from . import service
from .calendar import SITES, market_calendar
from .schemas import InsightFilters, ImageScanRequest
from . import similarity, similarity_source, similarity_store, references, reference_source
from .investment_router import router as investment_router

router = APIRouter(prefix="/api/company-insights", tags=["公司经营全景"])
access = require_menu("company_insights")
router.include_router(investment_router)


def business_day():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date() - timedelta(days=1)


def _engine():
    from mwkj2_api.inventory_router import _get_engine
    return _get_engine()


def _shops(conn, user, db):
    from mwkj2_api.inventory_router import _resolve_unselected_sid_filter
    return service.load_shops(conn, _resolve_unselected_sid_filter(user, db, conn))


@router.get("/overview")
def overview(site: str = Query("all", max_length=12),
             business: Literal["all", "jp", "ph", "unknown"] = "all",
             team: str = Query("all", max_length=100), days: int = Query(28, ge=7, le=90),
             current_user: User = Depends(access), db: Session = Depends(get_db)):
    if days not in (7, 28, 90):
        raise HTTPException(422, "统计窗口仅支持7、28、90天")
    if site != "all" and site not in {*SITES, "UNKNOWN"}:
        raise HTTPException(422, "站点无效")
    as_of = business_day()
    filters = InsightFilters(site=site, business=business, team=team, days=days)
    try:
        with _engine().connect() as conn:
            shops = _shops(conn, current_user, db)  
            selected = service.select_shops(shops, site=filters.site, business=filters.business, team=filters.team)
            key = ("overview-v1", tuple(shop["sid"] for shop in selected), as_of, days)
            result = service.CACHE.get_or_set(key, lambda: service.load_overview(conn, selected, as_of, days))
            return {**result, "scopeLabel": "当前账号可见店铺", "filters": {
                "sites": sorted({shop["site"] for shop in shops}),
                "teams": sorted({shop["team"] for shop in service.select_shops(shops, business=business) if shop.get("team")})}}
    except SQLAlchemyError as exc:
        raise HTTPException(503, "经营数据源繁忙或不可用，请稍后重试。") from exc


@router.get("/shops/{sid}/products")
def products(sid: str, page: int = Query(1, ge=1, le=10000), search: str = Query("", max_length=100),
             production_days: int = Query(10, ge=0, le=180), transit_days: int = Query(45, ge=0, le=180),
             buffer_days: int = Query(14, ge=0, le=90),
             current_user: User = Depends(access), db: Session = Depends(get_db)):
    as_of = business_day()
    try:
        with _engine().connect() as conn:
            shops = _shops(conn, current_user, db)
            shop = next((shop for shop in shops if shop["sid"] == sid), None)
            if shop is None or not sid.isdigit():
                raise HTTPException(404, "店铺不存在或不在当前账号可见范围。")
            key = ("products-v1", sid, as_of, page, search)
            result = service.CACHE.get_or_set(key, lambda: service.load_products(conn, sid, as_of, page, search))
            calendar = market_calendar(shop["site"], as_of + timedelta(days=1), production_days=production_days,
                                       transit_days=transit_days, buffer_days=buffer_days)
            return {**result, "shop": shop, "calendar": calendar,
                    "opportunities": service.planning_opportunities(result["products"], calendar),
                    "opportunityScope": "仅当前页商品；内容匹配候选，未训练协同过滤模型。"}
    except SQLAlchemyError as exc:
        raise HTTPException(503, "商品数据源繁忙或不可用，请稍后重试。") from exc


@router.get("/calendar")
def calendar(site: str = Query("UK", max_length=12), horizon: int = Query(120, ge=7, le=365),
             production_days: int = Query(10, ge=0, le=180), transit_days: int = Query(45, ge=0, le=180),
             buffer_days: int = Query(14, ge=0, le=90), _: User = Depends(access)):
    return market_calendar(site, business_day() + timedelta(days=1), horizon=horizon,
                           production_days=production_days, transit_days=transit_days, buffer_days=buffer_days)


@router.get("/cross-shop")
def cross_shop(sku: str = Query(..., min_length=1, max_length=100),
               business: Literal["all", "jp", "ph", "unknown"] = "all",
               site: str = Query("all", max_length=12), team: str = Query("all", max_length=100),
               current_user: User = Depends(access), db: Session = Depends(get_db)):
    try:
        with _engine().connect() as conn:
            shops = _shops(conn, current_user, db)
            selected = service.select_shops(shops, business=business, site=site, team=team)
            return service.cross_shop(conn, selected, sku.strip())
    except SQLAlchemyError as exc:
        raise HTTPException(503, "跨店货盘数据源繁忙或不可用，请稍后重试。") from exc


@router.get("/origins")
def origins(business: Literal["all", "jp", "ph", "unknown"] = "all",
            site: str = Query("all", max_length=12), team: str = Query("all", max_length=100),
            current_user: User = Depends(access), db: Session = Depends(get_db)):
    if site != "all" and site not in {*SITES, "UNKNOWN"}:
        raise HTTPException(422, "站点无效")
    today = business_day() + timedelta(days=1)
    try:
        with _engine().connect() as conn:
            shops = service.select_shops(_shops(conn, current_user, db), business=business, site=site, team=team)
            key = ("origins-v1", tuple(shop["sid"] for shop in shops), today)
            return service.CACHE.get_or_set(key, lambda: service.load_origins(conn, shops, today))
    except SQLAlchemyError as exc:
        raise HTTPException(503, "原点货盘数据源繁忙或不可用，请稍后重试。") from exc


def _similarity_catalog(user, db, business, site, team):
    if site != "all" and site not in {*SITES, "UNKNOWN"}:
        raise HTTPException(422, "站点无效")
    try:
        with _engine().connect() as conn:
            shops = service.select_shops(_shops(conn, user, db), business=business, site=site, team=team)
            key = ("similarity-catalog-v1", tuple(sorted(s['sid'] for s in shops)))
            products = similarity_source.CATALOG_CACHE.get_or_set(key, lambda: similarity_source.load_catalog(conn, shops))
        return shops, products
    except SQLAlchemyError as exc:
        raise HTTPException(503, "雷同分析数据源繁忙或不可用，请稍后重试。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/similarity")
def similarity_report(business: Literal["all", "jp", "ph", "unknown"] = "all",
                      site: str = Query("all", max_length=12), team: str = Query("all", max_length=100),
                      same_site: bool = True, sid: str = Query("", max_length=20),
                      operator: str = Query("", max_length=100), developer_id: str = Query("", max_length=120),
                      kind: Literal["all", "candidate", "sku", "asin", "competitor", "image", "visual"] = "all",
                      group_id: str = Query("", max_length=24), page: int = Query(1, ge=1, le=10000),
                      current_user: User = Depends(access), db: Session = Depends(get_db)):
    shops, products = _similarity_catalog(current_user, db, business, site, team)
    if sid and sid not in {s['sid'] for s in shops}:
        raise HTTPException(404, "店铺不存在或不在当前范围")
    try:
        scans = similarity_store.load_scans([similarity.scan_key(p) for p in products.values() if p['image']])
    except (sqlite3.Error, ValueError, OSError) as exc:
        raise HTTPException(503, "图片识别记录暂不可读，请重试；未将读取失败算作未识别。") from exc
    report = similarity.build_report(products, shops, scans, same_site=same_site)
    groups = report.pop('groups')
    if group_id:
        group = next((g for g in groups if g['id'] == group_id), None)
        if group is None:
            raise HTTPException(404, "该线索不存在或已不在当前权限范围")
        return similarity.group_detail(group, products, shops, (page - 1) * 50)
    shop_map = {s['sid']: s for s in shops}
    def matches(s, sku):
        product = products[sku]
        identity = ('uid:' + product['developerId']) if product.get('developerId') else ('name:' + product['developer'])
        return ((not sid or s == sid) and (not operator or shop_map[s].get('operator') == operator)
                and (not developer_id or identity == developer_id))
    filtered = [g for g in groups if (kind == 'all' or g['kind'] == kind or (kind == 'candidate' and g['kind'] != 'sku'))
                and any(matches(s, sku) for s, sku in g['nodes'])]
    return {**report, 'asOf': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
            'catalogNote': '当前在售货盘，独立于经营统计时间窗；货盘缓存最多10分钟，图搜记录有效期1天。',
            'groupTotal': len(filtered), 'page': page, 'pageSize': 20,
            'groups': [similarity.group_detail(g, products, shops, limit=4) for g in filtered[(page - 1) * 20:page * 20]]}


@router.post("/similarity/scan-images")
def scan_similarity_images(body: ImageScanRequest,
                           business: Literal["all", "jp", "ph", "unknown"] = "all",
                           site: str = Query("all", max_length=12), team: str = Query("all", max_length=100),
                           current_user: User = Depends(access), db: Session = Depends(get_db)):
    actor = current_user.id
    shops, products = _similarity_catalog(current_user, db, business, site, team)
    
    db.rollback()
    try:
        receipts = similarity_source.scan_batch(products, actor, body.max_images)
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise HTTPException(503, "图片识别记录暂不可用，请稍后重试。") from exc
    return {'receipts': receipts, 'maxImages': body.max_images,
            'note': '本批识别已留存操作人、时间、SKU、图片哈希及结果。失败保留原因，5分钟后可重试。'}


def _reference_identities(db):
    from config import config
    return references.identity_map(db.query(User.id, User.full_name, User.is_active).all(),
                                   db.query(UserAlias.user_id, UserAlias.alias).all(),
                                   config.get('listing', {}).get('artwork_legacy_accounts') or {})


def _reference_data(user, db, business, site, team):
    if site != 'all' and site not in {*SITES, 'UNKNOWN'}:
        raise HTTPException(422, '站点无效')
    with _engine().connect() as conn:
        shops = service.select_shops(_shops(conn, user, db), business=business, site=site, team=team)
        people = _reference_identities(db)
        db.rollback()  
        key = ('references-v1', tuple(sorted(s['sid'] for s in shops)))
        raw = reference_source.CACHE.get_or_set(key, lambda: reference_source.load_source(conn, shops))
    shops = [dict(s, sellerState=raw['sellerStates'].get(s['sid'], 'unverified')) for s in shops]
    return shops, raw, people


@router.get('/references')
def reference_comparisons(business: Literal['all', 'jp', 'ph', 'unknown'] = 'all',
                         site: str = Query('all', max_length=12), team: str = Query('all', max_length=100),
                         status: Literal['all', 'later', 'earlier', 'same_day', 'same', 'pending', 'mismatch'] = 'all',
                         person: str = Query('', max_length=120), target: str = Query('', max_length=120),
                         search: str = Query('', max_length=100), page: int = Query(1, ge=1, le=10000),
                         pair_id: str = Query('', max_length=24), link_page: int = Query(1, ge=1, le=10000),
                         current_user: User = Depends(access), db: Session = Depends(get_db)):
    try:
        shops, raw, identities = _reference_data(current_user, db, business, site, team)
        report = references.build_report(raw['rows'], raw['profiles'], raw['references'], shops, identities,
                                         datetime.fromisoformat(raw['asOf']).date())
    except SQLAlchemyError as exc:
        raise HTTPException(503, '引用对照数据源繁忙或不可用，请稍后重试。') from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    pairs = report.pop('pairs')
    def project(pair, offset=0, limit=3):
        return {**pair, **{side: {**pair[side], 'links': pair[side]['links'][offset:offset+limit],
                                'linkTotal': len(pair[side]['links'])} for side in ('source', 'target')}}
    if pair_id:
        pair = next((p for p in pairs if p['id'] == pair_id), None)
        if pair is None:
            raise HTTPException(404, '对照已不在当前权限或筛选范围，请刷新。')
        return project(pair, (link_page-1)*50, 50)
    filtered = [p for p in pairs if (status == 'all' or p['status'] == status)
                and (not person or p['source']['person']['id'] == person)
                and (not target or p['target']['person']['id'] == target)
                and (not search.strip() or search.strip().casefold() in ' '.join(
                    [p['sourceSku'], p['referenceAsin'], p['source']['person']['name'], p['target']['person']['name']] + [str(r.get(k) or '') for side in ('source', 'target')
                        for r in p[side]['links'] for k in ('name', 'sku', 'msku', 'shop')]).casefold())]
    return {**report, 'asOf': raw['asOf'], 'total': len(filtered), 'page': page, 'pageSize': 8,
            'pairs': [project(p) for p in filtered[(page-1)*8:page*8]]}
