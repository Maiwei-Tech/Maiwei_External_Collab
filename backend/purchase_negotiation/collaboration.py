"""Buyer-owned work, independent of the rolling Top / generated AI batches."""
from datetime import date, datetime
import io
import json
import os
import sqlite3
from typing import Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, JSONResponse
from openpyxl import Workbook
from .formatting import display_number
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from auth.dependencies import get_current_active_user
from auth.models import User
from auth.utils import is_admin
from database import get_db
from supply_chain import access as supply_acl
from . import collaboration_store as store, service
from .images import with_images, product_images
from . import quote_reference
from .schemas import ReportQuery

router = APIRouter(prefix='/collaboration', tags=['采购议价协作'])
STATUSES = {'unassigned': '关注待办', 'assigned': '待开始', 'negotiating': '跟进中', 'paused': '暂缓', 'closed': '已结束'}
OUTCOMES = {'quoted': '获得新报价', 'agreement': '已登记议价结果', 'no_discount': '暂无让价空间', 'no_demand': '暂无采购需求', 'alternative': '寻找备选供应商', 'cancelled': '不再推进'}
DELETED_IDS = """SELECT task_id FROM events WHERE action IN ('delete','restore') GROUP BY task_id
                 HAVING MAX(CASE WHEN action='delete' THEN id ELSE 0 END) > MAX(CASE WHEN action='restore' THEN id ELSE 0 END)"""


def manager(user, db):
    return supply_acl.manager(user, db)


def participant(user, db):
    return manager(user, db) or supply_acl.sourcing(user, db)


def require_participant(user, db):
    if not participant(user, db):
        raise HTTPException(403, '仅有采购授权的在职成员或管理员可关注商品、发起议价')


def require_team_manager(user, db):
    if not manager(user, db):
        raise HTTPException(403, '仅采购负责人或管理员可删除、恢复或查看已删除的团队议价记录')


def principal(user, db, preview_user_id=None):
    if preview_user_id:
        if not is_admin(user):
            raise HTTPException(403, '仅管理员可只读预览人员视角')
        target = db.get(User, preview_user_id)
        if target is None or is_admin(target) or not supply_acl.sourcing(target, db):
            raise HTTPException(404, '采购成员不存在或已失去授权')
        return target
    return user


def staff(db):
    return [u for u in supply_acl.staff(db) if not is_admin(u) and supply_acl.sourcing(u, db)]


def person(u):
    return {'id': u.id, 'name': u.full_name or u.username}


def assigned_admins(db, identities):
    ids = {uid for uid in identities if uid is not None}
    return [u for u in db.query(User).filter(User.id.in_(ids), User.is_active.is_(True)).all() if is_admin(u)] if ids else []


def names(db, identities=()):
    
    def label(u):
        return (u.full_name or u.username) + ('（管理员）' if is_admin(u) else '')
    people = {u.id: label(u) for u in supply_acl.staff(db)}
    people.update({u.id: label(u) for u in assigned_admins(db, set(identities) - people.keys())})
    return people


def task_people(rows):
    return {r[field] for r in rows for field in ('assignee_id', 'manager_id')}


def scope(user, db, personal_attention=False):
    if personal_attention:
        return ('manager_id=? AND status=\'unassigned\'', [user.id]) if participant(user, db) else ('1=0', [])
    
    if manager(user, db):
        return '1=1', []
    return ('assignee_id=?', [user.id]) if supply_acl.sourcing(user, db) else ('1=0', [])


def attention_summary(c, user, db):
    """The resume entry spans warehouses; authorization still precedes aggregation."""
    clause, args = scope(user, db, personal_attention=True)
    groups = dict.fromkeys(('jingpu', 'puhuo', 'australia', 'shein'), 0)
    for row in c.execute(f"SELECT group_key,COUNT(*) AS count FROM tasks WHERE status='unassigned' AND {clause} GROUP BY group_key", args):
        groups[row['group_key']] = row['count']
    revision = c.execute('SELECT COALESCE(MAX(e.id),0) FROM events e JOIN tasks t ON t.id=e.task_id WHERE t.manager_id=?', [user.id]).fetchone()[0]
    return {'attention_count': sum(groups.values()), 'attention_groups': groups, 'attention_revision': revision}


def writable(request: Request):
    if request.query_params.get('preview_user_id'):
        raise HTTPException(403, '人员视角预览仅可查看，不能办理或生成AI')


def is_deleted(c, identity):
    row = c.execute("SELECT action FROM events WHERE task_id=? AND action IN ('delete','restore') ORDER BY id DESC LIMIT 1", [identity]).fetchone()
    return bool(row and row['action'] == 'delete')


def deletion_info(c, identity):
    row = c.execute("SELECT actor_name,created_at,payload FROM events WHERE task_id=? AND action='delete' ORDER BY id DESC LIMIT 1", [identity]).fetchone()
    return {'by': row['actor_name'], 'at': row['created_at'], 'reason': json.loads(row['payload'])['reason']} if row else None


def deletion_infos(c, ids):
    if not ids:
        return {}
    marks = ','.join('?' for _ in ids)
    rows = c.execute(f"""SELECT e.* FROM events e JOIN
        (SELECT task_id,MAX(id) AS last_id FROM events WHERE action='delete' AND task_id IN ({marks}) GROUP BY task_id) last
        ON e.id=last.last_id""", ids).fetchall()
    return {r['task_id']: {'by': r['actor_name'], 'at': r['created_at'], 'reason': json.loads(r['payload'])['reason']} for r in rows}


def task_row(c, identity, user, db, include_deleted=False):
    clause, params = scope(user, db)
    clause = f"(({clause}) AND assignee_id IS NOT NULL) OR (manager_id=? AND assignee_id IS NULL)" if participant(user, db) else clause
    if participant(user, db):
        params.append(user.id)
    clause = f'({clause})'
    if not include_deleted:
        clause += f' AND id NOT IN ({DELETED_IDS})'
    row = c.execute(f'SELECT * FROM tasks WHERE id=? AND {clause}', [identity, *params]).fetchone()
    if row is None:
        raise HTTPException(404, '议价任务不存在或无权查看')
    return row


def public(row, people):
    value = dict(row)
    value['snapshot'] = json.loads(value['snapshot'])
    value['assignee_name'] = people.get(value['assignee_id'], '原采购待交接' if value['assignee_id'] else '尚未发起')
    value['manager_name'] = people.get(value['manager_id'], '管理员')
    value.pop('create_key', None)
    return value


def audit(c, task_id, user, action, payload, key):
    c.execute('INSERT INTO events(task_id,actor_id,actor_name,action,payload,created_at,event_key) VALUES(?,?,?,?,?,?,?)',
              (task_id, user.id, person(user)['name'], action, json.dumps(payload, ensure_ascii=False), store.now(), key))




class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class ProductKey(Input):
    sku: str = Field(min_length=1, max_length=255)
    currency: str = Field(min_length=1, max_length=20)
    supplier_id: int = Field(ge=1)
    script_id: str | None = Field(default=None, min_length=32, max_length=32)


class PreparationInput(Input):
    inquiry_quantity: int | None = Field(default=None, gt=0, le=10**12, strict=True)
    target_price: float | None = Field(default=None, gt=0, le=1e9, allow_inf_nan=False, strict=True)
    script_id: str | None = Field(default=None, min_length=32, max_length=32)


def script_preparation(product, body, reference, user, group, start, end):
    value = quote_reference.preparation(product, body, reference)
    identity = product.script_id or body.script_id
    if identity:
        from . import negotiation_scripts as scripts
        value['smart_script'] = scripts.draft(identity, user.id, scripts.context(group, product, start, end, body))
    return value


class Create(PreparationInput):
    products: list[ProductKey] = Field(min_length=1, max_length=50)
    start: date | None = None
    end: date | None = None
    group: Literal['jingpu', 'puhuo', 'australia', 'shein']
    assignee_id: int | None = Field(default=None, ge=1)
    reason: str = Field(default='', max_length=1000)
    goal: str = Field(default='', max_length=1000)
    priority: Literal['normal', 'high'] = 'normal'
    follow_date: date | None = None
    request_id: str = Field(min_length=16, max_length=80)
    save_only: bool = False
    supplier_context_id: int | None = Field(default=None, ge=1)


class Assign(Input):
    ids: list[str] = Field(min_length=1, max_length=50)
    versions: dict[str, int]
    assignee_id: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=1000)
    follow_date: date | None = None
    request_id: str = Field(min_length=16, max_length=80)


class Start(PreparationInput):
    version: int = Field(ge=1)
    request_id: str = Field(min_length=16, max_length=80)


class Follow(Input):
    version: int = Field(ge=1)
    request_id: str = Field(min_length=16, max_length=80)
    note: str = Field(default='', max_length=2000)
    status: Literal['assigned', 'negotiating', 'paused', 'closed'] = 'negotiating'
    follow_date: date | None = None
    needs_help: bool = False
    outcome: Literal['', 'quoted', 'no_discount', 'no_demand', 'alternative', 'cancelled'] = ''
    quoted_price: float | None = Field(default=None, gt=0, le=1e9, allow_inf_nan=False)
    min_quantity: float | None = Field(default=None, gt=0, le=1e12, allow_inf_nan=False)
    quote_terms: str = Field(default='', max_length=1000)
    valid_until: date | None = None


class AttentionNote(Input):
    version: int = Field(ge=1)
    request_id: str = Field(min_length=16, max_length=80)
    note: str = Field(min_length=1, max_length=2000)
    priority: Literal['normal', 'high'] = 'normal'
    follow_date: date | None = None


class RecordAction(Input):
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=1000)
    request_id: str = Field(min_length=16, max_length=80)


def progress_rows(c, skus, owner_id=None):
    marks = ','.join('?' for _ in skus)
    return c.execute(f"SELECT id,group_key,sku,currency,supplier_key,status,assignee_id,updated_at FROM tasks WHERE status!='closed' AND (assignee_id IS NOT NULL OR manager_id=?) AND sku IN ({marks}) ORDER BY updated_at DESC,id", [owner_id, *skus]).fetchall() if skus else []


@router.get('/progress')
def progress(skus: str = Query('[]', max_length=30000), preview_user_id: int | None = Query(None, ge=1),
             user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    target = principal(user, db, preview_user_id)
    require_participant(target, db)
    try:
        values = json.loads(skus)
    except ValueError:
        raise HTTPException(422, '商品列表格式错误') from None
    if not isinstance(values, list) or len(values)>100 or any(not isinstance(s, str) or not 0<len(s)<=255 for s in values):
        raise HTTPException(422, '每次最多查询100个有效SKU')
    with store.connect() as c:
        return progress_receipt(c, values, target, db)


@router.get('/context')
def context(preview_user_id: int | None = Query(None, ge=1), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    target = principal(user, db, preview_user_id)
    people = staff(db) if manager(target, db) or is_admin(user) else [target]
    return {'actor': person(target), 'manager': manager(target, db), 'can_start': participant(target, db), 'admin': is_admin(user),
            'preview': bool(preview_user_id), 'people': [person(u) for u in people],
            'administrators': [person(target)] if is_admin(target) else [],
            'actor_role': 'admin' if is_admin(target) else 'procurement' if supply_acl.sourcing(target, db) else 'reader',
            'scope_label': '管理员 · 查看采购工作与本人记录' if is_admin(target) else '采购共同选品 · 本人发起议价' if participant(target, db) else '采购量价参考',
            'environment': 'local' if os.getenv('PORTAL_DEV_PORT') else 'server',
            'storage': '独立持久数据库', 'statuses': STATUSES, 'outcomes': OUTCOMES}


def order_quantity_trend(batches, start, end):
    """One PO is one purchase; only dated, positive, non-void lines can compare."""
    orders, seen = {}, set()
    for batch in batches:
        key = (batch['order_sn'], batch['item_id'])
        quantity = service.decimal(batch.get('quantity'))
        try:
            when = datetime.fromisoformat(str(batch.get('order_time') or '').replace('Z', '+00:00'))
        except ValueError:
            continue
        if (key in seen or not batch['order_sn'] or str(batch.get('status') or '').strip() == '已作废'
                or quantity is None or quantity <= 0 or not start <= when.date() <= end):
            continue
        seen.add(key)
        order = orders.setdefault(batch['order_sn'], {'order_sn': batch['order_sn'], 'order_time': when.isoformat(), 'quantity': service.decimal(0)})
        order['quantity'] += quantity
        order['order_time'] = min(order['order_time'], when.isoformat())
    rows = sorted(orders.values(), key=lambda r: (r['order_time'], r['order_sn']))
    increasing = 1 if rows else 0
    for previous, latest in zip(reversed(rows[:-1]), reversed(rows[1:])):
        if latest['quantity'] <= previous['quantity']:
            break
        increasing += 1
    latest, previous = (rows[-1] if rows else None), (rows[-2] if len(rows) > 1 else None)
    delta = latest['quantity'] - previous['quantity'] if previous else None
    return {'order_count': len(rows), 'increasing_orders': increasing,
            'delta': float(delta) if delta is not None else None,
            'growth_percent': float(delta / previous['quantity'] * 100) if previous else None,
            'recent': [{**r, 'quantity': float(r['quantity'])} for r in rows[-3:]]}


def candidate_items(query, supplier_id=None, skus=None):
    data = service.report(query, paginate=False, **({'supplier_id': supplier_id} if supplier_id is not None else {}), **({'skus': skus} if skus is not None else {}))
    for group in data['groups']:
        for item in group['items']:
            ordered = sorted([b for b in item['batches'] if b['order_time']], key=lambda b: (b['order_time'], str(b['item_id'])))
            latest = ordered[-1] if ordered else None
            item['supplier_id'] = latest['supplier_id'] if latest else None
            
            comparable = [b for b in ordered if latest and (b['supplier_id'], b['is_tax'], b['tax_rate']) == (latest['supplier_id'], latest['is_tax'], latest['tax_rate']) and b['price'] and b['price'] > 0]
            item['price_points'] = comparable
            item['price_min'] = min((b['price'] for b in comparable), default=None)
            item['price_max'] = max((b['price'] for b in comparable), default=None)
            item['price_drop'] = any(b['price'] < a['price'] for a, b in zip(comparable, comparable[1:]))
            item['price_rise'] = bool(len(comparable) > 1 and comparable[-1]['price'] > comparable[0]['price'])
            trend = order_quantity_trend(item['batches'], date.fromisoformat(data['start']), date.fromisoformat(data['end']))
            item['order_trend'] = trend
            item['quantity_delta'] = trend['delta']
            item['continuous_order_up'] = trend['increasing_orders'] >= 3
            if trend['delta'] is not None:
                delta = trend['delta']
                change = f"增加{display_number(delta)}" if delta > 0 else f"减少{display_number(abs(delta))}" if delta < 0 else '持平'
                rate = f"（{display_number(trend['growth_percent'])}%）" if delta != 0 else ''
                previous, latest = trend['recent'][-2:]
                item['signal'] = f"最近两单{display_number(previous['quantity'])}→{display_number(latest['quantity'])}，{change}{rate}"
                if item['continuous_order_up']:
                    quantities = '→'.join(f"{display_number(r['quantity'])}" for r in trend['recent'])
                    item['signal'] += f"；最近{trend['increasing_orders']}单连续增长（末三单{quantities}）"
            else:
                item['signal'] = '当前窗口不足两张有效采购单，暂不比较单量增长'
            if item['price_drop']:
                if comparable[-1]['price'] < comparable[0]['price']:
                    item['signal'] += f"；成交价{display_number(comparable[0]['price'])}→{display_number(comparable[-1]['price'])}"
                else:
                    item['signal'] += f"；曾降至{display_number(item['price_min'])}，现价{display_number(comparable[-1]['price'])}"
            elif item['price_rise']:
                item['signal'] += '；可比采购价上涨'
            elif comparable:
                item['signal'] += '；近价与窗口首单相同'
    return data


@router.get('/plans')
def procurement_plans(skus: str = Query(max_length=12000), group: Literal['jingpu','puhuo','australia','shein']='jingpu',
                      window: Literal['30','90','history','all']='30', start: date | None=None, end: date | None=None,
                      details: bool=False, page: int=Query(1, ge=1), page_size: int=Query(20, ge=1, le=50),
                      preview_user_id: int | None=Query(None, ge=1),
                      user=Depends(get_current_active_user), db: Session=Depends(get_db)):
    from . import plans
    principal(user, db, preview_user_id)
    try:
        wanted = json.loads(skus)
    except (ValueError, TypeError):
        raise HTTPException(422, 'SKU参数须为列表') from None
    if not isinstance(wanted, list) or (details and len(wanted) != 1):
        raise HTTPException(422, '计划明细须指定单一SKU')
    if window == 'all' and (not details or len(wanted) != 1):
        raise HTTPException(422, '全部历史计划须按单一SKU查看明细')
    data = plans.report(wanted, group, window, start, end)
    for item in data['items'].values():
        records = item.pop('records')
        if details:
            item['records'] = records[(page-1)*page_size:page*page_size]
        else:
            item['preview_records'] = sorted(records, key=lambda r: r['status'] not in (2,3))[:3]
    if details:
        visible = [r for item in data['items'].values() for r in item['records']]
        pictures = product_images([r.get('plan_sku') for r in visible])
        for record in visible:
            record['image_url'] = pictures.get(record.get('plan_sku'))
    return {**data, 'page': page, 'page_size': page_size}


@router.get('/sales-trend')
def procurement_sales(sku: str = Query(min_length=1, max_length=255),
                      group: Literal['jingpu','puhuo','australia','shein']='jingpu',
                      days: int=Query(30, ge=15, le=90), preview_user_id: int | None=Query(None, ge=1),
                      user=Depends(get_current_active_user), db: Session=Depends(get_db)):
    from . import sales
    principal(user, db, preview_user_id)
    return JSONResponse(sales.report(sku, group, days), headers={'Cache-Control': 'no-store'})


@router.get('/quote-reference')
def supplier_quote_reference(products: str = Query(max_length=20000), preview_user_id: int | None = Query(None, ge=1),
                             user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    principal(user, db, preview_user_id)
    try:
        raw = json.loads(products)
        if not isinstance(raw, list) or not 1 <= len(raw) <= 50:
            raise ValueError('invalid product list')
        if any(not isinstance(v, dict) or type(v.get('supplier_id')) is not int or not str(v.get('sku') or '').strip() for v in raw):
            raise ValueError('invalid product identity')
        keys = [ProductKey.model_validate(v) for v in raw]
    except (ValueError, TypeError):
        raise HTTPException(422, '请指定1至50个有效商品及供应商') from None
    items = quote_reference.references(keys)
    if all(r['status'] == 'unavailable' for r in items):
        raise HTTPException(503, '供方档案暂未读取成功，请重试；议价记录不受影响')
    return {'items': items}


@router.get('/candidates')
def candidates(query: ReportQuery = Depends(), signal: Literal['', 'up', 'continuous_up', 'drop', 'rise', 'high_price']='',
               sort: Literal['quantity', 'amount', 'delta']='quantity', preview_user_id: int | None = Query(None, ge=1),
               supplier_id: int | None = Query(None, ge=1), supplier_currency: str = Query('', max_length=20), exact_sku: str = Query('', max_length=255),
               ranking: bool = False,
               user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    
    
    data = candidate_items(query, supplier_id)
    for g in data['groups']:
        g['items'] = [i for i in g['items'] if (not exact_sku or i['sku']==exact_sku) and (not supplier_currency or i['currency'] == supplier_currency) and (not signal or
                      (signal == 'up' and i['quantity_delta'] is not None and i['quantity_delta'] > 0) or
                      (signal == 'continuous_up' and i['continuous_order_up']) or
                      (signal == 'drop' and i['price_drop']) or
                      (signal == 'rise' and i['price_rise']) or
                      (signal == 'high_price' and i['high_price']))]
        if sort == 'amount':
            g['items'].sort(key=lambda i: (i['currency'], -(i['amount'] or 0), i['sku']))
        else:
            g['items'].sort(key=lambda i: (sort == 'delta' and i['quantity_delta'] is None,
                                          -(i['quantity'] if sort == 'quantity' else i['quantity_delta'] or 0), i['sku']))
        g['matched_count'] = len(g['items'])
        if ranking:
            
            
            fields = ('sku', 'product_name', 'currency', 'supplier_id', 'quantity', 'amount', 'quantity_delta', 'high_price')
            g['ranking'] = [{key: item.get(key) for key in fields} for item in g['items']]
        g['items'] = g['items'][(query.page-1)*query.page_size:query.page*query.page_size]
        g['records'] = []
        g['suppliers'] = []
    target = principal(user, db, preview_user_id)
    if participant(target, db):
        try:
            with store.connect() as c:
                skus = list({i['sku'] for g in data['groups'] for i in g['items']})
                active = progress_rows(c, skus, target.id)
                attention = attention_summary(c, target, db)
                people = names(db, [r['assignee_id'] for r in active])
            lookup = {}
            running = {}
            for r in active:
                lookup.setdefault((r['group_key'], r['sku'], r['currency'], r['supplier_key']), r)
                if r['assignee_id'] is not None:
                    running.setdefault(r['sku'], []).append(r)
            data.update(attention)
            for g in data['groups']:
                for i in g['items']:
                    tasks = running.get(i['sku'], [])
                    favorite = next((r for r in active if r['assignee_id'] is None and (r['group_key'],r['sku'],r['currency'],r['supplier_key']) == (g['key'],i['sku'],i['currency'],str(i['supplier_id']))), None)
                    saved = tasks[0] if tasks else favorite
                    i['attention_task'] = shared_state(favorite, target, db, people) if favorite else None
                    i['active_task'] = shared_state(saved, target, db, people) if saved else None
                    i['negotiators'] = [shared_state(t, target, db, people) for t in tasks]
        except HTTPException:
            
            data['attention_error'] = '议价进度暂未读取成功，暂不能发起或加入待办，请刷新重试；采购量价仍可查看'
            data['collaboration_ready'] = False
        else:
            data['collaboration_ready'] = True
    from .profiles import with_profiles
    return with_profiles(with_images(data))


@router.get('/suppliers')
def supplier_candidates(query: ReportQuery = Depends(), sort: Literal['quantity','amount','orders']='amount',
                        currency: str = Query('', max_length=20), preview_user_id: int | None = Query(None, ge=1),
                        user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    principal(user, db, preview_user_id)
    
    data = service.report(query.model_copy(update={'scope':'all', 'keyword':''}), paginate=False)
    needle = query.keyword.strip().casefold()
    for group in data['groups']:
        records = group['records']
        
        latest_names = {}
        for row in sorted(records, key=lambda r: (r['order_time'] or '', str(r['item_id']))):
            if row['supplier_id'] is not None:
                latest_names[row['supplier_id']] = row['supplier']
        normalized = [{**r, 'supplier': latest_names.get(r['supplier_id'], r['supplier'])} for r in records]
        rows = service.supplier_rollup(normalized)
        rows = [r for r in rows if (not currency or r['currency']==currency) and
                (not needle or needle in r['name'].casefold() or needle in str(r['supplier_id'] or '') or any(needle in s.casefold() for s in r['skus']))]
        def order(r):
            value = r['amount'] if sort=='amount' else r['quantity'] if sort=='quantity' else r['order_count']
            return (r['currency'] if sort=='amount' else '', value is None, -(value or 0), r['name'], str(r['supplier_id']))
        rows.sort(key=order)
        currencies = sorted({r['currency'] for r in service.supplier_rollup(normalized)})
        group.update(items=rows[(query.page-1)*query.page_size:query.page*query.page_size], matched_count=len(rows), currencies=currencies, records=[], suppliers=[])
    return data


def shared_state(row, user, db, people):
    """公共选品只暴露防重所需状态，不暴露他人的沟通/报价/AI记录。"""
    return dict(id=row['id'], status=row['status'], assignee_id=row['assignee_id'],
                assignee_name=people.get(row['assignee_id'], '原采购待交接') if row['assignee_id'] else '',
                group_key=row['group_key'], updated_at=row['updated_at'],
                can_view=row['assignee_id'] is None or row['assignee_id']==user.id or manager(user, db))


def progress_receipt(c, skus, user, db):
    checked = sorted(set(skus))
    rows = progress_rows(c, checked, user.id)
    people = names(db, [r['assignee_id'] for r in rows])
    items = [{**shared_state(r, user, db, people), 'sku': r['sku'], 'currency': r['currency'], 'supplier_key': r['supplier_key']} for r in rows]
    return {'items': items, 'checked_skus': checked, **attention_summary(c, user, db)}


def active_negotiation(c, sku):
    
    return c.execute("SELECT * FROM tasks WHERE sku=? AND assignee_id IS NOT NULL AND status!='closed' ORDER BY updated_at DESC,id LIMIT 1", [sku]).fetchone()


def conflict_with_colleague(row, user, db):
    if row and row['assignee_id'] != user.id:
        buyer = names(db, [row['assignee_id']]).get(row['assignee_id'], '原采购待交接')
        raise HTTPException(409, f"{row['sku']}已由{buyer}发起议价，请勿重复发起；可在选品页查看跟进人")


@router.post('/tasks', dependencies=[Depends(writable)])
def create(body: Create, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    require_participant(user, db)
    if body.assignee_id is not None:
        raise HTTPException(422, '不再指定或分配采购；点击发起议价后由当前登录者本人负责')
    keys = {(p.sku, p.currency, p.supplier_id) for p in body.products}
    if len(keys) != len(body.products):
        raise HTTPException(422, '商品不能重复选择')
    if not body.save_only and len({p.sku for p in body.products}) != len(body.products):
        raise HTTPException(422, '同一SKU只能发起一项议价')
    data = candidate_items(ReportQuery(start=body.start, end=body.end, group=body.group, scope='all'), body.supplier_context_id, sorted({k[0] for k in keys}))
    items = {(i['sku'], i['currency'], i['supplier_id']): i for g in data['groups'] for i in g['items']}
    if not keys <= items.keys():
        raise HTTPException(409, '商品或当前供应商已变化，请刷新量价后重新选择')
    pictures = product_images([k[0] for k in keys])
    quote_refs = {(r['sku'], r['currency'], r['supplier_id']): r for r in quote_reference.references(body.products)} if not body.save_only else {}
    result = []
    with store.connect(True) as c:
        for key in keys:
            create_key = f'{user.id}:{body.request_id}:{key}'
            existing = c.execute('SELECT id FROM tasks WHERE create_key=?', [create_key]).fetchone()
            if existing:
                if is_deleted(c, existing['id']):
                    raise HTTPException(409, '原记录已由负责人删除，请刷新后按当前商品重新发起')
                result.append(existing['id']); continue
            if not body.save_only:
                running = active_negotiation(c, key[0])
                conflict_with_colleague(running, user, db)
                if running:
                    result.append(running['id']); continue
            active = c.execute("SELECT * FROM tasks WHERE group_key=? AND sku=? AND currency=? AND supplier_key=? AND status='unassigned' AND manager_id=?", [body.group, key[0], key[1], str(key[2]), user.id]).fetchone()
            if active:
                if not body.save_only:
                    snapshot = json.loads(active['snapshot'])
                    product = next(p for p in body.products if (p.sku,p.currency,p.supplier_id)==key)
                    snapshot['negotiation_preparation'] = script_preparation(product, body, quote_refs[key], user, body.group, data['start'], data['end'])
                    c.execute("UPDATE tasks SET assignee_id=?,status='negotiating',snapshot=?,updated_at=?,version=version+1 WHERE id=?", [user.id, json.dumps(snapshot, ensure_ascii=False), store.now(), active['id']])
                    audit(c, active['id'], user, 'start', {'assignee_id': user.id, 'note': '本人从关注待办发起议价'}, create_key)
                result.append(active['id']); continue
            i = items[key]
            snapshot = {**i, 'supplier_context_id': body.supplier_context_id, 'image_url': pictures.get(key[0]), 'start': data['start'], 'end': data['end'], 'source_watermark': data['source_watermark'], 'group': body.group}
            if not body.save_only:
                product = next(p for p in body.products if (p.sku,p.currency,p.supplier_id)==key)
                snapshot['negotiation_preparation'] = script_preparation(product, body, quote_refs[key], user, body.group, data['start'], data['end'])
            identity = uuid4().hex
            try:
                c.execute('''INSERT INTO tasks(id,group_key,sku,currency,supplier_key,manager_id,assignee_id,status,priority,reason,goal,follow_date,snapshot,created_at,updated_at,create_key)
                             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                          (identity, body.group, *key[:2], str(key[2]), user.id, None if body.save_only else user.id,
                           'unassigned' if body.save_only else 'negotiating', body.priority, body.reason.strip() or i['signal'], body.goal.strip(),
                           str(body.follow_date) if body.follow_date else None, json.dumps(snapshot, ensure_ascii=False), store.now(), store.now(), create_key))
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, f"{key[0]}已有未结束的记录，请刷新后继续，勿重复发起") from exc
            audit(c, identity, user, 'select' if body.save_only else 'start', {'assignee_id': None if body.save_only else user.id, 'reason': body.reason.strip() or i['signal']}, create_key)
            result.append(identity)
        pending_count = sum(r['status'] == 'unassigned' for r in c.execute('SELECT status FROM tasks WHERE id IN (' + ','.join('?' for _ in result) + ')', result))
        receipt = progress_receipt(c, [k[0] for k in keys], user, db)
    return {'ids': result, 'saved': len(result), 'pending_count': pending_count, **receipt}


def filtered(c, user, db, group='', status='', assignee_id=None, keyword='', help_only=False, mine=False, deleted=False):
    clause, args = scope(user, db, personal_attention=status=='unassigned')
    clauses = [clause, f"id {'IN' if deleted else 'NOT IN'} ({DELETED_IDS})"]
    clauses.append('(assignee_id IS NOT NULL OR manager_id=?)'); args.append(user.id)
    if mine:
        clauses.append('assignee_id=?'); args.append(user.id)
    if not status:
        clauses.append("status!='unassigned'")
    if status != 'unassigned':
        clauses.append('assignee_id IS NOT NULL')
    for field, value in [('group_key', group), ('status', status), ('assignee_id', assignee_id)]:
        if value not in ('', None):
            clauses.append(f'{field}=?'); args.append(value)
    if keyword:
        clauses.append('(instr(sku,?)>0 OR instr(snapshot,?)>0 OR instr(reason,?)>0)'); args.extend([keyword]*3)
    if help_only:
        clauses.append('needs_help=1')
    return c.execute('SELECT * FROM tasks WHERE ' + ' AND '.join(clauses) + " ORDER BY CASE priority WHEN 'high' THEN 0 ELSE 1 END, updated_at DESC,id", args).fetchall()


@router.get('/tasks')
def tasks(group: str = Query('', max_length=20), status: str = Query('', max_length=20), assignee_id: int | None = Query(None, ge=1),
          keyword: str = Query('', max_length=100), help_only: bool = False, page: int = Query(1, ge=1), size: int = Query(30, ge=10, le=100),
          mine: bool = False, deleted: bool = False, preview_user_id: int | None = Query(None, ge=1), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    target = principal(user, db, preview_user_id)
    if deleted:
        require_team_manager(target, db)
    with store.connect() as c:
        rows = filtered(c, target, db, group, status, assignee_id, keyword, help_only, mine, deleted)
        all_rows = filtered(c, target, db, group=group, status='unassigned' if status=='unassigned' else '', mine=mine, deleted=deleted)
        references = task_people(all_rows)
        people = names(db, references)
        buyers = {u.id for u in staff(db)}
        administrators = {u.id for u in assigned_admins(db, references)}
        allowed = buyers | administrators
        counts = {s: sum(r['status'] == s for r in all_rows) for s in STATUSES}
        counts['help'] = sum(bool(r['needs_help']) and r['status'] != 'closed' for r in all_rows)
        counts['due'] = sum(bool(r['follow_date']) and r['follow_date'] <= str(date.today()) and r['status'] not in ('closed', 'paused') for r in all_rows)
        counts['attention_due'] = sum(bool(r['follow_date']) and r['follow_date'] <= str(date.today()) and r['status'] == 'unassigned' for r in all_rows)
        counts['handover'] = sum(bool(r['assignee_id']) and r['assignee_id'] not in allowed and r['status'] != 'closed' for r in all_rows)
        def workload_for(ids):
            return [{'id': uid, 'name': people.get(uid, '待交接'), 'open': sum(r['assignee_id'] == uid and r['status'] != 'closed' for r in all_rows)} for uid in sorted(ids)] if manager(target, db) else []
        workload = workload_for(buyers)
        admin_workload = workload_for(administrators)
        shown = [public(r, people) for r in rows[(page-1)*size:page*size]]
        deletions = deletion_infos(c, [t['id'] for t in shown]) if deleted else {}
        for task in shown:
            task['deleted'] = deleted
            if deleted:
                task['deletion'] = deletions.get(task['id'])
        if shown:
            running = {}
            progress = progress_rows(c, list({t['sku'] for t in shown}), target.id)
            progress_people = names(db, [r['assignee_id'] for r in progress])
            for r in progress:
                if r['assignee_id'] is not None:
                    running.setdefault(r['sku'], shared_state(r, target, db, progress_people))
            for task in shown:
                task['active_negotiation'] = running.get(task['sku'])
            placeholders = ','.join('?' for _ in shown)
            latest = c.execute(f'''SELECT e.task_id,e.payload FROM events e JOIN
                (SELECT task_id,MAX(id) AS last_id FROM events WHERE action IN ('follow','watch_note') AND task_id IN ({placeholders}) GROUP BY task_id) x
                ON e.id=x.last_id''', [t['id'] for t in shown]).fetchall()
            notes = {r['task_id']: json.loads(r['payload']) for r in latest}
            quoted = c.execute(f'''SELECT e.task_id,e.payload FROM events e JOIN
                (SELECT task_id,MAX(id) AS last_id FROM events WHERE action='follow'
                 AND json_extract(payload,'$.quoted_price') IS NOT NULL AND task_id IN ({placeholders}) GROUP BY task_id) x
                ON e.id=x.last_id''', [t['id'] for t in shown]).fetchall()
            prices = {r['task_id']: json.loads(r['payload']) for r in quoted}
            for task in shown:
                task['latest_note'] = notes.get(task['id'], {}).get('note', '')
                task['latest_quoted_price'] = prices.get(task['id'], {}).get('quoted_price')
        response = {'items': shown, 'total': len(rows), 'counts': counts, 'workload': workload,
                    'admin_workload': admin_workload, **attention_summary(c, target, db)}
    from .profiles import with_task_profiles
    return {**response, 'items': with_task_profiles(shown)}


@router.get('/tasks/export')
def export_tasks(group: str = '', status: str = '', keyword: str = '', assignee_id: int | None = Query(None, ge=1), help_only: bool = False,
                 mine: bool = False, deleted: bool = False, preview_user_id: int | None = Query(None, ge=1), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    target = principal(user, db, preview_user_id)
    if deleted:
        require_team_manager(target, db)
    book = Workbook(); sheet = book.active; sheet.title = '议价任务'
    sheet.append(['任务编号', '仓库', 'SKU', '商品', '供应商', '币种', '采购', '状态', '选品原因', '目标', '下次跟进', '结果', '保存时单价', '保存时采购量'])
    events = book.create_sheet('跟进与报价'); events.append(['任务编号', '操作者', '动作', '时间', '记录', '优惠类型', '议价前单价', '议价后单价', '运费优惠', '其他优惠', '数量范围', '适用说明', '起始数量（含）', '结束数量（含）'])
    with store.connect() as c:
        rows = filtered(c, target, db, group, status, assignee_id, keyword, help_only, mine, deleted)
        people = names(db, task_people(rows))
        for r in rows:
            t = public(r, people); s = t['snapshot']
            sheet.append([t['id'], t['group_key'], t['sku'], s['product_name'], s['latest_supplier'], t['currency'], t['assignee_name'], STATUSES[t['status']], t['reason'], t['goal'], t['follow_date'], OUTCOMES.get(t['outcome'], ''), s['latest_price'], s['quantity']])
            for e in c.execute("SELECT * FROM events WHERE task_id=? AND action!='result_image' ORDER BY id", [r['id']]):
                from .results import BENEFITS
                payload = json.loads(e['payload'])
                agreement = payload.get('result_kind') == 'supplier_agreement'
                kinds = payload.get('benefit_types', ['unit_price']) if agreement else []
                events.append([r['id'], e['actor_name'], e['action'], e['created_at'], e['payload'],
                               '、'.join(BENEFITS[k] for k in kinds if k in BENEFITS),
                               payload.get('before_price') if agreement else None,
                               payload.get('quoted_price') if agreement else None,
                               payload.get('freight_terms', '') if agreement else '',
                               payload.get('other_terms', '') if agreement else '',
                               payload.get('quantity_scope', '') if agreement else '',
                               payload.get('quote_terms', '') if agreement else '',
                               payload.get('quantity_min') if agreement else None,
                               payload.get('quantity_max') if agreement else None])
    for page in book:
        for row in page:
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = 's'
                elif isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                    cell.number_format = '#,##0' if cell.value == int(cell.value) else '#,##0.00'
    output = io.BytesIO(); book.save(output); book.close()
    filename = '已删除议价记录与操作历史.xlsx' if deleted else '议价任务与跟进记录.xlsx'
    return Response(output.getvalue(), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename), 'Cache-Control': 'no-store'})


@router.get('/tasks/{identity}')
def detail(identity: str, deleted: bool = False, preview_user_id: int | None = Query(None, ge=1), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    target = principal(user, db, preview_user_id)
    if deleted:
        require_team_manager(target, db)
    with store.connect() as c:
        row = task_row(c, identity, target, db, include_deleted=deleted)
        active = active_negotiation(c, row['sku'])
        people = names(db, task_people([row]) | ({active['assignee_id']} if active else set()))
        result = public(row, people)
        result['deleted'] = is_deleted(c, identity)
        if result['deleted']:
            result['deletion'] = deletion_info(c, identity)
        result['active_negotiation'] = shared_state(active, target, db, people) if active else None
        result['events'] = [{**dict(e), 'payload': json.loads(e['payload'])} for e in c.execute("SELECT * FROM events WHERE task_id=? AND action!='result_image' ORDER BY id DESC", [identity])]
        for event in result['events']:
            if event['action'] == 'assign':
                value = event['payload']
                value.setdefault('assignee_name', people.get(value.get('assignee_id'), '历史采购'))
                if value.get('previous_assignee_id'):
                    value.setdefault('previous_assignee_name', people.get(value['previous_assignee_id'], '历史采购'))
    from .profiles import with_task_profiles
    return with_task_profiles([result])[0]


@router.post('/tasks/{identity}/result', dependencies=[Depends(writable)])
def save_result(identity: str, request: Request,
                version: int = Form(ge=1), request_id: str = Form(min_length=16, max_length=80),
                before_price: float | None = Form(default=None), after_price: float | None = Form(default=None),
                price_scope: str = Form(default='', max_length=1000),
                benefit_types: str = Form(default='["unit_price"]', max_length=120),
                freight_terms: str = Form(default='', max_length=1000), other_terms: str = Form(default='', max_length=1000),
                quantity_scope: str = Form(default='', max_length=200),
                quantity_min: int | None = Form(default=None, ge=0, le=1e9),
                quantity_max: int | None = Form(default=None, ge=0, le=1e9),
                files: list[UploadFile] = File(...), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    from . import results
    return results.save(identity, before_price, after_price, price_scope, files, version, request_id, request, user, db,
                        benefit_types=benefit_types, freight_terms=freight_terms, other_terms=other_terms, quantity_scope=quantity_scope,
                        quantity_min=quantity_min, quantity_max=quantity_max)


@router.get('/tasks/{identity}/result-images/{image_id}')
def result_image(identity: str, image_id: str, deleted: bool = False,
                 preview_user_id: int | None = Query(None, ge=1), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    from . import results
    content, mime = results.image(identity, image_id, principal(user, db, preview_user_id), db, deleted)
    return Response(content, media_type=mime, headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.get('/tasks/{identity}/current')
def current_evidence(identity: str, preview_user_id: int | None = Query(None, ge=1), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    target = principal(user, db, preview_user_id)
    with store.connect() as c:
        task = dict(task_row(c, identity, target, db))
    data = candidate_items(ReportQuery(group=task['group_key'], keyword=task['sku'], scope='all'), json.loads(task['snapshot']).get('supplier_context_id'), [task['sku']])
    item = next((i for g in data['groups'] for i in g['items'] if i['sku'] == task['sku'] and i['currency'] == task['currency']), None)
    supplier_changed = bool(item and str(item['supplier_id']) != task['supplier_key'])
    return {'item': item, 'start': data['start'], 'end': data['end'], 'supplier_changed': supplier_changed,
            'note': '最新窗口已更换供方，不能直接将价格变化算作本次议价成果' if supplier_changed else '最新窗口与选品时依据分开，人工记录保持不变'}


@router.post('/assign', dependencies=[Depends(writable)])
def assign(body: Assign, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    raise HTTPException(403, '当前流程由采购本人发起议价，不再提供分配或改派；原有记录保留')


@router.post('/tasks/{identity}/start', dependencies=[Depends(writable)])
def start(identity: str, body: Start, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    require_participant(user, db)
    with store.connect() as c:
        initial = task_row(c, identity, user, db)
        if not str(initial['supplier_key']).isdigit() or int(initial['supplier_key']) <= 0:
            raise HTTPException(409, '原供应商身份不完整，请核对后重新选品')
        product = ProductKey(sku=initial['sku'], currency=initial['currency'], supplier_id=int(initial['supplier_key']))
    reference = quote_reference.references([product])[0]
    changed = False
    with store.connect(True) as c:
        t = task_row(c, identity, user, db)
        if t is None:
            raise HTTPException(404, '关注商品不存在，请刷新后重试')
        if is_deleted(c, identity):
            raise HTTPException(404, '议价记录已删除，不能从旧页面再次发起')
        key = f'{user.id}:{body.request_id}:{identity}:start'
        conflict_with_colleague(t if t['assignee_id'] is not None else None, user, db)
        if c.execute('SELECT 1 FROM events WHERE event_key=?', [key]).fetchone():
            return {'id': identity, 'saved': True, **progress_receipt(c, [t['sku']], user, db)}
        running = active_negotiation(c, t['sku'])
        conflict_with_colleague(running, user, db)
        if running:
            return {'id': running['id'], 'saved': True, **progress_receipt(c, [t['sku']], user, db)}
        if t['status'] != 'unassigned' or t['version'] != body.version:
            raise HTTPException(409, '关注记录已发生变化或已结束，请刷新后再发起')
        snapshot = json.loads(t['snapshot'])
        snapshot['negotiation_preparation'] = script_preparation(product, body, reference, user, t['group_key'], snapshot['start'], snapshot['end'])
        c.execute("UPDATE tasks SET assignee_id=?,status='negotiating',snapshot=?,updated_at=?,version=version+1 WHERE id=?", [user.id, json.dumps(snapshot, ensure_ascii=False), store.now(), identity])
        audit(c, identity, user, 'start', {'assignee_id': user.id, 'note': '本人从关注待办发起议价'}, key)
        changed = True
        receipt = progress_receipt(c, [t['sku']], user, db)
    return {'id': identity, 'saved': True, **receipt}


def change_record(identity, body, request, user, db, action):
    require_team_manager(user, db)
    if not body.reason.strip():
        raise HTTPException(422, '请填写操作原因')
    with store.connect(True) as c:
        task = c.execute('SELECT * FROM tasks WHERE id=?', [identity]).fetchone()
        if task is None:
            raise HTTPException(404, '议价记录不存在')
        key = f'{user.id}:{body.request_id}:{identity}:{action}'
        if c.execute('SELECT 1 FROM events WHERE event_key=?', [key]).fetchone():
            return {'saved': True}
        if task['version'] != body.version:
            raise HTTPException(409, '记录已更新，请刷新后再操作')
        removed = is_deleted(c, identity)
        if action == 'delete' and (removed or task['assignee_id'] is None):
            raise HTTPException(409, '记录已删除或尚属关注待办，请刷新；未发起商品请使用移出待办')
        if action == 'restore' and not removed:
            raise HTTPException(409, '该记录已恢复或未被删除，请刷新查看')
        
        
        c.execute("UPDATE tasks SET status='closed',updated_at=?,version=version+1 WHERE id=?", [store.now(), identity])
        audit(c, identity, user, action, {'reason': body.reason.strip(), 'previous_status': task['status'],
                                        'restored_as': 'closed' if action == 'restore' else None}, key)
    return {'saved': True}


@router.post('/tasks/{identity}/delete', dependencies=[Depends(writable)])
def delete_record(identity: str, body: RecordAction, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    return change_record(identity, body, request, user, db, 'delete')


@router.post('/tasks/{identity}/restore', dependencies=[Depends(writable)])
def restore_record(identity: str, body: RecordAction, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    return change_record(identity, body, request, user, db, 'restore')


@router.post('/tasks/{identity}/attention', dependencies=[Depends(writable)])
def attention_note(identity: str, body: AttentionNote, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    require_participant(user, db)
    if not body.note.strip():
        raise HTTPException(422, '请填写关注备注')
    with store.connect(True) as c:
        t = task_row(c, identity, user, db)
        key = f'{user.id}:{body.request_id}:{identity}'
        if c.execute('SELECT 1 FROM events WHERE event_key=?', [key]).fetchone():
            return {'saved': True}
        if t['version'] != body.version:
            raise HTTPException(409, '关注商品已更新或有人发起议价，请刷新后继续')
        if t['status'] != 'unassigned' or t['assignee_id'] is not None:
            raise HTTPException(409, '该商品已不在关注待办中，请到议价任务继续跟进')
        c.execute('UPDATE tasks SET priority=?,follow_date=?,updated_at=?,version=version+1 WHERE id=?',
                  [body.priority, str(body.follow_date) if body.follow_date else None, store.now(), identity])
        audit(c, identity, user, 'watch_note', body.model_dump(mode='json', exclude={'version','request_id'}), key)
    return {'saved': True}


@router.post('/tasks/{identity}/follow', dependencies=[Depends(writable)])
def follow(identity: str, body: Follow, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    if body.status == 'closed' and not body.outcome:
        raise HTTPException(422, '结束议价需要选择结果')
    if body.quoted_price is not None and not body.quote_terms.strip():
        raise HTTPException(422, '请说明报价对应的规格、税运等条件，未确认可如实注明')
    with store.connect(True) as c:
        t = task_row(c, identity, user, db)
        if not manager(user, db) and not supply_acl.sourcing(user, db):
            raise HTTPException(403, '当前账号已失去采购办理资格')
        key = f'{user.id}:{body.request_id}:{identity}'
        if c.execute('SELECT 1 FROM events WHERE event_key=?', [key]).fetchone():
            return {'saved': True}
        if t['version'] != body.version:
            raise HTTPException(409, '任务已更新或改派，请刷新后再保存')
        withdraw_selection = t['assignee_id'] is None and participant(user, db) and body.status == 'closed' and body.outcome == 'cancelled'
        if not body.note.strip() and not withdraw_selection:
            raise HTTPException(422, '请填写本次沟通或进展')
        if t['status'] == 'closed' or (t['assignee_id'] is None and not withdraw_selection):
            raise HTTPException(409, '任务已结束或尚未发起议价，不能追加办理记录')
        if body.status == 'closed' and body.outcome == 'quoted' and body.quoted_price is None:
            prior_quote = c.execute("""SELECT 1 FROM events WHERE task_id=? AND action='follow'
                AND json_type(payload,'$.quoted_price') IN ('integer','real')
                AND json_extract(payload,'$.quoted_price')>0 LIMIT 1""", [identity]).fetchone()
            if not prior_quote:
                raise HTTPException(422, '获得新报价需要先记录或填写明确报价金额')
        c.execute('UPDATE tasks SET status=?,follow_date=?,needs_help=?,outcome=?,updated_at=?,version=version+1 WHERE id=?',
                  [body.status, str(body.follow_date) if body.follow_date else None, int(body.needs_help), body.outcome if body.status == 'closed' else '', store.now(), identity])
        payload = body.model_dump(mode='json', exclude={'request_id', 'version'})
        if withdraw_selection and not body.note.strip():
            payload['note'] = '移出个人关注待办'
        audit(c, identity, user, 'follow', payload, key)
    return {'saved': True}


class AIRequest(Input):
    version: int = Field(ge=1)
    request_id: str = Field(min_length=16, max_length=80)


class ScriptPreview(PreparationInput):
    product: ProductKey
    group: Literal['jingpu', 'puhuo', 'australia', 'shein']
    start: date
    end: date
    request_id: str = Field(min_length=16, max_length=80)


@router.post('/scripts/preview', dependencies=[Depends(writable)])
def preview_script(body: ScriptPreview, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    require_participant(user, db)
    from . import negotiation_scripts as scripts
    result = scripts.generate(user, body, scripts.context(body.group, body.product, body.start, body.end, body))
    return result


@router.post('/scripts/preview/latest', dependencies=[Depends(writable)])
def latest_preview_script(body: ScriptPreview, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    require_participant(user, db)
    from . import negotiation_scripts as scripts
    return {'item': scripts.latest(user.id, scripts.context(body.group, body.product, body.start, body.end, body))}


@router.get('/tasks/{identity}/script')
def latest_task_script(identity: str, preview_user_id: int | None = Query(None, ge=1), user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    target = principal(user, db, preview_user_id)
    with store.connect() as c:
        t = task_row(c, identity, target, db)
        frozen = json.loads(t['snapshot']).get('negotiation_preparation', {}).get('smart_script')
    from . import negotiation_scripts as scripts
    return JSONResponse({'item': scripts.latest(target.id, task=identity) or frozen}, headers={'Cache-Control': 'private, no-store'})


@router.post('/tasks/{identity}/script', dependencies=[Depends(writable)])
def task_script(identity: str, body: AIRequest, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    require_participant(user, db)
    with store.connect() as c:
        t = task_row(c, identity, user, db)
        if t['version'] != body.version or t['status'] in ('unassigned', 'closed'):
            raise HTTPException(409, '议价已变化或已结束，请刷新后查看历史话术')
        snapshot = json.loads(t['snapshot'])
    from . import negotiation_scripts as scripts
    prep = PreparationInput(**{k: snapshot.get('negotiation_preparation', {}).get(k) for k in ('inquiry_quantity', 'target_price')})
    if not str(t['supplier_key']).isdigit() or int(t['supplier_key']) <= 0:
        raise HTTPException(409, '本轮供应商身份不完整，请核对选品依据后再生成')
    product = ProductKey(sku=t['sku'], currency=t['currency'], supplier_id=int(t['supplier_key']))
    result = scripts.generate(user, body, scripts.context(t['group_key'], product, snapshot['start'], snapshot['end'], prep), identity)
    with store.connect() as c:
        current = task_row(c, identity, user, db)
        if current['version'] != body.version:
            raise HTTPException(409, '生成期间议价状态发生变化，结果已保存，请刷新后查看')
    return result


@router.post('/tasks/{identity}/ai', dependencies=[Depends(writable)])
def generate_ai(identity: str, body: AIRequest, request: Request, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    from .collaboration_ai import generate
    result = generate(identity, body, user, db)
    return result
