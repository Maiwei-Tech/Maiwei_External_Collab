"""Explicit, evidence-backed operational incidents; independent of weekly quotas."""
from datetime import datetime, timedelta, timezone
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import Column, Integer, String, DateTime, JSON, ForeignKey, Index
from database import Base


class ProductIncident(Base):
    __tablename__ = 'ops_product_incidents'
    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    created_by = Column(Integer, ForeignKey('users.id'), nullable=False)
    sid = Column(String(32), nullable=False)
    asin = Column(String(16), nullable=False)
    seller_sku = Column(String(128), nullable=False)
    shop = Column(String(128), nullable=False)
    operator = Column(String(128), nullable=False)
    kind = Column(String(32), nullable=False)
    priority = Column(String(4), nullable=False)
    fact = Column(String(1000), nullable=False)
    impact = Column(String(1000), nullable=False)
    evidence = Column(String(2000), nullable=False)
    status = Column(String(16), nullable=False, default='open')
    created_at = Column(DateTime, nullable=False)
    response_due_at = Column(DateTime, nullable=False)
    due_at = Column(DateTime, nullable=False)
    acknowledged_at = Column(DateTime)
    resolved_at = Column(DateTime)
    events = Column(JSON, nullable=False, default=list)
    __table_args__ = (Index('ix_ops_incident_scope', 'sid', 'status', 'due_at'),)


class IncidentCreate(BaseModel):
    sid: str = Field(min_length=1, max_length=32)
    asin: str = Field(min_length=1, max_length=16)
    seller_sku: str = Field(min_length=1, max_length=128)
    kind: Literal['listing_blocked', 'supply_gap', 'ad_spend', 'price_error', 'other']
    priority: Literal['P1', 'P2']
    fact: str = Field(min_length=10, max_length=1000)
    impact: str = Field(min_length=10, max_length=1000)
    evidence: str = Field(min_length=10, max_length=2000)
    due_at: datetime

    @field_validator('sid', 'asin', 'seller_sku', 'fact', 'impact', 'evidence', mode='before')
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator('due_at')
    @classmethod
    def local_time(cls, value):
        return value.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None) if value.tzinfo else value


class IncidentUpdate(BaseModel):
    action: Literal['acknowledge', 'progress', 'escalate', 'resolve']
    note: str = Field(min_length=10, max_length=2000)

    @field_validator('note', mode='before')
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


def create_incident(db, payload, user_id, shop, now=None):
    from auth.models import User
    now = now or datetime.now()
    if payload.due_at <= now:
        raise HTTPException(422, '最晚行动时间必须晚于当前时间')
    
    
    db.query(User.id).filter(User.id == shop['owner_id']).with_for_update().one()
    previous = db.query(ProductIncident).filter_by(
        sid=payload.sid, asin=payload.asin.upper(), seller_sku=payload.seller_sku,
        kind=payload.kind).filter(ProductIncident.status != 'resolved').first()
    if previous:
        return previous, False
    row = ProductIncident(**payload.model_dump(exclude={'asin'}), asin=payload.asin.upper(),
        owner_user_id=shop['owner_id'], created_by=user_id, shop=shop['shop'], operator=shop['operator'],
        status='open', created_at=now, response_due_at=min(payload.due_at,
            now + timedelta(hours=2 if payload.priority == 'P1' else 4)),
        events=[dict(action='created', actor=user_id, at=now.isoformat(), note=payload.fact)])
    db.add(row)
    db.flush()
    return row, True


def update_incident(row, payload, user_id, now=None):
    now = now or datetime.now()
    if row.status == 'resolved':
        raise HTTPException(409, '该事项已解决；如异常复发请新建事项')
    if payload.action == 'acknowledge' and row.acknowledged_at:
        raise HTTPException(409, '该事项已响应')
    row.acknowledged_at = row.acknowledged_at or now
    if payload.action == 'resolve':
        row.status, row.resolved_at = 'resolved', now
    elif payload.action == 'escalate':
        row.status = 'escalated'
    elif row.status != 'escalated':
        row.status = 'in_progress'
    row.events = [*(row.events or []), dict(action=payload.action, actor=user_id,
                                           at=now.isoformat(), note=payload.note)]


def serialize(row, now=None):
    now = now or datetime.now()
    data = {c.name: getattr(row, c.name) for c in ProductIncident.__table__.columns}
    data['response_overdue'] = row.acknowledged_at is None and now > row.response_due_at and row.status != 'resolved'
    data['overdue'] = row.status != 'resolved' and now > row.due_at
    return data
