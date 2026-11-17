"""逐店提交的持久批次：重启只接续已登记且未结束的店铺。"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path

from . import runtime
from .models import AmzDailySheetBatch, AmzDailySheetDelivery, AmzDailySheetRun, AmzDailySheetShop
from .parallel import FileReservations

ACTIVE_BATCHES = ("queued", "running", "paused")
PENDING_SHOPS = ("queued", "running", "paused")
WORKER_JOB_ID = "amz_daily_sheet_resume"


def _summary(batch, results, *, busy=False):
    return dict(
        run_id=batch.id, stat_date=batch.stat_date.isoformat(), trigger=batch.trigger,
        write_back=batch.write_back, shops=len(results),
        ok=sum(r["status"] == "ok" for r in results),
        failed=sum(r["status"] == "failed" for r in results),
        skipped=sum(r["status"] == "skipped" for r in results),
        pending=sum(r["status"] in PENDING_SHOPS for r in results),
        failures=[r for r in results if r["status"] == "failed"], results=results,
        busy=busy, batch_status=batch.status,
        duration_ms=int(((batch.finished_at or datetime.now()) - batch.created_at).total_seconds() * 1000),
    )


def _result(row):
    result = dict(shop=row.shop_name, status=row.status, stage=row.stage, message=row.message,
                source=row.source_path,
                output=row.output_path, wrote_back=row.wrote_back,
                feishu_status=row.feishu_status, feishu_error=row.feishu_error)
    if row.counts_json:
        result.update(json.loads(row.counts_json))
    return result


def _run_shops(db, engine, batch, rows, shops, *, now, folders, staging):
    """逐店串行完成取数、写表、自校验和回写；这里只登记投递，不调用飞书。"""
    from . import job as J
    from .delivery_queue import enqueue

    reservations = FileReservations()
    for row in rows.values():
        if row.status not in PENDING_SHOPS and row.source_path and row.output_path:
            reservations.remember(Path(row.source_path), Path(row.output_path), row.shop_name)
            for workbook in json.loads(row.counts_json or "{}").get("dual_workbooks", []):
                reservations.remember(Path(workbook["source"]), Path(workbook["output"]), row.shop_name)
    for name in json.loads(batch.shop_names_json):
        if runtime.stopping():
            break
        J._assert_batch_lock()
        row = rows.get(name)
        if row is None or row.status not in PENDING_SHOPS:
            continue
        shop = shops.get(name)
        if shop is None or not shop.enabled:
            row.status, row.message = "skipped", "店铺已删除或停用，未执行"
            row.finished_at = datetime.now()
            db.commit()
            continue
        row.status, row.stage, row.message = "running", J.STAGE_COLLECT, "正在处理"
        row.started_at, row.finished_at = datetime.now(), None
        db.commit()
        result = J._run_one_shop(
            db, None, shop, stat_date=batch.stat_date, today=batch.run_day,
            now=now, run_id=batch.id, trigger=batch.trigger,
            write_back=batch.write_back and J.nas_write_enabled(),
            folder_map=folders, staging=staging, reservations=reservations, business_engine=engine,
        )
        row.status = result["status"]
        
        if not J.is_dual_shop(shop):
            enqueue(db, row)
        db.commit()


def run(*, stat_date=None, today=None, shop_names=None, operator=None, trigger="schedule",
        skip_done=None, now=None, timed=None, enqueue_only=False, resume_id=None):
    import database
    from . import job as J

    now = now or datetime.now()
    today = today or now.date()
    stat_date = stat_date or J.yesterday(today)
    busy = dict(busy=True, shops=0, results=[], ok=0, failed=0, skipped=0)
    with runtime.processing() as accepted:
        if not accepted:
            return busy
        with J._batch_lock() as acquired:
            if not acquired:
                return busy
            db = database.SessionLocal()
            engine = None
            try:
                if resume_id:
                    batch = db.get(AmzDailySheetBatch, resume_id)
                    if batch is None or batch.status not in ACTIVE_BATCHES:
                        return dict(shops=0, results=[], busy=False)
                    initial_results = []
                else:
                    if db.query(AmzDailySheetBatch.id).filter(
                        AmzDailySheetBatch.status.in_(ACTIVE_BATCHES)
                    ).first():
                        return busy
                    J._reap_orphans(db)
                    shops = J._select_shops(db, shop_names=shop_names, operator=operator, timed=timed)
                    done = J.already_done_shops(db, stat_date) if (
                        trigger == J.TRIGGER_SCHEDULE if skip_done is None else skip_done
                    ) else set()
                    initial_results = [dict(shop=s.shop_name, status="skipped",
                        message="今天已经写成功过了,不重复写") for s in shops if s.shop_name in done]
                    shops = [s for s in shops if s.shop_name not in done]
                    batch = AmzDailySheetBatch(
                        id=str(uuid.uuid4()), stat_date=stat_date, run_day=today,
                        shop_names_json=json.dumps([s.shop_name for s in shops]),
                        trigger=trigger, write_back=J.nas_write_enabled(),
                        status="queued" if shops else "completed", created_at=datetime.now(),
                        finished_at=None if shops else datetime.now(),
                    )
                    db.add(batch)
                    for shop in shops:
                        J._upsert_run(db, run_id=batch.id, stat_date=stat_date,
                            shop_name=shop.shop_name, status="queued", stage=None, message="排队中",
                            source_path=None, output_path=None, wrote_back=False, counts_json=None,
                            feishu_status=None, feishu_error=None, trigger=trigger,
                            started_at=None, finished_at=None, duration_ms=None)
                    
                    db.commit()
                    J.logger.info("event=amz_daily_sheet.batch.queued run_id=%s stat_date=%s shops=%s",
                                  batch.id, batch.stat_date, len(shops))
                    if enqueue_only or not shops:
                        results = initial_results + [_result(r) for r in db.query(AmzDailySheetRun).filter_by(run_id=batch.id)]
                        return _summary(batch, results)

                names = json.loads(batch.shop_names_json)
                rows = {r.shop_name: r for r in db.query(AmzDailySheetRun).filter_by(run_id=batch.id)}
                shops = {s.shop_name: s for s in db.query(AmzDailySheetShop).filter(
                    AmzDailySheetShop.shop_name.in_(names))}
                batch.status = "running"
                db.commit()
                J.logger.info("event=amz_daily_sheet.batch.%s run_id=%s stat_date=%s",
                              "resumed" if resume_id else "started", batch.id, batch.stat_date)
                try:
                    folders = J.load_operator_folders(s.operator_name for s in shops.values())
                except Exception:
                    folders = {}
                staging = J.output_dir()
                engine = J.create_engine(J.build_board_db_url(charset=True), pool_pre_ping=True)
                _run_shops(db, engine, batch, rows, shops, now=now, folders=folders, staging=staging)

                if runtime.stopping():
                    for row in rows.values():
                        if row.status in PENDING_SHOPS:
                            row.status, row.message = "paused", "服务暂停，恢复后自动继续"
                    batch.status = "paused"
                else:
                    batch.status, batch.finished_at = "completed", datetime.now()
                db.commit()
                J.logger.info("event=amz_daily_sheet.batch.%s run_id=%s", batch.status, batch.id)
                results = initial_results + [_result(rows[n]) for n in names if n in rows]
                return _summary(batch, results)
            except J.BatchLockLost:
                
                db.rollback()
                raise
            except Exception as exc:
                db.rollback()
                if "batch" in locals():
                    J._fail_running(db, stat_date=batch.stat_date, run_id=batch.id,
                                    message="跑批中断:%s" % exc)
                    batch.status, batch.finished_at = "failed", datetime.now()
                    db.commit()
                raise
            finally:
                if engine is not None:
                    engine.dispose()
                
                if not runtime.stopping() and engine is not None:
                    try:
                        protected = [p for (p,) in db.query(AmzDailySheetDelivery.output_path).filter(
                            AmzDailySheetDelivery.status.in_(("pending", "sending"))) if p]
                        J.sweep_output_dir(J.output_dir(), J.output_keep_days(), today, protected=protected)
                    except Exception:
                        J.logger.exception("event=amz_daily_sheet.sweep.crashed")
                db.close()


def resume_pending():
    """See the collaboration README for environment and data scope."""
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler" or runtime.stopping():
        return
    import database
    with database.SessionLocal() as db:
        row = db.query(AmzDailySheetBatch.id).filter(
            AmzDailySheetBatch.status.in_(ACTIVE_BATCHES)
        ).order_by(AmzDailySheetBatch.created_at).first()
    if row:
        return run(resume_id=row[0])
