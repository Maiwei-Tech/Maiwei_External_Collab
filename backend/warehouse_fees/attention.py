"""Review candidates, never losses or changes to accounting."""
from collections import defaultdict
from decimal import Decimal

from warehouse_fees import analysis, evidence


def build(data, access=None):
    from warehouse_fees.insights import drill
    rows = data['items']
    warning = analysis.attach_prices(rows)
    tasks = {}
    for row in rows:
        reasons = []
        if row.get('costRatioHigh'):
            reasons.append(('ratio', '费用占比较高', row['costRatioAdvice'], 0))
        if row['feeType'] == 'storage' and (evidence.number(row['amount']) or 0) > 0:
            reasons.append(('storage', '延长在仓费用', '核对库龄和处理计划，评估促销、退供或清理；先确认业务可行性，不自动延长或弃置。', 1))
        if row['feeType'] == 'abnormal' and (evidence.number(row['amount']) or 0) > 0:
            reasons.append(('abnormal', '来货异常费用', '核对异常原因、处理数量和收费单据，确认供应商或仓库责任后评估整改及追偿。', 1))
        if row.get('activityWarning'):
            reasons.append(('activity', '同SKU作业待核对', row['activityWarning'] + '；核查单号、固定单费和包装工序，不直接认定重复收费。', 1))
        if row.get('checkStatus') == '汇总与明细有差异':
            reasons.append(('reconcile', 'SKU汇总差异', '该SKU整体汇总与作业明细存在差异；协同核对原行、归属和数量，不能直接归责于本行负责人。', 2))
        if row['amount'] is None or row.get('quantity') is None:
            reasons.append(('evidence', '计费依据缺失', '补齐原费用或计费数量及单据，保留原汇总，不自动按数量分摊。', 2))
        if row['sheet'] == '采购单-单品' and row.get('costRatio') is None:
            reasons.append(('price', '采购占比无法计算', '核对原采购单与SKU、价格及币种；多候选需人工确认，不估算占比。', 2))
        identity = tuple(row.get(k, '') for k in ('month', 'project', 'group', 'owner', 'sku', 'feeType', 'sheet', 'warehouse', 'newProduct', 'grade', 'productType'))
        if not reasons:
            continue
        task = tasks.setdefault(identity, dict(group=row.get('group', ''), owner=row.get('owner', ''), sku=row['sku'],
            feeName=row['feeName'], feeType=row['feeType'], amount=Decimal(0), missingAmount=False,
            maxRatio=None, ratioBasis=None, priority=2, reasons={}, drill=dict(drill(row), q=row['sku'], sku_exact=True)))
        amount = evidence.number(row['amount'])
        task['missingAmount'] |= amount is None
        task['amount'] += amount or 0
        if row.get('costRatio') is not None:
            ratio = evidence.number(row['costRatio'])
            if task['maxRatio'] is None or ratio > task['maxRatio']:
                task['maxRatio'] = ratio
                task['ratioBasis'] = dict(fee=row['amount'], purchaseValue=row.get('purchaseValue'),
                    purchasePrice=row.get('purchasePrice'), quantity=row.get('quantity'),
                    purchasePriceBasis=row.get('purchasePriceBasis'), purchasePriceApprox=row.get('purchasePriceApprox', False),
                    purchaseOrder=row.get('purchaseOrder'), sourceRow=row.get('sourceRow'))
        for key, label, action, priority in reasons:
            task['reasons'][key] = dict(key=key, label=label, action=action)
            task['priority'] = min(task['priority'], priority)
    result = sorted(tasks.values(), key=lambda r: (r['priority'], -(r['maxRatio'] or 0), -r['amount'], r['sku']))
    owners = defaultdict(lambda: dict(tasks=0, skus=set(), ratio=0))
    counts = defaultdict(int)
    for index, task in enumerate(result):
        task['id'] = str(index)
        task['reasons'] = list(task['reasons'].values())
        task['categories'] = [r['key'] for r in task['reasons']]
        for key in task['categories']:
            counts[key] += 1
        task['amount'] = None if task['missingAmount'] else evidence.money(task['amount'])
        task['maxRatio'] = evidence.money(task['maxRatio'])
        restricted=access is not None and not access.unrestricted
        names=access.person_names(task['owner']) if restricted else (task['owner'] or '待确认负责人',)
        if restricted:
            task['ownerNames']=list(names)
        for name in names:
            owner = owners[name]
            owner['tasks'] += 1
            owner['skus'].add(task['sku'])
            owner['ratio'] += 'ratio' in task['categories']
    return dict(items=result, owners=[dict(owner=name, tasks=value['tasks'], skus=len(value['skus']), ratio=value['ratio'])
                for name, value in sorted(owners.items(), key=lambda r: -r[1]['ratio'])], counts=dict(counts),
                warning=warning, note='覆盖当前分析月全部费用类型，不受下方同条件范围影响。数量为核查项，同一SKU可跨仓库或作业条件出现；金额仅为命中提醒的作业费用，不是损失或预计可节省金额。明细含同SKU同条件作业供核对。占比20%为核查参考线。多人共同负责保留完整名单。')
