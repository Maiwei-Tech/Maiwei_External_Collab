from __future__ import annotations

import argparse
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Sequence


ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class PrelaunchCheck:
    id: str
    label: str
    category: str
    command: tuple[str, ...]
    requires_db: bool = False


PRELAUNCH_CHECKS: tuple[PrelaunchCheck, ...] = (
    PrelaunchCheck(
        id="compile-mwkj2",
        label="Python syntax for mwkj2 migration modules",
        category="syntax",
        command=(
            "-m",
            "compileall",
            "backend/mwkj2_api",
            "backend/mwkj2_tasks",
            "backend/mwkj2_contract_smoke.py",
            "backend/mwkj2_kpi_parity_smoke.py",
            "backend/mwkj2_kpi_snapshot_contract.py",
            "backend/mwkj2_kpi_snapshot_contract_smoke.py",
            "backend/mwkj2_kpi_snapshot_explain.py",
            "backend/mwkj2_kpi_snapshot_explain_smoke.py",
            "backend/mwkj2_kpi_snapshot_smoke.py",
            "backend/mwkj2_scheduler_safety_smoke.py",
            "backend/mwkj2_static_asset_hygiene_smoke.py",
            "backend/mwkj2_cutover_readiness_smoke.py",
            "backend/mwkj2_cutover_checklist_smoke.py",
            "backend/mwkj2_task_wrapper_plan_smoke.py",
            "backend/mwkj2_windows_task_action_parser.py",
            "backend/mwkj2_windows_task_action_parser_smoke.py",
            "backend/mwkj2_prelaunch_readiness_smoke.py",
            "backend/mwkj2_go_live_signoff_packet.py",
            "backend/mwkj2_go_live_signoff_packet_smoke.py",
            "backend/mwkj2_go_live_decision_manifest.py",
            "backend/mwkj2_go_live_decision_manifest_smoke.py",
            "backend/mwkj2_task_schema_smoke.py",
            "backend/mwkj2_tasks_http_smoke.py",
            "backend/mwkj2_scheduler_monitor_http_smoke.py",
            "backend/mwkj2_prelaunch_smoke.py",
        ),
    ),
    PrelaunchCheck(
        id="contract-static-api",
        label="Static legacy API contract coverage",
        category="contract",
        command=("backend/mwkj2_contract_smoke.py",),
    ),
    PrelaunchCheck(
        id="portal-static-menu",
        label="PureAdmin menu frames and static hosting",
        category="portal",
        command=("backend/mwkj2_portal_smoke.py",),
    ),
    PrelaunchCheck(
        id="vite-proxy",
        label="Vite dev proxy coverage",
        category="portal",
        command=("backend/mwkj2_vite_proxy_smoke.py",),
    ),
    PrelaunchCheck(
        id="task-contract",
        label="Task dry-run/control contract",
        category="cutover",
        command=("backend/mwkj2_tasks/test_contract.py",),
    ),
    PrelaunchCheck(
        id="static-asset-hygiene",
        label="Static legacy assets avoid old hosts, secrets, and retired shells",
        category="safety",
        command=("backend/mwkj2_static_asset_hygiene_smoke.py",),
    ),
    PrelaunchCheck(
        id="scheduler-safety",
        label="mwkj2 real runners are not registered in portal scheduler",
        category="safety",
        command=("backend/mwkj2_scheduler_safety_smoke.py",),
    ),
    PrelaunchCheck(
        id="task-registry",
        label="Legacy scheduler/task registry coverage",
        category="cutover",
        command=("backend/mwkj2_task_registry_smoke.py",),
    ),
    PrelaunchCheck(
        id="cutover-readiness",
        label="Cutover readiness report stays dry-run and blocked-real",
        category="cutover",
        command=("backend/mwkj2_cutover_readiness_smoke.py",),
    ),
    PrelaunchCheck(
        id="cutover-checklist",
        label="Cutover checklist coverage for every legacy task",
        category="cutover",
        command=("backend/mwkj2_cutover_checklist_smoke.py",),
    ),
    PrelaunchCheck(
        id="task-wrapper-plan",
        label="Legacy task wrapper plan stays gated and documents per-task side effects",
        category="cutover",
        command=("backend/mwkj2_task_wrapper_plan_smoke.py",),
    ),
    PrelaunchCheck(
        id="windows-task-action-parser",
        label="Exported Windows Task XML can be parsed into wrapper evidence",
        category="cutover",
        command=("backend/mwkj2_windows_task_action_parser_smoke.py",),
    ),
    PrelaunchCheck(
        id="kpi-snapshot-contract",
        label="Historical KPI snapshot signed values use one contract",
        category="contract",
        command=("backend/mwkj2_kpi_snapshot_contract_smoke.py",),
    ),
    PrelaunchCheck(
        id="kpi-snapshot-explain",
        label="KPI re-sign helper exposes manifest-compatible sign-off options",
        category="contract",
        command=("backend/mwkj2_kpi_snapshot_explain_smoke.py",),
    ),
    PrelaunchCheck(
        id="prelaunch-readiness",
        label="Machine-readable Route C go-live blockers and safety state",
        category="cutover",
        command=("backend/mwkj2_prelaunch_readiness_smoke.py",),
    ),
    PrelaunchCheck(
        id="go-live-signoff-packet",
        label="Route C go-live sign-off packet remains complete and dry-run",
        category="cutover",
        command=("backend/mwkj2_go_live_signoff_packet_smoke.py",),
    ),
    PrelaunchCheck(
        id="go-live-decision-manifest",
        label="Route C go-live decision manifest template and validation",
        category="cutover",
        command=("backend/mwkj2_go_live_decision_manifest_smoke.py",),
    ),
    PrelaunchCheck(
        id="task-schema",
        label="Portal task_executions schema guard",
        category="cutover",
        command=("backend/mwkj2_task_schema_smoke.py",),
    ),
    PrelaunchCheck(
        id="tasks-http",
        label="mwkj2 task control HTTP contract",
        category="cutover",
        command=("backend/mwkj2_tasks_http_smoke.py",),
    ),
    PrelaunchCheck(
        id="scheduler-monitor-http",
        label="Legacy scheduler monitor sees portal dry-run rows",
        category="cutover",
        command=("backend/mwkj2_scheduler_monitor_http_smoke.py",),
    ),
    PrelaunchCheck(
        id="endpoint-live-db",
        label="Live DB read-only endpoint smoke",
        category="db",
        command=("backend/mwkj2_endpoint_smoke.py",),
        requires_db=True,
    ),
    PrelaunchCheck(
        id="acl-empty-scope",
        label="No-store user returns empty shapes",
        category="acl",
        command=("backend/mwkj2_acl_smoke.py",),
        requires_db=True,
    ),
    PrelaunchCheck(
        id="acl-store-scope",
        label="Ordinary user store scope is narrowed",
        category="acl",
        command=("backend/mwkj2_acl_scope_smoke.py",),
        requires_db=True,
    ),
    PrelaunchCheck(
        id="kpi-parity",
        label="Core KPI compatibility sanity",
        category="db",
        command=("backend/mwkj2_kpi_parity_smoke.py",),
        requires_db=True,
    ),
    PrelaunchCheck(
        id="kpi-snapshot",
        label="Historical KPI snapshot guard",
        category="db",
        command=("backend/mwkj2_kpi_snapshot_smoke.py",),
        requires_db=True,
    ),
)


@dataclass(frozen=True)
class CheckResult:
    check: PrelaunchCheck
    returncode: int
    duration_seconds: float
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def checks_for_scope(scope: str) -> List[PrelaunchCheck]:
    if scope == "local":
        return [check for check in PRELAUNCH_CHECKS if not check.requires_db]
    if scope == "db":
        return [check for check in PRELAUNCH_CHECKS if check.requires_db]
    if scope == "all":
        return list(PRELAUNCH_CHECKS)
    raise ValueError(f"unknown scope {scope!r}")


def _command_for(check: PrelaunchCheck) -> List[str]:
    return [sys.executable, *check.command]


def _tail(text: str, lines: int = 24) -> str:
    chunks = text.strip().splitlines()
    return "\n".join(chunks[-lines:])


def run_check(check: PrelaunchCheck) -> CheckResult:
    start = time.perf_counter()
    completed = subprocess.run(
        _command_for(check),
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    return CheckResult(
        check=check,
        returncode=completed.returncode,
        duration_seconds=time.perf_counter() - start,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


def run_prelaunch(scope: str) -> List[CheckResult]:
    checks = checks_for_scope(scope)
    results: List[CheckResult] = []
    print(f"MWKJ2_PRELAUNCH_SCOPE {scope}")
    print(f"MWKJ2_PRELAUNCH_CHECKS {len(checks)}")
    for check in checks:
        result = run_check(check)
        results.append(result)
        status = "OK" if result.ok else "FAIL"
        print(
            f"  PRELAUNCH_{status} {check.id} "
            f"category={check.category} db={str(check.requires_db).lower()} "
            f"seconds={result.duration_seconds:.1f}"
        )
        if result.ok:
            stdout_tail = _tail(result.stdout, 4)
            if stdout_tail:
                for line in stdout_tail.splitlines():
                    print(f"    {line}")
        else:
            print(f"    COMMAND {' '.join(_command_for(check))}")
            stdout_tail = _tail(result.stdout)
            stderr_tail = _tail(result.stderr)
            if stdout_tail:
                print("    STDOUT_TAIL")
                for line in stdout_tail.splitlines():
                    print(f"      {line}")
            if stderr_tail:
                print("    STDERR_TAIL")
                for line in stderr_tail.splitlines():
                    print(f"      {line}")
    failed = [result for result in results if not result.ok]
    print(f"MWKJ2_PRELAUNCH_FAILED {len(failed)}")
    if failed:
        raise SystemExit(f"MWKJ2_PRELAUNCH_SMOKE_FAILED: {len(failed)} failed")
    print("MWKJ2_PRELAUNCH_SMOKE_OK")
    return results


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run mwkj2 Route C prelaunch smoke checks.")
    parser.add_argument(
        "--scope",
        choices=("local", "db", "all"),
        default="local",
        help="local: no business DB network; db: only DB-backed checks; all: every check",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List checks for the selected scope without running them.",
    )
    return parser.parse_args(argv)


def main_cli(argv: Sequence[str] | None = None) -> None:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    checks = checks_for_scope(args.scope)
    if args.list:
        for check in checks:
            print(
                f"{check.id}\tcategory={check.category}\t"
                f"db={str(check.requires_db).lower()}\t{check.label}"
            )
        return
    run_prelaunch(args.scope)


if __name__ == "__main__":
    main_cli()
