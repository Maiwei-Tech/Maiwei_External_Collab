"""See the collaboration README for environment and data scope."""
from datetime import datetime
from typing import Optional, List, Literal
from fastapi import APIRouter, Depends, Query, HTTPException
from pydantic import BaseModel
from sqlalchemy import text, create_engine
from sqlalchemy.orm import Session

from db_url import build_board_db_url
from database import get_db
from auth.models import User, Department
from auth.dependencies import get_current_active_user
from auth.utils import is_admin
from scope import (
    get_initiator_scope, get_scope_options,
    _resolve_target_user_ids, _names_with_aliases,
)
from perf_cache import TTLCache

router = APIRouter(prefix="/api/shipping-board", tags=["发货看板"])


_business_engine = None




_summary_cache = TTLCache(ttl=30.0, max_entries=256)


def _get_business_engine():
    global _business_engine
    if _business_engine is None:
        _business_engine = create_engine(build_board_db_url(), pool_pre_ping=True, pool_recycle=1800)
    return _business_engine


def _build_initiator_clause(scope: Optional[List[str]]) -> tuple:
    """根据 scope 返回 (sql 片段, params dict)。无限制时返回 ('', {})."""
    if scope is None:
        return ("", {})
    if not scope:
        
        return (" AND 1=0", {})
    placeholders = ",".join([f":nm{i}" for i in range(len(scope))])
    return (f" AND initiator IN ({placeholders})", {f"nm{i}": v for i, v in enumerate(scope)})


def _build_status_clause(status_q: str, overdue_days: int) -> tuple:
    """status_q 取值: pending|approved|canceled|rejected|overdue|all。"""
    if status_q == "overdue":
        return (
            " AND status = 'PENDING' AND start_time < (NOW() - INTERVAL :odays DAY)",
            {"odays": overdue_days},
        )
    if status_q in ("pending", "approved", "canceled", "rejected"):
        return (" AND status = :st", {"st": status_q.upper()})
    return ("", {})



@router.get("/summary")
def shipping_summary(
    overdue_days: int = Query(3, ge=1, le=60),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    scope = get_initiator_scope(user, db)
    init_sql, init_params = _build_initiator_clause(scope)

    def _load():
        eng = _get_business_engine()
        with eng.connect() as conn:
            
            sql_overdue = (
                "SELECT COUNT(*) FROM shipping_process "
                "WHERE status='PENDING' AND start_time < (NOW() - INTERVAL :odays DAY)" + init_sql
            )
            overdue_count = conn.execute(text(sql_overdue), {"odays": overdue_days, **init_params}).scalar() or 0

            
            sql_pending = "SELECT COUNT(*) FROM shipping_process WHERE status='PENDING'" + init_sql
            pending_count = conn.execute(text(sql_pending), init_params).scalar() or 0

            
            sql_done = (
                "SELECT COUNT(*) FROM shipping_process "
                "WHERE status='APPROVED' AND end_time >= (CURDATE() - INTERVAL WEEKDAY(CURDATE()) DAY)"
                + init_sql
            )
            done_this_week = conn.execute(text(sql_done), init_params).scalar() or 0

            
            sql_avg = (
                "SELECT AVG(TIMESTAMPDIFF(MINUTE, start_time, end_time)) FROM shipping_process "
                "WHERE status='APPROVED' AND end_time IS NOT NULL AND start_time IS NOT NULL"
                + init_sql
            )
            avg_minutes = conn.execute(text(sql_avg), init_params).scalar()
            avg_hours = round(float(avg_minutes) / 60.0, 1) if avg_minutes else None

        return {
            "overdue_count": int(overdue_count),
            "pending_count": int(pending_count),
            "done_this_week": int(done_this_week),
            "avg_hours": avg_hours,
            "scope_kind": "all" if scope is None else ("group" if len(scope) > 1 else "self"),
            "scope_label": (
                "全部记录" if scope is None
                else ("部门可见 · " + str(len(scope)) + " 人") if len(scope) > 1
                else "仅自己 · " + (scope[0] if scope else "")
            ),
            "overdue_days": overdue_days,
        }

    
    scope_sig = "ALL" if scope is None else tuple(sorted(scope))
    return _summary_cache.get_or_set((scope_sig, overdue_days), _load)



class ShippingRow(BaseModel):
    serial_number: str
    status: str
    initiator: Optional[str]
    initiator_department: Optional[str]
    department: Optional[str]
    delivery_store: Optional[str]
    delivery_country: Optional[str]
    transport_mode: Optional[str]
    start_time: Optional[str]
    end_time: Optional[str]
    current_node: Optional[str]
    current_handler: Optional[str]
    elapsed_minutes: Optional[int]
    is_overdue: bool


@router.get("/list")
def shipping_list(
    status: Literal["all", "pending", "approved", "canceled", "rejected", "overdue"] = "all",
    overdue_days: int = Query(3, ge=1, le=60),
    filter_mode: Optional[Literal["initiator", "store"]] = None,
    initiator_user_ids: Optional[str] = Query(None, description="逗号分隔的 user_id 列表;mode=initiator 时使用"),
    initiator_dept_ids: Optional[str] = Query(None, description="逗号分隔的 dept_id 列表;mode=initiator 时使用"),
    store_code: Optional[str] = None,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    base_scope = get_initiator_scope(user, db)  
    init_sql, init_params = _build_initiator_clause(base_scope)
    extra_sql = ""
    extra_params = {}

    if filter_mode == "initiator":
        
        u_ids = [int(x) for x in (initiator_user_ids or "").split(",") if x.strip().isdigit()]
        d_ids = [int(x) for x in (initiator_dept_ids or "").split(",") if x.strip().isdigit()]
        target_ids = set(u_ids)
        if d_ids:
            
            users_in_depts = db.query(User).filter(
                User.departments.any(Department.id.in_(d_ids))
            ).all()
            for u in users_in_depts:
                target_ids.add(u.id)
        
        if base_scope is not None:
            allowed_ids = set(_resolve_target_user_ids(user, db))
            target_ids &= allowed_ids
        names = _names_with_aliases(list(target_ids), db) if target_ids else []
        if not names:
            
            return {"rows": [], "total": 0}
        
        ph = ",".join([f":pn{i}" for i in range(len(names))])
        init_sql = f" AND initiator IN ({ph})"
        init_params = {f"pn{i}": v for i, v in enumerate(names)}
    elif filter_mode == "store":
        if store_code:
            extra_sql = " AND delivery_store = :sc"
            extra_params["sc"] = store_code
        

    st_sql, st_params = _build_status_clause(status, overdue_days)

    where = "WHERE 1=1" + init_sql + st_sql + extra_sql
    params = {**init_params, **st_params, **extra_params}

    eng = _get_business_engine()
    with eng.connect() as conn:
        
        total = conn.execute(
            text(f"SELECT COUNT(*) FROM shipping_process {where}"), params
        ).scalar() or 0

        
        rows_sql = (
            "SELECT serial_number, status, initiator, initiator_department, department, "
            "delivery_store, delivery_country, transport_mode, start_time, end_time, "
            "current_node, current_handler, "
            "TIMESTAMPDIFF(MINUTE, start_time, COALESCE(end_time, NOW())) AS elapsed_minutes, "
            "(status='PENDING' AND start_time < (NOW() - INTERVAL :odays DAY)) AS is_overdue "
            f"FROM shipping_process {where} "
            "ORDER BY (status='PENDING' AND start_time < (NOW() - INTERVAL :odays DAY)) DESC, start_time DESC "
            "LIMIT :lim OFFSET :off"
        )
        params_full = {**params, "odays": overdue_days, "lim": size, "off": (page - 1) * size}
        rows = conn.execute(text(rows_sql), params_full).fetchall()

    def _iso(v):
        if v is None:
            return None
        if isinstance(v, str):
            return v
        try:
            return v.isoformat()
        except Exception:
            return str(v)

    return {
        "rows": [
            {
                "serial_number": r[0],
                "status": r[1],
                "initiator": r[2],
                "initiator_department": r[3],
                "department": r[4],
                "delivery_store": r[5],
                "delivery_country": r[6],
                "transport_mode": r[7],
                "start_time": _iso(r[8]),
                "end_time": _iso(r[9]),
                "current_node": r[10],
                "current_handler": r[11],
                "elapsed_minutes": int(r[12]) if r[12] is not None else None,
                "is_overdue": bool(r[13]),
            }
            for r in rows
        ],
        "total": int(total),
        "page": page,
        "size": size,
    }



@router.get("/scope-options")
def scope_options(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    return get_scope_options(user, db)


@router.get("/stores")
def list_distinct_stores(user: User = Depends(get_current_active_user)):
    eng = _get_business_engine()
    with eng.connect() as conn:
        rows = conn.execute(
            text("SELECT DISTINCT delivery_store FROM shipping_process "
                 "WHERE delivery_store IS NOT NULL AND delivery_store != '' "
                 "ORDER BY delivery_store")
        ).fetchall()
    return [r[0] for r in rows]



@router.get("/detail/{serial_number}")
def shipping_detail(
    serial_number: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """单条详情 — 含 detail_requirement / detail_form_url 等。"""
    scope = get_initiator_scope(user, db)
    init_sql, init_params = _build_initiator_clause(scope)
    eng = _get_business_engine()
    with eng.connect() as conn:
        row = conn.execute(
            text(
                "SELECT serial_number, status, approval_name, start_time, end_time, "
                "initiator, initiator_department, current_handler, current_node, "
                "department, delivery_store, delivery_country, delivery_date, "
                "transport_mode, first_plan, detail_requirement, detail_form_url, is_charged "
                f"FROM shipping_process WHERE serial_number = :sn {init_sql}"
            ),
            {"sn": serial_number, **init_params},
        ).fetchone()
    if not row:
        raise HTTPException(404, "记录不存在或无权查看")

    keys = [
        "serial_number", "status", "approval_name", "start_time", "end_time",
        "initiator", "initiator_department", "current_handler", "current_node",
        "department", "delivery_store", "delivery_country", "delivery_date",
        "transport_mode", "first_plan", "detail_requirement", "detail_form_url", "is_charged",
    ]
    out = {}
    for k, v in zip(keys, row):
        if v is not None and not isinstance(v, str) and hasattr(v, "isoformat"):
            v = v.isoformat()
        out[k] = v
    return out
