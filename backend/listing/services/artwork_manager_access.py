"""Artwork delivery approval belongs to current, active artwork department heads."""
from __future__ import annotations

import logging

from auth.models import Department, User


def reviewer_users(db):
    """Authoritative department heads, read afresh instead of using dispatch ACLs."""
    head_ids = set()
    for (heads,) in db.query(Department.head_user_ids).filter(Department.name == "美工部").all():
        if isinstance(heads, list):
            head_ids.update(uid for uid in heads if isinstance(uid, int) and not isinstance(uid, bool))
    if not head_ids:
        return []
    return (db.query(User).filter(User.id.in_(head_ids), User.is_active.is_(True))
            .order_by(User.id).populate_existing().all())


def decision_manager(db, uid):
    if not isinstance(uid, int) or isinstance(uid, bool):
        return None
    try:
        return next((user for user in reviewer_users(db) if user.id == uid), None)
    except Exception:
        logging.getLogger(__name__).warning("Artwork reviewer directory unavailable; decision denied")
        return None


def is_reviewer(db, uid):
    return decision_manager(db, uid) is not None


def feishu_reviewer(db, operator):
    """Resolve the callback actor independently of the original card recipient.

    Old open-ID-only cards used the existing Feishu application namespace. New
    notifications link to the portal, so no alternate bot credential is needed.
    Missing/ambiguous directory mappings never fall back to names or card data.
    """
    from auth.users import _normalize_phone
    from feishu.user_map import load_phone_to_feishu_uid
    try:
        user_id = str((operator or {}).get("user_id") or "").strip()
        if not user_id:
            open_id = str((operator or {}).get("open_id") or "").strip()
            if not open_id:
                return None
            from feishu.service import get_user_id_by_open_id
            user_id = get_user_id_by_open_id(open_id)
        if not user_id:
            return None
        current = reviewer_users(db)
        if not current:
            return None
        mapping = load_phone_to_feishu_uid()
        matches = [user for user in current if any(
            mapping.get(_normalize_phone(value or "")) == user_id
            for value in (user.phone, user.username))]
        return matches[0] if len(matches) == 1 else None
    except Exception:
        logging.getLogger(__name__).warning("Artwork callback identity unavailable; decision denied")
        return None
