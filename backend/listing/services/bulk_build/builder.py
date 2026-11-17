
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import math
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from listing.constants import DEFAULT_WARRANTY_DESCRIPTION

from . import precedent, schema as S


NEVER_FILL = {"externally_assigned_product_identifier", "merchant_suggested_asin",
              "parentage_level", "child_parent_sku_relationship", "variation_theme"}


PACK_DEFAULTS = {"package_length": None, "package_width": None,
                 "package_height": None, "gross_weight": None}
_PACK_CN = {"package_length": "包装长", "package_width": "包装宽",
            "package_height": "包装高", "gross_weight": "毛重"}


def normalize_pack_dims(prod: Dict[str, Any],
                        row: Optional[Dict[str, Any]] = None,
                        ) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    """包装 cm/g；上传表优先，已核对采购资料可补缺。未知留空，零/负值拒绝。"""
    vals: Dict[str, Optional[float]] = {}
    bad: List[str] = []
    for key, dflt in PACK_DEFAULTS.items():
        
        raw = (row or {}).get(key)
        from_row = raw is not None and str(raw).strip() != ""
        if not from_row:
            raw = prod.get(key)          
        try:
            f = float(raw) if raw is not None else None
        except (TypeError, ValueError):
            f = None
        if f is None:
            vals[key] = dflt
        elif not math.isfinite(f) or f <= 0:
            
            bad.append(f"{_PACK_CN[key]}({key})")
            vals[key] = dflt          
        else:
            vals[key] = f
    if bad:
        raise ValueError(
            f"领星里这几项包装数据是 0:{'、'.join(bad)}。包装重量和尺寸直接决定 FBA 费用,"
            f"系统不会替你编一个 —— 请在领星补齐,"
            f"或者直接在上传表的「包装长/宽/高(cm)、毛重(g)」列里填上再跑这一行。")
    return (vals["package_length"], vals["package_width"],
            vals["package_height"], vals["gross_weight"])


def _s(v: str, mk: str, lang: str) -> List[dict]:
    return [{"value": v, "marketplace_id": mk, "language_tag": lang}]


def _e(v: Any, mk: str) -> List[dict]:
    return [{"value": v, "marketplace_id": mk}]


def subfield_filled(item: Dict[str, Any], field: str) -> bool:
    """See the collaboration README for environment and data scope."""
    v = item.get(field)
    if v is None:
        return False
    return bool(v.strip()) if isinstance(v, str) else True


def piece_count(title: str, product_name: str = "") -> int:
    """买家看到的件数。

    ★ 绝不能用 master.sku_list 的长度 —— 那是**采购/组装维度**的物料 SKU。
    实证:DEMO-SKU-e5ead746 的 sku_list 是 2 个物料,而商品是 4 片垫子,填 2 就跟标题里的
    "4-Piece" 当面打架,详情页规格栏自相矛盾。件数的权威来源是标题/品名里的数字。
    """
    for src in (title, product_name):
        t = str(src or "")
        m = (re.search(r"\b(\d{1,3})\s*[-\s]?(?:piece|pieces|pcs|pack|pc)\b", t, re.I)
             or re.search(r"\bset\s+of\s+(\d{1,3})\b", t, re.I)
             or re.search(r"^(\d{1,3})\s*(?:pcs|pc|件|个|条|片|只|套)", t, re.I))
        if m:
            n = int(m.group(1))
            if 1 <= n <= 999:
                return n
    return 1


def load_product(engine, source_sku: str, *, marketplace_id: str = "") -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    out: Dict[str, Any] = {"sku": source_sku}
    with engine.connect() as c:
        
        m = c.execute(text("""SELECT m.sku AS canonical_sku, m.product_name, m.is_combo, m.sku_list, m.package_length,
            m.package_width, m.package_height, m.gross_weight,
            COALESCE(NULLIF(TRIM(cvm.title), ''), NULLIF(TRIM(m.final_title), ''),
                     NULLIF(TRIM(cv.title), '')) AS final_title,
            COALESCE(NULLIF(TRIM(cvm.item_highlights), ''), NULLIF(TRIM(m.final_item_highlights), ''),
                     NULLIF(TRIM(cv.item_highlights), '')) AS final_item_highlights,
            COALESCE(NULLIF(TRIM(cvm.bullets), ''), NULLIF(TRIM(m.final_bullets), ''),
                     NULLIF(TRIM(cv.bullets), '')) AS final_bullets,
            COALESCE(NULLIF(TRIM(cvm.description), ''), NULLIF(TRIM(m.final_description), ''),
                     NULLIF(TRIM(cv.description), '')) AS final_description,
            COALESCE(NULLIF(TRIM(cvm.keywords), ''), NULLIF(TRIM(m.search_terms), ''),
                     NULLIF(TRIM(cv.keywords), '')) AS search_terms,
            cv.source_type AS current_copy_source,
            cv.bullets AS ai_bullets, cv.description AS ai_description,
            cvm.bullets AS manual_bullets, cvm.description AS manual_description
            FROM listing_product_master m
            LEFT JOIN listing_copy_versions cv
              ON cv.sku=m.sku AND cv.is_current=1 AND cv.source_type<>'manual'
            LEFT JOIN listing_copy_versions cvm
              ON cvm.sku=m.sku AND cvm.is_current=1 AND cvm.source_type='manual'
            WHERE m.sku=:s"""), {"s": source_sku}).mappings().first()
        if m:
            d = dict(m)
            out["sku"] = d.pop("canonical_sku", None) or source_sku
            
            d["final_keywords"] = d.pop("search_terms", None)
            
            
            d["ai_copy_fields"] = [name for name, field in (
                ("bullet_point", "bullets"), ("product_description", "description"))
                if d.get("current_copy_source") == "ai"
                and not str(d.get("manual_" + field) or "").strip()
                and str(d.get("ai_" + field) or "").strip()
                and str(d.get("final_" + field) or "").strip()
                    == str(d.get("ai_" + field) or "").strip()]
            for key in ("current_copy_source", "ai_bullets", "ai_description",
                        "manual_bullets", "manual_description"):
                d.pop(key, None)
            out.update(d)
        
        
        
        
        
        
        
        
        if not all(float(out.get(k) or 0) > 0 for k in
                   ("package_length", "package_width", "package_height", "gross_weight")):
            p = c.execute(text("""SELECT cg_package_length, cg_package_width,
                cg_package_height, cg_product_gross_weight FROM productList
                WHERE sku=:s ORDER BY id DESC LIMIT 1"""),
                {"s": source_sku}).mappings().first()
            if p:
                for _mk, _pk in (("package_length", "cg_package_length"),
                                 ("package_width", "cg_package_width"),
                                 ("package_height", "cg_package_height"),
                                 ("gross_weight", "cg_product_gross_weight")):
                    if float(out.get(_mk) or 0) <= 0 and float(p.get(_pk) or 0) > 0:
                        out[_mk] = p[_pk]
        f = c.execute(text("""SELECT final_title, final_bullets, final_description,
            final_keywords, competitor_asin, amazon_ref1
            FROM fs_data WHERE sku=:s"""), {"s": source_sku}).mappings().first()
        if f:
            
            for k, v in dict(f).items():
                if v is not None and str(v).strip() and not str(out.get(k) or "").strip():
                    out[k] = v
        
        
        
        
        
        
    
    
    from listing import queries
    out["artwork"] = queries.fetch_artwork_image_urls(engine, source_sku)[:9]
    if not out["artwork"]:
        gallery = [{"sku": source_sku}]
        with engine.connect() as c:
            queries._fill_artwork_images_for_rows(c, gallery, target_keys=("artwork",))
        out["artwork"] = json.loads(gallery[0].get("artwork") or "[]")[:9]
    if marketplace_id:
        from database import SessionLocal
        from listing.services import copy_workbench as cw
        from listing.services import schema_cache as sc
        with SessionLocal() as portal_db:
            cw.overlay_product(out, cw.effective_copy(portal_db, out["sku"], marketplace_id,
                                                     sc.language_tag_for_marketplace(marketplace_id)))
    return out


def competitor_url(prod: Dict[str, Any]) -> str:
    raw = (prod.get("amazon_ref1") or "").strip()
    if raw.startswith("http"):
        return raw.split()[0]
    asin = (prod.get("competitor_asin") or "").strip()
    return f"https://www.amazon.co.uk/dp/{asin}" if asin else ""


def search_terms(prod: Dict[str, Any], title: str, engine=None) -> Tuple[str, str]:
    """See the collaboration README for environment and data scope."""
    if prod.get("copy_site_version"):
        return prod["final_keywords"], "文案工作台已采用版本"
    from listing.services import sif_keywords as sif
    from listing.services.ai_gemini import clean_search_terms

    url = competitor_url(prod)
    raw, note = "", ""
    if url and sif.is_supported_url(url):
        got = sif.fetch_keywords([url]).get(url) or {}
        raw = got.get("keywords_text") or ""
        note = (f"SIF {got.get('country')} {len(got.get('keywords') or [])} 词"
                if raw else f"SIF {got.get('error_code') or '无词'}")
    else:
        note = "无可用竞品链接"
    if not raw:
        raw = (prod.get("final_keywords") or "").strip()
        if raw:
            note += " → 回落库内关键词"
    if not raw:
        return "", note + " → 留空(由 Amazon 从标题五点索引)"
    out = clean_search_terms(raw.replace(",", " "), title=title)
    
    if engine is not None and out:
        try:
            from listing.services import trademark_blocklist as tb
            from listing.services.copy_gen_job import scrub_competitor_traces
            words = tb.all_words(engine)
            hit = tb.find_hits(out, words)
            if hit:
                out = scrub_competitor_traces(out, blocklist_words=words)
                note += f" → 剔商标 {','.join(hit)}"
        except Exception as e:                                # noqa: BLE001
            
            print(f"[bulk-build] Search Terms 商标清洗跳过:{type(e).__name__}: {e}")
    return out, note


def browse_node_from_catalog(item: Dict[str, Any], marketplace_id: str) -> str:
    """See the collaboration README for environment and data scope."""
    for s in (item.get("summaries") or []):
        if not isinstance(s, dict):
            continue
        if s.get("marketplaceId") and s.get("marketplaceId") != marketplace_id:
            continue
        b = s.get("browseClassification")
        if isinstance(b, dict) and b.get("classificationId"):
            return str(b["classificationId"])
    return ""









_GENERIC_PT_PREFIX = "ABIS_"


def _is_generic_pt(pt: str) -> bool:
    return str(pt or "").upper().startswith(_GENERIC_PT_PREFIX)


def majority_pt_from_catalog(auth: dict, marketplace_id: str, title: str,
                             *, page_size: int = 20) -> Tuple[str, int, int]:
    """拿标题去目录搜同类商品,取**非笼统类目的多数派**。→ (pt, 票数, 有效票数)

    比分类器可靠:同一个产品的两条标题,分类器一条给 PAW_HOOF_PROTECTOR
    (护爪,不是护膝)、另一条直接给空;而「同类商品实际在用什么类目」
    是市场投出来的票,稳得多。
    """
    from collections import Counter
    from listing.services import sp_api_client as spa
    title = str(title or "").strip()
    if not title:
        return "", 0, 0
    try:
        r = spa.search_catalog_items(
            refresh_token=auth["refresh_token"], marketplace_id=marketplace_id,
            region=auth.get("region"), keywords=title[:200], page_size=page_size,
            included_data="summaries,productTypes")
    except Exception:                                          # noqa: BLE001
        return "", 0, 0
    cnt: Dict[str, int] = Counter()
    for it in (r.get("items") or []):
        pt = ((it.get("productTypes") or [{}])[0]).get("productType") or ""
        if pt and not _is_generic_pt(pt):
            cnt[pt] += 1
    if not cnt:
        return "", 0, 0
    pt, n = cnt.most_common(1)[0]
    return pt, n, sum(cnt.values())


def resolve_product_type(engine, auth: dict, marketplace_id: str,
                         prod: Dict[str, Any]) -> Tuple[str, str, str]:
    """定类目:竞品 ASIN 的真实 PT 优先,查不到用分类器。

    返回 (pt, 来源, browse_node)。browse_node 只有走竞品这条路才拿得到 —— 分类器
    只给 PT 不给节点,拿不到就空,由下游按「有就填」处理(别硬造一个节点号)。

    ★ 竞品给的若是 ABIS_* 笼统类目**不能照抄** —— 那种类目做不了变体。
      改用「同类商品多数派」;多数派也拿不到才依次退回分类器、笼统类目,
      保证任何一步失败都不比改动前更差。
    """
    from listing.services import sp_api_client as spa
    from listing.services import schema_cache as sc

    generic_fallback: Optional[Tuple[str, str, str]] = None
    asin = (prod.get("competitor_asin") or "").strip()
    if not asin:
        m = re.search(r"/dp/([A-Z0-9]{10})", prod.get("amazon_ref1") or "")
        asin = m.group(1) if m else ""
    if asin:
        try:
            r = spa.sp_api_request(
                refresh_token=auth["refresh_token"], marketplace_id=marketplace_id,
                region=auth.get("region"), method="GET",
                path=f"/catalog/2022-04-01/items/{asin}",
                query={"marketplaceIds": marketplace_id,
                       "includedData": "productTypes,summaries"})
            pt = ((r.get("productTypes") or [{}])[0]).get("productType") or ""
            node = browse_node_from_catalog(r, marketplace_id)
            if pt and not _is_generic_pt(pt):
                return pt, f"竞品 {asin}", node
            if pt:
                alt, votes, total = majority_pt_from_catalog(
                    auth, marketplace_id, prod.get("final_title") or "")
                if alt:
                    return alt, (f"同类商品多数派 {votes}/{total}"
                                 f"(竞品 {asin} 挂的是笼统类目 {pt})"), node
                
                generic_fallback = (pt, f"竞品 {asin} ★笼统类目,做不了变体", node)
        except Exception:
            pass
    try:
        sug = sc.suggest_product_types(engine, marketplace_id=marketplace_id,
                                       item_name=(prod.get("final_title") or ""))
        c = sug.get("productTypes") or sug.get("candidates") or []
        if c:
            pt = c[0] if isinstance(c[0], str) else c[0].get("name")
            if pt:
                return pt, "分类器", ""
    except Exception:
        pass
    if generic_fallback:
        return generic_fallback
    return "", "定不了类目", ""


def from_patterns(pats: Dict[str, Any], props: dict, name: str, mk: str, lang: str):
    """See the collaboration README for environment and data scope."""
    prefix = f"{name}[]."
    leaves = {k[len(prefix):]: v.get("value")
              for k, v in pats.items()
              if k.startswith(prefix) and isinstance(v, dict) and v.get("value") is not None}
    if not leaves:
        return None

    item: Dict[str, Any] = {}
    for path, val in leaves.items():
        if path.endswith("[].value"):          
            sub = path[: -len("[].value")]
            if "[]" in sub or "." in sub:
                return None                     
            item[sub] = _e(val, mk)
        elif "[]" not in path and "." not in path:   
            item[path] = val
        else:
            return None
    if not item:
        return None

    
    items = ((props.get(name) or {}).get("items") or {})
    required = set(items.get("required") or [])
    if required and not required.issubset(set(item.keys())):
        return None
    if "marketplace_id" in (items.get("properties") or {}):
        item["marketplace_id"] = mk
    return [item]


def _typed_attr(props: dict, name: str, value: Any, mk: str, lang: str):
    """See the collaboration README for environment and data scope."""
    sub = (((props.get(name) or {}).get("items") or {}).get("properties") or {})
    return _s(value, mk, lang) if "language_tag" in sub else _e(value, mk)


_BRAND_CACHE: Dict[Any, str] = {}


def _brand_proven_in_category(engine, shop_id: Any, product_type: str) -> str:
    """See the collaboration README for environment and data scope."""
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT payload_json FROM listing_bulk_row
                 WHERE shop_id = :sid AND product_type = :pt
                   AND status IN ('done', 'need_image')
                   AND payload_json IS NOT NULL
                 ORDER BY id DESC LIMIT 20
            """), {"sid": int(shop_id), "pt": str(product_type)}).scalars().all()
    except Exception:                                             # noqa: BLE001
        return ""
    for raw in rows:
        try:
            body = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
            v = ((body or {}).get("attributes") or {}).get("brand") or []
            b = str((v[0] or {}).get("value") or "").strip() if v else ""
        except Exception:                                         # noqa: BLE001
            continue
        if b:
            return b
    return ""


def _banned(brand: Any) -> bool:
    """通用占位品牌(Generic / Unbranded …)一律不许用。判据与 precedent 共用一份,
    两处各写一套迟早会分叉 —— 今天修的一堆 bug 都是这么来的。"""
    from .precedent import is_banned_brand
    return is_banned_brand(brand)


def shop_brand_fallback(engine, shop_id: Any, product_type: str = "") -> str:
    """See the collaboration README for environment and data scope."""
    key = (shop_id, str(product_type or ""))
    if key in _BRAND_CACHE:
        return _BRAND_CACHE[key]
    brand = ""
    try:
        
        
        
        
        
        
        
        
        
        
        
        try:
            with engine.connect() as conn:
                brand = str(conn.execute(text(
                    "SELECT default_brand FROM amz_shop_list WHERE id=:i LIMIT 1"),
                    {"i": int(shop_id)}).scalar() or "").strip()
        except Exception:                                         # noqa: BLE001
            brand = ""
        
        
        if _banned(brand):
            brand = ""
        
        if not brand and product_type:
            brand = _brand_proven_in_category(engine, shop_id, product_type)
            if _banned(brand):
                brand = ""      
        
        if not brand:
            from listing import queries as Q
            
            
            with engine.connect() as conn:
                sid = conn.execute(text("SELECT sid FROM amz_shop_list WHERE id=:i LIMIT 1"),
                                   {"i": int(shop_id)}).scalar()
            if sid:
                rows = Q.fetch_shop_brands(engine, str(sid)) or []
                
                
                
                
                brand = ""
                for _r in rows:
                    cand = str((_r or {}).get("brand") or "").strip()
                    if cand and not _banned(cand):
                        brand = cand
                        break
    except Exception:                                             # noqa: BLE001
        brand = ""
    if _banned(brand):          
        brand = ""
    _BRAND_CACHE[key] = brand
    return brand


def _single_enum(props: dict, name: str, mk: str, lang: str):
    """See the collaboration README for environment and data scope."""
    n = props.get(name) or {}
    v = ((n.get("items") or {}).get("properties") or {}).get("value") or {}
    en = v.get("enum") or []
    if len(en) == 1:
        return _typed_attr(props, name, en[0], mk, lang)
    return None







HIGHLIGHT_ATTR_CANDIDATES = ("title_differentiation", "item_highlights",
                             "item_highlight", "product_highlights")
HIGHLIGHTS_MAX_CHARS = 125

TITLE_MAX_WITH_HIGHLIGHTS = 74


def _trim_words(s: str, limit: int) -> str:
    """按词边界收到 limit 以内 —— 硬切会把词砍成半截('Storage'→'Storag')。"""
    s = (s or "").strip()
    if len(s) <= limit:
        return s
    cut = s[:limit]
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > limit * 0.6 else cut).rstrip(" ,-–—/&")


def _fill_highlights(a: Dict[str, Any], props: dict, prod: Dict[str, Any],
                     *, mk: str, lang: str, title: str) -> str:
    """See the collaboration README for environment and data scope."""
    from listing.services import copy_audit as ca

    hl = str(prod.get("final_item_highlights") or "").strip()
    if not hl:
        return "没有亮点文案"
    attr = next((n for n in HIGHLIGHT_ATTR_CANDIDATES if n in props), "")
    if not attr:
        return "该类目 schema 里没有亮点属性"
    hl = _trim_words(hl, HIGHLIGHTS_MAX_CHARS)
    rep = ca.highlights_word_repeats(hl)
    if rep:
        
        return f"实词重复超 2 次会撞 Amazon 100470,跳过:{', '.join(rep)}"
    a[attr] = _s(hl, mk, lang)
    if len(title) > TITLE_MAX_WITH_HIGHLIGHTS:
        a["item_name"] = _s(_trim_words(title, TITLE_MAX_WITH_HIGHLIGHTS), mk, lang)
    return ""


def _optional_learning(load):
    try:
        return load() or {}
    except OperationalError as exc:
        code = (getattr(exc.orig, "args", ()) or (None,))[0]
        if code not in (2006, 2013, 1205, 3024) and not exc.connection_invalidated:
            raise
        print("[bulk-build] 历史学习缓存暂不可用，继续按当前商品资料和 Amazon schema 预检")
        return {}


def build_attributes(engine, *, row: Dict[str, Any], prod: Dict[str, Any],
                     product_type: str, image_urls: List[str],
                     st: str, browse_node: str = "") -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from listing.services import schema_cache as sc
    from listing.services import accepted_patterns as ap

    mk = row["marketplace_id"]
    site = row.get("site") or S.site_of(mk)
    cur = row.get("currency") or S.currency_for(site)
    lang = sc.language_tag_for_marketplace(mk)
    price = float(row["price"]) if isinstance(row["price"], (Decimal, float, int)) else float(row["price"])

    shop_id = int(row["shop_id"])
    sch = sc.get_schema(engine, product_type=product_type, marketplace_id=mk, locale=lang,
                        shop_id=shop_id)
    props = ((sch or {}).get("schema") or {}).get("properties") or {}
    req_r = sc.get_amazon_required(engine, product_type=product_type, marketplace_id=mk,
                                   shop_id=shop_id)
    required = [str(x) for x in (req_r.get("required") or req_r.get("attributes") or [])]
    pats = _optional_learning(lambda: ap.get_patterns(
        engine, marketplace_id=mk, product_type=product_type, allow_refresh=False))
    pats = pats.get("patterns") or pats
    learned = _optional_learning(lambda: precedent.learn(
        engine, row["shop_name"], product_type, marketplace_id=mk))

    
    
    _ov = {
        "final_title": (row.get("copy_title") or "").strip(),
        "final_item_highlights": (row.get("copy_highlights") or "").strip(),
        "final_bullets": (row.get("copy_bullets") or "").strip(),
        "final_description": (row.get("copy_description") or "").strip(),
        "final_keywords": (row.get("copy_keywords") or "").strip(),
    }
    if any(_ov.values()):
        prod = dict(prod)
        for _k, _v in _ov.items():
            if _v:
                prod[_k] = _v

    title = (prod.get("final_title") or "").strip()
    
    
    
    
    
    
    from listing.services.copy_audit import split_bullets
    bullets = split_bullets(prod.get("final_bullets"))[:5]
    n_items = piece_count(title, prod.get("product_name") or "")
    src_sku = row["source_sku"]

    a: Dict[str, Any] = {
        
        
        **({"recommended_browse_nodes": [{"value": str(browse_node), "marketplace_id": mk}]}
           if browse_node else {}),
        "item_name": _s(title, mk, lang),
        "bullet_point": [{"value": b, "marketplace_id": mk, "language_tag": lang} for b in bullets],
        "product_description": _s((prod.get("final_description") or "").strip(), mk, lang),
        "model_name": _s(f"{src_sku}-001", mk, lang),
        "model_number": _e(f"{src_sku}-001", mk),
        "part_number": _e(f"{src_sku}-001", mk),
        "purchasable_offer": [{"currency": cur, "marketplace_id": mk, "audience": "ALL",
                               "our_price": [{"schedule": [{"value_with_tax": price}]}]}],
        
        
        "list_price": [{"marketplace_id": mk, "currency": cur, "value_with_tax": price}],
        
        
        "supplier_declared_has_product_identifier_exemption": _e(True, mk),
    }
    
    
    
    
    
    
    
    
    if "number_of_items" in props:
        a["number_of_items"] = _e(n_items, mk)
    if "unit_count" in props:
        
        
        
        count_lang = lang if str(lang or "").lower().startswith("en") else "en_GB"
        a["unit_count"] = [{"value": n_items, "marketplace_id": mk,
                            "type": {"value": "count", "language_tag": count_lang}}]
    if row.get("fulfillment", "FBA").upper() == "FBA":
        code = S.fba_code_for(site)
        if code:
            a["fulfillment_availability"] = [{"fulfillment_channel_code": code}]
    else:
        a["fulfillment_availability"] = [{"fulfillment_channel_code": "DEFAULT",
                                          "quantity": 0}]
    if st:
        a["generic_keyword"] = _s(st, mk, lang)
    _fill_highlights(a, props, prod, mk=mk, lang=lang, title=title)
    if image_urls:
        a["main_product_image_locator"] = [{"media_location": image_urls[0], "marketplace_id": mk}]
        for i, u in enumerate(image_urls[1:9], 1):
            a[f"other_product_image_locator_{i}"] = [{"media_location": u, "marketplace_id": mk}]

    L, W, H, gw = normalize_pack_dims(prod, row)
    from listing.services.supplier_fact_mapping import to_attributes, fill_missing, PROVEN_FACT_ATTRS
    from listing.services.supplier_facts import fact
    facts = dict((prod.get("supplier_facts") or {}).get("facts") or {})
    for key, value in zip(("package_length_cm", "package_width_cm", "package_height_cm", "gross_weight_g"), (L, W, H, gw)):
        if value is not None:
            facts[key] = fact(value, "current_package", "上传表/已核对商品包装资料")
    supplier_attrs, _ = to_attributes({"facts": facts}, {"properties": props}, mk, lang)
    fill_missing(a, supplier_attrs)

    
    if "warranty_description" in props:
        a["warranty_description"] = _typed_attr(
            props, "warranty_description", DEFAULT_WARRANTY_DESCRIPTION, mk, lang)

    
    
    
    for name in required:
        if name in a or name in NEVER_FILL or name not in props:
            continue
        if name in PROVEN_FACT_ATTRS:
            continue
        if name in learned:
            a[name] = learned[name]; continue
        
        
        
        if name in ("brand", "manufacturer"):
            b = shop_brand_fallback(engine, row.get("shop_id"), product_type)
            if b:
                a[name] = _typed_attr(props, name, b, mk, lang); continue
        pk = pats.get(f"{name}[].value")
        if isinstance(pk, dict) and "value" in pk:
            a[name] = _e(pk["value"], mk); continue
        nested = from_patterns(pats, props, name, mk, lang)   
        if nested:
            a[name] = nested; continue
        se = _single_enum(props, name, mk, lang)
        if se:
            a[name] = se
    return a
