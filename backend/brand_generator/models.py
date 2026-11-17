"""
Brand Generator — 商标名生成 + WIPO 搜索 + 操作历史记录。

数据库模型:
- BrandRecord: 生成的商标名 + 对应的 WIPO 搜索 URL + 用户评估结果(可用/不可用/待定)
"""
from sqlalchemy import Column, BigInteger, Integer, String, Text, DateTime, Index
from sqlalchemy.sql import func
from database import Base


class BrandRecord(Base):
    """商标名生成记录。"""
    __tablename__ = "brand_records"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    user_name = Column(String(100), nullable=False, default="")

    brand_name = Column(String(100), nullable=False)
    wipo_url = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    notes = Column(Text, nullable=False, default="")

    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)

    
    
    report_pdf_path = Column(Text, nullable=True)        
    report_image_path = Column(Text, nullable=True)      
    report_uploaded_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("idx_br_user_created", "user_id", "created_at"),
    )