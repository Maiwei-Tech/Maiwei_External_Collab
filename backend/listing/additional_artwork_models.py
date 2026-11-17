"""Request-scoped additional artwork; never replaces a SKU's original task."""
from sqlalchemy import (
    BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Integer, JSON,
    Numeric, String, Text,
)

from database import Base

_PK = BigInteger().with_variant(Integer, "sqlite")


class ArtworkAdditionalRequest(Base):
    __tablename__ = "listing_artwork_additional_requests"
    __table_args__ = (
        CheckConstraint("status IN ('pending','assigned','uploading','review','rejected','done','cancelled')",
                        name="ck_additional_artwork_request_status"),
    )

    id = Column(_PK, primary_key=True, autoincrement=True)
    request_key = Column(String(36), nullable=False, unique=True)
    payload_hash = Column(String(64), nullable=False)
    member_skus = Column(JSON, nullable=False)
    products = Column(JSON, nullable=False)
    business_line = Column(String(16), nullable=False, index=True)
    deliverable_type = Column(String(32), nullable=False)
    factor = Column(Numeric(8, 3), nullable=False)
    creator_uid = Column(BigInteger, nullable=False, index=True)
    creator_name = Column(String(160), nullable=False)
    note = Column(Text, nullable=False, default="")
    image_language = Column(String(32), nullable=False, default="")
    status = Column(String(16), nullable=False, default="pending", index=True)
    designer_uid = Column(BigInteger, index=True)
    designer_name = Column(String(160))
    required_sets = Column(Numeric(8, 3))
    final_sets = Column(Numeric(8, 3))
    current_delivery_id = Column(BigInteger)
    version = Column(Integer, nullable=False, default=1)
    audit = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, nullable=False)
    assigned_at = Column(DateTime)
    submitted_at = Column(DateTime, index=True)
    approved_at = Column(DateTime)


class ArtworkAdditionalDelivery(Base):
    __tablename__ = "listing_artwork_additional_deliveries"
    __table_args__ = (
        CheckConstraint("status IN ('uploading','failed','ready')", name="ck_additional_artwork_delivery_status"),
    )

    id = Column(_PK, primary_key=True, autoincrement=True)
    upload_key = Column(String(36), nullable=False, unique=True)
    request_id = Column(_PK, ForeignKey("listing_artwork_additional_requests.id"), nullable=False, index=True)
    fingerprints = Column(JSON, nullable=False)
    image_urls = Column(JSON, nullable=False)
    status = Column(String(16), nullable=False)
    uploader_uid = Column(BigInteger, nullable=False)
    uploader_name = Column(String(160), nullable=False)
    request_version = Column(Integer, nullable=False)
    lease_token = Column(String(36), nullable=False)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    completed_at = Column(DateTime)
    error = Column(Text)
