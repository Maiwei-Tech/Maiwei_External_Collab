import type { OpsProductRow, OpsQueueItem } from "@/api/ops-terminal";

export type RestockChoice = "yes" | "no" | "";
export function buildRestockRemark(choice: RestockChoice, reason: string) {
  if (choice !== "yes" && choice !== "no") throw new Error("请选择是否继续备货");
  const value = reason.trim();
  if (!value) throw new Error("请填写原因");
  if (value.length > 160) throw new Error("原因不能超过160字");
  return `[备货备注] 是否继续备货：${choice === "yes" ? "是" : "否"}；原因：${value}`;
}
export function parseRestockRemark(note: string | null | undefined) {
  const match = note?.match(/^\[备货备注\] 是否继续备货：(是|否)；原因：([\s\S]+)$/);
  return match ? { choice: (match[1] === "是" ? "yes" : "no") as RestockChoice,
    label: match[1] === "是" ? "继续备货" : "不备货／不采购", reason: match[2] } : null;
}
export function latestRestockRemark(row: OpsQueueItem) {
  if (row.restockRemark) return row.restockRemark;
  const records = [row.latestActionLog, ...(row.feedbackHistory || [])].filter(Boolean)
    .sort((a, b) => (b!.createdAt || "").localeCompare(a!.createdAt || ""));
  for (const record of records) {
    const remark = parseRestockRemark(record!.note);
    if (remark) return { ...remark, createdBy: record!.createdBy || "", createdAt: record!.createdAt };
  }
  return null;
}
export function restockRemarkWrite(row: OpsProductRow, note: string) {
  const latest = (row as OpsQueueItem).latestActionLog;
  const action = latest?.action || "观察";
  const nextDate = latest?.nextDate || "";
  return {
    opsSuggestedAirQty: row.inputSuggestAir ?? 0,
    opsSuggestedKahangQty: row.inputSuggestKahang ?? 0,
    opsSuggestedSeaQty: row.inputSuggestSea ?? 0,
    opsActualAdvice: `[等级处理] 动作:${action}; 下次:${nextDate || "-"}; 备注:${note}`,
    stageAction: action, stageNextDate: nextDate, stageNote: note
  };
}
