"""供其他服务调用的标准待办接口，与用户登录认证完全分离。"""
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from database import get_db
from todo import attachments, cards
from todo.access import active_recipient
from todo.dispatch import create_dispatch, dispatch_query, result
from todo.integration_auth import authenticate, ServiceClient
from todo.models import TodoAttachment, TodoDispatch
from todo.schemas import AttachmentOut, DispatchInput, DispatchOut, RetryNotification

router = APIRouter(prefix='/api/todo-integrations', tags=['待办服务接入'])


def own_dispatch(db, client, dispatch_id):
    row = dispatch_query(db).filter(TodoDispatch.id == dispatch_id,
                                    TodoDispatch.source_key == client.source_key).first()
    if row is None:
        raise HTTPException(404, '服务待办不存在')
    client.check_recipient(row.assignee_id)
    return row


@router.post('/tasks', response_model=DispatchOut, responses={201: {'model': DispatchOut, 'description': '首次创建成功'}})
def push(payload: DispatchInput, response: Response, db: Session = Depends(get_db),
         client: ServiceClient = Depends(authenticate)):
    person = active_recipient(payload, db)
    client.check_recipient(person.id)
    try:
        row, created = create_dispatch(db, payload, person, client.source_key, client.name)
    except HTTPException:
        db.rollback()
        raise
    row = cards.deliver(db, row.id)
    response.status_code = 201 if created else 200
    return result(row, created)


@router.get('/tasks/{dispatch_id}', response_model=DispatchOut)
def get_task(dispatch_id: int, db: Session = Depends(get_db), client: ServiceClient = Depends(authenticate)):
    return result(own_dispatch(db, client, dispatch_id))


@router.post('/tasks/{dispatch_id}/retry-notification', response_model=DispatchOut)
def retry_notice(dispatch_id: int, payload: RetryNotification, db: Session = Depends(get_db),
                 client: ServiceClient = Depends(authenticate)):
    row = own_dispatch(db, client, dispatch_id)
    return result(cards.retry(db, row, payload.confirm_resend))


@router.post('/attachments', response_model=AttachmentOut)
async def upload_attachment(file: UploadFile = File(...), db: Session = Depends(get_db),
                            client: ServiceClient = Depends(authenticate)):
    try:
        return await attachments.upload(db, file, client.source_key)
    except HTTPException:
        db.rollback()
        raise


@router.get('/attachments/{attachment_id}')
def download_attachment(attachment_id: str, preview: bool = False, db: Session = Depends(get_db),
                        client: ServiceClient = Depends(authenticate)):
    row = db.get(TodoAttachment, attachment_id)
    if row is None or row.owner_key != client.source_key:
        raise HTTPException(404, '附件不存在')
    if row.todo_id:
        dispatch = db.query(TodoDispatch).filter_by(todo_id=row.todo_id, source_key=client.source_key).first()
        if not dispatch:
            raise HTTPException(404, '附件不存在')
        client.check_recipient(dispatch.assignee_id)
    return attachments.download(row, preview)


@router.delete('/attachments/{attachment_id}')
def delete_staged_attachment(attachment_id: str, db: Session = Depends(get_db), client: ServiceClient = Depends(authenticate)):
    row = db.get(TodoAttachment, attachment_id)
    if row is None or row.owner_key != client.source_key or row.todo_id is not None:
        raise HTTPException(404, '暂存附件不存在')
    db.delete(row)
    db.commit()
    return {'success': True}
