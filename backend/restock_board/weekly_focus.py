"""Weekly Listing selection policy; no database access or external side effects.

The caller supplies ACL-checked, parent-aggregated evidence and persisted picks.
Missing evidence is not equivalent to a confirmed absence of an operation.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from math import isfinite
from typing import Iterable


WEEKLY_BAND_LIMIT = 5
WEEKLY_LIMIT = 10
PROCESSING_DAYS = 14


@dataclass(frozen=True)
class FocusCandidate:
    operator: str
    sid: str
    listing_asin: str
    band: str  
    action: str
    opportunity_cny: float | None
    evidence_complete: bool
    action_already_taken: bool | None

    @property
    def key(self) -> tuple[str, str]:
        return self.sid, self.listing_asin

    @property
    def eligible(self) -> bool:
        value = self.opportunity_cny
        return bool(
            self.operator and self.sid and self.listing_asin and self.action.strip()
            and self.band in {"top", "bottom"}
            and self.evidence_complete and self.action_already_taken is False
            and value is not None and isfinite(value) and value > 0
        )


@dataclass(frozen=True)
class FocusPick:
    operator: str
    sid: str
    listing_asin: str
    week_start: date
    selected_on: date
    completed_on: date | None = None
    band: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return self.sid, self.listing_asin

    @property
    def due_on(self) -> date:
        
        return self.selected_on + timedelta(days=PROCESSING_DAYS - 1)

    def state_on(self, today: date) -> str:
        if self.completed_on is not None and self.completed_on <= today:
            return "completed"
        return "review" if today > self.due_on else "pending"


def week_start(today: date) -> date:
    return today - timedelta(days=today.weekday())


def select_weekly_candidates(
    candidates: Iterable[FocusCandidate],
    picks: Iterable[FocusPick],
    *,
    today: date,
) -> list[FocusCandidate]:
    """Return additions only; existing picks never move when filtering or refreshing.

    Run against the complete authorized operator population, before display filters.
    The persistence layer must serialize selection per operator/week. Completed picks
    still consume this week's quota. Any historical pick is excluded from new
    weekly slots, including completed picks and picks switching between bands.
    Top and bottom each have five slots; unused slots never cross between bands.
    """
    current_week = week_start(today)
    history = list(picks)
    previously_selected = {(p.operator, *p.key) for p in history}
    groups: dict[str, list[FocusCandidate]] = {}
    identities: dict[tuple[str, str], list[FocusCandidate]] = {}
    for candidate in candidates:
        identities.setdefault(candidate.key, []).append(candidate)
    for entries in identities.values():
        
        if len(entries) != 1 or not entries[0].eligible:
            continue
        candidate = entries[0]
        if (candidate.operator, *candidate.key) in previously_selected:
            continue
        groups.setdefault(candidate.operator, []).append(candidate)

    selected: list[FocusCandidate] = []
    for operator, rows in sorted(groups.items()):
        used = sum(p.operator == operator and p.week_start == current_week for p in history)
        slots = max(0, WEEKLY_LIMIT - used)
        pools = {
            band: sorted((r for r in rows if r.band == band), key=lambda r: (
                -r.opportunity_cny, r.sid, r.listing_asin
            ))
            for band in ("top", "bottom")
        }
        for band in ("top", "bottom"):
            band_used = sum(p.operator == operator and p.week_start == current_week
                            and p.band in {band, None} for p in history)
            additions = pools[band][:min(slots, max(0, WEEKLY_BAND_LIMIT - band_used))]
            selected.extend(additions)
            slots -= len(additions)
    return selected
