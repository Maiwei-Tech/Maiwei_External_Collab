"""显式创建在线资料配置和补资料请求表，不在 Web/Scheduler/worker 启动时执行。"""
import argparse
from sqlalchemy import inspect, text
from .online_tables import metadata


def upgrade(engine):
    if engine.dialect.name != "mysql":
        raise RuntimeError("在线发票资料迁移仅支持现役 MySQL 业务库")
    with engine.connect() as conn:
        if conn.execute(text("SELECT GET_LOCK('fba_invoice.online_migrate', 10)")).scalar() != 1:
            raise RuntimeError("未取得在线资料迁移锁")
        try:
            if not inspect(conn).has_table("fba_invoice_run"):
                raise RuntimeError("请先完成现有发票业务表迁移")
            metadata.create_all(conn)
            conn.commit()
        finally:
            conn.execute(text("SELECT RELEASE_LOCK('fba_invoice.online_migrate')"))
            conn.commit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--database", required=True)
    args = parser.parse_args()
    if not args.apply:
        parser.error("需要显式 --apply")
    from listing.db import get_db_engine
    engine = get_db_engine()
    if engine.url.database != args.database:
        parser.error("确认库名与业务库配置不一致")
    upgrade(engine)
    print("在线发票资料业务表迁移完成")


if __name__ == "__main__":
    main()
