"""验收交付包只追加在既有记录中，截图沿用需求附件权限。"""
import json
import warnings
from io import BytesIO

from fastapi import HTTPException
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError
from sqlalchemy.orm import undefer

from digital_work.attachments import attachment_data
from digital_work.models import Attachment, Entry
from digital_work.schemas import DeliveryEvidence, StoredDeliveryEvidence


IMAGE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "GIF": "image/gif", "WEBP": "image/webp"}


def image_metadata(content):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as image:
                if image.format not in IMAGE_TYPES or image.width * image.height > 25_000_000:
                    raise ValueError("unsupported image")
                result = {"content_type": IMAGE_TYPES[image.format], "width": image.width, "height": image.height}
                image.verify()
            
            with Image.open(BytesIO(content)) as image:
                image.load()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise HTTPException(422, "交付截图须为完整可读取的 PNG、JPEG、GIF 或 WebP 图片，单张不超过2500万像素")
    return result


def upload_metadata(files):
    return [image_metadata(content) for _, content in files]


def validate_screenshots(row, evidence, db):
    files = db.query(Attachment).options(undefer(Attachment.content)).filter(
        Attachment.demand_id == row.id, Attachment.id.in_(evidence.screenshot_ids)).all()
    by_id = {item.id: item for item in files}
    if len(files) != len(evidence.screenshot_ids):
        raise HTTPException(422, "交付截图必须是本需求已上传的附件")
    screenshots = []
    for attachment_id in evidence.screenshot_ids:
        item = by_id[attachment_id]
        screenshots.append({**attachment_data(item), **image_metadata(item.content)})
    return screenshots


def validate(row, evidence, db):
    if evidence is None:
        raise HTTPException(422, "提交验收前请上传需求完成后的页面截图")
    return validate_screenshots(row, evidence, db)


def store(row, evidence, screenshots, user, db):
    content = {
        "cycle_delivered_at": row.delivered_at.isoformat() if row.delivered_at else None,
        "evidence": evidence.model_dump(),
        "images": {str(item["id"]): {key: item[key] for key in ("content_type", "width", "height")}
                   for item in screenshots},
    }
    db.add(Entry(demand_id=row.id, kind="delivery", author_id=user.id,
                 author_name=user.full_name or user.username,
                 content=json.dumps(content, ensure_ascii=False), link=evidence.entry_url))


def current(row, db, *, verify=False):
    entry = db.query(Entry).filter(Entry.demand_id == row.id, Entry.kind == "delivery").order_by(Entry.id.desc()).first()
    if entry is None:
        return None
    try:
        data = json.loads(entry.content)
        cycle = row.delivered_at.isoformat() if row.delivered_at else None
        if data["cycle_delivered_at"] != cycle:
            return None
        try:
            strict = DeliveryEvidence.model_validate(data["evidence"])
        except ValidationError:
            strict = None
        if verify and strict is None:
            return None
        evidence = strict if verify else StoredDeliveryEvidence.model_validate(data["evidence"])
        files = db.query(Attachment).filter(Attachment.demand_id == row.id,
                                            Attachment.id.in_(evidence.screenshot_ids)).all()
        by_id = {item.id: item for item in files}
        images = data.get("images") or {}
        screenshots = [
            {**attachment_data(by_id[aid]), **images.get(str(aid), {})}
            for aid in evidence.screenshot_ids if aid in by_id
        ]
    except (ValueError, KeyError, TypeError, ValidationError):
        return None
    if verify:
        screenshots = validate_screenshots(row, evidence, db)
    return {**evidence.model_dump(), "evidence_complete": strict is not None,
            "id": entry.id, "author_id": entry.author_id,
            "author_name": entry.author_name, "created_at": entry.created_at, "screenshots": screenshots}


def details(row, db):
    feedback = None
    note = None
    if row.delivered_at:
        feedback = db.query(Entry).filter(
            Entry.demand_id == row.id, Entry.kind == "feedback",
            Entry.outcome.in_(["accepted", "rework"]),
            Entry.created_at >= row.delivered_at).order_by(Entry.id.desc()).first()
        action = "开发完成，提交反馈"
        note = db.query(Entry).filter(
            Entry.demand_id == row.id, Entry.kind == "audit",
            Entry.flow_snapshot["action"].as_string() == action,
            Entry.created_at >= row.delivered_at).order_by(Entry.id.desc()).first()
    approval = None
    if row.status == "done":
        approval = db.query(Entry).filter(Entry.demand_id == row.id, Entry.kind == "feedback",
                                          Entry.outcome.in_(["accepted", "rework"])).order_by(Entry.id.desc()).first()
        if approval and (approval.outcome != "accepted"
                         or (row.delivered_at and approval.created_at < row.delivered_at)
                         or (row.completed_at and approval.created_at < row.completed_at)):
            approval = None
    note_data = ({key: getattr(note, key) for key in ("author_id", "author_name", "created_at", "content")}
                 if note else None)
    if note_data:
        note_data["content"] = note_data["content"].removeprefix(action + "：")
    return {"delivery": current(row, db), "delivery_note": note_data,
            "requester_feedback": ({key: getattr(feedback, key)
                                     for key in ("author_id", "author_name", "created_at", "content", "outcome")}
                                    if feedback else None),
            "requester_approval": ({key: getattr(approval, key)
                                     for key in ("author_id", "author_name", "created_at", "content")}
                                    if approval else None)}


def require_acceptance(row, confirmed, db):
    if not confirmed:
        raise HTTPException(422, "请由需求人明确确认已查看交付材料并完成实测，认可本次交付")
    if current(row, db, verify=True) is None:
        raise HTTPException(422, "本轮交付截图不完整，请由开发人补齐后再验收")
