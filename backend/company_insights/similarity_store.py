"""Derived image-search receipts. GET is read-only; explicit scans create this private cache."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

TTL = timedelta(days=1)


def db_path():
    return Path(os.environ.get("COMPANY_INSIGHTS_SCAN_DB") or
        Path(__file__).resolve().parents[1] / "artwork_uploads" / ".company-insights" / "image-scans.sqlite")


def load_scans(keys):
    path = db_path()
    if not path.exists() or not keys:
        return {}
    cutoff = (datetime.now(timezone.utc) - TTL).isoformat()
    out = {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        for start in range(0, len(keys), 500):
            chunk = keys[start:start + 500]
            marks = ",".join("?" for _ in chunk)
            for row in db.execute(f"SELECT cache_key,matches,checked_at,image_sha FROM scans WHERE cache_key IN ({marks}) AND status='ok' AND checked_at>=?", [*chunk, cutoff]):
                out[row["cache_key"]] = {"matches": json.loads(row["matches"]), "checkedAt": row["checked_at"], "imageSha": row["image_sha"]}
    return out


def claim(key, sku, actor):
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    now = datetime.now(timezone.utc)
    token = uuid4().hex
    with closing(sqlite3.connect(path, timeout=3)) as db, db:
        if os.name == 'posix':
            path.chmod(0o600)
        db.execute("""CREATE TABLE IF NOT EXISTS scans (cache_key TEXT PRIMARY KEY,sku TEXT,status TEXT,
            token TEXT,lease_until TEXT,checked_at TEXT,matches TEXT,image_sha TEXT,error TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS scan_log (id INTEGER PRIMARY KEY,actor INTEGER,sku TEXT,
            token TEXT,status TEXT,occurred_at TEXT,image_sha TEXT,error TEXT,matches TEXT)""")
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT status,lease_until,checked_at FROM scans WHERE cache_key=?", (key,)).fetchone()
        if old and ((old[0] == 'ok' and old[2] >= (now - TTL).isoformat()) or (old[1] and old[1] > now.isoformat())):
            return None
        db.execute("""INSERT INTO scans(cache_key,sku,status,token,lease_until) VALUES(?,?,'running',?,?)
            ON CONFLICT(cache_key) DO UPDATE SET status='running',token=excluded.token,lease_until=excluded.lease_until""",  # gitleaks:allow -- SQL column names
            (key, sku, token, (now + timedelta(minutes=3)).isoformat()))
        db.execute("INSERT INTO scan_log(actor,sku,token,status,occurred_at) VALUES(?,?,?,'started',?)", (actor, sku, token, now.isoformat()))
    return token


def finish(key, token, actor, sku, *, matches=None, digest=None, error=None):
    now = datetime.now(timezone.utc)
    status = "failed" if error else "ok"
    cooldown = (now + timedelta(minutes=5)).isoformat() if error else None
    with closing(sqlite3.connect(db_path(), timeout=3)) as db, db:
        if error:
            
            cursor = db.execute("""UPDATE scans SET status=?,error=?,lease_until=?
                WHERE cache_key=? AND token=? AND status='running'""", (status, error, cooldown, key, token))
        else:
            cursor = db.execute("""UPDATE scans SET status=?,checked_at=?,matches=?,image_sha=?,error=?,lease_until=?
                WHERE cache_key=? AND token=? AND status='running'""",
                (status, now.isoformat(), json.dumps(matches or []), digest, error, cooldown, key, token))
        if cursor.rowcount:
            db.execute("INSERT INTO scan_log(actor,sku,token,status,occurred_at,image_sha,error,matches) VALUES(?,?,?,?,?,?,?,?)",
                       (actor, sku, token, status, now.isoformat(), digest, error, json.dumps(matches or [])))
