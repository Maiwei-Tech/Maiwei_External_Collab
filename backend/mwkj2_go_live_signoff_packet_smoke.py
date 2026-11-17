from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_go_live_signoff_packet import build_signoff_packet  # noqa: E402
from mwkj2_go_live_decision_manifest import (  # noqa: E402
    DECISION_FINGERPRINT_VERSION,
    KPI_DECISIONS,
    TASK_NAME_ARTWORK_IMAGE_SYNC,
)
from mwkj2_kpi_snapshot_contract import (  # noqa: E402
    KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE,
    KPI_PROFIT_LATEST_KNOWN_ACTUAL,
    KPI_PROFIT_SNAPSHOT_CASE,
    KPI_PROFIT_SNAPSHOT_DELTA,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS,
)
from mwkj2_tasks.prelaunch import _build_user_decision_shortcuts  # noqa: E402


def run_signoff_packet_smoke() -> None:
    local_gate_command = (
        r"C:\Users\Administrator\anaconda3\python.exe "
        r"backend\mwkj2_prelaunch_smoke.py --scope local"
    )
    full_gate_command = (
        r"C:\Users\Administrator\anaconda3\python.exe "
        r"backend\mwkj2_prelaunch_smoke.py --scope all"
    )
    readiness = {
        "goLiveAllowed": True,
        "verificationCommands": {
            "local": local_gate_command,
            "all": full_gate_command,
        },
        "blockers": [],
        "decisionPacket": {
            "route": "Route C",
            "defaultPosture": "dry-run-only",
            "blockingDecisions": [],
            "kpiSnapshotStatus": {
                "case": KPI_PROFIT_SNAPSHOT_CASE.name,
                "latestKnownActual": KPI_PROFIT_LATEST_KNOWN_ACTUAL,
                "signedExpected": KPI_PROFIT_SNAPSHOT_CASE.expected,
                "delta": KPI_PROFIT_SNAPSHOT_DELTA,
                "unit": KPI_PROFIT_SNAPSHOT_CASE.unit,
                "cases": [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES],
                "caseCount": len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES),
                "failedCaseIds": list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS),
                "explainCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_kpi_snapshot_explain.py",
                "explainHttpEndpoint": "/api/mwkj2-tasks/kpi-snapshot/explain",
                "latestAuthorizedAllScope": dict(KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE),
                "status": "signed-baseline-current",
            },
            "retiredDecisions": {
                "legacy-task-action-unresolved": {
                    "id": "legacy-task-action-unresolved",
                    "taskName": "每日美工图片同步",
                    "decision": "retire-task",
                    "approvedBy": "user-chat",
                    "approvedAt": "2026-06-09",
                    "retireReason": "用户确认“不要管他”: Route C cutover 不再包装或迁移该任务。",
                    "options": ["retire-task"],
                    "blockingGoLiveNow": False,
                    "evidence": {
                        "taskName": "每日美工图片同步",
                        "requiredDecision": "export-action-or-retire-task",
                        "oldHostActionExport": {
                            "where": "actual legacy runner host",
                            "commands": [
                                "Export-ScheduledTask -TaskName \"每日美工图片同步\"",
                                "(Get-ScheduledTask -TaskName \"每日美工图片同步\").Actions | Format-List *",
                            ],
                            "requiredArtifacts": [
                                "Task XML",
                                "Actions.Execute",
                                "Actions.Arguments",
                            ],
                            "parserCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_windows_task_action_parser.py <exported-task.xml>",
                            "parserHttpEndpoint": "/api/mwkj2-tasks/windows-task-action/parse",
                        },
                        "sourceSearchLatest": {
                            "legacyRoot": r"C:\Users\Administrator\Downloads\mwkj2\mwkj2",
                            "scope": "old routes.js, task_tracker.js, lib, scripts, docs, logs, maiweiautoSP, CLAUDE.md/AGENTS.md/archive docs; excluding node_modules/temp/dist/__pycache__",
                            "registryOnlyTaskDefinition": True,
                            "genericNasMirrorNotTaskAction": True,
                            "requiresOldHostActionExport": True,
                        },
                    },
                },
            },
            "nonBlockingDecisions": [
                {
                    "id": "currency-rate-missing-policy",
                    "options": ["keep-portal-coalesce-1", "match-legacy-drop-to-0"],
                }
            ],
            "userDecisionShortcuts": _build_user_decision_shortcuts(),
            "safetyGates": {
                "realExecutionEnabled": False,
                "externalWritesEnabled": False,
                "enabledEnvVars": [],
                "portalRealExecutionEnabledCount": 0,
                "blockedRealExecutionCount": 52,
            },
        },
        "nextActions": [
            "Keep the accepted KPI live baseline under snapshot smoke so future data drift is caught before shutdown.",
            "Keep the retired artwork image sync task out of Route C wrapper scope; do not enable a portal replacement for it.",
            "Keep SP/legacy task cutover env vars disabled until exactly one old writer has been stopped and the portal path is verified.",
        ],
    }
    packet = build_signoff_packet(readiness)
    user_decision_shortcuts = packet.get("userDecisionShortcuts") or {}
    shortcut_legend = user_decision_shortcuts.get("shortcutLegend") or {}
    reply_templates = user_decision_shortcuts.get("requiredUserInputsByCombination") or {}
    checks = {
        "read_only": packet.get("readOnly") is True
        and "readOnly: true" in packet["markdown"],
        "no_side_effects": packet.get("legacyRunnerStarted") is False
        and packet.get("externalWrites", {}).get("scripts") is False
        and packet.get("externalWrites", {}).get("feishu") is False
        and packet.get("externalWrites", {}).get("amazonAds") is False
        and packet.get("externalWrites", {}).get("businessDb") is False
        and packet.get("externalWrites", {}).get("nas") is False
        and "legacyRunnerStarted: false" in packet["markdown"]
        and "externalWrites: {'scripts': False, 'feishu': False, 'amazonAds': False, 'businessDb': False, 'nas': False}"
        in packet["markdown"],
        "go_live_allowed": packet["goLiveAllowed"] is True,
        "next_actions_in_packet": packet["nextActions"] == readiness["nextActions"]
        and "## Next Actions" in packet["markdown"]
        and "Keep the accepted KPI live baseline under snapshot smoke"
        in packet["markdown"]
        and "Keep the retired artwork image sync task out of Route C wrapper scope"
        in packet["markdown"]
        and "Keep SP/legacy task cutover env vars disabled"
        in packet["markdown"],
        "blocking_count": packet["blockingDecisionCount"] == 0
        and packet["blockingDecisions"] == [],
        "kpi_status": packet["kpi"]["caseCount"] == 0
        and packet["kpi"]["failedCaseIds"] == []
        and packet["kpi"]["actual"] == 1331761.84
        and packet["kpi"]["expected"] == 1331761.84
        and packet["kpi"]["delta"] == 0.0,
        "task_retired_decision": packet["legacyTask"]["decision"] == "retire-task"
        and packet["legacyTask"]["retiredFromCutover"] is True
        and packet["legacyTask"]["approvedBy"] == "user-chat"
        and "不要管他" in packet["legacyTask"]["retireReason"]
        and "decision: retire-task" in packet["markdown"]
        and "retiredFromCutover: true" in packet["markdown"],
        "markdown_kpi": "1331761.84" in packet["markdown"]
        and "failedCaseIds: []" in packet["markdown"]
        and "caseCount: 0" in packet["markdown"]
        and "unit: CNY" in packet["markdown"]
        and packet["kpi"]["caseCount"] == 0
        and packet["kpi"]["failedCaseIds"] == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        and len(packet["kpi"]["cases"]) == 0
        and packet["kpi"]["delta"] == 0.0
        and packet["kpi"]["unit"] == "CNY"
        and "/api/mwkj2-tasks/kpi-snapshot/explain" in packet["markdown"]
        and packet["kpi"]["explainHttpEndpoint"] == "/api/mwkj2-tasks/kpi-snapshot/explain",
        "markdown_task": "每日美工图片同步" in packet["markdown"],
        "task_export_in_packet": packet["legacyTask"]["oldHostActionExport"]["where"]
        == "actual legacy runner host"
        and "Export-ScheduledTask" in packet["markdown"]
        and "Actions.Execute" in packet["markdown"]
        and "mwkj2_windows_task_action_parser.py" in packet["markdown"]
        and "/api/mwkj2-tasks/windows-task-action/parse" in packet["markdown"],
        "task_source_search_in_packet": packet["legacyTask"]["sourceSearchLatest"]["registryOnlyTaskDefinition"]
        is True
        and packet["legacyTask"]["sourceSearchLatest"]["genericNasMirrorNotTaskAction"] is True
        and "CLAUDE.md/AGENTS.md/archive docs"
        in packet["legacyTask"]["sourceSearchLatest"]["scope"]
        and "registryOnlyTaskDefinition: true" in packet["markdown"]
        and "genericNasMirrorNotTaskAction: true" in packet["markdown"],
        "decision_manifest_commands": "mwkj2_go_live_decision_manifest.py --template"
        in packet["markdown"]
        and "mwkj2_go_live_decision_manifest.py --validate <manifest.json>"
        in packet["markdown"]
        and "mwkj2_go_live_decision_manifest.py --preview <manifest.json>"
        in packet["markdown"]
        and "mwkj2_go_live_decision_manifest.py --from-shortcuts A+D"
        in packet["markdown"]
        and "mwkj2_go_live_decision_manifest.py --from-shortcuts A+C --task-xml <exported-task.xml>"
        in packet["markdown"]
        and "mwkj2_go_live_decision_manifest.py --from-reply"
        in packet["markdown"]
        and "GET /api/mwkj2-tasks/go-live-decision-manifest/template" in packet["markdown"]
        and "POST /api/mwkj2-tasks/go-live-decision-manifest/validate" in packet["markdown"]
        and "POST /api/mwkj2-tasks/go-live-decision-manifest/preview" in packet["markdown"]
        and "POST /api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts"
        in packet["markdown"]
        and packet["decisionManifest"]["templateCommand"].endswith("--template"),
        "decision_manifest_shortcut_xml_command": packet["decisionManifest"][
            "shortcutXmlCommand"
        ].endswith("--from-shortcuts A+C --task-xml <exported-task.xml> --approved-by <owner> --approved-at <iso-time>"),
        "decision_manifest_reply_command": "--from-reply"
        in packet["decisionManifest"]["replyCommand"]
        and "A+D approvedBy=<owner>" in packet["decisionManifest"]["replyCommand"],
        "decision_manifest_preview_command": packet["decisionManifest"]["previewCommand"].endswith(
            "--preview <manifest.json>"
        ),
        "decision_manifest_http_endpoints": packet["decisionManifest"]["httpEndpoints"]
        == {
            "template": "GET /api/mwkj2-tasks/go-live-decision-manifest/template",
            "validate": "POST /api/mwkj2-tasks/go-live-decision-manifest/validate",
            "preview": "POST /api/mwkj2-tasks/go-live-decision-manifest/preview",
            "fromShortcuts": "POST /api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts",
        },
        "decision_manifest_embedded_template": packet["decisionManifest"]["template"]["route"]
        == "Route C"
        and packet["decisionManifest"]["template"]["readOnly"] is True
        and packet["decisionManifest"]["template"]["legacyRunnerStarted"] is False
        and packet["decisionManifest"]["template"]["externalWrites"]["scripts"] is False
        and packet["decisionManifest"]["template"]["safety"]["enabledEnvVars"] == []
        and packet["decisionManifest"]["template"]["safety"]["externalWritesEnabled"] is False
        and packet["decisionManifest"]["template"]["safety"]["realExecutionEnabled"] is False
        and packet["decisionManifest"]["template"]["legacyTaskAction"]["taskName"]
        == TASK_NAME_ARTWORK_IMAGE_SYNC
        and "embeddedTemplate: decisionManifest.template" in packet["markdown"]
        and "parserEvidencePacketTarget: legacyTaskAction.parserReport" in packet["markdown"]
        and "## Decision Manifest Template JSON" in packet["markdown"]
        and '"route": "Route C"' in packet["markdown"]
        and '"kpiSnapshot": {' in packet["markdown"]
        and '"legacyTaskAction": {' in packet["markdown"]
        and '"safety": {' in packet["markdown"],
        "decision_manifest_required_inputs": packet["decisionManifest"]["requiredInputs"][
            "readOnly"
        ]
        is True
        and packet["decisionManifest"]["requiredInputs"]["kpiSnapshot"][0]["field"]
        == "kpiSnapshot.decision"
        and set(packet["decisionManifest"]["requiredInputs"]["kpiSnapshot"][0]["options"])
        == KPI_DECISIONS
        and packet["decisionManifest"]["requiredInputs"]["legacyTaskAction"][0]["field"]
        == "legacyTaskAction.decision"
        and set(packet["decisionManifest"]["requiredInputs"]["legacyTaskAction"][0]["options"])
        == {"export-action", "retire-task"}
        and packet["decisionManifest"]["requiredInputs"]["legacyTaskAction"][1]["field"]
        == "legacyTaskAction.parserReport"
        and packet["decisionManifest"]["requiredInputs"]["legacyTaskAction"][1]["source"]
        == "windows-task-action parser evidence packet"
        and packet["decisionManifest"]["requiredInputs"]["safety"][0]["field"]
        == "safety.enabledEnvVars"
        and packet["decisionManifest"]["requiredInputs"]["safety"][0]["mustEqual"] == []
        and packet["decisionManifest"]["requiredInputs"]["evidenceFields"]["readOnly"] is True
        and "kpiSnapshot.cases"
        in packet["decisionManifest"]["requiredInputs"]["evidenceFields"]["immutable"]
        and packet["decisionManifest"]["requiredInputs"]["evidenceFields"]["source"]
        == "backend/mwkj2_kpi_snapshot_contract.py"
        and "## Required Manifest Inputs" in packet["markdown"]
        and "kpiSnapshot.decision" in packet["markdown"]
        and "legacyTaskAction.parserReport" in packet["markdown"]
        and "safety.enabledEnvVars" in packet["markdown"]
        and "## Immutable Evidence Fields" in packet["markdown"]
        and "source: backend/mwkj2_kpi_snapshot_contract.py" in packet["markdown"]
        and "kpiSnapshot.failedCaseIds" in packet["markdown"],
        "decision_manifest_fingerprint_metadata": packet["decisionManifest"]["fingerprint"][
            "version"
        ]
        == DECISION_FINGERPRINT_VERSION
        and packet["decisionManifest"]["fingerprint"]["fields"]
        == ["route", "kpiSnapshot", "legacyTaskAction", "safety"]
        and packet["decisionManifest"]["fingerprint"]["validateReturnsFingerprint"] is True
        and packet["decisionManifest"]["fingerprint"]["previewReturnsFingerprint"] is True
        and "decisionFingerprintVersion: mwkj2-go-live-decision-manifest-v1"
        in packet["markdown"]
        and "decisionFingerprintFields: ['route', 'kpiSnapshot', 'legacyTaskAction', 'safety']"
        in packet["markdown"],
        "decision_manifest_preview_outputs": packet["decisionManifest"]["previewOutputs"][
            "manualChangeSet"
        ]["readOnly"]
        is True
        and packet["decisionManifest"]["previewOutputs"]["manualChangeSet"][
            "automaticApplicationAllowed"
        ]
        is False
        and "previewReturnsManualChangeSet: true" in packet["markdown"]
        and "manualChangeSetAutomaticApplicationAllowed: false" in packet["markdown"],
        "user_decision_shortcuts": user_decision_shortcuts.get("readOnly") is True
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
        and "## User Decision Shortcuts" in packet["markdown"]
        and "automaticApplicationAllowed: false" in packet["markdown"]
        and "A+C" in packet["markdown"]
        and "A: kpiSnapshot.decision = accept-live-kpi-as-new-baseline"
        in packet["markdown"]
        and "D: legacyTaskAction.decision = retire-task" in packet["markdown"],
        "user_decision_reply_templates": reply_templates.get("A+C", {}).get("requiredInputs")
        == ["approvedBy", "approvedAt", "taskXml or taskXmlPath"]
        and "taskXmlPath" in reply_templates.get("A+C", {}).get("replyExample", "")
        and "taskXmlPath" in reply_templates.get("A+C", {}).get("draftHttpBody", {}).get("reply", "")
        and reply_templates.get("A+D", {}).get("requiredInputs")
        == ["approvedBy", "approvedAt", "retireReason"]
        and reply_templates.get("B+C", {}).get("requiredInputs")
        == ["taskXml or taskXmlPath"]
        and "taskXmlPath" in reply_templates.get("B+C", {}).get("replyExample", "")
        and reply_templates.get("B+C", {}).get("knownBlockersAfterDraft")
        == []
        and reply_templates.get("B+D", {}).get("requiredInputs")
        == ["taskApprovedBy", "taskApprovedAt", "retireReason"]
        and reply_templates.get("B+D", {}).get("knownBlockersAfterDraft") == []
        and reply_templates.get("A+D", {}).get("automaticApplicationAllowed") is False
        and "## User Decision Reply Templates" in packet["markdown"]
        and "A+C requiredInputs: ['approvedBy', 'approvedAt', 'taskXml or taskXmlPath']"
        in packet["markdown"]
        and "taskXmlPath=<exported-task.xml>" in packet["markdown"]
        and "A+D requiredInputs: ['approvedBy', 'approvedAt', 'retireReason']" in packet["markdown"]
        and "B+D requiredInputs: ['taskApprovedBy', 'taskApprovedAt', 'retireReason']"
        in packet["markdown"],
        "gate_summary": packet["gate"]["latestAuthorizedAllScope"]["checks"] == 45
        and packet["gate"]["latestAuthorizedAllScope"]["passed"] == 45
        and packet["gate"]["latestAuthorizedAllScope"]["failed"] == [],
        "markdown_gate_summary": "45 checks; 45 passed" in packet["markdown"],
        "safety_closed": packet["safety"]["enabledEnvVars"] == []
        and packet["safety"]["externalWritesEnabled"] is False
        and packet["safety"]["realExecutionEnabled"] is False
        and "externalWritesEnabled: false" in packet["markdown"]
        and "realExecutionEnabled: false" in packet["markdown"]
        and "portalRealExecutionEnabledCount: 0" in packet["markdown"]
        and "blockedRealExecutionCount: 52" in packet["markdown"]
        and "requiredManifestSafety" in packet["markdown"]
        and packet["safety"]["portalRealExecutionEnabledCount"] == 0
        and packet["safety"]["blockedRealExecutionCount"] == 52,
        "verification_commands": packet.get("verificationCommands") == {
            "local": local_gate_command,
            "all": full_gate_command,
        }
        and local_gate_command in packet["markdown"]
        and full_gate_command in packet["markdown"],
        "nonblocking_policy": "currency-rate-missing-policy" in packet["markdown"],
    }
    for name, ok in checks.items():
        print(f"MWKJ2_GO_LIVE_SIGNOFF_PACKET_CHECK {name} {str(ok).lower()}")
    if not all(checks.values()):
        raise SystemExit("MWKJ2_GO_LIVE_SIGNOFF_PACKET_SMOKE_FAILED")
    print("MWKJ2_GO_LIVE_SIGNOFF_PACKET_SMOKE_OK")


if __name__ == "__main__":
    run_signoff_packet_smoke()
