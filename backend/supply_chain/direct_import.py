"""Operations-owned registration from the original product workbook (no sourcing credit)."""
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from pydantic import ValidationError

from supply_chain.models import Asset, Candidate, RegistrationJob, Task
from supply_chain.registration_gateway import RegistrationError, groups, validate_snapshot
from supply_chain.schemas import CandidateData
from supply_chain.sku import sku_key

WORKFLOW = 3
DEFAULTS = (("purchase_freight", "采购物流费", 0), ("moq", "供应商起订量", 1))


def _blank(value):
    return value is None or isinstance(value, str) and not value.strip()


def contexts(rows):
    """Derive roles only from unambiguous relationships in this import scope."""
    by_sku = {}
    for row in rows:
        if row.get('_result', {}).get('status') != 'skipped':
            by_sku.setdefault(sku_key(row["sku"]), []).append(row)
    result = {row["row_number"]: {"role": "single", "parent_skus": [],
              **({'jingpu_api_direct':True} if row.get('jingpu_api_direct') == 1 else {})} for row in rows}
    combinations = {}
    for row in rows:
        if row.get('_result', {}).get('status') == 'skipped' or len(by_sku[sku_key(row["sku"])]) != 1:
            continue
        try:
            children = groups({"sku": row["sku"], "requirements": row["requirements"]})
        except RegistrationError:
            continue  
        if children:
            references = {sku_key(k): v for k, v in row.get("_component_references", {}).items()}
            errors = {sku_key(k): v for k, v in row.get("_component_reference_errors", {}).items()}
            for child in children:
                matches = by_sku.get(sku_key(child["sku"]), [])
                reference = references.get(sku_key(child["sku"]))
                
                
                if reference:
                    child["sku"] = reference["sku"]
                elif len(matches) == 1:
                    child["sku"] = matches[0]["sku"]
            row["requirements"]["组合明细"] = ";".join(f"{c['sku']}*{c['quantity']}" for c in children)
            row["_component_references"] = {c["sku"]: references[sku_key(c["sku"])] for c in children if sku_key(c["sku"]) in references}
            row["_component_reference_errors"] = {c["sku"]: errors[sku_key(c["sku"])] for c in children if sku_key(c["sku"]) in errors}
            combinations[sku_key(row["sku"])] = children
            costs = []
            for child in children:
                matches = by_sku.get(sku_key(child["sku"]), [])
                requirements = matches[0]["requirements"] if len(matches) == 1 else {}
                existing = row.get("_component_references", {}).get(child["sku"])
                costs.append({**child, "product_price": existing.get("product_price") if existing else requirements.get("产品成本（¥）"),
                              "purchase_freight": existing.get("purchase_freight") if existing else requirements.get("采购物流费")})
            result[row["row_number"]].update(role="combo", group_list=children, component_costs=costs,
                references=deepcopy(row.get("_component_references", {})),
                reference_errors=deepcopy(row.get("_component_reference_errors", {})))
    for parent, children in combinations.items():
        for child in children:
            matches = by_sku.get(sku_key(child["sku"]), [])
            if len(matches) != 1:
                continue
            row = matches[0]
            if sku_key(child["sku"]) in combinations:
                for affected in (row, by_sku[parent][0]):
                    issue = "直接录入的采购子品不能再包含组合子品，请核对组合关系"
                    if issue not in affected["errors"]:
                        affected["errors"].append(issue)
                continue
            context = result[row["row_number"]]
            context["role"] = "component"
            context["parent_skus"].append(by_sku[parent][0]["sku"])
            reference = by_sku[parent][0].get("_component_references", {}).get(child["sku"])
            if reference:
                context["reference"] = deepcopy(reference)
            reference_error = by_sku[parent][0].get("_component_reference_errors", {}).get(child["sku"])
            if reference_error:
                context["reference_error"] = reference_error
    for row in rows:
        context = result[row["row_number"]]
        row["direct_role"] = context["role"]
        row["warnings"] = [w for w in row.get("warnings", []) if not w.startswith(("采购子品（所属组合：", "组合父品："))]
        if context["role"] == "combo" and str(row["requirements"].get("产品成本（¥）") or "").startswith("="):
            try:
                _component_price(context)
                row["errors"] = [e for e in row["errors"] if e != "Formula in 产品成本（¥） is not evaluated"]
            except ValueError:
                pass
        if context["role"] == "component":
            row["warnings"].append("采购子品（所属组合：%s）：尺寸和净重可留空；采购物流费未填默认0，起订量未填默认1；供应商、链接、产品成本仍需填写"
                                   % "、".join(context["parent_skus"]))
        elif context["role"] == "combo":
            row["warnings"].append("组合父品：无需填写供应商、链接及起订量；填写整套尺寸、净重和采购物流费")
    return result


def task_context(db, task):
    """Refresh cost evidence only when the original operator confirms or corrects."""
    context = deepcopy((task.source_data or {}).get("_direct_import"))
    if not context or context["role"] != "combo":
        return context
    costs = context.get("component_costs", [])
    confirmed = dict(db.query(Task.sku, Candidate.data).join(Candidate,
        (Candidate.id == Task.selected_candidate_id) & (Candidate.task_id == Task.id)).filter(
            Task.sku.in_([item["sku"] for item in costs]), Task.requester_id == task.requester_id,
            Task.workflow_version == WORKFLOW, Task.status == "approved").all())
    for item in costs:
        if item["sku"] in confirmed and item["sku"] not in context.get("references", {}):
            evidence = confirmed[item["sku"]]
            item.update(product_price=evidence.get("product_price"), purchase_freight=evidence.get("purchase_freight"))
    return context


def _component_price(context):
    total = Decimal(0)
    for component in context.get("component_costs", []):
        try:
            value = Decimal(str(component["product_price"]))
            if not value.is_finite() or not 0 < value <= 10000000:
                raise ValueError()
            total += value * component["quantity"]
        except (ValueError, InvalidOperation, TypeError):
            raise ValueError(f"组合成本无法计算：子品 {component['sku']} 缺少可核实的产品单价，请核对报价或填写明确的组合产品成本") from None
    if not total:
        raise ValueError("组合成本无法计算，请同时上传含产品单价的子品，或填写明确的组合产品成本")
    return total


def candidate(requirements, product_name, *, context=None, apply_defaults=True, moq_optional=False):
    context = context or {"role": "single"}
    role = context["role"]
    fields = {
        "supplier_name": "供应商名称", "url": "供应商链接1", "product_price": "产品成本（¥）",
        "purchase_freight": "采购物流费", "moq": "供应商起订量",
        "product_length_cm": "长(cm)", "product_width_cm": "宽(cm)", "product_height_cm": "高(cm)",
        "net_weight_g": "实重(kg)",
    }
    optional = ({"supplier_name", "url", "moq", "product_price"} if role == "combo" else
                {"purchase_freight", "product_length_cm", "product_width_cm", "product_height_cm", "net_weight_g"}
                if role == "component" else set())
    if moq_optional:
        optional.add("moq")
    flexible = context.get('jingpu_api_direct') is True
    if flexible:
        optional = set(fields)
    data = {key: requirements.get(label) if requirements.get(label) != "" else None for key, label in fields.items()}
    if flexible:
        data.update(supplier_name=data['supplier_name'] or '', url=data['url'] or '')
    if apply_defaults:
        for key, _, value in DEFAULTS:
            if _blank(data[key]):
                data[key] = value
    missing = [label for key, label in fields.items() if key not in optional and data[key] is None]
    if missing:
        raise ValueError("直接录入需补全：" + "、".join(missing))
    if role == "combo":
        data.update(supplier_name="", url="", moq=None)
        raw_cost = data["product_price"]
        if raw_cost is None or isinstance(raw_cost, str) and raw_cost.startswith("="):
            try:
                data["product_price"] = _component_price(context)
            except ValueError:
                if not flexible or raw_cost is not None:
                    raise
    try:
        if data["net_weight_g"] is not None:
            data["net_weight_g"] = Decimal(str(data["net_weight_g"])) * 1000
        data["price"] = Decimal(str(data["product_price"])) if data['product_price'] is not None else None
        if data["purchase_freight"] is not None and data['price'] is not None:
            data["price"] += Decimal(str(data["purchase_freight"]))
        data.update(currency="CNY", sku_spec=product_name,
                    platform=urlsplit(str(data["url"])).hostname or "",
                    measure_source="按表头单位读取产品尺寸(cm)及净重(kg)" if flexible else "运营确认：原表为产品尺寸(cm)及产品净重(kg)")
        return CandidateData.model_validate(data).model_dump(exclude={"id"})
    except ValidationError as exc:
        labels = list(dict.fromkeys(fields.get(str(e["loc"][0]), str(e["loc"][0])) for e in exc.errors()))
        raise ValueError("直接录入资料格式或数值无效：" + "、".join(labels)) from None
    except (ValueError, InvalidOperation, TypeError):
        raise ValueError("直接录入的价格、尺寸、净重或供应商链接格式无效") from None


def snapshot(sku, product_name, requirements, image_ids, user, *, context=None):
    from supply_chain.registration_risk import category
    from supply_chain.service import name
    from supply_chain.requirements import validate_requirements
    requirements = validate_requirements(product_name, requirements, entry_mode="direct")
    context = context or {"role": "single", "parent_skus": []}
    if context.get("reference"):
        raise ValueError("已有采购子品仅作引用，不能重复创建")
    if context.get("reference_error") or context.get("reference_errors"):
        raise ValueError(context.get("reference_error") or "；".join(context["reference_errors"].values()))
    try:
        group = groups({"sku": sku, "requirements": requirements})
    except RegistrationError as exc:
        raise ValueError(str(exc)) from None
    if bool(group) != (context["role"] == "combo") or (group and group != context.get("group_list")):
        raise ValueError("组合关系与上传时不一致，请将父品及子品一起重新上传")
    if context["role"] == "component" and not context.get("parent_skus"):
        raise ValueError("采购子品缺少已确认的组合关系，请重新上传")
    result = {
        "entry_mode": "direct", "sku": sku, "product_name": product_name,
        "requirements": requirements, "candidate": candidate(requirements, product_name, context=context),
        "image_asset_ids": image_ids, "requester_id": user.id, "developer": name(user),
        "confirmed_by": user.id, "confirmed_at": datetime.now().isoformat(),
        "risk_checks": {"category": "pending", "compliance": "pending", "similar_margin": "pending"},
    }
    if context.get('jingpu_api_direct') is True:
        result['jingpu_api_direct'] = 1
    for key, label, value in DEFAULTS:
        if _blank(requirements.get(label)) and (key != "moq" or not group):
            marker = "supplier_moq_default" if key == "moq" else "purchase_freight_default"
            result[marker] = {"value": value, "source": "direct_import_default",
                              "label": f"{label}未提供，默认{value}"}
    if context["role"] != "single":
        result["direct_product_role"] = context["role"]
        if context["role"] == "component":
            result["direct_parent_skus"] = list(context["parent_skus"])
        else:
            result["direct_component_costs"] = deepcopy(context.get("component_costs", []))
            if context.get("references"):
                result["direct_component_references"] = deepcopy(context["references"])
            raw_cost = requirements.get("产品成本（¥）")
            if result['candidate'].get('product_price') is not None and (raw_cost in (None, "") or isinstance(raw_cost, str) and raw_cost.startswith("=")):
                result["direct_cost_source"] = "components"
    
    try:
        validate_snapshot(result)
        if not result.get('jingpu_api_direct'):
            category(result)
    except RegistrationError as exc:
        raise ValueError(str(exc)) from None
    return result


def enqueue(db, task, user):
    from supply_chain import service as svc
    
    db.flush()
    images = [aid for aid, in db.query(Asset.id).filter_by(task_id=task.id, batch_id=task.batch_id, kind="product").order_by(Asset.id)]
    data = snapshot(task.sku, task.product_name, task.requirements, images, user,
                    context=task_context(db, task))
    from supply_chain.registration_duplicates import POLICY_KEY, POLICY_VERSION
    data[POLICY_KEY] = POLICY_VERSION
    record = Candidate(task_id=task.id, author_id=user.id, data=deepcopy(data["candidate"]))
    db.add(record)
    db.flush()
    task.selected_candidate_id = record.id
    task.status, task.outcome, task.completed_at = "approved", "found", datetime.now()
    svc.touch(task)
    start_at = datetime.now() + timedelta(seconds=0 if data.get('jingpu_api_direct') else svc.REGISTRATION_DELAY_SECONDS)
    db.add(RegistrationJob(task_id=task.id, approval_version=task.version, snapshot=deepcopy(data),
                           status="queued", next_attempt_at=start_at,
                           message="运营已确认直接录入，将于 %s 开始校验；尚未录入领星" % start_at.strftime("%m-%d %H:%M")))
    svc.audit(db, task, user, "direct_registration", "运营资料齐全直接录入；不派寻源、不计采购绩效、不填写采购员",
              candidate_id=record.id, start_at=start_at.isoformat(),
              supplier_moq_default=data.get("supplier_moq_default"),
              purchase_freight_default=data.get("purchase_freight_default"))


def can_recover(task, user, db):
    from supply_chain import access as acl
    return (task.workflow_version == WORKFLOW and user.is_active and task.requester_id == user.id
            and acl.importer(user, db))
