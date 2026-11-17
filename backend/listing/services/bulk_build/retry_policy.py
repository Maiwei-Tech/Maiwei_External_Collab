"""Read-only retry guidance shared by the batch view and the locked reset action."""
from __future__ import annotations

import json
import re
from collections import Counter

RETRY_HISTORY_MAX_BYTES = 8192
RESULT_MAX_BYTES = 60000


def _json(row, key, default):
    value = row.get(key, row.get(key + "_json"))
    if isinstance(value, type(default)):
        return value
    try:
        parsed = json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def _decision(category, label, action, *, eligible=False, manual=False, reason=""):
    return {"eligible": eligible, "requires_confirmation": manual,
            "category": category, "label": label, "action": action, "reason": reason or action}


def issue_summary(issues):
    """A labelled diagnostic summary; the full issues remain in submission events."""
    return [{"code": str(i.get("code") or "")[:80],
             "message": str(i.get("message") or "")[:200],
             "attributeNames": [str(a)[:128] for a in (i.get("attributeNames") or [])[:5]]}
            for i in issues[:5] if isinstance(i, dict)]


def receipt_summary(result):
    """Keep authoritative receipt identity/state, never duplicate large payload/readback bodies."""
    fields = ("msku", "status", "submitted", "submissionId", "asin", "reconciliation",
              "submissionTarget", "rowStatus", "needImage", "previewed", "legacyParentUncertain",
              "transportError", "readbackError", "amazonStatuses", "notSent")
    saved = {key: result[key] for key in fields if key in result}
    parent = result.get("parentSubmission")
    if isinstance(parent, dict) and parent:
        saved["parentSubmission"] = {key: parent[key] for key in fields if key in parent}
    return saved


def _uncertain_receipt(receipt):
    if not isinstance(receipt, dict) or not receipt:
        return False
    status = str(receipt.get("status") or "").upper()
    if status == "ACCEPTED" or receipt.get("asin"):
        return True
    if status in {"INVALID", "REJECTED"} or receipt.get("reconciliation") == "rejected":
        return False
    return bool(receipt.get("transportError") or receipt.get("submissionId")
                or receipt.get("reconciliation") in {"unknown", "pending", "suppressed", "verified"}
                or ("submitted" in receipt and receipt["submitted"] is not False)
                or status)


def _uncertain_parent(receipt):
    if not isinstance(receipt, dict) or not receipt:
        return False
    return (_uncertain_receipt(receipt)
            or (receipt.get("submitted") is not False
                and str(receipt.get("status") or "").upper() not in {"INVALID", "REJECTED"}
                and receipt.get("reconciliation") != "rejected"))


def classify(row):
    """Eligibility concerns safe reset; manual corrections still require an explicit acknowledgement."""
    result = _json(row, "result", {})
    status = row.get("status")
    if status in {"done", "need_image", "previewed"} and row.get("stage") == "preview" \
            and result.get("submitted") is False:
        status = "previewed"
    if status in {"checking", "accepted"}:
        return _decision("checking", "只可回查",
                         "继续回查 Amazon 结果；提交结果确认前不可重新提交。")
    if status == "blocked":
        return _decision("input", "表格资料待修正", "按原校验提示修改表格后重新上传。")
    if status == "need_image":
        parent = result.get("parentSubmission")
        if isinstance(parent, dict) and _uncertain_parent(parent) \
                and str(parent.get("status") or "").upper() != "ACCEPTED" \
                and not parent.get("asin"):
            return _decision("checking", "父体提交待核实",
                             "先在单条工作台回查父体结果，父体提交未确定前不能重新提交本组商品。")
        confirmed = bool(row.get("asin") or result.get("asin")
                         or (result.get("submitted") is True
                             and str(result.get("status") or "").upper() == "ACCEPTED"))
        return _decision("need_image" if confirmed else "checking",
                         "补图后重新预检" if confirmed else "历史提交待核实",
                         "先补齐主图，再明确选择重置并重新预检。" if confirmed
                         else "缺少已受理或 ASIN 凭据，请先在单条工作台核对 Amazon 结果。",
                         eligible=confirmed, manual=confirmed)
    if status != "failed":
        return _decision("other", "无需重试", "按当前行状态继续处理。")

    parent = result.get("parentSubmission")
    parent = parent if isinstance(parent, dict) else {}
    target = parent if result.get("submissionTarget") == "parent" else result
    rejected = (str(target.get("status") or "").upper() in {"INVALID", "REJECTED"}
                or target.get("reconciliation") == "rejected"
                or result.get("reconciliation") == "parent_rejected")
    before_parent_put = row.get("stage") == "variation" and any(
        message in str(row.get("note") or "") for message in ("未提交父体", "父体预检没过"))
    unsent_child = (result.get("submissionTarget") == "row" and result.get("notSent") is True
                    and result.get("submitted") is False and not result.get("status")
                    and not result.get("submissionId") and not result.get("asin"))
    parent_fenced = (_uncertain_parent(parent) and not (
        unsent_child and str(parent.get("status") or "").upper() == "ACCEPTED"))
    uncertain = (_uncertain_receipt(result) or parent_fenced
                 or row.get("asin")
                 or (result.get("submissionTarget") in {"row", "parent"}
                     and result.get("submitted") is not False
                     and not (str(result.get("status") or "").upper() in {"INVALID", "REJECTED"}
                              or result.get("reconciliation") in {"rejected", "parent_rejected"}))
                 or (row.get("stage") in {"submit", "variation"} and not rejected
                     and result.get("submitted") is not False and not before_parent_put))
    if uncertain:
        return _decision("checking", "提交凭据待核实",
                         "已有受理或不确定提交凭据，请在单条工作台回查；不可重置后再次提交。")

    issues = [i for i in _json(row, "issues", []) if isinstance(i, dict)]
    codes = {str(i.get("code") or "") for i in issues}
    messages = " ".join([str(row.get("note") or "")]
                        + [str(i.get("message") or "") for i in issues]
                        + [str(v) for v in _json(row, "errors", [])])
    lowered = messages.lower()
    from .learning import HUMAN_GATE_ACTION, HUMAN_ONLY_CODES

    human_codes = sorted(codes & HUMAN_ONLY_CODES)
    if human_codes:
        action = next((HUMAN_GATE_ACTION[c] for c in human_codes if c in HUMAN_GATE_ACTION),
                      "请在 Seller Central 完成对应品牌或类目审核，处理后再确认重新预检。")
        return _decision("manual_amazon", "Amazon 资格或内容待处理", action,
                         eligible=True, manual=True)
    if (codes & {"5561", "401", "403"} or re.search(r"\b(?:401|403)\b", messages)
            or any(s in lowered for s in ("sp-api 授权", "unauthorized", "accessdenied",
                                         "access denied", "invalid_grant", "refresh_token",
                                         "未授权", "权限不足", "授权失效", "令牌失效"))):
        return _decision("manual_auth", "店铺授权待处理",
                         "核对当前店铺的 SP-API 授权和权限；修复后选择此行重新预检。",
                         eligible=True, manual=True)
    if re.search(r"\b(?:COS_[A-Z_]+|CDN_NOT_READY|LOCAL_BACKUP_[A-Z_]+)\b", messages):
        return _decision("manual_image", "图片通道或原图待核对",
                         "先恢复 COS/CDN 通道或核对原图备份，再选择此行重新预检；无需重传整份表格。",
                         eligible=True, manual=True)
    if any(s in lowered for s in ("timeout", "timed out", "限流", "连接失败",
                                  "connectionerror", "connection reset", "temporarily",
                                  "429", "502", "503", "504", "超时")):
        return _decision("temporary", "临时服务异常",
                         "服务恢复后可重新预检，系统会重新获取资料并校验。",
                         eligible=True)
    
    
    if row.get("stage") == "copy" and re.match(
            r"(?:TypeError|AttributeError|NameError|UnboundLocalError|ImportError|"
            r"ModuleNotFoundError|OperationalError|ProgrammingError):",
            str(row.get("note") or "").strip()):
        return _decision("system_error", "文案读取服务异常",
                         "请联系技术修复文案读取服务后重新预检；无需因此重写文案或重新上传表格。",
                         eligible=True)
    copy_repair = result.get("copyRepair") or {}
    if (row.get("stage") == "copy" and isinstance(copy_repair, dict)
            and copy_repair.get("source") == "current_ai"
            and copy_repair.get("status") == "unavailable"):
        return _decision("system_error", "文案自动修复暂未完成",
                         "原文案已保留，自动精简或独立复核未取得可用结果；服务恢复后可重新预检，无需重新上传表格。",
                         eligible=True)
    if row.get("stage") == "copy" or any(s in lowered for s in ("没有文案", "文案含",
                                                              "疑似第三方商标", "br_copy",
                                                              "br_bullet")):
        return _decision("manual_copy", "文案待补充或修正",
                         "先生成或修正文案；表格中填写了文案时须修改原表重传，源文案修复后可确认重新预检。",
                         eligible=True, manual=True)
    if row.get("stage") == "images" or "18320" in codes or "主图不合规" in messages:
        return _decision("manual_image", "图片待处理",
                         "补齐或更换合规主图后，选择此行确认重新预检。",
                         eligible=True, manual=True)
    if any(s in messages for s in ("定不了类目", "不支持按", "做不了变体", "请提供", "未填写",
                                   "缺少真实", "缺少包装", "缺少重量", "缺少尺寸")):
        return _decision("manual_product", "商品资料待核对",
                         "核对源商品资料或变体设置；修改表格内容须重传，源资料修复后可确认重新预检。",
                         eligible=True, manual=True)
    return _decision("validation", "可重新校验与修复",
                     "重新读取资料并预检；AI 只在现有资料和类目规则内修复，通过后仍需明确选择真提交。",
                     eligible=True)


def summarize(rows):
    decisions = [row.get("retry") or classify(row) for row in rows]
    groups = Counter((d["category"], d["label"]) for d in decisions if d["category"] != "other")
    return {
        "retryable": sum(d["eligible"] and not d["requires_confirmation"] for d in decisions),
        "manual": sum(d["eligible"] and d["requires_confirmation"]
                      and d["category"] != "need_image" for d in decisions),
        "checking": sum(d["category"] == "checking" for d in decisions),
        "need_image": sum(d["eligible"] and d["category"] == "need_image" for d in decisions),
        "groups": [{"category": category, "label": label, "count": count}
                   for (category, label), count in groups.items()],
    }
