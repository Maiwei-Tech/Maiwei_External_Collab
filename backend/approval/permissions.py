"""Approval visibility and action permission helpers."""
from __future__ import annotations

from auth.utils import is_admin
from approval import constants as C


def scope_matches_user(permission, user, db) -> bool:
    ref_type = permission.scope_ref_type
    ref_id = permission.scope_ref_id
    if ref_type == "all":
        return True
    if ref_type == "user":
        return user.id == ref_id
    if ref_type == "role":
        return getattr(user, "role_id", None) == ref_id
    if ref_type == "department":
        user_dept_ids = {getattr(dept, "id", None) for dept in (getattr(user, "departments", None) or [])}
        if getattr(user, "department_id", None):
            user_dept_ids.add(user.department_id)
        return ref_id in user_dept_ids
    return False


def can_manage_template(user, template, db) -> bool:
    if is_admin(user):
        return True
    return any(
        admin.user_id == user.id and admin.admin_type in ("flow", "data")
        for admin in (template.admins or [])
    )


def can_launch_template(user, template, db) -> bool:
    if is_admin(user):
        return True
    submit_scopes = [
        permission
        for permission in (template.permissions or [])
        if permission.scope_type == "submit"
    ]
    return not submit_scopes or any(scope_matches_user(permission, user, db) for permission in submit_scopes)


def _is_template_data_admin(user, instance) -> bool:
    template = getattr(instance, "template", None)
    if not template:
        return False
    return any(
        admin.user_id == user.id and admin.admin_type in ("flow", "data")
        for admin in (template.admins or [])
    )


def can_view_instance(user, instance, db) -> bool:
    if is_admin(user):
        return True
    if instance.initiator_uid == user.id or instance.on_behalf_of_uid == user.id:
        return True
    if _is_template_data_admin(user, instance):
        return True
    return any(task.assignee_uid == user.id for task in (instance.tasks or []))


def can_act_task(user, task) -> bool:
    if is_admin(user):
        return task.status == C.TASK_PENDING and bool(task.is_current)
    return task.assignee_uid == user.id and task.status == C.TASK_PENDING and bool(task.is_current)


def visible_node_runs_for_user(user, instance, db):
    if not can_view_instance(user, instance, db):
        return []
    return [node for node in (instance.node_runs or []) if node.status != "future"]
