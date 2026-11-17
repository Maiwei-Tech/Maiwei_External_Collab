"""入库全流程数字孪生 —— 收货 → 质检 → 组装 → 入库 四个工位此刻的真实状态。

与同目录其它几个文件的分工:`overview` 回答「各节点堆了多少活」(七个孤立的数),
本模块回答的是**「这条线现在是怎么流的」** —— 每个节点的在制量怎么构成、今天流进
流出多少、这一步要花多久、谁在干、堵在哪,外加一条能驱动场景动画的事件流。

## 🔴 四个节点的计量单位互不相同,前端必须各自标注、**绝不能相加**

    收货   包裹(warehouse_packages)
    质检   单元(warehouse_qc_units,面单条码编的就是它)
    组装   板(warehouse_boards / 组装事件)
    入库   笔 + 件(warehouse_inbound_records,一次提交一笔)

`overview` 的「节点分布」饼图把其中四个混在一张图里,那张图不能作为本模块的口径参考。

## 🔴 几条与直觉相反、但已被代码核实的口径

- **「正在质检」不能看 `status == '质检中'`**:`_stamp_start` 打了 `qc_started_at`
  却从不动 `unit.status`,所以「status='待质检' 且 qc_started_at 非空」是可达状态。
  判在做一律用 `qc_started_at IS NOT NULL AND qc_at IS NULL`。
- **组装在制以事件表为准,不以 `warehouse_boards.status` 为准**:组装侧回填板状态是
  fail-soft 的(失败只返回 `board_synced=false`,接口照样 200),两边会分叉。分叉本身
  是个没人会被告知的故障,所以这里把它**当成告警露出来**。
- **「今日完工板数」按 finish **事件**数,不按 `distinct board_no`**:板是循环复用的
  物理托盘(整板入库后 047 把它腾空回「装载中」),同一天同一块板可能完工两轮。
- **组装的 `operator_name` 只写在 start 行**,finish 行恒 NULL。要「今日完工按人」
  必须回溯到本轮的 start —— 直接 group by finish 行会得到清一色「未记名」。
- **入库节点没有在制量**:`warehouse_inbound_records` 一行 = 一次已完成的动作,
  没有状态列也没有开始时刻。所以「待入库」取的是上游 `warehouse_boards.status='组装完成'`。
- **`warehouse_packages.status` 只有三个值**(已签收 / 质检中 / 质检完成)。
  qc/models.py 注释里写的「已入库」是幽灵状态,全仓没有任何写入方,按它算会让入库节点恒为 0。

## 🔴 查挂了给 `None` 不给 `0`,而且一格一格降级

`0` 会被读成「这一步没积压」,那是完全相反的结论。四个节点分属四个模块,一个模块的表
没建 / 查挂了,不该让人连别的工位都看不到。**PG 上每个 except 必须 `db.rollback()`**,
否则后面每一格都跟着 `InFailedSqlTransaction`。

## 时效一律看 7 天窗口,不看当天

当天样本可能只有个位数,中位数会跳得没法看,而这是要挂在车间大屏上常驻的页面。
节点时效统一喂给 `timing._stat`(中位 / P90 / 最长 / 超时数,**不给平均** ——
一票卡三天就能把平均拉到没法看,而那是异常)。

## 性能

这四张表里 `warehouse_packages.status` / `received_at`、`warehouse_assembly_events.happened_at`
**都没有索引**,本端点是会被轮询的,所以整份响应按「日期」缓存 20 秒
(前端 30 秒轮询一轮,天然命中)。另:本模块**只读 PG 主库**,一条跨库查询都不发 ——
四个节点的表全在 PG,跨到业务库 MySQL 的只有「待到货」,那不是本看板的节点。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from perf_cache import TTLCache

from .service import _rows_to_people, day_bounds
from .timing import _hours, _stat

logger = logging.getLogger(__name__)



_twin_cache = TTLCache(ttl=20.0, max_entries=32)


TIMING_DAYS = 7


PKG_WAITING = "已签收"


BOARD_STATUSES = ("装载中", "待组装", "组装中", "组装完成")

_KIND_COMBO = "combo"




def _node(key: str, name: str, unit: str, **extra) -> Dict[str, Any]:
    node = {"key": key, "name": name, "unit": unit,
            "wip": None, "wip_label": "", "buckets": [],
            "today_in": None, "today_out": None, "oldest_h": None,
            "timing": None, "people": [], "alerts": [], "detail": None,
            "error": None}
    node.update(extra)
    return node


def _broken_node(key: str, name: str, unit: str, err: Exception) -> Dict[str, Any]:
    """整个节点查挂了 —— `wip` 给 None 不给 0,前端据此画「取不到」而不是「没积压」。"""
    return _node(key, name, unit, error=str(err))


def _bucket(key: str, label: str, value: Optional[int], tone: str = "default") -> Dict[str, Any]:
    return {"key": key, "label": label, "value": value, "tone": tone}


def _oldest_hours(moments) -> Optional[float]:
    """一堆「进入本工位的时刻」→ 最久的那件等了几小时。空队列返回 None。

    🔴 这是**四个工位唯一同量纲、且空闲时也有定义**的指标,所以它当看板的头条数。
       在制量不行:四个节点的单位是 箱 / 单元 / 板 / 笔,大小根本不能比。
       「按当前产出清空要几小时」也不行:它要除以今日产出,而现场不是 24 小时在动
       —— 今天还没开工时分母是 0,整屏会集体变成「算不出」,那恰恰是最该报警的时刻。
    """
    now = datetime.now()
    hs = [(now - m).total_seconds() / 3600.0 for m in moments if m]
    return round(max(hs), 1) if hs else None


def _cell(name: str, *, busy: bool, value: Optional[int] = None,
          lines: Optional[List[str]] = None, tone: str = "default") -> Dict[str, Any]:
    """下钻场景里的一格 —— 一条拉线 / 一个暂存位 / 一个在制单元 / 一个货架。

    四个环节的「格子」物理含义不同,但**画法一样**:一块地 + 有没有东西 +
    几行小字。统一成一种形状,前端一个场景构建器就能画四种,不必写四遍。
    """
    return {"name": name, "busy": busy, "value": value,
            "lines": lines or [], "tone": tone}


def _detail(title: str, unit: str, cells: List[Dict[str, Any]],
            note: str = "") -> Dict[str, Any]:
    """一个环节点进去看到的东西。`note` 是必须写在界面上的口径。"""
    return {"title": title, "unit": unit, "cells": cells, "note": note}


def _alert(level: str, text: str, value: Optional[int] = None) -> Dict[str, Any]:
    """level: info | warn | danger。"""
    return {"level": level, "text": text, "value": value}


def _ev(at, node: str, kind: str, label: str, ref: str = "") -> Optional[Dict[str, Any]]:
    if not at:
        return None
    return {"at": at.isoformat(timespec="seconds"), "node": node,
            "kind": kind, "label": label, "ref": ref}




def _receiving_node(db: Session, start, end, since, threshold_h: int) -> Dict[str, Any]:
    """收货工位:暂存区现在压着几箱、压了多久。

    在制量 = `status='已签收'`(收下了、还没被质检取走)。**不能用 qc 侧的单元数代替** ——
    收了货还没人扫快递单拉明细的箱子,在 `warehouse_qc_units` 里一行都没有。
    """
    from purchase_warehouse.qc.models import WarehouseQcItem
    from purchase_warehouse.receiving.models import WarehousePackage

    now = datetime.now()

    
    
    waits = [r[0] for r in db.query(WarehousePackage.received_at)
             .filter(WarehousePackage.status == PKG_WAITING).all()]
    hours = [max((now - w).total_seconds() / 3600.0, 0.0) for w in waits if w]
    wip = len(waits)
    oldest = _oldest_hours(waits)

    fresh = sum(1 for h in hours if h < 2)
    warm = sum(1 for h in hours if 2 <= h < threshold_h)
    stale = sum(1 for h in hours if h >= threshold_h)

    today_in = (db.query(func.count(WarehousePackage.id))
                .filter(WarehousePackage.received_at >= start,
                        WarehousePackage.received_at < end).scalar())
    
    
    today_out = (db.query(func.count(func.distinct(WarehouseQcItem.package_id)))
                 .filter(WarehouseQcItem.picked_at >= start,
                         WarehouseQcItem.picked_at < end,
                         WarehouseQcItem.package_id.isnot(None)).scalar())

    
    pairs = (db.query(WarehousePackage.received_at,
                      func.min(WarehouseQcItem.picked_at))
             .join(WarehouseQcItem,
                   WarehouseQcItem.package_id == WarehousePackage.id)
             .filter(WarehouseQcItem.picked_at >= since)
             .group_by(WarehousePackage.id, WarehousePackage.received_at).all())
    timing = _stat([h for a, b in pairs for h in [_hours(a, b)] if h is not None],
                   "签收 → 取件", "receiving", slow_h=threshold_h)

    people = _rows_to_people(
        db.query(WarehousePackage.received_by_name, func.count(WarehousePackage.id))
        .filter(WarehousePackage.received_at >= start,
                WarehousePackage.received_at < end)
        .group_by(WarehousePackage.received_by_name).all())

    alerts: List[Dict[str, Any]] = []
    if stale:
        alerts.append(_alert("danger", f"{stale} 箱超 {threshold_h} 小时没人取", stale))
    
    
    bad = (db.query(func.count(WarehousePackage.id))
           .filter(WarehousePackage.status == PKG_WAITING,
                   WarehousePackage.arrival_status.in_(("partial", "damaged"))).scalar())
    if bad:
        alerts.append(_alert("warn", f"{bad} 箱到货异常(破损/短少)", int(bad)))
    
    
    pend = (db.query(func.count(WarehousePackage.id))
            .filter(WarehousePackage.status == PKG_WAITING,
                    WarehousePackage.match_status == "pending").scalar())
    if pend:
        alerts.append(_alert("warn", f"{pend} 箱采购单没查成(源库不可达)", int(pend)))

    
    
    
    cells: List[Dict[str, Any]] = []
    try:
        from purchase_warehouse.receiving.models import WarehouseStagingLocation

        rows = (db.query(WarehousePackage.staging_location,
                         func.count(WarehousePackage.id),
                         func.min(WarehousePackage.received_at))
                .filter(WarehousePackage.status == PKG_WAITING)
                .group_by(WarehousePackage.staging_location).all())
        used = {(nm or "").strip() or "未填位置": (int(n or 0), at) for nm, n, at in rows}
        known = [r[0] for r in db.query(WarehouseStagingLocation.name)
                 .order_by(WarehouseStagingLocation.id).all() if r[0]]
        for nm in known + [k for k in used if k not in known]:
            n, at = used.get(nm, (0, None))
            wait = _oldest_hours([at]) if at else None
            off = nm not in known
            cells.append(_cell(
                nm, busy=n > 0, value=n,
                lines=([f"等最久 {wait} 小时"] if wait is not None else ["空位"])
                      + (["名录外"] if off else []),
                tone=("danger" if wait is not None and wait >= threshold_h
                      else "brand" if n else "default"),
            ))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("[pw-twin] 暂存位明细降级: %s", exc)

    return _node(
        "receiving", "收货", "箱",
        detail=_detail("各暂存位", "箱", cells,
                       "只数「已签收」还压着的箱子;位置是名字快照,"
                       "质检台补登记会写一个名录外的位置。"),
        wip=wip, wip_label="暂存区待取件",
        buckets=[_bucket("fresh", "2 小时内", fresh, "success"),
                 _bucket("warm", f"2–{threshold_h} 小时", warm, "default"),
                 _bucket("stale", f"超 {threshold_h} 小时", stale, "danger")],
        today_in=int(today_in or 0), today_out=int(today_out or 0),
        timing=timing, people=people, alerts=alerts, oldest_h=oldest,
    )




def _qc_node(db: Session, start, end, since, threshold_h: int) -> Dict[str, Any]:
    """质检工位:单元级。在制量按**五个互斥的桶**拆开,让人看出堵在哪一环。

    🔴 「正在做」判的是时间戳不是状态 —— 见模块注释。
    """
    from purchase_warehouse.qc.models import WarehouseQcUnit

    rows = (db.query(WarehouseQcUnit.status,
                     WarehouseQcUnit.qc_started_at.is_(None),
                     WarehouseQcUnit.qc_at.is_(None),
                     func.count(WarehouseQcUnit.id))
            .filter(WarehouseQcUnit.status.notin_(("质检完成", "已终止")))
            .group_by(WarehouseQcUnit.status,
                      WarehouseQcUnit.qc_started_at.is_(None),
                      WarehouseQcUnit.qc_at.is_(None)).all())

    
    
    counts = {"hold": 0, "rejected": 0, "review": 0, "doing": 0, "queued": 0}
    for status, not_started, not_done, n in rows:
        n = int(n or 0)
        if status == "挂起":
            counts["hold"] += n
        elif status == "运营驳回":
            counts["rejected"] += n
        elif status == "待运营确认":
            counts["review"] += n
        elif not not_started and not_done:
            counts["doing"] += n
        else:
            counts["queued"] += n
    wip = sum(counts.values())

    
    
    oldest = _oldest_hours([db.query(func.min(WarehouseQcUnit.created_at))
                            .filter(WarehouseQcUnit.status.notin_(("质检完成", "已终止"))).scalar()])

    today_in = (db.query(func.count(WarehouseQcUnit.id))
                .filter(WarehouseQcUnit.created_at >= start,
                        WarehouseQcUnit.created_at < end).scalar())
    
    
    today_out = (db.query(func.count(WarehouseQcUnit.id))
                 .filter(WarehouseQcUnit.status != "已终止", WarehouseQcUnit.qc_at >= start,
                         WarehouseQcUnit.qc_at < end).scalar())

    pairs = (db.query(WarehouseQcUnit.qc_started_at, WarehouseQcUnit.qc_at)
             .filter(WarehouseQcUnit.status != "已终止", WarehouseQcUnit.qc_at.isnot(None),
                     WarehouseQcUnit.qc_started_at.isnot(None),
                     WarehouseQcUnit.qc_at >= since).all())
    timing = _stat([h for a, b in pairs for h in [_hours(a, b)] if h is not None],
                   "开工 → 提交", "qc", slow_h=24)

    
    
    
    people = _rows_to_people(
        db.query(WarehouseQcUnit.qc_started_by_name, func.count(WarehouseQcUnit.id))
        .filter(WarehouseQcUnit.status != "已终止", WarehouseQcUnit.qc_at >= start, WarehouseQcUnit.qc_at < end)
        .group_by(WarehouseQcUnit.qc_started_by_name).all())

    alerts: List[Dict[str, Any]] = []
    if counts["review"]:
        alerts.append(_alert("warn", f"{counts['review']} 个新品等运营确认", counts["review"]))
    if counts["rejected"]:
        alerts.append(_alert("danger", f"{counts['rejected']} 个被运营驳回要返工", counts["rejected"]))
    if counts["hold"]:
        alerts.append(_alert("warn", f"{counts['hold']} 个挂起(报了异常)", counts["hold"]))

    
    
    try:
        from purchase_warehouse.qc.models import WarehouseQcUrgentFlag
        from purchase_warehouse.receiving.models import WarehousePackage

        manual = (db.query(func.count(func.distinct(WarehouseQcUrgentFlag.package_id)))
                  .join(WarehousePackage,
                        WarehousePackage.id == WarehouseQcUrgentFlag.package_id)
                  .filter(WarehouseQcUrgentFlag.cancelled_at.is_(None),
                          WarehousePackage.status == PKG_WAITING).scalar())
        if manual:
            alerts.append(_alert("danger", f"{manual} 箱被人工催办", int(manual)))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("[pw-twin] 加急标记查询降级: %s", exc)

    
    cells: List[Dict[str, Any]] = []
    try:
        rows = (db.query(WarehouseQcUnit.target_sku, WarehouseQcUnit.status,
                         WarehouseQcUnit.qc_started_at, WarehouseQcUnit.qc_at,
                         WarehouseQcUnit.qc_started_by_name,
                         WarehouseQcUnit.created_at)
                .filter(WarehouseQcUnit.status.notin_(("质检完成", "已终止")))
                .order_by(WarehouseQcUnit.created_at.asc()).limit(24).all())
        for sku, st, started, done, who, born in rows:
            doing = started is not None and done is None
            waited = _oldest_hours([born])
            cells.append(_cell(
                (sku or "无 SKU")[:18], busy=doing, value=None,
                lines=[("正在做" if doing else st or "—"),
                       (who or "").strip() or ("未开工" if not doing else "未记名"),
                       f"进队列 {waited} 小时" if waited is not None else "时刻缺失"],
                tone=("brand" if doing
                      else "danger" if st in ("挂起", "运营驳回")
                      else "warning" if st == "待运营确认" else "default"),
            ))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("[pw-twin] 在制单元明细降级: %s", exc)

    return _node(
        "qc", "质检", "单元",
        detail=_detail("在制单元", "单元", cells,
                       "「正在做」判的是时间戳不是状态(打了开工戳却不动 status 是可达状态);"
                       "最多列 24 个,按进队列先后。"),
        wip=wip, wip_label="在制单元",
        buckets=[_bucket("queued", "待质检", counts["queued"], "default"),
                 _bucket("doing", "正在做", counts["doing"], "brand"),
                 _bucket("review", "待运营确认", counts["review"], "warning"),
                 _bucket("rejected", "运营驳回", counts["rejected"], "danger"),
                 _bucket("hold", "挂起", counts["hold"], "danger")],
        today_in=int(today_in or 0), today_out=int(today_out or 0),
        timing=timing, people=people, alerts=alerts, oldest_h=oldest,
    )




def _assembly_rounds(db: Session, start, end, since):
    """把「今天完工过的板」的事件切成一轮一轮,返回本轮 (完工时刻, 耗时, 开工人)。

    🔴 板是循环复用的,必须切轮次:`board_state` 那类「历史上有过 finish 就算完成」
       的判据在这里是错的。
    🔴 `operator_name` 只写在 start 行,所以开工人要从**本轮第一条 start** 回溯。
    """
    from purchase_warehouse.assembly.models import WarehouseAssemblyEvent

    boards = [r[0] for r in db.query(WarehouseAssemblyEvent.board_no)
              .filter(WarehouseAssemblyEvent.event == "finish",
                      WarehouseAssemblyEvent.happened_at >= since)
              .distinct().all() if r[0]]
    if not boards:
        return []

    rows = (db.query(WarehouseAssemblyEvent.board_no, WarehouseAssemblyEvent.event,
                     WarehouseAssemblyEvent.happened_at,
                     WarehouseAssemblyEvent.operator_name,
                     WarehouseAssemblyEvent.table_no)
            .filter(WarehouseAssemblyEvent.board_no.in_(boards))
            .order_by(WarehouseAssemblyEvent.board_no,
                      WarehouseAssemblyEvent.id).all())

    out = []
    cur: Dict[str, Any] = {}
    for board, ev, at, who, table in rows:
        st = cur.setdefault(board, {"start": None, "who": None, "table": None})
        if ev == "start":
            
            
            if st["start"] is None:
                st["start"], st["who"], st["table"] = at, who, table
        elif ev == "finish":
            if at and at >= since:
                out.append({"board_no": board, "at": at,
                            "hours": _hours(st["start"], at),
                            "who": st["who"], "table": st["table"]})
            cur[board] = {"start": None, "who": None, "table": None}
    return out


def _assembly_node(db: Session, start, end, since) -> Dict[str, Any]:
    """组装工位:板级。在制量**以事件表为准**,与板状态的分叉当告警露出来。"""
    from purchase_warehouse.assembly.models import WarehouseAssemblyEvent
    from purchase_warehouse.qc.models import WarehouseBoard

    
    
    latest = (db.query(WarehouseAssemblyEvent.board_no,
                       func.max(WarehouseAssemblyEvent.id).label("mid"))
              .group_by(WarehouseAssemblyEvent.board_no).subquery())
    
    on_line_rows = (db.query(WarehouseAssemblyEvent.board_no,
                             WarehouseAssemblyEvent.table_no,
                             WarehouseAssemblyEvent.happened_at,
                             WarehouseAssemblyEvent.operator_name)
                    .join(latest, WarehouseAssemblyEvent.id == latest.c.mid)
                    .filter(WarehouseAssemblyEvent.event == "start").all())
    wip = len(on_line_rows)
    on_line_boards = {b for b, _, _, _ in on_line_rows if b}
    
    
    
    oldest = _oldest_hours([at for _, _, at, _w in on_line_rows])
    
    
    lines: Dict[str, int] = {}
    for _b, table, _at, _w in on_line_rows:
        nm = (table or "").strip() or "未填桌号"
        lines[nm] = lines.get(nm, 0) + 1

    board_counts = dict(db.query(WarehouseBoard.status, func.count(WarehouseBoard.id))
                        .group_by(WarehouseBoard.status).all())
    waiting = int(board_counts.get("待组装", 0))
    claimed_boards = {r[0] for r in db.query(WarehouseBoard.board_no)
                      .filter(WarehouseBoard.status == "组装中").all() if r[0]}

    today_in = (db.query(func.count(WarehouseAssemblyEvent.id))
                .filter(WarehouseAssemblyEvent.event == "start",
                        WarehouseAssemblyEvent.happened_at >= start,
                        WarehouseAssemblyEvent.happened_at < end).scalar())
    
    today_out = (db.query(func.count(WarehouseAssemblyEvent.id))
                 .filter(WarehouseAssemblyEvent.event == "finish",
                         WarehouseAssemblyEvent.happened_at >= start,
                         WarehouseAssemblyEvent.happened_at < end).scalar())

    rounds = _assembly_rounds(db, start, end, since)
    timing = _stat([r["hours"] for r in rounds if r["hours"] is not None],
                   "开工 → 整板完成", "assembly", slow_h=8)
    people = _rows_to_people([(r["who"], 1) for r in rounds
                              if r["at"] and start <= r["at"] < end])

    
    
    
    
    busy_by_table: Dict[str, Dict[str, Any]] = {}
    now = datetime.now()
    for board, table, at, who in on_line_rows:
        nm = (table or "").strip() or "未填桌号"
        cur = busy_by_table.setdefault(nm, {"boards": [], "oldest": None})
        cur["boards"].append({
            "board_no": board,
            "who": (who or "").strip() or "未记名",
            "hours": round((now - at).total_seconds() / 3600.0, 1) if at else None,
        })
        if at and (cur["oldest"] is None or at < cur["oldest"]):
            cur["oldest"] = at

    try:
        from purchase_warehouse.assembly.models import WarehouseAssemblyLine

        known = [r[0] for r in db.query(WarehouseAssemblyLine.name)
                 .order_by(WarehouseAssemblyLine.name).all() if r[0]]
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("[pw-twin] 拉线名录查询降级: %s", exc)
        known = []

    cells: List[Dict[str, Any]] = []
    for nm in known + [k for k in busy_by_table if k not in known]:
        info = busy_by_table.get(nm)
        if info:
            first = info["boards"][0]
            extra = f" 等 {len(info['boards'])} 块" if len(info["boards"]) > 1 else ""
            cells.append(_cell(
                nm, busy=True, value=len(info["boards"]),
                lines=[f"板 {first['board_no']}{extra}",
                       first["who"],
                       f"开工 {first['hours']} 小时" if first["hours"] is not None else "开工时刻缺失"],
                tone=("danger" if (first["hours"] or 0) >= 8 else "brand"),
            ))
        else:
            cells.append(_cell(nm, busy=False, value=0, lines=["空闲"]))

    alerts: List[Dict[str, Any]] = []
    
    
    
    
    drift = sorted(on_line_boards ^ claimed_boards)
    if drift:
        shown = "、".join(drift[:3]) + ("…" if len(drift) > 3 else "")
        alerts.append(_alert("warn", f"{len(drift)} 块板的状态与打卡事件对不上({shown})",
                             len(drift)))
    unnamed = sum(1 for r in rounds if not (r["who"] or "").strip())
    if unnamed:
        alerts.append(_alert("info", f"{unnamed} 轮完工没记名字", unnamed))

    return _node(
        "assembly", "组装", "板",
        wip=wip, wip_label="产线上的板",
        buckets=[_bucket("waiting", "待组装", waiting, "default"),
                 _bucket("running", "组装中", wip, "brand")],
        today_in=int(today_in or 0), today_out=int(today_out or 0),
        timing=timing, people=people, alerts=alerts, oldest_h=oldest,
        detail=_detail(
            "各拉线", "板", cells,
            "在制以打卡事件为准(板状态回填是 fail-soft 的);"
            "开工时刻取本板最后一次「开始组装」——换桌/换人/重按都会重打。"),
        lines=[{"table_no": t, "count": n}
               for t, n in sorted(lines.items(), key=lambda x: (-x[1], x[0]))],
    )




def _inbound_node(db: Session, start, end, since) -> Dict[str, Any]:
    """入库工位:**它自己没有在制量** —— 一行 = 一次已完成的动作,没有状态列。

    所以「待入库」取上游:`warehouse_boards.status='组装完成'`(组装完了还没进货架的板)。
    """
    from purchase_warehouse.inbound.models import WarehouseInboundRecord
    from purchase_warehouse.qc.models import WarehouseBoard, WarehouseQcUnit

    waiting_boards = [r[0] for r in db.query(WarehouseBoard.board_no)
                      .filter(WarehouseBoard.status == "组装完成").all() if r[0]]
    wip = len(waiting_boards)

    
    
    
    oldest = None
    if waiting_boards:
        from purchase_warehouse.assembly.models import WarehouseAssemblyEvent

        done_at = (db.query(func.max(WarehouseAssemblyEvent.happened_at))
                   .filter(WarehouseAssemblyEvent.event == "finish",
                           WarehouseAssemblyEvent.board_no.in_(waiting_boards))
                   .group_by(WarehouseAssemblyEvent.board_no).all())
        oldest = _oldest_hours([r[0] for r in done_at])

    today = (db.query(func.count(WarehouseInboundRecord.id),
                      func.coalesce(func.sum(WarehouseInboundRecord.good_num), 0),
                      func.coalesce(func.sum(WarehouseInboundRecord.bad_num), 0))
             .filter(WarehouseInboundRecord.created_at >= start,
                     WarehouseInboundRecord.created_at < end).one())
    times, good, bad = int(today[0] or 0), int(today[1] or 0), int(today[2] or 0)

    
    
    pairs = (db.query(WarehouseQcUnit.qc_at, WarehouseInboundRecord.created_at)
             .join(WarehouseInboundRecord,
                   WarehouseInboundRecord.unit_id == WarehouseQcUnit.id)
             .filter(WarehouseInboundRecord.created_at >= since,
                     WarehouseQcUnit.qc_at.isnot(None)).all())
    timing = _stat([h for a, b in pairs for h in [_hours(a, b)] if h is not None],
                   "质检完成 → 进货架", "inbound", slow_h=48)

    people = _rows_to_people(
        db.query(WarehouseInboundRecord.operator_name,
                 func.count(WarehouseInboundRecord.id))
        .filter(WarehouseInboundRecord.created_at >= start,
                WarehouseInboundRecord.created_at < end)
        .group_by(WarehouseInboundRecord.operator_name).all())

    alerts: List[Dict[str, Any]] = []
    
    
    failed = (db.query(func.count(WarehouseInboundRecord.id)).filter(
        WarehouseInboundRecord.good_num > 0,
        WarehouseInboundRecord.lingxing_json["offline_completed"]["at"].as_string().is_(None),
        or_(
            and_(or_(WarehouseInboundRecord.kind.is_(None),
                     WarehouseInboundRecord.kind != _KIND_COMBO),
                 or_(WarehouseInboundRecord.lingxing_order_sn.is_(None),
                     WarehouseInboundRecord.lingxing_order_sn == "")),
            and_(WarehouseInboundRecord.kind == _KIND_COMBO,
                 or_(WarehouseInboundRecord.lingxing_ok.is_(None),
                     WarehouseInboundRecord.lingxing_ok.is_(False))),
        ),
        WarehouseInboundRecord.created_at >= since,
    ).scalar())
    if failed:
        alerts.append(_alert("danger", f"{failed} 笔没回写到领星", int(failed)))
    if bad:
        
        alerts.append(_alert("warn", f"今日 {bad} 件不良(只记本地,不进领星)", bad))

    
    
    
    
    cells: List[Dict[str, Any]] = []
    try:
        from purchase_warehouse.inbound.models import WarehouseShelf

        today_rows = dict(
            db.query(WarehouseInboundRecord.shelf_code,
                     func.coalesce(func.sum(WarehouseInboundRecord.good_num), 0))
            .filter(WarehouseInboundRecord.created_at >= start,
                    WarehouseInboundRecord.created_at < end)
            .group_by(WarehouseInboundRecord.shelf_code).all())
        shelves = [r[0] for r in db.query(WarehouseShelf.code)
                   .order_by(WarehouseShelf.code).limit(40).all() if r[0]]
        for code in shelves + [c for c in today_rows if c not in shelves]:
            q = int(today_rows.get(code, 0) or 0)
            cells.append(_cell(
                code, busy=q > 0, value=q,
                lines=[f"今日 +{q} 件"] if q else ["今日无入库"],
                tone="success" if q else "default",
            ))
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning("[pw-twin] 货架明细降级: %s", exc)

    return _node(
        "inbound", "入库", "笔",
        detail=_detail("货架", "件", cells,
                       "只标「今天进过货」,不推算货位号落在哪一格 —— 没有编码规则,"
                       "猜错会让人照着去错的货位找货。"),
        wip=wip, wip_label="组装完成待入库(板)",
        buckets=[_bucket("times", "今日笔数", times, "brand"),
                 _bucket("good", "今日良品(件)", good, "success"),
                 _bucket("bad", "今日不良(件)", bad, "danger")],
        today_in=wip, today_out=times,
        timing=timing, people=people, alerts=alerts, oldest_h=oldest,
        today_quantity=good,
    )




def _zones(db: Session, start, end) -> Dict[str, Any]:
    """2.5D 场景要画的三类储位。每类各自降级。"""
    zones: Dict[str, Any] = {}

    try:
        from purchase_warehouse.receiving.models import (WarehousePackage,
                                                         WarehouseStagingLocation)

        
        
        used = dict(db.query(WarehousePackage.staging_location,
                             func.count(WarehousePackage.id))
                    .filter(WarehousePackage.status == PKG_WAITING)
                    .group_by(WarehousePackage.staging_location).all())
        known = [r[0] for r in db.query(WarehouseStagingLocation.name)
                 .order_by(WarehouseStagingLocation.id).all()]
        cells = [{"name": nm, "count": int(used.pop(nm, 0) or 0)} for nm in known]
        
        
        cells += [{"name": (nm or "未填位置"), "count": int(n or 0), "off_book": True}
                  for nm, n in used.items()]
        zones["staging"] = cells
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        zones["staging"] = None
        zones["staging_error"] = str(exc)

    try:
        from purchase_warehouse.assembly.models import WarehouseAssemblyLine

        zones["lines"] = [r[0] for r in db.query(WarehouseAssemblyLine.name)
                          .order_by(WarehouseAssemblyLine.name).all()]
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        zones["lines"] = None
        zones["lines_error"] = str(exc)

    try:
        from purchase_warehouse.inbound.models import (WarehouseInboundRecord,
                                                       WarehouseShelf)

        
        
        
        rows = (db.query(WarehouseInboundRecord.shelf_code,
                         func.coalesce(func.sum(WarehouseInboundRecord.good_num), 0))
                .filter(WarehouseInboundRecord.created_at >= start,
                        WarehouseInboundRecord.created_at < end)
                .group_by(WarehouseInboundRecord.shelf_code)
                .order_by(func.sum(WarehouseInboundRecord.good_num).desc())
                .limit(12).all())
        zones["shelves_today"] = [{"code": c, "quantity": int(q or 0)} for c, q in rows]
        zones["shelf_total"] = int(db.query(func.count(WarehouseShelf.id)).scalar() or 0)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        zones["shelves_today"] = None
        zones["shelves_error"] = str(exc)

    return zones




def _flow(db: Session, limit: int = 28) -> List[Dict[str, Any]]:
    """最近发生的事,按时刻倒序。每一段各自 try —— 一张表挂了不该让整条流断掉。"""
    items: List[Dict[str, Any]] = []

    def _seg(fn):
        try:
            items.extend(x for x in fn() if x)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.warning("[pw-twin] 事件流某一段降级: %s", exc)

    def _pkgs():
        from purchase_warehouse.receiving.models import WarehousePackage
        rows = (db.query(WarehousePackage.received_at, WarehousePackage.logistics_no,
                         WarehousePackage.staging_location)
                .order_by(WarehousePackage.received_at.desc()).limit(12).all())
        return [_ev(at, "receiving", "in", f"签收 {no}", loc or "") for at, no, loc in rows]

    def _qc():
        from purchase_warehouse.qc.models import WarehouseQcUnit
        done = (db.query(WarehouseQcUnit.qc_at, WarehouseQcUnit.target_sku)
                .filter(WarehouseQcUnit.status != "已终止", WarehouseQcUnit.qc_at.isnot(None))
                .order_by(WarehouseQcUnit.qc_at.desc()).limit(12).all())
        started = (db.query(WarehouseQcUnit.qc_started_at, WarehouseQcUnit.target_sku)
                   .filter(WarehouseQcUnit.qc_started_at.isnot(None))
                   .order_by(WarehouseQcUnit.qc_started_at.desc()).limit(8).all())
        return ([_ev(at, "qc", "out", f"质检完成 {sku}") for at, sku in done]
                + [_ev(at, "qc", "in", f"开始质检 {sku}") for at, sku in started])

    def _board():
        from purchase_warehouse.qc.models import WarehouseQcUnit
        rows = (db.query(WarehouseQcUnit.board_loaded_at, WarehouseQcUnit.target_sku,
                         WarehouseQcUnit.board_no)
                .filter(WarehouseQcUnit.board_loaded_at.isnot(None))
                .order_by(WarehouseQcUnit.board_loaded_at.desc()).limit(8).all())
        return [_ev(at, "qc", "handoff", f"{sku} 上板", bn or "") for at, sku, bn in rows]

    def _asm():
        from purchase_warehouse.assembly.models import WarehouseAssemblyEvent
        rows = (db.query(WarehouseAssemblyEvent.happened_at, WarehouseAssemblyEvent.event,
                         WarehouseAssemblyEvent.board_no, WarehouseAssemblyEvent.operator_name)
                .order_by(WarehouseAssemblyEvent.happened_at.desc()).limit(12).all())
        return [_ev(at, "assembly", "in" if ev == "start" else "out",
                    ("开始组装 " if ev == "start" else "整板完成 ") + (bn or ""),
                    who or "") for at, ev, bn, who in rows]

    def _inb():
        from purchase_warehouse.inbound.models import WarehouseInboundRecord
        rows = (db.query(WarehouseInboundRecord.created_at, WarehouseInboundRecord.sku,
                         WarehouseInboundRecord.shelf_code, WarehouseInboundRecord.good_num)
                .order_by(WarehouseInboundRecord.created_at.desc()).limit(12).all())
        return [_ev(at, "inbound", "out", f"{sku} 入库 {int(n or 0)} 件", code or "")
                for at, sku, code, n in rows]

    for fn in (_pkgs, _qc, _board, _asm, _inb):
        _seg(fn)

    items.sort(key=lambda x: x["at"], reverse=True)
    return items[:limit]




def _handoffs(db: Session, start, end) -> List[Dict[str, Any]]:
    """今天有多少货从上一个工位走到了下一个 —— 场景里传送带的流速就是它。"""
    out = []

    def _one(key, label, unit, fn):
        try:
            out.append({"key": key, "label": label, "unit": unit,
                        "today": int(fn() or 0), "error": None})
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            out.append({"key": key, "label": label, "unit": unit,
                        "today": None, "error": str(exc)})

    def _picked():
        from purchase_warehouse.qc.models import WarehouseQcItem
        return (db.query(func.count(func.distinct(WarehouseQcItem.package_id)))
                .filter(WarehouseQcItem.picked_at >= start,
                        WarehouseQcItem.picked_at < end,
                        WarehouseQcItem.package_id.isnot(None)).scalar())

    def _loaded():
        from purchase_warehouse.qc.models import WarehouseQcUnit
        return (db.query(func.count(WarehouseQcUnit.id))
                .filter(WarehouseQcUnit.board_loaded_at >= start,
                        WarehouseQcUnit.board_loaded_at < end).scalar())

    def _finished():
        from purchase_warehouse.assembly.models import WarehouseAssemblyEvent
        return (db.query(func.count(WarehouseAssemblyEvent.id))
                .filter(WarehouseAssemblyEvent.event == "finish",
                        WarehouseAssemblyEvent.happened_at >= start,
                        WarehouseAssemblyEvent.happened_at < end).scalar())

    def _shelved():
        from purchase_warehouse.inbound.models import WarehouseInboundRecord
        return (db.query(func.count(WarehouseInboundRecord.id))
                .filter(WarehouseInboundRecord.created_at >= start,
                        WarehouseInboundRecord.created_at < end).scalar())

    _one("receiving-qc", "取件", "箱", _picked)
    _one("qc-assembly", "上板", "单元", _loaded)
    _one("assembly-inbound", "整板完成", "板", _finished)
    _one("inbound-shelf", "进货架", "笔", _shelved)
    return out





NOTES = [
    "四个节点的单位不同(箱 / 单元 / 板 / 笔),摆在一起是为了看流向,不能相加。",
    "「取不到」与「0」是两件事:查挂了的格子不显示数字,0 表示真的没有积压。",
    "质检「今日完成」按提交时刻算,含还卡在运营确认上的新品;真正放行看状态。",
    "质检时效是开工到提交的墙上时间,没有剔除等待开发/采购回复的时段(库里没记),不要拿来考核人。",
    "组装「在产线上」以打卡事件为准;板状态回填是 fail-soft 的,对不上时会在本页报警。",
    "组装今日完工按打卡事件数 —— 板会被循环复用,同一块板一天可能完工两轮。",
    "入库自己没有在制量,「待入库」是上游组装完成还没进货架的板数。",
    "质检计件按开工人;云仓 BI 的岗位页按提交人分组,两处口径不同。",
]


def twin(db: Session, day: Optional[str] = None) -> Dict[str, Any]:
    """一次返回整条入库线此刻的状态。整份按日期缓存 20 秒。"""
    iso, start, end = day_bounds(day)
    since = start - timedelta(days=TIMING_DAYS - 1)

    def _build() -> Dict[str, Any]:
        try:
            from purchase_warehouse.qc.trace import urgent_after_hours
            threshold_h = urgent_after_hours()
        except Exception:  # noqa: BLE001
            threshold_h = 12

        nodes: List[Dict[str, Any]] = []
        for key, name, unit, fn in (
            ("receiving", "收货", "箱",
             lambda: _receiving_node(db, start, end, since, threshold_h)),
            ("qc", "质检", "单元",
             lambda: _qc_node(db, start, end, since, threshold_h)),
            ("assembly", "组装", "板", lambda: _assembly_node(db, start, end, since)),
            ("inbound", "入库", "笔", lambda: _inbound_node(db, start, end, since)),
        ):
            try:
                nodes.append(fn())
            except Exception as exc:  # noqa: BLE001
                
                
                db.rollback()
                logger.exception("[pw-twin] 节点 %s 降级", key)
                nodes.append(_broken_node(key, name, unit, exc))

        flow = _flow(db)
        return {
            "day": iso,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "timing_days": TIMING_DAYS,
            "urgent_after_hours": threshold_h,
            "nodes": nodes,
            "handoffs": _handoffs(db, start, end),
            "zones": _zones(db, start, end),
            "flow": flow,
            
            
            
            
            "last_activity": flow[0]["at"] if flow else None,
            "notes": NOTES,
        }

    return _twin_cache.get_or_set(("twin", iso), _build)
