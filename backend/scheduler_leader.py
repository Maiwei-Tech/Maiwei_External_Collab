"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import socket
from typing import Optional

_sentinel_sock: Optional[socket.socket] = None  


def _truthy(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "yes", "on")


def _try_bind_leader() -> bool:
    """抢占 sentinel 端口;成功返回 True 并把 socket 挂到模块全局保活。"""
    global _sentinel_sock
    if _sentinel_sock is not None:
        return True  
    port = int(os.environ.get("SCHEDULER_LOCK_PORT", "47000"))
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    
    excl = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
    if excl is not None:
        try:
            s.setsockopt(socket.SOL_SOCKET, excl, 1)
        except OSError:
            pass
    try:
        s.bind(("127.0.0.1", port))
        
        _sentinel_sock = s
        return True
    except OSError:
        s.close()
        return False


def should_run_scheduled_jobs() -> bool:
    """本进程是否应注册并运行定时任务。

    - 未启用选举(默认)→ True(单进程现状,行为不变)。
    - 启用选举 → 抢到 sentinel 端口的那个 worker 才 True。
    """
    if not _truthy(os.environ.get("SCHEDULER_LEADER_ELECTION", "")):
        return True
    return _try_bind_leader()
