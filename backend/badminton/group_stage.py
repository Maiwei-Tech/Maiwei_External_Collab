"""Published round-robin groups and an eight-team medal bracket.

The draw JSON freezes physical ball numbers. Group ranks are separate, derived
values; no ranking is resolved by team ID, slot number or database ordering.
"""
from copy import deepcopy
from itertools import groupby
from secrets import SystemRandom

from fastapi import HTTPException

from badminton.models import CourtMatch, Draw, MatchResult, Team

LEGACY_FORMAT = "group-round-robin-top2-v1"
PREVIOUS_FORMAT = "group-three-round-robin-best-runners-v2"
FORMAT = "group-three-round-robin-unique-slots-v3"
LEGACY_GROUP_SIZES = {"women": {"A": 4, "B": 4, "C": 5, "D": 5},
                      "mixed": {"E": 3, "F": 3, "G": 3, "H": 3}}
PREVIOUS_GROUP_SIZES = {"women": dict.fromkeys("ABCDEF", 3), "mixed": dict.fromkeys("ABCD", 3)}
GROUP_SIZES = {"women": dict.fromkeys("EFGHIJ", 3), "mixed": dict.fromkeys("ABCD", 3)}
ROUND_ROBIN = {
    3: (((1, 2),), ((1, 3),), ((2, 3),)),
    4: (((1, 2), (3, 4)), ((1, 3), (2, 4)), ((1, 4), (2, 3))),
    5: (((2, 5), (3, 4)), ((1, 3), (4, 5)), ((2, 4), (5, 1)),
        ((3, 5), (1, 2)), ((4, 1), (2, 3))),
}


def is_group(seeds):
    return isinstance(seeds, dict) and seeds.get("format") in (FORMAT, PREVIOUS_FORMAT, LEGACY_FORMAT)


def is_three_group(seeds):
    return isinstance(seeds, dict) and seeds.get("format") in (FORMAT, PREVIOUS_FORMAT)


def group_sizes(category, format=FORMAT):
    sizes = LEGACY_GROUP_SIZES if format == LEGACY_FORMAT else PREVIOUS_GROUP_SIZES if format == PREVIOUS_FORMAT else GROUP_SIZES
    return sizes[category]


def slots(category, format=FORMAT):
    return [f"{group}{number}" for group, count in group_sizes(category, format).items()
            for number in range(1, count + 1)]


def seed_ids(seeds):
    return [row["team_id"] for row in seeds["assignments"]]


def effective_scores(teams, result):
    """Group-ranking points; a walkover is explicitly technical, never played."""
    if result.method == "forfeit":
        return [[11, 0] if result.winner_id == teams[0] else [0, 11]]
    return result.scores


def fixtures(category, assignments, format=FORMAT):
    """The posted rotation: every pair once; an idle team gets no free win."""
    by_slot = {row["slot"]: row["team_id"] for row in assignments}
    matches = {}
    for group_index, (group, count) in enumerate(group_sizes(category, format).items()):
        sequence = 0
        for round_index, pairings in enumerate(ROUND_ROBIN[count]):
            for left, right in pairings:
                sequence += 1
                node = 1000 + group_index * 100 + sequence
                side_slots = [f"{group}{left}", f"{group}{right}"]
                matches[node] = {
                    "node": node, "sources": [{"team_id": by_slot[s], "slot": s} for s in side_slots],
                    "bye": False, "stage": "group", "group": group,
                    "group_round": round_index + 1, "code": (f"{group}{sequence:02d}" if format == LEGACY_FORMAT
                                                               else f"{'W' if category == 'women' else 'M'}{group}{sequence:02d}"),
                    "rule": {"label": f"{group} 组循环第 {round_index + 1} 轮", "points": 11,
                             "wins_required": 1, "round": round_index + 1},
                    "next_node": None,
                }
    return matches


def _rank(rows, results, tie_orders):
    unresolved = []

    def resolve(tied):
        if len(tied) < 2:
            return tied
        ids = {row["team_id"] for row in tied}
        mutual = [(teams, r) for teams, r in results if set(teams).issubset(ids)]
        encounters = [result for _, result in mutual]
        if len(tied) == 2:
            winner = encounters[0].winner_id
            return sorted(tied, key=lambda row: row["team_id"] != winner)
        mutual_wins = {team: sum(r.winner_id == team for r in encounters) for team in ids}
        mutual_points = {team: sum(score[teams.index(team)] for teams, result in mutual
                                  if team in teams for score in effective_scores(teams, result)) for team in ids}
        mutual_against = {team: sum(score[1 - teams.index(team)] for teams, result in mutual
                                   if team in teams for score in effective_scores(teams, result)) for team in ids}
        for key in (lambda row: mutual_wins[row["team_id"]],
                    lambda row: mutual_points[row["team_id"]] - mutual_against[row["team_id"]],
                    lambda row: mutual_points[row["team_id"]]):
            buckets = [list(bucket) for _, bucket in groupby(sorted(tied, key=key, reverse=True), key=key)]
            if len(buckets) > 1:
                
                return [row for bucket in buckets for row in resolve(bucket)]
        order = next((entry["order"] for entry in tie_orders if set(entry["teams"]) == ids), None)
        if order:
            return sorted(tied, key=lambda row: order.index(row["team_id"]))
        unresolved.append(sorted(ids))
        return tied

    ordered = [row for _, bucket in groupby(sorted(rows, key=lambda row: row["wins"], reverse=True),
                                           key=lambda row: row["wins"]) for row in resolve(list(bucket))]
    tied_ids = {team for group in unresolved for team in group}
    for rank, row in enumerate(ordered, 1):
        row["rank"] = None if row["team_id"] in tied_ids else rank
    return ordered, unresolved


def _rank_overall(rows, tie_orders):
    """Attachment: full-group wins, point difference, points scored, public lot."""
    key = lambda row: (row["wins"], row["point_difference"], row["points_for"])
    ordered, unresolved = [], []
    for _, bucket in groupby(sorted(rows, key=key, reverse=True), key=key):
        tied = list(bucket)
        ids = {row["team_id"] for row in tied}
        order = next((entry["order"] for entry in tie_orders if set(entry["teams"]) == ids), None)
        if len(tied) > 1 and not order:
            unresolved.append(sorted(ids))
        if order:
            tied.sort(key=lambda row: order.index(row["team_id"]))
        ordered.extend(tied)
    tied_ids = {team for ids in unresolved for team in ids}
    for index, row in enumerate(ordered, 1):
        row["rank"] = None if row["team_id"] in tied_ids else index
    return ordered, unresolved


def qualification(draw, groups):
    """Women: six group winners and the best two runners-up; never guess a tie."""
    output = {"completed": all(g["qualified"] for g in groups), "qualified": False,
              "seeds": [], "ties": [], "standings": [], "swapped": False}
    if not output["completed"]:
        return output
    pools = {"winners": [dict(g["standings"][0], group=g["name"]) for g in groups],
             "runners_up": [dict(g["standings"][1], group=g["name"]) for g in groups]}
    ranked = {}
    for pool, rows in pools.items():
        ordered, ties = _rank_overall(rows, draw.seeds.get("qualification_ties", {}).get(pool, []))
        ranked[pool] = ordered
        selected = ordered if pool == "winners" else ordered[:2]
        relevant = {r["team_id"] for r in selected}
        output["ties"].extend({"pool": pool, "team_ids": ids} for ids in ties if relevant.intersection(ids))
        output["standings"].extend(dict(row, pool=pool) for row in ordered)
    if output["ties"]:
        return output
    chosen = ranked["winners"] + ranked["runners_up"][:2]
    if chosen[0]["group"] == chosen[7]["group"] or chosen[1]["group"] == chosen[6]["group"]:
        chosen[6], chosen[7] = chosen[7], chosen[6]
        output["swapped"] = True
    output["seeds"] = [dict(row, seed=index) for index, row in enumerate(chosen, 1)]
    output["qualified"] = True
    return output


def standings(draw, nodes, results):
    groups = []
    legacy = draw.seeds.get("format") == LEGACY_FORMAT
    for group, count in group_sizes(draw.category, draw.seeds.get("format")).items():
        assigned = [row for row in draw.seeds["assignments"] if row["slot"].startswith(group)]
        rows = {row["team_id"]: {**row, "played": 0, "wins": 0, "losses": 0,
                "points_for": 0, "points_against": 0, "point_difference": 0, "rank": None}
                for row in assigned}
        matches = [match for match in nodes.values() if match.get("group") == group]
        finished = [(match["teams"], results[match["node"]]) for match in matches if match["node"] in results]
        
        
        for teams, result in finished:
            for side, team in enumerate(teams):
                row = rows[team]
                row["played"] += 1
                row["wins"] += result.winner_id == team
                row["losses"] += result.winner_id != team
                row["points_for"] += sum(score[side] for score in effective_scores(teams, result))
                row["points_against"] += sum(score[1 - side] for score in effective_scores(teams, result))
                row["point_difference"] = row["points_for"] - row["points_against"]
        completed = len(finished) == count * (count - 1) // 2
        tie_orders = draw.seeds.get("tie_breaks", {}).get(group, [])
        ordered, ties = ((_rank(list(rows.values()), finished, tie_orders) if legacy else _rank_overall(list(rows.values()), tie_orders))
                         if completed else (list(rows.values()), []))
        groups.append({"name": group, "slots": assigned, "standings": ordered,
                       "completed": completed, "qualified": completed and not ties, "ties": ties})
    return groups


def replay(draw, results):
    legacy = draw.seeds.get("format") == LEGACY_FORMAT
    nodes = fixtures(draw.category, draw.seeds["assignments"], draw.seeds.get("format"))
    for match in nodes.values():
        match["teams"] = [source["team_id"] for source in match["sources"]]
        _result(match, results.get(match["node"]))
    groups = standings(draw, nodes, results)
    names = list(group_sizes(draw.category, draw.seeds.get("format")))
    qualifiers = {(group["name"], row["rank"]): row["team_id"] for group in groups if group["qualified"]
                  for row in group["standings"] if row["rank"] in (1, 2)}
    pairings = (((0, 1, 3, 2), (2, 1, 1, 2), (1, 1, 2, 2), (3, 1, 0, 2)) if legacy
                else ((0, 1, 1, 2), (2, 1, 3, 2), (1, 1, 0, 2), (3, 1, 2, 2)))
    women_seeds = qualification(draw, groups)["seeds"] if not legacy and draw.category == "women" else []
    women_by_seed = {row["seed"]: row["team_id"] for row in women_seeds}
    prefix = "W" if draw.category == "women" else "M"
    for node, (left, left_rank, right, right_rank) in zip((4, 5, 6, 7), pairings):
        sources = [{"group": names[index], "rank": rank, "label": f"{names[index]} 组第 {rank} 名"}
                   for index, rank in ((left, left_rank), (right, right_rank))]
        if not legacy and draw.category == "women":
            seeds = ((1, 8), (4, 5), (2, 7), (3, 6))[node - 4]
            sources = [{"seed": seed, "label": f"八强名单 {seed}"} for seed in seeds]
            teams = [women_by_seed.get(seed) for seed in seeds]
        else:
            teams = [qualifiers.get((s["group"], s["rank"])) for s in sources]
        nodes[node] = _knockout(node, "quarterfinal", f"{prefix}Q{node - 3}", "八强赛（8 进 4）", 6,
                                sources, teams, node // 2, legacy)
        _result(nodes[node], results.get(node))
    for node, stage, label, children in ((2, "semifinal", "半决赛（4 进 2）", (4, 5)),
                                       (3, "semifinal", "半决赛（4 进 2）", (6, 7)),
                                       (1, "final", "决赛", (2, 3)), (8, "bronze", "季军赛", (2, 3))):
        outcome = "loser" if stage == "bronze" else "winner"
        sources = [{"node": child, "outcome": outcome} for child in children]
        teams = [nodes[child][f"{outcome}_id"] for child in children]
        code = f"{prefix}S{node - 1}" if stage == "semifinal" else f"{prefix}{'F' if node == 1 else 'B'}1"
        nodes[node] = _knockout(node, stage, code, label, 7 if stage == "semifinal" else 8,
                                sources, teams, 1 if stage == "semifinal" else None, legacy)
        _result(nodes[node], results.get(node))
    return 8, nodes, groups


def _knockout(node, stage, code, label, round_number, sources, teams, next_node, legacy=False):
    return {"node": node, "stage": stage, "code": code, "group": None, "group_round": None,
            "sources": sources, "teams": teams, "bye": False, "next_node": next_node,
            "rule": {"label": label, "points": 21 if stage == "final" or (legacy and stage == "semifinal") else 15,
                     "wins_required": 2 if stage == "final" else 1,
                     "win_by_two": stage == "final" and not legacy,
                     "max_points": 30 if stage == "final" and not legacy else 21 if legacy and stage == "semifinal" else 21 if stage == "final" else 15,
                     "round": round_number}}


def _result(match, result):
    teams = match["teams"]
    if result and (None in teams or result.winner_id not in teams):
        raise HTTPException(409, "赛果与小组排名或签位不一致，请管理员核对")
    group_result = result if match["stage"] == "group" else None
    match.update(winner_id=result.winner_id if result else None,
                 loser_id=next((team for team in teams if team != result.winner_id), None) if result else None,
                 state="completed" if result else "ready" if None not in teams else "waiting",
                 scores=result.scores if result else [], method=result.method if result else None,
                 effective_scores=effective_scores(teams, group_result) if group_result else [],
                 technical_score=bool(group_result and group_result.method == "forfeit"),
                 note=result.note if result else "")


def downstream(nodes, node):
    affected = {node}
    if nodes[node]["stage"] == "group":
        group = nodes[node]["group"]
        affected.update(n for n, item in nodes.items() if any(s.get("group") == group for s in item["sources"]))
        affected.update(n for n, item in nodes.items() if any("seed" in s for s in item["sources"]))
    pending = True
    while pending:
        added = {n for n, item in nodes.items() if any(s.get("node") in affected for s in item["sources"])} - affected
        pending = bool(added)
        affected.update(added)
    return affected - {node}


def publish(db, user, payload):
    from badminton import brackets, pairing, timing
    from badminton.service import audit, event

    tournament = event(db, lock=True)
    if brackets.locked(db):
        raise HTTPException(409, "签表已经发布，不能重抽或覆盖旧签表")
    if tournament.version != payload.version:
        raise HTTPException(409, "赛事状态已更新，请刷新后操作")
    if not timing.registration_expired():
        raise HTTPException(409, "报名截止后才能发布正式抽签")
    pairing.require_completed(db)
    all_teams = db.query(Team).filter_by(tournament_id=1, cancelled_at=None).order_by(Team.id).all()
    categories = {category: [team.id for team in all_teams if team.category == category] for category in GROUP_SIZES}
    if any(len(ids) != len(slots(category)) for category, ids in categories.items()):
        raise HTTPException(409, f"本赛制需女双 18 队、混双 12 队；当前女双 {len(categories['women'])} 队、混双 {len(categories['mixed'])} 队，请先核对真实报名")
    assignments = [row.model_dump() for row in payload.assignments]
    if payload.mode == "manual":
        expected = {(category, slot) for category in categories for slot in slots(category)}
        team_categories = {team.id: team.category for team in all_teams}
        if (len(assignments) != 30 or len({row["slot"] for row in assignments}) != 30 or
                {(team_categories.get(row["team_id"]), row["slot"]) for row in assignments} != expected or
                {row["team_id"] for row in assignments} != {team.id for team in all_teams}):
            raise HTTPException(422, "请完整录入 30 支队伍的现场抽签结果，每支队伍和每个球号均只能出现一次")
    elif assignments:
        raise HTTPException(422, "随机抽签不能同时提交现场球号")
    for category, ids in categories.items():
        if payload.mode == "random":
            SystemRandom().shuffle(ids)
            assigned = [{"slot": slot, "team_id": team} for slot, team in zip(slots(category), ids)]
        else:
            mapping = {row["slot"]: row["team_id"] for row in assignments if row["team_id"] in ids}
            assigned = [{"slot": slot, "team_id": mapping[slot]} for slot in slots(category)]
        seeds = {"format": FORMAT, "assignments": assigned, "mode": payload.mode, "tie_breaks": {}, "qualification_ties": {}}
        draw = Draw(tournament_id=1, category=category, seeds=seeds)
        db.add(draw)
        db.flush()
        audit(db, user, "draw", draw_id=draw.id, category=category, seeds=seeds)
    tournament.registration_open = False
    tournament.version += 1


def tie_break(db, user, draw_id, group_name, payload):
    from badminton.service import audit, event

    event(db, lock=True)
    draw = db.query(Draw).filter_by(id=draw_id, tournament_id=1).populate_existing().first()
    if not draw or not is_group(draw.seeds):
        raise HTTPException(404, "小组签表不存在")
    if draw.version != payload.version:
        raise HTTPException(409, "对阵已更新，请刷新后操作")
    results = {r.node: r for r in db.query(MatchResult).filter_by(draw_id=draw.id)}
    _, nodes, groups = replay(draw, results)
    cross_group = is_three_group(draw.seeds) and draw.category == "women" and group_name in ("winners", "runners_up")
    group = next((g for g in groups if g["name"] == group_name), None)
    ties = [t["team_ids"] for t in qualification(draw, groups)["ties"] if t["pool"] == group_name] if cross_group else group["ties"] if group and group["completed"] else []
    if sorted(payload.team_ids) not in ties:
        raise HTTPException(422, "只允许对小组全部完赛后仍完全同分的队伍登记公开抽签顺序")
    if len(set(payload.team_ids)) != len(payload.team_ids):
        raise HTTPException(422, "抽签顺序中队伍不能重复")
    group_nodes = [n for n, item in nodes.items() if item["stage"] == "group" and (cross_group or item.get("group") == group_name)]
    affected = set().union(*(downstream(nodes, n) for n in group_nodes))
    if affected.intersection(results) or db.query(CourtMatch.id).filter(CourtMatch.draw_id == draw.id, CourtMatch.node.in_(affected)).first():
        raise HTTPException(409, "该组后续淘汰赛已开始，不能改动晋级次序")
    seeds = deepcopy(draw.seeds)
    target = seeds.setdefault("qualification_ties", {}) if cross_group else seeds["tie_breaks"]
    target.setdefault(group_name, []).append({"teams": sorted(payload.team_ids),
                                                       "order": payload.team_ids, "reason": payload.reason})
    draw.seeds = seeds
    draw.version += 1
    audit(db, user, "group_tie_break", draw_id=draw.id, group=group_name,
          team_ids=payload.team_ids, reason=payload.reason)
    db.flush()
