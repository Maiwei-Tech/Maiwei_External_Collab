import os
import yaml
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, text
from typing import Optional, List, Dict, Any
from pydantic import BaseModel

from config import config
from database import init_db
from auth.router import router as auth_router
from auth.users import router as users_router
from auth.role_groups import router as role_groups_router
from auth.roles import router as roles_router
from auth.department import router as department_router
from auth.models import User
from auth.dependencies import get_current_active_user, require_admin
from auth.utils import is_admin
from pure_admin_router import router as pure_admin_router
from portal.router import router as portal_router
from messages.router import router as messages_router
from warehouse_bi_router import router as warehouse_bi_router
from todo.router import router as todo_router
from todo.dispatch_router import router as todo_dispatch_router
from todo.integration_router import router as todo_integration_router
from digital_work.router import router as digital_work_router
from supply_chain.router import router as supply_chain_router
from procurement_clearance.router import router as procurement_clearance_router
from warehouse_fees.router import router as warehouse_fees_router
from purchase_negotiation.router import router as purchase_negotiation_router
from supplier_catalog.router import router as supplier_catalog_router
from ops_opening.router import router as ops_opening_router
from stores.router import router as stores_router, user_router as stores_user_router
from store_lifecycle.router import router as store_lifecycle_router
from shipping_board.router import router as shipping_board_router
from restock_board.router import router as restock_board_router
from restock_board.weekly_focus_api import router as weekly_focus_router
from restock_board.incidents_router import router as incidents_router
from restock_board.purchase_action_router import router as purchase_action_router
from market_cycle.router import router as market_cycle_router
from ops_ai.router import router as ops_ai_router
from purchase_warehouse.router import router as purchase_warehouse_router



from purchase_warehouse.router import upload_router as purchase_warehouse_upload_router

from purchase_warehouse.exception_center.router import router as warehouse_exception_router
from purchase_warehouse.exception_center.router import public_router as exception_public_router
from purchase_warehouse.receiving.router import router as warehouse_receiving_router
from purchase_warehouse.receiving.procurement_router import router as warehouse_purchase_link_router
from purchase_warehouse.qc.router import router as warehouse_qc_router


from purchase_warehouse.qc.router import read_router as warehouse_qc_read_router
from purchase_warehouse.qc.router import trace_router as warehouse_trace_router
from purchase_warehouse.qc.router import review_router as warehouse_qc_review_router
from purchase_warehouse.assembly.router import (
    issue_router as warehouse_assembly_issue_router,
    public_router as warehouse_assembly_public_router,
)
from purchase_warehouse.inbound.router import router as warehouse_inbound_router
from purchase_warehouse.outbound.router import router as warehouse_outbound_router
from purchase_warehouse.locations.router import router as warehouse_locations_router
from purchase_warehouse.urgency.router import router as warehouse_urgency_router
from purchase_warehouse.pack_grades.router import router as warehouse_pack_grades_router
from purchase_warehouse.bi.router import router as pw_bi_router
from amz_inventory.router import router as amz_inventory_router
from mwkj2_api.inventory_router import router as mwkj2_api_inventory_router
from restock_board.supply_trial_router import router as supply_trial_router
from restock_board.supply_router import router as supply_tracking_router
from restock_chain.router import router as restock_chain_router
from mwkj2_api.index_bi_router import router as mwkj2_api_index_bi_router
from mwkj2_api.merchandising_router import router as mwkj2_api_merchandising_router
from new_product_shipping.router import router as new_product_shipping_router
from store_improvement.router import router as store_improvement_router
from new_product_shipping.restock_router import router as restock_shipping_router
from new_product_shipping.records_router import router as shipping_records_router
from shipping_approval.router import router as shipping_approval_router
from shipping_approval.admin import router as shipping_approval_admin_router
from mwkj2_api.person_router import router as mwkj2_api_person_router
from monthly_targets.router import router as monthly_targets_router
from mwkj2_api.ads_overview_router import router as mwkj2_api_ads_overview_router
from mwkj2_api.scheduler_router import router as mwkj2_api_scheduler_router
from mwkj2_api.product_diagnostic_router import router as mwkj2_api_product_diagnostic_router
from mwkj2_api.ops_feedback_report_router import router as mwkj2_api_ops_feedback_report_router
from mwkj2_api.selection_review_router import router as mwkj2_api_selection_review_router
from mwkj2_tasks.router import router as mwkj2_tasks_router
from amz_scheduler_panel.router import router as amz_scheduler_panel_router
from amz_ads_overview.router import router as amz_ads_overview_router
from amz_bi.router import router as amz_bi_router
from amz_merchandising.router import router as amz_merchandising_router
from amz_person.router import router as amz_person_router
from exam.router import router as exam_router
from exam.admin_router import router as exam_admin_router
from exam.employee_router import router as exam_employee_router
from exam.team_router import router as exam_team_router
from disc.router import router as disc_router
from disc.admin_router import router as disc_admin_router
from mbti.router import router as mbti_router
from mbti.employee_router import router as mbti_employee_router
from mbti.team_router import router as mbti_team_router
from mbti.admin_router import router as mbti_admin_router
from employee_accounts.router import router as employee_accounts_router
from prompt_gen.router import router as prompt_gen_router
from brand_generator.router import router as brand_generator_router
from admin_overview.router import router as admin_overview_router
from feishu.router import router as feishu_router
from listing.router import router as listing_router
from listing.op_log_router import router as op_log_router
from product_lifecycle.router import router as product_lifecycle_router
from logistics_analysis.router import router as logistics_analysis_router
from listing.bulk_router import router as listing_bulk_router
from listing.copy_gen_router import router as listing_copy_gen_router
from listing.copy_workbench_router import router as listing_copy_workbench_router
from listing.supplier_fact_router import router as listing_supplier_fact_router
from fba_inbound.router import router as fba_inbound_router
from fba_invoice.router import router as fba_invoice_router
from fba_automation.router import router as fba_automation_router
from fba_automation.errors import AutomationLocked
from shipping.router import router as shipping_router
from weekly_forecast.router import router as weekly_forecast_router
from approval.router import router as approval_router
from product_ops.router import router as product_ops_router
from scheduler_admin.router import router as scheduler_admin_router
from usage_analytics.router import router as usage_analytics_router
from data_freshness.router import router as data_freshness_router
from ops_ledger.router import router as ops_ledger_router
from suggestions.router import router as suggestions_router
from documents.router import router as documents_router
from company_calendar.router import router as company_calendar_router
from badminton.router import router as badminton_router
from clearance_bi.router import router as clearance_bi_router
from amz_daily_sheet.router import router as amz_daily_sheet_router
from amz_returns.router import router as amz_returns_router
from attendance_bi.router import router as attendance_bi_router
from warehouse_payroll.router import router as warehouse_payroll_router
from warehouse_storage_fees.router import router as warehouse_storage_fees_router
from product_ops_bi.router import router as product_ops_bi_router
from company_insights.router import router as company_insights_router
from yingdao.router import router as yingdao_router
from stock_check.router import router as stock_check_router
from logistics_query.router import router as logistics_query_router
from fba_tax_upload.router import router as fba_tax_upload_router
from fba_precheck.router import router as fba_precheck_router
from impersonate.router import router as impersonate_router
from log_viewer.router import router as logs_router
from image_search.router import router as image_search_router
from log_viewer.middleware import RequestLogMiddleware
from log_viewer.setup import setup_logging
from model_registry import register_portal_models

register_portal_models()





_no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
if ".feishu.cn" not in _no_proxy:
    _no_proxy = f"{_no_proxy},.feishu.cn" if _no_proxy else ".feishu.cn"
    os.environ["NO_PROXY"] = _no_proxy
    os.environ["no_proxy"] = _no_proxy

CONFIG_PATH = Path(__file__).parent / "config.yaml"

from db_url import build_main_db_url

db_config = config['database']
DATABASE_URL = build_main_db_url(db_config, charset=False)

try:
    init_db(DATABASE_URL)
    print("数据库连接成功")
except Exception as e:
    print(f"Database connection failed: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        from prompt_gen.jobs import schedule_prompt_gen_supervisor, schedule_prompt_gen_worker

        schedule_prompt_gen_supervisor()
        schedule_prompt_gen_worker()
    except Exception as exc:
        print(f"prompt_gen worker 启动失败: {exc}")

    
    
    from scheduler import should_register_scheduler_in_web_process

    if should_register_scheduler_in_web_process():
        
        
        
        
        _role = os.environ.get("PORTAL_PROCESS_ROLE", "").strip() or "default"
        print(f"[scheduler] ⚠ 单进程/合并模式(role={_role}):本 web 进程内注册定时任务。"
              f"生产请用 deploy/ 蓝绿或 start-prod.ps1(web=role=web + 独立 scheduler_service),"
              f"避免 web 与定时任务互相拖累(见 2026-07-23 卡死 RCA)。")
        try:
            from scheduler import init_scheduler, register_application_jobs

            init_scheduler()
            register_application_jobs()
        except Exception as exc:
            print(f"scheduler 启动失败(忽略,定时任务不可用但 API 仍工作): {exc}")
    else:
        print("[scheduler] production web worker: dedicated scheduler process handles jobs; skip")

    try:
        yield
    finally:
        try:
            from scheduler import shutdown_scheduler

            shutdown_scheduler()
        except Exception as exc:
            print(f"scheduler 停止失败(忽略): {exc}")




setup_logging()



from log_viewer.slow_query import init_slow_query_logging
init_slow_query_logging()

app = FastAPI(title="Portal API", lifespan=lifespan)


@app.exception_handler(AutomationLocked)
async def fba_automation_locked_handler(request, error):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=409, content={"detail": str(error)})


import db_overload
db_overload.install(app)



from config import config as _app_cfg
_cors_origins: List[str] = (_app_cfg.get("cors") or {}).get("allowed_origins") or []

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "Accept"],
    expose_headers=["X-New-Access-Token"],
)


from selective_gzip import SelectiveGZipMiddleware
app.add_middleware(SelectiveGZipMiddleware, minimum_size=1024)










class SlidingRefreshMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        
        auth_header = ""
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                auth_header = value.decode("latin-1")
                break

        new_token: Optional[str] = None
        if auth_header.lower().startswith("bearer "):
            from auth.utils import decode_access_token, create_access_token
            from datetime import datetime
            token = auth_header[7:].strip()
            payload = decode_access_token(token)
            
            if payload and not payload.get("imp"):
                exp = payload.get("exp")
                if exp:
                    remaining = int(exp) - int(datetime.utcnow().timestamp())
                    
                    if 0 < remaining < 86400:
                        clean = {k: v for k, v in payload.items() if k != "exp"}
                        new_token = create_access_token(clean)

        if new_token is None:
            
            await self.app(scope, receive, send)
            return

        
        
        new_token_bytes = new_token.encode("latin-1")

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-new-access-token", new_token_bytes))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)


class ImpersonationGuardMiddleware:
    """视角(impersonation)期间:拦截改密等账号安全写操作 + 每个写请求按 actor 记审计。

    纯 ASGI(同 SlidingRefreshMiddleware,避免 BaseHTTPMiddleware 破坏流式响应)。
    """
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET")
        path = scope.get("path", "") or ""
        
        if method in ("POST", "PUT", "PATCH", "DELETE") and not path.startswith("/api/impersonate/"):
            auth_header = ""
            for name, value in scope.get("headers", []):
                if name == b"authorization":
                    auth_header = value.decode("latin-1")
                    break
            if auth_header.lower().startswith("bearer "):
                from auth.utils import decode_access_token
                payload = decode_access_token(auth_header[7:].strip())
                if payload and payload.get("imp"):
                    low = path.lower()
                    
                    if ("change-password" in low or "reset-password" in low
                            or low.endswith("/password")):
                        await self._reject(send, "视角模式下禁止修改密码等账号安全设置")
                        return
                    
                    self._audit_write(payload, method, path, scope)

        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(send, msg: str):
        import json
        body = json.dumps({"detail": msg}, ensure_ascii=False).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": 403,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("latin-1")),
            ],
        })
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    def _audit_write(payload, method, path, scope):
        try:
            from database import SessionLocal
            from impersonate.models import ImpersonationAudit
            act = payload.get("act") or {}
            ip = None
            for name, value in scope.get("headers", []):
                if name == b"x-forwarded-for":
                    ip = value.decode("latin-1").split(",")[0].strip()
                    break
            if not ip:
                client = scope.get("client")
                ip = client[0] if client else None
            s = SessionLocal()
            try:
                s.add(ImpersonationAudit(
                    action="write",
                    actor_id=int(act["sub"]) if act.get("sub") else 0,
                    actor_username=act.get("username"),
                    target_id=int(payload["sub"]) if payload.get("sub") else 0,
                    target_username=payload.get("username"),
                    method=method,
                    path=path[:500],
                    ip=ip,
                ))
                s.commit()
            finally:
                s.close()
        except Exception:
            pass


app.add_middleware(SlidingRefreshMiddleware)
app.add_middleware(ImpersonationGuardMiddleware)



app.add_middleware(RequestLogMiddleware)


from mysql_timeout import install as install_mysql_timeout_handler
install_mysql_timeout_handler(app)






app.include_router(mwkj2_api_inventory_router)
app.include_router(supply_trial_router)
app.include_router(supply_tracking_router)
app.include_router(restock_chain_router)

app.include_router(mwkj2_api_index_bi_router)

app.include_router(mwkj2_api_merchandising_router)
app.include_router(new_product_shipping_router)
app.include_router(store_improvement_router)
app.include_router(restock_shipping_router)
app.include_router(shipping_records_router)
app.include_router(shipping_approval_router)
app.include_router(shipping_approval_admin_router)


app.include_router(mwkj2_api_person_router)
app.include_router(monthly_targets_router)


app.include_router(mwkj2_api_ads_overview_router)

app.include_router(mwkj2_api_product_diagnostic_router)

app.include_router(mwkj2_api_ops_feedback_report_router)

app.include_router(mwkj2_api_selection_review_router)



app.include_router(mwkj2_api_scheduler_router)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(role_groups_router)
app.include_router(roles_router)
app.include_router(department_router)
app.include_router(pure_admin_router)
app.include_router(portal_router)
app.include_router(messages_router)
app.include_router(warehouse_bi_router)
app.include_router(todo_dispatch_router)
app.include_router(todo_router)
app.include_router(todo_integration_router)
app.include_router(digital_work_router)
app.include_router(supply_chain_router)
app.include_router(procurement_clearance_router)
app.include_router(warehouse_fees_router)
app.include_router(purchase_negotiation_router)
app.include_router(supplier_catalog_router)
app.include_router(ops_opening_router)
app.include_router(stores_router)
app.include_router(store_lifecycle_router)
app.include_router(stores_user_router)
app.include_router(shipping_board_router)
app.include_router(weekly_forecast_router)
app.include_router(restock_board_router)
app.include_router(weekly_focus_router)
app.include_router(incidents_router)
app.include_router(purchase_action_router)
app.include_router(market_cycle_router)
app.include_router(ops_ai_router)
app.include_router(purchase_warehouse_router)
app.include_router(warehouse_urgency_router)
app.include_router(purchase_warehouse_upload_router)
app.include_router(warehouse_exception_router)
app.include_router(exception_public_router)
app.include_router(warehouse_receiving_router)
app.include_router(warehouse_purchase_link_router)
app.include_router(warehouse_qc_router)
app.include_router(warehouse_qc_read_router)
app.include_router(warehouse_trace_router)
app.include_router(warehouse_qc_review_router)
app.include_router(warehouse_assembly_issue_router)


app.include_router(warehouse_assembly_public_router)

app.include_router(warehouse_inbound_router)


app.include_router(warehouse_outbound_router)




app.include_router(warehouse_locations_router)
app.include_router(warehouse_pack_grades_router)


app.include_router(pw_bi_router)
app.include_router(amz_inventory_router)
app.include_router(amz_scheduler_panel_router)
app.include_router(amz_ads_overview_router)
app.include_router(amz_bi_router)
app.include_router(amz_merchandising_router)
app.include_router(amz_person_router)
app.include_router(exam_router)
app.include_router(exam_admin_router)
app.include_router(exam_employee_router)
app.include_router(exam_team_router)
app.include_router(disc_router)
app.include_router(disc_admin_router)

app.include_router(mbti_employee_router)
app.include_router(mbti_team_router)
app.include_router(mbti_router)
app.include_router(mbti_admin_router)
app.include_router(employee_accounts_router)
app.include_router(prompt_gen_router)
app.include_router(brand_generator_router)
app.include_router(admin_overview_router)
app.include_router(feishu_router)
app.include_router(listing_router)
from listing.workbench_beta_router import router as listing_workbench_beta_router
app.include_router(listing_workbench_beta_router)
from listing.artwork_deadline_router import router as artwork_deadline_router
app.include_router(artwork_deadline_router)
from listing.artwork_additional_router import router as artwork_additional_router
app.include_router(artwork_additional_router)
from listing.artwork_tracking_router import router as artwork_tracking_router
app.include_router(artwork_tracking_router)
app.include_router(op_log_router)
app.include_router(product_lifecycle_router)   
app.include_router(logistics_analysis_router)  


app.include_router(listing_bulk_router)


app.include_router(listing_copy_gen_router)
app.include_router(listing_copy_workbench_router)
app.include_router(listing_supplier_fact_router)
app.include_router(shipping_router)
app.include_router(approval_router)
app.include_router(product_ops_router)
app.include_router(scheduler_admin_router)
app.include_router(mwkj2_tasks_router)
app.include_router(usage_analytics_router)
app.include_router(data_freshness_router)
app.include_router(ops_ledger_router)
app.include_router(suggestions_router)
app.include_router(documents_router)
app.include_router(company_calendar_router)
app.include_router(badminton_router)
app.include_router(clearance_bi_router)
app.include_router(amz_daily_sheet_router)
app.include_router(amz_returns_router)
app.include_router(attendance_bi_router)
app.include_router(warehouse_payroll_router)
app.include_router(warehouse_storage_fees_router)
app.include_router(product_ops_bi_router)
app.include_router(company_insights_router)
app.include_router(yingdao_router)
app.include_router(stock_check_router)
app.include_router(logistics_query_router)
app.include_router(fba_tax_upload_router)
app.include_router(fba_precheck_router)
app.include_router(image_search_router)
from jukebox.router import router as jukebox_router, guest_router as jukebox_guest_router
app.include_router(jukebox_router)
app.include_router(jukebox_guest_router)


app.include_router(fba_inbound_router)

app.include_router(fba_invoice_router)
app.include_router(fba_automation_router)
app.include_router(logs_router)
app.include_router(impersonate_router)


from fastapi.staticfiles import StaticFiles
_static_dir = Path(__file__).parent / "static"
_static_dir.mkdir(parents=True, exist_ok=True)


class ImageCacheStaticFiles(StaticFiles):
    """给内容 hash 图片加长缓存;HTML / JS / CSS 仍按原规则走。"""

    IMAGE_CACHE_SECONDS = 7 * 24 * 60 * 60
    IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".svg")

    def __init__(self, *args, cache_all_images: bool = False, cache_prefixes: tuple[str, ...] = (), **kwargs):
        super().__init__(*args, **kwargs)
        self.cache_all_images = cache_all_images
        self.cache_prefixes = tuple(p.strip("/").replace("\\", "/") + "/" for p in cache_prefixes)

    def _should_cache_image(self, path: str) -> bool:
        normalized = path.strip("/").replace("\\", "/").lower()
        if not normalized.endswith(self.IMAGE_EXTS):
            return False
        if any(normalized.startswith(prefix.lower()) for prefix in self.cache_prefixes):
            return True
        return self.cache_all_images

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if self._should_cache_image(path):
            resp.headers["Cache-Control"] = f"public, max-age={self.IMAGE_CACHE_SECONDS}, immutable"
        return resp


app.mount(
    "/static",
    ImageCacheStaticFiles(
        directory=str(_static_dir),
        cache_prefixes=("listing-image-cache", "prompt-gen", "brand-generator"),
    ),
    name="static",
)


class NoCacheHTMLStaticFiles(ImageCacheStaticFiles):
    """给 listing-app 的 HTML 响应加 no-cache 头,避免改完页面浏览器还拿旧缓存。

    只作用 text/html(按 content-type 判定,覆盖 /listing-app/ 的 index.html + 显式 *.html);
    图片资源长缓存;app.js / styles.css 等保持默认缓存(避免每次重下大文件)。
    no-cache(非 no-store):HTML 仍被存,每次用前做条件请求校验,没变返 304 几乎零开销。
    """

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if resp.headers.get("content-type", "").startswith("text/html"):
            resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        return resp


class AuthJsNoCacheStaticFiles(StaticFiles):
    """auth-helper.js 是认证 shim(安全敏感:token 来源 / 身份对账),必须 no-cache 让浏览器
    每次条件请求校验,避免改完认证逻辑后浏览器还跑旧版、导致跨用户身份串号修复不生效;
    其它大体积库(echarts/chart.min.js)保持默认缓存,不必每次重下。"""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        norm = (path or "").replace("\\", "/").lower()
        if norm.endswith("auth-helper.js"):
            resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        return resp





_listing_app_dir = Path(__file__).parent / "listing" / "public"
if _listing_app_dir.exists():
    app.mount(
        "/listing-app",
        NoCacheHTMLStaticFiles(directory=str(_listing_app_dir), html=True, cache_all_images=True),
        name="listing_app",
    )


_shipping_app_dir = Path(__file__).parent / "shipping" / "public"
if _shipping_app_dir.exists():
    app.mount(
        "/shipping-app",
        NoCacheHTMLStaticFiles(directory=str(_shipping_app_dir), html=True),
        name="shipping_app",
    )



_product_lifecycle_app_dir = Path(__file__).parent / "product_lifecycle" / "public"
if _product_lifecycle_app_dir.exists():
    app.mount(
        "/product-lifecycle-app",
        NoCacheHTMLStaticFiles(directory=str(_product_lifecycle_app_dir), html=True),
        name="product_lifecycle_app",
    )

_weekly_forecast_app_dir = Path(__file__).parent / "weekly_forecast" / "public"
if _weekly_forecast_app_dir.exists():
    app.mount(
        "/weekly-forecast-app",
        NoCacheHTMLStaticFiles(directory=str(_weekly_forecast_app_dir), html=True),
        name="weekly_forecast_app",
    )



_pw_app_dir = Path(__file__).parent / "purchase_warehouse" / "public"
if _pw_app_dir.exists():
    app.mount(
        "/purchase-warehouse-app",
        NoCacheHTMLStaticFiles(directory=str(_pw_app_dir), html=True),
        name="purchase_warehouse_app",
    )






_mwkj2_app_dir = Path(__file__).parent / "mwkj2_app"
if _mwkj2_app_dir.exists():
    app.mount(
        "/mwkj2-app",
        NoCacheHTMLStaticFiles(directory=str(_mwkj2_app_dir), html=True),
        name="mwkj2_app",
    )
    
    
    
    app.mount(
        "/js",
        AuthJsNoCacheStaticFiles(directory=str(_mwkj2_app_dir / "js")),
        name="mwkj2_js",
    )
    
    
    
    app.mount(
        "/css",
        StaticFiles(directory=str(_mwkj2_app_dir / "css")),
        name="mwkj2_css",
    )


class DatabaseConfig(BaseModel):
    host: str
    port: int
    username: str
    password: str
    database: str
    driver: Optional[str] = "mysql"   


class QueryRequest(BaseModel):
    database: str
    table: str
    chart_type: str
    x_field: Optional[str] = None
    y_field: Optional[str] = None
    name_field: Optional[str] = None
    value_field: Optional[str] = None
    filters: Optional[List[Dict]] = None
    group_by: Optional[str] = None
    order_by: Optional[str] = None
    order_direction: Optional[str] = "DESC"
    limit: Optional[int] = 10


@app.get("/")
def root():
    return {"message": "Portal API is running"}




























import logging
import threading as _hz_threading
import time as _hz_time


def _hz_env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _hz_env_num(name: str, default: float) -> float:
    try:
        return float((os.environ.get(name) or "").strip() or default)
    except ValueError:
        return default

















HZ_OK = "ok"
HZ_SKIPPED = "skipped"
HZ_UNREACHABLE = "unreachable"      
HZ_MISSING = "missing"              
HZ_TIMEOUT = "timeout"              

_hz_logger = logging.getLogger("portal.healthz")




_hz_log_lock = _hz_threading.Lock()
_hz_last_logged: Dict[str, str] = {}


def _hz_note(check: str, verdict: str, detail=None) -> str:
    """记录一次检查结果，返回可安全放进响应体的固定枚举。

    detail 只进日志，永不进返回值。
    """
    with _hz_log_lock:
        changed = _hz_last_logged.get(check) != verdict
        _hz_last_logged[check] = verdict
    if changed:
        if verdict in (HZ_OK, HZ_SKIPPED):
            _hz_logger.info("healthz %s -> %s", check, verdict)
        elif isinstance(detail, BaseException):
            _hz_logger.warning(
                "healthz %s -> %s: %s", check, verdict, detail, exc_info=detail
            )
        else:
            _hz_logger.warning("healthz %s -> %s: %s", check, verdict, detail)
    return verdict


_HZ_FILE_TTL = _hz_env_num("PORTAL_HEALTHZ_FILE_TTL", 30.0)


class _HzFileGate:
    """成功结果缓存 TTL 秒，失败立即重查——别让高频探针把 stat 打成热点。"""

    def __init__(self, ttl: float):
        self._ttl = ttl
        self._lock = _hz_threading.Lock()
        self._key = None
        self._ok_until = 0.0

    def check(self, path: Path) -> bool:
        key = str(path)
        now = _hz_time.monotonic()
        with self._lock:
            if key == self._key and now < self._ok_until:
                return True
        try:
            ok = path.is_file() and os.access(key, os.R_OK)
        except OSError:
            ok = False
        with self._lock:
            self._key, self._ok_until = (key, now + self._ttl) if ok else (None, 0.0)
        return ok


_hz_spa_gate = _HzFileGate(_HZ_FILE_TTL)
_hz_sentinel_gate = _HzFileGate(_HZ_FILE_TTL)


def _hz_spa_enabled() -> bool:
    return _hz_env_flag("SERVE_SPA_DIST")


def _hz_spa_index() -> Path:
    override = (os.environ.get("SPA_DIST_DIR") or "").strip()
    base = Path(override) if override else Path(__file__).parent.parent / "pure-admin-thin" / "dist"
    return base / "index.html"


_HZ_SENTINEL_OFF = ("0", "off", "no", "none", "disabled", "skip")


def _hz_sentinel_path() -> Optional[Path]:
    """See the collaboration README for environment and data scope."""
    explicit = (os.environ.get("PORTAL_DATA_SENTINEL") or "").strip()
    if explicit:
        return None if explicit.lower() in _HZ_SENTINEL_OFF else Path(explicit)
    data_dir = (os.environ.get("PORTAL_DATA") or "").strip()   
    if data_dir:
        return None if data_dir.lower() in _HZ_SENTINEL_OFF else Path(data_dir) / ".mounted"
    try:
        static_link = Path(__file__).parent / "static"
        if static_link.is_symlink():
            return static_link.resolve().parent / ".mounted"
    except OSError:
        return None
    return None


_HZ_BOARD_TTL_OK = _hz_env_num("PORTAL_HEALTHZ_BOARD_TTL", 30.0)
_HZ_BOARD_TTL_FAIL = _hz_env_num("PORTAL_HEALTHZ_BOARD_TTL_FAIL", 5.0)
_HZ_BOARD_WAIT = _hz_env_num("PORTAL_HEALTHZ_BOARD_TIMEOUT", 3.0)


_HZ_BOARD_TTL_TIMEOUT = _hz_env_num("PORTAL_HEALTHZ_BOARD_TTL_TIMEOUT", 15.0)

_hz_board_lock = _hz_threading.Lock()
_hz_board_thread = None
_hz_board_state = (0.0, None, "not probed yet")   


def _hz_board_probe():
    global _hz_board_state, _hz_board_thread
    try:
        from warehouse_bi_router import get_db_engine   
        from sqlalchemy import text as _text
        with get_db_engine().connect() as conn:
            conn.execute(_text("SELECT 1"))
        verdict, ttl = _hz_note("board_db", HZ_OK), _HZ_BOARD_TTL_OK
        ok = True
    except Exception as exc:                      # noqa: BLE001 —— 探针要吞掉一切
        verdict, ttl = _hz_note("board_db", HZ_UNREACHABLE, exc), _HZ_BOARD_TTL_FAIL
        ok = False
    with _hz_board_lock:
        _hz_board_state = (_hz_time.monotonic() + ttl, ok, verdict)
        _hz_board_thread = None


def _hz_board_status():
    """返回 (ok_or_None, 固定枚举)。ok=None 表示「这次没探到」，按软失败处理。"""
    global _hz_board_state, _hz_board_thread
    now = _hz_time.monotonic()
    with _hz_board_lock:
        expires, ok, verdict = _hz_board_state
        if now < expires:
            return ok, verdict
        if _hz_board_thread is None or not _hz_board_thread.is_alive():
            _hz_board_thread = _hz_threading.Thread(
                target=_hz_board_probe, name="healthz-board-db", daemon=True
            )
            _hz_board_thread.start()
        worker = _hz_board_thread
    worker.join(_HZ_BOARD_WAIT)      
    with _hz_board_lock:
        expires, ok, verdict = _hz_board_state
        if _hz_time.monotonic() < expires:
            return ok, verdict
        
        
        
        
        
        
        
        
        
        _hz_board_state = (
            _hz_time.monotonic() + _HZ_BOARD_TTL_TIMEOUT,
            None,
            _hz_note("board_db", HZ_TIMEOUT, f"probe exceeded {_HZ_BOARD_WAIT:g}s"),
        )
    return None, HZ_TIMEOUT


@app.get("/healthz")
def healthz():
    """就绪探针 / 发版闸门。四项检查见上方注释块。

    此路由在 SPA mount('/') 之前注册，SERVE_SPA_DIST 开关下都可用。
    """
    role = os.environ.get("PORTAL_PROCESS_ROLE", "") or "default"
    checks = {}
    failures = []

    
    

    
    try:
        from database import engine
        from sqlalchemy import text as _text
        with engine.connect() as conn:
            conn.execute(_text("SELECT 1"))
        checks["main_db"] = _hz_note("main_db", HZ_OK)
    except Exception as exc:                       # noqa: BLE001
        checks["main_db"] = _hz_note("main_db", HZ_UNREACHABLE, exc)
        failures.append("main_db")

    
    if _hz_spa_enabled():
        index = _hz_spa_index()
        if _hz_spa_gate.check(index):
            checks["spa_dist"] = _hz_note("spa_dist", HZ_OK)
        else:
            checks["spa_dist"] = _hz_note("spa_dist", HZ_MISSING, index)
            failures.append("spa_dist")
    else:
        checks["spa_dist"] = _hz_note("spa_dist", HZ_SKIPPED)

    
    sentinel = _hz_sentinel_path()
    if sentinel is None:
        checks["data_disk"] = _hz_note("data_disk", HZ_SKIPPED)
    elif _hz_sentinel_gate.check(sentinel):
        checks["data_disk"] = _hz_note("data_disk", HZ_OK)
    else:
        checks["data_disk"] = _hz_note("data_disk", HZ_MISSING, sentinel)
        failures.append("data_disk")

    
    
    
    
    
    
    board_ok, board_verdict = _hz_board_status()
    checks["board_db"] = board_verdict
    if not board_ok and _hz_env_flag("PORTAL_HEALTHZ_STRICT_BOARD_DB"):
        failures.append("board_db")

    if failures:
        raise HTTPException(
            status_code=503,
            detail={"status": "unhealthy", "role": role, "failed": failures, "checks": checks},
        )
    return {"status": "ok", "role": role, "checks": checks}


@app.get("/api/config/database")
def get_database_config(current_user: User = Depends(require_admin)):
    db_config = config['database']
    return {
        "host": db_config['host'],
        "port": db_config['port'],
        "username": db_config['username'],
        "password": db_config['password'],
        "database": db_config['database'],
    }


@app.post("/api/config/database")
def save_database_config(config_data: DatabaseConfig, current_user: User = Depends(require_admin)):
    try:
        yaml_config = {}
        if CONFIG_PATH.exists():
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                yaml_config = yaml.safe_load(f) or {}

        yaml_config['database'] = {
            "host": config_data.host,
            "port": config_data.port,
            "username": config_data.username,
            "password": config_data.password,
            "database": config_data.database,
        }

        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            yaml.dump(yaml_config, f, allow_unicode=True)

        return {"message": "Configuration saved successfully", "success": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save config: {str(e)}")


@app.post("/api/database/test")
def test_database_connection(config_data: DatabaseConfig, current_user: User = Depends(require_admin)):
    try:
        from db_url import build_db_url_from_dict
        test_engine = create_engine(
            build_db_url_from_dict(
                driver=config_data.driver or "mysql",
                host=config_data.host,
                port=config_data.port,
                username=config_data.username,
                password=config_data.password,
                database=config_data.database,
            ),
            pool_pre_ping=True,
        )
        with test_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"success": True, "message": "Database connection successful"}
    except Exception as e:
        return {"success": False, "message": f"Database connection failed: {str(e)}"}








if os.environ.get("SERVE_SPA_DIST", "").strip().lower() in ("1", "true", "yes", "on"):
    
    
    _dist_override = os.environ.get("SPA_DIST_DIR", "").strip()
    _spa_dist = Path(_dist_override) if _dist_override else Path(__file__).parent.parent / "pure-admin-thin" / "dist"
    if (_spa_dist / "index.html").exists():
        app.router.routes = [
            r for r in app.router.routes
            if not (getattr(r, "path", None) == "/" and hasattr(r, "methods"))
        ]
        
        
        
        
        
        
        app.mount("/", NoCacheHTMLStaticFiles(directory=str(_spa_dist), html=True), name="spa")
        print(f"[spa] serving production dist at / from {_spa_dist}")
    else:
        print(f"[spa] SERVE_SPA_DIST 已开但 dist 缺失: {_spa_dist}(先在 pure-admin-thin 跑 pnpm build)")


if __name__ == "__main__":
    import uvicorn
    app_config = dict(config.get('app', {'host': '0.0.0.0', 'port': 8000}))
    
    
    if os.environ.get('PORTAL_PROCESS_ROLE') == 'web' and os.environ.get('PORTAL_DEV_PORT'):
        development_port = int(os.environ['PORTAL_DEV_PORT'])
        if not 1 <= development_port <= 65535:
            raise ValueError('PORTAL_DEV_PORT must be between 1 and 65535')
        app_config['port'] = development_port
    uvicorn.run(app, host=app_config['host'], port=app_config['port'], access_log=False)
