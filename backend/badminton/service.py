"""First company doubles event. Sex assignments apply only to this tournament."""
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import inspect

from auth.models import Department, User
from auth.utils import is_admin
from badminton.models import Audit, BRACKET_TABLES, COURT_TABLES, Entry, TABLES, Team, Tournament
from badminton import brackets, courts, pairing, timing
from badminton.models import PAIRING_TABLES, STAFF_TABLES, Pairing, StaffRegistration

MALE_NAMES = ("演示人员014", "演示人员052", "演示人员035", "演示人员049", "演示人员044", "演示人员002", "演示人员038", "演示人员032", "演示人员034", "演示人员026", "演示人员006", "演示人员042")
CONFIRMED_ADDITIONAL_MALE = "演示人员042"

ACCOUNT_ALIASES = {"演示人员035": "demo_technical"}
TITLE = "迈为科技第一届羽毛球赛"
CATEGORIES = {"mixed": "混双", "women": "女双"}
STAFF_ROLES = {"logistics": "后勤", "referee": "小裁判"}
STAFF_CAPACITIES = {"logistics": 8, "referee": 4}


def require_schema(db):
    inspector = inspect(db.connection())
    if any(not inspector.has_table(t.name) for t in (*TABLES, *BRACKET_TABLES, *COURT_TABLES, *STAFF_TABLES, *PAIRING_TABLES)):
        raise HTTPException(503, "羽毛球赛事尚未部署完成，请先执行数据库迁移 118 / 119 / 120 / 121 / 123")


def event(db, lock=False, *, allow_finished=False):
    query = db.query(Tournament).filter_by(id=1)
    if lock:
        query = query.populate_existing().with_for_update()
    result = query.first()
    if result is None:
        raise HTTPException(409, "赛事尚未创建，请联系管理员")
    if lock and not allow_finished and completion(db):
        raise HTTPException(409, "赛事已结束，报名、抽签和赛果录入通道已关闭")
    return result


def completion(db):
    record = db.query(Audit).filter_by(tournament_id=1, action="finish_tournament").order_by(Audit.id.desc()).first()
    return record.detail if record else None


def finish_tournament(db, user, payload):
    """Record organizer-confirmed podiums without inventing individual match scores."""
    if not is_admin(user):
        raise HTTPException(403, "仅管理员可以结束赛事")
    current = event(db, lock=True, allow_finished=True)
    podium_ids = {category: list(getattr(payload, category)) for category in CATEGORIES}
    previous = completion(db)
    if previous:
        if {category: [row["team_id"] for row in previous["podium"][category]]
                for category in CATEGORIES} != podium_ids:
            raise HTTPException(409, "赛事已结束，不能覆盖已公布名次")
        return previous
    if current.version != payload.version:
        raise HTTPException(409, "赛事状态已更新，请刷新后操作")
    ids = [uid for rows in podium_ids.values() for uid in rows]
    if any(len(rows) != 3 for rows in podium_ids.values()) or len(set(ids)) != 6:
        raise HTTPException(422, "女双、混双各须三支不同的获奖队伍")
    teams = {team.id: team for team in db.query(Team).filter_by(tournament_id=1, cancelled_at=None)}
    podium = {}
    for category, team_ids in podium_ids.items():
        podium[category] = []
        for rank, team_id in enumerate(team_ids, 1):
            team = teams.get(team_id)
            if team is None or team.category != category or len(team.members) != 2:
                raise HTTPException(422, "获奖队伍不存在、已取消或项目不符")
            members = []
            for member in team.members:
                person = db.get(User, member["id"]) if member.get("id") else None
                members.append({"id": member.get("id"), "name": person.full_name if person else member["name"]})
            podium[category].append({"rank": rank, "team_id": team_id, "members": members})
    result = {"finished_at": timing.now().isoformat(), "match_date": timing.MATCH_DATE.isoformat(),
              "source": "organizer_confirmed", "reason": payload.reason, "podium": podium}
    current.registration_open = False
    current.version += 1
    audit(db, user, "finish_tournament", **result)
    db.flush()
    return result


def roster(db):
    return db.query(User).filter(User.is_active.is_(True), User.departments.any()).order_by(User.full_name, User.id).all()


def male_roster(users):
    ids, missing = [], []
    for name in MALE_NAMES:
        alias = ACCOUNT_ALIASES.get(name)
        matches = [u for u in users if u.full_name.strip() == name or (
            alias and (u.username.casefold() == alias or u.full_name.strip().casefold() == alias)
        )]
        if len(matches) > 1:
            raise HTTPException(409, f"{name} 匹配到多个员工账号，请先核对")
        if not matches:
            missing.append(name)
        else:
            ids.append(matches[0].id)
    return sorted(set(ids)), missing


def audit(db, user, action, **detail):
    db.add(Audit(tournament_id=1, actor_id=user.id, action=action, detail=detail))


def initialise(db, user):
    current = db.get(Tournament, 1)
    if current:
        return current
    ids, missing = male_roster(roster(db))
    if missing:
        raise HTTPException(409, "男生名单尚未完整匹配，暂不开通报名：" + "、".join(missing))
    current = Tournament(id=1, title=TITLE, male_user_ids=ids, unmatched_male_names=[], created_by=user.id)
    db.add(current)
    db.flush()
    audit(db, user, "create_tournament", male_user_ids=ids)
    return current


def sex(tournament, user_id):
    return "male" if user_id in tournament.male_user_ids else "female"


def roster_confirmation(db, current, users=None):
    """Read-only status for the one organizer-confirmed addition to this event."""
    users = roster(db) if users is None else users
    matches = [person for person in users if person.full_name.strip() == CONFIRMED_ADDITIONAL_MALE]
    status = {"needed": True, "can_confirm": False, "names": [CONFIRMED_ADDITIONAL_MALE], "message": ""}
    if len(matches) != 1:
        status["message"] = ("演示人员042匹配到多个在职员工账号，请先核对" if matches else
                             "未找到姓名为演示人员042的在职且已分配部门员工，请先核对")
        return status
    employee = matches[0]
    record = db.get(Pairing, 1)
    pending_change = record is not None and any(
        row["id"] == employee.id and row["sex"] != "male" for row in record.candidates)
    status["needed"] = (employee.id not in current.male_user_ids or pending_change or
                        CONFIRMED_ADDITIONAL_MALE in current.unmatched_male_names)
    if not status["needed"]:
        status["message"] = "演示人员042已在本届赛事男生名单中"
        return status
    if brackets.locked(db):
        status["message"] = "签表已经发布，不能修改本届赛事身份或重新分组"
    elif record is not None and record.completed_at:
        status["message"] = "截止补配已经完成，不能修改已冻结的参赛身份，请先联系组织者核对既有队伍"
    elif any(member["id"] == employee.id and (team.category != "mixed" or member.get("sex") != "male")
             for team in db.query(Team).filter_by(tournament_id=1, cancelled_at=None)
             for member in team.members):
        status["message"] = "演示人员042已在有效队伍中按女生身份报名，请先按现有规则处理原队伍，不能直接改队"
    else:
        status["can_confirm"] = True
        status["message"] = "仅将演示人员042补入本届赛事男生名单，并同步尚未完成补配的已有候选身份；不改人事资料或既有队伍"
    return status


def confirm_roster(db, user, payload):
    current = event(db, lock=True)
    users = roster(db)
    status = roster_confirmation(db, current, users)
    if not status["needed"]:
        return  
    if current.version != payload.version:
        raise HTTPException(409, "赛事状态已更新，请刷新后确认名单")
    if not status["can_confirm"]:
        raise HTTPException(409, status["message"])
    employee = next(person for person in users if person.full_name.strip() == CONFIRMED_ADDITIONAL_MALE)
    before = list(current.male_user_ids)
    current.male_user_ids = sorted(set(before) | {employee.id})
    current.unmatched_male_names = [name for name in current.unmatched_male_names if name != CONFIRMED_ADDITIONAL_MALE]
    record = db.get(Pairing, 1)
    changed_candidates = []
    if record is not None:
        changed_candidates = [row["id"] for row in record.candidates if row["id"] == employee.id and row["sex"] != "male"]
        record.candidates = [{**row, "sex": "male"} if row["id"] == employee.id else dict(row)
                             for row in record.candidates]
    current.version += 1
    audit(db, user, "confirm_male_roster", confirmed_name=CONFIRMED_ADDITIONAL_MALE,
          user_id=employee.id, before=before, after=current.male_user_ids,
          updated_pairing_candidate_ids=changed_candidates)
    db.flush()


def public_team(team, user, tournament):
    return {"id": team.id, "category": team.category, "members": team.members,
            "created_at": team.created_at.isoformat(), "cancelled_at": team.cancelled_at.isoformat() if team.cancelled_at else None,
            "can_cancel": not team.cancelled_at and not timing.registration_expired() and (is_admin(user) or (
                tournament.registration_open and user.id in [m["id"] for m in team.members]))}


def _unregistered(db, current, users, teams, entered, staff):
    
    
    departments = db.query(Department.id, Department.name, Department.parent_id).all()
    warehouse_ids = {d.id for d in departments if d.name == "演示业务组06"}
    children = {}
    for department in departments:
        children.setdefault(department.parent_id, []).append(department.id)
    pending = list(warehouse_ids)
    while pending:
        for department_id in children.get(pending.pop(), []):
            if department_id not in warehouse_ids:
                warehouse_ids.add(department_id)
                pending.append(department_id)

    active_team_ids = {team.id for team in teams}
    registered = {uid for uid, team_id in entered.items() if team_id in active_team_ids}
    registered.update(member["id"] for team in teams for member in team.members)
    registered.update(signup.user_id for signup in staff)
    return [{"id": employee.id, "name": employee.full_name, "sex": sex(current, employee.id),
             "departments": sorted(department.name for department in employee.departments)}
            for employee in users if employee.id not in registered and
            not warehouse_ids.intersection(employee.department_ids)]


def overview(db, user):
    current = db.get(Tournament, 1)
    if current is None:
        return {"configured": False, "can_manage": is_admin(user), "title": TITLE, "timing": timing.overview()}
    finished = completion(db)
    teams = db.query(Team).filter_by(tournament_id=1, cancelled_at=None).order_by(Team.id).all()
    entered = {entry.user_id: entry.team_id for entry in db.query(Entry).filter_by(tournament_id=1)}
    staff = db.query(StaffRegistration).filter_by(tournament_id=1, cancelled_at=None).order_by(StaffRegistration.id).all()
    staff_roles = {s.user_id: s.role for s in staff}
    draws = brackets.list_draws(db)
    schedule = courts.overview(db, draws)
    public_teams = [public_team(t, user, current) for t in teams]
    pairing_status = pairing.public(db, is_admin(user))
    for team in public_teams:
        team["source"] = ("organizer_confirmed" if any(m.get("external") for m in team["members"]) else
                          "automatic" if team["id"] in pairing_status["team_ids"] else "self_selected")
    if draws or finished:
        for team in public_teams:
            team["can_cancel"] = False
    users = roster(db)
    data = {
        "configured": True, "title": current.title, "can_manage": is_admin(user) and not bool(finished),
        "status": "finished" if finished else "active", "completion": finished,
        "registration_open": current.registration_open and not finished and not timing.registration_expired(), "version": current.version,
        "timing": timing.overview(),
        "viewer_id": user.id,
        "participants": [{"id": u.id, "name": u.full_name, "sex": sex(current, u.id), "team_id": entered.get(u.id), "staff_role": staff_roles.get(u.id)} for u in users],
        "staff": [public_staff(s, user, current) for s in staff],
        "staff_capacities": STAFF_CAPACITIES, "pairing": pairing_status,
        "teams": public_teams, "draws": draws, "draw_locked": bool(draws), "schedule": schedule,
    }
    if finished:
        data["timing"]["match_date_tentative"] = False
        for signup in data["staff"]:
            signup["can_cancel"] = False
        for draw in draws:
            for match in draw["matches"]:
                match["timing"]["can_start"] = False
    if data["can_manage"]:
        data["unregistered"] = _unregistered(db, current, users, teams, entered, staff)
        data["roster_confirmation"] = roster_confirmation(db, current, users)
    return data


def register(db, user, payload):
    current = event(db, lock=True)
    previous = db.query(Team).filter_by(request_id=str(payload.request_id)).first()
    if previous:
        if (previous.created_by != user.id or previous.category != payload.category or
                {m["id"] for m in previous.members} != {user.id, payload.partner_id}):
            raise HTTPException(409, "此提交编号已用于其他报名")
        if previous.cancelled_at:
            raise HTTPException(409, "原报名已取消，请重新选择搭档报名")
        return public_team(previous, user, current)
    timing.require_registration_time()
    if not current.registration_open:
        raise HTTPException(409, "报名已关闭")
    if user.id == payload.partner_id:
        raise HTTPException(422, "必须选择另一位员工作为搭档")
    users = {u.id: u for u in roster(db)}
    if user.id not in users or payload.partner_id not in users:
        raise HTTPException(422, "双方必须是在职且已分配部门的员工")
    selected = [users[user.id], users[payload.partner_id]]
    if any(person.full_name.strip() == CONFIRMED_ADDITIONAL_MALE and person.id not in current.male_user_ids
           for person in selected):
        raise HTTPException(409, "请管理员先将已确认的演示人员042补入本届赛事男生名单，再为本人组队")
    staff = db.query(StaffRegistration).filter(
        StaffRegistration.tournament_id == 1, StaffRegistration.cancelled_at.is_(None),
        StaffRegistration.user_id.in_([u.id for u in selected]),
    ).first()
    if staff:
        raise HTTPException(409, f"{users[staff.user_id].full_name} 已报名{STAFF_ROLES[staff.role]}，参赛、后勤、小裁判不能兼任")
    genders = sorted(sex(current, u.id) for u in selected)
    expected = ["female", "male"] if payload.category == "mixed" else ["female", "female"]
    if genders != expected:
        raise HTTPException(422, "混双必须一男一女" if payload.category == "mixed" else "女双必须是两名女生")
    occupied = db.query(Entry).filter(Entry.tournament_id == 1, Entry.user_id.in_([u.id for u in selected])).first()
    if occupied:
        raise HTTPException(409, f"{users[occupied.user_id].full_name} 已报名，每人只能参加一个项目、一支队伍")
    team = Team(tournament_id=1, category=payload.category, created_by=user.id,
                request_id=str(payload.request_id), members=[{"id": u.id, "name": u.full_name, "sex": sex(current, u.id)} for u in selected])
    db.add(team)
    db.flush()
    db.add_all([Entry(tournament_id=1, team_id=team.id, user_id=u.id) for u in selected])
    audit(db, user, "register", team_id=team.id, category=team.category, members=team.members)
    return public_team(team, user, current)


def cancel(db, user, team_id):
    current = event(db, lock=True)
    team = db.query(Team).filter_by(tournament_id=1, id=team_id).first()
    if team is None:
        raise HTTPException(404, "报名队伍不存在")
    if not is_admin(user) and user.id not in [m["id"] for m in team.members]:
        raise HTTPException(403, "只能取消自己的队伍")
    if team.cancelled_at:
        return
    timing.require_registration_time()
    if brackets.locked(db):
        raise HTTPException(409, "抽签后名单已锁定，请在对阵中登记弃权，不可取消报名")
    if not current.registration_open and not is_admin(user):
        raise HTTPException(409, "报名已关闭，请联系管理员调整")
    team.cancelled_at, team.cancelled_by = datetime.now(), user.id
    db.query(Entry).filter_by(team_id=team.id).delete(synchronize_session=False)
    audit(db, user, "cancel", team_id=team.id, members=team.members)


def public_staff(signup, user, tournament):
    return {"id": signup.id, "user_id": signup.user_id, "name": signup.name,
            "role": signup.role, "created_at": signup.created_at.isoformat(),
            "can_cancel": not signup.cancelled_at and tournament.registration_open and not timing.registration_expired() and
            (signup.user_id == user.id or is_admin(user))}


def register_staff(db, user, payload):
    
    current = event(db, lock=True)
    if not payload.accepted_notice:
        raise HTTPException(422, "请先阅读并同意岗位职责和报名须知")
    previous = db.query(StaffRegistration).filter_by(request_id=str(payload.request_id)).first()
    if previous:
        if previous.user_id != user.id or previous.role != payload.role:
            raise HTTPException(409, "此提交编号已用于其他报名")
        if previous.cancelled_at:
            raise HTTPException(409, "原岗位报名已取消，请重新报名")
        return public_staff(previous, user, current)
    timing.require_registration_time()
    if not current.registration_open or brackets.locked(db):
        raise HTTPException(409, "报名已关闭")
    employee = next((u for u in roster(db) if u.id == user.id), None)
    if employee is None:
        raise HTTPException(422, "报名人必须是在职且已分配部门的员工")
    if db.query(Entry).filter_by(tournament_id=1, user_id=user.id).first():
        raise HTTPException(409, "你已报名参赛，参赛、后勤、小裁判不能兼任")
    active = db.query(StaffRegistration).filter_by(tournament_id=1, cancelled_at=None)
    if active.filter_by(user_id=user.id).first():
        raise HTTPException(409, "你已报名工作人员，后勤和小裁判只能选择一个")
    capacity = STAFF_CAPACITIES[payload.role]
    if active.filter_by(role=payload.role).count() >= capacity:
        raise HTTPException(409, f"{STAFF_ROLES[payload.role]}已满 {capacity} 人，请选择其他岗位或等待名额释放")
    signup = StaffRegistration(tournament_id=1, user_id=user.id, active_user_id=user.id,
                               name=employee.full_name, role=payload.role, request_id=str(payload.request_id))
    db.add(signup)
    db.flush()
    audit(db, user, "register_staff", staff_id=signup.id, role=signup.role, name=signup.name,
          accepted_notice=True, notice_version="2026-09-21")
    return public_staff(signup, user, current)


def cancel_staff(db, user, signup_id):
    current = event(db, lock=True)
    signup = db.query(StaffRegistration).filter_by(tournament_id=1, id=signup_id).first()
    if signup is None:
        raise HTTPException(404, "岗位报名不存在")
    if signup.user_id != user.id and not is_admin(user):
        raise HTTPException(403, "只能取消自己的岗位报名")
    if signup.cancelled_at:
        return
    timing.require_registration_time()
    if not current.registration_open or brackets.locked(db):
        raise HTTPException(409, "报名已关闭，工作人员名单已锁定，请联系组织者")
    signup.cancelled_at, signup.cancelled_by = datetime.now(), user.id
    signup.active_user_id = None
    audit(db, user, "cancel_staff", staff_id=signup.id, role=signup.role, name=signup.name)
