import type { Category, Player } from "@/api/badminton";

export function partnerProblem(
  self: Player | undefined,
  partner: Player,
  category: Category
): string {
  if (!self) return "当前账号不在在职员工名单中";
  if (self.id === partner.id) return "不能选择自己";
  if (self.staff_role) return "你已报名工作人员，不能兼任参赛";
  if (partner.staff_role) return "已报名工作人员";
  if (self.team_id) return "你已报名";
  if (partner.team_id) return "已报名";
  if (category === "mixed" && self.sex === partner.sex) return "混双需一男一女";
  if (
    category === "women" &&
    (self.sex !== "female" || partner.sex !== "female")
  )
    return "女双限两名女生";
  return "";
}

export function errorMessage(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })
    ?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : "请求未完成，请先刷新核对报名结果，再决定是否重试。";
}
