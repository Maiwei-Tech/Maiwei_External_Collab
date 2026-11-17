"""On-demand, read-only SP targeting checks. Never infer absence from reports."""
import re
import time
from collections import OrderedDict
from copy import deepcopy
from threading import Lock
from datetime import datetime
from . import amazon_ads

_CACHE = OrderedDict()
_LOCK = Lock()


def cached_check(shop, asin, sku, value=None):
    key = (shop, asin, sku)
    with _LOCK:
        if value is not None:
            _CACHE[key] = (time.monotonic(), deepcopy(value))
            _CACHE.move_to_end(key)
            while len(_CACHE) > 128:
                _CACHE.popitem(last=False)
        found = _CACHE.get(key)
        return deepcopy(found[1]) if found and time.monotonic() - found[0] < 600 else None


def normalize(value):
    return ' '.join(str(value or '').casefold().split())


def matches(term, row, negative=False):
    word = normalize(term)
    keyword = normalize(row.get('keywordText'))
    mode = str(row.get('matchType') or '').upper()
    if keyword:
        if negative and mode == 'NEGATIVE_PHRASE':
            return f' {keyword} ' in f' {word} '
        return keyword == word
    if not re.fullmatch(r'[a-z0-9]{10}', word):
        return False
    expressions = row.get('expression') or []
    return any(str(e.get('type') or '').upper() in ('ASIN_SAME_AS', 'ASINSAMEAS')
               and normalize(e.get('value')) == word for e in expressions if isinstance(e, dict))


def classify(terms, resources, pairs, checked_at):
    result = {}
    for term in terms:
        positive, negative = [], []
        for key, resource in resources.items():
            for row in resource.get('rows', []):
                pair = (str(row.get('campaignId') or ''), str(row.get('adGroupId') or ''))
                campaign_level = key.startswith('campaignNegative')
                if (campaign_level and pair[0] not in {p[0] for p in pairs}) or (not campaign_level and pair not in pairs):
                    continue
                is_negative = 'negative' in key.lower()
                if not matches(term, row, is_negative):
                    continue
                state = str(row.get('state') or 'UNKNOWN').upper()
                if state == 'ARCHIVED':
                    continue
                evidence = dict(campaignId=pair[0], adGroupId='' if campaign_level else pair[1],
                                matchType=row.get('matchType') or 'ASIN_SAME_AS', state=state,
                                text=row.get('keywordText') or term,
                                id=str(row.get('keywordId') or row.get('targetId') or ''))
                (negative if is_negative else positive).append(evidence)
        result[term] = dict(positive=positive, negative=negative, checkedAt=checked_at,
                           complete=all(r['status'] == 'available' for r in resources.values()))
    return result


def read_list(auth, name, mime, body, deadline=None):
    
    token, client, profile = amazon_ads._access_token(auth)
    headers = {'Authorization': f'Bearer {token}', 'Amazon-Advertising-API-ClientId': client,
               'Amazon-Advertising-API-Scope': profile, 'Accept': mime, 'Content-Type': mime}
    rows, next_token = [], None
    for _ in range(10):
        remaining = deadline - time.monotonic() if deadline else 20
        if remaining <= 0:
            raise amazon_ads.AmazonAdsReadError('核验超时，不能确认未添加')
        payload = dict(body, maxResults=100)
        if next_token:
            payload['nextToken'] = next_token
        response = amazon_ads._session().post(amazon_ads._endpoint(auth) + f'/sp/{name}/list',
                                             headers=headers, json=payload, timeout=min(20, remaining))
        if not response.ok:
            raise amazon_ads.AmazonAdsReadError(f'{name} 查询失败（HTTP {response.status_code}）')
        data = response.json()
        result_key = {'targets': 'targetingClauses', 'negativeTargets': 'negativeTargetingClauses'}.get(name, name)
        if (not isinstance(data, dict) or not isinstance(data.get(result_key), list)
                or not all(isinstance(row, dict) for row in data[result_key])):
            raise amazon_ads.AmazonAdsReadError(f'{name} 返回格式不完整')
        rows.extend(data[result_key])
        next_token = data.get('nextToken')
        if not next_token:
            return rows
    raise amazon_ads.AmazonAdsReadError(f'{name} 超出分页上限，不能确认未添加')


def verify(auth, asin, sku, terms):
    deadline = time.monotonic() + 60
    checked = datetime.now().isoformat(timespec='seconds')
    result = dict(checkedAt=checked, status='unavailable', terms={}, errors=[])
    try:
        ads = read_list(auth, 'productAds', 'application/vnd.spProductAd.v3+json',
                        {'asinFilter': {'include': [asin]}, 'stateFilter': {'include': ['ENABLED', 'PAUSED']}}, deadline)
        pairs = {(str(a['campaignId']), str(a['adGroupId'])) for a in ads
                 if str(a.get('asin') or '').upper() == asin.upper()
                 and str(a.get('sku') or '') == sku and str(a.get('state') or '').upper() != 'ARCHIVED'
                 and a.get('campaignId') and a.get('adGroupId')}
    except Exception:
        result['errors'] = ['商品广告关联核验失败，请重试；不能判断是否已添加。']
        return result
    if not pairs or len({p[0] for p in pairs}) > 100:
        result['errors'] = ['未取得可完整核验的商品广告关联，不能判断是否已添加。']
        return result
    resources = {}
    for name, mime in [('keywords', 'spKeyword'), ('targets', 'spTargetingClause'),
                       ('negativeKeywords', 'spNegativeKeyword'),
                       ('campaignNegativeKeywords', 'spCampaignNegativeKeyword'),
                       ('negativeTargets', 'spNegativeTargetingClause')]:
        try:
            rows = read_list(auth, name, f'application/vnd.{mime}.v3+json',
                             {'campaignIdFilter': {'include': sorted({p[0] for p in pairs})},
                              'stateFilter': {'include': ['ENABLED', 'PAUSED']}}, deadline)
            resources[name] = {'status': 'available', 'rows': rows}
        except Exception:
            resources[name] = {'status': 'unavailable', 'rows': []}
            result['errors'].append(f'{name} 未完整读取，请重试')
    result['status'] = 'partial' if result['errors'] else 'available'
    result['terms'] = classify(terms, resources, pairs, checked)
    return result
