"""Read today's formal precision replenishment workbook from the operator's NAS."""
from functools import lru_cache
from pathlib import Path
import re
import math

from openpyxl import load_workbook

from .jingpu_queue import listing_quantity


def parse_observation(workbook, shop):
    result, duplicates = {}, set()
    
    for title in (f'{shop}备货表', f'{shop}观察表', '模型判断依据'):
        if title not in workbook.sheetnames:
            continue
        sheet = workbook[title]
        rows = sheet.iter_rows(values_only=True)
        headers = next(rows, ())
        audit = sheet.title == '模型判断依据'
        for values in rows:
            row = dict(zip(headers, values))
            if title == f'{shop}备货表':
                
                
                if not all(listing_quantity(row.get('建议' + channel)) == 0
                           for channel in ('空派', '卡航', '海派')):
                    continue
                row['受控分层'] = '仅观察'
                row['受控原因'] = row.get('备货方式') or '三渠道建议均为0'
            if row.get('受控分层') not in ('可执行候选', '运营核对', '仅观察'):
                continue
            if audit and row.get('店铺') != shop:
                continue
            key = (str(row.get('ASIN') or '').strip(),
                   str(row.get('Amazon SKU' if audit else 'SKU(Amazon)') or '').strip(),
                   str(row.get('领星SKU') or '').strip())
            if not all(key):
                continue
            duplicate_key = (sheet.title, key)
            if duplicate_key in duplicates:
                result[key] = None
                continue
            duplicates.add(duplicate_key)
            if key in result and result[key] is None:
                continue
            prefix = '受控建议' if audit else '建议'
            quantities = [listing_quantity(row.get(prefix + channel)) for channel in ('空派', '卡航', '海派')]
            total = listing_quantity(row.get(prefix + '合计'))
            if not audit and not all(v == 0 for v in quantities):
                
                
                total, quantities = None, [None] * 3
            
            if total is None and all(v == 0 for v in quantities):
                total = 0
            if total is not None and all(v is not None for v in quantities) and sum(quantities) != total:
                total = None
                quantities = [None] * 3
            result[key] = dict(
                inputSuggestAir=quantities[0], inputSuggestKahang=quantities[1],
                inputSuggestSea=quantities[2], inputSuggestTotal=total,
                observationCategory=str(row.get('受控分层') or ''),
                observationReason=str(row.get('受控原因') or ''),
            )
    return result


@lru_cache(maxsize=32)
def _read_workbook(path, modified_ns):
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        shop = Path(path).name.split('_精铺')[0]
        return parse_formal_restock(workbook, shop)
    finally:
        workbook.close()


def parse_formal_restock(workbook, shop):
    """Formal sheet is authoritative, including nonzero channel suggestions."""
    title = f'{shop}备货表'
    if title not in workbook.sheetnames:
        return {}
    rows = workbook[title].iter_rows(values_only=True)
    headers = next(rows, ())
    result = {}
    for values in rows:
        source = dict(zip(headers, values))
        key = tuple(str(source.get(k) or '').strip() for k in ('ASIN', 'SKU(Amazon)', '领星SKU'))
        if not all(key):
            continue
        if key in result:
            result[key] = None
            continue
        quantities = [listing_quantity(source.get('建议' + k)) for k in ('空派', '卡航', '海派')]
        total = listing_quantity(source.get('建议合计'))
        if any(q is None for q in quantities) or (total is not None and total != sum(quantities)):
            result[key] = None
            continue
        if source.get('建议合计') not in (None, '') and total is None:
            result[key] = None
            continue
        total = sum(quantities) if total is None else total
        facts = {}
        for field in ('近7d', '近14d', '近30d', '近60d', '近90d', '数据天数',
                      '30日均', '60日均', '近4日均', '销速/天', 'FBA可售', 'FBA预留',
                      '本地仓', '采购中', '采购中-已签收', '已提采购计划', '已提空派计划',
                      '已提慢通道计划', '在途空派', '在途卡航', '渠道待核在途',
                      '现货库存天数', '现货+空派天数', '总量覆盖天数',
                      '本地仓发空派', '本地仓发卡航', '本地仓发海派'):
            try:
                value = float(source.get(field))
                facts[field] = value if math.isfinite(value) and value >= 0 else None
            except (ValueError, TypeError):
                facts[field] = None
        for field in ('销速口径', '采用窗口', '空派预计到达', '慢通道预计到达',
                      '现货预计售罄日', '最快可补入', '到货衔接结果', '到货前缺口',
                      '时效可信度', '执行后连续可售至'):
            facts[field] = str(source[field]) if source.get(field) is not None else None
        price_fields = [key for key in source if isinstance(key, str) and re.fullmatch(r'售价[A-Z]{3}', key)]
        if len(price_fields) == 1:
            field = price_fields[0]
            try:
                price = float(source[field])
                facts[field] = price if math.isfinite(price) and price >= 0 else None
            except (ValueError, TypeError):
                facts[field] = None
        result[key] = dict(inputSuggestAir=quantities[0], inputSuggestKahang=quantities[1],
                           inputSuggestSea=quantities[2], inputSuggestTotal=total,
                           observationCategory='有备货建议' if total else '暂无备货量',
                           observationReason=str(source.get('备货方式') or ''),
                           formalRestock=facts)
    return result


def attach_jingpu_observations(conn, rows, *, today=None):
    
    from .jingpu_snapshot import attach_jingpu_snapshots
    attach_jingpu_snapshots(conn, rows, today=today)
