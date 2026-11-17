"""Operator input for the existing SellerSprite RPA table; no collection jobs."""
import unicodedata

from fastapi import HTTPException
from sqlalchemy import text

MARKETS = {
    "ATVPDKIKX0DER": "US", "A1F83G8C2ARO7P": "UK",
    "A1PA6795UKMFR9": "DE", "A13V1IB3VIYZZH": "FR",
    "APJ6JRA9NG5V4": "IT", "A1RKKUPIHCS9HS": "ES",
    "A1VC38T7YXB528": "JP", "A2EUQ1WTGCTBG2": "CA",
    "A39IBJ37TRP1C6": "AU",
}


def normalize_keywords(words):
    if not isinstance(words, list) or not 1 <= len(words) <= 20:
        raise HTTPException(422, "每次请填写 1–20 个关键词，一行一个")
    result, seen = [], set()
    for word in words:
        if not isinstance(word, str) or any(unicodedata.category(c).startswith("C") for c in word):
            raise HTTPException(422, "关键词不能包含控制字符")
        word = " ".join(word.split())
        if not word or len(word) > 120:
            raise HTTPException(422, "每个关键词须为 1–120 个字符")
        if word.casefold() not in seen:
            seen.add(word.casefold())
            result.append(word)
    return result


def save_keywords(conn, sid, words):
    """Caller must check store/menu ACL and own the transaction before calling."""
    rows = conn.execute(text(
        "SELECT marketplace_id FROM amz_shop_list WHERE sid=:sid LIMIT 2"
    ), {"sid": sid}).mappings().all()
    if len(rows) != 1:
        raise HTTPException(409, "当前店铺站点无法唯一确认")
    market = MARKETS.get(str(rows[0]["marketplace_id"] or "").strip())
    if not market:
        raise HTTPException(422, "当前店铺站点暂不支持，请联系管理员")
    saved = []
    for word in words:
        
        conn.execute(text("""
            INSERT INTO rpa_sellersprite_market_keyword (keyword, marketplace)
            VALUES (:keyword, :marketplace)
            ON DUPLICATE KEY UPDATE id=id
        """), {"keyword": word, "marketplace": market})
        row = conn.execute(text("""
            SELECT keyword, marketplace FROM rpa_sellersprite_market_keyword
            WHERE keyword=:keyword AND marketplace=:marketplace
        """), {"keyword": word, "marketplace": market}).mappings().one()
        saved.append(dict(row))
    return {"marketplace": market, "keywords": saved}
