from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from typing import List


ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
SCHEDULER_PATH = BACKEND_DIR / "scheduler.py"
MAIN_PATH = BACKEND_DIR / "main.py"

ALLOWED_SCHEDULER_JOB_IDS = {"scheduler_settings_reload", "todo_daily_digest"}
PROHIBITED_MAIN_FRAGMENTS = (
    "scheduler.add_job",
    "maiweiautoSP",
    "run_daily_new_arrival",
    "run_weekly_analyzer",
    "ad_low_stock_pause",
    "new_arrival_bid_adjust",
    "stock_force_pause",
    "negative_auto",
    "Amazon Ads",
    "amazon_ads_write",
    "nas_auth_ensure",
)


@dataclass(frozen=True)
class SchedulerSafetyReport:
    scheduler_job_ids: List[str]
    unexpected_scheduler_job_ids: List[str]
    mwkj2_real_execution_references: List[str]
    registry_real_execution_enabled: List[str]


class _AddJobVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.job_ids: List[str] = []

    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        if isinstance(node.func, ast.Attribute) and node.func.attr == "add_job":
            for keyword in node.keywords:
                if keyword.arg == "id" and isinstance(keyword.value, ast.Constant):
                    value = keyword.value.value
                    if isinstance(value, str):
                        self.job_ids.append(value)
        self.generic_visit(node)


def _extract_scheduler_job_ids() -> List[str]:
    tree = ast.parse(SCHEDULER_PATH.read_text(encoding="utf-8"))
    visitor = _AddJobVisitor()
    visitor.visit(tree)
    return sorted(visitor.job_ids)


def _find_main_real_execution_references() -> List[str]:
    findings: List[str] = []
    for line_number, line in enumerate(MAIN_PATH.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if any(fragment in stripped for fragment in PROHIBITED_MAIN_FRAGMENTS):
            findings.append(f"{MAIN_PATH.name}:{line_number}: {stripped}")
    return findings


def _find_registry_real_execution_enabled() -> List[str]:
    from mwkj2_tasks.registry import list_registry

    return sorted(
        item["name"]
        for item in list_registry()
        if item.get("portal_real_execution_enabled") is True
    )


def inspect_scheduler_safety() -> SchedulerSafetyReport:
    scheduler_job_ids = _extract_scheduler_job_ids()
    unexpected_scheduler_job_ids = [
        job_id for job_id in scheduler_job_ids if job_id not in ALLOWED_SCHEDULER_JOB_IDS
    ]
    return SchedulerSafetyReport(
        scheduler_job_ids=scheduler_job_ids,
        unexpected_scheduler_job_ids=unexpected_scheduler_job_ids,
        mwkj2_real_execution_references=_find_main_real_execution_references(),
        registry_real_execution_enabled=_find_registry_real_execution_enabled(),
    )


def run_scheduler_safety_smoke() -> None:
    report = inspect_scheduler_safety()
    print(f"MWKJ2_SCHEDULER_JOB_IDS {report.scheduler_job_ids}")
    print(f"MWKJ2_SCHEDULER_UNEXPECTED_JOB_IDS {report.unexpected_scheduler_job_ids}")
    print(f"MWKJ2_MAIN_REAL_EXECUTION_REFERENCES {len(report.mwkj2_real_execution_references)}")
    for finding in report.mwkj2_real_execution_references[:20]:
        print(f"  REAL_EXECUTION_REF {finding}")
    print(f"MWKJ2_REGISTRY_REAL_EXECUTION_ENABLED {report.registry_real_execution_enabled}")

    if (
        report.unexpected_scheduler_job_ids
        or report.mwkj2_real_execution_references
        or report.registry_real_execution_enabled
    ):
        raise SystemExit("MWKJ2_SCHEDULER_SAFETY_FAILED")
    print("MWKJ2_SCHEDULER_SAFETY_SMOKE_OK")


if __name__ == "__main__":
    run_scheduler_safety_smoke()
