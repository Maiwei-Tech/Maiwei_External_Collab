
"""作图交付审核流水，一次提交一行，保留数量快照、日期及审批人。

美工主管维护唯一预估，图片保存成功后系统完成交付；主管可按需退回。
历史人工审核结论、收件人和原日期作为审计保留，不伪造主管确认。

## 三条不变式

★ 新流水的 `accounting_sets` / `accounting_at` / `claimed_sets` 是不可改的提交快照。
  accounting_sets 是本次增量,claimed_sets 只是累计上下文。accounting_sets 为 NULL
  的旧记录保留 pending 按 SKU 复用的兼容行为,不回填或推测历史增量。

★ `recipient_*` 只保存当时收件人。当前审批权限每次从通讯录在职美工部
  主管名单判定，原运营、普通admin、派单代理不因此获得审批权。

★ 驳回**必须带理由**。没有理由的驳回等于把矛盾原样退回给美工,
  他需要据此修改图片；驳回本身不修改主管预估。
"""
from __future__ import annotations

from sqlalchemy import (
    BigInteger, Column, DateTime, Integer, JSON, Numeric, String, Text, func,
)

from database import Base


_PK = BigInteger().with_variant(Integer, "sqlite")

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_COMPLETED = "completed"    
COMPLETED_STATUSES = (STATUS_APPROVED, STATUS_COMPLETED)
STATUS_REJECTED = "rejected"
STATUS_EXPIRED = "expired"        


class ArtworkSetsReview(Base):
    """一次作图交付及主管审核；兼容保留历史确认快照。"""

    __tablename__ = "listing_artwork_sets_review"

    id = Column(_PK, primary_key=True, autoincrement=True)

    
    sku = Column(String(64), nullable=False, index=True)
    group_id = Column(BigInteger, index=True)          
    product_name = Column(String(255))
    designer_name = Column(String(64))                 
    designer_uid = Column(BigInteger)

    
    
    claimed_sets = Column(Numeric(6, 2), nullable=False)
    accounting_sets = Column(Numeric(6, 2), nullable=True)  
    accounting_at = Column(DateTime, nullable=True)        
    submission_key = Column(String(64), nullable=True, unique=True, index=True)
    workload_snapshot = Column(JSON, nullable=True)   
    required_sets = Column(Numeric(6, 2))              
    final_sets = Column(Numeric(6, 2))                 
    image_count = Column(Integer)                      

    
    
    recipient_open_id = Column(String(64))
    recipient_user_id = Column(String(64))
    recipient_name = Column(String(64))
    recipient_uid = Column(BigInteger)                 
    message_id = Column(String(64), index=True)        

    status = Column(String(16), nullable=False, default=STATUS_PENDING, index=True)
    decided_by_uid = Column(BigInteger)
    decided_by_name = Column(String(64))
    decided_at = Column(DateTime)
    
    reject_reason = Column(Text)

    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(),
                        onupdate=func.now())

    @property
    def is_open(self) -> bool:
        return self.status == STATUS_PENDING

    @property
    def has_gap(self) -> bool:
        """美工报的和运营要求的对不上 —— 卡片要把这件事显眼地说出来。"""
        if self.required_sets is None or self.claimed_sets is None:
            return False
        return float(self.required_sets) != float(self.claimed_sets)
