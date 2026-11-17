
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from config import config

logger = logging.getLogger(__name__)

SERIAL_RE = re.compile(r"^\d{8,20}$")          
APPROVAL_MINIAPP_ID = "external_demo_identity"   
NORMAL_ACCOUNT = "正常"                        


@dataclass
class Order:
    serial_number: str
    instance_code: str
    status: str
    current_node: str
    initiator: str
    delivery_store: str
    initiator_user_id: Optional[str]           


@dataclass
class Actor:
    open_id: str
    user_id: Optional[str]
    name: str
    dept_paths: List[str] = field(default_factory=list)
    app_id: str = ""
    tenant_key: str = ""
    external: bool = False


def _cfg() -> dict:
    return config.get("yingdao") or {}


def _so_cfg() -> dict:
    return _cfg().get("shipping_order") or {}


def trigger_configured() -> bool:
    from yingdao import client, file_queue
    return file_queue.worker_configured() if file_queue.trigger_mode() == "file" else client.is_configured()



_engine = None
_engine_lock = threading.Lock()


def _get_engine():
    """模块内一个懒建单例,shipping_process 与 user_ids 共用(与 feishu/user_map 同款)。"""
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                from sqlalchemy import create_engine

                from db_url import build_board_db_url

                
                
                _engine = create_engine(build_board_db_url(charset=True),
                                        pool_pre_ping=True, pool_recycle=3600,
                                        connect_args={"connect_timeout": 5})
    return _engine



_SECRET_RE = re.compile(
    r"(accessKey(?:Id|Secret)=)[^&\s)]+"
    r"|(open-apis/bot/v2/hook/)[^\s)\"']+")


def redact(text) -> str:
    """第二道保险:任何要进卡片 / 群 / 日志的错误文案先把 accessKeyId / accessKeySecret 的值抹掉。
    第一道在 client.get_access_token(根本不把 str(e) 放进异常)。"""
    return _SECRET_RE.sub(lambda m: (m.group(1) or m.group(2)) + "***", str(text or ""))


def _parse_initiator_user_id(blob) -> Optional[str]:
    """raw_data → data.user_id。解析不了返回 None(只影响发起人判定,不影响查单)。"""
    try:
        d = blob if isinstance(blob, dict) else json.loads(blob)
        v = (d.get("data") or {}).get("user_id")
    except Exception:                                       # noqa: BLE001
        return None
    v = str(v or "").strip()
    return v or None


def _row_to_order(row) -> Order:
    """一行 shipping_process → Order。lookup_order 与 list_orders 共用,避免两处漂移。"""
    return Order(
        serial_number=str(row["serial_number"] or ""),
        instance_code=str(row["instance_code"] or "").strip(),
        status=str(row["status"] or "").strip().upper(),
        current_node=str(row["current_node"] or "").strip(),
        initiator=str(row["initiator"] or "").strip(),
        delivery_store=str(row["delivery_store"] or "").strip(),
        initiator_user_id=_parse_initiator_user_id(row["raw_data"]),
    )


def lookup_order(serial: str) -> Optional[Order]:
    from sqlalchemy import text

    with _get_engine().connect() as c:
        row = c.execute(text(
            "SELECT " + LIST_COLUMNS + " FROM shipping_process WHERE serial_number = :sn"
        ), {"sn": serial}).mappings().first()
    if row is None:
        return None
    return _row_to_order(row)


LIST_COLUMNS = ("serial_number, instance_code, status, current_node, initiator, "
                "delivery_store, end_time, raw_data")


def list_orders(*, actor: Actor, q: str = "", days: int = 7,
                page: int = 1, page_size: int = 20) -> Dict[str, Any]:
    """列出这个人**能触发**的单。返回 {"total": int, "items": [Order, ...]}。

    🔴 过滤口径与 `authorize` 一致,不是另一套:
        数字化部 → 全部;其他人 → 只有自己发起的。
    这样「看得见的就是能拉的」,不会出现「我看得到却拉不动」。

    🔴 认不出人(user_id 为空)又不在特权部门 → **直接返回空,不查库**。
       fail-closed:宁可让他看不到,也不能因为「没有过滤条件」而返回全部。

    状态范围只含**可能触发**的两类(PENDING@allowed_nodes 与 APPROVED)——
    作废/拒绝的单出现在列表里只会让人困惑。真正的放行判定仍由 `refuse_by_state`
    在每一行上算(它还管 allowed_nodes 的细节)。
    """
    from sqlalchemy import bindparam, text

    privileged = is_privileged(actor.dept_paths)
    if not privileged and not actor.user_id:
        return {"total": 0, "items": []}

    where = ["(status = 'APPROVED' OR (status = 'PENDING' AND current_node IN :nodes))"]
    params: Dict[str, Any] = {"nodes": list(allowed_nodes())}   

    if not privileged:
        where.append("JSON_UNQUOTE(JSON_EXTRACT(raw_data, '$.data.user_id')) = :uid")
        params["uid"] = actor.user_id

    q = (q or "").strip()
    if q:
        
        where.append("(serial_number LIKE :q OR delivery_store LIKE :q OR initiator LIKE :q)")
        params["q"] = "%%%s%%" % q
    else:
        where.append("(end_time IS NULL OR end_time >= NOW() - INTERVAL :days DAY)")
        params["days"] = int(days)

    clause = " AND ".join(where)

    def _stmt(sql: str):
        
        
        
        return text(sql).bindparams(bindparam("nodes", expanding=True))

    with _get_engine().connect() as c:
        total = c.execute(
            _stmt("SELECT COUNT(*) FROM shipping_process WHERE " + clause), params
        ).scalar() or 0
        params2 = dict(params)
        params2["limit"] = int(page_size)
        params2["offset"] = max(0, (int(page) - 1) * int(page_size))
        rows = c.execute(_stmt(
            "SELECT " + LIST_COLUMNS + " FROM shipping_process WHERE " + clause +
            " ORDER BY serial_number DESC LIMIT :limit OFFSET :offset"
        ), params2).mappings().all()

    return {"total": int(total), "items": [_row_to_order(r) for r in rows]}


def _lookup_employee(user_id: str) -> Optional[Dict[str, Any]]:
    """user_ids 按飞书 user_id 取 {name, dept, status}。"""
    from sqlalchemy import text

    with _get_engine().connect() as c:
        row = c.execute(text(
            "SELECT `姓名` AS name, `部门` AS dept, `账号状态` AS status "
            "FROM user_ids WHERE `用户 ID` = :uid LIMIT 1"
        ), {"uid": user_id}).mappings().first()
    return dict(row) if row else None




def allowed_nodes() -> List[str]:
    raw = _so_cfg().get("allowed_nodes")
    nodes = [str(x).strip() for x in (raw if isinstance(raw, list) else []) if str(x).strip()]
    return nodes or ["仓库物流审批"]


def refuse_by_state(order: Order, nodes: Optional[List[str]] = None) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    nodes = allowed_nodes() if nodes is None else nodes
    st = (order.status or "").upper()
    if st == "CANCELED":
        return "审批已作废,不能手动拉起影刀。"
    if st == "REJECTED":
        return "审批已被拒绝,不能手动拉起影刀。"
    if st == "APPROVED":
        return None
    if st == "PENDING":
        if order.current_node and order.current_node in nodes:
            return None
        return ("审批尚在「%s」,未到仓库物流环节,不能手动拉起影刀。"
                % (order.current_node or "未知"))
    return "审批状态「%s」不在可触发范围内。" % (order.status or "空")     




def approval_links(instance_code: str) -> Dict[str, str]:
    base = "https://applink.feishu.cn/client/mini_program/open"
    mobile_path = quote("pages/detail/index?instanceId=%s" % instance_code, safe="")
    pc_path = quote("pc/pages/in-process/index?instanceId=%s" % instance_code, safe="")
    return {
        "pc": "%s?mode=appCenter&appId=%s&path=%s" % (base, APPROVAL_MINIAPP_ID, pc_path),
        "mobile": "%s?appId=%s&path=%s" % (base, APPROVAL_MINIAPP_ID, mobile_path),
    }




def split_dept_paths(value) -> List[str]:
    """user_ids.部门 → 各条全路径。contact_sync 用 ASCII 逗号拼;全角逗号一并认,每段 strip。"""
    out: List[str] = []
    for path in re.split(r"[,，]", str(value or "")):
        segs = [s.strip() for s in path.split("/") if s.strip()]
        if segs:
            out.append("/".join(segs))
    return out


def privileged_departments() -> List[str]:
    raw = _so_cfg().get("privileged_departments")
    names = [str(x).strip() for x in (raw if isinstance(raw, list) else []) if str(x).strip()]
    return names or ["数字化部"]


def is_privileged(dept_paths: List[str], names: Optional[List[str]] = None) -> bool:
    """任一路径的任一段**整段相等**于特权部门名。列值只有公司名(无部门)命不中。"""
    wanted = set(privileged_departments() if names is None else names)
    for path in dept_paths or []:
        for seg in str(path).split("/"):
            if seg.strip() in wanted:
                return True
    return False




def external_user(app_id: str, tenant_key: str, open_id: str) -> Optional[Dict[str, Any]]:
    """只认主应用下明确登记的租户 + open_id；姓名只用于显示，不授予权限。"""
    main_app_id = str((config.get("feishu") or {}).get("app_id") or "").strip()
    if not main_app_id or app_id != main_app_id or not tenant_key or not open_id:
        return None
    users = _so_cfg().get("external_users") or []
    if not isinstance(users, list):
        return None
    for user in users:
        if (isinstance(user, dict) and user.get("tenant_key") == tenant_key
                and user.get("open_id") == open_id and isinstance(user.get("name"), str)
                and user["name"].strip()):
            return user
    return None


def resolve_actor(operator: Dict[str, Any]) -> Actor:
    open_id = str((operator or {}).get("open_id") or "").strip()
    user_id = str((operator or {}).get("user_id") or "").strip() or None
    app_id = str((operator or {}).get("app_id") or "").strip()
    tenant_key = str((operator or {}).get("tenant_key") or "").strip()
    app_tenant_key = str((operator or {}).get("app_tenant_key") or "").strip()
    main_app_id = str((config.get("feishu") or {}).get("app_id") or "").strip()
    if (app_id or tenant_key) and not (app_id == main_app_id and tenant_key
                                       and tenant_key == app_tenant_key):
        
        user = external_user(app_id, tenant_key, open_id)
        return Actor(open_id=open_id, user_id=None, name=user["name"].strip() if user else "",
                     app_id=app_id, tenant_key=tenant_key, external=True)
    if not user_id and open_id:
        from feishu.service import get_user_id_by_open_id

        user_id = get_user_id_by_open_id(open_id)
    if not user_id:
        logger.warning("event=yingdao.actor.no_user_id open_id=%s", open_id)
        return Actor(open_id=open_id, user_id=None, name="", dept_paths=[],
                     app_id=app_id, tenant_key=tenant_key)
    emp: Optional[Dict[str, Any]] = None
    try:
        emp = _lookup_employee(user_id)
    except Exception as e:                                  # noqa: BLE001
        logger.warning("event=yingdao.actor.lookup_failed user_id=%s err=%s", user_id, e)
    name = str((emp or {}).get("name") or "").strip()
    if not emp or str(emp.get("status") or "").strip() != NORMAL_ACCOUNT:
        return Actor(open_id=open_id, user_id=user_id, name=name, dept_paths=[],
                     app_id=app_id, tenant_key=tenant_key)
    return Actor(open_id=open_id, user_id=user_id, name=name,
                 dept_paths=split_dept_paths(emp.get("dept")),
                 app_id=app_id, tenant_key=tenant_key)


def actor_from_portal_user(user) -> Actor:
    """门户入口的认人:人已经登录,不走飞书回调那条链。

    与 `resolve_actor`(飞书那条)的区别只在「怎么拿到 user_id」:
      飞书  open_id → 通讯录反查 → user_id
      门户  User.username(normalized phone)→ user_map → user_id

    🔴 **部门仍查业务库**(与飞书同一个数据源),不用门户自己的 `user.departments` ——
       两个入口的「数字化部」必须是同一个定义,否则会出现「飞书能拉、网页不能拉」
       这种极难定位的不一致。

    🔴 **open_id 置空。** 门户这条路拿不到雅典娜作用域的 open_id,而 `authorize` 的
       第二条路正是拿 open_id 比;置空让它自然走不到,只走 user_id 那条。
    """
    from feishu.user_map import get_feishu_uid

    username = str(getattr(user, "username", "") or "").strip()
    name = str(getattr(user, "full_name", "") or "").strip() or username
    user_id = get_feishu_uid(username) if username else None
    if not user_id:
        logger.warning("event=yingdao.actor.no_feishu_uid username=%s source=portal", username)
        return Actor(open_id="", user_id=None, name=name, dept_paths=[])

    emp = None
    try:
        emp = _lookup_employee(user_id)
    except Exception as e:                                  # noqa: BLE001
        logger.warning("event=yingdao.actor.lookup_failed user_id=%s err=%s", user_id, e)
    if not emp or str(emp.get("status") or "").strip() != NORMAL_ACCOUNT:
        return Actor(open_id="", user_id=user_id, name=name, dept_paths=[])
    return Actor(open_id="", user_id=user_id,
                 name=str(emp.get("name") or "").strip() or name,
                 dept_paths=split_dept_paths(emp.get("dept")))


def authorize(order: Order, actor: Actor) -> Tuple[bool, str, str]:
    """→ (通过?, 拒绝原因, 命中路径 initiator / department / external / none)。"""
    if actor.external:
        
        if external_user(actor.app_id, actor.tenant_key, actor.open_id):
            return True, "", "external"
        return False, "外部用户尚未获得重新生成发货单的权限，请获取访问标识后联系管理员。", "none"
    if order.initiator_user_id:
        if actor.user_id and actor.user_id == order.initiator_user_id:
            return True, "", "initiator"
        if actor.open_id:
            from feishu.service import get_open_id_by_user_id

            if get_open_id_by_user_id(order.initiator_user_id) == actor.open_id:
                return True, "", "initiator"
    if is_privileged(actor.dept_paths):
        return True, "", "department"
    
    return False, ("只有这张发货审批的发起人本人,或%s成员,才能手动拉起影刀。"
                   % "、".join(privileged_departments())), "none"


def actor_display_name(actor: Actor, order: Order, path: str) -> str:
    if path == "external" and actor.name:
        return actor.name + "（外部用户）"
    if actor.name:
        return actor.name
    if path == "initiator" and order.initiator:
        return order.initiator
    return (actor.open_id or "")[-6:] or "-"






_claims: Dict[str, Dict[str, Any]] = {}
_claims_lock = threading.Lock()


def reset_claims() -> None:
    with _claims_lock:
        _claims.clear()


def dedupe_window() -> int:
    try:
        return int(_so_cfg().get("dedupe_window_seconds") or 300)
    except (TypeError, ValueError):
        return 300


def claim(serial: str) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """为编号抢占一次触发资格。(抢到?, 窗口内已有的记录)。🔴 只在门禁全过之后才调。"""
    now = time.time()
    win = dedupe_window()
    with _claims_lock:
        for k, rec in list(_claims.items()):
            if now - rec["at"] > win:
                del _claims[k]
        prev = _claims.get(serial)
        if prev is not None:
            return False, dict(prev)
        _claims[serial] = {"at": now, "job_uuid": None}
        return True, None


def is_claimed(serial: str) -> bool:
    """窗口内有没有人已经抢过这个编号。**只读**,不占坑 —— 给 on_cancel 判「还能不能取消」用。"""
    now = time.time()                           
    win = dedupe_window()
    with _claims_lock:
        rec = _claims.get(serial)
        return rec is not None and (now - rec["at"]) <= win


def release(serial: str) -> None:
    """只在 outcome=rejected(影刀明确没建 job)时调;unknown 绝不释放。"""
    with _claims_lock:
        _claims.pop(serial, None)


def remember_job(serial: str, job_uuid: Optional[str]) -> None:
    with _claims_lock:
        rec = _claims.get(serial)
        if rec is not None:
            rec["job_uuid"] = job_uuid




def webhook_configured() -> bool:
    w = str(_cfg().get("notify_webhook") or "").strip()
    return bool(w) and not w.startswith("REPLACE_ME")


def notify_text(order: Order, actor_name: str, res: Dict[str, Any],
                *, source: str = "雅典娜菜单") -> str:
    """与 feishu_app1 自动触发的通知**同格式**,只多「触发:手动 …」那行,方便同一个群里对账。"""
    from yingdao.cards import bj_now

    outcome = res.get("outcome")
    if outcome in ("queued", "emitted", "uncertain"):
        head = {"queued": "📥 影刀文件任务已排队（领星-发货单）",
                "emitted": "📄 影刀触发文件已生成（领星-发货单）",
                "uncertain": "⚠️ 影刀文件交付需核对（领星-发货单）"}[outcome]
        return "\n".join([
            head, "审批单号：%s" % order.serial_number,
            "发货店铺：%s" % (order.delivery_store or "-"),
            "发起人：%s" % (order.initiator or "-"), "实例ID：%s" % order.instance_code,
            "交付任务：%s" % (res.get("task_id") or "-"),
            "触发：手动 · %s · 触发人 %s" % (source, actor_name or "-"),
            ("等待 Windows 程序生成触发文件。" if outcome == "queued" else
             "文件已交付；发货单是否建成请到领星查看。" if outcome == "emitted" else
             "已停止自动重发，请核对触发文件及领星发货单。错误：%s" % res.get("error", "")),
            "时间：%s" % bj_now(),
        ])
    head = {"ok": "🤖 影刀任务已拉起（领星-发货单）",
            "unknown": "⚠️ 影刀任务结果未知（领星-发货单）"}.get(outcome, "❌ 影刀任务启动失败（领星-发货单）")
    if outcome == "ok":
        tail = "jobUuid：%s" % (res.get("job_uuid") or "-")
    elif outcome == "unknown":
        tail = "错误：请求超时,任务可能已拉起,请到影刀控制台核对(%s)" % (res.get("error") or "-")
    else:
        tail = "错误：%s" % (res.get("error") or "-")
    return "\n".join([
        head,
        "审批单号：%s" % order.serial_number,
        "发货店铺：%s" % (order.delivery_store or "-"),
        "发起人：%s" % (order.initiator or "-"),
        "实例ID：%s" % order.instance_code,
        tail,
        
        "触发：手动 · %s · 触发人 %s" % (source, actor_name or "-"),
        "时间：%s" % bj_now(),
    ])


def notify_group(text: str, *, serial: str = "") -> bool:
    """群自定义机器人 webhook。best-effort:失败只打 WARNING(带完整文案,便于人工补发)。"""
    if not webhook_configured():
        logger.warning("event=yingdao.notify.unconfigured serial=%s text=%r", serial, text)
        return False
    webhook = str(_cfg().get("notify_webhook")).strip()
    try:
        import requests

        r = requests.post(webhook, json={"msg_type": "text", "content": {"text": text}}, timeout=10)
        ok = (r.json() or {}).get("code") == 0
    except Exception as e:                                  # noqa: BLE001
        
        logger.warning("event=yingdao.notify.failed serial=%s err=%s text=%r",
                       serial, redact("%s: %s" % (type(e).__name__, e)), text)
        return False
    if not ok:
        logger.warning("event=yingdao.notify.failed serial=%s resp=%s text=%r",
                       serial, (getattr(r, "text", "") or "")[:200], text)
    return ok




def enqueue_file(order: Order, actor: Actor, *, actor_name: str = "",
                 source: str = "雅典娜菜单", creator_portal_user_id=None) -> Dict[str, Any]:
    """每次获准的人工补拉创建独立任务；永不调用影刀云 API。"""
    from yingdao import file_queue
    name = actor_name or actor.name or (actor.open_id or "")[-6:]
    try:
        task = file_queue.enqueue(order, actor, actor_name=name, source=source,
                                  creator_portal_user_id=creator_portal_user_id)
    except Exception as e:
        rejected = isinstance(e, file_queue.QueueError)
        if rejected:
            release(order.serial_number)
        error = (redact(str(e)) if rejected else
                 "文件任务保存结果未确认，请联系管理员核对，不要立即重复提交")
        logger.warning("event=yingdao.file.enqueue_failed serial=%s error_type=%s",
                       order.serial_number, type(e).__name__)
        return {"outcome": "rejected" if rejected else "unknown",
                "job_uuid": "", "error": error, "notified": False}
    remember_job(order.serial_number, None)
    res = {"outcome": "queued", "task_id": task["task_id"], "status": "queued",
           "job_uuid": "", "error": ""}
    logger.info("event=yingdao.file.queued serial=%s task_id=%s source=%s",
                order.serial_number, task["task_id"], source)
    res["notified"] = notify_group(notify_text(order, name, res, source=source), serial=order.serial_number)
    return res


def notify_file_delivery(task):
    order = Order(serial_number=task["serial_number"], instance_code=task["instance_id"],
                  status="", current_node="", initiator=task["initiator"],
                  delivery_store=task["delivery_store"], initiator_user_id=task["actor_user_id"])
    res = {"outcome": task["status"], "task_id": task["task_id"], "error": task["error"]}
    return notify_group(notify_text(order, task["actor_name"], res, source=task["source"]),
                        serial=order.serial_number)


def trigger(order: Order, actor: Actor, *, actor_name: str = "",
            source: str = "雅典娜菜单", creator_portal_user_id=None) -> Dict[str, Any]:
    """调影刀 + 按结果处理 claim + 群通知。永不抛。

    返回 {"outcome": ok|rejected|unknown, "job_uuid", "error", "notified"}。
    """
    from yingdao import client, file_queue

    if file_queue.trigger_mode() == "file":
        return enqueue_file(order, actor, actor_name=actor_name, source=source,
                            creator_portal_user_id=creator_portal_user_id)

    robot = str(_so_cfg().get("robot_uuid") or "").strip()
    params = [{"name": "instance_id", "value": order.instance_code, "type": "str"}]
    name = actor_name or actor.name or (actor.open_id or "")[-6:]
    try:
        data = client.start_job(robot, params)
        res: Dict[str, Any] = {"outcome": "ok", "job_uuid": str(data.get("jobUuid") or ""), "error": ""}
    except client.YingdaoUnknownResult as e:
        res = {"outcome": "unknown", "job_uuid": "", "error": str(e)}
    except client.YingdaoError as e:
        res = {"outcome": "rejected", "job_uuid": "", "error": str(e)}
    except Exception as e:                                  # noqa: BLE001  没预料到的错 = 没发出去
        res = {"outcome": "rejected", "job_uuid": "", "error": "%s: %s" % (type(e).__name__, e)}
    res["error"] = redact(res["error"])                     

    if res["outcome"] == "rejected":
        release(order.serial_number)
    else:
        remember_job(order.serial_number, res["job_uuid"] or None)

    log = logger.info if res["outcome"] == "ok" else logger.warning
    log("event=yingdao.job.result serial=%s instance=%s open_id=%s name=%s source=%s "
        "outcome=%s job_uuid=%s error=%s",
        order.serial_number, order.instance_code, actor.open_id, name, source,
        res["outcome"], res["job_uuid"], res["error"][:200])

    res["notified"] = notify_group(notify_text(order, name, res, source=source),
                                   serial=order.serial_number)
    return res
