import type { StockQueryLine } from "@/api/stock-check";

export interface IgnoredSkuRow {
  line: number;
  text: string;
  reason: string;
}

export interface ParsedSkuLines {
  lines: StockQueryLine[];
  ignoredRows: IgnoredSkuRow[];
  duplicates: number;
  skipped: number;
  blankRows: number;
}

const CJK = /\p{Script=Han}/u;
const COLUMN_SEPARATOR = /[\t,，;；]/;
const EMPTY_ROW = /^[\s\u200B-\u200D\u2060]*$/u;
const INVISIBLE_CHARACTER = /[\u200B-\u200D\u2060\uFEFF]/u;

/**
 * 每行取首列，后续列（包括数量）不进入查询；空首列不能由后列补位。
 * 普通空白与 BOM 只整理边界，SKU 内部不可见字符明确提示，不静默改码。
 */
export function parseLines(raw: string): ParsedSkuLines {
  const lines: StockQueryLine[] = [];
  const ignoredRows: IgnoredSkuRow[] = [];
  const seen = new Set<string>();
  let duplicates = 0;
  let skipped = 0;
  let blankRows = 0;

  if (!raw) return { lines, ignoredRows, duplicates, skipped, blankRows };

  raw.split(/\r\n|[\r\n]/).forEach((row, key) => {
    if (EMPTY_ROW.test(row)) {
      blankRows += 1;
      return;
    }
    const firstColumn = row.split(COLUMN_SEPARATOR, 1)[0].trim();
    const sku = firstColumn.split(/[^\S\uFEFF]+/, 1)[0];
    const reason = !sku
      ? "首列为空"
      : INVISIBLE_CHARACTER.test(sku)
        ? "SKU 含不可见字符"
        : CJK.test(sku) || sku.toUpperCase() === "SKU" || sku.length > 64
          ? "表头或无效 SKU"
          : "";
    if (reason) {
      skipped += 1;
      ignoredRows.push({ line: key + 1, text: row.trim(), reason });
      return;
    }
    if (seen.has(sku)) {
      duplicates += 1;
      ignoredRows.push({ line: key + 1, text: sku, reason: "重复 SKU" });
      return;
    }
    seen.add(sku);
    lines.push({ sku, qty: null });
  });

  return { lines, ignoredRows, duplicates, skipped, blankRows };
}

/** 将识别后的有效 SKU 整理成可再次粘贴的单列；不保留数量或其他列。 */
export function cleanPastedSkus(raw: string): string {
  return parseLines(raw)
    .lines.map(line => line.sku)
    .join("\n");
}
