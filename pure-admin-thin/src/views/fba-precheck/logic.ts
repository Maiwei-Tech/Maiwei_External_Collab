import type {
  CheckStatus,
  PrecheckItem,
  PrecheckResult
} from "@/api/fba-precheck";

export interface ResultRow {
  item: PrecheckItem;
  result?: PrecheckResult;
}
export type ResultFilter = CheckStatus | "all" | "attention";
export const labels: Record<CheckStatus, string> = {
  blocked: "发现问题",
  review: "需要复核",
  unknown: "未完成检查",
  pass: "未发现问题"
};
export const tones = {
  blocked: "danger",
  review: "warning",
  unknown: "neutral",
  pass: "success"
} as const;

export function matches(row: ResultRow, filter: ResultFilter, search: string) {
  const status = row.result?.status ?? "unknown";
  if (
    filter === "attention"
      ? status === "pass"
      : filter !== "all" && status !== filter
  )
    return false;
  const haystack = [
    row.item.sku,
    row.item.name,
    row.item.msku,
    row.item.fnsku,
    row.result?.amazon_asin,
    row.result?.amazon_fnsku,
    ...findings(row).map(check => `${check.message} ${check.action}`)
  ].join(" ");
  return haystack.toLowerCase().includes(search.trim().toLowerCase());
}

export const findings = (row: ResultRow) =>
  row.result?.checks.filter(check => check.status !== "pass") ?? [];

export function reportCsv(shop: string, rows: ResultRow[]) {
  const cell = (value: unknown) => {
    let text = String(value ?? "");
    if (/^[\s]*[=+\-@]/u.test(text)) text = `'${text}`;
    return `"${text.replaceAll('"', '""')}"`;
  };
  const lines: unknown[][] = [
    [
      "店铺",
      "原表行号",
      "SKU",
      "品名",
      "MSKU",
      "计划 FNSKU",
      "计划 ASIN",
      "计划件数",
      "Amazon ASIN",
      "Amazon FNSKU",
      "检查结论",
      "检查是否完整",
      "检查时间（北京时间）",
      "检查详情与建议",
      "范围"
    ]
  ];
  for (const { item, result } of rows) {
    lines.push([
      shop,
      item.row_number,
      item.sku,
      item.name,
      item.msku,
      item.fnsku,
      item.asin,
      item.quantity,
      result?.amazon_asin,
      result?.amazon_fnsku,
      result ? labels[result.status] : "尚未检查",
      result?.complete ? "完整" : "未完成",
      result?.checked_at,
      result?.checks
        .map(
          check =>
            `${check.label}：${labels[check.status]}；${check.message}${check.action ? `；建议：${check.action}` : ""}${check.codes.length ? `；${check.codes.join("、")}` : ""}`
        )
        .join("\n") ?? "尚未查询 Amazon",
      "商品资料及当前入仓资格预检；未检查实物包装、运输外箱、装箱数量、账户库容和正式货件方案"
    ]);
  }
  return "\uFEFF" + lines.map(line => line.map(cell).join(",")).join("\r\n");
}
