"""Read-only advertised-offer evidence for weekly opportunity evaluation."""
from datetime import datetime, timedelta

from sqlalchemy import text
from restock_board.sp_storage import sp_config_table

from restock_board.queries import fetch_ad_snapshot_campaigns_for_offer
from restock_board.weekly_focus_evidence import recent, CN
from restock_board.weekly_focus_opportunities import number
from listing.services.competitor_spapi import _marketplaces_config


def _running_state(campaign):
    """A stopped ancestor proves inactivity; running requires all three levels."""
    aliases = {"已启用": "ENABLED", "已暂停": "PAUSED", "已归档": "ARCHIVED"}
    values = [str(campaign.get(k) or "").strip().upper()
              for k in ("state", "adState", "adGroupState")]
    values = [aliases.get(value, value) for value in values]
    if any(value in {"PAUSED", "ARCHIVED"} for value in values):
        return False
    if all(value == "ENABLED" for value in values):
        return True
    return None


def _read_group_states(conn, params):
    """Resolve every exact-offer group, not the MAX group ID of a campaign."""
    rows = conn.execute(text(f"""
        WITH latest_product AS (
          SELECT campaign_id, MAX(updated_at) AS updated_at
          FROM {sp_config_table()}
          WHERE shop_name=:shop AND entity_level='商品广告'
            AND sku=:sku AND asin_info=:asin
          GROUP BY campaign_id
        ), product_groups AS (
          SELECT DISTINCT p.campaign_id, p.ad_group_id
          FROM {sp_config_table()} p JOIN latest_product l
            ON p.campaign_id=l.campaign_id AND p.updated_at=l.updated_at
          WHERE p.shop_name=:shop AND p.entity_level='商品广告'
            AND p.sku=:sku AND p.asin_info=:asin
        ), ranked_groups AS (
          SELECT g.campaign_id,g.ad_group_id,g.state,g.updated_at,
            ROW_NUMBER() OVER (PARTITION BY g.campaign_id,g.ad_group_id
              ORDER BY g.updated_at DESC,g.created_at DESC,g.id DESC) AS row_no
          FROM {sp_config_table()} g JOIN product_groups p
            ON g.campaign_id=p.campaign_id AND g.ad_group_id=p.ad_group_id
          WHERE g.shop_name=:shop AND g.entity_level='广告组'
        )
        SELECT p.campaign_id,p.ad_group_id,g.state,g.updated_at
        FROM product_groups p LEFT JOIN ranked_groups g
          ON p.campaign_id=g.campaign_id AND p.ad_group_id=g.ad_group_id AND g.row_no=1
        LIMIT 1001
    """), params).mappings().all()
    if len(rows) >= 1001:
        return {}
    groups = {}
    for row in rows:
        groups.setdefault(str(row['campaign_id']), []).append(dict(row))
    return groups


def read_ad_opportunity(conn, offer, *, now):
    
    end = now.date() - timedelta(days=1)
    start = end - timedelta(days=13)
    result = dict(complete=False, fresh=False, responseTaken=None,
                  windowDays=14, periodStart=str(start), periodEnd=str(end),
                  source="sp_report_daily + sp_report", asOf=None)
    params = dict(sid=str(offer["sid"]), asin=offer["asin"], sku=offer["sellerSku"],
                  start=start, end=end)
    shops = conn.execute(text("SELECT Shop_Name, Currency, marketplace_id FROM amz_shop_list WHERE sid=:sid"),
                         params).mappings().all()
    if len(shops) != 1:
        return {**result, 'reason': '店铺归属不唯一'}
    params["shop"] = shops[0]["Shop_Name"]
    currency = str(shops[0]["Currency"] or "").strip().upper()
    market_currency = str((_marketplaces_config().get(shops[0]['marketplace_id']) or {}).get('currency') or '').upper()
    if currency and market_currency and currency != market_currency:
        return {**result, 'reason': '店铺币种与站点币种冲突'}
    currency = currency or market_currency
    if not currency:
        return {**result, 'reason': '店铺与站点币种未确认'}
    rows = conn.execute(text("""
        SELECT report_date, cost, orders, updated_at
        FROM sp_report_daily
        WHERE shop_name=:shop AND entity_level='商品广告'
          AND sku=:sku AND asin_info=:asin
          AND report_date>=:start AND report_date<=:end
    """), params).mappings().all()
    
    
    dates = {str(r["report_date"])[:10] for r in rows}
    if dates != {str(start + timedelta(days=i)) for i in range(14)}:
        return {**result, 'reason': '商品广告未覆盖14个完整日期', 'coveredDays': len(dates)}
    def closed_report(row):
        try:
            updated = datetime.fromisoformat(str(row['updated_at']).replace('Z', '+00:00'))
            updated = updated.replace(tzinfo=CN) if updated.tzinfo is None else updated
            closed = datetime.fromisoformat(str(row['report_date'])[:10]).replace(tzinfo=CN) + timedelta(days=1)
            checked = now.replace(tzinfo=CN) if now.tzinfo is None else now
            return closed <= updated <= checked
        except (TypeError, ValueError):
            return False
    if any(number(r["cost"]) is None or number(r["orders"]) is None
           or number(r["cost"]) < 0 or number(r["orders"]) < 0
           or not closed_report(r) for r in rows):
        return {**result, 'reason': '日报数量或闭日时间无效'}
    latest = [r for r in rows if str(r['report_date'])[:10] == str(end)]
    if not latest or any(not recent(r['updated_at'], now, hours=48) for r in latest):
        return {**result, 'reason': '最新完整日报已过期'}
    rates = {}
    for day in dates:
        year, month = map(int, day.split("-")[:2])
        if (year, month) in rates:
            continue
        values = conn.execute(text("""
            SELECT rate_to_cny FROM monthly_exchange_rate
            WHERE currency_code=:currency AND year=:year AND month=:month
        """), dict(currency=currency, year=year, month=month)).scalars().all()
        if currency == "CNY":
            rates[year, month] = 1.0
        elif len(values) == 1 and number(values[0]) is not None and number(values[0]) > 0:
            rates[year, month] = number(values[0])
        else:
            return {**result, 'reason': '月份汇率缺失或歧义'}
    campaigns = fetch_ad_snapshot_campaigns_for_offer(conn, shop_name=params["shop"],
        seller_sku=params["sku"], asin=params["asin"], limit=100)
    if not campaigns or len(campaigns) >= 100:
        return {**result, 'reason': '广告活动快照缺失或可能截断'}
    groups = (_read_group_states(conn, params)
              if any(not c.get('adGroupState') for c in campaigns) else {})
    states = []
    for campaign in campaigns:
        if (campaign.get("stateLevel") != "campaign"
                or not recent(campaign.get("stateAt"), now, hours=48)
                or not recent(campaign.get("productStateAt"), now, hours=48)):
            return {**result, 'reason': '广告层级或快照时间待核'}
        running = _running_state(campaign)
        if running is None and not campaign.get('adGroupState'):
            linked = groups.get(str(campaign.get('campaignId')), [])
            if not linked or any(not g['ad_group_id'] or not recent(g['updated_at'], now, hours=48)
                                 for g in linked):
                return {**result, 'reason': '广告组独立快照缺失或过期'}
            group_running = [_running_state({**campaign, 'adGroupState': g['state']}) for g in linked]
            if all(value is True for value in group_running):
                running = True
            elif all(value is False for value in group_running):
                running = False
            
            
        if running is None:
            return {**result, 'reason': '活动、广告组或商品广告状态未知'}
        states.append(running)
    
    
    if any(states) and not all(states):
        return {**result, 'reason': '部分广告已暂停，历史花费不能归于仍运行的活动'}
    cost = sum(number(r["cost"]) * rates[tuple(map(int, str(r["report_date"])[:7].split("-")))]
               for r in rows)
    result.update(complete=True, fresh=True, running=all(states), responseTaken=not all(states),
                  costCny14d=round(cost, 2), orders14d=sum(number(r["orders"]) for r in rows),
                  asOf=min(str(r["updated_at"]) for r in latest), currency="CNY")
    return result
