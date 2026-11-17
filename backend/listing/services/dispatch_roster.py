
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import datetime as _dt
import threading
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

ROSTER_TABLE = "listing_artwork_dispatch_roster"

_ensure_lock = threading.Lock()
_ensured = False


def ensure_table(engine: Engine) -> None:
    """建表。★ 只允许从**写**路径调(设置名单时),绝不能挂在读请求上 ——
    仓库有实锤事故:读请求里跑 DDL 把表锁住,PG 连接池雪崩、全站卡死。
    读路径遇到表不存在时走 fail-soft 返回空名单(见 active_deputies)。"""
    global _ensured
    if _ensured:
        return
    with _ensure_lock:
        if _ensured:
            return
        try:
            with engine.begin() as conn:
                conn.execute(text(f"""
                    CREATE TABLE IF NOT EXISTS {ROSTER_TABLE} (
                      id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                      name VARCHAR(64) NOT NULL,
                      role VARCHAR(16) NOT NULL DEFAULT 'deputy',
                      from_dt DATETIME NOT NULL,
                      to_dt DATETIME NOT NULL,
                      note VARCHAR(255) NULL,
                      set_by VARCHAR(64) NULL,
                      set_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                      revoked TINYINT(1) NOT NULL DEFAULT 0,
                      PRIMARY KEY (id),
                      KEY idx_roster_window (to_dt, from_dt, revoked)
                    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
                """))
            _ensured = True
        except Exception as exc:                               # noqa: BLE001
            print(f"[dispatch-roster] 建表失败(功能降级不阻塞): {exc}")


def active_deputies(engine: Engine, *, at: Optional[_dt.datetime] = None) -> List[str]:
    """当前生效期内的代理人姓名。

    ★ fail-soft:表还没建(未部署/刚发版)时返回空列表,而不是抛异常 ——
      派单 ACL 读不到名单就退回「只有 admin + 负责人」,是安全的那一侧。
    """
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(
                f"SELECT name FROM {ROSTER_TABLE} "
                "WHERE revoked = 0 AND from_dt <= :now AND to_dt >= :now"),
                {"now": at or _dt.datetime.now()}).all()
        return [str(r[0]).strip() for r in rows if str(r[0] or "").strip()]
    except Exception:                                          # noqa: BLE001
        return []


def is_active_deputy(engine: Engine, name: str) -> bool:
    n = (name or "").strip()
    if not n:
        return False
    return n in set(active_deputies(engine))


def list_roster(engine: Engine, *, include_expired: bool = True) -> List[Dict[str, Any]]:
    """名单全量(设置页用)。带 active 标记,过期的也列出来 —— 谁在什么时候
    代过班是审计信息,不该因为过期就看不见。"""
    try:
        with engine.connect() as conn:
            rows = conn.execute(text(
                f"""SELECT id, name, role, from_dt, to_dt, note, set_by, set_at,
                           revoked,
                           (revoked = 0 AND from_dt <= NOW() AND to_dt >= NOW())
                               AS is_active
                    FROM {ROSTER_TABLE}
                    {'' if include_expired else 'WHERE to_dt >= NOW() AND revoked = 0'}
                    ORDER BY is_active DESC, from_dt DESC, id DESC""")).mappings().all()
        return [dict(r) for r in rows]
    except Exception as exc:                                   # noqa: BLE001
        print(f"[dispatch-roster] 读名单失败: {exc}")
        return []


def add_deputy(engine: Engine, *, name: str, from_dt: _dt.datetime,
               to_dt: _dt.datetime, set_by: str = "",
               note: str = "") -> Dict[str, Any]:
    """加一条代理。**必须**有生效期 —— 无期限授权就是另一个 admin。"""
    n = (name or "").strip()
    if not n:
        raise ValueError("代理人姓名必填")
    if not from_dt or not to_dt:
        raise ValueError("生效期必填(开始与结束都要)")
    if to_dt <= from_dt:
        raise ValueError("结束时间必须晚于开始时间")
    
    if (to_dt - from_dt).days > 90:
        raise ValueError("单次代理不得超过 90 天;长期变更请改负责人设置")
    ensure_table(engine)
    with engine.begin() as conn:
        conn.execute(text(
            f"INSERT INTO {ROSTER_TABLE} (name, role, from_dt, to_dt, note, set_by) "
            "VALUES (:n, 'deputy', :f, :t, :note, :by)"),
            {"n": n, "f": from_dt, "t": to_dt,
             "note": (note or "").strip()[:255] or None,
             "by": (set_by or "").strip() or None})
    return {"ok": True, "name": n, "from": from_dt.isoformat(),
            "to": to_dt.isoformat()}


def revoke(engine: Engine, *, roster_id: int, by: str = "") -> Dict[str, Any]:
    """撤销一条(不物理删除 —— 谁代过班是审计信息)。"""
    ensure_table(engine)
    with engine.begin() as conn:
        n = conn.execute(text(
            f"UPDATE {ROSTER_TABLE} SET revoked = 1 WHERE id = :i AND revoked = 0"),
            {"i": int(roster_id)}).rowcount or 0
    return {"ok": n > 0, "revoked": int(n)}
