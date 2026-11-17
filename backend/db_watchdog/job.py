"""See the collaboration README for environment and data scope."""
import logging
import re
import time
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, text

from config import config
from db_url import build_board_db_url

logger = logging.getLogger(__name__)

DEFAULT_LONG_QUERY_SECONDS = 300
COOLDOWN_SECONDS = 3600
SQL_HEAD_CHARS = 200
MAX_ROWS = 20


LOOP_SIGNATURE_REGEXP = "fba_history.*sid *= *[0-9]"
LOOP_SIGNATURE_MIN_SECONDS = 10


_LAST_ALERTED: Dict[str, float] = {}
_engine = None


def _cfg() -> dict:
    section = config.get("db_watchdog")
    return section if isinstance(section, dict) else {}


def _business_engine():
    """单连接 + 5 秒语句上限:看门狗自己绝不能成为慢查询。"""
    global _engine
    if _engine is None:
        _engine = create_engine(
            build_board_db_url(charset=True),
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=1,
            max_overflow=0,
            pool_timeout=5,
            connect_args={
                "connect_timeout": 5,
                "init_command": "SET SESSION MAX_EXECUTION_TIME=5000",
                "read_timeout": 10,
                "write_timeout": 10,
                "ssl_disabled": True,
            },
        )
    return _engine


def _fetch_rows(threshold_seconds: int) -> List[Dict[str, Any]]:
    with _business_engine().connect() as conn:
        rows = conn.execute(text("""
            SELECT ID AS id, USER AS user, HOST AS host, SUBSTRING_INDEX(HOST, ':', 1) AS client,
                   DB AS db, TIME AS seconds, STATE AS state, LEFT(INFO, 2000) AS sql_text
            FROM information_schema.PROCESSLIST
            WHERE COMMAND = 'Query' AND INFO IS NOT NULL AND ID <> CONNECTION_ID()
              AND (TIME >= :threshold OR (TIME >= :sig_min AND INFO REGEXP :sig))
            ORDER BY TIME DESC
            LIMIT :max_rows
        """), {"threshold": threshold_seconds, "sig_min": LOOP_SIGNATURE_MIN_SECONDS,
               "sig": LOOP_SIGNATURE_REGEXP, "max_rows": MAX_ROWS}).mappings().all()
    return [dict(r) for r in rows]


def _fetch_context(ids: List[int]) -> Dict[str, Any]:
    """留档用的现场:此刻各来源的连接数,以及长查询连接的客户端指纹(驱动 / 进程号 / 系统)。

    `session_connect_attrs` 要 performance_schema 读权限,业务账号 mwkj 没有 —— 读不到就把原因
    记进档案,不影响告警;以后给看门狗换成有该只读权限的账号,指纹会自动出现在运行日志里。
    """
    context: Dict[str, Any] = {}
    with _business_engine().connect() as conn:
        context["hosts"] = [dict(r) for r in conn.execute(text("""
            SELECT SUBSTRING_INDEX(HOST, ':', 1) AS client, COMMAND AS command, COUNT(*) AS n
            FROM information_schema.PROCESSLIST
            GROUP BY client, command
            ORDER BY n DESC
        """)).mappings().all()]
        params = {f"id{i}": int(v) for i, v in enumerate(ids)}
        placeholders = ", ".join(f":{k}" for k in params) or "NULL"
        try:
            rows = conn.execute(text(f"""
                SELECT PROCESSLIST_ID AS id, ATTR_NAME AS name, ATTR_VALUE AS value
                FROM performance_schema.session_connect_attrs
                WHERE PROCESSLIST_ID IN ({placeholders})
            """), params).mappings().all()
            attrs: Dict[str, Dict[str, Any]] = {}
            for r in rows:
                attrs.setdefault(str(r["id"]), {})[r["name"]] = r["value"]
            context["connect_attrs"] = attrs
        except Exception as exc:  # noqa: BLE001 —— 权限不足等,留档原因即可
            context["connect_attrs"] = {"error": str(exc)[:300]}
    return context


def _shape(sql_text: str) -> str:
    """语句形状:压平空白,字符串/数字字面量归一,逐店循环的每条都落到同一形状。"""
    s = " ".join((sql_text or "").split())
    s = re.sub(r"'(?:[^'\\]|\\.)*'", "?", s)
    s = re.sub(r"\b\d+(?:\.\d+)?\b", "N", s)
    return s


def pick_new_alerts(rows: List[Dict[str, Any]], now: float, last_alerted: Dict[str, float],
                    cooldown_seconds: float) -> List[Dict[str, Any]]:
    """按「来源 + 语句形状」分组;冷却期内报过的组不再报。会更新 last_alerted。"""
    groups: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        key = f"{row['client']}|{_shape(row['sql_text'])}"
        group = groups.setdefault(key, {"sample": row, "count": 0})
        group["count"] += 1
        if row["seconds"] > group["sample"]["seconds"]:
            group["sample"] = row
    fresh = []
    for key, group in groups.items():
        last = last_alerted.get(key)
        if last is not None and now - last < cooldown_seconds:
            continue
        last_alerted[key] = now
        fresh.append(group)
    return sorted(fresh, key=lambda g: -g["sample"]["seconds"])


def build_alert_text(groups: List[Dict[str, Any]], threshold_seconds: int) -> Optional[str]:
    if not groups:
        return None
    lines = [f"【业务库长查询】有语句已跑超过 {threshold_seconds // 60} 分钟(只告警,未 KILL):"]
    for group in groups:
        row = group["sample"]
        head = " ".join((row["sql_text"] or "").split())[:SQL_HEAD_CHARS]
        same = f",同类共 {group['count']} 条" if group["count"] > 1 else ""
        source = row.get("host") or row["client"]  
        lines.append(f"- 已跑 {row['seconds']} 秒 · 来源 {source} · 连接 {row['id']}{same}:{head}")
    lines.append("来源 192.0.2.1 = 经 DDNS 进来的局域网机器(门户也在其中)。"
                 "排查与处置见 docs/operations/2026-09-28-BI-500-业务库过载.md")
    return "\n".join(lines)


def _send(receive_id: str, body: str, receive_type: str) -> None:
    from data_freshness.job import _verified_ops_client
    from feishu.service import send_text

    outcome = send_text(receive_id, body, receive_type, client=_verified_ops_client())
    logger.info("event=db_watchdog.alert.sent ok=%s detail=%s", outcome.get("ok"),
                outcome.get("message_id") or outcome.get("error"))


def run_db_watchdog_job() -> Optional[Dict[str, Any]]:
    """有长查询时返回现场档案 —— scheduler_admin 会原样存进 scheduler_job_run_logs.details_json
    (管理页「运行日志」可查)。冷却期内不再私信,但每次看到都留档。没有长查询返回 None。"""
    cfg = _cfg()
    try:
        threshold = int(cfg.get("long_query_seconds") or DEFAULT_LONG_QUERY_SECONDS)
    except (TypeError, ValueError):
        threshold = DEFAULT_LONG_QUERY_SECONDS
    rows = _fetch_rows(threshold)
    if not rows:
        return None
    for row in rows:
        logger.info("event=db_watchdog.long_query id=%s host=%s seconds=%s state=%s sql=%s",
                    row["id"], row.get("host") or row["client"], row["seconds"], row["state"],
                    " ".join((row["sql_text"] or "").split())[:SQL_HEAD_CHARS])
    over_threshold = [r for r in rows if r["seconds"] >= threshold]  
    body = build_alert_text(pick_new_alerts(over_threshold, time.time(), _LAST_ALERTED, COOLDOWN_SECONDS),
                            threshold)
    if body is not None:
        receive_id = str(cfg.get("alert_receive_id") or "").strip()
        if receive_id:
            _send(receive_id, body, str(cfg.get("alert_receive_type") or "user_id"))
        else:
            logger.warning("event=db_watchdog.alert.log_only detail=未配置 alert_receive_id,告警只落日志\n%s", body)
    evidence: Dict[str, Any] = {
        "processed": len(rows),
        "threshold_seconds": threshold,
        "alerted": body is not None,
        "long_queries": [
            {"id": r["id"], "host": r.get("host"), "user": r.get("user"), "db": r.get("db"),
             "seconds": r["seconds"], "state": r.get("state"), "sql": r.get("sql_text")}
            for r in rows
        ],
    }
    try:
        evidence.update(_fetch_context([r["id"] for r in rows]))
    except Exception as exc:  # noqa: BLE001 —— 现场补充失败不影响已发出的告警和主体档案
        evidence["context_error"] = str(exc)[:300]
    return evidence
