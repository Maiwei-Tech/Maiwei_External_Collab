from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main  # noqa: E402
from auth.dependencies import require_admin  # noqa: E402
from mwkj2_tasks.registry import DECISION_RISKS  # noqa: E402


BASE_STEP_FRAGMENTS = (
    "Identify the exact legacy",
    "Run the portal dry-run endpoint",
    "Compare portal dry-run",
    "Disable the legacy real runner",
)

RISK_STEP_FRAGMENTS = {
    "feishu": "legacy sender is stopped",
    "amazon_ads_write": "Amazon Ads calls dry-run",
    "nas_write": "NAS mount/path permissions",
    "business_db_write": "write tables and idempotency",
    "file_generation": "Compare generated files",
}


def _admin_user():
    return SimpleNamespace(
        id=1,
        username="admin",
        full_name="Admin",
        role=SimpleNamespace(code="admin", name="admin"),
        departments=[],
        department_id=None,
    )


def _contains_fragment(steps: list[str], fragment: str) -> bool:
    needle = fragment.lower()
    return any(needle in str(step).lower() for step in steps)


def run_cutover_checklist_smoke() -> None:
    unauth_client = TestClient(main.app, raise_server_exceptions=False)
    unauth = unauth_client.get(
        "/api/mwkj2-tasks/cutover-checklist",
        params={"task_name": "A92BidBoostScheduler"},
    )
    print(f"MWKJ2_CUTOVER_CHECKLIST_UNAUTH_STATUS {unauth.status_code}")
    if unauth.status_code not in {401, 403}:
        raise SystemExit("MWKJ2_CUTOVER_CHECKLIST_UNAUTH_FAILED")

    previous_admin = main.app.dependency_overrides.get(require_admin)
    main.app.dependency_overrides[require_admin] = _admin_user
    try:
        client = TestClient(main.app, raise_server_exceptions=False)
        registry_resp = client.get("/api/mwkj2-tasks/registry")
        unknown_resp = client.get(
            "/api/mwkj2-tasks/cutover-checklist",
            params={"task_name": "__unknown_task__"},
        )
        checklist_responses = {}
        if registry_resp.status_code == 200:
            for item in registry_resp.json()["items"]:
                checklist_responses[item["name"]] = client.get(
                    "/api/mwkj2-tasks/cutover-checklist",
                    params={"task_name": item["name"]},
                )
    finally:
        if previous_admin is None:
            main.app.dependency_overrides.pop(require_admin, None)
        else:
            main.app.dependency_overrides[require_admin] = previous_admin

    print(
        "MWKJ2_CUTOVER_CHECKLIST_STATUS "
        f"{{'registry': {registry_resp.status_code}, 'unknown': {unknown_resp.status_code}, "
        f"'checklists': {len(checklist_responses)}}}"
    )
    if registry_resp.status_code != 200 or unknown_resp.status_code != 200:
        raise SystemExit("MWKJ2_CUTOVER_CHECKLIST_STATUS_FAILED")

    registry = registry_resp.json()["items"]
    errors: list[str] = []
    for item in registry:
        resp = checklist_responses.get(item["name"])
        if resp is None or resp.status_code != 200:
            errors.append(f"{item['name']}: checklist status {getattr(resp, 'status_code', None)}")
            continue
        payload = resp.json()
        steps = payload.get("steps") or []
        risks = set(item.get("risks") or [])
        if payload.get("known") is not True:
            errors.append(f"{item['name']}: checklist is not known")
        if (payload.get("task") or {}).get("name") != item["name"]:
            errors.append(f"{item['name']}: task identity mismatch")
        if set(payload.get("risks") or []) != risks:
            errors.append(f"{item['name']}: risks mismatch")
        if item.get("portal_real_execution_enabled") is not False:
            errors.append(f"{item['name']}: real execution unexpectedly enabled")
        for fragment in BASE_STEP_FRAGMENTS:
            if not _contains_fragment(steps, fragment):
                errors.append(f"{item['name']}: missing base step {fragment!r}")
        for risk in risks:
            fragment = RISK_STEP_FRAGMENTS.get(risk)
            if fragment and not _contains_fragment(steps, fragment):
                errors.append(f"{item['name']}: missing {risk} step")
        expected_decision = bool(DECISION_RISKS & risks)
        if payload.get("requires_user_decision") is not expected_decision:
            errors.append(f"{item['name']}: requires_user_decision mismatch")

    unknown = unknown_resp.json()
    checks = {
        "registry_total": len(registry) >= 30,
        "all_checklists_200": len(checklist_responses) == len(registry),
        "unknown_requires_decision": unknown["known"] is False
        and unknown["requires_user_decision"] is True,
        "sp_console_removed": not any(str(item.get("name", "")).startswith("sp.") for item in registry),
        "all_checklists_complete": not errors,
    }
    for name, ok in checks.items():
        print(f"MWKJ2_CUTOVER_CHECKLIST_CHECK {name} {str(ok).lower()}")
    for error in errors[:20]:
        print(f"  CHECKLIST_FAIL {error}")
    if not all(checks.values()):
        raise SystemExit("MWKJ2_CUTOVER_CHECKLIST_SMOKE_FAILED")
    print("MWKJ2_CUTOVER_CHECKLIST_SMOKE_OK")


if __name__ == "__main__":
    run_cutover_checklist_smoke()
