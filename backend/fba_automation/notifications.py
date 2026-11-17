"""用户指定群机器人的错误通知；持久事件最多尝试三次，不递归告警。"""
from __future__ import annotations

import logging
import os
import re
from datetime import timedelta
from urllib.parse import urlparse

import requests
from sqlalchemy import and_, or_, select, update

from . import jobs
from .catalog_report import catalog_report
from .tables import events

log = logging.getLogger(__name__)
_LABELS = {
    jobs.FAILED: "失败", jobs.PARTIAL: "部分完成", jobs.UNKNOWN: "待核实",
}


def safe_message(message):
    text = str(message)
    text = re.sub(r"https?://[^\s]+", "[链接已隐藏]", text)
    text = re.sub(r"(?i)(?:[a-z]:[\\/]|/(?:mnt|srv|opt|home|var|tmp)/)[^\s，。；]+", "[内部路径]", text)
    text = re.sub(r"(?i)(token|secret|authorization|password|api[_-]?key)\s*[:=]\s*[^\s,;]+", r"\1=[已隐藏]", text)
    return text[:1800]


def config_ready():
    hook = os.environ.get("FBA_AUTOMATION_ERROR_WEBHOOK", "").strip()
    base = os.environ.get("FBA_AUTOMATION_PUBLIC_BASE_URL", "").strip().rstrip("/")
    parsed = urlparse(hook)
    if parsed.scheme != "https" or parsed.hostname != "open.feishu.cn" or not parsed.path.startswith("/open-apis/bot/v2/hook/"):
        raise ValueError("自动服务错误群机器人未正确配置")
    public = urlparse(base)
    if public.scheme not in {"https", "http"} or not public.hostname or public.username or public.password:
        raise ValueError("自动服务门户根地址未正确配置")
    return hook, base


def _creation_result(job):
    inputs, artifacts = job["inputs"], job["artifacts"]
    plan = inputs.get("inboundPlanId")
    shipments = artifacts.get("shipments", [])
    if (job["status"] != jobs.UNKNOWN and not inputs.get("amazonStarted")
            and not inputs.get("placementConfirmed") and not inputs.get("confirmed")
            and not plan and not shipments):
        return "已确认结果：未创建入仓计划；未创建货件"
    plan_text = str(plan) if plan else "未取得编号，需核实创建结果"
    shipment_text = "、".join(shipments) if shipments else "未取得货件号"
    if not shipments and (job["status"] == jobs.UNKNOWN or inputs.get("placementConfirmed") or inputs.get("confirmed")):
        shipment_text += "，需核实创建结果"
    return "已确认结果：入仓计划 " + plan_text + "；货件 " + shipment_text


def _catalog_reason(report):
    groups = report["groups"]
    if not groups:
        return report["summary"]
    
    lines = []
    for group in groups:
        lines.append(group["summary"])
        budget = 8 * 1024 // len(groups)
        items = group["items"]
        for i, item in enumerate(items):
            row = "  MSKU " + item["msku"]
            if item.get("asin"):
                row += " · ASIN " + item["asin"]
            if item.get("what"):
                row += " · 缺" + item["what"]
            row = " ".join(safe_message(row).splitlines())
            budget -= len(row.encode("utf-8")) + 1
            if budget < 0:
                lines.append(f"  另有 {len(items) - i} 个商品，详见任务页面。")
                break
            lines.append(row)
        if len(items) < group["count"]:
            lines.append(f"  原记录只保留了 {len(items)} 个商品编号。")
    return "\n".join(lines)


def payload(event, job, base):
    detail = event.get("detail") or {}
    job_id = job["id"] if job else detail.get("requestId", "未登记")
    status = _LABELS.get(job["status"], job["status"]) if job else "提交失败"
    inputs = job["inputs"] if job else {}
    vendor = inputs.get("vendor") if job else detail.get("vendor")
    from fba_invoice.vendors import REGISTRY
    vendor_display = REGISTRY[vendor].display if vendor in REGISTRY else vendor or "尚未确定"
    report = catalog_report(detail.get("code"), event["message"], detail.get("catalogItems")) if job else None
    lines = [
        "FBA 自动服务异常 " + status,
        ("任务：" if job else "请求：") + job_id + "  事件：" + event["id"],
        "审批：" + str(job["serial_number"] if job else detail.get("serialNumber") or "未登记"),
        "店铺：" + str(job["shop_name"] if job else detail.get("shopName") or "未识别")
        + "  服务商：" + str(vendor_display),
        "阶段：" + str(job["step"] if job else "接收原件"),
        _creation_result(job) if job else ("已确认结果：接单结果未确认"
                     if detail.get("code") == "INFRASTRUCTURE_UNAVAILABLE"
                     else "已确认结果：未接单，本次未新增自动发货任务、未创建货件"),
        "原因：" + (_catalog_reason(report) if report else safe_message(event["message"])),
        "下一步：" + ("修正提交问题后重新提交原件" if not job else "打开详情重新核实远端结果" if job and job["status"] == jobs.UNKNOWN else "打开详情处理失败步骤"),
    ]
    if job:
        if report and job["status"] in {jobs.FAILED, jobs.PARTIAL}:
            lines[-1] = "下一步：" + "".join(group["instruction"] for group in report["groups"]) + report["nextStep"]
        elif report and job["status"] != jobs.UNKNOWN:
            lines[-1] = "下一步：打开详情查看任务最新进度。"
        lines.append("详情：" + base + "/#/fba-automation/jobs/" + job["id"])
    elif detail.get("code") == "INFRASTRUCTURE_UNAVAILABLE":
        lines[-1] = "下一步：打开下方提交详情。已有任务可直接查看，否则点「重新提交自动发货」。"
    elif detail.get("code") == "MANUAL_RUN_CONFLICT":
        record = detail.get("manualRunId")
        lines[-1] = "下一步：进入 FBA 补货入库，查看人工记录" + (" " + str(record) if record else "") + "；不要重复提交自动服务"
        lines.append("处理入口：" + base + "/#/fba-inbound/index")
    elif detail.get("code") == "MANUAL_INVOICE_CONFLICT":
        lines[-1] = "下一步：从原服务商发票页面处理已有发票；不要重复提交自动服务"
    elif detail.get("code") == "APPROVAL_RUN_CONFLICT":
        lines[-1] = "下一步：按审批号查看原自动任务或门户货件记录，继续处理原记录；不要换打包表重复创建"
    if not job:
        lines.append("提交详情：" + base + "/#/fba-automation/requests/" + event["id"])
    return {"msg_type": "text", "content": {"text": "\n".join(lines)}}


def _post(hook, body):
    try:
        response = requests.post(hook, json=body, timeout=15, proxies={"http": None, "https": None})
        response.raise_for_status()
        data = response.json()
        if data.get("code", data.get("StatusCode")) not in (0, "0"):
            raise ValueError("机器人拒绝通知")
    except (requests.RequestException, ValueError):
        
        raise RuntimeError("错误群通知发送失败") from None


def flush_one(engine, owner):
    hook, base = config_ready()
    with engine.begin() as conn:
        stamp = jobs.db_now(conn)
        conn.execute(update(events).where(
            events.c.notify_state == "SENDING", events.c.notify_attempts >= 3,
            events.c.notify_until <= stamp,
        ).values(notify_state="FAILED", notify_owner=None, notify_until=None))
        row = conn.execute(select(events).where(
            events.c.notify_attempts < 3,
            or_(
                and_(events.c.notify_state.in_(["PENDING", "RETRY"]),
                     or_(events.c.notify_until.is_(None), events.c.notify_until <= stamp)),
                and_(events.c.notify_state == "SENDING", events.c.notify_until <= stamp),
            ),
        ).order_by(events.c.created_at, events.c.id).limit(1).with_for_update(skip_locked=True)).mappings().first()
        if not row:
            return False
        count = conn.execute(update(events).where(
            events.c.id == row["id"], events.c.notify_attempts == row["notify_attempts"],
        ).values(notify_state="SENDING", notify_owner=owner,
                 notify_until=stamp + timedelta(seconds=60), notify_attempts=row["notify_attempts"] + 1)).rowcount
    if not count:
        return False
    job = jobs.get(engine, row["job_id"]) if row["job_id"] else None
    try:
        _post(hook, payload(dict(row), job, base))
        state, error = "SENT", None
    except RuntimeError:
        state = "FAILED" if row["notify_attempts"] + 1 >= 3 else "RETRY"
        error = "群通知发送失败；" + ("已达到三次上限" if state == "FAILED" else "稍后再次尝试")
        log.warning("FBA error notification failed event=%s attempt=%s", row["id"], row["notify_attempts"] + 1)
    with engine.begin() as conn:
        conn.execute(update(events).where(events.c.id == row["id"], events.c.notify_owner == owner).values(
            notify_state=state, notify_owner=None,
            notify_until=jobs.db_now(conn) + timedelta(seconds=30) if state == "RETRY" else None,
            detail={**row["detail"], "notifyError": error},
        ))
    return True


def infrastructure_failure(message):
    hook, base = config_ready()
    _post(hook, {
        "msg_type": "text", "content": {"text": "FBA 自动服务进程异常\n"
        + safe_message(message) + "\n任务查询：" + base + "/#/fba-automation/index"},
    })
