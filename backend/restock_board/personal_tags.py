"""Owner-private tags on exact store offers, stored in the Portal database."""
from sqlalchemy import Column, Integer, String, ForeignKey
from fastapi import HTTPException
from database import Base


class PersonalProductTag(Base):
    __tablename__ = "ops_personal_product_tags"
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    sid = Column(String(32), primary_key=True)
    asin = Column(String(16), primary_key=True)
    seller_sku = Column(String(128), primary_key=True)
    tag_name = Column(String(32), primary_key=True)


def offer_key(sid, asin, seller_sku):
    return (str(sid or "").strip(), str(asin or "").strip().upper(),
            str(seller_sku or "").strip().casefold())


def normalize_tags(values):
    if not isinstance(values, list) or len(values) > 10:
        raise HTTPException(422, "每个商品最多 10 个标签")
    result = []
    for value in values:
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 32:
            raise HTTPException(422, "标签须为 1–32 个字符")
        name = value.strip()
        if any(ord(c) < 32 for c in name):
            raise HTTPException(422, "标签不能包含控制字符")
        if name not in result:
            result.append(name)
    return result


def own_tags_query(db, user_id):
    return db.query(PersonalProductTag).filter(PersonalProductTag.owner_user_id == user_id)


def tagged_offer_keys(db, user_id, name):
    return {offer_key(row.sid, row.asin, row.seller_sku)
            for row in own_tags_query(db, user_id).filter(PersonalProductTag.tag_name == name)}


def offer_tags_query(db, user_id, key):
    return own_tags_query(db, user_id).filter(
        PersonalProductTag.sid == key[0], PersonalProductTag.asin == key[1],
        PersonalProductTag.seller_sku == key[2])


def replace_offer_tags(db, user_id, key, names):
    names = normalize_tags(names)
    
    from auth.models import User
    db.query(User.id).filter(User.id == user_id).with_for_update().one()
    offer_tags_query(db, user_id, key).delete(synchronize_session=False)
    db.add_all([PersonalProductTag(owner_user_id=user_id, sid=key[0], asin=key[1],
                                  seller_sku=key[2], tag_name=name) for name in names])
    db.commit()
    return names
