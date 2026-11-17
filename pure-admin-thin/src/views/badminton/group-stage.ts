import type {
  Category,
  Draw,
  Match,
  PhysicalAssignment,
  Team
} from "../../api/badminton";

export const GROUP_FORMAT = "group-three-round-robin-unique-slots-v3";
export const PREVIOUS_GROUP_FORMAT = "group-three-round-robin-best-runners-v2";
export const isThreeTeamGroupFormat = (format?: string) =>
  format === GROUP_FORMAT || format === PREVIOUS_GROUP_FORMAT;
export const GROUPS: { name: string; count: number; category: Category }[] = [
  ...["E", "F", "G", "H", "I", "J"].map(name => ({
    name,
    count: 3,
    category: "women" as const
  })),
  ...["A", "B", "C", "D"].map(name => ({
    name,
    count: 3,
    category: "mixed" as const
  }))
];
export const drawSlots = (category: Category) =>
  GROUPS.filter(g => g.category === category).flatMap(g =>
    Array.from({ length: g.count }, (_, index) => `${g.name}${index + 1}`)
  );

export function assignmentProblem(
  teams: Team[],
  assignments: PhysicalAssignment[]
): string {
  if (
    teams.filter(t => t.category === "women").length !== 18 ||
    teams.filter(t => t.category === "mixed").length !== 12
  )
    return "本赛制需要女双 18 队、混双 12 队；请先核对名单，人数不符不能发布。";
  if (assignments.length !== teams.length || assignments.some(a => !a.slot))
    return "请为全部 30 支队伍登记现场抽到的队号。";
  if (new Set(assignments.map(a => a.team_id)).size !== teams.length)
    return "存在重复登记的队伍，请核对。";
  if (new Set(assignments.map(a => a.slot)).size !== assignments.length)
    return "同一个队号被重复登记，请核对现场签球。";
  for (const a of assignments) {
    const team = teams.find(t => t.id === a.team_id);
    if (!team || !drawSlots(team.category).includes(a.slot))
      return "队号与参赛项目不一致：混双使用 A–D 组，女双使用 E–J 组。";
  }
  return "";
}

export const matchCode = (match: Match) => match.code ?? `M${match.node}`;
export const scoringLabel = (match: Match) =>
  match.rule.wins_required === 3
    ? "五局三胜"
    : match.rule.wins_required === 2
      ? "三局两胜"
      : "一局定胜负";
export const groupTeamSlot = (draw: Draw | undefined, id: number | null) =>
  draw?.groups?.flatMap(g => g.slots).find(s => s.team_id === id)?.slot;

export function sourceLabel(match: Match, side: number): string {
  const source = match.sources[side];
  if (!source) return "待定";
  if ("seed" in source) return source.label;
  if ("group" in source)
    return `${source.group} 组${source.rank === 1 ? "第一" : "第二"}`;
  if ("node" in source)
    return `M${source.node} ${source.outcome === "loser" ? "负者" : "胜者"}`;
  return match.stage ? "等待小组排名" : "轮空";
}
