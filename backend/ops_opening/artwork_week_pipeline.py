"""Calendar-week events and the remaining submission opportunity for the same SKU cohort."""
from datetime import timedelta


TRACE_REASON_LABELS = {
    "no_waybill": "无运单号", "ambiguous_package": "运单与商品对应关系待核实",
    "not_queried": "尚无轨迹查询结果", "unavailable": "物流查询暂不可用",
    "stale": "轨迹已过时", "exception": "物流异常",
    "in_transit": "在途但暂无可靠到货预计", "signed": "运单已签收但入库日期待核",
    "insufficient_samples": "同类历史样本不足", "unconfirmed": "其他到货依据待核实",
}


def week_pipeline(rows, start, today, target):
    end = start + timedelta(days=6)
    one_day = timedelta(days=1)
    following_start = end + one_day
    following_end = following_start + timedelta(days=6)
    source_keys = ("from_received", "from_promised", "from_inferred")
    this_week_sources = dict.fromkeys(source_keys, 0)
    fields = {"requested": "requested_on", "ordered": "purchased_on",
              "received": "received_on", "submitted": "submitted_on"}
    days = {}
    for i in range(14):
        day = start + timedelta(days=i)
        extra = ("opened", *fields) if day <= end else source_keys
        days[day] = {"date": day.isoformat(), **dict.fromkeys((*extra, "expected", "inferred_expected", "ready"), 0)}
    daily = {day: item for day, item in days.items() if day <= end}
    following = [item for day, item in days.items() if day >= following_start]
    undated, outside = dict.fromkeys(fields, 0), dict.fromkeys(fields, 0)
    amounts = dict.fromkeys(("ready_now", "expected_ready", "no_eta", "actionable_unknown", "after_cutoff",
                             "overdue_promised", "overdue_inferred", "tracking_unavailable"), 0)
    unknown_skus = []
    no_eta_reasons = {}
    for row in rows:
        opened, purchased, received = row["opened_on"], row["purchased_on"], row["received_on"]
        physical = row["arrival_progress"]
        daily[opened]["opened"] += 1
        occurred = {"requested": purchased or row["purchase_requested"], "ordered": purchased,
                    "received": purchased and row["arrival_source_available"] and physical == "received",
                    "submitted": row["has_submission"]}
        for key, field in fields.items():
            event = row[field]
            if field in row["future_dates"]:
                outside[key] += 1
            elif not occurred[key]:
                continue
            elif event is None:
                undated[key] += 1
            elif not opened <= event <= today or (key == "received" and event < purchased):
                outside[key] += 1
            else:
                daily[event][key] += 1

        
        
        if row["has_submission"] or row["state"] == "not_required" or not purchased:
            continue
        bucket = "actionable_unknown"
        ready_day = None
        if row["state"] == "unconfirmed" and row["artwork_master_present"] is True and row["arrival_source_available"]:
            if physical == "received" and (received is None or purchased <= received <= today):
                
                
                if received is not None or today < end:
                    ready_day = (received or today) + one_day
                    basis = "from_received"
            elif row["arrival_status"] == "pending" and physical in {"not_arrived", "partial"}:
                promised = row["expected_on"] is not None
                eta = row["expected_on"]
                if not promised:
                    if row["inference_source_available"]:
                        eta = row["inferred_expected_on"]
                    else:
                        amounts["tracking_unavailable"] += 1
                basis = "from_promised" if promised else "from_inferred"
                if eta is None:
                    bucket = "no_eta"
                    reason = row["trace_reason"]
                    if reason not in TRACE_REASON_LABELS:
                        reason = "unconfirmed" if row["inference_source_available"] else "unavailable"
                    no_eta_reasons[reason] = no_eta_reasons.get(reason, 0) + 1
                elif purchased <= eta < today:
                    amounts["overdue_promised" if promised else "overdue_inferred"] += 1
                elif eta >= today and eta >= purchased:
                    if eta <= following_end:
                        days[eta]["expected" if promised else "inferred_expected"] += 1
                    ready_day = eta + one_day
        if ready_day is not None:
            if ready_day <= end:
                bucket = "ready_now" if ready_day <= today else "expected_ready"
                this_week_sources[basis] += 1
                days[max(ready_day, today)]["ready"] += 1
            else:
                bucket = "after_cutoff"
                if ready_day <= following_end:
                    days[ready_day][basis] += 1
                    days[ready_day]["ready"] += 1
        amounts[bucket] += 1
        if bucket == "actionable_unknown" and len(unknown_skus) < 3:
            unknown_skus.append(row["sku"])

    submitted = sum(day["submitted"] for day in daily.values())
    possible = submitted + amounts["ready_now"] + amounts["expected_ready"]
    next_week = {"week_start": following_start.isoformat(), "week_end": following_end.isoformat(),
                 "daily": following, "new_submissions": sum(d["ready"] for d in following),
                 **{key: sum(d[key] for d in following) for key in source_keys}}
    no_plan_source = any(not r["purchased_on"] and r["purchase_requested"] is None for r in rows)
    no_arrival_source = any(r["purchased_on"] and not r["arrival_source_available"] for r in rows)
    if no_plan_source:
        
        undated["requested"] = None
        if not any(r["requested_on"] for r in rows):
            for day in daily.values():
                day["requested"] = None
    if no_arrival_source:
        for day in days.values():
            for key in ("received", "expected", "inferred_expected", "ready", *source_keys):
                if key in day:
                    day[key] = None
        undated["received"], outside["received"] = None, None
        for key in amounts:
            amounts[key] = None
        possible = None
        unknown_skus = []
        no_eta_reasons = {}
        this_week_sources = dict.fromkeys(source_keys)
        next_week.update(dict.fromkeys(("new_submissions", *source_keys)))
    for day in following:
        day["total"] = day["ready"]
    gap = max(0, target - possible) if target is not None and possible is not None else None
    if possible is None:
        headline = f"本周已核实提交 {submitted} 个 SKU，到货数据待核实"
    else:
        headline = f"本周已核实提交 {submitted} 个 SKU，按已知货源到周日可累计提交约 {possible} 个"
    if gap is not None:
        headline += f"，距周目标差 {gap} 个" if gap else "，预计可覆盖周目标"
    missing_note = ""
    if no_eta_reasons:
        detail = "、".join(f"{TRACE_REASON_LABELS[key]} {n} 个" for key, n in sorted(no_eta_reasons.items()))
        missing_note = f"尚无可用交期的 SKU 中，{detail}。"
    return {
        **amounts, "week_start": start.isoformat(), "week_end": end.isoformat(), "as_of": today.isoformat(),
        "buffer_days": 1, "daily": list(daily.values()), "undated": undated, "outside": outside,
        "unknown_skus": unknown_skus, "submitted": submitted, "possible_total": possible, "target": target,
        "this_week_sources": this_week_sources, "next_week": next_week,
        "no_eta_reasons": no_eta_reasons, "no_eta_note": missing_note,
        "gap": gap, "headline": headline,
        "note": ("按本周开品的 SKU 去重，实际提交以可核日期为准，也计先提图后采购的商品。"
                 "有作图主档、尚未提图的商品按实际或预计到货后留1个自然日准备。采购交期优先，未填交期时单列物流轨迹推算。"
                 "运单签收仍需核实入库。采购交期已过仍未实收的商品保留催办，即使还有新的物流估计也不改排期。"
                 "按可提日期分别排入本周或下周，已经能提的商品列在今天。无可用交期、逾期未收和未下单的商品不计入两周排期。"
                 "未定日期和早于开品或超出本周实绩窗口的事件单列。周目标与这批已知货源比较。" + missing_note),
    }
