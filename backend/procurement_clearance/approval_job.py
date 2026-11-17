"""Read submitted approvals on the existing scheduler; never create approvals or ERP orders."""
import logging
from sqlalchemy import or_
from procurement_clearance import approvals, records
from procurement_clearance.models import ClearanceConversion
log = logging.getLogger(__name__)


def run_sync_job():
    with records.SessionLocal() as db:
        rows=db.query(ClearanceConversion.id,ClearanceConversion.user_id,ClearanceConversion.summary).filter(or_(
            ClearanceConversion.summary["approvals"]["disposal"]["instanceCode"].as_string().isnot(None),
            ClearanceConversion.summary["approvals"]["extension"]["instanceCode"].as_string().isnot(None))).all()
    pending=[]
    for rid,uid,summary in rows:
        for kind,state in summary.get("approvals",{}).items():
            if kind in approvals.TITLES and state.get("instanceCode") and state.get("remoteStatus") not in {"REJECTED","CANCELED","DELETED","REVERTED"}:
                pending.append((state.get("lastSyncedAt", ""),uid,rid,kind))
    pending.sort()
    refreshed=failed=0
    for _,uid,rid,kind in pending[:50]:
        try: approvals.sync(uid,rid,kind);refreshed+=1
        except Exception: failed+=1
    if failed: log.warning("event=clearance.approvals.sync_failed count=%s",failed)
    return {"refreshed":refreshed,"failed":failed,"remaining":max(0,len(pending)-50)}
