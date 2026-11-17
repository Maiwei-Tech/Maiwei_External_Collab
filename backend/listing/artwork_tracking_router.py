"""Precision artwork tracking. Writes stay in Portal tracking records only."""
from io import BytesIO
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.models import User
from auth.developer_grant import product_developer_scope_names
from database import get_db
from listing.artwork_tracking_models import ArtworkTrackingRecord
from listing.artwork_tracking_schemas import (
    SaveHistory, TrackingFields, TrackingRecordFields, UpdateCompletion, UpdateTracking,
)
from listing.db import get_db_engine
from listing.services import artwork_tracking as service
from listing.services import artwork_manager_access
from portal.menu_access import require_any_menu

router = APIRouter(prefix="/api/listing/artwork-tracking", tags=["精铺任务跟进"])
menu = require_any_menu("listing", "listing_artwork")


def request_db(db: Session = Depends(get_db)):
    try:
        yield db
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "精铺跟进数据暂不可用，请确认数据库迁移完成后重试") from None


def access(user, db):
    from listing import artwork_additional_router as additional
    if not user.is_active:
        raise HTTPException(403, "账号已停用")
    manager = additional._is_manager(user) or artwork_manager_access.is_reviewer(db, user.id)
    roster = additional._designers(db)
    precision_roster = [row for row in roster if row["businessLine"] == "jingpu"]
    artist = any(row["id"] == user.id and row["businessLine"] == "jingpu" for row in roster)
    
    operations = not any(row["id"] == user.id for row in roster) and additional._can_create(user, db)
    if not (manager or artist or operations):
        raise HTTPException(403, "无精铺任务跟进权限")
    return {"userId": user.id, "name": user.full_name or "", "canManage": manager,
            "artist": artist, "operations": operations,
            "uniqueArtistName": bool(user.full_name) and sum(row["name"] == user.full_name for row in roster) == 1,
            "activeDesigners": precision_roster,
            "developerNames": product_developer_scope_names(user, db) if operations and not manager else [],
            "designers": precision_roster if manager else []}


def manager_access(user, db):
    rights = access(user, db)
    if not rights["canManage"]:
        raise HTTPException(403, "只有美工主管可以维护跟进资料和补登记历史")
    return rights


class Filters(BaseModel):
    search: str = Field("", max_length=160)
    month: str = Field("", pattern=r"^(?:[1-9][0-9]{3}-(?:0[1-9]|1[0-2]))?$")
    completionMonth: str = Field("", pattern=r"^(?:[1-9][0-9]{3}-(?:0[1-9]|1[0-2]))?$")
    designer: str = Field("", max_length=160)
    developer: str = Field("", max_length=160)
    team: str = Field("", max_length=160)
    status: Literal["", "pending", "assigned", "uploading", "review", "rejected", "done",
                    "delivered", "cancelled", "historical", "archived"] = ""
    deliverableType: Literal["", "standard", "aplus", "premium_aplus", "unknown"] = ""
    source: Literal["", "task", "group", "additional", "history"] = ""
    overdue: bool = False

def items_for(user, db, view_designer=""):
    rights = access(user, db)
    if view_designer:
        if rights["canManage"]:
            selected = next((row for row in rights["designers"] if row["name"] == view_designer), None)
            if selected is None:
                raise HTTPException(403, "请选择当前在职的精铺美工")
            rights = {**rights, "viewDesigner": selected}
        elif not rights["artist"] or view_designer != rights["name"]:
            raise HTTPException(403, "只能查看分配给本人的精铺任务")
    try:
        return rights, service.list_items(db, get_db_engine(), rights)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/context")
def context(user: User = Depends(menu), db: Session = Depends(request_db)):
    rights = access(user, db)
    return {key: rights[key] for key in ("userId", "canManage", "designers")}


@router.get("")
def listing(filters: Filters = Depends(), page: int = Query(1, ge=1), pageSize: int = Query(30, ge=1, le=100),
            viewDesigner: str = Query("", max_length=160),
            user: User = Depends(menu), db: Session = Depends(request_db)):
    rights, items = items_for(user, db, viewDesigner)
    selected = service.filter_items(items, **filters.model_dump())
    designers = sorted({row["name"] for row in rights["activeDesigners"]})
    if rights.get("viewDesigner"):
        designers = [rights["viewDesigner"]["name"]]
    elif not rights["canManage"]:
        visible_names = ({rights["name"]} if rights["artist"] and rights["uniqueArtistName"]
                         else {i["designer"] for i in items})
        designers = [name for name in designers if name in visible_names]
    return {"items": selected[(page - 1) * pageSize:page * pageSize], "total": len(selected),
            "summary": service.summary(selected), "canManage": rights["canManage"],
            "options": {"designers": designers,
                        "developers": sorted({d for i in items for d in i["developers"] if d}),
                        "teams": sorted({i["team"] for i in items if i["team"]})}}


@router.get("/export")
def export(filters: Filters = Depends(), viewDesigner: str = Query("", max_length=160),
           user: User = Depends(menu), db: Session = Depends(request_db)):
    manager_access(user, db)
    _, items = items_for(user, db, viewDesigner)
    selected = service.filter_items(items, **filters.model_dump())
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    book = Workbook()
    sheet = book.active
    sheet.title = "精铺任务跟进"
    headers = ["任务编号", "来源", "关联 SKU", "产品名称", "开发人", "图片语言", "作图类型", "有无样品",
               "图片责任人", "图片对接人", "团队", "状态", "计划完成日期", "实际交付时间", "预估套数",
               "已交付套数（非结算值）", "团队总表", "单个需求表", "跟进备注", "历史来源凭据", "完成日期（手填）"]
    sheet.append(headers)
    sources = {"task": "系统任务", "group": "关联组", "additional": "追加需求", "history": "历史补登记（不计绩效）"}
    types = {"standard": "主副图", "aplus": "普通 A+", "premium_aplus": "高级 A+", "unknown": "待核实"}
    for item in selected:
        sheet.append([item["key"], sources[item["source"]], "\n".join(item["skus"]), item["productName"],
                      item["developer"], item["imageLanguage"], types.get(item["deliverableType"], "待核实"),
                      {"yes": "是", "no": "否", "unknown": "待确认"}[item["sample"]], item["designer"],
                      item["contact"], item["team"], item["statusLabel"], item["dueDate"], item["completedAt"],
                      item["requiredSets"], item["completedSets"], item["teamUrl"], item["requirementUrl"],
                      item["note"], item.get("sourceReference", ""), item["completionDate"]])
    for row in sheet:
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"  
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="024EBA")
        sheet.column_dimensions[cell.column_letter].width = 22
    sheet.column_dimensions["C"].width = 30
    sheet.column_dimensions["D"].width = 42
    sheet.freeze_panes = "E2"
    sheet.auto_filter.ref = sheet.dimensions
    content = BytesIO()
    book.save(content)
    content.seek(0)
    return StreamingResponse(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": 'attachment; filename="jingpu-artwork-tracking.xlsx"'})


@router.get("/record")
def detail(key: str = Query(..., max_length=200), viewDesigner: str = Query("", max_length=160),
           user: User = Depends(menu), db: Session = Depends(request_db)):
    rights, items = items_for(user, db, viewDesigner)
    item = next((item for item in items if item["key"] == key), None)
    if item is None:
        raise HTTPException(404, "任务不存在或无权查看")
    record = db.get(ArtworkTrackingRecord, key)
    return {**item, "audit": record.audit if record and rights["canManage"] else []}


@router.put("/record")
def save(body: UpdateTracking, key: str = Query(..., max_length=200), user: User = Depends(menu),
         db: Session = Depends(request_db), viewDesigner: str = Query("", max_length=160)):
    manager_access(user, db)
    item = detail(key=key, viewDesigner=viewDesigner, user=user, db=db)
    if item["source"] == "history":
        raise HTTPException(422, "历史记录请使用补登记入口修改")
    try:
        row = service.save_record(db, key=key, expected_version=body.expectedVersion,
            data={"completionDate": item["completionDate"],
                  **body.model_dump(mode="json", include=set(TrackingFields.model_fields)), "team": item["team"]},
            actor=user, reason=body.reason)
        db.commit()
        return {"key": key, "version": row.version}
    except service.ConflictError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc


@router.put("/completion")
def save_completion(body: UpdateCompletion, key: str = Query(..., max_length=200),
                    user: User = Depends(menu), db: Session = Depends(request_db),
                    viewDesigner: str = Query("", max_length=160)):
    rights, items = items_for(user, db, viewDesigner)
    item = next((item for item in items if item["key"] == key), None)
    if item is None:
        raise HTTPException(404, "任务不存在或无权查看")
    if not service.can_complete(item, rights):
        raise HTTPException(403, "只能登记本人负责的有效精铺任务完成日期；历史记录由主管维护")
    
    data = {field: item[field] for field in TrackingRecordFields.model_fields}
    data["completionDate"] = body.model_dump(mode="json")["completionDate"]
    try:
        row = service.save_record(db, key=key, expected_version=body.expectedVersion, data=data,
            actor=user, reason="登记完成日期" if body.completionDate else "清除完成日期")
        db.commit()
        from listing.services import artwork_completion_dates, artwork_dashboard
        artwork_completion_dates.invalidate()
        artwork_dashboard.clear_artwork_caches()
        return {"key": key, "version": row.version, "completionDate": row.data["completionDate"]}
    except service.ConflictError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc


@router.put("/history")
def save_history(body: SaveHistory, user: User = Depends(menu), db: Session = Depends(request_db)):
    manager_access(user, db)
    key = f"history:{body.requestKey}"
    data = body.model_dump(mode="json", exclude={"expectedVersion", "requestKey", "reason"})
    _, items = items_for(user, db)
    for item in items:
        if (not body.archived and item["key"] != key and item["status"] != "archived"
                and (item["source"] != "history" or item["designer"] == body.designer)
                and item["deliverableType"] == body.deliverableType
                and {sku.casefold() for sku in item["skus"]}.intersection(sku.casefold() for sku in body.skus)
                and item["completedAt"][:10] == str(body.completedDate)):
            raise HTTPException(409, f"该日期已有对应交付记录：{item['key']}，请维护原记录，不重复补登记")
    try:
        row = service.save_record(db, key=key, data=data, expected_version=body.expectedVersion,
                                  actor=user, reason=body.reason, historical=True)
        db.commit()
        return {"key": key, "version": row.version}
    except service.ConflictError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
