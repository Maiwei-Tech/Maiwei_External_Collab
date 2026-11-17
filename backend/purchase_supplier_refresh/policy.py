"""Calendar policy. Polls check due slots; they do not fetch ERP every poll."""
from datetime import datetime, timedelta
import os
from zoneinfo import ZoneInfo

CN = ZoneInfo('Asia/Shanghai')
KINDS = ('supplier_catalog', 'purchase_negotiation')
DAILY_TIMES = {'supplier_catalog': (4, 30), 'purchase_negotiation': (5, 30)}
WINDOW_END = (7, 0)
LABELS = {
    'supplier_catalog': '每日凌晨04:30起更新，失败保留上次成功数据',
    'purchase_negotiation': '每日凌晨05:30起更新，失败保留上次成功数据',
}


def local_now():
    return datetime.now(CN)


def slots(kind, now=None):
    now = (now or local_now()).astimezone(CN)
    if kind not in DAILY_TIMES:
        raise ValueError('unknown refresh kind')
    hour, minute = DAILY_TIMES[kind]
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due > now:
        due -= timedelta(days=1)
    return due, due + timedelta(days=1)


def in_refresh_window(kind, now):
    """Heavy reads/retries stay in the quiet period, including restarts."""
    hour, minute = DAILY_TIMES[kind]
    now = now.astimezone(CN)
    start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    end = now.replace(hour=WINDOW_END[0], minute=WINDOW_END[1], second=0, microsecond=0)
    return start <= now < end


def next_attempt(kind, earliest):
    """A failed late-night attempt must not schedule a heavy daytime retry."""
    earliest = earliest.astimezone(CN)
    hour, minute = DAILY_TIMES[kind]
    start = earliest.replace(hour=hour, minute=minute, second=0, microsecond=0)
    end = earliest.replace(hour=WINDOW_END[0], minute=WINDOW_END[1], second=0, microsecond=0)
    if earliest < start:
        return start
    if earliest >= end:
        return start + timedelta(days=1)
    return earliest


def plan(kind, now=None):
    due, upcoming = slots(kind, now)
    return {'schedule': LABELS[kind], 'timezone': 'Asia/Shanghai',
            'due_at': due.isoformat(), 'next_update_at': upcoming.isoformat()}


def release_mode():
    mode = os.getenv('PURCHASE_SUPPLIER_RELEASE_MODE', 'ai').strip()
    if mode not in ('base', 'ai'):
        raise ValueError('采购供应商发布模式无效，只允许base或ai')
    return mode
