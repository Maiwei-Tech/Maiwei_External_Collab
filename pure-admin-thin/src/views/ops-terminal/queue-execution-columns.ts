import type { OpsProductRow } from "@/api/ops-terminal";
import { decisionStockMetrics, matchedAdvice } from "./decision-stock-metrics";
import { parseDispatchAllocation, validExecutionChannels } from "./execution-advice";
import { procurementBasisFor } from "./procurement-basis";
import { rawSnapshotAvailable } from "./queue-quantity-columns";

const count = (value: unknown): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0 && value <= 1000000;
const number = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);

export function submittedShippingSummary(row: OpsProductRow) {
  const plans = row.submittedShippingPlans;
  const current = plans?.status === "available" && plans.scope === "shop_local_sku" && count(plans.quantity);
  const snapshot = count(row.planAirQty) && count(row.planSeaQty) ? row.planAirQty + row.planSeaQty : null;
  return {
    quantity: current ? plans.quantity : snapshot,
    label: current ? "已提交待审批" : "快照已提交计划",
    checkedAt: current ? plans.checkedAt : row.generatedAt || row.snapshotDate || "",
    snapshotQuantity: snapshot,
    snapshotAt: row.generatedAt || row.snapshotDate || "",
    note: current ? plans.note : "当前计划未取得，按原快照展示；不代表已发货",
    records: current ? plans.records : [],
  };
}

/** Read-only projection. Unknown quantities stay null; no new purchasing or allocation rules. */
export function queueExecutionColumns(row: OpsProductRow) {
  const facts = decisionStockMetrics(row);
  const advice = matchedAdvice(row);
  const savedBasis = advice?.procurement?.calculationEvidence;
  const basis =
    savedBasis?.source && savedBasis.checks && savedBasis.formalChannels
      ? procurementBasisFor(row)
      : { evidence: null, channelsVerified: false, note: "" };
  const allocation = advice ? parseDispatchAllocation(advice) : null;
  const hold =
    Boolean(row.executionStop) ||
    row.recommendationPending === true ||
    advice?.adviceValidity?.hold === true ||
    ["price_observation", "price_review_due", "price_evidence_missing"].includes(
      advice?.procurement.status || "",
    ) ||
    /调价观察|暂缓补货|暂缓采购|暂缓发货/.test(row.observationCategory || "");
  const raw = !hold && rawSnapshotAvailable(row);
  const purchasing = advice?.procurement;
  const purchase = row.executionStop ? 0 :
    !hold &&
    purchasing &&
    [
      "review_purchase",
      "verify_supply_before_purchase",
      "wait_consolidation",
      "no_new_purchase",
    ].includes(purchasing.status) &&
    validExecutionChannels(purchasing.formalChannels) &&
    (purchasing.status !== "no_new_purchase" || purchasing.formalChannels.total === 0)
      ? purchasing.formalChannels.total
      : raw && count(row.inputSuggestTotal)
        ? row.inputSuggestTotal
        : null;
  const rawChannels = [row.localAir, row.localKahang, row.localSea];
  const shipping = row.executionStop ? { air: 0, kahang: 0, sea: 0 } :
    !hold && allocation?.valid
      ? allocation.allocation!.channels
      : raw && rawChannels.every(count)
        ? { air: rawChannels[0]!, kahang: rawChannels[1]!, sea: rawChannels[2]! }
        : { air: null, kahang: null, sea: null };
  const warehouse = facts.find((item) => item.key === "warehouseBuying")!.parts!;
  let signed = allocation?.valid ? allocation.allocation!.availableSigned : null;
  // The raw receipt count is not a dispatchable balance (e.g. 101 signed, 100 already planned).
  if ("currentShippingStockStatus" in row) {
    signed =
      signed != null &&
      ["available", "unavailable"].includes(row.currentShippingStockStatus || "") &&
      count(row.currentShippingStockQuantity)
        ? Math.min(
            signed,
            row.currentShippingStockQuantity,
            count(row.currentShippingSignedQuantity) ? row.currentShippingSignedQuantity : signed,
          )
        : null;
  }
  const profit = row.profitEvidence;
  const unitProfit = profit
    ? profit.available === true && number(profit.unitProfitCny)
      ? profit.unitProfitCny
      : null
    : number(row.profitCny)
      ? row.profitCny
      : null;
  const margin =
    profit?.available === true &&
    number(profit.margin)
      ? profit.margin * 100
      : profit?.available === true &&
          number(profit.profitCny) &&
          number(profit.revenueCny) &&
          profit.revenueCny > 0
        ? (profit.profitCny / profit.revenueCny) * 100
        : null;
  return {
    fba: facts.find((item) => item.key === "fba")!,
    daily: facts.find((item) => item.key === "daily7")!,
    coverage: facts.find((item) => item.key === "coverage7")!,
    transit: facts.find((item) => item.key === "transit")!,
    local: warehouse.warehouse,
    buying: warehouse.buying,
    buyingUnit: warehouse.buyingUnit,
    signed,
    purchase,
    purchaseUnit: basis.evidence?.quantityUnit === "parent_sets" ? "套" : "件",
    shipping,
    submittedShipping: submittedShippingSummary(row),
    submitted: count(row.currentShippingReservedQuantity)
      ? row.currentShippingReservedQuantity
      : null,
    targetDays: basis.evidence?.targetDays ?? advice?.procurement.targetDays ?? null,
    basis,
    unitProfit,
    margin,
    profitPeriod:
      profit?.periodStart && profit.periodEnd ? `${profit.periodStart} 至 ${profit.periodEnd}` : "",
    profitNote: profit?.note || (row.marginSource === "order_profit_sync"
      ? "领星订单利润；同口径数据未取得"
      : "快照单件毛利；未提供同口径毛利率"),
  };
}
