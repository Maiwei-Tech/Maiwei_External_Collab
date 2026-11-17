"""按缺失的采购单即时补取供应商；只读领星，不写采购镜像。"""
from datetime import date
from threading import Lock
import time
from typing import Dict

from erp_purchase_orders.sync import post_purchase_orders

_lookup_lock = Lock()
_last_call = 0.0


def fetch_suppliers_from_lingxing(order_sns) -> Dict[str, int]:
    """本地镜像缺失时精确查 PO；接口故障向上抛，不能当作供应商不存在。"""
    global _last_call
    sns = list(dict.fromkeys(str(sn).strip() for sn in (order_sns or []) if str(sn or "").strip()))
    found: Dict[str, int] = {}
    for start in range(0, len(sns), 500):
        batch = sns[start:start + 500]
        body = {"order_sn": batch, "search_field_time": "create_time",
                "start_date": "1970-01-01", "end_date": date.today().isoformat(),
                "offset": 0, "length": 500}
        
        with _lookup_lock:
            wait = 1.1 - (time.monotonic() - _last_call)
            if wait > 0:
                time.sleep(wait)
            _last_call = time.monotonic()
            payload = post_purchase_orders(body, timeout=15.0)
        if (not isinstance(payload, dict) or isinstance(payload.get("code"), bool)
                or payload.get("code") not in (0, "0")):
            raise RuntimeError("领星采购单供应商读取失败")
        rows = payload.get("data")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise RuntimeError("领星采购单供应商返回格式异常")
        wanted = set(batch)
        for row in rows:
            sn = str(row.get("order_sn") or "").strip()
            if sn not in wanted or isinstance(row.get("supplier_id"), bool):
                continue
            try:
                supplier = int(str(row.get("supplier_id")).strip())
            except (TypeError, ValueError):
                continue
            if supplier <= 0:
                continue
            if sn in found and found[sn] != supplier:
                raise RuntimeError("领星采购单供应商信息不一致")
            found[sn] = supplier
    return found
