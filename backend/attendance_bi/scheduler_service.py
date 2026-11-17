"""Attendance-only Docker process; never imports the portal's general scheduler."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import tempfile
from datetime import datetime, timezone


STATUS_FILE = Path(tempfile.gettempdir()) / "attendance-scheduler-status.json"
PROCESS_ROLE = "attendance_scheduler"


def write_status(scheduler):
    state = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "jobs": [{"id": job.id, "next_run_at": job.next_run_time.isoformat() if job.next_run_time else None}
                 for job in scheduler.get_jobs() if job.id != "attendance_settings_reload"],
    }
    temporary = STATUS_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    temporary.replace(STATUS_FILE)


def healthy():
    try:
        state = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(state["updated_at"])).total_seconds()
        return 0 <= age < 180
    except (OSError, ValueError, KeyError, TypeError):
        return False


def create_scheduler():
    from apscheduler.events import EVENT_SCHEDULER_STARTED
    from apscheduler.schedulers.blocking import BlockingScheduler
    from attendance_bi.normalization import SHANGHAI
    from attendance_bi.sync import run_attendance_morning_sync, run_attendance_sync
    from scheduler_admin.registry import (
        JOB_ID_ATTENDANCE_BI_DAILY_SYNC, JOB_ID_ATTENDANCE_BI_MORNING_SYNC, get_job_definition,
    )
    from scheduler_admin.service import register_managed_job

    scheduler = BlockingScheduler(timezone=SHANGHAI)

    def reload_settings():
        for job_id, callback in (
            (JOB_ID_ATTENDANCE_BI_MORNING_SYNC, run_attendance_morning_sync),
            (JOB_ID_ATTENDANCE_BI_DAILY_SYNC, run_attendance_sync),
        ):
            register_managed_job(scheduler, get_job_definition(job_id), callback, startup=False, quiet=True)
        if scheduler.running:
            write_status(scheduler)

    reload_settings()
    scheduler.add_job(reload_settings, "interval", seconds=60, id="attendance_settings_reload",
                      max_instances=1, coalesce=True)
    scheduler.add_listener(lambda _event: write_status(scheduler), EVENT_SCHEDULER_STARTED)
    return scheduler


def main():
    if os.environ.get("PORTAL_PROCESS_ROLE") != PROCESS_ROLE:
        raise RuntimeError("attendance_scheduler_role_required")
    from config import config
    from database import init_db
    from db_url import build_main_db_url

    init_db(build_main_db_url(config["database"], charset=False))
    scheduler = create_scheduler()

    def stop(_signal, _frame):
        if scheduler.running:
            scheduler.shutdown(wait=True)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    scheduler.start()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="仅运行考勤09:30/22:00定时同步，不启动其他队列或任务")
    parser.add_argument("--health", action="store_true")
    if parser.parse_args().health:
        raise SystemExit(0 if healthy() else 1)
    main()
