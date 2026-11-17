"""Declarative permission metadata used by the shadow permission resolver.

This module is descriptive in phase 1. Existing route and API dependencies remain
authoritative until the parity audit and later cutover are complete.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from portal.menu_registry import MENU_KEYS, MENU_LABELS
from portal.menu_settings import MENU_CONFIG_KEYS, PUBLIC_MENU_LABELS
from warehouse_storage_fees import availability as storage_fees_availability


class VisibilityMode(str, Enum):
    PUBLIC = "public"
    MODULE = "module"
    INHERIT = "inherit"
    RESTRICTED = "restricted"


class PermissionSurface(str, Enum):
    NAVIGATION = "navigation"
    CAPABILITY = "capability"


@dataclass(frozen=True)
class PermissionNode:
    key: str
    label: str
    parent_key: str | None
    visibility_mode: VisibilityMode
    surface: PermissionSurface = PermissionSurface.NAVIGATION
    route: str | None = None
    grantable: bool = True
    system_gate: str | None = None
    notes: str = ""
    
    
    
    covered_by_parent_grant: bool = False
    
    
    
    
    
    
    renders_under_parent: bool = True


@dataclass(frozen=True)
class CapabilityDefinition:
    key: str
    any_menu_keys: tuple[str, ...]
    system_gate: str | None = None
    notes: str = ""


def _label(key: str) -> str:
    return PUBLIC_MENU_LABELS.get(key) or MENU_LABELS[key]


_PERMISSION_NODE_LIST = (
    PermissionNode("my_accounts", _label("my_accounts"), None, VisibilityMode.PUBLIC, route="/my-accounts", grantable=False),
    PermissionNode("todos", _label("todos"), None, VisibilityMode.MODULE, route="/todo"),
    PermissionNode("digital_work", _label("digital_work"), None, VisibilityMode.MODULE, route="/digital-work"),
    PermissionNode("supply_chain", _label("supply_chain"), None, VisibilityMode.MODULE, route="/supply-chain/index"),
    PermissionNode("purchase_negotiation", _label("purchase_negotiation"), None, VisibilityMode.MODULE, route="/purchase-negotiation/index", notes="四仓采购议价清单、供应商与价格、单据明细及下载；独立授权后可读取四仓全部采购数据。"),
    PermissionNode("supplier_catalog", _label("supplier_catalog"), None, VisibilityMode.MODULE, route="/supplier-catalog/index", notes="全仓供应商主档、产品分类、历史采购及报价数据库；独立授权，包含完整数据库下载。"),
    PermissionNode("clearance_warehouse", _label("clearance_warehouse"), None, VisibilityMode.MODULE, route="/clearance-warehouse/index", notes="供应链管理下的独立授权台账；可查看五仓已批准延长明细并按仓库筛选，不授予采购操作权限。"),
    PermissionNode("warehouse_fees", _label("warehouse_fees"), None, VisibilityMode.PUBLIC, route="/warehouse-fees/index", grantable=False, notes="登录可见入口；组员只看本人、组长看负责组内、管理员看全部；只有严格管理员可导入、核对确认及查看草稿。"),
    PermissionNode("procurement_clearance", _label("procurement_clearance"), None, VisibilityMode.MODULE, route="/procurement-clearance/index", notes="五仓库存处理；采购本人批次，运营按分配明细，管理员及柳思芬可全范围只读。"),
    PermissionNode("monthly_returns", _label("monthly_returns"), None, VisibilityMode.MODULE, route="/amz-returns/index", notes="部门组长自动获得只读入口，查看所负责组成员（含本人）绑定的店铺；其他用户按菜单和店铺 ACL。建单、配置、继续、发送仅管理员。独立 key 避免旧 amz_ 通配授权。"),
    PermissionNode("listing_weekly", _label("listing_weekly"), None, VisibilityMode.MODULE, route="/listing-weekly/index", notes="与月度退货分析一致：部门组长自动获得只读入口，查看所负责组成员（含本人）绑定的店铺；其他用户按菜单和店铺ACL。任务配置、指定收件人试跑及发送仅管理员。独立key，不继承amz通配授权。"),
    PermissionNode("listing_growth", _label("listing_growth"), None, VisibilityMode.MODULE, route="/listing-growth/index", notes="与月度退货分析、周度Listing监控一致：部门组长自动获得只读入口，查看所负责组成员（含本人）绑定的店铺；其他用户按菜单和店铺ACL。只读查看销量增长、本站排名及发送回执。独立key，不继承amz通配授权。"),
    PermissionNode("store_lifecycle", _label("store_lifecycle"), None, VisibilityMode.MODULE, route="/store-lifecycle/index", notes="全店档案、费用及经营周期；独立菜单和含归档店的原店铺授权，管理/财务/广告职责另行配置，不继承amz通配授权。"),
    *(PermissionNode(key, _label(key), None, VisibilityMode.MODULE, surface=PermissionSurface.CAPABILITY,
                     route=None, notes="按部门或员工显式授权，仅作用于已有店铺范围。")
      for key in ("store_lifecycle_manage", "store_lifecycle_finance", "store_lifecycle_ads")),
    PermissionNode("ops_opening", _label("ops_opening"), None, VisibilityMode.MODULE, route="/ops-opening/index", notes="运营只看本人计划，组长不自动扩展范围；团队视图仅管理员/发布人。不继承店铺或 amz 超级授权。"),
    PermissionNode("ops_opening_manage", _label("ops_opening_manage"), None, VisibilityMode.MODULE, surface=PermissionSurface.CAPABILITY, route=None, notes="可在授权人员范围内维护并发布周计划；不自动扩大人员可见范围。"),
    PermissionNode("online_exam", _label("online_exam"), None, VisibilityMode.MODULE, route="/online-exam"),
    PermissionNode("attendance_bi", _label("attendance_bi"), None, VisibilityMode.PUBLIC, route="/attendance-bi/index", grantable=False, notes="登录全员入口；只看本人、所负责部门及子部门或专门授权的全员范围。管理员身份不扩大考勤范围。"),
    PermissionNode("tools", _label("tools"), None, VisibilityMode.MODULE, route="/tools"),
    PermissionNode("suggestions", _label("suggestions"), None, VisibilityMode.PUBLIC, route="/suggestions", grantable=False),
    PermissionNode("approval", _label("approval"), None, VisibilityMode.MODULE, route="/approval"),
    PermissionNode("listing", _label("listing"), None, VisibilityMode.MODULE, route="/listing-launcher"),
    PermissionNode("listing_beta", _label("listing_beta"), None, VisibilityMode.MODULE, route="/listing-beta/index", notes="独立B内测入口；API仍要求原listing菜单与商品/店铺权限，不授予A权限。"),
    PermissionNode("listing_artwork", _label("listing_artwork"), None, VisibilityMode.MODULE, route="/artwork-launcher"),
    PermissionNode("warehouse", _label("warehouse"), None, VisibilityMode.MODULE, route="/purchase-warehouse"),
    
    PermissionNode("warehouse_exception", _label("warehouse_exception"), None, VisibilityMode.MODULE, route="/warehouse-exception"),
    
    
    
    PermissionNode("warehouse_qc", _label("warehouse_qc"), None, VisibilityMode.MODULE, route="/warehouse-qc"),
    
    
    PermissionNode("warehouse_inbound", _label("warehouse_inbound"), None, VisibilityMode.MODULE, route="/warehouse-inbound"),
    
    
    PermissionNode("warehouse_admin", _label("warehouse_admin"), None, VisibilityMode.MODULE, route="/warehouse-admin"),
    PermissionNode("warehouse_bi", _label("warehouse_bi"), None, VisibilityMode.MODULE, route="/warehouse-bi/index", notes="独立授权，入口位于云仓管理；不授予其他云仓管理页面。"),
    PermissionNode("shipping_board", _label("shipping_board"), None, VisibilityMode.MODULE, route="/shipping-board/index", notes="独立授权，入口位于云仓管理；数据仍按发起人范围收窄。"),
    *((
        PermissionNode("warehouse_storage_fees", _label("warehouse_storage_fees"), None, VisibilityMode.MODULE, route="/warehouse-admin/storage-fees"),
        PermissionNode("warehouse_storage_fees_manage", _label("warehouse_storage_fees_manage"), None, VisibilityMode.MODULE, surface=PermissionSurface.CAPABILITY, route=None, notes="查看全员超期费用、配置收费仓库与核验批次；不授予其他云仓管理页面。"),
    ) if storage_fees_availability.ENABLED else ()),
    PermissionNode(
        "amz",
        _label("amz"),
        None,
        VisibilityMode.MODULE,
        route="/amz",
        notes="历史超级授权：同时覆盖 BI看板与运营工作台中的部分亚马逊页面，不包含上新与 Listing。",
    ),
    PermissionNode("amz_bi", _label("amz_bi"), "amz", VisibilityMode.RESTRICTED, route="/amz/bi", grantable=False, system_gate="admin_only", notes="系统仅管理员可见；旧 ACL 行不会激活。"),
    PermissionNode("amz_person", _label("amz_person"), "amz", VisibilityMode.RESTRICTED, route="/amz/person", system_gate="amz_person", notes="还需满足负责人、部门负责人或店铺范围条件。", covered_by_parent_grant=True),
    
    
    
    PermissionNode("amz_merchandising", _label("amz_merchandising"), "amz", VisibilityMode.RESTRICTED, route="/amz/merchandising", covered_by_parent_grant=True, renders_under_parent=False),
    PermissionNode("amz_ads", _label("amz_ads"), "amz", VisibilityMode.RESTRICTED, surface=PermissionSurface.CAPABILITY, route=None, covered_by_parent_grant=True, renders_under_parent=False, notes="独立广告诊断看板已下线，仅保留历史广告 API 授权。"),
    
    
    
    PermissionNode("shipping", _label("shipping"), "amz", VisibilityMode.RESTRICTED, route="/amz/shipping", notes="保持现状：不被旧 amz 超级授权自动包含。菜单已挪到审批中心。", renders_under_parent=False),
    PermissionNode("weekly_forecast", _label("weekly_forecast"), "amz", VisibilityMode.RESTRICTED, route="/amz/weekly-forecast", notes="保持现状：必须显式授权。菜单已挪到采购。", renders_under_parent=False),
    PermissionNode("weekly_forecast_board", _label("weekly_forecast_board"), "amz", VisibilityMode.RESTRICTED, route="/amz/weekly-forecast-board", notes="含全公司采购金额，保持独立显式授权。菜单已挪到采购。", renders_under_parent=False),
    
    PermissionNode("amz_inventory", _label("amz_inventory"), "amz", VisibilityMode.RESTRICTED, route="/amz/inventory", covered_by_parent_grant=True),
    PermissionNode("amz_product_ops_bi", _label("amz_product_ops_bi"), "amz", VisibilityMode.RESTRICTED, route="/amz/product-ops-bi", covered_by_parent_grant=True),
    PermissionNode("company_insights", _label("company_insights"), "amz", VisibilityMode.RESTRICTED, route="/amz/company-insights", notes="独立菜单授权；数据另受店铺范围约束，不继承旧amz超级授权。"),
    
    
    PermissionNode("amz_restock_workbench", _label("amz_restock_workbench"), "amz", VisibilityMode.RESTRICTED, route="/amz/restock-workbench", covered_by_parent_grant=True, renders_under_parent=False),
    PermissionNode("restock_tracking", _label("restock_tracking"), None, VisibilityMode.MODULE, route="/restock-tracking/index", notes="独立授权；数据另受试点店铺与运营范围限制。"),
    
    
    PermissionNode("amz_clearance", _label("amz_clearance"), "amz", VisibilityMode.RESTRICTED, route="/amz/clearance", covered_by_parent_grant=True),
    PermissionNode("amz_scheduler", _label("amz_scheduler"), "amz", VisibilityMode.RESTRICTED, surface=PermissionSurface.CAPABILITY, route=None, notes="仅控制旧定时任务 API，无普通菜单入口。"),
    PermissionNode("account_admin", _label("account_admin"), None, VisibilityMode.MODULE, route="/admin/employee-accounts"),
    PermissionNode("hr", _label("hr"), None, VisibilityMode.MODULE, route="/hr"),
    PermissionNode("admin_center", _label("admin_center"), None, VisibilityMode.MODULE, route="/admin"),
    PermissionNode("op_log", _label("op_log"), None, VisibilityMode.MODULE, surface=PermissionSurface.CAPABILITY, route=None, notes="入口跟随管理菜单；本 key 只扩展为全量日志视图。"),
    
    
    
    
    
    
    
    
    PermissionNode("product_lifecycle", _label("product_lifecycle"), None, VisibilityMode.MODULE, surface=PermissionSurface.CAPABILITY, route=None, notes="入口位于云仓管理；本 key 只管 /api/product-lifecycle/* 门禁。"),
    PermissionNode("logistics_bi_view", _label("logistics_bi_view"), None, VisibilityMode.MODULE, route="/logistics-bi", notes="物流 BI、轨迹和周报价只读；不包含改价、导入、渠道维护或生命周期操作。"),
    PermissionNode("logistics_quote_manage", _label("logistics_quote_manage"), None, VisibilityMode.MODULE, surface=PermissionSurface.CAPABILITY, route=None, notes="物流原表上传、AI识别、草稿核对和报价维护；不授予生命周期或仓库管理权限。"),
)


def _build_node_map(nodes: tuple[PermissionNode, ...]) -> dict[str, PermissionNode]:
    result: dict[str, PermissionNode] = {}
    for node in nodes:
        if node.key in result:
            raise ValueError(f"Duplicate permission node key: {node.key}")
        result[node.key] = node
    return result


PERMISSION_NODES = _build_node_map(_PERMISSION_NODE_LIST)






RENDER_GROUP_OVERRIDES = {
    "warehouse_bi": "云仓管理",
    "shipping_board": "云仓管理",
    "attendance_bi": "人事管理",
    "amz_merchandising": "运营工作台",
    "amz_ads": "运营工作台",
    "amz_restock_workbench": "运营工作台",
    "restock_tracking": "运营工作台",
    "store_lifecycle": "运营工作台",
    "store_lifecycle_manage": "运营工作台",
    "store_lifecycle_finance": "运营工作台",
    "store_lifecycle_ads": "运营工作台",
    "ops_opening": "运营工作台",
    "monthly_returns": "运营工作台",
    "listing_weekly": "运营工作台",
    "listing_growth": "运营工作台",
    "shipping": "审批中心",
    "weekly_forecast": "采购",
    "weekly_forecast_board": "采购",
}

_AMZ_LEGACY_API_KEYS = (
    "amz",
    "amz_bi",
    "amz_person",
    "amz_merchandising",
    "amz_ads",
    "amz_inventory",
    "amz_product_ops_bi",
    "amz_restock_workbench",
    "amz_clearance",
    "amz_scheduler",
)

CAPABILITIES = {
    "amz.shared_legacy_api": CapabilityDefinition(
        key="amz.shared_legacy_api",
        any_menu_keys=_AMZ_LEGACY_API_KEYS,
        notes="精确复现现有 require_amz_access 的 amz/amz_* 放行范围。",
    ),
    "amz.scheduler_api": CapabilityDefinition(
        key="amz.scheduler_api",
        any_menu_keys=("amz_scheduler",),
    ),
    "op_log.full_view": CapabilityDefinition(
        key="op_log.full_view",
        any_menu_keys=("op_log",),
        notes="允许查看全员操作日志；未授权用户仍只能查看本人。",
    ),
}


def validate_permission_registry() -> None:
    expected_keys = set(MENU_KEYS) | set(MENU_CONFIG_KEYS)
    actual_keys = set(PERMISSION_NODES)
    if actual_keys != expected_keys:
        missing = sorted(expected_keys - actual_keys)
        extra = sorted(actual_keys - expected_keys)
        raise ValueError(
            f"Permission registry coverage mismatch: missing={missing}, extra={extra}"
        )

    for key, node in PERMISSION_NODES.items():
        if node.key != key:
            raise ValueError(f"Permission node key mismatch: {key} != {node.key}")
        if node.parent_key is not None and node.parent_key not in PERMISSION_NODES:
            raise ValueError(f"Unknown parent {node.parent_key!r} for {key!r}")
        if node.visibility_mode == VisibilityMode.INHERIT and node.parent_key is None:
            raise ValueError(f"Inherited node {key!r} requires a parent")
        if node.visibility_mode == VisibilityMode.RESTRICTED and node.parent_key is None:
            raise ValueError(f"Restricted node {key!r} requires a parent")
        if node.system_gate == "admin_only" and node.grantable:
            raise ValueError(f"Admin-only node {key!r} cannot be grantable")
        if node.covered_by_parent_grant and node.parent_key is None:
            raise ValueError(f"Parent-covered node {key!r} requires a parent")
        if node.covered_by_parent_grant and node.system_gate == "admin_only":
            raise ValueError(f"Admin-only node {key!r} cannot be parent-covered")
        if node.surface == PermissionSurface.CAPABILITY and node.route is not None:
            raise ValueError(f"Capability-only node {key!r} cannot have a route")

    for start_key in PERMISSION_NODES:
        seen: set[str] = set()
        current_key: str | None = start_key
        while current_key is not None:
            if current_key in seen:
                raise ValueError(f"Permission parent cycle includes {current_key!r}")
            seen.add(current_key)
            current_key = PERMISSION_NODES[current_key].parent_key

    for key, capability in CAPABILITIES.items():
        if capability.key != key:
            raise ValueError(f"Capability key mismatch: {key} != {capability.key}")
        if not capability.any_menu_keys:
            raise ValueError(f"Capability {key!r} has no menu keys")
        for menu_key in capability.any_menu_keys:
            if "*" in menu_key:
                raise ValueError(f"Capability {key!r} uses wildcard key {menu_key!r}")
            if menu_key not in PERMISSION_NODES:
                raise ValueError(f"Capability {key!r} references unknown key {menu_key!r}")


validate_permission_registry()
