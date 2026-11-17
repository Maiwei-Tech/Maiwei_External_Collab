import hashlib
import io
import os
import tempfile
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import openpyxl
from fastapi import HTTPException
from sqlalchemy import func, select, inspect
from sqlalchemy.exc import IntegrityError
from fba_inbound.datadir import data_root, disk_ready
from warehouse_fees.models import FeePeriod as Period, FeeBatch as Batch, FeeLine as Line, FeeAdjustment as Adjustment
from warehouse_fees import parser


def session():
    from database import SessionLocal
    return SessionLocal()


def ready(db):
    if not inspect(db.get_bind()).has_table('warehouse_fee_batches'):
        raise HTTPException(503, '月度仓库打包费用尚未部署数据库迁移151')


def now(): return datetime.now(timezone.utc)


def folder(): return data_root('warehouse-fees')


def path(batch_id): return folder() / (str(uuid.UUID(batch_id)) + '.xlsx')


def restore_source(batch_id, digest, content):
    """Publish a missing original atomically; never replace conflicting evidence."""
    target = path(batch_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise HTTPException(409, '已有原文件校验失败，请联系管理员核查；未覆盖原件')
        return False
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.tmp', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, target)
        except FileExistsError:
            if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                raise HTTPException(409, '已有原文件校验失败，请联系管理员核查；未覆盖原件')
            return False
        return True
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def public(row, period):
    return {'id': row.id, 'month': period.month, 'project': period.project, 'filename': row.filename, 'status': row.status,
            'version': row.version, 'createdBy': row.created_name, 'createdAt': row.created_at.isoformat(),
            'confirmedAt': row.confirmed_at.isoformat() if row.confirmed_at else None,
            'summary': row.summary, 'issues': row.issues}


def upload(uid, name, month, project, filename, content):
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month): raise HTTPException(422, '费用月份格式应为YYYY-MM')
    project = project.strip()
    if not project or len(project) > 100: raise HTTPException(422, '请填写1至100字项目名称')
    if not disk_ready(): raise HTTPException(503, '文件数据盘尚未就绪')
    try: lines, summary, issues = parser.parse(content)
    except (ValueError, IndexError, TypeError) as exc: raise HTTPException(422, '解析失败：' + str(exc)) from None
    file_month = re.search(r'(20\d{2})年(\d{1,2})月', filename)
    if file_month and f'{file_month[1]}-{int(file_month[2]):02d}' != month:
        issues.append({'sheet': '文件名', 'row': 0, 'severity': 'warning', 'message': '所选费用月份与文件名月份不同，请核对费用归属月份'})
        summary['warningCount'] += 1
    digest, key, identity = hashlib.sha256(content).hexdigest(), month + ':' + project, str(uuid.uuid4())
    with session() as db:
        ready(db)
        if not db.get(Period, key):
            db.add(Period(id=key, month=month, project=project))
            try: db.commit()
            except IntegrityError: db.rollback()
        period = db.execute(select(Period).where(Period.id == key).with_for_update()).scalar_one()
        old = db.query(Batch).filter_by(period_id=key, sha256=digest).first()
        if old:
            restored = restore_source(old.id, digest, content)
            if old.status == 'draft' and old.summary.get('parserVersion', 1) < parser.PARSER_VERSION:
                if db.query(Adjustment).filter_by(batch_id=old.id).count():
                    raise HTTPException(409, '该草稿已有人工调整，请用修订文件另行导入，保留调整历史')
                previous = old.summary
                db.query(Line).filter_by(batch_id=old.id).delete(synchronize_session=False)
                db.bulk_insert_mappings(Line, [{**row, 'batch_id': old.id} for row in lines])
                old.summary, old.issues = summary, issues
                old.version += 1
                db.add(Adjustment(batch_id=old.id, line_id=0, actor_id=uid, created_at=now(), before=previous,
                                  after={'parserVersion': parser.PARSER_VERSION}, reason='按原表保留规则重新解析未确认草稿；仅汇总及按sku打包费'))
                db.commit()
            return {**public(old, period), "sourceRestored": restored}
        batch = Batch(id=identity, period_id=key, filename=Path(filename).name[:255], sha256=digest, status='draft', version=1,
                      created_by=uid, created_name=name, created_at=now(), summary=summary, issues=issues)
        db.add(batch)
        db.flush()
        db.bulk_insert_mappings(Line, [{**row, 'batch_id': identity} for row in lines])
        target = path(identity)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        try: db.commit()
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return public(batch, period)


def batch_list():
    with session() as db:
        ready(db)
        return [public(row, period) for row, period in db.query(Batch, Period).join(Period, Period.id == Batch.period_id)
                .order_by(Batch.created_at.desc()).limit(100)]


def detail(identity):
    with session() as db:
        ready(db)
        row = db.get(Batch, identity)
        if not row: raise HTTPException(404, '导入批次不存在')
        return public(row, db.get(Period, row.period_id))


def confirm(identity, uid, version, acknowledge):
    with session() as db:
        ready(db)
        row = db.get(Batch, identity)
        if not row: raise HTTPException(404, '导入批次不存在')
        period = db.execute(select(Period).where(Period.id == row.period_id).with_for_update()).scalar_one()
        db.expire(row)
        if row.status == 'confirmed' and period.active_batch == row.id: return public(row, period)
        if row.status != 'draft' or row.version != version: raise HTTPException(409, '批次状态或版本已变化，请刷新')
        if row.summary['blockingErrors'] or not row.summary['balanced']:
            raise HTTPException(409, '存在必填费用错误或汇总差异，请核对并重新导入')
        if row.summary['warningCount'] and not acknowledge: raise HTTPException(422, '请核对并确认已知异常说明')
        original = path(row.id)
        if not original.exists() or hashlib.sha256(original.read_bytes()).hexdigest() != row.sha256:
            raise HTTPException(409, '原文件缺失或校验失败，不能确认')
        previous = db.get(Batch, period.active_batch) if period.active_batch else None
        if previous:
            previous.status = 'superseded'
            previous.version += 1
        row.status, row.confirmed_by, row.confirmed_at = 'confirmed', uid, now()
        row.version += 1
        period.active_batch = row.id
        db.commit()
        return public(row, period)


def selected(db, month='', project='', batch_id='', grain='sku', q='', fee_type='', group='', warehouse='', owner='', admin=False, access=None):
    if access is not None and not access.unrestricted:
        raise RuntimeError('Restricted fee reads must use scoped_read before aggregation')
    if grain not in {'sku', 'group', 'document'}: raise HTTPException(422, '统计层级不支持')
    query = db.query(Line).join(Batch, Batch.id == Line.batch_id).join(Period, Period.id == Batch.period_id).filter(Line.grain == grain)
    if batch_id:
        if not admin: raise HTTPException(403, '只有管理员可查看未确认导入')
        query = query.filter(Batch.id == batch_id)
    else: query = query.filter(Period.active_batch == Batch.id, Batch.status == 'confirmed')
    if month: query = query.filter(Period.month == month)
    if project: query = query.filter(Period.project == project)
    if fee_type: query = query.filter(Line.fee_type == fee_type)
    if group: query = query.filter(Line.group_name == group)
    if warehouse: query = query.filter(Line.warehouse == warehouse)
    if owner: query = query.filter(Line.owner_name == owner)
    terms = list(dict.fromkeys(t.casefold() for t in re.split(r'[\s,，;；]+', q.strip()) if t))
    if len(terms) > 500: raise HTTPException(422, '一次最多查询500个SKU')
    if len(terms) > 1: query = query.filter(func.lower(Line.sku).in_(terms))
    elif terms:
        term = terms[0].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        query = query.filter(Line.sku.ilike('%' + term + '%', escape='\\'))
    return query


def row_json(row, month='', project=''):
    return {'id': row.id, 'batchId': row.batch_id, 'month': month, 'project': project, 'grain': row.grain, 'feeType': row.fee_type,
            'feeName': parser.TYPES.get(row.fee_type, row.fee_type), 'sku': row.sku, 'group': row.group_name,
            'owner': row.owner_name, 'warehouse': row.warehouse, 'documentNo': row.document_no, 'businessDate': row.business_date,
            'quantity': str(row.quantity) if row.quantity is not None else None, 'amount': str(row.amount) if row.amount is not None else None,
            'unitAmount': str((row.amount / row.quantity).quantize(Decimal('.01'), rounding=parser.ROUND_HALF_UP)) if row.quantity and row.amount is not None else None,
            'sheet': row.sheet, 'sourceRow': row.source_row}


def listing(page=1, **filters):
    access=filters.get('access')
    if access is not None and not access.unrestricted:
        from warehouse_fees import scoped_read
        return scoped_read.listing(access,page,**{k:v for k,v in filters.items() if k!='access'})
    with session() as db:
        ready(db)
        query = selected(db, **filters)
        total = query.count()
        amount = query.with_entities(func.sum(Line.amount)).scalar()
        missing = query.filter(Line.amount.is_(None)).count()
        return {'items': [row_json(r, m, p) for r, m, p in query.with_entities(Line, Period.month, Period.project).order_by(Line.id).offset((page-1)*50).limit(50)],
                'total': total, 'amount': str(amount) if amount is not None else (None if total else '0.00'), 'missingAmounts': missing}


def type_comparisons(by_type, quantities, previous, previous_quantities, has_previous, missing, previous_missing):
    from warehouse_fees.evidence import money
    result = []
    for key, name in parser.TYPES.items():
        amount, quantity = by_type.get(key) or Decimal(0), quantities.get(key)
        prior_amount, prior_quantity = previous.get(key) or Decimal(0), previous_quantities.get(key)
        unit = amount / quantity if quantity and quantity > 0 and not missing.get(key) else None
        prior_unit = prior_amount / prior_quantity if prior_quantity and prior_quantity > 0 and not previous_missing.get(key) else None
        change = amount - prior_amount if has_previous else None
        volume = (quantity - prior_quantity) * prior_unit if has_previous and unit is not None and prior_unit is not None else None
        result.append(dict(type=key, name=name, amount=money(amount), quantity=money(quantity), unitAmount=money(unit),
                           previousQuantity=money(prior_quantity) if has_previous else None,
                           previousAmount=money(prior_amount) if has_previous else None, changeAmount=money(change),
                           quantityImpact=money(volume), unitImpact=money(change - Decimal(money(volume))) if volume is not None else None))
    return result


def dashboard(month='', project='', batch_id='', admin=False, access=None):
    if access is not None and not access.unrestricted:
        from warehouse_fees import scoped_read
        return scoped_read.dashboard(access,month,project,batch_id)
    with session() as db:
        ready(db)
        query = selected(db, month=month, project=project, batch_id=batch_id, admin=admin)
        by_type = dict(query.with_entities(Line.fee_type, func.sum(Line.amount)).group_by(Line.fee_type).all())
        quantities = dict(query.with_entities(Line.fee_type, func.sum(Line.quantity)).group_by(Line.fee_type).all())
        previous_month = ''
        previous = {}
        previous_quantities, previous_missing = {}, {}
        missing = dict(query.filter(Line.quantity.is_(None), Line.amount.is_not(None), Line.amount != 0).with_entities(Line.fee_type, func.count()).group_by(Line.fee_type).all())
        has_previous = False
        if month and re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month) and not batch_id:
            year, part = map(int, month.split('-'))
            previous_month = f'{year if part > 1 else year - 1:04d}-{part - 1 if part > 1 else 12:02d}'
            old = selected(db, month=previous_month, project=project)
            has_previous = old.count() > 0
            previous = dict(old.with_entities(Line.fee_type, func.sum(Line.amount)).group_by(Line.fee_type).all())
            previous_quantities = dict(old.with_entities(Line.fee_type, func.sum(Line.quantity)).group_by(Line.fee_type).all())
            previous_missing = dict(old.filter(Line.quantity.is_(None), Line.amount.is_not(None), Line.amount != 0).with_entities(Line.fee_type, func.count()).group_by(Line.fee_type).all())
        total = sum((v or Decimal(0) for v in by_type.values()), Decimal(0))
        groups = selected(db, month=month, project=project, batch_id=batch_id, admin=admin, grain='group').with_entities(Line.group_name, func.sum(Line.amount))
        groups = groups.group_by(Line.group_name).order_by(func.sum(Line.amount).desc()).all()
        trend = selected(db, project=project).with_entities(Period.month, func.sum(Line.amount)).group_by(Period.month).order_by(Period.month).all()
        periods = db.query(Period.month, Period.project).filter(Period.active_batch.is_not(None)).order_by(Period.month.desc()).all()
        return {'total': str(total), 'inbound': str(sum((by_type.get(k) or Decimal(0) for k in ['qc', 'unpack', 'borrow', 'storage', 'abnormal']), Decimal(0))),
                'outbound': str(sum((by_type.get(k) or Decimal(0) for k in ['shipping', 'sample', 'disposal']), Decimal(0))),
                'storage': str(by_type.get('storage') or Decimal(0)), 'skuCount': query.with_entities(func.count(func.distinct(Line.sku))).scalar(),
                'byType': type_comparisons(by_type, quantities, previous, previous_quantities, has_previous, missing, previous_missing),
                'previousMonth': previous_month, 'hasPrevious': has_previous,
                'groups': [{'name': k, 'amount': str(v or Decimal(0))} for k, v in groups],
                'trend': [{'month': m, 'amount': str(v or Decimal(0))} for m, v in trend],
                'months': sorted({m for m, _ in periods}, reverse=True), 'projects': sorted({p for _, p in periods})}


def owner_totals(month='', project='', batch_id='', admin=False, access=None):
    """Owner amounts use group accounting rows, never incomplete activity sums."""
    if access is not None and not access.unrestricted:
        from warehouse_fees import scoped_read
        return scoped_read.owner_totals(access,month=month,project=project,batch_id=batch_id)
    from warehouse_fees.analysis import attach_owners
    from warehouse_fees.evidence import money
    from collections import defaultdict
    with session() as db:
        ready(db)
        query = selected(db, month=month, project=project, batch_id=batch_id, admin=admin, grain='group')
        rows = [row_json(row) for row in query.all()]
    warning = attach_owners(rows)
    grouped = defaultdict(list)
    for row in rows:
        name = row['owner'] or '待确认负责人'
        
        for key in {name, *(part.strip() for part in re.split(r'[、,，;；]+', name) if part.strip())}:
            grouped[key].append(row)
    def amount(records, kinds):
        values = [r['amount'] for r in records if r['feeType'] in kinds]
        
        return money(sum((Decimal(v) for v in values if v is not None), Decimal(0)))
    inbound = {'qc', 'unpack', 'borrow', 'storage', 'abnormal'}
    outbound = {'shipping', 'sample', 'disposal'}
    return dict(items=[dict(owner=name, total=amount(records, inbound | outbound),
                           inbound=amount(records, inbound), outbound=amount(records, outbound),
                           storage=amount(records, {'storage'})) for name, records in sorted(grouped.items())], warning=warning)


def adjust(identity, line_id, version, uid, amount, quantity, reason):
    with session() as db:
        ready(db)
        batch = db.execute(select(Batch).where(Batch.id == identity).with_for_update()).scalar_one_or_none()
        if not batch: raise HTTPException(404, '批次不存在')
        if batch.status != 'draft' or batch.version != version: raise HTTPException(409, '仅可修改当前版本的未确认批次')
        row = db.get(Line, line_id)
        if not row or row.batch_id != identity or row.grain not in {'sku', 'group'}: raise HTTPException(422, '仅支持调整费用核算行，原始单据保留原值')
        before = {'amount': str(row.amount) if row.amount is not None else None, 'quantity': str(row.quantity) if row.quantity is not None else None}
        row.amount, row.quantity = amount, quantity
        db.flush()
        rows = db.query(Line).filter_by(batch_id=identity).all()
        summary = parser.reconcile([{'grain': r.grain, 'fee_type': r.fee_type, 'amount': r.amount} for r in rows], parser.decimal(batch.summary['declaredTotal']))
        batch.summary = {**batch.summary, **summary}
        
        batch.version += 1
        db.add(Adjustment(batch_id=identity, line_id=line_id, actor_id=uid, created_at=now(), before=before,
                          after={'amount': str(amount), 'quantity': str(quantity) if quantity is not None else None}, reason=reason))
        db.commit()
        return public(batch, db.get(Period, batch.period_id))


def workbook_export(**filters):
    access=filters.get('access')
    if access is not None and not access.unrestricted:
        from warehouse_fees import scoped_read
        return scoped_read.workbook_export(access,**{k:v for k,v in filters.items() if k!='access'})
    with session() as db:
        ready(db)
        query = selected(db, **filters)
        if query.count() > 100000: raise HTTPException(422, '导出超过10万行，请缩小范围')
        book = openpyxl.Workbook(write_only=True)
        sheet = book.create_sheet('费用明细')
        headers = ['月份', '项目', '层级', 'SKU', '组别', '负责人', '仓库', '费用类型', '数量', '金额', '业务日期', '单据号', '来源工作表', '来源行']
        sheet.append(headers)
        for row in query.order_by(Line.id).yield_per(500):
            batch = db.get(Batch, row.batch_id); period = db.get(Period, batch.period_id)
            values = [period.month, period.project, row.grain, row.sku, row.group_name, row.owner_name, row.warehouse,
                      parser.TYPES[row.fee_type], row.quantity, row.amount, row.business_date, row.document_no, row.sheet, row.source_row]
            cells = []
            for i, value in enumerate(values):
                cell = openpyxl.cell.WriteOnlyCell(sheet, value)
                if isinstance(value, str): cell.data_type = 's'
                if i in (8, 9): cell.number_format = '#,##0.00'
                cells.append(cell)
            sheet.append(cells)
        output = io.BytesIO(); book.save(output); book.close()
        return output.getvalue()


def template():
    book = openpyxl.Workbook(); book.remove(book.active)
    for name, headers in [('SKU费用', ['SKU', '费用类型', '数量', '金额']), ('组别费用', ['组别', '费用类型', '数量', '金额']), ('汇总', ['项目', '总金额'])]:
        sheet = book.create_sheet(name); sheet.append(headers)
        sheet.freeze_panes = 'A2'
        for col in range(1, len(headers)+1): sheet.column_dimensions[openpyxl.utils.get_column_letter(col)].width = 25
    book['汇总'].append(['亚马逊', None])
    guide = book.create_sheet('填写说明')
    guide.append(['费用类型']); [guide.append([v]) for v in parser.TYPES.values()]
    guide.append(['SKU为文本；金额保留两位；汇总B2填写本月总费用。'])
    guide.append(['组别费用选填。填写时须与SKU各费用类型合计一致，不与SKU费用叠加。'])
    output = io.BytesIO(); book.save(output); book.close(); return output.getvalue()


def source_listing(section='汇总', page=1, **filters):
    access=filters.get('access')
    if access is not None and not access.unrestricted:
        from warehouse_fees import scoped_read
        return scoped_read.source_listing(access,section,page,**{k:v for k,v in filters.items() if k!='access'})
    from warehouse_fees.fields import columns
    if section not in {'汇总', '附件一', '按sku打包费'}: raise HTTPException(422, '工作表不支持')
    with session() as db:
        ready(db)
        
        query = selected(db, **{**filters, 'grain': 'sku', 'q': '', 'group': '', 'owner': '', 'fee_type': '', 'warehouse': ''})
        
        batch_ids = query.with_entities(Line.batch_id).distinct()
        raw = db.query(Line, Period.month, Period.project).join(Batch, Batch.id == Line.batch_id).join(Period, Period.id == Batch.period_id).filter(
            Line.batch_id.in_(batch_ids), Line.grain == 'source', Line.sheet == ('汇总' if section == '附件一' else section))
        if section == '汇总': raw = raw.filter(Line.source_row >= 5)
        if section == '按sku打包费':
            terms = list(dict.fromkeys(t.casefold() for t in re.split(r'[\s,，;；]+', filters.get('q', '').strip()) if t))
            if len(terms) > 500: raise HTTPException(422, '一次最多查询500个SKU')
            if len(terms) > 1: raw = raw.filter(func.lower(Line.sku).in_(terms))
            elif terms:
                term = terms[0].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
                raw = raw.filter(Line.sku.ilike('%' + term + '%', escape='\\'))
        else:
            if filters.get('group'): raw = raw.filter(Line.group_name == filters['group']) if section == '汇总' else raw

        items = []
        for row, month, project in raw.order_by(Batch.created_at, Line.source_row):
            values = row.payload.get('values', [])
            offset = 18 if section == '附件一' else 0
            if section == '附件一' and (row.source_row < 2 or len(values) <= 18 or values[18] is None): continue
            if section == '汇总' and (not values or values[0] is None): continue
            group, owner = parser.split_owner(values[offset]) if section != '按sku打包费' else ('', '')
            if section == '附件一' and ((filters.get('group') and filters['group'] != group)): continue
            item = {str(i): value for i, value in enumerate(values)}
            if section == '按sku打包费': item['0'] = row.sku
            items.append({**item, 'group': group, 'owner': owner, 'month': month, 'project': project, 'sourceRow': row.source_row})
        from warehouse_fees.analysis import attach_owners
        warning = attach_owners(items)
        if filters.get('owner'):
            items = [r for r in items if filters['owner'] in r['owner'].split('、')]
        display_columns = columns(section)
        if section != '按sku打包费':
            display_columns += [
                {'key': 'originalOwner', 'label': '原文件负责人', 'description': '原文件值，不覆盖'},
                {'key': 'ownerBasis', 'label': '负责人来源', 'description': '空白按数据库当前组别负责人补充'}]
        total = len(items)
        return {'warnings': [warning] if warning else [], 'columns': display_columns, 'items': items[(page-1)*50:page*50] if page else items, 'total': total}


def source_export(section='汇总', **filters):
    data = source_listing(section, page=0, **filters)
    book = openpyxl.Workbook(); sheet = book.active; sheet.title = section
    sheet.append(['月份', '项目', '原行号'] + [c['label'] for c in data['columns']])
    for row in data['items']:
        sheet.append([row['month'], row['project'], row['sourceRow']] + [row.get(c['key']) for c in data['columns']])
    for row in sheet:
        for cell in row:
            if isinstance(cell.value, str): cell.data_type = 's'
            elif isinstance(cell.value, (int, float)) and cell.column > 3: cell.number_format = '#,##0.00'
    sheet.freeze_panes = 'D2'
    output = io.BytesIO(); book.save(output); book.close(); return output.getvalue()
