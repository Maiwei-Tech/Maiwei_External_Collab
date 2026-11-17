"""Create only the three verified direct shop workflows using a durable UUID."""
import json

import requests
from fastapi import HTTPException

from restock_board import supply_dispatch_feishu as transport
from .approval_hub import FORMS


class CreateRejected(Exception):
    """Feishu explicitly confirmed the form could not create an instance."""


def upload(access, file, kind):
    if kind not in {"image", "attachment"}:
        raise HTTPException(422, "不支持的审批文件类型")
    try:
        response = requests.post("https://www.feishu.cn/approval/openapi/v2/file/upload",
                                 headers={"Authorization": "Bearer " + access},
                                 files={"content": (file.name, file.data, file.mime)},
                                 data={"name": file.name, "type": kind}, timeout=25, allow_redirects=False)
        body = response.json()
    except (requests.RequestException, ValueError):
        raise HTTPException(503, "文件上传未取得回执，尚未发起审批") from None
    data = body.get("data") if isinstance(body, dict) and body.get("code") == 0 else None
    code = data.get("code") if isinstance(data, dict) else None
    if response.status_code != 200 or not isinstance(code, str) or not code:
        raise HTTPException(503, "未获得有效的飞书文件编号，尚未发起审批")
    return code


def create(access, flow, user_id, department_id, request_uuid, controls, node_approvers=None):
    if flow not in ("SHOP_APPLICATION", "SHOP_DISABLE", "PAYMENT"):
        raise HTTPException(422, "此入口仅支持已核验的店铺审批流程")
    payload = {"approval_code": FORMS[flow][1], "user_id": user_id, "department_id": department_id,
               "uuid": request_uuid, "form": json.dumps(controls, ensure_ascii=False)}
    if node_approvers:
        if flow != "PAYMENT":
            raise HTTPException(422, "此流程不支持自选审批人")
        payload["node_approver_user_id_list"] = node_approvers
    try:
        response = requests.post(transport.BASE + "/approval/v4/instances",
                                 headers={"Authorization": "Bearer " + access}, json=payload, timeout=25,
                                 allow_redirects=False)
        body = response.json()
    except (requests.RequestException, ValueError):
        raise HTTPException(503, "回执未确认，请核实原请求") from None
    if isinstance(body, dict):
        code, data = body.get("code"), body.get("data")
        if response.status_code == 200 and code == 0 and isinstance(data, dict):
            return data
        if (response.status_code in (200, 400) and code in (1390001, 1390013, 1390015)
                and (data is None or isinstance(data, dict) and not data.get("instance_code"))):
            raise CreateRejected()
    raise HTTPException(503, "回执未确认，请核实原请求")
