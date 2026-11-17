"""跑批入口。**单店 / 单运营 / 全量定时,三个入口走的是同一个函数**,只是店铺集合不同 ——
三条路径分开写必然会跑偏,而「单独跑一个店铺」正是运营最常用的补救手段。

一个店铺一趟的顺序:

    取数(第 2 步) → 定位文件 → 拷到工作目录 → 写表 + 自校验 → 回写 / 落产出目录

任何一步失败只影响这一个店铺,其余照跑 —— 与影刀逐店铺 try/continue 同义。失败落
`amz_daily_sheet_runs` 并写明卡在哪一步(collect / locate / write),不是只留一句「失败」。

回写运营原文件由 `amz_daily_sheet.nas_write_enabled` 控制；产出和备份都留在 R 盘。
原表被占用、已含目标日期或处理期间发生变化时不回写。
"""
from __future__ import annotations

import errno
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from pathlib import Path
from time import sleep
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import create_engine, text

from db_url import build_board_db_url

from .collector import (
    SCOPE_SELF,
    STATUS_FAILED,
    STATUS_OK,
    collect_shop,
    enabled_shops,
    upsert_snapshot,
    yesterday,
)
from .models import AmzDailySheetRun, AmzDailySheetShop
from .dual_writer import is_dual_shop
from .parallel import LocalWrite
from .service import (
    NasError,
    SheetFileNotFoundError,
    find_sheet_file,
    load_operator_folders,
    nas_write_enabled,
    output_dir,
    output_keep_days,
    resolve_folder,
)
from .writer import SHEET_NAME, WriteError, parse_backfill, read_layout, write_sheet
from .xlsx_surgery import SurgeryError
from .timing import measure

logger = logging.getLogger(__name__)

STATUS_SKIPPED = "skipped"

STATUS_RUNNING = "running"
STAGE_COLLECT = "collect"
STAGE_LOCATE = "locate"
STAGE_WRITE = "write"

TRIGGER_SCHEDULE = "schedule"
TRIGGER_MANUAL = "manual"

SOURCE_MISSING_RETRIES = 3
SOURCE_MISSING_RETRY_SECONDS = 10


BATCH_LOCK_KEY = 71240917
_held_batch_lock = ContextVar("daily_sheet_batch_lock", default=None)


class BatchLockLost(RuntimeError):
    """数据库连接断开后，旧执行者不能与恢复进程同时回写。"""


def _assert_batch_lock():
    held = _held_batch_lock.get()
    if held is None:  
        return
    lock, pid = held
    try:
        owned = lock.execute(text(
            "SELECT pg_backend_pid() = :pid AND EXISTS ("
            "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' "
            "AND pid = pg_backend_pid() AND classid = 0 AND objid = :k "
            "AND objsubid = 1 AND granted)"
        ), {"pid": pid, "k": BATCH_LOCK_KEY}).scalar()
        lock.commit()
        if owned:
            return
    except Exception as exc:
        raise BatchLockLost("批次锁连接中断，停止回写，等待调度进程恢复") from exc
    raise BatchLockLost("批次锁已丢失，停止回写，等待调度进程恢复")


@contextmanager
def _batch_lock():
    """See the collaboration README for environment and data scope."""
    import database as _db

    engine = _db.engine
    if engine is None or engine.dialect.name != "postgresql":
        yield True
        return
    with engine.connect() as lock:
        got = bool(
            lock.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": BATCH_LOCK_KEY}).scalar()
        )
        pid = lock.execute(text("SELECT pg_backend_pid()")).scalar() if got else None
        
        lock.commit()
        token = _held_batch_lock.set((lock, pid)) if got else None
        try:
            yield got
        finally:
            if token is not None:
                _held_batch_lock.reset(token)
            
            
            if got:
                try:
                    lock.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": BATCH_LOCK_KEY})
                    lock.commit()
                except Exception:  # noqa: BLE001
                    lock.invalidate()
                    logger.warning("event=amz_daily_sheet.batch.unlock_failed", exc_info=True)



_OUTPUT_PREFIX_RE = re.compile(r"^(?:backup_)?(\d{8})_")


def sweep_output_dir(staging: Path, keep_days: int, today: date, *, protected=()) -> int:
    """删掉产出目录里过期的产出,返回删掉几个。

    一个店铺一天一份产出(大的 100MB),51 个店铺约 1.1GB/天;回写打开后每份还要再加一份
    备份。定时任务一天跑两趟,没人会记得来手工删 —— 盘满了整个门户一起停,所以自己收拾。

    只删**我们自己写的那两种文件名**,按文件名里的日期算,不看 mtime(mtime 会被拷贝刷新)。
    目录、以及别人放进来的文件,一概不碰。
    """
    if keep_days <= 0 or not staging.exists():
        return 0
    cutoff = today - timedelta(days=keep_days)
    protected = {Path(p) for p in protected}
    removed = 0
    for item in staging.iterdir():
        if not item.is_file():
            continue
        if item in protected:
            continue
        m = _OUTPUT_PREFIX_RE.match(item.name)
        if not m:
            continue
        try:
            stamp = datetime.strptime(m.group(1), "%Y%m%d").date()
        except ValueError:
            continue
        if stamp >= cutoff:
            continue
        try:
            item.unlink()
            removed += 1
        except OSError as exc:  # noqa: PERF203
            logger.warning("event=amz_daily_sheet.sweep.failed file=%s err=%s", item.name, exc)
    if removed:
        logger.info("event=amz_daily_sheet.sweep removed=%d keep_days=%d", removed, keep_days)
    return removed


def _reap_orphans(db) -> int:
    """仅在没有可恢复批次且已持有互斥锁时，清理旧版本无批次头的遗留记录。"""
    rows = db.query(AmzDailySheetRun).filter(AmzDailySheetRun.status == STATUS_RUNNING).all()
    for row in rows:
        row.status = STATUS_FAILED
        row.stage = row.stage or STAGE_WRITE
        
        row.message = "上一趟跑到一半中断了(进程重启),没写成"
        row.finished_at = datetime.now()
    
    if rows:
        db.commit()
        logger.warning("event=amz_daily_sheet.batch.reaped_orphans n=%d", len(rows))
    return len(rows)


def _fail_running(db, *, stat_date: date, run_id: str, message: str) -> None:
    """整批中断时,把还挂在 running 的行翻成失败。

    跑批在后台线程里,异常抛出去没人接。不翻的话页面上这些店铺永远在「运行中」转圈 ——
    而且 `already_done_shops` 只认 ok,下一趟也不会把它们当已完成,于是就这么一直挂着。
    """
    try:
        db.rollback()          
        rows = (
            db.query(AmzDailySheetRun)
            .filter(
                AmzDailySheetRun.stat_date == stat_date,
                AmzDailySheetRun.run_id == run_id,
                AmzDailySheetRun.status.in_(("queued", STATUS_RUNNING, "paused")),
            )
            .all()
        )
        for row in rows:
            row.status = STATUS_FAILED
            row.message = message[:500]
            row.finished_at = datetime.now()
        db.commit()
    except Exception:  # noqa: BLE001
        logger.exception("event=amz_daily_sheet.batch.cleanup_failed run_id=%s", run_id)


def time_has_come(shop: AmzDailySheetShop, now: datetime) -> bool:
    """CA 站点当天订单要 16:30 之后才齐。`"HH:MM"` 直接按字符串比 —— 本机时钟是
    UTC+8(CLAUDE.md 的硬要求),两边同一个时区,不需要再转。"""
    limit = (shop.earliest_run_at or "").strip()
    return not limit or now.strftime("%H:%M") >= limit


def is_timed(shop: AmzDailySheetShop) -> bool:
    """配了 `earliest_run_at` 的店铺(当前就是两个 CA)。早晚两趟 cron 按这个分家。"""
    return bool((shop.earliest_run_at or "").strip())


def _select_shops(
    db,
    *,
    shop_names: Optional[Iterable[str]],
    operator: Optional[str],
    timed: Optional[bool] = None,
) -> List[AmzDailySheetShop]:
    shops = enabled_shops(db, shop_names=shop_names)
    if operator:
        target = operator.strip()
        shops = [s for s in shops if (s.operator_name or "").strip() == target]
    if timed is not None:
        shops = [s for s in shops if is_timed(s) == timed]
    return shops


def _upsert_run(db, **fields) -> AmzDailySheetRun:
    row = (
        db.query(AmzDailySheetRun)
        .filter(
            AmzDailySheetRun.stat_date == fields["stat_date"],
            AmzDailySheetRun.shop_name == fields["shop_name"],
        )
        .first()
    )
    if row is None:
        row = AmzDailySheetRun(stat_date=fields["stat_date"], shop_name=fields["shop_name"])
        db.add(row)
    for key, value in fields.items():
        setattr(row, key, value)
    return row


def already_done_shops(db, stat_date: date) -> set:
    """See the collaboration README for environment and data scope."""
    rows = (
        db.query(AmzDailySheetRun.shop_name)
        .filter(
            AmzDailySheetRun.stat_date == stat_date,
            AmzDailySheetRun.status == STATUS_OK,
        )
        .all()
    )
    return {name for (name,) in rows}


def run_sheet_job(
    *, stat_date=None, today=None, shop_names=None, operator=None,
    trigger=TRIGGER_SCHEDULE, skip_done=None, now=None, timed=None,
) -> Dict[str, Any]:
    """同步入口也先登记持久批次，重启后由调度进程接续。"""
    from .batches import run
    return run(stat_date=stat_date, today=today, shop_names=shop_names,
               operator=operator, trigger=trigger, skip_done=skip_done, now=now, timed=timed)


def enqueue_sheet_job(**kwargs) -> Dict[str, Any]:
    """网页只登记批次，不在 Web worker 内执行长任务。"""
    from .batches import run
    return run(enqueue_only=True, **kwargs)


def _copy_source(source: Path, local_dir: Path) -> Path:
    """See the collaboration README for environment and data scope."""
    local = local_dir / source.name
    shutil.copyfile(source, local)
    return local


def _file_is_open(source: Path) -> bool:
    """检查原表的实际占用；残留的 Office 锁文件不能单独作为打开证据。"""
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32,
                                         ctypes.c_uint32, ctypes.c_void_p,
                                         ctypes.c_uint32, ctypes.c_uint32,
                                         ctypes.c_void_p]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = kernel32.CreateFileW(str(source), 0x80000000, 0, None, 3, 0, None)
        if handle == ctypes.c_void_p(-1).value:
            error = ctypes.get_last_error()
            if error in (32, 33):  
                return True
            raise OSError(error, f"无法检查原表是否被打开: {source}")
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle(handle)
        return False

    import fcntl

    try:
        handle = source.open("r+b")
    except OSError as exc:
        
        if exc.errno in (errno.EAGAIN, errno.EBUSY):
            return True
        raise
    with handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EBUSY):
                return True
            raise
        fcntl.flock(handle, fcntl.LOCK_UN)

    
    
    return False


def _run_one_shop(
    db, conn, shop: AmzDailySheetShop, *,
    stat_date: date, today: date, now: datetime, run_id: str,
    trigger: str, write_back: bool,
    folder_map: Dict[str, List[str]], staging: Path, reservations=None, business_engine=None,
) -> Dict[str, Any]:
    """批次逐店同步驱动，保持原写表、校验和原子回写路径。"""
    with ExitStack() as reads:
        
        open_connection = (lambda: reads.enter_context(business_engine.connect())) if business_engine is not None else None
        steps = _shop_steps(
            db, conn, shop, stat_date=stat_date, today=today, now=now, run_id=run_id,
            trigger=trigger, write_back=write_back, folder_map=folder_map, staging=staging,
            reservations=reservations, open_connection=open_connection, business_engine=business_engine,
        )
        try:
            request = next(steps)
            
            
            reads.close()
            while True:
                try:
                    stats = write_sheet(request.source, request.destination, **request.options)
                except Exception as exc:
                    request = steps.throw(exc)
                else:
                    request = steps.send(stats)
        except StopIteration as finished:
            return finished.value
        finally:
            steps.close()


def _shop_steps(
    db, conn, shop: AmzDailySheetShop, *,
    stat_date: date, today: date, now: datetime, run_id: str,
    trigger: str, write_back: bool,
    folder_map: Dict[str, List[str]], staging: Path, reservations=None, open_connection=None, business_engine=None,
):
    """一个店铺跑一趟。原件的本机副本放在这一趟专用的临时目录里,不管怎么结束都删掉。"""
    local_dir = Path(tempfile.mkdtemp(prefix="amz-daily-sheet-"))
    try:
        return (yield from _process_shop(
            db, conn, shop, stat_date=stat_date, today=today, now=now, run_id=run_id,
            trigger=trigger, write_back=write_back, folder_map=folder_map, staging=staging,
            local_dir=local_dir, reservations=reservations, open_connection=open_connection, business_engine=business_engine,
        ))
    finally:
        shutil.rmtree(local_dir, ignore_errors=True)


def _process_shop(
    db, conn, shop: AmzDailySheetShop, *,
    stat_date: date, today: date, now: datetime, run_id: str,
    trigger: str, write_back: bool,
    folder_map: Dict[str, List[str]], staging: Path, local_dir: Path, reservations=None, open_connection=None,
    business_engine=None,
):
    item: Dict[str, Any] = {"shop": shop.shop_name, "operator": shop.operator_name}
    began = datetime.now()
    timings_ms: Dict[str, int] = {}

    def record(status: str, *, stage: Optional[str] = None, message: Optional[str] = None,
               source: Optional[Path] = None, out: Optional[Path] = None,
               counts: Optional[Dict[str, Any]] = None, wrote: bool = False) -> Dict[str, Any]:
        finished = datetime.now()
        duration_ms = max(0, int((finished - began).total_seconds() * 1000))
        timings_ms["other"] = max(0, duration_ms - sum(timings_ms.values()))
        _upsert_run(
            db, run_id=run_id, stat_date=stat_date, shop_name=shop.shop_name,
            status=status, stage=stage, message=(message or "")[:500] or None,
            source_path=str(source) if source else None,
            output_path=str(out) if out else None,
            wrote_back=wrote, trigger=trigger,
            feishu_status=None, feishu_error=None,
            counts_json=json.dumps({**(counts or {}), "timings_ms": timings_ms}, ensure_ascii=False),
            started_at=began, finished_at=finished,
            duration_ms=duration_ms,
        )
        item.update(status=status, stage=stage, message=message,
                    source=str(source) if source else None,
                    output=str(out) if out else None, wrote_back=wrote)
        if counts:
            item.update(counts)
        return item

    if not time_has_come(shop, now):
        return record(STATUS_SKIPPED, stage=None,
                      message=f"要等到 {shop.earliest_run_at} 之后才能跑(加拿大站点当天订单还没齐)")
    if is_dual_shop(shop):
        from .dual_job import run_dual

        return run_dual(db, conn, shop, engine=business_engine, stat_date=stat_date,
                        began=began, run_id=run_id, write_back=write_back, folder_map=folder_map,
                        staging=staging, local_dir=local_dir, reservations=reservations,
                        timings=timings_ms, record=record)
    
    try:
        
        
        
        
        with measure(timings_ms, "collect"):
            if open_connection is not None:
                conn = open_connection()
            collected = collect_shop(
                conn, shop.shop_name, stat_date, today=today,
                sales_scope=shop.sales_scope or SCOPE_SELF,
            )
        upsert_snapshot(db, stat_date=stat_date, shop_name=shop.shop_name,
                        collected=collected, collected_at=began)
    except Exception as exc:  # noqa: BLE001
        logger.exception("event=amz_daily_sheet.collect.failed shop=%s", shop.shop_name)
        upsert_snapshot(db, stat_date=stat_date, shop_name=shop.shop_name,
                        error=f"{type(exc).__name__}: {exc}", collected_at=began)
        return record(STATUS_FAILED, stage=STAGE_COLLECT, message=f"{type(exc).__name__}: {exc}")

    
    
    if not collected["sales"] and not shop.zero_fill:
        return record(STATUS_SKIPPED, message="这一天没有订单,按该店铺的配置不写表")

    
    folder, folder_source = resolve_folder(shop.folder_override, shop.operator_name, folder_map)
    if not folder:
        return record(STATUS_FAILED, stage=STAGE_LOCATE,
                      message=f"解析不出 NAS 目录({folder_source})")
    sheet_name = (shop.sheet_name or "").strip() or SHEET_NAME
    
    for attempt in range(SOURCE_MISSING_RETRIES + 1):
        source = None
        stage = STAGE_LOCATE
        try:
            try:
                with measure(timings_ms, "locate"):
                    source = find_sheet_file(folder, shop.shop_name, shop.file_pattern)
            except SheetFileNotFoundError:
                raise
            except NasError as exc:
                return record(STATUS_FAILED, stage=STAGE_LOCATE, message=str(exc))

            if write_back:
                try:
                    if _file_is_open(source):
                        return record(STATUS_SKIPPED, source=source,
                                      message="原表正在被打开,这次没有回写")
                except OSError as exc:
                    return record(STATUS_FAILED, stage=STAGE_LOCATE, source=source,
                                  message=f"无法确认原表是否被打开,未回写:{exc}")

            
            out = staging / f"{stat_date:%Y%m%d}_{source.name}"
            try:
                if reservations is not None:
                    conflict = reservations.claim(source, out, shop.shop_name)
                    if conflict:
                        return record(STATUS_FAILED, stage=STAGE_LOCATE, source=source,
                                      message=f"与 {conflict} 配置了同一个原表或产出文件，未写入，请核对店铺目录")
                
                before = source.stat()
                with measure(timings_ms, "source_copy"):
                    local = _copy_source(source, local_dir)
            except FileNotFoundError:
                raise
            except OSError as exc:
                return record(STATUS_FAILED, stage=STAGE_LOCATE,
                              message=f"原件读不到:{exc}", source=source)
            stage = STAGE_WRITE
            try:
                with measure(timings_ms, "read_layout"):
                    layout = read_layout(local, sheet_name)
                
                
                
                
                
                if write_back and any(day == stat_date for _, day in layout.date_cols):
                    return record(
                        STATUS_SKIPPED, source=source,
                        message=(f"表里已经有 {stat_date.month}/{stat_date.day} 这一列了"
                                 "(可能是手动补的),没再写;要重写请先在表里删掉这一列再重跑"),
                    )
                with measure(timings_ms, "local_stock"):
                    local_stock = _local_stock(conn, layout, shop)
                local_out = local_dir / "result" / source.name
                local_out.parent.mkdir(exist_ok=True)
                stats = yield LocalWrite(local, local_out, dict(stat_date=stat_date,
                    sales=collected["sales"], fba=collected["fba"],
                    grades=collected["grades"], local_stock=local_stock,
                    sheet_name=sheet_name, zero_fill=bool(shop.zero_fill),
                    backfill=parse_backfill(shop.backfill_cols),
                    
                    layout=layout, timings_ms=timings_ms,
                ))
                
                _assert_batch_lock()
                with measure(timings_ms, "publish"):
                    _publish_output(local_out, out)
            except BatchLockLost:
                raise
            except FileNotFoundError:
                raise
            except (WriteError, SurgeryError) as exc:
                return record(STATUS_FAILED, stage=STAGE_WRITE,
                              message=_with_edit_hint(source, before, str(exc)), source=source)
            except Exception as exc:  # noqa: BLE001
                logger.exception("event=amz_daily_sheet.write.failed shop=%s", shop.shop_name)
                return record(STATUS_FAILED, stage=STAGE_WRITE,
                              message=_with_edit_hint(source, before, f"{type(exc).__name__}: {exc}"),
                              source=source)
        except (SheetFileNotFoundError, FileNotFoundError) as exc:
            
            source_missing = stage == STAGE_LOCATE or (
                exc.filename is not None and Path(exc.filename) == source
            )
            if source_missing and attempt < SOURCE_MISSING_RETRIES:
                logger.warning(
                    "event=amz_daily_sheet.source_missing.retry shop=%s retry=%s delay=%s err=%s",
                    shop.shop_name, attempt + 1, SOURCE_MISSING_RETRY_SECONDS, exc,
                )
                with measure(timings_ms, "source_retry_wait"):
                    sleep(SOURCE_MISSING_RETRY_SECONDS)
                continue
            message = f"{type(exc).__name__}: {exc}"
            if stage == STAGE_WRITE:
                message = _with_edit_hint(source, before, message)
            if source_missing:
                message = f"源文件仍不可读,已间隔{SOURCE_MISSING_RETRY_SECONDS}秒重试{SOURCE_MISSING_RETRIES}次。{message}"
            return record(STATUS_FAILED, stage=stage, message=message, source=source)
        break

    counts = {k: v for k, v in stats.items() if k != "verify"}
    skipped_rows = stats.get("skipped_zero_asin_rows", [])
    write_note = None
    if skipped_rows:
        row_numbers = "、".join(str(row) for row in skipped_rows[:10])
        tail = f"等{len(skipped_rows)}行" if len(skipped_rows) > 10 else "行"
        write_note = f"ASIN为0，已跳过第{row_numbers}{tail}，保留这些行的原有数据"
    if not write_back:
        return record(STATUS_OK, source=source, out=out, counts=counts, wrote=False, message=write_note)

    
    
    
    
    
    try:
        now_stat = source.stat()
    except OSError as exc:
        return record(STATUS_FAILED, stage=STAGE_WRITE,
                      message=f"回写前读不到原件(原件没动):{exc}",
                      source=source, out=out, counts=counts)
    if (now_stat.st_mtime_ns, now_stat.st_size) != (before.st_mtime_ns, before.st_size):
        return record(STATUS_FAILED, stage=STAGE_WRITE,
                      message="写表期间原件被改过(多半是运营正开着),没有回写;产出留在产出目录",
                      source=source, out=out, counts=counts)

    
    
    
    
    staged = source.with_name(f".portal-write-{run_id[:8]}-{uuid.uuid4().hex}.part")
    writeback_step = "backup"
    try:
        backup = staging / f"backup_{stat_date:%Y%m%d}_{began:%H%M%S}_{run_id[:8]}_{source.name}"
        
        
        with measure(timings_ms, "backup"):
            shutil.copyfile(local, backup)
        
        writeback_step = "stage_copy"
        with measure(timings_ms, "writeback"):
            shutil.copyfile(local_out, staged)
        writeback_step = "source_check"
        ready_stat = source.stat()
        if (ready_stat.st_mtime_ns, ready_stat.st_size) != (before.st_mtime_ns, before.st_size):
            return record(STATUS_FAILED, stage=STAGE_WRITE,
                          message="准备回写期间原件被改过,没有覆盖", source=source, out=out, counts=counts)
        if _file_is_open(source):
            return record(STATUS_SKIPPED, source=source, out=out, counts=counts,
                          message="原表正在被打开,产出已保留但没有回写")
        writeback_step = "replace"
        _assert_batch_lock()
        with measure(timings_ms, "writeback"):
            os.replace(staged, source)
    except OSError as exc:
        logger.exception("event=amz_daily_sheet.writeback.failed shop=%s step=%s",
                         shop.shop_name, writeback_step)
        return record(STATUS_FAILED, stage=STAGE_WRITE,
                      message=f"回写失败(没有覆盖原件):{exc}", source=source, out=out, counts=counts)
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            logger.warning("event=amz_daily_sheet.stage.cleanup_failed file=%s", staged, exc_info=True)
    return record(STATUS_OK, source=source, out=out, counts=counts, wrote=True, message=write_note)


def _publish_output(local: Path, out: Path) -> None:
    """整份校验通过后原子发布，断线不留下半份 R 盘产出。"""
    staged = out.with_name(f".portal-output-{uuid.uuid4().hex}.part")
    try:
        shutil.copyfile(local, staged)
        _assert_batch_lock()
        os.replace(staged, out)
    finally:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            logger.warning("event=amz_daily_sheet.output.cleanup_failed file=%s", staged, exc_info=True)


def _with_edit_hint(source: Path, before, message: str) -> str:
    """See the collaboration README for environment and data scope."""
    hints = []
    try:
        now = source.stat()
        if (now.st_mtime_ns, now.st_size) != (before.st_mtime_ns, before.st_size):
            hints.append("原件在我们读的时候被保存过(%s)"
                         % datetime.fromtimestamp(now.st_mtime).strftime("%H:%M:%S"))
    except OSError:
        hints.append("原件现在读不到了")
    try:
        if _file_is_open(source):
            hints.append("WPS/Excel 可能正开着这个文件")
    except OSError:
        pass
    if not hints:
        return message
    return "运营可能正在编辑这张表:" + ",".join(hints) + ";这次没写,过会儿重跑即可。原始错误:" + message


def _local_stock(conn, layout, shop: AmzDailySheetShop):
    """本地仓 / 采购中要按表里读出来的 SKU 查,所以只能在这一步现查(见 collector 的说明)。"""
    from .collector import fetch_local_stock

    if not layout.columns.get("local_stock") or not layout.skus:
        return None
    return fetch_local_stock(conn, layout.skus, shop.local_wid, shop_name=shop.shop_name)




def run_morning_job() -> Dict[str, Any]:
    """早班(09:15):只跑**没有**时间限制的店铺。CA 根本不在它的名单里。"""
    return run_sheet_job(trigger=TRIGGER_SCHEDULE, timed=False)


def run_evening_job() -> Dict[str, Any]:
    """晚班(17:00):只跑配置了最早可跑时间的 CA 店铺，当前 DEMO-C128-CA / DEMO-4ABA-CA。"""
    return run_sheet_job(trigger=TRIGGER_SCHEDULE, timed=True)


def register_scheduled_job(*, startup: bool = False, quiet: bool = False) -> None:
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import (
            JOB_ID_AMZ_DAILY_SHEET_EVENING,
            JOB_ID_AMZ_DAILY_SHEET_MORNING,
            get_job_definition,
        )
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[amz-daily-sheet] scheduler not started, skip registration")
            return
        for job_id, func in (
            (JOB_ID_AMZ_DAILY_SHEET_MORNING, run_morning_job),
            (JOB_ID_AMZ_DAILY_SHEET_EVENING, run_evening_job),
        ):
            register_managed_job(
                scheduler, get_job_definition(job_id), func, startup=startup, quiet=quiet
            )
        
        from .batches import WORKER_JOB_ID, resume_pending
        if scheduler.get_job(WORKER_JOB_ID) is None:
            scheduler.add_job(resume_pending, "interval", seconds=15,
                              id=WORKER_JOB_ID, max_instances=1, coalesce=True,
                              next_run_time=datetime.now())
        
        from .delivery_queue import WORKER_JOB_ID as SEND_JOB_ID, drain_pending
        if scheduler.get_job(SEND_JOB_ID) is None:
            scheduler.add_job(drain_pending, "interval", seconds=5,
                              id=SEND_JOB_ID, max_instances=1, coalesce=True,
                              next_run_time=datetime.now())
    except Exception as exc:  # noqa: BLE001
        print(f"[amz-daily-sheet] scheduler register failed (ignored): {exc}")
