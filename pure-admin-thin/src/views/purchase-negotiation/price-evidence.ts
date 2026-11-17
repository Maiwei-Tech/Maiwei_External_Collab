import type { LinkedProduct, PurchaseBatch } from "@/api/purchase-negotiation";

type PriceContext = NonNullable<LinkedProduct["price_ranges"]>[number];

/** 只使用已下单、正价、同税费明细，按真实下单时间先后排序。 */
export function priceEvidence(
  batches: PurchaseBatch[],
  context?: PriceContext
) {
  if (!context) return [];
  return batches
    .filter(
      b =>
        b.order_time &&
        b.price !== null &&
        Number.isFinite(b.price) &&
        b.price > 0 &&
        b.is_tax === context.is_tax &&
        b.tax_rate === context.tax_rate
    )
    .map(batch => ({
      batch,
      time: Date.parse(batch.order_time!.replace(" ", "T"))
    }))
    .filter(point => Number.isFinite(point.time))
    .sort(
      (a, b) =>
        a.time - b.time ||
        a.batch.order_sn.localeCompare(b.batch.order_sn) ||
        String(a.batch.item_id).localeCompare(
          String(b.batch.item_id),
          undefined,
          { numeric: true }
        )
    );
}

/** 至少保留价格2%的上下文，避免极小价差被自动缩放夸大。 */
export function priceScale(values: number[]) {
  const valid = values.filter(value => Number.isFinite(value) && value > 0);
  if (!valid.length) return undefined;
  const min = Math.min(...valid),
    max = Math.max(...valid);
  const padding = Math.max((max - min) * 0.15, max * 0.02, 0.0001);
  return { min: Math.max(0, min - padding), max: max + padding };
}

/** 连续同价只保留起止原单；不丢失任何调价点或把回升合并成下降。 */
export function priceStageEndpoints<T extends { price: number }>(points: T[]) {
  return points.filter(
    (point, i) =>
      i === 0 ||
      i === points.length - 1 ||
      points[i - 1].price !== point.price ||
      points[i + 1].price !== point.price
  );
}
