from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_go_live_decision_manifest import (
    DECISION_FINGERPRINT_VERSION,
    build_decision_manifest_template,
    build_decision_manifest_required_inputs,
)


DECISION_FINGERPRINT_FIELDS = ["route", "kpiSnapshot", "legacyTaskAction", "safety"]


def _blocker_by_id(readiness: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {
        str(item.get("id")): item
        for item in readiness.get("blockers") or []
        if isinstance(item, dict)
    }


def _decision_lines(decisions: Iterable[Dict[str, Any]]) -> List[str]:
    lines: List[str] = []
    for item in decisions:
        decision_id = item.get("id") or "unknown"
        options = ", ".join(str(option) for option in item.get("options") or [])
        lines.append(f"- {decision_id}: {options}")
    return lines


def _shortcut_lines(shortcuts: Dict[str, Any]) -> List[str]:
    legend = shortcuts.get("shortcutLegend") or {}
    lines: List[str] = []
    for key in ("A", "B", "C", "D"):
        item = legend.get(key) or {}
        if item:
            lines.append(
                f"- {key}: {item.get('manifestField') or 'n/a'} = "
                f"{item.get('decision') or 'n/a'}"
            )
    return lines or ["- n/a"]


def _format_kpi_case_lines(cases: List[Dict[str, Any]]) -> List[str]:
    lines: List[str] = []
    for item in cases:
        lines.extend(
            [
                f"  - case: {item.get('case') or 'n/a'}",
                f"    actual: {_format_money(item.get('latestKnownActual'))}",
                f"    expected: {_format_money(item.get('signedExpected'))}",
                f"    delta: {_format_money(item.get('delta'))}",
                f"    unit: {item.get('unit') or 'n/a'}",
            ]
        )
    return lines


def _reply_template_lines(templates: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    for key in ("A+C", "A+D", "B+C", "B+D"):
        item = templates.get(key) or {}
        if not item:
            continue
        lines.extend(
            [
                f"- {key} requiredInputs: {item.get('requiredInputs') or []}",
                f"  - replyExample: {item.get('replyExample') or 'n/a'}",
                f"  - draftEndpoint: {item.get('draftEndpoint') or 'n/a'}",
                f"  - knownBlockersAfterDraft: {item.get('knownBlockersAfterDraft') or []}",
                f"  - automaticApplicationAllowed: {str(bool(item.get('automaticApplicationAllowed'))).lower()}",
            ]
        )
        required_artifacts = item.get("requiredArtifacts") or []
        if required_artifacts:
            lines.append(f"  - requiredArtifacts: {required_artifacts}")
    return lines or ["- n/a"]


def _format_money(value: Any) -> str:
    if value is None or value == "":
        return "n/a"
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value)


def _format_bool(value: Any) -> str:
    if value is True:
        return "true"
    if value is False:
        return "false"
    return "n/a"


def build_signoff_packet(readiness: Dict[str, Any]) -> Dict[str, Any]:
    decision_packet = readiness.get("decisionPacket") or {}
    blocking_decisions = list(decision_packet.get("blockingDecisions") or [])
    retired_decisions = dict(decision_packet.get("retiredDecisions") or {})
    nonblocking_decisions = list(decision_packet.get("nonBlockingDecisions") or [])
    user_decision_shortcuts = dict(decision_packet.get("userDecisionShortcuts") or {})
    reply_templates = dict(
        user_decision_shortcuts.get("requiredUserInputsByCombination") or {}
    )
    blockers = _blocker_by_id(readiness)
    kpi_evidence = (
        (blockers.get("kpi-snapshot-re-sign-required") or {}).get("evidence")
        or decision_packet.get("kpiSnapshotStatus")
        or {}
    )
    kpi_cases = [dict(item) for item in kpi_evidence.get("cases") or []]
    legacy_task_decision = retired_decisions.get("legacy-task-action-unresolved") or {}
    task_evidence = (
        (blockers.get("legacy-task-action-unresolved") or {}).get("evidence")
        or legacy_task_decision.get("evidence")
        or {}
    )
    safety = decision_packet.get("safetyGates") or readiness.get("safety") or {}
    verification_commands = readiness.get("verificationCommands") or {}
    next_actions = list(readiness.get("nextActions") or [])
    default_external_writes = {
        "scripts": False,
        "feishu": False,
        "amazonAds": False,
        "businessDb": False,
        "nas": False,
    }
    external_writes = {**default_external_writes, **(readiness.get("externalWrites") or {})}
    legacy_runner_started = bool(readiness.get("legacyRunnerStarted"))
    enabled_env_vars = safety.get("enabledEnvVars") or []
    external_writes_enabled = bool(safety.get("externalWritesEnabled"))
    real_execution_enabled = bool(safety.get("realExecutionEnabled"))
    fallback_safety = readiness.get("safety") or {}
    portal_real_execution_enabled_count = int(
        safety.get(
            "portalRealExecutionEnabledCount",
            fallback_safety.get("portalRealExecutionEnabledCount", 0),
        )
        or 0
    )
    blocked_real_execution_count = int(
        safety.get(
            "blockedRealExecutionCount",
            fallback_safety.get("blockedRealExecutionCount", 0),
        )
        or 0
    )
    required_manifest_safety = {
        "enabledEnvVars": [],
        "externalWritesEnabled": False,
        "realExecutionEnabled": False,
    }
    latest_all_scope = kpi_evidence.get("latestAuthorizedAllScope") or {}
    old_host_action_export = task_evidence.get("oldHostActionExport") or {}
    source_search_latest = task_evidence.get("sourceSearchLatest") or {}
    export_commands = list(old_host_action_export.get("commands") or [])
    required_artifacts = list(old_host_action_export.get("requiredArtifacts") or [])
    parser_http_endpoint = old_host_action_export.get("parserHttpEndpoint")
    decision_manifest_template_command = (
        r"C:\Users\Administrator\anaconda3\python.exe "
        r"backend\mwkj2_go_live_decision_manifest.py --template"
    )
    decision_manifest_validate_command = (
        r"C:\Users\Administrator\anaconda3\python.exe "
        r"backend\mwkj2_go_live_decision_manifest.py --validate <manifest.json>"
    )
    decision_manifest_preview_command = (
        r"C:\Users\Administrator\anaconda3\python.exe "
        r"backend\mwkj2_go_live_decision_manifest.py --preview <manifest.json>"
    )
    decision_manifest_shortcut_command = (
        r"C:\Users\Administrator\anaconda3\python.exe "
        r"backend\mwkj2_go_live_decision_manifest.py --from-shortcuts A+D "
        r"--approved-by <owner> --approved-at <iso-time> --retire-reason <reason>"
    )
    decision_manifest_shortcut_xml_command = (
        r"C:\Users\Administrator\anaconda3\python.exe "
        r"backend\mwkj2_go_live_decision_manifest.py --from-shortcuts A+C "
        r"--task-xml <exported-task.xml> --approved-by <owner> --approved-at <iso-time>"
    )
    decision_manifest_reply_command = (
        r"C:\Users\Administrator\anaconda3\python.exe "
        r'backend\mwkj2_go_live_decision_manifest.py --from-reply "A+D '
        r'approvedBy=<owner> approvedAt=<iso-time> retireReason=<reason>"'
    )
    decision_manifest_http_endpoints = {
        "template": "GET /api/mwkj2-tasks/go-live-decision-manifest/template",
        "validate": "POST /api/mwkj2-tasks/go-live-decision-manifest/validate",
        "preview": "POST /api/mwkj2-tasks/go-live-decision-manifest/preview",
        "fromShortcuts": "POST /api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts",
    }
    decision_manifest_template = build_decision_manifest_template()
    decision_manifest_template_json_lines = json.dumps(
        decision_manifest_template,
        ensure_ascii=False,
        indent=2,
    ).splitlines()
    decision_manifest_required_inputs = build_decision_manifest_required_inputs()
    decision_manifest_evidence_fields = (
        decision_manifest_required_inputs.get("evidenceFields") or {}
    )
    decision_manifest_fingerprint = {
        "version": DECISION_FINGERPRINT_VERSION,
        "fields": list(DECISION_FINGERPRINT_FIELDS),
        "canonicalization": "stable-json-sha256",
        "validateReturnsFingerprint": True,
        "previewReturnsFingerprint": True,
        "automaticApplicationAllowed": False,
    }
    decision_manifest_preview_outputs = {
        "applicationPlan": {
            "readOnly": True,
            "source": "decision manifest preview response",
            "automaticApplicationAllowed": False,
        },
        "manualChangeSet": {
            "readOnly": True,
            "source": "decision manifest preview response",
            "automaticApplicationAllowed": False,
            "contains": [
                "kpi-rebaseline-contract",
                "legacy-task-retire-from-cutover",
                "legacy-task-implement-wrapper-from-export",
                "rerun-local-prelaunch-gate",
                "rerun-authorized-full-gate",
            ],
        },
    }
    latest_all_scope_line = "n/a"
    if latest_all_scope:
        latest_all_scope_line = (
            f"{latest_all_scope.get('checks')} checks; "
            f"{latest_all_scope.get('passed')} passed; "
            f"failed: {latest_all_scope.get('failed') or []}"
        )

    markdown_lines = [
        "# mwkj2 Route C Go-Live Sign-Off Packet",
        "",
        "- readOnly: true",
        f"- legacyRunnerStarted: {str(legacy_runner_started).lower()}",
        f"- externalWrites: {external_writes}",
        f"- route: {decision_packet.get('route') or 'Route C'}",
        f"- goLiveAllowed: {str(readiness.get('goLiveAllowed')).lower()}",
        f"- defaultPosture: {decision_packet.get('defaultPosture') or 'dry-run-only'}",
        f"- blockingDecisionCount: {len(blocking_decisions)}",
        f"- latestAuthorizedAllScope: {latest_all_scope_line}",
        "",
        "## Verification Commands",
        f"- local: {verification_commands.get('local') or 'n/a'}",
        f"- all: {verification_commands.get('all') or 'n/a'}",
        "",
        "## Next Actions",
        *[f"- {item}" for item in next_actions],
        "",
        "## User Decision Shortcuts",
        f"- readOnly: {str(bool(user_decision_shortcuts.get('readOnly'))).lower()}",
        f"- automaticApplicationAllowed: {str(bool(user_decision_shortcuts.get('automaticApplicationAllowed'))).lower()}",
        f"- validCombinations: {user_decision_shortcuts.get('validCombinations') or []}",
        *_shortcut_lines(user_decision_shortcuts),
        "",
        "## User Decision Reply Templates",
        *_reply_template_lines(reply_templates),
        "",
        "## Blocking Decisions",
        "",
        "### KPI Snapshot",
        f"- case: {kpi_evidence.get('case') or 'bi.may_2026_profit_cny'}",
        f"- caseCount: {kpi_evidence.get('caseCount') or len(kpi_cases)}",
        f"- failedCaseIds: {kpi_evidence.get('failedCaseIds') or []}",
        f"- actual: {_format_money(kpi_evidence.get('latestKnownActual'))}",
        f"- expected: {_format_money(kpi_evidence.get('signedExpected'))}",
        f"- delta: {_format_money(kpi_evidence.get('delta'))}",
        f"- unit: {kpi_evidence.get('unit') or 'n/a'}",
        "- cases:",
        *_format_kpi_case_lines(kpi_cases),
        f"- explainCommand: {kpi_evidence.get('explainCommand') or 'n/a'}",
        f"- explainHttpEndpoint: {kpi_evidence.get('explainHttpEndpoint') or 'n/a'}",
        "",
        "### Legacy Task Action",
        f"- taskName: {task_evidence.get('taskName') or 'n/a'}",
        f"- decision: {legacy_task_decision.get('decision') or 'n/a'}",
        f"- retiredFromCutover: {_format_bool(bool(legacy_task_decision))}",
        f"- retireReason: {legacy_task_decision.get('retireReason') or 'n/a'}",
        f"- requiredDecision: {task_evidence.get('requiredDecision') or 'n/a'}",
        f"- sourceSearchRoot: {source_search_latest.get('legacyRoot') or 'n/a'}",
        f"- registryOnlyTaskDefinition: {_format_bool(source_search_latest.get('registryOnlyTaskDefinition'))}",
        f"- genericNasMirrorNotTaskAction: {_format_bool(source_search_latest.get('genericNasMirrorNotTaskAction'))}",
        f"- requiresOldHostActionExport: {_format_bool(source_search_latest.get('requiresOldHostActionExport'))}",
        f"- oldHostActionExport: {old_host_action_export.get('where') or 'n/a'}",
        f"- requiredArtifacts: {required_artifacts}",
        "- exportCommands:",
        *[f"  - {command}" for command in export_commands],
        f"- parserCommand: {old_host_action_export.get('parserCommand') or 'n/a'}",
        f"- parserHttpEndpoint: {parser_http_endpoint or 'n/a'}",
        "",
        "### Options",
        *_decision_lines(blocking_decisions),
        "",
        "### Decision Manifest",
        f"- templateCommand: {decision_manifest_template_command}",
        f"- validateCommand: {decision_manifest_validate_command}",
        f"- previewCommand: {decision_manifest_preview_command}",
        f"- shortcutCommand: {decision_manifest_shortcut_command}",
        f"- shortcutXmlCommand: {decision_manifest_shortcut_xml_command}",
        f"- replyCommand: {decision_manifest_reply_command}",
        f"- templateHttpEndpoint: {decision_manifest_http_endpoints['template']}",
        f"- validateHttpEndpoint: {decision_manifest_http_endpoints['validate']}",
        f"- previewHttpEndpoint: {decision_manifest_http_endpoints['preview']}",
        f"- fromShortcutsHttpEndpoint: {decision_manifest_http_endpoints['fromShortcuts']}",
        "- embeddedTemplate: decisionManifest.template",
        "- parserEvidencePacketTarget: legacyTaskAction.parserReport",
        f"- decisionFingerprintVersion: {decision_manifest_fingerprint['version']}",
        f"- decisionFingerprintFields: {decision_manifest_fingerprint['fields']}",
        "- decisionFingerprintSource: validate/preview response",
        "- previewReturnsApplicationPlan: true",
        "- previewReturnsManualChangeSet: true",
        "- manualChangeSetAutomaticApplicationAllowed: false",
        "- manualChangeSetSource: decision manifest preview response",
        "",
        "## Decision Manifest Template JSON",
        "```json",
        *decision_manifest_template_json_lines,
        "```",
        "",
        "## Required Manifest Inputs",
        "- kpiSnapshot.decision: accept-live-kpi-as-new-baseline | investigate-legacy-expected-drift",
        "- kpiSnapshot.approvedBy / kpiSnapshot.approvedAt: required when accepting live KPI baseline",
        "- legacyTaskAction.decision: export-action | retire-task",
        "- legacyTaskAction.parserReport: required when export-action, use the Windows Task parser evidence packet",
        "- legacyTaskAction.retireReason / approvedBy / approvedAt: required when retire-task",
        "- safety.enabledEnvVars: []",
        "- safety.externalWritesEnabled: false",
        "- safety.realExecutionEnabled: false",
        "",
        "## Immutable Evidence Fields",
        f"- readOnly: {str(bool(decision_manifest_evidence_fields.get('readOnly'))).lower()}",
        f"- source: {decision_manifest_evidence_fields.get('source') or 'n/a'}",
        "- fields:",
        *[
            f"  - {field}"
            for field in decision_manifest_evidence_fields.get("immutable") or []
        ],
        f"- detail: {decision_manifest_evidence_fields.get('detail') or 'n/a'}",
        "",
        "## Non-Blocking Decisions",
        *_decision_lines(nonblocking_decisions),
        "",
        "## Safety",
        "- Do not enable any real-execution env gate until the matching decision is approved and the old runner is stopped.",
        f"- requiredManifestSafety: {required_manifest_safety}",
        f"- enabledEnvVars: {enabled_env_vars}",
        f"- externalWritesEnabled: {str(external_writes_enabled).lower()}",
        f"- realExecutionEnabled: {str(real_execution_enabled).lower()}",
        f"- portalRealExecutionEnabledCount: {portal_real_execution_enabled_count}",
        f"- blockedRealExecutionCount: {blocked_real_execution_count}",
    ]

    return {
        "readOnly": True,
        "legacyRunnerStarted": legacy_runner_started,
        "externalWrites": external_writes,
        "route": decision_packet.get("route") or "Route C",
        "goLiveAllowed": bool(readiness.get("goLiveAllowed")),
        "defaultPosture": decision_packet.get("defaultPosture") or "dry-run-only",
        "blockingDecisionCount": len(blocking_decisions),
        "blockingDecisions": blocking_decisions,
        "nonBlockingDecisions": nonblocking_decisions,
        "userDecisionShortcuts": user_decision_shortcuts,
        "kpi": {
            "case": kpi_evidence.get("case"),
            "caseCount": kpi_evidence.get("caseCount") or len(kpi_cases),
            "failedCaseIds": kpi_evidence.get("failedCaseIds") or [],
            "cases": kpi_cases,
            "actual": kpi_evidence.get("latestKnownActual"),
            "expected": kpi_evidence.get("signedExpected"),
            "delta": kpi_evidence.get("delta"),
            "unit": kpi_evidence.get("unit"),
            "explainCommand": kpi_evidence.get("explainCommand"),
            "explainHttpEndpoint": kpi_evidence.get("explainHttpEndpoint"),
        },
        "legacyTask": {
            "taskName": task_evidence.get("taskName"),
            "decision": legacy_task_decision.get("decision"),
            "approvedBy": legacy_task_decision.get("approvedBy"),
            "approvedAt": legacy_task_decision.get("approvedAt"),
            "retireReason": legacy_task_decision.get("retireReason"),
            "retiredFromCutover": bool(legacy_task_decision),
            "requiredDecision": task_evidence.get("requiredDecision"),
            "sourceSearchLatest": source_search_latest,
            "oldHostActionExport": old_host_action_export,
        },
        "gate": {
            "latestAuthorizedAllScope": latest_all_scope,
        },
        "nextActions": next_actions,
        "verificationCommands": verification_commands,
        "decisionManifest": {
            "templateCommand": decision_manifest_template_command,
            "validateCommand": decision_manifest_validate_command,
            "previewCommand": decision_manifest_preview_command,
            "shortcutCommand": decision_manifest_shortcut_command,
            "shortcutXmlCommand": decision_manifest_shortcut_xml_command,
            "replyCommand": decision_manifest_reply_command,
            "httpEndpoints": decision_manifest_http_endpoints,
            "template": decision_manifest_template,
            "requiredInputs": decision_manifest_required_inputs,
            "fingerprint": decision_manifest_fingerprint,
            "previewOutputs": decision_manifest_preview_outputs,
        },
        "safety": {
            "requiredManifestSafety": required_manifest_safety,
            "externalWritesEnabled": external_writes_enabled,
            "realExecutionEnabled": real_execution_enabled,
            "enabledEnvVars": enabled_env_vars,
            "portalRealExecutionEnabledCount": portal_real_execution_enabled_count,
            "blockedRealExecutionCount": blocked_real_execution_count,
        },
        "markdown": "\n".join(markdown_lines).strip() + "\n",
    }


def run_cli() -> None:
    from mwkj2_tasks.prelaunch import build_prelaunch_readiness_report

    parser = argparse.ArgumentParser(description="Print the mwkj2 Route C go-live sign-off packet.")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args()

    packet = build_signoff_packet(build_prelaunch_readiness_report())
    if args.format == "json":
        print(json.dumps(packet, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(packet["markdown"], end="")


if __name__ == "__main__":
    run_cli()
