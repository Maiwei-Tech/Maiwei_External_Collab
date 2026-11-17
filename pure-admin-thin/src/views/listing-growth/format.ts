export const statusNames: Record<string, string> = {
  collecting: "扫描未完成",
  blocked: "需要处理",
  ready: "扫描完成",
  no_alerts: "无翻倍产品",
  sent: "已发送",
  unknown: "发送结果未知",
  sending: "发送中",
  verify_pending: "等待回读核验",
  pending_send: "等待发送",
  pending: "等待发送",
  rejected: "发送已阻止"
};
export function tone(
  status: string
): "success" | "warning" | "danger" | "neutral" {
  if (["sent", "no_alerts"].includes(status)) return "success";
  if (["blocked", "unknown", "rejected"].includes(status)) return "danger";
  if (status === "verify_pending") return "warning";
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
