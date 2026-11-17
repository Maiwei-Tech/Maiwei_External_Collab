"""每日单量/库存表 —— 店铺清单的增删改查。

鉴权:读要匹配内置工具的部门/个人授权,写要 admin。
清单含运营姓名和 NAS 个人目录,接口与工具入口采用相同的授权边界。
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, selectinload

from auth.dependencies import get_current_active_user, require_admin
from auth.models import User
from auth.utils import is_admin
from database import get_db
from portal.acl import user_can_see
from portal.models import Tool

from .collector import yesterday
from .models import AmzDailySheetBatch, AmzDailySheetDelivery, AmzDailySheetRun, AmzDailySheetSettings, AmzDailySheetShop, AmzDailySheetSnapshot
from .schemas import (
    BulkEnabledIn,
    BulkEnabledOut,
    ShopCreate,
    ShopListOut,
    ShopOut,
    RunListOut,
    RunOut,
    RunRequest,
    SendSettingIn,
    SendSettingOut,
    ShopUpdate,
    SnapshotListOut,
    SnapshotOut,
)
from .service import (
    list_nas_operators,
    load_operator_folders,
    business_line,
    load_shop_teams,
    load_warehouses,
    configured_output_dir as _output_dir,
    resolve_folder,
)
from .weekly_test_router import router as weekly_test_router
from .weekly_report_router import router as weekly_report_router
from .growth_report_router import router as growth_report_router

router = APIRouter(prefix="/api/amz-daily-sheet", tags=["每日单量库存表"])
router.include_router(weekly_test_router)
router.include_router(weekly_report_router)
router.include_router(growth_report_router)


def require_read_access(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
) -> User:
    if is_admin(current_user):
        return current_user
    tools = db.query(Tool).options(selectinload(Tool.departments), selectinload(Tool.users)).filter(
        Tool.route == "/amz-daily-sheet/index", Tool.open_mode == "internal",
    ).all()
    if not any(user_can_see(current_user, tool.departments, tool.users) for tool in tools):
        raise HTTPException(403, "无每日单量库存表权限，请联系管理员在工具管理中授权")
    return current_user


def _drive_ready() -> bool:
    from config import config

    return bool(str((config.get("amz_daily_sheet") or {}).get("feishu_drive_folder_token") or "").strip())


@router.get("/send-setting", response_model=SendSettingOut)
def get_send_setting(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_read_access),
):
    row = db.get(AmzDailySheetSettings, 1)
    return SendSettingOut(enabled=bool(row and row.send_to_feishu),
                          rest_days_enabled=bool(row and row.send_on_rest_days),
                          drive_ready=_drive_ready())


@router.put("/send-setting", response_model=SendSettingOut)
def set_send_setting(
    payload: SendSettingIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    changes = payload.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="请指定要修改的发送开关")
    if any(changes.values()) and not _drive_ready():
        raise HTTPException(status_code=422, detail="先配置飞书云空间文件夹 token，才能给全部店铺发送大表")
    row = db.get(AmzDailySheetSettings, 1)
    if row is None:
        row = AmzDailySheetSettings(id=1, send_to_feishu=False, send_on_rest_days=False)
        db.add(row)
    if "enabled" in changes:
        row.send_to_feishu = payload.enabled
    if "rest_days_enabled" in changes:
        row.send_on_rest_days = payload.rest_days_enabled
    db.commit()
    return SendSettingOut(enabled=bool(row.send_to_feishu),
                          rest_days_enabled=bool(row.send_on_rest_days),
                          drive_ready=_drive_ready())


def _to_out(row: AmzDailySheetShop, folder_map, teams, warehouses=None) -> ShopOut:
    folder, source = resolve_folder(row.folder_override, row.operator_name, folder_map)
    out = ShopOut.model_validate(row)
    out.resolved_folder = folder
    out.folder_source = source
    out.team = teams.get(row.shop_name)
    out.warehouse_name = (warehouses or {}).get(str(row.local_wid or "").strip())
    out.business_line = business_line(out.warehouse_name)
    return out


def _warehouse_map() -> dict:
    try:
        return load_warehouses()
    except Exception:
        return {}


def _rows_to_out(
    rows: List[AmzDailySheetShop], warehouses: Optional[dict] = None
) -> List[ShopOut]:
    
    try:
        folder_map = load_operator_folders(r.operator_name for r in rows)
    except Exception:
        
        folder_map = {}
    try:
        teams = load_shop_teams(r.shop_name for r in rows)
    except Exception:
        
        teams = {}
    
    
    
    if warehouses is None:
        warehouses = _warehouse_map()
    return [_to_out(r, folder_map, teams, warehouses) for r in rows]


def _ordered(db: Session) -> List[AmzDailySheetShop]:
    return (
        db.query(AmzDailySheetShop)
        .order_by(
            AmzDailySheetShop.sort_order.asc(),
            AmzDailySheetShop.operator_name.asc(),
            AmzDailySheetShop.shop_name.asc(),
        )
        .all()
    )


def _assert_shop_name_free(db: Session, shop_name: str, exclude_id: int | None = None) -> None:
    q = db.query(AmzDailySheetShop).filter(AmzDailySheetShop.shop_name == shop_name)
    if exclude_id is not None:
        q = q.filter(AmzDailySheetShop.id != exclude_id)
    if q.first():
        raise HTTPException(status_code=409, detail=f"店铺 {shop_name} 已经在清单里了")


@router.get("/shops", response_model=ShopListOut)
def list_shops(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_read_access),
):
    try:
        operators = list_nas_operators()
    except Exception:
        operators = []
    
    warehouses = _warehouse_map()
    return ShopListOut(
        items=_rows_to_out(_ordered(db), warehouses),
        operators=operators,
        warehouses=warehouses,
    )


@router.post("/shops", response_model=ShopOut, status_code=201)
def create_shop(
    payload: ShopCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    _assert_shop_name_free(db, payload.shop_name)
    row = AmzDailySheetShop(**payload.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return _rows_to_out([row])[0]


@router.put("/shops/{shop_id}", response_model=ShopOut)
def update_shop(
    shop_id: int,
    payload: ShopUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    row = db.query(AmzDailySheetShop).filter(AmzDailySheetShop.id == shop_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="店铺不存在")
    _assert_shop_name_free(db, payload.shop_name, exclude_id=shop_id)
    for key, value in payload.model_dump().items():
        setattr(row, key, value)
    db.commit()
    db.refresh(row)
    return _rows_to_out([row])[0]


@router.post("/shops/bulk-enabled", response_model=BulkEnabledOut)
def bulk_set_enabled(
    payload: BulkEnabledIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """批量启用 / 停用。一次 SQL 改完,不要让前端循环发 51 个 PUT。

    ★ 只 UPDATE `enabled` 一列。整行提交的话,前端手里那份数据只要稍旧一点,
      就会把别人刚改的目录 / 口径一起覆盖回去。
    ★ 找不到的 id 不报错,放在 `missing` 里返回 —— 有人同时删了某一行不该让整批失败。
    """
    rows = (
        db.query(AmzDailySheetShop)
        .filter(AmzDailySheetShop.id.in_(payload.ids))
        .all()
    )
    found = {row.id for row in rows}
    changed = 0
    for row in rows:
        if bool(row.enabled) != payload.enabled:
            row.enabled = payload.enabled
            changed += 1
    db.commit()
    return BulkEnabledOut(
        changed=changed,
        missing=sorted(i for i in payload.ids if i not in found),
    )


@router.delete("/shops/{shop_id}", status_code=204)
def delete_shop(
    shop_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    row = db.query(AmzDailySheetShop).filter(AmzDailySheetShop.id == shop_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="店铺不存在")
    db.delete(row)
    db.commit()


@router.get("/snapshots", response_model=SnapshotListOut)
def list_snapshots(
    stat_date: Optional[date] = Query(default=None, description="默认昨天,与取数任务同口径"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_read_access),
):
    """某一天的取数结果概要。`missing` 是清单里启用、却没有快照行的店铺 —— 那是「没跑」,
    跟「跑了但一条订单都没有」(status=ok, sales_count=0)完全是两回事,不能混成一句话。"""
    stat_date = stat_date or yesterday()
    
    
    rows = (
        db.query(
            AmzDailySheetSnapshot.shop_name,
            AmzDailySheetSnapshot.stat_date,
            AmzDailySheetSnapshot.status,
            AmzDailySheetSnapshot.error,
            AmzDailySheetSnapshot.sales_count,
            AmzDailySheetSnapshot.fba_count,
            AmzDailySheetSnapshot.grade_count,
            AmzDailySheetSnapshot.grade_snapshot_date,
            AmzDailySheetSnapshot.collected_at,
        )
        .filter(AmzDailySheetSnapshot.stat_date == stat_date)
        .order_by(AmzDailySheetSnapshot.shop_name.asc())
        .all()
    )
    have = {row.shop_name for row in rows}
    enabled = (
        db.query(AmzDailySheetShop.shop_name)
        .filter(AmzDailySheetShop.enabled.is_(True))
        .order_by(AmzDailySheetShop.shop_name.asc())
        .all()
    )
    return SnapshotListOut(
        stat_date=stat_date.isoformat(),
        items=[
            SnapshotOut(
                shop_name=row.shop_name,
                stat_date=row.stat_date.isoformat(),
                status=row.status,
                error=row.error,
                sales_count=row.sales_count,
                fba_count=row.fba_count,
                grade_count=row.grade_count,
                grade_snapshot_date=(
                    row.grade_snapshot_date.isoformat() if row.grade_snapshot_date else None
                ),
                collected_at=(
                    row.collected_at.isoformat(timespec="seconds") if row.collected_at else None
                ),
            )
            for row in rows
        ],
        missing=[name for (name,) in enabled if name not in have],
    )


@router.get("/runs", response_model=RunListOut)
def list_runs(
    stat_date: Optional[date] = Query(default=None, description="默认昨天"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_read_access),
):
    """某一天的写表结果。`nas_write_enabled=false` 时产出只在 `output_dir`,运营的表没动 ——
    这个状态必须跟着结果一起返回,否则看的人会以为表已经更新了。"""
    from .service import nas_write_enabled

    stat_date = stat_date or yesterday()
    rows = (
        db.query(AmzDailySheetRun)
        .filter(AmzDailySheetRun.stat_date == stat_date)
        .order_by(AmzDailySheetRun.shop_name.asc())
        .all()
    )
    have = {row.shop_name for row in rows}
    enabled = (
        db.query(AmzDailySheetShop.shop_name)
        .filter(AmzDailySheetShop.enabled.is_(True))
        .order_by(AmzDailySheetShop.shop_name.asc())
        .all()
    )
    try:
        out_dir = str(_output_dir())
    except Exception:
        out_dir = None
    batches = (db.query(AmzDailySheetBatch)
             .filter(AmzDailySheetBatch.stat_date == stat_date)
             .order_by(AmzDailySheetBatch.created_at.desc(), AmzDailySheetBatch.id.desc())
             .all())
    batch = batches[0] if batches else None
    from .delivery_queue import duration_ms as delivery_duration
    now = datetime.now()
    deliveries = {d.shop_name: d for d in db.query(AmzDailySheetDelivery).filter_by(stat_date=stat_date)}
    
    def write_duration(item):
        if item.timing_version != 1:
            return None
        if item.finished_at is None and item.status not in ("queued", "running", "paused"):
            return None
        return max(0, int(((item.finished_at or now) - item.created_at).total_seconds() * 1000))

    def measured_sum(values):
        return None if any(value is None for value in values) else sum(values)

    write_times = [(b.trigger, write_duration(b)) for b in batches]
    daily_timing = dict(
        batch_count=len(batches),
        write_elapsed_ms=(measured_sum([ms for _, ms in write_times]) if batches or not rows else None),
        scheduled_elapsed_ms=measured_sum([ms for trigger, ms in write_times if trigger == "schedule"]),
        manual_elapsed_ms=measured_sum([ms for trigger, ms in write_times if trigger == "manual"]),
        
        
        send_duration_ms=measured_sum([
            0 if d.status == "pending" else delivery_duration(d, now)
            for d in deliveries.values()
        ]),
        send_pending=sum(d.status == "pending" for d in deliveries.values()),
        send_running=sum(d.status == "sending" for d in deliveries.values()),
        send_failed=sum(d.status in ("failed", "unknown") for d in deliveries.values()),
    )
    latest_batch = None
    if batch is not None:
        elapsed = max(0, int(((batch.finished_at or now) - batch.created_at).total_seconds() * 1000))
        batch_deliveries = [d for d in deliveries.values() if d.run_id == batch.id]
        latest_batch = dict(
            id=batch.id, status=batch.status, shop_count=len(json.loads(batch.shop_names_json)),
            elapsed_ms=elapsed,
            write_elapsed_ms=elapsed if batch.timing_version == 1 else None,
            send_duration_ms=(sum(delivery_duration(d, now) or 0 for d in batch_deliveries)
                              if batch.timing_version == 1 else None),
            send_pending=sum(d.status == "pending" for d in batch_deliveries),
            send_running=sum(d.status == "sending" for d in batch_deliveries),
            send_failed=sum(d.status in ("failed", "unknown") for d in batch_deliveries),
        )
    return RunListOut(
        stat_date=stat_date.isoformat(),
        nas_write_enabled=nas_write_enabled(),
        output_dir=out_dir,
        latest_batch=latest_batch,
        daily_timing=daily_timing,
        items=[
            RunOut(
                shop_name=row.shop_name,
                stat_date=row.stat_date.isoformat(),
                status=row.status,
                stage=row.stage,
                message=row.message,
                source_path=row.source_path,
                output_path=row.output_path,
                wrote_back=bool(row.wrote_back),
                trigger=row.trigger,
                duration_ms=row.duration_ms,
                timings_ms=(json.loads(row.counts_json or "{}") or {}).get("timings_ms"),
                finished_at=(
                    row.finished_at.isoformat(timespec="seconds") if row.finished_at else None
                ),
                feishu_status=(deliveries[row.shop_name].status if row.shop_name in deliveries else row.feishu_status),
                feishu_error=(deliveries[row.shop_name].error if row.shop_name in deliveries else row.feishu_error),
                feishu_duration_ms=(delivery_duration(deliveries[row.shop_name], now)
                                    if row.shop_name in deliveries else None),
            )
            for row in rows
        ],
        missing=[name for (name,) in enabled if name not in have],
    )


@router.post("/run", status_code=202)
def trigger_run(
    payload: RunRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """先持久化请求，再由调度进程执行；网页重启不会丢失已受理批次。"""
    from .job import TRIGGER_MANUAL, enqueue_sheet_job

    try:
        stat_date = date.fromisoformat(payload.stat_date) if payload.stat_date else None
    except ValueError:
        raise HTTPException(status_code=422, detail="stat_date 要写成 YYYY-MM-DD")

    if payload.shop_name:
        exists = (
            db.query(AmzDailySheetShop)
            .filter(AmzDailySheetShop.shop_name == payload.shop_name)
            .first()
        )
        if exists is None:
            raise HTTPException(status_code=404, detail=f"清单里没有 {payload.shop_name}")

    result = enqueue_sheet_job(
        stat_date=stat_date,
        shop_names=[payload.shop_name] if payload.shop_name else None,
        operator=payload.operator_name,
        trigger=TRIGGER_MANUAL,
    )
    if result.get("busy"):
        raise HTTPException(status_code=409, detail="已有批次正在执行或等待恢复，请等待当前批次结束")
    return {
        "accepted": True,
        "run_id": result["run_id"],
        "scope": payload.shop_name or payload.operator_name or "全部启用店铺",
    }
