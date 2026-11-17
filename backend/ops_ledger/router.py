"""响应账本 API(admin-only):周账本汇总 + 工单明细 + 手动采集。"""
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from auth.dependencies import require_admin
from database import get_db
from ops_ledger.collectors import collect_puhuo, collect_restock, week_monday
from ops_ledger.models import LedgerTicket

router = APIRouter(prefix="/api/ops-ledger", tags=["响应账本"])

SOURCE_LABELS = {"puhuo_watch": "铺货预警", "restock": "备货缺货"}


def _week(db: Session, week_start: Optional[str]) -> Optional[date]:
    if week_start:
        return date.fromisoformat(week_start)
    latest = db.query(LedgerTicket.week_start).order_by(
        LedgerTicket.week_start.desc()).first()
    return latest[0] if latest else None


@router.get("/summary")
def summary(week_start: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
            _=Depends(require_admin), db: Session = Depends(get_db)):
    ws = _week(db, week_start)
    if ws is None:
        return {"week_start": None, "sources": [], "overdue": [], "kpi": {
            "issued": 0, "acted": 0, "acknowledged": 0, "pending": 0, "overdue": 0}}
    now = datetime.now()
    tickets = db.query(LedgerTicket).filter_by(week_start=ws).all()

    def is_overdue(t: LedgerTicket) -> bool:
        return t.status == "pending" and t.deadline_at is not None and t.deadline_at < now

    sources = []
    for key, label in SOURCE_LABELS.items():
        rows = [t for t in tickets if t.source == key]
        if not rows:
            continue
        sources.append({
            "source": key, "label": label, "issued": len(rows),
            "acted": sum(t.status == "acted" for t in rows),
            "acknowledged": sum(t.status == "acknowledged" for t in rows),
            "pending": sum(t.status == "pending" for t in rows),
            "overdue": sum(is_overdue(t) for t in rows),
        })
    overdue = [{
        "source": SOURCE_LABELS.get(t.source, t.source), "object": t.object_key,
        "owner": t.owner_name, "deadline_at": t.deadline_at.isoformat(),
        "days_over": round((now - t.deadline_at).total_seconds() / 86400, 1),
        "evidence": t.evidence,
    } for t in tickets if is_overdue(t)]
    overdue.sort(key=lambda r: -r["days_over"])
    return {
        "week_start": ws.isoformat(),
        "as_of": now.isoformat(),
        "kpi": {
            "issued": len(tickets),
            "acted": sum(t.status == "acted" for t in tickets),
            "acknowledged": sum(t.status == "acknowledged" for t in tickets),
            "pending": sum(t.status == "pending" for t in tickets),
            "overdue": len(overdue),
        },
        "sources": sources,
        "overdue": overdue,
    }


@router.get("/tickets")
def tickets(week_start: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
            _=Depends(require_admin), db: Session = Depends(get_db)):
    ws = _week(db, week_start)
    if ws is None:
        return {"week_start": None, "items": []}
    rows = (db.query(LedgerTicket).filter_by(week_start=ws)
            .order_by(LedgerTicket.source, LedgerTicket.status, LedgerTicket.object_key).all())
    return {"week_start": ws.isoformat(), "items": [{
        "id": t.id, "source": t.source, "source_label": SOURCE_LABELS.get(t.source, t.source),
        "object": t.object_key, "owner": t.owner_name, "status": t.status,
        "issued_at": t.issued_at.isoformat(), "deadline_at": t.deadline_at.isoformat(),
        "responded_at": t.responded_at.isoformat() if t.responded_at else None,
        "response_note": t.response_note, "evidence": t.evidence,
    } for t in rows]}


@router.post("/collect")
def collect(current_user=Depends(require_admin), db: Session = Depends(get_db)):
    """See the collaboration README for environment and data scope."""
    from mwkj2_api import inventory_router
    from mwkj2_api.inventory_router import RESTOCK_SUGGESTION_TABLE

    now = datetime.now()
    watch = inventory_router.puhuo_watchlist.__wrapped__(
        person=None, current_user=current_user, db=db)
    puhuo_n = collect_puhuo(db, watch.get("operators") or [], now)
    eng = inventory_router._get_engine()
    with inventory_router.connect_with_retry(eng) as conn:
        restock_n = collect_restock(db, conn, RESTOCK_SUGGESTION_TABLE, now)
    db.commit()
    return {"week_start": week_monday(now.date()).isoformat(),
            "puhuo_watch": puhuo_n, "restock": restock_n}
