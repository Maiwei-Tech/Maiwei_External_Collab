from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import load_only

from auth.models import User, UserAlias
from auth.utils import is_admin
from scope import _resolve_target_user_ids
from warehouse_storage_fees import availability, source
from warehouse_storage_fees.calculator import POLICY, batch_key, calculate_batch, integer, summary
from warehouse_storage_fees.models import FeeReview, FeeRun, FeeSettings

VIEW_MENU = "warehouse_storage_fees"
MANAGE_MENU = "warehouse_storage_fees_manage"
APPROVAL_APP = "https://applink.feishu.cn/T9aFNrbPmcCY"

INITIAL_WAREHOUSES = (
    (8905, "演示业务组08"),
    (15287, "演示业务组07"),
    (13964, "演示业务组09"),
)


def now():
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def can_manage(user, db):
    if is_admin(user):
        return True
    from portal.router import get_user_visible_menu_keys
    return MANAGE_MENU in get_user_visible_menu_keys(user, db)


def owner_scope(user, db):
    return None if can_manage(user, db) else set(_resolve_target_user_ids(user, db))


def require_manager(user, db):
    if not can_manage(user, db):
        raise HTTPException(403, "仅费用管理授权人员可配置或核对批次")


def settings_dict(settings):
    if not settings:
        return {"warehouses": [{"id": wid, "name": name} for wid, name in INITIAL_WAREHOUSES],
                "effective_from": None, "auto_refresh": False, "version": 0}
    return {"warehouses": settings.warehouses, "effective_from": settings.effective_from.isoformat(),
            "auto_refresh": settings.auto_refresh, "version": settings.version}


def context(db, user):
    manager = can_manage(user, db)
    return {"can_manage": manager, "settings": settings_dict(db.get(FeeSettings, 1)),
            "approval_app": APPROVAL_APP, "today": now().date().isoformat(), "policy": POLICY,
            "users": [{"id": u.id, "name": u.full_name} for u in db.query(User).filter(User.is_active.is_(True)).order_by(User.full_name)] if manager else []}


def save_settings(db, payload, warehouses, user):
    names = {w["id"]: w["name"] for w in warehouses}
    if any(wid not in names for wid in payload.warehouse_ids):
        raise HTTPException(422, "只能选择领星当前有效的本地仓；请刷新仓库清单")
    values = {"warehouses": [{"id": wid, "name": names[wid]} for wid in sorted(payload.warehouse_ids)],
              "effective_from": payload.effective_from, "auto_refresh": payload.auto_refresh,
              "version": payload.version + 1, "updated_by": user.id, "updated_at": now()}
    try:
        if payload.version == 0:
            db.add(FeeSettings(id=1, **values))
        else:
            changed = db.execute(update(FeeSettings).where(FeeSettings.id == 1, FeeSettings.version == payload.version).values(**values))
            if changed.rowcount != 1:
                raise HTTPException(409, "收费范围已被更新，请刷新后重试")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "收费范围已被更新，请刷新后重试") from None
    return settings_dict(db.get(FeeSettings, 1))


def serialize(run):
    interrupted = run.status in ("queued", "running") and run.updated_at < now() - timedelta(minutes=30)
    return {"id": run.id, "month": run.month.isoformat(), "status": "failed" if interrupted else run.status, "progress": run.progress,
            "error": "任务中断或长时间未更新，可重新生成" if interrupted else run.error, "created_at": run.created_at.isoformat(),
            "finished_at": run.finished_at.isoformat() if run.finished_at else None}


def list_reports(db, month):
    query = db.query(FeeRun).options(load_only(FeeRun.id, FeeRun.month, FeeRun.status, FeeRun.progress,
                                             FeeRun.error, FeeRun.created_at, FeeRun.updated_at, FeeRun.finished_at))
    if month:
        query = query.filter(FeeRun.month == month.replace(day=1))
    return [serialize(r) for r in query.order_by(FeeRun.id.desc()).limit(50)]


def create_report(db, month, request_id, creator_id):
    availability.require_enabled()
    month = month.replace(day=1)
    existing = db.query(FeeRun).filter_by(request_id=str(request_id)).first()
    if existing:
        if existing.month != month:
            raise HTTPException(409, "同一请求编号不能用于不同月份")
        return serialize(existing), False
    settings = db.get(FeeSettings, 1)
    if not settings:
        raise HTTPException(422, "请先确认收费仓库和实施日期")
    today = now().date()
    if month >= today or month < settings.effective_from.replace(day=1):
        raise HTTPException(422, "请选择实施日期之后且已有完整自然日的月份")
    if settings.effective_from >= today:
        raise HTTPException(422, "收费实施日期尚未到达")
    timestamp = now()
    db.execute(update(FeeRun).where(FeeRun.active_key == "collect", FeeRun.updated_at < timestamp - timedelta(minutes=30))
               .values(status="failed", active_key=None, error="任务中断或长时间未更新，可重新生成", finished_at=timestamp))
    if db.query(FeeRun.id).filter_by(active_key="collect").first():
        db.commit()
        raise HTTPException(409, "已有费用报表正在取数，请等待完成后再生成")
    run = FeeRun(request_id=str(request_id), month=month, active_key="collect", status="queued",
                 settings=settings_dict(settings), progress="等待读取批次与出入库流水", error="",
                 creator_id=creator_id, created_at=timestamp, updated_at=timestamp)
    db.add(run)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(FeeRun).filter_by(request_id=str(request_id)).first()
        if existing and existing.month == month:
            return serialize(existing), False
        raise HTTPException(409, "已有报表任务正在取数，请刷新核实") from None
    return serialize(run), True


def _user_names(db):
    candidates = defaultdict(dict)
    users = {u.id: u for u in db.query(User).all()}
    for user in users.values():
        if user.full_name:
            candidates[user.full_name.strip()][user.id] = {"id": user.id, "name": user.full_name}
    for alias in db.query(UserAlias).all():
        if alias.user_id in users and alias.alias:
            user = users[alias.user_id]
            candidates[alias.alias.strip()][user.id] = {"id": user.id, "name": user.full_name}
    return {name: next(iter(values.values())) for name, values in candidates.items() if len(values) == 1}


def latest_reviews(db):
    result = {}
    for review in db.query(FeeReview).order_by(FeeReview.id.desc()):
        result.setdefault(review.batch_key, {**review.payload, "revision": review.revision})
    return result


def process_report(run_id, *, sessions=None, reader_factory=source.Reader, get_plans=source.plan_context):
    if not availability.ENABLED:
        return
    if sessions is None:
        import database
        sessions = database.SessionLocal
    with sessions() as db:
        claimed = db.execute(update(FeeRun).where(FeeRun.id == run_id, FeeRun.status == "queued")
                             .values(status="running", updated_at=now()))
        db.commit()
        if claimed.rowcount != 1:
            return
        run = db.get(FeeRun, run_id)
        month, settings = run.month, run.settings

    def progress(message):
        with sessions() as db:
            changed = db.execute(update(FeeRun).where(FeeRun.id == run_id, FeeRun.status == "running")
                                 .values(progress=message, updated_at=now()))
            db.commit()
            if changed.rowcount != 1:
                raise source.SourceError("任务已失效，请重新生成")

    result, error = None, ""
    try:
        with sessions() as db:
            reviews, users = latest_reviews(db), _user_names(db)
        started = now()
        through = min(date(month.year, month.month, calendar.monthrange(month.year, month.month)[1]),
                      started.date() - timedelta(days=1))
        reader = reader_factory(progress=progress)
        batches, events, calls = reader.collect([w["id"] for w in settings["warehouses"]], month, started.date())
        if now().date() != started.date():
            raise source.SourceError("取数跨过自然日，请重新生成以保证日结口径一致")
        progress("正在核对采购来源、运营归属和每日结存")
        plans, children = get_plans(batches)
        rows = []
        for batch in batches:
            key = batch_key(batch)
            if integer(batch["balance_num"]) == 0 and not events.get(key):
                continue  
            row = calculate_batch(batch, events.get(key, []), month=month, through=through,
                                  captured=started.date(), effective_from=date.fromisoformat(settings["effective_from"]),
                                  classification=source.classify(batch, plans, children, users), review=reviews.get(key))
            uncertain_age_or_balance = any(i not in ("成品/子件分类待确认", "费用归属运营待确认") for i in row["issues"])
            if row["quantity_days"] or uncertain_age_or_balance:
                rows.append(row)
        rows.sort(key=lambda r: (not bool(r["issues"]), r["warehouse"], r["sku"], r["batch_no"]))
        result = {"policy": POLICY, "through": through.isoformat(), "captured_start": started.isoformat(),
                  "captured_end": now().isoformat(), "source_pages": calls, "settings": settings,
                  "rows": rows, "summary": summary(rows)}
    except source.SourceError as exc:
        error = str(exc)
    except Exception:
        error = "源数据校验或费用计算失败，本次未出账；请核对来源后重新生成"
    with sessions() as db:
        db.execute(update(FeeRun).where(FeeRun.id == run_id, FeeRun.status == "running")
                   .values(status="failed" if error else "complete", result=result, error=error,
                           progress="生成失败" if error else "费用明细已生成", active_key=None,
                           updated_at=now(), finished_at=now()))
        db.commit()


def filter_rows(rows, scope, *, keyword="", wid="", owner_id=None, state=""):
    result = []
    for row in rows:
        if scope is not None and row["owner_user_id"] not in scope:
            continue
        if wid and row["wid"] != wid or owner_id and row["owner_user_id"] != owner_id:
            continue
        if keyword and keyword.casefold() not in " ".join(str(row[k]) for k in ("sku", "product_name", "batch_no")).casefold():
            continue
        if state == "pending" and not row["issues"] or state == "unapproved" and not row["unapproved_quantity_days"]:
            continue
        result.append(row)
    return result


def get_report(db, run_id, scope, **filters):
    run = db.get(FeeRun, run_id)
    if not run:
        raise HTTPException(404, "费用记录不存在")
    response = serialize(run)
    if run.result:
        result = run.result
        rows = filter_rows(result["rows"], scope, **filters)
        response["result"] = {**{k: v for k, v in result.items() if k not in ("rows", "summary")},
                              "rows": rows, "summary": summary(rows)}
    else:
        response["result"] = None
    return response


def save_review(db, key, payload, user):
    run = db.get(FeeRun, payload.run_id)
    if not run or not run.result or not any(r["batch_key"] == key for r in run.result["rows"]):
        raise HTTPException(404, "报表中没有此批次")
    existing = db.query(FeeReview).filter_by(request_id=str(payload.request_id)).first()
    if existing:
        if existing.batch_key != key:
            raise HTTPException(409, "请求编号已用于其他批次")
        return {"revision": existing.revision}
    owner = db.get(User, payload.owner_user_id)
    if not owner or not owner.is_active:
        raise HTTPException(422, "请选择有效的费用归属运营")
    if payload.age_start > now().date():
        raise HTTPException(422, "入库日期不能晚于今天")
    latest = db.query(FeeReview).filter_by(batch_key=key).order_by(FeeReview.revision.desc()).first()
    if (latest.revision if latest else 0) != payload.revision:
        raise HTTPException(409, "批次核对信息已更新，请刷新后重试")
    data = payload.model_dump(mode="json", exclude={"request_id", "run_id", "revision"})
    data.update(owner_name=owner.full_name, verified_by=user.full_name, verified_at=now().isoformat())
    review = FeeReview(batch_key=key, revision=payload.revision + 1, request_id=str(payload.request_id),
                       payload=data, author_id=user.id, author_name=user.full_name, created_at=now())
    db.add(review)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "核对信息提交冲突，请刷新后重试") from None
    return {"revision": review.revision}
