"""Fill unregistered employees after the deadline; never rearrange existing teams."""
from datetime import datetime
from random import SystemRandom
from uuid import uuid4
from types import SimpleNamespace

from fastapi import HTTPException

from badminton import brackets, timing
from badminton.models import Entry, Pairing, StaffRegistration, Team


def remaining(record):
    return [p for p in record.candidates if str(p["id"]) not in record.exclusions]


def counts_and_issues(record):
    people = remaining(record)
    men = sum(p["sex"] == "male" for p in people)
    women = len(people) - men
    issues = []
    if men > women:
        issues.append(f"剩余男生 {men} 人、女生 {women} 人，混双还缺 {men - women} 名女生")
    elif (women - men) % 2:
        issues.append(f"配成 {men} 组混双后还剩 {women - men} 名女生，女双人数为单数")
    return men, women, issues


def public(db, can_manage=False):
    record = db.get(Pairing, 1)
    if record is None:
        return {"state": "legacy_draw" if brackets.locked(db) else "pending", "team_ids": []}
    men, women, issues = counts_and_issues(record)
    result = {"state": "completed" if record.completed_at else "needs_coordination",
              "men": men, "women": women, "issues": [] if record.completed_at else issues,
              "team_ids": record.team_ids,
              "completed_at": record.completed_at.isoformat() if record.completed_at else None}
    if can_manage:
        result["candidates"] = record.candidates
        result["exclusions"] = record.exclusions
    return result


def require_deadline():
    if not timing.registration_expired():
        raise HTTPException(409, "报名截止后才可随机补配搭档及抽签对手")


def run(db, user, version=None):
    from badminton import service

    current = service.event(db, lock=True)
    require_deadline()
    record = db.get(Pairing, 1)
    
    if record and record.completed_at:
        return
    if brackets.locked(db):
        raise HTTPException(409, "已公布对阵的赛事不再补配或重组队伍")
    if version is not None and current.version != version:
        raise HTTPException(409, "名单已更新，请刷新核对后操作")
    if record is None:
        occupied = {e.user_id for e in db.query(Entry).filter_by(tournament_id=1)}
        occupied.update(s.user_id for s in db.query(StaffRegistration).filter_by(tournament_id=1, cancelled_at=None))
        occupied.update(m["id"] for t in db.query(Team).filter_by(tournament_id=1, cancelled_at=None) for m in t.members)
        available = [u for u in service.roster(db) if u.id not in occupied]
        if any(u.full_name.strip() == service.CONFIRMED_ADDITIONAL_MALE and u.id not in current.male_user_ids
               for u in available):
            raise HTTPException(409, "请管理员先将已确认的演示人员042补入本届赛事男生名单，再执行截止补配")
        record = Pairing(tournament_id=1, candidates=[
            {"id": u.id, "name": u.full_name, "sex": service.sex(current, u.id)}
            for u in available
        ], exclusions={}, team_ids=[])
        db.add(record)
        db.flush()
        service.audit(db, user, "pairing_snapshot", candidates=record.candidates)
    if any(p["name"].strip() == service.CONFIRMED_ADDITIONAL_MALE and
           (p["id"] not in current.male_user_ids or p["sex"] != "male") for p in remaining(record)):
        raise HTTPException(409, "请管理员先确认演示人员042的本届赛事男生身份，再执行截止补配")
    current.registration_open = False
    current.version += 1
    occupied = {entry.user_id for entry in db.query(Entry).filter_by(tournament_id=1)}
    occupied.update(m.get("id") for t in db.query(Team).filter_by(tournament_id=1, cancelled_at=None) for m in t.members)
    occupied.update(s.user_id for s in db.query(StaffRegistration).filter_by(tournament_id=1, cancelled_at=None))
    people = [p for p in remaining(record) if p["id"] not in occupied]
    _, _, issues = counts_and_issues(SimpleNamespace(candidates=people, exclusions={}))
    if issues:
        service.audit(db, user, "pairing_waiting", issues=issues)
        return

    eligible = {u.id for u in service.roster(db)}
    if any(p["id"] not in eligible for p in people):
        raise HTTPException(409, "补配名单有人已离职或没有部门，请先协调并更新其参与状态")
    men = [p for p in people if p["sex"] == "male"]
    women = [p for p in people if p["sex"] == "female"]
    random = SystemRandom()
    random.shuffle(men)
    random.shuffle(women)
    groups = [("mixed", [man, women[i]]) for i, man in enumerate(men)]
    groups += [("women", women[i:i + 2]) for i in range(len(men), len(women), 2)]
    
    team_ids = list(record.team_ids or [])
    for category, members in groups:
        team = Team(tournament_id=1, category=category, members=members,
                    created_by=user.id, request_id=str(uuid4()))
        db.add(team)
        db.flush()
        db.add_all(Entry(tournament_id=1, team_id=team.id, user_id=m["id"]) for m in members)
        team_ids.append(team.id)
        service.audit(db, user, "auto_pair_team", team_id=team.id, category=category, members=members)
    record.team_ids, record.completed_at = team_ids, datetime.now()
    service.audit(db, user, "pairing_complete", team_ids=team_ids, exclusions=record.exclusions)


def coordinate(db, user, user_id, payload):
    from badminton import service

    current = service.event(db, lock=True)
    require_deadline()
    record = db.get(Pairing, 1)
    if record is None or record.completed_at or brackets.locked(db):
        raise HTTPException(409, "只有待协调名单可以调整，已配对的队伍不会重新分配")
    if current.version != payload.version:
        raise HTTPException(409, "名单已更新，请刷新核对后操作")
    if not any(p["id"] == user_id for p in record.candidates):
        raise HTTPException(404, "此员工不在截止补配名单中")
    exclusions = dict(record.exclusions)
    if payload.participating:
        exclusions.pop(str(user_id), None)
    else:
        exclusions[str(user_id)] = {"reason": payload.reason.strip(), "actor_id": user.id,
                                    "at": datetime.now().isoformat()}
    record.exclusions = exclusions
    current.version += 1
    service.audit(db, user, "pairing_coordinate", user_id=user_id, participating=payload.participating,
                  reason=payload.reason.strip())


def require_completed(db):
    require_deadline()
    if brackets.locked(db):
        return
    record = db.get(Pairing, 1)
    if record is None or not record.completed_at:
        raise HTTPException(409, "请先完成未报名员工的补配；人数不足须由管理员协调后再抽签对手")
