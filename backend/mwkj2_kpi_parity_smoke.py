from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main  # noqa: E402
from auth.dependencies import get_current_active_user, require_admin  # noqa: E402


@dataclass(frozen=True)
class KpiCheck:
    kind: str
    path: str
    other_path: Optional[str] = None
    fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class KpiCase:
    module: str
    label: str
    path: str
    checks: tuple[KpiCheck, ...]


CORE_START = "2026-05-01%2000:00:00"
CORE_END = "2026-05-31%2023:59:59"

KPI_CASES: tuple[KpiCase, ...] = (
    KpiCase(
        module="inventory",
        label="inventory overview current totals",
        path="/api/inventory-overview",
        checks=(
            KpiCheck("numeric", "totalInventory"),
            KpiCheck("numeric", "inboundInventory"),
            KpiCheck("numeric", "newProductCount"),
            KpiCheck("numeric", "avgDailySales"),
            KpiCheck("nonnegative", "totalInventory"),
            KpiCheck("nonnegative", "inboundInventory"),
            KpiCheck("positive", "totalInventory"),
            KpiCheck("gte", "totalInventory", "inboundInventory"),
        ),
    ),
    KpiCase(
        module="bi",
        label="business cockpit May GMV by shop",
        path=f"/api/gmv-by-group?startDate={CORE_START}&endDate={CORE_END}&dimension=shop",
        checks=(
            KpiCheck("nonempty_list", "$"),
            KpiCheck("list_item_fields", "$", fields=("name", "value")),
            KpiCheck("list_item_numeric", "$", fields=("value",)),
            KpiCheck("list_item_positive", "$", fields=("value",)),
        ),
    ),
    KpiCase(
        module="ads_overview",
        label="ads overview fixed range summary",
        path="/api/ads-overview/summary?start=2026-06-01&end=2026-06-02",
        checks=(
            KpiCheck("required", "range.start"),
            KpiCheck("required", "range.end"),
            KpiCheck("numeric", "yesterday.cost"),
            KpiCheck("numeric", "yesterday.sales"),
            KpiCheck("numeric", "yesterday.orders"),
            KpiCheck("numeric", "yesterday.impressions"),
            KpiCheck("numeric", "yesterday.clicks"),
            KpiCheck("numeric", "yesterday.tcos"),
            KpiCheck("numeric", "baseline_7d.tcos"),
            KpiCheck("nonnegative", "yesterday.cost"),
            KpiCheck("nonnegative", "yesterday.sales"),
            KpiCheck("nonnegative", "yesterday.tcos"),
            KpiCheck("positive", "yesterday.sales"),
        ),
    ),
    KpiCase(
        module="merchandising",
        label="merchandising listing count",
        path="/api/listing-count?group_type=all",
        checks=(
            KpiCheck("numeric", "count"),
            KpiCheck("nonnegative", "count"),
            KpiCheck("positive", "count"),
            KpiCheck("required", "type"),
        ),
    ),
    KpiCase(
        module="merchandising",
        label="merchandising May target",
        path="/api/merchandising-target?year=2026&month=5",
        checks=(
            KpiCheck("numeric", "monthTarget"),
            KpiCheck("numeric", "monthActual"),
            KpiCheck("numeric", "yearTarget"),
            KpiCheck("numeric", "yearActual"),
            KpiCheck("nonnegative", "monthActual"),
            KpiCheck("nonnegative", "yearActual"),
            KpiCheck("positive", "monthActual"),
        ),
    ),
    KpiCase(
        module="person",
        label="person May GMV by person",
        path=f"/api/gmv-by-group?startDate={CORE_START}&endDate={CORE_END}&dimension=person",
        checks=(
            KpiCheck("nonempty_list", "$"),
            KpiCheck("list_item_fields", "$", fields=("name", "value")),
            KpiCheck("list_item_numeric", "$", fields=("value",)),
            KpiCheck("list_item_positive", "$", fields=("value",)),
        ),
    ),
)


def _fake_admin_user():
    return SimpleNamespace(
        id=1,
        username="admin",
        full_name="Admin",
        hashed_password="",
        is_active=True,
        role=SimpleNamespace(code="admin", name="admin"),
    )


def _value_at(payload: Any, path: str) -> Any:
    if path == "$":
        return payload
    value = payload
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        else:
            raise KeyError(path)
    return value


def _to_number(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("bool is not a KPI number")
    if value is None or value == "":
        raise ValueError("empty value is not a KPI number")
    return float(value)


def _validate_case(case: KpiCase, payload: Any) -> List[str]:
    failures: List[str] = []
    for check in case.checks:
        try:
            value = _value_at(payload, check.path)
            if check.kind == "required":
                if value is None or value == "":
                    failures.append(f"{check.path} is empty")
            elif check.kind == "numeric":
                _to_number(value)
            elif check.kind == "nonnegative":
                if _to_number(value) < 0:
                    failures.append(f"{check.path} is negative: {value}")
            elif check.kind == "positive":
                if _to_number(value) <= 0:
                    failures.append(f"{check.path} is not positive: {value}")
            elif check.kind == "gte":
                other = _value_at(payload, check.other_path or "")
                if _to_number(value) < _to_number(other):
                    failures.append(f"{check.path}={value} is less than {check.other_path}={other}")
            elif check.kind == "nonempty_list":
                if not isinstance(value, list) or not value:
                    failures.append(f"{check.path} is not a non-empty list")
            elif check.kind == "list_item_fields":
                if not isinstance(value, list) or not value:
                    failures.append(f"{check.path} has no list item to inspect")
                else:
                    first = value[0]
                    missing = [field for field in check.fields if not isinstance(first, dict) or field not in first]
                    if missing:
                        failures.append(f"{check.path}[0] missing fields {missing}")
            elif check.kind == "list_item_numeric":
                if not isinstance(value, list) or not value:
                    failures.append(f"{check.path} has no list item to inspect")
                else:
                    first = value[0]
                    for field in check.fields:
                        if not isinstance(first, dict) or field not in first:
                            failures.append(f"{check.path}[0] missing numeric field {field}")
                        else:
                            _to_number(first[field])
            elif check.kind == "list_item_positive":
                if not isinstance(value, list) or not value:
                    failures.append(f"{check.path} has no list item to inspect")
                else:
                    first = value[0]
                    for field in check.fields:
                        if not isinstance(first, dict) or field not in first:
                            failures.append(f"{check.path}[0] missing positive field {field}")
                        elif _to_number(first[field]) <= 0:
                            failures.append(f"{check.path}[0].{field} is not positive: {first[field]}")
            else:
                failures.append(f"unknown check kind {check.kind!r}")
        except (KeyError, TypeError, ValueError) as exc:
            failures.append(f"{check.kind} {check.path}: {exc}")
    return failures


def _brief_payload(payload: Any) -> Dict[str, Any]:
    if isinstance(payload, list):
        return {"items": len(payload), "first": payload[0] if payload else None}
    if isinstance(payload, dict):
        return {key: payload.get(key) for key in list(payload.keys())[:6]}
    return {"value": payload}


def _run_cases(client: TestClient, cases: Sequence[KpiCase]) -> List[str]:
    failures: List[str] = []
    for case in cases:
        response = client.get(case.path)
        if response.status_code != 200:
            failures.append(f"{case.module}/{case.label}: HTTP {response.status_code} {response.text[:240]}")
            continue
        payload = response.json()
        case_failures = _validate_case(case, payload)
        print(f"  KPI_CASE {case.module} {case.label} OK_SAMPLE {_brief_payload(payload)}")
        for failure in case_failures:
            failures.append(f"{case.module}/{case.label}: {failure}")
    return failures


def run_kpi_parity_smoke() -> None:
    admin = _fake_admin_user()
    main.app.dependency_overrides[get_current_active_user] = lambda: admin
    main.app.dependency_overrides[require_admin] = lambda: admin

    client = TestClient(main.app, raise_server_exceptions=False)
    failures = _run_cases(client, KPI_CASES)
    modules = sorted({case.module for case in KPI_CASES})

    print(f"MWKJ2_KPI_PARITY_MODULES {modules}")
    print(f"MWKJ2_KPI_PARITY_CASES {len(KPI_CASES)}")
    print(f"MWKJ2_KPI_PARITY_FAILED {len(failures)}")
    for failure in failures[:30]:
        print(f"  KPI_FAIL {failure}")
    if failures:
        raise SystemExit(f"MWKJ2_KPI_PARITY_SMOKE_FAILED: {len(failures)} failures")
    print("MWKJ2_KPI_PARITY_SMOKE_OK")


if __name__ == "__main__":
    run_kpi_parity_smoke()
