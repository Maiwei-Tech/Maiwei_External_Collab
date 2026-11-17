"""Eligible stores: Portal scope intersected with current Amazon authorization.

Only non-secret metadata is read. An unavailable directory never falls back to
all Portal stores. Separate queries avoid cross-table MySQL collation joins.
"""
from collections import defaultdict
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from .errors import TaskError
from .periods import MARKETS, ReturnsJobRequest


def authorized_shop_names(candidates):
    names = sorted(set(candidates))
    if not names:
        return []
    from listing.db import get_db_engine
    try:
        with get_db_engine().connect() as conn:
            auths = conn.execute(text("""
                SELECT name, marketplace_id,
                       CASE WHEN TRIM(COALESCE(refresh_token, '')) <> ''
                                  AND TRIM(COALESCE(seller_id, '')) <> ''
                            THEN 1 ELSE 0 END AS usable
                FROM sp_shop_auth
                WHERE is_active = 1 AND name IN :shops
            """).bindparams(bindparam("shops", expanding=True)), {"shops": names}).mappings().all()
            shops = conn.execute(text("""
                SELECT Shop_Name AS name, marketplace_id, Store_status FROM amz_shop_list
                WHERE TRIM(Shop_Name) IN :shops
            """).bindparams(bindparam("shops", expanding=True)), {"shops": names}).mappings().all()
    except SQLAlchemyError:
        raise TaskError("authorization_unavailable", "暂时无法核对 Amazon 授权店铺，请稍后重试") from None
    by_auth, by_shop = defaultdict(list), defaultdict(list)
    for row in auths:
        by_auth[str(row["name"] or "").strip().upper()].append(row)
    for row in shops:
        by_shop[str(row["name"] or "").strip().upper()].append(row)
    eligible = []
    for name in names:
        auth, shop = by_auth[name], by_shop[name]
        expected = MARKETS[name.rsplit("-", 1)[1]][0]
        if (len(auth) == len(shop) == 1 and auth[0]["usable"] == 1
                and str(shop[0]["Store_status"] or "").strip() == "正常"
                and auth[0]["marketplace_id"] == expected
                and str(shop[0]["marketplace_id"] or "").strip() == expected):
            eligible.append(name)
    return eligible


def active_authorized_shops(db, names=None):
    from stores.models import Store
    query = db.query(Store.name).filter(Store.status == "active")
    if names is not None:
        if not names:
            return []
        query = query.filter(Store.name.in_(names))
    candidates = []
    for (name,) in query.all():
        try:
            candidates.append(ReturnsJobRequest(shop=name).shop)
        except ValueError:
            continue
    return authorized_shop_names(candidates)
