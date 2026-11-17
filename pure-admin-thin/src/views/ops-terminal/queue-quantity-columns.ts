import type { OpsProductRow } from "@/api/ops-terminal";
import { decisionStockMetrics, matchedAdvice } from "./decision-stock-metrics";
import {
  executionNumber,
  parseDispatchAllocation,
  validExecutionChannels
} from "./execution-advice";

const quantity = (value: unknown): value is number =>
  typeof value === "number" &&
  Number.isSafeInteger(value) &&
  value >= 0 &&
  value <= 1000000;
const positiveId = (value: unknown) =>
  typeof value === "number" && Number.isSafeInteger(value) && value > 0;
export function rawSnapshotAvailable(row: OpsProductRow) {
  const snapshotDate = row.snapshotDate?.trim() || "";
  const candidate = row as OpsProductRow & {
    restockId?: number;
    kind?: string;
  };
  const formalSource =
    (row.source === "restock_snapshot" &&
      (positiveId(row.id) || positiveId(candidate.restockId))) ||
    (row.source === "grade_snapshot" &&
      candidate.kind === "merged" &&
      positiveId(candidate.restockId) &&
      candidate.restockId === row.id);
  return (
    !row.executionAdvice &&
    formalSource &&
    [row.sid, row.shop, row.asin, row.sku, row.localSku].every(
      value => typeof value === "string" && Boolean(value.trim())
    ) &&
    /^\d{4}-\d{2}-\d{2}$/.test(snapshotDate) &&
    Number.isFinite(Date.parse(`${snapshotDate}T00:00:00Z`)) &&
    new Date(`${snapshotDate}T00:00:00Z`).toISOString().slice(0, 10) ===
      snapshotDate &&
    typeof row.generatedAt === "string" &&
    Boolean(row.generatedAt.trim()) &&
    Number.isFinite(Date.parse(row.generatedAt.replace(" ", "T"))) &&
    !["invalid", "identity_mismatch", "unsupported_version"].includes(
      row.executionAdviceStatus || ""
    ) &&
    !["identity_missing", "identity_conflict"].includes(
      row.blockingReason || ""
    )
  );
}

export function queueQuantityColumns(row: OpsProductRow, compact = false) {
  const advice = matchedAdvice(row);
  const hold =
    row.recommendationPending === true ||
    advice?.adviceValidity?.hold === true ||
    [
      "price_observation",
      "price_review_due",
      "price_evidence_missing"
    ].includes(advice?.procurement?.status || "") ||
    /调价观察|暂缓补货|暂缓采购|暂缓发货/.test(row.observationCategory || "");
  const purchasing = advice?.procurement;
  const raw = !hold && rawSnapshotAvailable(row);
  const purchase =
    advice &&
    !hold &&
    purchasing &&
    [
      "review_purchase",
      "wait_consolidation",
      "verify_supply_before_purchase"
    ].includes(purchasing.status) &&
    validExecutionChannels(purchasing.formalChannels)
      ? purchasing.formalChannels.total
      : raw && quantity(row.inputSuggestTotal)
        ? row.inputSuggestTotal
        : null;
  const allocation = advice && !hold ? parseDispatchAllocation(advice) : null;
  const local = [row.localAir, row.localKahang, row.localSea];
  const localTotal =
    raw && local.every(quantity)
      ? local.reduce((sum, value) => sum + value, 0)
      : null;
  const shipping = allocation?.valid
    ? allocation.allocation?.channels.total
    : quantity(localTotal)
      ? localTotal
      : null;
  const facts = decisionStockMetrics(row);
  const stock = facts.find(metric => metric.key === "warehouseBuying")?.parts;
  const currentWarehouse =
    "currentShippingWarehouseStatus" in row ||
    "currentShippingWarehouseQuantity" in row ||
    (row.source === "jingpu_listing" && Boolean(row.localOwnershipNote));
  const label = (name: string, value: number | null | undefined, unit = "件") => {
    if (compact && name !== "采购" && name !== "发货")
      return value == null ? "—" : `${executionNumber(value)}${unit === "件" ? "" : ` ${unit}`}`;
    return `${compact ? "建议" : ""}${name} ${value == null ? "—" : `${executionNumber(value)} ${unit}`}`;
  };
  return {
    purchase:
      typeof purchase === "number" && purchase > 0
        ? [label("采购", purchase)]
        : [
            label("采购中", stock?.buying, stock?.buyingUnit),
            label("本地仓可用", currentWarehouse ? stock?.warehouse : null)
          ],
    shipping:
      typeof shipping === "number" && shipping > 0
        ? [label("发货", shipping)]
        : [
            label(
              "发货中",
              facts.find(metric => metric.key === "transit")?.quantity
            ),
            label(
              "FBA可售",
              facts.find(metric => metric.key === "fba")?.quantity
            )
          ]
  };
}

export function queueStockout(row: OpsProductRow): boolean {
  if (
    ["identity_missing", "identity_conflict"].includes(row.blockingReason || "")
  )
    return false;
  const verifiedSource =
    row.inventoryEvidence?.available === true ||
    matchedAdvice(row) ||
    rawSnapshotAvailable(row);
  // Use the same verified FBA fact as the quantity column, never rounded coverage.
  return (
    Boolean(verifiedSource) &&
    decisionStockMetrics(row).find(metric => metric.key === "fba")?.quantity ===
      0
  );
}

export function queueRiskGap(row: OpsProductRow) {
  const advice = matchedAdvice(row);
  const allocation = advice ? parseDispatchAllocation(advice) : null;
  const timing = allocation?.valid ? allocation.allocation?.timing : null;
  return timing?.mode === "assume_dispatch_today" &&
    typeof timing.gapDays === "number" &&
    Number.isFinite(timing.gapDays) &&
    timing.gapDays >= 0
    ? timing.gapDays
    : null;
}

export function queueRiskValues(row: OpsProductRow) {
  const facts = decisionStockMetrics(row);
  const gap = queueRiskGap(row);
  return [
    facts.find(item => item.key === "daily7")!.valueLabel,
    facts.find(item => item.key === "coverage7")!.valueLabel,
    gap == null ? "—" : executionNumber(gap, 1)
  ];
}

export function queueRiskQuantities(row: OpsProductRow) {
  const facts = decisionStockMetrics(row);
  const gap = queueRiskGap(row);
  const metric = (key: "daily7" | "coverage7") => {
    const value = facts.find(item => item.key === key)!;
    return `${value.label} ${value.valueLabel}${value.unit ? ` ${value.unit}` : ""}`;
  };
  return [
    metric("daily7"),
    metric("coverage7"),
    `预计缺口 ${gap == null ? "—" : `${executionNumber(gap, 1)} 天`}`
  ];
}
