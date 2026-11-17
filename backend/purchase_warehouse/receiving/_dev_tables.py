"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import sys

from sqlalchemy import text
from sqlalchemy.engine import Engine

DEV_MARK = "[DEV-TEMP 2026-08-12]"
DEV_COMMENT = (
    f"{DEV_MARK} 云仓收货开发临时表,开发完成后 DROP。"
    "设计见 docs/operations/2026-08-12-warehouse-receiving-and-exception-design.md"
)


_FIND_MARKED = text(
    """
    SELECT c.relname
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    LEFT JOIN pg_description d ON d.objoid = c.oid AND d.objsubid = 0
    WHERE n.nspname = 'public'
      AND c.relkind = 'r'
      AND left(c.relname, 4) = 'dev_'
      AND d.description LIKE :mark
    ORDER BY c.relname
    """
)


def _engine() -> Engine:
    from config import config
    from database import init_db
    from db_url import build_main_db_url

    init_db(build_main_db_url(config["database"], charset=False))
    import database

    if database.engine is None:
        raise RuntimeError("database engine was not initialized")
    if database.engine.dialect.name != "postgresql":
        raise RuntimeError(
            f"本脚本只支持 PostgreSQL 主库,当前方言: {database.engine.dialect.name}"
        )
    return database.engine


def create() -> None:
    from purchase_warehouse.receiving.models import DEV_TABLE_PREFIX, WarehousePackage

    if not DEV_TABLE_PREFIX:
        raise SystemExit(
            "models.DEV_TABLE_PREFIX 已清空(表名已切正式),本脚本只用于开发期临时表。"
            "正式表请走 deployment_migrations 的 v045。"
        )

    with _engine().begin() as conn:
        for model in (WarehousePackage,):
            model.__table__.create(bind=conn, checkfirst=True)
            conn.execute(
                text(f'COMMENT ON TABLE "{model.__tablename__}" IS :c'),
                {"c": DEV_COMMENT},
            )
            print(f"  [created+marked] {model.__tablename__}")


def list_marked() -> list[str]:
    with _engine().connect() as conn:
        names = list(conn.execute(_FIND_MARKED, {"mark": DEV_MARK + "%"}).scalars())
    if names:
        print(f"带 {DEV_MARK} 标记的开发临时表({len(names)} 张):")
        for name in names:
            print(f"  {name}")
    else:
        print(f"没有带 {DEV_MARK} 标记的表 —— 已清理干净,或还没建。")
    return names


def drop() -> None:
    engine = _engine()
    with engine.connect() as conn:
        names = list(conn.execute(_FIND_MARKED, {"mark": DEV_MARK + "%"}).scalars())

    if not names:
        print(f"没有带 {DEV_MARK} 标记的 dev_ 表,无需清理。")
        return

    with engine.begin() as conn:
        for name in names:
            conn.execute(text(f'DROP TABLE IF EXISTS "{name}" CASCADE'))
            print(f"  [dropped] {name}")
    print(f"已删除 {len(names)} 张开发临时表。")


def main(argv: list[str]) -> int:
    actions = {"create": create, "list": list_marked, "drop": drop}
    action = argv[1] if len(argv) > 1 else ""
    if action not in actions:
        print(f"用法: python -m purchase_warehouse.receiving._dev_tables "
              f"{{{'|'.join(actions)}}}", file=sys.stderr)
        return 2
    actions[action]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
