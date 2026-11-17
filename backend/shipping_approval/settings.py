"""每次请求读取已保存设置；未配置时兼容原 YAML，不做进程缓存。"""
from copy import deepcopy

from fastapi import HTTPException
from sqlalchemy import inspect

from config import config
from .models import ShippingApprovalSettings

SOURCES = ("tracking", "merchandising", "restock", "stock_check")
EDITABLE = ("enabled", "enabled_sources", "direct_exports_enabled", "direct_export_user_ids",
            "operator_departments", "operator_department_names")


def configured_sources(cfg):
    """Retain the selected pages when off; legacy flags keep their original scope."""
    if "enabled_sources" in cfg:
        return [source for source in SOURCES if source in cfg["enabled_sources"]]
    return list(SOURCES if cfg.get("direct_exports_enabled") else SOURCES[:1])


def source_enabled(cfg, source):
    return bool(cfg.get("enabled") and source in configured_sources(cfg))


def settings_row(db, *, required=False):
    if not inspect(db.connection()).has_table(ShippingApprovalSettings.__tablename__):
        if required:
            raise HTTPException(503, "发货审批设置尚未完成系统升级，请联系运维完成部署迁移155")
        return None
    return db.query(ShippingApprovalSettings).filter_by(id=1).populate_existing().first()


def effective_settings(db):
    value = deepcopy(config.get("restock_tracking", {}).get("shipping_approval", {}))
    row = settings_row(db)
    if row is not None:
        value.update({k: row.payload[k] for k in EDITABLE if k in row.payload})
    return value
