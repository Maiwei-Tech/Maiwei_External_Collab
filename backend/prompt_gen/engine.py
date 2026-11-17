"""「套图直出」(legacy)与「套图直出 测试版」(vnext)怎么区分。

两条流程的任务和历史同表,只靠输入快照里的 workflow 区分 —— 并行接入刻意不加列、不做迁移。
列表按 tab 分开、执行位按道分开(ai_generation_queue),都得在 SQL 里按快照原文筛。
单独成模块是因为 ai_generation_queue 也要用,放在 prompt_gen.jobs 里会循环导入。
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import or_





VNEXT_SNAPSHOT_MARKER = '"workflow": "vnext"'


def drawdev_engine_clause(snapshot_column: Any, engine: str) -> Any:
    """SQL predicate that keeps only one engine's rows, judged by snapshot text."""
    if engine not in {"legacy", "vnext"}:
        raise ValueError("engine must be legacy or vnext")
    is_vnext = snapshot_column.like(f"%{VNEXT_SNAPSHOT_MARKER}%")
    if engine == "vnext":
        return is_vnext
    return or_(snapshot_column.is_(None), ~is_vnext)


def drawdev_job_engine(row: Any) -> str:
    """Python-side twin of drawdev_engine_clause for one loaded row."""
    try:
        snapshot = json.loads(row.input_snapshot_json or "")
    except Exception:
        snapshot = {}
    return (
        "vnext"
        if isinstance(snapshot, dict) and snapshot.get("workflow") == "vnext"
        else "legacy"
    )
