"""Verified operator payment form; shop allocations are resolved before external IO."""
import json
import re
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException

from . import acl, expense_feishu as fs, shop_form_fields as widgets
from .approval_hub import FORMS
from .expense_models import ApprovalLink, PaymentRow
from .payment_link import DETAIL_ID, OWNER_ID, PURPOSE_ID, AMOUNT_ID, official_site
from . import payment_link

REASON_ID = "widget16510492382000001"
RENEWAL_NOTE_ID = "widget17857278414730001"
TOTAL_ID = "widget17937622280450001"
METHOD_ID = "widget16510492719570001"
DATE_ID = "widget16510493109960001"
ATTACHMENT_ID = "widget16510493307470001"
SELF_NODE = "381c5c2911ffd2c8ea518523385eeeec"
LAYOUT = {REASON_ID: "textarea", RENEWAL_NOTE_ID: "text", DETAIL_ID: "fieldList",
          TOTAL_ID: "formula", METHOD_ID: "radioV2", DATE_ID: "date", ATTACHMENT_ID: "attachmentV2"}
COLUMNS = {PURPOSE_ID: "input", OWNER_ID: "input", AMOUNT_ID: "amount"}


def entry_fields():
    """Display the known payment controls while the applicant fills the form."""
    field_types = {**LAYOUT, **COLUMNS, OWNER_ID: "payment_owner"}

    def control(fid, name, required=True, **properties):
        return {"id": fid, "name": name, "type": field_types[fid], "required": required, **properties}

    return [
        control(REASON_ID, "付款事由", max_length=2000),
        control(RENEWAL_NOTE_ID, "续费说明", required=False,
                description="包月、包季或包年套餐默认在付款后取消自动续费。如需保留自动续费，请在付款事由中注明。"),
        control(DETAIL_ID, "业务明细", children=[
            control(PURPOSE_ID, "业务用途", max_length=200),
            control(OWNER_ID, "业务归属部门", max_length=180),
            control(AMOUNT_ID, "金额", currency="CNY", scale=2),
        ]),
        control(TOTAL_ID, "付款金额汇总", required=False,
                source_field=DETAIL_ID, amount_field=AMOUNT_ID, currency="CNY", scale=2),
        control(METHOD_ID, "付款方式", options=[]),
        control(DATE_ID, "付款日期"),
        control(ATTACHMENT_ID, "附件", required=False),
    ]


def load_definition(access):
    code = FORMS["PAYMENT"][1]
    raw = fs.transport.call("GET", "/approval/v4/approvals/" + code, access, params={"locale": "zh-CN"}).get("data") or {}
    try:
        if raw.get("status") != "ACTIVE" or raw.get("approval_code") not in (None, code):
            raise ValueError()
        form = json.loads(raw["form"]) if isinstance(raw["form"], str) else raw["form"]
        nodes = raw["node_list"]
        relation = raw.get("form_widget_relation") or {}
        if isinstance(relation, str):
            relation = json.loads(relation)
        if not isinstance(relation, dict) or relation.get("groups") or not isinstance(nodes, list):
            raise ValueError()
        candidates = [n for n in nodes if n.get("need_approver") is True]
        if (len(candidates) != 1 or candidates[0].get("node_id") != SELF_NODE
                or candidates[0].get("approver_chosen_multi") is not True or candidates[0].get("node_type") != "AND"):
            raise ValueError()
        fields = _fields(form, LAYOUT)
    except (TypeError, ValueError, KeyError, AttributeError):
        raise HTTPException(409, "运营付款审批模板已变化，请重新核验") from None
    return fields, fs.digest({"form": form, "nodes": nodes, "relation": relation})


def _fields(raw, layout):
    if not isinstance(raw, list) or len(raw) != len(layout):
        raise ValueError()
    result, seen = [], set()
    for item in raw:
        fid, kind = item["id"], item["type"]
        if (fid in seen or layout.get(fid) != kind or type(item.get("required")) is not bool
                or item.get("display_condition") or item.get("externalData") or item.get("visible") is False):
            raise ValueError()
        seen.add(fid)
        field = {"id": fid, "name": item["name"], "type": "payment_owner" if fid == OWNER_ID else kind,
                 "required": item["required"]}
        if fid in (PURPOSE_ID, OWNER_ID, REASON_ID):
            field["max_length"] = {PURPOSE_ID: 200, OWNER_ID: 180, REASON_ID: 2000}[fid]
        if kind == "fieldList":
            field["required"] = True  
            field["children"] = _fields(item.get("children"), COLUMNS)
        elif kind == "amount":
            if (item.get("option") or {}).get("currencyRange") != ["CNY"]:
                raise ValueError()
            field.update(currency="CNY", scale=2)
        elif kind == "formula":
            field.update(source_field=DETAIL_ID, amount_field=AMOUNT_ID, currency="CNY", scale=2)
        elif kind in {"radioV2", "date", "text"}:
            field = widgets.schema_fields([item], {fid: kind})[0]
        result.append(field)
    return result


def approver_node():
    return {"id": SELF_NODE, "name": "审批人（会签）", "multiple": True, "required": True}


def resolve_rows(db, user, values):
    raw = values.get(DETAIL_ID)
    if not isinstance(raw, list) or not 1 <= len(raw) <= 20:
        raise HTTPException(422, "请填写1至20行付款业务明细")
    rows = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict) or set(item) != set(COLUMNS):
            raise HTTPException(422, "付款明细字段不完整或包含未知字段")
        purpose, owner = item[PURPOSE_ID], item[OWNER_ID]
        if not isinstance(purpose, str) or not 1 <= len(purpose.strip()) <= 200 or not isinstance(owner, dict):
            raise HTTPException(422, "请填写业务用途并选择业务归属")
        profile_id = None
        if owner.get("kind") == "SHOP" and set(owner) == {"kind", "profile_id"} and isinstance(owner["profile_id"], str):
            profile = acl.get_profile(db, user, owner["profile_id"])
            site = official_site(db, profile)
            profile_id = profile.id
        elif owner.get("kind") == "OTHER" and set(owner) == {"kind", "label"} and isinstance(owner["label"], str):
            label = owner["label"].strip()
            
            if not 1 <= len(label) <= 180 or re.search(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-[A-Za-z]{2}(?![A-Za-z])", label):
                raise HTTPException(422, "非店铺归属请填写公司公共、部门或项目；店铺费用请通过店铺选项选择")
            site = "非店铺：" + label
        else:
            raise HTTPException(422, "请选择店铺或填写非店铺业务归属")
        try:
            if isinstance(item[AMOUNT_ID], bool) or not isinstance(item[AMOUNT_ID], (str, int, float)):
                raise ValueError()
            amount = Decimal(str(item[AMOUNT_ID]))
            if not amount.is_finite() or not 0 < amount < Decimal("100000000000000") or amount != amount.quantize(Decimal("0.01")):
                raise ValueError()
        except (InvalidOperation, ValueError):
            raise HTTPException(422, "每行金额须为人民币正数，最多保留两位小数") from None
        rows.append({"row_number": index, "profile_id": profile_id, "site_text": site,
                     "purpose": purpose.strip(), "amount": format(amount, ".2f"), "currency": "CNY"})
    return rows


def encode(fields, values, rows, files, *, preview=False):
    if set(values) - set(LAYOUT):
        raise HTTPException(422, "付款表单包含未知字段")
    converted, controls = [], []
    simple_values = dict(values)
    total = sum((Decimal(r["amount"]) for r in rows), Decimal(0))
    for field in fields:
        fid, kind = field["id"], field["type"]
        if kind == "fieldList":
            detail = [[{"id": PURPOSE_ID, "type": "input", "value": r["purpose"]},
                       {"id": OWNER_ID, "type": "input", "value": r["site_text"]},
                       {"id": AMOUNT_ID, "type": "amount", "value": fs.numeric_value(r["amount"]), "currency": "CNY"}]
                      for r in rows]
            controls.append({"id": fid, "type": "fieldList", "value": detail})
            simple_values.pop(fid, None)
        elif kind == "formula":
            
            controls.append({"id": fid, "type": "formula", "value": fs.numeric_value(total)})
            simple_values.pop(fid, None)
        elif preview and fid == ATTACHMENT_ID:
            simple_values.pop(fid, None)
        else:
            converted.append({**field, "type": "input" if kind == "textarea" else kind})
    base, refs = widgets.encode_fields(converted, simple_values, depts={}, contacts={}, shops={}, files=files)
    for field in base:
        if field["id"] == REASON_ID:
            field["type"] = "textarea"
    return base + controls, refs, format(total, ".2f")


def preview_nodes(access, open_id, department_id, controls):
    data = fs.transport.call("POST", "/approval/v4/instances/preview", access,
        params={"user_id_type": "open_id"}, json={"user_id": open_id, "approval_code": FORMS["PAYMENT"][1],
        "department_id": department_id, "form": json.dumps(controls, ensure_ascii=False), "locale": "zh-CN"}).get("data") or {}
    nodes = data.get("preview_nodes")
    if not isinstance(nodes, list) or not nodes:
        raise HTTPException(409, "飞书未返回可核验的审批流程，请稍后重新预览")
    selected = []
    for node in nodes:
        if not isinstance(node, dict) or (node.get("is_approver_type_free") is not None and type(node["is_approver_type_free"]) is not bool):
            raise HTTPException(409, "飞书审批节点信息不完整，请重新核验")
        known = SELF_NODE in {node.get("node_id"), node.get("custom_node_id")}
        if node.get("is_approver_type_free") is True and not known:
            raise HTTPException(409, "飞书自选审批节点已变化，请重新核验")
        if known:
            
            
            selected.append(approver_node())
    if len(selected) > 1:
        raise HTTPException(409, "飞书自选审批节点重复，请重新核验")
    return selected


def link_receipt(db, submission, data=None):
    """The submission row is locked by the caller; receipt and allocations commit together."""
    context = submission.context or {}
    grouped = {}
    for row in context.get("rows", []):
        if row.get("profile_id"):
            grouped.setdefault(row["profile_id"], []).append(row)
    for profile_id, rows in grouped.items():
        link = db.query(ApprovalLink).filter_by(instance_code=submission.instance_code, profile_id=profile_id).first()
        if link:
            expected = [{key: value for key, value in row.items() if key != "profile_id"} for row in rows]
            if (link.approval_code != context["approval_code"] or link.flow_type != "PAYMENT"
                    or payment_link.output(link) != expected):
                raise HTTPException(409, "已有关联的审批流程或付款明细与原提交不一致，请核对原记录")
        else:
            link = ApprovalLink(profile_id=profile_id, instance_code=submission.instance_code,
                approval_code=context["approval_code"], flow_type="PAYMENT", status="UNKNOWN", linked_by=submission.owner_id,
                allocation_note="门户付款申请按已确认的店铺业务明细自动关联")
            db.add(link)
            db.flush()
            for row in rows:
                db.add(PaymentRow(link_id=link.id, instance_code=submission.instance_code,
                    **{key: value for key, value in row.items() if key != "profile_id"}))
            db.flush()
        if data and data.get("status"):
            from .approval_sync import merge_link, merge_status
            if data.get("form") is not None:
                merge_link(link, data)
            else:
                merge_status(link, data, status_field="status")
