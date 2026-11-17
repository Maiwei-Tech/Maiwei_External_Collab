"""小型需求附件存主库，避免多后端节点读不到本地文件；下载必须鉴权。"""
import json
from pathlib import PurePosixPath

from fastapi import HTTPException
from sqlalchemy import func

from digital_work.models import Attachment, Entry

MAX_FILE = 10 * 1024 * 1024
MAX_TOTAL = 30 * 1024 * 1024
MAX_COUNT = 10
DELIVERY_MAX_TOTAL = 30 * 1024 * 1024
DELIVERY_MAX_COUNT = 10
EXTENSIONS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv",
              ".png", ".jpg", ".jpeg", ".gif", ".webp", ".zip", ".7z", ".rar"}


def attachment_data(row):
    return {key: getattr(row, key) for key in ("id", "filename", "size", "uploaded_by", "created_at")}


async def read_files(files, *, delivery_screenshots=False):
    max_count = DELIVERY_MAX_COUNT if delivery_screenshots else MAX_COUNT
    max_total = DELIVERY_MAX_TOTAL if delivery_screenshots else MAX_TOTAL
    if len(files) > max_count:
        raise HTTPException(422, "每条需求最多 10 张交付截图" if delivery_screenshots else "每条需求最多 10 个附件")
    result, total = [], 0
    for file in files:
        filename = PurePosixPath((file.filename or "").replace("\\", "/")).name
        if not filename or len(filename) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in filename):
            raise HTTPException(422, "附件文件名无效或过长")
        if PurePosixPath(filename).suffix.lower() not in EXTENSIONS:
            raise HTTPException(422, "附件格式不支持，请上传文档、表格、图片或压缩包")
        content = await file.read(MAX_FILE + 1)
        if not content or len(content) > MAX_FILE:
            raise HTTPException(422, "附件不能为空，单个文件不能超过 10MB")
        total += len(content)
        if total > max_total:
            raise HTTPException(422, "附件合计不能超过 30MB")
        result.append((filename, content))
    return result


def delivery_attachment_ids(db, demand_id):
    ids = set()
    for (content,) in db.query(Entry.content).filter(Entry.demand_id == demand_id, Entry.kind == "delivery_upload"):
        try:
            data = json.loads(content)
            if isinstance(data, dict) and isinstance(data.get("attachment_ids"), list):
                ids.update(value for value in data["attachment_ids"] if type(value) is int and value > 0)
        except (ValueError, TypeError):
            continue
    return ids


def save_files(db, demand_id, user_id, files, *, delivery_screenshots=False):
    registered = delivery_attachment_ids(db, demand_id)
    query = db.query(func.count(Attachment.id), func.coalesce(func.sum(Attachment.size), 0)).filter(Attachment.demand_id == demand_id)
    query = query.filter(Attachment.id.in_(registered) if delivery_screenshots else Attachment.id.notin_(registered))
    count, size = query.one()
    max_count = DELIVERY_MAX_COUNT if delivery_screenshots else MAX_COUNT
    max_total = DELIVERY_MAX_TOTAL if delivery_screenshots else MAX_TOTAL
    if count + len(files) > max_count or size + sum(len(content) for _, content in files) > max_total:
        raise HTTPException(422, "每条需求交付截图最多 10 张，合计不能超过 30MB" if delivery_screenshots
                            else "每条需求最多 10 个附件，合计不能超过 30MB")
    rows = []
    for filename, content in files:
        row = Attachment(demand_id=demand_id, filename=filename, size=len(content), content=content, uploaded_by=user_id)
        db.add(row)
        rows.append(row)
    db.flush()
    return [attachment_data(row) for row in rows]
