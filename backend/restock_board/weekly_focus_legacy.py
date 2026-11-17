"""Read frozen weekly priorities into the existing offer/table workbench."""
from restock_board.personal_tags import offer_key
from restock_board.weekly_focus_store import WeeklyFocusItem


def read_weekly_offer_deadlines(db, operator_names, *, today, priorities=None):
    
    from restock_board.weekly_focus_api import canonical_owners
    owners = canonical_owners(db, operator_names)
    if not owners:
        return {}
    rows = db.query(WeeklyFocusItem).filter(
        WeeklyFocusItem.owner_user_id.in_(set(owners.values())),
        WeeklyFocusItem.selected_on <= today,
        WeeklyFocusItem.completed_on.is_(None)).all()
    result = {}
    for row in rows:
        target = (row.evidence or {}).get("priority", {}).get("offer", {})
        key = offer_key(target.get("sid"), target.get("asin"), target.get("sellerSku"))
        if not all(key) or key[0] != str(row.sid):
            continue
        for name, uid in owners.items():
            if uid == row.owner_user_id:
                lookup = (name, *key)
                if priorities is not None and row.due_on >= result.get(lookup, row.due_on):
                    priorities[lookup] = dict((row.evidence or {}).get("priority", {}),
                        selectedOn=row.selected_on.isoformat(),
                        weekStart=row.week_start.isoformat())
                result[lookup] = max(row.due_on, result.get(lookup, row.due_on))
    return result
