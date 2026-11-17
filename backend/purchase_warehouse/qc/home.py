"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from .models import WarehouseQcItem, WarehouseQcUnit


MAX_MINE = 30

MAX_MINE_READY = 30
MAX_POOL = 50

MAX_BENCH = 20



STALE_HOURS = 72




URGENT_LIMIT = 1000


MAX_BOARDS = 8


REJECTED_STATUS = "运营驳回"


HELD_STATUS = "挂起"
MAX_HELD = 20

ACTIVE_STATUSES = ("待质检", "质检中", "运营驳回")





OPEN_STATUSES = ("待质检", "质检中", "运营驳回", "挂起")













AWAITING_STATUS = "待运营确认"





DONE_STATUS = "质检完成"
MAX_DONE = 30



MAX_AWAITING = 20







AT_BENCH_LOCATION = "质检台"


def _iso(v):
    return v.isoformat() if v else None


def _hours_since(t: Optional[datetime]) -> Optional[float]:
    if not t:
        return None
    return round((datetime.now() - t).total_seconds() / 3600, 1)


def _unpicked_box(sku: str, row, pkg_by_id: Dict[int, Any], pkgs) -> Dict[str, Any]:
    """一个**已到货、但还没人从架上搬回来**的子件箱:哪张快递单、在哪个货位。

    🔴 `staging_location` 是**三态**,三种话不许合并成一句:
         "A5"  查到了这箱,它就在 A5
         ""    查到了这箱,但它**没标货位**(去问收货的人)
         None  这箱**没查成**(包裹对象都没拿到,别猜一个位置让人白跑)
    """
    pkg = None
    if row is not None and row.package_id:
        pkg = pkg_by_id.get(row.package_id)
    if pkg is None and pkgs:
        pkg = pkgs[0]
    return {
        "sku": sku or "?",
        "logistics_no": ((row.logistics_no if row is not None else None)
                         or (pkg.logistics_no if pkg is not None else None)),
        "package_id": (pkg.id if pkg is not None
                       else (row.package_id if row is not None else None)),
        "staging_location": ((pkg.staging_location or "").strip()
                             if pkg is not None else None),
    }


def batch_readiness(db: Session, units: List[WarehouseQcUnit]) -> Dict[int, Dict[str, Any]]:
    """一批单元的到齐情况。**两次查询搞定**,不是每个单元各查一遍。

    返回 {unit_id: {"ready": ..., "missing": [sku], "unknown": [sku],
                    "ready_at": datetime|None, "why": str|None,
                    "unpicked": [{sku, logistics_no, staging_location, package_id}],
                    "rows": [WarehouseQcItem]}}

    `rows` 是这个单元已经捞回来的**点数行 ORM 对象**(①那一条查询的结果,零新增查询)——
    台面拿它给等货池的子件出预检状态、给挂起的单元找异常单。**不许原样塞进响应**
    (router 的 package_readiness 是按字段挑的,别改成整包返回)。

    🔴 `unpicked` **不参与 `ready`**。「子件收货登记了没」和「有没有人把那箱
       从架上搬回来」是两件事:前者决定这一单能不能做(与 `unit_readiness`
       同口径,有用例钉着),后者只决定动手前要先走几趟。合进 `ready` 的那一刻
       首页与详情页立刻分叉,而这个模块已经因为 sets_available 分叉栽过一次。

    `why` 只在 ready 为 None 时有值,说明**判不了的原因** ——
    「没有加工计划」和「采购来源没查成」是两回事,给现场的下一步动作完全不同
    (前者去催采购补建,后者等系统重查)。混成一句「判不了」的话,
    现场会去催一个根本不该被催的人。

    `ready` 三态与 `unit_readiness` 同口径:
      True  有 PO 的子件全部已收货登记(独立品恒为 True)
      False 还差子件
      None  判不了(没有加工计划,或子件采购来源没查成)

    🔴 口径必须与 `unit_readiness` 一致 —— 不一致的症状是「首页说能做、
       点进去说还差子件」,现场没法判断信谁。有用例钉着两者对同一单元给同一答案。
    """
    if not units:
        return {}

    
    ids = [u.id for u in units]
    rows = (
        db.query(WarehouseQcItem)
        .filter(WarehouseQcItem.unit_id.in_(ids))
        .all()
    )
    by_unit: Dict[int, List[WarehouseQcItem]] = {}
    for r in rows:
        by_unit.setdefault(r.unit_id, []).append(r)

    
    from . import service as qc_service

    want_sns = set()
    for u in units:
        for c in (u.combo_children_json or []):
            for sn in ((c or {}).get("order_sns") or []):
                if sn:
                    want_sns.add(sn)
    pkg_map = qc_service.packages_by_order_sns(db, want_sns) if want_sns else {}
    
    
    pkg_by_id = {p.id: p for lst in pkg_map.values() for p in lst}

    out: Dict[int, Dict[str, Any]] = {}
    for u in units:
        got_skus = {(r.sku or "").strip() for r in by_unit.get(u.id, [])}
        spec = list(u.combo_children_json or [])

        if u.kind == "single":
            out[u.id] = {"ready": True, "missing": [], "unknown": [],
                         "ready_at": u.children_ready_at, "why": None,
                         "unpicked": [_unpicked_box(r.sku, r, {}, [])
                                      for r in by_unit.get(u.id, [])
                                      if r.quantity_segment > 0 and r.arrival_fact_id is not None
                                      and r.picked_at is None],
                         "rows": by_unit.get(u.id, [])}
            continue
        if u.plan_source != "ptp":
            
            out[u.id] = {"ready": None, "missing": [], "unknown": [],
                         "ready_at": None, "why": "no_plan", "unpicked": [],
                         "rows": by_unit.get(u.id, [])}
            continue

        missing, unknown, arrivals, unpicked = [], [], [], []
        for c in spec:
            sku = ((c or {}).get("sku") or "").strip()
            order_sns = [x for x in ((c or {}).get("order_sns") or []) if x]
            src = (c or {}).get("source") or ("purchased" if order_sns else "stock")
            if src == "unknown":
                unknown.append(sku or "?")
                continue
            if src != "purchased":
                continue                       
            pkgs = []
            for sn in order_sns:
                pkgs = [p for p in (pkg_map.get(sn) or [])
                        if p.id in {r.package_id for r in by_unit.get(u.id, []) if r.sku == sku}
                        and qc_service.procurement.package_contains_sku(p, sn, sku)]
                if pkgs:
                    break
            if pkgs or sku in got_skus:
                arrivals.append(qc_service._arrived_at(
                    pkgs[0] if pkgs else None,
                    next((r for r in by_unit.get(u.id, [])
                          if (r.sku or "").strip() == sku), None)))
                
                
                srows = [r for r in by_unit.get(u.id, [])
                         if (r.sku or "").strip() == sku]
                if srows:
                    for r in srows:
                        if r.picked_at is None:
                            unpicked.append(_unpicked_box(sku, r, pkg_by_id, pkgs))
                elif pkgs:
                    
                    unpicked.append(_unpicked_box(sku, None, pkg_by_id, pkgs))
            else:
                missing.append(sku or "?")

        if unknown:
            
            ready = None
        else:
            ready = not missing

        ready_at = u.children_ready_at
        if ready is not True and u.status not in ("已终止", "质检完成"):
            ready_at = u.children_ready_at = None
        if ready and ready_at is None and arrivals and all(arrivals):
            
            
            ready_at = max(arrivals)
            u.children_ready_at = ready_at
        out[u.id] = {"ready": ready, "missing": missing, "unknown": unknown,
                     "ready_at": ready_at,
                     "why": ("unknown_source" if unknown else None),
                     "unpicked": unpicked, "rows": by_unit.get(u.id, [])}
    return out


def _lingxing_state(lj):
    from . import service as qc_service

    return qc_service.lingxing_state(lj)


def _lingxing_auto_retries(lj):
    from . import service as qc_service

    return qc_service.lingxing_auto_retries(lj)


def _unit_row(u: WarehouseQcUnit, r: Dict[str, Any], *, picked=None) -> Dict[str, Any]:
    return {
        "unit_id": u.id,
        "target_sku": u.target_sku,
        "product_name": u.target_product_name,
        "kind": u.kind,
        "status": u.status,
        "plan_sn": u.plan_sn,
        "ptp_sn": u.ptp_sn,
        "warehouse_name": u.warehouse_name,
        "is_new_product": bool(u.is_new_product),
        "review_reason": u.review_reason,
        "board_no": u.board_no,
        "ready": r.get("ready"),
        "missing": r.get("missing") or [],
        "unknown": r.get("unknown") or [],
        
        
        "why": r.get("why"),
        "ready_at": _iso(r.get("ready_at")),
        
        "waiting_hours": _hours_since(r.get("ready_at")),
        "qc_started_at": _iso(u.qc_started_at),
        "qc_started_by_name": u.qc_started_by_name,
        
        
        
        "started_hours": _hours_since(u.qc_started_at),
        
        
        
        
        "lingxing_state": _lingxing_state(u.lingxing_json),
        
        
        "lingxing_auto_attempts": _lingxing_auto_retries(u.lingxing_json),
        "label_printed_at": _iso(u.label_printed_at),
        "label_printed_by_name": u.label_printed_by_name,
        "tag_printed_at": _iso(u.tag_printed_at),
        "tag_printed_by_name": u.tag_printed_by_name,
        
        
        "unpicked": r.get("unpicked") or [],
        
        "qc_at": _iso(u.qc_at),
        "awaiting_hours": _hours_since(u.qc_at) if u.status == AWAITING_STATUS else None,
        "plan_creator": u.plan_creator,
        "submitted_by_name": u.submitted_by_name,
        "qc_user_name": u.qc_user_name,
        "picked_by_name": (picked.picked_by_name if picked is not None else None),
        "picked_at": _iso(picked.picked_at) if picked is not None else None,
        "logistics_no": (picked.logistics_no if picked is not None else None),
    }


def _kid(r: WarehouseQcItem) -> Dict[str, Any]:
    """等货池里缺件组合品的一个子件(= 一行点数行)—— 台面按它出一行,点开是子件页。

    `item_id` 是**点数行 id**(`warehouse_qc_items.id`,子件页 `openKid` 要的那个),
    不是那张表上同名的 ERP `item_id` 列。预检状态词由前端 `kidState` 从
    precheck_at / exception_id / status 推出来(待预检 / 预检通过 / 预检异常)。
    """
    return {
        "item_id": r.id,
        "sku": r.sku,
        "product_name": r.product_name,
        "status": r.status,
        "precheck_at": _iso(r.precheck_at),
        "precheck_by_name": r.precheck_by_name,
        "exception_id": r.exception_id,
        "picked_by_name": r.picked_by_name,
        "picked_at": _iso(r.picked_at),
        "logistics_no": r.logistics_no,
    }


def _held_exceptions(db: Session, held_units, ready_map) -> Dict[int, Any]:
    """See the collaboration README for environment and data scope."""
    want: Dict[int, int] = {}
    for u in held_units:
        for r in (ready_map.get(u.id) or {}).get("rows") or []:
            if r.status == HELD_STATUS and r.exception_id:
                want.setdefault(u.id, r.exception_id)
    if not want:
        return {}
    from purchase_warehouse.exception_center.models import WarehouseException

    got = {
        e.id: e for e in (
            db.query(WarehouseException)
            .filter(WarehouseException.id.in_(set(want.values())))
            .all())
    }
    return {uid: got.get(eid) for uid, eid in want.items()}


def _callout(db: Session) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.receiving.models import WarehousePackage

    from .models import WarehouseQcUrgentFlag
    from .termination import finished_package_ids
    from .quantity_operations import closed_work_package_ids

    hit = (
        db.query(WarehouseQcUrgentFlag, WarehousePackage)
        .join(WarehousePackage, WarehousePackage.id == WarehouseQcUrgentFlag.package_id)
        .filter(WarehouseQcUrgentFlag.cancelled_at.is_(None),
                WarehousePackage.status == "已签收",
                WarehousePackage.registration_cancelled_at.is_(None),
                ~WarehousePackage.id.in_(closed_work_package_ids(db)),
                ~WarehousePackage.id.in_(finished_package_ids(db)))
        .order_by(WarehouseQcUrgentFlag.marked_at, WarehouseQcUrgentFlag.id)
        .first()
    )
    if hit is None:
        return None
    flag, pkg = hit
    return {
        "package_id": pkg.id,
        "logistics_no": pkg.logistics_no,
        "staging_location": pkg.staging_location,
        "reason": flag.reason,
        "marked_by_name": flag.marked_by_name,
        "marked_at": _iso(flag.marked_at),
    }


def _public_unstarted_pool(db: Session, picked_ids, *, retain_ids, mine_ids, active_scope=None):
    """按实际公共记录补足窗口；固定 ID 游标不受齐货时间补写影响。"""
    selected, readiness, cursor = [], {}, None
    while len(selected) <= MAX_POOL:
        query = db.query(WarehouseQcUnit).filter(
            WarehouseQcUnit.qc_started_at.is_(None),
            WarehouseQcUnit.status.in_(OPEN_STATUSES),
            WarehouseQcUnit.id.in_(picked_ids))
        if active_scope is not None:
            query = query.filter(active_scope)
        if cursor is not None:
            query = query.filter(WarehouseQcUnit.id < cursor)
        batch = query.order_by(WarehouseQcUnit.id.desc()).limit(MAX_POOL).all()
        if not batch:
            break
        cursor = batch[-1].id
        batch_ready = batch_readiness(db, batch)
        for unit in batch:
            ready = batch_ready[unit.id]
            known_picker = any(row.picked_at is not None and row.picked_by is not None
                               and row.picked_by > 0 for row in ready.get("rows") or [])
            public = (unit.status == HELD_STATUS or ready.get("ready") is not True
                      or (not known_picker and unit.id not in mine_ids))
            if public:
                selected.append(unit)
            if public or unit.id in retain_ids:
                readiness[unit.id] = ready
            if len(selected) > MAX_POOL:
                break
        
        
        db.flush()
        if len(batch) < MAX_POOL or len(selected) > MAX_POOL:
            break
    return selected[:MAX_POOL], readiness, max(0, len(selected) - MAX_POOL)


def home(db: Session, user) -> Dict[str, Any]:
    """台面一次给全(批次 F,计划 §二)。分组与各自为什么单独一条查询见模块 docstring。

    返回:
      callout         点名条,至多一条(人工加急、还在架上)或 None
      mine            我的待处理:运营驳回(待修改,排最前)+ 已开工没交的(质检中)
      can_start       我的待开始:本人取件、未开工且子件到齐的组合品
      not_started     我的待开始:本人取件、未开工的独立品
      unassigned      公共池:未记取件账号的历史可做货，不能按姓名自动认领
      bench           公共池:补登记在「质检台」、还没开始的箱子
      waiting_others  我的 · 待他方处理:待运营确认 + 挂起(行上 wait_hours 是等了多久)
      waiting         全局 · 等货池:取了件、缺件 / 无法判定 / 挂起(没开工的);
                      缺件的与挂起的带 kids(各子件的预检状态)
      to_board        全部人 · 待上板:质检完成、还没上过板
      boards          装载中的板(「去收板」用第一块)
      counts          各组的数 + 截断标志 + 架上两个数

    (旧台面「货架 · 看全部」的 `to_pick_all` 参数已随货架列表一起删掉:架上现在只报数。)
    """
    from sqlalchemy import func, or_

    from purchase_warehouse.receiving.models import WarehousePackage

    from . import trace as qc_trace
    from . import service as qc_service
    from .quantity_operations import closed_work_unit_ids, closed_work_package_ids
    active_scope = ~WarehouseQcUnit.id.in_(closed_work_unit_ids(db))
    active_package = ~WarehousePackage.id.in_(closed_work_package_ids(db))

    uid = getattr(user, "id", None)
    if uid is not None and uid <= 0:
        uid = None

    def _by_me():
        
        
        
        return or_(WarehouseQcUnit.qc_started_by == uid,
                   WarehouseQcUnit.submitted_by_id == uid)

    
    
    mine_rows: List[WarehouseQcUnit] = []
    awaiting_units: List[WarehouseQcUnit] = []
    held_units: List[WarehouseQcUnit] = []
    if uid is not None:
        
        mine_rows = (
            db.query(WarehouseQcUnit)
            .filter(active_scope, _by_me(), WarehouseQcUnit.status.in_(ACTIVE_STATUSES))
            .order_by(WarehouseQcUnit.qc_started_at.desc())
            
            .limit(MAX_MINE + 1)
            .all()
        )
        
        awaiting_units = (
            db.query(WarehouseQcUnit)
            .filter(active_scope, _by_me(), WarehouseQcUnit.status == AWAITING_STATUS)
            .order_by(WarehouseQcUnit.qc_at.desc())
            .limit(MAX_AWAITING)
            .all()
        )
        
        held_units = (
            db.query(WarehouseQcUnit)
            .filter(active_scope, _by_me(), WarehouseQcUnit.status == HELD_STATUS)
            .order_by(WarehouseQcUnit.qc_started_at.desc())
            .limit(MAX_HELD)
            .all()
        )
    mine_hidden = max(0, len(mine_rows) - MAX_MINE)
    mine_units = mine_rows[:MAX_MINE]

    
    board_rows = (
        db.query(WarehouseQcUnit)
        .filter(active_scope, WarehouseQcUnit.status == DONE_STATUS,
                or_(WarehouseQcUnit.board_no.is_(None),
                    WarehouseQcUnit.board_no == ""),
                
                
                
                
                
                
                
                
                
                WarehouseQcUnit.board_loaded_at.is_(None))
        
        
        
        
        .order_by(WarehouseQcUnit.qc_at, WarehouseQcUnit.id)
        .limit(MAX_DONE + 1)                  
        .all()
    )
    to_board_hidden = max(0, len(board_rows) - MAX_DONE)
    board_units = board_rows[:MAX_DONE]

    
    mine_ready_rows: List[WarehouseQcUnit] = []
    if uid is not None:
        my_picked_ids = (
            db.query(WarehouseQcItem.unit_id)
            .filter(WarehouseQcItem.picked_at.isnot(None),
                    WarehouseQcItem.picked_by == uid,
                    WarehouseQcItem.unit_id.isnot(None))
            .scalar_subquery()
        )
        mine_ready_rows = (
            db.query(WarehouseQcUnit)
            .filter(active_scope, WarehouseQcUnit.qc_started_at.is_(None),
                    WarehouseQcUnit.status.in_(OPEN_STATUSES),
                    WarehouseQcUnit.id.in_(my_picked_ids))
            .order_by(WarehouseQcUnit.children_ready_at.desc(), WarehouseQcUnit.id.desc())
            .limit(MAX_MINE_READY + 1)
            .all()
        )
    mine_ready_hidden = max(0, len(mine_ready_rows) - MAX_MINE_READY)
    mine_ready_units = mine_ready_rows[:MAX_MINE_READY]

    
    
    
    
    
    picked_ids = (
        db.query(WarehouseQcItem.unit_id)
        .filter(or_(WarehouseQcItem.picked_at.isnot(None),
                    (WarehouseQcItem.quantity_segment > 0)
                    & WarehouseQcItem.arrival_fact_id.isnot(None)),
                WarehouseQcItem.unit_id.isnot(None))
        .scalar_subquery()
    )
    mine_ids = {u.id for u in mine_units}
    retain_ids = {u.id for u in (
        list(mine_ready_units) + list(mine_units) + list(held_units))}
    pool_units, public_readiness, pool_hidden = _public_unstarted_pool(
        db, picked_ids, retain_ids=retain_ids, mine_ids=mine_ids, active_scope=active_scope)

    
    
    
    shown_ids = list(dict.fromkeys(u.id for u in (
        list(mine_units) + list(awaiting_units) + list(held_units)
        + list(board_units) + list(pool_units) + list(mine_ready_units))))
    first_pick: Dict[int, WarehouseQcItem] = {}
    my_pick: Dict[int, WarehouseQcItem] = {}
    known_pickers: Dict[int, set] = {}
    pkgs_by_unit: Dict[int, set] = {}
    if shown_ids:
        for r in (db.query(WarehouseQcItem)
                  .filter(WarehouseQcItem.unit_id.in_(shown_ids),
                          WarehouseQcItem.picked_at.isnot(None))
                  .order_by(WarehouseQcItem.picked_at)
                  .all()):
            first_pick.setdefault(r.unit_id, r)
            if r.picked_by is not None and r.picked_by > 0:
                known_pickers.setdefault(r.unit_id, set()).add(r.picked_by)
                if uid is not None and r.picked_by == uid:
                    my_pick.setdefault(r.unit_id, r)
            if r.package_id:
                pkgs_by_unit.setdefault(r.unit_id, set()).add(r.package_id)

    readiness_units = {u.id: u for u in (
        list(pool_units) + list(mine_ready_units) + list(mine_units) + list(held_units))}
    ready_map = public_readiness
    missing_readiness = [u for u in readiness_units.values() if u.id not in ready_map]
    if missing_readiness:
        ready_map.update(batch_readiness(db, missing_readiness))
    db.flush()                                

    def _row(u, *, personal_pick=False):
        picked = (my_pick if personal_pick else first_pick).get(u.id)
        result = _unit_row(u, ready_map.get(u.id, {}), picked=picked)
        if u.id in ready_map:
            result.update(qc_service.arrival_scope.info(db, u, ready_map[u.id].get("rows", [])))
        return result

    
    mine = [_row(u) for u in mine_units]
    mine.sort(key=lambda x: (x["status"] != REJECTED_STATUS, x["qc_started_at"] or ""))

    
    held_exc = _held_exceptions(db, held_units, ready_map)
    waiting_others = []
    for u in awaiting_units:
        row = _row(u)
        row["wait_hours"] = row["awaiting_hours"]
        waiting_others.append(row)
    for u in held_units:
        row = _row(u)
        exc = held_exc.get(u.id)
        
        row["held_owner"] = getattr(exc, "owner_name", None)
        row["held_hours"] = _hours_since(getattr(exc, "reported_at", None))
        row["wait_hours"] = row["held_hours"]
        waiting_others.append(row)
    
    waiting_others.sort(key=lambda x: -(x["wait_hours"] or 0))

    
    urgent = qc_trace.urgent_queue(db, limit=URGENT_LIMIT)
    urgent_by_pkg = {i["package_id"]: i for i in urgent.get("items", [])}

    can_start, not_started, unassigned, waiting = [], [], [], []
    waiting_unchecked = 0

    def _pool_row(u, *, personal_pick=False):
        row = _row(u, personal_pick=personal_pick)
        
        hits = [urgent_by_pkg[p] for p in (pkgs_by_unit.get(u.id) or ())
                if p in urgent_by_pkg]
        row["urgent"] = bool(hits)
        row["urgent_source"] = hits[0].get("source") if hits else None
        row["urgent_reason"] = hits[0].get("reason") if hits else None
        
        
        
        p0 = (my_pick if personal_pick else first_pick).get(u.id)
        row["pool_hours"] = (
            row["waiting_hours"] if row["waiting_hours"] is not None
            else _hours_since(p0.picked_at if p0 is not None else None))
        return row

    for u in mine_ready_units:
        row = _pool_row(u, personal_pick=True)
        if row["ready"] is True and u.status != HELD_STATUS and u.id not in mine_ids:
            (can_start if u.kind == "combo" else not_started).append(row)

    for u in pool_units:
        r = ready_map.get(u.id, {})
        row = _pool_row(u)
        
        
        
        
        held = u.status == HELD_STATUS
        if row["ready"] is True and not held:
            
            
            if not known_pickers.get(u.id) and u.id not in mine_ids:
                unassigned.append(row)
            continue
        
        
        row["kids"] = ([_kid(x) for x in sorted(r.get("rows") or [], key=lambda x: x.id)]
                       if row["ready"] is False or held else [])
        waiting_unchecked += sum(1 for k in row["kids"] if not k["precheck_at"])
        waiting.append(row)
    
    for lst in (can_start, not_started, unassigned):
        lst.sort(key=lambda x: (not x["urgent"], -(x["pool_hours"] or 0)))
    
    waiting.sort(key=lambda x: (x["ready"] is not False, -(x["pool_hours"] or 0)))

    
    to_board = [_row(u) for u in board_units]
    
    
    to_board.sort(key=lambda x: (x["lingxing_state"] != "failed", x["qc_at"] or ""))

    
    from .termination import finished_package_ids

    unfinished_package = ~WarehousePackage.id.in_(finished_package_ids(db))
    at_bench = func.coalesce(func.trim(WarehousePackage.staging_location), "")
    bench_rows = (
        db.query(WarehousePackage)
        .filter(WarehousePackage.status == "已签收", WarehousePackage.registration_cancelled_at.is_(None),
                active_package, at_bench == AT_BENCH_LOCATION,
                unfinished_package)
        .order_by(WarehousePackage.received_at)
        .limit(MAX_BENCH + 1)
        .all()
    )
    bench_hidden = max(0, len(bench_rows) - MAX_BENCH)
    bench = []
    for p in bench_rows[:MAX_BENCH]:
        u = urgent_by_pkg.get(p.id)
        bench.append({
            "package_id": p.id,
            "logistics_no": p.logistics_no,
            "staging_location": p.staging_location,
            "company": p.company,
            "received_at": _iso(p.received_at),
            "received_by_name": p.received_by_name,
            "waited_hours": _hours_since(p.received_at),
            "urgent": bool(u),
            "urgent_source": (u or {}).get("source"),
            "urgent_reason": (u or {}).get("reason"),
        })
    
    
    shelf = (db.query(func.count(WarehousePackage.id))
             .filter(WarehousePackage.status == "已签收", WarehousePackage.registration_cancelled_at.is_(None),
                     active_package, at_bench != AT_BENCH_LOCATION,
                     unfinished_package))
    shelf_total = shelf.scalar() or 0
    shelf_stale = (shelf.filter(WarehousePackage.received_at
                                <= datetime.now() - timedelta(hours=STALE_HOURS))
                   .scalar() or 0)

    po_urgency_error = False
    try:
        with db.begin_nested():
            from purchase_warehouse.urgency.service import status as urgency_status

            groups = (mine, can_start, not_started, unassigned, waiting_others, waiting, to_board)
            ids = {row["unit_id"] for group in groups for row in group}
            marks = urgency_status(db, unit_ids=list(ids),
                                   package_ids=[row["package_id"] for row in bench])
            for group in groups:
                for row in group:
                    row["po_urgency"] = marks["units"].get(row["unit_id"], [])
            for row in bench:
                row["po_urgency"] = marks["packages"].get(row["package_id"], [])
    except Exception:
        import logging

        logging.getLogger(__name__).exception("po_urgency.qc_home.read_failed")
        po_urgency_error = True

    from .quantity_operations import remaining_work
    return {
        "remaining_work": remaining_work(db),
        "po_urgency_error": po_urgency_error,
        "callout": _callout(db),
        
        "mine": mine,
        "can_start": can_start,
        "not_started": not_started,
        "unassigned": unassigned,
        "bench": bench,
        
        "waiting_others": waiting_others,
        "waiting": waiting,
        "to_board": to_board,
        
        "boards": list_loading_boards(db, MAX_BOARDS),
        "counts": {
            
            
            
            "mine": len(mine),
            "mine_hidden": mine_hidden,
            "can_start": len(can_start),
            "not_started": len(not_started),
            "mine_ready_hidden": mine_ready_hidden,
            "unassigned": len(unassigned),
            "pool_hidden": pool_hidden,
            "bench": len(bench),
            "bench_hidden": bench_hidden,
            "waiting_others": len(waiting_others),
            
            "waiting_others_max_hours": max([x["wait_hours"] or 0 for x in waiting_others],
                                            default=0),
            "waiting": len(waiting),
            
            "waiting_unchecked": waiting_unchecked,
            "to_board": len(to_board),
            "to_board_hidden": to_board_hidden,
            
            "shelf_total": shelf_total,
            "shelf_stale": shelf_stale,
        },
        "urgent_after_hours": urgent.get("urgent_after_hours"),
    }


def list_loading_boards(db: Session, limit: int = MAX_BOARDS):
    """装载中的板 + 各自件数 —— 台面「待上板」抽屉里「去收板 · 板号」用第一块。

    与 `service.list_loading_boards` 同一份实现,这里只是转调,避免 home 反向
    依赖 service 的导入顺序(service 已经 import 了 home 的 batch_readiness)。
    """
    from . import service as qc_service

    return qc_service.list_loading_boards(db, limit)
