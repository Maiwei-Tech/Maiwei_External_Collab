"""采购仓库流程 API —— /api/purchase-warehouse/*

第 1 期骨架(§8.2):验证「主库 ORM 空表可查」+「mwkj 源只读可达」两条链路已通,
并注册到 main.py。完整业务端点(收货/质检/异常/入库/出库/BI)见 §8.3~§8.10 分步实现。

鉴权:统一要求登录(get_current_active_user),与项目现有模块一致;管理类操作后续
按需加 require_admin 或菜单 ACL。
"""
import os
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Path as ApiPath, Query, UploadFile
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from database import get_db
from auth.dependencies import get_current_active_user, require_admin
from auth.models import User
from listing.services.image_cos import CosImageError
from portal.menu_access import require_menu, require_menu_eager

from .models import PurchaseWarehouseFlowNode
from .schemas import (
    FlowNodeOut, ReceiveRegisterRequest, QcSubmitRequest,
    ExceptionUpdateRequest, ExceptionReviewRequest,
)
from . import source, services



router = APIRouter(
    prefix="/api/purchase-warehouse",
    tags=["采购仓库流程"],
    dependencies=[Depends(require_menu("warehouse"))],
)


@router.get("/health")
def health(_user: User = Depends(get_current_active_user)):
    """骨架健康检查:确认路由已注册、依赖可注入。不碰任何外部库。"""
    return {"ok": True, "module": "purchase_warehouse", "stage": "skeleton(§8.2)"}


@router.get("/nodes", response_model=List[FlowNodeOut])
def list_nodes(
    limit: int = 50,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """列出流程节点(当前为空表)。验证主库 ORM + get_db 链路,空表返回 []。"""
    limit = max(1, min(limit, 200))
    rows = (
        db.query(PurchaseWarehouseFlowNode)
        .order_by(PurchaseWarehouseFlowNode.id.desc())
        .limit(limit)
        .all()
    )
    return rows


def _node_map_for(db: Session, rows: List[dict]) -> dict:
    
    return services.fetch_existing_node_map(db, [r.get("item_id") for r in rows])


def _sku_img_for(rows: List[dict]) -> dict:
    return services.fetch_sku_images([r.get("sku") for r in rows])


@router.get("/source/by-logistics/{logistics_order_no}")
def source_by_logistics(
    logistics_order_no: str,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """收货/质检扫码:按物流单号查采购子项,按采购单分组返回 + 标注已有节点(§8.3)。

    哨兵/空物流号 → `scannable=false`,前端走未匹配登记;源库失败 → 502 不拖垮门户。
    """
    if not source.is_scannable_logistics(logistics_order_no):
        return {"scannable": False, "reason": "sentinel_or_empty",
                "logistics_order_no": logistics_order_no, "purchase_orders": [],
                "order_count": 0, "item_count": 0}
    try:
        rows = source.fetch_items_by_logistics(logistics_order_no)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"采购源库查询失败: {exc}")
    
    result = services.group_by_logistics(logistics_order_no, rows, None, _sku_img_for(rows))
    result["scannable"] = True
    
    result["receive_status"] = services.fetch_receive_status(db, logistics_order_no)
    return result


@router.get("/source/search")
def source_search(
    logistics_order_no: Optional[str] = None,
    order_sn: Optional[str] = None,
    sku: Optional[str] = None,
    limit: int = 200,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """按物流单 / 采购单 / SKU 组合查询,返回 采购单→物流单→SKU 分组(§8.3)。至少一个有效条件。"""
    limit = max(1, min(limit, 500))
    if not (source.is_scannable_logistics(logistics_order_no)
            or (order_sn or "").strip() or (sku or "").strip()):
        raise HTTPException(status_code=400,
                            detail="至少提供 logistics_order_no / order_sn / sku 之一")
    try:
        rows = source.fetch_items_search(logistics_order_no, order_sn, sku, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"采购源库查询失败: {exc}")
    return services.group_search(rows, _node_map_for(db, rows), _sku_img_for(rows))


@router.get("/source/sku-options")
def source_sku_options(
    logistics_order_no: Optional[str] = None,
    order_sn: Optional[str] = None,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """多采购单 / 多 SKU 包裹的可选 SKU 扁平列表(§8.3)。需 logistics_order_no 或 order_sn。"""
    if not source.is_scannable_logistics(logistics_order_no) and not (order_sn or "").strip():
        raise HTTPException(status_code=400, detail="需提供可扫码的 logistics_order_no 或 order_sn")
    try:
        rows = source.fetch_items_search(logistics_order_no, order_sn, None, limit=500)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"采购源库查询失败: {exc}")
    return {"count": len(rows), "items": services.sku_options(rows, _node_map_for(db, rows), _sku_img_for(rows))}




@router.get("/receive/scan")
def receive_scan(
    logistics_order_no: str,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """收货扫码:按物流单号返回源数据(按采购单分组)+ 已有节点。收货入口语义,复用 by-logistics 分组。"""
    if not source.is_scannable_logistics(logistics_order_no):
        return {"scannable": False, "reason": "sentinel_or_empty",
                "logistics_order_no": logistics_order_no, "purchase_orders": [],
                "order_count": 0, "item_count": 0}
    try:
        rows = source.fetch_items_by_logistics(logistics_order_no)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"采购源库查询失败: {exc}")
    
    result = services.group_by_logistics(logistics_order_no, rows, None, _sku_img_for(rows))
    result["scannable"] = True
    
    result["receive_status"] = services.fetch_receive_status(db, logistics_order_no)
    return result


@router.post("/receive/register")
def receive_register(
    req: ReceiveRegisterRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """提交收货登记 → 逐 SKU(item_id)写 receive 节点,自动记录收货人。

    防重:已「全部/破损到货」的 SKU 跳过(skipped),「部分到货」覆盖返工(§8.4)。
    """
    if not (req.logistics_order_no or "").strip():
        raise HTTPException(status_code=400, detail="logistics_order_no 必填")
    if not req.items:
        raise HTTPException(status_code=400, detail="items 不能为空")
    try:
        created, skipped = services.create_receive_nodes(db, req, user)
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"收货登记写入失败: {exc}")
    if not created and skipped:
        
        raise HTTPException(status_code=409, detail="所选 SKU 均已全部收货,不可重复收货")
    return {"ok": True, "created": len(created), "node_ids": [n.id for n in created],
            "skipped": skipped, "skipped_count": len(skipped)}





_ALLOWED_IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
_MAX_UPLOAD_BYTES = 20 * 1024 * 1024
_EXT_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
             ".webp": "image/webp", ".heic": "image/heic", ".heif": "image/heif"}

_COMPRESS_MIN_BYTES = 1_500_000   
_COMPRESS_MAX_DIM = 1920
_COMPRESS_QUALITY = 80


def _compress_for_bed(data: bytes, filename: str, mime: str):
    """See the collaboration README for environment and data scope."""
    if len(data) < _COMPRESS_MIN_BYTES:
        return data, filename, mime
    try:
        from io import BytesIO
        from PIL import Image, ImageOps
        im = Image.open(BytesIO(data))
        im = ImageOps.exif_transpose(im)              
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        w, h = im.size
        if max(w, h) > _COMPRESS_MAX_DIM:
            s = _COMPRESS_MAX_DIM / float(max(w, h))
            im = im.resize((max(1, int(w * s)), max(1, int(h * s))), Image.LANCZOS)
        buf = BytesIO()
        im.save(buf, format="JPEG", quality=_COMPRESS_QUALITY, optimize=True)
        out = buf.getvalue()
        if out and len(out) < len(data):
            base = os.path.splitext(filename or "warehouse")[0] or "warehouse"
            return out, base + ".jpg", "image/jpeg"
    except Exception as exc:
        print(f"[pw-upload] 服务端压缩跳过({filename}): {exc}")
    return data, filename, mime


def _store_warehouse_image(data: bytes, filename: str, mime: str):
    from local_image_store import save_public_image, remember_source
    from listing.services import image_cos
    original = save_public_image(data, max_bytes=_MAX_UPLOAD_BYTES)
    display_data, name, _mime = _compress_for_bed(data, filename, mime)
    display = original if display_data == data else save_public_image(display_data, max_bytes=_MAX_UPLOAD_BYTES)
    
    remember_source(display["url"], original["path"])
    url = image_cos.upload_bytes(data,source_url=original['url'],context={'operation':'warehouse_upload'})
    return {"ok": True, "url": url, "name": name,
            "size": display["size"]}




















upload_router = APIRouter(
    prefix="/api/purchase-warehouse",
    tags=["采购仓库流程"],
)


async def _save_uploaded_image(file: UploadFile):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in _ALLOWED_IMG_EXT:
        raise HTTPException(status_code=400, detail="仅支持图片(jpg/png/webp/heic)")
    data = await file.read(_MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="空文件")
    if len(data) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="图片过大(上限 20MB)")
    mime = file.content_type or _EXT_MIME.get(ext, "image/jpeg")
    up_name = file.filename or f"warehouse{ext}"
    try:
        return await run_in_threadpool(_store_warehouse_image, data, up_name, mime)
    except CosImageError:
        raise HTTPException(503, "商品图片上传暂未就绪，请稍后重试") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(503, "图片本地保存失败，请稍后重试") from None


@upload_router.post("/upload")
async def upload_image(
    file: UploadFile = File(...),
    _user: User = Depends(require_menu_eager(("warehouse", "warehouse_exception"))),
):
    """收货和异常台的图片上传。"""
    return await _save_uploaded_image(file)


@upload_router.post("/qc/exception-photos")
async def upload_qc_exception_photo(
    file: UploadFile = File(...),
    _user: User = Depends(require_menu_eager(("warehouse_qc",))),
):
    """质检报异常时上传现场照片。"""
    return await _save_uploaded_image(file)


@upload_router.get("/private-images/{source}/{row_id}")
def private_image(
    source: Literal["packages", "qc_units", "exceptions", "return_receipts", "legacy_nodes"],
    row_id: int = ApiPath(gt=0),
    field: str = Query(max_length=64),
    path: str = Query(default="", max_length=128),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    from .private_images import reference_response
    try:
        return reference_response(db, user, source, row_id, field, path)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), "Cache-Control": "private, no-store"}
        raise




@router.get("/items/{source_row_id}/timeline")
def item_timeline(
    source_row_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """单个采购子项(caigoudan.id,快照键)的节点时间线。旧接口,语义不变。"""
    return {"source_row_id": source_row_id,
            "nodes": services.fetch_timeline_by_source_row(db, source_row_id)}


@router.get("/items/by-item-id/{item_id}/timeline")
def item_timeline_by_item_id(
    item_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """按**稳定键 `item_id`** 查采购明细行的节点时间线(异常详情主时间线用,跨全量同步稳定)。"""
    return {"item_id": item_id,
            "nodes": services.fetch_timeline_by_item_id(db, item_id)}


@router.get("/logistics/{logistics_order_no}/timeline")
def logistics_timeline(
    logistics_order_no: str,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """单个物流单的节点时间线(按采购单 / SKU / 处理批次排序)。"""
    return {"logistics_order_no": logistics_order_no,
            "nodes": services.fetch_timeline_by_logistics(db, logistics_order_no)}




@router.get("/qc/scan")
def qc_scan(
    logistics_order_no: str,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """质检扫码:该运单**已收货**的 SKU + 质检状态(待质检/已质检),按采购单分组。

    哨兵/空号 → scannable=false;该运单未收货 → received=false;源库/查询失败 → 502。
    """
    if not source.is_scannable_logistics(logistics_order_no):
        return {"scannable": False, "received": False, "logistics_order_no": logistics_order_no,
                "purchase_orders": [], "pending_count": 0, "item_count": 0}
    try:
        return services.fetch_qc_scan(db, logistics_order_no)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"质检扫码查询失败: {exc}")


@router.post("/qc/submit")
def qc_submit(
    req: QcSubmitRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """提交质检(正常/异常),逐 SKU 写 qc 节点。**照片必填**;异常须选异常类型。

    `reuse_history=True`(老品沿用历史·情形①):照片来自领星历史、可少于 3 张,放宽下限;
    落库后**不重写领星**(信息本就来自领星)。
    """
    reuse = bool(getattr(req, "reuse_history", False))
    n_photo = len(req.attachments or [])
    if not reuse and n_photo < 3:
        raise HTTPException(status_code=400, detail="质检照片至少 3 张")
    if n_photo > 9:
        raise HTTPException(status_code=400, detail="质检照片最多 9 张")
    if req.node_status == "exception" and not (req.exception_type or "").strip():
        raise HTTPException(status_code=400, detail="异常质检须选择异常类型")
    try:
        node = services.create_qc_node(db, req, user)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"质检写入失败: {exc}")
    node_id, node_status = node.id, node.node_status
    
    
    lingxing = None
    if node_status == "done" and not reuse:
        lingxing = services.push_qc_to_lingxing(db, node)   
        try:
            db.commit()
        except Exception:
            db.rollback()
    return {"ok": True, "node_id": node_id, "node_status": node_status, "lingxing": lingxing}


@router.get("/qc/product-reuse")
def qc_product_reuse(
    sku: str = "",
    _user: User = Depends(get_current_active_user),
):
    """打开质检表单时:查领星 productInfo 判老品/新品 + 给回填数据(「老品质检自动沿用」)。

    返回 mode:reuse_all(情形①)/ reuse_dims_need_photos(情形②)/ manual(情形③)。best-effort,
    未配凭证/失败一律 manual(照常人工质检),绝不因领星问题拦住质检。
    """
    if not (sku or "").strip():
        return {"mode": "manual", "reason": "no_sku"}
    try:
        return services.fetch_product_reuse_info(sku.strip())
    except Exception:
        return {"mode": "manual", "reason": "error"}


@router.post("/qc/{node_id}/resync-lingxing")
def qc_resync_lingxing(
    node_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """手动重试:把某条**正常质检**节点已存的尺寸/图重发领星,更新 `extra_json.lingxing`(不新建节点)。"""
    node = (db.query(PurchaseWarehouseFlowNode)
            .filter(PurchaseWarehouseFlowNode.id == node_id,
                    PurchaseWarehouseFlowNode.node_code == "qc").first())
    if node is None:
        raise HTTPException(status_code=404, detail="质检节点不存在")
    if node.node_status != "done":
        raise HTTPException(status_code=400, detail="仅正常质检可回写领星")
    result = services.push_qc_to_lingxing(db, node)   
    try:
        db.commit()
    except Exception:
        db.rollback()
    return {"ok": bool(result.get("ok")), "node_id": node_id, "lingxing": result}




@router.get("/exceptions")
def list_exceptions(db: Session = Depends(get_db), _user: User = Depends(get_current_active_user)):
    """来货异常列表:当前 `exception`/`reworked` 的 qc/assembly_pack 节点。

    字段对齐前端 `exceptions.vue`(snake_case,前端映射);质检异常自动进列表,无需人工补录。
    """
    return {"records": services.fetch_exceptions(db)}


@router.put("/exceptions/{node_id}")
def update_exception(
    node_id: int,
    req: ExceptionUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """异常处理落库(轻量):处理状态流转 + 处理备注 + 补充图片(不建审批流)。"""
    try:
        node = services.update_exception(db, node_id, req, user)
        if node is None:
            raise HTTPException(status_code=404, detail="异常节点不存在")
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"异常处理写入失败: {exc}")
    return {"ok": True, "node_id": node_id}


@router.post("/exceptions/{node_id}/review")
def review_exception(
    node_id: int,
    req: ExceptionReviewRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    """异常「申请关闭」复核(**仅管理员** require_admin):approve→已关闭(只读、不移列表);reject→回退 prev_status + 原因。"""
    try:
        node = services.review_exception(db, node_id, req.action, req.reason, user)
        if node is None:
            raise HTTPException(status_code=404, detail="异常节点不存在")
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"异常复核写入失败: {exc}")
    return {"ok": True, "node_id": node_id, "action": req.action}





_CONTACT_CACHE: dict = {}


@router.get("/contact")
def contact(name: str = "", _user: User = Depends(get_current_active_user)):
    """员工姓名 → 飞书直达链接(优先聊天窗 open_id;拿不到退回联系人卡片)。查不到映射 → url 为空。

    供质检台点采购员/开发员名字一键联系。正向命中(聊天链接)进程内永久缓存。
    """
    nm = (name or "").strip()
    out = {"name": nm, "url": None}
    if not nm:
        return out
    cached = _CONTACT_CACHE.get(nm)
    if cached is not None:
        return cached
    try:
        from listing.db import get_db_engine
        from listing.services.artwork_assign import _lookup_designer_user_id
        from feishu.service import get_open_id_by_user_id
        user_id = _lookup_designer_user_id(get_db_engine(), nm)
    except Exception:
        user_id = None
    if not user_id:
        return out
    open_id = None
    try:
        open_id = get_open_id_by_user_id(user_id)
    except Exception:
        open_id = None
    if open_id:
        out["url"] = f"https://applink.feishu.cn/client/chat/open?openId={open_id}"
        _CONTACT_CACHE[nm] = out   
    else:
        out["url"] = f"https://applink.feishu.cn/client/contact/open?userId={user_id}"
    return out
