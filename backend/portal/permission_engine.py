"""Pure permission decisions for shadow evaluation and parity auditing."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Mapping

from auth.utils import is_admin
from portal.permission_registry import (
    CAPABILITIES,
    PERMISSION_NODES,
    PermissionSurface,
    VisibilityMode,
)


def _build_navigation_children() -> dict[str, tuple[str, ...]]:
    """See the collaboration README for environment and data scope."""
    children: dict[str, list[str]] = {}
    for key, node in PERMISSION_NODES.items():
        if (
            node.parent_key
            and node.surface == PermissionSurface.NAVIGATION
            and node.renders_under_parent
        ):
            children.setdefault(node.parent_key, []).append(key)
    return {parent: tuple(keys) for parent, keys in children.items()}


NAVIGATION_CHILDREN = _build_navigation_children()


class LazyGateResults(Mapping):
    """按需求值的系统条件表。

    条件本身可能很贵(amz_person 要查部门负责人 + 跨库查 amz_shop_list),
    而绝大多数用户根本走不到那个分支。`in` 只看条件有没有注册、不触发求值;
    真正取值时才调,并缓存到本次请求结束。
    """

    def __init__(self, providers: Mapping[str, Callable[[], bool]]):
        self._providers = providers
        self._cache: dict[str, bool] = {}

    def __getitem__(self, key: str) -> bool:
        if key not in self._cache:
            self._cache[key] = bool(self._providers[key]())
        return self._cache[key]

    def __contains__(self, key: object) -> bool:
        return key in self._providers

    def __iter__(self) -> Iterator[str]:
        return iter(self._providers)

    def __len__(self) -> int:
        return len(self._providers)


@dataclass(frozen=True)
class PermissionSubject:
    user_id: int
    department_ids: frozenset[int]
    is_admin: bool
    is_active: bool = True


@dataclass(frozen=True)
class AclSnapshot:
    department_ids_by_key: Mapping[str, frozenset[int]]
    user_ids_by_key: Mapping[str, frozenset[int]]


@dataclass(frozen=True)
class AccessDecision:
    allowed: bool
    reason_code: str
    resource_key: str
    via: str | None = None


def subject_from_user(user) -> PermissionSubject:
    department_ids = frozenset(
        department.id for department in (getattr(user, "departments", None) or [])
    )
    legacy_department_id = getattr(user, "department_id", None)
    if not department_ids and legacy_department_id is not None:
        department_ids = frozenset({legacy_department_id})
    return PermissionSubject(
        user_id=user.id,
        department_ids=department_ids,
        is_admin=is_admin(user),
        is_active=bool(getattr(user, "is_active", True)),
    )


def direct_grants(
    subject: PermissionSubject,
    snapshot: AclSnapshot,
) -> frozenset[str]:
    keys = set(snapshot.department_ids_by_key) | set(snapshot.user_ids_by_key)
    granted: set[str] = set()
    for key in keys:
        if subject.user_id in snapshot.user_ids_by_key.get(key, frozenset()):
            granted.add(key)
            continue
        allowed_departments = snapshot.department_ids_by_key.get(key, frozenset())
        if subject.department_ids & allowed_departments:
            granted.add(key)
    return frozenset(granted)


def _grant_via(
    subject: PermissionSubject,
    snapshot: AclSnapshot,
    key: str,
) -> str | None:
    if subject.user_id in snapshot.user_ids_by_key.get(key, frozenset()):
        return "user_acl"
    if subject.department_ids & snapshot.department_ids_by_key.get(key, frozenset()):
        return "dept_acl"
    return None




_LEGACY_AMZ_PARENT_INCLUDED_CHILDREN = frozenset(
    key
    for key, node in PERMISSION_NODES.items()
    if node.parent_key == "amz" and node.covered_by_parent_grant
)


def project_legacy_amz_grants(raw_grants: frozenset[str]) -> frozenset[str]:
    """Project current AMZ OR semantics into the future parent-and-child model."""
    projected = set(raw_grants)
    amz_child_keys = {
        node.key for node in PERMISSION_NODES.values() if node.parent_key == "amz"
    }
    if raw_grants & amz_child_keys:
        projected.add("amz")
    if "amz" in raw_grants:
        projected.update(_LEGACY_AMZ_PARENT_INCLUDED_CHILDREN)
    return frozenset(projected)


def _denied(reason_code: str, resource_key: str, via: str | None = None) -> AccessDecision:
    return AccessDecision(False, reason_code, resource_key, via)


def _allowed(reason_code: str, resource_key: str, via: str | None = None) -> AccessDecision:
    return AccessDecision(True, reason_code, resource_key, via)


def _check_non_admin_gate(
    resource_key: str,
    system_gate: str | None,
    gate_results: Mapping[str, bool],
) -> AccessDecision | None:
    if system_gate is None:
        return None
    if system_gate == "admin_only":
        return _denied("system_gate_denied", resource_key, system_gate)
    if system_gate not in gate_results:
        return _denied("system_gate_missing", resource_key, system_gate)
    if not gate_results[system_gate]:
        return _denied("system_gate_denied", resource_key, system_gate)
    return None


def decide_node(
    subject: PermissionSubject,
    node_key: str,
    snapshot: AclSnapshot,
    gate_results: Mapping[str, bool] | None = None,
    projected_grants: frozenset[str] | None = None,
) -> AccessDecision:
    if not subject.is_active:
        return _denied("inactive_user", node_key)
    node = PERMISSION_NODES.get(node_key)
    if node is None:
        return _denied("unknown_resource", node_key)
    if subject.is_admin:
        return _allowed("admin", node_key, "admin")
    if node.visibility_mode == VisibilityMode.PUBLIC:
        return _allowed("public", node_key, "public")

    gate_results = gate_results or {}
    if node.system_gate == "admin_only":
        return _denied("system_gate_denied", node_key, "admin_only")

    grants = projected_grants
    if grants is None:
        grants = direct_grants(subject, snapshot)

    if node.visibility_mode == VisibilityMode.MODULE:
        grant_key = node_key
        
        if node_key == "warehouse_storage_fees" and "warehouse_storage_fees_manage" in grants:
            grant_key = "warehouse_storage_fees_manage"
        
        if node_key == "logistics_bi_view" and "logistics_quote_manage" in grants:
            grant_key = "logistics_quote_manage"
        if grant_key not in grants:
            return _denied("direct_grant_missing", node_key)
        base_decision = _allowed(
            "direct_grant",
            node_key,
            _grant_via(subject, snapshot, grant_key) or "projected_grant",
        )
    elif node.visibility_mode == VisibilityMode.INHERIT:
        if node.parent_key not in grants:
            return _denied("parent_missing", node_key)
        base_decision = _allowed("parent_granted", node_key, node.parent_key)
    else:
        if node.parent_key not in grants:
            return _denied("parent_missing", node_key)
        if node_key not in grants:
            return _denied("child_missing", node_key)
        base_decision = _allowed("parent_and_child_granted", node_key)

    gate_denial = _check_non_admin_gate(
        node_key,
        node.system_gate,
        gate_results,
    )
    decision = gate_denial or base_decision
    if not decision.allowed:
        return decision
    return _apply_group_rule(subject, node_key, snapshot, gate_results, grants, decision)


def _apply_group_rule(
    subject: PermissionSubject,
    node_key: str,
    snapshot: AclSnapshot,
    gate_results: Mapping[str, bool],
    grants: frozenset[str],
    decision: AccessDecision,
) -> AccessDecision:
    """有子页的分组节点:一个子页都看不到就不渲染这个组。

    旧代码把这条规则写在动态路由里(`if amz_children:`),不搬进来的话,直接问
    引擎「能不能看亚马逊运营」会得到 True,切换当天就会出现一个空菜单组。
    """
    children = NAVIGATION_CHILDREN.get(node_key)
    if not children:
        return decision
    for child_key in children:
        if decide_node(subject, child_key, snapshot, gate_results, grants).allowed:
            return _allowed("group_has_visible_child", node_key, child_key)
    return _denied("group_no_visible_child", node_key)


def resolve_visible_nodes(
    subject: PermissionSubject,
    snapshot: AclSnapshot,
    gate_results: Mapping[str, bool] | None = None,
    projected_grants: frozenset[str] | None = None,
) -> frozenset[str]:
    """该用户实际可见的导航节点 key 集合(capability-only 的 key 不在内)。"""
    return frozenset(
        key
        for key, node in PERMISSION_NODES.items()
        if node.surface == PermissionSurface.NAVIGATION
        and decide_node(subject, key, snapshot, gate_results, projected_grants).allowed
    )


def decide_capability(
    subject: PermissionSubject,
    capability_key: str,
    snapshot: AclSnapshot,
    gate_results: Mapping[str, bool] | None = None,
    projected_grants: frozenset[str] | None = None,
) -> AccessDecision:
    if not subject.is_active:
        return _denied("inactive_user", capability_key)
    capability = CAPABILITIES.get(capability_key)
    if capability is None:
        return _denied("unknown_resource", capability_key)
    if subject.is_admin:
        return _allowed("admin", capability_key, "admin")

    grants = projected_grants
    if grants is None:
        grants = direct_grants(subject, snapshot)
    matched_key = next(
        (key for key in capability.any_menu_keys if key in grants),
        None,
    )
    if matched_key is None:
        return _denied("capability_missing", capability_key)

    gate_denial = _check_non_admin_gate(
        capability_key,
        capability.system_gate,
        gate_results or {},
    )
    if gate_denial is not None:
        return gate_denial
    return _allowed("capability_granted", capability_key, matched_key)

