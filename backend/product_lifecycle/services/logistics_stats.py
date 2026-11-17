
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
import statistics as _st
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from product_lifecycle.services import logistics_config as config
from product_lifecycle.services import logistics_evidence as evidence

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def num(v: Any) -> Optional[float]:
    """从「42.5元」「12 kg」「-」这类脏值里抠出数字;抠不到返回 None(不是 0)。"""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = _NUM_RE.search(str(v).replace(",", ""))
    return float(m.group()) if m else None


def parse_ship_date(v: Any, year: int = None) -> Optional[date]:
    """ship_date 是「8月10日」这种没有年份的写法。"""
    s = str(v or "").strip()
    if not s:
        return None
    year = year or config.DATA_YEAR
    m = re.match(r"(\d{1,2})\s*月\s*(\d{1,2})", s)
    if m:
        try:
            return date(year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    return parse_sign_date(s)


def parse_sign_date(v: Any) -> Optional[date]:
    """See the collaboration README for environment and data scope."""
    s = str(v or "").strip()
    if not s:
        return None
    for fmt in ("%Y/%m/%d", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    m = re.match(r"(\d{1,2})\s*月\s*(\d{1,2})", s)
    if m:
        try:
            return date(config.DATA_YEAR, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    return None


def _pct(vals: List[float], p: float) -> Optional[float]:
    if not vals:
        return None
    xs = sorted(vals)
    i = min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))
    return xs[i]


def load_rows(engine) -> List[Dict[str, Any]]:
    from sqlalchemy import text
    with engine.connect() as c:
        raw = [dict(r) for r in c.execute(text("""
            SELECT id, ship_date, carrier, channel, shop, group_name, shipment_no,
                   box_count, total_qty, avg_freight, tracking_no, aging,
                   actual_freight, billed_weight, unit_price, extra_fee, duty_share,
                   actual_weight, volume_weight, sign_date, remark, month
              FROM logistics_plan
        """)).mappings()]
    out = []
    for r in raw:
        sd = parse_ship_date(r["ship_date"])
        gd = parse_sign_date(r["sign_date"])
        aging = num(r["aging"])
        
        
        calc = (gd - sd).days if (sd and gd) else None
        days = calc if (calc is not None and 0 < calc < 200) else (
            aging if (aging and 0 < aging < 200) else None)
        out.append({
            "id": r["id"],
            
            
            
            
            
            "carrier": config.canonical_carrier(r["carrier"]) or "未填",
            "carrier_raw": (r["carrier"] or "未填").strip(),
            "channel": (r["channel"] or "未填").strip(),
            "shop": (r["shop"] or "").strip(),
            "group": (r["group_name"] or "").strip(),
            "shipment_no": (r["shipment_no"] or "").strip(),
            "tracking_no": (r["tracking_no"] or "").strip(),
            "ship_date": sd.isoformat() if sd else None,
            "sign_date": gd.isoformat() if gd else None,
            "days": days,
            "days_source": "签收日-发货日" if calc == days and calc is not None else (
                "货代填报 aging" if days is not None else None),
            "boxes": num(r["box_count"]),
            "qty": num(r["total_qty"]),
            "freight": num(r["actual_freight"]),
            "billed_weight": num(r["billed_weight"]),
            "unit_price": num(r["unit_price"]),
            "extra_fee": num(r["extra_fee"]),
            "duty": num(r["duty_share"]),
            "actual_weight": num(r["actual_weight"]),
            "volume_weight": num(r["volume_weight"]),
            "month": (r["month"] or "").strip(),
            "remark": (r["remark"] or "").strip(),
        })
    return out


def channel_profiles(rows: List[Dict[str, Any]], months: int = 8) -> List[Dict[str, Any]]:
    """按(物流商 × 渠道)聚合。months 只用于展示口径说明,数据本身就是今年至今。"""
    g: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in rows:
        g.setdefault((r["carrier"], r["channel"]), []).append(r)

    profiles = []
    for (carrier, channel), rs in g.items():
        
        merged_from: Dict[str, int] = {}
        for _r in rs:
            _raw = _r.get("carrier_raw")
            if _raw and _raw != carrier:
                merged_from[_raw] = merged_from.get(_raw, 0) + 1
        days = [r["days"] for r in rs if r["days"]]
        prices = [r["unit_price"] for r in rs if r["unit_price"] and 0 < r["unit_price"] < 1000]
        freights = [r["freight"] for r in rs if r["freight"]]
        weights = [r["billed_weight"] for r in rs if r["billed_weight"]]
        signed = sum(1 for r in rs if r["sign_date"])
        
        ratios = [r["volume_weight"] / r["actual_weight"] for r in rs
                  if r["actual_weight"] and r["volume_weight"] and r["actual_weight"] > 0]

        p50 = _pct(days, 0.5)
        p90 = _pct(days, 0.9)
        sd = _st.pstdev(days) if len(days) > 1 else 0.0
        mean = _st.mean(days) if days else None
        
        
        on_time = None
        if days and p50:
            line = p50 + 3
            on_time = round(sum(1 for d in days if d <= line) / len(days) * 100, 1)

        profiles.append({
            "carrier": carrier,
            "channel": channel,
            "key": f"{carrier}|{channel}",
            
            "merged_from": merged_from,
            "shipments": len(rs),
            "signed": signed,
            "sign_coverage": round(signed / len(rs) * 100, 1) if rs else 0.0,
            "days_samples": len(days),
            "days_mean": round(mean, 1) if mean is not None else None,
            "days_p50": p50,
            "days_p90": p90,
            "days_max": max(days) if days else None,
            "days_min": min(days) if days else None,
            "days_sd": round(sd, 1),
            "on_time_rate": on_time,
            "promised_days": None,          
            "unit_price_mean": round(_st.mean(prices), 2) if prices else None,
            "unit_price_p50": _pct(prices, 0.5),
            "freight_total": round(sum(freights), 2) if freights else None,
            "weight_total": round(sum(weights), 1) if weights else None,
            "cost_per_kg": (round(sum(freights) / sum(weights), 2)
                            if freights and weights and sum(weights) > 0 else None),
            "vol_ratio_p50": round(_pct(ratios, 0.5), 2) if ratios else None,
            "lost_rate": None,              
            "damage_rate": None,            
            "months": sorted({r["month"] for r in rs if r["month"]},
                             key=lambda m: num(m) or 0),
        })
    profiles.sort(key=lambda p: -p["shipments"])
    
    
    
    for _p in profiles:
        _p["evidence_flags"] = evidence.evidence_flags(_p)
        _p["sigma_shaky"] = evidence.sigma_is_shaky(_p)
    return profiles


def _norm(vals: List[Optional[float]], lower_is_better: bool) -> List[Optional[float]]:
    """归一化到 0-100。全空或全相同 → 全给 None(不给分),不硬凑一个 50 出来。"""
    got = [v for v in vals if v is not None]
    if not got or max(got) == min(got):
        return [None] * len(vals)
    lo, hi = min(got), max(got)
    out = []
    for v in vals:
        if v is None:
            out.append(None)
        else:
            x = (v - lo) / (hi - lo)
            out.append(round((1 - x if lower_is_better else x) * 100, 1))
    return out


def score_profiles(profiles: List[Dict[str, Any]], scene: str = "balanced") -> List[Dict[str, Any]]:
    """三维打分 + 场景加权。

    ★ 只在**样本量够**的组合之间比较(MIN_SAMPLE_FOR_RANK)。
      1 票的渠道拿第一是噪声不是结论 —— 这类只展示,不进排名。
    ★ 稳定性目前用「时效波动 σ」代理。真正该用的是丢货率,但库里没有这个字段;
      拿到货代的丢损统计后,stability 要换成 丢货率 为主、σ 为辅。
    """
    w = config.SCENE_WEIGHTS.get(scene, config.SCENE_WEIGHTS["balanced"])
    rank_pool = [p for p in profiles if p["days_samples"] >= config.MIN_SAMPLE_FOR_RANK]

    cost = _norm([p["cost_per_kg"] or p["unit_price_mean"] for p in rank_pool], True)
    speed = _norm([p["days_p50"] for p in rank_pool], True)
    stab = _norm([p["days_sd"] for p in rank_pool], True)

    for p in profiles:
        p["score_cost"] = p["score_speed"] = p["score_stability"] = p["score"] = None
        p["rankable"] = False
        p["confidence"] = "无"
        p["confidence_note"] = "样本不足,不参与排名"
        p["rank_reason"] = f"样本 {p['days_samples']} 票 < {config.MIN_SAMPLE_FOR_RANK},只展示不排名"

    for i, p in enumerate(rank_pool):
        p["rankable"] = True
        p["rank_reason"] = ""
        
        
        
        n = p["days_samples"]
        p["confidence"] = "高" if n >= 50 else ("中" if n >= 20 else "低")
        p["confidence_note"] = ("" if n >= 20 else
                                f"仅 {n} 票,足够上榜但不足以下结论,建议先小批量试跑再放量")
        p["score_cost"], p["score_speed"], p["score_stability"] = cost[i], speed[i], stab[i]
        parts = [(cost[i], w["cost"]), (speed[i], w["speed"]), (stab[i], w["stability"])]
        got = [(v, ww) for v, ww in parts if v is not None]
        if got:
            tw = sum(ww for _, ww in got)
            p["score"] = round(sum(v * ww for v, ww in got) / tw, 1)

    ranked = sorted([p for p in profiles if p["score"] is not None],
                    key=lambda p: -p["score"])
    for i, p in enumerate(ranked, 1):
        p["rank"] = i
    return profiles


def monthly_trend(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """月度趋势:每月每个物流商的票数/均时效/均单价 —— 用来看旺季延误。"""
    g: Dict[tuple, List[Dict[str, Any]]] = {}
    for r in rows:
        if not r["ship_date"]:
            continue
        ym = r["ship_date"][:7]
        g.setdefault((ym, r["carrier"]), []).append(r)
    out = []
    for (ym, carrier), rs in sorted(g.items()):
        days = [r["days"] for r in rs if r["days"]]
        prices = [r["unit_price"] for r in rs if r["unit_price"]]
        out.append({
            "month": ym, "carrier": carrier, "shipments": len(rs),
            "days_mean": round(_st.mean(days), 1) if days else None,
            "days_p90": _pct(days, 0.9),
            "unit_price_mean": round(_st.mean(prices), 2) if prices else None,
        })
    return out


def overview(rows: List[Dict[str, Any]], profiles: List[Dict[str, Any]]) -> Dict[str, Any]:
    days = [r["days"] for r in rows if r["days"]]
    freights = [r["freight"] for r in rows if r["freight"]]
    signed = sum(1 for r in rows if r["sign_date"])
    dates = sorted(r["ship_date"] for r in rows if r["ship_date"])
    return {
        "shipments": len(rows),
        "carriers": len({r["carrier"] for r in rows}),
        "channels": len(profiles),
        "date_from": dates[0] if dates else None,
        "date_to": dates[-1] if dates else None,
        "sign_coverage": round(signed / len(rows) * 100, 1) if rows else 0,
        "days_mean": round(_st.mean(days), 1) if days else None,
        "days_p90": _pct(days, 0.9),
        "freight_total": round(sum(freights), 2) if freights else None,
        
        "missing_dimensions": [
            {"name": "丢货率", "reason": "logistics_plan 无对应字段",
             "need": "货代提供近 6 个月丢件数 / 总发件数"},
            {"name": "破损率", "reason": "logistics_plan 无对应字段",
             "need": "货代提供近 6 个月破损件数 + 定责结果"},
            {"name": "承诺时效", "reason": "库内只有实际签收,没有货代承诺值",
             "need": "各渠道官方承诺时效(自然日/工作日要写明)"},
            {"name": "赔付 SLA", "reason": "无字段",
             "need": "赔付上限、免赔条件、赔付周期、举证清单"},
        ],
    }


def rank_by_country(profiles: List[Dict[str, Any]],
                    scene: str = "balanced") -> List[Dict[str, Any]]:
    """按目的国分组,**组内重新归一化**打分并排名。调用前 profiles 必须已带 country
    (router 里由 geo.parse_channel 填)。返回 [{country, ...统计, channels:[...]}]。

    ★ 为什么要重新归一化,而不是拿全局综合分在组内排个序:
      `score_profiles` 的 _norm 是**全库 min-max**。全库成本跨度是 15.52(英国铁路)
      到 60.43(加拿大空运),而英国空运那几条挤在 37~46 —— 全局归一化之后它们的
      成本分彼此差不到几分,成本这一维在英国内部**几乎不参与区分**,排名实际上被
      时效和稳定性主导。可运营在英国要选的就是这几条里最划算的那条,
      成本差正是他要看的东西。所以「在英国内部谁第一」必须在英国内部归一化。
      这会**改变名次**,不只是改变分数 —— 两张榜给出不同答案是正常的,不是 bug:
      全局分回答「全公司范围内哪条渠道综合最好」,国家分回答「要发这个国家该选哪条」。

    ★ 组内只有 1 条可排名渠道时,_norm 全给 None(max==min),这里也**不硬凑分数**:
      名次给 1,但标 `alone=True` —— 「唯一选项」和「比过一圈拿了第一」不是一回事,
      澳洲只有 3 条渠道、加拿大 2 条,不标出来会读成「澳洲空派是冠军」。

    ★ 样本不够的(days_samples < MIN_SAMPLE_FOR_RANK)照旧只展示不排名,
      跟全局口径保持一致 —— 两处判据不能各写一套。
    """
    w = config.SCENE_WEIGHTS.get(scene, config.SCENE_WEIGHTS["balanced"])
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for p in profiles:
        groups.setdefault(p.get("country") or "未识别", []).append(p)

    out = []
    for country, ps in groups.items():
        for p in ps:                       
            p["country_rank"] = None
            p["country_score"] = None
            p["country_alone"] = False
        pool = [p for p in ps if p.get("days_samples", 0) >= config.MIN_SAMPLE_FOR_RANK]

        cost = _norm([p["cost_per_kg"] or p["unit_price_mean"] for p in pool], True)
        speed = _norm([p["days_p50"] for p in pool], True)
        stab = _norm([p["days_sd"] for p in pool], True)
        for i, p in enumerate(pool):
            parts = [(cost[i], w["cost"]), (speed[i], w["speed"]), (stab[i], w["stability"])]
            got = [(v, ww) for v, ww in parts if v is not None]
            if got:
                tw = sum(ww for _, ww in got)
                p["country_score"] = round(sum(v * ww for v, ww in got) / tw, 1)
            p["country_score_cost"] = cost[i]
            p["country_score_speed"] = speed[i]
            p["country_score_stability"] = stab[i]

        
        scored = [p for p in pool if p["country_score"] is not None]
        if scored:
            for i, p in enumerate(sorted(scored, key=lambda x: -x["country_score"]), 1):
                p["country_rank"] = i
        elif pool:
            for i, p in enumerate(sorted(pool, key=lambda x: -(x.get("shipments") or 0)), 1):
                p["country_rank"] = i
                p["country_alone"] = True

        ordered = sorted(ps, key=lambda p: (p["country_rank"] is None,
                                            p["country_rank"] or 0,
                                            -(p.get("shipments") or 0)))
        measured_total = sum(p.get("shipments") or 0 for p in ps)
        out.append({
            "country": country,
            "channels": ordered,
            "channel_count": len(ps),
            "rankable_count": len(pool),
            "shipments": measured_total,
            
            "alone": bool(pool) and not scored,
            "top": ordered[0] if ordered and ordered[0].get("country_rank") == 1 else None,
        })
    
    out.sort(key=lambda g: (-g["shipments"], -g["channel_count"], g["country"]))
    return out
