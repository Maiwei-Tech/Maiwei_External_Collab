"""自动接单的审批、地址和重复记录检查；发票填写规则统一由原生成器负责。"""
from __future__ import annotations

from fba_inbound.invoice_vendor import VendorResolutionError, resolve_invoice_vendor
from fba_invoice import params

from .errors import AutomationError


def vendor_for(content, filename, approval):
    try:
        vendor = resolve_invoice_vendor(content, filename, approval, strict=True)
    except VendorResolutionError as error:
        raise AutomationError("VENDOR_UNRESOLVED", str(error)) from error
    if not vendor:
        raise AutomationError("VENDOR_UNRESOLVED", "表格 N3、文件名和审批评论未能安全确定服务商，请检查原件及审批物流决定")
    return vendor


def choose_address(items):
    if not items:
        raise AutomationError("ADDRESS_UNAVAILABLE",
                              "未找到该店铺的发货地址。请到“FBA 补货入库”检查并补充发货地址，再重试当前任务。")
    clean = [a for a in items if not a.issues]
    if not clean:
        issues = "；".join(dict.fromkeys(issue for address in items for issue in address.issues))
        raise AutomationError("ADDRESS_UNAVAILABLE",
                              "该店铺的发货地址均有资料错误：" + issues
                              + " 请到“FBA 补货入库”修正地址，再重试当前任务。")
    
    for address in clean:
        if address.is_default and address.source == "manual":
            return address
    return next((a for a in clean if a.is_default), clean[0])


def validate_approval(approval, plan):
    from fba_inbound.approval import store_matches
    if not approval.instance_code or not approval.initiator_uid:
        raise AutomationError("APPROVAL_INVALID", "审批缺实例号或发起人，不能自动处理")
    if (approval.status or "").upper() not in {"PENDING", "APPROVED"}:
        raise AutomationError("APPROVAL_STATUS_INVALID", "审批已撤回、驳回或状态不受支持")
    if not store_matches(approval, plan.shop_name):
        raise AutomationError(
            "APPROVAL_STORE_MISMATCH",
            f"审批店铺为 {approval.delivery_store or '未填写'}，文件店铺为 {plan.shop_name}，"
            "两者不一致，请核对审批编号和发货原件。",
        )
    department = params.department_of_approval(approval)
    country = params.normalize_country(approval.delivery_country) or params.country_from_shop(plan.shop_name)
    expected = params.country_from_shop(plan.shop_name)
    if expected and country != expected:
        raise AutomationError("COUNTRY_MISMATCH", "审批目的国与店铺站点不一致")
    if not department or not country:
        raise AutomationError("INVOICE_SCOPE_MISSING", "审批中无法确定发货部门或目的国")
    return department, country


def check_existing_invoice(engine, instance, vendor, fingerprint):
    from sqlalchemy import text
    with engine.connect() as conn:
        found = conn.execute(text(
            "SELECT id FROM fba_invoice_run WHERE instance_code = :ic AND vendor = :vendor "
            "AND plan_fingerprint = :fp LIMIT 1"
        ), {"ic": instance, "vendor": vendor, "fp": fingerprint}).first()
    if found:
        raise AutomationError("MANUAL_INVOICE_CONFLICT", "该审批已有同票人工发票，自动服务不覆盖；请从原页面处理")
