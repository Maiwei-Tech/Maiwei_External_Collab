"""Procurement facts for single and bulk Listing creation, using existing SKU/store ACL."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from portal.menu_access import require_menu
from listing.services import supplier_facts as sf, supplier_fact_store as store
from listing.services.supplier_fact_mapping import to_attributes

router = APIRouter(prefix="/api/listing/supplier-facts", tags=["Listing 采购资料"])
menu = require_menu("listing")


class Key(BaseModel):
    sku: str = Field(min_length=1, max_length=100)


class Binding(BaseModel):
    offerId: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    skuId: str = Field(min_length=1, max_length=40)
    specId: str = Field(max_length=100)
    quantity: int = Field(default=1, ge=1, le=1000)


class Save(Key):
    revision: int = Field(ge=0)
    sourceFingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    bindings: list[Binding] = Field(default_factory=list, max_length=40)
    confirmed: dict[str, str | float | None] = Field(default_factory=dict, max_length=30)


class Apply(Key):
    shopId: int = Field(ge=1)
    marketplaceId: str = Field(min_length=1, max_length=32)
    productType: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,99}$")
    refresh: bool = False


def read_context(sku, user, db, *, write=False):
    from listing.router import get_product_detail, _assert_operator_owns_sku
    from listing.db import get_db_engine
    detail = get_product_detail(sku=sku, current_user=user, db=db)
    canonical = detail.sku
    engine = get_db_engine()
    if write:
        _assert_operator_owns_sku(engine, user, db, canonical, "核对建品采购资料")
    return sf.load_context(engine, canonical)


@router.get("")
def read(sku: str = Query(..., min_length=1, max_length=100), user: User = Depends(menu), db: Session = Depends(get_db)):
    context = read_context(sku, user, db)
    return store.bundle(db, context)


@router.post("/refresh")
def refresh(body: Key, user: User = Depends(menu), db: Session = Depends(get_db)):
    context = read_context(body.sku, user, db, write=True)
    
    return store.bundle(db, context, fetch=True)


@router.put("")
def save(body: Save, user: User = Depends(menu), db: Session = Depends(get_db)):
    context = read_context(body.sku, user, db, write=True)
    if context["fingerprint"] != body.sourceFingerprint:
        raise HTTPException(409, "采购链接或备注已变化，请重新获取资料后保存")
    try:
        return store.save(db, context, body.revision, [b.model_dump() for b in body.bindings], body.confirmed, user.id)
    except store.Conflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/image-suggestions")
def image_suggestions(body: Key, user: User = Depends(menu), db: Session = Depends(get_db)):
    from listing.services.supplier_image_facts import suggest
    context = read_context(body.sku, user, db, write=True)
    result = store.bundle(db, context)
    try:
        suggestions = suggest(result)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if read_context(body.sku, user, db)["fingerprint"] != context["fingerprint"]:
        raise HTTPException(409, "识别期间采购资料已变化，请重新获取")
    return dict(sku=context["sku"], sourceFingerprint=context["fingerprint"], suggestions=suggestions)


@router.post("/attributes")
def attributes(body: Apply, user: User = Depends(menu), db: Session = Depends(get_db)):
    from listing import queries as q
    from listing.db import get_db_engine
    from listing.router import _user_store_scope
    from listing.services import schema_cache as sc
    context = read_context(body.sku, user, db, write=True)
    engine = get_db_engine()
    shop = q.fetch_shop_by_id(engine, body.shopId, _user_store_scope(user, db))
    if not shop or shop.get("marketplace_id") != body.marketplaceId:
        raise HTTPException(404, "店铺或目标站点不存在或无权限")
    result = store.bundle(db, context, fetch=body.refresh)
    if read_context(body.sku, user, db)["fingerprint"] != context["fingerprint"]:
        raise HTTPException(409, "查询期间采购资料已变化，请重新获取")
    schema = sc.get_schema(engine, product_type=body.productType, marketplace_id=body.marketplaceId, shop_id=body.shopId)
    attrs, sources = to_attributes(result, schema.get("schema") or {}, body.marketplaceId,
                                   sc.language_tag_for_marketplace(body.marketplaceId))
    return dict(**result, attributes=attrs, sources=sources)
