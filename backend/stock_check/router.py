
"""运营工具「批量库存查询」：上传计划表、贴 SKU、按授权店铺查询。

    GET  /api/stock-check/meta     仓库规则、数量限制及整店能力标记
    GET  /api/stock-check/stores   当前用户有权查询的 Amazon 店铺
    POST /api/stock-check/store    按授权店铺自动选择 SKU，与手动入口共用结果
    POST /api/stock-check/query    手动 SKU(授权店铺多选或仅公共量、仓库按规则)
    POST /api/stock-check/plan     上传发货计划表:沿用审批的计算口径,另带插好两列的表(file_b64)

网站后端直接调用 engine.py 与 core 库存计算模块。items 原样透传：
在途明细里的快递单和轨迹原文(breakdown.shipments)由计算模块给出，这里不挑字段。
店铺和手动 SKU 共用计划编辑结果，POST /weights 查毛重，POST /export 导出干净计划表。

门禁 = 登录态,**不是** Tool ACL(同 yingdao / fba_invoice):Tool ACL 管「谁在工具列表里看得见这张卡」,
不拦已有查询 API。店铺/手动所选店与导出目标店另校验数据范围；上传保留原门禁。

★ 同步路由由 FastAPI 线程池执行；鉴权和店铺授权完成后先释放门户 PG 连接。
  慢查询在网站私有目录的 query.lock 上排队，所有 Web worker 同一时间只运行一次库存查询。
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from stock_check import engine
from stock_check.exception_read import enrich_result
from database import get_db
from stores.acl import get_user_visible_stores
from stock_check.quantity_export import export_quantities
from stock_check.schemas import ExportRequest, QuantityExportRequest, QueryRequest, StoreQueryRequest, WeightRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/stock-check", tags=["批量库存查询"])

MAX_PLAN_BYTES = 20 * 1024 * 1024


def _who(user) -> str:
    """只进网站后端日志：谁查的。"""
    return "%s#%s" % (getattr(user, "full_name", "") or getattr(user, "username", ""), getattr(user, "id", ""))


def _engine(fn, *args, **kwargs) -> Dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except engine.EngineError as e:
        raise HTTPException(status_code=e.status, detail=e.message) from None


def _store_scope(ids, user, db, *, legacy_name=""):
    """手动 SKU 与整店一致，旧名称请求也须匹配当前授权店铺。"""
    ids = list(dict.fromkeys(ids))
    if not ids and not legacy_name.strip():
        return [], []
    visible = {store.id: store.name for store in get_user_visible_stores(user, db)
               if (store.platform or "").lower() == "amazon"}
    if legacy_name.strip():
        ids = [store_id for store_id, name in visible.items() if name == legacy_name.strip()]
        if len(ids) != 1:
            raise HTTPException(403, "无权查询该店铺的库存")
    if any(store_id not in visible for store_id in ids):
        raise HTTPException(403, "无权查询该店铺的库存")
    return ids, [visible[store_id] for store_id in ids]


@router.get("/meta")
def get_meta(user=Depends(get_current_active_user)) -> Dict[str, Any]:
    body = _engine(engine.meta)
    return {"warehouses": body.get("warehouses") or [], "rule": body.get("rule") or "",
            "max_lines": body.get("max_lines") or 0,
            "store_query_enabled": bool(body.get("store_query_enabled")),
            "multi_store_query_enabled": bool(body.get("multi_store_query_enabled")),
            "max_store_skus": body.get("max_store_skus") or 0}


@router.get("/stores")
def get_stores(user=Depends(get_current_active_user), db: Session = Depends(get_db)) -> Dict[str, Any]:
    return {"stores": [{"id": store.id, "name": store.name, "region": store.region or ""}
                       for store in get_user_visible_stores(user, db)
                       if (store.platform or "").lower() == "amazon"],
            "shipper": user.full_name or ""}


@router.post("/store")
def post_store(req: StoreQueryRequest, user=Depends(get_current_active_user),
               db: Session = Depends(get_db)) -> Dict[str, Any]:
    
    store_ids, names = _store_scope(req.store_ids, user, db)
    payload = {"shipper": req.shipper.strip() or user.full_name or ""}
    if req.include_purchase_plans:
        payload['include_purchase_plans'] = True
    if req.warehouse_ids:
        payload['warehouse_ids'] = list(dict.fromkeys(req.warehouse_ids))
    elif req.warehouse != 'auto':
        payload['warehouse'] = req.warehouse
    payload.update({"store": names[0]} if len(names) == 1 else {"stores": names})
    who, user_id = _who(user), user.id
    db.close()
    if len(names) > 1 and not _engine(engine.meta).get("multi_store_query_enabled"):
        raise HTTPException(503, "多店铺查询服务尚未更新，请联系数字化部。")
    body = enrich_result(_engine(engine.query_store, payload, requested_by=who))
    logger.info("event=stock_check.store user_id=%s store_ids=%s items=%d seconds=%s",
                user_id, store_ids, len(body.get("items") or []), body.get("seconds"))
    return dict(body, stores=body.get("stores") or names, store_ids=store_ids)


@router.post("/query")
def post_query(req: QueryRequest, user=Depends(get_current_active_user),
               db: Session = Depends(get_db)) -> Dict[str, Any]:
    store_ids, names = _store_scope(req.store_ids, user, db, legacy_name=req.store)
    payload = {"stores": names, "shipper": req.shipper.strip() or user.full_name or "",
               "warehouse": req.warehouse, "lines": [line.model_dump() for line in req.lines]}
    if req.warehouse_ids:
        payload['warehouse_ids'] = list(dict.fromkeys(req.warehouse_ids))
    who, user_id = _who(user), user.id
    if req.include_purchase_plans:
        payload['include_purchase_plans'] = True
    db.close()
    body = enrich_result(_engine(engine.query, payload, requested_by=who))
    logger.info("event=stock_check.query user_id=%s lines=%d items=%d seconds=%s",
                user_id, len(req.lines), len(body.get("items") or []), body.get("seconds"))
    return dict(body, stores=body.get("stores") or names, store_ids=store_ids)


@router.post("/plan")
def post_plan(file: UploadFile = File(...), include_purchase_plans: bool = Form(False),
              user=Depends(get_current_active_user),
              db: Session = Depends(get_db)) -> Dict[str, Any]:
    name = file.filename or "发货计划表.xlsx"
    if not name.lower().endswith((".xls", ".xlsx")):
        raise HTTPException(status_code=422, detail="只认发货计划表（Excel：.xls 或 .xlsx）。")
    content = file.file.read(MAX_PLAN_BYTES + 1)
    if len(content) > MAX_PLAN_BYTES:
        raise HTTPException(status_code=413, detail="文件超过 20 MB，发货计划表不会这么大。")
    if not content:
        raise HTTPException(status_code=422, detail="文件是空的。")
    who, user_id = _who(user), user.id
    db.close()
    options = {'include_purchase_plans': True} if include_purchase_plans else {}
    body = enrich_result(_engine(engine.check_plan, content, name, requested_by=who, **options))
    logger.info("event=stock_check.plan user_id=%s file=%s items=%d seconds=%s",
                user_id, name, len(body.get("items") or []), body.get("seconds"))
    return {"store": body.get("store") or "", "shipper": body.get("shipper") or "",
            "store_matched": bool(body.get("store_matched")), "note": body.get("note") or "",
            "items": body.get("items") or [], "text": body.get("text") or "",
            "file_name": body.get("file_name") or "", "file_b64": body.get("file_b64") or "",
            "seconds": body.get("seconds"), "exception_sync": body.get("exception_sync"),
            "performance": body.get("performance"), "request_id": body.get("request_id"),
            "timings": body.get("timings"), "purchase_plans": body.get("purchase_plans"),
            "processing_reservations": body.get("processing_reservations")}


@router.post("/weights")
def post_weights(req: WeightRequest, user=Depends(get_current_active_user),
                 db: Session = Depends(get_db)) -> Dict[str, Any]:
    who = _who(user)
    db.close()
    return _engine(engine.query_weights, req.model_dump(), requested_by=who)


@router.post("/export")
def post_export(req: ExportRequest, user=Depends(get_current_active_user),
                db: Session = Depends(get_db)) -> Dict[str, Any]:
    store_ids, names = _store_scope(req.store_ids, user, db)
    target = req.export_store_id or (store_ids[0] if store_ids else None)
    store = (names[store_ids.index(target)] if store_ids
             else _store_scope([target], user, db)[1][0])
    payload = {"store": store, "shipper": req.shipper.strip() or user.full_name or "",
               "items": [item.model_dump() for item in req.items]}
    who = _who(user)
    db.close()
    return _engine(engine.export_plan, payload, requested_by=who)


@router.post("/export-quantities")
def post_export_quantities(req: QuantityExportRequest, user=Depends(get_current_active_user),
                           db: Session = Depends(get_db)) -> Dict[str, str]:
    
    db.close()
    try:
        return export_quantities(req)
    except Exception as error:
        logger.warning("event=stock_check.export_quantities_failed rows=%d error_type=%s",
                       len(req.rows), type(error).__name__)
        raise HTTPException(503, "库存数量导出暂时失败，请重试。") from None
