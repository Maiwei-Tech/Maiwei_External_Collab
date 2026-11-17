"""只返回窄聚合；旧快照可直接读取，不在页面请求中建表或重建。"""
from collections import OrderedDict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from threading import RLock



_cache=OrderedDict()
_lock=RLock()
_MAX_ENTRIES=4


def _snapshot_key(c,meta):
    
    
    if not meta.get('generated_at'):return None
    path=c.execute('PRAGMA database_list').fetchone()[2]
    try:
        stat=Path(path).stat()
    except OSError:
        return None
    version=hashlib.sha256(json.dumps(meta,sort_keys=True,ensure_ascii=False).encode()).digest()
    return path,stat.st_ino,stat.st_size,stat.st_mtime_ns,version


def _cached(c,meta,kind,load):
    key=_snapshot_key(c,meta)
    if key is None:return load()
    key=key+(kind,)
    with _lock:
        if key not in _cache:
            value=load()  
            _cache[key]=value
            while len(_cache)>_MAX_ENTRIES:_cache.popitem(last=False)
        _cache.move_to_end(key)
        return deepcopy(_cache[key])


def _aggregate(c,clause,args):
    
    row=c.execute('''SELECT COUNT(*),COALESCE(SUM(s.confidence='高'),0),
        COALESCE(SUM(s.confidence='低'),0),
        COALESCE(SUM(json_extract(s.payload,'$.ordered_count')>0),0)
        FROM suppliers s'''+clause,args).fetchone()
    categories=dict(c.execute('SELECT s.main_category,COUNT(*) FROM suppliers s'+clause+
                              ' GROUP BY s.main_category',args))
    states=dict(c.execute('SELECT s.purchase_state,COUNT(*) FROM suppliers s'+clause+
                          ' GROUP BY s.purchase_state',args))
    tags=dict(c.execute("SELECT j.value,COUNT(*) FROM suppliers s,json_each(s.payload,'$.flags') j"+
                        clause+' GROUP BY j.value',args))
    return row[0],{'categories':categories,'purchase_states':states,'tags':tags,
                   'high_confidence':row[1],'needs_review':row[2],'purchased':row[3]}


def aggregate(c,meta,clause,args):
    
    if clause:return _aggregate(c,clause,args)
    return _cached(c,meta,'summary',lambda:_aggregate(c,clause,args))


def global_options(c,meta):
    def load():
        options={k:[r[0] for r in c.execute('SELECT DISTINCT '+k+' FROM suppliers ORDER BY '+k)]
                 for k in ('purchase_state','activity','focus','confidence')}
        options['category']=[r[0] for r in c.execute(
            'SELECT category FROM products UNION SELECT main_category FROM suppliers ORDER BY 1')]
        options['flag']=sorted(r[0] for r in c.execute(
            "SELECT DISTINCT j.value FROM suppliers s,json_each(s.payload,'$.flags') j"))
        options['erp_state']=sorted(r[0] for r in c.execute('''SELECT DISTINCT CASE
            WHEN json_type(payload,'$.erp_state') IS NULL THEN '状态未提供'
            ELSE json_extract(payload,'$.erp_state') END FROM suppliers'''))
        return options
    return _cached(c,meta,'options',load)
