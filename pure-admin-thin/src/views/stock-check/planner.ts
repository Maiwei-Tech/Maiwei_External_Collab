import type {
  StockBreakdown,
  StockItem,
  StockPart,
  StockQuantityExportRow,
  StockWeight
} from "@/api/stock-check";
import { inventorySourceText } from "./sources";
import {
  appendReservationNote,
  comboSupplyNote,
  hasProcessingReservation,
  processingReference,
  processingReservationNote,
  stockLockNote
} from "./reservations";

const skuCollator = new Intl.Collator("zh-CN", { numeric: true });

export type SortField =
  | "sku"
  | "available"
  | "available_signed"
  | "signed_quantity"
  | "transit"
  | "purchase_plan_quantity"
  | "planned"
  | "weight_g"
  | "length_cm"
  | "width_cm"
  | "height_cm"
  | "volume_weight_kg"
  | "chargeable_weight_kg";

export interface PlannerFilters {
  keyword: string;
  store: string;
  productType: "all" | "normal" | "combo";
  quantity:
    | "all"
    | "available"
    | "planned"
    | "purchase_planned"
    | "purchase_review";
  excludedOnly?: boolean;
}

export interface PlannerItem extends StockItem {
  selected?: boolean;
  excluded?: boolean;
  weight_g?: number | null;
  length_cm?: number | null;
  width_cm?: number | null;
  height_cm?: number | null;
  volume_weight_kg?: number | null;
  chargeable_weight_kg?: number | null;
}

export interface ShipmentWeightTotal {
  kg: number;
  knownSkus: number;
  missingSkus: number;
  missingUnits: number;
}

export interface ShipmentTotals {
  selectedSkus: number;
  plannedSkus: number;
  plannedUnits: number;
  unplannedSkus: number;
  gross: ShipmentWeightTotal;
  volume: ShipmentWeightTotal;
  chargeable: ShipmentWeightTotal;
}

/** Identify overlapping recipes in the actual shipment selection, without allocating stock. */
export function sharedShipmentComponents(items: PlannerItem[]): {
  sku: string;
  products: string[];
}[] {
  const uses = new Map<string, Set<string>>();
  for (const item of items) {
    if (
      item.selected !== true ||
      item.excluded ||
      !positivePlanned(item.planned)
    )
      continue;
    const components = item.combo
      ? item.parts.filter(part => part.per_set > 0).map(part => part.sku)
      : [item.sku];
    for (const sku of components) {
      const products = uses.get(sku) ?? new Set<string>();
      products.add(item.sku);
      uses.set(sku, products);
    }
  }
  return [...uses]
    .filter(([, products]) => products.size > 1)
    .map(([sku, products]) => ({ sku, products: [...products] }));
}

function positiveFinite(value: number | null | undefined): value is number {
  return value != null && Number.isFinite(value) && value > 0;
}

function positivePlanned(value: number | null): value is number {
  return Number.isInteger(value) && Number(value) > 0;
}

/** Summarize the entire selection, regardless of filters or pagination. */
export function shipmentTotals(items: PlannerItem[]): ShipmentTotals {
  const emptyWeight = (): ShipmentWeightTotal => ({
    kg: 0,
    knownSkus: 0,
    missingSkus: 0,
    missingUnits: 0
  });
  const totals: ShipmentTotals = {
    selectedSkus: 0,
    plannedSkus: 0,
    plannedUnits: 0,
    unplannedSkus: 0,
    gross: emptyWeight(),
    volume: emptyWeight(),
    chargeable: emptyWeight()
  };
  for (const item of items) {
    if (item.selected !== true || item.excluded) continue;
    totals.selectedSkus += 1;
    if (!positivePlanned(item.planned)) {
      totals.unplannedSkus += 1;
      continue;
    }
    totals.plannedSkus += 1;
    totals.plannedUnits += item.planned;
    const gross = positiveFinite(item.weight_g) ? item.weight_g / 1000 : null;
    const volume = positiveFinite(item.volume_weight_kg)
      ? item.volume_weight_kg
      : null;
    const chargeable =
      positiveFinite(gross) && volume != null ? Math.max(gross, volume) : null;
    for (const [total, weight] of [
      [totals.gross, gross],
      [totals.volume, volume],
      [totals.chargeable, chargeable]
    ] as const) {
      const subtotal = weight == null ? null : weight * item.planned;
      if (!positiveFinite(subtotal)) {
        total.missingSkus += 1;
        total.missingUnits += item.planned;
        continue;
      }
      total.kg += subtotal;
      total.knownSkus += 1;
    }
  }
  return totals;
}

/** Keep full precision for comparison and sorting; missing measurements stay unknown. */
export function freightWeights(
  measurements:
    | Pick<StockWeight, "weight_g" | "length_cm" | "width_cm" | "height_cm">
    | undefined,
  divisor: number | undefined
): { volume_weight_kg: number | null; chargeable_weight_kg: number | null } {
  const dimensions = [
    measurements?.length_cm,
    measurements?.width_cm,
    measurements?.height_cm
  ];
  const validDivisor = Number.isInteger(divisor) && Number(divisor) > 0;
  const complete = dimensions.every(positiveFinite);
  const volume =
    validDivisor && complete
      ? (Number(dimensions[0]) *
          Number(dimensions[1]) *
          Number(dimensions[2])) /
        Number(divisor)
      : null;
  const volume_weight_kg =
    volume != null && Number.isFinite(volume) ? volume : null;
  const weight = measurements?.weight_g;
  const chargeable_weight_kg =
    volume_weight_kg != null && positiveFinite(weight)
      ? Math.max(weight / 1000, volume_weight_kg)
      : null;
  return { volume_weight_kg, chargeable_weight_kg };
}

/** Explain missing inputs without substituting zero or discarding known dimensions. */
export function freightWeightReason(
  measurement: StockWeight | undefined,
  divisor: number | undefined,
  kind: "volume" | "chargeable"
): string {
  if (!measurement) return "未查询";
  if (measurement.status === "error") return "查询失败";
  if (!Number.isInteger(divisor) || Number(divisor) <= 0)
    return "请填正整数系数";
  const missing: string[] = [];
  if (kind === "chargeable" && !positiveFinite(measurement.weight_g))
    missing.push("毛重");
  for (const [field, label] of [
    ["length_cm", "长"],
    ["width_cm", "宽"],
    ["height_cm", "高"]
  ] as const) {
    if (!positiveFinite(measurement[field])) missing.push(label);
  }
  return missing.length ? "缺少" + missing.join("、") : "";
}

/** Do not display a small positive weight as zero after rounding. */
export function formatWeightKg(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "未知";
  return value > 0 && value < 0.001 ? "<0.001" : value.toFixed(3);
}

export function availableSigned(stock: StockItem | StockPart): number | null {
  if (stock.combo_supply)
    return stock.combo_supply.status === "ready"
      ? stock.combo_supply.available_signed
      : null;
  if (stock.available_signed !== undefined) return stock.available_signed;
  if ("combo" in stock && stock.combo) {
    return stock.transit || stock.parts.some(part => part.transit)
      ? null
      : stock.available;
  }
  return stock.transit && !stock.breakdown
    ? null
    : stock.available + (stock.breakdown?.signed ?? 0);
}

/** Pure signed stock is independent of available stock; old incomplete combo results stay unknown. */
export function signedQuantity(stock: StockItem | StockPart): number | null {
  if (stock.combo_supply)
    return stock.combo_supply.status === "ready"
      ? stock.combo_supply.signed_quantity
      : null;
  if (stock.signed_quantity !== undefined) return stock.signed_quantity;
  if ("combo" in stock && stock.combo) {
    return stock.transit || stock.parts.some(part => part.transit) ? null : 0;
  }
  return stock.transit && !stock.breakdown
    ? null
    : (stock.breakdown?.signed ?? 0);
}

/** A pending purchase plan is separate from stock; uncertain quantities stay unknown. */
export function purchasePlanQuantity(
  stock: StockItem | StockPart
): number | null {
  const value = stock.purchase_plan_quantity;
  return stock.purchase_plan_status === "ready" &&
    typeof value === "number" &&
    Number.isFinite(value) &&
    value >= 0
    ? value
    : null;
}

/** Export the filtered, sorted snapshot across all pages, including collapsed children.
 * Selection and exclusion affect shipping only; the latter remains an explicit marker.
 */
export function quantityExportRows(
  items: PlannerItem[],
  detailText: (detail: StockBreakdown | null, unit?: string) => string,
  includePurchasePlans = false
): StockQuantityExportRow[] {
  return items.flatMap(item => {
    const row = (
      stock: StockItem | StockPart,
      child: boolean
    ): StockQuantityExportRow => ({
      sku: stock.sku,
      name: child ? "" : (item.name ?? ""),
      kind: child ? "组合子件" : item.combo ? "组合品" : "普通品",
      parent_sku: child ? item.sku : "",
      per_set: child ? (stock as StockPart).per_set : null,
      warehouse: item.warehouse,
      // 子件回包没有店铺归属，不能把母品的 listing 归属当成子件归属。
      stores: child ? "" : (item.stores ?? []).join("、"),
      known: stock.known,
      excluded: item.excluded === true,
      ...(stock.combo_supply?.status === "review"
        ? { quantity_review: true }
        : {}),
      available_signed: availableSigned(stock),
      available: stock.combo_supply
        ? stock.combo_supply.finished_quantity
        : stock.available,
      signed_quantity: signedQuantity(stock),
      transit: stock.combo_supply?.status === "review" ? null : stock.transit,
      inventory_available_sources: inventorySourceText(stock, "available"),
      inventory_transit_sources: inventorySourceText(stock, "transit"),
      locked: stock.locked ?? null,
      stock_lock_note: stockLockNote(stock),
      ...(includePurchasePlans
        ? {
            purchase_plan_quantity: purchasePlanQuantity(stock),
            purchase_plan_status: stock.purchase_plan_status ?? "unavailable",
            purchase_plan_note: stock.purchase_plan_note ?? "采购计划未查询"
          }
        : {}),
      breakdown_note: appendReservationNote(
        stock,
        !child && item.uneven
          ? "子件不齐，详见子件行"
          : stock.transit && !stock.breakdown
            ? "未拆分在途明细"
            : detailText(stock.breakdown, !child && item.combo ? " 套" : " 件")
      )
    });
    return [row(item, false), ...item.parts.map(part => row(part, true))];
  });
}

/** Collapse only fully zero child groups; incomplete quantities remain visible. */
export function defaultCollapsedPartSkus(items: StockItem[]): string[] {
  return items
    .filter(
      item =>
        item.parts.length > 0 &&
        item.parts.every(
          part =>
            part.available === 0 &&
            !(part.locked && part.locked > 0) &&
            part.transit === 0 &&
            signedQuantity(part) === 0 &&
            availableSigned(part) === 0 &&
            ((part.purchase_plan_status === undefined &&
              part.purchase_plan_quantity === undefined) ||
              purchasePlanQuantity(part) === 0)
        )
    )
    .map(item => item.sku);
}

/** Null quantities are unknown and always sort last, in either direction. */
export function filterAndSort(
  items: PlannerItem[],
  filters: PlannerFilters,
  sort: { field: SortField | ""; order: "ascending" | "descending" | null }
): PlannerItem[] {
  const keyword = filters.keyword.trim().toLocaleLowerCase();
  const filtered = items.filter(item => {
    if (
      keyword &&
      !`${item.sku} ${item.name ?? ""}`.toLocaleLowerCase().includes(keyword)
    )
      return false;
    if (filters.store && !item.stores?.includes(filters.store)) return false;
    if (filters.excludedOnly && !item.excluded) return false;
    if (filters.productType === "combo" && !item.combo) return false;
    if (filters.productType === "normal" && item.combo) return false;
    if (filters.quantity === "available" && !(availableSigned(item)! > 0))
      return false;
    if (filters.quantity === "planned" && !(item.planned! > 0)) return false;
    if (
      filters.quantity === "purchase_planned" &&
      ![item, ...item.parts].some(stock => purchasePlanQuantity(stock)! > 0)
    )
      return false;
    if (
      filters.quantity === "purchase_review" &&
      ![item, ...item.parts].some(
        stock =>
          stock.purchase_plan_status === "review" ||
          stock.purchase_plan_status === "unavailable"
      )
    )
      return false;
    return true;
  });
  if (!sort.field || !sort.order) return filtered;
  const field = sort.field;
  const direction = sort.order === "ascending" ? 1 : -1;
  const value = (stock: PlannerItem) => {
    if (field === "available_signed") return availableSigned(stock);
    if (field === "signed_quantity") return signedQuantity(stock);
    if (field === "purchase_plan_quantity") return purchasePlanQuantity(stock);
    if (field === "available" && stock.combo_supply)
      return stock.combo_supply.finished_quantity;
    if (field === "transit" && stock.combo_supply?.status === "review")
      return null;
    return stock[field];
  };
  return filtered
    .map((item, index) => ({ item, index }))
    .sort((left, right) => {
      const a = value(left.item);
      const b = value(right.item);
      if (a == null || b == null) {
        if (a == null && b == null) return left.index - right.index;
        return a == null ? 1 : -1;
      }
      const delta =
        typeof a === "string"
          ? skuCollator.compare(a, String(b))
          : Number(a) - Number(b);
      return delta * direction || left.index - right.index;
    })
    .map(entry => entry.item);
}

/** Apply to the filtered snapshot, across every page; hidden rows stay intact. */
export function fillPlanned(
  items: PlannerItem[],
  current: Record<string, number | null>,
  reservationCoverage?: "ready" | "review" | "unavailable"
): {
  planned: Record<string, number | null>;
  filled: number;
  unknown: number;
  reservationReview: number;
} {
  const planned = { ...current };
  let filled = 0;
  let unknown = 0;
  let reservationReview = 0;
  for (const item of items) {
    if (item.selected !== true || item.excluded) continue;
    if (item.combo_supply) {
      const quantity = availableSigned(item);
      if (quantity === null) unknown += 1;
      else {
        planned[item.sku] = Math.max(0, Math.floor(quantity));
        filled += 1;
      }
      continue;
    }
    const reserved = hasProcessingReservation(item);
    const reference = processingReference(item);
    const uncheckedIncoming =
      !item.processing_reservation &&
      reservationCoverage === "unavailable" &&
      [item, ...item.parts].some(
        stock => stock.transit > 0 || (signedQuantity(stock) ?? 0) > 0
      );
    if ((reserved && reference === null) || uncheckedIncoming) {
      reservationReview += 1;
      continue;
    }
    const quantity = reserved ? reference : availableSigned(item);
    if (quantity == null || !Number.isFinite(quantity)) {
      unknown += 1;
      continue;
    }
    planned[item.sku] = Math.max(0, Math.floor(quantity));
    filled += 1;
  }
  return { planned, filled, unknown, reservationReview };
}

export function exportItems(items: PlannerItem[], targetStore?: string) {
  return items
    .filter(
      item =>
        item.selected === true &&
        !item.excluded &&
        positivePlanned(item.planned)
    )
    .map(item => {
      const matches = item.mappings?.filter(
        mapping => mapping.store === targetStore
      );
      const pairs = matches
        ? [
            ...new Map(
              matches.map(mapping => [
                `${mapping.msku}\0${mapping.fnsku}`,
                mapping
              ])
            ).values()
          ]
        : [];
      const fallback =
        !item.mapping_ambiguous &&
        (!targetStore ||
          (item.stores?.length === 1 && item.stores[0] === targetStore));
      const mapping =
        targetStore && item.mappings
          ? pairs.length === 1
            ? pairs[0]
            : null
          : fallback
            ? item
            : null;
      return {
        sku: item.sku,
        name: item.name ?? "",
        planned: item.planned as number,
        msku: mapping?.msku ?? "",
        fnsku: mapping?.fnsku ?? "",
        product_type: item.combo ? "组合" : "普通",
        ...(hasProcessingReservation(item) ||
        item.combo_supply ||
        item.locked > 0 ||
        item.parts.some(part => (part.locked ?? 0) > 0)
          ? {
              processing_reservation_note: [
                comboSupplyNote(item),
                processingReservationNote(item, true),
                stockLockNote(item),
                ...item.parts
                  .filter(part => (part.locked ?? 0) > 0)
                  .map(part => `${part.sku}：${stockLockNote(part)}`)
              ]
                .filter(Boolean)
                .join("\n")
                .slice(0, 4000)
            }
          : {})
      };
    });
}

/** Sort only exportable rows; filtering the full sorted list produces the same stable order. */
export function sortedExportItems(
  items: PlannerItem[],
  sort: Parameters<typeof filterAndSort>[2],
  targetStore?: string
) {
  return exportItems(
    filterAndSort(
      items.filter(
        item =>
          item.selected === true &&
          !item.excluded &&
          positivePlanned(item.planned)
      ),
      { keyword: "", store: "", productType: "all", quantity: "all" },
      sort
    ),
    targetStore
  );
}

/** Stop on a failed upstream batch, while a partially missing catalog can continue. */
export function weightBatchFailed(
  items: Pick<StockWeight, "status">[]
): boolean {
  return items.length > 0 && items.every(item => item.status === "error");
}
