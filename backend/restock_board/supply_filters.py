"""Supply-chain views remain independent of the operator's business decision."""
from math import isfinite


EXECUTION_VIEWS = {"execution_purchase", "execution_dispatch", "air_dispatch", "kahang_dispatch", "sea_dispatch"}
VIEWS = {"all", "purchase", "dispatch", "purchase_arrival", "plan_pending", "gap",
         "verify", "signed", "followup", "consolidation"} | EXECUTION_VIEWS
FOLLOWUPS = {"purchase_plan_followup", "purchase_followup", "signed_receipt_followup", "shipment_followup"}


CONTEXT_ISSUES = (
    "signed_ready_policy", "shipment_plan_pending", "reserved_not_sellable",
    "lead_time_unconfirmed", "batch_timing_unconfirmed", "replenishment_stage_unknown",
    "pending_supply_dates", "inbound_batch_dates", "combo_assembly_review",
    "combo_component_purchase_review", "advice_observation_hold",
)


def _positive(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and isfinite(value) and value > 0)


def _channels(value):
    return (isinstance(value, dict)
            and all(isinstance(value.get(key), (int, float))
                    and not isinstance(value[key], bool) and isfinite(value[key])
                    and 0 <= value[key] <= 1000000 and int(value[key]) == value[key]
                    for key in ("air", "kahang", "sea", "total"))
            and value["total"] == sum(value[key] for key in ("air", "kahang", "sea")))


def _same_offer(row, identity):
    return isinstance(identity, dict) and all(
        str(identity.get(key) or "").strip().lower() == str(row.get(field) or "").strip().lower()
        and bool(str(identity.get(key) or "").strip())
        for key, field in (("shop", "shop"), ("asin", "asin"),
                           ("sellerSku", "sellerSku"), ("localSku", "localSku")))


def _row_held(row):
    return row.get("recommendationPending") is True or any(
        term in str(row.get("observationCategory") or "")
        for term in ("调价观察", "暂缓补货", "暂缓采购", "暂缓发货"))


def matches_execution_view(row, view):
    if view == "all":
        return True
    if row.get('executionStop'):
        return False
    if '_executionQueue' in row:
        if view in EXECUTION_VIEWS and (
                not _same_offer(row, row['_executionQueue'].get('identity')) or _row_held(row)):
            return False
        return row['_executionQueue']['views'].get(view, False)
    if view in EXECUTION_VIEWS:
        advice = row.get('executionAdvice')
        if not isinstance(advice, dict) or not _same_offer(row, advice.get('identity')) or _row_held(row):
            return False
    return execution_view_summary(row)['views'].get(view, False)


def execution_view_summary(row):
    """Compute all full-model view flags together with one allocation validation."""
    advice = row.get("executionAdvice")
    if not isinstance(advice, dict):
        return dict(views={view: view in ('all', 'verify') for view in VIEWS}, hasAllocation=False)
    from .execution_advice import validated_dispatch_allocation
    allocation = validated_dispatch_allocation(advice)
    shipping = advice.get("shipping") or {}
    procurement = advice.get("procurement") or {}
    actions = advice.get("actions") or []
    kinds = {item.get("kind") for item in actions if isinstance(item, dict)}
    positive_actions = {item.get("kind") for item in actions
                        if isinstance(item, dict) and _positive(item.get("qty"))}
    
    
    issues = [item.get("code") for item in advice.get("issues", []) if isinstance(item, dict)]
    timing = (allocation or {}).get("timing")
    timing_invalid = timing is not None and not isinstance(timing, dict)
    if not isinstance(timing, dict):
        timing = {}
    status = procurement.get("status")
    
    
    held = (_row_held(row)
            or (advice.get("adviceValidity") or {}).get("hold") is True
            or status in {"price_observation", "price_review_due", "price_evidence_missing"})
    execution_available = (not held
        and row.get("executionAdviceStatus") in (None, "available")
        and advice.get("version") == "restock-execution-v1"
        and advice.get("mode") == "execution_read_model"
        and advice.get("formalQuantitiesChanged") is False
        and (advice.get("source") or {}).get("realtimeVerified") is False)
    execution_routes = allocation["channels"] if execution_available and allocation else {}
    formal_channels = procurement.get("formalChannels")
    receipt_actions = [item for item in actions
                       if isinstance(item, dict) and item.get("kind") == "purchase_followup"]
    receipt_qty = receipt_actions[0].get("qty") if len(receipt_actions) == 1 else None
    pending_receipt = (
        row.get("executionAdviceStatus") in (None, "available")
        and advice.get("version") == "restock-execution-v1"
        and advice.get("mode") == "execution_read_model"
        and advice.get("formalQuantitiesChanged") is False
        and (advice.get("source") or {}).get("realtimeVerified") is False
        and shipping.get("pendingRoutingIsDispatchable") is False
        and (_positive(((allocation or {}).get("unsignedChannels") or {}).get("total"))
             or (_positive(receipt_qty) and int(receipt_qty) == receipt_qty and receipt_qty <= 1000000)))
    return dict(hasAllocation=allocation is not None, views={
        "all": True,
        "execution_purchase": execution_available
                    and status in {"review_purchase", "verify_supply_before_purchase", "wait_consolidation"}
                    and _channels(formal_channels) and _positive(formal_channels["total"]),
        "execution_dispatch": _positive(execution_routes.get("total")),
        "air_dispatch": _positive(execution_routes.get("air")),
        "kahang_dispatch": _positive(execution_routes.get("kahang")),
        "sea_dispatch": _positive(execution_routes.get("sea")),
        "purchase": status in {"review_purchase", "verify_supply_before_purchase", "wait_consolidation"}
                    and _positive((procurement.get("formalChannels") or {}).get("total")),
        
        "dispatch": pending_receipt or (allocation is not None and shipping.get("status") == "review_dispatch"
                    and _positive(allocation["channels"]["total"])),
        "purchase_arrival": "purchase_followup" in positive_actions
                            or _positive(((allocation or {}).get("unsignedChannels") or {}).get("total")),
        "plan_pending": "shipment_plan_pending" in issues
                        or _positive((allocation or {}).get("heldQty")),
        
        "gap": timing.get("mode") == "assume_dispatch_today"
               and (_positive(timing.get("gapDays")) or _positive(timing.get("gapQty"))),
        "signed": "signed_receipt_followup" in positive_actions
                  or _positive((allocation or {}).get("availableSigned")),
        "followup": bool(kinds & FOLLOWUPS),
        "consolidation": status == "wait_consolidation",
        "verify": allocation is None or timing_invalid or status == "recommendation_unknown"
                  or any(code not in CONTEXT_ISSUES for code in issues),
    })
