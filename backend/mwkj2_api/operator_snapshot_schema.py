"""Explicit installation of operator business-MySQL snapshots; no runtime DDL."""
import argparse

from sqlalchemy import inspect, text

MONTHLY_DDL = """CREATE TABLE IF NOT EXISTS puhuo_operator_score_monthly (
    id BIGINT PRIMARY KEY AUTO_INCREMENT,
    `year` INT NOT NULL,
    `month` INT NOT NULL,
    operator_name VARCHAR(80) NOT NULL DEFAULT '',
    team_name VARCHAR(40) NOT NULL DEFAULT '',
    assess_month INT NULL,
    sold TINYINT NOT NULL DEFAULT 0,
    sales_qty DECIMAL(18,2) NOT NULL DEFAULT 0,
    profit_cny DECIMAL(18,2) NOT NULL DEFAULT 0,
    revenue_cny DECIMAL(18,2) NOT NULL DEFAULT 0,
    exam_score INT NULL,
    profit_score DECIMAL(6,2) NULL,
    volume_score DECIMAL(6,2) NULL,
    exam_pts DECIMAL(6,2) NULL,
    total_score DECIMAL(6,2) NULL,
    tier VARCHAR(40) NOT NULL DEFAULT '',
    profit_redline_broken TINYINT NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_operator_month (`year`, `month`, operator_name),
    INDEX idx_score_monthly_op (operator_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""

WEEKLY_DDL = """CREATE TABLE IF NOT EXISTS puhuo_operator_density_weekly (
    id BIGINT PRIMARY KEY AUTO_INCREMENT,
    week_end DATE NOT NULL,
    operator_name VARCHAR(80) NOT NULL DEFAULT '',
    site VARCHAR(8) NOT NULL DEFAULT '',
    active_listing_count INT NOT NULL DEFAULT 0,
    sales_7d DECIMAL(18,2) NOT NULL DEFAULT 0,
    density DECIMAL(8,2) NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_density_week (week_end, operator_name, site),
    INDEX idx_density_op (operator_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""

SCHEMAS = {
    'puhuo_operator_score_monthly': (('id', 'year', 'month', 'operator_name', 'team_name', 'assess_month', 'sold', 'sales_qty', 'profit_cny', 'revenue_cny', 'exam_score', 'profit_score', 'volume_score', 'exam_pts', 'total_score', 'tier', 'profit_redline_broken', 'created_at', 'updated_at'), MONTHLY_DDL),
    'puhuo_operator_density_weekly': (('id', 'week_end', 'operator_name', 'site', 'active_listing_count', 'sales_7d', 'density', 'created_at', 'updated_at'), WEEKLY_DDL)
}


def check_schema(conn, table):
    columns, _ = SCHEMAS[table]
    projection = ', '.join(f'`{column}`' for column in columns)
    conn.execute(text(f'SELECT {projection} FROM `{table}` LIMIT 0')).close()


def install_schema(engine):
    if engine.dialect.name != 'mysql':
        raise RuntimeError('Operator snapshots require the board business MySQL database')
    with engine.begin() as conn:
        inspector = inspect(conn)
        for table, (_, ddl) in SCHEMAS.items():
            if not inspector.has_table(table):
                conn.execute(text(ddl))
            check_schema(conn, table)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    if not args.apply:
        print('[PLAN] Check/install operator snapshot tables on board MySQL; no database connection. Use --apply to deploy.')
        return
    from mwkj2_api.inventory_router import _get_engine
    install_schema(_get_engine())
    print('[OK] Operator snapshot schema ready')


if __name__ == '__main__':
    main()
