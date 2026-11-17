"""Explain a saved procurement quantity without regenerating recommendations."""
import json
import math

VERSION = "snapshot-procurement-basis-v1"
CHANNELS = ("air", "kahang", "sea", "total")


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    return value if isinstance(value, dict) else {}


def _number(value):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (TypeError, ValueError):
        return None


def build_procurement_calculation_evidence(record, advice, *, scope, payload=None):
    """Call after execution model identity validation; reads only this source row.

    Available means the frozen quantity chain reconciles. The snapshot does not
    retain the full historical velocity/traffic rule version, so this is not a
    replay of that algorithm. Missing quantities remain unknown, including zero.
    """
    p = _object(record.get("payload_json")) if payload is None else payload
    procurement = advice["procurement"]
    demand = _object(p.get("dispatchDemand"))
    issues = []

    def quantity(column, payload_key):
        return _number(record[column] if column in record else p.get(payload_key))

    values = [
        ("fba_available", "FBA可售", quantity("fba_available", "afn"), None),
        ("fba_reserved", "FBA预留", quantity("fba_reserved", "reserved"), "计入数量覆盖，不代表即时可售"),
        ("local_stock", "本地库存", quantity("local_stock", "local"), "含已被发货计划占用的本地货，不重复扣占用"),
        ("signed_pending", "已签收待入库", quantity("purchasing_signed_qty", "signedNotStocked"), None),
        ("inbound_air", "FBA在途空派", quantity("inbound_air", "it"), None),
        ("inbound_slow", "FBA在途慢通道", quantity("inbound_sea", "seaT"), None),
        ("inbound_unknown", "FBA在途渠道待核", quantity("inbound_unknown", "inboundUnknown"), None),
        ("shipment_staged", "已离仓待审批", _number(p.get("planStagedQty")), "已离开本地仓、尚未转为物流在途，单列扣一次"),
        ("purchasing", "采购中未签收", quantity("purchasing_qty", "buying"), "快照采购承诺；未签收不代表现在可发"),
        ("purchase_plan", "未下单采购承诺", _number(p.get("purchasePlanQty")), "未转单计划及已转单待下单承诺，不与采购中重复计量"),
    ]
    deductions = [dict(key=key, label=label, quantity=qty, **({"note": note} if note else {}))
                  for key, label, qty, note in values]
    counts = {item["key"]: item["quantity"] for item in deductions}
    total = sum(counts.values()) if all(value is not None for value in counts.values()) else None
    if total is None:
        issues.append("快照部分库存或采购扣减量未记录，缺失不按0")
    formal = {key: _number(procurement.get("formalChannels", {}).get(key)) for key in CHANNELS}
    channels_ok = (all(value is not None for value in formal.values())
                   and sum(formal[key] for key in CHANNELS[:-1]) == formal["total"])
    for key in CHANNELS:
        column = "suggested_" + key + "_qty"
        if column in record and _number(record[column]) != formal[key]:
            channels_ok = False
    if not channels_ok:
        issues.append("执行模型渠道与源快照正式采购数量不一致")

    source_rounding = _object(p.get("purchaseRounding"))
    model_rounding = _object(procurement.get("rounding"))
    rounding_data = source_rounding or model_rounding
    rounding = ({"version": rounding_data.get("version") if isinstance(rounding_data.get("version"), str) else None, **{
        key: _number(rounding_data.get(key))
        for key in ("rawTotal", "roundedTotal", "extraQty", "step", "minimum")
    }} if rounding_data else None)
    raw = rounding["rawTotal"] if rounding else (
        _number(p.get("rawRec")) if counts["purchase_plan"] == 0 else None)
    raw_routes = {key: _number(p.get("raw" + key.title())) for key in CHANNELS[:-1]}
    raw_channels = ({**raw_routes, "total": sum(raw_routes.values())}
                    if all(value is not None for value in raw_routes.values())
                    and sum(raw_routes.values()) == raw else None)
    rounding_ok = None
    if rounding:
        raw_total, rounded, extra = (rounding[key] for key in ("rawTotal", "roundedTotal", "extraQty"))
        version = rounding["version"]
        if (version in {"ceil-total-10-v1", "ceil-total-min5-10-v2"}
                and all(value is not None for value in (raw_total, rounded, extra))
                and rounding["step"] == 10
                and (version != "ceil-total-min5-10-v2" or rounding["minimum"] == 5)):
            expected = (0 if raw_total == 0 else 5 if version == "ceil-total-min5-10-v2" and raw_total <= 5
                        else math.ceil(raw_total / 10) * 10)
            rounding_ok = rounded == expected and extra == rounded - raw_total and rounded == formal["total"]
            
            if all(value is not None for value in raw_routes.values()) and counts["purchase_plan"] == 0:
                routes = [raw_routes[key] for key in CHANNELS[:-1]]
                if sum(routes) != raw_total:
                    rounding_ok = False
                for i, value in enumerate(routes):
                    if value > 0:
                        routes[i] += extra
                        break
                rounding_ok = rounding_ok and routes == [formal[key] for key in CHANNELS[:-1]]
        if source_rounding and model_rounding and source_rounding != model_rounding:
            rounding_ok = False
        if rounding_ok is not True:
            issues.append("取整规则或取整数量尚未完整对账")
    else:
        issues.append("快照未保存采购取整规则")

    target_days, target_anchor = _number(procurement.get("targetDays")), procurement.get("targetAnchor")
    gross, quantity_ok = None, None
    
    
    external_keys = ("fba_available", "fba_reserved", "inbound_air", "inbound_slow",
                     "inbound_unknown", "shipment_staged")
    external = sum(counts[key] for key in external_keys) if all(counts[key] is not None for key in external_keys) else None
    net_demand = _number(demand.get("totalNeed"))
    supported = (scope == "puhuo" and demand.get("mode") == "fresh_demand"
                 and target_anchor == "snapshot_date"
                 and _object(p.get("stablePeak")).get("status") != "applied"
                 and not _object(p.get("adviceValidity")).get("hold")
                 and target_days is not None and target_days > 0
                 and target_days == _number(demand.get("targetDays")))
    if supported and net_demand is not None and net_demand > 0 and external is not None:
        gross = net_demand + external
        if total is not None and raw is not None:
            quantity_ok = abs(max(0, gross - total) - raw) < 1e-6
            if not quantity_ok:
                issues.append("目标需求扣减后的缺口与快照原始新增采购量不一致，可能含其他采购约束")
    else:
        issues.append("快照未保存可核对的完整目标需求，或本条采用其他备货规则")
    if raw is None:
        issues.append("快照未记录抵扣后的原始新增采购缺口")
    if quantity_ok is True:
        next(item for item in deductions if item["key"] == "purchasing")["note"] = "已在该快照数量链中扣减；未签收不代表现在可发"
    available = quantity_ok is True and rounding_ok is True and channels_ok
    has_facts = any(value is not None for value in counts.values()) or raw is not None
    channel_explanation = None
    if available and raw_channels and rounding:
        names = {"air": "空派", "kahang": "卡航", "sea": "海派"}
        first = next((key for key in CHANNELS[:-1] if raw_channels[key] > 0), None)
        parts = [f"原始渠道：空派{raw_channels['air']:g}、卡航{raw_channels['kahang']:g}、海派{raw_channels['sea']:g}"]
        bridge = _number(demand.get("bridgeNeed"))
        pending_air = _number(_object(advice.get("shipping")).get("pendingPurchaseChannels", {}).get("air"))
        if (bridge is not None and pending_air is not None and bridge - pending_air == raw_channels["air"]
                and all(counts[key] == 0 for key in ("local_stock", "signed_pending", "purchase_plan"))):
            parts.append(f"快照桥接缺口{bridge:g}，已有采购预排空派{pending_air:g}，剩余空派缺口{raw_channels['air']:g}")
        if demand.get("preferKahang") is True and raw_channels["kahang"] > 0:
            parts.append("其余需求按快照规则优先卡航；不表示实时运费比较结果")
        if first and rounding["extraQty"]:
            parts.append(f"凑整增加{rounding['extraQty']:g}，按快照取整规则加到首个正量渠道{names[first]}")
        parts.append("已有采购的预排渠道与本次新增采购渠道分别展示")
        channel_explanation = "；".join(parts)
    window = p.get("rateWindow") if isinstance(p.get("rateWindow"), str) else None
    window_days = {"近7日均": 7, "近14日均": 14, "近30日均": 30, "近4日均": 4}.get(window)
    window_units = (quantity(f"sales_{window_days}d", f"s{window_days}") if window_days in (7, 14, 30)
                    else _number(p.get("recent4Sales")) if window_days == 4 else None)
    return dict(version=VERSION, status="available" if available else "partial" if has_facts else "unavailable",
        source=dict(snapshotId=record.get("id"), snapshotDate=str(record.get("snapshot_date") or "") or None,
                    generatedAt=str(record.get("generated_at") or "") or None,
                    table=advice["source"]["table"], mode="saved_snapshot", ruleVersion=None),
        quantityUnit=procurement.get("quantityUnit") or "pieces",
        dailySales=quantity("daily_sales", "rate"), rateWindow=window or None,
        rateBasis=dict(windowDays=window_days, windowUnits=window_units, factor=None,
                       note="展示快照记录的窗口销量；调整系数及完整销速规则未保存，不反推系数"),
        targetDays=target_days, targetAnchor=target_anchor, grossDemandQty=gross,
        deductions=deductions, totalDeductionQty=total, rawPurchaseQty=raw,
        rounding=rounding, formalChannels=formal, rawChannels=raw_channels,
        channelExplanation=channel_explanation,
        checks=dict(quantityChain=quantity_ok, rounding=rounding_ok, channels=channels_ok),
        note="按同一快照的需求、供货扣减和取整数量核对；未保存完整历史算法版本。采购中计入数量覆盖，不代表已签收或可立即发货。",
        issues=issues)
