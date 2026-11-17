
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, List, Optional



SIGMA_MIN_SAMPLES = 20



SIGN_COVERAGE_LOW = 60.0


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def evidence_flags(c: Dict[str, Any]) -> List[Dict[str, str]]:
    """一条渠道的证据标签。返回 [{code, label, detail}, ...],没有就是空表。

    `c` 同时接受两种行:推荐候选(logistics_candidates.build 的输出)和
    看板画像(logistics_stats.channel_profiles 的输出)—— 两边字段名一致。

    ★ 顺序 = 严重程度,前端按顺序展示,取前几个也不会丢掉最要紧的那条。
    """
    out: List[Dict[str, str]] = []
    n_ship = int(_num(c.get("shipments")) or 0)
    n_days = _num(c.get("days_samples"))
    
    
    
    
    
    sd = _num(c.get("days_sd_raw")) if c.get("days_sd_raw") is not None         else _num(c.get("days_sd"))
    p50 = _num(c.get("days_p50"))
    p90 = _num(c.get("days_p90"))
    sign = _num(c.get("sign_coverage"))

    
    if sd is not None and sd == 0 and (n_days is None or n_days > 0):
        n_txt = "%d 个" % int(n_days) if n_days is not None else "少量"
        same = (p50 is not None and p90 is not None and p50 == p90)
        out.append({
            "code": "sigma_zero",
            "label": "σ=0 存疑",
            "detail": "波动 σ=0 是 %s时效样本算出来的%s —— 真实物流不会零波动,"
                      "这多半是签收日期填成了同一天。**不要当成「特别稳」**。"
                      % (n_txt, "(而且中位=P90,这些票的天数完全一样)" if same else ""),
        })

    
    if sd is not None and sd != 0 and n_days is not None and n_days < SIGMA_MIN_SAMPLES:
        out.append({
            "code": "sigma_thin",
            "label": "σ 仅 %d 样本" % int(n_days),
            "detail": "波动 σ 只建立在 %d 个时效样本上(少于 %d),"
                      "换几票就可能是另一个数。" % (int(n_days), SIGMA_MIN_SAMPLES),
        })

    
    if n_days is not None and n_ship and n_days < n_ship * 0.5:
        out.append({
            "code": "days_evidence_thin",
            "label": "时效样本 %d/%d" % (int(n_days), n_ship),
            "detail": "共 %d 票,但只有 %d 票算得出签收天数 —— 时效中位 / P90 / σ "
                      "都是这 %d 票的结果,不是 %d 票的。"
                      % (n_ship, int(n_days), int(n_days), n_ship),
        })

    
    if sign is not None and sign < SIGN_COVERAGE_LOW:
        out.append({
            "code": "sign_low",
            "label": "签收登记 %d%%" % round(sign),
            "detail": "只有 %d%% 的票登记了签收日期,其余的进不了时效计算。"
                      % round(sign),
        })

    
    if c.get("measured_shared"):
        n = c.get("measured_shared_with")
        out.append({
            "code": "measured_shared",
            "label": "实测共用%s" % ("(%s 条)" % n if n else ""),
            "detail": "这份实测数据是该货代同国同方式下%s渠道**共用**的,"
                      "不是这一条单独跑出来的。"
                      % ("%s 条 " % n if n else ""),
        })

    
    
    
    
    mf = c.get("merged_from") or {}
    if mf:
        
        
        
        
        _all = sum(mf.values()) >= n_ship
        out.append({
            "code": "carrier_merged",
            "label": "名称已订正" if _all else "已合并改名",
            "detail": (
                ("这条渠道的 %d 票在发货记录里记成%s —— 已按现用名订正。"
                 "现用名下没有其它票,**没有发生合并**,数字与订正前完全一致。"
                 % (n_ship, "、".join("「%s」" % k for k in sorted(mf))))
                if _all else
                ("这条渠道的数字含%s —— 同一家货代在发货记录里先后用过"
                 "两个名字,已按现用名合并。"
                 % "、".join("原「%s」%d 票" % (k, v)
                            for k, v in sorted(mf.items())))
            ) + "判据见 logistics_config.CARRIER_RENAMES。",
        })

    
    if c.get("cost_from_quote"):
        out.append({
            "code": "cost_from_quote",
            "label": "成本按报价",
            "detail": "元/kg 用的是报价阶梯的最低档,不是实付运费。",
        })
    return out


def flag_codes(c: Dict[str, Any]) -> List[str]:
    """只要 code,给需要做条件判断的调用方(前端标黄、测试断言)。"""
    return [f["code"] for f in evidence_flags(c)]


def sigma_is_shaky(c: Dict[str, Any]) -> bool:
    """σ 这个数值本身站不站得住 —— 看板给 σ 那一格标黄用的就是它。

    ★ 独立成函数是因为「σ 存疑」有两种成因(=0 的假象、样本太少),
      前端只关心「要不要标黄」,不该在模板里重抄一遍判据。
    """
    codes = flag_codes(c)
    return "sigma_zero" in codes or "sigma_thin" in codes
