"""Shared courts and server-enforced recovery time for both categories."""
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from math import ceil

from fastapi import HTTPException

from badminton import brackets
from badminton.models import CourtMatch, Draw, MatchResult

COURT_COUNT = 4
REST_MINUTES = 15
LOCAL_ZONE = timezone(timedelta(hours=8))


def now():
    return datetime.now(LOCAL_ZONE).replace(tzinfo=None)


def stamp(value):
    return value.replace(tzinfo=LOCAL_ZONE).isoformat() if value else None


def sessions(db):
    return db.query(CourtMatch).join(Draw).filter(Draw.tournament_id == 1).all()


def overview(db, draws):
    moment = now()
    records = sessions(db)
    by_match = {(r.draw_id, r.node): r for r in records}
    active = [r for r in records if r.finished_at is None]
    busy_teams = {team for r in active for team in r.team_ids}
    rests = {}
    for r in records:
        if r.finished_at:
            for team in r.team_ids:
                rests[team] = max(rests.get(team, r.finished_at), r.finished_at)
    
    
    results = {(r.draw_id, r.node): r for r in db.query(MatchResult).join(Draw).filter(Draw.tournament_id == 1)}
    queue = {"mixed": [], "women": []}
    for draw in draws:
        for match in draw["matches"]:
            record = by_match.get((draw["id"], match["node"]))
            result = results.get((draw["id"], match["node"]))
            if result and result.method == "played" and not record:
                for team in match["teams"]:
                    if team:
                        rests[team] = max(rests.get(team, result.updated_at), result.updated_at)
    for draw in draws:
        for match in draw["matches"]:
            record = by_match.get((draw["id"], match["node"]))
            ends = [rests[t] for t in match["teams"] if t in rests]
            rest_until = max(ends) + timedelta(minutes=REST_MINUTES) if ends else None
            remaining = max(0, ceil((rest_until - moment).total_seconds())) if rest_until else 0
            status = match["state"]
            if status == "ready":
                if record and record.finished_at is None:
                    status = "playing"
                elif remaining:
                    status = "resting"
                elif busy_teams.intersection(match["teams"]):
                    status = "busy"
                else:
                    status = "available"
                if status != "playing":
                    queue[draw["category"]].append((draw, match))
            match["timing"] = {
                "status": status, "court": record.court if record else None,
                "started_at": stamp(record.started_at) if record else None,
                "finished_at": stamp(record.finished_at) if record else None,
                "rest_until": stamp(rest_until), "remaining_seconds": remaining,
                "can_start": status == "available" and len(active) < COURT_COUNT,
            }
    for rows in queue.values():
        rows.sort(key=lambda pair: (pair[1]["rule"]["round"],
                                  pair[1]["node"] if pair[1].get("stage") == "group" else -pair[1]["node"]))
    ordered = [pair for row in zip_longest(queue["mixed"], queue["women"]) for pair in row if pair]
    
    
    ordered.sort(key=lambda pair: (pair[1]["timing"]["status"] != "available", pair[1]["rule"]["round"]))
    return {
        "server_time": stamp(moment), "court_count": COURT_COUNT, "rest_minutes": REST_MINUTES,
        "courts": [{"number": number, "match": next((
            {"draw_id": r.draw_id, "node": r.node} for r in active if r.court == number
        ), None)} for number in range(1, COURT_COUNT + 1)],
        "queue": [{"draw_id": d["id"], "node": m["node"]} for d, m in ordered],
    }


def start(db, user, draw_id, node, payload):
    from badminton.service import audit, event

    event(db, lock=True)
    draw = db.query(Draw).filter_by(id=draw_id, tournament_id=1).populate_existing().first()
    if not draw:
        raise HTTPException(404, "对阵不存在")
    previous = db.query(CourtMatch).filter_by(draw_id=draw_id, node=node).first()
    if previous:
        if previous.court == payload.court:
            return
        raise HTTPException(409, "本场已登记开赛，不可重复安排场地")
    if draw.version != payload.version:
        raise HTTPException(409, "对阵已更新，请刷新核对后开赛")
    draws = brackets.list_draws(db)
    schedule = overview(db, draws)
    match = next((m for d in draws if d["id"] == draw_id for m in d["matches"] if m["node"] == node), None)
    if not match or match["state"] != "ready":
        raise HTTPException(409, "本场尚未确定双方、已经结束或为轮空，不可开赛")
    if match["timing"]["remaining_seconds"]:
        raise HTTPException(409, f"双方尚未休息满 {REST_MINUTES} 分钟，最早 {match['timing']['rest_until'][11:19]} 开赛")
    if match["timing"]["status"] != "available":
        raise HTTPException(409, "队员仍在其他比赛中，不可同时上场")
    if schedule["courts"][payload.court - 1]["match"]:
        raise HTTPException(409, "该场地正在比赛，请选择空闲场地")
    started = now()
    db.add(CourtMatch(draw_id=draw_id, node=node, court=payload.court,
                     team_ids=match["teams"], started_at=started, started_by=user.id))
    draw.version += 1
    audit(db, user, "start_match", draw_id=draw_id, node=node, court=payload.court, started_at=stamp(started))
    db.flush()


def finish(db, draw_id, node, method, previous):
    record = db.query(CourtMatch).filter_by(draw_id=draw_id, node=node).first()
    if not record and method == "played" and (previous is None or previous.method != "played"):
        raise HTTPException(409, "请先选择场地并确认开赛，再登记完赛比分")
    if not record and previous and previous.method == "played" and method == "forfeit":
        raise HTTPException(409, "旧赛果没有场地计时记录，不可改为弃权并清除休息依据")
    if record and record.finished_at is None:
        record.finished_at = now()


def has_started(db, draw_id, node):
    return db.query(CourtMatch.id).filter_by(draw_id=draw_id, node=node).first() is not None
