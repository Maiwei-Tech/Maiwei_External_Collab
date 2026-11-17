from __future__ import annotations

import sys

from config import config
from database import init_db
from db_url import build_main_db_url
from deployment_migrations.runner import run_pending_migrations


def main() -> int:
    try:
        database_url = build_main_db_url(config["database"], charset=False)
        init_db(database_url)
        import database

        if database.engine is None:
            raise RuntimeError("database engine was not initialized")
        applied = run_pending_migrations(database.engine)
        if applied:
            print(f"[deploy-migrations] applied: {', '.join(applied)}")
        else:
            print("[deploy-migrations] no pending migrations")
        return 0
    except Exception as exc:
        print(f"[deploy-migrations] failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
