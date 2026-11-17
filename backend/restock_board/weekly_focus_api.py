"""Weekly Listing reads and explicit, owner-scoped generation/review commands."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.models import User, UserAlias
from database import get_db
from portal.menu_access import require_any_menu
from restock_board.weekly_focus import week_start
from restock_board.weekly_focus_source import fetch_listing_portfolio, attach_operating_grades
from restock_board.weekly_focus_queue import build_weekly_queue
from restock_board.scope_options import expand_shop_options
from restock_board.weekly_focus_store import WeeklyFocusBatch, WeeklyFocusItem, complete_weekly_review


router = APIRouter(prefix="/api/restock-suggestions", tags=["产品经营周重点"])


@router.get("/shipping-launch")
def shipping_launch_progress(
    shop: str = "all",
    operator: str = "all",
    team: str = "all",
    search: str | None = None,
    status: str = Query("all", pattern="^(all|launched|pending|unresolved)$"),
    page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    """Show shipment records even before a product enters the operating queue."""
    from mwkj2_api.inventory_router import (
        _get_engine, _resolve_sid_filter, _resolve_restock_operator_scope,
    )
    from restock_board.shipping_launch import fetch_shipping_launch_progress

    terms = [value.strip() for value in str(search or "").splitlines() if value.strip()]
    if len(terms) > 50 or any(len(value) > 120 for value in terms):
        raise HTTPException(422, "关键词最多50行，每行最多120个字符")
    try:
        with _get_engine().connect() as conn:
            sid_filter = _resolve_sid_filter(current_user, db, conn)
            operator_scope = _resolve_restock_operator_scope(current_user, db)
            from restock_board.scope_options import resolve_pan_eu_scope
            shop, sid_filter = resolve_pan_eu_scope(conn, shop, sid_filter, operator_scope)
            return fetch_shipping_launch_progress(
                conn, sid_filter=sid_filter, operator_scope=operator_scope,
                shop=shop, operator=operator, team=team,
                search="\n".join(terms), status=status, page=page, size=size,
            )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(503, "发货与开售数据暂不可用，请稍后重试") from exc


@router.get("/listing-queue/rank")
def listing_rank(sid: str, asin: str,
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    import re
    from mwkj2_api.inventory_router import (_get_engine, _resolve_sid_filter,
        _resolve_restock_operator_scope)
    from restock_board.weekly_focus_rank import fetch_catalog_ranks
    from listing.services.sp_api_client import SpApiError
    sid, asin = sid.strip(), asin.strip().upper()
    if not sid.isdigit() or not re.fullmatch(r"[A-Z0-9]{10}", asin):
        raise HTTPException(422, "需要有效的SID和ASIN")
    try:
        with _get_engine().connect() as conn:
            sids = _resolve_sid_filter(current_user, db, conn)
            names = _resolve_restock_operator_scope(current_user, db)
            if sids is not None and sid not in {str(s) for s in sids}:
                raise HTTPException(403, "当前店铺不在授权范围")
            rows = conn.execute(text("""SELECT DISTINCT s.Merchandising
                FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
                WHERE l.sid=:sid AND l.status='1' AND l.is_delete='0'
                  AND (l.asin=:asin OR l.parent_asin=:asin)
            """), dict(sid=sid, asin=asin)).scalars().all()
            if not rows or any(not name or (names is not None and name not in names) for name in rows):
                raise HTTPException(403, "当前Listing不在授权范围")
            auth = conn.execute(text("""SELECT sp.refresh_token,sp.marketplace_id,sp.region
                FROM amz_shop_list s JOIN sp_shop_auth sp ON sp.name=s.Shop_Name
                  AND sp.marketplace_id=s.marketplace_id AND sp.is_active=1
                WHERE s.sid=:sid ORDER BY sp.id DESC LIMIT 1
            """), dict(sid=sid)).mappings().first()
            if not auth:
                raise HTTPException(409, "当前店铺没有可用目录授权")
            auth = dict(auth)
        
        return fetch_catalog_ranks(sid=sid, asin=asin, auth=auth)
    except (SQLAlchemyError, SpApiError) as exc:
        raise HTTPException(503, "排名查询暂不可用，请稍后重试") from exc


def load_generation_portfolio(db, user, *, today):
    """Own full portfolio only: never accept browser filters or another owner ID."""
    from mwkj2_api.inventory_router import (_get_engine, _resolve_sid_filter,
        _resolve_restock_operator_scope, _in_clause)
    with _get_engine().connect() as conn:
        visible_sids = _resolve_sid_filter(user, db, conn)
        visible_names = _resolve_restock_operator_scope(user, db)
        
        
        shops = conn.execute(text("""SELECT sid,Merchandising FROM amz_shop_list
            WHERE Store_status IS NULL OR Store_status <> '授权异常'
        """)).mappings().all()
        owners = canonical_owners(db, [s["Merchandising"] for s in shops])
        owned = [s for s in shops if owners.get(s["Merchandising"]) == user.id]
        if not owned:
            raise HTTPException(409, "没有唯一归属本人的运营店铺，暂不能生成周名单")
        if any((visible_sids is not None and str(s["sid"]) not in {str(v) for v in visible_sids})
               or (visible_names is not None and s["Merchandising"] not in visible_names) for s in owned):
            raise HTTPException(403, "未覆盖本人完整负责范围，不能按部分店铺分配周名额")
        params = {}
        scope = _in_clause(sorted({str(s["sid"]) for s in owned}), params, "owned")
        candidates = [dict(r) for r in conn.execute(text(f"""
            SELECT l.sid,l.asin,l.seller_sku AS sellerSku,l.local_sku AS localSku,
                   l.local_name AS name,l.small_image_url AS imageUrl,
                   s.Shop_Name AS shop,s.Merchandising AS operator
            FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
            WHERE l.sid IN ({scope}) AND l.status='1' AND l.is_delete='0'
            ORDER BY l.sid,l.asin,l.seller_sku LIMIT 50001
        """), params).mappings()]
        if len(candidates) > 50000:
            raise HTTPException(503, "本人Listing范围超出已验证上限")
        attach_operating_grades(conn, candidates, today=today)
        portfolio = fetch_listing_portfolio(conn, candidates, today=today)
    
    for row in portfolio:
        row["operator"] = f"user:{user.id}"
    return portfolio


@router.post("/listing-queue/generate")
def generate_my_week(
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    from mwkj2_api.inventory_router import _get_engine
    from restock_board.weekly_focus_prepare import prepare_operator_focus
    from restock_board.weekly_focus_generation import generate_verified_batch
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    week = week_start(now.date())
    try:
        db.query(WeeklyFocusItem).limit(0).all()
        existing = db.get(WeeklyFocusBatch, (current_user.id, week))
        from restock_board.weekly_focus_store import UPGRADABLE_POLICIES
        if existing is not None and existing.policy_version not in UPGRADABLE_POLICIES:
            return dict(weekStart=week.isoformat(), reused=True, externalActions=False)
        portfolio = load_generation_portfolio(db, current_user, today=now.date())
        if not portfolio:
            raise HTTPException(409, "当前没有可核验的本人Listing，未冻结空周名单")
        prepared = prepare_operator_focus(_get_engine(), db, current_user, portfolio,
            operator=f"user:{current_user.id}", now=datetime.now(ZoneInfo("Asia/Shanghai")))
        if not prepared["metricsReady"]:
            raise HTTPException(409, "完整负责范围尚无利润与销量均核验成功的Listing，未生成名单；请稍后重试")
        
        
        current = load_generation_portfolio(db, current_user, today=now.date())
        def identities(rows):
            return {(str(r["sid"]), r["listingAsin"], r.get("identityComplete"),
                     c["asin"], c["sellerSku"], c.get("localSku"))
                    for r in rows for c in r["children"]}
        if identities(current) != identities(portfolio):
            raise HTTPException(409, "生成期间负责范围发生变化，请重新生成")
        if datetime.now(ZoneInfo("Asia/Shanghai")).date() != now.date():
            raise HTTPException(409, "生成跨过日期边界，请重新生成")
        generate_verified_batch(db, owner_user_id=current_user.id,
            operator=f"user:{current_user.id}", portfolio=prepared["portfolio"],
            scope_complete=True, sources_fresh=prepared["metricsReady"], today=now.date())
        db.commit()
        return dict(weekStart=week.isoformat(), reused=False, externalActions=False)
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409, "证据覆盖或候选条件尚不满足，未生成周名单") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, "周名单生成未确认成功，请刷新核对后重试") from exc


class WeeklyReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    week: date
    sid: str = Field(min_length=1, max_length=32)
    listing_asin: str = Field(min_length=1, max_length=16)
    note: str = Field(min_length=1, max_length=2000)


@router.post("/listing-queue/review")
def review_listing(body: WeeklyReviewRequest,
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    from mwkj2_api.inventory_router import (_get_engine, _resolve_sid_filter,
        _resolve_restock_operator_scope)
    try:
        with _get_engine().connect() as conn:
            sids = _resolve_sid_filter(current_user, db, conn)
            names = _resolve_restock_operator_scope(current_user, db)
            if sids is not None and body.sid not in {str(s) for s in sids}:
                raise HTTPException(403, "当前店铺不在授权范围")
            operators = conn.execute(text("""
                SELECT DISTINCT s.Merchandising
                FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
                WHERE l.sid=:sid AND l.status='1' AND l.is_delete='0'
                  AND (l.asin=:asin OR l.parent_asin=:asin)
            """), {"sid": body.sid, "asin": body.listing_asin}).scalars().all()
        if not operators or any(not name or (names is not None and name not in names) for name in operators):
            raise HTTPException(403, "当前Listing归属不在授权范围")
        owners = canonical_owners(db, operators)
        if any(owners.get(name) != current_user.id for name in operators):
            raise HTTPException(403, "只能完成本人负责Listing的复盘")
        item = complete_weekly_review(db, actor_user_id=current_user.id,
            owner_user_id=current_user.id, week=body.week, sid=body.sid,
            listing_asin=body.listing_asin,
            authorized_listing_keys={(body.sid, body.listing_asin)}, note=body.note,
            today=datetime.now(ZoneInfo("Asia/Shanghai")).date())
        result = dict(completedOn=item.completed_on.isoformat(),
                      externalExecutionVerified=False)
        db.commit()
        return result
    except (ValueError, PermissionError) as exc:
        db.rollback()
        raise HTTPException(422 if isinstance(exc, ValueError) else 403, str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, "复盘保存失败，请重试；未确认保存成功") from exc


def canonical_owners(db, names):
    names = {str(n).strip() for n in names if n}
    if not names:
        return {}
    matches = {name: set() for name in names}
    for uid, name in db.query(User.id, User.full_name).filter(
            User.full_name.in_(names), User.is_active.is_(True)).all():
        matches[name].add(uid)
    for uid, name in db.query(UserAlias.user_id, UserAlias.alias).join(
            User, User.id == UserAlias.user_id).filter(
            UserAlias.alias.in_(names), User.is_active.is_(True)).all():
        matches[name].add(uid)
    return {name: next(iter(ids)) for name, ids in matches.items() if len(ids) == 1}


def read_authorized_picks(db, portfolio, owners):
    keys = {(owners.get(row.get("operator")), str(row["sid"]), row["listingAsin"])
            for row in portfolio if owners.get(row.get("operator"))}
    owner_ids = {key[0] for key in keys}
    if not owner_ids:
        return []
    rows = db.query(WeeklyFocusItem).filter(WeeklyFocusItem.owner_user_id.in_(owner_ids)).all()
    return [{column.name: getattr(row, column.name) for column in WeeklyFocusItem.__table__.columns}
            for row in rows if (row.owner_user_id, row.sid, row.listing_asin) in keys]


@router.get("/listing-queue")
def listing_queue(
    state: str = "pending", shop: str = "all", operator: str = "all",
    team: str = "all", tag: str = "",
    grade: str = "all", search: str = "", page: int = Query(1, ge=1),
    size: int = Query(25, ge=1, le=100),
    current_user: User = Depends(require_any_menu("amz_restock_workbench", "amz")),
    db: Session = Depends(get_db),
):
    
    from mwkj2_api.inventory_router import (_get_engine, _resolve_sid_filter,
        _resolve_restock_operator_scope, _in_clause)
    if state not in {"pending", "review", "tracking", "pool", "blocked", "all"}:
        raise HTTPException(422, "不支持的周重点状态")
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    try:
        
        
        db.query(WeeklyFocusBatch).limit(0).all()
        db.query(WeeklyFocusItem).limit(0).all()
        with _get_engine().connect() as conn:
            sids = _resolve_sid_filter(current_user, db, conn)
            names = _resolve_restock_operator_scope(current_user, db)
            params, conditions = {}, ["l.status='1'", "l.is_delete='0'"]
            if sids is not None:
                conditions.append(f"l.sid IN ({_in_clause(sids, params, 'sid')})" if sids else "1=0")
            if names is not None:
                conditions.append(f"s.Merchandising IN ({_in_clause(names, params, 'op')})" if names else "1=0")
            candidates = [dict(row) for row in conn.execute(text(f"""
                SELECT l.sid, l.asin, l.seller_sku AS sellerSku,
                       l.local_sku AS localSku, l.local_name AS name,
                       l.small_image_url AS imageUrl,
                       s.Shop_Name AS shop, s.Merchandising AS operator,
                       s.Marketing_Team AS team
                FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
                WHERE {' AND '.join(conditions)}
                ORDER BY l.sid,l.asin,l.seller_sku LIMIT 50001
            """), params).mappings()]
            if len(candidates) > 50000:
                raise HTTPException(503, "Listing范围超出已验证上限，请联系管理员")
            attach_operating_grades(conn, candidates, today=today)
            portfolio = fetch_listing_portfolio(conn, candidates, today=today)
            options = expand_shop_options(conn, sids, names, [dict(
                shop=c.get("shop"), operator_name=r.get("operator"), team_name=c.get("team"))
                for r in portfolio for c in r["children"]])
        owners = canonical_owners(db, [r.get("operator") for r in portfolio])
        picks = read_authorized_picks(db, portfolio, owners)
        owner_ids = set(owners.values())
        batches = db.query(WeeklyFocusBatch.owner_user_id).filter(
            WeeklyFocusBatch.owner_user_id.in_(owner_ids),
            WeeklyFocusBatch.week_start == week_start(today)).all() if owner_ids else []
        tagged_offers = None
        if tag:
            from restock_board.personal_tags import normalize_tags, tagged_offer_keys
            name = normalize_tags([tag])[0]
            tagged_offers = tagged_offer_keys(db, current_user.id, name)
        result = build_weekly_queue(portfolio, picks, today=today, state=state,
            page=page, size=size, grades=[] if grade == "all" else grade.split(","),
            shop=shop, operator=operator, team=team, search=search, tagged_offers=tagged_offers)
        result["scopeOptions"] = options["relations"]
        result["noDataShops"] = options["noDataShops"]
        for item in result["items"]:
            item["canReview"] = bool(item.get("cycle")
                and not item["cycle"].get("completedOn")
                and owners.get(item.get("operator")) == getattr(current_user, "id", None)
                and getattr(current_user, "id", None) is not None)
        result["weeklyStatus"] = dict(initializedOperators=len(batches),
            mappedOperators=len(owner_ids),
            unmappedOperators=len({r.get("operator") for r in portfolio if r.get("operator")} - set(owners)),
            weekStart=week_start(today).isoformat(), generationAutomatic=True)
        return result
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, "周重点数据暂不可用，请确认周名单迁移及数据源；未生成空名单") from exc
