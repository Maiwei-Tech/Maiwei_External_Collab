"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import copy
import hashlib
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_any_menu
from product_lifecycle.quote_import_models import QuoteImport, QuoteLayout, QuoteVersion
from product_lifecycle.services import quote_import as service
from product_lifecycle.services import quote_recognition as recognition

router = APIRouter()
READ = require_any_menu("product_lifecycle", "logistics_bi_view", "logistics_quote_manage")
MANAGE = require_any_menu("product_lifecycle", "logistics_quote_manage")


def batch_for(db, batch_id, revision=None):
    batch = db.execute(select(QuoteImport).where(QuoteImport.id == batch_id).with_for_update()).scalar_one_or_none()
    if batch is None:
        raise HTTPException(404, "未找到报价草稿")
    if revision is not None and batch.revision != revision:
        raise HTTPException(409, "草稿已由其他人更新，请刷新后重新核对")
    return batch


def expected_revision(payload):
    value = payload.get("revision")
    if type(value) is not int or value < 1:
        raise HTTPException(400, "缺少草稿版本号，请刷新后重新操作")
    return value


def editable(batch):
    if batch.status == "published":
        raise HTTPException(409, "这批报价已经发布；请上传新原表或从历史版本建立修正草稿")
    if batch.status in {"recognizing", "preparing"} and batch.working_at and (service.now() - batch.working_at).total_seconds() < 600:
        raise HTTPException(409, "AI 正在识别这份原表，请等待完成后再编辑")


def detail(batch):
    document = {k: v for k, v in batch.document.items() if k != "chunks"}
    return {"id": batch.id, "filename": batch.filename, "carrier": batch.carrier,
            "status": batch.status, "revision": batch.revision, "rows": batch.rows,
            "document": document, "chunks_total": len(batch.document.get("chunks", [])),
            "chunks_done": batch.chunks_done, "error": batch.error,
            "created_by": batch.created_by, "updated_at": batch.updated_at.isoformat()}


def original_record(db, batch):
    seen = set()
    while batch is not None and batch.id not in seen:
        seen.add(batch.id)
        if batch.content:
            return batch
        source_id = batch.document.get("source_batch_id")
        batch = db.get(QuoteImport, source_id) if source_id else None
    raise HTTPException(404, "此版本没有留存可下载的原件")


@router.get("/quote-imports/capabilities")
def capabilities(db: Session = Depends(get_db), user=Depends(READ)):
    from portal.router import get_user_visible_menu_keys
    keys = get_user_visible_menu_keys(user, db) if not is_admin(user) else []
    return {"can_manage": is_admin(user) or bool({"product_lifecycle", "logistics_quote_manage"} & set(keys)),
            "ai_configured": recognition.is_ai_configured(), "max_file_mb": 15}


@router.get("/quote-imports")
def batches(db: Session = Depends(get_db), _=Depends(MANAGE)):
    stmt = select(QuoteImport.id, QuoteImport.filename, QuoteImport.carrier, QuoteImport.status,
                  QuoteImport.revision, QuoteImport.created_by, QuoteImport.updated_at).order_by(QuoteImport.id.desc()).limit(100)
    return {"batches": [dict(row._mapping) for row in db.execute(stmt)]}


@router.get("/published-quote-sources")
def published_sources(db: Session = Depends(get_db), _=Depends(READ)):
    """Published source metadata only; no binary, draft rows or Excel parsing."""
    published = select(QuoteVersion.batch_id, func.count().label("quotes"),
                       func.min(QuoteVersion.effective_from).label("effective_from"),
                       func.max(QuoteVersion.effective_from).label("effective_until"),
                       func.max(QuoteVersion.created_at).label("published_at"))\
        .where(QuoteVersion.batch_id.is_not(None)).group_by(QuoteVersion.batch_id).subquery()
    stmt = select(QuoteImport.id, QuoteImport.filename, QuoteImport.carrier,
                  QuoteImport.document["notice_text"].as_string().label("notice_text"),
                  published.c.quotes, published.c.effective_from, published.c.effective_until,
                  published.c.published_at).join(published, published.c.batch_id == QuoteImport.id)\
        .order_by(published.c.published_at.desc(), QuoteImport.id.desc())
    sources = [dict(row) for row in db.execute(stmt).mappings()]
    return {"files": [{"id": str(row["id"]), "source_import_id": row["id"], "name": row["filename"],
                       "carrier": row["carrier"], "modified": row["published_at"],
                       "effective_from": row["effective_from"], "effective_until": row["effective_until"],
                       "quotes": row["quotes"]} for row in sources],
            "notices": [{"id": str(row["id"]), "carrier": row["carrier"],
                         "name": row["filename"], "source": "已发布报价随附通知",
                         "effective_date": row["effective_from"], "body": row["notice_text"], "rules": []}
                        for row in sources if (row["notice_text"] or "").strip()]}


@router.post("/quote-imports")
async def upload(file: UploadFile = File(...), carrier: str = Form("", max_length=64),
                 notice_text: str = Form("", max_length=5000),
                 db: Session = Depends(get_db), user=Depends(MANAGE)):
    
    content = await file.read(recognition.MAX_FILE + 1)
    filename = (file.filename or "报价.xlsx").replace("\\", "/").rsplit("/", 1)[-1][:255]
    carrier = carrier.strip()
    notice_text = notice_text.strip()
    if not carrier:
        from product_lifecycle.models import LogisticsQuote
        registered = list(db.execute(select(LogisticsQuote.carrier).distinct()).scalars())
        known = set(registered) | {"带你飞", "坤元", "美邦", "FEIA", "盈和", "迅捷通达", "捷瑞诚", "长沙续辉"}
        candidates = [name for name in known if name and name.lower() in filename.lower()]
        matches = [name for name in candidates if not any(name != longer and name.lower() in longer.lower() for longer in candidates)]
        if len(matches) == 1:
            carrier = matches[0]
    checksum = hashlib.sha256(content).hexdigest()
    existing = db.execute(select(QuoteImport).where(QuoteImport.file_hash == checksum, QuoteImport.carrier == carrier)).scalar_one_or_none()
    if existing:
        if notice_text and notice_text != existing.document.get("notice_text", ""):
            raise HTTPException(409, "这份原表已上传且通知不同，请打开原草稿修改通知并重新核对；已发布报价请建立修正草稿")
        return {**detail(existing), "duplicate": True}
    db.rollback()  
    try:
        document = await run_in_threadpool(recognition.read_document, content, filename)
    except recognition.NeedsSheetSelection:
        document = await run_in_threadpool(recognition.inspect_document, content, filename)
    except Exception as exc:
        if isinstance(exc, ValueError):
            raise HTTPException(400, str(exc))
        raise HTTPException(400, "工作簿读取失败，请检查文件是否损坏或加密后重新上传") from exc
    document["notice_text"] = notice_text
    batch = QuoteImport(filename=filename, content=content, file_hash=checksum, carrier=carrier,
                        document=document, rows=[], chunks_done=[], status="draft", revision=1,
                        created_by=user.id, created_at=service.now(), updated_at=service.now())
    db.add(batch)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        batch = db.execute(select(QuoteImport).where(QuoteImport.file_hash == checksum, QuoteImport.carrier == carrier)).scalar_one()
        if notice_text and notice_text != batch.document.get("notice_text", ""):
            raise HTTPException(409, "这份原表已上传且通知不同，请打开原草稿修改通知并重新核对")
    return detail(batch)


@router.post("/quote-imports/{batch_id}/prepare")
async def prepare_batch(batch_id: int, payload: dict = Body(...), db: Session = Depends(get_db), _=Depends(MANAGE)):
    batch = batch_for(db, batch_id, expected_revision(payload))
    if batch.status != "published":
        editable(batch)
    selected = payload.get("sheets")
    available = {s["name"] for s in batch.document["sheets"]}
    if not isinstance(selected, list) or not selected or any(not isinstance(name, str) or name not in available for name in selected):
        raise HTTPException(400, "请选择本原表中的工作表")
    prepared = set(batch.document.get("prepared_sheets", []))
    remaining = [name for name in selected if name not in prepared]
    if not remaining:
        return detail(batch)
    content, filename, previous_status = batch.content, batch.filename, batch.status
    token = uuid.uuid4().hex
    batch.working_token, batch.working_at, batch.status = token, service.now(), "preparing"
    db.commit()
    try:
        extracted = await run_in_threadpool(recognition.read_document, content, filename, remaining)
    except Exception as exc:
        batch = batch_for(db, batch_id)
        if batch.working_token == token:
            batch.status, batch.working_token = previous_status, None
            db.commit()
        raise HTTPException(400, str(exc) if isinstance(exc, ValueError) else "所选工作表读取失败，请核对原件后重试")
    batch = batch_for(db, batch_id)
    if batch.working_token != token:
        raise HTTPException(409, "读取任务已被新操作替代，请刷新草稿")
    document = copy.deepcopy(batch.document)
    document["cells"] = {**document["cells"], **extracted["cells"]}
    for key in ("chunks", "chunk_sheets", "auto_header_refs"):
        document[key] = document.get(key, []) + extracted[key]
    document["prepared_sheets"] = sorted(prepared | set(remaining))
    document["needs_preparation"] = set(document["prepared_sheets"]) != available
    document["warnings"] = list(dict.fromkeys(document["warnings"] + extracted["warnings"]))
    document["signature"] = recognition.digest([document["signature"], extracted["signature"]])
    batch.document, batch.status, batch.working_token = document, "draft", None
    batch.revision += 1
    batch.updated_at = service.now()
    db.commit()
    return detail(batch)


@router.get("/quote-imports/{batch_id}")
def get_batch(batch_id: int, db: Session = Depends(get_db), _=Depends(MANAGE)):
    return detail(batch_for(db, batch_id))


@router.get("/quote-imports/{batch_id}/download")
def download(batch_id: int, db: Session = Depends(get_db), _=Depends(MANAGE)):
    batch = original_record(db, batch_for(db, batch_id))
    return Response(batch.content, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(batch.filename)}", "Cache-Control": "private, no-store"})


@router.get("/quote-imports/{batch_id}/published-source")
def published_source(batch_id: int, db: Session = Depends(get_db), _=Depends(READ)):
    
    published = db.execute(select(QuoteVersion.id).where(QuoteVersion.batch_id == batch_id).limit(1)).first()
    batch = db.get(QuoteImport, batch_id) if published else None
    if batch is None:
        raise HTTPException(404, "没有可下载的已发布原表")
    batch = original_record(db, batch)
    return Response(batch.content, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(batch.filename)}", "Cache-Control": "private, no-store"})


@router.put("/quote-imports/{batch_id}")
def save_batch(batch_id: int, payload: dict = Body(...), db: Session = Depends(get_db), user=Depends(MANAGE)):
    batch = batch_for(db, batch_id, expected_revision(payload))
    editable(batch)
    try:
        rows = service.clean_rows(payload.get("rows"))
        carrier = str(payload.get("carrier") or "").strip()
        if not carrier or len(carrier) > 64:
            raise ValueError("请填写物流商名称，最多 64 字")
        batch.rows, batch.carrier = rows, carrier
        batch.working_token, batch.working_at = None, None
        batch.revision += 1
        batch.updated_at, batch.status = service.now(), "draft"
        document = copy.deepcopy(batch.document)
        document["layout_hint"] = str(payload.get("layout_hint") or document.get("layout_hint") or "")[:3000]
        notice = payload.get("notice_text", document.get("notice_text", ""))
        if not isinstance(notice, str) or len(notice) > 5000:
            raise ValueError("物流商通知最多 5000 字")
        document["notice_text"] = notice.strip()
        if document["notice_text"] != batch.document.get("notice_text", ""):
            for row in rows:
                row["confirmed"] = False
        batch.document = document
        db.commit()
    except (ValueError, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(409, str(exc) if isinstance(exc, ValueError) else "此物流商已有相同原表，请从历史列表继续处理")
    return detail(batch)


@router.post("/quote-imports/{batch_id}/recognize")
async def recognize_batch(batch_id: int, payload: dict = Body(...), db: Session = Depends(get_db), user=Depends(MANAGE)):
    batch = batch_for(db, batch_id, expected_revision(payload))
    editable(batch)
    index = payload.get("chunk_index")
    if type(index) is not int or not 0 <= index < len(batch.document.get("chunks", [])):
        raise HTTPException(400, "识别片段无效，请刷新草稿")
    if index in batch.chunks_done:
        return detail(batch)
    document, carrier = copy.deepcopy(batch.document), batch.carrier
    profile = db.get(QuoteLayout, (carrier, document["signature"]))
    hint = profile.instructions if profile else document.get("layout_hint", "")
    token = uuid.uuid4().hex
    batch.status, batch.working_token, batch.working_at = "recognizing", token, service.now()
    batch.error = None
    db.commit()
    try:
        output = await run_in_threadpool(recognition.recognize, document, index, carrier, hint)
        output["rows"] = service.clean_rows(output["rows"])
    except Exception:
        batch = batch_for(db, batch_id)
        if batch.working_token == token:
            batch.status, batch.error = "failed", "AI 识别未完成，原表和已识别片段已保留；可重试剩余片段或手工补填。"
            batch.working_token = None
            db.commit()
        raise HTTPException(503, "AI 识别未完成，已保留草稿。请重试剩余片段或手工补填；未改动现行报价。")
    batch = batch_for(db, batch_id)
    if batch.working_token != token:
        raise HTTPException(409, "识别任务已被新的操作替代，请刷新查看")
    document = copy.deepcopy(batch.document)
    document["ai_model"] = output.get("model", "")
    document["warnings"] = list(dict.fromkeys(document.get("warnings", []) + output["warnings"]))
    if output.get("unassigned_terms"):
        document["unassigned_terms"] = document.get("unassigned_terms", []) + [
            {**item, "chunk_index": index} for item in output["unassigned_terms"]]
    if output["layout_hint"]:
        document["layout_hint"] = output["layout_hint"]
    batch.document = document
    batch.rows = service.merge_recognized(batch.rows, output["rows"])
    batch.chunks_done = list(batch.chunks_done) + [index]
    batch.status, batch.working_token, batch.updated_at = "draft", None, service.now()
    batch.revision += 1
    db.commit()
    return detail(batch)


@router.post("/quote-imports/{batch_id}/preview")
def preview_batch(batch_id: int, payload: dict = Body(...), db: Session = Depends(get_db), _=Depends(MANAGE)):
    batch = batch_for(db, batch_id, expected_revision(payload))
    editable(batch)
    try:
        return service.preview(db, batch, payload.get("selected", []))
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))


@router.post("/quote-imports/{batch_id}/publish")
def publish_batch(batch_id: int, payload: dict = Body(...), db: Session = Depends(get_db), user=Depends(MANAGE)):
    batch = batch_for(db, batch_id)
    if batch.status != "published":
        editable(batch)
        if payload.get("revision") != batch.revision:
            raise HTTPException(409, "草稿已变化，请重新预检")
    try:
        result = service.publish(db, batch, payload.get("selected", []), payload.get("token", ""), user.id)
        db.commit()
    except (ValueError, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(409, str(exc) if isinstance(exc, ValueError) else "渠道已被其他人新增，请刷新并重新映射")
    return result


@router.get("/quote-versions")
def history(carrier: str = "", db: Session = Depends(get_db), _=Depends(MANAGE)):
    stmt = select(QuoteVersion).order_by(QuoteVersion.id.desc()).limit(300)
    if carrier:
        from product_lifecycle.models import LogisticsQuote
        stmt = stmt.join(LogisticsQuote).where(LogisticsQuote.carrier == carrier)
    return {"versions": [{"id": v.id, "quote_id": v.quote_id, "batch_id": v.batch_id,
                           "effective_from": v.effective_from, "snapshot": v.snapshot,
                           "created_by": v.created_by, "created_at": v.created_at, "reason": v.reason}
                          for v in db.execute(stmt).scalars()]}


@router.post("/quote-versions/{version_id}/restore-draft")
def restore(version_id: int, db: Session = Depends(get_db), user=Depends(MANAGE)):
    version = db.get(QuoteVersion, version_id)
    if not version:
        raise HTTPException(404, "未找到历史版本")
    snapshot = version.snapshot
    row = copy.deepcopy(snapshot.get("import_row") or {})
    if not row:
        row = {"country": snapshot.get("country"), "channel": snapshot.get("channel"),
               "transport": snapshot.get("transport_override"), "aging_text": snapshot.get("aging_text"),
               "fees_note": snapshot.get("note"), "terms": snapshot.get("remark"),
               "tiers": snapshot.get("all_tiers") or snapshot.get("tiers", [])}
        tiers = row["tiers"]
        row["currency"] = tiers[0].get("currency", "") if tiers else ""
        row["unit"] = tiers[0].get("unit", "") if tiers else ""
    row.update(id=uuid.uuid4().hex, target_id=version.quote_id, effective_from=service.now().date().isoformat(),
               confirmed=False, replace_manual=False, delta="", manual_reason=f"恢复历史版本 {version.id}，请核对后发布")
    actual_tiers = snapshot.get("all_tiers") or snapshot.get("tiers", [])
    row.update(country=snapshot["country"], channel=snapshot["channel"],
               tiers=[{"tier": t.get("tier", ""), "price": str(t.get("price", "")), "price_ref": t.get("price_ref", "")} for t in actual_tiers],
               aging_text=snapshot.get("aging_text", ""), fees_note=snapshot.get("note", ""), terms=snapshot.get("remark", ""),
               suspended=snapshot.get("suspended", False) or not snapshot.get("active", True))
    if snapshot.get("is_manual"):
        
        row["currency"] = actual_tiers[0].get("currency", "") if actual_tiers else ""
        row["unit"] = actual_tiers[0].get("unit", "") if actual_tiers else ""
    source_batch = db.get(QuoteImport, version.batch_id) if version.batch_id else None
    source_id = (source_batch.document.get("source_batch_id") or source_batch.id) if source_batch else None
    batch = QuoteImport(filename=f"恢复报价-版本{version.id}.xlsx", file_hash=uuid.uuid4().hex,
                        carrier=snapshot["carrier"], content=b"", rows=[service.normalize_row(row)],
                        document={"cells": {}, "sheets": [], "chunks": [], "source_batch_id": source_id, "warnings": ["此草稿来自历史版本，请核对当前适用条件"], "signature": "restore"},
                        chunks_done=[], status="draft", revision=1, created_by=user.id,
                        created_at=service.now(), updated_at=service.now())
    db.add(batch)
    db.commit()
    return detail(batch)
