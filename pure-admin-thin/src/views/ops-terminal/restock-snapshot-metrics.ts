import type {
  RestockSnapshotMetrics,
  RestockSnapshotRisk
} from "../../api/restock-snapshot";
import type {
  OpsHomeSummary,
  OpsHomeSummaryActionGroup
} from "../../api/portal";

export const snapshotRiskOptions = [
  { risk: "pending", field: "needProcessSku", label: "需要处理（去重）" },
  { risk: "fba_zero", field: "fbaZeroSku", label: "FBA 无可售" },
  { risk: "low_cover", field: "lowCoverSku", label: "现货不足 15 天" },
  { risk: "gap", field: "gapSku", label: "预计到货断层" },
  { risk: "eta_unknown", field: "etaUnknownSku", label: "交期待确认" },
  { risk: "unestimable", field: "unestimableSku", label: "无法估算 / 待核" },
  { risk: "all", field: "skuCount", label: "全部快照" }
] as const;

export function snapshotNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
}

export function snapshotCount(value: unknown): string {
  const number = snapshotNumber(value);
  return number == null ? "待核实" : number.toLocaleString("zh-CN");
}

export function snapshotDate(value: unknown): string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value))
    return "";
  const parsed = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === value
    ? value
    : "";
}

export function snapshotRoute(
  date: unknown,
  risk: RestockSnapshotRisk = "pending"
) {
  const day = snapshotDate(date);
  return day ? `/ops-terminal/restock-snapshot?date=${day}&risk=${risk}` : "";
}

export function todayRestockRoute(
  date: unknown,
  risk: RestockSnapshotRisk = "pending"
) {
  const day = snapshotDate(date);
  if (!day || !snapshotRiskOptions.some(item => item.risk === risk)) return "";
  return `/amz/restock-workbench?purchaseView=today&restockRisk=${risk}&restockDate=${day}`;
}

export function snapshotGeneratedAt(metrics?: RestockSnapshotMetrics | null) {
  const start = metrics?.generatedAtStart?.replace("T", " ") ?? "";
  const end = metrics?.generatedAtEnd?.replace("T", " ") ?? "";
  if (!start && !end) return "生成时间未记录";
  return `生成 ${start || end}${start && end && start !== end ? ` ~ ${end}` : ""}`;
}

/** Only the new explicit snapshot contract can supply this count. */
export function snapshotPending(metrics?: RestockSnapshotMetrics | null) {
  return metrics?.available && snapshotDate(metrics.snapshotDate)
    ? snapshotNumber(metrics.summary?.needProcessSku)
    : null;
}

export function summaryActionGroups(
  summary?: OpsHomeSummary | null
): OpsHomeSummaryActionGroup[] {
  const groups = summary?.action_groups?.length
    ? summary.action_groups
    : (summary?.actions ?? []).map((item, index) => ({
        ...item,
        key: `legacy-${index}`,
        count: null,
        route: "/amz/merchandising"
      }));
  return groups.map(item => {
    if (item.key !== "restock" && item.tag !== "备货") return item;
    const restock = summary?.restock;
    const count = snapshotPending(restock);
    return {
      ...item,
      key: "restock",
      count,
      tone: count == null ? "info" : item.tone,
      route: count == null ? "" : snapshotRoute(restock?.snapshotDate),
      action: "查看快照",
      subtitle:
        count == null
          ? restock?.reason === "permission_denied"
            ? "当前账号无备货快照访问权限"
            : "铺货正式快照口径暂不可用，请刷新后重试"
          : `铺货 · ${restock.snapshotDate} · ${snapshotCount(count)} 商品行（去重） · 建议 ${snapshotCount(restock.summary?.suggestedTotalQty)} 件`
    };
  });
}
