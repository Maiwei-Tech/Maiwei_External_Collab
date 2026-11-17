"""See the collaboration README for environment and data scope."""
from sqlalchemy import BigInteger, Column, DateTime, Integer, String, func

from database import Base










_PK = BigInteger().with_variant(Integer, "sqlite")


class WarehouseAssemblyEvent(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_assembly_events"

    id = Column(_PK, primary_key=True, autoincrement=True)
    board_no = Column(String(64), nullable=False, index=True)   
    event = Column(String(16), nullable=False)                  
    table_no = Column(String(32))                               
    
    
    operator_name = Column(String(64))
    happened_at = Column(DateTime, nullable=False, server_default=func.now())


class WarehouseAssemblyToken(Base):
    """一行 = 一张组装单二维码里的那个 token。

    为什么必须落表:设计 §6 要求「整板完成即失效」—— 失效是可变状态,无状态凭证
    (JWT)做不到。且不能与登录票共用 jwt_secret_key。见实施计划 §3.1。

    `created_by` 记的是**签发人(质检员,登录态)**,属于签发动作的审计;
    与「组装不记个人」不冲突 —— 那说的是扫码干活的人。
    """

    __tablename__ = "warehouse_assembly_tokens"

    id = Column(_PK, primary_key=True, autoincrement=True)
    board_no = Column(String(64), nullable=False, index=True)

    
    
    token = Column(String(64), nullable=False, unique=True, index=True)

    status = Column(String(16), nullable=False, default="active")   
    expires_at = Column(DateTime, nullable=False)                   

    created_by = Column(BigInteger)          
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    used_at = Column(DateTime)               


class WarehouseAssemblyLine(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "warehouse_assembly_lines"

    id = Column(_PK, primary_key=True, autoincrement=True)
    
    
    name = Column(String(64), nullable=False, unique=True, index=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(),
                        onupdate=func.now())
