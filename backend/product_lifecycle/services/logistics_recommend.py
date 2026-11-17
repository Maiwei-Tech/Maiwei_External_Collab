
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from product_lifecycle.services import logistics_config as config
from product_lifecycle.services import logistics_evidence as evidence
from product_lifecycle.services import logistics_modes as modes




PREFERENCES: Dict[str, Dict[str, Any]] = {
    "most_used": {
        "label": "历史发货最多",
        "weights": {"cost": 0.34, "speed": 0.33, "stability": 0.33},
        "why": "默认按目的国和运输方式选实际发货票数最多的渠道;综合分仅供参考",
    },
    "value": {
        "label": "高性价比",
        "weights": {"cost": 0.55, "speed": 0.25, "stability": 0.20},
        "why": "成本主导:同等能用的前提下选最便宜的",
    },
    "fast": {
        "label": "快渠道",
        "weights": {"cost": 0.20, "speed": 0.55, "stability": 0.25},
        "why": "时效主导:要快,但不至于为快牺牲全部成本",
    },
    "stable": {
        "label": "稳定专线",
        "weights": {"cost": 0.20, "speed": 0.25, "stability": 0.55},
        "why": "稳定主导:波动小、按时到,适合高货值和有档期的货",
    },
    "urgent": {
        "label": "急补专线",
        "weights": {"cost": 0.15, "speed": 0.60, "stability": 0.25},
        
        
        
        
        
        "why": "时效主导 + 波动硬门槛:急补赌不起尾部,宁可慢一点也要准",
        "cv_gate": 0.45,   
    },
}
PREFERENCE_ORDER = ["most_used", "value", "fast", "stable", "urgent"]

_DIMS = ("cost", "speed", "stability")


def _norm(values: List[Optional[float]], higher_is_better: bool) -> List[Optional[float]]:
    """归一到 0~1。**None 保持 None** —— 缺失不是 0,见文件头。

    全体相等时给 0.5 而不是 0 或 1:此时这一维**区分不出好坏**,
    给极值会让它凭空主导排序。
    """
    got = [v for v in values if v is not None]
    if not got:
        return [None] * len(values)
    lo, hi = min(got), max(got)
    if hi - lo < 1e-9:
        return [None if v is None else 0.5 for v in values]
    out = []
    for v in values:
        if v is None:
            out.append(None)
            continue
        x = (v - lo) / (hi - lo)
        out.append(x if higher_is_better else 1 - x)
    return out


def _passes_gate(cand: Dict[str, Any], pref: Dict[str, Any]) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    gate = pref.get("cv_gate")
    if not gate:
        return None
    
    
    
    
    
    
    sd = cand.get("days_sd_raw", cand.get("days_sd"))
    p50 = cand.get("days_p50")
    if sd is None or not p50:
        return None                      
    cv = sd / p50
    if cv > gate:
        return "波动过大(σ/中位=%.2f > %.2f)——急补赌不起尾部" % (cv, gate)
    return None


def _score(cands: List[Dict[str, Any]], pref: Dict[str, Any]) -> None:
    """就地给每个候选打分。缺失维度**不计入分母**(权重重新归一化)。"""
    cost = _norm([c.get("cost_per_kg") for c in cands], higher_is_better=False)
    speed = _norm([c.get("days_p50") for c in cands], higher_is_better=False)
    
    stab = _norm([c.get("days_sd") for c in cands], higher_is_better=False)
    w = pref["weights"]
    for i, c in enumerate(cands):
        parts = {"cost": cost[i], "speed": speed[i], "stability": stab[i]}
        c["dim_scores"] = parts
        used = {k: v for k, v in parts.items() if v is not None}
        missing = [k for k, v in parts.items() if v is None]
        c["missing_dims"] = missing
        
        
        
        
        
        
        
        n = int(c.get("shipments") or 0)
        c["confidence"] = "无" if not n else ("高" if n >= 50 else ("中" if n >= 20 else "低"))
        
        
        
        
        
        
        
        
        
        nd = c.get("days_samples")
        nd_i = int(nd) if nd is not None else None
        if c.get("tier") == "thin":
            if not n:
                c["confidence_note"] = "没有我们自己的发货数据"
            elif nd_i is not None and nd_i == 0:
                c["confidence_note"] = (
                    "发过 %d 票,但**一票都算不出签收天数** —— 时效和波动没有依据,"
                    "不参与排名,仅供知道有这条路" % n)
            elif nd_i is not None:
                c["confidence_note"] = (
                    "%d 票里只有 %d 票算得出签收天数,不足 %d,不参与排名,"
                    "仅供知道有这条路;放量前先小批量试跑"
                    % (n, nd_i, config.MIN_SAMPLE_FOR_RANK))
            else:
                c["confidence_note"] = (
                    "仅 %d 票,不足 %d 票,不参与排名,仅供知道有这条路;放量前先小批量试跑"
                    % (n, config.MIN_SAMPLE_FOR_RANK))
        elif n >= 20:
            c["confidence_note"] = ""
        elif not n:
            c["confidence_note"] = "没有我们自己的发货数据"
        else:
            c["confidence_note"] = (
                "仅 %d 票,够上榜但不足以下结论,建议先小批量试跑再放量" % n)
        if not used:
            c["score"] = None
            c["score_basis"] = "三维全缺,无法打分"
            continue
        tot_w = sum(w[k] for k in used) or 1.0
        c["score"] = round(sum(used[k] * w[k] for k in used) / tot_w * 100, 1)
        
        
        
        
        c["weight_coverage"] = round(tot_w, 3)
        c["score_basis"] = (
            "按 %s 加权" % "、".join("%s%.0f%%" % (k, w[k] / tot_w * 100) for k in used)
            + ("(%s 无数据,已从分母剔除,本分只覆盖 %.0f%% 权重)"
               % ("、".join(missing), tot_w * 100) if missing else "")
        )
























RECO_MODE_SCORE = "score"
RECO_MODE_MOST_USED = "most_used"
RECO_MODE = os.environ.get("LGI_RECO_MODE", RECO_MODE_SCORE).strip().lower()

SIGMA_PRIOR_K = 20

SIGMA_PRIOR_MIN_SAMPLES = 20


def sigma_priors(candidates: List[Dict[str, Any]]) -> Dict[str, float]:
    """See the collaboration README for environment and data scope."""
    import statistics as _st
    by: Dict[str, List[float]] = {}
    for c in candidates or []:
        n, sd = c.get("days_samples"), c.get("days_sd")
        if n and int(n) >= SIGMA_PRIOR_MIN_SAMPLES and sd is not None:
            by.setdefault(c.get("transport"), []).append(float(sd))
    out = {k: round(_st.median(v), 3) for k, v in by.items()}
    allv = [x for v in by.values() for x in v]
    out["_global"] = round(_st.median(allv), 3) if allv else 5.0
    return out


def shrunk_sigma(c: Dict[str, Any], priors: Dict[str, float]) -> Optional[float]:
    """See the collaboration README for environment and data scope."""
    sd = c.get("days_sd")
    if sd is None:
        return None
    nd = c.get("days_samples")
    if nd is None:
        
        return float(sd)
    p = priors.get(c.get("transport"), priors.get("_global", 5.0))
    n = int(nd)
    if not n:
        return round(float(p), 3)
    return round((n * float(sd) + SIGMA_PRIOR_K * float(p)) / (n + SIGMA_PRIOR_K), 3)


def _tier_of(c: Dict[str, Any]) -> str:
    """See the collaboration README for environment and data scope."""
    n_ship = int(c.get("shipments") or 0)
    nd = c.get("days_samples")
    
    
    
    
    
    n = int(nd) if nd is not None else n_ship
    if n >= config.MIN_SAMPLE_FOR_RANK:
        return "measured"
    if n_ship > 0:
        return "thin"
    return "quoted"


TIER_META = {
    "measured": {"label": "实测可信", "icon": "🟢",
                 "note": "有我们自己的发货数据且样本达标,天数和运费都是实测"},
    "quoted": {"label": "仅报价", "icon": "🟡",
               "note": "只有货代报价和承诺时效,我们没发过货 —— 承诺时效通常比实测乐观"},
    "thin": {"label": "样本不足", "icon": "⚪️",
             "note": "发过但不到 %d 票,排名不作数,仅供知道有这条路" % config.MIN_SAMPLE_FOR_RANK},
}


def bigger_sample_alt(top: Dict[str, Any],
                      groups: Dict[str, List[Dict[str, Any]]]
                      ) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    if not top:
        return None
    same = groups.get(top.get("tier")) or []
    floor = max(20, int(top.get("shipments") or 0) * 3)
    for r in same:
        if r is not top and int(r.get("shipments") or 0) >= floor:
            return r
    return None


def caveats_for(top: Dict[str, Any],
                groups: Dict[str, List[Dict[str, Any]]],
                *, is_engine_top: bool = True) -> List[str]:
    """See the collaboration README for environment and data scope."""
    caveats: List[str] = []
    if not top:
        return caveats
    if top.get("history_ranked"):
        caveats.append("按今年至今实际发货票数优先选择,不是成本或时效最优的承诺")
        if top.get("history_note"):
            caveats.append(top["history_note"])
    if top.get("confidence_note"):
        caveats.append(top["confidence_note"])
    
    
    
    
    
    
    
    
    for _f in evidence.evidence_flags(top):
        if _f["code"] in ("sigma_zero", "sigma_thin", "days_evidence_thin",
                          "sign_low", "carrier_merged"):
            caveats.append(_f["detail"])
    cov = top.get("weight_coverage")
    if cov is not None and cov < 0.999:
        caveats.append(
            "评分只覆盖了 %.0f%% 的权重(%s 无数据),分数不能和维度齐全的直接比大小"
            % (cov * 100, "、".join(top.get("missing_dims") or [])))
    if top.get("tier") == "quoted":
        caveats.append("这条我们一票都没发过,时效是货代的承诺值 —— 承诺通常比实测乐观")
    if top.get("measured_shared"):
        caveats.append(
            "这份实测数据是该货代同国同方式**%d 条渠道共用**的,不是这一条单独跑出来的"
            % top["measured_shared_with"])
    if top.get("cost_from_quote"):
        caveats.append("成本用的是报价最低档,不是实付运费")
    
    
    same = groups.get(top.get("tier")) or []
    b = bigger_sample_alt(top, groups)
    if b is not None:
        
        
        caveats.append(
            "备选:%s / %s 有 %d 票(%s只有 %d 票),分 %s —— 要稳妥可以选它"
            % (b["carrier"], str(b["channel"])[:24].replace("\n", " "),
               b["shipments"], "首推" if is_engine_top else "这一条",
               top.get("shipments") or 0, b.get("score")))
    
    
    
    if top.get("tier") == "thin" and len(same) < 2 and not top.get("history_ranked"):
        caveats.append("同档只有这一条,分数是孤值(归一化没有比较对象),不代表它有多好")
    return caveats


def shipment_order(c: Dict[str, Any]) -> tuple:
    """Volume first; ties use cost, transit time, then a stable identity."""
    return (-int(c.get("shipments") or 0),
            c.get("cost_per_kg") is None, c.get("cost_per_kg") or 0,
            c.get("days_p50") is None, c.get("days_p50") or 0,
            str(c.get("carrier") or ""), str(c.get("channel") or ""),
            str(c.get("quote_id") or ""))


def recommend(candidates: List[Dict[str, Any]], *, preference: str = "value",
              country: Optional[str] = None,
              transport: Optional[str] = None,
              mode: Optional[str] = None) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    pref = PREFERENCES.get(preference) or PREFERENCES["value"]
    mode = (mode or RECO_MODE or RECO_MODE_SCORE).strip().lower()
    if mode not in (RECO_MODE_SCORE, RECO_MODE_MOST_USED):
        
        print("[logistics-reco] 未知模式 %r,按 score 处理" % mode)
        mode = RECO_MODE_SCORE
    history_first = preference == "most_used"
    if history_first:
        mode = RECO_MODE_MOST_USED
    pool = list(candidates or [])

    if country:
        pool = [c for c in pool if c.get("country") == country]
    if transport:
        pool = [c for c in pool if c.get("transport") == transport]

    
    suspended = [c for c in pool if c.get("suspended")]
    pool = [c for c in pool if not c.get("suspended")]

    
    excluded = []
    kept = []
    for c in pool:
        reason = _passes_gate(c, pref)
        if reason:
            c = dict(c)
            c["excluded_reason"] = reason
            excluded.append(c)
        else:
            kept.append(c)

    
    
    
    
    
    
    
    priors = sigma_priors(candidates)
    groups: Dict[str, List[Dict[str, Any]]] = {"measured": [], "quoted": [], "thin": []}
    for c in kept:
        tier = _tier_of(c)
        row = dict(c)
        row["tier"] = tier                      
        row["days_sd_raw"] = row.get("days_sd")  
        row["days_sd"] = shrunk_sigma(row, priors)
        groups[tier].append(row)
    for tier, rows in groups.items():
        if not rows:
            continue
        
        
        _score(rows, pref)
        if history_first:
            rows.sort(key=shipment_order)
            for r in rows:
                r["history_ranked"] = True
                r["score_basis"] = "实际发货 %d 票优先;综合分仅供参考,不决定排序" % r["shipments"]
                if tier == "thin":
                    r["confidence_note"] = (
                        "已发 %d 票,时效样本不足;参与票数比较不代表时效可靠,放量前需确认"
                        % r["shipments"])
        elif mode == RECO_MODE_MOST_USED:
            
            rows.sort(key=lambda r: (-int(r.get("shipments") or 0),
                                     str(r.get("carrier") or ""),
                                     str(r.get("channel") or "")))
            
            
            
            
            
            
            
            _seen_t, _first, _rest = set(), [], []
            for _r in rows:                       
                _t = str(_r.get("transport") or "")
                (_rest if _t in _seen_t else _first).append(_r)
                _seen_t.add(_t)
            rows[:] = _first + _rest
            for r in rows:
                r["score_basis"] = (
                    "本次按**历史发货票数最多**返回(%s 票),不是三维打分的结果。"
                    "旁边的分数照算了,但这一轮没有拿它排序。"
                    % (r.get("shipments") or 0))
        else:
            rows.sort(key=lambda r: (r.get("score") is None, -(r.get("score") or 0)))
        for i, r in enumerate(rows, 1):
            r["rank"] = i
            r["tier"] = tier

    top = groups["measured"][0] if groups["measured"] else (
        groups["quoted"][0] if groups["quoted"] else None)
    if history_first:
        
        shipped = [r for tier in ("measured", "thin") for r in groups[tier]
                   if int(r.get("shipments") or 0) > 0]
        top = min(shipped, key=shipment_order) if shipped else None

    
    if top:
        _cav = caveats_for(top, groups)
        if mode == RECO_MODE_MOST_USED:
            
            
            _cav = ["**本次推荐按「历史发货最多」给出,不是最优解。** "
                    "判据只有一条:%s 这条线我们过去发了 %s 票,是最多的。"
                    "成本 / 时效 / 稳定性这三维**没有参与挑选**。"
                    % (top.get("country") or "该国家", top.get("shipments") or 0)] + _cav
        top = dict(top, caveats=_cav)

    return {
        "mode": mode,
        "preference": preference,
        "preference_label": pref["label"],
        "preference_why": pref["why"],
        "weights": pref["weights"],
        "country": country,
        "transport": transport,
        "transport_label": modes.TRANSPORT_LABELS.get(transport or ""),
        
        "top": top,
        "top_is_quoted_only": bool(top and top.get("tier") == "quoted"),
        "groups": groups,
        "tier_meta": (dict(TIER_META, thin=dict(TIER_META["thin"],
                      note="时效样本不足,可按真实票数比较;不代表时效可靠"))
                      if history_first else TIER_META),
        "suspended": suspended,
        "excluded": excluded,
        "counts": {k: len(v) for k, v in groups.items()},
    }
