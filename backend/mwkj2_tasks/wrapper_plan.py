from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

from .registry import cutover_checklist, find_registry_item, list_registry


LEGACY_ROOT_ENV = "MWKJ2_LEGACY_ROOT"
DEFAULT_LEGACY_ROOT = Path(r"C:\Users\Administrator\Downloads\mwkj2\mwkj2")
LOCAL_LEGACY_ROOT = Path(r"E:\html\mwkj2")
FALLBACK_LEGACY_ROOTS = (DEFAULT_LEGACY_ROOT, LOCAL_LEGACY_ROOT)
RUNNER_FRAGMENT_RE = re.compile(
    r"(?:(?:scripts|maiweiautoSP)/[A-Za-z0-9_./ -]+?\.(?:py|js|ps1)|"
    r"(?:ecosystem\.config\.js|app\.js|routes\.js|fund_alert\.js|new_arrival_notify\.js))"
)
EXTERNAL_COMMAND_RE = re.compile(r"\brobocopy\s+(?:\"[^\"]+\"|\S+)(?:\s+(?:\"[^\"]+\"|\S+))*", re.IGNORECASE)
EXTERNAL_WRITES_NOW = {
    "scripts": False,
    "businessDb": False,
    "amazonAds": False,
    "feishu": False,
    "nas": False,
}


def resolve_legacy_root(env: Optional[Dict[str, str]] = None) -> Path:
    values = env if env is not None else os.environ
    raw = str(values.get(LEGACY_ROOT_ENV, "")).strip()
    if raw:
        return Path(raw)
    for candidate in FALLBACK_LEGACY_ROOTS:
        if candidate.exists():
            return candidate
    return DEFAULT_LEGACY_ROOT


def _legacy_root(env: Optional[Dict[str, str]] = None) -> Path:
    return resolve_legacy_root(env)


def _legacy_runner_files(legacy_runner: str, env: Optional[Dict[str, str]] = None) -> list[Dict[str, Any]]:
    root = _legacy_root(env)
    fragments: list[str] = []
    seen: set[str] = set()
    for match in RUNNER_FRAGMENT_RE.finditer(str(legacy_runner or "").replace("\\", "/")):
        fragment = match.group(0).strip().strip(".")
        if not fragment or fragment in seen:
            continue
        seen.add(fragment)
        fragments.append(fragment)
    files: list[Dict[str, Any]] = []
    for fragment in fragments:
        path = root / fragment.replace("/", os.sep)
        files.append({
            "fragment": fragment,
            "path": str(path),
            "exists": path.exists(),
        })
    return files


def _legacy_runner_commands(legacy_runner: str) -> list[str]:
    commands: list[str] = []
    seen: set[str] = set()
    for match in EXTERNAL_COMMAND_RE.finditer(str(legacy_runner or "")):
        command = match.group(0).strip()
        if not command or command in seen:
            continue
        seen.add(command)
        commands.append(command)
    return commands


def _legacy_runner_resolution(files: list[Dict[str, Any]], commands: Optional[list[str]] = None) -> Dict[str, Any]:
    command_refs = list(commands or [])
    missing = [item["fragment"] for item in files if not item.get("exists")]
    return {
        "hasFileReference": bool(files),
        "hasExternalCommand": bool(command_refs),
        "hasResolvedReference": bool(files) or bool(command_refs),
        "allReferencedFilesExist": bool(files) and not missing,
        "missingFragments": missing,
    }


def _wrapper_implementation_blockers(
    item: Dict[str, Any],
    resolution: Dict[str, Any],
    *,
    requires_old_runner_stop: bool,
) -> list[str]:
    if item.get("portal_stage") in {"safe-file-generation", "retired"}:
        return []

    blockers: list[str] = []
    if requires_old_runner_stop and not resolution.get("hasResolvedReference"):
        blockers.append("legacy-runner-reference-unresolved")
    if resolution.get("missingFragments"):
        blockers.append("legacy-runner-file-missing")
    return blockers


def task_wrapper_env_var(task_name: str) -> str:
    raw_name = str(task_name or "").strip()
    slug = re.sub(r"[^A-Za-z0-9]+", "_", raw_name).strip("_").upper()
    if len(slug) < 3:
        digest = hashlib.sha1(raw_name.encode("utf-8", errors="ignore")).hexdigest()[:12].upper()
        slug = f"TASK_{digest}"
    return f"MWKJ2_TASK_{slug[:80]}_CUTOVER"


def task_wrapper_execution_enabled(task_name: str, env: Optional[Dict[str, str]] = None) -> bool:
    values = env if env is not None else os.environ
    return str(values.get(task_wrapper_env_var(task_name), "")).strip().lower() == "enabled"


def _external_writes_if_enabled(item: Dict[str, Any]) -> Dict[str, Any]:
    if item.get("portal_stage") == "retired":
        return dict(EXTERNAL_WRITES_NOW)
    risks = set(item.get("risks") or [])
    stage = item.get("portal_stage") or ""
    source = item.get("source") or ""
    starts_script = source in {"pm2-process", "pm2-scheduler", "windows-task"} or stage == "blocked"
    return {
        "scripts": bool(starts_script),
        "businessDb": "business_db_write" in risks,
        "amazonAds": "amazon_ads_write" in risks,
        "feishu": "feishu" in risks,
        "nas": "nas_write" in risks,
    }


def _requires_old_runner_stop(item: Dict[str, Any], checklist: Dict[str, Any]) -> bool:
    if item.get("portal_stage") in {"safe-file-generation", "retired"}:
        return False
    if item.get("source") in {"pm2-process", "pm2-scheduler", "windows-task"}:
        return True
    return bool(checklist.get("requires_user_decision") or item.get("portal_stage") == "blocked")


def _legacy_stop_instruction(item: Dict[str, Any]) -> str:
    if item.get("portal_stage") == "retired":
        return "No portal wrapper will be enabled; keep this task outside portal scheduler cutover scope."
    source = item.get("source")
    if source == "windows-task":
        return "Disable or pause the matching Windows Task before enabling portal execution."
    if source in {"pm2-process", "pm2-scheduler"}:
        return "Stop or disable the matching PM2 process/scheduler before enabling portal execution."
    return "Confirm the legacy real runner is stopped before enabling portal execution."


def _unknown_plan(task_name: str) -> Dict[str, Any]:
    env_var = task_wrapper_env_var(task_name or "unknown")
    return {
        "known": False,
        "taskName": str(task_name or "").strip(),
        "executionEnabled": False,
        "currentPortalBehavior": "unknown-task-blocked",
        "enableEnvVar": f"{env_var}=enabled",
        "requiresUserDecision": True,
        "requiresOldRunnerStop": True,
        "legacyRunnerStartedByDefault": False,
        "legacyRoot": str(_legacy_root()),
        "legacyRunner": "",
        "legacyRunnerFiles": [],
        "legacyRunnerCommands": [],
        "legacyRunnerResolution": _legacy_runner_resolution([]),
        "wrapperImplementationBlockers": ["unknown-task"],
        "readyForWrapperImplementation": False,
        "externalWritesNow": dict(EXTERNAL_WRITES_NOW),
        "externalWritesIfEnabled": {
            "scripts": True,
            "businessDb": "unknown",
            "amazonAds": "unknown",
            "feishu": "unknown",
            "nas": "unknown",
        },
        "portalRealExecutionEnabled": False,
        "detail": "Unknown task. Add it to mwkj2_tasks.registry before planning real execution.",
    }


def build_legacy_task_wrapper_plan(
    task_name: str,
    *,
    feature: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    item = find_registry_item(task_name)
    if item is None and feature:
        item = find_registry_item(feature)
    if item is None:
        return _unknown_plan(task_name)

    checklist = cutover_checklist(item["name"])
    env_var = task_wrapper_env_var(item["name"])
    enabled = task_wrapper_execution_enabled(item["name"], env)
    safe_stage = item.get("portal_stage") == "safe-file-generation"
    retired_stage = item.get("portal_stage") == "retired"
    if retired_stage:
        enabled = False
    legacy_runner = item.get("legacy_runner") or ""
    legacy_runner_files = _legacy_runner_files(legacy_runner, env)
    legacy_runner_commands = _legacy_runner_commands(legacy_runner)
    legacy_runner_resolution = _legacy_runner_resolution(legacy_runner_files, legacy_runner_commands)
    requires_old_runner_stop = _requires_old_runner_stop(item, checklist)
    wrapper_implementation_blockers = _wrapper_implementation_blockers(
        item,
        legacy_runner_resolution,
        requires_old_runner_stop=requires_old_runner_stop,
    )
    return {
        "known": True,
        "taskName": item["name"],
        "label": item.get("label") or item["name"],
        "feature": item.get("feature"),
        "source": item.get("source"),
        "portalStage": item.get("portal_stage"),
        "schedule": item.get("schedule"),
        "risks": list(item.get("risks") or []),
        "riskLabels": dict(item.get("risk_labels") or {}),
        "legacyRoot": str(_legacy_root(env)),
        "legacyRunner": legacy_runner,
        "legacyRunnerFiles": legacy_runner_files,
        "legacyRunnerCommands": legacy_runner_commands,
        "legacyRunnerResolution": legacy_runner_resolution,
        "wrapperImplementationBlockers": wrapper_implementation_blockers,
        "readyForWrapperImplementation": (
            not retired_stage and not wrapper_implementation_blockers
        ),
        "retiredFromCutover": retired_stage,
        "retirementDecision": dict(item.get("retirement_decision") or {}),
        "executionEnabled": enabled,
        "currentPortalBehavior": (
            "retired-from-cutover"
            if retired_stage
            else (
                "ready-for-single-task-cutover"
                if enabled
                else ("safe-file-generation-already-migrated" if safe_stage else "http-409-blocked")
            )
        ),
        "enableEnvVar": f"{env_var}=enabled",
        "requiresUserDecision": bool(checklist.get("requires_user_decision")),
        "requiresOldRunnerStop": requires_old_runner_stop,
        "legacyStopInstruction": _legacy_stop_instruction(item),
        "legacyRunnerStartedByDefault": False,
        "phase2Audit": {
            "start": "record_execution_start",
            "finish": "finish_execution",
            "table": "task_executions",
            "cutoverStage": "phase-2-wrapper",
        },
        "cutoverSteps": list(checklist.get("steps") or []),
        "externalWritesNow": dict(EXTERNAL_WRITES_NOW),
        "externalWritesIfEnabled": _external_writes_if_enabled(item),
        "portalRealExecutionEnabled": False,
        "detail": "Plan only. The portal does not start the legacy runner until a single-task cutover is approved.",
    }


def wrapper_implementation_readiness_report(items: Optional[list[Dict[str, Any]]] = None) -> Dict[str, Any]:
    registry_items = list(items if items is not None else list_registry())
    ready_items: list[Dict[str, Any]] = []
    retired_items: list[Dict[str, Any]] = []
    unresolved_items: list[Dict[str, Any]] = []
    blocker_counts: Dict[str, int] = {}

    for item in registry_items:
        plan = build_legacy_task_wrapper_plan(item["name"])
        entry = {
            "name": item["name"],
            "label": item.get("label") or item["name"],
            "source": item.get("source"),
            "portalStage": item.get("portal_stage"),
            "legacyRunner": plan.get("legacyRunner"),
            "legacyRunnerFiles": plan.get("legacyRunnerFiles") or [],
            "legacyRunnerCommands": plan.get("legacyRunnerCommands") or [],
            "legacyRunnerResolution": plan.get("legacyRunnerResolution") or {},
            "wrapperImplementationBlockers": plan.get("wrapperImplementationBlockers") or [],
            "readyForWrapperImplementation": bool(plan.get("readyForWrapperImplementation")),
            "retiredFromCutover": bool(plan.get("retiredFromCutover")),
            "retirementDecision": dict(plan.get("retirementDecision") or {}),
        }
        if entry["retiredFromCutover"]:
            retired_items.append(entry)
        elif entry["readyForWrapperImplementation"]:
            ready_items.append(entry)
        else:
            unresolved_items.append(entry)
            for blocker in entry["wrapperImplementationBlockers"]:
                blocker_counts[blocker] = blocker_counts.get(blocker, 0) + 1

    ready_names = sorted(item["name"] for item in ready_items)
    retired_names = sorted(item["name"] for item in retired_items)
    unresolved_names = sorted(item["name"] for item in unresolved_items)
    return {
        "summary": {
            "total": len(registry_items),
            "ready": len(ready_items),
            "retired": len(retired_items),
            "unresolved": len(unresolved_items),
            "blockers": dict(sorted(blocker_counts.items())),
        },
        "ready": {
            "count": len(ready_items),
            "names": ready_names,
            "items": sorted(ready_items, key=lambda item: item["name"]),
        },
        "unresolved": {
            "count": len(unresolved_items),
            "names": unresolved_names,
            "items": sorted(unresolved_items, key=lambda item: item["name"]),
            "next_action": "Export or confirm the legacy runner action before implementing a portal wrapper for these tasks.",
        },
        "retired": {
            "count": len(retired_items),
            "names": retired_names,
            "items": sorted(retired_items, key=lambda item: item["name"]),
            "next_action": "No portal wrapper is planned for retired tasks; keep them outside portal scheduler cutover scope.",
        },
    }
