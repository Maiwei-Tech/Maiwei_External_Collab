"""Scheduler-only, durable health notifications for artwork's Superbed mirror.

The caller holds the mirror worker lock and supplies a complete queue snapshot.
This module never reads images, changes delivery records, or starts a worker.
"""
import json
import logging
import math
import os
from pathlib import Path
import re
import time

import requests

from local_image_store import _write_atomic


logger = logging.getLogger(__name__)
WARNING_AGE = 30 * 60
CRITICAL_AGE = 24 * 60 * 60
WARNING_FAILURES = 5
CRITICAL_PENDING = 1000
COOLDOWN = {"warning": 6 * 60 * 60, "critical": 60 * 60}
RETRY_SECONDS = 60
_LEVELS = {"warning": 1, "critical": 2}
_HOOK = re.compile(
    r"https://open\.feishu\.cn/open-apis/bot/v2/hook/"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _metrics(pending_count, oldest_pending_age, blocked_count,
             consecutive_failures, invalid_count, queue_unavailable):
    counters = {"pending_count": pending_count, "blocked_count": blocked_count,
                "consecutive_failures": consecutive_failures, "invalid_count": invalid_count}
    if (any(type(value) is not int or value < 0 for value in counters.values())
            or not _number(oldest_pending_age) or type(queue_unavailable) is not bool):
        raise ValueError("invalid_health_metrics")
    return {**counters, "oldest_pending_age": oldest_pending_age if pending_count else 0,
            "queue_unavailable": queue_unavailable}


def _level(metrics):
    if (metrics["blocked_count"] or metrics["invalid_count"] or metrics["queue_unavailable"]
            or metrics["pending_count"] >= CRITICAL_PENDING
            or metrics["oldest_pending_age"] >= CRITICAL_AGE):
        return "critical"
    if (metrics["consecutive_failures"] >= WARNING_FAILURES
            or metrics["oldest_pending_age"] >= WARNING_AGE):
        return "warning"
    return "healthy"


def _load(path):
    try:
        with path.open(encoding="utf-8") as handle:
            data = handle.read(16 * 1024 + 1)
    except FileNotFoundError:
        return {"version": 1, "last_sent_level": None, "last_sent_at": 0,
                "sent_at": {"warning": None, "critical": None}, "pending": None}
    if len(data) > 16 * 1024:
        raise ValueError("invalid_health_state")
    row = json.loads(data)
    if (not isinstance(row, dict) or row.get("version") != 1
            or row.get("last_sent_level") not in (None, "warning", "critical")
            or not _number(row.get("last_sent_at"))):
        raise ValueError("invalid_health_state")
    sent_at = row.get("sent_at", {level: row["last_sent_at"] if row["last_sent_level"] == level else None
                                  for level in _LEVELS})
    if (not isinstance(sent_at, dict) or set(sent_at) != set(_LEVELS)
            or any(value is not None and not _number(value) for value in sent_at.values())):
        raise ValueError("invalid_health_state")
    pending = row.get("pending")
    if pending is not None and (
            not isinstance(pending, dict)
            or pending.get("event") not in ("warning", "critical", "recovery")
            or pending.get("target") not in _LEVELS or not _number(pending.get("retry_at"))):
        raise ValueError("invalid_health_state")
    return {"version": 1, "last_sent_level": row["last_sent_level"],
            "last_sent_at": row["last_sent_at"], "sent_at": sent_at, "pending": pending}


def _write(path, state):
    _write_atomic(path, json.dumps(state, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def _desired(state, level, now):
    previous = state["last_sent_level"]
    if level == "healthy":
        if previous:
            return "recovery", previous
        return None
    if previous and _LEVELS[level] > _LEVELS[previous]:
        return level, level
    last_sent = state["sent_at"][level]
    if ((last_sent is None or now - last_sent >= COOLDOWN[level])
            and (previous is None or now - state["last_sent_at"] >= COOLDOWN[level])):
        return level, level
    return None


def _payload(event, metrics):
    titles = {"warning": "【一般告警】美工备用图床同步异常",
              "critical": "【严重告警】美工备用图床同步需核查",
              "recovery": "【恢复通知】美工备用图床同步已解除告警阈值"}
    lines = [titles[event],
             f"待同步：{metrics['pending_count']} 张",
             f"最老等待：{int(metrics['oldest_pending_age'] // 60)} 分钟",
             f"连续同步失败：{metrics['consecutive_failures']} 次",
             f"待核查原图：{metrics['blocked_count']} 张",
             f"异常队列记录：{metrics['invalid_count']} 条",
             "队列读取：" + ("异常" if metrics["queue_unavailable"] else "正常")]
    if event == "recovery":
        lines.append("当前已解除告警阈值；仍可能有新图片正常等待同步。")
    else:
        lines.append("请核查服务器原图、镜像队列及Superbed连接和配置；待核查不代表已确认丢图。")
    lines.append("镜像告警不撤销既有交付、审核或绩效记录。")
    return {"msg_type": "text", "content": {"text": "\n".join(lines)}}


def _post(target, body):
    hook = os.environ.get(f"LISTING_ARTWORK_MIRROR_{target.upper()}_WEBHOOK", "").strip()
    if not _HOOK.fullmatch(hook):
        raise ValueError("invalid_alert_webhook")
    response = requests.post(hook, json=body, timeout=(3, 5), allow_redirects=False)
    try:
        if not 200 <= response.status_code < 300:
            raise ValueError("webhook_http_failed")
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError("webhook_result_invalid")
        codes = [data[key] for key in ("code", "errcode") if key in data]
        if not codes or any(type(code) not in (int, str) or code not in (0, "0") for code in codes):
            raise ValueError("webhook_result_failed")
    finally:
        response.close()


def check_health(root, *, pending_count, oldest_pending_age, blocked_count,
                 consecutive_failures, invalid_count=0, queue_unavailable=False, now=None):
    """Observe one locked scheduler snapshot and send at most one notification.

    ``oldest_pending_age`` is seconds; counters cover the whole active queue,
    including tasks waiting for retry. Failed sends stay pending and retry after
    60 seconds. Escalation bypasses cooldown; a severity decrease does not.
    Same-level cooldown persists across recovery to suppress threshold flapping.
    Recovery goes to the last successfully notified severity's configured hook.
    The caller persists the cross-round count of actual failed image attempts.
    """
    if (os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler"
            or os.environ.get("LISTING_ARTWORK_RETRY_DISABLED") == "1"):
        return {"skipped": "disabled_or_role"}
    try:
        metrics = _metrics(pending_count, oldest_pending_age, blocked_count,
                           consecutive_failures, invalid_count, queue_unavailable)
        now = time.time() if now is None else now
        if not _number(now):
            raise ValueError("invalid_health_time")
    except ValueError:
        logger.warning("event=listing.artwork_mirror.alert_metrics_invalid")
        return {"skipped": "invalid_metrics"}
    level = _level(metrics)
    path = Path(root) / "health.json"
    try:
        state = _load(path)
        desired = _desired(state, level, now)
        state.update(level=level, observed_at=now, metrics=metrics)
        if desired is None:
            state["pending"] = None
            _write(path, state)
            return {"level": level, "notification": "cooldown" if level != "healthy" else "not_needed"}
        event, target = desired
        pending = state["pending"]
        if pending and (pending["event"], pending["target"]) == desired and now < pending["retry_at"]:
            _write(path, state)
            return {"level": level, "event": event, "notification": "retry_wait"}
        
        
        state["pending"] = {"event": event, "target": target, "retry_at": now + RETRY_SECONDS}
        _write(path, state)
    except (OSError, ValueError, TypeError):
        logger.warning("event=listing.artwork_mirror.alert_state_unavailable")
        return {"level": level, "notification": "state_unavailable"}
    try:
        _post(target, _payload(event, metrics))
    except Exception as exc:
        
        logger.warning("event=listing.artwork_mirror.alert_send_failed error_type=%s", type(exc).__name__)
        return {"level": level, "event": event, "notification": "failed"}
    state.update(last_sent_level=None if event == "recovery" else target,
                 last_sent_at=now, pending=None)
    if event != "recovery":
        state["sent_at"][target] = now
    try:
        _write(path, state)
    except (OSError, ValueError, TypeError):
        logger.warning("event=listing.artwork_mirror.alert_receipt_unavailable")
        return {"level": level, "event": event, "notification": "receipt_unavailable"}
    return {"level": level, "event": event, "notification": "sent"}
