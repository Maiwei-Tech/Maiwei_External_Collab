"""Supplement unconfirmed direct-import rows without replacing their workbook or images."""
from copy import deepcopy
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import func

from supply_chain import direct_import, import_components, source
from supply_chain.models import Task
from supply_chain.requirements import validate_requirements
from supply_chain.registration_gateway import jingpu_moq_default
from supply_chain.registration_risk import CATEGORY_ERROR
from supply_chain.sku import sku_key

FIELDS = (
    "供应商名称", "供应商链接1", "供应商起订量", "产品成本（¥）", "采购物流费",
    "长(cm)", "宽(cm)", "高(cm)", "实重(kg)", "所属品类", "country", "sale_price",
    "shipping_mode", "采购注意事项", "selection_date", "头程货代", "头程单价（元/kg）", "佣金比例%",
)
MISSING_SKU = "产品SKU为空，请在在线补充中填写正式SKU后确认录入"
MISSING_SKU_ERRORS = {"Product SKU is required", "产品SKU为空，请在原表补齐后重新上传；不能跳过SKU校验", MISSING_SKU}


def validation_errors(row, user):
    if import_components.reference(row):
        return import_components.identity_errors(row)
    errors = [] if row["sku"] else [MISSING_SKU]
    try:
        validate_requirements(row["product_name"], row["requirements"], entry_mode="direct")
    except ValueError as exc:
        errors.append(str(exc))
    try:
        direct_import.snapshot(row["sku"], row["product_name"], row["requirements"],
                               row.get("image_asset_ids", []), user,
                               context=row["source_data"].get("_direct_import"))
    except ValueError as exc:
        errors.append(str(exc))
    return list(dict.fromkeys(errors))


def update(batch, row_number, body, user, db=None, *, sku_source=None, component_rows=None):
    rows = deepcopy(batch.rows)
    target = next((r for r in rows if r["row_number"] == row_number), None)
    if target is None:
        raise HTTPException(404, "导入行不存在")
    if (batch.status not in {"preview", "partial"} or target.get("_result")
            or target.get("workflow_version") != direct_import.WORKFLOW):
        raise HTTPException(409, "该行已处理或不支持在线补充，请进入现有任务修改资料")
    if body.version != target.get("_edit_version", 1):
        raise HTTPException(409, "资料已更新，请刷新批次后重新修改")
    if import_components.reference(target):
        raise HTTPException(409, "已有采购子品只读引用，请在组合父品中修改组成或数量")
    if set(body.requirements) - set(FIELDS):
        raise HTTPException(422, "只可补充录入业务资料，不能修改SKU、开发人、图片或组合关系")
    composition = getattr(body, "composition", None)
    composition_before = {k: target["requirements"].get(k) for k in ("产品类型", "组合明细")}
    if composition is not None:
        if composition.product_type == "single" and composition.components:
            raise HTTPException(422, "单品不能携带组合明细，请切换为组合父品或移除子品")
        if any(r.get("_result", {}).get("status") == "created" for r in rows):
            raise HTTPException(409, "本批已有已确认任务，不能改动组合关系；请核对原任务")
        from supply_chain.registration_gateway import groups, RegistrationError
        value = ";".join(f"{c.sku}*{c.quantity}" for c in composition.components)
        req = {**target["requirements"], "产品类型": "组合" if composition.product_type == "combo" else "普通",
               "组合明细": value if composition.product_type == "combo" else ""}
        try:
            children = groups({"sku": target["sku"], "requirements": req})
        except RegistrationError as exc:
            raise HTTPException(422, str(exc)) from None
        resolved = next((r for r in component_rows or [] if r["row_number"] == row_number), target)
        available = ({r["sku"] for r in rows if r.get("_result", {}).get("status") != "skipped"}
                     | resolved.get("_component_references", {}).keys() | resolved.get("_component_reference_errors", {}).keys())
        if any(sku_key(c["sku"]) not in {sku_key(s) for s in available} for c in children):
            raise HTTPException(422, "组合子SKU必须存在于本次导入的有效行，不能引用外部或已排除商品")
        for row in rows:
            current = req if row is target else row["requirements"]
            try:
                current_children = groups({"sku": row["sku"], "requirements": current})
            except RegistrationError:
                continue
            if any(sku_key(c["sku"]) == sku_key(target["sku"]) for c in current_children) and children:
                raise HTTPException(422, "采购子品不能再包含组合关系，请先核对所属父品")
        for child in children:
            other = next((r for r in rows if sku_key(r["sku"]) == sku_key(child["sku"])), None)
            if other is None:
                continue
            try:
                nested = groups({"sku": other["sku"], "requirements": other["requirements"]})
            except RegistrationError:
                raise HTTPException(422, "子品组合关系尚有错误，请先修正") from None
            if nested:
                raise HTTPException(422, "采购子品不能再包含组合关系")
    old_sku = target["sku"]
    if body.sku is not None and body.sku != old_sku:
        if old_sku:
            raise HTTPException(422, "已有SKU不能修改，只能补齐原表为空的SKU")
        if any(sku_key(r["sku"]) == sku_key(body.sku) for r in rows):
            raise HTTPException(409, "本批次已有相同SKU，请核对，未覆盖任何行")
        if db is None or sku_source is None:
            raise HTTPException(503, "SKU资料未核验，请刷新后重试")
        if db.query(Task.id).filter(func.upper(Task.sku) == sku_key(body.sku)).first():
            raise HTTPException(409, "SKU已有内网任务，请查看原任务，不能重复录入")
    clear_validation_errors(rows, user)
    before = {key: target["requirements"].get(key) for key in body.requirements}
    old_name = target["product_name"]
    if body.sku is not None and not old_sku:
        target["sku"] = body.sku
        target["requirements"]["产品sku"] = body.sku
        target["source_data"] = deepcopy(sku_source)
        target["duplicate"] = False
    target["product_name"] = body.product_name
    target["requirements"] = validate_requirements(body.product_name,
        {**target["requirements"], **body.requirements}, entry_mode="direct")
    if composition is not None:
        target["requirements"].update({k: req[k] for k in ("产品类型", "组合明细")})
    
    for key in body.requirements:
        target["errors"] = [e for e in target["errors"] if e != f"Formula in {key} is not evaluated"]
    if "selection_date" in body.requirements:
        
        date_error = target.pop("_selection_date_error", None)
        date_errors = {date_error, "Formula in 选品时间 is not evaluated",
                       "Formula in selection_date is not evaluated"}
        target["errors"] = [error for error in target["errors"] if error not in date_errors]
    if component_rows is not None:
        apply_references(rows, component_rows)
    revalidate(rows, user)
    target.setdefault("_edits", []).append({"actor_id": user.id, "at": datetime.now().isoformat(),
        "sku_before": old_sku, "sku_after": target["sku"],
        "product_name_before": old_name, "product_name_after": body.product_name,
        "before": before, "after": body.requirements,
        "composition_before": composition_before if composition is not None else None,
        "composition": composition.model_dump() if composition is not None else None})
    if db is not None:
        from supply_chain import import_recovery
        existing, reusable = import_recovery.duplicates(db, [r["sku"] for r in rows], user, direct=True)
        for row in rows:
            if not row.get("_result"):
                row["duplicate"] = row["sku"] in existing and not import_components.reference(row)
                import_recovery.annotate(row, reusable)
    batch.rows = rows
    return rows


def clear_validation_errors(rows, user):
    """Clear owned computed errors, including old single-product measurement errors."""
    for row in rows:
        if row.get("_result"):
            continue
        dynamic = set(row.get("_validation_errors", [])) | set(validation_errors(row, user)) | {CATEGORY_ERROR}
        for moq_optional in (False, True) if jingpu_moq_default(row["sku"]) else (False,):
            try:
                direct_import.candidate(row["requirements"], row["product_name"],
                    context=row["source_data"].get("_direct_import"), apply_defaults=False, moq_optional=moq_optional)
            except ValueError as exc:
                dynamic.add(str(exc))
        if not row["sku"]:
            dynamic |= MISSING_SKU_ERRORS
        row["errors"] = [e for e in row["errors"] if e not in dynamic and not e.startswith(
            ("直接录入需补全：", "直接录入资料格式或数值无效：", "组合成本无法计算："))]


def apply_references(rows, resolved):
    by_number = {r["row_number"]: r for r in resolved}
    for row in rows:
        if not row.get("_result"):
            for key in ("_component_references", "_component_reference_errors"):
                row[key] = deepcopy(by_number.get(row["row_number"], {}).get(key, {}))


def revalidate(rows, user):
    active = [r for r in rows if r.get("_result", {}).get("status") != "skipped"]
    contexts = direct_import.contexts(active)
    for row in rows:
        if row.get("_result"):
            continue
        row["source_data"]["_direct_import"] = contexts[row["row_number"]]
        row["direct_role"] = contexts[row["row_number"]]["role"]
        if import_components.reference(row):
            row.setdefault("_reference_original_errors", list(row["errors"]))
            row["errors"] = import_components.identity_errors(row)
            row["duplicate"] = False
        elif "_reference_original_errors" in row:
            row["errors"] = list(dict.fromkeys(row["errors"] + row.pop("_reference_original_errors")))
        row["_validation_errors"] = validation_errors(row, user)
        row["errors"] = list(dict.fromkeys(row["errors"] + row["_validation_errors"]))
        row["_edit_version"] = row.get("_edit_version", 1) + 1


def lookup_sku(sku):
    """Mirror/source reads precede the Portal row lock; registration still verifies the live API."""
    try:
        found = source.fetch_products([sku]).get(sku, {"match_state": "unmatched"})
    except source.SourceUnavailable:
        raise HTTPException(503, "商品资料暂不可核验，未保存SKU，请稍后重试") from None
    status = source.fetch_lingxing_status([sku]).get(sku, "unknown")
    if status == "unknown":
        raise HTTPException(503, "领星镜像暂不可核验，未保存SKU，请稍后重试")
    if status == "uploaded":
        raise HTTPException(409, "SKU已录入领星，请核对原商品，不能重复录入")
    return {**found, "lingxing_status": status}
