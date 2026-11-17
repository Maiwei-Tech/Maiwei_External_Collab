import type { TodayRestockRow } from "@/api/today-restock";
import { matchedAdvice, decisionStockMetrics } from "./decision-stock-metrics";
import {
  parseDispatchAllocation,
  positiveChannelText,
  validExecutionChannels
} from "./execution-advice";
import { purchasePlanTarget } from "./purchase-plan-batch";
import { shippingPlanTarget } from "./shipping-plan-batch";

export type TodayView = "all" | "actionable" | "verify" | "progress";
export const normalizeTodayView = (value: unknown): TodayView =>
  value === "actionable" || value === "verify" || value === "progress"
    ? value
    : "all";

/** A tracking task's existence must not hide a still executable new action. */
export function todayRestockStage(
  task: { canPurchase: boolean; canDispatch: boolean; progress: boolean },
  inCart: boolean,
  tracked: boolean
): Exclude<TodayView, "all"> {
  if (inCart) return "progress";
  if (task.canPurchase || task.canDispatch) return "actionable";
  if (tracked) return "progress";
  return task.progress ? "actionable" : "verify";
}

export function todayRestockTask(row: TodayRestockRow, pageAllowed: boolean) {
  const matched = matchedAdvice(row);
  const advice =
    matched?.identity.snapshotId === row.id &&
    matched.identity.snapshotDate === row.snapshotDate
      ? matched
      : null;
  const allocation = parseDispatchAllocation(advice);
  const held =
    row.recommendationPending === true ||
    advice?.adviceValidity?.hold === true ||
    /调价观察|暂缓补货|暂缓采购|暂缓发货/.test(row.observationCategory || "");
  const allowed =
    pageAllowed &&
    row.operationsAllowed === true &&
    !row.blockingReason &&
    row.listingStatus !== "0" &&
    !held;
  const purchaseQty =
    advice && validExecutionChannels(advice.procurement.formalChannels)
      ? advice.procurement.formalChannels.total
      : null;
  const dispatchQty = allocation.valid
    ? (allocation.allocation?.channels.total ?? null)
    : null;
  const manualPurchase = Boolean(
    allowed &&
      row.snapshotFacts.fbaAvailable === 0 &&
      purchaseQty === 0 &&
      advice?.procurement.status === "no_new_purchase" &&
      purchasePlanTarget(row)
  );
  const canPurchase = Boolean(
    allowed &&
      (manualPurchase ||
        (["review_purchase", "verify_supply_before_purchase"].includes(
          advice?.procurement.status || ""
        ) &&
          purchaseQty != null &&
          purchaseQty > 0)) &&
      purchasePlanTarget(row)
  );
  const canDispatch = Boolean(
    allowed &&
      allocation.executable &&
      dispatchQty != null &&
      dispatchQty > 0 &&
      shippingPlanTarget(row)
  );
  const dispatchCartQuantity =
    canDispatch && dispatchQty != null ? dispatchQty : undefined;
  const dispatchModes = (
    [
      ["air", "空派"],
      ["kahang", "卡航"],
      ["sea", "海派"]
    ] as const
  ).filter(
    ([channel]) =>
      canDispatch && (allocation.allocation?.channels[channel] ?? 0) > 0
  );
  const dispatchCartChannel =
    dispatchModes.length === 1 ? dispatchModes[0][1] : undefined;
  const facts = decisionStockMetrics(row);
  const snapshotFba = row.snapshotFacts.fbaAvailable;
  const fba =
    typeof snapshotFba === "number" &&
    Number.isSafeInteger(snapshotFba) &&
    snapshotFba >= 0
      ? snapshotFba
      : null;
  const snapshotDailySales = row.snapshotFacts.dailySales;
  const snapshotStockDays = row.snapshotFacts.stockDays;
  const stockDays =
    typeof snapshotDailySales === "number" &&
    Number.isFinite(snapshotDailySales) &&
    snapshotDailySales > 0 &&
    typeof snapshotStockDays === "number" &&
    Number.isFinite(snapshotStockDays) &&
    snapshotStockDays >= 0
      ? snapshotStockDays
      : null;
  const transit =
    facts.find(metric => metric.key === "transit")?.quantity ?? null;
  const stock = facts.find(metric => metric.key === "warehouseBuying")?.parts;
  const progress = (stock?.buying ?? 0) > 0 || (transit ?? 0) > 0;
  const zero = fba === 0;
  const low =
    row.riskFlags.includes("low_cover") || row.riskFlags.includes("gap");
  const reason = !pageAllowed
    ? "历史快照仅供核对，请切换最新数据后办理。"
    : row.operationBlockedReason ||
      (held
        ? "建议暂缓，先核对观察结果与恢复条件。"
        : !advice
          ? row.executionAdviceNote ||
            "执行建议尚未完整匹配，先核实商品与备货依据。"
          : manualPurchase
            ? "已断货，系统新增采购建议为0；可在采购清单核对已有供应与交期，填写补采数量，不改变原建议。"
            : advice.procurement.status === "verify_supply_before_purchase"
              ? canDispatch
                ? "先核对现货发货；新增采购须先核实已有供应与交期。"
                : "已有供应或交期需要核实，确认后再安排新增采购。"
              : advice.procurement.status === "wait_consolidation"
                ? canDispatch
                  ? "先核对现货发货；新增采购需确认起订量与凑单条件。"
                  : "建议量未满足凑单条件，先核对起订量与供应。"
                : canDispatch && canPurchase
                  ? "现货发货与新增采购分开核对，分别加入对应清单。"
                  : canDispatch
                    ? "已有正式现货分配；发货清单将重新核对库存、占用与运输方式。"
                    : canPurchase
                      ? "已有正式新增采购建议；采购清单将重新核对数量与供应。"
                      : progress
                        ? "已有采购或发货在途，先核对交期、签收与后续衔接。"
                        : "当前没有可直接办理的正建议量，先核对库存与供应衔接。");
  const review = advice?.adviceValidity?.reviewOn;
  const orderDate = advice?.procurement.latestOrderDateWithoutNewSupply;
  const validDate = (value?: string | null) =>
    typeof value === "string" &&
    /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(value + "T00:00:00Z")) &&
    new Date(value + "T00:00:00Z").toISOString().slice(0, 10) === value;
  return {
    canPurchase,
    manualPurchase,
    canDispatch,
    purchaseQty,
    dispatchQty,
    dispatchCartQuantity,
    dispatchCartChannel,
    progress,
    needsVerify: !canPurchase && !canDispatch,
    label:
      canDispatch && canPurchase
        ? manualPurchase
          ? "发货 + 核对补采"
          : "发货 + 新增采购"
        : canDispatch
          ? "发现货"
          : canPurchase
            ? manualPurchase
              ? "核对补采"
              : "新增采购"
            : progress
              ? "跟进交期 / 签收"
              : "先核数据",
    priority: zero ? "已断货 · FBA 无可售" : low ? "优先核对" : "按计划核对",
    tone: zero
      ? ("danger" as const)
      : low
        ? ("warning" as const)
        : ("neutral" as const),
    reason,
    due: validDate(review)
      ? `复核日 ${review}`
      : validDate(orderDate)
        ? `采购参考日 ${orderDate}`
        : "交期待确认",
    dueNote:
      validDate(orderDate) && !validDate(review)
        ? "快照按无新增供应推算；已有供应衔接须重新核对"
        : "按已保存依据展示，不承诺实际到货时间",
    purchaseChannels: advice
      ? positiveChannelText(advice.procurement.formalChannels)
      : "渠道待核",
    dispatchChannels: allocation.valid
      ? positiveChannelText(allocation.allocation?.channels)
      : "渠道待核",
    fba,
    reserved:
      typeof row.reserved === "number" &&
      Number.isSafeInteger(row.reserved) &&
      row.reserved >= 0 &&
      row.reserved <= 1000000
        ? row.reserved
        : null,
    stockDays,
    transit,
    warehouse: stock?.warehouse ?? null,
    buying: stock?.buying ?? null,
    buyingUnit: stock?.buyingUnit || "件"
  };
}
