"""See the collaboration README for environment and data scope."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import create_engine

from db_url import build_board_db_url
from auth.models import User
from portal.menu_access import require_menu

from .queries import (
    fetch_scheduler_summary,
    fetch_task_last_runs,
    fetch_task_runs,
)

router = APIRouter(prefix="/api/amz-scheduler-panel", tags=["亚马逊-任务监控"])




_business_engine = None


def _get_engine():
    global _business_engine
    if _business_engine is None:
        _business_engine = create_engine(
            build_board_db_url(charset=True), pool_pre_ping=True, pool_recycle=1800
        )
    return _business_engine




@router.get("/summary")
def summary(
    days: int = Query(30, ge=1, le=365),
    _: User = Depends(require_menu("amz")),
):
    """近 days 天运行统计:总次数 / success / failed / running / timeout 计数、
    近 24h 失败数、平均 duration_ms(只统计 success),外加"按天 运行数+失败数"序列供趋势图。
    """
    eng = _get_engine()
    with eng.connect() as conn:
        return fetch_scheduler_summary(conn, days)




@router.get("/list")
def list_tasks(
    days: int = Query(30, ge=1, le=365),
    _: User = Depends(require_menu("amz")),
):
    """每个 task_name 的末次运行(status/start_at/duration_ms/exit_code/source),
    近 days 天窗口,按末次 start_at 倒序。
    """
    eng = _get_engine()
    with eng.connect() as conn:
        return {"items": fetch_task_last_runs(conn, days), "days": days}




@router.get("/runs")
def runs(
    task: str = Query(..., min_length=1, max_length=80),
    limit: int = Query(50, ge=1, le=200),
    _: User = Depends(require_menu("amz")),
):
    """某任务运行历史(start_at/end_at/status/duration_ms/exit_code/error_msg),
    start_at 倒序,limit 默认 50(钳位 1~200)。
    """
    eng = _get_engine()
    with eng.connect() as conn:
        return {"task": task, "runs": fetch_task_runs(conn, task, limit)}
