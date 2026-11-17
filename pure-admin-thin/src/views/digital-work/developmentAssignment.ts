import type { Demand, DevelopmentMember } from "@/api/digital-work";

export interface DevelopmentPlan {
  development_mode: "single" | "multiple";
  developers: { user_id: number | null; responsibility: string }[];
}
export function developmentPlan(row?: Demand | null): DevelopmentPlan {
  return {
    development_mode: row?.development_mode || "single",
    developers: (row?.developers || []).map(m => ({
      user_id: m.user_id,
      responsibility: m.responsibility
    }))
  };
}
export function checkedMembers(
  plan: DevelopmentPlan,
  ownerId: number
): DevelopmentMember[] {
  const members = plan.developers;
  if (members.some(m => !m.user_id)) throw new Error("请选择每一位开发人员");
  if (new Set(members.map(m => m.user_id)).size !== members.length)
    throw new Error("开发人员不可重复");
  if (
    plan.development_mode === "multiple" &&
    (members.length < 2 || !members.some(m => m.user_id === ownerId))
  )
    throw new Error("多人开发须包含主负责人及至少一位协作开发人");
  if (
    plan.development_mode === "multiple" &&
    members.some(m => !m.responsibility.trim())
  )
    throw new Error("请逐人填写承担的业务内容");
  return members.map(m => ({
    user_id: m.user_id!,
    responsibility: m.responsibility.trim()
  }));
}

export function membersForOwner(
  members: DevelopmentPlan["developers"],
  ownerId: number | null,
  mode: DevelopmentPlan["development_mode"],
  previousOwner?: number | null
): DevelopmentPlan["developers"] {
  if (!ownerId) return members;
  const selected = members.find(m => m.user_id === ownerId);
  if (mode === "single") {
    const previous = members.find(m => m.user_id === previousOwner);
    return [
      {
        user_id: ownerId,
        responsibility:
          selected?.responsibility ?? previous?.responsibility ?? ""
      }
    ];
  }
  // 更换主负责人只改变角色；旧负责人及其已填写的业务内容仍保留。
  return [
    selected || { user_id: ownerId, responsibility: "" },
    ...members.filter(m => m.user_id !== ownerId)
  ];
}
