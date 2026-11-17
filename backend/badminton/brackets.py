"""Persist the draw once; replay results through the pinned tournament engine."""
from datetime import datetime
from copy import deepcopy
from secrets import SystemRandom

from fastapi import HTTPException
from single_elimination import Tournament as Knockout
from single_elimination import Match, Participant

from badminton.models import Draw, MatchResult, Team
from badminton import group_stage

ELEVEN_FORMAT = "mixed-eleven-four-courts-v1"


def seed_ids(seeds):
    if group_stage.is_group(seeds):
        return group_stage.seed_ids(seeds)
    if isinstance(seeds, dict):
        if seeds.get("format") != ELEVEN_FORMAT or len(seeds.get("teams", [])) != 11:
            raise HTTPException(409, "签表格式不受支持，请管理员核对")
        return seeds["teams"]
    return seeds


def eleven_topology(seeds):
    
    
    nodes = {}
    for index, node in enumerate((8, 10, 12, 14)):
        nodes[node] = {"node": node, "sources": [
            {"team_id": seeds[index * 2]}, {"team_id": seeds[index * 2 + 1]}], "bye": False}
    for index, node in enumerate((11, 13, 15)):
        nodes[node] = {"node": node, "sources": [
            {"team_id": seeds[8 + index]}, {"team_id": None}], "bye": True}
    for node in range(7, 0, -1):
        nodes[node] = {"node": node, "sources": [
            {"node": node * 2}, {"team_id": None} if node == 4 else {"node": node * 2 + 1}],
            "bye": node == 4}
    participants, engine_nodes = {}, {}
    for node in sorted(nodes, reverse=True):
        item = nodes[node]
        sides = [participants[s["node"]] if "node" in s else Participant(s["team_id"])
                 for s in item["sources"]]
        if item["bye"]:
            participants[node] = sides[0]
        else:
            engine_nodes[node] = Match(*sides)
            participants[node] = engine_nodes[node].get_winner_participant()
    return 16, nodes, engine_nodes


def rule(node, size):
    remaining = node.bit_length() - 1
    round_number = size.bit_length() - 1 - remaining
    if node == 1:
        return {"label": "总决赛", "points": 21, "wins_required": 3, "round": round_number}
    if remaining == 1:
        return {"label": "半决赛", "points": 21, "wins_required": 1, "round": round_number}
    points = 11 if round_number == 1 else 15
    label = "四分之一决赛" if remaining == 2 else f"第 {round_number} 轮"
    return {"label": label, "points": points, "wins_required": 1, "round": round_number}


def topology(seeds):
    if isinstance(seeds, dict):
        return eleven_topology(seed_ids(seeds))
    engine = Knockout(seeds)
    size = 1 << (len(seeds) - 1).bit_length()
    matches = engine.get_matches()
    producer = {id(m.get_winner_participant()): m for m in matches}
    nodes, engine_nodes = {}, {}

    def walk(match, node):
        engine_nodes[node] = match
        sources = []
        for side, p in enumerate(match.get_participants()):
            child = node * 2 + side
            if id(p) in producer:
                walk(producer[id(p)], child)
                sources.append({"node": child})
            elif child < size:
                
                nodes[child] = {"node": child, "sources": [{"team_id": p.get_competitor()}, {"team_id": None}], "bye": True}
                sources.append({"node": child})
            else:
                sources.append({"team_id": p.get_competitor()})
        nodes[node] = {"node": node, "sources": sources, "bye": False}

    walk(matches[-1], 1)
    return size, nodes, engine_nodes


def replay(draw, results):
    if group_stage.is_group(draw.seeds):
        size, nodes, _ = group_stage.replay(draw, results)
        return size, nodes
    size, nodes, engine_nodes = topology(draw.seeds)
    for node in sorted(nodes, reverse=True):
        item = nodes[node]
        teams = [nodes[s["node"]]["winner_id"] if "node" in s else s["team_id"] for s in item["sources"]]
        result = results.get(node)
        if item["bye"]:
            winner = teams[0]
            state = "bye" if winner is not None else "waiting"
        elif result:
            match = engine_nodes[node]
            if not match.is_ready_to_start() or result.winner_id not in teams:
                raise HTTPException(409, "赛果与签位不一致，请管理员核对")
            match.set_winner(result.winner_id)
            winner, state = result.winner_id, "completed"
        else:
            winner, state = None, "ready" if engine_nodes[node].is_ready_to_start() else "waiting"
        item.update(teams=teams, winner_id=winner, state=state, rule=rule(node, size),
                    scores=result.scores if result else [], method=result.method if result else None,
                    note=result.note if result else "", next_node=node // 2 or None)
    return size, nodes


def locked(db):
    return db.query(Draw.id).filter_by(tournament_id=1).first() is not None


def create_draws(db, user):
    from badminton.service import CATEGORIES, audit

    for category in CATEGORIES:
        if db.query(Draw.id).filter_by(tournament_id=1, category=category).first():
            continue
        seeds = [row.id for row in db.query(Team).filter_by(tournament_id=1, category=category, cancelled_at=None).order_by(Team.id)]
        if len(seeds) < 2:
            continue
        SystemRandom().shuffle(seeds)
        
        stored = {"format": ELEVEN_FORMAT, "teams": seeds} if category == "mixed" and len(seeds) == 11 else seeds
        draw = Draw(tournament_id=1, category=category, seeds=stored)
        db.add(draw)
        db.flush()
        audit(db, user, "draw", draw_id=draw.id, category=category, seeds=stored,
              engine="single-elimination==1.2.0", rules="sudden-death-11-15-21-final-best5-v1")


def list_draws(db):
    output = []
    for draw in db.query(Draw).filter_by(tournament_id=1).order_by(Draw.category):
        results = {r.node: r for r in db.query(MatchResult).filter_by(draw_id=draw.id)}
        if group_stage.is_group(draw.seeds):
            size, nodes, groups = group_stage.replay(draw, results)
        else:
            size, nodes = replay(draw, results)
            groups = []
        output.append({"id": draw.id, "category": draw.category, "version": draw.version,
                       "format": draw.seeds.get("format") if isinstance(draw.seeds, dict) else "single-elimination-v1",
                       "groups": groups, "runner_up_id": nodes[1].get("loser_id"),
                       "qualification": group_stage.qualification(draw, groups) if draw.category == "women" and group_stage.is_three_group(draw.seeds) else None,
                       "third_id": nodes.get(8, {}).get("winner_id") if groups else None,
                       "created_at": draw.created_at.isoformat(), "size": size, "team_count": len(seed_ids(draw.seeds)),
                       "champion_id": nodes[1]["winner_id"], "matches": sorted(nodes.values(), key=lambda n: n["node"])})
    return output


def submit_result(db, user, draw_id, node, payload):
    from badminton.service import audit, event
    from badminton import courts

    event(db, lock=True)
    draw = db.query(Draw).filter_by(id=draw_id, tournament_id=1).populate_existing().first()
    if not draw:
        raise HTTPException(404, "对阵不存在")
    results = {r.node: r for r in db.query(MatchResult).filter_by(draw_id=draw.id)}
    size, nodes = replay(draw, results)
    item = nodes.get(node)
    if not item or item["state"] in ("waiting", "bye"):
        raise HTTPException(409, "本场对手尚未确定或为轮空，不可录入比分")
    teams, policy = item["teams"], item["rule"]
    if payload.forfeit_winner_id is not None:
        if payload.forfeit_winner_id not in teams or payload.scores or not payload.note.strip():
            raise HTTPException(422, "弃权需选择本场晋级队、填写原因且不填写虚构比分")
        winner, method = payload.forfeit_winner_id, "forfeit"
    else:
        wins = [0, 0]
        for a, b in payload.scores:
            if max(wins) >= policy["wins_required"]:
                raise HTTPException(422, "比赛已决出胜负，不能继续增加局数")
            high, low = max(a, b), min(a, b)
            if policy.get("win_by_two"):
                valid = ((high == 21 and low <= 19) or (22 <= high <= 29 and high - low == 2) or
                         (high == 30 and low in (28, 29)))
                if not valid:
                    raise HTTPException(422, "决赛每局21分；20平后须领先2分，29平先到30分赢")
            elif high != policy["points"] or a == b:
                raise HTTPException(422, f"每局一方必须恰好 {policy['points']} 分，另一方低于该分；不加分")
            wins[0 if a > b else 1] += 1
        if max(wins) != policy["wins_required"]:
            raise HTTPException(422, f"须完整录入赛果，先赢 {policy['wins_required']} 局获胜")
        winner, method = teams[0 if wins[0] > wins[1] else 1], "played"
    scores = [list(s) for s in payload.scores]
    note = payload.note.strip()
    previous = results.get(node)
    if previous and (previous.scores, previous.winner_id, previous.method, previous.note) == (scores, winner, method, note):
        return  
    if draw.version != payload.version:
        raise HTTPException(409, "对阵已更新，请刷新核对后再录入")
    if group_stage.is_group(draw.seeds):
        affected = group_stage.downstream(nodes, node)
    else:
        affected = set()
        parent = node // 2
        while parent:
            affected.add(parent)
            parent //= 2
    for later in affected:
        if later in results or courts.has_started(db, draw.id, later):
            raise HTTPException(409, "后续比赛已开赛或已有赛果，不能改动前轮结果，请联系管理员核对")
    if previous and not note:
        raise HTTPException(422, "更正赛果必须填写原因")
    if previous and group_stage.is_group(draw.seeds) and item["stage"] == "group":
        seeds = deepcopy(draw.seeds)
        seeds["tie_breaks"].pop(item["group"], None)
        if group_stage.is_three_group(seeds) and draw.category == "women":
            seeds["qualification_ties"] = {}
        draw.seeds = seeds
    courts.finish(db, draw.id, node, method, previous)
    before = {"scores": previous.scores, "winner_id": previous.winner_id, "method": previous.method, "note": previous.note} if previous else None
    record = previous or MatchResult(draw_id=draw.id, node=node)
    record.scores, record.winner_id, record.method, record.note = scores, winner, method, note
    record.updated_by, record.updated_at = user.id, datetime.now()
    db.add(record)
    draw.version += 1
    audit(db, user, "correct_result" if previous else "match_result", draw_id=draw.id, node=node,
          before=before, after={"scores": scores, "winner_id": winner, "method": method, "note": note})
    db.flush()
    replay(draw, {r.node: r for r in db.query(MatchResult).filter_by(draw_id=draw.id)})
