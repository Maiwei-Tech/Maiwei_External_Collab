"""Read-only native purchase plans, one complete in-process snapshot per China day."""
import copy
import logging
import json
import os
import uuid
from datetime import datetime, date, timedelta
from threading import Lock
from zoneinfo import ZoneInfo
from procurement_clearance import records, execution, service

PATH = "/erp/sc/routing/data/local_inventory/getPurchasePlans"
START = "2000-01-01"
LIMIT = 300000
CACHE_SCHEMA = 3  
_lock = Lock()
_cache = None
_disk_cache = None
_read_lock = Lock()
log = logging.getLogger(__name__)


def fetch_window(start, end):
    """Reject incomplete/unstable pages; never publish a partially scanned index."""
    latest, seen = {}, set()
    from procurement_clearance.owner_routing import merge_history
    offset, expected = 0, None
    while True:
        payload = execution.api_read(PATH, {"search_field_time": "creator_time", "start_date": start,
            "end_date": end, "offset": offset, "length": 500})
        total, rows = payload.get("total"), payload.get("data")
        if isinstance(total, bool) or not str(total).isdigit() or not isinstance(rows, list):
            raise service.ConversionError("领星采购计划分页信息无效")
        total = int(total)
        if expected is None: expected = total
        if total != expected or total > LIMIT or len(rows) != min(500, max(0, total-offset)):
            raise service.ConversionError("领星采购计划数量变化或分页不完整，请稍后重试或上传补充表")
        for raw in rows:
            sn = str(raw.get("plan_sn") or "").strip()
            if not sn or sn in seen: raise service.ConversionError("领星采购计划编号缺失或重复")
            seen.add(sn)
            sku, warehouse = str(raw.get("sku") or "").strip().casefold(), str(raw.get("warehouse_name") or "").strip()
            if not warehouse or str(raw.get("status")) not in {"2", "-2"}: continue
            if not sku: raise service.ConversionError("领星有效采购计划缺少SKU")
            try: at = datetime.fromisoformat(str(raw.get("create_time") or "").strip())
            except ValueError: raise service.ConversionError("领星有效采购计划创建时间无效") from None
            if at.tzinfo or at.date().isoformat() > end: raise service.ConversionError("领星采购计划创建时间超出查询范围")
            identity = (sku, warehouse)
            candidate = {key: raw.get(key) for key in ("plan_sn", "creator_real_name", "creator_uid", "create_time", "status", "remark", "plan_remark", "warehouse_name")}
            old = latest.get(identity)
            history = merge_history(old or {}, {"owner_history": [candidate]})
            if old is None or (at, sn) > (datetime.fromisoformat(old["create_time"]), old["plan_sn"]):
                latest[identity] = candidate
            latest[identity]["owner_history"] = history
        offset += len(rows)
        if offset >= total: break
        if offset % 10000 == 0: log.info("event=clearance.native_plans.progress read=%s total=%s", offset, total)
    return latest, {"status": "succeeded", "source": "领星采购计划接口", "queriedAt": records.now().isoformat(),
                    "startDate": start, "endDate": end, "sourceRows": expected}


def fetch(end):
    
    yesterday = (date.fromisoformat(end)-timedelta(days=1)).isoformat()
    history, history_meta = fetch_window(START, yesterday)
    for attempt in range(3):
        try:
            current, meta = fetch_window(end, end)
            break
        except service.ConversionError:
            if attempt == 2: raise
    for identity, candidate in current.items():
        old = history.get(identity)
        from procurement_clearance.owner_routing import merge_history
        evidence = merge_history(old or {}, candidate)
        if old is None or (candidate["create_time"], candidate["plan_sn"]) > (old["create_time"], old["plan_sn"]):
            history[identity] = candidate
        history[identity]["owner_history"] = evidence
    return history, {**meta, "startDate": START, "sourceRows": history_meta["sourceRows"]+meta["sourceRows"], "historyComplete": True}


def cache_marker():
    from procurement_clearance import storage
    path = storage.root() / 'native-purchase-plans' / 'latest.json'
    try:
        stat = path.stat()
        return (str(path), stat.st_mtime_ns, stat.st_size)
    except FileNotFoundError:
        return ('memory', _cache[2].get('queriedAt') if _cache else None)


def cached(skus=None):
    """Copy only requested SKUs; keep one validated file generation per process."""
    global _disk_cache
    with _read_lock:
        marker = cache_marker()
        if marker[0] == 'memory':
            if not _cache:
                raise service.ConversionError('暂无已保存的采购计划快照')
            plans, meta = _cache[1], _cache[2]
        else:
            if _disk_cache is None or _disk_cache[0] != marker:
                plans, meta = _read_saved()
                _disk_cache = (marker, plans, meta)
            plans, meta = _disk_cache[1:]
        selected = plans if skus is None else {k: v for k, v in plans.items() if k[0] in skus}
        return copy.deepcopy(selected), {**meta, 'cached': True}


def _read_saved():
    """Read the last complete snapshot without waiting for a new ERP scan."""
    from procurement_clearance import storage
    path = storage.root() / "native-purchase-plans" / "latest.json"
    if not path.is_file() or path.stat().st_size > 128 * 1024 * 1024:
        raise service.ConversionError("暂无已保存的采购计划快照")
    saved = json.loads(path.read_text(encoding="utf-8"))
    if saved.get("schema") not in {2, CACHE_SCHEMA} or saved["meta"]["status"] != "succeeded":
        raise service.ConversionError("采购计划快照不完整")
    plans = {(p["sku"], p["warehouse_name"]): {k:v for k,v in p.items() if k != "sku"} for p in saved["plans"]}
    if len(plans) != len(saved["plans"]):
        raise service.ConversionError("采购计划快照存在重复项")
    return plans, {**saved["meta"], "cached": True, "historyComplete": saved.get("schema") == CACHE_SCHEMA}


def latest():
    global _cache
    day = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    
    with _lock:
        if _cache and _cache[0] == day:
            return copy.deepcopy(_cache[1]), {**_cache[2], "cached": True}
        from procurement_clearance import storage
        path = storage.root() / "native-purchase-plans" / "latest.json"
        try:
            if path.is_file() and path.stat().st_size <= 128 * 1024 * 1024:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if saved.get("schema") == CACHE_SCHEMA and saved.get("day") == day and saved["meta"]["status"] == "succeeded":
                    plans = {(p["sku"], p["warehouse_name"]): {k:v for k,v in p.items() if k != "sku"} for p in saved["plans"]}
                    if len(plans) != len(saved["plans"]): raise ValueError("duplicate cache identities")
                    saved['meta']['historyComplete'] = True
                    _cache = (day, plans, saved["meta"])
                    return copy.deepcopy(plans), {**saved["meta"], "cached": True}
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("event=clearance.native_plans.cache_read_failed")
        plans, meta = fetch(day)
        temporary = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(str(uuid.uuid4()) + ".tmp")
            temporary.write_text(json.dumps({"schema": CACHE_SCHEMA, "day": day, "meta": meta,
                "plans": [{"sku": sku, **p} for (sku, warehouse), p in plans.items()]}, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, path)
        except OSError:
            log.warning("event=clearance.native_plans.cache_write_failed")
            raise service.ConversionError('完整采购计划已读取但缓存保存失败，请检查共享数据盘；未发布新缓存') from None
        finally:
            if temporary: temporary.unlink(missing_ok=True)
        _cache = (day, plans, meta)
        return copy.deepcopy(plans), {**meta, "cached": False}

if __name__ == '__main__':
    
    import argparse
    parser = argparse.ArgumentParser(description='补齐完整采购计划缓存，不修改批次、库存或审批')
    parser.add_argument('--refresh', action='store_true', help='明确请求刷新；未指定时只检查本地缓存')
    args = parser.parse_args()
    if args.refresh:
        plans, meta = latest()
    else:
        plans, meta = cached()
    print(json.dumps({'historyComplete': meta.get('historyComplete', False),
                      'queriedAt': meta.get('queriedAt'), 'identities': len(plans),
                      'sourceRows': meta.get('sourceRows')}, ensure_ascii=False))
    if not meta.get('historyComplete'): raise SystemExit(2)
