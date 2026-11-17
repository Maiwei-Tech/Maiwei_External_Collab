from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import shlex
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mwkj2_kpi_snapshot_contract import (  # noqa: E402
    KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE,
    KPI_PROFIT_LATEST_KNOWN_ACTUAL,
    KPI_PROFIT_SNAPSHOT_CASE,
    KPI_PROFIT_SNAPSHOT_DELTA,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES,
    KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS,
)


TASK_NAME_ARTWORK_IMAGE_SYNC = "每日美工图片同步"
KPI_DECISIONS = {"accept-live-kpi-as-new-baseline", "investigate-legacy-expected-drift"}
LEGACY_TASK_DECISIONS = {"export-action", "retire-task"}
WINDOWS_TASK_EXPORT_REQUIRED_ARTIFACTS = frozenset(
    {
        "Task XML",
        "TaskPath",
        "Actions.Execute",
        "Actions.Arguments",
        "Principal.UserId",
        "Principal.RunLevel",
        "Triggers",
    }
)
PLACEHOLDER_VALUES = {"todo", "tbd", "n/a", "na", "example", "placeholder"}
KPI_BLOCKER_ID = "kpi-snapshot-re-sign-required"
LEGACY_TASK_BLOCKER_ID = "legacy-task-action-unresolved"
KNOWN_DECISION_BLOCKER_IDS = {
    KPI_BLOCKER_ID,
    LEGACY_TASK_BLOCKER_ID,
}
DECISION_FINGERPRINT_VERSION = "mwkj2-go-live-decision-manifest-v1"
VALID_DECISION_SHORTCUT_COMBINATIONS = ("A+C", "A+D", "B+C", "B+D")
DECISION_SHORTCUTS = {
    "A": {
        "manifestField": "kpiSnapshot.decision",
        "decision": "accept-live-kpi-as-new-baseline",
    },
    "B": {
        "manifestField": "kpiSnapshot.decision",
        "decision": "investigate-legacy-expected-drift",
    },
    "C": {
        "manifestField": "legacyTaskAction.decision",
        "decision": "export-action",
    },
    "D": {
        "manifestField": "legacyTaskAction.decision",
        "decision": "retire-task",
    },
}
SHORTCUT_REPLY_ALLOWED_INPUTS = {
    "approvedBy",
    "approvedAt",
    "kpiApprovedBy",
    "kpiApprovedAt",
    "taskApprovedBy",
    "taskApprovedAt",
    "retireReason",
    "taskXml",
    "taskXmlPath",
}


def build_decision_manifest_required_inputs() -> dict[str, Any]:
    return {
        "readOnly": True,
        "kpiSnapshot": [
            {
                "field": "kpiSnapshot.decision",
                "required": True,
                "options": sorted(KPI_DECISIONS),
                "clearsBlockerWhen": "accept-live-kpi-as-new-baseline",
            },
            {
                "field": "kpiSnapshot.approvedBy",
                "requiredWhen": "kpiSnapshot.decision=accept-live-kpi-as-new-baseline",
            },
            {
                "field": "kpiSnapshot.approvedAt",
                "requiredWhen": "kpiSnapshot.decision=accept-live-kpi-as-new-baseline",
                "format": "ISO timestamp",
            },
        ],
        "legacyTaskAction": [
            {
                "field": "legacyTaskAction.decision",
                "required": True,
                "options": sorted(LEGACY_TASK_DECISIONS),
            },
            {
                "field": "legacyTaskAction.parserReport",
                "requiredWhen": "legacyTaskAction.decision=export-action",
                "source": "windows-task-action parser evidence packet",
            },
            {
                "field": "legacyTaskAction.retireReason",
                "requiredWhen": "legacyTaskAction.decision=retire-task",
            },
            {
                "field": "legacyTaskAction.approvedBy",
                "requiredWhen": "legacyTaskAction.decision=retire-task",
            },
            {
                "field": "legacyTaskAction.approvedAt",
                "requiredWhen": "legacyTaskAction.decision=retire-task",
                "format": "ISO timestamp",
            },
        ],
        "safety": [
            {"field": "safety.enabledEnvVars", "required": True, "mustEqual": []},
            {"field": "safety.externalWritesEnabled", "required": True, "mustEqual": False},
            {"field": "safety.realExecutionEnabled", "required": True, "mustEqual": False},
        ],
        "evidenceFields": {
            "readOnly": True,
            "source": "backend/mwkj2_kpi_snapshot_contract.py",
            "immutable": [
                "kpiSnapshot.case",
                "kpiSnapshot.actual",
                "kpiSnapshot.signedExpected",
                "kpiSnapshot.delta",
                "kpiSnapshot.unit",
                "kpiSnapshot.cases",
                "kpiSnapshot.caseCount",
                "kpiSnapshot.failedCaseIds",
                "kpiSnapshot.latestAuthorizedAllScope",
                "legacyTaskAction.taskName",
            ],
            "detail": (
                "These fields are copied from sign-off evidence and must match "
                "validation; regenerate the template or sign-off packet instead "
                "of hand-editing them."
            ),
        },
        "detail": "These are human-provided manifest inputs only. The template does not apply decisions.",
    }


def _no_side_effects_fields() -> dict[str, Any]:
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
    }


def _kpi_re_sign_cases() -> list[dict[str, Any]]:
    return [dict(item) for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES]


def _build_decision_fingerprint(manifest: dict[str, Any]) -> str:
    payload = {
        "version": DECISION_FINGERPRINT_VERSION,
        "route": manifest.get("route"),
        "kpiSnapshot": manifest.get("kpiSnapshot") or {},
        "legacyTaskAction": manifest.get("legacyTaskAction") or {},
        "safety": manifest.get("safety") or {},
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_decision_manifest_template() -> dict[str, Any]:
    return {
        **_no_side_effects_fields(),
        "route": "Route C",
        "kpiSnapshot": {
            "case": KPI_PROFIT_SNAPSHOT_CASE.name,
            "decision": "",
            "actual": KPI_PROFIT_LATEST_KNOWN_ACTUAL,
            "signedExpected": KPI_PROFIT_SNAPSHOT_CASE.expected,
            "delta": KPI_PROFIT_SNAPSHOT_DELTA,
            "unit": KPI_PROFIT_SNAPSHOT_CASE.unit,
            "cases": _kpi_re_sign_cases(),
            "caseCount": len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES),
            "failedCaseIds": list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS),
            "approvedBy": "",
            "approvedAt": "",
            "latestAuthorizedAllScope": dict(KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE),
        },
        "legacyTaskAction": {
            "taskName": TASK_NAME_ARTWORK_IMAGE_SYNC,
            "decision": "",
            "parserReport": {},
            "retireReason": "",
            "approvedBy": "",
            "approvedAt": "",
        },
        "safety": {
            "enabledEnvVars": [],
            "externalWritesEnabled": False,
            "realExecutionEnabled": False,
        },
        "requiredInputs": build_decision_manifest_required_inputs(),
    }


def _is_blank(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def _append_missing(missing: list[str], field: str, value: Any) -> None:
    if _is_blank(value):
        missing.append(field)


def _is_placeholder(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return text in PLACEHOLDER_VALUES or (text.startswith("<") and text.endswith(">"))


def _validate_signoff_text(field: str, value: Any, errors: list[str]) -> None:
    if not _is_blank(value) and _is_placeholder(value):
        errors.append(f"{field} must be a real signer value, not a placeholder")


def _validate_signoff_time(field: str, value: Any, errors: list[str]) -> None:
    if _is_blank(value):
        return
    text = str(value).strip()
    if _is_placeholder(text):
        errors.append(f"{field} must be a real ISO timestamp, not a placeholder")
        return
    try:
        datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        errors.append(f"{field} must be an ISO timestamp")


def _validate_kpi(manifest: dict[str, Any], missing: list[str], errors: list[str]) -> dict[str, Any]:
    payload = manifest.get("kpiSnapshot") or {}
    decision = payload.get("decision")
    if not decision:
        missing.append("kpiSnapshot.decision")
    elif decision not in KPI_DECISIONS:
        errors.append(f"kpiSnapshot.decision must be one of {sorted(KPI_DECISIONS)}")

    if payload.get("case") != KPI_PROFIT_SNAPSHOT_CASE.name:
        errors.append(f"kpiSnapshot.case must be {KPI_PROFIT_SNAPSHOT_CASE.name}")
    if float(payload.get("actual") or 0) != KPI_PROFIT_LATEST_KNOWN_ACTUAL:
        errors.append("kpiSnapshot.actual does not match the latest known actual")
    if float(payload.get("signedExpected") or 0) != KPI_PROFIT_SNAPSHOT_CASE.expected:
        errors.append("kpiSnapshot.signedExpected does not match the signed snapshot")
    if float(payload.get("delta") or 0) != KPI_PROFIT_SNAPSHOT_DELTA:
        errors.append("kpiSnapshot.delta does not match the latest known delta")
    if payload.get("unit") != KPI_PROFIT_SNAPSHOT_CASE.unit:
        errors.append(f"kpiSnapshot.unit must be {KPI_PROFIT_SNAPSHOT_CASE.unit}")
    if dict(payload.get("latestAuthorizedAllScope") or {}) != dict(KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE):
        errors.append("kpiSnapshot.latestAuthorizedAllScope does not match the latest authorized gate summary")
    if list(payload.get("cases") or []) != _kpi_re_sign_cases():
        errors.append("kpiSnapshot.cases does not match the latest signed snapshot drift cases")
    if int(payload.get("caseCount") or 0) != len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES):
        errors.append("kpiSnapshot.caseCount does not match the latest signed snapshot drift count")
    if list(payload.get("failedCaseIds") or []) != list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS):
        errors.append("kpiSnapshot.failedCaseIds does not match the latest signed snapshot drift cases")

    if decision == "accept-live-kpi-as-new-baseline":
        _append_missing(missing, "kpiSnapshot.approvedBy", payload.get("approvedBy"))
        _append_missing(missing, "kpiSnapshot.approvedAt", payload.get("approvedAt"))
        _validate_signoff_text("kpiSnapshot.approvedBy", payload.get("approvedBy"), errors)
        _validate_signoff_time("kpiSnapshot.approvedAt", payload.get("approvedAt"), errors)

    return {
        "decision": decision or "",
        "clearsBlocker": decision == "accept-live-kpi-as-new-baseline",
        "cases": _kpi_re_sign_cases(),
        "caseCount": len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES),
        "failedCaseIds": list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS),
    }


def _parser_report_ready(parser_report: dict[str, Any]) -> bool:
    primary_action = parser_report.get("primaryAction") or {}
    wrapper_evidence = parser_report.get("wrapperEvidence") or {}
    return bool(primary_action.get("command")) and bool(
        wrapper_evidence.get("readyForWrapperMapping")
    ) and not list(wrapper_evidence.get("missingRequiredArtifacts") or [])


def _parser_report_matches_task(parser_report: dict[str, Any]) -> bool:
    task_name = str(parser_report.get("taskUri") or "").strip().replace("/", "\\").strip("\\")
    return task_name == TASK_NAME_ARTWORK_IMAGE_SYNC


def _missing_parser_report_artifacts(parser_report: dict[str, Any]) -> list[str]:
    wrapper_evidence = parser_report.get("wrapperEvidence") or {}
    present = {
        str(item)
        for item in list(wrapper_evidence.get("requiredArtifactsPresent") or [])
    }
    return sorted(WINDOWS_TASK_EXPORT_REQUIRED_ARTIFACTS - present)


def _normalize_parser_report(payload: dict[str, Any], errors: list[str]) -> dict[str, Any]:
    parser_report = payload.get("parserReport")
    if not isinstance(parser_report, dict):
        return payload

    if payload.get("readOnly") is not True:
        errors.append("legacyTaskAction.parserReport packet readOnly must be true")
    if payload.get("legacyRunnerStarted") is not False:
        errors.append("legacyTaskAction.parserReport packet legacyRunnerStarted must be false")

    external_writes = payload.get("externalWrites") or {}
    enabled_writes = [
        key
        for key in ("scripts", "businessDb", "amazonAds", "feishu", "nas")
        if external_writes.get(key) is not False
    ]
    if enabled_writes:
        errors.append(
            "legacyTaskAction.parserReport packet externalWrites must all be false: "
            + ", ".join(enabled_writes)
        )

    return parser_report


def _validate_legacy_task(
    manifest: dict[str, Any],
    missing: list[str],
    errors: list[str],
) -> dict[str, Any]:
    payload = manifest.get("legacyTaskAction") or {}
    decision = payload.get("decision")
    if not decision:
        missing.append("legacyTaskAction.decision")
    elif decision not in LEGACY_TASK_DECISIONS:
        errors.append(f"legacyTaskAction.decision must be one of {sorted(LEGACY_TASK_DECISIONS)}")

    if payload.get("taskName") != TASK_NAME_ARTWORK_IMAGE_SYNC:
        errors.append(f"legacyTaskAction.taskName must be {TASK_NAME_ARTWORK_IMAGE_SYNC}")

    clears = False
    if decision == "retire-task":
        _append_missing(missing, "legacyTaskAction.retireReason", payload.get("retireReason"))
        _append_missing(missing, "legacyTaskAction.approvedBy", payload.get("approvedBy"))
        _append_missing(missing, "legacyTaskAction.approvedAt", payload.get("approvedAt"))
        _validate_signoff_text("legacyTaskAction.retireReason", payload.get("retireReason"), errors)
        _validate_signoff_text("legacyTaskAction.approvedBy", payload.get("approvedBy"), errors)
        _validate_signoff_time("legacyTaskAction.approvedAt", payload.get("approvedAt"), errors)
        clears = all(
            not _is_blank(payload.get(field))
            for field in ("retireReason", "approvedBy", "approvedAt")
        )
    elif decision == "export-action":
        parser_report = _normalize_parser_report(payload.get("parserReport") or {}, errors)
        parser_ready = _parser_report_ready(parser_report)
        parser_matches_task = _parser_report_matches_task(parser_report)
        missing_artifacts = _missing_parser_report_artifacts(parser_report)
        if not parser_ready:
            errors.append(
                "legacyTaskAction.parserReport must include primaryAction.command and ready wrapperEvidence"
            )
        if not parser_matches_task:
            errors.append(
                f"legacyTaskAction.parserReport.taskUri must match {TASK_NAME_ARTWORK_IMAGE_SYNC}"
            )
        if missing_artifacts:
            errors.append(
                "legacyTaskAction.parserReport.wrapperEvidence.requiredArtifactsPresent missing: "
                + ", ".join(missing_artifacts)
            )
        clears = parser_ready and parser_matches_task and not missing_artifacts

    return {
        "decision": decision or "",
        "clearsBlocker": clears,
    }


def _validate_safety(manifest: dict[str, Any], errors: list[str]) -> dict[str, Any]:
    payload = manifest.get("safety") or {}
    missing: list[str] = []
    for key in ("enabledEnvVars", "externalWritesEnabled", "realExecutionEnabled"):
        if key not in payload:
            missing.append(f"safety.{key}")
    enabled_env_vars = list(payload.get("enabledEnvVars") or [])
    external_writes_enabled = bool(payload.get("externalWritesEnabled"))
    real_execution_enabled = bool(payload.get("realExecutionEnabled"))
    if enabled_env_vars:
        errors.append("safety.enabledEnvVars must be empty before go-live sign-off")
    if external_writes_enabled:
        errors.append("safety.externalWritesEnabled must be false before go-live sign-off")
    if real_execution_enabled:
        errors.append("safety.realExecutionEnabled must be false before go-live sign-off")
    return {
        "enabledEnvVars": enabled_env_vars,
        "externalWritesEnabled": external_writes_enabled,
        "realExecutionEnabled": real_execution_enabled,
        "closed": not enabled_env_vars and not external_writes_enabled and not real_execution_enabled,
        "missing": missing,
    }


def validate_decision_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    missing: list[str] = []
    errors: list[str] = []
    if manifest.get("route") != "Route C":
        errors.append("route must be Route C")

    kpi = _validate_kpi(manifest, missing, errors)
    legacy_task = _validate_legacy_task(manifest, missing, errors)
    safety = _validate_safety(manifest, errors)
    missing.extend(safety["missing"])
    ok = not missing and not errors
    would_clear_blockers = (
        ok and kpi["clearsBlocker"] and legacy_task["clearsBlocker"] and safety["closed"]
    )
    return {
        **_no_side_effects_fields(),
        "ok": ok,
        "decisionFingerprint": _build_decision_fingerprint(manifest),
        "decisionFingerprintVersion": DECISION_FINGERPRINT_VERSION,
        "requiredInputs": build_decision_manifest_required_inputs(),
        "missing": missing,
        "errors": errors,
        "wouldClearBlockers": would_clear_blockers,
        "kpiSnapshot": kpi,
        "legacyTaskAction": legacy_task,
        "safety": safety,
    }


def _readiness_blocker_ids(readiness: dict[str, Any]) -> list[str]:
    return [str(item.get("id")) for item in readiness.get("blockers") or [] if item.get("id")]


def _readiness_safety_closed(readiness: dict[str, Any]) -> bool:
    safety = readiness.get("safety") or {}
    return (
        not bool(safety.get("realExecutionEnabled"))
        and not bool(safety.get("externalWritesEnabled"))
        and not list(safety.get("enabledEnvVars") or [])
    )


def _summarize_current_readiness(readiness: dict[str, Any]) -> dict[str, Any]:
    safety = readiness.get("safety") or {}
    blocker_ids = _readiness_blocker_ids(readiness)
    return {
        "goLiveAllowed": bool(readiness.get("goLiveAllowed")),
        "blockerCount": len(blocker_ids),
        "blockerIds": blocker_ids,
        "enabledEnvVars": list(safety.get("enabledEnvVars") or []),
        "externalWritesEnabled": bool(safety.get("externalWritesEnabled")),
        "realExecutionEnabled": bool(safety.get("realExecutionEnabled")),
    }


def _build_application_plan(
    validation: dict[str, Any],
    readiness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    safety = (readiness or {}).get("safety") or {}
    enabled_env_vars = list(safety.get("enabledEnvVars") or [])
    if validation["ok"] and (
        enabled_env_vars
        or bool(safety.get("externalWritesEnabled"))
        or bool(safety.get("realExecutionEnabled"))
    ):
        steps.append(
            {
                "id": "disable-current-cutover-env-gates",
                "kind": "runtime-safety",
                "writesNow": False,
                "target": "runtime environment",
                "enabledEnvVars": enabled_env_vars,
                "externalWritesEnabled": bool(safety.get("externalWritesEnabled")),
                "realExecutionEnabled": bool(safety.get("realExecutionEnabled")),
                "description": (
                    "Disable any currently enabled Route C/SP cutover env gates before applying signed "
                    "decisions or treating preview as go-live-ready."
                ),
                "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_prelaunch_readiness_smoke.py",
            }
        )

    if (
        validation["ok"]
        and validation["kpiSnapshot"]["decision"] == "accept-live-kpi-as-new-baseline"
        and KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES
    ):
        steps.append(
            {
                "id": "kpi-rebaseline-contract",
                "kind": "manual-code-change",
                "writesNow": False,
                "target": "backend/mwkj2_kpi_snapshot_contract.py",
                "description": (
                    "After business approval, update the signed expected values for the listed "
                    f"{len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES)} KPI snapshot drift cases "
                    "and keep the latest gate summary in the same contract module."
                ),
                "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_kpi_snapshot_contract_smoke.py",
            }
        )

    legacy_decision = validation["legacyTaskAction"]["decision"]
    if validation["ok"] and legacy_decision == "retire-task":
        steps.append(
            {
                "id": "legacy-task-retire-from-cutover",
                "kind": "manual-cutover-record",
                "writesNow": False,
                "target": "backend/mwkj2_tasks/registry.py",
                "description": (
                    f"Record that {TASK_NAME_ARTWORK_IMAGE_SYNC} is intentionally outside portal cutover scope, "
                    "then remove or mark its unresolved wrapper blocker only after approval evidence is retained."
                ),
                "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_cutover_readiness_smoke.py",
            }
        )
    elif validation["ok"] and legacy_decision == "export-action":
        steps.append(
            {
                "id": "legacy-task-implement-wrapper-from-export",
                "kind": "manual-wrapper-implementation",
                "writesNow": False,
                "target": "backend/mwkj2_tasks/wrapper_plan.py",
                "description": (
                    f"Use the exported {TASK_NAME_ARTWORK_IMAGE_SYNC} Action parserReport to implement the portal wrapper "
                    "metadata, keep it disabled by default, and verify the old runner has a single owner before cutover."
                ),
                "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_task_wrapper_plan_smoke.py",
            }
        )

    if validation["ok"]:
        steps.extend(
            [
                {
                    "id": "rerun-local-prelaunch-gate",
                    "kind": "verification",
                    "writesNow": False,
                    "target": "local prelaunch gate",
                    "description": "Verify local Route C/SP/task safety contracts after applying approved decisions.",
                    "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_prelaunch_smoke.py --scope local",
                },
                {
                    "id": "rerun-authorized-full-gate",
                    "kind": "verification",
                    "writesNow": False,
                    "target": "authorized full prelaunch gate",
                    "description": (
                        "Run the full read-only gate with controlled business DB access and confirm no failures remain "
                        "before any portal real writer cutover."
                    ),
                    "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_prelaunch_smoke.py --scope all",
                },
            ]
        )

    return {
        "readOnly": True,
        "automaticApplicationAllowed": False,
        "stepIds": [step["id"] for step in steps],
        "steps": steps,
        "detail": "This plan is advisory only. It does not modify code, update KPI snapshots, retire tasks, enable env gates, or start runners.",
    }


def _build_manual_change_set(validation: dict[str, Any]) -> dict[str, Any]:
    changes: list[dict[str, Any]] = []
    if (
        validation["ok"]
        and validation["kpiSnapshot"]["decision"] == "accept-live-kpi-as-new-baseline"
        and KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES
    ):
        changes.append(
            {
                "id": "kpi-rebaseline-contract",
                "kind": "manual-code-change",
                "writesNow": False,
                "file": "backend/mwkj2_kpi_snapshot_contract.py",
                "case": KPI_PROFIT_SNAPSHOT_CASE.name,
                "unit": KPI_PROFIT_SNAPSHOT_CASE.unit,
                "expectedFrom": KPI_PROFIT_SNAPSHOT_CASE.expected,
                "expectedTo": KPI_PROFIT_LATEST_KNOWN_ACTUAL,
                "caseCount": len(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES),
                "failedCaseIds": list(KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASE_IDS),
                "expectedUpdates": [
                    {
                        "case": item["case"],
                        "unit": item["unit"],
                        "expectedFrom": item["signedExpected"],
                        "expectedTo": item["latestKnownActual"],
                        "delta": item["delta"],
                    }
                    for item in KPI_SNAPSHOT_RE_SIGN_REQUIRED_CASES
                ],
                "latestAuthorizedAllScope": dict(KPI_PROFIT_LATEST_AUTHORIZED_ALL_SCOPE),
                "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_kpi_snapshot_contract_smoke.py",
            }
        )

    legacy_decision = validation["legacyTaskAction"]["decision"]
    if validation["ok"] and legacy_decision == "retire-task":
        changes.append(
            {
                "id": "legacy-task-retire-from-cutover",
                "kind": "manual-cutover-record",
                "writesNow": False,
                "file": "backend/mwkj2_tasks/registry.py",
                "taskName": TASK_NAME_ARTWORK_IMAGE_SYNC,
                "decision": "retire-task",
                "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_cutover_readiness_smoke.py",
            }
        )
    elif validation["ok"] and legacy_decision == "export-action":
        changes.append(
            {
                "id": "legacy-task-implement-wrapper-from-export",
                "kind": "manual-wrapper-implementation",
                "writesNow": False,
                "file": "backend/mwkj2_tasks/wrapper_plan.py",
                "taskName": TASK_NAME_ARTWORK_IMAGE_SYNC,
                "decision": "export-action",
                "parserReportAccepted": True,
                "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_task_wrapper_plan_smoke.py",
            }
        )

    if validation["ok"]:
        changes.extend(
            [
                {
                    "id": "rerun-local-prelaunch-gate",
                    "kind": "verification",
                    "writesNow": False,
                    "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_prelaunch_smoke.py --scope local",
                },
                {
                    "id": "rerun-authorized-full-gate",
                    "kind": "verification",
                    "writesNow": False,
                    "verifyCommand": r"C:\Users\Administrator\anaconda3\python.exe backend\mwkj2_prelaunch_smoke.py --scope all",
                },
            ]
        )

    return {
        "readOnly": True,
        "automaticApplicationAllowed": False,
        "changeIds": [change["id"] for change in changes],
        "changes": changes,
        "detail": "Manual change hints only. No files, database rows, env vars, runners, Feishu messages, Ads writes, or NAS paths are changed.",
    }


def build_decision_manifest_preview(
    manifest: dict[str, Any],
    readiness: dict[str, Any],
) -> dict[str, Any]:
    validation = validate_decision_manifest(manifest)
    current_blocker_ids = _readiness_blocker_ids(readiness)
    current_known_blocker_ids = [
        blocker_id for blocker_id in current_blocker_ids if blocker_id in KNOWN_DECISION_BLOCKER_IDS
    ]
    cleared_blocker_ids: list[str] = []
    if validation["ok"]:
        if validation["kpiSnapshot"]["clearsBlocker"]:
            cleared_blocker_ids.append(KPI_BLOCKER_ID)
        if validation["legacyTaskAction"]["clearsBlocker"]:
            cleared_blocker_ids.append(LEGACY_TASK_BLOCKER_ID)

    cleared_set = set(cleared_blocker_ids)
    remaining_blockers = [
        item for item in readiness.get("blockers") or [] if item.get("id") not in cleared_set
    ]
    remaining_blocker_ids = _readiness_blocker_ids({"blockers": remaining_blockers})
    unexpected_blocker_ids = [
        blocker_id for blocker_id in current_blocker_ids if blocker_id not in KNOWN_DECISION_BLOCKER_IDS
    ]
    would_clear_known = validation["ok"] and set(current_known_blocker_ids).issubset(cleared_set)
    would_allow_after_decisions = (
        validation["ok"]
        and would_clear_known
        and not unexpected_blocker_ids
        and _readiness_safety_closed(readiness)
    )

    return {
        **_no_side_effects_fields(),
        "route": "Route C",
        "decisionFingerprint": validation["decisionFingerprint"],
        "decisionFingerprintVersion": validation["decisionFingerprintVersion"],
        "manifest": validation,
        "currentReadiness": _summarize_current_readiness(readiness),
        "knownDecisionBlockerIds": current_known_blocker_ids,
        "clearedBlockerIds": cleared_blocker_ids,
        "remainingBlockerIds": remaining_blocker_ids,
        "remainingBlockers": remaining_blockers,
        "unexpectedBlockerIds": unexpected_blocker_ids,
        "wouldClearKnownBlockingDecisions": would_clear_known,
        "wouldAllowGoLiveAfterApplyingDecisions": would_allow_after_decisions,
        "applicationPlan": _build_application_plan(validation, readiness),
        "manualChangeSet": _build_manual_change_set(validation),
        "detail": (
            "Read-only preview. It does not update the signed KPI snapshot, retire or export tasks, "
            "enable env gates, start runners, send Feishu notifications, write Amazon Ads, or write NAS."
        ),
    }


def _normalize_shortcut_reply(value: str) -> str:
    text = str(value or "").strip().upper()
    for char in (" ", "\t", "\r", "\n"):
        text = text.replace(char, "")
    text = text.replace("/", "+").replace(",", "+").replace(";", "+")
    if "+" not in text and len(text) == 2:
        text = f"{text[0]}+{text[1]}"
    return text


def _shortcut_packet(
    raw_shortcut: str,
    normalized: str,
    errors: list[str],
) -> dict[str, Any]:
    return {
        "raw": raw_shortcut,
        "normalized": normalized,
        "valid": not errors,
        "errors": errors,
        "validCombinations": list(VALID_DECISION_SHORTCUT_COMBINATIONS),
        "shortcutLegend": dict(DECISION_SHORTCUTS),
    }


def _shortcut_input(inputs: dict[str, Any], specific_key: str, fallback_key: str) -> Any:
    value = inputs.get(specific_key)
    if value is None or str(value).strip() == "":
        return inputs.get(fallback_key, "")
    return value


def build_decision_manifest_from_shortcuts(
    shortcut: str,
    inputs: dict[str, Any] | None = None,
    readiness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    provided = dict(inputs or {})
    parser_input_source = ""
    normalized = _normalize_shortcut_reply(shortcut)
    errors: list[str] = []
    if normalized not in VALID_DECISION_SHORTCUT_COMBINATIONS:
        errors.append(
            "shortcut must be one of "
            + ", ".join(VALID_DECISION_SHORTCUT_COMBINATIONS)
        )

    shortcut_info = _shortcut_packet(shortcut, normalized, errors)
    if errors:
        return {
            **_no_side_effects_fields(),
            "route": "Route C",
            "automaticApplicationAllowed": False,
            "shortcut": shortcut_info,
            "manifest": None,
            "validation": None,
            "preview": None,
            "requiredInputs": build_decision_manifest_required_inputs(),
            "detail": "Invalid shortcut. No manifest was generated and no decision was applied.",
        }

    kpi_shortcut, task_shortcut = normalized.split("+", 1)
    manifest = build_decision_manifest_template()
    manifest["kpiSnapshot"]["decision"] = DECISION_SHORTCUTS[kpi_shortcut]["decision"]
    manifest["legacyTaskAction"]["decision"] = DECISION_SHORTCUTS[task_shortcut]["decision"]

    manifest["kpiSnapshot"]["approvedBy"] = _shortcut_input(
        provided,
        "kpiApprovedBy",
        "approvedBy",
    )
    manifest["kpiSnapshot"]["approvedAt"] = _shortcut_input(
        provided,
        "kpiApprovedAt",
        "approvedAt",
    )
    manifest["legacyTaskAction"]["approvedBy"] = _shortcut_input(
        provided,
        "taskApprovedBy",
        "approvedBy",
    )
    manifest["legacyTaskAction"]["approvedAt"] = _shortcut_input(
        provided,
        "taskApprovedAt",
        "approvedAt",
    )
    manifest["legacyTaskAction"]["retireReason"] = provided.get("retireReason", "")
    if "parserReport" in provided:
        manifest["legacyTaskAction"]["parserReport"] = provided.get("parserReport") or {}
        parser_input_source = "parserReport"
    elif provided.get("taskXml"):
        from mwkj2_windows_task_action_parser import (
            build_windows_task_action_parse_packet,
            parse_windows_task_xml,
        )

        manifest["legacyTaskAction"]["parserReport"] = build_windows_task_action_parse_packet(
            parse_windows_task_xml(str(provided.get("taskXml") or ""))
        )
        parser_input_source = "taskXml"

    validation = validate_decision_manifest(manifest)
    preview = (
        build_decision_manifest_preview(manifest, readiness)
        if readiness is not None
        else None
    )
    return {
        **_no_side_effects_fields(),
        "route": "Route C",
        "automaticApplicationAllowed": False,
        "shortcut": shortcut_info,
        "manifest": manifest,
        "validation": validation,
        "preview": preview,
        "requiredInputs": build_decision_manifest_required_inputs(),
        "parserInputSource": parser_input_source,
        "providedInputFields": sorted(provided),
        "detail": (
            "Read-only draft from user shortcut. It does not update KPI snapshots, "
            "retire or export tasks, enable env gates, start runners, send Feishu, "
            "write Amazon Ads, write the business DB, or write NAS."
        ),
    }


def _parse_decision_reply(reply: str) -> dict[str, Any]:
    raw = str(reply or "").strip()
    errors: list[str] = []
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        parts = []
        errors.append(f"reply parse error: {exc}")

    shortcut = ""
    inputs: dict[str, Any] = {}
    if parts:
        first = parts[0]
        remaining = parts[1:]
        if "=" in first:
            key, value = first.split("=", 1)
            if key == "shortcut":
                shortcut = value
            else:
                errors.append("reply must start with a shortcut such as A+D or shortcut=A+D")
                remaining = parts
        else:
            shortcut = first

        for item in remaining:
            if "=" not in item:
                errors.append(f"reply token must be key=value: {item}")
                continue
            key, value = item.split("=", 1)
            if key not in SHORTCUT_REPLY_ALLOWED_INPUTS:
                errors.append(f"unsupported reply field: {key}")
                continue
            inputs[key] = value
    elif not errors:
        errors.append("reply is required")

    normalized = _normalize_shortcut_reply(shortcut)
    if normalized not in VALID_DECISION_SHORTCUT_COMBINATIONS:
        errors.append(
            "shortcut must be one of "
            + ", ".join(VALID_DECISION_SHORTCUT_COMBINATIONS)
        )

    return {
        "raw": raw,
        "shortcut": normalized,
        "inputs": inputs,
        "valid": not errors,
        "errors": errors,
        "allowedInputFields": sorted(SHORTCUT_REPLY_ALLOWED_INPUTS),
        "format": "A+D approvedBy=<owner> approvedAt=<iso-time> retireReason=\"<reason>\"",
    }


def build_decision_manifest_from_reply(
    reply: str,
    readiness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    parsed = _parse_decision_reply(reply)
    if not parsed["valid"]:
        return {
            **_no_side_effects_fields(),
            "route": "Route C",
            "automaticApplicationAllowed": False,
            "reply": parsed,
            "manifest": None,
            "validation": None,
            "preview": None,
            "requiredInputs": build_decision_manifest_required_inputs(),
            "detail": "Invalid shortcut reply. No manifest was generated and no decision was applied.",
        }

    shortcut_inputs = dict(parsed["inputs"])
    parser_input_source_override = ""
    task_xml_path = str(shortcut_inputs.get("taskXmlPath") or "").strip()
    if task_xml_path:
        try:
            shortcut_inputs["taskXml"] = Path(task_xml_path).read_text(encoding="utf-8")
            parser_input_source_override = "taskXmlPath"
        except (OSError, UnicodeError) as exc:
            parsed["valid"] = False
            parsed["errors"] = [
                *parsed["errors"],
                f"taskXmlPath could not be read: {exc}",
            ]
            return {
                **_no_side_effects_fields(),
                "route": "Route C",
                "automaticApplicationAllowed": False,
                "reply": parsed,
                "manifest": None,
                "validation": None,
                "preview": None,
                "requiredInputs": build_decision_manifest_required_inputs(),
                "detail": "Invalid shortcut reply. No manifest was generated and no decision was applied.",
            }

    payload = build_decision_manifest_from_shortcuts(
        parsed["shortcut"],
        shortcut_inputs,
        readiness,
    )
    if parser_input_source_override:
        payload["parserInputSource"] = parser_input_source_override
        payload["providedInputFields"] = sorted(
            {
                item
                for item in payload.get("providedInputFields", [])
                if item != "taskXml"
            }
            | {"taskXmlPath"}
        )
        payload["taskXmlPathRead"] = True
    payload["reply"] = parsed
    payload["detail"] = (
        "Read-only draft from user reply. It does not update KPI snapshots, "
        "retire or export tasks, enable env gates, start runners, send Feishu, "
        "write Amazon Ads, write the business DB, or write NAS."
    )
    return payload


def _load_manifest(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("manifest root must be an object")
    return payload


def run_cli(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Build, validate, or preview a mwkj2 go-live decision manifest.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--template", action="store_true", help="Print a decision manifest template.")
    group.add_argument("--validate", metavar="PATH", help="Validate a decision manifest JSON file.")
    group.add_argument("--preview", metavar="PATH", help="Preview whether a manifest would clear current blockers.")
    group.add_argument("--from-shortcuts", metavar="A+D", help="Build a read-only manifest draft from A/B/C/D shortcuts.")
    group.add_argument("--from-reply", metavar="TEXT", help="Build a read-only manifest draft from a shortcut reply string.")
    parser.add_argument("--approved-by", default="", help="Default signer for shortcut drafts.")
    parser.add_argument("--approved-at", default="", help="Default ISO approval time for shortcut drafts.")
    parser.add_argument("--kpi-approved-by", default="", help="KPI signer override for shortcut drafts.")
    parser.add_argument("--kpi-approved-at", default="", help="KPI approval time override for shortcut drafts.")
    parser.add_argument("--task-approved-by", default="", help="Legacy task signer override for shortcut drafts.")
    parser.add_argument("--task-approved-at", default="", help="Legacy task approval time override for shortcut drafts.")
    parser.add_argument("--retire-reason", default="", help="Retirement reason for D shortcut drafts.")
    parser.add_argument("--parser-report", default="", help="JSON parser report/evidence packet for C shortcut drafts.")
    parser.add_argument("--task-xml", default="", help="Windows Task XML path for C shortcut drafts.")
    args = parser.parse_args(argv)

    if args.template:
        payload = build_decision_manifest_template()
    elif args.validate:
        payload = validate_decision_manifest(_load_manifest(args.validate))
    elif args.preview:
        from mwkj2_tasks.prelaunch import build_prelaunch_readiness_report

        payload = build_decision_manifest_preview(
            _load_manifest(args.preview),
            build_prelaunch_readiness_report(),
        )
    elif args.from_shortcuts:
        from mwkj2_tasks.prelaunch import build_prelaunch_readiness_report

        shortcut_inputs: dict[str, Any] = {
            "approvedBy": args.approved_by,
            "approvedAt": args.approved_at,
            "kpiApprovedBy": args.kpi_approved_by,
            "kpiApprovedAt": args.kpi_approved_at,
            "taskApprovedBy": args.task_approved_by,
            "taskApprovedAt": args.task_approved_at,
            "retireReason": args.retire_reason,
        }
        if args.parser_report:
            shortcut_inputs["parserReport"] = _load_manifest(args.parser_report)
        elif args.task_xml:
            with open(args.task_xml, "r", encoding="utf-8") as handle:
                shortcut_inputs["taskXml"] = handle.read()
        payload = build_decision_manifest_from_shortcuts(
            args.from_shortcuts,
            shortcut_inputs,
            build_prelaunch_readiness_report(),
        )
    else:
        from mwkj2_tasks.prelaunch import build_prelaunch_readiness_report

        payload = build_decision_manifest_from_reply(
            args.from_reply,
            build_prelaunch_readiness_report(),
        )
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    run_cli()
