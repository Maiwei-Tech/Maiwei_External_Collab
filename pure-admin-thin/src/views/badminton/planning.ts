export interface PlanSource {
  seed?: number;
  match?: string;
  outcome?: "winner" | "loser";
  qualifier_bye?: boolean;
  bye?: boolean;
  main_bye?: boolean;
}
export interface PlanMatch {
  id: string;
  category: "mixed" | "women";
  lane: "qualifier" | "revival" | "main" | "final" | "bronze";
  stage: number;
  points: number;
  wins_required: number;
  label: string;
  sources: PlanSource[];
  next: { match: string; outcome: string }[];
}
export interface PlanSchedule {
  courts: number;
  matches_end: number;
  event_end: number;
  margin: number;
  critical_minutes: number;
  slots: {
    id: string;
    category: string;
    court: number;
    start: number;
    end: number;
  }[];
}
export interface EventPlan {
  preview_only: true;
  format: string;
  brackets: { category: string; team_count: number; matches: PlanMatch[] }[];
  match_count: number;
  rest_minutes: number;
  durations: Record<string, number>;
  changeover_minutes: number;
  opening_minutes: number;
  awards_minutes: number;
  selected: PlanSchedule;
  comparison: PlanSchedule[];
}
export function clock(minutes: number) {
  return `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
}
export function sourceLabel(source: PlanSource) {
  const label = source.match
    ? `${source.match} ${source.outcome === "winner" ? "胜者" : "负者"}`
    : `签位 ${source.seed}`;
  return (
    label +
    (source.qualifier_bye ? "（首轮轮空）" : "") +
    (source.bye ? "（复活轮空）" : "") +
    (source.main_bye ? " · 主赛轮空" : "")
  );
}
export function planLayout(matches: PlanMatch[]) {
  const width = 216,
    height = 106,
    gapX = 56,
    gapY = 28;
  const positions: Record<string, { x: number; y: number }> = {};
  const columns = [
    {
      label: "首轮分流 · 11分",
      nodes: matches.filter(m => m.lane === "qualifier")
    },
    {
      label: "一次复活 · 11分",
      nodes: matches.filter(m => m.lane === "revival")
    }
  ];
  const main = matches.filter(m => m.lane === "main");
  for (const stage of [...new Set(main.map(m => m.stage))].sort(
    (a, b) => a - b
  )) {
    const nodes = main.filter(m => m.stage === stage);
    columns.push({
      label: nodes.every(m => m.points === 21)
        ? "半决赛 · 21分"
        : `合流主赛 ${stage} · 15分`,
      nodes
    });
  }
  columns.push({
    label: "冠亚季军",
    nodes: matches.filter(m => m.lane === "final" || m.lane === "bronze")
  });
  const bodyHeight =
    Math.max(1, ...columns.map(c => c.nodes.length)) * (height + gapY);
  const bands = columns.map((column, col) => {
    const x = 20 + col * (width + gapX);
    const step = bodyHeight / Math.max(1, column.nodes.length);
    column.nodes.forEach((m, i) => {
      positions[m.id] = { x, y: 64 + step * i + (step - height) / 2 };
    });
    return { label: column.label, x, y: 20 };
  });
  return {
    positions,
    bands,
    width: 40 + columns.length * (width + gapX),
    height: 84 + bodyHeight,
    nodeWidth: width,
    nodeHeight: height
  };
}
