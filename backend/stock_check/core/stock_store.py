"""整店查询：本店商品/库存/采购确定 SKU 范围，再复用审批的本店＋公共口径。"""
import base64
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import logging

from sqlalchemy.exc import SQLAlchemyError

from shipping_listing_lookup import lookup_listings
from stock_check.core import runtime as sc
from stock_check.core import stock_query
from stock_check.core.stock_purchase_plans import disabled_metadata, read_purchase_plans
from stock_check.core.stock_reservations import attach_processing_reservations
from stock_check.core.stock_combo_supply import attach_combo_supply
from stock_check.core.stock_locks import attach_stock_locks
from stock_check.core.stock_images import display_image_url
from stock_check.core.stock_lingxing import LingxingError, inventory_rows_by_warehouse
from stock_check.timing import observe
from stock_check.core.stock_store_workbook import build_workbook, download_filename

MAX_STORE_SKUS = 10_000
MAX_CANDIDATES = 50_000
MAX_LISTING_FALLBACK_SKUS = 30
CST = timezone(timedelta(hours=8))
logger = logging.getLogger(__name__)


class InventorySnapshot:
    """每请求每仓构建一次快照；显式小列表只取主品/子件，第二遍明细复用。"""
    def __init__(self, lingxing, wids, *, requested=None, data=None,
                 force_targeted=False, recipe_source=None, identify_combos=True,
                 prefer_grouped=False, allow_missing_products=False):
        self.lingxing = lingxing
        self.rows = {}
        self.by_sku = {}
        self.recipes = {}
        self.products = {}
        self.prepared = set()
        if recipe_source is not None:
            self.recipes.update(recipe_source.recipes)
            self.products.update(recipe_source.products)
            self.prepared.update(recipe_source.prepared)
        if requested is not None and identify_combos:
            self.prepare_recipes([sku for group in requested.values() for sku in group], data,
                                 allow_missing_products=allow_missing_products)
        warehouses = sorted(set(map(str, wids)))
        if requested is not None and warehouses:
            expanded = {}
            for wid in warehouses:
                parents = requested[wid]
                expanded[wid] = list(dict.fromkeys([*parents, *(child for sku in parents
                    for child, _ in self.recipes.get(sku, []))]))
            with observe('inventory_snapshot', 'fetch', warehouses=len(warehouses),
                         requested_skus=sum(map(len, expanded.values()))) as metric:
                rows = inventory_rows_by_warehouse(lingxing, expanded, force_targeted=force_targeted,
                                                   prefer_grouped=prefer_grouped)
                metric['rows'] = sum(map(len, rows.values()))
            for wid in warehouses:
                self._index(wid, rows[wid])
            return
        for wid in warehouses:
            with observe('inventory_snapshot', 'fetch', warehouses=1,
                         requested_skus=0) as metric:
                rows = lingxing.inventory_rows(wid=wid)
                metric['rows'] = len(rows)
            self._index(wid, rows)

    def _index(self, wid, rows):
        self.rows[wid] = rows
        with observe('inventory_processing', 'index', rows=len(rows)):
            index = defaultdict(list)
            for row in rows:
                index[row.get('sku')].append(row)
            self.by_sku[wid] = index

    @classmethod
    def from_database(cls, lingxing, wids, sids, data):
        """同步库存只选名单；保留零量本店记录作为组合母品的归属依据。"""
        snapshot = cls(lingxing, [])
        groups = {str(wid): [] for wid in wids}
        with observe('store_candidates', 'database', warehouses=len(groups)) as metric:
            rows = data._rows("""
                SELECT wid, sku, seller_id, product_valid_num, quantity_receive, product_lock_num FROM cangku
                WHERE wid IN :wids AND seller_id IN :sids
                """, wids=list(groups), sids=['0', *sids])
            for row in rows:
                wid = str(row['wid'])
                if wid not in groups:
                    continue
                groups[wid].append(dict(row, sku=str(row.get('sku') or '').strip(),
                                        seller_id=str(row['seller_id'])))
            metric['rows'] = sum(len(group) for group in groups.values())
        for wid, rows in groups.items():
            snapshot._index(wid, rows)
        return snapshot

    def inventory_rows(self, wid, sku=None):
        return self.rows[str(wid)] if sku is None else self.by_sku[str(wid)].get(sku, [])

    def prepare_recipes(self, skus, data, *, allow_missing_products=False):
        from erp_product_info.payload import ProductPayloadError, normalize_product

        skus = [sku for sku in dict.fromkeys(skus) if sku not in self.prepared]
        if not skus:
            return
        flags = data.combo_flags(skus) if data is not None else {}
        reader = getattr(data, 'product_details', None)
        products, invalid = reader(skus) if callable(reader) else ({}, set())
        for sku in list(products):
            if sku in flags and bool(products[sku]['is_combo']) != flags[sku]:
                invalid.add(sku)
                del products[sku]
        
        wanted = [sku for sku in skus if sku not in products
                  and (flags.get(sku) or sku not in flags or sku in invalid)]
        wanted_set = set(wanted)
        products.update(self.lingxing.batch_products(wanted) if wanted else {})
        for sku in skus:
            if sku not in products and sku not in wanted_set:
                continue
            product = products.get(sku)
            if product is None:
                if allow_missing_products and sku not in flags:
                    self.recipes[sku] = []
                    continue
                raise LingxingError('产品资料未查全，请稍后重试（SKU %s）。' % sc._tag(sku)[:64])
            try:
                normalized = normalize_product(product, sku)
            except ProductPayloadError:
                raise LingxingError('产品 %s 的组合子件资料不完整。' % sc._tag(sku)[:64]) from None
            parts = [(child['sku'], child['quantity']) for child in normalized['combo_product_list']]
            if not normalized['is_combo'] and flags.get(sku):
                raise LingxingError('组合品 %s 的同步资料与领星不一致，请先核对产品资料。' % sc._tag(sku)[:64])
            self.products[sku] = dict(product, **normalized)
            self.recipes[sku] = parts
        self.prepared.update(skus)

    def combo_parts(self, sku):
        return self.recipes.get(sku, [])

    def combo_recipes(self, skus):
        return {sku: self.recipes[sku] for sku in skus if self.recipes.get(sku)}

    def combined(self, wids):
        """网站显式多仓先合并原始数量，再由现役算法算套数；源快照保留真实仓 ID。"""
        source = InventorySnapshot(self.lingxing, [], recipe_source=self)
        
        source._index(wids[0], [dict(row, wid=wids[0]) for wid in wids for row in self.rows.get(wid, [])])
        return source


class SelectedWarehouseData:
    """网站采购一次读全部所选仓，NULL 仓的采购计划只读一次。"""
    def __init__(self, data, wids):
        self.data, self.wids = data, wids

    def open_orders(self, skus, wid):
        return self.data.open_orders(skus, self.wids)

    def open_plans(self, skus, wid):
        return self.data.open_plans(skus, self.wids)


def selection_stock(snapshot, skus, *, selected_wids, wid_for, scope, data, tracer=None, detail='none',
                    include_sources=False):
    """只为显式多仓聚合快照/采购；自动与旧单仓直接走原路径。"""
    source = snapshot.combined(selected_wids) if selected_wids else snapshot
    purchase = SelectedWarehouseData(data, selected_wids) if selected_wids and data is not None else data
    return stock_query.query(source, skus, wid_for=wid_for, store_sid=scope,
                             data=purchase if purchase is not None else source, tracer=tracer, detail=detail,
                             include_sources=include_sources)


def _info():
    return {'name': '', 'pairs': set(), 'stores': set(), 'store_pairs': set()}


def processing_candidates(data, stores, wids, cfg):
    """加工锁定后的子件可用量可能全为0；不能在实时归属核验前丢掉组合。"""
    warehouses = [(cfg.get('warehouse_names') or {}).get(str(wid)) for wid in wids]
    rows = data._rows('''SELECT /*+ MAX_EXECUTION_TIME(8000) */ sku, seller_name, warehouse_name
        FROM process_plan WHERE status IN (1, 2) AND warehouse_name IN :warehouses
          AND COALESCE(seller_name, '') IN :stores LIMIT :limit''',
        warehouses=warehouses, stores=['', *stores], limit=MAX_CANDIDATES + 1)
    if len(rows) > MAX_CANDIDATES:
        raise sc.StockProblem('加工计划候选超过 5 万条，无法确认完整结果。')
    return rows


def local_listing_pairs(data, sid, skus=None):
    sku_filter = " AND local_sku IN :skus" if skus is not None else ""
    params = {"skus": list(skus)} if skus is not None else {}
    rows = data._rows("""
        SELECT local_sku AS sku, seller_sku, fnsku FROM listing
        WHERE sid = :sid AND (is_delete IS NULL OR is_delete IN ('0', ''))
          AND NULLIF(TRIM(local_sku), '') IS NOT NULL
        %s LIMIT :limit""" % sku_filter, sid=str(sid), limit=MAX_CANDIDATES + 1, **params)
    if len(rows) > MAX_CANDIDATES:
        raise sc.StockProblem('店铺商品超过 5 万条，无法确认完整结果，请管理员核对数据。')
    pairs = defaultdict(set)
    for row in rows:
        sku = str(row['sku']).strip()
        pairs[sku].add((str(row.get('seller_sku') or ''), str(row.get('fnsku') or '')))
    return pairs


def resolve_incomplete_listing(sid, expected_by_sku, *, client=None):
    """Resolve only missing codes. A known code must agree with the unique live listing."""
    if not expected_by_sku:
        return {}, {}
    if len(expected_by_sku) > MAX_LISTING_FALLBACK_SKUS:
        reason = f'缺码商品超过 {MAX_LISTING_FALLBACK_SKUS} 个，请分批核对领星店铺编码'
        return {}, dict.fromkeys(expected_by_sku, reason)
    checked = lookup_listings(sid, list(expected_by_sku), client=client)
    resolved, issues = {}, {}
    for sku, expected in expected_by_sku.items():
        result = checked[sku]
        candidates = result['candidates']
        if result['status'] == 'missing':
            issues[sku] = '领星未查到目标店铺与本地 SKU 对应的商品链接'
        elif result['status'] != 'found':
            issues[sku] = '领星商品编码暂未查到结果，请稍后重试'
        elif len(candidates) != 1:
            issues[sku] = '领星返回多个目标店铺商品映射，请核对唯一映射'
        else:
            match = candidates[0]
            pair = match['msku'], match['fnsku']
            if not match['asin'] or not all(pair):
                issues[sku] = '领星的目标店铺商品编码仍不完整'
            elif not codes_compatible(expected, pair):
                issues[sku] = '领星商品编码与已知编码不一致，请核对目标店铺链接'
            else:
                resolved[sku] = pair
    return resolved, issues


def codes_compatible(expected, current):
    """An absent code can be filled, but a nonempty code may not be replaced."""
    return all(not old.strip() or old.strip() == new.strip() for old, new in zip(expected, current))


def export_listing_codes(data, store, rows):
    """Read the target's codes only for blank export cells; no inventory or logistics lookup."""
    selected = [(i, row) for i, row in enumerate(rows) if row['planned'] > 0 and
                not all(str(row.get(key) or '').strip() for key in ('msku', 'fnsku'))]
    if not selected or len({row['sku'] for _, row in selected}) > MAX_LISTING_FALLBACK_SKUS:
        return rows
    shops = data._rows("SELECT DISTINCT sid FROM amz_shop_list WHERE Shop_Name = :shop LIMIT 2", shop=store)
    if len(shops) != 1:
        return rows
    sid = str(shops[0]['sid'])
    if not sid.isdigit() or int(sid) <= 0:
        return rows
    local = local_listing_pairs(data, sid, dict.fromkeys(row['sku'] for _, row in selected))
    pending, complete = {}, {}
    for sku in dict.fromkeys(row['sku'] for _, row in selected):
        pairs = local.get(sku, set())
        if len(pairs) > 1:
            continue
        pair = next(iter(pairs), ('', ''))
        (complete if all(code.strip() for code in pair) else pending)[sku] = pair
    resolved, _ = resolve_incomplete_listing(sid, pending)
    complete.update(resolved)
    output = list(rows)
    for index, row in selected:
        pair = complete.get(row['sku'])
        expected = str(row.get('msku') or ''), str(row.get('fnsku') or '')
        if pair and codes_compatible(expected, pair):
            output[index] = dict(row, msku=pair[0], fnsku=pair[1])
    return output


def store_mapping(data, sid, snapshot, wid_for, skus=None, selected_wids=None):
    """字符串 sid 绑定 listing；不把全仓公共库存作为本店 SKU 来源。"""
    mapping = defaultdict(_info)
    wanted = set(skus) if skus is not None else None
    params = {"skus": list(skus)} if wanted is not None else {}
    for sku, pairs in local_listing_pairs(data, sid, skus).items():
        mapping[sku]['pairs'].update(pairs)
    for wid, rows in snapshot.rows.items():
        for row in rows:
            sku = str(row.get('sku') or '').strip()
            if (sku and (wanted is None or sku in wanted)
                    and str(row.get('seller_id')) == str(sid)
                    and (wid in selected_wids if selected_wids else str(wid_for(sku)) == wid)):
                info = mapping[sku]
                info['name'] = info['name'] or str(row.get('product_name') or '')
    wids = [int(wid) for wid in snapshot.rows]
    
    item_filter = " AND i.sku IN :skus" if wanted is not None else ""
    plan_filter = " AND sku IN :skus" if wanted is not None else ""
    rows = data._rows("""
        SELECT i.sku FROM erp_purchase_order_items i
        JOIN erp_purchase_orders o ON o.order_sn = i.order_sn
        WHERE i.sid = :sid AND i.wid IN :wids AND i.is_deleted = 0
          AND IFNULL(i.quantity_receive, 0) > 0 AND o.status_text IN :statuses %s
        UNION
        SELECT sku FROM erp_purchase_plans
        WHERE sid = :sid AND (wid IN :wids OR wid IS NULL) AND status_text = :plan_status %s
        LIMIT :limit""" % (item_filter, plan_filter), sid=int(sid), wids=wids,
        statuses=[stock_query.OPEN_ORDER, *stock_query.UNPLACED_ORDERS],
        plan_status=stock_query.OPEN_PLAN, limit=MAX_CANDIDATES + 1, **params)
    if len(rows) > MAX_CANDIDATES:
        raise sc.StockProblem('店铺采购 SKU 超过 5 万条，无法确认完整结果。')
    for row in rows:
        sku = str(row.get('sku') or '').strip()
        if sku:
            mapping[sku]
    if len(mapping) > MAX_CANDIDATES:
        raise sc.StockProblem('店铺 SKU 范围超过 5 万个，无法确认完整结果。')
    return mapping


def run_selection(body, cfg, lingxing_factory=None, data=sc.AUTO, tracer_factory=sc.AUTO, *,
                  _legacy_export=False, listing_fallback=False):
    """整店自动选 SKU，与手动 SKU 共用库存/配对/完整在途明细计算。"""
    from stock_check.core.stock_engine import item_payload, parse_query, parse_warehouse_ids, store_note

    if not isinstance(body, dict):
        raise sc.StockProblem('请求格式不对。')
    manual = 'lines' in body
    include_plans = body.get('include_purchase_plans', False)
    if type(include_plans) is not bool:
        raise sc.StockProblem('采购计划选项必须为布尔值。')
    stores = body.get('stores', [body['store']] if body.get('store') else [])
    shipper = body.get('shipper')
    if ('stores' in body and 'store' in body or not isinstance(stores, list) or (not stores and not manual)
            or any(not isinstance(store, str) or not store.strip() or len(store) > 80 for store in stores)
            or not isinstance(shipper, str) or not shipper.strip() or len(shipper) > 80):
        raise sc.StockProblem('请选择店铺并填写发货人。')
    stores, shipper = list(dict.fromkeys(store.strip() for store in stores)), shipper.strip()
    store = '、'.join(stores)
    selected_wids = parse_warehouse_ids(body, cfg)
    _, warehouse, planned = parse_query(body, cfg) if manual else ('', str(body.get('warehouse') or 'auto').strip(), {})
    if data is sc.AUTO:
        data = sc.open_purchase_data(cfg)
    if data is None and not manual:
        raise sc.StockProblem('店铺商品和采购数据源暂不可用，请管理员检查库存引擎。')
    lingxing = (lingxing_factory or (lambda: sc.open_lingxing(cfg)))()
    tracer = None
    try:
        sellers = lingxing.sellers()
        sids = []
        for name in stores:
            sid = sc.store_sid(sellers, name)
            if sid is None or not sid.isdigit() or int(sid) <= 0:
                raise sc.StockProblem('店铺 %s 在领星里未能唯一匹配，请管理员核对店铺名称。' % sc._tag(name))
            sids.append(sid)
        if len(set(sids)) != len(stores):
            raise sc.StockProblem('选中店铺在领星中对应了相同店铺，请管理员核对名称。')
        scope = sids[0] if len(sids) == 1 else sids or None
        wid_for = ((lambda sku: selected_wids[0]) if selected_wids else
                   (lambda sku: sc.warehouse_for(sku, shipper, cfg)) if warehouse == 'auto'
                   else (lambda sku: warehouse))
        special = sc.shipper_wid(shipper, cfg)
        wids = selected_wids or ([warehouse] if warehouse != 'auto' else [special] if special
                                else [cfg['ph_wid'], cfg['other_wid']])
        requested = None
        if manual:
            requested = defaultdict(list)
            for sku in planned:
                for wid in selected_wids or [str(wid_for(sku))]:
                    requested[wid].append(sku)
            wids = list(requested)
        
        hybrid = not manual and not _legacy_export
        snapshot = (InventorySnapshot.from_database(lingxing, wids, sids, data) if hybrid
                    else InventorySnapshot(lingxing, wids, requested=requested, data=data,
                                           prefer_grouped=manual))
        plan_snapshot = None
        if include_plans:
            
            plan_skus = list(dict.fromkeys([*planned, *(child for sku in planned
                for child, _ in snapshot.recipes.get(sku, []))])) if manual else None
            plan_snapshot = read_purchase_plans(data, sids, wids, skus=plan_skus)
        queried_at = datetime.now(CST).isoformat(timespec='seconds')
        mapping = defaultdict(_info)
        if manual:
            for sku in planned:
                mapping[sku]
        for name, sid in zip(stores, sids):
            if data is None:
                for rows in snapshot.rows.values():
                    for row in rows:
                        sku = str(row.get('sku') or '')
                        if (sku in mapping and (str(row.get('wid')) in selected_wids if selected_wids
                                               else str(row.get('wid')) == str(wid_for(sku)))
                                and str(row.get('seller_id')) == sid):
                            mapping[sku]['stores'].add(name)
                continue
            for sku, info in store_mapping(data, sid, snapshot, wid_for, list(planned) if manual else None,
                                           selected_wids).items():
                merged = mapping[sku]
                merged['name'] = merged['name'] or info['name']
                merged['pairs'].update(info['pairs'])
                merged['stores'].add(name)
                merged['store_pairs'].update((name, msku, fnsku) for msku, fnsku in info['pairs'])
        listing_issues = {}
        if listing_fallback and manual and len(stores) == 1 and data is not None:
            expected = {}
            for sku in planned:
                pairs = mapping[sku]['pairs']
                if len(pairs) <= 1:
                    pair = next(iter(pairs), ('', ''))
                    if not all(code.strip() for code in pair):
                        expected[sku] = pair
            resolved, listing_issues = resolve_incomplete_listing(sids[0], expected, client=lingxing)
            for sku, pair in resolved.items():
                mapping[sku]['pairs'] = {pair}
                mapping[sku]['store_pairs'] = {(stores[0], *pair)}
        processing_skus = set()
        if hybrid:
            for plan in processing_candidates(data, stores, wids, cfg):
                sku = str(plan.get('sku') or '').strip()
                actual_wids = selected_wids or [wid_for(sku)]
                if not sku or plan.get('warehouse_name') not in [cfg['warehouse_names'].get(str(wid)) for wid in actual_wids]:
                    continue
                owner = plan.get('seller_name')
                if owner in stores:
                    mapping[sku]['stores'].add(owner)
                if sku in mapping:
                    processing_skus.add(sku)
        if plan_snapshot is not None and not manual:
            shop_names = dict(zip(sids, stores))
            for plan in plan_snapshot.plans:
                sku, sid = plan['sku'], str(plan.get('sid') or '0')
                
                actual_wids = set(map(str, selected_wids or [wid_for(sku)]))
                if (sid in shop_names and (plan.get('wid') is None or str(plan['wid']) in actual_wids)
                        and plan_snapshot.candidate(sku, actual_wids)):
                    mapping[sku]['stores'].add(shop_names[sid])
        if len(mapping) > MAX_CANDIDATES:
            raise sc.StockProblem('所选店铺 SKU 范围超过 5 万个，无法确认完整结果。')
        if data is not None:
            
            named_skus = sorted(mapping)
            seen = set()
            for start in range(0, len(named_skus), 1000):
                batch = named_skus[start:start + 1000]
                columns = 'sku, product_name' if _legacy_export else 'sku, product_name, pic_url'
                try:
                    
                    with (nullcontext({}) if _legacy_export else
                          observe('product_images', 'from_names', requested_skus=len(batch))) as metric:
                        rows = data._rows('SELECT %s FROM productList WHERE sku IN :skus ORDER BY id DESC' % columns,
                                          skus=batch)
                        metric['rows'] = len(rows)
                except SQLAlchemyError as error:
                    if _legacy_export:
                        raise
                    
                    logger.warning('event=stock_check.images.unavailable error_type=%s', type(error).__name__)
                    continue
                for row in rows:
                    sku = str(row['sku'])
                    if sku in mapping and sku not in seen:
                        mapping[sku]['name'] = str(row.get('product_name') or mapping[sku]['name'])
                        if not _legacy_export:
                            mapping[sku]['image_url'] = display_image_url(row.get('pic_url'))
                        seen.add(sku)
        if manual:
            for rows in snapshot.rows.values():
                for row in rows:
                    sku = str(row.get('sku') or '')
                    if (sku in mapping and (str(row.get('wid')) in selected_wids if selected_wids
                                           else str(row.get('wid')) == str(wid_for(sku)))
                            and str(row.get('seller_id')) in {'0', *sids}):
                        mapping[sku]['name'] = mapping[sku]['name'] or str(row.get('product_name') or '')
        snapshot.prepare_recipes(list(mapping), data)
        if data is None:
            for sku, product in snapshot.products.items():
                mapping[sku]['name'] = mapping[sku]['name'] or str(product.get('product_name') or '')
        wanted = list(planned) if manual else sorted(mapping)
        
        with observe('store_candidates', 'filter', input_skus=len(wanted)) as metric:
            items = selection_stock(snapshot, wanted, selected_wids=selected_wids, wid_for=wid_for,
                                    scope=scope, data=data, detail='none', include_sources=manual and not _legacy_export)
            if not manual:
                items = {sku: item for sku, item in items.items() if item.available > 0 or item.transit > 0
                         or not _legacy_export and item.locked > 0
                         or sku in processing_skus
                         or not _legacy_export and any(p.available > 0 or p.transit > 0 or (p.locked or 0) > 0 for p in item.parts)
                         or plan_snapshot is not None and plan_snapshot.candidate(sku, selected_wids or [item.wid])}
            metric['selected_skus'] = len(items)
        if len(items) > MAX_STORE_SKUS:
            raise sc.StockProblem('符合条件的 SKU 超过 %d 个，已停止；没有截断结果。' % MAX_STORE_SKUS)
        if hybrid:
            requested = defaultdict(list)
            for sku in items:
                for wid in selected_wids or [str(wid_for(sku))]:
                    requested[wid].append(sku)
            with observe('store_candidates', 'real_verify', skus=len(items)) as metric:
                snapshot = InventorySnapshot(lingxing, list(requested), requested=requested, data=data,
                                             force_targeted=True, recipe_source=snapshot)
                items = selection_stock(snapshot, list(items), selected_wids=selected_wids, wid_for=wid_for,
                                        scope=scope, data=data, detail='none', include_sources=True)
                items = {sku: item for sku, item in items.items() if item.available > 0 or item.transit > 0
                         or item.locked > 0
                         or sku in processing_skus
                         or any(p.available > 0 or p.transit > 0 or (p.locked or 0) > 0 for p in item.parts)
                         or plan_snapshot is not None and plan_snapshot.candidate(sku, selected_wids or [item.wid])}
                metric['selected_skus'] = len(items)
            queried_at = datetime.now(CST).isoformat(timespec='seconds')
        pending = any(item.transit > 0 or item.own_transit > 0 or any(p.transit > 0 for p in item.parts)
                      for item in items.values())
        if pending and data is not None:
            factory = (lambda: sc.open_tracer(cfg)) if tracer_factory is sc.AUTO else tracer_factory
            tracer = factory() if factory else None
            items = selection_stock(snapshot, list(items), selected_wids=selected_wids, wid_for=wid_for,
                                    scope=scope, data=data, tracer=tracer, detail='transit',
                                    include_sources=not _legacy_export)
        if not _legacy_export:
            attach_combo_supply(items, lingxing, data, store_sids=sids,
                                store_names=dict(zip(sids, stores)),
                                warehouse_names=cfg.get('warehouse_names') or {}, selected_wids=selected_wids)
            if not manual:
                items = {sku: item for sku, item in items.items() if item.available > 0 or item.transit > 0
                         or item.locked > 0 or any((part.locked or 0) > 0 for part in item.parts)
                         or item.combo_supply and item.combo_supply['status'] != 'ready'
                         or plan_snapshot is not None and plan_snapshot.candidate(sku, selected_wids or [item.wid])}
        payload = []
        for sku, item in items.items():
            info = mapping[sku]
            pairs = info['pairs']
            ambiguous = len(info['store_pairs']) > 1
            msku, fnsku = next(iter(pairs)) if len(pairs) == 1 and not ambiguous else ('', '')
            entry = dict(item_payload(item, planned.get(sku), cfg, include_signed=not _legacy_export,
                                     inventory_stores=dict(zip(sids, stores)) if not _legacy_export else None),
                         name=info['name'], msku=msku, fnsku=fnsku,
                         mapping_ambiguous=ambiguous, stores=[name for name in stores if name in info['stores']])
            if not _legacy_export:
                if sku in listing_issues:
                    entry['listing_issue'] = listing_issues[sku]
                entry['image_url'] = info.get('image_url')
                entry['warehouse_ids'] = [int(wid) for wid in selected_wids or [item.wid]]
                if selected_wids:
                    entry['warehouse'] = '、'.join((cfg.get('warehouse_names') or {}).get(wid, wid)
                                                   for wid in selected_wids)
                entry['mappings'] = [dict(store=name, msku=msku, fnsku=fnsku)
                                     for name, msku, fnsku in sorted(info['store_pairs'],
                                         key=lambda pair: (stores.index(pair[0]), pair[1], pair[2]))]
            payload.append(entry)
        if plan_snapshot is not None:
            plan_snapshot.attach(payload, selected_wids=selected_wids)
        empty_note = ('所选店铺当前没有可用量、锁定量、待到货量或待采购计划量的 SKU。' if include_plans
                      else '所选店铺当前没有可用量、锁定量或待到货量大于 0 的 SKU。')
        if plan_snapshot is not None and plan_snapshot.status == 'unavailable':
            empty_note = '本次未查到可用量或待到货量大于 0 的 SKU；采购计划未读取完整。'
        note = store_note(store, scope) if manual else '' if items else empty_note
        if manual and data is None:
            note = '；'.join(part for part in (note, '采购数据暂不可用，待到货物流明细未查询。') if part)
        if listing_issues:
            note = '；'.join(part for part in (note, f'{len(listing_issues)} 个商品的店铺编码仍待核对。') if part)
        result = {'ok': True, 'store': store, 'stores': stores, 'shipper': shipper, 'store_matched': bool(scope),
                  'note': note, 'queried_at': queried_at, 'items': payload, 'traced': tracer.calls if tracer else 0}
        if not _legacy_export:
            result['purchase_plans'] = plan_snapshot.metadata() if plan_snapshot is not None else disabled_metadata()
        if not _legacy_export:
            attach_stock_locks(payload, lingxing, store_sids=sids,
                               inventory_rows=[row for rows in snapshot.rows.values() for row in rows])
            result['warehouse_ids'] = [int(wid) for wid in selected_wids]
            result['processing_reservations'] = attach_processing_reservations(
                payload, lingxing, data, store_sids=sids, store_names=dict(zip(sids, stores)),
                warehouse_names=cfg.get('warehouse_names') or {})
        if _legacy_export:
            content = build_workbook(store, shipper, payload, mapping, queried_at, stores=stores)
            result.update(file_name=download_filename(store, queried_at), file_b64=base64.b64encode(content).decode('ascii'))
        return result
    finally:
        lingxing.close()
        if tracer is not None:
            tracer.close()


def run_store(body, cfg, lingxing_factory=None, data=sc.AUTO, tracer_factory=sc.AUTO):
    """保留旧查询快照表接口；网站新查询使用 run_selection，导出另取用户填好的结果。"""
    return run_selection(body, cfg, lingxing_factory, data, tracer_factory, _legacy_export=True)
