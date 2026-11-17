"""Fee-specific form adapter; shared OPS transport, never shipping-form widget IDs."""
import hashlib
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import requests
from fastapi import HTTPException
from restock_board import supply_dispatch_feishu as transport

SUPPORTED_TYPES = {"input", "textarea", "number", "amount", "radioV2", "attachmentV2", "department", "fieldList", "date"}
TOPUP_CODE = "00000000-0000-4000-8000-30b983939759"
TOPUP_APPROVER_NODE = "b3e33f86a5a66feb0e6f4cb0d5d782b5"
APPROVER_FIELD = "approval_approver"


class CreateRejected(Exception):
    """Only an explicitly verified upstream code proves that no instance was made."""


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), default=str).encode()).hexdigest()


def approver_node(category):
    configured = category.get("approver_node_id")
    if category.get("approval_code") == TOPUP_CODE:
        if configured not in (None, TOPUP_APPROVER_NODE):
            raise HTTPException(409, "充值审批人节点与已核验流程不一致")
        return TOPUP_APPROVER_NODE
    if configured is not None and (not isinstance(configured, str) or not configured.strip()):
        raise HTTPException(409, "审批人节点配置无效")
    return configured


def validate_approver_nodes(nodes, category):
    expected = approver_node(category)
    if not isinstance(nodes, list) or any(not isinstance(n, dict) or not isinstance(n.get("need_approver"), bool) for n in nodes):
        raise HTTPException(409, "飞书审批节点结构未核验，不能发起")
    required = [n for n in nodes if n["need_approver"]]
    if [n.get("node_id") for n in required] != ([expected] if expected else []):
        raise HTTPException(409, "飞书自选审批人节点已变化，请重新核验映射")
    if required:
        node = required[0]
        ranges = node.get("approver_chosen_range")
        if (node.get("node_type") != "AND" or node.get("require_signature") is not False
                or not isinstance(node.get("approver_chosen_multi"), bool)
                or not isinstance(ranges, list) or len(ranges) != 1 or not isinstance(ranges[0], dict)
                or type(ranges[0].get("approver_range_type")) is not int or ranges[0]["approver_range_type"] != 0
                or ranges[0].get("approver_range_ids") not in (None, [])):
            raise HTTPException(409, "自选审批人的可选范围或节点约束未适配，不能发起")


def mappings(category):
    configured = category.get("field_mapping")
    if not isinstance(configured, list) or not configured or any(not isinstance(f, dict) for f in configured):
        raise HTTPException(409, "费用控件映射未完成")
    nodes = []
    for item in configured:
        nodes.append(item)
        if item.get("type") == "fieldList":
            children = item.get("children")
            if (item.get("source") != "single_row" or not isinstance(children, list) or not 1 <= len(children) <= 30
                    or any(not isinstance(c, dict) or c.get("type") == "fieldList" for c in children)):
                raise HTTPException(409, "费用明细仅支持逐项映射本笔申请的一行，不能嵌套或录入多笔金额")
            nodes.extend(children)
    ids = [f.get("id") for f in nodes]
    if any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids)):
        raise HTTPException(409, "费用控件映射未完成或存在重复")
    for item in nodes:
        allowed_keys = {"id", "type", "source", "required", "options", "children", "date_timezone"}
        if (set(item) - allowed_keys or not isinstance(item.get("source"), str) or not item["source"]
                or not isinstance(item.get("type"), str)
                or ("required" in item and not isinstance(item["required"], bool))):
            raise HTTPException(409, "费用控件映射含未支持配置或约束")
        if item.get("type") not in SUPPORTED_TYPES:
            raise HTTPException(409, "费用审批控件尚未适配，不能按未知格式发起")
        if item.get("type") == "department" and item.get("source") != "open_department":
            raise HTTPException(409, "部门控件必须独立映射已核验的open_department_id")
        if item.get("source") == "open_department" and item.get("type") != "department":
            raise HTTPException(409, "open_department_id仅用于部门控件，不得与原生发起部门混用")
        if item["type"] == "attachmentV2" and item.get("source") != "attachments":
            raise HTTPException(409, "附件控件只能映射上传回执")
        if item.get("source") == "attachments" and item["type"] != "attachmentV2":
            raise HTTPException(409, "附件必须映射attachmentV2控件")
        if item.get("source") == "extended." + APPROVER_FIELD:
            raise HTTPException(409, "审批人须提交至审批节点，不能映射为表单控件")
        if item["type"] == "amount" and item.get("source") != "amount":
            raise HTTPException(409, "金额控件只能映射费用金额")
        if item["type"] == "date":
            metadata = next((f for f in category.get("fields", [])
                             if item["source"] == "extended." + str(f.get("key"))), {})
            if metadata.get("type") != "date" or item.get("date_timezone") != "Asia/Shanghai":
                raise HTTPException(409, "日期控件须映射日级日期字段并明确北京时间，其他时间精度尚未适配")
        elif "date_timezone" in item:
            raise HTTPException(409, "日期时区配置只能用于日期控件")
    return configured


def leaves(configured):
    return [child for item in configured for child in (item["children"] if item["type"] == "fieldList" else [item])]


def needs_open_department(category):
    return any(f["type"] == "department" for f in leaves(mappings(category)))


def verify_department(access, user_id, department_id, open_department_id):
    if (not isinstance(open_department_id, str) or not open_department_id.strip()
            or open_department_id in {"0", "od-0"} or any(x.isspace() for x in open_department_id)):
        raise HTTPException(409, "缺少独立核验的open_department_id配置，不能发起部门控件")
    person = transport.call("GET", "/contact/v3/users/" + quote(user_id, safe=""), access,
                            params={"user_id_type": "user_id", "department_id_type": "department_id"}).get("data", {}).get("user", {})
    department = transport.call("GET", "/contact/v3/departments/" + quote(department_id, safe=""), access,
                                params={"department_id_type": "department_id"}).get("data", {}).get("department", {})
    status = person.get("status") or {}
    if (person.get("user_id") != user_id or department_id not in (person.get("department_ids") or [])
            or status.get("is_resigned") or status.get("is_frozen") or (department.get("status") or {}).get("is_deleted")
            or department.get("department_id") != department_id
            or department.get("open_department_id") != open_department_id):
        raise HTTPException(409, "发起人所属部门或native/open部门映射不一致，请重新核验配置")
    return open_department_id


def definition(access, category):
    data = transport.call("GET", "/approval/v4/approvals/" + quote(category["approval_code"], safe=""), access).get("data", {})
    if not isinstance(data, dict) or data.get("status") != "ACTIVE":
        raise HTTPException(409, "费用审批定义未启用，不能发起")
    try:
        fields = json.loads(data["form"]) if isinstance(data.get("form"), str) else data.get("form")
    except (ValueError, TypeError):
        fields = None
    if not isinstance(fields, list) or not fields or any(
        not isinstance(f, dict) or not isinstance(f.get("id"), str) or not f["id"]
        or not isinstance(f.get("required"), bool) for f in fields
    ):
        raise HTTPException(409, "费用审批表单定义不可读取，不能发起")
    configured = mappings(category)
    mapped_leaves = leaves(configured)
    sources = {i.get("source") for i in mapped_leaves}
    allowed_sources = {"shop", "amount", "currency", "reason", "department", "open_department", "attachments"} | {
        "extended." + f["key"] for f in category.get("fields", [])}
    has_currency = "currency" in sources or any(f["type"] == "amount" for f in mapped_leaves)
    if not {"shop", "amount", "reason"} <= sources or not has_currency or not sources <= allowed_sources:
        raise HTTPException(409, "费用表单必须准确映射店铺、金额、币种和事由")
    validate_definition_fields(fields, configured, category)
    nodes = data.get("node_list", [])
    validate_approver_nodes(nodes, category)
    return digest({"fields": fields, "nodes": nodes})


def validate_definition_fields(fields, configured, category, *, nested=False):
    if (not isinstance(fields, list) or any(not isinstance(f, dict) or not isinstance(f.get("id"), str)
            or not f["id"] or not isinstance(f.get("required"), bool) for f in fields)):
        raise HTTPException(409, "审批明细控件定义不完整，不能发起")
    top = {f["id"]: f for f in fields}
    if len(top) != len(fields):
        raise HTTPException(409, "费用审批表单存在重复控件ID")
    for item in configured:
        field = top.get(item["id"], {})
        if field.get("type") != item.get("type"):
            raise HTTPException(409, "费用审批控件已变化或尚未适配，请更新配置")
        if field.get("required") and item.get("required") is not True:
            raise HTTPException(409, "费用必填控件约束未同步，请更新配置")
        if field.get("display_condition") or field.get("externalData"):
            raise HTTPException(409, "费用条件控件或外部选项尚未适配")
        if item["type"] == "fieldList":
            option = field.get("option") or {}
            if (nested or not isinstance(option, dict) or set(option) - {"input_type", "print_type"}
                    or any(value != "LIST" for value in option.values())):
                raise HTTPException(409, "该审批明细嵌套或附加限制尚未适配")
            validate_definition_fields(field.get("children"), item["children"], category, nested=True)
        if item["type"] == "radioV2":
            options = field.get("option")
            configured_options = item.get("options")
            if not isinstance(options, list) or not isinstance(configured_options, dict) or not configured_options:
                raise HTTPException(409, "费用审批选项尚未适配")
            actual = {v["value"] for v in options if isinstance(v, dict) and isinstance(v.get("value"), str)}
            if any(not isinstance(v, str) or v not in actual for v in configured_options.values()):
                raise HTTPException(409, "费用审批选项已变化，请重新适配")
        if item["type"] == "amount":
            option = field.get("option") or {}
            currencies = option.get("currencyRange") if isinstance(option, dict) else None
            if currencies is None and isinstance(field.get("value"), str):
                currencies = [field["value"]]
            if (not isinstance(currencies, list) or not currencies
                    or any(not isinstance(c, str) for c in currencies)
                    or not set(category.get("currencies", [])) <= set(currencies)):
                raise HTTPException(409, "费用金额控件支持币种与费用类别不一致")
        if item["type"] == "date":
            if field.get("value") != "YYYY-MM-DD":
                raise HTTPException(409, "费用日期控件须为年-月-日，半天或时间格式尚未适配")
            for key in ("option", "options"):
                option = field.get(key)
                if option is not None and (not isinstance(option, dict)
                        or set(option) - {"dateCheckStart", "dateCheckEnd", "dateCheckType"}
                        or any(type(v) is not int or v != 0 for v in option.values())):
                    raise HTTPException(409, "费用日期控件的日期范围或附加限制尚未适配")
    
    required = {f["id"] for f in fields if f["required"] and f.get("type") != "text"}
    if not required <= {f["id"] for f in configured}:
        raise HTTPException(409, "费用审批存在未映射的必填控件")


def numeric_value(value):
    try:
        if isinstance(value, bool):
            raise ValueError()
        precise = Decimal(str(value))
        encoded = float(precise)
        if not precise.is_finite() or Decimal(str(encoded)) != precise:
            raise ValueError()
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        raise HTTPException(422, "费用数字无法无损传入飞书，请调整金额或数字字段") from None
    return encoded


def calendar_date(value):
    """Strict date-only input; fromisoformat alone also accepts compact/week dates."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise HTTPException(422, "费用日期须为有效的YYYY-MM-DD日历日期")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, "费用日期须为有效的YYYY-MM-DD日历日期") from None
    return value


def form(category, snapshot, file_codes):
    configured = mappings(category)
    if not isinstance(snapshot.get("department_id"), str) or not snapshot["department_id"].strip() or snapshot["department_id"] == "0":
        raise HTTPException(409, "缺少已核验的飞书发起部门department_id，不能发起")
    if (not isinstance(file_codes, list) or any(not isinstance(code, str) or not code for code in file_codes)):
        raise HTTPException(422, "费用附件上传回执格式不正确")
    if file_codes and not any(item.get("source") == "attachments" for item in leaves(configured)):
        raise HTTPException(409, "已上传费用凭证但审批表单未映射附件控件")
    values = {"shop": snapshot["shop_name"], "amount": snapshot["amount"],
              "currency": snapshot["currency"], "reason": snapshot["reason"],
              "department": snapshot["department_id"], "open_department": snapshot.get("open_department_id"), "attachments": file_codes}

    def control_for(item):
        if item["type"] == "fieldList":
            row = [c for child in item["children"] if (c := control_for(child)) is not None]
            if not row and item.get("required"):
                raise HTTPException(422, "请补充费用审批明细必填字段")
            return {"id": item["id"], "type": "fieldList", "value": [row]} if row else None
        source = item.get("source", "")
        value = snapshot["extended_fields"].get(source[9:]) if source.startswith("extended.") else values.get(source)
        if value in (None, "", []):
            if item.get("required"):
                raise HTTPException(422, "请补充费用审批必填字段")
            if item["type"] == "department":
                raise HTTPException(409, "部门控件缺少已冻结的open_department_id")
            return None
        if item["type"] == "department":
            if not isinstance(value, str) or value in {"0", "od-0"} or any(x.isspace() for x in value):
                raise HTTPException(409, "部门控件open_department_id格式未核验")
            value = [{"open_id": value}]
        if item["type"] == "radioV2":
            value = item.get("options", {}).get(str(value))
            if not isinstance(value, str) or not value:
                raise HTTPException(422, "费用审批选项尚未映射")
        if item["type"] in {"number", "amount"}:
            value = numeric_value(value)
        elif item["type"] == "date":
            
            
            value = calendar_date(value) + "T00:00:00+08:00"
        elif item["type"] in {"input", "textarea"} and not isinstance(value, str):
            raise HTTPException(422, "费用文本控件值必须为文字")
        control = {"id": item["id"], "type": item["type"], "value": value}
        if item["type"] == "amount":
            control["currency"] = snapshot["currency"]
        return control
    return [control for item in configured if (control := control_for(item)) is not None]


def upload(access, attachment, *, file_type="attachment"):
    
    try:
        response = requests.post("https://www.feishu.cn/approval/openapi/v2/file/upload",
                                 headers={"Authorization": "Bearer " + access}, timeout=25,
                                 files={"content": (attachment.name, attachment.data, attachment.mime)},
                                 data={"name": attachment.name, "type": file_type})
        result = response.json()
    except (requests.RequestException, ValueError):
        raise HTTPException(503, "费用附件上传未取得成功回执；尚未发起审批") from None
    if response.status_code != 200 or not isinstance(result, dict) or result.get("code") != 0:
        raise HTTPException(503, "费用附件上传失败；尚未发起审批")
    data = result.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("code"), str) or not data["code"]:
        raise HTTPException(503, "费用附件未取得飞书回执；尚未发起审批")
    return data["code"]


def create(access, snapshot, request_uuid, controls, *, rejection_codes=()):
    
    payload = {"approval_code": snapshot["approval_code"], "user_id": snapshot["user_id"],
               "department_id": snapshot["department_id"], "uuid": request_uuid,
               "form": json.dumps(controls, ensure_ascii=False)}
    selected = snapshot.get("selected_approver")
    if selected:
        payload["node_approver_user_id_list"] = [{"key": selected["node_id"], "value": [selected["user_id"]]}]
    elif snapshot["approval_code"] == TOPUP_CODE:
        raise HTTPException(409, "充值审批缺少已确认的审批人")
    try:
        response = requests.post(transport.BASE + "/approval/v4/instances",
                                 headers={"Authorization": "Bearer " + access}, timeout=25,
                                 json=payload)
        data = response.json()
    except (requests.RequestException, ValueError):
        raise HTTPException(503, "创建结果待核，请核实原提交") from None
    if response.status_code == 200 and isinstance(data, dict) and data.get("code") == 0:
        return data.get("data", {})
    if (response.status_code in (200, 400) and isinstance(data, dict) and data.get("code")
            and str(data["code"]) in {str(c) for c in rejection_codes}
            and (data.get("data") is None or (isinstance(data["data"], dict) and not data["data"].get("instance_code")))):
        raise CreateRejected()
    raise HTTPException(503, "创建结果待核，请核实原提交")


def detail(access, instance_or_uuid):
    return transport.recover(access, instance_or_uuid)
