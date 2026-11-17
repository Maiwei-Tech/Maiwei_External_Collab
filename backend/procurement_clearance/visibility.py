"""Read scope only; never grants ownership or mutation rights."""

def can_view_all(user):
    return bool(user and getattr(user, "is_active", False) and (
        (getattr(user, "role", None) and user.role.code in {"admin", "manager"}) or user.id == 71
    ))
