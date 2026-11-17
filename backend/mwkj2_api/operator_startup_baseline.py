"""Read-only first-full-calendar-month baseline, scoped to the supplied roster."""
from calendar import monthrange
from datetime import date, timedelta
from statistics import median

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from perf_cache import TTLCache

_CACHE = TTLCache(ttl=600, max_entries=128)
DAILY_TARGET = 20


def baseline_window(sell_start, as_of):
    if not sell_start:
        return None
    start = date.fromisoformat(str(sell_start)[:10])
    if start.day != 1:
        start = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    end = start.replace(day=monthrange(start.year, start.month)[1])
    return start, end, min(end, as_of)


def attach_startup_baselines(conn, operators, sid_to_op, as_of):
    """No HR/target mutations. Cache keys include exact authorized SID scope."""
    windows = {}
    for row in operators:
        window = baseline_window(row.get("sell_start"), as_of)
        baseline = {"target": DAILY_TARGET, "status": "not_started", "daily_sales": None}
        row["startup_baseline"] = baseline
        if window is None:
            continue
        start, end, covered_end = window
        baseline.update(start=start.isoformat(), end=end.isoformat(),
                        covered_end=covered_end.isoformat(), status="observing")
        if covered_end < start:
            continue
        baseline.update(status="unavailable", days=(covered_end - start).days + 1)
        windows.setdefault((start, end, covered_end), []).append(row)

    source_failed = False
    for (start, end, covered_end), rows in windows.items():
        names = {row["operator_name"] for row in rows}
        sids = sorted(sid for sid, name in sid_to_op.items() if name in names)
        if not sids or source_failed:
            continue
        params = {f"sid{i}": int(sid) for i, sid in enumerate(sids)}
        params.update(start=start, end=covered_end)
        placeholders = ",".join(f":sid{i}" for i in range(len(sids)))

        def load():
            return [dict(r) for r in conn.execute(text(f"""
                SELECT sid, SUM(CAST(NULLIF(volume, '') AS DECIMAL(18,4))) AS units
                FROM margin
                WHERE sid IN ({placeholders}) AND datetime >= :start AND datetime <= :end
                GROUP BY sid
            """), params).mappings().all()]

        try:
            data = _CACHE.get_or_set((tuple(sids), start, covered_end), load)
        except SQLAlchemyError:
            
            source_failed = True
            continue
        totals = {}
        for item in data:
            name = sid_to_op.get(str(item["sid"]))
            if name in names and item["units"] is not None:
                totals[name] = totals.get(name, 0.0) + float(item["units"])
        for row in rows:
            name = row["operator_name"]
            baseline = row["startup_baseline"]
            if name not in totals:
                continue  
            daily = totals[name] / baseline["days"]
            baseline.update(
                units=totals[name], daily_sales=round(daily, 2),
                attainment=round(daily / DAILY_TARGET, 4),
                status=("met" if daily >= DAILY_TARGET else "below") if covered_end == end
                       else ("on_track" if daily >= DAILY_TARGET else "in_progress"),
            )
    
    
    comparable = [row for row in operators if row["startup_baseline"]["status"] in {"met", "below"}]
    values = [row["startup_baseline"]["units"] / row["startup_baseline"]["days"] for row in comparable]
    for row in comparable:
        baseline = row["startup_baseline"]
        value = baseline["units"] / baseline["days"]
        baseline.update(peers=len(values), rank=1 + sum(v > value for v in values),
                        median=round(median(values), 2),
                        peer_met=sum(v >= DAILY_TARGET for v in values))
    attach_opening_30_days(conn, operators, sid_to_op, as_of, source_failed)


def attach_opening_30_days(conn, operators, sid_to_op, as_of, source_failed=False):
    """One bounded batch for all authorized operators; no per-person round trips."""
    by_name = {}
    for row in operators:
        data = {"status": "not_started", "daily_sales": None}
        row["startup_baseline"]["opening_30_days"] = data
        if not row.get("sell_start"):
            continue
        start = date.fromisoformat(str(row["sell_start"])[:10])
        end = start + timedelta(days=29)
        covered = min(end, as_of)
        data.update(start=start.isoformat(), end=end.isoformat(), covered_end=covered.isoformat())
        if covered < start:
            continue
        data.update(status="unavailable", days=(covered - start).days + 1)
        by_name[row["operator_name"]] = data
    if source_failed:
        return
    params, clauses, scope = {}, [], []
    for sid, name in sorted(sid_to_op.items()):
        if name not in by_name:
            continue
        data = by_name[name]
        i = len(clauses)
        params.update({f"sid{i}": int(sid), f"start{i}": data["start"], f"end{i}": data["covered_end"]})
        clauses.append(f"(sid = :sid{i} AND datetime >= :start{i} AND datetime <= :end{i})")
        scope.append((sid, data["start"], data["covered_end"]))
    if not clauses:
        return

    def load():
        return [dict(r) for r in conn.execute(text(f"""
            SELECT sid, SUM(CAST(NULLIF(volume, '') AS DECIMAL(18,4))) AS units
            FROM margin WHERE {' OR '.join(clauses)} GROUP BY sid
        """), params).mappings().all()]

    try:
        records = _CACHE.get_or_set(("opening_30_days", tuple(scope)), load)
    except SQLAlchemyError:
        return
    totals = {}
    for item in records:
        name = sid_to_op.get(str(item["sid"]))
        if name in by_name and item["units"] is not None:
            totals[name] = totals.get(name, 0.0) + float(item["units"])
    for name, units in totals.items():
        data = by_name[name]
        data.update(units=units, daily_sales=round(units / data["days"], 2),
                    status="complete" if data["covered_end"] == data["end"] else "in_progress")
