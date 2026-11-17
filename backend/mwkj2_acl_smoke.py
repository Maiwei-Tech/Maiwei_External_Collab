from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main  # noqa: E402
from auth.dependencies import get_current_active_user, require_admin  # noqa: E402


JsonCheck = Callable[[Any], bool]


@dataclass(frozen=True)
class AclCase:
    path: str
    description: str
    check: JsonCheck


def _fake_no_store_user():
    return SimpleNamespace(
        id=-424242,
        username="acl_smoke",
        full_name="ACL Smoke",
        hashed_password="",
        is_active=True,
        role=SimpleNamespace(code="operator", name="operator"),
        departments=[],
        department_id=None,
    )


def _num(value: Any) -> float:
    if value in (None, ""):
        return 0.0
    try:
        return float(str(value).replace(",", ""))
    except Exception:
        return 999999999.0


def _all_zero(payload: Dict[str, Any], keys: List[str]) -> bool:
    return all(_num(payload.get(key)) == 0 for key in keys)


def _empty_items(payload: Dict[str, Any], key: str = "items") -> bool:
    return isinstance(payload.get(key), list) and len(payload.get(key)) == 0


def _empty_data(payload: Dict[str, Any]) -> bool:
    return payload.get("total", 0) == 0 and isinstance(payload.get("data"), list) and not payload["data"]


def _auth_operator(payload: Dict[str, Any]) -> bool:
    return payload.get("role") == "operator" and payload.get("username") == "acl_smoke"


def _filter_options_empty_shops(payload: Dict[str, Any]) -> bool:
    return isinstance(payload.get("shops"), list) and not payload["shops"]


def _inventory_overview_empty(payload: Dict[str, Any]) -> bool:
    return _all_zero(
        payload,
        [
            "totalInventory",
            "inboundInventory",
            "newProductCount",
            "avgDailySales",
            "thisMonthCount",
            "lastMonthCount",
        ],
    )


def _rankings_empty(payload: Dict[str, Any]) -> bool:
    rankings = payload.get("rankings") or {}
    totals = payload.get("totals") or {}
    return all(isinstance(v, list) and not v for v in rankings.values()) and all(
        _num(v) == 0 for v in totals.values()
    )


def _ads_summary_empty(payload: Dict[str, Any]) -> bool:
    yesterday = payload.get("yesterday") or {}
    baseline = payload.get("baseline_7d") or {}
    keys = ["cost", "sales", "orders", "impressions", "clicks", "revenue", "profit", "tcos", "adsShopCount", "marginShopCount"]
    return _all_zero(yesterday, keys) and _all_zero(baseline, keys)


def _gmv_empty(payload: Dict[str, Any]) -> bool:
    return _all_zero(payload, ["totalSales", "gmvUsd", "gmvCny", "totalProfitCny"])


def _listing_empty(payload: Dict[str, Any]) -> bool:
    return _num(payload.get("count")) == 0 and _num(payload.get("inventory")) == 0


CASES: List[AclCase] = [
    AclCase("/api/auth/me", "legacy auth role maps non-admin to operator", _auth_operator),
    AclCase("/api/filter-options", "filter shops are empty for no-store user", _filter_options_empty_shops),
    AclCase("/api/inventory-overview", "inventory KPI empty", _inventory_overview_empty),
    AclCase("/api/fba-status", "FBA list empty", lambda p: isinstance(p, list) and not p),
    AclCase("/api/new-arrival-monitoring-today?group_type=ph", "new-arrival list empty", _empty_data),
    AclCase("/api/listing-count?group_type=ph", "listing count empty", _listing_empty),
    AclCase("/api/listing-count?group_type=ph&source=dpt", "DPT listing count empty", _listing_empty),
    AclCase("/api/gmv?group_type=ph", "GMV empty", _gmv_empty),
    AclCase("/api/gmv?group_type=ph&source=dpt", "DPT GMV empty", _gmv_empty),
    AclCase("/api/local-inventory?group_type=ph&source=dpt", "DPT local inventory hidden", lambda p: _num(p.get("inventory")) == 0),
    AclCase("/api/gmv-by-group?group_type=ph&startDate=2026-06-01&endDate=2026-06-07", "GMV group rows empty", lambda p: isinstance(p, list) and not p),
    AclCase("/api/yesterday-rankings?group_type=ph", "rankings empty", _rankings_empty),
    AclCase("/api/ads-overview/summary?group=all", "ads overview empty", _ads_summary_empty),
    AclCase("/api/ads-overview/shops?group=all", "ads shop list empty", lambda p: isinstance(p.get("shops"), list) and not p["shops"]),
    AclCase("/api/ad-bid-risk-products?group=all", "bid risk products empty", _empty_data),
    AclCase("/api/shop-sku-anomaly?merchandising=all", "shop SKU anomaly empty", lambda p: isinstance(p, list) and not p),
]


def run_acl_smoke() -> None:
    user = _fake_no_store_user()
    main.app.dependency_overrides[get_current_active_user] = lambda: user
    main.app.dependency_overrides[require_admin] = lambda: user
    client = TestClient(main.app, raise_server_exceptions=False)

    failures: List[str] = []
    for case in CASES:
        resp = client.get(case.path)
        if resp.status_code != 200:
            failures.append(f"{case.path}: status {resp.status_code} ({case.description}) {resp.text[:240]}")
            continue
        try:
            payload = resp.json()
        except Exception:
            failures.append(f"{case.path}: response is not JSON ({case.description})")
            continue
        if not case.check(payload):
            failures.append(f"{case.path}: ACL check failed ({case.description}) payload={str(payload)[:500]}")

    print(f"MWKJ2_ACL_CASES {len(CASES)}")
    print(f"MWKJ2_ACL_FAILED {len(failures)}")
    for failure in failures[:30]:
        print(f"  ACL_FAIL {failure}")
    if failures:
        raise SystemExit(f"MWKJ2_ACL_SMOKE_FAILED: {len(failures)} failures")
    print("MWKJ2_ACL_SMOKE_OK")


if __name__ == "__main__":
    run_acl_smoke()
