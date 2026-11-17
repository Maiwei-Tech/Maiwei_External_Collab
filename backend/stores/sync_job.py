"""店铺 ACL 周期同步 — 从业务库 amz_shop_list 把运营/负责人绑定写进 user_store_acl。

启动:backend/main.py lifespan 在 init_scheduler() 之后调 register_scheduled_job()。
默认每日北京时间 06:00 跑一次,保持 store-scope 跟随业务库店铺/运营调整。
关闭开关:config.yaml stores.acl_sync.enabled=false。

首次落地仍建议 admin 先手动 POST /api/stores/sync-from-business 一次,核对返回的
skipped_no_matching_user 名单(对不上 full_name/别名的人),补别名或手动绑店后再依赖周期任务。
"""
def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册到主站 backend/scheduler.py 单例 — 每日 06:00 CST 同步一次。

    幂等:sync_stores_from_business 本身幂等(已存在店铺强制覆盖 + ACL 去重插入),
    重复跑只会补差,不会重复加。失败不阻塞 lifespan(整体 try/except)。
    """
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_STORE_ACL_SYNC, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[store-acl-sync] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_STORE_ACL_SYNC),
            _job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:
        print(f"[store-acl-sync] register failed (non-fatal): {e}")
    return


def _job() -> None:
    """单次同步:开一个独立 session,调用核心同步逻辑,打印结果。"""
    from database import SessionLocal
    from stores.router import sync_stores_from_business

    if SessionLocal is None:
        print("[store-acl-sync] SessionLocal 为 None(init_db 还没跑),跳过本次")
        return
    db = SessionLocal()
    try:
        res = sync_stores_from_business(db)
        print(
            f"[store-acl-sync] done: created={res.get('created')} "
            f"updated={res.get('updated')} acl_added={res.get('acl_added')} "
            f"skipped={res.get('skipped_count')}"
        )
        if res.get("skipped_count"):
            print(f"[store-acl-sync] skipped(无匹配门户用户): {res.get('skipped_no_matching_user')}")
    except Exception as e:
        print(f"[store-acl-sync] job failed: {e}")
    finally:
        db.close()
