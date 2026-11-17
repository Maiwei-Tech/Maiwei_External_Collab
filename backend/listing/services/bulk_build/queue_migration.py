"""See the collaboration README for environment and data scope."""
from sqlalchemy import inspect, text

MIGRATION_ID = '20260908_01_bulk_durable_queue'


def upgrade(conn):
    table = 'listing_bulk_batch'
    if not inspect(conn).has_table(table):
        raise RuntimeError('listing_bulk_batch missing: initialize Listing business tables first')
    if conn.dialect.name == 'mysql':
        from listing.services import schema_cache
        from . import learning

        for ddl in (schema_cache._DDL_PT_LIST, schema_cache._DDL_PT_SCHEMA,
                    schema_cache._DDL_PT_REQUIRED, schema_cache._DDL_ISSUE_LOG, learning.DDL):
            conn.execute(text(ddl))
        if 'learned_json' not in {c['name'] for c in inspect(conn).get_columns('amazon_pt_required')}:
            conn.execute(text('ALTER TABLE amazon_pt_required ADD COLUMN learned_json LONGTEXT NULL'))
        if 'seller_id' not in {c['name'] for c in inspect(conn).get_columns('amazon_pt_schema')}:
            conn.execute(text("ALTER TABLE amazon_pt_schema "
                              "ADD COLUMN seller_id VARCHAR(64) NOT NULL DEFAULT '', "
                              "DROP INDEX uk_pt_mp, "
                              "ADD UNIQUE KEY uk_pt_mp (product_type, marketplace_id, locale, seller_id)"))
    existing = {c['name'] for c in inspect(conn).get_columns(table)}
    for name, typ in (
        ('run_token', 'VARCHAR(64) NULL'),
        ('run_submit', 'INTEGER NOT NULL DEFAULT 0'),
        ('run_limit', 'INTEGER NOT NULL DEFAULT 0'),
        ('run_processed', 'INTEGER NOT NULL DEFAULT 0'),
        ('run_row_id', 'BIGINT NULL'),
        ('run_attempts', 'INTEGER NOT NULL DEFAULT 0'),
        ('recheck_attempts', 'INTEGER NOT NULL DEFAULT 0'),
        ('run_requested_by', 'VARCHAR(80) NULL'),
        ('run_requested_at', 'DATETIME NULL'),
        ('run_available_at', 'DATETIME NULL'),
        ('heartbeat_at', 'DATETIME NULL'),
        ('lease_expires_at', 'DATETIME NULL'),
    ):
        if name not in existing:
            conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {name} {typ}'))
    if 'idx_bulk_queue' not in {i['name'] for i in inspect(conn).get_indexes(table)}:
        conn.execute(text(f'CREATE INDEX idx_bulk_queue ON {table} (status, run_available_at)'))
    row_columns = {c['name'] for c in inspect(conn).get_columns('listing_bulk_row')}
    if 'recheck_attempts' not in row_columns:
        conn.execute(text('ALTER TABLE listing_bulk_row ADD COLUMN recheck_attempts INTEGER NOT NULL DEFAULT 0'))


def main():
    import argparse
    from listing.db import get_db_engine
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true', help='Apply queue and cache/lesson business MySQL DDL')
    args = parser.parse_args()
    if not args.execute:
        print(f'{MIGRATION_ID}: queue columns/index and cache/lesson schema; pass --execute to apply explicitly.')
        return
    engine = get_db_engine()
    if engine.dialect.name != 'mysql':
        raise RuntimeError('This command must target the configured Listing business MySQL, not Portal')
    with engine.connect() as conn:
        if conn.execute(text("SELECT GET_LOCK('listing_bulk_queue_migration', 30)")).scalar() != 1:
            raise RuntimeError('Could not acquire migration lock')
        try:
            upgrade(conn)
            conn.commit()
        finally:
            conn.execute(text("SELECT RELEASE_LOCK('listing_bulk_queue_migration')"))
    print(f'{MIGRATION_ID}: applied; no business rows modified')


if __name__ == '__main__':
    main()
