"""商品分批/采购补救的独立PG夹具；不依赖未提交的组装补报功能。"""
import os
import re
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from database import Base
from auth.models import Department, Role, RoleGroup, User, user_departments
from messages.models import Message
from purchase_warehouse.assembly.models import WarehouseAssemblyEvent
from purchase_warehouse.exception_center.models import WarehouseException
from purchase_warehouse.inbound.models import WarehouseInboundRecord
from purchase_warehouse.qc import source
from purchase_warehouse.qc.models import WarehouseBoard, WarehouseQcItem, WarehouseQcUnit
from purchase_warehouse.receiving.models import WarehousePackage


@pytest.fixture
def isolated_pg(monkeypatch):
    value = os.environ.get("WAREHOUSE_QUANTITY_TEST_PG_URL")
    if not value:
        pytest.skip("需要显式指定全新隔离PostgreSQL商品数量测试库")
    url = make_url(value)
    if (url.drivername != "postgresql+psycopg2" or url.host not in ("127.0.0.1", "localhost")
            or url.port != 6549 or url.username != "nobody" or url.password is not None
            or url.query or not re.fullmatch(r"portal_recon_test_poquantity_[a-f0-9]{8}", url.database or "")
            or os.environ.get("PGPASSWORD")):
        raise RuntimeError("仅允许无密码localhost:6549的portal_recon_test_poquantity_临时库")
    schema = "quantity_case_" + uuid4().hex
    engine = create_engine(url, connect_args={"connect_timeout": 5,
        "options": "-c statement_timeout=10000 -c lock_timeout=5000"})
    scoped = engine.execution_options(schema_translate_map={None: schema})
    rows_by_po = {}
    monkeypatch.setattr(source, "fetch_items_by_order_sn", lambda sn: list(rows_by_po.get(sn, [])))
    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        Base.metadata.create_all(scoped, tables=[RoleGroup.__table__, Role.__table__,
            Department.__table__, User.__table__, user_departments, Message.__table__,
            WarehousePackage.__table__, WarehouseBoard.__table__, WarehouseQcUnit.__table__,
            WarehouseQcItem.__table__, WarehouseAssemblyEvent.__table__, WarehouseInboundRecord.__table__,
            WarehouseException.__table__])
        sessions = sessionmaker(bind=scoped, autoflush=False, expire_on_commit=False)
        with sessions() as setup:
            setup.add_all([User(id=9, username="isolated-qc", full_name="隔离质检员",
                               hashed_password="isolated-only", is_active=True),
                           User(id=19, username="isolated-owner", full_name="隔离采购员",
                                hashed_password="isolated-only", is_active=True)])
            setup.commit()
        yield sessions, rows_by_po
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        engine.dispose()
