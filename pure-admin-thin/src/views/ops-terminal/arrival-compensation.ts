import type {
  ArrivalCompensation,
  ArrivalExceptionRecord
} from "@/api/arrival-compensation";

const sourceSheets = [
  {
    id: 1,
    name: "2026新品异常",
    token: "demoexternalidentifier0002",
    sheet: "0losYN"
  },
  {
    id: 2,
    name: "亚马逊异常",
    token: "demoexternalidentifier0001",
    sheet: "0waXYC"
  }
] as const;
const quantity = (value: unknown): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0;

export function arrivalExceptionUrl(
  record: Pick<
    ArrivalExceptionRecord,
    "source_url" | "source_id" | "source_row"
  >
): string {
  const source = sourceSheets.find(source => source.id === record.source_id);
  if (
    !source ||
    !Number.isSafeInteger(record.source_row) ||
    record.source_row <= 0
  )
    return "";
  try {
    const url = new URL(record.source_url);
    return url.protocol === "https:" &&
      url.hostname === "ocn8fa9lymm6.feishu.cn" &&
      !url.port &&
      !url.username &&
      !url.password &&
      !url.hash &&
      url.pathname === `/sheets/${source.token}` &&
      url.searchParams.get("sheet") === source.sheet &&
      url.searchParams.get("range") ===
        `A${record.source_row}:V${record.source_row}` &&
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

export function arrivalExceptionTime(value: string | null | undefined): string {
  if (!value || !/(?:Z|[+-]\d{2}:\d{2})$/i.test(value)) return "未取得同步时间";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "未取得同步时间";
  return (
    new Intl.DateTimeFormat("zh-CN", {
      timeZone: "Asia/Shanghai",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false
    }).format(date) + "（北京时间）"
  );
}

export function arrivalExceptionQuantity(
  record: ArrivalExceptionRecord
): string {
  if (record.quantity_scope === "merged")
    return `合并登记 ${quantity(record.merged_bad_quantity) ? record.merged_bad_quantity : "未填写"}，未拆到SKU`;
  if (record.quantity_status !== "present" || !quantity(record.bad_quantity))
    return record.quantity_status === "missing"
      ? "不良数未填写"
      : "不良数无效，待核对";
  return record.scope === "component"
    ? `子件不良 ${record.bad_quantity} 件`
    : `不良数 ${record.bad_quantity}`;
}

export function arrivalExceptionReview(record: ArrivalExceptionRecord): string {
  const reasons: string[] = [];
  if (record.scope === "component") reasons.push("子件参考，不计母品不良数");
  if (record.scope === "reference")
    reasons.push("组合关联待核，不计母品不良数");
  if (record.kind === "needs_review")
    reasons.push(record.purchase_order ? "本次签收关联待核" : "采购单未填写");
  if (record.quantity_scope === "merged") reasons.push("合并数量未拆分到单SKU");
  else if (record.quantity_status === "missing") reasons.push("不良数未填写");
  else if (
    record.quantity_status !== "present" ||
    !quantity(record.bad_quantity)
  )
    reasons.push("不良数需核对");
  return reasons.join("；");
}

export function arrivalExceptionSources(report: ArrivalCompensation) {
  return sourceSheets.map(source => {
    const sync = report.exceptionSync?.sources.find(
      sync => sync.source_id === source.id
    );
    const summary = report.sourceSummaries?.find(
      summary => summary.source_id === source.id
    );
    const status = sync?.status ?? "unavailable";
    const records = [
      ...new Map(
        (report.records ?? [])
          .filter(record => record.source_id === source.id)
          .map(record => [record.source_row, record])
      ).values()
    ];
    const readable = status === "ready" || status === "stale";
    return {
      id: source.id,
      name: sync?.source_name || source.name,
      status,
      syncedAt: sync?.synced_at,
      records: readable ? records : [],
      knownQuantity:
        readable &&
        summary &&
        summary.numericRowCount > 0 &&
        quantity(summary.registeredBadQuantity)
          ? summary.registeredBadQuantity
          : null,
      reviewCount: readable && summary ? summary.reviewRowCount : null
    };
  });
}
