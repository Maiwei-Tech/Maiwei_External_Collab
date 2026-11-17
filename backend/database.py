import os

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, declarative_base

Base = declarative_base()

DATABASE_URL = None

_engine = None
_SessionLocal = None




_POOL_SIZE = int(os.environ.get("DB_POOL_SIZE", "10"))
_MAX_OVERFLOW = int(os.environ.get("DB_MAX_OVERFLOW", "20"))



_POOL_RECYCLE = int(os.environ.get("DB_POOL_RECYCLE", "280"))



_POOL_TIMEOUT = int(os.environ.get("DB_POOL_TIMEOUT", "30"))


def init_db(database_url: str):
    global DATABASE_URL, _engine, _SessionLocal
    DATABASE_URL = database_url

    
    
    
    
    connect_args = {}
    if database_url.startswith('postgresql'):
        connect_args = {
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 3,
        }

    _engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,
        pool_size=_POOL_SIZE,
        max_overflow=_MAX_OVERFLOW,
        pool_recycle=_POOL_RECYCLE,
        pool_timeout=_POOL_TIMEOUT,
        connect_args=connect_args,
    )
    _SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=_engine)

    
    
    
    if database_url.startswith('postgresql'):
        @event.listens_for(_engine, 'connect')
        def _set_pg_session_timezone(dbapi_conn, _conn_record):
            with dbapi_conn.cursor() as cur:
                cur.execute("SET TIME ZONE 'Asia/Shanghai'")


def get_db():
    if _SessionLocal is None:
        return None
    db = _SessionLocal()
    try:
        yield db
    finally:
        db.close()


def __getattr__(name):
    if name == "engine":
        return _engine
    elif name == "SessionLocal":
        return _SessionLocal
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
