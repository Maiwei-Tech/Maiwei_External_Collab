"""Use audited tracking dates for precision statistics, retaining real upload evidence."""
from contextlib import nullcontext
from datetime import date, datetime, time
import re
from threading import RLock
from time import monotonic

from sqlalchemy import and_, bindparam, case, func, select, text

from listing.constants import business_line_filter_sql

_lock = RLock()
_cache = None
_expires = 0


def _read_metadata(db=None):
    from database import SessionLocal
    from listing.artwork_tracking_models import ArtworkTrackingRecord as Record
    with (nullcontext(db) if db is not None else SessionLocal()) as session:
        rows = session.execute(select(Record.source_key, Record.data)
            .where(Record.data["completionDate"].as_string().isnot(None)).limit(20001)).all()
    if len(rows) > 20000:
        raise ValueError("手填完成日期超过查询上限，请联系管理员核对")
    return rows


def _parse(rows):
    result = {"task": {}, "group": {}, "additional": {}}
    for key, fields in rows:
        match = re.fullmatch(r"(task|group|additional):([1-9][0-9]*)", key)
        value = (fields or {}).get("completionDate")
        if match and value:
            result[match[1]][int(match[2])] = date.fromisoformat(value)
    return result


def dates(db=None):
    global _cache, _expires
    if db is not None:
        return _parse(_read_metadata(db))
    with _lock:
        if _cache is None or monotonic() >= _expires:
            _cache = _parse(_read_metadata())
            _expires = monotonic() + 30
        return _cache


def invalidate():
    global _cache, _expires
    with _lock:
        _cache, _expires = None, 0


def _case(identifier, values, fallback):
    by_date = {}
    for key, value in values.items():
        by_date.setdefault(value, []).append(key)
    clauses = [f"WHEN {identifier} IN ({','.join(str(key) for key in sorted(keys))}) "
               f"THEN '{value.isoformat()} 00:00:00'" for value, keys in sorted(by_date.items())]
    return f"(CASE {' '.join(clauses)} ELSE {fallback} END)" if clauses else fallback


def task_sql(default="COALESCE(t.image_uploaded_at, m.image_uploaded_at, t.completed_at)", *, alias="t"):
    values = dates()
    if not values["task"] and not values["group"]:
        return default
    chosen = _case(f"{alias}.id", values["task"], default)
    if values["task"]:
        chosen = ("(CASE WHEN NOT EXISTS (SELECT 1 FROM listing_artwork_group_members cd_native "
                  "JOIN listing_artwork_groups cd_ng ON cd_ng.id=cd_native.group_id "
                  f"WHERE cd_native.sku={alias}.sku AND cd_ng.status='active') THEN {chosen} ELSE {default} END)")
    if values["group"]:
        group_date = _case("cd_g.id", values["group"], "NULL")
        group_ids = ','.join(str(key) for key in sorted(values["group"]))
        chosen = (f"COALESCE((SELECT {group_date} FROM listing_artwork_group_members cd_m "
            "JOIN listing_artwork_groups cd_g ON cd_g.id=cd_m.group_id "
            f"WHERE cd_m.sku={alias}.sku AND cd_g.status='active' AND cd_g.id IN ({group_ids}) "
            "AND NOT EXISTS (SELECT 1 FROM listing_artwork_group_members cd_all "
            f"WHERE cd_all.group_id=cd_g.id AND {business_line_filter_sql('cd_all.sku', 'puhuo')}) "
            f"ORDER BY cd_g.id LIMIT 1), {chosen})")
    return (f"(CASE WHEN {default} IS NOT NULL AND {business_line_filter_sql(alias + '.sku', 'jingpu')} "
            f"THEN {chosen} ELSE {default} END)")


def group_sql(default="g.completed_at", *, alias="g"):
    values = dates()["group"]
    if not values:
        return default
    chosen = _case(f"{alias}.id", values, default)
    return (f"(CASE WHEN {default} IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM listing_artwork_group_members cd_all "
            f"WHERE cd_all.group_id={alias}.id AND {business_line_filter_sql('cd_all.sku', 'puhuo')}) "
            f"THEN {chosen} ELSE {default} END)")


def additional_expression(identifier, uploaded_at, business_line, *, db=None):
    values = dates(db)["additional"]
    if not values:
        return uploaded_at
    return case(*[(and_(identifier == key, business_line == "jingpu", uploaded_at.isnot(None)),
                   datetime.combine(value, time.min)) for key, value in sorted(values.items())], else_=uploaded_at)


def review_scopes(db=None, engine=None):
    """Only the same native delivery/day changes period; later independent revisions retain theirs."""
    values = dates(db)
    if not values["task"] and not values["group"]:
        return []
    if engine is None:
        from listing.db import get_db_engine
        engine = get_db_engine()
    scopes = []
    with engine.connect() as conn:
        if values["task"]:
            rows = conn.execute(text("SELECT t.id,t.sku,t.designer, "
                "COALESCE(t.image_uploaded_at,m.image_uploaded_at,t.completed_at) AS uploaded "
                "FROM listing_artwork_tasks t LEFT JOIN listing_product_master m ON m.sku=t.sku "
                f"WHERE t.id IN :ids AND {business_line_filter_sql('t.sku', 'jingpu')} "
                "AND NOT EXISTS (SELECT 1 FROM listing_artwork_group_members gm "
                "JOIN listing_artwork_groups g ON g.id=gm.group_id WHERE gm.sku=t.sku AND g.status='active')"
            ).bindparams(bindparam("ids", expanding=True)), {"ids": sorted(values["task"])}).mappings()
            for row in rows:
                scopes.append({**row, "kind": "task", "completion": values["task"][row["id"]]})
        if values["group"]:
            rows = conn.execute(text("SELECT g.id,g.designer,g.completed_at AS uploaded FROM listing_artwork_groups g "
                "WHERE g.id IN :ids AND g.status='active' AND NOT EXISTS "
                "(SELECT 1 FROM listing_artwork_group_members gm WHERE gm.group_id=g.id "
                f"AND {business_line_filter_sql('gm.sku', 'puhuo')})"
            ).bindparams(bindparam("ids", expanding=True)), {"ids": sorted(values["group"])}).mappings()
            for row in rows:
                scopes.append({**row, "kind": "group", "completion": values["group"][row["id"]]})
    return [scope for scope in scopes if scope["uploaded"] and scope["designer"]]


def review_expression(review, raw, scopes):
    cases = []
    for scope in scopes:
        identity = review.group_id == scope["id"] if scope["kind"] == "group" else and_(
            review.group_id.is_(None), review.sku == scope["sku"])
        cases.append((and_(identity, review.designer_name == scope["designer"],
                           func.date(raw) == str(scope["uploaded"])[:10]),
                      datetime.combine(scope["completion"], time.min)))
    return case(*cases, else_=raw) if cases else raw


def review_date(review, raw, scopes):
    if raw is None:
        return raw
    for scope in scopes:
        identity = review.group_id == scope["id"] if scope["kind"] == "group" else (
            review.group_id is None and review.sku == scope["sku"])
        if (identity and review.designer_name == scope["designer"]
                and str(raw)[:10] == str(scope["uploaded"])[:10]):
            return datetime.combine(scope["completion"], time.min)
    return raw
