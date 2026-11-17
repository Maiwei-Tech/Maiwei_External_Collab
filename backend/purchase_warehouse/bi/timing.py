"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session


_MAX_HOURS = 24 * 30


def _stat(hours: List[float], name: str, key: str,
          slow_h: Optional[float] = None) -> Dict[str, Any]:
    """一组耗时 → {中位, P90, 最长, 样本数, 超时数}。

    `slow_h` 是超时线;不给就不算超时数。**超时线由调用方定**,
    因为各环节的合理时长差得远(打包几小时 vs 配货一两天)。
    """
    xs = sorted(h for h in hours if 0 <= h < _MAX_HOURS)
    if not xs:
        return {"key": key, "name": name, "count": 0,
                "median": None, "p90": None, "max": None, "slow": 0,
                "slow_h": slow_h}
    n = len(xs)
    return {
        "key": key, "name": name, "count": n,
        "median": round(xs[n // 2], 1),
        "p90": round(xs[min(int(n * 0.9), n - 1)], 1),
        "max": round(xs[-1], 1),
        "slow": sum(1 for h in xs if slow_h and h > slow_h),
        "slow_h": slow_h,
    }


def _hours(a, b) -> Optional[float]:
    if not a or not b:
        return None
    return (b - a).total_seconds() / 3600.0




def _qc_timing(db: Session, since) -> List[Dict[str, Any]]:
    """质检时效,按**新品/老品 × 单品/组合品**分组 —— 需求原文要的四类。

    ⚠️ 需求还写着「需剔除掉等待开发、采购回复的时间」。**本版没剔除** ——
       库里没有记录那些等待时段的字段,剔不掉。所以这里是「从开工到提交的墙上时间」,
       界面要标出来,别让人当成纯作业耗时去考核人。
    """
    from purchase_warehouse.qc.models import WarehouseQcUnit

    rows = (
        db.query(WarehouseQcUnit.qc_started_at, WarehouseQcUnit.qc_at,
                 WarehouseQcUnit.is_new_product, WarehouseQcUnit.kind)
        .filter(WarehouseQcUnit.qc_at.isnot(None),
                WarehouseQcUnit.qc_started_at.isnot(None),
                WarehouseQcUnit.qc_at >= since)
        .all()
    )
    buckets: Dict[str, List[float]] = defaultdict(list)
    for st, en, is_new, kind in rows:
        h = _hours(st, en)
        if h is None:
            continue
        k = f"{'new' if is_new else 'old'}_{'combo' if kind == 'combo' else 'single'}"
        buckets[k].append(h)
        buckets["all"].append(h)

    label = {"new_single": "新品单品", "new_combo": "新品组合",
             "old_single": "老品单品", "old_combo": "老品组合", "all": "全部"}
    return [_stat(buckets.get(k, []), label[k], k, slow_h=24)
            for k in ("all", "new_single", "new_combo", "old_single", "old_combo")]


def _assembly_timing(db: Session, since) -> List[Dict[str, Any]]:
    """组装时效:同一块板的 start → finish。

    ⚠️ 一块板可能被开工多次(中途停了再开)。取**最早 start → 最晚 finish**,
       那是这块板实际占用产线的跨度。
    """
    from purchase_warehouse.assembly.models import WarehouseAssemblyEvent

    rows = (
        db.query(WarehouseAssemblyEvent.board_no, WarehouseAssemblyEvent.event,
                 WarehouseAssemblyEvent.happened_at)
        .filter(WarehouseAssemblyEvent.happened_at >= since)
        .all()
    )
    starts: Dict[str, Any] = {}
    ends: Dict[str, Any] = {}
    for board, ev, at in rows:
        if not board or not at:
            continue
        if ev == "start":
            if board not in starts or at < starts[board]:
                starts[board] = at
        elif ev == "finish":
            if board not in ends or at > ends[board]:
                ends[board] = at

    hours = [h for b in ends if b in starts
             for h in [_hours(starts[b], ends[b])] if h is not None]
    return [_stat(hours, "组装(开工→完工)", "assembly", slow_h=8)]


def _inbound_flow_timing(db: Session, since) -> Dict[str, Any]:
    """入库全流程:**PO 从签收到入库完成**,外加还卡着的那些(需求 1.4)。

    关联键是**采购单号**:收货那边在 `matched_orders_json` 里(一个包裹可能对多张 PO),
    入库那边在 `order_sn` 上。同一张 PO 可能收好几个包裹、分好几笔入库,所以取
    **最早签收 → 最晚入库**,那才是这批货在仓里待的总时长。

    ⚠️ 终点是「最后一次入库」不是「入完了」—— 判「入完」要拿采购单的
       quantity_entry/quantity_total 比,那在**另一个库**,没法一起查。
       所以这个数会**偏小**(还有尾货没入的 PO 也被算成走完了),界面要标出来。

    🔴 **还没入库的那些要单独列出来**,不能只统计走完的:全流程时效只看完成的单子,
       等于把「卡了半个月还没入」的那批从视野里抹掉,而那恰恰是最该看的。
    """
    import json as _json
    from datetime import datetime

    from purchase_warehouse.inbound.models import WarehouseInboundRecord
    from purchase_warehouse.receiving.models import WarehousePackage

    recv: Dict[str, Any] = {}
    for blob, at in db.query(WarehousePackage.matched_orders_json,
                             WarehousePackage.received_at).filter(
            WarehousePackage.received_at.isnot(None),
            WarehousePackage.received_at >= since).all():
        try:
            orders = blob if isinstance(blob, list) else _json.loads(blob or "[]")
        except Exception:  # noqa: BLE001
            continue
        for o in orders or []:
            po = (o or {}).get("order_sn")
            if po and (po not in recv or at < recv[po]):
                recv[po] = at
    if not recv:
        return {"key": "inbound_flow", "name": "入库全流程",
                "rows": [_stat([], "签收→入库", "flow", slow_h=48)], "pending": []}

    inb: Dict[str, Any] = {}
    for po, at in db.query(WarehouseInboundRecord.order_sn,
                           WarehouseInboundRecord.created_at).filter(
            WarehouseInboundRecord.order_sn.in_(list(recv.keys()))).all():
        if po and (po not in inb or at > inb[po]):
            inb[po] = at

    done = [h for po, a in recv.items() if po in inb
            for h in [_hours(a, inb[po])] if h is not None]

    
    now = datetime.now()
    pending = sorted(
        ({"order_sn": po, "hours": round((now - a).total_seconds() / 3600, 1),
          "since": a.isoformat()}
         for po, a in recv.items() if po not in inb),
        key=lambda x: -x["hours"],
    )
    return {
        "key": "inbound_flow", "name": "入库全流程",
        "rows": [_stat(done, "签收→入库(已完成)", "flow", slow_h=48)],
        "pending": pending[:50],
        "pending_total": len(pending),
    }




_NODE_LABEL = {
    "仓库配货审批": ("picking", "拣货", 24.0),
    "仓库打包审批": ("packing", "打包", 8.0),
    "仓库物流审批": ("logistics", "物流", 24.0),
    "提交发票附件": ("invoice", "发票", 24.0),
}


def _outbound_timing(month_expr: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from db_url import build_board_db_url

    eng = create_engine(build_board_db_url(charset=True), pool_pre_ping=True)
    
    span: Dict[tuple, List[int]] = {}
    with eng.connect() as c:
        rows = c.execute(text(
            "SELECT serial_number, raw_data FROM shipping_process "
            " WHERE raw_data IS NOT NULL AND status = 'APPROVED' "
            f"   AND start_time >= {month_expr} LIMIT 3000"
        ), params).fetchall()

    for sn, blob in rows:
        try:
            d = blob if isinstance(blob, dict) else json.loads(blob)
            tasks = (d.get("data") or {}).get("task_list") or []
        except Exception:  # noqa: BLE001
            continue                      
        for t in tasks:
            name = (t.get("node_name") or "").strip()
            st, en = t.get("start_time"), t.get("end_time")
            
            
            if name not in _NODE_LABEL or st is None or en is None:
                continue
            k = (sn, name)
            cur = span.get(k)
            if cur is None:
                span[k] = [int(st), int(en)]
            else:
                cur[0] = min(cur[0], int(st))
                cur[1] = max(cur[1], int(en))

    buckets: Dict[str, List[float]] = defaultdict(list)
    for (_sn, name), (st, en) in span.items():
        buckets[name].append((en - st) / 3600000.0)   

    out = []
    for node, (key, label, slow) in _NODE_LABEL.items():
        out.append(_stat(buckets.get(node, []), label, key, slow_h=slow))
    return out




def timing_stats(db: Session, month: Optional[str] = None) -> Dict[str, Any]:
    """三端时效。**任何一段挂了只降级那一段**。"""
    from datetime import date, datetime

    if month:
        try:
            y, m = month.split("-")
            since = datetime(int(y), int(m), 1)
        except Exception:
            raise ValueError("月份要写成 YYYY-MM")
        expr, params = "DATE_FORMAT(:mstart, '%Y-%m-01')", {"mstart": f"{month}-01"}
    else:
        t = date.today()
        since = datetime(t.year, t.month, 1)
        expr, params = "DATE_FORMAT(CURDATE(), '%Y-%m-01')", {}

    out: Dict[str, Any] = {"month": month or "本月", "sections": []}

    for key, name, fn in (
        ("qc", "质检环节", lambda: _qc_timing(db, since)),
        ("assembly", "组装环节", lambda: _assembly_timing(db, since)),
    ):
        try:
            out["sections"].append({"key": key, "name": name, "rows": fn()})
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            out["sections"].append({"key": key, "name": name, "rows": [],
                                    "error": str(exc)})

    
    try:
        out["sections"].append(_inbound_flow_timing(db, since))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        out["sections"].append({"key": "inbound_flow", "name": "入库全流程",
                                "rows": [], "error": str(exc)})

    try:
        out["sections"].append({
            "key": "outbound", "name": "出库 / 物流环节",
            "rows": _outbound_timing(expr, params),
        })
    except Exception as exc:  # noqa: BLE001
        out["sections"].append({"key": "outbound", "name": "出库 / 物流环节",
                                "rows": [], "error": str(exc)})

    return out
