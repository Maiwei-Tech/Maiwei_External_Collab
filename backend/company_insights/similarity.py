"""Direct, explainable overlap evidence. No transitive product identity inference."""
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

KINDS = {"sku": "同一本地 SKU", "asin": "同站点销售 ASIN", "competitor": "相同竞品 ASIN",
         "image": "相同图片地址", "visual": "图搜外观近似"}
IMAGE_SCORE = .90  


def opened_at(value):
    if value in (None, ''):
        return None
    try:
        raw = str(value)
        if re.fullmatch(r'\d{10}|\d{13}', raw):
            return datetime.fromtimestamp(float(raw) / (1000 if len(raw) == 13 else 1), ZoneInfo('Asia/Shanghai')).isoformat()
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(raw.replace('Z', '+00:00'))
        return parsed.isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def sku_key(value):
    return str(value or "").strip().upper()


def image_url(value):
    """Keep the full resource identity, including query; never guess URL equivalence."""
    if isinstance(value, dict):
        return next((url for key in ("pic_url", "url", "image_url") if (url := image_url(value.get(key)))), "")
    if isinstance(value, list):
        return next((url for item in value if (url := image_url(item))), "")
    value = str(value or "").strip()
    if value.startswith(("[", "{")):
        try:
            return image_url(json.loads(value))
        except ValueError:
            return ""
    if len(value) > 2048 or re.search(r"no[-_ ]?image|placeholder|default[-_]?(image|product)", value, re.I):
        return ""
    if re.fullmatch(r"/static/product-images/[a-f0-9/]+\.(jpg|png|webp|gif)", value):
        return value
    try:
        p = urlsplit(value)
        if p.scheme in ("https", "http") and p.hostname and not p.username and not p.password:
            return value
    except ValueError:
        pass
    return ""


def asin_refs(value):
    
    value = str(value or "").upper()
    market = "未记录竞品站点"
    match = re.search(r"AMAZON\.(COM\.AU|CO\.UK|COM|CA|DE|FR|IT|ES|NL|BE|PL|SE|IE)", value)
    if match:
        market = {"COM.AU": "AU", "CO.UK": "UK", "COM": "US"}.get(match[1], match[1])
    return {(market, a) for a in re.findall(r"(?<![A-Z0-9])(B0[A-Z0-9]{8}|[0-9]{9}[0-9X])(?![A-Z0-9])", value)}


def products_from_rows(offers, profiles, masters):
    profiles = {sku_key(row["sku"]): row for row in profiles}
    masters = {sku_key(row["sku"]): row for row in masters}
    products = {}
    for row in offers:
        key = sku_key(row.get("local_sku"))
        if not key:
            continue
        profile, master = profiles.get(key, {}), masters.get(key, {})
        if key not in products:
            products[key] = {"sku": key, "name": profile.get("product_name") or row.get("local_name") or row.get("name") or key,
                "image": image_url(profile.get("pic_url")) or image_url(row.get("image")),
                "developer": str(profile.get("product_developer") or "未登记开品人"),
                "developerId": str(profile.get('product_developer_uid') or ''),
                "openedAt": opened_at(profile.get("create_time")),
                "refs": sorted(asin_refs(master.get("competitor_asin")) | asin_refs(master.get("copy_competitor"))),
                "offers": []}
        products[key]["offers"].append({"sid": str(row["sid"]), "asin": sku_key(row.get("asin")),
            "sellerSku": row.get("seller_sku"), "image": image_url(row.get("image")),
            "parentAsin": sku_key(row.get('parent_asin')) if row.get('parent_asin') != row.get('asin') else ''})
    return products


def scan_key(product):
    return sha256((product["sku"] + "\n" + product["image"]).encode()).hexdigest()


def evidence_groups(products, shops, scans, same_site=True):
    shop_map = {shop["sid"]: shop for shop in shops}
    buckets = defaultdict(set)
    scores = {}
    for sku, product in products.items():
        for offer in product["offers"]:
            shop = shop_map.get(offer["sid"])
            if shop is None:
                continue
            region = shop["site"] if same_site else "all"
            node = (offer["sid"], sku)
            buckets[("sku", region, sku)].add(node)
            if offer["asin"]:
                
                buckets[("asin", shop["site"], offer["asin"])].add(node)
            for market, asin in product["refs"]:
                buckets[("competitor", region, market + ":" + asin)].add(node)
            for url in {product["image"], offer["image"]} - {""}:
                buckets[("image", region, url)].add(node)
    
    for sku, product in products.items():
        scan = scans.get(scan_key(product), {})
        for hit in scan.get("matches", []):
            other = sku_key(hit.get("sku"))
            score = hit.get("score")
            if other == sku or other not in products or not isinstance(score, (int, float)) or not IMAGE_SCORE <= score <= 1:
                continue
            pair = " / ".join(sorted((sku, other)))
            regions = {shop_map[o["sid"]]["site"] if same_site else "all" for o in product["offers"]}
            for region in regions:
                key = ("visual", region, pair)
                for p in (product, products[other]):
                    buckets[key].update((o["sid"], p["sku"]) for o in p["offers"]
                        if not same_site or shop_map[o["sid"]]["site"] == region)
                scores[key] = max(scores.get(key, 0), score)
    groups = []
    for key, nodes in buckets.items():
        if len({sid for sid, sku in nodes}) < 2:
            continue
        if key[0] != "sku" and len({sku for sid, sku in nodes}) < 2:
            continue
        gid = sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:24]
        groups.append({"id": gid, "kind": key[0], "label": KINDS[key[0]], "reference": key[2],
                       "region": key[1], "score": scores.get(key), "nodes": sorted(nodes)})
    return sorted(groups, key=lambda g: (-len(g["nodes"]), g["kind"], g["id"]))


def _rank_row(identity, label, nodes, common, candidates, cross_operator, products, scans, **extra):
    size = len(nodes)
    skus = {sku for sid, sku in nodes}
    checked = sum(scan_key(products[sku]) in scans for sku in skus if products[sku]["image"])
    return {"id": identity, "name": label, "products": size, "sharedProducts": len(nodes & common),
        "candidateProducts": len(nodes & candidates), "crossOperatorProducts": len(nodes & cross_operator),
        "sharedRate": len(nodes & common) / size if size else None,
        "candidateRate": len(nodes & candidates) / size if size else None,
        "withCompetitor": sum(bool(products[sku]["refs"]) for sid, sku in nodes),
        "withImage": sum(bool(products[sku]["image"]) for sid, sku in nodes), "imageChecked": checked, **extra}


def build_report(products, shops, scans, *, same_site=True):
    groups = evidence_groups(products, shops, scans, same_site)
    shop_map = {s["sid"]: s for s in shops}
    families = defaultdict(set)
    family_nodes = defaultdict(set)
    for sku, product in products.items():
        for offer in product['offers']:
            if offer.get('parentAsin'):
                node, family = (offer['sid'], sku), (shop_map[offer['sid']]['site'], offer['parentAsin'])
                families[node].add(family)
                family_nodes[family].add(node)
    common, candidates, cross_operator, cross_developer = set(), set(), set(), set()
    def developer_key(sku):
        p=products[sku]
        return ('uid:'+p['developerId']) if p.get('developerId') else ('name:'+p['developer']) if p['developer'] not in ('','未登记开品人') else ''
    retained = []
    def stats(nodes):
        named = [(str(shop_map[s].get('operator') or '').strip(), k) for s, k in nodes if str(shop_map[s].get('operator') or '').strip()]
        return (len(nodes), Counter(s for s,k in nodes), Counter(k for s,k in nodes), len(named),
                Counter(o for o,k in named), Counter(k for o,k in named), Counter(named))
    def peer_counts(counts, sid, sku, owner, present):
        
        n,sids,skus,nn,owners,named_skus,owner_skus=counts
        return n-sids[sid]-skus[sku]+present, nn-owners[owner]-named_skus[sku]+owner_skus[(owner,sku)]
    def developer_stats(nodes):
        named=[(sid,developer_key(sku)) for sid,sku in nodes if developer_key(sku)]
        return len(named),Counter(sid for sid,dev in named),Counter(dev for sid,dev in named),Counter(named)
    def other_developers(counts,sid,developer):
        
        n,sids,devs,pairs=counts
        return n-sids[sid]-devs[developer]+pairs[(sid,developer)]
    for group in groups:
        nodes = group["nodes"]
        if group["kind"] == "sku":
            common.update(nodes)
            retained.append(group)
            continue
        counts, node_set, related_counts = stats(nodes), set(nodes), {}
        dev_counts, related_dev_counts=developer_stats(nodes),{}
        has_candidate = False
        for sid, sku in nodes:
            owner = str(shop_map[sid].get('operator') or '').strip()
            count, other_owners = peer_counts(counts, sid, sku, owner, 1)
            developer=developer_key(sku)
            other_devs=other_developers(dev_counts,sid,developer) if developer else 0
            key = tuple(sorted(families[(sid,sku)]))
            if key:
                if key not in related_counts:
                    related = set().union(*(family_nodes[f] for f in key)) & node_set
                    related_counts[key] = stats(related)
                    related_dev_counts[key]=developer_stats(related)
                normal, normal_owners = peer_counts(related_counts[key], sid, sku, owner, 1)
                count -= normal
                other_owners -= normal_owners
                if developer:
                    other_devs-=other_developers(related_dev_counts[key],sid,developer)
            if count > 0:
                candidates.add((sid, sku))
                has_candidate = True
            if owner and other_owners > 0:
                cross_operator.add((sid, sku))
            if developer and other_devs>0:
                cross_developer.add((sid,sku))
        if has_candidate:
            retained.append(group)
    by_shop, by_operator = defaultdict(set), defaultdict(set)
    for sku, product in products.items():
        for offer in product["offers"]:
            by_shop[offer["sid"]].add((offer["sid"], sku))
    ranks = [_rank_row(s["sid"], s["name"], by_shop[s["sid"]], common, candidates, cross_operator, products, scans,
             site=s["site"], operator=s.get("operator") or "未登记运营", team=s.get("team") or "未登记小组") for s in shops]
    
    for s in shops:
        by_operator[str(s.get("operator") or "未登记运营")].update(by_shop[s["sid"]])
    operator_rows = []
    for name, nodes in by_operator.items():
        skus = {sku for sid, sku in nodes}
        shared = {sku for sid, sku in nodes & common}
        duplicate = {sku for sid, sku in nodes & cross_operator}
        operator_rows.append({"name": name, "products": len(skus), "sharedProducts": len(shared),
            "candidateProducts": len(duplicate), "candidateRate": len(duplicate) / len(skus) if skus else None,
            "shops": len({sid for sid, sku in nodes})})
    sort = lambda row: (-(row["candidateRate"] or 0), -row["candidateProducts"], row["name"])
    developer_nodes=defaultdict(set)
    for sku,p in products.items():
        if developer_key(sku): developer_nodes[developer_key(sku)].add(sku)
    duplicate_developers={sku for sid,sku in cross_developer}
    developer_rows=[]
    for identity,skus in developer_nodes.items():
        sample=products[min(skus)]
        developer_rows.append({'id':identity,'name':sample['developer'],'sourceId':sample.get('developerId') or None,
            'products':len(skus),'candidateProducts':len(skus & duplicate_developers),
            'candidateRate':len(skus & duplicate_developers)/len(skus),
            'shops':len({o['sid'] for sku in skus for o in products[sku]['offers']})})
    checked = sum(scan_key(p) in scans for p in products.values() if p["image"])
    return {"shops": sorted(ranks, key=sort), "operators": sorted(operator_rows, key=sort),
        "developers":sorted(developer_rows,key=sort), "groups": retained,
        "summary": {"products": len(products), "sharedProducts": len({sku for sid, sku in common}),
            "candidateProducts": len({sku for sid, sku in candidates}), "crossOperatorProducts": len({sku for sid, sku in cross_operator}),
            "crossDeveloperProducts":len(duplicate_developers),
            "withCompetitor": sum(bool(p["refs"]) for p in products.values()),
            "withImage": sum(bool(p["image"]) for p in products.values()), "imageChecked": checked},
        "sameSite": same_site, "imageScoreCutoff": IMAGE_SCORE,
        "notes": ["范围为当前可见店铺在售、非父体、已绑定本地SKU的货盘；同一店铺同SKU的多个MSKU只计一款。",
            "跨店共款率=也在其他可见店铺销售的本地SKU数÷本店SKU数；同SKU分销单列。",
            "不同SKU雷同线索率=与另一店铺不同SKU存在直接证据的本店SKU数÷本店SKU数。每款只计一次，各店分子不可相加。",
            "运营排行按店铺当前登记的运营姓名归组、跨店SKU去重；只统计与其他运营的不同SKU线索，不作为历史开品责任认定。",
            "开品人排行按源系统人员编号归组，缺编号时只按登记姓名归组并标注待核；统计与其他开品人的跨店不同SKU线索。",
            "相同竞品、同图及图搜结果都是复核线索。颜色、尺寸、套装差异及正常分销需人工核对；不据此判定抄袭。",
            "同站点、明确登记同一销售父ASIN的变体关系，已从不同SKU线索中排除；不根据SKU后缀或品名猜变体。",
            "图搜只返回图库前50个近邻，0.90是候选门槛而非同款概率。未识别或未命中不代表没有同款。"]}


def group_detail(group, products, shops, offset=0, limit=50):
    shop_map = {s["sid"]: s for s in shops}
    nodes = group["nodes"]
    if limit == 4:
        
        by_shop = defaultdict(list)
        for node in nodes:
            by_shop[node[0]].append(node)
        queues = list(by_shop.values())
        preview = [queue.pop(0) for queue in queues[:4]]
        preview += [node for queue in queues for node in queue]
        selected_nodes = preview[:4]
    else:
        selected_nodes = nodes[offset:offset + limit]
    rows = []
    for sid, sku in selected_nodes:
        p, shop = products[sku], shop_map[sid]
        rows.append({"sku": sku, "name": p["name"], "image": group['reference'] if group['kind']=='image' else p["image"], "developer": p["developer"],
            "openedAt": p["openedAt"], "sid": sid, "shop": shop["name"], "site": shop["site"],
            "operator": shop.get("operator") or "未登记运营", "competitors": p["refs"],
            "parentAsins": sorted({o.get('parentAsin') for o in p['offers'] if o['sid']==sid and o.get('parentAsin')})})
    return {k: v for k, v in group.items() if k != "nodes"} | {"total": len(nodes), "members": rows}
