"""Conservative FBA age decision for one uniquely owned inventory pool.

Only exact batch ages (or ranges entirely beyond a threshold) contribute to
mandatory quantities. An overlapping range is unknown, never interpolated.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Iterable, Optional


RULE_VERSION = "2026-10-01-preview-3"
EFFECTIVE_AT = datetime(2026, 10, 1)
MAX_SOURCE_AGE = timedelta(hours=48)


@dataclass(frozen=True)
class AgeBatch:
    pool_id: str
    batch_id: str
    min_age_days: int
    max_age_days: Optional[int]
    fulfillable: int


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    aged_over_90: Optional[int]
    aged_over_120: Optional[int]
    aged_over_150: Optional[int]
    mandatory_qty: Optional[int]
    unknown_qty: int
    turnover_days: Optional[float]
    data_status: str
    retention_deadline: Optional[date] = None


def _threshold(batches: Iterable[AgeBatch], days: int) -> tuple[int, int]:
    known = unknown = 0
    for batch in batches:
        if batch.min_age_days > days:
            known += batch.fulfillable
        elif batch.max_age_days is None or batch.max_age_days > days:
            unknown += batch.fulfillable
    return known, unknown


def decide(
    batches: Iterable[AgeBatch], *, pool_id: str, total_fulfillable: int,
    sales_30d: Optional[int], source_at: Optional[datetime], now: datetime,
    ownership_verified: bool,
) -> Decision:
    """Return a preview decision; consumers must gate live action by effective date.

    ``sales_30d=None`` means missing data, while zero means no movement.
    The caller must pass a single physical pool and its exact batch identities.
    """
    rows = tuple(batches)
    valid = (
        ownership_verified and bool(pool_id) and total_fulfillable >= 0
        and (sales_30d is None or sales_30d >= 0)
        and source_at is not None and source_at <= now
        and now - source_at <= MAX_SOURCE_AGE
        and all(b.pool_id == pool_id and b.batch_id and b.fulfillable >= 0
                and b.min_age_days >= 0
                and (b.max_age_days is None or b.max_age_days >= b.min_age_days)
                for b in rows)
        and len({b.batch_id for b in rows}) == len(rows)
        and sum(b.fulfillable for b in rows) == total_fulfillable
    )
    if not valid:
        return Decision("待核实", "库存归属、批次、数量或同步时间未核实", None, None, None,
                        None, total_fulfillable if total_fulfillable > 0 else 0,
                        None, "unknown")

    
    
    elapsed_days = (now.date() - source_at.date()).days
    rows = tuple(AgeBatch(b.pool_id, b.batch_id,
                          b.min_age_days + elapsed_days,
                          b.max_age_days + elapsed_days if b.max_age_days is not None else None,
                          b.fulfillable) for b in rows)

    over90, unknown90 = _threshold(rows, 90)
    over120, unknown120 = _threshold(rows, 120)
    over150, unknown150 = _threshold(rows, 150)
    over90_exact = None if unknown90 else over90
    unknown = max(unknown90, unknown120, unknown150)
    turnover = (total_fulfillable * 30 / sales_30d) if sales_30d and sales_30d > 0 else None
    
    
    retained_ages = [b.max_age_days for b in rows
                     if b.fulfillable > 0 and b.min_age_days >= 120
                     and b.max_age_days == b.min_age_days and b.max_age_days <= 150]
    retention_deadline = (
        now.date() + timedelta(days=150 - max(retained_ages))
        if retained_ages else None
    )
    if over150:
        return Decision("强制清仓", "存在库龄超过150天的可售批次", over90_exact,
                        over120, over150, over150, unknown, turnover,
                        "partial" if unknown else "ready")
    if over120 and sales_30d is None:
        return Decision("待核实", "近30天销量缺失", over90_exact,
                        over120, over150, None, unknown + over120, turnover, "unknown")
    if unknown:
        return Decision("待核实", "库龄区间跨越90/120/150天门槛", over90_exact,
                        over120, over150, None, unknown, turnover, "unknown")
    if over90:
        reason = ("库龄121–150天，处于保留处理窗口；达到151天后强制接管"
                  if over120 else "超过90天；运营前置处理")
        return Decision("止损清仓", reason, over90_exact,
                        over120, over150, 0, 0, turnover, "ready", retention_deadline)
    return Decision("观察", "未达到超龄门槛", 0, 0, 0, 0, 0, turnover, "ready")


def overage_risk(pools: Iterable[tuple[str, int, Decision]]) -> tuple[Optional[float], str]:
    """Calculate >90 sellable share once per physical pool in one responsibility scope."""
    unique: dict[str, tuple[int, Decision]] = {}
    for pool_id, total, decision in pools:
        if not pool_id or total < 0 or decision.aged_over_90 is None:
            return None, "待核实"
        previous = unique.get(pool_id)
        if previous is not None:
            if previous[0] != total or previous[1].aged_over_90 != decision.aged_over_90:
                return None, "待核实"
            continue
        unique[pool_id] = (total, decision)
    denominator = sum(total for total, _ in unique.values())
    if denominator == 0:
        return None, "不适用"
    numerator = sum(decision.aged_over_90 or 0 for _, decision in unique.values())
    share = numerator / denominator
    return share, "绩效风险" if share > 0.05 else "未超5%"
