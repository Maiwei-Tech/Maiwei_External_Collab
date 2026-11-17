"""登录用户的指派、附件和精确待办入口。个人CRUD仍由原router按owner校验。"""
from typing import Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from todo import attachments, cards
from todo.access import active_recipient, assignment_users, readable_todo, require_manual_todo
from todo.dispatch import create_dispatch, dispatch_query, result
from todo.models import Todo, TodoAttachment, TodoDispatch
from todo.schemas import AttachmentOut, DispatchInput, DispatchOut, RetryNotification, TodoOut

router = APIRouter(prefix='/api/todos', tags=['待办指派与附件'])


@router.get('/assignment-options')
def options(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    people = assignment_users(user, db)
    return {'can_assign': bool(people), 'users': [
        {'id': person.id, 'name': person.full_name or person.username,
         'departments': [dept.name for dept in person.departments]} for person in people]}


@router.get('/assignments', response_model=list[DispatchOut])
def assigned(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    allowed = [person.id for person in assignment_users(user, db)]
    rows = dispatch_query(db).filter(TodoDispatch.created_by_id == user.id,
        TodoDispatch.assignee_id.in_(allowed)).order_by(TodoDispatch.id.desc()).limit(200).all()
    return [result(row) for row in rows]


@router.post('/assignments', response_model=DispatchOut)
def assign(payload: DispatchInput, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    person = active_recipient(payload, db)
    if person.id not in {p.id for p in assignment_users(user, db)}:
        raise HTTPException(403, '仅组长可向所负责部门及下级部门指派，管理员可向全员指派')
    try:
        row, created = create_dispatch(db, payload, person, f'user:{user.id}', user.full_name or user.username, user.id)
    except HTTPException:
        db.rollback()
        raise
    row = cards.deliver(db, row.id)
    return result(row, created)


@router.post('/dispatches/{dispatch_id}/retry-notification', response_model=DispatchOut)
def retry_notice(dispatch_id: int, payload: RetryNotification, db: Session = Depends(get_db),
                 user: User = Depends(get_current_active_user)):
    row = db.get(TodoDispatch, dispatch_id)
    if not row:
        raise HTTPException(404, '指派记录不存在')
    if row.assignee_id != user.id:
        if row.created_by_id != user.id or row.assignee_id not in {p.id for p in assignment_users(user, db)}:
            raise HTTPException(404, '指派记录不存在')
    if row.source_key == 'system:monthly_targets':
        raise HTTPException(409, '月度目标确认仅使用门户待办，不发送外部通知')
    return result(cards.retry(db, row, payload.confirm_resend))


@router.post('/attachments', response_model=AttachmentOut)
async def upload_attachment(file: UploadFile = File(...), todo_id: Optional[int] = Form(None),
                            db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    todo = None
    if todo_id is not None:
        todo = db.query(Todo).filter_by(id=todo_id, user_id=user.id).with_for_update().first()
        if not todo:
            raise HTTPException(404, '待办不存在')
        require_manual_todo(todo)
    try:
        return await attachments.upload(db, file, f'user:{user.id}', todo)
    except HTTPException:
        db.rollback()
        raise


@router.get('/attachments/{attachment_id}')
def download_attachment(attachment_id: str, preview: bool = False, db: Session = Depends(get_db),
                        user: User = Depends(get_current_active_user)):
    row = db.get(TodoAttachment, attachment_id)
    if not row:
        raise HTTPException(404, '附件不存在')
    if row.todo_id:
        readable_todo(row.todo_id, user, db)
    elif row.owner_key != f'user:{user.id}':
        raise HTTPException(404, '附件不存在')
    return attachments.download(row, preview)


@router.delete('/attachments/{attachment_id}')
def delete_attachment(attachment_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    row = db.get(TodoAttachment, attachment_id)
    if not row or (row.todo_id is None and row.owner_key != f'user:{user.id}'):
        raise HTTPException(404, '附件不存在')
    if row.todo_id and db.query(Todo).filter_by(id=row.todo_id, user_id=user.id).first() is None:
        raise HTTPException(404, '附件不存在')
    if row.todo_id:
        require_manual_todo(db.get(Todo, row.todo_id))
    db.delete(row)
    db.commit()
    return {'success': True}



@router.get('/{todo_id:int}', response_model=TodoOut)
def detail(todo_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    row = db.query(Todo).filter_by(id=todo_id, user_id=user.id).first()
    if not row:
        raise HTTPException(404, '待办不存在')
    return row
