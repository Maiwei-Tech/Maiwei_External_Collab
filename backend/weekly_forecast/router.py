"""周度预估填报端点。

ACL:菜单级 `require_menu("weekly_forecast")`(与 shipping 同款,一个 dependency
同时鉴权 + 取当前用户);行级在 service.visible_units 里按 owner_uid 收窄。
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from auth.dept_head import get_member_ids_under_user_as_head
from auth.models import User
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_menu
from weekly_forecast import recalc
from weekly_forecast import seed as wf_seed
from weekly_forecast import service, upload as wf_upload, weeks
from weekly_forecast.db import get_engine

router = APIRouter(prefix="/api/weekly-forecast", tags=["周度预估"])
_dep = require_menu("weekly_forecast")


_board_dep = require_menu("weekly_forecast_board")


DEFAULT_WEEKS = 4
MAX_WEEKS = 12


def _engine():
    return get_engine()


def _my_units(db: Session, user: User) -> List[Dict[str, Any]]:
    """当前用户可填的单元。非 admin 走「本人 + 作为组长所辖组员」。"""
    member_uids = get_member_ids_under_user_as_head(user, db)
    return service.visible_units(
        _engine(), is_admin_user=is_admin(user), member_uids=member_uids
    )


@router.get("/my-cells")
def my_cells(
    weeksCount: int = Query(DEFAULT_WEEKS, ge=1, le=MAX_WEEKS, description="展示几周(含当周)"),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    """See the collaboration README for environment and data scope."""
    units = _my_units(db, user)
    ws = weeks.upcoming_weeks(date.today(), weeksCount)
    grid = service.build_grid(_engine(), units, ws)
    grid["me"] = {
        "userId": user.id,
        "fullName": user.full_name,
        "isAdmin": is_admin(user),
        "unitCount": len(units),
    }
    if not units:
        grid["hint"] = (
            "还没有分配给你的填报单元。若你负责某个组/店铺的周度预估,"
            "请联系管理员在「周度预估」里把对应单元指给你。"
        )
    return grid


@router.put("/cells")
def save_cells(
    payload: Dict[str, Any] = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    """See the collaboration README for environment and data scope."""
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise HTTPException(400, "items 不能为空")
    if len(items) > 500:
        raise HTTPException(400, "一次最多保存 500 个格子")
    allowed = {u["id"]: u for u in _my_units(db, user)}
    if not allowed:
        raise HTTPException(403, "你名下没有可填报的单元")
    res = service.upsert_cells(
        _engine(), items, allowed_units=allowed,
        reporter_uid=user.id, reporter_name=user.full_name,
    )
    return res


@router.get("/units")
def list_units(db: Session = Depends(get_db), user: User = Depends(_dep)):
    """单元清单(admin 看全部,其他人看自己的)—— 给配置页/排错用。"""
    return {"items": _my_units(db, user)}



MAX_UPLOAD_BYTES = 5 * 1024 * 1024


def _resolve_upload(db: Session, user: User, parsed: dict) -> dict:
    """把解析出的行落到「我名下的单元」上,并算出与现值的 diff。不写库。

    三类落不下的行分别报出来,绝不静默丢:
      · unmatched  —— (平台,组名) 在单元表里根本不存在(可能拼错/新组没建)
      · unauthorized —— 单元存在但不归当前上传人(每人只能传自己那部分)
    """
    my_units = _my_units(db, user)
    by_key = {(u["platform"], u["group_name"]): u for u in my_units}
    eng = _engine()
    
    all_keys = {(u["platform"], u["group_name"]) for u in service.list_units(eng, only_active=False)}

    ws_list = parsed["weeks"]
    unit_ids = [u["id"] for u in my_units]
    cells = service.fetch_cells(eng, unit_ids, ws_list) if (unit_ids and ws_list) else {}

    preview, unauthorized, unmatched = [], [], []
    _FIELDS = [("amount", "forecast_amount", "采购额"),
               ("purchase_qty", "forecast_purchase_qty", "采购量"),
               ("ship_qty", "forecast_ship_qty", "出货量")]
    for it in parsed["items"]:
        key = (it["platform"], it["group"])
        unit = by_key.get(key)
        if unit is None:
            (unmatched if key not in all_keys else unauthorized).append({
                "row": it["row"], "platform": it["platform"], "group": it["group"],
                "weekStart": it["week_start"].isoformat(),
            })
            continue
        old = cells.get((unit["id"], it["week_start"])) or {}
        changes = []
        for src, col, label in _FIELDS:
            newv = it[src]
            if newv is None:
                continue          
            oldv = old.get(col)
            oldv = float(oldv) if oldv is not None else None
            if oldv != float(newv):
                changes.append({"field": label, "old": oldv, "new": float(newv)})
        preview.append({
            "unitId": unit["id"], "platform": unit["platform"], "groupName": unit["group_name"],
            "weekStart": it["week_start"].isoformat(),
            "weekLabel": weeks.iso_week_label(it["week_start"]),
            "amount": it["amount"], "purchaseQty": it["purchase_qty"], "shipQty": it["ship_qty"],
            "changes": changes, "isNew": not old, "row": it["row"],
        })

    changed = [p for p in preview if p["changes"]]
    return {
        "weeks": [{"weekStart": w.isoformat(), "label": weeks.iso_week_label(w)} for w in ws_list],
        "preview": preview,
        "unauthorized": unauthorized,
        "unmatched": unmatched,
        "errors": parsed["errors"],
        "skipped": parsed["skipped"],
        "summary": {
            "rowsParsed": len(parsed["items"]),
            "willWrite": len(preview),
            "willChange": len(changed),
            "unchanged": len(preview) - len(changed),
            "unauthorized": len(unauthorized),
            "unmatched": len(unmatched),
            "errors": len(parsed["errors"]),
        },
    }


@router.post("/upload/preview")
async def upload_preview(
    file: UploadFile = File(..., description="运营的周度预估长表 xlsx"),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    """上传长表 → 解析 + 对比现值 → 返回改动预览。**只读,不写库。**

    前端拿这个结果给用户看「会改哪些格、新值 vs 旧值、哪些行落不下」,确认后再调 commit。
    """
    from datetime import date as _date
    data = await file.read()
    if not data:
        raise HTTPException(400, "文件为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(400, f"文件过大(>{MAX_UPLOAD_BYTES // 1024 // 1024}MB)")
    try:
        rows = wf_upload.load_rows_from_bytes(data)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"读不了这个 Excel:{str(exc)[:120]}")
    parsed = wf_upload.parse_rows(rows, today=_date.today())
    return _resolve_upload(db, user, parsed)


@router.post("/upload/commit")
def upload_commit(
    payload: dict = Body(...),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    """把预览确认过的行写回。items 形状与预览返回的一致(只认 unitId+weekStart)。

    ★ 复用 upsert_cells 的越权保护:allowed_units 只含本人单元,别人的行照样写不进。
    只写 forecast_*,不碰实际值。
    """
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise HTTPException(400, "items 不能为空")
    if len(items) > 2000:
        raise HTTPException(400, "一次最多提交 2000 行")
    allowed = {u["id"]: u for u in _my_units(db, user)}
    if not allowed:
        raise HTTPException(403, "你名下没有可填报的单元")
    res = service.upsert_cells(
        _engine(), items, allowed_units=allowed,
        reporter_uid=user.id, reporter_name=user.full_name,
    )
    return res


@router.get("/summary")
def summary(
    back: int = Query(2, ge=0, le=8, description="往前看几周(已回算的实际值)"),
    forward: int = Query(3, ge=0, le=8, description="往后看几周(只有预估)"),
    user: User = Depends(_board_dep),
):
    """汇总看板:全部单元 × 窗口周的预估/实际 + 合计 + 按仓库 + 谁没交。

    ★ 合计只加 countInTotal 的单元,原因见 service.build_summary 的注释
    (直接 SUM 会虚高 12%)。
    """
    ws = weeks.window_weeks(date.today(), back=back, forward=forward)
    eng = _engine()
    data = service.build_summary(eng, service.list_units(eng), ws)
    data["viewer"] = {"fullName": user.full_name, "isAdmin": is_admin(user)}
    return data


@router.get("/recalc/preview")
def recalc_preview(
    weekStart: str = Query(None, description="要回算的那一周内任意一天;不传=上一周"),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    """只算不写 —— 看这一周会算出什么、对不对得上账。

    ★ 重点看 `reconcile.closureResidual`:它是「覆盖额 + 未归属 - 真实总额」,
    正常必须是 0.00。不是 0 就说明归因口径漏钱了,这一周的数不能给财务。
    """
    if not is_admin(user):
        raise HTTPException(403, "仅管理员可回算")
    ws = weeks.parse_week_start(weekStart) if weekStart else recalc.last_week_start()
    return recalc.recalc_week(_engine(), ws, dry_run=True)


@router.post("/recalc/run")
def recalc_run(
    payload: Dict[str, Any] = Body(default_factory=dict),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    """See the collaboration README for environment and data scope."""
    if not is_admin(user):
        raise HTTPException(403, "仅管理员可回算")
    dry_run = bool(payload.get("dryRun", True))
    raw = payload.get("weekStart")
    ws = weeks.parse_week_start(raw) if raw else recalc.last_week_start()
    return recalc.recalc_week(_engine(), ws, dry_run=dry_run)


@router.post("/units/seed")
def seed_units_endpoint(
    payload: Dict[str, Any] = Body(default_factory=dict),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    """按飞书现有分组导入填报单元(幂等)。dryRun 默认 true —— 与仓库其他手动端点同口径。

    已存在的单元只补空,不覆盖管理员改过的 owner/启用状态。
    """
    if not is_admin(user):
        raise HTTPException(403, "仅管理员可导入填报单元")
    dry_run = bool(payload.get("dryRun", True))
    lookup = wf_seed.build_owner_lookup(db)
    return wf_seed.seed_units(_engine(), owner_lookup=lookup, dry_run=dry_run)
