"""Hold a dedicated Portal session lock across store checkpoint commits."""
from contextlib import contextmanager
from threading import Lock

from sqlalchemy import text

_local_lock = Lock()
_KEY = 713_021_159
_NAME = "portal_restock_supply_track"


@contextmanager
def run_lock():
    if not _local_lock.acquire(blocking=False):
        yield None
        return
    conn = None
    acquired = False
    try:
        import database
        with database.SessionLocal() as db:
            engine = db.get_bind()
        dialect = engine.dialect.name
        if dialect == "sqlite":
            
            yield lambda: None
            return
        if dialect not in ("postgresql", "mysql"):
            raise RuntimeError("Unsupported supply tracking lock database")
        postgres = dialect == "postgresql"
        conn = engine.connect()
        params = {"key": _KEY} if postgres else {"name": _NAME}
        try:
            acquired = bool(conn.execute(text("SELECT pg_try_advisory_lock(:key)" if postgres else
                                              "SELECT GET_LOCK(:name, 0)"), params).scalar())
            conn.commit()
        except BaseException:
            
            
            conn.invalidate()
            raise
        if not acquired:
            yield None
            return
        
        owner_sql = "SELECT pg_backend_pid()" if postgres else "SELECT CONNECTION_ID()"
        owner = conn.execute(text(owner_sql)).scalar()
        conn.commit()

        def check():
            if conn.invalidated or conn.closed:
                raise RuntimeError("Supply tracking lock connection lost")
            if conn.execute(text(owner_sql)).scalar() != owner:
                raise RuntimeError("Supply tracking lock session changed")
            conn.commit()

        yield check
    finally:
        try:
            if conn is not None:
                try:
                    if acquired:
                        
                        if conn.invalidated:
                            raise RuntimeError("Supply tracking lock session lost")
                        conn.execute(text("SELECT pg_advisory_unlock(:key)" if postgres else
                                          "SELECT RELEASE_LOCK(:name)"), params)
                        conn.commit()
                except Exception:
                    conn.invalidate()
                finally:
                    conn.close()
        finally:
            _local_lock.release()
