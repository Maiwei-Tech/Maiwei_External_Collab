"""把用户 + 菜单授权翻译成权限引擎的输入,并管切换开关。

第 3 批(菜单渲染切换)用它。第 4 批切 API 门禁时复用同一个入口,避免动态路由
和 API 各自算一套可见性 —— 那正是这次重构要消灭的东西。
"""
from __future__ import annotations

from collections.abc import Callable, Iterable

from auth.utils import is_admin
from portal.permission_engine import (
    AclSnapshot,
    LazyGateResults,
    decide_capability,
    project_legacy_amz_grants,
    resolve_visible_nodes,
    subject_from_user,
)
from portal.permission_registry import CAPABILITIES, PERMISSION_NODES





_NO_SNAPSHOT = AclSnapshot(department_ids_by_key={}, user_ids_by_key={})


REQUIRED_GATES = frozenset(
    node.system_gate
    for node in PERMISSION_NODES.values()
    if node.system_gate not in (None, "admin_only")
)


def new_resolver_enabled() -> bool:
    """config.yaml 的 permission.use_new_resolver,默认关。

    关 = 完全走旧链路,合入本身不改变任何人的菜单;开 = 动态路由改由统一引擎判定。
    出问题就把它关回去,不涉及任何数据改动。
    """
    from config import config

    return bool((config.get("permission") or {}).get("use_new_resolver", False))


def resolve_visible_menu_keys(
    user,
    granted_menus: Iterable[str],
    gate_providers: dict[str, Callable[[], bool]],
) -> frozenset[str]:
    """返回该用户实际可见的菜单 key(已含父子、系统条件、分组规则)。

    gate_providers 传零参可调用:业务条件里有跨库查询,只有真的判到那个节点时
    才该付这个代价。
    """
    missing = sorted(REQUIRED_GATES - set(gate_providers))
    if missing:
        raise ValueError(f"缺少系统条件适配器: {missing}")
    grants = project_legacy_amz_grants(frozenset(granted_menus))
    return resolve_visible_nodes(
        subject_from_user(user),
        _NO_SNAPSHOT,
        LazyGateResults(gate_providers),
        grants,
    )


def _legacy_amz_api_allowed(visible_menus: frozenset[str]) -> bool:
    """require_amz_access 切换前的原样判定(不含 admin 短路)。"""
    return "amz" in visible_menus or any(k.startswith("amz_") for k in visible_menus)





LEGACY_CAPABILITY_RULES: dict[str, Callable[[frozenset[str]], bool]] = {
    
    "amz.shared_legacy_api": _legacy_amz_api_allowed,
    
    "amz.scheduler_api": lambda grants: "amz_scheduler" in grants,
    
    "op_log.full_view": lambda grants: "op_log" in grants,
}


def validate_capability_coverage() -> None:
    """漏配一条就报错:静默跳过等于让那条能力在切换时无人对照。"""
    missing = sorted(set(CAPABILITIES) - set(LEGACY_CAPABILITY_RULES))
    if missing:
        raise ValueError(f"Capabilities without a legacy rule: {missing}")
    unknown = sorted(set(LEGACY_CAPABILITY_RULES) - set(CAPABILITIES))
    if unknown:
        raise ValueError(f"Legacy rules for unknown capabilities: {unknown}")


def capability_allowed(user, capability_key: str, granted_menus: Iterable[str]) -> bool:
    """API 能力判定。开关关 = 原样旧规则;开关开 = 统一引擎。

    两者当前完全等价,由 test_permission_capability_cutover_contract.py 守住。
    """
    grants = frozenset(granted_menus)
    if not new_resolver_enabled():
        return is_admin(user) or LEGACY_CAPABILITY_RULES[capability_key](grants)
    return decide_capability(
        subject_from_user(user),
        capability_key,
        _NO_SNAPSHOT,
        projected_grants=grants,
    ).allowed
