from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mwkj2_go_live_decision_manifest as manifest_module  # noqa: E402
from mwkj2_go_live_decision_manifest import (  # noqa: E402
    KPI_DECISIONS,
    TASK_NAME_ARTWORK_IMAGE_SYNC,
    build_decision_manifest_template,
    build_decision_manifest_from_shortcuts,
    build_decision_manifest_preview,
    validate_decision_manifest,
)
from mwkj2_kpi_snapshot_contract import (  # noqa: E402
    KPI_PROFIT_LATEST_KNOWN_ACTUAL,
    KPI_PROFIT_SNAPSHOT_CASE,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS,
)
from mwkj2_tasks.prelaunch import build_prelaunch_readiness_report  # noqa: E402
from mwkj2_windows_task_action_parser import build_windows_task_action_parse_packet  # noqa: E402
from mwkj2_windows_task_action_parser_smoke import SAMPLE_TASK_XML  # noqa: E402


def _run_cli(payload: dict, mode: str = "--validate") -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
        path = Path(handle.name)
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "backend/mwkj2_go_live_decision_manifest.py",
                mode,
                str(path),
            ],
            cwd=Path(__file__).resolve().parents[1],
            text=True,
            capture_output=True,
        )
    finally:
        path.unlink(missing_ok=True)
    if completed.returncode != 0:
        raise SystemExit(
            "MWKJ2_GO_LIVE_DECISION_MANIFEST_CLI_FAILED "
            f"{completed.returncode}: {completed.stderr or completed.stdout}"
        )
    return json.loads(completed.stdout)


def _run_shortcut_cli(shortcut: str, *extra_args: str) -> dict:
    completed = subprocess.run(
        [
            sys.executable,
            "backend/mwkj2_go_live_decision_manifest.py",
            "--from-shortcuts",
            shortcut,
            *extra_args,
        ],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
    )
    if completed.returncode != 0:
        raise SystemExit(
            "MWKJ2_GO_LIVE_DECISION_MANIFEST_SHORTCUT_CLI_FAILED "
            f"{completed.returncode}: {completed.stderr or completed.stdout}"
        )
    return json.loads(completed.stdout)


def _run_reply_cli(reply: str) -> dict:
    completed = subprocess.run(
        [
            sys.executable,
            "backend/mwkj2_go_live_decision_manifest.py",
            "--from-reply",
            reply,
        ],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
    )
    if completed.returncode != 0:
        raise SystemExit(
            "MWKJ2_GO_LIVE_DECISION_MANIFEST_REPLY_CLI_FAILED "
            f"{completed.returncode}: {completed.stderr or completed.stdout}"
        )
    return json.loads(completed.stdout)


def _run_shortcut_cli_with_xml(shortcut: str, task_xml: str, *extra_args: str) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-8") as handle:
        handle.write(task_xml)
        path = Path(handle.name)
    try:
        return _run_shortcut_cli(shortcut, "--task-xml", str(path), *extra_args)
    finally:
        path.unlink(missing_ok=True)


def _is_sha256_hex(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(
        item in "0123456789abcdef" for item in value
    )


def run_decision_manifest_smoke() -> None:
    template = build_decision_manifest_template()
    incomplete = validate_decision_manifest(template)

    retire_manifest = build_decision_manifest_template()
    retire_manifest["kpiSnapshot"].update(
        {
            "decision": "accept-live-kpi-as-new-baseline",
            "approvedBy": "business-owner",
            "approvedAt": "2026-06-09T10:00:00+08:00",
        }
    )
    retire_manifest["legacyTaskAction"].update(
        {
            "decision": "retire-task",
            "retireReason": "Confirmed no longer used after mwkj2 shutdown.",
            "approvedBy": "ops-owner",
            "approvedAt": "2026-06-09T10:05:00+08:00",
        }
    )
    retire_result = validate_decision_manifest(retire_manifest)
    retire_result_repeat = validate_decision_manifest(deepcopy(retire_manifest))
    retire_preview = build_decision_manifest_preview(
        retire_manifest,
        build_prelaunch_readiness_report(env={}),
    )
    retire_cli_result = _run_cli(retire_manifest)
    retire_cli_preview = _run_cli(retire_manifest, mode="--preview")

    placeholder_manifest = build_decision_manifest_template()
    placeholder_manifest["kpiSnapshot"].update(
        {
            "decision": "accept-live-kpi-as-new-baseline",
            "approvedBy": "TODO",
            "approvedAt": "<approval-time>",
        }
    )
    placeholder_manifest["legacyTaskAction"].update(
        {
            "decision": "retire-task",
            "retireReason": "Confirmed no longer used after mwkj2 shutdown.",
            "approvedBy": "<ops-owner>",
            "approvedAt": "not-a-date",
        }
    )
    placeholder_result = validate_decision_manifest(placeholder_manifest)

    tampered_evidence_manifest = deepcopy(retire_manifest)
    tampered_evidence_manifest["kpiSnapshot"]["delta"] = 1
    tampered_evidence_manifest["kpiSnapshot"]["unit"] = "USD"
    tampered_evidence_manifest["kpiSnapshot"]["latestAuthorizedAllScope"] = {
        "checks": 1,
        "passed": 1,
        "failed": [],
    }
    tampered_evidence_result = validate_decision_manifest(tampered_evidence_manifest)
    tampered_cases_manifest = deepcopy(retire_manifest)
    tampered_cases_manifest["kpiSnapshot"]["cases"] = [{"case": "unexpected"}]
    tampered_cases_result = validate_decision_manifest(tampered_cases_manifest)

    real_execution_manifest = deepcopy(retire_manifest)
    real_execution_manifest["safety"]["realExecutionEnabled"] = True
    real_execution_result = validate_decision_manifest(real_execution_manifest)
    missing_safety_manifest = deepcopy(retire_manifest)
    missing_safety_manifest.pop("safety")
    missing_safety_result = validate_decision_manifest(missing_safety_manifest)

    export_manifest = build_decision_manifest_template()
    export_manifest["kpiSnapshot"].update(
        {
            "decision": "accept-live-kpi-as-new-baseline",
            "approvedBy": "business-owner",
            "approvedAt": "2026-06-09T10:00:00+08:00",
        }
    )
    export_manifest["legacyTaskAction"].update(
        {
            "decision": "export-action",
            "parserReport": {
                "taskUri": f"\\{TASK_NAME_ARTWORK_IMAGE_SYNC}",
                "primaryAction": {
                    "command": "C:\\mwkj2\\scripts\\sync_artwork_images.ps1",
                    "arguments": "-DryRun",
                    "workingDirectory": "C:\\mwkj2",
                },
                "wrapperEvidence": {
                    "readyForWrapperMapping": True,
                    "missingRequiredArtifacts": [],
                    "requiredArtifactsPresent": [
                        "Task XML",
                        "TaskPath",
                        "Actions.Execute",
                        "Actions.Arguments",
                        "Principal.UserId",
                        "Principal.RunLevel",
                        "Triggers",
                    ],
                },
            },
        }
    )
    export_result = validate_decision_manifest(export_manifest)
    export_packet_manifest = deepcopy(export_manifest)
    export_packet_manifest["legacyTaskAction"]["parserReport"] = (
        build_windows_task_action_parse_packet(
            deepcopy(export_manifest["legacyTaskAction"]["parserReport"])
        )
    )
    export_packet_result = validate_decision_manifest(export_packet_manifest)
    unsafe_export_packet_manifest = deepcopy(export_packet_manifest)
    unsafe_export_packet_manifest["legacyTaskAction"]["parserReport"]["legacyRunnerStarted"] = True
    unsafe_export_packet_manifest["legacyTaskAction"]["parserReport"]["externalWrites"]["feishu"] = True
    unsafe_export_packet_result = validate_decision_manifest(unsafe_export_packet_manifest)
    wrong_task_export_manifest = deepcopy(export_manifest)
    wrong_task_export_manifest["legacyTaskAction"]["parserReport"]["taskUri"] = "\\OtherTask"
    wrong_task_export_result = validate_decision_manifest(wrong_task_export_manifest)
    missing_artifact_export_manifest = deepcopy(export_manifest)
    missing_artifact_export_manifest["legacyTaskAction"]["parserReport"]["wrapperEvidence"][
        "requiredArtifactsPresent"
    ].remove("Triggers")
    missing_artifact_export_result = validate_decision_manifest(missing_artifact_export_manifest)
    export_preview = build_decision_manifest_preview(
        export_manifest,
        build_prelaunch_readiness_report(env={}),
    )
    incomplete_preview = build_decision_manifest_preview(
        template,
        build_prelaunch_readiness_report(env={}),
    )
    enabled_gate_preview = build_decision_manifest_preview(
        retire_manifest,
        build_prelaunch_readiness_report(env={"MWKJ2_TASK_A92BIDBOOSTSCHEDULER_CUTOVER": "enabled"}),
    )
    shortcut_retire_draft = build_decision_manifest_from_shortcuts(
        "A+D",
        {
            "approvedBy": "ops-owner",
            "approvedAt": "2026-06-09T12:00:00+08:00",
            "retireReason": "Confirmed outside portal cutover scope.",
        },
        build_prelaunch_readiness_report(env={}),
    )
    shortcut_investigate_draft = build_decision_manifest_from_shortcuts(
        "B+D",
        {
            "approvedBy": "ops-owner",
            "approvedAt": "2026-06-09T12:00:00+08:00",
            "retireReason": "Confirmed outside portal cutover scope.",
        },
        build_prelaunch_readiness_report(env={}),
    )
    shortcut_export_draft = build_decision_manifest_from_shortcuts(
        "A+C",
        {
            "approvedBy": "business-owner",
            "approvedAt": "2026-06-09T12:00:00+08:00",
            "parserReport": deepcopy(export_manifest["legacyTaskAction"]["parserReport"]),
        },
        build_prelaunch_readiness_report(env={}),
    )
    shortcut_export_xml_draft = build_decision_manifest_from_shortcuts(
        "A+C",
        {
            "approvedBy": "business-owner",
            "approvedAt": "2026-06-09T12:00:00+08:00",
            "taskXml": SAMPLE_TASK_XML,
        },
        build_prelaunch_readiness_report(env={}),
    )
    shortcut_missing_export_draft = build_decision_manifest_from_shortcuts(
        "A+C",
        {
            "approvedBy": "business-owner",
            "approvedAt": "2026-06-09T12:00:00+08:00",
        },
        build_prelaunch_readiness_report(env={}),
    )
    shortcut_invalid_draft = build_decision_manifest_from_shortcuts(
        "A+X",
        {},
        build_prelaunch_readiness_report(env={}),
    )
    with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-8") as handle:
        handle.write(SAMPLE_TASK_XML)
        reply_task_xml_path = Path(handle.name)
    build_from_reply = getattr(manifest_module, "build_decision_manifest_from_reply", None)
    try:
        reply_retire_draft = (
            build_from_reply(
                'A+D approvedBy=ops-owner approvedAt=2026-06-09T12:00:00+08:00 retireReason="Confirmed excluded from portal cutover scope."',
                build_prelaunch_readiness_report(env={}),
            )
            if callable(build_from_reply)
            else {}
        )
        reply_export_xml_path_draft = (
            build_from_reply(
                f'A+C approvedBy=business-owner approvedAt=2026-06-09T12:00:00+08:00 taskXmlPath="{reply_task_xml_path}"',
                build_prelaunch_readiness_report(env={}),
            )
            if callable(build_from_reply)
            else {}
        )
        reply_investigate_draft = (
            build_from_reply(
                'B+D taskApprovedBy=ops-owner taskApprovedAt=2026-06-09T12:05:00+08:00 retireReason="Retire unresolved task while KPI remains under investigation."',
                build_prelaunch_readiness_report(env={}),
            )
            if callable(build_from_reply)
            else {}
        )
        reply_invalid_draft = (
            build_from_reply("approvedBy=ops-owner", build_prelaunch_readiness_report(env={}))
            if callable(build_from_reply)
            else {}
        )
        reply_cli_export_xml_path = _run_reply_cli(
            f'A+C approvedBy=business-owner approvedAt=2026-06-09T12:00:00+08:00 taskXmlPath="{reply_task_xml_path}"'
        )
    finally:
        reply_task_xml_path.unlink(missing_ok=True)
    shortcut_cli_retire = _run_shortcut_cli(
        "A+D",
        "--approved-by",
        "ops-owner",
        "--approved-at",
        "2026-06-09T12:00:00+08:00",
        "--retire-reason",
        "Confirmed outside portal cutover scope.",
    )
    shortcut_cli_export_xml = _run_shortcut_cli_with_xml(
        "A+C",
        SAMPLE_TASK_XML,
        "--approved-by",
        "business-owner",
        "--approved-at",
        "2026-06-09T12:00:00+08:00",
    )
    reply_cli_retire = _run_reply_cli(
        'A+D approvedBy=ops-owner approvedAt=2026-06-09T12:00:00+08:00 retireReason="Confirmed excluded from portal cutover scope."'
    )

    checks = {
        "template_route": template["route"] == "Route C",
        "template_no_side_effects": template["readOnly"] is True
        and template["legacyRunnerStarted"] is False
        and template["externalWrites"]["scripts"] is False
        and template["externalWrites"]["feishu"] is False
        and template["externalWrites"]["amazonAds"] is False
        and template["externalWrites"]["businessDb"] is False
        and template["externalWrites"]["nas"] is False,
        "template_kpi_case": template["kpiSnapshot"]["case"] == "bi.may_2026_profit_cny",
        "template_kpi_cases": template["kpiSnapshot"]["caseCount"] == 0
        and template["kpiSnapshot"]["failedCaseIds"] == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        and template["kpiSnapshot"]["cases"] == [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES],
        "template_task": template["legacyTaskAction"]["taskName"] == TASK_NAME_ARTWORK_IMAGE_SYNC,
        "template_safety_closed": template["safety"]["enabledEnvVars"] == []
        and template["safety"]["externalWritesEnabled"] is False
        and template["safety"].get("realExecutionEnabled") is False,
        "template_required_inputs": template["requiredInputs"]["readOnly"] is True
        and template["requiredInputs"]["kpiSnapshot"][0]["field"] == "kpiSnapshot.decision"
        and set(template["requiredInputs"]["kpiSnapshot"][0]["options"]) == KPI_DECISIONS
        and template["requiredInputs"]["legacyTaskAction"][0]["field"]
        == "legacyTaskAction.decision"
        and set(template["requiredInputs"]["legacyTaskAction"][0]["options"])
        == {"export-action", "retire-task"}
        and template["requiredInputs"]["legacyTaskAction"][1]["field"]
        == "legacyTaskAction.parserReport"
        and template["requiredInputs"]["safety"][0]["field"] == "safety.enabledEnvVars"
        and template["requiredInputs"]["safety"][0]["mustEqual"] == [],
        "template_required_evidence_fields": template["requiredInputs"]["evidenceFields"][
            "readOnly"
        ]
        is True
        and "kpiSnapshot.cases"
        in template["requiredInputs"]["evidenceFields"]["immutable"]
        and template["requiredInputs"]["evidenceFields"]["source"]
        == "backend/mwkj2_kpi_snapshot_contract.py",
        "incomplete_rejected": incomplete["ok"] is False
        and "kpiSnapshot.decision" in incomplete["missing"],
        "validate_required_inputs": incomplete["requiredInputs"]["readOnly"] is True
        and incomplete["requiredInputs"]["kpiSnapshot"][0]["field"] == "kpiSnapshot.decision"
        and set(incomplete["requiredInputs"]["kpiSnapshot"][0]["options"]) == KPI_DECISIONS
        and incomplete["requiredInputs"]["legacyTaskAction"][1]["field"]
        == "legacyTaskAction.parserReport"
        and incomplete["requiredInputs"]["safety"][0]["field"] == "safety.enabledEnvVars"
        and incomplete["requiredInputs"]["safety"][0]["mustEqual"] == []
        and "kpiSnapshot.failedCaseIds"
        in incomplete["requiredInputs"]["evidenceFields"]["immutable"],
        "retire_valid": retire_result["ok"] is True
        and retire_result["readOnly"] is True
        and retire_result["legacyRunnerStarted"] is False
        and retire_result["externalWrites"]["scripts"] is False
        and retire_result["wouldClearBlockers"] is True
        and retire_result["kpiSnapshot"]["caseCount"] == 0
        and retire_result["kpiSnapshot"]["failedCaseIds"]
        == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        and retire_result["legacyTaskAction"]["decision"] == "retire-task",
        "retire_decision_fingerprint": _is_sha256_hex(retire_result["decisionFingerprint"]),
        "retire_decision_fingerprint_stable": retire_result["decisionFingerprint"]
        == retire_result_repeat["decisionFingerprint"],
        "retire_preview_allows_after_decisions": retire_preview["readOnly"] is True
        and retire_preview["legacyRunnerStarted"] is False
        and retire_preview["externalWrites"]["amazonAds"] is False
        and retire_preview["currentReadiness"]["goLiveAllowed"] is True
        and retire_preview["wouldClearKnownBlockingDecisions"] is True
        and retire_preview["remainingBlockerIds"] == []
        and retire_preview["wouldAllowGoLiveAfterApplyingDecisions"] is True,
        "retire_preview_decision_fingerprint": retire_preview["decisionFingerprint"]
        == retire_result["decisionFingerprint"]
        and retire_preview["manifest"]["decisionFingerprint"] == retire_result["decisionFingerprint"],
        "retire_preview_application_plan": retire_preview["applicationPlan"]["readOnly"] is True
        and retire_preview["applicationPlan"]["automaticApplicationAllowed"] is False
        and retire_preview["applicationPlan"]["stepIds"]
        == [
            "legacy-task-retire-from-cutover",
            "rerun-local-prelaunch-gate",
            "rerun-authorized-full-gate",
        ],
        "retire_preview_manual_change_set": retire_preview["manualChangeSet"]["readOnly"] is True
        and retire_preview["manualChangeSet"]["automaticApplicationAllowed"] is False
        and retire_preview["manualChangeSet"]["changes"][0]["id"]
        == "legacy-task-retire-from-cutover"
        and retire_preview["manualChangeSet"]["changes"][0]["taskName"]
        == TASK_NAME_ARTWORK_IMAGE_SYNC,
        "retire_cli_json": retire_cli_result["ok"] is True
        and retire_cli_result["readOnly"] is True
        and retire_cli_result["legacyRunnerStarted"] is False
        and retire_cli_result["wouldClearBlockers"] is True
        and retire_cli_result["decisionFingerprint"] == retire_result["decisionFingerprint"],
        "retire_cli_preview": retire_cli_preview["readOnly"] is True
        and retire_cli_preview["legacyRunnerStarted"] is False
        and retire_cli_preview["externalWrites"]["nas"] is False
        and retire_cli_preview["manifest"]["ok"] is True
        and retire_cli_preview["wouldClearKnownBlockingDecisions"] is True
        and retire_cli_preview["decisionFingerprint"] == retire_result["decisionFingerprint"],
        "placeholder_signoff_rejected": placeholder_result["ok"] is False
        and any("kpiSnapshot.approvedBy" in item for item in placeholder_result["errors"])
        and any("kpiSnapshot.approvedAt" in item for item in placeholder_result["errors"])
        and any("legacyTaskAction.approvedBy" in item for item in placeholder_result["errors"])
        and any("legacyTaskAction.approvedAt" in item for item in placeholder_result["errors"]),
        "tampered_evidence_rejected": tampered_evidence_result["ok"] is False
        and any("kpiSnapshot.delta" in item for item in tampered_evidence_result["errors"])
        and any("kpiSnapshot.unit" in item for item in tampered_evidence_result["errors"])
        and any(
            "kpiSnapshot.latestAuthorizedAllScope" in item
            for item in tampered_evidence_result["errors"]
        )
        and tampered_evidence_result["decisionFingerprint"]
        != retire_result["decisionFingerprint"],
        "tampered_kpi_cases_rejected": tampered_cases_result["ok"] is False
        and any("kpiSnapshot.cases" in item for item in tampered_cases_result["errors"])
        and tampered_cases_result["decisionFingerprint"] != retire_result["decisionFingerprint"],
        "real_execution_safety_rejected": real_execution_result["ok"] is False
        and any("realExecutionEnabled" in item for item in real_execution_result["errors"]),
        "missing_safety_rejected": missing_safety_result["ok"] is False
        and set(missing_safety_result["missing"])
        >= {
            "safety.enabledEnvVars",
            "safety.externalWritesEnabled",
            "safety.realExecutionEnabled",
        },
        "export_valid": export_result["ok"] is True
        and export_result["wouldClearBlockers"] is True
        and export_result["legacyTaskAction"]["decision"] == "export-action",
        "export_packet_valid": export_packet_result["ok"] is True
        and export_packet_result["wouldClearBlockers"] is True
        and export_packet_result["legacyTaskAction"]["decision"] == "export-action",
        "unsafe_export_packet_rejected": unsafe_export_packet_result["ok"] is False
        and any("legacyRunnerStarted" in item for item in unsafe_export_packet_result["errors"])
        and any("externalWrites" in item for item in unsafe_export_packet_result["errors"]),
        "wrong_task_export_rejected": wrong_task_export_result["ok"] is False
        and any(
            "legacyTaskAction.parserReport.taskUri" in item
            for item in wrong_task_export_result["errors"]
        ),
        "missing_artifact_export_rejected": missing_artifact_export_result["ok"] is False
        and any(
            "requiredArtifactsPresent" in item
            for item in missing_artifact_export_result["errors"]
        ),
        "export_preview_application_plan": export_preview["applicationPlan"]["stepIds"][0]
        == "legacy-task-implement-wrapper-from-export",
        "export_preview_manual_change_set": export_preview["manualChangeSet"]["changes"][0]["id"]
        == "legacy-task-implement-wrapper-from-export"
        and export_preview["manualChangeSet"]["changes"][0]["parserReportAccepted"] is True
        and export_preview["manualChangeSet"]["changes"][0]["taskName"]
        == TASK_NAME_ARTWORK_IMAGE_SYNC,
        "incomplete_preview_blocks": incomplete_preview["manifest"]["ok"] is False
        and incomplete_preview["remainingBlockerIds"] == []
        and incomplete_preview["wouldAllowGoLiveAfterApplyingDecisions"] is False,
        "enabled_gate_preview_blocks": enabled_gate_preview["manifest"]["ok"] is True
        and "real-execution-gate-enabled" in enabled_gate_preview["remainingBlockerIds"]
        and enabled_gate_preview["wouldAllowGoLiveAfterApplyingDecisions"] is False,
        "enabled_gate_preview_application_plan": enabled_gate_preview["applicationPlan"]["stepIds"][0]
        == "disable-current-cutover-env-gates"
        and enabled_gate_preview["applicationPlan"]["steps"][0]["enabledEnvVars"]
        == ["MWKJ2_TASK_A92BIDBOOSTSCHEDULER_CUTOVER"]
        and enabled_gate_preview["applicationPlan"]["steps"][0]["writesNow"] is False,
        "shortcut_retire_draft": shortcut_retire_draft["readOnly"] is True
        and shortcut_retire_draft["legacyRunnerStarted"] is False
        and shortcut_retire_draft["externalWrites"]["scripts"] is False
        and shortcut_retire_draft["automaticApplicationAllowed"] is False
        and shortcut_retire_draft["shortcut"]["normalized"] == "A+D"
        and shortcut_retire_draft["shortcut"]["valid"] is True
        and shortcut_retire_draft["manifest"]["kpiSnapshot"]["decision"]
        == "accept-live-kpi-as-new-baseline"
        and shortcut_retire_draft["manifest"]["legacyTaskAction"]["decision"] == "retire-task"
        and shortcut_retire_draft["validation"]["ok"] is True
        and shortcut_retire_draft["preview"]["wouldClearKnownBlockingDecisions"] is True
        and shortcut_retire_draft["preview"]["wouldAllowGoLiveAfterApplyingDecisions"] is True,
        "shortcut_investigate_draft_keeps_kpi_blocker": shortcut_investigate_draft[
            "shortcut"
        ]["normalized"]
        == "B+D"
        and shortcut_investigate_draft["validation"]["ok"] is True
        and shortcut_investigate_draft["validation"]["wouldClearBlockers"] is False
        and shortcut_investigate_draft["preview"]["remainingBlockerIds"] == [],
        "shortcut_export_draft": shortcut_export_draft["shortcut"]["normalized"] == "A+C"
        and shortcut_export_draft["validation"]["ok"] is True
        and shortcut_export_draft["manifest"]["legacyTaskAction"]["decision"] == "export-action"
        and shortcut_export_draft["preview"]["applicationPlan"]["stepIds"][0]
        == "legacy-task-implement-wrapper-from-export",
        "shortcut_export_xml_draft": shortcut_export_xml_draft["shortcut"]["normalized"]
        == "A+C"
        and shortcut_export_xml_draft["parserInputSource"] == "taskXml"
        and shortcut_export_xml_draft["manifest"]["legacyTaskAction"]["parserReport"][
            "readOnly"
        ]
        is True
        and shortcut_export_xml_draft["manifest"]["legacyTaskAction"]["parserReport"][
            "legacyRunnerStarted"
        ]
        is False
        and shortcut_export_xml_draft["manifest"]["legacyTaskAction"]["parserReport"][
            "externalWrites"
        ]["nas"]
        is False
        and shortcut_export_xml_draft["validation"]["ok"] is True
        and shortcut_export_xml_draft["preview"]["applicationPlan"]["stepIds"][0]
        == "legacy-task-implement-wrapper-from-export",
        "shortcut_missing_export_draft": shortcut_missing_export_draft["shortcut"][
            "normalized"
        ]
        == "A+C"
        and shortcut_missing_export_draft["validation"]["ok"] is False
        and any(
            "legacyTaskAction.parserReport" in item
            for item in shortcut_missing_export_draft["validation"]["errors"]
        )
        and shortcut_missing_export_draft["preview"]["wouldAllowGoLiveAfterApplyingDecisions"]
        is False,
        "shortcut_invalid_draft": shortcut_invalid_draft["shortcut"]["valid"] is False
        and shortcut_invalid_draft["manifest"] is None
        and shortcut_invalid_draft["validation"] is None
        and shortcut_invalid_draft["preview"] is None
        and "A+C" in shortcut_invalid_draft["shortcut"]["validCombinations"],
        "shortcut_cli_retire": shortcut_cli_retire["readOnly"] is True
        and shortcut_cli_retire["automaticApplicationAllowed"] is False
        and shortcut_cli_retire["shortcut"]["normalized"] == "A+D"
        and shortcut_cli_retire["validation"]["ok"] is True
        and shortcut_cli_retire["preview"]["wouldClearKnownBlockingDecisions"] is True,
        "shortcut_cli_export_xml": shortcut_cli_export_xml["readOnly"] is True
        and shortcut_cli_export_xml["automaticApplicationAllowed"] is False
        and shortcut_cli_export_xml["parserInputSource"] == "taskXml"
        and shortcut_cli_export_xml["validation"]["ok"] is True
        and shortcut_cli_export_xml["preview"]["applicationPlan"]["stepIds"][0]
        == "legacy-task-implement-wrapper-from-export",
        "reply_retire_draft": reply_retire_draft.get("readOnly") is True
        and reply_retire_draft.get("automaticApplicationAllowed") is False
        and reply_retire_draft.get("reply", {}).get("shortcut") == "A+D"
        and reply_retire_draft.get("reply", {}).get("inputs", {}).get("retireReason")
        == "Confirmed excluded from portal cutover scope."
        and reply_retire_draft.get("manifest", {}).get("legacyTaskAction", {}).get("decision")
        == "retire-task"
        and reply_retire_draft.get("validation", {}).get("ok") is True
        and reply_retire_draft.get("preview", {}).get("wouldAllowGoLiveAfterApplyingDecisions")
        is True,
        "reply_export_xml_path_draft": reply_export_xml_path_draft.get("readOnly") is True
        and reply_export_xml_path_draft.get("parserInputSource") == "taskXmlPath"
        and reply_export_xml_path_draft.get("reply", {}).get("inputs", {}).get("taskXmlPath")
        and reply_export_xml_path_draft.get("manifest", {})
        .get("legacyTaskAction", {})
        .get("parserReport", {})
        .get("readOnly")
        is True
        and reply_export_xml_path_draft.get("validation", {}).get("ok") is True
        and reply_export_xml_path_draft.get("preview", {})
        .get("applicationPlan", {})
        .get("stepIds", [None])[0]
        == "legacy-task-implement-wrapper-from-export",
        "reply_investigate_keeps_kpi_blocker": reply_investigate_draft.get(
            "reply", {}
        ).get("shortcut")
        == "B+D"
        and reply_investigate_draft.get("validation", {}).get("ok") is True
        and reply_investigate_draft.get("preview", {}).get("remainingBlockerIds", []) == [],
        "reply_invalid_draft": reply_invalid_draft.get("manifest") is None
        and reply_invalid_draft.get("validation") is None
        and reply_invalid_draft.get("reply", {}).get("valid") is False,
        "reply_cli_retire": reply_cli_retire["readOnly"] is True
        and reply_cli_retire["automaticApplicationAllowed"] is False
        and reply_cli_retire["reply"]["shortcut"] == "A+D"
        and reply_cli_retire["validation"]["ok"] is True
        and reply_cli_retire["preview"]["wouldClearKnownBlockingDecisions"] is True,
        "reply_cli_export_xml_path": reply_cli_export_xml_path["readOnly"] is True
        and reply_cli_export_xml_path["parserInputSource"] == "taskXmlPath"
        and reply_cli_export_xml_path["validation"]["ok"] is True
        and reply_cli_export_xml_path["preview"]["applicationPlan"]["stepIds"][0]
        == "legacy-task-implement-wrapper-from-export",
    }
    for name, ok in checks.items():
        print(f"MWKJ2_GO_LIVE_DECISION_MANIFEST_CHECK {name} {str(ok).lower()}")
    if not all(checks.values()):
        raise SystemExit("MWKJ2_GO_LIVE_DECISION_MANIFEST_SMOKE_FAILED")
    print("MWKJ2_GO_LIVE_DECISION_MANIFEST_SMOKE_OK")


if __name__ == "__main__":
    run_decision_manifest_smoke()
