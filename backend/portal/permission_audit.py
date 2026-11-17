"""Read-only legacy-vs-new permission parity audit.

The module is never imported by application startup. Run it explicitly from the
repository root when a controlled read-only database audit is desired.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy.orm import Session, selectinload


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from auth.models import User  # noqa: E402
from portal.models import MenuDeptAcl, MenuUserAcl  # noqa: E402
from portal.permission_engine import (  # noqa: E402
    AccessDecision,
    AclSnapshot,
    decide_capability,
    decide_node,
    direct_grants,
    project_legacy_amz_grants,
    subject_from_user,
)
from portal.permission_runtime import (  # noqa: E402
    LEGACY_CAPABILITY_RULES,
    validate_capability_coverage,
)
from portal.permission_registry import (  # noqa: E402
    CAPABILITIES,
    PERMISSION_NODES,
    PermissionSurface,
)
from pure_admin_router import pure_get_async_routes  # noqa: E402
from warehouse_storage_fees import availability as storage_fees_availability  # noqa: E402


GateProvider = Callable[[object, str, frozenset[str]], bool]
GrantProjector = Callable[[frozenset[str]], frozenset[str]]
LegacyNavProvider = Callable[[object], frozenset[str]]


def load_uncached_acl_snapshot(db: Session) -> AclSnapshot:
    department_ids_by_key: dict[str, set[int]] = {}
    for row in db.query(MenuDeptAcl).all():
        department_ids_by_key.setdefault(row.menu_key, set()).add(row.department_id)
    user_ids_by_key: dict[str, set[int]] = {}
    for row in db.query(MenuUserAcl).all():
        user_ids_by_key.setdefault(row.menu_key, set()).add(row.user_id)
    return AclSnapshot(
        department_ids_by_key={
            key: frozenset(ids) for key, ids in department_ids_by_key.items()
        },
        user_ids_by_key={
            key: frozenset(ids) for key, ids in user_ids_by_key.items()
        },
    )


def _collect_paths(routes: Iterable[Mapping[str, object]]) -> set[str]:
    paths: set[str] = set()
    for route in routes:
        path = route.get("path")
        if isinstance(path, str):
            paths.add(path)
        children = route.get("children") or []
        paths |= _collect_paths(children)
    return paths


@contextmanager
def _forced_legacy_rendering():
    """审计跑真实路由时必须强制走旧链路。

    /get-async-routes 现在会看 permission.use_new_resolver。开关打开后若不强制,
    审计的「旧规则」一侧也会走新引擎,整个对比退化成自己跟自己比 —— 恰好在切换
    之后、最需要它盯着的时候失灵。守卫见 test_audit_stays_meaningful_*。
    """
    from config import config

    original = config.get("permission")
    config["permission"] = {"use_new_resolver": False}
    try:
        yield
    finally:
        if original is None:
            config.pop("permission", None)
        else:
            config["permission"] = original


def legacy_visible_node_keys(user: object, db: Session) -> frozenset[str]:
    """See the collaboration README for environment and data scope."""
    with _forced_legacy_rendering():
        response = pure_get_async_routes(current_user=user, db=db)
    paths = _collect_paths(response["data"])
    
    hr_group = next((route for route in response["data"] if route.get("path") == "/hr"), None)
    if hr_group and not any(
        child.get("path") != "/attendance-bi/index"
        for child in hr_group.get("children", [])
    ):
        paths.discard("/hr")
    
    
    bi_group = next((route for route in response["data"] if route.get("path") == "/bi"), None)
    if bi_group and not any(child.get("path") == "/portal/dashboards" for child in bi_group.get("children", [])):
        paths.discard("/bi")
    
    warehouse_group = next(
        (route for route in response["data"] if route.get("path") == "/warehouse-admin"), None
    )
    if warehouse_group and not any(
        child.get("path") not in {
            "/warehouse-admin/storage-fees", "/warehouse-admin/temp-labor-wages",
            "/warehouse-bi/index", "/shipping-board/index",
            "/warehouse-fees/warehouse", "/clearance-warehouse/index",
        }
        for child in warehouse_group.get("children", [])
    ):
        paths.discard("/warehouse-admin")
    return frozenset(
        key
        for key, node in PERMISSION_NODES.items()
        if node.route is not None and node.route in paths
    )


def validate_audit_coverage() -> None:
    """漏配一条就直接报错:静默跳过等于把盲区伪装成「零差异」。"""
    
    
    validate_capability_coverage()
    routeless = sorted(
        key
        for key, node in PERMISSION_NODES.items()
        if node.surface == PermissionSurface.NAVIGATION and node.route is None
    )
    if routeless:
        raise ValueError(f"Navigation nodes without a route cannot be audited: {routeless}")


def _difference_row(
    user_id: int,
    resource_key: str,
    legacy_allowed: bool,
    new: AccessDecision,
) -> dict[str, object]:
    return {
        "user_id": user_id,
        "resource_key": resource_key,
        "legacy_allowed": legacy_allowed,
        "new_allowed": new.allowed,
        "new_reason": new.reason_code,
    }


def build_permission_audit(
    users: Iterable[object],
    snapshot: AclSnapshot,
    gate_provider: GateProvider,
    legacy_nav_keys: LegacyNavProvider,
    *,
    grant_projector: GrantProjector = project_legacy_amz_grants,
) -> dict[str, object]:
    validate_audit_coverage()
    user_list = list(users)
    navigation_keys = tuple(
        key
        for key, node in PERMISSION_NODES.items()
        if node.surface == PermissionSurface.NAVIGATION
    )
    capability_keys = tuple(CAPABILITIES)
    added: list[dict[str, object]] = []
    removed: list[dict[str, object]] = []

    for user in user_list:
        subject = subject_from_user(user)
        raw_grants = direct_grants(subject, snapshot)
        projected_grants = grant_projector(raw_grants)
        gate_results: dict[str, bool] = {}
        for gate_key in {
            node.system_gate
            for node in PERMISSION_NODES.values()
            if node.system_gate not in (None, "admin_only")
        }:
            try:
                gate_results[gate_key] = bool(
                    gate_provider(user, gate_key, raw_grants)
                )
            except Exception:
                gate_results[gate_key] = False

        legacy_keys = legacy_nav_keys(user)

        for resource_key in navigation_keys:
            legacy_allowed = resource_key in legacy_keys
            new = decide_node(
                subject,
                resource_key,
                snapshot,
                gate_results=gate_results,
                projected_grants=projected_grants,
            )
            row = _difference_row(subject.user_id, resource_key, legacy_allowed, new)
            if new.allowed and not legacy_allowed:
                added.append(row)
            elif legacy_allowed and not new.allowed:
                removed.append(row)

        for resource_key in capability_keys:
            legacy_allowed = subject.is_admin or LEGACY_CAPABILITY_RULES[
                resource_key
            ](raw_grants)
            new = decide_capability(subject, resource_key, snapshot)
            row = _difference_row(subject.user_id, resource_key, legacy_allowed, new)
            if new.allowed and not legacy_allowed:
                added.append(row)
            elif legacy_allowed and not new.allowed:
                removed.append(row)

    acl_keys = set(snapshot.department_ids_by_key) | set(snapshot.user_ids_by_key)
    orphan_acl_keys = sorted(acl_keys - set(PERMISSION_NODES))
    if not storage_fees_availability.ENABLED:
        orphan_acl_keys = [key for key in orphan_acl_keys if key not in storage_fees_availability.MENU_KEYS]
    system_locked_acl_keys = sorted(
        key
        for key in acl_keys
        if key in PERMISSION_NODES
        and PERMISSION_NODES[key].system_gate == "admin_only"
        and (
            snapshot.department_ids_by_key.get(key, frozenset())
            or snapshot.user_ids_by_key.get(key, frozenset())
        )
    )
    difference_sort_key = lambda item: (item["user_id"], item["resource_key"])
    added.sort(key=difference_sort_key)
    removed.sort(key=difference_sort_key)
    return {
        "summary": {
            "users": len(user_list),
            "resources": len(navigation_keys) + len(capability_keys),
            "added": len(added),
            "removed": len(removed),
        },
        "added": added,
        "removed": removed,
        "orphan_acl_keys": orphan_acl_keys,
        "system_locked_acl_keys": system_locked_acl_keys,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only permission parity audit")
    parser.add_argument("--format", choices=("json",), default="json")
    parser.parse_args(argv)
    db = None
    try:
        from config import config
        import database
        from db_url import build_main_db_url
        from pure_admin_router import _can_view_amz_person

        database.init_db(build_main_db_url(config["database"], charset=False))
        if database.SessionLocal is None:
            raise RuntimeError("Portal database session is not initialized")
        db = database.SessionLocal()
        users = (
            db.query(User)
            .options(selectinload(User.role), selectinload(User.departments))
            .filter(User.is_active.is_(True))
            .order_by(User.id)
            .all()
        )
        snapshot = load_uncached_acl_snapshot(db)

        def gate_provider(user, gate_key: str, raw_grants: frozenset[str]) -> bool:
            if gate_key != "amz_person":
                return False
            return _can_view_amz_person(user, db, set(raw_grants))

        report = build_permission_audit(
            users,
            snapshot,
            gate_provider,
            lambda user: legacy_visible_node_keys(user, db),
        )
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        summary = report["summary"]
        return 1 if summary["added"] or summary["removed"] else 0
    except Exception as exc:
        error = {"error": type(exc).__name__, "read_only": True}
        print(json.dumps(error, sort_keys=True), file=sys.stderr)
        return 2
    finally:
        if db is not None:
            db.close()


if __name__ == "__main__":
    raise SystemExit(main())
