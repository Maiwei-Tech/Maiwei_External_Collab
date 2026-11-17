"""Read existing advertising adjustment evidence; never collect or execute ads.

The source has no actor/API-result column. Even an action-shaped entry is not
proof of Amazon acceptance. Campaign membership comes from exact offer reports,
and is explicitly historical/current shared evidence, not event-time ownership.
"""
from datetime import date, timedelta

from sqlalchemy import text
from restock_board.sp_storage import sp_mapping_table
from sqlalchemy.exc import SQLAlchemyError


LIMIT = 100
ACTION_LABELS = {
    "adjust_bid": "调整竞价", "cap_bid": "限制竞价", "ramp_bid": "提高竞价",
    "revert_ramp": "回撤竞价", "bid_floor": "设置竞价下限",
    "set_default_bid": "调整默认竞价", "kw_adjust_bid": "调整关键词竞价",
    "pause": "暂停广告", "pause_manual": "手动暂停广告", "kw_pause": "暂停关键词",
    "low_stock_pause": "低库存暂停", "oos_pause": "缺货暂停",
    "low_stock_resume": "低库存恢复投放", "oos_resume": "恢复投放",
    "resume_manual": "手动恢复广告", "owner_pause": "运营暂停广告",
    "owner_resume": "运营恢复广告", "create_campaign": "创建广告活动",
    "create_manual_exact": "创建精准广告", "create_nested": "创建广告活动",
    "budget_tier_up": "提高预算档位", "budget_tier_down": "降低预算档位",
    "raise_budget": "提高预算", "budget_manual": "手动调整预算",
    "set_budget_fixed": "设置固定预算", "align_budget": "调整预算",
    "adjust_placement": "调整广告位加价", "reset_placement": "重置广告位加价",
    "placement_manual": "手动调整广告位", "bidding_strategy": "调整竞价策略",
    "adjust_strategy": "调整竞价策略", "add_negative": "添加否定关键词",
    "add_negative_asin": "添加否定商品", "rename_color": "修改广告名称",
    "dp_night": "夜间调整竞价", "dp_restore": "恢复日间竞价",
    "new_shop_ramp": "新店提高广告组竞价", "new_product_ramp": "新品提高竞价",
}
NOTE = (
    "近 90 天广告调整台账；已排除保持不动、待创建及建议记录。"
    "台账未保存操作人和完整执行回执，不代表已在 Amazon 生效；"
    "也不覆盖 Amazon 后台或领星的全部人工操作。"
)


def _str(value):
    return "" if value is None else str(value)


def event_from_row(row, *, asin, seller_sku, campaign_ids, group_pairs):
    """Defence in depth: reject another SKU/ASIN even in a shared campaign."""
    source_asin = _str(row.get("asin")).strip()
    source_sku = _str(row.get("sku")).strip()
    campaign_id = _str(row.get("campaign_id")).strip()
    if source_asin and source_asin != asin:
        return None
    if source_sku and source_sku != seller_sku:
        return None
    if source_asin != asin and campaign_id not in campaign_ids:
        return None
    group_id = _str(row.get("ad_group_id")).strip()
    if source_asin != asin and group_id and (campaign_id, group_id) not in group_pairs:
        return None
    action = _str(row.get("action"))
    if (action.startswith("hold_") or "suggest" in action or action in {
        "manual_hold", "struct_flag", "struct_clear", "create_wait_listing",
        "create_inbound_wait", "low_stock_void", "owner_zero_void",
    }):
        return None
    
    scope = ("店铺 + ASIN 共享记录" if source_asin == asin
             else "活动关联记录（按已有商品广告报表匹配）")
    if source_asin == asin and source_sku == seller_sku:
        scope = "源记录匹配当前 ASIN + Seller SKU；活动级动作可能影响其它商品"
    failed = action.endswith("_failed")
    return {
        "id": f"ad_adjustment:{row['id']}",
        "date": _str(row.get("change_date")),
        "recordedAt": _str(row.get("created_at")),
        "title": ACTION_LABELS.get(action.removesuffix("_failed"), "广告调整"),
        "action": action,
        "before": _str(row.get("before_value")),
        "after": _str(row.get("after_value")),
        "note": _str(row.get("reason")),
        "campaignId": campaign_id,
        "campaignName": _str(row.get("campaign_name")),
        "adGroupId": _str(row.get("ad_group_id")),
        "targetId": _str(row.get("target_id")),
        "entityLevel": _str(row.get("entity_level")),
        "scopeLabel": scope,
        "statusLabel": "源记录标记失败" if failed else "执行结果未核验",
        "actor": "源记录未提供",
        "sourceLabel": "广告调整台账",
    }


def fetch_ad_changes(conn, offer, *, today=None):
    shop = _str(offer.get("shop_name")).strip()
    asin = _str(offer.get("asin")).strip()
    sku = _str(offer.get("seller_sku")).strip()
    result = {"status": "unavailable", "events": [], "partial": False, "note": NOTE}
    if not shop or not asin or not sku:
        result["note"] = "商品或店铺身份不完整，无法读取广告记录。"
        return result
    today = today or date.today()
    params = {"shop": shop, "asin": asin, "sku": sku,
              "since": today - timedelta(days=89), "until": today + timedelta(days=1)}
    try:
        
        
        campaigns = conn.execute(text(f"""
            SELECT DISTINCT campaign_id, ad_group_id FROM {sp_mapping_table()}
            WHERE shop_name=:shop AND sku=:sku AND asin_info=:asin
              AND entity_level='商品广告' AND campaign_id IS NOT NULL AND campaign_id<>''
            ORDER BY campaign_id, ad_group_id LIMIT 201
        """), params).mappings().all()
        ids = {_str(r["campaign_id"]) for r in campaigns[:200]}
        pairs = {(_str(r["campaign_id"]), _str(r["ad_group_id"])) for r in campaigns[:200]}
        placeholders = []
        for i, (campaign_id, group_id) in enumerate(sorted(pairs)):
            key = f"campaign_{i}"
            params[key] = campaign_id
            params[f"group_{i}"] = group_id
            placeholders.append(f"(campaign_id=:{key} AND (ad_group_id='' OR ad_group_id IS NULL OR ad_group_id=:group_{i}))")
        campaign_clause = (f"OR ({' OR '.join(placeholders)})" if ids else "")
        rows = conn.execute(text(f"""
            SELECT id, change_date, created_at, asin, sku, action, before_value,
                   after_value, reason, campaign_id, campaign_name, ad_group_id,
                   target_id, entity_level
            FROM ad_adjustment_log
            WHERE shop_name=:shop AND change_date>=:since AND change_date<:until
              AND (asin=:asin {campaign_clause})
              AND (asin=:asin OR asin='' OR asin IS NULL)
              AND (sku=:sku OR sku='' OR sku IS NULL)
              AND action NOT LIKE 'hold\\_%'
              AND action NOT LIKE '%suggest%'
              AND action NOT IN ('manual_hold','struct_flag','struct_clear',
                'create_wait_listing','create_inbound_wait','low_stock_void','owner_zero_void')
            ORDER BY change_date DESC, id DESC LIMIT 101
        """), params).mappings().all()
    except SQLAlchemyError:
        
        result["note"] = "广告调整台账读取失败，无法确认是否有记录，请重试。"
        return result
    result.update(status="available", partial=len(rows) > LIMIT or len(campaigns) > 200,
                  events=[event for row in rows[:LIMIT]
                          if (event := event_from_row(row, asin=asin, seller_sku=sku, campaign_ids=ids, group_pairs=pairs))])
    return result
