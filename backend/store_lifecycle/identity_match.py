"""Read one Amazon store-directory snapshot; never match on a partial shop name."""
import re
import unicodedata
from collections import Counter, defaultdict

from sqlalchemy import func, or_, text



_MARKETS = {
    "A1F83G8C2ARO7P": "UK", "A39IBJ37TRP1C6": "AU", "A1PA6795UKMFR9": "DE",
    "A13V1IB3VIYZZH": "FR", "APJ6JRA9NG5V4": "IT", "A1RKKUPIHCS9HS": "ES",
    "A2EUQ1WTGCTBG2": "CA", "ATVPDKIKX0DER": "US", "A1805IZSGTT6HS": "NL",
    "A1C3SOZRARQ6R3": "PL", "A2NODRKZP88ZB9": "SE", "A28R8C7NBKEWEA": "IE",
    "AMEN7PMS3EDWL": "BE", "A1AM78C64UM0Y8": "MX", "A1VC38T7YXB528": "JP",
    "A33AVAJ2PDY3EV": "TR", "A21TJRUUN4KGV": "IN", "A2Q3Y263D00KWC": "BR",
    "A2VIGQ35RCS4UG": "AE", "A19VAU5U5O7RUS": "SG", "A17E79C6D8DWNP": "SA",
    "AE08WJ6YKNBMC": "ZA", "ARBP9OOSHTCHU": "EG",
}
_COUNTRIES = {
    "UK": "英国", "DE": "德国", "AU": "澳大利亚", "US": "美国", "CA": "加拿大",
    "MX": "墨西哥", "JP": "日本", "FR": "法国", "ES": "西班牙", "IT": "意大利",
    "NL": "荷兰", "PL": "波兰", "SE": "瑞典", "IE": "爱尔兰", "BE": "比利时",
    "TR": "土耳其", "IN": "印度", "BR": "巴西", "AE": "阿联酋", "SA": "沙特阿拉伯",
    "SG": "新加坡", "ZA": "南非", "EG": "埃及",
}
_SITE_NAMES = {name: code for code, name in _COUNTRIES.items()} | {"GB": "UK", "澳洲": "AU", "沙特": "SA"}
_SITE_CODES = frozenset(_MARKETS.values())

_SITE_TEXT = _SITE_NAMES | {code: code for code in _SITE_CODES}
_DISPLAY_SITES = _MARKETS | _SITE_TEXT | {name + "站": code for name, code in _SITE_TEXT.items()}
SOURCE_LIMIT = 10000


def _text(value):
    return str(value).strip() if value is not None else ""


def normalized_name(name):
    
    decomposed = unicodedata.normalize("NFKD", _text(name)).casefold()
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _site(value):
    key = _text(value).upper()
    return _SITE_NAMES.get(key, key)


def marketplace_label(region, marketplace_id=None):
    codes = {_DISPLAY_SITES.get(_text(value).upper()) for value in (region, marketplace_id)} - {None}
    return _COUNTRIES[codes.pop()] + "站" if len(codes) == 1 else "站点待核"


def marketplace_filter(region, marketplace_id, search):
    code = _DISPLAY_SITES.get(_text(search).upper())
    if not code:
        return or_(region == search, marketplace_id == search)
    matches = [value for value, site in _DISPLAY_SITES.items() if site == code]
    conflicts = [value for value, site in _DISPLAY_SITES.items() if site != code]
    fields = [func.upper(func.trim(func.coalesce(column, ""))) for column in (region, marketplace_id)]
    
    left, right = fields
    return or_(left.in_(matches) & right.not_in(conflicts), right.in_(matches) & left.not_in(conflicts))


class IdentityCatalog:
    def __init__(self, rows):
        self.by_name = defaultdict(list)
        self.sid_counts = Counter()
        self.seller_sites = Counter()
        for row in rows:
            self.by_name[normalized_name(row["name"])].append(row)
            self.sid_counts[_text(row["sid"])] += 1
            self.seller_sites[(_text(row["seller_id"]), _text(row["marketplace_id"]))] += 1

    def match(self, store, profile=None, *, currency=None):
        """Return source identity values or a user-facing reason for manual verification."""
        name = _text(store.name)
        rows = self.by_name.get(normalized_name(name), ())
        if not rows:
            return None, "业务店铺目录中没有同名店铺"
        if len(rows) != 1:
            return None, "业务店铺目录中有多个同名店铺"
        row = rows[0]
        if not name or name.casefold() != _text(row["name"]).casefold():
            return None, "门户店名与业务店名不一致"

        fields = {key: _text(row[key]) for key in ("business_row_id", "sid", "seller_id", "marketplace_id")}
        if not re.fullmatch(r"[1-9][0-9]*", fields["sid"]) or not re.fullmatch(r"[1-9][0-9]*", fields["business_row_id"]):
            return None, "业务店铺目录缺少有效的店铺编号"
        seller_id = fields["seller_id"]
        if (seller_id.upper() in {"", "-", "--", "0", "NULL", "NONE", "N/A"} or
                len(seller_id) > 100 or not fields["marketplace_id"]):
            return None, "业务店铺目录缺少有效的卖家账号或站点编号"
        if self.sid_counts[fields["sid"]] != 1 or self.seller_sites[(fields["seller_id"], fields["marketplace_id"])] != 1:
            return None, "多个业务店铺共用同一店铺编号或同站点卖家账号"

        market = _MARKETS.get(fields["marketplace_id"])
        suffix = _site(name.rsplit("-", 1)[1]) if "-" in name else ""
        
        portal_site = _site(store.region) or (suffix if suffix in _SITE_CODES else "")
        if not market or not portal_site:
            return None, "店铺缺少可核对的国家站点"
        if portal_site != market or (suffix in _SITE_CODES and suffix != market):
            return None, "门户店铺的国家站点与业务店铺不一致"
        if row["country"] and _site(row["country"]) != market:
            return None, "业务店铺的国家与亚马逊站点编号不一致"
        if profile is not None:
            for key, value in fields.items():
                existing = getattr(profile, key, None)
                if existing and str(existing) != value:
                    return None, "档案已有的店铺编号、卖家账号或站点与业务店铺不一致"
            if getattr(profile, "region", None) and _site(profile.region) != market:
                return None, "档案已有的国家站点与业务店铺不一致"
        source_currency = _text(row["currency"])
        if re.fullmatch("[A-Z]{3}", source_currency):
            current_currency = _text(currency or getattr(profile, "currency", None))
            if re.fullmatch("[A-Z]{3}", current_currency) and current_currency != source_currency:
                return None, "档案已有币种与业务店铺币种不一致"
            fields["currency"] = source_currency
        return fields, None


def load_identity_catalog(conn):
    """Fail the whole source read if truncated: an unseen row could duplicate an identity."""
    rows = conn.execute(text("""
        SELECT /*+ MAX_EXECUTION_TIME(5000) */ id AS business_row_id, sid, Shop_Name AS name,
               Amazon_Store_id AS seller_id, marketplace_id,
               Country_name_where_the_mall_is_located AS country, Currency AS currency
        FROM amz_shop_list LIMIT :limit
    """), {"limit": SOURCE_LIMIT + 1}).mappings().all()
    if len(rows) > SOURCE_LIMIT:
        raise ValueError("业务店铺目录超过单次核对上限")
    return IdentityCatalog(rows)
