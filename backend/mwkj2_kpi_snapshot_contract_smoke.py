from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_kpi_snapshot_contract import (  # noqa: E402
    KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE,
    KPI_PROFIT_LATEST_KNOWN_ACTUAL,
    KPI_PROFIT_RE_SIGN_CASE_ID,
    KPI_PROFIT_SNAPSHOT_DELTA,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS,
    SNAPSHOT_CASES,
    snapshot_case_by_name,
)


def run_kpi_snapshot_contract_smoke() -> None:
    profit_case = snapshot_case_by_name(KPI_PROFIT_RE_SIGN_CASE_ID)
    checks = {
        "snapshot_case_count": len(SNAPSHOT_CASES) == 6,
        "profit_case_endpoint": profit_case.path
        == "/api/profit-by-group?startDate=2026-05-01%2000:00:00&endDate=2026-05-31%2023:59:59&dimension=shop",
        "profit_case_expected": profit_case.expected == 1331761.84,
        "profit_case_tolerance": profit_case.tolerance == 1.0,
        "latest_actual": KPI_PROFIT_LATEST_KNOWN_ACTUAL == 1331761.84,
        "latest_delta": KPI_PROFIT_SNAPSHOT_DELTA == 0.0,
        "latest_gate": KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE["checks"] == 45
        and KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE["passed"] == 45
        and KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE["failed"] == []
        and KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE["kpiSnapshotFailedCases"]
        == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS),
        "re_sign_case_count": len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES) == 0,
        "re_sign_case_ids": list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS) == [],
    }
    for name, ok in checks.items():
        print(f"MWKJ2_KPI_SNAPSHOT_CONTRACT_CHECK {name} {str(ok).lower()}")
    if not all(checks.values()):
        raise SystemExit("MWKJ2_KPI_SNAPSHOT_CONTRACT_SMOKE_FAILED")
    print("MWKJ2_KPI_SNAPSHOT_CONTRACT_SMOKE_OK")


if __name__ == "__main__":
    run_kpi_snapshot_contract_smoke()
