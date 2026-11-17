"""备货提醒设置及逐人逐日发送记录；只在部署迁移中建表。"""
from sqlalchemy import Boolean, Column, Date, DateTime, Integer, JSON, String, UniqueConstraint
from database import Base


class RestockReminderSettings(Base):
    __tablename__ = "restock_track_reminder_settings"
    id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, nullable=False, default=False)
    purchase_user_ids = Column(JSON, nullable=False, default=list)
    version = Column(Integer, nullable=False, default=1)
    updated_by = Column(Integer)
    updated_at = Column(DateTime)


class RestockReminderDelivery(Base):
    __tablename__ = "restock_track_reminders"
    id = Column(Integer, primary_key=True, autoincrement=True)
    reminder_date = Column(Date, nullable=False, index=True)
    recipient_id = Column(Integer, nullable=False)
    recipient_name = Column(String(100), nullable=False)
    status = Column(String(24), nullable=False)
    payload = Column(JSON, nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime)
    claimed_at = Column(DateTime)
    sent_at = Column(DateTime)
    message_id = Column(String(128))
    diagnostic = Column(String(300))
    created_at = Column(DateTime, nullable=False)
    __table_args__ = (UniqueConstraint("reminder_date", "recipient_id", name="uq_restock_reminder_day_recipient"),)
