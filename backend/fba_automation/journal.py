"""记录 Amazon 写请求和异步结果，恢复沿用已核实结果或轮询原 operationId。"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from fba_inbound import runs
from fba_inbound.errors import amazon_messages_from_details, human_fba_error, product_restriction_problems

from . import jobs
from .diagnostics import diagnostic
from .errors import AutomationError
from .tables import steps

_WRITES = {
    "create_inbound_plan", "set_prep_details", "generate_packing_options",
    "confirm_packing_option", "set_packing_information", "generate_placement_options",
    "generate_transportation_options", "generate_delivery_window_options",
    "confirm_placement_option", "confirm_delivery_window_option", "confirm_transportation_options",
}


def _request_hash(name, args, kwargs):
    return hashlib.sha256(json.dumps(
        [name, args, kwargs], sort_keys=True, default=str, ensure_ascii=False,
    ).encode()).hexdigest()


class JournalClient:
    def __init__(self, client, engine, job, owner):
        self.client, self.engine, self.job, self.owner = client, engine, job, owner

    def check(self):
        jobs.assert_lease(self.engine, self.job["id"], self.job["version"], self.owner)

    def operation_is_reconciled(self, response):
        """仅放行本任务已逐项核对的创建结果；不伪造 Amazon 操作号。"""
        self.check()
        return bool(response.get("reconciledCreate") and any(
            s["step_key"].startswith("create_inbound_plan:") and s["state"] == "SUCCEEDED"
            and s["response"] == response for s in jobs.all_steps(self.engine, self.job["id"])))

    def __getattr__(self, name):
        call = getattr(self.client, name)

        def invoke(*args, **kwargs):
            self.check()
            if name not in _WRITES:
                response = call(*args, **kwargs)
                if name == "get_operation_status":
                    self._operation(args[0], response)
                elif name == "get_shipment" and response.get("shipmentConfirmationId"):
                    self._shipment(response)
                return response
            
            if name == "create_inbound_plan":
                identity = []
            elif name == "set_prep_details":
                identity = [args[0], sorted(d["msku"] for d in args[1])]
            elif name == "generate_transportation_options":
                identity = [args[0], args[1].get("placementOptionId")]
            elif name in {"generate_delivery_window_options", "confirm_delivery_window_option"}:
                identity = list(args[:2])
            else:
                identity = list(args[:1])
            key = name + ":" + hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
            old = jobs.latest_step(self.engine, self.job["id"], key)
            transport_start = previous_transport_hash = None
            if name == "generate_transportation_options":
                
                
                fresh = jobs.get(self.engine, self.job["id"])
                saved = fresh["inputs"].get("transportStarts", {}).get(key)
                args = (args[0], deepcopy(args[1]), *args[2:])
                configurations = args[1]["shipmentTransportationConfigurations"]
                if saved:
                    for configuration in configurations:
                        configuration["readyToShipWindow"]["start"] = saved
                previous_transport_hash = _request_hash(name, args, kwargs)
                if old and old["request_hash"] != previous_transport_hash:
                    raise AutomationError("STEP_INPUT_CHANGED", "恢复输入与原操作不一致，停止执行", unknown=True)
                if not old or old["state"] == "FAILED":
                    moment = max(
                        datetime.now(timezone.utc) + timedelta(hours=1),
                        *(datetime.fromisoformat(c["readyToShipWindow"]["start"].replace("Z", "+00:00"))
                          for c in configurations),
                    )
                    transport_start = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
                    for configuration in configurations:
                        configuration["readyToShipWindow"]["start"] = transport_start
            request_hash = _request_hash(name, args, kwargs)
            if old and old["request_hash"] == request_hash and old["state"] == "SUBMITTED" and old["response"]:
                return old["response"]
            from .create_recovery import evidence
            step, reused = jobs.begin_step(
                self.engine, self.job, self.owner, key, request_hash,
                transport_start=transport_start, previous_transport_hash=previous_transport_hash,
                create_evidence=(evidence(args[0])
                                 if name == "create_inbound_plan" and
                                 all(k in args[0] for k in ("name", "destinationMarketplaces", "sourceAddress", "items")) else None),
            )
            if reused:
                return step["response"]
            fresh = jobs.get(self.engine, self.job["id"])
            jobs.patch(self.engine, self.job["id"], version=self.job["version"], owner=self.owner,
                       inputs={**fresh["inputs"], "amazonStarted": True})
            self.check()
            try:
                response = call(*args, **kwargs)
            except Exception as error:
                status = getattr(error, "status_code", None)
                rejected = status in {400, 401, 403, 404, 409, 422, 429}
                details = getattr(error, "details", None)
                problems = product_restriction_problems(details.get("errors") if isinstance(details, dict) else None)
                jobs.finish_step(self.engine, self.job, self.owner, step["id"],
                                 "FAILED" if rejected else "UNKNOWN",
                                 {"productProblems": problems} if rejected and problems else None)
                message = human_fba_error(error, operation=getattr(error, "fba_operation", None)) if rejected else "Amazon 写请求结果不明，请先核实"
                from fba_inbound.inbound_client import FbaNetworkError
                if not rejected and isinstance(error, FbaNetworkError):
                    message = (f"向 Amazon 发送写请求时发生{error.network_reason or '网络异常'}，未取得确定结果。"
                               "为防止重复创建已暂停，请先在任务详情核实原请求。")
                if rejected and any("provided address is invalid" in value.lower() for value in
                                    amazon_messages_from_details(getattr(error, "details", None))):
                    message += "当前自动任务重试会继续使用已保存的地址；如需换址，请在门户按人工接管流程处理。"
                raise AutomationError("AMAZON_REJECTED" if rejected else "AMAZON_WRITE_UNKNOWN",
                                      message, unknown=not rejected,
                                      context={"diagnostic": diagnostic(error)}) from None
            
            result = {k: response[k] for k in ("operationId", "inboundPlanId") if response.get(k)}
            operation = result.get("operationId")
            jobs.finish_step(self.engine, self.job, self.owner, step["id"],
                             "SUBMITTED" if operation else "UNKNOWN", result, operation)
            if result.get("inboundPlanId"):
                fresh = jobs.get(self.engine, self.job["id"])
                jobs.patch(self.engine, self.job["id"], version=self.job["version"], owner=self.owner,
                           inputs={**fresh["inputs"], "inboundPlanId": result["inboundPlanId"]})
                runs.update(self.engine, fresh["run_id"], attempt=fresh["inputs"]["runAttempt"],
                            inbound_plan_id=result["inboundPlanId"])
            if not operation:
                raise AutomationError("AMAZON_RESPONSE_INVALID", "Amazon 写请求未返回操作号，需要核实", unknown=True)
            return result
        return invoke

    def _operation(self, operation_id, response):
        status = response.get("operationStatus")
        state = {"SUCCESS": "SUCCEEDED", "FAILED": "FAILED", "CANCELLED": "FAILED"}.get(status)
        
        if state == "FAILED" and response.get("operation") == "generateTransportationOptions":
            from fba_inbound.workflow import _is_missing_pallet_warning
            problems = response.get("operationProblems") or []
            if problems and all(p.get("severity", "").upper() == "WARNING"
                                and _is_missing_pallet_warning(p.get("message")) for p in problems):
                state = "SUCCEEDED"
        if state:
            self.check()
            with self.engine.begin() as conn:
                condition = (
                    steps.c.job_id == self.job["id"], steps.c.operation_id == operation_id,
                )
                values = {"state": state, "updated_at": jobs.db_now(conn)}
                problems = product_restriction_problems(response.get("operationProblems")) if state == "FAILED" else []
                if problems:
                    recorded = conn.execute(select(steps.c.id, steps.c.response).where(*condition)).mappings().all()
                    for step in recorded:
                        conn.execute(update(steps).where(*condition, steps.c.id == step["id"]).values(
                            **values, response={**(step["response"] or {}), "productProblems": problems},
                        ))
                else:
                    conn.execute(update(steps).where(*condition).values(**values))
            if state == "SUCCEEDED":
                with self.engine.connect() as conn:
                    key = conn.execute(select(steps.c.step_key).where(
                        steps.c.job_id == self.job["id"], steps.c.operation_id == operation_id,
                    )).scalar()
                if key and key.startswith("confirm_placement_option:"):
                    fresh = jobs.get(self.engine, self.job["id"])
                    jobs.patch(self.engine, self.job["id"], version=self.job["version"], owner=self.owner,
                               inputs={**fresh["inputs"], "placementConfirmed": True})
                    from fba_inbound.workflow import proposal_from_json
                    proposal = proposal_from_json(fresh["inputs"].get("proposal"))
                    for shipment in proposal.shipments if proposal else ():
                        self.check()
                        try:
                            detail = self.client.get_shipment(proposal.inbound_plan_id, shipment.shipment_id)
                        except Exception:
                            continue  
                        if detail.get("shipmentConfirmationId"):
                            self._shipment(detail)

    def _shipment(self, detail):
        from fba_inbound.workflow import destination_warehouse
        fresh = jobs.get(self.engine, self.job["id"])
        codes = list(fresh["artifacts"].get("shipments", []))
        warehouses = list(fresh["artifacts"].get("warehouses", []))
        code, warehouse = detail["shipmentConfirmationId"], destination_warehouse(detail)
        if code not in codes:
            codes.append(code)
        if warehouse and warehouse not in warehouses:
            warehouses.append(warehouse)
        artifacts = {**fresh["artifacts"], "shipments": codes, "warehouses": warehouses}
        if detail.get("amazonReferenceId"):
            artifacts["referenceId"] = detail["amazonReferenceId"]
        jobs.patch(self.engine, self.job["id"], version=self.job["version"], owner=self.owner,
                   artifacts=artifacts)
        runs.update(self.engine, fresh["run_id"], attempt=fresh["inputs"]["runAttempt"],
                    shipment_confirmation_ids=codes, destination_warehouse_ids=warehouses)
