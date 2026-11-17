"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import hashlib
import logging
import threading
from dataclasses import replace
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

log = logging.getLogger(__name__)

ROWS_TABLE = "fba_source_address_cache"
META_TABLE = "fba_source_address_refresh"



TTL_HOURS = 24

_tables_ready = False
_ready_lock = threading.Lock()

_DDL_ROWS = f"""
CREATE TABLE IF NOT EXISTS {ROWS_TABLE} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  seller_id VARCHAR(64) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  -- ★ 完整 64 位十六进制,且 **utf8mb4_bin** —— 见模块 docstring 的坑 1、2
  address_key CHAR(64) COLLATE utf8mb4_bin NOT NULL,
  -- ★ BIGINT 不是 INT —— 48% 的 id 超过 signed INT 上限
  address_id BIGINT NOT NULL,
  alias_name VARCHAR(255) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  sender_name VARCHAR(255) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  country_code VARCHAR(8) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  province VARCHAR(100) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  city VARCHAR(100) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  region VARCHAR(100) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  street_detail1 VARCHAR(500) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  street_detail2 VARCHAR(500) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  zip_code VARCHAR(32) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  phone VARCHAR(64) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  -- ★ 顺序必须显式存:is_default = 列表第一条,而那个顺序只来自
  --   sortBy=LAST_UPDATED_TIME&sortOrder=DESC,从别的字段重建不出来
  rank_no INT NOT NULL,
  first_seen_at DATETIME(6) NOT NULL,
  last_seen_at DATETIME(6) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_fba_addr_cache (seller_id, address_key),
  KEY ix_fba_addr_cache_seller (seller_id, rank_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""

_DDL_META = f"""
CREATE TABLE IF NOT EXISTS {META_TABLE} (
  seller_id VARCHAR(64) COLLATE utf8mb4_0900_ai_ci NOT NULL,
  refreshed_at DATETIME(6) NOT NULL,
  expires_at DATETIME(6) NOT NULL,
  address_count INT NOT NULL,
  PRIMARY KEY (seller_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""


def ensure_tables(engine: Engine) -> None:
    """懒建表 —— 照门户既有缓存表的做法(schema_cache.ensure_tables)。

    这两张是**私有可重建缓存表**,不进 deployment_migrations:删了重建就是,
    没有任何业务数据只存在于这里。
    """
    global _tables_ready
    if _tables_ready:
        return
    with _ready_lock:
        if _tables_ready:
            return
        with engine.begin() as conn:
            conn.execute(text(_DDL_ROWS))
            conn.execute(text(_DDL_META))
        _tables_ready = True


def address_key(address: Any) -> str:
    """重算 `addresses._parse_amazon_address()` 用的那个 key,并哈希成 64 位十六进制。

    ★ 字段顺序、casefold、`\\x1f` 分隔符必须和那边**逐字一致** —— 它是
      `_stable_id()` 的输入,对不上就等于换了一套 id。
    """
    raw = "\x1f".join(
        v.casefold()
        for v in (
            address.sender_name,
            address.street_detail1,
            address.street_detail2,
            address.city,
            address.province,
            address.zip_code,
            address.country_code,
            address.phone,
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


_COLUMNS = """
    address_id, alias_name, sender_name, country_code, province, city, region,
    street_detail1, street_detail2, zip_code, phone, rank_no, address_key
"""


def load(engine: Engine, seller_id: str) -> Optional[Tuple[List[Any], datetime, bool]]:
    """读缓存。返回 `(地址列表, 刷新时间, 是否已过期)`;从来没缓存过则返回 None。

    ★ **过期也返回**,由调用方决定要不要用 —— Amazon 挂了的时候,一份 25 小时前的
      地址远比「一个都选不到」有用(门户既有做法就是 `stale-cache`,
      见 schema_cache.py:866-889 的教训)。
    """
    from .addresses import SOURCE_AMAZON, FbaAddress

    ensure_tables(engine)
    with engine.connect() as conn:
        meta = (
            conn.execute(
                text(
                    f"SELECT refreshed_at, expires_at, NOW(6) AS now_at"
                    f" FROM {META_TABLE} WHERE seller_id = :sid"
                ),
                {"sid": seller_id},
            )
            .mappings()
            .first()
        )
        if meta is None:
            return None
        rows = (
            conn.execute(
                text(
                    f"SELECT {_COLUMNS} FROM {ROWS_TABLE}"
                    " WHERE seller_id = :sid ORDER BY rank_no, id"
                ),
                {"sid": seller_id},
            )
            .mappings()
            .all()
        )

    addresses: List[Any] = []
    for index, r in enumerate(rows):
        address = FbaAddress(
            id=int(r["address_id"]),
            source=SOURCE_AMAZON,
            alias_name=r["alias_name"],
            sender_name=r["sender_name"],
            country_code=r["country_code"],
            province=r["province"],
            city=r["city"],
            region=r["region"],
            street_detail1=r["street_detail1"],
            street_detail2=r["street_detail2"],
            zip_code=r["zip_code"],
            phone=r["phone"],
            is_default=(index == 0),
        )
        
        
        
        
        if address_key(address) != r["address_key"]:
            log.warning(
                "FBA 地址缓存自洽校验失败,已跳过该条:seller=%s id=%s",
                seller_id, r["address_id"],
            )
            continue
        addresses.append(address)

    
    addresses = [
        replace(a, is_default=(i == 0)) for i, a in enumerate(addresses)
    ]
    expired = meta["expires_at"] <= meta["now_at"]
    return addresses, meta["refreshed_at"], expired


def store(engine: Engine, seller_id: str, addresses: Sequence[Any]) -> None:
    """把这次拉到的地址并进缓存。

    ★ **累积不覆盖**:只 upsert,从不 DELETE。抓取窗口只有 150 条,滑过去的老地址
      在 Amazon 那边就查不到了,删掉等于永久丢失。
    ★ **空结果不写**:一次失败/无权限的拉取返回 0 条,写进去就等于把这家店锁死一天。
    """
    if not addresses:
        log.info("FBA 地址缓存:seller=%s 这次没拉到地址,不写缓存", seller_id)
        return

    ensure_tables(engine)
    payload = []
    for rank, a in enumerate(addresses):
        payload.append(
            {
                "sid": seller_id,
                "key": address_key(a),
                "aid": int(a.id),
                "alias": a.alias_name,
                "sender": a.sender_name,
                "country": a.country_code,
                "province": a.province,
                "city": a.city,
                "region": a.region,
                "s1": a.street_detail1,
                "s2": a.street_detail2,
                "zip": a.zip_code,
                "phone": a.phone,
                "rank": rank,
            }
        )

    with engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {ROWS_TABLE}"
                " (seller_id, address_key, address_id, alias_name, sender_name,"
                "  country_code, province, city, region, street_detail1,"
                "  street_detail2, zip_code, phone, rank_no,"
                "  first_seen_at, last_seen_at)"
                " VALUES (:sid, :key, :aid, :alias, :sender, :country, :province,"
                "  :city, :region, :s1, :s2, :zip, :phone, :rank, NOW(6), NOW(6))"
                " ON DUPLICATE KEY UPDATE"
                
                "  rank_no = VALUES(rank_no),"
                "  alias_name = VALUES(alias_name),"
                "  last_seen_at = NOW(6)"
            ),
            payload,
        )
        conn.execute(
            text(
                f"INSERT INTO {META_TABLE}"
                " (seller_id, refreshed_at, expires_at, address_count)"
                f" VALUES (:sid, NOW(6), NOW(6) + INTERVAL {TTL_HOURS} HOUR, :n)"
                " ON DUPLICATE KEY UPDATE"
                "  refreshed_at = NOW(6),"
                f"  expires_at = NOW(6) + INTERVAL {TTL_HOURS} HOUR,"
                "  address_count = VALUES(address_count)"
            ),
            {"sid": seller_id, "n": len(addresses)},
        )


def stats(engine: Engine) -> List[Dict[str, Any]]:
    """给排查用:每个账号缓存了几条、什么时候刷的、过期没。"""
    ensure_tables(engine)
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f"SELECT m.seller_id, m.address_count, m.refreshed_at,"
                    f" m.expires_at, (m.expires_at <= NOW(6)) AS expired,"
                    f" COUNT(r.id) AS rows_kept"
                    f" FROM {META_TABLE} m"
                    f" LEFT JOIN {ROWS_TABLE} r ON r.seller_id = m.seller_id"
                    " GROUP BY m.seller_id, m.address_count, m.refreshed_at, m.expires_at"
                    " ORDER BY m.refreshed_at DESC"
                )
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in rows]
