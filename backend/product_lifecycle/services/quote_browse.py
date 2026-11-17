"""Lightweight price index and on-demand complete terms. No workbook or AI reads on GET."""
from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import Boolean, Text, column, func, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB

from product_lifecycle.models import LogisticsQuote as Q
from product_lifecycle.quote_import_models import QuoteImport, QuoteVersion as V
from product_lifecycle.services import quote_store
from product_lifecycle.services.quote_weekly import period_quotes


_TEXT = ("country", "carrier", "channel", "priority_mode", "quote_raw", "quote_excel",
         "quote_override", "aging_text", "quote_date", "source_file", "transport_override",
         "currency", "unit", "destination", "cargo", "tax")
_IDENTITY = ("origin", "destination", "cargo", "tax", "transport", "currency", "unit",
             "volumetric_divisor")


def browse(db, week_start, *, today, query=""):
    if week_start and (week_start.weekday() != 0 or week_start > today):
        raise ValueError("请选择周一开始、且不晚于本周的报价周")
    
    
    fields = [getattr(Q, name) for name in (
        "id", "has_versions", "country", "carrier", "channel", "priority_mode", "quote_raw",
        "quote_override", "quote_is_image", "tiers_json", "aging_text", "quote_date", "active",
        "source_file", "transport_override", "suspended", "imported_at", "updated_at")]
    fields.append(Q.note.contains("人民币元/立方米").label("cubic"))
    base = []
    for result in db.execute(select(*fields)).mappings():
        row = dict(result)
        row["quote_excel"] = row["quote_raw"] or ""
        row["is_manual"] = bool((row["quote_override"] or "").strip())
        row["quote_raw"] = row["quote_override"].strip() if row["is_manual"] else row["quote_excel"]
        row["quote_is_image"] = bool(row["quote_is_image"]) and not row["is_manual"]
        row["tiers"] = row.pop("tiers_json") or []
        row["display_tiers"] = quote_store._display_tiers(SimpleNamespace(
            tiers_json=row["tiers"], is_manual=row["is_manual"],
            note="人民币元/立方米" if row.pop("cubic") else "", effective_quote=row["quote_raw"]))
        for key in ("quote_date", "imported_at", "updated_at"):
            row[key] = row[key].isoformat() if row[key] else ""
        base.append(row)

    flags = ("active", "is_manual", "quote_is_image", "suspended")
    stmt = select(V.id.label("version_id"), V.quote_id, V.batch_id.label("source_import_id"), V.effective_from, V.created_at)
    if db.get_bind().dialect.name == "postgresql":
        
        
        
        record = func.jsonb_to_record(V.snapshot).table_valued(
            *(column(name, Text) for name in _TEXT), *(column(name, Boolean) for name in flags),
            *(column(name, JSONB) for name in ("tiers", "all_tiers", "import_row"))
        ).render_derived(name="quote_fields", with_types=True)
        stmt = stmt.join(record, true()).add_columns(
            *(record.c[name] for name in (*_TEXT, *flags, "tiers", "all_tiers")),
            *(record.c.import_row[name].as_string().label("import_" + name) for name in _IDENTITY))
    else:
        stmt = stmt.add_columns(
            *(V.snapshot[name].as_string().label(name) for name in _TEXT),
            *(V.snapshot[name].as_boolean().label(name) for name in flags),
            *(V.snapshot[name].label(name) for name in ("tiers", "all_tiers")),
            *(V.snapshot["import_row"][name].as_string().label("import_" + name) for name in _IDENTITY))
    retained = {}
    ids = [row["id"] for row in base if row["has_versions"]]
    if ids:
        for result in db.execute(stmt.where(V.quote_id.in_(ids))
                                 .order_by(V.effective_from, V.id)).mappings():
            retained.setdefault(result["quote_id"], []).append(dict(result))
    rows = []
    for row in base:
        versions = retained.get(row["id"], [])
        if not versions:
            rows.append(row)
            continue
        eligible = [version for version in versions if version["effective_from"] <= today]
        latest = eligible[-1]["version_id"] if eligible else None
        for version in versions:
            if version["active"] is False and not version["quote_raw"]:
                continue
            snapshot = {key: version[key] for key in _TEXT}
            snapshot.update(id=row["id"], has_versions=True, version_id=version["version_id"],
                            source_import_id=version["source_import_id"],
                            active=version["active"] is not False and version["version_id"] == latest,
                            is_manual=bool(version["is_manual"]), quote_is_image=bool(version["quote_is_image"]),
                            suspended=bool(version["suspended"]), tiers=version["tiers"] or [],
                            display_tiers=version["all_tiers"] if version["all_tiers"] is not None else version["tiers"] or [],
                            imported_at=version["created_at"].isoformat(), updated_at=version["created_at"].isoformat(),
                            import_row={key: version["import_" + key] or "" for key in _IDENTITY})
            rows.append(snapshot)
    for row in rows:
        row["detail_pending"] = True
    rows.sort(key=lambda row: tuple(row.get(key) or "" for key in ("country", "carrier", "channel")))
    period = period_quotes(rows, week_start, today=today)
    if query:
        
        
        base_fields = [getattr(Q, key) for key in ("country", "carrier", "channel", "note", "remark",
                       "quote_raw", "quote_override", "source_file", "aging_text")]
        base_hits = set(db.execute(select(Q.id).where(or_(
            *(field.icontains(query, autoescape=True) for field in base_fields)))).scalars())
        version_fields = [V.snapshot[key].as_string() for key in (*_TEXT, "note", "remark")]
        version_fields += [V.snapshot["import_row"][key].as_string() for key in
                           (*_IDENTITY, "fees_note", "terms", "adjustment")]
        version_hits = set(db.execute(select(V.id).where(or_(
            *(field.icontains(query, autoescape=True) for field in version_fields)))).scalars())
        period["quotes"] = [row for row in period["quotes"] if
                            (row["version_id"] in version_hits if row.get("version_id") else row["id"] in base_hits)]
        period["total"] = len(period["quotes"])
    return {**period, "store": "db", "summary": True, "search": query}


def detail(db, quote_id, version_id=None):
    rows = quote_store.list_quotes(db, include_inactive=True, quote_id=quote_id)
    if version_id is not None:
        row = next((row for row in rows if row.get("version_id") == version_id), None)
    else:
        from product_lifecycle.services.quote_import import now
        current = period_quotes(rows, None, today=now().date())["quotes"]
        row = current[0] if current else None
    
    
    source_id = row.get("source_import_id") if row else None
    if row and not source_id and row.get("version_id"):
        
        
        preceding = [item for item in rows if item.get("source_import_id") and
                     item.get("source_file") == row.get("source_file") and item.get("quote_date") and
                     (item["quote_date"], item["version_id"]) <= (row.get("quote_date") or "", row["version_id"])]
        if preceding:
            source_id = max(preceding, key=lambda item: (item["quote_date"], item["version_id"]))["source_import_id"]
            row["source_import_id"] = source_id
    seen, supplements = set(), []
    while source_id and source_id not in seen:
        seen.add(source_id)
        source = db.execute(select(QuoteImport.document["unassigned_terms"],
                                   QuoteImport.document["source_batch_id"].as_integer())
                            .where(QuoteImport.id == source_id)).first()
        if source is None:
            break
        supplements.extend(source[0] or [])
        source_id = source[1]
    if row is not None:
        row["source_supplements"] = supplements
    return row
