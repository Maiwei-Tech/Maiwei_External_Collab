from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main  # noqa: E402
import pure_admin_router  # noqa: E402
from portal.models import Dashboard, Tool  # noqa: E402


EXPECTED_AMZ_FRAMES = {
    "/amz/inventory": "/mwkj2-app/inventory.html",
    "/amz/ads-overview": "/mwkj2-app/ads-overview.html",
    "/amz/bi": "/mwkj2-app/index.html",
    "/amz/merchandising": "/mwkj2-app/merchandising.html",
    "/amz/person": "/mwkj2-app/person.html",
    
}

EXPECTED_AMZ_NATIVE_COMPONENTS = {
    "/amz/restock-workbench": "ops-terminal/index",
}

EXPECTED_STATIC_PATHS = [
    "/mwkj2-app/inventory.html",
    "/mwkj2-app/ads-overview.html",
    "/mwkj2-app/index.html",
    "/mwkj2-app/duopingtai.html",
    "/mwkj2-app/merchandising.html",
    "/mwkj2-app/person.html",
    "/mwkj2-app/restock-workbench.html",
    "/mwkj2-app/ops-feedback-report.html",
    "/js/auth-helper.js",
    "/js/echarts.min.js",
]

MENU_FORBIDDEN_FRAMES = {
    "/mwkj2-app/login.html",
    "/mwkj2-app/maiwei.html",
    "/mwkj2-app/scheduler.html",
    "/sp/",
}


class FakeQuery:
    def __init__(self, rows: Iterable[Any] = ()):
        self._rows = list(rows)

    def order_by(self, *args, **kwargs):
        return self

    def options(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._rows)


class FakeDb:
    def query(self, model):
        if model in (Dashboard, Tool):
            return FakeQuery()
        return FakeQuery()


@dataclass(frozen=True)
class StaticCheck:
    path: str
    status_code: int
    content_type: str
    cache_control: str
    ok: bool


def _fake_admin_user():
    return SimpleNamespace(
        id=1,
        username="admin",
        full_name="Admin",
        role=SimpleNamespace(code="admin", name="admin"),
        departments=[],
        department_id=None,
    )


def _flatten_routes(routes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for route in routes:
        out.append(route)
        children = route.get("children") or []
        out.extend(_flatten_routes(children))
    return out


def _admin_routes() -> List[Dict[str, Any]]:
    response = pure_admin_router.pure_get_async_routes(
        current_user=_fake_admin_user(),
        db=FakeDb(),
    )
    assert response["success"] is True
    return response["data"]


def _check_menu() -> None:
    flat = _flatten_routes(_admin_routes())
    by_path = {route.get("path"): route for route in flat}
    frame_by_path = {
        route.get("path"): ((route.get("meta") or {}).get("frameSrc") or "").split("?", 1)[0]
        for route in flat
        if (route.get("meta") or {}).get("frameSrc")
    }

    missing = []
    mismatched = []
    for path, expected_frame in EXPECTED_AMZ_FRAMES.items():
        if path not in by_path:
            missing.append(path)
        elif frame_by_path.get(path) != expected_frame:
            mismatched.append((path, frame_by_path.get(path), expected_frame))
    for path, expected_component in EXPECTED_AMZ_NATIVE_COMPONENTS.items():
        route = by_path.get(path)
        if route is None:
            missing.append(path)
        elif route.get("component") != expected_component or (route.get("meta") or {}).get("frameSrc"):
            mismatched.append((path, route.get("component"), expected_component))

    exposed_forbidden = sorted(MENU_FORBIDDEN_FRAMES & set(frame_by_path.values()))
    if missing or mismatched or exposed_forbidden:
        for path in missing:
            print(f"  MENU_MISSING {path}")
        for path, actual, expected in mismatched:
            print(f"  MENU_MISMATCH {path} actual={actual!r} expected={expected!r}")
        for frame in exposed_forbidden:
            print(f"  MENU_FORBIDDEN_FRAME {frame}")
        raise SystemExit("MWKJ2_PORTAL_MENU_FAILED")

    external_redirects_missing_hidden = [
        route.get("path")
        for route in flat
        if (route.get("meta") or {}).get("externalUrl")
        and (route.get("meta") or {}).get("hiddenTag") is not True
    ]
    if external_redirects_missing_hidden:
        for path in external_redirects_missing_hidden:
            print(f"  MENU_EXTERNAL_REDIRECT_TAG_VISIBLE {path}")
        raise SystemExit("MWKJ2_PORTAL_EXTERNAL_REDIRECT_TAG_VISIBLE")

    print(
        "MWKJ2_PORTAL_MENU_OK "
        f"{len(EXPECTED_AMZ_FRAMES) + len(EXPECTED_AMZ_NATIVE_COMPONENTS)}"
    )


def _static_checks(client: TestClient) -> List[StaticCheck]:
    paths = list(EXPECTED_STATIC_PATHS)

    checks: List[StaticCheck] = []
    for path in sorted(set(paths)):
        resp = client.get(path)
        content_type = resp.headers.get("content-type", "")
        cache_control = resp.headers.get("cache-control", "")
        ok = resp.status_code == 200
        if path.endswith(".html"):
            ok = ok and "text/html" in content_type and "no-cache" in cache_control
        if path.endswith(".js"):
            ok = ok and ("javascript" in content_type or "text/plain" in content_type)
        if path.endswith(".css"):
            ok = ok and "text/css" in content_type
        checks.append(
            StaticCheck(
                path=path,
                status_code=resp.status_code,
                content_type=content_type,
                cache_control=cache_control,
                ok=ok,
            )
        )
    return checks


def _check_static() -> None:
    client = TestClient(main.app, raise_server_exceptions=False)
    checks = _static_checks(client)
    failed = [check for check in checks if not check.ok]
    print(f"MWKJ2_PORTAL_STATIC_CHECKS {len(checks)}")
    print(f"MWKJ2_PORTAL_STATIC_FAILED {len(failed)}")
    for check in failed[:30]:
        print(
            "  STATIC_FAIL "
            f"{check.status_code} {check.path} "
            f"content_type={check.content_type!r} cache_control={check.cache_control!r}"
        )
    if failed:
        raise SystemExit("MWKJ2_PORTAL_STATIC_FAILED")
    print("MWKJ2_PORTAL_STATIC_OK")


def run_portal_smoke() -> None:
    _check_menu()
    _check_static()
    print("MWKJ2_PORTAL_SMOKE_OK")


if __name__ == "__main__":
    run_portal_smoke()
