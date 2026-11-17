"""Organizer-confirmed mixed team with an external female guest, before the draw."""
from datetime import datetime

from fastapi import HTTPException

from badminton import brackets, pairing, service
from badminton.models import Entry, Pairing, StaffRegistration, Team


def register(db, user, payload):
    tournament = service.event(db, lock=True)
    previous = db.query(Team).filter_by(request_id=str(payload.request_id)).first()
    if previous:
        if (previous.created_by != user.id or previous.cancelled_at or
                previous.members[0]["id"] != payload.employee_id or
                previous.members[1].get("external") is not True or
                previous.members[1]["name"] != payload.guest_name):
            raise HTTPException(409, "此操作编号已有其他登记结果，请刷新核对")
        return previous
    if brackets.locked(db):
        raise HTTPException(409, "签表已发布，不能增补或重组队伍")
    if tournament.version != payload.version:
        raise HTTPException(409, "赛事名单已更新，请刷新后操作")
    employee = next((u for u in service.roster(db) if u.id == payload.employee_id), None)
    if employee is None or service.sex(tournament, employee.id) != "male":
        raise HTTPException(422, "外部女选手须与本届名单中的在职男选手组成混双")
    if (db.query(Entry).filter_by(tournament_id=1, user_id=employee.id).first() or
            db.query(StaffRegistration).filter_by(tournament_id=1, user_id=employee.id, cancelled_at=None).first() or
            any(m.get("id") == employee.id for t in db.query(Team).filter_by(tournament_id=1, cancelled_at=None) for m in t.members)):
        raise HTTPException(409, "此员工已报名参赛或工作人员，不能重复占用名额")
    if any(m.get("external") and m["name"] == payload.guest_name
           for t in db.query(Team).filter_by(tournament_id=1, cancelled_at=None) for m in t.members):
        raise HTTPException(409, "同名外部选手已登记，请先核对本人及已有队伍")
    members = [{"id": employee.id, "name": employee.full_name, "sex": "male"},
               {"id": None, "name": payload.guest_name, "sex": "female", "external": True}]
    team = Team(tournament_id=1, category="mixed", members=members, created_by=user.id,
                request_id=str(payload.request_id))
    db.add(team)
    db.flush()
    db.add(Entry(tournament_id=1, team_id=team.id, user_id=employee.id))
    record = db.get(Pairing, 1)
    restored = None
    if record:
        exclusions = dict(record.exclusions)
        restored = exclusions.pop(str(employee.id), None)
        record.exclusions = exclusions
        occupied = {e.user_id for e in db.query(Entry).filter_by(tournament_id=1)}
        if not record.completed_at and not any(p["id"] not in occupied for p in pairing.remaining(record)):
            record.completed_at = datetime.now()
    tournament.version += 1
    service.audit(db, user, "guest_team", team_id=team.id, members=members,
                  reason=payload.reason, restored_exclusion=restored)
    db.flush()
    return team
