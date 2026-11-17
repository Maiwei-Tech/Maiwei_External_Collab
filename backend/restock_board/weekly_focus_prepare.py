"""Join source adapters for an explicitly requested, authorized operator review.

The caller supplies a full server-loaded portfolio, never browser product rows.
This step does not create batches or commit either database.
"""
from collections import Counter
from copy import deepcopy
from datetime import timedelta
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from restock_board.weekly_focus_ads import read_ad_opportunity
from restock_board.weekly_focus_evidence import attach_generation_profits, recent
from restock_board.weekly_focus_opportunities import (
    build_focus_candidates, classify_profit_bands, number, profit_total,
)
from restock_board.weekly_focus_source import offer_key
from restock_board.weekly_focus_stock import read_stock_snapshot, build_supply_evidence
from restock_board.weekly_focus_supply import read_supply_response


def read_usd_exchange_rate(conn, *, now):
    """Return one auditable current-month USD→CNY rate; ambiguity stays unknown."""
    rows = conn.execute(text("""
        SELECT rate_to_cny, year, month
        FROM monthly_exchange_rate
        WHERE currency_code='USD' AND year=:year AND month=:month
    """), {"year": now.year, "month": now.month}).mappings().all()
    if len(rows) != 1:
        return dict(available=False, reason="当月美元汇率缺失或重复")
    rate = number(rows[0].get("rate_to_cny"))
    if rate is None or rate <= 0:
        return dict(available=False, reason="当月美元汇率无效")
    return dict(available=True, rateToCny=rate,
                period=f"{int(rows[0]['year']):04d}-{int(rows[0]['month']):02d}",
                source="monthly_exchange_rate.rate_to_cny")


def attach_average_sale_price(portfolio, exchange):
    """Freeze actual 30-day revenue per sold unit in USD into each offer."""
    rate = number(exchange.get("rateToCny")) if exchange.get("available") is True else None
    for listing in portfolio:
        for child in listing["children"]:
            profit = child.get("profitEvidence", {})
            revenue = number(profit.get("revenueCny"))
            units = number(profit.get("units"))
            complete = bool(rate and revenue is not None and revenue >= 0
                            and units is not None and units > 0)
            profit.update(
                averageSalePriceComplete=complete,
                averageSalePriceCny=round(revenue / units, 2) if complete else None,
                
                averageSalePriceUsd=revenue / units / rate if complete else None,
                usdRateToCny=rate,
                exchangePeriod=exchange.get("period"),
                exchangeSource=exchange.get("source"),
            )


def prepare_operator_focus(engine, db, user, portfolio, *, operator, now):
    started = monotonic()
    rows = deepcopy(list(portfolio))
    if not operator or any(r.get("operator") != operator for r in rows):
        raise ValueError("Full single-operator portfolio required")
    identities = [offer_key(child) for row in rows for child in row["children"]]
    if any(not all(key) for key in identities) or len(identities) != len(set(identities)):
        raise ValueError("Incomplete or duplicate offer identities")
    
    rows, coverage = attach_generation_profits(rows, now=now)
    try:
        with engine.connect() as conn:
            exchange = read_usd_exchange_rate(conn, now=now)
    except SQLAlchemyError:
        exchange = dict(available=False, reason="当月美元汇率查询失败")
    attach_average_sale_price(rows, exchange)
    bands = classify_profit_bands(rows)
    now = now + timedelta(seconds=monotonic() - started)
    reasons = Counter()
    evaluated_offers = 0
    for row in rows:
        bottom = bands[(row['sid'], row['listingAsin'])] == 'bottom'
        evaluate = ((bottom or (profit_total(row) or 0) > 0)
                    and row.get('metrics', {}).get('salesComplete') is True)
        for child in row["children"]:
            if not evaluate:
                for field in ('adOpportunityEvidence', 'supplyResponseEvidence',
                              'stockSnapshotEvidence', 'supplyEvidence'):
                    child[field] = dict(complete=False, fresh=False, evaluated=False,
                        responseTaken=None, reason='非已核实推广或整改候选，本轮未查询动作明细')
                continue
            evaluated_offers += 1
            
            
            readers = ((
                ("adOpportunityEvidence", lambda c: read_ad_opportunity(c, child, now=now)),
                ("supplyResponseEvidence", lambda c: read_supply_response(c, db, user, child, now=now)),
            ) if bottom else ()) + (
                ("stockSnapshotEvidence", lambda c: read_stock_snapshot(c, child, now=now)),)
            for field, read in readers:
                try:
                    with engine.connect() as conn:
                        child[field] = read(conn)
                except SQLAlchemyError:
                    child[field] = dict(complete=False, available=False, reason="来源查询失败")
                except HTTPException as exc:
                    if exc.status_code not in {403, 409}:
                        raise
                    child[field] = dict(complete=False, available=False, reason="来源身份或权限待核")
                evidence = child[field]
                if not (evidence.get("complete") is True or evidence.get("available") is True):
                    reasons[field + ":" + evidence.get("reason", "来源覆盖不足")] += 1
            stock = child["stockSnapshotEvidence"]
            stock["fresh"] = stock.get("available") is True and recent(stock.get("asOf"), now, hours=24)
            child["supplyEvidence"] = build_supply_evidence(
                stock, child.get("supplyResponseEvidence", {}), now=now)
            if bottom and not child["supplyEvidence"]["complete"]:
                reasons["supplyEvidence:" + child["supplyEvidence"]["reason"]] += 1
    candidates, evidence = build_focus_candidates(rows)
    invalid_metrics = sum(profit_total(r) is None or not r.get("metrics", {}).get("salesComplete")
                          for r in rows)
    pricing_unknown = sum(
        child.get("profitEvidence", {}).get("averageSalePriceComplete") is not True
        for row in rows if (profit_total(row) or 0) > 0
        for child in row["children"]
        if (number(child.get("profitEvidence", {}).get("profitCny")) or 0) > 0
        and (number(child.get("profitEvidence", {}).get("units")) or 0) > 0
    )
    if invalid_metrics:
        reasons["利润或销量覆盖不足"] = invalid_metrics
    if pricing_unknown:
        reasons["推广平均成交单价或美元汇率覆盖不足"] = pricing_unknown
    return dict(portfolio=rows, candidates=candidates, evidence=evidence,
                actionCoverage=dict(evaluatedOffers=evaluated_offers, totalOffers=len(identities)),
                profitCoverage=coverage, reasons=dict(reasons),
                metricsReady=bool(rows) and invalid_metrics < len(rows) and pricing_unknown == 0,
                writesPerformed=False)
