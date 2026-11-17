"""Manual purchase actions, separate from internal operating decisions."""
from datetime import date, datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StrictInt, field_validator
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from portal.menu_access import require_any_menu
from . import purchase_actions as service
from .purchase_action_source import load_source, attach_latest_trace
from .router import _get_engine, _resolve_listing_evidence_offer, _resolve_user_sid_filter

router = APIRouter(prefix="/api/restock-board/purchase-actions", tags=["采购操作"])
permission = require_any_menu("amz_restock_workbench", "amz")


class Identity(BaseModel):
    sid: str = Field(min_length=1, max_length=32)
    asin: str = Field(min_length=1, max_length=16)
    seller_sku: str = Field(min_length=1, max_length=128)


class TracePreview(Identity):
    order_sns: List[str] = Field(min_length=1, max_length=20)
    fresh: bool = False
    request_id: Optional[str] = Field(default=None, min_length=1, max_length=64)


class TraceVerification(BaseModel):
    receiver_tel: Optional[str] = Field(default=None, pattern=r"^(?:[0-9]{4}|1[0-9]{10})$")


class TraceBatchVerification(BaseModel):
    receiver_tel: Optional[str] = Field(default=None, pattern=r"^(?:[0-9]{4}|1[0-9]{10})$")
    request_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    expected_attempt: StrictInt = Field(ge=0)


class TraceBatchScope(BaseModel):
    targets: List[Identity] = Field(min_length=1, max_length=1000)


class TraceShopScope(BaseModel):
    team: str = Field(default='all', min_length=1, max_length=128)
    confirmed_shop_sids: Optional[List[str]] = Field(default=None, max_length=500)
    shop: str = Field(min_length=1, max_length=128)
    operator: str = Field(default='all', min_length=1, max_length=128)


class TraceBatchPreview(TraceBatchScope):
    order_sns: List[str] = Field(min_length=1, max_length=500)
    request_id: str = Field(min_length=1, max_length=64)

    @field_validator('order_sns')
    @classmethod
    def valid_orders(cls, values):
        if any(not value.strip() or len(value.strip()) > 80 for value in values):
            raise ValueError('采购单号不能为空或超过80字符')
        return list(dict.fromkeys(value.strip() for value in values))

    @field_validator('request_id')
    @classmethod
    def valid_request(cls, value):
        if not value.strip():
            raise ValueError('缺少本次预览请求编号')
        return value.strip()


class PlanOptionsIdentity(Identity):
    plan_sid: Optional[str] = Field(default=None, min_length=1, max_length=32)


class PlanOptionsBatch(BaseModel):
    items: List[PlanOptionsIdentity] = Field(min_length=1, max_length=100)


class PlanPreview(Identity):
    plan_sid: Optional[str] = Field(default=None, min_length=1, max_length=32)
    quantity: StrictInt = Field(gt=0, le=1000000)
    wid: Optional[StrictInt] = Field(default=None, gt=0)
    expect_date: Optional[date] = None
    remark: str = Field(default="", max_length=500)


class PlanCheckTarget(Identity):
    plan_sid: str = Field(min_length=1, max_length=32)
    snapshot_id: Optional[StrictInt] = Field(default=None, gt=0)
    snapshot_scope: Optional[Literal["puhuo", "jingpu"]] = None
    exclude_action_id: Optional[str] = Field(default=None, min_length=1, max_length=36)


class PlanCheck(BaseModel):
    targets: List[PlanCheckTarget] = Field(min_length=1, max_length=100)


class PlanBatchItem(PlanPreview):
    plan_sid: str = Field(min_length=1, max_length=32)
    wid: StrictInt = Field(gt=0)
    snapshot_id: Optional[StrictInt] = Field(default=None, gt=0)
    snapshot_scope: Optional[Literal["puhuo", "jingpu"]] = None
    check_fingerprint: str = Field(min_length=64, max_length=64)
    allow_existing: bool = False


class PlanBatchPreview(BaseModel):
    items: List[PlanBatchItem] = Field(min_length=1, max_length=100)
    remark: str = Field(default="", max_length=500)
    reuse_action_id: Optional[str] = Field(default=None, min_length=1, max_length=64)


def resolve(conn, db, user, identity):
    sid, asin, seller = identity.sid.strip(), identity.asin.strip().upper(), identity.seller_sku.strip()
    allowed = _resolve_user_sid_filter(user, db, conn, None)
    if allowed is not None and sid not in {str(v) for v in allowed}:
        raise HTTPException(403, "无权访问该店铺")
    offer = _resolve_listing_evidence_offer(conn, asin, sid, seller, "")
    if not str(offer.get("local_sku") or "").strip():
        raise HTTPException(409, "本地SKU缺失，请先核实商品映射")
    return offer


def resolve_plan(conn, db, user, identity):
    """Plan only: current stopped or active links, without changing shared readers."""
    return _resolve_purchase_offer(conn, db, user, identity)


def resolve_trace(conn, db, user, identity):
    """Purchase logistics survives stopped sales; source/order scope stays unchanged."""
    return _resolve_purchase_offer(conn, db, user, identity)


def _resolve_purchase_offer(conn, db, user, identity):
    from .queries import normalize_offer_key

    sid, asin, seller = identity.sid.strip(), identity.asin.strip().upper(), identity.seller_sku.strip()
    if not all((sid, asin, seller)):
        raise HTTPException(400, "商品身份不完整")
    allowed = _resolve_user_sid_filter(user, db, conn, None)
    if allowed is not None and sid not in {str(value) for value in allowed}:
        raise HTTPException(403, "无权访问该店铺")
    rows = conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(3000) */
        l.sid,l.asin,l.seller_sku,l.local_sku,l.status AS listing_status,s.Shop_Name AS shop_name
        FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
        WHERE l.sid=:sid AND UPPER(TRIM(l.asin))=:asin AND LOWER(TRIM(l.seller_sku))=:sku
          AND l.status IN ('0','1') AND l.is_delete='0' AND s.Store_status='正常'
          AND TRIM(s.Shop_Name)<>'' LIMIT 2"""),
        {"sid": sid, "asin": asin, "sku": seller.casefold()}).mappings().all()
    if not rows:
        raise HTTPException(404, "未找到正常店铺下未删除的在售或停售商品链接")
    if len(rows) != 1:
        raise HTTPException(409, "当前 offer 存在重复身份，请先核实商品映射")
    offer = dict(rows[0])
    if normalize_offer_key(offer["sid"], offer["asin"], offer["seller_sku"]) != normalize_offer_key(sid, asin, seller):
        raise HTTPException(404, "未找到指定 offer")
    if not str(offer.get("local_sku") or "").strip():
        raise HTTPException(409, "本地SKU缺失，请先核实商品映射")
    return offer


def identity_of(offer):
    return {"sid": str(offer["sid"]), "asin": offer["asin"],
            "seller_sku": offer["seller_sku"], "local_sku": offer["local_sku"]}


def plan_shops(conn, local_sku, allowed, sid=None):
    if allowed is not None:
        allowed = {str(value) for value in allowed}
        if sid is not None and sid not in allowed:
            raise HTTPException(403, "无权访问所选采购店铺")
        if not allowed:
            return []
    query = text("""SELECT l.sid, l.local_sku, s.Shop_Name AS name
        FROM listing l JOIN amz_shop_list s ON s.sid=l.sid
        WHERE l.local_sku=:sku AND l.status IN ('0','1') AND l.is_delete='0'
          AND TRIM(l.asin)<>'' AND TRIM(l.seller_sku)<>'' AND s.Store_status='正常'
        """ + (" AND l.sid=:sid" if sid is not None else "")
        + (" AND l.sid IN :allowed" if allowed is not None else "") + " ORDER BY s.Shop_Name")
    if allowed is not None:
        query = query.bindparams(bindparam("allowed", expanding=True))
    shops = {}
    for row in conn.execute(query, {"sku": local_sku, "sid": sid, "allowed": sorted(allowed) if allowed is not None else None}).mappings():
        
        if row["local_sku"] == local_sku:
            shops[str(row["sid"])] = {"sid": str(row["sid"]), "name": row["name"]}
    return list(shops.values())


def check_plan_destination(conn, db, user, action, offer, verify_link=False):
    data = (action.payload.get("request") or {}).get("data")
    if (not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict)
            or data[0].get("sku") != offer["local_sku"] or not str(data[0].get("sid") or "").strip()):
        raise HTTPException(409, "采购计划商品信息已变化，请核实原操作")
    sid = str(data[0]["sid"]).strip()
    allowed = _resolve_user_sid_filter(user, db, conn, None)
    if allowed is not None and sid not in {str(value) for value in allowed}:
        raise HTTPException(403, "无权访问所选采购店铺")
    if verify_link and not plan_shops(conn, offer["local_sku"], allowed, sid):
        raise HTTPException(409, "采购店铺或SKU链接已变化，请重新核对")


def post_lingxing(path, body, timeout=25):
    from erp_purchase_orders.sync import lingxing_proxies
    from mwkj2_api.ads_overview_router import _lingxing_openapi_post
    return _lingxing_openapi_post(path, body, timeout=timeout, proxies=lingxing_proxies(),
        preserve_error_codes=("3001008",) if path == service.PLAN_PATH else ())


def warehouses():
    payload = post_lingxing(service.WAREHOUSE_PATH, {"type": 1, "is_delete": "0", "offset": 0, "length": 1000})
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or payload.get("code") not in (0, "0"):
        raise HTTPException(502, "领星仓库列表读取失败，请重试")
    if len(rows) >= 1000 or int(payload.get("total") or 0) > len(rows):
        raise HTTPException(502, "仓库列表未读取完整，暂不能提交")
    return [{"wid": int(r["wid"]), "name": str(r["name"])} for r in rows
            if str(r.get("is_delete")) == "0" and str(r.get("type")) == "1"]


@router.post("/source")
def source(body: Identity, user: User = Depends(permission), db: Session = Depends(get_db)):
    with _get_engine().connect() as conn:
        offer = resolve_trace(conn, db, user, body)
        data = load_source(conn, db, user, offer)
    return attach_latest_trace(db, user, data)


def resolve_options(conn, db, user, body, allowed, shops_by_sku):
    offer = resolve_plan(conn, db, user, body)
    sku = offer["local_sku"]
    if sku not in shops_by_sku:
        shops_by_sku[sku] = plan_shops(conn, sku, allowed)
    shops = shops_by_sku[sku]
    selected_sid = getattr(body, "plan_sid", None)
    plan_sid = selected_sid.strip() if selected_sid is not None else str(offer["sid"])
    if allowed is not None and plan_sid not in {str(value) for value in allowed}:
        raise HTTPException(403, "无权访问所选采购店铺")
    if plan_sid not in {shop["sid"] for shop in shops}:
        raise HTTPException(422, "所选采购店铺没有该SKU的有效未删除链接")
    return offer, shops, plan_sid


def build_plan_options(offer, shops, plan_sid, allowed, options, recommendations=None):
    from .purchase_warehouse_recommendation import WarehouseRecommendation, recommend_warehouse
    if recommendations is None:
        recommendations = {}
    if plan_sid not in recommendations:
        try:
            with _get_engine().connect() as conn:
                recommendation = recommend_warehouse(conn, {**offer, "sid": plan_sid}, allowed, options, at=service.now())
        except SQLAlchemyError:
            recommendation = WarehouseRecommendation(plan_sid=plan_sid,
                reason="采购历史暂不可读取，请手动选择仓库").model_dump()
        
        recommendations[plan_sid] = recommendation
    recommendation = recommendations[plan_sid]
    return {"sku": offer["local_sku"], "sid": str(offer["sid"]), "warehouses": options,
            "shops": shops, "default_plan_sid": str(offer["sid"]),
            "default_wid": recommendation["recommended_wid"], "warehouse_recommendation": recommendation}


@router.post("/plan-options")
def plan_options(body: PlanOptionsIdentity, user: User = Depends(permission), db: Session = Depends(get_db)):
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(user, db, conn, None)
        offer, shops, plan_sid = resolve_options(conn, db, user, body, allowed, {})
    options = warehouses()
    return build_plan_options(offer, shops, plan_sid, allowed, options)


@router.post("/plan-options-batch")
def plan_options_batch(body: PlanOptionsBatch, user: User = Depends(permission), db: Session = Depends(get_db)):
    resolved, shops_by_sku = [], {}
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(user, db, conn, None)
        for item in body.items:
            try:
                resolved.append(resolve_options(conn, db, user, item, allowed, shops_by_sku))
            except HTTPException as error:
                resolved.append({"error": str(error.detail)})
    
    options = warehouses() if any(isinstance(item, tuple) for item in resolved) else []
    result, recommendations = [], {}
    for item in resolved:
        result.append(item if isinstance(item, dict) else
            build_plan_options(*item, allowed, options, recommendations))
    return {"items": result}


@router.post("/trace-preview")
def trace_preview(body: TracePreview, user: User = Depends(permission), db: Session = Depends(get_db)):
    with _get_engine().connect() as conn:
        offer = resolve_trace(conn, db, user, body)
        data = load_source(conn, db, user, offer)
    if body.fresh and not body.request_id:
        raise HTTPException(422, "最新查询缺少请求编号")
    preview = service.trace_preview(db, data, body.order_sns, fresh=body.fresh)
    if body.fresh:
        preview["request_id"] = body.request_id
    preview["order_sns"] = sorted(set(body.order_sns))
    return service.serialize(service.prepare(db, user.id, identity_of(offer), "trace", preview))


@router.post('/trace-batch/shop-options')
def trace_shop_options(body: TraceShopScope, user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_trace_shop
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(user, db, conn, None)
        return {'shops': purchase_trace_shop.shops(conn, db, user, body.shop, body.operator, allowed, body.team)}


@router.post('/trace-batch/shop-targets')
def trace_shop_targets(body: TraceShopScope, user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_trace_shop
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(user, db, conn, None)
        return purchase_trace_shop.targets(conn, db, user, body.shop, body.operator, allowed, body.team, body.confirmed_shop_sids)


@router.post("/trace-batch/source")
def trace_batch_source(body: TraceBatchScope, user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_trace_batch as batch
    with _get_engine().connect() as conn:
        data = batch.selected_source(conn, db, user, body.targets, resolve_trace, identity_of)
    return batch.source_preview(db, data)


@router.post("/trace-batch/preview")
def trace_batch_preview(body: TraceBatchPreview, user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_trace_batch as batch
    with _get_engine().connect() as conn:
        data = batch.selected_source(conn, db, user, body.targets, resolve_trace, identity_of)
    return batch.preview_batch(db, user, data, body.order_sns, body.request_id)


@router.get("/trace-batch/{action_id}")
def trace_batch_status(action_id: str, user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_trace_batch as batch
    action = service.authorized_action(db, action_id, user.id)
    with _get_engine().connect() as conn:
        batch.authorize_batch(conn, db, user, action, resolve_trace, identity_of)
    return service.serialize(action)


@router.post("/trace-batch/{action_id}/execute")
def trace_batch_execute(action_id: str, index: int = Query(default=0, ge=0, le=19),
                        user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_trace_batch as batch
    action = service.authorized_action(db, action_id, user.id)
    with _get_engine().connect() as conn:
        identities = batch.authorize_batch(conn, db, user, action, resolve_trace, identity_of)
        if str(index) in action.result:
            return service.serialize(action)
        data = batch.load_selected_source(conn, db, user, batch.batch_source_targets(action, identities))
    batch.pack_orders(data, action.payload['order_sns'])
    try:
        cutoff = datetime.fromisoformat(action.payload['preview_started_at'])
    except (ValueError, TypeError, KeyError):
        raise HTTPException(409, '物流核查批次时间异常，请读取原结果')
    preview = service.trace_preview(db, data, action.payload['order_sns'], reuse_signed_only=True, reuse_after=cutoff)
    return service.execute_trace(db, action, index, preview, batch_revalidated=True)


@router.post("/trace-batch/{action_id}/verify-phone")
def trace_batch_verify_phone(action_id: str, body: TraceBatchVerification,
                             index: int = Query(default=0, ge=0, le=19),
                             user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_trace_batch as batch
    action = service.authorized_action(db, action_id, user.id)
    with _get_engine().connect() as conn:
        identities = batch.authorize_batch(conn, db, user, action, resolve_trace, identity_of)
        if index < 0 or index >= len(action.payload['tracks']):
            raise HTTPException(422, '无效运单操作')
        previous = action.result.get(str(index), {})
        if previous.get('verification_request_id') == body.request_id:
            return service.serialize(action)
        data = batch.load_selected_source(conn, db, user, identities)
    order_sns = action.payload['tracks'][index]['order_sns']
    batch.pack_orders(data, order_sns)
    preview = service.trace_preview(db, data, order_sns, reuse_signed_only=True)
    return service.execute_trace(db, action, index, preview, receiver_tel=body.receiver_tel,
        verification_retry={'request_id': body.request_id, 'expected_attempt': body.expected_attempt})


@router.post("/plan-check")
def plan_check(body: PlanCheck, user: User = Depends(permission), db: Session = Depends(get_db)):
    from . import purchase_plan_check as check_service
    at = service.now()
    with _get_engine().connect() as conn:
        rows = check_service.selected(conn, db, user, body.targets, resolve_plan, plan_shops,
            _resolve_user_sid_filter(user, db, conn, None), check_service.stamp(at))
    return check_service.check(db, rows, post_lingxing, at)


@router.post("/plan-preview")
def plan_preview(body: PlanPreview, user: User = Depends(permission), db: Session = Depends(get_db)):
    if body.expect_date and body.expect_date < service.now().date():
        raise HTTPException(422, "期望到货日期不能早于今天")
    with _get_engine().connect() as conn:
        offer = resolve_plan(conn, db, user, body)
        plan_sid = body.plan_sid.strip() if body.plan_sid is not None else str(offer["sid"])
        shops = plan_shops(conn, offer["local_sku"], _resolve_user_sid_filter(user, db, conn, None), plan_sid)
        if not shops:
            raise HTTPException(422, "所选采购店铺没有该SKU的有效未删除链接")
        plan_offer = {**offer, "sid": plan_sid, "shop_name": shops[0]["name"]}
    options = warehouses() if body.wid else []
    warehouse = next((r for r in options if r["wid"] == body.wid), None)
    if body.wid and warehouse is None:
        raise HTTPException(422, "所选仓库不是当前有效本地仓")
    remark = service.portal_plan_remark(body.remark, user)
    request = service.create_plan_body(plan_offer, body.quantity, body.wid, body.expect_date, remark)
    return service.serialize(service.prepare(db, user.id, identity_of(offer), "plan",
        {"request": request, "warehouse": warehouse, "shop": plan_offer["shop_name"]}))


@router.post("/plan-batch/preview")
def plan_batch_preview(body: PlanBatchPreview, user: User = Depends(permission), db: Session = Depends(get_db)):
    import sys
    from . import purchase_plan_batch as batch
    return batch.preview(sys.modules[__name__], body, user, db)


@router.get("/plan-batch/{action_id}")
def plan_batch_status(action_id: str, user: User = Depends(permission), db: Session = Depends(get_db)):
    import sys
    from . import purchase_plan_batch as batch
    action = service.authorized_action(db, action_id, user.id)
    batch.authorize(sys.modules[__name__], action, user, db, False)
    return service.serialize(action)


@router.post("/plan-batch/{action_id}/execute")
def plan_batch_execute(action_id: str, user: User = Depends(permission), db: Session = Depends(get_db)):
    import sys
    from . import purchase_plan_batch as batch
    action = service.authorized_action(db, action_id, user.id)
    return batch.execute(sys.modules[__name__], action, user, db)


@router.get("/{action_id}")
def action_status(action_id: str, user: User = Depends(permission), db: Session = Depends(get_db)):
    action = service.authorized_action(db, action_id, user.id)
    if 'targets' in action.identity:
        raise HTTPException(403, '请使用批量物流核查入口读取结果')
    with _get_engine().connect() as conn:
        offer = (resolve_plan if action.kind == "plan" else resolve_trace)(conn, db, user, Identity(**action.identity))
        if identity_of(offer) != action.identity:
            raise HTTPException(409, "商品映射已变化，不能读取原操作")
        if action.kind == "trace":
            data = load_source(conn, db, user, offer)
            service.trace_preview(db, data, action.payload["order_sns"])
        elif action.kind == "plan":
            check_plan_destination(conn, db, user, action, offer)
    return service.serialize(action)


@router.post("/{action_id}/execute")
def execute(action_id: str, index: int = 0, body: Optional[TraceVerification] = None,
            user: User = Depends(permission), db: Session = Depends(get_db)):
    action = service.authorized_action(db, action_id, user.id)
    if action.payload.get("restockTaskId"):
        raise HTTPException(403, "请从备货任务采购入口提交，需重新核对任务状态")
    if 'targets' in action.identity:
        raise HTTPException(403, '请使用批量物流核查入口执行')
    with _get_engine().connect() as conn:
        offer = (resolve_plan if action.kind == "plan" else resolve_trace)(conn, db, user, Identity(**action.identity))
        if identity_of(offer) != action.identity:
            raise HTTPException(409, "商品映射已变化，请重新预览")
        if action.kind == "trace":
            data = load_source(conn, db, user, offer)
            preview = service.trace_preview(db, data, action.payload["order_sns"], fresh=bool(action.payload.get("fresh")))
        elif action.kind == "plan":
            check_plan_destination(conn, db, user, action, offer, verify_link=action.status == "prepared")
    if action.kind == "trace":
        return service.execute_trace(db, action, index, preview, receiver_tel=body.receiver_tel if body else None)
    return service.execute_plan(db, action, post_lingxing)


from .catalog_purchase_router import router as catalog_purchase_router
router.include_router(catalog_purchase_router)

from .purchase_plan_records import router as purchase_plan_records_router
router.include_router(purchase_plan_records_router)
