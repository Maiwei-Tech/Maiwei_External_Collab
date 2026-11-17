"""See the collaboration README for environment and data scope."""
from decimal import Decimal, InvalidOperation


RULE_VERSION = "target-tier-v2.1"
SCALE_ACOS_LIMITS = {"standard": 0.30, "special": 0.35, "au": 0.35, "jingpu": 0.25}
_NUMERIC_FIELDS = (
    "target_count", "material_target_count", "total_spend", "material_spend_floor",
    "material_spend", "reduce_spend", "increase_spend", "observe_spend",
    "reduce_ratio", "increase_ratio", "observe_ratio", "scale_acos_limit", "samples_total",
)


def _number(value):
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() and result >= 0 else None


def build_bid_basis(snapshot, targets):
    """targets 仅来自当前页授权商品的同批次明细；缺证保持未知。"""
    def unavailable(reason):
        return {**dict.fromkeys(_NUMERIC_FIELDS), "status": "unavailable", "reason": reason, "samples": []}

    lane = snapshot.get("source_lane")
    if snapshot.get("rule_version") != RULE_VERSION or lane not in SCALE_ACOS_LIMITS:
        return unavailable("该快照规则版本或策略通道尚未核实，暂无法准确复算")
    identity = tuple(snapshot.get(key) for key in ("run_id", "shop_name", "asin"))
    if not all(identity):
        return unavailable("商品快照缺少批次或商品标识，暂无法匹配判定明细")
    rows = [r for r in targets if r.get("product_binding_complete") == 1
            and r.get("recommendation") != "observe_inactive"]
    if not rows:
        return unavailable("该批次暂无可匹配的有效投放明细")
    if any(tuple(r.get(key) for key in ("run_id", "shop_name", "asin")) != identity
           or r.get("rule_version") != RULE_VERSION or r.get("source_lane") != lane for r in rows):
        return unavailable("投放明细的批次、商品或规则与商品快照不一致")
    if any(r.get("decision_class") not in {"reduce", "pause", "increase", "observe", "hold"} for r in rows):
        return unavailable("投放明细存在未识别的判定结果")
    amounts = [(_number(r.get("spend_d30")), r) for r in rows]
    if any(amount is None for amount, _ in amounts) or any(
        _number(r.get(field)) is None for r in rows for field in ("sales_d30", "clicks_d30", "orders_d30")
    ):
        return unavailable("投放明细缺少有效的30天指标，暂无法准确复算")

    total_spend = sum(amount for amount, _ in amounts)
    floor = max(Decimal("1"), total_spend * Decimal("0.10"))
    material = [(amount, r) for amount, r in amounts if amount >= floor] or amounts
    high = [(amount, r) for amount, r in material if r["decision_class"] in ("reduce", "pause")]
    increase = [(amount, r) for amount, r in material if r["decision_class"] == "increase"]
    observe = [(amount, r) for amount, r in material if r["decision_class"] == "observe"]
    counts = {
        "target_count": len(rows), "material_target_count": len(material),
        "reduce_target_count": len(high), "increase_target_count": len(increase),
        "observe_target_count": len(observe),
    }
    if any(_number(snapshot.get(key)) != count for key, count in counts.items()) or _number(snapshot.get("spend_d30")) != total_spend:
        return unavailable("金额精度或明细数量与商品快照不一致，暂无法准确复算")

    material_spend = sum(amount for amount, _ in material)
    denominator = max(material_spend, Decimal("0.01"))
    reduce_spend = sum(amount for amount, _ in high)
    increase_spend = sum(amount for amount, _ in increase)
    observe_spend = sum(amount for amount, _ in observe)
    reduce_ratio, increase_ratio, observe_ratio = (value / denominator for value in (reduce_spend, increase_spend, observe_spend))
    if high and (reduce_spend >= 1 or reduce_ratio >= Decimal("0.20")):
        tier, relevant = "高竞价", high
    elif observe and observe_ratio >= Decimal("0.50"):
        tier, relevant = "调价观察期", observe
    elif increase and increase_ratio >= Decimal("0.20"):
        tier, relevant = "偏低竞价", increase
    else:
        tier, relevant = "正常竞价", material
    if tier != snapshot.get("business_tier"):
        return unavailable("金额精度或明细不一致，暂无法准确复算")

    samples = []
    for _, row in sorted(relevant, key=lambda item: (-item[0], str(item[1].get("target_label") or "")))[:3]:
        sample = {key: row.get(key) for key in ("target_label", "decision_class", "reason")}
        for key in ("spend_d30", "sales_d30", "clicks_d30", "orders_d30", "current_bid", "proposed_bid"):
            value = _number(row.get(key))
            sample[key] = float(value) if value is not None else None
        samples.append(sample)
    return {
        "status": "available", "target_count": len(rows), "material_target_count": len(material),
        "total_spend": float(total_spend), "material_spend_floor": float(floor),
        "material_spend": float(material_spend), "reduce_spend": float(reduce_spend),
        "increase_spend": float(increase_spend), "observe_spend": float(observe_spend),
        "reduce_ratio": float(reduce_ratio), "increase_ratio": float(increase_ratio), "observe_ratio": float(observe_ratio),
        "scale_acos_limit": SCALE_ACOS_LIMITS[lane], "samples_total": len(relevant), "samples": samples,
    }
