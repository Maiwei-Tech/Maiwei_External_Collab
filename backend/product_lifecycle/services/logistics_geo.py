
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional


ORIGINS = {
    "深圳": (114.06, 22.54),
    "东莞": (113.75, 23.02),
    "上海": (121.47, 31.23),
    "义乌": (120.07, 29.31),
}
DEFAULT_ORIGIN = "深圳"


DESTINATIONS = {
    "英国": ("英国 · 伦敦", 0.13, 51.51),
    "德国": ("德国 · 法兰克福", 8.68, 50.11),
    "澳洲": ("澳洲 · 悉尼", 151.21, -33.87),
    "澳大利亚": ("澳洲 · 悉尼", 151.21, -33.87),
    "加拿大": ("加拿大 · 多伦多", -79.38, 43.65),
    "美国": ("美国 · 洛杉矶", -118.24, 34.05),
    "罗马尼亚": ("罗马尼亚 · 布加勒斯特", 26.10, 44.44),
    "法国": ("法国 · 巴黎", 2.35, 48.86),
    "西班牙": ("西班牙 · 马德里", -3.70, 40.42),
    "意大利": ("意大利 · 米兰", 9.19, 45.46),
    "波兰": ("波兰 · 华沙", 21.01, 52.23),
    "日本": ("日本 · 东京", 139.69, 35.69),
}















_COUNTRY_ALIAS = {"澳大利亚": "澳洲"}


def canon_country(name: Any) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    s = str(name or "").strip()
    if not s:
        return None
    return _COUNTRY_ALIAS.get(s, s)



MODES = {
    "空派": ("空运派送", [0.08, 0.10, 0.22, 0.06, 0.24, 0.30]),
    "空运": ("空运", [0.08, 0.10, 0.24, 0.06, 0.22, 0.30]),
    "海派": ("海运派送", [0.05, 0.06, 0.62, 0.05, 0.10, 0.12]),
    "海运": ("海运", [0.05, 0.06, 0.64, 0.05, 0.10, 0.10]),
    "卡航": ("卡车航班", [0.06, 0.08, 0.52, 0.04, 0.12, 0.18]),
    "铁路": ("中欧班列", [0.05, 0.07, 0.60, 0.04, 0.10, 0.14]),
}
DEFAULT_MODE = "空派"

STAGE_NAMES = ["揽收入仓", "出口报关", "干线运输", "抵达口岸", "目的国清关", "末端派送"]


def parse_channel(channel: str) -> Dict[str, Any]:
    """从渠道名里拆出目的国和运输方式,例:「英国空派」「德国卡航」「澳洲海运」。"""
    s = str(channel or "")
    country = None
    for k in sorted(DESTINATIONS, key=len, reverse=True):
        if k in s:
            country = _COUNTRY_ALIAS.get(k, k)   
            break
    mode = None
    for k in MODES:
        if k in s:
            mode = k
            break
    return {"country": country, "mode": mode or DEFAULT_MODE,
            "mode_label": MODES.get(mode or DEFAULT_MODE)[0]}


def great_circle(lon1, lat1, lon2, lat2, n: int = 64) -> List[List[float]]:
    """球面大圆插值 —— 「飞机图」那种弧线要按大圆走,直线连会明显不对
    (深圳→伦敦的真实航路是往北绕的,不是地图上的直线)。"""
    import math
    φ1, λ1, φ2, λ2 = map(math.radians, (lat1, lon1, lat2, lon2))
    d = 2 * math.asin(math.sqrt(
        math.sin((φ2 - φ1) / 2) ** 2 +
        math.cos(φ1) * math.cos(φ2) * math.sin((λ2 - λ1) / 2) ** 2))
    if d == 0:
        return [[lon1, lat1], [lon2, lat2]]
    pts = []
    for i in range(n + 1):
        f = i / n
        a = math.sin((1 - f) * d) / math.sin(d)
        b = math.sin(f * d) / math.sin(d)
        x = a * math.cos(φ1) * math.cos(λ1) + b * math.cos(φ2) * math.cos(λ2)
        y = a * math.cos(φ1) * math.sin(λ1) + b * math.cos(φ2) * math.sin(λ2)
        z = a * math.sin(φ1) + b * math.sin(φ2)
        pts.append([math.degrees(math.atan2(y, x)),
                    math.degrees(math.atan2(z, math.sqrt(x * x + y * y)))])
    return pts


def build_route(row: Dict[str, Any], origin: str = DEFAULT_ORIGIN) -> Optional[Dict[str, Any]]:
    """一票货 → 一条可画的航线 + 节点时间轴。目的国认不出来就返回 None(不瞎猜)。"""
    info = parse_channel(row.get("channel"))
    if not info["country"]:
        return None
    dst_name, dlon, dlat = DESTINATIONS[info["country"]]
    olon, olat = ORIGINS.get(origin, ORIGINS[DEFAULT_ORIGIN])

    ship = row.get("ship_date")
    sign = row.get("sign_date")
    days = row.get("days")

    nodes: List[Dict[str, Any]] = []
    if ship:
        d0 = date.fromisoformat(ship)
        nodes.append({"name": "发货出仓", "date": ship, "measured": True,
                      "lon": olon, "lat": olat, "note": f"{origin}仓"})
        if days:
            ratios = MODES.get(info["mode"], MODES[DEFAULT_MODE])[1]
            path = great_circle(olon, olat, dlon, dlat, 64)
            acc = 0.0
            for i, (nm, rt) in enumerate(zip(STAGE_NAMES, ratios)):
                acc += rt
                pi = min(len(path) - 1, int(acc * (len(path) - 1)))
                nodes.append({
                    "name": nm,
                    "date": (d0 + timedelta(days=round(days * acc))).isoformat(),
                    "measured": False,          
                    "lon": path[pi][0], "lat": path[pi][1],
                    "note": "按运输方式的阶段占比推算",
                })
    if sign:
        nodes.append({"name": "签收", "date": sign, "measured": True,
                      "lon": dlon, "lat": dlat, "note": dst_name})

    return {
        "id": row.get("id"),
        "carrier": row.get("carrier"),
        "channel": row.get("channel"),
        "mode": info["mode"], "mode_label": info["mode_label"],
        "country": info["country"],
        "origin": {"name": f"中国 · {origin}", "lon": olon, "lat": olat},
        "destination": {"name": dst_name, "lon": dlon, "lat": dlat},
        "path": great_circle(olon, olat, dlon, dlat, 64),
        "nodes": nodes,
        "ship_date": ship, "sign_date": sign, "days": days,
        "tracking_no": row.get("tracking_no"),
        "shipment_no": row.get("shipment_no"),
        "shop": row.get("shop"),
        "freight": row.get("freight"),
        "billed_weight": row.get("billed_weight"),
        "status": "已签收" if sign else ("在途" if ship else "未知"),
    }


def lane_summary(routes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把同一条(物流商 × 目的国 × 方式)的票聚成一条「航线」,地图上按粗细/颜色画。"""
    import statistics as st
    g: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in routes:
        g.setdefault((r["carrier"], r["country"], r["mode"]), []).append(r)
    out = []
    for (carrier, country, mode), rs in g.items():
        days = [r["days"] for r in rs if r["days"]]
        out.append({
            "carrier": carrier, "country": country, "mode": mode,
            "mode_label": MODES.get(mode, MODES[DEFAULT_MODE])[0],
            "shipments": len(rs),
            "days_mean": round(st.mean(days), 1) if days else None,
            "days_sd": round(st.pstdev(days), 1) if len(days) > 1 else 0.0,
            "origin": rs[0]["origin"], "destination": rs[0]["destination"],
            "path": rs[0]["path"],
        })
    out.sort(key=lambda x: -x["shipments"])
    return out


def fetch_scan_events(tracking_no: str, engine=None) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    no = str(tracking_no or "").strip()
    if not no or engine is None:
        return []
    from product_lifecycle.services import logistics_tracking as tk
    hit = tk.load_cached(engine, [no]).get(no)
    return (hit or {}).get("events") or []
