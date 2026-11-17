"""Explicit, bounded CNY OrderProfit reads and shared synchronization receipts."""
import calendar
import time
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text

from monthly_targets.models import TargetEvent
from monthly_targets.performance import LOCK_KEY, evidence_scopes, money, number, profit_total

PAGE_SIZE = 5000
MAX_PAGES = 10
LEASE_SECONDS = 600


def profit_period_end(month):
    last = date(int(month[:4]), int(month[5:]), calendar.monthrange(int(month[:4]), int(month[5:]))[1])
    return min(last, date.today()).isoformat()


def guard(db):
    
    if db.get_bind().dialect.name == 'postgresql':
        if not db.execute(text('SELECT pg_try_advisory_xact_lock(:key)'), {'key':LOCK_KEY}).scalar():
            raise HTTPException(409,'绩效数据正在更新，请稍后重试')
    elif db.get_bind().dialect.name != 'sqlite':
        raise HTTPException(503,'当前数据库尚不支持绩效同步锁')


def log_event(db, actor, month, action, payload):
    entry = TargetEvent(month=month,actor_id=actor.id,action=action,payload=payload,created_at=datetime.now())
    db.add(entry)
    return entry


def read_order_profit(sids, month, request=None, sleep=time.sleep, clock=time.monotonic, *, end_date=None):
    """Official MSKU identity is SID+MSKU; no estimated or BI fallback."""
    if request is None:
        from purchase_warehouse.lingxing_openapi import _request
        request = _request
    wanted = {str(int(sid)) for sid in sids}
    if not wanted or len(wanted)>50:
        raise ValueError('每次同步须为1至50家店铺')
    end = end_date or profit_period_end(month)
    totals = {sid:Decimal(0) for sid in wanted}
    counts = {sid:0 for sid in wanted}
    seen, expected, count, last_call = set(), None, 0, None
    for page in range(MAX_PAGES):
        if last_call is not None:
            sleep(max(0,1.05-(clock()-last_call)))
        try:
            payload = request('/basicOpen/finance/mreport/OrderProfit',dict(offset=page*PAGE_SIZE,
                length=PAGE_SIZE,sids=sorted(map(int,wanted)),startDate=month+'-01',endDate=end,
                currencyCode='CNY'),timeout=20)
        finally:
            last_call = clock()
        if not isinstance(payload,dict) or payload.get('code') not in (0,'0') or not isinstance(payload.get('data'),list):
            raise ValueError('领星订单利润读取失败')
        raw_total = payload.get('total')
        try:
            total = int(raw_total)
        except (TypeError,ValueError,OverflowError) as exc:
            raise ValueError('领星分页计数无效') from exc
        if isinstance(raw_total,bool) or str(raw_total).strip() != str(total):
            raise ValueError('领星分页计数无效')
        if total<0 or total>MAX_PAGES*PAGE_SIZE or (expected is not None and expected!=total):
            raise ValueError('领星分页变化或超出读取上限')
        expected=total
        items=payload['data']
        if len(items)>PAGE_SIZE:
            raise ValueError('领星返回超长分页')
        for row in items:
            if not isinstance(row,dict) or row.get('currency_code')!='CNY':
                raise ValueError('领星利润币种或格式无效')
            prices=row.get('price_list')
            if not isinstance(prices,list) or not prices or any(not isinstance(p,dict) for p in prices):
                raise ValueError('领星未返回店铺及MSKU身份')
            identities={(str(p.get('sid')),str(p.get('seller_sku') or '')) for p in prices}
            if len(identities)!=1:
                raise ValueError('领星利润行合并了多店铺或MSKU，不能分配')
            sid,sku=next(iter(identities))
            if sid not in wanted or not sku or (sid,sku) in seen:
                raise ValueError('领星返回越界或重复利润行')
            seen.add((sid,sku))
            totals[sid]+=number(row.get('gross_profit'))
            counts[sid]+=1
        count+=len(items)
        if count==expected:
            return {sid:dict(profit=float(money(totals[sid])) if counts[sid] else None,
                rows=counts[sid],state='available' if counts[sid] else 'no_rows') for sid in wanted}
        if len(items)<PAGE_SIZE or count>expected:
            raise ValueError('领星利润分页不完整')
    raise ValueError('领星利润超出读取上限')


def synchronize(db, actor, month, inspect, user_id=None, leader=None, *, scope_reader=None):
    read_scopes = scope_reader or (lambda: evidence_scopes(db,actor,month,inspect,user_id,leader,include_metrics=False))
    people=read_scopes()
    if not people:
        raise HTTPException(403,'没有完整授权的运营店铺范围')
    sids=sorted({str(s['sid']) for p in people for s in p['shops']})
    if len(sids)>50:
        raise HTTPException(422,'当前范围超过50家店铺，请按负责人分批刷新')
    scopes={p['user_id']:p['scope_hash'] for p in people}
    db.rollback()
    guard(db)
    latest=db.query(TargetEvent).filter_by(action='performance_sync').order_by(TargetEvent.id.desc()).first()
    now=datetime.now()
    if latest and (now-latest.created_at).total_seconds()<LEASE_SECONDS:
        done=db.query(TargetEvent.id).filter(TargetEvent.action.in_(['performance_done','performance_error']),
            TargetEvent.id>latest.id,
            TargetEvent.payload['request_id'].as_string()==latest.payload['request_id']).first()
        if not done:
            db.rollback()
            raise HTTPException(409,'已有领星利润刷新正在进行，请稍后查看')
    recent=db.query(TargetEvent).filter_by(month=month,action='performance_done').order_by(TargetEvent.id.desc()).first()
    if recent and (now-recent.created_at).total_seconds()<30 and recent.payload.get('scopes')=={str(k):v for k,v in scopes.items()}:
        db.rollback()
        return dict(ok=True,cached=True,queried_at=recent.payload['queried_at'],rows=recent.payload['rows'])
    if latest and (now-latest.created_at).total_seconds()<30:
        db.rollback()
        raise HTTPException(429,'领星利润刷新间隔为30秒，请稍后重试')
    request_id=str(uuid4())
    end_date=profit_period_end(month)
    log_event(db,actor,month,'performance_sync',dict(request_id=request_id,scopes={str(k):v for k,v in scopes.items()},shops=len(sids)))
    db.commit()  
    try:
        upstream=read_order_profit(sids,month,end_date=end_date)
        checked=read_scopes()
        if {p['user_id']:p['scope_hash'] for p in checked}!=scopes:
            raise ValueError('刷新期间人员或店铺归属有变化，请重新核对')
        db.rollback()
        queried=datetime.now().isoformat(timespec='seconds')
        output=[]
        for person in people:
            items=[dict(sid=str(s['sid']),name=s['name'],**upstream[str(s['sid'])]) for s in person['shops']]
            output.append(dict(user_id=person['user_id'],scope_hash=person['scope_hash'],
                **profit_total(person['shops'],items),currency='CNY',queried_at=queried,shops=items,
                source='lingxing.OrderProfit.gross_profit',start=month+'-01',
                end=end_date))
        guard(db)
        log_event(db,actor,month,'performance_done',dict(request_id=request_id,queried_at=queried,
            scopes={str(k):v for k,v in scopes.items()},rows=output,
            complete_scopes={str(r['user_id']):r['scope_hash'] for r in output if r['state']=='available'}))
        db.commit()
        return dict(ok=True,cached=False,queried_at=queried,rows=output)
    except Exception as exc:
        db.rollback()
        guard(db)
        log_event(db,actor,month,'performance_error',dict(request_id=request_id,
            scopes={str(k):v for k,v in scopes.items()},reason='领星读取失败或数据不完整，上次成功结果已保留'))
        db.commit()
        raise HTTPException(503,'领星读取失败或数据不完整，上次成功结果已保留，请稍后重试') from exc
