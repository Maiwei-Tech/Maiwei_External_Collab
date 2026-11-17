from dataclasses import dataclass
from typing import Optional

from sqlalchemy.orm import Session

from portal.menu_registry import MENU_KEYS, MENU_LABELS, PUBLIC_MENUS
from portal.models import MenuSetting
from warehouse_storage_fees import availability as storage_fees_availability


PUBLIC_MENU_LABELS = dict(PUBLIC_MENUS)

DEFAULT_MENU_SORTS = {
    "my_accounts": 30,
    "todos": 40,
    "digital_work": 42,  
    "supply_chain": 95,
    "procurement_clearance": 96,
    "purchase_negotiation": 97,
    "supplier_catalog": 98,
    "clearance_warehouse": 3,
    "warehouse_fees": 4,
    "online_exam": 45,
    "attendance_bi": 51,
    "tools": 60,
    "suggestions": 65,
    "approval": 70,
    "listing": 80,
    "listing_beta": 81,
    "listing_artwork": 90,
    "warehouse": 100,
    "warehouse_qc": 101,
    
    
    
    "warehouse_exception": 102,
    "warehouse_inbound": 103,      
    "warehouse_admin": 104,        
    "warehouse_bi": 107,
    "shipping_board": 108,
    "warehouse_storage_fees": 105,
    "warehouse_storage_fees_manage": 106,
    "logistics_bi_view": 107,
    "logistics_quote_manage": 107,
    "amz": 110,
    "amz_bi": 111,
    "amz_person": 112,
    "amz_merchandising": 113,
    "amz_ads": 114,  
    "shipping": 115,
    "amz_inventory": 116,
    "amz_product_ops_bi": 117,
    "company_insights": 117,
    "amz_restock_workbench": 117,
    "restock_tracking": 118,
    "store_lifecycle": 118,
    "store_lifecycle_manage": 118,
    "store_lifecycle_finance": 118,
    "store_lifecycle_ads": 118,
    "ops_opening": 118,
    "monthly_returns": 119,
    "listing_weekly": 119,
    "listing_growth": 119,
    "ops_opening_manage": 118,
    "amz_clearance": 120,          
    "amz_scheduler": 124,
    "weekly_forecast": 122,        
    "weekly_forecast_board": 123,  
    "account_admin": 900,
    "hr": 950,
    "admin_center": 990,
}

MENU_CONFIG_KEYS = [
    "my_accounts",
    "todos",
    "digital_work",
    "supply_chain",
    "procurement_clearance",
    "purchase_negotiation",
    "supplier_catalog",
    "clearance_warehouse",
    "warehouse_fees",
    "online_exam",
    "attendance_bi",
    "tools",
    "suggestions",
    "approval",
    "listing",
    "listing_beta",
    "listing_artwork",
    "warehouse",
    
    
    
    
    
    "warehouse_qc",
    "warehouse_exception",     
    "warehouse_inbound",       
    "warehouse_admin",         
    "warehouse_bi",
    "shipping_board",
    "warehouse_storage_fees",
    "warehouse_storage_fees_manage",
    "logistics_bi_view",
    "logistics_quote_manage",
    "amz",
    "amz_bi",
    "amz_person",
    "amz_merchandising",
    "amz_ads",
    "shipping",
    "amz_inventory",
    "amz_product_ops_bi",
    "company_insights",
    "amz_restock_workbench",
    "restock_tracking",
    "store_lifecycle",
    "store_lifecycle_manage",
    "store_lifecycle_finance",
    "store_lifecycle_ads",
    "ops_opening",
    "monthly_returns",
    "listing_weekly",
    "listing_growth",
    "ops_opening_manage",
    "amz_clearance",
    "amz_scheduler",
    "weekly_forecast",
    "weekly_forecast_board",
    "account_admin",
    "hr",
    "admin_center",
]

if not storage_fees_availability.ENABLED:
    MENU_CONFIG_KEYS = [key for key in MENU_CONFIG_KEYS if key not in storage_fees_availability.MENU_KEYS]
    DEFAULT_MENU_SORTS = {key: value for key, value in DEFAULT_MENU_SORTS.items() if key not in storage_fees_availability.MENU_KEYS}

DEFAULT_MENU_LABELS = {
    **PUBLIC_MENU_LABELS,
    **{key: MENU_LABELS[key] for key in MENU_KEYS if key in MENU_CONFIG_KEYS},
}




LEGACY_DEFAULT_MENU_LABELS = {
    "warehouse_fees": {"月度仓库费用"},
    "amz": {"亚马逊运营(全部子页)", "亚马逊运营（全部子页）", "亚马逊运营"},
    "amz_bi": {"亚马逊·经营驾驶舱"},
    "amz_person": {"亚马逊·负责人看板"},
    "amz_merchandising": {"亚马逊·运营看板", "运营看板", "亚马逊·店铺经营复盘"},
    "amz_ads": {"亚马逊·广告概览", "广告概览", "亚马逊·广告诊断"},
    "amz_inventory": {
        "亚马逊·库存总览",
        "库存总览",
        "亚马逊·铺货店铺总览",
        "铺货店铺总览",
        "亚马逊·铺货考核总览",
        "铺货考核总览",
    },
    "amz_product_ops_bi": {"产品经营 BI", "亚马逊·产品经营 BI"},
    "amz_restock_workbench": {"亚马逊·备货", "备货", "亚马逊·产品经营"},
    "amz_clearance": {"亚马逊·清退平台", "清退平台 BI", "清退平台"},
}


@dataclass(frozen=True)
class EffectiveMenuSetting:
    key: str
    label: str
    default_label: str
    display_label: str
    sort: int
    default_sort: int
    acl_managed: bool
    
    icon: str = ""


def _clean_label(value: Optional[str]) -> Optional[str]:
    text = (value or "").strip()
    return text or None


def _clean_icon(value: Optional[str]) -> Optional[str]:
    text = (value or "").strip()
    return text or None


def _clean_sort(value: Optional[int], default: int) -> int:
    if value is None:
        return default
    return max(1, min(int(value), 9999))


def get_effective_menu_settings(db: Session) -> dict[str, EffectiveMenuSetting]:
    rows = {row.menu_key: row for row in db.query(MenuSetting).all()}
    out: dict[str, EffectiveMenuSetting] = {}
    for key in MENU_CONFIG_KEYS:
        default_label = DEFAULT_MENU_LABELS[key]
        default_sort = DEFAULT_MENU_SORTS[key]
        row = rows.get(key)
        custom_label = _clean_label(row.display_label if row else None)
        if custom_label in LEGACY_DEFAULT_MENU_LABELS.get(key, set()):
            custom_label = None
        out[key] = EffectiveMenuSetting(
            key=key,
            label=custom_label or default_label,
            default_label=default_label,
            display_label=custom_label or "",
            sort=_clean_sort(row.sort if row else None, default_sort),
            default_sort=default_sort,
            icon=_clean_icon(row.icon if row else None) or "",
            acl_managed=key in MENU_LABELS,
        )
    return out


def menu_label(settings: dict[str, EffectiveMenuSetting], key: str, fallback: str) -> str:
    item = settings.get(key)
    return item.label if item else fallback


def menu_sort(settings: dict[str, EffectiveMenuSetting], key: str, fallback: int) -> int:
    item = settings.get(key)
    return item.sort if item else fallback


def menu_icon(settings: dict[str, EffectiveMenuSetting], key: str, fallback: str) -> str:
    """管理员配过就用配的,否则用调用方传进来的默认值(路由 meta 里那个)。"""
    item = settings.get(key)
    return (item.icon if item and item.icon else "") or fallback


def upsert_menu_setting(
    db: Session,
    key: str,
    display_label: Optional[str],
    sort: Optional[int],
    icon: Optional[str] = None,
) -> MenuSetting:
    if key not in MENU_CONFIG_KEYS:
        raise ValueError(f"Unknown menu key: {key}")
    row = db.query(MenuSetting).filter(MenuSetting.menu_key == key).first()
    if not row:
        row = MenuSetting(menu_key=key)
        db.add(row)
    row.display_label = _clean_label(display_label)
    row.sort = _clean_sort(sort, DEFAULT_MENU_SORTS[key])
    row.icon = _clean_icon(icon)
    db.commit()
    db.refresh(row)
    return row
