export const cyclePhases: Record<string, string> = {
  intake: "提交至分配",
  preparation: "分配至开工 / 返工准备",
  development: "开发至交付",
  feedback: "交付至反馈",
  supplement: "需求补充"
};
export function duration(value: number | null | undefined): string {
  if (value == null) return "—";
  if (value < 60) return value > 0 ? "不足1分钟" : "0分钟";
  const minutes = Math.floor(value / 60);
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  return `${days ? days + "天 " : ""}${hours ? hours + "小时 " : ""}${minutes % 60 ? (minutes % 60) + "分钟" : ""}`.trim();
}
