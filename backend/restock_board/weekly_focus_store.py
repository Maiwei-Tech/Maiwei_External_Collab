"""Persist immutable weekly selections; caller owns ACL and transaction boundaries."""
from datetime import date

from sqlalchemy import Column, Integer, String, Date, JSON, ForeignKey, ForeignKeyConstraint, text

from database import Base
from restock_board.weekly_focus import FocusPick, select_weekly_candidates, week_start

POLICY_VERSION = "weekly_focus_v4_aov12"
UPGRADABLE_POLICIES = {"weekly_focus_v1", "weekly_focus_v2_5plus5"}


class WeeklyFocusBatch(Base):
    __tablename__ = "ops_weekly_focus_batches"
    owner_user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    week_start = Column(Date, primary_key=True)
    selected_on = Column(Date, nullable=False)
    policy_version = Column(String(32), nullable=False)
    
    source_as_of = Column(Date, nullable=False)


class WeeklyFocusItem(Base):
    __tablename__ = "ops_weekly_focus_items"
    owner_user_id = Column(Integer, primary_key=True)
    week_start = Column(Date, primary_key=True)
    sid = Column(String(32), primary_key=True)
    listing_asin = Column(String(16), primary_key=True)
    selected_on = Column(Date, nullable=False)
    due_on = Column(Date, nullable=False)
    completed_on = Column(Date, nullable=True)
    evidence = Column(JSON, nullable=False)
    __table_args__ = (ForeignKeyConstraint(
        ["owner_user_id", "week_start"],
        ["ops_weekly_focus_batches.owner_user_id", "ops_weekly_focus_batches.week_start"]),)


def freeze_weekly_batch(db, *, owner_user_id: int, candidates, evidence_by_key,
                        today: date, source_as_of: date):
    """Explicit generation only, never called by GET or process startup.

    Caller must resolve one canonical operator to this user and provide the full
    authorized portfolio (not display-filtered). Row lock serializes even the first
    batch and concurrent weeks. No commits here: the entire batch is atomic.
    """
    lock_suffix = "" if db.get_bind().dialect.name == "sqlite" else " FOR UPDATE"
    user = db.execute(text("SELECT id FROM users WHERE id=:id" + lock_suffix),
                      {"id": owner_user_id}).first()
    if user is None:
        raise ValueError("Unknown focus owner")
    week = week_start(today)
    existing = db.get(WeeklyFocusBatch, (owner_user_id, week))
    if existing is not None and existing.policy_version not in UPGRADABLE_POLICIES:
        return existing
    rows = list(candidates)
    operators = {r.operator for r in rows}
    if len(operators) > 1:
        raise ValueError("One canonical operator required for a weekly batch")
    operator = next(iter(operators), "")
    history = db.query(WeeklyFocusItem).filter(
        WeeklyFocusItem.owner_user_id == owner_user_id).all()
    picks = [FocusPick(operator, r.sid, r.listing_asin, r.week_start,
                       r.selected_on, r.completed_on, (r.evidence or {}).get("band")) for r in history]
    selected = select_weekly_candidates(rows, picks, today=today)
    if any(not evidence_by_key.get(row.key) for row in selected):
        raise ValueError("Selected Listings require frozen evidence")
    batch = existing or WeeklyFocusBatch(owner_user_id=owner_user_id, week_start=week,
                             selected_on=today, source_as_of=source_as_of,
                             policy_version=POLICY_VERSION)
    batch.policy_version = POLICY_VERSION
    db.add(batch)
    db.flush()
    for row in selected:
        pick = FocusPick(operator, row.sid, row.listing_asin, week, today)
        db.add(WeeklyFocusItem(owner_user_id=owner_user_id, week_start=week,
                              sid=row.sid, listing_asin=row.listing_asin,
                              selected_on=today, due_on=pick.due_on,
                              evidence=evidence_by_key[row.key]))
    db.flush()
    return batch


def complete_weekly_review(db, *, actor_user_id, owner_user_id, week,
                           sid, listing_asin, authorized_listing_keys, note, today):
    """Record the owner's internal review, not proof of an Amazon/ERP action.

    authorized_listing_keys must come from a fresh server ACL-scoped portfolio.
    Only the selected Listing is completed; child offer feedback is not copied.
    Caller owns commit/rollback. Repeat requests cannot overwrite the first review.
    """
    key = (str(sid), str(listing_asin))
    if actor_user_id != owner_user_id or key not in authorized_listing_keys:
        raise PermissionError("Review requires current owner and Listing access")
    if not isinstance(note, str) or not 1 <= len(note.strip()) <= 2000:
        raise ValueError("Review note must contain 1 to 2000 characters")
    item = db.query(WeeklyFocusItem).filter_by(owner_user_id=owner_user_id,
        week_start=week, sid=key[0], listing_asin=key[1]).with_for_update().one_or_none()
    if item is None:
        raise ValueError("Weekly Listing does not exist")
    if today < item.selected_on:
        raise ValueError("Review cannot predate selection")
    if item.completed_on is not None:
        return item
    item.completed_on = today
    item.evidence = {**item.evidence, "review": {
        "note": note.strip(), "actorUserId": actor_user_id, "reviewedOn": today.isoformat(),
        "kind": "internal_review", "externalExecutionVerified": False}}
    db.flush()
    return item
