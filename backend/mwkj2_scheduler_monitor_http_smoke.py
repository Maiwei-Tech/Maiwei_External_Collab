from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parent))

import auth.models  # noqa: F401,E402
import mwkj2_tasks.models  # noqa: F401,E402
import main  # noqa: E402
from auth.dependencies import get_current_active_user, require_admin  # noqa: E402
from database import Base, get_db  # noqa: E402
from mwkj2_api import scheduler_router  # noqa: E402


class _EmptyResult:
    def mappings(self):
        return self

    def all(self):
        return []


class _EmptyBusinessConnection:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, *_args, **_kwargs):
        return _EmptyResult()


class _EmptyBusinessEngine:
    def connect(self):
        return _EmptyBusinessConnection()


def _admin_user():
    return SimpleNamespace(
        id=1,
        username="admin",
        full_name="Admin",
        role=SimpleNamespace(code="admin", name="admin"),
        departments=[],
        department_id=None,
    )


def _session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)


def run_scheduler_monitor_http_smoke() -> None:
    unauth_client = TestClient(main.app, raise_server_exceptions=False)
    unauth = unauth_client.get("/api/tasks")
    print(f"MWKJ2_SCHEDULER_MONITOR_HTTP_UNAUTH_STATUS {unauth.status_code}")
    if unauth.status_code not in {401, 403}:
        raise SystemExit("MWKJ2_SCHEDULER_MONITOR_HTTP_UNAUTH_FAILED")

    SessionLocal = _session_factory()

    def override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    previous_admin = main.app.dependency_overrides.get(require_admin)
    previous_active = main.app.dependency_overrides.get(get_current_active_user)
    previous_db = main.app.dependency_overrides.get(get_db)
    previous_engine = scheduler_router._get_engine
    previous_subprocess_run = scheduler_router.subprocess.run
    main.app.dependency_overrides[require_admin] = _admin_user
    main.app.dependency_overrides[get_current_active_user] = _admin_user
    main.app.dependency_overrides[get_db] = override_db
    scheduler_router._get_engine = lambda: _EmptyBusinessEngine()
    scheduler_router.subprocess.run = lambda *_args, **_kwargs: SimpleNamespace(
        stdout=(
            b'[{"name":"MWKJ2_DailyBackup","state":"Ready","lastRunTime":null,'
            b'"lastResult":0,"nextRunTime":null,"numMissed":0}]'
        ),
        stderr=b"",
    )
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        dry_run = client.post(
            "/api/mwkj2-tasks/dry-run",
            json={
                "task_name": "A92BidBoostScheduler",
                "source": "scheduler-smoke",
                "meta": {"dryRun": False, "realExecution": True},
            },
        )
        tasks = client.get("/api/tasks")
        runs = client.get("/api/tasks/A92BidBoostScheduler/runs", params={"limit": 5})
        status = client.get("/api/tasks/status")
        wintasks = client.get("/api/tasks/wintasks")
    finally:
        scheduler_router.subprocess.run = previous_subprocess_run
        scheduler_router._get_engine = previous_engine
        if previous_admin is None:
            main.app.dependency_overrides.pop(require_admin, None)
        else:
            main.app.dependency_overrides[require_admin] = previous_admin
        if previous_active is None:
            main.app.dependency_overrides.pop(get_current_active_user, None)
        else:
            main.app.dependency_overrides[get_current_active_user] = previous_active
        if previous_db is None:
            main.app.dependency_overrides.pop(get_db, None)
        else:
            main.app.dependency_overrides[get_db] = previous_db

    responses = {
        "dry_run": dry_run,
        "tasks": tasks,
        "runs": runs,
        "status": status,
        "wintasks": wintasks,
    }
    status_codes = {name: resp.status_code for name, resp in responses.items()}
    print(f"MWKJ2_SCHEDULER_MONITOR_HTTP_STATUS {status_codes}")
    failed_status = {name: code for name, code in status_codes.items() if code != 200}
    if failed_status:
        raise SystemExit(f"MWKJ2_SCHEDULER_MONITOR_HTTP_STATUS_FAILED {failed_status}")

    dry_run_json = dry_run.json()
    tasks_json = tasks.json()
    runs_json = runs.json()
    status_json = status.json()
    wintasks_json = wintasks.json()
    task_rows = {item["name"]: item for item in tasks_json["tasks"]}
    target = task_rows.get("A92BidBoostScheduler")
    checks = {
        "dry_run_forced": dry_run_json["execution"]["meta"]["dryRun"] is True
        and dry_run_json["execution"]["meta"]["realExecution"] is False,
        "tasks_has_registry_task": target is not None,
        "tasks_has_portal_last_run": bool(target and target["last_run"] and target["last_run"]["status"] == "success"),
        "tasks_counts_portal_success": bool(target and target["today"]["success"] >= 1),
        "runs_has_portal_record": len(runs_json["runs"]) == 1
        and runs_json["runs"][0]["source"] == "scheduler-smoke",
        "runs_meta_forced": runs_json["runs"][0]["meta"]["dryRun"] is True
        and runs_json["runs"][0]["meta"]["realExecution"] is False,
        "status_counts_portal_success": status_json["today"]["success"] >= 1,
        "status_keeps_shape": isinstance(status_json["running_now"], list)
        and isinstance(status_json["recent_fails"], list),
        "wintasks_keeps_shape": len(wintasks_json["wintasks"]) == 1
        and wintasks_json["wintasks"][0]["name"] == "MWKJ2_DailyBackup"
        and bool(wintasks_json["wintasks"][0]["label"]),
    }
    for name, ok in checks.items():
        print(f"MWKJ2_SCHEDULER_MONITOR_HTTP_CHECK {name} {str(ok).lower()}")
    if not all(checks.values()):
        raise SystemExit("MWKJ2_SCHEDULER_MONITOR_HTTP_SMOKE_FAILED")
    print("MWKJ2_SCHEDULER_MONITOR_HTTP_SMOKE_OK")


if __name__ == "__main__":
    run_scheduler_monitor_http_smoke()
