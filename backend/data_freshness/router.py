"""管理端实时体检：admin 手动核对各表新鲜度,与每日巡检共用同一套判定。"""
from fastapi import APIRouter, Depends
from sqlalchemy import create_engine

from auth.dependencies import require_admin
from config import config
from data_freshness.checker import load_checks, run_checks
from db_url import build_board_db_url

router = APIRouter(prefix="/api/data-freshness", tags=["数据新鲜度"])

_engine = None


def _business_engine():
    """有界小连接池 + 严格超时(照搬 mwkj2_api.inventory_router),体检不拖垮业务读。"""
    global _engine
    if _engine is None:
        _engine = create_engine(
            build_board_db_url(charset=True),
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_size=1,
            max_overflow=0,
            pool_timeout=5,
            connect_args={
                "connect_timeout": 5,
                "init_command": "SET SESSION MAX_EXECUTION_TIME=15000",
                "read_timeout": 20,
                "write_timeout": 10,
                "ssl_disabled": True,
            },
        )
    return _engine


@router.get("/status")
def status(_=Depends(require_admin)):
    section = config.get("data_freshness")
    checks = load_checks((section or {}).get("checks") if isinstance(section, dict) else None)
    results = run_checks(_business_engine(), checks)
    return {"results": results,
            "alert_configured": bool(str((section or {}).get("alert_receive_id") or "").strip())
            if isinstance(section, dict) else False}
