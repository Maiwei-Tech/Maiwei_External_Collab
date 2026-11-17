
"""雅典娜菜单 / 聊天指令 → 影刀「领星-发货单」:输入卡与四个卡片动作。

    on_menu      点菜单 → 发输入卡
    on_lookup    「查询」→ 查库 → 是谁 → 到没到 → 确认卡
    on_confirm   「确认触发影刀」→ 重查重判 → claim → 回 toast → 线程:处理中卡 → 影刀 → 结果卡
    on_cancel    「取消」→ 已取消卡

═══════════════════════════════════════════════════════════════════
🔴 on_confirm 的回包**只有 toast,不带 card**;两次改卡都由线程串行 update_card
═══════════════════════════════════════════════════════════════════

回调回包(SDK 在处理器返回后才发出、飞书异步应用)与线程里的 REST patch 是两条
**没有顺序保证**的写路径。回包换「处理中」卡、线程换结果卡的话,结果卡可能被
「处理中」卡盖回去,而且没有任何报错。同一张卡只许一个写者。
防双击不靠「处理中」卡,靠 shipping_order.claim(在 on_confirm 里同步完成)。

⚠️ 本模块跑在长连接的后台线程里:所有处理器自己兜异常,先落日志再回卡
   (card_actions._dispatch 的兜底只会 print,门户日志页看不到)。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, Optional, Tuple

from yingdao import cards
from yingdao import shipping_order as so

logger = logging.getLogger(__name__)

ACT_LOOKUP = cards.ACT_LOOKUP
ACT_CONFIRM = cards.ACT_CONFIRM
ACT_CANCEL = cards.ACT_CANCEL
ACT_IDENTITY = cards.ACT_IDENTITY
MESSAGE_COMMAND = "重新生成发货单"

_ERROR_LINES = ["系统处理时出错了,请稍后再试或联系数字化部。"]


def _spawn(fn, *args, name="yingdao-ship-trigger") -> None:
    """起守护线程跑影刀调用。测试把它换成同步调用。"""
    threading.Thread(target=fn, args=args, name=name, daemon=True).start()


def _toast(kind: str, content: str) -> Dict[str, Any]:
    return {"toast": {"type": kind, "content": content}}


def _serial_from(payload: Dict[str, Any]) -> str:
    """form 提交走 form_value[name];个别客户端只给 input_value;确认/取消按钮走 value.serial_number。"""
    fv = payload.get("form_value") or {}
    v = fv.get(cards.INPUT_SERIAL) if isinstance(fv, dict) else None
    if not (isinstance(v, str) and v.strip()):
        iv = payload.get("input_value")
        v = iv if isinstance(iv, str) and iv.strip() else payload.get("serial_number")
    return str(v or "").strip()


def _gate(serial: str, operator: Dict[str, Any]) -> Tuple[Optional[so.Order], Optional[so.Actor],
                                                           Optional[Dict[str, Any]], str]:
    """共用的「格式 → 查库 → 是谁 → 到没到」。返回 (order, actor, 拒绝回包 or None, 命中路径)。

    顺序是刻意的:先「是谁」后「到没到」—— 无权限的人连这张单的状态都不该看到。
    """
    open_id = str((operator or {}).get("open_id") or "")
    if not so.SERIAL_RE.match(serial or ""):
        logger.info("event=yingdao.lookup.refused serial=%s open_id=%s reason=format", serial, open_id)
        return None, None, _toast("error", "审批编号格式不对,应为纯数字(例:202609010036)"), ""
    actor = so.resolve_actor(operator)
    if actor.external and not so.external_user(actor.app_id, actor.tenant_key, actor.open_id):
        logger.info("event=yingdao.lookup.refused serial=%s open_id=%s tenant_key=%s reason=external_unauthorized",
                    serial, open_id, actor.tenant_key)
        return None, actor, cards.notice_card("外部访问未授权", [
            "请先通过输入卡上的「获取访问标识」联系管理员开通权限，再发送「重新生成发货单」打开输入卡。",
        ], template="orange"), "none"
    order = so.lookup_order(serial)
    if order is None:
        logger.info("event=yingdao.lookup.refused serial=%s open_id=%s reason=not_found", serial, open_id)
        return None, None, _toast("error", "没有这个审批编号:%s" % serial), ""
    ok, why, path = so.authorize(order, actor)
    logger.info("event=yingdao.authorize serial=%s open_id=%s user_id=%s tenant_key=%s verdict=%s path=%s",
                serial, open_id, actor.user_id, actor.tenant_key, "allow" if ok else "deny", path)
    if not ok:
        logger.info("event=yingdao.lookup.refused serial=%s open_id=%s reason=unauthorized", serial, open_id)
        return order, actor, cards.notice_card(
            "无权限 · %s" % serial, [why, "", "如需代为处理,请联系数字化部。"], template="orange"), path
    refuse = so.refuse_by_state(order)
    if refuse:
        logger.info("event=yingdao.lookup.refused serial=%s open_id=%s reason=state node=%s status=%s",
                    serial, open_id, order.current_node, order.status)
        return order, actor, cards.notice_card("不能触发 · %s" % serial, [refuse], template="red"), path
    return order, actor, None, path


def on_menu(operator: Dict[str, Any], event: Dict[str, Any]) -> None:
    logger.info("event=yingdao.menu.click event_key=%s open_id=%s name=%s",
                (event or {}).get("event_key"), operator.get("open_id"), operator.get("name"))
    _send_input_card(operator, source="menu")


def _send_input_card(operator: Dict[str, Any], *, source: str) -> None:
    from feishu.service import send_card
    from yingdao import client
    from config import config

    if operator.get("app_id") != (config.get("feishu") or {}).get("app_id"):
        return
    open_id = str((operator or {}).get("open_id") or "").strip()
    if not open_id:
        return
    if so.trigger_configured():
        card = cards.input_card()
    else:
        card = cards.notice_card("影刀未配置", ["影刀未配置,请联系数字化部。"])
    kwargs = {}
    if source == "message":
        from feishu.client import _build_client
        kwargs["client"] = _build_client(timeout=8)
    res = send_card(open_id, card, receive_id_type="open_id", **kwargs)
    if not res.get("ok"):
        logger.warning("event=yingdao.%s.send_failed open_id=%s err=%s", source, open_id, res.get("error"))


def _reply_to_command(operator: Dict[str, Any]) -> None:
    try:
        _send_input_card(operator, source="message")
    except Exception as exc:
        logger.error("event=yingdao.message.send_failed open_id=%s error_type=%s",
                     operator.get("open_id"), type(exc).__name__)


def on_command(operator: Dict[str, Any], event: Dict[str, Any]) -> None:
    from config import config

    if operator.get("app_id") != (config.get("feishu") or {}).get("app_id"):
        return
    logger.info("event=yingdao.message.command app_id=%s tenant_key=%s open_id=%s message_id=%s",
                operator.get("app_id"), operator.get("tenant_key"), operator.get("open_id"), event.get("message_id"))
    
    _spawn(_reply_to_command, operator, name="yingdao-command-card")


def on_identity(payload: Dict[str, Any], operator: Dict[str, Any]) -> Dict[str, Any]:
    """只回点击人的可信标识，不读审批、不触发影刀，也不自动授予权限。"""
    from config import config

    app_id = operator.get("app_id")
    tenant_key = operator.get("tenant_key")
    open_id = operator.get("open_id")
    if (not app_id or app_id != (config.get("feishu") or {}).get("app_id")
            or not tenant_key or not open_id):
        return cards.notice_card("访问标识暂不可用", ["请在雅典娜单聊发送「重新生成发货单」，重新获取输入卡。"])
    return cards.notice_card("本人访问标识", [
        "请将以下标识提供给管理员，用于申请重新生成发货单权限。姓名仅作显示，授权以这些标识为准。",
        "app_id: %s" % app_id, "tenant_key: %s" % tenant_key, "open_id: %s" % open_id,
        "本操作不会生成发货单，也不会自动开通权限。获取后可发送「重新生成发货单」重新打开输入卡。",
    ], template="blue")


def on_lookup(payload: Dict[str, Any], operator: Dict[str, Any]) -> Dict[str, Any]:
    try:
        serial = _serial_from(payload)
        order, _actor, refusal, _path = _gate(serial, operator)
        if refusal is not None:
            return refusal
        return cards.confirm_card(order, so.approval_links(order.instance_code))
    except Exception as e:                                  # noqa: BLE001
        logger.exception("event=yingdao.lookup.error err=%s", e)
        return cards.notice_card("影刀 · 领星发货单", _ERROR_LINES)


def _patch(mid: str, card: Dict[str, Any], *, serial: str, stage: str) -> bool:
    """改卡并**检查返回值** —— service.update_card 从不抛,失败只回 ok=False;
    不看返回值的话,卡停在「处理中」(或还挂着确认按钮)而日志里什么都没有。"""
    from feishu.service import update_card

    res = update_card(mid, card)
    ok = bool((res or {}).get("ok"))
    if not ok:
        logger.warning("event=yingdao.card.update_failed serial=%s stage=%s mid=%s err=%s",
                       serial, stage, mid, (res or {}).get("error"))
    return ok


def _run_trigger(mid: str, order: so.Order, actor: so.Actor, name: str) -> None:
    """后台线程:这张卡的**唯一写者**。处理中 → 影刀 → 结果,三步串行。

    `dispatched` 标记 so.trigger 是否已返回:返回之后影刀可能已经拉起,claim 的去留
    已由 trigger 按 outcome 决定,这里**绝不能再 release** —— 否则结果卡崩一下就能立刻拉第二个 job。
    """
    sn = order.serial_number
    dispatched = False
    file_mode = False
    try:
        from yingdao import file_queue
        file_mode = file_queue.trigger_mode() == "file"
        _patch(mid, cards.processing_card(order, file_mode=file_mode), serial=sn, stage="processing")
        res = so.trigger(order, actor, actor_name=name)
        dispatched = True
        if res["outcome"] == "queued":
            task = file_queue.get_task(res["task_id"])
            _patch(mid, cards.file_result_card(order, task, actor_name=name,
                                               notified=res.get("notified", True)),
                   serial=sn, stage="result")
            return
        if file_mode:
            title = "文件任务保存结果未确认" if res["outcome"] == "unknown" else "文件任务提交失败"
            _patch(mid, cards.notice_card(title + " · " + sn, [res.get("error", ""),
                   "请联系管理员核对。" if res["outcome"] == "unknown" else "可回到菜单重新发起。"],
                   template="orange" if res["outcome"] == "unknown" else "red"),
                   serial=sn, stage="result")
            return
        _patch(mid, cards.result_card(
            order, outcome=res["outcome"], job_uuid=res.get("job_uuid", ""),
            error=res.get("error", ""), actor_name=name, notified=res.get("notified", True),
            retry_after_minutes=max(1, so.dedupe_window() // 60)), serial=sn, stage="result")
    except Exception as e:                                  # noqa: BLE001
        outcome = "unknown" if dispatched else "rejected"
        logger.exception("event=yingdao.job.result serial=%s outcome=%s error=thread_crash:%s",
                         sn, outcome, e)
        if not dispatched:
            so.release(sn)
        try:
            if file_mode:
                _patch(mid, cards.notice_card("文件交付状态暂未确认 · " + sn,
                       ["请联系数字化部核对任务，不要立即重复提交。"], template="orange"),
                       serial=sn, stage="crash_fallback")
                return
            _patch(mid, cards.result_card(order, outcome=outcome,
                                          error="系统处理时出错:%s" % e, actor_name=name),
                   serial=sn, stage="crash_fallback")
        except Exception as e2:                             # noqa: BLE001
            logger.exception("event=yingdao.card.update_failed serial=%s stage=crash_fallback err=%s", sn, e2)


def on_confirm(payload: Dict[str, Any], operator: Dict[str, Any]) -> Dict[str, Any]:
    try:
        serial = _serial_from(payload)
        order, actor, refusal, path = _gate(serial, operator)
        if refusal is not None:
            return refusal
        
        serial = order.serial_number
        granted, prev = so.claim(serial)
        logger.info("event=yingdao.claim serial=%s open_id=%s granted=%s prev_job_uuid=%s",
                    serial, actor.open_id, granted, (prev or {}).get("job_uuid"))
        if not granted:
            ago = max(0, int((time.time() - float(prev["at"])) // 60))
            left = max(1, int((so.dedupe_window() - (time.time() - float(prev["at"]))) // 60) + 1)
            if prev.get("job_uuid"):
                return _toast("warning", "%d 分钟前已触发,jobUuid=%s,%d 分钟后可再试"
                              % (ago, prev["job_uuid"], left))
            from yingdao import file_queue
            if file_queue.trigger_mode() == "file":
                return _toast("warning", "%d 分钟前已提交，请在原卡片查看文件状态" % ago)
            return _toast("warning", "%d 分钟前已发出,还在拉起中或结果未知,请等卡片更新或到影刀控制台核对" % ago)
        mid = str((operator or {}).get("open_message_id") or "")
        if not mid:
            
            logger.warning("event=yingdao.card.update_failed serial=%s stage=confirm mid= err=no_open_message_id",
                           serial)
        name = so.actor_display_name(actor, order, path)
        _spawn(_run_trigger, mid, order, actor, name)
        from yingdao import file_queue
        if file_queue.trigger_mode() == "file":
            return _toast("info", "已受理，正在提交文件任务…")
        return _toast("info", "已受理,正在拉起影刀…")
    except Exception as e:                                  # noqa: BLE001
        logger.exception("event=yingdao.confirm.error err=%s", e)
        return cards.notice_card("影刀 · 领星发货单", _ERROR_LINES)


def on_cancel(payload: Dict[str, Any], operator: Dict[str, Any]) -> Dict[str, Any]:
    """「取消」。

    🔴 **已经确认过的单不能再"取消"** —— on_confirm 只回 toast、**不换卡**,所以确认之后
       那三个按钮还在,顺手就能再点一下「取消」。旧实现会把卡改成「已取消 · 没有触发影刀」,
       而那是假的:claim 已经拿到、影刀已经在拉。更糟的是这张卡若在结果卡之后才落地,
       「没有触发影刀」就成了终局,永久留在聊天记录里,而领星里真多了一张单。
       所以已 claim 的单只回 toast、绝不换卡 —— 那张卡的唯一写者始终是后台线程。
    """
    serial = _serial_from(payload)
    if so.is_claimed(serial):
        logger.info("event=yingdao.cancel serial=%s open_id=%s result=too_late",
                    serial, (operator or {}).get("open_id"))
        return _toast("warning", "已经在拉起影刀了,取消不了 —— 请等这张卡更新出结果")
    logger.info("event=yingdao.cancel serial=%s open_id=%s result=ok",
                serial, (operator or {}).get("open_id"))
    return cards.notice_card("已取消 · %s" % serial, ["没有触发影刀。需要时回到菜单重新发起。"],
                             template="grey")


def on_file_status(payload: Dict[str, Any], operator: Dict[str, Any]) -> Dict[str, Any]:
    """查持久状态；排队时只回 toast，避免慢回包把最终状态卡盖回排队卡。"""
    from yingdao import file_queue
    try:
        actor = so.resolve_actor(operator)
        if actor.external and not so.external_user(actor.app_id, actor.tenant_key, actor.open_id):
            return _toast("error", "外部访问未授权，请联系管理员")
        task = file_queue.get_task(str(payload.get("task_id") or ""))
        if task is None:
            return _toast("error", "没有这个文件交付任务")
        owner = (bool(actor.user_id and actor.user_id == task["actor_user_id"])
                 or bool(actor.app_id and actor.tenant_key and actor.open_id
                         and (actor.app_id, actor.tenant_key, actor.open_id) ==
                         (task["creator_app_id"], task["creator_tenant_key"], task["actor_open_id"])))
        order = so.lookup_order(task["serial_number"])
        if not owner and (order is None or not so.authorize(order, actor)[0]):
            return _toast("error", "没有权限查看这个文件交付任务")
        if task["status"] in ("queued", "leased"):
            text = "等待 Windows 程序生成触发文件" if task["status"] == "queued" else "Windows 程序正在交付文件"
            if task["error"]:
                text += "：" + task["error"]
            return _toast("info", text)
        if order is None:
            order = so.Order(serial_number=task["serial_number"], instance_code=task["instance_id"],
                             status="", current_node="", initiator=task["initiator"],
                             delivery_store=task["delivery_store"], initiator_user_id=None)
        return cards.file_result_card(order, task)
    except Exception as exc:
        logger.warning("event=yingdao.file.status_failed error_type=%s", type(exc).__name__)
        return _toast("error", "暂时无法查询文件状态，请稍后重试")


def register() -> None:
    """登记到长连接的三张分发表。由 scheduler 进程在 card_actions.start() **之前**调用。"""
    from feishu import bot_menu, bot_messages, card_actions

    key = str(so._so_cfg().get("menu_event_key") or "yingdao_shipping_order").strip()
    bot_menu.register_menu(key, on_menu)
    bot_messages.register_command(MESSAGE_COMMAND, on_command)
    card_actions.register_action(ACT_LOOKUP, on_lookup)
    card_actions.register_action(ACT_CONFIRM, on_confirm)
    card_actions.register_action(ACT_CANCEL, on_cancel)
    card_actions.register_action(ACT_IDENTITY, on_identity)
    card_actions.register_action(cards.ACT_FILE_STATUS, on_file_status)
    if not so.webhook_configured():
        logger.warning("event=yingdao.notify.unconfigured serial=- text=-  "
                       "(群通知 webhook 未配置,触发照常但群里不会有记录)")
