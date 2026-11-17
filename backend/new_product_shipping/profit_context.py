"""Offer-specific LingXing order profit; never modify stock or shipment decisions."""
from collections import defaultdict
from math import isfinite

from sqlalchemy import bindparam, text

from restock_board.profit_evidence import fetch_profit_evidence_batch


def load_profit_offers(conn, sid, skus):
    links = defaultdict(set)
    query = text("""SELECT local_sku, seller_sku, asin, fnsku FROM listing
                    WHERE sid=:sid AND local_sku IN :skus AND is_delete='0'""").bindparams(
                        bindparam("skus", expanding=True))
    for row in conn.execute(query, {"sid": str(sid), "skus": skus}).mappings():
        links[row["local_sku"]].add(tuple(str(row[key] or "") for key in ("seller_sku", "asin", "fnsku")))
    result = []
    for sku in skus:
        matches = links[sku]
        match = next(iter(matches)) if len(matches) == 1 else ("", "", "")
        result.append(dict(sku=sku, sid=str(sid), msku=match[0], asin=match[1],
                           valid=len(matches) == 1 and all(match)))
    return result


def read_profit_context(offers):
    identities = [(row["sid"], row["asin"], row["msku"]) for row in offers if row["valid"]]
    
    evidence = fetch_profit_evidence_batch(None, identities) if identities else {}
    result = []
    for row in offers:
        profit = dict(evidence.get((row["sid"], row["asin"], row["msku"])) or {})
        if not row["valid"]:
            profit = dict(available=False, note="本店链接缺失或匹配冲突，利润待核对")
        elif not profit:
            profit = dict(available=False, note="领星订单利润暂不可用")
        for key in ("profitCny", "revenueCny", "units", "unitProfitCny", "margin"):
            value = profit.get(key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value)):
                profit[key] = None
        profit["available"] = bool(profit.get("available") and profit.get("currency") == "CNY"
                                   and profit.get("profitCny") is not None)
        result.append({"sku": row["sku"], "sid": row["sid"], "msku": row["msku"],
                       "asin": row["asin"], "profit": profit})
    return result
