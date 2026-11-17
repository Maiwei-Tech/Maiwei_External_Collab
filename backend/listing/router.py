"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import html
import io
import json
import logging
import os
import re
import threading
import zipfile
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Dict, List, Optional, Sequence
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form, Header, Body, Request, Cookie
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, object_session

from database import get_db
from perf_cache import cached_endpoint
from auth.models import User
from auth.utils import is_admin
from auth.dept_head import (
    get_member_full_names_under_user_as_head,
)


from auth.developer_grant import product_developer_scope_names
from portal.menu_access import require_menu, require_any_menu, require_menu_eager
from stores.acl import get_user_visible_stores
from listing.db import get_db_engine, mysql_error_code

from listing import queries as q
from listing.constants import BIZ_LINE_LABELS, DEFAULT_WARRANTY_DESCRIPTION, biz_line_of, biz_line_of_skus, business_line_filter_sql
from listing.services.artwork_workload import public_workload
from listing.services.copy_submission_guard import check_copy_attributes
from listing.services.copy_language import developer_from_product_info, with_copy_language_instruction
from listing.services.product_qc_images import product_qc_image_urls, qc_file_ids
from listing.services import artwork_quota as aq
from listing.services import artwork_dispatch as artwork_dispatch
from listing.services.legacy_product_scope import (
    can_use_legacy_product,
    legacy_product_prefixes_for_user,
    matches_legacy_product_prefix,
)
from listing.services.product_sku_scope import can_use_granted_product, granted_product_skus
from listing.schemas import (
    ArtworkDeliveryDeadlineIn,
    ArtworkReportCorrectionIn,
    ArtworkReportDecisionIn,
    ArtworkRevisedQuantityIn,
    ListingErrorReportIn,
    ShopOut,
    ShopsOut,
    MeOut,
    ShopBrandsOut,
    ShopBrandItem,
    ProductListOut,
    ProductOut,
    SupplyStatusOut,
    ProductDetailOut,
    ExistingListingsOut,
    ProductDetailBatchIn,
    ProductDetailBatchOut,
    ImageZipDownloadIn,
    ImageZipBatchIn,
    ListingDraftOut,
    PayloadIn,
    PayloadOut,
    ProductTypeListOut,
    RequiredOut,
    ValidateIn,
    ValidateOut,
    ListingValidationLogIn,
    ArtworkSkuItem,
    ArtworkSkuListOut,
    ComboProductResponse,
    ArtworkQuotaUpsertIn,
    FeishuBatchIn,
    FeishuBatchOut,
    HealthOut,
    CategoriesOut,
    CategoryItem,
    NamesOut,
    ArtworkDesignerNameItem,
    ArtworkDesignerNamesOut,
    
    ListingRecordsOut,
    ListingDetailOut,
    ArtworkAssignIn,
    ArtworkEstimateUpdateIn,
    ArtworkDispatchIn,
    ArtworkReassignIn,
    ArtworkAssignOut,
    ArtworkAssignBatchIn,
    ArtworkAssignBatchOut,
    ArtworkAssignUndoIn,
    ArtworkDispatchRosterIn,
    ArtworkDispatchRosterRevokeIn,
    ArtworkAssignUndoOut,
    ArtworkAssignHistoryOut,
    ArtworkReturnIn,
    ArtworkReturnOut,
    ArtworkDesignerCompletionsOut,
    ArtworkManagerOut,
    ArtworkRequiredIn,
    ArtworkRequiredOut,
    ArtworkRemoveIn,
    ArtworkRequiredBatchIn,
    ArtworkRequiredBatchOut,
    ArtworkGroupWriteIn,
    ArtworkGroupOut,
    ArtworkGroupListOut,
    ArtworkWorkbenchInputOut,
    ArtworkGroupDrawdevInputOut,
)
from listing.services.listing_normalizer import (
    build_listing_draft,
    build_payload_from_draft,
    diff_attributes_to_patches,
    explain_patch_error,
)
from listing.services import schema_cache as sc
from listing.services import sp_api_client as spa
from listing.services import feishu_listing as fsl
from listing.services import artwork_upload as awu
from listing.services import image_cdn

from listing.services import listing_records as lr
from listing.services import attr_value_stats as avs
from listing.services import artwork_assign as aa
from listing.services import artwork_auto_assign as auto_assign
from listing.services import auto_repair as ar
from listing.services import artwork_dashboard as ad
from listing.services import artwork_ai_sets as ai_sets
from listing.services import artwork_groups as ag
from listing.services import artwork_group_requirements as agr
from listing.services import legacy_data_sync as lds
from listing.services import error_report as erp
from listing.services import field_usage as fus
from listing.services import main_image_guard
from listing.services.op_log import log_event, EventType, actor_of
from auth.dependencies import require_admin
from config import config



_BATCH_DETAIL_MAX = 80




_ARTWORK_LEADER_NAME = "演示人员018"




def _resolve_artwork_designer_names(db: Session) -> List[str]:
    """美工卡名单:「美工部/铺货美工」在职成员(去负责人/黑名单),按名排序。

    新人自动进、离职自动出。通讯录查空不回退历史名单，查询失败明确报错。
    """
    try:
        return auto_assign.ph_artwork_designer_names(db)
    except Exception as exc:
        raise HTTPException(503, "暂时无法读取在职美工名单，请稍后重试") from exc



_PRODUCTS_FULL_SCOPE_USERS = {"演示人员003"}

_PRODUCTS_FULL_READ_SCOPE_USERS = {159: "演示人员047"}

_PRODUCTS_PH_ONLY_LIST_USERS = {73: {"演示人员029", "演示人员028"}}


router = APIRouter(prefix="/api/listing", tags=["Listing 工作台"])
logger = logging.getLogger(__name__)


_menu_dep = require_menu("listing")


_menu_dep_eager = require_menu_eager("listing")

_artwork_dep = require_any_menu("listing", "listing_artwork")

_sourcing_dep = require_menu("listing")


_CONFIG_DIR = Path(__file__).parent / "config_data"




def _request_origin(request: Request) -> str:
    
    
    
    cfg_base = str(((config.get("listing") or {}).get("public_base_url")) or "").strip()
    if cfg_base:
        return cfg_base.rstrip("/")
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}".rstrip("/")


def _jwt_from_auth_inputs(
    token: Optional[str],
    authorization: Optional[str],
    authorized_token: Optional[str],
) -> Optional[str]:
    """图片端点鉴权来源:Header > query 兜底 > 主站 cookie。"""
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    if token:
        return token.strip()
    if not authorized_token:
        return None

    for raw in (authorized_token, unquote(authorized_token)):
        value = (raw or "").strip()
        if not value:
            continue
        try:
            parsed = json.loads(value)
        except Exception:
            parsed = None
        if isinstance(parsed, dict) and parsed.get("accessToken"):
            return str(parsed["accessToken"]).strip()
    return None


def _require_listing_image_user(jwt: str, db: Session) -> User:
    from auth.utils import decode_access_token
    payload = decode_access_token(jwt)
    if not payload or not payload.get("sub"):
        raise HTTPException(401, "无效凭据")
    user = db.query(User).filter(User.id == int(payload["sub"])).first()
    if not user or not user.is_active:
        raise HTTPException(401, "用户无效")
    if not is_admin(user):
        from portal.router import get_user_visible_menu_keys
        if "listing" not in get_user_visible_menu_keys(user, db):
            raise HTTPException(403, "无 listing 菜单权限")
    return user


def _require_artwork_image_user(jwt: str, db: Session) -> User:
    from auth.utils import decode_access_token
    payload = decode_access_token(jwt)
    if not payload or not payload.get("sub"):
        raise HTTPException(401, "鏃犳晥鍑嵁")
    user = db.query(User).filter(User.id == int(payload["sub"])).first()
    if not user or not user.is_active:
        raise HTTPException(401, "鐢ㄦ埛鏃犳晥")
    if not is_admin(user):
        from portal.router import get_user_visible_menu_keys
        visible = set(get_user_visible_menu_keys(user, db) or [])
        if not ({"listing", "listing_artwork"} & visible):
            raise HTTPException(403, "鏃?listing/listing_artwork 鑿滃崟鏉冮檺")
    return user


def _user_store_scope(current_user: User, db: Session) -> Optional[List[str]]:
    """返回当前用户可见的店铺 name 列表,匹配 mwkj.amz_shop_list.Shop_Name 字段。

    - admin → None(无限制)
    - 普通员工 → 自己绑定的店铺 name 列表;空列表 → 无可见数据
    """
    if is_admin(current_user):
        return None
    stores = get_user_visible_stores(current_user, db)
    return [s.name for s in stores]


def _session_of(current_user) -> Optional[Session]:
    """current_user 挂着的请求会话;非 ORM 对象 / 已脱离会话时为 None。"""
    try:
        return object_session(current_user)
    except Exception:                                          # noqa: BLE001
        return None


def _is_additional_artwork_manager(current_user: User) -> bool:
    """「美工部」组长 = 全美工主管:两条线都管,本人仍可作图。

    查不到会话 / 查询失败一律**不放权**(fail-closed),下次请求重查。
    """
    user_id = getattr(current_user, "id", None)
    if user_id is None or not getattr(current_user, "is_active", False):
        return False
    db = _session_of(current_user)
    if db is None:
        return False
    try:
        return user_id in auto_assign.artwork_manager_user_ids(db)
    except Exception as exc:                                   # noqa: BLE001
        print(f"[artwork-manager] 读取美工部组长失败(按非主管处理): {exc}")
        return False


def _is_artwork_leader(current_user: User) -> bool:
    return ((current_user.full_name or "").strip() == _ARTWORK_LEADER_NAME
            or _is_additional_artwork_manager(current_user))


def _has_artwork_manager_scope(current_user: User) -> bool:
    return is_admin(current_user) or _is_artwork_leader(current_user)


def _require_artwork_sets_manager(current_user: User) -> None:
    if not _has_artwork_manager_scope(current_user):
        raise HTTPException(403, "只有美工主管可以预估或修改作图套数")


def _can_dispatch_all(current_user: User) -> bool:
    """See the collaboration README for environment and data scope."""
    if _has_artwork_manager_scope(current_user):
        return True
    name = (current_user.full_name or "").strip()
    if not name:
        return False
    try:
        from listing.services import dispatch_roster as _roster
        return _roster.is_active_deputy(get_db_engine(), name)
    except Exception as exc:                                   # noqa: BLE001
        
        print(f"[dispatch-roster] 代理判定失败(按无代理处理): {exc}")
        return False


def _dispatch_acting_as(current_user: User) -> str:
    """这次派单是以什么身份做的 —— 写进事件 detail 供追责。"""
    if is_admin(current_user):
        return "admin"
    if _is_artwork_leader(current_user):
        return "leader"
    return "deputy"


def _assign_owner_scope(current_user: User) -> set:
    """See the collaboration README for environment and data scope."""
    name = (current_user.full_name or "").strip()
    return {name} if name else set()


def _has_full_product_scope(current_user: User) -> bool:
    """运营产品列表数据范围:admin 恒 True;白名单用户对全部产品放开(看/改全员)。

    仅放开 listing 产品数据范围,不改 admin 身份、不触及其它模块。按 full_name 匹配,
    与本模块整套 developer_scope 同口径(developer 隔离本就按 full_name 对产品 developer 字段)。
    """
    if is_admin(current_user):
        return True
    return (current_user.full_name or "").strip() in _PRODUCTS_FULL_SCOPE_USERS


def _has_product_readonly_grant(current_user: User) -> bool:
    """已核实账号的全量只读授权。"""
    expected_name = _PRODUCTS_FULL_READ_SCOPE_USERS.get(getattr(current_user, "id", None))
    return bool(expected_name and getattr(current_user, "is_active", False)
                and (current_user.full_name or "").strip() == expected_name)


def _has_full_product_read_scope(current_user: User) -> bool:
    """全部产品的读取范围，不能用于产品修改、作图或 Listing 提交授权。"""
    return _has_full_product_scope(current_user) or _has_product_readonly_grant(current_user)


def _resolve_artwork_view_designer(current_user: User, requested: str, db: Session) -> str:
    """美工工作台「以组员身份查看」的 designer scope 解析(非 admin / 非负责人路径)。

    - 普通美工 → 恒为自己 full_name(忽略请求里的 designer)
    - 美工组长(部门负责人,head_user_ids)→ 请求 designer ∈ {自己 + 组员} 时放行,
      越界 / 空请求回落自己;复用主站部门负责人机制(同 /products /developers),
      不新增表、不按姓名硬编码。
    """
    allowed = set(get_member_full_names_under_user_as_head(current_user, db))
    req = (requested or "").strip()
    if req and req in allowed:
        return req
    return (current_user.full_name or "").strip()


def _artwork_scope_roster(db):
    try:
        return artwork_dispatch.assignment_roster(db)
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc


def _artwork_allowed_business_lines(current_user, db, roster=None):
    """业务线来自在职部门；菜单、旧任务和浏览器保存值都不能授予另一线权限。"""
    if _has_artwork_manager_scope(current_user):
        return ["puhuo", "jingpu"]
    roster = _artwork_scope_roster(db) if roster is None else roster
    name = (current_user.full_name or "").strip()
    own = next((row["businessLine"] for row in roster if row["name"] == name), None)
    if own:
        return [own]
    members = set(get_member_full_names_under_user_as_head(current_user, db))
    return [line for line in ("puhuo", "jingpu")
            if any(row["name"] in members and row["businessLine"] == line for row in roster)]


def _resolve_artwork_business_line(current_user, requested, db, *, designer="", allow_dispatch=False):
    requested = (requested or "").strip()
    if requested not in ("", "puhuo", "jingpu"):
        raise HTTPException(400, "业务线参数无效")
    manager = _has_artwork_manager_scope(current_user)
    if not designer and (manager or (allow_dispatch and _can_dispatch_all(current_user))):
        return requested
    roster = _artwork_scope_roster(db)
    allowed = _artwork_allowed_business_lines(current_user, db, roster)
    if designer:
        line = next((row["businessLine"] for row in roster if row["name"] == designer), None)
        
        if line:
            allowed = [line] if line in allowed else []
        elif not manager:
            allowed = []
    if not allowed or (requested and requested not in allowed):
        raise HTTPException(403, "只能查看所属业务线的美工页面和数据")
    return requested or (allowed[0] if len(allowed) == 1 else "")


def _assert_artwork_sku_business_line(current_user, db, skus):
    if _has_artwork_manager_scope(current_user):
        return
    allowed = _artwork_allowed_business_lines(current_user, db)
    if not allowed or any(biz_line_of(sku) not in allowed for sku in skus):
        raise HTTPException(403, "不能查看或操作另一业务线的作图任务，请联系美工负责人核查")


def _assert_artwork_ai_set_business_line(current_user, db, image_set):
    if _has_artwork_manager_scope(current_user):
        return
    _assert_artwork_sku_business_line(current_user, db, [image_set.sku])
    if getattr(image_set, "group_id", None):
        try:
            group = ag.get_group(get_db_engine(), image_set.group_id)
        except LookupError:
            raise HTTPException(404, "关联组不存在")
        _assert_artwork_sku_business_line(current_user, db, group.get("skus") or [image_set.sku])


def _shop_row_to_out(row: dict) -> ShopOut:
    return ShopOut(
        id=row["id"],
        sid=row.get("sid"),
        shopName=row["Shop_Name"],
        marketplaceId=row.get("marketplace_id"),
        storeStatus=row.get("Store_status"),
        siteId=row.get("Site_id"),
        siteAbbreviation=row.get("Site_abbreviation"),
        country=row.get("country"),
        currency=row.get("Currency"),
        storeAccountName=row.get("Store_account_name"),
        amazonStoreId=row.get("Amazon_Store_id"),
        personInCharge=row.get("person_in_charge"),
        merchandising=row.get("Merchandising"),
        marketingTeam=row.get("Marketing_Team"),
        spSellerId=row.get("sp_seller_id"),
        spAuthId=row.get("sp_auth_id"),
        spRegion=row.get("sp_region"),
        hasAuth=bool(row.get("sp_has_auth")),
        authorizedAdvertising=row.get("Authorized_advertising"),
        wid=row.get("wid"),
    )


def _product_row_to_out(row: dict, engine: Any = None) -> ProductOut:
    """See the collaboration README for environment and data scope."""
    mysql_dev = (row.get("product_developer") or "").strip() or None
    feishu_dev = (row.get("fs_developer") or "").strip() or None
    has_mysql = bool(row.get("product_name") or row.get("brand_name") or row.get("pic_url"))
    has_feishu = bool(
        row.get("fs_sku")
        or row.get("fs_record_id")
        or row.get("fs_title")
        or row.get("fs_developer")
        or row.get("fs_description")
    )

    price = row.get("cg_price")
    primary_supplier, _ = _primary_supplier_from_quote(
        row.get("supplier_quote"), row.get("supplier_name")
    )
    
    try:
        if (price is None or float(price) <= 0) and row.get("combo_children_price"):
            price = float(row["combo_children_price"])
    except (TypeError, ValueError):
        pass
    
    
    try:
        if (price is None or float(price) <= 0) and (primary_supplier or {}).get("priceWithTax"):
            price = primary_supplier.get("priceWithTax")
    except (TypeError, ValueError):
        pass
    image_status_text = str(row.get("fs_image_status") or "").strip()
    artwork_image_flag = row.get("fs_has_artwork_images")
    if isinstance(artwork_image_flag, str):
        artwork_image_flag = artwork_image_flag.strip().lower() in {"1", "true", "yes", "y"}
    elif artwork_image_flag is not None:
        artwork_image_flag = bool(artwork_image_flag)
    has_artwork_images = bool(
        (
            artwork_image_flag
            if artwork_image_flag is not None
            else (
                _image_urls_from_value(row.get("fs_content_images_bed"))
                or _image_urls_from_value(row.get("fs_content_images"))
            )
        )
        or image_status_text in {"已完成", "已发送", "done", "completed", "已出图", "已出图·图床转换中"}
    )
    artwork_return_detail = _parse_json_field(row.get("fs_artwork_return_detail"))
    if not isinstance(artwork_return_detail, dict):
        artwork_return_detail = {}
    artwork_returned = bool(int(row.get("fs_artwork_returned") or 0))
    if artwork_returned and not image_status_text:
        image_status_text = "已打回"

    image_url = row.get("pic_url") if _is_display_image_url(row.get("pic_url")) else None
    combo_child_skus = q.parse_combo_sku_list(row.get("sku_list"))

    return ProductOut(
        sku=row["sku"],
        spu=row.get("spu"),
        productName=row.get("product_name") or row.get("fs_title"),
        brandName=row.get("brand_name"),
        imageUrl=image_url,
        
        price=price,
        purchaseCost=price,
        supplierName=(primary_supplier or {}).get("supplierName") or row.get("supplier_name") or "",
        supplierPrice=(primary_supplier or {}).get("priceWithTax") if primary_supplier else None,
        supplierCurrencyIcon=(primary_supplier or {}).get("currencyIcon") or "",
        supplierOption=(primary_supplier or {}).get("remark") or "",
        supplierRemark=(primary_supplier or {}).get("remark") or "",
        primarySupplier=primary_supplier,
        length=row.get("cg_package_length"),
        width=row.get("cg_package_width"),
        height=row.get("cg_package_height"),
        weight=row.get("cg_product_gross_weight"),
        
        developer=mysql_dev or feishu_dev,
        mysqlDeveloper=mysql_dev,
        feishuDeveloper=feishu_dev,
        
        inMysql=has_mysql,
        hasFeishuData=has_feishu,
        
        description=row.get("fs_description"),
        bulletPoints=row.get("fs_bullets_raw"),
        searchTerms=row.get("fs_search_terms"),
        imageStatus=image_status_text or row.get("fs_image_status"),
        hasArtworkImages=has_artwork_images,
        artworkRequired=_artwork_required_for_public(row.get("fs_artwork_required")),
        artworkRequiredStatus=_artwork_required_status_for_public(row.get("fs_artwork_required")),
        artworkRequiredSets=q.sets_num(row.get("fs_artwork_required_sets")),
        artworkWorkload=public_workload(row.get("artwork_source_json"), row.get("fs_artwork_required_sets")),
        artworkRequiredUpdatedAt=_ts_to_iso(row.get("fs_artwork_required_updated_at")),
        imageCompletedSets=float(row.get("fs_image_completed_sets") or 0),
        artworkImageSets=q.sets_num(row.get("fs_artwork_required_sets")),
        artworkReturned=artwork_returned,
        artworkReturnedAt=_ts_to_iso(row.get("fs_artwork_returned_at")),
        artworkReturnedBy=(
            str(row.get("fs_artwork_returned_by") or artwork_return_detail.get("operator") or "").strip() or None
        ),
        artworkReturnReason=(
            str(artwork_return_detail.get("reason") or "").strip() or None
        ),
        
        
        
        imageLanguage=(str(row.get("fs_image_language") or "").strip() or None),
        artworkNote=(str(row.get("fs_artwork_note") or "").strip() or None),
        
        
        dueAt=(str(row.get("fs_due_at") or "").strip() or None),
        priority=(str(row.get("fs_priority") or "").strip() or None),
        
        createdAt=str(row["update_time"]) if row.get("update_time") else None,
        
        isNewToday=bool(row.get("is_new_today")),
        
        isCombo=bool(int(row.get("is_combo") or 0)),
        skuList=row.get("sku_list"),
        comboChildSkus=combo_child_skus,
        comboChildCount=len(combo_child_skus),
        
        comboParentSku=(str(row.get("combo_parent_sku")).strip() or None) if row.get("combo_parent_sku") else None,
        comboParentName=(str(row.get("combo_parent_name")).strip() or None) if row.get("combo_parent_name") else None,
        
        listedShops=row.get("listed_shops") or [],
        listedCount=len(row.get("listed_shops") or []),
        artworkDesigner=(str(row.get("fs_artwork") or "").strip() or None),
        
        artworkAssignedAt=(str(row["fs_artwork_assigned_at"])
                           if row.get("fs_artwork_assigned_at") else None),
        artworkDoneAt=(str(row["fs_artwork_done_at"])
                       if row.get("fs_artwork_done_at") else None),
    )




@router.get("/health", response_model=HealthOut)
def health(_: User = Depends(_menu_dep)):
    """探活 — 需要登录 + 有 listing 菜单权限"""
    engine = get_db_engine()
    return HealthOut(ok=True, mysql=q.ping_mysql(engine))


@router.get("/shops", response_model=ShopsOut)
def list_shops(
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    scope = _user_store_scope(current_user, db)
    rows = q.fetch_shops(get_db_engine(), scope)
    me = MeOut(
        userId=current_user.id,
        fullName=current_user.full_name,
        username=current_user.username,
        isAdmin=is_admin(current_user),
    )
    return ShopsOut(items=[_shop_row_to_out(r) for r in rows], me=me)


def _parse_image_ready_filter(value: Optional[str]) -> Optional[bool]:
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if normalized == "":
        return None
    if normalized in {"1", "true", "yes", "y"}:
        return True
    if normalized in {"0", "false", "no", "n"}:
        return False
    raise HTTPException(status_code=400, detail="imageReady must be 1, 0, true or false")


def _safe_count_new_today_products(
    engine: Any,
    *,
    developer_scope: Any,
    developer: str,
    legacy_sku_prefixes: Optional[List[str]] = None,
    granted_skus: Optional[List[str]] = None,
    sku_prefix: str = "",
) -> int:
    try:
        return q.count_new_today_products(
            engine,
            developer_scope=developer_scope,
            developer=developer,
            legacy_sku_prefixes=legacy_sku_prefixes,
            **({"granted_skus": granted_skus} if granted_skus else {}),
            sku_prefix=sku_prefix,
        )
    except SQLAlchemyError:
        logger.warning("Failed to count today's new listing products", exc_info=True)
        return 0


@router.get("/products", response_model=ProductListOut)
def list_products(
    search: str = Query("", description="模糊匹配 sku / 品名"),
    developer: str = Query("", description="开发人(运营)精确匹配"),
    image_ready: Optional[str] = Query(None, alias="imageReady", description="出图状态: 1=已出图, 0=未出图(旧,向后兼容)"),
    artwork_state: Optional[str] = Query(None, alias="artworkState", description="done=已出图 / in_progress=待出图 / to_assign=未确认作图 / unassigned=已提交待分配"),
    new_today: Optional[str] = Query(None, alias="newToday", description="1=只看今日新上传(待运营分配作图)"),
    skus: str = Query("", description="批量精确搜索,逗号/空白分隔的 SKU 清单(上限 500)"),
    created_from: str = Query("", alias="createdFrom", pattern=r"^(\d{4}-\d{2}-\d{2})?$", description="创建时间起 YYYY-MM-DD(含当天)"),
    created_to: str = Query("", alias="createdTo", pattern=r"^(\d{4}-\d{2}-\d{2})?$", description="创建时间止 YYYY-MM-DD(含当天)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(30, ge=1, le=200, alias="pageSize"),
    limit: Optional[int] = Query(None, ge=1, le=200, description="同事原 products.html 使用的分页参数名"),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """SKU 列表(productList + listing_product_master/listing_artwork_tasks)。

    TODO Phase 1.5: 当前未做 store 维度过滤(SKU 表跨店铺),
                    后续需通过 sp_shop_auth 反查关联店铺。
    """
    
    
    
    legacy_prefixes = []
    extra_skus = list(granted_product_skus(current_user))
    if _has_full_product_read_scope(current_user):
        dev_scope = None
    else:
        member_names = product_developer_scope_names(current_user, db)
        dev_scope = member_names[0] if len(member_names) == 1 else member_names
        legacy_prefixes = legacy_product_prefixes_for_user(current_user, db)
    ph_only_names = _PRODUCTS_PH_ONLY_LIST_USERS.get(getattr(current_user, "id", None), ())
    sku_prefix = "PH" if (current_user.full_name or "").strip() in ph_only_names else ""
    engine = get_db_engine()
    image_ready_filter = _parse_image_ready_filter(image_ready)
    aw_state = (artwork_state or "").strip().lower()
    if aw_state and aw_state not in ("done", "in_progress", "to_assign", "unassigned"):
        raise HTTPException(400, "artworkState 必须是 done / in_progress / to_assign / unassigned")
    aw_state = aw_state or None
    new_today_filter = str(new_today or "").strip().lower() in {"1", "true", "yes", "y"}
    sku_list = list(dict.fromkeys(
        s.strip() for s in re.split(r"[\s,;，、；]+", skus or "") if s.strip()
    ))[:500] or None
    result = q.search_products(
        engine,
        **({"granted_skus": extra_skus} if extra_skus else {}),
        developer_scope=dev_scope,
        legacy_sku_prefixes=legacy_prefixes,
        sku_prefix=sku_prefix,
        search=search,
        developer=developer,
        image_ready=image_ready_filter,
        artwork_state=aw_state,
        new_today=new_today_filter,
        sku_list=sku_list,
        created_from=created_from.strip(),
        created_to=created_to.strip(),
        page=page,
        page_size=limit or page_size,
    )
    items_out = [_product_row_to_out(r, engine=engine) for r in result["items"]]
    group_map: Dict[str, List[Dict[str, Any]]] = {}
    for group in ag.list_groups(engine, skus=[item.sku for item in items_out]):
        summary = {
            "groupId": group["id"],
            "groupType": group["groupType"],
            "groupLabel": group["groupLabel"],
            "requiredSets": group["requiredSets"],
            "designer": group.get("designer"),
            "taskStatus": group.get("taskStatus"),
            "skus": group["skus"],
        }
        for member_sku in group["skus"]:
            group_map.setdefault(member_sku, []).append(summary)
    for item in items_out:
        item.isVariant = False
        item.variantGroupKey = None
        item.variantFamilySize = 1
        item.variantColorSetCount = 1
        item.variantBadgeLabel = None
        item.artworkGroups = group_map.get(item.sku, [])
    
    
    
    
    
    try:
        from listing.services import image_opt_radar as _ior
        _flags = _ior.flags_for_skus(engine, [item.sku for item in items_out])
    except Exception as _e:                                    # noqa: BLE001
        print(f"[listing] 二次优化标签跳过(不影响列表): {type(_e).__name__}: {str(_e)[:120]}")
        _flags = {}
    for item in items_out:
        item.imageOptFlag = _flags.get(item.sku)
    
    supply_map = q.fetch_supply_status_for_skus(engine, [item.sku for item in items_out])
    for item in items_out:
        sd = supply_map.get(item.sku)
        if sd:
            item.supply = SupplyStatusOut(**sd)
    mysql_count = sum(1 for it in items_out if it.inMysql)
    feishu_count = sum(1 for it in items_out if it.hasFeishuData)
    new_today_count = _safe_count_new_today_products(
        engine,
        **({"granted_skus": extra_skus} if extra_skus else {}),
        developer_scope=dev_scope,
        legacy_sku_prefixes=legacy_prefixes,
        sku_prefix=sku_prefix,
        developer=developer,
    )
    page_size_val = result["pageSize"]
    total_pages = (result["total"] + page_size_val - 1) // page_size_val if page_size_val else 1
    from listing.services.local_image_display import register_page
    register_page(engine, items_out)
    return ProductListOut(
        items=items_out,
        total=result["total"],
        page=result["page"],
        pageSize=page_size_val,
        mysqlCount=mysql_count,
        feishuCount=feishu_count,
        newTodayCount=new_today_count,
        totalPages=max(1, total_pages),
        currentPage=result["page"],
    )


@router.get("/product-detail", response_model=ProductDetailOut)
def get_product_detail(
    sku: str = Query(..., min_length=1, description="SKU(query param,跟同事原版路径一致)"),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
    marketplaceId: Optional[str] = None,
    locale: Optional[str] = None,
    includeSiteCopies: bool = False,
):
    """See the collaboration README for environment and data scope."""
    engine = get_db_engine()
    row = q.fetch_product_detail(engine, sku)
    if row is None:
        raise HTTPException(404, f"SKU '{sku}' 不存在")
    if not _has_full_product_read_scope(current_user):
        
        allowed = set(product_developer_scope_names(current_user, db))
        owners = q.product_developer_owner_names(row)
        prefixes = legacy_product_prefixes_for_user(current_user, db)
        if (not (allowed & owners) and not matches_legacy_product_prefix(row["sku"], prefixes)
                and not can_use_granted_product(current_user, row["sku"])):
            raise HTTPException(403, f"无权访问 SKU '{sku}'(不在你名下)")
    detail = _detail_row_to_out(sku, row, engine)
    from listing.services.local_image_display import register_page
    register_page(engine, detail)
    if includeSiteCopies:
        from listing.services import copy_workbench as cw
        detail.copySites = cw.site_copies(db, row.get("sku") or sku)
    if marketplaceId:
        from listing.services import copy_workbench as cw
        
        if not any(m["marketplaceId"] == marketplaceId for m in cw.markets()):
            return detail
        try:
            target = cw.destination(marketplaceId, locale)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        cw.overlay_detail(detail, cw.effective_copy(db, row.get("sku") or sku, marketplaceId, target["locale"]))
    return detail


@router.get("/product-qc-image")
def get_product_qc_image(
    sku: str = Query(..., min_length=1),
    file_id: int = Query(..., gt=0),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """Read an authenticated Lingxing image only after checking SKU and file scope."""
    row = q.fetch_product_qc_record(get_db_engine(), sku)
    if row is None:
        raise HTTPException(404, f"SKU '{sku}' 不存在")
    if not _has_full_product_read_scope(current_user):
        allowed = set(product_developer_scope_names(current_user, db))
        owners = q.product_developer_owner_names(row)
        prefixes = legacy_product_prefixes_for_user(current_user, db)
        if (not (allowed & owners) and not matches_legacy_product_prefix(row["sku"], prefixes)
                and not can_use_granted_product(current_user, row["sku"])):
            raise HTTPException(403, f"无权访问 SKU '{sku}'(不在你名下)")
    if file_id not in qc_file_ids(row):
        raise HTTPException(404, "该 SKU 没有这张质检图")

    
    from purchase_warehouse.qc.lingxing_images import load_qc_image
    try:
        hit = load_qc_image(file_id)
    except Exception:
        logging.getLogger(__name__).warning("product_qc_image.unavailable sku=%s file_id=%s", sku, file_id)
        hit = None
    if hit is None:
        
        
        raise HTTPException(503, "质检图暂时无法读取，请稍后重试")
    blob, mime = hit
    return Response(content=blob, media_type=mime, headers={
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/existing-listings", response_model=ExistingListingsOut)
def get_existing_listings(
    sku: str = Query(..., min_length=1, description="本地 SKU,按 listing.local_sku 反查已发布站点"),
    limit: int = Query(50, ge=1, le=100),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """当前本地 SKU 已在 Amazon 创建过的 listing 记录。

    数据源:mwkj.listing,匹配字段为 local_sku。权限跟 /product-detail 一致。
    """
    engine = get_db_engine()
    row = q.fetch_product_detail(engine, sku)
    if row is None:
        raise HTTPException(404, f"SKU '{sku}' 不存在")
    if not (is_admin(current_user) or _has_product_readonly_grant(current_user)):
        allowed = set(product_developer_scope_names(current_user, db))
        owners = q.product_developer_owner_names(row)
        prefixes = legacy_product_prefixes_for_user(current_user, db)
        if (not (allowed & owners) and not matches_legacy_product_prefix(row["sku"], prefixes)
                and not can_use_granted_product(current_user, row["sku"])):
            raise HTTPException(403, f"无权访问 SKU '{sku}'(不在你名下)")
    items = q.fetch_existing_listings_by_local_sku(engine, sku, limit=limit)
    return ExistingListingsOut(sku=sku, count=len(items), items=items)


def _to_num(v: Any) -> Optional[float]:
    """字符串/数字 → float;空/None/解析失败 → None。"""
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _parse_json_field(v: Any) -> Any:
    """See the collaboration README for environment and data scope."""
    if v is None or v == "":
        return None
    if isinstance(v, (dict, list)):
        return v
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:
            return None
    return None


def _image_url_key(url: Any) -> str:
    return str(url or "").strip()


def _is_display_image_url(value: Any) -> bool:
    
    
    url = str(value or "").strip()
    if image_cdn.is_image_bed_url(url):
        return True
    low = url.lower()
    return (
        low.startswith(("http://", "https://"))
        and "open.feishu.cn" not in low
        and "larksuite" not in low
    )


LEGACY_IMAGE_URL_MARKERS = (
    "/static/listing-image-cache/",
    "/api/listing/image-cache/",
    "open.feishu.cn/open-apis/drive/",
    "imgdb.cn",
    "imgdd.cn",
)


def _sanitize_public_raw_fields(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _sanitize_public_raw_fields(v) for k, v in value.items()}
    if isinstance(value, list):
        cleaned_items = []
        for item in value:
            cleaned = _sanitize_public_raw_fields(item)
            if cleaned not in (None, "", [], {}):
                cleaned_items.append(cleaned)
        return cleaned_items
    if isinstance(value, str):
        text_value = value.strip()
        if any(marker in text_value for marker in LEGACY_IMAGE_URL_MARKERS):
            return None
    return value


def _is_source_image_url(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return text.startswith((
        "http://",
        "https://",
        image_cdn.INTERNAL_IMAGE_CACHE_PREFIX,
        image_cdn.DB_IMAGE_CACHE_PREFIX,
    ))


def _source_image_urls_from_value(value: Any) -> list[str]:
    parsed = _parse_json_field(value)
    if parsed is None:
        parsed = value
    urls: list[str] = []

    def visit(item: Any) -> None:
        if not item:
            return
        if isinstance(item, str):
            text = item.strip()
            if text and text[0] in ('[', '{', '"'):
                nested = _parse_json_field(text)
                if nested is not None and nested != text:
                    visit(nested)
                    return
            if _is_source_image_url(text):
                urls.append(text)
            return
        if isinstance(item, list):
            for sub in item:
                visit(sub)
            return
        if isinstance(item, dict):
            url = item.get("url") or item.get("tmp_url") or item.get("file_url") or item.get("src") or item.get("text")
            if url:
                visit(url)
                return
            token = item.get("file_token")
            if token:
                visit(f"https://open.feishu.cn/open-apis/drive/v1/medias/{token}/download")

    visit(parsed)
    return urls


def _image_urls_from_value(value: Any) -> list[str]:
    parsed = _parse_json_field(value)
    if parsed is None:
        parsed = value
    urls: list[str] = []

    def visit(item: Any) -> None:
        if not item:
            return
        if isinstance(item, str):
            text = item.strip()
            if text and text[0] in ('[', '{', '"'):
                nested = _parse_json_field(text)
                if nested is not None and nested != text:
                    visit(nested)
                    return
            if _is_display_image_url(text):
                urls.append(text)
            return
        if isinstance(item, list):
            for sub in item:
                visit(sub)
            return
        if isinstance(item, dict):
            url = item.get("url") or item.get("tmp_url") or item.get("file_url") or item.get("src") or item.get("text")
            if url:
                visit(url)
                return
            token = item.get("file_token")
            if token:
                visit(f"https://open.feishu.cn/open-apis/drive/v1/medias/{token}/download")

    visit(parsed)
    return urls


def _image_urls_from_link(value: Any) -> list[str]:
    if not isinstance(value, str):
        return []
    return [
        line.strip()
        for line in value.splitlines()
        if _is_display_image_url(line.strip())
    ]


def _unique_image_urls(urls: list[str], *, exclude: Optional[set[str]] = None) -> list[str]:
    seen = set(exclude or set())
    out: list[str] = []
    for url in urls:
        key = _image_url_key(url)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(url)
    return out


def _image_bed_url_or_none(
    engine: Any,
    url: Any,
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
) -> Optional[str]:
    text = str(url or "").strip()
    if not text:
        return None
    if image_cdn.is_image_bed_url(text):
        return text
    if engine is None:
        return None
    try:
        converted = image_cdn.ensure_display_image_url(
            engine,
            text,
            sku=sku,
            image_kind=image_kind,
        )
    except Exception:
        return None
    converted_text = str(converted or "").strip()
    if image_cdn.is_image_bed_url(converted_text):
        return converted_text
    return None


def _cached_image_bed_url_or_none(engine: Any, url: Any) -> Optional[str]:
    text = str(url or "").strip()
    if not text:
        return None
    if image_cdn.is_image_bed_url(text):
        return text
    if engine is None:
        return None
    try:
        cached = image_cdn.cached_display_image_bed_url(engine, text)
    except Exception:
        return None
    cached_text = str(cached or "").strip()
    return cached_text if image_cdn.is_image_bed_url(cached_text) else None


def _image_bed_urls_from_sources(
    engine: Any,
    values: list[Any],
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
    exclude: Optional[set[str]] = None,
) -> list[str]:
    urls: list[str] = []
    for value in values:
        for source_url in _source_image_urls_from_value(value):
            bed_url = _image_bed_url_or_none(
                engine,
                source_url,
                sku=sku,
                image_kind=image_kind,
            )
            if bed_url:
                urls.append(bed_url)
    return _unique_image_urls(urls, exclude=exclude)


def _primary_supplier_from_quote(
    supplier_quote: Any, fallback_name: Any = ""
) -> tuple[Optional[dict], list]:
    """从 productList.supplier_quote 解析主供应商,失败时用 supplier_name 兜底。"""
    quotes_list = _parse_json_field(supplier_quote)
    if isinstance(quotes_list, dict):
        for key in ("data", "items", "list", "records", "supplier_quotes", "supplierQuotes"):
            nested = quotes_list.get(key)
            if isinstance(nested, list):
                quotes_list = nested
                break
        else:
            quotes_list = [quotes_list]
    if not isinstance(quotes_list, list):
        quotes_list = []
    quotes_list = [q for q in quotes_list if isinstance(q, dict)]

    primary_supplier = None
    if quotes_list:
        primary = next(
            (
                q
                for q in quotes_list
                if str(q.get("is_primary") or q.get("isPrimary") or q.get("primary") or "").lower()
                in {"1", "true", "yes"}
            ),
            quotes_list[0],
        )
        quote_items = primary.get("quotes") or primary.get("quoteList") or [{}]
        if isinstance(quote_items, dict):
            quote_items = [quote_items]
        quote = quote_items[0] if quote_items and isinstance(quote_items[0], dict) else {}
        step_items = quote.get("step_prices") or quote.get("stepPrices") or [{}]
        if isinstance(step_items, dict):
            step_items = [step_items]
        first_step = step_items[0] if step_items and isinstance(step_items[0], dict) else {}
        product_urls: list[Any] = []
        for key in (
            "supplier_product_url",
            "supplierProductUrl",
            "supplier_product_urls",
            "supplierProductUrls",
            "product_url",
            "productUrl",
            "productUrls",
            "offer_url",
            "offerUrl",
            "detail_url",
            "detailUrl",
            "url",
            "link",
            "links",
        ):
            raw_urls = primary.get(key)
            if isinstance(raw_urls, list):
                product_urls.extend(raw_urls)
            elif raw_urls:
                product_urls.append(raw_urls)
        primary_supplier = {
            "supplierName": (
                primary.get("supplier_name")
                or primary.get("supplierName")
                or primary.get("company_name")
                or primary.get("companyName")
                or primary.get("name")
                or str(fallback_name or "").strip()
            ),
            "supplierCode": primary.get("supplier_code") or primary.get("supplierCode") or "",
            "supplierId": primary.get("supplier_id") or primary.get("supplierId"),
            "currency": quote.get("currency") or "CNY",
            "currencyIcon": primary.get("cg_currency_icon") or quote.get("currency_icon") or "",
            "price": _to_num(first_step.get("price") or first_step.get("priceValue")),
            "priceWithTax": _to_num(
                first_step.get("price_with_tax")
                or first_step.get("priceWithTax")
                or first_step.get("taxPrice")
            ),
            "moq": _to_num(
                first_step.get("moq")
                or first_step.get("beginAmount")
                or first_step.get("beginQuantity")
            ),
            "cgPrice": _to_num(primary.get("cg_price")),
            "deliveryDays": _to_num(
                primary.get("quote_cg_delivery")
                or primary.get("quoteCgDelivery")
                or primary.get("deliveryDays")
            ),
            "productUrls": [_clean_http_url(url) for url in product_urls if _clean_http_url(url)],
            "remark": (
                primary.get("remark")
                or primary.get("quote_remark")
                or primary.get("quoteRemark")
                or primary.get("purchase_remark")
                or primary.get("purchaseRemark")
                or primary.get("note")
                or ""
            ),
        }
    elif str(fallback_name or "").strip():
        primary_supplier = {
            "supplierName": str(fallback_name).strip(),
            "supplierCode": "",
            "supplierId": None,
            "currency": "CNY",
            "currencyIcon": "",
            "price": None,
            "priceWithTax": None,
            "moq": None,
            "cgPrice": None,
            "deliveryDays": None,
            "productUrls": [],
            "remark": "",
        }
    return primary_supplier, quotes_list


def _clean_http_url(v: Any) -> Optional[str]:
    s = str(v or "").strip()
    if not s:
        return None
    if s.lower().startswith(("http://", "https://")):
        return s
    if re.match(r"^(detail\.1688\.com|itemcdn\.tmall\.com|cbu\d*\.alicdn\.com|www\.amazon\.|amazon\.)", s, flags=re.I):
        return f"https://{s}"
    return None


def _unique_labeled_links(items: list[dict]) -> list[dict]:
    out = []
    seen = set()
    for item in items:
        url = _clean_http_url(item.get("url"))
        if not url or url in seen:
            continue
        seen.add(url)
        out.append({"label": str(item.get("label") or "链接"), "url": url})
    return out


def _ts_to_iso(v: Any) -> Optional[str]:
    """秒/毫秒时间戳或 datetime → ISO 字符串"""
    if v is None or v == "":
        return None
    if hasattr(v, "isoformat"):
        try:
            return v.isoformat()
        except Exception:
            return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    
    if n > 10**12:
        n = n / 1000
    from datetime import datetime, timezone
    try:
        return datetime.fromtimestamp(n, tz=timezone.utc).isoformat()
    except Exception:
        return None


def _ts_to_local_iso(v: Any) -> Optional[str]:
    """秒/毫秒时间戳或 datetime → 本地时区 ISO 字符串。

    与 _ts_to_iso 的区别:整数时间戳按**本地时区**展开(_ts_to_iso 走 UTC)。
    用于「创建时间」按本地日历日过滤 —— 领星 create_time 是 unix 秒,走 UTC 会在
    临近零点差一天,与前端「今天(本地)」对不上;assigned_at 本身是本地 DATETIME 不受影响。
    """
    if v is None or v == "":
        return None
    if hasattr(v, "isoformat"):
        try:
            return v.isoformat()
        except Exception:
            return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    if n > 10**12:
        n = n / 1000
    from datetime import datetime
    try:
        return datetime.fromtimestamp(n).isoformat()  
    except Exception:
        return None


def _artwork_date_in_range(value: Any, lo: str, hi: str) -> bool:
    """value(ISO/datetime 字符串)的日历日是否落在 [lo, hi] 闭区间(YYYY-MM-DD,本地日)。"""
    if not value:
        return False
    day = str(value)[:10]
    if len(day) < 10:
        return False
    return lo <= day <= hi


def _public_combo_child_product(row_mysql: dict) -> dict:
    """Minimal public shape for a productList combo child row."""
    r = row_mysql or {}
    primary_supplier, quotes_list = _primary_supplier_from_quote(
        r.get("supplier_quote"), r.get("supplier_name")
    )
    purchase_cost = _to_num(r.get("cg_price"))
    if (purchase_cost is None or purchase_cost <= 0) and primary_supplier:
        purchase_cost = _to_num(primary_supplier.get("priceWithTax"))
    combo_child_skus = q.parse_combo_sku_list(r.get("sku_list"))
    return {
        "sku": r.get("sku"),
        "skuIdentifier": r.get("sku_identifier"),
        "productName": r.get("product_name"),
        
        "imageUrl": (
            r.get("master_image_url") if _is_display_image_url(r.get("master_image_url"))
            else (r.get("pic_url") if _is_display_image_url(r.get("pic_url")) else None)
        ),
        
        
        
        
        "imageVersion": (
            str(r.get("master_updated_at") or "") or None
        ),
        "spu": r.get("spu"),
        "categoryName": r.get("category_name"),
        "brandName": r.get("brand_name"),
        "purchaseCost": purchase_cost,
        "supplierName": (primary_supplier or {}).get("supplierName") or r.get("supplier_name") or "",
        "supplierOption": (primary_supplier or {}).get("remark") or "",
        "primarySupplier": primary_supplier,
        "supplierQuotes": quotes_list if isinstance(quotes_list, list) else [],
        "developer": r.get("product_developer"),
        "purchaser": r.get("cg_opt_username"),
        "dimensions": {
            "lengthCm": _to_num(r.get("cg_package_length")),
            "widthCm": _to_num(r.get("cg_package_width")),
            "heightCm": _to_num(r.get("cg_package_height")),
            "grossWeightG": _to_num(r.get("cg_product_gross_weight")),
        },
        "isCombo": int(r.get("is_combo") or 0) == 1,
        "skuList": r.get("sku_list"),
        "comboChildSkus": combo_child_skus,
        "comboChildCount": len(combo_child_skus),
        "comboChildren": [],
    }


def _public_mysql_product(row_mysql: dict) -> Optional[dict]:
    """See the collaboration README for environment and data scope."""
    if not row_mysql:
        return None
    r = row_mysql
    
    primary_supplier, quotes_list = _primary_supplier_from_quote(
        r.get("supplier_quote"), r.get("supplier_name")
    )
    purchase_cost = _to_num(r.get("cg_price"))
    if (purchase_cost is None or purchase_cost <= 0) and primary_supplier:
        purchase_cost = _to_num(primary_supplier.get("priceWithTax"))
    combo_child_skus = q.parse_combo_sku_list(r.get("sku_list") or r.get("combo_child_skus"))
    combo_children_raw = r.get("combo_children") if isinstance(r.get("combo_children"), list) else []
    combo_children = [
        _public_combo_child_product(child)
        for child in combo_children_raw
        if isinstance(child, dict)
    ]
    return {
        "id": r.get("id"),
        "sku": r.get("sku"),
        "skuIdentifier": r.get("sku_identifier"),
        "productName": r.get("product_name"),
        "imageUrl": r.get("pic_url"),
        "spu": r.get("spu"),
        "categoryName": r.get("category_name"),
        "brandName": r.get("brand_name"),
        "purchaseCost": purchase_cost,
        "purchaseRemark": r.get("purchase_remark") or "",
        "openStatus": r.get("open_status"),
        "status": r.get("status"),
        "statusText": r.get("status_text"),
        "developer": r.get("product_developer"),
        "purchaser": r.get("cg_opt_username"),
        "dimensions": {
            "lengthCm": _to_num(r.get("cg_package_length")),
            "widthCm": _to_num(r.get("cg_package_width")),
            "heightCm": _to_num(r.get("cg_package_height")),
            "grossWeightG": _to_num(r.get("cg_product_gross_weight")),
        },
        "createdAt": _ts_to_iso(r.get("create_time")),
        "updatedAt": _ts_to_iso(r.get("update_time")),
        "purchaseDelivery": _to_num(r.get("cg_delivery")),
        "transportCost": _to_num(r.get("cg_transport_costs")),
        "developerUid": r.get("product_developer_uid") or "",
        "purchaserUid": r.get("cg_opt_uid") or "",
        "isCombo": int(r.get("is_combo") or 0) == 1,
        "skuList": r.get("sku_list"),
        "comboChildSkus": combo_child_skus,
        "comboChildCount": len(combo_child_skus),
        "comboChildren": combo_children,
        "openStatusText": "启用" if int(r.get("open_status") or 0) == 1 else "停用",
        "primarySupplier": primary_supplier,
        
        "supplierName": (primary_supplier or {}).get("supplierName") or r.get("supplier_name") or "",
        "supplierPrice": (primary_supplier or {}).get("priceWithTax") if primary_supplier else None,
        "supplierCurrencyIcon": (primary_supplier or {}).get("currencyIcon") or "",
        "supplierOption": (primary_supplier or {}).get("remark") or "",
        "supplierRemark": (primary_supplier or {}).get("remark") or "",
        "supplierQuotes": quotes_list if isinstance(quotes_list, list) else [],
        "globalTags": _parse_json_field(r.get("global_tags")) or [],
        "customFields": _parse_json_field(r.get("custom_fields")),
        "attribute": _parse_json_field(r.get("attribute")),
    }


def _parse_listing_copy_safe(text: Any) -> Optional[Dict[str, Any]]:
    """parse_listing_copy 的安全包装(import 错误返 None)"""
    try:
        from listing.services.listing_copy_parser import parse_listing_copy as _p
        return _p(text)
    except Exception:
        return None


def _empty_parsed_listing_copy(raw: str = "") -> Dict[str, Any]:
    return {
        "isStructured": False,
        "seoTitle": "",
        "highlights": "",
        "bullets": [],
        "longDescription": "",
        "packageIncludes": [],
        "warmTips": [],
        "keySellingPoints": [],
        "usageScenarios": [],
        "metaDescription": "",
        "seoKeywords": "",
        "searchTerms": "",
        "preamble": "",
        "sections": {},
        "unknownSections": [],
        "raw": raw,
    }


def _merge_parsed_listing_copy(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    """把多个文案候选的结构化结果合并,避免只有 searchTerms 的字段抢先命中。"""
    base["isStructured"] = bool(base.get("isStructured") or extra.get("isStructured"))
    for key in ("seoTitle", "highlights", "longDescription", "metaDescription", "seoKeywords", "searchTerms", "preamble"):
        if not base.get(key) and extra.get(key):
            base[key] = extra[key]
    for key in ("bullets", "packageIncludes", "warmTips", "keySellingPoints", "usageScenarios"):
        if not base.get(key) and extra.get(key):
            base[key] = extra[key]
    if isinstance(extra.get("sections"), dict):
        base.setdefault("sections", {}).update(extra["sections"])
    if extra.get("unknownSections"):
        base.setdefault("unknownSections", []).extend(extra["unknownSections"])
    return base


def _feishu_field_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return "".join(_feishu_field_text(item) for item in value).strip()
    if isinstance(value, dict):
        if isinstance(value.get("value"), list):
            return _feishu_field_text(value["value"])
        return _feishu_field_text(value.get("text") or value.get("name") or value.get("value"))
    return str(value).strip()


def _first_raw_field_text(raw_fields: dict, names: List[str]) -> str:
    if not isinstance(raw_fields, dict):
        return ""
    for name in names:
        value = _feishu_field_text(raw_fields.get(name))
        if value:
            return value
    return ""


def _copy_source_with_raw_fields(feishu: dict, raw_fields: dict) -> dict:
    """英文列为空时,回退读 raw_fields 里的飞书原始字段。"""
    source = dict(feishu or {})
    fallbacks = {
        "googleCopy": ["谷歌生成文案", "Google Copy", "google_copy"],
        "safeCopy": ["文案(修正安全版)", "文案（修正安全版）"],
        "finalTitle": ["最终标题", "SEO Title", "Title", "TITLE"],
        "finalBullets": ["最终五点", "Bullet Points", "Bullets", "BULLETS"],
        "finalDescription": ["最终产品描述", "Long Description", "Description", "DESCRIPTION"],
        "finalKeywords": ["最终搜索关键词", "SEO Keyword List", "Keywords"],
        "searchTerms": ["Search Terms", "后端关键词", "SEARCH_TERMS"],
        "itemHighlights": ["商品亮点", "Highlights", "HIGHLIGHTS", "Item Highlights", "item_highlights"],
    }
    for key, raw_names in fallbacks.items():
        if not str(source.get(key) or "").strip():
            source[key] = _first_raw_field_text(raw_fields, raw_names)
    return source


def _plain_copy_lines(value: Any) -> List[str]:
    parsed = _parse_json_field(value)
    if isinstance(parsed, list):
        raw_lines = [str(x or "").strip() for x in parsed]
    else:
        raw_lines = [ln.strip() for ln in re.split(r"\r?\n+", str(value or ""))]
    lines: List[str] = []
    for ln in raw_lines:
        if not ln:
            continue
        cleaned = re.sub(r"^\s*(?:\d+[.、)）]|[-*•·●○◆■★☆※♦]+)\s*", "", ln).strip()
        if cleaned:
            lines.append(cleaned)
    return lines


def _has_primary_parsed_copy(parsed: Optional[Dict[str, Any]]) -> bool:
    if not parsed:
        return False
    return bool(
        parsed.get("seoTitle")
        or parsed.get("highlights")
        or parsed.get("bullets")
        or parsed.get("longDescription")
        or parsed.get("metaDescription")
        or parsed.get("seoKeywords")
    )


def _fill_parsed_copy_from_feishu(parsed: Dict[str, Any], feishu: dict) -> Dict[str, Any]:
    """有效最终字段优先于历史整稿;空白仍回落到已解析内容。"""
    for key, field in (
        ("seoTitle", "finalTitle"), ("highlights", "itemHighlights"),
        ("bullets", "finalBullets"), ("longDescription", "finalDescription"),
        ("seoKeywords", "finalKeywords"), ("searchTerms", "searchTerms"),
    ):
        value = str(feishu.get(field) or "").strip()
        if not value:
            continue
        
        structured = _parse_listing_copy_safe(value) if field in ("finalBullets", "finalDescription") else None
        if structured and structured.get("isStructured"):
            value = structured.get(key)
        elif key == "bullets":
            value = _plain_copy_lines(feishu[field])[:10]
        if value:
            parsed[key] = value
    return parsed


def _build_parsed_copy_from_feishu(feishu: dict, raw_fields: dict) -> Optional[Dict[str, Any]]:
    """从飞书完整文案字段构造 parsedCopy。

    兼容两种真实形态:
    1. google/safe copy 是 [TITLE_START]... 标记块;
    2. 标题/五点/描述已被同步到 final_* 独立列。
    """
    source = _copy_source_with_raw_fields(feishu, raw_fields)
    parsed_copy = None
    for fld in ("safeCopy", "googleCopy", "finalDescription", "finalBullets"):
        parsed = _parse_listing_copy_safe(source.get(fld))
        if parsed and parsed.get("isStructured"):
            parsed_copy = (
                _merge_parsed_listing_copy(parsed_copy, parsed)
                if parsed_copy
                else parsed
            )

    if parsed_copy is None:
        raw = "\n\n".join(
            str(source.get(fld) or "").strip()
            for fld in ("finalTitle", "finalBullets", "finalDescription", "finalKeywords", "searchTerms")
            if source.get(fld)
        )
        parsed_copy = _empty_parsed_listing_copy(raw)

    parsed_copy = _fill_parsed_copy_from_feishu(parsed_copy, source)
    if not _has_primary_parsed_copy(parsed_copy):
        return None
    parsed_copy["isStructured"] = True
    return parsed_copy


def _public_feishu_data(row_fs: dict) -> Optional[dict]:
    """See the collaboration README for environment and data scope."""
    if not row_fs:
        return None
    r = row_fs
    return {
        "id": r.get("id"),
        "recordId": r.get("record_id"),
        "sku": r.get("sku"),
        "developer": r.get("developer"),
        "designer": r.get("designer"),
        "productName": r.get("product_name"),
        "mainImages": _parse_json_field(r.get("main_images")) or [],
        "contentImages": _parse_json_field(r.get("content_images")) or [],
        "imageLink": r.get("image_link"),
        "imageStatus": r.get("image_status"),
        "imageUploadedAt": _ts_to_iso(r.get("image_uploaded_at")),
        "purchaseCost": _to_num(r.get("purchase_cost")),
        "purchaseRemark": r.get("purchase_remark"),
        "purchaseNotes": (
            str(
                r.get("purchase_notes")
                or r.get("purchase_remark")
                or ""
            ).strip()
            or None
        ),
        "supplierName": r.get("supplier_name"),
        "unitPrice": _to_num(r.get("unit_price")),
        "unitPriceWithTax": _to_num(r.get("unit_price_with_tax")),
        "suggestedPrice": _to_num(r.get("suggested_price")),
        "purchaseUrl": r.get("purchase_url"),
        "supplierUrl1": r.get("supplier_url1"),
        "amazonRef1": r.get("amazon_ref1"),
        "amazonRef2": r.get("amazon_ref2"),
        "amazonRef3": r.get("amazon_ref3"),
        "formula": r.get("formula"),
        "competitorTitle": r.get("competitor_title"),
        "competitorBullets": r.get("competitor_bullets"),
        "competitorDescription": r.get("competitor_description"),
        "competitorAsin": r.get("competitor_asin"),
        "competitorCategory": r.get("competitor_category"),
        "copyStatus": r.get("copy_status"),
        "googleCopy": r.get("google_copy"),
        "aiTitle": r.get("ai_title"),
        "safeCopy": r.get("safe_copy"),
        "itemHighlights": r.get("item_highlights"),
        "finalTitle": r.get("final_title"),
        "finalBullets": r.get("final_bullets"),
        "finalDescription": r.get("final_description"),
        "finalKeywords": r.get("final_keywords"),
        "uploadStoreStatus": r.get("upload_store_status"),
        "asin": r.get("asin"),
        "uploadShop": r.get("upload_shop"),
        "searchKeywords": r.get("search_keywords"),
        "searchTerms": r.get("search_terms"),
        "keywordScreenshot": _parse_json_field(r.get("keyword_screenshot")) or [],
        "keywordScreenshot2": _parse_json_field(r.get("keyword_screenshot2")) or [],
        "keywordSimilarity": r.get("keyword_similarity"),
        "keywordSimilarity2": r.get("keyword_similarity2"),
        "skuText": r.get("sku"),  
        
        
        "artworkRequired": _artwork_required_for_public(r.get("artwork_required")),
        "artworkRequiredStatus": _artwork_required_status_for_public(r.get("artwork_required")),
        "artworkRequiredSets": q.sets_num(r.get("artwork_required_sets")),
        "artworkWorkload": public_workload(r.get("artwork_source_json"), r.get("artwork_required_sets")),
        "artworkRequiredUpdatedAt": _ts_to_iso(r.get("artwork_required_updated_at")),
        "imageCompletedSets": float(r.get("image_completed_sets") or 0),
        "artworkImageSets": q.sets_num(r.get("artwork_required_sets")),
        "artworkReturned": bool(int(r.get("artwork_returned") or 0)),
        "artworkReturnedAt": _ts_to_iso(r.get("artwork_returned_at")),
        "artworkReturnedBy": r.get("artwork_returned_by"),
        "artworkReturnDetail": _parse_json_field(r.get("artwork_return_detail")) or {},
        "syncedAt": _ts_to_iso(r.get("synced_at")),
        "dbUpdatedAt": _ts_to_iso(r.get("updated_at")),
    }


def _artwork_required_for_public(value: Any) -> Optional[int]:
    """单纯转发 normalize 出 1/0/None,给前端 publicFeishuData 用。"""
    from listing.services.artwork_dashboard import normalize_artwork_required_value
    return normalize_artwork_required_value(value)


def _artwork_required_status_for_public(value: Any) -> str:
    from listing.services.artwork_dashboard import artwork_required_status
    return artwork_required_status(value)


def _detail_row_to_out(sku: str, row: dict, engine: Any = None) -> ProductDetailOut:
    """See the collaboration README for environment and data scope."""
    base_raw: dict = {}
    feishu_raw: dict = {}
    for k, v in row.items():
        if k.startswith("mysql_"):
            base_raw[k[6:]] = v
        elif k.startswith("fs_"):
            feishu_raw[k[3:]] = v

    mysql_found = any(v is not None for v in base_raw.values())
    feishu_found = any(v is not None for v in feishu_raw.values())
    feishu_raw["artwork_source_json"] = row.get("artwork_source_json")

    mysql_public = _public_mysql_product(base_raw) if mysql_found else None
    feishu_public = _public_feishu_data(feishu_raw) if feishu_found else None

    
    parsed_copy = None
    raw_fields = _sanitize_public_raw_fields(_parse_json_field(feishu_raw.get("raw_fields")) or {})
    if feishu_public:
        parsed_copy = _build_parsed_copy_from_feishu(feishu_public, raw_fields)

    
    
    
    
    
    
    product_images: list[str] = []
    artwork_images: list[str] = []
    
    
    
    
    
    
    
    
    op_main = q.fetch_operator_main_image(engine, sku) if engine is not None else None
    lingxing_pic = base_raw.get("lingxing_pic")
    if op_main and _is_display_image_url(op_main):
        product_images.append(op_main)
    elif lingxing_pic and _is_display_image_url(lingxing_pic):
        product_images.append(lingxing_pic)
    else:
        
        
        
        
        xbot_main = q.fetch_xbot_upload_main_image(engine, sku) if engine is not None else None
        if xbot_main and _is_display_image_url(xbot_main):
            product_images.append(xbot_main)
    if mysql_public and mysql_public.get("imageUrl"):
        
        mysql_public["imageUrl"] = mysql_public.get("imageUrl") if _is_display_image_url(mysql_public.get("imageUrl")) else None
    if feishu_public:
        feishu_main_images = _unique_image_urls(
            _image_urls_from_value(feishu_raw.get("main_images"))
            or _image_urls_from_value(feishu_public.get("mainImages"))
        )
        
        feishu_public["imageLink"] = feishu_public.get("imageLink") if _is_display_image_url(feishu_public.get("imageLink")) else None
        feishu_public["mainImages"] = feishu_main_images

        
        
        
        bed_urls = _image_urls_from_value(feishu_raw.get("content_images_bed"))
        content_urls = _image_urls_from_value(feishu_public.get("contentImages"))
        artwork_images.extend(bed_urls or content_urls)
        feishu_public["contentImages"] = _unique_image_urls(artwork_images)
    product_images = _unique_image_urls(product_images)
    
    
    
    
    if engine is not None:
        try:
            _authoritative_artwork = q.fetch_artwork_image_urls(engine, sku)
            if _authoritative_artwork:
                artwork_images = [*_authoritative_artwork, *artwork_images]
        except Exception as e:
            print(f"[product-detail] 权威美工图读取失败(退回镜像字段): {e}")
    artwork_images = _unique_image_urls(artwork_images)
    images = _unique_image_urls([*product_images, *artwork_images])

    
    material_mismatch = q.product_names_mismatch(
        base_raw.get("fs_product_name"), base_raw.get("product_name"))
    return ProductDetailOut(
        sku=sku,
        materialMismatch=material_mismatch,
        sources={
            "sourcing": {
                "found": bool(row.get("sourcing_materials_json")),
                "data": _sanitize_public_raw_fields(_parse_json_field(row.get("sourcing_materials_json")) or {}),
            },
            "mysql": {
                "found": mysql_found,
                "data": mysql_public,
            },
            "feishu": {
                "configured": True,
                "found": feishu_found,
                "recordId": feishu_raw.get("record_id"),
                "data": feishu_public,
                "parsedCopy": parsed_copy,
                "rawFields": raw_fields,
            },
        },
        images=images,
        productImages=product_images,
        artworkImages=artwork_images,
        qcImageUrls=product_qc_image_urls(sku, row),
    )


@router.post("/product-detail-batch", response_model=ProductDetailBatchOut)
def get_product_details_batch(
    body: ProductDetailBatchIn,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    
    seen: set[str] = set()
    skus: list[str] = []
    for raw in body.skus or []:
        if not raw:
            continue
        s = str(raw).strip()
        if s and s not in seen:
            seen.add(s)
            skus.append(s)
            if len(skus) >= _BATCH_DETAIL_MAX:
                break

    if not skus:
        return ProductDetailBatchOut(items={}, missing=[])

    engine = get_db_engine()
    rows = q.fetch_product_details_batch(engine, skus)

    
    
    if not _has_full_product_read_scope(current_user):
        allowed = set(product_developer_scope_names(current_user, db))
        prefixes = legacy_product_prefixes_for_user(current_user, db)
        rows = {
            sku: row for sku, row in rows.items()
            if (allowed & q.product_developer_owner_names(row))
            or matches_legacy_product_prefix(row["sku"], prefixes)
            or can_use_granted_product(current_user, row["sku"])
        }

    items = {sku: _detail_row_to_out(sku, row, engine) for sku, row in rows.items()}
    from listing.services.local_image_display import register_page
    register_page(engine, items)
    missing = [s for s in skus if s not in items]
    return ProductDetailBatchOut(items=items, missing=missing)


@router.get("/developers", response_model=NamesOut)
def list_developers(
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    if _has_full_product_read_scope(current_user):
        return NamesOut(items=q.fetch_developers(get_db_engine()))
    
    return NamesOut(items=product_developer_scope_names(current_user, db))


@router.get("/artwork-assign-scope")
def get_artwork_assign_scope(
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """当前用户在美工工作台的**派单能力**(只读)。

    精铺组长不进入分配台;精铺作图需求交由美工负责人手动派给精铺在职美工。

    canAssignTeam / scopeNames 两个字段**保留**但恒为 False / []:
    浏览器里没刷新的老版本前端读到 false 会退回美工视角,不会炸。

    返回:
    - canAssignAll: admin / 美工负责人 / 生效期内派单代理 → 分配台看全量待分配
    - canAssignTeam: 恒 False(见上)
    - scopeNames: 恒 []
    """
    if _can_dispatch_all(current_user):
        
        
        
        acting = _dispatch_acting_as(current_user)
        out = {"canAssignAll": True, "canAssignTeam": False, "scopeNames": [],
               "actingAs": acting}
        if acting == "deputy":
            out["deputyNotice"] = "你正以**派单代理**身份操作,权限仅限派单"
        return out
    
    if (current_user.full_name or "").strip() in set(_resolve_artwork_designer_names(db)):
        return {"canAssignAll": False, "canAssignTeam": False,
                "scopeNames": [], "actingAs": "designer"}
    return {"canAssignAll": False, "canAssignTeam": False,
            "scopeNames": [], "actingAs": "none"}


@router.get("/artwork-designers", response_model=ArtworkDesignerNamesOut)
def list_artwork_designers(
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    LEADER_NAME = _ARTWORK_LEADER_NAME
    
    
    
    try:
        jp_names = set(auto_assign.jp_artwork_designer_names(db))
    except Exception as exc:
        raise HTTPException(503, "暂时无法读取在职美工名单，请稍后重试") from exc
    roster = list(dict.fromkeys([
        *_resolve_artwork_designer_names(db),
        *sorted(jp_names),
    ]))
    active_names = set(roster)
    order_map = {name: idx for idx, name in enumerate(roster)}
    additional_manager = _is_additional_artwork_manager(current_user)
    manager_identity = f"__artwork_manager__:{current_user.id}" if additional_manager else LEADER_NAME

    def response(items):
        from listing.services.artwork_manager_access import is_reviewer
        scope_roster = [{"name": n, "businessLine": "jingpu" if n in jp_names else "puhuo"}
                        for n in roster]
        allowed_lines = _artwork_allowed_business_lines(current_user, db, scope_roster)
        if not _has_artwork_manager_scope(current_user):
            items = [item for item in items
                     if ("jingpu" if item.name in jp_names else "puhuo") in allowed_lines]
        return ArtworkDesignerNamesOut(
            items=items,
            allowedBusinessLines=allowed_lines,
            designerBusinessLines={item.name: "jingpu" if item.name in jp_names else "puhuo"
                                   for item in items},
            defaultBusinessLine="jingpu" if (current_user.full_name or "").strip() in jp_names else "puhuo",
            defaultIdentity=manager_identity if additional_manager else None,
            dispatchLeaderName=LEADER_NAME,
            canManageSets=_has_artwork_manager_scope(current_user),
            canReviewArtwork=is_reviewer(db, current_user.id),
        )

    if is_admin(current_user) or additional_manager:
        rows = q.fetch_artwork_designers_with_count(get_db_engine())
        count_lookup = {
            r["name"]: int(r.get("count") or 0)
            for r in rows
            if r.get("name") in active_names
        }
        filtered = [
            {
                "name": name,
                "displayName": ad.artwork_designer_display_name(name),
                "count": count_lookup.get(name, 0),
            }
            for name in roster
        ]
        filtered.sort(key=lambda r: order_map.get(r["name"], 999))
        
        if not any(r["name"] == manager_identity for r in filtered):
            display_name = current_user.full_name if additional_manager else LEADER_NAME
            filtered.insert(0, {"name": manager_identity, "displayName": display_name, "count": 0, "role": "leader"})
        return response([ArtworkDesignerNameItem(**r) for r in filtered])

    name = (current_user.full_name or "").strip()
    if not name:
        return response([])
    
    
    member_names = get_member_full_names_under_user_as_head(current_user, db)
    is_leader = name == LEADER_NAME
    if is_leader or len(member_names) > 1:
        rows = q.fetch_artwork_designers_with_count(get_db_engine())
        count_lookup = {r["name"]: int(r.get("count") or 0) for r in rows}
        items = []
        if is_leader:
            
            items.append(ArtworkDesignerNameItem(name=name, displayName=name, count=0, role="leader"))
        for n in member_names:
            if is_leader and n == name:
                continue  
            if n not in active_names:
                continue
            items.append(ArtworkDesignerNameItem(
                name=n,
                displayName=ad.artwork_designer_display_name(n),
                count=count_lookup.get(n, 0),
            ))
        return response(items)
    if name not in active_names:
        return response([])
    
    rows = q.fetch_artwork_designers_with_count(get_db_engine())
    self_row = next((r for r in rows if r["name"] == name), None)
    count = self_row["count"] if self_row else 0
    return response([ArtworkDesignerNameItem(name=name, displayName=ad.artwork_designer_display_name(name), count=count)])


@router.get("/listing-source", response_model=ListingDraftOut)
def get_listing_source(
    sku: str = Query(..., min_length=1),
    shopId: int = Query(..., ge=1),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    engine = get_db_engine()
    scope = _user_store_scope(current_user, db)

    
    shop_row = q.fetch_shop_by_id(engine, shopId, scope)
    if not shop_row:
        raise HTTPException(404, f"店铺 id={shopId} 不存在或你没有权限查看")

    
    detail = q.fetch_product_detail(engine, sku)
    if not detail:
        raise HTTPException(404, f"SKU '{sku}' 不在 productList")
    if not _has_full_product_scope(current_user):
        allowed = set(product_developer_scope_names(current_user, db))
        if (not (allowed & q.product_developer_owner_names(detail)) and not can_use_legacy_product(current_user, db, sku)
                and not can_use_granted_product(current_user, sku)):
            raise HTTPException(403, f"无权使用 SKU '{sku}' 生成 Listing")

    
    product: dict = {}
    feishu: dict = {}
    for k, v in detail.items():
        if k.startswith("mysql_"):
            product[k[6:]] = v
        elif k.startswith("fs_"):
            feishu[k[3:]] = v

    product["pic_url"] = product.get("pic_url") if _is_display_image_url(product.get("pic_url")) else None
    feishu["image_link"] = feishu.get("image_link") if _is_display_image_url(feishu.get("image_link")) else None
    feishu_main_images = _unique_image_urls(_image_urls_from_value(feishu.get("main_images")))
    feishu["main_images"] = json.dumps(feishu_main_images, ensure_ascii=False)
    feishu_content_images = _unique_image_urls(
        _image_urls_from_value(feishu.get("content_images_bed"))
        or _image_urls_from_value(feishu.get("content_images"))
    )
    feishu["content_images"] = json.dumps(feishu_content_images, ensure_ascii=False)
    feishu["content_images_bed"] = json.dumps(feishu_content_images, ensure_ascii=False)

    default_pt = (config.get("listing") or {}).get("default_product_type") or "PRODUCT"
    draft = build_listing_draft(
        shop=shop_row, product=product, feishu=feishu, default_product_type=default_pt
    )
    return ListingDraftOut(**draft)


@router.post("/listing-payload", response_model=PayloadOut)
def post_payload(body: PayloadIn, _: User = Depends(_menu_dep)):
    """See the collaboration README for environment and data scope."""
    
    if isinstance(body, dict):
        draft = body
    else:
        draft = body.model_dump(exclude_unset=False)
    payload = build_payload_from_draft(draft)
    return PayloadOut(payload=payload)




def _sanitize_sp_api_error_message(message: Any) -> str:
    text = str(message or "").strip()
    if not text:
        return "SP-API 调用失败"
    text = re.sub(r"https://[^\s'\")]+", "[已隐藏的外部资源链接]", text)
    text = re.sub(r"X-Amz-[A-Za-z0-9_-]+=[^\s&'\")]+", "X-Amz-***", text, flags=re.I)
    text = re.sub(r"Credential=[^,\s)]+", "Credential=***", text, flags=re.I)
    text = re.sub(r"Signature=[0-9a-f]+", "Signature=***", text, flags=re.I)
    return text[:500]


_DB_TROUBLE_HINT = (
    "数据库连接超时 —— 这一步**还没发给亚马逊**,不是 listing 本身有问题。"
    "等十几秒重试一次通常就好;连着几次都这样再报技术。"
)


def _is_db_trouble(e: Exception) -> bool:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.exc import OperationalError as _SAOperationalError

    if isinstance(e, DBAPIError) and getattr(e, "connection_invalidated", False):
        return True
    if isinstance(e, _SAOperationalError):
        return True
    
    
    args = getattr(e, "args", ()) or ()
    return bool(args) and isinstance(args[0], int) and args[0] in {2003, 2006, 2013, 1040, 1205, 1213}


def _spa_error_to_http(e: Exception) -> HTTPException:
    """SpApiError → 合适的 HTTP 状态码透传给前端。"""
    detail = _sanitize_sp_api_error_message(e)
    if isinstance(e, spa.SpApiError):
        return HTTPException(e.status_code or 502, detail=detail)
    if _is_db_trouble(e):
        
        return HTTPException(503, detail=f"{_DB_TROUBLE_HINT}(原始信息:{detail})")
    return HTTPException(502, detail=f"SP-API 调用失败: {detail}")


def _sp_api_error_result(e: Exception) -> Dict[str, Any]:
    """Convert a direct SP-API HTTP error into our normal validation shape."""
    detail = _sanitize_sp_api_error_message(e)
    raw_details = getattr(e, "details", None)
    raw_errors = raw_details.get("errors") if isinstance(raw_details, dict) else None
    issues: List[Dict[str, Any]] = []
    if isinstance(raw_errors, list):
        for err in raw_errors:
            if not isinstance(err, dict):
                continue
            issues.append({
                "severity": "ERROR",
                "code": err.get("code") or "SP_API_ERROR",
                "message": _sanitize_sp_api_error_message(err.get("message") or detail),
                "details": _sanitize_sp_api_error_message(err.get("details") or ""),
                "attributeNames": err.get("attributeNames") or [],
            })
    if not issues:
        
        
        db_trouble = _is_db_trouble(e)
        issues.append({
            "severity": "ERROR",
            "code": "DB_CONNECTION_ERROR" if db_trouble else "SP_API_ERROR",
            "message": f"{_DB_TROUBLE_HINT}(原始信息:{detail})" if db_trouble else detail,
            "attributeNames": [],
        })
    for issue in issues:
        if "Invalid SSL Certificate on Server" in str(issue.get("message") or ""):
            issue["message"] += "（Amazon 抓取图片时未通过 SSL 校验，不等于证书已过期。）"
    return {
        "status": "INVALID",
        "issues": issues,
        "ok": False,
        "raw": raw_details if isinstance(raw_details, dict) else None,
    }


def _plain_product_description_text(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if not text:
        return text
    text = re.sub(r"^\s*```(?:html)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```\s*$", "", text)
    text = re.sub(r"<\s*br\s*/?\s*>", "\n", text, flags=re.I)
    text = re.sub(r"<\s*/\s*p\s*>", "\n\n", text, flags=re.I)
    text = re.sub(r"<\s*li[^>]*>", "\n- ", text, flags=re.I)
    text = re.sub(r"<\s*/\s*li\s*>", "\n", text, flags=re.I)
    
    
    text = re.sub(r"<(?!/?(?:b|strong|i|em|u)\s*>)[^>]+>", "", text)
    text = html.unescape(text)
    leading_label_re = re.compile(
        r"^\s*[^\w]*(Product\s+Description|Product\s+Features?|Produktbeschreibung|Produktmerkmale)\s*[:：\-]*\s*",
        re.I,
    )
    for _ in range(4):
        new_text = leading_label_re.sub("", text).lstrip(" \t\r\n-:：")
        if new_text == text:
            break
        text = new_text
    
    
    
    _tail_m = re.search(
        r"(?is)\n*\s*(Specifications\s*(?:&|and)\s*Notes?|Package\s*(?:Includes|Contents|Include)|Important\s*Notes?)\s*[:：]?.*$",
        text,
    )
    if _tail_m and _tail_m.start() >= len(text) * 0.5:
        text = text[:_tail_m.start()].rstrip()
    return re.sub(r"[ \t]+", " ", text).replace(" \n", "\n").strip()


_DESC_INLINE_TAGS = ("b", "strong", "i", "em", "u")


def _escape_desc_line_keep_inline(line: str) -> str:
    """整行转义后放行内联白名单标签(与前端 escapeKeepInlineTags 同口径)。"""
    esc = html.escape(line, quote=False)
    return re.sub(r"&lt;(/?)(b|strong|i|em|u)\s*&gt;", r"<\1\2>", esc, flags=re.I)


def _amazon_product_description_text(value: Any) -> Any:
    text = _plain_product_description_text(value)
    if not isinstance(text, str) or not text:
        return text
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    
    for _tag in _DESC_INLINE_TAGS:
        _opens = len(re.findall(rf"<{_tag}\s*>", text, flags=re.I))
        _closes = len(re.findall(rf"</{_tag}\s*>", text, flags=re.I))
        if _opens != _closes:
            text = re.sub(rf"</?{_tag}\s*>", "", text, flags=re.I)
    paragraphs: List[str] = []
    for paragraph in re.split(r"\n{2,}", text):
        lines = [line.strip() for line in paragraph.split("\n") if line.strip()]
        if not lines:
            continue
        paragraphs.append("<br>".join(_escape_desc_line_keep_inline(line) for line in lines))
    return "<br><br>".join(paragraphs).strip()


def _clean_product_description_attributes(attributes: Dict[str, Any]) -> None:
    items = attributes.get("product_description")
    if not isinstance(items, list):
        return
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("value"), str):
            item["value"] = _amazon_product_description_text(item.get("value"))


def _repair_apparel_size_for_submit(attributes: Dict[str, Any], *, product_type: str = "",
                                    marketplace_id: str = "") -> None:
    pt = str(product_type or "").upper()
    if pt in {"SOCKS", "TIGHTS", "LEGWEAR"}:
        items = attributes.get("apparel_size")
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            size_class = str(item.get("size_class") or "").strip().lower()
            
            
            
            
            coerced = size_class != "alpha"
            if coerced:
                item["size_class"] = "alpha"
                size_class = "alpha"
            if size_class == "alpha":
                size_value = str(item.get("size") or "").strip().lower().replace(" ", "_")
                
                
                if coerced or not size_value or size_value in {"m", "medium", "one_size", "onesize", "free_size"}:
                    item["size"] = "one_size"
                item.pop("size_to", None)
                body_type = str(item.get("body_type") or "").strip().lower().replace(" ", "_")
                bad_body_types = {
                    "s", "m", "l", "xl", "xxl", "small", "medium",
                    "large", "age", "numeric_height",
                }
                if not body_type or body_type in bad_body_types:
                    item["body_type"] = "regular"
                item.setdefault("height_type", "regular")
    elif pt in {"HAT", "HEADWEAR"}:
        
        
        
        
        items = attributes.get("headwear_size")
        if not isinstance(items, list) or not any(isinstance(i, dict) for i in items):
            new_item: Dict[str, Any] = {"size_class": "alpha", "size": "one_size", "size_system": "as8"}
            if marketplace_id:
                new_item["marketplace_id"] = marketplace_id
            attributes["headwear_size"] = [new_item]
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            size_class = str(item.get("size_class") or "").strip().lower()
            size_value = str(item.get("size") or "").strip().lower().replace(" ", "_")
            if (
                size_class in {"numeric", "numeric_height"}
                and not re.fullmatch(r"\d+(?:\.\d+)?", size_value)
            ):
                item["size_class"] = "alpha"
                item["size"] = "one_size"
                item.pop("size_to", None)
                size_class, size_value = "alpha", "one_size"
            if not size_value:
                
                item["size"] = "one_size"
                item["size_class"] = "alpha"
                size_class = "alpha"
                item.pop("size_to", None)
            elif not size_class:
                item["size_class"] = "alpha"
                size_class = "alpha"
            if not str(item.get("size_system") or "").strip():
                item["size_system"] = "as8"
    elif pt in {"SKIRT", "DRESS", "PANTS", "TROUSERS", "SHORTS", "SKORT", "SKORTS", "JEANS"}:
        
        
        
        
        for key in ("skirt_size", "dress_size", "pants_size", "trouser_size", "shorts_size", "bottoms_size"):
            items = attributes.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                size_value = str(item.get("size") or "").strip().lower().replace(" ", "_")
                if not str(item.get("size_class") or "").strip():
                    if re.fullmatch(r"\d+(?:\.\d+)?", size_value):
                        item["size_class"] = "numeric"
                    else:
                        item["size_class"] = "alpha"
                        if not size_value:
                            item["size"] = "one_size"
                for sub in ("body_type", "height_type"):
                    if sub in item and not str(item.get(sub) or "").strip():
                        item[sub] = "regular"



_CURRENCY_BY_MP = {
    "A1F83G8C2ARO7P": "GBP",   
    "ATVPDKIKX0DER": "USD",    
    "A2EUQ1WTGCTBG2": "CAD",   
    "A1AM78C64UM0Y8": "MXN",   
    "A1PA6795UKMFR9": "EUR", "A13V1IB3VIYZZH": "EUR", "APJ6JRA9NG5V4": "EUR",
    "A1RKKUPIHCS9HS": "EUR", "A1805IZSGTT6HS": "EUR", "A1C3SOZRARQ6R3": "EUR",
    "A2NODRKZP88ZB9": "EUR",
    "A39IBJ37TRP1C6": "AUD",   
    "A1VC38T7YXB528": "JPY",   
}


def _pos_num(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def _first_attr_item(attrs: Dict[str, Any], key: str) -> Optional[Dict[str, Any]]:
    v = (attrs or {}).get(key)
    if isinstance(v, list) and v and isinstance(v[0], dict):
        return v[0]
    return None


def _offer_our_price(po_item: Optional[Dict[str, Any]]) -> Optional[float]:
    """purchasable_offer 项里已填的销售价 our_price[].schedule[].value_with_tax/value。"""
    if not isinstance(po_item, dict):
        return None
    for op in (po_item.get("our_price") or []):
        if not isinstance(op, dict):
            continue
        for sch in (op.get("schedule") or []):
            if not isinstance(sch, dict):
                continue
            for k in ("value_with_tax", "value", "amount"):
                p = _pos_num(sch.get(k))
                if p is not None:
                    return p
    return None


def _list_price_value(lp_item: Optional[Dict[str, Any]]) -> Optional[float]:
    if not isinstance(lp_item, dict):
        return None
    for k in ("value_with_tax", "value", "amount"):
        p = _pos_num(lp_item.get(k))
        if p is not None:
            return p
    return None


def _backfill_offer_and_list_price(prepared: Dict[str, Any], marketplace_id: str) -> None:
    """报价互补(全站根治):运营若只填了 list_price(含税价目表)没填 our_price(您的价格),
    用 list_price 回灌 our_price;反之补 list_price。避免发出无价 offer → Amazon「报价缺失」。"""
    po_item = _first_attr_item(prepared, "purchasable_offer")
    lp_item = _first_attr_item(prepared, "list_price")
    price = _offer_our_price(po_item)
    lpv = _list_price_value(lp_item)
    currency = (po_item or {}).get("currency") or (lp_item or {}).get("currency") or _CURRENCY_BY_MP.get(marketplace_id)
    if price is None and lpv is not None:
        if po_item is None:
            po_item = {}
            prepared["purchasable_offer"] = [po_item]
        po_item["our_price"] = [{"schedule": [{"value_with_tax": lpv}]}]
        if currency and not po_item.get("currency"):
            po_item["currency"] = currency
        if marketplace_id and not po_item.get("marketplace_id"):
            po_item["marketplace_id"] = marketplace_id
        price = lpv
    if price is not None and lp_item is None and currency and marketplace_id:
        prepared["list_price"] = [{"marketplace_id": marketplace_id, "currency": currency, "value_with_tax": price}]





















def _assert_offer_priced(prepared: Dict[str, Any]) -> None:
    """提交前硬校验:purchasable_offer 存在却无有效价 → 拦截,不发空壳到 Amazon。"""
    po_item = _first_attr_item(prepared, "purchasable_offer")
    if po_item is None:
        return
    if _offer_our_price(po_item) is None:
        raise HTTPException(422, "报价缺失:purchasable_offer 没有有效价格(our_price),且无 list_price 可回灌;请在工作台填「您的价格」后再提交。")


def _auto_price_guard_verify(engine, body, prepared: Dict[str, Any]):
    """See the collaboration README for environment and data scope."""
    if not getattr(body, "autoPriceConfirmed", False):
        return False, None  
    cfg = (config.get("listing") or {}).get("price_guard") or {}
    min_markup = _pos_num(cfg.get("min_markup")) or 3.0
    po_item = _first_attr_item(prepared, "purchasable_offer")
    sell = _offer_our_price(po_item)
    if sell is None:
        sell = _list_price_value(_first_attr_item(prepared, "list_price"))
    if sell is None:
        return False, "提交 payload 里取不到售价(our_price / list_price 均为空)"
    currency = str((po_item or {}).get("currency") or _CURRENCY_BY_MP.get(body.marketplaceId) or "").upper()
    
    candidates = []
    declared = _pos_num(getattr(body, "priceCostBasis", None))
    if declared is not None:
        candidates.append((declared, "调用方声明 priceCostBasis"))
    db_cost_cny = None
    try:
        row = q.fetch_product_detail(engine, body.sku) or {}
        db_cost_cny = _pos_num(row.get("mysql_cg_price"))
    except Exception as e:
        print(f"[price-guard] DB 成本查询失败(退回调用方声明值): {e}")
    rate = _pos_num((cfg.get("cny_rates") or {}).get(currency))
    if db_cost_cny is not None and rate is not None:
        candidates.append((round(db_cost_cny * rate, 2), f"DB成本 {db_cost_cny} 元 × 汇率 {rate}"))
    if not candidates:
        return False, (
            f"无可用成本基准:调用方未提供 priceCostBasis,且 DB 采购成本或币种换算率缺失"
            f"(SKU={body.sku} currency={currency or '未知'}),无法独立核验"
        )
    basis, basis_src = max(candidates, key=lambda t: t[0])
    floor = round(basis * min_markup, 2)
    if sell + 1e-9 >= floor:
        return True, f"售价 {sell} {currency} ≥ 最低放行价 {floor}(成本基准 {basis},{basis_src},× {min_markup} 倍)"
    return False, (
        f"售价 {sell} {currency} 低于最低放行价 {floor} {currency}"
        f"(成本基准 {basis} {currency},{basis_src},× 最低加价 {min_markup} 倍),"
        f"还差 {round(floor - sell, 2)} {currency}"
    )


def _force_consumer_offer_audience(prepared: Dict[str, Any]) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    items = prepared.get("purchasable_offer")
    if not isinstance(items, list):
        return None
    dict_items = [it for it in items if isinstance(it, dict)]
    if not dict_items:
        return None
    
    if any(str(it.get("audience") or "ALL").upper() != "B2B" for it in dict_items):
        return None
    changed = 0
    for it in dict_items:
        if it.get("quantity_discount_plan"):
            continue
        it["audience"] = "ALL"
        changed += 1
    return f"purchasable_offer audience B2B->ALL x{changed}" if changed else None


def _attr_flag_true(prepared: Dict[str, Any], name: str) -> bool:
    """prepared[name] 形如 [{value: True}, ...] 时,任一项 value 为 True 返 True。"""
    items = prepared.get(name)
    return isinstance(items, list) and any(
        isinstance(it, dict) and it.get("value") is True for it in items
    )


def _attr_has_value(prepared: Dict[str, Any], name: str) -> bool:
    """prepared[name] 形如 [{value: ...}, ...] 时,任一项有非空 value 返 True。"""
    items = prepared.get(name)
    return isinstance(items, list) and any(
        isinstance(it, dict) and str(it.get("value") or "").strip() for it in items
    )


def _assert_no_third_party_trademark(engine, prepared: Dict[str, Any]) -> None:
    """See the collaboration README for environment and data scope."""
    try:
        from listing.services import trademark_blocklist as tb
        hits = tb.scan_attributes(engine, prepared)
    except Exception as e:  # noqa: BLE001
        print(f"[listing] trademark scan skipped: {e}")
        return
    if hits:
        detail = "、".join(f"{lbl}「{tm}」" for lbl, tm in hits)
        raise HTTPException(
            422,
            f"文案含疑似第三方商标/IP:{detail} —— Amazon 会判「商标徽标滥用」下架并扣账户健康,"
            f"已拦截未提交。请把这些品牌词从对应文案里删掉后再提交。若确属自有品牌或误报,"
            f"请让管理员在「商标黑名单」里调整。",
        )


def _variation_role(attributes: Dict[str, Any]) -> str:
    item = _first_attr_item(attributes, "parentage_level")
    role = str((item or {}).get("value") or "").strip().lower()
    return role if role in {"parent", "child"} else ""


def _variation_parent_sku(attributes: Dict[str, Any]) -> str:
    item = _first_attr_item(attributes, "child_parent_sku_relationship")
    return str((item or {}).get("parent_sku") or "").strip()







_PARENT_FORBIDDEN_ATTRS = ("purchasable_offer", "list_price", "fulfillment_availability")


def _variation_dimension_attrs(attributes: Dict[str, Any]) -> List[str]:
    """See the collaboration README for environment and data scope."""
    item = _first_attr_item(attributes, "variation_theme")
    name = str((item or {}).get("name") or "").strip().upper()
    return [t.strip().lower() for t in name.split("/") if t.strip()] if name else []


def _strip_parent_only_attributes(attributes: Dict[str, Any]) -> tuple[Dict[str, Any], List[str]]:
    """父体提交前剥掉报价/库存/变体维度值;非父体(子体/普通品)原样返回。

    返回 (attributes, 被剥掉的字段名列表)。只在 parentage_level=parent 时生效,
    故对普通单品/子体零影响。
    """
    if _variation_role(attributes) != "parent":
        return attributes, []
    out = dict(attributes)
    stripped: List[str] = []
    for key in list(_PARENT_FORBIDDEN_ATTRS) + _variation_dimension_attrs(attributes):
        if key in out:
            out.pop(key, None)
            stripped.append(key)
    return out, stripped


def _assert_variation_role_compatible(
    *,
    auth: Dict[str, Any],
    sku: str,
    marketplace_id: str,
    incoming_attributes: Dict[str, Any],
) -> None:
    """See the collaboration README for environment and data scope."""
    incoming_role = _variation_role(incoming_attributes)
    if not incoming_role:
        return

    try:
        existing = spa.get_listings_item(
            refresh_token=auth["refresh_token"],
            seller_id=auth["seller_id"],
            sku=sku,
            marketplace_id=marketplace_id,
            region=auth.get("region"),
            included_data="attributes,issues",
        )
    except spa.SpApiError as e:
        if e.status_code == 404:
            return
        raise HTTPException(
            e.status_code or 502,
            detail=f"变体角色预检失败,未提交 SKU {sku}: {_sanitize_sp_api_error_message(e)}",
        ) from e
    except Exception as e:
        raise HTTPException(
            502,
            detail=f"变体角色预检失败,未提交 SKU {sku}: {_sanitize_sp_api_error_message(e)}",
        ) from e

    existing_attributes = existing.get("attributes") or {}
    existing_role = _variation_role(existing_attributes)
    existing_parent_sku = _variation_parent_sku(existing_attributes)
    incoming_parent_sku = _variation_parent_sku(incoming_attributes)

    if existing_role and existing_role != incoming_role:
        existing_label = "父体" if existing_role == "parent" else "子体"
        incoming_label = "父体" if incoming_role == "parent" else "子体"
        parent_note = f"(当前父体 {existing_parent_sku})" if existing_parent_sku else ""
        raise HTTPException(
            409,
            detail=(
                f"变体角色冲突(8603):SKU {sku} 在 Amazon 已是{existing_label}{parent_note},"
                f"本次却要作为{incoming_label}提交。Amazon 不允许用普通更新切换父/子角色;"
                "已拦截且未提交。请改用全新的父 SKU,或先删除原 SKU、等待删除生效后再重建。"
            ),
        )

    if (
        incoming_role == "child"
        and existing_role == "child"
        and existing_parent_sku
        and incoming_parent_sku
        and existing_parent_sku != incoming_parent_sku
    ):
        raise HTTPException(
            409,
            detail=(
                f"变体归属冲突:SKU {sku} 在 Amazon 已属于父体 {existing_parent_sku},"
                f"本次要改挂到 {incoming_parent_sku}。为避免商品被拆成两组,已拦截且未提交。"
            ),
        )


def _missing_product_identity(prepared: Dict[str, Any]) -> bool:
    """See the collaboration README for environment and data scope."""
    if _attr_flag_true(prepared, "supplier_declared_has_product_identifier_exemption"):
        return False
    if _attr_has_value(prepared, "externally_assigned_product_identifier"):
        return False
    if _attr_has_value(prepared, "merchant_suggested_asin"):
        return False
    return True


def _is_valid_gtin_value(value: Any) -> bool:
    """GTIN/UPC/EAN 有效性:去非数字后位数 ∈ {8,12,13,14}(与前端 isValidGtinValue 同口径)。
    占位符(Does not apply / N/A / 无)、空值都判无效。"""
    digits = re.sub(r"\D", "", str(value or ""))
    return len(digits) in (8, 12, 13, 14)


def _pt_supports_gtin_exemption(engine: Any, product_type: str, marketplace_id: str) -> bool:
    """该 PT 的 schema 是否定义了 supplier_declared_has_product_identifier_exemption。
    只读 amazon_pt_schema 缓存(不触发 SP-API);无缓存行时默认放行(交由 Amazon 裁决),
    避免因缓存缺失而挡掉无条码新品的隐式豁免。"""
    try:
        from sqlalchemy import text as _text
        with engine.connect() as conn:
            rows = conn.execute(_text(
                "SELECT schema_json FROM amazon_pt_schema "
                "WHERE product_type=:p AND marketplace_id=:mp LIMIT 4"
            ), {"p": product_type, "mp": marketplace_id}).fetchall()
        if not rows:
            return True  
        return any("supplier_declared_has_product_identifier_exemption" in (r[0] or "") for r in rows)
    except Exception as exc:
        print(f"[listing] exemption-support check skipped: {exc}")
        return True


def _auto_apply_gtin_exemption(
    prepared: Dict[str, Any], *, engine: Any, product_type: str, marketplace_id: str
) -> bool:
    """See the collaboration README for environment and data scope."""
    if _attr_flag_true(prepared, "supplier_declared_has_product_identifier_exemption"):
        return False  
    if _attr_has_value(prepared, "merchant_suggested_asin"):
        return False  
    ext = prepared.get("externally_assigned_product_identifier")
    has_valid_gtin = isinstance(ext, list) and any(
        isinstance(it, dict) and _is_valid_gtin_value(it.get("value")) for it in ext
    )
    if has_valid_gtin:
        return False  
    if not _pt_supports_gtin_exemption(engine, product_type, marketplace_id):
        return False  
    prepared["supplier_declared_has_product_identifier_exemption"] = [
        {"value": True, "marketplace_id": marketplace_id}
    ]
    
    if isinstance(ext, list):
        prepared.pop("externally_assigned_product_identifier", None)
    return True


def _known_amazon_product_type(engine: Any, sku: str, marketplace_id: str) -> Optional[str]:
    """该 SKU 该站点在 Amazon 已知的真实 productType(最近一次回包 summaries)。读不到返回 None。"""
    try:
        from sqlalchemy import text as _text
        with engine.connect() as conn:
            row = conn.execute(_text(
                "SELECT response_json FROM amazon_listing_records "
                "WHERE sku=:s AND marketplace_id=:mp ORDER BY id DESC LIMIT 1"
            ), {"s": sku, "mp": marketplace_id}).first()
        if not row or not row[0]:
            return None
        data = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        for s in ((data or {}).get("summaries") or []):
            pt = (s or {}).get("productType")
            if pt:
                return str(pt)
    except Exception as exc:
        print(f"[listing] known PT read skipped: {exc}")
    return None


_SCHEMA_OPTIONAL_METADATA_KEYS = {"marketplace_id", "language_tag"}
_HIGHLIGHT_ATTR_NAMES = {"title_differentiation", "item_highlights", "item_highlight", "product_highlights"}
_ITEM_NAME_MAX_CHARS = 75




_ITEM_NAME_MAX_WITH_HIGHLIGHTS_CHARS = 75


def _schema_has_type(schema_node: Any, expected: str) -> bool:
    if not isinstance(schema_node, dict):
        return False
    node_type = schema_node.get("type")
    if isinstance(node_type, list):
        return expected in node_type
    return node_type == expected


def _schema_property_schema(schema_doc: Dict[str, Any], attr_name: str) -> Optional[Dict[str, Any]]:
    props = (schema_doc or {}).get("properties")
    if not isinstance(props, dict):
        return None
    attr_schema = props.get(attr_name)
    return attr_schema if isinstance(attr_schema, dict) else None


def _schema_item_schema(schema_doc: Dict[str, Any], attr_name: str) -> Optional[Dict[str, Any]]:
    attr_schema = _schema_property_schema(schema_doc, attr_name)
    if not attr_schema:
        return None
    item_schema = attr_schema.get("items")
    return item_schema if isinstance(item_schema, dict) else None


def _attr_has_text_value(attributes: Dict[str, Any], attr_name: str) -> bool:
    value = (attributes or {}).get(attr_name)
    items = value if isinstance(value, list) else ([value] if value else [])
    for item in items:
        if isinstance(item, dict):
            raw = item.get("value")
        else:
            raw = item
        if isinstance(raw, str) and raw.strip():
            return True
    return False


def _schema_attr_is_highlight(attr_name: str, attr_schema: Optional[Dict[str, Any]]) -> bool:
    if attr_name in _HIGHLIGHT_ATTR_NAMES:
        return True
    if not isinstance(attr_schema, dict):
        return False
    haystack = " ".join(
        str(attr_schema.get(k) or "")
        for k in ("title", "description")
    ).lower()
    return "highlight" in haystack


def _has_highlight_attr_value(attributes: Dict[str, Any], schema_doc: Optional[Dict[str, Any]]) -> bool:
    names = set(_HIGHLIGHT_ATTR_NAMES)
    props = (schema_doc or {}).get("properties") if isinstance(schema_doc, dict) else None
    if isinstance(props, dict):
        for attr_name, attr_schema in props.items():
            if _schema_attr_is_highlight(str(attr_name), attr_schema):
                names.add(str(attr_name))
    return any(_attr_has_text_value(attributes, name) for name in names)


def _trim_text_attr_value(attributes: Dict[str, Any], attr_name: str, max_chars: int) -> None:
    value = (attributes or {}).get(attr_name)
    items = value if isinstance(value, list) else ([value] if value else [])
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("value"), str):
            continue
        text = item["value"].strip()
        if len(text) > max_chars:
            item["value"] = text[:max_chars].rstrip()
        elif text != item["value"]:
            item["value"] = text


def _enforce_item_name_limit(attributes: Dict[str, Any], schema_doc: Optional[Dict[str, Any]]) -> None:
    max_chars = (
        _ITEM_NAME_MAX_WITH_HIGHLIGHTS_CHARS
        if _has_highlight_attr_value(attributes, schema_doc)
        else _ITEM_NAME_MAX_CHARS
    )
    _trim_text_attr_value(attributes, "item_name", max_chars)


def _first_text_attr_len(attributes: Dict[str, Any], attr_name: str) -> Optional[int]:
    value = (attributes or {}).get(attr_name)
    items = value if isinstance(value, list) else ([value] if value else [])
    for item in items:
        raw = item.get("value") if isinstance(item, dict) else item
        if isinstance(raw, str) and raw.strip():
            return len(raw.strip())
    return None


def _issue_mentions_attr(issue: Dict[str, Any], attr_name: str) -> bool:
    names = issue.get("attributeNames") if isinstance(issue.get("attributeNames"), list) else []
    if any(str(name or "").split(".", 1)[0] == attr_name for name in names):
        return True
    raw_name = str(issue.get("attributeName") or "")
    if raw_name.split(".", 1)[0] == attr_name:
        return True
    text = f"{issue.get('message') or ''} {issue.get('details') or ''}".lower()
    return attr_name.lower() in text


def _downgrade_known_validation_preview_false_positives(
    result: Dict[str, Any],
    prepared_attrs: Dict[str, Any],
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    issues = result.get("issues") or []
    if not isinstance(issues, list):
        return result
    item_name_len = _first_text_attr_len(prepared_attrs, "item_name")
    if item_name_len is None or item_name_len > _ITEM_NAME_MAX_WITH_HIGHLIGHTS_CHARS:
        return result
    if not _has_highlight_attr_value(prepared_attrs, None):
        return result

    changed = False
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        if str(issue.get("code") or "") != "100476":
            continue
        if not _issue_mentions_attr(issue, "title_differentiation"):
            continue
        issue["severity"] = "WARNING"
        issue["previewDowngraded"] = True
        changed = True

    if changed:
        still_has_error = any(
            isinstance(issue, dict) and str(issue.get("severity") or "").upper() == "ERROR"
            for issue in issues
        )
        if not still_has_error and str(result.get("status") or "").upper() == "INVALID":
            result["originalStatus"] = result.get("status")
            result["status"] = "ACCEPTED_WITH_WARNINGS"
    return result


def _correct_enum_casing(value: Any, prop_schema: Any) -> Any:
    """See the collaboration README for environment and data scope."""
    if not isinstance(prop_schema, dict):
        return value
    enum = prop_schema.get("enum")
    if isinstance(enum, list) and isinstance(value, str):
        if value in enum:
            return value
        low = value.strip().lower()
        for e in enum:
            if isinstance(e, str) and e.lower() == low:
                return e
        return value
    if isinstance(value, dict):
        props = prop_schema.get("properties") or (prop_schema.get("items") or {}).get("properties")
        if isinstance(props, dict):
            for k in list(value.keys()):
                if k in props and value[k] is not None:
                    value[k] = _correct_enum_casing(value[k], props[k])
        return value
    if isinstance(value, list):
        items = prop_schema.get("items")
        if isinstance(items, dict):
            for i in range(len(value)):
                if value[i] is not None:
                    value[i] = _correct_enum_casing(value[i], items)
        return value
    return value


def _repair_schema_payload_shapes(attributes: Dict[str, Any], schema_doc: Optional[Dict[str, Any]]) -> None:
    """Normalize generated/listing attributes to the current Amazon PT schema shape."""
    if not isinstance(attributes, dict) or not isinstance(schema_doc, dict):
        return
    for attr_name, attr_value in list(attributes.items()):
        if not isinstance(attr_value, list):
            continue
        item_schema = _schema_item_schema(schema_doc, attr_name)
        if not item_schema:
            continue
        item_props = item_schema.get("properties")
        if not isinstance(item_props, dict):
            item_props = {}
        disallow_unknown = item_schema.get("additionalProperties") is False
        for item in attr_value:
            if not isinstance(item, dict):
                continue
            for key, prop_schema in item_props.items():
                if key not in item or item[key] is None:
                    continue
                if _schema_has_type(prop_schema, "array") and not isinstance(item[key], list):
                    item[key] = [item[key]]
                
                item[key] = _correct_enum_casing(item[key], prop_schema)
            if not disallow_unknown:
                continue
            for key in list(item.keys()):
                if key in _SCHEMA_OPTIONAL_METADATA_KEYS and key not in item_props:
                    item.pop(key, None)


def _safe_listing_schema_doc(
    engine: Any,
    *,
    product_type: str,
    marketplace_id: str,
    shop_id: Optional[int] = None,
    force_refresh: bool = False,
) -> Optional[Dict[str, Any]]:
    if not product_type or not marketplace_id:
        return None
    try:
        schema_res = sc.get_schema(
            engine,
            product_type=product_type,
            marketplace_id=marketplace_id,
            locale=sc.language_tag_for_marketplace(marketplace_id),
            shop_id=shop_id,
            force_refresh=force_refresh,
        )
        schema_doc = (schema_res or {}).get("schema")
        return schema_doc if isinstance(schema_doc, dict) else None
    except Exception as exc:
        print(f"[listing] schema payload repair skipped: {exc}")
        return None



def _fill_single_enum_subfields(engine: Any, attributes: Dict[str, Any], *,
                                product_type: str = "", marketplace_id: str = "",
                                sku: str = "") -> List[str]:
    """复合属性里**枚举只有一个合法值**的必填子字段,直接填上。

    只填「没有选择余地」的:该子字段在 schema 里就只有一个合法枚举值,填它不构成任何
    替买家做的判断。绝不碰有多个候选的子字段(那是运营该决定的)。
    只补空值,运营填过的一律不动(见「禁止静默改写运营输入」)。
    """
    if not (product_type and marketplace_id):
        return []
    try:
        res = sc.get_schema(engine, product_type=product_type, marketplace_id=marketplace_id,
                            locale=sc.language_tag_for_marketplace(marketplace_id))
        props = ((res or {}).get("schema") or {}).get("properties") or {}
    except Exception as exc:                                      # noqa: BLE001
        print(f"[listing] {sku}: 单枚举子字段补全跳过(取 schema 失败):{str(exc)[:90]}")
        return []
    filled: List[str] = []
    for name, items in list((attributes or {}).items()):
        if not isinstance(items, list):
            continue
        items_schema = ((props.get(name) or {}).get("items") or {})
        sub = items_schema.get("properties") or {}
        need = [k for k in (items_schema.get("required") or []) if k in sub]
        if not need:
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            for field in need:
                if str(it.get(field) or "").strip():
                    continue                                   
                enum = [str(v) for v in ((sub.get(field) or {}).get("enum") or [])]
                if len(enum) == 1:
                    it[field] = enum[0]
                    filled.append(f"{name}.{field}={enum[0]}")
    if filled:
        print(f"[listing] {sku}: 单枚举子字段已补 {', '.join(filled)}")
    return filled


def _prepare_sp_api_attributes(
    engine: Any, attributes: Dict[str, Any], sku: str,
    product_type: str = "", marketplace_id: str = "", shop_id: Optional[int] = None,
    fulfillment_intent: str = "", fresh_schema: bool = False,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    try:
        prepared, _ = image_cdn.rewrite_image_urls(engine, attributes or {}, sku=sku)
        _clean_product_description_attributes(prepared)
        _repair_apparel_size_for_submit(prepared, product_type=product_type, marketplace_id=marketplace_id)
        
        
        
        
        
        
        
        
        
        _fill_single_enum_subfields(engine, prepared, product_type=product_type,
                                    marketplace_id=marketplace_id, sku=sku)
        
        
        _backfill_offer_and_list_price(prepared, marketplace_id)
        
        
        _aud_fix = _force_consumer_offer_audience(prepared)
        if _aud_fix:
            print(f"[listing] {sku}: {_aud_fix}")
        
        
        
        if product_type and marketplace_id:
            fa = prepared.get("fulfillment_availability")
            if isinstance(fa, list) and fa and isinstance(fa[0], dict):
                cur = str(fa[0].get("fulfillment_channel_code") or "")
                intent = (fulfillment_intent or "").strip().upper()
                if intent == "FBM":
                    
                    if cur != "DEFAULT":
                        fa[0]["fulfillment_channel_code"] = "DEFAULT"
                        print(f"[listing] FBM intent -> DEFAULT ({product_type}/{marketplace_id})")
                elif intent == "FBA" or cur.startswith("AMAZON"):
                    
                    
                    
                    probe = cur if cur.startswith("AMAZON") else (sc.base_fba_channel(marketplace_id) or "")
                    best = sc.resolve_fba_channel(
                        engine, product_type=product_type,
                        marketplace_id=marketplace_id, current=probe,
                    )
                    if not best and intent == "FBA":
                        
                        best = sc.base_fba_channel(marketplace_id)
                    if best:
                        if best != cur:
                            fa[0]["fulfillment_channel_code"] = best
                            print(f"[listing] FBA channel {cur or '(empty)'} -> {best} "
                                  f"(intent={intent or '-'} {product_type}/{marketplace_id})")
                    else:
                        
                        base = sc.base_fba_channel(marketplace_id)
                        fa[0]["fulfillment_channel_code"] = "DEFAULT"
                        print(f"[listing] FBA base {base or '(none)'} unavailable; {cur} -> DEFAULT(FBM) ({product_type}/{marketplace_id})")
        schema_doc = _safe_listing_schema_doc(
            engine,
            product_type=product_type,
            marketplace_id=marketplace_id,
            shop_id=shop_id,
            force_refresh=fresh_schema,
        )
        warranty_schema = ((schema_doc or {}).get("properties") or {}).get("warranty_description")
        if warranty_schema is not None and not _attr_has_text_value(prepared, "warranty_description"):
            
            item = {"value": DEFAULT_WARRANTY_DESCRIPTION, "marketplace_id": marketplace_id}
            if "language_tag" in ((warranty_schema.get("items") or {}).get("properties") or {}):
                item["language_tag"] = sc.language_tag_for_marketplace(marketplace_id)
            prepared["warranty_description"] = [item]
        _repair_schema_payload_shapes(prepared, schema_doc)
        _enforce_item_name_limit(prepared, schema_doc)
        return prepared
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"图片 URL 转公网失败: {exc}")


def _next_fba_channel_after_90244(
    engine: Any, product_type: str, marketplace_id: str,
    attrs: Dict[str, Any], issues: List[Dict[str, Any]],
) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    fa = attrs.get("fulfillment_availability")
    if not (isinstance(fa, list) and fa and isinstance(fa[0], dict)):
        return None
    cur = str(fa[0].get("fulfillment_channel_code") or "")
    if not cur.startswith("AMAZON"):
        return None
    hit = any(
        str(i.get("code") or "") == "90244"
        and "fulfillment_availability" in (
            " ".join(i.get("attributeNames") or []) + " " + str(i.get("message") or "")
        )
        for i in issues if isinstance(i, dict)
    )
    if not hit:
        return None
    return sc.resolve_fba_channel(
        engine, product_type=product_type, marketplace_id=marketplace_id,
        exclude={cur},
    )


def _listing_result_ok(result: Dict[str, Any]) -> bool:
    issues = result.get("issues") or []
    has_error = any(str(issue.get("severity") or "").upper() == "ERROR" for issue in issues if isinstance(issue, dict))
    return not has_error and str(result.get("status") or "").upper() != "INVALID"


def _resolve_sp_auth_for_listing_request(
    engine: Any,
    body: Any = None,
    *,
    shop_id: Any = None,
    marketplace_id: Optional[str] = None,
    require_shop: bool = False,
) -> Dict[str, Any]:
    """Resolve SP-API auth for validate/submit from the selected shop first."""
    if body is not None:
        if shop_id is None:
            shop_id = getattr(body, "shopId", None)
        if marketplace_id is None:
            marketplace_id = getattr(body, "marketplaceId", None)
    marketplace_id = str(marketplace_id or "").strip()
    if require_shop and not shop_id:
        raise spa.SpApiError(
            "创建 Listing 必须带当前前端选择的 shopId，已阻止按站点兜底到其他店铺。",
            status_code=400,
        )
    if shop_id:
        auth = sc.get_auth_for_shop(engine, shop_id)
        if not auth:
            raise spa.SpApiError(
                f"当前选择的店铺 shopId={shop_id} 没有可用 SP-API 授权，已阻止按站点兜底到其他店铺。",
                status_code=412,
            )
        auth_marketplace = str(auth.get("marketplace_id") or "").strip()
        if marketplace_id and auth_marketplace and auth_marketplace != marketplace_id:
            raise spa.SpApiError(
                f"当前选择的店铺 shopId={shop_id} 授权站点为 {auth_marketplace}，"
                f"但本次请求站点为 {marketplace_id}，已阻止提交。",
                status_code=400,
            )
        return auth
    return sc.get_auth_for_marketplace(engine, marketplace_id)


def _listing_history_shop(
    engine: Any,
    body: Any,
    auth: Dict[str, Any],
    store_names: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    shop_id = getattr(body, "shopId", None)
    try:
        if shop_id:
            return lr.find_shop_for_listing_record(engine, shop_id=shop_id, store_names=store_names)
        return lr.find_shop_for_listing_record(
            engine,
            marketplace_id=getattr(body, "marketplaceId", None),
            seller_id=(auth or {}).get("seller_id"),
            store_names=store_names,
        )
    except Exception as exc:
        print(f"[listing-history] shop lookup skipped: {exc}")
        return None


def _record_listing_history(
    engine: Any,
    *,
    body: Any,
    auth: Dict[str, Any],
    payload_body: Optional[Dict[str, Any]],
    result: Dict[str, Any],
    operation: str,
    store_names: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    try:
        amazon_result = dict(result or {})
        amazon_result["ok"] = _listing_result_ok(amazon_result) if "ok" not in amazon_result else bool(amazon_result["ok"])
        return lr.upsert_listing_record(
            engine,
            shop=_listing_history_shop(engine, body, auth, store_names=store_names),
            auth=auth,
            sku=getattr(body, "sku", ""),
            marketplace_id=getattr(body, "marketplaceId", ""),
            product_type=getattr(body, "productType", None),
            payload=payload_body,
            amazon_result=amazon_result,
            operation=operation,
            checked=False,
        )
    except Exception as exc:
        print(f"[listing-history] record skipped: {exc}")
        return None


def _record_listing_query_failure(engine, *, shop, auth, sku, marketplace_id, exc):
    """A failed readback means unknown, never proof of an Amazon rejection."""
    if not auth:
        return
    code = str(getattr(exc, "status_code", None) or type(exc).__name__)
    try:
        lr.append_listing_lifecycle_event(engine, shop=shop, auth=auth, sku=sku,
            marketplace_id=marketplace_id, operation="QUERY", status="QUERY_FAILED", stage="unknown",
            label="回查未完成，结果待确认", issues=[{"code": code, "message": "Amazon 状态暂时无法回查，请稍后重试"}],
            deduplicate=True, snapshot={"queryFailed": code})
    except Exception as record_exc:
        logging.getLogger(__name__).warning("Listing query failure not saved (%s)", type(record_exc).__name__)


@router.get("/listing-product-types", response_model=ProductTypeListOut)
def get_product_types(
    marketplaceId: str = Query(..., min_length=10),
    refresh: int = Query(0, description="1 = 强制刷新缓存"),
    _: User = Depends(_menu_dep),
):
    """See the collaboration README for environment and data scope."""
    try:
        res = sc.get_product_type_list(
            get_db_engine(), marketplaceId, force_refresh=bool(refresh)
        )
    except Exception as e:
        raise _spa_error_to_http(e)
    return ProductTypeListOut(**res)


@router.get("/pt-accepted-patterns")
def get_pt_accepted_patterns(
    productType: str = Query(..., min_length=1),
    marketplaceId: str = Query(..., min_length=10),
    _: User = Depends(_menu_dep),
):
    """(PT, 站点) 已接受口径模板:从 ACCEPTED 提交 + 在线 listing 样本聚合的
    枚举类叶子多数值(audience/condition_type/channel_code 等)。创建 listing 时
    前端用它替代盲选 schema enums[0](B2B 事故根治的学习层)。懒计算 + 12h TTL。"""
    from listing.services import accepted_patterns as ap
    try:
        return ap.get_patterns(get_db_engine(), marketplace_id=marketplaceId,
                               product_type=productType)
    except Exception as exc:  
        print(f"[accepted-patterns] get failed: {exc}")
        return {"patterns": {}, "fallback": {}, "sampleCount": 0}


@router.get("/listing-schema")
def get_pt_schema(
    productType: str = Query(..., min_length=1),
    marketplaceId: str = Query(..., min_length=10),
    locale: Optional[str] = Query(None, description="不传则按 marketplace 自动选(en_GB / de_DE 等)"),
    displayLocale: Optional[str] = Query(None, description="前端期望的展示 locale(同事 Node 版用此名,通常 zh_CN);locale 未传则用此"),
    shopId: Optional[str] = Query(None),
    refresh: int = Query(0),
    _: User = Depends(_menu_dep),
):
    """See the collaboration README for environment and data scope."""
    base_locale = locale or sc.language_tag_for_marketplace(marketplaceId)
    try:
        
        
        res = sc.get_schema(
            get_db_engine(),
            product_type=productType,
            marketplace_id=marketplaceId,
            locale=base_locale,
            force_refresh=bool(refresh),
            shop_id=shopId,
        )
    except Exception as e:
        raise _spa_error_to_http(e)
    display_locale = (displayLocale or "").strip()
    if display_locale and display_locale != base_locale:
        try:
            disp = sc.get_schema(
                get_db_engine(),
                product_type=productType,
                marketplace_id=marketplaceId,
                locale=display_locale,
                force_refresh=bool(refresh),
            )
            sc.merge_display_overlay(res, disp)
            res["displayLocale"] = display_locale
        except Exception as e:
            print(f"[listing-schema] {productType}×{marketplaceId} 展示语言 overlay 失败(退化为 {base_locale} 原生界面): {e}")
    return res


@router.get("/listing-product-types-suggest")
def get_pt_suggest(
    itemName: str = Query(..., min_length=2, max_length=400),
    marketplaceId: str = Query(..., min_length=10),
    _: User = Depends(_menu_dep),
):
    """按商品标题让 Amazon 官方分类(searchDefinitionsProductTypes itemName)。

    竞品类目 → PT 的本地词面推断不可靠(子串误命中曾把椅子脚套推成 BRA),
    这里返回 Amazon 自己的 ranked 候选,前端再用竞品浏览节点做最终裁决。
    """
    try:
        return sc.suggest_product_types(
            get_db_engine(), marketplace_id=marketplaceId, item_name=itemName
        )
    except Exception as e:
        raise _spa_error_to_http(e)


@router.get("/catalog-category-search")
def get_catalog_category_search(
    q: str = Query(..., min_length=2, max_length=200),
    marketplaceId: str = Query(..., min_length=10),
    _: User = Depends(_menu_dep),
):
    """See the collaboration README for environment and data scope."""
    engine = get_db_engine()
    
    _is_asin = bool(re.fullmatch(r"[Bb]0[A-Za-z0-9]{8}", q.strip()))
    try:
        result = sc.call_with_marketplace_auth(
            engine, marketplaceId,
            lambda auth: spa.search_catalog_items(
                refresh_token=auth["refresh_token"],
                marketplace_id=marketplaceId,
                region=auth.get("region"),
                keywords=None if _is_asin else q,
                identifiers=q.strip().upper() if _is_asin else None,
                identifiers_type="ASIN" if _is_asin else None,
                page_size=10,
                included_data="summaries,classifications,productTypes,images",
            ),
        )
    except Exception as e:
        raise _spa_error_to_http(e)

    def _mp_block(blocks):
        blocks = blocks or []
        for b in blocks:
            if b.get("marketplaceId") == marketplaceId:
                return b
        return blocks[0] if blocks else {}

    items = []
    for it in (result.get("items") or []):
        summary = _mp_block(it.get("summaries"))
        browse = summary.get("browseClassification") if isinstance(summary.get("browseClassification"), dict) else {}
        
        path = []
        cls_block = _mp_block(it.get("classifications"))
        for node in (cls_block.get("classifications") or []):
            chain = []
            cur = node
            while isinstance(cur, dict) and cur.get("displayName"):
                chain.append(str(cur.get("displayName")))
                cur = cur.get("parent")
            if chain:
                path = list(reversed(chain))
            break
        pt = ""
        for p in (it.get("productTypes") or []):
            if p.get("productType"):
                pt = str(p.get("productType"))
                if p.get("marketplaceId") == marketplaceId:
                    break
        img = ""
        img_block = _mp_block(it.get("images"))
        for im in (img_block.get("images") or []):
            if im.get("link"):
                img = str(im.get("link"))
                break
        items.append({
            "asin": str(it.get("asin") or ""),
            "title": str(summary.get("itemName") or ""),
            "brand": str(summary.get("brand") or ""),
            "productType": pt,
            "browseNodeId": str(browse.get("classificationId") or ""),
            "browseNodeName": str(browse.get("displayName") or ""),
            "categoryPath": " › ".join(path),
            "image": img,
        })
    return {"ok": True, "items": items, "total": int(result.get("numberOfResults") or len(items))}


@router.get("/listing-required", response_model=RequiredOut)
def get_required(
    productType: str = Query(..., min_length=1),
    marketplaceId: str = Query(..., min_length=10),
    refresh: int = Query(0),
    _: User = Depends(_menu_dep),
):
    """See the collaboration README for environment and data scope."""
    try:
        engine = get_db_engine()
        res = sc.get_amazon_required(
            engine,
            product_type=productType,
            marketplace_id=marketplaceId,
            force_refresh=bool(refresh),
        )
        res["rejectedValues"] = sc.get_rejected_values(
            engine, product_type=productType, marketplace_id=marketplaceId,
        )
    except Exception as e:
        raise _spa_error_to_http(e)
    return RequiredOut(**res)


def _learn_required_from_issues(engine, product_type: str, marketplace_id: str, issues: list) -> None:
    """真实校验/提交报出的"必填缺失"自动写回 amazon_pt_required.learned_json。

    探针 payload 近空,Amazon 条件必填(model_name/model_number 这类)只在真实
    payload 下暴露;持久化后全员共享,每个 (PT, MP) 的坑只踩一次。
    判定规则与 schema_cache 探针 / 前端 extractMissingRequiredFromIssues 保持同一套。
    学习失败绝不影响校验主流程。
    """
    import re
    try:
        paths = []
        for issue in issues or []:
            msg = issue.get("message") or ""
            is_missing = (
                str(issue.get("code") or "") == "90220"
                or "MISSING_ATTRIBUTE" in (issue.get("categories") or [])
                or re.search(r"required but missing|required attribute|is required", msg, re.I) is not None
            )
            if not is_missing:
                continue
            names = issue.get("attributeNames")
            if isinstance(names, list):
                paths.extend(names)
            elif issue.get("attributeName"):
                paths.append(issue.get("attributeName"))
        if paths:
            sc.learn_amazon_required(
                engine,
                product_type=product_type,
                marketplace_id=marketplace_id,
                attribute_paths=paths,
            )
    except Exception as e:
        print(f"[listing] learn-required skipped: {e}")


def _report_server_exception(engine, body, *, stage: str, exc: Exception) -> None:
    """See the collaboration README for environment and data scope."""
    import traceback as _tb
    tb_text = _tb.format_exc()
    print(f"[server-exception] {stage} SKU={getattr(body, 'sku', '')}:\n{tb_text}")
    try:
        erp.submit_error_report(engine, {
            "sku": getattr(body, "sku", "") or "",
            "seller_sku": getattr(body, "sku", "") or "",
            "shop_id": getattr(body, "shopId", None),
            "marketplace_id": getattr(body, "marketplaceId", "") or "",
            "product_type": getattr(body, "productType", "") or "",
            "stage": f"server-exception:{stage}",
            "error_text": tb_text[:4000],
            "issues": [],
            "reporter": "系统自动(未捕获异常)",
        })
    except Exception as report_exc:  # noqa: BLE001
        print(f"[server-exception] 自动上报失败: {report_exc}")





_SCHEMA_STALE_ISSUE_CODES = {"90244", "90220", "99010", "99022", "100095", "4000001"}


def _maybe_refresh_schema_on_issues(engine, product_type: str, marketplace_id: str, issues: list) -> None:
    try:
        codes = {str((i or {}).get("code") or "") for i in (issues or [])}
        if not (codes & _SCHEMA_STALE_ISSUE_CODES):
            return

        def _bg_refresh():
            try:
                sc.get_schema(
                    engine, product_type=product_type, marketplace_id=marketplace_id,
                    locale=sc.language_tag_for_marketplace(marketplace_id), force_refresh=True,
                )
                print(f"[schema-refresh] {product_type}×{marketplace_id} 因拒因 {sorted(codes & _SCHEMA_STALE_ISSUE_CODES)} 已后台强刷")
            except Exception as e:  # noqa: BLE001
                print(f"[schema-refresh] 后台强刷失败(不影响主流程): {e}")

        threading.Thread(target=_bg_refresh, daemon=True).start()
    except Exception as e:  # noqa: BLE001
        print(f"[schema-refresh] 触发检查失败(不影响主流程): {e}")


def _copy_validation_failure(body: ValidateIn, mode: str, attributes=None):
    issues = check_copy_attributes(body.attributes if attributes is None else attributes)
    if not issues:
        return None
    fields: Dict[str, List[Dict[str, Any]]] = {}
    for issue in issues:
        fields.setdefault(issue["attributeNames"][0], []).append(issue)
    return ValidateOut(ok=False, status="INVALID", sku=body.sku, issues=issues,
                       fieldIssues=fields, mode=mode)


_LISTING_IMAGE_LOCATORS = frozenset(
    ["main_product_image_locator", "swatch_product_image_locator"]
    + [f"other_product_image_locator_{i}" for i in range(1, 9)]
)


def _listing_request_attributes(body: ValidateIn) -> Dict[str, Any]:
    """Honor the operator's no-image choice before any image downloads."""
    attrs = deepcopy(body.attributes or {})
    if body.skipMainImage:
        for key in _LISTING_IMAGE_LOCATORS:
            attrs.pop(key, None)
    return attrs


@router.post("/listing-validate", response_model=ValidateOut)
def post_validate(
    body: ValidateIn,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    engine = get_db_engine()
    try:
        auth = _resolve_sp_auth_for_listing_request(engine, body, require_shop=True)
    except Exception as e:
        raise _spa_error_to_http(e)

    copy_failure = _copy_validation_failure(body, "VALIDATION_PREVIEW")
    if copy_failure:
        return copy_failure
    issue_locale = body.issueLocale or sc.language_tag_for_marketplace(body.marketplaceId)
    
    
    
    try:
        prepared_attrs = _prepare_sp_api_attributes(
            engine, _listing_request_attributes(body), body.sku,
            product_type=body.productType, marketplace_id=body.marketplaceId, shop_id=body.shopId,
            fulfillment_intent=body.fulfillmentIntent or "",
        )
        
        
        if _auto_apply_gtin_exemption(
            prepared_attrs, engine=engine, product_type=body.productType, marketplace_id=body.marketplaceId
        ):
            print(f"[listing-validate] auto-applied GTIN exemption for {body.sku}/{body.productType}")
        
        
        prepared_attrs, _parent_stripped = _strip_parent_only_attributes(prepared_attrs)
        if _parent_stripped:
            print(f"[listing-validate] 变体父体 {body.sku} 已剥离不可售容器禁用字段: {_parent_stripped}")
    except HTTPException:
        raise
    except Exception as e:
        _report_server_exception(engine, body, stage="validate-prepare", exc=e)
        raise HTTPException(500, f"预检准备阶段服务器异常({type(e).__name__}): {e} — 已自动上报技术,请稍后重试")
    copy_failure = _copy_validation_failure(body, "VALIDATION_PREVIEW", prepared_attrs)
    if copy_failure:
        return copy_failure
    payload_body = {
        "productType": body.productType,
        "requirements": "LISTING",
        "attributes": prepared_attrs,
    }
    
    
    
    corrected_channel: Optional[str] = None
    try:
        _orig_fa = ((body.attributes or {}).get("fulfillment_availability") or [{}])
        _prep_fa = (prepared_attrs.get("fulfillment_availability") or [{}])
        if isinstance(_orig_fa, list) and isinstance(_prep_fa, list) and _orig_fa and _prep_fa:
            _o = str((_orig_fa[0] or {}).get("fulfillment_channel_code") or "")
            _p = str((_prep_fa[0] or {}).get("fulfillment_channel_code") or "")
            if _o and _p and _o != _p:
                corrected_channel = _p
    except Exception:
        pass
    result: Dict[str, Any] = {}
    corrected_images: Dict[str, Any] = {}
    def request_preview():
        return spa.put_listings_item(
            refresh_token=auth["refresh_token"], seller_id=auth["seller_id"],
            sku=body.sku, marketplace_id=body.marketplaceId, region=auth.get("region"),
            mode="VALIDATION_PREVIEW", issue_locale=issue_locale, body=payload_body,
        )
    for attempt in range(2):
        try:
            try:
                result = request_preview()
            except spa.SpApiError as exc:
                if exc.status_code != 400 or "Invalid SSL Certificate on Server" not in str(exc):
                    raise
                repaired, count = image_cdn.repair_ssl_image_urls(prepared_attrs)
                if not count:
                    raise
                corrected_images.update({key: deepcopy(values) for key, values in repaired.items()
                    if key in _LISTING_IMAGE_LOCATORS and values != prepared_attrs.get(key)})
                prepared_attrs.clear()
                prepared_attrs.update(repaired)
                
                result = request_preview()
        except spa.SpApiError as e:
            result = _sp_api_error_result(e)
            break
        except Exception as e:
            raise _spa_error_to_http(e)
        if attempt > 0:
            break
        retry_channel = _next_fba_channel_after_90244(
            engine, body.productType, body.marketplaceId,
            prepared_attrs, result.get("issues") or [],
        )
        if not retry_channel:
            break
        try:  
            sc.log_validation_issues(
                engine, product_type=body.productType, marketplace_id=body.marketplaceId,
                sku=body.sku, issues=result.get("issues") or [],
            )
        except Exception:
            pass
        prepared_attrs["fulfillment_availability"][0]["fulfillment_channel_code"] = retry_channel
        corrected_channel = retry_channel
        print(f"[listing-validate] fulfillment 90244, retrying with {retry_channel}")

    
    
    
    
    result = _downgrade_known_validation_preview_false_positives(result, prepared_attrs)
    
    issues_list = list(result.get("issues") or [])
    attrs = prepared_attrs or {}
    using_gtin_exemption = (
        isinstance(attrs.get("supplier_declared_has_product_identifier_exemption"), list)
        and any(
            isinstance(it, dict) and it.get("value") is True
            for it in attrs.get("supplier_declared_has_product_identifier_exemption", [])
        )
    )
    has_external_id = (
        isinstance(attrs.get("externally_assigned_product_identifier"), list)
        and any(
            isinstance(it, dict) and str(it.get("value") or "").strip()
            for it in attrs.get("externally_assigned_product_identifier", [])
        )
    )
    field_issues: Dict[str, List[Dict[str, Any]]] = {}
    for issue in issues_list:
        names = issue.get("attributeNames") if isinstance(issue.get("attributeNames"), list) else None
        raw_path = (names[0] if names else issue.get("attributeName")) or "_global"
        if str(issue.get("code") or "") == "8560" and using_gtin_exemption and not has_external_id:
            path = "_global"
        else:
            path = raw_path
        field_issues.setdefault(path, []).append({
            "code": issue.get("code"),
            "severity": issue.get("severity"),
            "message": issue.get("message"),
            "attributeNames": names or [],
        })

    _learn_required_from_issues(engine, body.productType, body.marketplaceId, issues_list)
    _maybe_refresh_schema_on_issues(engine, body.productType, body.marketplaceId, issues_list)
    try:
        sc.log_validation_issues(
            engine, product_type=body.productType, marketplace_id=body.marketplaceId,
            sku=body.sku, issues=issues_list,
        )
    except Exception as e:
        print(f"[listing] issue log skipped: {e}")

    result_ok = _listing_result_ok(result)
    
    
    
    if _missing_product_identity(prepared_attrs) and not any(
        str(i.get("code") or "") == "8560" for i in issues_list
    ):
        _identity_issue = {
            "code": "8560",
            "severity": "ERROR",
            "message": "商品身份缺失:请勾选「GTIN 豁免」,或填写 GTIN/UPC/EAN,或关联现有 ASIN(否则真提交会被 Amazon 以 8560 拒绝)。",
            "attributeNames": [],
        }
        issues_list.append(_identity_issue)
        field_issues.setdefault("_global", []).append(_identity_issue)
        result_ok = False
    record = None
    if not result_ok:
        record = _record_listing_history(
            engine,
            body=body,
            auth=auth,
            payload_body=payload_body,
            result=result,
            operation="VALIDATION_PREVIEW",
            store_names=_user_store_scope(current_user, db),
        )

    return ValidateOut(
        ok=result_ok,
        status=result.get("status"),
        sku=body.sku,
        submissionId=result.get("submissionId"),
        issues=issues_list,
        fieldIssues=field_issues,
        mode="VALIDATION_PREVIEW",
        sentPayload=payload_body,
        correctedFulfillmentChannel=corrected_channel,
        correctedImageLocators=(corrected_images or None) if result_ok else None,
        record=record,
    )


@router.post("/listing-validation-log")
def post_validation_log(
    body: ListingValidationLogIn,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """Record client-side validation failures without calling Amazon."""
    engine = get_db_engine()
    try:
        auth = _resolve_sp_auth_for_listing_request(engine, body, require_shop=True)
    except Exception as e:
        raise _spa_error_to_http(e)

    issues = body.issues or []
    payload_body = {
        "productType": body.productType,
        "requirements": "LISTING",
        "attributes": body.attributes or {},
    }
    operation = (body.mode or "LOCAL_VALIDATION").strip().upper() or "LOCAL_VALIDATION"
    result = {
        "ok": False,
        "status": "LOCAL_INVALID",
        "issues": issues,
        "source": "client",
    }
    record = _record_listing_history(
        engine,
        body=body,
        auth=auth,
        payload_body=payload_body,
        result=result,
        operation=operation[:40],
        store_names=_user_store_scope(current_user, db),
    )
    return {"ok": bool(record), "record": record}


@router.get("/amazon-categories", response_model=CategoriesOut)
def list_categories(_: User = Depends(_menu_dep)):
    """See the collaboration README for environment and data scope."""
    json_path = _CONFIG_DIR / "amazon_categories.json"
    if not json_path.exists():
        return CategoriesOut(ok=True, categories={})
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception as e:
        raise HTTPException(500, f"amazon_categories.json 解析失败: {e}")
    if not isinstance(data, dict):
        
        data = {"items": data}
    return CategoriesOut(ok=True, categories=data)




@router.get("/feishu-image")
def proxy_feishu_image(
    url: str = Query(..., min_length=10, description="飞书 drive 图片 URL(SSRF 防护:必须是 /open-apis/drive/v1/medias/*/download)"),
    token: Optional[str] = Query(None, description="JWT 兜底(<img src> 无法塞 Authorization 头时用)"),
    authorization: Optional[str] = Header(None),
    authorized_token: Optional[str] = Cookie(None, alias="authorized-token"),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    
    jwt = _jwt_from_auth_inputs(token, authorization, authorized_token)
    if not jwt:
        raise HTTPException(401, "未登录")
    _require_listing_image_user(jwt, db)
    try:
        cached_url = image_cdn.ensure_display_image_url(
            get_db_engine(),
            url,
            image_kind="feishu_image_proxy",
        )
        return RedirectResponse(cached_url, status_code=302, headers={"Cache-Control": "private, max-age=86400"})
    except Exception as e:
        raise HTTPException(502, detail=f"Image cache failed: {e}")


@router.get("/img")
def serve_bed_image_with_local_backup(
    u: str = Query(..., description="图床原始URL或受控本地商品图URL"),
    size: str = Query("full", pattern="^(full|thumb)$"),
):
    """公开商品图优先本地原图/缩略图；缺失时302回原地址，不查询数据库或上传。"""
    from listing.services.image_proxy import assert_allowed_public_image_url, ImageProxyError
    from listing.services.image_local_backup import is_bed_host, resolve_local_backup_file
    from local_image_store import find_source, image_info, is_local_product_url, local_product_path, thumbnail
    native = is_local_product_url(u)
    if native:
        local = local_product_path(u, verify=True)
        if local is None:
            raise HTTPException(404, "本地图片不存在或校验失败")
    else:
        try:
            parsed = assert_allowed_public_image_url(u)
        except ImageProxyError as e:
            raise HTTPException(e.status_code, str(e))
        from listing.services.image_cos import is_cos_url
        if not (is_bed_host(parsed.hostname) or is_cos_url(u)):
            raise HTTPException(400, "仅支持图床或本地商品图")
        local = find_source(u, verify=True) or resolve_local_backup_file(u)
    if local is not None:
        try:
            _, mime, _, _ = image_info(local)
            if size == "thumb":
                
                
                try:
                    local = thumbnail(local)
                    mime = "image/jpeg"
                except (OSError, ValueError):
                    pass
            return FileResponse(str(local), media_type=mime, headers={
                "Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff",
            })
        except (OSError, ValueError):
            pass
    if native:
        raise HTTPException(404, "本地图片不可读")
    return RedirectResponse(u, status_code=302, headers={"Cache-Control": "public, max-age=300"})


@router.get("/image-cache/{cache_key}")
def cached_listing_image(
    cache_key: str,
    download: int = Query(0, description="=1 时作为附件下载;默认内联展示"),
    token: Optional[str] = Query(None, description="JWT 兜底(<img src> 无法塞 Authorization 头时用)"),
    authorization: Optional[str] = Header(None),
    authorized_token: Optional[str] = Cookie(None, alias="authorized-token"),
    db: Session = Depends(get_db),
):
    jwt = _jwt_from_auth_inputs(token, authorization, authorized_token)
    if not jwt:
        raise HTTPException(401, "未登录")
    _require_listing_image_user(jwt, db)
    row = image_cdn.get_db_cached_image(get_db_engine(), cache_key)
    if not row:
        raise HTTPException(404, "图片缓存不存在")
    content_type = str(row.get("content_type") or "application/octet-stream")
    headers = {"Cache-Control": "private, max-age=86400"}
    if download == 1:
        from listing.services.image_proxy import content_disposition_attachment
        filename = str(row.get("file_name") or f"{cache_key}.jpg")
        headers["Content-Disposition"] = content_disposition_attachment(filename)
    return Response(content=row.get("image_blob") or b"", media_type=content_type, headers=headers)


_ZIP_IMAGE_EXT_BY_CONTENT_TYPE = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
    "image/bmp": "bmp",
}


def _safe_zip_component(value: Any, fallback: str) -> str:
    text = str(value or "").strip() or fallback
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", text)
    text = re.sub(r"\s+", " ", text).strip(". ")[:80]
    return text or fallback


def _zip_image_extension(content_type: str) -> str:
    base = str(content_type or "").split(";", 1)[0].strip().lower()
    return _ZIP_IMAGE_EXT_BY_CONTENT_TYPE.get(base, "jpg")


def _load_listing_image_for_zip(url: str) -> tuple[str, bytes]:
    from listing.services.image_proxy import load_public_image_for_download
    from local_image_store import is_local_product_url, read_local_product_image
    if is_local_product_url(url):
        return read_local_product_image(url, max_bytes=30 * 1024 * 1024)

    source_url = url
    if fsl._is_allowed_feishu_image_url(url):
        source_url = image_cdn.ensure_display_image_url(
            get_db_engine(),
            url,
            image_kind="image_zip_download",
        )
    if source_url.startswith(image_cdn.DB_IMAGE_CACHE_PREFIX):
        cache_key = unquote(source_url.rsplit("/", 1)[-1])
        row = image_cdn.get_db_cached_image(get_db_engine(), cache_key)
        if not row:
            raise HTTPException(404, "图片缓存不存在")
        return str(row.get("content_type") or "application/octet-stream"), row.get("image_blob") or b""
    return load_public_image_for_download(source_url)


def _build_image_zip_package(
    images: List[Dict[str, Any]],
    *,
    sku: str = "",
    downloader=_load_listing_image_for_zip,
) -> bytes:
    if not isinstance(images, list) or not images:
        raise ValueError("暂无可下载图片")

    sku_part = _safe_zip_component(sku, "listing-images")
    seen_urls: set[str] = set()
    group_counts: Dict[str, int] = {}
    success_count = 0
    errors: list[str] = []
    out = io.BytesIO()

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for image in images[:80]:
            if not isinstance(image, dict):
                continue
            url = str(image.get("url") or "").strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            group = _safe_zip_component(image.get("group") or "artwork", "artwork").lower()
            try:
                content_type, buf = downloader(url)
            except Exception as exc:
                errors.append(f"{url} -> {exc}")
                continue
            if not buf:
                errors.append(f"{url} -> empty image")
                continue
            group_counts[group] = group_counts.get(group, 0) + 1
            index = group_counts[group]
            ext = _zip_image_extension(content_type)
            
            
            zf.writestr(f"{sku_part}-{group}-{index:02d}.{ext}", buf)
            success_count += 1
        if errors:
            zf.writestr("download-errors.txt", "\n".join(errors))

    if success_count == 0:
        raise ValueError("图片下载失败,未生成压缩包")
    return out.getvalue()


MAX_ZIP_BATCH_SKUS = 40          
MAX_ZIP_BATCH_IMAGES = 300       



MAX_ZIP_BATCH_BYTES = 220 * 1024 * 1024


def _build_batch_image_zip(engine, skus: List[str], *,
                           downloader=_load_listing_image_for_zip) -> tuple[bytes, Dict[str, Any]]:
    """多个 SKU 打一个包,**每个 SKU 一个文件夹**,解压出来就是按品分好的。

    ★ 没有图的 SKU 不算失败:美工还没出图是常态。它们进包里的 说明.txt,
      让运营一眼知道「这几个没下到,是因为还没出图」,而不是以为下载坏了。
    """
    from listing.queries import fetch_artwork_image_urls

    ok_files = 0
    ok_bytes = 0
    no_image: List[str] = []
    errors: List[str] = []
    skipped: List[str] = []
    per_sku: Dict[str, int] = {}
    out = io.BytesIO()

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for sku in skus:
            if ok_files >= MAX_ZIP_BATCH_IMAGES or ok_bytes >= MAX_ZIP_BATCH_BYTES:
                skipped.append(sku)
                continue          
            try:
                urls = fetch_artwork_image_urls(engine, sku)
            except Exception as exc:                              # noqa: BLE001
                errors.append(f"{sku} 取图失败: {exc}")
                continue
            if not urls:
                no_image.append(sku)
                continue
            folder = _safe_zip_component(sku, "sku")
            n = 0
            for url in urls:
                if ok_files >= MAX_ZIP_BATCH_IMAGES or ok_bytes >= MAX_ZIP_BATCH_BYTES:
                    break
                try:
                    content_type, buf = downloader(url)
                except Exception as exc:                          # noqa: BLE001
                    errors.append(f"{sku} {url} -> {exc}")
                    continue
                if not buf:
                    errors.append(f"{sku} {url} -> 空图")
                    continue
                n += 1
                ok_files += 1
                ok_bytes += len(buf)
                zf.writestr(f"{folder}/{folder}-{n:02d}.{_zip_image_extension(content_type)}", buf)
            if n:
                per_sku[sku] = n

        notes = [f"打包 {len(per_sku)} 个 SKU,共 {ok_files} 张图,约 {ok_bytes // 1024 // 1024} MB。"]
        if no_image:
            notes.append("")
            notes.append(f"下面 {len(no_image)} 个 SKU 还没有美工图(不是下载失败,是还没出图):")
            notes += [f"  {s}" for s in no_image]
        if skipped:
            notes.append("")
            notes.append(f"★ 到了单次上限({MAX_ZIP_BATCH_IMAGES} 张 / "
                         f"{MAX_ZIP_BATCH_BYTES // 1024 // 1024}MB),下面 {len(skipped)} 个没打进来,"
                         f"请再勾一次单独下载:")
            notes += [f"  {s}" for s in skipped]
        if errors:
            notes.append("")
            notes.append("下载出错的:")
            notes += [f"  {e}" for e in errors[:80]]
        zf.writestr("说明.txt", "\n".join(notes))

    if ok_files == 0:
        raise ValueError("勾选的 SKU 都还没有美工图,没生成压缩包")
    return out.getvalue(), {"skus": len(per_sku), "images": ok_files,
                            "mb": ok_bytes // 1024 // 1024,
                            "noImage": no_image, "skipped": skipped, "errors": len(errors)}


@router.post("/image-zip-batch")
def image_zip_batch(body: ImageZipBatchIn, _: User = Depends(_menu_dep)):
    """产品列表勾选后一键下载图包。每个 SKU 一个文件夹,附 说明.txt 交代哪些没图。"""
    skus, seen = [], set()
    for s in (body.skus or []):
        v = str(s or "").strip()
        if v and v not in seen:
            seen.add(v)
            skus.append(v)
    if not skus:
        raise HTTPException(400, "没有勾选 SKU")
    if len(skus) > MAX_ZIP_BATCH_SKUS:
        raise HTTPException(400, f"一次最多 {MAX_ZIP_BATCH_SKUS} 个 SKU,当前 {len(skus)} 个,请分批下载")

    try:
        content, stat = _build_batch_image_zip(get_db_engine(), skus)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:                                      # noqa: BLE001
        raise HTTPException(502, detail=f"图片压缩包生成失败: {exc}")

    from listing.services.image_proxy import content_disposition_attachment

    filename = f"图片包-{len(skus)}个SKU-{stat['images']}张.zip"
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Cache-Control": "private, max-age=0",
            "Content-Disposition": content_disposition_attachment(filename),
            
            "X-Zip-Stat": json.dumps(stat, ensure_ascii=False),
        },
    )


@router.post("/image-zip-download")
def image_zip_download(body: ImageZipDownloadIn, _: User = Depends(_menu_dep)):
    try:
        content = _build_image_zip_package(body.images, sku=body.sku or "")
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, detail=f"图片压缩包生成失败: {exc}")

    from listing.services.image_proxy import content_disposition_attachment

    filename = f"{_safe_zip_component(body.sku, 'listing-images')}-图片包.zip"
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Cache-Control": "private, max-age=0",
            "Content-Disposition": content_disposition_attachment(filename),
        },
    )


@router.get("/image-download")
def image_download(
    url: str = Query(..., min_length=10, description="公网图片 URL(SSRF 守卫:必须 http/https + 非私网)"),
    download: int = Query(0, description="=1 时作为附件下载;默认作为 <img> 内联展示代理"),
    token: Optional[str] = Query(None, description="JWT 兜底(下载链接没法塞 Authorization 头)"),
    authorization: Optional[str] = Header(None),
    authorized_token: Optional[str] = Cookie(None, alias="authorized-token"),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    
    jwt = _jwt_from_auth_inputs(token, authorization, authorized_token)
    if not jwt:
        raise HTTPException(401, "未登录")
    _require_listing_image_user(jwt, db)

    
    from listing.services.image_proxy import (
        ImageProxyError, load_public_image_for_download,
        safe_download_filename, content_disposition_attachment,
    )
    try:
        source_url = url
        from local_image_store import is_local_product_url, read_local_product_image
        if is_local_product_url(url):
            content_type, buf = read_local_product_image(url, max_bytes=30 * 1024 * 1024)
        elif fsl._is_allowed_feishu_image_url(url):
            source_url = image_cdn.ensure_display_image_url(
                get_db_engine(),
                url,
                image_kind="image_download",
            )
            if source_url.startswith(image_cdn.DB_IMAGE_CACHE_PREFIX):
                cache_key = unquote(source_url.rsplit("/", 1)[-1])
                row = image_cdn.get_db_cached_image(get_db_engine(), cache_key)
                if not row:
                    raise HTTPException(404, "图片缓存不存在")
                content_type = str(row.get("content_type") or "application/octet-stream")
                buf = row.get("image_blob") or b""
            else:
                content_type, buf = load_public_image_for_download(source_url)
        else:
            content_type, buf = load_public_image_for_download(source_url)
    except (ImageProxyError, fsl.FeishuImageError) as e:
        raise HTTPException(e.status_code, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, detail=f"Image download proxy failed: {e}")

    headers = {"Cache-Control": "private, max-age=86400"}
    if download == 1:
        filename = safe_download_filename(url, content_type)
        headers["Content-Disposition"] = content_disposition_attachment(filename)
    return Response(
        content=buf,
        media_type=content_type,
        headers=headers,
    )




@router.get("/artwork-ai-images/{set_id}/{role}")
def artwork_ai_image(
    set_id: int,
    role: str,
    download: int = Query(0, description="=1 to return as attachment"),
    token: Optional[str] = Query(None, description="JWT fallback for image tags"),
    authorization: Optional[str] = Header(None),
    authorized_token: Optional[str] = Cookie(None, alias="authorized-token"),
    db: Session = Depends(get_db),
):
    jwt = _jwt_from_auth_inputs(token, authorization, authorized_token)
    if not jwt:
        raise HTTPException(401, "Not authenticated")
    current_user = _require_artwork_image_user(jwt, db)
    image_set = ai_sets._image_set_or_404(db, set_id)
    _assert_artwork_ai_set_business_line(current_user, db, image_set)
    ai_sets.assert_ai_set_visible_to_artwork_user(db, current_user, image_set)
    content_type, buf = ai_sets.load_ai_image_bytes(db, image_set, role)

    headers = {"Cache-Control": "private, max-age=86400"}
    if download == 1:
        from listing.services.image_proxy import content_disposition_attachment

        sku_part = _safe_zip_component(getattr(image_set, "sku", ""), str(set_id))
        role_part = _safe_zip_component(role, "image")
        filename = f"{sku_part}-{role_part}.{_zip_image_extension(content_type)}"
        headers["Content-Disposition"] = content_disposition_attachment(filename)
    return Response(content=buf, media_type=content_type, headers=headers)


@router.get("/artwork-ai-image-sets/{set_id}/zip")
def artwork_ai_image_set_zip(
    set_id: int,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    image_set = ai_sets._image_set_or_404(db, set_id)
    _assert_artwork_ai_set_business_line(current_user, db, image_set)
    ai_sets.assert_ai_set_visible_to_artwork_user(db, current_user, image_set)
    content = ai_sets.build_ai_set_zip(db, image_set)

    from listing.services.image_proxy import content_disposition_attachment

    sku_part = _safe_zip_component(getattr(image_set, "sku", ""), str(set_id))
    filename = f"{sku_part}-AI-generated-set.zip"
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Cache-Control": "private, max-age=0",
            "Content-Disposition": content_disposition_attachment(filename),
        },
    )


@router.get("/artwork-ai-workbench-input/{sku}", response_model=ArtworkWorkbenchInputOut)
def artwork_ai_workbench_input(
    sku: str,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    sku_value = (sku or "").strip()
    if not sku_value:
        raise HTTPException(422, "sku cannot be blank")
    _assert_artwork_sku_business_line(current_user, db, [sku_value])
    row = q.fetch_product_detail(get_db_engine(), sku_value)
    if not row:
        raise HTTPException(404, f"SKU '{sku_value}' not found")
    ai_sets.assert_ai_set_visible_to_artwork_user(
        db,
        current_user,
        SimpleNamespace(sku=sku_value),
    )
    return ai_sets.build_workbench_input_payload(row)



MAX_COMBO_REFERENCE = 6


@router.get("/artwork-group-drawdev-input/{group_id}", response_model=ArtworkGroupDrawdevInputOut)
def artwork_group_drawdev_input(
    group_id: int,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    try:
        group = ag.get_group(get_db_engine(), int(group_id))
    except LookupError:
        raise HTTPException(404, f"作图关联组 {group_id} 不存在")

    members = [s for s in (group.get("skus") or []) if s]
    if not members:
        raise HTTPException(404, f"作图关联组 {group_id} 无成员")
    _assert_artwork_sku_business_line(current_user, db, members)
    rep_sku, ref_skus = members[0], members[1:MAX_COMBO_REFERENCE + 1]

    ai_sets.assert_ai_set_visible_to_artwork_user(
        db,
        current_user,
        SimpleNamespace(sku=rep_sku),
    )

    rows = q.fetch_product_details_batch(get_db_engine(), [rep_sku, *ref_skus])
    rep_row = rows.get(rep_sku)
    if not rep_row:
        raise HTTPException(404, f"SKU '{rep_sku}' not found")

    rep_payload = ai_sets.build_workbench_input_payload(rep_row)
    reference_images = []
    for ref_sku in ref_skus:
        ref_row = rows.get(ref_sku)
        if not ref_row:
            continue
        try:
            ai_sets.assert_ai_set_visible_to_artwork_user(
                db,
                current_user,
                SimpleNamespace(sku=ref_sku),
            )
        except HTTPException:
            continue
        ref_image = ai_sets.build_workbench_input_payload(ref_row).get("mainImage")
        if ref_image:
            reference_images.append(ref_image)

    return {
        "sku": rep_payload["sku"],
        "productName": rep_payload["productName"],
        "dimensions": rep_payload["dimensions"],
        "competitorUrl": rep_payload["competitorUrl"],
        "mainImage": rep_payload["mainImage"],
        "referenceImages": reference_images,
    }


@router.post("/feishu-batch", response_model=FeishuBatchOut)
def feishu_batch(body: FeishuBatchIn, _: User = Depends(_menu_dep)):
    """See the collaboration README for environment and data scope."""
    skus = [str(s).strip() for s in (body.skus or []) if s and str(s).strip()]
    skus = list(dict.fromkeys(skus))[:200]  
    if not skus:
        return FeishuBatchOut(items={}, missing=[])
    rows = q.fetch_feishu_batch_by_skus(get_db_engine(), skus)
    missing = [s for s in skus if s not in rows]
    return FeishuBatchOut(items=rows, missing=missing)


def _artwork_main_image(row: dict, engine: Any = None) -> Optional[str]:
    """美工卡片展示用主图:优先 productList.pic_url,再 fallback 飞书「主图图片」。

    fs_main_images 是商品主图的飞书来源,仅用于卡片封面,不能作为出图完成依据。
    防御:偶尔会双层编码 '"[\"https://..."]"',递归解包最多 3 层。
    """
    main_url = row.get("fs_image_link") if _is_display_image_url(row.get("fs_image_link")) else None
    if not main_url:
        main_url = row.get("pl_pic_url") if _is_display_image_url(row.get("pl_pic_url")) else None
    if main_url:
        return main_url
    raw = row.get("fs_main_images")
    if raw and isinstance(raw, str):
        cur: Any = raw
        for _ in range(3):
            if not isinstance(cur, str) or not cur or cur[0] not in ('[', '"'):
                break
            try:
                cur = json.loads(cur)
            except Exception:
                break
        if isinstance(cur, list) and cur:
            first = cur[0]
            if isinstance(first, str):
                return first if _is_display_image_url(first) else None
            if isinstance(first, dict):
                v = first.get("url") or first.get("tmp_url") or first.get("text")
                if isinstance(v, str):
                    return v if _is_display_image_url(v) else None
        elif isinstance(cur, str):
            return cur if _is_display_image_url(cur) else None
    return None


def _artwork_fallback_image(row: dict, main_image: Optional[str], engine: Any = None) -> Optional[str]:
    main_key = _image_url_key(main_image)
    for url in _image_urls_from_value(row.get("fs_main_images")):
        if url and _image_url_key(url) != main_key:
            return url
    return None


def _artwork_delivery_urls(row: dict, engine: Any = None) -> list[str]:
    
    
    bed_urls = _image_urls_from_value(row.get("fs_content_images_bed"))
    content_urls = _image_urls_from_value(row.get("fs_content_images"))
    return _unique_image_urls(
        bed_urls or content_urls,
        exclude={_image_url_key(row.get("pl_pic_url"))},
    )


def _artwork_family_member_detail(row: dict) -> dict:
    """组合/变体卡里的子 SKU 资料,字段对齐前端作图资料块。"""

    def pick(*keys: str) -> Any:
        for key in keys:
            value = row.get(key)
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value
        return None

    def truthy(value: Any) -> bool:
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "y", "done", "completed", "已完成", "已出图"}
        return bool(value)

    try:
        required_sets = q.sets_num(pick("artwork_required_sets", "artworkRequiredSets", "requiredSets"))
    except (TypeError, ValueError):
        required_sets = 1

    revision_pending = (pick("task_status") == "revision_pending"
                        or truthy(pick("isRevisionPending")))
    completed_sets = float(pick("image_completed_sets", "imageCompletedSets", "completedSets") or 0)
    primary_supplier, _ = _primary_supplier_from_quote(
        pick("supplier_quote", "supplierQuote"), pick("supplier_name", "supplierName")
    )
    supplier_links = [
        {"label": "采购链接", "url": pick("purchase_url", "purchaseUrl")},
        {"label": "供应商链接", "url": pick("supplier_url1", "supplierUrl1")},
    ]
    for i, url in enumerate((primary_supplier or {}).get("productUrls") or [], start=1):
        supplier_links.append({"label": f"供应商商品链接 {i}", "url": url})

    amazon_links = [
        {"label": "亚马逊竞品 1", "url": pick("amazon_ref1", "amazonRef1")},
        {"label": "亚马逊竞品 2", "url": pick("amazon_ref2", "amazonRef2")},
        {"label": "亚马逊竞品 3", "url": pick("amazon_ref3", "amazonRef3")},
    ]

    return {
        "sku": pick("sku"),
        "productName": pick("productName", "fs_product_name", "pl_product_name"),
        "developer": pick("developer"),
        "supplierName": (primary_supplier or {}).get("supplierName") or pick("supplier_name", "supplierName"),
        "supplierLinks": _unique_labeled_links(supplier_links),
        "amazonLinks": _unique_labeled_links(amazon_links),
        "competitorAsin": pick("competitor_asin", "competitorAsin"),
        "purchaseNotes": (
            str(
                pick("purchase_notes", "purchaseNotes", "purchase_remark", "purchaseRemark")
                or ((primary_supplier or {}).get("remark") if primary_supplier else "")
                or ""
            ).strip()
            or None
        ),
        "artworkNote": (str(pick("artwork_note", "artworkNote") or "").strip() or None),
        "imageLanguage": (str(pick("image_language", "imageLanguage") or "").strip() or None),
        "requiredSets": required_sets,
        "artworkRequiredSets": required_sets,
        "artworkWorkload": pick("artworkWorkload") or public_workload(pick("artwork_source_json"), required_sets),
        "imageCompletedSets": completed_sets,
        "isRevisionPending": revision_pending,
        "pendingSets": max(0, required_sets - completed_sets) if revision_pending else 0,
        "isDone": not revision_pending and truthy(pick("artwork_done_state", "isDone")),
    }


def _artwork_row_to_item(r: dict, engine: Any) -> "ArtworkSkuItem":
    """把 search_artwork_skus 的一行(同款变体/单品卡)装配成 ArtworkSkuItem。
    图片/链接装配较重,只对「当页」行调用(见 list_artwork_skus 的分页改造)。"""
    main_img = _artwork_main_image(r, engine)
    fallback_img = _artwork_fallback_image(r, main_img, engine)
    artwork_urls = _artwork_delivery_urls(r, engine)
    primary_supplier, _ = _primary_supplier_from_quote(
        r.get("supplier_quote"), r.get("supplier_name")
    )
    supplier_links = [
        {"label": "采购链接", "url": r.get("purchase_url")},
        {"label": "供应商链接", "url": r.get("supplier_url1")},
    ]
    for i, url in enumerate((primary_supplier or {}).get("productUrls") or [], start=1):
        supplier_links.append({"label": f"供应商商品链接 {i}", "url": url})
    amazon_links = [
        {"label": "亚马逊竞品 1", "url": r.get("amazon_ref1")},
        {"label": "亚马逊竞品 2", "url": r.get("amazon_ref2")},
        {"label": "亚马逊竞品 3", "url": r.get("amazon_ref3")},
    ]
    
    
    
    combo_child_mats = r.get("combo_child_materials") or []
    combo_supplier_names: list[str] = []
    combo_notes: list[str] = []
    combo_competitor_asin = None
    for cm in combo_child_mats:
        tag = " · ".join(dict.fromkeys(
            str(cm.get(key) or "").strip() for key in ("sku", "product_name") if str(cm.get(key) or "").strip()
        ))
        child_supplier, _ = _primary_supplier_from_quote(cm.get("supplier_quote"), cm.get("supplier_name"))
        if cm.get("purchase_url"):
            supplier_links.append({"label": f"采购·{tag}", "url": cm.get("purchase_url")})
        if cm.get("supplier_url1"):
            supplier_links.append({"label": f"供应商·{tag}", "url": cm.get("supplier_url1")})
        for url in (child_supplier or {}).get("productUrls") or []:
            supplier_links.append({"label": f"供应商·{tag}", "url": url})
        for j, ak in enumerate(("amazon_ref1", "amazon_ref2", "amazon_ref3"), start=1):
            if cm.get(ak):
                amazon_links.append({"label": f"竞品·{tag} {j}", "url": cm.get(ak)})
        sn = str((child_supplier or {}).get("supplierName") or cm.get("supplier_name") or "").strip()
        if sn and sn not in combo_supplier_names:
            combo_supplier_names.append(sn)
        if not combo_competitor_asin and str(cm.get("competitor_asin") or "").strip():
            combo_competitor_asin = str(cm.get("competitor_asin")).strip()
        note = str(cm.get("purchase_notes") or (child_supplier or {}).get("remark") or "").strip()
        if note:
            combo_notes.append(f"{tag}: {note}")
    has_artwork_attachment = bool(artwork_urls)
    revision_pending = r.get("task_status") == "revision_pending"
    is_done = not revision_pending and bool(int(r.get("artwork_done_state") or 0))
    
    if revision_pending:
        done_reason = "新增作图需求待完成"
    elif has_artwork_attachment:
        done_reason = "图片内容已上传"
    elif is_done:
        done_reason = "有完成记录,暂无图床链接"
    else:
        done_reason = ""
    image_status = r.get("image_status")
    if revision_pending:
        image_status = "待改图"
    if is_done and not has_artwork_attachment:
        image_status = "已完成·无图床"
    return ArtworkSkuItem(
        sku=r["sku"],
        bizLine=r.get("bizLine", ""),
        bizLineLabel=r.get("bizLineLabel", ""),
        designer=r.get("designer"),
        developer=r.get("developer"),
        productName=r.get("fs_product_name") or r.get("pl_product_name"),
        mainImage=main_img,
        fallbackImage=fallback_img,
        artworkImages=artwork_urls,
        supplierName=(
            (primary_supplier or {}).get("supplierName")
            or r.get("supplier_name")
            or (" / ".join(combo_supplier_names) if combo_supplier_names else None)
        ),
        supplierLinks=_unique_labeled_links(supplier_links),
        amazonLinks=_unique_labeled_links(amazon_links),
        competitorAsin=r.get("competitor_asin") or combo_competitor_asin,
        
        
        purchaseNotes=(
            str(
                r.get("purchase_remark")
                or r.get("purchase_notes")
                or ((primary_supplier or {}).get("remark") if primary_supplier else "")
                or ("\n".join(combo_notes) if combo_notes else "")
                or ""
            ).strip()
            or None
        ),
        artworkNote=(str(r.get("artwork_note") or "").strip() or None),
        imageLanguage=(str(r.get("image_language") or "").strip() or None),
        noteImages=list(r.get("note_ref_images") or []),
        assignedAt=_ts_to_iso(r.get("assigned_at")),
        createdAt=_ts_to_local_iso(r.get("sku_create_time")),
        imageStatus=image_status,
        copyStatus=r.get("copy_status"),
        imageUploadedAt=_ts_to_iso(r.get("image_uploaded_at")) if is_done or revision_pending else None,
        revisedAt=_ts_to_iso(r.get("revised_at")) if is_done or revision_pending else None,
        imageCompletedSets=float(r.get("image_completed_sets") or 0) if is_done or revision_pending else 0,
        isRevisionPending=revision_pending,
        pendingSets=(float(r.get("artwork_remaining_sets") or 0) if revision_pending else 0),
        artworkRequiredSets=q.sets_num(r.get("artwork_required_sets")),
        artworkWorkload=public_workload(r.get("artwork_source_json"), r.get("artwork_required_sets")),
        artworkImageSets=q.sets_num(r.get("artwork_required_sets")),
        recordId=r.get("record_id"),
        isDone=is_done,
        doneReason=done_reason,
        familySkuCount=int(r.get("family_sku_count") or 1),
        familyMembers=[
            _artwork_family_member_detail(member)
            for member in (r.get("family_members") or [])
        ],
        isComboFamily=bool(int(r.get("family_is_combo") or 0)),
        arrived=bool(r.get("arrived")),
        schedTier=int(r.get("sched_tier") if r.get("sched_tier") is not None else 3),
    )








_ARTWORK_SKUS_MAX_INFLIGHT = int(os.environ.get("ARTWORK_SKUS_MAX_INFLIGHT", "4"))
_artwork_skus_inflight: Dict[int, int] = {}
_artwork_skus_inflight_lock = threading.Lock()


@contextmanager
def _artwork_skus_slot(uid: int):
    """进程内每用户在飞并发上限;超限抛 429。0/负 = 不限。"""
    if _ARTWORK_SKUS_MAX_INFLIGHT <= 0:
        yield
        return
    with _artwork_skus_inflight_lock:
        cur = _artwork_skus_inflight.get(uid, 0)
        if cur >= _ARTWORK_SKUS_MAX_INFLIGHT:
            raise HTTPException(status_code=429, detail="美工列表请求过于频繁,请稍候重试")
        _artwork_skus_inflight[uid] = cur + 1
    try:
        yield
    finally:
        with _artwork_skus_inflight_lock:
            n = _artwork_skus_inflight.get(uid, 0) - 1
            if n <= 0:
                _artwork_skus_inflight.pop(uid, None)
            else:
                _artwork_skus_inflight[uid] = n


def _candidate_sets_total(candidates: Sequence[tuple]) -> float:
    """See the collaboration README for environment and data scope."""
    total = 0.0
    for cand in candidates:
        kind, payload = cand[4], cand[5]
        raw = (payload or {}).get(
            "artworkRequiredSets" if kind == "group" else "artwork_required_sets"
        )
        if kind == "group" and payload.get("isRevisionPending"):
            raw = payload.get("pendingSets", 0)
        elif kind == "row" and payload.get("task_status") == "revision_pending":
            raw = payload.get("artwork_remaining_sets", 0)
        total += float(q.sets_num(raw))
    return float(q.sets_num(total))


@router.get("/artwork-skus", response_model=ArtworkSkuListOut)
def list_artwork_skus(
    designer: str = Query("", description="按美工精确过滤"),
    search: str = Query("", description="SKU / 品名 模糊匹配"),
    status: str = Query("all", description="all/pending/done"),
    sort: str = Query("newest", description="newest/oldest=按分派时间倒/正序(历史行为);created_desc/created_asc=按商品创建时间倒/正序"),
    date_field: str = Query("", alias="dateField", description="created/assigned;空=不按日期过滤"),
    date_from: str = Query("", alias="dateFrom", pattern=r"^(\d{4}-\d{2}-\d{2})?$", description="起始日 YYYY-MM-DD(含)"),
    date_to: str = Query("", alias="dateTo", pattern=r"^(\d{4}-\d{2}-\d{2})?$", description="截止日 YYYY-MM-DD(含)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(24, ge=1, le=200, alias="pageSize"),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """每用户在飞并发上限的薄包装(见 _artwork_skus_slot),命中即 429;放行则走真实现。"""
    uid = int(getattr(current_user, "id", 0) or 0)
    with _artwork_skus_slot(uid):
        return _list_artwork_skus_impl(
            designer=designer, search=search, status=status, sort=sort,
            date_field=date_field, date_from=date_from, date_to=date_to,
            page=page, page_size=page_size, current_user=current_user, db=db,
            business_line=business_line,
        )


def _list_artwork_skus_impl(
    *,
    designer: str,
    search: str,
    status: str,
    sort: str,
    date_field: str,
    date_from: str,
    date_to: str,
    page: int,
    page_size: int,
    current_user: User,
    db: Session,
    business_line: str = "",
):
    """See the collaboration README for environment and data scope."""
    if not _has_artwork_manager_scope(current_user):
        designer = _resolve_artwork_view_designer(current_user, designer, db)
    business_line = _resolve_artwork_business_line(current_user, business_line, db, designer=designer)
    engine = get_db_engine()
    
    
    from listing.services import artwork_dashboard as _ad, artwork_review_status
    sort_raw = (sort or "").strip().lower()
    sort_norm = "oldest" if sort_raw in ("oldest", "created_asc", "asc") else "newest"
    
    
    sort_by_created = sort_raw in ("created_desc", "created_asc")
    
    
    date_field_norm = (date_field or "").strip().lower()
    if date_field_norm not in ("created", "assigned"):
        date_field_norm = ""
    date_lo = (date_from or "").strip()
    date_hi = (date_to or "").strip() or date_lo
    date_active = bool(date_field_norm) and bool(date_lo)
    cache_key = "" if search.strip() else f"{designer}|{status}|{sort_norm}|{int(sort_by_created)}|{page}|{page_size}|{date_field_norm}|{date_lo}|{date_hi}|{business_line}"
    if cache_key:
        cached = _ad.get_cached_artwork_skus(cache_key)
        if cached is not None:
            from listing.services.local_image_display import register_page
            register_page(engine, cached)
            return ai_sets.overlay_ai_image_sets(artwork_review_status.overlay(cached, db), db)
    res = q.search_artwork_skus(
        engine,
        designer=designer, search=search, status="all", sort=sort_norm, page=1, page_size=4000,
        business_line=business_line,
    )
    
    
    
    raw_rows = res["items"]
    grouped = ag.grouped_skus(engine, [r["sku"] for r in raw_rows])
    
    candidates: List[tuple] = []
    for r in raw_rows:
        if r["sku"] in grouped:
            continue
        candidates.append((
            _ts_to_iso(r.get("assigned_at")) or "",
            _ts_to_local_iso(r.get("sku_create_time")) or "",
            r["sku"],
            bool(int(r.get("artwork_done_state") or 0)),
            "row",
            r,
        ))
    if designer:
        for gd in ag.build_designer_items(engine, designer=designer, search=search):
            candidates.append((
                gd.get("assignedAt") or "",
                gd.get("createdAt") or "",
                gd.get("sku") or "",
                bool(gd.get("isDone")),
                "group",
                gd,
            ))
    
    scoped_candidates = []
    for candidate in candidates:
        payload = candidate[5]
        members = payload.get("familyMembers") or payload.get("family_members") or []
        line = biz_line_of_skus([candidate[2], *(m.get("sku") for m in members)])
        payload["bizLine"] = line
        payload["bizLineLabel"] = "跨线待核对" if line == "mixed" else BIZ_LINE_LABELS[line]
        if (not business_line or line == business_line
                or (line == "mixed" and not designer and _has_artwork_manager_scope(current_user))):
            scoped_candidates.append(candidate)
    candidates = scoped_candidates
    
    
    
    _cand_all_skus: List[str] = []
    for _a, _c, _s, _d, _k, _pl in candidates:
        if _s:
            _cand_all_skus.append(_s)
        for _mem in (_pl.get("familyMembers") or []):
            if isinstance(_mem, dict) and _mem.get("sku"):
                _cand_all_skus.append(_mem["sku"])
    try:
        with engine.connect() as _acc:
            _arrived_set = q._arrived_skus(_acc, _cand_all_skus)
    except Exception:  # noqa: BLE001  到货只是排序加成,查不动不拖垮列表
        _arrived_set = set()
    for _a, _c, _s, _d, _k, _pl in candidates:
        _is_arr = (_s in _arrived_set) or any(
            isinstance(m, dict) and m.get("sku") in _arrived_set
            for m in (_pl.get("familyMembers") or [])
        )
        _pl["arrived"] = bool(_pl.get("arrived")) or _is_arr

    status_norm = (status or "all").strip().lower()
    
    
    full_items = list(candidates)
    full_done = [c for c in candidates if c[3]]
    full_notdone = [c for c in candidates if not c[3]]
    if date_active:
        di = 1 if date_field_norm == "created" else 0
        latest_items = [c for c in full_notdone if _artwork_date_in_range(c[di], date_lo, date_hi)]
    else:
        latest_items = list(full_notdone)
    if status_norm == "done":
        candidates = full_done
    elif status_norm == "pending":
        candidates = list(full_notdone)
    elif status_norm in ("assigned", "latest", "recent"):
        candidates = latest_items
    else:  
        candidates = list(full_items)
    _sort_idx = 1 if sort_by_created else 0  
    candidates.sort(key=lambda c: (c[_sort_idx], c[2]), reverse=sort_norm != "oldest")
    
    
    candidates.sort(key=lambda c: 0 if (c[5].get("arrived") and not c[3]) else 1)
    
    
    
    
    
    
    def _cand_tier(c) -> int:
        
        
        
        
        if c[3]:
            return 9        
        pl = c[5] or {}
        v = pl.get("sched_tier", pl.get("schedTier", 3))
        try:
            return int(v)
        except (TypeError, ValueError):
            return 3

    candidates.sort(key=_cand_tier)
    total = len(candidates)
    start = (page - 1) * page_size
    page_candidates = candidates[start:start + page_size]
    
    
    combo_parent_skus = [
        payload["sku"]
        for _a, _c, _s, _d, kind, payload in page_candidates
        if kind == "row" and int(payload.get("is_combo") or 0) == 1 and payload.get("sku")
    ]
    if combo_parent_skus:
        _child_mats = q.fetch_combo_child_materials(engine, combo_parent_skus)
        if _child_mats:
            for _a, _c, _s, _d, kind, payload in page_candidates:
                mats = _child_mats.get(payload.get("sku")) if kind == "row" else None
                if mats:
                    payload["combo_child_materials"] = mats
    
    _page_row_skus = [p["sku"] for _a, _c, _s, _d, k, p in page_candidates if k == "row" and p.get("sku")]
    if _page_row_skus:
        _note_refs = q.fetch_note_ref_images(engine, _page_row_skus)
        if _note_refs:
            for _a, _c, _s, _d, kind, payload in page_candidates:
                refs = _note_refs.get(payload.get("sku")) if kind == "row" else None
                if refs:
                    payload["note_ref_images"] = refs
    
    from listing.services.artwork_delivery import attach_to_tasks
    attach_to_tasks(engine, [p for _a, _c, _s, _d, kind, p in page_candidates if kind == "group"])
    
    items = []
    for _at, _created, _sku, _done, kind, payload in page_candidates:
        if kind == "group":
            items.append(ArtworkSkuItem(**payload))
        else:
            items.append(_artwork_row_to_item(payload, engine))
    page_size_val = page_size
    total_pages = (total + page_size_val - 1) // page_size_val if page_size_val else 1
    out = ArtworkSkuListOut(
        items=items, total=total, page=page,
        businessLine=business_line,
        pageSize=page_size_val, totalPages=max(1, total_pages),
        statusCounts={
            "all": len(full_items),
            "done": len(full_done),
            "pending": len(full_notdone),   
            "assigned": len(latest_items),  
        },
        
        
        statusSets={
            "all": _candidate_sets_total(full_items),
            "done": _candidate_sets_total(full_done),
            "pending": _candidate_sets_total(full_notdone),
            "assigned": _candidate_sets_total(latest_items),
        },
    )
    artwork_dispatch.overlay_assignment_history(engine, out.items)
    from listing.services.local_image_display import register_page
    register_page(engine, out)
    if cache_key:
        _ad.put_cached_artwork_skus(cache_key, out.model_copy(deep=True))
    return ai_sets.overlay_ai_image_sets(artwork_review_status.overlay(out, db), db)


@router.get("/artwork-revisions")
def list_artwork_revisions(
    sku: str = Query("", description="按 SKU 过滤(空=全部)"),
    designer: str = Query("", description="按美工过滤(空=全部)"),
    limit: int = Query(100, ge=1, le=300),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import text as _sql_text
    if not _has_artwork_manager_scope(current_user):
        designer = _resolve_artwork_view_designer(current_user, designer, db)
    business_line = _resolve_artwork_business_line(current_user, business_line, db, designer=designer)
    engine = get_db_engine()
    conds = ["event_type = 'ARTWORK_REVISION'", business_line_filter_sql("sku", business_line)]
    params: Dict[str, Any] = {"lim": int(limit)}
    if sku.strip():
        conds.append("sku = :sku")
        params["sku"] = sku.strip()
    if designer.strip():
        conds.append("actor = :actor")
        params["actor"] = designer.strip()
    with engine.connect() as conn:
        rows = conn.execute(_sql_text(f"""
            SELECT sku, actor, event_title, CAST(event_detail AS CHAR) AS detail, occurred_at
            FROM listing_product_events
            WHERE {' AND '.join(conds)}
            ORDER BY id DESC
            LIMIT :lim
        """), params).mappings().all()
    items = []
    for r in rows:
        try:
            detail = json.loads(r["detail"]) if r["detail"] else {}
        except Exception:
            detail = {}
        items.append({
            "sku": r["sku"],
            "designer": (r["actor"] or detail.get("designer") or "").strip(),
            "title": r["event_title"],
            "note": detail.get("note") or "",
            "uploadedImages": detail.get("uploadedImages"),
            "prevSets": detail.get("prevSets"),
            "addedSets": detail.get("addedSets"),
            "newSets": detail.get("newSets"),
            "occurredAt": _ts_to_iso(r["occurred_at"]),
        })
    return {"items": items, "total": len(items), "businessLine": business_line}


@router.get("/artwork-revised")
def list_artwork_revised(
    month: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
    designer: str = Query(""),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    search: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    pageSize: int = Query(30, ge=1, le=100),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    from listing.services import artwork_revised_work as service
    from listing.services.artwork_manager_access import is_reviewer
    if not _has_artwork_manager_scope(current_user):
        designer = _resolve_artwork_view_designer(current_user, designer, db)
    business_line = _resolve_artwork_business_line(current_user, business_line, db, designer=designer)
    try:
        result = service.list_revised(db, month=month, designer=designer.strip(),
            business_line=business_line, search=search.strip(), page=page, page_size=pageSize,
            engine=get_db_engine())
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    from listing.services.local_image_display import register_page
    register_page(get_db_engine(), result)
    return {**result, "canManage": is_reviewer(db, current_user.id)}


@router.post("/artwork-revised/{record_id}/quantity")
def set_artwork_revised_quantity(
    record_id: str, body: ArtworkRevisedQuantityIn,
    current_user: User = Depends(_artwork_dep), db: Session = Depends(get_db),
):
    from listing.services import artwork_revised_work as service
    from listing.services.artwork_manager_access import is_reviewer
    if not is_reviewer(db, current_user.id):
        raise HTTPException(403, "只有通讯录中在职的美工部主管可以核定改图套数")
    try:
        item = service.set_quantity(db, record_id=record_id, sets=body.sets,
            expected_version=body.expectedVersion, note=body.note, operator_uid=current_user.id,
            engine=get_db_engine() if record_id.startswith("legacy:") else None)
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(403, str(exc))
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409, str(exc))
    ad.clear_artwork_caches()
    ad.clear_artwork_quota_cache()
    return {"ok": True, "item": item}


@router.post("/upload-main-image")
async def upload_main_image(
    sku: str = Form(..., description="要替换主图的 SKU"),
    file: Optional[UploadFile] = File(None, description="主图文件(与 imageUrl 二选一)"),
    imageUrl: str = Form("", description="公网图片 URL(与 file 二选一;运营已把图放图床/外站时直接换)"),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """运营替换该 SKU 产品主图(产品列表 + 美工都用新图)。
    本地文件 → 图床 → 换主图;或直接给公网 URL 换主图(自己作图、图已在图床时免重传)。"""
    sku = (sku or "").strip()
    if not sku:
        raise HTTPException(400, "sku 不能为空")
    engine = get_db_engine()
    
    if not _has_full_product_scope(current_user):
        allowed = set(product_developer_scope_names(current_user, db))
        if not allowed:
            raise HTTPException(403, "无法识别当前用户身份")
        row = q.fetch_product_detail(engine, sku)
        if row:
            owners = q.product_developer_owner_names(row)
            if (not (allowed & owners) and not can_use_legacy_product(current_user, db, sku)
                    and not can_use_granted_product(current_user, sku)):
                raise HTTPException(403, f"无权替换 SKU '{sku}' 的主图")
    operator = (current_user.full_name or current_user.username or "").strip()
    buf = await file.read(awu._max_file_bytes() + 1) if file is not None else b""
    if buf:
        res = await run_in_threadpool(
            awu.replace_main_image,
            engine, sku, file.filename or "main.jpg",
            file.content_type or "application/octet-stream", buf,
            uploaded_by=operator,
        )
    elif str(imageUrl or "").strip():
        res = await run_in_threadpool(
            awu.set_main_image_by_url, engine, sku, str(imageUrl).strip(), uploaded_by=operator,
        )
    else:
        raise HTTPException(400, "请上传图片文件或填写公网图片 URL")
    if not res.get("ok"):
        raise HTTPException(502, res.get("error") or "主图替换失败")
    return res


@router.post("/upload-image-to-bed")
async def upload_image_to_bed_endpoint(
    file: UploadFile = File(..., description="要传图床的本地图片"),
    _: User = Depends(_menu_dep),
):
    """本地图片 → 图床公网 URL(不落库、不绑 SKU)。

    工作台图片区「本地上传」用:亚马逊只吃公网图,前端拿到返回的 URL 填进套图槽位,
    真正的保存在提交时进行。与「粘贴 URL」等价,只是省去运营自己传图床的步骤。"""
    buf = await file.read(20 * 1024 * 1024 + 1)
    if not buf:
        raise HTTPException(400, "空文件")
    if len(buf) > 20 * 1024 * 1024:
        raise HTTPException(413, "图片过大(上限 20MB)")
    url = await run_in_threadpool(
        awu.upload_image_to_bed,
        file.filename or "image.jpg",
        file.content_type or "application/octet-stream",
        buf,
    )
    if not url:
        raise HTTPException(502, "图床上传失败,请重试或改用粘贴公网 URL")
    return {"ok": True, "url": url}


def _assert_operator_owns_sku(engine: Any, current_user: User, db: Session, sku: str, action: str, *, require_existing=False) -> None:
    """运营 SKU 归属 ACL:原开发人范围,以及当前精铺组的历史前缀范围。"""
    if _has_full_product_scope(current_user):
        return
    allowed = set(product_developer_scope_names(current_user, db))
    if not allowed:
        raise HTTPException(403, "无法识别当前用户身份")
    row = q.fetch_product_detail(engine, sku)
    if require_existing and not row:
        raise HTTPException(404, "商品不存在")
    if row:
        owners = q.product_developer_owner_names(row)
        if (not (allowed & owners) and not can_use_legacy_product(current_user, db, sku)
                    and not can_use_granted_product(current_user, sku)):
            raise HTTPException(403, f"无权{action} SKU '{sku}'")


def _assert_note_file_access(engine, user, db, sku, *, write=False):
    if not sku or len(sku) > 100:
        raise HTTPException(422, "SKU 无效")
    if not q.fetch_product_detail(engine, sku):
        raise HTTPException(404, "商品不存在")
    if not write:
        if _has_artwork_manager_scope(user):
            return
        names = set(get_member_full_names_under_user_as_head(user, db))
        names.add((user.full_name or user.username or "").strip())
        names.discard("")
        designer = q.fetch_artwork_task_designer(engine, sku)
        if designer and designer.strip() in names:
            _assert_artwork_sku_business_line(user, db, [sku])
            return
        group = ag.find_active_group_for_sku(engine, sku)
        if group and str(group.get("designer") or "").strip() in names:
            _assert_artwork_sku_business_line(user, db, group.get("skus") or [sku])
            return
    _assert_operator_owns_sku(engine, user, db, sku, "管理图需附件" if write else "查看图需附件")


@router.post("/artwork-note-files")
async def upload_artwork_note_file(
    sku: str = Form(..., max_length=100),
    file: UploadFile = File(...),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    from listing.services import artwork_note_files as nf
    sku = sku.strip()
    await run_in_threadpool(_assert_note_file_access, get_db_engine(), current_user, db, sku, write=True)
    content = await file.read(nf.MAX_BYTES + 1)
    item = await run_in_threadpool(nf.save_file, db, sku, file.filename, content, current_user.id)
    return {"ok": True, "item": item}


@router.get("/artwork-note-files")
def list_artwork_note_files(
    sku: str = Query(..., max_length=100),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    from listing.services import artwork_note_files as nf
    sku = sku.strip()
    _assert_note_file_access(get_db_engine(), current_user, db, sku)
    from listing.services import artwork_group_note_files as gf
    items = nf.list_files(db, sku)
    group_id = gf.group_for_sku(get_db_engine(), sku)
    if group_id:
        try:
            _assert_group_note_file_access(get_db_engine(), current_user, db, group_id)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
        else:
            items.extend(gf.list_files(db, group_id))
    return {"sku": sku, "items": items}


def _assert_group_note_file_access(engine, user, db, group_id, *, write=False):
    from listing.services import artwork_group_note_files as gf
    group = gf.scope(engine, group_id)
    if not group:
        raise HTTPException(404, "作图关联不存在或已取消")
    if write:
        
        for sku in group["skus"]:
            _assert_note_file_access(engine, user, db, sku, write=True)
        return group
    if _has_artwork_manager_scope(user):
        return group
    if any(row["name"] == (user.full_name or "").strip() for row in _artwork_scope_roster(db)):
        _assert_artwork_sku_business_line(user, db, group["skus"])
    for sku in group["skus"]:
        try:
            _assert_note_file_access(engine, user, db, sku)
            return group
        except HTTPException as exc:
            if exc.status_code not in (403, 404):
                raise
    raise HTTPException(403, "无权查看该作图关联的图需附件")


@router.get("/artwork-groups/{group_id}/note-files")
def list_artwork_group_note_files(group_id: int, current_user: User = Depends(_artwork_dep),
                                  db: Session = Depends(get_db)):
    from listing.services import artwork_group_note_files as gf
    _assert_group_note_file_access(get_db_engine(), current_user, db, group_id)
    return {"groupId": group_id, "items": gf.list_files(db, group_id)}


@router.post("/artwork-groups/{group_id}/note-files")
async def upload_artwork_group_note_file(group_id: int, file: UploadFile = File(...),
                                         current_user: User = Depends(_menu_dep), db: Session = Depends(get_db)):
    from listing.services import artwork_note_files as nf, artwork_group_note_files as gf
    await run_in_threadpool(_assert_group_note_file_access, get_db_engine(), current_user, db, group_id, write=True)
    content = await file.read(nf.MAX_BYTES + 1)
    item = await run_in_threadpool(gf.save_file, db, group_id, file.filename, content, current_user.id)
    return {"ok": True, "item": item}


def _group_note_file_or_404(db, group_id, file_id):
    from listing.note_file_models import ArtworkGroupNoteFile
    from sqlalchemy.orm import defer
    row = db.query(ArtworkGroupNoteFile).options(defer(ArtworkGroupNoteFile.content)).filter_by(
        id=file_id, group_id=group_id).first()
    if not row:
        raise HTTPException(404, "该关联没有这份图需附件")
    return row


@router.get("/artwork-groups/{group_id}/note-files/{file_id}")
def download_artwork_group_note_file(group_id: int, file_id: int,
                                      current_user: User = Depends(_artwork_dep), db: Session = Depends(get_db)):
    from listing.services.image_proxy import content_disposition_attachment
    _assert_group_note_file_access(get_db_engine(), current_user, db, group_id)
    row = _group_note_file_or_404(db, group_id, file_id)
    return Response(row.content, media_type=row.mime, headers={
        "Content-Disposition": content_disposition_attachment(row.filename),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    })


@router.delete("/artwork-groups/{group_id}/note-files/{file_id}")
def delete_artwork_group_note_file(group_id: int, file_id: int,
                                    current_user: User = Depends(_menu_dep), db: Session = Depends(get_db)):
    _assert_group_note_file_access(get_db_engine(), current_user, db, group_id, write=True)
    row = _group_note_file_or_404(db, group_id, file_id)
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.get("/artwork-qc-images")
def artwork_qc_images(
    sku: str = Query(..., min_length=1, max_length=100),
    current_user: User = Depends(_artwork_dep), db: Session = Depends(get_db),
):
    from urllib.parse import urlencode
    from listing.services.artwork_qc_images import get_materials

    sku = sku.strip()
    _assert_note_file_access(get_db_engine(), current_user, db, sku)
    materials = get_materials(sku)
    return {"sku": sku, "count": materials["count"], "urls": [
        "/api/listing/artwork-qc-image?" + urlencode({"sku": sku, "file_id": fid})
        for fid in materials["fileIds"]
    ]}


@router.get("/artwork-qc-image")
def artwork_qc_image(
    sku: str = Query(..., min_length=1, max_length=100), file_id: int = Query(..., gt=0),
    current_user: User = Depends(_artwork_dep), db: Session = Depends(get_db),
):
    from listing.services.artwork_qc_images import get_materials
    from purchase_warehouse.qc.lingxing_images import load_qc_image

    sku = sku.strip()
    _assert_note_file_access(get_db_engine(), current_user, db, sku)
    if file_id not in get_materials(sku)["fileIds"]:
        raise HTTPException(404, "该 SKU 没有这张质检图")
    try:
        hit = load_qc_image(file_id)
    except Exception:
        logging.getLogger(__name__).warning("artwork.qc_image_failed sku=%s file_id=%s", sku, file_id)
        hit = None
    if hit is None:
        raise HTTPException(503, "质检图暂时无法读取，请稍后重试")
    blob, mime = hit
    return Response(blob, media_type=mime, headers={
        "Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff",
    })


def _note_file_or_404(db, file_id):
    from sqlalchemy.orm import defer
    from listing.note_file_models import ArtworkNoteFile
    row = db.query(ArtworkNoteFile).options(defer(ArtworkNoteFile.content)).filter_by(id=file_id).first()
    if not row:
        raise HTTPException(404, "图需附件不存在")
    return row


@router.get("/artwork-note-files/{file_id}")
def download_artwork_note_file(
    file_id: int,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    from listing.services.image_proxy import content_disposition_attachment
    row = _note_file_or_404(db, file_id)
    _assert_note_file_access(get_db_engine(), current_user, db, row.sku)
    return Response(row.content, media_type=row.mime, headers={
        "Content-Disposition": content_disposition_attachment(row.filename),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    })


@router.delete("/artwork-note-files/{file_id}")
def delete_artwork_note_file(
    file_id: int,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    row = _note_file_or_404(db, file_id)
    _assert_note_file_access(get_db_engine(), current_user, db, row.sku, write=True)
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.post("/artwork-note-images")
async def upload_artwork_note_images(
    sku: str = Form(..., description="SKU"),
    files: List[UploadFile] = File(..., description="参考图文件(可多张)"),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    sku = (sku or "").strip()
    if not sku:
        raise HTTPException(400, "sku 不能为空")
    if not files:
        raise HTTPException(400, "至少上传一张图片")
    engine = get_db_engine()
    _assert_operator_owns_sku(engine, current_user, db, sku, "上传备注参考图")
    payload = []
    for f in files:
        buf = await f.read(awu._max_file_bytes() + 1)
        payload.append({
            "filename": f.filename or "ref.jpg",
            "mime_type": f.content_type or "application/octet-stream",
            "buf": buf,
        })
    res = await run_in_threadpool(
        awu.add_note_ref_images,
        engine, sku, payload,
        uploaded_by=(current_user.full_name or current_user.username or "").strip(),
    )
    if not res.get("ok"):
        raise HTTPException(502, "; ".join(res.get("errors") or []) or "参考图上传失败")
    return res


@router.get("/artwork-note-images")
def list_artwork_note_images(
    sku: str = Query(..., description="SKU"),
    current_user: User = Depends(_menu_dep),
):
    """某 SKU 的作图备注参考图列表(弹窗回显用)。"""
    sku = (sku or "").strip()
    if not sku:
        raise HTTPException(400, "sku 不能为空")
    urls = q.fetch_note_ref_images(get_db_engine(), [sku]).get(sku) or []
    return {"sku": sku, "items": urls}


@router.post("/artwork-note-images/delete")
async def delete_artwork_note_image(
    request: Request,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """删除一张作图备注参考图。请求体: {sku, url}"""
    body = await request.json()
    sku = str(body.get("sku") or "").strip()
    url = str(body.get("url") or "").strip()
    if not sku or not url:
        raise HTTPException(400, "sku/url 不能为空")
    engine = get_db_engine()
    _assert_operator_owns_sku(engine, current_user, db, sku, "删除备注参考图")
    return await run_in_threadpool(
        awu.delete_note_ref_image, engine, sku, url,
        operator=(current_user.full_name or current_user.username or "").strip(),
    )


_MATERIAL_FIELDS = [  
    ("product_name", "productName"),
    ("purchase_notes", "purchaseNotes"),
    ("purchase_url", "purchaseUrl"),
    ("supplier_url1", "supplierUrl"),
    ("supplier_name", "supplierName"),
    ("amazon_ref1", "amazonRef1"),
    ("amazon_ref2", "amazonRef2"),
    ("amazon_ref3", "amazonRef3"),
    ("competitor_asin", "competitorAsin"),
]


@router.get("/product-materials")
def get_product_materials(
    sku: str = Query(..., description="SKU"),
    current_user: User = Depends(_menu_dep),
):
    """See the collaboration README for environment and data scope."""
    sku = (sku or "").strip()
    if not sku:
        raise HTTPException(400, "sku 不能为空")
    engine = get_db_engine()
    from sqlalchemy import text as _text
    with engine.connect() as conn:
        fs = conn.execute(_text(
            "SELECT product_name, purchase_notes, purchase_url, supplier_url1, supplier_name, "
            f"amazon_ref1, amazon_ref2, amazon_ref3, competitor_asin FROM {q.FS_DATA_TABLE} WHERE sku = :s"
        ), {"s": sku}).mappings().first() or {}
        m = conn.execute(_text(
            "SELECT product_name, supplier_name, competitor_asin, main_image_url "
            f"FROM {q.LISTING_PRODUCT_MASTER_TABLE} WHERE sku = :s"
        ), {"s": sku}).mappings().first() or {}
    def pick(*vals):
        for v in vals:
            if v is not None and str(v).strip():
                return str(v).strip()
        return ""
    return {
        "sku": sku,
        "imageUrl": pick(m.get("main_image_url")),
        "productName": pick(m.get("product_name"), fs.get("product_name")),
        "purchaseNotes": pick(fs.get("purchase_notes")),
        "purchaseUrl": pick(fs.get("purchase_url")),
        "supplierUrl": pick(fs.get("supplier_url1")),
        "supplierName": pick(m.get("supplier_name"), fs.get("supplier_name")),
        "amazonRef1": pick(fs.get("amazon_ref1")),
        "amazonRef2": pick(fs.get("amazon_ref2")),
        "amazonRef3": pick(fs.get("amazon_ref3")),
        "competitorAsin": pick(m.get("competitor_asin"), fs.get("competitor_asin")),
    }


@router.post("/product-materials")
async def post_product_materials(
    request: Request,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    body = await request.json()
    sku = str(body.get("sku") or "").strip()
    if not sku:
        raise HTTPException(400, "sku 不能为空")
    engine = get_db_engine()
    _assert_operator_owns_sku(engine, current_user, db, sku, "编辑资料")
    fields = {}
    for col, key in _MATERIAL_FIELDS:
        v = body.get(key)
        if v is not None and str(v).strip():
            fields[col] = str(v).strip()
    if not fields:
        return {"ok": True, "sku": sku, "updated": [], "message": "没有可更新的字段"}

    def _apply() -> Dict[str, Any]:
        from sqlalchemy import text as _text
        with engine.connect() as conn:
            old_fs = conn.execute(_text(
                f"SELECT {', '.join(c for c, _ in _MATERIAL_FIELDS)} FROM {q.FS_DATA_TABLE} WHERE sku = :s"
            ), {"s": sku}).mappings().first() or {}
        changed = {
            c: {"old": str(old_fs.get(c) or "")[:120], "new": v[:120]}
            for c, v in fields.items() if str(old_fs.get(c) or "").strip() != v
        }
        q.upsert_artwork_materials(engine, sku=sku, fields=fields)
        
        msets, mp = [], {"s": sku}
        for col, param in (("product_name", "pn"), ("supplier_name", "sn"), ("competitor_asin", "ca")):
            if col in fields:
                msets.append(f"{col} = :{param}")
                mp[param] = fields[col]
        with engine.begin() as conn:
            if msets:
                conn.execute(_text(
                    f"UPDATE {q.LISTING_PRODUCT_MASTER_TABLE} SET {', '.join(msets)}, updated_at = NOW() WHERE sku = :s"
                ), mp)
            if changed:
                conn.execute(_text(
                    f"INSERT INTO {q.LISTING_PRODUCT_EVENTS_TABLE} (sku, event_type, source_key, actor, event_title, event_detail, occurred_at) "
                    "VALUES (:sku, 'INFO_UPDATE', CONCAT('materials_edit:', :sku, ':', UUID()), :actor, '运营编辑SKU资料', :detail, NOW())"
                ), {
                    "sku": sku,
                    "actor": (current_user.full_name or current_user.username or "").strip() or "unknown",
                    "detail": json.dumps({"source": "product-materials", "changed": changed}, ensure_ascii=False),
                })
        try:
            from listing.services.artwork_dashboard import clear_artwork_caches
            clear_artwork_caches()
        except Exception:
            pass
        return {"ok": True, "sku": sku, "updated": sorted(changed.keys())}

    return await run_in_threadpool(_apply)


@router.post("/copy-edit")
async def post_copy_edit(
    request: Request,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    body = await request.json()
    sku = str(body.get("sku") or "").strip()
    if not sku:
        raise HTTPException(400, "sku 不能为空")
    engine = get_db_engine()
    _assert_operator_owns_sku(engine, current_user, db, sku, "编辑文案")

    def _val(k: str) -> Optional[str]:
        v = body.get(k)
        s = str(v).strip() if v is not None else ""
        return s or None  

    new = {
        "title": _val("title"),
        "item_highlights": _val("itemHighlights"),
        "bullets": _val("bullets"),
        "description": _val("description"),
        "keywords": _val("keywords"),
    }
    if all(v is None for v in new.values()):
        raise HTTPException(400, "没有可保存的文案内容")
    actor_name = (current_user.full_name or current_user.username or "").strip() or "unknown"

    def _apply() -> Dict[str, Any]:
        from sqlalchemy import text as _text
        
        with engine.connect() as conn:
            old = conn.execute(_text(
                f"""
                SELECT COALESCE(cvm.title, m.final_title, cv.title) AS title,
                       COALESCE(cvm.item_highlights, m.final_item_highlights, cv.item_highlights) AS item_highlights,
                       COALESCE(cvm.bullets, m.final_bullets, cv.bullets) AS bullets,
                       COALESCE(cvm.description, m.final_description, cv.description) AS description,
                       COALESCE(cvm.keywords, m.search_terms, cv.keywords) AS keywords
                FROM {q.LISTING_PRODUCT_MASTER_TABLE} m
                LEFT JOIN {q.LISTING_COPY_VERSIONS_TABLE} cv
                  ON cv.sku = :s AND cv.is_current = 1 AND cv.source_type <> 'manual'
                LEFT JOIN {q.LISTING_COPY_VERSIONS_TABLE} cvm
                  ON cvm.sku = :s AND cvm.is_current = 1 AND cvm.source_type = 'manual'
                WHERE m.sku = :s
                """), {"s": sku}).mappings().first()
        if old is None:
            raise HTTPException(404, f"SKU {sku} 不在产品主数据里")
        changed = {
            k: {"old": str(old.get(k) or "")[:300], "new": str(v or "")[:300]}
            for k, v in new.items()
            if str(old.get(k) or "").strip() != str(v or "").strip()
        }
        params = {
            "s": sku, "title": new["title"], "hl": new["item_highlights"],
            "bl": new["bullets"], "de": new["description"], "kw": new["keywords"],
            "actor": actor_name,
        }
        with engine.begin() as conn:
            conn.execute(_text(
                f"UPDATE {q.LISTING_PRODUCT_MASTER_TABLE} SET "
                "final_title = :title, final_item_highlights = :hl, final_bullets = :bl, "
                "final_description = :de, search_terms = :kw, updated_at = NOW() WHERE sku = :s"
            ), params)
            conn.execute(_text(
                f"""
                INSERT INTO {q.LISTING_COPY_VERSIONS_TABLE}
                    (sku, version_no, source_type, source_record_id, is_current, copy_status,
                     title, item_highlights, bullets, description, keywords, created_by, source_updated_at)
                VALUES
                    (:s, 1, 'manual', 'manual', 1, '运营编辑',
                     :title, :hl, :bl, :de, :kw, :actor, NOW())
                ON DUPLICATE KEY UPDATE
                    is_current = 1, copy_status = '运营编辑',
                    title = VALUES(title), item_highlights = VALUES(item_highlights),
                    bullets = VALUES(bullets), description = VALUES(description),
                    keywords = VALUES(keywords), created_by = VALUES(created_by),
                    source_updated_at = NOW(), updated_at = NOW()
                """), params)
        try:
            from listing.services import op_log
            op_log.log_event(
                engine, event_type=op_log.EventType.OPS_COPY_EDIT,
                actor=actor_name, actor_uid=current_user.id, sku=sku,
                title="运营编辑文案",
                detail={"source": "copy-edit", "changed": changed} if changed else {"note": "无字段变化"})
        except Exception:  # noqa: BLE001 — 审计失败不阻断
            pass
        try:
            from listing.services.artwork_dashboard import clear_artwork_caches
            clear_artwork_caches()
        except Exception:  # noqa: BLE001
            pass
        return {
            "ok": True, "sku": sku, "changed": sorted(changed.keys()),
            "copy": {
                "title": new["title"], "itemHighlights": new["item_highlights"],
                "bullets": new["bullets"], "description": new["description"],
                "keywords": new["keywords"],
            },
        }

    return await run_in_threadpool(_apply)


def _artwork_report_identity(user):
    from feishu.user_map import get_feishu_uid
    try:
        feishu_uid = get_feishu_uid(user.username)
    except Exception:
        feishu_uid = None
    return dict(id=user.id, name=(user.full_name or "").strip(), feishu=feishu_uid,
                manager=_has_artwork_manager_scope(user))


@router.get("/artwork-estimate")
def get_artwork_estimate(
    sku: str = Query("", max_length=160),
    groupId: Optional[int] = Query(None, gt=0),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    _require_artwork_sets_manager(current_user)
    if bool(sku.strip()) == bool(groupId):
        raise HTTPException(422, "请提供一个 SKU 或一个关联组")
    from listing.services import artwork_manager_estimate as service
    try:
        return service.context(db, get_db_engine(), sku=sku.strip(), group_id=groupId)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/artwork-estimate")
def post_artwork_estimate(
    body: ArtworkEstimateUpdateIn,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    _require_artwork_sets_manager(current_user)
    from listing.services import artwork_manager_estimate as service
    try:
        result = service.change(
            db, get_db_engine(), sku=body.sku, group_id=body.groupId,
            group_type=body.groupType,
            sets=body.sets, member_sets=body.memberSets, expected_token=body.expectedToken,
            operator=(current_user.full_name or current_user.username or "").strip(),
            operator_uid=current_user.id, reason=body.reason,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except Exception:
        logging.exception("Artwork supervisor estimate update failed")
        raise HTTPException(503, "套数修改暂未完成，请刷新核对最新记录后再试")
    ad.clear_artwork_caches()
    try:
        service.notify_changed_reviews(db, result.get("reviewIds", []))
    except Exception:
        logging.exception("Artwork estimate confirmation notification failed")
        result["notificationWarning"] = "套数已更新，提醒暂未发送，请美工主管从确认记录查看"
    return result


@router.get("/artwork-report-correction")
def get_artwork_report_correction(sku: str = Query(..., min_length=1, max_length=64),
                                  current_user: User = Depends(_artwork_dep), db: Session = Depends(get_db)):
    from listing.services import artwork_report_correction as service
    _assert_artwork_sku_business_line(current_user, db, [sku.strip()])
    try:
        result = service.context(db, get_db_engine(), sku=sku.strip(), identity=_artwork_report_identity(current_user))
        
        result["canCorrect"] = False
        result["increment"] = None
        result.pop("blockedReason", None)  
        return result
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/artwork-report-correction")
def post_artwork_report_correction(body: ArtworkReportCorrectionIn,
                                   current_user: User = Depends(_artwork_dep), db: Session = Depends(get_db)):
    raise HTTPException(409 if _has_artwork_manager_scope(current_user) else 403,
                        "作图套数仅由美工主管通过「修改套数」调整，请刷新页面")


@router.post("/artwork-report-correction/{review_id}/decision")
def post_artwork_report_decision(review_id: int, body: ArtworkReportDecisionIn,
                                 current_user: User = Depends(_artwork_dep), db: Session = Depends(get_db)):
    from listing.services import artwork_report_correction as service
    try:
        result = service.decide(db, review_id=review_id, identity=_artwork_report_identity(current_user),
                                decision=body.decision, reason=body.reason)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    from listing.services.artwork_dashboard import clear_artwork_caches
    clear_artwork_caches()
    return result


@router.post("/artwork-completed-sets")
async def post_artwork_completed_sets(
    request: Request,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """停用旧完成套数写入口；所有修正改走主管估值和版本审计。"""
    raise HTTPException(409 if _has_artwork_manager_scope(current_user) else 403,
                        "作图套数仅由美工主管通过「修改套数」调整，请刷新页面")


@router.post("/upload-product-images")
async def artwork_upload(
    request: Request,
    groupId: Optional[int] = Form(None, description="Manual artwork group ID"),
    sku: str = Form(..., description="关联的 SKU(用于分目录 + 飞书表回写)"),
    designer: Optional[str] = Form(None, description="美工身份(给飞书通知用)"),
    imageCompletedSets: Optional[str] = Form(None, description="已停用：套数以主管预估为准"),
    revision: Optional[str] = Form(None, description="1=修改图片入口（保留主管套数并记录修图日志）"),
    revisionNote: Optional[str] = Form(None, description="修图备注(修改了什么)"),
    files: List[UploadFile] = File(..., description="一个或多个图片文件"),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    if str(designer or "").strip().startswith("__artwork_manager__:"):
        raise HTTPException(400, "请切换到美工本人身份后上传图片")
    if imageCompletedSets is not None:
        raise HTTPException(422, "美工上传不再填写套数，请刷新页面后上传；套数由主管维护")
    if not files:
        raise HTTPException(400, "至少要上传一个文件")
    _assert_artwork_sku_business_line(current_user, db, [sku])
    if not _has_artwork_manager_scope(current_user):
        group = ag.get_group(get_db_engine(), groupId) if groupId else ag.find_active_group_for_sku(get_db_engine(), sku)
        if groupId and sku not in (group or {}).get("skus", []):
            raise HTTPException(403, "SKU 不属于该作图关联组")
        _assert_artwork_sku_business_line(current_user, db, (group or {}).get("skus") or [sku])
        owner = (group or {}).get("designer") or q.fetch_artwork_task_designer(get_db_engine(), sku)
        if not owner or owner.strip() != (current_user.full_name or "").strip():
            raise HTTPException(403, "只能上传分配给自己的作图任务")
        designer = (current_user.full_name or "").strip()
    payload = []
    for f in files:
        buf = await f.read(awu._max_file_bytes() + 1)
        payload.append({
            "filename": f.filename or "image",
            "mime_type": f.content_type or "application/octet-stream",
            "buf": buf,
        })
    
    
    
    res = await run_in_threadpool(
        awu.process_upload,
        sku,
        payload,
        write_feishu=False,
        engine=get_db_engine(),
        designer=designer,
        image_completed_sets=imageCompletedSets,
        detail_base_url=_request_origin(request),
        revision=revision,
        revision_note=revisionNote or "",
        group_id=groupId,
        operator=(current_user.full_name or current_user.username or "").strip(),
        operator_user_id=current_user.id,
        manager_controlled=True,
        local_delivery=True,
    )

    
    
    raw_items = res.pop("items", [])
    results = []
    skipped_details = []
    for it in raw_items:
        
        item = {"fileName": it.get("filename"), **it}
        if res.get("pending_upload") and (it.get("image_bed_pending") or not it.get("error")):
            continue  
        if it.get("error") or it.get("local_path") is None:
            skipped_details.append(item)
        else:
            results.append(item)

    if groupId and res.get("ok"):
        ad.clear_artwork_caches()

    return {
        "ok": res.get("ok", False),
        "error": res.get("error") or res.get("feishu_update_error") or res.get("skipped_feishu_reason"),
        "setMismatch": res.get("set_mismatch", False),
        "uploaded": res.get("uploaded", 0),
        "skipped": len(skipped_details),
        "results": results,
        "skippedDetails": skipped_details,
        "notifiedOpenId": res.get("notified_open_id"),
        "imError": res.get("im_error"),
        "feishuRecordId": res.get("feishu_record_id"),
        "feishuUpdated": res.get("feishu_updated", False),
        "feishuUpdateError": res.get("feishu_update_error"),
        "skippedFeishuReason": res.get("skipped_feishu_reason"),
        "contentImagesUpdated": res.get("content_images_updated", False),
        "contentImagesBedUpdated": res.get("content_images_bed_updated", False),
        "designer": designer,  
        "imageCompletedSets": res.get("image_completed_sets"),
        "artworkRequiredSets": res.get("artwork_required_sets"),
        "artworkImageSets": res.get("artwork_image_sets") or res.get("artwork_required_sets"),
        "artworkWorkload": res.get("artwork_workload"),
        "performanceCompletedSets": res.get("performance_completed_sets"),
        "performanceRequiredSets": res.get("performance_required_sets"),
        "notificationWarning": res.get("notification_warning"),
        "pendingUpload": res.get("pending_upload", False),
        "localDelivery": res.get("local_delivery", False),
        "mirrorPending": res.get("mirror_pending", False),
        "mirrorWarning": res.get("mirror_warning"),
        "pendingDelivery": res.get("pending_delivery", False),
        "reviewSubmissionKey": res.get("review_submission_key"),
        "cached": res.get("cached", 0),
        "cachedDetails": [{"fileName": item["filename"], "cacheFile": item["cache_file"]}
                          for item in res.get("cached_items", [])],
        "cacheBatchId": res.get("cache_batch_id"),
        "cacheDirectory": res.get("cache_directory"),
        "cacheLocationLabel": res.get("cache_location_label"),
    }






_STUB_NOT_IMPLEMENTED = {
    "error": "not_implemented",
    "message": "此端点是 stub,主站迁移 Phase 后续(P2/P3/P4)真实现",
}


@router.get("/ai-health")
def ai_health(current_user: User = Depends(_menu_dep)):
    """See the collaboration README for environment and data scope."""
    import os as _os

    def _has(*names):
        return any((_os.environ.get(n) or "").strip() for n in names)

    gemini = _has("LISTING_GEMINI_API_KEY", "GEMINI_API_KEY")
    minimax = _has("LISTING_MINIMAX_API_KEY", "MINIMAX_API_KEY")
    nebula = _has("APINEBULA_API_KEY")
    
    button_ok = gemini or minimax
    return {
        "ok": button_ok,
        "providers": {
            "gemini": {"configured": gemini, "used_for": "✦AI 单字段生成(主)"},
            "minimax": {"configured": minimax, "used_for": "Gemini 失败时兜底、重写文案"},
            "apinebula": {"configured": nebula,
                          "used_for": "provider=copygen 整套文案(与每日定时任务同引擎)"},
        },
        "process_role": _os.environ.get("PORTAL_PROCESS_ROLE") or "default",
        "diagnosis": (
            "配置正常 —— ✦AI 按钮失败的话不是 key 的问题,看具体报错" if button_ok else
            "★ Gemini 和 MiniMax 的 key 在这个进程里都没有 —— ✦AI 按钮必定失败。"
            "来源只有两个:进程环境变量,或 backend/.env(config.py 在 import 期加载)。"
            "config.yaml 里是 REPLACE_ME 占位符,不算数。"
            "检查这台机器的 backend/.env 有没有 LISTING_GEMINI_API_KEY / LISTING_MINIMAX_API_KEY。"),
    }


@router.post("/ai-generate")
async def ai_generate(request: Request, current_user: User = Depends(_menu_dep)):
    body = await request.json()
    """AI 单字段生成 — Gemini 接通版。"""
    
    try:
        with open("E:/dev/BI_system/backend/ai_generate_error.log", "a", encoding="utf-8") as f:
            f.write(f"\n===== ENTERED ai_generate, body type={type(body).__name__}, keys={list(body.keys()) if isinstance(body, dict) else 'N/A'} =====\n")
    except Exception:
        pass
    try:
        
        return await run_in_threadpool(_ai_generate_impl, body)
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        try:
            with open("E:/dev/BI_system/backend/ai_generate_error.log", "a", encoding="utf-8") as f:
                f.write(f"\n===== {type(e).__name__}: {e} =====\n{tb}\n")
        except Exception:
            pass
        raise HTTPException(500, f"AI 生成内部错误: {type(e).__name__}: {e}")


def _ai_generate_impl(body: Dict[str, Any]) -> Dict[str, Any]:
    log_path = "E:/dev/BI_system/backend/ai_generate_error.log"
    def _log(msg):
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except Exception:
            pass
    _log(f"\n--- impl entered, body keys: {list(body.keys())}")
    from listing.services import ai_gemini as aig
    _log("import aig OK")

    field = str(body.get("field") or "").strip()
    if not field:
        raise HTTPException(400, "field is required")
    
    
    
    
    
    
    
    
    field = _AI_FIELD_ALIASES.get(field, field)

    country = str(body.get("country") or "GB").upper()
    product_info = body.get("productInfo") or {}
    competitor = body.get("competitor")
    pt_candidates = body.get("productTypeCandidates") or []
    image_urls = body.get("imageUrls") or []
    if not isinstance(image_urls, list):
        image_urls = []
    image_urls = [u for u in image_urls if isinstance(u, str) and u]

    has_images = len(image_urls) > 0
    context = aig._build_context(product_info, country, competitor)

    is_pt = field in ("productTypeRecommend", "productTypeFromBsr")
    if field == "productTypeRecommend":
        prompt = aig.build_pt_recommend_prompt(
            country=country, candidates=pt_candidates, context=context, has_images=has_images,
        )
        gemini_opts = dict(temperature=0.2, max_tokens=256, thinking_budget=0, timeout=30)
    elif field == "productTypeFromBsr":
        prompt = aig.build_pt_from_bsr_prompt(
            country=country, candidates=pt_candidates, competitor=competitor,
        )
        gemini_opts = dict(temperature=0.1, max_tokens=64, thinking_budget=0, timeout=20)
    else:
        prompt = aig.build_content_prompt(
            field=field, country=country, context=context, has_images=has_images,
        )
        prompt = with_copy_language_instruction(prompt, developer_from_product_info(product_info))
        gemini_opts = dict(temperature=0.75, max_tokens=2048, thinking_budget=0, timeout=40)

    try:
        result = aig.call_gemini(
            prompt,
            image_urls=image_urls if not (field == "productTypeFromBsr") else None,
            **gemini_opts,
        )
    except Exception as primary_err:
        
        from listing.services import ai_minimax as aim
        if not is_pt and aim.is_configured():
            try:
                result = aim.call_minimax(
                    prompt,
                    image_urls=image_urls,
                    temperature=0.6,
                    max_tokens=8192,
                    timeout=60,
                )
                result["fallback"] = "minimax"
            except Exception as fallback_err:
                raise HTTPException(502, f"AI 生成失败(Gemini: {primary_err}; MiniMax fallback: {fallback_err})")
        else:
            raise HTTPException(502, f"AI 生成失败: {primary_err}")

    _log(f"about to return; result keys: {list((result or {}).keys())}; text head: {(result or {}).get('text', '')[:60]!r}")
    text_out = result.get("text", "") if isinstance(result, dict) else ""
    if field == "searchTerms":
        
        text_out = aig.clean_search_terms(text_out, title=_ai_title_from_product_info(product_info))
    response_payload = {
        "ok": True,
        "field": field,
        "text": text_out,
        "imagesUsed": (result or {}).get("imagesUsed", 0),
        "model": (result or {}).get("model"),
        "tokens": (result or {}).get("tokens", {}),
    }
    _log(f"returning OK: {response_payload!r}")
    return response_payload


@router.post("/ai-fill-batch")
async def ai_fill_batch(request: Request, _: User = Depends(_menu_dep)):
    body = await request.json()
    
    return await run_in_threadpool(_ai_fill_batch_impl, body)


def _ai_fill_batch_impl(body: Dict[str, Any]) -> Dict[str, Any]:
    """AI 一键填全 — 并发调 Gemini 生成多个字段。

    请求体: {fields: ['title','bullets','description','searchTerms'], productInfo, competitor, imageUrls, country}
    返回:   {ok, results: {<field>: {text, imagesUsed} | {error}}}
    """
    from listing.services import ai_gemini as aig

    field_descriptors = body.get("fieldsToFill") or []
    if not isinstance(field_descriptors, list):
        field_descriptors = []
    descriptor_by_name = {
        str(d.get("name") or "").strip(): d
        for d in field_descriptors
        if isinstance(d, dict) and str(d.get("name") or "").strip()
    }

    fields = body.get("fields") or []
    if not fields and descriptor_by_name:
        fields = list(descriptor_by_name.keys())
    if not isinstance(fields, list) or not fields:
        raise HTTPException(400, "fields must be a non-empty list")

    country = str(body.get("country") or "GB").upper()
    product_info = body.get("productInfo") or {}
    competitor = body.get("competitor")
    image_urls = body.get("imageUrls") or []
    if not isinstance(image_urls, list):
        image_urls = []
    image_urls = [u for u in image_urls if isinstance(u, str) and u]
    
    
    
    copy_rewrite = bool(body.get("copyRewrite"))
    provider = str(body.get("provider") or "").strip().lower()
    if copy_rewrite and not image_urls:
        raise HTTPException(400, "重写文案需要至少一张商品主图(以图为准)")

    context = aig._build_context(product_info, country, competitor)
    has_images = len(image_urls) > 0

    results: Dict[str, Any] = {}
    values: Dict[str, Any] = {}
    from listing.services import ai_minimax as aim
    if provider == "minimax" and not aim.is_configured():
        raise HTTPException(502, "MiniMax 未配置(LISTING_MINIMAX_API_KEY)")
    
    
    if provider == "copygen":
        return _ai_fill_copygen(fields, product_info, country, image_urls)
    for f in fields:
        f = str(f).strip()
        if not f:
            continue
        from listing.services.supplier_fact_mapping import PROVEN_FACT_ATTRS
        if f in PROVEN_FACT_ATTRS:
            results[f] = {"error": "请从采购商品资料获取或人工核对该字段，AI 不推测商品参数"}
            continue
        desc = descriptor_by_name.get(f) or {}
        prompt_field = _ai_batch_prompt_field(f)
        prompt = aig.build_content_prompt(field=prompt_field, country=country, context=context, has_images=has_images)
        if copy_rewrite:
            prompt += _copy_rewrite_rules(prompt_field)
        prompt += _ai_batch_field_constraints(desc)
        prompt = with_copy_language_instruction(prompt, developer_from_product_info(product_info))
        if provider == "minimax":
            
            try:
                res = aim.call_minimax(prompt, image_urls=image_urls, timeout=90)
                text = (res.get("text", "") or "").strip()
                if prompt_field == "searchTerms":
                    text = aig.clean_search_terms(text, title=_ai_title_from_product_info(product_info))
                results[f] = {"text": text, "imagesUsed": res.get("imagesUsed", 0), "provider": "minimax"}
                values[f] = _ai_batch_value_for_field(f, text)
            except Exception as mm_err:
                results[f] = {"error": f"MiniMax: {mm_err}"}
            continue
        try:
            res = aig.call_gemini(prompt, image_urls=image_urls, temperature=0.75, max_tokens=2048, thinking_budget=0, timeout=40)
            text = (res.get("text", "") or "").strip()
            if prompt_field == "searchTerms":
                text = aig.clean_search_terms(text, title=_ai_title_from_product_info(product_info))
            results[f] = {"text": text, "imagesUsed": res.get("imagesUsed", 0)}
            values[f] = _ai_batch_value_for_field(f, text)
        except Exception as primary_err:
            
            if aim.is_configured():
                try:
                    res = aim.call_minimax(prompt, image_urls=image_urls, timeout=60)
                    text = (res.get("text", "") or "").strip()
                    if prompt_field == "searchTerms":
                        text = aig.clean_search_terms(text, title=_ai_title_from_product_info(product_info))
                    results[f] = {"text": text, "imagesUsed": res.get("imagesUsed", 0), "fallback": "minimax"}
                    values[f] = _ai_batch_value_for_field(f, text)
                except Exception as fallback_err:
                    results[f] = {"error": f"Gemini: {primary_err}; MiniMax: {fallback_err}"}
            else:
                results[f] = {"error": str(primary_err)}

    return {"ok": True, "results": results, "values": values}


def _ai_fill_copygen(fields, product_info, country, image_urls) -> Dict[str, Any]:
    """provider=copygen:用 copy_gen_job 的 APINebula 文案引擎(模型见 copy_gen_job.COPY_MODEL_NAME)一次性生成全套文案,按字段名回填。
    与每日文案定时任务同引擎,保证按需重写与批量生成风格一致。不写库,仅返回 values 供表单填充。"""
    from listing.services import copy_gen_job as cg
    from listing.services import ai_gemini as aig

    pi = product_info if isinstance(product_info, dict) else {}
    product_name = str(pi.get("productName") or pi.get("product_name") or pi.get("productType") or "").strip()
    if not product_name:
        raise HTTPException(400, "缺少产品名(productInfo.productName)")
    sku = str(pi.get("sku") or "").strip()
    developer = developer_from_product_info(pi)
    image_url = image_urls[0] if image_urls else ""
    try:
        parsed = cg.generate_copy_fields_for_ui(
            product_name=product_name, sku=sku, developer=developer,
            image_url=image_url, country=country, target_keywords="",
        )
    except Exception as e:
        raise HTTPException(502, f"文案生成失败: {e}")

    piece = {
        "title": parsed.get("title", "") or "",
        "bullets": parsed.get("bullets", "") or "",
        "description": parsed.get("description", "") or "",
        "searchTerms": parsed.get("search_terms", "") or "",
    }
    title_for_st = parsed.get("title", "") or ""
    results: Dict[str, Any] = {}
    values: Dict[str, Any] = {}
    for f in fields:
        f = str(f).strip()
        if not f:
            continue
        pf = _ai_batch_prompt_field(f)
        text = piece.get(pf)
        if text is None:  
            text = parsed.get("item_highlights", "") or ""
        if pf == "searchTerms":
            text = aig.clean_search_terms(text, title=title_for_st)
        results[f] = {"text": text, "provider": "copygen"}
        values[f] = _ai_batch_value_for_field(f, text)
    return {"ok": True, "results": results, "values": values}


def _ai_title_from_product_info(product_info: Any) -> str:
    """从 productInfo 里尽力取标题(给 search terms 去重用,取不到返回空串)。"""
    if not isinstance(product_info, dict):
        return ""
    parts = []
    for key in ("title", "item_name", "seoTitle", "finalTitle", "productName", "name"):
        v = product_info.get(key)
        if isinstance(v, str) and v.strip():
            parts.append(v.strip())
    return " ".join(parts)






_AI_FIELD_ALIASES = {
    "keywords": "searchTerms",
    "search_terms": "searchTerms",
    "generic_keyword": "searchTerms",
    "item_name": "title",
    "product_description": "description",
    "bullet_point": "bullets",
}


def _ai_batch_prompt_field(name: str) -> str:
    if name == "item_name":
        return "title"
    if name == "product_description":
        return "description"
    if name == "generic_keyword":
        return "searchTerms"
    if name == "bullet_point":
        return "bullets"
    return name


def _copy_rewrite_rules(prompt_field: str) -> str:
    """See the collaboration README for environment and data scope."""
    base = (
        "\n\nCRITICAL - image is the source of truth:\n"
        "- FIRST look at the attached product images and identify what the product actually is.\n"
        "- If any provided text (existing title/copy/competitor data) contradicts the images, "
        "IGNORE the text and write for the product shown in the images.\n"
        "- Never mention a product category that is not visible in the images.\n"
    )
    if prompt_field == "title":
        base += (
            "\nTitle rules (mandatory - these OVERRIDE any earlier title instructions, "
            "including max length and brand-first format):\n"
            "- Structure: product name + core differentiator + use scenario / target user. "
            "Write it so an AI (and Amazon's systems) can instantly tell what the product is.\n"
            "- Natural language only: no keyword stuffing, no repeated keywords, no endless attribute piling.\n"
            "- HARD LIMIT 75 characters INCLUDING spaces - write it to fit in one pass, do not rely on truncation.\n"
            "- Do NOT start with the brand name.\n"
            "- Forbidden words/patterns: Best, Premium, High Quality, Gift for Men Women, Multiple Use, "
            "repeated head keywords, meaningless adjectives.\n"
            "- Material/scenario/compatibility that does not fit: leave it out of the title "
            "(it belongs in Item Highlights, then bullets and description).\n"
        )
    elif prompt_field != "searchTerms":
        
        base += (
            "\n- Carry the overflow: details that do not fit the 75-char title "
            "(material, scenarios, compatibility) belong here.\n"
        )
    return base


def _ai_batch_field_constraints(desc: Dict[str, Any]) -> str:
    if not desc:
        return ""
    parts = [
        "\n\nTarget Amazon attribute:",
        f"- name: {desc.get('name') or ''}",
        f"- title: {desc.get('title') or desc.get('name') or ''}",
    ]
    if desc.get("description"):
        parts.append(f"- description: {desc.get('description')}")
    if desc.get("name") == "product_description":
        parts.append("- write continuous description prose, not five selling-point blocks")
        parts.append("- no emoji separators, uppercase feature headings, package lists, specifications, or note sections")
    enum_values = desc.get("enum")
    if isinstance(enum_values, list) and enum_values:
        enum_names = desc.get("enumNames") if isinstance(desc.get("enumNames"), list) else []
        options = []
        for i, v in enumerate(enum_values[:120]):
            label = enum_names[i] if i < len(enum_names) else ""
            options.append(f"{v} ({label})" if label else str(v))
        parts.append("- valid values: " + "; ".join(options))
        parts.append("Return exactly ONE valid value code from the list above. No explanation.")
    if desc.get("maxLength"):
        parts.append(f"- max length: {desc.get('maxLength')}")
    parts.append("Return only the field value.")
    return "\n".join(parts)


def _ai_batch_value_for_field(name: str, text: str) -> Any:
    if name == "bullet_point":
        return [
            line.strip().lstrip("-*0123456789. )")
            for line in text.splitlines()
            if line.strip()
        ][:5]
    return text


@router.get("/competitor-fetch")
def competitor_fetch(
    asin: str = Query("", description="ASIN 或包含 ASIN 的 Amazon URL"),
    url: str = Query("", description="备用入参,跟 asin 二选一"),
    country: str = Query("", description="ISO 国家码;空 → 从 site / url 推断"),
    site: str = Query("", description="站点 abbr (UK/DE/...)"),
    language: str = Query("", description="语言; 空则按站点选择默认值(DE=de_DE, US=en_US, 其他=en_GB)"),
    marketplaceId: str = Query("", description="SP-API marketplace id, 用于 catalog 反查 browse classification"),
    _: User = Depends(_menu_dep),
):
    """竞品信息抓取 —— 走 SP-API Catalog Items(官方目录,替代 RapidAPI)。

    返 `{ok, asin, country, marketplaceId, data}`;data 对齐 normalizeCompetitorData
    (asin/title/brand/categoryPath/bestSellersRank/suggestions/catalogProductType/…)。
    类目/BSR/属性/父子变体/图片走官方目录;价格/评分/评论/销量 SP-API 不提供(留空,前端已容错)。
    单次 catalog 调用即含 browse classification,不再需要第二次反查。
    """
    from listing.services import competitor_rapidapi as crp
    from listing.services import competitor_spapi as csp

    real_asin = crp.extract_asin(asin) or crp.extract_asin(url)
    if not real_asin:
        raise HTTPException(400, "Invalid or missing ASIN/URL")

    real_country = (country or "").upper().strip()
    if not real_country:
        real_country = crp.site_abbr_to_rapid_country(site) or crp.country_from_amazon_url(url) or ""

    
    mp = (marketplaceId or "").strip()
    if not mp:
        mp = csp.marketplace_id_for_country(real_country) or csp.marketplace_id_for_country(site)
    if not mp:
        raise HTTPException(400, "需要 marketplaceId 或可识别的站点(country/site)来查 SP-API 目录")
    if not real_country:
        real_country = (csp._marketplaces_config().get(mp) or {}).get("country") or ""

    
    
    
    scraper_cfg = (config.get("listing") or {}).get("competitor_scraper") or {}
    scraped_norm = None
    if bool(scraper_cfg.get("enabled", True)) and real_country:
        try:
            from listing.services import competitor_scraper as cscr
            raw = cscr.fetch_product_details(real_asin, real_country)
            scraped_norm = crp.normalize_competitor_data(raw)
            if scraped_norm is not None:
                print(f"[competitor-fetch] 自研爬虫命中 {real_asin}@{real_country}"
                      f"(类目层级 {len(scraped_norm.get('categoryPath') or [])})")
        except Exception as e:
            print(f"[competitor-fetch] 自研爬虫失败,回落 SP-API 目录: {e}")

    
    
    cat_norm = None
    try:
        cat = sc.call_with_marketplace_auth(
            get_db_engine(), mp,
            lambda auth: spa.search_catalog_items(
                refresh_token=auth["refresh_token"],
                marketplace_id=mp,
                region=auth.get("region"),
                identifiers=real_asin,
                identifiers_type="ASIN",
                included_data=csp._CATALOG_INCLUDED_DATA,
                page_size=1,
            ),
        )
        items = cat.get("items") or []
        cat_norm = csp.normalize_catalog_competitor(items[0], mp) if items else None
    except spa.SpApiError as e:
        if scraped_norm is None:
            raise HTTPException(e.status_code or 502, f"SP-API 目录查询失败: {e}")
        print(f"[competitor-fetch] SP-API 目录失败(已有爬虫数据,忽略): {e}")
    except Exception as e:
        if scraped_norm is None:
            raise HTTPException(502, f"SP-API 目录查询失败: {e}")
        print(f"[competitor-fetch] SP-API 目录失败(已有爬虫数据,忽略): {e}")

    if scraped_norm is not None:
        normalized = scraped_norm
        if cat_norm:
            for k in ("catalogProductType", "catalogBrowseClassification", "parentAsin",
                      "variationTheme", "variations", "salesRanks"):
                v = cat_norm.get(k)
                if v and not normalized.get(k):
                    normalized[k] = v
            if not normalized.get("bestSellersRank") and cat_norm.get("bestSellersRank"):
                normalized["bestSellersRank"] = cat_norm["bestSellersRank"]
            cb = cat_norm.get("catalogBrowseClassification")
            if cb:
                crp.merge_catalog_browse_classification(normalized, cb)
        normalized["dataSource"] = "self-scraper" + ("+catalog" if cat_norm else "")
    else:
        normalized = cat_norm

    return {
        "ok": True,
        "asin": real_asin,
        "country": real_country,
        "marketplaceId": mp,
        "urlCountry": crp.country_from_amazon_url(url),
        "siteCountry": crp.site_abbr_to_rapid_country(site),
        "data": normalized,
    }


@router.get("/catalog-search")
def catalog_search(
    marketplaceId: str = Query(..., min_length=10),
    keywords: str = Query("", description="模糊关键词"),
    identifiers: str = Query("", description="ASIN/UPC 等具体识别码"),
    identifiersType: str = Query("", description="ASIN / UPC / EAN / ISBN"),
    brandNames: str = Query(""),
    pageSize: int = Query(10, ge=1, le=20),
    _: User = Depends(_menu_dep),
):
    """See the collaboration README for environment and data scope."""
    if not keywords and not identifiers:
        raise HTTPException(400, "Provide keywords OR identifiers")
    try:
        result = sc.call_with_marketplace_auth(
            get_db_engine(), marketplaceId,
            lambda auth: spa.search_catalog_items(
                refresh_token=auth["refresh_token"],
                marketplace_id=marketplaceId,
                region=auth.get("region"),
                keywords=keywords or None,
                identifiers=identifiers or None,
                identifiers_type=(identifiersType or None) and identifiersType.upper(),
                brand_names=brandNames or None,
                page_size=pageSize,
            ),
        )
    except spa.SpApiError as e:
        raise HTTPException(e.status_code or 502, str(e))
    except Exception as e:
        raise HTTPException(502, f"catalog search failed: {e}")

    items_out = [
        {
            "asin": it.get("asin"),
            "summaries": it.get("summaries") or [],
            "identifiers": it.get("identifiers") or [],
            "images": it.get("images") or [],
        }
        for it in (result.get("items") or [])
    ]
    return {
        "ok": True,
        "marketplaceId": marketplaceId,
        "numberOfResults": result.get("numberOfResults") or 0,
        "items": items_out,
    }


@router.get("/shop-brands", response_model=ShopBrandsOut)
def list_shop_brands(
    sid: int = Query(..., ge=1, description="Lingxing 店铺 sid"),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    
    if not is_admin(current_user):
        scope = _user_store_scope(current_user, db) or []
        
        engine = get_db_engine()
        from sqlalchemy import text as _sql_text
        with engine.connect() as conn:
            shop_row = conn.execute(
                _sql_text("SELECT Shop_Name FROM amz_shop_list WHERE sid = :sid LIMIT 1"),
                {"sid": str(sid)},
            ).mappings().first()
        if not shop_row or shop_row["Shop_Name"] not in scope:
            raise HTTPException(403, f"无权访问店铺 sid={sid}")
    rows = q.fetch_shop_brands(get_db_engine(), str(sid))
    return ShopBrandsOut(
        ok=True,
        sid=sid,
        brands=[ShopBrandItem(brand=r["brand"], count=r["count"]) for r in rows],
    )


@router.get("/listing-item")
def get_listing_item(
    sku: str = Query(..., min_length=1),
    marketplaceId: str = Query(..., min_length=10),
    shopId: Optional[int] = Query(None),
    includedData: str = Query("issues,summaries,attributes"),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    engine = get_db_engine()
    shop = None
    auth = None
    if shopId is not None:
        shop = lr.find_shop_for_listing_record(
            engine, shop_id=shopId, store_names=_user_store_scope(current_user, db)
        )
        if not shop:
            raise HTTPException(404, "Shop was not found or is not allowed.")
        marketplaceId = shop.get("marketplace_id") or marketplaceId

    
    if not is_admin(current_user):
        my_name = (current_user.full_name or "").strip()
        row = q.fetch_product_detail(engine, sku)
        if row and my_name:
            owners = q.product_developer_owner_names(row)
            if my_name not in owners:
                if shopId is None or not can_use_legacy_product(current_user, db, sku):
                    raise HTTPException(403, f"无权访问 SKU '{sku}'")
    try:
        auth = _resolve_sp_auth_for_listing_request(
            engine, shop_id=shopId, marketplace_id=marketplaceId
        )
        result = spa.get_listings_item(
            refresh_token=auth["refresh_token"],
            seller_id=auth["seller_id"],
            sku=sku,
            marketplace_id=marketplaceId,
            region=auth.get("region"),
            included_data=includedData,
        )
    except spa.SpApiError as e:
        _record_listing_query_failure(engine, shop=shop, auth=auth, sku=sku, marketplace_id=marketplaceId, exc=e)
        raise HTTPException(e.status_code or 502, str(e))
    except Exception as e:
        _record_listing_query_failure(engine, shop=shop, auth=auth, sku=sku, marketplace_id=marketplaceId, exc=e)
        raise HTTPException(502, f"getListingsItem failed: {e}")
    try:
        lr.record_listing_observation(
            engine, shop=shop if shopId is not None else None, auth=auth, sku=sku,
            marketplace_id=marketplaceId, amazon_result=result,
            actor_name=(current_user.full_name or "").strip())
    except Exception as exc:
        logging.getLogger(__name__).warning("Listing observation not saved (%s)", type(exc).__name__)
    return {"ok": True, "sku": sku, **result}


@router.post("/listing-patch")
async def patch_listing(request: Request, current_user: User = Depends(_menu_dep)):
    body = await request.json()
    
    return await run_in_threadpool(_patch_listing_impl, body, current_user)


def _patch_listing_impl(body: Dict[str, Any], current_user: User) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    sku = str((body.get("sku") or body.get("sellerSku") or "")).strip()
    product_type = str((body.get("productType") or "")).strip()
    marketplace_id = str((body.get("marketplaceId") or "")).strip()
    patches = body.get("patches") or []
    if not (sku and product_type and marketplace_id and isinstance(patches, list) and patches):
        raise HTTPException(400, "sku, productType, marketplaceId, and patches[] are required")

    if not is_admin(current_user):
        my_name = (current_user.full_name or "").strip()
        engine = get_db_engine()
        row = q.fetch_product_detail(engine, sku)
        if row and my_name:
            owners = q.product_developer_owner_names(row)
            if my_name not in owners:
                raise HTTPException(403, f"无权修改 SKU '{sku}'")

    
    try:
        from listing.services import trademark_blocklist as tb
        _tm = tb.scan_patches(get_db_engine(), patches)
    except Exception as _e:  # noqa: BLE001
        print(f"[listing] trademark scan (patch) skipped: {_e}")
        _tm = []
    if _tm:
        _d = "、".join(f"{lbl}「{tm}」" for lbl, tm in _tm)
        raise HTTPException(
            422,
            f"改动的文案含疑似第三方商标/IP:{_d} —— 会被判「商标徽标滥用」下架并扣账户健康,已拦截未提交。"
            f"请删掉这些品牌词再改。若确属自有品牌或误报,请让管理员在「商标黑名单」里调整。",
        )

    auth = None

    def record_patch(result):
        if not auth:
            return
        try:
            engine = get_db_engine()
            shop = lr.find_shop_for_listing_record(engine, marketplace_id=marketplace_id,
                                                  seller_id=auth.get("seller_id"))
            lr.upsert_listing_record(engine, shop=shop, auth=auth, sku=sku,
                marketplace_id=marketplace_id, product_type=product_type,
                payload={"productType": product_type, "patches": patches},
                amazon_result={**result, "_lifecycle": {**(result.get("_lifecycle") or {}),
                    "actorName": (current_user.full_name or "").strip()}}, operation="PATCH")
        except Exception as exc:
            logging.getLogger(__name__).warning("Listing patch event not saved (%s)", type(exc).__name__)

    try:
        auth = sc.get_auth_for_marketplace(get_db_engine(), marketplace_id)
        result = spa.patch_listings_item(
            refresh_token=auth["refresh_token"],
            seller_id=auth["seller_id"],
            sku=sku,
            marketplace_id=marketplace_id,
            region=auth.get("region"),
            body={"productType": product_type, "patches": patches},
        )
    except spa.SpApiError as e:
        unknown = not e.status_code or e.status_code in (408, 429) or e.status_code >= 500
        record_patch({**_sp_api_error_result(e), "ok": False,
                      "status": "UNKNOWN" if unknown else "PATCH_FAILED",
                      "_lifecycle": {"stage": "unknown" if unknown else "failure"}})
        raise HTTPException(e.status_code or 502, str(e))
    except Exception as e:
        record_patch({"ok": False, "status": "UNKNOWN",
                      "_lifecycle": {"stage": "unknown", "label": "编辑结果未知，需回查"}})
        raise HTTPException(502, f"patchListingsItem failed: {e}")

    record_patch({"ok": _listing_result_ok(result), **result})
    
    _name, _uid = actor_of(current_user)
    log_event(
        get_db_engine(), event_type=EventType.LISTING_PATCH, actor=_name, actor_uid=_uid,
        sku=sku, title=f"SP-API 改属性:{result.get('status')}",
        detail={"marketplaceId": marketplace_id, "productType": product_type,
                "status": result.get("status"),
                "paths": [str(p.get("path")) for p in patches if isinstance(p, dict)][:20],
                "patchCount": len(patches)},
    )
    return {"ok": (result.get("status") != "INVALID"), **result}


@router.post("/listing-submit", response_model=ValidateOut)
def post_submit(
    body: ValidateIn,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    context: Dict[str, Any] = {}
    try:
        return _post_submit_impl(body, current_user, db, context)
    except Exception as exc:
        
        
        if context and not context.get("finished"):
            stage = "unknown" if context.get("put_started") else "failure"
            code = str(getattr(exc, "status_code", None) or type(exc).__name__)
            detail = getattr(exc, "detail", None)
            try:
                lr.append_listing_lifecycle_event(
                    context["engine"], shop=context["shop"], auth=context["auth"],
                    sku=body.sku, marketplace_id=body.marketplaceId,
                    product_type=body.productType, operation="SUBMIT", stage=stage,
                    status="UNKNOWN" if stage == "unknown" else "LOCAL_INVALID",
                    label="提交结果未知，需回查" if stage == "unknown" else "提交前检查未通过",
                    issues=[{"code": code, "message": str(detail) if detail is not None and stage != "unknown"
                             else "请求结果未确认，请回查 Amazon 状态" if stage == "unknown" else "提交准备异常"}],
                    actor_name=(current_user.full_name or "").strip())
            except Exception as record_exc:
                logging.getLogger(__name__).warning("Listing attempt not saved (%s)", type(record_exc).__name__)
        raise


def _post_submit_impl(body: ValidateIn, current_user: User, db: Session,
                      lifecycle_context: Dict[str, Any]):
    """See the collaboration README for environment and data scope."""
    if not is_admin(current_user):
        my_name = (current_user.full_name or "").strip()
        engine = get_db_engine()
        row = q.fetch_product_detail(engine, body.sku)
        if row and my_name:
            owners = q.product_developer_owner_names(row)
            if my_name not in owners:
                if not can_use_legacy_product(current_user, db, body.sku):
                    raise HTTPException(403, f"无权提交 SKU '{body.sku}'")
                
                shop = q.fetch_shop_by_id(engine, body.shopId, _user_store_scope(current_user, db)) if body.shopId else None
                if not shop:
                    raise HTTPException(403, "使用本组历史产品提交 Listing 必须选择有权限的店铺")

    engine = get_db_engine()
    try:
        auth = _resolve_sp_auth_for_listing_request(engine, body, require_shop=True)
    except Exception as e:
        raise _spa_error_to_http(e)

    lifecycle_context.update(engine=engine, auth=auth,
        shop=_listing_history_shop(engine, body, auth, store_names=_user_store_scope(current_user, db)))
    copy_failure = _copy_validation_failure(body, "PUBLISH")
    if copy_failure:
        _record_listing_history(engine, body=body, auth=auth, payload_body=None,
            result={"ok": False, "status": "LOCAL_INVALID", "issues": copy_failure.issues},
            operation="LOCAL_VALIDATION", store_names=_user_store_scope(current_user, db))
        return copy_failure
    issue_locale = body.issueLocale or sc.language_tag_for_marketplace(body.marketplaceId)
    
    try:
        prepared_attrs = _prepare_sp_api_attributes(
            engine, _listing_request_attributes(body), body.sku,
            product_type=body.productType, marketplace_id=body.marketplaceId, shop_id=body.shopId,
            fulfillment_intent=body.fulfillmentIntent or "",
            fresh_schema=True,  
        )
    except HTTPException:
        raise
    except Exception as e:
        _report_server_exception(engine, body, stage="submit-prepare", exc=e)
        raise HTTPException(500, f"提交准备阶段服务器异常({type(e).__name__}): {e} — 已自动上报技术,请稍后重试")
    copy_failure = _copy_validation_failure(body, "PUBLISH", prepared_attrs)
    if copy_failure:
        _record_listing_history(engine, body=body, auth=auth, payload_body=None,
            result={"ok": False, "status": "LOCAL_INVALID", "issues": copy_failure.issues},
            operation="LOCAL_VALIDATION", store_names=_user_store_scope(current_user, db))
        return copy_failure
    
    
    if getattr(body, "skipMainImage", False):
        _img_keys = ["main_product_image_locator", "swatch_product_image_locator"] + [
            f"other_product_image_locator_{i}" for i in range(1, 9)
        ]
        _stripped = [k for k in _img_keys if prepared_attrs.pop(k, None) is not None]
        if _stripped:
            print(f"[listing-submit] skipMainImage:剥掉 {len(_stripped)} 个图片属性,建不带图空壳 SKU={body.sku}")
    
    
    
    _assert_offer_priced(prepared_attrs)
    
    
    
    
    
    
    _mig_cfg = (config.get("listing") or {}).get("main_image_guard") or {}
    if _mig_cfg.get("enabled", True):
        try:
            _mig_err, _mig_warn = main_image_guard.check(
                prepared_attrs, skip_main_image=bool(getattr(body, "skipMainImage", False)),
                sku=body.sku)
        except Exception as e:                      # noqa: BLE001
            
            print(f"[listing-submit] 主图闸门自身异常(放行):{type(e).__name__}: {e}")
            _mig_err, _mig_warn = [], []
        for _w in _mig_warn:
            print(f"[listing-submit] 主图提醒 SKU={body.sku}: {_w}")
        if _mig_err and _mig_cfg.get("block", True):
            raise HTTPException(422, "主图不合规,已拦截提交:" + ";".join(_mig_err))
        if _mig_err:
            print(f"[listing-submit] 主图不合规但闸门为告警模式,放行 SKU={body.sku}: {_mig_err}")
    
    
    if getattr(body, "priceUnconfirmedDefault", False):
        
        
        
        _auto_ok, _auto_reason = _auto_price_guard_verify(engine, body, prepared_attrs)
        if _auto_ok:
            print(f"[listing-submit] 价格守卫·自动化核验放行 SKU={body.sku}: {_auto_reason}")
        else:
            raise HTTPException(
                422,
                "价格未确认:当前售价仍是系统按采购成本估算的「建议价」,尚未手动确认。"
                "请在工作台核对并修改售价(或在提交确认框点「确认」)后再提交,避免成本价误上线。"
                + (f"(自动化核验未通过:{_auto_reason})" if _auto_reason else ""),
            )
    
    
    if _auto_apply_gtin_exemption(
        prepared_attrs, engine=engine, product_type=body.productType, marketplace_id=body.marketplaceId
    ):
        print(f"[listing-submit] auto-applied GTIN exemption for {body.sku}/{body.productType}")
    if _missing_product_identity(prepared_attrs):
        raise HTTPException(
            422,
            "商品身份缺失:既未勾选「GTIN 豁免」,也没填 GTIN/UPC/EAN,更没关联现有 ASIN,"
            "Amazon 无法识别该商品(会返回 8560)。请在工作台勾选「GTIN 豁免」(无条码新品),"
            "或填写商品条码,或关联一个现有 ASIN 后再提交。",
        )
    _real_pt = _known_amazon_product_type(engine, body.sku, body.marketplaceId)
    if _real_pt and _real_pt != body.productType:
        raise HTTPException(
            422,
            f"商品类型不符:提交的 productType={body.productType},但该商品在 Amazon 的真实类型是 {_real_pt}。"
            f"请在工作台把「商品类型」改为 {_real_pt} 后重新提交(否则会发到错误类目)。",
        )
    _assert_no_third_party_trademark(engine, prepared_attrs)
    _assert_variation_role_compatible(
        auth=auth,
        sku=body.sku,
        marketplace_id=body.marketplaceId,
        incoming_attributes=prepared_attrs,
    )
    
    
    prepared_attrs, _parent_stripped = _strip_parent_only_attributes(prepared_attrs)
    if _parent_stripped:
        print(f"[listing-submit] 变体父体 {body.sku} 已剥离不可售容器禁用字段: {_parent_stripped}")
    payload_body = {
        "productType": body.productType,
        "requirements": "LISTING",
        "attributes": prepared_attrs,
    }
    try:
        lr.record_listing_input_changes(engine, shop=lifecycle_context["shop"], auth=auth,
            sku=body.sku, marketplace_id=body.marketplaceId, payload=payload_body,
            actor_name=(current_user.full_name or "").strip())
    except Exception as exc:
        logging.getLogger(__name__).warning("Listing input changes not saved (%s)", type(exc).__name__)
    try:
        lr.append_listing_lifecycle_event(
            engine, shop=lifecycle_context["shop"], auth=auth, sku=body.sku,
            marketplace_id=body.marketplaceId, product_type=body.productType,
            operation="SUBMIT", status="SUBMITTING", stage="submitting",
            actor_name=(current_user.full_name or "").strip())
    except Exception as exc:
        logging.getLogger(__name__).warning("Listing intent not saved (%s)", type(exc).__name__)
    lifecycle_context["put_started"] = True
    try:
        result = spa.put_listings_item(
            refresh_token=auth["refresh_token"],
            seller_id=auth["seller_id"],
            sku=body.sku,
            marketplace_id=body.marketplaceId,
            region=auth.get("region"),
            mode=None,  
            issue_locale=issue_locale,
            body=payload_body,
        )
    except spa.SpApiError as e:
        result = _sp_api_error_result(e)
        if not e.status_code or e.status_code in (408, 429) or e.status_code >= 500:
            result["_lifecycle"] = {"stage": "unknown", "label": "提交结果未知，需回查"}
    except Exception as e:
        raise _spa_error_to_http(e)

    lifecycle_context["put_started"] = False
    result = {**result, "_lifecycle": {**(result.get("_lifecycle") or {}),
                                      "actorName": (current_user.full_name or "").strip()}}
    result_ok = _listing_result_ok(result)
    record = _record_listing_history(
        engine, body=body, auth=auth, payload_body=payload_body, result=result,
        operation="SUBMIT", store_names=_user_store_scope(current_user, db))
    lifecycle_context["finished"] = True
    _learn_required_from_issues(engine, body.productType, body.marketplaceId, result.get("issues") or [])
    _maybe_refresh_schema_on_issues(engine, body.productType, body.marketplaceId, result.get("issues") or [])
    try:
        sc.log_validation_issues(
            engine, product_type=body.productType, marketplace_id=body.marketplaceId,
            sku=body.sku, issues=result.get("issues") or [],
        )
    except Exception as e:
        print(f"[listing] issue log skipped: {e}")

    
    _name, _uid = actor_of(current_user)
    log_event(
        engine, event_type=EventType.LISTING_SUBMIT, actor=_name, actor_uid=_uid,
        sku=body.sku, title=f"SP-API 提交上架:{result.get('status')}",
        detail={"marketplaceId": body.marketplaceId, "productType": body.productType,
                "status": result.get("status"), "ok": result_ok,
                "submissionId": result.get("submissionId"),
                "issuesCount": len(result.get("issues") or [])},
    )

    return ValidateOut(
        ok=result_ok,
        status=result.get("status"),
        sku=body.sku,
        submissionId=result.get("submissionId"),
        issues=result.get("issues") or [],
        mode="PUBLISH",
        sentPayload=payload_body,
        record=record,
    )


@router.get("/listing-schema-diff")
def listing_schema_diff(
    productType: str = Query(..., min_length=1),
    marketplaceId: str = Query(..., min_length=10),
    localeA: str = Query("en_US"),
    localeB: str = Query("zh_CN"),
    _: User = Depends(_menu_dep),
):
    """对比同一 PT 在 2 个 locale 下的 schema, 找属性名/枚举值/required 集差异。

    返回 {ok, onlyInA, onlyInB, requiredOnlyInA, requiredOnlyInB, enumDiffs}。
    """
    engine = get_db_engine()
    try:
        schema_a = sc.get_schema(engine, marketplace_id=marketplaceId, product_type=productType, locale=localeA)
        schema_b = sc.get_schema(engine, marketplace_id=marketplaceId, product_type=productType, locale=localeB)
    except Exception as e:
        raise HTTPException(502, f"schema 获取失败: {e}")

    props_a = ((schema_a.get("schema") or {}).get("properties")) or {}
    props_b = ((schema_b.get("schema") or {}).get("properties")) or {}
    req_a = set((schema_a.get("schema") or {}).get("required") or [])
    req_b = set((schema_b.get("schema") or {}).get("required") or [])

    only_in_a = sorted(set(props_a.keys()) - set(props_b.keys()))
    only_in_b = sorted(set(props_b.keys()) - set(props_a.keys()))

    enum_diffs: Dict[str, Dict[str, Any]] = {}
    common = set(props_a.keys()) & set(props_b.keys())
    for k in common:
        ea = json.dumps((props_a[k] or {}).get("enum") or [], sort_keys=True)
        eb = json.dumps((props_b[k] or {}).get("enum") or [], sort_keys=True)
        if ea != eb:
            enum_diffs[k] = {"a": (props_a[k] or {}).get("enum"), "b": (props_b[k] or {}).get("enum")}

    return {
        "ok": True,
        "productType": productType,
        "marketplaceId": marketplaceId,
        "localeA": localeA, "localeB": localeB,
        "onlyInA": only_in_a, "onlyInB": only_in_b,
        "requiredOnlyInA": sorted(req_a - req_b),
        "requiredOnlyInB": sorted(req_b - req_a),
        "enumDiffs": enum_diffs,
        "schemaChecksumA": schema_a.get("schemaChecksum"),
        "schemaChecksumB": schema_b.get("schemaChecksum"),
    }


@router.get("/init-defaults-audit")
def init_defaults_audit(
    marketplaceId: str = Query(..., min_length=10),
    locale: str = Query("en_US"),
    _: User = Depends(_menu_dep),
):
    """扫一遍 PT 列表,统计每个 PT 的 required 字段数量(粗略 init defaults 兼容性)。"""
    engine = get_db_engine()
    try:
        pt_data = sc.get_product_type_list(engine, marketplace_id=marketplaceId)
    except Exception as e:
        raise HTTPException(502, f"PT list 拉取失败: {e}")

    pts = pt_data.get("productTypes") or []
    summary = {"marketplaceId": marketplaceId, "locale": locale, "totalPts": len(pts)}
    return {"ok": True, **summary, "sample": [{"name": p.get("name"), "displayName": p.get("displayName")} for p in pts[:30]]}


@router.get("/auth-debug")
def auth_debug(current_user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """sp_shop_auth 全表 dump(admin only)— 不返 refresh_token 明文,只返长度/region/marketplace。"""
    engine = get_db_engine()
    from sqlalchemy import text as _sql_text
    with engine.connect() as conn:
        rows = conn.execute(_sql_text(
            "SELECT id, name, marketplace_id, region, is_active, seller_id, LENGTH(refresh_token) AS rt_len "
            "FROM sp_shop_auth ORDER BY id"
        )).mappings().all()
    return {
        "ok": True,
        "count": len(rows),
        "rows": [dict(r) for r in rows],
        "envHasClientId": bool((config.get("listing") or {}).get("sp_api", {}).get("client_id")),
        "envHasClientSecret": bool((config.get("listing") or {}).get("sp_api", {}).get("client_secret")),
        "envHasAwsKey": bool((config.get("listing") or {}).get("sp_api", {}).get("aws_access_key_id")),
    }


@router.post("/admin/sync-legacy-data")
def sync_legacy_listing_data(
    body: Optional[Dict[str, Any]] = Body(None),
    current_user: User = Depends(require_admin),
):
    """旧 business_db → listing.database 补数(admin only)。

    body:
    - execute: false(default) 只 dry-run;true 执行补数
    - tables: 可选表名数组;空则同步 Listing 相关表
    - rowLimit: 可选,每表最多扫描多少行(调试用)
    """
    payload = body or {}
    tables = payload.get("tables")
    if tables is not None and not isinstance(tables, list):
        raise HTTPException(400, "tables must be a list")
    row_limit = payload.get("rowLimit")
    try:
        row_limit_int = int(row_limit) if row_limit not in (None, "") else None
        res = lds.sync_legacy_to_listing_db(
            tables=tables,
            execute=bool(payload.get("execute")),
            row_limit=row_limit_int,
        )
    except Exception as e:
        raise HTTPException(400, f"legacy sync failed: {e}")
    return res


@router.post("/normalize-debug")
async def normalize_debug(request: Request, _: User = Depends(_menu_dep)):
    body = await request.json()
    """本地跑 listing_normalizer.build_payload_from_draft + 返回 sanitized payload(dry-run, 不打 SP-API)。

    请求体: 跟 /listing-payload 一致(`{shop, source, listing}` 或 `{listing}`)
    """
    draft = body or {}
    try:
        payload = build_payload_from_draft(draft)
    except Exception as e:
        raise HTTPException(400, f"normalize 失败: {e}")
    return {
        "ok": True,
        "payload": payload,
        "attributesCount": len(payload.get("attributes") or {}),
        "productType": payload.get("productType"),
    }













@router.get("/artwork-public-overview")
def get_artwork_public_overview(
    period: str = Query("month", pattern="^(week|month)$"),
    date: str = Query("", description="期间内任一天 YYYY-MM-DD，空为今天"),
    intakeScope: str = Query("year", pattern="^(year|all)$"),
    scope: str = Query("mine", pattern="^(mine|all|team)$"),
    teamId: int = Query(0, ge=0),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """仅运营菜单可读；本人按姓名、本组按当前负责人关系，全部沿用共享进度范围。"""
    from datetime import date as calendar_date
    from listing.services.artwork_public_overview import get_overview, period_bounds, filter_active_people, get_precision_overview, precision_members
    from listing.services.artwork_team_scope import resolve_team_scope

    try:
        anchor = calendar_date.fromisoformat(date) if date else calendar_date.today()
        if not 2000 <= anchor.year <= 2100:
            raise ValueError("日期超出统计范围")
        period_bounds(period, anchor)
    except ValueError as exc:
        raise HTTPException(422, "请提供有效日期（2000 至 2100 年，YYYY-MM-DD）") from exc
    team = resolve_team_scope(current_user, db, teamId if scope == "team" else 0)
    if scope == "team":
        if not team["canViewTeam"]:
            raise HTTPException(403, "仅部门组长可查看本组作图汇总")
        names = {member["name"] for member in team["members"]}
        db.rollback()  
        result = get_overview(get_db_engine(), period, anchor, intakeScope, requester=names, include_all=True)
        people = {person["name"]: person for person in result["requesters"]}
        result["requesters"] = [dict(people.get(member["name"]) or
                                    {"name": member["name"], "previousCompleted": 0, "previousMonthCompleted": 0,
                                     **dict.fromkeys(result["totals"], 0)}, teams=member["teams"])
                                for member in team["members"]]
        result["precision"] = None  
        selected_teams = [item["name"] for item in team["teams"] if not teamId or item["id"] == teamId]
        result["scopeName"] = "本组 · " + "、".join(selected_teams)
        result["excludedMembers"] = team["excludedMembers"]
        result["unnamedMembers"] = team["unnamedMembers"]
    else:
        
        active_names = [name for (name,) in db.query(User.full_name).filter(User.is_active.is_(True)).all()]
        requester = (current_user.full_name or "").strip() if scope == "mine" else None
        result = filter_active_people(get_overview(get_db_engine(), period, anchor, intakeScope, requester=requester), active_names)
        result["scopeName"] = requester if scope == "mine" else "全部运营"
        result["precision"] = get_precision_overview(get_db_engine(), period, anchor, intakeScope, precision_members(db), requester)
    result["scope"] = scope
    result["canViewTeam"] = team["canViewTeam"]
    result["teamOptions"] = team["teams"]
    return result


@router.get("/artwork-public-details")
def get_artwork_public_details(
    state: str = Query(..., pattern="^(unsubmitted|unassigned|pending|returned|submitted_all|submitted|completed|done)$"),
    intakeScope: str = Query("year", pattern="^(year|all)$"),
    dimension: str = Query("requesters", pattern="^(requesters|designers)$"),
    person: str = Query("", max_length=160),
    agedOnly: bool = Query(False),
    page: int = Query(1, ge=1),
    scope: str = Query("mine", pattern="^(mine|all|team)$"),
    teamId: int = Query(0, ge=0),
    period: str = Query("month", pattern="^(week|month)$"),
    date: str = Query(""),
    business: str = Query("bulk", pattern="^(bulk|precision)$"),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """运营只读进度明细；本人和本组范围均不可通过人员/业务线参数绕过。"""
    from datetime import date as calendar_date
    from listing.services.artwork_public_overview import get_details, period_bounds, precision_members
    from listing.services.artwork_team_scope import resolve_team_scope
    try:
        anchor = calendar_date.fromisoformat(date) if date else calendar_date.today()
        if not 2000 <= anchor.year <= 2100:
            raise ValueError("日期超出统计范围")
        period_bounds(period, anchor)
    except ValueError as exc:
        raise HTTPException(422, "请提供有效日期（2000 至 2100 年，YYYY-MM-DD）") from exc
    if scope == "team":
        team = resolve_team_scope(current_user, db, teamId)
        if not team["canViewTeam"]:
            raise HTTPException(403, "仅部门组长可查看本组作图汇总")
        names = {member["name"] for member in team["members"]}
        db.rollback()
        return get_details(get_db_engine(), state=state, intake_scope=intakeScope, dimension=dimension,
                           person=person, aged_only=agedOnly, page=page, requester=names,
                           include_all=True, period=period, anchor=anchor)
    return get_details(get_db_engine(), state=state, intake_scope=intakeScope,
                       dimension=dimension, person=person, aged_only=agedOnly, page=page,
                       requester=(current_user.full_name or "").strip() if scope == "mine" else None,
                       precision=precision_members(db) if business == "precision" else None,
                       period=period, anchor=anchor)


@router.get("/artwork-manager", response_model=ArtworkManagerOut)
def get_artwork_manager(
    month: str = Query("", description='月份 "YYYY-MM",空 → 当月'),
    date: str = Query("", description='日报日期 "YYYY-MM-DD",空 → 今天'),
    period: str = Query("day", description='统计范围: "day" / "month"'),
    search: str = Query("", description="SKU / 品名 / 开发人 子串"),
    tag: str = Query("", description="标签过滤:毛绒发饰 / 钥匙扣 / 包袋 / 零钱包 / 女性用品 / 其他"),
    group: str = Query("", description="组过滤(当前 mwkj 无 marketing_team 表,忽略此参数)"),
    developer: str = Query("", description="开发人过滤(普通员工自动锁定为自己)"),
    sort: str = Query("newest", description="newest / oldest / developer / group / sku"),
    pendingView: str = Query("recent", description="待分配视图: recent(≤30天,默认) / long(长期未处理,>30天) / all"),
    limit: int = Query(30, ge=1, le=200),
    page: int = Query(1, ge=1),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    business_line = _resolve_artwork_business_line(current_user, business_line, db, allow_dispatch=True)
    developer_scope: Optional[str] = None
    designer_names = _resolve_artwork_designer_names(db)
    can_dispatch_all = _can_dispatch_all(current_user)
    try:
        jp_names = set(auto_assign.jp_artwork_designer_names(db)) if can_dispatch_all or business_line == "jingpu" else set()
    except Exception as exc:
        raise HTTPException(503, "暂时无法读取在职美工名单，请稍后重试") from exc
    if _is_additional_artwork_manager(current_user):
        designer_names = list(dict.fromkeys([*designer_names, *sorted(jp_names)]))
    assignment_names = list(dict.fromkeys([*designer_names, *sorted(jp_names)]))
    if not can_dispatch_all:
        developer_scope = (current_user.full_name or "").strip() or None
    if business_line == "jingpu":
        designer_names = sorted(jp_names) if can_dispatch_all else [developer_scope] if developer_scope in jp_names else []
    elif business_line == "puhuo":
        designer_names = [name for name in designer_names if name not in jp_names]

    from listing.services.artwork_trend_workdays import load_month_calendar
    calendar_start, calendar_next, _ = ad._artwork_month_range(month)
    trend_calendar = load_month_calendar(db, calendar_start, calendar_next) if isinstance(period, str) and period.strip().lower() == "month" else None
    res = ad.get_artwork_manager_dashboard(
        get_db_engine(),
        month=month,
        pending_view=pendingView,
        report_date=date,
        period=period,
        search=search,
        tag_filter=tag,
        group_filter=group,
        developer_filter=developer,
        sort=sort,
        limit=limit,
        page=page,
        developer_scope=developer_scope,
        designer_names=designer_names,
        business_line=business_line,
        trend_calendar=trend_calendar,
    )
    
    if not can_dispatch_all:
        assignment_names = [row["name"] for row in res.get("designers", []) if row.get("name")]
    from listing.services.local_image_display import register_page
    register_page(get_db_engine(), res)
    return ArtworkManagerOut(**{
        **res,
        "assignmentDesigners": [
            {"name": name, "displayName": ad.artwork_designer_display_name(name),
             "businessLine": "jingpu" if name in jp_names else "puhuo"}
            for name in assignment_names
        ],
    })


@router.get("/artwork-designer-completions", response_model=ArtworkDesignerCompletionsOut)
def get_artwork_designer_completions(
    designer: str = Query("", description="美工姓名"),
    period: str = Query("day", description='统计范围: "day" / "week" / "month"'),
    date: str = Query("", description='日期 "YYYY-MM-DD",空 → 今天'),
    month: str = Query("", description='月份 "YYYY-MM",空 → 当前月'),
    search: str = Query("", description="SKU / 品名 / 开发人 子串"),
    limit: int = Query(100, ge=1, le=200),
    page: int = Query(1, ge=1),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """美工个人完成 SKU 明细。

    负责人 / admin 可查全部美工;美工组长(部门负责人)可查 {自己+组员};
    普通美工只能查自己的完成明细。
    """
    designer_norm = (designer or "").strip()
    if not _has_artwork_manager_scope(current_user):
        designer_norm = _resolve_artwork_view_designer(current_user, designer_norm, db)
    if not designer_norm:
        raise HTTPException(400, "designer is required")
    business_line = _resolve_artwork_business_line(current_user, business_line, db, designer=designer_norm)
    try:
        res = ad.get_artwork_designer_completions(
            get_db_engine(),
            designer=designer_norm,
            period=period,
            report_date=date,
            month=month,
            search=search,
            limit=limit,
            page=page,
            business_line=business_line,
            strict_business_line=True,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return ArtworkDesignerCompletionsOut(**res)


def _artwork_performance_scope(current_user, db, business_line):
    if business_line not in ("puhuo", "jingpu"):
        raise HTTPException(400, "业务线参数无效")
    roster = _artwork_scope_roster(db)
    names = [row["name"] for row in roster]
    if _has_artwork_manager_scope(current_user):
        return names
    if business_line not in _artwork_allowed_business_lines(current_user, db, roster):
        raise HTTPException(403, "只能查看所属业务线的美工页面和数据")
    allowed = set(get_member_full_names_under_user_as_head(current_user, db))
    allowed.add((current_user.full_name or "").strip())
    return [row["name"] for row in roster
            if row["name"] in allowed and row["businessLine"] == business_line]


@router.get("/artwork-history")
def get_artwork_history(
    month: str = Query(""),
    designer: str = Query("", max_length=64),
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    from listing.services.artwork_history_import import list_archives
    names = _artwork_performance_scope(current_user, db, "jingpu")
    if designer:
        if designer not in names:
            raise HTTPException(403, "无权查看该美工的历史图片")
        names = [designer]
    history_month = month if month in ("all", "unknown") else _perf_month(month)
    return list_archives(get_db_engine(), month=history_month, designer_names=names,
                         page=page, page_size=pageSize)


@router.get("/artwork-quota")
def get_artwork_quota(
    month: str = Query("", description='月份 "YYYY-MM",空 → 当月'),
    businessLine: str = Query("puhuo"),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """美工月度绩效：负责人看在职美工，个人看本人及已有组员范围。"""
    from datetime import datetime as _dt
    month_norm = (month or "").strip() or _dt.now().strftime("%Y-%m")
    if not re.match(r"^\d{4}-\d{2}$", month_norm):
        raise HTTPException(400, 'month 需为 "YYYY-MM"')
    names = _artwork_performance_scope(current_user, db, businessLine)
    if businessLine == "jingpu":
        res = aq.get_month_rows(get_db_engine(), _perf_month(month_norm),
                                business_line=businessLine, designer_names=names)
        return {**res, "canManage": _has_artwork_manager_scope(current_user)}
    
    from listing.services import artwork_dashboard as _ad
    cached = _ad.get_cached_artwork_quota(month_norm)
    if cached is None:
        cached = aq.get_month_rows(get_db_engine(), _perf_month(month_norm))
        _ad.put_cached_artwork_quota(month_norm, cached)
    
    can_manage = _has_artwork_manager_scope(current_user)
    items = [row for row in cached.get("items", []) if can_manage or row["designer"] in names]
    return {**cached, "items": items, "totalSum": round(sum(row["total"] for row in items), 3),
            "canManage": can_manage}


@router.get("/artwork-quota/holds")
def get_artwork_quota_holds(
    month: str = Query("", description='月份 "YYYY-MM",空 → 当月'),
    designer: str = Query("", max_length=64, description="只看这个美工;空 = 全部"),
    businessLine: str = Query("puhuo"),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """挂账明细 —— 绩效卡上那个「待确认 −24 / 驳回未整改 −1」点开就是它。

    ★ 为什么要有:原来只有两个合计数字,美工看到「−24」**无从知道是哪 24 套、
      压在谁手里**,月底只能一个个对表格;而驳回理由是服务层强制必填的,
      运营认真写了却没有任何地方能看到。
    ★ 和卡片上那个数字**同源**(artwork_quota._review_hold_rows),
      永远对得上 —— 写「−24」却列出 23 条,比不给明细更伤信任。
    ★ 不加缓存:这是「点开看看」的低频操作,而且它要回答的正是
      「刚才那张卡处理了没有」—— 45 秒的陈旧数据在这里恰恰最碍事。
    """
    from datetime import datetime as _dt
    month_norm = (month or "").strip() or _dt.now().strftime("%Y-%m")
    if not re.match(r"^\d{4}-\d{2}$", month_norm):
        raise HTTPException(400, 'month 需为 "YYYY-MM"')
    names = _artwork_performance_scope(current_user, db, businessLine)
    if names is not None and designer and designer not in names:
        raise HTTPException(403, "无权查看该美工的挂账明细")
    return aq.review_hold_details(_perf_month(month_norm), designer,
                                  business_line=businessLine, designer_names=names)


@router.post("/artwork-quota")
def post_artwork_quota(
    body: ArtworkQuotaUpsertIn = Body(...),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    _my = (current_user.full_name or "").strip()
    if not (
        _is_artwork_leader(current_user)
        or is_admin(current_user)
        or (_my and str(body.designer or "").strip() == _my)
    ):
        raise HTTPException(403, "只能编辑本人那一行;其它美工与合计由美工负责人维护")
    _resolve_artwork_business_line(current_user, "puhuo", db)
    try:
        row = aq.upsert_row(
            get_db_engine(),
            month=str(body.month or ""),
            designer=str(body.designer or ""),
            target_text=body.targetText,
            completed=body.completed,
            optimized=body.optimized,
            dn_puhuo=body.dnPuhuo,
            dn_aplus=body.dnAplus,
            multi_platform=body.multiPlatform,
            standard_text=body.standardText,
            remark=body.remark,
            updated_by=(current_user.full_name or current_user.username or ""),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    from listing.services import artwork_dashboard as _ad
    _ad.clear_artwork_quota_cache()  
    return {"ok": True, "item": row}


@router.post("/artwork-quota-import")
def post_artwork_quota_import(_: User = Depends(require_admin)):
    """从飞书「数据」sheet 一键导入历史月份(admin)。"""
    try:
        res = aq.import_from_sheet(get_db_engine())
        from listing.services import artwork_dashboard as _ad
        _ad.clear_artwork_quota_cache()
        return res
    except Exception as exc:
        raise HTTPException(500, f"导入失败: {exc}")


def _perf_month(month: str) -> str:
    from datetime import datetime as _dt
    m = (month or "").strip() or _dt.now().strftime("%Y-%m")
    if not re.match(r"^\d{4}-\d{2}$", m):
        raise HTTPException(400, 'month 需为 "YYYY-MM"')
    try:
        _dt.strptime(m, "%Y-%m")
    except ValueError:
        raise HTTPException(400, "月份无效")
    return m


@router.get("/artwork-perf")
def get_artwork_perf(
    month: str = Query("", description='月份 "YYYY-MM",空 → 当月'),
    current_user: User = Depends(_artwork_dep),
    businessLine: str = Query("puhuo"),
    db: Session = Depends(get_db),
):
    """美工绩效(铺货)报表 — 预览 JSON(各美工本月完成 SKU 明细)。限美工负责人 / admin。"""
    if not _has_artwork_manager_scope(current_user):
        raise HTTPException(403, "仅美工负责人可查看绩效报表")
    from listing.services import artwork_perf_report as apr
    names = None if businessLine == "puhuo" else _artwork_performance_scope(current_user, db, businessLine)
    return apr.build_report(get_db_engine(), _perf_month(month),
                            business_line=businessLine, designer_names=names)


@router.get("/artwork-perf.xlsx")
def get_artwork_perf_xlsx(
    month: str = Query("", description='月份 "YYYY-MM"'),
    current_user: User = Depends(_artwork_dep),
    businessLine: str = Query("puhuo"),
    db: Session = Depends(get_db),
):
    """美工绩效(铺货)报表 — 下载 xlsx。限美工负责人 / admin。"""
    if not _has_artwork_manager_scope(current_user):
        raise HTTPException(403, "仅美工负责人可下载绩效报表")
    from urllib.parse import quote
    from listing.services import artwork_perf_report as apr
    m = _perf_month(month)
    names = None if businessLine == "puhuo" else _artwork_performance_scope(current_user, db, businessLine)
    content = apr.render_report_xlsx(apr.build_report(get_db_engine(), m,
        business_line=businessLine, designer_names=names))
    label = "精铺" if businessLine == "jingpu" else "铺货"
    filename = f"美工绩效{label}_{m}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


def _enqueue_combo_group_ai_job_best_effort(engine, group: Dict[str, Any], operator_name: str) -> None:
    """派发 combo 组后把代表成员状态置 queued,供自动出图路径挑走(best-effort 副作用,
    绝不让 assign 请求失败)。

    跨库:product_ops 用自己的 Postgres session 改状态;engine 传 listing 的
    MySQL engine 供解析组成员。variant 组 / 非 combo 由 enqueue_combo_group_job 内部判断跳过。
    """
    if str(group.get("groupType") or "").lower() != "combo":
        return
    try:
        import database as _po_db
        from product_ops.combo_groups import enqueue_combo_group_job

        if _po_db.SessionLocal is None:
            logging.getLogger(__name__).warning(
                "combo 组 %s 派发后合并出图入队跳过:product_ops 库未初始化", group.get("id")
            )
            return
        pdb = _po_db.SessionLocal()
        try:
            enqueue_combo_group_job(
                pdb,
                engine,
                group["id"],
                source="auto",
                requested_by_id=None,
                requested_by_name=operator_name or "system",
            )
        finally:
            pdb.close()
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning(
            "combo 组 %s 派发后合并出图入队失败(不影响分配本身): %s", group.get("id"), exc
        )


def _assignment_identity(current_user, db):
    roster = artwork_dispatch.assignment_roster(db)
    operator = (current_user.full_name or current_user.username or "").strip()
    manager = _can_dispatch_all(current_user)
    artist = operator if any(row["name"] == operator for row in roster) else None
    if not manager and not artist:
        raise aa.ArtworkAssignError("仅在职美工、负责人或有效派单代理可处理美工转派", 403)
    if not manager:
        line = next(row["businessLine"] for row in roster if row["name"] == artist)
        roster = [row for row in roster if row["businessLine"] == line]
    return roster, operator, manager, artist


def _first_assignment_members(engine, *, sku="", group_id=None):
    with engine.connect() as conn:
        return artwork_dispatch.load_subject(conn, sku=sku, group_id=group_id)["skus"]


def _check_first_assignment_owner_scope(engine, skus, current_user):
    if _can_dispatch_all(current_user):
        return
    scope_names = _assign_owner_scope(current_user)
    for member in sorted(set(skus)):
        row = q.fetch_product_detail(engine, member)
        if not row or not (scope_names & set(q.product_developer_owner_names(row))):
            raise HTTPException(403, f"无权给 SKU '{member}' 分配美工")


@router.get("/artwork-assignment-options")
def get_artwork_assignment_options(
    sku: str = Query("", max_length=160),
    groupId: Optional[int] = Query(None, gt=0),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """转派名单与当前任务快照，不改变身份切换和查看他人任务的范围。"""
    try:
        roster, operator, manager, artist = _assignment_identity(current_user, db)
        result = {"assignmentDesigners": roster, "viewerDesigner": artist,
                  "canManageAssignments": manager, "subject": None,
                  "canReassign": False, "canRelease": False, "canDismiss": False, "releaseBlockedReason": ""}
        if sku or groupId:
            with get_db_engine().connect() as conn:
                subject = artwork_dispatch.load_subject(conn, sku=sku, group_id=groupId)
            artwork_dispatch.authorize(subject, operator=operator, can_manage=manager)
            if not manager:
                _assert_artwork_sku_business_line(current_user, db, subject["skus"])
            result.update(subject=artwork_dispatch.public_subject(subject),
                          **artwork_dispatch.capabilities(subject))
            result["canDismiss"] = bool(not subject["designer"] and not subject["_owners"]
                and not subject["_blocked"] and not subject["_completed"]
                and _has_artwork_manager_scope(current_user))
        return result
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))


@router.post("/artwork-reassign")
def post_artwork_reassign(
    body: ArtworkReassignIn,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
    request: Request = None,
):
    try:
        roster, operator, manager, _ = _assignment_identity(current_user, db)
        designer = artwork_dispatch.validate_target(roster, body.designer)
        engine = get_db_engine()
        result = artwork_dispatch.change_assignment(
            engine, sku=body.sku, group_id=body.groupId,
            expected_token=body.expectedToken, operator=operator, operator_uid=actor_of(current_user)[1],
            can_manage=manager, designer=designer, reason=body.reason,
            business_line=None if manager else roster[0]["businessLine"],
        )
        from listing.services.artwork_dispatch_notifications import notify_reassignment
        result.update(notify_reassignment(engine, result, operator=operator,
                      base_url=_request_origin(request) if request else ""))
        return result
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))


@router.post("/artwork-release")
def post_artwork_release(
    body: ArtworkDispatchIn,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """当前接单人退回负责人重新派单，保留运营作图需求，不打回运营。"""
    try:
        roster, operator, manager, _ = _assignment_identity(current_user, db)
        return artwork_dispatch.change_assignment(
            get_db_engine(), sku=body.sku, group_id=body.groupId,
            expected_token=body.expectedToken, operator=operator, operator_uid=actor_of(current_user)[1],
            can_manage=manager, reason=body.reason,
            business_line=None if manager else roster[0]["businessLine"],
        )
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))


@router.post("/artwork-dismiss")
def post_artwork_dismiss(body: ArtworkDispatchIn, current_user: User = Depends(_artwork_dep)):
    """负责人确认运营不再作图，仅移出尚未分配的需求。"""
    if not _has_artwork_manager_scope(current_user):
        raise HTTPException(403, "只有美工负责人可以移出待分配需求")
    operator, uid = actor_of(current_user)
    try:
        return artwork_dispatch.dismiss_unassigned(get_db_engine(), sku=body.sku, group_id=body.groupId,
            expected_token=body.expectedToken, operator=operator, operator_uid=uid, reason=body.reason)
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))


@router.post("/artwork-assign", response_model=ArtworkAssignOut)
def post_artwork_assign(
    body: ArtworkAssignIn,
    request: Request,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    _require_artwork_sets_manager(current_user)
    if body.sets is None:
        raise HTTPException(422, "请填写本次任务的预估套数")
    sku = (body.sku or "").strip()
    engine = get_db_engine()
    
    
    
    from listing.services import artwork_p0 as _p0
    try:
        _check_skus = _first_assignment_members(engine, sku=sku, group_id=body.groupId)
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))
    _check_first_assignment_owner_scope(engine, _check_skus, current_user)
    _blockers = []
    for _cs in _check_skus:
        _miss = _p0.check_assign_readiness(engine, _cs)
        if _miss:
            _blockers.append("%s:%s" % (_cs, ";".join(_miss)))
    if _blockers:
        raise HTTPException(422, "暂不能派单 —— " + " | ".join(_blockers[:10]))
    try:
        roster = artwork_dispatch.assignment_roster(db)
        target = artwork_dispatch.validate_target(roster, body.designer, _check_skus)
        target_line = next(row["businessLine"] for row in roster if row["name"] == target)
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))
    if body.groupId:
        try:
            assigned = ag.assign_group(
                engine,
                body.groupId,
                designer=target,
                operator=(current_user.full_name or current_user.username or "").strip(),
                require_unassigned=True,
                business_line=target_line,
                expected_skus=_check_skus,
                sets=body.sets, member_sets=body.memberSets,
                operator_uid=actor_of(current_user)[1],
            )
        except aa.ArtworkAssignError as exc:
            raise HTTPException(exc.status_code, str(exc))
        except (ValueError, LookupError) as exc:
            raise HTTPException(422, str(exc))
        _enqueue_combo_group_ai_job_best_effort(
            engine, assigned, (current_user.full_name or current_user.username or "").strip()
        )
        first_sku = assigned["skus"][0]
        ad.clear_artwork_caches()
        grp_res = {
            "ok": True, "sku": first_sku, "designer": body.designer,
            "productName": assigned["groupLabel"], "notificationSent": False,
            "notificationWarning": "关联组分配已保存",
        }
        _attach_backlog_warning(engine, grp_res, body.designer)
        return ArtworkAssignOut(**grp_res)
    try:
        res = aa.assign_artwork_designer(
            engine,
            sku=body.sku,
            designer=target,
            detail_base_url=_request_origin(request),
            operator_name=(current_user.full_name or current_user.username or "").strip(),
            operator_uid=actor_of(current_user)[1],   
            require_unassigned=True,
            business_line=target_line,
            expected_skus=_check_skus,
            sets=body.sets, member_sets=body.memberSets,
        )
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))
    
    
    _attach_backlog_warning(engine, res, body.designer)
    return ArtworkAssignOut(**res)


def _attach_backlog_warning(engine, res: dict, designer: str) -> None:
    """给分配结果补一句积压警告(软提示)。res 是 assign_artwork_designer 的返回 dict。"""
    n = ad.aged_backlog_for_designer(engine, designer)
    if n <= 0:
        return
    msg = (f"⚠ {(designer or '').strip()} 手上有 {n} 个任务已分配超 "
           f"{ad.ARTWORK_AGED_BACKLOG_DAYS} 天还没出图,请留意积压")
    res["backlogWarning"] = msg
    res["agedBacklog"] = n
    prev = res.get("notificationWarning")
    res["notificationWarning"] = f"{prev} · {msg}" if prev else msg


@router.get("/artwork-assign-history", response_model=ArtworkAssignHistoryOut)
def get_artwork_assign_history(
    search: str = Query("", description="SKU / 品名 / 供应商 / 开发人 / 美工 子串"),
    designer: str = Query("", description="美工姓名过滤"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """美工分配历史。

    负责人/管理员可看全量；普通美工只能看分配给自己的 SKU。
    """
    if not _can_dispatch_all(current_user):
        designer = (current_user.full_name or "").strip()
        if not designer:
            raise HTTPException(403, "无法识别当前用户身份")
    business_line = _resolve_artwork_business_line(
        current_user, business_line, db, designer=designer, allow_dispatch=True)
    res = aa.fetch_artwork_assignment_history(
        get_db_engine(),
        search=search,
        designer=designer,
        page=page,
        page_size=pageSize,
        business_line=business_line,
    )
    return ArtworkAssignHistoryOut(**res)


@router.get("/artwork-arrivals")
def get_artwork_arrivals(
    scope: str = Query("pending", description="pending=只看到货未完成 / all=全部到货"),
    search: str = Query("", description="SKU / 品名 / 供应商 / 美工 子串"),
    designer: str = Query("", description="美工姓名过滤"),
    limit: int = Query(800, ge=1, le=3000),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
):
    """美工到货列表(主管视角):FBA 已到货的作图产品 + 对应美工。

    给美工主管看「货到了 FBA 仓,图出了没、谁在做/还没派人」。仅负责人/管理员可见全量。
    """
    if not _has_artwork_manager_scope(current_user):
        raise HTTPException(403, "仅美工主管可查看到货列表")
    result = aa.fetch_artwork_arrivals(
        get_db_engine(),
        scope=scope,
        search=search,
        designer=designer,
        limit=limit,
        business_line=business_line,
    )
    from listing.services.local_image_display import register_page
    register_page(get_db_engine(), result)
    return result


@router.post("/artwork-arrivals/remind")
def remind_artwork_arrivals(
    request: Request,
    sku: str = Query("", description="只提醒该 SKU 对应美工;留空=提醒全部待出图美工"),
    designer: str = Query("", description="只提醒该美工"),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
):
    """给「已到货 + 待出图(已派美工·图未出)」的美工发飞书催作图。

    主管在到货列表点「催一催」触发:整体催全部,或按行催单个 SKU 对应美工。仅主管可用。
    """
    if not _has_artwork_manager_scope(current_user):
        raise HTTPException(403, "仅美工主管可发送催作图提醒")
    skus = [sku.strip()] if sku.strip() else None
    return aa.remind_arrival_pending_designers(
        get_db_engine(),
        skus=skus,
        designer=designer,
        detail_base_url=_request_origin(request),
        business_line=business_line,
    )


@router.post("/listing-autorepair")
def post_listing_autorepair(
    body: ValidateIn,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """listing 提交被拒 → AI 自动修复(闭环:Amazon报错 → MiniMax读报错+schema改 → VALIDATION_PREVIEW复核)。

    ★默认关(config listing.auto_repair.enabled);只产出修复建议,**不自动提交**;
    只改被 Amazon 点名且不受保护(报价/身份/配送/父体/GTIN…)的属性。运营确认后再走 /listing-submit。
    """
    if not ar.is_enabled(body.marketplaceId, body.productType):
        raise HTTPException(409, "自动修复未启用(listing.auto_repair.enabled=false 或该站点/类目不在灰度白名单)")
    engine = get_db_engine()
    try:
        auth = _resolve_sp_auth_for_listing_request(engine, body, require_shop=True)
    except Exception as e:
        raise _spa_error_to_http(e)

    issue_locale = body.issueLocale or sc.language_tag_for_marketplace(body.marketplaceId)
    
    
    prepared = _prepare_sp_api_attributes(
        engine, _listing_request_attributes(body), body.sku,
        product_type=body.productType, marketplace_id=body.marketplaceId, shop_id=body.shopId,
        fulfillment_intent=body.fulfillmentIntent or "",
    )
    _auto_apply_gtin_exemption(
        prepared, engine=engine, product_type=body.productType, marketplace_id=body.marketplaceId
    )
    prepared, _parent_stripped = _strip_parent_only_attributes(prepared)

    def _validate(attrs: Dict[str, Any]) -> List[Dict[str, Any]]:
        r = spa.put_listings_item(
            refresh_token=auth["refresh_token"], seller_id=auth["seller_id"],
            sku=body.sku, marketplace_id=body.marketplaceId, region=auth.get("region"),
            mode="VALIDATION_PREVIEW", issue_locale=issue_locale,
            body={"productType": body.productType, "requirements": "LISTING", "attributes": attrs},
        )
        r = _downgrade_known_validation_preview_false_positives(r, attrs)
        return list(r.get("issues") or [])

    try:
        initial = _validate(prepared)
    except spa.SpApiError as e:
        raise _spa_error_to_http(e)
    except Exception as e:
        raise _spa_error_to_http(e)

    if not initial:
        return {"ok": True, "needRepair": False, "repaired": False,
                "message": "校验已通过,无需修复", "appliedFixes": {}, "finalIssues": []}

    item_name = ""
    try:
        item_name = (prepared.get("item_name") or [{}])[0].get("value", "")
    except Exception:  # noqa: BLE001
        pass

    try:
        result = ar.auto_repair(
            engine, sku=body.sku, product_type=body.productType, marketplace_id=body.marketplaceId,
            shop_id=body.shopId, attributes=prepared, issues=initial, validate_fn=_validate,
            item_name=item_name, max_rounds=int(ar.get_config().get("max_rounds", 2) or 2),
        )
    except spa.SpApiError as e:
        raise _spa_error_to_http(e)
    except Exception as e:  # noqa: BLE001  兜底:auto_repair 内部已吞外部调用异常,这里防意外
        raise _spa_error_to_http(e)
    result["needRepair"] = True
    print(f"[autorepair] {body.sku}/{body.productType}: {result['initialIssueCount']} issue "
          f"→ {len(result['finalIssues'])}, fixed {list(result['appliedFixes'].keys())}, "
          f"protectedSkipped {result['protectedSkipped']}, ok={result['ok']}")
    return result


def _notify_operator_returned(db: Session, developer_name: str, sku: str,
                              product_name: str, reason: str, operator: str) -> bool:
    """打回时给对应开发人(运营)发飞书私信。姓名→portal用户→手机→飞书user_id。
    非阻断:飞书未配/找不到人/发送失败都静默返回 False,不影响打回本身。"""
    try:
        name = (developer_name or "").strip()
        if not name:
            return False
        from auth.models import User as _User
        u = db.query(_User).filter(_User.full_name == name, _User.is_active == True).first()  # noqa: E712
        if not u:
            return False
        from auth.users import _normalize_phone
        phone = _normalize_phone((u.username or getattr(u, "phone", "") or ""))
        from feishu.user_map import get_feishu_uid
        uid = get_feishu_uid(phone) if phone else None
        if not uid:
            return False
        from feishu.service import send_post
        pname = (product_name or "").strip()
        content = [
            [{"tag": "text", "text": f"SKU:{sku}" + (f"  {pname}" if pname else "")}],
            [{"tag": "text", "text": f"打回原因:{(reason or '').strip() or '(未填写)'}"}],
            [{"tag": "text", "text": f"打回人:{operator or '-'}"}],
            [{"tag": "text", "text": "请在「运营工作台」补充作图资料后重新提交,系统会自动退回原美工。"}],
        ]
        res = send_post(uid, {"title": "🎨 作图被打回,待补充资料", "content": content}, receive_id_type="user_id")
        return bool(res.get("ok"))
    except Exception as e:  # noqa: BLE001
        print(f"[artwork-return] 飞书通知跳过: {e}")
        return False


@router.post("/artwork-return", response_model=ArtworkReturnOut)
def post_artwork_return(
    body: ArtworkReturnIn,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """美工把 SKU 打回运营重新确认(并飞书通知对应开发人)。

    ACL:美工负责人 / admin,或**该 SKU 当前分配到的美工本人**(美工卡上的打回按钮)。
    """
    operator = (current_user.full_name or current_user.username or "").strip()
    _assert_artwork_sku_business_line(current_user, db, [body.sku])
    if not _has_artwork_manager_scope(current_user):
        cur_designer = q.fetch_artwork_task_designer(get_db_engine(), body.sku)
        if not (operator and cur_designer and operator == cur_designer):
            raise HTTPException(403, "仅该 SKU 的美工本人 / 美工负责人 / 管理员可打回运营")
    try:
        res = aa.return_artwork_to_operations(
            get_db_engine(), sku=body.sku, operator_name=operator, reason=body.reason or "",
        )
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))
    notified = _notify_operator_returned(
        db, res.get("developer"), body.sku, res.get("productName"), body.reason or "", operator,
    )
    _name, _uid = actor_of(current_user)
    log_event(
        get_db_engine(), event_type=EventType.OPS_CLICK, actor=_name, actor_uid=_uid,
        sku=body.sku, title="美工打回运营",
        detail={"reason": body.reason or "", "developer": res.get("developer"), "feishuNotified": notified},
    )
    return ArtworkReturnOut(**res)


@router.post("/artwork-resubmit")
def post_artwork_resubmit(
    body: Dict[str, Any] = Body(...),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    sku = str(body.get("sku") or "").strip()
    if not sku:
        raise HTTPException(400, "sku 必填")
    engine = get_db_engine()

    
    my = (current_user.full_name or current_user.username or "").strip()
    if not is_admin(current_user) and not _has_artwork_manager_scope(current_user):
        detail = q.fetch_product_detail(engine, sku)
        owners = set()
        if detail:
            owners = q.product_developer_owner_names(detail)
        if (my not in owners and not can_use_legacy_product(current_user, db, sku)
                and not can_use_granted_product(current_user, sku)):
            raise HTTPException(403, "只有该 SKU 的开发人或美工负责人可补充并重新提交")

    
    field_map = {
        "purchase_notes": body.get("purchaseNotes"),
        "purchase_url": body.get("purchaseUrl"),
        "supplier_url1": body.get("supplierUrl") or body.get("supplierUrl1"),
        "amazon_ref1": body.get("amazonRef1"),
        "amazon_ref2": body.get("amazonRef2"),
        "amazon_ref3": body.get("amazonRef3"),
        "competitor_asin": body.get("competitorAsin"),
        "supplier_name": body.get("supplierName"),
    }
    try:
        mat = q.upsert_artwork_materials(engine, sku=sku, fields=field_map)
    except Exception as e:
        raise HTTPException(500, f"作图资料回填失败: {e}")

    
    prev = q.fetch_artwork_return_prev_designer(engine, sku)
    reassigned_to = None
    if prev and aa._is_assigned_designer(prev):
        try:
            aa.assign_artwork_designer(
                engine, sku=sku, designer=prev, notify=True,
                operator_name=my or "运营补充回退",
            )
            reassigned_to = prev
        except aa.ArtworkAssignError as exc:
            raise HTTPException(exc.status_code, f"改派回原美工失败: {exc}")

    _name, _uid = actor_of(current_user)
    from listing.services.artwork_requester import record_requester, requester_snapshot
    with engine.begin() as conn:
        record_requester(conn, [sku], requester_snapshot(current_user))
    log_event(
        engine, event_type=EventType.OPS_CLICK, actor=_name, actor_uid=_uid,
        sku=sku, title="运营补充作图资料并重新提交",
        detail={"updated": mat.get("updated"), "reassignedTo": reassigned_to},
    )
    return {
        "ok": True, "sku": sku,
        "materialsUpdated": mat.get("updated") or [],
        "reassignedTo": reassigned_to,
        "message": (f"已回填资料并退回原美工 {reassigned_to}" if reassigned_to
                    else "已回填资料;未找到原美工记录,请到美工工作台手动分配"),
    }


@router.post("/artwork-assign-batch", response_model=ArtworkAssignBatchOut)
def post_artwork_assign_batch(
    body: ArtworkAssignBatchIn,
    request: Request,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    _require_artwork_sets_manager(current_user)
    requested = {("sku", s.strip()) for s in body.skus if s.strip()} | {("group", g) for g in body.groupIds}
    estimates = {}
    for item in body.estimates:
        key = ("group", item.groupId) if item.groupId else ("sku", item.sku)
        if key in estimates:
            raise HTTPException(422, "同一任务不能重复填写预估套数")
        estimates[key] = item
    if not requested or set(estimates) != requested:
        raise HTTPException(422, "请为每个选中的任务填写预估套数，不得遗漏或额外提交其他任务")
    engine = get_db_engine()
    try:
        roster = artwork_dispatch.assignment_roster(db)
        expected_members = {
            s.strip(): _first_assignment_members(engine, sku=s.strip())
            for s in body.skus or [] if s.strip()
        }
        expected_groups = {}
        check_skus = [s for members in expected_members.values() for s in members]
        for group_id in body.groupIds:
            expected_groups[group_id] = _first_assignment_members(engine, group_id=group_id)
            check_skus.extend(expected_groups[group_id])
        target = artwork_dispatch.validate_target(roster, body.designer, check_skus)
        target_line = next(row["businessLine"] for row in roster if row["name"] == target)
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    
    _check_first_assignment_owner_scope(engine, check_skus, current_user)
    group_results: List[Dict[str, Any]] = []
    group_failed: List[Dict[str, str]] = []
    if body.groupIds:
        for group_id in dict.fromkeys(body.groupIds):
            try:
                group = ag.assign_group(
                    engine,
                    group_id,
                    designer=target,
                    operator=(current_user.full_name or current_user.username or "").strip(),
                    require_unassigned=True,
                    business_line=target_line,
                    expected_skus=expected_groups[group_id],
                    sets=estimates[("group", group_id)].sets,
                    member_sets=estimates[("group", group_id)].memberSets,
                    operator_uid=actor_of(current_user)[1],
                )
                group_results.append({
                    "ok": True,
                    "sku": group["skus"][0],
                    "designer": body.designer,
                    "productName": group["groupLabel"],
                    "notificationSent": False,
                })
                _enqueue_combo_group_ai_job_best_effort(
                    engine, group, (current_user.full_name or current_user.username or "").strip()
                )
            except Exception as exc:
                group_failed.append({"sku": f"group:{group_id}", "error": str(exc)})
        ad.clear_artwork_caches()
        if not body.skus:
            return ArtworkAssignBatchOut(
                ok=not group_failed,
                designer=body.designer,
                requested=len(body.groupIds),
                assigned=len(group_results),
                failed=len(group_failed),
                results=[ArtworkAssignOut(**item) for item in group_results],
                failedItems=group_failed,
                notificationSent=False,
                notificationWarning="关联组批量分配已保存",
            )
    try:
        res = aa.assign_artwork_designers_batch(
            engine,
            skus=body.skus,
            designer=target,
            detail_base_url=_request_origin(request),
            operator_name=(current_user.full_name or current_user.username or "").strip(),
            operator_uid=actor_of(current_user)[1],   
            require_unassigned=True,
            business_line=target_line,
            expected_members=expected_members,
            estimates={key[1]: {"sets": item.sets, "memberSets": item.memberSets}
                       for key, item in estimates.items() if key[0] == "sku"},
        )
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))
    if group_results or group_failed:
        res["requested"] += len(body.groupIds)
        res["assigned"] += len(group_results)
        res["failed"] += len(group_failed)
        res["results"] = group_results + list(res.get("results") or [])
        res["failedItems"] = group_failed + list(res.get("failedItems") or [])
        res["ok"] = res["failed"] == 0
    
    _attach_backlog_warning(engine, res, body.designer)
    return ArtworkAssignBatchOut(**res)


@router.post("/artwork-assign-batch/undo", response_model=ArtworkAssignUndoOut)
def post_artwork_assign_batch_undo(
    body: ArtworkAssignUndoIn,
    current_user: User = Depends(_artwork_dep),
):
    """See the collaboration README for environment and data scope."""
    engine = get_db_engine()
    try:
        res = aa.undo_assign_batch(
            engine,
            batch_id=body.batchId,
            operator_name=(current_user.full_name or current_user.username or "").strip(),
            operator_uid=actor_of(current_user)[1],
        )
    except aa.ArtworkAssignError as exc:
        raise HTTPException(exc.status_code, str(exc))
    ad.clear_artwork_caches()
    return ArtworkAssignUndoOut(**res)


def _assert_can_edit_artwork_group_skus(
    current_user: User,
    db: Session,
    engine,
    skus: List[str],
    *,
    group_designer: Optional[str] = None,
) -> None:
    if _has_full_product_scope(current_user):
        return
    my_name = (current_user.full_name or "").strip()
    
    
    if group_designer and my_name and str(group_designer).strip() == my_name:
        _assert_artwork_sku_business_line(current_user, db, skus)
        return
    
    allowed = set(product_developer_scope_names(current_user, db))
    if not allowed and not my_name:
        raise HTTPException(403, "无法识别当前用户身份")
    legacy_prefixes = legacy_product_prefixes_for_user(current_user, db)
    
    task_designers: Dict[str, str] = {}
    sku_list = [str(s or "").strip() for s in skus if str(s or "").strip()]
    
    
    from sqlalchemy import inspect as _sa_inspect
    if my_name and sku_list and _sa_inspect(engine).has_table(q.LISTING_ARTWORK_TASKS_TABLE):
        from sqlalchemy import bindparam as _bindparam, text as _text
        _qd = _text(
            f"SELECT sku, TRIM(COALESCE(designer, '')) FROM {q.LISTING_ARTWORK_TASKS_TABLE} "
            "WHERE sku IN :sk"
        ).bindparams(_bindparam("sk", expanding=True))
        with engine.connect() as conn:
            for _r in conn.execute(_qd, {"sk": sku_list}):
                task_designers[str(_r[0]).strip()] = str(_r[1] or "").strip()
    denied: List[str] = []
    for sku in skus:
        row = q.fetch_product_detail(engine, sku)
        if not row:
            continue
        owners = q.product_developer_owner_names(row)
        if allowed & owners:
            continue
        if can_use_granted_product(current_user, sku):
            continue
        if matches_legacy_product_prefix(sku, legacy_prefixes):
            continue
        if my_name and task_designers.get(str(sku).strip(), "") == my_name:
            _assert_artwork_sku_business_line(current_user, db, [sku])
            continue
        denied.append(sku)
    if denied:
        raise HTTPException(403, f"无权关联以下 SKU: {','.join(denied[:5])}")


@router.get("/artwork-groups", response_model=ArtworkGroupListOut)
def get_artwork_groups(
    skus: str = Query("", description="逗号分隔 SKU"),
    designer: str = Query("", description="按美工筛选"),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    sku_list = [item.strip() for item in re.split(r"[\s,;，；]+", skus or "") if item.strip()]
    business_line = ""
    if not _has_artwork_manager_scope(current_user):
        roster = _artwork_scope_roster(db)
        if any(row["name"] == (current_user.full_name or "").strip() for row in roster):
            designer = _resolve_artwork_view_designer(current_user, designer, db)
            business_line = _resolve_artwork_business_line(current_user, "", db, designer=designer)
        else:
            
            if not sku_list:
                raise HTTPException(403, "请指定有权查看的商品")
            for sku in sku_list:
                _assert_operator_owns_sku(get_db_engine(), current_user, db, sku, "查看作图关联")
    items = ag.list_groups(get_db_engine(), skus=sku_list or None, designer=designer)
    if business_line:
        items = [item for item in items if item.get("skus") and
                 all(biz_line_of(sku) == business_line for sku in item["skus"])]
    return ArtworkGroupListOut(items=[ArtworkGroupOut(**item) for item in items], total=len(items))


@router.post("/artwork-groups", response_model=ArtworkGroupOut)
def post_artwork_group(
    body: ArtworkGroupWriteIn,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    engine = get_db_engine()
    from listing.services.artwork_requester import requester_snapshot
    skus = list(dict.fromkeys(str(item or "").strip() for item in body.skus if str(item or "").strip()))
    try:
        group = agr.save_group(
            engine,
            group_type=body.groupType,
            required_sets=body.requiredSets,
            deliverable_type=body.deliverableType,
            member_sets=body.memberSets,
            skus=skus,
            operator=(current_user.full_name or current_user.username or "").strip(),
            requester=requester_snapshot(current_user),
            request_only=True,
            note=body.note,
            review_history=lambda group_id, members: _artwork_group_review_history(db, group_id, members),
            authorize=lambda affected: _assert_can_edit_artwork_group_skus(current_user, db, engine, affected),
        )
        _name, _uid = actor_of(current_user)
        log_event(engine, event_type=EventType.GROUP_CREATE, actor=_name, actor_uid=_uid,
                  group_id=group.get("id"),
                  title=f"新建关联组({body.groupType},{len(skus)} 个SKU)",
                  detail={"groupType": body.groupType, "requiredSets": group["requiredSets"],
                          "memberSets": {m["sku"]: m["requiredSets"] for m in group["members"]},
                          "skus": skus, "note": body.note,
                          "deliverableType": body.deliverableType,
                          "syncedFamilySkus": group.get("syncedFamilySkus", [])})
        return ArtworkGroupOut(**group)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.put("/artwork-groups/{group_id}", response_model=ArtworkGroupOut)
def put_artwork_group(
    group_id: int,
    body: ArtworkGroupWriteIn,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    engine = get_db_engine()
    from listing.services.artwork_requester import requester_snapshot
    skus = list(dict.fromkeys(str(item or "").strip() for item in body.skus if str(item or "").strip()))
    try:
        group = agr.save_group(
            engine,
            group_id=group_id,
            group_type=body.groupType,
            required_sets=body.requiredSets,
            deliverable_type=body.deliverableType,
            member_sets=body.memberSets,
            skus=skus,
            operator=(current_user.full_name or current_user.username or "").strip(),
            requester=requester_snapshot(current_user),
            request_only=True,
            note=body.note,
            review_history=lambda group_id, members: _artwork_group_review_history(db, group_id, members),
            authorize=lambda affected: _assert_can_edit_artwork_group_skus(current_user, db, engine, affected),
        )
        _name, _uid = actor_of(current_user)
        log_event(engine, event_type=EventType.GROUP_UPDATE, actor=_name, actor_uid=_uid,
                  group_id=group_id,
                  title=f"修改关联组 #{group_id}({body.groupType},{len(skus)} 个SKU)",
                  detail={"groupType": body.groupType, "requiredSets": group["requiredSets"],
                          "memberSets": {m["sku"]: m["requiredSets"] for m in group["members"]},
                          "skus": skus, "note": body.note,
                          "deliverableType": body.deliverableType,
                          "syncedFamilySkus": group.get("syncedFamilySkus", [])})
        return ArtworkGroupOut(**group)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def _artwork_group_review_history(db: Session, group_id: Optional[int], skus: List[str]):
    from sqlalchemy import or_
    from listing.sets_review_models import ArtworkSetsReview
    
    
    scope = ArtworkSetsReview.sku.in_(skus)
    if group_id is not None:
        scope = or_(ArtworkSetsReview.group_id == group_id, scope)
    rows = db.query(ArtworkSetsReview.id).filter(scope).order_by(ArtworkSetsReview.id).all()
    return [int(row[0]) for row in rows]


def _assert_can_unlink_artwork_group(current_user, db, engine, group, skus):
    if _has_artwork_manager_scope(current_user):
        return
    _assert_can_edit_artwork_group_skus(
        current_user, db, engine, skus, group_designer=group.get("designer"))


@router.get("/artwork-groups/{group_id}/unlink-preview")
def get_artwork_group_unlink_preview(
    group_id: int,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    from listing.services import artwork_group_unlink as agu
    engine = get_db_engine()
    try:
        return agu.preview_unlink(
            engine, group_id,
            authorize=lambda group, skus: _assert_can_unlink_artwork_group(
                current_user, db, engine, group, skus),
            review_history=lambda gid, skus: _artwork_group_review_history(db, gid, skus),
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except agu.UnlinkConflict as exc:
        raise HTTPException(409, str(exc))


@router.post("/artwork-groups/{group_id}/unlink")
def post_artwork_group_unlink(
    group_id: int,
    body: Dict[str, Any] = Body(...),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    from listing.services import artwork_group_unlink as agu
    engine = get_db_engine()
    try:
        name, uid = actor_of(current_user)
        result = agu.unlink_group(
            engine, group_id, expected_token=body.get("expectedToken"), reason=body.get("reason"),
            operator=name or "", operator_uid=uid,
            authorize=lambda group, skus: _assert_can_unlink_artwork_group(
                current_user, db, engine, group, skus),
            review_history=lambda gid, skus: _artwork_group_review_history(db, gid, skus),
        )
        ad.clear_artwork_caches()
        return result
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except agu.UnlinkConflict as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/artwork-groups/{group_id}")
def delete_artwork_group(
    group_id: int,
    body: Optional[Dict[str, Any]] = Body(None),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    
    
    if not body:
        raise HTTPException(400, "请先预览整组影响范围，再确认取消关联")
    return post_artwork_group_unlink(group_id, body, current_user, db)


@router.post("/artwork-images/delete")
async def delete_artwork_images_endpoint(
    request: Request,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    from listing.services import artwork_upload as awu

    body = await request.json()
    urls = body.get("urls") or []
    urls = [str(u).strip() for u in urls if str(u).strip()]
    sku = str(body.get("sku") or "").strip()
    raw_gid = body.get("groupId")
    try:
        group_id = int(raw_gid) if raw_gid else None
    except (TypeError, ValueError):
        group_id = None
    if not urls:
        raise HTTPException(400, "未选择要删除的图片")
    if not sku and not group_id:
        raise HTTPException(400, "缺少 sku 或 groupId")

    engine = get_db_engine()
    my_name = (current_user.full_name or "").strip()
    
    if not _has_artwork_manager_scope(current_user):
        if group_id:
            try:
                group = ag.get_group(engine, group_id)
            except LookupError:
                raise HTTPException(404, "关联组不存在")
            if sku and sku not in (group.get("skus") or []):
                raise HTTPException(403, "SKU 不属于该作图关联组")
            _assert_artwork_sku_business_line(current_user, db, group.get("skus") or [sku])
            owner = (group.get("designer") or "").strip()
            if not my_name or my_name != owner:
                raise HTTPException(403, f"只能删除分配给自己的组图(该组美工:{owner or '未分配'})")
        else:
            _assert_artwork_sku_business_line(current_user, db, [sku])
            owner = (q.fetch_artwork_task_designer(engine, sku) or "").strip()
            if not my_name or my_name != owner:
                raise HTTPException(403, f"只能删除分配给自己的 SKU 图(该 SKU 美工:{owner or '未分配'})")

    res = await run_in_threadpool(
        awu.delete_artwork_images, engine,
        urls=urls, sku=(sku or None), group_id=group_id,
        operator=my_name or current_user.username,
    )
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "删除失败")
    _name, _uid = actor_of(current_user)
    log_event(
        engine, event_type="ARTWORK_IMAGE_DELETED", actor=_name, actor_uid=_uid,
        group_id=group_id, title=f"删除作图完成图 {len(urls)} 张",
        detail={"sku": sku, "groupId": group_id, "urls": urls,
                "rowsDeleted": res.get("deleted"), "jsonRemoved": res.get("jsonRemoved"),
                "targetSkus": res.get("targetSkus"), "snapshot": res.get("snapshot")},
    )
    return res







def _raise_if_lock_timeout(exc: Exception) -> None:
    """锁等待超时或整事务重试耗尽的死锁转409，其他异常继续由调用方抛出。"""
    if mysql_error_code(exc) in {1205, 1213}:
        raise HTTPException(409, "美工数据正忙(后台任务或他人正在更新中),请过几秒重试")


def _ordered_unique_skus(skus: Sequence[Any]) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for sku in skus:
        value = str(sku or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
    return out


def _should_enqueue_artwork_request_ai(result: Dict[str, Any]) -> bool:
    return result.get("artworkRequired") == 1


def _successful_required_skus(request_skus: Sequence[str], result: Dict[str, Any]) -> List[str]:
    missing = set(_ordered_unique_skus(result.get("missing") or []))
    blocked = set(_ordered_unique_skus(result.get("blocked") or []))
    out = [sku for sku in _ordered_unique_skus(request_skus) if sku not in missing and sku not in blocked]
    for sku in _ordered_unique_skus(result.get("cascadedSkus") or []):
        if sku not in out:
            out.append(sku)
    return out


def _enqueue_artwork_request_ai_best_effort(db: Session, skus: Sequence[str]) -> None:
    try:
        from product_ops.artwork_request_intake import intake_artwork_request_states

        intake_artwork_request_states(db, skus)
    except Exception as exc:
        db.rollback()
        logger.warning("artwork request AI intake failed; Listing result preserved: %s", exc)







@router.get("/image-opt-flags")
def get_image_opt_flags(
    skus: str = Query("", description="逗号分隔的 SKU,上限 500"),
    _: User = Depends(_menu_dep),
):
    """产品列表按 SKU 批量取标签。★ 纯 SELECT,不扫描、不建表。"""
    from listing.services import image_opt_radar as ior
    keys = [s.strip() for s in re.split(r"[\s,;，、；]+", skus or "") if s.strip()][:500]
    return {"ok": True, "flags": ior.flags_for_skus(get_db_engine(), keys)}


@router.post("/image-opt-analyze")
async def post_image_opt_analyze(
    body: Dict[str, Any] = Body(...),
    current_user: User = Depends(_menu_dep),
):
    """竞品主图分析:「他的优势在哪里」。

    抓同站点同类目在卖的竞品主图,和我们的主图一起做多模态对比,
    输出「竞品强在哪 / 我们差在哪 / 具体怎么改」。
    ★ 只出建议,不自动改图、不自动派单 —— 改不改由运营决定。
    """
    from listing.services import image_opt_radar as ior
    sku = str(body.get("sku") or "").strip()
    shop = str(body.get("shopName") or "").strip() or None
    if not sku:
        raise HTTPException(400, "缺少 sku")
    try:
        data = await run_in_threadpool(
            ior.analyze_competitor_images, get_db_engine(), sku=sku, shop_name=shop)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:                                     # noqa: BLE001
        raise HTTPException(502, f"竞品图片分析失败:{type(e).__name__}: {str(e)[:180]}")
    return {"ok": True, "data": data}


@router.post("/image-opt-status")
def post_image_opt_status(
    body: Dict[str, Any] = Body(...),
    current_user: User = Depends(_menu_dep),
):
    """运营标记处理状态(optimizing=已派作图 / done=已优化 / dismissed=忽略)。

    ★ 扫描用 UPSERT 且不覆盖 status —— 标过的不会被第二天的扫描打回 open。
    """
    from listing.services import image_opt_radar as ior
    sku = str(body.get("sku") or "").strip()
    status = str(body.get("status") or "").strip()
    shop = str(body.get("shopName") or "").strip() or None
    if not sku:
        raise HTTPException(400, "缺少 sku")
    try:
        n = ior.set_status(get_db_engine(), sku=sku, shop_name=shop, status=status,
                           actor=(current_user.full_name or current_user.username or ""))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, "updated": n}


@router.post("/artwork-required", response_model=ArtworkRequiredOut)
def post_artwork_required(
    body: ArtworkRequiredIn,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    from listing.services import artwork_dashboard as ad
    from listing.services.artwork_requester import requester_snapshot
    engine = get_db_engine()
    sku = (body.sku or "").strip()
    if not _has_full_product_scope(current_user):
        allowed = set(product_developer_scope_names(current_user, db))
        if not allowed:
            raise HTTPException(403, "无法识别当前用户身份")
        row = q.fetch_product_detail(engine, sku)
        if row:
            owners = q.product_developer_owner_names(row)
            if (not (allowed & owners) and not can_use_legacy_product(current_user, db, sku)
                    and not can_use_granted_product(current_user, sku)):
                raise HTTPException(403, f"无权改 SKU '{sku}' 的作图状态")
    try:
        sets = body.sets if body.sets is not None else (
            body.imageSets if body.imageSets is not None else body.artworkImageSets
        )
        res = ad.set_artwork_required(engine, sku=body.sku, status=body.status, sets=sets,
                                      note=body.note, language=body.language,
                                      owner_scope=None if _has_full_product_scope(current_user) else list(allowed),
                                      requester=requester_snapshot(current_user),
            request_only=True,
                                      **({"deliverable_type": body.deliverableType} if body.deliverableType is not None else {}))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except PermissionError as exc:
        
        raise HTTPException(409, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except Exception as exc:
        _raise_if_lock_timeout(exc)
        raise
    
    _name, _uid = actor_of(current_user)
    
    
    
    if body.status is None:
        _changed = []
        if body.language is not None:
            _changed.append("语言=%s" % (body.language or "(清空)"))
        if body.note is not None:
            _changed.append("备注")
        _title = "设置作图%s" % ("、".join(_changed) or "附加信息")
    else:
        _title = f"标记作图状态:{res.get('status')}"
    log_event(
        engine, event_type=EventType.OPS_ARTWORK_REQUIRED, actor=_name, actor_uid=_uid,
        sku=sku, title=_title,
        detail={"status": body.status, "sets": sets, "note": body.note,
                "language": body.language,
                "statusUntouched": body.status is None,
                "result": res.get("status"), "artworkRequired": res.get("artworkRequired"),
                "cascadedSkus": res.get("cascadedSkus")},
    )
    if _should_enqueue_artwork_request_ai(res):
        _enqueue_artwork_request_ai_best_effort(
            db,
            _ordered_unique_skus([res.get("sku"), *(res.get("cascadedSkus") or [])]),
        )
    return ArtworkRequiredOut(**res)






_DESIGNER_CONTACT_CACHE: dict = {}


@router.get("/artwork-designer-contact")
def get_artwork_designer_contact(
    designer: str = Query("", max_length=64),
    current_user: User = Depends(_menu_dep),
):
    """美工名字 → 飞书直达链接(优先聊天窗 open_id;拿不到则退回联系人卡片 user_id)。

    供审图台「派美工」框里「飞书联系该美工」用。查不到映射 → url 为空,前端不显示。
    正向结果(完整聊天链接)永久缓存,避免每次开框都现查 DB + 飞书 API(见 _DESIGNER_CONTACT_CACHE)。
    """
    name = (designer or "").strip()
    out = {"designer": name, "userId": None, "openId": None, "url": None}
    if not name:
        return out
    cached = _DESIGNER_CONTACT_CACHE.get(name)
    if cached is not None:
        return cached
    from listing.services.artwork_assign import _lookup_designer_user_id
    from feishu.service import get_open_id_by_user_id
    try:
        user_id = _lookup_designer_user_id(get_db_engine(), name)
    except Exception:
        user_id = None
    if not user_id:
        return out
    out["userId"] = user_id
    open_id = get_open_id_by_user_id(user_id)
    if open_id:
        out["openId"] = open_id
        out["url"] = f"https://applink.feishu.cn/client/chat/open?openId={open_id}"
        _DESIGNER_CONTACT_CACHE[name] = out  
    else:
        
        out["url"] = f"https://applink.feishu.cn/client/contact/open?userId={user_id}"
    return out


@router.post("/artwork-required-batch", response_model=ArtworkRequiredBatchOut)
def post_artwork_required_batch(
    body: ArtworkRequiredBatchIn,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    from listing.services import artwork_dashboard as ad
    from listing.services.artwork_requester import requester_snapshot
    engine = get_db_engine()
    if not _has_full_product_scope(current_user):
        allowed = set(product_developer_scope_names(current_user, db))
        if not allowed:
            raise HTTPException(403, "无法识别当前用户身份")
        legacy_prefixes = legacy_product_prefixes_for_user(current_user, db)
        bad: List[str] = []
        for s in body.skus or []:
            row = q.fetch_product_detail(engine, (s or "").strip())
            if not row:
                continue
            owners = q.product_developer_owner_names(row)
            if (not (allowed & owners) and not matches_legacy_product_prefix((s or "").strip(), legacy_prefixes)
                    and not can_use_granted_product(current_user, s)):
                bad.append(s)
        if bad:
            raise HTTPException(
                403, f"无权改以下 SKU 的作图状态: {','.join(bad[:5])}{'...' if len(bad) > 5 else ''}"
            )
    try:
        sets = body.sets if body.sets is not None else (
            body.imageSets if body.imageSets is not None else body.artworkImageSets
        )
        res = ad.set_artwork_required_batch(engine, skus=body.skus, status=body.status, sets=sets,
                                            note=body.note, language=body.language,
                                            owner_scope=None if _has_full_product_scope(current_user) else list(allowed),
                                            requester=requester_snapshot(current_user),
            request_only=True,
                                      **({"deliverable_type": body.deliverableType} if body.deliverableType is not None else {}))
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except Exception as exc:
        _raise_if_lock_timeout(exc)
        raise
    
    _skus = [str(s or "").strip() for s in (body.skus or []) if str(s or "").strip()]
    _name, _uid = actor_of(current_user)
    log_event(
        engine, event_type=EventType.OPS_ARTWORK_REQUIRED_BATCH, actor=_name, actor_uid=_uid,
        title=f"批量标记作图状态:{body.status}(共 {len(_skus)} 个)",
        detail={"status": body.status, "sets": sets, "note": body.note,
                "skuCount": len(_skus), "skus": _skus[:50], "truncated": len(_skus) > 50},
    )
    if _should_enqueue_artwork_request_ai(res):
        _enqueue_artwork_request_ai_best_effort(db, _successful_required_skus(body.skus or [], res))
    return ArtworkRequiredBatchOut(**res)


@router.post("/artwork-remove")
def post_artwork_remove(
    body: ArtworkRemoveIn,
    current_user: User = Depends(_artwork_dep),
):
    """See the collaboration README for environment and data scope."""
    import time as _time
    from sqlalchemy import text as _sql_text
    from listing.services import artwork_dashboard as ad
    engine = get_db_engine()
    if not _has_artwork_manager_scope(current_user):
        
        _my = (current_user.full_name or "").strip()
        try:
            from database import SessionLocal as _SL
            _db = _SL()
            try:
                _designers = set(_resolve_artwork_designer_names(_db))
            finally:
                _db.close()
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "暂时无法读取在职美工名单，请稍后重试") from exc
        if _my and _my in _designers:
            raise HTTPException(
                403,
                "美工不能直接把任务标为不作图 —— 请用「申请移出」说明原因,"
                "由运营确认(POST /artwork-remove-request)")
    skus = [str(s or "").strip() for s in (body.skus or []) if str(s or "").strip()][:50]
    if not skus:
        raise HTTPException(422, "skus 不能为空")
    actor = (current_user.full_name or current_user.username or "").strip()
    removed: List[str] = []
    missing: List[str] = []
    for sku in skus:
        with engine.connect() as conn:
            prev = conn.execute(_sql_text(
                "SELECT task_status, designer, required_sets "
                "FROM listing_artwork_tasks WHERE sku = :sku"
            ), {"sku": sku}).mappings().first()
        try:
            ad.set_artwork_required(engine, sku=sku, status="not_required", sets=None,
                                    owner_scope=None if _has_artwork_manager_scope(current_user) else [actor])
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except LookupError:
            missing.append(sku)
            continue
        except Exception as exc:
            _raise_if_lock_timeout(exc)
            raise
        with engine.begin() as conn:
            conn.execute(_sql_text(
                "INSERT IGNORE INTO listing_product_events "
                "(sku, event_type, source_key, actor, event_title, event_detail, occurred_at) "
                "VALUES (:sku, 'ARTWORK_TASK_REMOVED', :sk, :actor, :title, CAST(:detail AS JSON), NOW())"
            ), {
                "sku": sku,
                "sk": f"artwork_remove:{sku}:{int(_time.time() * 1000)}",
                "actor": actor,
                "title": "美工视图移除(标记为不作图)",
                "detail": json.dumps({
                    "prevStatus": (prev or {}).get("task_status"),
                    "prevDesigner": (prev or {}).get("designer"),
                    "prevRequiredSets": (prev or {}).get("required_sets"),
                    "reason": (body.reason or "").strip() or None,
                }, ensure_ascii=False, default=str),
            })
        removed.append(sku)
        print(f"[artwork-remove] {actor} removed {sku} (prev={dict(prev) if prev else None})")
    return {"ok": True, "removed": removed, "missing": missing}




@router.post("/artwork-remove-request")
async def post_artwork_remove_request(
    request: Request,
    current_user: User = Depends(_artwork_dep),
):
    """美工申请把任务移出队列(不改任务状态,等运营确认)。body: {sku, reason}"""
    from listing.services import artwork_p0 as p0
    body = await request.json()
    sku = str(body.get("sku") or "").strip()
    if not sku:
        raise HTTPException(422, "sku 不能为空")
    actor = (current_user.full_name or current_user.username or "").strip()
    try:
        res = p0.request_removal(get_db_engine(), sku=sku, actor=actor,
                                reason=str(body.get("reason") or ""),
                                owner_scope=None if _has_artwork_manager_scope(current_user) else [actor])
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "申请失败")
    return res


@router.post("/artwork-remove-resolve")
async def post_artwork_remove_resolve(
    request: Request,
    current_user: User = Depends(_artwork_dep),
):
    """运营处理移出申请。body: {sku, approve: bool, reason?}
    同意 → 真取消(cancelled_by/at/reason 三件套必落);驳回 → 任务留在队列。"""
    from listing.services import artwork_p0 as p0
    body = await request.json()
    sku = str(body.get("sku") or "").strip()
    if not sku:
        raise HTTPException(422, "sku 不能为空")
    actor = (current_user.full_name or current_user.username or "").strip()
    try:
        res = p0.resolve_removal(get_db_engine(), sku=sku, actor=actor,
                                approve=bool(body.get("approve")), reason=str(body.get("reason") or ""),
                                owner_scope=None if _has_artwork_manager_scope(current_user) else [actor])
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "处理失败")
    return res


@router.post("/artwork-schedule")
async def post_artwork_schedule(
    request: Request,
    current_user: User = Depends(_artwork_dep),
):
    """设 due_at / 优先级(§5.4)。body: {sku, dueAt?, priority?, priorityReason?, priorityNote?}
    紧急必须给原因；产品开发人、当前图需提交人或美工负责人可设置。
    提交人按已记录的门户账号核验，不从美工分配或上传记录推断。
    """
    from listing.services import artwork_p0 as p0
    body = await request.json()
    sku = str(body.get("sku") or "").strip()
    if not sku:
        raise HTTPException(422, "sku 不能为空")
    def authorize(conn, skus):
        if _has_artwork_manager_scope(current_user):
            return
        from listing.services.artwork_requester import is_current_requester
        me = (current_user.full_name or "").strip()
        row = q.fetch_product_detail(get_db_engine(), sku) or {}
        owner = str(row.get("deadline_owner") or row.get("developer") or row.get("product_developer") or "").strip()
        if not row:
            raise HTTPException(404, "商品不存在")
        if (not me or me != owner) and not is_current_requester(conn, sku, current_user.id):
            raise HTTPException(403, "仅产品开发人、当前图需提交人或美工负责人可设置排期")
    actor = (current_user.full_name or current_user.username or "").strip()
    try:
        res = p0.set_schedule(
            get_db_engine(), sku=sku, actor=actor,
            due_at=str(body.get("dueAt") or ""), priority=str(body.get("priority") or ""),
            priority_reason=str(body.get("priorityReason") or ""),
            priority_note=str(body.get("priorityNote") or ""),
            owner_scope=None if _has_artwork_manager_scope(current_user) else [actor],
            authorize=authorize)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "设置失败")
    ad.clear_artwork_caches()
    return res


def _authorize_artwork_delivery(current_user, db, skus, conn, *, lock=True):
    if not _has_artwork_manager_scope(current_user):
        from listing.services.artwork_requester import is_current_requester
        for sku in skus:
            try:
                _assert_operator_owns_sku(get_db_engine(), current_user, db, sku, "设置最晚交付时间", require_existing=True)
            except HTTPException as exc:
                if exc.status_code != 403 or not is_current_requester(conn, sku, current_user.id, lock=lock):
                    raise


@router.get("/artwork-delivery-deadline")
def get_artwork_delivery_deadline(groupId: int = Query(..., gt=0),
        current_user: User = Depends(_artwork_dep), db: Session = Depends(get_db)):
    from listing.services import artwork_delivery as delivery
    try:
        return delivery.read_group(get_db_engine(), groupId,
            lambda conn, skus: _authorize_artwork_delivery(current_user, db, skus, conn, lock=False))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(503, "最晚交付时间暂时无法读取，请重试") from exc


@router.post("/artwork-delivery-deadline")
def post_artwork_delivery_deadline(body: ArtworkDeliveryDeadlineIn,
        current_user: User = Depends(_artwork_dep), db: Session = Depends(get_db)):
    from listing.services import artwork_delivery as delivery
    actor, uid = actor_of(current_user)
    try:
        result = delivery.set_deadline(get_db_engine(), skus=[body.sku] if body.sku else body.skus,
            group_id=body.groupId, due_at=body.dueAt, actor=actor, actor_uid=uid,
            authorize=lambda conn, skus: _authorize_artwork_delivery(current_user, db, skus, conn),
            owner_scope=None if _has_artwork_manager_scope(current_user) else product_developer_scope_names(current_user, db))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(503, "最晚交付时间未保存，请重试") from exc
    ad.clear_artwork_caches()
    return result


@router.get("/artwork-perf-adjustments")
def get_artwork_perf_adjustments(
    month: str = Query(""),
    designer: str = Query(""),
    businessLine: str = Query("puhuo"),
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """绩效调整流水(只增不改的账)。附当月分项汇总,每项可下钻。"""
    from listing.services import perf_adjust as pa
    names = _artwork_performance_scope(current_user, db, businessLine)
    designer = (designer or "").strip()
    can_manage = _has_artwork_manager_scope(current_user)
    if not can_manage and designer and designer not in names:
        raise HTTPException(403, "无权查看该美工的绩效流水")
    
    ledger_names = None if can_manage else names
    try:
        out = {"month": (month or "").strip(), "businessLine": businessLine,
               "canManage": can_manage, "designers": names,
               "items": pa.list_adjustments(db, month=month, designer=designer,
                   business_line=businessLine, designer_names=ledger_names, can_manage=can_manage)}
        if (month or "").strip():
            out["breakdown"] = pa.monthly_breakdown(db, month=month, designer=designer,
                business_line=businessLine, designer_names=ledger_names)
        return out
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/artwork-perf-adjustments")
async def post_artwork_perf_adjustment(
    request: Request,
    current_user: User = Depends(_artwork_dep),
    db: Session = Depends(get_db),
):
    """记一笔调整。body: {month, businessLine, designer, deltaSets, type, reason, reversesId?}
    ★ 只有负责人/admin 能记账 —— 修数权限不能下放。错账用冲销,不许改原行。"""
    if not _has_artwork_manager_scope(current_user):
        raise HTTPException(403, "只有美工负责人/管理员可以记绩效调整")
    from listing.services import perf_adjust as pa
    body = await request.json()
    business_line = str(body.get("businessLine") or "puhuo")
    designer = str(body.get("designer") or "").strip()
    adj_type = str(body.get("type") or "")
    if adj_type != "reversal":
        names = _artwork_performance_scope(current_user, db, business_line)
        if designer not in names:
            raise HTTPException(400, "请选择真实在职美工，不能使用主管看板身份记账")
    res = pa.add_adjustment(
        db, month=str(body.get("month") or ""),
        designer_name=designer, business_line=business_line,
        delta_sets=body.get("deltaSets"),
        adj_type=adj_type,
        reason=str(body.get("reason") or ""),
        operator_name=(current_user.full_name or current_user.username or "").strip(),
        operator_uid=getattr(current_user, "id", None),
        reverses_id=body.get("reversesId"))
    if not res.get("ok"):
        db.rollback()
        raise HTTPException(res.get("status", 400), res.get("error") or "记账失败")
    db.commit()
    if business_line == "puhuo":
        ad.clear_artwork_quota_cache()
    return res


@router.get("/artwork-long-pending")
def get_artwork_long_pending(
    days: int = Query(30, ge=1, le=365),
    developer: str = Query(""),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
):
    """长期未处理视图(平铺,一条不漏)。普通员工自动只看自己名下。"""
    from listing.services import artwork_p0 as p0
    dev = developer
    if not _has_artwork_manager_scope(current_user):
        dev = (current_user.full_name or "").strip()
    return p0.fetch_long_pending(get_db_engine(), days=days, developer=dev, business_line=business_line)


@router.get("/artwork-returned-pending")
def get_artwork_returned_pending(
    days: int = Query(0, ge=0, le=365),
    developer: str = Query(""),
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
):
    """See the collaboration README for environment and data scope."""
    from listing.services import artwork_p0 as p0
    dev = developer
    if not _has_artwork_manager_scope(current_user):
        dev = (current_user.full_name or "").strip()
    return p0.fetch_returned_pending(get_db_engine(), days=days, developer=dev, business_line=business_line)


@router.get("/artwork-remove-pending")
def get_artwork_remove_pending(
    business_line: Annotated[str, Query(alias="businessLine", pattern=r"^(puhuo|jingpu)?$")] = "",
    current_user: User = Depends(_artwork_dep),
):
    """待运营确认的移出申请。普通员工只看自己名下。"""
    from listing.services import artwork_p0 as p0
    dev = "" if _has_artwork_manager_scope(current_user) else (current_user.full_name or "").strip()
    return {"items": p0.pending_removals(get_db_engine(), developer=dev, business_line=business_line),
            "businessLine": business_line}


@router.get("/artwork-assign-check")
def get_artwork_assign_check(
    sku: str = Query(...),
    current_user: User = Depends(_artwork_dep),
):
    """派单前资料缺项检查。missing 为空 = 可派;反馈具体到缺什么。"""
    from listing.services import artwork_p0 as p0
    missing = p0.check_assign_readiness(get_db_engine(), sku.strip())
    return {"sku": sku.strip(), "ready": not missing, "missing": missing}



@router.get("/listing-records", response_model=ListingRecordsOut)
def get_listing_records_endpoint(
    shopId: Optional[int] = Query(None, description="按店铺 id 过滤(必须在用户可见范围内)"),
    marketplaceId: str = Query("", description="按 marketplace 过滤"),
    sku: str = Query("", description="按 SKU 过滤"),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    
    
    
    
    scope_names: Optional[List[str]] = None
    if shopId is not None and not is_admin(current_user):
        scope = _user_store_scope(current_user, db)
        if scope is not None:  
            shop = lr.find_shop_for_listing_record(
                get_db_engine(), shop_id=shopId, store_names=scope
            )
            if not shop:
                raise HTTPException(403, f"无权访问 shopId={shopId} 或店铺不存在")
    if shopId is None and not is_admin(current_user):
        if not (sku or "").strip():
            
            raise HTTPException(403, "请选择店铺,或输入 SKU 查询(仅管理员可查看全部店铺历史)")
        
        scope_names = _user_store_scope(current_user, db) or []

    records = lr.get_listing_records(
        get_db_engine(),
        shop_id=shopId,
        marketplace_id=marketplaceId or None,
        sku=sku or None,
        store_names=scope_names,
        limit=limit,
    )
    return ListingRecordsOut(ok=True, records=records)


@router.get("/listing-timeline")
def get_listing_timeline_endpoint(
    shopId: int = Query(..., ge=1),
    sku: str = Query(..., min_length=1, max_length=255),
    limit: int = Query(500, ge=1, le=1000),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """Local event history only; reads cannot call Amazon or mutate records."""
    engine = get_db_engine()
    shop = lr.find_shop_for_listing_record(
        engine, shop_id=shopId, store_names=_user_store_scope(current_user, db))
    if not shop:
        raise HTTPException(404, "店铺不存在或无权访问")
    try:
        return lr.get_listing_timeline(engine, shop=shop, sku=sku, limit=limit)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    except SQLAlchemyError as exc:
        logging.getLogger(__name__).warning("Listing timeline unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "历史记录暂时无法查询，请稍后重试")


@router.get("/listing-detail", response_model=ListingDetailOut)
def get_listing_detail_endpoint(
    sku: str = Query(..., min_length=1),
    shopId: Optional[int] = Query(None),
    marketplaceId: str = Query("", description="不传时从 shop 推断"),
    includedData: str = Query(
        "summaries,issues,attributes,offers,fulfillmentAvailability",
        description="SP-API getListingsItem 的 includedData",
    ),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """单 SKU 完整 listing 详情:SP-API 拉最新 + 我们 record + 历史事件。

    源 Node:server.js:547 fetchListingDetailForShop。
    流程:
      1. 找 shop(按 shopId / marketplaceId+sellerId 兜底)
      2. 鉴权 SP-API 拉 listings/item
      3. upsert 到 amazon_listing_records，回查摘要变化时追加观察节点
      4. 拿 events 历史
      5. 返合并结果

    ACL:
    - shopId 传了 → 必须在 user 可见 scope 内
    - 普通员工 + 无 shopId 时 → 必须是该 SKU 的 developer
    """
    sku = (sku or "").strip()
    if not sku:
        raise HTTPException(400, "sku is required")

    engine = get_db_engine()
    scope = _user_store_scope(current_user, db)

    shop: Optional[Dict[str, Any]] = None
    if shopId is not None:
        shop = lr.find_shop_for_listing_record(engine, shop_id=shopId, store_names=scope)
        if not shop:
            raise HTTPException(404, "Shop was not found or is not allowed.")
        
        marketplaceId = shop.get("marketplace_id") or marketplaceId

    if not marketplaceId:
        raise HTTPException(400, "shopId or marketplaceId is required")

    
    if not is_admin(current_user) and shopId is None:
        my_name = (current_user.full_name or "").strip()
        row = q.fetch_product_detail(engine, sku)
        if row and my_name:
            owners = q.product_developer_owner_names(row)
            if my_name not in owners:
                raise HTTPException(403, f"无权访问 SKU '{sku}'")

    
    try:
        auth = _resolve_sp_auth_for_listing_request(
            engine, shop_id=shopId, marketplace_id=marketplaceId
        )
    except Exception as e:
        raise HTTPException(404, f"找不到 marketplace={marketplaceId} 的 SP-API 授权: {e}")

    
    if shop is None:
        shop = lr.find_shop_for_listing_record(
            engine,
            marketplace_id=marketplaceId,
            seller_id=auth.get("seller_id"),
            store_names=scope,
        )

    
    requested_included = includedData or "summaries,issues,attributes,offers,fulfillmentAvailability"
    try:
        amazon = spa.get_listings_item(
            refresh_token=auth["refresh_token"],
            seller_id=auth["seller_id"],
            sku=sku,
            marketplace_id=marketplaceId,
            region=auth.get("region"),
            included_data=requested_included,
        )
    except Exception as exc:
        if requested_included == "summaries,issues,attributes":
            _record_listing_query_failure(engine, shop=shop, auth=auth, sku=sku, marketplace_id=marketplaceId, exc=exc)
            raise HTTPException(502, f"getListingsItem failed: {exc}")
        
        try:
            amazon = spa.get_listings_item(
                refresh_token=auth["refresh_token"],
                seller_id=auth["seller_id"],
                sku=sku,
                marketplace_id=marketplaceId,
                region=auth.get("region"),
                included_data="summaries,issues,attributes",
            )
        except Exception as exc2:
            _record_listing_query_failure(engine, shop=shop, auth=auth, sku=sku, marketplace_id=marketplaceId, exc=exc2)
            raise HTTPException(502, f"getListingsItem failed (fallback also): {exc2}")

    
    summaries = amazon.get("summaries") or []
    product_type = (summaries[0] if summaries else {}).get("productType") if isinstance(summaries, list) else None

    
    
    if product_type:
        try:
            from listing.services import accepted_patterns as _ap
            _ap.record_live_sample(engine, marketplace_id=marketplaceId,
                                   product_type=product_type, sku=sku,
                                   attributes=amazon.get("attributes"))
        except Exception as _exc:  
            print(f"[accepted-patterns] live hook skipped: {_exc}")

    
    try:
        record = lr.upsert_listing_record(
            engine,
            shop=shop,
            auth=auth,
            sku=sku,
            marketplace_id=marketplaceId,
            product_type=product_type,
            payload=None,
            amazon_result={"ok": True, **amazon,
                           "_lifecycle": {"actorName": (current_user.full_name or "").strip()}},
            operation="QUERY",
            checked=True,
        )
    except Exception as exc:
        
        record = None

    
    history: List[Dict[str, Any]] = []
    try:
        if record and record.get("id"):
            history = lr.get_listing_record_history(
                engine, record_id=record["id"], limit=20
            )
        elif auth.get("seller_id"):
            history = lr.get_listing_record_history(
                engine,
                seller_id=auth["seller_id"],
                marketplace_id=marketplaceId,
                sku=sku,
                limit=20,
            )
    except Exception:
        history = []

    return ListingDetailOut(
        ok=True,
        sku=sku,
        shop=shop,
        marketplaceId=marketplaceId,
        sellerId=auth.get("seller_id") or "",
        amazon=amazon,
        record=record,
        history=history,
    )









@router.get("/store-listings")
def get_store_listings(
    shopId: Optional[int] = Query(None, description="amz_shop_list.id; 不传则聚合当前用户可见店铺"),
    shopIds: str = Query("", description="可选,逗号分隔的店铺 id 子集; 会与当前用户可见店铺取交集"),
    search: str = Query("", description="模糊搜 seller_sku/asin/标题/本地SKU"),
    status: str = Query("", description="1=在售 0=停售 空=全部"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(50, ge=1, le=200),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    engine = get_db_engine()
    scope = _user_store_scope(current_user, db)
    if shopId is not None:
        shop = lr.find_shop_for_listing_record(engine, shop_id=shopId, store_names=scope)
        if not shop:
            raise HTTPException(404, "店铺不存在或无权访问")
        shops = [shop]
        sid_values = [shop.get("sid")]
        if not sid_values[0]:
            raise HTTPException(
                400, f"店铺「{shop.get('Shop_Name') or shopId}」未绑定领星 sid,无法拉在线 listing"
            )
    else:
        shops = q.fetch_shops(engine, scope)
        requested_ids: set[int] = set()
        for raw in re.split(r"[\s,;，；]+", shopIds or ""):
            try:
                value = int(str(raw or "").strip())
            except (TypeError, ValueError):
                continue
            if value > 0:
                requested_ids.add(value)
        if requested_ids:
            shops = [s for s in shops if int(s.get("id") or 0) in requested_ids]
        sid_values = [s.get("sid") for s in shops if str(s.get("sid") or "").strip()]

    def _public_shop(s: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": s.get("id"),
            "sid": s.get("sid"),
            "shopName": s.get("Shop_Name"),
            "marketplaceId": s.get("marketplace_id"),
            "hasAuth": bool(s.get("sp_has_auth")),
        }

    public_shops = [_public_shop(s) for s in shops if str(s.get("sid") or "").strip()]
    if not sid_values:
        from listing.services.listing_origin import empty_origin_summary

        return {
            "ok": True,
            "shop": public_shops[0] if len(public_shops) == 1 else None,
            "shops": public_shops,
            "shopCount": len(public_shops),
            "authorizedShopCount": sum(1 for s in public_shops if s.get("hasAuth")),
            "items": [],
            "total": 0,
            "page": page,
            "pageSize": pageSize,
            "sourceSummary": empty_origin_summary(),
        }
    result = q.fetch_store_listings(
        engine, sid=sid_values, search=search, status=status, page=page, page_size=pageSize,
    )
    return {
        "ok": True,
        "shop": public_shops[0] if len(public_shops) == 1 else None,
        "shops": public_shops,
        "shopCount": len(public_shops),
        "authorizedShopCount": sum(1 for s in public_shops if s.get("hasAuth")),
        **result,
    }


@router.get("/store-listing-local-sku")
def get_store_listing_local_sku(
    sellerSku: str = Query(..., description="店铺 Seller SKU(在线 listing 的提交 SKU)"),
    shopId: int = Query(..., description="amz_shop_list.id"),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """seller_sku → 本地 SKU 反查(领星镜像,只读)。

    在线 Listing 编辑模式(先建空壳、后补文案图片)用:工作台拿它自动关联内部 SKU,
    带出商品资料 / 文案库 / 美工图供「一键补全」。ACL 与 /store-listings 同口径。
    """
    engine = get_db_engine()
    scope = _user_store_scope(current_user, db)
    shop = lr.find_shop_for_listing_record(engine, shop_id=shopId, store_names=scope)
    if not shop:
        raise HTTPException(404, "店铺不存在或无权访问")
    sid = str(shop.get("sid") or "").strip()
    if not sid:
        return {"ok": True, "localSku": None, "reason": "店铺未绑定领星 sid"}
    local = q.fetch_local_sku_for_seller_sku(engine, sid=sid, seller_sku=sellerSku)
    return {"ok": True, "localSku": local}


@router.post("/listing-error-report")
def post_listing_error_report(
    body: ListingErrorReportIn,
    current_user: User = Depends(_menu_dep),
):
    """See the collaboration README for environment and data scope."""
    engine = get_db_engine()
    return erp.submit_error_report(engine, {
        "sku": body.sku,
        "seller_sku": body.sellerSku,
        "shop_id": body.shopId,
        "shop_name": body.shopName,
        "marketplace_id": body.marketplaceId,
        "product_type": body.productType,
        "stage": body.stage,
        "error_text": body.errorText,
        "issues": body.issues,
        "reporter": (current_user.full_name or current_user.username or "").strip(),
    })


@router.get("/listing-success-stats")
def get_listing_success_stats(
    days: int = Query(30, ge=1, le=365),
    current_user: User = Depends(_menu_dep),
):
    """建 listing 成功率(提交事件流):全站 + 当前用户(按 productList 开发人归属)。"""
    engine = get_db_engine()
    me = (current_user.full_name or "").strip()
    mine = q.fetch_listing_success_stats(engine, developer=me, days=days) if me else None
    return {"ok": True, "developer": me or None, "mine": mine,
            "all": q.fetch_listing_success_stats(engine, days=days)}


@router.get("/pt-field-usage")
def get_pt_field_usage(
    productType: str = Query(...),
    marketplaceId: str = Query(...),
    current_user: User = Depends(_menu_dep),
):
    """类目字段填充率(端到端学习·字段层):该 (PT, 站点) 上线样本里每个属性被填的比例。
    样本 = ACCEPTED 提交 payload + 在线 listing 反填 attributes(与已接受口径同源)。"""
    engine = get_db_engine()
    return {"ok": True, **fus.get_field_usage(engine, marketplace_id=marketplaceId, product_type=productType)}


def _offer_value_has_price(offer_value: Any) -> bool:
    """purchasable_offer 值里是否含 >0 的价格(兼容 value_with_tax / value / amount 多种键名)。"""
    if not isinstance(offer_value, list):
        return False
    price_keys = ("value_with_tax", "value", "amount")
    for off in offer_value:
        if not isinstance(off, dict):
            continue
        for op in (off.get("our_price") or []):
            if not isinstance(op, dict):
                continue
            for sch in (op.get("schedule") or []):
                if not isinstance(sch, dict):
                    continue
                for pk in price_keys:
                    v = sch.get(pk)
                    try:
                        if v is not None and float(v) > 0:
                            return True
                    except (TypeError, ValueError):
                        pass
    return False


def _merge_schedule_preserving_base(base_sched: Any, edited_sched: Any) -> Any:
    """合并 our_price[].schedule:编辑值(价格)覆盖,保留 base 的 start_at/end_at 等促销窗口字段。"""
    if not isinstance(base_sched, list) or not base_sched:
        return edited_sched
    if not isinstance(edited_sched, list) or not edited_sched:
        return edited_sched
    b0 = base_sched[0] if isinstance(base_sched[0], dict) else {}
    e0 = edited_sched[0] if isinstance(edited_sched[0], dict) else {}
    m0 = dict(b0)
    m0.update(e0)  
    return [m0] + list(base_sched[1:])


def _merge_our_price_preserving_base(base_op: Any, edited_op: Any) -> Any:
    if not isinstance(base_op, list) or not base_op:
        return edited_op
    if not isinstance(edited_op, list) or not edited_op:
        return edited_op
    b0 = base_op[0] if isinstance(base_op[0], dict) else {}
    e0 = edited_op[0] if isinstance(edited_op[0], dict) else {}
    m0 = dict(b0)
    for k, v in e0.items():
        m0[k] = _merge_schedule_preserving_base(b0.get("schedule"), v) if k == "schedule" else v
    return [m0] + list(base_op[1:])


def _merge_offer_preserving_base(base_offers: Any, edited_offers: Any) -> Any:
    """See the collaboration README for environment and data scope."""
    if not isinstance(base_offers, list) or not base_offers:
        return edited_offers
    if not isinstance(edited_offers, list):
        return edited_offers
    base_by_mp = {o.get("marketplace_id"): o for o in base_offers if isinstance(o, dict)}
    merged = []
    for eo in edited_offers:
        if not isinstance(eo, dict):
            merged.append(eo)
            continue
        bo = base_by_mp.get(eo.get("marketplace_id"))
        if not isinstance(bo, dict):
            merged.append(eo)
            continue
        m = dict(bo)  
        for k, v in eo.items():
            m[k] = _merge_our_price_preserving_base(bo.get("our_price"), v) if k == "our_price" else v
        merged.append(m)
    return merged


@router.post("/listing-edit")
async def listing_edit(
    request: Request,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """See the collaboration README for environment and data scope."""
    body = await request.json()
    scope = _user_store_scope(current_user, db)  
    return await run_in_threadpool(_listing_edit_impl, body, current_user, scope)


def _listing_edit_impl(
    body: Dict[str, Any],
    current_user: User,
    scope: Optional[List[str]],
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    sku = str(body.get("sku") or body.get("sellerSku") or "").strip()
    shop_id = body.get("shopId")
    product_type = str(body.get("productType") or "").strip()
    edited_attrs = body.get("attributes") or {}
    if not sku:
        raise HTTPException(400, "sku(seller_sku)必填")
    if shop_id is None:
        raise HTTPException(400, "shopId 必填(线上编辑必须指定店铺)")
    if not isinstance(edited_attrs, dict) or not edited_attrs:
        raise HTTPException(400, "attributes 不能为空")

    engine = get_db_engine()
    shop = lr.find_shop_for_listing_record(engine, shop_id=int(shop_id), store_names=scope)
    if not shop:
        raise HTTPException(404, "店铺不存在或无权访问")
    marketplace_id = shop.get("marketplace_id") or str(body.get("marketplaceId") or "").strip()
    if not marketplace_id:
        raise HTTPException(400, "无法确定 marketplace")

    try:
        auth = _resolve_sp_auth_for_listing_request(
            engine, shop_id=int(shop_id), marketplace_id=marketplace_id
        )
    except Exception as e:
        raise HTTPException(404, f"找不到该店铺的 SP-API 授权: {e}")

    
    try:
        live = spa.get_listings_item(
            refresh_token=auth["refresh_token"],
            seller_id=auth["seller_id"],
            sku=sku,
            marketplace_id=marketplace_id,
            region=auth.get("region"),
            included_data="summaries,attributes",
        )
    except spa.SpApiError as e:
        raise HTTPException(e.status_code or 502, f"拉线上 listing 失败: {e}")
    except Exception as e:
        raise HTTPException(502, f"拉线上 listing 失败: {e}")
    base_attrs = live.get("attributes") or {}
    
    summaries = live.get("summaries") or []
    live_pt = (summaries[0] if summaries else {}).get("productType") if isinstance(summaries, list) else None
    
    
    if product_type and live_pt and product_type != live_pt:
        raise HTTPException(
            409,
            f"该 listing 线上类型已变为 {live_pt}(打开编辑时为 {product_type}),"
            f"请重新打开编辑页以加载正确的表单后再保存。",
        )
    product_type = live_pt or product_type
    if not product_type:
        raise HTTPException(400, "无法确定 productType")

    
    patches = diff_attributes_to_patches(base_attrs, edited_attrs)
    if not patches:
        return {
            "ok": True, "status": "NO_CHANGE", "sku": sku,
            "patchCount": 0, "patches": [], "message": "没有检测到改动,未推送 Amazon",
        }

    
    
    base_offer = base_attrs.get("purchasable_offer")
    for p in patches:
        if p.get("path") == "/attributes/purchasable_offer" and p.get("op") in ("add", "replace"):
            p["value"] = _merge_offer_preserving_base(base_offer, p.get("value"))

    
    for p in patches:
        if p.get("path") == "/attributes/purchasable_offer":
            if p.get("op") == "delete":
                raise HTTPException(422, "不允许通过编辑删除报价(purchasable_offer);如需下架请走专门流程。")
            if not _offer_value_has_price(p.get("value")):
                raise HTTPException(422, "报价缺失价格(purchasable_offer 无 our_price),请填写价格后再保存。")

    
    try:
        from listing.services import trademark_blocklist as _tb
        _tm = _tb.scan_patches(get_db_engine(), patches)
    except Exception as _e:  # noqa: BLE001
        print(f"[listing] trademark scan (live-edit) skipped: {_e}")
        _tm = []
    if _tm:
        _d = "、".join(f"{lbl}「{tm}」" for lbl, tm in _tm)
        raise HTTPException(
            422,
            f"改动的文案含疑似第三方商标/IP:{_d} —— 会被判「商标徽标滥用」下架并扣账户健康,已拦截未保存。"
            f"请删掉这些品牌词再保存。若确属自有品牌或误报,请让管理员在「商标黑名单」里调整。",
        )

    
    
    
    
    
    patch_body = {"productType": product_type, "patches": patches}
    try:
        result = spa.patch_listings_item(
            refresh_token=auth["refresh_token"],
            seller_id=auth["seller_id"],
            sku=sku,
            marketplace_id=marketplace_id,
            region=auth.get("region"),
            body=patch_body,
        )
    except Exception as e:
        _err = str(e)
        _why = explain_patch_error(_err, patches)
        try:
            lr.upsert_listing_record(
                engine, shop=shop, auth=auth, sku=sku, marketplace_id=marketplace_id,
                product_type=product_type, payload=patch_body,
                amazon_result={"ok": False, "status": "PATCH_FAILED",
                               "error": _err, "explain": _why,
                               "issues": [{"code": str(getattr(e, "status_code", None) or type(e).__name__),
                                           "message": str(_why or "编辑未完成，请回查状态")}],
                               "paths": [str(p.get("path")) for p in patches],
                               "_lifecycle": {
                                   "actorName": (current_user.full_name or "").strip(),
                                   "stage": "failure" if (getattr(e, "status_code", 0) or 0) in range(400, 500)
                                            and getattr(e, "status_code", 0) not in (408, 429) else "unknown"}},
                operation="PATCH", checked=False,
            )
        except Exception as exc:  # noqa: BLE001 落库失败不能盖掉真正的报错
            print(f"[listing-edit] 失败事件落库跳过: {exc}")
        _name, _uid = actor_of(current_user)
        try:
            log_event(
                engine, event_type=EventType.LISTING_PATCH, actor=_name, actor_uid=_uid,
                sku=sku, title="线上编辑推回失败",
                detail={"marketplaceId": marketplace_id, "productType": product_type,
                        "error": _err[:500], "explain": _why,
                        "paths": [str(p.get("path")) for p in patches][:30],
                        "patchCount": len(patches), "shopId": shop_id},
            )
        except Exception:  # noqa: BLE001
            pass
        _status = getattr(e, "status_code", None) or 502
        raise HTTPException(_status, f"推回失败:{_why}。Amazon 原文:{_err}" if _why
                            else f"patchListingsItem 失败: {_err}")

    ok = result.get("status") != "INVALID"

    
    try:
        lr.upsert_listing_record(
            engine, shop=shop, auth=auth, sku=sku, marketplace_id=marketplace_id,
            product_type=product_type,
            payload={"productType": product_type, "patches": patches},
            amazon_result={"ok": ok, **result,
                           "_lifecycle": {"actorName": (current_user.full_name or "").strip()}},
            operation="PATCH", checked=False,
        )
    except Exception as exc:
        print(f"[listing-edit] upsert record skipped: {exc}")
    _name, _uid = actor_of(current_user)
    log_event(
        engine, event_type=EventType.LISTING_PATCH, actor=_name, actor_uid=_uid,
        sku=sku, title=f"线上编辑推回:{result.get('status')}",
        detail={
            "marketplaceId": marketplace_id, "productType": product_type,
            "status": result.get("status"), "ok": ok,
            "paths": [str(p.get("path")) for p in patches][:30],
            "patchCount": len(patches), "shopId": shop_id,
        },
    )
    return {
        "ok": ok, "status": result.get("status"), "sku": sku,
        "submissionId": result.get("submissionId"),
        "issues": result.get("issues") or [],
        "patchCount": len(patches), "patches": patches,
    }









@router.get("/pt-value-hints")
def get_pt_value_hints(
    productType: str = Query(..., min_length=1),
    marketplaceId: str = Query(..., min_length=5),
    topN: int = Query(8, ge=1, le=30),
    current_user: User = Depends(_menu_dep),
):
    """某 (productType, marketplace) 下,已成功 listing 里各属性实际填过的值 + 填充率。

    建 listing 表单用:字段旁展示「该类目常填值」+ 填充率(揭示 de-facto 必填)。
    纯聚合的跨店铺类目知识,不含店铺私有数据,故不加 store scope。
    """
    engine = get_db_engine()
    try:
        return avs.get_value_hints(
            engine, product_type=productType, marketplace_id=marketplaceId, top_n=topN
        )
    except Exception as e:
        raise HTTPException(500, f"取填值建议失败: {e}")


@router.post("/pt-value-hints/rebuild")
def rebuild_pt_value_hints(current_user: User = Depends(_menu_dep)):
    """See the collaboration README for environment and data scope."""
    if not is_admin(current_user):
        raise HTTPException(403, "仅管理员可重算填值语料")
    engine = get_db_engine()
    try:
        stats = avs.rebuild_stats(engine)
    except Exception as e:
        raise HTTPException(500, f"重算失败: {e}")
    return {"ok": True, **stats}









@router.post("/sourcing/keyword-suggest")
async def sourcing_keyword_suggest(request: Request, _: User = Depends(_sourcing_dep)):
    """MiniMax 按种子词/品类生成选品关键词方向(替代 SellerSprite 关键词场景)。"""
    body = await request.json()
    seed = str((body.get("seed") or "")).strip()
    country = str((body.get("country") or "GB")).strip().upper()
    if not seed:
        raise HTTPException(400, "seed(品类/种子词)不能为空")
    from listing.services import ai_minimax as aim
    if not aim.is_configured():
        raise HTTPException(503, "MiniMax 未配置")
    prompt = (
        f"你是亚马逊{country}站选品专家。围绕「{seed}」给出 8 个有潜力的细分选品关键词方向"
        "(英文 Amazon 搜索词,小而精、避开大词红海)。每个方向给一句中文理由(需求/差异化点)。"
        "严格输出 JSON 数组,不要任何额外文字,格式:"
        '[{"keyword":"english search term","reason":"中文理由"}]'
    )
    try:
        
        
        res = await run_in_threadpool(aim.call_minimax, prompt, max_tokens=8192, temperature=0.8, timeout=150)
    except Exception as e:
        raise HTTPException(502, f"MiniMax 调用失败: {e}")
    text = (res.get("text") or "").strip()
    keywords: List[Dict[str, Any]] = []
    try:
        m = re.search(r"\[.*\]", text, re.S)
        if m:
            parsed = json.loads(m.group(0))
            for it in parsed if isinstance(parsed, list) else []:
                if isinstance(it, dict) and it.get("keyword"):
                    keywords.append({
                        "keyword": str(it.get("keyword")).strip(),
                        "reason": str(it.get("reason") or "").strip(),
                    })
    except Exception:
        pass
    return {"ok": True, "seed": seed, "country": country, "keywords": keywords, "raw": text if not keywords else None}


@router.get("/sourcing/competitor-search")
def sourcing_competitor_search(
    query: str = Query(..., min_length=1, description="关键词,或竞品 ASIN/链接"),
    country: str = Query("GB", description="站点国家码 GB/US/DE..."),
    page: int = Query(1, ge=1, le=10),
    _: User = Depends(_sourcing_dep),
):
    """关键词选品走卖家精灵(真实月销);query 是 ASIN/链接则走 SP-API 官方目录返该单品。

    RapidAPI 已弃用:ASIN 详情/类目 → SP-API catalog(免费官方);关键词→商品(带 units)
    → 卖家精灵(月销是它的独家数据,SP-API/爬虫都拿不到)。
    """
    from listing.services import competitor_rapidapi as crp  
    from listing.services import competitor_spapi as csp
    from listing.services import sellersprite_client as ss
    q_str = query.strip()
    ctry = (crp.country_from_amazon_url(q_str) or country or "GB").upper()
    asin = crp.extract_asin(q_str)

    if asin:
        
        mp = csp.marketplace_id_for_country(ctry)
        if not mp:
            raise HTTPException(400, f"{ctry} 站无 SP-API 授权,换一个有授权的站点")
        try:
            cat = sc.call_with_marketplace_auth(
                get_db_engine(), mp,
                lambda auth: spa.search_catalog_items(
                    refresh_token=auth["refresh_token"], marketplace_id=mp, region=auth.get("region"),
                    identifiers=asin, identifiers_type="ASIN",
                    included_data=csp._CATALOG_INCLUDED_DATA, page_size=1),
            )
        except spa.SpApiError as e:
            raise HTTPException(e.status_code or 502, f"SP-API 目录查询失败: {e}")
        except Exception as e:
            raise HTTPException(502, f"SP-API 目录查询失败: {e}")
        cat_items = cat.get("items") or []
        norm = csp.normalize_catalog_competitor(cat_items[0], mp) if cat_items else None
        if not norm:
            return {"ok": True, "mode": "asin", "country": ctry, "items": []}
        item = {
            "asin": norm.get("asin") or asin,
            "title": norm.get("title") or "",
            "price": None,          
            "priceText": "",
            "image": (norm.get("images") or [None])[0],
            "rating": None,
            "numRatings": None,
            "isBestSeller": False,
            "bestSellersRank": norm.get("bestSellersRank") or [],
            "categoryPath": norm.get("categoryPath") or [],
            "url": norm.get("sourceUrl") or "",
        }
        return {"ok": True, "mode": "asin", "country": ctry, "items": [item]}

    
    if not ss.is_configured():
        raise HTTPException(503, "关键词选品数据源=卖家精灵 MCP(仅 Claude/agent 会话可调,后端无 API);"
                                 "请让 Claude 会话跑一轮 MCP 选品补池,或购 OpenAPI 后配 SELLERSPRITE_SECRET_KEY")
    market = ss.marketplace_for_country(ctry)
    try:
        raw = ss.research_products(q_str, market, min_units=31, size=20, page=page,
                                   order_field="total_units", order_desc=True)
    except Exception as e:
        raise HTTPException(502, f"卖家精灵选品失败: {e}")
    items = []
    for p in raw:
        units = p.get("units")
        badge = p.get("badge") if isinstance(p.get("badge"), dict) else {}
        items.append({
            "asin": p.get("asin") or "",
            "title": p.get("title") or "",
            "price": p.get("price") if isinstance(p.get("price"), (int, float)) and p.get("price") not in (-1, -1.0) else p.get("averagePrice"),
            "priceText": "",
            "currency": "",
            "image": p.get("imageUrl") or "",
            "rating": p.get("rating"),
            "numRatings": p.get("ratings"),
            "salesVolume": f"月销~{units}" if isinstance(units, (int, float)) else "",
            "monthlySales": units,
            "isBestSeller": bool(badge.get("bestSeller") not in (None, "", "N")),
            "parentAsin": p.get("parent") or "",
            "variations": p.get("variations"),
            "nodeLabelPath": p.get("nodeLabelPath") or "",
            "url": p.get("url") or "",
        })
    return {"ok": True, "mode": "keyword", "country": ctry, "items": items}


@router.post("/sourcing/ai-analyze")
async def sourcing_ai_analyze(request: Request, _: User = Depends(_sourcing_dep)):
    """MiniMax 结构化选品评分卡(五维评分 + 主要风险 + 后续建议),喂真实竞品数据 + 毛利。"""
    body = await request.json()
    title = str((body.get("title") or "")).strip()
    keyword = str((body.get("keyword") or "")).strip()
    country = str((body.get("country") or "GB")).strip().upper()
    price = body.get("price")
    image = str((body.get("image") or "")).strip()
    rating = body.get("rating")
    num_ratings = body.get("numRatings")
    sales = str((body.get("salesVolume") or "")).strip()
    bsr = str((body.get("bsr") or "")).strip()
    margin = body.get("marginPct")
    cost = body.get("cost")
    if not (title or keyword):
        raise HTTPException(400, "title 或 keyword 至少给一个")
    from listing.services import ai_minimax as aim
    if not aim.is_configured():
        raise HTTPException(503, "MiniMax 未配置")

    def _f(v, suffix=""):
        return f"{v}{suffix}" if v not in (None, "", "None") else "未知"

    prompt = (
        f"你是资深亚马逊{country}站选品分析师。基于以下竞品真实数据给出结构化选品评估,务实不要套话。\n\n"
        f"竞品标题:{title or '(未提供)'}\n"
        f"关键词方向:{keyword or '(未提供)'}\n"
        f"售价:{_f(price)} | 评分:{_f(rating)}({_f(num_ratings)} 条评论)| 月销:{_f(sales)} | BSR:{_f(bsr)}\n"
        f"1688 估算成本(RMB):{_f(cost)} | 估算毛利率:{_f(margin, '%')}\n\n"
        "严格按以下格式输出中文:\n"
        "【综合评分】X/100\n"
        "【五维评分】\n"
        "- 市场需求 X/100(销量/评论体量/趋势)\n"
        "- 竞争难度 X/100(评论门槛/头部垄断;分越高=竞争越小越好)\n"
        "- 利润潜力 X/100(毛利/价格带/FBA;成本未知就按价格带粗判)\n"
        "- 差异化机会 X/100(能不能做出不同)\n"
        "- 合规风险 X/100(分越高=越安全)\n"
        "【主要风险】2-3 条\n"
        "【后续建议】综合分>75 建议深入调研(写要核实什么);60-75 暂缓(等什么条件);<60 不建议(写主因)\n"
        "总字数 350 字内。"
    )
    images = [image] if image else None
    try:
        res = await run_in_threadpool(
            aim.call_minimax, prompt, image_urls=images, max_tokens=8192, temperature=0.7, timeout=150
        )
    except Exception as e:
        raise HTTPException(502, f"MiniMax 调用失败: {e}")
    return {"ok": True, "analysis": (res.get("text") or "").strip(), "imagesUsed": res.get("imagesUsed", 0)}


@router.post("/sourcing/1688-supply-estimate")
async def sourcing_1688_supply_estimate(request: Request, _: User = Depends(_sourcing_dep)):
    """See the collaboration README for environment and data scope."""
    body = await request.json()
    image_url = str((body.get("imageUrl") or "")).strip()
    if not image_url:
        raise HTTPException(400, "imageUrl 不能为空")
    
    fallback_keyword = str((body.get("keyword") or "")).strip() or None
    try:
        limit = int(body.get("limit") or 8)
        detail_limit = int(body.get("detailLimit") or 1)
    except (TypeError, ValueError):
        limit, detail_limit = 8, 1
    from listing.services import supplier_1688 as s1688
    if not s1688.is_configured():
        raise HTTPException(503, "1688 RapidAPI key 未配置")
    try:
        
        result = await run_in_threadpool(
            s1688.supply_estimate,
            image_url,
            limit=max(1, min(limit, 20)),
            detail_limit=max(0, min(detail_limit, 3)),
            fallback_keyword=fallback_keyword,
        )
    except s1688.Supplier1688Unavailable as e:
        
        raise HTTPException(502, f"1688 不可用: {e}")
    except Exception as e:
        raise HTTPException(502, f"1688 核价失败: {e}")
    return {"ok": True, **result}


@router.get("/sourcing/weekly-runs")
@cached_endpoint(ttl=300)
def sourcing_weekly_runs(
    country: str = Query("GB", description="站点国家码;当前仅英国站 GB"),
    limit: int = Query(12, ge=1, le=50),
    current_user: User = Depends(_sourcing_dep),
):
    """AI 选品每周 ABA 扫描批次列表。

    每个批次的 visible_product_count/keyword_count 需按可见性门(Python)逐条算,
    属重活;周级数据极稳定 → 300s TTL 缓存(新批次跑完会主动失效)。"""
    from listing.services import ai_sourcing_weekly

    c = (country or "GB").strip().upper()
    engine = get_db_engine()
    rows = ai_sourcing_weekly.fetch_runs(engine, country=c, limit=limit)
    for row in rows:
        try:
            detail = ai_sourcing_weekly.fetch_run_detail(engine, int(row.get("id") or 0))
            row["visible_product_count"] = sum(
                len(keyword.get("products") or [])
                for keyword in (detail.get("keywords") or [])
            )
            row["visible_keyword_count"] = len(detail.get("keywords") or [])
        except Exception:
            row["visible_product_count"] = 0
            row["visible_keyword_count"] = 0
    return {"ok": True, "country": c, "runs": rows}


def _weekly_visible_product_count(run_detail: Dict[str, Any]) -> int:
    return sum(
        len(keyword.get("products") or [])
        for keyword in (run_detail.get("keywords") or [])
    )


@router.get("/sourcing/weekly-runs/{run_id}")
def sourcing_weekly_run_detail(
    run_id: int,
    _: User = Depends(_sourcing_dep),
):
    """See the collaboration README for environment and data scope."""
    from listing.services import ai_sourcing_weekly

    engine = get_db_engine()
    try:
        detail = ai_sourcing_weekly.fetch_run_detail(engine, run_id)
    except KeyError:
        raise HTTPException(404, "AI选品批次不存在")
    if _weekly_visible_product_count(detail) <= 0:
        country = str(detail.get("country_code") or "GB").strip().upper()
        for row in ai_sourcing_weekly.fetch_runs(engine, country=country, limit=12):
            fallback_id = int(row.get("id") or 0)
            if not fallback_id or fallback_id == int(run_id):
                continue
            try:
                fallback = ai_sourcing_weekly.fetch_run_detail(engine, fallback_id)
            except Exception:
                continue
            if _weekly_visible_product_count(fallback) > 0:
                fallback["_fallbackFromRun"] = run_id
                fallback["fallback_from_run"] = run_id
                detail = fallback
                break
    return {"ok": True, "run": detail}


def _ai_selection_item_key(it: Dict[str, Any]) -> str:
    """一条选品的唯一标识(认领用)。组合按两件标识,选品池/ABA 单品按 ASIN。"""
    src = str(it.get("source") or "").strip()
    if src == "online_online":
        a = str(it.get("compAAsin") or it.get("amazonAsin") or it.get("comp_a_sku") or "")
        b = str(it.get("compBAsin") or it.get("comp_b_sku") or "")
        lo, hi = sorted([a, b])
        return f"combo:oo:{lo}+{hi}"
    if src == "online_local":
        a = str(it.get("comp_a_sku") or "")  
        b = str(it.get("compBAsin") or it.get("comp_b_sku") or "")  
        return f"combo:ol:{a}+{b}"
    if src == "local_local":
        a, b = str(it.get("comp_a_sku") or ""), str(it.get("comp_b_sku") or "")
        lo, hi = sorted([a, b])
        return f"combo:ll:{lo}+{hi}"
    
    
    
    return f"pool:{str(it.get('parent_asin') or it.get('asin') or it.get('comp_a_sku') or '')}"


def _annotate_selection_response(engine, resp: Dict[str, Any], current_user: User) -> Dict[str, Any]:
    """给选品列表响应的 items 标注认领态、隐藏别人认领的品,并注入 viewer。"""
    from listing.services import ai_selection_claims as claims

    admin = is_admin(current_user)
    items = resp.get("items") or []
    for it in items:
        if not it.get("itemKey"):
            it["itemKey"] = _ai_selection_item_key(it)
        it["itemType"] = "pool" if it["itemKey"].startswith("pool:") else "combo"
    visible = claims.annotate_items(
        engine, items, viewer_uid=current_user.id, viewer_is_admin=admin
    )
    hidden = len(items) - len(visible)
    resp["items"] = visible
    
    
    
    if hidden:
        resp["hiddenClaimed"] = hidden
    resp["viewer"] = {"uid": current_user.id, "name": current_user.full_name, "isAdmin": admin}
    return resp


@router.get("/sourcing/product-pool")
def sourcing_product_pool(
    marketplace: str = Query("UK", description="站点;默认 UK"),
    status: str = Query("candidate", description="candidate/rejected/priced/all"),
    grade: str = Query("", description="priority/testable/caution(阶段B富化后)"),
    search: str = Query("", description="标题/ASIN/方向词/品牌 模糊匹配"),
    priced: str = Query("", description="priced=已核价 / unpriced=未核价"),
    min_fit: str = Query("", description="货盘匹配分下限(只看与我们在售品相似的)"),
    sort: str = Query("units", description="units/price/revenue/rating/newest/margin/fit"),
    page: int = Query(1, ge=1),
    page_size: int = Query(60, ge=1, le=200, alias="pageSize"),
    current_user: User = Depends(_sourcing_dep),
):
    """AI 选品池(卖家精灵 MCP 直连)读取 —— 文档 19 的 ai_product_pool 表。

    Agent 端调 MCP(keyword_research+product_research,种子词由我们货盘派生)→
    ai_product_pool.ingest_products 清洗入库 + 货盘匹配评分;本端点只读渲染,不触发 MCP/写。
    """
    from listing.services import ai_product_pool

    engine = get_db_engine()
    resp = ai_product_pool.query_pool(
        engine,
        marketplace=marketplace,
        status=status,
        grade=grade,
        search=search,
        priced=priced,
        min_fit=min_fit,
        sort=sort,
        page=page,
        page_size=page_size,
    )
    return _annotate_selection_response(engine, resp, current_user)


@router.get("/sourcing/claim-taste-seeds")
def sourcing_claim_taste_seeds(
    limit: int = Query(40, ge=1, le=100),
    _: User = Depends(require_admin),
):
    """See the collaboration README for environment and data scope."""
    from listing.services import ai_product_pool

    return {"ok": True, **ai_product_pool.claim_taste_seeds(get_db_engine(), limit=limit)}


@router.post("/sourcing/ingest-items")
async def sourcing_ingest_items(request: Request, _: User = Depends(require_admin)):
    """See the collaboration README for environment and data scope."""
    from listing.services import ai_product_pool

    body = await request.json()
    items = body.get("items") or []
    source_keyword = str(body.get("sourceKeyword") or body.get("source_keyword") or "").strip()
    if not source_keyword:
        raise HTTPException(status_code=400, detail="sourceKeyword 必填")
    if not isinstance(items, list) or not items:
        raise HTTPException(status_code=400, detail="items 必须是非空数组")
    marketplace = (str(body.get("marketplace") or "UK").strip() or "UK")
    allow_seasonal = bool(body.get("allowSeasonal", False))
    try:
        res = ai_product_pool.ingest_products(
            get_db_engine(), items, source_keyword=source_keyword,
            marketplace=marketplace, allow_seasonal=allow_seasonal,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"入池失败: {exc}") from exc
    return {"ok": True, **res}


@router.post("/sourcing/backfill-images")
async def sourcing_backfill_images(request: Request, _: User = Depends(require_admin)):
    """See the collaboration README for environment and data scope."""
    from listing.services import ai_product_pool

    try:
        body = await request.json()
    except Exception:
        body = {}
    limit = body.get("limit")
    try:
        limit = int(limit) if limit is not None else 300
    except Exception:
        limit = 300
    try:
        res = ai_product_pool.backfill_missing_images(get_db_engine(), limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"回填失败: {exc}") from exc
    return {"ok": True, **res}


@router.get("/sourcing/combo-products", response_model=ComboProductResponse)
def sourcing_combo_products(
    persona: str = Query("", description="按场景/人物画像过滤"),
    search: str = Query("", description="标题/SKU/组合名 模糊匹配"),
    sort: str = Query("seq", description="排序: lift=提升分 / cost=货值 / price=建议售价 / seq=序号"),
    page: int = Query(1, ge=1),
    page_size: int = Query(60, ge=1, le=200, alias="pageSize"),
    current_user: User = Depends(_sourcing_dep),
):
    """组合产品库(全场景 2 件装)读取 —— combo_products 表(运营 Excel 导入)。

    数据由 `python -m listing.services.combo_products import` 从
    `PH产品组合清单_全场景2件装_英文标题售价_带图.xlsx` 解析入库,图片落
    public/combo-img 经 /listing-app/combo-img/* 展示。本端点只读。
    lift_score 由 combo_products.backfill_lift 回填(√(A×B 30天销量),领星销量更新后可重跑)。
    """
    from listing.services import combo_products

    engine = get_db_engine()
    resp = combo_products.query_combos(
        engine, persona=persona, search=search, sort=sort, page=page, page_size=page_size
    )
    return _annotate_selection_response(engine, resp, current_user)


@router.get("/sourcing/online-local-combos", response_model=ComboProductResponse)
def sourcing_online_local_combos(
    search: str = Query("", description="线上标题/ASIN/本地SKU 模糊匹配"),
    page: int = Query(1, ge=1),
    page_size: int = Query(60, ge=1, le=200, alias="pageSize"),
    current_user: User = Depends(_sourcing_dep),
):
    """See the collaboration README for environment and data scope."""
    from listing.services import combo_products

    engine = get_db_engine()
    resp = combo_products.query_online_local_combos(
        engine, page=page, page_size=page_size, search=search
    )
    return _annotate_selection_response(engine, resp, current_user)


@router.get("/sourcing/online-online-combos", response_model=ComboProductResponse)
def sourcing_online_online_combos(
    search: str = Query("", description="线上标题/ASIN/方向词 模糊匹配"),
    page: int = Query(1, ge=1),
    page_size: int = Query(60, ge=1, le=200, alias="pageSize"),
    current_user: User = Depends(_sourcing_dep),
):
    """See the collaboration README for environment and data scope."""
    from listing.services import combo_products

    engine = get_db_engine()
    resp = combo_products.query_online_online_combos(
        engine, page=page, page_size=page_size, search=search
    )
    return _annotate_selection_response(engine, resp, current_user)


@router.get("/sourcing/claims")
def sourcing_list_claims(current_user: User = Depends(_sourcing_dep)):
    """认领总览:admin 看全部运营的认领,普通运营看自己认领的品。"""
    from listing.services import ai_selection_claims as claims

    admin = is_admin(current_user)
    return {
        "ok": True,
        "viewer": {"uid": current_user.id, "name": current_user.full_name, "isAdmin": admin},
        "claims": claims.list_claims(get_db_engine(), uid=current_user.id, is_admin=admin),
    }


@router.get("/sourcing/claim-status")
def sourcing_claim_status(
    keys: str = Query("", description="逗号分隔的 item_key 批量查认领态"),
    current_user: User = Depends(_sourcing_dep),
):
    """批量查一组选品的认领态(给不走列表端点的视图,如 ABA/weekly)。"""
    from listing.services import ai_selection_claims as claims

    admin = is_admin(current_user)
    key_list = [k.strip() for k in (keys or "").split(",") if k.strip()]
    return {
        "ok": True,
        "viewer": {"uid": current_user.id, "name": current_user.full_name, "isAdmin": admin},
        "status": claims.claim_status(
            get_db_engine(), key_list, viewer_uid=current_user.id, viewer_is_admin=admin
        ),
    }


@router.post("/sourcing/claims")
async def sourcing_claim(request: Request, current_user: User = Depends(_sourcing_dep)):
    """认领一条选品。已被他人认领 → 409(前端提示由谁认领并从列表隐藏)。"""
    from listing.services import ai_selection_claims as claims
    from listing.services import op_log

    body = await request.json()
    item_key = str(body.get("itemKey") or "").strip()
    if not item_key:
        raise HTTPException(400, "缺少 itemKey")
    engine = get_db_engine()
    
    if not claims.key_refers_to_real_product(engine, item_key):
        raise HTTPException(400, "选品不存在或已下架,无法认领")
    res = claims.claim(
        engine,
        item_key=item_key,
        item_type=str(body.get("itemType") or ("pool" if item_key.startswith("pool:") else "combo")),
        source=str(body.get("source") or ""),
        title=(str(body.get("title") or "") or None),
        detail=body.get("detail"),
        uid=current_user.id,
        name=current_user.full_name,
    )
    if not res.get("ok"):
        raise HTTPException(409, f"该选品已被「{res.get('conflictName') or '其他运营'}」认领")
    op_log.log_event(
        engine, event_type="AI_SELECT_CLAIM", actor=current_user.full_name,
        actor_uid=current_user.id, title=(str(body.get("title") or item_key))[:255],
        detail={"itemKey": item_key, "source": body.get("source")},
    )
    return res


@router.delete("/sourcing/claims")
async def sourcing_release_claim(request: Request, current_user: User = Depends(_sourcing_dep)):
    """释放认领:认领人本人或 admin 可释放。"""
    from listing.services import ai_selection_claims as claims
    from listing.services import op_log

    body = await request.json()
    item_key = str(body.get("itemKey") or "").strip()
    if not item_key:
        raise HTTPException(400, "缺少 itemKey")
    engine = get_db_engine()
    admin = is_admin(current_user)
    res = claims.release(engine, item_key=item_key, uid=current_user.id, is_admin=admin)
    if not res.get("ok"):
        raise HTTPException(403, res.get("reason") or "无权释放")
    op_log.log_event(
        engine, event_type="AI_SELECT_RELEASE", actor=current_user.full_name,
        actor_uid=current_user.id, title=item_key[:255], detail={"itemKey": item_key},
    )
    return res


@router.post("/sourcing/discards")
async def sourcing_discard(request: Request, current_user: User = Depends(_sourcing_dep)):
    """弃用一条选品(全局淘汰,必填理由)。已被他人认领 → 403。弃用后对所有人隐藏、
    永久不进今日推荐轮换;理由喂给否决学习,admin 可在弃用总览查看/恢复。"""
    from listing.services import ai_selection_claims as claims
    from listing.services import op_log

    body = await request.json()
    item_key = str(body.get("itemKey") or "").strip()
    reason = str(body.get("reason") or "").strip()
    if not item_key:
        raise HTTPException(400, "缺少 itemKey")
    if not reason:
        raise HTTPException(400, "请填写弃用理由")
    engine = get_db_engine()
    
    if not claims.key_refers_to_real_product(engine, item_key):
        raise HTTPException(400, "选品不存在或已下架,无法弃用")
    res = claims.discard(
        engine,
        item_key=item_key,
        item_type=str(body.get("itemType") or ("pool" if item_key.startswith("pool:") else "combo")),
        source=str(body.get("source") or ""),
        title=(str(body.get("title") or "") or None),
        detail=body.get("detail"),
        reason=reason,
        uid=current_user.id,
        name=current_user.full_name,
        is_admin=is_admin(current_user),
    )
    if not res.get("ok"):
        raise HTTPException(403, res.get("reason") or "无法弃用")
    op_log.log_event(
        engine, event_type="AI_SELECT_DISCARD", actor=current_user.full_name,
        actor_uid=current_user.id, title=(str(body.get("title") or item_key))[:255],
        detail={"itemKey": item_key, "source": body.get("source"), "reason": reason[:250]},
    )
    return res


@router.delete("/sourcing/discards")
async def sourcing_restore_discard(request: Request, current_user: User = Depends(_sourcing_dep)):
    """恢复弃用:弃用人本人或 admin 可恢复(误弃撤回)。"""
    from listing.services import ai_selection_claims as claims
    from listing.services import op_log

    body = await request.json()
    item_key = str(body.get("itemKey") or "").strip()
    if not item_key:
        raise HTTPException(400, "缺少 itemKey")
    engine = get_db_engine()
    res = claims.restore(engine, item_key=item_key, uid=current_user.id, is_admin=is_admin(current_user))
    if not res.get("ok"):
        raise HTTPException(403, res.get("reason") or "无权恢复")
    op_log.log_event(
        engine, event_type="AI_SELECT_RESTORE", actor=current_user.full_name,
        actor_uid=current_user.id, title=item_key[:255], detail={"itemKey": item_key},
    )
    return res


@router.get("/sourcing/discards")
def sourcing_list_discards(current_user: User = Depends(_sourcing_dep)):
    """弃用总览:admin 看全部运营的弃用(含理由),普通运营看自己弃用的品。"""
    from listing.services import ai_selection_claims as claims

    admin = is_admin(current_user)
    return {
        "ok": True,
        "viewer": {"uid": current_user.id, "name": current_user.full_name, "isAdmin": admin},
        "discards": claims.list_discards(get_db_engine(), uid=current_user.id, is_admin=admin),
    }


@router.get("/sourcing/daily-picks")
def sourcing_daily_picks(
    kind: str = Query("single", description="single/combo"),
    date: str = Query("", description="YYYY-MM-DD;空=最近一天"),
    current_user: User = Depends(_sourcing_dep),
):
    """今日推荐(每天不重样):读某天(默认最近一天)的单品/组合列表。
    复用认领标注:隐藏已弃用、非 admin 隐藏他人认领。"""
    from datetime import date as _date
    from listing.services import ai_daily_radar

    engine = get_db_engine()
    d = None
    ds = (date or "").strip()
    if ds:
        try:
            d = _date.fromisoformat(ds)
        except ValueError:
            raise HTTPException(400, "date 格式应为 YYYY-MM-DD")
    resp = ai_daily_radar.query_daily_picks(engine, kind=kind, pick_date=d)
    return _annotate_selection_response(engine, resp, current_user)


@router.get("/sourcing/daily-summary")
def sourcing_daily_summary(current_user: User = Depends(_sourcing_dep)):
    """今日推荐概览:日期 + 单品/组合数量(前端头部显示)。"""
    from listing.services import ai_daily_radar

    return ai_daily_radar.daily_summary(get_db_engine())


@router.post("/sourcing/daily-picks/generate")
async def sourcing_generate_daily_picks(request: Request, current_user: User = Depends(require_admin)):
    """管理员手动生成/重生成今日推荐(force 覆盖当天)。"""
    from listing.services import ai_daily_radar

    try:
        body = await request.json()
    except Exception:
        body = {}

    def _opt_int(name: str, default: int) -> int:
        try:
            v = int(body.get(name))
            return v if v > 0 else default
        except (TypeError, ValueError):
            return default

    engine = get_db_engine()
    res = ai_daily_radar.generate_daily_picks(
        engine,
        single_target=_opt_int("singleTarget", ai_daily_radar.DEFAULT_SINGLE_TARGET),
        combo_target=_opt_int("comboTarget", ai_daily_radar.DEFAULT_COMBO_TARGET),
        window_days=_opt_int("windowDays", ai_daily_radar.DEFAULT_WINDOW_DAYS),
        marketplace=str(body.get("marketplace") or "UK"),
        force=True,
    )
    return res


@router.get("/sourcing/spike-radar")
def sourcing_spike_radar(_: User = Depends(_sourcing_dep)):
    """爆款突刺雷达最新一期(自有销量突刺 + MiniMax 因子推演),给「爆款信号」卡。"""
    from listing.services import sales_spike_radar

    return sales_spike_radar.query_latest(get_db_engine())


@router.post("/artwork-autofill/run")
async def artwork_autofill_run(request: Request, _: User = Depends(require_admin)):
    """See the collaboration README for environment and data scope."""
    from listing.services import artwork_autofill as afl

    body = {}
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 空 body 就走默认
        pass
    dry_run = bool(body.get("dryRun", True))
    limit = int(body.get("limit") or 30)
    shops = body.get("shops") or None
    return await run_in_threadpool(
        lambda: afl.run(get_db_engine(), dry_run=dry_run, limit=limit, shops=shops))


@router.post("/sourcing/spike-radar/run")
def sourcing_spike_radar_run(_: User = Depends(require_admin)):
    """管理员手动跑一期爆款突刺雷达(检测+推演+落库,同日重跑覆盖)。"""
    from listing.services import sales_spike_radar

    return sales_spike_radar.run_spike_radar_job(get_db_engine())


@router.post("/sourcing/spike-expand")
async def sourcing_spike_expand(request: Request, current_user: User = Depends(_sourcing_dep)):
    """运营点因子「扩挖入池」:RapidAPI 按关键词抓竞品 upsert 进选品池(花额度,手动触发)。"""
    from listing.services import sales_spike_radar

    body = await request.json()
    keywords = body.get("keywords") or []
    if not isinstance(keywords, list) or not keywords:
        raise HTTPException(400, "keywords 必填(list,最多 6 个)")
    try:
        return await run_in_threadpool(
            sales_spike_radar.expand_factor,
            get_db_engine(),
            keywords=keywords,
            factor=str(body.get("factor") or ""),
            per_keyword=max(1, min(int(body.get("perKeyword") or 8), 20)),
            operator=(current_user.full_name or current_user.username or "").strip(),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/sourcing/weekly-runs/run")
async def sourcing_weekly_run_now(request: Request, _: User = Depends(require_admin)):
    """See the collaboration README for environment and data scope."""
    from listing.services import ai_sourcing_weekly

    try:
        body = await request.json()
    except Exception:
        body = {}

    def _bounded_int(name: str, default: int, low: int, high: int) -> int:
        try:
            value = int(body.get(name) or default)
        except (TypeError, ValueError):
            value = default
        return max(low, min(value, high))

    country = str(body.get("country") or "GB").strip().upper()
    if country not in ("GB", "UK"):
        raise HTTPException(400, "当前每周 AI 选品仅支持英国站 GB")
    config = ai_sourcing_weekly.SourcingConfig(
        country="GB",
        source_keyword_limit=_bounded_int("sourceKeywordLimit", 5000, 1, 10000),
        keyword_limit=_bounded_int("keywordLimit", 1000, 1, 2000),
        amazon_product_limit=_bounded_int("amazonProductLimit", 500, 1, 500),
        supplier_limit=_bounded_int("supplierLimit", 5, 1, 5),
        detail_limit=_bounded_int("detailLimit", 5, 0, 5),
        target_product_count=_bounded_int("targetProductCount", 500, 1, 500),
        opportunity_terms_limit=_bounded_int("opportunityTermsLimit", 300, 0, 500),
        supplier_lookup_product_limit=_bounded_int("supplierLookupProductLimit", 500, 0, 500),
        min_margin_pct=20.0,
        max_rank_position=_bounded_int("maxRankPosition", 2000, 1, 5000),
    )
    try:
        summary = await run_in_threadpool(
            ai_sourcing_weekly.run_weekly_sourcing_job,
            get_db_engine(),
            config,
        )
    except Exception as exc:
        raise HTTPException(502, f"AI选品每周扫描失败: {exc}")
    
    try:
        sourcing_weekly_runs._endpoint_cache.invalidate()
    except Exception:
        pass
    return summary








_ABA_UK_ONLY_NOTE = "ABA 关键词数据目前只有英国站(UK),其它站点暂无"


@router.get("/sourcing/aba-weeks")
def sourcing_aba_weeks(
    country: str = Query("GB", description="页面站点码(目前仅 GB/UK 有数据)"),
    _: User = Depends(_sourcing_dep),
):
    """ABA 可用周列表 + 最新周(供前端周选择器,默认取最新周)。"""
    from listing.services import aba_keywords as aba
    c = aba.normalize_country(country)
    if not c:
        return {"ok": True, "supported": False, "country": country.upper(),
                "latest": None, "weeks": [], "note": _ABA_UK_ONLY_NOTE}
    return {"ok": True, "supported": True, "country": c,
            "latest": aba.latest_week(c), "weeks": aba.list_weeks(c)}


@router.get("/sourcing/aba-terms")
def sourcing_aba_terms(
    country: str = Query("GB"),
    week: Optional[str] = Query(None, description="data_end_time(ISO),留空=最新周"),
    q: Optional[str] = Query(None, description="类目子串搜索(留空=按搜索频次排名浏览)"),
    limit: int = Query(100, ge=1, le=200),
    onlyConverting: bool = Query(False, description="仅看有转化(过滤品牌/影视/导航噪声)"),
    _: User = Depends(_sourcing_dep),
):
    """某周 ABA 搜索词(按搜索频次排名升序);可类目子串搜 / 仅看有转化。"""
    from listing.services import aba_keywords as aba
    if not aba.normalize_country(country):
        return {"ok": True, "supported": False, "country": country.upper(),
                "week": None, "terms": [], "note": _ABA_UK_ONLY_NOTE}
    try:
        res = aba.top_terms(country=country, week=week, q=q,
                            limit=limit, only_converting=onlyConverting)
    except Exception as e:
        raise HTTPException(504, f"ABA 查询超时或失败: {e}")
    return {"ok": True, "supported": True, **res}


@router.post("/sourcing/aba-enrich")
async def sourcing_aba_enrich(request: Request, _: User = Depends(_sourcing_dep)):
    """校验一批方向词在 ABA 里的表现(最佳排名/点击占比/转化占比/出现周数)。"""
    body = await request.json()
    terms = body.get("terms") or []
    country = str(body.get("country") or "GB")
    from listing.services import aba_keywords as aba
    if not aba.normalize_country(country):
        return {"ok": True, "supported": False, "matched": {}, "note": _ABA_UK_ONLY_NOTE}
    try:
        res = aba.enrich(terms, country=country)
    except Exception as e:
        raise HTTPException(504, f"ABA 校验超时或失败: {e}")
    return {"ok": True, "supported": True, **res}



@router.get("/orphan-reconcile/candidates")
def orphan_reconcile_candidates(_: User = Depends(require_admin)):
    """只读预览:当前会被对账清理的孤儿候选(领星已删、未开工未做文案),不动库。"""
    from listing.services import orphan_reconcile as orc
    return orc.reconcile_orphans(get_db_engine(), dry_run=True)


@router.post("/orphan-reconcile/run")
async def orphan_reconcile_run(request: Request, _: User = Depends(require_admin)):
    """跑一轮对账。默认 dryRun=true(只预览)。dryRun=false 才真归档+删(可从归档恢复)。
    双安全闸(productList floor / max_per_run)命中会中止返回 aborted。"""
    body = {}
    try:
        body = await request.json()
    except Exception:
        body = {}
    dry_run = bool(body.get("dryRun", True))
    from listing.services import orphan_reconcile as orc
    return orc.reconcile_orphans(get_db_engine(), dry_run=dry_run)


@router.get("/orphan-reconcile/archived")
def orphan_reconcile_archived(limit: int = 100, includeRestored: bool = False,
                              _: User = Depends(require_admin)):
    """列出已归档(软删)的孤儿,供核对/恢复。"""
    from listing.services import orphan_reconcile as orc
    return {"items": orc.list_archived(get_db_engine(), limit=limit, include_restored=includeRestored)}


@router.post("/orphan-reconcile/restore")
async def orphan_reconcile_restore(request: Request, _: User = Depends(require_admin)):
    """从归档一键恢复一个误删的 SKU(把 6 表的行回插)。"""
    body = await request.json()
    sku = str((body.get("sku") or "")).strip()
    if not sku:
        raise HTTPException(400, "sku 不能为空")
    from listing.services import orphan_reconcile as orc
    return orc.restore_orphan(get_db_engine(), sku)



@router.get("/trademark-blocklist")
def trademark_blocklist_get(_: User = Depends(_menu_dep)):
    """前端 lint 拉完整黑名单(静态种子 + 表里动态补充)。任何有 listing 菜单权限的用户可读。"""
    from listing.services import trademark_blocklist as tb
    return {"words": tb.all_words(get_db_engine())}


@router.post("/trademark-blocklist")
async def trademark_blocklist_add(request: Request, current_user: User = Depends(require_admin)):
    """admin 补一个被投诉的第三方商标,全公司工作台提交前 lint 立即拦。"""
    body = await request.json()
    word = str((body.get("word") or "")).strip()
    if not word:
        raise HTTPException(400, "word 不能为空")
    from listing.services import trademark_blocklist as tb
    return await run_in_threadpool(
        tb.add_word, get_db_engine(), word,
        note=body.get("note"), added_by=getattr(current_user, "full_name", None))


@router.post("/trademark-blocklist/remove")
async def trademark_blocklist_remove(request: Request, _: User = Depends(require_admin)):
    """撤掉误报词(兼通用义被误伤时)。"""
    body = await request.json()
    word = str((body.get("word") or "")).strip()
    if not word:
        raise HTTPException(400, "word 不能为空")
    from listing.services import trademark_blocklist as tb
    return await run_in_threadpool(tb.remove_word, get_db_engine(), word)


@router.post("/trademark-scan")
async def trademark_scan(request: Request, _: User = Depends(_menu_dep_eager)):
    """扫一批 SKU 的现有文案(标题/五点/描述/Search Terms/品名),返回命中第三方商标的
    {sku: [{word, field}]}。运营产品看板用来给带商标的品打红标,提前改、免账户健康受损。"""
    body = await request.json()
    raw = body.get("skus") or []
    if not isinstance(raw, list):
        raise HTTPException(400, "skus 必须是数组")
    skus = [str(s).strip() for s in raw if str(s).strip()][:500]
    from listing.services import trademark_blocklist as tb
    from resilience import guard, BulkheadFull, CircuitOpen
    
    
    
    
    try:
        with guard("trademark_scan", bulkhead_limit=4, cb_threshold=5, cb_reset=20.0):
            flags = await run_in_threadpool(tb.scan_product_copy, get_db_engine(), skus)
    except (BulkheadFull, CircuitOpen) as exc:
        print(f"[trademark-scan] 降级(过载/熔断):{exc}")
        return {"flags": {}, "flaggedCount": 0, "degraded": True}

    
    
    
    
    
    copy_issues = {}
    try:
        from config import config as _cfg
        if ((_cfg.get("listing") or {}).get("copy_audit_badge") or {}).get("enabled", False):
            from listing.services import copy_audit as _ca
            with guard("trademark_scan", bulkhead_limit=4, cb_threshold=5, cb_reset=20.0):
                copy_issues = await run_in_threadpool(_ca.scan_skus, get_db_engine(), skus)
    except (BulkheadFull, CircuitOpen) as exc:
        print(f"[copy-audit] 降级(过载/熔断):{exc}")
    except Exception as exc:                                      # noqa: BLE001
        print(f"[copy-audit] 跳过:{type(exc).__name__}: {exc}")

    
    
    
    
    
    image_flags = {}
    try:
        from config import config as _cfg
        if ((_cfg.get("listing") or {}).get("image_ip_guard") or {}).get("enabled", True):
            from listing.services import image_ip_scan as _iis
            with guard("trademark_scan", bulkhead_limit=4, cb_threshold=5, cb_reset=20.0):
                image_flags = await run_in_threadpool(_iis.flags_for_skus, get_db_engine(), skus)
    except (BulkheadFull, CircuitOpen) as exc:
        print(f"[image-ip] 降级(过载/熔断):{exc}")
    except Exception as exc:                                      # noqa: BLE001
        print(f"[image-ip] 跳过:{type(exc).__name__}: {exc}")

    return {"flags": flags, "flaggedCount": len(flags),
            "copyIssues": copy_issues, "copyIssueCount": len(copy_issues),
            "imageFlags": image_flags, "imageFlaggedCount": len(image_flags)}


@router.post("/resync-purchase")
async def resync_purchase(request: Request, _: User = Depends(_menu_dep)):
    """以领星为准,把系统的【全部权威字段】对齐领星(品名/品牌/类目/尺寸/毛重/状态/开发人/采购员/
    主图/供应商/采购价/sku_list 等,不只采购)——运营改完领星点一下即可,不用等 12h 定时同步
    (治「重传领星后系统不变」的水位漏同步)。触发:采购或品名与领星不一致即命中,命中刷全部权威字段。
    body {skus?:[...], dryRun?:bool}:skus 给定只对齐这几个;不给对齐所有与领星不一致的。"""
    body = {}
    try:
        body = await request.json()
    except Exception:
        body = {}
    skus = body.get("skus")
    if skus is not None and not isinstance(skus, list):
        raise HTTPException(400, "skus 必须是数组")
    dry = bool(body.get("dryRun"))
    from listing.services.lingxing_master_sync import resync_all_from_lingxing
    return resync_all_from_lingxing(get_db_engine(), skus=skus or None, dry_run=dry)






@router.get("/artwork-dispatch-roster")
def get_artwork_dispatch_roster(
    current_user: User = Depends(_artwork_dep),
):
    """代理派单名单。只有 admin / 负责人能看设置页;其他人只拿到「当前是否有人代班」。

    ★ 过期条目也返回:谁在什么时候代过班是审计信息,不该因为过期就看不见。
    """
    from listing.services import dispatch_roster as roster
    engine = get_db_engine()
    if not _has_artwork_manager_scope(current_user):
        
        return {"canManage": False, "activeNames": roster.active_deputies(engine),
                "items": []}
    return {
        "canManage": True,
        "activeNames": roster.active_deputies(engine),
        "items": roster.list_roster(engine),
        "leader": _ARTWORK_LEADER_NAME,
    }


@router.post("/artwork-dispatch-roster")
def post_artwork_dispatch_roster(
    body: ArtworkDispatchRosterIn,
    current_user: User = Depends(_artwork_dep),
):
    """加一条代理(加法 → 只允许 admin / 负责人设,且必须带生效期)。

    ★ 这是用来替代「临时给人 admin」那个兜底的:全站权限、无生效期、无留痕。
      所以这里三样都要有 —— 权限只到派单、必须有起止、记谁设的。

    ⚠️ 前置:代理人还得持有 listing / listing_artwork 菜单权限,否则 _artwork_dep
      在读名单之前就 403。设置成功后请顺手确认对方菜单已授权。
    """
    if not _has_artwork_manager_scope(current_user):
        raise HTTPException(403, "只有管理员或美工负责人可以设置派单代理")
    from listing.services import dispatch_roster as roster
    try:
        res = roster.add_deputy(
            get_db_engine(),
            name=body.name,
            from_dt=body.fromDt,
            to_dt=body.toDt,
            set_by=(current_user.full_name or current_user.username or "").strip(),
            note=body.note or "",
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    res["menuHint"] = "请确认该同事已被授予「listing」或「美工工作台」菜单权限,否则进不来"
    return res


@router.post("/artwork-dispatch-roster/revoke")
def post_artwork_dispatch_roster_revoke(
    body: ArtworkDispatchRosterRevokeIn,
    current_user: User = Depends(_artwork_dep),
):
    """撤销一条代理(不物理删除 —— 代过班是审计信息)。"""
    if not _has_artwork_manager_scope(current_user):
        raise HTTPException(403, "只有管理员或美工负责人可以撤销派单代理")
    from listing.services import dispatch_roster as roster
    return roster.revoke(get_db_engine(), roster_id=body.id,
                         by=(current_user.full_name or "").strip())
