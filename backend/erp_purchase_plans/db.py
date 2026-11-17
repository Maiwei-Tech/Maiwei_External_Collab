from __future__ import annotations

import os
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from db_url import build_board_db_url


_engine: Optional[Engine] = None

_POOL_SIZE = int(os.environ.get("ERP_PURCHASE_DB_POOL_SIZE", "5"))
_MAX_OVERFLOW = int(os.environ.get("ERP_PURCHASE_DB_MAX_OVERFLOW", "10"))


def get_engine() -> Engine:
    """Return the ddns/board MySQL engine used by BI/listing data."""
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
