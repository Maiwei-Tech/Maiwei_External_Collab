"""阶段四只读报表。当前卡点与历史每日统计分别展示，不把缺失日期补零。"""
from collections import Counter, defaultdict
from datetime import date, timedelta
import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import false, inspect
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from restock_board.supply_access import permission, resolve_scope
from restock_board.supply_jobs import now_cn
from restock_board.supply_state import BLOCKS, projection, states_for, block_keys, state_for_block
from restock_board.supply_tracking_models import RestockTrackTask as Task, RestockTrackDailyStat as Stat, RestockTrackRun as Run

router = APIRouter(prefix="/reports", tags=["备货卡点报表"])

def require_ready(db):
    tables = inspect(db.get_bind())
    if not all(tables.has_table(m.__tablename__) for m in (Task, Stat, Run)):
        raise HTTPException(503, "备货报表尚未完成系统升级")


def latest_run(db):
    return db.query(Run).filter_by(status="success").order_by(Run.finished_at.desc(), Run.id.desc()).first()


def task_rows(db, scope, now, store="", owner=""):
    query = scope.query(db.query(Task)).filter(Task.closed_at.is_(None))
    if store:
        query = query.filter(Task.store_name == store)
    if owner:
        query = query.filter(Task.owner_name == owner)
    tasks = query.order_by(Task.id).all()
    
    states = states_for(db, tasks, now)
    return [(t, states[t.id]) for t in tasks]


def item_out(task, state):
    return {"taskId": task.id, "sid": task.sid, "store": task.store_name, "owner": task.owner_name or "未匹配负责人",
            "ownerUserId": task.owner_user_id, "productName": task.product_name or "", "asin": task.asin,
            "sellerSku": task.seller_sku, "localSku": task.local_sku or "", **state}


def scoped_stats(db, scope, start, end, store, owner):
    query = db.query(Stat).filter(Stat.stat_date >= start, Stat.stat_date <= end)
    if not scope.admin:
        query = query.filter(Stat.sid.in_(scope.sids)) if scope.sids else query.filter(false())
        if not scope.readonly:
            ids = scope.owner_ids if scope.owner_ids is not None else {scope.user_id}
            query = query.filter(Stat.owner_user_id.in_(ids))
    
    visible = scope.query(db.query(Task))
    if store:
        query = query.filter(Stat.sid.in_(visible.filter(Task.store_name == store).with_entities(Task.sid).distinct()))
    if owner:
        query = query.filter(Stat.owner_user_id.in_(visible.filter(Task.owner_name == owner).with_entities(Task.owner_user_id).distinct()))
    return query.all()


def build_report(db, scope, *, now, start, end, store="", owner="", block="", page=1, size=30):
    if end < start or (end - start).days > 90 or end > now.date():
        raise HTTPException(422, "趋势日期必须从早到晚，最多91天，且不能晚于今天")
    if block and block not in BLOCKS:
        raise HTTPException(422, "卡点类型不正确")
    rows = task_rows(db, scope, now, store, owner)
    groups = {}
    for task, state in rows:
        key = (task.sid, task.owner_user_id, task.owner_name)
        group = groups.setdefault(key, {"store": task.store_name, "owner": task.owner_name or "未匹配负责人", "open": 0,
                                        "blocked": 0, "byBlock": Counter()})
        group["open"] += 1
        if state["block"]:
            group["blocked"] += 1
            group["byBlock"].update(block_keys(state))
    history = defaultdict(Counter)
    for row in scoped_stats(db, scope, start, end, store, owner):
        history[row.stat_date]["open"] += row.count
        if row.responsibility in ("运营", "采购", "审批"):
            history[row.stat_date]["overdue"] += row.count
    observed = {d for (d,) in db.query(Run.snapshot_date).filter(Run.status == "success", Run.snapshot_date >= start, Run.snapshot_date <= end).distinct()}
    trend = []
    day = start
    while day <= end:
        present = day in observed
        trend.append({"date": day.isoformat(), "observed": present,
                      "open": history[day]["open"] if present else None,
                      "overdue": history[day]["overdue"] if present else None})
        day += timedelta(days=1)
    selected = [item_out(t, state_for_block(s, block)) for t, s in rows if s["block"] and (not block or block in block_keys(s))]
    selected.sort(key=lambda x: (not x["overdue"], x["dueAt"] or "9999", x["taskId"]))
    run = latest_run(db)
    return {"asOf": now.isoformat(), "snapshotDate": str(run.snapshot_date) if run else None,
        "updatedAt": run.finished_at.isoformat() if run and run.finished_at else None,
        "fresh": bool(run and run.snapshot_date == now.date()), "totalOpen": len(rows),
        "totalBlocked": sum(bool(s["block"]) for _, s in rows), "overdue": sum(s["overdue"] for _, s in rows),
        "blocks": [{"key": k, "label": v, "count": sum(k in block_keys(s) for _, s in rows)} for k, v in BLOCKS.items()],
        "groups": sorted(groups.values(), key=lambda g: (-g["blocked"], g["store"], g["owner"])),
        "trend": trend, "items": selected[(page - 1) * size:page * size], "total": len(selected), "page": page}


@router.get("")
def report(start: date | None = None, end: date | None = None, store: str = "", owner: str = "", block: str = "",
           page: int = Query(1, ge=1), size: int = Query(30, ge=1, le=100),
           user: User = Depends(permission), db: Session = Depends(get_db)):
    require_ready(db)
    now = now_cn()
    return build_report(db, resolve_scope(user, db), now=now, start=start or now.date() - timedelta(days=13),
                        end=end or now.date(), store=store, owner=owner, block=block, page=page, size=size)


@router.get("/export")
def export(store: str = "", owner: str = "", block: str = "", user: User = Depends(permission), db: Session = Depends(get_db)):
    require_ready(db)
    if block and block not in BLOCKS:
        raise HTTPException(422, "卡点类型不正确")
    now = now_cn()
    rows = task_rows(db, resolve_scope(user, db), now, store, owner)
    if len(rows) > 20000:
        raise HTTPException(422, "请先按店铺或负责人缩小导出范围")
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["任务", "店铺", "负责人", "商品", "ASIN", "MSKU", "本地SKU", "当前卡点", "处理期限", "统计时间"])
    for task, state in rows:
        if not state["block"] or (block and block not in block_keys(state)):
            continue
        state = state_for_block(state, block)
        values = [task.id, task.store_name, task.owner_name, task.product_name, task.asin, task.seller_sku,
                  task.local_sku, state["blockLabel"], state["dueAt"], now.isoformat()]
        writer.writerow([("'" + str(v)) if str(v or "").lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else (v or "") for v in values])
    return Response(("\ufeff" + out.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="restock-blockers.csv"'})
