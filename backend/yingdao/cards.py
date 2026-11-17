
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import datetime as _dt
from typing import Any, Dict, List


ACT_LOOKUP = "yd_ship_lookup"
ACT_CONFIRM = "yd_ship_confirm"
ACT_CANCEL = "yd_ship_cancel"
ACT_IDENTITY = "yd_ship_identity"
ACT_FILE_STATUS = "yd_ship_file_status"

FORM_NAME = "yd_ship_form"
INPUT_SERIAL = "serial_number"


def bj_now() -> str:
    """See the collaboration README for environment and data scope."""
    tz = _dt.timezone(_dt.timedelta(hours=8))
    return _dt.datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S")


def _md(text: str) -> Dict[str, Any]:
    return {"tag": "div", "text": {"tag": "lark_md", "content": text}}


def _card(title: str, template: str, elements: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "config": {"wide_screen_mode": True},
        "header": {"title": {"tag": "plain_text", "content": title}, "template": template},
        "elements": elements,
    }


def _facts(order) -> Dict[str, Any]:
    pairs = [
        ("审批编号", getattr(order, "serial_number", "")),
        ("发货店铺", getattr(order, "delivery_store", "")),
        ("发起人", getattr(order, "initiator", "")),
        ("当前节点", getattr(order, "current_node", "")),
        ("状态", getattr(order, "status", "")),
        ("实例ID", getattr(order, "instance_code", "")),
    ]
    return {"tag": "div",
            "fields": [{"is_short": True,
                        "text": {"tag": "lark_md", "content": "**%s**\n%s" % (k, v or "-")}}
                       for k, v in pairs]}


def input_card() -> Dict[str, Any]:
    return _card("影刀 · 领星发货单", "blue", [
        _md("输入发货审批编号(例:202609010036),下一步会先让你确认再拉起。"),
        {
            "tag": "form",
            "name": FORM_NAME,
            "elements": [
                {
                    "tag": "input",
                    "name": INPUT_SERIAL,
                    "label": {"tag": "plain_text", "content": "发货审批编号"},
                    "label_position": "top",
                    "placeholder": {"tag": "plain_text", "content": "例:202609010036"},
                    "max_length": 20,
                },
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "查询"},
                    "type": "primary",
                    "action_type": "form_submit",
                    "name": "lookup",
                    "value": {"act": ACT_LOOKUP},
                },
            ],
        },
        {"tag": "action", "actions": [
            {"tag": "button", "text": {"tag": "plain_text", "content": "获取访问标识"},
             "type": "default", "value": {"act": ACT_IDENTITY}},
        ]},
    ])


def confirm_card(order, links: Dict[str, str]) -> Dict[str, Any]:
    sn = getattr(order, "serial_number", "")
    return _card("确认触发影刀 · %s" % sn, "orange", [
        _facts(order),
        {"tag": "hr"},
        _md("确认后影刀会去领星建发货单,请核对是这张单。"),
        {
            "tag": "action",
            "actions": [
                {"tag": "button", "text": {"tag": "plain_text", "content": "确认触发影刀"},
                 "type": "primary", "value": {"act": ACT_CONFIRM, "serial_number": sn}},
                {"tag": "button", "text": {"tag": "plain_text", "content": "取消"},
                 "type": "default", "value": {"act": ACT_CANCEL, "serial_number": sn}},
                {"tag": "button", "text": {"tag": "plain_text", "content": "查看审批"},
                 "type": "default",
                 "url": links["pc"],
                 "multi_url": {"url": links["mobile"], "pc_url": links["pc"],
                               "android_url": links["mobile"], "ios_url": links["mobile"]}},
            ],
        },
    ])


def processing_card(order, *, file_mode=False) -> Dict[str, Any]:
    if file_mode:
        return _card("正在提交文件任务 · %s" % getattr(order, "serial_number", ""), "blue", [
            _facts(order), {"tag": "hr"}, _md("正在保存交付任务，完成后这张卡会更新。")])
    return _card("正在拉起影刀 · %s" % getattr(order, "serial_number", ""), "blue", [
        _facts(order), {"tag": "hr"}, _md("正在拉起影刀,完成后这张卡会更新。")])


def result_card(order, *, outcome: str, job_uuid: str = "", error: str = "",
                actor_name: str = "", at: str = "", notified: bool = True,
                retry_after_minutes: int = 10) -> Dict[str, Any]:
    sn = getattr(order, "serial_number", "")
    at = at or bj_now()
    who = actor_name or "-"
    if outcome == "ok":
        title, tpl = "✅ 影刀已拉起 · %s" % sn, "green"
        line = "**jobUuid**:%s\n**触发人**:%s\n**时间**:%s" % (job_uuid or "-", who, at)
    elif outcome == "unknown":
        title, tpl = "⚠️ 影刀结果未知 · %s" % sn, "orange"
        
        
        line = ("**错误**:%s\n**触发人**:%s\n**时间**:%s\n"
                "影刀可能已经拉起。请到领星确认发货单建成了没有 —— 没建成的话,"
                "%d 分钟后可以再点一次。"
                % (error or "请求超时", who, at, retry_after_minutes))
    else:
        title, tpl = "❌ 影刀启动失败 · %s" % sn, "red"
        line = ("**错误**:%s\n**触发人**:%s\n**时间**:%s\n可回到菜单重新发起。"
                % (error or "-", who, at))
    elements: List[Dict[str, Any]] = [_facts(order), {"tag": "hr"}, _md(line)]
    if not notified:
        elements.append({"tag": "note",
                         "elements": [{"tag": "plain_text", "content": "⚠ 群通知未送达"}]})
    return _card(title, tpl, elements)


def notice_card(title: str, lines: List[str], template: str = "red") -> Dict[str, Any]:
    """处理不了 / 拒绝时回的说明卡。**不留按钮**。"""
    return _card(title, template, [_md("\n".join(lines))])


def file_result_card(order, task, *, actor_name="", notified=True):
    status = task.get("status", "queued")
    sn = getattr(order, "serial_number", "")
    title, tpl, line = {
        "queued": ("文件任务已排队", "blue", "等待 Windows 程序生成触发文件；电脑离线时任务会保留。"),
        "leased": ("正在生成触发文件", "blue", "Windows 程序已领取任务，正在交付文件。"),
        "emitted": ("触发文件已生成", "green", "文件已交付。发货单是否建成，请到领星查看。"),
        "uncertain": ("文件交付需核对", "orange", "已停止自动重发，请先核对触发文件及领星发货单，再决定是否重新提交。"),
    }.get(status, ("文件交付需核对", "orange", "请联系数字化部核对任务状态。"))
    elements = [_facts(order), {"tag": "hr"}, _md(
        "%s\n**交付任务**：%s\n**触发人**：%s\n**时间**：%s" %
        (line, task.get("task_id", "-"), actor_name or task.get("actor_name") or "-", bj_now()))]
    if task.get("error"):
        elements.append(_md("**交付提示**：%s" % task["error"]))
    if status in ("queued", "leased"):
        elements.append({"tag": "action", "actions": [{
            "tag": "button", "text": {"tag": "plain_text", "content": "查看文件状态"},
            "type": "default", "value": {"act": ACT_FILE_STATUS, "task_id": task["task_id"]}}]})
    if not notified:
        elements.append({"tag": "note", "elements": [
            {"tag": "plain_text", "content": "⚠ 群通知未送达"}]})
    return _card("%s · %s" % (title, sn), tpl, elements)
