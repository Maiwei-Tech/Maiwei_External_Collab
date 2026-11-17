"""One durable phase per tick. Never start this worker in the web process."""
import copy
import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timedelta
import httpx
from .analysis_rules import _has_comment, _model_input, _summarize, _validated_rows
from .domain import ReturnRecord
from .errors import LostLease, TaskError
from .models import ReturnsDelivery, ReturnsItem, ReturnsJob, ReturnsSetting
from .service import RULES_VERSION, claim, db_now, finish_step, previous_delivery, save_owned
from .transport import SpApiRequestError
from .lwa import LwaAuthorizationError, LwaTemporaryError
from .reports_client import ReportProcessingError, ReportDownloadUnavailable
from .routing import configured_names, resolve_route

MAX_ROW_ATTEMPTS = 3


def record(item):
    raw = item.raw
    return ReturnRecord(row_id=item.id, asin=raw["asin"], quantity=raw["quantity"], product_name=raw.get("product-name") or "商品", reason=raw["reason"], customer_comment=raw.get("customer-comments") or "", order_id=raw["order-id"], disposition=raw.get("detailed-disposition") or "")


def fallback(row, pending=False):
    data = _model_input(row)
    return dict(row_id=row.row_id, asin=row.asin, quantity=row.quantity, order_id=row.order_id,
                product_name_cn=data["product_name"] or "商品", comment_cn=("待人工确认；原文：" + data["customer_comment"]) if pending else "买家未留言",
                primary_category=data["reason_category"], secondary_tags=[],
                evidence_source="退货原因选项" if data["reason_category"] != "原因不明" else "无明确证据",
                evidence_quote="", suggestion="请核对原始记录和退回商品，确认实际原因后再决定是否调整。",
                reason=row.reason, reason_cn=data["reason_cn"], customer_comment=data["customer_comment"],
                warehouse_note="仓库标记仅作排查线索，责任待核实。" if row.disposition == "CARRIER_DAMAGED" else "",
                analysis_status="pending" if pending else "rule")


def ingest(db, job, rows):
    start, end = datetime.fromisoformat(job.params["start"]), datetime.fromisoformat(job.params["end_exclusive"])
    seen = {x[0] for x in db.query(ReturnsItem.fingerprint).filter_by(job_id=job.id)}
    outside = duplicates = included = 0
    required = {"return-date", "order-id", "asin", "quantity", "reason", "customer-comments"}
    for raw in rows:
        if not isinstance(raw, dict) or not required.issubset(raw):
            raise TaskError("invalid_source", "退货报告缺少必要字段，不能出具完整报告")
        try:
            returned = datetime.fromisoformat(raw["return-date"].replace("Z", "+00:00"))
            if not returned.tzinfo or not re.fullmatch(r"[0-9]+", str(raw["quantity"])) or int(raw["quantity"]) <= 0:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise TaskError("invalid_source", "退货日期或件数不正确，数据尚不完整") from None
        if not start <= returned < end:
            outside += 1
            continue
        if not re.fullmatch(r"[0-9]{3}-[0-9]{7}-[0-9]{7}", str(raw["order-id"])):
            raise TaskError("invalid_source", "订单编号不正确，无法核对站点")
        fingerprint = hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if fingerprint in seen:
            duplicates += 1
            continue
        seen.add(fingerprint)
        item = ReturnsItem(job_id=job.id, fingerprint=fingerprint, raw={**raw, "quantity": int(raw["quantity"])})
        
        item.id = 1
        record(item)
        item.id = None
        db.add(item)
        included += 1
    return {"downloaded": len(rows), "outside_period": outside, "duplicates": duplicates, "source_records": included}


async def step(db, job, gateway, storage):
    token = job.lease_token
    checkpoint = copy.deepcopy(job.checkpoint)
    params = copy.deepcopy(job.params)
    if params["rules_version"] != RULES_VERSION:
        raise TaskError("rules_version", "分析规则版本已变化，请管理员核对，不能混用新旧规则")
    db.commit()  
    if job.stage == "sending":
        delivery = db.query(ReturnsDelivery).filter_by(job_id=job.id).one()
        mark_delivery_unknown(job, delivery)
        save_owned(db, job, token)
        return
    if job.stage == "delivery":
        await deliver(db, job, gateway, storage)
        return
    if job.stage in ("auth", "report_create", "report_poll", "report_download", "market"):
        route, auth = resolve_route(db, gateway, job.shop) if job.stage == "auth" else gateway.directory(job.shop)
        if job.route and any(job.route.get(k) != route.get(k) for k in ("seller_id", "marketplace_id")):
            raise TaskError("authorization_changed", "店铺授权归属发生变化，请先核对")
        if job.stage == "auth":
            job.route, job.stage, job.message = route, "report_create", "授权已核对，准备下载退货报告"
            finish_step(db, job, token)
            return
        if job.stage == "report_create":
            if checkpoint.get("report_requested_at"):
                report_id = await gateway.recover_report(auth, {**params, **checkpoint})
            else:
                await gateway.authorize(auth)
                checkpoint["report_requested_at"] = db_now(db).isoformat() + "Z"
                job.checkpoint = dict(checkpoint)
                save_owned(db, job, token)  
                try:
                    report_id = await gateway.create_report(auth, params)
                except SpApiRequestError as error:
                    if error.status_code in (400, 401, 403, 429):
                        checkpoint.pop("report_requested_at", None)
                        job.checkpoint = dict(checkpoint)
                        save_owned(db, job, token)
                    raise
            checkpoint["report_id"] = report_id
            job.checkpoint, job.stage, job.message = dict(checkpoint), "report_poll", "Amazon 报表生成中"
            finish_step(db, job, token, delay=60)
            return
        if job.stage == "report_poll":
            report = await gateway.report(auth, checkpoint["report_id"])
            status = report.get("processingStatus")
            if status in ("IN_QUEUE", "IN_PROGRESS"):
                if db_now(db) - datetime.fromisoformat(checkpoint["report_requested_at"].rstrip("Z")) > timedelta(hours=24):
                    raise TaskError("report_timeout", "Amazon 报表超过 24 小时未完成，请核对后继续")
                finish_step(db, job, token, delay=120)
                return
            
            if status != "DONE" or not report.get("reportDocumentId"):
                raise TaskError("report_not_downloadable", "Amazon 报表未成功生成，不能据此认定本月无退货")
            checkpoint["document_id"] = report["reportDocumentId"]
            job.checkpoint, job.stage = checkpoint, "report_download"
            finish_step(db, job, token)
            return
        if job.stage == "report_download":
            rows = await gateway.download(auth, checkpoint["document_id"])
            checkpoint["raw_sha256"] = storage.write(job.id, "raw.json", rows)
            counts = ingest(db, job, rows)
            job.summary, job.checkpoint, job.stage = counts, checkpoint, "market"
            job.message = "原始报告已保存，正在核对订单销售站点"
            finish_step(db, job, token)
            return
        if job.stage == "market":
            items = db.query(ReturnsItem).filter(ReturnsItem.job_id == job.id, ReturnsItem.status.in_(["unverified", "market_single"])).order_by(ReturnsItem.id).limit(200).all()
            if not items:
                job.data_complete, job.stage, job.message = True, "analyze", "数据已完整核对，正在逐条分析"
                finish_step(db, job, token)
                return
            single = items[0].status == "market_single"
            ids = list(dict.fromkeys(x.raw["order-id"] for x in items))[:1 if single else 50]
            db.commit()
            verified = await gateway.markets(auth, ids, single=single)
            
            all_items = db.query(ReturnsItem).filter(ReturnsItem.job_id == job.id, ReturnsItem.status.in_(["unverified", "market_single"]), ReturnsItem.raw["order-id"].as_string().in_(ids)).all()
            for item in all_items:
                order_id = item.raw["order-id"]
                if order_id not in ids:
                    continue
                market = verified.get(order_id)
                item.marketplace = market
                item.status = ("pending" if market == params["marketplace_id"] else "excluded") if market else "market_single"
            job.message = "已核对一批订单销售站点，进度已保存"
            finish_step(db, job, token, delay=60)
            return
    if job.stage == "analyze":
        pending = db.query(ReturnsItem).filter_by(job_id=job.id, status="pending").order_by(ReturnsItem.id).limit(100).all()
        if not pending:
            job.stage = "build"
            finish_step(db, job, token)
            return
        batch = []
        for item in pending:
            row = record(item)
            if not _has_comment(row.customer_comment):
                item.result, item.status = fallback(row), "rule"
            elif item.attempts >= MAX_ROW_ATTEMPTS:
                item.result, item.status = fallback(row, pending=True), "review"
                item.problem = "自动尝试次数已用完，保留原文待人工确认"
            else:
                batch.append(item)
        if not batch:
            finish_step(db, job, token)
            return
        attempt = max(x.attempts for x in batch[:5])
        batch = batch[:(5 if attempt == 0 else 2 if attempt == 1 else 1)]
        rows = [record(x) for x in batch]
        inputs = [_model_input(x) for x in rows]
        for item in batch:
            item.attempts += 1
        save_owned(db, job, token)  
        try:
            answer = await gateway.analyze(params, inputs)
        except TaskError as error:
            if error.code in ("quota", "configuration"):
                for item in batch:
                    item.attempts -= 1  
                save_owned(db, job, token)
                raise
            if error.code != "model_output":
                raise
            answer = {}
        candidates = answer.get("rows", []) if isinstance(answer, dict) else []
        if not isinstance(candidates, list):
            candidates = []
        for item, row, sent in zip(batch, rows, inputs, strict=True):
            matches = [x for x in candidates if isinstance(x, dict) and type(x.get("row_id")) is int and x["row_id"] == row.row_id]
            try:
                if len(matches) != 1:
                    raise ValueError("missing or duplicate row")
                result = _validated_rows({"rows": matches}, [row], [sent], {row.row_id: row.row_id})[0]
                item.result, item.status, item.problem = {**result, "analysis_status": "ai"}, "done", None
            except ValueError:
                item.problem = "模型结果未通过结构、行号或原文证据校验"
                if item.attempts >= MAX_ROW_ATTEMPTS:
                    item.result, item.status = fallback(row, pending=True), "review"
        job.message = "本批合格记录已保存；只重试未完成记录"
        finish_step(db, job, token, delay=60)
        return
    if job.stage == "build":
        items = db.query(ReturnsItem).filter(ReturnsItem.job_id == job.id, ReturnsItem.status != "excluded").order_by(ReturnsItem.id).all()
        if not job.data_complete or any(x.status not in ("done", "rule", "review") for x in items):
            raise TaskError("incomplete", "记录覆盖尚不完整，不能生成报告")
        from .product_names import resolve_names
        names = await resolve_names(db, job, gateway, items)
        if names is None:
            return
        checkpoint = copy.deepcopy(job.checkpoint)
        details = [{**x.result,
                    "product_name_cn": names[x.raw["asin"]]["name"] or "中文品名待补全",
                    "product_name_original": names[x.raw["asin"]]["original"]} for x in items]
        result = _summarize(details, params["model"])
        review = sum(x.status == "review" for x in items)
        result["summary"].update(job.summary or {})
        result["summary"].update(ai_done=sum(x.status == "done" for x in items), rule_done=sum(x.status == "rule" for x in items), review=review, review_units=sum(x.raw["quantity"] for x in items if x.status == "review"), excluded=db.query(ReturnsItem).filter_by(job_id=job.id, status="excluded").count(), untranslated_products=sum(not entry["name"] for entry in names.values()))
        result.update(shop=job.shop, month=job.month, data_complete=True, ai_complete=not review, rules_version=params["rules_version"], prompt_sha256=params["prompt_sha256"])
        checkpoint["report_sha256"] = storage.write(job.id, "report.json", result)
        job.checkpoint, job.summary, job.status = checkpoint, result["summary"], "partial" if review else "ready" if items else "no_data"
        job.message = f"报告已生成；{review} 条待人工确认" if review else "报告已生成，等待查阅" if items else "有效报告核对后，本月本站无退货"
        settings = db.get(ReturnsSetting, 1)
        if settings and settings.send_enabled and not review and items:
            job.stage, job.status, job.next_run_at = "delivery", "queued", db_now(db)
        save_owned(db, job, token)
        return
    raise TaskError("stage", "任务阶段无法识别，请联系管理员")


def card_for(job, result, portal_url):
    from urllib.parse import urlsplit
    from .cards import build_returns_analysis_card, returns_card_content
    from .periods import SITES
    title = f"{job.shop} {job.month} 月度退货分析"
    partial = bool(result["summary"].get("review"))
    summary = f"退货 {result['summary']['units']} 件 / {result['summary']['records']} 条记录"
    if partial:
        summary += f"；{result['summary']['review']} 条待人工确认（部分分析）"
    link = portal_url + "/#/amz-returns/index?job=" + job.id
    if not urlsplit(portal_url).hostname or urlsplit(portal_url).scheme != "https" or urlsplit(portal_url).username:
        raise TaskError("configuration", "请配置 HTTPS 门户地址，以便从消息查看完整报告")
    try:
        card = build_returns_analysis_card(title=title, summary=summary, intro=result["method"], category_text="；".join(f"{k} {v}件" for k, v in result["summary"]["primary_categories"].items()), priority="部分分析，待人工确认" if partial else "请核对原始证据后采取措施", footer="完整报告：" + link, products=result["products"], amazon_domain=SITES[job.shop.rsplit("-", 1)[1]][3])
        returns_card_content(card)
        
        from .cards import validate_returns_message
        validate_returns_message({"receive_id": "x" * 128, "msg_type": "interactive", "content": json.dumps(card, ensure_ascii=False), "uuid": "x" * 36})
        return card
    except ValueError:
        return {"schema": "2.0", "header": {"title": {"tag": "plain_text", "content": title}}, "body": {"elements": [{"tag": "markdown", "content": summary + "\n" + result["method"] + "\n[查看全部商品和逐条证据](" + link + ")"}]}}


async def deliver(db, job, gateway, storage):
    token = job.lease_token
    settings = db.get(ReturnsSetting, 1)
    if not settings or not settings.send_enabled:
        raise TaskError("send_disabled", "发送总开关关闭，报告已保留")
    if not job.data_complete or not job.checkpoint.get("report_sha256"):
        raise TaskError("incomplete", "数据不完整，不能发送")
    if job.summary.get("review") and not job.checkpoint.get("allow_partial_send"):
        raise TaskError("partial", "部分分析需要管理员单独确认后发送")
    delivery = db.query(ReturnsDelivery).filter_by(job_id=job.id).one_or_none()
    
    
    if delivery and not (delivery.origin == "portal" and delivery.status == "sending"
                         and delivery.receipt.get("recipients") and delivery.recipient == job.route):
        raise TaskError("duplicate_delivery", "该任务已有发送或未确认的历史记录，已阻止重复发送")
    if previous_delivery(db, job, exclude_id=delivery.id if delivery else None):
        raise TaskError("duplicate_delivery", "该店铺期间已有发送或未确认的历史记录，已阻止重复发送")
    db.commit()
    route, _ = resolve_route(db, gateway, job.shop)
    targets = route.get("recipients")
    if "recipients" in route and (not targets or any(not p.get("user_id") or not p.get("person") for p in targets)
                                  or len({p["user_id"] for p in targets}) != len(targets)):
        raise TaskError("recipient", "数字化收件人未全部匹配唯一有效账号，请核对收件人配置")
    if route != job.route:
        
        
        old = job.route
        old_targets = old.get("recipients", [])
        
        
        same_targets = (not old_targets or
                        (len(old_targets) == len(targets or []) and
                         all(a["person"] == b["person"] and (not a["user_id"] or a["user_id"] == b["user_id"])
                             for a, b in zip(old_targets, targets or []))))
        if not (delivery is None and old.get("person") == route.get("person") == "数字化"
                and not old.get("user_id") and same_targets and targets
                and all(old.get(k) and old[k] == route.get(k) for k in ("shop", "marketplace_id", "seller_id"))):
            raise TaskError("recipient_changed", "收件人或授权发生变化，请核对原报告收件人，不能直接发送")
        job.route = route
        save_owned(db, job, token)
    db.commit()
    result = storage.read(job.id, "report.json", job.checkpoint["report_sha256"])
    card = card_for(job, result, gateway.settings.portal_url)
    request_uuid = str(uuid.uuid5(uuid.NAMESPACE_URL, "portal-amz-returns:" + job.id))
    if targets:
        journals = copy.deepcopy(delivery.receipt["recipients"]) if delivery else [
            {**p, "uuid": str(uuid.uuid5(uuid.UUID(request_uuid), p["user_id"])), "status": "pending"}
            for p in targets
        ]
        if ([(p["user_id"], p["person"]) for p in journals] != [(p["user_id"], p["person"]) for p in targets]
                or any(p["status"] not in ("sent", "pending") or
                       (p["status"] == "sent" and not p.get("message_id")) for p in journals)):
            raise TaskError("duplicate_delivery", "收件人回执状态不明确，请核对飞书，系统不会重发")
        target = next((p for p in journals if p["status"] == "pending"), None)
        if not target:
            raise TaskError("duplicate_delivery", "所有收件人均有回执，已阻止重复发送")
        prepared = await gateway.prepare_send({**route, **target}, card, target["uuid"])
        target["status"] = "sending"
    else:
        journals = target = None
        prepared = await gateway.prepare_send(route, card, request_uuid)
    
    db.expire_all()
    settings = db.get(ReturnsSetting, 1, with_for_update=True)
    if not settings or not settings.send_enabled:
        raise TaskError("send_disabled", "发送总开关已关闭，消息尚未发送")
    if targets and [p["person"] for p in targets] != configured_names(settings):
        raise TaskError("recipient_changed", "数字化收件人配置已变化，本次未继续发送")
    if delivery is None:
        delivery = ReturnsDelivery(id=uuid.uuid4().hex, job_id=job.id, shop=job.shop, start=job.month + "-01", end=(datetime.fromisoformat(job.params["end_exclusive"]).date()-timedelta(days=1)).isoformat(), status="sending", recipient=route, request_uuid=request_uuid)
        db.add(delivery)
    if journals:
        delivery.receipt = {"recipients": copy.deepcopy(journals)}
    job.stage, job.message = "sending", "发送中；若连接中断需人工核对，系统不会重发"
    save_owned(db, job, token)
    try:
        receipt = await gateway.send(prepared)
    except Exception:
        mark_delivery_unknown(job, delivery)
        save_owned(db, job, token)
        return
    if journals:
        target.update({**receipt, "status": "sent", "readback_verified": False})
        delivery.receipt = {"recipients": copy.deepcopy(journals)}
    else:
        delivery.receipt = {**receipt, "readback_verified": False}
    delivery.message_id = receipt["message_id"]
    if journals and any(p["status"] == "pending" for p in journals):
        job.stage, job.message = "delivery", f"已发送给{target['person']}，等待发送给其余收件人"
        finish_step(db, job, token)
    else:
        delivery.status = "sent"
        job.status, job.message = "sent", "飞书已返回成功回执"
        save_owned(db, job, token)
    
    try:
        verified = await gateway.verify(prepared, receipt)
        if journals:
            target["readback_verified"] = verified
            delivery.receipt = {"recipients": journals}
            if delivery.status == "sent":
                checked = sum(bool(p.get("readback_verified")) for p in journals)
                job.message = f"飞书已发送给 {len(journals)} 人，回读核验 {checked}/{len(journals)} 人"
        else:
            delivery.receipt = {**delivery.receipt, "readback_verified": verified}
            job.message = "飞书已发送并回读核验成功" if verified else "飞书已返回成功回执；回读未确认，不会重复发送"
        save_owned(db, job, token)
    except Exception:
        db.rollback()
        logging.getLogger(__name__).warning("event=amz_returns.readback_failed job_id=%s", job.id)


def mark_delivery_unknown(job, delivery):
    name = ""
    if delivery is not None:
        journal = copy.deepcopy(delivery.receipt or {})
        for person in journal.get("recipients", []):
            if person["status"] == "sending":
                person["status"] = "unknown"
                name = person["person"]
        delivery.status, delivery.receipt = "unknown", journal
    job.status, job.error_code = "delivery_unknown", "delivery_unknown"
    job.message = f"{name}发送结果未知，请人工核对飞书；系统不会重发"


async def run_one(db, gateway, storage):
    job = claim(db)
    if not job:
        return {"processed": 0}
    job_id, token = job.id, job.lease_token
    try:
        await step(db, job, gateway, storage)
    except LostLease:
        return {"processed": 0, "lost_lease": True}
    except Exception as error:
        logging.getLogger(__name__).warning("event=amz_returns.phase_failed job_id=%s error_type=%s", job_id, type(error).__name__)
        db.rollback()
        job = db.get(ReturnsJob, job_id)
        if job.stage == "sending":
            
            delivery = db.query(ReturnsDelivery).filter_by(job_id=job_id).first()
            mark_delivery_unknown(job, delivery)
        else:
            if isinstance(error, TaskError):
                code, message, delay = error.code, str(error), error.retry_seconds
            elif isinstance(error, SpApiRequestError):
                code, message = "amazon", "Amazon 请求失败，进度已保留"
                delay = 120 if error.status_code is None or error.status_code == 429 or error.status_code >= 500 else None
            elif isinstance(error, httpx.HTTPError):
                code, message, delay = "network", "连接中断或超时，进度已保存，稍后自动继续", 120
            elif isinstance(error, (LwaTemporaryError, ReportDownloadUnavailable)):
                code, message, delay = "amazon_network", "Amazon 授权服务或下载暂时不可用，稍后自动继续", 120
            elif isinstance(error, LwaAuthorizationError):
                code, message, delay = "authorization", "Amazon 授权失败，请检查凭据后继续", None
            elif isinstance(error, ReportProcessingError):
                code, message, delay = "report", "报表格式或下载异常，请核对 Amazon 报告", None
            else:
                code, message, delay = "internal", "处理异常，已有进度保留，请管理员核对后继续", None
            now = db_now(db)
            job.failures += 1
            job.failure_since = job.failure_since or now
            elapsed = now - job.failure_since
            if delay and (elapsed > timedelta(days=7 if code == "quota" else 1) or job.failures >= (168 if code == "quota" else 30)):
                delay = None
            job.error_code, job.message = code, message
            job.status = "waiting" if delay else "paused"
            job.next_run_at = now + timedelta(seconds=delay or 0)
        try:
            save_owned(db, job, token)
        except LostLease:
            return {"processed": 0, "lost_lease": True}
    return {"processed": 1, "job_id": job_id, "status": job.status}
