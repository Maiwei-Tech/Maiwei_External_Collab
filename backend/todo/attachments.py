"""私有小型附件：单个10MB、每条10个/30MB，与现役需求附件口径一致。"""
from datetime import datetime, timedelta
from io import BytesIO
import mimetypes
from pathlib import PurePosixPath
from urllib.parse import quote
from uuid import uuid4
import warnings

from fastapi import HTTPException
from fastapi.responses import Response
from PIL import Image, UnidentifiedImageError

from todo.models import TodoAttachment

MAX_FILE = 10 * 1024 * 1024
MAX_TOTAL = 30 * 1024 * 1024
MAX_COUNT = 10
EXTENSIONS = {'.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.txt', '.csv',
              '.png', '.jpg', '.jpeg', '.gif', '.webp', '.zip', '.7z', '.rar'}
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}


async def upload(db, file, owner_key, todo=None):
    filename = PurePosixPath((file.filename or '').replace('\\', '/')).name
    ext = PurePosixPath(filename).suffix.lower()
    if not filename or len(filename) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in filename):
        raise HTTPException(422, '附件文件名无效或过长')
    if ext not in EXTENSIONS:
        raise HTTPException(422, '请上传图片、文档、表格或压缩包，不支持可执行文件及网页')
    content = await file.read(MAX_FILE + 1)
    if not content or len(content) > MAX_FILE:
        raise HTTPException(422, '附件不能为空，单个文件不能超过10MB')
    media_type = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
    if ext in IMAGE_EXTENSIONS:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(BytesIO(content)) as image:
                    if image.format not in {'PNG', 'JPEG', 'GIF', 'WEBP'} or image.width * image.height > 25_000_000:
                        raise ValueError()
                    media_type = Image.MIME[image.format]
                    image.verify()
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise HTTPException(422, '图片内容无效或尺寸过大，请上传有效的PNG/JPEG/GIF/WebP图片') from None
    
    db.query(TodoAttachment).filter(TodoAttachment.todo_id.is_(None),
        TodoAttachment.created_at < datetime.now() - timedelta(days=1)).delete(synchronize_session=False)
    row = TodoAttachment(id=uuid4().hex, owner_key=owner_key, filename=filename,
                         media_type=media_type, size=len(content), content=content, created_at=datetime.now())
    db.add(row)
    db.flush()
    if todo:
        bind(db, todo, [row.id], owner_key)
    else:
        staged = db.query(TodoAttachment).filter(TodoAttachment.owner_key == owner_key,
                                                TodoAttachment.todo_id.is_(None)).all()
        check_limits(staged)
    db.commit()
    return row


def check_limits(rows):
    if len(rows) > MAX_COUNT or sum(row.size for row in rows) > MAX_TOTAL:
        raise HTTPException(422, '每条待办或当前暂存最多10个附件，合计不能超过30MB，请先移除不用的附件')


def bind(db, todo, ids, owner_key):
    if not ids:
        return
    if len(ids) != len(set(ids)):
        raise HTTPException(422, '附件不能重复')
    rows = db.query(TodoAttachment).filter(TodoAttachment.id.in_(ids),
        TodoAttachment.owner_key == owner_key, TodoAttachment.todo_id.is_(None),
        TodoAttachment.created_at >= datetime.now() - timedelta(days=1)).with_for_update().all()
    if len(rows) != len(ids):
        raise HTTPException(422, '附件不存在、已过期、已绑定或不属于当前上传方')
    check_limits(list(todo.attachments) + rows)
    for row in rows:
        row.todo_id = todo.id
    db.flush()
    db.expire(todo, ['attachments'])


def download(row, preview=False):
    inline = preview and row.media_type in {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}
    return Response(row.content, media_type=row.media_type if inline else 'application/octet-stream', headers={
        'Content-Disposition': f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(row.filename, safe='')}",
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'; sandbox",
    })
