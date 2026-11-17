"""Official SP campaign/ad-group history, on demand and read only.

Amazon /history is authoritative for Amazon changes. Lingxing is queried with
log_source=erp only, so its Amazon mirror is not counted a second time.
"""
import hashlib
import json
import time
from collections import OrderedDict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import Lock

import requests
from sqlalchemy import text
from restock_board.sp_storage import sp_mapping_table

from . import amazon_ads


_CACHE = OrderedDict()
_LOCK = Lock()
_FIELDS = {"NAME": "名称", "STATUS": "状态", "CREATED": "创建",
           "BUDGET_AMOUNT": "预算", "DEFAULT_BID_AMOUNT": "默认竞价",
           "BID_AMOUNT": "竞价", "SMART_BIDDING_STRATEGY": "竞价策略"}


def _text(v):
    return "" if v is None else str(v)


def load_context(conn, offer):
    rows = conn.execute(text(f"""
        SELECT DISTINCT campaign_id, ad_group_id FROM {sp_mapping_table()}
        WHERE shop_name=:shop AND sku=:sku AND asin_info=:asin
          AND entity_level='商品广告' AND campaign_id IS NOT NULL AND campaign_id<>''
        ORDER BY campaign_id, ad_group_id LIMIT 201
    """), {"shop": offer["shop_name"], "sku": offer["seller_sku"], "asin": offer["asin"]}).mappings().all()
    auth = conn.execute(text("""
        SELECT a.ads_profile_id, a.ads_refresh_token, a.region AS ads_region
        FROM amz_shop_list s JOIN ads_shop_auth a
          ON a.name=s.Shop_Name AND a.marketplace_id=s.marketplace_id AND a.is_active=1
        WHERE s.sid=:sid ORDER BY a.id DESC LIMIT 1
    """), {"sid": offer["sid"]}).mappings().first()
    return dict(auth or {}), {(_text(r["campaign_id"]), _text(r["ad_group_id"])) for r in rows[:200]}, len(rows) > 200


def _event(source, raw, campaign, group, when, fields, actor):
    digest = hashlib.sha256(json.dumps(raw, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
    return {"id": source + ":" + digest, "date": when,
            "campaignId": campaign, "adGroupId": group,
            "scopeLabel": "广告组共享变更" if group else "活动级共享变更",
            "actor": actor or "源记录未提供", "fields": fields}


def amazon_event(raw, pairs):
    if not isinstance(raw, dict) or not isinstance(raw.get("metadata", {}), dict):
        raise ValueError("invalid Amazon event")
    kind, entity = raw.get("entityType"), _text(raw.get("entityId"))
    if kind == "CAMPAIGN":
        campaign, group = entity, ""
        if campaign not in {p[0] for p in pairs}:
            return None
    elif kind == "AD_GROUP":
        campaign, group = _text((raw.get("metadata") or {}).get("campaignId")), entity
        if (campaign, group) not in pairs:
            return None
    else:
        return None
    try:
        when = datetime.fromtimestamp(int(raw["timestamp"]) / 1000, timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None
    code = _text(raw.get("changeType"))
    return _event("amazon", raw, campaign, group, when,
                  [{"label": _FIELDS.get(code, code), "before": _text(raw.get("previousValue")),
                    "after": _text(raw.get("newValue"))}], "源记录未提供")


def lingxing_event(raw, pairs, profile):
    if not isinstance(raw, dict):
        raise ValueError("invalid Lingxing event")
    if _text(raw.get("profile_id")) != profile or raw.get("sponsored_type") != "sp":
        return None
    campaign, group = _text(raw.get("campaign_id")), _text(raw.get("ad_group_id"))
    kind = raw.get("operate_type")
    if kind == "campaigns":
        if campaign not in {p[0] for p in pairs}:
            return None
        group = ""
    elif kind == "adGroups":
        if (campaign, group) not in pairs or _text(raw.get("object_id")) != group:
            return None
    else:
        return None
    before = {x["code"]: _text(x.get("value")) for x in raw.get("operate_before", []) if isinstance(x, dict) and x.get("code")}
    after = {x["code"]: _text(x.get("value")) for x in raw.get("operate_after", []) if isinstance(x, dict) and x.get("code")}
    fields = [{"label": _FIELDS.get(k, k), "before": before.get(k, ""), "after": after.get(k, "")}
              for k in dict.fromkeys([*before, *after]) if before.get(k) != after.get(k)]
    if not fields or not raw.get("operate_time"):
        return None
    return _event("lingxing_erp", raw, campaign, group, _text(raw["operate_time"]), fields, _text(raw.get("user_name")))


def _amazon(auth, pairs, start, end, deadline):
    token, client, profile = amazon_ads._access_token(auth)
    ids = sorted({p[0] for p in pairs})
    body = {"fromDate": int(start.timestamp()*1000), "toDate": int(end.timestamp()*1000),
            "count": 200, "sort": {"key": "DATE", "direction": "DESC"},
            "eventTypes": {"CAMPAIGN": {"parents": [{"useProfileIdAdvertiser": True}], "eventTypeIds": ids},
                           "AD_GROUP": {"parents": [{"campaignId": cid} for cid in ids]}}}
    events, seen = [], set()
    partial = True
    for page in range(3):
        if time.monotonic() >= deadline:
            break
        response = amazon_ads._session().post(amazon_ads._endpoint(auth) + "/history",
            headers={"Authorization": "Bearer " + token, "Amazon-Advertising-API-ClientId": client,
                     "Amazon-Advertising-API-Scope": profile, "Content-Type": "application/json",
                     "Accept": "application/vnd.historyresponse.v1.1+json"},
            json={**body, "pageOffset": page}, timeout=8)
        if not response.ok:
            raise amazon_ads.AmazonAdsReadError(f"Amazon 历史查询失败（HTTP {response.status_code}）")
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("events"), list) or "totalRecords" not in payload:
            raise ValueError("invalid history response")
        for raw in payload["events"]:
            event = amazon_event(raw, pairs)
            if event and event["id"] not in seen:
                seen.add(event["id"])
                events.append(event)
        if (page+1)*200 >= int(payload["totalRecords"]):
            partial = False
            break
        if not payload["events"]:
            break
    return events, partial


def _lingxing(sid, profile, pairs, start, end, deadline):
    
    
    from mwkj2_api.ads_overview_router import (
        _lingxing_openapi_credentials, _get_lingxing_access_token, _generate_lingxing_sign,
    )
    credentials = _lingxing_openapi_credentials()
    if not credentials:
        raise ValueError("missing credentials")
    app_id, secret = credentials
    token = _get_lingxing_access_token(app_id, secret)
    if not token:
        raise ValueError("missing token")
    events, seen, partial = [], set(), False
    for kind in ("campaigns", "adGroups"):
        complete = False
        for page in range(3):
            if time.monotonic() >= deadline:
                break
            body = {"sid": int(sid), "log_source": "erp", "sponsored_type": "sp",
                    "operate_type": kind, "start_date": start.date().isoformat(),
                    "end_date": end.date().isoformat(), "offset": page*200, "length": 200}
            public = {"access_token": token, "app_key": app_id, "timestamp": str(int(time.time()))}
            response = requests.post("https://openapi.lingxing.com/pb/openapi/newad/apiLogStandard",
                params={**public, "sign": _generate_lingxing_sign({**public, **body}, app_id)},
                json=body, headers={"X-API-VERSION": "2", "Content-Type": "application/json"}, timeout=8)
            if not response.ok:
                raise ValueError("lingxing request failed")
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("code") not in (0, "0") or not isinstance(payload.get("data"), list) or "total" not in payload:
                raise ValueError("invalid lingxing response")
            for raw in payload["data"]:
                event = lingxing_event(raw, pairs, profile)
                if event and event["id"] not in seen:
                    seen.add(event["id"])
                    events.append(event)
            if (page+1)*200 >= int(payload["total"]):
                complete = True
                break
            if not payload["data"]:
                break
        partial |= not complete
    return events, partial


def fetch_history(offer, auth, pairs, association_partial=False):
    
    key = (str(offer["sid"]), offer["asin"], offer["seller_sku"],
           _text(auth.get("ads_profile_id")), tuple(sorted(pairs)), association_partial)
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and time.monotonic() - cached[0] < 600:
            return deepcopy(cached[1])
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=29)
    result = {"checkedAt": end.isoformat(timespec="seconds"), "sources": [],
              "note": f"{start.date()} 至 {end.date()} SP 活动与广告组历史；按商品广告结构 ID 关联，不代表历史时点的独占归属。关键词、否词和商品投放层日志暂未覆盖。成功结果缓存 10 分钟。"}
    for source, label, time_label in [("amazon", "Amazon 官方历史", "北京时间（UTC+8）"),
                                      ("lingxing_erp", "领星 ERP 操作历史", "站点时间（源值）")]:
        item = {"key": source, "label": label, "timeLabel": time_label, "status": "unavailable", "events": [], "note": ""}
        try:
            if not pairs:
                item.update(status="unmatched", note="未取得精确活动关联，未猜测其它商品的历史。")
            elif not auth.get("ads_profile_id"):
                item["note"] = "店铺广告 Profile 未配置，无法安全匹配历史。"
            else:
                deadline = time.monotonic() + 25
                events, partial = (_amazon(auth, pairs, start, end, deadline) if source == "amazon" else
                                    _lingxing(offer["sid"], _text(auth["ads_profile_id"]), pairs, start, end, deadline))
                item.update(status="partial" if partial or association_partial else "available",
                            events=sorted(events, key=lambda e: e["date"], reverse=True),
                            note="来源历史记录不等同于当前状态；操作人缺失时不推断。")
        except (amazon_ads.AmazonAdsReadError, requests.RequestException, ValueError, TypeError, KeyError):
            item["note"] = "官方来源读取失败，请检查授权或稍后重试；不代表没有操作记录。"
        result["sources"].append(item)
    if all(s["status"] == "available" for s in result["sources"]):
        with _LOCK:
            _CACHE[key] = (time.monotonic(), deepcopy(result))
            _CACHE.move_to_end(key)
            while len(_CACHE) > 32:
                _CACHE.popitem(last=False)
    return result
