"""Amazon PT schema 三级缓存 + probe 反推必填。

1:1 翻译自原 Node 项目 src/schema-cache.js (464 行;git history commit `06e35e6` 之前)。

三张缓存表(mwkj 库,listing 自建,可重建):
- `amazon_pt_list`        — 24h / marketplace,PT 列表
- `amazon_pt_schema`      — 24h / (PT × MP × locale),完整 schema doc + propertyGroups
- `amazon_pt_required`    — 7d  / (PT × MP),从 VALIDATION_PREVIEW issues 反推的必填集

运行时只读检查结构；建表/补列由 listing.services.bulk_build.queue_migration
显式执行，Web 与 Scheduler 均不执行 DDL。

并发控制:`with_lock` — 同一 key 并发请求只跑一次,后到的等结果。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from listing.services.sp_api_client import (
    SpApiError,
    region_for_marketplace,
    search_product_type_definitions,
    get_product_type_definition,
    put_listings_item,
)


_logger = logging.getLogger(__name__)




PT_LIST_TTL_S = 24 * 60 * 60          
SCHEMA_TTL_S = 24 * 60 * 60           
REQUIRED_TTL_S = 7 * 24 * 60 * 60     


def _schema_ttl_s() -> int:
    """See the collaboration README for environment and data scope."""
    try:
        from config import config as _cfg
        h = float(((_cfg.get("listing") or {}).get("schema_cache") or {}).get("ttl_hours") or 0)
    except Exception:
        h = 0
    return int(h * 3600) if h > 0 else 4 * 60 * 60




LANGUAGE_TAG_FOR_MARKETPLACE = {
    "A1F83G8C2ARO7P": "en_GB",
    "A28R8C7NBKEWEA": "en_IE",
    "A1PA6795UKMFR9": "de_DE",
    "ATVPDKIKX0DER": "en_US",
    "A13V1IB3VIYZZH": "fr_FR",
    "APJ6JRA9NG5V4": "it_IT",
    "A1RKKUPIHCS9HS": "es_ES",
    "A1805IZSGTT6HS": "nl_NL",
    "A2NODRKZP88ZB9": "sv_SE",
    "A1C3SOZRARQ6R3": "pl_PL",
    "A1AM78C64UM0Y8": "es_MX",
    "A2EUQ1WTGCTBG2": "en_CA",
    "A39IBJ37TRP1C6": "en_AU",
    "AMEN7PMS3EDWLA": "nl_BE",
}


def language_tag_for_marketplace(marketplace_id: str) -> str:
    return LANGUAGE_TAG_FOR_MARKETPLACE.get(marketplace_id, "en_US")




_tables_ensured = False
_tables_ensure_lock = threading.Lock()

_DDL_PT_LIST = """
CREATE TABLE IF NOT EXISTS amazon_pt_list (
  marketplace_id VARCHAR(32) NOT NULL PRIMARY KEY,
  product_types_json LONGTEXT NOT NULL,
  fetched_at DATETIME NOT NULL,
  expires_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_DDL_PT_SCHEMA = """
CREATE TABLE IF NOT EXISTS amazon_pt_schema (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  product_type VARCHAR(64) NOT NULL,
  marketplace_id VARCHAR(32) NOT NULL,
  locale VARCHAR(16) NOT NULL DEFAULT 'en_US',
  product_type_version VARCHAR(64),
  display_name VARCHAR(255),
  schema_url TEXT,
  schema_checksum VARCHAR(64),
  meta_schema_url TEXT,
  meta_schema_checksum VARCHAR(64),
  schema_json LONGTEXT,
  meta_schema_json LONGTEXT,
  property_groups_json LONGTEXT,
  payload_checksum VARCHAR(64),
  fetched_at DATETIME NOT NULL,
  expires_at DATETIME NOT NULL,
  UNIQUE KEY uk_pt_mp (product_type, marketplace_id, locale)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_DDL_PT_REQUIRED = """
CREATE TABLE IF NOT EXISTS amazon_pt_required (
  product_type VARCHAR(64) NOT NULL,
  marketplace_id VARCHAR(32) NOT NULL,
  required_json LONGTEXT NOT NULL,
  learned_json LONGTEXT NULL,
  issues_count INT,
  probe_seller_id VARCHAR(64),
  fetched_at DATETIME NOT NULL,
  expires_at DATETIME NOT NULL,
  PRIMARY KEY (product_type, marketplace_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""




_DDL_ISSUE_LOG = """
CREATE TABLE IF NOT EXISTS amazon_validation_issue_log (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  product_type VARCHAR(64) NOT NULL,
  marketplace_id VARCHAR(32) NOT NULL,
  sku VARCHAR(128),
  code VARCHAR(32),
  severity VARCHAR(16),
  attribute_name VARCHAR(160),
  invalid_value VARCHAR(255),
  message VARCHAR(512),
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  KEY idx_avil_pt_mp (product_type, marketplace_id),
  KEY idx_avil_code (code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""


def ensure_tables(engine: Engine) -> None:
    """Check the deployed schema without creating or changing anything."""
    global _tables_ensured
    if _tables_ensured:
        return
    with _tables_ensure_lock:
        if _tables_ensured:
            return
        try:
            with engine.connect() as conn:
                for table, columns in (("amazon_pt_list", "1"),
                                       ("amazon_pt_schema", "seller_id"),
                                       ("amazon_pt_required", "learned_json"),
                                       ("amazon_validation_issue_log", "1")):
                    conn.execute(text(f"SELECT {columns} FROM {table} LIMIT 0"))
        except SQLAlchemyError as exc:
            raise RuntimeError("Listing schema unavailable; operations must verify and run "
                               "the explicit business-DB migration 20260908_01") from exc
        _tables_ensured = True





_locks: Dict[str, threading.Lock] = {}
_locks_outer = threading.Lock()


def _get_lock(key: str) -> threading.Lock:
    with _locks_outer:
        lk = _locks.get(key)
        if lk is None:
            lk = threading.Lock()
            _locks[key] = lk
        return lk




def _sha256(value: Any) -> str:
    s = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _utcnow() -> datetime:
    return datetime.utcnow()


def get_auth_for_marketplace(engine: Engine, marketplace_id: str) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    auths = get_auths_for_marketplace(engine, marketplace_id, limit=1)
    if not auths:
        raise SpApiError(
            f"No active sp_shop_auth row for marketplace {marketplace_id}",
            status_code=412,
        )
    return auths[0]


def get_auths_for_marketplace(
    engine: Engine, marketplace_id: str, *, limit: int = 5
) -> List[Dict[str, Any]]:
    """同 get_auth_for_marketplace,但返回前 N 个候选(给坏授权容错迭代用)。"""
    region = region_for_marketplace(marketplace_id)
    sql = """
        SELECT id, name, seller_id, refresh_token, marketplace_id, region
        FROM sp_shop_auth
        WHERE is_active = 1 AND (marketplace_id = :mp OR region = :region)
        ORDER BY (marketplace_id = :mp) DESC, id DESC
        LIMIT :lim
    """
    with engine.connect() as conn:
        rows = conn.execute(
            text(sql), {"mp": marketplace_id, "region": region, "lim": int(limit)}
        ).mappings().all()
    return [dict(r) for r in rows]


def call_with_marketplace_auth(engine: Engine, marketplace_id: str, caller):
    """See the collaboration README for environment and data scope."""
    last_exc: Optional[Exception] = None
    for auth in get_auths_for_marketplace(engine, marketplace_id):
        try:
            return caller(auth)
        except SpApiError as exc:
            denied = (exc.status_code or 0) in (401, 403)
            region_mismatch = "not valid for region" in str(exc)
            if denied and not region_mismatch:
                print(f"[schema-cache] auth {auth.get('name')} denied ({exc.status_code}), trying next")
                last_exc = exc
                continue
            raise
    if last_exc:
        raise last_exc
    raise SpApiError(
        f"No active sp_shop_auth row for marketplace {marketplace_id}",
        status_code=412,
    )




def get_product_type_list(
    engine: Engine,
    marketplace_id: str,
    *,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """PT 列表 — 24h 缓存,miss 调 SP-API。返回 `{marketplaceId, productTypes, fetchedAt, expiresAt, source}`"""
    ensure_tables(engine)
    lock_key = f"pt_list:{marketplace_id}"
    with _get_lock(lock_key):
        
        if not force_refresh:
            with engine.connect() as conn:
                row = conn.execute(
                    text(
                        "SELECT product_types_json, fetched_at, expires_at "
                        "FROM amazon_pt_list WHERE marketplace_id = :mp LIMIT 1"
                    ),
                    {"mp": marketplace_id},
                ).mappings().first()
            if row and row["expires_at"] and row["expires_at"].timestamp() > time.time():
                return {
                    "marketplaceId": marketplace_id,
                    "productTypes": json.loads(row["product_types_json"]),
                    "fetchedAt": row["fetched_at"].isoformat() if row["fetched_at"] else None,
                    "expiresAt": row["expires_at"].isoformat() if row["expires_at"] else None,
                    "source": "cache",
                }

        
        result = call_with_marketplace_auth(
            engine, marketplace_id,
            lambda auth: search_product_type_definitions(
                refresh_token=auth["refresh_token"],
                marketplace_id=marketplace_id,
                region=auth.get("region"),
            ),
        )
        raw_list = result.get("productTypes") or []
        normalized = [
            {
                "name": pt.get("name"),
                "displayName": pt.get("displayName") or pt.get("name"),
                "marketplaceIds": pt.get("marketplaceIds") or [marketplace_id],
            }
            for pt in raw_list
        ]
        now = _utcnow()
        expires_at = now + timedelta(seconds=PT_LIST_TTL_S)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO amazon_pt_list (marketplace_id, product_types_json, fetched_at, expires_at) "
                    "VALUES (:mp, :j, :now, :exp) "
                    "ON DUPLICATE KEY UPDATE product_types_json=VALUES(product_types_json), "
                    "fetched_at=VALUES(fetched_at), expires_at=VALUES(expires_at)"
                ),
                {"mp": marketplace_id, "j": json.dumps(normalized, ensure_ascii=False), "now": now, "exp": expires_at},
            )
        return {
            "marketplaceId": marketplace_id,
            "productTypes": normalized,
            "fetchedAt": now.isoformat(),
            "expiresAt": expires_at.isoformat(),
            "source": "live",
        }




PREFERRED_GROUP_ORDER = [
    "product_identity",
    "product_details",
    "compliance",
    "safety_and_compliance",
    "offer",
    "fulfillment",
    "shipping",
    "images",
    "variations",
    "discoverability",
    "_other",
]


def _extract_property_groups(
    definition: Dict[str, Any],
    schema_doc: Optional[Dict[str, Any]],
    _meta_schema_doc: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """从 definition.propertyGroups + schemaDoc.properties 提取分组,按 PREFERRED_GROUP_ORDER 排序。"""
    groups: List[Dict[str, Any]] = []
    placed: set[str] = set()

    pg = definition.get("propertyGroups") if isinstance(definition, dict) else None
    if isinstance(pg, dict):
        for group_key, group_data in pg.items():
            fields = list(group_data.get("propertyNames") or [])
            groups.append({
                "name": group_key,
                "displayName": group_data.get("title") or group_key,
                "description": group_data.get("description") or "",
                "fields": fields,
            })
            placed.update(fields)

    if schema_doc and isinstance(schema_doc.get("properties"), dict):
        unplaced = [f for f in schema_doc["properties"].keys() if f not in placed]
        if unplaced:
            groups.append({
                "name": "_other",
                "displayName": "全部" if not groups else "其它",
                "fields": unplaced,
            })

    def position_of(name: str) -> int:
        try:
            return PREFERRED_GROUP_ORDER.index(name)
        except ValueError:
            return 500 + len(name)

    groups.sort(key=lambda g: position_of(g["name"]))
    return groups


def _fetch_resource_link(link: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """schema 文档是预签名 S3 URL,直接 GET 拿 JSON,不带 SP-API 凭证。"""
    if not link or not link.get("resource"):
        return None
    method = link.get("verb") or "GET"
    last_exc: Optional[BaseException] = None
    for attempt in range(3):
        try:
            res = requests.request(
                method,
                link["resource"],
                headers={
                    "Accept": "application/json",
                    "User-Agent": "mwkj-listing-schema-cache/1.0",
                },
                timeout=(10, 60),
            )
            if not res.ok:
                raise SpApiError(
                    f"Schema resource fetch failed: HTTP {res.status_code}",
                    status_code=res.status_code,
                )
            return res.json()
        except SpApiError:
            raise
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(0.6 * (attempt + 1))
                continue
        except ValueError as exc:
            raise SpApiError("Schema resource returned invalid JSON", status_code=502) from exc
    error_type = type(last_exc).__name__ if last_exc else "UnknownError"
    raise SpApiError(
        f"Schema resource fetch failed after retries: {error_type}",
        status_code=502,
    )


def _read_cached_schema(
    engine: Engine, product_type: str, marketplace_id: str, locale: str, seller_id: str = ""
) -> Optional[Dict[str, Any]]:
    sql = (
        "SELECT * FROM amazon_pt_schema "
        "WHERE product_type = :pt AND marketplace_id = :mp AND locale = :loc "
        "AND seller_id = :seller LIMIT 1"
    )
    with engine.connect() as conn:
        row = conn.execute(
            text(sql),
            {"pt": product_type, "mp": marketplace_id, "loc": locale, "seller": seller_id or ""},
        ).mappings().first()
    return dict(row) if row else None


def get_auth_for_shop(engine: Engine, shop_id: Any) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    try:
        sid = int(shop_id)
    except (TypeError, ValueError):
        return None
    sql = """
        SELECT a.id, a.name, a.seller_id, a.refresh_token, a.marketplace_id, a.region
        FROM amz_shop_list s
        JOIN sp_shop_auth a
          ON a.name = s.Shop_Name AND a.marketplace_id = s.marketplace_id AND a.is_active = 1
        WHERE s.id = :sid
        LIMIT 1
    """
    
    
    
    
    
    
    
    
    
    from sqlalchemy.exc import DBAPIError

    for attempt in range(2):
        try:
            with engine.connect() as conn:
                row = conn.execute(text(sql), {"sid": sid}).mappings().first()
            return dict(row) if row else None
        except DBAPIError as exc:
            if attempt == 0:
                _logger.warning(
                    "get_auth_for_shop(sid=%s) 连库失败,重试一次:%s", sid, str(exc)[:200])
                continue
            raise
    return None  


def _shape_cached_schema(row: Dict[str, Any], source: str) -> Dict[str, Any]:
    def _parse(j):
        if not j:
            return None
        return json.loads(j) if isinstance(j, str) else j

    return {
        "productType": row.get("product_type"),
        "marketplaceId": row.get("marketplace_id"),
        "locale": row.get("locale"),
        "productTypeVersion": row.get("product_type_version"),
        "displayName": row.get("display_name"),
        "schema": _parse(row.get("schema_json")),
        "metaSchema": _parse(row.get("meta_schema_json")),
        "propertyGroups": _parse(row.get("property_groups_json")) or [],
        "schemaChecksum": row.get("schema_checksum"),
        "metaSchemaChecksum": row.get("meta_schema_checksum"),
        "payloadChecksum": row.get("payload_checksum"),
        "fetchedAt": row["fetched_at"].isoformat() if row.get("fetched_at") else None,
        "expiresAt": row["expires_at"].isoformat() if row.get("expires_at") else None,
        "source": source,
    }


def suggest_product_types(
    engine: Engine, *, marketplace_id: str, item_name: str
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    result = call_with_marketplace_auth(
        engine, marketplace_id,
        lambda auth: search_product_type_definitions(
            refresh_token=auth["refresh_token"],
            marketplace_id=marketplace_id,
            region=auth.get("region"),
            item_name=str(item_name or "")[:300],
        ),
    )
    pts = [
        {"name": p.get("name"), "displayName": p.get("displayName") or p.get("name")}
        for p in (result.get("productTypes") or [])
        if p.get("name")
    ]
    return {"marketplaceId": marketplace_id, "itemName": item_name, "productTypes": pts}









_OVERLAY_COPY_KEYS = ("title", "description", "examples")

_CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")


def _display_label_is_translation(native_label: Any, display_label: Any) -> bool:
    """See the collaboration README for environment and data scope."""
    d = str(display_label or "")
    if d == str(native_label or ""):
        return True
    return bool(_CJK_RE.search(d))


def _overlay_display_node(native: Any, display: Any) -> None:
    if not isinstance(native, dict) or not isinstance(display, dict):
        return
    for key in _OVERLAY_COPY_KEYS:
        val = display.get(key)
        if val:
            native[key] = val
    
    
    
    
    n_enum = native.get("enum")
    if isinstance(n_enum, list) and n_enum:
        d_names = display.get("enumNames")
        d_enum = display.get("enum")
        if (
            isinstance(d_enum, list) and d_enum == n_enum
            and isinstance(d_names, list) and len(d_names) == len(n_enum)
        ):
            
            
            n_names = native.get("enumNames")
            if not (isinstance(n_names, list) and len(n_names) == len(n_enum)):
                n_names = list(n_enum)
            native["enumNames"] = [
                str(d) if _display_label_is_translation(n, d) else str(n)
                for n, d in zip(n_names, d_names)
            ]
    n_props, d_props = native.get("properties"), display.get("properties")
    if isinstance(n_props, dict) and isinstance(d_props, dict):
        for k, nv in n_props.items():
            if k in d_props:
                _overlay_display_node(nv, d_props[k])
    if isinstance(native.get("items"), dict) and isinstance(display.get("items"), dict):
        _overlay_display_node(native["items"], display["items"])
    for comb in ("anyOf", "oneOf", "allOf"):
        n_list, d_list = native.get(comb), display.get(comb)
        if isinstance(n_list, list) and isinstance(d_list, list):
            for nv, dv in zip(n_list, d_list):
                _overlay_display_node(nv, dv)


def merge_display_overlay(native_res: Dict[str, Any], display_res: Dict[str, Any]) -> None:
    """把 displayLocale(通常 zh_CN)schema 的展示性内容合并进原生 locale 响应(原地)。

    只动给人看的东西(title/description/examples/enumNames/分组名),
    结构性内容(enum 值、required、allOf 条件)保持原生 locale 不变。
    """
    _overlay_display_node(native_res.get("schema"), display_res.get("schema"))
    d_groups = {
        g.get("name"): g
        for g in (display_res.get("propertyGroups") or [])
        if isinstance(g, dict)
    }
    for g in native_res.get("propertyGroups") or []:
        if not isinstance(g, dict):
            continue
        dg = d_groups.get(g.get("name"))
        if not dg:
            continue
        if dg.get("displayName"):
            g["displayName"] = dg["displayName"]
        if dg.get("description"):
            g["description"] = dg["description"]
    if display_res.get("displayName"):
        native_res["displayName"] = display_res["displayName"]


def _schema_shop_auth(engine: Engine, shop_id: Any, marketplace_id: str) -> Optional[Dict[str, Any]]:
    """Explicit shop scope must never fall back to another seller's authorization."""
    if shop_id is None:
        return None
    auth = get_auth_for_shop(engine, shop_id)
    if not auth or not auth.get("seller_id") or not auth.get("refresh_token"):
        raise SpApiError(f"店铺 {shop_id} 未配置可用的 SP-API 授权，不能使用其他店铺代替", status_code=412)
    if auth.get("marketplace_id") != marketplace_id:
        raise SpApiError(f"店铺 {shop_id} 的 SP-API 授权站点与当前商品站点不一致", status_code=412)
    return auth


def get_schema(
    engine: Engine,
    *,
    product_type: str,
    marketplace_id: str,
    locale: str = "en_US",
    force_refresh: bool = False,
    shop_id: Any = None,
) -> Dict[str, Any]:
    """单 PT schema — 24h 缓存 + checksum 重验证。cache hit/cache-revalidated/live 三种 source。

    shop_id 传入时按该店铺自己的授权拉取并按 seller_id 维度缓存(品牌枚举卖家相关);
    不传则按站点默认授权,seller_id='' 行(zh_CN 展示 overlay 与诊断用途继续共享)。
    """
    ensure_tables(engine)
    shop_auth = _schema_shop_auth(engine, shop_id, marketplace_id)
    seller_key = str((shop_auth or {}).get("seller_id") or "")
    lock_key = f"schema:{product_type}:{marketplace_id}:{locale}:{seller_key}"
    with _get_lock(lock_key):
        cached = None if force_refresh else _read_cached_schema(engine, product_type, marketplace_id, locale, seller_key)
        if cached and cached["expires_at"] and cached["expires_at"].timestamp() > time.time():
            return _shape_cached_schema(cached, "cache")

        auth = shop_auth or get_auth_for_marketplace(engine, marketplace_id)
        definition = get_product_type_definition(
            refresh_token=auth["refresh_token"],
            marketplace_id=marketplace_id,
            product_type=product_type,
            locale=locale,
            region=auth.get("region"),
            seller_id=auth.get("seller_id"),
        )

        new_schema_checksum = (definition.get("schema") or {}).get("checksum")
        new_meta_checksum = (definition.get("metaSchema") or {}).get("checksum")

        
        if (
            cached
            and cached.get("schema_checksum") == new_schema_checksum
            and cached.get("meta_schema_checksum") == new_meta_checksum
            and cached.get("schema_json")
        ):
            now = _utcnow()
            expires_at = now + timedelta(seconds=_schema_ttl_s())
            with engine.begin() as conn:
                conn.execute(
                    text("UPDATE amazon_pt_schema SET fetched_at=:now, expires_at=:exp WHERE id=:id"),
                    {"now": now, "exp": expires_at, "id": cached["id"]},
                )
            cached["fetched_at"] = now
            cached["expires_at"] = expires_at
            return _shape_cached_schema(cached, "cache-revalidated")

        
        schema_link = (definition.get("schema") or {}).get("link")
        meta_link = (definition.get("metaSchema") or {}).get("link")
        try:
            schema_doc = _fetch_resource_link(schema_link)
            meta_schema_doc = _fetch_resource_link(meta_link)
        except Exception:
            if cached and cached.get("schema_json"):
                return _shape_cached_schema(cached, "stale-cache")
            raise

        property_groups = _extract_property_groups(definition, schema_doc, meta_schema_doc)
        payload_checksum = _sha256({
            "schema": new_schema_checksum,
            "meta": new_meta_checksum,
            "groups": property_groups,
        })

        now = _utcnow()
        expires_at = now + timedelta(seconds=_schema_ttl_s())
        pt_ver = definition.get("productTypeVersion")
        if isinstance(pt_ver, dict):
            pt_ver = pt_ver.get("version")

        with engine.begin() as conn:
            conn.execute(
                text("""
                    INSERT INTO amazon_pt_schema
                      (product_type, marketplace_id, locale, seller_id, product_type_version, display_name,
                       schema_url, schema_checksum, meta_schema_url, meta_schema_checksum,
                       schema_json, meta_schema_json, property_groups_json, payload_checksum,
                       fetched_at, expires_at)
                    VALUES (:pt, :mp, :loc, :seller, :ver, :dn, :su, :sc, :mu, :mc, :sj, :mj, :pg, :pc, :now, :exp)
                    ON DUPLICATE KEY UPDATE
                      product_type_version=VALUES(product_type_version),
                      display_name=VALUES(display_name),
                      schema_url=VALUES(schema_url),
                      schema_checksum=VALUES(schema_checksum),
                      meta_schema_url=VALUES(meta_schema_url),
                      meta_schema_checksum=VALUES(meta_schema_checksum),
                      schema_json=VALUES(schema_json),
                      meta_schema_json=VALUES(meta_schema_json),
                      property_groups_json=VALUES(property_groups_json),
                      payload_checksum=VALUES(payload_checksum),
                      fetched_at=VALUES(fetched_at),
                      expires_at=VALUES(expires_at)
                """),
                {
                    "pt": product_type, "mp": marketplace_id, "loc": locale,
                    "seller": seller_key,
                    "ver": pt_ver,
                    "dn": definition.get("displayName") or product_type,
                    "su": (schema_link or {}).get("resource"),
                    "sc": new_schema_checksum,
                    "mu": (meta_link or {}).get("resource"),
                    "mc": new_meta_checksum,
                    "sj": json.dumps(schema_doc, ensure_ascii=False) if schema_doc else None,
                    "mj": json.dumps(meta_schema_doc, ensure_ascii=False) if meta_schema_doc else None,
                    "pg": json.dumps(property_groups, ensure_ascii=False),
                    "pc": payload_checksum,
                    "now": now, "exp": expires_at,
                },
            )

        new_row = _read_cached_schema(engine, product_type, marketplace_id, locale, seller_key)
        return _shape_cached_schema(new_row, "live")




def get_amazon_required(
    engine: Engine,
    *,
    product_type: str,
    marketplace_id: str,
    force_refresh: bool = False,
    shop_id: Any = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    ensure_tables(engine)
    shop_auth = _schema_shop_auth(engine, shop_id, marketplace_id)
    lock_key = f"required:{product_type}:{marketplace_id}"
    with _get_lock(lock_key):
        
        
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT required_json, learned_json, issues_count, fetched_at, expires_at "
                    "FROM amazon_pt_required WHERE product_type=:pt AND marketplace_id=:mp LIMIT 1"
                ),
                {"pt": product_type, "mp": marketplace_id},
            ).mappings().first()
        learned: set = set()
        if row and row["learned_json"]:
            try:
                learned = set(json.loads(row["learned_json"]))
            except Exception:
                learned = set()

        if not force_refresh:
            if row and row["expires_at"] and row["expires_at"].timestamp() > time.time():
                return {
                    "productType": product_type,
                    "marketplaceId": marketplace_id,
                    "required": sorted(set(json.loads(row["required_json"])) | learned),
                    "issuesCount": row["issues_count"],
                    "fetchedAt": row["fetched_at"].isoformat() if row["fetched_at"] else None,
                    "expiresAt": row["expires_at"].isoformat() if row["expires_at"] else None,
                    "source": "cache",
                }

        lang = language_tag_for_marketplace(marketplace_id)
        auth = shop_auth or get_auth_for_marketplace(engine, marketplace_id)
        
        
        
        
        
        
        
        
        
        _probe_ts = str(int(time.time() * 1000))
        _probe_pt_budget = 40 - len("PROBE-") - 1 - len(_probe_ts)
        probe_sku = f"PROBE-{product_type[:_probe_pt_budget]}-{_probe_ts}"
        probe_attrs = {
            "item_name": [{"value": "probe", "marketplace_id": marketplace_id, "language_tag": lang}],
            "power_plug_type": [{"value": "no_plug", "marketplace_id": marketplace_id}],
            "batteries_required": [{"value": False, "marketplace_id": marketplace_id}],
            "batteries_included": [{"value": False, "marketplace_id": marketplace_id}],
        }
        try:
            result = put_listings_item(
                refresh_token=auth["refresh_token"],
                seller_id=auth["seller_id"],
                sku=probe_sku,
                marketplace_id=marketplace_id,
                region=auth.get("region"),
                mode="VALIDATION_PREVIEW",
                issue_locale=lang,
                body={
                    "productType": product_type,
                    "requirements": "LISTING",
                    "attributes": probe_attrs,
                },
            )
        except Exception as e:
            
            
            print(f"[schema-cache] required-probe failed for {product_type}/{marketplace_id}: {e}")
            if row:
                try:
                    stale = set(json.loads(row["required_json"]))
                except Exception:
                    stale = set()
                return {
                    "productType": product_type,
                    "marketplaceId": marketplace_id,
                    "required": sorted(stale | learned),
                    "issuesCount": row["issues_count"],
                    "fetchedAt": row["fetched_at"].isoformat() if row["fetched_at"] else None,
                    "expiresAt": row["expires_at"].isoformat() if row["expires_at"] else None,
                    "source": "stale-cache",
                    "error": str(e),
                }
            return {
                "productType": product_type,
                "marketplaceId": marketplace_id,
                "required": sorted(learned),
                "issuesCount": 0,
                "source": "probe-failed",
                "error": str(e),
            }

        issues = result.get("issues") if isinstance(result.get("issues"), list) else []
        required_set: set[str] = set()
        import re
        for issue in issues:
            msg = issue.get("message") or ""
            is_missing = (
                issue.get("code") == "90220"
                or "MISSING_ATTRIBUTE" in (issue.get("categories") or [])
                or re.search(r"required but missing|required attribute|is required", msg, re.I) is not None
            )
            if not is_missing:
                continue
            for path in (issue.get("attributeNames") or []):
                
                base = re.split(r"[.\[]", path)[0]
                if base:
                    required_set.add(base)
        
        for name in probe_attrs.keys():
            required_set.add(name)

        required = sorted(required_set)
        now = _utcnow()
        expires_at = now + timedelta(seconds=REQUIRED_TTL_S)
        with engine.begin() as conn:
            conn.execute(
                text("""
                    INSERT INTO amazon_pt_required
                      (product_type, marketplace_id, required_json, issues_count, probe_seller_id, fetched_at, expires_at)
                    VALUES (:pt, :mp, :j, :n, :seller, :now, :exp)
                    ON DUPLICATE KEY UPDATE
                      required_json=VALUES(required_json),
                      issues_count=VALUES(issues_count),
                      probe_seller_id=VALUES(probe_seller_id),
                      fetched_at=VALUES(fetched_at),
                      expires_at=VALUES(expires_at)
                """),
                {
                    "pt": product_type, "mp": marketplace_id,
                    "j": json.dumps(required), "n": len(issues),
                    "seller": auth.get("seller_id"),
                    "now": now, "exp": expires_at,
                },
            )

        return {
            "productType": product_type,
            "marketplaceId": marketplace_id,
            "required": sorted(required_set | learned),
            "issuesCount": len(issues),
            "fetchedAt": now.isoformat(),
            "expiresAt": expires_at.isoformat(),
            "source": "live",
        }


def learn_amazon_required(
    engine: Engine,
    *,
    product_type: str,
    marketplace_id: str,
    attribute_paths: list,
) -> int:
    """把真实校验(VALIDATION_PREVIEW/SUBMIT)报出的"必填缺失"字段持久化进缓存。

    探针 payload 近空,Amazon 的条件必填(如 STORAGE_BAG 的 model_name/model_number)
    经常探不到、只在真提交时暴露。学习集存独立列 learned_json:探针 7d 刷新只覆盖
    required_json,learned 永不丢;get_amazon_required 各路径返回两者并集。

    attribute_paths 收 issue 原始路径(如 'model_name[0].value'),与探针同一规则归一化。
    返回新学到的字段数(0 = 全部已知,不写库)。
    """
    import re
    names = set()
    for path in attribute_paths or []:
        base = re.split(r"[.\[]", str(path))[0].strip()
        if base:
            names.add(base)
    if not names:
        return 0
    ensure_tables(engine)
    lock_key = f"required:{product_type}:{marketplace_id}"
    with _get_lock(lock_key):
        with engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT required_json, learned_json FROM amazon_pt_required "
                    "WHERE product_type=:pt AND marketplace_id=:mp LIMIT 1"
                ),
                {"pt": product_type, "mp": marketplace_id},
            ).mappings().first()
            if row:
                try:
                    known = set(json.loads(row["required_json"]))
                except Exception:
                    known = set()
                try:
                    learned = set(json.loads(row["learned_json"] or "[]"))
                except Exception:
                    learned = set()
                fresh = names - known - learned
                if not fresh:
                    return 0
                
                
                conn.execute(
                    text(
                        "UPDATE amazon_pt_required SET learned_json=:j "
                        "WHERE product_type=:pt AND marketplace_id=:mp"
                    ),
                    {"j": json.dumps(sorted(learned | fresh)), "pt": product_type, "mp": marketplace_id},
                )
            else:
                fresh = names
                now = _utcnow()
                
                conn.execute(
                    text("""
                        INSERT INTO amazon_pt_required
                          (product_type, marketplace_id, required_json, learned_json, issues_count, fetched_at, expires_at)
                        VALUES (:pt, :mp, '[]', :j, 0, :now, :now)
                    """),
                    {"pt": product_type, "mp": marketplace_id, "j": json.dumps(sorted(fresh)), "now": now},
                )
        print(f"[schema-cache] learned required for {product_type}/{marketplace_id}: {sorted(fresh)}")
        return len(fresh)


_INVALID_VALUE_RE = None


_ENTERED_FOR_RE = None


def extract_invalid_value(message: str):
    """See the collaboration README for environment and data scope."""
    global _INVALID_VALUE_RE, _ENTERED_FOR_RE
    import re as _re
    if _INVALID_VALUE_RE is None:
        _INVALID_VALUE_RE = _re.compile(
            r"[Tt]he value '(.+?)' (?:of|for) the attribute"
            r"|[Ww]e can'?t accept the (\S+) you entered"
        )
    if _ENTERED_FOR_RE is None:
        _ENTERED_FOR_RE = _re.compile(
            r"can'?t accept the (\S+) you entered for ([^.]+)\.", _re.I)

    msg = str(message or "")
    m = _INVALID_VALUE_RE.search(msg)
    if not m:
        return None
    val = (m.group(1) or m.group(2) or "").strip()
    if not val:
        return None

    m2 = _ENTERED_FOR_RE.search(msg)
    if m2:
        token, field_label = m2.group(1).strip(), m2.group(2)
        
        norm = lambda s: _re.sub(r"[\s_\-]+", "", s).lower()  # noqa: E731
        if token == val and norm(token) and norm(token) in norm(field_label):
            return None
    return val[:250]


def normalize_attr_path(name) -> str:
    """See the collaboration README for environment and data scope."""
    import re as _re
    return _re.sub(r"\[\d+\]", "", str(name or "")).strip().strip(".")


def log_validation_issues(
    engine: Engine,
    *,
    product_type: str,
    marketplace_id: str,
    sku: str,
    issues: list,
) -> int:
    """See the collaboration README for environment and data scope."""
    import re  # noqa: F401  (下面 normalize_attr_path 用)
    rows = []
    for issue in issues or []:
        if str(issue.get("severity") or "").upper() != "ERROR":
            continue
        msg = str(issue.get("message") or "")
        names = issue.get("attributeNames")
        attr = ""
        if isinstance(names, list) and names:
            attr = normalize_attr_path(names[0])
        
        
        invalid_value = extract_invalid_value(msg)
        rows.append({
            "pt": product_type, "mp": marketplace_id, "sku": (sku or "")[:120],
            "code": str(issue.get("code") or "")[:30],
            "severity": "ERROR",
            "attr": attr[:150] or None,
            "val": invalid_value,
            "msg": msg[:500],
        })
    if not rows:
        return 0
    try:
        ensure_tables(engine)
        with engine.begin() as conn:
            for r in rows:
                conn.execute(text("""
                    INSERT INTO amazon_validation_issue_log
                      (product_type, marketplace_id, sku, code, severity, attribute_name, invalid_value, message)
                    VALUES (:pt, :mp, :sku, :code, :severity, :attr, :val, :msg)
                """), r)
        return len(rows)
    except Exception as exc:
        print(f"[schema-cache] issue log skipped: {exc}")
        return 0


_BASE_FBA_BY_REGION = {"eu": "AMAZON_EU", "na": "AMAZON_NA", "fe": "AMAZON_FE"}
_BASE_FBA_BY_MARKETPLACE = {
    
    
    
    
    
    
    "A39IBJ37TRP1C6": "AMAZON_JP",
}


def _base_fba_channel_for_marketplace(marketplace_id: str) -> Optional[str]:
    if marketplace_id in _BASE_FBA_BY_MARKETPLACE:
        return _BASE_FBA_BY_MARKETPLACE[marketplace_id]
    return _BASE_FBA_BY_REGION.get(region_for_marketplace(marketplace_id), "AMAZON_EU")


def resolve_fba_channel(
    engine: Engine,
    *,
    product_type: str,
    marketplace_id: str,
    current: Optional[str] = None,
    exclude: Optional[set] = None,
) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    excl = set(exclude or ())
    try:
        rejected = set(
            (get_rejected_values(engine, product_type=product_type, marketplace_id=marketplace_id) or {})
            .get("fulfillment_availability") or []
        )
    except Exception:
        rejected = set()
    blocked = rejected | excl
    base = _base_fba_channel_for_marketplace(marketplace_id)
    candidates: List[str] = [base] if base else []
    cur = str(current or "")
    
    
    if base and cur.startswith("AMAZON") and (cur == base or cur.startswith(base + "_")) and cur not in candidates:
        candidates.append(cur)
    
    try:
        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT schema_json FROM amazon_pt_schema "
                "WHERE product_type = :pt AND marketplace_id = :mp AND locale <> 'zh_CN' "
                "ORDER BY fetched_at DESC LIMIT 1"
            ), {"pt": product_type, "mp": marketplace_id}).first()
        if row and row[0]:
            schema = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or {})
            fcc = ((((schema.get("properties") or {}).get("fulfillment_availability") or {})
                    .get("items") or {}).get("properties") or {}).get("fulfillment_channel_code") or {}
            enum_opts = [str(v) for v in (fcc.get("enum") or []) if str(v).startswith("AMAZON")]
            
            family = [v for v in enum_opts if base and (v == base or v.startswith(base + "_"))]
            plain = [v for v in family if not (v.endswith("_RAFN") or v.endswith("_VCS"))]
            for v in plain + family:
                if v not in candidates:
                    candidates.append(v)
    except Exception as exc:
        print(f"[schema-cache] resolve_fba_channel enum read skipped: {exc}")
    for c in candidates:
        if c not in blocked:
            return c
    return None


def base_fba_channel(marketplace_id: str) -> Optional[str]:
    """该站点的安全 FBA 基础渠道码；无可信 FBA 码时返回 None。"""
    return _base_fba_channel_for_marketplace(marketplace_id)







ATTESTED_MIN_FREQ = 3
ATTESTED_RATIO = 3.0


def should_blacklist(used: int, rejected: int) -> bool:
    """See the collaboration README for environment and data scope."""
    if used >= ATTESTED_MIN_FREQ and used >= rejected * ATTESTED_RATIO:
        return False
    return True


def _attested_values(conn, *, product_type: str, marketplace_id: str) -> Dict[str, Dict[str, int]]:
    """See the collaboration README for environment and data scope."""
    from listing.constants import ATTR_VALUE_STATS_TABLE as _VT
    out: Dict[str, Dict[str, int]] = {}
    try:
        rows = conn.execute(text(
            f"SELECT attribute, value_norm, freq FROM {_VT} "
            f"WHERE marketplace_id = :mp AND product_type = :pt"
        ), {"mp": marketplace_id, "pt": product_type}).all()
    except Exception:
        return out
    for attr, val, freq in rows:
        a = str(attr or "")
        for key in {a, a.split(".")[0]}:
            bucket = out.setdefault(key, {})
            bucket[str(val)] = max(bucket.get(str(val), 0), int(freq or 0))
    return out


def _numeric_leaf_paths(
    conn, *, product_type: str, marketplace_id: str
) -> Optional[Set[str]]:
    """See the collaboration README for environment and data scope."""
    try:
        row = conn.execute(text(
            "SELECT schema_json FROM amazon_pt_schema "
            "WHERE product_type = :pt AND marketplace_id = :mp "
            "ORDER BY fetched_at DESC LIMIT 1"
        ), {"pt": product_type, "mp": marketplace_id}).mappings().first()
    except Exception:
        return None
    if not row or not row.get("schema_json"):
        return None
    try:
        raw = row["schema_json"]
        sch = json.loads(raw) if isinstance(raw, str) else raw
        props = (sch or {}).get("properties") or {}
    except Exception:
        return None

    out: Set[str] = set()

    def walk(node: Any, path: str, depth: int = 0) -> None:
        if not isinstance(node, dict) or depth > 6:
            return
        items = node.get("items")
        if items:
            walk(items, path, depth + 1)
            return
        sub = node.get("properties")
        if isinstance(sub, dict):
            for key, child in sub.items():
                if key in ("marketplace_id", "language_tag"):
                    continue
                walk(child, path if key == "value" else f"{path}.{key}", depth + 1)
            return
        
        if node.get("enum") or node.get("anyOf") or node.get("oneOf"):
            return
        if node.get("type") in ("number", "integer"):
            out.add(path)

    for name, node in props.items():
        walk(node, name)
    return out


def get_rejected_values(engine: Engine, *, product_type: str, marketplace_id: str) -> Dict[str, list]:
    """See the collaboration README for environment and data scope."""
    import re as _re
    from collections import Counter as _Counter
    try:
        ensure_tables(engine)
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT attribute_name, invalid_value, message
                FROM amazon_validation_issue_log
                WHERE product_type = :pt AND marketplace_id = :mp
                  AND code IN ('100095', '90244')
                  AND attribute_name IS NOT NULL
                ORDER BY id DESC
                LIMIT 500
            """), {"pt": product_type, "mp": marketplace_id}).all()
            attested = _attested_values(
                conn, product_type=product_type, marketplace_id=marketplace_id)
            numeric_leaves = _numeric_leaf_paths(
                conn, product_type=product_type, marketplace_id=marketplace_id)
        
        
        
        
        pairs = []
        for attr, val, msg in rows:
            checked = extract_invalid_value(msg) if msg else None
            if msg and checked is None and val:
                continue          
            val = val or checked
            if val:
                pairs.append((str(attr), val))

        reject_n = _Counter(pairs)          
        out: Dict[str, list] = {}
        skipped = []
        numeric_skipped = []
        for attr, val in pairs:
            
            
            
            
            if numeric_leaves is not None and attr in numeric_leaves:
                if (attr, val) not in numeric_skipped:
                    numeric_skipped.append((attr, val))
                continue
            used = (attested.get(attr, {}) or {}).get(val, 0)
            if not should_blacklist(used, reject_n[(attr, val)]):
                if (attr, val) not in skipped:
                    skipped.append((attr, val))
                continue
            bucket = out.setdefault(attr, [])
            if val not in bucket:
                bucket.append(val)
        if skipped:
            
            print(f"[schema-cache] 拒绝值护栏放行(线上在用) {product_type}/{marketplace_id}: "
                  f"{[f'{a}={v}' for a, v in skipped[:8]]}")
        if numeric_skipped:
            print(f"[schema-cache] 拒绝值护栏放行(自由数值字段) {product_type}/{marketplace_id}: "
                  f"{[f'{a}={v}' for a, v in numeric_skipped[:8]]}")
        return out
    except Exception as exc:
        print(f"[schema-cache] rejected-values query skipped: {exc}")
        return {}
