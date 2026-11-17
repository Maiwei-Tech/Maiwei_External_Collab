"""Encode only the two verified non-financial Feishu store workflows."""
import json
from urllib.parse import quote

from fastapi import HTTPException
from . import expense_feishu as fs
from .approval_hub import FORMS
from .stop_link import SITE_ID, PLATFORM_ID

LAYOUT = {
    "SHOP_APPLICATION": {
        "widget17615562999020001": "department", "widget17615563168150001": "contact",
        "widget17615560202000001": "input", "widget17617030110280001": "checkboxV2",
        "widget17617030732430001": "input", "widget17615562639260001": "number",
        "widget17733715218220001": "input",
    },
    "SHOP_DISABLE": {
        PLATFORM_ID: "checkboxV2", "widget17624942454670001": "fieldList",
        "widget17624942837360001": "date", "widget17624933502930001": "input",
        "widget17733713911850001": "image", "widget17624934451720001": "input",
        "widget17657657941830001": "text", "widget17737151144600001": "attachmentV2",
    },
}
STOP_COLUMNS = {
    SITE_ID: "input", "widget17689757139640001": "radioV2", "widget17657657226980001": "input",
    "widget17733713139430001": "image", "widget17657657447440001": "input",
    "widget17733713420440001": "image", "widget17689778725830001": "checkboxV2",
}


def schema_fields(raw, expected):
    if not isinstance(raw, list) or len(raw) != len(expected):
        raise HTTPException(409, "飞书审批字段已变化，请重新核验模板")
    fields = []
    seen = set()
    for item in raw:
        fid, kind = item["id"], item["type"]
        if (fid in seen or expected.get(fid) != kind or type(item.get("required")) is not bool
                or item.get("display_condition") or item.get("externalData") or item.get("visible") is False):
            raise HTTPException(409, "飞书审批控件或显示条件已变化，请核验模板")
        seen.add(fid)
        field = dict(id=fid, type="shop" if fid == SITE_ID else kind, name=item["name"], required=item["required"])
        if kind == "fieldList":
            field["children"] = schema_fields(item.get("children"), STOP_COLUMNS)
        if kind in {"checkboxV2", "radioV2"}:
            field["options"] = [
                {"text": option["text"], "value": option["value"]} for option in item.get("option") or []
                if isinstance(option, dict) and option.get("value") and option.get("text")
                and (fid != PLATFORM_ID or option["text"] == "亚马逊")]
            if not field["options"]:
                raise HTTPException(409, "飞书审批选项未核实")
        if kind == "date" and item.get("value") != "YYYY-MM-DD":
            raise HTTPException(409, "此日期控件的精度已变化")
        if kind == "date":
            for key in ("option", "options"):
                settings = item.get(key) or {}
                if (not isinstance(settings, dict) or set(settings) - {"dateCheckStart", "dateCheckEnd", "dateCheckType"}
                        or any(type(v) is not int or v != 0 for v in settings.values())):
                    raise HTTPException(409, "飞书审批日期限制已变化，请重新核验")
        if kind == "text":
            field["description"] = item.get("value") if isinstance(item.get("value"), str) else ""
        fields.append(field)
    return fields


def load_definition(flow, access):
    code = FORMS[flow][1]
    raw = fs.transport.call("GET", "/approval/v4/approvals/" + code, access, params={"locale": "zh-CN"}).get("data") or {}
    if raw.get("status") != "ACTIVE" or raw.get("approval_code") not in (None, code):
        raise HTTPException(409, "飞书审批流程未启用或模板不一致")
    try:
        nodes = raw["node_list"]
        fs.validate_approver_nodes(nodes, {})
        form = json.loads(raw["form"]) if isinstance(raw["form"], str) else raw["form"]
        relation = raw.get("form_widget_relation") or {}
        if isinstance(relation, str):
            relation = json.loads(relation)
        if not isinstance(relation, dict) or relation.get("groups"):
            raise HTTPException(409, "飞书控件联动规则已变化，请重新核验")
        fields = schema_fields(form, LAYOUT[flow])
    except (TypeError, ValueError, KeyError, AttributeError):
        raise HTTPException(409, "飞书表单定义不完整，暂不能提交") from None
    return fields, fs.digest({"form": form, "nodes": nodes, "relation": relation})


def person(access, uid):
    data = fs.transport.call("GET", "/contact/v3/users/" + quote(uid, safe=""), access,
                             params={"user_id_type": "user_id", "department_id_type": "department_id"}).get("data") or {}
    person = data.get("user") or {}
    status = person.get("status") or {}
    if person.get("user_id") != uid or status.get("is_resigned") or status.get("is_frozen"):
        raise HTTPException(409, "该员工的飞书账号不可用于发起审批")
    return person


def departments(access, employee):
    if "department_ids" not in employee:
        raise HTTPException(409, "飞书应用尚未返回员工所属部门，请应用管理员检查组织架构读取权限")
    ids = list(dict.fromkeys(employee.get("department_ids") or []))
    if len(ids) > 50:
        raise HTTPException(409, "飞书所属部门过多，请核对员工资料")
    result = {}
    for native in ids:
        if not native or native == "0":
            continue
        data = fs.transport.call("GET", "/contact/v3/departments/" + quote(native, safe=""), access,
                                 params={"department_id_type": "department_id"}).get("data") or {}
        dept = data.get("department") or {}
        if dept.get("department_id") == native and dept.get("open_department_id") and not (dept.get("status") or {}).get("is_deleted"):
            result[native] = {"open_id": dept["open_department_id"], "name": dept["name"]}
    if not result:
        raise HTTPException(409, "未找到当前员工可用的飞书发起部门，请核对企业通讯录")
    return result


def encode_fields(fields, values, *, depts, contacts, shops, files):
    references = {}
    chosen_shops = set()

    def encode(level, data):
        if not isinstance(data, dict) or set(data) - {f["id"] for f in level}:
            raise HTTPException(422, "表单包含未知字段")
        controls = []
        for field in level:
            fid, kind = field["id"], field["type"]
            value = data.get(fid)
            if kind == "text":
                continue
            if value in (None, "", []):
                if field["required"]:
                    raise HTTPException(422, "请填写" + field["name"])
                continue
            invalid = HTTPException(422, "请核对" + field["name"])
            if kind == "input":
                if not isinstance(value, str) or not value.strip() or len(value) > 2000:
                    raise invalid
                value = value.strip()
            elif kind == "date":
                value = fs.calendar_date(value) + "T00:00:00+08:00"
            elif kind == "number":
                digits = str(value)
                if len(digits) > 5 or not digits.isascii() or not digits.isdigit() or not 1 <= int(digits) <= 10000:
                    raise invalid
                value = int(digits)
            elif kind in ("radioV2", "checkboxV2"):
                selected = [value] if kind == "radioV2" else value
                allowed = {o["value"] for o in field["options"]}
                if (not isinstance(selected, list) or not selected or any(not isinstance(k, str) or k not in allowed for k in selected)
                        or len(set(selected)) != len(selected)):
                    raise invalid
            elif kind == "department":
                if not isinstance(value, str) or value not in depts:
                    raise invalid
                value = [{"open_id": depts[value]["open_id"]}]
            elif kind == "contact":
                if type(value) is not int or value not in contacts:
                    raise invalid
                controls.append({"id": fid, "type": kind, "value": [contacts[value]["user_id"]],
                                 "open_ids": [contacts[value]["open_id"]]})
                continue
            elif kind == "shop":
                if not isinstance(value, str) or value not in shops or value in chosen_shops:
                    raise invalid
                chosen_shops.add(value)
                kind, value = "input", shops[value]
            elif kind == "fieldList":
                if not isinstance(value, list) or not 1 <= len(value) <= 20:
                    raise invalid
                value = [encode(field["children"], row) for row in value]
            elif kind in ("image", "attachmentV2"):
                if not isinstance(value, list) or not 1 <= len(value) <= 5:
                    raise invalid
                for index in value:
                    if type(index) is not int or not 0 <= index < len(files) or index in references:
                        raise invalid
                    if kind == "image" and files[index].mime not in ("image/png", "image/jpeg"):
                        raise invalid
                    references[index] = "image" if kind == "image" else "attachment"
            else:
                raise invalid
            controls.append({"id": fid, "type": kind, "value": value})
        return controls

    controls = encode(fields, values)
    if len(files) != len(references):
        raise HTTPException(422, "附件与表单字段不一致，请重新选择")
    return controls, references


def apply_file_codes(controls, codes):
    for control in controls:
        if control["type"] == "fieldList":
            for row in control["value"]:
                apply_file_codes(row, codes)
        if control["type"] in ("image", "attachmentV2"):
            control["value"] = [codes[index] for index in control["value"]]
