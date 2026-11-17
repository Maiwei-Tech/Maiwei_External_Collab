"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.engine import Engine

from .errors import display_saved_fba_error

log = logging.getLogger(__name__)

TABLE = "fba_shipment_run_event"
KINDS = ("info", "done", "warn", "error")  
MAX_TEXT = 1000
DEFAULT_LIMIT = 300

DDL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  run_id BIGINT NOT NULL COMMENT 'fba_shipment_run.id',
  kind VARCHAR(8) NOT NULL DEFAULT 'info' COMMENT 'info / done / warn / error,对应前端日志颜色',
  text VARCHAR(1000) NOT NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  KEY ix_fba_shipment_run_event_run (run_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci
  COMMENT='FBA 补货入库运行日志:一行一条,只追加;页面刷新后还在'
""".strip()


def record(engine: Engine, run_id: Any, message: str, kind: str = "info") -> bool:
    """给一票货追加一条日志。记上了返回 True;文案为空、与上一条重复、或写失败都返回 False。"""
    message = (message or "").strip()[:MAX_TEXT]
    if not message or not run_id:
        return False
    if kind not in KINDS:
        kind = "info"
    try:
        with engine.begin() as conn:
            last = conn.execute(
                text(f"SELECT text FROM {TABLE} WHERE run_id = :rid ORDER BY id DESC LIMIT 1"),
                {"rid": int(run_id)},
            ).scalar()
            if last == message:
                return False
            conn.execute(
                text(f"INSERT INTO {TABLE} (run_id, kind, text) VALUES (:rid, :kind, :text)"),
                {"rid": int(run_id), "kind": kind, "text": message},
            )
        return True
    except Exception as error:  # noqa: BLE001 —— 日志记不上不能拖垮主流程
        log.warning("FBA 运行日志没记上 run_id=%s「%s」: %s", run_id, message[:60], error)
        return False


def list_events(engine: Engine, run_id: Any, *, limit: int = DEFAULT_LIMIT) -> List[Dict[str, Any]]:
    """一票货的日志,老的在前。超过 limit 只保留最新的那些。查失败返回空列表(前端退回现推)。"""
    if not run_id:
        return []
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT id, kind, text, created_at FROM {TABLE}"
                    " WHERE run_id = :rid ORDER BY id DESC LIMIT :limit"
                ),
                {"rid": int(run_id), "limit": int(limit)},
            ).mappings().all()
    except Exception as error:  # noqa: BLE001
        log.warning("FBA 运行日志读取失败 run_id=%s: %s", run_id, error)
        return []
    return [
        {
            "id": row["id"],
            "kind": row["kind"] if row["kind"] in KINDS else "info",
            "text": display_saved_fba_error(row["text"]) if row["kind"] == "error" else row["text"],
            "at": row["created_at"].isoformat(sep=" ", timespec="seconds") if row["created_at"] else None,
        }
        for row in reversed(rows)
    ]
