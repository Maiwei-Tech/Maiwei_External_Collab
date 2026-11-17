"""物流时效:门到可售 = 国内发货日 → 亚马逊收货流水累计到 80% 的日期。

只在每日任务里读业务库;fba_ledger_receipt.reference_id 无索引,请求路径上不得查它。
取样按「到货可售日落在近 30 天」(不是发货日,否则海运 30 天内几乎没有到货样本);
不足 5 票放宽到 90 天;仍不足交给 restock_chain_transit_params。
"""
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import text

from product_lifecycle.services.logistics_geo import parse_channel
from product_lifecycle.services.logistics_modes import normalize
from product_lifecycle.services.logistics_stats import parse_ship_date

from restock_chain.calc import percentile

COUNTRY_SITE = {"英国": "UK", "德国": "DE", "澳洲": "AU", "法国": "FR", "意大利": "IT", "西班牙": "ES"}
MODE_CHANNEL = {"air": "air", "land": "kahang", "sea": "sea"}
MIN_SAMPLES = 5
SELLABLE_RATIO = 0.8

RECEIPT_FILTER = "event_type = '04' AND disposition = '01'"


def site_channel(channel_text):
    site = COUNTRY_SITE.get(parse_channel(channel_text)["country"])
    mode = normalize(channel_text)
    channel = MODE_CHANNEL.get(mode["transport"]) if not mode["ambiguous"] else None
    return (site, channel) if site and channel else None


def sellable_date(receipts):
    total = sum(q for _, q in receipts)
    if total <= 0:
        return None
    acc = 0
    for day, qty in sorted(receipts):
        acc += qty
        if acc >= total * SELLABLE_RATIO:
            return day
    return None


def infer_ship_date(raw, sellable):
    """ship_date 是「10月27日」没有年份:取让 0 < 天数 < 200 的那一年。"""
    for year in (sellable.year, sellable.year - 1):
        d = parse_ship_date(raw, year=year)
        if d and 0 < (sellable - d).days < 200:
            return d
    return None


def transit_stats(rows, today):
    groups = defaultdict(list)
    for r in rows:
        groups[(r["site"], r["channel"])].append(r)
    out = {}
    for key, items in groups.items():
        for window in (30, 90):
            vals = [(r["sellable"] - r["ship"]).days for r in items
                    if today - timedelta(days=window) <= r["sellable"] <= today]
            if len(vals) >= MIN_SAMPLES:
                out[key] = dict(p50=percentile(vals, 0.5), p80=percentile(vals, 0.8), samples=len(vals), window=str(window))
                break
        else:
            out[key] = dict(p50=None, p80=None, samples=len(vals), window="param")
    return out


def load_rows(conn, today):
    plans = conn.execute(text("SELECT ship_date, channel, shipment_no FROM logistics_plan")).mappings().all()
    receipts = defaultdict(list)
    for r in conn.execute(text(f"""
        SELECT reference_id, event_date, SUM(quantity) AS qty
          FROM fba_ledger_receipt
         WHERE {RECEIPT_FILTER} AND event_date >= :since
         GROUP BY reference_id, event_date
    """), {"since": today - timedelta(days=150)}).mappings():
        receipts[str(r["reference_id"] or "").strip().upper()].append((r["event_date"], float(r["qty"] or 0)))
    rows = []
    for p in plans:
        sc = site_channel(p["channel"])
        shipment = str(p["shipment_no"] or "").strip().upper()
        if not sc or not shipment.startswith("FBA"):
            continue
        sell = sellable_date(receipts.get(shipment, []))
        ship = infer_ship_date(p["ship_date"], sell) if sell else None
        if ship:
            rows.append(dict(site=sc[0], channel=sc[1], ship=ship, sellable=sell))
    return rows
