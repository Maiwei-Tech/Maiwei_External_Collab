from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_tasks.registry import cutover_readiness_report, list_registry  # noqa: E402
from mwkj2_tasks.wrapper_plan import wrapper_implementation_readiness_report  # noqa: E402


def run_cutover_readiness_smoke() -> None:
    registry = list_registry()
    report = cutover_readiness_report(registry)
    wrapper_report = wrapper_implementation_readiness_report(registry)
    summary = report["summary"]
    print(f"MWKJ2_CUTOVER_READINESS_TOTAL {summary['total']}")
    print(f"MWKJ2_CUTOVER_READINESS_DRY_RUN_AVAILABLE {summary['dry_run_available']}")
    print(f"MWKJ2_CUTOVER_READINESS_SAFE_NOW {report['safe_now']['count']}")
    print(f"MWKJ2_CUTOVER_READINESS_REQUIRES_DECISION {report['requires_decision']['count']}")
    print(f"MWKJ2_CUTOVER_READINESS_BLOCKED_REAL {report['blocked_real_execution']['count']}")
    print(f"MWKJ2_WRAPPER_READY {wrapper_report['ready']['count']}")
    print(f"MWKJ2_WRAPPER_RETIRED {wrapper_report['retired']['count']}")
    print(f"MWKJ2_WRAPPER_UNRESOLVED {wrapper_report['unresolved']['count']}")

    errors: list[str] = []
    if summary["total"] < 30:
        errors.append(f"registry too small: {summary['total']}")
    if summary["dry_run_available"] != summary["total"]:
        errors.append("not every registry item exposes portal dry-run recording")
    if summary["real_execution_enabled"] != 0:
        errors.append("portal real execution is enabled for at least one item")
    if report["blocked_real_execution"]["count"] != summary["total"]:
        errors.append("real execution is not blocked for every registry item")
    if any(str(name).startswith("sp.") for name in report["safe_now"]["names"]):
        errors.append("retired SP console capability is still present in safe_now")
    if "A92BidBoostScheduler" not in report["requires_decision"]["names"]:
        errors.append("Amazon Ads scheduler is missing from requires_decision")
    if report["requires_decision"]["risk_counts"].get("amazon_ads_write", 0) <= 0:
        errors.append("requires_decision does not include Amazon Ads write risk")
    if wrapper_report["summary"]["total"] != summary["total"]:
        errors.append("wrapper readiness does not cover every registry item")
    if wrapper_report["retired"]["count"] != 1:
        errors.append(f"unexpected wrapper retired count: {wrapper_report['retired']['count']}")
    if "每日美工图片同步" not in wrapper_report["retired"]["names"]:
        errors.append("artwork image sync task is not surfaced as retired")
    if wrapper_report["unresolved"]["count"] != 0:
        errors.append(f"unexpected wrapper unresolved count: {wrapper_report['unresolved']['count']}")
    if "A92BidBoostScheduler" not in wrapper_report["ready"]["names"]:
        errors.append("A92 wrapper readiness is not ready after legacy runner resolution")

    for error in errors:
        print(f"  READINESS_FAIL {error}")
    if errors:
        raise SystemExit("MWKJ2_CUTOVER_READINESS_SMOKE_FAILED")
    print("MWKJ2_CUTOVER_READINESS_SMOKE_OK")


if __name__ == "__main__":
    run_cutover_readiness_smoke()
