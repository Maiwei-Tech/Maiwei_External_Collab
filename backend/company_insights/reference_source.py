"""Bounded, read-only link/reference projection. No external calls or financial scans."""
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import defaultdict

from perf_cache import TTLCache
from .service import _rows
from .similarity import sku_key
from .references import reference_asins

CACHE = TTLCache(ttl=600, max_entries=2)
LIMIT = 20000


def load_source(conn, shops):
    if not shops:
        return {'rows': [], 'profiles': {}, 'references': {}, 'sellerStates': {}, 'asOf': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()}
    ids = [str(s['sid']) for s in shops]
    cohort = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(8000) */ DISTINCT local_sku
        FROM listing WHERE sid IN :sids AND is_delete=0 AND NULLIF(TRIM(local_sku),'') IS NOT NULL
        AND (parent_asin IS NULL OR parent_asin='' OR parent_asin<>asin)
        ORDER BY local_sku LIMIT 50001""", {'sids': ids}, ('sids',))
    if len(cohort) > 50000:
        raise ValueError('引用商品目录超过50000款，请选择经营模式、国家或小组后重试；未按截断数据统计。')
    profiles, references = {}, defaultdict(list)
    skus = sorted({sku_key(r['local_sku']) for r in cohort})
    for start in range(0, len(skus), 500):
        params = {'skus': skus[start:start+500]}
        for table, suffix in [('listing_product_master', ''), ('listing_copy_versions', ' AND is_current=1')]:
            for p in _rows(conn, f"""SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku,competitor_asin
                FROM {table} WHERE sku IN :skus{suffix}""", params, ('skus',)):
                references[str(p['sku']).strip().upper()].append(p.get('competitor_asin') or '')
    
    asin_keys = {sku: {asin for value in values for market, asin in reference_asins(value)} for sku, values in references.items()}
    asins = sorted(set().union(*asin_keys.values())) if asin_keys else []
    if len(asins) > 50000:
        raise ValueError('竞品参考过多，请选择国家或小组后重试。')
    sql = """SELECT /*+ MAX_EXECUTION_TIME(8000) */ listing_id,sid,local_sku,asin,seller_sku,
        local_name,item_name AS name,small_image_url AS image,listing_date,open_date_display
        FROM listing WHERE sid IN :sids AND is_delete=0 AND NULLIF(TRIM(local_sku),'') IS NOT NULL
        AND (parent_asin IS NULL OR parent_asin='' OR parent_asin<>asin) AND {field} IN :keys
        ORDER BY sid,local_sku,listing_id LIMIT 20001"""
    rows = []
    for start in range(0, len(asins), 500):
        rows.extend(_rows(conn, sql.format(field='asin'), {'sids': ids, 'keys': asins[start:start+500]}, ('sids','keys')))
        if len(rows) > LIMIT:
            raise ValueError('匹配的竞品链接超过20000条，请缩小国家或小组范围。')
    found = {sku_key(r['asin']) for r in rows}
    related = sorted(sku for sku, values in asin_keys.items() if values & found)
    for start in range(0, len(related), 500):
        rows.extend(_rows(conn, sql.format(field='local_sku'), {'sids': ids, 'keys': related[start:start+500]}, ('sids','keys')))
        if len(rows) > LIMIT:
            raise ValueError('对照链接超过20000条，请缩小国家或小组范围。')
    rows = list({(str(r['sid']), r.get('listing_id'), r.get('seller_sku'), r.get('asin'), r['local_sku']):r for r in rows}.values())
    needed = sorted({sku_key(r['local_sku']) for r in rows})
    for start in range(0, len(needed), 500):
        for p in _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ sku,product_name,pic_url
            FROM productList WHERE sku IN :skus ORDER BY id""", {'skus': needed[start:start+500]}, ('skus',)):
            profiles[sku_key(p['sku'])] = p
    directory = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid,Shop_Name AS name,
        Amazon_Store_id AS seller_id,marketplace_id FROM amz_shop_list WHERE sid IN :sids""", {'sids': ids}, ('sids',))
    
    auth = _rows(conn, """SELECT /*+ MAX_EXECUTION_TIME(5000) */ name,marketplace_id,seller_id
        FROM sp_shop_auth WHERE name IN :names AND is_active=1""", {'names': [s['name'] for s in shops]}, ('names',))
    auth_ids = defaultdict(set)
    for a in auth:
        if str(a.get('seller_id') or '').strip():
            auth_ids[(a['name'], a['marketplace_id'])].add(str(a['seller_id']).strip())
    states = {}
    for s in directory:
        seller = str(s.get('seller_id') or '').strip()
        expected = auth_ids[(s['name'], s['marketplace_id'])]
        states[str(s['sid'])] = 'verified' if seller and expected == {seller} else 'mismatch' if seller and len(expected) == 1 else 'unverified'
    return {'rows': rows, 'profiles': profiles, 'references': dict(references), 'sellerStates': states,
            'asOf': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()}
