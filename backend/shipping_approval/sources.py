"""Reuse source validation and templates; never accept a browser-generated attachment."""
from collections import Counter
from io import BytesIO
import math
import re

from fastapi import HTTPException
from openpyxl import load_workbook
from pydantic import ValidationError
from portal.menu_access import require_any_menu
from new_product_shipping.schemas import PlanRequest
from new_product_shipping.restock_schemas import RestockPlanRequest
from new_product_shipping import router as merchandising, restock_router as restock
from new_product_shipping.workbook import build_workbook, text_cell
from stock_check import router as stock
from stock_check.core.stock_store import codes_compatible
from stock_check.core.stock_store_workbook import build_clean_workbook
from .schemas import StockInput

PERMISSIONS = {
    "merchandising": require_any_menu("amz", "amz_merchandising"),
    "restock": require_any_menu("amz_restock_workbench", "amz"),
    "stock_check": require_any_menu("tools"),
}
SCHEMAS = {"merchandising": PlanRequest, "restock": RestockPlanRequest, "stock_check": StockInput}
LANES = {"空派": "AIR", "海派": "SEA", "卡航": "TRUCK"}
COUNTRIES = {"UK": "英国", "GB": "英国", "DE": "德国", "AU": "澳洲", "US": "美国",
             "CA": "加拿大", "FR": "法国", "IT": "意大利", "ES": "西班牙", "JP": "日本",
             "MX": "墨西哥", "NL": "荷兰", "PL": "波兰", "SE": "瑞典", "BE": "比利时",
             "AE": "阿联酋", "SA": "沙特阿拉伯", "SG": "新加坡", "IN": "印度", "BR": "巴西"}


def parse(source, data):
    try:
        return SCHEMAS[source].model_validate(data)
    except ValidationError as error:
        raise HTTPException(422, "发货计划输入不完整或格式不正确：" + str(error.errors()[0]["msg"])) from None


def authorize(source, data, user, db, plans=()):
    PERMISSIONS[source](user, db)
    request = parse(source, data)
    if source == "stock_check":
        ids = request.store_ids or [request.export_store_id]
        stock._store_scope(ids, user, db)
    elif plans:
        with restock._get_engine().connect() as conn:
            options = restock.scoped_options(conn, user, db)
        allowed = {s["name"] for s in options["shops"]
                   if not request.operator or s["operator"] == request.operator}
        if any(p.payload["store"] not in allowed for p in plans):
            raise HTTPException(403, "当前账号已无权办理本批发货店铺")
    return request


def country(store):
    value = COUNTRIES.get(store.rsplit("-", 1)[-1].upper())
    if not value:
        raise HTTPException(422, "无法确定店铺国家，请先核对店铺名称与国家编码")
    return value


def check_lines(lines):
    if not lines or any(not l["sku"] or not l["msku"] or not l["fnsku"] or
                        not isinstance(l["quantity"], int) or l["quantity"] <= 0 for l in lines):
        raise HTTPException(422, "审批附件须有完整 SKU、MSKU、FNSKU 和正整数发货数量，请核对商品映射")


def generate(source, data, options, user, db, *, rechecking=False):
    request = authorize(source, data, user, db)
    if source == "stock_check":
        return [stock_plan(request, options, user, db)]
    if options.stock_links:
        raise HTTPException(422, "本次链接补全仅用于批量库存查询来源")
    if source == "merchandising" and request.preview_only:
        raise HTTPException(422, "库存待核草稿仅支持下载；请核实库存后重新生成审批计划")
    attribute = product_attribute(options, request.product_attribute)
    request = request.model_copy(update={"plan_date": options.ship_date, "product_attribute": attribute})
    module = merchandising if source == "merchandising" else restock
    tickets = (module.prepare_tickets(request, user, db, split_recheck=True) if source == "restock" and rechecking
               else module.prepare_tickets(request, user, db))
    if not tickets or len(tickets) > 100:
        raise HTTPException(422, "审批批次须包含 1–100 张发货计划")
    result = []
    for ticket in tickets:
        lane = LANES.get(ticket["channel"])
        if not lane or ticket.get("dispatch_ready") is False:
            raise HTTPException(422, "请核对空派/海派/卡航及每票起送条件后再提交")
        lines = [{"sku": i["sku"], "msku": i["msku"], "fnsku": i["fnsku"],
                  "quantity": i["quantity"], "name": i.get("product_name", "")}
                 for i in ticket["items"]]
        check_lines(lines)
        output = (restock.render_workbook([ticket], request) if source == "restock"
                  else build_workbook([ticket], request, merchandising.timestamp()))
        validation_input = request.model_dump(mode="json")
        choices = {choice.key: choice.model_dump(mode="json") for choice in request.selections}
        validation_input["selections"] = [{**choices[i["key"]], "sku": i["sku"], "quantity": i["quantity"],
                                            "channel": ticket["channel"], "product_group": i["product_group"]}
                                           for i in ticket["items"]]
        from new_product_shipping.stock_transfer import notes as transfer_notes
        from new_product_shipping.manual_stock import notes as manual_stock_notes
        result.append({"store": ticket["shop"], "country": country(ticket["shop"]), "lane": lane,
                       "transfer_note": '\n'.join(filter(None, [transfer_notes(ticket["items"]), manual_stock_notes(ticket["items"])])),
                       "warehouse": ticket["warehouse"], "lines": lines, "file_data": output,
                       "validation_input": validation_input, "product_attribute": attribute})
    return result


def stock_plan(request, options, user, db):
    target = request.export_store_id or request.store_ids[0]
    store = stock._store_scope([target], user, db)[1][0]
    selected = [i for i in request.items if i.planned > 0]
    if not selected or len({i.sku for i in selected}) != len(selected):
        raise HTTPException(422, "请选择有正整数数量的商品，同一 SKU 不能重复")
    
    shipper = request.shipper.strip() or user.full_name or user.username
    payload = {"stores": [store], "shipper": shipper, "warehouse": request.warehouse,
               "lines": [{"sku": i.sku} for i in selected]}
    if request.warehouse_ids:
        payload["warehouse_ids"] = request.warehouse_ids
    fresh = stock._engine(stock.engine.query, payload, requested_by=stock._who(user))
    overrides = {i.sku: i for i in options.stock_links}
    if len(overrides) != len(options.stock_links) or set(overrides) - {i.sku for i in selected}:
        raise HTTPException(422, "补全链接必须属于本票所选SKU，且不能重复")
    verified = {}
    if overrides:
        checked = stock._engine(stock.engine.query_links, {"store": store, "skus": list(overrides)}, requested_by=stock._who(user))
        verified = {i["sku"]: i for i in checked["items"]}
    indexed = {i["sku"]: i for i in fresh.get("items", [])}
    rows = []
    demand, capacities = Counter(), {}
    issues, usages = {}, {}
    error_status = 409

    def issue(sku, message, status=422):
        nonlocal error_status
        if status == 422:
            error_status = 422
        messages = issues.setdefault(sku, [])
        if message not in messages:
            messages.append(message)

    def valid_quantity(value):
        return isinstance(value, (int, float)) and math.isfinite(value) and value >= 0

    for choice in selected:
        item = indexed.get(choice.sku, {})
        available = item.get("available_signed")
        available_known = bool(item.get("known")) and valid_quantity(available)
        if not available_known:
            issue(choice.sku, "目标店铺可用及已签收库存未知，请刷新核对")
        elif choice.planned > available:
            issue(choice.sku, f"目标店铺可用及已签收库存不足（计划 {choice.planned}，可发 {available}）")
        
        pairs = {(m.get("msku") or "", m.get("fnsku") or "")
                 for m in item.get("mappings", []) if m.get("store") == store}
        if not pairs and not item.get("mapping_ambiguous") and item.get("stores") == [store]:
            pairs = {(item.get("msku") or "", item.get("fnsku") or "")}
        msku = fnsku = ""
        fnsku_source = "listing"
        if choice.sku in overrides:
            supplied = overrides[choice.sku]
            actual = verified.get(choice.sku, {})
            msku, fnsku = actual.get("msku", ""), actual.get("fnsku", "")
            if not msku or not actual.get("asin"):
                issue(choice.sku, actual.get("status") or "未匹配唯一领星链接")
            elif (supplied.msku, supplied.asin) != (msku, actual["asin"]):
                issue(choice.sku, "领星链接已变化，请重新匹配", 409)
            elif fnsku and supplied.fnsku != fnsku:
                issue(choice.sku, "领星已有不同 FNSKU，请重新匹配，不能覆盖", 409)
            elif not fnsku:
                if not actual.get("manual_fnsku_allowed") or not re.fullmatch(r"[A-Za-z0-9]{1,80}", supplied.fnsku):
                    issue(choice.sku, "请补填本次计划 FNSKU（1–80位英文字母或数字）")
                else:
                    fnsku, fnsku_source = supplied.fnsku, "manual"
        elif len(pairs) > 1 or (not pairs and item.get("mapping_ambiguous")):
            issue(choice.sku, "目标店铺存在多个 MSKU/FNSKU 映射，请核对唯一映射")
        else:
            msku, fnsku = next(iter(pairs), ("", ""))
            missing = [name for name, value in (("MSKU", msku), ("FNSKU", fnsku)) if not value.strip()]
            if missing:
                issue(choice.sku, item.get("listing_issue") or "目标店铺缺少 " + "、".join(missing))
            elif not codes_compatible((choice.msku, choice.fnsku), (msku, fnsku)):
                issue(choice.sku, "商品编码已变化，请刷新查询后重新生成", 409)
        parts = item.get("parts") or []
        usage = Counter()
        if parts:
            part_counts = []
            parts_valid = True
            for part in parts:
                breakdown = part.get("breakdown")
                if not part.get("known") or (part.get("transit") and breakdown is None):
                    issue(choice.sku, f"子件 {part['sku']} 库存或签收证据未齐全")
                    parts_valid = False
                part_available, signed = part.get("available"), (breakdown or {}).get("signed", 0)
                quantities_valid = valid_quantity(part_available) and valid_quantity(signed)
                if not quantities_valid:
                    issue(choice.sku, f"子件 {part['sku']} 的库存依据不完整，请刷新核对")
                    parts_valid = False
                per_set = part.get("per_set")
                if not isinstance(per_set, int) or per_set <= 0:
                    issue(choice.sku, f"子件 {part['sku']} 的组合配方数量无效")
                    parts_valid = False
                elif quantities_valid:
                    total = part_available + signed
                    capacities[part["sku"]] = min(capacities.get(part["sku"], total), total)
                    part_counts.append(total // per_set)
            if parts_valid and available_known:
                assembled = max(0, available - min(part_counts))
                capacities[choice.sku] = min(capacities.get(choice.sku, assembled), assembled)
                usage[choice.sku] += min(assembled, choice.planned)
                for part in parts:
                    usage[part["sku"]] += max(0, choice.planned - assembled) * part["per_set"]
        elif available_known:
            capacities[choice.sku] = min(capacities.get(choice.sku, available), available)
            usage[choice.sku] += choice.planned
        usages[choice.sku] = usage
        demand.update(usage)
        if choice.sku not in issues:
            rows.append({"sku": choice.sku, "name": choice.name.strip() or item.get("name", ""),
                         "planned": choice.planned, "msku": msku, "fnsku": fnsku,
                         "product_type": "组合" if item.get("combo") else "普通", "fnsku_source": fnsku_source})
    for sku, count in demand.items():
        if count > capacities[sku]:
            owners = [owner for owner, usage in usages.items() if usage[sku] > 0]
            
            if owners == [sku] and not indexed[sku].get("parts") and count > indexed[sku]["available_signed"]:
                continue
            for owner in owners:
                issue(owner, f"本票共用子件 {sku} 超出可发数量（合计需要 {count}，可发 {capacities[sku]}）")
    if issues:
        lines = [f"{choice.sku}：{'；'.join(issues[choice.sku])}" for choice in selected if choice.sku in issues]
        raise HTTPException(error_status,
                            f"目标店铺 {store}：已检查本票 {len(selected)} 个 SKU，{len(issues)} 个存在问题：\n" + "\n".join(lines))
    output = build_clean_workbook(store, shipper, rows)
    workbook = load_workbook(BytesIO(output))
    sheet = workbook.worksheets[0]
    attribute = product_attribute(options)
    for cell, value in {"E3": attribute,
                        "G3": options.ship_date.isoformat(),
                        "N3": {v: k for k, v in LANES.items()}[options.lane]}.items():
        text_cell(sheet[cell], value)
    for index, row in enumerate(rows, 6):
        text_cell(sheet.cell(index, 8), row["product_type"])
        if row["fnsku_source"] == "manual":
            from openpyxl.comments import Comment
            sheet.cell(index, 7).comment = Comment("本次计划人工补填FNSKU；未回写领星。", "门户发货计划")
    buffer = BytesIO()
    workbook.save(buffer)
    lines = [{"sku": i["sku"], "msku": i["msku"], "fnsku": i["fnsku"],
              "quantity": i["planned"], "name": i["name"], "fnsku_source": i["fnsku_source"]} for i in rows]
    check_lines(lines)
    
    validation_input = request.model_dump(mode="json")
    codes = {row["sku"]: (row["msku"], row["fnsku"]) for row in rows}
    for item in validation_input["items"]:
        if item["sku"] in codes and item["planned"] > 0:
            item["msku"], item["fnsku"] = codes[item["sku"]]
    return {"store": store, "country": country(store), "lane": options.lane,
            "warehouse": str(fresh.get("warehouse") or "本店及公共库存"),
            "lines": lines, "file_data": buffer.getvalue(), "validation_input": validation_input,
            "product_attribute": attribute}


def product_attribute(options, original=""):
    value = options.product_attribute or original or ("带电" if options.battery == "是" else "不带电")
    if ("不带电" in value and options.battery == "是" or
            "带电" in value.replace("不带电", "") and options.battery == "否"):
        raise HTTPException(422, "产品属性与是否带电不一致，请核对后重新预览")
    return value


def revalidate(source, payload, user, db):
    """Recheck only this ticket, so successful earlier tickets cannot be resubmitted."""
    from .schemas import ApprovalOptions
    options = ApprovalOptions.model_validate({k: payload[k] for k in ApprovalOptions.model_fields if k in payload})
    current = generate(source, payload["validation_input"], options, user, db, rechecking=True)

    def signature(item):
        return (item["store"], item["lane"], item["warehouse"],
                sorted((l["sku"], l["msku"], l["fnsku"], l["quantity"], l["name"]) for l in item["lines"]))
    if len(current) != 1 or signature(current[0]) != signature(payload):
        raise HTTPException(409, "库存、商品映射或分票结果已变化，请重新生成审批预览")
