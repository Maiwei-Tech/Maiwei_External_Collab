
"""写变更流水的统一入口 —— 所有「改了什么」都从这里进 plc_change_log。

★ 为什么要有这一层:13.6 万条历史事件里只有 4% 知道是谁干的、13.4% 扒得出旧值,
  因为每个写入方各写各的 JSON。存量补不回来了,但**新的不能再丢**。

★ 设计成 best-effort:记流水失败**绝不能**让业务操作失败。
  美工改派因为写日志报错而回滚,那是本末倒置。

★ actor_uid 强烈建议传。传不了(定时任务、影刀、导入脚本)就把 source 写清楚,
  别塞一个假的人名进去 —— 「不知道是谁」比「记错了人」好查。
"""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import text

MAX_VAL = 4000

_COLS = ("sku, domain, field, before_value, after_value, actor_uid, actor_name, "
         "source, reason, src_table, src_id, occurred_at")
_VALS = (":sku, :domain, :field, :before, :after, :actor_uid, :actor_name, "
         ":source, :reason, :src_table, :src_id, ")




_SQL_BY_DIALECT = {
    "sqlite": text(f"INSERT OR IGNORE INTO plc_change_log ({_COLS}) "
                   f"VALUES ({_VALS} CURRENT_TIMESTAMP)"),
    "mysql": text(f"INSERT IGNORE INTO plc_change_log ({_COLS}) "
                  f"VALUES ({_VALS} NOW())"),
}


def _sql_for(target) -> Any:
    name = ""
    try:
        name = (getattr(target, "dialect", None) or
                getattr(getattr(target, "engine", None), "dialect", None)).name
    except Exception:                                           # noqa: BLE001
        pass
    return _SQL_BY_DIALECT.get(name, _SQL_BY_DIALECT["mysql"])


def _clip(v: Any) -> Optional[str]:
    if v is None:
        return None
    s = str(v)
    return s[:MAX_VAL] + ("…" if len(s) > MAX_VAL else "")


def record(conn_or_engine, *, sku: str, domain: str, field: str,
           before: Any = None, after: Any = None,
           actor_uid: Optional[int] = None, actor_name: str = "",
           source: str = "portal", reason: str = "",
           src_table: str = "", src_id: str = "") -> bool:
    """记一条变更。传 conn 就并入调用方事务,传 engine 就自己开一个。

    ★ 值没变就不记 —— 流水里全是「A→A」会把真正的改动淹掉。
    ★ before 和 after 都空也不记,那不叫变更。
    """
    sku = str(sku or "").strip()
    if not sku or not field:
        return False
    b, a = _clip(before), _clip(after)
    if b == a:
        return False
    if b in (None, "") and a in (None, ""):
        return False
    params = {
        "sku": sku, "domain": domain, "field": field, "before": b, "after": a,
        "actor_uid": actor_uid, "actor_name": (actor_name or "").strip() or None,
        "source": source or "portal", "reason": (reason or "").strip() or None,
        "src_table": src_table or None, "src_id": src_id or None,
    }
    sql = _sql_for(conn_or_engine)
    try:
        if hasattr(conn_or_engine, "begin") and not hasattr(conn_or_engine, "execute"):
            with conn_or_engine.begin() as conn:      
                conn.execute(sql, params)
        else:                                          
            conn_or_engine.execute(sql, params)
        return True
    except Exception as exc:                           # noqa: BLE001
        
        print(f"[change-log] 记录失败(不影响业务): {type(exc).__name__}: {exc}")
        return False
