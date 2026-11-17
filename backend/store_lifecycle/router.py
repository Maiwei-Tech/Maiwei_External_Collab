"""Single menu gate for every lifecycle domain, including attachment downloads."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import inspect
from sqlalchemy.orm import Session
from database import get_db
from portal.menu_access import require_menu
from .core_router import router as core_router
from .operating_router import router as operating_router
from .expense_router import router as expense_router
from .attachments import router as attachment_router
from .refresh_router import router as refresh_router
from .details_router import router as details_router
from .coverage_router import router as coverage_router
from .topup_policy import router as topup_policy_router
from .approval_hub import router as approval_hub_router
from .approval_detail import router as approval_detail_router
from .shop_form_router import router as shop_form_router
from .payment_history import router as payment_history_router
from .topup_history import router as topup_history_router
from .acl import load_request_duties
from .archive_models import ApprovalArchive, ApprovalReceipt
from .approval_archive_router import router as approval_archive_router

SCHEMA_TABLES = {
    "store_lifecycle_profiles", "store_lifecycle_events", "store_lifecycle_nurture_days",
    "store_lifecycle_benefit_records", "store_lifecycle_benefit_profiles", "store_lifecycle_expense_requests",
    "store_lifecycle_attachments", "store_lifecycle_approval_links", "store_lifecycle_operating_daily",
    "store_lifecycle_operating_snapshots", "store_lifecycle_refresh_jobs",
    "store_lifecycle_event_sync_states", "store_lifecycle_event_source_records",
    "store_lifecycle_detail_snapshots", "store_lifecycle_detail_rows", "store_lifecycle_coverage_reviews",
    "store_lifecycle_topup_policy", "store_lifecycle_schedule_cursors", "store_lifecycle_payment_rows",
    "store_lifecycle_form_submissions",
    ApprovalArchive.__tablename__, ApprovalReceipt.__tablename__,
}


def require_schema(db: Session = Depends(get_db)):
    schema = inspect(db.connection()) if db is not None else None
    if schema is None or not SCHEMA_TABLES <= set(schema.get_table_names()):
        raise HTTPException(503, "店铺管理数据表尚未就绪，请先执行正式部署迁移159至163、165至167及173")
    columns = {column['name'] for column in schema.get_columns('store_lifecycle_approval_links')}
    if not {'stop_row_number', 'stop_site_text', 'stop_platform', 'stop_source_fingerprint'} <= columns:
        raise HTTPException(503, '店铺停用审批明细尚未就绪，请先完成部署迁移161')
    if 'context' not in {column['name'] for column in schema.get_columns('store_lifecycle_form_submissions')}:
        raise HTTPException(503, '付款申请回执恢复资料尚未就绪，请先完成部署迁移167')


router = APIRouter(prefix="/api/store-lifecycle", tags=["店铺全周期管理"],
                   dependencies=[Depends(require_menu("store_lifecycle")), Depends(require_schema), Depends(load_request_duties)])
for child in (core_router, operating_router, expense_router, attachment_router, refresh_router, details_router, coverage_router, topup_policy_router, approval_hub_router, approval_detail_router, shop_form_router, payment_history_router, topup_history_router, approval_archive_router):
    router.include_router(child)
