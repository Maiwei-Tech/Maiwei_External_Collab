from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_tasks.migrate import ensure_mwkj2_task_schema  # noqa: E402


REQUIRED_COLUMNS = {"dry_run", "triggered_by_user_id", "triggered_by_name", "created_at"}
REQUIRED_INDEXES = {"idx_portal_task_time", "idx_portal_task_status_time", "idx_portal_task_start_at"}


def run_task_schema_smoke() -> None:
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE task_executions (
                id INTEGER PRIMARY KEY,
                task_name VARCHAR(80) NOT NULL,
                source VARCHAR(20) NOT NULL DEFAULT 'manual',
                start_at DATETIME NOT NULL,
                end_at DATETIME NULL,
                duration_ms INTEGER NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'running',
                exit_code INTEGER NULL,
                error_msg TEXT NULL,
                meta JSON NULL
            )
        """))

    ensure_mwkj2_task_schema(engine)
    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("task_executions")}
    indexes = {index["name"] for index in inspector.get_indexes("task_executions")}
    missing_columns = sorted(REQUIRED_COLUMNS - columns)
    missing_indexes = sorted(REQUIRED_INDEXES - indexes)
    print(f"MWKJ2_TASK_SCHEMA_MISSING_COLUMNS {missing_columns}")
    print(f"MWKJ2_TASK_SCHEMA_MISSING_INDEXES {missing_indexes}")
    if missing_columns or missing_indexes:
        raise SystemExit("MWKJ2_TASK_SCHEMA_SMOKE_FAILED")
    print("MWKJ2_TASK_SCHEMA_SMOKE_OK")


if __name__ == "__main__":
    run_task_schema_smoke()
