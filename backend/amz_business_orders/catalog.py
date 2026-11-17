"""Read current authorization metadata without cross-collation joins."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from sqlalchemy import text
from listing.services.sp_api_client import MARKETPLACE_REGION


@dataclass(frozen=True)
class Shop:
    auth_id: int
    name: str
    seller_id: str
    marketplace_id: str
    sid: str | None
    region: str

    @property
    def key(self):
        return self.seller_id, self.marketplace_id


def resolve_shops(auths, directory):
    by_name, by_auth = defaultdict(list), defaultdict(list)
    for row in directory:
        by_name[str(row["name"] or "").strip().upper()].append(row)
    for row in auths:
        by_auth[str(row["name"] or "").strip().upper()].append(row)
    shops, rejected = [], []
    for name, records in by_auth.items():
        directory_rows = by_name[name]
        reason = None
        if len(records) != 1 or len(directory_rows) != 1:
            reason = "ambiguous_directory"
        else:
            auth, shop = records[0], directory_rows[0]
            market = str(auth["marketplace_id"] or "").strip()
            seller = str(auth["seller_id"] or "").strip()
            if not auth["usable"] or not seller:
                reason = "missing_authorization"
            elif str(shop["Store_status"] or "").strip() != "正常":
                reason = "shop_inactive"
            elif market != str(shop["marketplace_id"] or "").strip():
                reason = "marketplace_mismatch"
            elif market not in MARKETPLACE_REGION:
                reason = "unknown_marketplace"
            else:
                shops.append(Shop(int(auth["id"]), name, seller, market,
                                  str(shop["sid"]) if shop["sid"] is not None else None,
                                  MARKETPLACE_REGION[market]))
        if reason:
            rejected.append({"shop": name, "reason": reason})
    counts = Counter(shop.key for shop in shops)
    for shop in shops:
        if counts[shop.key] > 1:
            rejected.append({"shop": shop.name, "reason": "ambiguous_seller_marketplace"})
    return [shop for shop in shops if counts[shop.key] == 1], rejected


def load_catalog(conn):
    auths = conn.execute(text("""
        SELECT id, name, seller_id, marketplace_id,
               CASE WHEN TRIM(COALESCE(refresh_token, '')) <> '' THEN 1 ELSE 0 END AS usable
        FROM sp_shop_auth WHERE is_active=1
    """)).mappings().all()
    directory = conn.execute(text("""
        SELECT Shop_Name AS name, sid, marketplace_id, Store_status FROM amz_shop_list
    """)).mappings().all()
    return resolve_shops(auths, directory)


def refresh_token(conn, shop):
    rows = conn.execute(text("""
        SELECT refresh_token FROM sp_shop_auth
        WHERE id=:id AND seller_id=:seller AND marketplace_id=:market AND is_active=1
    """), {"id": shop.auth_id, "seller": shop.seller_id, "market": shop.marketplace_id}).scalars().all()
    if len(rows) != 1 or not str(rows[0] or "").strip():
        raise ValueError("authorization_unavailable")
    return rows[0]
