"""Private shipping grouping names; source product names are never changed."""
from collections import defaultdict
from hashlib import sha256
import re
import unicodedata

from sqlalchemy import Column, DateTime, Index, Integer, JSON, String, Text, UniqueConstraint, func, inspect
from sqlalchemy.exc import SQLAlchemyError

from database import Base
from .service import _COLOR_RUN, _PACK_PREFIX
from .tracking_store import _now


WARNING = "合并品名记忆暂不可用，本次仍可制作计划；本次修改未保证记住，请保留制作记录。"


class ShippingNameRule(Base):
    __tablename__ = "shipping_product_name_rules"
    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, nullable=False)
    operator = Column(String(120), nullable=False)
    sku = Column(String(120), nullable=False)
    product_name = Column(Text, nullable=False)
    family_key = Column(String(64), nullable=False)
    product_group = Column(String(120), nullable=False)
    audit = Column(JSON, nullable=False)
    updated_at = Column(DateTime, nullable=False)
    __table_args__ = (
        UniqueConstraint("owner_id", "operator", "sku", name="uq_shipping_name_owner_operator_sku"),
        Index("ix_shipping_name_family", "owner_id", "operator", "family_key"),
    )


def normalized(value):
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def family_key(value):
    
    value = _COLOR_RUN.sub("", _PACK_PREFIX.sub("", normalized(value)))
    value = re.sub(r"[()（）]\s*[()（）]", "", value)
    value = re.sub(r"\s+", "", value).strip(" +＋/、,，-—").casefold()
    return sha256(value.encode()).hexdigest() if value else ""


def ready(db):
    return db is not None and inspect(db.get_bind()).has_table(ShippingNameRule.__tablename__)


def attach(db, user, items):
    for item in items:
        item["product_group_previous"] = item["product_group"]
    try:
        if not ready(db):
            raise MemoryUnavailable()
        by_operator = defaultdict(list)
        for item in items:
            by_operator[item["operator"]].append(item)
        for operator, rows in by_operator.items():
            scope = db.query(ShippingNameRule).filter_by(owner_id=user.id, operator=operator)
            exact = {rule.sku: rule for rule in scope.filter(
                ShippingNameRule.sku.in_({row["sku"].strip().upper() for row in rows})).all()}
            families = {row[0]: row[1] for row in scope.with_entities(
                ShippingNameRule.family_key, func.min(ShippingNameRule.product_group),
                func.max(ShippingNameRule.product_group)).filter(ShippingNameRule.family_key.in_(
                    {family_key(row["product_name"]) for row in rows} - {""})).group_by(
                    ShippingNameRule.family_key).all() if row[1] == row[2]}
            for row in rows:
                rule = exact.get(row["sku"].strip().upper())
                if rule:
                    row["product_group_history"] = rule.audit[-5:]
                if rule and not row.get("product_group_source") and normalized(rule.product_name) == normalized(row["product_name"]):
                    row["product_group"] = rule.product_group
                    row["product_group_previous"] = rule.product_group
                    row["product_group_remembered"] = True
                else:
                    suggestion = families.get(family_key(row["product_name"]))
                    if suggestion and suggestion != row["product_group"]:
                        row["product_group_suggestion"] = suggestion
    except (SQLAlchemyError, MemoryUnavailable):
        if db is not None:
            db.rollback()
        for row in items:
            row["product_group_memory_warning"] = WARNING
    return items


class MemoryUnavailable(Exception):
    pass


def remember(db, user, items, selections):
    indexed = {item["key"]: item for item in items if item.get("key") and item.get("operator") and "product_group_previous" in item}
    changes = {}
    for selection in selections:
        row = indexed.get(selection.key)
        if row is None:
            continue  
        group = selection.product_group.strip()
        before = row.get("product_group_previous", row["product_group"])
        if group == before:
            continue
        key = (row["operator"], row["sku"].strip().upper())
        if key in changes and changes[key][1] != group:
            return "同一SKU本批有不同合并品名，已保留计划明细，本次未更新品名记忆。"
        changes[key] = (row, group, before)
    if not changes:
        return ""
    try:
        if not ready(db):
            return WARNING
        now = _now()
        for (operator, sku), (row, group, before) in changes.items():
            rule = db.query(ShippingNameRule).filter_by(owner_id=user.id, operator=operator, sku=sku).with_for_update().first()
            if rule and rule.product_group == group and normalized(rule.product_name) == normalized(row["product_name"]):
                continue  
            event = dict(before=before, after=group, product_name=row["product_name"],
                         actor_id=user.id, actor_name=getattr(user, "full_name", None) or getattr(user, "username", str(user.id)),
                         at=now.isoformat())
            if rule is None:
                rule = ShippingNameRule(owner_id=user.id, operator=operator, sku=sku, audit=[])
                db.add(rule)
            rule.product_name, rule.family_key, rule.product_group = row["product_name"], family_key(row["product_name"]), group
            rule.audit = [*(rule.audit or []), event]
            rule.updated_at = now
        db.commit()
        return ""
    except SQLAlchemyError:
        db.rollback()
        return WARNING
