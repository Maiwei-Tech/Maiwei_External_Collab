export const statuses: Record<string, string> = {
  submitted: "已提交",
  planned: "待开发",
  developing: "开发中",
  acceptance: "待验收",
  done: "已完成",
  returned: "已打回",
  cancelled: "已取消"
};
export const priorities: Record<string, string> = {
  low: "低",
  normal: "普通",
  high: "高",
  urgent: "紧急"
};
export const cycles: Record<string, string> = {
  once: "一次性",
  daily: "每天",
  weekly: "每周",
  monthly: "每月"
};
export const kinds: Record<string, string> = {
  communication: "沟通留档",
  time: "工时记录",
  feedback: "需求反馈",
  audit: "变更记录"
};
export const outcomes: Record<string, string> = {
  accepted: "验收通过",
  rework: "打回修改",
  comment: "补充反馈"
};
export const formatTime = (v: string | null | undefined) =>
  v ? v.replace("T", " ").slice(0, 16) : "—";
export const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
export const errorText = (e: any) =>
  typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : "操作失败，请检查填写内容或稍后重试";
