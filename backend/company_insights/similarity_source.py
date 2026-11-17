"""Scoped catalog reads and bounded explicit image recognition, without database-held network calls."""
import asyncio
from collections import defaultdict
from hashlib import sha256
import math
from perf_cache import TTLCache

from .service import _rows
from .similarity import products_from_rows, scan_key, sku_key, IMAGE_SCORE
from . import similarity_store as store

CATALOG_LIMIT = 20000
CATALOG_CACHE = TTLCache(ttl=600, max_entries=4)


def load_catalog(conn, shops):
    if not shops:
        return {}
    offers = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ sid,local_sku,asin,parent_asin,seller_sku,
        local_name,item_name AS name,small_image_url AS image FROM listing
        WHERE sid IN :sids AND status=1 AND is_delete=0 AND NULLIF(TRIM(local_sku),'') IS NOT NULL
          AND (parent_asin IS NULL OR parent_asin='' OR parent_asin<>asin)
        ORDER BY sid,local_sku,listing_id LIMIT 20001""", {"sids": [str(s['sid']) for s in shops]}, ("sids",))
    if len(offers) > CATALOG_LIMIT:
        raise ValueError("当前货盘超过20000条链接，请先选择精铺／铺货、国家或小组缩小范围，再计算完整雷同率。")
    skus = sorted({sku_key(r['local_sku']) for r in offers})
    profiles, masters = [], []
    for start in range(0, len(skus), 500):
        params = {"skus": skus[start:start + 500]}
        profiles.extend(_rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku,product_name,pic_url,
            product_developer,product_developer_uid,create_time FROM productList WHERE sku IN :skus ORDER BY id""", params, ("skus",)))
        master = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku,competitor_asin
            FROM listing_product_master WHERE sku IN :skus""", params, ("skus",))
        copies = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku,competitor_asin
            FROM listing_copy_versions WHERE sku IN :skus AND is_current=1""", params, ("skus",))
        copy_refs = defaultdict(list)
        for c in copies:
            copy_refs[sku_key(c['sku'])].append(c.get('competitor_asin') or '')
        indexed = {sku_key(m['sku']): m for m in master}
        for sku in params['skus']:
            masters.append({"sku": sku, "competitor_asin": indexed.get(sku, {}).get('competitor_asin'),
                            "copy_competitor": ' '.join(copy_refs[sku])})
    return products_from_rows(offers, profiles, masters)


def _image_bytes(url):
    from local_image_store import read_local_product_image, find_source
    from listing.services.image_local_backup import resolve_local_backup_file
    from image_search.service import validate_image_upload, MAX_IMAGE_BYTES
    from PIL import Image
    from io import BytesIO
    from urllib.parse import urlsplit
    import requests
    
    if url.startswith('/static/product-images/'):
        mime, content = read_local_product_image(url, max_bytes=MAX_IMAGE_BYTES)
    else:
        source = find_source(url, verify=True)
        path = source or resolve_local_backup_file(url)
        if path:
            if path.stat().st_size > MAX_IMAGE_BYTES:
                raise ValueError('image_too_large')
            content = path.read_bytes()
            with Image.open(BytesIO(content)) as image:
                mime = Image.MIME.get(image.format, '')
        else:
            host = (urlsplit(url).hostname or '').lower()
            allowed = ('media-amazon.com', 'ssl-images-amazon.com', 'alicdn.com', 'imgdb.cn', 'imgdb.cc', 'imgdd.cc', 'imgos.cn', 'superbed.cc')
            if not any(host == suffix or host.endswith('.' + suffix) for suffix in allowed):
                raise ValueError('image_source_requires_local_copy')
            with requests.Session() as client:
                client.trust_env = False
                with client.get(url, timeout=(4, 12), allow_redirects=False, stream=True) as response:
                    if response.status_code != 200:
                        raise ValueError('image_download_failed')
                    chunks, size = [], 0
                    for chunk in response.iter_content(65536):
                        size += len(chunk)
                        if size > MAX_IMAGE_BYTES:
                            raise ValueError('image_too_large')
                        chunks.append(chunk)
                    content = b''.join(chunks)
                    mime = response.headers.get('Content-Type', '').split(';')[0].strip().lower()
    suffix = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp', 'image/bmp': '.bmp'}.get(mime, '')
    filename = 'product' + suffix
    validate_image_upload(filename, mime, content)
    with Image.open(BytesIO(content)) as image:
        if image.width < 64 or image.height < 64:
            raise ValueError('image_too_small')
        if image.width * image.height > 50_000_000:
            raise ValueError('image_too_large')
        image.verify()
    return filename, mime, content


def scan_batch(products, actor, max_images=3):
    from image_search.service import search_upstream, derive_sku
    scans = store.load_scans([scan_key(p) for p in products.values() if p['image']])
    receipts = []
    for p in sorted(products.values(), key=lambda p: p['sku']):
        key = scan_key(p)
        if not p['image'] or key in scans:
            continue
        if len(receipts) == max_images:
            break
        token = store.claim(key, p['sku'], actor)
        if token is None:
            continue
        digest = None
        try:
            filename, mime, content = _image_bytes(p['image'])
            digest = sha256(content).hexdigest()
            payload = asyncio.run(search_upstream(content=content, filename=filename, content_type=mime,
                top_k=50, search_mode='whole', timeout=20))
            raw = payload.get('results')
            if not isinstance(raw, list) or len(raw) > 50:
                raise ValueError('invalid_search_response')
            matches = []
            for hit in raw:
                score = float(hit['score'])
                if not math.isfinite(score) or not 0 <= score <= 1:
                    raise ValueError('invalid_search_score')
                sku = sku_key(hit.get('sku_code') or derive_sku(hit.get('path')))
                if sku and sku != p['sku'] and score >= IMAGE_SCORE:
                    matches.append({'sku': sku, 'score': score})
            store.finish(key, token, actor, p['sku'], matches=matches, digest=digest)
            receipts.append({'sku': p['sku'], 'status': 'ok'})
        except Exception as exc:
            
            code = getattr(exc, 'code', None) or (str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
            code = code if code in {'image_too_large', 'image_too_small', 'image_source_requires_local_copy', 'image_download_failed',
                'invalid_search_response', 'invalid_search_score', 'SERVICE_UNREACHABLE', 'UPSTREAM_TIMEOUT'} else 'image_scan_failed'
            store.finish(key, token, actor, p['sku'], digest=digest, error=code)
            receipts.append({'sku': p['sku'], 'status': 'failed', 'reason': code})
    return receipts
