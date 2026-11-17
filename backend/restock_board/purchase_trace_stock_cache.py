"""Read existing signed evidence from the stock tool; no cache creation or HTTP."""
from datetime import datetime, timedelta, timezone
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3


def allow_stock_fallback(cache):
    """旧号码校验失败不否定独立库存证明；当前状态和管理员撤销仍优先。"""
    return cache is None or (
        cache.status == 'unavailable' and not cache.result
        and (cache.last_error or {}).get('error_kind') in (None, 'phone_verification')
    )


def signed_results(tracks, at):
    directory = os.getenv('STOCK_QUERY_DATA_DIR', '')
    if not directory or not tracks:
        return {}
    path = Path(directory) / 'trace.sqlite3'
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        return {}
    at = at if at.tzinfo else at.replace(tzinfo=timezone(timedelta(hours=8)))
    result = {}
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0.2)) as conn:
            for track in tracks:
                row = conn.execute('''SELECT carrier,status,signed_at,queried_at,events,resolution_version
                    FROM trace_cache WHERE number=?''', (track['tracking'],)).fetchone()
                if not row:
                    continue
                carrier, status, signed_at, queried_at, events, version = row
                if carrier != track['carrier'] or status != 'signed' or version != 1:
                    continue
                queried = datetime.fromtimestamp(float(queried_at), at.tzinfo)
                signed = datetime.fromisoformat(signed_at) if signed_at else None
                if queried > at or signed is None or signed.tzinfo is None or signed > at:
                    continue
                history = json.loads(events) if events else []
                if not isinstance(history, list):
                    continue
                result[track['key']] = dict(status='signed', signed_at=signed.isoformat(),
                    queried_at=queried.isoformat(), source='stock_query_cache',
                    history=[dict(time=item.get('time'), description=item['desc']) for item in history[:50]
                        if isinstance(item, dict) and isinstance(item.get('desc'), str)])
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
        return {}
    return result
