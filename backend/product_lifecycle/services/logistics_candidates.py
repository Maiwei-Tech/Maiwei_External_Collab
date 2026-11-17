
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from product_lifecycle.services import logistics_config as config
from product_lifecycle.services import logistics_geo as geo
from product_lifecycle.services import logistics_modes as modes


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None          


def _key(country: Any, carrier: Any, transport: Any) -> tuple:
    
    
    
    return (str(country or "").strip(), config.canonical_carrier(carrier), transport)


def _transport_of(row: Dict[str, Any]) -> Dict[str, Any]:
    """人工指定优先于按名字推 —— 名字推不出来时人可以在渠道管理页补。"""
    ov = (row.get("transport_override") or "").strip() or None
    if ov in modes.TRANSPORT_LABELS:
        return {"transport": ov, "transport_label": modes.TRANSPORT_LABELS[ov],
                "source": "manual", "ambiguous": False,
                "suspended": bool(row.get("suspended"))}
    got = modes.normalize(row.get("channel"), row.get("priority_mode"),
                          row.get("note"), row.get("remark"))
    
    if row.get("suspended"):
        got = dict(got, suspended=True)
    return got


def build(measured: List[Dict[str, Any]], quotes: List[Dict[str, Any]], *, history_first: bool = False
          ) -> List[Dict[str, Any]]:
    """合并两套数据。

    Args:
        measured: logistics_stats.channel_profiles() 的输出,每条含
                  carrier / channel / country / shipments / days_* / cost_per_kg
        quotes:   quote_store.list_quotes() 的输出
    """
    
    
    measured = [dict(m, country=geo.canon_country(m.get("country")))
                for m in (measured or [])]
    quotes = [dict(q, country=geo.canon_country(q.get("country")))
              for q in (quotes or [])]
    if history_first:
        return _build_history(measured, quotes)

    
    by_key: Dict[tuple, Dict[str, Any]] = {}
    for m in measured or []:
        t = modes.normalize(m.get("channel"))
        k = _key(m.get("country"), m.get("carrier"), t["transport"])
        cur = by_key.get(k)
        
        if not cur or int(m.get("shipments") or 0) > int(cur.get("shipments") or 0):
            by_key[k] = m

    out: List[Dict[str, Any]] = []
    used_keys = set()

    for qrow in quotes or []:
        t = _transport_of(qrow)
        k = _key(qrow.get("country"), qrow.get("carrier"), t["transport"])
        m = by_key.get(k)
        if m:
            used_keys.add(k)
        cand = {
            "country": qrow.get("country"),
            
            
            
            
            
            "carrier": config.canonical_carrier(qrow.get("carrier")),
            "channel": qrow.get("channel"),
            "quote_id": qrow.get("id"),
            "transport": t["transport"],
            "transport_label": t["transport_label"],
            "transport_source": t["source"],
            "suspended": t["suspended"],
            
            "quote_text": qrow.get("quote") or qrow.get("effective_quote") or "",
            "quote_is_image": bool(qrow.get("quote_is_image")),
            "quote_date": qrow.get("quote_date"),
            "aging_text": qrow.get("aging_text"),
            "note": qrow.get("note"),
            "tiers": qrow.get("tiers") or qrow.get("tiers_json") or [],
            
            "shipments": int((m or {}).get("shipments") or 0),
            "days_p50": (m or {}).get("days_p50"),
            "days_p90": (m or {}).get("days_p90"),
            "days_mean": (m or {}).get("days_mean"),
            "days_sd": (m or {}).get("days_sd"),
            "cost_per_kg": _num((m or {}).get("cost_per_kg")),
            "sign_coverage": (m or {}).get("sign_coverage"),
            
            
            
            
            
            "days_samples": (m or {}).get("days_samples"),
            "measured_channel": (m or {}).get("channel"),
        }
        
        if cand["cost_per_kg"] is None:
            prices = [_num(x.get("price")) for x in (cand["tiers"] or [])]
            prices = [p for p in prices if p is not None]
            if prices:
                cand["cost_per_kg"] = min(prices)
                cand["cost_from_quote"] = True
        out.append(cand)

    
    from collections import Counter
    hit = Counter(_key(c["country"], c["carrier"], c["transport"])
                  for c in out if c["shipments"])
    for c in out:
        k = _key(c["country"], c["carrier"], c["transport"])
        if c["shipments"] and hit[k] > 1:
            c["measured_shared"] = True
            c["measured_shared_with"] = hit[k]

    
    for k, m in by_key.items():
        if k in used_keys:
            continue
        t = modes.normalize(m.get("channel"))
        out.append({
            "country": m.get("country"),
            "carrier": m.get("carrier"),
            "channel": m.get("channel"),
            "quote_id": None,
            "transport": t["transport"],
            "transport_label": t["transport_label"],
            "transport_source": t["source"],
            "suspended": False,
            "quote_text": "", "quote_is_image": False, "quote_date": None,
            "aging_text": None, "note": None, "tiers": [],
            "shipments": int(m.get("shipments") or 0),
            "days_p50": m.get("days_p50"), "days_p90": m.get("days_p90"),
            "days_mean": m.get("days_mean"), "days_sd": m.get("days_sd"),
            "cost_per_kg": _num(m.get("cost_per_kg")),
            "sign_coverage": m.get("sign_coverage"),
            "days_samples": m.get("days_samples"),
            "measured_channel": m.get("channel"),
            "quote_missing": True,        
        })
    return out


def _build_history(measured: List[Dict[str, Any]], quotes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep each actual channel, without attributing its volume to multiple quotes."""
    by_lane: Dict[tuple, list] = {}
    for q in quotes:
        t = _transport_of(q)
        by_lane.setdefault(_key(q.get("country"), q.get("carrier"), t["transport"]), []).append(q)
    out, exact_keys = [], set()
    for m in measured:
        t = modes.normalize(m.get("channel"))
        lane = by_lane.get(_key(m.get("country"), m.get("carrier"), t["transport"]), [])
        exact = [q for q in lane if str(q.get("channel") or "").strip()
                 == str(m.get("channel") or "").strip()]
        
        row = build([m], exact if len(exact) == 1 else [])[0]
        row["carrier"] = config.canonical_carrier(m.get("carrier"))
        row["merged_from"] = m.get("merged_from") or {}
        row["suspended"] = bool(t["suspended"] or m.get("suspended") or row["suspended"])
        if len(exact) == 1:
            exact_keys.add(cand_key(row))
        else:
            
            row["suspended"] = row["suspended"] or bool(lane and all(
                _transport_of(q)["suspended"] for q in lane))
            row["history_note"] = (
                "推荐名称来自实际发货记录,未与现行报价渠道一一匹配;下单前请确认渠道及是否仍可发货")
        out.append(row)
    
    out.extend(q for q in build([], quotes) if cand_key(q) not in exact_keys)
    return out


def cand_key(c: Dict[str, Any]) -> str:
    """See the collaboration README for environment and data scope."""
    return "|".join(str(c.get(k) or "").strip()
                    for k in ("country", "carrier", "channel", "transport"))


def countries_of(cands: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """国家清单,**按候选数倒序**(你要的「按国家排序」)。

    顺带给出每个国家真有哪些运输方式 —— 澳洲没有陆运和铁路是地理决定的,
    四个按钮都点亮、点进去空结果,是在让运营替我们试错。
    """
    from collections import defaultdict
    g = defaultdict(list)
    for c in cands or []:
        if c.get("country"):
            g[c["country"]].append(c)
    out = []
    for country, rows in g.items():
        live = [r for r in rows if not r.get("suspended")]
        out.append({
            "country": country,
            "channels": len(rows),
            "measured": sum(1 for r in live if r.get("shipments")),
            "transports": modes.available_transports(live),
        })
    out.sort(key=lambda r: (-r["measured"], -r["channels"], r["country"]))
    return out
