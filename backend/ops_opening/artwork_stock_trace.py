"""Read the portal's own existing stock-check cache. Never initialize it or request a trace."""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3

from listing.services.artwork_deadline_purchase import TZ
from restock_board.purchase_actions import digest
from stock_check.core.stock_trace import RESOLUTION_VERSION
from logistics_query.service import TTL, ERROR_TTL


def open_stock_trace_cache():
    directory = os.environ.get("STOCK_QUERY_DATA_DIR")
    if not directory or os.name != "posix":
        return None
    root = Path(directory)
    if (not root.is_absolute() or root.is_symlink() or not root.is_dir()
            or root.resolve().is_relative_to(Path("/service/feishu_app1"))
            or root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077):
        return None
    path = root / "trace.sqlite3"
    if path.is_symlink() or not path.is_file():
        return None
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.3)


def cached_stock_traces(targets, now):
    if not targets:
        return {}
    phone = os.environ.get("STOCK_QUERY_TRACE_PHONE", "")
    by_number = {t["tracking"]: (key, t) for key, t in targets.items()}
    cached = {}
    try:
        connection = open_stock_trace_cache()
        if connection is None:
            return {}
        with closing(connection) as conn:
            
            placeholders = ",".join("?" for _ in by_number)
            rows = conn.execute(f"""SELECT number,carrier,status,signed_at,queried_at,events,request_key,resolution_version
                FROM trace_cache WHERE number IN ({placeholders})""", tuple(by_number))
            for number, carrier, status, signed_at, stamp, events, request_key, version in rows:
                key, target = by_number[number]
                
                if carrier != target["carrier"] or status not in ("shipping", "unavailable"):
                    continue
                
                if version == RESOLUTION_VERSION:
                    if not phone or request_key != digest([carrier, carrier, phone]):
                        continue
                elif status == "unavailable":
                    continue
                try:
                    checked = datetime.fromtimestamp(float(stamp), TZ).replace(tzinfo=None)
                    history = json.loads(events) if events else []
                except (TypeError, ValueError, OverflowError, OSError):
                    continue
                if (not target["ordered_at"] <= checked <= now or (status != "signed" and
                        now - checked >= (TTL if status == 'shipping' else ERROR_TTL))):
                    continue
                cached[key] = {"status": "not_confirmed" if status == "shipping" else status,
                               "signed_at": signed_at, "queried_at": checked, "history": history}
    except (sqlite3.Error, OSError):
        return {}
    return cached
