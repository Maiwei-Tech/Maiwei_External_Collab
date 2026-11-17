"""Authenticated read-only endpoints. Never accept a client-supplied user scope."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user, oauth2_scheme
from auth.utils import decode_access_token
from attendance_bi.schemas import AttendanceMetric, AttendanceStatus, AttendanceView, OverviewOut
from attendance_bi.service import csv_report, overview
from database import get_db


router = APIRouter(prefix="/api/attendance-bi", tags=["员工考勤 BI"])


def require_attendance_user(token: str = Depends(oauth2_scheme), user=Depends(get_current_active_user)):
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(401, "无效的认证凭据")
    
    
    if payload.get("imp") or payload.get("act"):
        raise HTTPException(403, "考勤数据不支持员工视角代看，请退出视角模式后使用本人账号查看")
    return user


@router.get("/overview", response_model=OverviewOut)
def read_overview(
    response: Response,
    day: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    department_id: int | None = Query(None, ge=1),
    user_id: int | None = Query(None, ge=1),
    view: AttendanceView = "daily",
    keyword: str = Query("", max_length=100),
    status: AttendanceStatus | None = None,
    metric: AttendanceMetric | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db), user=Depends(require_attendance_user),
):
    response.headers["Cache-Control"] = "private, no-store"
    return overview(db, user, day, start_date=start_date, end_date=end_date,
                    department_id=department_id, user_id=user_id, view=view, keyword=keyword, status=status, metric=metric,
                    page=page, page_size=page_size)


@router.get("/export")
def export_report(
    day: date | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    department_id: int | None = Query(None, ge=1),
    user_id: int | None = Query(None, ge=1),
    view: AttendanceView = "daily",
    keyword: str = Query("", max_length=100),
    status: AttendanceStatus | None = None,
    metric: AttendanceMetric | None = None,
    db: Session = Depends(get_db), user=Depends(require_attendance_user),
):
    result = overview(db, user, day, start_date=start_date, end_date=end_date, department_id=department_id,
                      user_id=user_id, view=view, keyword=keyword, status=status, metric=metric, export=True)
    dates = result["end_date"].isoformat()
    if result["day_count"] > 1:
        dates = f'{result["start_date"].isoformat()}-to-{dates}'
    return Response(csv_report(result), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="attendance-{dates}.csv"',
        "Cache-Control": "private, no-store",
    })
