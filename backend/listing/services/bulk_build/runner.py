
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import copy
import json
import re
import sys
import time
import traceback
from typing import Any, Dict, List, Optional

from . import builder, store
from listing.services.copy_submission_guard import check_copy_attributes


def _safe_log(log):
    """See the collaboration README for environment and data scope."""
    def _log(msg=""):
        try:
            log(msg)
            return
        except UnicodeEncodeError:
            pass
        except Exception:  # noqa: BLE001 日志失败绝不能影响跑批
            return
        text = str(msg)
        stdout_enc = getattr(getattr(sys, "stdout", None), "encoding", None) or ""
        for enc in (stdout_enc, "gbk", "ascii"):
            if not enc:
                continue
            try:
                log(text.encode(enc, "replace").decode(enc, "replace"))
                return
            except Exception:  # noqa: BLE001 这个编码也不行,换下一个
                continue
    return _log


class RowFailed(Exception):
    """带阶段信息的失败,方便页面显示「卡在哪一步」。"""

    def __init__(self, stage: str, msg: str, issues: Optional[List] = None):
        super().__init__(msg)
        self.stage = stage
        self.msg = msg
        self.issues = issues or []


def _row_json(row: Dict[str, Any], name: str) -> dict:
    value = row.get(name + "_json", row.get(name)) or {}
    if isinstance(value, str):
        value = json.loads(value)
    return copy.deepcopy(value) if isinstance(value, dict) else {}


def _assert_copy_complete(attributes):
    issues = check_copy_attributes(attributes)
    if issues:
        raise RowFailed("copy", "; ".join(issue["message"] for issue in issues), issues)


def _history_identity(row, auth, sku=None):
    return dict(shop={"id": int(row["shop_id"]), "shopName": row.get("shop_name"),
                      "sid": row.get("sid")},
                auth=auth, sku=sku or row["msku"], marketplace_id=row["marketplace_id"])


def _record_result(engine, row, auth, body, response, *, operation, sku=None, log=print):
    """Keep each actual response before another attempt can overwrite the bulk row."""
    try:
        from listing.services import listing_records as lr
        status = str(response.get("status") or "").upper()
        lr.upsert_listing_record(
            engine, **_history_identity(row, auth, sku), product_type=body["productType"],
            payload=copy.deepcopy(body), amazon_result={**response, "ok": status in ("VALID", "ACCEPTED")},
            operation=operation, checked=False)
        row["_lifecycle_failure_recorded"] = status in ("INVALID", "REJECTED") or any(
            isinstance(issue, dict) and str(issue.get("severity") or "").upper() == "ERROR"
            for issue in response.get("issues") or [])
    except store.LeaseLost:
        raise
    except Exception as exc:
        log(f"    Listing 过程记录未保存:{type(exc).__name__};不改变原提交/回查结果")


def _record_stage(engine, row, auth, *, operation, status, stage, sku=None,
                  body=None, issues=None, label=None, deduplicate=False, log=print):
    try:
        from listing.services import listing_records as lr
        lr.append_listing_lifecycle_event(
            engine, **_history_identity(row, auth, sku), operation=operation, status=status,
            stage=stage, product_type=(body or {}).get("productType") or row.get("product_type"),
            issues=issues, label=label, deduplicate=deduplicate,
            snapshot={"batchId": row.get("batch_id"), "bulkRowId": row.get("id"),
                      "stage": stage, "status": status})
        row["_lifecycle_failure_recorded"] = stage == "failure"
    except store.LeaseLost:
        raise
    except Exception as exc:
        log(f"    Listing 过程节点未保存:{type(exc).__name__};不改变原提交/回查结果")


def _record_fix(engine, row, auth, body, before, *, sku=None, label="已应用自动修复", log=print):
    
    after = body.get("attributes") or {}
    changed = sorted(key for key in set(before) | set(after)
                     if key not in before or key not in after or before[key] != after[key])
    if changed:
        _record_stage(engine, row, auth, operation="LOCAL_VALIDATION", status="FIX_APPLIED",
                      stage="fix", sku=sku, body=body,
                      label=f"{label}（字段：{', '.join(changed)}）", log=log)


def _request_preview(engine, row, auth, body, *, sku=None, log=print):
    """Both parent and child use COS preparation and one bounded media retry."""
    from listing.services import sp_api_client as spa

    def request():
        return spa.put_listings_item(
            refresh_token=auth["refresh_token"], seller_id=auth["seller_id"],
            sku=sku or row["msku"], marketplace_id=row["marketplace_id"],
            region=auth.get("region"), body=body,
            mode="VALIDATION_PREVIEW", issue_locale=None)

    try:
        return request()
    except Exception as exc:
        if getattr(exc, "status_code", None) != 400:
            raise
        message = str(exc).lower()
        if "invalid ssl certificate on server" in message:
            from listing.services import image_cdn
            before = copy.deepcopy(body["attributes"])
            repaired, count = image_cdn.repair_ssl_image_urls(before)
            if not count:
                raise
            body["attributes"] = repaired
            _record_fix(engine, row, auth, body, before, sku=sku,
                        label="图片证书报错，已核对相同原图并切换HTTPS直链", log=log)
        elif ("unable to retrieve media content" in message
              and "media download timed out" in message):
            _record_stage(engine, row, auth, operation="VALIDATION_PREVIEW", status="INVALID",
                          stage="failure", sku=sku, body=body,
                          label="Amazon 图片抓取超时，准备一次预检重试；未执行正式提交", log=log)
            log("    Amazon 抓图超时，使用相同图片重试预检一次；未执行正式提交")
        else:
            raise
        return request()  


def _record_local_failure(engine, row, failure, *, log=print):
    seller = row.get("_lifecycle_seller_id")
    if seller and not row.get("_lifecycle_failure_recorded"):
        _record_stage(engine, row, {"seller_id": seller}, operation="LOCAL_VALIDATION",
                      status="LOCAL_INVALID", stage="failure",
                      issues=failure.issues or [{"code": "BULK_LOCAL_BLOCK", "severity": "ERROR",
                                                "message": failure.msg[:300]}],
                      label=f"批量创建本地校验未通过（{failure.stage}）", log=log)


def _put_submission(engine, row, auth, body, result, *, parent_msku="", log=print):
    """Persist intent, fence the PUT, then persist its receipt before any other work."""
    from listing.services import sp_api_client as spa

    _assert_copy_complete(body.get("attributes") or {})
    sku = parent_msku or row["msku"]
    receipt = {"msku": sku, "submitted": None, "status": None, "submissionId": None}
    if parent_msku:
        receipt["payload"] = copy.deepcopy(body)
        result["parentSubmission"] = receipt
        result["submissionTarget"] = "parent"
    else:
        result.update(receipt)
        result["submissionTarget"] = "row"
        receipt = result
    fields = {"stage": "variation" if parent_msku else "submit", "status": "checking",
              "msku": row["msku"], "product_type": body["productType"],
              "result_json": result, "issues_json": [],
              "note": "提交意图已保存;结果未确认,只可回查,不可自动重提"}
    if parent_msku:
        fields["parent_msku"] = parent_msku
    else:
        fields["payload_json"] = body
    store.update_row(engine, row["id"], **fields)
    row.update(copy.deepcopy(fields))
    _record_stage(engine, row, auth, operation="SUBMIT", status="SUBMITTING", stage="submitting",
                  sku=sku, body=body, label="批量提交意图已保存，准备发送 Amazon", log=log)
    store.assert_run_owner(engine)
    try:
        sub = spa.put_listings_item(
            refresh_token=auth["refresh_token"], seller_id=auth["seller_id"], sku=sku,
            marketplace_id=row["marketplace_id"], region=auth.get("region"),
            body=body, mode=None, issue_locale=None)
    except store.LeaseLost:
        raise
    except Exception as exc:  
        from listing.services import image_cos
        if isinstance(exc, getattr(image_cos, "CosImageError", ())):
            
            
            receipt.update(submitted=False, status=None, notSent=True)
            result["rowStatus"] = "failed"
            fields = dict(status="failed", stage="images", result_json=result,
                          note="图片准备未完成，尚未向 Amazon 发送正式请求；恢复图片通道后可重新预检")
            store.update_row(engine, row["id"], **fields)
            row.update(copy.deepcopy(fields))
            _record_stage(engine, row, auth, operation="LOCAL_VALIDATION", status="NOT_SENT",
                          stage="failure", sku=sku, body=body, label=fields["note"], log=log)
            return None
        receipt["transportError"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        result["rowStatus"] = "checking"
        store.update_row(engine, row["id"], result_json=result,
                         note="提交结果未知;仅回查 Amazon,不会自动重提")
        row["result_json"] = copy.deepcopy(result)
        _record_stage(engine, row, auth, operation="SUBMIT", status="UNKNOWN", stage="unknown",
                      sku=sku, body=body,
                      label=f"提交结果未知（{type(exc).__name__}），等待只读回查", log=log)
        log(f"    提交结果未知 {sku}: {type(exc).__name__};等待只读回查")
        return None

    sub = sub if isinstance(sub, dict) else {}
    status = str(sub.get("status") or "").upper()
    receipt.update({"submitted": True if status in ("ACCEPTED", "INVALID", "REJECTED") else None,
                    "status": sub.get("status"), "submissionId": sub.get("submissionId"),
                    "issues": sub.get("issues") or []})
    row_status = ("accepted" if status == "ACCEPTED" and not parent_msku else
                  "failed" if status in ("INVALID", "REJECTED") else "checking")
    result["rowStatus"] = row_status
    fields = {"status": row_status, "result_json": result, "issues_json": receipt["issues"],
              "note": ("Amazon 已受理,等待目录回查;受理不代表可售" if status == "ACCEPTED"
                       else "Amazon 明确拒绝提交" if row_status == "failed"
                       else "提交结果待确认;仅回查,不自动重提")}
    
    row.update(copy.deepcopy(fields))
    store.update_row(engine, row["id"], **fields)
    _record_result(engine, row, auth, body, sub, operation="SUBMIT", sku=sku, log=log)
    log(f"    Amazon {sku}: {status or 'UNKNOWN'} {sub.get('submissionId') or ''}")
    return sub


def reconcile_submission(engine, row: Dict[str, Any], log=print) -> Dict[str, Any]:
    """GET only: absence never authorizes another PUT.

    A recovered parent intent cannot advance to child submission in this batch.
    The operator must link/submit the child manually in the single-item workbench.
    """
    from listing.services import sp_api_client as spa

    log = _safe_log(log)
    result = _row_json(row, "result")
    parent = result.get("parentSubmission") or {}
    checking_parent = (result.get("submissionTarget") == "parent"
                       or (row.get("stage") == "variation" and result.get("submissionTarget") != "row"))
    sku = (parent.get("msku") or row.get("parent_msku") if checking_parent else row.get("msku")) or ""
    accepted = str(result.get("status") or "").upper() == "ACCEPTED" or row.get("status") == "accepted"
    status = "accepted" if accepted and not checking_parent else "checking"
    note = "Amazon 目录结果尚未确认;仅回查,不自动重提"
    fields = {}
    auth = None
    try:
        if not sku:
            raise ValueError("Missing persisted submission MSKU")
        auth = _auth_for(engine, int(row["shop_id"]))
        item = spa.get_listings_item(
            refresh_token=auth["refresh_token"], seller_id=auth["seller_id"], sku=sku,
            marketplace_id=row["marketplace_id"], region=auth.get("region"),
            included_data="summaries,issues,attributes") or {}
    except store.LeaseLost:
        raise
    except Exception as exc:
        result["reconciliation"] = "unknown"
        result["readbackError"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        if auth and sku:
            _record_stage(engine, row, auth, operation="QUERY", status="QUERY_UNAVAILABLE",
                          stage="unknown", sku=sku, deduplicate=True,
                          label="Amazon 状态回查失败，保持待确认；不会自动重新提交", log=log)
        log(f"    回查未确认 {sku}: {type(exc).__name__};保持 {status}")
    else:
        try:
            from listing.services import listing_records as lr
            lr.record_listing_observation(engine, **_history_identity(row, auth, sku),
                                          amazon_result=item, product_type=row.get("product_type"))
        except store.LeaseLost:
            raise
        except Exception as exc:
            log(f"    Listing 回查节点未保存:{type(exc).__name__};不改变原回查结果")
        result.pop("readbackError", None)
        summaries = [s for s in (item.get("summaries") or [])
                     if not s.get("marketplaceId") or s["marketplaceId"] == row["marketplace_id"]]
        summary = next((s for s in summaries if s.get("asin")), summaries[0] if summaries else {})
        asin = str(summary.get("asin") or "").strip()
        issues = item.get("issues") or []
        errors = [i for i in issues if str(i.get("severity") or "").upper() == "ERROR"
                  and str(i.get("code") or "") != "100521"]
        fields["issues_json"] = issues
        result["amazonStatuses"] = summary.get("status") or []
        image_suppressed = any(str(i.get("code")) == "18320" for i in errors)
        rejected = not asin and (any(str(i.get("code")) != "18320" for i in errors)
                                or str(item.get("status") or "").upper() in ("INVALID", "REJECTED"))
        suppressed = image_suppressed or bool(asin and (errors or not result["amazonStatuses"]))
        if checking_parent:
            parent["readback"] = {"summaries": summaries, "issues": issues,
                                  "attributes": item.get("attributes") or {}}
            result["parentSubmission"] = parent
            parent["reconciliation"] = "rejected" if rejected else "suppressed" if suppressed else "pending"
            result["reconciliation"] = "parent_" + parent["reconciliation"]
            if rejected:
                status = "failed"
                note = "Amazon 回查返回父体拒绝/ERROR;子体未提交,请先处理父体问题"
            else:
                note = "父体回查已保存;子体未提交,本批次继续仅回查;请在单条工作台人工关联父体并提交子体"
        elif asin:
            body = _row_json(row, "payload")
            no_image = result.get("needImage")
            if no_image is None:
                attributes = item.get("attributes")
                if not isinstance(attributes, dict):
                    attributes = body.get("attributes")
                if isinstance(attributes, dict):
                    no_image = not bool(attributes.get("main_product_image_locator"))
            if image_suppressed:
                no_image = True
            status = "need_image" if no_image else "done"
            result.update({"asin": asin, "needImage": no_image,
                           "reconciliation": "suppressed" if suppressed else "verified"})
            fields.update(asin=asin, stage="done")
            note = f"已核实 ASIN {asin};目录存在不代表可售"
            if suppressed:
                note += ";Amazon 返回压制/问题,请核对"
            if no_image:
                note += ";待补主图(18320)"
            elif no_image is None:
                note += ";主图状态未确认"
        elif rejected:
            status = "failed"
            result["reconciliation"] = "rejected"
            note = "Amazon 回查返回拒绝/ERROR;请处理问题,不会自动重提"
        elif suppressed:
            result["reconciliation"] = "suppressed"
            note = "Amazon 返回主图压制(18320),但 ASIN 尚未确认;仅回查,不自动重提"
        else:
            result["reconciliation"] = "pending"
    result["rowStatus"] = status
    fields.update(status=status, result_json=result, note=note)
    store.update_row(engine, row["id"], **fields)
    row.update(copy.deepcopy(fields))
    return result


def _submit_row(engine, row, auth, body, result, *, title, images, preview, log):
    from . import learning

    sub = _put_submission(engine, row, auth, body, result, log=log)
    if sub is None or str(sub.get("status") or "").upper() not in ("ACCEPTED", "INVALID", "REJECTED"):
        return result
    rejected_issues = []
    repaired_keys = set()
    if str(sub.get("status") or "").upper() in ("INVALID", "REJECTED") and sub.get("issues"):
        rejected_issues = list(sub["issues"])
        try:
            learning.record_failure(engine, marketplace_id=row["marketplace_id"],
                                    product_type=body["productType"], issues=rejected_issues)
        except store.LeaseLost:
            raise
        except Exception as exc:
            log(f"    拒因台账记录失败:{type(exc).__name__}")
        
        retry = False
        try:
            from listing.services import auto_repair
            before = copy.deepcopy(body.get("attributes") or {})
            repair = auto_repair.auto_repair(
                engine, sku=row["msku"], product_type=body["productType"],
                marketplace_id=row["marketplace_id"], shop_id=int(row["shop_id"]),
                attributes=body["attributes"], issues=sub["issues"],
                validate_fn=lambda attrs: [i for i in (preview({**body, "attributes": attrs}).get("issues") or [])
                                            if str(i.get("severity") or "").upper() == "ERROR"],
                item_name=title, max_rounds=1, image_urls=images[:3])
            if repair.get("repairedAttributes") and repair.get("appliedFixes"):
                body["attributes"] = repair["repairedAttributes"]
                _record_fix(engine, row, auth, body, before, label="Amazon 拒绝后已应用自动修复", log=log)
                validation = preview(body)
                retry = str(validation.get("status") or "").upper() == "VALID" and not any(
                    str(i.get("severity") or "").upper() == "ERROR" for i in (validation.get("issues") or []))
                if retry:
                    repaired_keys = {key for key, value in body["attributes"].items()
                                     if key not in before or before[key] != value}
        except store.LeaseLost:
            raise
        except Exception as exc:
            log(f"    提交拒因修复跳过:{type(exc).__name__}: {str(exc)[:90]}")
        if retry:
            _record_stage(engine, row, auth, operation="LOCAL_VALIDATION", status="RETRY",
                          stage="retry", body=body, label="自动修复通过预检，开始重试提交", log=log)
            sub = _put_submission(engine, row, auth, body, result, log=log)
            if sub is None:
                return result

    status = str(sub.get("status") or "").upper()
    if status in ("INVALID", "REJECTED"):
        try:
            if (sub.get("issues") or []) != rejected_issues:
                learning.record_failure(engine, marketplace_id=row["marketplace_id"],
                                        product_type=body["productType"], issues=sub.get("issues") or [])
        except store.LeaseLost:
            raise
        except Exception as exc:
            log(f"    拒因台账记录失败:{str(exc)[:90]}")
        raise RowFailed("submit", f"Amazon 拒绝提交({status})", sub.get("issues") or [])
    if status != "ACCEPTED":
        return result

    if repaired_keys:
        try:
            learning.record_fix(
                engine, marketplace_id=row["marketplace_id"], product_type=body["productType"],
                codes={str(issue.get("code") or "") for issue in rejected_issues},
                added={key: True for key in repaired_keys}, fix_kind="validated_ai_repair",
                issues=rejected_issues,
                note="拒绝后的修复 payload 经 Amazon 预检 VALID，随后提交已受理")
        except store.LeaseLost:
            raise
        except Exception as exc:
            log(f"    已验证修法记录跳过:{type(exc).__name__}")

    return reconcile_submission(engine, row, log=log)


def _auth_for(engine, shop_id: int, expect_seller: str = "") -> dict:
    from listing.services import schema_cache as sc
    auth = sc.get_auth_for_shop(engine, shop_id)
    if not auth:
        raise RowFailed("attributes", f"取不到 shop {shop_id} 的 SP-API 授权")
    if expect_seller and auth.get("seller_id") != expect_seller:
        raise RowFailed("attributes",
                        f"卖家账号不对(拿到 {auth.get('seller_id')},期望 {expect_seller})")
    return auth



_NEVER_DROP = {
    "item_name", "bullet_point", "product_description", "generic_keyword",
    "brand", "manufacturer", "model_name", "model_number", "part_number",
    "purchasable_offer", "list_price", "fulfillment_availability",
    "supplier_declared_has_product_identifier_exemption",
    "externally_assigned_product_identifier", "merchant_suggested_asin",
    "recommended_browse_nodes", "country_of_origin", "condition_type",
    "parentage_level", "child_parent_sku_relationship", "variation_theme",
    "main_product_image_locator",
}

_DEMANDED_FIELD = re.compile(r"field\W{1,8}([a-z][a-z0-9_]*)", re.I)




_NEUTRAL_SUBFIELD_VALUES = ("regular", "standard", "normal", "average")


def _demanded_fields(errs: List[Dict[str, Any]]) -> set:
    """从 Amazon 报文里抽出被点名的子字段名(「the field ‘"body_type"’ …」)。"""
    return {m.group(1).lower() for e in errs
            for m in _DEMANDED_FIELD.finditer(str(e.get("message") or ""))}


def _owner_attrs(attrs: Dict[str, Any], props: Dict[str, Any], demanded: set):
    """哪些属性的子字段里有 Amazon 点名要的那个 —— 就是它们引来的这条必填。"""
    for name in list(attrs):
        if name not in props:
            continue
        sub = (((props.get(name) or {}).get("items") or {}).get("properties") or {})
        if sub and (demanded & set(sub)):
            yield name, sub


subfield_filled = builder.subfield_filled     


def fill_neutral_subfields(body: Dict[str, Any], errs: List[Dict[str, Any]],
                           props: Dict[str, Any], *, log=print) -> List[str]:
    """See the collaboration README for environment and data scope."""
    demanded = _demanded_fields(errs)
    if not demanded:
        return []
    attrs = body.get("attributes") or {}
    filled = []
    for name, sub in _owner_attrs(attrs, props, demanded):
        items = attrs.get(name)
        if not isinstance(items, list):
            continue
        for field in sorted(demanded & set(sub)):
            enum = [str(x) for x in ((sub.get(field) or {}).get("enum") or [])]
            pick = next((v for v in _NEUTRAL_SUBFIELD_VALUES if v in enum), "")
            if not pick:
                continue
            for it in items:
                if isinstance(it, dict) and not subfield_filled(it, field):
                    it[field] = pick
                    filled.append(f"{name}.{field}={pick}")
    if filled:
        log(f"    按中性枚举值补上:{', '.join(filled)}(表示「不分档」,不是尺码断言)")
    return filled


def _derive_size_class(size_value: str) -> str:
    """从尺码值反推 size_class —— 这是**推导**不是猜:'m' 只能是 alpha,'42' 只能是 numeric。"""
    s = str(size_value or "").strip().lower()
    if not s:
        return ""
    if s.startswith("numeric_") or s.replace(".", "").isdigit():
        return "numeric"
    if s.startswith("go_"):
        return "numeric_go"
    if any(ch.isalpha() for ch in s):
        return "alpha"
    return ""


def complete_or_drop_composites(body: Dict[str, Any], props: Dict[str, Any],
                                required_top: List[str], *, log=print,
                                never_drop: Optional[set] = None,
                                drop: bool = True) -> List[str]:
    """See the collaboration README for environment and data scope."""
    attrs = body.get("attributes") or {}
    notes: List[str] = []
    req_top = set(required_top or [])
    for name in list(attrs):
        node = props.get(name) or {}
        items_schema = node.get("items") or {}
        sub = items_schema.get("properties") or {}
        need = [k for k in (items_schema.get("required") or []) if k in sub]
        if not need:
            continue
        items = attrs.get(name)
        if not isinstance(items, list) or not items:
            continue
        incomplete = False
        for it in items:
            if not isinstance(it, dict):
                continue
            for field in need:
                if subfield_filled(it, field):     
                    continue
                enum = [str(v) for v in ((sub.get(field) or {}).get("enum") or [])]
                pick = ""
                if len(enum) == 1:                                  
                    pick = enum[0]
                elif field in ("size_class",):                      
                    cand = _derive_size_class(it.get("size") or it.get("size_to") or "")
                    pick = cand if (not enum or cand in enum) else ""
                if not pick:                                        
                    pick = next((v for v in _NEUTRAL_SUBFIELD_VALUES if v in enum), "")
                if pick:
                    it[field] = pick
                    notes.append(f"{name}.{field}={pick}")
                else:
                    incomplete = True
        if incomplete:
            
            
            
            
            
            
            
            
            if not drop:
                
                
                notes.append(f"{name} 子字段 {need} 填不全 —— 需要人工补")
            elif name in req_top or name in _NEVER_DROP or name in (never_drop or set()):
                notes.append(f"{name} 子字段填不全但它是必填,留给人")
            else:
                attrs.pop(name, None)
                notes.append(f"撤掉 {name}(子字段 {need} 填不全,不许替买家编)")
    if notes:
        log(f"    复合属性补全/清理:{'; '.join(notes)}")
    return notes


def drop_unsupportable_optional(body: Dict[str, Any], errs: List[Dict[str, Any]],
                                props: Dict[str, Any], required: List[str],
                                *, log=print) -> List[str]:
    """See the collaboration README for environment and data scope."""
    req = set(required or [])
    attrs = body.get("attributes") or {}
    demanded = _demanded_fields(errs)
    if not demanded:
        return []
    dropped = []
    for name, _sub in _owner_attrs(attrs, props, demanded):
        if name in req or name in _NEVER_DROP:
            continue
        attrs.pop(name, None)
        dropped.append(name)
    if dropped:
        log(f"    撤掉可选属性 {', '.join(dropped)} —— Amazon 要的子字段"
            f"({', '.join(sorted(demanded))})枚举里没有中性值,不许替买家编")
    return dropped


def _readback_asin(auth: Dict[str, Any], sku: str, marketplace_id: str, *, log=print) -> str:
    """回读这条 MSKU 现在挂的 ASIN;拿不到就返回空串,**绝不抛**。

    ★ included_data 必须是**逗号串**不是 list —— 传 list 时 summaries 会静默回空,
      而空 summaries 看起来跟「listing 不存在」一模一样(我因此误报过一次「没建成」)。
    """
    from listing.services import sp_api_client as spa
    try:
        item = spa.get_listings_item(
            refresh_token=auth["refresh_token"], seller_id=auth["seller_id"], sku=sku,
            marketplace_id=marketplace_id, region=auth.get("region"),
            included_data="summaries")
        for s in ((item or {}).get("summaries") or []):
            a = (s or {}).get("asin")
            if a:
                return str(a)
    except Exception as e:                                        # noqa: BLE001
        log(f"    (ASIN 回读跳过:{type(e).__name__}: {str(e)[:90]})")
    return ""


def backfill_asins(engine, batch_id: int, *, log=print) -> int:
    """把这批「已提交但 asin 还空着」的行补上 ASIN。

    Amazon 异步分配,提交后立刻回读常常还没有;批次收尾再扫一遍能捞回大部分。
    这个函数**可反复跑**,只补空的,不改任何状态。
    """
    rows = [r for r in store.list_rows(engine, batch_id)
            if str(r.get("status")) in ("done", "need_image") and not str(r.get("asin") or "").strip()]
    if not rows:
        return 0
    got = 0
    for r in rows:
        ssku = (r.get("msku") or "").strip() or r.get("source_sku")
        try:
            auth = _auth_for(engine, int(r["shop_id"]))
        except Exception as e:                                    # noqa: BLE001
            log(f"    (ASIN 补录跳过 {ssku}:{str(e)[:70]})")
            continue
        asin = _readback_asin(auth, ssku, r["marketplace_id"], log=log)
        if asin:
            store.update_row(engine, int(r["id"]), asin=asin)
            got += 1
    log(f"ASIN 补录:{got}/{len(rows)} 行拿到")
    return got


def process_row(engine, row: Dict[str, Any], *, submit: bool = False, log=print) -> Dict[str, Any]:
    """Validate a row, optionally submit, and distinguish receipt from catalog evidence.

    Missing artwork does not block submission. Only a readback ASIN permits
    done/need_image; neither status promises buyability. Durable callers own
    cancellation, recovery, run limits and final notifications.
    """
    from listing.services import sp_api_client as spa
    from listing.router import _prepare_sp_api_attributes

    log = _safe_log(log)
    if row.get("status") in ("checking", "accepted"):
        return reconcile_submission(engine, row, log=log)
    rid = row["id"]
    row.pop("_lifecycle_seller_id", None)
    row["_lifecycle_failure_recorded"] = False
    src = row["source_sku"]
    mk = row["marketplace_id"]
    ssku = (row.get("msku") or "").strip() or src
    row["msku"] = ssku
    log(f"[行{row['excel_row']}] {src} → {ssku} @ {row['shop_name']} {row['price']}")

    auth = _auth_for(engine, int(row["shop_id"]))
    
    row["_lifecycle_seller_id"] = auth.get("seller_id")

    previous = _row_json(row, "result")
    stored_body = _row_json(row, "payload")
    resume_preview = bool(submit and previous.get("previewed")
                          and previous.get("submitted") is False and stored_body)
    if resume_preview:
        body = stored_body
        pt = body["productType"]
        pt_src = "stored_preview"
        attrs = body.get("attributes") or {}
        title = str((attrs.get("item_name") or [{}])[0].get("value") or "")
        images = [i["media_location"] for name, values in attrs.items()
                  if name.endswith("_image_locator") or name.startswith("other_product_image_locator_")
                  for i in values if i.get("media_location")]
        no_image = not bool(attrs.get("main_product_image_locator"))
        st, st_note = previous.get("searchTerms", ""), "stored_preview"
        log("    沿用已预检 payload 和运营 MSKU,重新预检后提交")
    else:
        
        store.update_row(engine, rid, stage="copy")
        prod = builder.load_product(engine, src, marketplace_id=mk)
        title = (prod.get("final_title") or "").strip()
        if not title:
            raise RowFailed("copy", "没有文案(final_title 为空)—— 先生成文案再建")

        
        store.update_row(engine, rid, stage="keywords")
        st, st_note = builder.search_terms(prod, title, engine=engine)
        log(f"    搜索词: {st_note}" + (f" → {len(st)} 字符" if st else ""))

        
        store.update_row(engine, rid, stage="attributes")
        pt, pt_src, browse_node = builder.resolve_product_type(engine, auth, mk, prod)
        if not pt:
            raise RowFailed("attributes", "定不了类目:竞品链接查不到 PT,分类器也没给候选")
        
        
        store.update_row(engine, rid, product_type=pt)
        log(f"    PT={pt}({pt_src})" + (f" 浏览节点={browse_node}" if browse_node
                                        else " ★ 没拿到浏览节点(部分类目必填,可能回 90220)"))

        from listing.services import supplier_fact_store
        from listing.services.supplier_facts import retain_row_confirmations
        prod = supplier_fact_store.for_bulk(engine, prod)
        retain_row_confirmations(prod, previous)
        procurement = prod.get("supplier_facts") or {}
        if procurement:
            store.update_row(engine, rid, result_json={**previous, "supplierFacts": procurement})
            for warning in procurement.get("errors") or []:
                log("    采购资料: " + warning)

        
        store.update_row(engine, rid, stage="images")
        images = list(prod.get("artwork") or [])
        no_image = not images
        if no_image:
            log("    没有美工图:允许提交;核实 ASIN 后标待补图,不代表可售")

        
        try:
            attrs = builder.build_attributes(engine, row=row, prod=prod, product_type=pt,
                                             image_urls=images, st=st, browse_node=browse_node)
        except ValueError as e:
            
            
            raise RowFailed("attributes", str(e))
        from .copy_repair import repair_overlong_copy
        old_copy_report = previous.pop("copyRepair", None)
        copy_report = {}
        repaired = repair_overlong_copy(attrs, row=row, product=prod, product_type=pt,
                                       log=log, report=copy_report)
        if copy_report:
            previous["copyRepair"] = copy_report
        if copy_report or old_copy_report:
            store.update_row(engine, rid, result_json={**previous, "supplierFacts": procurement})
        if repaired != attrs:
            _record_fix(engine, row, auth,
                        {"productType": pt, "attributes": repaired}, attrs,
                        label="AI文案超限已精简并通过独立复核，仅用于本行提交", log=log)
            attrs = repaired
        _assert_copy_complete(attrs)
        
        
        prepared = _prepare_sp_api_attributes(
            engine, attrs, ssku, product_type=pt, marketplace_id=mk,
            shop_id=int(row["shop_id"]), fulfillment_intent=row.get("fulfillment") or "FBA",
            fresh_schema=True)

        body = {"productType": pt, "requirements": "LISTING", "attributes": prepared}

    
    from listing.services import image_cos
    body = image_cos.prepare_body(body, sku=ssku, seller_id=auth["seller_id"],
        marketplace_id=mk, operation="bulk_prepare", engine=engine)
    prepared = body["attributes"]
    _assert_copy_complete(prepared)
    
    
    
    
    
    
    try:
        from listing.services import main_image_guard as _mig
        from config import config as _cfg
        _c = (_cfg.get("listing") or {}).get("main_image_guard") or {}
        if _c.get("enabled", True):
            
            
            
            _err, _warn = _mig.check(prepared, skip_main_image=True, sku=ssku)
            if _err and any("CERTIFICATE_VERIFY_FAILED" in str(error) for error in _err):
                from listing.services import image_cdn
                repaired, count = image_cdn.repair_ssl_image_urls(prepared)
                if count:
                    before = copy.deepcopy(prepared)
                    body["attributes"] = prepared = repaired
                    _record_fix(engine, row, auth, body, before,
                                label="主图证书验证失败，已逐字节核对并切换HTTPS直链", log=log)
                    _err, _warn = _mig.check(prepared, skip_main_image=True, sku=ssku)
            for _w in _warn:
                log(f"    ★ 主图提醒:{_w}")
            if _err and _c.get("block", True):
                raise RowFailed("images", "主图不合规:" + ";".join(_err))
            if _err:
                log(f"    ★ 主图不合规但闸门为告警模式,放行:{_err}")
    except RowFailed:
        raise
    except Exception as e:                                    # noqa: BLE001
        log(f"    ★ 主图闸门自身异常(放行):{type(e).__name__}: {e}")

    
    
    
    
    
    try:
        from listing.services import trademark_blocklist as tb
        hits = tb.scan_attributes(engine, prepared)
        if hits:
            raise RowFailed("attributes", "文案含疑似第三方商标/IP:" + "、".join(
                f"{lbl}「{tm}」" for lbl, tm in hits)
                + " —— Amazon 会判商标徽标滥用下架并扣账户健康,已拦截未提交")
    except RowFailed:
        raise
    except Exception as e:                                    # noqa: BLE001
        log(f"    ★ 商标扫描异常(放行):{type(e).__name__}: {e}")

    
    
    
    
    
    
    
    try:
        from listing.services import image_ip_scan as _iis
        _ierr, _iwarn = _iis.check_before_submit(engine, src)
        for _w in _iwarn:
            log(f"    ★ 图片提醒:{_w}")
        if _ierr:
            raise RowFailed("attributes", ";".join(_ierr))
    except RowFailed:
        raise
    except Exception as e:                                    # noqa: BLE001
        log(f"    ★ 产品图侵权检查异常(放行):{type(e).__name__}: {e}")

    preview_status = ""
    preview_failures = []
    learned_failure_keys = set()

    def _preview(b):
        nonlocal preview_status
        _assert_copy_complete(b.get("attributes") or {})
        try:
            response = _request_preview(engine, row, auth, b, log=log)
        except Exception as exc:
            _record_stage(engine, row, auth, operation="VALIDATION_PREVIEW", status="UNKNOWN",
                          stage="unknown", body=b, label=f"预检未取得结果（{type(exc).__name__}）", log=log)
            raise
        _record_result(engine, row, auth, b, response, operation="VALIDATION_PREVIEW", log=log)
        preview_status = str(response.get("status") or "").upper()
        new_failures = []
        for issue in response.get("issues") or []:
            if str(issue.get("severity") or "").upper() != "ERROR":
                continue
            key = (str(issue.get("code") or ""),
                   tuple(_L.attributes_in_issue(issue)))
            if key not in learned_failure_keys:
                learned_failure_keys.add(key)
                new_failures.append(issue)
        if new_failures:
            preview_failures.extend(new_failures)
            try:
                _L.record_failure(engine, marketplace_id=mk, product_type=pt, issues=new_failures)
            except store.LeaseLost:
                raise
            except Exception as exc:
                log(f"    (失败台账记录跳过:{type(exc).__name__})")
        return response

    
    
    
    from . import learning as _L
    _lang = None
    try:
        from listing.services import schema_cache as _sc2
        _sch2 = _sc2.get_schema(engine, product_type=pt, marketplace_id=mk,
                                locale=_sc2.language_tag_for_marketplace(mk),
                                shop_id=int(row["shop_id"]))
        _props2 = ((_sch2 or {}).get("schema") or {}).get("properties") or {}
        _lang = _sc2.language_tag_for_marketplace(mk)
        if not resume_preview:
            _filled, _warn = _L.preapply(engine, body["attributes"], marketplace_id=mk,
                                         product_type=pt, props=_props2,
                                         mk_lang=(mk, _lang), log=log)
    except Exception as e:                                        # noqa: BLE001
        log(f"    (失败台账预填跳过:{type(e).__name__}: {str(e)[:90]})")

    
    
    _amz_required: set = set()
    try:
        _amz_required = set(_L.missing_attributes_for(engine, marketplace_id=mk, product_type=pt))
        if _amz_required:
            log(f"    台账:这个类目历史上被点名缺过 {len(_amz_required)} 个属性,撤属性时会避开")
    except Exception:                                             # noqa: BLE001
        pass

    
    _parent_body = None
    _parent_receipt = {}
    if str(row.get("variation_group") or "").strip():
        from . import variation as _V
        _theme_excel = str(row.get("variation_theme") or "").strip().upper()
        try:
            from listing.services import schema_cache as _sc4
            _s4 = _sc4.get_schema(engine, product_type=pt, marketplace_id=mk,
                                  locale=_sc4.language_tag_for_marketplace(mk),
                                  shop_id=int(row["shop_id"]))
            _p4 = ((_s4 or {}).get("schema") or {}).get("properties") or {}
            _lang4 = _sc4.language_tag_for_marketplace(mk)
        except Exception as e:                                    # noqa: BLE001
            raise RowFailed("attributes", f"取 schema 失败,变体没法建:{str(e)[:100]}")
        _theme = _V.theme_enum_value(_p4, _theme_excel)
        if not _theme:
            
            
            
            _sug = _V.theme_suggestions(_p4)
            raise RowFailed("attributes",
                            f"类目 {pt} 不支持按「{_theme_excel}」做变体。"
                            + (("本类目支持的维度:" + " / ".join(_sug)
                                + ("…" if len(_sug) >= 12 else "")) if _sug
                               else "本类目没有 variation_theme,做不了变体"))
        _sibs = [r for r in store.list_rows(engine, int(row["batch_id"]))
                 if str(r.get("variation_group") or "").strip()
                 == str(row["variation_group"]).strip()
                 and r.get("shop_id") == row.get("shop_id")]
        _psku = _V.parent_sku(str(row["variation_group"]).strip(), _sibs)
        for sibling in _sibs:
            receipt = _row_json(sibling, "result").get("parentSubmission") or {}
            if (receipt.get("msku") == _psku
                    and receipt.get("reconciliation") != "rejected"
                    and str(receipt.get("status") or "").upper() not in ("INVALID", "REJECTED")):
                _parent_receipt = receipt
                break
            if (sibling.get("parent_msku") == _psku and sibling.get("status") in
                    ("checking", "accepted", "done", "need_image")):
                _parent_receipt = {"msku": _psku, "submitted": None, "status": None}
        
        _need_parent = True
        try:
            spa.get_listings_item(refresh_token=auth["refresh_token"],
                                  seller_id=auth["seller_id"], sku=_psku,
                                  marketplace_id=mk, region=auth.get("region"),
                                  included_data="summaries")
            _need_parent = False
            log(f"    变体:父体 {_psku} 已存在,直接挂靠")
        except store.LeaseLost:
            raise
        except Exception as exc:
            if _parent_receipt and submit:
                evidence = {"msku": ssku, "submitted": False, "parentSubmission": _parent_receipt,
                            "submissionTarget": "parent", "rowStatus": "checking"}
                fields = {"status": "checking", "stage": "variation", "parent_msku": _psku,
                          "payload_json": body, "result_json": evidence}
                store.update_row(engine, rid, **fields)
                row.update(copy.deepcopy(fields))
                return reconcile_submission(engine, row, log=log)
            if getattr(exc, "status_code", None) != 404:
                raise RowFailed("variation", "父体状态查询失败;未提交父体,请稍后回查") from exc
        if _need_parent and submit:
            _pbody, _stripped = _V.make_parent_body(body, theme_value=_theme, mk=mk,
                                                    lang=_lang4, props=_p4)
            log(f"    变体:先建父体 {_psku}(维度 {_theme};已剥掉 {', '.join(_stripped) or '无'})")
            def _ppreview(b):
                _assert_copy_complete(b.get("attributes") or {})
                try:
                    response = _request_preview(engine, row, auth, b, sku=_psku, log=log)
                except Exception as exc:
                    _record_stage(engine, row, auth, operation="VALIDATION_PREVIEW", status="UNKNOWN",
                                  stage="unknown", sku=_psku, body=b,
                                  label=f"父体预检未取得结果（{type(exc).__name__}）", log=log)
                    raise
                _record_result(engine, row, auth, b, response,
                               operation="VALIDATION_PREVIEW", sku=_psku, log=log)
                return response

            
            
            
            
            
            _preq = list(((_s4 or {}).get("schema") or {}).get("required") or [])
            _ppv = _ppreview(_pbody)
            for _ in range(3):
                if str(_ppv.get("status") or "").upper() == "VALID":
                    break
                _before = copy.deepcopy(_pbody.get("attributes") or {})
                _pdrop = _V.shrink_parent(
                    _pbody, [i for i in (_ppv.get("issues") or [])
                             if str(i.get("severity", "")).upper() == "ERROR"], _p4, _preq)
                if not _pdrop:
                    break
                _record_fix(engine, row, auth, _pbody, _before, sku=_psku,
                            label="父体已移除 Amazon 点名的不适用属性", log=log)
                log(f"    变体:父体撤掉 {', '.join(_pdrop)}(空壳不需要,Amazon 点名了)")
                _ppv = _ppreview(_pbody)

            
            
            
            
            
            
            
            
            
            
            for _pround in range(2):
                if str(_ppv.get("status") or "").upper() == "VALID":
                    break
                _perrs = [i for i in (_ppv.get("issues") or [])
                          if str(i.get("severity", "")).upper() == "ERROR"]
                if _perrs:
                    log(f"    变体:父体撤无可撤,{len(_perrs)} 条 ERROR → "
                        f"父体也走一次 auto_repair(第 {_pround + 1}/2 轮)")
                    try:
                        from listing.services import auto_repair as _par
                        _before = copy.deepcopy(_pbody.get("attributes") or {})
                        _prp = _par.auto_repair(
                            engine, sku=_psku, product_type=pt, marketplace_id=mk,
                            shop_id=int(row["shop_id"]), attributes=_pbody["attributes"],
                            issues=_perrs,
                            validate_fn=lambda at: [
                                i for i in (_ppreview({**_pbody, "attributes": at}).get("issues") or [])
                                if str(i.get("severity", "")).upper() == "ERROR"],
                            item_name=title, max_rounds=2, image_urls=images[:3])
                        
                        if _prp.get("repairedAttributes"):
                            _pbody["attributes"] = _prp["repairedAttributes"]
                            try:   
                                complete_or_drop_composites(_pbody, _p4, _preq, log=log,
                                                            never_drop=_amz_required)
                            except Exception as _e:               # noqa: BLE001
                                log(f"    (父体复合属性补全跳过:{str(_e)[:70]})")
                            _pfix = list((_prp.get("appliedFixes") or {}).keys())
                            if _pfix:
                                log(f"    变体:父体 AI 补了 {', '.join(_pfix)}")
                            _record_fix(engine, row, auth, _pbody, _before, sku=_psku,
                                        label="父体已应用自动修复", log=log)
                            _ppv = _ppreview(_pbody)
                    except Exception as _e:                       # noqa: BLE001
                        log(f"    (父体 auto_repair 没跑成,不阻塞原有流程:"
                            f"{type(_e).__name__}: {str(_e)[:80]})")

            if str(_ppv.get("status") or "").upper() != "VALID" or any(
                    str(i.get("severity") or "").upper() == "ERROR" for i in (_ppv.get("issues") or [])):
                _pi = [f"[{i.get('code')}]{str(i.get('message'))[:90]}"
                       for i in (_ppv.get("issues") or [])][:3]
                raise RowFailed("variation", f"父体 {_psku} 预检没过:{'; '.join(_pi)}")
            _parent_body = _pbody
        _dims = [] if resume_preview else _V.apply_child_role(body, parent=_psku, theme_value=_theme,
                                    dim_value=str(row.get("variation_value") or ""),
                                    mk=mk, lang=_lang4, props=_p4)
        store.update_row(engine, rid, parentage="child", parent_msku=_psku)
        log(f"    变体:本行挂到 {_psku},维度 {', '.join(_dims) or '(空)'}")

    store.update_row(engine, rid, stage="preview", payload_json=body)
    learning_before = copy.deepcopy(body.get("attributes") or {})
    res = _preview(body)
    errs = [i for i in (res.get("issues") or [])
            if str(i.get("severity", "")).upper() == "ERROR"]
    if resume_preview and (errs or preview_status != "VALID"):
        store.update_row(engine, rid, issues_json=res.get("issues") or [])
        raise RowFailed("preview", "已保存 payload 重新预检未通过;请核对后再提交", res.get("issues") or [])
    if errs:
        log(f"    预检 {len(errs)} 条 ERROR → auto_repair(看图 {min(len(images),3)} 张)")
        from listing.services import auto_repair as ar
        _before = copy.deepcopy(body.get("attributes") or {})
        rp = ar.auto_repair(
            engine, sku=ssku, product_type=pt, marketplace_id=mk,
            shop_id=int(row["shop_id"]), attributes=body["attributes"], issues=errs,
            validate_fn=lambda at: [i for i in (_preview({**body, "attributes": at}).get("issues") or [])
                                    if str(i.get("severity", "")).upper() == "ERROR"],
            item_name=title, max_rounds=2, image_urls=images[:3])
        
        
        if rp.get("repairedAttributes"):
            body["attributes"] = rp["repairedAttributes"]
            
            
            
            try:
                from listing.services import schema_cache as _sc3
                _s3 = _sc3.get_schema(engine, product_type=pt, marketplace_id=mk,
                                      locale=_sc3.language_tag_for_marketplace(mk),
                                      shop_id=int(row["shop_id"]))
                _p3 = ((_s3 or {}).get("schema") or {}).get("properties") or {}
                _r3 = list(((_s3 or {}).get("schema") or {}).get("required") or [])
                complete_or_drop_composites(body, _p3, _r3, log=log, never_drop=_amz_required)
            except Exception as e:                                # noqa: BLE001
                log(f"    (复合属性补全跳过:{type(e).__name__}: {str(e)[:80]})")
            _record_fix(engine, row, auth, body, _before, label="预检失败后已应用自动修复", log=log)
        fixed = list((rp.get("appliedFixes") or {}).keys())
        if fixed:
            log(f"    AI 补了:{', '.join(fixed)}")
        
        res = _preview(body)
        errs = [i for i in (res.get("issues") or [])
                if str(i.get("severity", "")).upper() == "ERROR"]

    
    
    
    
    if errs:
        from listing.services import schema_cache as _sc
        try:
            _sch = _sc.get_schema(engine, product_type=pt, marketplace_id=mk,
                                  locale=_sc.language_tag_for_marketplace(mk),
                                  shop_id=int(row["shop_id"]))
            _props = ((_sch or {}).get("schema") or {}).get("properties") or {}
            _req = list(((_sch or {}).get("schema") or {}).get("required") or [])
            _before = copy.deepcopy(body.get("attributes") or {})
            _filled_now = fill_neutral_subfields(body, errs, _props, log=log)
            if _filled_now:
                _record_fix(engine, row, auth, body, _before, label="已补齐 Amazon 要求的中性枚举值", log=log)
                errs = [i for i in (_preview(body).get("issues") or [])
                        if str(i.get("severity", "")).upper() == "ERROR"]
                log(f"    补中性值后重新预检:{'VALID' if not errs else f'仍有 {len(errs)} 条 ERROR'}")
            _before = copy.deepcopy(body.get("attributes") or {})
            if errs and drop_unsupportable_optional(body, errs, _props,
                                                     list(set(_req) | _amz_required), log=log):
                _record_fix(engine, row, auth, body, _before, label="已移除无法支持的可选属性", log=log)
                errs = [i for i in (_preview(body).get("issues") or [])
                        if str(i.get("severity", "")).upper() == "ERROR"]
                log(f"    撤完重新预检:{'VALID' if not errs else f'仍有 {len(errs)} 条 ERROR'}")
        except Exception as e:                                    # noqa: BLE001
            log(f"    (条件必填收尾这一步跳过:{type(e).__name__}: {str(e)[:100]})")

    issues = [{"code": str(i.get("code")), "message": str(i.get("message"))[:300],
               "attributeNames": list(i.get("attributeNames") or [])} for i in errs]
    if errs:
        store.update_row(engine, rid, payload_json=body, issues_json=issues)
        
        
        
        _act = [a for a in (_L.HUMAN_GATE_ACTION.get(str(i.get("code"))) for i in errs) if a]
        if _act:
            raise RowFailed("preview", f"预检没过,{len(errs)} 条 ERROR ——「重跑无效」:"
                            + _act[0], issues)
        raise RowFailed("preview", f"预检没过,{len(errs)} 条 ERROR", issues)

    if preview_status != "VALID":
        raise RowFailed("preview", f"预检未明确通过({preview_status or 'UNKNOWN'}),未提交 Amazon")

    
    if preview_failures:
        changed = {key for key, value in body["attributes"].items()
                   if key not in learning_before or learning_before[key] != value}
        try:
            _L.record_fix(
                engine, marketplace_id=mk, product_type=pt,
                codes={str(issue.get("code") or "") for issue in preview_failures},
                added={key: True for key in changed}, issues=preview_failures,
                fix_kind="validated_ai_repair",
                note="当前商品修复后的完整 payload 经 Amazon VALIDATION_PREVIEW 明确 VALID")
        except store.LeaseLost:
            raise
        except Exception as exc:
            log(f"    (已验证修法记录跳过:{type(exc).__name__})")

    result = {"msku": ssku, "productType": pt, "ptSource": pt_src,
              "searchTerms": st, "searchTermsNote": st_note,
              "images": len(images), "needImage": no_image, "previewed": True}
    for key in ("supplierFacts", "userFactConfirmations", "copyRepair"):
        if key in previous:
            result[key] = previous[key]
    if not resume_preview and prod.get("supplier_facts"):
        result["supplierFacts"] = prod["supplier_facts"]
    if _parent_receipt:
        result["parentSubmission"] = _parent_receipt

    
    if not submit:
        
        
        result.update(submitted=False, rowStatus="previewed")
        store.update_row(engine, rid, stage="preview", status="previewed",
                         product_type=pt, msku=ssku, payload_json=body,
                         issues_json=[],          
                         note="试跑:预检通过,**未提交 Amazon**"
                              + ("(且无主图)" if no_image else ""),
                         result_json={**result, "submitted": False})
        log("    预检 VALID(未提交,dry-run)" + ("  ★ 无主图" if no_image else ""))
        return result

    if _parent_body is not None:
        store.update_row(engine, rid, payload_json=body)
        _pres = _put_submission(engine, row, auth, _parent_body, result, parent_msku=_psku, log=log)
        if _pres is None:
            return result
        _parent_status = str(_pres.get("status") or "").upper()
        if _parent_status in ("INVALID", "REJECTED"):
            raise RowFailed("variation", f"父体 {_psku} 提交被拒({_parent_status})", _pres.get("issues") or [])
        if _parent_status != "ACCEPTED":
            return result

    return _submit_row(engine, row, auth, body, result, title=title,
                       images=images, preview=_preview, log=log)


def _refresh_counters(engine, batch_id, log):
    for attempt in range(3):
        try:
            return store.refresh_batch_counters(engine, batch_id)
        except store.LeaseLost:
            raise
        except Exception as exc:
            log(f"    批次计数刷新失败({attempt + 1}/3):{type(exc).__name__}: {str(exc)[:100]}")
            if attempt < 2:
                time.sleep(0.1)
    return {}


def run_batch(engine, batch_id: int, *, submit: bool = False, limit: int = 0,
              managed: bool = False, log=print) -> Dict[str, Any]:
    """Run a bounded quantum; durable callers own revival, finalization and notification.

    done/failed/needImage retain the legacy processed-row count contract.
    previewed/checking/accepted separately describe work that is not verified complete.
    """
    log = _safe_log(log)
    store.set_batch_status(engine, batch_id, "running")
    if not managed:
        revived = store.revive_stale_running(engine, batch_id)
        if revived:
            log(f"回收上一轮中断残留的 {revived} 行")

    rows = store.list_rows(engine, batch_id, status="pending")
    unassigned = [r for r in rows if not str(r.get("msku") or "").strip()]
    if unassigned:
        from . import msku as M
        
        assignments = M.assign_for_rows(engine, rows)
        for row in unassigned:
            if row["id"] in assignments:
                msku, source = assignments[row["id"]]
                store.update_row(engine, row["id"], msku=msku, msku_source=source)

    done = failed = need_image = 0
    outcomes = {"previewed": 0, "checking": 0, "accepted": 0}
    while not limit or (done + failed + need_image) < limit:
        row = store.claim_next_row(engine, batch_id)
        if not row:
            break
        try:
            result = process_row(engine, row, submit=submit, log=log)
            status = result.get("rowStatus", row.get("status"))
            if status in outcomes:
                outcomes[status] += 1
            if status == "failed":
                failed += 1
            elif status == "need_image":
                need_image += 1
            else:
                done += 1
        except store.LeaseLost:
            raise
        except RowFailed as exc:
            if row.get("status") in ("checking", "accepted"):
                raise  
            failed += 1
            store.update_row(engine, row["id"], stage=exc.stage, status="failed",
                             note=exc.msg[:500], issues_json=exc.issues)
            _record_local_failure(engine, row, exc, log=log)
            log(f"    [失败:{exc.stage}] {exc.msg}")
        except Exception as exc:
            if row.get("status") in ("checking", "accepted"):
                raise
            failed += 1
            store.update_row(engine, row["id"], status="failed",
                             note=f"{type(exc).__name__}: {str(exc)[:400]}",
                             result_json={**_row_json(row, "result"),
                                          "traceback": traceback.format_exc()[-2000:]})
            log(f"    [失败:未预期] {type(exc).__name__}: {str(exc)[:200]}")
        _refresh_counters(engine, batch_id, log)
        time.sleep(0.8)

    if submit and not managed:
        try:
            backfill_asins(engine, batch_id, log=log)
        except store.LeaseLost:
            raise
        except Exception as exc:
            log(f"    ASIN 补录跳过:{type(exc).__name__}: {str(exc)[:100]}")

    counters = _refresh_counters(engine, batch_id, log)
    rows = store.list_rows(engine, batch_id)
    statuses = {r["status"] for r in rows}
    remaining = sum(r["status"] == "pending" for r in rows)
    if statuses & {"checking", "accepted"}:
        batch_status = "checking"
    elif statuses & {"pending", "running"}:
        batch_status = "paused"
    elif statuses & {"failed", "blocked"}:
        batch_status = "partial" if statuses & {"done", "need_image", "previewed"} else "failed"
    elif "previewed" in statuses:
        batch_status = "previewed"
    elif statuses and statuses <= {"done", "need_image"}:
        batch_status = "done"
    else:
        batch_status = "paused"
    if not managed:
        store.set_batch_status(engine, batch_id, batch_status)
    log(f"本轮处理 {done + failed + need_image} 行;预检 {outcomes['previewed']},"
        f"待确认 {outcomes['checking'] + outcomes['accepted']},失败 {failed},剩余 {remaining}")
    if submit and not managed and batch_status in ("done", "partial", "failed"):
        from . import notify
        notify.notify_batch_done(engine, batch_id, log=log)
    return {"done": done, "failed": failed, "needImage": need_image,
            **outcomes, "remaining": remaining, "counters": counters, "status": batch_status}
