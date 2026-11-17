"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import html as _html
import json
import random
import re
import time
from typing import Any, Dict, List, Optional

import requests

DOMAIN_BY_COUNTRY = {
    "US": "amazon.com", "GB": "amazon.co.uk", "UK": "amazon.co.uk",
    "DE": "amazon.de", "FR": "amazon.fr", "IT": "amazon.it", "ES": "amazon.es",
    "CA": "amazon.ca", "JP": "amazon.co.jp", "AU": "amazon.com.au",
    "NL": "amazon.nl", "SE": "amazon.se", "PL": "amazon.pl", "MX": "amazon.com.mx",
}
LANG_BY_COUNTRY = {
    "US": "en-US,en;q=0.9", "GB": "en-GB,en;q=0.9", "UK": "en-GB,en;q=0.9",
    "DE": "de-DE,de;q=0.9,en;q=0.6", "FR": "fr-FR,fr;q=0.9,en;q=0.6",
    "IT": "it-IT,it;q=0.9,en;q=0.6", "ES": "es-ES,es;q=0.9,en;q=0.6",
    "CA": "en-CA,en;q=0.9", "JP": "ja-JP,ja;q=0.9,en;q=0.6",
    "AU": "en-AU,en;q=0.9", "NL": "nl-NL,nl;q=0.9,en;q=0.6",
}
_USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/192.0.2.1 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/192.0.2.1 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/17.4 Safari/605.1.15 AppleWebKit/605.1.15 (KHTML, like Gecko)",
]

_CONSENT_COOKIES = {"sp-cc": "eyJhY2NlcHRlZCI6dHJ1ZX0="}

MIN_INTERVAL_SEC = 3.0
_last_request_ts = 0.0


class AmazonBlocked(RuntimeError):
    """Amazon 判定为机器人(验证码/503/机器人页)或解析失败 —— 调用方应回落官方目录。"""


def _throttle() -> None:
    global _last_request_ts
    wait = MIN_INTERVAL_SEC - (time.time() - _last_request_ts)
    if wait > 0:
        time.sleep(wait + random.uniform(0, 1.0))
    _last_request_ts = time.time()


def _headers(country: str) -> Dict[str, str]:
    return {
        "User-Agent": random.choice(_USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": LANG_BY_COUNTRY.get(country, "en-US,en;q=0.9"),
        "Accept-Encoding": "gzip, deflate",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Referer": "https://www.google.com/",
    }


def _is_blocked(html_text: str, status: int) -> bool:
    if status in (503, 403, 429):
        return True
    low = html_text[:4000].lower()
    return any(s in low for s in (
        "captcha", "robot check", "/errors/validatecaptcha",
        "type the characters you see", "sorry, we just need to make sure",
    ))


def _fetch_html(url: str, country: str, *, max_retries: int = 2) -> str:
    last_err: Optional[Exception] = None
    for attempt in range(1, max_retries + 1):
        _throttle()
        try:
            resp = requests.get(url, headers=_headers(country), cookies=dict(_CONSENT_COOKIES),
                                timeout=20, allow_redirects=True)
        except requests.RequestException as e:
            last_err = e
            time.sleep(1.5 * attempt)
            continue
        text = resp.text or ""
        if resp.status_code == 202 and len(text) < 5000:
            last_err = AmazonBlocked(f"consent-gate stub at {url}")
            time.sleep(attempt)
            continue
        if _is_blocked(text, resp.status_code):
            last_err = AmazonBlocked(f"blocked (HTTP {resp.status_code}) at {url}")
            time.sleep(2 * attempt)
            continue
        return text
    raise last_err if isinstance(last_err, AmazonBlocked) else AmazonBlocked(f"fetch failed {url}: {last_err}")




def _strip_tags(fragment: str) -> str:
    fragment = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", fragment, flags=re.I)
    fragment = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", _html.unescape(fragment)).strip()


def _block(html_text: str, container_id: str, max_len: int = 60000) -> str:
    """取 id=container_id 元素起后 max_len 字符的粗块(正则党的够用截断)。"""
    m = re.search(r'id="%s"' % re.escape(container_id), html_text)
    return html_text[m.start(): m.start() + max_len] if m else ""


def _parse_title(html_text: str) -> str:
    m = re.search(r'id="productTitle"[^>]*>([\s\S]{0,600}?)</span>', html_text)
    return _strip_tags(m.group(1)) if m else ""


def _parse_byline(html_text: str) -> str:
    m = re.search(r'id="bylineInfo"[^>]*>([\s\S]{0,400}?)</a>', html_text)
    return _strip_tags(m.group(1)) if m else ""


def _parse_price(html_text: str) -> str:
    for cid in ("corePrice_feature_div", "corePriceDisplay_desktop_feature_div"):
        blk = _block(html_text, cid, 8000)
        m = re.search(r'class="a-offscreen"[^>]*>([^<]{1,30})<', blk)
        if m:
            return _strip_tags(m.group(1))
    m = re.search(r'class="a-offscreen"[^>]*>([^<]{1,30})<', html_text)
    return _strip_tags(m.group(1)) if m else ""


def _parse_rating(html_text: str):
    rating = None
    num = None
    m = re.search(r'id="acrPopover"[\s\S]{0,400}?class="a-icon-alt"[^>]*>([\d.,]+)', html_text) \
        or re.search(r'>([\d][\d.,]{0,4})\s+out of 5(?:\s+stars)?<', html_text) \
        or re.search(r'([\d][\d.,]{0,4})\s+(?:von|sur|su|de)\s+5', html_text)
    if m:
        try:
            rating = float(m.group(1).replace(",", "."))
        except ValueError:
            rating = None
    m = re.search(r'id="acrCustomerReviewText"[^>]*>\s*([\d.,  ]+)', html_text)
    if m:
        digits = re.sub(r"[^\d]", "", m.group(1))
        num = int(digits) if digits else None
    return rating, num


def _parse_bullets(html_text: str) -> List[str]:
    blk = _block(html_text, "feature-bullets", 30000)
    out: List[str] = []
    for m in re.finditer(r'<span class="a-list-item">([\s\S]*?)</span>', blk):
        t = _strip_tags(m.group(1))
        if t and "make sure this fits" not in t.lower():
            out.append(t)
    return out[:8]


def _parse_description(html_text: str) -> str:
    blk = _block(html_text, "productDescription", 30000)
    if not blk:
        return ""
    end = blk.find("</div>")
    return _strip_tags(blk[:end if end > 0 else len(blk)])


def _parse_images(html_text: str) -> List[str]:
    imgs: List[str] = []
    m = re.search(r'data-a-dynamic-image="([^"]+)"', html_text)
    if m:
        try:
            for u in json.loads(_html.unescape(m.group(1))).keys():
                imgs.append(u)
        except Exception:
            pass
    for m2 in re.finditer(r'"hiRes":"(https://[^"]+?)"', html_text):
        u = m2.group(1).replace("\\/", "/")
        if u not in imgs:
            imgs.append(u)
    return imgs[:12]


def _parse_breadcrumbs(html_text: str) -> List[Dict[str, str]]:
    """★类目面包屑(根→叶,天然与后台一致的顺序)+ 浏览节点 id(href 里的 node=)。

    这是自研爬虫相对 SP-API 目录的核心增量:SP-API classifications 只给祖先树,
    这里给的是页面真实展示的类目路径,顺序/命名与卖家精灵、后台完全一致。
    """
    blk = _block(html_text, "wayfinding-breadcrumbs_feature_div", 20000) \
        or _block(html_text, "wayfinding-breadcrumbs_container", 20000)
    if not blk:
        return []
    
    end = blk.find("</ul>")
    if end > 0:
        blk = blk[:end]
    out: List[Dict[str, str]] = []
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>([\s\S]*?)</a>', blk):
        href, inner = m.group(1), m.group(2)
        name = _strip_tags(inner)
        if not name:
            continue
        node = ""
        nm = re.search(r'node=(\d+)', href) or re.search(r'/b/[^"]*?/(\d{6,})', href)
        if nm:
            node = nm.group(1)
        out.append({"id": node, "name": name, "nativeName": name})
    return out


def _parse_reviews(html_text: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Parse bounded public review cards; reviewer identities are intentionally omitted."""
    
    
    current_starts = [
        match.start()
        for match in re.finditer(
            r'(?=<div[^>]+data-hook="reviewContainer"[^>]*>)', html_text, flags=re.I
        )
    ]
    if current_starts:
        chunks = [
            html_text[start : current_starts[index + 1] if index + 1 < len(current_starts) else len(html_text)]
            for index, start in enumerate(current_starts)
        ]
    else:
        chunks = re.split(
            r'(?=<div[^>]+id="customer_review-[^"]+")', html_text, flags=re.I
        )[1:]
    reviews: List[Dict[str, Any]] = []
    seen_ids = set()
    for chunk in chunks:
        review_id_match = re.search(r'data-reviewid="([^"]+)"', chunk, re.I) or re.search(
            r'id="customer_review-([^"]+)"', chunk, re.I
        )
        rating_match = re.search(
            r'data-hook="(?:review-star-rating|cmps-review-star-rating)"[\s\S]{0,500}?'
            r'([\d.,]+)\s+(?:out of|von|sur|su|de)\s+5',
            chunk,
            re.I,
        )
        title_match = re.search(
            r'data-hook="(?:review-title|reviewTitle)"[^>]*>([\s\S]{0,1800}?)'
            r'</(?:a|h5)>',
            chunk,
            re.I,
        )
        date_match = re.search(
            r'data-hook="review-date"[^>]*>([\s\S]{0,700}?)</span>', chunk, re.I
        )
        body_match = re.search(
            r'data-hook="review-body"[\s\S]{0,500}?<span[^>]*>'
            r'([\s\S]{0,6000}?)</span>',
            chunk,
            re.I,
        )
        if not body_match:
            body_match = re.search(
                r'data-hook="reviewRichContentContainer"[^>]*>'
                r'([\s\S]{0,6000}?)</div>',
                chunk,
                re.I,
            )
        if not (review_id_match and (title_match or body_match)):
            continue
        review_id = review_id_match.group(1)[:160]
        if review_id in seen_ids:
            continue
        seen_ids.add(review_id)
        rating = None
        if rating_match:
            try:
                rating = float(rating_match.group(1).replace(",", "."))
            except ValueError:
                pass
        title_html = title_match.group(1) if title_match else ""
        title_html = re.sub(
            r'<span[^>]+class="a-icon-alt"[^>]*>[\s\S]*?</span>',
            " ",
            title_html,
            flags=re.I,
        )
        reviews.append(
            {
                "id": review_id,
                "rating": rating,
                "title": _strip_tags(title_html)[:500],
                "dateText": _strip_tags(date_match.group(1))[:300] if date_match else "",
                "verifiedPurchase": bool(
                    re.search(r'data-hook="avp-badge"', chunk, re.I)
                ),
                "body": _strip_tags(body_match.group(1))[:3000] if body_match else "",
            }
        )
        if len(reviews) >= max(1, min(int(limit), 20)):
            break
    return reviews


def fetch_product_reviews(
    asin: str,
    country: str = "GB",
    *,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """Fetch the first public review page, newest first, with a bounded result."""
    country = (country or "GB").upper()
    domain = DOMAIN_BY_COUNTRY.get(country)
    if not domain:
        raise ValueError(f"不支持的站点: {country}")
    url = f"https://www.{domain}/product-reviews/{asin}?sortBy=recent&pageNumber=1"
    reviews = _parse_reviews(_fetch_html(url, country), limit=limit)
    if reviews:
        return reviews
    
    
    detail_url = f"https://www.{domain}/dp/{asin}?th=1&psc=1"
    return _parse_reviews(_fetch_html(detail_url, country), limit=limit)


def fetch_product_details(asin: str, country: str = "GB") -> Dict[str, Any]:
    """抓单 ASIN 详情。返回形态对齐 RapidAPI /product-details 的 data 段
    (可直接喂 normalize_competitor_data);额外带 category_path(根→叶含节点 id)。"""
    country = (country or "GB").upper()
    domain = DOMAIN_BY_COUNTRY.get(country)
    if not domain:
        raise ValueError(f"不支持的站点: {country}")
    url = f"https://www.{domain}/dp/{asin}?th=1&psc=1"
    html_text = _fetch_html(url, country)

    title = _parse_title(html_text)
    if not title:
        raise AmazonBlocked(f"未解析到标题(疑似软拦截或 ASIN 无效): {asin}")

    rating, num_ratings = _parse_rating(html_text)
    return {
        "asin": asin,
        "product_title": title,
        "product_byline": _parse_byline(html_text),
        "product_price": _parse_price(html_text),
        "product_original_price": "",
        "currency": {"GB": "£", "UK": "£", "US": "$", "DE": "€", "FR": "€", "IT": "€",
                     "ES": "€", "NL": "€", "JP": "¥", "CA": "C$", "AU": "A$"}.get(country, ""),
        "product_star_rating": rating,
        "product_num_ratings": num_ratings,
        "about_product": _parse_bullets(html_text),
        "product_description": _parse_description(html_text),
        "product_photos": _parse_images(html_text),
        "product_information": {},
        "category_path": _parse_breadcrumbs(html_text),
        "is_best_seller": False,
        "is_amazon_choice": False,
        "product_url": url,
        "source": "self-scraper",
    }
