import type { OpsActionLog, OpsProductRow } from "@/api/ops-terminal";
import { parseDispatchAllocation } from "./execution-advice";

/** 供应风险独立于经营状态；内部观察记录不能表示货物已发出。 */
export function supplyRisks(
  row: OpsProductRow,
  latestLog?: OpsActionLog | null,
  reviewDate?: string | null
) {
  const advice = row.executionAdvice;
  const risks: Array<{ key: string; label: string; shortLabel: string; tone: "danger" | "warning" }> = [];
  if (!advice) return risks;
  const allocation = parseDispatchAllocation(advice);
  const depletion = advice.inventory.depletionWithoutNewSupply;
  const due = (reviewDate || latestLog?.nextDate || "").slice(0, 10);
  if (depletion && /^\d{4}-\d{2}-\d{2}$/.test(due) && due > depletion) {
    risks.push({ key: "review-conflict", label: `复盘 ${due} 晚于预计售罄 ${depletion}`, shortLabel: "复盘偏晚", tone: "danger" });
  }
  const timing = allocation.valid ? allocation.allocation?.timing : null;
  if (timing?.mode === "assume_dispatch_today" && Number(timing.gapDays) > 0) {
    risks.push({ key: "supply-gap", label: `假设今天发出，预计衔接缺口 ${timing.gapDays} 天`, shortLabel: `预计缺口 ${timing.gapDays} 天`, tone: "danger" });
  }
  if (allocation.executable) {
    risks.push({ key: "dispatch", label: `待安排发货 ${allocation.allocation!.channels.total} 件`, shortLabel: "待发货", tone: "warning" });
  }
  return risks;
}
