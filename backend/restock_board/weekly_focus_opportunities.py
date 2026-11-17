"""Explainable weekly opportunities from complete, dated Listing evidence.

Opportunity values are prioritization estimates, never promised profit or changes
to Lingxing profit. Evidence adapters must certify source freshness/completeness.
"""
from collections import defaultdict
from math import isfinite

from restock_board.weekly_focus import FocusCandidate


def number(value):
    try:
        value = float(value)
        return value if isfinite(value) else None
    except (ValueError, TypeError):
        return None


def profit_total(listing):
    if not listing.get("identityComplete") or not listing.get("children"):
        return None
    profits = [r.get("profitEvidence", {}) for r in listing["children"]]
    if any(p.get("available") is not True or p.get("currency") != "CNY"
           or p.get("fresh") is not True or number(p.get("profitCny")) is None
           for p in profits):
        return None
    periods = {(p.get("periodStart"), p.get("periodEnd")) for p in profits}
    if len(periods) != 1 or not all(next(iter(periods))):
        return None
    return sum(number(p["profitCny"]) for p in profits)


def classify_profit_bands(portfolio):
    """Full operator population, not UI-filtered; top/bottom 20%, tie mid-rank.

    Equal-profit portfolios stay in the middle; IDs must not decide business merit.
    Missing profit is unknown and never ranked as zero.
    """
    operators = defaultdict(list)
    totals = defaultdict(int)
    result = {}
    for listing in portfolio:
        key = (listing["sid"], listing["listingAsin"])
        result[key] = "unknown"
        if listing.get('operator'):
            totals[listing['operator']] += 1
        profit = profit_total(listing)
        if profit is not None and listing.get("metrics", {}).get("salesComplete") is not False and listing.get("operator"):
            operators[listing["operator"]].append((key, profit))
    for operator, rows in operators.items():
        total = totals[operator]
        unknown = total - len(rows)
        for key, profit in rows:
            less = sum(value < profit for _, value in rows)
            equal = sum(value == profit for _, value in rows)
            low = (less + (equal - 1) / 2) / (total - 1) if total > 1 else .5
            high = (less + unknown + (equal - 1) / 2) / (total - 1) if total > 1 else .5
            
            
            result[key] = ("top" if low >= .8 else "bottom" if high <= .2
                           else "middle" if low > .2 and high < .8 else "unknown")
    return result


def listing_opportunities(listing):
    """Only actions supported by positive improvement estimates and explicit non-action.

    Supply: profitable sales, shortage, no existing supply response, choose shipping
    if local stock exists, otherwise purchase. Ads: 14d spend with no attributed
    orders, currently running; recommend review/pause, not an automatic pause.
    """
    if profit_total(listing) is None:
        return []
    opportunities = []
    for child in listing["children"]:
        identity = {k: child.get(k) for k in ("sid", "asin", "sellerSku", "localSku")}
        profit = child["profitEvidence"]
        unit_profit = number(profit.get("unitProfitCny"))
        supply = child.get("supplyEvidence", {})
        if (supply.get("complete") is True and supply.get("fresh") is True
                and supply.get("responseTaken") is False
                and unit_profit is not None and unit_profit > 0):
            gap = number(supply.get("uncoveredUnits14d"))
            local = number(supply.get("localStock"))
            if gap is not None and gap > 0 and local is not None and local >= 0:
                action = "核对本地可分配库存并评估发货" if local > 0 else "评估补货采购"
                recoverable = min(local, gap) if local > 0 else gap
                opportunities.append(dict(action=action, offer=identity,
                    opportunityCny=round(recoverable * unit_profit, 2),
                    basis="按近30天单件毛利×14天规划缺口估算，有本地库存时取库存与缺口较小值；本地库存不是可分配量。仅作机会排序，不承诺利润或到货时间。采购发货记录可能同步延迟。",
                    sourceAsOf=supply.get("asOf"), kind="supply"))
        ads = child.get("adOpportunityEvidence", {})
        cost = number(ads.get("costCny14d"))
        orders = number(ads.get("orders14d"))
        if (ads.get("complete") is True and ads.get("fresh") is True
                and ads.get("running") is True and ads.get("responseTaken") is False
                and ads.get("windowDays") == 14 and orders == 0
                and cost is not None and cost > 0):
            opportunities.append(dict(action="复核无转化广告并评估暂停", offer=identity,
                opportunityCny=round(cost, 2), kind="ads", sourceAsOf=ads.get("asOf"),
                basis="近14天无归因订单广告花费；以历史支出衡量止损空间，不保证未来收益"))
    return [r for r in opportunities if r["opportunityCny"] > 0 and r["sourceAsOf"]]


def promotion_opportunities(listing):
    """Growth requires actual profit, >=$12 average sale price and sellable stock."""
    total = profit_total(listing)
    if total is None or total <= 0 or listing.get("metrics", {}).get("salesComplete") is not True:
        return []
    actions = []
    for child in listing["children"]:
        profit = number(child["profitEvidence"].get("profitCny"))
        unit = number(child["profitEvidence"].get("unitProfitCny"))
        average_price_usd = number(child["profitEvidence"].get("averageSalePriceUsd"))
        sales = number(child.get("sales30d"))
        stock = child.get("stockSnapshotEvidence", {})
        available = number(stock.get("quantities", {}).get("fba_available"))
        daily = number(stock.get("quantities", {}).get("daily_sales"))
        if (profit is None or profit <= 0 or unit is None or unit <= 0
                or child["profitEvidence"].get("averageSalePriceComplete") is not True
                or average_price_usd is None or average_price_usd < 12
                or sales is None or sales <= 0 or available is None or available <= 0
                or daily is None or daily < 0 or stock.get("available") is not True
                or stock.get("fresh") is not True or not stock.get("asOf")):
            continue
        
        pace = max(sales / 30, daily)
        if available < pace * 14:
            continue
        actions.append(dict(action="优先推广：核对转化与广告效率，小步测试放量",
            offer={k: child.get(k) for k in ("sid", "asin", "sellerSku", "localSku")},
            kind="promotion", opportunityCny=round(profit, 2),
            sourceAsOf=stock["asOf"], sales30d=sales, available=available,
            averageSalePriceUsd=round(average_price_usd, 2),
            averageSalePriceCny=child["profitEvidence"].get("averageSalePriceCny"),
            usdRateToCny=child["profitEvidence"].get("usdRateToCny"),
            exchangePeriod=child["profitEvidence"].get("exchangePeriod"),
            coverageDays=round(available / pace, 1),
            basis=f"近30天平均成交单价${average_price_usd:.2f}（销售额÷销量，推广门槛≥$12）、毛利{profit:.2f}元、销量{sales:g}件；FBA可售{available:g}件，按较高日销可承接{available / pace:.1f}天。按已实现毛利排序，不是新增收益预测。先核对广告转化、预算和库存，再小步测试；不自动改广告或价格。"))
    return [a for a in actions if a["opportunityCny"] > 0]


def build_focus_candidates(portfolio):
    rows = list(portfolio)
    bands = classify_profit_bands(rows)
    candidates, evidence = [], {}
    for listing in rows:
        key = (listing["sid"], listing["listingAsin"])
        actions = promotion_opportunities(listing)
        band = "top" if actions else bands[key]
        if not actions and band == "bottom":
            actions = listing_opportunities(listing)
        if not actions:
            continue
        
        chosen = max(actions, key=lambda a: a["opportunityCny"])
        candidates.append(FocusCandidate(listing["operator"], *key, band,
            chosen["action"], chosen["opportunityCny"], True, False))
        evidence[key] = dict(band=band, profitCny=profit_total(listing),
                             priority=chosen, actions=actions,
                             metrics=listing["metrics"])
    return candidates, evidence
