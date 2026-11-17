"""安全诊断：保存类型、错误码和栈位置，不保存异常原文/SQL/请求参数。"""
from __future__ import annotations

from pathlib import Path
import re
import traceback

from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeout

from fba_inbound.errors import address_validation_codes
from listing.services.sp_api_client import SpApiError

from .errors import AutomationError


def diagnostic(error):
    frames = traceback.extract_tb(error.__traceback__)[-12:]
    result = {
        "exceptionType": type(error).__name__,
        "frames": [{"file": Path(f.filename).name, "function": f.name, "line": f.lineno} for f in frames],
    }
    from fba_inbound.inbound_client import FbaNetworkError
    if isinstance(error, FbaNetworkError):
        result["networkReason"] = error.network_reason or "网络请求异常"
        result["operation"] = error.fba_operation
    if isinstance(error, DBAPIError):
        result["driverExceptionType"] = type(error.orig).__name__
        args = getattr(error.orig, "args", ())
        if args and isinstance(args[0], int):
            result["databaseCode"] = args[0]
    if isinstance(error, SpApiError):
        result["httpStatus"] = error.status_code
        operation = getattr(error, "fba_operation", "")
        if re.fullmatch(r"[A-Za-z]{1,80}", operation):
            result["operation"] = operation
        entries = error.details.get("errors") if isinstance(error.details, dict) else None
        if isinstance(entries, list):
            entries = [e for e in entries[:20] if isinstance(e, dict)]
            result["amazonErrorCodes"] = list(dict.fromkeys(
                e["code"] for e in entries if isinstance(e.get("code"), str)
                and re.fullmatch(r"[A-Za-z0-9_]{1,80}", e["code"])
            ))
            result["addressValidationCodes"] = list(address_validation_codes(
                *(e.get(field) for e in entries for field in ("message", "details"))
            ))
    return result


def internal_failure(error, *, phase="执行任务"):
    detail = diagnostic(error)
    db_code = detail.get("databaseCode")
    if isinstance(error, PoolTimeout):
        code, reason = "DATABASE_POOL_BUSY", "数据库连接繁忙，等待可用连接超时"
    elif isinstance(error, DBAPIError):
        code = "DATABASE_OPERATION_FAILED"
        reason = {
            1205: "数据库等待锁超时",
            1213: "数据库事务发生死锁，本次操作未完成",
            2003: "无法连接数据库",
            2006: "数据库连接已断开",
            2013: "等待数据库响应时连接中断",
        }.get(db_code, "数据库读写失败")
    elif isinstance(error, OSError):
        code, reason = "LOCAL_IO_FAILED", "文件或网络读写异常"
    else:
        code, reason = "EXECUTION_FAILED", f"服务内部异常（{type(error).__name__}），需技术人员排查"
    return AutomationError(code, f"{phase}时{reason}；已记录错误位置，请查看任务详情处理",
                           context={"diagnostic": {**detail, "phase": phase}})
