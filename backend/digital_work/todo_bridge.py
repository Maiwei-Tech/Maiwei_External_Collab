"""数字化流程 → 统一待办；调用方持有需求行锁，待办与业务在同一事务提交。"""
from datetime import datetime, time
from hashlib import sha256
import json

from auth.models import User
from digital_work import flow
from digital_work.models import Attachment
from todo.models import Todo, TodoDispatch

SOURCE = 'system:digital_work'


def pending_tasks(row):
    """与工作台主流程和协作分工口径一致；同一需求同一人只保留一个动作。"""
    uid, stage, action = flow.task_state(row)
    tasks = {}
    development = row.owner_id is not None and (
        row.status in {'planned', 'developing'} or
        (row.status == 'returned' and row.return_target == 'developer'))
    if uid:
        phase = 'development' if development else stage
        tasks[uid] = (phase, stage, action, '')
    if development:
        for member in row.developers:
            if member.user_id == row.owner_id:
                tasks[member.user_id] = ('development', stage, action, member.responsibility)
            elif not member.completed_at:
                tasks[member.user_id] = ('collaboration', '待完成分工', '完成本人分工并提交交付说明', member.responsibility)
    return tasks


def sync(row, db, *, silent=False):
    """只暂存，不提交/发送。新接收人或新一轮动作创建，改期/记录工时只更新快照。"""
    tasks = pending_tasks(row)
    active = db.query(TodoDispatch).join(Todo).filter(
        TodoDispatch.source_key == SOURCE,
        TodoDispatch.external_id.startswith(f'dw:{row.id}:'),
        Todo.status == 'pending').all()
    people = {u.id: u for u in db.query(User).filter(User.id.in_(tasks), User.is_active.is_(True)).all()}
    names = dict(db.query(User.id, User.full_name).filter(User.id.in_(
        {uid for uid in [row.requester_id, row.owner_id, *tasks, *(m.user_id for m in row.developers)] if uid})).all())
    attachments = db.query(Attachment.filename).filter(Attachment.demand_id == row.id).order_by(Attachment.id).all()
    current = {}
    created = []
    for dispatch in active:
        task = tasks.get(dispatch.assignee_id)
        signature = sha256(json.dumps([task[0], task[3]], ensure_ascii=False).encode()).hexdigest() if task else None
        if (dispatch.assignee_id in people and dispatch.request_hash == signature
                and dispatch.assignee_id not in current):
            current[dispatch.assignee_id] = dispatch
        else:
            dispatch.todo.status = 'done'
            dispatch.todo.completed_at = datetime.now()
            dispatch.todo.description = (dispatch.todo.description or '') + '\n本轮待办已结束；需求可能已转交、完成或取消，请以工作台最新状态为准。'
    for uid, (phase, stage, action, responsibility) in tasks.items():
        if uid not in people:
            continue
        title = f'{stage} · DW-{row.id} · {row.title}'[:200]
        lines = [f'当前动作：{action}', f'需求人：{names.get(row.requester_id) or "待确认"}｜开发主负责人：{names.get(row.owner_id) or "待分配"}']
        if responsibility:
            lines.append(f'我的分工：{responsibility}')
        if phase in {'development', 'collaboration'}:
            lines += ['请与需求人对接业务场景、输入输出、样例数据和验收标准。',
                      '请开发人在告知参会人后开启录音，会后回填沟通结论、录音链接和待确认事项。']
            if len(row.developers) > 1:
                lines.append('开发分工：\n' + '\n'.join(f'{names.get(m.user_id) or m.user_id}：{m.responsibility}' for m in row.developers))
        if attachments:
            lines.append('需求附件（到工作台查看）：\n' + '\n'.join(filename for (filename,) in attachments))
        lines.append('请在数字化工作台办理；此处状态自动跟随流程，不能手动勾选完成。')
        dispatch = current.get(uid)
        if dispatch is None:
            todo = Todo(user_id=uid, status='pending', title=title)
            db.add(todo)
            dispatch = TodoDispatch(todo=todo, assignee=people[uid], source_key=SOURCE,
                source_name='数字化工作台', external_id=f'dw:{row.id}:v:{row.version}:u:{uid}',
                title=title, request_hash=sha256(json.dumps([phase, responsibility], ensure_ascii=False).encode()).hexdigest(),
                source_url=f'/#/digital-work/index?demand={row.id}',
                notification_status='skipped' if silent else 'pending',
                notification_error='存量待办静默接入，未补发飞书' if silent else None,
                created_at=datetime.now())
            db.add(dispatch)
            created.append(dispatch)
        dispatch.title = dispatch.todo.title = title
        dispatch.todo.description = '\n'.join(lines)
        dispatch.todo.priority = 'high' if row.priority in {'high', 'urgent'} else 'low' if row.priority == 'low' else 'normal'
        dispatch.todo.due_at = datetime.combine(row.due_date, time(23, 59)) if row.due_date else None
    db.flush()
    return created


def commit(row, operator, db, messages=None, *, silent=False):
    """提交后发送；分配对接消息中已有待办的人员只收到一张标准待办卡。"""
    from digital_work import notifications
    dispatches = sync(row, db, silent=silent)
    if silent:
        dispatches = []
    by_user = {dispatch.assignee_id: dispatch for dispatch in dispatches}
    outbound = list(messages or [])
    for message in outbound:
        person = message['person']
        dispatch = by_user.pop(person.id, None) if person else None
        if dispatch:
            message['dispatch_id'] = dispatch.id
    
    for dispatch in by_user.values():
        outbound.append({'person': dispatch.assignee, 'role': '当前处理人',
                         'dispatch_id': dispatch.id, 'portal_created': True})
    db.commit()
    if outbound:
        return notifications.deliver(row, operator, outbound, db)
    return None
