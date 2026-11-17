"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
import re
import time

import requests
from typing import Any, Dict, Mapping, Optional, Sequence

from listing.services.sp_api_client import SpApiError, sp_api_request

log = logging.getLogger(__name__)

_BASE = "/inbound/fba/2024-03-20"
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9._-]+$")

_MAX_ATTEMPTS = 3


class FbaInboundResponseError(RuntimeError):
    """Amazon 回了 2xx,但内容不是能用的 JSON 结构。"""


class FbaNetworkError(RuntimeError):
    """连不上 Amazon(超时 / 断连)。消息是给运营看的,不带 Python 堆栈原文。"""

    def __init__(self, message, *, reason=None, operation=None):
        super().__init__(message)
        self.network_reason = reason
        self.fba_operation = operation


def _short_reason(error: Exception) -> str:
    """把 requests 的异常压成一个短词 —— 运营不需要看 HTTPSConnectionPool(...)。"""
    name = type(error).__name__
    return {
        "ConnectTimeout": "连接超时",
        "ReadTimeout": "响应超时",
        "Timeout": "超时",
        "ConnectionError": "连接中断",
        "SSLError": "TLS 握手失败",
        "ProxyError": "代理错误",
    }.get(name, name)


def _id(value: str) -> str:
    """把要拼进 URL 路径的标识符挡一道 —— 防路径注入。"""
    if not isinstance(value, str) or not _SAFE_IDENTIFIER.fullmatch(value):
        raise ValueError("identifier contains unsafe characters")
    return value


def _plan(inbound_plan_id: str) -> str:
    return f"{_BASE}/inboundPlans/{_id(inbound_plan_id)}"


def _shipment(inbound_plan_id: str, shipment_id: str) -> str:
    return f"{_plan(inbound_plan_id)}/shipments/{_id(shipment_id)}"


class FbaInboundClient:
    """一个店铺一个实例 —— refresh_token / marketplace / region 都绑定到该店铺。"""

    def __init__(
        self,
        *,
        refresh_token: str,
        marketplace_id: str,
        region: Optional[str] = None,
        sleep=time.sleep,
    ) -> None:
        self._refresh_token = refresh_token
        self._marketplace_id = marketplace_id
        self._region = region
        self._sleep = sleep

    

    def create_inbound_plan(self, body: Mapping[str, Any]) -> Dict[str, Any]:
        return self._request(
            "POST", f"{_BASE}/inboundPlans", "createInboundPlan", body=dict(body)
        )

    def list_inbound_plans(self, *, max_pages: int = 5, status: Optional[str] = None) -> Dict[str, Any]:
        """读最近的入仓计划,只为拿它们上面挂的发货地址。

        ★ Amazon 没有发货地址簿接口,历史计划的 `sourceAddress` 是唯一能读到
          「这家店发过货的地址」的地方。
        ★ `sortBy=LAST_UPDATED_TIME` + `sortOrder=DESC` 是**载荷参数,不是装饰**:
          `addresses.collect_source_addresses()` 靠「第一次出现 = 最近一次使用」
          来定默认地址,删了或改了这两个参数,默认选中的地址会静默变成随机的一条。
        """
        params: Dict[str, Any] = {
            "pageSize": 30,
            "sortBy": "LAST_UPDATED_TIME",
            "sortOrder": "DESC",
        }
        if status is not None:
            params["status"] = status
        plans = []
        seen_tokens = set()
        for index in range(max_pages):
            try:
                page = self._request(
                    "GET", f"{_BASE}/inboundPlans", "listInboundPlans", query=params
                )
            except (FbaNetworkError, SpApiError) as error:
                
                
                
                if index == 0:
                    raise
                log.warning(
                    "listInboundPlans 第 %s 页中断,返回已取到的 %s 条计划:%s",
                    index + 1, len(plans), error,
                )
                break

            page_plans = page.get("inboundPlans")
            if not isinstance(page_plans, list):
                if index == 0:
                    raise FbaInboundResponseError(
                        "SP-API listInboundPlans returned invalid inboundPlans"
                    )
                log.warning("listInboundPlans 第 %s 页格式异常,就用前面取到的", index + 1)
                break

            plans.extend(page_plans)
            next_token = _next_token(page, "listInboundPlans", seen_tokens)
            if next_token is None:
                break
            params = {**params, "paginationToken": next_token}
        return {"inboundPlans": plans}

    def list_recovery_plans(self, *, heartbeat=lambda: None):
        """核实必须读完分页，不沿用地址查询允许部分成功的规则。"""
        return self._recovery_pages(f"{_BASE}/inboundPlans", "listInboundPlans", "inboundPlans",
                                    heartbeat, sortBy="CREATION_TIME", sortOrder="DESC")

    def list_inbound_plan_items(self, inbound_plan_id: str, *, heartbeat=lambda: None):
        return self._recovery_pages(f"{_plan(inbound_plan_id)}/items", "listInboundPlanItems", "items", heartbeat)

    def _recovery_pages(self, path, operation, field, heartbeat, **query):
        params, values, seen = {"pageSize": 30, **query}, [], set()
        for _ in range(100):
            heartbeat()
            page = self._request("GET", path, operation, query=params)
            if "pagination" in page and not isinstance(page["pagination"], dict):
                raise FbaInboundResponseError("Amazon 核实查询分页格式异常")
            if not isinstance(page.get(field), list) or not all(isinstance(x, dict) for x in page[field]):
                raise FbaInboundResponseError("Amazon 核实查询返回格式异常，不能确认结果")
            values.extend(page[field])
            token = _next_token(page, operation, seen)
            if token is None:
                return values
            params = {**params, "paginationToken": token}
        raise FbaInboundResponseError("Amazon 核实查询未读完全部分页，不能确认结果")

    def get_operation_status(self, operation_id: str) -> Dict[str, Any]:
        return self._request(
            "GET",
            f"{_BASE}/operations/{_id(operation_id)}",
            "getInboundOperationStatus",
        )

    

    def list_prep_details(
        self, marketplace_id: str, mskus: Sequence[str]
    ) -> Dict[str, Any]:
        
        return self._request(
            "GET",
            f"{_BASE}/items/prepDetails",
            "listPrepDetails",
            query={"marketplaceId": marketplace_id, "mskus": ",".join(mskus)},
        )

    def set_prep_details(
        self, marketplace_id: str, msku_prep_details: Sequence[Mapping[str, Any]]
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"{_BASE}/items/prepDetails",
            "setPrepDetails",
            body={
                "marketplaceId": marketplace_id,
                "mskuPrepDetails": [dict(detail) for detail in msku_prep_details],
            },
        )

    

    def generate_packing_options(self, inbound_plan_id: str) -> Dict[str, Any]:
        return self._request(
            "POST", f"{_plan(inbound_plan_id)}/packingOptions", "generatePackingOptions"
        )

    def list_packing_options(self, inbound_plan_id: str) -> Dict[str, Any]:
        return self._request(
            "GET",
            f"{_plan(inbound_plan_id)}/packingOptions",
            "listPackingOptions",
            query={"pageSize": 20},
        )

    def confirm_packing_option(
        self, inbound_plan_id: str, packing_option_id: str
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"{_plan(inbound_plan_id)}/packingOptions/"
            f"{_id(packing_option_id)}/confirmation",
            "confirmPackingOption",
        )

    def set_packing_information(
        self, inbound_plan_id: str, body: Mapping[str, Any]
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"{_plan(inbound_plan_id)}/packingInformation",
            "setPackingInformation",
            body=dict(body),
        )

    

    def generate_placement_options(self, inbound_plan_id: str) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"{_plan(inbound_plan_id)}/placementOptions",
            "generatePlacementOptions",
        )

    def list_placement_options(self, inbound_plan_id: str) -> Dict[str, Any]:
        return self._request(
            "GET",
            f"{_plan(inbound_plan_id)}/placementOptions",
            "listPlacementOptions",
            query={"pageSize": 20},
        )

    def confirm_placement_option(
        self, inbound_plan_id: str, placement_option_id: str
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"{_plan(inbound_plan_id)}/placementOptions/"
            f"{_id(placement_option_id)}/confirmation",
            "confirmPlacementOption",
        )

    

    def generate_transportation_options(
        self, inbound_plan_id: str, body: Mapping[str, Any]
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"{_plan(inbound_plan_id)}/transportationOptions",
            "generateTransportationOptions",
            body=dict(body),
        )

    def list_transportation_options(
        self, inbound_plan_id: str, placement_option_id: str
    ) -> Dict[str, Any]:
        """翻完所有页 —— 想要的那个运输方案可能不在第一页。"""
        path = f"{_plan(inbound_plan_id)}/transportationOptions"
        query = {"placementOptionId": _id(placement_option_id), "pageSize": 20}
        options = []
        seen_tokens = set()
        for _ in range(100):
            page = self._request(
                "GET", path, "listTransportationOptions", query=query
            )
            page_options = page.get("transportationOptions")
            if not isinstance(page_options, list):
                raise FbaInboundResponseError(
                    "SP-API listTransportationOptions returned invalid options"
                )
            options.extend(page_options)

            next_token = _next_token(page, "listTransportationOptions", seen_tokens)
            if next_token is None:
                return {"transportationOptions": options}
            query = {**query, "paginationToken": next_token}

        raise FbaInboundResponseError(
            "SP-API listTransportationOptions exceeded the pagination limit"
        )

    def confirm_transportation_options(
        self, inbound_plan_id: str, body: Mapping[str, Any]
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"{_plan(inbound_plan_id)}/transportationOptions/confirmation",
            "confirmTransportationOptions",
            body=dict(body),
        )

    

    def generate_delivery_window_options(
        self, inbound_plan_id: str, shipment_id: str
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"{_shipment(inbound_plan_id, shipment_id)}/deliveryWindowOptions",
            "generateDeliveryWindowOptions",
        )

    def list_delivery_window_options(
        self, inbound_plan_id: str, shipment_id: str
    ) -> Dict[str, Any]:
        return self._request(
            "GET",
            f"{_shipment(inbound_plan_id, shipment_id)}/deliveryWindowOptions",
            "listDeliveryWindowOptions",
            query={"pageSize": 100},
        )

    def confirm_delivery_window_option(
        self, inbound_plan_id: str, shipment_id: str, delivery_window_option_id: str
    ) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"{_shipment(inbound_plan_id, shipment_id)}/deliveryWindowOptions/"
            f"{_id(delivery_window_option_id)}/confirmation",
            "confirmDeliveryWindowOptions",
        )

    

    def get_inbound_plan(self, inbound_plan_id: str) -> Dict[str, Any]:
        return self._request("GET", _plan(inbound_plan_id), "getInboundPlan")

    def get_shipment(self, inbound_plan_id: str, shipment_id: str) -> Dict[str, Any]:
        return self._request("GET", _shipment(inbound_plan_id, shipment_id), "getShipment")

    def list_shipment_boxes(
        self, inbound_plan_id: str, shipment_id: str
    ) -> Dict[str, Any]:
        path = f"{_shipment(inbound_plan_id, shipment_id)}/boxes"
        query = {"pageSize": 1000}
        boxes, seen_tokens = [], set()
        for _ in range(100):
            page = self._request("GET", path, "listShipmentBoxes", query=query)
            values = page.get("boxes")
            if not isinstance(values, list):
                raise FbaInboundResponseError("SP-API listShipmentBoxes returned invalid boxes")
            boxes.extend(values)
            token = _next_token(page, "listShipmentBoxes", seen_tokens)
            if token is None:
                return {"boxes": boxes}
            query = {**query, "paginationToken": token}
        raise FbaInboundResponseError("SP-API listShipmentBoxes exceeded the pagination limit")

    def get_labels(
        self, shipment_confirmation_id: str, box_ids: Sequence[str]
    ) -> Dict[str, Any]:
        labels = [_id(box_id) for box_id in box_ids]
        if not labels:
            raise ValueError("box identifiers cannot be empty")
        return self._request(
            "GET",
            f"/fba/inbound/v0/shipments/{_id(shipment_confirmation_id)}/labels",
            "getLabels",
            query={
                "PageType": "PackageLabel_Plain_Paper",
                "LabelType": "UNIQUE",
                "NumberOfPackages": len(labels),
                
                
                "PackageLabelsToPrint": ",".join(labels),
            },
        )

    

    def _request(
        self,
        method: str,
        path: str,
        operation: str,
        *,
        query: Optional[Dict[str, Any]] = None,
        body: Any = None,
    ) -> Dict[str, Any]:
        attempts = 0
        while True:
            try:
                payload = sp_api_request(
                    refresh_token=self._refresh_token,
                    marketplace_id=self._marketplace_id,
                    region=self._region,
                    method=method,
                    path=path,
                    query=query,
                    body=body,
                )
            except SpApiError as error:
                attempts += 1
                if attempts < _MAX_ATTEMPTS and _should_retry(method, error.status_code):
                    self._sleep(float(2 ** (attempts - 1)))
                    continue
                
                error.fba_operation = operation
                raise
            except requests.RequestException as error:
                
                
                
                
                attempts += 1
                if attempts < _MAX_ATTEMPTS and method.upper() == "GET":
                    self._sleep(float(2 ** (attempts - 1)))
                    continue
                raise FbaNetworkError(
                    f"连不上 Amazon({_short_reason(error)})。"
                    "通常是网络波动或出口被限流,稍后重试即可;若一直失败请联系技术人员。",
                    reason=_short_reason(error), operation=operation
                ) from None
            if not isinstance(payload, dict):
                raise FbaInboundResponseError(f"SP-API {operation} returned invalid JSON")
            return payload


def _should_retry(method: str, status_code: Optional[int]) -> bool:
    """429 一律重试;5xx 只重试 GET。

    ★ POST 的 5xx **不重试**:那代表「不知道 Amazon 做没做」,重试
      createInboundPlan 有可能建出第二个入仓计划。宁可这一票失败,也不能重复下单。
    """
    if status_code == 429:
        return True
    if status_code is not None and status_code >= 500:
        return method.upper() == "GET"
    return False


def _next_token(page: Mapping[str, Any], operation: str, seen: set) -> Optional[str]:
    pagination = page.get("pagination")
    token = pagination.get("nextToken") if isinstance(pagination, Mapping) else None
    if token is None:
        return None
    if not isinstance(token, str) or not token:
        raise FbaInboundResponseError(f"SP-API {operation} returned invalid pagination")
    if token in seen:
        raise FbaInboundResponseError(f"SP-API {operation} repeated a pagination token")
    seen.add(token)
    return token
