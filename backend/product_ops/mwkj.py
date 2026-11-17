"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from config import config


_engine: Optional[Engine] = None


def _get_mwkj_config() -> Dict[str, Any]:
    cfg = dict(config.get("business_db") or config.get("database", {}))
    override = (config.get("listing") or {}).get("database") or {}
    for key in ("host", "port", "username", "password", "database"):
        value = override.get(key)
        if value not in (None, ""):
            cfg[key] = value
    return cfg


def get_mwkj_engine() -> Engine:
    """mwkj MySQL 只读引擎 — lazy 单例。"""
    global _engine
    if _engine is None:
        cfg = _get_mwkj_config()
        url = (
            f"mysql+pymysql://{cfg['username']}:{cfg['password']}"
            f"@{cfg['host']}:{cfg['port']}/{cfg['database']}"
        )
        
        
        _engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_recycle=3600,
            connect_args={"connect_timeout": 5},
        )
    return _engine
