"""See the collaboration README for environment and data scope."""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from database import get_db
from auth.models import User
from auth.dependencies import get_current_active_user

from brand_generator.models import BrandRecord
from brand_generator.schemas import (
    GenerateRequest,
    GenerateResponse,
    BrandItem,
    RecordCreate,
    BrandRecordRow,
    RecordUpdate,
    HistoryListResponse,
    ReportUploadResponse,
    generate_brand_name,
    build_wipo_url,
)
from brand_generator import storage as report_storage


router = APIRouter(prefix="/api/brand-generator", tags=["Brand Generator"])


class StatsResponse(BaseModel):
    """团队累计统计 — 给 Hero KPI 用。"""
    usable: int
    unusable: int
    used: int
    total: int
    mine: int  


def _rel_to_url(rel: Optional[str]) -> Optional[str]:
    """
    DB 存的相对路径 → 前端可用的 URL 路径。
    main.py 已挂 app.mount("/static", ...),所以 "static/brand-generator/..." → "/static/brand-generator/..."。
    """
    if not rel:
        return None
    return "/" + rel.lstrip("/")


def _to_row(r: BrandRecord, current_user_id: int) -> BrandRecordRow:
    """
    BrandRecord(SQLAlchemy)→ BrandRecordRow(Pydantic),统一处理 is_mine + report URL 映射。
    任何 endpoint 给前端返回 row 都要走这个 helper,避免 report_* 字段被漏掉。
    """
    out = BrandRecordRow.model_validate(r)
    out.is_mine = (r.user_id == current_user_id)
    out.report_image_url = _rel_to_url(r.report_image_path)
    out.report_pdf_url = _rel_to_url(r.report_pdf_path)
    out.report_uploaded_at = r.report_uploaded_at
    return out


@router.post("/generate", response_model=GenerateResponse)
def generate_brands(
    payload: GenerateRequest,
    user: User = Depends(get_current_active_user),
):
    """
    生成 N 个商标名(默认 12,范围 1-30),每个附带 WIPO 搜索链接。
    不落库,纯生成。前端在卡片被标记/移除后会用 count=1 补一张。
    """
    names = generate_brand_name(payload.count)
    items = [
        BrandItem(name=name, wipo_url=build_wipo_url(name))
        for name in names
    ]
    return GenerateResponse(items=items)


@router.get("/stats", response_model=StatsResponse)
def get_stats(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """
    团队累计统计 — Hero KPI strip 用。一次 SQL 聚合,O(N) GROUP BY,小表无压力。
    """
    rows = (
        db.query(BrandRecord.status, func.count(BrandRecord.id))
          .group_by(BrandRecord.status)
          .all()
    )
    counts = {status: int(n) for status, n in rows}
    mine_total = (
        db.query(func.count(BrandRecord.id))
          .filter(BrandRecord.user_id == user.id)
          .scalar() or 0
    )
    return StatsResponse(
        usable=counts.get("usable", 0),
        unusable=counts.get("unusable", 0),
        used=counts.get("used", 0),
        total=sum(counts.values()),
        mine=int(mine_total),
    )


@router.post("/records", response_model=BrandRecordRow)
def create_record(
    payload: RecordCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """记录用户对某个商标名的评估结果。"""
    row = BrandRecord(
        user_id=user.id,
        user_name=user.full_name or user.username or "",
        brand_name=payload.brand_name,
        wipo_url=payload.wipo_url,
        status=payload.status,
        notes=payload.notes,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _to_row(row, user.id)


@router.get("/records", response_model=HistoryListResponse)
def list_records(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: Optional[str] = Query(None, description="usable / unusable / used"),
    mine_only: bool = Query(False, description="只看自己产生的记录"),
):
    """
    分页查询商标名操作记录。

    **团队视野**:默认返回所有用户的记录(协作场景);可通过 mine_only=true
    切换到仅自己。每条 row 带 is_mine 字段标识所有权,前端据此控制删除按钮。
    """
    qry = db.query(BrandRecord)
    if mine_only:
        qry = qry.filter(BrandRecord.user_id == user.id)
    if status:
        qry = qry.filter(BrandRecord.status == status)

    total = qry.count()
    rows = (
        qry.order_by(BrandRecord.created_at.desc(), BrandRecord.id.desc())
           .offset(offset)
           .limit(limit)
           .all()
    )

    items = [_to_row(r, user.id) for r in rows]

    return HistoryListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.put("/records/{record_id}", response_model=BrandRecordRow)
def update_record(
    record_id: int,
    payload: RecordUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """
    更新某条记录的状态/备注。

    **团队协作**:任何登录用户都能改 — 典型用例:A 标了"可用",B 在 WIPO
    复查后可直接升级为"已使用"。is_mine 仅影响删除按钮,不影响状态更新。
    """
    row = db.query(BrandRecord).filter(BrandRecord.id == record_id).first()
    if not row:
        raise HTTPException(404, "记录不存在")
    if payload.status is not None:
        row.status = payload.status
    if payload.notes is not None:
        row.notes = payload.notes
    db.commit()
    db.refresh(row)
    return _to_row(row, user.id)


@router.delete("/records/{record_id}")
def delete_record(
    record_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """
    删除一条记录。

    v5: 取消了「仅创建人可删」限制 — 本工具实际上是私人 / 小团队使用,
    所有登录用户都能删任意记录。需要恢复多人协作保护时,补回:
        if row.user_id != user.id:
            raise HTTPException(403, "只能删除自己创建的记录")
    """
    row = db.query(BrandRecord).filter(BrandRecord.id == record_id).first()
    if not row:
        raise HTTPException(404, "记录不存在")
    db.delete(row)
    db.commit()
    return {"success": True}


@router.post("/records/upload-report", response_model=ReportUploadResponse)
async def upload_report(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """
    上传单个 PDF 核名报告。

    工作流:
      1. 从原文件名解析商标名("GALAVMON的核名报告(1).pdf" → "GALAVMON")
      2. case-insensitive 查 brand_records:
         - 命中 → 更新该条 status=used + report_* 字段
         - 未命中 → 新建一条 brand_name=原大小写 / status=used / wipo_url=自动生成
      3. 文件落盘 + 调 pdf_region 裁出截图
      4. 返回 ReportUploadResponse,前端据此 toast 和刷列表

    批量场景下,前端串行调本端点 — 单个失败不影响其他。
    """
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "仅接受 .pdf 文件")

    content = await file.read()

    try:
        rel_pdf, rel_img, brand_name = report_storage.save_report(content, file.filename)
    except report_storage.StorageError as e:
        
        raise HTTPException(400, f"[{e.error_type}] {e.message}")

    
    
    existing = (
        db.query(BrandRecord)
          .filter(func.lower(BrandRecord.brand_name) == brand_name.lower())
          .order_by(BrandRecord.created_at.desc())
          .first()
    )
    now = datetime.now()

    if existing is not None:
        
        
        if existing.status != "used":
            existing.status = "sent"
        existing.report_pdf_path = rel_pdf
        existing.report_image_path = rel_img
        existing.report_uploaded_at = now
        
        db.commit()
        db.refresh(existing)
        row = existing
        was_new = False
    else:
        
        row = BrandRecord(
            user_id=user.id,
            user_name=user.full_name or user.username or "",
            brand_name=brand_name,            
            wipo_url=build_wipo_url(brand_name),
            status="sent",
            notes="",
            report_pdf_path=rel_pdf,
            report_image_path=rel_img,
            report_uploaded_at=now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        was_new = True

    return ReportUploadResponse(
        record_id=row.id,
        brand_name=row.brand_name,
        was_new_record=was_new,
        status=row.status,
        report_image_url=_rel_to_url(row.report_image_path) or "",
        report_pdf_url=_rel_to_url(row.report_pdf_path) or "",
        report_uploaded_at=row.report_uploaded_at,
    )