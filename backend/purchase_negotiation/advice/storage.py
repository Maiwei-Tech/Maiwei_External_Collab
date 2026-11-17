"""Private durable reports, cache and append-only feedback; no Portal schema DDL.

All workers must share this directory. Kernel file locks survive process death;
every result write is additionally fenced by the persisted lease token.
"""
from contextlib import contextmanager
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
import gzip
import json
import os
from pathlib import Path
import re
import time
from uuid import uuid4
from fastapi import HTTPException
from fba_inbound.datadir import data_root, disk_ready

from .facts import canonical,digest
from .schemas import SettingsInput

LEASE_SECONDS=180


def root():
    if not disk_ready():
        raise HTTPException(503,'文件数据盘未就绪，议价方案暂不可用，请联系管理员')
    value=os.getenv('PURCHASE_NEGOTIATION_ADVICE_DIR')
    return Path(value).expanduser().resolve() if value else data_root('data/purchase_advice').resolve()


def now():return datetime.now(timezone.utc).isoformat()


def read(path, default=None):
    if not path.exists():return default
    if path.stat().st_size>150*1024*1024:raise HTTPException(503,'方案文件超限，请联系管理员核查')
    try:
        if path.suffix=='.gz':
            with gzip.open(path,'rb') as f:
                data=f.read(150*1024*1024+1)
            if len(data)>150*1024*1024:raise HTTPException(503,'方案内容超限，请联系管理员核查')
            return json.loads(data.decode('utf-8'))
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):raise HTTPException(503,'方案文件暂不可读，请保留文件并联系管理员') from None


def atomic(path, value):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    temp=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
    data=canonical(value).encode()
    if path.suffix=='.gz':data=gzip.compress(data,mtime=0)
    fd=os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    try:
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def mutex(name):
    path=root()/'.locks'/f'{digest(name)}.lock';path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with path.open('a+b') as handle:
        if handle.tell()==0:handle.write(b'0');handle.flush()
        deadline=time.monotonic()+10
        while True:
            try:
                handle.seek(0)
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic()>deadline:raise HTTPException(409,'方案正由其他请求更新，请稍后重试') from None
                time.sleep(.03)
        try:yield
        finally:
            handle.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_UN)


def run_dir(identity):
    if not re.fullmatch('[a-f0-9]{32}',identity):raise HTTPException(404,'方案批次不存在')
    return root()/'runs'/identity


def manifest(identity):
    value=read(run_dir(identity)/'manifest.json')
    if value is None:raise HTTPException(404,'方案批次不存在')
    return value


def settings():return SettingsInput.model_validate(read(root()/'settings.json',{})).model_dump()


def save_settings(value):
    with mutex('settings'):atomic(root()/'settings.json',value)


def list_runs():
    path=root()/'runs'
    if not path.exists():return []
    return sorted((manifest(p.name) for p in path.iterdir() if p.is_dir() and re.fullmatch('[a-f0-9]{32}',p.name)),key=lambda r:r['created_at'],reverse=True)


def create(request,actor,model,slot=None):
    
    with mutex('create'):
        records=list_runs()
        for r in records:
            if (slot and r.get('slot')==slot) or (not slot and r['request']==request and r['model']==model and r['status'] in ('queued','running')):return r,False
        if sum(r['status']=='queued' or r['status']=='running' and r.get('lease_until',0)>time.time() for r in records)>=6:
            raise HTTPException(409,'当前已有多批方案正在生成，请完成后再创建')
        identity=uuid4().hex
        value={'id':identity,'request':request,'actor':actor,'model':model,'created_at':now(),'status':'queued','phase':'queued','message':'等待读取采购事实','lease':None,'lease_until':0,'count':0,'ai_done':0,'ai_cached':0,'ai_failed':0,'ai_progress':{},'slot':slot,'format':1}
        if slot and slot.startswith('auto:'):
            value['auto_publication']='pending'
        atomic(run_dir(identity)/'manifest.json',value)
        return value,True


def claim(identity):
    with mutex(identity):
        r=manifest(identity)
        if r['status']=='ready':return None
        if r['status']=='running' and r.get('lease_until',0)>time.time():return None
        token=uuid4().hex;r.update(status='running',lease=token,lease_until=time.time()+LEASE_SECONDS,updated_at=now())
        atomic(run_dir(identity)/'manifest.json',r)
        return token,r


class LostLease(RuntimeError):pass


def checkpoint(identity,token,**updates):
    with mutex(identity):
        r=manifest(identity)
        if r.get('lease')!=token or r.get('lease_until',0)<time.time():raise LostLease('旧任务已失去写入权')
        r.update(updates,lease_until=time.time()+LEASE_SECONDS,updated_at=now())
        atomic(run_dir(identity)/'manifest.json',r)
        return r


def save_bundle(identity,token,bundle):
    with mutex(identity):
        r=manifest(identity)
        if r.get('lease')!=token or r.get('lease_until',0)<time.time():raise LostLease()
        atomic(run_dir(identity)/'bundle.json.gz',bundle)


def bundle(identity):
    manifest(identity)
    return read(run_dir(identity)/'bundle.json.gz')


def cache_key(item,model,feedback):
    return digest({'facts':item['fingerprint'],'model':model,'feedback':feedback})


def cached(key):return read(root()/'cache'/f'{key}.json')


def commit_ai(identity,token,item_id,key,result):
    with mutex(identity):
        r=manifest(identity)
        if r.get('lease')!=token or r.get('lease_until',0)<time.time():raise LostLease()
        atomic(root()/'cache'/f'{key}.json',result)
        r['ai_progress'].setdefault(item_id,{}).update(status='ready',key=key)
        r.update(lease_until=time.time()+LEASE_SECONDS,updated_at=now())
        atomic(run_dir(identity)/'manifest.json',r)


def reserve_attempt(identity,token,item_id,cap):
    
    day=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    with mutex('budget'),mutex(identity):
        r=manifest(identity)
        if r.get('lease')!=token or r.get('lease_until',0)<time.time():raise LostLease()
        p=r['ai_progress'].setdefault(item_id,{'attempts':0})
        if p.get('attempts',0)>=2:return False,'已达到该商品本批次调用上限'
        budget=read(root()/'budgets'/f'{day}.json',{'calls':0})
        if budget['calls']>=min(cap,settings()['daily_call_cap']):return False,'已达到当日模型调用预算'
        budget['calls']+=1;atomic(root()/'budgets'/f'{day}.json',budget)
        p.update(attempts=p.get('attempts',0)+1,status='calling')
        r.update(lease_until=time.time()+LEASE_SECONDS)
        atomic(run_dir(identity)/'manifest.json',r)
        return True,''


def feedback(item_id):
    if not re.fullmatch('[a-f0-9]{24}',item_id):raise HTTPException(404,'商品方案不存在')
    path=root()/'feedback'/item_id
    if not path.exists():return []
    return sorted([read(p) for p in path.glob('*.json')],key=lambda v:v['at'],reverse=True)


def add_feedback(identity,item,value,actor):
    event={'id':uuid4().hex,'run_id':identity,'item_id':item['id'],'supplier_id':item.get('supplier_id'),'sku':item.get('sku'),'supplier':item.get('supplier'),'currency':item['currency'],'at':now(),'actor':actor,**value}
    with mutex('feedback:'+item['id']):atomic(root()/'feedback'/item['id']/f'{event["id"]}.json',event)
    return event
