"""独立、单消费者的飞书队列。写表只登记；上传不持有写表锁或写表的数据库连接。"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from time import monotonic

from sqlalchemy import create_engine, text

from db_url import build_board_db_url
from . import runtime
from .models import AmzDailySheetDelivery as Delivery

logger = logging.getLogger(__name__)
WORKER_JOB_ID = "amz_daily_sheet_deliver"
LOCK_KEY = 71240918


def enqueue(db, row):
    """与写表结果一起提交。唯一键不随新批次清空，重跑也不重复私信。"""
    from .feishu_delivery import send_enabled

    existing = db.query(Delivery).filter_by(stat_date=row.stat_date, shop_name=row.shop_name).first()
    if existing:
        row.feishu_status, row.feishu_error = existing.status, existing.error
        return
    if row.status != "ok":
        return
    try:
        
        with db.begin_nested():
            enabled = send_enabled(db)
        if not enabled:
            return
        path = Path(row.output_path)
        stamp = path.stat()
        item = Delivery(
            id=str(uuid.uuid4()), run_id=row.run_id, stat_date=row.stat_date,
            shop_name=row.shop_name, output_path=str(path),
            output_size=stamp.st_size, output_mtime_ns=stamp.st_mtime_ns,
            status="pending", created_at=datetime.now(),
        )
    except Exception as exc:
        logger.exception("event=amz_daily_sheet.feishu.enqueue_failed shop=%s", row.shop_name)
        item = Delivery(
            id=str(uuid.uuid4()), run_id=row.run_id, stat_date=row.stat_date,
            shop_name=row.shop_name, output_path=row.output_path,
            status="failed", error=f"无法登记发送或确认公司日历，未发送：{exc}"[:500],
            created_at=datetime.now(), finished_at=datetime.now(),
        )
    db.add(item)
    row.feishu_status, row.feishu_error = item.status, item.error


@contextmanager
def _sender_lock():
    import database

    engine = database.engine
    if engine is None or engine.dialect.name != "postgresql":
        yield lambda: None
        return
    with engine.connect() as conn:
        got = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar())
        pid = conn.execute(text("SELECT pg_backend_pid()")).scalar() if got else None
        conn.commit()

        def check_lock():
            owned = conn.execute(text(
                "SELECT pg_backend_pid() = :pid AND EXISTS ("
                "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' "
                "AND pid = pg_backend_pid() AND classid = 0 AND objid = :k "
                "AND objsubid = 1 AND granted)"
            ), {"pid": pid, "k": LOCK_KEY}).scalar()
            conn.commit()
            if not owned:
                raise RuntimeError("发送锁已丢失，停止本轮发送，等待调度进程恢复")

        try:
            yield check_lock if got else None
        finally:
            if got:
                try:
                    conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
                    conn.commit()
                except Exception:
                    conn.invalidate()


def _finish(db, delivery_id, status, error=None, duration_ms=None):
    """只收口本次认领。失联旧进程不能覆盖恢复器已经标成 unknown 的结果。"""
    changed = db.query(Delivery).filter_by(id=delivery_id, status="sending").update({
        "status": status, "error": error[:500] if error else None,
        "finished_at": datetime.now(), "duration_ms": duration_ms,
    }, synchronize_session=False)
    db.commit()
    return changed


def recover_interrupted(db):
    
    db.query(Delivery).filter_by(status="sending").update({
        "status": "unknown", "error": "上次发送中断，送达结果待核实，未自动重复发送",
        "finished_at": datetime.now(), "duration_ms": None,
    }, synchronize_session=False)
    db.commit()


def deliver_one(db, engine, delivery_id, *, check_lock=None):
    from . import feishu_delivery as F

    item = db.get(Delivery, delivery_id)
    if item is None or item.status != "pending":
        return
    
    shop, path = item.shop_name, Path(item.output_path)
    expected = item.output_size, item.output_mtime_ns
    changed = db.query(Delivery).filter_by(id=delivery_id, status="pending").update({
        "status": "sending", "started_at": datetime.now(),
    }, synchronize_session=False)
    db.commit()  
    if not changed:
        return
    began = monotonic()
    try:
        enabled = F.send_enabled(db)  
        db.commit()
        if not enabled:
            _finish(db, delivery_id, "skipped", "当前发送条件未开启，未发送", 0)
            return
        source_stat = path.stat()
        if (source_stat.st_size, source_stat.st_mtime_ns) != expected:
            raise ValueError("R盘产出已变化，未发送旧任务，请核对文件")
        
        with tempfile.TemporaryDirectory(prefix="amz-daily-send-") as folder:
            local = Path(folder) / path.name
            shutil.copyfile(path, local)
            after = path.stat()
            if (after.st_size, after.st_mtime_ns) != expected or local.stat().st_size != expected[0]:
                raise ValueError("复制期间R盘产出已变化，未发送，请核对文件")
            with engine.connect() as conn:
                recipient = F.resolve_recipient(conn, shop)
            
            if check_lock:
                check_lock()
            F.send_file_to_recipient(recipient, local, message_uuid=delivery_id)
        status, error = "sent", None
    except Exception as exc:
        db.rollback()
        logger.exception("event=amz_daily_sheet.feishu.failed shop=%s delivery=%s", shop, delivery_id)
        status, error = "failed", str(exc)
    _finish(db, delivery_id, status, error, int((monotonic() - began) * 1000))


def drain_pending():
    """Scheduler 自己的线程和连接；一次只发一份，不与写表抢执行槽。"""
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler" or runtime.stopping():
        return
    import database

    with runtime.processing("send") as accepted:
        if not accepted:
            return
        with _sender_lock() as check_lock:
            if check_lock is None:
                return
            engine = None
            with database.SessionLocal() as db:
                try:
                    check_lock()
                    recover_interrupted(db)
                    while not runtime.stopping():
                        check_lock()
                        row = (db.query(Delivery.id).filter_by(status="pending")
                               .order_by(Delivery.created_at, Delivery.id).first())
                        db.commit()
                        if row is None:
                            break
                        if engine is None:
                            engine = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
                        deliver_one(db, engine, row[0], check_lock=check_lock)
                finally:
                    if engine is not None:
                        engine.dispose()


def duration_ms(item, now):
    if item.status == "sending" and item.started_at:
        return max(0, int((now - item.started_at).total_seconds() * 1000))
    return item.duration_ms
