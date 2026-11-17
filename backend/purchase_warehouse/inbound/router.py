"""See the collaboration README for environment and data scope."""
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from database import get_db
from portal.menu_access import require_menu

from . import service
from .schemas import (
    InboundRecordOut,
    InboundSubmitRequest,
    ProcessOrderOut,
    ReconcileRow,
    ShelfIn,
    ShelfOut,
)

router = APIRouter(
    prefix="/api/purchase-warehouse/inbound",
    tags=["云仓入库"],
    dependencies=[Depends(require_menu("warehouse_inbound"))],
)


@contextmanager
def _guard(db: Session, action: str):
    """400 与 500 的分流闸。每个会写库的端点都包一层。

    🔴 **只放行 `InboundError` 的中文原文。** 裸 `ValueError` 走 500 固定文案 +
       原文只进服务端日志 —— `ValueError` 是 Python 里最常见的异常之一(日期解析、
       `int()` 转换、第三方库参数校验都抛它),写成 `except ValueError` 就原样回,
       哪天某个库在里面抛一句英文,那串技术信息会直接显示在**现场入库员的手机屏**上。
       口径与 assembly/router.py 一致,理由见 service.InboundError 的 docstring。
    """
    try:
        yield
    except service.InboundDuplicateSuspect as exc:
        
        
        
        db.rollback()
        raise HTTPException(status_code=409, detail=exc.payload)
    except service.InboundError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        print(f"[pw-inbound] {action}失败: {exc}")
        raise HTTPException(status_code=500, detail=f"{action}失败,请重试")






def _push_after_response(record_id: int) -> None:
    """响应发走之后再报领星(BackgroundTasks 回调)。**自带 session**。

    🔴 不能用端点那个 `db` —— `get_db` 的 `finally: db.close()` 在响应返回时就跑了,
       后台任务拿到的是一个已关闭的 session。

    走 `retry_inbound_push` 而不是直接 push:它复用行上存着的幂等码、已经拿到单号的
    直接跳过、组合品只补没成的那几步 —— 正好就是「第一次推送」要的语义,
    也让这条路和「手动重推 / 补推 job」共用同一份逻辑。

    **从不上抛**:后台任务抛异常只会打进日志,现场早就拿到 200 走人了。失败的记录
    留在「领星失败」列表里,补推 job(jobs.resync_failed_inbound)会自己捡回去。
    """
    from database import SessionLocal

    if SessionLocal is None:
        print("[pw-inbound] 后台推领星: SessionLocal 为 None,跳过(补推 job 兜底)")
        return
    db = SessionLocal()
    try:
        service.retry_inbound_push(db, record_id)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        print(f"[pw-inbound] 后台推领星失败(记录 {record_id}): {exc}")
    finally:
        db.close()


@router.post("/records", response_model=InboundRecordOut)
def submit_inbound(
    req: InboundSubmitRequest,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    with _guard(db, "入库提交"):
        
        out = service.submit_inbound(
            db, req.unit_id, req.shelf_code, req.good_num, req.bad_num, user,
            push=False,
            
            force=req.force,
            force_reason=req.force_reason,
        )
    
    bg.add_task(_push_after_response, int(out["id"]))
    return out


@router.post("/records/{record_id}/retry", response_model=InboundRecordOut)
def retry_inbound_push(
    record_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """重推一条没报成的入库记录。**复用原幂等码,绝不生成新的**(换一个就是重复建单)。

    已经拿到 `lingxing_order_sn` 的记录在 service 里就被挡住,一个请求都不会发出去。
    """
    with _guard(db, "重推领星"):
        out = service.retry_inbound_push(db, record_id)
    return out


@router.post("/records/{record_id}/offline-complete", response_model=InboundRecordOut)
def complete_inbound_offline(
    record_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    from . import reconciliation
    with _guard(db, "确认已在领星处理"):
        return reconciliation.complete_offline(db, record_id, user)


@router.get("/records", response_model=List[InboundRecordOut])
def list_records(
    lingxing_failed: bool = Query(False, description="只看还没拿到领星单号的(可重推)"),
    sku: Optional[str] = Query(None, max_length=255, description="**精确**匹配,现场扫出来的整串"),
    unit_id: Optional[int] = Query(
        None, gt=0,
        description="只看这一个质检单元(面单)的记录 —— 现场扫完面单先看它已经入过几笔",
    ),
    keyword: Optional[str] = Query(None, max_length=255, description="SKU / 采购单号 模糊匹配"),
    operator: Optional[str] = Query(None, max_length=64, description="操作人姓名 模糊匹配"),
    date_from: Optional[date] = Query(None, description="起始日(含)"),
    date_to: Optional[date] = Query(None, description="结束日(含)"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """入库记录列表,最新的在前。每行自带 `shelf_code`(货放在哪个架子上)。

    筛选口径全在 service.list_records,本层只做**日期的闭/开区间换算**:
    `date_to` 对用户是**含当天**的,转成开区间要 +1 天(同 receiving 的 `_filters`)——
    否则选「到 8-15」会漏掉 8-15 当天的记录,这是最容易被投诉的那种边界错。
    """
    return service.list_records(
        db,
        sku=sku,
        unit_id=unit_id,
        offset=offset,
        limit=limit,
        keyword=keyword,
        operator=operator,
        date_from=datetime.combine(date_from, time.min) if date_from else None,
        date_to=(
            datetime.combine(date_to, time.min) + timedelta(days=1) if date_to else None
        ),
        lingxing_failed=lingxing_failed,
    )


@router.get("/reconcile", response_model=List[ReconcileRow])
def reconcile_inbound(
    only_diff: bool = Query(False, description="只看差额不为 0(含算不出来)的"),
    date_from: Optional[date] = Query(None, description="起始日(含)"),
    date_to: Optional[date] = Query(None, description="结束日(含)"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """数量核对 —— **一行一个质检单元**,应做 / 应收 / 实入三个数放一起对。

    这是入库的最后一道关(交接单 §5)。差额不为 0 的原因按可能性排:
    还没入完(分货架多次提交,正常)/ 有「留仓待定」的异常没结论 / 补货还没到 /
    入库手填数字错了。

    ⚠️ 「应做」与「应收」的差是**另一件事** —— 采购没到齐或质检没做完,
       不该由入库来追。两个数都摆出来即可。

    日期换算同 `/records`:`date_to` 对用户含当天,转开区间要 +1 天。
    """
    return service.reconcile_inbound(
        db,
        only_diff=only_diff,
        date_from=datetime.combine(date_from, time.min) if date_from else None,
        date_to=(
            datetime.combine(date_to, time.min) + timedelta(days=1) if date_to else None
        ),
        offset=offset,
        limit=limit,
    )






@router.get("/shelves", response_model=List[ShelfOut])
def list_shelves(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    return service.list_shelves(db)


@router.get("/shelves/labels.pdf")
def shelf_labels_pdf(
    ids: str = Query("", max_length=2048, description="货架 id,逗号分隔;空 = 全部"),
    w: float = Query(80.0, description="实际热敏纸宽(mm)"),
    h: float = Query(40.0, description="实际热敏纸高(mm)"),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    from fastapi import Response

    from . import labels_pdf

    rows = service.list_shelves(db)
    picked = {int(x) for x in ids.replace("，", ",").split(",") if x.strip().isdigit()}
    if picked:
        
        rows = [r for r in rows if r["id"] in picked]

    with _guard(db, "生成货架标签"):
        blob = labels_pdf.build_pdf(rows, w=w, h=h)
    return Response(
        content=blob,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="shelf-labels.pdf"'},
    )


@router.post("/shelves", response_model=ShelfOut)
def create_shelf(
    req: ShelfIn,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    with _guard(db, "新增货架"):
        out = service.create_shelf(db, req.name)
        db.commit()
    return out


@router.put("/shelves/{shelf_id}", response_model=ShelfOut)
def rename_shelf(
    shelf_id: int,
    req: ShelfIn,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """改名 —— **只改别名,条形码不动,入库记录一行都不用改**。

    历史记录会自动显示新别名(列表页按条形码反查),架子上的标签也不用重印。
    """
    with _guard(db, "货架改名"):
        out = service.rename_shelf(db, shelf_id, req.name)
        db.commit()
    return out


@router.delete("/shelves/{shelf_id}")
def delete_shelf(
    shelf_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    with _guard(db, "删除货架"):
        out = service.delete_shelf(db, shelf_id)
        db.commit()
    return out






@router.get("/process-orders", response_model=List[ProcessOrderOut])
def list_process_orders(
    status: Optional[str] = Query(None, max_length=16),
    ptp_no: Optional[str] = Query(None, max_length=64),
    stale_first: bool = Query(False, description="最久没动的排最前(后台页的盯办视图)"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    return service.list_process_orders(
        db,
        status=status,
        ptp_no=ptp_no,
        stale_first=stale_first,
        offset=offset,
        limit=limit,
    )


@router.post("/process-orders/{process_order_id}/done", response_model=ProcessOrderOut)
def mark_process_order_done(
    process_order_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    with _guard(db, "标记加工单完成"):
        out = service.mark_process_order_done(db, process_order_id, user)
        db.commit()
    return out
