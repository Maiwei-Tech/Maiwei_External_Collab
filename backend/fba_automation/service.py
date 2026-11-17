"""专用 worker 执行一票；复用门户内核，固定输入和每个外部写步骤。"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import replace
from datetime import date, datetime, timezone

from sqlalchemy import select, text

from fba_inbound import addresses, approval_guard, catalog_check, runs
from fba_inbound.access import AccessScope, username_of
from fba_inbound.approval import ApprovalError, fetch_approval
from fba_inbound.feishu_comment import FeishuCommentError, post_label_comment
from fba_inbound.inbound_client import FbaNetworkError, FbaInboundResponseError
from listing.services.sp_api_client import SpApiError
from fba_inbound.errors import human_fba_error
from fba_inbound.label_archive import FbaLabelError, resolve_label_path, save_labels
from fba_inbound.plan_parser import FbaPlanValidationError, TransportKind, parse_fba_plan
from fba_inbound.shop_auth import FbaShopAuthError, build_client
from fba_inbound.workflow import FbaWorkflowError, FbaWorkflowRunner, proposal_from_json, proposal_to_json
from fba_invoice import params, runs as invoices, storage
from fba_invoice.comment import post_invoice_comment
from fba_invoice.engine import InvoiceError, InvoiceRequest
from fba_invoice.online_runtime import generate_invoice
from fba_invoice.materials import MaterialsIncomplete
from fba_invoice.online_source import OnlineSourceError
from fba_invoice.service import source_root
from fba_invoice.vendors import REGISTRY
from fba_invoice.vendors.base import TemplateError

from . import jobs, live_feishu, logistics, preflight, settings, storage as artifact_storage
from .catalog_report import catalog_items
from .errors import AutomationError, AutomationLocked, LeaseLost
from .guard import worker_access
from .journal import JournalClient
from .diagnostics import diagnostic, internal_failure
from .tables import jobs as job_table

log = logging.getLogger(__name__)


def _scope(job):
    return AccessScope(job["owner_feishu_uid"] or "", admin=True)


def _inputs(engine, job, owner, **values):
    fresh = jobs.get(engine, job["id"])
    data = {**fresh["inputs"], **values}
    jobs.patch(engine, job["id"], version=job["version"], owner=owner, inputs=data)
    return data


def _artifact(engine, job, owner, **values):
    fresh = jobs.get(engine, job["id"])
    data = {**fresh["artifacts"], **values}
    jobs.patch(engine, job["id"], version=job["version"], owner=owner, artifacts=data)
    return data


def _progress(engine, job, owner, step):
    try:
        fresh = jobs.get(engine, job["id"])
        jobs.patch(engine, job["id"], version=job["version"], owner=owner, step=step[:80])
        if fresh["run_id"]:
            runs.heartbeat(engine, fresh["run_id"], step, attempt=fresh["inputs"]["runAttempt"])
        if step != fresh["step"]:
            jobs.event(engine, job["id"], "info", step)
    except (AutomationError, AutomationLocked):
        raise
    except Exception as error:
        raise internal_failure(error, phase="保存任务进度") from None


def _catalog_summary(labels):
    summary = "；".join(labels[:10])
    if len(labels) > 10:
        summary += f"；另有 {len(labels) - 10} 个"
    return summary


def _package_missing_message(issues):
    labels = [i["msku"] + ("（ASIN " + i["asin"] + "）" if i.get("asin") else "")
              + "：缺" + i["what"] for i in issues]
    return (
        f"Amazon 已返回商品资料，但以下 {len(issues)} 个商品的包装资料缺失："
        + _catalog_summary(labels) + "。"
        "运营请在卖家后台切到对应店铺和站点，按 MSKU / ASIN 编辑商品，补齐缺少的「包装后」长、宽、高或重量及单位，"
        "只填商品本身的尺寸重量不算。如果后台已填齐，请等待 Amazon 同步；持续未更新请联系 Amazon 卖家支持。"
        "资料更新后，在当前任务点击“重试失败步骤”。"
    )


def _catalog(auth, plan):
    for _ in range(3):
        result = catalog_check.check_package_dimensions(
            refresh_token=auth["refresh_token"], marketplace_id=auth["marketplace_id"],
            seller_id=auth["seller_id"], region=auth["region"], items=plan.items, strict=True,
        )
        if result["checked"]:
            if result.get("skipped"):
                raise AutomationError("CATALOG_INCOMPLETE",
                                      "部分商品尚未完成包装资料检查，无法判断其资料是否缺失。"
                                      "请稍后在当前任务点击“重试失败步骤”；仍未完成时，将审批号交给技术人员检查查询范围。")
            if result["issues"]:
                raise AutomationError("PACKAGE_DATA_MISSING", _package_missing_message(result["issues"]),
                                      context={"catalogItems": catalog_items(result)})
            return
    unknown = result.get("unknownMskus") or []
    if unknown:
        message = (
            f"Amazon 未返回商品数据（共 {len(unknown)} 个）：" + _catalog_summary(unknown) + "。"
            "这些商品未查到，无法判断包装资料是否缺失。"
            "运营请在卖家后台切到对应店铺和站点，搜索上述 MSKU，核对 ASIN、刊登状态及页面列出的合规或商品异常，按后台提示处理。"
            "后台有商品且资料齐全时，可能尚未同步，可稍后重试；持续查不到请联系 Amazon 卖家支持。"
            "处理后，在当前任务点击“重试失败步骤”。"
        )
        if result["issues"]:
            message += " 另有已查到的商品需要补资料：" + _package_missing_message(result["issues"])
    else:
        message = (
            "查询 Amazon 商品资料失败，连续 3 次未能完成检查，无法判断包装资料是否缺失。"
            "请稍后在当前任务点击“重试失败步骤”；若仍失败，将审批号和本提示交给技术人员检查连接、店铺授权及接口响应。"
        )
    raise AutomationError("CATALOG_UNAVAILABLE", message,
                          context={"catalogItems": catalog_items(result)} if unknown else None)


def _check_file(artifact, path):
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != artifact["sha256"]:
        raise AutomationError("ARTIFACT_CHANGED", "已生成的文件发生变化，停止发布")
    return content


def _invoice(engine, job, owner, plan, content, *, client=None):
    evidence = {}
    fresh = jobs.get(engine, job["id"])
    inputs, artifacts = fresh["inputs"], fresh["artifacts"]
    if not fresh["invoice_id"]:
        codes = artifacts.get("shipments", [])
        if len(codes) != 1:
            raise AutomationError("SHIPMENT_COUNT_INVALID", "正式货件号数量不符，不能生成发票")
        invoices.enqueue(
            engine, owner_feishu_uid=fresh["owner_feishu_uid"],
            owner_username=inputs.get("ownerUsername"), serial_number=fresh["serial_number"],
            instance_code=fresh["instance_code"], vendor=inputs["vendor"], shop_name=fresh["shop_name"],
            fba_code=codes[0], plan_fingerprint=fresh["plan_fingerprint"], plan_file=fresh["plan_file"],
            department=inputs["department"], country=inputs["country"],
            triggered_by="automation", run_id=fresh["run_id"], created_by_admin=None,
        )
        fresh = jobs.get(engine, job["id"])
    invoice = invoices.get_visible(engine, fresh["invoice_id"], _scope(fresh))
    if not invoice:
        raise AutomationError("INVOICE_RECORD_MISSING", "关联发票记录不存在")
    if invoice["status"] == invoices.DONE and invoice.get("file_path"):
        path = storage.resolve_invoice(invoice["file_path"])
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != invoice["file_sha256"]:
            raise AutomationError("INVOICE_FILE_CHANGED", "关联发票文件摘要不符")
    else:
        attempt = int(invoice["attempt_count"])
        if invoice["status"] != invoices.QUEUED:
            
            attempt += 1
            invoices.update(engine, invoice["id"], attempt=invoice["attempt_count"],
                            status=invoices.QUEUED, attempt_count=attempt, error_message=None)
        _inputs(engine, job, owner, invoiceAttempt=attempt)
        if not invoices.start(engine, invoice["id"], attempt):
            raise AutomationError("INVOICE_BUSY", "关联发票正在被其他任务处理")
        root, cache = source_root(), storage.image_cache_root()
        warehouse = next(iter(artifacts.get("warehouses", [])), None)
        from fba_invoice.destination import resolve_destination
        run = runs.get_visible(engine, fresh["run_id"], _scope(fresh))
        destination = resolve_destination(engine, fresh["shop_name"], artifacts["shipments"][0],
                                          run_id=fresh["run_id"], client=client, run=run)
        warehouse = destination.get("warehouse_code") or warehouse
        stamp = invoice["created_at"]
        result = generate_invoice(
            InvoiceRequest(
                plan_bytes=content, plan_filename=fresh["filename"], vendor_key=inputs["vendor"],
                fba_code=artifacts["shipments"][0], department=inputs["department"],
                country=inputs["country"], warehouse_code=warehouse,
                reference_id=artifacts.get("referenceId"),
                today=date.fromisoformat(inputs["createdOn"]),
                transport_kind=plan.transport_kind,
                channel_raw=inputs.get("logistics", {}).get("invoiceChannel"),
                destination_address=destination.get("destination_address"),
                fallback_ship_date=plan.ship_date,
            ),
            source_root=root, out_dir=storage.invoice_root() / "_tmp" / str(invoice["id"]) / f"attempt-{attempt}",
            image_cache=cache, stamp=stamp,
            on_progress=lambda step: _progress(engine, job, owner, step),
            **({"require_online": True} if inputs.get("materialRequestId") else {}),
        )
        payload = result.path.read_bytes()
        relative, digest = storage.save_invoice(
            payload, result.filename, invoice_id=invoice["id"], today=date.fromisoformat(inputs["createdOn"]),
        )
        evidence = getattr(result, "source", {})
        if evidence:
            from fba_invoice.material_requests import record_generated
            record_generated(engine, invoice["id"], attempt, evidence)
        if not invoices.finish(engine, invoice["id"], attempt, file_path=relative,
                               file_sha256=digest, file_bytes=len(payload),
                               missing_images=result.stats.missing_images, missing_hs=result.stats.missing_hs):
            raise LeaseLost()
        result.path.unlink(missing_ok=True)
        invoice = invoices.get_visible(engine, invoice["id"], _scope(fresh))
        path = storage.resolve_invoice(invoice["file_path"])
    if inputs.get("materialRequestId") or evidence:
        from fba_invoice.material_requests import complete, generated_source
        source_evidence = evidence or generated_source(engine, invoice["id"], invoice["attempt_count"])
        try:
            complete(engine, invoice, invoice["attempt_count"], source_evidence)
        except Exception as error:
            log.warning("资料通知状态更新失败 invoice=%s error_type=%s", invoice["id"], type(error).__name__)
    artifact = {"filename": path.name, "sha256": invoice["file_sha256"], "bytes": path.stat().st_size,
                "url": "/api/fba-automation/jobs/" + job["id"] + "/files/invoice"}
    saved = artifact_storage.save(job["id"], path.read_bytes(), ".xlsx")
    latest = jobs.get(engine, job["id"])
    _inputs(engine, job, owner, artifactFiles={**latest["inputs"].get("artifactFiles", {}), "invoice": saved})
    _artifact(engine, job, owner, invoice=artifact)
    return invoice, artifact_storage.resolve(saved), artifact


def _execute(engine, job, owner):
    jobs.assert_lease(engine, job["id"], job["version"], owner)
    jobs.assert_not_voided(engine, job)
    _progress(engine, job, owner, "预检查审批和原件")
    inputs = job["inputs"]
    content = storage.resolve_plan(job["plan_file"]).read_bytes()
    if hashlib.sha256(content).hexdigest() != job["file_sha256"]:
        raise AutomationError("INPUT_FILE_CHANGED", "保存的原件摘要不符")
    minimum = date.fromisoformat(inputs["shipDate"])
    if not inputs.get("snapshot"):
        minimum = max(minimum, settings.today())
    frozen_channel = inputs.get("logistics")
    plan = parse_fba_plan(content, job["filename"], minimum_ship_date=minimum,
                          fallback_transport=TransportKind(frozen_channel["transportKind"]) if frozen_channel else None,
                          fallback_ship_date=date.fromisoformat(inputs["shipDate"]))
    if plan.fingerprint != job["plan_fingerprint"] or plan.shop_name != job["shop_name"]:
        raise AutomationError("INPUT_PLAN_CHANGED", "保存的计划与接收时不一致")
    entries = [c for c in settings.clients() if c.get("clientId") == job["client_id"]]
    if len(entries) != 1 or not settings.Client(job["client_id"], tuple(entries[0].get("shops", []))).permits(plan.shop_name):
        raise AutomationError("SHOP_FORBIDDEN", "调用方当前没有该店铺的自动服务权限")
    approval = fetch_approval(engine, job["serial_number"])
    department, country = preflight.validate_approval(approval, plan)
    if ((job["instance_code"] and job["instance_code"] != approval.instance_code)
            or (job["owner_feishu_uid"] and job["owner_feishu_uid"] != approval.initiator_uid)):
        raise AutomationError("APPROVAL_IDENTITY_CHANGED", "审批实例或发起人已变化")
    if not job["instance_code"] or not job["owner_feishu_uid"]:
        
        jobs.patch(engine, job["id"], version=job["version"], owner=owner,
                   instance_code=approval.instance_code, owner_feishu_uid=approval.initiator_uid)
    
    with approval_guard.transaction(engine, job["shop_name"], job["serial_number"]) as conn:
        jobs.assert_lease(engine, job["id"], job["version"], owner, conn=conn)
        fresh = conn.execute(select(job_table).where(job_table.c.id == job["id"])).mappings().one()
        jobs.reject_related_manual_run(conn, fresh, code="MANUAL_RUN_CONFLICT")
        if not (fresh["inputs"].get("confirmed") or fresh["inputs"].get("placementConfirmed")
                or fresh["artifacts"].get("shipments")):
            approval_guard.check(conn, fresh["shop_name"], fresh["serial_number"], fresh["plan_fingerprint"],
                                 own_job_id=fresh["id"], own_run_id=fresh["run_id"])
    client, auth = build_client(engine, plan.shop_name)
    if inputs.get("shopAuth") and inputs["shopAuth"] != {"sellerId": auth["seller_id"], "marketplaceId": auth["marketplace_id"]}:
        raise AutomationError("SHOP_AUTH_CHANGED", "店铺授权对应的卖家或站点已变化，请恢复原授权后核实",
                              unknown=bool(inputs.get("amazonStarted")))
    if not inputs.get("snapshot"):
        if not frozen_channel:
            frozen_channel = logistics.resolve(content, job["filename"], lambda: approval)
        vendor = preflight.vendor_for(content, job["filename"], approval)
        inputs = _inputs(engine, job, owner, vendor=vendor, vendorDisplay=REGISTRY[vendor].display,
                         department=department, country=country)
        candidates, warnings, _ = addresses.list_for_shop(engine, plan.shop_name, client=client)
        selected = preflight.choose_address(candidates)
        address = addresses.resolve(engine, plan.shop_name, selected.source, selected.id, client=client)
        if address.issues:
            raise AutomationError("ADDRESS_INVALID", "选定发货地址存在问题：" + "；".join(address.issues))
        inputs = _inputs(
            engine, job, owner, snapshot=True, vendor=vendor, department=department, country=country, logistics=frozen_channel,
            shipDate=plan.ship_date.isoformat(),
            shopAuth={"sellerId": auth["seller_id"], "marketplaceId": auth["marketplace_id"]},
            addressSource=address.source, addressId=address.id, sourceAddress=address.amazon_address,
            addressDisplay=address.display, warnings=list(warnings),
            ownerUsername=username_of(approval.initiator_uid),
            createdOn=settings.today().isoformat(), workflowNow=datetime.now(timezone.utc).isoformat(),
        )
    
    execution_plan = replace(plan, transport_kind=TransportKind(
        inputs.get("logistics", {}).get("transportKind", plan.transport_kind.value)))
    _progress(engine, job, owner, "检查商品包装资料")
    storage._assert_ready("自动服务产物")
    if not inputs.get("confirmed"):
        _catalog(auth, plan)
        _inputs(engine, job, owner, preflightPassed=True)
    fresh = jobs.get(engine, job["id"])
    if not fresh["invoice_id"]:
        preflight.check_existing_invoice(engine, fresh["instance_code"], inputs["vendor"], plan.fingerprint)
    if not fresh["run_id"]:
        runs.claim(
            engine, plan, owner_feishu_uid=fresh["owner_feishu_uid"],
            owner_username=inputs.get("ownerUsername"), serial_number=fresh["serial_number"],
            invoice_wanted=True, invoice_vendor=inputs["vendor"], plan_file=fresh["plan_file"],
            address_source=inputs["addressSource"], address_id=inputs["addressId"], created_by_admin=None,
        )
        fresh = jobs.get(engine, job["id"])
    if not fresh["inputs"].get("amazonStarted"):
        runs.update(engine, fresh["run_id"], attempt=fresh["inputs"]["runAttempt"],
                    plan_file=fresh["plan_file"], invoice_vendor=inputs["vendor"],
                    transport_kind=execution_plan.transport_kind.value,
                    seller_id=auth["seller_id"], marketplace_id=auth["marketplace_id"],
                    address_source=inputs["addressSource"], address_id=inputs["addressId"])
    journal = JournalClient(client, engine, job, owner)
    runner = FbaWorkflowRunner(
        journal, require_single_shipment=True,
        on_progress=lambda step: _progress(engine, job, owner, step),
        now=lambda: datetime.fromisoformat(inputs["workflowNow"]),
    )
    proposal = proposal_from_json(fresh["inputs"].get("proposal"))
    if proposal is None:
        proposal = runner.plan(
            execution_plan, marketplace_id=auth["marketplace_id"], source_address=inputs["sourceAddress"],
            created_on=date.fromisoformat(inputs["createdOn"]),
        )
        _inputs(engine, job, owner, proposal=proposal_to_json(proposal))
        runs.update(engine, fresh["run_id"], attempt=fresh["inputs"]["runAttempt"],
                    status="AWAITING_CONFIRMATION", inbound_plan_id=proposal.inbound_plan_id,
                    placement_option_id=proposal.placement_option_id,
                    expected_arrival_date=proposal.expected_arrival_date, proposal=proposal_to_json(proposal))
    if len(proposal.shipments) != 1:
        raise AutomationError("SPLIT_SHIPMENT_UNSUPPORTED", "方案需要拆仓，尚未正式确认")
    fresh = jobs.get(engine, job["id"])
    if not fresh["inputs"].get("confirmed"):
        if not proposal.shipments[0].destination_warehouse:
            raise AutomationError("WAREHOUSE_UNKNOWN", "Amazon 未返回明确的目的仓，不能自动确认")
        _progress(engine, job, owner, "读取审批最新状态并确认原方案")
        live_feishu.assert_live(fresh["instance_code"])
        row = runs.get_visible(engine, fresh["run_id"], _scope(fresh))
        if row["status"] != "CONFIRMING":
            if not runs.update(engine, fresh["run_id"], attempt=fresh["inputs"]["runAttempt"],
                               expected_status=row["status"], status="CONFIRMING"):
                raise AutomationError("RUN_STATE_CHANGED", "货件状态已变化，停止确认")
        runner.confirm_options(proposal)
        _inputs(engine, job, owner, confirmed=True)
    fresh = jobs.get(engine, job["id"])
    if not fresh["artifacts"].get("label"):
        _progress(engine, job, owner, "读取原货件并归档箱标")
        result = runner.collect_labels(proposal)
        if sum(s[3] for s in result.label_downloads) != plan.box_count:
            raise AutomationError("LABEL_BOX_COUNT_MISMATCH", "Amazon 箱数与原件不一致，停止发布")
        paths = save_labels(result.label_downloads, run_id=fresh["run_id"],
                            today=lambda: date.fromisoformat(inputs["createdOn"]))
        if len(paths) != 1:
            raise AutomationError("LABEL_COUNT_INVALID", "箱标文件数量不符合单货件规则")
        path = resolve_label_path(paths[0])
        payload = path.read_bytes()
        saved = artifact_storage.save(job["id"], payload, ".pdf")
        latest = jobs.get(engine, job["id"])
        _inputs(engine, job, owner, artifactFiles={**latest["inputs"].get("artifactFiles", {}), "label": saved})
        runs.update(engine, fresh["run_id"], attempt=fresh["inputs"]["runAttempt"], status="COMPLETED",
                    shipment_confirmation_ids=list(result.shipment_confirmation_ids),
                    destination_warehouse_ids=list(result.destination_warehouse_ids),
                    label_files=paths, error_message=None, step=None, completed_at=datetime.now())
        _artifact(engine, job, owner,
                  shipments=list(result.shipment_confirmation_ids), warehouses=list(result.destination_warehouse_ids),
                  label={"filename": path.name, "sha256": hashlib.sha256(payload).hexdigest(),
                         "bytes": len(payload), "url": "/api/fba-automation/jobs/" + job["id"] + "/files/label"})
    fresh = jobs.get(engine, job["id"])
    if not fresh["artifacts"].get("comments", {}).get("label"):
        _progress(engine, job, owner, "发布箱标到审批")
        live_feishu.assert_live(fresh["instance_code"])
        row = runs.get_visible(engine, fresh["run_id"], _scope(fresh))
        _check_file(fresh["artifacts"]["label"], resolve_label_path(row["label_files"][0]))
        info = post_label_comment(engine, row, fresh["serial_number"], inputs.get("ownerUsername") or "",
                                  as_admin=True, allow_finished=True)
        _artifact(engine, job, owner, comments={**fresh["artifacts"].get("comments", {}), "label": info["commentId"]})
    _progress(engine, job, owner, "生成或读取关联服务商发票")
    invoice, path, artifact = _invoice(engine, job, owner, execution_plan, content, client=client)
    fresh = jobs.get(engine, job["id"])
    if not fresh["artifacts"].get("comments", {}).get("invoice"):
        _progress(engine, job, owner, "发布发票到审批")
        live_feishu.assert_live(fresh["instance_code"])
        info = post_invoice_comment(
            engine, invoice, vendor_display=REGISTRY[inputs["vendor"]].display,
            filename=artifact["filename"], content=_check_file(artifact, path),
        )
        _artifact(engine, job, owner, comments={**fresh["artifacts"].get("comments", {}), "invoice": info["comment_id"]})
    fresh = jobs.get(engine, job["id"])
    if not all(fresh["artifacts"].get(k) for k in ("label", "invoice")) or not all(
        fresh["artifacts"].get("comments", {}).get(k) for k in ("label", "invoice")
    ):
        raise AutomationError("RESULT_INCOMPLETE", "产物或评论未全部确定")
    runs.update(engine, fresh["run_id"], attempt=fresh["inputs"]["runAttempt"], step=None)
    jobs.patch(engine, job["id"], version=job["version"], owner=owner,
               status=jobs.COMPLETED, step="完成", error_code=None, error_message=None,
               lease_owner=None, lease_until=None, lock_active=False)
    jobs.event(engine, job["id"], "done", "货件、箱标、发票和两条审批评论均已完成")


def execute(engine, job, owner):
    with worker_access(job["id"], job["version"], owner):
        try:
            _execute(engine, job, owner)
        except LeaseLost:
            
            raise
        except MaterialsIncomplete as error:
            from fba_invoice.material_requests import wait
            fresh = jobs.get(engine, job["id"])
            wait(engine, fresh["invoice_id"], fresh["inputs"]["invoiceAttempt"], error)
        except Exception as error:
            if isinstance(error, AutomationError):
                failure = error
            elif isinstance(error, approval_guard.ApprovalConflict):
                failure = AutomationError("QUEUE_BUSY" if isinstance(error, approval_guard.ApprovalBusy)
                                          else "APPROVAL_RUN_CONFLICT", str(error))
            elif isinstance(error, (SpApiError, FbaNetworkError, FbaInboundResponseError)):
                from .notifications import safe_message
                failure = AutomationError("AMAZON_READ_FAILED", safe_message(human_fba_error(error)))
            elif isinstance(error, FeishuCommentError):
                from .notifications import safe_message
                failure = AutomationError("FEISHU_COMMENT_FAILED", safe_message(str(error)), unknown=error.unknown)
            elif isinstance(error, OnlineSourceError):
                failure = AutomationError("DATA_SOURCE_UNAVAILABLE", str(error))
            elif isinstance(error, (ApprovalError, FbaShopAuthError, FbaWorkflowError, FbaPlanValidationError,
                                    addresses.FbaAddressError, FbaLabelError, params.ParamsError,
                                    InvoiceError, TemplateError, storage.InvoiceStorageError, AutomationLocked,
                                    runs.FbaDuplicateShipment, runs.FbaShipmentInProgress)):
                from .notifications import safe_message
                failure = AutomationError("BUSINESS_CHECK_FAILED", safe_message(str(error)))
            else:
                failure = internal_failure(error)
            failure.context.setdefault("diagnostic", diagnostic(error))
            
            
            log.error("FBA task failed job=%s code=%s diagnostic=%s", job["id"], failure.code,
                      json.dumps(failure.context["diagnostic"], ensure_ascii=False))
            message = failure.message.replace(
                "请重新点击“读取并预览”取得最新日期后再试。",
                "请在自动任务详情重试，系统会更新过期的可发货时间并继续原入仓计划。",
            )
            if message != failure.message:
                failure = AutomationError(failure.code, message, unknown=failure.unknown, context=failure.context)
            fresh = jobs.get(engine, job["id"])
            if fresh["invoice_id"] and not fresh["artifacts"].get("invoice"):
                invoices.fail(engine, fresh["invoice_id"], fresh["inputs"]["invoiceAttempt"], failure.message)
                if fresh["inputs"].get("materialRequestId"):
                    from fba_invoice.material_requests import source_failed
                    source_failed(engine, fresh["invoice_id"], fresh["inputs"]["invoiceAttempt"], failure.message)
            if fresh["run_id"]:
                runs.update(engine, fresh["run_id"], attempt=fresh["inputs"]["runAttempt"], error_message=failure.message)
            jobs.fail(engine, job, owner, failure)
