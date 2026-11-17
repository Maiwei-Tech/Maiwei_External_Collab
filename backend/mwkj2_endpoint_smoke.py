from __future__ import annotations

import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional, Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic_core import PydanticUndefined
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main  # noqa: E402
from auth.dependencies import get_current_active_user, require_admin  # noqa: E402
from mwkj2_contract_smoke import (  # noqa: E402
    ContractRef,
    extract_legacy_contracts,
)


PATH_SAMPLE_VALUES = {
    "action_id": "1",
    "item_id": "1",
    "name": "FbaSyncScheduler",
    "shop_name": "SmokeShop",
    "task_id": "1",
}

QUERY_SAMPLE_VALUES = {
    "asin": "B0DEMO94B7",
    "country": "UK",
    "date": "2026-06-01",
    "dimension": "shop",
    "end": "2026-06-07",
    "endDate": "2026-06-07",
    "group": "all",
    "group_type": "ph",
    "item_id": "1",
    "limit": "1",
    "marketplace": "UK",
    "month": "6",
    "page": "1",
    "page_size": "10",
    "person": "all",
    "shop": "all",
    "shop_name": "SmokeShop",
    "start": "2026-06-01",
    "startDate": "2026-06-01",
    "task_name": "FbaSyncScheduler",
    "week_start": "2026-06-01",
    "year": "2026",
}


@dataclass(frozen=True)
class SmokeCase:
    path: str
    route_path: str
    source: str


@dataclass(frozen=True)
class SmokeResult:
    case: SmokeCase
    status_code: int
    ok: bool
    detail: str = ""


def _fake_admin_user():
    return SimpleNamespace(
        id=1,
        username="admin",
        full_name="Admin",
        hashed_password="",
        is_active=True,
        role=SimpleNamespace(code="admin", name="admin"),
    )


def _path_matches_route(path: str, route: APIRoute) -> bool:
    return bool(route.path_regex.match(path))


def _sample_path(path: str, route: APIRoute) -> str:
    sampled = route.path if route.param_convertors else path
    for param, convertor in route.param_convertors.items():
        value = PATH_SAMPLE_VALUES.get(param, "SmokeValue")
        if getattr(convertor, "regex", "") == "[0-9]+":
            value = "1"
        sampled = sampled.replace("{" + param + "}", value)
    sampled = sampled.replace("{param}", "SmokeValue")
    return sampled


def _sample_required_query(path: str, route: APIRoute) -> str:
    parts = urlsplit(path)
    query_items: Dict[str, str] = dict(parse_qsl(parts.query, keep_blank_values=True))
    for param in route.dependant.query_params:
        required = getattr(param, "required", None)
        if required is None:
            required = getattr(param, "default", None) is PydanticUndefined
        if required and param.alias not in query_items:
            query_items[param.alias] = QUERY_SAMPLE_VALUES.get(param.alias, "SmokeValue")
    query = urlencode(query_items)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))


def _candidate_get_routes(path: str) -> List[APIRoute]:
    routes = [
        route
        for route in main.app.routes
        if isinstance(route, APIRoute) and "GET" in route.methods
    ]
    return [route for route in routes if _path_matches_route(path, route)]


def _build_cases(refs: Iterable[ContractRef]) -> tuple[List[SmokeCase], List[ContractRef]]:
    cases_by_path: Dict[str, SmokeCase] = {}
    skipped: List[ContractRef] = []
    for ref in refs:
        routes = _candidate_get_routes(ref.path)
        if not routes:
            skipped.append(ref)
            continue
        route = routes[0]
        path = _sample_path(ref.path, route)
        path = _sample_required_query(path, route)
        cases_by_path.setdefault(
            path,
            SmokeCase(path=path, route_path=route.path, source=ref.source),
        )
    return sorted(cases_by_path.values(), key=lambda case: case.path), skipped


def _is_expected_status(status_code: int, case: SmokeCase) -> bool:
    if status_code in {401, 404, 405, 422}:
        return False
    if status_code >= 500:
        return False
    return True


def _smoke_cases(client: TestClient, cases: Sequence[SmokeCase]) -> List[SmokeResult]:
    results: List[SmokeResult] = []
    for case in cases:
        resp = client.get(case.path)
        body = resp.text[:300].replace("\n", " ")
        results.append(
            SmokeResult(
                case=case,
                status_code=resp.status_code,
                ok=_is_expected_status(resp.status_code, case),
                detail=body,
            )
        )
    return results


def run_endpoint_smoke() -> None:
    refs = extract_legacy_contracts()
    cases, skipped = _build_cases(refs)

    admin = _fake_admin_user()
    main.app.dependency_overrides[get_current_active_user] = lambda: admin
    main.app.dependency_overrides[require_admin] = lambda: admin

    client = TestClient(main.app, raise_server_exceptions=False)
    results = _smoke_cases(client, cases)
    failed = [result for result in results if not result.ok]
    status_counts = Counter(result.status_code for result in results)

    print(f"MWKJ2_ENDPOINT_CASES {len(cases)}")
    print(f"MWKJ2_ENDPOINT_SKIPPED_NON_GET {len(skipped)}")
    print(f"MWKJ2_ENDPOINT_STATUS_COUNTS {dict(sorted(status_counts.items()))}")
    print(f"MWKJ2_ENDPOINT_FAILED {len(failed)}")
    for result in failed[:30]:
        print(
            "  FAIL "
            f"{result.status_code} {result.case.path} "
            f"(route={result.case.route_path}, source={result.case.source}) "
            f"{result.detail}"
        )
    if failed:
        raise SystemExit(f"MWKJ2_ENDPOINT_SMOKE_FAILED: {len(failed)} unexpected responses")
    print("MWKJ2_ENDPOINT_SMOKE_OK")


if __name__ == "__main__":
    run_endpoint_smoke()
