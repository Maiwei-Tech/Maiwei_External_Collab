"""逐商品读取失败原因；历史任务只 GET 原 operationId，不重试或改写执行状态。"""
from __future__ import annotations

from fba_inbound.errors import PRODUCT_RESTRICTION_REASONS, product_restriction_problems
from fba_inbound.shop_auth import FbaShopAuthError, build_client

from . import jobs
from .errors import AutomationError


def _report(step, problems, source):
    products = {}
    for problem in problems:
        code = problem.get("code")
        if code not in PRODUCT_RESTRICTION_REASONS:
            continue
        msku = problem.get("msku") or ""
        reasons = products.setdefault(msku, {})
        reasons[code] = {"code": code, "reason": PRODUCT_RESTRICTION_REASONS[code]}
    count = sum(bool(msku) for msku in products)
    codes = {code for reasons in products.values() for code in reasons}
    actions = []
    if "FBA_INB_0021" in codes:
        actions.append("在该店铺对应站点查看这些 MSKU 的销售申请")
    if "FBA_INB_0249" in codes:
        actions.append("查看商品合规要求，确认 Amazon 要求补交什么资料或进行哪项申诉")
    if "FBA_INB_0050" in codes:
        actions.append("核对商品包装长宽高、重量和单位")
    if codes & {"FBA_INB_0042", "FBA_INB_0043"}:
        actions.append("核对 MSKU 当前关联的 ASIN 是否与实物一致")
    return {
        "operationId": step.get("operation_id"), "failedAt": step["updated_at"], "source": source,
        "summary": f"原入仓操作被 Amazon 拒绝，已定位 {count} 个商品。具体原因见下方。" if count else
                   "原入仓操作被 Amazon 拒绝，但返回中没有可定位的 MSKU。",
        "items": [{"msku": msku, "reasons": list(reasons.values())} for msku, reasons in products.items()],
        "note": "这是当次失败原因，不代表商品当前仍受限制；本次查询不会重试或创建货件。",
        "nextStep": "；".join(actions) + "。若后台未显示相应问题，请把 MSKU、错误码和原操作号发给 Amazon 卖家支持，核查该次入仓为什么被拒。",
    }


def read(engine, row):
    if row["status"] not in {jobs.FAILED, jobs.PARTIAL} or not any(
        code in (row.get("error_message") or "") for code in PRODUCT_RESTRICTION_REASONS
    ):
        raise AutomationError("PRODUCT_PROBLEMS_NOT_APPLICABLE", "当前任务没有待查看的商品限制错误，请刷新任务详情")
    
    failed = [step for step in jobs.all_steps(engine, row["id"]) if step["state"] == "FAILED"]
    if not failed:
        raise AutomationError("PRODUCT_PROBLEMS_UNAVAILABLE", "未保存本次失败的操作明细，暂时无法定位具体商品")
    step = max(failed, key=lambda s: (s["updated_at"], s["created_at"], s["attempt"]))
    problems = (step["response"] or {}).get("productProblems")
    if problems:
        return _report(step, problems, "saved")
    if not step["operation_id"]:
        raise AutomationError("PRODUCT_PROBLEMS_UNAVAILABLE", "旧记录未保存商品明细和原操作号，无法从 Amazon 补查；请到对应店铺查询商品限制")
    expected = row["inputs"].get("shopAuth")
    if not expected:
        raise AutomationError("SHOP_AUTH_CHANGED", "旧记录未保存卖家和站点信息，无法安全补查商品明细")
    try:
        client, auth = build_client(engine, row["shop_name"])
    except FbaShopAuthError as error:
        raise AutomationError("SHOP_AUTH_CHANGED", str(error)) from None
    if expected != {"sellerId": auth["seller_id"], "marketplaceId": auth["marketplace_id"]}:
        raise AutomationError("SHOP_AUTH_CHANGED", "店铺授权对应的卖家或站点已变化，请恢复原授权后查询")
    try:
        response = client.get_operation_status(step["operation_id"])
    except Exception:
        raise AutomationError("PRODUCT_PROBLEMS_UNAVAILABLE", "暂时无法读取 Amazon 原操作明细，请稍后重新查询商品问题；不需要重试创建货件") from None
    current = jobs.get(engine, row["id"])
    if not current or any(current[key] != row[key] for key in ("version", "status", "updated_at", "error_message")):
        raise AutomationError("STATE_CHANGED", "查询期间任务状态已变化，请刷新详情")
    if response.get("operationId", step["operation_id"]) != step["operation_id"] or response.get("operationStatus") not in {"FAILED", "CANCELLED"}:
        raise AutomationError("PRODUCT_PROBLEMS_UNAVAILABLE", "Amazon 原操作当前未返回失败明细，不能据此认定问题已解决；请刷新任务后核实")
    problems = product_restriction_problems(response.get("operationProblems"))
    if not problems:
        raise AutomationError("PRODUCT_PROBLEMS_UNAVAILABLE", "Amazon 原操作未返回可识别的商品限制明细，请保留原错误码联系卖家支持")
    return _report(step, problems, "amazon")
