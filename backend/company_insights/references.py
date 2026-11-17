"""Directed competitor references and recorded link dates; never a plagiarism verdict."""
from collections import Counter, defaultdict
from datetime import date, datetime
from hashlib import sha256
import re
from urllib.parse import urlsplit

from .similarity import asin_refs, image_url, sku_key

STATUSES = {
    'later': '引用方后上架', 'earlier': '引用方先上架', 'same_day': '双方同日上架',
    'same': '同一运营名下', 'pending': '时间或人员待核对', 'mismatch': '店铺卖家身份冲突',
}
REFERENCE_URL = re.compile(r'https?://[^\s,，;；]+|(?<![a-z0-9.-])(?:www\.)?amazon\.(?:com\.au|co\.uk|com\.be|com|ca|de|fr|it|es|nl|be|pl|se|ie)/[^\s,，;；]+', re.I)


def name_key(value):
    return re.sub(r'\s+', '', str(value or '')).casefold()


def reference_asins(value):
    raw = str(value or '')
    result = set()
    domains = {'com.au':'AU','co.uk':'UK','com':'US','ca':'CA','de':'DE','fr':'FR','it':'IT',
               'es':'ES','nl':'NL','com.be':'BE','be':'BE','pl':'PL','se':'SE','ie':'IE'}
    for match in REFERENCE_URL.finditer(raw):
        url = match.group()
        try:
            host = (urlsplit(url if '://' in url else 'https://' + url).hostname or '').lower()
        except ValueError:
            host = ''
        market = next((site for suffix,site in domains.items()
                       if host == 'amazon.'+suffix or host.endswith('.amazon.'+suffix)), '未记录竞品站点')
        result.update((market, asin) for _,asin in asin_refs(url))
    remainder = REFERENCE_URL.sub(' ', raw)
    result.update(('未记录竞品站点', asin) for _,asin in asin_refs(remainder))
    return result


def identity_map(users, aliases, confirmed_legacy=None):
    names, canonical = defaultdict(set), {}
    roster = {row[0]: (str(row[1] or '').strip(), row[2] if len(row)>2 else None) for row in users}
    redirects = {}
    for old, current in (confirmed_legacy or {}).items():
        try:
            old, current = int(old), int(current)
        except (TypeError, ValueError):
            continue
        legacy, active = roster.get(old), roster.get(current)
        if legacy and active and legacy[1] is False and active[1] is True and legacy[0] and legacy[0] == active[0]:
            redirects[old] = current
    for uid, (name, enabled) in roster.items():
        uid = redirects.get(uid, uid)
        canonical[uid] = str(name or '').strip()
        if name_key(name):
            names[name_key(name)].add(uid)
    for uid, alias in aliases:
        uid = redirects.get(uid, uid)
        if name_key(alias):
            names[name_key(alias)].add(uid)
    return {name: {'id': 'uid:' + str(next(iter(ids))), 'name': canonical[next(iter(ids))]}
            for name, ids in names.items() if len(ids) == 1 and next(iter(ids)) in canonical}


def link_date(row, today):
    """Use marketplace calendar dates. Preserve missing, conflicting and future values."""
    raw = str(row.get('listing_date') or '').strip()
    display = str(row.get('open_date_display') or '').strip()
    def parse(value):
        if not re.match(r'^\d{4}-\d{2}-\d{2}(?:$|[ T])', value):
            return None
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    value, shown = parse(raw), parse(display)
    if raw and value is None:
        return None, '日期格式异常'
    if value and shown and value != shown:
        return None, '两个上架日期记录不一致'
    value = value or shown
    if not value:
        return None, '缺少链接上架记录'
    if value > today:
        return None, '上架日期晚于数据日期'
    return value.isoformat(), ''


def _person(shop, identities):
    name = str(shop.get('operator') or '').strip()
    person = identities.get(name_key(name))
    return ({**person, 'verified': True} if person else
            {'id': 'unverified:' + str(shop['sid']), 'name': name or '未登记运营', 'verified': False})


def _side(rows, profiles, shops, identities, today):
    links, errors = [], set()
    person = _person(shops[rows[0]['sid']], identities)
    for row in rows:
        shop, sku = shops[row['sid']], sku_key(row['local_sku'])
        day, issue = link_date(row, today)
        if issue:
            errors.add(issue)
        profile = profiles.get(sku, {})
        listed_image = image_url(row.get('image'))
        archive_image = image_url(profile.get('pic_url'))
        links.append({'id': str(row.get('listing_id') or ''), 'sid': row['sid'], 'shop': shop['name'],
            'sku': sku, 'asin': sku_key(row.get('asin')), 'msku': str(row.get('seller_sku') or ''),
            'name': row.get('local_name') or profile.get('product_name') or row.get('name') or sku,
            'image': listed_image or archive_image, 'archiveImage': archive_image,
            'imageSource': '链接商品图' if listed_image else '商品档案图' if archive_image else '未记录图片',
            'listedOn': day, 'dateIssue': issue,
            'rawDate': str(row.get('listing_date') or row.get('open_date_display') or ''),
            'sellerState': shop.get('sellerState', 'unverified')})
    links.sort(key=lambda r: (r['listedOn'] is None, r['listedOn'] or '', r['shop'], r['sku'], r['msku']))
    return {'person': person, 'links': links, 'shops': sorted({r['shop'] for r in links}),
            'skus': sorted({r['sku'] for r in links}), 'listedOn': links[0]['listedOn'],
            'dateIssues': sorted(errors), 'preview': links[0]}


def build_report(rows, profiles, references, shops, identities, today):
    shop_map = {str(s['sid']): s for s in shops}
    offers = [dict(r, sid=str(r['sid']), local_sku=sku_key(r.get('local_sku')))
              for r in rows if str(r['sid']) in shop_map and sku_key(r.get('local_sku'))]
    by_source, by_asin = defaultdict(list), defaultdict(lambda: defaultdict(list))
    for row in offers:
        shop = shop_map[row['sid']]
        if shop['site'] == 'UNKNOWN':
            continue
        actor = _person(shop, identities)['id']
        by_source[(row['local_sku'], shop['site'], actor)].append(row)
        if sku_key(row.get('asin')):
            by_asin[(shop['site'], sku_key(row['asin']))][actor].append(row)
    groups, raw_hits, link_members = {}, 0, 0
    for (sku, site, actor), source_rows in by_source.items():
        own_keys = {(r['sid'], r.get('seller_sku'), sku_key(r.get('asin'))) for r in source_rows}
        normalized = {(site if market == '未记录竞品站点' else market, asin)
                      for value in references.get(sku, []) for market, asin in reference_asins(value)}
        for market, asin in sorted(normalized):
            
            owners = by_asin.get((market, asin), {})
            for peer, target_rows in owners.items():
                targets = [r for r in target_rows if
                           (r['sid'], r.get('seller_sku'), sku_key(r.get('asin'))) not in own_keys] if peer == actor else target_rows
                if not targets:
                    continue
                key = (sku, site, market, asin, actor, peer)
                groups[key] = {'source': source_rows, 'target': targets}
                raw_hits += len(source_rows) * len(targets)
                link_members += len(source_rows) + len(targets)
                if len(groups) > 10000 or link_members > 100000:
                    raise ValueError('引用对照组合过多，请选择国家或小组缩小范围；未返回截断统计。')
    pairs = []
    for key, group in sorted(groups.items()):
        sku, site, market, asin, actor, peer = key
        source = _side(group['source'], profiles, shop_map, identities, today)
        target = _side(group['target'], profiles, shop_map, identities, today)
        reasons, delta = [], None
        seller_states = {r['sellerState'] for side in (source, target) for r in side['links']}
        if 'mismatch' in seller_states:
            status, reasons = 'mismatch', ['店铺档案卖家编号与已保存授权不一致，暂不比较先后']
        elif not source['person']['verified'] or not target['person']['verified']:
            status, reasons = 'pending', ['运营姓名未能唯一匹配人员目录']
        elif actor == peer:
            status = 'same'
        elif site != market:
            status, reasons = 'pending', ['双方链接站点不同，暂不比较当地上架日']
        elif source['dateIssues'] or target['dateIssues']:
            status = 'pending'
        else:
            delta = (date.fromisoformat(source['listedOn']) - date.fromisoformat(target['listedOn'])).days
            status = 'later' if delta > 0 else 'earlier' if delta < 0 else 'same_day'
        reasons += source['dateIssues'] + target['dateIssues']
        pairs.append({'id': sha256('\n'.join(key).encode()).hexdigest()[:24], 'sourceSku': sku,
            'site': site, 'referenceSite': market, 'referenceAsin': asin,
            'status': status, 'statusLabel': STATUSES[status], 'days': delta,
            'reasons': sorted(set(reasons)), 'sellerState': 'mismatch' if 'mismatch' in seller_states else
                'verified' if seller_states == {'verified'} else 'unverified',
            'source': source, 'target': target})
    counts = Counter(p['status'] for p in pairs)
    after = [p for p in pairs if p['status'] == 'later']
    people, paths = {}, {}
    for pair in after:
        caller, peer = pair['source']['person'], pair['target']['person']
        row = people.setdefault(caller['id'], {**caller, 'count': 0})
        row['count'] += 1
        route = paths.setdefault((peer['id'], caller['id']), {'target': peer, 'source': caller, 'count': 0})
        route['count'] += 1
    pairs.sort(key=lambda p: (-abs(p['days'] or 0), p['sourceSku'], p['referenceAsin'], p['id']))
    return {'summary': {'total': len(pairs), 'rawHits': raw_hits, 'sourceProducts': len({p['sourceSku'] for p in pairs}),
                **{key: counts[key] for key in STATUSES},
                'unverifiedSeller': sum(p['sellerState'] == 'unverified' for p in pairs),
                'dateAnomalies': sum(bool(p['source']['dateIssues'] or p['target']['dateIssues']) for p in pairs)},
            'people': sorted(people.values(), key=lambda p: (-p['count'], p['name'], p['id'])),
            'paths': sorted(paths.values(), key=lambda p: (-p['count'], p['target']['name'], p['source']['name'])),
            'pairs': pairs, 'statuses': [{'value': key, 'label': label, 'count': counts[key]} for key, label in STATUSES.items()],
            'notes': [
                '按来源SKU、竞品ASIN、双方站点和双方已确认人员合并店铺；组数不等于产品数或抄袭数量。',
                '引用仅表示商品档案或当前文案中的竞品字段；未记录引用发生时间，不能据上架先后认定谁抄谁。',
                '日期是所选可见链接的已记录最早上架日，非首次有货或首单日期；缺失、未来或冲突日期不参与不同人员先后比较。',
                '人员以本次查询的店铺运营和人员目录为准，重名或身份不明的单列待核对，不用于认定历史责任。',
                '参考未记国家时，按引用方店铺本站寻找线索；明确不同站点的双方不直接比较当地上架日。',
                '卖家身份只比对店铺档案与已保存授权；未独立核对Amazon当前跟卖或商标归属。',
                '范围是所选可见店铺已绑定SKU的非删除、非父体链接，包含停售；未绑定店铺的商品不计入。',
                '竞品在本次可见店铺未匹配，可能是外部商品、无权查看或资料未同步，不等于商品不存在。']}
