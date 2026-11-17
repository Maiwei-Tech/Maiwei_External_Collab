import type { WatchRow } from "@/api/puhuo-weekly-trend";

const money = (value: number) =>
  `¥${Math.round(value).toLocaleString("zh-CN")}`;

/** 跨站点没有合并考核线，必须读取各站自己的月龄与目标。 */
export function assessmentTargetText(
  absolute: WatchRow["absolute"] | null | undefined,
  month: number | null,
  stage: "current" | "next" = "current"
): string {
  if (!absolute) return "考核数据待加载";
  if (absolute.assessment_configured === false) return "仅展示，不设考核标准";
  if (absolute.site_assessments?.length) {
    return absolute.site_assessments
      .map(site => {
        const target = site[stage];
        if (target.status !== "ready" || target.minimum == null)
          return `${site.site}：${target.reason || "目标待核"}`;
        return `${site.site} M${target.month ?? "—"} · 考核下限 ${money(target.minimum)}`;
      })
      .join("；");
  }
  const target =
    stage === "current" ? absolute.current_target : absolute.next_target;
  if (target == null)
    return stage === "current"
      ? absolute.target_reason === "尚未进入 M1"
        ? "考核前观察期"
        : absolute.target_reason || "考核目标待核"
      : "下月目标待核";
  const age = stage === "current" ? month : absolute.next_assess_month;
  return `考核月 M${age ?? "—"} · 考核下限 ${money(target)}${target === 0 ? "（不亏即过）" : ""}`;
}

export function cohortSummary(row: WatchRow | null | undefined): {
  main: string;
  sub: string;
} {
  if (!row) return { main: "—", sub: "同批数据待加载" };
  if (row.absolute?.assessment_configured === false)
    return { main: "—", sub: "仅展示，不参与考核排名" };
  if (row.absolute?.site_assessments?.length)
    return { main: "—", sub: "分站考核，不参与合并排名" };
  if (row.absolute?.target_status === "待核")
    return { main: "—", sub: "目标待核，暂不参与考核排名" };
  const cohort = row.cohort;
  const peers = Number(cohort?.peers || 0);
  if (peers < 3 || !cohort?.rank)
    return { main: "—", sub: `样本不足 · 同批 ${peers} 人（需至少 3 人）` };
  return {
    main: `${cohort.rank} / ${peers}`,
    sub: `同批 ${cohort.cohort_label || `M${cohort.assess_month ?? "—"}`}`
  };
}
