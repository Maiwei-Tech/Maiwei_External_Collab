"""See the collaboration README for environment and data scope."""
from datetime import datetime, timedelta
import logging
import re
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from portal.menu_access import require_menu
from listing.copy_workbench_models import CopyDocument, CopyRun, CopyVersion
from listing.services import copy_workbench as service

router = APIRouter(prefix="/api/listing/copy-workbench", tags=["文案工作台"])
menu = require_menu("listing")
logger = logging.getLogger(__name__)


class Fact(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=160)
    value: str = Field(max_length=6000)
    source: str = Field(min_length=1, max_length=200)
    status: Literal["pending", "confirmed", "conflict", "excluded"] = "pending"


class Copy(BaseModel):
    title: str = Field("", max_length=2000)
    highlights: str = Field("", max_length=2000)
    bullets: list[Annotated[str, Field(max_length=3000)]] = Field(default_factory=list, max_length=10)
    description: str = Field("", max_length=12000)
    searchTerms: str = Field("", max_length=2000)


class Plan(BaseModel):
    angle: str = Field("", max_length=3000)
    content: Copy = Field(alias="copy")
    evidence: dict[str, list[str]] = Field(default_factory=dict)


class Draft(BaseModel):
    sourceFingerprint: str = Field(min_length=64, max_length=64)
    facts: list[Fact] = Field(default_factory=list, max_length=80)
    notes: str = Field("", max_length=3000)
    plans: list[Plan] = Field(default_factory=list, max_length=2)
    final: Copy = Field(default_factory=Copy)
    provenance: dict[str, str] = Field(default_factory=dict)
    runId: str | None = Field(None, max_length=32)


class Key(BaseModel):
    sku: str = Field(min_length=1, max_length=64, pattern=r"^\S(?:.*\S)?$")
    marketplaceId: str = Field(min_length=1, max_length=32)
    locale: str = Field(min_length=1, max_length=16)
    revision: int = Field(ge=0)


class Save(Key):
    draft: Draft


class Generate(Key):
    fields: list[Literal["title", "highlights", "bullets", "description", "searchTerms"]] = Field(default_factory=list, max_length=5)


class Adopt(Key):
    reviewed: bool = False


def read_source(sku, user, db, *, write=False):
    
    from listing.router import get_product_detail, _assert_operator_owns_sku
    from listing.db import get_db_engine
    detail = get_product_detail(sku=sku, current_user=user, db=db)
    if write:
        _assert_operator_owns_sku(get_db_engine(), user, db, sku, "修改文案")
    return service.source_material(detail.model_dump(mode="json"))


def require_doc(body, db):
    service.destination(body.marketplaceId, body.locale)
    doc = service.get_document(db, body.sku, body.marketplaceId, body.locale)
    if not doc or doc.revision != body.revision:
        raise service.Conflict("草稿已变化，请刷新后重试")
    return doc


def require_fresh(doc, source):
    if doc.draft.get("sourceFingerprint") != source["fingerprint"]:
        raise service.Conflict("产品资料已变化，请重新核对事实并保存草稿后再操作")


def doc_out(doc):
    return None if not doc else dict(id=doc.id, revision=doc.revision, draft=doc.draft,
        activeVersion=doc.active_version, updatedBy=doc.updated_by, updatedAt=doc.updated_at.isoformat())


@router.get("/source")
def source(sku: str = Query(..., min_length=1, max_length=64), user: User = Depends(menu), db: Session = Depends(get_db)):
    material = read_source(sku, user, db)
    from listing.router import _assert_operator_owns_sku
    from listing.db import get_db_engine
    try:
        _assert_operator_owns_sku(get_db_engine(), user, db, sku, "修改文案")
        can_write = True
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        can_write = False
    return dict(source=material, markets=service.markets(), detected=service.detect_markets(material["links"]), canWrite=can_write)


@router.get("/document")
def document(sku: str = Query(..., min_length=1, max_length=64), marketplaceId: str = Query(..., max_length=32),
             locale: str = Query(..., max_length=16), user: User = Depends(menu), db: Session = Depends(get_db)):
    material = read_source(sku, user, db)
    sku = material.get("canonicalSku") or sku
    try:
        service.destination(marketplaceId, locale)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    doc = service.get_document(db, sku, marketplaceId, locale)
    versions = db.scalars(select(CopyVersion).where(CopyVersion.document_id == doc.id)
        .order_by(CopyVersion.number.desc()).limit(30)).all() if doc else []
    runs = db.scalars(select(CopyRun).where(CopyRun.document_id == doc.id)
        .order_by(CopyRun.created_at.desc()).limit(8)).all() if doc else []
    return dict(document=doc_out(doc), effective=service.effective_copy(db, sku, marketplaceId, locale),
        versions=[dict(number=v.number, content=v.content, provenance=v.provenance,
                       adoptedBy=v.adopted_by, createdAt=v.created_at.isoformat()) for v in versions],
        runs=[service.run_out(r) for r in runs])


@router.put("/document")
def save(body: Save, user: User = Depends(menu), db: Session = Depends(get_db)):
    material = read_source(body.sku, user, db, write=True)
    body.sku = material.get("canonicalSku") or body.sku
    try:
        service.destination(body.marketplaceId, body.locale)
        ids = [f.id for f in body.draft.facts]
        if len(ids) != len(set(ids)):
            raise ValueError("事实编号不能重复")
        if any(len(b) > 3000 for p in body.draft.plans for b in p.content.bullets):
            raise ValueError("单条五点过长")
        doc = service.save_draft(db, body.sku, body.marketplaceId, body.locale, body.revision,
                                 body.draft.model_dump(by_alias=True), user.id)
        return dict(document=doc_out(doc))
    except service.Conflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


def execute_run(run_id):
    from database import SessionLocal
    with SessionLocal() as db:
        run = db.get(CopyRun, run_id)
        request = run.request
    try:
        result = service.generate_candidates(request)
        error = None
    except ValueError as exc:
        result, error = None, str(exc)[:600]
    except Exception:
        logger.exception("文案工作台生成失败 run=%s", run_id)
        result, error = None, "生成服务暂时不可用，请重试；原有文案未改变"
    with SessionLocal() as db:
        db.execute(update(CopyRun).where(CopyRun.id == run_id, CopyRun.status == "running")
            .values(status="failed" if error else "completed", result=result, error=error, finished_at=datetime.now()))
        db.commit()


@router.post("/generate")
def generate(body: Generate, background: BackgroundTasks, user: User = Depends(menu), db: Session = Depends(get_db)):
    material = read_source(body.sku, user, db, write=True)
    body.sku = material.get("canonicalSku") or body.sku
    try:
        doc = require_doc(body, db)
        require_fresh(doc, material)
        service.confirmed_facts(doc.draft)
        if body.fields and len(doc.draft.get("plans") or []) != 2:
            raise ValueError("字段重试需要已有两套方案")
        active = db.scalars(select(CopyRun).where(CopyRun.document_id == doc.id, CopyRun.status == "running")).all()
        if any(service.run_out(r)["status"] == "running" for r in active):
            raise service.Conflict("该站点已有生成任务，请等待结果后再试")
        if db.scalar(select(CopyRun.id).where(CopyRun.requested_by == user.id, CopyRun.status == "running",
            CopyRun.created_at > datetime.now() - timedelta(minutes=30)).offset(2).limit(1)):
            raise HTTPException(429, "你已有 3 个文案任务正在生成，请稍后重试")
        changed = db.execute(update(CopyDocument).where(CopyDocument.id == doc.id, CopyDocument.revision == body.revision)
            .values(revision=body.revision + 1, updated_at=datetime.now()))
        if changed.rowcount != 1:
            db.rollback()
            raise service.Conflict("草稿已变化，请刷新后重试")
        run = CopyRun(id=uuid4().hex, document_id=doc.id, document_revision=body.revision + 1,
                      status="running", request=dict(sku=body.sku, marketplaceId=body.marketplaceId,
                      locale=body.locale, draft=doc.draft, fields=body.fields), requested_by=user.id)
        db.add(run)
        db.commit()
        background.add_task(execute_run, run.id)
        return dict(run=service.run_out(run), revision=body.revision + 1)
    except service.Conflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/runs/{run_id}")
def run_status(run_id: str, user: User = Depends(menu), db: Session = Depends(get_db)):
    run = db.get(CopyRun, run_id)
    if not run:
        raise HTTPException(404, "生成记录不存在")
    doc = db.get(CopyDocument, run.document_id)
    read_source(doc.sku, user, db)
    return service.run_out(run)


@router.post("/adopt")
def adopt(body: Adopt, user: User = Depends(menu), db: Session = Depends(get_db)):
    material = read_source(body.sku, user, db, write=True)
    body.sku = material.get("canonicalSku") or body.sku
    try:
        doc = require_doc(body, db)
        require_fresh(doc, material)
        facts = service.confirmed_facts(doc.draft)
        if not body.reviewed:
            raise ValueError("请核对目标语言、事实依据和校验提示后确认采用")
        for field, value in (doc.draft.get("provenance") or {}).items():
            if not value.startswith("方案 "):
                continue
            match = re.search(r"生成记录 ([a-f0-9]{32})", value)
            run = db.get(CopyRun, match.group(1) if match else doc.draft.get("runId") or "")
            if (not run or run.document_id != doc.id or run.status != "completed" or not run.result
                    or run.result.get("factsFingerprint") != service.fingerprint(facts)):
                raise ValueError("候选方案对应的已确认事实已变化，请重新生成或人工重写后核对")
            plan = run.result["plans"][1 if value.startswith("方案 B") else 0]
            evidence = (plan.get("evidence") or {}).get(field) or []
            if not evidence or not set(evidence) <= {f["id"] for f in facts}:
                raise ValueError("所选候选字段缺少有效事实引用，请重新生成或人工编辑后核对")
        issues = service.validate_copy(doc.draft.get("final") or {}, body.locale)
        if any(i["severity"] == "error" for i in issues):
            raise HTTPException(422, dict(message="文案仍有阻断问题", issues=issues))
        provenance = dict(fields=doc.draft.get("provenance") or {}, runId=doc.draft.get("runId"),
                          reviewed=True, warnings=issues)
        version = service.adopt(db, doc, body.revision, doc.draft["final"], facts,
                                material["fingerprint"], provenance, user.id)
        return dict(document=doc_out(doc), version=version.number,
                    effective=service.effective_copy(db, body.sku, body.marketplaceId, body.locale))
    except service.Conflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


class Check(BaseModel):
    content: Copy = Field(alias="copy")


@router.post("/validate")
def validate(body: Check, user: User = Depends(menu)):
    return dict(issues=service.validate_copy(body.content.model_dump()))
