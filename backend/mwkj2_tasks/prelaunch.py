from __future__ import annotations

import os
from typing import Any, Dict, Iterable, Optional

from .registry import cutover_readiness_report, list_registry
from .wrapper_plan import task_wrapper_env_var, wrapper_implementation_readiness_report
from mwkj2_kpi_snapshot_contract import (
    KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE,
    KPI_PROFIT_LATEST_KNOWN_ACTUAL,
    KPI_PROFIT_SNAPSHOT_CASE,
    KPI_PROFIT_SNAPSHOT_DELTA,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS,
)
from mwkj2_go_live_decision_manifest import KPI_DECISIONS


KPI_SNAPSHOT_STATUS = {
    "case": KPI_PROFIT_SNAPSHOT_CASE.name,
    "period": "2026-05",
    "endpoint": KPI_PROFIT_SNAPSHOT_CASE.path,
    "extractor": KPI_PROFIT_SNAPSHOT_CASE.extractor,
    "signedExpected": KPI_PROFIT_SNAPSHOT_CASE.expected,
    "latestKnownActual": KPI_PROFIT_LATEST_KNOWN_ACTUAL,
    "delta": KPI_PROFIT_SNAPSHOT_DELTA,
    "unit": KPI_PROFIT_SNAPSHOT_CASE.unit,
    "cases": [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES],
    "caseCount": len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES),
    "failedCaseIds": list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS),
    "verificationCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_kpi_snapshot_smoke.py",
    "explainCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_kpi_snapshot_explain.py",
    "explainHttpEndpoint": "/api/mwkj2-tasks/kpi-snapshot/explain",
    "latestAuthorizedAllScope": dict(KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE),
    "status": (
        "needs-re-sign"
        if KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES
        else "signed-baseline-current"
    ),
    "evidence": (
        "Latest authorized all-scope gate: 45 checks, 44 passed; KPI snapshot failed on 3 signed cases."
        if KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES
        else "Latest authorized all-scope gate: 45 checks, 45 passed; KPI snapshot passed after accepted live baseline."
    ),
    "previousDecisionOptions": sorted(KPI_DECISIONS),
}

LEGACY_TASK_ACTION_UNRESOLVED_EVIDENCE = {
    "taskName": "每日美工图片同步",
    "sourcesChecked": [
        "legacy_routes_registry",
        "legacy_agent_docs_crosscheck",
        "legacy_archive_docs_crosscheck",
        "legacy_scheduler_docs_crosscheck",
        "legacy_nas_mirror_crosscheck",
        "legacy_ps1_scripts_crosscheck",
        "legacy_source_search",
        "business_task_executions",
        "local_windows_task_scheduler",
    ],
    "oldPowerShellScriptsChecked": [
        "maiweiautoSP/run_batch_create_by_date.ps1",
        "maiweiautoSP/run_daily_new_arrival_backfill.ps1",
        "maiweiautoSP/run_daily_new_arrival_create.ps1",
        "maiweiautoSP/run_weekly_analyzer.ps1",
        "maiweiautoSP/run_weekly_lifecycle.ps1",
        "maiweiautoSP/start_web.ps1",
        "maiweiautoSP/_check_tasks.ps1",
        "maiweiautoSP/_cleanup_generated.ps1",
        "scripts/check_pm2_mwkj2.ps1",
        "scripts/daily_backup.ps1",
        "scripts/run_negative_auto_3d_daily.ps1",
    ],
    "sourceSearchLatest": {
        "checkedAt": "2026-06-09",
        "legacyRoot": r"C:\Users\Administrator\Downloads\mwkj2\mwkj2",
        "scope": "old routes.js, task_tracker.js, lib, scripts, docs, logs, maiweiautoSP, CLAUDE.md/AGENTS.md/archive docs; excluding node_modules/temp/dist/__pycache__",
        "positiveHits": [
            {
                "path": "routes.js",
                "line": 8918,
                "kind": "wintask-registry-entry",
                "meaning": "Task name, label, and schedule only; no Actions.Execute or Actions.Arguments.",
            }
        ],
        "filenameHints": [
            "lib/nas_router.js",
            "maiweiautoSP/nas_router.py",
            "maiweiautoSP/_mirror_analyzer_to_nas.py",
            "scripts/nas_auth_ensure.js",
            "scripts/_backfill_nas_2026_05_20.py",
        ],
        "nasMirrorCrosscheck": {
            "checkedFiles": [
                "lib/nas_router.js",
                "temp/_mount_and_copy.ps1",
                "logs/nas_mirror.log",
            ],
            "notTaskAction": True,
            "meaning": (
                "These files/logs describe generic NAS mirroring for analyzer, lifecycle, "
                "negative, and new-arrival outputs; they do not define the Windows Task "
                "Action for the artwork image sync task."
            ),
        },
        "negativeFindings": [
            "No exact task-name or artwork-image-sync script hit outside routes.js.",
            "No legacy scheduler doc row records the task Action.",
            "Root CLAUDE.md/AGENTS.md and archive docs list Windows Task schedules, but do not record the artwork image sync Action.",
            "No old log hit for the exact task name or artwork sync aliases.",
            "NAS mirror utilities are generic file-copy helpers and do not identify this Windows Task Action.",
            "NAS mirror logs show analyzer, lifecycle, negative, and new-arrival output copies, but not an artwork image sync task definition.",
        ],
        "registryOnlyTaskDefinition": True,
        "genericNasMirrorNotTaskAction": True,
        "requiresOldHostActionExport": True,
    },
    "oldHostActionExport": {
        "where": "actual legacy runner host",
        "commands": [
            "powershell -NoProfile -Command \"Export-ScheduledTask -TaskName '每日美工图片同步' | Set-Content -Encoding UTF8 .\\mwkj2_artwork_image_sync_task.xml\"",
            "powershell -NoProfile -Command \"(Get-ScheduledTask -TaskName '每日美工图片同步').Actions | Format-List *\"",
            'schtasks /Query /TN "每日美工图片同步" /XML > mwkj2_artwork_image_sync_task.xml',
        ],
        "parserCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_windows_task_action_parser.py <exported-task.xml>",
        "parserHttpEndpoint": "/api/mwkj2-tasks/windows-task-action/parse",
        "requiredArtifacts": [
            "Task XML",
            "TaskPath",
            "Actions.Execute",
            "Actions.Arguments",
            "Principal.UserId",
            "Principal.RunLevel",
            "Triggers",
        ],
    },
    "findings": [
        "The old routes.js WINTASK_REGISTRY contains only the task name, label, and schedule.",
        "The old docs/05_定时任务全景.md Windows Task table does not document this task or an execution command.",
        "The old PowerShell scripts map to SP new-arrival, lifecycle, weekly analyzer, batch create, PM2 self-check, backup, web start, cleanup, and negative-auto jobs; none names or invokes the artwork image sync task.",
        "A legacy source search found no script path or command for the artwork image sync runner.",
        "NAS mirror helper files and latest copied-output logs are generic artifact mirrors, not the unresolved Windows Task Action.",
        "The business task_executions table has no artwork/image rows and no Windows Task source rows in the latest manual check.",
        "An elevated local Windows Task Scheduler search found no mwkj2/maiwei/artwork task by name, path, or action.",
    ],
    "requiredDecision": "export-action-or-retire-task",
}

CURRENCY_RATE_MISSING_POLICY_DECISION = {
    "id": "currency-rate-missing-policy",
    "domain": "business-metric-policy",
    "question": "How should Route C KPI endpoints behave when monthly_exchange_rate has no row for a currency/month?",
    "status": "needs-business-policy-before-new-affected-period",
    "blockingGoLiveNow": False,
    "reason": "Current signed smoke windows have exchange rates for every currency they touch, but future months can diverge from old mwkj2 if this remains undefined.",
    "currentPortalBehavior": "COALESCE(rate_to_usd, 1.0)",
    "legacyMwkj2Behavior": "missing rate contributes 0 in the old SQL path",
    "affectedAreas": [
        "amz_bi",
        "amz_ads_overview",
        "future cross-currency KPI endpoints",
    ],
    "options": [
        "keep-portal-coalesce-1",
        "match-legacy-drop-to-0",
        "fallback-to-prior-rate",
        "fail-with-alert",
    ],
    "recommendedNextAction": "Choose and document one policy before launching a period where any currency/month exchange rate is missing.",
}


SHORTCUT_DRAFT_ENDPOINT = "POST /api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts"


def _build_shortcut_reply_template(
    shortcut: str,
    required_inputs: list[str],
    draft_http_body: Dict[str, Any],
    *,
    reply_example: str,
    required_artifacts: Optional[list[str]] = None,
    known_blockers_after_draft: Optional[list[str]] = None,
) -> Dict[str, Any]:
    return {
        "readOnly": True,
        "automaticApplicationAllowed": False,
        "shortcut": shortcut,
        "replyExample": reply_example,
        "requiredInputs": required_inputs,
        "requiredArtifacts": list(required_artifacts or []),
        "draftEndpoint": SHORTCUT_DRAFT_ENDPOINT,
        "draftHttpBody": draft_http_body,
        "knownBlockersAfterDraft": list(known_blockers_after_draft or []),
        "detail": "The shortcut only builds a read-only manifest draft; it does not apply decisions or enable real execution.",
    }


def _build_user_decision_reply_templates() -> Dict[str, Dict[str, Any]]:
    kpi_known_blockers = (
        ["kpi-snapshot-re-sign-required"]
        if KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES
        else []
    )
    return {
        "A+C": _build_shortcut_reply_template(
            "A+C",
            ["approvedBy", "approvedAt", "taskXml or taskXmlPath"],
            {
                "reply": 'A+C approvedBy=<owner> approvedAt=<iso-time> taskXmlPath="<exported-task.xml>"',
            },
            reply_example="A+C approvedBy=<owner> approvedAt=<iso-time> taskXmlPath=<exported-task.xml>",
            required_artifacts=["exported Windows Task XML from the actual legacy runner host"],
        ),
        "A+D": _build_shortcut_reply_template(
            "A+D",
            ["approvedBy", "approvedAt", "retireReason"],
            {
                "shortcut": "A+D",
                "approvedBy": "<owner>",
                "approvedAt": "<iso-time>",
                "retireReason": "<reason>",
            },
            reply_example="A+D approvedBy=<owner> approvedAt=<iso-time> retireReason=<reason>",
        ),
        "B+C": _build_shortcut_reply_template(
            "B+C",
            ["taskXml or taskXmlPath"],
            {
                "reply": 'B+C taskXmlPath="<exported-task.xml>"',
            },
            reply_example="B+C taskXmlPath=<exported-task.xml>",
            required_artifacts=["exported Windows Task XML from the actual legacy runner host"],
            known_blockers_after_draft=kpi_known_blockers,
        ),
        "B+D": _build_shortcut_reply_template(
            "B+D",
            ["taskApprovedBy", "taskApprovedAt", "retireReason"],
            {
                "shortcut": "B+D",
                "taskApprovedBy": "<owner>",
                "taskApprovedAt": "<iso-time>",
                "retireReason": "<reason>",
            },
            reply_example="B+D taskApprovedBy=<owner> taskApprovedAt=<iso-time> retireReason=<reason>",
            known_blockers_after_draft=kpi_known_blockers,
        ),
    }


def _build_user_decision_shortcuts() -> Dict[str, Any]:
    return {
        "readOnly": True,
        "automaticApplicationAllowed": False,
        "instruction": "Reply with one KPI shortcut and one task shortcut, for example A+C.",
        "requiredCombinationPattern": "one-of(A,B)+one-of(C,D)",
        "validCombinations": [
            "A+C",
            "A+D",
            "B+C",
            "B+D",
        ],
        "shortcutLegend": {
            "A": {
                "blockerId": "kpi-snapshot-re-sign-required",
                "manifestField": "kpiSnapshot.decision",
                "decision": "accept-live-kpi-as-new-baseline",
                "meaning": "Accept the latest live KPI values as the new signed baseline after business approval.",
            },
            "B": {
                "blockerId": "kpi-snapshot-re-sign-required",
                "manifestField": "kpiSnapshot.decision",
                "decision": "investigate-legacy-expected-drift",
                "meaning": "Keep KPI blocked and investigate the legacy expected drift before re-signing.",
            },
            "C": {
                "blockerId": "legacy-task-action-unresolved",
                "manifestField": "legacyTaskAction.decision",
                "decision": "export-action",
                "meaning": "Provide the exported Windows Task XML/Actions from the actual old runner host.",
            },
            "D": {
                "blockerId": "legacy-task-action-unresolved",
                "manifestField": "legacyTaskAction.decision",
                "decision": "retire-task",
                "meaning": "Retire the unresolved artwork image sync task from the Route C cutover scope.",
            },
        },
        "requiredUserInputsByCombination": _build_user_decision_reply_templates(),
        "safety": {
            "clearsNoBlockersAutomatically": True,
            "startsNoLegacyRunner": True,
            "externalWrites": {
                "scripts": False,
                "feishu": False,
                "amazonAds": False,
                "businessDb": False,
                "nas": False,
            },
        },
    }


def _build_retired_task_decisions(wrapper: Dict[str, Any]) -> Dict[str, Any]:
    retired_items = (wrapper.get("retired") or {}).get("items") or []
    decisions: Dict[str, Any] = {}
    for item in retired_items:
        if item.get("name") != LEGACY_TASK_ACTION_UNRESOLVED_EVIDENCE["taskName"]:
            continue
        retirement_decision = dict(item.get("retirementDecision") or {})
        decisions["legacy-task-action-unresolved"] = {
            "id": "legacy-task-action-unresolved",
            "domain": "task-wrapper",
            "taskName": item.get("name"),
            "decision": retirement_decision.get("decision") or "retire-task",
            "approvedBy": retirement_decision.get("approvedBy"),
            "approvedAt": retirement_decision.get("approvedAt"),
            "retireReason": retirement_decision.get("retireReason"),
            "options": ["retire-task"],
            "blockingGoLiveNow": False,
            "requiresWrapperImplementation": False,
            "evidence": dict(LEGACY_TASK_ACTION_UNRESOLVED_EVIDENCE),
        }
    return decisions



def _is_enabled(value: Optional[str]) -> bool:
    return str(value or "").strip().lower() == "enabled"


def _enabled_env_vars(task_names: Iterable[str], env: Optional[Dict[str, str]] = None) -> list[str]:
    values = env if env is not None else os.environ
    candidates = {task_wrapper_env_var(name) for name in task_names}
    return sorted(name for name in candidates if _is_enabled(values.get(name)))


def _build_decision_packet(
    cutover: Dict[str, Any],
    wrapper: Dict[str, Any],
    enabled_env_vars: list[str],
) -> Dict[str, Any]:
    retired_decisions = _build_retired_task_decisions(wrapper)
    blocking_decisions = []
    if KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES:
        blocking_decisions.append(
            {
                "id": "kpi-snapshot-re-sign-required",
                "domain": "data-signoff",
                "question": "Should the live May 2026 profit CNY value be accepted as the new signed baseline?",
                "options": sorted(KPI_DECISIONS),
                "recommendedNextAction": "Compare the old mwkj2 UI/SQL with the current business DB value before updating the signed snapshot.",
                "evidence": dict(KPI_SNAPSHOT_STATUS),
            }
        )

    unresolved_items = wrapper["unresolved"]["items"]
    if unresolved_items:
        blocking_decisions.append(
            {
                "id": "legacy-task-action-unresolved",
                "domain": "task-wrapper",
                "question": "Should the unresolved legacy Windows Task be exported for wrapper implementation or retired from cutover scope?",
                "options": [
                    "export-action",
                    "retire-task",
                ],
                "recommendedNextAction": "Export the Action from the actual old runner host, or explicitly keep the task outside portal cutover scope.",
                "items": unresolved_items,
                "evidence": dict(LEGACY_TASK_ACTION_UNRESOLVED_EVIDENCE),
            }
        )

    if enabled_env_vars:
        blocking_decisions.append(
            {
                "id": "real-execution-gate-enabled",
                "domain": "cutover-safety",
                "question": "Is this an approved single-task cutover window?",
                "options": [
                    "disable-env-gates",
                    "continue-approved-single-task-cutover",
                ],
                "recommendedNextAction": "Disable the listed env vars unless exactly one matching old writer has already been stopped.",
                "enabledEnvVars": enabled_env_vars,
            }
        )

    requires_decision = cutover["requires_decision"]
    blocked_real_execution = cutover["blocked_real_execution"]
    return {
        "route": "Route C",
        "defaultPosture": "dry-run-only",
        "blockingDecisions": blocking_decisions,
        "kpiSnapshotStatus": dict(KPI_SNAPSHOT_STATUS),
        "retiredDecisions": retired_decisions,
        "nonBlockingDecisions": [
            dict(CURRENCY_RATE_MISSING_POLICY_DECISION),
        ],
        "userDecisionShortcuts": _build_user_decision_shortcuts(),
        "cutoverQueue": {
            "singleTaskRule": "Only for an approved future cutover: pick one task, stop its old PM2/Windows runner first, then enable only the matching portal env gate and verify.",
            "requiresDecisionCount": requires_decision["count"],
            "blockedRealExecutionCount": blocked_real_execution["count"],
            "riskCounts": dict(requires_decision.get("risk_counts") or {}),
            "names": list(requires_decision.get("names") or []),
            "nextAction": requires_decision.get("next_action"),
        },
        "safetyGates": {
            "enabledEnvVars": enabled_env_vars,
            "externalWritesEnabled": bool(enabled_env_vars),
            "realExecutionEnabled": bool(enabled_env_vars)
            or int((cutover.get("summary") or {}).get("real_execution_enabled") or 0) > 0,
            "portalRealExecutionEnabledCount": int(
                (cutover.get("summary") or {}).get("real_execution_enabled") or 0
            ),
            "blockedRealExecutionCount": int(
                (cutover.get("summary") or {}).get("blocked_real_execution") or 0
            ),
            "realExecutionDefault": False,
        },
    }


def build_prelaunch_readiness_report(env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    registry = list_registry()
    cutover = cutover_readiness_report(registry)
    wrapper = wrapper_implementation_readiness_report(registry)
    summary = cutover["summary"]
    enabled_env_vars = _enabled_env_vars((item["name"] for item in registry), env)

    blockers: list[Dict[str, Any]] = []
    if KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES:
        blockers.append(
            {
                "id": "kpi-snapshot-re-sign-required",
                "severity": "blocker",
                "domain": "data-signoff",
                "title": "KPI snapshot cases need business re-signing",
                "detail": "Do not update signed expected KPI values until each drifted metric is re-signed against the old mwkj2 UI/SQL.",
                "evidence": dict(KPI_SNAPSHOT_STATUS),
                "nextAction": "Ask the business owner to confirm whether the live KPI values are the new signed baselines.",
            }
        )

    unresolved_wrapper_items = wrapper["unresolved"]["items"]
    if unresolved_wrapper_items:
        blockers.append(
            {
                "id": "legacy-task-action-unresolved",
                "severity": "blocker",
                "domain": "task-wrapper",
                "title": "At least one legacy Windows Task action is unresolved",
                "detail": "A portal wrapper cannot be implemented safely until the legacy runner action is exported or the task is explicitly retired.",
                "evidence": dict(LEGACY_TASK_ACTION_UNRESOLVED_EVIDENCE),
                "items": unresolved_wrapper_items,
                "nextAction": wrapper["unresolved"]["next_action"],
            }
        )

    if enabled_env_vars:
        blockers.append(
            {
                "id": "real-execution-gate-enabled",
                "severity": "blocker",
                "domain": "cutover-safety",
                "title": "One or more cutover env gates are enabled",
                "detail": "Prelaunch must keep real execution gates disabled until a single-task cutover is explicitly approved and verified.",
                "enabledEnvVars": enabled_env_vars,
                "nextAction": "Disable the listed env vars unless this is an approved single-task cutover window.",
            }
        )

    real_execution_enabled = summary["real_execution_enabled"] > 0 or bool(enabled_env_vars)
    go_live_allowed = not blockers and not real_execution_enabled
    next_actions = [
        (
            "Re-sign or intentionally update the drifted KPI snapshots before treating the all-scope gate as green."
            if KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES
            else "Keep the accepted KPI live baseline under snapshot smoke so future data drift is caught before shutdown."
        ),
        "Keep legacy task cutover env vars disabled until exactly one old writer has been stopped and the portal path is verified.",
    ]
    if unresolved_wrapper_items:
        next_actions.insert(
            1,
            "Export the legacy Windows Task Action for every unresolved wrapper item, or explicitly retire the task from cutover scope.",
        )
    if (wrapper.get("retired") or {}).get("items"):
        next_actions.insert(
            1,
            "Keep the retired artwork image sync task out of Route C wrapper scope; do not enable a portal replacement for it.",
        )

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
        "goLiveAllowed": go_live_allowed,
        "summary": {
            "registryTotal": summary["total"],
            "dryRunAvailable": summary["dry_run_available"],
            "safeNow": summary["safe_now"],
            "requiresDecision": summary["requires_decision"],
            "blockedRealExecution": summary["blocked_real_execution"],
            "wrapperReady": wrapper["summary"]["ready"],
            "wrapperRetired": wrapper["summary"].get("retired", 0),
            "wrapperUnresolved": wrapper["summary"]["unresolved"],
            "blockerCount": len(blockers),
        },
        "safety": {
            "realExecutionEnabled": real_execution_enabled,
            "portalRealExecutionEnabledCount": summary["real_execution_enabled"],
            "blockedRealExecutionCount": summary["blocked_real_execution"],
            "enabledEnvVars": enabled_env_vars,
            "externalWritesEnabled": bool(enabled_env_vars),
        },
        "blockers": blockers,
        "wrapperImplementation": wrapper,
        "decisionPacket": _build_decision_packet(cutover, wrapper, enabled_env_vars),
        "nextActions": next_actions,
        "verificationCommands": {
            "local": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_prelaunch_smoke.py --scope local",
            "all": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_prelaunch_smoke.py --scope all",
        },
    }
