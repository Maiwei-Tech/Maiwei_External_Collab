"""Local product corrections and dry profit estimates for cancelled sourcing tasks."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, DecimalException

from fastapi import HTTPException

from supply_chain import access, profit, service
from supply_chain.models import Candidate, Credit, RegistrationJob
from supply_chain.registration import reversible
from supply_chain.requirements import normalize_requirements, validate_requirements


def prepare(db, task, user, body):
    """Validate without writes; the profit default may read the cached logistics source."""
    if not access.can_edit_cancelled_product(task, user, db):
        raise HTTPException(403, "仅在职供应链主管或管理员可修改已取消的寻源产品")
    if task.writeback_status in {"running", "conflict"}:
        raise HTTPException(409, "商品回填尚未结束或存在冲突，请先核对外部结果")
    if db.query(Credit.id).filter(Credit.task_id == task.id, Credit.active_sku.isnot(None)).first():
        raise HTTPException(409, "已取消任务仍有有效绩效，请先核对历史审核记录")
    jobs = db.query(RegistrationJob).filter_by(task_id=task.id).all()
    if any(job.status != "cancelled" or not reversible(job) or job.run_token or job.lease_until
           or (job.progress or {}).get("product_id") for job in jobs):
        raise HTTPException(409, "领星录入仍在处理或外部结果未核实，请先核对历史录入记录")

    candidates = db.query(Candidate).filter_by(task_id=task.id).order_by(Candidate.id).all()
    candidate = next((c for c in candidates if c.id == task.selected_candidate_id),
                     candidates[0] if candidates else None)
    if body.candidate.id != (candidate.id if candidate else None):
        raise HTTPException(422, "请修改当前用于利润测算的供应商方案，不能切换或引用其他方案")
    if body.candidate.currency != "CNY":
        raise HTTPException(422, "利润测算的采购报价请使用人民币，不支持自动换算外币采购成本")
    service.check_evidence(db, task, body.candidate.evidence_asset_ids)
    service.check_photos(db, task, body.candidate.photo_asset_ids)
    previous_requirements = normalize_requirements(task.requirements, entry_mode="sourcing")
    try:
        requirements = validate_requirements(body.product_name, {
            **previous_requirements,
            **body.requirements,
        }, entry_mode="sourcing")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    positive = ("sale_price", "汇率（人民币/站点币）", "汇率")
    for key in (*positive, "尾程", "打包费（¥）", "打包费", "佣金", "VAT", "GST", "税费",
                "数字服务费", "配送费税费", "额外附加费"):
        value = requirements.get(key)
        if value is None or isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, str) and value.strip().startswith("="):
            if value == previous_requirements.get(key):
                continue  
            raise HTTPException(422, f"{key}请填写金额，不能新增或修改表格公式")
        amount = profit.number(value)
        if amount is None or (amount <= 0 if key in positive else amount < 0):
            limit = "大于0" if key in positive else "不小于0"
            raise HTTPException(422, f"{key}须为{limit}的有限数值；未填请留空")
        if amount > 10000000:
            raise HTTPException(422, f"{key}不能超过10000000")
    data = body.candidate.model_dump(exclude={"id"})
    from supply_chain.bundle import normalize as normalize_bundle
    data = normalize_bundle(task, data)
    if task.workflow_version == 2:
        product_price, freight = data.get("product_price"), data.get("purchase_freight")
        total = None if product_price is None or freight is None else Decimal(str(product_price)) + Decimal(str(freight))
        if total is not None and total > 10000000:
            raise HTTPException(422, "含物流成本不能超过10000000")
        total = total.quantize(Decimal("0.0001")) if total is not None else None
        if total is not None and total <= 0:
            raise HTTPException(422, "含物流成本按四位小数计价后必须大于0")
        data["price"] = float(total) if total is not None else None
    try:
        estimate = profit.current_estimate(requirements, data)
    except (DecimalException, OverflowError, ZeroDivisionError):
        raise HTTPException(422, "利润数值超出可计算范围，请核对售价、汇率、费用及产品尺寸重量") from None
    return candidate, requirements, data, estimate


def preview(db, task, user, body):
    _, _, _, estimate = prepare(db, task, user, body)
    return {"profit": estimate}


def save(db, task, user, body):
    candidate, requirements, data, _ = prepare(db, task, user, body)
    before = {"product_name": task.product_name, "requirements": deepcopy(task.requirements),
              "candidate": ({"id": candidate.id, "author_id": candidate.author_id,
                             "data": deepcopy(candidate.data)} if candidate else None)}
    if candidate is None:
        candidate = Candidate(task_id=task.id, author_id=user.id)
        db.add(candidate)
    task.product_name, task.requirements = body.product_name, requirements
    candidate.data, candidate.updated_at = data, datetime.now()
    service.touch(task)
    db.flush()
    service.audit(db, task, user, "cancelled_product_edit", "纠正已取消产品资料；不恢复寻源或录入",
                  before=before, after={"product_name": task.product_name,
                      "requirements": deepcopy(requirements),
                      "candidate": {"id": candidate.id, "author_id": candidate.author_id,
                                    "data": deepcopy(data)}})
