
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Tuple

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from auth.dependencies import get_current_active_user, require_admin
from auth.utils import is_admin
from yingdao import client, file_queue
from yingdao import shipping_order as so

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/yingdao", tags=["yingdao"])

UNCONFIGURED = "影刀未配置,请联系数字化部"


def _row(order: so.Order, user=None) -> Dict[str, Any]:
    """一条 Order → 前端要的形状。`can_trigger` 由 refuse_by_state 算。"""
    if not so.trigger_configured():
        reason: Optional[str] = UNCONFIGURED
    else:
        reason = so.refuse_by_state(order)
    return {
        "serial_number": order.serial_number,
        "instance_code": order.instance_code,
        "status": order.status,
        "current_node": order.current_node,
        "initiator": order.initiator,
        "delivery_store": order.delivery_store,
        "can_trigger": reason is None,
        "refuse_reason": reason or "",
        "trigger_mode": file_queue.trigger_mode(),
        "can_test_file_trigger": bool(getattr(user, "role", None) and is_admin(user)
                                      and file_queue.worker_configured() and so.refuse_by_state(order) is None),
    }


def _actor(user):
    return so.actor_from_portal_user(user)


def _load_and_gate(serial: str, user) -> Tuple[so.Order, so.Actor, str]:
    """查单 + 两道闸。任何一关不过直接抛 HTTPException。

    顺序刻意是先 authorize 后 refuse_by_state —— 无权限的人连这张单的状态都不该看到。

    返回 (order, actor, path) 而不是只返回 order —— `actor` 是这次请求里已经查过
    业务库(`_lookup_employee`)的那一份,调用方(触发端点)接着用它拼群通知的显示名,
    不该再调 `_actor(user)` 多打一次库;`path` 是 `so.authorize` 判出来的命中路径
    (initiator / department / none),同一个理由 —— 不重新算一遍。
    """
    if not so.SERIAL_RE.match(serial or ""):
        raise HTTPException(400, "审批编号格式不对,应为纯数字")
    order = so.lookup_order(serial)
    if order is None:
        raise HTTPException(404, "没有这个审批编号:%s" % serial)

    actor = _actor(user)
    ok, why, path = so.authorize(order, actor)
    logger.info("event=yingdao.authorize serial=%s user=%s user_id=%s verdict=%s path=%s source=portal",
                serial, getattr(user, "username", ""), actor.user_id,
                "allow" if ok else "deny", path)
    if not ok:
        raise HTTPException(403, why)

    refuse = so.refuse_by_state(order)
    if refuse:
        raise HTTPException(409, refuse)
    return order, actor, path


@router.get("/shipping-orders")
def list_shipping_orders(
    q: str = Query("", max_length=64),
    days: int = Query(7, ge=1, le=365),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user=Depends(get_current_active_user),
) -> Dict[str, Any]:
    out = so.list_orders(actor=_actor(user), q=q, days=days, page=page, page_size=page_size)
    return {"total": out["total"], "items": [_row(o, user) for o in out["items"]]}


@router.get("/shipping-orders/{serial}")
def get_shipping_order(serial: str, user=Depends(get_current_active_user)) -> Dict[str, Any]:
    """给确认框用。**不信任前端传来的任何事实** —— 重新查库、重新跑两道闸。"""
    order, _, _ = _load_and_gate(serial, user)
    body = _row(order, user)
    body["approval_links"] = so.approval_links(order.instance_code)
    return body


@router.post("/shipping-orders/{serial}/trigger")
def trigger_shipping_order(serial: str, user=Depends(get_current_active_user)) -> Dict[str, Any]:
    if not so.trigger_configured():
        raise HTTPException(400, UNCONFIGURED)
    order, actor, path = _load_and_gate(serial, user)
    name = so.actor_display_name(actor, order, path)
    if file_queue.trigger_mode() == "file":
        res = so.trigger(order, actor, actor_name=name, source="门户页面",
                         creator_portal_user_id=getattr(user, "id", None))
    else:
        res = so.trigger(order, actor, actor_name=name, source="门户页面")
    return res


@router.post("/shipping-orders/{serial}/file-test")
def test_file_shipping_order(serial: str, user=Depends(require_admin)):
    if not file_queue.worker_configured():
        raise HTTPException(503, "文件交付客户端未配置")
    order, actor, path = _load_and_gate(serial, user)
    return so.enqueue_file(order, actor, actor_name=so.actor_display_name(actor, order, path),
                           source="门户文件测试", creator_portal_user_id=getattr(user, "id", None))


def _worker_auth(authorization: Optional[str] = Header(None)):
    try:
        file_queue.authenticate_worker(authorization)
    except file_queue.QueueError as exc:
        raise HTTPException(exc.status_code, str(exc)) from None


class FileClaimBody(BaseModel):
    worker_id: str = Field(min_length=1, max_length=128)


class FileAckBody(FileClaimBody):
    lease_token: str = Field(min_length=1, max_length=128)
    status: str = Field(min_length=1, max_length=16)
    error: str = Field(default="", max_length=2000)


@router.get("/file-worker/health", dependencies=[Depends(_worker_auth)])
def file_worker_health():
    return {"ok": True, "trigger_mode": file_queue.trigger_mode()}


@router.post("/file-tasks/claim", dependencies=[Depends(_worker_auth)])
def claim_file_task(body: FileClaimBody):
    try:
        return {"task": file_queue.claim(body.worker_id)}
    except file_queue.QueueError as exc:
        raise HTTPException(exc.status_code, str(exc)) from None


@router.post("/file-tasks/{task_id}/ack", dependencies=[Depends(_worker_auth)])
def ack_file_task(task_id: str, body: FileAckBody):
    try:
        task, changed = file_queue.acknowledge(task_id, body.worker_id, body.lease_token,
                                               body.status, body.error)
    except file_queue.QueueError as exc:
        raise HTTPException(exc.status_code, str(exc)) from None
    logger.info("event=yingdao.file.ack task_id=%s status=%s changed=%s",
                task_id, task["status"], changed)
    if changed and task["status"] in ("emitted", "uncertain"):
        try:
            so.notify_file_delivery(task)
        except Exception as exc:
            logger.warning("event=yingdao.file.notify_failed task_id=%s error_type=%s",
                           task_id, type(exc).__name__)
    return {"ok": True}


@router.get("/file-tasks/{task_id}")
def get_file_task(task_id: str, user=Depends(get_current_active_user)):
    task = file_queue.get_task(task_id)
    if task is None:
        raise HTTPException(404, "没有这个文件交付任务")
    actor = _actor(user)
    owner = ((task["creator_portal_user_id"] is not None
              and task["creator_portal_user_id"] == getattr(user, "id", None))
             or bool(actor.user_id and actor.user_id == task["actor_user_id"]))
    if not owner:
        order = so.lookup_order(task["serial_number"])
        if order is None or not so.authorize(order, actor)[0]:
            raise HTTPException(403, "没有权限查看这个文件交付任务")
    return {key: task[key] for key in ("task_id", "serial_number", "status", "error")}
