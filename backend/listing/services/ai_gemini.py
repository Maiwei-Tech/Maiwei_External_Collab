"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import base64
import os
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_FAST_MODEL = "gemini-3.5-flash"


def _get_api_key() -> Optional[str]:
    return os.environ.get("LISTING_GEMINI_API_KEY") or os.environ.get("GEMINI_API_KEY")


def _get_default_model() -> str:
    env_model = os.environ.get("LISTING_GEMINI_FAST_MODEL")
    if env_model:
        return env_model
    try:
        from config import load_config
        cfg = load_config()
        gemini_cfg = ((cfg.get("listing") or {}).get("gemini") or {})
        return str(gemini_cfg.get("model") or DEFAULT_GEMINI_FAST_MODEL)
    except Exception:
        return DEFAULT_GEMINI_FAST_MODEL


def _fetch_image_inline(url: str, *, timeout: int = 15) -> Optional[Dict[str, Any]]:
    """URL → {inlineData: {mimeType, data: base64}};失败返 None。"""
    if not url or not isinstance(url, str):
        return None
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        
        if host == "open.feishu.cn" and parsed.path.startswith("/open-apis/drive/v1/medias/"):
            from listing.services import feishu_listing as fsl
            try:
                content_type, buf = fsl.download_image(url)
            except Exception:
                return None
            mime = (content_type or "image/jpeg").split(";")[0]
            return {"inlineData": {"mimeType": mime, "data": base64.b64encode(buf).decode("ascii")}}
        
        if parsed.scheme in ("http", "https"):
            r = requests.get(url, timeout=timeout)
            r.raise_for_status()
            mime = (r.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip()
            if not mime.startswith("image/"):
                return None
            return {"inlineData": {"mimeType": mime, "data": base64.b64encode(r.content).decode("ascii")}}
    except Exception:
        return None
    return None


def call_gemini(
    prompt: str,
    *,
    image_urls: Optional[List[str]] = None,
    model: Optional[str] = None,
    max_tokens: int = 1024,
    temperature: float = 0.5,
    thinking_budget: Optional[int] = 0,
    timeout: int = 60,
) -> Dict[str, Any]:
    """调 Gemini,返回 {text, imagesUsed, model, tokens, finishReason}。

    image_urls: 最多 4 张,会下载 + base64 inline data
    thinking_budget: 0 = 关思考(fast 模式),None = 默认
    """
    key = _get_api_key()
    if not key:
        raise RuntimeError("LISTING_GEMINI_API_KEY (or GEMINI_API_KEY) 未配置")
    model = model or _get_default_model()

    parts: List[Dict[str, Any]] = []
    images_used = 0
    for url in (image_urls or [])[:4]:
        img = _fetch_image_inline(url)
        if img:
            parts.append(img)
            images_used += 1
    parts.append({"text": prompt})

    gen_cfg: Dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_tokens}
    if thinking_budget is not None:
        gen_cfg["thinkingConfig"] = {"thinkingBudget": thinking_budget}

    res = requests.post(
        f"{GEMINI_API_BASE}/models/{model}:generateContent",
        params={"key": key},
        json={"contents": [{"parts": parts}], "generationConfig": gen_cfg},
        timeout=timeout,
    )
    body = res.json() if res.content else {}
    if res.status_code != 200 or body.get("error"):
        msg = ((body.get("error") or {}).get("message")) or f"HTTP {res.status_code}"
        raise RuntimeError(f"Gemini error: {msg}")
    cand = (body.get("candidates") or [{}])[0]
    text_parts = (cand.get("content") or {}).get("parts") or [{}]
    text = "".join(p.get("text", "") for p in text_parts if isinstance(p, dict)).strip()
    return {
        "text": text,
        "imagesUsed": images_used,
        "model": model,
        "tokens": body.get("usageMetadata") or {},
        "finishReason": cand.get("finishReason"),
    }




_COUNTRY_LANGUAGE = {
    "GB": "English", "UK": "English", "US": "English", "AU": "English", "CA": "English",
    "DE": "German", "FR": "French", "IT": "Italian", "ES": "Spanish", "JP": "Japanese",
}


def _build_context(product_info: dict, country: str, competitor: Optional[dict]) -> str:
    """See the collaboration README for environment and data scope."""
    pi = product_info or {}
    comp = competitor or {}

    lines: List[Optional[str]] = ["**Product Info (source: factory + internal database)**"]
    if pi.get("productName") or pi.get("name"):
        lines.append(f"Chinese product name: {pi.get('productName') or pi.get('name')}")
    if pi.get("feishuTitle"):
        lines.append(f"Existing English title (high signal — describes the product accurately): {pi['feishuTitle']}")
    if pi.get("brand"):
        lines.append(f"Brand: {pi['brand']}")
    if pi.get("category") or pi.get("categoryName"):
        lines.append(f"Category (factory internal, may be loose): {pi.get('category') or pi.get('categoryName')}")
    if pi.get("productType"):
        
        
        lines.append(
            f"Amazon product type selected by seller: {pi['productType']} "
            "(authoritative category anchor - the copy MUST describe this kind of product, "
            "as long as it matches the images)")
    if pi.get("supplier"):
        lines.append(f"Supplier name (often hints at product type): {pi['supplier']}")
    if pi.get("purchaseRemark"):
        lines.append(f"Purchase remark: {pi['purchaseRemark']}")

    bsr = comp.get("bestSellersRank") if isinstance(comp.get("bestSellersRank"), list) else []
    bsr_text = " | ".join(f"#{b.get('rank')} in {b.get('category')}" for b in bsr if isinstance(b, dict))
    bsr_specific = (bsr[-1].get("category") if bsr else "") if bsr else ""
    cat_path = comp.get("categoryPath") or []
    if isinstance(cat_path, list):
        cat_breadcrumb = " > ".join(
            (c if isinstance(c, str) else (c.get("name") or c.get("title") or "")) for c in cat_path
        ) if cat_path else ""
    else:
        cat_breadcrumb = ""

    if comp.get("asin"):
        lines.append(f"\n**Reference competitor on Amazon {country}** (for inspiration only):")
        lines.append(f"ASIN: {comp.get('asin')}")
    if comp.get("brand"):
        lines.append(f"Competitor brand: {comp.get('brand')}")
    if bsr_text:
        lines.append(f"Competitor Amazon Best Sellers Rank (★ HIGHEST-PRIORITY signal): {bsr_text}")
    if bsr_specific:
        lines.append(f'Most specific BSR sub-category: "{bsr_specific}" — your chosen Product Type SHOULD map to this Amazon category.')
    if cat_breadcrumb:
        lines.append(f"Competitor Amazon category breadcrumb: {cat_breadcrumb}")
    if comp.get("title"):
        lines.append(f"Competitor title: {comp.get('title')}")
    bullets = comp.get("bullets") if isinstance(comp.get("bullets"), list) else []
    if bullets:
        lines.append("Competitor bullets:\n  - " + "\n  - ".join(str(b) for b in bullets[:5]))
    if comp.get("description"):
        lines.append(f"Competitor description (first 500 chars): {str(comp.get('description'))[:500]}")

    return "\n".join([l for l in lines if l])


def build_pt_recommend_prompt(
    *, country: str, candidates: List[str], context: str, has_images: bool
) -> str:
    cand_str = ", ".join(candidates) if candidates else ""
    img_note = (
        "IMPORTANT: You are given one or more product images. PRIMARILY identify the product from the image — "
        "text fields may be sparse Chinese factory codes (e.g. '2PCS 网纹竖纹黑色+咖色') that don't reveal what the product actually is."
        if has_images
        else "NOTE: No product image is available. Rely on the textual product info — be cautious about generic categories."
    )
    return f"""{context}

---

You are recommending an Amazon SP-API Product Type for an item to be listed on Amazon {country}.

{img_note}

Below is the COMPLETE list of valid Product Type identifiers (SP-API constants, ALL_CAPS) for this marketplace. You MUST choose ONLY from this list:

{cand_str}

Rules:
- Pick the TOP 3-5 most relevant Product Types, ordered from most likely to least.
- ★ If a competitor BSR sub-category is provided, your #1 pick MUST map to that BSR category. The BSR is Amazon's own classification and overrides every other signal.
- STRONGLY PREFER specific Product Types (e.g. TIGHTS, SHIRT, NECKLACE) over generic catch-alls (e.g. ACCESSORY, PRODUCT, APPAREL) — EXCEPT when the BSR points to a category whose only matching PT is broader.
- ONLY pick a fully generic Product Type if no specific one applies AND no BSR signal is present.
- Each suggestion must exist EXACTLY in the list above (case-sensitive, UPPER_SNAKE_CASE).

Output format:
- Plain text, comma-separated UPPER_SNAKE_CASE identifiers, top match first
- NO explanations, NO numbering, NO quotes, NO trailing punctuation
- Example output:  TIGHTS, PANTS, LEGGINGS

Return ONLY the comma-separated list."""


def build_pt_from_bsr_prompt(
    *, country: str, candidates: List[str], competitor: Optional[dict]
) -> str:
    comp = competitor or {}
    bsr = comp.get("bestSellersRank") if isinstance(comp.get("bestSellersRank"), list) else []
    bsr_text = " | ".join(f"#{b.get('rank')} in {b.get('category')}" for b in bsr if isinstance(b, dict))
    bsr_specific = (bsr[-1].get("category") if bsr else "") if bsr else ""
    cat_path = comp.get("categoryPath") or []
    cat_breadcrumb = ""
    if isinstance(cat_path, list):
        cat_breadcrumb = " > ".join(
            (c if isinstance(c, str) else (c.get("name") or c.get("title") or "")) for c in cat_path
        )
    cand_str = ", ".join(candidates) if candidates else ""
    return f"""You are mapping an Amazon Best Sellers Rank sub-category to a single Amazon SP-API Product Type identifier for {country}.

Competitor's most specific BSR sub-category: "{bsr_specific or '(none)'}"
Full BSR placement: {bsr_text or '(none)'}
Competitor category breadcrumb: {cat_breadcrumb or '(none)'}

Pick ONE Product Type from the list below whose semantics match the BSR sub-category. The BSR sub-category is Amazon's own authoritative classification — your pick MUST map to it.

Mapping examples:
- "Outdoor Cushion Covers" → OUTDOOR_LIVING
- "Bed Sheets" → HOME_BED_AND_BATH
- "Tights" → TIGHTS
- "Wireless Mice" → INPUT_MOUSE

Valid candidates (UPPER_SNAKE_CASE, choose ONE exactly as written):
{cand_str}

Output:
- Exactly ONE UPPER_SNAKE_CASE identifier from the list
- NO quotes, NO explanation, NO punctuation
- If absolutely no candidate fits, output: NONE"""


def build_content_prompt(
    *, field: str, country: str, context: str, has_images: bool
) -> str:
    """通用内容字段 prompt(title / bullets / description / searchTerms 等)"""
    lang = _COUNTRY_LANGUAGE.get(country.upper(), "English")
    img_note = (
        "IMPORTANT: Product images are provided — use them as the PRIMARY signal for identifying material, color, style, dimensions visible in the image."
        if has_images
        else "No product images available — rely on textual product info."
    )
    instructions = {
        "title": f"""Write an Amazon {country} listing title in {lang}.
Requirements:
- Max 200 chars; key info first
- Format: [Brand] [Product] [Key Feature 1] [Key Feature 2] [Material/Color] [Dimensions/Quantity]
- No promotional words (best, top, cheap, sale, free shipping)
- No competitor brand names
- Plain text, no markdown, no emoji
Return ONLY the title text.""",
        "bullets": f"""Write 5 Amazon {country} bullet points in {lang}.
Format:
- Each bullet: start with a UPPERCASE LABEL in brackets like [LIGHTWEIGHT DESIGN], then 1-2 sentences
- Max 200 chars per bullet
- Focus on benefits / use cases, not just features
- No promotional words, no competitor brand names
Return exactly 5 bullets, one per line, no numbering, no extra blank lines.""",
        "description": f"""Write an Amazon {country} product description in {lang}.
- 3-5 short paragraphs, each 1-3 sentences
- Open with a hook describing the main use case
- Cover material, dimensions, what's in the box, care instructions if relevant
- Do NOT write five feature bullets, numbered sections, uppercase feature labels, or emoji separators
- Do NOT include packaging/specification/note blocks such as 'Package Includes', 'Specifications', or 'Important Notes'
- No HTML tags, no emoji, no section labels like 'Product Description' or 'Specifications'
- Plain text only, paragraphs separated by single blank line
Return ONLY the description text.""",
        "searchTerms": f"""Write Amazon {country} search terms (backend keywords) in {lang}.
Requirements:
- Max 250 bytes total (~250 ASCII chars)
- Space-separated words, no commas
- EVERY WORD MUST APPEAR ONLY ONCE in the whole string — never repeat a word (Amazon indexes each word once, repeats waste the byte budget)
- No words already in the title, no brand names, no promotional words
- Include synonyms, alternative spellings, use cases
Return ONLY the keyword string.""",
    }
    inst = instructions.get(field) or f"Generate Amazon {field} for the product in {lang}. Return only the content."
    
    
    
    trademark_rule = (
        "CRITICAL — TRADEMARK SAFETY: Do NOT mention ANY third-party brand, trademark, company, "
        "or licensed IP — including sports brands (Titleist, Nike, Callaway...), franchises/"
        "characters (Stranger Things, Disney, Marvel, Pokemon...), and tech brands (Apple, iPhone...). "
        "Do NOT reference them even for compatibility or style (never write 'for X', 'compatible with X', "
        "'X style', 'like X'). Using another party's brand gets the listing removed for trademark misuse. "
        "Use only generic descriptive words."
    )
    return f"{context}\n\n---\n\n{img_note}\n\n{trademark_rule}\n\n{inst}"


def clean_search_terms(raw: str, title: str = "") -> str:
    """See the collaboration README for environment and data scope."""
    import re as _re

    text = str(raw or "").strip()
    
    section_re = _re.compile(
        r"(?:backend\s+search\s+terms|search\s+terms|generic\s+keywords?)"
        r"\s*(?:\([^)]*\))?\s*[:：]?[ \t]*\n?", _re.I)
    last = None
    for m in section_re.finditer(text):
        last = m
    if last is not None:
        tail = text[last.end():].strip()
        if tail:
            text = tail
    
    text = _re.sub(r"(?m)^\s{0,3}#{1,6}\s*", " ", text)
    text = _re.sub(r"(?m)^\s*[-*•]\s+", " ", text)
    text = _re.sub(r"(?m)^\s*\d+[.)]\s+", " ", text)
    text = text.replace("**", " ").replace("`", " ")

    tokens = [t for t in _re.split(r"[\s,;，;、/|]+", text.strip()) if t]
    title_words = set(_re.findall(r"[a-z0-9']+", (title or "").lower()))
    seen: set = set()
    out: list = []
    for tok in tokens:
        t = tok.strip(".,;:!?\"'()[]{}*#-–—•").lower()
        
        if not t or not _re.search(r"[a-z0-9一-鿿]", t):
            continue
        if t in seen or t in title_words:
            continue
        seen.add(t)
        out.append(t)
    s = " ".join(out)
    while out and len(s.encode("utf-8")) > 250:
        out.pop()
        s = " ".join(out)
    return s
