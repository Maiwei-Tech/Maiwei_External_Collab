"""发货审批 API。菜单 key = shipping(require_menu 同时做 ACL + 取 current_user)。

端点:
  GET  /api/shipping/staff               选人(配货/打包/物流)
  POST /api/shipping/upload              附件上传(发货计划表/发票/图片)→ /static/shipping/*
  POST /api/shipping/orders              发起发货单(建单 + 预建节点 + 推进到首个审批)
  GET  /api/shipping/orders              列表(scope=pending|done|cc|started|all)
  GET  /api/shipping/orders/{id}         详情(单据 + 审批记录 + 评论)
  POST /api/shipping/orders/{id}/act     当前节点审批人 同意/驳回
  POST /api/shipping/orders/{id}/comment 评论
"""
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload

from database import get_db
from auth.models import User
from auth.utils import is_admin
from portal.menu_access import require_menu
from shipping.models import ShippingOrder, ShippingNode, ShippingComment
from shipping.notifications import build_shipping_notifications
from shipping.schemas import ShippingNotification
from shipping import flow as F

router = APIRouter(prefix="/api/shipping", tags=["发货"])
_dep = require_menu("shipping")  

_UPLOAD_DIR = Path(__file__).resolve().parent.parent / "static" / "shipping"
_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
_MAX_UPLOAD = 30 * 1024 * 1024


def _iso(dt) -> Optional[str]:
    return dt.isoformat() if dt else None


def _name_map(db: Session, uids) -> Dict[int, str]:
    ids = {u for u in uids if u}
    if not ids:
        return {}
    rows = db.query(User.id, User.full_name, User.username).filter(User.id.in_(ids)).all()
    return {r[0]: (r[1] or r[2] or f"#{r[0]}") for r in rows}


def _summary(o: ShippingOrder, names: Dict[int, str]) -> Dict[str, Any]:
    cur_name = ""
    if o.current_node_id:
        cur_name = next((n.node_name for n in o.nodes if n.id == o.current_node_id), "")
    return {
        "id": o.id, "code": o.code, "title": o.title, "store": o.store,
        "country": o.country, "status": o.status, "currentNode": cur_name,
        "creator": names.get(o.creator_uid, ""), "createdAt": _iso(o.created_at),
    }


def _pending_shipping_notifications_for_user(orders, user: User, names: Dict[int, str]) -> List[Dict[str, Any]]:
    """Build personal bell todo items for shipping approvals currently waiting on this user."""
    out: List[Dict[str, Any]] = []
    for o in orders:
        cur = next((n for n in (getattr(o, "nodes", None) or []) if n.id == o.current_node_id), None)
        if not cur or cur.result != "待处理":
            continue
        if user.id not in (cur.candidate_uids or []):
            continue
        description = " ".join(
            part for part in [getattr(o, "store", None), getattr(o, "country", None)] if part
        )
        out.append({
            "id": o.id,
            "type": "shipping-approval",
            "title": getattr(o, "title", None) or "发货审批",
            "code": getattr(o, "code", None) or "",
            "currentNode": cur.node_name or "",
            "creator": names.get(o.creator_uid, ""),
            "createdAt": _iso(getattr(o, "created_at", None)),
            "status": getattr(o, "status", None) or "",
            "description": description,
        })
    return out


def _current_node(o: ShippingOrder) -> Optional[ShippingNode]:
    return next((n for n in (getattr(o, "nodes", None) or []) if n.id == o.current_node_id), None)


def _is_pending_for_user(o: ShippingOrder, user: User) -> bool:
    cur = _current_node(o)
    return bool(cur and cur.result == "待处理" and user.id in (cur.candidate_uids or []))


def _is_done_by_user(o: ShippingOrder, user: User) -> bool:
    return any(
        getattr(n, "node_type", "") == "approve"
        and n.assignee_uid == user.id
        and n.result in ("已同意", "已驳回")
        for n in (getattr(o, "nodes", None) or [])
    )


def _is_cc_to_user(o: ShippingOrder, user: User) -> bool:
    return any(
        getattr(n, "node_type", "") == "cc"
        and n.result != "未开始"
        and user.id in (n.candidate_uids or [])
        for n in (getattr(o, "nodes", None) or [])
    )


def _filter_orders_for_shipping_scope(orders, user: User, scope: str) -> List[ShippingOrder]:
    s = (scope or "all").strip().lower()
    if s == "mine":
        s = "started"
    if s == "pending":
        return [o for o in orders if _is_pending_for_user(o, user)]
    if s == "done":
        return [o for o in orders if _is_done_by_user(o, user)]
    if s == "cc":
        return [o for o in orders if _is_cc_to_user(o, user)]
    if s == "started":
        return [o for o in orders if o.creator_uid == user.id]
    if is_admin(user):
        return list(orders)
    return [o for o in orders if _is_order_related_to_user(o, user)]


def _shipping_scope_counts(orders, user: User) -> Dict[str, int]:
    return {
        "pending": len(_filter_orders_for_shipping_scope(orders, user, "pending")),
        "done": len(_filter_orders_for_shipping_scope(orders, user, "done")),
        "cc": len(_filter_orders_for_shipping_scope(orders, user, "cc")),
        "started": len(_filter_orders_for_shipping_scope(orders, user, "started")),
    }


def _is_order_related_to_user(o: ShippingOrder, user: User) -> bool:
    if is_admin(user):
        return True
    if o.creator_uid == user.id:
        return True
    for n in o.nodes:
        if n.assignee_uid == user.id:
            return True
        if n.result == "待处理" and user.id in (n.candidate_uids or []):
            return True
    for c in getattr(o, "comments", []) or []:
        if c.author_uid == user.id:
            return True
    return False


def _visible_nodes_for_response(o: ShippingOrder) -> List[ShippingNode]:
    return [n for n in o.nodes if n.result != "未开始"]




@router.get("/staff")
def staff(db: Session = Depends(get_db), _: User = Depends(_dep)):
    rows = (
        db.query(User.id, User.full_name, User.username)
        .filter(User.is_active == True)  # noqa: E712
        .order_by(User.full_name)
        .all()
    )
    return {"items": [{"id": r[0], "name": r[1] or r[2] or f"#{r[0]}"} for r in rows]}


@router.post("/upload")
async def upload(file: UploadFile = File(...), _: User = Depends(_dep)):
    raw = await file.read()
    if len(raw) > _MAX_UPLOAD:
        raise HTTPException(413, "文件过大(>30MB)")
    safe = re.sub(r"[^A-Za-z0-9_.\-]", "_", file.filename or "file")[-80:]
    fname = f"{int(time.time() * 1000)}_{safe}"
    (_UPLOAD_DIR / fname).write_bytes(raw)
    return {"name": file.filename, "url": f"/static/shipping/{fname}", "size": len(raw)}


@router.get("/preview-sheet")
def preview_sheet(url: str = Query(...), _: User = Depends(_dep)):
    """把 /static/shipping/ 下的 Excel/CSV 读成表格行,给前端弹窗预览(浏览器原生不能预览 xls)。"""
    name = os.path.basename((url or "").split("?")[0])
    if not name or "/" in name or "\\" in name:
        raise HTTPException(400, "非法文件名")
    path = (_UPLOAD_DIR / name).resolve()
    if _UPLOAD_DIR.resolve() not in path.parents:
        raise HTTPException(400, "非法路径")
    if not path.exists():
        raise HTTPException(404, "文件不存在")
    ext = path.suffix.lower()
    if ext not in (".xls", ".xlsx", ".xlsm", ".csv"):
        raise HTTPException(400, "该类型不支持表格预览")
    import pandas as pd
    MAXR, MAXC = 300, 40
    sheets = []
    try:
        if ext == ".csv":
            df = pd.read_csv(path, header=None, dtype=str, nrows=MAXR, keep_default_na=False)
            sheets.append({"name": "CSV", "rows": df.iloc[:, :MAXC].fillna("").astype(str).values.tolist()})
        else:
            book = pd.read_excel(path, sheet_name=None, header=None, dtype=str, nrows=MAXR)
            for nm, df in book.items():
                rows = df.iloc[:, :MAXC].fillna("").astype(str).values.tolist()
                sheets.append({"name": str(nm), "rows": rows})
    except Exception as exc:
        raise HTTPException(422, f"解析失败:{exc}")
    return {"ok": True, "name": name, "sheets": sheets}




class OrderCreate(BaseModel):
    store: str = ""
    country: str = ""
    shipDate: str = ""
    transport: str = ""
    firstLegPlan: str = ""
    withBattery: bool = False
    erpNote: str = ""
    planFiles: List[dict] = []
    


@router.post("/orders")
def create_order(body: OrderCreate, db: Session = Depends(get_db), user: User = Depends(_dep)):
    o = ShippingOrder(
        title="迈为亚马逊发货流程",
        store=body.store.strip() or None, country=body.country.strip() or None,
        ship_date=body.shipDate.strip() or None, transport=body.transport.strip() or None,
        first_leg_plan=body.firstLegPlan.strip() or None, with_battery=bool(body.withBattery),
        erp_note=body.erpNote.strip() or None, plan_files=body.planFiles or None,
        status="审批中", creator_uid=user.id,
    )
    db.add(o)
    db.flush()  
    o.code = datetime.now().strftime("%Y%m%d") + f"{o.id:05d}"
    for n in F.build_nodes(o, db):
        n.order_id = o.id
        db.add(n)
    db.flush()
    F.advance(o, db)  
    db.commit()
    return {"id": o.id, "code": o.code, "status": o.status}


@router.get("/orders")
def list_orders(
    scope: str = Query("pending", description="pending 待办 / done 已办 / cc 抄送我 / started 已发起 / all 全部"),
    status: str = Query(""),
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    q = db.query(ShippingOrder).options(
        selectinload(ShippingOrder.nodes),
        selectinload(ShippingOrder.comments),
    )
    if status.strip():
        q = q.filter(ShippingOrder.status == status.strip())
    all_rows = q.order_by(ShippingOrder.id.desc()).all()
    counts = _shipping_scope_counts(all_rows, user)
    filtered = _filter_orders_for_shipping_scope(all_rows, user, scope)
    total = len(filtered)
    rows = filtered[(page - 1) * pageSize: page * pageSize]
    names = _name_map(db, [o.creator_uid for o in rows])
    return {
        "items": [_summary(o, names) for o in rows],
        "total": total,
        "page": page,
        "pageSize": pageSize,
        "counts": counts,
    }


@router.get("/notifications", response_model=List[ShippingNotification])
def shipping_notifications(
    db: Session = Depends(get_db),
    user: User = Depends(_dep),
):
    """Current user's pending shipping approvals for the top bell todo tab."""
    return build_shipping_notifications(db, user)


@router.get("/orders/{oid}")
def get_order(oid: int, db: Session = Depends(get_db), user: User = Depends(_dep)):
    o = db.query(ShippingOrder).filter(ShippingOrder.id == oid).first()
    if not o:
        raise HTTPException(404, "发货单不存在")
    if not _is_order_related_to_user(o, user):
        raise HTTPException(403, "无权查看该发货单")
    visible_nodes = _visible_nodes_for_response(o)
    uids = [o.creator_uid, o.picker_uid, o.packer_uid, o.logistics_uid]
    uids += [n.assignee_uid for n in visible_nodes] + [c.author_uid for c in o.comments]
    for n in visible_nodes:
        uids += (n.candidate_uids or [])
    names = _name_map(db, uids)
    cur = o.current_node_id
    can_act = bool(cur) and (
        is_admin(user)
        or any(n.id == cur and user.id in (n.candidate_uids or []) for n in o.nodes)
    )

    def _node_who(n):
        
        if n.assignee_uid:
            return names.get(n.assignee_uid, "")
        if n.candidate_uids:
            return "、".join(names.get(u, f"#{u}") for u in n.candidate_uids)
        return "系统" if n.node_type in ("cc", "end") else ""
    return {
        "id": o.id, "code": o.code, "title": o.title, "status": o.status,
        "store": o.store, "country": o.country, "shipDate": o.ship_date,
        "transport": o.transport, "firstLegPlan": o.first_leg_plan,
        "withBattery": o.with_battery, "erpNote": o.erp_note, "planFiles": o.plan_files or [],
        "picker": names.get(o.picker_uid, ""), "pickDate": _iso(o.pick_date),
        "packer": names.get(o.packer_uid, ""), "packDate": _iso(o.pack_date),
        "logistics": names.get(o.logistics_uid, ""), "logiDate": _iso(o.logi_date),
        "shipNo": o.ship_no, "creator": names.get(o.creator_uid, ""), "createdAt": _iso(o.created_at),
        "currentNodeId": cur, "canAct": can_act,
        "isCreator": o.creator_uid == user.id,
        
        "canWithdraw": o.status == "审批中" and (o.creator_uid == user.id or is_admin(user)),
        "canEdit": o.status in ("草稿", "已驳回") and (o.creator_uid == user.id or is_admin(user)),
        "nodes": [{
            "id": n.id, "seq": n.seq, "name": n.node_name, "type": n.node_type,
            "assignee": _node_who(n),
            "result": n.result, "opinion": n.opinion, "attachments": n.attachments or [],
            "actedAt": _iso(n.acted_at),
        } for n in visible_nodes],
        "comments": [{
            "id": c.id, "author": names.get(c.author_uid, ""), "text": c.text,
            "attachments": c.attachments or [], "createdAt": _iso(c.created_at),
        } for c in o.comments],
    }




class ActIn(BaseModel):
    approve: bool = True
    opinion: str = ""
    attachments: List[dict] = []
    shipNo: str = ""  


@router.post("/orders/{oid}/act")
def act_order(oid: int, body: ActIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    o = db.query(ShippingOrder).filter(ShippingOrder.id == oid).first()
    if not o:
        raise HTTPException(404, "发货单不存在")
    if not o.current_node_id:
        raise HTTPException(400, "该发货单已结束,无需审批")
    node = db.query(ShippingNode).filter(ShippingNode.id == o.current_node_id).first()
    if not node or node.result != "待处理":
        raise HTTPException(400, "当前没有待处理节点")
    if user.id not in (node.candidate_uids or []) and not is_admin(user):
        raise HTTPException(403, "你不在该环节的处理小组,无法审批")
    if body.shipNo.strip():
        o.ship_no = body.shipNo.strip()
    F.act(o, node, approve=bool(body.approve), opinion=body.opinion,
          attachments=body.attachments, actor_uid=user.id, db=db)
    db.commit()
    return {"ok": True, "status": o.status, "currentNodeId": o.current_node_id}


class CommentIn(BaseModel):
    text: str = ""
    attachments: List[dict] = []


@router.post("/orders/{oid}/comment")
def add_comment(oid: int, body: CommentIn, db: Session = Depends(get_db), user: User = Depends(_dep)):
    o = db.query(ShippingOrder).filter(ShippingOrder.id == oid).first()
    if not o:
        raise HTTPException(404, "发货单不存在")
    if not _is_order_related_to_user(o, user):
        raise HTTPException(403, "无权评论该发货单")
    if not (body.text.strip() or body.attachments):
        raise HTTPException(400, "评论不能为空")
    c = ShippingComment(
        order_id=oid, author_uid=user.id,
        text=body.text.strip() or None, attachments=body.attachments or None,
    )
    db.add(c)
    db.commit()
    return {"ok": True, "id": c.id}




def _clear_stage_fills(o: ShippingOrder) -> None:
    """撤回/重提时清掉已回填的「各环节实际操作人 + 日期」,重走流程时重新认领。"""
    o.picker_uid = o.packer_uid = o.logistics_uid = None
    o.pick_date = o.pack_date = o.logi_date = None
    o.current_node_id = None


@router.post("/orders/{oid}/withdraw")
def withdraw_order(oid: int, db: Session = Depends(get_db), user: User = Depends(_dep)):
    """发起人(或 admin)撤回审批中的发货单 → 回到「草稿」可重新编辑;清空已建审批节点。"""
    o = db.query(ShippingOrder).filter(ShippingOrder.id == oid).first()
    if not o:
        raise HTTPException(404, "发货单不存在")
    if o.creator_uid != user.id and not is_admin(user):
        raise HTTPException(403, "只有发起人可撤回")
    if o.status != "审批中":
        raise HTTPException(400, "只有审批中的发货单可撤回")
    db.query(ShippingNode).filter(ShippingNode.order_id == oid).delete()
    _clear_stage_fills(o)
    o.status = "草稿"
    db.commit()
    return {"ok": True, "status": o.status}


@router.post("/orders/{oid}/resubmit")
def resubmit_order(oid: int, body: OrderCreate, db: Session = Depends(get_db), user: User = Depends(_dep)):
    """编辑后重新提交(草稿 / 被驳回 的单可用)→ 更新表单字段 + 重建审批节点 + 推进到首个审批。"""
    o = db.query(ShippingOrder).filter(ShippingOrder.id == oid).first()
    if not o:
        raise HTTPException(404, "发货单不存在")
    if o.creator_uid != user.id and not is_admin(user):
        raise HTTPException(403, "只有发起人可重新提交")
    if o.status not in ("草稿", "已驳回"):
        raise HTTPException(400, "只有草稿或被驳回的发货单可重新提交")
    
    o.store = body.store.strip() or None
    o.country = body.country.strip() or None
    o.ship_date = body.shipDate.strip() or None
    o.transport = body.transport.strip() or None
    o.first_leg_plan = body.firstLegPlan.strip() or None
    o.with_battery = bool(body.withBattery)
    o.erp_note = body.erpNote.strip() or None
    o.plan_files = body.planFiles or None
    
    db.query(ShippingNode).filter(ShippingNode.order_id == oid).delete()
    _clear_stage_fills(o)
    o.ship_no = None
    o.status = "审批中"
    db.flush()
    for n in F.build_nodes(o, db):
        n.order_id = oid
        db.add(n)
    db.flush()
    F.advance(o, db)
    db.commit()
    return {"ok": True, "status": o.status, "currentNodeId": o.current_node_id}
