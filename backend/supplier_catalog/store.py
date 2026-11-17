"""派生数据库路径与原子重建状态；读者始终使用完整成功版本。"""
from contextlib import contextmanager
import errno
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sqlite3
from uuid import uuid4
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from config import config
from fba_inbound.datadir import data_root, disk_ready
from .build import build_data,save_snapshot,dumps
from .rules import VERSION
from purchase_supplier_refresh.locking import Busy, FileLock

logger=logging.getLogger(__name__)


def db_path():
    value=os.environ.get('SUPPLIER_CATALOG_PATH') or (config.get('supplier_catalog') or {}).get('path')
    return Path(value).expanduser().resolve() if value else (data_root('data/supplier_catalog')/'catalog.sqlite').resolve()


@contextmanager
def read_db(path=None):
    if not disk_ready():
        raise HTTPException(503,'文件数据盘未就绪，请联系管理员')
    path=Path(path or db_path())
    if not path.exists():
        raise HTTPException(503,'供应商分类数据尚未准备完成，请在“数据与更新”核对状态，或联系管理员检查独立数据准备；已有有效快照不会被失败更新清空')
    c=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True);c.row_factory=sqlite3.Row
    try:
        c.execute('BEGIN')
        yield c
    finally:c.close()


def state_path():return db_path().with_suffix('.state.json')


def _kernel_owned():
    """Probe an existing lock without creating/unlinking files or starting work."""
    path=db_path().with_suffix('.kernel-lock')
    if not path.exists():return False
    try:handle=path.open('r+b')
    except OSError:return None
    with handle:
        try:
            handle.seek(0)
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            return True if exc.errno in (errno.EACCES,errno.EAGAIN,errno.EDEADLK) else None
        return False


def status():
    if not disk_ready():
        raise HTTPException(503,'文件数据盘未就绪，请联系管理员')
    try:result=json.loads(state_path().read_text(encoding='utf-8'))
    except (OSError,ValueError):return {'status':'idle','message':'尚无构建任务'}
    if result.get('status')!='running':return result
    if db_path().with_suffix('.lock').exists():
        return {**result,'status':'unknown','message':'检测到旧版本构建锁，是否仍在运行需管理员核实；未自动清理，现有快照可继续查看'}
    owner=_kernel_owned()
    if owner is True:return result
    if owner is None:return {**result,'status':'unknown','message':'构建锁状态无法核实，请管理员检查目录权限或运行进程；已有快照保留'}
    
    try:
        latest=json.loads(state_path().read_text(encoding='utf-8'))
        if latest.get('status')!='running':return latest
    except (OSError,ValueError):pass
    return {**result,'status':'error','interrupted':True,'message':'上次构建记录仍在，但未发现持有构建锁的进程；已有快照保留，管理员可重新发起或核实日志'}


def state(value):
    if not disk_ready():
        raise HTTPException(503,'文件数据盘未就绪，请联系管理员')
    p=state_path();p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_name(p.name+'.'+uuid4().hex+'.tmp')
    try:
        tmp.write_text(dumps(value),encoding='utf-8');os.replace(tmp,p)
    finally:
        tmp.unlink(missing_ok=True)


def acquire():
    if not disk_ready():
        raise HTTPException(503,'文件数据盘未就绪，供应商快照未开始构建，请联系管理员')
    if db_path().with_suffix('.lock').exists():
        raise HTTPException(409,'检测到旧版本构建锁，请先核实旧构建进程；未并发启动新任务')
    path=db_path().with_suffix('.kernel-lock')
    try:
        lock=FileLock(path)
    except Busy:
        raise HTTPException(409,'供应商快照正在构建，请稍后查看') from None
    except OSError:
        logger.exception('supplier catalog storage unavailable')
        raise HTTPException(503,'供应商分类库目录不可写，快照未开始构建；请管理员检查持久数据盘或SUPPLIER_CATALOG_PATH配置') from None
    try:
        state({'status':'running','message':'开始读取领星供应商主档','started_at':datetime.now(ZoneInfo('Asia/Shanghai'))})
    except (OSError,HTTPException):
        release_lock(lock)
        logger.exception('supplier catalog state unavailable')
        raise HTTPException(503,'供应商分类库状态无法保存，快照未开始构建；请管理员检查数据盘可写权限和剩余空间') from None
    return lock


def release_lock(lock):
    try:lock.close()
    except OSError:logger.exception('supplier catalog lock cleanup failed; administrator check required')


def rebuild(master_rows=None,lock=None,master_fetched_at=None,require_data=False):
    from . import source
    lock=lock or acquire()
    started=None
    def progress(msg):state({'status':'running','message':msg,'started_at':started})
    try:
        started=status().get('started_at')
        masters=master_rows if master_rows is not None else source.master(progress)
        master_fetched_at=master_fetched_at or datetime.now(ZoneInfo('Asia/Shanghai'))
        progress('读取全部已同步采购、产品档案及分类映射')
        rows,products,mappings,watermark=source.business()
        if require_data and (not masters or not rows or not products or not watermark):
            raise ValueError('关键来源为空或采购尚无成功水位，未替换供应商快照')
        progress('读取两张异常镜像并生成供应商分类')
        exceptions,source_states=source.exceptions()
        warehouse_records,warehouse_state=source.warehouse_quality()
        today=datetime.now(ZoneInfo('Asia/Shanghai')).date()
        data=build_data(masters,rows,products,mappings,exceptions,today=today)
        meta={'rule_version':VERSION,'generated_at':datetime.now(ZoneInfo('Asia/Shanghai')),
            'master_count':len(masters),'purchase_records':len(data[3]),'products':len(data[1]),
            'master_fetched_at':master_fetched_at,
            'supplier_count':len(data[0]),'source_watermark':watermark,'exception_sources':source_states,
            'warehouse_quality_source':warehouse_state,
            'purchase_start':min((r['create_time'] for r in rows if r.get('create_time')),default=None),
            'purchase_end':max((r['create_time'] for r in rows if r.get('create_time')),default=None),
            'scope':'全部已同步仓库与可用历史；供应商主档及当前报价补充；已作废、已删除采购行排除',
            'notes':['供应品类优先精确产品档案，空泛类目用商品名和中外文类目映射补齐；冲突标待核对。',
             '主类和集中度优先使用采购过的SKU；无采购则使用报价SKU；不按公司名称判断工厂或质量。',
             'ABC按各币种金额完整的已下单采购行分别划分：前80%贡献A、接下来15%B、余下C；不是信用评级。',
             '异币种不合并金额。未下单金额不参与ABC，零价、缺金额、负金额保留待核标记。',
             '异常以PO＋精确SKU关联，保留来源与原行号，不计算不良率；来源可能重复登记同一事件。',
             'quantity_receive为待到货量，quantity_entry为到货入库量；采购行状态字段不等于完整事件历史，不能计算准交率。',
             '报价是产品档案当前值，阶梯价与MOQ、币种及税费共同核对，不认定为已实现降本。',
             '历史沉寂只反映本地可用历史内最近下单时间；无采购关联不代表停用或没有供应能力。',
             '此快照仅保留分类所需主档字段，不采集主档银行账号、联系人电话或邮箱字段；不改写领星主档。']}
        save_snapshot(db_path(),data,meta,warehouse_records)
        state({'status':'ready','message':'供应商数据库快照已完成','started_at':started,'finished_at':meta['generated_at'],'supplier_count':len(data[0])})
        return meta
    except Exception:
        logger.exception('supplier catalog rebuild failed')
        try:state({'status':'error','message':'构建失败，已保留上次成功快照；请检查源接口或构建日志','started_at':started})
        except (OSError,HTTPException):logger.exception('supplier catalog failure state unavailable')
        raise
    finally:
        release_lock(lock)
