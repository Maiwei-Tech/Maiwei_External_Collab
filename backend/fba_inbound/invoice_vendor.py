"""服务商来源：表格 N3 → 文件名 → 已授权审批评论；无结果留给人工。"""
import logging

from fba_invoice.engine import read_channel_raw
from fba_invoice.vendors import REGISTRY, _KEYWORDS, guess_vendor
from .logistics_carrier import resolve_payload

log = logging.getLogger(__name__)


class VendorResolutionError(ValueError):
    """自动入口不能安全确定服务商。"""


def _vendor_from_text(text, source, strict):
    if not strict:
        return guess_vendor(text)
    keys = {key for word, key in _KEYWORDS if word in str(text or "")}
    if len(keys) > 1:
        raise VendorResolutionError(source + "包含多家服务商，无法唯一确定发票模板")
    return next(iter(keys), None)


def resolve_invoice_vendor(content, filename, approval=None, *, strict=False):
    """strict 仅供自动入口；普通页面保留原来的默认值与人工兜底。"""
    vendor = _vendor_from_text(read_channel_raw(content, filename), "表格 N3", strict)
    if not vendor:
        vendor = _vendor_from_text(filename, "文件名", strict)
    if vendor or approval is None or not approval.instance_code:
        return vendor
    
    from fba_automation.live_feishu import list_comments

    try:
        decision = resolve_payload({
            "comment_list": list_comments(approval.instance_code),
            "form": [
                {"name": "发货国家", "value": approval.delivery_country},
                {"name": "运输方式", "value": approval.transport_mode},
            ],
        })
        if decision["status"] not in {"OK", "HUMAN_OVERRIDE"}:
            return None
        carrier = decision["carrier"]
        
        return next((key for key, value in REGISTRY.items() if value.display == carrier), None)
    except Exception as error:
        if strict:
            raise VendorResolutionError("审批评论读取或解析失败，无法确定服务商，请修复后重试") from error
        log.warning("FBA 审批服务商读取失败 serial=%s，需人工选择", approval.serial_number, exc_info=True)
        return None


def resolve_approval_transport(approval):
    """仅在表格和文件名均无运输方式时调用；冲突评论不能静默退回旧表单。"""
    from fba_automation.live_feishu import list_comments
    from .plan_parser import FbaPlanValidationError, TransportKind

    modes = {"空运": TransportKind.AIR, "空派": TransportKind.AIR,
             "海运": TransportKind.SEA, "海派": TransportKind.SEA,
             "卡航": TransportKind.TRUCK, "卡派": TransportKind.TRUCK,
             "陆运": TransportKind.TRUCK}
    try:
        decision = resolve_payload({
            "comment_list": list_comments(approval.instance_code),
            "form": [{"name": "发货国家", "value": approval.delivery_country},
                     {"name": "运输方式", "value": approval.transport_mode}],
        })
    except Exception as error:
        raise FbaPlanValidationError("表格和文件名缺少运输方式，审批评论读取失败，请稍后重试。") from error
    if decision["status"] in {"OK", "HUMAN_OVERRIDE"}:
        channel = decision.get("channel") or ""
        found = {kind for word, kind in modes.items() if word in channel}
        if len(found) == 1:
            return found.pop()
    elif decision["status"] == "NONE":
        kind = modes.get(str(approval.transport_mode or "").strip())
        if kind:
            return kind
    raise FbaPlanValidationError("表格和文件名缺少运输方式，审批物流决定不明确，请核对审批中的运输方式及改派评论。")
