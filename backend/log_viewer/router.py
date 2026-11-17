"""log_viewer.router — admin-only 在线日志查看。

GET /api/admin/logs        查询当前/指定/全部保留日志,返回最后 N 条匹配记录
GET /api/admin/logs/files  列出 app.log 及其轮转备份

安全:只在 LOG_DIR 内开文件;file 参数严格按 basename 白名单(app.log / app.log.N)
校验,杜绝路径穿越。全部端点 require_admin。
"""
import os
import re
from collections import deque
from typing import Iterable, Iterator, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from auth.dependencies import require_admin
from auth.models import User
from log_viewer.metrics import snapshot as metrics_snapshot
from log_viewer.setup import LOG_DIR, LOG_FILENAME

router = APIRouter(prefix="/api/admin/logs", tags=["网站日志(admin)"])


_FILENAME_RE = re.compile(r"^app\.log(\.\d+)?$")


_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}$")

_VALID_LEVELS = {"ALL", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class LogEntry(BaseModel):
    ts: Optional[str] = None
    level: Optional[str] = None
    logger: Optional[str] = None
    message: str
    source_file: Optional[str] = None


class LogFileInfo(BaseModel):
    name: str
    size_bytes: int


class LogResponse(BaseModel):
    file: str
    size_bytes: int
    returned: int
    entries: List[LogEntry]
    files: List[LogFileInfo]


class RouteMetric(BaseModel):
    route: str
    samples: int
    total: int
    errors: int
    avg_ms: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float


def _resolve_log_path(name: str):
    """把用户传入的文件名安全解析为 LOG_DIR 下的真实路径,非法直接 400。"""
    if not _FILENAME_RE.match(name):
        raise HTTPException(status_code=400, detail="非法日志文件名")
    path = (LOG_DIR / name).resolve()
    
    if path.parent != LOG_DIR.resolve():
        raise HTTPException(status_code=400, detail="非法日志路径")
    return path


def _iter_entries(raw_lines: Iterable[str]) -> Iterator[LogEntry]:
    """逐条解析完整记录，异常栈跟随上一条；不把整个日志载入内存。"""
    entry = None
    for line in raw_lines:
        line = line.rstrip("\r\n")
        parts = line.split(" | ", 3)
        if len(parts) == 4 and _TS_RE.match(parts[0]):
            if entry is not None:
                yield entry
            entry = LogEntry(
                ts=parts[0], level=parts[1], logger=parts[2], message=parts[3]
            )
        elif entry is not None:
            entry.message += "\n" + line
        else:
            entry = LogEntry(message=line)
    if entry is not None:
        yield entry


@router.get("", response_model=LogResponse)
def tail_logs(
    lines: int = Query(200, ge=1, le=2000),
    level: str = Query("ALL"),
    q: Optional[str] = Query(None),
    file: str = Query(LOG_FILENAME),
    _: User = Depends(require_admin),
):
    level = (level or "ALL").upper()
    if level not in _VALID_LEVELS:
        level = "ALL"

    if file != "all":
        _resolve_log_path(file)
    files = _list_log_files()
    selected = files if file == "all" else [f for f in files if f.name == file]
    needle = (q or "").lower()
    entries: List[LogEntry] = []
    
    for info in selected:
        matches = deque(maxlen=lines - len(entries))
        try:
            with _resolve_log_path(info.name).open(encoding="utf-8", errors="replace") as stream:
                for entry in _iter_entries(stream):
                    if level != "ALL" and entry.level != level:
                        continue
                    if (needle and needle not in entry.message.lower()
                            and needle not in (entry.logger or "").lower()):
                        continue
                    entry.source_file = info.name
                    matches.append(entry)
        except FileNotFoundError:
            
            continue
        entries = list(matches) + entries
        if len(entries) == lines:
            break
    return LogResponse(
        file=file, size_bytes=sum(f.size_bytes for f in selected),
        returned=len(entries), entries=entries, files=files,
    )


@router.get("/metrics", response_model=List[RouteMetric])
def endpoint_metrics(
    limit: int = Query(100, ge=1, le=500),
    _: User = Depends(require_admin),
):
    """端点延迟 p50/p95/p99 快照(进程内,按 p95 降序)。多 worker 下为当前 worker 视角。"""
    return metrics_snapshot(limit=limit)


@router.get("/files", response_model=List[LogFileInfo])
def list_log_files(_: User = Depends(require_admin)):
    return _list_log_files()


def _list_log_files() -> List[LogFileInfo]:
    out: List[LogFileInfo] = []
    if LOG_DIR.exists():
        for name in os.listdir(LOG_DIR):
            if _FILENAME_RE.match(name):
                try:
                    p = _resolve_log_path(name)
                    if p.is_file():
                        out.append(LogFileInfo(name=name, size_bytes=p.stat().st_size))
                except (OSError, HTTPException):
                    continue
    
    def _order(info):
        if info.name == LOG_FILENAME:
            return (0, 0)
        try:
            return (1, int(info.name.rsplit(".", 1)[1]))
        except (IndexError, ValueError):
            return (1, 0)

    out.sort(key=_order)
    return out
