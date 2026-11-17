"""跨方言 schema introspection helper(`has_table` / `has_column`)。

替代各 migrate.py 文件里手写的 MySQL 特有 SQL
`SELECT FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = DATABASE()`
—— 这条 SQL 在 PG 上跑会报 `function database() does not exist`。

SQLAlchemy `inspect()` API 是跨方言的,自己处理 MySQL / PG / SQLite 各自的
introspection 细节,我们一行调用就够。

用法:
    from db_schema import has_table, has_column

    with engine.begin() as conn:
        if not has_table(conn, "todos"):
            return
        if not has_column(conn, "todos", "list_id"):
            conn.execute(text("ALTER TABLE todos ADD COLUMN list_id INT NULL"))
"""
from sqlalchemy import inspect


def has_table(conn_or_engine, table: str) -> bool:
    """目标 DB 默认 schema 下是否有指定表。"""
    return inspect(conn_or_engine).has_table(table)


def has_column(conn_or_engine, table: str, column: str) -> bool:
    """指定表是否有指定列。表不存在则直接 False(不报错)。"""
    insp = inspect(conn_or_engine)
    if not insp.has_table(table):
        return False
    return column in (c["name"] for c in insp.get_columns(table))
