from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main  # noqa: E402
from auth.dependencies import require_admin  # noqa: E402
from mwkj2_go_live_decision_manifest import KPI_DECISIONS  # noqa: E402
from mwkj2_kpi_snapshot_contract import (  # noqa: E402
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS,
)


def _admin_user():
    return SimpleNamespace(
        id=1,
        username="admin",
        full_name="Admin",
        role=SimpleNamespace(code="admin", name="admin"),
        departments=[],
        department_id=None,
    )


def run_prelaunch_readiness_smoke() -> None:
    unauth_client = TestClient(main.app, raise_server_exceptions=False)
    unauth = unauth_client.get("/api/mwkj2-tasks/prelaunch-readiness")
    print(f"MWKJ2_PRELAUNCH_READINESS_UNAUTH_STATUS {unauth.status_code}")
    if unauth.status_code not in {401, 403}:
        raise SystemExit("MWKJ2_PRELAUNCH_READINESS_UNAUTH_FAILED")

    previous_admin = main.app.dependency_overrides.get(require_admin)
    main.app.dependency_overrides[require_admin] = _admin_user
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        response = client.get("/api/mwkj2-tasks/prelaunch-readiness")
    finally:
        if previous_admin is None:
            main.app.dependency_overrides.pop(require_admin, None)
        else:
            main.app.dependency_overrides[require_admin] = previous_admin

    print(f"MWKJ2_PRELAUNCH_READINESS_STATUS {response.status_code}")
    if response.status_code != 200:
        raise SystemExit(f"MWKJ2_PRELAUNCH_READINESS_STATUS_FAILED {response.status_code}")

    payload = response.json()
    blockers = {item["id"]: item for item in payload["blockers"]}
    decision_packet = payload.get("decisionPacket") or {}
    kpi_status = decision_packet.get("kpiSnapshotStatus") or {}
    decision_packet_safety = decision_packet.get("safetyGates") or {}
    blocking_decisions = {
        item.get("id"): item for item in decision_packet.get("blockingDecisions") or []
    }
    non_blocking_decisions = {
        item.get("id"): item for item in decision_packet.get("nonBlockingDecisions") or []
    }
    user_decision_shortcuts = decision_packet.get("userDecisionShortcuts") or {}
    shortcut_legend = user_decision_shortcuts.get("shortcutLegend") or {}
    reply_templates = user_decision_shortcuts.get("requiredUserInputsByCombination") or {}
    external_writes = payload.get("externalWrites") or {}
    cutover_queue = decision_packet.get("cutoverQueue") or {}
    retired_task_decision = (
        decision_packet.get("retiredDecisions") or {}
    ).get("legacy-task-action-unresolved") or {}
    task_action_evidence = retired_task_decision.get("evidence") or {}
    sources_checked = set(task_action_evidence.get("sourcesChecked") or [])
    latest_source_search = task_action_evidence.get("sourceSearchLatest") or {}
    checks = {
        "read_only_no_side_effects": payload.get("readOnly") is True
        and payload.get("legacyRunnerStarted") is False
        and external_writes.get("scripts") is False
        and external_writes.get("feishu") is False
        and external_writes.get("amazonAds") is False
        and external_writes.get("businessDb") is False
        and external_writes.get("nas") is False,
        "go_live_allowed_no_blockers": payload["goLiveAllowed"] is True
        and payload["summary"]["blockerCount"] == 0
        and payload["blockers"] == [],
        "kpi_resign_blocker_cleared": "kpi-snapshot-re-sign-required" not in blockers,
        "kpi_status_current_gate": "45 checks, 45 passed" in str(kpi_status.get("evidence") or ""),
        "kpi_status_no_failed_cases": kpi_status.get("caseCount") == 0
        and kpi_status.get("failedCaseIds") == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        and kpi_status.get("cases") == [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES],
        "kpi_status_signoff_target": kpi_status.get("endpoint")
        == "/api/profit-by-group?startDate=2026-05-01%2000:00:00&endDate=2026-05-31%2023:59:59&dimension=shop"
        and kpi_status.get("verificationCommand")
        == r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_kpi_snapshot_smoke.py",
        "kpi_status_explain_command": kpi_status.get("explainCommand")
        == r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_kpi_snapshot_explain.py",
        "kpi_status_explain_http_endpoint": kpi_status.get("explainHttpEndpoint")
        == "/api/mwkj2-tasks/kpi-snapshot/explain",
        "kpi_status_gate_summary": (kpi_status.get("latestAuthorizedAllScope") or {}).get("checks") == 45
        and (kpi_status.get("latestAuthorizedAllScope") or {}).get("passed") == 45
        and (kpi_status.get("latestAuthorizedAllScope") or {}).get("failed") == [],
        "task_action_retired_not_blocker": "legacy-task-action-unresolved" not in blockers
        and retired_task_decision.get("decision") == "retire-task"
        and retired_task_decision.get("blockingGoLiveNow") is False
        and retired_task_decision.get("approvedBy") == "user-chat"
        and "不要管他" in str(retired_task_decision.get("retireReason") or ""),
        "task_action_evidence_sources": {
            "legacy_routes_registry",
            "legacy_agent_docs_crosscheck",
            "legacy_archive_docs_crosscheck",
            "legacy_scheduler_docs_crosscheck",
            "legacy_nas_mirror_crosscheck",
            "legacy_ps1_scripts_crosscheck",
            "legacy_source_search",
            "business_task_executions",
            "local_windows_task_scheduler",
        }.issubset(sources_checked),
        "task_action_ps1_crosscheck": {
            "maiweiautoSP/run_daily_new_arrival_create.ps1",
            "maiweiautoSP/run_weekly_analyzer.ps1",
            "scripts/daily_backup.ps1",
            "scripts/run_negative_auto_3d_daily.ps1",
        }.issubset(set(task_action_evidence.get("oldPowerShellScriptsChecked") or [])),
        "task_action_old_host_export_commands": "actual legacy runner host"
        in str((task_action_evidence.get("oldHostActionExport") or {}).get("where") or "")
        and any(
            "Export-ScheduledTask" in command
            for command in (task_action_evidence.get("oldHostActionExport") or {}).get("commands") or []
        )
        and any(
            "Get-ScheduledTask" in command and ".Actions" in command
            for command in (task_action_evidence.get("oldHostActionExport") or {}).get("commands") or []
        )
        and {
            "Task XML",
            "Actions.Execute",
            "Actions.Arguments",
        }.issubset(set((task_action_evidence.get("oldHostActionExport") or {}).get("requiredArtifacts") or [])),
        "task_action_parser_command": (task_action_evidence.get("oldHostActionExport") or {}).get("parserCommand")
        == r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_windows_task_action_parser.py <exported-task.xml>",
        "task_action_parser_http_endpoint": (
            task_action_evidence.get("oldHostActionExport") or {}
        ).get("parserHttpEndpoint")
        == "/api/mwkj2-tasks/windows-task-action/parse",
        "task_action_manual_decision": task_action_evidence.get("requiredDecision")
        == "export-action-or-retire-task",
        "task_action_latest_source_search": latest_source_search.get("legacyRoot")
        == r"C:\Users\Administrator\Downloads\mwkj2\mwkj2"
        and latest_source_search.get("registryOnlyTaskDefinition") is True
        and latest_source_search.get("genericNasMirrorNotTaskAction") is True
        and latest_source_search.get("requiresOldHostActionExport") is True
        and (latest_source_search.get("nasMirrorCrosscheck") or {}).get("notTaskAction") is True
        and {
            "lib/nas_router.js",
            "temp/_mount_and_copy.ps1",
            "logs/nas_mirror.log",
        }.issubset(set((latest_source_search.get("nasMirrorCrosscheck") or {}).get("checkedFiles") or []))
        and "CLAUDE.md/AGENTS.md/archive docs" in str(latest_source_search.get("scope") or "")
        and any(
            "CLAUDE.md" in finding or "AGENTS.md" in finding
            for finding in latest_source_search.get("negativeFindings") or []
        )
        and any(
            hit.get("path") == "routes.js" and hit.get("line") == 8918
            for hit in latest_source_search.get("positiveHits") or []
        ),
        "decision_packet_present": decision_packet.get("route") == "Route C"
        and decision_packet.get("defaultPosture") == "dry-run-only",
        "decision_packet_blockers": set(blocking_decisions) == set(),
        "decision_packet_task_options": retired_task_decision.get("options") == [
            "retire-task"
        ]
        and retired_task_decision.get("taskName") == "每日美工图片同步",
        "decision_packet_kpi_status": kpi_status.get("status") == "signed-baseline-current"
        and set(kpi_status.get("previousDecisionOptions") or []) == KPI_DECISIONS,
        "decision_packet_cutover_queue": cutover_queue.get("requiresDecisionCount")
        == payload["summary"]["requiresDecision"]
        and cutover_queue.get("blockedRealExecutionCount") == payload["summary"]["blockedRealExecution"],
        "decision_packet_currency_policy": set(
            non_blocking_decisions.get("currency-rate-missing-policy", {}).get("options") or []
        )
        == {
            "keep-portal-coalesce-1",
            "match-legacy-drop-to-0",
            "fallback-to-prior-rate",
            "fail-with-alert",
        },
        "decision_packet_user_shortcuts": user_decision_shortcuts.get("readOnly") is True
        and user_decision_shortcuts.get("automaticApplicationAllowed") is False
        and user_decision_shortcuts.get("validCombinations") == [
            "A+C",
            "A+D",
            "B+C",
            "B+D",
        ]
        and shortcut_legend.get("A", {}).get("decision")
        == "accept-live-kpi-as-new-baseline"
        and shortcut_legend.get("B", {}).get("decision")
        == "investigate-legacy-expected-drift"
        and shortcut_legend.get("C", {}).get("decision") == "export-action"
        and shortcut_legend.get("D", {}).get("decision") == "retire-task"
        and shortcut_legend.get("A", {}).get("manifestField") == "kpiSnapshot.decision"
        and shortcut_legend.get("C", {}).get("manifestField")
        == "legacyTaskAction.decision",
        "decision_packet_user_reply_templates": reply_templates.get("A+C", {}).get("shortcut")
        == "A+C"
        and reply_templates.get("A+C", {}).get("draftEndpoint")
        == "POST /api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts"
        and reply_templates.get("A+C", {}).get("requiredInputs")
        == ["approvedBy", "approvedAt", "taskXml or taskXmlPath"]
        and "taskXmlPath" in reply_templates.get("A+C", {}).get("replyExample", "")
        and "taskXmlPath" in reply_templates.get("A+C", {}).get("draftHttpBody", {}).get("reply", "")
        and reply_templates.get("A+C", {}).get("requiredArtifacts")
        == ["exported Windows Task XML from the actual legacy runner host"]
        and reply_templates.get("A+D", {}).get("requiredInputs")
        == ["approvedBy", "approvedAt", "retireReason"]
        and reply_templates.get("B+C", {}).get("requiredInputs")
        == ["taskXml or taskXmlPath"]
        and "taskXmlPath" in reply_templates.get("B+C", {}).get("replyExample", "")
        and reply_templates.get("B+C", {}).get("knownBlockersAfterDraft")
        == []
        and reply_templates.get("B+D", {}).get("requiredInputs")
        == ["taskApprovedBy", "taskApprovedAt", "retireReason"]
        and reply_templates.get("B+D", {}).get("knownBlockersAfterDraft")
        == []
        and reply_templates.get("A+D", {}).get("automaticApplicationAllowed") is False,
        "decision_packet_safety_gates_closed": {
            "enabledEnvVars",
            "externalWritesEnabled",
            "realExecutionEnabled",
            "portalRealExecutionEnabledCount",
            "blockedRealExecutionCount",
        }.issubset(set(decision_packet_safety))
        and decision_packet_safety["enabledEnvVars"] == []
        and decision_packet_safety["externalWritesEnabled"] is False
        and decision_packet_safety["realExecutionEnabled"] is False
        and decision_packet_safety["portalRealExecutionEnabledCount"] == 0
        and decision_packet_safety["blockedRealExecutionCount"] == payload["summary"]["registryTotal"],
        "real_execution_closed": payload["safety"]["realExecutionEnabled"] is False,
        "registry_all_blocked": payload["safety"]["blockedRealExecutionCount"] == payload["summary"]["registryTotal"],
        "wrapper_unresolved_none_retired_one": payload["summary"]["wrapperUnresolved"] == 0
        and payload["summary"]["wrapperRetired"] == 1
        and payload["wrapperImplementation"]["retired"]["names"] == ["每日美工图片同步"],
        "next_actions": len(payload["nextActions"]) >= 2,
    }
    for name, ok in checks.items():
        print(f"MWKJ2_PRELAUNCH_READINESS_CHECK {name} {str(ok).lower()}")
    if not all(checks.values()):
        raise SystemExit("MWKJ2_PRELAUNCH_READINESS_SMOKE_FAILED")
    print("MWKJ2_PRELAUNCH_READINESS_SMOKE_OK")


if __name__ == "__main__":
    run_prelaunch_readiness_smoke()
