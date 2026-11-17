"""Explicit Listing MySQL precision migration; run before enabling quarter sets.

Preview: python -m listing.services.artwork_sets_migration
Apply:   python -m listing.services.artwork_sets_migration --execute
No business values are recalculated and no runtime/startup code invokes this CLI.
"""
from decimal import Decimal

from sqlalchemy import inspect, literal, text

MIGRATION_ID = "20260924_01_artwork_quarter_sets"
COLUMNS = {
    "listing_product_master": ("artwork_required_sets", "image_completed_sets"),
    "listing_artwork_tasks": ("required_sets", "completed_sets", "credited_sets", "audited_sets"),
    "listing_artwork_groups": ("required_sets", "completed_sets"),
    "listing_artwork_revision_credits": ("sets",),
    "listing_artwork_monthly_quota": ("completed", "optimized", "dn_puhuo", "dn_aplus", "multi_platform"),
}


def plan(conn):
    """Inspect actual definitions; preserve defaults, nullability and comments."""
    if conn.dialect.name != "mysql":
        raise RuntimeError("Target must be the Listing business MySQL, not Portal")
    inspector = inspect(conn)
    statements = []
    for table, names in COLUMNS.items():
        if not inspector.has_table(table):
            raise RuntimeError(f"Required table is missing: {table}")
        columns = {column["name"]: column for column in inspector.get_columns(table)}
        changes = []
        for name in names:
            if name not in columns:
                raise RuntimeError(f"Required column is missing: {table}.{name}")
            column = columns[name]
            typ = column["type"]
            scale = getattr(typ, "scale", 0) or 0
            if scale >= 3:
                continue
            precision = max(12, (getattr(typ, "precision", 0) or 10) - scale + 3)
            unsigned = " UNSIGNED" if getattr(typ, "unsigned", False) else ""
            definition = f"MODIFY COLUMN `{name}` DECIMAL({precision},3){unsigned}"
            definition += " NULL" if column["nullable"] else " NOT NULL"
            default = column.get("default")
            if default is not None:
                
                number = Decimal(str(default).strip("'"))
                if not number.is_finite():
                    raise ValueError(f"Non-finite default for {table}.{name}")
                definition += f" DEFAULT {number}"
            if column.get("comment"):
                comment = literal(column["comment"]).compile(
                    dialect=conn.dialect, compile_kwargs={"literal_binds": True})
                definition += f" COMMENT {comment}"
            changes.append(definition)
        if changes:
            statements.append(f"ALTER TABLE `{table}` " + ", ".join(changes))
    return statements


def upgrade(conn):
    for statement in plan(conn):
        conn.execute(text(statement))
    if plan(conn):
        raise RuntimeError("Artwork precision verification failed")


def main():
    import argparse
    from listing.db import get_db_engine
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    engine = get_db_engine()
    with engine.connect() as conn:
        if not args.execute:
            statements = plan(conn)
            print(MIGRATION_ID + ": preview only; --execute applies schema changes")
            print("\n".join(statements) or "All quantity columns already support three decimals")
            return
        if conn.execute(text("SELECT GET_LOCK('listing_artwork_sets_migration', 30)")).scalar() != 1:
            raise RuntimeError("Could not acquire migration lock")
        try:
            upgrade(conn)
            conn.commit()
        finally:
            conn.execute(text("SELECT RELEASE_LOCK('listing_artwork_sets_migration')"))
    print(MIGRATION_ID + ": verified; historical quantities were not recalculated")


if __name__ == "__main__":
    main()
