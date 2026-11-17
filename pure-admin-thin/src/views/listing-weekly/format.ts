export const statusNames: Record<string, string> = {
  collecting: "取数中",
  waiting: "等待数据",
  blocked: "需要处理",
  ready: "分析完成",
  no_alerts: "无异常提醒",
  sent: "已发送",
  unknown: "发送结果未知",
  sending: "发送中",
  verify_pending: "等待回读核验",
  pending_send: "等待发送",
  pending: "等待发送",
  rejected: "发送已阻止",
  complete: "已齐备",
  missing: "尚未获取",
  new: "待获取",
  creating: "创建待确认",
  requested: "报表获取中"
};
export function tone(
  status: string
): "success" | "warning" | "danger" | "brand" | "neutral" {
  if (["sent", "no_alerts", "complete"].includes(status)) return "success";
  if (["blocked", "unknown", "rejected"].includes(status)) return "danger";
  if (["waiting", "verify_pending", "missing"].includes(status))
    return "warning";
  return "neutral";
}
export const formatTime = (value?: string) =>
  value
    ? new Date(value).toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false
      })
    : "—";
export function messageOf(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })
    ?.response?.data?.detail;
  return typeof detail === "string" ? detail : "读取失败，请稍后重试";
}
export function comparison(
  old?: number | null,
  current?: number | null,
  unit = ""
) {
  return old == null || current == null
    ? "数据未齐"
    : `${old.toLocaleString("zh-CN", { maximumFractionDigits: 1 })}${unit} → ${current.toLocaleString("zh-CN", { maximumFractionDigits: 1 })}${unit}`;
}
