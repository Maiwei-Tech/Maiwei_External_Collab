"""Finite, user-triggered purchase operations with durable at-most-once claims."""
import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timedelta

from fastapi import HTTPException
from logistics_query import service as logistics
from stock_check.core.stock_trace import CARRIER_GROUPS, company_key
from .purchase_action_models import PurchaseAction, PurchaseActionGuard, PurchaseTraceCache
from .purchase_tracking import CST, query_trace, trace_failure

MAX_TRACKS = 20
PLAN_PATH = "/erp/sc/routing/data/local_inventory/createPurchasePlan"
WAREHOUSE_PATH = "/erp/sc/data/local_inventory/warehouse"


def now():
    return datetime.now(CST).replace(tzinfo=None)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def guard(db):
    row = db.query(PurchaseActionGuard).filter_by(id=1).with_for_update().one_or_none()
    if row is None:
        raise HTTPException(503, "采购操作存储尚未初始化，请完成部署迁移")
    return row


def trace_config():
    token = os.getenv("PURCHASE_EXPRESS_APISPACE_TOKEN") or os.getenv("APISPACE_TOKEN") or ""
    try:
        limit = max(0, int(os.getenv("PURCHASE_TRACE_DAILY_LIMIT", "0")))
        extra = json.loads(os.getenv("PURCHASE_TRACE_CARRIERS", "{}"))
    except (ValueError, TypeError):
        raise HTTPException(503, "采购物流查询配置有误")
    
    
    groups = CARRIER_GROUPS
    carriers = {code: code for code in groups}
    for code, names in groups.items():
        for name in names:
            carriers[name] = code
            carriers[f"{name}({code})"] = code
            carriers[f"{name}（{code}）"] = code
    if not isinstance(extra, dict) or any(not isinstance(v, str) or not v.strip() for v in extra.values()):
        raise HTTPException(503, "采购物流承运商配置有误")
    carriers.update(extra)
    return token, limit, carriers


def reusable(cache, at):
    return logistics.reusable(cache, at)


def trace_carrier(company, carriers):
    configured = {company_key(k): v.strip().upper() for k, v in carriers.items()}
    return configured.get(company_key(company), '')


def trace_key(carrier, tracking):
    
    
    return digest([company_key(carrier), str(tracking or '').strip().upper()])


def cached_result(cache, db=None):
    result = logistics.cached_result(cache)
    if db is not None and cache.status == 'unavailable' and not cache.last_error and cache.action_id:
        original = db.get(PurchaseAction, cache.action_id)
        if original:
            for index, track in enumerate(original.payload.get('tracks', [])):
                if track.get('key') == cache.key:
                    saved = original.result.get(str(index), {})
                    
                    from .purchase_tracking import ERROR_MESSAGES
                    if saved.get('error_kind') in ERROR_MESSAGES:
                        result.update(trace_failure(saved['error_kind'], http_status=saved.get('http_status'),
                                                    provider_code=saved.get('provider_code')))
                    break
    return result


def serialize(action):
    result = action.result
    if action.kind == "trace" and isinstance(result, dict):
        result = {
            key: ({
                **value,
                **trace_failure(
                    'quota', http_status=416,
                    provider_code=value.get('provider_code')),
            } if isinstance(value, dict)
              and value.get('http_status') == 416
              and value.get('error_kind') == 'http_error'
              else value)
            for key, value in result.items()
        }
    return {"id": action.id, "kind": action.kind, "status": action.status,
            "payload": action.payload, "result": result,
            "created_at": action.created_at.isoformat(sep=" ")}


def prepare(db, user_id, identity, kind, payload, *, prepared_at=None):
    guard(db)
    at = now()
    
    fingerprint_body = ({"request": payload["request"], "items": payload["items"]}
                        if payload.get("plan_batch") else payload["request"] if kind == "plan" else payload)
    fingerprint = digest([kind, identity, fingerprint_body])
    if kind == "plan":
        unresolved = unresolved_plan(db, user_id, identity, payload)
        if unresolved is not None:
            if unresolved.owner_id != user_id or unresolved.fingerprint != fingerprint:
                raise HTTPException(409, "该SKU有待核验采购计划，请先核实原操作" + ("：" + unresolved.id if unresolved.owner_id == user_id else ""))
            db.commit()
            return unresolved
    existing = db.query(PurchaseAction).filter_by(
        owner_id=user_id, kind=kind, fingerprint=fingerprint).order_by(PurchaseAction.created_at.desc()).first()
    if existing and existing.status != "failed" and (existing.status in ("running", "unknown") or
                     at - existing.created_at < timedelta(minutes=10)):
        db.commit()
        return existing
    action = PurchaseAction(id=str(uuid.uuid4()), owner_id=user_id, kind=kind,
        fingerprint=fingerprint, identity=identity, payload=payload, status="prepared",
        result={}, created_at=min(prepared_at, at) if prepared_at is not None else at, updated_at=at)
    db.add(action)
    db.commit()
    return action


def unresolved_plan(db, user_id, identity, payload, exclude_id=None):
    """Protect unresolved Offer scopes across accounts; catalogue SKUs are global."""
    def keys(source, body):
        targets = source.get("targets", [source])
        return {(str(row.get("sid") or "").strip(), str(row.get("local_sku") or row.get("sku") or "").strip().lower())
                for row in targets + body["request"]["data"]}
    wanted = keys(identity, payload)
    wanted_catalog = identity.get("source_kind") == "catalog"
    wanted_skus = {sku for _, sku in wanted}
    query = db.query(PurchaseAction).filter(
        PurchaseAction.kind == "plan",
        PurchaseAction.status.in_(("checking", "running", "unknown")))
    if exclude_id is not None:
        query = query.filter(PurchaseAction.id != exclude_id)
    for action in query.order_by(PurchaseAction.created_at.desc()).all():
        existing = keys(action.identity, action.payload)
        if ((wanted_catalog or action.identity.get("source_kind") == "catalog")
                and wanted_skus & {sku for _, sku in existing}) or wanted & existing:
            return action
    return None


def authorized_action(db, action_id, user_id):
    action = db.query(PurchaseAction).filter_by(id=action_id, owner_id=user_id).one_or_none()
    if action is None:
        raise HTTPException(404, "查询批次或采购操作不存在")
    return action


def trace_preview(db, source, order_sns, *, fresh=False, reuse_signed_only=False, reuse_after=None):
    token, limit, carriers = trace_config()
    orders = {row["order_sn"]: row for row in source["orders"]}
    if not order_sns or len(order_sns) > 20 or not set(order_sns) <= orders.keys():
        raise HTTPException(422, "请选择当前有权采购单，每批最多20单")
    tracks = {}
    signed_traces = {}
    if reuse_signed_only:
        for order in orders.values():
            for log in order['logistics']:
                proof = log.get('trace') or {}
                if logistics.confirmed(proof):
                    company = log['company'].strip()
                    key = trace_key(trace_carrier(company, carriers) or company, log['tracking'])
                    signed_traces[key] = {**proof, 'source': 'verified_trace'}
    skipped = []
    for sn in sorted(set(order_sns)):
        for log in orders[sn]["logistics"]:
            tracking = log["tracking"].strip().upper()
            if not re.fullmatch(r"[A-Z0-9-]{6,100}", tracking):
                skipped.append({"order_sn": sn, "reason": "无有效运单号"})
                continue
            company = log["company"].strip()
            carrier = trace_carrier(company, carriers)
            key = trace_key(carrier or company, tracking)
            item = tracks.setdefault(key, {"key": key, "tracking": tracking,
                "company": company, "carrier": carrier, "order_sns": []})
            if sn not in item["order_sns"]:
                item["order_sns"].append(sn)
    if len(tracks) > MAX_TRACKS:
        raise HTTPException(422, "本批超过20个去重运单，请减少勾选采购单")
    at = now()
    from purchase_warehouse.receiving.models import WarehousePackage
    packages = db.query(WarehousePackage).filter(
        WarehousePackage.logistics_no.in_([t["tracking"] for t in tracks.values()]),
        WarehousePackage.match_status == "matched",
        WarehousePackage.status == "已签收").all() if tracks else []
    packages = {p.logistics_no: p for p in packages}
    from .purchase_trace_stock_cache import signed_results, allow_stock_fallback
    stock_signed = signed_results(list(tracks.values()), at) if reuse_signed_only and not fresh else {}
    for item in tracks.values():
        cache = db.get(PurchaseTraceCache, item["key"])
        cache_allowed = reusable(cache, at)
        item["cached"] = cached_result(cache, db) if cache_allowed else None
        if allow_stock_fallback(cache) and item['key'] in stock_signed:
            item['cached'] = stock_signed[item['key']]
        if (reuse_signed_only and (item["cached"] or {}).get('status') not in {'signed', 'running'}
                and cache is None and item["key"] in signed_traces):
            item["cached"] = signed_traces[item["key"]]
        package = packages.get(item["tracking"])
        if package and (not reuse_signed_only or (item["cached"] or {}).get('status') not in {'signed', 'running'}) and set(item["order_sns"]) <= {
            r.get("order_sn") for r in (package.matched_orders_json or []) if isinstance(r, dict)
        }:
            item["cached"] = {"status": "warehouse_received", "signed_at": None,
                "received_at": package.received_at.isoformat(sep=" "),
                "arrival_status": package.arrival_status, "source": "warehouse",
                "queried_at": at.isoformat(sep=" ")}
        item["can_query"] = bool(item["carrier"] and not item["cached"])
        if reuse_signed_only and (item['cached'] or {}).get('status') == 'running':
            item['reason'] = '该运单正在查询，请先读取原结果'
        elif reuse_signed_only and (item['cached'] or {}).get('status') == 'unavailable':
            item['reason'] = '该运单最近查询失败，请先读取结果；短期内不自动重复查询'
        if not item["carrier"]:
            item["reason"] = "承运商代码待配置，不自动识别或额外扣次数"
    query_count = sum(int(t["can_query"]) for t in tracks.values())
    return {"tracks": list(tracks.values()), "skipped": skipped, "fresh": fresh,
            "query_count": query_count, "enabled": bool(token and limit),
            "daily_limit": limit, **({"reuse_signed_only": True} if reuse_signed_only else {}),
            "note": "同一承运商和运单全站共用结果：未签收两小时内复用，到期后再次查询才刷新；已签收永久复用。打开页面不请求外部物流。签收不代表当前可发数量。"}


def execute_trace(db, action, index, live_preview, *, receiver_tel=None, verification_retry=None,
                  batch_revalidated=False):
    guard(db)
    db.refresh(action)
    if action.kind != "trace" or index < 0 or index >= len(action.payload["tracks"]):
        raise HTTPException(422, "无效运单操作")
    completed = dict(action.result)
    verification = {}
    if verification_retry is not None:
        previous = completed.get(str(index), {})
        if action.payload.get('selected_batch') is not True or action.payload.get('reuse_signed_only') is not True:
            raise HTTPException(403, '仅批量物流核查支持原运单号码纠正')
        if previous.get('verification_request_id') == verification_retry['request_id']:
            db.commit()
            return serialize(action)
        if (previous.get('status') != 'unavailable' or previous.get('error_kind') != 'phone_verification'
                or previous.get('verification_attempt', 0) != verification_retry['expected_attempt']):
            raise HTTPException(409, '仅可重查当前号码校验失败的运单，请先读取最新结果')
        use_default_phone = receiver_tel is None
        if use_default_phone:
            receiver_tel = os.getenv('PURCHASE_EXPRESS_RECEIVER_TEL') or os.getenv('EXPRESS_RECEIVER_TEL')
        if not re.fullmatch(r'(?:[0-9]{4}|1[0-9]{10})', receiver_tel or ''):
            raise HTTPException(422, '默认收件号码未配置或格式无效，请填写该运单的11位收件手机号或后四位，或联系管理员更新默认号码'
                                if use_default_phone else '请填写11位收件手机号或后四位')
        verification = {'verification_attempt': previous.get('verification_attempt', 0) + 1,
                        'verification_request_id': verification_retry['request_id']}
    elif str(index) in completed:
        db.commit()
        return serialize(action)
    
    if action.status in ("running", "unknown"):
        raise HTTPException(409, "本批次有执行中或结果待核验的请求，请查看已保存结果，勿重复提交")
    
    
    resumed_batch = (batch_revalidated and action.payload.get('selected_batch') is True
                     and action.payload.get('reuse_signed_only') is True)
    if not verification and not resumed_batch and now() - action.created_at > timedelta(minutes=30):
        raise HTTPException(409, "预览已过期，请重新预览")
    target = action.payload["tracks"][index]
    live = {t["key"]: t for t in live_preview["tracks"]}.get(target["key"])
    if not live or set(live["order_sns"]) != set(target["order_sns"]):
        raise HTTPException(409, "采购物流关联已变化，请重新预览")
    at = now()
    cache = db.get(PurchaseTraceCache, target["key"])
    if cache is not None:
        db.refresh(cache)  
    if verification and cache is not None:
        if cache.status == 'running':
            raise HTTPException(409, '该运单有执行中或结果待核验的请求，请先读取结果，勿重复提交')
        if (cache.status == 'unavailable'
                and cached_result(cache, db).get('error_kind') != 'phone_verification'):
            raise HTTPException(409, '该运单最新查询结果待核验，不能按号码校验失败重查')
    signed_only = bool(action.payload.get("reuse_signed_only"))
    if signed_only and cache is not None and cache.status == "running" and reusable(cache, at):
        raise HTTPException(409, "该运单正在查询，请稍后读取结果，勿重复提交")
    cache_allowed = reusable(cache, at)
    if verification and cache is not None and cache.status == 'unavailable':
        cache_allowed = False
    from .purchase_trace_stock_cache import allow_stock_fallback
    live_source = (live.get('cached') or {}).get('source')
    if ((live_source == 'warehouse' and (cache is None or cache.status != 'signed'))
            or (live_source == 'verified_trace' and cache is None)
            or (signed_only and live_source == 'stock_query_cache' and allow_stock_fallback(cache))):
        completed[str(index)] = live['cached']
    elif cache_allowed:
        completed[str(index)] = cached_result(cache, db)
    elif not target.get('carrier'):
        completed[str(index)] = {"status": "skipped", "source": "local", "signed_at": None}
    else:
        token, limit, _ = trace_config()
        if not token or not limit:
            raise HTTPException(503, "请先配置物流查询Token和每日请求上限")
        action.status, action.updated_at = "running", at
        if verification:
            action.result = {**completed, str(index): {'status': 'running', 'signed_at': None,
                'source': 'local', 'queried_at': at.isoformat(sep=' '), **verification}}
        action_id = action.id
        db.commit()

        def fetch():
            logistics.charge(db, limit)
            return query_trace(tracking=target["tracking"], carrier=target["carrier"], token=token,
                tel=receiver_tel or os.getenv("PURCHASE_EXPRESS_RECEIVER_TEL") or os.getenv("EXPRESS_RECEIVER_TEL"))

        try:
            from logistics_query.legacy import cached_trace
            outcome = logistics.lookup(db, target['carrier'], target['tracking'], fetch,
                action_id=action_id, retry_phone=bool(verification),
                seed=lambda: cached_trace(target['tracking'], target['carrier']))
        except HTTPException:
            db.rollback()
            guard(db)
            db.refresh(action)
            action.status, action.result = 'prepared', completed
            db.commit()
            raise
        guard(db)
        db.refresh(action)
        completed = dict(action.result)
        completed[str(index)] = outcome
    if verification:
        completed[str(index)] = {**completed[str(index)], **verification}
    action.result = completed
    action.status = "success" if len(completed) == len(action.payload["tracks"]) else "prepared"
    action.updated_at = now()
    db.commit()
    return serialize(action)


def portal_plan_remark(remark, user):
    
    name = " ".join(str(user.full_name or user.username).split())
    signature = f"（{name}）"
    note = remark.strip()
    combined = f"{note}{signature}"
    if len(combined) > 500:
        raise HTTPException(422, f"追加提交人信息后备注超过500字，请将自填备注缩短至{500 - len(signature)}字以内")
    return combined


def create_plan_body(offer, quantity, wid, expect_date, remark):
    row = {"sku": offer["local_sku"], "sid": str(offer["sid"]),
           "quantity_plan": quantity, "options": {"is_auto_fill_fnsku": 0, "is_auto_fill_store": 0}}
    if wid:
        row["wid"] = wid
    if expect_date:
        row["expect_arrive_time"] = expect_date.isoformat()
    return {"remark": remark, "data": [row]}


def execute_plan(db, action, post, *, claimed=False):
    lock = guard(db)
    db.refresh(action)
    if action.kind != "plan":
        raise HTTPException(422, "不是采购计划操作")
    if action.status != ("checking" if claimed else "prepared"):
        db.commit()
        return serialize(action)
    unresolved = unresolved_plan(db, action.owner_id, action.identity, action.payload, exclude_id=action.id)
    if unresolved is not None:
        raise HTTPException(409, "该SKU有待核验采购计划，请先核实原操作" + ("：" + unresolved.id if unresolved.owner_id == action.owner_id else ""))
    at = now()
    if at - action.created_at > timedelta(minutes=30):
        raise HTTPException(409, "采购计划预览已过期，请重新填写")
    if lock.plan_called_at and at - lock.plan_called_at < timedelta(seconds=2):
        raise HTTPException(429, "采购接口正在处理上一笔，请稍后再点击")
    lock.plan_called_at = at
    action.status, action.updated_at = "running", at
    action.result = {**action.result, "submitted_at": at.isoformat(sep=" ")}
    db.commit()
    try:
        response = post(PLAN_PATH, action.payload["request"], timeout=25)
    except Exception:
        response = None
    data = response.get("data") if isinstance(response, dict) else None
    plan_sns = data.get("plan_sn") if isinstance(data, dict) else None
    success = (isinstance(response, dict) and response.get("code") in (0, "0")
               and isinstance(plan_sns, list) and bool(plan_sns)
               and all(isinstance(sn, str) and re.fullmatch(r"PP[A-Za-z0-9-]+", sn) for sn in plan_sns))
    if action.payload.get("plan_batch"):
        success = (success and not isinstance(response.get("code"), bool) and isinstance(data.get("ppg_sn"), str)
                   and bool(re.fullmatch(r"PPG[A-Za-z0-9-]+", data["ppg_sn"]))
                   and len(set(plan_sns)) == len(action.payload["request"]["data"]))
    guard(db)
    db.refresh(action)
    if action.status == "success":
        
        return serialize(action)
    if success:
        action.status = "success"
        action.result = {**action.result, "plan_sns": plan_sns, "ppg_sn": str(data.get("ppg_sn") or ""),
                         "note": "领星待采购计划已创建；采购计划列表将在既有同步后更新。"}
    elif isinstance(response, dict) and str(response.get("code")) == "3001008" and data is None:
        
        
        action.status = "failed"
        action.result = {**action.result, "provider_code": "3001008", "rejected_before_create": True, "retry_allowed": True,
                         "note": "领星接口限流（3001008），本次未创建采购计划，请稍后重新核对后提交。"}
    else:
        
        action.status = "unknown"
        action.result = {**action.result, "note": "领星创建结果待核验，请到领星核对；不要重复创建。操作编号：" + action.id}
    action.updated_at = now()
    db.commit()
    if action.status == "failed" and action.result.get("rejected_before_create") is True:
        raise HTTPException(429, action.result["note"])
    return serialize(action)
