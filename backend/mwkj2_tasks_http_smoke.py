from __future__ import annotations

import os
import sys
import tempfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parent))

import auth.models  # noqa: F401,E402
import mwkj2_tasks.models  # noqa: F401,E402
import main  # noqa: E402
from auth.dependencies import require_admin  # noqa: E402
from database import Base, get_db  # noqa: E402
from mwkj2_go_live_decision_manifest import (  # noqa: E402
    DECISION_FINGERPRINT_VERSION,
    KPI_DECISIONS,
)
from mwkj2_kpi_snapshot_contract import (  # noqa: E402
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS,
)
from mwkj2_windows_task_action_parser_smoke import SAMPLE_TASK_XML  # noqa: E402


def _admin_user():
    return SimpleNamespace(
        id=1,
        username="admin",
        full_name="Admin",
        role=SimpleNamespace(code="admin", name="admin"),
        departments=[],
        department_id=None,
    )


def _session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)


def _is_sha256_hex(value):
    return isinstance(value, str) and len(value) == 64 and all(
        item in "0123456789abcdef" for item in value
    )


def run_tasks_http_smoke() -> None:
    unauth_client = TestClient(main.app, raise_server_exceptions=False)
    unauth = unauth_client.get("/api/mwkj2-tasks/registry")
    unauth_manifest_template = unauth_client.get("/api/mwkj2-tasks/go-live-decision-manifest/template")
    unauth_manifest_preview = unauth_client.post("/api/mwkj2-tasks/go-live-decision-manifest/preview", json={})
    unauth_manifest_shortcuts = unauth_client.post(
        "/api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts",
        json={"shortcut": "A+D"},
    )
    unauth_kpi_explain = unauth_client.get("/api/mwkj2-tasks/kpi-snapshot/explain")
    unauth_windows_task_parse = unauth_client.post(
        "/api/mwkj2-tasks/windows-task-action/parse",
        json={"taskXml": SAMPLE_TASK_XML},
    )
    print(f"MWKJ2_TASKS_HTTP_UNAUTH_STATUS {unauth.status_code}")
    print(f"MWKJ2_TASKS_HTTP_MANIFEST_UNAUTH_STATUS {unauth_manifest_template.status_code}")
    print(f"MWKJ2_TASKS_HTTP_MANIFEST_PREVIEW_UNAUTH_STATUS {unauth_manifest_preview.status_code}")
    print(f"MWKJ2_TASKS_HTTP_MANIFEST_SHORTCUTS_UNAUTH_STATUS {unauth_manifest_shortcuts.status_code}")
    print(f"MWKJ2_TASKS_HTTP_KPI_EXPLAIN_UNAUTH_STATUS {unauth_kpi_explain.status_code}")
    print(f"MWKJ2_TASKS_HTTP_WINDOWS_TASK_PARSE_UNAUTH_STATUS {unauth_windows_task_parse.status_code}")
    if (
        unauth.status_code not in {401, 403}
        or unauth_manifest_template.status_code not in {401, 403}
        or unauth_manifest_preview.status_code not in {401, 403}
        or unauth_manifest_shortcuts.status_code not in {401, 403}
        or unauth_kpi_explain.status_code not in {401, 403}
        or unauth_windows_task_parse.status_code not in {401, 403}
    ):
        raise SystemExit("MWKJ2_TASKS_HTTP_UNAUTH_FAILED")

    SessionLocal = _session_factory()

    def override_db():
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    previous_admin = main.app.dependency_overrides.get(require_admin)
    previous_db = main.app.dependency_overrides.get(get_db)
    main.app.dependency_overrides[require_admin] = _admin_user
    main.app.dependency_overrides[get_db] = override_db
    try:
        client = TestClient(main.app, raise_server_exceptions=False)

        registry = client.get("/api/mwkj2-tasks/registry")
        readiness = client.get("/api/mwkj2-tasks/readiness")
        prelaunch_readiness = client.get("/api/mwkj2-tasks/prelaunch-readiness")
        signoff_packet = client.get("/api/mwkj2-tasks/go-live-signoff-packet")
        kpi_snapshot_explain = client.get("/api/mwkj2-tasks/kpi-snapshot/explain")
        decision_manifest_template = client.get("/api/mwkj2-tasks/go-live-decision-manifest/template")
        decision_manifest_draft = decision_manifest_template.json() if decision_manifest_template.status_code == 200 else {}
        decision_manifest_shortcut_retire = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts",
            json={
                "shortcut": "A+D",
                "approvedBy": "ops-owner",
                "approvedAt": "2026-06-09T12:00:00+08:00",
                "retireReason": "Confirmed outside portal cutover scope.",
            },
        )
        decision_manifest_reply_retire = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts",
            json={
                "reply": 'A+D approvedBy=ops-owner approvedAt=2026-06-09T12:00:00+08:00 retireReason="Confirmed excluded from portal cutover scope."'
            },
        )
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-8") as handle:
            handle.write(SAMPLE_TASK_XML)
            reply_task_xml_path = Path(handle.name)
        try:
            decision_manifest_reply_export_xml_path = client.post(
                "/api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts",
                json={
                    "reply": (
                        "A+C approvedBy=business-owner "
                        "approvedAt=2026-06-09T12:00:00+08:00 "
                        f'taskXmlPath="{reply_task_xml_path}"'
                    )
                },
            )
        finally:
            reply_task_xml_path.unlink(missing_ok=True)
        decision_manifest_shortcut_export_xml = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts",
            json={
                "shortcut": "A+C",
                "approvedBy": "business-owner",
                "approvedAt": "2026-06-09T12:00:00+08:00",
                "taskXml": SAMPLE_TASK_XML,
            },
        )
        decision_manifest_shortcut_invalid = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts",
            json={"shortcut": "A+X"},
        )
        decision_manifest_shortcut_bad_xml = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts",
            json={"shortcut": "A+C", "taskXml": "<Task>"},
        )
        decision_manifest_incomplete = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_draft,
        )
        decision_manifest_retire_payload = deepcopy(decision_manifest_draft)
        decision_manifest_retire_payload["kpiSnapshot"].update(
            {
                "decision": "accept-live-kpi-as-new-baseline",
                "approvedBy": "ops-owner",
                "approvedAt": "2026-06-09T12:00:00+08:00",
            }
        )
        decision_manifest_retire_payload["legacyTaskAction"].update(
            {
                "decision": "retire-task",
                "retireReason": "Confirmed outside portal cutover scope.",
                "approvedBy": "ops-owner",
                "approvedAt": "2026-06-09T12:00:00+08:00",
            }
        )
        decision_manifest_retire = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_retire_payload,
        )
        decision_manifest_retire_preview = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/preview",
            json=decision_manifest_retire_payload,
        )
        decision_manifest_incomplete_preview = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/preview",
            json=decision_manifest_draft,
        )
        decision_manifest_bad_safety_payload = deepcopy(decision_manifest_retire_payload)
        decision_manifest_bad_safety_payload["safety"]["externalWritesEnabled"] = True
        decision_manifest_bad_safety = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_bad_safety_payload,
        )
        decision_manifest_bad_safety_preview = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/preview",
            json=decision_manifest_bad_safety_payload,
        )
        cutover_env_name = "MWKJ2_TASK_A92BIDBOOSTSCHEDULER_CUTOVER"
        previous_cutover_env = os.environ.get(cutover_env_name)
        os.environ[cutover_env_name] = "enabled"
        try:
            decision_manifest_env_gate_preview = client.post(
                "/api/mwkj2-tasks/go-live-decision-manifest/preview",
                json=decision_manifest_retire_payload,
            )
        finally:
            if previous_cutover_env is None:
                os.environ.pop(cutover_env_name, None)
            else:
                os.environ[cutover_env_name] = previous_cutover_env
        decision_manifest_placeholder_payload = deepcopy(decision_manifest_retire_payload)
        decision_manifest_placeholder_payload["kpiSnapshot"]["approvedBy"] = "TODO"
        decision_manifest_placeholder_payload["kpiSnapshot"]["approvedAt"] = "<approval-time>"
        decision_manifest_placeholder_payload["legacyTaskAction"]["approvedBy"] = "<ops-owner>"
        decision_manifest_placeholder_payload["legacyTaskAction"]["approvedAt"] = "not-a-date"
        decision_manifest_placeholder = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_placeholder_payload,
        )
        decision_manifest_tampered_evidence_payload = deepcopy(decision_manifest_retire_payload)
        decision_manifest_tampered_evidence_payload["kpiSnapshot"]["delta"] = 1
        decision_manifest_tampered_evidence_payload["kpiSnapshot"]["unit"] = "USD"
        decision_manifest_tampered_evidence_payload["kpiSnapshot"]["latestAuthorizedAllScope"] = {
            "checks": 1,
            "passed": 1,
            "failed": [],
        }
        decision_manifest_tampered_evidence = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_tampered_evidence_payload,
        )
        decision_manifest_tampered_cases_payload = deepcopy(decision_manifest_retire_payload)
        decision_manifest_tampered_cases_payload["kpiSnapshot"]["cases"] = [
            {"case": "unexpected"}
        ]
        decision_manifest_tampered_cases = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_tampered_cases_payload,
        )
        decision_manifest_real_execution_payload = deepcopy(decision_manifest_retire_payload)
        decision_manifest_real_execution_payload["safety"]["realExecutionEnabled"] = True
        decision_manifest_real_execution = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_real_execution_payload,
        )
        decision_manifest_missing_safety_payload = deepcopy(decision_manifest_retire_payload)
        decision_manifest_missing_safety_payload.pop("safety")
        decision_manifest_missing_safety = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_missing_safety_payload,
        )
        windows_task_parse = client.post(
            "/api/mwkj2-tasks/windows-task-action/parse",
            json={"taskXml": SAMPLE_TASK_XML},
        )
        decision_manifest_export_packet_payload = deepcopy(decision_manifest_retire_payload)
        decision_manifest_export_packet_payload["legacyTaskAction"] = {
            "taskName": decision_manifest_draft["legacyTaskAction"]["taskName"],
            "decision": "export-action",
            "parserReport": deepcopy(windows_task_parse.json()),
        }
        decision_manifest_export_packet = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_export_packet_payload,
        )
        decision_manifest_wrong_task_export_payload = deepcopy(decision_manifest_retire_payload)
        decision_manifest_wrong_task_export_payload["legacyTaskAction"] = {
            "taskName": decision_manifest_draft["legacyTaskAction"]["taskName"],
            "decision": "export-action",
            "parserReport": deepcopy(windows_task_parse.json().get("parserReport") or {}),
        }
        decision_manifest_wrong_task_export_payload["legacyTaskAction"]["parserReport"][
            "taskUri"
        ] = "\\OtherTask"
        decision_manifest_wrong_task_export = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_wrong_task_export_payload,
        )
        decision_manifest_missing_artifact_export_payload = deepcopy(
            decision_manifest_wrong_task_export_payload
        )
        decision_manifest_missing_artifact_export_payload["legacyTaskAction"]["parserReport"] = (
            deepcopy(windows_task_parse.json().get("parserReport") or {})
        )
        decision_manifest_missing_artifact_export_payload["legacyTaskAction"]["parserReport"][
            "wrapperEvidence"
        ]["requiredArtifactsPresent"].remove("Triggers")
        decision_manifest_missing_artifact_export = client.post(
            "/api/mwkj2-tasks/go-live-decision-manifest/validate",
            json=decision_manifest_missing_artifact_export_payload,
        )
        windows_task_bad_xml = client.post(
            "/api/mwkj2-tasks/windows-task-action/parse",
            json={"taskXml": "<Task>"},
        )
        checklist = client.get("/api/mwkj2-tasks/cutover-checklist", params={"task_name": "A92BidBoostScheduler"})
        wrapper_plan = client.get("/api/mwkj2-tasks/wrapper-plan", params={"task_name": "A92BidBoostScheduler"})
        dry_run = client.post(
            "/api/mwkj2-tasks/dry-run",
            json={
                "task_name": "A92BidBoostScheduler",
                "source": "smoke",
                "meta": {"dryRun": False, "realExecution": True},
            },
        )
        rehearsal = client.post(
            "/api/mwkj2-tasks/rehearsal",
            json={
                "task_name": "A92BidBoostScheduler",
                "feature": "bid-boost",
                "source": "smoke",
                "meta": {"shopName": "DEMO-F916-UK", "dryRun": True, "realExecution": False},
            },
        )
        executions = client.get("/api/mwkj2-tasks/executions", params={"task_name": "A92BidBoostScheduler"})
        rehearsal_executions = client.get(
            "/api/mwkj2-tasks/executions",
            params={"task_name": "A92BidBoostScheduler"},
        )
    finally:
        if previous_admin is None:
            main.app.dependency_overrides.pop(require_admin, None)
        else:
            main.app.dependency_overrides[require_admin] = previous_admin
        if previous_db is None:
            main.app.dependency_overrides.pop(get_db, None)
        else:
            main.app.dependency_overrides[get_db] = previous_db

    responses = {
        "registry": registry,
        "readiness": readiness,
        "prelaunch_readiness": prelaunch_readiness,
        "signoff_packet": signoff_packet,
        "kpi_snapshot_explain": kpi_snapshot_explain,
        "decision_manifest_template": decision_manifest_template,
        "decision_manifest_shortcut_retire": decision_manifest_shortcut_retire,
        "decision_manifest_reply_retire": decision_manifest_reply_retire,
        "decision_manifest_reply_export_xml_path": decision_manifest_reply_export_xml_path,
        "decision_manifest_shortcut_export_xml": decision_manifest_shortcut_export_xml,
        "decision_manifest_shortcut_invalid": decision_manifest_shortcut_invalid,
        "decision_manifest_incomplete": decision_manifest_incomplete,
        "decision_manifest_retire": decision_manifest_retire,
        "decision_manifest_retire_preview": decision_manifest_retire_preview,
        "decision_manifest_incomplete_preview": decision_manifest_incomplete_preview,
        "decision_manifest_bad_safety": decision_manifest_bad_safety,
        "decision_manifest_bad_safety_preview": decision_manifest_bad_safety_preview,
        "decision_manifest_env_gate_preview": decision_manifest_env_gate_preview,
            "decision_manifest_placeholder": decision_manifest_placeholder,
            "decision_manifest_tampered_evidence": decision_manifest_tampered_evidence,
            "decision_manifest_tampered_cases": decision_manifest_tampered_cases,
            "decision_manifest_real_execution": decision_manifest_real_execution,
        "decision_manifest_missing_safety": decision_manifest_missing_safety,
        "decision_manifest_export_packet": decision_manifest_export_packet,
        "decision_manifest_wrong_task_export": decision_manifest_wrong_task_export,
        "decision_manifest_missing_artifact_export": decision_manifest_missing_artifact_export,
        "windows_task_parse": windows_task_parse,
        "checklist": checklist,
        "wrapper_plan": wrapper_plan,
        "dry_run": dry_run,
        "rehearsal": rehearsal,
        "executions": executions,
        "rehearsal_executions": rehearsal_executions,
    }
    failed_status = {name: resp.status_code for name, resp in responses.items() if resp.status_code != 200}
    if windows_task_bad_xml.status_code != 400:
        failed_status["windows_task_bad_xml"] = windows_task_bad_xml.status_code
    if decision_manifest_shortcut_bad_xml.status_code != 400:
        failed_status["decision_manifest_shortcut_bad_xml"] = (
            decision_manifest_shortcut_bad_xml.status_code
        )
    print(f"MWKJ2_TASKS_HTTP_STATUS { {name: resp.status_code for name, resp in responses.items()} }")
    if failed_status:
        raise SystemExit(f"MWKJ2_TASKS_HTTP_STATUS_FAILED {failed_status}")

    registry_json = registry.json()
    readiness_json = readiness.json()
    prelaunch_readiness_json = prelaunch_readiness.json()
    signoff_packet_json = signoff_packet.json()
    kpi_snapshot_explain_json = kpi_snapshot_explain.json()
    decision_manifest_template_json = decision_manifest_template.json()
    decision_manifest_shortcut_retire_json = decision_manifest_shortcut_retire.json()
    decision_manifest_reply_retire_json = decision_manifest_reply_retire.json()
    decision_manifest_reply_export_xml_path_json = decision_manifest_reply_export_xml_path.json()
    decision_manifest_shortcut_export_xml_json = decision_manifest_shortcut_export_xml.json()
    decision_manifest_shortcut_invalid_json = decision_manifest_shortcut_invalid.json()
    decision_manifest_incomplete_json = decision_manifest_incomplete.json()
    decision_manifest_retire_json = decision_manifest_retire.json()
    decision_manifest_retire_preview_json = decision_manifest_retire_preview.json()
    decision_manifest_incomplete_preview_json = decision_manifest_incomplete_preview.json()
    decision_manifest_bad_safety_json = decision_manifest_bad_safety.json()
    decision_manifest_bad_safety_preview_json = decision_manifest_bad_safety_preview.json()
    decision_manifest_env_gate_preview_json = decision_manifest_env_gate_preview.json()
    decision_manifest_placeholder_json = decision_manifest_placeholder.json()
    decision_manifest_tampered_evidence_json = decision_manifest_tampered_evidence.json()
    decision_manifest_tampered_cases_json = decision_manifest_tampered_cases.json()
    decision_manifest_real_execution_json = decision_manifest_real_execution.json()
    decision_manifest_missing_safety_json = decision_manifest_missing_safety.json()
    decision_manifest_export_packet_json = decision_manifest_export_packet.json()
    decision_manifest_wrong_task_export_json = decision_manifest_wrong_task_export.json()
    decision_manifest_missing_artifact_export_json = (
        decision_manifest_missing_artifact_export.json()
    )
    windows_task_parse_json = windows_task_parse.json()
    checklist_json = checklist.json()
    wrapper_plan_json = wrapper_plan.json()
    dry_run_json = dry_run.json()
    rehearsal_json = rehearsal.json()
    executions_json = executions.json()
    rehearsal_executions_json = rehearsal_executions.json()
    prelaunch_shortcuts = (
        prelaunch_readiness_json.get("decisionPacket", {}).get("userDecisionShortcuts") or {}
    )
    prelaunch_shortcut_legend = prelaunch_shortcuts.get("shortcutLegend") or {}
    prelaunch_reply_templates = prelaunch_shortcuts.get("requiredUserInputsByCombination") or {}
    signoff_shortcuts = signoff_packet_json.get("userDecisionShortcuts") or {}
    signoff_shortcut_legend = signoff_shortcuts.get("shortcutLegend") or {}
    signoff_reply_templates = signoff_shortcuts.get("requiredUserInputsByCombination") or {}

    checks = {
        "registry_total": registry_json["summary"]["total"] >= 30,
        "readiness_blocked": readiness_json["summary"]["blocked_real_execution"] == readiness_json["summary"]["total"],
        "readiness_sp_console_removed": "sp.create_ads.bulk_download" not in readiness_json["safe_now"]["names"],
        "readiness_wrapper_unresolved": readiness_json["wrapper_implementation"]["unresolved"]["count"] == 0
        and readiness_json["wrapper_implementation"]["retired"]["count"] == 1
        and "每日美工图片同步" in readiness_json["wrapper_implementation"]["retired"]["names"],
        "readiness_wrapper_ready": "A92BidBoostScheduler" in readiness_json["wrapper_implementation"]["ready"]["names"],
        "prelaunch_readiness_allows_go_live": prelaunch_readiness_json["goLiveAllowed"] is True
        and prelaunch_readiness_json["summary"]["blockerCount"] == 0,
        "prelaunch_readiness_read_only_no_side_effects": prelaunch_readiness_json["readOnly"] is True
        and prelaunch_readiness_json["legacyRunnerStarted"] is False
        and prelaunch_readiness_json["externalWrites"]["scripts"] is False
        and prelaunch_readiness_json["externalWrites"]["feishu"] is False
        and prelaunch_readiness_json["externalWrites"]["amazonAds"] is False
        and prelaunch_readiness_json["externalWrites"]["businessDb"] is False
        and prelaunch_readiness_json["externalWrites"]["nas"] is False,
        "prelaunch_readiness_known_blockers": {
            item["id"] for item in prelaunch_readiness_json["blockers"]
        }
        == set()
        and prelaunch_readiness_json["decisionPacket"]["retiredDecisions"][
            "legacy-task-action-unresolved"
        ]["decision"]
        == "retire-task",
        "prelaunch_readiness_kpi_failed_cases": (
            prelaunch_readiness_json["decisionPacket"]["kpiSnapshotStatus"]["caseCount"]
            == 0
        )
        and (
            prelaunch_readiness_json["decisionPacket"]["kpiSnapshotStatus"]["failedCaseIds"]
            == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        )
        and (
            prelaunch_readiness_json["decisionPacket"]["kpiSnapshotStatus"]["cases"]
            == [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES]
        ),
        "prelaunch_readiness_real_execution_closed": prelaunch_readiness_json["safety"]["realExecutionEnabled"] is False
        and prelaunch_readiness_json["safety"]["blockedRealExecutionCount"]
        == prelaunch_readiness_json["summary"]["registryTotal"],
        "prelaunch_readiness_decision_packet_safety_closed": prelaunch_readiness_json[
            "decisionPacket"
        ]["safetyGates"]["enabledEnvVars"] == []
        and prelaunch_readiness_json["decisionPacket"]["safetyGates"]["externalWritesEnabled"]
        is False
        and prelaunch_readiness_json["decisionPacket"]["safetyGates"]["realExecutionEnabled"]
        is False
        and prelaunch_readiness_json["decisionPacket"]["safetyGates"][
            "portalRealExecutionEnabledCount"
        ]
        == 0
        and prelaunch_readiness_json["decisionPacket"]["safetyGates"][
            "blockedRealExecutionCount"
        ]
        == prelaunch_readiness_json["summary"]["registryTotal"],
        "prelaunch_readiness_user_decision_shortcuts": prelaunch_shortcuts.get("readOnly")
        is True
        and prelaunch_shortcuts.get("automaticApplicationAllowed") is False
        and prelaunch_shortcuts.get("validCombinations") == [
            "A+C",
            "A+D",
            "B+C",
            "B+D",
        ]
        and prelaunch_shortcut_legend.get("A", {}).get("decision")
        == "accept-live-kpi-as-new-baseline"
        and prelaunch_shortcut_legend.get("B", {}).get("decision")
        == "investigate-legacy-expected-drift"
        and prelaunch_shortcut_legend.get("C", {}).get("decision") == "export-action"
        and prelaunch_shortcut_legend.get("D", {}).get("decision") == "retire-task",
        "prelaunch_readiness_user_reply_templates": prelaunch_reply_templates.get("A+C", {}).get(
            "requiredInputs"
        )
        == ["approvedBy", "approvedAt", "taskXml or taskXmlPath"]
        and "taskXmlPath" in prelaunch_reply_templates.get("A+C", {}).get("replyExample", "")
        and "taskXmlPath"
        in prelaunch_reply_templates.get("A+C", {}).get("draftHttpBody", {}).get("reply", "")
        and prelaunch_reply_templates.get("A+C", {}).get("draftEndpoint")
        == "POST /api/mwkj2-tasks/go-live-decision-manifest/from-shortcuts"
        and prelaunch_reply_templates.get("A+D", {}).get("requiredInputs")
        == ["approvedBy", "approvedAt", "retireReason"]
        and prelaunch_reply_templates.get("B+C", {}).get("requiredInputs")
        == ["taskXml or taskXmlPath"]
        and prelaunch_reply_templates.get("B+C", {}).get("knownBlockersAfterDraft")
        == []
        and prelaunch_reply_templates.get("B+D", {}).get("requiredInputs")
        == ["taskApprovedBy", "taskApprovedAt", "retireReason"],
        "signoff_packet_http": signoff_packet_json["route"] == "Route C"
        and signoff_packet_json["readOnly"] is True
        and signoff_packet_json["legacyRunnerStarted"] is False
        and signoff_packet_json["goLiveAllowed"] is True
        and signoff_packet_json["blockingDecisionCount"] == 0
        and signoff_packet_json["legacyTask"]["decision"] == "retire-task"
        and signoff_packet_json["legacyTask"]["retiredFromCutover"] is True,
        "signoff_packet_next_actions": len(signoff_packet_json["nextActions"]) == 3
        and "## Next Actions" in signoff_packet_json["markdown"]
        and "Keep the accepted KPI live baseline under snapshot smoke"
        in signoff_packet_json["markdown"]
        and "Keep the retired artwork image sync task out of Route C wrapper scope"
        in signoff_packet_json["markdown"]
        and "Keep legacy task cutover env vars disabled"
        in signoff_packet_json["markdown"],
        "signoff_packet_user_decision_shortcuts": signoff_shortcuts.get("readOnly")
        is True
        and signoff_shortcuts.get("automaticApplicationAllowed") is False
        and signoff_shortcuts.get("validCombinations") == [
            "A+C",
            "A+D",
            "B+C",
            "B+D",
        ]
        and signoff_shortcut_legend.get("A", {}).get("decision")
        == "accept-live-kpi-as-new-baseline"
        and signoff_shortcut_legend.get("B", {}).get("decision")
        == "investigate-legacy-expected-drift"
        and signoff_shortcut_legend.get("C", {}).get("decision") == "export-action"
        and signoff_shortcut_legend.get("D", {}).get("decision") == "retire-task"
        and "## User Decision Shortcuts" in signoff_packet_json["markdown"]
        and "automaticApplicationAllowed: false" in signoff_packet_json["markdown"]
        and "A+C" in signoff_packet_json["markdown"],
        "signoff_packet_user_reply_templates": signoff_reply_templates.get("A+C", {}).get(
            "requiredInputs"
        )
        == ["approvedBy", "approvedAt", "taskXml or taskXmlPath"]
        and "taskXmlPath" in signoff_reply_templates.get("A+C", {}).get("replyExample", "")
        and signoff_reply_templates.get("A+D", {}).get("draftHttpBody", {}).get("shortcut")
        == "A+D"
        and signoff_reply_templates.get("B+C", {}).get("requiredInputs")
        == ["taskXml or taskXmlPath"]
        and signoff_reply_templates.get("B+D", {}).get("requiredInputs")
        == ["taskApprovedBy", "taskApprovedAt", "retireReason"]
        and "## User Decision Reply Templates" in signoff_packet_json["markdown"]
        and "B+C requiredInputs: ['taskXml or taskXmlPath']"
        in signoff_packet_json["markdown"]
        and "taskXmlPath=<exported-task.xml>" in signoff_packet_json["markdown"]
        and "knownBlockersAfterDraft: []"
        in signoff_packet_json["markdown"],
        "signoff_packet_no_side_effects": signoff_packet_json["externalWrites"]["scripts"] is False
        and signoff_packet_json["externalWrites"]["feishu"] is False
        and signoff_packet_json["externalWrites"]["amazonAds"] is False
        and signoff_packet_json["externalWrites"]["businessDb"] is False
        and signoff_packet_json["externalWrites"]["nas"] is False
        and "legacyRunnerStarted: false" in signoff_packet_json["markdown"]
        and "externalWrites: {'scripts': False, 'feishu': False, 'amazonAds': False, 'businessDb': False, 'nas': False}"
        in signoff_packet_json["markdown"],
        "signoff_packet_markdown": "mwkj2 Route C Go-Live Sign-Off Packet" in signoff_packet_json["markdown"]
        and "readOnly: true" in signoff_packet_json["markdown"]
        and "bi.may_2026_profit_cny" in signoff_packet_json["markdown"]
        and "failedCaseIds: []" in signoff_packet_json["markdown"]
        and "unit: CNY" in signoff_packet_json["markdown"]
        and "GET /api/mwkj2-tasks/go-live-decision-manifest/template" in signoff_packet_json["markdown"]
        and "POST /api/mwkj2-tasks/go-live-decision-manifest/validate" in signoff_packet_json["markdown"]
        and "POST /api/mwkj2-tasks/go-live-decision-manifest/preview" in signoff_packet_json["markdown"]
        and signoff_packet_json["kpi"]["delta"] == 0.0
        and signoff_packet_json["kpi"]["unit"] == "CNY"
        and signoff_packet_json["kpi"]["caseCount"] == 0
        and signoff_packet_json["kpi"]["failedCaseIds"]
        == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        and len(signoff_packet_json["kpi"]["cases"]) == 0
        and signoff_packet_json["decisionManifest"]["httpEndpoints"]["template"]
        == "GET /api/mwkj2-tasks/go-live-decision-manifest/template"
        and "每日美工图片同步" in signoff_packet_json["markdown"],
        "signoff_packet_safety_closed": signoff_packet_json["safety"]["enabledEnvVars"] == []
        and signoff_packet_json["safety"]["externalWritesEnabled"] is False
        and signoff_packet_json["safety"]["realExecutionEnabled"] is False
        and signoff_packet_json["safety"]["portalRealExecutionEnabledCount"] == 0
        and signoff_packet_json["safety"]["blockedRealExecutionCount"]
        == prelaunch_readiness_json["summary"]["registryTotal"]
        and "portalRealExecutionEnabledCount: 0" in signoff_packet_json["markdown"]
        and f"blockedRealExecutionCount: {prelaunch_readiness_json['summary']['registryTotal']}"
        in signoff_packet_json["markdown"]
        and "requiredManifestSafety" in signoff_packet_json["markdown"],
        "signoff_packet_verification_commands": (
            signoff_packet_json.get("verificationCommands", {}).get("local", "").endswith(
                "--scope local"
            )
            and signoff_packet_json.get("verificationCommands", {}).get("all", "").endswith(
                "--scope all"
            )
            and "mwkj2_prelaunch_smoke.py --scope local" in signoff_packet_json["markdown"]
            and "mwkj2_prelaunch_smoke.py --scope all" in signoff_packet_json["markdown"]
        ),
        "signoff_packet_embedded_manifest_template": signoff_packet_json["decisionManifest"][
            "template"
        ]["readOnly"]
        is True
        and signoff_packet_json["decisionManifest"]["template"]["legacyRunnerStarted"] is False
        and signoff_packet_json["decisionManifest"]["template"]["externalWrites"]["scripts"]
        is False
        and signoff_packet_json["decisionManifest"]["template"]["safety"][
            "enabledEnvVars"
        ]
        == []
        and "embeddedTemplate: decisionManifest.template" in signoff_packet_json["markdown"]
        and "parserEvidencePacketTarget: legacyTaskAction.parserReport"
        in signoff_packet_json["markdown"]
        and "## Decision Manifest Template JSON" in signoff_packet_json["markdown"]
        and '"route": "Route C"' in signoff_packet_json["markdown"]
        and '"kpiSnapshot": {' in signoff_packet_json["markdown"]
        and '"legacyTaskAction": {' in signoff_packet_json["markdown"]
        and '"safety": {' in signoff_packet_json["markdown"],
        "signoff_packet_decision_required_inputs": signoff_packet_json["decisionManifest"][
            "requiredInputs"
        ]["readOnly"]
        is True
        and signoff_packet_json["decisionManifest"]["requiredInputs"]["kpiSnapshot"][0][
            "field"
        ]
        == "kpiSnapshot.decision"
        and signoff_packet_json["decisionManifest"]["requiredInputs"]["legacyTaskAction"][0][
            "field"
        ]
        == "legacyTaskAction.decision"
        and signoff_packet_json["decisionManifest"]["requiredInputs"]["legacyTaskAction"][1][
            "field"
        ]
        == "legacyTaskAction.parserReport"
        and signoff_packet_json["decisionManifest"]["requiredInputs"]["safety"][0]["field"]
        == "safety.enabledEnvVars"
        and "## Required Manifest Inputs" in signoff_packet_json["markdown"]
        and "kpiSnapshot.decision" in signoff_packet_json["markdown"]
        and "legacyTaskAction.parserReport" in signoff_packet_json["markdown"]
        and signoff_packet_json["decisionManifest"]["requiredInputs"]["evidenceFields"][
            "readOnly"
        ]
        is True
        and "kpiSnapshot.failedCaseIds"
        in signoff_packet_json["decisionManifest"]["requiredInputs"]["evidenceFields"][
            "immutable"
        ]
        and "## Immutable Evidence Fields" in signoff_packet_json["markdown"]
        and "source: backend/mwkj2_kpi_snapshot_contract.py"
        in signoff_packet_json["markdown"],
        "signoff_packet_decision_fingerprint_metadata": signoff_packet_json["decisionManifest"][
            "fingerprint"
        ]["version"]
        == DECISION_FINGERPRINT_VERSION
        and signoff_packet_json["decisionManifest"]["fingerprint"]["fields"]
        == ["route", "kpiSnapshot", "legacyTaskAction", "safety"]
        and signoff_packet_json["decisionManifest"]["fingerprint"]["validateReturnsFingerprint"]
        is True
        and signoff_packet_json["decisionManifest"]["fingerprint"]["previewReturnsFingerprint"]
        is True
        and "decisionFingerprintVersion: mwkj2-go-live-decision-manifest-v1"
        in signoff_packet_json["markdown"]
        and "decisionFingerprintFields: ['route', 'kpiSnapshot', 'legacyTaskAction', 'safety']"
        in signoff_packet_json["markdown"],
        "signoff_packet_decision_preview_outputs": signoff_packet_json["decisionManifest"][
            "previewOutputs"
        ]["manualChangeSet"]["readOnly"]
        is True
        and signoff_packet_json["decisionManifest"]["previewOutputs"]["manualChangeSet"][
            "automaticApplicationAllowed"
        ]
        is False
        and "previewReturnsManualChangeSet: true" in signoff_packet_json["markdown"]
        and "manualChangeSetAutomaticApplicationAllowed: false"
        in signoff_packet_json["markdown"],
        "kpi_snapshot_explain_http": kpi_snapshot_explain_json["readOnly"] is True
        and kpi_snapshot_explain_json["legacyRunnerStarted"] is False
        and kpi_snapshot_explain_json["externalWrites"]["scripts"] is False
        and kpi_snapshot_explain_json["externalWrites"]["feishu"] is False
        and kpi_snapshot_explain_json["externalWrites"]["amazonAds"] is False
        and kpi_snapshot_explain_json["externalWrites"]["businessDb"] is False
        and kpi_snapshot_explain_json["externalWrites"]["nas"] is False
        and kpi_snapshot_explain_json["case"] == "bi.may_2026_profit_cny"
        and kpi_snapshot_explain_json["caseCount"] == 0
        and kpi_snapshot_explain_json["failedCaseIds"]
        == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        and kpi_snapshot_explain_json["failedCases"]
        == [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES]
        and kpi_snapshot_explain_json["report"]["signoff"]["caseCount"] == 0
        and kpi_snapshot_explain_json["report"]["signoff"]["failedCaseIds"]
        == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        and kpi_snapshot_explain_json["report"]["signoff"]["updateExpectedOnlyAfterApproval"]
        is True
        and set(kpi_snapshot_explain_json["report"]["signoff"]["options"])
        == {
            "accept-live-kpi-as-new-baseline",
            "investigate-legacy-expected-drift",
        },
        "kpi_snapshot_explain_variant_http": kpi_snapshot_explain_json["report"]["variantSummary"][
            "status"
        ]
        in {"tested-variant-matches-expected", "no-tested-variant-matches-expected"},
        "decision_manifest_template_http": decision_manifest_template_json["route"] == "Route C"
        and decision_manifest_template_json["readOnly"] is True
        and decision_manifest_template_json["legacyRunnerStarted"] is False
        and decision_manifest_template_json["externalWrites"]["scripts"] is False
        and decision_manifest_template_json["kpiSnapshot"]["case"] == "bi.may_2026_profit_cny"
        and decision_manifest_template_json["kpiSnapshot"]["caseCount"] == 0
        and decision_manifest_template_json["kpiSnapshot"]["failedCaseIds"]
        == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        and decision_manifest_template_json["kpiSnapshot"]["cases"]
        == [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES]
        and decision_manifest_template_json["safety"]["enabledEnvVars"] == [],
        "decision_manifest_template_required_inputs_http": decision_manifest_template_json[
            "requiredInputs"
        ]["readOnly"]
        is True
        and decision_manifest_template_json["requiredInputs"]["kpiSnapshot"][0]["field"]
        == "kpiSnapshot.decision"
        and set(decision_manifest_template_json["requiredInputs"]["kpiSnapshot"][0]["options"])
        == KPI_DECISIONS
        and decision_manifest_template_json["requiredInputs"]["legacyTaskAction"][0]["field"]
        == "legacyTaskAction.decision"
        and decision_manifest_template_json["requiredInputs"]["legacyTaskAction"][1]["field"]
        == "legacyTaskAction.parserReport"
        and decision_manifest_template_json["requiredInputs"]["safety"][0]["field"]
        == "safety.enabledEnvVars"
        and decision_manifest_template_json["requiredInputs"]["evidenceFields"]["readOnly"]
        is True
        and "kpiSnapshot.cases"
        in decision_manifest_template_json["requiredInputs"]["evidenceFields"]["immutable"],
        "decision_manifest_shortcut_retire_http": decision_manifest_shortcut_retire_json[
            "readOnly"
        ]
        is True
        and decision_manifest_shortcut_retire_json["legacyRunnerStarted"] is False
        and decision_manifest_shortcut_retire_json["externalWrites"]["feishu"] is False
        and decision_manifest_shortcut_retire_json["automaticApplicationAllowed"] is False
        and decision_manifest_shortcut_retire_json["shortcut"]["normalized"] == "A+D"
        and decision_manifest_shortcut_retire_json["shortcut"]["valid"] is True
        and decision_manifest_shortcut_retire_json["manifest"]["kpiSnapshot"]["decision"]
        == "accept-live-kpi-as-new-baseline"
        and decision_manifest_shortcut_retire_json["manifest"]["legacyTaskAction"][
            "decision"
        ]
        == "retire-task"
        and decision_manifest_shortcut_retire_json["validation"]["ok"] is True
        and decision_manifest_shortcut_retire_json["preview"][
            "wouldClearKnownBlockingDecisions"
        ]
        is True
        and decision_manifest_shortcut_retire_json["preview"][
            "wouldAllowGoLiveAfterApplyingDecisions"
        ]
        is True,
        "decision_manifest_reply_retire_http": decision_manifest_reply_retire_json[
            "readOnly"
        ]
        is True
        and decision_manifest_reply_retire_json["automaticApplicationAllowed"] is False
        and decision_manifest_reply_retire_json["reply"]["shortcut"] == "A+D"
        and decision_manifest_reply_retire_json["reply"]["inputs"]["retireReason"]
        == "Confirmed excluded from portal cutover scope."
        and decision_manifest_reply_retire_json["manifest"]["legacyTaskAction"][
            "decision"
        ]
        == "retire-task"
        and decision_manifest_reply_retire_json["validation"]["ok"] is True
        and decision_manifest_reply_retire_json["preview"][
            "wouldAllowGoLiveAfterApplyingDecisions"
        ]
        is True,
        "decision_manifest_reply_export_xml_path_http": decision_manifest_reply_export_xml_path_json[
            "readOnly"
        ]
        is True
        and decision_manifest_reply_export_xml_path_json["automaticApplicationAllowed"] is False
        and decision_manifest_reply_export_xml_path_json["reply"]["shortcut"] == "A+C"
        and decision_manifest_reply_export_xml_path_json["reply"]["inputs"]["taskXmlPath"]
        and decision_manifest_reply_export_xml_path_json["parserInputSource"] == "taskXmlPath"
        and decision_manifest_reply_export_xml_path_json["manifest"]["legacyTaskAction"][
            "parserReport"
        ]["readOnly"]
        is True
        and decision_manifest_reply_export_xml_path_json["validation"]["ok"] is True
        and decision_manifest_reply_export_xml_path_json["preview"]["applicationPlan"][
            "stepIds"
        ][0]
        == "legacy-task-implement-wrapper-from-export",
        "decision_manifest_shortcut_export_xml_http": decision_manifest_shortcut_export_xml_json[
            "readOnly"
        ]
        is True
        and decision_manifest_shortcut_export_xml_json["legacyRunnerStarted"] is False
        and decision_manifest_shortcut_export_xml_json["externalWrites"]["nas"] is False
        and decision_manifest_shortcut_export_xml_json["automaticApplicationAllowed"] is False
        and decision_manifest_shortcut_export_xml_json["shortcut"]["normalized"] == "A+C"
        and decision_manifest_shortcut_export_xml_json["parserInputSource"] == "taskXml"
        and decision_manifest_shortcut_export_xml_json["manifest"]["legacyTaskAction"][
            "parserReport"
        ]["readOnly"]
        is True
        and decision_manifest_shortcut_export_xml_json["validation"]["ok"] is True
        and decision_manifest_shortcut_export_xml_json["preview"]["applicationPlan"][
            "stepIds"
        ][0]
        == "legacy-task-implement-wrapper-from-export",
        "decision_manifest_shortcut_invalid_http": decision_manifest_shortcut_invalid_json[
            "readOnly"
        ]
        is True
        and decision_manifest_shortcut_invalid_json["automaticApplicationAllowed"] is False
        and decision_manifest_shortcut_invalid_json["shortcut"]["valid"] is False
        and decision_manifest_shortcut_invalid_json["manifest"] is None
        and decision_manifest_shortcut_invalid_json["validation"] is None
        and decision_manifest_shortcut_invalid_json["preview"] is None
        and "A+C" in decision_manifest_shortcut_invalid_json["shortcut"]["validCombinations"],
        "decision_manifest_incomplete_http": decision_manifest_incomplete_json["ok"] is False
        and decision_manifest_incomplete_json["readOnly"] is True
        and decision_manifest_incomplete_json["legacyRunnerStarted"] is False
        and decision_manifest_incomplete_json["externalWrites"]["feishu"] is False
        and "kpiSnapshot.decision" in decision_manifest_incomplete_json["missing"]
        and "legacyTaskAction.decision" in decision_manifest_incomplete_json["missing"],
        "decision_manifest_incomplete_required_inputs_http": decision_manifest_incomplete_json[
            "requiredInputs"
        ]["readOnly"]
        is True
        and decision_manifest_incomplete_json["requiredInputs"]["kpiSnapshot"][0]["field"]
        == "kpiSnapshot.decision"
        and set(decision_manifest_incomplete_json["requiredInputs"]["kpiSnapshot"][0]["options"])
        == KPI_DECISIONS
        and decision_manifest_incomplete_json["requiredInputs"]["legacyTaskAction"][1]["field"]
        == "legacyTaskAction.parserReport"
        and decision_manifest_incomplete_json["requiredInputs"]["safety"][0]["field"]
        == "safety.enabledEnvVars"
        and "kpiSnapshot.failedCaseIds"
        in decision_manifest_incomplete_json["requiredInputs"]["evidenceFields"]["immutable"],
        "decision_manifest_retire_http": decision_manifest_retire_json["ok"] is True
        and decision_manifest_retire_json["readOnly"] is True
        and decision_manifest_retire_json["legacyRunnerStarted"] is False
        and decision_manifest_retire_json["externalWrites"]["businessDb"] is False
        and decision_manifest_retire_json["wouldClearBlockers"] is True
        and decision_manifest_retire_json["kpiSnapshot"]["caseCount"] == 0
        and decision_manifest_retire_json["kpiSnapshot"]["failedCaseIds"]
        == list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS)
        and decision_manifest_retire_json["legacyTaskAction"]["clearsBlocker"] is True
        and _is_sha256_hex(decision_manifest_retire_json["decisionFingerprint"]),
        "decision_manifest_retire_preview_http": decision_manifest_retire_preview_json["readOnly"] is True
        and decision_manifest_retire_preview_json["legacyRunnerStarted"] is False
        and decision_manifest_retire_preview_json["externalWrites"]["nas"] is False
        and decision_manifest_retire_preview_json["manifest"]["ok"] is True
        and decision_manifest_retire_preview_json["decisionFingerprint"]
        == decision_manifest_retire_json["decisionFingerprint"]
        and decision_manifest_retire_preview_json["manifest"]["decisionFingerprint"]
        == decision_manifest_retire_json["decisionFingerprint"]
        and decision_manifest_retire_preview_json["currentReadiness"]["goLiveAllowed"] is True
        and decision_manifest_retire_preview_json["wouldClearKnownBlockingDecisions"] is True
        and decision_manifest_retire_preview_json["remainingBlockerIds"] == []
        and decision_manifest_retire_preview_json["wouldAllowGoLiveAfterApplyingDecisions"] is True,
        "decision_manifest_retire_preview_plan_http": decision_manifest_retire_preview_json["applicationPlan"][
            "stepIds"
        ]
        == [
            "legacy-task-retire-from-cutover",
            "rerun-local-prelaunch-gate",
            "rerun-authorized-full-gate",
        ]
        and decision_manifest_retire_preview_json["applicationPlan"]["automaticApplicationAllowed"] is False,
        "decision_manifest_retire_preview_manual_change_set_http": decision_manifest_retire_preview_json[
            "manualChangeSet"
        ]["readOnly"]
        is True
        and decision_manifest_retire_preview_json["manualChangeSet"]["automaticApplicationAllowed"]
        is False
        and decision_manifest_retire_preview_json["manualChangeSet"]["changes"][0]["id"]
        == "legacy-task-retire-from-cutover",
        "decision_manifest_incomplete_preview_http": decision_manifest_incomplete_preview_json["manifest"]["ok"] is False
        and decision_manifest_incomplete_preview_json["remainingBlockerIds"] == []
        and decision_manifest_incomplete_preview_json["wouldAllowGoLiveAfterApplyingDecisions"] is False,
        "decision_manifest_bad_safety_http": decision_manifest_bad_safety_json["ok"] is False
        and any("externalWritesEnabled" in item for item in decision_manifest_bad_safety_json["errors"]),
        "decision_manifest_bad_safety_preview_http": decision_manifest_bad_safety_preview_json["manifest"]["ok"] is False
        and decision_manifest_bad_safety_preview_json["wouldAllowGoLiveAfterApplyingDecisions"] is False,
        "decision_manifest_env_gate_preview_plan_http": decision_manifest_env_gate_preview_json[
            "manifest"
        ]["ok"]
        is True
        and "real-execution-gate-enabled" in decision_manifest_env_gate_preview_json["remainingBlockerIds"]
        and decision_manifest_env_gate_preview_json[
            "applicationPlan"
        ]["stepIds"][0]
        == "disable-current-cutover-env-gates"
        and decision_manifest_env_gate_preview_json["applicationPlan"]["steps"][0]["enabledEnvVars"]
        == ["MWKJ2_TASK_A92BIDBOOSTSCHEDULER_CUTOVER"],
        "decision_manifest_placeholder_http": decision_manifest_placeholder_json["ok"] is False
        and any("approvedBy" in item for item in decision_manifest_placeholder_json["errors"])
        and any("approvedAt" in item for item in decision_manifest_placeholder_json["errors"]),
        "decision_manifest_tampered_evidence_http": decision_manifest_tampered_evidence_json["ok"] is False
        and any("delta" in item for item in decision_manifest_tampered_evidence_json["errors"])
        and any("unit" in item for item in decision_manifest_tampered_evidence_json["errors"])
        and any(
            "latestAuthorizedAllScope" in item
            for item in decision_manifest_tampered_evidence_json["errors"]
        )
        and decision_manifest_tampered_evidence_json["decisionFingerprint"]
        != decision_manifest_retire_json["decisionFingerprint"],
        "decision_manifest_tampered_cases_http": decision_manifest_tampered_cases_json["ok"] is False
        and any("kpiSnapshot.cases" in item for item in decision_manifest_tampered_cases_json["errors"])
        and decision_manifest_tampered_cases_json["decisionFingerprint"]
        != decision_manifest_retire_json["decisionFingerprint"],
        "decision_manifest_real_execution_http": decision_manifest_real_execution_json["ok"] is False
        and any("realExecutionEnabled" in item for item in decision_manifest_real_execution_json["errors"]),
        "decision_manifest_missing_safety_http": decision_manifest_missing_safety_json["ok"] is False
        and set(decision_manifest_missing_safety_json["missing"])
        >= {
            "safety.enabledEnvVars",
            "safety.externalWritesEnabled",
            "safety.realExecutionEnabled",
        },
        "decision_manifest_export_packet_http": decision_manifest_export_packet_json["ok"] is True
        and decision_manifest_export_packet_json["wouldClearBlockers"] is True
        and decision_manifest_export_packet_json["legacyTaskAction"]["decision"] == "export-action",
        "decision_manifest_wrong_task_export_http": decision_manifest_wrong_task_export_json["ok"]
        is False
        and any(
            "parserReport.taskUri" in item
            for item in decision_manifest_wrong_task_export_json["errors"]
        ),
        "decision_manifest_missing_artifact_export_http": decision_manifest_missing_artifact_export_json[
            "ok"
        ]
        is False
        and any(
            "requiredArtifactsPresent" in item
            for item in decision_manifest_missing_artifact_export_json["errors"]
        ),
        "windows_task_parse_http": windows_task_parse_json["readOnly"] is True
        and windows_task_parse_json["legacyRunnerStarted"] is False
        and windows_task_parse_json["externalWrites"]["scripts"] is False
        and windows_task_parse_json["parserReport"]["primaryAction"]["command"].endswith("python.exe")
        and windows_task_parse_json["parserReport"]["wrapperEvidence"]["readyForWrapperMapping"] is True,
        "checklist_known": checklist_json["known"] is True,
        "checklist_requires_decision": checklist_json["requires_user_decision"] is True,
        "wrapper_plan_blocked": wrapper_plan_json["currentPortalBehavior"] == "http-409-blocked"
        and wrapper_plan_json["executionEnabled"] is False,
        "wrapper_plan_no_runner": wrapper_plan_json["legacyRunnerStartedByDefault"] is False
        and wrapper_plan_json["externalWritesNow"]["scripts"] is False,
        "wrapper_plan_user_decision": wrapper_plan_json["requiresUserDecision"] is True
        and wrapper_plan_json["externalWritesIfEnabled"]["amazonAds"] is True,
        "dry_run_ok": dry_run_json["ok"] is True,
        "dry_run_forced": dry_run_json["execution"]["meta"]["dryRun"] is True
        and dry_run_json["execution"]["meta"]["realExecution"] is False,
        "executions_recorded": any(
            item.get("dry_run") is True
            and (item.get("meta") or {}).get("dryRun") is True
            and (item.get("meta") or {}).get("realExecution") is False
            for item in executions_json["items"]
        ),
        "rehearsal_ok": rehearsal_json["ok"] is True,
        "rehearsal_phase2": rehearsal_json["execution"]["meta"]["cutoverStage"] == "phase-2-wrapper"
        and rehearsal_json["execution"]["meta"]["rehearsalOnly"] is True,
        "rehearsal_no_runner": rehearsal_json["legacyRunnerStarted"] is False
        and rehearsal_json["externalWrites"]["scripts"] is False,
        "rehearsal_recorded": any(
            (item.get("meta") or {}).get("rehearsalOnly") is True
            and (item.get("meta") or {}).get("cutoverStage") == "phase-2-wrapper"
            for item in rehearsal_executions_json["items"]
        ),
    }
    for name, ok in checks.items():
        print(f"MWKJ2_TASKS_HTTP_CHECK {name} {str(ok).lower()}")
    if not all(checks.values()):
        raise SystemExit("MWKJ2_TASKS_HTTP_SMOKE_FAILED")
    print("MWKJ2_TASKS_HTTP_SMOKE_OK")


if __name__ == "__main__":
    run_tasks_http_smoke()
