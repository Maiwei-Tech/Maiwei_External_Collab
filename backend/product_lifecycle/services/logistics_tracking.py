
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

ENDPOINT = "https://api.track123.com/gateway/open-api/tk/v2/track/query"
BATCH_SIZE = 100                      
CACHE_TABLE = "logistics_track_cache"


REFRESH_HOURS_IN_TRANSIT = int(os.environ.get("LGI_TRACK_REFRESH_HOURS", "12"))


class Track123NotConfigured(RuntimeError):
    """没配 TRACK123_API_KEY。调用方要把它翻译成「未配置」提示,不是报错弹窗。"""


def api_key() -> str:
    return (os.environ.get("TRACK123_API_KEY") or "").strip()


def is_configured() -> bool:
    return bool(api_key())




def _pick_time(value: Any) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    s = str(value or "").strip()
    if not s:
        return None
    s = s.replace("T", " ").replace("Z", "").strip()
    return s[:19] or None


def _days_between(start: Optional[str], end: Optional[str]) -> Optional[int]:
    if not start or not end:
        return None
    fmt = "%Y-%m-%d %H:%M:%S"
    for a, b in ((start, end),):
        try:
            d0 = datetime.strptime(a[:19], fmt)
            d1 = datetime.strptime(b[:19], fmt)
        except ValueError:
            return None
        delta = (d1 - d0).days
        return delta if delta >= 0 else None
    return None


def normalize_shipment(raw: Dict[str, Any]) -> Dict[str, Any]:
    """把一条 Track123 运单对象拍平成我们自己的形状。

    ★ 事件时间优先取 `eventTimeZeroUTC` —— 各段承运商的本地时间时区不一样,
      直接拿 `eventTime` 排序会把跨时区的节点排乱。展示仍用本地时间。
    """
    local = raw.get("localLogisticsInfo") or {}
    events: List[Dict[str, Any]] = []
    for ev in (raw.get("trackingDetails") or []):
        if not isinstance(ev, dict):
            continue
        events.append({
            "time": _pick_time(ev.get("eventTime")),
            "timeUtc": _pick_time(ev.get("eventTimeZeroUTC")),
            "timezone": (ev.get("timezone") or "").strip() or None,
            "location": (ev.get("address") or "").strip() or None,
            "detail": (ev.get("eventDetail") or "").strip() or None,
            "subStatus": (ev.get("transitSubStatus") or "").strip() or None,
        })
    events.sort(key=lambda e: e.get("timeUtc") or e.get("time") or "")

    delivered_at = _pick_time(raw.get("deliveredTime"))
    first_at = events[0].get("time") if events else None
    return {
        "trackingNo": str(raw.get("trackNo") or "").strip(),
        "carrierCode": (raw.get("courierCode") or "").strip() or None,
        "carrier": (local.get("courierNameCN") or local.get("courierNameEN") or "").strip() or None,
        "status": (raw.get("transitStatus") or "").strip() or None,
        "shipFrom": (raw.get("shipFrom") or "").strip() or None,
        "shipTo": (raw.get("shipTo") or "").strip() or None,
        "firstEventAt": first_at,
        "deliveredAt": delivered_at,
        
        
        "transitDays": _days_between(first_at, delivered_at),
        "events": events,
    }


def normalize_response(body: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """→ (归一化后的运单列表, 被拒绝的单号)。

    ★ rejected 必须带出来,不能吞:查不到和「没查」是两件事,
      分不清就没法判断该催货代还是该修我们自己的同步。
    """
    data = (body or {}).get("data") or {}
    accepted = (data.get("accepted") or {}).get("content") or []
    shipments = [normalize_shipment(r) for r in accepted if isinstance(r, dict)]
    rejected: List[str] = []
    for r in (data.get("rejected") or []):
        if isinstance(r, dict):
            no = str(r.get("trackNo") or r.get("number") or "").strip()
        else:
            no = str(r or "").strip()
        if no:
            rejected.append(no)
    return shipments, rejected




def _chunks(items: List[str], size: int) -> Iterable[List[str]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


def query(track_nos: List[str], *, timeout: int = 40,
          sleep_between: float = 1.0) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    key = api_key()
    if not key:
        raise Track123NotConfigured("未配置 TRACK123_API_KEY")

    import requests  

    wanted = [str(n).strip() for n in (track_nos or []) if str(n).strip()]
    shipments: List[Dict[str, Any]] = []
    rejected: List[str] = []
    errors: List[Dict[str, Any]] = []

    batches = list(_chunks(wanted, BATCH_SIZE))
    for idx, batch in enumerate(batches):
        try:
            res = requests.post(
                ENDPOINT,
                headers={
                    "Track123-Api-Secret": key,
                    "accept": "application/json",
                    "content-type": "application/json",
                },
                json={"trackNos": batch},
                timeout=timeout,
            )
            if res.status_code != 200:
                errors.append({"batch": idx, "status": res.status_code,
                               "body": res.text[:300]})
                continue
            body = res.json()
            if str(body.get("code") or "") not in ("00000", "0", ""):
                errors.append({"batch": idx, "code": body.get("code"),
                               "msg": str(body.get("msg"))[:200]})
                continue
            s, r = normalize_response(body)
            shipments.extend(s)
            rejected.extend(r)
        except Exception as exc:                                # noqa: BLE001
            errors.append({"batch": idx, "error": f"{type(exc).__name__}: {exc}"[:300]})
        if sleep_between and idx < len(batches) - 1:
            time.sleep(sleep_between)     

    
    seen = {s["trackingNo"] for s in shipments} | set(rejected)
    missing = [n for n in wanted if n not in seen]
    return {"shipments": shipments, "rejected": rejected,
            "missing": missing, "errors": errors, "requested": len(wanted)}




def upsert_cache(engine, shipments: List[Dict[str, Any]]) -> int:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import text

    if not shipments:
        return 0
    sql = text(f"""
        INSERT INTO {CACHE_TABLE}
            (tracking_no, carrier, carrier_code, status, ship_from, ship_to,
             first_event_at, delivered_at, transit_days, event_count, events_json, queried_at)
        VALUES
            (:tracking_no, :carrier, :carrier_code, :status, :ship_from, :ship_to,
             :first_event_at, :delivered_at, :transit_days, :event_count, :events_json, NOW())
        ON DUPLICATE KEY UPDATE
            carrier = VALUES(carrier), carrier_code = VALUES(carrier_code),
            status = VALUES(status), ship_from = VALUES(ship_from), ship_to = VALUES(ship_to),
            first_event_at = VALUES(first_event_at), delivered_at = VALUES(delivered_at),
            transit_days = VALUES(transit_days), event_count = VALUES(event_count),
            events_json = VALUES(events_json), queried_at = NOW()
    """)
    n = 0
    with engine.begin() as conn:
        for s in shipments:
            if not s.get("trackingNo"):
                continue
            conn.execute(sql, {
                "tracking_no": s["trackingNo"],
                "carrier": s.get("carrier"),
                "carrier_code": s.get("carrierCode"),
                "status": s.get("status"),
                "ship_from": s.get("shipFrom"),
                "ship_to": s.get("shipTo"),
                "first_event_at": s.get("firstEventAt"),
                "delivered_at": s.get("deliveredAt"),
                "transit_days": s.get("transitDays"),
                "event_count": len(s.get("events") or []),
                "events_json": json.dumps(s.get("events") or [], ensure_ascii=False),
            })
            n += 1
    return n


def load_cached(engine, tracking_nos: List[str]) -> Dict[str, Dict[str, Any]]:
    """读缓存,读不到就是读不到 —— 不现查(请求链路不打外网,别让页面卡在别人接口上)。"""
    from sqlalchemy import bindparam, text

    wanted = [str(n).strip() for n in (tracking_nos or []) if str(n).strip()]
    if not wanted:
        return {}
    sql = text(
        f"SELECT tracking_no, carrier, carrier_code, status, ship_from, ship_to, "
        f"first_event_at, delivered_at, transit_days, event_count, events_json, queried_at "
        f"FROM {CACHE_TABLE} WHERE tracking_no IN :nos"
    ).bindparams(bindparam("nos", expanding=True))
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with engine.connect() as conn:
            rows = conn.execute(sql, {"nos": wanted}).mappings().all()
    except Exception as exc:                                    # noqa: BLE001
        
        print(f"[logistics-track] 读缓存失败(表建了吗?): {exc}")
        return {}
    for r in rows:
        try:
            events = json.loads(r["events_json"]) if r["events_json"] else []
        except Exception:                                       # noqa: BLE001
            events = []
        out[str(r["tracking_no"])] = {
            "trackingNo": str(r["tracking_no"]),
            "carrier": r["carrier"], "carrierCode": r["carrier_code"],
            "status": r["status"], "shipFrom": r["ship_from"], "shipTo": r["ship_to"],
            "firstEventAt": str(r["first_event_at"]) if r["first_event_at"] else None,
            "deliveredAt": str(r["delivered_at"]) if r["delivered_at"] else None,
            "transitDays": r["transit_days"], "eventCount": r["event_count"],
            "events": events,
            "queriedAt": str(r["queried_at"]) if r["queried_at"] else None,
        }
    return out


def pending_tracking_nos(engine, *, limit: int = 2000, force: bool = False) -> List[str]:
    """See the collaboration README for environment and data scope."""
    from sqlalchemy import text

    cond = "" if force else f"""
        AND (c.tracking_no IS NULL
             OR (c.delivered_at IS NULL
                 AND c.queried_at < DATE_SUB(NOW(), INTERVAL {REFRESH_HOURS_IN_TRANSIT} HOUR)))
    """
    sql = text(f"""
        SELECT DISTINCT p.tracking_no
        FROM logistics_plan p
        LEFT JOIN {CACHE_TABLE} c ON c.tracking_no = p.tracking_no
        WHERE p.tracking_no IS NOT NULL AND TRIM(p.tracking_no) <> ''
          AND p.tracking_no NOT LIKE '%,%' AND p.tracking_no NOT LIKE '% %'
          {cond}
        ORDER BY p.id DESC
        LIMIT :limit
    """)
    with engine.connect() as conn:
        return [str(r[0]).strip() for r in conn.execute(sql, {"limit": int(limit)}).all() if r and r[0]]
