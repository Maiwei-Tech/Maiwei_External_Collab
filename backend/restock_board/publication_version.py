"""Detect a changed publication without scanning snapshot payloads or history.

Tokens identify system publications only; operator feedback remains live.
Legacy physical snapshots have no publication token and are reported as such.
"""
import hashlib
import re

from fastapi import HTTPException
from sqlalchemy import inspect, text

TABLE = "restock_snapshot_publication"


def validate_publication_version(value):
    if value is not None and not re.fullmatch(r"[0-9a-f]{64}", value):
        raise HTTPException(422, "备货发布版本无效，请刷新页面")


def consistent_snapshot_connection(conn):
    
    
    if conn.dialect.name == "mysql":
        conn.execution_options(isolation_level="REPEATABLE READ")


def publication_version(conn, snapshot_date, expected=None):
    validate_publication_version(expected)
    version = None
    if snapshot_date:
        if conn.dialect.name == "mysql":
            exists = conn.execute(text("""
                SELECT /*+ MAX_EXECUTION_TIME(8000) */ 1 FROM information_schema.TABLES
                WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table
                  AND TABLE_TYPE = 'BASE TABLE'
                  AND EXISTS (SELECT 1 FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :public
                      AND TABLE_TYPE = 'VIEW')
            """), {"table": TABLE, "public": "restock_suggestion_daily_snapshot"}).scalar_one_or_none()
        else:
            exists = inspect(conn).has_table(TABLE)
        if exists:
            row = conn.execute(text(f"""
                SELECT /*+ MAX_EXECUTION_TIME(8000) */ run_id, generation FROM {TABLE}
                WHERE snapshot_date = :day
            """), {"day": snapshot_date}).mappings().first()
            if row and row["generation"] > 0:
                value = f"{snapshot_date}:{row['generation']}:{row['run_id'] or ''}"
                version = hashlib.sha256(value.encode("utf-8")).hexdigest()
    if expected is not None and expected != version:
        raise HTTPException(409, "备货快照已重新发布或版本不可用，请刷新后从第一页查看")
    return version
