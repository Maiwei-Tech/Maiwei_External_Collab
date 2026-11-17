"""Excel requirements are downloaded as files, never published to the image bed."""
import hashlib
import io
import re
import zipfile

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer

from listing.note_file_models import ArtworkNoteFile

MAX_BYTES = 20 * 1024 * 1024
MIMES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
}


def validate_file(filename, content):
    filename = re.split(r"[/\\]", filename or "")[-1]
    filename = re.sub(r"[\x00-\x1f\x7f]", "", filename).strip()
    ext = "." + filename.rsplit(".", 1)[-1].lower()
    if ext not in MIMES:
        raise HTTPException(422, "图需附件只支持 Excel (.xlsx / .xls)")
    if not content:
        raise HTTPException(422, "不能上传空文件")
    if len(content) > MAX_BYTES:
        raise HTTPException(413, "Excel 附件不能超过 20MB")
    try:
        if ext == ".xlsx":
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                entries = archive.infolist()
                names = {x.filename for x in entries}
                if len(entries) > 10000 or sum(x.file_size for x in entries) > 100 * 1024 * 1024:
                    raise ValueError("oversized workbook")
                if not {"[Content_Types].xml", "xl/workbook.xml"} <= names:
                    raise ValueError("not a workbook")
                if any(x.flag_bits & 1 for x in entries) or any(n.lower().endswith("vbaproject.bin") for n in names):
                    raise ValueError("encrypted or macro workbook")
                from openpyxl import load_workbook
                book = load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
                book.close()
        else:
            import xlrd
            book = xlrd.open_workbook(file_contents=content, on_demand=True)
            book.release_resources()
    except Exception as exc:
        raise HTTPException(422, "Excel 文件无效、已加密或格式不受支持，请另存为标准 Excel 后上传") from exc
    
    return filename[:200 - len(ext)] + ext if len(filename) > 200 else filename, MIMES[ext]


def metadata(row):
    return {"id": row.id, "sku": row.sku, "filename": row.filename,
            "size": row.size, "createdAt": row.created_at.isoformat()}


def list_files(db, sku):
    return [metadata(row) for row in db.query(ArtworkNoteFile).options(defer(ArtworkNoteFile.content))
            .filter_by(sku=sku).order_by(ArtworkNoteFile.id).all()]


def save_file(db, sku, filename, content, actor_id):
    name, mime = validate_file(filename, content)
    digest = hashlib.sha256(content).hexdigest()
    existing = db.query(ArtworkNoteFile).options(defer(ArtworkNoteFile.content)).filter_by(sku=sku, sha256=digest).first()
    if existing:
        return metadata(existing)
    row = ArtworkNoteFile(sku=sku, filename=name, mime=mime, size=len(content),
                          sha256=digest, content=content, uploaded_by=actor_id)
    try:
        db.add(row)
        db.commit()
    except IntegrityError:
        db.rollback()
        row = db.query(ArtworkNoteFile).options(defer(ArtworkNoteFile.content)).filter_by(sku=sku, sha256=digest).first()
        if row is None:
            raise
    return metadata(row)
