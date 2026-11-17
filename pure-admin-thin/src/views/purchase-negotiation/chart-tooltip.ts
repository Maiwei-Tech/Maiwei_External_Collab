import { businessNumber } from "../../utils/business-number.mjs";

export type TooltipPoint = {
  label: string;
  value: number | null;
  quantity?: number | null;
  amount?: number | null;
  order?: string;
  period?: string;
  orders?: number;
  priceMin?: number | null;
  priceMax?: number | null;
  suppliers?: string;
  note?: string;
};
const value = (n: number | null | undefined, unit: string) =>
  n == null || !Number.isFinite(n)
    ? "未取得"
    : `${businessNumber(n)} ${unit}`.trim();

/** Critical measures precede potentially long supplier names and notes. */
export function chartTooltip(
  point: TooltipPoint,
  price: boolean,
  unit: string,
  currency: string
) {
  const metrics = [
    { label: price ? "采购单价" : "采购数量", value: value(point.value, unit) },
    ...(price
      ? [{ label: "对应有价采购量", value: value(point.quantity, "采购单位") }]
      : []),
    {
      label: price ? "有价采购金额" : "采购金额",
      value: value(point.amount, currency)
    }
  ];
  const details = [
    point.period || point.label.replaceAll("\n", " "),
    point.order ? `采购单：${point.order}` : "",
    point.orders === undefined ? "" : `采购单数：${point.orders}单`,
    point.suppliers ? `供应商：${point.suppliers}` : "",
    price &&
    point.priceMin != null &&
    point.priceMax != null &&
    point.priceMin !== point.priceMax
      ? `原单价格范围：${value(point.priceMin, currency)}–${value(point.priceMax, currency)}`
      : "",
    point.note || ""
  ].filter(Boolean);
  return { metrics, details };
}

/** ECharts expects chart-local coordinates even when HTML is appended to body. */
export function chartTooltipPosition(
  point: number[],
  rect: { left: number; top: number },
  size: number[],
  viewport: number[]
) {
  const gap = 12;
  const x = rect.left + point[0],
    y = rect.top + point[1];
  const fit = (preferred: number, extent: number, bound: number) =>
    Math.max(gap, Math.min(preferred, bound - extent - gap));
  const left = fit(
    x + gap + size[0] > viewport[0] - gap ? x - size[0] - gap : x + gap,
    size[0],
    viewport[0]
  );
  const top = fit(
    y + gap + size[1] > viewport[1] - gap ? y - size[1] - gap : y + gap,
    size[1],
    viewport[1]
  );
  return [left - rect.left, top - rect.top];
}
