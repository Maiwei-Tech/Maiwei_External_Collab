"""product_ops AI 审图状态表。

本模块只保存“运营是否采用 AI 套图”的产品级状态与版本关系；
实际图片文件仍由 prompt_gen_drawdev_history 管理。
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from database import Base


IdType = BigInteger().with_variant(Integer, "sqlite")


class ProductOpsAiSkuState(Base):
    """SKU 级 AI 套图状态。

    status:
      seen / queued / generating / waiting_input / pending_review /
      accepted / sent_to_artwork / failed
    """

    __tablename__ = "product_ops_ai_sku_state"

    id = Column(IdType, primary_key=True, autoincrement=True)
    sku = Column(String(100), nullable=False, unique=True, index=True)
    status = Column(String(32), nullable=False, default="seen", index=True)
    latest_set_id = Column(IdType, ForeignKey("product_ops_ai_image_sets.id"), nullable=True)

    seen_at = Column(DateTime, server_default=func.now(), nullable=False)
    auto_queued_at = Column(DateTime, nullable=True)
    auto_started_at = Column(DateTime, nullable=True)
    auto_finished_at = Column(DateTime, nullable=True)
    generation_attempts = Column(Integer, nullable=False, default=0)

    last_error = Column(Text, nullable=False, default="")
    last_error_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)
    updated_at = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index("idx_product_ops_ai_state_status_created", "status", "created_at"),
    )


class ProductOpsAiImageSet(Base):
    """单次 AI 套图生成版本。

    drawdev_history_id 指向 prompt_gen_drawdev_history.id。这里冗余保存输入快照、
    prompts 与 images JSON，是给 product_ops 和后续 listing app 对接的稳定只读契约。
    """

    __tablename__ = "product_ops_ai_image_sets"

    id = Column(IdType, primary_key=True, autoincrement=True)
    generation_job_id = Column(IdType, nullable=True)
    sku = Column(String(100), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    drawdev_history_id = Column(BigInteger, nullable=True, index=True)
    group_id = Column(IdType, nullable=True, index=True)  

    source = Column(String(16), nullable=False, default="manual")  
    status = Column(String(32), nullable=False, default="pending_review")
    decision = Column(String(32), nullable=False, default="pending_review")

    input_snapshot_json = Column(Text, nullable=False, default="{}")
    prompts_json = Column(Text, nullable=False, default="[]")
    images_json = Column(Text, nullable=False, default="[]")
    images_ok = Column(Integer, nullable=False, default=0)
    images_total = Column(Integer, nullable=False, default=0)

    bed_status = Column(String(32), nullable=False, default="", index=True)
    bed_attempts = Column(Integer, nullable=False, default=0)
    bed_error = Column(Text, nullable=False, default="")
    bed_uploaded_count = Column(Integer, nullable=False, default=0)
    bed_total_count = Column(Integer, nullable=False, default=0)
    bed_queued_at = Column(DateTime, nullable=True, index=True)
    bed_started_at = Column(DateTime, nullable=True)
    bed_finished_at = Column(DateTime, nullable=True)
    bed_lease_owner = Column(String(100), nullable=False, default="")
    bed_lease_expires_at = Column(DateTime, nullable=True, index=True)

    decision_by_id = Column(BigInteger, nullable=True)
    decision_by_name = Column(String(100), nullable=False, default="")
    decided_at = Column(DateTime, nullable=True)
    error_message = Column(Text, nullable=False, default="")

    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)
    updated_at = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("sku", "version", name="uq_product_ops_ai_sku_version"),
        Index("uq_product_ops_ai_sets_generation_job", "generation_job_id", unique=True),
        Index("idx_product_ops_ai_sets_sku_created", "sku", "created_at"),
        Index("idx_product_ops_ai_sets_bed_status_queued", "bed_status", "bed_queued_at", "id"),
    )


class ProductOpsAiGenerationJob(Base):
    """Scheduling row for Product Ops AI generation.

    The job table coordinates web-triggered and scheduler-triggered generation.
    Final image data still lives in ProductOpsAiImageSet / prompt_gen history.
    """

    __tablename__ = "product_ops_ai_generation_jobs"

    id = Column(IdType, primary_key=True, autoincrement=True)
    sku = Column(String(100), nullable=False, index=True)
    group_id = Column(IdType, nullable=True, index=True)  
    source = Column(String(16), nullable=False, default="manual", index=True)
    priority = Column(Integer, nullable=False, default=100, index=True)
    status = Column(String(32), nullable=False, default="queued", index=True)

    requested_by_id = Column(BigInteger, nullable=True)
    requested_by_name = Column(String(100), nullable=False, default="")

    lease_owner = Column(String(100), nullable=False, default="")
    lease_expires_at = Column(DateTime, nullable=True, index=True)
    attempts = Column(Integer, nullable=False, default=0)

    error_message = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, server_default=func.now(), nullable=False, index=True)
    started_at = Column(DateTime, nullable=True)
    deadline_at = Column(DateTime, nullable=True, index=True)
    finished_at = Column(DateTime, nullable=True)
    updated_at = Column(
        DateTime,
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        Index(
            "idx_product_ops_ai_jobs_status_priority_created",
            "status",
            "priority",
            "created_at",
            "id",
        ),
        Index("idx_product_ops_ai_jobs_sku_status", "sku", "status"),
    )
