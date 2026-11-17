import logging
from typing import List

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from pydantic import ValidationError
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from auth.dependencies import get_current_active_user, require_admin
from auth.models import User
from database import get_db

from .images import read_images
from .models import SUGGESTION_STATUSES, Suggestion, SuggestionAttachment
from .notify import push_new_suggestion
from .schemas import SuggestionAdminUpdate, SuggestionCreate, SuggestionOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/suggestions", tags=["匿名建议"])


_BOARD_LIMIT = 500


@router.get("", response_model=List[SuggestionOut])
def list_suggestions(
    _: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """公开看板:全体登录员工可见。返回最新 N 条。"""
    return (
        db.query(Suggestion)
        .order_by(Suggestion.created_at.desc(), Suggestion.id.desc())
        .limit(_BOARD_LIMIT)
        .all()
    )


@router.post("", response_model=SuggestionOut, status_code=201)
def create_suggestion(
    background: BackgroundTasks,
    payload: SuggestionCreate,
    _: User = Depends(get_current_active_user),  
    db: Session = Depends(get_db),
):
    """匿名提交(纯 JSON,无附件)。前端走 `/submit`,这条留给既有调用方。

    **刻意不写入任何提交人身份**(见 models.Suggestion 匿名不变量):拿到的 User
    只用于准入,绝不落库。
    """
    row = _insert(db, payload)
    db.commit()
    db.refresh(row)
    _push_card(background, row)
    return row


def _insert(db: Session, payload: SuggestionCreate) -> Suggestion:
    """建行但不 commit。**拿到的 User 绝不传进来** —— 匿名不变量的落点。"""
    content = payload.content.strip()
    if len(content) < 5:
        raise HTTPException(422, "建议内容太短")
    category = (payload.category or "").strip() or None
    row = Suggestion(content=content, category=category, status="待处理", upvotes=0)
    db.add(row)
    return row


def _push_card(background: BackgroundTasks, row: Suggestion,
               images: List[bytes] = ()) -> None:
    """发卡挂后台:响应之后才跑,失败只记日志,提交照常 201。

    两个提交端点都走这里 —— 否则从旧 JSON 端点进来的建议会静默不通知,
    而「新增的建议发群」本来就不该分是哪个端点建的。

    数据在这里就打包成纯值传进去,后台任务不碰数据库:省掉一个 session,
    也不用担心行在发卡途中被 admin 删掉。
    """
    background.add_task(
        push_new_suggestion,
        suggestion_id=row.id,
        category=row.category,
        content=row.content,
        created_at=row.created_at.strftime("%Y-%m-%d %H:%M") if row.created_at else "",
        images=list(images),
    )


@router.post("/submit", response_model=SuggestionOut, status_code=201)
async def submit_suggestion(
    background: BackgroundTasks,
    payload: str = Form(...),
    files: List[UploadFile] = File(default=[]),
    _: User = Depends(get_current_active_user),  
    db: Session = Depends(get_db),
):
    """带图的匿名提交(multipart)。无图时也走这条。

    🔴 **路径必须留在 `/api/suggestions` 前缀下。** log_viewer/middleware.py 靠
       `method == "POST" and path.startswith("/api/suggestions")` 抹掉访问日志里的
       `user=`。换成 `/api/uploads` 之类会让 app.log 留下
       `POST /api/uploads user=37` 紧跟 `POST /api/suggestions user=-`,
       admin 用日志页一搜就把匿名作者对出来 —— 而数据库所有列依然干干净净。

    🔴 **一次性提交,不是两步上传**,同样是为了只留一条日志行。

    图片经 `images.read_images` 重编码(顺带剥掉 EXIF/GPS),原始文件名整个丢弃。
    """
    try:
        data = SuggestionCreate.model_validate_json(payload)
    except ValidationError:
        raise HTTPException(422, "建议内容格式不正确")

    images = await read_images(files)

    row = _insert(db, data)
    
    
    for idx, img in enumerate(images, start=1):
        row.attachments.append(
            SuggestionAttachment(
                position=idx,
                content=img.content,
                thumb=img.thumb,
                width=img.width,
                height=img.height,
                size=img.size,
            )
        )
    db.commit()
    db.refresh(row)
    _push_card(background, row, [img.content for img in images])
    return row


@router.get("/{sid}/attachments/{aid}")
def get_attachment(
    sid: int,
    aid: int,
    size: str = Query("thumb", pattern="^(thumb|full)$"),
    _: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """回读一张附件图。**登录才能看** —— 刻意不落 `backend/static/`。

    那个 mount 上没有任何 auth 中间件(main.py 的 add_middleware 只有
    CORS / GZip / SlidingRefresh / ImpersonationGuard / RequestLog),
    approval / shipping / exam 的附件因此等于匿名可下载。匿名投诉的截图
    不该是这种东西。

    代价:`<img src>` 不带 JWT 会 401,前端必须 blob fetch + objectURL。
    """
    row = (
        db.query(SuggestionAttachment)
        .filter(
            SuggestionAttachment.id == aid,
            SuggestionAttachment.suggestion_id == sid,
        )
        .first()
    )
    if not row:
        raise HTTPException(404, "附件不存在")
    buf = row.content if size == "full" else row.thumb
    return Response(
        content=buf,
        media_type="image/jpeg",
        headers={
            
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{sid}/upvote", response_model=SuggestionOut)
def upvote_suggestion(
    sid: int,
    _: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """点赞 +1。为保持完全匿名,**不记录投票人**;前端用 localStorage 软去重防重复点。"""
    row = db.query(Suggestion).filter(Suggestion.id == sid).first()
    if not row:
        raise HTTPException(404, "建议不存在")
    row.upvotes = (row.upvotes or 0) + 1
    db.commit()
    db.refresh(row)
    return row


@router.patch("/{sid}", response_model=SuggestionOut)
def admin_update_suggestion(
    sid: int,
    payload: SuggestionAdminUpdate,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理员:改处理状态 / 写公开回复。"""
    row = db.query(Suggestion).filter(Suggestion.id == sid).first()
    if not row:
        raise HTTPException(404, "建议不存在")
    if payload.status is not None:
        if payload.status not in SUGGESTION_STATUSES:
            raise HTTPException(422, f"非法状态:{payload.status}")
        row.status = payload.status
    if payload.admin_reply is not None:
        reply = payload.admin_reply.strip()
        row.admin_reply = reply or None
        row.replied_at = func.now() if reply else None
    db.commit()
    db.refresh(row)
    return row


@router.delete("/{sid}")
def admin_delete_suggestion(
    sid: int,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """管理员:删除(清理垃圾 / 滥用内容)。"""
    row = db.query(Suggestion).filter(Suggestion.id == sid).first()
    if not row:
        raise HTTPException(404, "建议不存在")
    db.delete(row)
    db.commit()
    return {"success": True}
