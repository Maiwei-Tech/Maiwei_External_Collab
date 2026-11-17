import type { OpsProductRow } from "@/api/ops-terminal";

export interface DecisionStockMetric {
  key: "fba" | "transit" | "warehouseBuying" | "daily7" | "coverage7";
  label: string;
  valueLabel: string;
  compactValueLabel?: string;
  quantity?: number | null;
  parts?: { warehouse: number | null; buying: number | null; buyingUnit: string };
  unit: string;
  caption: string;
}

const quantity = (value: unknown): value is number =>
  typeof value === "number" &&
  Number.isSafeInteger(value) &&
  value >= 0 &&
  value <= 1000000;
const number = (value: number | null, digits = 0) =>
  value == null
    ? "—"
    : value.toLocaleString("zh-CN", { maximumFractionDigits: digits });
const text = (value: unknown) =>
  typeof value === "string" ? value.trim() : "";
const stamp = (value: unknown) => text(value).replace(" ", "T");
const date = (value: unknown) =>
  /^\d{4}-\d{2}-\d{2}$/.test(text(value)) &&
  Number.isFinite(Date.parse(`${value}T00:00:00Z`)) &&
  new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value;

export function matchedAdvice(row: OpsProductRow) {
  const advice = row.executionAdvice;
  const identity = advice?.identity;
  const source = advice?.source;
  const table =
    source?.scope === "puhuo"
      ? "restock_suggestion_daily_snapshot"
      : source?.scope === "jingpu"
        ? "restock_jingpu_suggestion_daily_snapshot"
        : "";
  if (
    !advice ||
    advice.version !== "restock-execution-v1" ||
    advice.mode !== "execution_read_model" ||
    advice.formalQuantitiesChanged !== false ||
    source?.realtimeVerified !== false ||
    !table ||
    source.table !== table ||
    !stamp(source.generatedAt) ||
    !Number.isFinite(Date.parse(stamp(source.generatedAt))) ||
    !Number.isSafeInteger(identity?.snapshotId) ||
    !identity ||
    (identity.snapshotId || 0) <= 0 ||
    !date(identity.snapshotDate) ||
    (row.executionAdviceStatus && row.executionAdviceStatus !== "available") ||
    [
      [identity.shop, row.shop],
      [identity.asin, row.asin],
      [identity.sellerSku, row.sku],
      [identity.localSku, row.localSku]
    ].some(
      ([left, right]) =>
        !text(left) ||
        !text(right) ||
        text(left).toLowerCase() !== text(right).toLowerCase()
    )
  )
    return null;
  return advice;
}

export function decisionStockMetrics(
  row: OpsProductRow
): DecisionStockMetric[] {
  const advice = matchedAdvice(row);
  const snapshot = `备货快照 ${advice?.identity.snapshotDate || text(row.snapshotDate) || "日期待核"}`;
  const precision = row.source === "jingpu_listing";
  const inventory = row.inventoryEvidence;
  // A newly failed read supersedes a known snapshot. No reserved quantity is added.
  const fbaValue = inventory
    ? inventory.available === true && quantity(row.fba)
      ? row.fba
      : null
    : precision || row.source === "listing_search"
      ? null
      : advice
        ? quantity(advice.inventory?.immediateSellable)
          ? advice.inventory.immediateSellable
          : null
        : !row.executionAdvice && quantity(row.fba)
          ? row.fba
          : null;
  const fbaSource = inventory
    ? inventory.note || "当前 FBA 库存待核"
    : precision || row.source === "listing_search"
      ? "FBA 库存尚未取得"
      : snapshot;
  const transit =
    inventory?.available !== false &&
    quantity(row.fbaInboundShipped) &&
    quantity(row.fbaInboundReceiving) &&
    quantity(row.fbaInboundShipped + row.fbaInboundReceiving)
      ? row.fbaInboundShipped + row.fbaInboundReceiving
      : null;
  const daily7 = quantity(row.s7) ? row.s7 / 7 : null;
  const shared = inventory?.shared === true;
  const sharedSalesKnown = row.panEu === true && row.panEuSalesComplete === true;
  const coverage7 =
    (!shared || sharedSalesKnown) && fbaValue != null && daily7 != null && daily7 > 0
      ? fbaValue / daily7
      : null;

  const hasCurrentWarehouse =
    "currentShippingWarehouseQuantity" in row ||
    "currentShippingWarehouseStatus" in row;
  const warehouse = hasCurrentWarehouse
    ? ["available", "unavailable"].includes(
        row.currentShippingWarehouseStatus || ""
      ) && quantity(row.currentShippingWarehouseQuantity)
      ? row.currentShippingWarehouseQuantity
      : null
    : row.source !== "listing_search" && quantity(row.local)
      ? row.local
      : null;
  const currentLocal =
    !hasCurrentWarehouse && precision && Boolean(row.localOwnershipNote);
  const warehouseSuffix =
    warehouse == null
      ? ""
      : hasCurrentWarehouse
        ? "件"
        : currentLocal
          ? "件（本店）"
          : "件（快照）";
  const warehouseSource = hasCurrentWarehouse
    ? warehouse == null
      ? row.currentShippingStockReason || "仓库可用量尚未取得完整结果"
      : "仓库当前净可用库存"
    : currentLocal
      ? row.localOwnershipNote!
      : `${snapshot}本地库存`;

  const basis = advice?.procurement?.calculationEvidence;
  const matchedBasis =
    basis?.version === "snapshot-procurement-basis-v1" &&
    ["available", "partial"].includes(basis.status) &&
    basis.source?.mode === "saved_snapshot" &&
    basis.source.snapshotId === advice?.identity.snapshotId &&
    basis.source.snapshotDate === advice?.identity.snapshotDate &&
    basis.source.table === advice?.source.table &&
    stamp(basis.source.generatedAt) === stamp(advice?.source.generatedAt) &&
    ["parent_sets", "pieces"].includes(basis.quantityUnit);
  const purchases =
    matchedBasis && Array.isArray(basis?.deductions)
      ? basis.deductions.filter(item => item?.key === "purchasing")
      : [];
  const currentPurchase = precision && Boolean(row.purchaseOwnershipNote);
  const evidencePurchase = purchases.length === 1 ? purchases[0] : null;
  const buying = currentPurchase
    ? quantity(row.buying)
      ? row.buying
      : null
    : evidencePurchase
      ? quantity(evidencePurchase.quantity)
        ? evidencePurchase.quantity
        : null
      : row.source !== "listing_search" && quantity(row.buying)
        ? row.buying
        : null;
  const buyingUnit =
    !currentPurchase &&
    evidencePurchase &&
    basis?.quantityUnit === "parent_sets"
      ? "套"
      : "件";
  const buyingSuffix =
    buying == null
      ? ""
      : `${buyingUnit}${currentPurchase || (precision && !evidencePurchase) ? "（本店）" : "（快照）"}`;
  const buyingSource =
    currentPurchase || (precision && !evidencePurchase)
      ? row.purchaseOwnershipNote ||
        "本店采购未入库量；运营公共采购不分摊到店铺"
      : evidencePurchase && basis?.quantityUnit === "parent_sets"
        ? `${snapshot}采购中，按主品套数`
        : `${snapshot}采购中`;
  const observation =
    advice?.adviceValidity?.hold === true &&
    [
      "price_observation",
      "price_review_due",
      "price_evidence_missing"
    ].includes(advice.procurement?.status)
      ? "；调价观察，调价后需求待验证"
      : "";

  return [
    {
      key: "fba",
      label: "FBA可用",
      valueLabel: number(fbaValue),
      quantity: fbaValue,
      unit: fbaValue == null ? "" : "件",
      caption: `${fbaSource}；不含预留`
    },
    {
      key: "transit",
      label: "在途",
      valueLabel: number(transit),
      quantity: transit,
      unit: transit == null ? "" : "件",
      caption:
        transit == null
          ? inventory?.available === false
            ? inventory.note || "在途数量读取失败"
            : "已发在途或入库中数量未取得"
          : "已发在途 + 入库中，不含计划入库"
    },
    {
      key: "warehouseBuying",
      label: "仓库库存 + 采购中",
      valueLabel: `仓库 ${number(warehouse)}${warehouseSuffix} · 采购中 ${number(buying)}${buyingSuffix}`,
      compactValueLabel: `仓库 ${number(warehouse)}${warehouse == null ? "" : "件"} · 采购中 ${number(buying)}${buying == null ? "" : buyingUnit}`,
      parts: { warehouse, buying, buyingUnit },
      unit: "",
      caption: `${warehouseSource}；${buyingSource}；分别展示，不相加`
    },
    {
      key: "daily7",
      label: "7天日均",
      valueLabel: number(daily7, 2),
      unit: daily7 == null ? "" : "件/天",
      caption: daily7 == null ? "近7天销量未取得" : "近7天销量 ÷ 7"
    },
    {
      key: "coverage7",
      label: "7天日均可售天数",
      valueLabel: number(coverage7, 1),
      unit: coverage7 == null ? "" : "天",
      caption: `${
        shared && !sharedSalesKnown
          ? "共享库存池不能用单店销量估算覆盖天数"
          : daily7 === 0
            ? "近7天暂无销量，暂无法估算可售天数"
            : coverage7 == null
              ? "FBA可用量或近7天销量待核"
              : "FBA可用 ÷ 7天日均，仅计算FBA现货"
      }${observation}`
    }
  ];
}
