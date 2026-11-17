"""OPS application identity, current operator applicant, explicit approval submission."""
import hashlib
import json
import re
from urllib.parse import quote

import requests
from fastapi import HTTPException
from config import config
from feishu.ops_client import EXPECTED_BOT_NAME

BASE = "https://open.feishu.cn/open-apis"

W = dict(zip(("店铺", "国家", "发货时间", "运输方式", "明细", "ERP备注", "发货要求", "文件", "带电", "部门"),
    ("widget17598045963420001", "widget17598046097990001", "widget17598046247340001", "widget17598046372220001",
     "widget17598047079870001", "widget17598047122410001", "widget17598047203700001",
     "widget17598058654470001", "widget17598047318770001", "widget17598045899750001")))
LANES = {"AIR": "mgfy8sh2-ayiwt4ixqrw-0", "TRUCK": "mgfy8zu3-8qvs7xvknno-1", "SEA": "mgfy8sh2-57k9rw0p3s-0"}
BATTERY = {"是": "mgfyatie-lr4nclzac0q-0", "否": "mgfyatie-4zw4ca5dieo-0"}
W["备注说明"] = "widget16605595008880001"
PREFERENCES = {
    "00000000-0000-4000-8000-3956e8854059": ("widget17882234742410001", {
        "cost": ("mthy33gi-pooz38z1mf-0", "性价比优先"), "speed": ("mthy33gi-x9mv68ewp4-0", "速度优先"),
        "stable": ("mthy33gi-54xaxujw5qg-0", "稳定专线"), "urgent": ("mthy33h5-va9iyj6xld-1", "急补专线")}),
    "00000000-0000-4000-8000-414cd8dea466": ("widget17876459195870001", {
        "cost": ("mt8e83gn-8if53bh1b7t-0", "高性价比"), "speed": ("mt8e83gn-eftnro10ldv-1", "快渠道"),
        "stable": ("mt8e83gn-8wggkex5pbo-2", "稳定专线"), "urgent": ("mt8e83gn-zatzdthz9u-6", "急补专线")}),
}


def preference(code, choice):
    profile = PREFERENCES.get(code)
    if not profile or choice not in profile[1]:
        raise HTTPException(409, "审批流程或运输要求未匹配，请重新核对预览")
    widget, options = profile
    value, label = options[choice]
    return {"id": widget, "type": "radioV2", "value": value}, label


def settings(db):
    from shipping_approval.settings import effective_settings, source_enabled
    value = effective_settings(db)
    if not source_enabled(value, "tracking") or not value.get("approval_code"):
        raise HTTPException(503, "发货审批尚未启用或未配置审批定义")
    return value


class CreateRejected(HTTPException):
    """Feishu explicitly rejected this create request before creating an instance."""


def create_error_detail(response, data):
    
    message = data.get("msg")
    ids = set(re.findall(r"\bwidget[0-9]+\b", message)) if isinstance(message, str) else set()
    fields = [label for label, widget in W.items() if widget in ids]
    if any(widget in ids for widget, _ in PREFERENCES.values()):
        fields.append("运输要求")
    headers = response.headers
    log_id = headers.get("X-Tt-Logid") or headers.get("X-Request-Id")
    parts = [f"涉及字段：{'、'.join(fields)}。"] if fields else []
    if isinstance(log_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", log_id):
        parts.append(f"飞书日志 ID：{log_id}。")
    return "".join(parts)


def call(method, path, token=None, *, timeout=25, **kwargs):
    try:
        base = "https://open.feishu.cn" if path.startswith("/approval/openapi/") else BASE
        r = requests.request(method, base + path, headers={"Authorization": "Bearer " + token} if token else {},
                             timeout=timeout, **kwargs)
        data = r.json()
    except (requests.RequestException, ValueError):
        raise HTTPException(503, "飞书请求结果未确认，请读取原提交结果，不要重复提交") from None
    if r.status_code != 200 or not isinstance(data, dict) or data.get("code") != 0:
        code = data.get("code") if isinstance(data, dict) else None
        if method == "GET" and path.startswith("/approval/v4/instances/") and r.status_code == 400 and code == 1390003:
            raise HTTPException(409, "飞书暂未查到原请求的审批实例（1390003）。请稍后再查，勿在飞书手动新建同一票。")
        if method == "POST" and path == "/approval/v4/instances" and isinstance(code, int):
            details = create_error_detail(r, data)
            reasons = {1390001: "请求参数或表单内容无效", 1390015: "审批流程已停用", 1390013: "审批流程不受支持"}
            extra = data.get("data")
            no_receipt = extra is None or isinstance(extra, dict) and not extra.get("instance_code")
            if r.status_code == 400 and code in reasons and no_receipt:
                raise CreateRejected(422, f"飞书拒绝创建审批（{code}）：{reasons[code]}。{details}请联系管理员核对后再提交本票。")
            raise HTTPException(503, f"飞书返回错误码 {code}，尚未取得创建回执。{details}")
        raise HTTPException(503, "飞书未返回成功结果，请核对应用权限、审批配置或原提交结果")
    return data


def token():
    cfg = config.get("feishu_ops", {})
    if not cfg.get("enabled") or cfg.get("bot_name") != EXPECTED_BOT_NAME:
        raise HTTPException(503, "OPS审批应用配置不完整")
    for key in ("app_id", "app_secret"):
        value = cfg.get(key)
        if (not isinstance(value, str) or not value.strip()
                or value.startswith(("REPLACE", "${", "YOUR_")) or any(c.isspace() for c in value)):
            raise HTTPException(503, "OPS应用凭证缺失或仍为占位值，请在服务环境配置有效凭证；不要在页面或聊天中填写密钥")
    access = call("POST", "/auth/v3/tenant_access_token/internal",
                  json={"app_id": cfg["app_id"], "app_secret": cfg["app_secret"]}).get("tenant_access_token")
    if not access or call("GET", "/bot/v3/info", access).get("bot", {}).get("app_name") != EXPECTED_BOT_NAME:
        raise HTTPException(503, "审批应用身份核验未通过")
    return access


def definition(access, code, *, require_transfer_note=False):
    data = call("GET", "/approval/v4/approvals/" + quote(code, safe=""), access).get("data", {})
    raw = data.get("form")
    try:
        fields = json.loads(raw) if isinstance(raw, str) else raw
        encoded = json.dumps(fields, ensure_ascii=False, sort_keys=True)
    except (ValueError, TypeError):
        raise HTTPException(503, "审批表单定义无法读取") from None
    if not isinstance(fields, list) or not fields:
        raise HTTPException(503, "审批表单定义无法读取")
    top = {f.get("id"): f for f in fields if isinstance(f, dict)}
    details = {f.get("id"): f for f in top.get(W["明细"], {}).get("children", []) if isinstance(f, dict)}
    expected = {"店铺": "input", "国家": "input", "发货时间": "date", "运输方式": "radioV2",
                "明细": "fieldList", "带电": "radioV2", "部门": "department"}
    valid = all(top.get(W[k], {}).get("type") == kind for k, kind in expected.items())
    if require_transfer_note:
        valid = valid and top.get(W['备注说明'], {}).get('type') == 'textarea'
    valid = valid and all(details.get(W[k], {}).get("type") == kind for k, kind in
                          {"ERP备注": "input", "发货要求": "input", "文件": "attachmentV2"}.items())
    profile = PREFERENCES.get(code)
    if not profile:
        raise HTTPException(503, "审批流程尚未适配，请核对审批定义编号")
    for widget, options in [(W["运输方式"], LANES.values()), (W["带电"], BATTERY.values()),
                            (profile[0], [v[0] for v in profile[1].values()])]:
        field = top.get(widget, {})
        available = {o.get("value") for o in field.get("option", []) if isinstance(o, dict)}
        valid = valid and field.get("type") == "radioV2" and set(options) <= available
    if not valid:
        raise HTTPException(503, "审批表单控件或选项已变化，需要核对配置后再提交")
    return hashlib.sha256(encoded.encode()).hexdigest()


def form(payload, file_code):
    def field(label, kind, value):
        return {"id": W[label], "type": kind, "value": value}
    return [field("店铺", "input", payload["store"]), field("国家", "input", payload["country"]),
        field("发货时间", "date", payload["ship_date"] + "T00:00:00+08:00"),
        field("运输方式", "radioV2", LANES[payload["lane"]]),
        preference(payload["approval_code"], payload["transport_preference"])[0],
        field("明细", "fieldList", [[field("ERP备注", "input", payload["note"]),
            field("发货要求", "input", payload["requirements"]), field("文件", "attachmentV2", [file_code])]]),
        field("带电", "radioV2", BATTERY[payload["battery"]]),
        field("部门", "department", [{"open_id": payload["department_id"]}])] + (
        [field("备注说明", "textarea", payload["transfer_note"])] if payload.get("transfer_note") else [])


def upload(access, name, data):
    result = call("POST", "/approval/openapi/v2/file/upload", access,
                  files={"content": (name, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
                  data={"name": name, "type": "attachment"})
    code = result.get("data", {}).get("code")
    if not code:
        raise HTTPException(503, "审批附件未取得回执")
    return code


def create(access, payload, request_id, file_code):
    return call("POST", "/approval/v4/instances", access, json={"approval_code": payload["approval_code"],
        "user_id": payload["user_id"], "uuid": request_id,
        "form": json.dumps(form(payload, file_code), ensure_ascii=False)}).get("data", {}).get("instance_code")


def recover(access, request_id, *, timeout=25):
    detail = call("GET", "/approval/v4/instances/" + quote(request_id, safe=""), access,
                  params={"user_id_type": "user_id"}, timeout=timeout).get("data")
    if not isinstance(detail, dict):
        raise HTTPException(503, "未读到完整的飞书回执，请稍后查询原提交结果。")
    return detail
