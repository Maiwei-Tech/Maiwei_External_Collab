"""每日09:30/22:00同步；先完整拉取验证，再在一个主库事务内替换日期窗口。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
import logging
import re
from threading import Lock

from sqlalchemy import create_engine, text

from attendance_bi.feishu_client import AttendanceSyncError, FeishuAttendanceClient
from attendance_bi.models import AttendanceDaily, AttendanceSyncRun
from attendance_bi.normalization import SHANGHAI, local_now, normalize_daily, parse_day


logger = logging.getLogger(__name__)
_sync_lock = Lock()
_PG_LOCK_KEY = 418_220_091


def _acquire_database_lock(db):
    """用独立连接持有会话锁，覆盖 HTTP 采集和最终事务，阻止 CLI/调度进程交叠。"""
    engine = db.get_bind()
    dialect = engine.dialect.name
    if dialect == "sqlite":
        return None  
    if dialect not in ("postgresql", "mysql"):
        raise AttendanceSyncError("unsupported_database_lock")
    connection = engine.connect()
    acquired = False
    try:
        if dialect == "postgresql":
            acquired = connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": _PG_LOCK_KEY}).scalar()
        else:
            acquired = connection.execute(text("SELECT GET_LOCK('portal_attendance_bi_sync', 0)")).scalar()
        if not acquired:
            raise AttendanceSyncError("sync_already_running")
        
        connection.commit()
        return connection
    except Exception:
        if acquired:
            connection.invalidate()
        connection.close()
        raise


def _release_database_lock(connection):
    try:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _PG_LOCK_KEY})
        else:
            connection.execute(text("SELECT RELEASE_LOCK('portal_attendance_bi_sync')"))
        connection.commit()
    except Exception:
        
        connection.invalidate()
        logger.error("event=attendance_sync.lock_release_failed")
    finally:
        connection.close()


def _phone(value):
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 13 and digits.startswith("86"):
        digits = digits[2:]
    return digits if len(digits) == 11 else ""


def map_users(users, directory_rows):
    """只用权威手机号匹配；重号、重复 user_id 或门户手机号冲突一律拒绝。"""
    by_phone = {}
    ids = set()
    for row in directory_rows:
        phone, uid = _phone(row.get("phone")), str(row.get("feishu_uid") or "").strip()
        if not phone or not uid:
            continue
        if phone in by_phone or uid in ids:
            raise AttendanceSyncError("directory_identity_ambiguous")
        by_phone[phone] = uid
        ids.add(uid)
    mapping = {}
    used_uids = set()
    for user in users:
        
        phone = _phone(user.phone) if user.phone else _phone(user.username)
        uid = by_phone.get(phone)
        if uid:
            if uid in used_uids:
                raise AttendanceSyncError("portal_identity_ambiguous")
            mapping[user.id] = uid
            used_uids.add(uid)
    return mapping


def load_directory():
    from db_url import build_board_db_url
    engine = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
    try:
        with engine.connect() as connection:
            return connection.execute(text(
                "SELECT `用户 ID` AS feishu_uid, `联系手机` AS phone "
                "FROM user_ids WHERE `账号状态` = '正常'"
            )).mappings().all()
    finally:
        engine.dispose()


def collect_snapshot(client, users, mapping, start_date, end_date, now):
    """接口无分页游标：显式按最多 50 人 × 30 天拆分，并完整处理每个批次。"""
    client.verify_identity()
    tasks, schedules, approvals = defaultdict(list), {}, defaultdict(list)
    uids = list(mapping.values())
    for offset in range(0, len(uids), client.BATCH_SIZE):
        batch = uids[offset:offset + client.BATCH_SIZE]
        start = start_date
        while start <= end_date:
            
            end = min(end_date, start + timedelta(days=client.MAX_DAYS - 2))
            for resource in ("user_tasks", "user_daily_shifts", "user_approvals"):
                query_end = end + timedelta(days=1) if resource == "user_approvals" else end
                for row in client.query(resource, batch, start, query_end):
                    if resource == "user_daily_shifts":
                        day = parse_day(f"{row.get('month')}{int(row.get('day_no', 0)):02d}")
                    else:
                        day = parse_day(row.get("day") if resource == "user_tasks" else row.get("date"))
                    if not start <= day <= query_end:
                        raise AttendanceSyncError("source_date_outside_request")
                    key = (row["user_id"], day)
                    if resource == "user_tasks":
                        tasks[key].append(row)
                    elif resource == "user_approvals":
                        approvals[key].append(row)
                    else:
                        if key in schedules and schedules[key] != row:
                            raise AttendanceSyncError("conflicting_daily_schedule")
                        schedules[key] = row
            start = end + timedelta(days=1)
    if not tasks and not schedules and not approvals:
        raise AttendanceSyncError("empty_source_snapshot")
    shift_ids = {str(row.get("shift_id") or "") for rows in tasks.values() for row in rows}
    shift_ids.update(str(row.get("shift_id") or "") for row in schedules.values() if not row.get("is_clear_schedule"))
    shifts = {shift_id: client.get_shift(shift_id) for shift_id in sorted(shift_ids - {"", "0"})}
    snapshot = []
    for user in users:
        day = start_date
        while day <= end_date:
            key = (mapping.get(user.id), day)
            snapshot.append(normalize_daily(
                user_id=user.id, work_date=day, tasks=tasks.get(key, []),
                schedule=schedules.get(key), shifts=shifts,
                approvals=approvals.get(key, []) + approvals.get((key[0], day + timedelta(days=1)), []),
                now=now, mapped=user.id in mapping,
            ))
            day += timedelta(days=1)
    return snapshot


def run_attendance_sync(*, start_date: date | None = None, end_date: date | None = None,
                        session_factory=None, client=None, directory_loader=None,
                        now: datetime | None = None):
    """默认含当天的最近 7 天，覆盖补卡/审批变化；历史回填必须显式给日期。"""
    if not _sync_lock.acquire(blocking=False):
        return {"status": "skipped", "error_code": "sync_already_running"}
    db = None
    lock_connection = None
    run_id = None
    owns_client = client is None
    now = now or local_now()
    if now.tzinfo:
        now = now.astimezone(SHANGHAI).replace(tzinfo=None)
    end_date = end_date or now.date()
    start_date = start_date or end_date - timedelta(days=6)
    try:
        if start_date > end_date or end_date > now.date():
            raise AttendanceSyncError("invalid_sync_dates")
        if session_factory is None:
            from database import SessionLocal
            session_factory = SessionLocal
        if session_factory is None:
            raise AttendanceSyncError("database_not_initialized")
        db = session_factory()
        lock_connection = _acquire_database_lock(db)
        run = AttendanceSyncRun(started_at=now, start_date=start_date, end_date=end_date, status="running")
        db.add(run)
        db.commit()
        run_id = run.id
        from auth.models import User
        users = db.query(User).filter(User.is_active.is_(True)).all()
        mapping = map_users(users, (directory_loader or load_directory)())
        if not mapping:
            raise AttendanceSyncError("no_mapped_users")
        run.user_count, run.mapped_count = len(users), len(mapping)
        db.commit()
        client = client or FeishuAttendanceClient.from_config()
        snapshot = collect_snapshot(client, users, mapping, start_date, end_date, now)
        if lock_connection is not None:
            
            lock_connection.execute(text("SELECT 1"))
            lock_connection.commit()
        previous = {(row.user_id, row.work_date): row for row in db.query(AttendanceDaily).filter(
            AttendanceDaily.work_date >= start_date, AttendanceDaily.work_date <= end_date,
            AttendanceDaily.user_id.in_([user.id for user in users]),
        ).all()}
        for row in snapshot:
            old = previous.get((row["user_id"], row["work_date"]))
            if old is not None and old.source_status == "ok" and row["source_status"] != "ok":
                raise AttendanceSyncError("source_data_disappeared")
            if (old is not None and old.expected is True and old.expected_punches is not None
                    and row["expected"] is not False and row["expected_punches"] is None):
                raise AttendanceSyncError("source_tasks_disappeared")
        
        for row in snapshot:
            old = previous.get((row["user_id"], row["work_date"]))
            if old is None:
                db.add(AttendanceDaily(**row))
            else:
                for key, value in row.items():
                    setattr(old, key, value)
        run = db.get(AttendanceSyncRun, run_id)
        run.status, run.finished_at, run.row_count = "success", local_now(), len(snapshot)
        db.commit()
        return {"status": "success", "run_id": run_id, "row_count": len(snapshot),
                "user_count": len(users), "mapped_count": len(mapping)}
    except Exception as error:
        code = str(error) if isinstance(error, AttendanceSyncError) else "sync_internal_error"
        if code == "sync_already_running":
            return {"status": "skipped", "error_code": code}
        if db is not None:
            db.rollback()
            if run_id is not None:
                try:
                    run = db.get(AttendanceSyncRun, run_id)
                    run.status, run.finished_at, run.error_code = "failed", local_now(), code
                    db.commit()
                except Exception:
                    db.rollback()
                    logger.error("event=attendance_sync.audit_failed")
        logger.error("event=attendance_sync.failed code=%s", code)
        
        raise AttendanceSyncError(code) from None
    finally:
        if db is not None:
            db.close()
        if lock_connection is not None:
            _release_database_lock(lock_connection)
        if owns_client and client is not None:
            client.close()
        _sync_lock.release()


def run_attendance_morning_sync():
    """09:30补齐当天晨间到岗；日期在执行时按北京时间求值。"""
    now = local_now()
    return run_attendance_sync(start_date=now.date(), end_date=now.date(), now=now)


if __name__ == "__main__":
    import argparse
    import json
    from config import config
    from database import init_db
    from db_url import build_main_db_url

    parser = argparse.ArgumentParser(description="人工显式回填飞书考勤；不建表，不启动 worker")
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    init_db(build_main_db_url(config["database"], charset=False))
    try:
        outcome = run_attendance_sync(start_date=args.start, end_date=args.end)
    except AttendanceSyncError as error:
        outcome = {"status": "failed", "error_code": str(error)}
    print(json.dumps(outcome, ensure_ascii=False))
    raise SystemExit(0 if outcome["status"] == "success" else 1)
