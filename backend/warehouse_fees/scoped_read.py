"""Restricted fee reads. Apply ownership before totals, pagination and exports.

SKU accounting can span people; it is readable only when complete source evidence
belongs to this scope and reconciles. Never allocate a global amount to a person.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
import hashlib
import io
import re

import openpyxl
from fastapi import HTTPException
from warehouse_fees import evidence, parser
from warehouse_fees.models import FeeBatch as Batch, FeeLine as Line, FeePeriod as Period

NOTE='仅展示当前权限内可确认归属的记录；首页金额为可见作业已提供的费用，不是整月完整核算总额。缺失金额不分摊；跨人SKU核算及无法确认归属的记录不向组员开放。'


@dataclass
class Dataset:
    activities: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    sku_keys: set = field(default_factory=set)
    batches: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)


def load(access, month='', project='', batch_id='', **ignored):
    from warehouse_fees import service
    if batch_id:
        raise HTTPException(403, '只有管理员可查看导入批次预览')
    result=Dataset()
    with service.session() as db:
        service.ready(db)
        query=db.query(Batch, Period.month, Period.project).join(Period, Period.id==Batch.period_id).filter(
            Batch.id==Period.active_batch, Batch.status=='confirmed')
        if month:query=query.filter(Period.month==month)
        if project:query=query.filter(Period.project==project)
        batches=query.limit(25).all()
        if len(batches)>24:
            raise HTTPException(422, '一次最多查询24个有效批次，请选择月份或项目')
        ledger={}
        for batch, m, p in batches:
            ledger[batch.id]=db.query(Line).filter(Line.batch_id==batch.id, Line.grain!='source').all()
    unavailable=False
    for batch, m, p in batches:
        records=[]
        source_complete=False
        try:
            content=service.path(batch.id).read_bytes()
            if hashlib.sha256(content).hexdigest()!=batch.sha256:
                raise ValueError('hash mismatch')
            parsed, notices=evidence.cached_read(batch.id, batch.sha256, content)
            unavailable |= bool(notices)
            source_complete=not notices
            
            records=[dict(r) for r in parsed]
        except (OSError, ValueError, KeyError):
            unavailable=True
        by_sku=defaultdict(list)
        visible=set()
        for index, record in enumerate(records):
            by_sku[record['feeType'], record['sku']].append(index)
            person=record.get('responsiblePerson', '')
            if access.allows_person(person) or access.allows_group(record['group']):
                visible.add(index)
                row=dict(record, batchId=batch.id, month=m, project=p, feeName=parser.TYPES[record['feeType']])
                row['originalOwner']=record['owner']
                row['owner']=person if not owner_missing(person) else record['owner']
                row['ownerBasis']='原表个人负责人' if not owner_missing(person) else '原表组别负责人'
                
                maximum=max(v for v in evidence.SPECS[row['sheet']].values() if isinstance(v, int))
                row['values']=row['values'][:maximum+1]
                result.activities.append(row)
        allowed=[]
        for line in ledger[batch.id]:
            if line.grain in {'group', 'document'} and access.allows_group(line.group_name):
                allowed.append(line)
            elif line.grain=='sku':
                if not source_complete:continue
                indexes=by_sku[line.fee_type, line.sku]
                if not indexes or not set(indexes)<=visible:
                    continue
                matching=[records[i] for i in indexes]
                amounts=[evidence.number(r['amount']) for r in matching]
                quantities=[evidence.number(r['quantity']) for r in matching]
                
                if any(v is None for v in amounts) or line.amount is None or sum(amounts, Decimal(0))!=line.amount:
                    continue
                if line.quantity is not None and (any(v is None for v in quantities) or sum(quantities, Decimal(0))!=line.quantity):
                    continue
                allowed.append(line)
                result.sku_keys.add((batch.id, line.fee_type, line.sku))
        result.lines.extend((line, m, p) for line in allowed)
        if visible or allowed:
            result.batches[batch.id]=(m, p)
    if unavailable:
        result.warnings.append('部分原始依据暂不可用，相关记录未向当前账号开放，请管理员核查。')
    return result


def owner_missing(value):
    from warehouse_fees.analysis import owner_missing as missing
    return missing(value)


def analysis_scope(access, **filters):
    data=load(access, **filters)
    accounting={}
    for row, month, project in data.lines:
        if row.grain=='sku':
            accounting[month, project, row.fee_type, row.sku]=(row.quantity, row.amount)
    return data.activities, accounting, data.warnings


def matching(lines, grain='sku', q='', fee_type='', group='', owner='', warehouse='', **ignored):
    if grain not in {'sku', 'group', 'document'}:
        raise HTTPException(422, '统计层级不支持')
    terms=list(dict.fromkeys(v.casefold() for v in re.split(r'[\s,，;；]+', q.strip()) if v))
    if len(terms)>500:raise HTTPException(422, '一次最多查询500个SKU')
    return [(r,m,p) for r,m,p in lines if r.grain==grain and (not fee_type or r.fee_type==fee_type)
            and (not group or r.group_name==group) and (not owner or r.owner_name==owner)
            and (not warehouse or r.warehouse==warehouse)
            and (not terms or (r.sku.casefold() in terms if len(terms)>1 else terms[0] in r.sku.casefold()))]


def listing(access, page=1, **filters):
    from warehouse_fees import service
    data=load(access, **filters)
    rows=sorted(matching(data.lines, **filters), key=lambda item:(item[1],item[0].id), reverse=True)
    shown=rows[(page-1)*50:page*50] if page else rows
    amounts=[r.amount for r,m,p in rows]
    return dict(items=[service.row_json(r,m,p) for r,m,p in shown], total=len(rows),
                amount=evidence.money(sum((v for v in amounts if v is not None), Decimal(0))) if not amounts or any(v is not None for v in amounts) else None,
                missingAmounts=sum(v is None for v in amounts), note=NOTE, warnings=data.warnings)


def workbook_export(access, **filters):
    data=load(access,**filters)
    rows=matching(data.lines,**filters)
    if len(rows)>100000:raise HTTPException(422,'导出超过10万行，请缩小范围')
    book=openpyxl.Workbook(write_only=True)
    sheet=book.create_sheet('费用明细')
    sheet.append(['月份','项目','层级','SKU','组别','负责人','仓库','费用类型','数量','金额','业务日期','单据号','来源工作表','来源行'])
    for row,month,project in rows:
        values=[month,project,row.grain,row.sku,row.group_name,row.owner_name,row.warehouse,parser.TYPES[row.fee_type],
                row.quantity,row.amount,row.business_date,row.document_no,row.sheet,row.source_row]
        cells=[]
        for index,value in enumerate(values):
            cell=openpyxl.cell.WriteOnlyCell(sheet,value)
            if isinstance(value,str):cell.data_type='s'
            if index in (8,9):cell.number_format='#,##0.00'
            cells.append(cell)
        sheet.append(cells)
    guide=book.create_sheet('权限与口径')
    guide.append([access.label]);guide.append([NOTE])
    output=io.BytesIO();book.save(output);book.close()
    return output.getvalue()


def dashboard(access, month='', project='', batch_id='', **ignored):
    from warehouse_fees.service import type_comparisons
    data=load(access, project=project, batch_id=batch_id)
    current=[r for r in data.activities if not month or r['month']==month]
    previous_month=''
    if month and re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])',month):
        year,part=map(int,month.split('-'))
        previous_month=f'{year if part>1 else year-1:04d}-{part-1 if part>1 else 12:02d}'
    previous=[r for r in data.activities if r['month']==previous_month]
    def sums(rows, field):
        result=defaultdict(lambda:Decimal(0))
        for row in rows:
            value=evidence.number(row[field])
            if value is not None:result[row['feeType']]+=value
        return result
    amounts,quantities=sums(current,'amount'),sums(current,'quantity')
    def missing(rows):
        result=defaultdict(int)
        for row in rows:
            if row['quantity'] is None or row['amount'] is None:result[row['feeType']]+=1
        return result
    groups,trend=defaultdict(lambda:Decimal(0)),defaultdict(lambda:Decimal(0))
    for row in current:groups[row['group']]+=evidence.number(row['amount']) or 0
    for row in data.activities:trend[row['month']]+=evidence.number(row['amount']) or 0
    total=sum(amounts.values(),Decimal(0))
    inbound={'qc','unpack','borrow','storage','abnormal'}
    return dict(total=evidence.money(total), inbound=evidence.money(sum((v for k,v in amounts.items() if k in inbound),Decimal(0))),
                outbound=evidence.money(sum((v for k,v in amounts.items() if k not in inbound),Decimal(0))),
                storage=evidence.money(amounts['storage']), skuCount=len({r['sku'] for r in current}),
                byType=type_comparisons(amounts,quantities,sums(previous,'amount'),sums(previous,'quantity'),bool(previous),missing(current),missing(previous)),
                previousMonth=previous_month, hasPrevious=bool(previous),
                groups=[dict(name=k,amount=evidence.money(v)) for k,v in sorted(groups.items())],
                trend=[dict(month=k,amount=evidence.money(v)) for k,v in sorted(trend.items())],
                months=sorted({m for m,p in data.batches.values()},reverse=True), projects=sorted({p for m,p in data.batches.values()}),
                scopeNote=NOTE, missingAmounts=sum(r['amount'] is None for r in current), warnings=data.warnings)


def owner_totals(access, **filters):
    data=load(access, **filters)
    owners=defaultdict(list)
    for row in data.activities:
        for name in access.person_names(row['owner']):
            owners[name].append(row)
    def amount(rows,kinds):
        return evidence.money(sum((evidence.number(r['amount']) or Decimal(0) for r in rows if r['feeType'] in kinds),Decimal(0)))
    incoming={'qc','unpack','borrow','storage','abnormal'}
    outgoing={'shipping','sample','disposal'}
    return dict(items=[dict(owner=name,total=amount(rows,incoming|outgoing),inbound=amount(rows,incoming),
                           outbound=amount(rows,outgoing),storage=amount(rows,{'storage'})) for name,rows in sorted(owners.items())],
                warning=NOTE)


def source_values(line, data, access):
    values=list(line.payload.get('values',[]))
    if line.sheet=='按sku打包费':
        allowed={kind for batch,kind,sku in data.sku_keys if batch==line.batch_id and sku==line.sku}
        if not allowed:return None
        for kind,(quantity,amount) in parser.SKU_COLUMNS.items():
            if kind not in allowed:
                for index in (quantity-1,amount-1):
                    if index<len(values):values[index]=None
        
        columns={0}|{i-1 for kind in allowed for i in parser.SKU_COLUMNS[kind]}
        return [value if index in columns else None for index,value in enumerate(values)]
    if line.sheet=='汇总':
        group,_=parser.split_owner(values[0] if values else '')
        if not access.allows_group(group):return None
        
        return values[:16]
    return None


def line_source(identity, access):
    from warehouse_fees import service
    data=load(access)
    found=next(((r,m,p) for r,m,p in data.lines if r.id==identity),None)
    if found is None:raise HTTPException(403,'该费用记录不在当前数据权限内')
    row,month,project=found
    values=source_values(row,data,access)
    if values is None:raise HTTPException(403,'该原始依据包含其他归属数据，请在可见作业明细中核对')
    return {**service.row_json(row,month,project),'source':{'values':values,'formulas':{}},'scopeNote':NOTE}


def source_listing(access, section='汇总', page=1, **filters):
    from warehouse_fees import service
    from warehouse_fees.fields import columns
    if section not in {'汇总','附件一','按sku打包费'}:raise HTTPException(422,'工作表不支持')
    data=load(access,**filters)
    records=[]
    with service.session() as db:
        raw=db.query(Line).filter(Line.batch_id.in_(data.batches),Line.grain=='source',Line.sheet==('汇总' if section=='附件一' else section)).order_by(Line.source_row).all()
    allowed_skus={r.sku for r,m,p in matching(data.lines,**{**filters,'grain':'sku'})}
    for row in raw:
        original=list(row.payload.get('values',[]))
        if section=='附件一':
            if len(original)<=18:continue
            group,owner=parser.split_owner(original[18])
            if not access.allows_group(group):continue
            values=[None]*18+original[18:27]
        else:
            values=source_values(row,data,access)
            if values is None:continue
            group,owner=parser.split_owner(values[0] if values else '') if section=='汇总' else ('','')
            if section=='汇总' and (row.source_row<5 or not group):continue
            if section=='按sku打包费' and row.sku not in allowed_skus:continue
        if filters.get('group') and group!=filters['group']:continue
        if filters.get('owner') and filters['owner'] not in owner.split('、'):continue
        month,project=data.batches[row.batch_id]
        records.append({**{str(i):v for i,v in enumerate(values)},'group':group,'owner':owner,'month':month,'project':project,'sourceRow':row.source_row})
    return dict(columns=columns(section),items=records[(page-1)*50:page*50] if page else records,total=len(records),warnings=[NOTE])
