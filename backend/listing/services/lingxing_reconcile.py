"""Scoped, non-destructive Lingxing identity verification. No ERP writes or DDL.

The complete exact-SKU list establishes presence. Absence needs a second exact
lookup; errors, incomplete pages and unexpected identities abort before writes.
"""
from __future__ import annotations

import json
import uuid
from collections import Counter
from datetime import datetime

from sqlalchemy import bindparam, text

from listing.services.product_identity import KEY

LIST_PATH = "/erp/sc/routing/data/local_inventory/productList"
MAX_SCOPE = 1000


class VerificationError(RuntimeError):
    pass


def _json(value):
    value = json.loads(value) if isinstance(value, str) else value
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise VerificationError("Product source metadata is not an object")
    return value


def load_scope(engine, *, developers=None, tracked=False):
    names = list(dict.fromkeys(str(n).strip() for n in developers or [] if str(n).strip()))
    if bool(names) == bool(tracked):
        raise VerificationError("Choose explicit developers or already verified products")
    if names:
        scope = """m.sku IN (
            SELECT sku FROM listing_product_master WHERE developer IN :names
            UNION SELECT sku FROM productList WHERE product_developer IN :names
            UNION SELECT sku FROM listing_artwork_tasks WHERE developer IN :names)"""
    else:
        scope = f"JSON_EXTRACT(m.source_json, '$.{KEY}') IS NOT NULL"
    stmt = text(f"SELECT m.* FROM listing_product_master m WHERE {scope} ORDER BY m.sku LIMIT {MAX_SCOPE + 1}")
    if names:
        stmt = stmt.bindparams(bindparam("names", expanding=True))
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(stmt, {"names": names} if names else {}).mappings()]
    if len(rows) > MAX_SCOPE:
        raise VerificationError("Verification scope exceeds safety limit; split the scope")
    return rows


def _lookup(gateway, skus):
    reply = gateway.request(LIST_PATH, {"offset": 0, "length": 1000, "sku_list": skus})
    rows, total = reply.get("data"), reply.get("total")
    if (reply.get("code") not in (0, "0") or not isinstance(rows, list)
            or type(total) is not int or total != len(rows)):
        raise VerificationError("Lingxing exact lookup is incomplete")
    seen, ids = {}, set()
    for row in rows:
        if not isinstance(row, dict):
            raise VerificationError("Invalid Lingxing product")
        sku, product_id = row.get("sku"), row.get("id")
        if (sku not in skus or sku in seen or type(product_id) is not int
                or product_id <= 0 or product_id in ids or not row.get("product_name")):
            raise VerificationError("Duplicate, unexpected or incomplete Lingxing identity")
        seen[sku] = row
        ids.add(product_id)
    evidence = {"request_id": reply.get("request_id"), "response_time": reply.get("response_time")}
    return seen, evidence


def build_plan(rows, gateway, *, now=None):
    from listing.queries import product_names_mismatch

    now = now or datetime.now()
    skus = [r["sku"] for r in rows]
    if not skus or len(skus) != len(set(skus)) or len(skus) > MAX_SCOPE:
        raise VerificationError("Verification requires a nonempty, unique, bounded SKU list")
    if any(not isinstance(s, str) or not s.strip() or s != s.strip() for s in skus):
        raise VerificationError("Invalid local SKU; manual identity review required")
    live, evidence, seen_ids = {}, {}, set()
    for offset in range(0, len(skus), 50):
        batch = skus[offset:offset + 50]
        found, proof = _lookup(gateway, batch)
        for sku, product in found.items():
            if product["id"] in seen_ids:
                raise VerificationError("A Lingxing ID was returned for multiple SKUs")
            seen_ids.add(product["id"])
        live.update(found)
        evidence.update({sku: [proof] for sku in batch})
    for sku in skus:
        if sku not in live:
            found, proof = _lookup(gateway, [sku])
            if found:
                raise VerificationError("Lingxing changed during verification; rerun")
            evidence[sku].append(proof)

    items = []
    for row in rows:
        sku = row["sku"]
        product = live.get(sku)
        old = _json(row.get("source_json")).get(KEY) or {}
        bound_id = old.get("product_id") or row.get("lingxing_product_id")
        state, reason = "active", "exact_sku_and_id"
        if product is None:
            state, reason = "missing", "two_complete_exact_lookups_absent"
        elif not bound_id or int(bound_id) != product["id"]:
            state, reason = "conflict", "product_id_changed_or_unbound"
        elif row.get("lingxing_product_id") != int(bound_id):
            state, reason = "conflict", "local_binding_changed"
        elif product_names_mismatch(row.get("product_name"), product["product_name"]):
            state, reason = "conflict", "product_name_mismatch"
        elif old.get("state") == "conflict":
            state, reason = "conflict", "manual_review_required"
        marker = {
            "state": state, "reason": reason, "checked_at": now.isoformat(timespec="seconds"),
            "product_id": int(bound_id) if bound_id else None,
            "live_product_id": product["id"] if product else None,
            "live_product_name": product["product_name"] if product else None,
            "live_developer": product.get("product_developer") if product else None,
            "source_update_time": product.get("update_time") if product else None,
            "evidence": evidence[sku],
        }
        items.append({"sku": sku, "before": row, "verification": marker})
    return {"run_id": uuid.uuid4().hex, "created_at": now.isoformat(), "items": items,
            "counts": dict(Counter(i["verification"]["state"] for i in items))}


def apply_plan(engine, plan, *, actor):
    if not actor or not plan.get("items"):
        raise VerificationError("Actor and verified plan required")
    if abs((datetime.now() - datetime.fromisoformat(plan["created_at"])).total_seconds()) > 600:
        raise VerificationError("Verification is stale; query Lingxing again")
    applied = []
    with engine.begin() as conn:
        for item in plan["items"]:
            sku, before = item["sku"], item["before"]
            row = conn.execute(text("SELECT * FROM listing_product_master WHERE sku=:sku FOR UPDATE"),
                               {"sku": sku}).mappings().first()
            if row is None or dict(row) != before:
                raise VerificationError(f"Product changed during verification: {sku}")
            marker = dict(item["verification"], run_id=plan["run_id"])
            source = _json(row["source_json"])
            previous = source.get(KEY)
            source[KEY] = marker
            
            conn.execute(text("UPDATE listing_product_master SET source_json=:source, updated_at=updated_at WHERE id=:id"),
                         {"source": json.dumps(source, ensure_ascii=False), "id": row["id"]})
            detail = {"before": previous, "after": marker}
            conn.execute(text("""INSERT INTO listing_product_events
                (sku, event_type, event_title, source_key, actor, event_detail, occurred_at)
                VALUES (:sku, 'LINGXING_VERIFIED', 'Lingxing identity verification', :key, :actor, :detail, NOW())"""),
                {"sku": sku, "key": f"lingxing-verify:{plan['run_id']}:{sku}", "actor": actor,
                 "detail": json.dumps(detail, ensure_ascii=False)})
            applied.append(sku)
    with engine.connect() as conn:
        stmt = text("SELECT sku,source_json FROM listing_product_master WHERE sku IN :skus").bindparams(bindparam("skus", expanding=True))
        actual = {r["sku"]: _json(r["source_json"])[KEY] for r in conn.execute(stmt, {"skus": applied}).mappings()}
    for item in plan["items"]:
        expected = dict(item["verification"], run_id=plan["run_id"])
        if actual.get(item["sku"]) != expected:
            raise VerificationError(f"Committed verification readback mismatch: {item['sku']}")
    return {"run_id": plan["run_id"], "updated": len(applied), "counts": plan["counts"]}


def recheck_tracked(engine):
    """Called only inside the existing managed scheduler job, never on import."""
    from supply_chain.registration_gateway import Gateway

    rows = load_scope(engine, tracked=True)
    if not rows:
        return {"updated": 0}
    return apply_plan(engine, build_plan(rows, Gateway()), actor="lingxing-master-sync")
