"""Historical SKU ownership scope for active precision-team operators."""
from typing import Sequence

from sqlalchemy import and_
from sqlalchemy.orm import Session

from auth.models import Department, User, user_departments


LEGACY_SKU_PREFIXES_BY_TEAM = {
    "演示人员005": ("1AMZ",),
    "演示人员046": ("2AMZ", "4AMZ"),
    "演示人员015": ("3AMZ",),
}


def legacy_product_prefixes_for_user(user: User, db: Session) -> list[str]:
    if not user or not getattr(user, "is_active", False):
        return []
    departments = db.query(
        Department.name, Department.head_user_ids, user_departments.c.user_id,
    ).outerjoin(user_departments, and_(
        user_departments.c.department_id == Department.id,
        user_departments.c.user_id == user.id,
    )).filter(
        Department.name.in_(LEGACY_SKU_PREFIXES_BY_TEAM),
        Department.parent.has(Department.name == "亚马逊项目部"),
    ).all()
    prefixes = set()
    for name, head_ids, member_id in departments:
        if member_id is not None or (isinstance(head_ids, list) and user.id in head_ids):
            prefixes.update(LEGACY_SKU_PREFIXES_BY_TEAM[name])
    return sorted(prefixes)


def matches_legacy_product_prefix(sku: str, prefixes: Sequence[str]) -> bool:
    
    return str(sku or "").strip().upper().startswith(tuple(prefixes))


def legacy_product_team(sku: str) -> str | None:
    for team, prefixes in LEGACY_SKU_PREFIXES_BY_TEAM.items():
        if matches_legacy_product_prefix(sku, prefixes):
            return team
    return None


def can_use_legacy_product(user: User, db: Session, sku: str) -> bool:
    if not legacy_product_team(sku):
        return False
    return matches_legacy_product_prefix(sku, legacy_product_prefixes_for_user(user, db))
