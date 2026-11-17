"""Portal 持久交付队列。只负责文件交付，不声称影刀已经执行。"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hmac
import re
import uuid

from sqlalchemy import and_, or_, select

from config import config
from yingdao.models import YingdaoFileTask

LEASE_SECONDS = 120
BLOCKED_RETRY_SECONDS = 30
INSTANCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,119}$")
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    "%s%d" % (prefix, number) for prefix in ("COM", "LPT") for number in range(1, 10)}


class QueueError(RuntimeError):
    def __init__(self, message, status_code=409):
        super().__init__(message)
        self.status_code = status_code


def trigger_mode():
    mode = str((config.get("yingdao") or {}).get("trigger_mode") or "api").strip().lower()
    if mode not in ("api", "file"):
        raise QueueError("影刀触发方式必须为 api 或 file", 503)
    return mode


def worker_id():
    return str((config.get("yingdao") or {}).get("file_worker_id") or "shipping-windows").strip()


def worker_configured():
    c = config.get("yingdao") or {}
    token = str(c.get("file_worker_token") or "").strip()
    return bool(c.get("enabled") and worker_id() and token and not token.startswith("REPLACE_ME"))


def authenticate_worker(authorization):
    if not worker_configured():
        raise QueueError("文件交付客户端未配置", 503)
    expected = str((config.get("yingdao") or {}).get("file_worker_token") or "").strip()
    scheme, _, supplied = str(authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise QueueError("无效的文件交付凭据", 401)


def require_worker(request_worker):
    if str(request_worker or "").strip() != worker_id():
        raise QueueError("文件交付客户端不匹配", 403)


def _now():
    
    return datetime.now(timezone.utc).replace(tzinfo=None)


@contextmanager
def _session():
    from database import SessionLocal
    if SessionLocal is None:
        raise QueueError("文件交付数据库未初始化", 503)
    with SessionLocal() as db:
        with db.begin():
            yield db


def _view(task):
    return {"task_id": task.task_id, "instance_id": task.instance_id,
            "serial_number": task.serial_number, "status": task.status,
            "error": task.error or "", "actor_user_id": task.actor_user_id,
            "actor_open_id": task.actor_open_id,
            "creator_app_id": task.creator_app_id, "creator_tenant_key": task.creator_tenant_key,
            "creator_portal_user_id": task.creator_portal_user_id,
            "actor_name": task.actor_name, "source": task.source,
            "delivery_store": task.delivery_store, "initiator": task.initiator}


def enqueue(order, actor, *, actor_name="", source="雅典娜菜单", creator_portal_user_id=None):
    if not worker_configured():
        raise QueueError("文件交付客户端未配置", 503)
    instance = str(order.instance_code or "").strip()
    if not INSTANCE_RE.fullmatch(instance) or instance.upper() in WINDOWS_RESERVED:
        raise QueueError("审批实例 ID 无法作为触发文件名", 400)
    now = _now()
    task = YingdaoFileTask(
        task_id=str(uuid.uuid4()), instance_id=instance, serial_number=order.serial_number,
        worker_id=worker_id(), status="queued", actor_user_id=actor.user_id,
        actor_open_id=actor.open_id or "", actor_name=actor_name or actor.name or "-",
        creator_app_id=actor.app_id, creator_tenant_key=actor.tenant_key,
        creator_portal_user_id=creator_portal_user_id, source=source,
        delivery_store=order.delivery_store, initiator=order.initiator,
        created_at=now, available_at=now, error="")
    with _session() as db:
        db.add(task)
        db.flush()
        result = _view(task)
    return result


def get_task(task_id):
    with _session() as db:
        task = db.get(YingdaoFileTask, task_id)
        return _view(task) if task is not None else None


def claim(request_worker):
    require_worker(request_worker)
    now = _now()
    with _session() as db:
        task = db.execute(select(YingdaoFileTask).where(
            YingdaoFileTask.worker_id == worker_id(),
            or_(and_(YingdaoFileTask.status == "queued", YingdaoFileTask.available_at <= now),
                and_(YingdaoFileTask.status == "leased", YingdaoFileTask.lease_expires_at <= now))
        ).order_by(YingdaoFileTask.created_at, YingdaoFileTask.task_id)
            .with_for_update(skip_locked=True).limit(1)).scalar_one_or_none()
        if task is None:
            return None
        task.status = "leased"
        task.lease_token = uuid.uuid4().hex + uuid.uuid4().hex
        task.lease_expires_at = now + timedelta(seconds=LEASE_SECONDS)
        return {"task_id": task.task_id, "instance_id": task.instance_id,
                "serial_number": task.serial_number, "lease_token": task.lease_token,
                "lease_seconds": LEASE_SECONDS}


def acknowledge(task_id, request_worker, lease_token, status, error=""):
    require_worker(request_worker)
    if status not in ("emitted", "blocked", "uncertain"):
        raise QueueError("文件交付状态不正确", 400)
    now = _now()
    with _session() as db:
        task = db.execute(select(YingdaoFileTask).where(YingdaoFileTask.task_id == task_id)
                          .with_for_update()).scalar_one_or_none()
        if task is None:
            raise QueueError("没有这个文件交付任务", 404)
        if task.worker_id != request_worker or not task.lease_token or not hmac.compare_digest(
                task.lease_token.encode(), str(lease_token or "").encode()):
            raise QueueError("文件交付租约不匹配", 409)
        if task.status in ("emitted", "uncertain"):
            if task.status == status:
                return _view(task), False
            raise QueueError("文件交付任务已结束", 409)
        if task.status == "queued" and status == "blocked":
            return _view(task), False
        if task.status != "leased":
            raise QueueError("文件交付任务尚未认领", 409)
        from yingdao.shipping_order import redact
        task.error = redact(str(error or ""))[:2000]
        task.lease_expires_at = None
        if status == "blocked":
            task.status = "queued"
            task.available_at = now + timedelta(seconds=BLOCKED_RETRY_SECONDS)
        else:
            task.status = status
            task.completed_at = now
        return _view(task), True
