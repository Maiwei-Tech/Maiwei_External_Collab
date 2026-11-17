"""product_ops 路由 — 运营产品列表(只读两端点,无任何 POST)。

鉴权:复用 listing 菜单 ACL(require_menu("listing"))— 用户反正需要该权限
才能调 listing 模块的写端点(标记是否要作图),口径天然一致。

ACL:非 admin 强制 product_developer = 本人 full_name **+ 单独授权给他的开发人**
(`auth.developer_grant`,用于「A 的品交给 B 代管」);admin 可看全部并按开发人筛选。
"""
from __future__ import annotations

import asyncio
import base64
import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session, joinedload

import database as _db
from database import get_db
from auth.dependencies import oauth2_scheme
from auth.models import User
from auth.utils import decode_access_token, is_admin
from auth.developer_grant import (
    get_granted_developer_names_by_user_id,
    product_developer_scope_names,
)
from portal.menu_access import require_menu

from product_ops import queries
from product_ops.ai_service import (
    STATE_WAITING_INPUT,
    build_auto_generation_input,
    build_combo_reference_images,
    decide_image_set,
    generate_image_set_from_drawdev,
    regenerate_image_set_from_drawdev,
)
from product_ops.drawdev_service import row_to_drawdev_payload
from product_ops.generation_queue import SOURCE_MANUAL, run_with_generation_queue
from product_ops.models import ProductOpsAiImageSet, ProductOpsAiSkuState
from product_ops.mwkj import get_mwkj_engine
from product_ops.schemas import (
    AiDecisionIn,
    AiGenerateIn,
    AiImageOut,
    AiImageSetOut,
    AiRegenerateIn,
    AiSuggestedInputOut,
    AiSkuOut,
    AiSkuStateOut,
    AiStatesIn,
    AiStatesOut,
    AiStateOverlay,
    ArtworkInfo,
    ComboChild,
    DimensionImageIn,
    EditImageIn,
    ListedShop,
    OptionsOut,
    ProductListOut,
    ProductRow,
)
from prompt_gen import storage
from prompt_gen.models import PromptGenDrawDevHistory

router = APIRouter(prefix="/api/product-ops", tags=["运营产品列表"])

_menu_dep = require_menu("listing")

_ARTWORK_FILTERS = {"", "required", "not_required", "unset"}


_ARTWORK_STATE_FILTERS = {"", "done", "in_progress", "to_assign"}






_AI_HAS_IMAGES = "has_images"
_AI_NO_IMAGES = "no_images"
_AI_RAW_STATUSES = {
    "pending_review",
    "accepted",
    "sent_to_artwork",
    "generating",
    "queued",
    "waiting_input",
    "failed",
    "skipped",
}
_AI_RESULT_FILTERS = {"", _AI_HAS_IMAGES, _AI_NO_IMAGES}
_AI_STATUS_FILTERS = {""} | _AI_RAW_STATUSES










_STAGE_FILTERS = {"", "all", "processing", "artwork", "listing_ready", "listed"}


def _resolve_ai_filter_skus(db: Session, ai: str) -> tuple[list[str], bool]:
    """AI 状态筛选 → (sku 集合, exclude 标志)。在门户库(PG)算,与作图筛选合并后注入。

    has_images → 命中"最新套图 images_ok>0"的 sku(include);
    no_images  → 同一集合取补集(exclude=True);
    其余        → 按 sku_state.status 精确匹配(include)。
    所有 include 命中集合都很小(已作图/在途/失败均 ≤ 数百),不会产生 seen 级大列表。
    """
    if ai in (_AI_HAS_IMAGES, _AI_NO_IMAGES):
        rows = (
            db.query(ProductOpsAiSkuState.sku)
            .join(
                ProductOpsAiImageSet,
                ProductOpsAiImageSet.id == ProductOpsAiSkuState.latest_set_id,
            )
            .filter(ProductOpsAiImageSet.images_ok > 0)
            .all()
        )
        return [r[0] for r in rows], (ai == _AI_NO_IMAGES)
    rows = (
        db.query(ProductOpsAiSkuState.sku)
        .filter(ProductOpsAiSkuState.status == ai)
        .all()
    )
    return [r[0] for r in rows], False


def _combine_sku_filters(
    a: tuple[Optional[list], bool], b: tuple[Optional[list], bool]
) -> tuple[Optional[list], bool]:
    """把两个 (sku 集合, exclude) 约束合并成一个,供单一 sku_filter 注入。

    None 集合 = 该侧无约束。两 include→交集;两 exclude→并集(都排除);
    一 include 一 exclude→include 减去 exclude。
    """
    if a[0] is None:
        return b
    if b[0] is None:
        return a
    sa, ea = set(a[0]), a[1]
    sb, eb = set(b[0]), b[1]
    if not ea and not eb:
        return list(sa & sb), False
    if ea and eb:
        return list(sa | sb), True
    inc, exc = (sa, sb) if not ea else (sb, sa)
    return list(inc - exc), False


def _union_sku_filters(
    a: tuple[Optional[list], bool], b: tuple[Optional[list], bool]
) -> tuple[Optional[list], bool]:
    """把两个 (sku 集合, exclude) 约束求**并集(OR)**,供 stage 组合用。

    None 集合 = 该侧无约束(全集),并集仍是全集(返回 None)。
    两 include→并(IN a∪b);两 exclude→¬a∨¬b=¬(a∩b)(exclude 交集);
    一 include 一 exclude→inc∪¬exc = ¬(exc−inc)(exclude)。
    """
    if a[0] is None or b[0] is None:
        return (None, False)
    sa, ea = set(a[0]), a[1]
    sb, eb = set(b[0]), b[1]
    if not ea and not eb:
        return list(sa | sb), False
    if ea and eb:
        return list(sa & sb), True
    inc, exc = (sa, sb) if not ea else (sb, sa)
    return list(exc - inc), True


def _resolve_stage_sku_filter(
    db: Session, mwkj_engine, stage: str
) -> tuple[Optional[list], bool]:
    """工作阶段 → 单一 (sku 集合, exclude)。单向流水线、各段互斥(见 _STAGE_FILTERS 注释)。

    可用图 = AI满意(accepted) 或 美工已出图(done);作图需求 = artwork required。
    待处理 / 美工流程 公共底 = 无listing & 非满意 & 非美工图(= 还没可用图),
    再按「运营有没有提作图需求(required)」二分。AI 状态在门户库(db)算,作图/美工/listing 在 mwkj 算。
    """
    has_listing = queries.query_listing_state_filter_skus(mwkj_engine)
    no_listing = (has_listing, True)   
    if stage == "listed":
        return (has_listing, False)    
    accepted = _resolve_ai_filter_skus(db, "accepted")                     
    done = queries.query_artwork_state_filter_skus(mwkj_engine, "done")    
    if stage == "listing_ready":
        
        return _combine_sku_filters(no_listing, _union_sku_filters(accepted, done))
    
    base = _combine_sku_filters(
        _combine_sku_filters(no_listing, (accepted[0], True)),  
        (done[0], True),                                        
    )
    required = queries.query_artwork_filter_skus(mwkj_engine, "required")  
    if stage == "artwork":
        return _combine_sku_filters(base, required)             
    if stage == "processing":
        return _combine_sku_filters(base, (required[0], True))  
    raise ValueError(f"未知工作阶段: {stage}")


def _safe_product_engine():
    """Listing 产品库不可用时统一转 HTTP 错误。"""
    try:
        return get_mwkj_engine()
    except RuntimeError as e:
        raise HTTPException(500, str(e))
    except Exception as e:
        raise HTTPException(503, f"Listing 产品库暂不可用: {e}")


def _grants_for(user_id: Optional[int], full_name: str) -> Any:
    """See the collaboration README for environment and data scope."""
    if not user_id or _db.SessionLocal is None:
        return full_name
    s = _db.SessionLocal()
    try:
        extra = [n for n in get_granted_developer_names_by_user_id(user_id, s) if n != full_name]
    except Exception:  # noqa: BLE001
        return full_name
    finally:
        s.close()
    return ([full_name] + extra) if extra else full_name


def _resolve_scope(user: User) -> tuple[Any, Optional[str]]:
    """返回 (developer_scope, hint)。非 admin 只看自己 + 授权给他的开发人;full_name 空给提示。

    ★ 这里刻意**不并入部门组长的组员**:product_ops 历史上就只给自己,「组长看组员」
      是 listing 那边的口径。顺手带上等于给所有组长悄悄扩权,那是另一件事。
    """
    if is_admin(user):
        return None, None
    full_name = (user.full_name or "").strip()
    if not full_name:
        return "", "当前账号未配置姓名(full_name),无法匹配开发人 — 请联系管理员补全"
    return _grants_for(getattr(user, "id", None), full_name), None


def _jsonline(obj: Dict[str, Any]) -> bytes:
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


def _parse_json(value: str, fallback: Any) -> Any:
    try:
        parsed = json.loads(value or "")
    except Exception:
        return fallback
    return parsed if parsed is not None else fallback


def _ai_state_payload(row: ProductOpsAiSkuState) -> AiSkuStateOut:
    return AiSkuStateOut(
        sku=row.sku,
        status=row.status,
        latestSetId=row.latest_set_id,
        seenAt=row.seen_at,
        autoQueuedAt=row.auto_queued_at,
        autoStartedAt=row.auto_started_at,
        autoFinishedAt=row.auto_finished_at,
        generationAttempts=int(row.generation_attempts or 0),
        lastError=row.last_error or "",
        lastErrorAt=row.last_error_at,
    )


def _local_image_exists(path: Optional[str]) -> bool:
    """这张图的本地权威副本是否在本后端磁盘上。"""
    if not path:
        return False
    try:
        return storage.absolute_path(path).exists()
    except Exception:
        return False


def _ai_set_payload(
    row: ProductOpsAiImageSet,
    bed_map: Optional[Dict[str, str]] = None,
) -> AiImageSetOut:
    """套图 ORM → 出参。bed_map(role→图床直链)可选。

    本地优先:本地文件在本后端时**不下发 bedUrl**,前端走本地(/ai/images 端点,blob);
    本地缺失才下发 bedUrl,前端直接 <img src=图床直链> 原生加载(绕开 blob/后端重定向)。
    images_json 是 history 的拷贝、不含 bed_url,故直链由调用方从 history 表解析后传入。"""
    bed_map = bed_map or {}
    images_raw = _parse_json(row.images_json, [])
    images = []
    if isinstance(images_raw, list):
        for im in images_raw:
            if not isinstance(im, dict):
                continue
            role = im.get("role") or ""
            ok = bool(im.get("ok"))
            images.append(
                AiImageOut(
                    role=role,
                    ok=ok,
                    filename=im.get("filename") or "",
                    size=int(im.get("size") or 0),
                    error=im.get("error"),
                    url=(
                        f"/api/product-ops/ai/images/{row.id}/{role}"
                        if ok and role
                        else None
                    ),
                    
                    bedUrl=(
                        bed_map.get(role)
                        if (ok and role and bed_map.get(role) and not _local_image_exists(im.get("path")))
                        else None
                    ),
                )
            )
    input_snapshot = _parse_json(row.input_snapshot_json, {})
    prompts = _parse_json(row.prompts_json, [])
    return AiImageSetOut(
        id=row.id,
        sku=row.sku,
        version=row.version,
        drawdevHistoryId=row.drawdev_history_id,
        source=row.source,
        status=row.status,
        decision=row.decision,
        inputSnapshot=input_snapshot if isinstance(input_snapshot, dict) else {},
        prompts=prompts if isinstance(prompts, list) else [],
        images=images,
        imagesOk=int(row.images_ok or 0),
        imagesTotal=int(row.images_total or 0),
        decisionByName=row.decision_by_name or "",
        decidedAt=row.decided_at,
        errorMessage=row.error_message or "",
        createdAt=row.created_at,
        updatedAt=row.updated_at,
    )


def _ai_suggested_input_payload(product_row: Dict[str, Any], sku: str) -> AiSuggestedInputOut:
    source_row = _merge_nonempty(product_row, _query_mwkj_input(sku))
    built = build_auto_generation_input(source_row)
    return AiSuggestedInputOut(
        productName=built.product_name or "",
        dimensions=built.dimensions or "",
        mainImageUrl=built.main_image_url,
        competitorUrl=built.competitor_url,
        missing=built.missing,
    )


def _assert_sku_visible(user: User, sku: str) -> Dict[str, Any]:
    scope, hint = _resolve_scope(user)
    if scope == "":
        raise HTTPException(403, hint or "当前账号无法匹配开发人")
    eng = _safe_product_engine()
    with eng.connect() as conn:
        row = queries.query_product_by_sku(conn, sku=sku, developer_scope=scope)
    if not row:
        raise HTTPException(404, "SKU 不存在或无权查看")
    return row


def _query_mwkj_input(sku: str) -> Dict[str, Any]:
    try:
        return queries.query_mwkj_ai_inputs(get_mwkj_engine(), [sku]).get(sku, {})
    except Exception:
        return {}


def _merge_nonempty(*rows: Dict[str, Any]) -> Dict[str, Any]:
    merged: Dict[str, Any] = {}
    for row in rows:
        for key, value in (row or {}).items():
            if value not in (None, ""):
                merged[key] = value
    return merged


def _authenticate_listing_menu_eager(token: str) -> Dict[str, Any]:
    """给流式端点用:短 session 验 token + listing 菜单 ACL,立即关。"""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无效的认证凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )
    payload = decode_access_token(token)
    if payload is None or payload.get("sub") is None:
        raise credentials_exception
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        raise credentials_exception
    if _db.SessionLocal is None:
        raise HTTPException(503, "数据库尚未初始化")
    s = _db.SessionLocal()
    try:
        user = (
            s.query(User)
            .options(joinedload(User.role))
            .filter(User.id == user_id)
            .first()
        )
        if user is None:
            raise credentials_exception
        if not user.is_active:
            raise HTTPException(403, "账户已被禁用")
        admin = is_admin(user)
        if not admin:
            from portal.router import get_user_visible_menu_keys

            visible = get_user_visible_menu_keys(user, s)
            if "listing" not in visible:
                raise HTTPException(403, "无访问「listing」菜单的权限")
        return {
            "id": user.id,
            "username": user.username or "",
            "full_name": user.full_name or "",
            "display_name": (user.full_name or user.username or "").strip(),
            "is_admin": admin,
        }
    finally:
        s.close()


def _assert_sku_visible_for_info(user_info: Dict[str, Any], sku: str) -> Dict[str, Any]:
    if user_info.get("is_admin"):
        scope = None
    else:
        full_name = (user_info.get("full_name") or "").strip()
        if not full_name:
            raise HTTPException(403, "当前账号未配置姓名(full_name),无法匹配开发人")
        scope = _grants_for(user_info.get("id"), full_name)
    eng = _safe_product_engine()
    with eng.connect() as conn:
        row = queries.query_product_by_sku(conn, sku=sku, developer_scope=scope)
    if not row:
        raise HTTPException(404, "SKU 不存在或无权查看")
    return row


def _image_payload_from_url(url: str, sku: str) -> Dict[str, str]:
    from listing.services.image_proxy import load_public_image_for_download

    content_type, buf = load_public_image_for_download(url)
    ext = "jpg"
    base_type = (content_type or "").split(";", 1)[0].lower()
    if base_type.endswith("png"):
        ext = "png"
    elif base_type.endswith("webp"):
        ext = "webp"
    elif base_type.endswith("gif"):
        ext = "gif"
    return {
        "base64": base64.b64encode(buf).decode("ascii"),
        "filename": f"{sku}_main.{ext}",
        "slot": "primary",
        "hint": "",
    }


def _mark_waiting_input(db: Session, sku: str, missing: list[str]) -> None:
    from datetime import datetime

    now = datetime.now()
    row = db.query(ProductOpsAiSkuState).filter(ProductOpsAiSkuState.sku == sku).first()
    if row is None:
        row = ProductOpsAiSkuState(sku=sku, status=STATE_WAITING_INPUT, seen_at=now)
        db.add(row)
    row.status = STATE_WAITING_INPUT
    row.last_error = f"生成缺少: {', '.join(missing)}"
    row.last_error_at = now
    db.commit()


def _write_artwork_required_checked(
    current_user: User,
    db: Session,
    *,
    sku: str,
    status_value: str,
    sets: Optional[int],
) -> Dict[str, Any]:
    """复刻 listing /artwork-required 的权限口径后写作图状态。"""
    from listing import queries as listing_queries
    from listing.services import artwork_dashboard as ad
    from listing.services.artwork_requester import requester_snapshot

    engine = get_mwkj_engine()
    if sets is not None:
        raise HTTPException(422, "作图套数由美工主管分配时填写，请刷新页面后提交需求")
    if not is_admin(current_user):
        allowed = set(product_developer_scope_names(current_user, db))
        if not allowed:
            raise HTTPException(403, "无法识别当前用户身份")
        row = listing_queries.fetch_product_detail(engine, sku)
        if row:
            owners = listing_queries.product_developer_owner_names(row)
            if not (allowed & owners):
                raise HTTPException(403, f"无权改 SKU '{sku}' 的作图状态")
    try:
        return ad.set_artwork_required(
            engine,
            sku=sku,
            status=status_value,
            sets=sets,
            owner_scope=None if is_admin(current_user) else list(allowed),
            requester=requester_snapshot(current_user),
            request_only=True,
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))


def _ai_overlay_for_skus(db: Session, skus: list[str]) -> dict[str, AiStateOverlay]:
    """批量查 SKU 的 product_ops AI 派生状态(状态 + 最新套图摘要)。
    给 /products 列表内联与 /ai/states 叠加端点共用,避免 N 次 /ai/sku 请求。
    只返回 product_ops 私有派生状态(状态枚举 + 图片张数),不含 listing 业务字段。
    """
    if not skus:
        return {}
    state_rows = (
        db.query(ProductOpsAiSkuState)
        .filter(ProductOpsAiSkuState.sku.in_(skus))
        .all()
    )
    latest_ids = [s.latest_set_id for s in state_rows if s.latest_set_id]
    ai_sets: dict[int, ProductOpsAiImageSet] = {}
    if latest_ids:
        ai_sets = {
            s.id: s
            for s in db.query(ProductOpsAiImageSet)
            .filter(ProductOpsAiImageSet.id.in_(latest_ids))
            .all()
        }
    out: dict[str, AiStateOverlay] = {}
    for st in state_rows:
        latest = ai_sets.get(st.latest_set_id) if st.latest_set_id else None
        out[st.sku] = AiStateOverlay(
            aiStatus=st.status,
            aiLatestSetId=st.latest_set_id,
            aiDecision=latest.decision if latest else None,
            aiImagesOk=latest.images_ok if latest else None,
            aiImagesTotal=latest.images_total if latest else None,
            aiVersion=latest.version if latest else None,
        )
    return out


@router.get("/products", response_model=ProductListOut)
def list_products(
    keyword: Optional[str] = Query(None, max_length=100),
    brand: Optional[str] = Query(None, max_length=200),
    category: Optional[str] = Query(None, max_length=200),
    open_status: Optional[int] = Query(None, ge=0, le=1),
    artwork: str = Query("", description="作图要求筛选: required/not_required/unset"),
    artwork_state: str = Query("", description="美工出图状态筛选: done(已出图)/in_progress(待出图)/to_assign(待分配)"),
    ai: str = Query("", description="出图结果筛选: has_images/no_images"),
    ai_status: str = Query("", description="处理状态筛选: pending_review/accepted/sent_to_artwork/generating/queued/waiting_input/failed"),
    stage: str = Query("", description="工作阶段主轴: processing(待处理)/artwork(美工流程)/listing_ready(可建Listing)/listed(已有Listing)/all"),
    created_from: str = Query("", alias="createdFrom", pattern=r"^(\d{4}-\d{2}-\d{2})?$", description="创建时间起 YYYY-MM-DD(含当天)"),
    created_to: str = Query("", alias="createdTo", pattern=r"^(\d{4}-\d{2}-\d{2})?$", description="创建时间止 YYYY-MM-DD(含当天)"),
    developer: Optional[str] = Query(None, max_length=100, description="开发人筛选(仅 admin)"),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=queries.MAX_PAGE_SIZE),
    order_by: str = Query("create_time"),
    order_desc: bool = Query(True),
    db: Session = Depends(get_db),
    user: User = Depends(_menu_dep),
):
    if artwork not in _ARTWORK_FILTERS:
        raise HTTPException(400, f"artwork 参数仅支持 {sorted(_ARTWORK_FILTERS - {''})}")
    if artwork_state not in _ARTWORK_STATE_FILTERS:
        raise HTTPException(400, f"artwork_state 参数仅支持 {sorted(_ARTWORK_STATE_FILTERS - {''})}")
    if ai not in _AI_RESULT_FILTERS:
        raise HTTPException(400, f"ai 参数仅支持 {sorted(_AI_RESULT_FILTERS - {''})}")
    if ai_status not in _AI_STATUS_FILTERS:
        raise HTTPException(400, f"ai_status 参数仅支持 {sorted(_AI_STATUS_FILTERS - {''})}")
    if stage not in _STAGE_FILTERS:
        raise HTTPException(400, f"stage 参数仅支持 {sorted(_STAGE_FILTERS - {''})}")

    scope, hint = _resolve_scope(user)
    if scope == "":  
        return ProductListOut(rows=[], total=0, page=page, size=size, hint=hint)

    
    sku_filter = None
    sku_filter_exclude = False
    if artwork:
        try:
            sku_filter, sku_filter_exclude = queries.query_artwork_filter_skus(
                get_mwkj_engine(), artwork
            )
        except ValueError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            raise HTTPException(503, f"作图状态数据源(mwkj)暂不可用: {e}")
        if not sku_filter and not sku_filter_exclude:
            return ProductListOut(rows=[], total=0, page=page, size=size)

    
    if artwork_state:
        try:
            aw_skus, aw_exclude = queries.query_artwork_state_filter_skus(
                get_mwkj_engine(), artwork_state
            )
        except ValueError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            raise HTTPException(503, f"出图状态数据源(mwkj)暂不可用: {e}")
        sku_filter, sku_filter_exclude = _combine_sku_filters(
            (sku_filter, sku_filter_exclude), (aw_skus, aw_exclude)
        )
        if sku_filter is not None and not sku_filter and not sku_filter_exclude:
            return ProductListOut(rows=[], total=0, page=page, size=size, hint=hint)

    
    
    if ai or ai_status:
        for val in (ai, ai_status):
            if not val:
                continue
            v_skus, v_exclude = _resolve_ai_filter_skus(db, val)
            sku_filter, sku_filter_exclude = _combine_sku_filters(
                (sku_filter, sku_filter_exclude), (v_skus, v_exclude)
            )
        
        if sku_filter is not None and not sku_filter and not sku_filter_exclude:
            return ProductListOut(rows=[], total=0, page=page, size=size, hint=hint)
        if sku_filter and len(sku_filter) > queries.ARTWORK_FILTER_SKU_CAP:
            raise HTTPException(400, "筛选命中数据量过大,请先缩小范围(品牌/关键词)")

    
    
    if stage and stage != "all":
        try:
            st_skus, st_exclude = _resolve_stage_sku_filter(db, get_mwkj_engine(), stage)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            raise HTTPException(503, f"工作阶段数据源(mwkj)暂不可用: {e}")
        sku_filter, sku_filter_exclude = _combine_sku_filters(
            (sku_filter, sku_filter_exclude), (st_skus, st_exclude)
        )
        if sku_filter is not None and not sku_filter and not sku_filter_exclude:
            return ProductListOut(rows=[], total=0, page=page, size=size, hint=hint)
        if sku_filter and len(sku_filter) > queries.ARTWORK_FILTER_SKU_CAP:
            raise HTTPException(400, "筛选命中数据量过大,请先缩小范围(品牌/关键词)")

    eng = _safe_product_engine()
    with eng.connect() as conn:
        rows, total = queries.query_products(
            conn,
            developer_scope=scope,
            developer_choice=developer if is_admin(user) else None,
            keyword=keyword,
            brand=brand or None,
            category=category or None,
            open_status=open_status,
            created_from=created_from.strip(),
            created_to=created_to.strip(),
            sku_filter=sku_filter,
            sku_filter_exclude=sku_filter_exclude,
            page=page,
            size=size,
            order_by=order_by,
            order_desc=order_desc,
        )
        
        from listing.queries import parse_combo_sku_list

        combo_child_skus_map: Dict[str, List[str]] = {}
        _all_child_skus: List[str] = []
        for _r in rows:
            if int(_r.get("is_combo") or 0) == 1:
                _cs = parse_combo_sku_list(_r.get("sku_list"))
                if _cs:
                    combo_child_skus_map[_r["sku"]] = _cs
                    _all_child_skus.extend(_cs)
        combo_child_detail = (
            {c["sku"]: c for c in queries.get_combo_children_detail(conn, _all_child_skus)}
            if _all_child_skus
            else {}
        )

    artwork_map = queries.enrich_artwork(get_mwkj_engine(), [r["sku"] for r in rows])
    
    artwork_available = artwork_map is not None
    artwork_map = artwork_map or {}

    ai_overlay = _ai_overlay_for_skus(db, [r["sku"] for r in rows])

    out_rows = []
    for r in rows:
        ov = ai_overlay.get(r["sku"])
        _listed = r.get("listed_shops") or []
        _variant = r.get("variant") or {}
        out_rows.append(
            ProductRow(
                sku=r["sku"],
                spu=r["spu"],
                productName=r["product_name"],
                picUrl=r["pic_url"],
                brandName=r["brand_name"],
                categoryName=r["category_name"],
                cgPrice=float(r["cg_price"]) if r["cg_price"] is not None else None,
                productDeveloper=r["product_developer"],
                openStatus=r["open_status"],
                statusText=r["status_text"],
                supplierName=r.get("supplier_name"),
                isCombo=int(r["is_combo"] or 0) == 1,
                comboChildSkus=combo_child_skus_map.get(r["sku"], []),
                comboChildCount=len(combo_child_skus_map.get(r["sku"], [])),
                comboChildren=[
                    ComboChild(**combo_child_detail[cs])
                    for cs in combo_child_skus_map.get(r["sku"], [])
                    if cs in combo_child_detail
                ],
                listedShops=[ListedShop(**s) for s in _listed],
                listedCount=len(_listed),
                isVariant=bool(_variant.get("isVariant")),
                variantBadgeLabel=_variant.get("variantBadgeLabel"),
                variantGroupKey=_variant.get("variantGroupKey"),
                inMysql=bool(r.get("in_mysql")),
                hasFeishuData=bool(r.get("has_feishu")),
                createTime=r["create_time"],
                updateTime=r["update_time"],
                artwork=ArtworkInfo(**artwork_map[r["sku"]]) if r["sku"] in artwork_map else None,
                aiStatus=ov.aiStatus if ov else None,
                aiLatestSetId=ov.aiLatestSetId if ov else None,
                aiDecision=ov.aiDecision if ov else None,
                aiImagesOk=ov.aiImagesOk if ov else None,
                aiImagesTotal=ov.aiImagesTotal if ov else None,
                aiVersion=ov.aiVersion if ov else None,
            )
        )
    new_today = int(rows[0].get("_new_today") or 0) if rows else 0
    from listing.services.local_image_display import register_page
    register_page(eng, out_rows)
    return ProductListOut(
        rows=out_rows, total=total, page=page, size=size, newToday=new_today,
        artworkAvailable=artwork_available, hint=hint,
    )


@router.get("/options", response_model=OptionsOut)
def list_options(user: User = Depends(_menu_dep)):
    scope, _hint = _resolve_scope(user)
    if scope == "":
        return OptionsOut(brands=[], categories=[], artworkFilterAvailable=False)

    eng = _safe_product_engine()
    with eng.connect() as conn:
        opts = queries.query_options(
            conn, include_developers=is_admin(user), developer_scope=scope
        )
    return OptionsOut(
        brands=opts["brands"],
        categories=opts["categories"],
        developers=opts["developers"],
        isAdmin=is_admin(user),
        artworkFilterAvailable=queries.probe_mwkj(get_mwkj_engine()),
        dataAsOf=opts["dataAsOf"],
    )


@router.post("/ai/states", response_model=AiStatesOut)
def get_ai_states(
    payload: AiStatesIn,
    db: Session = Depends(get_db),
    user: User = Depends(_menu_dep),
):
    """批量叠加 SKU 的 AI 派生状态。

    给"全量平替 products.html"的门户页用:列表主数据走 listing /products,
    再用本端点一次性把 product_ops 私有的 AI 状态叠加到本页 SKU 上(非 N 次 /ai/sku)。
    require_menu("listing") 门控 + **开发人行级过滤**:非 admin 只能拿自己名下 SKU 的 AI 状态
    (口径同其它 AI 端点的 _assert_sku_visible:_resolve_scope 自己 full_name),防跨开发人探状态。
    """
    raw = payload.skus or []
    if len(raw) > 200:
        raise HTTPException(400, "skus 最多 200 个")
    skus = [s.strip() for s in raw if s and s.strip()]
    if not skus:
        return AiStatesOut(states={})

    
    if not is_admin(user):
        scope, _hint = _resolve_scope(user)
        if not scope:  
            return AiStatesOut(states={})
        try:
            eng = _safe_product_engine()
            with eng.connect() as conn:
                visible = queries.query_visible_skus(conn, skus, developer_scope=scope)
        except Exception:
            
            return AiStatesOut(states={})
        skus = [s for s in skus if s in visible]
        if not skus:
            return AiStatesOut(states={})

    return AiStatesOut(states=_ai_overlay_for_skus(db, skus))


@router.get("/ai/sku/{sku}", response_model=AiSkuOut)
def get_ai_sku(
    sku: str,
    db: Session = Depends(get_db),
    user: User = Depends(_menu_dep),
):
    sku = sku.strip()
    product_row = _assert_sku_visible(user, sku)
    state = db.query(ProductOpsAiSkuState).filter(ProductOpsAiSkuState.sku == sku).first()
    sets = (
        db.query(ProductOpsAiImageSet)
        .filter(ProductOpsAiImageSet.sku == sku)
        .order_by(ProductOpsAiImageSet.version.desc(), ProductOpsAiImageSet.id.desc())
        .all()
    )
    latest = None
    if state and state.latest_set_id:
        latest = next((s for s in sets if s.id == state.latest_set_id), None)
    if latest is None and sets:
        latest = sets[0]
    
    
    
    latest_bed_map: Dict[str, str] = {}
    latest_metadata: Optional[Dict[str, Any]] = None
    if latest is not None and latest.drawdev_history_id:
        hist = (
            db.query(PromptGenDrawDevHistory)
            .filter(PromptGenDrawDevHistory.id == latest.drawdev_history_id)
            .first()
        )
        if hist is not None:
            hist_payload = row_to_drawdev_payload(hist)
            latest_metadata = hist_payload.get("metadata") or {}
            for im in hist_payload.get("images") or []:
                role = im.get("role") or ""
                bed_url = im.get("bed_url") or ""
                if role and bed_url:
                    latest_bed_map[role] = bed_url
    latest_payload = _ai_set_payload(latest, latest_bed_map) if latest else None
    if latest_payload is not None and latest_metadata is not None:
        latest_payload.metadata = latest_metadata
    return AiSkuOut(
        sku=sku,
        state=_ai_state_payload(state) if state else None,
        latest=latest_payload,
        suggestedInput=_ai_suggested_input_payload(product_row, sku),
        history=[_ai_set_payload(s) for s in sets],
    )


def _missing_required_inputs(product_name: str, images: list) -> list:
    """出图必填校验:仅产品名 + 主图;尺寸可缺(下游 drawdev/上游自动降级,不出尺寸图)。

    与 auto 路径(build_auto_generation_input)口径一致 —— 尺寸不再是必填。
    """
    missing = []
    if not product_name:
        missing.append("产品名")
    if not images:
        missing.append("主图")
    return missing


@router.post("/ai/sku/{sku}/generate")
async def generate_ai_sku(
    sku: str,
    payload: AiGenerateIn,
    token: str = Depends(oauth2_scheme),
):
    """手动重跑 AI 套图,返回 NDJSON 进度。"""
    sku = sku.strip()
    user_info = _authenticate_listing_menu_eager(token)
    product_row = _assert_sku_visible_for_info(user_info, sku)

    async def _stream():
        if _db.SessionLocal is None:
            yield _jsonline({"type": "error", "message": "数据库尚未初始化"})
            yield _jsonline({"type": "done"})
            return

        db = _db.SessionLocal()
        try:
            source_row = _merge_nonempty(product_row, _query_mwkj_input(sku))
            built = build_auto_generation_input(source_row)
            product_name = (payload.product_name or built.product_name or "").strip()
            
            
            dimensions = ""
            competitor_url = (
                payload.competitor_url
                if payload.competitor_url is not None
                else built.competitor_url
            )
            images = [img.model_dump() for img in payload.images if img.base64]

            if not images and built.main_image_url:
                yield _jsonline({"type": "stage", "stage": "download_main_image"})
                try:
                    
                    
                    images = [await asyncio.to_thread(_image_payload_from_url, built.main_image_url, sku)]
                except Exception as exc:
                    yield _jsonline({
                        "type": "warning",
                        "message": f"主图下载失败: {str(exc)[:160]}",
                    })

            missing = _missing_required_inputs(product_name, images)
            if missing:
                _mark_waiting_input(db, sku, missing)
                yield _jsonline({
                    "type": "error",
                    "error_type": "WAITING_INPUT",
                    "message": f"生成缺少: {', '.join(missing)}",
                })
                yield _jsonline({"type": "done"})
                return

            
            
            from product_ops.combo_groups import resolve_combo_group_refs
            from listing.db import get_db_engine

            group_id, ref_member_skus = resolve_combo_group_refs(get_db_engine(), sku)
            if group_id and ref_member_skus:
                try:
                    def _load_group_refs():
                        with get_mwkj_engine().connect() as _cc:
                            _children = queries.get_combo_children_detail(_cc, ref_member_skus)
                        return build_combo_reference_images(
                            _children, lambda u: _image_payload_from_url(u, sku)
                        )
                    images.extend(await asyncio.to_thread(_load_group_refs))
                except Exception as exc:
                    yield _jsonline({"type": "warning",
                                     "message": f"组合组参考图获取失败(仅用代表主图出图): {str(exc)[:160]}"})
            
            elif int((product_row or {}).get("is_combo") or 0) == 1:
                from listing.queries import parse_combo_sku_list

                _child_skus = parse_combo_sku_list(product_row.get("sku_list"))
                if _child_skus:
                    try:
                        
                        
                        def _load_combo_refs():
                            with get_mwkj_engine().connect() as _cc:
                                _children = queries.get_combo_children_detail(_cc, _child_skus)
                            return build_combo_reference_images(
                                _children, lambda u: _image_payload_from_url(u, sku)
                            )

                        images.extend(await asyncio.to_thread(_load_combo_refs))
                    except Exception as exc:
                        yield _jsonline({
                            "type": "warning",
                            "message": f"组合子件参考图获取失败(仅用父主图出图): {str(exc)[:160]}",
                        })

            queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()

            def _sink(ev: Dict[str, Any]) -> None:
                queue.put_nowait(ev)

            async def _runner():
                
                
                
                
                rdb = _db.SessionLocal()
                try:
                    async def _execute(execution):
                        return await generate_image_set_from_drawdev(
                            rdb,
                            sku=sku,
                            source=SOURCE_MANUAL,
                            payload={
                                "product_name": product_name,
                                "dimensions": dimensions,
                                "competitor_url": competitor_url,
                                "images": images,
                                "listing_copy": payload.listing_copy,
                            },
                            
                            
                            
                            uploader_id=0,
                            uploader_name=user_info["display_name"],
                            on_event=_sink,
                            group_id=group_id,
                            execution=execution,
                        )

                    image_set = await run_with_generation_queue(
                        _db.SessionLocal,
                        sku=sku,
                        source=SOURCE_MANUAL,
                        requested_by_id=int(user_info["id"]),
                        requested_by_name=user_info["display_name"],
                        execute=_execute,
                        on_event=_sink,
                    )
                    await queue.put({
                        "type": "persisted",
                        "imageSet": _ai_set_payload(image_set).model_dump(mode="json"),
                    })
                except Exception as exc:
                    await queue.put({
                        "type": "error",
                        "message": str(exc)[:500] or "生成失败",
                    })
                finally:
                    try:
                        rdb.close()
                    except Exception:
                        pass
                    await queue.put({"type": "done"})

            task = asyncio.create_task(_runner())
            while True:
                ev = await queue.get()
                yield _jsonline(ev)
                if ev.get("type") == "done":
                    break
            await task
        finally:
            db.close()

    return StreamingResponse(
        _stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/ai/sku/{sku}/regenerate")
async def regenerate_ai_sku(
    sku: str,
    payload: AiRegenerateIn,
    token: str = Depends(oauth2_scheme),
):
    """风格重出:改 5 个风格锚点 + hint,复用上一版同套图位重出新版套图,返回 NDJSON 进度。"""
    sku = sku.strip()
    user_info = _authenticate_listing_menu_eager(token)
    product_row = _assert_sku_visible_for_info(user_info, sku)

    async def _stream():
        if _db.SessionLocal is None:
            yield _jsonline({"type": "error", "message": "数据库尚未初始化"})
            yield _jsonline({"type": "done"})
            return

        db = _db.SessionLocal()
        try:
            
            state = (
                db.query(ProductOpsAiSkuState)
                .filter(ProductOpsAiSkuState.sku == sku)
                .first()
            )
            latest_set = None
            if state and state.latest_set_id:
                latest_set = (
                    db.query(ProductOpsAiImageSet)
                    .filter(ProductOpsAiImageSet.id == state.latest_set_id)
                    .first()
                )
            if latest_set is None or not latest_set.drawdev_history_id:
                yield _jsonline({
                    "type": "error",
                    "error_type": "NO_BASE_SET",
                    "message": "没有可重出的套图,请先作图",
                })
                yield _jsonline({"type": "done"})
                return
            history = (
                db.query(PromptGenDrawDevHistory)
                .filter(PromptGenDrawDevHistory.id == latest_set.drawdev_history_id)
                .first()
            )
            if history is None:
                yield _jsonline({
                    "type": "error",
                    "error_type": "NO_HISTORY",
                    "message": "找不到原始出图记录,无法重出",
                })
                yield _jsonline({"type": "done"})
                return

            hist = row_to_drawdev_payload(history)
            analysis_en = hist.get("analysis_en") or ""
            base_meta = hist.get("metadata") or {}
            roles = [
                p.get("role")
                for p in (hist.get("prompts") or [])
                if isinstance(p, dict) and p.get("role")
            ]
            snap = hist.get("input_snapshot") or {}
            product_name = (snap.get("product_name") or hist.get("product_name") or "").strip()
            
            dimensions = ""
            competitor_url = snap.get("competitor_url")
            
            listing_copy = payload.listing_copy or snap.get("listing_copy")
            new_meta = {**base_meta, **(payload.metadata or {})}

            if not analysis_en:
                yield _jsonline({
                    "type": "error",
                    "error_type": "NO_ANALYSIS",
                    "message": "原始分析缺失,请重新作图后再重出",
                })
                yield _jsonline({"type": "done"})
                return

            
            source_row = _merge_nonempty(product_row, _query_mwkj_input(sku))
            built = build_auto_generation_input(source_row)
            images: List[Dict[str, Any]] = []
            if built.main_image_url:
                yield _jsonline({"type": "stage", "stage": "download_main_image"})
                try:
                    
                    images = [await asyncio.to_thread(_image_payload_from_url, built.main_image_url, sku)]
                except Exception as exc:
                    yield _jsonline({
                        "type": "warning",
                        "message": f"主图下载失败: {str(exc)[:160]}",
                    })
            if not images:
                yield _jsonline({
                    "type": "error",
                    "error_type": "WAITING_INPUT",
                    "message": "重出缺少: 主图",
                })
                yield _jsonline({"type": "done"})
                return

            queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()

            def _sink(ev: Dict[str, Any]) -> None:
                queue.put_nowait(ev)

            async def _runner():
                
                rdb = _db.SessionLocal()
                try:
                    async def _execute(execution):
                        return await regenerate_image_set_from_drawdev(
                            rdb,
                            sku=sku,
                            source=SOURCE_MANUAL,
                            analysis_en=analysis_en,
                            product_name=product_name,
                            dimensions=dimensions,
                            metadata=new_meta,
                            roles=roles,
                            hint=payload.hint,
                            listing_copy=listing_copy,
                            competitor_url=competitor_url,
                            images=images,
                            
                            
                            
                            uploader_id=0,
                            uploader_name=user_info["display_name"],
                            on_event=_sink,
                            execution=execution,
                        )

                    image_set = await run_with_generation_queue(
                        _db.SessionLocal,
                        sku=sku,
                        source=SOURCE_MANUAL,
                        requested_by_id=int(user_info["id"]),
                        requested_by_name=user_info["display_name"],
                        execute=_execute,
                        on_event=_sink,
                    )
                    await queue.put({
                        "type": "persisted",
                        "imageSet": _ai_set_payload(image_set).model_dump(mode="json"),
                    })
                except Exception as exc:
                    await queue.put({
                        "type": "error",
                        "message": str(exc)[:500] or "风格重出失败",
                    })
                finally:
                    try:
                        rdb.close()
                    except Exception:
                        pass
                    await queue.put({"type": "done"})

            task = asyncio.create_task(_runner())
            while True:
                ev = await queue.get()
                yield _jsonline(ev)
                if ev.get("type") == "done":
                    break
            await task
        finally:
            db.close()

    return StreamingResponse(
        _stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/ai/sku/{sku}/decision", response_model=AiImageSetOut)
def decide_ai_sku(
    sku: str,
    payload: AiDecisionIn,
    db: Session = Depends(get_db),
    user: User = Depends(_menu_dep),
):
    sku = sku.strip()
    _assert_sku_visible(user, sku)
    try:
        row = decide_image_set(
            db,
            sku=sku,
            decision=payload.decision,
            user_id=user.id,
            user_name=(user.full_name or user.username or "").strip(),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    return _ai_set_payload(row)


@router.get("/ai/images/{set_id}/{role}")
def get_ai_image(
    set_id: int,
    role: str,
    db: Session = Depends(get_db),
    user: User = Depends(_menu_dep),
):
    image_set = (
        db.query(ProductOpsAiImageSet)
        .filter(ProductOpsAiImageSet.id == set_id)
        .first()
    )
    if not image_set:
        raise HTTPException(404, "AI 图版本不存在")
    _assert_sku_visible(user, image_set.sku)
    images = _parse_json(image_set.images_json, [])
    match = None
    if isinstance(images, list):
        match = next(
            (
                im
                for im in images
                if isinstance(im, dict)
                and im.get("role") == role
                and im.get("ok")
                and im.get("path")
            ),
            None,
        )
    if not match:
        raise HTTPException(404, "该角色没有成功产出图")
    
    abs_path = storage.absolute_path(match["path"])
    if abs_path.exists():
        return FileResponse(
            path=str(abs_path),
            media_type=storage.content_type_of(match["path"]),
            filename=match.get("filename") or f"{role}.png",
            headers={"Cache-Control": "private, no-store"},
        )
    
    bed_url = match.get("bed_url")
    if not bed_url and image_set.drawdev_history_id:
        hist = (
            db.query(PromptGenDrawDevHistory)
            .filter(PromptGenDrawDevHistory.id == image_set.drawdev_history_id)
            .first()
        )
        if hist:
            hist_images = _parse_json(hist.images_json, [])
            if isinstance(hist_images, list):
                hist_match = next(
                    (
                        im
                        for im in hist_images
                        if isinstance(im, dict) and im.get("role") == role and im.get("bed_url")
                    ),
                    None,
                )
                if hist_match:
                    bed_url = hist_match.get("bed_url")
    if bed_url:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(bed_url)
    raise HTTPException(404, "图片文件不存在(可能已被清理)")


@router.post("/ai/sku/{sku}/edit-image", response_model=AiImageSetOut)
async def edit_ai_sku_image(
    sku: str,
    payload: EditImageIn,
    token: str = Depends(oauth2_scheme),
):
    """单张重绘(蒙版 inpainting):只换某 role 那一张,复用 prompt_gen 上游 /image/edit。

    不重出整套:拿上游编辑后的单图 → 按 role 覆盖回本套图 images_json。owner/可见性同 generate。
    """
    sku = sku.strip()
    user_info = _authenticate_listing_menu_eager(token)
    _assert_sku_visible_for_info(user_info, sku)

    if _db.SessionLocal is None:
        raise HTTPException(503, "数据库尚未初始化")
    db = _db.SessionLocal()
    try:
        image_set = (
            db.query(ProductOpsAiImageSet)
            .filter(
                ProductOpsAiImageSet.id == payload.image_set_id,
                ProductOpsAiImageSet.sku == sku,
            )
            .first()
        )
        if not image_set:
            raise HTTPException(404, "AI 图版本不存在")

        from prompt_gen.service import edit_draw_dev_image, UpstreamError
        from product_ops.ai_service import apply_ops_image_replace

        
        image_b64 = payload.image.base64 if payload.image else None
        image_filename = (payload.image.filename if payload.image else None) or f"{payload.role}.png"
        if not image_b64:
            cur_images = _parse_json(image_set.images_json, [])
            cur = (
                next(
                    (
                        im for im in cur_images
                        if isinstance(im, dict) and im.get("role") == payload.role and im.get("path")
                    ),
                    None,
                )
                if isinstance(cur_images, list)
                else None
            )
            if not cur:
                raise HTTPException(404, "该 role 当前没有可编辑的图")
            abs_path = storage.absolute_path(cur["path"])
            if not abs_path.exists():
                raise HTTPException(404, "原图文件不存在(可能已被清理),无法蒙版重绘")
            image_b64 = base64.b64encode(abs_path.read_bytes()).decode("ascii")

        try:
            res = await edit_draw_dev_image(
                image_b64=image_b64,
                image_filename=image_filename,
                prompt=payload.prompt,
                mask_b64=(payload.mask.base64 if payload.mask else None),
                quality=payload.quality,
            )
        except UpstreamError as e:
            raise HTTPException(e.status or 502, getattr(e, "user_hint", None) or e.message)
        new_b64 = (res or {}).get("image_b64")
        if not new_b64:
            raise HTTPException(502, "上游未返回重绘图")
        apply_ops_image_replace(db, image_set, payload.role, new_b64, payload.prompt)
        return _ai_set_payload(image_set)
    finally:
        db.close()


@router.post("/ai/sku/{sku}/dimension-image", response_model=AiImageSetOut)
async def dimension_image_ai_sku(
    sku: str,
    payload: DimensionImageIn,
    token: str = Depends(oauth2_scheme),
):
    """补尺寸图(单张):运营手填真实尺寸 → 上游 /dimension-image 出 1 张 dimension_chart,
    按 role 合并进当前套图(套图本身全降级不含尺寸图;此入口单独补/换这一张)。

    仅审图阶段补:要求该 SKU 已有套图(否则 400)。owner/可见性同 generate。
    """
    sku = sku.strip()
    user_info = _authenticate_listing_menu_eager(token)
    product_row = _assert_sku_visible_for_info(user_info, sku)

    dims = (payload.dimensions or "").strip()
    if not any(ch.isdigit() for ch in dims):
        raise HTTPException(400, "尺寸必须包含数字(单张尺寸图专用,无数字不出图)")

    if _db.SessionLocal is None:
        raise HTTPException(503, "数据库尚未初始化")
    db = _db.SessionLocal()
    try:
        q = db.query(ProductOpsAiImageSet).filter(ProductOpsAiImageSet.sku == sku)
        if payload.image_set_id:
            image_set = q.filter(ProductOpsAiImageSet.id == payload.image_set_id).first()
        else:
            image_set = q.order_by(
                ProductOpsAiImageSet.version.desc(), ProductOpsAiImageSet.id.desc()
            ).first()
        if not image_set:
            raise HTTPException(400, "该 SKU 还没有套图,请先生成套图后再补尺寸图")

        
        images = [img.model_dump() for img in (payload.images or []) if img.base64]
        source_row = _merge_nonempty(product_row, _query_mwkj_input(sku))
        built = build_auto_generation_input(source_row)
        if not images:
            if not built.main_image_url:
                raise HTTPException(400, "该 SKU 无主图,无法生成尺寸图")
            try:
                
                images = [await asyncio.to_thread(_image_payload_from_url, built.main_image_url, sku)]
            except Exception as exc:
                raise HTTPException(502, f"主图下载失败: {str(exc)[:160]}")
        product_name = (payload.product_name or built.product_name or "").strip() or sku

        from product_ops.drawdev_service import generate_dimension_image, DrawDevUpstreamError
        from product_ops.ai_service import apply_ops_image_replace

        try:
            res = await generate_dimension_image(
                product_name=product_name,
                dimensions=dims,
                input_images=images,
                listing_copy=payload.listing_copy,
            )
        except DrawDevUpstreamError as e:
            raise HTTPException(e.status if 400 <= e.status < 500 else 502, e.message)

        if not res.get("ok") or not res.get("image_b64"):
            warn = "; ".join(str(w) for w in (res.get("warnings") or [])) or "上游未产出尺寸图"
            raise HTTPException(502, f"尺寸图生成失败: {warn}")

        apply_ops_image_replace(
            db,
            image_set,
            res.get("role") or "dimension_chart",
            res["image_b64"],
            res.get("prompt_en"),
        )
        return _ai_set_payload(image_set)
    finally:
        db.close()



from product_ops import listing_copy_service as _lcs
from product_ops.schemas import ListingCopyOut, ListingCopyIn


def _assert_copy_owner(current_user: User, db: Session, sku: str) -> None:
    """改 Listing 文案的归属校验,口径同 _write_artwork_required_checked / artwork-required。"""
    if is_admin(current_user):
        return
    from listing import queries as listing_queries

    allowed = set(product_developer_scope_names(current_user, db))
    if not allowed:
        raise HTTPException(403, "无法识别当前用户身份")
    row = listing_queries.fetch_product_detail(get_mwkj_engine(), sku)
    if row:
        owners = listing_queries.product_developer_owner_names(row)
        if not (allowed & owners):
            raise HTTPException(403, f"无权改 SKU '{sku}' 的 Listing 文案")


@router.get("/ai/sku/{sku}/listing-copy", response_model=ListingCopyOut)
def get_listing_copy(sku: str, user: User = Depends(_menu_dep)):
    """有效文案(manual 覆盖优先,否则飞书镜像)+ 是否覆盖 + 飞书原文(供恢复对照)。"""
    sku = sku.strip()
    _assert_sku_visible(user, sku)
    return ListingCopyOut(**_lcs.get_effective_copy(get_mwkj_engine(), sku))


@router.put("/ai/sku/{sku}/listing-copy", response_model=ListingCopyOut)
def put_listing_copy(
    sku: str,
    payload: ListingCopyIn,
    db: Session = Depends(get_db),
    user: User = Depends(_menu_dep),
):
    """保存运营覆盖(写 manual 版本 is_current=1)。owner 校验。"""
    sku = sku.strip()
    _assert_sku_visible(user, sku)
    _assert_copy_owner(user, db, sku)
    res = _lcs.save_override(
        get_mwkj_engine(),
        sku,
        title=payload.title,
        bullets=payload.bullets,
        highlights=payload.highlights,
        by=(user.full_name or user.username or "").strip(),
    )
    return ListingCopyOut(**res)


@router.delete("/ai/sku/{sku}/listing-copy", response_model=ListingCopyOut)
def delete_listing_copy(
    sku: str,
    db: Session = Depends(get_db),
    user: User = Depends(_menu_dep),
):
    """恢复飞书原文(manual 版本 is_current=0)。owner 校验。"""
    sku = sku.strip()
    _assert_sku_visible(user, sku)
    _assert_copy_owner(user, db, sku)
    return ListingCopyOut(**_lcs.restore_feishu(get_mwkj_engine(), sku))
