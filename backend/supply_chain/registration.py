"""Durable, stepwise registration. All network I/O happens outside Portal transactions."""
from copy import deepcopy
from datetime import datetime, timedelta
import os
from uuid import uuid4

from sqlalchemy import case, or_, text

from supply_chain.models import Asset, Credit, Event, RegistrationJob, Task
from supply_chain.registration_images import ensure_images, verified_payload
from supply_chain.registration_direct import KEY as DIRECT_KEY, receipt as direct_receipt, STEPS as DIRECT_STEPS
from supply_chain import registration_duplicates
from supply_chain.registration_gateway import Gateway, RegistrationError, assert_direct_component_costs, assert_product_matches, normalize_supplier_name, product_payload, purchase_remark, quote_moq, supplier_website_url, validate_snapshot

RETRYABLE = {"awaiting_integration", "retry_wait", "failed", "blocked", "conflict", "verification_required"}
UNSENT = {"awaiting_integration", "queued", "retry_wait", "waiting", "failed", "blocked", "cancelled"}


UNCERTAIN = {"verification_required", "conflict"}

WAITING_RETRY_MINUTES = int(os.environ.get("SUPPLY_CHAIN_REGISTRATION_WAIT_MINUTES", "10"))
STEPS = {"sku_lookup": "领星SKU查重", "company_reference": "公司类似产品检查", "category": "品类检查", "compliance": "风险筛查", "similar_margin": "同类毛利",
         "images": "商品图上传", "supplier": "供应商核验", "product": "领星产品核验",
         "lingxing_images": "领星图片转存核验", "mirror": "内网资料同步"}


def reversible(job):
    p = job.progress or {}
    return job.status in UNSENT and not p.get("supplier_intent") and not p.get("product_intent")


def public_progress(job):
    progress = job.progress or {}
    result = []
    for key, label in STEPS.items():
        check = progress.get("checks", {}).get(key) or {}
        if key == "company_reference" and not check and not job.snapshot.get(registration_duplicates.POLICY_KEY):
            continue
        if key == "company_reference" and not check and job.status == "completed":
            check = {"status": "not_applicable", "message": "已有外部商品结果，以原录入读回核验为准"}
        if key == "sku_lookup" and job.status == "completed" and not check:
            check = {"status": "not_applicable", "message": "历史录入未单独记录SKU查重步骤，以产品读回核验为准"}
        if key == "lingxing_images" and job.status == "completed" and not check:
            check = {"status": "not_applicable", "message": "历史录入未包含领星图片转存检查"}
        result.append({"key": key, "label": label, "status": check.get("status", "pending"),
                       "message": check.get("message", "")})
    return result


class LostClaim(RuntimeError):
    pass


def backfill_purchaser(job, db):
    """仅从同次审批的唯一历史绩效记录恢复采购员；直录授权须先冻结此值。"""
    if job.snapshot.get("entry_mode") != "direct" and not job.snapshot.get("purchaser") and not (job.progress or {}).get("product_intent"):
        credits = db.query(Credit).filter_by(task_id=job.task_id).all()
        matching = [c for c in credits if c.approved_at.isoformat() == job.snapshot.get("approved_at")]
        if len(matching) == 1 and matching[0].user_name:
            job.snapshot = {**job.snapshot, "purchaser_id": matching[0].user_id, "purchaser": matching[0].user_name}


def claim(sessions, *, job_id=None):
    now = datetime.now()
    with sessions.begin() as db:
        query = db.query(RegistrationJob).filter(or_(
            (RegistrationJob.status.in_(("queued", "retry_wait", "waiting"))) & or_(RegistrationJob.next_attempt_at.is_(None), RegistrationJob.next_attempt_at <= now),
            (RegistrationJob.status == "running") & (RegistrationJob.lease_until < now),
        ))
        if job_id is not None:
            query = query.filter(RegistrationJob.id == job_id)
        priority = case((RegistrationJob.snapshot[DIRECT_KEY]["actor_role"].as_string().in_(("admin", "requester")), 0), else_=1)
        job = query.order_by(priority, RegistrationJob.id).with_for_update(skip_locked=True).first()
        if job is None:
            return None
        task = db.get(Task, job.task_id)
        parent_id = job.snapshot.get("bundle_parent_id")
        parent = db.get(Task, parent_id) if parent_id else None
        if not task or task.status != "approved" or (parent_id and (not parent or parent.status != "approved")):
            job.status, job.message = "cancelled", "审核已失效，此版本不执行"
            return None
        
        backfill_purchaser(job, db)
        job.status, job.run_token = "running", str(uuid4())
        job.lease_until, job.updated_at = now + timedelta(minutes=20), now
        job.attempts += 1
        job.message = "正在核验审核资料并录入领星"
        return {"id": job.id, "task_id": job.task_id, "token": job.run_token, "snapshot": deepcopy(job.snapshot),
                "approval_version": job.approval_version,
                "progress": deepcopy(job.progress or {}), "attempts": job.attempts}


def checkpoint(sessions, run, *, status="running", message=None):
    now = datetime.now()
    with sessions.begin() as db:
        job = db.query(RegistrationJob).filter_by(id=run["id"]).with_for_update().one()
        if job.status != "running" or job.run_token != run["token"] or job.lease_until < now:
            raise LostClaim()
        job.progress = deepcopy(run["progress"])
        job.updated_at, job.status = now, status
        if message is not None:
            job.message = message[:300]
        if status == "running":
            job.lease_until = now + timedelta(minutes=20)
        else:
            job.run_token = job.lease_until = None
            if status == "retry_wait":
                job.next_attempt_at = now + timedelta(minutes=min(30, 2 ** job.attempts))
            elif status == "waiting":
                
                
                job.next_attempt_at = now + timedelta(minutes=WAITING_RETRY_MINUTES)
                job.attempts = 0
            else:
                job.next_attempt_at = None
            audit = {"job_id": job.id, "status": status, "attempt": job.attempts}
            direct = direct_receipt(job.snapshot, job_id=job.id, task_id=job.task_id, approval_version=job.approval_version)
            if direct:
                audit.update(direct_registration=deepcopy(direct), submitted_snapshot=deepcopy(job.snapshot),
                             progress=deepcopy(job.progress))
            db.add(Event(task_id=job.task_id, action="registration_result", actor_id=0, actor_name="系统（领星录入）",
                         note=job.message, snapshot=audit))
            check = job.progress.get("checks", {}).get("company_reference", {})
            if status == "blocked" and check.get("reason_code") == "company_product_homogeneity":
                from supply_chain import reference_reviews
                task = db.get(Task, job.task_id)
                if task and reference_reviews.safe_job(task, job):
                    reference_reviews.ensure(db, task, job, check)


def execute(sessions, run, *, gateway=None, risk=None, mirror=None):
    from supply_chain import registration_risk, registration_mirror, jingpu_import
    gateway = gateway or Gateway()
    risk = risk or registration_risk
    mirror = mirror or registration_mirror.sync
    s, p = run["snapshot"], run["progress"]
    flexible = jingpu_import.enabled(s)
    direct = direct_receipt(s, job_id=run["id"], task_id=run["task_id"], approval_version=run.get("approval_version"))

    def save():
        checkpoint(sessions, run)

    def passed(step, message, *, status='passed'):
        p.setdefault("checks", {})[step] = {"status": status, "message": message, "checked_at": datetime.now().isoformat()}
        save()

    try:
        if DIRECT_KEY in s and not direct:
            raise RegistrationError("直接录入授权与当前资料不一致，请管理员或原开发人重新确认", status="blocked")
        group = validate_snapshot(s)
        if s.get("bundle_children"):
            from supply_chain.bundle import require_children_ready
            with sessions() as db:
                require_children_ready(db, s)
        if not p.get("product_intent"):
            purchase_remark(s)  
            if not group and (not flexible or jingpu_import.has_supplier(s)):
                quote_moq(s)
        
        if p.get("product_intent"):
            if p.get("lingxing_images_intent") and not p.get("lingxing_images"):
                raise RegistrationError("领星图片上传结果尚未核定，请先核查，不重复上传", status="verification_required")
            p["stage"] = "product"
            product = gateway.product(s["sku"])
            if product is None:
                raise RegistrationError("曾发送产品录入请求，但尚未查到结果；仅允许继续核验，不能重复创建", status="verification_required")
            assert_product_matches(product, verified_payload(p))
        else:
            p["stage"] = "sku_lookup"
            save()
            existing = gateway.product(s["sku"])
            passed("sku_lookup", "实时SKU精确查询完成；写入前仍会再次核对，不覆盖已有商品")
            if existing and any(str(existing.get(k) or "").strip() != str(s[v]).strip() for k, v in (("product_name", "product_name"), ("product_developer", "developer"))):
                raise RegistrationError("该SKU已存在且品名或开发人与本次审核不一致，未覆盖", status="conflict")
            if s.get(registration_duplicates.POLICY_KEY) == registration_duplicates.POLICY_VERSION and not existing:
                p["stage"] = "company_reference"
                save()
                result = registration_duplicates.check(s, sessions)
                if result.get("reason_code") == "company_product_homogeneity" and result["status"] == "blocked":
                    from supply_chain import reference_reviews
                    with sessions() as db:
                        review = reference_reviews.approved(db, run, result)
                        if review:
                            result = {**result, "status": "approved_by_leader", "review_id": review.id,
                                "message": f"组长{review.decided_by_name}已批准本次同质化复核，继续原录入任务；其余检查仍执行"}
                else:
                    p.pop("reference_review", None)
                p.setdefault("checks", {})["company_reference"] = {**result, "checked_at": datetime.now().isoformat()}
                save()
                if result["status"] not in {"passed", "not_applicable", "approved_by_leader"}:
                    raise RegistrationError(result["message"], status="blocked")
            with sessions() as db:
                rows = db.query(Asset).filter(Asset.task_id == run["task_id"], Asset.kind == "product", Asset.id.in_(s["image_asset_ids"])).all()
                assets = {a.id: {"filename": a.filename, "content": a.content, "mime": a.mime} for a in rows}
            if len(assets) != len(set(s["image_asset_ids"])):
                raise RegistrationError("商品图片缺失或引用了其他任务/私有附件", status="blocked")
            main = None if direct or not s['image_asset_ids'] else registration_risk.screening_asset(assets[s["image_asset_ids"][0]])
            for step in ("category", "compliance", "similar_margin"):
                p["stage"] = step
                if flexible and (not s['requirements'].get('country') or
                        step == 'category' and not s['requirements'].get('所属品类') or
                        step != 'category' and main is None):
                    p.setdefault('checks', {})[step] = {'status':'not_applicable',
                        'message':'精铺按表建档，未提供本项所需的国家、品类或图像；未取得筛查结论',
                        'checked_at':datetime.now().isoformat()}
                    save()
                    continue
                if direct:
                    p.setdefault("checks", {})[step] = {
                        "status": "manually_skipped", "message": "直接录入，人工跳过" + DIRECT_STEPS[step] + "：" + direct["reason"],
                        "checked_at": direct["confirmed_at"], "actor_id": direct["actor_id"]}
                    save()
                    continue
                if step == "compliance":
                    from supply_chain.registration_waiver import receipt
                    waiver = receipt(s, job_id=run["id"], task_id=run["task_id"],
                                     approval_version=run.get("approval_version"))
                    if waiver:
                        p.setdefault("checks", {})[step] = {
                            "status": "manually_skipped", "message": "原运营人工确认跳过AI风险筛查：" + waiver["reason"],
                            "checked_at": waiver["confirmed_at"], "actor_id": waiver["actor_id"]}
                        save()
                        continue
                accepted = {"passed", "not_applicable", "insufficient_sample"}
                if step in {"compliance", "similar_margin"}:
                    accepted.add("unavailable_continued")
                previous = p.setdefault("checks", {}).get(step, {})
                if previous.get("checked_at") and datetime.fromisoformat(previous["checked_at"]) < datetime.now() - timedelta(days=1):
                    p["checks"].pop(step)
                if p.setdefault("checks", {}).get(step, {}).get("status") not in accepted:
                    save()
                    result = getattr(risk, step)(s, main)
                    if result.get("status") not in accepted:
                        raise RegistrationError("风险检查没有明确允许继续的结果", status="blocked")
                    p["checks"][step] = {**result, "checked_at": datetime.now().isoformat()}
                    save()
            p["stage"] = "images"
            for aid in s["image_asset_ids"]:
                if str(aid) not in p.setdefault("images", {}):
                    save()
                    p["images"][str(aid)] = gateway.upload(assets[aid])
                    save()
            urls = [p["images"][str(a)] for a in s["image_asset_ids"]]
            passed("images", f"{len(urls)}张商品图片已上传" if urls else '本次未提供图片，不上传或补造图片', status='passed' if urls else 'not_applicable')
            p["stage"] = "supplier"
            supplier_id = None
            if group:
                children = {}
                for child in group:
                    children[child["sku"]] = gateway.product(child["sku"])
                    if not children[child["sku"]]:
                        raise RegistrationError(f"组合子品{child['sku']}尚未录入，等待子品完成", status="waiting")
                assert_direct_component_costs(s, group, children)
                passed("supplier", "组合子品已存在，未创建父品供应商")
            elif not flexible or jingpu_import.has_supplier(s):
                supplier_id = gateway.supplier(s["candidate"]["supplier_name"])
                if supplier_id is None:
                    with sessions() as db:
                        
                        unresolved = any(normalize_supplier_name(j.snapshot["candidate"]["supplier_name"]) == normalize_supplier_name(s["candidate"]["supplier_name"])
                            and (j.progress or {}).get("supplier_intent") and not (j.progress or {}).get("supplier_id")
                            for j in db.query(RegistrationJob).filter(
                                RegistrationJob.id != run["id"],
                                RegistrationJob.progress["supplier_intent"].as_boolean().is_(True),
                                RegistrationJob.progress["supplier_id"].as_integer().is_(None),
                            ).all())
                    if p.get("supplier_intent") or unresolved:
                        raise RegistrationError("供应商创建结果尚不确定，请先核验领星，不重复创建", status="verification_required")
                    if existing:
                        raise RegistrationError("SKU已存在但审核供应商不存在，未修改该产品", status="conflict")
                    supplier_website_url(s["candidate"]["url"])  
                    p["supplier_intent"] = True
                    save()
                    gateway.create_supplier(s["candidate"])
                    supplier_id = gateway.supplier(s["candidate"]["supplier_name"])
                    if supplier_id is None:
                        raise RegistrationError("供应商提交后尚未读回，稍后核验，不重复创建", status="verification_required")
                p["supplier_id"] = supplier_id
                passed("supplier", "供应商ID已按名称核验")
            else:
                p.setdefault('checks', {})['supplier'] = {'status':'not_applicable', 'message':'未提供供应商报价，不创建供应商或虚构报价'}
                save()
            payload = product_payload(s, urls, supplier_id, allow_unlisted_category=bool(direct))
            p["stage"], p["payload"] = "product", payload
            
            product = gateway.product(s["sku"])
            if product is None:
                p["product_intent"] = True
                save()
                gateway.create_product(payload)
                product = gateway.product(s["sku"])
                if product is None:
                    raise RegistrationError("产品提交后尚未读回，稍后核验，不重复创建", status="verification_required")
            assert_product_matches(product, payload)
        p["product_id"] = product["id"]
        
        p["product_intent"] = True
        passed("product", f"领星产品ID {product['id']}，审核字段已读回核验")
        p["stage"] = "lingxing_images"
        product, urls = ensure_images(gateway, p, product, save)
        passed("lingxing_images", f"{len(urls)}张商品图已转存至领星并读回核验" if urls else '本次未提供图片，未上传或补造图片', status='passed' if urls else 'not_applicable')
        p["stage"] = "mirror"
        save()
        mirror(run["id"], s, product, urls)
        passed("mirror", "内网产品主档、图片和事件已同步")
        checkpoint(sessions, run, status="completed", message="领星录入完成，已读回核验并同步内网资料；采购绩效保持不变")
    except LostClaim:
        return
    except Exception as exc:
        status = exc.status if isinstance(exc, RegistrationError) else "retry_wait"
        message = str(exc) if isinstance(exc, RegistrationError) else f"{STEPS.get(p.get('stage'), '录入')}暂时失败（{type(exc).__name__}），已保存进度"
        if status == "retry_wait" and run["attempts"] >= 3:
            status = "failed"
            message += "；自动重试已暂停，已转原运营待处理录入，可沿用原资料重新提交"
        if p.get("stage") in STEPS:
            previous = p.get("checks", {}).get(p["stage"], {}) if p["stage"] == "company_reference" else {}
            p.setdefault("checks", {})[p["stage"]] = {**previous,
                                                      "status": status if status == "waiting" else "failed",
                                                      "message": message[:300]}
        try:
            checkpoint(sessions, run, status=status, message=message)
        except LostClaim:
            pass


def run_job():
    
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return {"skipped": "role"}
    if os.environ.get("SUPPLY_CHAIN_REGISTRATION_DISABLED") == "1":
        return {"skipped": "disabled"}
    from database import SessionLocal, engine
    with engine.connect() as lock:
        if abs((datetime.now() - lock.execute(text("SELECT CURRENT_TIMESTAMP")).scalar().replace(tzinfo=None)).total_seconds()) > 60:
            raise RuntimeError("registration worker clock differs from Portal database")
        if not lock.execute(text("SELECT pg_try_advisory_lock(71240915)")).scalar():
            return {"skipped": "busy"}
        run = None
        try:
            run = claim(SessionLocal)
            if run:
                execute(SessionLocal, run)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(71240915)"))
    
    
    if run is not None:
        from supply_chain.notifications import notify_stalled
        notify_stalled(SessionLocal, run["id"])
    from supply_chain import reference_reviews
    reference_reviews.maintain(SessionLocal)
    return {"claimed": int(run is not None)}


def register_scheduled_job(*, startup=True, quiet=False):
    if os.environ.get("PORTAL_PROCESS_ROLE") != "scheduler":
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import JOB_ID_SUPPLY_CHAIN_REGISTRATION, get_job_definition
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        register_managed_job(scheduler, get_job_definition(JOB_ID_SUPPLY_CHAIN_REGISTRATION), run_job,
                             startup=startup, quiet=quiet)
