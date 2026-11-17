"""Read existing customs names and the upstream per-unit chargeable weight.

Same weight precedence as generate_shipping_plan.unit_weight_kg: snapshot cw
(the exported 计费重g) then customs 实重(KG). Never substitute ERP gross weight.
"""
from collections import defaultdict
import hashlib
import json
import logging
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from sqlalchemy import bindparam, text

from .supply_quantity_evidence import _object, number

log = logging.getLogger(__name__)


def positive(value):
    value = number(value)
    return value if value is not None and 0 < value <= 1000000 else None


def customs_rows(root, department, country, skus):
    """Use original header matching, cached formula values, and first SKU row."""
    if not skus:
        return {}
    from fba_invoice.params import customs_table_path
    path = customs_table_path(root, department)
    before = path.stat()
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        if country not in book.sheetnames:
            raise ValueError("海关表缺少目的国工作表")
        rows = book[country].iter_rows(values_only=True)
        header = [str(v or '').replace('\n', '') for v in next(rows, ())]
        columns = {key: next((i for i, v in enumerate(header) if key in v), None)
                   for key in ('SKU', '英文品名', '实重')}
        if columns['SKU'] is None or columns['英文品名'] is None:
            raise ValueError("海关表缺少SKU或英文品名列")
        found = {}
        for row in rows:
            def cell(key):
                i = columns[key]
                return row[i] if i is not None and i < len(row) else None
            sku = str(cell('SKU') or '').strip()
            if sku in skus and sku not in found:
                found[sku] = dict(name=str(cell('英文品名') or '').strip(), kg=cell('实重'))
                if len(found) == len(skus):
                    break
    finally:
        book.close()
    after = path.stat()
    if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
        raise ValueError("海关资料正在更新，请重试")
    return found


def resolve_material(snapshot, customs, customs_source, issue=''):
    payload = _object((snapshot or {}).get('payload_json'))
    name = str(customs.get('name') or '').strip()
    name_source = customs_source if name else ''
    if not name:
        name = str(payload.get('hsEn') or '').strip()
        name_source = '备货快照英文报关品名' if name else ''
    weight = positive(payload.get('cw'))
    weight_source = '备货建议计费重g' if weight is not None else ''
    if weight is None:
        kg = number(customs.get('kg'))
        weight = positive(kg * 1000) if kg is not None else None
        weight_source = f'{customs_source} · 实重kg×1000' if weight is not None else ''
    result = dict(englishName=name, weightG=weight, nameSource=name_source,
                  weightSource=weight_source, issue=issue,
                  snapshotId=(snapshot or {}).get('id'),
                  snapshotDate=str((snapshot or {}).get('snapshot_date') or ''),
                  generatedAt=str((snapshot or {}).get('generated_at') or ''))
    result['materialsVersion'] = hashlib.sha256(json.dumps(result, sort_keys=True,
        ensure_ascii=False, default=str).encode()).hexdigest()
    return result


def load_materials(tasks, snapshots=None):
    if not tasks:
        return {}
    from .supply_shipping import business
    from .supply_jobs import now_cn
    from fba_invoice.params import normalize_department
    from fba_invoice.service import source_root
    shops = sorted({t.store_name for t in tasks})
    with business() as conn:
        departments = {str(r['sid']): normalize_department(r['Marketing_Team']) for r in conn.execute(
            text('SELECT sid, Marketing_Team FROM amz_shop_list WHERE sid IN :sids')
            .bindparams(bindparam('sids', expanding=True)),
            {'sids': [int(t.sid) for t in tasks]}).mappings()}
        if snapshots is None:
            records = conn.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(3000) */
                id, snapshot_date, generated_at, shop, asin, seller_sku, local_sku, payload_json
                FROM restock_suggestion_daily_snapshot WHERE snapshot_date=:day AND shop IN :shops''')
                .bindparams(bindparam('shops', expanding=True)),
                dict(day=now_cn().date(), shops=shops)).mappings().all()
            offers = defaultdict(list)
            for r in records:
                offers[(r['shop'], r['asin'], r['seller_sku'], r['local_sku'])].append(dict(r))
            snapshots = {}
            for t in tasks:
                matched = offers[(t.store_name, t.asin, t.seller_sku, t.local_sku)]
                if len(matched) == 1:
                    snapshots[t.id] = matched[0]
    groups = defaultdict(list)
    for t in tasks:
        country = {'UK':'英国', 'DE':'德国', 'AU':'澳洲'}.get(t.store_name.rsplit('-', 1)[-1])
        groups[(departments.get(t.sid), country)].append(t)
    result = {}
    for (department, country), members in groups.items():
        found, issue = {}, ''
        if not department or not country:
            issue = '店铺部门或国家无法匹配海关资料；可核实后补填'
        else:
            try:
                found = customs_rows(source_root(), department, country,
                                     {t.local_sku for t in members if t.local_sku})
            except (OSError, ValueError, BadZipFile, KeyError, ParseError, InvalidFileException):
                log.warning('event=restock.materials.customs_unavailable department=%s country=%s', department, country)
                issue = '海关资料暂不可读；已保留快照资料，缺项请核实后补填或稍后重试'
        for t in members:
            snapshot = snapshots.get(t.id)
            note = issue
            if not snapshot:
                note = '未找到当天唯一匹配的建议快照；重量暂不使用其他日期资料'
            result[t.id] = resolve_material(snapshot, found.get(t.local_sku, {}),
                f'海关表 · {department or "未匹配"}/{country or "未匹配"}', note)
    return result


def freeze_material(choice, automatic):
    """Submitted values are editable; retain server-read originals and overrides."""
    from fastapi import HTTPException
    if choice.materialsVersion and choice.materialsVersion != automatic['materialsVersion']:
        raise HTTPException(409, '品名或重量来源已更新，请重新打开凑票窗口核对')
    evidence = dict(automatic)
    evidence['nameEdited'] = choice.englishName != automatic['englishName']
    evidence['weightEdited'] = choice.weightG != automatic['weightG']
    evidence['usedNameSource'] = '运营填写/修改' if evidence['nameEdited'] else automatic['nameSource']
    evidence['usedWeightSource'] = '运营填写/修改' if evidence['weightEdited'] else automatic['weightSource']
    return evidence
