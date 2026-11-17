import type { StockException, StockExceptionSync } from "@/api/stock-check";

const sources = {
  1: {
    name: "2026新品异常",
    token: "demoexternalidentifier0002",
    sheet: "0losYN"
  },
  2: {
    name: "亚马逊异常",
    token: "demoexternalidentifier0001",
    sheet: "0waXYC"
  }
};

function sourceId(value: unknown): 1 | 2 | undefined {
  return value === undefined || value === 1 ? 1 : value === 2 ? 2 : undefined;
}

export function exceptionSourceName(record: Pick<StockException, "source_id">) {
  const id = sourceId(record.source_id);
  return id ? sources[id].name : "未知来源";
}

export function exceptionRecordKey(
  record: Pick<StockException, "source_id" | "source_row">
) {
  return `${sourceId(record.source_id) ?? "unknown"}/${record.source_row}`;
}

/** A source row is unique within its sheet; the same row in another sheet is a separate record. */
export function uniqueExceptionRecords(records: StockException[]) {
  return [
    ...new Map(
      records.map(record => [exceptionRecordKey(record), record])
    ).values()
  ];
}

/** Only a configured source + sheet + row pair can become a clickable link, including restored drafts. */
export function safeExceptionUrl(
  value: unknown,
  sourceRow?: number,
  source?: unknown
): string {
  if (typeof value !== "string") return "";
  const id = sourceId(source);
  if (!id) return "";
  const config = sources[id];
  try {
    const url = new URL(value);
    const range = /^A([1-9]\d*):V\1$/.exec(url.searchParams.get("range") ?? "");
    return url.protocol === "https:" &&
      url.hostname === "ocn8fa9lymm6.feishu.cn" &&
      !url.port &&
      !url.username &&
      !url.password &&
      !url.hash &&
      url.pathname === `/sheets/${config.token}` &&
      url.searchParams.get("sheet") === config.sheet &&
      range &&
      Number.isSafeInteger(Number(range[1])) &&
      (sourceRow === undefined || Number(range[1]) === sourceRow) &&
      url.searchParams.getAll("sheet").length === 1 &&
      url.searchParams.getAll("range").length === 1 &&
      [...url.searchParams.keys()].every(
        key => key === "sheet" || key === "range"
      )
      ? url.href
      : "";
  } catch {
    return "";
  }
}

function hasKnownQuantity(record: StockException): boolean {
  return (
    sourceId(record.source_id) !== undefined &&
    record.quantity_scope === "row" &&
    record.quantity_status === "present" &&
    typeof record.bad_quantity === "number" &&
    Number.isSafeInteger(record.bad_quantity) &&
    record.bad_quantity >= 0
  );
}

/** Only PO + SKU matches with valid, source-specific row quantities contribute to labelled bad quantity. */
export function exceptionSummary(records: StockException[]) {
  const matched = records.filter(record => record.kind === "matched");
  const matchedSources = new Set(
    matched.map(record => sourceId(record.source_id))
  );
  const missing = matched.filter(
    record => record.quantity_scope === "row" && !hasKnownQuantity(record)
  ).length;
  const merged = matched.filter(
    record => record.quantity_scope === "merged"
  ).length;
  const needsReview = records.filter(
    record => record.kind === "needs_review"
  ).length;
  return {
    matched: matched.length,
    // Different sheets have no common event ID; summing their quantities could double-count a report.
    quantity:
      matchedSources.size > 1
        ? null
        : matched.reduce(
            (sum, record) =>
              sum + (hasKnownQuantity(record) ? (record.bad_quantity ?? 0) : 0),
            0
          ),
    known: matched.filter(hasKnownQuantity).length,
    missing,
    merged,
    needsReview,
    review: missing + merged + needsReview
  };
}

/** Preserve quantities per source instead of silently adding potentially duplicated reports. */
export function exceptionQuantityLabel(
  records: StockException[],
  unit: string
) {
  const ids = [...new Set(records.map(record => sourceId(record.source_id)))];
  const groups = ids.map(id => ({
    id,
    summary: exceptionSummary(
      records.filter(record => sourceId(record.source_id) === id)
    )
  }));
  const known = groups.filter(group => group.summary.known);
  return known
    .map(
      ({ id, summary }) =>
        `${ids.length > 1 ? `${id ? sources[id].name : "未知来源"} · ` : ""}不良 ${summary.quantity} ${unit}`
    )
    .join("；");
}

export function exceptionReviewDescription(records: StockException[]): string {
  const summary = exceptionSummary(records);
  const parts: string[] = [];
  if (summary.missing) parts.push(`不良数未填写或需核对 ${summary.missing} 条`);
  if (summary.merged) parts.push(`合并登记未拆分到 SKU ${summary.merged} 条`);
  if (summary.needsReview)
    parts.push(`同 SKU 待核对参考 ${summary.needsReview} 条`);
  return parts.join("；");
}

export function exceptionSyncNotice(sync?: StockExceptionSync): string {
  if (!sync) return "异常标注状态未知，请重新查询后核对。";
  if (sync.sources === undefined && sync.status === "ready")
    return "上次结果仅核对2026新品异常，亚马逊异常尚未核对，请重新查询。";
  if (sync.sources !== undefined) {
    if (
      !Array.isArray(sync.sources) ||
      sync.sources.some(
        source =>
          !source ||
          ![1, 2].includes(source.source_id) ||
          !["ready", "stale", "never", "unavailable"].includes(source.status)
      ) ||
      new Set(sync.sources.map(source => source.source_id)).size !==
        sync.sources.length
    ) {
      return "异常来源状态需核对，请重新查询后核对。";
    }
    const incomplete = ([1, 2] as const).flatMap(id => {
      const state = sync.sources?.find(source => source.source_id === id);
      const name = sources[id].name;
      if (!state || state.status === "never") return [`${name}尚未同步`];
      if (state.status === "unavailable") return [`${name}暂时无法读取`];
      if (state.status === "stale") return [`${name}同步未完成或已过期`];
      return [];
    });
    if (incomplete.length)
      return `${incomplete.join("；")}。已有标注仅供参考，请核对未完成来源的原表。`;
  }
  if (sync.status === "never") return "异常表尚未同步，本次未核对异常记录。";
  if (sync.status === "unavailable")
    return "异常记录暂时无法读取，本次未完成异常核对。";
  if (sync.status === "stale")
    return "异常表同步暂未成功，当前标注来自上次同步，请核对原表。";
  return "";
}
