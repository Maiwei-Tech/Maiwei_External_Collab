"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import os
import re
import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine


TABLE_RUNS = "ai_sourcing_runs"
TABLE_KEYWORDS = "ai_sourcing_keywords"
TABLE_PRODUCTS = "ai_sourcing_products"
TABLE_SUPPLIERS = "ai_sourcing_suppliers"
TABLE_BUNDLES = "ai_sourcing_bundles"

HIGH_TRAFFIC_RANK_CUTOFF = 50
MIN_PRODUCT_PROFILE_SCORE = 45.0



ELECTRIC_TERMS = {
    "adapter", "air fryer", "appliance", "battery", "blender", "bluetooth", "charger",
    "cable organiser", "cable organizer", "computer", "console", "controller", "cordless",
    "door sensor", "earbuds", "electric", "electronic", "electronics", "gadget",
    "fan heater", "game console", "gaming console", "gps", "hdmi", "headphone",
    "headphones", "kettle", "lamp", "led", "light", "night light", "phone", "plug",
    "power", "rechargeable", "sensor", "smart home", "small appliance", "toaster",
    "usb", "vacuum", "voltage", "wifi", "wii", "wireless", "带电", "电池", "电动",
}

LIQUID_TERMS = {
    "body wash", "conditioner", "cosmetic", "cream", "essential oil", "gel", "hand soap",
    "lipstick", "liquid", "lotion", "makeup", "perfume", "serum", "shampoo", "spray",
    "aftershave", "cologne", "eau de parfum", "eau de toilette", "elixir", "fragrance",
    "manicure", "nail gel", "nail polish", "parfum", "pedicure", "polish", "salon",
    "uv gel", "bath bomb", "bath set", "hamper", "pamper", "self care", "spa bath",
    "液体", "喷雾", "香水",
}

IP_TOY_TERMS = {
    "building blocks", "doll", "kids toy", "puzzle", "remote control car", "toddler toy",
    "dollhouse", "fidget", "miniature furniture", "micro landscape", "mochi",
    "pop it", "sensory toy", "slime", "squeeze toy",
    "squishies", "squishy", "stress ball", "捏捏乐",
}

OTHER_AUDIT_CATEGORY_TERMS = {
    "ear plugs", "face mask", "gloves", "goggles", "helmet", "mask", "protective",
    "safety",
    "baking mold", "cutlery", "food bag", "food container", "lunch box", "paper cup",
    "paper plate", "straw", "tableware", "water bottle",
    "bandage", "blood pressure", "first aid", "medical", "physiotherapy", "thermometer",
    "bracelet", "brooch", "earrings", "fashion ring", "finger ring", "hair clip",
    "jewellery", "jewelry", "necklace",
    "creatine", "protein powder", "supplement", "vitamin",
    "baby wipes", "cat food", "coffee machine", "coffee machines", "dog food",
    "pet food", "wet wipes",
    "air conditioner", "air conditioning", "air conditioning unit",
    "cleaner", "cleaning gel", "cleaning liquid", "cleaning spray", "cleaning tablet",
    "cleaning tablets", "detergent", "dishwasher", "dishwasher tablet",
    "dishwasher tablets", "dishwashing", "dishwashing tablet", "dishwashing tablets",
    "laundry detergent", "washing machine cleaner",
    "album", "blu ray", "book", "books", "cd", "dvd", "episode", "episodes",
    "hardcover", "kindle", "novel", "paperback", "soundtrack",
    "amazon gift card", "gift card",
    "dental care", "oral care", "oral irrigator", "teeth", "water flosser",
    "bonsai", "cactus", "mini succulent", "plant kit", "succulent", "succulents",
    "terrarium",
    "exercise band", "exercise bands", "fitness", "gym", "resistance band",
    "resistance bands", "workout", "weight loss", "yoga",
    "drive metal", "metal over drive", "router", "walkie talkie",
}
AUDIT_CATEGORY_TERMS = ELECTRIC_TERMS | LIQUID_TERMS | IP_TOY_TERMS | OTHER_AUDIT_CATEGORY_TERMS

BRAND_TERMS = {
    "adidas", "anker", "apple", "barbie", "cartier", "chanel", "crocs", "dior", "disney",
    "calvin klein", "dyson", "fairy", "finish", "gucci", "hello kitty", "jellycat",
    "lego", "louis vuitton", "marvel",
    "minecraft", "new balance", "nike", "oral b", "oral-b", "pandora", "philips", "pokemon", "puma", "reebok",
    "samsung", "sanrio", "sony", "squishmallow", "squishmallows", "stanley",
    "the north face", "under armour", "vileda", "xiaomi",
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_PROFILE_STOP_TOKENS = {
    "a", "an", "and", "as", "at", "by", "for", "from", "in", "into", "is", "it", "of",
    "on", "or", "our", "the", "this", "to", "with", "your",
    "pack", "packs", "piece", "pieces", "pcs", "pc", "set", "sets", "new", "item",
    "product", "products", "amazon", "listing",
    "accessory", "accessories",
    "dispimg", "id",
    "damen", "geburtstag", "geburtstagskrone", "ros", "scharpe", "sch", "und",
    "creation", "handle", "mount", "surface", "texture", "wooden",
}
_GENERIC_ONLY_SEED_TOKENS = {
    "anniversary", "awesome", "birthday", "boy", "boys", "classic", "daily",
    "daughter", "dad", "father", "gift", "gifts", "girl",
    "girls", "happy", "holiday", "men", "mother", "mum", "party", "sister", "teenage",
    "since", "thank", "thanks", "wear", "wife", "woman", "women",
    "accessory", "commercial", "diy", "general", "replacement", "small", "summer",
    "creation", "handle", "mount", "surface", "texture",
}

_GENERIC_PROFILE_CATEGORIES = {
    "", "-", "其他类产品", "常规产品", "常规类产品", "待获取竞品分类",
}


@dataclass
class SourcingConfig:
    country: str = "GB"
    source_keyword_limit: int = 5000
    keyword_limit: int = 1000
    amazon_product_limit: int = 500
    supplier_limit: int = 5
    detail_limit: int = 5
    reference_date: Optional[date] = None
    fx_rate: float = 9.0
    min_margin_pct: float = 20.0
    ai_review_limit: int = 20
    target_product_count: int = 500
    opportunity_terms_limit: int = 300
    supplier_lookup_product_limit: int = 500
    min_competitor_price_gbp: float = 8.99
    max_competitor_price_gbp: float = 20.0
    min_monthly_sales: int = 30
    max_listing_age_days: int = 365
    max_rank_position: int = 2000
    enrich_competitor_details: bool = False


@dataclass
class CompanyProductExample:
    sku: str
    product_name: str
    category_name: str = ""
    product_type: str = ""
    search_terms: str = ""
    supplier_name: str = ""
    cost_rmb: Optional[float] = None
    package_length_cm: Optional[float] = None
    package_width_cm: Optional[float] = None
    package_height_cm: Optional[float] = None
    gross_weight_kg: Optional[float] = None
    tokens: set[str] = field(default_factory=set)


@dataclass
class CompanyProductProfile:
    examples: List[CompanyProductExample] = field(default_factory=list)
    category_terms: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class SupplierCandidate:
    rank_position: int
    offer_id: str
    title: str
    supplier_name: str
    price_low_rmb: Optional[float]
    price_high_rmb: Optional[float]
    avg_price_rmb: Optional[float]
    detail_url: str = ""
    image_url: str = ""
    sales_90d: Optional[float] = None
    moq: Optional[float] = None
    score: str = ""
    dimensions_cm: Optional[Dict[str, Any]] = None
    weight_kg: Optional[float] = None
    raw_detail: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ProductCandidate:
    rank_position: int
    asin: str
    title: str
    price: Optional[float]
    price_text: str = ""
    currency: str = ""
    image_url: str = ""
    rating: Any = None
    num_ratings: Any = None
    sales_volume: str = ""
    monthly_sales: Optional[int] = None
    is_fba: bool = False
    parent_asin: str = ""
    first_available_date: str = ""
    listing_age_days: Optional[int] = None
    qualification_tags: List[str] = field(default_factory=list)
    product_url: str = ""
    best_sellers_rank: List[Dict[str, Any]] = field(default_factory=list)
    suppliers: List[SupplierCandidate] = field(default_factory=list)
    estimated_margin_pct: Optional[float] = None
    margin_pass: bool = False
    profile_fit_score: Optional[float] = None
    profile_fit_reason: str = ""
    matched_internal_skus: List[str] = field(default_factory=list)
    ai_review_score: Optional[float] = None
    ai_review_decision: str = ""
    ai_review_reason: str = ""


@dataclass
class KeywordCandidate:
    keyword: str
    rank: Optional[int] = None
    click_share: Optional[float] = None
    conversion_share: Optional[float] = None
    top_asin: str = ""
    top_item: str = ""
    company_match_score: Optional[float] = None
    company_fit_reason: str = ""
    matched_internal_skus: List[str] = field(default_factory=list)
    products: List[ProductCandidate] = field(default_factory=list)


@dataclass
class BundleCandidate:
    keyword: str
    product_a_asin: str
    product_b_asin: str
    bundle_title: str
    country_code: str
    country_fit_reason: str
    bundle_reason: str
    price_total: Optional[float]
    supplier_cost_total: Optional[float]
    estimated_margin_pct: Optional[float]
    margin_pass: bool
    is_bundle: bool = True
    profile_fit_reason: str = ""
    matched_internal_skus: List[str] = field(default_factory=list)


@dataclass
class WeeklySourcingResult:
    country: str
    week_start: str
    week_end: str
    keywords: List[KeywordCandidate]
    bundles: List[BundleCandidate]


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def select_previous_aba_week(reference_date: date, weeks: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    """Pick the latest ABA week whose end date is before the reference date."""
    candidates: List[Tuple[date, Dict[str, str]]] = []
    for row in weeks or []:
        end = _parse_date(row.get("end"))
        start = _parse_date(row.get("start"))
        if not end or not start:
            continue
        if end < reference_date:
            candidates.append((end, {"start": start.isoformat(), "end": end.isoformat()}))
    if not candidates:
        raise RuntimeError("未找到已完成的 ABA 周数据")
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _num(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r"[^\d.]", "", str(value))
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else None, ensure_ascii=False, default=str)


def _json_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        parsed = json.loads(str(value))
    except Exception:
        return []
    return parsed if isinstance(parsed, list) else []


def _aba_term_text(row: Dict[str, Any]) -> str:
    return str(row.get("term") or row.get("keyword") or "").strip()


def _normalized_keyword(value: str) -> str:
    return " ".join(_TOKEN_RE.findall((value or "").lower()))


def _stem_token(token: str) -> str:
    token = (token or "").lower().strip()
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(("ches", "shes", "xes")):
        return token[:-2]
    if len(token) > 3 and token.endswith("s"):
        return token[:-1]
    return token


def _tokens(text_value: str) -> set[str]:
    out: set[str] = set()
    for token in _TOKEN_RE.findall((text_value or "").lower()):
        token = _stem_token(token)
        if re.fullmatch(r"[a-f0-9]{12,}", token):
            continue
        if len(token) < 2 or token in _PROFILE_STOP_TOKENS:
            continue
        out.add(token)
    return out


def _clean_profile_category(value: str) -> str:
    text_value = str(value or "").strip()
    if not text_value or text_value in _GENERIC_PROFILE_CATEGORIES:
        return ""
    lowered = text_value.lower()
    if "dispimg" in lowered or lowered.startswith("="):
        return ""
    return text_value


def _first_text(row: Dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _weight_kg(value: Any) -> Optional[float]:
    weight = _num(value)
    if weight is None:
        return None
    if weight > 10:
        return round(weight / 1000, 3)
    return weight


def _profile_match_text(example: CompanyProductExample) -> str:
    return " ".join([
        example.product_name,
        example.category_name,
        example.product_type,
        example.search_terms,
        example.supplier_name,
    ]).strip()


def _category_text(example: CompanyProductExample) -> str:
    return " ".join([
        example.category_name,
        example.product_type,
    ]).strip()


def build_company_profile_from_rows(rows: Iterable[Dict[str, Any]], *, limit: int = 500) -> CompanyProductProfile:
    """Build a lightweight runtime profile from existing listing/productList rows."""
    examples: List[CompanyProductExample] = []
    category_groups: Dict[str, Dict[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        sku = _first_text(row, "sku", "seller_sku", "source_sku")
        product_name = _first_text(row, "product_name", "productName", "fs_product_name", "pl_product_name", "title")
        category_name = _clean_profile_category(
            _first_text(row, "category_name", "categoryName", "competitor_category", "category", "category_path")
        )
        product_type = _first_text(row, "product_type", "productType", "amazon_product_type")
        final_title = _first_text(row, "final_title", "seo_title")
        search_terms = " ".join(filter(None, [
            final_title,
            _first_text(row, "final_bullets"),
            _first_text(row, "search_terms", "searchTerms", "generic_keyword"),
        ]))
        if not sku or not (product_name or category_name or search_terms):
            continue
        supplier_name = _first_text(row, "supplier_name", "supplierName")
        example = CompanyProductExample(
            sku=sku,
            product_name=product_name,
            category_name=category_name,
            product_type=product_type,
            search_terms=search_terms,
            supplier_name=supplier_name,
            cost_rmb=_num(row.get("purchase_cost") or row.get("cg_price") or row.get("cost_rmb")),
            package_length_cm=_num(row.get("package_length") or row.get("cg_package_length") or row.get("length_cm")),
            package_width_cm=_num(row.get("package_width") or row.get("cg_package_width") or row.get("width_cm")),
            package_height_cm=_num(row.get("package_height") or row.get("cg_package_height") or row.get("height_cm")),
            gross_weight_kg=_weight_kg(row.get("gross_weight") or row.get("cg_product_gross_weight") or row.get("weight_kg")),
        )
        example.tokens = _tokens(_profile_match_text(example))
        if not example.tokens:
            continue
        examples.append(example)
        category_tokens = _tokens(_category_text(example))
        if category_tokens:
            key = " ".join(sorted(category_tokens))
            group = category_groups.setdefault(key, {
                "tokens": category_tokens,
                "category": category_name or product_type,
                "skus": [],
                "count": 0,
            })
            group["count"] += 1
            if sku not in group["skus"]:
                group["skus"].append(sku)
        if len(examples) >= max(1, int(limit or 500)):
            break
    category_terms = sorted(
        category_groups.values(),
        key=lambda item: (int(item.get("count") or 0), len(item.get("tokens") or [])),
        reverse=True,
    )
    return CompanyProductProfile(examples=examples, category_terms=category_terms[:60])


def _profile_match(value: str, profile: Optional[CompanyProductProfile], *, max_matches: int = 3) -> Tuple[float, List[str], str]:
    if not profile or not profile.examples:
        return 0.0, [], ""
    query_tokens = _tokens(value)
    if not query_tokens:
        return 0.0, [], ""
    scored: List[Tuple[float, CompanyProductExample, set[str]]] = []
    normalized_value = f" {_normalized_keyword(value)} "
    for example in profile.examples:
        if not example.tokens:
            continue
        overlap = query_tokens & example.tokens
        if len(overlap) < 2:
            continue
        coverage = len(overlap) / max(1, min(len(query_tokens), len(example.tokens)))
        phrase_bonus = 10.0 if f" {_normalized_keyword(example.product_name)} " in normalized_value else 0.0
        title_tokens = _tokens(example.product_name)
        title_bonus = 10.0 if query_tokens and query_tokens <= title_tokens else 0.0
        score = min(100.0, coverage * 90.0 + phrase_bonus + title_bonus)
        scored.append((round(score, 2), example, overlap))
    if not scored:
        return 0.0, [], ""
    scored.sort(key=lambda item: (item[0], len(item[2])), reverse=True)
    picked = scored[:max_matches]
    skus = [item[1].sku for item in picked]
    top_score, top_example, top_overlap = picked[0]
    overlap_text = " / ".join(sorted(top_overlap)[:6])
    reason = f"参考内部SKU {top_example.sku}: {top_example.product_name or top_example.category_name}; 命中词 {overlap_text}"
    return top_score, skus, reason


def _category_profile_match(value: str, profile: Optional[CompanyProductProfile], *, max_matches: int = 3) -> Tuple[float, List[str], str]:
    if not profile or not profile.category_terms:
        return 0.0, [], ""
    query_tokens = _tokens(value)
    if not query_tokens:
        return 0.0, [], ""
    scored: List[Tuple[float, Dict[str, Any], set[str]]] = []
    for group in profile.category_terms:
        category_tokens = group.get("tokens") or set()
        if not isinstance(category_tokens, set):
            category_tokens = set(category_tokens)
        overlap = query_tokens & category_tokens
        if not overlap:
            continue
        coverage = len(overlap) / max(1, min(len(query_tokens), len(category_tokens)))
        score = min(95.0, coverage * 100.0 + min(12.0, float(group.get("count") or 1) * 2.0))
        scored.append((round(score, 2), group, overlap))
    if not scored:
        return 0.0, [], ""
    scored.sort(key=lambda item: (item[0], int(item[1].get("count") or 0), len(item[2])), reverse=True)
    picked = scored[:max_matches]
    top_score, top_group, top_overlap = picked[0]
    skus: List[str] = []
    for _, group, _ in picked:
        for sku in group.get("skus") or []:
            if sku not in skus:
                skus.append(str(sku))
            if len(skus) >= max_matches:
                break
    overlap_text = " / ".join(sorted(top_overlap)[:6])
    category = str(top_group.get("category") or "").strip()
    reason = f"常开类目 {category or '公司历史类目'}; 命中类目词 {overlap_text}"
    return top_score, skus, reason


def _company_profile_match(value: str, profile: Optional[CompanyProductProfile], *, max_matches: int = 3) -> Tuple[float, List[str], str]:
    category_score, category_skus, category_reason = _category_profile_match(
        value, profile, max_matches=max_matches
    )
    product_score, product_skus, product_reason = _profile_match(
        value, profile, max_matches=max_matches
    )
    if category_score >= product_score and category_score > 0:
        skus = list(category_skus or product_skus)
        if product_skus:
            for sku in product_skus:
                if sku not in skus and len(skus) < max_matches:
                    skus.append(sku)
        return category_score, skus, category_reason
    if product_reason and category_reason:
        return product_score, product_skus, f"{product_reason}; {category_reason}"
    return product_score, product_skus, product_reason


def load_company_product_profile(engine: Engine, *, limit: int = 500) -> CompanyProductProfile:
    sql = text("""
        SELECT
          m.sku,
          COALESCE(NULLIF(m.product_name, ''), NULLIF(p.product_name, '')) AS product_name,
          COALESCE(NULLIF(m.competitor_category, ''), NULLIF(m.category_name, ''), NULLIF(p.category_name, '')) AS category_name,
          CONCAT_WS(' ', NULLIF(m.final_title, ''), NULLIF(m.search_terms, '')) AS search_terms,
          COALESCE(NULLIF(m.supplier_name, ''), NULLIF(p.supplier_name, '')) AS supplier_name,
          COALESCE(m.purchase_cost, m.cg_price, p.cg_price) AS purchase_cost,
          COALESCE(m.package_length, p.cg_package_length) AS package_length,
          COALESCE(m.package_width, p.cg_package_width) AS package_width,
          COALESCE(m.package_height, p.cg_package_height) AS package_height,
          COALESCE(m.gross_weight, p.cg_product_gross_weight) AS gross_weight
        FROM listing_product_master m
        -- ★ 带 lingxing_product_id 消歧:productList 同一个 SKU 可能有多行,只按 sku
        --   join 会取到 id 最小的旧行 —— 这里取的是成本/尺寸/重量,取错行=选品测算用错数。
        --   ★ 这还是个 LIMIT 查询,重复行会挤占名额。来由见 listing.queries._product_sku_join。
        LEFT JOIN productList p
          ON p.sku = m.sku COLLATE utf8mb4_0900_ai_ci
         AND p.id = (SELECT MAX(p_dedup.id) FROM productList p_dedup
                      WHERE p_dedup.sku = m.sku COLLATE utf8mb4_0900_ai_ci)
        WHERE m.sku IS NOT NULL
          AND TRIM(m.sku) <> ''
          AND COALESCE(NULLIF(m.product_name, ''), NULLIF(p.product_name, ''), NULLIF(m.search_terms, ''), NULLIF(m.final_title, '')) IS NOT NULL
        ORDER BY (m.competitor_category IS NULL OR TRIM(m.competitor_category) = '') ASC,
                 COALESCE(m.updated_at, m.created_at) DESC
        LIMIT :limit
    """)
    try:
        with engine.connect() as conn:
            rows = conn.execute(sql, {"limit": max(1, min(limit, 2000))}).mappings().all()
    except Exception:
        rows = []
    return build_company_profile_from_rows([dict(row) for row in rows], limit=limit)


def _has_listed_term(keyword: str, terms: Iterable[str]) -> bool:
    raw = (keyword or "").lower()
    normalized = _normalized_keyword(keyword)
    token_set = set(normalized.split()) if normalized else set()
    padded = f" {normalized} "
    for term in terms:
        raw_term = str(term or "").lower().strip()
        if raw_term and any(ord(ch) > 127 for ch in raw_term) and raw_term in raw:
            return True
        needle = _normalized_keyword(term)
        if not needle:
            continue
        if " " in needle:
            if f" {needle} " in padded:
                return True
        elif needle in token_set:
            return True
    return False


def candidate_risk_rejection_reason(text_value: str) -> Optional[str]:
    if _has_listed_term(text_value, BRAND_TERMS):
        return "brand"
    if _has_listed_term(text_value, LIQUID_TERMS):
        return "liquid"
    if _has_listed_term(text_value, ELECTRIC_TERMS):
        return "electric"
    if _has_listed_term(text_value, IP_TOY_TERMS):
        return "ip_toy"
    if _has_listed_term(text_value, OTHER_AUDIT_CATEGORY_TERMS):
        return "audit_category"
    return None


def reject_aba_term_reason(row: Dict[str, Any]) -> Optional[str]:
    keyword = _aba_term_text(row)
    if not keyword:
        return "empty"
    rank = _num(row.get("rank") or row.get("searchFrequencyRank") or row.get("search_frequency_rank"))
    if rank is not None and rank <= HIGH_TRAFFIC_RANK_CUTOFF:
        return "high_traffic"
    risk = candidate_risk_rejection_reason(keyword)
    if risk == "brand":
        return "brand"
    if risk:
        return "audit_category"
    tokens = _tokens(keyword)
    if tokens:
        generic_count = len(tokens & _GENERIC_ONLY_SEED_TOKENS)
        if tokens <= _GENERIC_ONLY_SEED_TOKENS or generic_count >= max(2, len(tokens) - 1):
            return "generic"
    return None


def clean_aba_terms(
    terms: Iterable[Dict[str, Any]],
    *,
    keyword_limit: int = 100,
    company_profile: Optional[CompanyProductProfile] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    cleaned: List[Dict[str, Any]] = []
    rejected: List[Dict[str, str]] = []
    seen: set[str] = set()
    limit = max(1, int(keyword_limit or 100))
    for row in terms or []:
        if not isinstance(row, dict):
            continue
        keyword = _aba_term_text(row)
        reason = reject_aba_term_reason(row)
        norm = _normalized_keyword(keyword)
        if not reason and norm in seen:
            reason = "duplicate"
        match_score = 0.0
        matched_skus: List[str] = []
        fit_reason = ""
        if not reason and company_profile and company_profile.examples:
            match_score, matched_skus, fit_reason = _company_profile_match(keyword, company_profile)
        if reason:
            rejected.append({"term": keyword, "reason": reason})
            continue
        seen.add(norm)
        item = dict(row)
        item["company_match_score"] = match_score
        if matched_skus:
            item["matched_internal_skus"] = matched_skus
            item["company_fit_reason"] = fit_reason
        cleaned.append(item)
    if company_profile and company_profile.examples:
        cleaned.sort(key=lambda item: -float(item.get("company_match_score") or 0))
    return cleaned[:limit], rejected


def _ordered_profile_tokens(text_value: str) -> List[str]:
    if "dispimg" in (text_value or "").lower():
        return []
    tokens: List[str] = []
    for token in _TOKEN_RE.findall((text_value or "").lower()):
        token = _stem_token(token)
        if any(ch.isdigit() for ch in token):
            continue
        half = len(token) // 2
        if len(token) >= 6 and len(token) % 2 == 0 and token[:half] == token[half:]:
            continue
        if len(token) < 2 or token in _PROFILE_STOP_TOKENS:
            continue
        tokens.append(token)
    return tokens


def _profile_seed_phrases(text_value: str) -> List[str]:
    tokens = _ordered_profile_tokens(text_value)
    phrases: List[str] = []
    seen: set[str] = set()
    for size in (4, 3, 2):
        if len(tokens) < size:
            continue
        for idx in range(0, len(tokens) - size + 1):
            phrase_tokens = tokens[idx: idx + size]
            if len(set(phrase_tokens)) != len(phrase_tokens):
                continue
            generic_count = len(set(phrase_tokens) & _GENERIC_ONLY_SEED_TOKENS)
            if set(phrase_tokens) <= _GENERIC_ONLY_SEED_TOKENS:
                continue
            if generic_count >= max(2, len(phrase_tokens) - 1):
                continue
            phrase = " ".join(phrase_tokens)
            if phrase in seen:
                continue
            seen.add(phrase)
            phrases.append(phrase)
    return phrases


def build_company_profile_seed_terms(
    profile: Optional[CompanyProductProfile],
    *,
    keyword_limit: int = 100,
) -> List[Dict[str, Any]]:
    """Create Amazon-searchable seed keywords from our own listing category/product profile."""
    if not profile or not profile.examples:
        return []
    candidates: Dict[str, Dict[str, Any]] = {}
    seed_order = 0
    for example in profile.examples:
        source_texts = [
            example.product_name,
            " ".join([example.category_name, example.product_type, example.product_name]).strip(),
            example.category_name,
        ]
        for source_text in source_texts:
            for phrase in _profile_seed_phrases(source_text):
                norm = _normalized_keyword(phrase)
                if not norm or candidate_risk_rejection_reason(phrase):
                    continue
                score, matched_skus, fit_reason = _company_profile_match(phrase, profile)
                if score < MIN_PRODUCT_PROFILE_SCORE or not matched_skus:
                    continue
                item = {
                    "term": phrase,
                    "rank": None,
                    "clickShare": None,
                    "conversionShare": None,
                    "topAsin": "",
                    "topItem": "",
                    "company_match_score": score,
                    "matched_internal_skus": matched_skus,
                    "company_fit_reason": fit_reason,
                    "source": "company_profile",
                    "_seed_order": seed_order,
                }
                seed_order += 1
                existing = candidates.get(norm)
                if not existing or score > float(existing.get("company_match_score") or 0):
                    candidates[norm] = item
    terms = list(candidates.values())
    terms.sort(key=lambda item: (-float(item.get("company_match_score") or 0), int(item.get("_seed_order") or 0)))
    limit = max(1, int(keyword_limit or 100))
    picked: List[Dict[str, Any]] = []
    sku_counts: Dict[str, int] = {}
    per_sku_limit = max(3, min(8, int(limit ** 0.5)))
    for item in terms:
        skus = list(item.get("matched_internal_skus") or [])
        primary_sku = str(skus[0]) if skus else ""
        if primary_sku:
            count = sku_counts.get(primary_sku, 0)
            if count >= per_sku_limit:
                continue
            sku_counts[primary_sku] = count + 1
        picked.append(item)
        if len(picked) >= limit:
            break
    for item in terms:
        item.pop("_seed_order", None)
    return picked


def _row_lookup(row: Dict[str, Any], *keys: str) -> str:
    if not row:
        return ""
    normalized: Dict[str, Any] = {}
    for key, value in row.items():
        norm = re.sub(r"[\s_\-]+", "", str(key or "").strip().lower())
        normalized[norm] = value
    for key in keys:
        direct = row.get(key)
        if direct is not None and str(direct).strip():
            return str(direct).strip()
        norm = re.sub(r"[\s_\-]+", "", str(key or "").strip().lower())
        value = normalized.get(norm)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _country_file_match(path: Path, country: str) -> bool:
    name = path.stem.lower()
    country = (country or "GB").lower()
    aliases = {country}
    if country == "gb":
        aliases.update({"uk", "unitedkingdom", "united_kingdom"})
    return not any(code in name for code in ("us", "de", "fr", "it", "es", "ca", "au", "uk", "gb")) or any(a in name for a in aliases)


def _read_opportunity_csv(path: Path) -> List[Dict[str, Any]]:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with path.open("r", encoding=encoding, newline="") as fh:
                return [dict(row) for row in csv.DictReader(fh) if row]
        except UnicodeDecodeError:
            continue
    return []


def _read_opportunity_xlsx(path: Path) -> List[Dict[str, Any]]:
    try:
        from openpyxl import load_workbook
    except Exception:
        return []
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
    except Exception:
        return []
    if not rows:
        return []
    headers = [str(v or "").strip() for v in rows[0]]
    out: List[Dict[str, Any]] = []
    for values in rows[1:]:
        row = {headers[idx]: values[idx] for idx in range(min(len(headers), len(values))) if headers[idx]}
        if row:
            out.append(row)
    return out


def load_opportunity_explorer_terms(
    root: Optional[Any] = None,
    *,
    country: str = "GB",
    limit: int = 300,
) -> List[Dict[str, Any]]:
    """Read Amazon Opportunity Explorer exports from CSV/XLSX files."""
    raw_root = root or os.environ.get("LISTING_OPPORTUNITY_EXPLORER_DIR")
    base = Path(raw_root) if raw_root else Path(__file__).resolve().parents[1] / "data" / "opportunity_explorer"
    if not base.exists():
        return []
    files = [base] if base.is_file() else sorted([
        p for p in base.iterdir()
        if p.suffix.lower() in (".csv", ".xlsx", ".xlsm") and _country_file_match(p, country)
    ])
    rows: List[Dict[str, Any]] = []
    for path in files:
        if path.suffix.lower() == ".csv":
            rows.extend(_read_opportunity_csv(path))
        elif path.suffix.lower() in (".xlsx", ".xlsm"):
            rows.extend(_read_opportunity_xlsx(path))
        if len(rows) >= max(1, int(limit or 300)):
            break
    return rows[: max(1, int(limit or 300))]


def build_opportunity_explorer_seed_terms(
    rows: Iterable[Dict[str, Any]],
    *,
    company_profile: Optional[CompanyProductProfile] = None,
    keyword_limit: int = 100,
) -> List[Dict[str, Any]]:
    terms: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        term = _row_lookup(
            row,
            "Search Query", "Search Term", "Customer Need", "Niche", "Opportunity",
            "Keyword", "关键词", "搜索词", "细分市场", "客户需求",
        )
        category = _row_lookup(row, "Category", "Subcategory", "类目", "品类", "细分品类")
        if not term:
            continue
        norm = _normalized_keyword(term)
        if not norm or norm in seen or candidate_risk_rejection_reason(f"{term} {category}"):
            continue
        score, matched_skus, fit_reason = _company_profile_match(f"{term} {category}", company_profile)
        if company_profile and company_profile.examples and (score < MIN_PRODUCT_PROFILE_SCORE or not matched_skus):
            continue
        seen.add(norm)
        opportunity_score = _num(_row_lookup(row, "Opportunity Score", "机会分", "Score", "得分"))
        terms.append({
            "term": term,
            "rank": None,
            "clickShare": None,
            "conversionShare": None,
            "topAsin": "",
            "topItem": category,
            "company_match_score": score,
            "matched_internal_skus": matched_skus,
            "company_fit_reason": fit_reason or "来自 Amazon 商机探测器导出，且命中公司货盘画像",
            "opportunity_score": opportunity_score,
            "source": "opportunity_explorer",
        })
        if len(terms) >= max(1, int(keyword_limit or 100)):
            break
    terms.sort(key=lambda item: (-float(item.get("company_match_score") or 0), -float(item.get("opportunity_score") or 0)))
    return terms


def merge_keyword_terms_with_profile_seeds(
    aba_terms: Iterable[Dict[str, Any]],
    profile_terms: Iterable[Dict[str, Any]],
    *,
    keyword_limit: int = 100,
) -> List[Dict[str, Any]]:
    limit = max(1, int(keyword_limit or 100))
    seen: set[str] = set()
    merged: List[Dict[str, Any]] = []

    def add_rows(rows: Iterable[Dict[str, Any]]) -> None:
        for row in rows or []:
            keyword = _aba_term_text(row)
            norm = _normalized_keyword(keyword)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            merged.append(row)
            if len(merged) >= limit:
                return

    aba_rows = list(aba_terms or [])
    matched_aba = [row for row in aba_rows if float(row.get("company_match_score") or 0) > 0]
    unmatched_aba = [row for row in aba_rows if float(row.get("company_match_score") or 0) <= 0]
    add_rows(profile_terms)
    if len(merged) < limit:
        add_rows(matched_aba)
    if len(merged) < limit:
        add_rows(unmatched_aba)
    return merged


def _supplier_name(row: Dict[str, Any]) -> str:
    for key in ("supplierName", "supplier_name", "companyName", "company_name", "sellerName"):
        val = row.get(key)
        if val:
            return str(val).strip()
    raw = row.get("rawDetail")
    if isinstance(raw, dict):
        for node_key in ("supplier", "company", "seller", "shop"):
            node = raw.get(node_key)
            if isinstance(node, dict):
                for key in ("companyName", "name", "supplierName", "shopName"):
                    if node.get(key):
                        return str(node[key]).strip()
    return ""


def _normalize_supplier(row: Dict[str, Any], rank: int) -> SupplierCandidate:
    low = _num(row.get("price"))
    high = _num(row.get("highPrice")) or low
    avg = None
    if low is not None and high is not None:
        avg = round((low + high) / 2, 2)
    else:
        avg = low or high
    return SupplierCandidate(
        rank_position=rank,
        offer_id=str(row.get("itemId") or row.get("offerId") or ""),
        title=str(row.get("title") or ""),
        supplier_name=_supplier_name(row),
        price_low_rmb=low,
        price_high_rmb=high,
        avg_price_rmb=avg,
        detail_url=str(row.get("url") or row.get("detailUrl") or ""),
        image_url=str(row.get("image") or row.get("imageUrl") or ""),
        sales_90d=_num(row.get("sales")),
        moq=_num(row.get("moq")),
        score=str(row.get("score") or ""),
        dimensions_cm=row.get("dimensionsCm"),
        weight_kg=_num(row.get("weightKg")),
        raw_detail=row.get("rawDetail") if isinstance(row.get("rawDetail"), dict) else {},
    )


def estimate_uk_margin_pct(
    *,
    sell_price_gbp: Optional[float],
    purchase_cost_rmb: Optional[float],
    fx_rate: float = 9.0,
    weight_kg: Optional[float] = None,
) -> Optional[float]:
    """Conservative UK margin estimate used for sourcing triage."""
    if not sell_price_gbp or sell_price_gbp <= 0 or purchase_cost_rmb is None:
        return None
    commission = sell_price_gbp * 0.15
    vat = sell_price_gbp * 0.17
    fba_fee = 1.73 if sell_price_gbp < 9.99 else 2.10
    chargeable_weight = max(float(weight_kg or 0.08), 0.03)
    first_leg_rmb = chargeable_weight * 50 * 1.1
    total_cost_rmb = float(purchase_cost_rmb) + 1.0 + 2.0 + first_leg_rmb
    net_local = sell_price_gbp - commission - vat - fba_fee
    profit_rmb = net_local * fx_rate - total_cost_rmb
    profit_local = profit_rmb / fx_rate
    return round((profit_local / sell_price_gbp) * 100, 2)


def _product_supplier_cost(product: ProductCandidate) -> Optional[float]:
    prices = [s.avg_price_rmb for s in product.suppliers if s.avg_price_rmb is not None]
    return min(prices) if prices else None


def _product_weight(product: ProductCandidate) -> Optional[float]:
    for supplier in product.suppliers:
        if supplier.weight_kg is not None:
            return supplier.weight_kg
    return None


def _bundle_fit_reason(a: ProductCandidate, b: ProductCandidate, country_code: str) -> Optional[Tuple[str, str]]:
    tokens_a = _tokens(a.title)
    tokens_b = _tokens(b.title)
    all_tokens = tokens_a | tokens_b
    pairs = [
        (
            {"soap"},
            ({"bag", "pouch", "saver"}, {"dish", "holder", "tray"}),
            "英国浴室常见香皂收纳场景，皂袋负责起泡和收集碎皂，皂碟负责沥水收纳。",
            "同属香皂使用链路，一个解决洗澡使用，一个解决台面收纳。",
        ),
        (
            {"dog", "pet"},
            ({"lead", "leash", "harness"}, {"poop", "waste", "bag"}),
            "英国宠物遛狗场景强，牵引用品和清洁耗材可自然成套。",
            "同属出门遛狗流程，组合不是随意拼凑。",
        ),
        (
            {"travel"},
            ({"organiser", "organizer", "cube"}, {"toiletry", "bag", "pouch"}),
            "英国短途旅行和度假场景常见，衣物收纳和洗漱收纳可一起购买。",
            "同属旅行打包流程，功能互补。",
        ),
        (
            {"garden", "outdoor"},
            ({"cover", "bag"}, {"clip", "tie", "stake"}),
            "英国庭院用品季节性明显，收纳防护和固定配件可搭配。",
            "同属户外维护场景，配套使用。",
        ),
    ]
    for family, (left, right), country_reason, bundle_reason in pairs:
        if not (family & all_tokens):
            continue
        if (left & tokens_a and right & tokens_b) or (right & tokens_a and left & tokens_b):
            return country_reason, bundle_reason
    return None


def score_bundle_candidates(
    keyword: str,
    products: Sequence[ProductCandidate],
    *,
    country_code: str = "GB",
    fx_rate: float = 9.0,
    min_margin_pct: float = 20.0,
    company_profile: Optional[CompanyProductProfile] = None,
) -> List[BundleCandidate]:
    bundles: List[BundleCandidate] = []
    for idx, a in enumerate(products):
        for b in products[idx + 1:]:
            fit = _bundle_fit_reason(a, b, country_code)
            if fit is None:
                continue
            if not a.price or not b.price:
                continue
            cost_a = _product_supplier_cost(a)
            cost_b = _product_supplier_cost(b)
            if cost_a is None or cost_b is None:
                continue
            price_total = round(float(a.price) + float(b.price), 2)
            cost_total = round(cost_a + cost_b, 2)
            weight_total = (_product_weight(a) or 0.08) + (_product_weight(b) or 0.08)
            margin = estimate_uk_margin_pct(
                sell_price_gbp=price_total,
                purchase_cost_rmb=cost_total,
                fx_rate=fx_rate,
                weight_kg=weight_total,
            )
            if margin is None or margin < min_margin_pct:
                continue
            country_reason, bundle_reason = fit
            profile_score, matched_skus, profile_reason = _company_profile_match(
                f"{keyword} {a.title} {b.title}",
                company_profile,
            )
            if not matched_skus:
                matched_skus = sorted(set(a.matched_internal_skus + b.matched_internal_skus))
            if matched_skus and not profile_reason:
                profile_reason = f"参考内部SKU {' / '.join(matched_skus[:3])}"
            bundles.append(BundleCandidate(
                keyword=keyword,
                product_a_asin=a.asin,
                product_b_asin=b.asin,
                bundle_title=f"{a.title} + {b.title}",
                country_code=country_code,
                country_fit_reason=country_reason,
                bundle_reason=bundle_reason,
                price_total=price_total,
                supplier_cost_total=cost_total,
                estimated_margin_pct=margin,
                margin_pass=True,
                profile_fit_reason=profile_reason,
                matched_internal_skus=matched_skus,
            ))
    return bundles


def _product_profile_text(row: Dict[str, Any]) -> str:
    category_path = row.get("categoryPath") or row.get("category_path") or []
    category_text = " ".join(str(x) for x in category_path) if isinstance(category_path, list) else str(category_path or "")
    return " ".join(filter(None, [
        str(row.get("title") or ""),
        str(row.get("category") or row.get("categoryName") or ""),
        category_text,
        str(row.get("department") or ""),
    ])).strip()


def _product_risk_text(row: Dict[str, Any]) -> str:
    category_path = row.get("categoryPath") or row.get("category_path") or []
    category_text = " ".join(str(x) for x in category_path) if isinstance(category_path, list) else str(category_path or "")
    return " ".join(filter(None, [
        str(row.get("title") or ""),
        str(row.get("brand") or row.get("brandName") or ""),
        str(row.get("manufacturer") or ""),
        str(row.get("category") or row.get("categoryName") or ""),
        category_text,
    ])).strip()


def _truthy(value: Any) -> Optional[bool]:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text_value = str(value).strip().lower()
    if text_value in {"1", "true", "yes", "y", "prime", "fba", "fulfilled by amazon"}:
        return True
    if text_value in {"0", "false", "no", "n", "fbm", "merchant fulfilled"}:
        return False
    return None


def _has_fba_signal(row: Dict[str, Any]) -> bool:
    for key in ("isFba", "is_fba", "isFBA", "isPrime", "is_prime", "prime"):
        if key in row and row.get(key) is not None and row.get(key) != "":
            return True
    for key in ("fulfillment", "fulfillmentChannel", "fulfillment_channel", "delivery", "shipping"):
        if row.get(key):
            return True
    return False


def _is_fba_candidate(row: Dict[str, Any]) -> bool:
    for key in ("isFba", "is_fba", "isFBA", "isPrime", "is_prime", "prime"):
        val = _truthy(row.get(key))
        if val is not None:
            return val
    text_value = " ".join(
        str(row.get(key) or "")
        for key in ("fulfillment", "fulfillmentChannel", "fulfillment_channel", "delivery", "shipping")
    ).lower()
    return "fba" in text_value or "fulfilled by amazon" in text_value or "prime" in text_value


def _fba_status(row: Dict[str, Any]) -> str:
    tags = _json_list(row.get("qualification_tags_json") or row.get("qualification_tags"))
    if "FBA待人工确认" in tags:
        return "unknown"
    if not tags and row.get("run_id") is not None:
        
        has_text_signal = any(row.get(key) for key in (
            "fulfillment", "fulfillmentChannel", "fulfillment_channel", "delivery", "shipping"
        ))
        if not has_text_signal and any(key in row for key in ("isFba", "is_fba", "isFBA", "isPrime", "is_prime", "prime")):
            return "unknown"
    if _is_fba_candidate(row):
        return "fba"
    if _has_fba_signal(row):
        return "not_fba"
    return "unknown"


def _monthly_sales(row: Dict[str, Any]) -> Optional[int]:
    for key in ("monthlySales", "monthly_sales", "salesVolume", "sales_volume"):
        value = row.get(key)
        if value is None or value == "":
            continue
        if isinstance(value, (int, float)):
            return int(value)
        text_value = str(value).lower().replace(",", "")
        match = re.search(r"(\d+(?:\.\d+)?)\s*([km]?)", text_value)
        if not match:
            continue
        amount = float(match.group(1))
        suffix = match.group(2)
        if suffix == "k":
            amount *= 1000
        elif suffix == "m":
            amount *= 1000000
        return int(amount)
    return None


def _lookup_nested_text(row: Dict[str, Any], keys: Sequence[str]) -> str:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    for node_key in ("productInfo", "productDetails", "product_information", "product_details"):
        node = row.get(node_key)
        if not isinstance(node, dict):
            continue
        for key in keys:
            value = node.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
    return ""


def _first_available_text(row: Dict[str, Any]) -> str:
    return _lookup_nested_text(row, (
        "firstAvailableDate", "first_available_date", "dateFirstAvailable", "date_first_available",
        "Date First Available", "First Available", "Available Since",
    ))


def _parse_listing_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value or "").strip()
    if not raw:
        return None
    raw = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", raw, flags=re.I)
    raw = raw.replace(",", " ")
    raw = re.sub(r"\b([A-Za-z]{3,9})\.", r"\1", raw)
    raw = re.sub(r"\s+", " ", raw)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d %B %Y", "%B %d %Y", "%d %b %Y", "%b %d %Y"):
        try:
            return datetime.strptime(raw[:32], fmt).date()
        except ValueError:
            continue
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _listing_age_days(row: Dict[str, Any], reference_date: date) -> Optional[int]:
    stored_age = _num(row.get("listing_age_days") or row.get("listingAgeDays"))
    if stored_age is not None:
        return int(stored_age)
    first_date = _parse_listing_date(_first_available_text(row))
    if first_date is None:
        return None
    return max(0, (reference_date - first_date).days)


def _parent_asin(row: Dict[str, Any]) -> str:
    return str(row.get("parentAsin") or row.get("parent_asin") or row.get("parentASIN") or "").strip().upper()


def _keyword_title_related(keyword: str, title: str) -> bool:
    keyword_tokens = _tokens(keyword)
    title_tokens = _tokens(title)
    if not keyword_tokens or not title_tokens:
        return False
    normalized_keyword = _normalized_keyword(keyword)
    normalized_title = _normalized_keyword(title)
    if normalized_keyword and f" {normalized_keyword} " in f" {normalized_title} ":
        return True
    overlap = keyword_tokens & title_tokens
    required = max(1, (len(keyword_tokens) + 1) // 2)
    return len(overlap) >= required


def _competitor_gate_reason(
    row: Dict[str, Any],
    *,
    keyword: str,
    rank: int,
    config: SourcingConfig,
    reference_date: date,
) -> Optional[str]:
    if rank > int(config.max_rank_position or 20):
        return "rank_too_low"
    price = _num(row.get("price"))
    if price is None or price < float(config.min_competitor_price_gbp) or price > float(config.max_competitor_price_gbp):
        return "price_out_of_range"
    monthly_sales = _monthly_sales(row)
    if monthly_sales is None or monthly_sales <= int(config.min_monthly_sales or 30):
        return "monthly_sales_too_low"
    if _fba_status(row) == "not_fba":
        return "not_fba"
    age_days = _listing_age_days(row, reference_date)
    if age_days is not None and age_days > int(config.max_listing_age_days or 365):
        return "listing_age_too_old"
    if not _keyword_title_related(keyword, str(row.get("title") or "")):
        return "title_not_related"
    return None


def _competitor_gate_tags(row: Dict[str, Any], *, reference_date: date) -> List[str]:
    tags = ["价格合格", "月销合格", "标题相关", "类目匹配"]
    fba_status = _fba_status(row)
    if fba_status == "fba":
        tags.insert(2, "FBA")
    elif fba_status == "unknown":
        tags.insert(2, "FBA待人工确认")
    monthly_sales = _monthly_sales(row)
    age_days = _listing_age_days(row, reference_date)
    age_label_index = 3 if len(tags) > 3 and tags[2] in {"FBA", "FBA待人工确认"} else 2
    if age_days is None:
        tags.insert(age_label_index, "上架时间待人工确认")
    elif age_days > 365:
        tags.insert(age_label_index, "上架超365天")
    else:
        tags.insert(age_label_index, "新品≤365天")
    price = _num(row.get("price"))
    if price is not None:
        tags.append(f"售价 £{price:.2f}")
    if monthly_sales is not None:
        tags.append(f"月销 {monthly_sales}+")
    if age_days is not None:
        tags.append(f"上架 {age_days}天")
    return tags


def _merge_enriched_product(base: Dict[str, Any], enriched: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(enriched, dict) or not enriched:
        return base
    merged = dict(base)
    for key, value in enriched.items():
        if value is not None and value != "" and not merged.get(key):
            merged[key] = value
    return merged


def _enrich_product_if_needed(amazon_client: Any, row: Dict[str, Any], country: str) -> Dict[str, Any]:
    needs = not _parent_asin(row) or not _first_available_text(row) or not _has_fba_signal(row)
    if not needs:
        return row
    method = getattr(amazon_client, "enrich_product", None)
    if not callable(method):
        return row
    try:
        enriched = method(row, country)
    except Exception:
        return row
    return _merge_enriched_product(row, enriched)


def _normalize_product(
    row: Dict[str, Any],
    rank: int,
    suppliers: List[SupplierCandidate],
    config: SourcingConfig,
    *,
    keyword: str = "",
    company_profile: Optional[CompanyProductProfile] = None,
    profile_match: Optional[Tuple[float, List[str], str]] = None,
) -> ProductCandidate:
    price = _num(row.get("price"))
    ref = config.reference_date or date.today()
    parent_asin = _parent_asin(row)
    monthly_sales = _monthly_sales(row)
    age_days = _listing_age_days(row, ref)
    product = ProductCandidate(
        rank_position=rank,
        asin=str(row.get("asin") or ""),
        title=str(row.get("title") or ""),
        price=price,
        price_text=str(row.get("priceText") or ""),
        currency=str(row.get("currency") or "GBP"),
        image_url=str(row.get("image") or ""),
        rating=row.get("rating"),
        num_ratings=row.get("numRatings"),
        sales_volume=str(row.get("salesVolume") or ""),
        monthly_sales=monthly_sales,
        is_fba=_is_fba_candidate(row),
        parent_asin=parent_asin,
        first_available_date=_first_available_text(row),
        listing_age_days=age_days,
        qualification_tags=_competitor_gate_tags(row, reference_date=ref),
        product_url=str(row.get("url") or ""),
        best_sellers_rank=row.get("bestSellersRank") if isinstance(row.get("bestSellersRank"), list) else [],
        suppliers=suppliers,
    )
    best_cost = _product_supplier_cost(product)
    product.estimated_margin_pct = estimate_uk_margin_pct(
        sell_price_gbp=price,
        purchase_cost_rmb=best_cost,
        fx_rate=config.fx_rate,
        weight_kg=_product_weight(product),
    )
    product.margin_pass = product.estimated_margin_pct is not None and product.estimated_margin_pct >= config.min_margin_pct
    if profile_match is None:
        profile_match = _company_profile_match(_product_profile_text(row), company_profile)
    score, skus, reason = profile_match
    if skus and score >= MIN_PRODUCT_PROFILE_SCORE:
        product.profile_fit_score = score
        product.matched_internal_skus = skus
        product.profile_fit_reason = reason
    return product


def _refresh_product_supplier_metrics(product: ProductCandidate, config: SourcingConfig) -> None:
    best_cost = _product_supplier_cost(product)
    product.estimated_margin_pct = estimate_uk_margin_pct(
        sell_price_gbp=product.price,
        purchase_cost_rmb=best_cost,
        fx_rate=config.fx_rate,
        weight_kg=_product_weight(product),
    )
    product.margin_pass = (
        product.estimated_margin_pct is not None
        and product.estimated_margin_pct >= config.min_margin_pct
    )


def _attach_supplier_rows(
    product: ProductCandidate,
    rows: Sequence[Dict[str, Any]],
    config: SourcingConfig,
) -> None:
    product.suppliers = [
        _normalize_supplier(row, rank)
        for rank, row in enumerate(list(rows)[: config.supplier_limit], start=1)
        if isinstance(row, dict)
    ]
    _refresh_product_supplier_metrics(product, config)


def _supplier_lookup_workers() -> int:
    raw = os.environ.get("LISTING_1688_LOOKUP_WORKERS") or "6"
    try:
        return max(1, min(10, int(raw)))
    except Exception:
        return 6


def _sourcing_progress(message: str) -> None:
    if str(os.environ.get("LISTING_AI_SOURCING_PROGRESS") or "").strip() not in {"1", "true", "yes"}:
        return
    print(f"[ai-sourcing] {message}", flush=True)


def _clean_ai_review_decision(value: Any) -> str:
    decision = str(value or "").strip().lower()
    if decision in {"recommend", "hold", "reject"}:
        return decision
    if decision in {"推荐", "建议", "通过", "可做"}:
        return "recommend"
    if decision in {"拒绝", "不建议", "不要", "禁做", "淘汰"}:
        return "reject"
    return "hold"


def _parse_ai_review_payload(text_value: str) -> Dict[str, Any]:
    raw = (text_value or "").strip()
    if not raw:
        return {"decision": "hold", "score": None, "reason": ""}
    match = re.search(r"\{[\s\S]*\}", raw)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return {
                    "decision": _clean_ai_review_decision(parsed.get("decision")),
                    "score": _num(parsed.get("score")),
                    "reason": str(parsed.get("reason") or raw).strip()[:1000],
                }
        except Exception:
            pass
    lowered = raw.lower()
    decision = "hold"
    if "reject" in lowered or "不建议" in raw or "禁做" in raw or "侵权" in raw:
        decision = "reject"
    elif "recommend" in lowered or "推荐" in raw or "可做" in raw:
        decision = "recommend"
    score_match = re.search(r"(?:score|评分)[^\d]{0,8}(\d+(?:\.\d+)?)", raw, re.I)
    score = _num(score_match.group(1)) if score_match else None
    return {"decision": decision, "score": score, "reason": raw[:1000]}


def _supplier_review_summary(product: ProductCandidate) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for supplier in product.suppliers[:3]:
        rows.append({
            "title": supplier.title,
            "supplier": supplier.supplier_name,
            "costRmb": supplier.avg_price_rmb or supplier.price_low_rmb,
            "dimensionsCm": supplier.dimensions_cm,
            "weightKg": supplier.weight_kg,
        })
    return rows


class MiniMaxSourcingReviewer:
    """Second-pass reviewer for weekly sourcing candidates."""

    def __init__(self, *, model: Optional[str] = None, timeout: int = 150) -> None:
        self.model = model or os.environ.get("LISTING_SOURCING_MINIMAX_MODEL") or "MiniMax-M2.7-High"
        self.timeout = timeout

    def review_product(
        self,
        *,
        keyword: str,
        product: ProductCandidate,
        company_profile: Optional[CompanyProductProfile] = None,
    ) -> Dict[str, Any]:
        from listing.services import ai_minimax as aim

        profile_examples = []
        if company_profile:
            for example in company_profile.examples[:8]:
                profile_examples.append({
                    "sku": example.sku,
                    "name": example.product_name,
                    "category": example.category_name,
                    "type": example.product_type,
                    "costRmb": example.cost_rmb,
                })
        payload = {
            "keyword": keyword,
            "amazonProduct": {
                "asin": product.asin,
                "title": product.title,
                "price": product.price,
                "currency": product.currency,
                "rating": product.rating,
                "ratings": product.num_ratings,
                "salesVolume": product.sales_volume,
                "marginPct": product.estimated_margin_pct,
                "companyFitScore": product.profile_fit_score,
                "companyFitReason": product.profile_fit_reason,
                "matchedInternalSkus": product.matched_internal_skus,
            },
            "suppliers1688": _supplier_review_summary(product),
            "companyExamples": profile_examples,
        }
        prompt = (
            "你是公司亚马逊选品审核员。请只输出 JSON,字段为 "
            '{"decision":"recommend|hold|reject","score":0-100,"reason":"中文一句话"}。\n'
            "硬性拒绝: 品牌/名牌/IP/卡通授权,液体/膏体/喷雾,带电/电池/USB/LED/电子电器,"
            "捏捏乐/解压玩具/易侵权玩具,食品接触/医疗/化妆品/PPE/首饰等高审核方向。\n"
            "优先推荐: 与公司已有 listing 类目、供应链、轻小件低成本、无需审核的产品接近。"
            "即使 ABA 流量高,只要与公司货盘不相关或风险大就 reject。"
            f"\n候选数据:\n{json.dumps(payload, ensure_ascii=False, default=str)}"
        )
        result = aim.call_minimax(
            prompt,
            image_urls=[product.image_url] if product.image_url else None,
            model=self.model,
            max_tokens=4096,
            temperature=0.2,
            timeout=self.timeout,
        )
        return _parse_ai_review_payload(result.get("text") or "")


def _default_ai_reviewer(config: SourcingConfig) -> Optional[MiniMaxSourcingReviewer]:
    if int(config.ai_review_limit or 0) <= 0:
        return None
    try:
        from listing.services import ai_minimax as aim
        if not aim.is_configured():
            return None
    except Exception:
        return None
    return MiniMaxSourcingReviewer()


def _review_product_with_ai(
    ai_reviewer: Any,
    *,
    keyword: str,
    product: ProductCandidate,
    company_profile: Optional[CompanyProductProfile] = None,
) -> bool:
    if not ai_reviewer:
        return True
    try:
        review = ai_reviewer.review_product(
            keyword=keyword,
            product=product,
            company_profile=company_profile,
        )
    except Exception as exc:
        product.ai_review_decision = "hold"
        product.ai_review_reason = f"MiniMax复核失败，保留规则候选: {exc}"
        return True
    decision = _clean_ai_review_decision(review.get("decision"))
    product.ai_review_decision = decision
    product.ai_review_score = _num(review.get("score"))
    product.ai_review_reason = str(review.get("reason") or "").strip()[:1000]
    return decision != "reject"


def _load_source_aba_terms(
    aba_client: Any,
    config: SourcingConfig,
    weeks: List[Dict[str, str]],
    selected_week: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Walk ABA weeks backward to build a large enough sourcing entrance pool."""
    target = max(1, int(config.source_keyword_limit or 1000))
    selected_end = str(selected_week.get("end") or "")
    ordered_weeks: List[Dict[str, str]] = []
    if selected_end:
        ordered_weeks.append(selected_week)
    for week in weeks:
        if str(week.get("end") or "") == selected_end:
            continue
        ordered_weeks.append(week)

    terms: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for week in ordered_weeks:
        if len(terms) >= target:
            break
        week_end = str(week.get("end") or "").strip()
        if not week_end:
            continue
        try:
            raw = aba_client.top_terms(country=config.country, week=week_end, limit=target)
        except Exception:
            continue
        for item in raw.get("terms") or []:
            if not isinstance(item, dict):
                continue
            term_text = str(item.get("term") or "").strip()
            key = term_text.lower()
            if not key or key in seen:
                continue
            row = dict(item)
            row["sourceWeek"] = week_end
            terms.append(row)
            seen.add(key)
            if len(terms) >= target:
                break
    return terms


def collect_weekly_sourcing(
    *,
    aba_client: Any,
    amazon_client: Any,
    supplier_client: Any,
    config: SourcingConfig,
    company_profile: Optional[CompanyProductProfile] = None,
    ai_reviewer: Any = None,
) -> WeeklySourcingResult:
    ref = config.reference_date or date.today()
    weeks = aba_client.list_weeks(config.country)
    week = select_previous_aba_week(ref, weeks)
    raw_terms = _load_source_aba_terms(aba_client, config, weeks, week)
    cleaned_terms, _ = clean_aba_terms(
        raw_terms,
        keyword_limit=config.keyword_limit,
        company_profile=company_profile,
    )
    profile_seed_terms = build_company_profile_seed_terms(
        company_profile,
        keyword_limit=config.keyword_limit,
    )
    opportunity_seed_terms: List[Dict[str, Any]] = []
    if int(config.opportunity_terms_limit or 0) > 0:
        opportunity_seed_terms = build_opportunity_explorer_seed_terms(
            load_opportunity_explorer_terms(
                country=config.country,
                limit=config.opportunity_terms_limit,
            ),
            company_profile=company_profile,
            keyword_limit=config.opportunity_terms_limit,
        )
    cleaned_terms = merge_keyword_terms_with_profile_seeds(
        cleaned_terms,
        opportunity_seed_terms + profile_seed_terms,
        keyword_limit=config.keyword_limit,
    )
    keywords: List[KeywordCandidate] = []
    bundles: List[BundleCandidate] = []
    ai_reviewed_count = 0
    ai_review_limit = max(0, int(config.ai_review_limit or 0))
    target_product_count = max(1, int(config.target_product_count or 500))
    supplier_lookup_product_limit = max(0, int(config.supplier_lookup_product_limit or 0))
    accepted_product_count = 0
    supplier_lookup_count = 0
    pending_supplier_lookups: List[Tuple[ProductCandidate, str, str]] = []
    seen_asins: set[str] = set()
    seen_parent_asins: set[str] = set()
    _sourcing_progress(
        f"start terms={len(cleaned_terms)} target={target_product_count} supplier_limit={supplier_lookup_product_limit}"
    )
    for term_index, term in enumerate(cleaned_terms, start=1):
        if accepted_product_count >= target_product_count:
            break
        keyword = str(term.get("term") or "").strip()
        if not keyword:
            continue
        if term_index == 1 or term_index % 10 == 0:
            _sourcing_progress(f"scan term {term_index}/{len(cleaned_terms)} accepted={accepted_product_count}")
        products: List[ProductCandidate] = []
        try:
            raw_products = amazon_client.search_products(keyword, config.country, config.amazon_product_limit)
        except Exception:
            raw_products = []
        for idx, raw_product in enumerate(raw_products[: config.amazon_product_limit], start=1):
            if not isinstance(raw_product, dict):
                continue
            raw_asin = str(raw_product.get("asin") or raw_product.get("ASIN") or "").strip().upper()
            if raw_asin and raw_asin in seen_asins:
                continue
            if candidate_risk_rejection_reason(_product_risk_text(raw_product)):
                continue
            if idx > int(config.max_rank_position or 20):
                continue
            if not _keyword_title_related(keyword, str(raw_product.get("title") or "")):
                continue
            raw_price = _num(raw_product.get("price"))
            if (
                raw_price is None
                or raw_price < float(config.min_competitor_price_gbp)
                or raw_price > float(config.max_competitor_price_gbp)
            ):
                continue
            raw_monthly_sales = _monthly_sales(raw_product)
            if raw_monthly_sales is None or raw_monthly_sales <= int(config.min_monthly_sales or 30):
                continue
            if _has_fba_signal(raw_product) and not _is_fba_candidate(raw_product):
                continue
            if config.enrich_competitor_details:
                raw_product = _enrich_product_if_needed(amazon_client, raw_product, config.country)
            if candidate_risk_rejection_reason(_product_risk_text(raw_product)):
                continue
            if _competitor_gate_reason(
                raw_product,
                keyword=keyword,
                rank=idx,
                config=config,
                reference_date=ref,
            ):
                continue
            parent_key = _parent_asin(raw_product) or raw_asin
            if parent_key and parent_key in seen_parent_asins:
                continue
            profile_match: Optional[Tuple[float, List[str], str]] = None
            if company_profile and company_profile.examples:
                profile_match = _company_profile_match(_product_profile_text(raw_product), company_profile)
                score, matched_skus, _ = profile_match
                if score < MIN_PRODUCT_PROFILE_SCORE or not matched_skus:
                    continue
            image_url = str(raw_product.get("image") or "")
            product = _normalize_product(
                raw_product,
                idx,
                [],
                config,
                keyword=keyword,
                company_profile=company_profile,
                profile_match=profile_match,
            )
            if not product.matched_internal_skus:
                continue
            if ai_reviewer and ai_reviewed_count < ai_review_limit:
                ai_reviewed_count += 1
                if not _review_product_with_ai(
                    ai_reviewer,
                    keyword=keyword,
                    product=product,
                    company_profile=company_profile,
                ):
                    continue
            products.append(product)
            accepted_product_count += 1
            if (
                image_url
                and config.supplier_limit > 0
                and supplier_lookup_count < supplier_lookup_product_limit
            ):
                supplier_lookup_count += 1
                pending_supplier_lookups.append((product, image_url, keyword))
            if accepted_product_count % 50 == 0 or accepted_product_count >= target_product_count:
                _sourcing_progress(
                    f"accepted={accepted_product_count} latest_keyword={keyword} supplier_queue={len(pending_supplier_lookups)}"
                )
            if product.asin:
                seen_asins.add(product.asin.upper())
            if parent_key:
                seen_parent_asins.add(parent_key)
            if accepted_product_count >= target_product_count:
                break
        if not products:
            continue
        products.sort(
            key=lambda p: (
                0 if p.matched_internal_skus else 1,
                -(p.profile_fit_score or 0),
                p.rank_position,
            )
        )
        kw = KeywordCandidate(
            keyword=keyword,
            rank=int(term["rank"]) if term.get("rank") is not None else None,
            click_share=_num(term.get("clickShare")),
            conversion_share=_num(term.get("conversionShare")),
            top_asin=str(term.get("topAsin") or ""),
            top_item=str(term.get("topItem") or ""),
            company_match_score=_num(term.get("company_match_score")),
            company_fit_reason=str(term.get("company_fit_reason") or ""),
            matched_internal_skus=list(term.get("matched_internal_skus") or []),
            products=products,
        )
        keywords.append(kw)
    if pending_supplier_lookups:
        _sourcing_progress(f"supplier lookup start queued={len(pending_supplier_lookups)}")
        def lookup(task: Tuple[ProductCandidate, str, str]) -> Tuple[ProductCandidate, List[Dict[str, Any]]]:
            product, image_url, keyword = task
            try:
                rows = supplier_client.find_suppliers(
                    image_url=image_url,
                    keyword=keyword,
                    limit=config.supplier_limit,
                    detail_limit=config.detail_limit,
                )
            except Exception:
                rows = []
            return product, rows if isinstance(rows, list) else []

        workers = min(_supplier_lookup_workers(), len(pending_supplier_lookups))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(lookup, task) for task in pending_supplier_lookups]
            for done_count, future in enumerate(as_completed(futures), start=1):
                product, raw_suppliers = future.result()
                _attach_supplier_rows(product, raw_suppliers, config)
                if done_count == 1 or done_count % 25 == 0 or done_count == len(futures):
                    _sourcing_progress(f"supplier lookup done={done_count}/{len(futures)}")
    for kw in keywords:
        bundles.extend(score_bundle_candidates(
            kw.keyword,
            kw.products,
            country_code=config.country,
            fx_rate=config.fx_rate,
            min_margin_pct=config.min_margin_pct,
            company_profile=company_profile,
        ))
    _sourcing_progress(
        f"finish keywords={len(keywords)} products={sum(len(kw.products) for kw in keywords)} bundles={len(bundles)}"
    )
    return WeeklySourcingResult(
        country=config.country,
        week_start=week["start"],
        week_end=week["end"],
        keywords=keywords,
        bundles=bundles,
    )


def build_create_table_sql() -> List[str]:
    return [
        f"""
CREATE TABLE IF NOT EXISTS {TABLE_RUNS} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '批次ID',
  country_code VARCHAR(8) NOT NULL COMMENT '站点国家码',
  aba_week_start DATE NOT NULL COMMENT 'ABA周开始日期',
  aba_week_end DATE NOT NULL COMMENT 'ABA周结束日期',
  keyword_limit INT NOT NULL DEFAULT 100 COMMENT '清洗后保留关键词数量上限',
  amazon_product_limit INT NOT NULL DEFAULT 100 COMMENT '每个关键词抓取Amazon商品上限',
  supplier_limit INT NOT NULL DEFAULT 5 COMMENT '每个Amazon商品保留1688同款供应商上限',
  status VARCHAR(32) NOT NULL DEFAULT 'running' COMMENT '任务状态',
  error_message TEXT NULL COMMENT '失败原因',
  started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '任务开始时间',
  finished_at DATETIME NULL COMMENT '任务结束时间',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (id),
  KEY idx_week (country_code, aba_week_end),
  KEY idx_status (status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI选品每周任务批次表'
""",
        f"""
CREATE TABLE IF NOT EXISTS {TABLE_KEYWORDS} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '关键词ID',
  run_id BIGINT UNSIGNED NOT NULL COMMENT '批次ID',
  country_code VARCHAR(8) NOT NULL COMMENT '站点国家码',
  keyword VARCHAR(255) NOT NULL COMMENT '关键词原文',
  search_frequency_rank INT NULL COMMENT 'ABA搜索频次排名',
  click_share DECIMAL(10,6) NULL COMMENT '点击占比',
  conversion_share DECIMAL(10,6) NULL COMMENT '转化占比',
  top_asin VARCHAR(32) NULL COMMENT 'ABA点击第一ASIN',
  top_item_name VARCHAR(512) NULL COMMENT 'ABA点击第一商品名',
  company_match_score DECIMAL(8,2) NULL COMMENT '公司货盘匹配分',
  matched_internal_skus_json LONGTEXT NULL COMMENT '匹配内部SKU JSON',
  company_fit_reason VARCHAR(1024) NULL COMMENT '公司货盘匹配原因',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (id),
  KEY idx_run_rank (run_id, search_frequency_rank),
  KEY idx_keyword (keyword)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI选品ABA关键词表'
""",
        f"""
CREATE TABLE IF NOT EXISTS {TABLE_PRODUCTS} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT 'Amazon商品ID',
  run_id BIGINT UNSIGNED NOT NULL COMMENT '批次ID',
  keyword_id BIGINT UNSIGNED NOT NULL COMMENT '关键词ID',
  rank_position INT NOT NULL COMMENT '关键词下Amazon排名',
  asin VARCHAR(32) NOT NULL COMMENT 'Amazon ASIN',
  title VARCHAR(1024) NULL COMMENT 'Amazon商品标题',
  price DECIMAL(12,2) NULL COMMENT 'Amazon售价',
  price_text VARCHAR(64) NULL COMMENT 'Amazon售价文本',
  currency VARCHAR(16) NULL COMMENT '币种',
  image_url TEXT NULL COMMENT 'Amazon主图',
  rating VARCHAR(32) NULL COMMENT '评分',
  num_ratings VARCHAR(64) NULL COMMENT '评论数',
  sales_volume VARCHAR(128) NULL COMMENT '月销展示文本',
  monthly_sales INT NULL COMMENT '解析后的月销量',
  is_fba TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否FBA/Prime配送',
  parent_asin VARCHAR(32) NULL COMMENT '父ASIN去重键',
  first_available_date DATE NULL COMMENT 'Amazon首次上架日期',
  listing_age_days INT NULL COMMENT '距参考日上架天数',
  qualification_tags_json LONGTEXT NULL COMMENT '准入标签JSON',
  product_url TEXT NULL COMMENT 'Amazon链接',
  best_sellers_rank_json LONGTEXT NULL COMMENT 'BSR排名JSON',
  best_supplier_price_rmb DECIMAL(12,2) NULL COMMENT '最低供应商估算成本',
  estimated_margin_pct DECIMAL(8,2) NULL COMMENT '估算毛利率百分比',
  margin_pass TINYINT(1) NOT NULL DEFAULT 0 COMMENT '毛利是否达到20%',
  profile_fit_score DECIMAL(8,2) NULL COMMENT '公司货盘匹配分',
  matched_internal_skus_json LONGTEXT NULL COMMENT '匹配内部SKU JSON',
  profile_fit_reason VARCHAR(1024) NULL COMMENT '公司货盘匹配原因',
  ai_review_score DECIMAL(8,2) NULL COMMENT 'MiniMax复核评分',
  ai_review_decision VARCHAR(32) NULL COMMENT 'MiniMax复核结论',
  ai_review_reason VARCHAR(1024) NULL COMMENT 'MiniMax复核原因',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (id),
  KEY idx_keyword_rank (keyword_id, rank_position),
  KEY idx_asin (asin),
  KEY idx_margin (run_id, margin_pass, estimated_margin_pct)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI选品Amazon商品表'
""",
        f"""
CREATE TABLE IF NOT EXISTS {TABLE_SUPPLIERS} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '供应商候选ID',
  run_id BIGINT UNSIGNED NOT NULL COMMENT '批次ID',
  product_id BIGINT UNSIGNED NOT NULL COMMENT 'Amazon商品ID',
  rank_position INT NOT NULL COMMENT '1688候选排名',
  offer_id VARCHAR(64) NULL COMMENT '1688商品ID',
  title VARCHAR(1024) NULL COMMENT '1688商品标题',
  supplier_name VARCHAR(255) NULL COMMENT '供应商名称',
  detail_url TEXT NULL COMMENT '1688详情链接',
  image_url TEXT NULL COMMENT '1688主图',
  price_low_rmb DECIMAL(12,2) NULL COMMENT '最低价格人民币',
  price_high_rmb DECIMAL(12,2) NULL COMMENT '最高价格人民币',
  avg_price_rmb DECIMAL(12,2) NULL COMMENT '均价人民币',
  sales_90d DECIMAL(12,2) NULL COMMENT '近90天销量',
  moq DECIMAL(12,2) NULL COMMENT '起订量',
  score VARCHAR(32) NULL COMMENT '供应商评分',
  dimensions_json LONGTEXT NULL COMMENT '尺寸JSON',
  weight_kg DECIMAL(10,3) NULL COMMENT '重量kg',
  raw_detail_json LONGTEXT NULL COMMENT '1688详情原始JSON',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (id),
  KEY idx_product_rank (product_id, rank_position),
  KEY idx_offer (offer_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI选品1688同款供应商表'
""",
        f"""
CREATE TABLE IF NOT EXISTS {TABLE_BUNDLES} (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '组合候选ID',
  run_id BIGINT UNSIGNED NOT NULL COMMENT '批次ID',
  keyword_id BIGINT UNSIGNED NOT NULL COMMENT '关键词ID',
  product_a_id BIGINT UNSIGNED NOT NULL COMMENT '组合商品A',
  product_b_id BIGINT UNSIGNED NOT NULL COMMENT '组合商品B',
  bundle_title VARCHAR(1500) NULL COMMENT '组合标题',
  country_code VARCHAR(8) NOT NULL COMMENT '站点国家码',
  country_fit_reason VARCHAR(1024) NULL COMMENT '符合当地习惯的原因',
  bundle_reason VARCHAR(1024) NULL COMMENT '产品特性互补原因',
  price_total DECIMAL(12,2) NULL COMMENT '组合售价合计',
  supplier_cost_total DECIMAL(12,2) NULL COMMENT '组合供应商成本合计',
  estimated_margin_pct DECIMAL(8,2) NULL COMMENT '组合估算毛利率百分比',
  margin_pass TINYINT(1) NOT NULL DEFAULT 0 COMMENT '毛利是否达到20%',
  is_bundle TINYINT(1) NOT NULL DEFAULT 1 COMMENT '是否组合产品',
  profile_fit_reason VARCHAR(1024) NULL COMMENT '公司货盘组合匹配原因',
  matched_internal_skus_json LONGTEXT NULL COMMENT '组合匹配内部SKU JSON',
  items_json LONGTEXT NULL COMMENT '组合明细JSON',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  PRIMARY KEY (id),
  KEY idx_keyword_margin (keyword_id, margin_pass, estimated_margin_pct)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='AI选品组合产品候选表'
""",
    ]


def ensure_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        for ddl in build_create_table_sql():
            conn.execute(text(ddl))
        _ensure_schema_columns(conn)


def _ensure_column(conn, table_name: str, column_name: str, column_sql: str) -> None:
    exists = conn.execute(text("""
        SELECT COUNT(*)
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = :table_name
          AND COLUMN_NAME = :column_name
    """), {"table_name": table_name, "column_name": column_name}).scalar()
    if not exists:
        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_sql}"))


def _ensure_schema_columns(conn) -> None:
    _ensure_column(conn, TABLE_KEYWORDS, "company_match_score", "company_match_score DECIMAL(8,2) NULL COMMENT '公司货盘匹配分'")
    _ensure_column(conn, TABLE_KEYWORDS, "matched_internal_skus_json", "matched_internal_skus_json LONGTEXT NULL COMMENT '匹配内部SKU JSON'")
    _ensure_column(conn, TABLE_KEYWORDS, "company_fit_reason", "company_fit_reason VARCHAR(1024) NULL COMMENT '公司货盘匹配原因'")
    _ensure_column(conn, TABLE_PRODUCTS, "profile_fit_score", "profile_fit_score DECIMAL(8,2) NULL COMMENT '公司货盘匹配分'")
    _ensure_column(conn, TABLE_PRODUCTS, "matched_internal_skus_json", "matched_internal_skus_json LONGTEXT NULL COMMENT '匹配内部SKU JSON'")
    _ensure_column(conn, TABLE_PRODUCTS, "profile_fit_reason", "profile_fit_reason VARCHAR(1024) NULL COMMENT '公司货盘匹配原因'")
    _ensure_column(conn, TABLE_PRODUCTS, "ai_review_score", "ai_review_score DECIMAL(8,2) NULL COMMENT 'MiniMax复核评分'")
    _ensure_column(conn, TABLE_PRODUCTS, "ai_review_decision", "ai_review_decision VARCHAR(32) NULL COMMENT 'MiniMax复核结论'")
    _ensure_column(conn, TABLE_PRODUCTS, "ai_review_reason", "ai_review_reason VARCHAR(1024) NULL COMMENT 'MiniMax复核原因'")
    _ensure_column(conn, TABLE_PRODUCTS, "monthly_sales", "monthly_sales INT NULL COMMENT '解析后的月销量'")
    _ensure_column(conn, TABLE_PRODUCTS, "is_fba", "is_fba TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否FBA/Prime配送'")
    _ensure_column(conn, TABLE_PRODUCTS, "parent_asin", "parent_asin VARCHAR(32) NULL COMMENT '父ASIN去重键'")
    _ensure_column(conn, TABLE_PRODUCTS, "first_available_date", "first_available_date DATE NULL COMMENT 'Amazon首次上架日期'")
    _ensure_column(conn, TABLE_PRODUCTS, "listing_age_days", "listing_age_days INT NULL COMMENT '距参考日上架天数'")
    _ensure_column(conn, TABLE_PRODUCTS, "qualification_tags_json", "qualification_tags_json LONGTEXT NULL COMMENT '准入标签JSON'")
    _ensure_column(conn, TABLE_BUNDLES, "profile_fit_reason", "profile_fit_reason VARCHAR(1024) NULL COMMENT '公司货盘组合匹配原因'")
    _ensure_column(conn, TABLE_BUNDLES, "matched_internal_skus_json", "matched_internal_skus_json LONGTEXT NULL COMMENT '组合匹配内部SKU JSON'")


def _insert(conn, sql: str, params: Dict[str, Any]) -> int:
    result = conn.execute(text(sql), params)
    return int(result.lastrowid)


def persist_weekly_result(engine: Engine, result: WeeklySourcingResult, config: SourcingConfig) -> int:
    ensure_tables(engine)
    with engine.begin() as conn:
        run_id = _insert(conn, f"""
            INSERT INTO {TABLE_RUNS}
              (country_code, aba_week_start, aba_week_end, keyword_limit, amazon_product_limit, supplier_limit, status)
            VALUES
              (:country, :week_start, :week_end, :keyword_limit, :amazon_limit, :supplier_limit, 'completed')
        """, {
            "country": result.country,
            "week_start": result.week_start,
            "week_end": result.week_end,
            "keyword_limit": config.keyword_limit,
            "amazon_limit": config.amazon_product_limit,
            "supplier_limit": config.supplier_limit,
        })
        product_ids_by_asin: Dict[Tuple[int, str], int] = {}
        keyword_ids: Dict[str, int] = {}
        for kw in result.keywords:
            keyword_id = _insert(conn, f"""
                INSERT INTO {TABLE_KEYWORDS}
                  (run_id, country_code, keyword, search_frequency_rank, click_share, conversion_share, top_asin, top_item_name,
                   company_match_score, matched_internal_skus_json, company_fit_reason)
                VALUES
                  (:run_id, :country, :keyword, :rank, :click_share, :conversion_share, :top_asin, :top_item,
                   :company_match_score, :matched_internal_skus, :company_fit_reason)
            """, {
                "run_id": run_id,
                "country": result.country,
                "keyword": kw.keyword,
                "rank": kw.rank,
                "click_share": kw.click_share,
                "conversion_share": kw.conversion_share,
                "top_asin": kw.top_asin,
                "top_item": kw.top_item,
                "company_match_score": kw.company_match_score,
                "matched_internal_skus": _json(kw.matched_internal_skus),
                "company_fit_reason": kw.company_fit_reason,
            })
            keyword_ids[kw.keyword] = keyword_id
            for product in kw.products:
                best_cost = _product_supplier_cost(product)
                product_id = _insert(conn, f"""
                    INSERT INTO {TABLE_PRODUCTS}
                      (run_id, keyword_id, rank_position, asin, title, price, price_text, currency, image_url,
                        rating, num_ratings, sales_volume, monthly_sales, is_fba, parent_asin,
                        first_available_date, listing_age_days, qualification_tags_json,
                        product_url, best_sellers_rank_json,
                        best_supplier_price_rmb, estimated_margin_pct, margin_pass,
                        profile_fit_score, matched_internal_skus_json, profile_fit_reason,
                        ai_review_score, ai_review_decision, ai_review_reason)
                    VALUES
                      (:run_id, :keyword_id, :rank_position, :asin, :title, :price, :price_text, :currency, :image_url,
                        :rating, :num_ratings, :sales_volume, :monthly_sales, :is_fba, :parent_asin,
                        :first_available_date, :listing_age_days, :qualification_tags,
                        :product_url, :bsr,
                        :best_cost, :margin, :margin_pass,
                        :profile_fit_score, :matched_internal_skus, :profile_fit_reason,
                        :ai_review_score, :ai_review_decision, :ai_review_reason)
                """, {
                    "run_id": run_id,
                    "keyword_id": keyword_id,
                    "rank_position": product.rank_position,
                    "asin": product.asin,
                    "title": product.title,
                    "price": product.price,
                    "price_text": product.price_text,
                    "currency": product.currency,
                    "image_url": product.image_url,
                    "rating": product.rating,
                    "num_ratings": product.num_ratings,
                    "sales_volume": product.sales_volume,
                    "monthly_sales": product.monthly_sales,
                    "is_fba": 1 if product.is_fba else 0,
                    "parent_asin": product.parent_asin,
                    "first_available_date": _parse_listing_date(product.first_available_date),
                    "listing_age_days": product.listing_age_days,
                    "qualification_tags": _json(product.qualification_tags),
                    "product_url": product.product_url,
                    "bsr": _json(product.best_sellers_rank),
                    "best_cost": best_cost,
                    "margin": product.estimated_margin_pct,
                    "margin_pass": 1 if product.margin_pass else 0,
                    "profile_fit_score": product.profile_fit_score,
                    "matched_internal_skus": _json(product.matched_internal_skus),
                    "profile_fit_reason": product.profile_fit_reason,
                    "ai_review_score": product.ai_review_score,
                    "ai_review_decision": product.ai_review_decision,
                    "ai_review_reason": product.ai_review_reason,
                })
                product_ids_by_asin[(keyword_id, product.asin)] = product_id
                for supplier in product.suppliers:
                    conn.execute(text(f"""
                        INSERT INTO {TABLE_SUPPLIERS}
                          (run_id, product_id, rank_position, offer_id, title, supplier_name, detail_url, image_url,
                           price_low_rmb, price_high_rmb, avg_price_rmb, sales_90d, moq, score,
                           dimensions_json, weight_kg, raw_detail_json)
                        VALUES
                          (:run_id, :product_id, :rank_position, :offer_id, :title, :supplier_name, :detail_url, :image_url,
                           :price_low, :price_high, :avg_price, :sales_90d, :moq, :score,
                           :dimensions, :weight_kg, :raw_detail)
                    """), {
                        "run_id": run_id,
                        "product_id": product_id,
                        "rank_position": supplier.rank_position,
                        "offer_id": supplier.offer_id,
                        "title": supplier.title,
                        "supplier_name": supplier.supplier_name,
                        "detail_url": supplier.detail_url,
                        "image_url": supplier.image_url,
                        "price_low": supplier.price_low_rmb,
                        "price_high": supplier.price_high_rmb,
                        "avg_price": supplier.avg_price_rmb,
                        "sales_90d": supplier.sales_90d,
                        "moq": supplier.moq,
                        "score": supplier.score,
                        "dimensions": _json(supplier.dimensions_cm),
                        "weight_kg": supplier.weight_kg,
                        "raw_detail": _json(supplier.raw_detail),
                    })
        for bundle in result.bundles:
            keyword_id = keyword_ids.get(bundle.keyword)
            if not keyword_id:
                continue
            product_a_id = product_ids_by_asin.get((keyword_id, bundle.product_a_asin))
            product_b_id = product_ids_by_asin.get((keyword_id, bundle.product_b_asin))
            if not product_a_id or not product_b_id:
                continue
            conn.execute(text(f"""
                INSERT INTO {TABLE_BUNDLES}
                  (run_id, keyword_id, product_a_id, product_b_id, bundle_title, country_code,
                   country_fit_reason, bundle_reason, price_total, supplier_cost_total,
                   estimated_margin_pct, margin_pass, is_bundle, profile_fit_reason,
                   matched_internal_skus_json, items_json)
                VALUES
                  (:run_id, :keyword_id, :product_a_id, :product_b_id, :bundle_title, :country_code,
                   :country_fit_reason, :bundle_reason, :price_total, :supplier_cost_total,
                   :margin, :margin_pass, 1, :profile_fit_reason, :matched_internal_skus, :items_json)
            """), {
                "run_id": run_id,
                "keyword_id": keyword_id,
                "product_a_id": product_a_id,
                "product_b_id": product_b_id,
                "bundle_title": bundle.bundle_title,
                "country_code": bundle.country_code,
                "country_fit_reason": bundle.country_fit_reason,
                "bundle_reason": bundle.bundle_reason,
                "price_total": bundle.price_total,
                "supplier_cost_total": bundle.supplier_cost_total,
                "margin": bundle.estimated_margin_pct,
                "margin_pass": 1 if bundle.margin_pass else 0,
                "profile_fit_reason": bundle.profile_fit_reason,
                "matched_internal_skus": _json(bundle.matched_internal_skus),
                "items_json": _json({
                    "productAAsin": bundle.product_a_asin,
                    "productBAsin": bundle.product_b_asin,
                    "matchedInternalSkus": bundle.matched_internal_skus,
                }),
            })
        conn.execute(text(f"UPDATE {TABLE_RUNS} SET finished_at=NOW() WHERE id=:run_id"), {"run_id": run_id})
    return run_id


class AbaKeywordClient:
    def list_weeks(self, country: str):
        from listing.services import aba_keywords as aba

        return aba.list_weeks(country)

    def top_terms(self, *, country: str, week: str, limit: int):
        from listing.services import aba_keywords as aba

        return aba.top_terms(country=country, week=week, limit=limit, only_converting=False)


class AmazonSearchClient:
    """周度选品竞品搜索 —— 关键词走卖家精灵(真实月销 units)。

    RapidAPI 已弃用。SS research_products 一次就带 units/parent/nodeLabelPath/weight/
    dimension/availableDate/bsr,故 enrich 无需再逐 ASIN 抓详情,归一化透传即可(省额度)。
    需配 SELLERSPRITE_SECRET_KEY(API 密钥,非 MCP 密钥)。
    """

    def search_products(self, keyword: str, country: str, limit: int):
        from listing.services import sellersprite_client as ss

        if not ss.is_configured():
            raise RuntimeError(
                "周度选品数据源=卖家精灵 MCP(仅 Claude/agent 会话可调,后端无 API 不能自动跑);"
                "请由 Claude 会话跑 MCP 选品补池,或购 OpenAPI 后配 SELLERSPRITE_SECRET_KEY"
            )
        target = max(1, int(limit or 20))
        market = ss.marketplace_for_country(country)
        products: List[Dict[str, Any]] = []
        seen_asins: set[str] = set()
        page = 1
        while len(products) < target and page <= 10:
            try:
                rows = ss.research_products(keyword, market, min_units=31,
                                            size=min(100, target), page=page,
                                            order_field="total_units", order_desc=True)
            except Exception:
                if products:
                    break
                raise
            if not rows:
                break
            added = 0
            for raw in rows:
                if not isinstance(raw, dict):
                    continue
                asin = str(raw.get("asin") or "").strip().upper()
                if not asin or asin in seen_asins:
                    continue
                seen_asins.add(asin)
                products.append(self._card(raw))
                added += 1
                if len(products) >= target:
                    return products[:target]
            if added == 0:
                break
            page += 1
        return products[:target]

    def enrich_product(self, row: Dict[str, Any], country: str) -> Dict[str, Any]:
        
        row = dict(row or {})
        row.setdefault("brand", "")
        row.setdefault("bestSellersRank", [])
        row.setdefault("categoryPath", [])
        row.setdefault("firstAvailableDate", "")
        return row

    @staticmethod
    def _card(raw: Dict[str, Any]) -> Dict[str, Any]:
        """卖家精灵原生 item → 周度管线卡片形态(键对齐原 RapidAPI 卡)。"""
        units = raw.get("units")
        price = raw.get("price")
        if price in (None, -1, -1.0):
            price = raw.get("averagePrice")
        node = str(raw.get("nodeLabelPath") or "")
        cat_path = [{"name": s.strip()} for s in node.split(":") if s.strip()] if node else []
        badge = raw.get("badge") if isinstance(raw.get("badge"), dict) else {}
        ful = str(raw.get("fulfillment") or "").upper()
        is_fba = ful in ("FBA", "AMZ")
        return {
            "asin": raw.get("asin") or "",
            "title": raw.get("title") or "",
            "price": price if isinstance(price, (int, float)) else None,
            "priceText": "",
            "currency": "",
            "image": raw.get("imageUrl") or "",
            "rating": raw.get("rating"),
            "numRatings": raw.get("ratings"),
            "isPrime": True if is_fba else None,
            "isFba": True if is_fba else None,
            "isBestSeller": bool(badge.get("bestSeller") not in (None, "", "N")),
            "salesVolume": units,
            "monthlySales": units,
            "parentAsin": raw.get("parent") or "",
            "firstAvailableDate": raw.get("availableDate") or "",
            "categoryPath": cat_path,
            "bestSellersRank": ([{"rank": raw.get("bsr"),
                                  "category": (cat_path[0]["name"] if cat_path else "")}]
                                if isinstance(raw.get("bsr"), int) else []),
            "url": raw.get("url") or "",
            "brand": raw.get("brand") or "",
            
            "units": units,
            "variations": raw.get("variations"),
            "weight": raw.get("weight"),
            "dimension": raw.get("dimension"),
            "nodeLabelPath": node,
        }


class SupplierSearchClient:
    def find_suppliers(self, *, image_url: str, keyword: str, limit: int, detail_limit: int):
        from listing.services import supplier_1688 as s1688

        result = s1688.supply_estimate(
            image_url,
            limit=limit,
            detail_limit=detail_limit,
            fallback_keyword=keyword,
        )
        details_by_id = {
            str(d.get("itemId") or ""): d
            for d in result.get("details") or []
            if isinstance(d, dict)
        }
        rows: List[Dict[str, Any]] = []
        for product in result.get("products") or []:
            if not isinstance(product, dict):
                continue
            row = dict(product)
            detail = details_by_id.get(str(row.get("itemId") or ""))
            if detail:
                extracted = detail.get("extracted") or {}
                price_summary = detail.get("priceSummary") or {}
                if price_summary.get("lowPrice") is not None:
                    row["price"] = price_summary.get("lowPrice")
                if price_summary.get("highPrice") is not None:
                    row["highPrice"] = price_summary.get("highPrice")
                row["dimensionsCm"] = extracted.get("dimensionsCm")
                row["weightKg"] = extracted.get("weightKg")
                row["rawDetail"] = detail.get("rawDetail") or {}
                if detail.get("supplierName"):
                    row["supplierName"] = detail.get("supplierName")
            rows.append(row)
        return rows[:limit]


def run_weekly_sourcing_job(engine: Engine, config: Optional[SourcingConfig] = None) -> Dict[str, Any]:
    cfg = config or SourcingConfig()
    company_profile = load_company_product_profile(engine)
    result = collect_weekly_sourcing(
        aba_client=AbaKeywordClient(),
        amazon_client=AmazonSearchClient(),
        supplier_client=SupplierSearchClient(),
        config=cfg,
        company_profile=company_profile,
        ai_reviewer=_default_ai_reviewer(cfg),
    )
    run_id = persist_weekly_result(engine, result, cfg)
    return {
        "ok": True,
        "runId": run_id,
        "country": result.country,
        "weekStart": result.week_start,
        "weekEnd": result.week_end,
        "sourceKeywordLimit": cfg.source_keyword_limit,
        "keywordCount": len(result.keywords),
        "productCount": sum(len(k.products) for k in result.keywords),
        "supplierCount": sum(len(p.suppliers) for k in result.keywords for p in k.products),
        "bundleCount": len(result.bundles),
        "companyProfileCount": len(company_profile.examples),
    }


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """See the collaboration README for environment and data scope."""
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_AI_SOURCING_WEEKLY, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[ai-sourcing-weekly] scheduler not started, skip registration")
            return

        def _managed_job():
            try:
                summary = run_weekly_sourcing_job(get_db_engine(), SourcingConfig(country="GB"))
                print(
                    "[ai-sourcing-weekly] completed "
                    f"run={summary.get('runId')} week={summary.get('weekEnd')} "
                    f"keywords={summary.get('keywordCount')} products={summary.get('productCount')} "
                    f"suppliers={summary.get('supplierCount')} bundles={summary.get('bundleCount')}"
                )
            except Exception as exc:
                print(f"[ai-sourcing-weekly] failed: {exc}")
                raise

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_AI_SOURCING_WEEKLY),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:
        print(f"[ai-sourcing-weekly] register failed (non-fatal): {exc}")


def fetch_runs(engine: Engine, *, country: str = "GB", limit: int = 12) -> List[Dict[str, Any]]:
    ensure_tables(engine)
    sql = text(f"""
        SELECT id, country_code, aba_week_start, aba_week_end, keyword_limit,
               amazon_product_limit, supplier_limit, status, error_message,
               started_at, finished_at, created_at
        FROM {TABLE_RUNS}
        WHERE country_code=:country
        ORDER BY aba_week_end DESC, id DESC
        LIMIT :limit
    """)
    with engine.connect() as conn:
        rows = conn.execute(sql, {"country": country, "limit": max(1, min(limit, 50))}).mappings().all()
    return [dict(row) for row in rows]


def _stored_product_visible(item: Dict[str, Any], keyword_text: str) -> bool:
    if str(item.get("ai_review_decision") or "").lower() == "reject":
        return False
    if candidate_risk_rejection_reason(f"{keyword_text} {item.get('title') or ''}"):
        return False
    if _competitor_gate_reason(
        item,
        keyword=keyword_text,
        rank=int(_num(item.get("rank_position")) or 999),
        config=SourcingConfig(),
        reference_date=date.today(),
    ):
        return False
    matched_skus = _json_list(item.get("matched_internal_skus_json") or item.get("matched_internal_skus"))
    score = _num(item.get("profile_fit_score"))
    return bool(matched_skus) and (score is None or score >= MIN_PRODUCT_PROFILE_SCORE)


def fetch_run_detail(engine: Engine, run_id: int) -> Dict[str, Any]:
    ensure_tables(engine)
    with engine.connect() as conn:
        run = conn.execute(text(f"SELECT * FROM {TABLE_RUNS} WHERE id=:id"), {"id": run_id}).mappings().first()
        if not run:
            raise KeyError(run_id)
        keywords = conn.execute(text(f"""
            SELECT * FROM {TABLE_KEYWORDS}
            WHERE run_id=:run_id
            ORDER BY search_frequency_rank ASC, id ASC
        """), {"run_id": run_id}).mappings().all()
        products = conn.execute(text(f"""
            SELECT * FROM {TABLE_PRODUCTS}
            WHERE run_id=:run_id
            ORDER BY keyword_id ASC, rank_position ASC
        """), {"run_id": run_id}).mappings().all()
        suppliers = conn.execute(text(f"""
            SELECT * FROM {TABLE_SUPPLIERS}
            WHERE run_id=:run_id
            ORDER BY product_id ASC, rank_position ASC
        """), {"run_id": run_id}).mappings().all()
        bundles = conn.execute(text(f"""
            SELECT b.*, pa.asin AS product_a_asin, pb.asin AS product_b_asin
            FROM {TABLE_BUNDLES} b
            LEFT JOIN {TABLE_PRODUCTS} pa ON pa.id=b.product_a_id
            LEFT JOIN {TABLE_PRODUCTS} pb ON pb.id=b.product_b_id
            WHERE b.run_id=:run_id
            ORDER BY b.estimated_margin_pct DESC, b.id ASC
        """), {"run_id": run_id}).mappings().all()
    keyword_text_by_id = {int(row["id"]): str(row.get("keyword") or "") for row in keywords}
    suppliers_by_product: Dict[int, List[Dict[str, Any]]] = {}
    for row in suppliers:
        item = dict(row)
        suppliers_by_product.setdefault(int(item["product_id"]), []).append(item)
    products_by_keyword: Dict[int, List[Dict[str, Any]]] = {}
    visible_product_ids: set[int] = set()
    for row in products:
        item = dict(row)
        item["suppliers"] = suppliers_by_product.get(int(item["id"]), [])
        item["matched_internal_skus"] = _json_list(item.get("matched_internal_skus_json"))
        item["qualification_tags"] = _json_list(item.get("qualification_tags_json"))
        if not _stored_product_visible(item, keyword_text_by_id.get(int(item["keyword_id"]), "")):
            continue
        visible_product_ids.add(int(item["id"]))
        products_by_keyword.setdefault(int(item["keyword_id"]), []).append(item)
    keyword_items = []
    for row in keywords:
        item = dict(row)
        item["matched_internal_skus"] = _json_list(item.get("matched_internal_skus_json"))
        item["products"] = products_by_keyword.get(int(item["id"]), [])
        if not item["products"]:
            continue
        keyword_items.append(item)
    out = dict(run)
    out["keywords"] = keyword_items
    bundle_items = []
    for row in bundles:
        item = dict(row)
        item["matched_internal_skus"] = _json_list(item.get("matched_internal_skus_json"))
        product_a_id = int(item.get("product_a_id") or 0)
        product_b_id = int(item.get("product_b_id") or 0)
        if product_a_id not in visible_product_ids or product_b_id not in visible_product_ids:
            continue
        if candidate_risk_rejection_reason(str(item.get("bundle_title") or "")):
            continue
        if not item["matched_internal_skus"]:
            continue
        bundle_items.append(item)
    out["bundles"] = bundle_items
    return out
