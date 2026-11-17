"""Listing 模块业务库连接。

默认继承全局 `business_db` 的账号、密码、库名；`listing.database` 只覆盖
Listing/美工模块需要独立切换的字段，例如 host / port。
"""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from config import config


_listing_engine: Optional[Engine] = None


def mysql_error_code(exc: Exception) -> Optional[int]:
    """Read the DBAPI error number without matching SQL or message text."""
    original = getattr(exc, "orig", exc)
    args = getattr(original, "args", ())
    return args[0] if args and isinstance(args[0], int) else None




_LISTING_POOL_SIZE = int(os.environ.get("LISTING_DB_POOL_SIZE", "10"))
_LISTING_MAX_OVERFLOW = int(os.environ.get("LISTING_DB_MAX_OVERFLOW", "20"))






_LISTING_READ_TIMEOUT = int(os.environ.get("LISTING_DB_READ_TIMEOUT", "60"))
_LISTING_WRITE_TIMEOUT = int(os.environ.get("LISTING_DB_WRITE_TIMEOUT", "60"))
_LISTING_LOCK_WAIT = int(os.environ.get("LISTING_DB_LOCK_WAIT_TIMEOUT", "10"))
_LISTING_POOL_TIMEOUT = int(os.environ.get("LISTING_DB_POOL_TIMEOUT", "10"))


def _listing_connect_args() -> Dict[str, Any]:
    return {
        "connect_timeout": 5,
        "read_timeout": _LISTING_READ_TIMEOUT,
        "write_timeout": _LISTING_WRITE_TIMEOUT,
        "init_command": f"SET SESSION lock_wait_timeout={_LISTING_LOCK_WAIT}",
    }


def get_listing_db_config() -> Dict[str, Any]:
    """返回 Listing 专用 DB 配置。

    `listing.database` 是覆盖层，未配置的字段继续沿用 `business_db`。
    """
    cfg = dict(config.get("business_db") or config.get("database", {}))
    override = (config.get("listing") or {}).get("database") or {}

    for key in ("host", "port", "username", "password", "database"):
        value = override.get(key)
        if value not in (None, ""):
            cfg[key] = value

    return cfg


def build_listing_db_url(db_config: Optional[Dict[str, Any]] = None) -> str:
    cfg = db_config or get_listing_db_config()
    return (
        f"mysql+pymysql://{cfg['username']}:{cfg['password']}"
        f"@{cfg['host']}:{cfg['port']}/{cfg['database']}"
    )


def get_db_engine(db_config: Optional[Dict[str, Any]] = None) -> Engine:
    """Listing / 美工模块读写 mwkj 库的 SQLAlchemy engine。"""
    global _listing_engine
    
    
    if db_config is not None:
        return create_engine(
            build_listing_db_url(db_config),
            pool_pre_ping=True,
            connect_args=_listing_connect_args(),
        )
    if _listing_engine is None:
        _listing_engine = create_engine(
            build_listing_db_url(),
            pool_pre_ping=True,
            pool_size=_LISTING_POOL_SIZE,
            max_overflow=_LISTING_MAX_OVERFLOW,
            pool_recycle=1800,
            pool_timeout=_LISTING_POOL_TIMEOUT,
            connect_args=_listing_connect_args(),
        )
    return _listing_engine
