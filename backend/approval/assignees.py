"""Approval assignee resolution."""
from __future__ import annotations

from typing import Any, Iterable


def _to_int(value: Any) -> int | None:
    if isinstance(value, dict):
        value = value.get("id") or value.get("user_id")
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _unique_ints(values: Iterable[Any]) -> list[int]:
    seen: set[int] = set()
    result: list[int] = []
    for value in values:
        uid = _to_int(value)
        if uid is not None and uid not in seen:
            seen.add(uid)
            result.append(uid)
    return result


def _form_user_value(value: Any) -> list[int]:
    if isinstance(value, list):
        return _unique_ints(value)
    return _unique_ints([value])


def _department_descendants(db, department_ids: list[int]) -> list[int]:
    if not db or not department_ids:
        return department_ids
    from auth.models import Department

    result = list(department_ids)
    queue = list(department_ids)
    while queue:
        current = queue.pop(0)
        rows = db.query(Department.id).filter(Department.parent_id == current).all()
        for (child_id,) in rows:
            if child_id not in result:
                result.append(child_id)
                queue.append(child_id)
    return result


def resolve_assignees(rule: dict, *, db, initiator, form_data: dict, previous_handlers: list[int]) -> list[int]:
    """Resolve configured assignee rule to user ids."""
    kind = (rule or {}).get("type")
    if kind == "users":
        return _unique_ints((rule or {}).get("user_ids") or [])
    if kind == "initiator":
        return _unique_ints([getattr(initiator, "id", None)])
    if kind == "form_user_field":
        return _form_user_value((form_data or {}).get((rule or {}).get("field_key")))
    if kind == "previous_handler":
        return _unique_ints(previous_handlers or [])

    if not db:
        return []

    from auth.models import Department, Role, User

    if kind == "users_by_name":
        names = [str(name).strip() for name in ((rule or {}).get("names") or []) if str(name).strip()]
        if not names:
            return []
        rows = (
            db.query(User.id, User.full_name)
            .filter(User.full_name.in_(names), User.is_active == True)  # noqa: E712
            .all()
        )
        by_name = {name: uid for uid, name in rows}
        return _unique_ints(by_name.get(name) for name in names)

    if kind == "role":
        role_ids = _unique_ints((rule or {}).get("role_ids") or [])
        role_codes = [str(code).strip() for code in ((rule or {}).get("role_codes") or []) if str(code).strip()]
        query = db.query(User.id).filter(User.is_active == True)  # noqa: E712
        if role_ids and role_codes:
            query = query.join(Role).filter((User.role_id.in_(role_ids)) | (Role.code.in_(role_codes)))
        elif role_ids:
            query = query.filter(User.role_id.in_(role_ids))
        elif role_codes:
            query = query.join(Role).filter(Role.code.in_(role_codes))
        else:
            return []
        return _unique_ints(uid for (uid,) in query.all())

    if kind == "department":
        dept_ids = _unique_ints((rule or {}).get("department_ids") or [])
        if (rule or {}).get("include_descendants", True):
            dept_ids = _department_descendants(db, dept_ids)
        if not dept_ids:
            return []
        rows = (
            db.query(User.id)
            .filter(User.is_active == True)  # noqa: E712
            .filter(User.departments.any(Department.id.in_(dept_ids)))
            .all()
        )
        return _unique_ints(uid for (uid,) in rows)

    if kind == "department_head":
        dept_ids = _unique_ints((rule or {}).get("department_ids") or [])
        if (rule or {}).get("include_descendants", False):
            dept_ids = _department_descendants(db, dept_ids)
        rows = db.query(Department.head_user_ids).filter(Department.id.in_(dept_ids)).all()
        ids: list[int] = []
        for (head_ids,) in rows:
            ids.extend(head_ids or [])
        return _unique_ints(ids)

    return []
