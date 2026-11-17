"""The application's scheduler, never a Codex reminder or a production AI queue."""
import os


def register_scheduled_jobs(startup=False,quiet=False):
    if os.getenv('PORTAL_PROCESS_ROLE')!='scheduler':return
    from scheduler import get_scheduler
    from .service import tick
    scheduler=get_scheduler()
    if scheduler is not None:
        scheduler.add_job(tick,'interval',seconds=60,id='purchase_negotiation_advice_tick',name='采购议价方案：中断恢复',replace_existing=True,max_instances=1,coalesce=True)
