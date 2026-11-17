
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import io
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from starlette.concurrency import run_in_threadpool

from auth.models import User
from auth.utils import is_admin
from listing.db import get_db_engine
from listing.services.bulk_build import parser as P
from listing.services.bulk_build import queue as Q
from listing.services.bulk_build import schema as BS
from listing.services.bulk_build import variation as _V
from listing.services.bulk_build import store as ST
from listing.services.bulk_build import retry_policy
from portal.menu_access import require_menu_eager

router = APIRouter(prefix="/api/listing/bulk", tags=["listing-bulk"])





_menu_dep = require_menu_eager("listing")

MAX_UPLOAD_BYTES = 8 * 1024 * 1024      
MAX_ROWS = 2000                          


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row_ids: List[StrictInt] = Field(min_length=1, max_length=MAX_ROWS)
    acknowledge_manual: bool = False


def _actor(u: User) -> tuple:
    return (getattr(u, "full_name", "") or getattr(u, "username", "") or "",
            str(getattr(u, "uid", "") or getattr(u, "id", "") or ""))


def _owner_uid(user: User) -> str:
    uid = _actor(user)[1]
    if not uid:
        raise HTTPException(403, "无法确认当前账号的任务归属")
    return uid


def _owned_batch(engine, batch_id: int, user: User, *, allow_admin_read: bool = False) -> dict:
    uid = _owner_uid(user)
    batch = ST.get_batch(engine, batch_id)
    
    if not batch or (str(batch.get("uploader_uid") or "") != uid and
                     not (allow_admin_read and is_admin(user))):
        raise HTTPException(404, "批次不存在或不属于当前账号")
    return batch


@router.get("/template")
async def download_template(_: User = Depends(_menu_dep)):
    """下载填写模板。★ 列定义直接来自 bulk_build.schema,永远和解析器一致。"""
    buf = await run_in_threadpool(_build_template_bytes)
    return StreamingResponse(
        io.BytesIO(buf),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="bulk_listing_template.xlsx"'},
    )


def _build_template_bytes() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    from sqlalchemy import text

    engine = get_db_engine()
    with engine.connect() as c:
        shops = [dict(r) for r in c.execute(text("""
            SELECT s.id shop_id, s.Shop_Name nm, s.marketplace_id mk
            FROM amz_shop_list s JOIN sp_shop_auth a
              ON a.name = s.Shop_Name AND a.marketplace_id = s.marketplace_id AND a.is_active = 1
            ORDER BY s.Shop_Name
        """)).mappings()]

    HDR = Font(bold=True, color="FFFFFF", size=11)
    FILL = {"req": PatternFill("solid", fgColor="C0392B"),
            "opt": PatternFill("solid", fgColor="2C3E50"),
            "var": PatternFill("solid", fgColor="7D3C98"),
            "copy": PatternFill("solid", fgColor="1E8449")}   
    _FALLBACK_FILL = PatternFill("solid", fgColor="2C3E50")
    THIN = Border(*[Side(style="thin", color="BDC3C7")] * 4)

    wb = Workbook()
    ws = wb.active
    ws.title = "填写"
    for i, col in enumerate(BS.COLUMNS, 1):
        cell = ws.cell(row=1, column=i, value=col.label)
        
        
        
        
        cell.font, cell.border = HDR, THIN
        cell.fill = FILL.get(col.group, _FALLBACK_FILL)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(i)].width = col.width
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"
    

    ws2 = wb.create_sheet("店铺")
    for i, h in enumerate(["店铺", "站点", "币种"], 1):
        c2 = ws2.cell(row=1, column=i, value=h)
        c2.font, c2.fill = HDR, FILL["opt"]
    for r, s in enumerate(shops, 2):
        site = BS.site_of(s["mk"])
        ws2.cell(row=r, column=1, value=s["nm"])
        ws2.cell(row=r, column=2, value=site)
        ws2.cell(row=r, column=3, value=BS.currency_for(site))
    for i, w in enumerate([16, 8, 8], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w

    idx = {c.key: i for i, c in enumerate(BS.COLUMNS, 1)}

    def letter(key):
        return get_column_letter(idx[key])

    
    for dv, key in (
        (DataValidation(type="list", formula1=f"=店铺!$A$2:$A${len(shops)+1}",
                        allow_blank=False, showErrorMessage=True,
                        errorTitle="店铺不在授权列表里",
                        error="只能从下拉里选。没有的店说明还没做 SP-API 授权。"), "shop"),
        (DataValidation(type="decimal", operator="greaterThan", formula1="0",
                        allow_blank=False, showErrorMessage=True, errorTitle="售价不对",
                        error="必须是大于 0 的数字,不要带货币符号。"), "price"),
        (DataValidation(type="list", formula1='"FBA,FBM"', allow_blank=True), "fulfillment"),
        
        
        
        
        (DataValidation(type="list", formula1=f'"{",".join(_V.COMMON_THEMES)}"',
                        allow_blank=True, showErrorMessage=False), "variation_theme"),
    ):
        ws.add_data_validation(dv)
        col = letter(key)
        dv.add(f"{col}2:{col}2000")

    ws3 = wb.create_sheet("填写说明")
    ws3.column_dimensions["A"].width = 14
    ws3.column_dimensions["B"].width = 106
    for r, col in enumerate(BS.COLUMNS, 2):
        ws3.cell(row=r, column=1, value=col.label).font = Font(bold=True)
        b = ws3.cell(row=r, column=2, value=("【必填】" if col.required else "") + col.help_text)
        b.alignment = Alignment(wrap_text=True, vertical="top")
    ws3.cell(row=1, column=2, value="批量建 Listing —— 只填机器推不出来的东西").font = \
        Font(bold=True, size=13, color="C0392B")

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


@router.post("/upload")
async def upload_batch(file: UploadFile = File(..., description="填好的 .xlsx"),
                       current_user: User = Depends(_menu_dep)):
    """上传 → 解析 → 逐行校验 → 落成 draft 批次。**不启动任何真实建品。**

    返回校验结果给前端展示,运营看完确认再点「开始跑」。
    """
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "空文件")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"文件过大(上限 {MAX_UPLOAD_BYTES // 1024 // 1024}MB)")

    name, _ = _actor(current_user)
    uid = _owner_uid(current_user)

    def _work():
        engine = get_db_engine()
        rows, errs = P.parse_workbook(raw)
        if errs:
            return {"ok": False, "errors": errs}
        if not rows:
            return {"ok": False, "errors": ["表里没有任何数据行"]}
        if len(rows) > MAX_ROWS:
            return {"ok": False,
                    "errors": [f"一次最多 {MAX_ROWS} 行,当前 {len(rows)} 行 —— 请拆分后分批上传"]}
        rows = P.validate(engine, rows)
        bid = ST.create_batch(engine, file_name=file.filename or "上传.xlsx",
                              uploader=name, uploader_uid=uid, rows=rows)
        return {"ok": True, "batchId": bid,
                "total": len(rows),
                "okRows": sum(1 for r in rows if r.ok),
                "blockedRows": sum(1 for r in rows if not r.ok),
                "rows": ST.list_rows(engine, bid)}

    res = await run_in_threadpool(_work)
    if not res.get("ok"):
        raise HTTPException(400, ";".join(res.get("errors") or ["解析失败"]))
    return res


@router.get("/batches")
async def list_batches(limit: int = Query(30, ge=1, le=100),
                       page: int = Query(1, ge=1),
                       current_user: User = Depends(_menu_dep)):
    uid = _owner_uid(current_user)
    view_all = is_admin(current_user)
    result = await run_in_threadpool(ST.list_batches, get_db_engine(), limit,
                                    page=page, uploader_uid=uid, view_all=view_all)
    return {"ok": True, **result, "scope": "all" if view_all else "mine"}


@router.get("/batch/{batch_id}")
async def get_batch(batch_id: int, current_user: User = Depends(_menu_dep)):
    def _work():
        engine = get_db_engine()
        b = _owned_batch(engine, batch_id, current_user, allow_admin_read=True)
        rows = ST.list_rows(engine, batch_id)
        return {"ok": True, "batch": b, "rows": rows,
                "retry_summary": retry_policy.summarize(rows),
                "can_write": str(b.get("uploader_uid") or "") == _owner_uid(current_user)}

    return await run_in_threadpool(_work)


@router.post("/batch/{batch_id}/run")
async def run_batch(batch_id: int, background: BackgroundTasks,
                    submit: bool = Query(False, description="true=预检通过就真提交到 Amazon"),
                    limit: int = Query(0, ge=0, le=500, description="只跑前 N 行,0=全跑"),
                    current_user: User = Depends(_menu_dep)):
    """Persist intent atomically; HTTP requests never execute a runner."""
    name, _uid = _actor(current_user)

    def _work():
        engine = get_db_engine()
        _owned_batch(engine, batch_id, current_user)
        return Q.enqueue(engine, batch_id, submit=submit, limit=limit, requested_by=name)

    try:
        result = await run_in_threadpool(_work)
    except Q.QueueConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except Q.QueueUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "batchId": batch_id, **result, "status": "queued",
            "submit": submit, "limit": limit, "by": name,
            "note": "已持久化排队，等待调度器；不确定的提交只回查，不重复上架"}


@router.post("/batch/{batch_id}/retry-failed")
async def retry_failed(batch_id: int,
                       includeNeedImage: bool = Query(
                           False, description="连「待补图」的行一起重跑(美工补完图之后用)"),
                       current_user: User = Depends(_menu_dep),
                       payload: Optional[RetryRequest] = None):
    """Reset safe failures only; selection and manual acknowledgement never authorize a PUT."""
    def _work():
        engine = get_db_engine()
        _owned_batch(engine, batch_id, current_user)
        selection = ({"row_ids": payload.row_ids, "acknowledge_manual": payload.acknowledge_manual}
                     if payload is not None else {})
        return Q.retry_failed(engine, batch_id, include_need_image=includeNeedImage,
                              requested_by=_actor(current_user)[0], **selection)

    try:
        n = await run_in_threadpool(_work)
    except Q.QueueConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except Q.QueueUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "reset": n}
