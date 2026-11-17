"""See the collaboration README for environment and data scope."""
from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Integer, JSON, String, Text, func,
)
from sqlalchemy.dialects.postgresql import JSONB

from database import Base





DEV_TABLE_PREFIX = ""



IdType = BigInteger().with_variant(Integer, "sqlite")


class WarehousePackage(Base):
    """一个物理包裹一行。`logistics_no` 唯一索引是防重扫的硬闸。"""

    __tablename__ = DEV_TABLE_PREFIX + "warehouse_packages"

    id = Column(IdType, primary_key=True, autoincrement=True)

    
    
    logistics_no = Column(String(128), nullable=False, unique=True, index=True)
    
    parent_logistics_no = Column(String(128), nullable=True, index=True)
    parent_relation_json = Column(JSON().with_variant(JSONB, "postgresql"), nullable=True)
    logistics_company = Column(String(64))

    
    label_photo_url = Column(Text)      
    package_photo_url = Column(Text)    

    
    no_source = Column(String(16), nullable=False, default="barcode_client")
    match_status = Column(String(16), nullable=False, default="pending")      
    
    
    matched_orders_json = Column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=list
    )

    
    
    
    staging_location = Column(String(64))

    
    
    arrival_status = Column(String(16), nullable=False, default="normal")

    
    
    company = Column(String(64))

    remark = Column(Text)               

    
    is_resupply = Column(Boolean, nullable=False, default=False)
    resolution_id = Column(IdType, index=True)

    status = Column(String(16), nullable=False, default="已签收")

    received_by = Column(IdType)
    
    
    received_by_name = Column(String(64))
    received_at = Column(DateTime, nullable=False, server_default=func.now())  
    registration_cancelled_at = Column(DateTime)
    registration_cancelled_by = Column(IdType)
    registration_cancelled_by_name = Column(String(120))


class WarehouseStagingLocation(Base):
    """暂存位名录 —— 只管「现在可以选哪些位置」,不承载任何历史。

    ⚠️ **刻意不与 warehouse_packages 建外键。** 包裹上存的是收货那一刻的名字快照:
    这里改名、删除,已登记的记录纹丝不动。理由和 received_by_name 一样 —— 货当时
    放在叫「PH01」的位置上是历史事实,不该因为今天把牌子换了就被改写。

    代价是这张表删掉一行后,历史里那个名字成了「查得到记录、名录里没有」的孤儿名。
    这是有意接受的:账要如实,不要好看。
    """

    __tablename__ = "warehouse_staging_locations"

    id = Column(IdType, primary_key=True, autoincrement=True)
    
    name = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
