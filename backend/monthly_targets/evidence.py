"""On-demand, read-only operating evidence for an already authorised target scope.

This module is not an alternative entry to company-insights: the calling route
must authorise the complete target scope before calling it. No API, workers,
external sync or Portal writes are invoked here.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from sqlalchemy.exc import SQLAlchemyError

from company_insights.calendar import market_calendar, relevant_events, site_code
from company_insights.service import _rows
from monthly_targets.domain import month_start, shift_month

MAX_OFFERS = 5000
MAX_METRICS = 20000
MAX_SCOPE = 50


def _today():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def _number(value):
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _sum(values):
    values = list(values)
    return sum(values, Decimal(0)) if values and all(v is not None for v in values) else None


def _round(value):
    return round(float(value), 2) if value is not None else None


def _key(row):
    return (str(row["sid"]), str(row.get("asin") or "").strip().casefold(),
            str(row.get("seller_sku") or ""))


def _read(conn, shops, cap):
    """Seven bounded bulk queries, independent of the number of products."""
    params = {"sids": [s["sid"] for s in shops], "int_sids": [int(s["sid"]) for s in shops],
              "start": cap - timedelta(days=55), "end": cap + timedelta(days=1)}
    watermarks = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ 'sales' AS source,
        sid, DATE(MAX(order_time)) AS day FROM sale_all
        WHERE sid IN :sids AND order_time >= :start AND order_time < :end GROUP BY sid
        UNION ALL SELECT 'profit' AS source, sid, DATE(MAX(datetime)) AS day FROM margin
        WHERE sid IN :int_sids AND datetime >= :start AND datetime < :end
          AND (is_parent IS NULL OR is_parent = 0) GROUP BY sid""", params, ("sids", "int_sids"))
    latest = {(str(r["sid"]), r["source"]): date.fromisoformat(str(r["day"])[:10])
              for r in watermarks if r.get("day")}
    full = all((s["sid"], source) in latest for s in shops for source in ("sales", "profit"))
    as_of = min(latest.values()) if full else cap
    params.update(start=as_of - timedelta(days=55), current_start=as_of - timedelta(days=27),
                  end=as_of + timedelta(days=1), limit=MAX_METRICS + 1)
    offers = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ listing_id, sid, asin,
        seller_sku, local_sku, item_name AS name, seller_category AS category,
        listing_update_date AS updated_at
        FROM listing WHERE sid IN :sids AND status = 1 AND is_delete = 0
          AND (parent_asin IS NULL OR parent_asin = '' OR parent_asin <> asin)
        ORDER BY listing_id LIMIT :offer_limit""", {**params, "offer_limit": MAX_OFFERS + 1}, ("sids",))
    sales = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, ASIN AS asin,
        MIN(MSKU) AS seller_sku, YEAR(order_time) AS year, MONTH(order_time) AS month,
        currency, CASE WHEN order_time >= :current_start THEN 'current' ELSE 'prior' END AS period,
        SUM(Sales) AS amount, SUM(CASE WHEN Sales IS NULL THEN 1 ELSE 0 END) AS missing
        FROM sale_all WHERE sid IN :sids AND order_time >= :start AND order_time < :end
        GROUP BY sid, ASIN, BINARY MSKU, YEAR(order_time), MONTH(order_time), currency, period
        ORDER BY sid, ASIN, seller_sku, year, month, currency, period LIMIT :limit""", params, ("sids",))
    profits = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, ASIN AS asin,
        MIN(seller_sku) AS seller_sku, YEAR(datetime) AS year, MONTH(datetime) AS month, Currency AS currency,
        CASE WHEN datetime >= :current_start THEN 'current' ELSE 'prior' END AS period,
        SUM(Gross_profit) AS amount, SUM(CASE WHEN Gross_profit IS NULL THEN 1 ELSE 0 END) AS missing
        FROM margin WHERE sid IN :int_sids AND datetime >= :start AND datetime < :end
          AND (is_parent IS NULL OR is_parent = 0)
        GROUP BY sid, ASIN, BINARY seller_sku, YEAR(datetime), MONTH(datetime), Currency, period
        ORDER BY sid, ASIN, seller_sku, year, month, Currency, period LIMIT :limit""", params, ("int_sids",))
    sales_days = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ sid,
        DATE(order_time) AS day FROM sale_all
        WHERE sid IN :sids AND order_time >= :start AND order_time < :end
        GROUP BY sid, DATE(order_time)""", params, ("sids",))
    profit_days = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ sid,
        DATE(datetime) AS day FROM margin WHERE sid IN :int_sids
          AND datetime >= :start AND datetime < :end AND (is_parent IS NULL OR is_parent = 0)
        GROUP BY sid, DATE(datetime)""", params, ("int_sids",))
    rates = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ year, month,
        currency_code, rate_to_cny FROM monthly_exchange_rate
        WHERE year BETWEEN :first_year AND :last_year""",
        {"first_year": params["start"].year, "last_year": as_of.year})
    return dict(as_of=as_of, full_watermark=full, offers=offers, sales=sales, profits=profits,
                sales_days=sales_days, profit_days=profit_days, rates=rates)


def _metrics(rows, rates, is_profit=False):
    grouped = defaultdict(list)
    for row in rows:
        value = _number(row.get("amount")) if not row.get("missing") else None
        if is_profit:
            currency = str(row.get("currency") or "").strip().upper()
            candidates = rates.get((int(row["year"]), int(row["month"]), currency), set())
            rate = Decimal(1) if currency in {"CNY", "RMB"} else next(iter(candidates)) if len(candidates) == 1 else None
            value = value * rate if value is not None and rate is not None else None
        grouped[(_key(row), row["period"])].append(value)
    return {key: _sum(values) for key, values in grouped.items()}


def _panel(key, title, summary, basis, columns, rows, notes):
    return dict(key=key, title=title, summary=summary, basis=basis,
                columns=[dict(key=k, label=label, format=fmt) for k, label, fmt in columns],
                rows=rows, notes=notes)


def assemble_evidence(shops, month, source):
    """Pure calculations; source absence and unknown money never become zero."""
    as_of = source["as_of"]
    current_start = as_of - timedelta(days=27)
    rates = defaultdict(set)
    for row in source["rates"]:
        value = _number(row.get("rate_to_cny"))
        rates[(int(row["year"]), int(row["month"]), str(row.get("currency_code") or "").strip().upper())].add(
            value if value is not None and value > 0 else None)
    truncated = (len(source["offers"]) > MAX_OFFERS or len(source["sales"]) > MAX_METRICS
                 or len(source["profits"]) > MAX_METRICS)
    sales = _metrics(source["sales"][:MAX_METRICS], rates)
    profits = _metrics(source["profits"][:MAX_METRICS], rates, True)
    by_sid = {s["sid"]: s for s in shops}
    offers = {}
    duplicates = 0
    for row in source["offers"][:MAX_OFFERS]:
        key = _key(row)
        if key in offers:
            duplicates += 1
            continue
        
        offers[key] = {**row, "shop": by_sid[key[0]]["name"], "site": by_sid[key[0]]["site"],
                       "profit_cny": profits.get((key, "current")) if key[1] and key[2] and not truncated else None,
                       "units": sales.get((key, "current")) if key[1] and key[2] and not truncated else None}
    valid_keys = {key for key in offers if key[1] and key[2]}
    unmatched = {key for key, period in profits if period == "current" and key not in valid_keys}
    categories = defaultdict(list)
    for offer in offers.values():
        categories[str(offer.get("category") or "未分类").strip() or "未分类"].append(offer)
    known = [o for o in offers.values() if o["profit_cny"] is not None]
    positive = sum((o["profit_cny"] for o in known if o["profit_cny"] > 0), Decimal(0))

    def distribution_row(kind, label, values):
        row = dict(kind=kind, label=label, offers=len(values),
                   profit_cny=None if truncated else _round(_sum(o["profit_cny"] for o in values)),
                   units=None if truncated else _round(_sum(o["units"] for o in values)),
                   known_offers=sum(o["profit_cny"] is not None for o in values), share=None)
        if kind == "当前品类":
            row["known_profit_cny"] = None if truncated else _round(_sum(
                o["profit_cny"] for o in values if o["profit_cny"] is not None))
        return row

    distribution = [distribution_row("盈利状态", label, [o for o in known if predicate(o["profit_cny"])])
                    for label, predicate in [("盈利", lambda v: v > 0), ("亏损", lambda v: v < 0), ("持平", lambda v: v == 0)]]
    distribution.append(distribution_row("盈利状态", "利润未知／未匹配", [o for o in offers.values() if o["profit_cny"] is None]))
    distribution.append(dict(kind="历史财务", label="未匹配当前在售链接", offers=len(unmatched), known_offers=sum(
        profits[(key, "current")] is not None for key in unmatched),
        profit_cny=None if truncated else _round(_sum(profits[(key, "current")] for key in unmatched)), units=None, share=None))
    distribution.extend(distribution_row("当前品类", category, values)
                        for category, values in sorted(categories.items(), key=lambda pair: (-len(pair[1]), pair[0]))[:12])
    for offer in sorted(known, key=lambda o: o["profit_cny"], reverse=True)[:8]:
        if offer["profit_cny"] <= 0:
            continue
        row = distribution_row("利润贡献Top", f"{offer['shop']} · {offer.get('local_sku') or offer['asin']} · {offer.get('name') or ''}", [offer])
        row["share"] = float(offer["profit_cny"] / positive) if positive and not truncated else None
        distribution.append(row)
    distribution_panel = _panel("distribution", "产品经营分布",
        f"当前货盘{len(offers)}条唯一链接，{len(known)}条有可换算利润；另有{len(unmatched)}条财务身份未匹配当前货盘。",
        "近28天已收到的非父体Gross_profit按发生月汇率折CNY；SID＋子ASIN＋Seller SKU精确匹配当前在售链接。",
        [("kind", "维度", "text"), ("label", "分类／商品", "text"), ("offers", "链接数", "number"),
         ("known_offers", "利润已知链接", "number"), ("profit_cny", "记录利润", "cny"),
         ("units", "记录销量", "number"), ("share", "占已知正利润", "percent")], distribution,
        ["品类分布、盈利状态及Top是同一货盘的不同视角，不可相加；空分类单列，Top占比以已知正利润为分母。",
         "当前货盘不是历史在售快照；停售、删除或身份缺失的财务记录单列，不随意归入商品。",
         f"品类仅展示链接数前12类；重复Listing身份去重{duplicates}条，缺利润/汇率或含空利润的合计显示未知。"])

    start, end = month_start(month), month_start(shift_month(month, 1)) - timedelta(days=1)
    calendars = {site: market_calendar(site, start, horizon=(end - start).days) for site in {s["site"] for s in shops}}
    seasonal = []
    for offer in offers.values():
        events = calendars[offer["site"]]["events"]
        for event in relevant_events(str(offer.get("name") or ""), str(offer.get("category") or ""), events):
            seasonal.append(dict(shop=offer["shop"], site=offer["site"], sku=offer.get("local_sku") or offer["asin"],
                product=offer.get("name"), event=event["title"], event_date=event["date"],
                event_end=event.get("endDate"), profit_cny=_round(offer["profit_cny"]), units=_round(offer["units"]),
                basis="品名／品类关键词匹配，需求及适配性待核实", source=event["source"]))
    seasonal.sort(key=lambda row: (row["event_date"], row["shop"], str(row["sku"])))
    seasonal_panel = _panel("seasonal", "目标月节日与季节商品候选",
        f"{month}按各店国家站点匹配{len(seasonal)}条候选，展示前20条。",
        "复用已核对的国家节庆日历，只选目标自然月内节点及与该月重叠的季节；候选来自当前货盘品名／品类。",
        [("shop", "店铺", "text"), ("sku", "SKU／ASIN", "text"), ("product", "商品", "text"),
         ("event", "目标月节点", "text"), ("event_date", "日期／季节开始", "text"),
         ("units", "近28天销量", "number"), ("profit_cny", "近28天利润", "cny")], seasonal[:20],
        ["关键词命中不是已确认需求；不推断节日销量增幅，不自动提高利润目标。无命中不代表没有节日商品。",
         "澳洲使用南半球季节，季节开始日可早于目标月；日期不是Amazon官宣促销档期，节庆名录不完整。",
         "商品可匹配多个节点，销量／利润不可按候选行相加。"])
    for site, calendar in sorted(calendars.items()):
        nodes = [f"{event['title']} {event['date']}" + (f"至{event['endDate']}" if event.get("endDate") else "")
                 for event in calendar["events"]]
        seasonal_panel["notes"].append(f"{site}目标月节点：" + ("；".join(nodes) if nodes else "当地节点待确认")
                                      + "。节点仅供审核背景，不表示当前商品已确认适配或存在需求增量。")

    coverage = {}
    for shop in shops:
        observed = {}
        for source_name in ("sales", "profit"):
            days = {str(row["day"])[:10] for row in source[source_name + "_days"] if str(row["sid"]) == shop["sid"]}
            observed[source_name] = dict(current=sum(current_start.isoformat() <= day <= as_of.isoformat() for day in days),
                prior=sum((current_start - timedelta(days=28)).isoformat() <= day < current_start.isoformat() for day in days))
        coverage[shop["sid"]] = observed
    comparable_sids = {sid for sid, c in coverage.items() if all(c[name][period] == 28
                       for name in ("sales", "profit") for period in ("current", "prior"))}
    opportunities = []
    for key, offer in offers.items():
        if truncated or key not in valid_keys or key[0] not in comparable_sids:
            continue
        current, prior = profits.get((key, "current")), profits.get((key, "prior"))
        units, prior_units = sales.get((key, "current")), sales.get((key, "prior"))
        if any(value is None for value in (current, prior, units, prior_units)) or units <= 0 or prior_units <= 0:
            continue
        ppu, prior_ppu = current / units, prior / prior_units
        alternatives = [(max(-current, Decimal(0)), "亏损贡献恢复至0", "假设当前亏损贡献降至0，销量不变；实际改善需核实成本、退款与广告。"),
                        (max((prior_ppu - ppu) * units, Decimal(0)), "恢复前28天每件利润", "保持近28天销量，每件利润恢复到前28天水平；不保证可实现。"),
                        (max((prior_units - units) * max(ppu, Decimal(0)), Decimal(0)), "恢复前28天销量", "保持近28天正的每件利润，销量恢复到前28天水平；需核对供货及需求。")]
        
        amount, scenario, basis = max(alternatives, key=lambda item: item[0])
        if amount <= 0:
            continue
        opportunities.append(dict(shop=offer["shop"], sku=offer.get("local_sku") or offer["asin"], product=offer.get("name"),
            current_profit_cny=_round(current), prior_profit_cny=_round(prior), units=_round(units), prior_units=_round(prior_units),
            unit_profit_cny=_round(ppu), prior_unit_profit_cny=_round(prior_ppu), loss_drag_cny=_round(max(-current, Decimal(0))),
            scenario=scenario, scenario_space_cny=_round(amount), basis=basis))
    opportunities.sort(key=lambda row: -row["scenario_space_cny"])
    opportunity_panel = _panel("opportunities", "利润上涨空间（条件情景）",
        f"{len(comparable_sids)}/{len(shops)}家店两段逐日均有销售及利润记录；{len(opportunities)}条可计算改善线索，展示前12条。",
        "比较近28天与前28天同一链接的销量及每件利润（Gross_profit÷Sales），每链接只展示三个互斥情景中的最大一项。",
        [("shop", "店铺", "text"), ("sku", "SKU／ASIN", "text"), ("units", "近28天销量", "number"),
         ("prior_units", "前28天销量", "number"), ("unit_profit_cny", "近28天每件利润", "cny"),
         ("prior_unit_profit_cny", "前28天每件利润", "cny"), ("loss_drag_cny", "近28天亏损拖累", "cny"),
         ("scenario", "单项情景", "text"), ("scenario_space_cny", "28天条件改善额", "cny"), ("basis", "计算假设", "text")], opportunities[:12],
        ["条件改善额不是预测、承诺收益或目标建议，不与实际利润、参考目标相加，也不自动修改正式目标。",
         "每链接仅取一项以避免重叠；未核验共享库存、广告资源及需求约束，跨链接情景也不汇总。",
         "缺任一期间销量／利润、非正销量或店铺任一源缺日时不计算；没有结果不等于没有上涨空间。",
         "每件利润使用同身份两源记录，退款及后补成本可能改变结果；逐日有记录不证明同步或月结完整。"])
    notes = ["仅已授权的完整目标店铺范围，按需读取既有业务表，不触发外部同步、文件生成或业务写入。",
             "利润沿用非父体Gross_profit，不称公司净利润，不重复扣广告；月结复核结果才可用于奖励结算。",
             "近28天及前28天以相同截止日回看，缺数据不补0；货盘为当前在售状态。"]
    if not source["full_watermark"]:
        notes.append("部分店铺缺少56天内销售／利润源截止日；当前记录仅供局部排查，完整范围与可比性未知。")
    if truncated:
        notes.append(f"读取已达上限（货盘{MAX_OFFERS}条／每类财务聚合{MAX_METRICS}行），仅展示局部明细，不提供利润合计、贡献占比或上涨情景。")
    return dict(as_of=as_of.isoformat(), month=month, scope=shops,
                period=dict(current_start=current_start.isoformat(), prior_start=(current_start - timedelta(days=28)).isoformat(), days=28),
                coverage=dict(shops=coverage, comparable_shops=len(comparable_sids), truncated=truncated),
                panels=[distribution_panel, seasonal_panel, opportunity_panel], notes=notes,
                seasonal_calendar=calendars)


def _unavailable(shops, month, empty, reason):
    result = assemble_evidence(shops, month, empty)
    result["notes"].append(reason)
    for panel in result["panels"]:
        panel.update(summary=reason, rows=[])
    result["unavailable"] = True
    return result


def load_evidence(shops, month):
    """The caller owns complete-scope ACL; this function never widens that scope."""
    month_start(month)  
    shops = [{"sid": str(s["sid"]), "name": str(s.get("name") or s["sid"]),
              "site": site_code(s.get("site") or s.get("name") or "")} for s in shops]
    shops = list({s["sid"]: s for s in shops}.values())
    cap = min(_today() - timedelta(days=1), month_start(shift_month(month, 1)) - timedelta(days=1))
    empty = dict(as_of=cap, full_watermark=False, offers=[], sales=[], profits=[], sales_days=[], profit_days=[], rates=[])
    if len(shops) > MAX_SCOPE:
        return _unavailable(shops, month, empty, "目标店铺范围超出50家按需分析上限，本次未取数；经营依据未知。")
    if any(not s["sid"].isascii() or not s["sid"].isdigit() for s in shops):
        return _unavailable(shops, month, empty, "目标范围含无法识别的店铺编号，本次未取数；请核对业务名册，经营依据未知。")
    if not shops:
        result = assemble_evidence(shops, month, empty)
        result["notes"].append("当前目标没有可分析店铺，未读取业务源。")
        return result
    try:
        from mwkj2_api.inventory_router import _get_engine, connect_with_retry
        with connect_with_retry(_get_engine()) as conn:
            source = _read(conn, shops, cap)
        return assemble_evidence(shops, month, source)
    except SQLAlchemyError:
        return _unavailable(shops, month, empty, "经营依据源暂不可用，本次利润分布及上涨空间未知，请稍后重试；不将缺失记录显示为0。")
