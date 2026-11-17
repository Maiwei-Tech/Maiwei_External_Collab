"""补资料卡片及持久发件箱。只由 scheduler 消费；发送结果不明时不盲目重发。"""
from __future__ import annotations

from datetime import timedelta
import os
import re
from urllib.parse import urlsplit

from sqlalchemy import or_, select, update

from config import config
from fba_automation import jobs
from fba_automation.errors import AutomationError
from fba_inbound.db_retry import retry_deadlock
from . import material_requests as service
from .online_tables import requests

ACTION = "fba_invoice_materials"
PAGE_SIZE = 8


def _plain(value):
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", str(value or ""))[:200]


def render(row, page=0):
    feedback = row["payload"].get("feedback") or {}
    entries = feedback.get("entries", []) if feedback.get("display", True) else []
    return _render(row, page, entries[-1].get("view") if entries else None)


def render_result(row, entry):
    """独立结果卡只展示这一轮的已确认结果，不提供再次生成操作。"""
    return _render(row, 0, entry["view"], result=True)


def _render(row, page, view, *, result=False):
    payload, state = row["payload"], row["status"]
    stage = view.get("stage") if view else None
    missing = stage == "missing" if view else state == service.WAITING
    source_failed = state == "SOURCE_FAILED" and (not view or stage == "failed")
    issues = (view.get("issues") or []) if missing and view else (payload.get("issues") or [])
    groups = {}
    for issue in issues:
        groups.setdefault(issue["sku"], []).append(issue)
    pages = max(1, (len(groups) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(0, page), pages - 1)
    titles = {service.WAITING: "发票资料待补齐", "SOURCE_FAILED": "发票恢复未完成",
              "QUEUED": "已提交重新检查资料", "DISPATCHED": "正在重新检查资料", "DONE": "发票已生成",
              "SUPERSEDED": "资料检查已更新"}
    feedback_titles = {"queued": "已提交重新检查资料", "checking": "正在检查发票资料",
        "generating": "正在生成发票", "returning": "正在回传原审批",
        "success": "发票已生成并回传原审批", "missing": "发票资料待补齐",
        "failed": "发票处理未完成", "delivery_failed": "发票已生成，回传审批失败",
        "delivery_unknown": "发票回传结果待核实", "file_only": "发票已生成，尚未确认回传",
        "superseded": "资料检查已更新"}
    title = (view.get("title") or feedback_titles.get(stage, "发票资料状态")) if view else titles.get(state, "发票资料状态")
    success = stage == "success" if view else state == "DONE"
    body = [{"tag": "markdown", "content": f"**{_plain(payload.get('shopName'))}** · {_plain(payload.get('department'))} · {_plain(payload.get('country'))}\n审批：{_plain(payload.get('serialNumber') or '未关联审批')}"}]
    if missing:
        instruction = "请修改在线表中的首条匹配记录，并在原资料卡片中重新检查。" if result else "请修改在线表中的首条匹配记录，完成后点击下方按钮重新检查。"
        description = _plain(view["detail"]) if view and view.get("detail") else f"有 **{len(groups)} 个 SKU** 需要补资料。"
        body.append({"tag": "markdown", "content": description + "\n" + instruction})
        for sku, items in list(groups.items())[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
            fields = "；".join(_plain(i.get("label") or i["field"]) + "：" + _plain(i["reason"]) for i in items)
            body.append({"tag": "markdown", "content": f"**{_plain(sku)}**\n{fields}"})
        if result and len(groups) > PAGE_SIZE:
            body.append({"tag": "markdown", "content": f"本卡仅显示前 {PAGE_SIZE} 个 SKU；完整缺项请到原资料卡片或门户查看。"})
    elif view:
        details = {"queued": "已提交重新检查，正在等待处理。", "checking": "正在读取并检查最新在线资料。",
            "generating": "正在生成发票文件。", "returning": "发票已生成，正在回传原审批。",
            "success": "发票已生成并已回传原审批。", "failed": "本次处理未完成，请查看原因后处理。",
            "delivery_failed": "发票已生成，但回传原审批失败。",
            "delivery_unknown": "发票已生成，回传原审批的结果暂未确认。请先核实，避免重复发送。",
            "file_only": "发票已生成，尚未确认回传原审批。", "superseded": "本轮检查已更新，请查看最新状态。"}
        description = _plain(view["detail"]) if view.get("detail") else details.get(stage, "请查看此票最新状态。")
        body.append({"tag": "markdown", "content": description})
    elif state == "SOURCE_FAILED":
        body.append({"tag": "markdown", "content": _plain(payload.get("sourceError")) + "\n处理上述原因后可重新检查，上一轮缺项不代表本次检查结果。"})
    elif state in {"QUEUED", "DISPATCHED"}:
        body.append({"tag": "markdown", "content": "正在按最新在线资料检查并生成，结果会更新到此卡片。"})
    elif state == "DONE":
        body.append({"tag": "markdown", "content": "产品资料已通过校验，发票文件已生成。请在门户查看文件和审批评论状态。"})
    else:
        body.append({"tag": "markdown", "content": "请查看此票最新资料检查状态。"})
    if view:
        times = []
        if view.get("submitted_at"):
            times.append("提交时间：" + _plain(view["submitted_at"]))
        if view.get("completed_at"):
            times.append("完成时间：" + _plain(view["completed_at"]))
        if view.get("filename"):
            times.append("发票文件：" + _plain(view["filename"]))
        if times:
            body.append({"tag": "markdown", "content": "\n".join(times)})

    def callback(text, **extra):
        return {"tag": "button", "text": {"tag": "plain_text", "content": text},
                "type": "primary_filled" if not extra else "default", "width": "fill",
                "behaviors": [{"type": "callback", "value": {"act": ACTION, "requestId": row["id"], **extra}}]}

    if not result and (missing or source_failed):
        body.append(callback("已补齐，重新生成" if missing else "重新检查资料"))
    if missing or (not result and source_failed):
        
        products = (payload.get("source") or {}).get("products") or {}
        url = next((i.get("url") for i in issues if i.get("url")), None) if missing else None
        if not url:
            url = next((p.get("url") for p in products.values() if p.get("url")), None)
        if url:
            body.append({"tag": "button", "text": {"tag": "plain_text", "content": "打开在线产品资料表"},
                         "type": "default", "width": "fill", "behaviors": [{"type": "open_url", "default_url": url}]})
    if not result and missing and pages > 1:
        body.append({"tag": "markdown", "content": f"缺项清单第 {page + 1}/{pages} 页"})
        if page:
            body.append(callback("上一页", page=page - 1))
        if page + 1 < pages:
            body.append(callback("下一页", page=page + 1))
    approval_url = view.get("approval_url") if view else None
    if approval_url:
        parsed = urlsplit(approval_url)
        if parsed.scheme == "https" and parsed.hostname == "applink.feishu.cn" and not parsed.username and not parsed.password:
            behavior = {"type": "open_url", "default_url": approval_url, "pc_url": approval_url}
            mobile_url = view.get("approval_mobile_url")
            mobile = urlsplit(mobile_url or "")
            if mobile.scheme == "https" and mobile.hostname == "applink.feishu.cn" and not mobile.username and not mobile.password:
                behavior.update(ios_url=mobile_url, android_url=mobile_url)
            body.append({"tag": "button", "text": {"tag": "plain_text", "content": "查看原审批"},
                         "type": "default", "width": "fill", "behaviors": [behavior]})
    base = os.environ.get("FBA_AUTOMATION_PUBLIC_BASE_URL", "").strip().rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password:
        body.append({"tag": "button", "text": {"tag": "plain_text", "content": "在门户查看发票"},
                     "type": "default", "width": "fill", "behaviors": [{"type": "open_url",
                     "default_url": f"{base}/#/fba-invoice/index?invoice={row['invoice_id']}"}]})
    def block(elements, color):
        return {"tag": "column_set", "flex_mode": "none", "background_style": color,
                "columns": [{"tag": "column", "width": "weighted", "weight": 1,
                             "padding": "12px", "elements": elements}]}
    context, detail = body[0], [element for element in body[1:] if element["tag"] != "button"]
    buttons = [element for element in body if element["tag"] == "button"]
    if buttons and not any(b["type"] == "primary_filled" for b in buttons):
        buttons[0]["type"] = "primary_filled"
    return {"schema": "2.0", "config": {"update_multi": True, "enable_forward": False,
            "summary": {"content": title}},
            "header": {"title": {"tag": "plain_text", "content": title},
                       "subtitle": {"tag": "plain_text", "content": "迈为 · 发票资料检查"},
                       "icon": {"tag": "standard_icon", "token": "demoexternalidentifier0006"},
                       "template": "green" if success else "orange"},
            "body": {"direction": "vertical", "padding": "12px 12px 20px 12px",
                     "elements": [block([context], "grey-50"), block(detail, "green-50" if success else "yellow-50"), *buttons]}}


def handle(payload, operator):
    expected = (config.get("feishu") or {}).get("app_id")
    if not expected or operator.get("app_id") != expected:
        return {"toast": {"type": "error", "content": "请使用指定通知机器人的原始卡片"}}
    from listing.db import get_db_engine
    engine = get_db_engine()
    try:
        row = service.get(engine, str(payload.get("requestId") or ""))
        if not row or not (operator.get("user_id") == row["owner_uid"] or
                           operator.get("open_id") and operator["open_id"] == row["recipient_open_id"]):
            raise AutomationError("FORBIDDEN", "只有本票资料负责人可以操作")
        if "page" in payload:
            page = int(payload["page"])
            return {"card": render(row, page), "toast": {"type": "info", "content": "已切换缺项清单"}}
        changed = service.resume(engine, row["id"], actor_uid=operator.get("user_id"),
                                 actor_open_id=operator.get("open_id"), notify_result=True)
        current = service.get(engine, row["id"])
        if not current:
            raise AutomationError("STATE_CHANGED", "资料状态已更新，请在门户查看最新状态")
        return {"card": render(current), "toast": {"type": "success" if changed else "info",
                "content": "已提交重新检查" if changed else "此请求已提交，请查看最新状态"}}
    except (AutomationError, ValueError) as error:
        return {"toast": {"type": "error", "content": str(error)[:200]}}


def register():
    from feishu.card_actions import register_action
    register_action(ACTION, handle)


@retry_deadlock
def claim(engine):
    with engine.begin() as conn:
        stamp = jobs.db_now(conn)
        expired = requests.c.notification_until < stamp
        
        conn.execute(update(requests).where(requests.c.notification_state == "SENDING", expired,
                                           requests.c.message_id.is_(None)).values(
            notification_state="UNKNOWN", notification_error="发送进程中断，结果未知，请核实消息后处理", updated_at=stamp))
        conn.execute(update(requests).where(requests.c.notification_state == "SENDING", expired,
                                           requests.c.message_id.is_not(None)).values(
            notification_state="PENDING", notification_until=None, updated_at=stamp))
        row = conn.execute(select(requests).where(requests.c.notification_state == "PENDING",
                         or_(requests.c.notification_until.is_(None), requests.c.notification_until <= stamp))
                           .order_by(requests.c.updated_at).limit(1).with_for_update(skip_locked=True)).mappings().first()
        if not row:
            return None
        values = dict(notification_state="SENDING", notification_attempts=row["notification_attempts"] + 1,
                      notification_until=stamp + timedelta(minutes=2), updated_at=stamp)
        conn.execute(update(requests).where(requests.c.id == row["id"]).values(**values))
        return {**row, **values}


def _recipient(client, uid):
    if uid.startswith("portal:"):
        raise ValueError("此门户账号未关联飞书用户，请在门户补资料后恢复")
    from lark_oapi.api.contact.v3 import GetUserRequest
    response = client.contact.v3.user.get(GetUserRequest.builder().user_id(uid).user_id_type("user_id").build())
    user = getattr(getattr(response, "data", None), "user", None)
    if not response.success() or not getattr(user, "open_id", None):
        raise ValueError("雅典娜应用无法解析本票负责人的飞书身份，请核对通讯录权限")
    return user.open_id


def deliver(engine):
    row = claim(engine)
    if not row:
        return False
    with engine.connect() as conn:
        unresolved = conn.execute(select(requests.c.id).where(
            requests.c.invoice_id == row["invoice_id"], requests.c.owner_uid == row["owner_uid"],
            requests.c.id != row["id"], requests.c.message_id.is_(None),
            requests.c.notification_state.in_(["SENDING", "UNKNOWN"])).limit(1)).first()
    if unresolved and not row["message_id"]:
        with engine.begin() as conn:
            conn.execute(update(requests).where(requests.c.id == row["id"],
                         requests.c.notification_state == "SENDING",
                         requests.c.notification_attempts == row["notification_attempts"]).values(
                notification_state="UNKNOWN", notification_error="上一轮卡片发送结果尚待核实，请在门户继续操作或联系管理员",
                notification_until=None))
        return True
    result = None
    try:
        from feishu.client import get_verified_athena_client
        from feishu.service import send_card, update_card
        client = get_verified_athena_client()
        
        if not row["message_id"]:
            with engine.connect() as conn:
                previous = conn.execute(select(requests.c.message_id, requests.c.recipient_open_id).where(
                    requests.c.invoice_id == row["invoice_id"], requests.c.owner_uid == row["owner_uid"],
                    requests.c.message_id.is_not(None)).order_by(requests.c.invoice_attempt.desc()).limit(1)).first()
            if previous:
                row["message_id"], row["recipient_open_id"] = previous
        if not row["recipient_open_id"]:
            row["recipient_open_id"] = _recipient(client, row["owner_uid"])
        with engine.begin() as conn:
            conn.execute(update(requests).where(requests.c.id == row["id"]).values(
                recipient_open_id=row["recipient_open_id"], message_id=row["message_id"]))
        current = service.get(engine, row["id"])
        if current["status"] == "SUPERSEDED":
            result = {"ok": True}
        elif row["message_id"]:
            result = update_card(row["message_id"], render(current), client=client)
        else:
            result = send_card(row["recipient_open_id"], render(current), "open_id", client=client, message_uuid=row["id"])
            if result.get("ok") and not result.get("message_id"):
                result = {"ok": False, "uncertain": True}
    except Exception as error:  
        result = {"ok": False, "code": -2, "error": type(error).__name__}
    state = "SENT" if result.get("ok") else "UNKNOWN" if result.get("uncertain") else (
        "PENDING" if row["notification_failures"] < 2 else "FAILED")
    values = dict(notification_state=state, notification_failures=0 if result.get("ok") else row["notification_failures"] + 1,
                  notification_error=None if result.get("ok") else
                  f"通知处理失败（{result.get('code', -1)}），请在门户查看或联系管理员核实")
    if result.get("message_id"):
        values["message_id"] = result["message_id"]
    with engine.begin() as conn:
        values["notification_until"] = jobs.db_now(conn) + timedelta(minutes=1) if state == "PENDING" else None
        current = conn.execute(select(requests).where(requests.c.id == row["id"])
                               .with_for_update()).mappings().one()
        
        if current["notification_attempts"] == row["notification_attempts"]:
            if current["status"] != row["status"] or current["notification_state"] != "SENDING":
                if result.get("uncertain") and not current["message_id"]:
                    values["notification_state"] = "UNKNOWN"
                elif result.get("message_id") or current["message_id"]:
                    values["notification_state"] = "NONE" if current["status"] == "SUPERSEDED" else "PENDING"
                else:
                    values["notification_state"] = current["notification_state"]
                values["notification_until"] = None
            conn.execute(update(requests).where(requests.c.id == row["id"]).values(**values))
        if result.get("message_id"):
            conn.execute(update(requests).where(requests.c.id == row["id"]).values(message_id=result["message_id"]))
            latest = conn.execute(select(requests).where(requests.c.invoice_id == row["invoice_id"], requests.c.status != "GENERATED")
                                  .order_by(requests.c.invoice_attempt.desc()).limit(1)).mappings().first()
            if latest and latest["id"] != row["id"] and latest["owner_uid"] == row["owner_uid"]:
                conn.execute(update(requests).where(requests.c.id == latest["id"], requests.c.message_id.is_(None)).values(
                    message_id=result["message_id"], recipient_open_id=row["recipient_open_id"], notification_state="PENDING"))
    return True
