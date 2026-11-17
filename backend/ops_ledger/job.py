"""每日账本采集任务:只读业务库 + 写 ops_ledger_tickets,不发飞书不推送(P2 再说)。"""
import logging

from database import SessionLocal

logger = logging.getLogger(__name__)


def run_ops_ledger_collect_job():
    from datetime import datetime

    from auth.models import User
    from mwkj2_api import inventory_router
    from mwkj2_api.inventory_router import RESTOCK_SUGGESTION_TABLE
    from ops_ledger.collectors import collect_puhuo, collect_restock

    db = SessionLocal()
    try:
        admin = (db.query(User)
                 .filter(User.is_active.is_(True), User.role.has(code="admin"))
                 .first())
        if admin is None:
            logger.warning("event=ops_ledger.collect.skipped detail=no active admin user")
            return
        now = datetime.now()
        watch = inventory_router.puhuo_watchlist.__wrapped__(
            person=None, current_user=admin, db=db)
        puhuo_n = collect_puhuo(db, watch.get("operators") or [], now)
        eng = inventory_router._get_engine()
        with inventory_router.connect_with_retry(eng) as conn:
            restock_n = collect_restock(db, conn, RESTOCK_SUGGESTION_TABLE, now)
        db.commit()
        logger.info("event=ops_ledger.collect.done puhuo=%s restock=%s", puhuo_n, restock_n)
    except Exception:
        db.rollback()
        logger.warning("event=ops_ledger.collect.failed", exc_info=True)
    finally:
        db.close()
