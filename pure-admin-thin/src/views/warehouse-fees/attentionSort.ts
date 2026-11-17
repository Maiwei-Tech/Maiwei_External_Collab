export type FeeSortKey = "amount" | "maxRatio";
export type FeeSortOrder = "ascending" | "descending";

function numeric(value: unknown): number | null {
  if (value == null || String(value).trim() === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

/** Sort the entire filtered result before pagination; never mutate source data. */
export function sortAttention<T extends Record<string, any>>(
  rows: T[],
  key: FeeSortKey = "amount",
  order: FeeSortOrder = "descending"
): T[] {
  return [...rows].sort((a, b) => {
    const left = numeric(a[key]);
    const right = numeric(b[key]);
    if (left === null && right !== null) return 1;
    if (right === null && left !== null) return -1;
    if (left !== null && right !== null && left !== right)
      return (left - right) * (order === "ascending" ? 1 : -1);
    return (
      String(a.sku || "").localeCompare(String(b.sku || ""), "zh-CN") ||
      String(a.id || "").localeCompare(String(b.id || ""), "zh-CN", {
        numeric: true
      })
    );
  });
}
