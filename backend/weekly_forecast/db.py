"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from db_url import build_board_db_url

_engine: Optional[Engine] = None

_POOL_SIZE = int(os.environ.get("WEEKLY_FORECAST_DB_POOL_SIZE", "3"))
_MAX_OVERFLOW = int(os.environ.get("WEEKLY_FORECAST_DB_MAX_OVERFLOW", "5"))


def get_engine() -> Engine:
    """业务库 engine(与 BI/listing 同一台 MySQL)。"""
    global _engine
    if _engine is None:
        _engine = create_engine(
            build_board_db_url(charset=True),
            pool_pre_ping=True,
            pool_size=_POOL_SIZE,
            max_overflow=_MAX_OVERFLOW,
            pool_recycle=1800,
            connect_args={"connect_timeout": 5},
        )
    return _engine
