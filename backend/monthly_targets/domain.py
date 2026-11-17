"""Pure date, reference and reward calculations; no production connections."""
import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP


DEFAULT_RULES = dict(sites=["UK", "AU"], attainment=200, team=300, first=300, second=200, third=100)


def money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def month_start(month):
    value = date.fromisoformat(month + "-01")
    if not 2020 <= value.year <= 2100 or value.strftime("%Y-%m") != month:
        raise ValueError("月份格式应为YYYY-MM")
    return value


def shift_month(month, delta):
    start = month_start(month)
    index = start.year * 12 + start.month - 1 + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def reference(history, month):
    """Median daily profit over up to three complete source months, +10% upper bound."""
    daily = sorted(money(value) / calendar.monthrange(month_start(key).year, month_start(key).month)[1]
                   for key, value in history.items() if value is not None)
    if not daily:
        return None
    mid = len(daily) // 2
    median = daily[mid] if len(daily) % 2 else (daily[mid - 1] + daily[mid]) / 2
    baseline = max(Decimal(0), median * calendar.monthrange(month_start(month).year, month_start(month).month)[1])
    rounded = lambda v: float((v / 500).to_integral_value(rounding=ROUND_CEILING) * 500)
    basis = "近三个月已覆盖月末的日均利润中位数×本月天数；上沿增加10%，向上取整500元；仅供参考"
    if median < 0:
        basis += "；负利润基线按保本0元提供参考，不自动覆盖申报或审核值"
    return dict(low=rounded(baseline), high=rounded(baseline * Decimal("1.10")), months=len(daily), basis=basis)


def rewards(rows, rules):
    """Cross-site attainment repeats; ranking additions are max per person.

    Whole-person attainment gates ranking eligibility. Team targets sum frozen
    members. Ties await reviewer resolution instead of inventing a payout rule.
    """
    eligible = [r for r in rows if r["site"] in rules["sites"]]
    people = defaultdict(list)
    teams = defaultdict(list)
    for r in eligible:
        people[r["user_id"]].append(r)
        teams[(r["team"], r["leader"])].append(r)
    result = {}
    for uid, items in people.items():
        known = all(r.get("actual") is not None and r.get("formal") is not None for r in items)
        overall = known and sum(money(r["actual"]) for r in items) >= sum(money(r["formal"]) for r in items)
        met = sum(money(r["actual"]) >= money(r["formal"]) for r in items) if known else 0
        result[uid] = dict(user_id=uid, name=items[0]["name"], overall_met=bool(overall),
                           attainment=(met * rules["attainment"] if overall else 0) if known else None, extra=0,
                           ranking_pending=False, sites=[])
    ties = []
    for site in rules["sites"]:
        ranked = sorted((r for r in eligible if r["site"] == site and result[r["user_id"]]["overall_met"]
                         and money(r["actual"]) >= money(r["formal"])),
                        key=lambda r: (-money(r["actual"]) + money(r["formal"]), r["user_id"]))
        extras = [rules["first"], rules["second"], rules["third"]]
        for i, r in enumerate(ranked[:3]):
            excess = money(r["actual"]) - money(r["formal"])
            tied = any(other["user_id"] != r["user_id"] and money(other["actual"]) - money(other["formal"]) == excess for other in ranked)
            person = result[r["user_id"]]
            person["sites"].append(dict(site=site, rank=i + 1, excess=float(excess)))
            if tied:
                person["ranking_pending"] = True
                ties.append(site)
            else:
                person["extra"] = max(person["extra"], extras[i])
    for p in result.values():
        p["total"] = None if p["attainment"] is None or p["ranking_pending"] else p["attainment"] + p["extra"]
    team_rows = []
    for (team, leader), members in teams.items():
        known = all(r.get("actual") is not None and r.get("formal") is not None for r in members)
        target = sum(money(r["formal"]) for r in members) if known else None
        actual = sum(money(r["actual"]) for r in members) if known else None
        team_rows.append(dict(team=team, leader=leader, target=float(target) if known else None,
                              actual=float(actual) if known else None,
                              reward=rules["team"] if known and actual >= target else 0 if known else None))
    return dict(people=list(result.values()), teams=team_rows, ties=sorted(set(ties)),
                budget=len(eligible) * rules["attainment"] + len(teams) * rules["team"]
                + len(rules["sites"]) * (rules["first"] + rules["second"] + rules["third"]))
