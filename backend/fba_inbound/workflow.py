"""FBA 入仓「规划阶段」—— 走完所有免费、可放弃的步骤,停在花钱之前。

移植自 `D:\\amz_hijacker` 的 `app/services/fba_workflow.py`(只读参考,该项目本身不改),
改成同步(门户这条链路是 requests,不是 httpx/async)。

★ `plan()` 和 `confirm()` 是**分开的两次调用**,中间夹着人的复核 —— 这是整个设计的重点。
  分界线是钱:
    - `plan()` 走到最后一个可逆的步骤为止。它**会**调 `confirmPackingOption`
      (确认包装方式,Amazon 不收费,且不确认就拿不到后面的入仓配置方案),但
      **不碰** `confirmPlacementOption` / `confirmTransportationOptions` /
      `confirmDeliveryWindowOptions`。
    - `confirm()` 调的正是那三个 —— **过了这条线就真的花钱、且不可逆**。
  所以 `plan()` 的产物是给人看的 `FbaPlanProposal`:发到哪个仓、多少钱、什么时候到。
  页面仍然人点头后才调 `confirm()`。独立自动服务在自己的授权、预检查与持久步骤保护下
  调用 `confirm_options()`；箱标补取单独走 `collect_labels()`，不改变页面流程。

★ 一旦 Amazon 给出 `shipmentConfirmationId`,货件就**真的存在**了。
  从那一刻起,无论后面哪一步失败,都必须把这些 id 带出来 —— 报成「什么都没建」会让
  运营再发一次,同一批货入库两次。

★ 规划做完并不等于没留下东西:Amazon 侧已经有一个入仓计划了。所以任何失败都要
  把 `inbound_plan_id` 带出来,否则运营不知道去 Seller Central 找哪一个来清理。
"""
from __future__ import annotations

import time as _time
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from listing.services.sp_api_client import SpApiError

from .errors import format_msku_list, humanize_operation_problems
from . import confirmation_trace as confirm_trace
from .plan_parser import FbaPlan, TransportKind, expected_arrival_date

UTC = timezone.utc


class FbaWorkflowError(RuntimeError):
    """Amazon 给出的选项违反了安全规则。

    一旦 Amazon 有了 `inbound_plan_id` 就带上它 —— 在那之后失败会留下一个
    半成品计划,得有人去找出来清理。
    """

    def __init__(self, message: str, *, inbound_plan_id: Optional[str] = None) -> None:
        super().__init__(message)
        self.inbound_plan_id = inbound_plan_id


class _AmazonServerFailure(FbaWorkflowError):
    """异步操作失败,而且 Amazon 给的原因全是它自己的服务器错误(InternalServerError)—— 可以原地重试。"""


class _RedundantPrepTypes(FbaWorkflowError):
    """See the collaboration README for environment and data scope."""






_SERVER_ERROR_RETRY_DELAYS = (30.0, 90.0)


def _is_server_side_failure(problems: Any) -> bool:
    errors = [
        p for p in (problems if isinstance(problems, list) else [])
        if isinstance(p, Mapping) and str(p.get("severity") or "ERROR").upper() != "WARNING"
    ]
    return bool(errors) and all(
        str(p.get("code") or "") == "InternalServerError"
        or "server-side error" in str(p.get("message") or "").lower()
        for p in errors
    )


ProgressReporter = Callable[[str], None]


_PREP_BATCH = 50













_EXPIRATION_YEARS = 2


def expiration_for(created_on: date, *, years: int = _EXPIRATION_YEARS) -> str:
    """发货日起 N 年的有效期,ISO `YYYY-MM-DD`。2 月 29 日顺延到 28 日(那年不一定是闰年)。"""
    try:
        return created_on.replace(year=created_on.year + years).isoformat()
    except ValueError:
        return created_on.replace(year=created_on.year + years, day=28).isoformat()

_OPERATION_STEPS = {
    "createInboundPlan": "创建入仓计划",
    "setPrepDetails": "设置商品预处理分类",
    "generatePackingOptions": "生成包装方案",
    "confirmPackingOption": "确认包装方案",
    "setPackingInformation": "提交装箱信息",
    "generatePlacementOptions": "生成入仓配置方案",
    "confirmPlacementOption": "确认入仓配置方案",
    "generateTransportationOptions": "生成运输方案",
    "confirmTransportationOptions": "确认运输方案",
    "generateDeliveryWindowOptions": "生成送达时间窗口",
    "confirmDeliveryWindowOptions": "确认送达时间窗口",
}

_SHIPPING_MODES = {
    TransportKind.SEA: "GROUND_SMALL_PARCEL",
    TransportKind.AIR: "GROUND_SMALL_PARCEL",
    TransportKind.TRUCK: "GROUND_SMALL_PARCEL",
}




_MAX_PLACEMENT_ATTEMPTS = 3


def _batched(values: Sequence[str], size: int) -> List[List[str]]:
    return [list(values[start : start + size]) for start in range(0, len(values), size)]


def _prep_owner(msku: str, details: Mapping[str, Mapping[str, Any]]) -> str:
    """按 Amazon 给这个 SKU 定的约束选谁做预处理。

    ★ 写死 owner 正是 Amazon 拒收整个计划的原因:给一个 SKU 分类会让它的约束
      在 NONE_ONLY 和 SELLER_ONLY 之间翻转。
    """
    return _owner_for(
        msku,
        str(details.get(msku, {}).get("prepOwnerConstraint") or ""),
        default="NONE",
        what="预处理",
    )


def _label_owner(msku: str, details: Mapping[str, Mapping[str, Any]]) -> str:
    return _owner_for(
        msku,
        str(details.get(msku, {}).get("labelOwnerConstraint") or ""),
        default="SELLER",
        what="贴标",
    )


def _owner_for(msku: str, constraint: str, *, default: str, what: str) -> str:
    normalized = constraint.strip().upper()
    if normalized == "NONE_ONLY":
        return "NONE"
    if normalized == "SELLER_ONLY":
        return "SELLER"
    if normalized == "AMAZON_ONLY":
        
        raise FbaWorkflowError(
            f"商品 {msku} 只能由 Amazon 代做{what}，这会产生费用。"
            f"本服务不会自动选择收费服务，请在卖家平台确认该商品的{what}设置后再试。"
        )
    return default


def _is_classified(prep_category: Any) -> bool:
    """判断 Amazon 是否真的给这个 SKU 存了预处理分类。

    ★ 未分类的 SKU 回来的是字面量 `UNKNOWN`,而不是缺字段。用真值判断会把它
      读成「已分类」而跳过,接着入仓计划就正因为这件被跳过的事被拒。
    """
    return (
        isinstance(prep_category, str)
        and bool(prep_category.strip())
        and prep_category.strip().upper() != "UNKNOWN"
    )


def _confirmed_no_prep(detail: Mapping[str, Any]) -> bool:
    prep_types = detail.get("prepTypes")
    return (
        detail.get("prepCategory") == "NONE"
        and isinstance(prep_types, list)
        and all(t in ("ITEM_LABELING", "ITEM_NO_PREP") for t in prep_types)
    )


@dataclass(frozen=True)
class FbaShipmentProposal:
    """Amazon 提出的一个目的货件 —— 此时还什么都没确认。"""

    shipment_id: str
    destination_warehouse: Optional[str]
    transportation_option_id: str
    carrier_name: Optional[str]
    
    delivery_window_option_id: Optional[str]
    delivery_window_start: Optional[date]
    delivery_window_end: Optional[date]


@dataclass(frozen=True)
class FbaPlanProposal:
    """计划仍然免费、可放弃时,Amazon 给出的全部内容。"""

    inbound_plan_id: str
    packing_option_id: str
    placement_option_id: str
    placement_fee_total: Decimal
    expected_arrival_date: date
    shipments: Tuple[FbaShipmentProposal, ...]

    @property
    def shipment_ids(self) -> Tuple[str, ...]:
        return tuple(shipment.shipment_id for shipment in self.shipments)


@dataclass(frozen=True)
class FbaWorkflowResult:
    """确认之后的结果 —— 到这里 Amazon 上已经有真实货件了。

    `label_downloads` 是 `(confirmation_id, warehouse, download_url, box_count)` 四元组,
    交给 `label_archive.save_labels()` 下载归档。
    """

    inbound_plan_id: str
    placement_option_id: str
    expected_arrival_date: date
    label_downloads: Tuple[Tuple[str, str, str, int], ...]

    @property
    def shipment_confirmation_ids(self) -> Tuple[str, ...]:
        return tuple(item[0] for item in self.label_downloads)

    @property
    def destination_warehouse_ids(self) -> Tuple[str, ...]:
        return tuple(item[1] for item in self.label_downloads)


def proposal_to_json(proposal: FbaPlanProposal) -> Dict[str, Any]:
    """把方案渲染成可入库的 JSON,保留后面确认阶段要用的每一个值。"""
    return {
        "inbound_plan_id": proposal.inbound_plan_id,
        "packing_option_id": proposal.packing_option_id,
        "placement_option_id": proposal.placement_option_id,
        "placement_fee_total": str(proposal.placement_fee_total),
        "expected_arrival_date": proposal.expected_arrival_date.isoformat(),
        "shipments": [
            {
                "shipment_id": shipment.shipment_id,
                "destination_warehouse": shipment.destination_warehouse,
                "transportation_option_id": shipment.transportation_option_id,
                "carrier_name": shipment.carrier_name,
                "delivery_window_option_id": shipment.delivery_window_option_id,
                "delivery_window_start": _iso_or_none(shipment.delivery_window_start),
                "delivery_window_end": _iso_or_none(shipment.delivery_window_end),
            }
            for shipment in proposal.shipments
        ],
    }


def _iso_or_none(value: Optional[date]) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _str_or_none(value: Any) -> Optional[str]:
    return str(value) if value else None


def _date_or_none(value: Any) -> Optional[date]:
    return date.fromisoformat(value) if value else None


def proposal_from_json(payload: Any) -> Optional[FbaPlanProposal]:
    """还原入库的方案;还原不出来就返回 None(不能拿半个方案去确认)。"""
    if not isinstance(payload, Mapping):
        return None
    try:
        shipments = tuple(
            FbaShipmentProposal(
                shipment_id=str(shipment["shipment_id"]),
                destination_warehouse=shipment.get("destination_warehouse"),
                transportation_option_id=str(shipment["transportation_option_id"]),
                carrier_name=shipment.get("carrier_name"),
                delivery_window_option_id=_str_or_none(
                    shipment.get("delivery_window_option_id")
                ),
                delivery_window_start=_date_or_none(
                    shipment.get("delivery_window_start")
                ),
                delivery_window_end=_date_or_none(shipment.get("delivery_window_end")),
            )
            for shipment in payload["shipments"]
        )
        return FbaPlanProposal(
            inbound_plan_id=str(payload["inbound_plan_id"]),
            packing_option_id=str(payload["packing_option_id"]),
            placement_option_id=str(payload["placement_option_id"]),
            placement_fee_total=Decimal(str(payload["placement_fee_total"])),
            expected_arrival_date=date.fromisoformat(payload["expected_arrival_date"]),
            shipments=shipments,
        )
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return None


class FbaWorkflowRunner:
    """把发货计划送到 Amazon。`plan()` 停在花钱之前,`confirm()` 才提交。"""

    def __init__(
        self,
        client: Any,
        *,
        sleep=_time.sleep,
        max_polls: int = 60,
        on_progress: Optional[ProgressReporter] = None,
        now: Optional[Callable[[], datetime]] = None,
        require_single_shipment: bool = False,
    ) -> None:
        self._client = client
        self._sleep = sleep
        self._max_polls = max_polls
        self._on_progress = on_progress
        self._require_single_shipment = require_single_shipment
        self._now = now or (lambda: datetime.now(UTC))
        self._inbound_plan_id: Optional[str] = None
        
        
        self._shipment_confirmation_ids: List[str] = []

    def plan(
        self,
        plan: FbaPlan,
        *,
        marketplace_id: str,
        source_address: Mapping[str, Any],
        created_on: date,
    ) -> FbaPlanProposal:
        """建出完整的货件方案,不确认任何东西。"""
        try:
            return self._plan(
                plan,
                marketplace_id=marketplace_id,
                source_address=source_address,
                created_on=created_on,
            )
        except Exception as error:
            
            
            if (
                getattr(error, "inbound_plan_id", None) is None
                and self._inbound_plan_id is not None
            ):
                try:
                    error.inbound_plan_id = self._inbound_plan_id
                except AttributeError:
                    pass
            raise

    def _plan(
        self,
        plan: FbaPlan,
        *,
        marketplace_id: str,
        source_address: Mapping[str, Any],
        created_on: date,
    ) -> FbaPlanProposal:
        if plan.ship_date < created_on:
            raise FbaWorkflowError(
                f"发货日期 {plan.ship_date.isoformat()} 早于FBA货件创建日期 "
                f"{created_on.isoformat()}"
            )

        constraints = self._ensure_prep_categories(plan, marketplace_id)

        expiration = expiration_for(created_on)

        self._report("正在创建 Amazon 入仓计划")
        created = self._client.create_inbound_plan(
            {
                "destinationMarketplaces": [marketplace_id],
                "items": [
                    {
                        "expiration": expiration,
                        "labelOwner": _label_owner(item.msku, constraints),
                        "msku": item.msku,
                        "prepOwner": _prep_owner(item.msku, constraints),
                        "quantity": item.actual_quantity,
                    }
                    for item in plan.items
                ],
                "name": plan.service_order or f"{plan.shop_name}-{plan.fingerprint[:12]}",
                "sourceAddress": dict(source_address),
            }
        )
        inbound_plan_id = _required_id(created, "inboundPlanId", "入仓计划")
        self._inbound_plan_id = inbound_plan_id
        self._wait(created)

        self._report("正在生成包装方案")
        self._wait_generate(lambda: self._client.generate_packing_options(inbound_plan_id))
        packing_response = self._client.list_packing_options(inbound_plan_id)
        packing = choose_standard_packing(_list(packing_response, "packingOptions"))
        packing_option_id = _required_id(packing, "packingOptionId", "包装方案")
        packing_groups = packing.get("packingGroups") or []
        packing_group_id = str(packing_groups[0])
        self._wait(
            self._client.confirm_packing_option(inbound_plan_id, packing_option_id)
        )
        self._report("正在提交装箱信息")
        self._wait(
            self._client.set_packing_information(
                inbound_plan_id,
                build_packing_information(
                    plan, packing_group_id, constraints, expiration=expiration
                ),
            )
        )

        self._report("正在生成入仓配置方案")
        self._wait_generate(lambda: self._client.generate_placement_options(inbound_plan_id))
        placement_response = self._client.list_placement_options(inbound_plan_id)
        candidates = rank_free_placements(_list(placement_response, "placementOptions"))
        if self._require_single_shipment:
            candidates = [p for p in candidates if len(p.get("shipmentIds") or []) == 1]
            if not candidates:
                raise self._error("Amazon 仅有拆仓方案，自动服务尚未确认货件")

        self._report("正在生成运输方案")
        (
            placement,
            shipment_ids,
            transport_options,
            transport_selections,
        ) = self._first_placement_with_transport(
            inbound_plan_id,
            candidates,
            ready_to_ship_start(plan.ship_date, now=self._now()),
            plan.transport_kind,
        )
        placement_option_id = _required_id(placement, "placementOptionId", "入仓配置方案")
        carriers = {
            selection["shipmentId"]: _carrier_name(
                transport_options, selection["transportationOptionId"]
            )
            for selection in transport_selections
        }
        chosen_transport = {
            selection["shipmentId"]: selection["transportationOptionId"]
            for selection in transport_selections
        }

        arrival = expected_arrival_date(created_on, plan.transport_kind)
        shipments: List[FbaShipmentProposal] = []
        for shipment_id in shipment_ids:
            self._report(f"正在读取货件 {shipment_id} 的送达时间窗口")
            self._wait_generate(
                lambda: self._client.generate_delivery_window_options(
                    inbound_plan_id, shipment_id
                )
            )
            windows = self._client.list_delivery_window_options(
                inbound_plan_id, shipment_id
            )
            offered = _list(windows, "deliveryWindowOptions")
            
            
            window = choose_delivery_window(offered, arrival) if offered else None
            shipments.append(
                FbaShipmentProposal(
                    shipment_id=shipment_id,
                    destination_warehouse=self._peek_warehouse(
                        inbound_plan_id, shipment_id
                    ),
                    transportation_option_id=chosen_transport[shipment_id],
                    carrier_name=carriers.get(shipment_id),
                    delivery_window_option_id=(
                        _required_id(window, "deliveryWindowOptionId", "送达窗口")
                        if window is not None
                        else None
                    ),
                    delivery_window_start=(
                        _iso_date(window.get("startDate")) if window is not None else None
                    ),
                    delivery_window_end=(
                        _iso_date(window.get("endDate")) if window is not None else None
                    ),
                )
            )

        
        return FbaPlanProposal(
            inbound_plan_id=inbound_plan_id,
            packing_option_id=packing_option_id,
            placement_option_id=placement_option_id,
            placement_fee_total=_fee_total(placement),
            expected_arrival_date=arrival,
            shipments=tuple(shipments),
        )

    

    def confirm(self, proposal: FbaPlanProposal) -> FbaWorkflowResult:
        """提交已复核的方案,并取回箱标下载地址。

        ★ 过了这个方法里的第一个 confirm,Amazon 上就开始产生真实货件和费用,
          而且**没有撤销键**。调用方必须先让人看过 `proposal` 再调它。
        """
        try:
            return self._confirm(proposal)
        except Exception as error:
            
            
            for attribute, value in (
                ("inbound_plan_id", self._inbound_plan_id),
                ("shipment_confirmation_ids", tuple(self._shipment_confirmation_ids)),
            ):
                if value and getattr(error, attribute, None) in (None, ()):
                    try:
                        setattr(error, attribute, value)
                    except AttributeError:
                        pass
            raise

    def _confirm(self, proposal: FbaPlanProposal) -> FbaWorkflowResult:
        self.confirm_options(proposal)
        return self.collect_labels(proposal)

    def confirm_options(self, proposal: FbaPlanProposal) -> None:
        """只确认方案；自动任务通过持久步骤结果恢复。"""
        inbound_plan_id = proposal.inbound_plan_id
        self._inbound_plan_id = inbound_plan_id

        self._report("正在确认入仓配置方案")
        self._confirm_operation("confirmPlacementOption", lambda:
            self._client.confirm_placement_option(
                inbound_plan_id, proposal.placement_option_id
            )
        )
        for shipment in proposal.shipments:
            if shipment.delivery_window_option_id is None:
                
                continue
            self._report(f"正在确认货件 {shipment.shipment_id} 的送达窗口")
            self._confirm_operation("confirmDeliveryWindowOptions", lambda:
                self._client.confirm_delivery_window_option(
                    inbound_plan_id,
                    shipment.shipment_id,
                    shipment.delivery_window_option_id,
                )
            )
        self._report("正在确认运输方案")
        self._confirm_operation("confirmTransportationOptions", lambda:
            self._client.confirm_transportation_options(
                inbound_plan_id,
                {
                    "transportationSelections": [
                        {
                            "shipmentId": shipment.shipment_id,
                            "transportationOptionId": shipment.transportation_option_id,
                        }
                        for shipment in proposal.shipments
                    ]
                },
            )
        )

    def collect_labels(self, proposal: FbaPlanProposal) -> FbaWorkflowResult:
        """从同一个已有货件读取箱标，不重新发任何确认请求。"""
        inbound_plan_id = proposal.inbound_plan_id
        self._inbound_plan_id = inbound_plan_id
        labels: List[Tuple[str, str, str, int]] = []
        for shipment in proposal.shipments:
            shipment_id = shipment.shipment_id
            self._report(f"正在下载货件 {shipment_id} 的箱标")
            detail = self._client.get_shipment(inbound_plan_id, shipment_id)
            confirmation_id = _required_id(detail, "shipmentConfirmationId", "FBA货件")
            
            
            if confirmation_id not in self._shipment_confirmation_ids:
                self._shipment_confirmation_ids.append(confirmation_id)
            warehouse = destination_warehouse(detail) or "未知目的仓"
            box_response = self._client.list_shipment_boxes(inbound_plan_id, shipment_id)
            box_ids = [
                _required_id(box, "boxId", "货箱") for box in _list(box_response, "boxes")
            ]
            if not box_ids:
                raise self._error(f"货件 {confirmation_id} 没有可打印标签的箱号")
            label_response = self._client.get_labels(confirmation_id, box_ids)
            payload = label_response.get("payload") or {}
            download_url = payload.get("DownloadURL")
            if not isinstance(download_url, str) or not download_url.startswith("https://"):
                raise self._error(f"货件 {confirmation_id} 没有有效的标签下载地址")
            labels.append((confirmation_id, warehouse, download_url, len(box_ids)))

        return FbaWorkflowResult(
            inbound_plan_id=inbound_plan_id,
            placement_option_id=proposal.placement_option_id,
            expected_arrival_date=proposal.expected_arrival_date,
            label_downloads=tuple(labels),
        )

    

    def _ensure_prep_categories(
        self, plan: FbaPlan, marketplace_id: str
    ) -> Dict[str, Mapping[str, Any]]:
        """给未分类的 SKU 补上分类,然后回报 Amazon 认可的约束。

        Amazon 拒绝为没有预处理分类的 SKU 创建入仓计划。这里**只补缺失的**:
        已有的分类是对该商品的一个刻意判断,绝不覆盖。

        返回每个 SKU 的 prep 详情 —— 入仓计划要带的 owner 值,由各 SKU 自己的
        约束决定。
        """
        mskus = sorted({item.msku for item in plan.items})
        details = self._read_prep_details(marketplace_id, mskus)
        missing = [
            msku
            for msku in mskus
            if not _is_classified(details.get(msku, {}).get("prepCategory"))
        ]
        if not missing:
            return details
        self._report(f"正在为 {len(missing)} 个未分类商品设置“无需预处理”")
        verify_no_prep = []
        batches = _batched(missing, _PREP_BATCH)
        for index, batch in enumerate(batches):
            operation = self._client.set_prep_details(
                marketplace_id,
                [
                    
                    {"msku": msku, "prepCategory": "NONE", "prepTypes": ["ITEM_NO_PREP"]}
                    for msku in batch
                ],
            )
            try:
                self._wait(operation)
            except _RedundantPrepTypes:
                verify_no_prep.extend(batch)
                self._report(f"Amazon 返回 FBA_INB_0074，将在建单前复查本批 {len(batch)} 个 MSKU 的预处理要求")
                if index + 1 < len(batches):
                    
                    self._require_no_prep(batch, self._read_prep_details(marketplace_id, batch))
        
        details = self._read_prep_details(marketplace_id, mskus)
        if verify_no_prep:
            self._require_no_prep(verify_no_prep, details)
            self._report(f"已复查，Amazon 已将这 {len(verify_no_prep)} 个 MSKU 列为“无需预处理”，继续规划")
        return details

    def _require_no_prep(self, mskus: Sequence[str], details: Mapping[str, Mapping[str, Any]]) -> None:
        unresolved = [sku for sku in mskus if not _confirmed_no_prep(details.get(sku, {}))]
        if unresolved:
            raise self._error(
                f"Amazon 返回 FBA_INB_0074（预处理项目有多余项）。复查时仍有 {len(unresolved)} 个 MSKU "
                f"未确认“无需预处理”：{format_msku_list(unresolved)}。"
                "请在对应店铺的卖家后台核对这些商品的预处理分类和包装要求。保存后从原任务重试，人工创建记录点「重新规划」。"
            )

    def _read_prep_details(
        self, marketplace_id: str, mskus: Sequence[str]
    ) -> Dict[str, Mapping[str, Any]]:
        details: Dict[str, Mapping[str, Any]] = {}
        for batch in _batched(list(mskus), _PREP_BATCH):
            known = self._client.list_prep_details(marketplace_id, batch)
            for detail in _list(known, "mskuPrepDetails"):
                msku = detail.get("msku")
                if isinstance(msku, str):
                    details[msku] = detail
        return details

    def _report(self, step: str) -> None:
        confirm_trace.record("progress", step=step)
        if self._on_progress is not None:
            self._on_progress(step)

    def _error(self, message: str) -> FbaWorkflowError:
        return FbaWorkflowError(message, inbound_plan_id=self._inbound_plan_id)

    def _peek_warehouse(
        self, inbound_plan_id: str, shipment_id: str
    ) -> Optional[str]:
        """读目的仓库给人看,读不到也不当回事。

        Amazon 并不保证在确认入仓配置之前就有这个值,而它只是展示给运营看、
        不参与任何决策,所以这里失败绝不能把一个本来没问题的计划中断掉。
        """
        try:
            detail = self._client.get_shipment(inbound_plan_id, shipment_id)
        except Exception:
            return None
        return destination_warehouse(detail)

    def _first_placement_with_transport(
        self,
        inbound_plan_id: str,
        candidates: Sequence[Mapping[str, Any]],
        ready_to_ship: str,
        transport_kind: TransportKind,
    ) -> Tuple[
        Mapping[str, Any], List[str], List[Mapping[str, Any]], List[Dict[str, str]]
    ]:
        """See the collaboration README for environment and data scope."""
        tried: List[str] = []
        last_reason = ""
        for placement in candidates[:_MAX_PLACEMENT_ATTEMPTS]:
            placement_option_id = _required_id(
                placement, "placementOptionId", "入仓配置方案"
            )
            tried.append(
                f"{placement_option_id}"
                f"（{placement.get('destinationType') or '未标注类型'}）"
            )
            shipment_ids = placement.get("shipmentIds") or []
            if not shipment_ids or not all(isinstance(v, str) for v in shipment_ids):
                last_reason = "该方案没有有效的目的货件"
                continue

            self._generate_transportation(
                inbound_plan_id, placement_option_id, shipment_ids, ready_to_ship
            )
            options = _list(
                self._client.list_transportation_options(
                    inbound_plan_id, placement_option_id
                ),
                "transportationOptions",
            )
            try:
                selections = choose_transportation_options(
                    options, shipment_ids, transport_kind
                )
            except FbaWorkflowError as error:
                last_reason = str(error)
                continue
            return placement, list(shipment_ids), options, selections

        skipped = len(candidates) - len(tried)
        raise self._error(
            f"试过 Amazon 给的 {len(tried)} 个免费入仓配置方案"
            f"（{'、'.join(tried)}）"
            + (f",还有 {skipped} 个没试" if skipped > 0 else "")
            + f",都选不出可用的运输方式。最后一个的情况:{last_reason}"
        )

    def _generate_transportation(
        self,
        inbound_plan_id: str,
        placement_option_id: str,
        shipment_ids: Sequence[str],
        ready_to_ship: str,
    ) -> None:
        body = {
            "placementOptionId": placement_option_id,
            "shipmentTransportationConfigurations": [
                {
                    "shipmentId": shipment_id,
                    "readyToShipWindow": {"start": ready_to_ship},
                }
                for shipment_id in shipment_ids
            ],
        }
        try:
            self._wait_generate(
                lambda: self._client.generate_transportation_options(inbound_plan_id, body)
            )
        except SpApiError as error:
            
            
            from .errors import amazon_messages_from_details

            if not _is_only_pallet_warning(amazon_messages_from_details(error.details)):
                raise

    def _wait_generate(self, start: Callable[[], Mapping[str, Any]]) -> None:
        """generate 类操作:撞上 Amazon 自己的服务器错误就在同一个入仓计划上原地再发一次,最多两次。"""
        for attempt, delay in enumerate((*_SERVER_ERROR_RETRY_DELAYS, None)):
            try:
                self._wait(start())
                return
            except _AmazonServerFailure as error:
                if delay is None:
                    raise _AmazonServerFailure(
                        f"{error}(已原地自动重试 {attempt} 次)", inbound_plan_id=self._inbound_plan_id
                    ) from None
                self._report(f"Amazon 服务器临时出错,{int(delay)} 秒后自动重试(第 {attempt + 1} 次)")
                self._sleep(delay)

    def _confirm_operation(self, name: str, call: Callable[[], Mapping[str, Any]]) -> None:
        confirm_trace.record("amazon_request_started", operation=name, plan_id=self._inbound_plan_id)
        response = call()  
        confirm_trace.record("amazon_response_received", operation=name, operation_id=response.get("operationId"))
        self._wait(response)

    def _wait(self, operation: Mapping[str, Any]) -> None:
        reconciled = getattr(self._client, "operation_is_reconciled", None)
        if not operation.get("operationId") and callable(reconciled) and reconciled(operation):
            return
        operation_id = _required_id(operation, "operationId", "异步操作")
        for attempt in range(self._max_polls):
            confirm_trace.record("amazon_poll_started", operation_id=operation_id, poll=attempt + 1)
            status = self._client.get_operation_status(operation_id)
            value = status.get("operationStatus")
            confirm_trace.record("amazon_poll_received", operation_id=operation_id, poll=attempt + 1,
                                 operation_status=value)
            if value == "SUCCESS":
                return
            if value in {"FAILED", "CANCELLED"}:
                problems = status.get("operationProblems") or []
                if (
                    status.get("operation") == "generateTransportationOptions"
                    and problems
                    and all(
                        isinstance(problem, Mapping)
                        and str(problem.get("severity", "")).upper() == "WARNING"
                        and _is_missing_pallet_warning(problem.get("message"))
                        for problem in problems
                    )
                ):
                    return
                explained = humanize_operation_problems(problems)
                step = _OPERATION_STEPS.get(str(status.get("operation") or ""), "处理这一步")
                message = f"Amazon 无法{step}。{explained or f'Amazon 未说明原因（{value}）'}"
                if (
                    value == "FAILED" and status.get("operation") == "setPrepDetails"
                    and isinstance(problems, list) and problems
                    and all(isinstance(p, Mapping) and p.get("code") == "FBA_INB_0074"
                            and p.get("severity", "ERROR") == "ERROR" for p in problems)
                ):
                    raise _RedundantPrepTypes(message, inbound_plan_id=self._inbound_plan_id)
                if _is_server_side_failure(problems):
                    raise _AmazonServerFailure(message, inbound_plan_id=self._inbound_plan_id)
                raise self._error(message)
            if value not in {"PENDING", "IN_PROGRESS"}:
                raise self._error(f"Amazon异步操作返回未知状态：{value}")
            if attempt + 1 < self._max_polls:
                self._sleep(_poll_delay(attempt))
        raise self._error("等待Amazon异步操作完成超时")





def destination_warehouse(shipment: Any) -> Optional[str]:
    """读 Amazon 的运营中心代码,例如 BWU2。

    ★ 它在 `destination.warehouseId`;并不存在顶层的 `destinationWarehouseId`,
      读那个永远读到空。
    """
    if not isinstance(shipment, Mapping):
        return None
    destination = shipment.get("destination")
    if isinstance(destination, Mapping):
        warehouse = destination.get("warehouseId")
        if isinstance(warehouse, str) and warehouse.strip():
            return warehouse.strip()
        address = destination.get("address")
        if isinstance(address, Mapping):
            name = address.get("name")
            if isinstance(name, str) and name.strip():
                return name.strip()
    return None


def ready_to_ship_start(ship_date: date, *, now: datetime) -> str:
    """算出一个 Amazon 会接受的「可发货时刻」。

    ★ 只要计划是今天发,发货日的零点就已经是过去 —— 而过期的计划日期在解析时
      会被改写成今天,所以这才是常态。Amazon 直接拒绝过去的时刻,那会让计划
      完全拿不到运输方案。
    """
    midnight = datetime.combine(ship_date, time.min, tzinfo=UTC)
    moment = max(midnight, now.astimezone(UTC) + timedelta(hours=1))
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _poll_delay(attempt: int) -> float:
    """退避,别让一个慢操作把 inbound 的调用额度烧光。"""
    return min(1.0 * (2 ** min(attempt, 4)), 16.0)


def _carrier_name(
    options: Sequence[Mapping[str, Any]], transportation_option_id: str
) -> Optional[str]:
    for option in options:
        if option.get("transportationOptionId") != transportation_option_id:
            continue
        carrier = option.get("carrier")
        name = carrier.get("name") if isinstance(carrier, Mapping) else None
        return name if isinstance(name, str) and name else None
    return None


def _is_missing_pallet_warning(message: Any) -> bool:
    return isinstance(message, str) and (
        "pallet and freight info has not been provided" in message.lower()
    )


def _is_only_pallet_warning(messages: Sequence[str]) -> bool:
    return bool(messages) and all(_is_missing_pallet_warning(m) for m in messages)


def choose_standard_packing(options: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
    candidates = []
    for option in options:
        groups = option.get("packingGroups")
        if not isinstance(groups, list) or len(groups) != 1:
            continue
        configurations = option.get("supportedConfigurations")
        if not isinstance(configurations, list):
            continue
        supports_box_contents = any(
            isinstance(configuration, Mapping)
            and "BOX_CONTENT_PROVIDED" in (configuration.get("boxPackingMethods") or [])
            for configuration in configurations
        )
        if supports_box_contents:
            candidates.append(option)
    if not candidates:
        raise FbaWorkflowError("Amazon没有提供标准包装方式（1个装箱组）")
    return min(candidates, key=lambda value: str(value.get("packingOptionId", "")))


def build_packing_information(
    plan: FbaPlan,
    packing_group_id: str,
    details: Optional[Mapping[str, Mapping[str, Any]]] = None,
    expiration: Optional[str] = None,
) -> Dict[str, Any]:
    """描述箱子,用的是入仓计划里同一套 owner 值和同一个有效期。

    ★ Amazon 会拿这里的值和计划自身的 items 比对,这里写死一个 owner 就会和
      创建时按 SKU 取的 owner 矛盾,整个装箱组会被判成「不含预期商品」而拒收。
      `expiration` 同理 —— 创建计划时带了,这里必须带同一个值。
    """
    resolved = details or {}
    boxes = []
    for box in plan.boxes:
        boxes.append(
            {
                "contentInformationSource": "BOX_CONTENT_PROVIDED",
                "dimensions": {
                    "height": box.height_cm,
                    "length": box.length_cm,
                    "unitOfMeasurement": "CM",
                    "width": box.width_cm,
                },
                "items": [
                    {
                        **({"expiration": expiration} if expiration else {}),
                        "labelOwner": _label_owner(content.msku, resolved),
                        "msku": content.msku,
                        "prepOwner": _prep_owner(content.msku, resolved),
                        "quantity": content.quantity,
                    }
                    for content in box.contents
                ],
                "quantity": 1,
                "templateName": f"P1-B{box.number}",
                "weight": {"unit": "KG", "value": box.weight_kg},
            }
        )
    return {"packageGroupings": [{"packingGroupId": packing_group_id, "boxes": boxes}]}


def rank_free_placements(
    options: Sequence[Mapping[str, Any]],
) -> List[Mapping[str, Any]]:
    """See the collaboration README for environment and data scope."""
    free = [option for option in options if _fee_total(option) == Decimal("0")]
    if not free:
        raise FbaWorkflowError("Amazon没有费用为0的入仓配置方案")
    return sorted(free, key=_placement_sort_key)


def _placement_sort_key(option: Mapping[str, Any]) -> Tuple[int, int, str]:
    return (
        0 if str(option.get("destinationType") or "") == "AMAZON_WAREHOUSE" else 1,
        len(option.get("shipmentIds") or []),
        str(option.get("placementOptionId", "")),
    )


def choose_transportation_options(
    options: Sequence[Mapping[str, Any]],
    shipment_ids: Sequence[str],
    transport_kind: TransportKind,
) -> List[Dict[str, str]]:
    expected_mode = _SHIPPING_MODES[transport_kind]
    selections = []
    for shipment_id in shipment_ids:
        for_shipment = [
            option for option in options if option.get("shipmentId") == shipment_id
        ]
        matches = [
            option
            for option in for_shipment
            if option.get("shippingSolution") == "USE_YOUR_OWN_CARRIER"
            and option.get("shippingMode") == expected_mode
        ]
        if not matches:
            
            raise FbaWorkflowError(
                f"货件 {shipment_id} 没有可用的自有承运运输方式"
                f"（需要 USE_YOUR_OWN_CARRIER + {expected_mode}）。"
                f"{_describe_offered(for_shipment, len(options))}"
            )
        selected = min(matches, key=_transportation_option_sort_key)
        option_id = selected.get("transportationOptionId")
        if not isinstance(option_id, str) or not option_id:
            raise FbaWorkflowError("Amazon运输方案缺少编号")
        selections.append(
            {"shipmentId": shipment_id, "transportationOptionId": option_id}
        )
    return selections


def _describe_offered(for_shipment: Sequence[Mapping[str, Any]], total: int) -> str:
    """说出 Amazon 到底摆了什么在桌上,让这条报错可诊断。"""
    if total == 0:
        
        
        
        return "Amazon 对这个入仓配置方案没有返回任何运输方案。"
    if not for_shipment:
        return (
            f"Amazon 返回了 {total} 个运输方案，但没有一个属于这个货件。"
            "请到 Seller Central 检查该入仓计划的货件拆分情况。"
        )
    offered = sorted(
        {
            f"{option.get('shippingSolution') or '未知方案'}/"
            f"{option.get('shippingMode') or '未知模式'}"
            for option in for_shipment
        }
    )
    return (
        f"Amazon 为这个货件提供的是：{'、'.join(offered)}。"
        "本服务只使用非 Amazon 合作承运人的小包裹快递（SPD），不会自动改用其他方式。"
    )


def _transportation_option_sort_key(option: Mapping[str, Any]) -> Tuple[int, str]:
    carrier = option.get("carrier")
    carrier_name = carrier.get("name") if isinstance(carrier, Mapping) else None
    is_other = isinstance(carrier_name, str) and carrier_name.casefold() == "other"
    return (0 if is_other else 1, str(option.get("transportationOptionId", "")))


def choose_delivery_window(
    options: Sequence[Mapping[str, Any]], expected_date: date
) -> Mapping[str, Any]:
    matches = []
    for option in options:
        if option.get("availabilityType") not in (None, "AVAILABLE"):
            continue
        try:
            start = _iso_date(option.get("startDate"))
            end = _iso_date(option.get("endDate"))
        except (TypeError, ValueError):
            continue
        if start <= expected_date <= end:
            matches.append(option)
    if not matches:
        raise FbaWorkflowError(
            f"Amazon没有包含预计送达日期 {expected_date.isoformat()} 的送达窗口"
        )
    return min(matches, key=lambda option: str(option.get("startDate", "")))


def _fee_total(option: Mapping[str, Any]) -> Decimal:
    fees = option.get("fees") or []
    if not isinstance(fees, list):
        raise FbaWorkflowError("Amazon入仓配置费用格式无效")
    total = Decimal("0")
    for fee in fees:
        try:
            amount = fee["value"]["amount"]
            total += Decimal(str(amount))
        except (KeyError, TypeError, InvalidOperation):
            raise FbaWorkflowError("Amazon入仓配置费用格式无效") from None
    return total


def _iso_date(value: Any) -> date:
    if not isinstance(value, str):
        raise TypeError
    return datetime.fromisoformat(value.replace("Z", "+00:00")).date()


def _required_id(payload: Mapping[str, Any], key: str, label: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise FbaWorkflowError(f"Amazon返回的{label}缺少{key}")
    return value


def _list(payload: Mapping[str, Any], key: str) -> List[Mapping[str, Any]]:
    value = payload.get(key)
    if not isinstance(value, list) or not all(
        isinstance(item, Mapping) for item in value
    ):
        raise FbaWorkflowError(f"Amazon返回的{key}格式无效")
    return value
