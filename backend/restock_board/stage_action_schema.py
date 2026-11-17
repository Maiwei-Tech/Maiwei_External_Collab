"""Business-MySQL stage log schema. Deployment is explicit; runtime is read-only."""
import argparse

from sqlalchemy import inspect, text


TABLE = "restock_stage_action_log"
COLUMNS = (
    "id", "restock_id", "grade_snapshot_id", "snapshot_date", "shop_name",
    "operator_name", "asin", "local_sku", "grade", "action", "next_date",
    "note", "advice_text", "created_by", "created_at",
)
DDL = f"""CREATE TABLE IF NOT EXISTS {TABLE} (
    id BIGINT PRIMARY KEY AUTO_INCREMENT,
    restock_id BIGINT NOT NULL,
    grade_snapshot_id BIGINT NULL,
    snapshot_date DATE NULL,
    shop_name VARCHAR(80) NOT NULL DEFAULT '',
    operator_name VARCHAR(80) NOT NULL DEFAULT '',
    asin VARCHAR(40) NOT NULL DEFAULT '',
    local_sku VARCHAR(80) NOT NULL DEFAULT '',
    grade VARCHAR(20) NOT NULL DEFAULT '',
    action VARCHAR(40) NOT NULL DEFAULT '',
    next_date DATE NULL,
    note VARCHAR(255) NOT NULL DEFAULT '',
    advice_text VARCHAR(255) NOT NULL DEFAULT '',
    created_by VARCHAR(80) NOT NULL DEFAULT '',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_restock_stage_action_scope (snapshot_date, shop_name, operator_name),
    INDEX idx_restock_stage_action_sku (asin, local_sku),
    INDEX idx_restock_stage_action_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""


def check_schema(conn):
    conn.execute(text(f"SELECT {', '.join(COLUMNS)} FROM {TABLE} LIMIT 0")).close()


def install_schema(engine):
    if engine.dialect.name != "mysql":
        raise RuntimeError("Stage action logs require the board business MySQL database")
    with engine.begin() as conn:
        if not inspect(conn).has_table(TABLE):
            conn.execute(text(DDL))
        check_schema(conn)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Install on configured board MySQL")
    args = parser.parse_args(argv)
    if not args.apply:
        print(f"[PLAN] Install/check {TABLE} on board MySQL; no database connection. Use --apply to deploy.")
        return
    from mwkj2_api.inventory_router import _get_engine
    install_schema(_get_engine())
    print(f"[OK] {TABLE} schema ready")


if __name__ == "__main__":
    main()
