"""Independent revised-image work; original production quantities never change."""
from sqlalchemy import BigInteger, Column, DateTime, Integer, JSON, Numeric, String, Text, func

from database import Base


class ArtworkRevisedWork(Base):
    __tablename__ = "listing_artwork_revised_work"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    submission_key = Column(String(64), nullable=False, unique=True, index=True)
    review_id = Column(BigInteger, index=True)  
    sku = Column(String(64), nullable=False, index=True)
    group_id = Column(BigInteger)
    member_skus = Column(JSON, nullable=False)
    designer_name = Column(String(64), nullable=False, index=True)
    designer_uid = Column(BigInteger)
    product_name = Column(String(255))
    business_line = Column(String(32), nullable=False, index=True)
    uploaded_at = Column(DateTime, nullable=False, index=True)
    first_completed_at = Column(DateTime)
    workload_snapshot = Column(JSON)
    sets = Column(Numeric(8, 3))  
    performance_sets = Column(Numeric(10, 3))
    version = Column(Integer, nullable=False, default=1)
    note = Column(Text)
    decision_history = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
