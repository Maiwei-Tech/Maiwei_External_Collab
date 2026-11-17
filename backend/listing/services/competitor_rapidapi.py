"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse, parse_qs

import requests









_LANGUAGE_BY_COUNTRY = {
    "DE": "de_DE",
    "US": "en_US",
    "GB": "en_GB",
}
RAPID_COUNTRY_WHITELIST = {
    "US", "AU", "BR", "CA", "CN", "FR", "DE", "IN", "IT", "MX", "NL", "SG", "ES",
    "TR", "AE", "GB", "JP", "SA", "PL", "SE", "BE", "EG", "ZA", "IE",
}

_URL_COUNTRY = {
    "co.uk": "GB", "de": "DE", "fr": "FR", "it": "IT", "es": "ES",
    "co.jp": "JP", "ca": "CA", "com.mx": "MX", "com.au": "AU", "in": "IN",
    "nl": "NL", "sg": "SG", "ae": "AE", "sa": "SA", "se": "SE", "pl": "PL",
    "be": "BE", "eg": "EG", "tr": "TR", "ie": "IE", "com": "US", "com.br": "BR",
}

_SITE_TO_COUNTRY = {
    "UK": "GB", "US": "US", "DE": "DE", "FR": "FR", "IT": "IT", "ES": "ES",
    "JP": "JP", "CA": "CA", "MX": "MX", "AU": "AU", "IN": "IN", "NL": "NL",
    "SG": "SG", "SE": "SE", "PL": "PL", "BE": "BE", "BR": "BR", "AE": "AE",
    "EG": "EG", "TR": "TR", "SA": "SA", "IE": "IE", "ZA": "ZA", "CN": "CN",
}


def extract_asin(input_str: str) -> Optional[str]:
    """从 ASIN / Amazon URL 提取 10 位 ASIN(B0DEMO5AE3 形态)。"""
    if not input_str:
        return None
    s = str(input_str).strip()
    if re.match(r"^[A-Z0-9]{10}$", s, re.IGNORECASE):
        return s.upper()
    for pat in (
        r"/dp/([A-Z0-9]{10})", r"/gp/product/([A-Z0-9]{10})",
        r"/product/([A-Z0-9]{10})", r"\bASIN[:=\s]+([A-Z0-9]{10})",
    ):
        m = re.search(pat, s, re.IGNORECASE)
        if m:
            return m.group(1).upper()
    return None


def country_from_amazon_url(url_str: str) -> Optional[str]:
    """https://www.amazon.co.uk/... → GB"""
    if not url_str:
        return None
    try:
        host = (urlparse(url_str).hostname or "").lower()
    except Exception:
        return None
    m = re.search(r"amazon\.([a-z.]+)$", host)
    if not m:
        return None
    return _URL_COUNTRY.get(m.group(1))


def site_abbr_to_rapid_country(site_abbr: str) -> Optional[str]:
    return _SITE_TO_COUNTRY.get((site_abbr or "").upper())


def _default_language_for_country(country: str) -> str:
    
    return _LANGUAGE_BY_COUNTRY.get((country or "").upper(), "")


def _brand_from_byline(byline: Optional[str]) -> str:
    """`Visit the Vervora Store` / `Brand: Vervora` / `by Vervora` → `Vervora`"""
    if not byline:
        return ""
    s = str(byline).strip()
    for pat in (
        r"^Visit the\s+(.+?)\s+Store$",
        r"^Brand[:\s]+(.+)$",
        r"^Marke[:\s]+(.+)$",
        r"^Marque[:\s]+(.+)$",
        r"^Marca[:\s]+(.+)$",
        r"^(?:by|von|de|di|por)\s+(.+)$",
    ):
        m = re.match(pat, s, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return s


_BSR_KEYS = (
    "Best Sellers Rank", "Amazon Best Sellers Rank", "Bestseller-Rang",
    "Classement des meilleures ventes", "Posizione nella classifica",
    "Clasificación en los más vendidos",
)


def _find_bsr_string(product_info: Dict[str, Any]) -> str:
    if not isinstance(product_info, dict):
        return ""
    for k, v in product_info.items():
        if not isinstance(k, str):
            continue
        for needle in _BSR_KEYS:
            if needle.lower() in k.lower():
                return str(v) if v else ""
    return ""


def _parse_bsr(bsr_text: str) -> List[Dict[str, Any]]:
    """`#123 in Outdoor Cushion Covers | #456 in Garden & Outdoors` → [{rank,category},...]"""
    if not bsr_text:
        return []
    out: List[Dict[str, Any]] = []
    
    for m in re.finditer(r"#?([\d,]+)\s+in\s+([^|]+?)(?=\s*(?:\||\(See|$))", bsr_text):
        try:
            rank = int(m.group(1).replace(",", ""))
            cat = m.group(2).strip().rstrip(",").strip()
            if cat:
                out.append({"rank": rank, "category": cat})
        except Exception:
            pass
    return out


def normalize_competitor_data(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    if not data or not isinstance(data, dict):
        return None
    photos = data.get("product_photos")
    if not (isinstance(photos, list) and photos):
        single = data.get("product_photo")
        photos = [single] if single else []

    price_str = str(data.get("product_price") or "") if data.get("product_price") else ""
    price_num: Optional[float] = None
    if price_str:
        digits = re.sub(r"[^\d.]", "", price_str)
        try:
            price_num = float(digits) if digits else None
        except ValueError:
            price_num = None

    product_info = data.get("product_information") or {}
    bsr_raw = _find_bsr_string(product_info if isinstance(product_info, dict) else {})
    bsr = _parse_bsr(bsr_raw)

    videos_raw = data.get("product_videos") or []
    videos: List[str] = []
    if isinstance(videos_raw, list):
        for v in videos_raw:
            if isinstance(v, dict) and v.get("url"):
                videos.append(v["url"])
            elif isinstance(v, str):
                videos.append(v)

    return {
        "asin": data.get("asin"),
        "title": data.get("product_title") or "",
        "brand": _brand_from_byline(data.get("product_byline")),
        "bullets": (data.get("about_product") or [])[:5] if isinstance(data.get("about_product"), list) else [],
        "description": data.get("product_description") or "",
        "keywords": "",
        "price": price_num,
        "priceText": price_str,
        "originalPrice": data.get("product_original_price"),
        "currency": data.get("currency") or "",
        "images": photos,
        "videos": videos,
        "starRating": data.get("product_star_rating"),
        "numRatings": data.get("product_num_ratings"),
        "isBestSeller": bool(data.get("is_best_seller")),
        "isAmazonChoice": bool(data.get("is_amazon_choice")),
        "salesVolume": data.get("sales_volume") or "",
        "productInfo": product_info if isinstance(product_info, dict) else {},
        "productDetails": data.get("product_details") or {},
        "categoryPath": data.get("category_path") if isinstance(data.get("category_path"), list) else [],
        "bestSellersRank": bsr,
        "parentAsin": data.get("parent_asin"),
        "customersSay": data.get("customers_say") or "",
        "sourceUrl": data.get("product_url") or "",
        "suggestions": extract_competitor_suggestions(data),
    }




_COMPETITOR_FIELD_ALIASES = {
    "brand": ["Brand", "Brand Name", "Marke", "Marque", "Marca"],
    "manufacturer": ["Manufacturer", "Hersteller", "Fabricant", "Fabricante", "Produttore"],
    "modelName": ["Model Name", "Item model number", "Model Number", "Modellnummer", "Modèle", "Modello", "Modelo"],
    "style": ["Style Name", "Style", "Pattern", "Stil", "Style/Pattern", "Stile", "Estilo"],
    "department": ["Department", "Target Gender", "Target Audience", "Gender", "Geschlecht", "Sexe", "Sesso", "Sexo", "Abteilung"],
    "ageRange": ["Age Range Description", "Age Range (Description)", "Age Range", "Age", "Altersgruppe", "Alter", "Tranche d'âge", "Fascia d'età"],
    "fabric": ["Fabric Type", "Material Type", "Material Composition", "Material", "Materialzusammensetzung", "Materialtyp"],
    "productTypeName": ["Item Type Name", "Product Type Name", "Product Type", "Produkttyp", "Type de produit", "Tipo di prodotto"],
    "waterResistance": ["Water Resistance Level", "Waterproof Rating", "Water Resistance", "Wasserdicht", "Wasserbeständigkeit"],
    "weave": ["Weave Type", "Webart"],
    "careInstructions": ["Product Care Instructions", "Care Instructions", "Special Care Instructions", "Pflegehinweise"],
    "numberOfItems": ["Number of Items", "Number Of Items", "Unit Count", "Pack Size", "Quantity", "Anzahl von Einheiten"],
    "countryOfOrigin": ["Country of Origin", "Country/Region of Origin", "Origin", "Made in", "Herkunftsland", "Pays d'origine"],
    "outerMaterial": ["Outer Material Type", "Outer Material", "Outside Material", "Außenmaterial"],
    "innerMaterial": ["Inner Material Type", "Inner Material", "Lining Description", "Lining Material"],
    "closureType": ["Closure Type", "Closure", "Verschlussart", "Verschluss"],
    "strapType": ["Strap Type", "Handle Type", "Trägerart", "Grifftyp"],
    "handleMaterial": ["Handle Material", "Griffmaterial"],
    "numberOfHandles": ["Number of Handles", "Anzahl der Griffe"],
    "numberOfCompartments": ["Number of Compartments", "Number of Sections", "Anzahl der Fächer"],
    "numberOfPockets": ["Number of Pockets", "Pocket Count", "Anzahl der Taschen"],
    "pocketDescription": ["Pocket Description", "Beschreibung der Tasche"],
    "capacity": ["Capacity", "Volume Capacity", "Kapazität", "Fassungsvermögen"],
    "recommendedUses": ["Recommended Uses For Product", "Recommended Use"],
    "specialFeature": ["Special Feature", "Special Features", "Besondere Merkmale"],
    "itemShape": ["Item Shape", "Shape", "Form des Artikels"],
    "pattern": ["Pattern Type", "Pattern", "Muster"],
    "color": ["Colour", "Color", "Farbe", "Couleur", "Colore"],
    "season": ["Season", "Saison"],
    "packageDimensions": ["Package Dimensions", "Package Size", "Product Dimensions", "Produktabmessungen", "Verpackungsabmessungen"],
    "itemDimensions": ["Item Dimensions LxWxH", "Product Dimensions", "Item Dimensions", "Artikelmaße", "Artikelabmessungen", "size"],
    "itemWeight": ["Item Weight", "Item Weight (incl. packaging)", "Shipping Weight", "Package Weight", "Artikelgewicht"],
}


def _parse_first_int(text: Any) -> Optional[int]:
    if text is None:
        return None
    m = re.search(r"(\d+)", str(text))
    return int(m.group(1)) if m else None


def _parse_localized_price(text: Any) -> Optional[float]:
    if not text:
        return None
    s = re.sub(r"[^\d.,]", "", str(text))
    if not s:
        return None
    
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _parse_dimensions(text: Any) -> Optional[Dict[str, Any]]:
    """`60 x 40 x 14 cm` / `60 x 40 cm` → {lengthCm, widthCm, heightCm}"""
    if not text:
        return None
    s = str(text).strip()
    m = re.search(
        r"([\d.,]+)\s*[xX×]\s*([\d.,]+)(?:\s*[xX×]\s*([\d.,]+))?\s*(cm|mm|m|in|inches|inch|\")?",
        s,
    )
    if not m:
        return None
    unit = (m.group(4) or "cm").lower()
    factor = 1.0
    if unit in ("mm",):
        factor = 0.1
    elif unit == "m":
        factor = 100
    elif unit in ("in", "inches", "inch", '"'):
        factor = 2.54
    try:
        lw = float(str(m.group(1)).replace(",", "."))
        ww = float(str(m.group(2)).replace(",", "."))
        hh = float(str(m.group(3)).replace(",", ".")) if m.group(3) else 0.0
    except ValueError:
        return None
    return {
        "lengthCm": round(lw * factor, 2),
        "widthCm": round(ww * factor, 2),
        "heightCm": round(hh * factor, 2) if m.group(3) else None,
    }


def _parse_weight(text: Any) -> Optional[Dict[str, Any]]:
    """`350 g` / `1.2 kg` / `2.5 lb` → {grams}"""
    if not text:
        return None
    s = str(text).strip()
    m = re.search(
        r"([\d.,]+)\s*(grams?|gramme?s?|gr?|kilograms?|kg|pounds?|lbs?|ounces?|oz)",
        s,
        re.IGNORECASE,
    )
    if not m:
        return None
    try:
        val = float(str(m.group(1)).replace(",", "."))
    except ValueError:
        return None
    unit = m.group(2).lower()
    if unit.startswith("kg") or unit.startswith("kilo"):
        grams = val * 1000
    elif unit.startswith(("lb", "pound")):
        grams = val * 453.592
    elif unit.startswith(("oz", "ounce")):
        grams = val * 28.3495
    else:
        grams = val
    return {"grams": round(grams, 1)}


def _detect_gender(text: Any) -> str:
    s = (str(text or "").lower())
    if not s:
        return ""
    for m, ret in [
        ("women", "Womens"), ("woman", "Womens"), ("ladies", "Womens"),
        ("damen", "Womens"), ("femme", "Womens"), ("donna", "Womens"),
        ("men", "Mens"), ("man", "Mens"), ("herren", "Mens"), ("homme", "Mens"), ("uomo", "Mens"),
        ("girl", "Girls"), ("mädchen", "Girls"), ("fille", "Girls"),
        ("boy", "Boys"), ("jungen", "Boys"), ("garçon", "Boys"),
        ("unisex", "Unisex"), ("baby", "Baby"),
    ]:
        if m in s:
            return ret
    return ""


def _detect_age_range(text: Any) -> str:
    s = (str(text or "").lower())
    if not s:
        return ""
    for kw, ret in [
        ("adult", "Adult"), ("erwachsene", "Adult"), ("adulto", "Adult"),
        ("teen", "Teen"), ("kid", "Kid"), ("kind", "Kid"), ("enfant", "Kid"),
        ("toddler", "Toddler"), ("baby", "Infant"), ("infant", "Infant"),
        ("senior", "Senior"),
    ]:
        if kw in s:
            return ret
    return ""


def _parse_pocket_count(text: Any) -> Optional[int]:
    s = str(text or "").lower()
    if not s:
        return None
    if re.search(r"\bno pockets?\b|\bkeine taschen\b", s):
        return 0
    return _parse_first_int(s)


def extract_competitor_suggestions(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    if not data or not isinstance(data, dict):
        return {}
    info = data.get("product_information") or {}
    details = data.get("product_details") or {}
    if not isinstance(info, dict):
        info = {}
    if not isinstance(details, dict):
        details = {}
    merged = {**details, **info}
    merged_lc = {str(k).lower(): v for k, v in merged.items()}

    def get_by_aliases(aliases: List[str]) -> str:
        for k in aliases:
            v = merged.get(k)
            if v is not None and str(v).strip():
                return str(v).strip()
        for k in aliases:
            v = merged_lc.get(k.lower())
            if v is not None and str(v).strip():
                return str(v).strip()
        return ""

    def g(key: str) -> str:
        return get_by_aliases(_COMPETITOR_FIELD_ALIASES.get(key, [key]))

    photos = data.get("product_photos")
    if not (isinstance(photos, list) and photos):
        single = data.get("product_photo")
        photos = [single] if single else []

    price_num = _parse_localized_price(data.get("product_price"))

    explicit_pockets = _parse_first_int(g("numberOfPockets"))
    pocket_count = explicit_pockets if explicit_pockets is not None else _parse_pocket_count(g("pocketDescription"))

    return {
        "asin": data.get("asin") or "",
        "brand": _brand_from_byline(data.get("product_byline")) or g("brand"),
        "manufacturer": g("manufacturer"),
        "modelName": g("modelName"),
        "style": g("style"),
        "targetGender": _detect_gender(g("department")),
        "ageRangeDescription": _detect_age_range(g("ageRange")),
        "fabricType": g("fabric"),
        "productTypeName": g("productTypeName"),
        "waterResistanceLevel": g("waterResistance"),
        "weaveType": g("weave"),
        "careInstructions": g("careInstructions"),
        "unitCount": _parse_first_int(g("numberOfItems")),
        "unitCountType": "Count",
        "countryOfOrigin": g("countryOfOrigin"),
        "outerMaterial": g("outerMaterial"),
        "innerMaterial": g("innerMaterial"),
        "closureType": g("closureType"),
        "strapType": g("strapType"),
        "handleMaterial": g("handleMaterial"),
        "numberOfHandles": _parse_first_int(g("numberOfHandles")),
        "numberOfCompartments": _parse_first_int(g("numberOfCompartments")),
        "numberOfPockets": pocket_count,
        "pocketDescription": g("pocketDescription"),
        "capacity": g("capacity"),
        "recommendedUses": g("recommendedUses"),
        "specialFeature": g("specialFeature"),
        "itemShape": g("itemShape"),
        "pattern": g("pattern"),
        "color": g("color"),
        "season": g("season"),
        "packageDimensions": _parse_dimensions(g("packageDimensions")),
        "itemDimensions": _parse_dimensions(g("itemDimensions")),
        "itemWeight": _parse_weight(g("itemWeight")),
        "packageWeight": _parse_weight(g("itemWeight")),
        "price": price_num,
        "currency": data.get("currency") or "",
        "images": photos,
        "productInfoRaw": info,
        "productDetailsRaw": details,
    }


def merge_catalog_browse_classification(
    normalized: Optional[Dict[str, Any]],
    catalog_browse: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    if not normalized or not catalog_browse or not catalog_browse.get("classificationId"):
        return normalized
    classification_id = str(catalog_browse["classificationId"])
    normalized["catalogBrowseClassification"] = catalog_browse

    cat_path = normalized.get("categoryPath")
    if isinstance(cat_path, list):
        hit = next((n for n in cat_path if isinstance(n, dict) and str(n.get("id") or "") == classification_id), None)
        if hit and catalog_browse.get("displayName"):
            hit["nativeName"] = catalog_browse["displayName"]
        elif not hit:
            cat_path.append({
                "id": classification_id,
                "name": catalog_browse.get("displayName") or classification_id,
                "nativeName": catalog_browse.get("displayName") or "",
            })

    if normalized.get("suggestions"):
        normalized["suggestions"]["browseClassification"] = catalog_browse
    return normalized
