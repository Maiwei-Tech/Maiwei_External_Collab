"""采购仓库流程 —— 业务逻辑层。

§8.3:把 source.py 查回的 SKU 级源行组织成 `采购单 → 物流单 → SKU 明细` 分组,
并**跨库**补充「该采购子项在 PG flow_nodes 里是否已有节点记录」(收货/质检/入库…)。
跨库合并只能在应用层做(MySQL 源 + PG 节点不能同 SQL join)。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy.orm import Session

from .models import PurchaseWarehouseFlowNode
from . import source


_ITEM_FIELDS = (
    "source_row_id", "order_sn", "custom_order_sn", "purchase_order_id", "purchase_order_sn",
    "item_id", "product_id", "product_name", "sku", "fnsku", "msku",
    "supplier_id", "supplier_name", "warehouse_id", "warehouse_name",
    "logistics_company", "logistics_order_no", "pol_id",
    "quantity_expected", "quantity_receive", "quantity_real", "quantity_entry",
    "expect_arrive_time",
)


def fetch_existing_node_map(
    db: Session, item_ids: Iterable[int]
) -> Dict[int, List[Dict[str, Any]]]:
    """查 PG flow_nodes 里这些 **item_id** 已有的当前节点。

    返回 {item_id: [{node_code, node_status, attempt_no, arrival_status}, ...]}。
    **身份键用 item_id(领星采购明细行 id),不用 source_row_id(=caigoudan.id):后者每 4h
    全量同步会重排,同步后同一采购行 id 变化 → 用它匹配会漏掉旧节点、导致重复收货。**
    表为空则返回空 dict。
    """
    ids = [int(i) for i in item_ids if i is not None]
    if not ids:
        return {}
    rows = (
        db.query(
            PurchaseWarehouseFlowNode.item_id,
            PurchaseWarehouseFlowNode.node_code,
            PurchaseWarehouseFlowNode.node_status,
            PurchaseWarehouseFlowNode.attempt_no,
            PurchaseWarehouseFlowNode.extra_json,
        )
        .filter(
            PurchaseWarehouseFlowNode.item_id.in_(ids),
            PurchaseWarehouseFlowNode.is_current.is_(True),
        )
        .all()
    )
    out: Dict[int, List[Dict[str, Any]]] = {}
    for iid, code, status, attempt, extra in rows:
        arr = extra.get("purchase_arrival_status") if isinstance(extra, dict) else None
        out.setdefault(int(iid), []).append(
            {"node_code": code, "node_status": status, "attempt_no": attempt, "arrival_status": arr}
        )
    return out


def fetch_sku_images(skus: Iterable[str]) -> Dict[str, str]:
    """按 SKU 批量取主图 URL(复用 listing 产品详情查询,同 mwkj 库)。

    返回 {sku: image_url}。失败 / 无 listing 模块 → 返回 {},**绝不影响扫码主流程**。
    listing 批量查询限 80 个 SKU/次(见 fetch_product_details_batch)。
    """
    uniq = [s for s in {(str(x) or "").strip() for x in skus if x} if s][:80]
    if not uniq:
        return {}
    try:
        from listing.db import get_db_engine
        from listing.queries import fetch_product_details_batch
        detail = fetch_product_details_batch(get_db_engine(), uniq)
    except Exception:
        return {}
    out: Dict[str, str] = {}
    for sku, d in (detail or {}).items():
        if not isinstance(d, dict):
            continue
        url = (d.get("mysql_pic_url") or d.get("fs_image_link") or "").strip()
        if url:
            out[str(sku)] = url
    return out


def fetch_sku_meta(skus: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """按 SKU 批量取 {主图, 开发员, 采购员}(**一次** listing 产品详情查,同 fetch_sku_images 数据源)。

    返回 {sku: {"image", "developer", "purchaser"}}。开发员=`mysql_product_developer`(master/
    productList 兜底)、采购员=`mysql_cg_opt_username`。失败/无模块 → {},**绝不影响扫码主流程**。
    """
    uniq = [s for s in {(str(x) or "").strip() for x in skus if x} if s][:80]
    if not uniq:
        return {}
    try:
        from listing.db import get_db_engine
        from listing.queries import fetch_product_details_batch
        detail = fetch_product_details_batch(get_db_engine(), uniq)
    except Exception:
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for sku, d in (detail or {}).items():
        if not isinstance(d, dict):
            continue
        img = (d.get("mysql_pic_url") or d.get("fs_image_link") or "").strip()
        dev = (d.get("mysql_product_developer") or d.get("fs_developer") or "").strip()
        pur = (d.get("mysql_cg_opt_username") or "").strip()
        out[str(sku)] = {"image": img or None, "developer": dev or None, "purchaser": pur or None}
    return out


def _to_item(row: Dict[str, Any], node_map: Optional[Dict[int, List[Dict[str, Any]]]],
             sku_images: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    item = {k: row.get(k) for k in _ITEM_FIELDS}
    
    if node_map is not None:
        iid = row.get("item_id")
        item["existing_nodes"] = node_map.get(int(iid), []) if iid is not None else []
    item["main_image"] = (sku_images or {}).get((row.get("sku") or "").strip()) or None
    return item


def group_by_logistics(
    logistics_order_no: str, rows: List[Dict[str, Any]], node_map: Dict[int, List[Dict[str, Any]]],
    sku_images: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """物流单固定,按采购单分组:logistics → purchase_orders[] → items[]。"""
    orders: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        key = r.get("order_sn") or ""
        po = orders.setdefault(key, {
            "order_sn": r.get("order_sn"),
            "custom_order_sn": r.get("custom_order_sn"),
            "purchase_order_sn": r.get("purchase_order_sn"),
            "supplier_id": r.get("supplier_id"),
            "supplier_name": r.get("supplier_name"),
            "warehouse_id": r.get("warehouse_id"),
            "warehouse_name": r.get("warehouse_name"),
            "items": [],
        })
        po["items"].append(_to_item(r, node_map, sku_images))
    purchase_orders = list(orders.values())
    return {
        "logistics_order_no": logistics_order_no,
        "purchase_orders": purchase_orders,
        "order_count": len(purchase_orders),
        "item_count": sum(len(po["items"]) for po in purchase_orders),
    }


def group_search(
    rows: List[Dict[str, Any]], node_map: Dict[int, List[Dict[str, Any]]],
    sku_images: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """通用三级分组:purchase_orders[] → logistics_orders[] → items[](对齐文档结构)。"""
    orders: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        okey = r.get("order_sn") or ""
        po = orders.setdefault(okey, {
            "order_sn": r.get("order_sn"),
            "custom_order_sn": r.get("custom_order_sn"),
            "purchase_order_sn": r.get("purchase_order_sn"),
            "supplier_id": r.get("supplier_id"),
            "supplier_name": r.get("supplier_name"),
            "logistics_orders": {},
        })
        lkey = r.get("logistics_order_no") or ""
        lo = po["logistics_orders"].setdefault(lkey, {
            "logistics_order_no": r.get("logistics_order_no"),
            "logistics_company": r.get("logistics_company"),
            "items": [],
        })
        lo["items"].append(_to_item(r, node_map, sku_images))
    result: List[Dict[str, Any]] = []
    for po in orders.values():
        po["logistics_orders"] = list(po["logistics_orders"].values())
        result.append(po)
    return {
        "purchase_orders": result,
        "order_count": len(result),
        "item_count": sum(len(lo["items"]) for po in result for lo in po["logistics_orders"]),
    }


def sku_options(
    rows: List[Dict[str, Any]], node_map: Dict[int, List[Dict[str, Any]]],
    sku_images: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """多采购单 / 多 SKU 包裹的可选 SKU 扁平列表。"""
    return [_to_item(r, node_map, sku_images) for r in rows]




def _operator(user) -> tuple:
    """从当前登录用户取 (id, 显示名) 快照。"""
    name = getattr(user, "full_name", None) or getattr(user, "username", None)
    return getattr(user, "id", None), name


ARRIVAL_STATUS_TEXT = {
    "all_arrived": "已全部到货",
    "partial_arrived": "部分到货",
    "damaged_arrived": "破损到货",
    "damaged_partial_arrived": "破损部分到货",
}


def _receive_extra(req) -> Dict[str, Any]:
    """收货节点 extra_json:到货状态/件数/破损标记(方案 §4.3)。"""
    extra: Dict[str, Any] = {}
    if req.arrival_status:
        extra["purchase_arrival_status"] = req.arrival_status
        extra["arrival_status_text"] = req.arrival_status_text or ARRIVAL_STATUS_TEXT.get(req.arrival_status)
    if req.received_package_count is not None:
        extra["received_package_count"] = req.received_package_count
    if req.expected_package_count is not None:
        extra["expected_package_count"] = req.expected_package_count
    extra["is_damaged"] = bool(req.is_damaged) or "damaged" in (req.arrival_status or "")
    if req.attachments:
        extra["damage_photo_count"] = len(req.attachments)
    return extra



_COMPLETE_ARRIVAL = {"all_arrived", "damaged_arrived"}


def _node_arrival_status(n: PurchaseWarehouseFlowNode) -> Optional[str]:
    extra = n.extra_json if isinstance(n.extra_json, dict) else {}
    return extra.get("purchase_arrival_status")


def _current_receive_by_order(db: Session, logistics_order_no: str) -> Dict[str, List[PurchaseWarehouseFlowNode]]:
    """{order_sn: [该物流单当前 receive 节点...]} —— 收货防重**锚在 logistics_order_no(真实快递单号,
    永不变)+ 采购单**,只查 flow_nodes,**不碰 caigoudan**、不依赖 caigoudan.id/item_id。"""
    no = (logistics_order_no or "").strip()
    if not no:
        return {}
    rows = (db.query(PurchaseWarehouseFlowNode)
            .filter(PurchaseWarehouseFlowNode.logistics_order_no == no,
                    PurchaseWarehouseFlowNode.node_code == "receive",
                    PurchaseWarehouseFlowNode.is_current.is_(True))
            .all())
    out: Dict[str, List[PurchaseWarehouseFlowNode]] = {}
    for n in rows:
        out.setdefault(n.order_sn or "", []).append(n)
    return out


def fetch_receive_status(db: Session, logistics_order_no: str) -> Dict[str, Any]:
    """扫码时按 **logistics_order_no** 判该快递单当前收货状态(防重主闸,纯 flow_nodes)。

    到货状态按采购单粒度(方案 §3.1:同一采购单以最新一次有效收货记录为准):
    - `received`：该单已有收货节点;
    - `complete`：**每个**采购单最新收货都已「全部/破损到货」→ 前端直接拦、后端拒收;
    - `partial`：还有采购单没收完 → 允许继续补收。
    """
    by_order = _current_receive_by_order(db, logistics_order_no)
    if not by_order:
        return {"received": False, "complete": False, "partial": False, "orders": {}}
    orders: Dict[str, Optional[str]] = {}
    complete_all = True
    for osn, nodes in by_order.items():
        latest = max(nodes, key=lambda n: n.id)  
        st = _node_arrival_status(latest)
        orders[osn] = st
        if st not in _COMPLETE_ARRIVAL:
            complete_all = False
    return {"received": True, "complete": complete_all,
            "partial": not complete_all, "orders": orders}


def create_receive_nodes(db: Session, req, user):
    """按收货登记写 receive 节点,防重**锚在 logistics_order_no + 采购单**(纯 flow_nodes,不碰 caigoudan)。

    按采购单(order_sn)分组处理本次提交:
    - 该采购单最新收货已「全部/破损到货」→ **整组跳过**(不可重复收货),计入 skipped;
    - 未收完(部分到货 / 无记录)→ 把该采购单旧 current 收货节点 `is_current=false`、新节点 `attempt_no+1` 覆盖补收。

    到货状态/件数/破损标记存 extra_json;破损照片 URL 存 attachments_json;自动记录收货人。
    `source_row_id`/`item_id` 仅作源快照写入,不再当防重键。只 add + flush,**不 commit**(事务由 router 控制)。
    返回 `(created, skipped)`,skipped=[{item_id, sku, order_sn, reason}]。
    """
    uid, name = _operator(user)
    now = datetime.now()
    extra = _receive_extra(req)
    attachments = [a.model_dump() for a in (req.attachments or [])]
    partial_or_damaged = bool(req.arrival_status) and req.arrival_status != "all_arrived"
    created: List[PurchaseWarehouseFlowNode] = []
    skipped: List[Dict[str, Any]] = []
    if not req.items:
        return created, skipped

    existing = _current_receive_by_order(db, req.logistics_order_no)
    
    by_order: Dict[str, list] = {}
    for it in req.items:
        by_order.setdefault(it.order_sn or "", []).append(it)

    for osn, items in by_order.items():
        prevs = existing.get(osn, [])
        if any(_node_arrival_status(p) in _COMPLETE_ARRIVAL for p in prevs):
            for it in items:
                skipped.append({"item_id": it.item_id, "sku": it.sku,
                                "order_sn": osn, "reason": "already_received"})
            continue
        attempt = 1
        for p in prevs:  
            p.is_current = False
            attempt = max(attempt, (p.attempt_no or 1) + 1)
        for it in items:
            qty = req.quantities.get(it.source_row_id) if req.quantities else None
            if qty is None:
                qty = it.quantity_expected
            qexc = max(0, (it.quantity_expected or 0) - (qty or 0)) if partial_or_damaged else 0
            created.append(PurchaseWarehouseFlowNode(
                source_table="caigoudan",
                source_row_id=it.source_row_id,
                order_sn=it.order_sn,
                custom_order_sn=it.custom_order_sn,
                purchase_order_id=it.purchase_order_id,
                purchase_order_sn=it.purchase_order_sn,
                item_id=it.item_id,
                product_id=it.product_id,
                product_name=it.product_name,
                sku=it.sku,
                fnsku=it.fnsku,
                msku=it.msku,
                supplier_id=it.supplier_id,
                supplier_name=it.supplier_name,
                warehouse_id=it.warehouse_id,
                warehouse_name=it.warehouse_name,
                logistics_company=it.logistics_company or req.logistics_company,
                logistics_order_no=it.logistics_order_no or req.logistics_order_no,
                node_code="receive", node_name="收货登记", node_status="done",
                attempt_no=attempt, is_current=True,
                quantity_expected=it.quantity_expected, quantity_actual=qty, quantity_exception=qexc,
                remark=req.remark,
                attachments_json=list(attachments),
                handler_user_id=uid, handler_name=name,
                started_at=now, completed_at=now,
                created_by=uid, created_by_name=name,
                updated_by=uid, updated_by_name=name,
                extra_json=dict(extra),
            ))

    for n in created:
        db.add(n)
    db.flush()  
    return created, skipped


def node_public(n: PurchaseWarehouseFlowNode) -> Dict[str, Any]:
    """节点对外序列化(时间线 / 列表用)。"""
    return {
        "id": n.id, "source_row_id": n.source_row_id, "order_sn": n.order_sn,
        "purchase_order_sn": n.purchase_order_sn, "sku": n.sku, "product_name": n.product_name,
        "supplier_name": n.supplier_name, "warehouse_name": n.warehouse_name,
        "logistics_order_no": n.logistics_order_no,
        "node_code": n.node_code, "node_name": n.node_name, "node_status": n.node_status,
        "attempt_no": n.attempt_no, "is_current": n.is_current,
        "quantity_expected": n.quantity_expected, "quantity_actual": n.quantity_actual,
        "quantity_exception": n.quantity_exception, "shelf_code": n.shelf_code,
        "exception_type": n.exception_type, "exception_detail": n.exception_detail,
        "remark": n.remark, "handler_name": n.handler_name, "handler_user_id": n.handler_user_id,
        "started_at": n.started_at, "completed_at": n.completed_at, "created_at": n.created_at,
        "attachments": n.attachments_json or [], "extra": n.extra_json or {},
    }


def fetch_timeline_by_source_row(db: Session, source_row_id: int) -> List[Dict[str, Any]]:
    nodes = (
        db.query(PurchaseWarehouseFlowNode)
        .filter(PurchaseWarehouseFlowNode.source_row_id == source_row_id)
        .order_by(PurchaseWarehouseFlowNode.created_at, PurchaseWarehouseFlowNode.id)
        .all()
    )
    return [node_public(n) for n in nodes]


def fetch_timeline_by_item_id(db: Session, item_id: int) -> List[Dict[str, Any]]:
    """单个采购明细行(**稳定键 `item_id`**)的节点时间线 —— 异常详情主时间线用。

    含被下线的历史节点(**不过滤 `is_current`**,配 `attempt_no` 看第几次返工);按
    `(created_at, id)` 排序。相比 `source_row_id`(=caigoudan.id,4h 全量同步会重排),
    `item_id` 跨同步稳定,**不会把"部分收货→跨同步→补收"的历史拆开**。
    """
    nodes = (
        db.query(PurchaseWarehouseFlowNode)
        .filter(PurchaseWarehouseFlowNode.item_id == item_id)
        .order_by(PurchaseWarehouseFlowNode.created_at, PurchaseWarehouseFlowNode.id)
        .all()
    )
    return [node_public(n) for n in nodes]


def fetch_timeline_by_logistics(db: Session, logistics_order_no: str) -> List[Dict[str, Any]]:
    nodes = (
        db.query(PurchaseWarehouseFlowNode)
        .filter(PurchaseWarehouseFlowNode.logistics_order_no == logistics_order_no)
        .order_by(
            PurchaseWarehouseFlowNode.order_sn,
            PurchaseWarehouseFlowNode.sku,
            PurchaseWarehouseFlowNode.attempt_no,
            PurchaseWarehouseFlowNode.created_at,
        )
        .all()
    )
    return [node_public(n) for n in nodes]




def fetch_qc_scan(db: Session, logistics_order_no: str) -> Dict[str, Any]:
    """扫物流单 → 该运单**已收货**的 SKU + 质检状态(按采购单分组)。

    数据取 receive 节点快照(先收后检);按 source_row_id 去重(取最新);
    每项标 qc_status: pending(待质检)/done/exception。received=False → 该运单还没收货。
    """
    no = (logistics_order_no or "").strip()
    if not no:
        return {"scannable": False, "received": False, "logistics_order_no": no,
                "purchase_orders": [], "pending_count": 0, "item_count": 0}
    recv = (db.query(PurchaseWarehouseFlowNode)
            .filter(PurchaseWarehouseFlowNode.logistics_order_no == no,
                    PurchaseWarehouseFlowNode.node_code == "receive",
                    PurchaseWarehouseFlowNode.is_current.is_(True))
            .order_by(PurchaseWarehouseFlowNode.id.desc()).all())
    if not recv:
        return {"scannable": True, "received": False, "logistics_order_no": no,
                "purchase_orders": [], "pending_count": 0, "item_count": 0}
    seen, item_nodes = set(), []
    for n in recv:  
        if n.item_id in seen:
            continue
        seen.add(n.item_id)
        item_nodes.append(n)
    item_ids = [n.item_id for n in item_nodes if n.item_id is not None]
    qc = (db.query(PurchaseWarehouseFlowNode)
          .filter(PurchaseWarehouseFlowNode.item_id.in_(item_ids),
                  PurchaseWarehouseFlowNode.node_code == "qc",
                  PurchaseWarehouseFlowNode.is_current.is_(True)).all()) if item_ids else []
    qc_by = {q.item_id: q for q in qc}
    meta = fetch_sku_meta([n.sku for n in item_nodes])
    orders: Dict[str, Dict[str, Any]] = {}
    pending = 0
    for n in item_nodes:
        q = qc_by.get(n.item_id)
        qc_status = q.node_status if q else "pending"
        if qc_status == "pending":
            pending += 1
        m = meta.get((n.sku or "").strip()) or {}
        po = orders.setdefault(n.order_sn or "", {
            "order_sn": n.order_sn, "purchase_order_sn": n.purchase_order_sn,
            "supplier_name": n.supplier_name, "purchaser": None, "items": []})
        if not po["purchaser"] and m.get("purchaser"):  
            po["purchaser"] = m.get("purchaser")
        qe = q.extra_json if (q and isinstance(q.extra_json, dict)) else {}
        lingxing = qe.get("lingxing")
        
        qc_detail = None
        if q:
            qc_detail = {
                "node_status": q.node_status, "attempt_no": q.attempt_no,
                "quantity_actual": q.quantity_actual, "quantity_exception": q.quantity_exception,
                "length_cm": qe.get("length_cm"), "width_cm": qe.get("width_cm"),
                "height_cm": qe.get("height_cm"), "weight_g": qe.get("weight_g"),
                "remark": q.remark, "size_remark": q.size_remark,
                "exception_type": q.exception_type, "exception_detail": q.exception_detail,
                "attachments": [a.get("url") for a in (q.attachments_json or [])
                                if isinstance(a, dict) and a.get("url")],
            }
        po["items"].append({
            "receive_node_id": n.id,   
            "qc_node_id": q.id if q else None,   
            "item_id": n.item_id,
            "source_row_id": n.source_row_id, "sku": n.sku, "product_name": n.product_name,
            "fnsku": n.fnsku, "order_sn": n.order_sn, "purchase_order_sn": n.purchase_order_sn,
            "supplier_name": n.supplier_name, "warehouse_name": n.warehouse_name,
            "received_qty": n.quantity_actual, "quantity_expected": n.quantity_expected,
            "qc_status": qc_status, "lingxing": lingxing, "qc_detail": qc_detail,
            "main_image": m.get("image"),
            "developer": m.get("developer"),
        })
    purchase_orders = list(orders.values())
    
    missing = [po["order_sn"] for po in purchase_orders if not po.get("purchaser") and po.get("order_sn")]
    if missing:
        pur_map = source.fetch_purchasers_by_orders(missing)
        for po in purchase_orders:
            if not po.get("purchaser"):
                po["purchaser"] = pur_map.get(po.get("order_sn"))
    return {"scannable": True, "received": True, "logistics_order_no": no,
            "purchase_orders": purchase_orders, "pending_count": pending,
            "item_count": len(item_nodes)}


_EXC_STATUSES = ["exception", "reworked"]
_EXC_NODE_CODES = ["qc", "assembly_pack"]
_STATUS_CLOSE_REVIEW = "待关闭复核"   
_STATUS_CLOSED = "已关闭"            


def _derive_resolution(node) -> str:
    """未处理过的异常的派生初始处理状态(申请关闭前若无显式状态,用它当 prev)。"""
    return "待返工重检" if node.node_status == "reworked" else "待采购确认"


def _resolve_portal_user_ids(db: Session, names: Iterable[str]) -> List[int]:
    """员工姓名 → 门户 users.id(按 full_name / username 精确匹配)。查不到的忽略。"""
    uniq = [n for n in {(str(x) or "").strip() for x in names if x} if n]
    if not uniq:
        return []
    from auth.models import User
    rows = (db.query(User.id)
            .filter((User.full_name.in_(uniq)) | (User.username.in_(uniq)))
            .all())
    return [r[0] for r in rows]


def _resolve_qc_people(node) -> tuple:
    """质检节点 → (开发员, 采购员) 姓名。开发员取 product master;采购员取 caigoudan.opt_realname。

    只读、失败静默(不拖垮质检)。仅用于异常通知/异常列表展示。
    """
    developer = purchaser = None
    try:
        m = fetch_sku_meta([node.sku]).get((node.sku or "").strip()) or {}
        developer, purchaser = m.get("developer"), m.get("purchaser")
    except Exception:
        pass
    if not purchaser and node.order_sn:
        try:
            purchaser = source.fetch_purchasers_by_orders([node.order_sn]).get(node.order_sn)
        except Exception:
            pass
    return developer, purchaser


def _notify_qc_exception(db: Session, node, operator_id, operator_name) -> None:
    """异常质检 → 给对应**开发员 + 采购员**发**站内消息**(不弹窗、不推飞书)。

    姓名→门户 user_id;建一条 Message(recipient_type=user)加入当前事务,随 qc 节点一起 commit。
    整个过程 best-effort:解析/建行任何异常都不得影响质检落库(调用方已 try 包裹)。
    """
    developer, purchaser = _resolve_qc_people(node)
    uids = _resolve_portal_user_ids(db, [developer, purchaser])
    if not uids:
        return
    from messages.models import Message
    lines = [
        f"- 采购单 {node.purchase_order_sn or node.order_sn or '-'}",
        f"- SKU {node.sku or '-'}（{node.product_name or '-'}）",
        f"- 异常类型：{node.exception_type or '-'}",
        f"- 异常数量：{node.quantity_exception or 0}",
    ]
    if node.exception_detail:
        lines.append(f"- 说明：{node.exception_detail}")
    lines.append(f"- 质检员：{operator_name or '-'}")
    
    for a in (node.attachments_json or []):
        url = a.get("url") if isinstance(a, dict) else None
        if url:
            lines.append(f"[img]{url}")
    db.add(Message(
        title=f"质检异常：{node.sku or ''} {node.exception_type or ''}".strip(),
        content="\n".join(lines),
        recipient_type="user", recipient_ids=uids,
        popup=False, push_feishu=False, is_active=True,
        sender_id=operator_id,
    ))


def fetch_exceptions(db: Session) -> List[Dict[str, Any]]:
    """异常列表(§8.6):`is_current` + `node_status in (exception, reworked)` + `node_code in (qc, assembly_pack)`。

    对齐前端 `exceptions.vue` 的 ExceptionRecord 字段(snake_case,前端映射);enrich 开发/采购;
    `extra` 协同层暂由 node_status 派生(第一期只做记录/展示,审批流留后续)。
    """
    nodes = (db.query(PurchaseWarehouseFlowNode)
             .filter(PurchaseWarehouseFlowNode.is_current.is_(True),
                     PurchaseWarehouseFlowNode.node_status.in_(_EXC_STATUSES),
                     PurchaseWarehouseFlowNode.node_code.in_(_EXC_NODE_CODES))
             .order_by(PurchaseWarehouseFlowNode.id.desc()).all())
    if not nodes:
        return []
    meta = fetch_sku_meta([n.sku for n in nodes])
    order_sns = list({n.order_sn for n in nodes if n.order_sn})
    try:
        pur_map = source.fetch_purchasers_by_orders(order_sns)
    except Exception:
        pur_map = {}
    out: List[Dict[str, Any]] = []
    for n in nodes:
        m = meta.get((n.sku or "").strip()) or {}
        developer = m.get("developer")
        purchaser = m.get("purchaser") or pur_map.get(n.order_sn)
        
        stored = (n.extra_json or {}).get("exception") if isinstance(n.extra_json, dict) else None
        stored = stored if isinstance(stored, dict) else {}
        resolution = stored.get("resolution_status") or _derive_resolution(n)
        out.append({
            "id": n.id, "source_row_id": n.source_row_id,
            "order_sn": n.order_sn, "purchase_order_sn": n.purchase_order_sn,
            "item_id": n.item_id, "product_name": n.product_name, "sku": n.sku,
            "supplier_name": n.supplier_name, "warehouse_name": n.warehouse_name,
            "logistics_company": n.logistics_company, "logistics_order_no": n.logistics_order_no,
            "node_code": n.node_code, "node_name": n.node_name, "node_status": n.node_status,
            "attempt_no": n.attempt_no,
            "quantity_expected": n.quantity_expected, "quantity_actual": n.quantity_actual,
            "quantity_exception": n.quantity_exception,
            "exception_type": n.exception_type, "exception_detail": n.exception_detail,
            "size_remark": n.size_remark, "remark": n.remark,
            "handler_name": n.handler_name, "reviewer_name": n.reviewer_name,
            "developer": developer, "purchaser": purchaser,
            "created_at": n.created_at, "updated_at": n.updated_at,
            "attachments": n.attachments_json or [],
            "extra": {"resolution_status": resolution,
                      "priority": stored.get("priority") or "中",
                      "next_action": stored.get("next_action") or "",
                      "owner_name": stored.get("owner_name") or purchaser or n.handler_name or "",
                      "prev_status": stored.get("prev_status") or "",
                      "reject_reason": stored.get("reject_reason") or "",
                      "reviewed_at": stored.get("reviewed_at") or "",
                      "reviewer_name": n.reviewer_name or ""},
        })
    return out


def update_exception(db: Session, node_id: int, req, user) -> Optional[PurchaseWarehouseFlowNode]:
    """异常处理落库(§8.6 轻量):处理备注→`remark` 列;处理状态/优先级/下一步/处理人→`extra_json.exception`;
    补充图片→追加 `attachments_json`。只 add/flush,commit 由 router 控制。找不到节点 → None。"""
    node = (db.query(PurchaseWarehouseFlowNode)
            .filter(PurchaseWarehouseFlowNode.id == node_id,
                    PurchaseWarehouseFlowNode.node_code.in_(_EXC_NODE_CODES)).first())
    if node is None:
        return None
    if req.remark is not None:
        node.remark = req.remark
    exc = dict((node.extra_json or {}).get("exception") or {}) if isinstance(node.extra_json, dict) else {}
    
    if getattr(req, "resolution_status", None) == _STATUS_CLOSED:
        raise ValueError("「已关闭」只能通过复核批准,不能手动设置")
    
    if getattr(req, "resolution_status", None) == _STATUS_CLOSE_REVIEW \
            and exc.get("resolution_status") != _STATUS_CLOSE_REVIEW:
        exc["prev_status"] = exc.get("resolution_status") or _derive_resolution(node)
    for key in ("resolution_status", "priority", "next_action", "owner_name"):
        val = getattr(req, key, None)
        if val is not None:
            exc[key] = val
    extra = dict(node.extra_json or {})
    extra["exception"] = exc
    node.extra_json = extra
    if req.add_attachments:
        node.attachments_json = list(node.attachments_json or []) + [a.model_dump() for a in req.add_attachments]
    uid, name = _operator(user)
    node.updated_by, node.updated_by_name = uid, name
    db.flush()
    return node


def review_exception(db: Session, node_id: int, action: str, reason, user) -> Optional[PurchaseWarehouseFlowNode]:
    """异常「申请关闭」复核(仅管理员,鉴权在 router)。只处理处于「待关闭复核」的节点:

    - approve → `resolution_status=已关闭`(只读终态;`node_status` 不变、**留在列表**);
    - reject  → `resolution_status` 回退 `prev_status`(无则派生初始态)+ 记 `reject_reason`。

    两者都写复核人(`reviewer_*`)+ 复核时间。找不到节点→None;非「待关闭复核」/驳回无原因→抛
    `ValueError`(router 转 400)。只 add/flush,commit 由 router 控制。
    """
    node = (db.query(PurchaseWarehouseFlowNode)
            .filter(PurchaseWarehouseFlowNode.id == node_id,
                    PurchaseWarehouseFlowNode.node_code.in_(_EXC_NODE_CODES)).first())
    if node is None:
        return None
    exc = dict((node.extra_json or {}).get("exception") or {}) if isinstance(node.extra_json, dict) else {}
    if exc.get("resolution_status") != _STATUS_CLOSE_REVIEW:
        raise ValueError("该异常不处于「待关闭复核」,无法复核")
    if action == "approve":
        exc["resolution_status"] = _STATUS_CLOSED
        exc.pop("reject_reason", None)
    else:  
        r = (reason or "").strip()
        if not r:
            raise ValueError("驳回必须填写原因")
        exc["resolution_status"] = exc.get("prev_status") or _derive_resolution(node)
        exc["reject_reason"] = r
    exc["reviewed_at"] = datetime.now().isoformat(timespec="seconds")
    extra = dict(node.extra_json or {})
    extra["exception"] = exc
    node.extra_json = extra
    uid, name = _operator(user)
    node.reviewer_user_id, node.reviewer_name = uid, name
    node.updated_by, node.updated_by_name = uid, name
    db.flush()
    return node


def _format_qc_size(req) -> str:
    """尺寸/重量摘要,写进 size_remark 便于时间线直读,如「长10 宽5 高3cm · 200g」。"""
    def f(v):
        return f"{v:g}" if isinstance(v, (int, float)) else str(v)
    lwh = [("长", getattr(req, "length_cm", None)), ("宽", getattr(req, "width_cm", None)),
           ("高", getattr(req, "height_cm", None))]
    seg = " ".join(f"{lab}{f(v)}" for lab, v in lwh if v is not None)
    parts = []
    if seg:
        parts.append(seg + "cm")
    if getattr(req, "weight_g", None) is not None:
        parts.append(f"{f(req.weight_g)}g")
    return " · ".join(parts)


def create_qc_node(db: Session, req, user) -> PurchaseWarehouseFlowNode:
    """写一条 qc 节点(done/exception)。

    快照从该 SKU 的 receive 节点复制(先收后检;无收货记录→ValueError)。
    返工:把该 SKU 旧的 current qc 置 is_current=false、新节点 attempt_no+1。
    抽检数量→quantity_actual;异常→exception_type/quantity_exception/exception_detail;图→attachments_json。
    只 add + flush,commit 由 router 控制(便于测试回滚)。
    """
    
    
    recv = None
    rnid = getattr(req, "receive_node_id", None)
    if rnid:
        recv = (db.query(PurchaseWarehouseFlowNode)
                .filter(PurchaseWarehouseFlowNode.id == rnid,
                        PurchaseWarehouseFlowNode.node_code == "receive").first())
    if recv is None:
        key_filter = (PurchaseWarehouseFlowNode.item_id == req.item_id
                      if getattr(req, "item_id", None) is not None
                      else PurchaseWarehouseFlowNode.source_row_id == req.source_row_id)
        recv = (db.query(PurchaseWarehouseFlowNode)
                .filter(key_filter,
                        PurchaseWarehouseFlowNode.node_code == "receive",
                        PurchaseWarehouseFlowNode.is_current.is_(True))
                .order_by(PurchaseWarehouseFlowNode.id.desc()).first())
    if recv is None:
        raise ValueError("该 SKU 未收货,不能质检")
    
    attempt = 1
    for o in (db.query(PurchaseWarehouseFlowNode)
              .filter(PurchaseWarehouseFlowNode.item_id == recv.item_id,
                      PurchaseWarehouseFlowNode.node_code == "qc",
                      PurchaseWarehouseFlowNode.is_current.is_(True)).all()):
        o.is_current = False
        attempt = max(attempt, (o.attempt_no or 1) + 1)
    uid, name = _operator(user)
    now = datetime.now()
    is_exc = req.node_status == "exception"
    
    dims = {k: v for k, v in (("length_cm", getattr(req, "length_cm", None)),
                              ("width_cm", getattr(req, "width_cm", None)),
                              ("height_cm", getattr(req, "height_cm", None)),
                              ("weight_g", getattr(req, "weight_g", None))) if v is not None}
    extra = dict(dims)
    if getattr(req, "reuse_history", False):
        extra["reuse_history"] = True   
    node = PurchaseWarehouseFlowNode(
        source_table="caigoudan", source_row_id=recv.source_row_id,
        order_sn=recv.order_sn, custom_order_sn=recv.custom_order_sn,
        purchase_order_id=recv.purchase_order_id, purchase_order_sn=recv.purchase_order_sn,
        item_id=recv.item_id, product_id=recv.product_id, product_name=recv.product_name,
        sku=recv.sku, fnsku=recv.fnsku, msku=recv.msku,
        supplier_id=recv.supplier_id, supplier_name=recv.supplier_name,
        warehouse_id=recv.warehouse_id, warehouse_name=recv.warehouse_name,
        logistics_company=recv.logistics_company, logistics_order_no=recv.logistics_order_no,
        node_code="qc", node_name="质检", node_status=req.node_status,
        attempt_no=attempt, is_current=True,
        quantity_expected=recv.quantity_actual, quantity_actual=req.quantity_actual,
        quantity_exception=(req.quantity_exception or 0) if is_exc else 0,
        remark=req.remark, size_remark=(_format_qc_size(req) or None),
        exception_type=req.exception_type if is_exc else None,
        exception_detail=req.exception_detail if is_exc else None,
        attachments_json=[a.model_dump() for a in (req.attachments or [])],
        extra_json=(extra or None),
        handler_user_id=uid, handler_name=name,
        started_at=now, completed_at=now,
        created_by=uid, created_by_name=name, updated_by=uid, updated_by_name=name,
    )
    db.add(node)
    db.flush()
    if is_exc:  
        try:
            _notify_qc_exception(db, node, uid, name)
        except Exception:
            pass
    return node


def fetch_product_reuse_info(sku: str) -> Dict[str, Any]:
    """打开某 SKU 质检表单时调:查领星判老品并给回填数据(「老品质检自动沿用」需求)。

    best-effort:未配凭证 / 查询失败 / 查不到 / 信息不全 → `manual`(新品照常人工质检)。
    mode:
      - `reuse_all`              情形①:有尺寸+重量+可用质检图 → 回填全只读、可「沿用历史·直接完成」
      - `reuse_dims_need_photos` 情形②:有尺寸+重量、无可用图 → 尺寸/重量只读回填,工人补图后正常提交
      - `manual`                 情形③:新品 / 信息不全
    判据:有尺寸=`cg_package_*` 三边都 >0;有重量=`cg_product_gross_weight` >0;有可用图=`qc_image[].customer_url` 非空。
    """
    info = None
    try:
        from . import lingxing_openapi
        info = lingxing_openapi.get_product_info(sku)
    except Exception:
        info = None
    if not info or not info.get("exists"):
        return {"mode": "manual", "reason": "new_or_unknown"}
    if not (info.get("has_size") and info.get("has_weight")):
        return {"mode": "manual", "reason": "incomplete"}
    dims = {"length_cm": info.get("length_cm"), "width_cm": info.get("width_cm"),
            "height_cm": info.get("height_cm"), "weight_g": info.get("weight_g")}
    if info.get("has_usable_images"):
        return {"mode": "reuse_all", "dims": dims, "qc_image_urls": info.get("qc_image_urls") or []}
    return {"mode": "reuse_dims_need_photos", "dims": dims, "qc_image_urls": []}


def _lingxing_fp(sku, extra: Dict[str, Any], urls: List[str]) -> str:
    """回写内容指纹(sku + 尺寸/毛重 + 有序图 URL)。用于幂等:同一内容不重复写领星。"""
    import hashlib
    import json as _json
    payload = {"sku": (sku or "").strip(),
               "l": extra.get("length_cm"), "w": extra.get("width_cm"),
               "h": extra.get("height_cm"), "g": extra.get("weight_g"),
               "imgs": sorted(urls)}
    raw = _json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


def _sku_already_synced(db: Session, sku: str, fp: str) -> bool:
    """该 SKU 是否已有一条 qc 节点以**相同内容指纹**成功写过领星。是 → 本次跳过重发(防重复)。"""
    if not (sku and fp):
        return False
    rows = (db.query(PurchaseWarehouseFlowNode.extra_json)
            .filter(PurchaseWarehouseFlowNode.node_code == "qc",
                    PurchaseWarehouseFlowNode.sku == sku,
                    PurchaseWarehouseFlowNode.extra_json.isnot(None))
            .order_by(PurchaseWarehouseFlowNode.id.desc()).limit(30).all())
    for (extra,) in rows:
        lxs = extra.get("lingxing") if isinstance(extra, dict) else None
        if isinstance(lxs, dict) and lxs.get("ok") and lxs.get("fp") == fp:
            return True
    return False


def push_qc_to_lingxing(db: Session, node) -> Dict[str, Any]:
    """把正常质检节点的尺寸/毛重 + 质检图回写领星对应 SKU(§8.5)。**写结果回填 node.extra_json.lingxing**,
    调用方只需 commit(纯 HTTP,由 router 在 commit 后调用,不占事务)。

    尺寸取 `extra_json`(length_cm/width_cm/height_cm/weight_g);图取 `attachments_json` url(≤10)。
    **幂等**:算内容指纹 `fp`;若该 SKU 已有相同 fp 成功记录 → **跳过重发**(防重复写尺寸/图),
    仍标 ok=true。`attempts` 每真实调用一次 +1(跨提交/手动/后台一致,支撑上限)。未配凭证 → skipped、不改状态。
    返回 {ok, skipped?, msg, fp?, attempts?}。
    """
    from . import lingxing_openapi as lx
    extra = node.extra_json if isinstance(node.extra_json, dict) else {}
    prev = extra.get("lingxing") if isinstance(extra.get("lingxing"), dict) else {}
    if not lx.is_configured():
        return {"ok": False, "skipped": True, "msg": "未配置领星凭证,跳过"}
    urls = [a.get("url") for a in (node.attachments_json or [])
            if isinstance(a, dict) and a.get("url")]
    fp = _lingxing_fp(node.sku, extra, urls)
    if _sku_already_synced(db, node.sku, fp):
        node.extra_json = dict(extra, lingxing={
            "ok": True, "msg": "内容未变,已同步(跳过重发)", "fp": fp,
            "attempts": int(prev.get("attempts") or 0), "skipped": True})
        return {"ok": True, "skipped": True, "msg": "内容未变,已同步", "fp": fp}
    attempts = int(prev.get("attempts") or 0) + 1
    try:
        lx.set_product_storage(
            sku=node.sku,
            length=extra.get("length_cm"), width=extra.get("width_cm"),
            height=extra.get("height_cm"), gross_weight=extra.get("weight_g"),
            qc_image_urls=urls)
        res = {"ok": True, "msg": "已同步领星"}
    except Exception as exc:
        res = {"ok": False, "msg": f"领星同步失败: {exc}"}
    node.extra_json = dict(extra, lingxing={
        "ok": res["ok"], "msg": res["msg"], "fp": fp, "attempts": attempts})
    return dict(res, fp=fp, attempts=attempts)


def resync_failed_lingxing(db: Session, limit: int = 50, max_attempts: int = 5,
                           commit: bool = True) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from . import lingxing_openapi as lx
    if not lx.is_configured():
        return {"skipped": True, "reason": "not_configured"}
    rows = (db.query(PurchaseWarehouseFlowNode)
            .filter(PurchaseWarehouseFlowNode.node_code == "qc",
                    PurchaseWarehouseFlowNode.node_status == "done",
                    PurchaseWarehouseFlowNode.is_current.is_(True),
                    PurchaseWarehouseFlowNode.extra_json.isnot(None))
            .order_by(PurchaseWarehouseFlowNode.id.desc()).limit(2000).all())
    stat = {"scanned": 0, "retried": 0, "ok": 0, "failed": 0, "gave_up": 0}
    for node in rows:
        extra = node.extra_json if isinstance(node.extra_json, dict) else {}
        lxs = extra.get("lingxing")
        if not (isinstance(lxs, dict) and lxs.get("ok") is False):
            continue
        stat["scanned"] += 1
        attempts = int(lxs.get("attempts") or 0)
        if attempts >= max_attempts:
            stat["gave_up"] += 1
            continue
        if stat["retried"] >= limit:
            break
        res = push_qc_to_lingxing(db, node)   
        stat["retried"] += 1
        stat["ok" if res.get("ok") else "failed"] += 1
        if commit:
            db.commit()
    return stat
