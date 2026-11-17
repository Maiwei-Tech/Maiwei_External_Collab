from __future__ import annotations

import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Iterable, List, Sequence


BACKEND_DIR = Path(__file__).resolve().parent

sys.path.insert(0, str(BACKEND_DIR))

from mwkj2_api.scheduler_router import PM2_TASKS_REGISTRY, WINTASK_REGISTRY  # noqa: E402
from mwkj2_tasks.registry import (  # noqa: E402
    RISK_LABELS,
    cutover_checklist,
    list_registry,
    registry_summary,
)
from mwkj2_tasks.wrapper_plan import resolve_legacy_root  # noqa: E402


LEGACY_ROOT = resolve_legacy_root()


NAME_RE = re.compile(r"""name\s*:\s*["']([^"']+)["']""")
SPAWN_RUNNER_RE = re.compile(
    r"""spawnPythonCaptured\(\s*\[\s*["'](?P<fragment>scripts/[^"']+)["']""",
)
POWERSHELL_RUNNER_RE = re.compile(
    r"""runPowerShellTaskOnce\([^)]*?path\.join\(\s*__dirname\s*,(?P<parts>.*?)\)(?:\s*,[^)]*)?\s*\)""",
    re.DOTALL,
)
QUOTED_PART_RE = re.compile(r"""["']([^"']+)["']""")

EXPECTED_RUNNER_FRAGMENTS = {
    "A92BidBoostScheduler": "scripts/a92_bid_boost_exposed_no_conversion.py",
    "AnomalyScheduler": "scripts/anomaly_daily.py",
    "RecordBreakerScheduler": "scripts/record_breaker.py",
    "BusinessOverviewScheduler": "scripts/business_overview_daily.py",
    "FundAlertScheduler": "fund_alert.js",
    "AbaOpportunitiesScheduler": "scripts/aba_opportunities_daily.py",
    "OrphanNodeCleanupScheduler": "scripts/cleanup_orphan_nodes.py",
    "NasHealthCheckScheduler": "scripts/nas_auth_ensure.js",
    "AiAdviceScheduler": "scripts/ai_advice_daily.py",
    "NewArrivalCreateMorning": "maiweiautoSP/run_daily_new_arrival_create.ps1",
    "NewArrivalCreateNight": "maiweiautoSP/run_daily_new_arrival_create.ps1",
    "NewArrivalCreateNoon": "maiweiautoSP/run_daily_new_arrival_create.ps1",
    "NewArrivalBackfill": "maiweiautoSP/run_daily_new_arrival_backfill.ps1",
    "StockAlertDailyScheduler": "scripts/stock_alert_daily.py",
    "StockForcePauseDailyScheduler": "scripts/stock_force_pause_daily.py",
    "MarginStockPredictScheduler": "scripts/margin_stock_predict_daily.py",
    "BidRiskGuardScheduler": "scripts/bid_risk_guard_daily.py",
    "MonitorGapBackfillScheduler": "scripts/_backfill_monitor_from_listing.py",
    "AdLowStockPauseScheduler": "scripts/ad_low_stock_pause.py",
    "NewArrivalBidAdjustScheduler": "scripts/new_arrival_bid_adjust_daily.py",
    "AdStockRevivalScheduler": "scripts/ad_stock_revival_check.py",
    "NegativeAuto3dScheduler": "scripts/negative_auto_3d.py",
    "WeeklyAnalyzer": "maiweiautoSP/run_weekly_analyzer.ps1",
    "AutoPromoteScheduler": "scripts/_promote_auto_to_exact.py",
    "BackfillApplyDailyScheduler": "scripts/backfill_apply_monday.py",
    "DevTargetSyncScheduler": "scripts/fetch_dev_target_weekly.py",
    "MWKJ2_DailyBackup": "scripts/daily_backup.ps1",
    "MWKJ2_PM2_MorningCheck": "scripts/morning_self_check.js",
}
RETIRED_ECOSYSTEM_NAMES = {"mwkj2-sp"}


def _read_source(path: Path, failures: List[str]) -> str:
    if not path.exists():
        failures.append(f"missing legacy source file: {path}")
        return ""
    return path.read_text(encoding="utf-8", errors="ignore")


def _extract_const_array_names(path: Path, const_name: str, failures: List[str]) -> List[str]:
    text = _read_source(path, failures)
    if not text:
        return []
    match = re.search(
        rf"const\s+{re.escape(const_name)}\s*=\s*\[(?P<body>.*?)\]\s*;",
        text,
        re.DOTALL,
    )
    if not match:
        failures.append(f"{path.name}: could not find {const_name}")
        return []
    return NAME_RE.findall(match.group("body"))


def _extract_ecosystem_names(path: Path, failures: List[str]) -> List[str]:
    text = _read_source(path, failures)
    if not text:
        return []
    match = re.search(r"apps\s*:\s*\[(?P<body>.*?)\]\s*};", text, re.DOTALL)
    if not match:
        failures.append(f"{path.name}: could not find apps array")
        return []
    return NAME_RE.findall(match.group("body"))


def _normalize_runner_fragment(fragment: str) -> str:
    return fragment.strip().replace("\\", "/").lstrip("./")


def extract_routes_runner_fragments(routes_js_path: Path) -> List[str]:
    """Extract scheduler script runners from legacy routes.js without executing them."""
    if not routes_js_path.exists():
        return []
    text = routes_js_path.read_text(encoding="utf-8", errors="ignore")
    fragments: List[str] = []
    seen: set[str] = set()

    def add(fragment: str) -> None:
        normalized = _normalize_runner_fragment(fragment)
        if not normalized or normalized in seen:
            return
        seen.add(normalized)
        fragments.append(normalized)

    for match in SPAWN_RUNNER_RE.finditer(text):
        add(match.group("fragment"))

    for match in POWERSHELL_RUNNER_RE.finditer(text):
        parts = [_normalize_runner_fragment(part) for part in QUOTED_PART_RE.findall(match.group("parts"))]
        if not parts or not parts[-1].lower().endswith(".ps1"):
            continue
        add("/".join(part.strip("/") for part in parts if part))

    return sorted(fragments)


def _duplicates(values: Iterable[str]) -> List[str]:
    counts = Counter(values)
    return sorted(name for name, count in counts.items() if count > 1)


def _compare_names(label: str, source: Sequence[str], portal: Sequence[str], failures: List[str]) -> None:
    if _duplicates(source):
        failures.append(f"{label}: duplicate names in legacy source: {_duplicates(source)}")
    if _duplicates(portal):
        failures.append(f"{label}: duplicate names in portal registry source: {_duplicates(portal)}")
    missing = sorted(set(source) - set(portal))
    extra = sorted(set(portal) - set(source))
    if missing:
        failures.append(f"{label}: missing in portal: {missing}")
    if extra:
        failures.append(f"{label}: extra in portal: {extra}")


def _require_registry_item(
    registry_by_name: dict[str, dict],
    name: str,
    expected_source: str,
    failures: List[str],
) -> None:
    item = registry_by_name.get(name)
    if not item:
        failures.append(f"registry missing {name}")
        return
    if item.get("source") != expected_source:
        failures.append(f"{name}: expected source={expected_source}, got {item.get('source')}")


def _assert_runner_fragments(registry_by_name: dict[str, dict], failures: List[str]) -> None:
    for name, fragment in EXPECTED_RUNNER_FRAGMENTS.items():
        item = registry_by_name.get(name)
        if not item:
            failures.append(f"{name}: cannot check runner fragment because registry item is missing")
            continue
        legacy_runner = str(item.get("legacy_runner") or "").replace("\\", "/")
        if fragment not in legacy_runner:
            failures.append(f"{name}: legacy_runner does not include {fragment!r}: {item.get('legacy_runner')!r}")
        if "/" in fragment:
            path = LEGACY_ROOT / fragment.replace("/", os.sep)
            if not path.exists():
                failures.append(f"{name}: expected runner file does not exist: {path}")


def _assert_dynamic_runner_coverage(
    routes_js_path: Path,
    registry_by_name: dict[str, dict],
    failures: List[str],
) -> List[str]:
    fragments = extract_routes_runner_fragments(routes_js_path)
    if routes_js_path.exists() and not fragments:
        failures.append(f"{routes_js_path.name}: no scheduler runner fragments extracted")
        return fragments

    registry_runner_text = "\n".join(
        str(item.get("legacy_runner") or "").replace("\\", "/") for item in registry_by_name.values()
    )
    for fragment in fragments:
        if fragment not in registry_runner_text:
            failures.append(f"dynamic runner fragment missing from registry legacy_runner: {fragment}")
        path = routes_js_path.parent / fragment.replace("/", os.sep)
        if not path.exists():
            failures.append(f"dynamic runner file does not exist: {path}")
    return fragments


def run_task_registry_smoke() -> None:
    failures: List[str] = []

    routes_js = LEGACY_ROOT / "routes.js"
    ecosystem_js = LEGACY_ROOT / "ecosystem.config.js"
    legacy_pm2_names = _extract_const_array_names(routes_js, "PM2_TASKS_REGISTRY", failures)
    legacy_wintask_names = _extract_const_array_names(routes_js, "WINTASK_REGISTRY", failures)
    legacy_ecosystem_names = _extract_ecosystem_names(ecosystem_js, failures)

    portal_pm2_names = [item["name"] for item in PM2_TASKS_REGISTRY]
    portal_wintask_names = [item["name"] for item in WINTASK_REGISTRY]

    _compare_names("PM2_TASKS_REGISTRY", legacy_pm2_names, portal_pm2_names, failures)
    _compare_names("WINTASK_REGISTRY", legacy_wintask_names, portal_wintask_names, failures)

    registry = list_registry()
    registry_by_name = {item["name"]: item for item in registry}
    if len(registry_by_name) != len(registry):
        failures.append("registry contains duplicate item names")

    for name in legacy_pm2_names:
        _require_registry_item(registry_by_name, name, "pm2-scheduler", failures)
    for name in legacy_wintask_names:
        _require_registry_item(registry_by_name, name, "windows-task", failures)
    for name in legacy_ecosystem_names:
        if name in RETIRED_ECOSYSTEM_NAMES:
            continue
        _require_registry_item(registry_by_name, f"pm2.{name}", "pm2-process", failures)
    for name in RETIRED_ECOSYSTEM_NAMES:
        if f"pm2.{name}" in registry_by_name:
            failures.append(f"retired ecosystem app is still in portal registry: pm2.{name}")
    _assert_runner_fragments(registry_by_name, failures)
    dynamic_runner_fragments = _assert_dynamic_runner_coverage(routes_js, registry_by_name, failures)

    summary = registry_summary(registry)
    if summary.get("real_execution_enabled") != 0:
        failures.append(f"real execution summary is not zero: {summary.get('real_execution_enabled')}")

    for item in registry:
        name = item["name"]
        risks = item.get("risks") or []
        unknown_risks = sorted(risk for risk in risks if risk not in RISK_LABELS)
        if unknown_risks:
            failures.append(f"{name}: unknown risk tags {unknown_risks}")
        if item.get("portal_real_execution_enabled") is not False:
            failures.append(f"{name}: portal_real_execution_enabled is not false")
        if item.get("portal_dry_run_available") is not True:
            failures.append(f"{name}: portal_dry_run_available is not true")
        if {"feishu", "amazon_ads_write", "nas_write"}.intersection(risks):
            checklist = cutover_checklist(name)
            if checklist.get("requires_user_decision") is not True:
                failures.append(f"{name}: hazardous task does not require user decision")

    print(f"MWKJ2_TASK_REGISTRY_SOURCE {LEGACY_ROOT}")
    print(f"MWKJ2_TASK_REGISTRY_PM2_SOURCE {len(legacy_pm2_names)} PORTAL {len(portal_pm2_names)}")
    print(
        f"MWKJ2_TASK_REGISTRY_WINTASK_SOURCE {len(legacy_wintask_names)} "
        f"PORTAL {len(portal_wintask_names)}"
    )
    print(f"MWKJ2_TASK_REGISTRY_ECOSYSTEM_SOURCE {len(legacy_ecosystem_names)}")
    print(f"MWKJ2_TASK_REGISTRY_DYNAMIC_RUNNERS {len(dynamic_runner_fragments)}")
    print(f"MWKJ2_TASK_REGISTRY_TOTAL {summary.get('total')}")
    print(f"MWKJ2_TASK_REGISTRY_BY_SOURCE {summary.get('by_source')}")
    print(f"MWKJ2_TASK_REGISTRY_FAILED {len(failures)}")
    for failure in failures[:40]:
        print(f"  REGISTRY_FAIL {failure}")
    if failures:
        raise SystemExit(f"MWKJ2_TASK_REGISTRY_SMOKE_FAILED: {len(failures)} failures")
    print("MWKJ2_TASK_REGISTRY_SMOKE_OK")


if __name__ == "__main__":
    run_task_registry_smoke()
