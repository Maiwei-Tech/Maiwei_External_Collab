"""Artwork quantity stays physical; performance uses a frozen, server-owned rate."""
from __future__ import annotations

import json
from decimal import Decimal

from listing.constants import biz_line_of


DELIVERABLE_LABELS = {"standard": "普通套图", "aplus": "普通 A+", "premium_aplus": "高级 A+"}
FACTORS = {
    "puhuo": {"standard": 1, "aplus": 8, "premium_aplus": 10},
    "jingpu": {"standard": 1, "aplus": 1, "premium_aplus": 1.5},
}


def make_workload(sku, deliverable_type):
    if deliverable_type not in DELIVERABLE_LABELS:
        raise ValueError("作图类型须为普通套图、普通 A+ 或高级 A+")
    line = biz_line_of(sku)
    return {"version": 1, "deliverableType": deliverable_type,
            "businessLine": line, "factor": FACTORS[line][deliverable_type]}


def workload_from_source(source):
    if isinstance(source, str):
        source = json.loads(source) if source else {}
    return dict(source["artwork_workload"]) if isinstance(source, dict) and source.get("artwork_workload") else None


def performance_sets(actual, workload=None):
    return float(Decimal(str(actual or 0)) * Decimal(str((workload or {}).get("factor", 1))))


def public_workload(source, actual_sets=None):
    workload = workload_from_source(source)
    if workload is None:
        return None
    if actual_sets is not None:
        workload.update(actualSets=float(actual_sets), performanceSets=performance_sets(actual_sets, workload))
    return workload


def factor_sql(task_alias="t"):
    
    return (f"COALESCE(CAST(JSON_EXTRACT({task_alias}.source_json, "
            "'$.artwork_workload.factor') AS DECIMAL(6,2)), 1)")


def group_factor_sql(group_alias="g"):
    
    return (f"COALESCE((SELECT {factor_sql('workload_t')} "
            "FROM listing_artwork_group_members workload_m "
            "JOIN listing_artwork_tasks workload_t ON workload_t.sku = workload_m.sku "
            f"WHERE workload_m.group_id = {group_alias}.id "
            "ORDER BY workload_m.sort_order, workload_m.sku LIMIT 1), 1)")
