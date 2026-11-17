
"""See the collaboration README for environment and data scope."""
import os
import sys
from datetime import date

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
sys.path.insert(0, os.path.join(_HERE, "mwkj2_api"))


def main() -> int:
    from config import config
    from db_url import build_main_db_url
    import database

    database.init_db(build_main_db_url(config["database"], charset=False))
    db = database.SessionLocal()
    try:
        import inventory_router as ir

        today = date.today()
        exam = ir._fetch_exam_total_scores(db)
        monthly = ir._run_monthly_snapshot(None, today, exam, 1, db)    
        density = ir._run_density_weekly_snapshot(None, today, 1)       
        print("[scorecard-snapshot] %s monthly=%s density=%s" % (today, monthly, density))
        return 0
    except Exception as exc:  
        print("[scorecard-snapshot] FAILED: %r" % exc)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
