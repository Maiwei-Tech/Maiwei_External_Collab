"""Read-only first-stage fee analysis. No mutation of confirmed financial records."""
import copy
import hashlib
import io
import logging
import re
import time
from functools import lru_cache
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

import openpyxl
from fastapi import HTTPException
from sqlalchemy import bindparam, text

from warehouse_fees import evidence, parser, service
from warehouse_fees.models import FeeBatch as Batch, FeePeriod as Period


def purchase_rows(orders):
    """Bounded, read-only queries to existing ERP mirror; never trigger an API sync."""
    from erp_purchase_orders.db import get_engine
    result = []
    with get_engine().connect() as conn:
        conn.execute(text('SET TRANSACTION READ ONLY'))
        conn.execute(text('START TRANSACTION READ ONLY'))
        try:
            for start in range(0, len(orders), 300):
                query = text('''SELECT i.order_sn,i.sku,i.item_id,i.price,i.tax_rate,i.synced_at,
                    o.supplier_id,o.supplier_name,o.purchase_currency,o.status_text
                    FROM erp_purchase_order_items i JOIN erp_purchase_orders o ON o.order_sn=i.order_sn
                    WHERE i.is_deleted=0 AND i.order_sn IN :orders''').bindparams(bindparam('orders', expanding=True))
                result.extend(dict(r) for r in conn.execute(query, {'orders': orders[start:start + 300]}).mappings())
        finally:
            conn.rollback()
    return result


def attach_prices(rows):
    orders = sorted({r['purchaseOrder'] for r in rows if r['sheet'] == '采购单-单品' and r['purchaseOrder']})
    queried_at = datetime.now(timezone.utc).isoformat()
    try:
        matched = defaultdict(list)
        for value in (purchase_rows(orders) if orders else []):
            matched[text_value(value['order_sn']), text_value(value['sku'])].append(value)
    except Exception:
        logging.getLogger(__name__).warning('event=warehouse_fees.purchase_lookup_failed')
        for row in rows:
            if row['sheet'] == '采购单-单品':
                row['purchaseStatus'] = '采购数据读取失败'
        return '采购数据暂不可用；原文件费用照常展示，稍后可重试'
    for row in rows:
        row['priceQueriedAt'] = queried_at
        if row['sheet'] != '采购单-单品':
            row['purchaseStatus'] = '本阶段不关联采购价'
            continue
        candidates = matched[row['purchaseOrder'], row['sku']]
        row['purchaseStatus'] = '未匹配采购行' if not candidates else '采购行有多个候选' if len(candidates) > 1 else '已唯一匹配'
        if len(candidates) != 1:
            continue
        value = candidates[0]
        price = evidence.number(value['price'])
        row.update(purchaseItemId=value['item_id'], supplier=text_value(value['supplier_name']),
                   supplierId=value['supplier_id'], currency=text_value(value['purchase_currency']),
                   purchasePrice=evidence.money(price), purchaseStatusText=text_value(value['status_text']),
                   purchasePriceBasis=str(price) if price is not None else None,
                   purchasePriceApprox=price is not None and price != evidence.number(evidence.money(price)),
                   purchaseSyncedAt=text_value(value['synced_at']), taxRate=text_value(value['tax_rate']))
        q, amount = evidence.number(row['quantity']), evidence.number(row['amount'])
        if price is None or price <= 0:
            row['purchaseStatus'] = '采购价格缺失或非正数'
        elif row['currency'] != 'CNY':
            row['purchaseStatus'] = '币种不一致，未计算费用占比'
        elif q is not None and q > 0:
            row['purchaseValue'] = evidence.money(price * q)
            row['costRatio'] = evidence.money(amount / (price * q) * 100) if amount is not None else None
            if amount is not None:
                ratio = amount / (price * q) * 100
                row['costRatioHigh'] = ratio >= Decimal('20')
                row['costRatioThreshold'] = '20.00'
                if row['costRatioHigh']:
                    row['costRatioAdvice'] = '费用占比达到20%核查参考线：先核对采购价、计费数量、包装工序及固定单费；低货值商品可评估简化包装或合并作业，需仓库确认可行性。非异常收费结论。'
                    if ratio >= 100:
                        row['costRatioAdvice'] = '入库费用已达到对应采购货值：优先核对采购单价、套/件计价单位、数量及固定单费；口径一致后再评估包装和作业优化，不直接认定收费异常。'

    return ''


def text_value(value):
    return str(value or '').strip()


@lru_cache(maxsize=2)
def team_owner_rows(bucket):
    from erp_purchase_orders.db import get_engine
    with get_engine().connect() as conn:
        conn.execute(text('SET TRANSACTION READ ONLY'))
        conn.execute(text('START TRANSACTION READ ONLY'))
        try:
            rows = conn.execute(text('SELECT DISTINCT group_name, superior FROM team_staff_structure WHERE group_name IS NOT NULL AND superior IS NOT NULL LIMIT 10001')).mappings().all()
            if len(rows) > 10000:
                raise ValueError('组别负责人映射超出上限')
            return tuple((text_value(r['group_name']), text_value(r['superior'])) for r in rows)
        finally:
            conn.rollback()


def owner_missing(value):
    
    return text_value(value).casefold() in {
        '', '#n/a', '#ref!', '#value!', '#div/0!', '#name?', '#num!', '#null!',
        '#spill!', '#calc!', '#getting_data', 'n/a', 'null', 'none', 'nan', '-', '--'
    }


def attach_owners(rows):
    missing = []
    for row in rows:
        row.setdefault('originalOwner', row.get('owner', ''))
        if owner_missing(row.get('owner')):
            row['owner'] = ''
            row['ownerBasis'] = '原文件负责人无效' if row['originalOwner'] else '原文件未提供'
            if row.get('group'):
                missing.append(row)
        else:
            row.setdefault('ownerBasis', '原文件')
    if not missing:
        return ''
    try:
        mapping = defaultdict(set)
        for group, person in team_owner_rows(int(time.time() // 300)):
            if group and not owner_missing(person):
                mapping[group].add(person)
    except Exception:
        return '组别负责人资料暂不可用，未补充负责人；原文件及金额未改变'
    for row in missing:
        people = sorted(mapping[row['group']])
        if people:
            row['owner'] = '、'.join(people)
            row['ownerCandidates'] = people
            row['ownerBasis'] = '数据库当前组别负责人' + ('（多位）' if len(people) > 1 else '')
        else:
            row['ownerBasis'] = '数据库未找到组别负责人'
    return ''


def scope(month='', project='', batch_id='', admin=False, access=None):
    if access is not None and not access.unrestricted:
        from warehouse_fees import scoped_read
        return scoped_read.analysis_scope(access,month=month,project=project,batch_id=batch_id)
    activities, warnings = [], []
    accounting = defaultdict(lambda: [None, None])
    with service.session() as db:
        service.ready(db)
        query = service.selected(db, month=month, project=project, batch_id=batch_id, admin=admin)
        batches = query.with_entities(Batch.id, Batch.sha256, Period.month, Period.project).distinct().all()
        if len(batches) > 24:
            raise HTTPException(422, '作业分析一次最多查询24个有效批次，请选择月份或项目')
        for fee_type, sku, quantity, amount, period_month, period_project in query.with_entities(service.Line.fee_type, service.Line.sku, service.Line.quantity, service.Line.amount, Period.month, Period.project).all():
            key = (period_month, period_project, fee_type, sku)
            for i, val in enumerate((quantity, amount)):
                if val is not None:
                    accounting[key][i] = (accounting[key][i] or Decimal(0)) + val
    for identity, digest, period_month, period_project in batches:
        path = service.path(identity)
        if not path.exists():
            warnings.append(f'{period_month} {period_project}原文件缺失，无法追溯作业；原核算金额未改变')
            continue
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            warnings.append(f'{period_month} {period_project}原文件校验失败，未使用其明细')
            continue
        try:
            parsed, notices = evidence.cached_read(identity, digest, content)
        except (ValueError, KeyError, OSError):
            warnings.append(f'{period_month} {period_project}业务明细无法解析，原核算金额未改变')
            continue
        warnings.extend(notices)
        for record in parsed:
            activities.append({**record, 'batchId': identity, 'month': period_month, 'project': period_project,
                               'feeName': parser.TYPES[record['feeType']]})
    return activities, accounting, warnings


def choose(rows, q='', fee_type='', group='', owner='', warehouse='', issue_only=False,
           source_sheet='', new_product='', grade='', product_type='', exact_conditions=False, group_match=False, sku_exact=False, **ignored):
    terms = list(dict.fromkeys(t.casefold() for t in re.split(r'[\s,，;；]+', q.strip()) if t))
    if len(terms) > 500:
        raise HTTPException(422, '一次最多查询500个SKU')
    return [r for r in rows if (not fee_type or r['feeType'] == fee_type)
            and ((r.get('group', '') == group) if group_match else (not group or r.get('group') == group)) and (not owner or r.get('owner') == owner)
            and (not warehouse or r.get('warehouse') == warehouse)
            and ((r.get('sheet', '') == source_sheet) if exact_conditions else (not source_sheet or r.get('sheet') == source_sheet))
            and ((r.get('newProduct', '') == new_product) if exact_conditions else (not new_product or r.get('newProduct') == new_product))
            and ((r.get('grade', '') == grade) if exact_conditions else (not grade or r.get('grade') == grade))
            and ((r.get('productType', '') == product_type) if exact_conditions else (not product_type or r.get('productType') == product_type))
            and (not terms or (r['sku'].casefold() in terms if len(terms) > 1 or sku_exact else terms[0] in r['sku'].casefold()))
            and (not issue_only or r.get('checkStatus') != '已核对' or r.get('activityWarning'))]


def activities(page=1, prices=False, issue_only=False, **filters):
    rows, accounting, warnings = scope(**{k: filters[k] for k in ('month', 'project', 'batch_id', 'admin', 'access') if k in filters})
    access=filters.get('access')
    owner_warning = attach_owners(rows) if access is None or access.unrestricted else ''
    if owner_warning:
        warnings.append(owner_warning)
    checks, issues, groups = evidence.summarize(rows, accounting)
    if access is not None and not access.unrestricted:
        from warehouse_fees.scoped_read import NOTE
        warnings.append(NOTE)
        for check in checks:
            key=(check['month'],check['project'],check['feeType'],check['sku'])
            if key not in accounting:
                check['status']='当前范围不比较整单核算'
    statuses = {(c.get('month', ''), c.get('project', ''), c['feeType'], c['sku']): c['status'] for c in checks}
    peers, duplicate = defaultdict(list), defaultdict(list)
    for row in rows:
        peers[tuple(row.get(k) for k in ('month', 'project', 'feeType', 'sku', 'sheet', 'warehouse', 'newProduct', 'grade', 'productType'))].append(row)
        if row['documentNo']:
            duplicate[tuple(row.get(k) for k in ('batchId', 'sheet', 'documentNo', 'sku', 'quantity', 'amount'))].append(row)
    for siblings in peers.values():
        units = [evidence.number(r['unitAmount']) for r in siblings if r['unitAmount'] is not None]
        if units and min(units) != max(units):
            for row in siblings:
                row['activityWarning'] = '同SKU同作业条件下平均单位费用不同，需核对固定单费、数量及收费依据'
                row['peerUnitMin'], row['peerUnitMax'] = evidence.money(min(units)), evidence.money(max(units))
    for siblings in duplicate.values():
        if len(siblings) > 1:
            for row in siblings:
                row['activityWarning'] = (row.get('activityWarning', '') + '；同单号、SKU、数量及金额重复，待核对，未去重').lstrip('；')
    for row in rows:
        row['checkStatus'] = statuses[row.get('month', ''), row.get('project', ''), row['feeType'], row['sku']]
    filtered = choose(rows, issue_only=issue_only, **filters)
    _, _, groups = evidence.summarize(filtered, {})
    if page < 0:
        raise HTTPException(422, '页码无效')
    shown = copy.deepcopy(filtered[(page - 1) * 50:page * 50] if page else filtered)
    if prices:
        if len(shown) > 10000:
            raise HTTPException(422, '采购关联导出超过1万行，请缩小范围')
        warning = attach_prices(shown)
        if warning:
            warnings.append(warning)
    return dict(items=shown, total=len(filtered), warnings=warnings,
                issues=choose(issues, **{k: filters[k] for k in ('q', 'fee_type') if k in filters}),
                groups=choose(groups, **{k: filters[k] for k in ('fee_type', 'group', 'owner', 'warehouse') if k in filters}),
                checks=choose(checks, **{k: filters[k] for k in ('q', 'fee_type') if k in filters}),
                note='作业明细仅解释原表费用，不叠加核算总额；未提供明细费用不自动分摊。采购费用占比仅为入库环节费用/对应采购货值，不代表利润。')


def export(**filters):
    result = activities(page=0, **filters)
    if result['total'] > 100000:
        raise HTTPException(422, '导出超过10万行，请缩小范围')
    book = openpyxl.Workbook(write_only=True)
    sheet = book.create_sheet('作业及采购成本')
    columns = [('month','月份'),('project','项目'),('feeName','费用类型'),('sheet','来源工作表'),('sourceRow','原行号'),
               ('sku','SKU'),('group','历史组别'),('owner','负责人（含补充）'),('originalOwner','原文件负责人'),('ownerBasis','负责人来源'),('warehouse','仓库'),('documentNo','作业单号'),
               ('purchaseOrder','采购单号'),('businessDate','业务时间'),('quantity','计费数量'),('amount','原表费用（元）'),
               ('unitAmount','平均单位费用（元）'),('activityWarning','作业待核对提示'),('checkStatus','核对状态'),('newProduct','新老品'),('grade','评级'),
               ('supplier','采购供应商'),('purchaseStatus','采购匹配状态'),('purchaseItemId','采购行ID'),('purchasePrice','采购单价'),
               ('currency','采购币种'),('purchaseValue','对应采购货值'),('costRatio','入库费用占采购货值（%）'),('costRatioAdvice','费用占比提醒与建议'),('purchaseSyncedAt','采购同步时间')]
    sheet.append([c[1] for c in columns])
    numbers = {'quantity','amount','unitAmount','purchasePrice','purchaseValue','costRatio'}
    for record in result['items']:
        cells = []
        for key, label in columns:
            value = record.get(key)
            cell = openpyxl.cell.WriteOnlyCell(sheet, evidence.number(value) if key in numbers else value)
            if isinstance(cell.value, str):
                cell.data_type = 's'
            if key in numbers:
                cell.number_format = '#,##0.00'
            cells.append(cell)
        sheet.append(cells)
    guide = book.create_sheet('口径说明')
    guide.append([result['note']])
    for warning in result['warnings']:
        guide.append([warning])
    output = io.BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()
