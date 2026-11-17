from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_kpi_snapshot_explain import (  # noqa: E402
    build_kpi_snapshot_explain_packet,
    build_profit_snapshot_explain,
    build_variant_summary,
)
from mwkj2_go_live_decision_manifest import KPI_DECISIONS  # noqa: E402
from mwkj2_kpi_snapshot_contract import (  # noqa: E402
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS,
)


def run_explain_smoke() -> None:
    report = build_profit_snapshot_explain(
        [
            {"name": "DEMO-F916-UK", "value": 1000.25},
            {"name": "DEMO-48A8-DE", "value": -50.25},
            {"name": "DEMO-1360-FR", "value": "10"},
        ],
        expected=960.0,
        tolerance=0.1,
    )
    checks = {
        "case": report["case"] == "bi.may_2026_profit_cny",
        "endpoint": report["endpoint"].startswith("/api/profit-by-group?"),
        "extractor": report["extractor"] == "sum_list_value",
        "actual": report["actual"] == 960.0,
        "delta": report["delta"] == 0.0,
        "status": report["status"] == "matches-signed-snapshot",
        "contributors_sorted": [item["name"] for item in report["topContributors"][:2]]
        == ["DEMO-F916-UK", "DEMO-48A8-DE"],
        "negative_contributors": report["negativeContributors"] == [
            {"name": "DEMO-48A8-DE", "value": -50.25}
        ],
        "signoff_options": set(report["signoff"]["options"]) == KPI_DECISIONS,
    }
    variants = build_variant_summary(
        [
            {"id": "route-c-endpoint", "value": 960.0, "notes": ["current endpoint"]},
            {"id": "include-maiwei", "value": 1110.0, "notes": ["adds excluded shop"]},
        ],
        expected=1110.0,
    )
    packet = build_kpi_snapshot_explain_packet(report, live=False)
    checks.update(
        {
            "packet_no_side_effects": packet["readOnly"] is True
            and packet["legacyRunnerStarted"] is False
            and packet["externalWrites"]["scripts"] is False
            and packet["externalWrites"]["feishu"] is False
            and packet["externalWrites"]["amazonAds"] is False
            and packet["externalWrites"]["businessDb"] is False
            and packet["externalWrites"]["nas"] is False
            and packet["report"] is report,
            "packet_failed_cases": packet["caseCount"] == 0
            and packet["failedCaseIds"] == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
            and packet["failedCases"] == [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES],
            "report_signoff_failed_cases": report["signoff"]["caseCount"] == 0
            and report["signoff"]["failedCaseIds"] == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
            and report["signoff"]["failedCases"]
            == [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES],
            "variant_summary_count": variants["variantCount"] == 2,
            "variant_best_match": variants["closestToExpected"]["id"] == "include-maiwei",
            "variant_deltas": variants["variants"][0]["deltaFromExpected"] == -150.0,
            "variant_match_status": variants["status"] == "tested-variant-matches-expected",
        }
    )
    for name, ok in checks.items():
        print(f"MWKJ2_KPI_SNAPSHOT_EXPLAIN_CHECK {name} {str(ok).lower()}")
    if not all(checks.values()):
        raise SystemExit("MWKJ2_KPI_SNAPSHOT_EXPLAIN_SMOKE_FAILED")
    print("MWKJ2_KPI_SNAPSHOT_EXPLAIN_SMOKE_OK")


if __name__ == "__main__":
    run_explain_smoke()
