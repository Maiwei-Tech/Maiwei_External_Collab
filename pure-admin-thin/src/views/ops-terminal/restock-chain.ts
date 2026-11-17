/** 补货链路的纯展示函数(无 Vue 依赖,node --test 直接测)。 */
type SummaryLike = {
  status: string;
  latest?: string | null;
  daysLeft?: number | null;
  label?: string | null;
  kind?: string | null;
};

export const md = (iso?: string | null) => {
  if (!iso) return "";
  const [, m, d] = iso.slice(0, 10).split("-");
  return `${Number(m)}/${Number(d)}`;
};

export const chainKey = (sid: string, asin: string, sku: string) =>
  JSON.stringify([String(sid).trim(), asin.trim().toUpperCase(), sku.trim()]);

export function summaryText(item: SummaryLike) {
  if (item.status === "missed") return `已错过 · 补救走${item.label ?? ""}`;
  if (item.status !== "ok" || !item.latest) return "";
  const left = item.daysLeft === 0 ? "今天截止" : `还有 ${item.daysLeft} 天`;
  const verb = item.kind === "ship" ? "最晚发货" : "最晚下单";
  return `${verb} ${md(item.latest)} · ${item.label} · ${left}`;
}

export function summaryTone(item: SummaryLike): "warning" | "info" | "neutral" {
  if (item.status === "missed") return "neutral";
  return (item.daysLeft ?? 99) <= 3 ? "warning" : "info";
}

export const windowText = (row: { window: string; samples: number }) =>
  row.window === "param"
    ? `样本不足(${row.samples} 票),按参数`
    : `近 ${row.window} 天 ${row.samples} 票`;

export const purchaseSourceText = (p: { source: string; days: number }) =>
  ({
    manual: `运营填写 ${p.days} 天`,
    adopted: `已采纳建议 ${p.days} 天`,
    default: `默认 ${p.days} 天`
  })[p.source] ?? `${p.days} 天`;

export const basisText = (e: { basis: string }) =>
  ({ history: "按去年销量", category: "按品类推断", none: "未命中" })[
    e.basis
  ] ?? "";
