import type { PurchaseBatch } from "@/api/purchase-negotiation";

export type TrendGrain = "month" | "order";
export const trendGrains: { label: string; value: TrendGrain }[] = [
  { label: "按月", value: "month" },
  { label: "逐单", value: "order" }
];
export type TrendRow = {
  lines: PurchaseBatch[];
  key: string;
  label: string;
  period: string;
  quantity: number;
  amount: number | null;
  orders: number;
  order: string;
  suppliers: string;
  price: number | null;
  priceMin: number | null;
  priceMax: number | null;
  priceQuantity: number;
  priceAmount: number | null;
};
const DAY = 86400000;
const iso = (n: number) => new Date(n).toISOString().slice(0, 10);
function day(value?: string | null): number | null {
  const s = value?.slice(0, 10);
  if (!s || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return null;
  const n = Date.parse(s + "T00:00:00Z");
  return Number.isFinite(n) && iso(n) === s ? n : null;
}
function bucket(d: number) {
  return iso(d).slice(0, 7);
}
function bucketEnd(key: string) {
  const [y, m] = key.split("-").map(Number);
  return Date.UTC(y, m, 0);
}
const lineKey = (b: PurchaseBatch) => JSON.stringify([b.order_sn, b.item_id]);
const positive = (n: number | null | undefined) =>
  typeof n === "number" && Number.isFinite(n) && n > 0;

/** Quantity uses all suppliers. Comparable price remains server-selected;
 * actual price includes every valid priced line for historical observation.
 * Calendar buckets use order dates (never creation dates), month boundaries.
 * One purchase means one PO, even when that PO has multiple product lines.
 */
export function collaborationTrends(
  product: {
    batches?: PurchaseBatch[];
    price_points?: PurchaseBatch[];
    start?: string;
    end?: string;
  },
  grain: TrendGrain,
  priceBasis: "comparable" | "actual" = "comparable"
): TrendRow[] {
  if (!product.batches) return [];
  const unique = new Map<string, PurchaseBatch>();
  for (const b of product.batches || []) {
    if (
      b.status !== "已作废" &&
      day(b.order_time) !== null &&
      positive(b.quantity)
    )
      unique.set(lineKey(b), b);
  }
  const all = [...unique.values()].sort(
    (a, b) =>
      a.order_time!.localeCompare(b.order_time!) ||
      a.order_sn.localeCompare(b.order_sn)
  );
  const start =
    day(product.start) ?? (all.length ? day(all[0].order_time) : null);
  const end =
    day(product.end) ?? (all.length ? day(all.at(-1)!.order_time) : null);
  if (start === null || end === null || start > end) return [];
  const comparable = new Set((product.price_points || []).map(lineKey));
  const groups = new Map<string, PurchaseBatch[]>();
  if (grain !== "order") {
    // Full query coverage allows genuine zero-quantity periods; price remains missing.
    let cursor = start;
    while (cursor <= end) {
      const key = bucket(cursor);
      groups.set(key, []);
      cursor = bucketEnd(key) + DAY;
    }
  }
  for (const b of all) {
    const date = day(b.order_time)!;
    if (date < start || date > end) continue;
    const key = grain === "order" ? b.order_sn || lineKey(b) : bucket(date);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(b);
  }
  return [...groups].map(([key, lines]) => {
    const prices = lines.filter(
      b =>
        (priceBasis === "actual" || comparable.has(lineKey(b))) &&
        positive(b.price)
    );
    const priceQuantity = prices.reduce((sum, b) => sum + b.quantity!, 0);
    const periodStart =
      grain === "order"
        ? day(lines[0].order_time)!
        : Math.max(start, day(key.length === 7 ? key + "-01" : key)!);
    const periodEnd =
      grain === "order" ? periodStart : Math.min(end, bucketEnd(key));
    const partial =
      grain !== "order" &&
      (periodStart > day(key.length === 7 ? key + "-01" : key)! ||
        periodEnd < bucketEnd(key));
    const period =
      iso(periodStart) +
      (periodStart !== periodEnd ? " 至 " + iso(periodEnd) : "") +
      (partial ? "（非完整周期）" : "");
    const label =
      grain === "month"
        ? key.slice(5) + "月"
        : iso(periodStart).slice(5) +
          "\n" +
          (lines[0].order_sn?.slice(-5) || "待核单号");
    return {
      lines,
      key,
      label,
      period,
      quantity: lines.reduce((sum, b) => sum + b.quantity!, 0),
      amount: lines.every(
        b => typeof b.amount === "number" && Number.isFinite(b.amount)
      )
        ? lines.reduce((sum, b) => sum + b.amount!, 0)
        : null,
      orders: new Set(lines.map(b => b.order_sn || lineKey(b))).size,
      order: grain === "order" ? lines[0].order_sn || "未提供采购单号" : "",
      suppliers: [...new Set(lines.map(b => b.supplier).filter(Boolean))].join(
        "、"
      ),
      price: priceQuantity
        ? prices.reduce((sum, b) => sum + b.price! * b.quantity!, 0) /
          priceQuantity
        : null,
      priceMin: prices.length ? Math.min(...prices.map(b => b.price!)) : null,
      priceMax: prices.length ? Math.max(...prices.map(b => b.price!)) : null,
      priceQuantity,
      priceAmount:
        prices.length &&
        prices.every(
          b => typeof b.amount === "number" && Number.isFinite(b.amount)
        )
          ? prices.reduce((sum, b) => sum + b.amount!, 0)
          : null
    };
  });
}
