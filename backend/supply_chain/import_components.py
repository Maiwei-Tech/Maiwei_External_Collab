"""Resolve existing purchasing components without creating or modifying them."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
import re

from supply_chain.registration_gateway import Gateway, RegistrationError, groups, number
from supply_chain.sku import sku_key


def lookup(sku):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", sku):
        raise ValueError("请输入完整、有效的采购子SKU")
    product = Gateway().product(sku)
    if product is None:
        raise ValueError(f"领星未查到子品 {sku}；新子品请作为本批新商品上传")
    return evidence(product["sku"], product)


def evidence(sku, product):
    """Keep identity and price evidence, never a writable copy of an old product."""
    if not product.get("id") or product.get("sku") != sku:
        raise ValueError(f"子品 {sku} 的领星身份不完整，请重新核验")
    if str(product.get("is_delete", 0)) not in {"0", "None", ""}:
        raise ValueError(f"子品 {sku} 已删除，不能引用")
    if str(product.get("is_combo")) != "0" or product.get("group_list") or product.get("combo_product_list"):
        raise ValueError(f"子品 {sku} 是组合品或类型未核实，请展开并核对实际采购子品")
    result = {"sku": sku, "product_id": str(product["id"]),
              "product_name": str(product.get("product_name") or sku),
              "verified_at": datetime.now().isoformat(), "product_price": None,
              "purchase_freight": None, "purchase_cost": None,
              "cost_issue": "主供应商人民币未税单价不唯一或成本不完整；请核对报价，或明确填写整套产品成本"}
    try:
        total = Decimal(number(product.get("cg_price")))
        prices = set()
        for supplier in product.get("supplier_quote") or []:
            if str(supplier.get("is_primary")) != "1":
                continue
            for quote in supplier.get("quotes") or []:
                if quote.get("currency") == "CNY" and str(quote.get("is_tax")) == "0":
                    steps = quote.get("step_prices")
                    if not isinstance(steps, list) or not steps:
                        raise ValueError()
                    prices.update(Decimal(number(step.get("price_with_tax"))) for step in steps)
        if len(prices) != 1:
            return result
        unit = prices.pop()
        if not 0 < unit <= total <= 10000000:
            return result
        result.update(product_price=str(unit), purchase_freight=str(total - unit),
                      purchase_cost=str(total), cost_issue="")
    except (RegistrationError, InvalidOperation, ValueError, TypeError, AttributeError):
        pass
    return result


def resolve(rows, statuses, selected=None, *, declared=None):
    """Caller releases Portal reads before native, read-only Lingxing requests."""
    rows = deepcopy(rows)
    available = {sku_key(r["sku"]): r for r in rows if r.get("_result", {}).get("status") != "skipped"}
    cache = {}
    for row in rows:
        if row.get("_result") or selected and row["row_number"] not in selected:
            continue
        previous = row.get("_component_references", {})
        row["_component_references"], row["_component_reference_errors"] = {}, {}
        try:
            children = groups(row)
        except RegistrationError:
            continue
        for child in children:
            sku = child["sku"]
            other = available.get(sku_key(sku))
            if other and other.get("_result", {}).get("status") == "created":
                continue
            previous_keys = {sku_key(s) for s in previous}
            declared_keys = {sku_key(s) for s in (declared or {}).get(row["row_number"], set())}
            if other and statuses.get(other["sku"], statuses.get(sku)) != "uploaded" and sku_key(sku) not in previous_keys | declared_keys:
                continue
            if sku not in cache:
                try:
                    cache[sku] = lookup(sku)
                except (RegistrationError, ValueError) as exc:
                    cache[sku] = {"error": str(exc)}
            if "error" in cache[sku]:
                row["_component_reference_errors"][sku] = cache[sku]["error"]
            else:
                row["_component_references"][sku] = deepcopy(cache[sku])
    return rows


def reference(row):
    return row.get("source_data", {}).get("_direct_import", {}).get("reference")


def reference_skus(rows):
    return {value["sku"] for row in rows for value in row.get("_component_references", {}).values()} | {
        reference(row)["sku"] for row in rows if reference(row)}


def reference_issues(rows, statuses, selected=None):
    """No automatic repricing or fallback to creation when a reference changes."""
    refreshed = resolve(rows, statuses, selected)
    issues = {}
    for before, after in zip(rows, refreshed):
        if before.get("_result") or selected and before["row_number"] not in selected:
            continue
        if after.get("_component_reference_errors"):
            issues[before["row_number"]] = "；".join(after["_component_reference_errors"].values())
            continue
        def comparable(row):
            return {sku: {k: v for k, v in value.items() if k != "verified_at"}
                    for sku, value in row.get("_component_references", {}).items()}
        if comparable(before) != comparable(after):
            issues[before["row_number"]] = "已有子品的身份或成本已变化，请核对子品关系并重新预检"
    return issues


def assert_current(rows, statuses, selected=None):
    issues = reference_issues(rows, statuses, selected)
    if issues:
        raise ValueError("；".join(dict.fromkeys(issues.values())))


def identity_errors(row):
    
    
    return [e for e in row.get("errors", []) if e in {"Duplicate SKU in workbook", "Product SKU exceeds 100 characters"}]
