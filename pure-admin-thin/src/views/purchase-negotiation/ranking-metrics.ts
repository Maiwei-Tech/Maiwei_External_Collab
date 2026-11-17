import type { CandidateRank } from "@/api/purchase-collaboration";

export type RankMetric = "quantity" | "amount" | "delta";
export const rankKey = (
  row: Pick<CandidateRank, "sku" | "currency" | "supplier_id">
) => JSON.stringify([row.sku, row.currency, row.supplier_id]);
export function rankValue(row: CandidateRank, metric: RankMetric) {
  const value = metric === "delta" ? row.quantity_delta : row[metric];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}
export function rankCurrencies(rows: CandidateRank[]) {
  return [...new Set(rows.map(row => row.currency))].sort();
}
export function rankRows(
  rows: CandidateRank[],
  metric: RankMetric,
  currency: string
) {
  // Server already applies the full authorized/filter/sort scope. Keep that order.
  return metric === "amount"
    ? rows.filter(row => row.currency === currency)
    : rows;
}
