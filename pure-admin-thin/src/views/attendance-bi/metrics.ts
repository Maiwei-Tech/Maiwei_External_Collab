export type MeasuredMetric = "late_count" | "leave_minutes" | "missing_count";

export function formatMeasuredValue(
  value: number | null | undefined,
  metric: MeasuredMetric,
  withUnit = false
) {
  if (value == null) return "待核实";
  const amount = metric === "leave_minutes" ? value / 60 : value;
  const unit = metric === "leave_minutes" ? "小时" : "次";
  return `${amount.toLocaleString("zh-CN", { maximumFractionDigits: 2 })}${withUnit ? ` ${unit}` : ""}`;
}

export function measuredPendingNote(
  value: number | null | undefined,
  pendingDays: number | null | undefined,
  unit: "天" | "人天" = "天"
) {
  if (!pendingDays) return "";
  return `${value == null ? "" : "另有 "}${pendingDays.toLocaleString("zh-CN")} ${unit}待核实`;
}
