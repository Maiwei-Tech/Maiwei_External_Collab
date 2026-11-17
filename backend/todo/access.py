"""人工指派按组织管理范围校验；不借用 BI 的跨部门可见权限。"""
from fastapi import HTTPException
from auth.models import Department, User
from auth.utils import is_admin
from todo.models import Todo


def require_manual_todo(row):
    if row.workflow:
        if row.workflow['module'] == 'supply_chain_reference':
            raise HTTPException(409, '这是类似产品复核待办，请进入复核页明确审批，不能用勾选完成代替批准')
        if row.workflow['module'] == 'monthly_targets':
            raise HTTPException(409, '这是月度目标确认待办，请进入月度目标确认并反馈；状态和附件由业务流程维护')
        raise HTTPException(409, '这是数字化流程待办，请到数字化工作台办理；状态和附件由业务流程维护')


def assignment_users(user, db):
    query = db.query(User).filter(User.is_active.is_(True), User.id != user.id)
    if not is_admin(user):
        departments = db.query(Department).all()
        managed = {d.id for d in departments if user.id in (d.head_user_ids or [])}
        if not managed:
            return []
        while True:
            children = {d.id for d in departments if d.parent_id in managed}
            if children <= managed:
                break
            managed.update(children)
        query = query.filter(User.departments.any(Department.id.in_(managed)))
    return query.order_by(User.full_name, User.id).all()


def active_recipient(payload, db):
    query = db.query(User).filter(User.is_active.is_(True))
    if payload.assignee_user_id is not None:
        query = query.filter(User.id == payload.assignee_user_id)
    else:
        query = query.filter(User.username == payload.assignee_username)
    person = query.first()
    if person is None:
        raise HTTPException(422, '接收人不存在或已停用，请使用门户用户 ID 或精确登录账号')
    return person


def readable_todo(todo_id, user, db):
    row = db.get(Todo, todo_id)
    if row and row.user_id == user.id:
        return row
    if row and row.dispatch and row.dispatch.created_by_id == user.id:
        if row.user_id in {person.id for person in assignment_users(user, db)}:
            return row
    raise HTTPException(404, '待办不存在或无权访问')
