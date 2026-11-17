"""文档中心 — 公司级飞书云文档链接目录的 CRUD。

ACL:
- GET  /api/documents          读:登录用户即可(谁能进这个工具由工具菜单 ACL 控,工具级一刀切)
- POST/PUT/DELETE /api/documents 写:require_admin(只有 admin 收录/改/删)

doc_type 一律后端从 url 派生(权威),不接收前端传入。
"""

import io
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

import local_image_store as image_store
from database import get_db
from auth.models import User
from auth.dependencies import get_current_active_user, require_admin

from documents.models import (
    Document,
    TrainingPath,
    TrainingPathStep,
    WorkflowNode,
    WorkflowNodeDocument,
    WorkflowNodeLink,
)
from documents.doc_type import detect_doc_type
from documents.schemas import (
    DocumentCreate,
    DocumentOut,
    DocumentUpdate,
    TrainingPathCreate,
    TrainingPathOut,
    TrainingPathStepCreate,
    TrainingPathStepOut,
    TrainingPathStepUpdate,
    TrainingPathUpdate,
    WorkflowDocumentRef,
    WorkflowNodeCreate,
    WorkflowNodeDocumentCreate,
    WorkflowNodeDocumentOut,
    WorkflowNodeDocumentUpdate,
    WorkflowNodeLinkCreate,
    WorkflowNodeLinkOut,
    WorkflowNodeLinkUpdate,
    WorkflowNodeOut,
    WorkflowNodeReorder,
    WorkflowNodeUpdate,
)

router = APIRouter(prefix="/api/documents", tags=["文档中心"])

ALLOWED_WORKFLOW_LINK_TYPES = {"internal_route", "feishu", "erp", "external", "note"}
ALLOWED_WORKFLOW_GUIDE_TYPES = {"ops", "artwork"}




_IMAGE_MAX_BYTES = 10 * 1024 * 1024
_IMAGE_FORMATS = {
    ".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".gif": "GIF", ".webp": "WEBP",
}


def _store_public_image(raw: bytes, image_format: str) -> str:
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != image_format or image.width * image.height > image_store.MAX_PIXELS:
                raise ValueError()
            image.load()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(400, "图片无法读取、像素过大或格式与扩展名不一致") from None
    try:
        base = image_store.absolute_public_url(image_store.URL_PREFIX)
        parsed = urlsplit(base)
        if (parsed.scheme != "https" or parsed.username or parsed.password
                or (parsed.port is not None and parsed.port == 0)
                or parsed.path != image_store.URL_PREFIX or parsed.query or parsed.fragment):
            raise ValueError()
    except ValueError:
        raise HTTPException(503, "请配置网站正式 HTTPS 地址后再上传插图") from None
    try:
        saved = image_store.save_public_image(raw, max_bytes=_IMAGE_MAX_BYTES)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(503, "图片本地保存失败，请稍后重试") from None
    return base + saved["url"].removeprefix(image_store.URL_PREFIX)


def _to_out(row: Document) -> DocumentOut:
    return DocumentOut(
        id=row.id,
        title=row.title,
        url=row.url,
        doc_type=row.doc_type,
        category=row.category,
        description=row.description,
        sort=row.sort or 0,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _require_http_url(url: Optional[str]) -> str:
    u = (url or "").strip()
    low = u.lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        raise HTTPException(400, "URL 必须以 http:// 或 https:// 开头")
    return u


def _clean_category(category: Optional[str]) -> str:
    return (category or "").strip() or "未分类"


def _clean_text(value: Optional[str]) -> str:
    return (value or "").strip()


def _clean_optional_text(value: Optional[str]) -> Optional[str]:
    text = _clean_text(value)
    return text or None


def _clean_required_text(value: Optional[str], message: str) -> str:
    text = _clean_text(value)
    if not text:
        raise HTTPException(400, message)
    return text


def _is_http_url(url: str) -> bool:
    low = url.lower()
    return low.startswith("http://") or low.startswith("https://")


def _is_internal_route_url(url: str) -> bool:
    return url.startswith("/") and not url.startswith("//")


def _clean_workflow_link_url(link_type: Optional[str], url: Optional[str]) -> tuple[str, str]:
    clean_type = _clean_text(link_type) or "external"
    clean_url = _clean_required_text(url, "链接 URL 不能为空")
    if clean_type not in ALLOWED_WORKFLOW_LINK_TYPES:
        raise HTTPException(400, "链接类型不支持")
    if clean_type == "internal_route":
        if not _is_internal_route_url(clean_url):
            raise HTTPException(400, "内部路由链接必须以单个 / 开头")
    elif clean_type in {"feishu", "erp", "external"}:
        if not _is_http_url(clean_url):
            raise HTTPException(400, "链接 URL 必须以 http:// 或 https:// 开头")
    elif not (_is_http_url(clean_url) or _is_internal_route_url(clean_url)):
        raise HTTPException(400, "备注链接必须是 http(s) 或内部路径")
    return clean_type, clean_url


def _clean_guide_type(value: Optional[str]) -> str:
    guide_type = _clean_text(value) or "ops"
    if guide_type not in ALLOWED_WORKFLOW_GUIDE_TYPES:
        raise HTTPException(400, "流程指南类型不支持")
    return guide_type


def _clean_string_list(values: Optional[List[str]]) -> List[str]:
    cleaned: List[str] = []
    for value in values or []:
        text = str(value).strip()
        if text:
            cleaned.append(text)
    return cleaned


def _payload_data(payload) -> dict:
    model_dump = getattr(payload, "model_dump", None)
    if model_dump:
        return model_dump(exclude_unset=True)
    return payload.dict(exclude_unset=True)


def _commit_or_400(db: Session, message: str) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, message)


def _to_document_ref(assoc: WorkflowNodeDocument) -> WorkflowDocumentRef:
    doc = assoc.document
    return WorkflowDocumentRef(
        association_id=assoc.id,
        id=doc.id,
        title=doc.title,
        url=doc.url,
        doc_type=doc.doc_type,
        category=doc.category,
        description=doc.description,
        sort=assoc.sort or 0,
    )


def _to_link_out(row: WorkflowNodeLink) -> WorkflowNodeLinkOut:
    return WorkflowNodeLinkOut(
        id=row.id,
        node_id=row.node_id,
        label=row.label,
        url=row.url,
        link_type=row.link_type,
        description=row.description,
        sort=row.sort or 0,
        is_primary=bool(row.is_primary),
    )


def _to_node_out(row: WorkflowNode) -> WorkflowNodeOut:
    return WorkflowNodeOut(
        id=row.id,
        slug=row.slug,
        guide_type=row.guide_type or "ops",
        title=row.title,
        summary=row.summary or "",
        stage=row.stage or "",
        owner_roles=list(row.owner_roles or []),
        systems=list(row.systems or []),
        manual_action=row.manual_action or "",
        automation_action=row.automation_action or "",
        inputs=row.inputs or "",
        outputs=row.outputs or "",
        pitfalls=row.pitfalls or "",
        content_markdown=row.content_markdown or "",
        sort=row.sort or 0,
        is_active=bool(row.is_active),
        links=[_to_link_out(item) for item in row.links],
        documents=[_to_document_ref(item) for item in row.document_links],
    )


def _to_node_document_out(row: WorkflowNodeDocument) -> WorkflowNodeDocumentOut:
    return WorkflowNodeDocumentOut(
        id=row.id,
        node_id=row.node_id,
        document=_to_document_ref(row),
        sort=row.sort or 0,
    )


def _to_step_out(row: TrainingPathStep) -> TrainingPathStepOut:
    return TrainingPathStepOut(
        id=row.id,
        path_id=row.path_id,
        node_id=row.node_id,
        title_override=row.title_override,
        training_note=row.training_note or "",
        sort=row.sort or 0,
        node=_to_node_out(row.node),
    )


def _to_path_out(row: TrainingPath, active_nodes_only: bool = False) -> TrainingPathOut:
    steps = [
        step
        for step in row.steps
        if not active_nodes_only or (step.node and step.node.is_active)
    ]
    return TrainingPathOut(
        id=row.id,
        slug=row.slug,
        title=row.title,
        role=row.role or "",
        description=row.description or "",
        sort=row.sort or 0,
        is_active=bool(row.is_active),
        steps=[_to_step_out(item) for item in steps],
    )


def _get_node_or_404(db: Session, node_id: int) -> WorkflowNode:
    row = db.query(WorkflowNode).filter(WorkflowNode.id == node_id).first()
    if not row:
        raise HTTPException(404, "流程节点不存在")
    return row


def _get_link_or_404(db: Session, link_id: int) -> WorkflowNodeLink:
    row = db.query(WorkflowNodeLink).filter(WorkflowNodeLink.id == link_id).first()
    if not row:
        raise HTTPException(404, "流程节点链接不存在")
    return row


def _get_node_document_or_404(db: Session, assoc_id: int) -> WorkflowNodeDocument:
    row = (
        db.query(WorkflowNodeDocument)
        .filter(WorkflowNodeDocument.id == assoc_id)
        .first()
    )
    if not row:
        raise HTTPException(404, "流程节点文档关联不存在")
    return row


def _get_path_or_404(db: Session, path_id: int) -> TrainingPath:
    row = db.query(TrainingPath).filter(TrainingPath.id == path_id).first()
    if not row:
        raise HTTPException(404, "培训路径不存在")
    return row


def _get_step_or_404(db: Session, step_id: int) -> TrainingPathStep:
    row = db.query(TrainingPathStep).filter(TrainingPathStep.id == step_id).first()
    if not row:
        raise HTTPException(404, "培训步骤不存在")
    return row


def _workflow_node_values(payload: WorkflowNodeCreate) -> dict:
    return {
        "slug": _clean_required_text(payload.slug, "流程节点 slug 不能为空"),
        "guide_type": _clean_guide_type(payload.guide_type),
        "title": _clean_required_text(payload.title, "流程节点标题不能为空"),
        "summary": _clean_text(payload.summary),
        "stage": _clean_text(payload.stage),
        "owner_roles": _clean_string_list(payload.owner_roles),
        "systems": _clean_string_list(payload.systems),
        "manual_action": _clean_text(payload.manual_action),
        "automation_action": _clean_text(payload.automation_action),
        "inputs": _clean_text(payload.inputs),
        "outputs": _clean_text(payload.outputs),
        "pitfalls": _clean_text(payload.pitfalls),
        "content_markdown": _clean_text(payload.content_markdown),
        "sort": payload.sort or 0,
        "is_active": bool(payload.is_active),
    }


def _training_path_values(payload: TrainingPathCreate) -> dict:
    return {
        "slug": _clean_required_text(payload.slug, "培训路径 slug 不能为空"),
        "title": _clean_required_text(payload.title, "培训路径标题不能为空"),
        "role": _clean_text(payload.role),
        "description": _clean_text(payload.description),
        "sort": payload.sort or 0,
        "is_active": bool(payload.is_active),
    }


@router.get("", response_model=List[DocumentOut])
def list_documents(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_active_user),
):
    """全量文档(条目少,筛选/搜索交给前端)。"""
    rows = (
        db.query(Document)
        .order_by(Document.sort.asc(), Document.id.desc())
        .all()
    )
    return [_to_out(r) for r in rows]


@router.post("", response_model=DocumentOut)
def create_document(
    payload: DocumentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    url = _require_http_url(payload.url)
    row = Document(
        title=payload.title.strip(),
        url=url,
        doc_type=detect_doc_type(url),
        category=_clean_category(payload.category),
        description=(payload.description or None),
        sort=payload.sort or 0,
        created_by=current_user.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _to_out(row)


@router.get("/workflows", response_model=List[WorkflowNodeOut])
def list_workflows(
    guide_type: Optional[str] = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_active_user),
):
    query = db.query(WorkflowNode).filter(WorkflowNode.is_active.is_(True))
    if guide_type is not None:
        query = query.filter(WorkflowNode.guide_type == _clean_guide_type(guide_type))
    rows = query.order_by(WorkflowNode.sort.asc(), WorkflowNode.id.asc()).all()
    return [_to_node_out(row) for row in rows]


@router.get("/admin/workflow-nodes", response_model=List[WorkflowNodeOut])
def admin_list_workflow_nodes(
    guide_type: Optional[str] = None,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    query = db.query(WorkflowNode)
    if guide_type is not None:
        query = query.filter(WorkflowNode.guide_type == _clean_guide_type(guide_type))
    rows = query.order_by(WorkflowNode.sort.asc(), WorkflowNode.id.asc()).all()
    return [_to_node_out(row) for row in rows]


@router.put("/admin/workflow-nodes/reorder", response_model=List[WorkflowNodeOut])
def admin_reorder_workflow_nodes(
    payload: WorkflowNodeReorder,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    guide_type = _clean_guide_type(payload.guide_type)
    node_ids = payload.node_ids
    if not node_ids:
        raise HTTPException(400, "节点排序不能为空")
    if len(set(node_ids)) != len(node_ids):
        raise HTTPException(400, "节点排序不能包含重复节点")

    rows = db.query(WorkflowNode).filter(WorkflowNode.id.in_(node_ids)).all()
    if len(rows) != len(node_ids):
        raise HTTPException(400, "节点排序包含不存在的节点")
    by_id = {row.id: row for row in rows}
    if any(row.guide_type != guide_type for row in rows):
        raise HTTPException(400, "只能重排同一节点池内的节点")

    for index, node_id in enumerate(node_ids, start=1):
        by_id[node_id].sort = index * 10
    db.commit()

    rows = (
        db.query(WorkflowNode)
        .filter(WorkflowNode.guide_type == guide_type)
        .order_by(WorkflowNode.sort.asc(), WorkflowNode.id.asc())
        .all()
    )
    return [_to_node_out(row) for row in rows]


@router.get("/workflows/{slug}", response_model=WorkflowNodeOut)
def get_workflow(
    slug: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_active_user),
):
    row = (
        db.query(WorkflowNode)
        .filter(
            WorkflowNode.slug == _clean_text(slug),
            WorkflowNode.is_active.is_(True),
        )
        .first()
    )
    if not row:
        raise HTTPException(404, "流程节点不存在或已停用")
    return _to_node_out(row)


@router.get("/training-paths", response_model=List[TrainingPathOut])
def list_training_paths(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_active_user),
):
    rows = (
        db.query(TrainingPath)
        .filter(TrainingPath.is_active.is_(True))
        .order_by(TrainingPath.sort.asc(), TrainingPath.id.asc())
        .all()
    )
    return [_to_path_out(row, active_nodes_only=True) for row in rows]


@router.get("/training-paths/{slug}", response_model=TrainingPathOut)
def get_training_path(
    slug: str,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_active_user),
):
    row = (
        db.query(TrainingPath)
        .filter(
            TrainingPath.slug == _clean_text(slug),
            TrainingPath.is_active.is_(True),
        )
        .first()
    )
    if not row:
        raise HTTPException(404, "培训路径不存在或已停用")
    return _to_path_out(row, active_nodes_only=True)


@router.get("/admin/workflow-nodes/{node_id}", response_model=WorkflowNodeOut)
def admin_get_workflow_node(
    node_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    return _to_node_out(_get_node_or_404(db, node_id))


@router.post("/admin/workflow-nodes", response_model=WorkflowNodeOut)
def admin_create_workflow_node(
    payload: WorkflowNodeCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    values = _workflow_node_values(payload)
    if db.query(WorkflowNode).filter(WorkflowNode.slug == values["slug"]).first():
        raise HTTPException(400, "流程节点 slug 已存在")
    row = WorkflowNode(**values)
    db.add(row)
    _commit_or_400(db, "流程节点 slug 已存在")
    db.refresh(row)
    return _to_node_out(row)


@router.put("/admin/workflow-nodes/{node_id}", response_model=WorkflowNodeOut)
def admin_update_workflow_node(
    node_id: int,
    payload: WorkflowNodeUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_node_or_404(db, node_id)
    data = _payload_data(payload)
    if "slug" in data:
        slug = _clean_required_text(data["slug"], "流程节点 slug 不能为空")
        exists = (
            db.query(WorkflowNode)
            .filter(WorkflowNode.slug == slug, WorkflowNode.id != node_id)
            .first()
        )
        if exists:
            raise HTTPException(400, "流程节点 slug 已存在")
        row.slug = slug
    if "guide_type" in data:
        row.guide_type = _clean_guide_type(data["guide_type"])
    if "title" in data:
        row.title = _clean_required_text(data["title"], "流程节点标题不能为空")
    if "summary" in data:
        row.summary = _clean_text(data["summary"])
    if "stage" in data:
        row.stage = _clean_text(data["stage"])
    if "owner_roles" in data:
        row.owner_roles = _clean_string_list(data["owner_roles"])
    if "systems" in data:
        row.systems = _clean_string_list(data["systems"])
    if "manual_action" in data:
        row.manual_action = _clean_text(data["manual_action"])
    if "automation_action" in data:
        row.automation_action = _clean_text(data["automation_action"])
    if "inputs" in data:
        row.inputs = _clean_text(data["inputs"])
    if "outputs" in data:
        row.outputs = _clean_text(data["outputs"])
    if "pitfalls" in data:
        row.pitfalls = _clean_text(data["pitfalls"])
    if "content_markdown" in data:
        row.content_markdown = _clean_text(data["content_markdown"])
    if "sort" in data and data["sort"] is not None:
        row.sort = data["sort"]
    if "is_active" in data and data["is_active"] is not None:
        row.is_active = bool(data["is_active"])
    _commit_or_400(db, "流程节点 slug 已存在")
    db.refresh(row)
    return _to_node_out(row)


@router.delete("/admin/workflow-nodes/{node_id}")
def admin_delete_workflow_node(
    node_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_node_or_404(db, node_id)
    db.query(TrainingPathStep).filter(TrainingPathStep.node_id == node_id).delete(
        synchronize_session=False
    )
    db.delete(row)
    db.commit()
    return {"success": True}


@router.post(
    "/admin/workflow-nodes/{node_id}/links",
    response_model=WorkflowNodeLinkOut,
)
def admin_create_workflow_node_link(
    node_id: int,
    payload: WorkflowNodeLinkCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    _get_node_or_404(db, node_id)
    link_type, url = _clean_workflow_link_url(payload.link_type, payload.url)
    row = WorkflowNodeLink(
        node_id=node_id,
        label=_clean_required_text(payload.label, "链接名称不能为空"),
        url=url,
        link_type=link_type,
        description=_clean_optional_text(payload.description),
        sort=payload.sort or 0,
        is_primary=bool(payload.is_primary),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _to_link_out(row)


@router.put(
    "/admin/workflow-node-links/{link_id}",
    response_model=WorkflowNodeLinkOut,
)
def admin_update_workflow_node_link(
    link_id: int,
    payload: WorkflowNodeLinkUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_link_or_404(db, link_id)
    data = _payload_data(payload)
    next_link_type = data.get("link_type", row.link_type)
    next_url = data.get("url", row.url)
    if "link_type" in data or "url" in data:
        next_link_type, next_url = _clean_workflow_link_url(next_link_type, next_url)
    if "label" in data:
        row.label = _clean_required_text(data["label"], "链接名称不能为空")
    if "url" in data:
        row.url = next_url
    if "link_type" in data:
        row.link_type = next_link_type
    if "description" in data:
        row.description = _clean_optional_text(data["description"])
    if "sort" in data and data["sort"] is not None:
        row.sort = data["sort"]
    if "is_primary" in data and data["is_primary"] is not None:
        row.is_primary = bool(data["is_primary"])
    db.commit()
    db.refresh(row)
    return _to_link_out(row)


@router.delete("/admin/workflow-node-links/{link_id}")
def admin_delete_workflow_node_link(
    link_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_link_or_404(db, link_id)
    db.delete(row)
    db.commit()
    return {"success": True}


@router.post(
    "/admin/workflow-nodes/{node_id}/documents",
    response_model=WorkflowNodeDocumentOut,
)
def admin_create_workflow_node_document(
    node_id: int,
    payload: WorkflowNodeDocumentCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    _get_node_or_404(db, node_id)
    document = db.query(Document).filter(Document.id == payload.document_id).first()
    if not document:
        raise HTTPException(404, "文档不存在")
    exists = (
        db.query(WorkflowNodeDocument)
        .filter(
            WorkflowNodeDocument.node_id == node_id,
            WorkflowNodeDocument.document_id == payload.document_id,
        )
        .first()
    )
    if exists:
        raise HTTPException(400, "该流程节点已关联该文档")
    row = WorkflowNodeDocument(
        node_id=node_id,
        document_id=payload.document_id,
        sort=payload.sort or 0,
    )
    db.add(row)
    _commit_or_400(db, "该流程节点已关联该文档")
    db.refresh(row)
    return _to_node_document_out(row)


@router.put(
    "/admin/workflow-node-documents/{assoc_id}",
    response_model=WorkflowNodeDocumentOut,
)
def admin_update_workflow_node_document(
    assoc_id: int,
    payload: WorkflowNodeDocumentUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_node_document_or_404(db, assoc_id)
    data = _payload_data(payload)
    if "document_id" in data and data["document_id"] is not None:
        document = db.query(Document).filter(Document.id == data["document_id"]).first()
        if not document:
            raise HTTPException(404, "文档不存在")
        exists = (
            db.query(WorkflowNodeDocument)
            .filter(
                WorkflowNodeDocument.node_id == row.node_id,
                WorkflowNodeDocument.document_id == data["document_id"],
                WorkflowNodeDocument.id != assoc_id,
            )
            .first()
        )
        if exists:
            raise HTTPException(400, "该流程节点已关联该文档")
        row.document_id = data["document_id"]
    if "sort" in data and data["sort"] is not None:
        row.sort = data["sort"]
    _commit_or_400(db, "该流程节点已关联该文档")
    db.refresh(row)
    return _to_node_document_out(row)


@router.delete("/admin/workflow-node-documents/{assoc_id}")
def admin_delete_workflow_node_document(
    assoc_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_node_document_or_404(db, assoc_id)
    db.delete(row)
    db.commit()
    return {"success": True}


@router.get("/admin/training-paths", response_model=List[TrainingPathOut])
def admin_list_training_paths(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    rows = (
        db.query(TrainingPath)
        .order_by(TrainingPath.sort.asc(), TrainingPath.id.asc())
        .all()
    )
    return [_to_path_out(row) for row in rows]


@router.get("/admin/training-paths/{path_id}", response_model=TrainingPathOut)
def admin_get_training_path(
    path_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    return _to_path_out(_get_path_or_404(db, path_id))


@router.post("/admin/training-paths", response_model=TrainingPathOut)
def admin_create_training_path(
    payload: TrainingPathCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    values = _training_path_values(payload)
    if db.query(TrainingPath).filter(TrainingPath.slug == values["slug"]).first():
        raise HTTPException(400, "培训路径 slug 已存在")
    row = TrainingPath(**values)
    db.add(row)
    _commit_or_400(db, "培训路径 slug 已存在")
    db.refresh(row)
    return _to_path_out(row)


@router.put("/admin/training-paths/{path_id}", response_model=TrainingPathOut)
def admin_update_training_path(
    path_id: int,
    payload: TrainingPathUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_path_or_404(db, path_id)
    data = _payload_data(payload)
    if "slug" in data:
        slug = _clean_required_text(data["slug"], "培训路径 slug 不能为空")
        exists = (
            db.query(TrainingPath)
            .filter(TrainingPath.slug == slug, TrainingPath.id != path_id)
            .first()
        )
        if exists:
            raise HTTPException(400, "培训路径 slug 已存在")
        row.slug = slug
    if "title" in data:
        row.title = _clean_required_text(data["title"], "培训路径标题不能为空")
    if "role" in data:
        row.role = _clean_text(data["role"])
    if "description" in data:
        row.description = _clean_text(data["description"])
    if "sort" in data and data["sort"] is not None:
        row.sort = data["sort"]
    if "is_active" in data and data["is_active"] is not None:
        row.is_active = bool(data["is_active"])
    _commit_or_400(db, "培训路径 slug 已存在")
    db.refresh(row)
    return _to_path_out(row)


@router.delete("/admin/training-paths/{path_id}")
def admin_delete_training_path(
    path_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_path_or_404(db, path_id)
    db.delete(row)
    db.commit()
    return {"success": True}


@router.post(
    "/admin/training-paths/{path_id}/steps",
    response_model=TrainingPathStepOut,
)
def admin_create_training_path_step(
    path_id: int,
    payload: TrainingPathStepCreate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    _get_path_or_404(db, path_id)
    _get_node_or_404(db, payload.node_id)
    row = TrainingPathStep(
        path_id=path_id,
        node_id=payload.node_id,
        title_override=_clean_optional_text(payload.title_override),
        training_note=_clean_text(payload.training_note),
        sort=payload.sort or 0,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _to_step_out(row)


@router.put(
    "/admin/training-path-steps/{step_id}",
    response_model=TrainingPathStepOut,
)
def admin_update_training_path_step(
    step_id: int,
    payload: TrainingPathStepUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_step_or_404(db, step_id)
    data = _payload_data(payload)
    if "node_id" in data and data["node_id"] is not None:
        _get_node_or_404(db, data["node_id"])
        row.node_id = data["node_id"]
    if "title_override" in data:
        row.title_override = _clean_optional_text(data["title_override"])
    if "training_note" in data:
        row.training_note = _clean_text(data["training_note"])
    if "sort" in data and data["sort"] is not None:
        row.sort = data["sort"]
    db.commit()
    db.refresh(row)
    return _to_step_out(row)


@router.delete("/admin/training-path-steps/{step_id}")
def admin_delete_training_path_step(
    step_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = _get_step_or_404(db, step_id)
    db.delete(row)
    db.commit()
    return {"success": True}


@router.post("/admin/upload-image")
async def admin_upload_image(
    file: UploadFile = File(...),
    _: User = Depends(require_admin),
):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in _IMAGE_FORMATS:
        raise HTTPException(
            400, f"仅支持图片格式:{'/'.join(sorted(e.lstrip('.') for e in _IMAGE_FORMATS))}"
        )
    raw = await file.read(_IMAGE_MAX_BYTES + 1)
    if len(raw) > _IMAGE_MAX_BYTES:
        raise HTTPException(413, "图片过大(>10MB)")
    url = await run_in_threadpool(_store_public_image, raw, _IMAGE_FORMATS[ext])
    return {"name": file.filename, "url": url, "size": len(raw)}


@router.put("/{doc_id}", response_model=DocumentOut)
def update_document(
    doc_id: int,
    payload: DocumentUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = db.query(Document).filter(Document.id == doc_id).first()
    if not row:
        raise HTTPException(404, "文档不存在")

    data = _payload_data(payload)
    if "url" in data:
        url = _require_http_url(data["url"])
        row.url = url
        row.doc_type = detect_doc_type(url)  
    if "title" in data and data["title"] is not None:
        row.title = data["title"].strip()
    if "category" in data:
        row.category = _clean_category(data["category"])
    if "description" in data:
        row.description = data["description"] or None
    if "sort" in data and data["sort"] is not None:
        row.sort = data["sort"]
    db.commit()
    db.refresh(row)
    return _to_out(row)


@router.delete("/{doc_id}")
def delete_document(
    doc_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    row = db.query(Document).filter(Document.id == doc_id).first()
    if not row:
        raise HTTPException(404, "文档不存在")
    db.delete(row)
    db.commit()
    return {"success": True}
