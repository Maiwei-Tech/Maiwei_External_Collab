"""Bounded, read-only fallback for missing current offer inventory."""
from datetime import datetime, timedelta
import re

from sqlalchemy import text

FIELDS = {
    "FBA_Sellable": "fba_available",
    "Reserved_FC_Transfers": "pending_transfer",
    "Reserved_FC_Processing": "in_transfer",
    "Reserved_Customer_Orders": "pending_shipment",
    "Inbound_Working": "planned_stock_in",
    "Inbound_Shipped": "in_transit_standard",
    "Inbound_Receiving": "in_stocking",
    "Total_Fulfillable": "total_fulfillable_quantity",
    "Unsellable": "unsellable",
    "Researching": "under_investigation",
}


def fetch_history_fallback(conn, offers, *, now=None, max_execution_time_ms=None):
    
    hint = ""
    if max_execution_time_ms is not None:
        if type(max_execution_time_ms) is not int or max_execution_time_ms <= 0:
            raise ValueError("max_execution_time_ms must be a positive integer")
        hint = f"/*+ MAX_EXECUTION_TIME({max_execution_time_ms}) */ "
    
    now = now or datetime.now()
    result = {}
    offers = list(dict.fromkeys(k for k in offers if all(k) and k[0] != "0"))
    for offset in range(0, len(offers), 100):
        batch = offers[offset:offset + 100]
        params = {"cutoff": now, "oldest": now - timedelta(hours=72)}
        parts = []
        for i, key in enumerate(batch):
            params.update({f"s{i}": key[0], f"a{i}": key[1], f"m{i}": key[2]})
            parts.append(f"""SELECT {hint if i == 0 else ""}{i} AS target_index, h.* FROM fba_history h
                WHERE h.sid=:s{i} AND h.asin=:a{i} AND h.msku=:m{i}
                  AND h.time=(SELECT MAX(x.time) FROM fba_history x
                    WHERE x.sid=:s{i} AND x.asin=:a{i} AND x.msku=:m{i}
                      AND x.time BETWEEN :oldest AND :cutoff)""")
        groups = {}
        for row in conn.execute(text(" UNION ALL ".join(parts)), params).mappings().all():
            groups.setdefault(int(row["target_index"]), []).append(row)
        for i, rows in groups.items():
            values = {name: 0 for name in FIELDS}
            valid = True
            for row in rows:
                for name, field in FIELDS.items():
                    raw = str(row[field]).strip()
                    if not re.fullmatch(r"[0-9]+", raw):
                        valid = False
                        break
                    values[name] += int(raw)
            if not valid:
                continue  
            values["FBA_Reserved"] = sum(values[k] for k in (
                "Reserved_FC_Transfers", "Reserved_FC_Processing", "Reserved_Customer_Orders"))
            values.update({"History_Fallback": True, "Sync_Time": rows[0]["time"],
                           "Warehouse_Names": "||".join(sorted({str(r["warehouse"] or "") for r in rows})),
                           "FNSKUs": "||".join(sorted({str(r["fnsku"] or "") for r in rows}))})
            result[batch[i]] = values
    return result
