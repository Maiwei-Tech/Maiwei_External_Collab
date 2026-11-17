"""messages.router — 站内定向消息 API。

管理端(/api/messages*):require_menu("admin_center") —— 能进「管理」菜单即可发(admin 永通过)。
用户端(/api/me/messages*):登录即可,看自己收到的消息 + 标记已读 + 弹窗。

与公告(portal)完全独立:不 import、不复用公告的表/接口/组件。
"""
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import or_, func
from sqlalchemy.orm import Session

from database import get_db
from auth.models import User, Department
from auth.dependencies import get_current_active_user
from portal.menu_access import require_menu

from messages.models import Message, MessageRead
from messages.schemas import (
    AiGenerationNotification,
    MessageCreate, MessageUpdate, MessageOut,
    MessageReadsOut, MessageReadUser, MyMessageOut,
    NoticeSummaryOut,
)
from prompt_gen.jobs import JOB_DRAWDEV_FULL, drawdev_engine_clause, drawdev_job_engine
from prompt_gen.models import PromptGenJob
from shipping.notifications import build_shipping_notifications
from todo.notifications import build_todo_notifications

router = APIRouter(prefix="/api", tags=["站内消息"])


_admin_dep = require_menu("admin_center")






def _target_users(db: Session, msg: Message) -> List[User]:
    """该消息的应收人群 = 在职用户 ∩ 定向范围。"""
    q = db.query(User).filter(User.is_active == True)  # noqa: E712
    if msg.recipient_type == "all":
        return q.order_by(User.id.asc()).all()
    ids = list(msg.recipient_ids or [])
    if not ids:
        return []
    if msg.recipient_type == "user":
        return q.filter(User.id.in_(ids)).order_by(User.id.asc()).all()
    if msg.recipient_type == "dept":
        return q.filter(User.departments.any(Department.id.in_(ids))).order_by(User.id.asc()).all()
    return []


def _user_matches(msg: Message, user_id: int, user_dept_ids: List[int]) -> bool:
    """单个用户是否在该消息的定向范围内(用户端可见性判定)。"""
    if msg.recipient_type == "all":
        return True
    ids = list(msg.recipient_ids or [])
    if msg.recipient_type == "user":
        return user_id in ids
    if msg.recipient_type == "dept":
        return any(d in ids for d in user_dept_ids)
    return False


def _visible_messages_for(db: Session, user: User) -> List[Message]:
    """当前用户可见(已发布 + 过定时门控 + 命中定向)的全部消息,新→旧。"""
    rows = (
        db.query(Message)
        .filter(Message.is_active == True)  # noqa: E712
        .filter(or_(Message.publish_at.is_(None), Message.publish_at <= func.now()))
        .order_by(Message.id.desc())
        .all()
    )
    dept_ids = user.department_ids
    return [m for m in rows if _user_matches(m, user.id, dept_ids)]


def _unread_for(db: Session, user: User) -> List[Message]:
    visible = _visible_messages_for(db, user)
    read_ids = {
        r.message_id
        for r in db.query(MessageRead.message_id).filter(MessageRead.user_id == user.id).all()
    }
    return [m for m in visible if m.id not in read_ids]





def _build_feishu_post(msg: Message) -> dict:
    lines = [ln.strip() for ln in (msg.content or "").split("\n") if ln.strip()]
    content = []
    for ln in lines:
        if ln[:1] in ("-", "•", "·"):
            content.append([{"tag": "md", "text": "• " + ln.lstrip("-•· ").strip()}])
        else:
            content.append([{"tag": "md", "text": ln}])
    if not content:
        content = [[{"tag": "md", "text": msg.title}]]
    return {"title": f"📢 {msg.title}", "content": content}


def _push_feishu(db: Session, msg: Message) -> dict:
    """给应收人群推飞书(best-effort);写 feishu_pushed_at 防重复推。"""
    from feishu.service import send_post
    from feishu.user_map import get_feishu_uid

    
    
    msg.feishu_pushed_at = datetime.now()
    db.commit()

    payload = _build_feishu_post(msg)
    targets = _target_users(db, msg)
    sent, skipped, failed = 0, 0, 0
    for u in targets:
        uid = get_feishu_uid(u.username or "")
        if not uid:
            skipped += 1
            continue
        try:
            res = send_post(uid, payload, receive_id_type="user_id")
            if res.get("ok"):
                sent += 1
            else:
                failed += 1
        except Exception:
            failed += 1
    return {"sent": sent, "skipped_no_uid": skipped, "failed": failed, "total": len(targets)}


def _is_live(msg: Message) -> bool:
    """是否「已发布且已到点」(立即推飞书的前提)。"""
    return bool(msg.is_active) and (msg.publish_at is None or msg.publish_at <= datetime.now())


def _push_feishu_async(msg_id: int) -> None:
    """后台任务:用独立 session 给应收人群推飞书。

    飞书逐人发送对全员可能要几十秒,放后台跑,避免阻塞请求导致前端 timeout。
    """
    import database
    SessionLocal = database.SessionLocal  
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        msg = db.query(Message).get(msg_id)
        if msg and msg.push_feishu and _is_live(msg) and not msg.feishu_pushed_at:
            _push_feishu(db, msg)
    except Exception:
        pass
    finally:
        db.close()





@router.get("/messages", response_model=List[MessageOut])
def list_messages(db: Session = Depends(get_db), user: User = Depends(_admin_dep)):
    return db.query(Message).order_by(Message.id.desc()).all()


@router.post("/messages", response_model=MessageOut)
def create_message(
    payload: MessageCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(_admin_dep),
):
    msg = Message(**payload.model_dump(), sender_id=user.id)
    db.add(msg)
    db.commit()
    db.refresh(msg)
    
    
    if msg.push_feishu and _is_live(msg) and not msg.feishu_pushed_at:
        background_tasks.add_task(_push_feishu_async, msg.id)
    return msg


@router.put("/messages/{msg_id}", response_model=MessageOut)
def update_message(msg_id: int, payload: MessageUpdate, db: Session = Depends(get_db), user: User = Depends(_admin_dep)):
    msg = db.query(Message).get(msg_id)
    if not msg:
        raise HTTPException(404, "消息不存在")
    for k, v in payload.model_dump().items():
        setattr(msg, k, v)
    db.commit()
    db.refresh(msg)
    return msg


@router.delete("/messages/{msg_id}")
def delete_message(msg_id: int, db: Session = Depends(get_db), user: User = Depends(_admin_dep)):
    msg = db.query(Message).get(msg_id)
    if not msg:
        raise HTTPException(404, "消息不存在")
    db.delete(msg)
    db.commit()
    return {"success": True}


@router.get("/messages/{msg_id}/reads", response_model=MessageReadsOut)
def message_reads(msg_id: int, db: Session = Depends(get_db), user: User = Depends(_admin_dep)):
    """某条消息的已读/未读名单。基准=应收人群(在职 ∩ 定向),read+unread=total。"""
    msg = db.query(Message).get(msg_id)
    if not msg:
        raise HTTPException(404, "消息不存在")
    targets = _target_users(db, msg)
    read_map = {
        r.user_id: r.read_at
        for r in db.query(MessageRead).filter(MessageRead.message_id == msg_id).all()
    }
    read_list, unread_list = [], []
    for u in targets:
        item = MessageReadUser(user_id=u.id, username=u.username, full_name=u.full_name,
                               read_at=read_map.get(u.id))
        (read_list if u.id in read_map else unread_list).append(item)
    read_list.sort(key=lambda x: x.read_at or datetime.min, reverse=True)
    return MessageReadsOut(
        message_id=msg_id, total=len(targets),
        read_count=len(read_list), unread_count=len(unread_list),
        read=read_list, unread=unread_list,
    )


@router.post("/messages/{msg_id}/push-feishu")
def push_message_feishu(
    msg_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(_admin_dep),
):
    """手动补推飞书(定时消息到点后、或想重推时用)。后台推送,立即返回。"""
    msg = db.query(Message).get(msg_id)
    if not msg:
        raise HTTPException(404, "消息不存在")
    if not _is_live(msg):
        raise HTTPException(400, "消息未发布或定时未到点,暂不能推送")
    
    msg.feishu_pushed_at = None
    db.commit()
    background_tasks.add_task(_push_feishu_async, msg.id)
    return {"success": True, "started": True}





def _to_my(db: Session, msg: Message, is_read: bool = False) -> MyMessageOut:
    sender_name = None
    if msg.sender_id:
        s = db.query(User).get(msg.sender_id)
        sender_name = s.full_name if s else None
    return MyMessageOut(id=msg.id, title=msg.title, content=msg.content,
                        popup=bool(msg.popup), is_read=is_read,
                        sender_name=sender_name, created_at=msg.created_at)


def _to_my_fast(msg: Message, is_read: bool, sender_name: Optional[str]) -> MyMessageOut:
    return MyMessageOut(
        id=msg.id,
        title=msg.title,
        content=msg.content,
        popup=bool(msg.popup),
        is_read=is_read,
        sender_name=sender_name,
        created_at=msg.created_at,
    )


def _sender_names(db: Session, messages: List[Message]) -> dict[int, str]:
    sender_ids = sorted({m.sender_id for m in messages if m.sender_id})
    if not sender_ids:
        return {}
    return {
        uid: name
        for uid, name in db.query(User.id, User.full_name).filter(User.id.in_(sender_ids)).all()
    }


def _message_notice_parts(db: Session, user: User):
    visible = _visible_messages_for(db, user)
    read_ids = {
        r.message_id
        for r in db.query(MessageRead.message_id).filter(MessageRead.user_id == user.id).all()
    }
    popup_msg = next((m for m in visible if m.id not in read_ids and m.popup), None)
    top = visible[:30]
    sender_source = list(top)
    if popup_msg and all(m.id != popup_msg.id for m in sender_source):
        sender_source.append(popup_msg)
    names = _sender_names(db, sender_source)
    messages = [
        _to_my_fast(m, m.id in read_ids, names.get(m.sender_id))
        for m in top
    ]
    popup = (
        _to_my_fast(popup_msg, False, names.get(popup_msg.sender_id))
        if popup_msg
        else None
    )
    unread_count = sum(1 for m in visible if m.id not in read_ids)
    return messages, unread_count, popup


def _shipping_notice_parts(db: Session, user: User):
    from portal.router import get_user_visible_menu_keys

    if "shipping" not in get_user_visible_menu_keys(user, db):
        return []
    return build_shipping_notifications(db, user)


def _ai_generation_notice_parts(db: Session, user: User):
    base = db.query(PromptGenJob).filter(
        PromptGenJob.job_type == JOB_DRAWDEV_FULL,
        PromptGenJob.requested_by_id == int(user.id),
        PromptGenJob.status.in_(["succeeded", "failed"]),
        PromptGenJob.notification_read_at.is_(None),
    )
    unread_count = base.count()
    
    unread_vnext = (
        base.filter(
            drawdev_engine_clause(PromptGenJob.input_snapshot_json, "vnext")
        ).count()
        if unread_count
        else 0
    )
    rows = (
        base.order_by(PromptGenJob.finished_at.desc(), PromptGenJob.id.desc())
        .limit(30)
        .all()
    )
    return [
        AiGenerationNotification(
            job_id=int(row.id),
            title=row.display_name or "套图直出任务",
            engine=drawdev_job_engine(row),
            status=row.status,
            outcome=row.outcome or "",
            images_ok=int(row.images_ok or 0),
            images_total=int(row.images_total or 0),
            error_message=row.error_message or "",
            finished_at=row.finished_at,
        )
        for row in rows
    ], unread_count, unread_vnext


def build_notice_summary(db: Session, user: User) -> NoticeSummaryOut:
    messages, unread_count, popup = _message_notice_parts(db, user)
    ai_notifications, ai_unread, ai_unread_vnext = _ai_generation_notice_parts(db, user)
    return NoticeSummaryOut(
        todos=build_todo_notifications(db, user),
        messages=messages,
        message_unread=unread_count,
        popup_message=popup,
        shipping_notifications=_shipping_notice_parts(db, user),
        ai_generation_notifications=ai_notifications,
        ai_generation_unread=ai_unread,
        ai_generation_unread_vnext=ai_unread_vnext,
    )


@router.get("/me/messages", response_model=List[MyMessageOut])
def my_messages(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    """当前用户可见的最近消息(历史,含已读),新→旧,最多 30 条 —— 铃铛「消息」tab 用。"""
    messages, _unread_count, _popup = _message_notice_parts(db, user)
    return messages


@router.get("/me/messages/unread-count")
def my_unread_count(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    _messages, unread_count, _popup = _message_notice_parts(db, user)
    return {"count": unread_count}


@router.get("/me/messages/popup", response_model=Optional[MyMessageOut])
def my_popup_message(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    """最新一条「未读且 popup=true」的消息;无则 null。进门户弹窗用。"""
    _messages, _unread_count, popup = _message_notice_parts(db, user)
    return popup


@router.get("/me/notice-summary", response_model=NoticeSummaryOut)
def my_notice_summary(db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    return build_notice_summary(db, user)


@router.post("/me/messages/{msg_id}/read")
def mark_message_read(msg_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_active_user)):
    """标记当前用户已读(幂等)。"""
    exists = (
        db.query(MessageRead)
        .filter(MessageRead.user_id == user.id, MessageRead.message_id == msg_id)
        .first()
    )
    if not exists:
        db.add(MessageRead(user_id=user.id, message_id=msg_id))
        db.commit()
    return {"success": True}
