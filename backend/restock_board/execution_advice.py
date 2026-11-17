"""Read-only execution contract. Never changes recommendations or creates orders."""
from copy import deepcopy
from datetime import date, timedelta
import json
import math

VERSION = "restock-execution-v1"
ALLOCATION_VERSION = "signed-ready-v1"
TABLES = {"puhuo": "restock_suggestion_daily_snapshot",
          "jingpu": "restock_jingpu_suggestion_daily_snapshot"}
from .supply_filters import VIEWS, matches_execution_view
from .procurement_calculation_evidence import build_procurement_calculation_evidence
from .execution_problems import review_problem
PURCHASE_STATUSES = {"no_new_purchase", "wait_consolidation", "verify_supply_before_purchase",
                     "review_purchase", "recommendation_unknown", "price_observation",
                     "price_review_due", "price_evidence_missing"}
REVIEW_ACTIONS = {
    "d_grade_stage_review": ("D级补货决策待确认", "execution_policy_review"),
    "d_grade_business_review": ("D级采购需决策", "execution_policy_review"),
    "first_quantity_bound_review": ("首补限量与起订量冲突", "execution_policy_review"),
    "in_stock_no_orders_review": ("有货无单，经营意图待确认", "execution_policy_review"),
    "purchase_scope_review": ("共享库存店铺归属待确认", "observation_review"),
    "selling_intent_review": ("原停补事项待确认", "observation_review"),
    "self_check_data_conflict": ("源数据冲突", "self_check_review"),
}


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    return value if isinstance(value, dict) else {}


def _number(value):
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (ValueError, TypeError):
        return None


def _day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def _valid_dispatch_target(advice, allocation):
    inputs = _object(allocation.get("input"))
    if not isinstance(inputs.get("mode"), str):
        return False
    arrival_days = {"first-replenishment-arrival-30-v2": (14, 21, 30),
                    "stable-arrival-85-v1": (85,)}.get(inputs.get("mode"))
    if arrival_days:
        target = _day(allocation.get("targetDate"))
        snapshot = _day(_object(advice.get("identity")).get("snapshotDate"))
        return (allocation.get("targetAnchor") == inputs.get("targetAnchor") == "fba_sellable_date"
                and allocation.get("targetDays") == inputs.get("targetDays")
                and allocation.get("targetDays") in arrival_days
                and target is not None and snapshot is not None and target >= snapshot
                and str(target) == allocation.get("targetDate") == inputs.get("targetDate"))
    return (inputs.get("mode") in {"fresh_demand", "legacy_route_reclassification"}
            and allocation.get("targetAnchor") == "snapshot_date")


def validated_dispatch_allocation(advice):
    """Accept only source allocations, never convert unsigned routing into stock."""
    shipping, inventory = _object(advice.get("shipping")), _object(advice.get("inventory"))
    allocation = _object(shipping.get("allocation"))
    if (shipping.get("allocationVersion") != ALLOCATION_VERSION
            or allocation.get("version") != ALLOCATION_VERSION
            or shipping.get("pendingRoutingIsDispatchable") is not False
            or allocation.get("realtimeVerified") is not False
            or allocation.get("writesBusinessOrder") is not False
            or not _valid_dispatch_target(advice, allocation)):
        return None
    def count(value):
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value) and 0 <= value <= 1000000 and int(value) == value)
    def channels(value):
        return (isinstance(value, dict) and all(count(value.get(k)) for k in ("air", "kahang", "sea", "total"))
                and sum(value[k] for k in ("air", "kahang", "sea")) == value["total"])
    routes = allocation.get("channels")
    if (not channels(routes) or not channels(allocation.get("unsignedChannels"))
            or routes != shipping.get("localChannels")
            or allocation.get("unsignedChannels") != shipping.get("pendingPurchaseChannels")
            or any(not count(allocation.get(k)) for k in ("readyQty", "availableLocal", "availableSigned", "heldQty"))
            or allocation["readyQty"] != allocation["availableLocal"] + allocation["availableSigned"]
            or not count(inventory.get("readyToDispatch")) or not count(inventory.get("signedReady"))
            or inventory.get("readyToDispatch") != allocation["readyQty"]
            or inventory.get("signedReady") != allocation["availableSigned"]
            or routes["total"] > allocation["readyQty"]):
        return None
    sources = _object(allocation.get("sources"))
    for mode in ("air", "kahang", "sea"):
        source = _object(sources.get(mode))
        if (any(not count(source.get(k)) for k in ("local", "signed"))
                or source["local"] + source["signed"] != routes[mode]):
            return None
    if any(sum(sources[mode][source] for mode in ("air", "kahang", "sea")) > allocation[limit]
           for source, limit in (("local", "availableLocal"), ("signed", "availableSigned"))):
        return None
    if ((routes["total"] > 0 and (shipping.get("status") != "review_dispatch" or allocation.get("status") != "review_dispatch"))
            or (routes["total"] == 0 and (allocation.get("status") != "no_dispatch"
                or shipping.get("status") != "no_local_dispatch_suggested"))):
        return None
    target = allocation.get("targetDays")
    if target is not None and (_number(target) is None or isinstance(target, (str, bool))):
        return None
    return allocation


def execution_fields(record, *, scope="puhuo", advice=None, payload=None,
                     queue_only=False, _owned=False):
    """Validate the model against its own source row, before current SKU corrections."""
    parsed_locally = _owned
    if advice is None:
        raw = record.get("execution_advice_json")
        if raw is not None:
            parsed_locally = isinstance(raw, str)
        if raw is None:
            if payload is None:
                value = record.get("payload_json")
                payload = _object(value)
                parsed_locally = isinstance(value, str)
            raw = payload.get("executionAdvice")
        parsed_locally = parsed_locally or isinstance(raw, str)
        advice = _object(raw)

    def unavailable(status, note):
        return dict(executionAdvice=None, executionAdviceStatus=status, executionAdviceNote=note)

    if not advice:
        return unavailable("not_generated", "该快照未生成执行建议；原正式建议仍可查看")
    if advice.get("version") != VERSION:
        return unavailable("unsupported_version", "执行建议版本暂不支持，请核对数据版本")
    identity, source = _object(advice.get("identity")), _object(advice.get("source"))
    for key, column in (("shop", "shop"), ("asin", "asin"), ("sellerSku", "seller_sku")):
        expected = str(record.get(column) or "").strip().casefold()
        if not expected or str(identity.get(key) or "").strip().casefold() != expected:
            return unavailable("identity_mismatch", "执行建议与当前快照产品身份不一致，待核对")
    if identity.get("localSku") and str(identity["localSku"]).strip().casefold() != str(record.get("local_sku") or "").strip().casefold():
        return unavailable("identity_mismatch", "执行建议的本地SKU与源快照不一致，待核对")
    if (_day(identity.get("snapshotDate")) is None
            or _day(identity.get("snapshotDate")) != _day(record.get("snapshot_date"))
            or source.get("table") != TABLES[scope]
            or (identity.get("snapshotId") is not None
                and str(identity["snapshotId"]) != str(record.get("id")))):
        return unavailable("identity_mismatch", "执行建议日期、行号或来源不一致，待核对")
    required = ("inventory", "procurement", "shipping", "forecast", "demandSignal")
    review_status = _object(advice.get("procurement")).get("status")
    demand_review = _object(advice.get("executionReview"))
    if (review_status not in REVIEW_ACTIONS
            and demand_review.get("version") == "puhuo-demand-stage-review-v1"
            and (demand_review.get("procurementHold") is True or demand_review.get("dispatchHold") is True)):
        review_status = demand_review.get("status")
    review = REVIEW_ACTIONS.get(review_status)
    if review:
        label, kind = review
        
        actions = advice.get("actions")
        details = [f"{item.get('ownerRole') or '运营'}：{item['reason']}"
                   for item in actions if isinstance(item, dict) and item.get("kind") == kind
                   and isinstance(item.get("reason"), str) and item["reason"].strip()] if isinstance(actions, list) else []
        problem = review_problem(review_status, details)
        return dict(unavailable("invalid", "；".join([label, *details])), executionProblem=problem)
    if (any(not isinstance(advice.get(key), dict) for key in required)
            or not isinstance(advice.get("actions"), list)
            or not isinstance(advice.get("issues"), list)
            or advice["procurement"].get("status") not in PURCHASE_STATUSES
            or advice.get("mode") != "execution_read_model"
            or advice.get("formalQuantitiesChanged") is not False
            or source.get("realtimeVerified") is not False
            or advice["shipping"].get("pendingRoutingIsDispatchable") is not False):
        return unavailable("invalid", "执行建议结构不完整，待核对")
    for item in advice["actions"]:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ("kind", "reason", "ownerRole")):
            return unavailable("invalid", "执行动作字段不完整，待核对")
    if any(not isinstance(item, dict) or not isinstance(item.get("message"), str) for item in advice["issues"]):
        return unavailable("invalid", "执行依据字段不完整，待核对")
    for block, key in (("procurement", "formalChannels"), ("shipping", "localChannels"),
                       ("shipping", "pendingPurchaseChannels"), ("shipping", "pendingPlanChannels")):
        channels = advice[block].get(key)
        if not isinstance(channels, dict) or any(k not in channels for k in ("air", "kahang", "sea", "total")):
            return unavailable("invalid", "渠道数量字段不完整，待核对")
    numeric_values = [advice["inventory"].get(k) for k in (
        "immediateSellable", "reserved", "immediateCoverageDays", "freeLocal")]
    numeric_values += [advice["procurement"].get(k) for k in ("moq", "targetDays", "leadDays")]
    numeric_values += [item.get("qty") for item in advice["actions"]]
    for block, key in (("procurement", "formalChannels"), ("shipping", "localChannels"),
                       ("shipping", "pendingPurchaseChannels"), ("shipping", "pendingPlanChannels")):
        numeric_values += [advice[block][key][k] for k in ("air", "kahang", "sea", "total")]
    if any(value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                 or not math.isfinite(value) or value < 0) for value in numeric_values):
        return unavailable("invalid", "执行建议数量或天数格式异常，待核对")
    
    
    if queue_only:
        
        result = dict(advice, identity=dict(advice["identity"]),
                      source=dict(advice["source"]), shipping=dict(advice["shipping"]))
    else:
        result = advice if parsed_locally else deepcopy(advice)
    result["identity"]["snapshotId"] = record.get("id")
    if not result["source"].get("generatedAt"):
        result["source"]["generatedAt"] = str(record.get("generated_at") or "") or None
    result["source"]["scope"] = scope
    allocation = validated_dispatch_allocation(result)
    if payload is None:
        payload = _object(record.get("payload_json"))
    payload_allocation = payload.get("dispatchAllocation")
    if payload_allocation is not None and allocation != payload_allocation:
        allocation = None
    observation_hold = result["shipping"].get("status") == "observation_hold"
    result["shipping"]["dispatchAllocationStatus"] = ("observation_hold" if observation_hold else "available" if allocation else
        "not_generated" if not result["shipping"].get("allocationVersion") else "invalid")
    if allocation is None and not observation_hold:
        result["shipping"]["status"] = "verify_local_availability"
    if not queue_only:
        result["procurement"]["calculationEvidence"] = build_procurement_calculation_evidence(
            record, result, scope=scope, payload=payload)
    return dict(executionAdvice=result, executionAdviceStatus="available", executionAdviceNote="")


def jingpu_execution_fields(record, *, payload=None, queue_only=False, _owned=False):
    """Adapt the independent precision snapshot; no borrowed wholesale targets/rules."""
    if payload is None:
        value = record.get("payload_json")
        payload = _object(value)
        _owned = isinstance(value, str)
    if payload.get("executionAdvice"):
        return execution_fields(record, scope="jingpu", payload=payload,
                                queue_only=queue_only, _owned=_owned)
    n = lambda key: _number(record.get(key))
    p = lambda key: _number(payload.get(key))
    def channels(values):
        return dict(zip(("air", "kahang", "sea", "total"),
                        [*values, sum(values) if all(v is not None for v in values) else None]))
    formal = channels([n("suggested_" + k + "_qty") for k in ("air", "kahang", "sea")])
    allocation = _object(payload.get("dispatchAllocation"))
    local = (allocation.get("channels") if allocation.get("version") == ALLOCATION_VERSION else None)
    local = local if isinstance(local, dict) else channels([p(k) for k in ("localAir", "localKahang", "localSea")])
    issues, actions = [], []
    def issue(code, message):
        issues.append(dict(code=code, message=message))
    def action(kind, qty, role, reason):
        actions.append(dict(kind=kind, qty=qty, ownerRole=role, reason=reason))
    fba, rate, reserved = n("fba_available"), n("daily_sales"), n("fba_reserved")
    coverage = fba / rate if fba is not None and rate and rate > 0 else None
    as_of = _day(record.get("snapshot_date"))
    depletion = (as_of + timedelta(days=math.floor(coverage))
                 if not queue_only and as_of and coverage is not None and coverage < 36500 else None)
    total = formal["total"]
    moq = p("moqQty") or n("moq_qty") or 1
    moq_source = payload.get("moqSource") or ("snapshot_record" if n("moq_qty") else "default_1_not_supplier_confirmed")
    if moq_source == "policy_default_1":
        moq_source = "default_1_not_supplier_confirmed"
    status = "review_purchase" if total else "no_new_purchase"
    if total is None or total != n("suggested_total_qty"):
        status = "recommendation_unknown"
        issue("recommendation_fields_missing", "精铺正式建议缺失或合计冲突，不能解释为无需采购")
    elif total > 0 and (total <= 5 or total < moq):
        status = "wait_consolidation"
    elif total == 0 and (n("raw_suggested_total_qty") or 0) > 0:
        status = "verify_supply_before_purchase"
        issue("precision_constraint_pending", record.get("recommendation_reason") or "精铺原始需求尚未通过采购约束，保留正式数量")
    for kind, qty, role, reason in (
        ("purchase_plan_followup", p("purchasePlanQty"), "运营/采购", "核对未转单余额，不能与采购中数量相加"),
        ("purchase_followup", n("purchasing_qty"), "运营/采购", "核实未到仓余额和交期"),
        ("signed_receipt_followup", n("purchasing_signed_qty"), "采购/仓库", "核实签收明细、质检与可用库存；签收不等于可发"),
        ("local_dispatch", local["total"], "运营/仓库", "核对本地可分配库存及渠道，未下发发货计划"),
    ):
        if qty is not None and qty > 0:
            action(kind, qty, role, reason)
    if any((n(k) or 0) > 0 for k in ("inbound_air", "inbound_sea", "inbound_unknown")) or any((p(k) or 0) > 0 for k in ("planAirQty", "planSeaQty", "planStagedQty")):
        action("shipment_followup", None, "运营/物流", "逐票核对审批、实际交运和FBA接收；阶段数量不加总")
    if total is not None and total > 0:
        action("new_purchase", total, "运营", "核对精铺正式建议、采购约束与已有供应；保留原正式数量")
    if fba == 0 and rate and rate > 0:
        action("stockout_review", None, "运营", "即时可售为0，核对供应衔接或停补依据")
    issue("batch_timing_unconfirmed", "精铺快照尚无完整逐批可售时间轴，最晚动作日待核")
    if reserved and reserved > 0:
        issue("reserved_not_sellable", "预留库存单列，不计即时可售")
    free = p("freeLocal")
    ready = _number(allocation.get("readyQty")) if allocation.get("version") == ALLOCATION_VERSION else None
    dispatch_available = ready if ready is not None else free
    if dispatch_available is None or local["total"] is None:
        issue("local_availability_unknown", "本地可分配量或渠道建议未完整记录")
    elif local["total"] > dispatch_available:
        issue("local_allocation_conflict", "本地发货建议超过可分配库存，先核对占用")
    if status == "review_purchase":
        status = "verify_supply_before_purchase"
    advice = dict(version=VERSION, mode="execution_read_model", formalQuantitiesChanged=False,
        identity=dict(snapshotId=record.get("id"), snapshotDate=str(as_of or ""), shop=record.get("shop"),
                      asin=record.get("asin"), sellerSku=record.get("seller_sku"), localSku=record.get("local_sku")),
        source=dict(table=TABLES["jingpu"], realtimeVerified=False, adapter="portal-jingpu-v1"),
        inventory=dict(immediateSellable=fba, reserved=reserved, immediateCoverageDays=coverage,
                       depletionWithoutNewSupply=str(depletion) if depletion else None, freeLocal=free,
                       readyToDispatch=ready, signedReady=allocation.get("availableSigned")),
        procurement=dict(status=status, formalChannels=formal, moq=moq, moqSource=moq_source,
                         targetDays=p("restockTargetDays"), targetAnchor="snapshot_date", netEligible=False if status == "wait_consolidation" else None,
                         latestOrderDateWithoutNewSupply=None, leadDays=None, timingSource="unknown"),
        shipping=dict(status="verify_local_availability" if local["total"] is None or dispatch_available is None or local["total"] > dispatch_available else "review_dispatch" if local["total"] > 0 else "no_local_dispatch_suggested",
                      localChannels=local, pendingPurchaseChannels=allocation.get("unsignedChannels") if ready is not None else channels([p(k) for k in ("buyAir", "buyKahang", "buySea")]),
                      pendingPlanChannels=channels([p(k) for k in ("planBuyAir", "planBuyKahang", "planBuySea")]), pendingRoutingIsDispatchable=False,
                      allocationVersion=allocation.get("version"), allocation=allocation or None,
                      executionSummary=payload.get("executionSummary") or ""),
        demandSignal={} if queue_only else dict(accelerating=False, buyerStructureVerified=False, automaticMultiplierApplied=False,
                          reason="精铺沿用正式表销速和系数；执行适配不追加增长系数"),
        forecast={} if queue_only else dict(mode="baseline_no_new_supply", completeSupplyTimeline=False, firstGapDate=None,
                      reason="尚无冻结预测和逐批可售日期，不绘制全链路预测"), actions=actions, issues=issues)
    return execution_fields(record, scope="jingpu", advice=advice, payload=payload,
                            queue_only=queue_only, _owned=_owned)
