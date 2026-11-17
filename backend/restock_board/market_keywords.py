"""Sorftime 市场词只读证据：按权威站点隔离，保留实际采集时间和指标口径。"""
import json

from sqlalchemy import text

from .operator_keywords import MARKETS

NOTE = "Sorftime 月搜索量和自然排名为站点级市场证据，不代表本店访客量或转化率。"


def load_keywords(conn, asin, *, sid=None, shop=None):
    """调用方先校验店铺权限；同站点同 ASIN 的公开市场词可共享。"""
    result = {
        "asin": asin, "market": None, "available": False, "keywords": [],
        "scope": "market_asin", "searchVolumePeriod": "month",
        "weeklyTrafficComparable": False, "conversionComparable": False,
        "source": "Sorftime 反查 · mwkj2 每日轮询快照",
        "snapshotDate": None, "fetchedAt": None, "status": None, "note": NOTE,
    }
    predicate = "sid = :store" if sid is not None else "Shop_Name = :store"
    stores = conn.execute(text(
        "SELECT marketplace_id FROM amz_shop_list WHERE " + predicate + " LIMIT 2"
    ), {"store": str(sid if sid is not None else shop)}).mappings().all()
    if len(stores) != 1:
        return {**result, "note": "当前店铺站点未唯一确认，暂无可用的流量词证据。"}
    market = MARKETS.get(str(stores[0]["marketplace_id"] or "").strip())
    if not market:
        return {**result, "note": "当前店铺站点暂无可用的 Sorftime 市场词数据。"}
    result["market"] = market
    row = conn.execute(text("""
        SELECT snapshot_date, sorftime_status, sorftime_fetched_at, sorftime_keywords_json
        FROM restock_external_keyword_signal_snapshot
        WHERE asin = :asin AND market = :market
        ORDER BY snapshot_date DESC, sorftime_fetched_at DESC, id DESC
        LIMIT 1
    """), {"asin": asin, "market": market}).mappings().first()
    if not row:
        return {**result, "note": "当前站点的 ASIN 尚无反查结果。"}
    result.update(
        snapshotDate=str(row["snapshot_date"] or "")[:10] or None,
        fetchedAt=str(row["sorftime_fetched_at"] or "")[:19] or None,
        status=str(row["sorftime_status"] or ""),
    )
    if result["status"] != "ok":
        return {**result, "note": "最新反查未成功，暂无可用的市场词证据。"}
    try:
        raw = json.loads(row["sorftime_keywords_json"] or "[]")
    except (TypeError, ValueError):
        return {**result, "note": "关键词数据解析失败，暂无可用的市场词证据。"}
    keywords = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        word = str(item.get("keyword") or "").strip()
        if not word:
            continue
        try:
            volume = int(float(item["monthlySearchVolume"]))
        except (KeyError, TypeError, ValueError, OverflowError):
            volume = None
        keywords.append({
            "keyword": word, "monthlySearchVolume": volume,
            "exposurePosition": str(item.get("exposurePosition") or ""),
            "organicPosition": str(item.get("organicPosition") or ""),
            "organicExposureTime": str(item.get("organicExposureTime") or ""),
        })
    keywords.sort(key=lambda item: item["monthlySearchVolume"] or 0, reverse=True)
    return {**result, "available": bool(keywords), "keywords": keywords,
            "note": NOTE if keywords else "当前站点的最新反查未返回有效市场词。"}
