from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_kpi_snapshot_contract import (  # noqa: E402
    KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE,
    KPI_PROFIT_LATEST_KNOWN_ACTUAL,
    KPI_PROFIT_RE_SIGN_CASE_ID,
    KPI_PROFIT_SNAPSHOT_CASE,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS,
)
from mwkj2_go_live_decision_manifest import KPI_DECISIONS  # noqa: E402

CASE_NAME = KPI_PROFIT_RE_SIGN_CASE_ID
PROFIT_ENDPOINT = KPI_PROFIT_SNAPSHOT_CASE.path
EXPLAIN_COMMAND = (
    r"C:\Users\Administrator\anaconda3\python.exe "
    r"backend\mwkj2_kpi_snapshot_explain.py"
)


PROFIT_CASE = KPI_PROFIT_SNAPSHOT_CASE


def _no_side_effects_fields() -> Dict[str, Any]:
    return {
        "readOnly": True,
        "legacyRunnerStarted": False,
        "externalWrites": {
            "scripts": False,
            "feishu": False,
            "amazonAds": False,
            "businessDb": False,
            "nas": False,
        },
    }


def _kpi_re_sign_cases() -> List[Dict[str, Any]]:
    return [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES]


def _number(value: Any) -> float:
    if isinstance(value, bool) or value is None or value == "":
        raise ValueError(f"not a numeric KPI value: {value!r}")
    return float(value)


def _round4(value: float) -> float:
    return round(float(value), 4)


def _round2(value: float) -> float:
    return round(float(value), 2)


def _contributors(payload: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "未分配")
        rows.append({"name": name, "value": _round2(_number(item.get("value")))})
    return rows


def build_variant_summary(
    variants: Iterable[Dict[str, Any]],
    *,
    expected: float | None = None,
) -> Dict[str, Any]:
    expected_value = float(PROFIT_CASE.expected if expected is None else expected)
    prepared: List[Dict[str, Any]] = []
    for item in variants:
        value = _round4(_number(item.get("value")))
        prepared.append(
            {
                "id": str(item.get("id") or "unknown"),
                "value": value,
                "deltaFromExpected": _round4(value - expected_value),
                "absDeltaFromExpected": _round4(abs(value - expected_value)),
                "notes": list(item.get("notes") or []),
            }
        )
    closest = min(
        prepared,
        key=lambda item: item["absDeltaFromExpected"],
        default=None,
    )
    closest_within_tolerance = bool(
        closest and closest["absDeltaFromExpected"] <= PROFIT_CASE.tolerance
    )
    return {
        "expected": _round4(expected_value),
        "variantCount": len(prepared),
        "closestToExpected": closest,
        "closestWithinTolerance": closest_within_tolerance,
        "status": (
            "tested-variant-matches-expected"
            if closest_within_tolerance
            else "no-tested-variant-matches-expected"
        ),
        "variants": prepared,
    }


def build_profit_snapshot_explain(
    payload: Any,
    *,
    expected: float | None = None,
    tolerance: float | None = None,
    top_limit: int = 12,
) -> Dict[str, Any]:
    if not isinstance(payload, list):
        raise TypeError("expected /api/profit-by-group list payload")
    case = PROFIT_CASE
    expected_value = float(case.expected if expected is None else expected)
    tolerance_value = float(case.tolerance if tolerance is None else tolerance)
    contributors = _contributors(payload)
    actual = _round4(sum(item["value"] for item in contributors))
    delta = _round4(actual - expected_value)
    status = (
        "matches-signed-snapshot"
        if abs(delta) <= tolerance_value
        else "needs-re-sign-or-legacy-drift-investigation"
    )
    return {
        "case": case.name,
        "period": "2026-05",
        "endpoint": case.path,
        "extractor": case.extractor,
        "unit": case.unit,
        "actual": actual,
        "expected": _round4(expected_value),
        "delta": delta,
        "absDelta": _round4(abs(delta)),
        "tolerance": tolerance_value,
        "status": status,
        "contributorCount": len(contributors),
        "topContributors": sorted(
            contributors, key=lambda item: abs(item["value"]), reverse=True
        )[:top_limit],
        "negativeContributors": [
            item for item in contributors if item["value"] < 0
        ],
        "signoff": {
            "options": sorted(KPI_DECISIONS),
            "caseCount": len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES),
            "failedCaseIds": list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS),
            "failedCases": _kpi_re_sign_cases(),
            "recommendedNextAction": (
                "Use this endpoint breakdown and failedCases summary to decide whether "
                "the live KPI values should replace the signed snapshot baselines."
            ),
            "updateExpectedOnlyAfterApproval": True,
        },
        "commands": {
            "snapshot": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_kpi_snapshot_smoke.py",
            "explain": EXPLAIN_COMMAND,
        },
    }


def build_contract_profit_snapshot_explain() -> Dict[str, Any]:
    report = build_profit_snapshot_explain(
        [{"name": "latest-known-actual-total", "value": KPI_PROFIT_LATEST_KNOWN_ACTUAL}]
    )
    report["source"] = "latest-known-contract"
    report["liveDataQueried"] = False
    report["latestAuthorizedAllScope"] = dict(KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE)
    report["variantSummary"] = build_variant_summary(
        [
            {
                "id": "latest-authorized-full-gate-actual",
                "value": KPI_PROFIT_LATEST_KNOWN_ACTUAL,
                "notes": ["latest known actual captured in mwkj2_kpi_snapshot_contract.py"],
            }
        ]
    )
    return report


def build_live_profit_snapshot_explain(current_user: Any, db: Any) -> Dict[str, Any]:
    from mwkj2_api.index_bi_router import profit_by_group

    payload = profit_by_group(
        startDate="2026-05-01 00:00:00",
        endDate="2026-05-31 23:59:59",
        dimension="shop",
        current_user=current_user,
        db=db,
    )
    report = build_profit_snapshot_explain(payload)
    report["source"] = "live-route-c-endpoint"
    report["liveDataQueried"] = True
    report["latestAuthorizedAllScope"] = dict(KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE)
    report["variantSummary"] = _query_live_variants(report["actual"])
    return report


def build_kpi_snapshot_explain_packet(report: Dict[str, Any], *, live: bool) -> Dict[str, Any]:
    return {
        "ok": True,
        **_no_side_effects_fields(),
        "live": live,
        "case": report["case"],
        "caseCount": len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES),
        "failedCaseIds": list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS),
        "failedCases": _kpi_re_sign_cases(),
        "report": report,
        "detail": "Read-only KPI sign-off evidence. No snapshot expected value was updated.",
    }


def _sum_legacy_profit_rows(
    rows: Iterable[Dict[str, Any]],
    rate_map: Dict[int, Dict[int, Dict[str, Dict[str, float]]]],
    *,
    dimension: str | None,
    exclude_maiwei: bool,
) -> float:
    from mwkj2_api.index_bi_router import _aggregate_group_name, _convert_currency

    profit_map: Dict[str, float] = {}
    for row in rows:
        final_name = _aggregate_group_name(row.get("group_name"), dimension)
        year = int(row["year"])
        month = int(row["month"])
        currency = row.get("currency") or "CNY"
        if not ((rate_map.get(year) or {}).get(month)) and currency != "CNY":
            available_months = sorted((rate_map.get(year) or {}).keys())
            if available_months:
                month = available_months[-1]
        profit_map[final_name] = profit_map.get(final_name, 0.0) + _convert_currency(
            row.get("profit"), currency, "CNY", rate_map, year, month
        )
    return _round4(
        sum(value for name, value in profit_map.items() if not (exclude_maiwei and name == "迈为"))
    )


def _query_live_variants(endpoint_actual: float) -> Dict[str, Any]:
    from sqlalchemy import text

    from mwkj2_api.index_bi_router import _fetch_exchange_rates, _get_engine

    start = "2026-05-01 00:00:00"
    end = "2026-05-31 23:59:59"
    eng = _get_engine()
    with eng.connect() as conn:
        shop_rows = conn.execute(
            text(
                """
                SELECT m.shop as group_name, m.Currency as currency,
                       YEAR(m.datetime) as year, MONTH(m.datetime) as month,
                       SUM(m.Gross_profit) as profit
                FROM margin m LEFT JOIN amz_shop_list s ON m.sid = s.sid
                WHERE m.datetime >= :sd AND m.datetime <= :ed
                GROUP BY m.shop, currency, year, month
                """
            ),
            {"sd": start, "ed": end},
        ).mappings().all()
        group_rows = conn.execute(
            text(
                """
                SELECT m.`group` as group_name, m.Currency as currency,
                       YEAR(m.datetime) as year, MONTH(m.datetime) as month,
                       SUM(m.Gross_profit) as profit
                FROM margin m LEFT JOIN amz_shop_list s ON m.sid = s.sid
                WHERE m.datetime >= :sd AND m.datetime <= :ed
                GROUP BY m.`group`, currency, year, month
                """
            ),
            {"sd": start, "ed": end},
        ).mappings().all()
        rate_map = _fetch_exchange_rates(conn, [2026])

    shop_dicts = [dict(row) for row in shop_rows]
    group_dicts = [dict(row) for row in group_rows]
    return build_variant_summary(
        [
            {
                "id": "route-c-endpoint",
                "value": endpoint_actual,
                "notes": ["TestClient /api/profit-by-group dimension=shop sum_list_value"],
            },
            {
                "id": "legacy-direct-sql-shop-excluding-maiwei",
                "value": _sum_legacy_profit_rows(
                    shop_dicts,
                    rate_map,
                    dimension="shop",
                    exclude_maiwei=True,
                ),
                "notes": ["old routes.js /profit-by-group shape, dimension=shop, filter name != 迈为"],
            },
            {
                "id": "legacy-direct-sql-shop-including-maiwei",
                "value": _sum_legacy_profit_rows(
                    shop_dicts,
                    rate_map,
                    dimension="shop",
                    exclude_maiwei=False,
                ),
                "notes": ["same SQL but without the old final filter name != 迈为"],
            },
            {
                "id": "legacy-direct-sql-group-excluding-maiwei",
                "value": _sum_legacy_profit_rows(
                    group_dicts,
                    rate_map,
                    dimension=None,
                    exclude_maiwei=True,
                ),
                "notes": ["old default group dimension, filter name != 迈为"],
            },
            {
                "id": "legacy-direct-sql-group-including-maiwei",
                "value": _sum_legacy_profit_rows(
                    group_dicts,
                    rate_map,
                    dimension=None,
                    exclude_maiwei=False,
                ),
                "notes": ["old default group dimension, no 迈为 filter"],
            },
        ]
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


def run_live_explain() -> None:
    from fastapi.testclient import TestClient

    import main
    from auth.dependencies import get_current_active_user, require_admin

    admin = _fake_admin_user()
    main.app.dependency_overrides[get_current_active_user] = lambda: admin
    main.app.dependency_overrides[require_admin] = lambda: admin

    case = PROFIT_CASE
    client = TestClient(main.app, raise_server_exceptions=False)
    response = client.get(case.path)
    print(f"MWKJ2_KPI_SNAPSHOT_EXPLAIN_STATUS {response.status_code}")
    if response.status_code != 200:
        raise SystemExit(
            f"MWKJ2_KPI_SNAPSHOT_EXPLAIN_HTTP_FAILED {response.status_code}: "
            f"{response.text[:240]}"
        )
    report = build_profit_snapshot_explain(response.json())
    report["variantSummary"] = _query_live_variants(report["actual"])
    print("MWKJ2_KPI_SNAPSHOT_EXPLAIN_BEGIN")
    print(
        json.dumps(
            build_kpi_snapshot_explain_packet(report, live=True),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    print("MWKJ2_KPI_SNAPSHOT_EXPLAIN_END")


if __name__ == "__main__":
    run_live_explain()
