"""Verified native Feishu forms and the signed-in employee's own applications."""
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from auth.dependencies import get_current_active_user
from database import get_db
from portal.menu_access import require_menu
from .approval_reference import NATIVE_CODE
from .approval_sync import source_time
from .expense_feishu import TOPUP_CODE, transport
from .topup_policy import mapped_uid
from .payment_link import APPROVAL_CODE as LEGACY_PAYMENT_CODE, OPS_APPROVAL_CODE

router = APIRouter()
can_use_module = require_menu("store_lifecycle")
Flow = Literal["SHOP_APPLICATION", "SHOP_DISABLE", "EXPENSE", "PAYMENT"]


FORMS = {
    "SHOP_APPLICATION": ("店铺需求申请", "00000000-0000-4000-8000-6e9276864e8c", "7565828712508522499"),
    "SHOP_DISABLE": ("店铺停用信息留存申请", "00000000-0000-4000-8000-125bf202090b", "7569852204837814291"),
    "EXPENSE": ("亚马逊跨境店铺信用卡额度充值申请", TOPUP_CODE, "7621840364411849672"),
    "PAYMENT": ("付款申请-运营专用", OPS_APPROVAL_CODE, "7704206861713542404"),
}


@router.get("/approval-forms")
def forms():
    return {"items": [{"type": kind, "name": name, "definition_id": numeric}
                      for kind, (name, _code, numeric) in FORMS.items()]}


@router.get("/approval-forms/{flow}/mine")
def mine(flow: Flow, page_token: str | None = Query(None, min_length=1, max_length=2048),
         user=Depends(get_current_active_user), db=Depends(get_db)):
    if flow not in FORMS:
        raise HTTPException(409, "尚未核实该飞书模板")
    operator = SimpleNamespace(username=user.username)
    db.rollback()
    uid = mapped_uid(operator)
    code = FORMS[flow][1]
    allowed_codes = (OPS_APPROVAL_CODE, LEGACY_PAYMENT_CODE) if flow == "PAYMENT" else (code,)
    end = int(datetime.now(timezone.utc).timestamp()*1000)
    params = {"page_size": 100 if flow == "PAYMENT" else 20, "user_id_type": "user_id"}
    if page_token:
        anchor, separator, token = page_token.partition(':')
        if not separator or not token or len(anchor) != 13 or not anchor.isascii() or not anchor.isdigit() or not end - 86400000 <= int(anchor) <= end:
            raise HTTPException(422, "列表页码已过期，请从第一页查询")
        end = int(anchor)
        params["page_token"] = token
    body = {"user_id": uid,
            "instance_start_time_from": end - 30 * 86400000, "instance_start_time_to": end}
    
    
    if flow != "PAYMENT":
        body["approval_code"] = code
    data = transport.call("POST", "/approval/v4/instances/query", transport.token(),
                          json=body, params=params, allow_redirects=False).get("data")
    
    if (isinstance(data, dict) and "instance_list" not in data
            and type(data.get("count")) is int and data["count"] == 0
            and data.get("has_more") is False and data.get("page_token") == ""):
        data = {**data, "instance_list": []}
    if not isinstance(data, dict) or not isinstance(data.get("instance_list"), list):
        raise HTTPException(503, "飞书未返回有效的申请列表，请重试")
    can_use_module(user, db)
    if not user.is_active or user.username != operator.username:
        raise HTTPException(403, "当前员工身份已变化，请重新登录")
    items = []
    for result in data["instance_list"]:
        if not isinstance(result, dict):
            continue
        approval = result.get("approval") or {}
        item = result.get("instance") or {}
        if not isinstance(approval, dict) or not isinstance(item, dict):
            continue
        instance = item.get("code")
        if (approval.get("code") not in allowed_codes or item.get("user_id") != uid or not isinstance(instance, str)
                or not NATIVE_CODE.fullmatch(instance) or instance.isdigit()):
            continue
        items.append({"instance_code": instance, "serial": item.get("serial_id") or "",
                      "status": str(item.get("status") or "UNKNOWN").upper(),
                      "started_at": source_time(item.get("start_time")),
                      **({"approval_name": "付款申请（旧流程）" if approval["code"] == LEGACY_PAYMENT_CODE
                          else FORMS["PAYMENT"][0]} if flow == "PAYMENT" else {})})
    next_token = data.get("page_token") if data.get("has_more") else None
    if data.get("has_more") and (not isinstance(next_token, str) or not next_token or len(next_token)>2000):
        raise HTTPException(503, "飞书未返回完整的分页结果，请重新查询")
    return {"items": items, "next": f"{end}:{next_token}" if next_token else None}
