"""Investment attribution shares the insights menu and rechecks current store ACL."""
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text, bindparam
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.models import User
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_menu
from . import investment_source as source, investment_service as service
from .investment_models import InvestmentEntry as Entry, InvestmentAudit as Audit, InvestmentSourceRun as Run, now
from .investment_schemas import InvestmentReview, InvestmentManual

router = APIRouter(prefix="/investments", tags=["经营投入费用"])
access = require_menu("company_insights")


def _scope(user, db, business, site, team):
    from . import router as legacy
    from .service import select_shops
    from .calendar import SITES
    if site != "all" and site not in {*SITES, "UNKNOWN"}:
        raise ValueError("站点无效")
    with legacy._engine().connect() as conn:
        all_shops = legacy._shops(conn, user, db)
    db.rollback()
    return select_shops(all_shops, business=business, site=site, team=team)


def _admin(user):
    if not is_admin(user):
        raise HTTPException(403, "费用采集和核实仅管理员可操作")


def _failure(exc):
    if isinstance(exc, PermissionError):
        return HTTPException(403, str(exc))
    if isinstance(exc, service.Conflict):
        return HTTPException(409, str(exc))
    if isinstance(exc, SQLAlchemyError):
        return HTTPException(503, "投入费用暂不可用，请稍后重试；首次使用请联系管理员完成费用模块初始化")
    return HTTPException(422, str(exc))


def _rates(rows):
    if not rows:
        return {}
    from . import router as legacy
    from .service import _rates as read
    with legacy._engine().connect() as conn:
        return read(conn, min(r.occurred_on for r in rows), max(r.occurred_on for r in rows))


@router.get("")
def report(month: str = Query("all", max_length=7),
           business: Literal["all", "jp", "ph", "unknown"] = "all",
           site: str = Query("all", max_length=12), team: str = Query("all", max_length=100),
           sid: str = Query("", max_length=30), sku: str = Query("", max_length=160),
           state: Literal["all", "pending", "confirmed", "funding", "excluded", "linked"] = "all",
           page: int = Query(1, ge=1, le=10000), product_page: int = Query(1, ge=1, le=10000),
           user: User = Depends(access), db: Session = Depends(get_db)):
    try:
        shops = _scope(user, db, business, site, team)
        if sid:
            shops = [s for s in shops if s["sid"] == sid]
            if not shops:
                raise HTTPException(404, "店铺不在当前可见范围")
        rows = service.load_entries(db, month)
        validity = service.payment_validity(db, rows)
        runs = db.query(Run).order_by(Run.created_at.desc()).limit(40).all()
        ids = {s["sid"] for s in shops}
        recent = next((r for r in runs if (month == "all" or r.period == month) and ids <= set(r.shop_ids)), None)
        latest = ({"period": recent.period, "at": recent.created_at.isoformat(),
                   "results": [{k: v for k, v in result.items() if k != "rows"} for result in recent.results]}
                  if recent else None)
        for row in rows:
            db.expunge(row)
        db.rollback()
        administrator = is_admin(user)
        company_scope = business == site == team == "all" and not sid
        result = service.build_report(rows, shops, _rates(rows), administrator=administrator,
                                      company_scope=company_scope, validity=validity)
        entries = [service.present(row, ids, administrator, validity) for row in result.pop("entries")]
        filtered = [item for item in entries if (state == "all" or item["state"] == state)
                    and (not sku or any(a.get("sku") == sku for a in item["allocations"]) or item["skuHint"] == sku)]
        products = [p for p in result["products"] if not sku or p["sku"] == sku]
        paged_products = products[(product_page-1)*20:product_page*20]
        if paged_products:
            from . import router as legacy
            statement = text("""SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku,product_name,pic_url
                FROM productList WHERE sku IN :skus LIMIT 101""").bindparams(bindparam("skus", expanding=True))
            with legacy._engine().connect() as conn:
                profiles = {p["sku"]: dict(p) for p in conn.execute(statement, {"skus": list({p["sku"] for p in paged_products})}).mappings()}
            for product in paged_products:
                profile = profiles.get(product["sku"], {})
                product.update(name=profile.get("product_name") or product["sku"], image=profile.get("pic_url"))
        return {**result, "products": paged_products, "productTotal": len(products),
                "entries": filtered[(page-1)*20:page*20], "total": len(filtered), "page": page,
                "productPage": product_page, "pageSize": 20, "canManage": administrator,
                "availableShops": shops, "lastRefresh": latest,
                "basis": "已确认投入包括已付清采购单的商品货款、已记录广告消耗及人工核实费用；非净利润或银行现金流。充值不计费，公共费用不自动平均分摊。"}
    except (SQLAlchemyError, ValueError, PermissionError) as exc:
        db.rollback()
        raise _failure(exc) from None


def collect(db, month, shops, include_unassigned=False):
    from . import router as legacy
    batches = []
    for kind, reader in (("payment", source.read_payments), ("purchase", source.read_purchases),
                         ("advertising", source.read_ads), ("freight", source.read_freight)):
        try:
            if kind == "payment":
                if db.bind.dialect.name == "postgresql":
                    db.execute(text("SET LOCAL statement_timeout=5000"))
                items = reader(db, month, shops, include_unassigned=include_unassigned)
                db.rollback()
            else:
                with legacy._engine().connect() as conn:
                    items = (reader(conn, month, shops) if kind == "advertising" else
                             reader(conn, month, shops, include_unassigned=include_unassigned))
            batches.append({"kind": kind, "items": items})
        except (SQLAlchemyError, ValueError):
            db.rollback()
            batches.append({"kind": kind, "error": "本来源读取失败或超过单月上限，已保留上一份记录；请缩小国家或小组重试"})
    return batches


@router.post("/refresh")
def refresh(month: str = Query(..., min_length=7, max_length=7),
            business: Literal["all", "jp", "ph", "unknown"] = "all",
            site: str = Query("all", max_length=12), team: str = Query("all", max_length=100),
            user: User = Depends(access), db: Session = Depends(get_db)):
    _admin(user)
    try:
        source.month_range(month)
        shops = _scope(user, db, business, site, team)
        if not shops:
            raise ValueError("当前范围没有可见店铺，未读取费用来源")
        started = now()
        batches = collect(db, month, shops, include_unassigned=business == site == team == "all")
        
        if db.bind.dialect.name == "postgresql":
            lock_id = int(service.digest(["company-investment", month])[:15], 16)
            if not db.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock_id}).scalar():
                raise service.Conflict("该月份已有采集正在保存，请刷新查看结果后再操作")
        ids = {shop["sid"] for shop in shops}
        newer = db.query(Run).filter(Run.period == month, Run.created_at > started).all()
        if any(ids & set(run.shop_ids) for run in newer):
            raise service.Conflict("采集期间已有更新，本次未覆盖较新资料，请刷新后再操作")
        results = service.apply_refresh(db, batches, month, shops, user.id,
                                        include_unassigned=business == site == team == "all")
        db.commit()
        return {"results": results, "month": month, "message": "费用资料已更新，原飞书和ERP记录未改动"}
    except (SQLAlchemyError, ValueError, PermissionError) as exc:
        db.rollback()
        raise _failure(exc) from None


def _check_skus(skus):
    if not skus:
        return
    from . import router as legacy
    statement = text("""SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku FROM productList
        WHERE sku IN :skus LIMIT 101""").bindparams(bindparam("skus", expanding=True))
    with legacy._engine().connect() as conn:
        actual = set(conn.execute(statement, {"skus": sorted(skus)}).scalars())
    if not skus <= actual:
        raise ValueError("存在未精确匹配产品档案的SKU，请核对拼写；未自动创建产品")


@router.post("/manual")
def manual(body: InvestmentManual, user: User = Depends(access), db: Session = Depends(get_db)):
    _admin(user)
    try:
        reference = source.clean(body.reference)
        if not reference or not body.amount:
            raise ValueError("请填写真实单据/行号和非零金额")
        
        key = "manual:" + service.digest([reference, body.currency])
        item = source.candidate(key, "manual", body.occurredOn, body.amount, body.currency, "unknown", [],
                                basis="人工填写费用日期·待核实", source={"reference": reference, "description": "人工补录费用"})
        existing = db.query(Entry).filter(Entry.source_key == key).one_or_none()
        if existing and existing.source_hash != service.digest(item):
            raise service.Conflict("该单据已登记且资料不同，请核对原记录，不重复补录")
        row = service.upsert_source(db, item, body.occurredOn.strftime("%Y-%m"), user.id)
        db.commit()
        return {"id": row.id, "message": "已登记待核实费用，请继续填写店铺和产品归属"}
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise _failure(exc) from None


@router.get("/{entry_id}")
def detail(entry_id: UUID, user: User = Depends(access), db: Session = Depends(get_db)):
    try:
        shops = _scope(user, db, "all", "all", "all")
        ids = {s["sid"] for s in shops}
        row = db.query(Entry).filter(Entry.id == str(entry_id)).one_or_none()
        if row is None or not service.accessible(row, ids, is_admin(user)):
            raise HTTPException(404, "费用不在当前可见范围")
        result = service.present(row, ids, is_admin(user), service.payment_validity(db, [row]))
        if is_admin(user):
            events = db.query(Audit).filter(Audit.entry_id == row.id).order_by(Audit.created_at.desc()).limit(30).all()
            result["audit"] = [{"actorUid": e.actor_uid, "event": e.event, "at": e.created_at.isoformat(),
                                "before": e.before, "after": e.after} for e in events]
        return result
    except SQLAlchemyError as exc:
        db.rollback()
        raise _failure(exc) from None


@router.post("/{entry_id}/review")
def review(entry_id: UUID, body: InvestmentReview, user: User = Depends(access), db: Session = Depends(get_db)):
    _admin(user)
    try:
        shops = _scope(user, db, "all", "all", "all")
        _check_skus({a.sku.strip() for a in body.allocations if a.sku.strip()})
        row = db.query(Entry).filter(Entry.id == str(entry_id)).with_for_update().one_or_none()
        if row is None:
            raise HTTPException(404, "费用不存在")
        service.review(db, row, body, user.id, shops, service.payment_validity(db, [row]))
        db.commit()
        return service.present(row, {s["sid"] for s in shops}, True)
    except (SQLAlchemyError, ValueError, PermissionError) as exc:
        db.rollback()
        raise _failure(exc) from None
