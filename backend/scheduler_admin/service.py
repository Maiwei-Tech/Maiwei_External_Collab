from __future__ import annotations

import functools
import inspect
import json
import os
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import case, func, literal, or_, select, union_all
from sqlalchemy.orm import Session

import database as _db
from ai_generation_queue import (
    LANE_SHARED,
    LANE_VNEXT,
    PRIORITY_MANUAL,
    QUEUE_PRODUCT_OPS,
    QUEUE_PROMPT_GEN,
    queue_positions,
)
from config import config
from product_ops.ai_service import (
    STATE_FAILED,
    STATE_GENERATING,
    STATE_QUEUED,
    STATE_SKIPPED,
    STATE_WAITING_INPUT,
    build_auto_generation_input,
)
from product_ops.models import (
    ProductOpsAiGenerationJob,
    ProductOpsAiImageSet,
    ProductOpsAiSkuState,
)
from prompt_gen.engine import drawdev_engine_clause
from prompt_gen.models import PromptGenJob

from .models import SchedulerJobRunLog, SchedulerJobSetting, SchedulerRuntimeStatus
from .registry import (
    JOB_ID_OPS_OPENING_WEEKLY_SHORTFALL,
    JOB_ID_AMZ_LISTING_WEEKLY_SCAN,
    JOB_ID_AMZ_LISTING_WEEKLY_NOTIFY,
    JOB_ID_ATTENDANCE_BI_DAILY_SYNC,
    JOB_ID_ATTENDANCE_BI_MORNING_SYNC,
    JOB_ID_CLEARANCE_BI_WEEKLY_SNAPSHOT,
    JOB_ID_CLEARANCE_APPROVAL_SYNC,
    JOB_ID_ERP_PURCHASE_ORDERS_INCREMENTAL,
    JOB_ID_ERP_PURCHASE_PLANS_INCREMENTAL,
    JOB_ID_ERP_PRODUCT_INFO_SYNC,
    JOB_ID_LISTING_ARTWORK_IMAGE_MIRROR,
    JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN,
    JOB_ID_PRODUCT_OPS_AI_SCAN,
    JOB_ID_PURCHASE_PLAN_SHEET_SYNC,
    JOB_ID_PUHUO_SUPPLY_TRACK,
    JOB_ID_RESTOCK_CHAIN_DAILY,
    ManagedJobDefinition,
    get_job_definition,
    get_job_definitions,
)


CN_TZ = ZoneInfo("Asia/Shanghai")
TRIGGER_INTERVAL = "interval"
TRIGGER_CRON = "cron"

RUNTIME_STALE_SECONDS = 180

_registered_job_signatures: Dict[str, str] = {}


@dataclass
class ResolvedJobSetting:
    job_id: str
    enabled: bool
    trigger_type: str
    interval_minutes: Optional[int] = None
    cron_day: Optional[str] = None
    cron_day_of_week: Optional[str] = None
    cron_hour: Optional[int] = None
    cron_minute: Optional[int] = None
    run_on_startup: bool = False
    saved: bool = False
    updated_by_id: Optional[int] = None
    updated_by_name: Optional[str] = None
    updated_at: Optional[datetime] = None
    extra: Dict[str, Any] = field(default_factory=dict)


def _bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _product_ops_extra_defaults() -> Dict[str, Any]:
    section = config.get("product_ops") if isinstance(config, dict) else {}
    section = section if isinstance(section, dict) else {}
    return {
        "auto_ai_generate_enabled": _bool(section.get("auto_ai_generate_enabled"), False),
        "request_trigger_since": str(section.get("request_trigger_since") or "").strip(),
    }


def _default_extra(job_id: str) -> Dict[str, Any]:
    if job_id in {JOB_ID_PRODUCT_OPS_AI_SCAN, JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN}:
        return _product_ops_extra_defaults()
    return {}


def _parse_extra_json(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    try:
        parsed = json.loads(value or "{}")
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _normalize_product_ops_extra(raw: Dict[str, Any], base: Dict[str, Any]) -> Dict[str, Any]:
    merged = {**_product_ops_extra_defaults(), **(base or {}), **(raw or {})}
    since = str(merged.get("request_trigger_since") or "").strip()
    if since:
        try:
            parsed = datetime.strptime(since, "%Y-%m-%d")
        except ValueError:
            raise ValueError("request_trigger_since must be empty or YYYY-MM-DD")
        if parsed.strftime("%Y-%m-%d") != since:
            raise ValueError("request_trigger_since must be empty or YYYY-MM-DD")
    return {
        "auto_ai_generate_enabled": _bool(merged.get("auto_ai_generate_enabled"), False),
        "request_trigger_since": since,
    }


def _merge_extra(job_id: str, extra_json: Any) -> Dict[str, Any]:
    base = _default_extra(job_id)
    parsed = _parse_extra_json(extra_json)
    if job_id in {JOB_ID_PRODUCT_OPS_AI_SCAN, JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN}:
        return _normalize_product_ops_extra(parsed, base)
    return parsed


def _next_extra(job_id: str, payload: Dict[str, Any], current: ResolvedJobSetting) -> Dict[str, Any]:
    if "extra" not in payload:
        return dict(current.extra or {})
    raw = payload.get("extra")
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("extra must be an object")
    if job_id in {JOB_ID_PRODUCT_OPS_AI_SCAN, JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN}:
        return _normalize_product_ops_extra(raw, current.extra)
    return {}


def _default_setting(definition: ManagedJobDefinition) -> ResolvedJobSetting:
    return ResolvedJobSetting(
        job_id=definition.job_id,
        enabled=definition.default_enabled,
        trigger_type=definition.trigger_type,
        interval_minutes=definition.interval_minutes,
        cron_day=definition.cron_day,
        cron_day_of_week=definition.cron_day_of_week,
        cron_hour=definition.cron_hour,
        cron_minute=definition.cron_minute,
        run_on_startup=definition.run_on_startup,
        saved=False,
        extra=_default_extra(definition.job_id),
    )


def _merge_setting(definition: ManagedJobDefinition, row: SchedulerJobSetting) -> ResolvedJobSetting:
    fallback = _default_setting(definition)
    return ResolvedJobSetting(
        job_id=definition.job_id,
        enabled=False if definition.job_id == JOB_ID_PRODUCT_OPS_AI_SCAN else bool(row.enabled),
        trigger_type=row.trigger_type or fallback.trigger_type,
        interval_minutes=row.interval_minutes if row.interval_minutes is not None else fallback.interval_minutes,
        cron_day=row.cron_day if row.cron_day is not None else fallback.cron_day,
        cron_day_of_week=row.cron_day_of_week if row.cron_day_of_week is not None else fallback.cron_day_of_week,
        cron_hour=row.cron_hour if row.cron_hour is not None else fallback.cron_hour,
        cron_minute=row.cron_minute if row.cron_minute is not None else fallback.cron_minute,
        run_on_startup=bool(row.run_on_startup),
        saved=True,
        updated_by_id=row.updated_by_id,
        updated_by_name=row.updated_by_name,
        updated_at=row.updated_at,
        extra=_merge_extra(definition.job_id, row.extra_json),
    )


def resolve_job_setting(db: Optional[Session], job_id: str) -> ResolvedJobSetting:
    definition = get_job_definition(job_id)
    if db is None:
        return _default_setting(definition)
    row = db.query(SchedulerJobSetting).filter(SchedulerJobSetting.job_id == job_id).first()
    if row is None:
        return _default_setting(definition)
    return _merge_setting(definition, row)


def _validate_setting(setting: ResolvedJobSetting) -> None:
    if setting.trigger_type not in {TRIGGER_INTERVAL, TRIGGER_CRON}:
        raise ValueError("trigger_type must be interval or cron")
    if setting.trigger_type == TRIGGER_INTERVAL:
        if setting.interval_minutes is None or int(setting.interval_minutes) < 1:
            raise ValueError("interval_minutes must be at least 1")
        if int(setting.interval_minutes) > 10080:
            raise ValueError("interval_minutes cannot exceed 10080")
    if setting.trigger_type == TRIGGER_CRON:
        if setting.cron_hour is None or not 0 <= int(setting.cron_hour) <= 23:
            raise ValueError("cron_hour must be 0-23")
        if setting.cron_minute is None or not 0 <= int(setting.cron_minute) <= 59:
            raise ValueError("cron_minute must be 0-59")
        
        try:
            _build_trigger(setting)
        except ValueError as exc:
            raise ValueError("执行日期或星期设置无效，请检查后重试") from exc


def save_job_setting(
    db: Session,
    job_id: str,
    payload: Dict[str, Any],
    *,
    updated_by_id: Optional[int] = None,
    updated_by_name: Optional[str] = None,
) -> SchedulerJobSetting:
    current = resolve_job_setting(db, job_id)
    next_setting = ResolvedJobSetting(
        job_id=job_id,
        enabled=bool(payload.get("enabled", current.enabled)),
        trigger_type=str(payload.get("trigger_type", current.trigger_type) or current.trigger_type),
        interval_minutes=payload.get("interval_minutes", current.interval_minutes),
        cron_day=payload.get("cron_day", current.cron_day),
        cron_day_of_week=payload.get("cron_day_of_week", current.cron_day_of_week),
        cron_hour=payload.get("cron_hour", current.cron_hour),
        cron_minute=payload.get("cron_minute", current.cron_minute),
        run_on_startup=bool(payload.get("run_on_startup", current.run_on_startup)),
        extra=_next_extra(job_id, payload, current),
    )
    if job_id == JOB_ID_PRODUCT_OPS_AI_SCAN and next_setting.enabled:
        raise ValueError("legacy product_ops_ai_scan cannot be enabled")
    if next_setting.interval_minutes is not None:
        next_setting.interval_minutes = int(next_setting.interval_minutes)
    if next_setting.cron_hour is not None:
        next_setting.cron_hour = int(next_setting.cron_hour)
    if next_setting.cron_minute is not None:
        next_setting.cron_minute = int(next_setting.cron_minute)
    _validate_setting(next_setting)

    row = db.query(SchedulerJobSetting).filter(SchedulerJobSetting.job_id == job_id).first()
    if row is None:
        row = SchedulerJobSetting(job_id=job_id)
        db.add(row)

    row.enabled = next_setting.enabled
    row.trigger_type = next_setting.trigger_type
    row.interval_minutes = next_setting.interval_minutes
    row.cron_day = next_setting.cron_day
    row.cron_day_of_week = next_setting.cron_day_of_week
    row.cron_hour = next_setting.cron_hour
    row.cron_minute = next_setting.cron_minute
    row.run_on_startup = next_setting.run_on_startup
    row.extra_json = json.dumps(next_setting.extra or {}, ensure_ascii=False, sort_keys=True)
    row.updated_by_id = updated_by_id
    row.updated_by_name = updated_by_name
    row.updated_at = datetime.now()
    db.commit()
    db.refresh(row)
    return row


def resolve_product_ops_scan_options(
    db: Optional[Session],
    job_id: str = JOB_ID_PRODUCT_OPS_AI_SCAN,
) -> Dict[str, Any]:
    """Return Product Ops scan gates from scheduler admin settings, with config fallback."""
    setting = resolve_job_setting(db, job_id)
    return _normalize_product_ops_extra(setting.extra, _product_ops_extra_defaults())


def _open_global_session() -> Optional[Session]:
    if _db.SessionLocal is None:
        return None
    return _db.SessionLocal()


def _build_trigger(setting: ResolvedJobSetting):
    if setting.trigger_type == TRIGGER_INTERVAL:
        return IntervalTrigger(minutes=int(setting.interval_minutes or 1), timezone=CN_TZ)
    return CronTrigger(
        day=setting.cron_day or None,
        day_of_week=setting.cron_day_of_week or None,
        hour=int(setting.cron_hour or 0),
        minute=int(setting.cron_minute or 0),
        timezone=CN_TZ,
    )


def _job_registration_signature(
    definition: ManagedJobDefinition,
    setting: ResolvedJobSetting,
) -> str:
    """Stable schedule/runtime signature used to avoid postponing interval jobs on reload."""
    return json.dumps(
        {
            "job_id": definition.job_id,
            "name": definition.name,
            "trigger_type": setting.trigger_type,
            "interval_minutes": setting.interval_minutes,
            "cron_day": setting.cron_day or "",
            "cron_day_of_week": setting.cron_day_of_week or "",
            "cron_hour": setting.cron_hour,
            "cron_minute": setting.cron_minute,
            "max_instances": definition.max_instances,
            "coalesce": bool(definition.coalesce),
            "misfire_grace_time": definition.misfire_grace_time,
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def _run_summary(result: Any) -> str:
    """See the collaboration README for environment and data scope."""
    if not isinstance(result, dict) or not result:
        return "ok"
    if result.get("skipped"):
        return f"未执行(跳过):{result['skipped']}"
    
    parts = []
    for key in ("total_records", "update_success", "blank_skipped", "failed",
                "done", "ok", "processed", "inserted", "updated", "reset"):
        if key in result and isinstance(result[key], (int, float)):
            parts.append(f"{key}={result[key]}")
    if parts:
        return "ok · " + " ".join(parts[:6])
    return "ok"


def _short_message(value: Any, limit: int = 500) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _completed_run_result(job_id: str, result: Any) -> tuple[str, str]:
    if job_id == JOB_ID_LISTING_ARTWORK_IMAGE_MIRROR:
        if not isinstance(result, dict):
            return "failed", "图片镜像未返回有效执行结果"
        if isinstance(result.get("skipped"), str):
            reason = result["skipped"]
            if reason == "queue_unavailable":
                return "failed", "图片镜像执行失败：镜像队列不可用"
            if reason in {"disabled_or_role", "locked"}:
                message = "镜像任务已停用或当前进程角色不符" if reason == "disabled_or_role" else "其他镜像进程正在处理"
                return "skipped", f"图片镜像未执行：{message}"
            return "failed", "图片镜像未返回有效执行结果"
        names = (("completed", "已镜像"), ("retry_wait", "待重试"), ("blocked", "已阻断"),
                 ("invalid", "异常记录"), ("skipped", "跳过"), ("locked", "锁忙"))
        counts = {key: result.get(key, 0) for key, _ in names}
        if any(type(value) is not int or value < 0 for value in counts.values()):
            return "failed", "图片镜像未返回有效执行结果"
        failed = counts["retry_wait"] + counts["blocked"] + counts["invalid"]
        health = result.get("health") or {}
        if isinstance(health, dict) and health.get("level") in {"warning", "critical"}:
            failed = max(failed, 1)
        if failed:
            status = "partial" if counts["completed"] else "failed"
        else:
            status = "success" if counts["completed"] else "skipped"
        label = {"success": "执行完成", "partial": "部分完成", "failed": "执行失败", "skipped": "本轮无需处理"}[status]
        summary = "；".join(f"{name} {counts[key]}" for key, name in names)
        if isinstance(health, dict) and health.get("level") in {"warning", "critical"}:
            severity = "严重" if health["level"] == "critical" else "一般"
            summary += f"；队列{severity}告警"
        return status, f"图片镜像{label}：{summary}"
    if job_id == "lingxing_master_sync":
        if not isinstance(result, dict) or result.get("status") not in {"success", "partial"}:
            return "failed", "产品回灌未返回有效执行结果"
        status = result["status"]
        return status, ("产品已回灌，领星身份核验失败" if status == "partial" else _run_summary(result))
    if job_id == JOB_ID_OPS_OPENING_WEEKLY_SHORTFALL:
        if not isinstance(result, dict) or result.get("status") not in {"success", "partial", "failed", "skipped"}:
            return "failed", "开品差额提醒未返回有效执行结果"
        status = result["status"]
        label = {"success": "执行完成", "partial": "部分完成", "failed": "执行失败", "skipped": "未执行(跳过)"}[status]
        counts = "；".join(f"{name} {result.get(key, 0)}" for key, name in (
            ("sent", "已发送"), ("pending", "待发送"), ("unknown", "结果待核实"), ("blocked", "已阻止")))
        return ("failed" if status == "partial" else status), _short_message(f"{label}：{counts}")
    if job_id == JOB_ID_PUHUO_SUPPLY_TRACK and isinstance(result, dict):
        if result.get("status") == "no_data":
            return "skipped", "暂未更新：当天备货建议尚未生成，将在后续检查时重试"
        if result.get("skipped") == "already_done":
            return "skipped", "当天备货任务已更新成功，本次无需重复更新"
    if job_id == JOB_ID_ERP_PRODUCT_INFO_SYNC and isinstance(result, dict):
        status = result.get("status")
        if status in {"skipped", "failed"}:
            return status, _run_summary(result)
    if job_id in {"amz_business_orders_daily", "amz_business_orders_dispatch"} and isinstance(result, dict):
        if result.get("skipped"):
            return "skipped", _run_summary(result)
        failed = result.get("failed", 0)
        status = "partial" if failed and result.get("processed", 0) else "failed" if failed else "success"
        return status, _short_message(result.get("summary") or _run_summary(result))
    if job_id in {JOB_ID_AMZ_LISTING_WEEKLY_SCAN, JOB_ID_AMZ_LISTING_WEEKLY_NOTIFY,
                   "amz_listing_growth_scan", "amz_listing_growth_notify",
                   "amz_listing_weekly_test_dispatch", "amz_listing_weekly_retry"} and isinstance(result, dict):
        if result.get("skipped"):
            return "skipped", _run_summary(result)
        return ("failed" if result.get("failed") else "partial" if result.get("waiting") else "success"), _short_message(result.get("summary") or "执行完成")
    
    if job_id in {'supplier_catalog_auto_refresh', 'purchase_negotiation_auto_refresh'} and isinstance(result, dict):
        return result.get('status', 'success'), _short_message(result.get('message') or _run_summary(result))
    if job_id in {JOB_ID_ATTENDANCE_BI_DAILY_SYNC, JOB_ID_ATTENDANCE_BI_MORNING_SYNC}:
        if isinstance(result, dict) and result.get("status") == "skipped":
            return "skipped", f"未执行(跳过):{result.get('error_code') or 'skipped'}"
    return "success", _run_summary(result)


def record_scheduler_run_start(
    db: Session,
    job_id: str,
    *,
    details: Optional[Dict[str, Any]] = None,
) -> int:
    row = SchedulerJobRunLog(
        job_id=job_id,
        status="running",
        started_at=datetime.now(),
        details_json=json.dumps(details or {}, ensure_ascii=False, default=str),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    from log_viewer.telemetry import log_job
    log_job("started", job_id, row.id)
    return int(row.id)


def record_scheduler_run_finish(
    db: Session,
    run_id: int,
    *,
    status: str,
    message: str = "",
    details: Optional[Dict[str, Any]] = None,
) -> None:
    row = db.query(SchedulerJobRunLog).filter(SchedulerJobRunLog.id == run_id).first()
    if row is None:
        return
    finished_at = datetime.now()
    row.status = status
    row.finished_at = finished_at
    if row.started_at:
        row.duration_ms = max(0, int((finished_at - row.started_at).total_seconds() * 1000))
    row.message = _short_message(message)
    if details is not None:
        row.details_json = json.dumps(details, ensure_ascii=False, default=str)
    observed_job, observed_duration = row.job_id, row.duration_ms
    db.commit()
    from log_viewer.telemetry import log_job
    log_job("finished", observed_job, run_id, status=status,
            duration_ms=observed_duration, details=details)


def _start_global_run_log(job_id: str) -> Optional[int]:
    db = _open_global_session()
    if db is None:
        return None
    try:
        return record_scheduler_run_start(db, job_id)
    except Exception as exc:
        db.rollback()
        print(f"[scheduler] job={job_id} run log start failed (ignored): {exc}")
        return None
    finally:
        db.close()


def _finish_global_run_log(
    job_id: str,
    run_id: Optional[int],
    *,
    status: str,
    message: str = "",
    details: Optional[Dict[str, Any]] = None,
) -> None:
    if run_id is None:
        return
    db = _open_global_session()
    if db is None:
        return
    try:
        record_scheduler_run_finish(db, run_id, status=status, message=message, details=details)
    except Exception as exc:
        db.rollback()
        print(f"[scheduler] job={job_id} run log finish failed (ignored): {exc}")
    finally:
        db.close()


def _with_sql_context(job_id: str, func: Callable) -> Callable:
    """执行期间给慢 SQL 打上 `job:<job_id>` 标签,结束后还原。

    🔴 **必须 reset。** APScheduler 的同步任务跑在**复用的**线程池线程上,
    contextvars 不随任务自动隔离 —— 不还原就会让下一个任务顶着上一个的标签,
    把慢 SQL 归因指到无辜的 job 上,比没有标签更糟。
    """
    from log_viewer.slow_query import reset_sql_context, set_sql_context

    if inspect.iscoroutinefunction(func):
        @functools.wraps(func)
        async def _async(*args, **kwargs):
            token = set_sql_context(f"job:{job_id}")
            try:
                return await func(*args, **kwargs)
            finally:
                reset_sql_context(token)

        return _async

    @functools.wraps(func)
    def _sync(*args, **kwargs):
        token = set_sql_context(f"job:{job_id}")
        try:
            return func(*args, **kwargs)
        finally:
            reset_sql_context(token)

    return _sync


def _guard_job(job_id: str, func: Callable):
    if inspect.iscoroutinefunction(func):
        async def _wrapped(*args, **kwargs):
            db = _open_global_session()
            try:
                if not resolve_job_setting(db, job_id).enabled:
                    print(f"[scheduler] job={job_id} disabled, skip")
                    return None
            finally:
                if db is not None:
                    db.close()
            run_id = _start_global_run_log(job_id)
            try:
                result = await func(*args, **kwargs)
            except Exception as exc:
                _finish_global_run_log(
                    job_id,
                    run_id,
                    status="failed",
                    message=str(exc),
                    details={"error_type": exc.__class__.__name__},
                )
                raise
            status, message = _completed_run_result(job_id, result)
            _finish_global_run_log(
                job_id,
                run_id,
                status=status,
                message=message,
                details=result if isinstance(result, dict) else None,
            )
            return result

        return _with_sql_context(job_id, _wrapped)

    def _wrapped(*args, **kwargs):
        db = _open_global_session()
        try:
            if not resolve_job_setting(db, job_id).enabled:
                print(f"[scheduler] job={job_id} disabled, skip")
                return None
        finally:
            if db is not None:
                db.close()
        run_id = _start_global_run_log(job_id)
        try:
            result = func(*args, **kwargs)
        except Exception as exc:
            _finish_global_run_log(
                job_id,
                run_id,
                status="failed",
                message=str(exc),
                details={"error_type": exc.__class__.__name__},
            )
            raise
        status, message = _completed_run_result(job_id, result)
        _finish_global_run_log(
            job_id,
            run_id,
            status=status,
            message=message,
            details=result if isinstance(result, dict) else None,
        )
        return result

    return _with_sql_context(job_id, _wrapped)


class ManualRunBusy(Exception):
    """该任务已有一次执行在跑(scheduler 定时或别人手动),拒绝重复触发。"""




MANUAL_RUN_BUSY_WINDOW_SECONDS = 600


def _manual_job_func(job_id: str) -> Callable[[], Any]:
    """手动触发白名单:job_id → job 函数(惰性导入)。

    只放行幂等 upsert 的同步类任务(与 registry 的 manual_trigger 标记一一对应);
    新增任务时两边同时加。
    """
    if job_id == JOB_ID_ATTENDANCE_BI_DAILY_SYNC:
        from attendance_bi.sync import run_attendance_sync

        return run_attendance_sync
    if job_id == JOB_ID_ERP_PURCHASE_PLANS_INCREMENTAL:
        from erp_purchase_plans.scheduler_job import run_incremental_sync_job

        return run_incremental_sync_job
    if job_id == JOB_ID_ERP_PRODUCT_INFO_SYNC:
        from erp_product_info.scheduler_job import run_sync_job

        return run_sync_job
    if job_id == JOB_ID_ERP_PURCHASE_ORDERS_INCREMENTAL:
        from erp_purchase_orders.scheduler_job import run_incremental_sync_job

        return run_incremental_sync_job
    if job_id == JOB_ID_PURCHASE_PLAN_SHEET_SYNC:
        from purchase_plan_sheet.job import run_sync_job

        return run_sync_job
    if job_id == JOB_ID_CLEARANCE_APPROVAL_SYNC:
        from procurement_clearance.approval_job import run_sync_job

        return run_sync_job
    if job_id == JOB_ID_CLEARANCE_BI_WEEKLY_SNAPSHOT:
        from clearance_bi.collector import run_weekly_snapshot_job

        return run_weekly_snapshot_job
    if job_id == JOB_ID_PUHUO_SUPPLY_TRACK:
        from restock_board.supply_jobs import run_manual_job

        return run_manual_job
    if job_id == JOB_ID_RESTOCK_CHAIN_DAILY:
        from restock_chain.jobs import run_manual_job

        return run_manual_job
    raise KeyError(job_id)


def trigger_job_manually(
    db: Session,
    job_id: str,
    *,
    triggered_by_name: str = "",
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    definition = get_job_definition(job_id)  
    if not definition.manual_trigger:
        raise ValueError("该任务不支持手动触发")
    func = _manual_job_func(job_id)

    threshold = datetime.now() - timedelta(seconds=MANUAL_RUN_BUSY_WINDOW_SECONDS)
    busy = (
        db.query(SchedulerJobRunLog)
        .filter(
            SchedulerJobRunLog.job_id == job_id,
            SchedulerJobRunLog.status == "running",
            SchedulerJobRunLog.started_at >= threshold,
        )
        .first()
    )
    if busy is not None:
        raise ManualRunBusy("该任务正在执行中,等本次跑完再触发")

    run_id = record_scheduler_run_start(
        db, job_id, details={"trigger": "manual", "triggered_by": triggered_by_name}
    )

    def _run() -> None:
        try:
            result = func()
        except Exception as exc:
            _finish_global_run_log(
                job_id,
                run_id,
                status="failed",
                message=str(exc),
                details={
                    "trigger": "manual",
                    "triggered_by": triggered_by_name,
                    "error_type": exc.__class__.__name__,
                },
            )
            return
        details = dict(result) if isinstance(result, dict) else {}
        details["trigger"] = "manual"
        details["triggered_by"] = triggered_by_name
        status, message = _completed_run_result(job_id, result)
        _finish_global_run_log(
            job_id,
            run_id,
            status=status,
            message=message,
            details=details,
        )

    threading.Thread(target=_run, name=f"manual-run-{job_id}", daemon=True).start()
    return {"ok": True, "job_id": job_id, "run_id": run_id}


def register_managed_job(
    scheduler,
    definition: ManagedJobDefinition,
    func: Callable,
    *,
    db: Optional[Session] = None,
    startup: bool = True,
    quiet: bool = False,
) -> Optional[ResolvedJobSetting]:
    own_db = db is None
    if db is None:
        db = _open_global_session()
    try:
        setting = resolve_job_setting(db, definition.job_id)
    finally:
        if own_db and db is not None:
            db.close()

    if not setting.enabled:
        existing = scheduler.get_job(definition.job_id) if hasattr(scheduler, "get_job") else None
        if existing is not None and hasattr(scheduler, "remove_job"):
            scheduler.remove_job(definition.job_id)
        _registered_job_signatures.pop(definition.job_id, None)
        if not quiet:
            print(f"[scheduler] job={definition.job_id} disabled")
        return setting

    signature = _job_registration_signature(definition, setting)
    existing = scheduler.get_job(definition.job_id) if hasattr(scheduler, "get_job") else None
    if (
        existing is not None
        and not startup
        and _registered_job_signatures.get(definition.job_id) == signature
    ):
        if not quiet:
            print(f"[scheduler] job={definition.job_id} unchanged")
        return setting

    kwargs = {
        "trigger": _build_trigger(setting),
        "id": definition.job_id,
        "name": definition.name,
        "replace_existing": True,
        "max_instances": definition.max_instances,
        "coalesce": definition.coalesce,
    }
    if definition.misfire_grace_time is not None:
        kwargs["misfire_grace_time"] = definition.misfire_grace_time
    if startup and setting.run_on_startup:
        kwargs["next_run_time"] = datetime.now(CN_TZ)

    scheduler.add_job(_guard_job(definition.job_id, func), **kwargs)
    _registered_job_signatures[definition.job_id] = signature
    if not quiet:
        print(f"[scheduler] job={definition.job_id} registered")
    return setting


def snapshot_runtime_status(scheduler) -> None:
    """scheduler 进程把当前 job 注册情况 + 心跳写进 DB,供 web 进程跨进程读取。"""
    db = _open_global_session()
    if db is None:
        return
    try:
        now = datetime.now()
        for definition in get_job_definitions():
            job = scheduler.get_job(definition.job_id) if scheduler else None
            row = (
                db.query(SchedulerRuntimeStatus)
                .filter(SchedulerRuntimeStatus.job_id == definition.job_id)
                .first()
            )
            if row is None:
                row = SchedulerRuntimeStatus(job_id=definition.job_id)
                db.add(row)
            row.registered = job is not None
            row.next_run_iso = (
                job.next_run_time.isoformat() if job and job.next_run_time else None
            )
            row.updated_at = now
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"[scheduler] runtime snapshot failed (ignored): {exc}")
    finally:
        db.close()


def _get_in_process_scheduler():
    """单进程(python main.py)下本进程内的 APScheduler;web worker 下为 None。"""
    try:
        from scheduler import get_scheduler

        return get_scheduler()
    except Exception:
        return None


def _load_runtime_snapshot(db: Optional[Session]) -> Dict[str, SchedulerRuntimeStatus]:
    if db is None:
        return {}
    try:
        rows = db.query(SchedulerRuntimeStatus).all()
    except Exception:
        return {}
    return {row.job_id: row for row in rows}


def _runtime_from_snapshot(
    job_id: str, snapshot: Dict[str, SchedulerRuntimeStatus], now: datetime
) -> Dict[str, Any]:
    row = snapshot.get(job_id)
    if row is None or row.updated_at is None:
        return {"registered": False, "next_run_time": None}
    if (now - row.updated_at).total_seconds() > RUNTIME_STALE_SECONDS:
        
        return {"registered": False, "next_run_time": None}
    return {"registered": bool(row.registered), "next_run_time": row.next_run_iso}


def _runtime_state(
    job_id: str,
    *,
    in_process,
    snapshot: Dict[str, SchedulerRuntimeStatus],
    now: datetime,
) -> Dict[str, Any]:
    if in_process is not None:
        try:
            job = in_process.get_job(job_id)
            return {
                "registered": job is not None,
                "next_run_time": job.next_run_time.isoformat() if job and job.next_run_time else None,
            }
        except Exception:
            return {"registered": False, "next_run_time": None}
    return _runtime_from_snapshot(job_id, snapshot, now)


def list_scheduler_jobs(db: Session) -> List[Dict[str, Any]]:
    in_process = _get_in_process_scheduler()
    now = datetime.now()
    snapshot = {} if in_process is not None else _load_runtime_snapshot(db)
    rows: List[Dict[str, Any]] = []
    for definition in get_job_definitions():
        setting = resolve_job_setting(db, definition.job_id)
        rows.append(
            {
                "definition": asdict(definition),
                "setting": asdict(setting),
                "runtime": _runtime_state(
                    definition.job_id, in_process=in_process, snapshot=snapshot, now=now
                ),
            }
        )
    return rows


def list_scheduler_run_logs(db: Session, job_id: str, *, limit: int = 20) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit), 100))
    rows = (
        db.query(SchedulerJobRunLog)
        .filter(SchedulerJobRunLog.job_id == job_id)
        .order_by(SchedulerJobRunLog.started_at.desc(), SchedulerJobRunLog.id.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": row.id,
            "job_id": row.job_id,
            "status": row.status,
            "started_at": row.started_at.isoformat() if row.started_at else None,
            "finished_at": row.finished_at.isoformat() if row.finished_at else None,
            "duration_ms": row.duration_ms,
            "message": row.message or "",
            "details": _parse_json(row.details_json or "{}", {}),
        }
        for row in rows
    ]


def _latest_heartbeat(db: Optional[Session]) -> Optional[datetime]:
    if db is None:
        return None
    try:
        return db.query(func.max(SchedulerRuntimeStatus.updated_at)).scalar()
    except Exception:
        return None


def scheduler_summary(db: Optional[Session] = None) -> Dict[str, Any]:
    try:
        in_process = _get_in_process_scheduler()
        running = bool(in_process and in_process.running)
    except Exception:
        running = False

    if running:
        scheduler_alive = True
        last_heartbeat = None
    else:
        last_beat = _latest_heartbeat(db)
        last_heartbeat = last_beat.isoformat() if last_beat else None
        scheduler_alive = bool(
            last_beat and (datetime.now() - last_beat).total_seconds() <= RUNTIME_STALE_SECONDS
        )

    return {
        "process_role": os.environ.get("PORTAL_PROCESS_ROLE") or "",
        "scheduler_running_in_this_process": running,
        "scheduler_alive": scheduler_alive,
        "last_heartbeat": last_heartbeat,
        "reload_interval_seconds": 60,
    }


def build_product_ops_diagnostics(db: Session, products: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    rows = [dict(row) for row in products if str(row.get("sku") or "").strip()]
    existing_skus = {
        sku
        for (sku,) in db.query(ProductOpsAiSkuState.sku).all()
    }
    status_counts = {
        status or "unknown": int(count)
        for status, count in (
            db.query(ProductOpsAiSkuState.status, func.count(ProductOpsAiSkuState.id))
            .group_by(ProductOpsAiSkuState.status)
            .all()
        )
    }
    state_empty = len(existing_skus) == 0
    if state_empty:
        new_rows: List[Dict[str, Any]] = []
        baseline_pending_count = len(rows)
    else:
        new_rows = [row for row in rows if row.get("sku") not in existing_skus]
        baseline_pending_count = 0

    ready_new_count = 0
    waiting_new_count = 0
    for row in new_rows:
        built = build_auto_generation_input(row)
        if built.missing:
            waiting_new_count += 1
        else:
            ready_new_count += 1

    next_queued = (
        db.query(ProductOpsAiSkuState)
        .filter(ProductOpsAiSkuState.status == "queued")
        .order_by(ProductOpsAiSkuState.auto_queued_at.asc(), ProductOpsAiSkuState.id.asc())
        .first()
    )
    latest_source = rows[0] if rows else {}
    return {
        "source_product_count": len(rows),
        "state_total": len(existing_skus),
        "state_empty": state_empty,
        "status_counts": status_counts,
        "baseline_pending_count": baseline_pending_count,
        "new_sku_count": len(new_rows),
        "ready_new_count": ready_new_count,
        "waiting_new_count": waiting_new_count,
        "new_sku_sample": [str(row.get("sku")) for row in new_rows[:20]],
        "next_queued_sku": next_queued.sku if next_queued else None,
        "latest_source_sku": latest_source.get("sku"),
        "latest_source_product_name": latest_source.get("product_name"),
    }


def load_product_ops_diagnostics(db: Session) -> Dict[str, Any]:
    from product_ops import queries
    from product_ops.mwkj import get_mwkj_engine

    with get_mwkj_engine().connect() as conn:
        products = queries.query_ai_scan_products(conn)
    return build_product_ops_diagnostics(db, products)


def _parse_json(value: str, fallback: Any) -> Any:
    try:
        parsed = json.loads(value or "")
    except Exception:
        return fallback
    return parsed if parsed is not None else fallback


def _auto_image_set_payload(row: ProductOpsAiImageSet) -> Dict[str, Any]:
    images_raw = _parse_json(row.images_json, [])
    images: List[Dict[str, Any]] = []
    if isinstance(images_raw, list):
        for im in images_raw:
            if not isinstance(im, dict):
                continue
            role = im.get("role") or ""
            ok = bool(im.get("ok"))
            images.append(
                {
                    "role": role,
                    "ok": ok,
                    "filename": im.get("filename") or "",
                    "size": int(im.get("size") or 0),
                    "error": im.get("error"),
                    "url": (
                        f"/api/admin/scheduler/product-ops/auto-image-history/{row.id}/images/{role}"
                        if ok and role
                        else None
                    ),
                }
            )
    input_snapshot = _parse_json(row.input_snapshot_json, {})
    prompts = _parse_json(row.prompts_json, [])
    return {
        "id": row.id,
        "sku": row.sku,
        "version": row.version,
        "drawdevHistoryId": row.drawdev_history_id,
        "source": row.source,
        "status": row.status,
        "decision": row.decision,
        "inputSnapshot": input_snapshot if isinstance(input_snapshot, dict) else {},
        "prompts": prompts if isinstance(prompts, list) else [],
        "images": images,
        "imagesOk": int(row.images_ok or 0),
        "imagesTotal": int(row.images_total or 0),
        "decisionByName": row.decision_by_name or "",
        "decidedAt": row.decided_at.isoformat() if row.decided_at else None,
        "errorMessage": row.error_message or "",
        "createdAt": row.created_at.isoformat() if row.created_at else None,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
    }


_GENERATION_FINAL_STATUSES = ("succeeded", "failed", "cancelled")
_BED_UPLOAD_DEFAULT_STATUSES = ("running", "pending", "partial_failed", "failed")
_product_ops_bed_upload_schema_ensured = False


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _ensure_product_ops_bed_upload_schema(db: Session) -> tuple[bool, str]:
    global _product_ops_bed_upload_schema_ensured
    if _product_ops_bed_upload_schema_ensured:
        return True, ""
    try:
        from product_ops.migrate import ensure_product_ops_ai_bed_upload_columns

        ensure_product_ops_ai_bed_upload_columns(db.get_bind())
        _product_ops_bed_upload_schema_ensured = True
        return True, ""
    except Exception as exc:
        return False, str(exc)


def _generation_job_positions(db: Session) -> Dict[int, int]:
    queued = (
        db.query(ProductOpsAiGenerationJob.id)
        .filter(ProductOpsAiGenerationJob.status == "queued")
        .order_by(
            ProductOpsAiGenerationJob.priority.asc(),
            ProductOpsAiGenerationJob.created_at.asc(),
            ProductOpsAiGenerationJob.id.asc(),
        )
        .all()
    )
    return {int(job_id): idx for idx, (job_id,) in enumerate(queued, start=1)}


def _generation_job_payload(row: ProductOpsAiGenerationJob, position: int) -> Dict[str, Any]:
    return {
        "id": int(row.id),
        "sku": row.sku,
        "source": row.source,
        "priority": int(row.priority or 0),
        "status": row.status,
        "position": int(position or 0),
        "requestedById": int(row.requested_by_id) if row.requested_by_id is not None else None,
        "requestedByName": row.requested_by_name or "",
        "leaseOwner": row.lease_owner or "",
        "leaseExpiresAt": _iso(row.lease_expires_at),
        "attempts": int(row.attempts or 0),
        "errorMessage": row.error_message or "",
        "createdAt": _iso(row.created_at),
        "startedAt": _iso(row.started_at),
        "finishedAt": _iso(row.finished_at),
        "updatedAt": _iso(row.updated_at),
    }


def _ai_generation_jobs_union():
    
    is_vnext = drawdev_engine_clause(PromptGenJob.input_snapshot_json, "vnext")
    product_ops_jobs = select(
        literal("product_ops").label("queue_type"),
        literal(LANE_SHARED).label("lane"),
        ProductOpsAiGenerationJob.id.label("job_id"),
        literal("Product Ops").label("business"),
        literal("product_ops_set").label("task_type"),
        literal("AI 套图").label("task_name"),
        ProductOpsAiGenerationJob.sku.label("target"),
        ProductOpsAiGenerationJob.source.label("source"),
        ProductOpsAiGenerationJob.priority.label("priority"),
        ProductOpsAiGenerationJob.status.label("status"),
        ProductOpsAiGenerationJob.requested_by_id.label("requested_by_id"),
        ProductOpsAiGenerationJob.requested_by_name.label("requested_by_name"),
        ProductOpsAiGenerationJob.lease_owner.label("lease_owner"),
        ProductOpsAiGenerationJob.lease_expires_at.label("lease_expires_at"),
        ProductOpsAiGenerationJob.attempts.label("attempts"),
        ProductOpsAiGenerationJob.error_message.label("error_message"),
        ProductOpsAiGenerationJob.created_at.label("created_at"),
        ProductOpsAiGenerationJob.started_at.label("started_at"),
        ProductOpsAiGenerationJob.finished_at.label("finished_at"),
        ProductOpsAiGenerationJob.updated_at.label("updated_at"),
    )
    prompt_jobs = select(
        literal("prompt_gen").label("queue_type"),
        case((is_vnext, LANE_VNEXT), else_=LANE_SHARED).label("lane"),
        PromptGenJob.id.label("job_id"),
        literal("Prompt Gen").label("business"),
        PromptGenJob.job_type.label("task_type"),
        case(
            (PromptGenJob.job_type == "drawdev_prompts", "提示词生成"),
            (PromptGenJob.job_type == "drawdev_images", "图片生成"),
            (is_vnext, "套图直出 测试版"),
            (PromptGenJob.job_type == "drawdev_full", "套图直出"),
            else_=PromptGenJob.job_type,
        ).label("task_name"),
        literal("DrawDev").label("target"),
        literal("manual").label("source"),
        literal(PRIORITY_MANUAL).label("priority"),
        PromptGenJob.status.label("status"),
        PromptGenJob.requested_by_id.label("requested_by_id"),
        PromptGenJob.requested_by_name.label("requested_by_name"),
        PromptGenJob.lease_owner.label("lease_owner"),
        PromptGenJob.lease_expires_at.label("lease_expires_at"),
        PromptGenJob.attempts.label("attempts"),
        PromptGenJob.error_message.label("error_message"),
        PromptGenJob.created_at.label("created_at"),
        PromptGenJob.started_at.label("started_at"),
        PromptGenJob.finished_at.label("finished_at"),
        PromptGenJob.updated_at.label("updated_at"),
    )
    return union_all(product_ops_jobs, prompt_jobs).subquery("ai_generation_jobs")


def _ai_generation_job_payload(row, positions: Dict[tuple[str, int], int]) -> Dict[str, Any]:
    queue_type = str(row["queue_type"])
    job_id = int(row["job_id"])
    return {
        "queueType": queue_type,
        "id": job_id,
        "business": row["business"],
        "taskType": row["task_type"],
        "taskName": row["task_name"],
        "target": row["target"],
        "source": row["source"],
        "priority": int(row["priority"] or 0),
        "status": row["status"],
        "position": int(positions.get((queue_type, job_id), 0)),
        "requestedById": int(row["requested_by_id"]) if row["requested_by_id"] is not None else None,
        "requestedByName": row["requested_by_name"] or "",
        "leaseOwner": row["lease_owner"] or "",
        "leaseExpiresAt": _iso(row["lease_expires_at"]),
        "attempts": int(row["attempts"] or 0),
        "errorMessage": row["error_message"] or "",
        "createdAt": _iso(row["created_at"]),
        "startedAt": _iso(row["started_at"]),
        "finishedAt": _iso(row["finished_at"]),
        "updatedAt": _iso(row["updated_at"]),
    }


def build_ai_generation_jobs(
    db: Session,
    *,
    status: str = "",
    source: str = "",
    queue_type: str = "",
    search: str = "",
    page: int = 1,
    size: int = 50,
) -> Dict[str, Any]:
    """Merged admin projection for the two business-owned generation queues."""
    page = max(1, int(page))
    size = max(1, min(int(size), 200))
    jobs = _ai_generation_jobs_union()

    def grouped_counts(column) -> Dict[str, int]:
        rows = db.execute(
            select(column, func.count()).select_from(jobs).group_by(column)
        ).all()
        return {str(key or "unknown"): int(count) for key, count in rows}

    status_counts = grouped_counts(jobs.c.status)
    source_counts = grouped_counts(jobs.c.source)
    queue_type_counts = grouped_counts(jobs.c.queue_type)

    
    next_job = db.execute(
        select(jobs)
        .where(jobs.c.status == "queued", jobs.c.lane == LANE_SHARED)
        .order_by(
            jobs.c.priority.asc(),
            jobs.c.created_at.asc(),
            jobs.c.queue_type.asc(),
            jobs.c.job_id.asc(),
        )
        .limit(1)
    ).mappings().first()
    running_job = db.execute(
        select(jobs)
        .where(jobs.c.status == "running", jobs.c.lane == LANE_SHARED)
        .order_by(jobs.c.started_at.asc(), jobs.c.queue_type.asc(), jobs.c.job_id.asc())
        .limit(1)
    ).mappings().first()

    conditions = []
    status = (status or "").strip()
    source = (source or "").strip()
    queue_type = (queue_type or "").strip()
    search = (search or "").strip()
    if status:
        conditions.append(jobs.c.status == status)
    if source:
        conditions.append(jobs.c.source == source)
    if queue_type:
        conditions.append(jobs.c.queue_type == queue_type)
    if search:
        pattern = f"%{search}%"
        conditions.append(
            or_(
                jobs.c.target.ilike(pattern),
                jobs.c.task_type.ilike(pattern),
                jobs.c.task_name.ilike(pattern),
                jobs.c.requested_by_name.ilike(pattern),
            )
        )

    total = int(
        db.execute(
            select(func.count()).select_from(jobs).where(*conditions)
        ).scalar_one()
    )
    status_rank = case(
        (jobs.c.status == "running", 0),
        (jobs.c.status == "queued", 1),
        (jobs.c.status == "failed", 2),
        (jobs.c.status == "cancelled", 3),
        else_=4,
    )
    active_priority = case(
        (jobs.c.status.in_(("running", "queued")), jobs.c.priority),
        else_=0,
    )
    active_created_at = case(
        (jobs.c.status.in_(("running", "queued")), jobs.c.created_at),
        else_=None,
    )
    final_created_at = case(
        (jobs.c.status.in_(_GENERATION_FINAL_STATUSES), jobs.c.created_at),
        else_=None,
    )
    rows = db.execute(
        select(jobs)
        .where(*conditions)
        .order_by(
            status_rank.asc(),
            active_priority.asc(),
            active_created_at.asc(),
            final_created_at.desc(),
            jobs.c.queue_type.asc(),
            jobs.c.job_id.asc(),
        )
        .offset((page - 1) * size)
        .limit(size)
    ).mappings().all()
    positions = {
        (queue_type, job_id): position
        for queue_type in (QUEUE_PRODUCT_OPS, QUEUE_PROMPT_GEN)
        for job_id, position in queue_positions(db, queue_type).items()
    }

    def label(row) -> Optional[str]:
        return f"{row['task_name']} · {row['target']}" if row else None

    return {
        "rows": [_ai_generation_job_payload(row, positions) for row in rows],
        "total": total,
        "page": page,
        "size": size,
        "positionScope": "business",
        "summary": {
            "statusCounts": status_counts,
            "sourceCounts": source_counts,
            "queueTypeCounts": queue_type_counts,
            "nextQueueType": next_job["queue_type"] if next_job else None,
            "nextJobId": int(next_job["job_id"]) if next_job else None,
            "nextLabel": label(next_job),
            "runningQueueType": running_job["queue_type"] if running_job else None,
            "runningJobId": int(running_job["job_id"]) if running_job else None,
            "runningLabel": label(running_job),
        },
    }


def build_product_ops_generation_jobs(
    db: Session,
    *,
    status: str = "",
    source: str = "",
    search: str = "",
    page: int = 1,
    size: int = 50,
) -> Dict[str, Any]:
    """Unified AI generation execution queue view for the admin console."""
    page = max(1, int(page))
    size = max(1, min(int(size), 200))

    status_counts = {
        status_key or "unknown": int(count)
        for status_key, count in (
            db.query(ProductOpsAiGenerationJob.status, func.count(ProductOpsAiGenerationJob.id))
            .group_by(ProductOpsAiGenerationJob.status)
            .all()
        )
    }
    source_counts = {
        source_key or "unknown": int(count)
        for source_key, count in (
            db.query(ProductOpsAiGenerationJob.source, func.count(ProductOpsAiGenerationJob.id))
            .group_by(ProductOpsAiGenerationJob.source)
            .all()
        )
    }
    next_job = (
        db.query(ProductOpsAiGenerationJob)
        .filter(ProductOpsAiGenerationJob.status == "queued")
        .order_by(
            ProductOpsAiGenerationJob.priority.asc(),
            ProductOpsAiGenerationJob.created_at.asc(),
            ProductOpsAiGenerationJob.id.asc(),
        )
        .first()
    )
    running_job = (
        db.query(ProductOpsAiGenerationJob)
        .filter(ProductOpsAiGenerationJob.status == "running")
        .order_by(ProductOpsAiGenerationJob.started_at.asc(), ProductOpsAiGenerationJob.id.asc())
        .first()
    )

    query = db.query(ProductOpsAiGenerationJob)
    status = (status or "").strip()
    source = (source or "").strip()
    search = (search or "").strip()
    if status:
        query = query.filter(ProductOpsAiGenerationJob.status == status)
    if source:
        query = query.filter(ProductOpsAiGenerationJob.source == source)
    if search:
        query = query.filter(ProductOpsAiGenerationJob.sku.ilike(f"%{search}%"))

    total = query.count()
    status_rank = case(
        (ProductOpsAiGenerationJob.status == "running", 0),
        (ProductOpsAiGenerationJob.status == "queued", 1),
        (ProductOpsAiGenerationJob.status == "failed", 2),
        (ProductOpsAiGenerationJob.status == "cancelled", 3),
        else_=4,
    )
    active_created_at = case(
        (
            ProductOpsAiGenerationJob.status.in_(("running", "queued")),
            ProductOpsAiGenerationJob.created_at,
        ),
        else_=None,
    )
    active_priority = case(
        (
            ProductOpsAiGenerationJob.status.in_(("running", "queued")),
            ProductOpsAiGenerationJob.priority,
        ),
        else_=0,
    )
    final_created_at = case(
        (
            ProductOpsAiGenerationJob.status.in_(_GENERATION_FINAL_STATUSES),
            ProductOpsAiGenerationJob.created_at,
        ),
        else_=None,
    )
    rows = (
        query.order_by(
            status_rank.asc(),
            active_priority.asc(),
            active_created_at.asc(),
            final_created_at.desc(),
            ProductOpsAiGenerationJob.id.asc(),
        )
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    positions = _generation_job_positions(db)
    return {
        "rows": [_generation_job_payload(row, positions.get(int(row.id), 0)) for row in rows],
        "total": total,
        "page": page,
        "size": size,
        "summary": {
            "statusCounts": status_counts,
            "sourceCounts": source_counts,
            "nextJobId": int(next_job.id) if next_job else None,
            "nextSku": next_job.sku if next_job else None,
            "runningJobId": int(running_job.id) if running_job else None,
            "runningSku": running_job.sku if running_job else None,
        },
    }


def _bed_upload_payload(row: ProductOpsAiImageSet) -> Dict[str, Any]:
    return {
        "id": int(row.id),
        "sku": row.sku,
        "version": int(row.version or 0),
        "drawdevHistoryId": int(row.drawdev_history_id) if row.drawdev_history_id else None,
        "source": row.source or "",
        "imageSetStatus": row.status or "",
        "status": row.bed_status or "",
        "attempts": int(row.bed_attempts or 0),
        "uploadedCount": int(row.bed_uploaded_count or 0),
        "totalCount": int(row.bed_total_count or 0),
        "imagesOk": int(row.images_ok or 0),
        "imagesTotal": int(row.images_total or 0),
        "error": row.bed_error or "",
        "leaseOwner": row.bed_lease_owner or "",
        "queuedAt": _iso(row.bed_queued_at),
        "startedAt": _iso(row.bed_started_at),
        "finishedAt": _iso(row.bed_finished_at),
        "leaseExpiresAt": _iso(row.bed_lease_expires_at),
        "createdAt": _iso(row.created_at),
        "updatedAt": _iso(row.updated_at),
    }


def build_product_ops_bed_upload_queue(
    db: Session,
    *,
    status: str = "",
    source: str = "",
    search: str = "",
    page: int = 1,
    size: int = 50,
) -> Dict[str, Any]:
    """Read-only image-bed upload queue for Product Ops AI image sets."""
    page = max(1, int(page))
    size = max(1, min(int(size), 200))
    schema_ready, schema_error = _ensure_product_ops_bed_upload_schema(db)
    if not schema_ready:
        return {
            "rows": [],
            "total": 0,
            "page": page,
            "size": size,
            "schemaReady": False,
            "schemaError": schema_error,
            "summary": {
                "statusCounts": {},
                "sourceCounts": {},
                "nextSetId": None,
                "nextSku": None,
                "runningSetId": None,
                "runningSku": None,
            },
        }

    status_counts = {
        status_key or "unknown": int(count)
        for status_key, count in (
            db.query(ProductOpsAiImageSet.bed_status, func.count(ProductOpsAiImageSet.id))
            .group_by(ProductOpsAiImageSet.bed_status)
            .all()
        )
    }
    source_counts = {
        source_key or "unknown": int(count)
        for source_key, count in (
            db.query(ProductOpsAiImageSet.source, func.count(ProductOpsAiImageSet.id))
            .filter(ProductOpsAiImageSet.bed_status != "")
            .group_by(ProductOpsAiImageSet.source)
            .all()
        )
    }
    next_set = (
        db.query(ProductOpsAiImageSet)
        .filter(ProductOpsAiImageSet.bed_status == "pending")
        .order_by(ProductOpsAiImageSet.bed_queued_at.asc(), ProductOpsAiImageSet.id.asc())
        .first()
    )
    running_set = (
        db.query(ProductOpsAiImageSet)
        .filter(ProductOpsAiImageSet.bed_status == "running")
        .order_by(ProductOpsAiImageSet.bed_started_at.asc(), ProductOpsAiImageSet.id.asc())
        .first()
    )

    query = db.query(ProductOpsAiImageSet)
    status = (status or "").strip()
    source = (source or "").strip()
    search = (search or "").strip()
    if status and status != "all":
        query = query.filter(ProductOpsAiImageSet.bed_status == status)
    elif status != "all":
        query = query.filter(ProductOpsAiImageSet.bed_status.in_(_BED_UPLOAD_DEFAULT_STATUSES))
    if source:
        query = query.filter(ProductOpsAiImageSet.source == source)
    if search:
        query = query.filter(ProductOpsAiImageSet.sku.ilike(f"%{search}%"))

    total = query.count()
    status_rank = case(
        (ProductOpsAiImageSet.bed_status == "running", 0),
        (ProductOpsAiImageSet.bed_status == "pending", 1),
        (ProductOpsAiImageSet.bed_status == "partial_failed", 2),
        (ProductOpsAiImageSet.bed_status == "failed", 3),
        (ProductOpsAiImageSet.bed_status == "succeeded", 4),
        else_=5,
    )
    rows = (
        query.order_by(
            status_rank.asc(),
            ProductOpsAiImageSet.bed_queued_at.asc(),
            ProductOpsAiImageSet.created_at.desc(),
            ProductOpsAiImageSet.id.asc(),
        )
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    return {
        "rows": [_bed_upload_payload(row) for row in rows],
        "total": total,
        "page": page,
        "size": size,
        "schemaReady": True,
        "schemaError": "",
        "summary": {
            "statusCounts": status_counts,
            "sourceCounts": source_counts,
            "nextSetId": int(next_set.id) if next_set else None,
            "nextSku": next_set.sku if next_set else None,
            "runningSetId": int(running_set.id) if running_set else None,
            "runningSku": running_set.sku if running_set else None,
        },
    }




_QUEUE_VIEW_STATUSES = (
    STATE_QUEUED,
    STATE_WAITING_INPUT,
    STATE_GENERATING,
    STATE_FAILED,
    STATE_SKIPPED,
)






_QUEUE_ACTION_SOURCES = {
    "skip": {STATE_QUEUED, STATE_WAITING_INPUT, STATE_FAILED},
    "stop": {STATE_GENERATING},
    "unskip": {STATE_SKIPPED},
    "requeue": {STATE_FAILED, STATE_WAITING_INPUT},
}


def reconcile_product_ops_queue_to_baseline(db: Session, new_since: str) -> int:
    """基线往后调时,把「仍要作图但 confirmed_at 早于新基线」的 queued 行移出队列(置 skipped)。

    窄口径(用户定):只踢纯因基线右移而出局的,已撤回的(artwork_required≠1)不碰。
    mwkj 不可达时静默返回 0(改基线不因作图库抖动而失败)。
    """
    since = str(new_since or "").strip()
    if not since:
        return 0
    queued_skus = [
        sku
        for (sku,) in db.query(ProductOpsAiSkuState.sku)
        .filter(ProductOpsAiSkuState.status == STATE_QUEUED)
        .all()
    ]
    if not queued_skus:
        return 0
    try:
        from product_ops.mwkj import get_mwkj_engine
        from product_ops.queries import query_artwork_requested_before

        stale = query_artwork_requested_before(get_mwkj_engine(), since, queued_skus)
    except Exception:
        return 0
    if not stale:
        return 0
    now = datetime.now()
    n = (
        db.query(ProductOpsAiSkuState)
        .filter(
            ProductOpsAiSkuState.status == STATE_QUEUED,
            ProductOpsAiSkuState.sku.in_(stale),
        )
        .update(
            {
                ProductOpsAiSkuState.status: STATE_SKIPPED,
                ProductOpsAiSkuState.auto_queued_at: None,
                ProductOpsAiSkuState.last_error: "基线调整:早于新基线,移出队列",
                ProductOpsAiSkuState.last_error_at: now,
            },
            synchronize_session=False,
        )
    )
    if n:
        db.commit()
    return int(n)


def build_product_ops_queue(
    db: Session,
    *,
    status: str = "",
    search: str = "",
    page: int = 1,
    size: int = 50,
) -> Dict[str, Any]:
    """作图队列分页视图。status 空 → 默认在途集合;给单值 → 精确筛。FIFO(auto_queued_at)排序。"""
    page = max(1, int(page))
    size = max(1, min(int(size), 200))
    q = db.query(ProductOpsAiSkuState)
    status = (status or "").strip()
    if status:
        q = q.filter(ProductOpsAiSkuState.status == status)
    else:
        q = q.filter(ProductOpsAiSkuState.status.in_(_QUEUE_VIEW_STATUSES))
    search = (search or "").strip()
    if search:
        q = q.filter(ProductOpsAiSkuState.sku.ilike(f"%{search}%"))
    total = q.count()
    rows = (
        q.order_by(ProductOpsAiSkuState.auto_queued_at.asc(), ProductOpsAiSkuState.id.asc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )

    
    name_map: Dict[str, str] = {}
    page_skus = [r.sku for r in rows]
    if page_skus:
        try:
            from product_ops import queries
            from product_ops.mwkj import get_mwkj_engine

            enrich = queries.query_mwkj_ai_inputs(get_mwkj_engine(), page_skus)
            name_map = {sku: (info.get("product_name") or "") for sku, info in enrich.items()}
        except Exception as exc:
            print(f"[scheduler_admin] queue name enrich failed (ignored): {exc}")

    return {
        "rows": [
            {
                "sku": r.sku,
                "productName": name_map.get(r.sku) or "",
                "status": r.status,
                "latestSetId": r.latest_set_id,
                "autoQueuedAt": r.auto_queued_at.isoformat() if r.auto_queued_at else None,
                "autoStartedAt": r.auto_started_at.isoformat() if r.auto_started_at else None,
                "generationAttempts": int(r.generation_attempts or 0),
                "lastError": r.last_error or "",
                "createdAt": r.created_at.isoformat() if r.created_at else None,
                "updatedAt": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "size": size,
    }


def apply_product_ops_queue_action(
    db: Session, *, skus: List[str], action: str
) -> Dict[str, Any]:
    """批量队列操作。仅对处于允许源状态的行转移;返回 {changed, ineligible, not_found}。"""
    action = (action or "").strip()
    if action not in _QUEUE_ACTION_SOURCES:
        raise ValueError(f"action 仅支持 {sorted(_QUEUE_ACTION_SOURCES)}")
    clean = [s.strip() for s in (skus or []) if s and s.strip()]
    if not clean:
        return {"action": action, "changed": 0, "ineligible": 0, "not_found": 0}

    sources = _QUEUE_ACTION_SOURCES[action]
    target = STATE_SKIPPED if action in ("skip", "stop") else STATE_QUEUED
    rows = (
        db.query(ProductOpsAiSkuState)
        .filter(ProductOpsAiSkuState.sku.in_(clean))
        .all()
    )
    found = {r.sku for r in rows}
    now = datetime.now()
    changed = 0
    ineligible = 0
    for r in rows:
        if r.status in sources:
            r.status = target
            if action in ("skip", "stop"):
                r.auto_queued_at = None  
            else:
                r.auto_queued_at = now  
                r.last_error = ""
            changed += 1
        else:
            ineligible += 1
    not_found = len([s for s in clean if s not in found])
    if changed:
        db.commit()
    return {"action": action, "changed": changed, "ineligible": ineligible, "not_found": not_found}


def build_product_ops_auto_image_history(
    db: Session,
    *,
    limit: int = 20,
    offset: int = 0,
) -> Dict[str, Any]:
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    qry = db.query(ProductOpsAiImageSet).filter(ProductOpsAiImageSet.source == "auto")
    total = qry.count()
    rows = (
        qry.order_by(ProductOpsAiImageSet.created_at.desc(), ProductOpsAiImageSet.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {
        "items": [_auto_image_set_payload(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }
