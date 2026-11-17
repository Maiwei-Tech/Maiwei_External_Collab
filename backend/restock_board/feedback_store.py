"""Select the feedback target after locking the public snapshot row.

The publisher's LEFT JOIN view is a read contract, not a writable-table contract.
Only the known same-schema store/payload view may redirect feedback to its store.
"""
import re

from sqlalchemy import text


PUBLIC = "restock_suggestion_daily_snapshot"
STORE = "restock_snapshot_store"
DETAIL = "restock_snapshot_payload"


def feedback_write_table(conn, public_row):
    if conn.dialect.name != "mysql":
        return PUBLIC
    kind = conn.execute(text("""
        SELECT TABLE_TYPE FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :public
    """), {"public": PUBLIC}).scalar_one_or_none()
    if kind == "BASE TABLE":
        return PUBLIC
    if kind != "VIEW":
        raise RuntimeError("Snapshot write target is unavailable")
    definition = conn.execute(text(f"SHOW CREATE VIEW `{PUBLIC}`")).mappings().one()["Create View"]
    if not (re.search(r"\bALGORITHM\s*=\s*MERGE\b", definition, re.I)
            and re.search(r"\bSQL\s+SECURITY\s+INVOKER\b", definition, re.I)):
        raise RuntimeError("Snapshot publication requires the declared merge/invoker view")
    references = conn.execute(text("""
        SELECT TABLE_NAME, (TABLE_SCHEMA = VIEW_SCHEMA) AS same_schema
        FROM information_schema.VIEW_TABLE_USAGE
        WHERE VIEW_SCHEMA = DATABASE() AND VIEW_NAME = :public
    """), {"public": PUBLIC}).mappings().all()
    if (not references or not all(row["same_schema"] for row in references)
            or {row["TABLE_NAME"] for row in references} != {STORE, DETAIL}):
        raise RuntimeError("Unsupported snapshot publication view")
    identity = "id snapshot_date shop operator_name asin seller_sku local_sku".split()
    stored = conn.execute(text(f"""
        SELECT {', '.join(identity)} FROM {STORE} WHERE id = :id FOR UPDATE NOWAIT
    """), {"id": public_row["id"]}).mappings().first()
    if stored is None or any(stored[key] != public_row[key] for key in identity):
        raise RuntimeError("Snapshot view identity differs from its write target")
    return STORE


def update_stage_advice(conn, row_id, advice, *, expected_advice, touch_timestamp=True):
    """Recheck current feedback before a system correction, in caller transaction."""
    current = conn.execute(text(f"""
        SELECT id, snapshot_date, shop, operator_name, asin, seller_sku, local_sku, ops_actual_advice
        FROM {PUBLIC} WHERE id = :id FOR UPDATE NOWAIT
    """), {"id": row_id}).mappings().first()
    if current is None:
        return False
    if expected_advice is None:
        if current["ops_actual_advice"] not in (None, ""):
            return False
    elif current["ops_actual_advice"] != expected_advice:
        return False
    target = feedback_write_table(conn, current)
    timestamp = ", ops_updated_at = NOW()" if touch_timestamp else ""
    conn.execute(text(f"UPDATE {target} SET ops_actual_advice = :advice{timestamp} WHERE id = :id"),
                 {"advice": advice, "id": row_id})
    return True
