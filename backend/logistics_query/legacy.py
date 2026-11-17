"""Read existing stock evidence during cutover; never create or change SQLite files."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3

from restock_board.purchase_tracking import CST
from stock_check.core.stock_trace import RESOLUTION_VERSION


def cached_trace(tracking, carrier, path=None):
    if path is None:
        directory = os.getenv('STOCK_QUERY_DATA_DIR')
        if not directory or os.name != 'posix':
            return None
        root = Path(directory)
        try:
            if (not root.is_absolute() or root.is_symlink() or not root.is_dir()
                    or root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077):
                return None
        except OSError:
            return None
        path = root / 'trace.sqlite3'
    path = Path(path).absolute()
    try:
        if (path.is_symlink() or not path.is_file()
                or path.resolve().is_relative_to(Path('/service/feishu_app1'))):
            return None
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0.3)) as conn:
            columns = {c[1] for c in conn.execute('PRAGMA table_info(trace_cache)')}
            events_column = 'events' if 'events' in columns else 'NULL'
            version_column = 'resolution_version' if 'resolution_version' in columns else '0'
            row = conn.execute(f'SELECT carrier,status,signed_at,queried_at,{events_column},{version_column} '
                               'FROM trace_cache WHERE number=?', (tracking,)).fetchone()
        if not row or row[0] != carrier or row[1] not in {'signed', 'shipping'}:
            return None
        
        if row[5] > RESOLUTION_VERSION:
            return None
        checked = datetime.fromtimestamp(float(row[3]), CST).replace(tzinfo=None)
        try:
            events = json.loads(row[4]) if row[4] else []
        except ValueError:
            events = []  
        history = [{'time': e.get('time'), 'description': e.get('desc', '')}
                   for e in events if isinstance(e, dict)] if isinstance(events, list) else []
        return {'status': 'signed' if row[1] == 'signed' else 'not_confirmed',
                'signed_at': row[2], 'history': history, 'carrier': carrier}, checked
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
        return None
