import type { GroupStanding, Match } from "../../api/badminton";

export function groupFixtures(group: GroupStanding, matches: Match[]) {
  const rows = matches
    .filter(m => m.stage === "group" && m.group === group.name)
    .sort(
      (a, b) => (a.group_round ?? 0) - (b.group_round ?? 0) || a.node - b.node
    );
  return rows.map((match, index) => {
    const playing = new Set(
      rows
        .filter(m => m.group_round === match.group_round)
        .flatMap(m => m.teams)
    );
    return {
      match,
      number: index + 1,
      resting: group.slots.filter(s => !playing.has(s.team_id))
    };
  });
}

export function groupProgress(group: GroupStanding, matches: Match[]) {
  if (group.qualified) return "排名已确定";
  if (group.completed) return "待处理同分";
  return matches.some(
    m => m.state === "completed" || m.timing?.status === "playing"
  )
    ? "比赛进行中"
    : "尚未开赛";
}

export function groupScore(match: Match) {
  if (match.method === "forfeit") {
    const score =
      match.effective_scores?.[0] ??
      (match.winner_id === match.teams[0] ? [11, 0] : [0, 11]);
    return `弃权 · 技术比分 ${score.join(" : ")}`;
  }
  return match.scores.length
    ? match.scores.map(s => s.join(" : ")).join(" / ")
    : "VS";
}
