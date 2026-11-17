from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, List, Sequence, Set

from fastapi.testclient import TestClient
from sqlalchemy.orm import joinedload

sys.path.insert(0, str(Path(__file__).resolve().parent))

import main  # noqa: E402
from auth.dependencies import get_current_active_user, require_admin  # noqa: E402
from auth.models import User  # noqa: E402
from auth.utils import is_admin  # noqa: E402
from database import SessionLocal  # noqa: E402
from stores.acl import get_user_visible_store_ids  # noqa: E402
from stores.models import Store, user_store_acl  # noqa: E402


@dataclass(frozen=True)
class ScopeCandidate:
    user: User
    visible_names: Set[str]
    total_active_stores: int


@dataclass(frozen=True)
class ScopeResult:
    path: str
    names: Set[str]
    status_code: int
    detail: str = ""


def _names_from_filter_options(payload: Any) -> Set[str]:
    return {str(name) for name in (payload.get("shops") or []) if name}


def _names_from_plain_list(payload: Any) -> Set[str]:
    return {str(name) for name in (payload or []) if name}


def _names_from_ads_shops(payload: Any) -> Set[str]:
    return {
        str(item["shop_name"])
        for item in (payload.get("shops") or [])
        if isinstance(item, dict) and item.get("shop_name")
    }


CHECKS = [
    ("/api/filter-options", _names_from_filter_options, True),
    ("/api/get-all-shops", _names_from_plain_list, True),
    ("/api/ads-overview/shops?group=all", _names_from_ads_shops, False),
]


def _active_store_names(db, store_ids: Sequence[int]) -> Set[str]:
    if not store_ids:
        return set()
    return {
        row[0]
        for row in db.query(Store.name)
        .filter(Store.id.in_(store_ids), Store.status == "active")
        .all()
        if row[0]
    }


def _candidate_users(db) -> Iterable[ScopeCandidate]:
    total_active = db.query(Store).filter(Store.status == "active").count()
    users = (
        db.query(User)
        .options(joinedload(User.role), joinedload(User.departments))
        .join(user_store_acl, User.id == user_store_acl.c.user_id)
        .filter(User.is_active.is_(True))
        .distinct()
        .limit(200)
        .all()
    )
    for user in users:
        if is_admin(user):
            continue
        visible_ids = get_user_visible_store_ids(user, db)
        visible_names = _active_store_names(db, visible_ids)
        if visible_names and len(visible_names) < total_active:
            yield ScopeCandidate(user=user, visible_names=visible_names, total_active_stores=total_active)


def _run_for_candidate(candidate: ScopeCandidate) -> tuple[List[ScopeResult], List[str]]:
    main.app.dependency_overrides[get_current_active_user] = lambda: candidate.user
    main.app.dependency_overrides[require_admin] = lambda: candidate.user
    client = TestClient(main.app, raise_server_exceptions=False)

    results: List[ScopeResult] = []
    failures: List[str] = []
    required_nonempty_seen = 0

    for path, extractor, requires_nonempty in CHECKS:
        resp = client.get(path)
        if resp.status_code != 200:
            failures.append(f"{path}: status {resp.status_code} {resp.text[:240]}")
            results.append(ScopeResult(path=path, names=set(), status_code=resp.status_code, detail=resp.text[:240]))
            continue
        try:
            payload = resp.json()
        except Exception:
            failures.append(f"{path}: response is not JSON")
            results.append(ScopeResult(path=path, names=set(), status_code=resp.status_code, detail=resp.text[:240]))
            continue
        names = extractor(payload)
        results.append(ScopeResult(path=path, names=names, status_code=resp.status_code))
        leaked = names - candidate.visible_names
        if leaked:
            failures.append(f"{path}: leaked names {sorted(leaked)} outside visible {sorted(candidate.visible_names)}")
        if requires_nonempty and names:
            required_nonempty_seen += 1

    if required_nonempty_seen < 2:
        failures.append("required core shop endpoints did not return enough non-empty scoped names")
    return results, failures


def run_acl_scope_smoke() -> None:
    db = SessionLocal()
    try:
        candidates = list(_candidate_users(db))
    finally:
        db.close()

    attempted = 0
    last_failures: List[str] = []
    last_results: List[ScopeResult] = []
    for candidate in candidates:
        attempted += 1
        results, failures = _run_for_candidate(candidate)
        if not failures:
            print(f"MWKJ2_ACL_SCOPE_USER {candidate.user.id} {candidate.user.username}")
            print(f"MWKJ2_ACL_SCOPE_VISIBLE {len(candidate.visible_names)}/{candidate.total_active_stores} {sorted(candidate.visible_names)}")
            print(f"MWKJ2_ACL_SCOPE_CHECKS {len(results)}")
            for result in results:
                print(f"  SCOPE_OK {result.path} names={sorted(result.names)}")
            print("MWKJ2_ACL_SCOPE_SMOKE_OK")
            return
        last_failures = failures
        last_results = results

    print(f"MWKJ2_ACL_SCOPE_ATTEMPTED {attempted}")
    for result in last_results:
        print(f"  SCOPE_RESULT {result.status_code} {result.path} names={sorted(result.names)}")
    for failure in last_failures[:30]:
        print(f"  SCOPE_FAIL {failure}")
    raise SystemExit("MWKJ2_ACL_SCOPE_SMOKE_FAILED")


if __name__ == "__main__":
    run_acl_scope_smoke()
