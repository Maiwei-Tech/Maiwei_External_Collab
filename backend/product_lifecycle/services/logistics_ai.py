
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional



_FACT_KEYS = (
    "carrier", "channel", "transport_label", "tier", "shipments", "days_p50",
    "days_p90", "days_mean", "days_sd", "cost_per_kg", "sign_coverage",
    "score", "confidence", "suspended", "quote_missing", "score_basis",
)

_TIER_CN = {
    "measured": "我们自己发过(有实测数据)",
    "quoted":   "只有货代报价,我们一票没发过",
    "thin":     "样本太少,不足以下结论",
}


def _slim(c: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: c.get(k) for k in _FACT_KEYS if c.get(k) is not None}
    out["tier_desc"] = _TIER_CN.get(c.get("tier"), c.get("tier"))
    if c.get("caveats"):
        out["caveats"] = c["caveats"]
    return out


def _key(c: Dict[str, Any]) -> str:
    return _key2(c.get("carrier"), c.get("channel"))


def _key2(carrier: Any, channel: Any) -> str:
    """See the collaboration README for environment and data scope."""
    return re.sub(r"\s+", " ", "%s / %s" % (carrier or "", channel or "")).strip()


def _pair(carrier: Any, channel: Any) -> tuple:
    """**精确**对 —— 只去首尾空白,内部原样。

    与 _key2 的分工:_key2 折内部空白,用来容忍模型的改写;这一个不折,
    用来判断「是不是同一条」。两者绝不能互换 —— 报价表的自然键保留内部空白,
    折叠会让两条各有 quote_id 的真实渠道被当成同一条。
    """
    return (str(carrier or "").strip(), str(channel or "").strip())


def _identity(c: Dict[str, Any]) -> str:
    """候选的稳定标识,与对外返回里每条候选的 `key` 字段**同一把尺子**。"""
    from product_lifecycle.services.logistics_candidates import cand_key
    return cand_key(c)


def build_prompt(engine: Dict[str, Any], *, country: str, transport: Optional[str],
                 preference: str) -> str:
    """把引擎算完的事实摆给模型。**不给它任何需要自己算的东西。**"""
    groups = engine.get("groups") or {}
    lines: List[str] = []
    for tier in ("measured", "quoted", "thin"):
        rows = groups.get(tier) or []
        if not rows:
            continue
        lines.append("\n【%s】共 %d 条:" % (_TIER_CN[tier], len(rows)))
        for c in rows[:8]:
            lines.append("  - " + json.dumps(_slim(c), ensure_ascii=False))

    return f"""你是货代选型顾问。下面是**已经算好的**渠道数据,你不需要也不许重新计算任何数字。

先读字段词典 —— 单位和方向都在这里,**不许自己猜**:
  shipments      我们发过多少票(实测样本量)。越大结论越可靠。
  days_p50       签收天数中位数,单位【天】。越小越快。
  days_p90       第 90 百分位签收天数,单位【天】。「十票里九票在这天数内到」,
                 给客户承诺日期要按它留余量,不能按中位。
  days_mean      平均签收天数,单位【天】。
  days_sd        签收天数的标准差,单位【天】。**越小越稳**,越大越飘。
                 说「更稳」时必须指 sd 更小的那条,写反了就是事实错误。
  cost_per_kg    单位【元/公斤(元/kg)】。**不是元/吨、不是元/公担**,原样写「元/kg」。
  sign_coverage  签收登记率,单位【%】。它衡量的是**这条渠道有多少票登记了签收日期**,
                 也就是上面时效数字的证据覆盖率 —— **它不是稳定性指标**,
                 更不能拿它当「稳」的理由。它低说明时效数字的样本比票数少。
  score          规则引擎算的综合分(0-100)。**只在同一档内可比**,
                 跨档(measured vs quoted)比大小没有意义。
  confidence     样本量给出的置信度:高/中/低。
  suspended      true = 货代已停发,绝对不能推荐。

运营的需求:发往【{country}】,运输方式【{transport or "不限"}】,偏好【{engine.get("preference_label")}】。
偏好的含义:{engine.get("preference_why")}

候选渠道(分三档,**档与档之间不可比**——货代的承诺时效永远比实测好看):
{chr(10).join(lines)}

规则引擎的首推是:{_key(engine.get("top") or {})}

请你做三件事,用中文,**只依据上面给出的数字,不要编造任何数值**:
1. 判断该选哪一条。可以认同引擎首推,也可以选别的——如果你认为别的更合适,说清楚理由。
2. 说明理由:必须引用上面出现过的具体数字(票数/时效/元每公斤/波动),不许写"性价比高"这种空话。
3. 指出这个选择的风险,以及什么情况下应该换另一条。

特别注意:
- 样本量少的渠道(shipments 小)分数再高也不足以下结论,要在理由里说明。
- tier 是 quoted 的渠道我们**一票都没发过**,时效是货代自己承诺的,别当实测。
- suspended=true 的渠道货代已停发,绝对不能推荐。
- 成本一律写「元/kg」。比较稳定性时 days_sd **小的那条才是更稳的**。
  不要拿 sign_coverage 当稳定性或质量的依据 —— 它只说明时效数字有多少票撑着。

严格按下面的 JSON 返回,不要任何额外文字、不要 markdown 代码块:
{{"pick_carrier":"物流商","pick_channel":"渠道名","confidence":"高|中|低",
"reason":"选它的理由,引用具体数字","risk":"这个选择的风险",
"switch_when":"什么情况下该换","alternative_carrier":"备选物流商或空字符串",
"alternative_channel":"备选渠道或空字符串"}}"""


def _extract_json(raw: str) -> Optional[Dict[str, Any]]:
    """模型可能裹 markdown 或 <think>,把第一个完整 JSON 对象抠出来。"""
    s = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S)
    s = re.sub(r"^```(?:json)?|```$", "", s.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", s, flags=re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:                                         # noqa: BLE001
        return None


def analyse(engine: Dict[str, Any], *, country: str, transport: Optional[str],
            preference: str, timeout: int = 90) -> Dict[str, Any]:
    """跑一次 AI 分析。**永不抛异常** —— 失败返回 available=false,接口照常出引擎结果。"""
    groups = engine.get("groups") or {}
    allc = [c for tier in ("measured", "quoted", "thin") for c in (groups.get(tier) or [])]
    if not allc:
        return {"available": False, "why": "没有候选渠道,不需要分析"}

    try:
        from listing.services.ai_minimax import call_minimax
        res = call_minimax(build_prompt(engine, country=country, transport=transport,
                                        preference=preference),
                           temperature=0.3, max_tokens=4096, timeout=timeout)
        data = _extract_json(res.get("text") or "")
    except Exception as e:                                    # noqa: BLE001
        return {"available": False, "why": "%s: %s" % (type(e).__name__, str(e)[:160])}

    if not data:
        return {"available": False, "why": "模型没有返回可解析的 JSON"}

    
    
    
    
    
    
    
    
    
    
    
    
    exact: Dict[Any, List[Dict[str, Any]]] = {}
    folded: Dict[str, List[Dict[str, Any]]] = {}
    for c in allc:
        exact.setdefault(_pair(c.get("carrier"), c.get("channel")), []).append(c)
        folded.setdefault(_key(c), []).append(c)

    def _resolve(carrier, channel):
        rows = exact.get(_pair(carrier, channel)) or folded.get(_key2(carrier, channel)) or []
        return rows[0] if len(rows) == 1 else None

    hit = _resolve(data.get("pick_carrier"), data.get("pick_channel"))
    rejected = None
    if hit is None:
        rejected = "%s / %s" % (data.get("pick_carrier"), data.get("pick_channel"))
        hit = engine.get("top") or {}

    alt = _resolve(data.get("alternative_carrier"), data.get("alternative_channel"))
    out = {
        "available": True,
        "pick": {"carrier": hit.get("carrier"), "channel": hit.get("channel")},
        
        
        "pick_key": _identity(hit),
        
        
        "agrees_with_engine": _pair(hit.get("carrier"), hit.get("channel"))
                              == _pair((engine.get("top") or {}).get("carrier"),
                                       (engine.get("top") or {}).get("channel")),
        "confidence": data.get("confidence"),
        "reason": data.get("reason"),
        "risk": data.get("risk"),
        "switch_when": data.get("switch_when"),
        "alternative": ({"carrier": alt.get("carrier"), "channel": alt.get("channel")}
                        if alt is not None and alt is not hit else None),
        
        "ai_pick_rejected": rejected,
    }
    if rejected:
        
        
        
        out.update({
            "reason": None, "risk": None, "switch_when": None, "alternative": None,
            "note": "模型选了一个候选名单里没有的渠道(%s),已丢弃并回落规则引擎首推;"
                    "它给的理由是针对那条写的,与当前推荐对不上,已一并撤掉。" % rejected,
        })
    return out
