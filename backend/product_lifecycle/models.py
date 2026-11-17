
"""See the collaboration README for environment and data scope."""
from sqlalchemy import (
    BigInteger, Boolean, Column, Date, DateTime, Integer, JSON, String, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB

from database import Base



_PK = BigInteger().with_variant(Integer, "sqlite")
_JSON = JSON().with_variant(JSONB, "postgresql")


class LogisticsQuote(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "logistics_quote"
    __table_args__ = (
        UniqueConstraint("country", "carrier", "channel", name="uq_logistics_quote_key"),
    )

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    country = Column(String(64), nullable=False, index=True)      
    carrier = Column(String(64), nullable=False, index=True)      
    channel = Column(String(255), nullable=False)                 

    priority_mode = Column(String(64))                            

    
    
    
    quote_raw = Column(Text)                    
    quote_override = Column(Text)               
    quote_is_image = Column(Boolean, nullable=False, default=False)  

    
    
    
    
    
    transport_override = Column(String(8))      
    
    
    suspended = Column(Boolean, nullable=False, default=False, index=True)

    
    
    tiers_json = Column(_JSON, nullable=False, default=list)

    aging_text = Column(Text)                   
    quote_date = Column(Date)                   
    note = Column(Text)                         
    remark = Column(Text)                       

    
    source_file = Column(String(255))           
    imported_at = Column(DateTime)              
    
    
    active = Column(Boolean, nullable=False, default=True, index=True)

    
    has_versions = Column(Boolean, nullable=False, default=False, server_default="false")

    updated_by = Column(BigInteger)             
    updated_at = Column(DateTime, nullable=False, server_default=func.now(),
                        onupdate=func.now())
    created_at = Column(DateTime, nullable=False, server_default=func.now())

    
    @property
    def effective_quote(self) -> str:
        """实际参与比价的报价文本 —— 人工值优先。"""
        v = (self.quote_override or "").strip()
        return v if v else (self.quote_raw or "")

    @property
    def is_manual(self) -> bool:
        return bool((self.quote_override or "").strip())


class NewArrivalPlan(Base):
    """新品到货后的发货安排 —— 一个 SKU 一行,只有**人做过决定**才会有这一行。

    ★ 为什么「没记录 = 待发货」而不是给每个候选品都插一行 pending:
      候选集是每晚跑批算出来的(见 services/new_arrival.py 的判据),它天天在变。
      预插 pending 行意味着要跟着候选集做增删同步 —— 同步一旦漏一次,
      就会留下一堆「已经发过货了还挂在待办里」的僵尸行,而且没人看得出是同步漏了。
      让「有没有这一行」只表示「人有没有动过」,状态推导永远由当天的数据说了算。

    ★ 表建在**门户 PostgreSQL**。product_lifecycle/router.py 顶上那条不变式:
      「对 mwkj 全程只读,不写任何业务表」。发货安排是门户自己的可编辑数据,
      不是领星镜像,不该破那条。跨库没有 JOIN —— 候选集从 MySQL 读、
      计划从 PG 读,在 Python 里按 SKU 合并,两边都是几千行量级。

    ★ suggested_shop 存的是**做决定当时**系统给的建议,不是现在的建议。
      有了它才能回答「人到底信不信这个建议」——
      没有这一列,建议准不准就永远只能靠猜。
    """

    __tablename__ = "plc_new_arrival_plan"

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    sku = Column(String(64), nullable=False, unique=True, index=True)

    
    target_shop = Column(String(64))            
    status = Column(String(16), nullable=False, default="pending", index=True)
    note = Column(Text)                         

    
    suggested_shop = Column(String(64))
    suggest_basis = Column(String(16))          

    
    decided_by = Column(BigInteger)
    decided_by_name = Column(String(64))
    decided_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(),
                        onupdate=func.now())


class LogisticsVerify(Base):
    """See the collaboration README for environment and data scope."""

    __tablename__ = "logistics_verify"
    __table_args__ = (
        UniqueConstraint("tracking_no", name="uq_logistics_verify_tracking"),
    )

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    
    
    tracking_no = Column(String(128), nullable=False, index=True)
    shipment_no = Column(String(128))           
    carrier = Column(String(64))
    channel = Column(String(128))

    sign_date = Column(Date, nullable=False)    
    days_override = Column(Integer)             
    raw_sign_date = Column(Date)                
    conflict = Column(Boolean, nullable=False, default=False, index=True)

    source = Column(String(24), nullable=False, default="warehouse_upload")
    source_file = Column(String(255))
    note = Column(Text)

    active = Column(Boolean, nullable=False, default=True, index=True)
    uploaded_by = Column(BigInteger)
    uploaded_by_name = Column(String(64))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(),
                        onupdate=func.now())
