"""SKU-bound supplier facts and shared offer cache, separate from product ownership."""
from sqlalchemy import Column, DateTime, Integer, JSON, String

from database import Base


class SupplierOffer(Base):
    __tablename__ = "listing_supplier_offers"
    offer_id = Column(String(32), primary_key=True)
    detail = Column(JSON, nullable=False)
    fetched_at = Column(DateTime, nullable=False)


class SupplierFact(Base):
    __tablename__ = "listing_supplier_facts"
    sku = Column(String(100), primary_key=True)
    source_fingerprint = Column(String(64), nullable=False)
    revision = Column(Integer, nullable=False)
    bindings = Column(JSON, nullable=False)
    confirmed = Column(JSON, nullable=False)
    snapshot = Column(JSON, nullable=False)
    updated_by = Column(Integer, nullable=False)
    updated_at = Column(DateTime, nullable=False)
