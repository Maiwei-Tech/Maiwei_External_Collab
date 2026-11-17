"""Bounded, resumable native GET collection into a private local SQLite archive.

No Portal database, approval creation, payment, or notifications. An archive has
one immutable flow/time scope. Re-running continues its incomplete pages/details.
"""
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from approval.payment_statistics_import import APPROVAL_CODE as OLD_PAYMENT_CODE, raw_digest
from .expense_history_import import FLOW_NAMES

ALLOWED_CODES = frozenset((OLD_PAYMENT_CODE, *FLOW_NAMES))


class HistoryReadError(RuntimeError):
    pass


class FeishuHistoryReader:
    """Verified OPS identity; all requests have short connect/read timeouts."""
    def __init__(self):
        import requests
        from config import config
        from feishu.ops_client import EXPECTED_BOT_NAME
        self._requests = requests
        cfg = config.get('feishu_ops', {})
        if not cfg.get('enabled') or cfg.get('bot_name') != EXPECTED_BOT_NAME:
            raise HistoryReadError('ops_identity_not_configured')
        for key in ('app_id', 'app_secret'):
            value = cfg.get(key)
            if (not isinstance(value, str) or not value.strip() or value.startswith(('REPLACE', '${', 'YOUR_'))
                    or any(c.isspace() for c in value)):
                raise HistoryReadError('ops_credentials_not_configured')
        data = self._call('POST', '/auth/v3/tenant_access_token/internal',
                          json={'app_id': cfg['app_id'], 'app_secret': cfg['app_secret']})
        self._access = data.get('tenant_access_token')
        if not isinstance(self._access, str) or not self._access:
            raise HistoryReadError('ops_token_invalid')
        if self._call('GET', '/bot/v3/info').get('bot', {}).get('app_name') != EXPECTED_BOT_NAME:
            raise HistoryReadError('ops_identity_mismatch')

    def _call(self, method, path, **kwargs):
        headers = {'Authorization': 'Bearer ' + self._access} if hasattr(self, '_access') else {}
        try:
            response = self._requests.request(method, 'https://open.feishu.cn/open-apis' + path,
                headers=headers, timeout=(3, 8), allow_redirects=False, **kwargs)
            data = response.json()
        except (self._requests.RequestException, ValueError):
            raise HistoryReadError('feishu_history_read_failed') from None
        if response.status_code != 200 or not isinstance(data, dict) or data.get('code') != 0:
            raise HistoryReadError('feishu_history_read_rejected')
        return data

    def __call__(self, path, params=None):
        if path != '/approval/v4/instances' and not re.fullmatch(r'/approval/v4/instances/[A-Za-z0-9_-]{1,100}', path):
            raise HistoryReadError('unsupported_history_read_path')
        return self._call('GET', path, params=params).get('data', {})


def collect_archive(path, approval_code, reader, *, first_ms=1, cutoff_ms=None, max_requests=20):
    """Return safe progress; each call performs at most max_requests native GETs.

    A completed archive remains immutable. Start a new path/time scope to refresh
    states. Caller may import only a listing_complete/error_count=0 manifest.
    """
    if approval_code not in ALLOWED_CODES or not 1 <= max_requests <= 500 or first_ms < 1:
        raise ValueError('invalid_history_collection_scope')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS instances (code TEXT PRIMARY KEY, raw_data TEXT, sha256 TEXT, fetched_at TEXT)')
        stored = db.execute("SELECT value FROM meta WHERE key='manifest'").fetchone()
        if stored:
            manifest = json.loads(stored[0])
            if (manifest['approval_code'] != approval_code or manifest['requested_from_ms'] != first_ms
                    or cutoff_ms is not None and manifest['cutoff_ms'] != cutoff_ms):
                raise ValueError('archive_scope_cannot_change')
        else:
            cutoff_ms = cutoff_ms or int(datetime.now(timezone.utc).timestamp() * 1000)
            if cutoff_ms < first_ms:
                raise ValueError('invalid_history_collection_scope')
            manifest = {'approval_code': approval_code, 'requested_from_ms': first_ms, 'cutoff_ms': cutoff_ms,
                'pages': [], 'listing_complete': False, 'listed_count': 0, 'fetched_count': 0, 'error_count': 0}

        def save():
            manifest['listed_count'] = db.execute('SELECT count(*) FROM instances').fetchone()[0]
            manifest['fetched_count'] = db.execute('SELECT count(*) FROM instances WHERE raw_data IS NOT NULL').fetchone()[0]
            manifest['error_count'] = manifest['listed_count'] - manifest['fetched_count']
            if manifest['listing_complete'] and not manifest['error_count'] and not manifest.get('finished_at'):
                manifest['finished_at'] = datetime.now(timezone.utc).isoformat()
            db.execute("INSERT OR REPLACE INTO meta VALUES ('manifest', ?)", (json.dumps(manifest),))
            db.commit()

        save()
        used = 0
        while not manifest['listing_complete'] and used < max_requests:
            saved_token = db.execute("SELECT value FROM meta WHERE key='page_token'").fetchone()
            token = saved_token[0] if saved_token else None
            params = {'approval_code': approval_code, 'start_time': first_ms, 'end_time': manifest['cutoff_ms'], 'page_size': 100}
            if token:
                params['page_token'] = token
            data = reader('/approval/v4/instances', params)
            used += 1
            codes, more = data.get('instance_code_list'), data.get('has_more')
            if (not isinstance(codes, list) or not isinstance(more, bool) or len(codes) > 100
                    or any(not isinstance(c, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', c) for c in codes)
                    or len(set(codes)) != len(codes)):
                raise HistoryReadError('invalid_history_page')
            following = data.get('page_token') if more else None
            visited = json.loads((db.execute("SELECT value FROM meta WHERE key='visited_tokens'").fetchone() or ['[]'])[0])
            if more and (not isinstance(following, str) or not following or following == token or following in visited):
                raise HistoryReadError('invalid_history_page_cursor')
            try:
                db.executemany('INSERT INTO instances (code) VALUES (?)', [(code,) for code in codes])
            except sqlite3.IntegrityError:
                db.rollback()
                raise HistoryReadError('duplicate_history_page_instance') from None
            if following:
                visited.append(following)
                db.execute("INSERT OR REPLACE INTO meta VALUES ('page_token', ?)", (following,))
                db.execute("INSERT OR REPLACE INTO meta VALUES ('visited_tokens', ?)", (json.dumps(visited),))
            manifest['pages'].append({'count': len(codes), 'has_more': more})
            manifest['listing_complete'] = not more
            save()
        if manifest['listing_complete']:
            pending = db.execute('SELECT code FROM instances WHERE raw_data IS NULL ORDER BY code LIMIT ?',
                                 (max_requests - used,)).fetchall()
            for (code,) in pending:
                data = reader('/approval/v4/instances/' + quote(code, safe=''), {'locale': 'zh-CN'})
                used += 1
                if (data.get('instance_code') != code or data.get('approval_code') != approval_code
                        or not first_ms <= int(data.get('start_time', 0)) <= manifest['cutoff_ms']):
                    raise HistoryReadError('history_instance_identity_or_range_mismatch')
                db.execute('UPDATE instances SET raw_data=?,sha256=?,fetched_at=? WHERE code=?',
                    (json.dumps(data, ensure_ascii=False), raw_digest(data), datetime.now(timezone.utc).isoformat(), code))
                save()
        return {key: manifest[key] for key in ('approval_code', 'requested_from_ms', 'cutoff_ms',
                'listing_complete', 'listed_count', 'fetched_count', 'error_count')} | {'requests': used}


def load_archive(path):
    with sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True) as db:
        row = db.execute("SELECT value FROM meta WHERE key='manifest'").fetchone()
        if not row:
            raise ValueError('archive_manifest_missing')
        manifest = json.loads(row[0])
        records = [{'code': code, 'raw_data': json.loads(raw), 'sha256': digest, 'fetched_at': fetched}
                   for code, raw, digest, fetched in db.execute(
                       'SELECT code,raw_data,sha256,fetched_at FROM instances WHERE raw_data IS NOT NULL')]
    return manifest, records
