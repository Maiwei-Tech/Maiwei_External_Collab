export function catalogRouteVisible(hash: string) {
  return hash.split("?")[0] === "#/supplier-catalog/index";
}
export function catalogTime(value?: string | null) {
  if (!value) return "未提供";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour12: false,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit"
      });
}
export function snapshotAge(value: string | undefined, now = Date.now()) {
  if (!value) return null;
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp) || timestamp > now + 300000) return null;
  return Math.max(0, Math.floor((now - timestamp) / 86400000));
}
export function pageConditions(
  draft: Record<string, string>,
  applied: Record<string, string>,
  page: number
) {
  return { ...(page > 1 ? applied : draft) };
}
