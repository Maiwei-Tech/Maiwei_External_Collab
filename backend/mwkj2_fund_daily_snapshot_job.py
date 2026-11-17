
"""See the collaboration README for environment and data scope."""
import os
import sys
from datetime import date

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "mwkj2_api"))


def _admin_user(db):
    """取任一 admin 账号,只用于让 _resolve_sid_filter 返回 None(全量 scope)。"""
    from auth.models import Role, User

    return (
        db.query(User)
        .join(Role, Role.id == User.role_id)
        .filter(Role.code == "admin", User.is_active.is_(True))
        .order_by(User.id)
        .first()
    )


def main() -> int:
    from config import config
    from db_url import build_main_db_url
    import database

    database.init_db(build_main_db_url(config["database"], charset=False))
    db = database.SessionLocal()
    try:
        from mwkj2_api import index_bi_router as bi
        from mwkj2_api import inventory_router as ir

        admin = _admin_user(db)
        if admin is None:
            print("[fund-daily-snapshot] FAILED: 找不到可用的 admin 账号")
            return 1

        today = date.today()
        first_available_written = ir._refresh_first_available_snapshot(db, today)
        payload = bi.fund_occupation.__wrapped__(
            group_type="ph", current_user=admin, db=db
        )
        written = ir._run_fund_daily_snapshot(payload, today, db)
        print(
            "[fund-daily-snapshot] %s rows=%s first_available=%s"
            % (today, written, first_available_written)
        )
        return 0
    except Exception as exc:  
        print("[fund-daily-snapshot] FAILED: %r" % exc)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
