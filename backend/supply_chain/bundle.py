"""One approved sourcing plan, separate purchasing components and one SKU credit."""
from copy import deepcopy
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func

from supply_chain.models import Asset, Candidate, RegistrationJob, Task
from supply_chain.sku import sku_key


def child_sku(task, index):
    sku = f"{task.sku}-{index + 1}"
    from supply_chain.archive import image_names
    from supply_chain.registration_gateway import RegistrationError
    try:
        image_names(sku, 1)
    except RegistrationError:
        raise HTTPException(422, "父SKU无法生成有效采购子SKU，请核对编码") from None
    if len(sku) > 100:
        raise HTTPException(422, "采购子SKU不能超过100字符")
    return sku


def normalize(task, data, *, complete=False):
    parts = data.get("components") or []
    if not parts:
        return data
    if task.workflow_version != 2 or (task.source_data or {}).get("_bundle_parent_id"):
        raise HTTPException(422, "仅普通寻源需求可拆分采购子品，不支持嵌套组合")
    if (task.requirements or {}).get("组合明细") and not (task.source_data or {}).get("_bundle_children"):
        raise HTTPException(422, "原需求已有组合关系，请沿用原父子品任务，不重复拆分")
    if data.get("currency") != "CNY":
        raise HTTPException(422, "多供应商组合报价须为人民币CNY")
    if complete and len(parts) < 2:
        raise HTTPException(422, "请至少填写两个采购子品")
    cost = Decimal(0)
    known = True
    for index, part in enumerate(parts):
        child_sku(task, index)
        if complete:
            fields = {"product_name": "子品名称", "supplier_name": "供应商", "platform": "平台",
                      "url": "采购链接", "sku_spec": "采购规格", "product_price": "单价", "moq": "起订量"}
            missing = [label for key, label in fields.items() if part.get(key) in (None, "")]
            if missing:
                raise HTTPException(422, f"子品{index + 1}请补全：" + "、".join(missing))
        if part.get("product_price") is None:
            known = False
        else:
            unit_price = Decimal(str(part["product_price"]))
            if unit_price != unit_price.quantize(Decimal("0.0001")):
                raise HTTPException(422, f"子品{index + 1}的单价最多保留4位小数")
            cost += unit_price * part["quantity"]
    cost = cost.quantize(Decimal("0.0001"))
    if cost > 10000000:
        raise HTTPException(422, "组合采购成本不能超过10000000")
    result = {**data, "supplier_name": "", "platform": "", "url": "", "moq": None,
              "product_price": float(cost) if known else None}
    if not result.get("sku_spec"):
        result["sku_spec"] = "；".join(f"{p['product_name']}×{p['quantity']}" for p in parts)[:1000]
    return result


def related_tasks(db, task, *, lock=False):
    query = db.query(Task).filter(Task.source_data["_bundle_parent_id"].as_integer() == task.id).order_by(Task.id)
    return (query.with_for_update() if lock else query).all()


def jobs_for_revoke(db, task):
    if (task.source_data or {}).get("_bundle_parent_id"):
        raise HTTPException(409, "采购子品随整套审核，请在父品撤销；已发送资料须先核验")
    tasks = [task, *(related_tasks(db, task, lock=True) if (task.source_data or {}).get("_bundle_children") else [])]
    return tasks, db.query(RegistrationJob).filter(RegistrationJob.task_id.in_([t.id for t in tasks])).with_for_update().all()


def prepare_children(db, task, snapshot, start_at, actor):
    """Called inside the approval transaction; no external requests or extra credits."""
    from supply_chain import service as svc
    from supply_chain.schemas import CandidateData
    parts = snapshot["candidate"].get("components") or []
    if not parts:
        if (task.source_data or {}).get("_bundle_children"):
            snapshot["requirements"] = {**snapshot["requirements"], "产品类型": "普通"}
            snapshot["requirements"].pop("组合明细", None)
            task.requirements = deepcopy(snapshot["requirements"])
        return
    images = db.query(Asset).filter(Asset.task_id == task.id, Asset.kind == "product").order_by(Asset.id).all()
    if not images:
        raise HTTPException(422, "请先补充整套商品图片，子品将沿用整套参考图")
    children, costs, group = [], [], []
    for index, part in enumerate(parts):
        sku = child_sku(task, index)
        child = db.query(Task).filter(func.upper(Task.sku) == sku_key(sku)).with_for_update().first()
        if child and (child.sku != sku or (child.source_data or {}).get("_bundle_parent_id") != task.id or child.status != "cancelled"):
            raise HTTPException(409, f"子SKU {sku} 已存在，未覆盖；请先核对已有产品")
        
        if child:
            from supply_chain.registration import reversible
            if any(not reversible(j) for j in db.query(RegistrationJob).filter_by(task_id=child.id)):
                raise HTTPException(409, f"子SKU {sku} 已有外部执行记录，不能改写")
        else:
            child = Task(sku=sku, product_name=part["product_name"], requirements={}, batch_id=task.batch_id, row_number=task.row_number,
                         requester_id=task.requester_id, coordinator_id=task.coordinator_id,
                         version=1, workflow_version=2, source_data={"_bundle_parent_id": task.id})
            db.add(child)
            db.flush()
        req = {**snapshot["requirements"], "产品类型": "普通"}
        req.pop("组合明细", None)
        data = CandidateData.model_validate({
            **{key: part.get(key) for key in ("supplier_name", "platform", "url", "sku_spec", "moq", "lead_days")},
            "product_price": part["product_price"], "purchase_freight": 0,
            "price": part["product_price"], "currency": "CNY",
        }).model_dump(exclude={"id"})
        child.product_name, child.requirements = part["product_name"], deepcopy(req)
        child.assignee_id, child.status, child.outcome = task.assignee_id, "approved", "found"
        child.completed_at, child.writeback_status = task.completed_at, "not_ready"
        svc.touch(child)
        candidate = Candidate(task_id=child.id, author_id=task.assignee_id, data=data)
        db.add(candidate)
        db.flush()
        child.selected_candidate_id = candidate.id
        image_ids = []
        for image in images:
            copy = Asset(task_id=child.id, uploaded_by=image.uploaded_by, filename=image.filename,
                         kind="product", mime=image.mime, size=image.size, content=image.content)
            db.add(copy)
            db.flush()
            image_ids.append(copy.id)
        child.image_asset_id = image_ids[0]
        child_snapshot = {**deepcopy(snapshot), "sku": sku, "product_name": child.product_name,
                          "requirements": req, "candidate": data, "image_asset_ids": image_ids,
                          "sourcing_product_role": "component", "bundle_parent_id": task.id}
        db.add(RegistrationJob(task_id=child.id, approval_version=child.version, snapshot=child_snapshot,
                               status="queued", next_attempt_at=start_at, message="随组合父品审核通过，等待录入采购子品"))
        svc.audit(db, child, actor, "bundle_component", "由整套需求审核生成，不另计寻源绩效；沿用整套参考图",
                  parent_task_id=task.id, quantity=part["quantity"])
        children.append(child.id)
        group.append(f"{sku}*{part['quantity']}")
        costs.append({"sku": sku, "quantity": part["quantity"], "product_price": part["product_price"], "purchase_freight": 0})
    snapshot["requirements"] = {**snapshot["requirements"], "产品类型": "组合", "组合明细": ";".join(group)}
    snapshot["sourcing_component_costs"] = costs
    snapshot["bundle_children"] = children
    task.requirements = deepcopy(snapshot["requirements"])
    task.source_data = {**(task.source_data or {}), "_bundle_children": children}
    svc.audit(db, task, actor, "bundle_components", "自动生成采购子品，整套仅计一次寻源绩效", child_task_ids=children)


def require_children_ready(db, snapshot):
    from supply_chain.registration_gateway import RegistrationError
    for tid in snapshot.get("bundle_children") or []:
        task = db.get(Task, tid)
        job = db.query(RegistrationJob).filter_by(task_id=tid).order_by(RegistrationJob.id.desc()).first()
        if not task or task.status != "approved" or not job or job.status != "completed":
            sku = task.sku if task else str(tid)
            raise RegistrationError(f"采购子品{sku}尚未完成录入，请查看子品任务核对后继续", status="waiting")
