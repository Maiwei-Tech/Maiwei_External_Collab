import type { Match, MatchReference, Tournament } from "../../api/badminton";

export const clockTime = (value: string | null | undefined) =>
  value
    ? new Intl.DateTimeFormat("zh-CN", {
        timeZone: "Asia/Shanghai",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false
      }).format(new Date(value))
    : "待定";

export function matchStatus(match: Match): string {
  if (match.bye && match.state === "waiting") return "前轮胜者本轮轮空";
  const timing = match.timing;
  if (timing?.status === "playing") return `${timing.court} 号场 · 比赛中`;
  if (timing?.status === "resting")
    return `休息至 ${clockTime(timing.rest_until)}`;
  if (timing?.status === "busy") return "队员正在比赛";
  if (timing?.status === "available")
    return timing.can_start ? "可以安排开赛" : "等待空闲场地";
  return {
    bye: "轮空晋级",
    waiting:
      match.stage === "bronze"
        ? "等待半决赛负者"
        : match.stage === "quarterfinal"
          ? "等待小组出线名单"
          : "等待前轮胜者",
    ready: "待比赛",
    completed: "已结束"
  }[match.state];
}

export function resolveMatch(data: Tournament, ref: MatchReference | null) {
  if (!ref) return;
  const draw = data.draws?.find(d => d.id === ref.draw_id);
  const match = draw?.matches.find(m => m.node === ref.node);
  return draw && match ? { draw, match } : undefined;
}
