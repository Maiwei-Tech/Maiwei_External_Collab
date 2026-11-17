"""Read-only weekly shortfall snapshots and current recipient identity checks."""
from datetime import date, timedelta
import re

from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from auth.models import Department, User, user_departments
from auth.users import _normalize_phone
from ops_opening import progress_data, service
from ops_opening.access import OpeningAccess, PUHUO_GROUPS
from ops_opening.models import OpeningActiveDay, OpeningPlanItem

MAX_ACCOUNT_ROWS = 10000
LEARNING_DEPARTMENT_ID = 49
LEARNING_LEADER_ID = 67
LEARNING_LEADER_NAME = "演示人员018"


def _current_routes(db):
    
    with db.no_autoflush:
        departments = db.execute(select(Department.id, Department.name, Department.parent_id,
                                        Department.head_user_ids)).mappings().all()
        users = {u["id"]: u for u in db.execute(
            select(User.id, User.full_name, User.is_active)).mappings().all()}
        memberships = db.execute(select(user_departments.c.user_id,
                                        user_departments.c.department_id)).all()
    roots = [d["id"] for d in departments if d["name"] == "亚马逊铺货项目部" and d["parent_id"] is None]
    if len(roots) != 1:
        raise ValueError("铺货项目部组织身份待核实")
    groups = {d["id"]: d for d in departments
              if d["parent_id"] == roots[0] and d["name"] in PUHUO_GROUPS}
    learning = next((d for d in departments if d["id"] == LEARNING_DEPARTMENT_ID
                     and d["name"] == "学习小组" and d["parent_id"] == roots[0]), None)
    if learning is not None:
        groups[learning["id"]] = learning
    routes = {}
    for gid, group in groups.items():
        is_learning = learning is not None and gid == learning["id"]
        member_departments = {gid}
        
        if not is_learning:
            while True:
                children = {d["id"] for d in departments if d["parent_id"] in member_departments}
                if children.issubset(member_departments):
                    break
                member_departments.update(children)
        if is_learning:
            person = users.get(LEARNING_LEADER_ID)
            leaders = [person] if person and person["is_active"] and person["full_name"] == LEARNING_LEADER_NAME else []
        else:
            head_ids = group["head_user_ids"] or []
            leaders = [users[uid] for uid in sorted(set(head_ids))
                       if uid in users and users[uid]["is_active"]]
        routes[gid] = {"name": group["name"], "leaders": leaders,
                       "members": {uid for uid, did in memberships if did in member_departments and uid in users}}
    return routes


def build_reports(db, week_start):
    """Build one snapshot per current team/head, without writes or outbound calls."""
    if not isinstance(week_start, date) or week_start.weekday() != 0:
        raise ValueError("周开始日期必须为周一")
    week_end = week_start + timedelta(days=6)
    if week_end >= service.now().date():
        raise ValueError("只能统计已经结束的完整周")
    try:
        routes = _current_routes(db)
        with db.no_autoflush:
            assignments = db.execute(select(OpeningActiveDay.employee_id, OpeningPlanItem.target_count)
                                     .join(OpeningPlanItem, OpeningPlanItem.id == OpeningActiveDay.item_id).where(
                                         OpeningActiveDay.work_date >= week_start,
                                         OpeningActiveDay.work_date <= week_end)).all()
    except (ValueError, SQLAlchemyError):
        return {"reports": [], "problems": ["运营组组织或已发布任务读取失败，未生成提醒"]}
    
    assigned = {uid for uid, _ in assignments}
    routed = set().union(*(r["members"] for r in routes.values()))
    unrouted = {uid for uid, target in assignments if target is not None and uid not in routed}
    problems = [f"{len(unrouted)}名已安排员工的提醒归属待核实，已跳过"] if unrouted else []
    allowed = assigned.intersection(routed)
    if not allowed:
        return {"reports": [], "problems": problems}
    access = OpeningAccess(0, "周提醒统计", False, False, allowed)
    data = progress_data.build_progress(db, access, week_start, employee_ids=allowed)
    unavailable = False
    if data["penalty_status"] == "unavailable":
        problems.append("逾期补开数据暂不可用，未生成提醒")
        unavailable = True
    if data["source"]["status"] == "unavailable":
        problems.append("开品源记录暂不可用，未生成提醒")
        unavailable = True
    if unavailable:
        return {"reports": [], "problems": problems}
    reports = []
    queried_at = data["source"].get("queried_at") or service.now().isoformat()
    for gid, route in sorted(routes.items()):
        rows, unknown = [], []
        for person in data["rows"]:
            if person["id"] not in route["members"]:
                continue
            identity = {"employee_id": person["id"], "employee_name": person["name"]}
            target, completed = person["target_total"], person["source_total"]
            if target is None or completed is None:
                reason = "本周目标未安排" if target is None else "源记录姓名匹配待核实"
                unknown.append({**identity, "reason": reason})
            elif target > completed:
                rows.append({**identity, "target": target, "completed": completed, "shortfall": target - completed})
        if unknown:
            problems.append(f"{route['name']}{len(unknown)}人数据待核实，未按未完成计入")
        if not rows:
            continue
        if not route["leaders"]:
            problems.append(f"{route['name']}没有已确认的在职提醒收件人，已跳过")
            continue
        rows.sort(key=lambda r: (-r["shortfall"], r["employee_id"]))
        unknown.sort(key=lambda r: r["employee_id"])
        for leader in route["leaders"]:
            reports.append({"department_id": gid, "department_name": route["name"],
                            "leader_id": leader["id"], "leader_name": leader["full_name"],
                            "week_start": week_start.isoformat(), "week_end": week_end.isoformat(),
                            "rows": rows, "unknown": unknown, "queried_at": queried_at})
    return {"reports": reports, "problems": problems}


def validate_report_route(db, report):
    """Recheck current organization only, immediately before sending a frozen snapshot."""
    try:
        route = _current_routes(db).get(report["department_id"])
        if route is None or route["name"] != report["department_name"]:
            raise ValueError("提醒部门已变化，请核对组织后重新处理")
        if not any(u["id"] == report["leader_id"] and u["full_name"] == report["leader_name"]
                   for u in route["leaders"]):
            raise ValueError("提醒收件人已不再是有效组长，请核对组织后重新处理")
        members = {r["employee_id"] for r in report["rows"] + report["unknown"]}
        if not members.issubset(route["members"]):
            raise ValueError("提醒中的员工组织归属已变化，请核对后重新处理")
    except SQLAlchemyError:
        raise ValueError("提醒组织身份暂时无法核验") from None


def _account_engine():
    from db_url import build_board_db_url
    return create_engine(build_board_db_url(charset=True), poolclass=NullPool,
                         connect_args={"connect_timeout": 5, "read_timeout": 5, "write_timeout": 5})


def resolve_recipient(db, leader_id):
    """Resolve a fresh, unique current phone-to-Feishu account; never use the global cache."""
    try:
        with db.no_autoflush:
            active = db.execute(select(User.id, User.phone, User.username).where(
                User.is_active.is_(True)).limit(MAX_ACCOUNT_ROWS + 1)).mappings().all()
    except SQLAlchemyError:
        raise ValueError("收件人通讯录暂时无法核验") from None
    if len(active) > MAX_ACCOUNT_ROWS:
        raise ValueError("收件人通讯录超过核验范围")
    person = next((u for u in active if u["id"] == leader_id), None)
    if person is None:
        raise ValueError("提醒收件人不存在或已离职")
    phone = _normalize_phone(person["phone"] or person["username"] or "")
    if not re.fullmatch(r"1[0-9]{10}", phone):
        raise ValueError("提醒收件人缺少有效手机号")
    if sum(_normalize_phone(u["phone"] or u["username"] or "") == phone for u in active) != 1:
        raise ValueError("提醒收件人的通讯录身份不唯一")
    engine = None
    try:
        engine = _account_engine()
        with engine.connect() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            accounts = conn.execute(text("""SELECT /*+ MAX_EXECUTION_TIME(5000) */
                    `用户 ID` AS feishu_uid, `联系手机` AS phone FROM user_ids
                    WHERE `账号状态` = '正常' LIMIT :max_rows"""),
                                    {"max_rows": MAX_ACCOUNT_ROWS + 1}).mappings().all()
    except Exception:
        raise ValueError("飞书通讯录暂时无法核验") from None
    finally:
        if engine is not None:
            engine.dispose()
    if len(accounts) > MAX_ACCOUNT_ROWS:
        raise ValueError("飞书通讯录超过核验范围")
    matches = [a for a in accounts if _normalize_phone(a["phone"] or "") == phone]
    if len(matches) != 1 or not str(matches[0]["feishu_uid"] or "").strip():
        raise ValueError("提醒收件人未匹配到唯一的正常飞书账号")
    return str(matches[0]["feishu_uid"]).strip()
