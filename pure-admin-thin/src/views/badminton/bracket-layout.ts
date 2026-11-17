import type { Draw, Match } from "../../api/badminton";

export type Half = "all" | "upper" | "lower";
export const MATCH_WIDTH = 184;
export const MATCH_HEIGHT = 184;
const GAP = 16;

export function firstRoundSummary(draw: Draw): string {
  if (draw.groups?.length)
    return draw.qualification
      ? "六个小组第一名 + 最佳两个第二名晋级八强"
      : "每组前 2 名晋级八强 · 淘汰赛无轮空";
  const first = draw.matches.filter(m => m.rule.round === 1);
  const byes = first.filter(m => m.bye || m.state === "bye").length;
  return `首轮 ${first.length - byes} 场比赛 · ${byes} 队轮空`;
}

export function halfOf(node: number): Half {
  if (node === 1) return "all";
  return Math.floor(node / 2 ** (Math.floor(Math.log2(node)) - 1)) === 2
    ? "upper"
    : "lower";
}
export function teamPath(draw: Draw | undefined, teamId?: number): number[] {
  const first = draw?.matches
    .filter(
      m =>
        m.stage !== "group" &&
        m.stage !== "bronze" &&
        m.teams.includes(teamId ?? -1)
    )
    .sort((a, b) => a.rule.round - b.rule.round)[0];
  if (!first) return [];
  const path = [];
  for (let n = first.node; n >= 1; n = Math.floor(n / 2)) path.push(n);
  const bronze = draw?.matches.find(
    m => m.stage === "bronze" && m.teams.includes(teamId ?? -1)
  );
  if (bronze) return [...path.filter(n => n !== 1), bronze.node];
  return path;
}
export function layout(draw: Draw, half: Half) {
  const rounds = Math.log2(draw.size);
  const height = Math.max(1, draw.size / 4) * (MATCH_HEIGHT + 24);
  const columns = half === "all" ? rounds * 2 - 1 : rounds;
  const width = columns * MATCH_WIDTH + (columns - 1) * GAP;
  const matches = draw.matches
    .filter(m => m.stage !== "group" && m.stage !== "bronze")
    .filter(m => m.node === 1 || half === "all" || halfOf(m.node) === half)
    .map(m => {
      const depth = Math.floor(Math.log2(m.node));
      const side = halfOf(m.node);
      const index =
        m.node - 2 ** depth - (side === "lower" ? 2 ** (depth - 1) : 0);
      const knockoutRound = draw.groups?.length ? rounds - depth : m.rule.round;
      const column =
        side === "lower" && half === "all"
          ? columns - knockoutRound
          : knockoutRound - 1;
      return {
        ...m,
        x: column * (MATCH_WIDTH + GAP),
        y:
          m.node === 1
            ? height / 2
            : ((index + 0.5) * height) / 2 ** (depth - 1)
      };
    });
  const edges = matches
    .filter(m => m.next_node)
    .map(m => {
      const parent = matches.find(p => p.node === m.next_node);
      if (!parent) return null;
      const reversed = parent.x < m.x;
      const x1 = m.x + (reversed ? 0 : MATCH_WIDTH);
      const x2 = parent.x + (reversed ? MATCH_WIDTH : 0);
      const mid = (x1 + x2) / 2;
      return {
        node: m.node,
        parent: parent.node,
        d: `M ${x1} ${m.y} H ${mid} V ${parent.y} H ${x2}`
      };
    })
    .filter(Boolean);
  return { width, height, matches, edges };
}
export function matchScore(match: Match, side: number): string {
  if (match.method === "forfeit")
    return match.winner_id === match.teams[side] ? "晋级" : "弃权";
  if (!match.scores.length) return "";
  if (match.rule.wins_required === 1) return String(match.scores[0][side]);
  return String(match.scores.filter(s => s[side] > s[1 - side]).length);
}
