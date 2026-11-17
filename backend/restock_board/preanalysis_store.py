"""Durable, exact-offer preanalysis; no DDL or background work on import."""
from datetime import datetime, timedelta
from copy import deepcopy

from sqlalchemy import Column, String, Date, DateTime, JSON
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

import database
from database import Base


class Preanalysis(Base):
    __tablename__ = "ops_product_preanalysis"
    sid = Column(String(32), primary_key=True)
    asin = Column(String(16), primary_key=True)
    seller_sku = Column(String(128), primary_key=True)
    attempted_on = Column(Date)
    status = Column(String(24), nullable=False, default="idle")
    updated_at = Column(DateTime, nullable=False)
    reviews_at = Column(DateTime)
    reviews = Column(JSON)
    result = Column(JSON)


def read_reviews(sid, asin, seller_sku, *, include_expired=False):
    try:
        with Session(database.engine) as db:
            row = db.get(Preanalysis, (sid, asin, seller_sku))
            if row and row.reviews_at and (include_expired or
                    timedelta(0) <= datetime.now() - row.reviews_at < timedelta(days=7)):
                return deepcopy(row.reviews)
    except SQLAlchemyError:
        
        return None
    return None


def reuse_translations(reviews, previous):
    old = {(r.get("id"), r.get("title"), r.get("body")): r.get("translationCn")
           for r in (previous or {}).get("publicReviews", {}).get("reviews", [])}
    for row in reviews:
        saved = old.get((row.get("id"), row.get("title"), row.get("body")))
        if saved and saved.get("status") == "translated":
            row["translationCn"] = deepcopy(saved)
    return [r for r in reviews if (r.get("translationCn") or {}).get("status") != "translated"]


def claim(db, key, today):
    row = db.get(Preanalysis, key, with_for_update=True)
    if row is None:
        row = Preanalysis(sid=key[0], asin=key[1], seller_sku=key[2],
                          updated_at=datetime.now())
        db.add(row)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            row = db.get(Preanalysis, key, with_for_update=True)
    
    if row.attempted_on == today:
        db.rollback()
        return False
    row.attempted_on, row.status, row.updated_at = today, "running", datetime.now()
    db.commit()
    return True


def save_reviews(sid, asin, seller_sku, payload, *, fetched=True):
    with Session(database.engine) as db:
        row = db.get(Preanalysis, (sid, asin, seller_sku), with_for_update=True)
        if row is None:
            row = Preanalysis(sid=sid, asin=asin, seller_sku=seller_sku,
                              updated_at=datetime.now())
            db.add(row)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                row = db.get(Preanalysis, (sid, asin, seller_sku), with_for_update=True)
        row.reviews = deepcopy(payload)
        if fetched:
            row.reviews_at = datetime.now()
        db.commit()


def finish(db, key, today, result):
    row = db.get(Preanalysis, key, with_for_update=True)
    if row and row.attempted_on == today and row.status == "running":
        row.status, row.result, row.updated_at = result["status"], result, datetime.now()
        db.commit()
