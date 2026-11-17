"""节日判定:有去年历史按销量,没有按品类关键词;运营纠正永远优先。

只为「还没判定过」的 offer × 事件查 sale_all(去年数据不会变),按 (sid, ASIN, MSKU) 索引、
sid 绑 str,分块 300 个 offer,不做全表扫描。
"""
import math
import statistics
from collections import defaultdict
from datetime import timedelta

from sqlalchemy import text

from restock_board.supply_evidence import offer_key
from restock_chain.calc import PEAK_MIN_UNITS, PEAK_RATIO

BASELINE_WEEKS = 8
CHUNK = 300


def weekly_buckets(daily, ly_start, ly_end):
    begin = ly_start - timedelta(days=7 * BASELINE_WEEKS)
    peak_weeks = math.ceil(((ly_end - ly_start).days + 1) / 7)
    weeks = [0.0] * (BASELINE_WEEKS + peak_weeks)
    for day, units in daily.items():
        i = (day - begin).days // 7
        if 0 <= i < len(weeks):
            weeks[i] += units
    return weeks


def judge(weekly, keywords, product_name):
    if weekly is not None:
        base, peak = weekly[:BASELINE_WEEKS], weekly[BASELINE_WEEKS:]
        median = statistics.median(base) if base else 0
        top = max(peak) if peak else 0
        join = top >= PEAK_MIN_UNITS and top >= PEAK_RATIO * max(median, 1)
        return dict(auto_join=join, basis="history", ly_peak_week=int(top), ly_baseline=float(median),
                    ly_peak_units=int(sum(peak)))
    name = str(product_name or "").casefold()
    hit = any(k.casefold() in name for k in keywords or [] if k)
    return dict(auto_join=hit, basis="category" if hit else "none", ly_peak_week=None, ly_baseline=None,
                ly_peak_units=None)


def effective_join(auto_join, override_join):
    return bool(auto_join) if override_join is None else bool(override_join)


def load_daily(conn, offers, since, until):
    """→ {offer_key: {date: units}};去年窗口里一行都没有的 offer 不出现在结果里(= 当时不在售)。"""
    out = defaultdict(dict)
    offers = sorted(set(offers))
    for i in range(0, len(offers), CHUNK):
        chunk = offers[i:i + CHUNK]
        params = {"since": since, "until": until + timedelta(days=1)}
        holders = []
        for j, (sid, asin, sku) in enumerate(chunk):
            params[f"s{j}"], params[f"a{j}"], params[f"m{j}"] = str(sid), asin, sku
            holders.append(f"(:s{j}, :a{j}, :m{j})")
        for r in conn.execute(text(f"""
            SELECT sid, ASIN, MSKU, DATE(order_time) AS d, SUM(CAST(Sales AS SIGNED)) AS units
              FROM sale_all
             WHERE (sid, ASIN, MSKU) IN ({",".join(holders)})
               AND order_time >= :since AND order_time < :until
             GROUP BY sid, ASIN, MSKU, DATE(order_time)
        """), params).mappings():
            out[offer_key(r["sid"], r["ASIN"], r["MSKU"])][r["d"]] = float(r["units"] or 0)
    return dict(out)
