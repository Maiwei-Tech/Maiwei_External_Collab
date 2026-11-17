"""Opaque optimistic revision of saved facts and feedback; no schema changes."""
import hashlib
import json


_FIELDS = """id snapshot_date shop operator_name asin seller_sku local_sku grade
generated_at updated_at price_amount sales_7d sales_14d sales_30d sales_90d daily_sales
fba_available fba_reserved local_stock purchasing_qty purchasing_signed_qty inbound_air inbound_sea
stock_days total_stock_days bridge_state suggested_air_qty suggested_kahang_qty suggested_sea_qty
suggested_total_qty ops_suggested_air_qty ops_suggested_kahang_qty ops_suggested_sea_qty
ops_actual_advice ops_updated_at""".split()


def feedback_version(row):
    payload = row.get("payload_json")
    if not isinstance(payload, str):
        payload = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    facts = {name: row.get(name) for name in _FIELDS}
    facts["payload_sha256"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    raw = json.dumps(facts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
