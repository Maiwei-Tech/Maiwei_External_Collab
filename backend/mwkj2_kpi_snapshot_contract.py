from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SnapshotCase:
    name: str
    path: str
    extractor: str
    expected: float
    tolerance: float
    unit: str


KPI_PROFIT_RE_SIGN_CASE_ID = "bi.may_2026_profit_cny"

MAY_START = "2026-05-01%2000:00:00"
MAY_END = "2026-05-31%2023:59:59"

SNAPSHOT_CASES: tuple[SnapshotCase, ...] = (
    SnapshotCase(
        name="bi.may_2026_gmv_usd",
        path=f"/api/gmv-by-group?startDate={MAY_START}&endDate={MAY_END}&dimension=shop",
        extractor="sum_list_value",
        expected=1318127.16,
        tolerance=0.1,
        unit="USD",
    ),
    SnapshotCase(
        name="bi.may_2026_sales_units",
        path=f"/api/sales-volume-by-group?startDate={MAY_START}&endDate={MAY_END}&dimension=shop",
        extractor="sum_list_value",
        expected=97065,
        tolerance=0.0,
        unit="units",
    ),
    SnapshotCase(
        name=KPI_PROFIT_RE_SIGN_CASE_ID,
        path=f"/api/profit-by-group?startDate={MAY_START}&endDate={MAY_END}&dimension=shop",
        extractor="sum_list_value",
        expected=1331761.84,
        tolerance=1.0,
        unit="CNY",
    ),
    SnapshotCase(
        name="ads.jun_02_2026_cost_usd",
        path="/api/ads-overview/summary?start=2026-06-02&end=2026-06-02",
        extractor="field:yesterday.cost",
        expected=2109.6819,
        tolerance=0.05,
        unit="USD",
    ),
    SnapshotCase(
        name="ads.jun_02_2026_sales_usd",
        path="/api/ads-overview/summary?start=2026-06-02&end=2026-06-02",
        extractor="field:yesterday.sales",
        expected=8619.0222,
        tolerance=0.05,
        unit="USD",
    ),
    SnapshotCase(
        name="ads.jun_02_2026_orders",
        path="/api/ads-overview/summary?start=2026-06-02&end=2026-06-02",
        extractor="field:yesterday.orders",
        expected=761,
        tolerance=0.0,
        unit="orders",
    ),
)


def snapshot_case_by_name(name: str) -> SnapshotCase:
    for case in SNAPSHOT_CASES:
        if case.name == name:
            return case
    raise KeyError(name)


KPI_PROFIT_SNAPSHOT_CASE = snapshot_case_by_name(KPI_PROFIT_RE_SIGN_CASE_ID)
KPI_SNAPSHOT_LATEST_KNOWN_ACTUALS: dict[str, float] = {
    "bi.may_2026_profit_cny": 1331761.84,
    "ads.jun_02_2026_sales_usd": 8619.0222,
    "ads.jun_02_2026_orders": 761.0,
}


def _latest_delta(case_name: str) -> float:
    case = snapshot_case_by_name(case_name)
    actual = KPI_SNAPSHOT_LATEST_KNOWN_ACTUALS[case_name]
    return round(abs(actual - case.expected), 4)


def _build_re_sign_case(case_name: str) -> dict[str, Any]:
    case = snapshot_case_by_name(case_name)
    actual = KPI_SNAPSHOT_LATEST_KNOWN_ACTUALS[case_name]
    return {
        "case": case.name,
        "period": "2026-05" if case.name.startswith("bi.") else "2026-06-02",
        "endpoint": case.path,
        "extractor": case.extractor,
        "signedExpected": case.expected,
        "latestKnownActual": actual,
        "delta": _latest_delta(case_name),
        "unit": case.unit,
        "tolerance": case.tolerance,
    }


KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS: tuple[str, ...] = tuple(
    case_name
    for case_name in KPI_SNAPSHOT_LATEST_KNOWN_ACTUALS
    if _latest_delta(case_name) > snapshot_case_by_name(case_name).tolerance
)
KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES: tuple[dict[str, Any], ...] = tuple(
    _build_re_sign_case(case_name) for case_name in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS
)
KPI_PROFIT_LATEST_KNOWN_ACTUAL = KPI_SNAPSHOT_LATEST_KNOWN_ACTUALS[KPI_PROFIT_RE_SIGN_CASE_ID]
KPI_PROFIT_SNAPSHOT_DELTA = _latest_delta(KPI_PROFIT_RE_SIGN_CASE_ID)
KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE: dict[str, Any] = {
    "checks": 45,
    "passed": 45,
    "failed": [],
    "kpiSnapshotFailedCases": list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS),
}
