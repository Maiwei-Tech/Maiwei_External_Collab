"""See the collaboration README for environment and data scope."""
from datetime import datetime
import logging
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from .merge import SyncError
from .runtime import Runtime
from .store import Store


log = logging.getLogger(__name__)


def writes_enabled():
    return os.environ.get("FBA_INVOICE_MATERIAL_SYNC_WRITES_ENABLED", "").lower().strip() in {"1", "true", "on", "yes"}


def build_runtime():
    import database
    from fba_inbound.datadir import data_root, disk_ready
    from listing.db import get_db_engine
    from .. import online_settings, params
    from ..service import source_root
    root = source_root() / params.CUSTOMS_DIR
    def readiness():
        if not disk_ready(): raise SyncError("同步数据盘未挂载，停止读写")
        if not root.is_dir(): raise SyncError("NAS 资料目录不可用，停止读写")
        if os.name != "nt" and not any(p.is_mount() for p in (root, *root.parents) if p != Path("/")):
            raise SyncError("NAS 资料目录未挂载，停止读写")
    return Runtime(Store(database.engine), root,
                   data_root("fba-material-sync"), lambda: online_settings.load(get_db_engine()),
                   writable=writes_enabled(), readiness=readiness)


def schedule_due(runtime, stamp):
    settings = runtime.store.settings()
    if not settings["version"] or not settings["data"]["enabled"]: return
    local = stamp.astimezone(ZoneInfo("Asia/Shanghai"))
    if (local.hour, local.minute) < (settings["data"]["hour"], settings["data"]["minute"]): return
    for group in settings["data"]["groups"]:
        if group["enabled"]:
            runtime.store.enqueue(group["department"], "scheduler", kind="scheduled", scheduled_day=local.date().isoformat())


def tick():
    if os.environ.get("PORTAL_PROCESS_ROLE", "").strip() != "scheduler": return
    try:
        runtime = build_runtime()
        schedule_due(runtime, datetime.now(ZoneInfo("Asia/Shanghai")))
        if runtime.store.next_queued() or runtime.store.has_running(): runtime.work_one()
    except Exception as error:
        
        log.warning("event=invoice.material_sync.tick_failed error_type=%s", type(error).__name__)


def register_scheduled_job(scheduler):
    from apscheduler.triggers.interval import IntervalTrigger
    scheduler.add_job(tick, trigger=IntervalTrigger(seconds=60, timezone="Asia/Shanghai"),
                      id="fba_invoice_material_sync", name="发票资料双向同步队列",
                      replace_existing=True, max_instances=1, coalesce=True)
