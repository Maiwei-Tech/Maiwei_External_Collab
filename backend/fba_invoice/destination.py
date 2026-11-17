"""按店铺和正式货件号读取 Amazon 收货地；仅 GET，不创建或修改货件。"""
from __future__ import annotations

import json
import logging
from collections.abc import Mapping

from sqlalchemy import text

from fba_inbound.shop_auth import build_client

log = logging.getLogger(__name__)


def _json(value, default):
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return default
    return value if value is not None else default


def warehouse_row(address, warehouse_code):
    """适配既有模板地址行；整段取自 Amazon，不把旧表城市/邮编拼进新地址。"""
    if not isinstance(address, Mapping) or not warehouse_code:
        return None
    required = ("name", "addressLine1", "city", "postalCode", "countryCode")
    if not all(isinstance(address.get(k), str) and address[k].strip() for k in required):
        return None
    return [warehouse_code, address["name"], address["addressLine1"], address.get("addressLine2") or "",
            address.get("districtOrCounty") or "", address["city"], address.get("stateOrProvinceCode") or "",
            address["postalCode"], address["countryCode"]]


def resolve_destination(engine, shop_name, fba_code, *, run_id=None, client=None, run=None):
    """优先查本票的 getShipment；没有关联/查询失败时仍允许原发票流程兜底。

    独立发票页没有 run_id 时，也按店铺 + 正式货件号找门户记录。
    proposal 中是 Amazon 内部 shipmentId，必须再核对返回的 shipmentConfirmationId。
    不按仓库名、审批号或列表第一条猜配；拆仓的缓存仓代码也按正式货件号下标取。
    """
    if not shop_name or not fba_code:
        return {}
    fallback = {}
    try:
        if run is not None:
            candidates = [run]
        else:
            with engine.connect() as conn:
                candidates = conn.execute(text("""
                    SELECT id, shop_name, inbound_plan_id, proposal,
                           shipment_confirmation_ids, destination_warehouse_ids
                    FROM fba_shipment_run
                    WHERE shop_name = :shop AND
                          (id = :run_id OR INSTR(shipment_confirmation_ids, :code) > 0)
                    ORDER BY CASE WHEN id = :run_id THEN 0 ELSE 1 END, id DESC LIMIT 5
                """), {"shop": shop_name, "run_id": run_id,
                       "code": json.dumps(str(fba_code))}).mappings().all()
        checked = set()
        for candidate in candidates:
            if candidate.get("shop_name") != shop_name:
                continue
            codes = _json(candidate.get("shipment_confirmation_ids"), [])
            if not isinstance(codes, list) or fba_code not in codes:
                continue
            warehouses = _json(candidate.get("destination_warehouse_ids"), [])
            index = codes.index(fba_code)
            if not fallback and isinstance(warehouses, list) and len(warehouses) == len(codes):
                fallback = {"warehouse_code": warehouses[index]}
            proposal = _json(candidate.get("proposal"), {})
            if not isinstance(proposal, Mapping):
                continue
            plan_id = candidate.get("inbound_plan_id") or proposal.get("inbound_plan_id")
            for shipment in proposal.get("shipments", []):
                shipment_id = shipment.get("shipment_id") if isinstance(shipment, Mapping) else None
                if not plan_id or not shipment_id or (plan_id, shipment_id) in checked:
                    continue
                checked.add((plan_id, shipment_id))
                if client is None:
                    client, _ = build_client(engine, shop_name)
                detail = client.get_shipment(plan_id, shipment_id)
                if detail.get("shipmentConfirmationId") != fba_code:
                    continue
                destination = detail.get("destination") or {}
                code = destination.get("warehouseId")
                
                if not isinstance(code, str) or not code.strip():
                    return fallback
                result = {"warehouse_code": code}
                address = destination.get("address")
                if warehouse_row(address, code) is not None:
                    result["destination_address"] = dict(address)
                else:
                    log.info("invoice.destination.address_unavailable shop=%s shipment=%s warehouse=%s",
                             shop_name, fba_code, code)
                return result
    except Exception as error:  
        log.warning("invoice.destination.lookup_failed shop=%s shipment=%s error_type=%s",
                    shop_name, fba_code, type(error).__name__)
    return fallback
