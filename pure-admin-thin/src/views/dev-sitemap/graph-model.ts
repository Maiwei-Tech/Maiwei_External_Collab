/**
 * 「关系」页签的数据装配 —— 纯函数,不碰 DOM、不发请求。
 *
 * 🔴 **默认不画 288 个节点,这是这一页最重要的决定。**
 * 实证综述(Yoghourdjian 等 2018,统计 152 项 node-link 人因实验)给的经验分界是
 * 200 节点 / 10% 密度,而 80% 的研究用 ≤100 节点;更贴近我们的一项重测
 * (Okoe 2017,258 节点 / 密度 1.6%,我们是 288 / 1.1%)结论是这种**稀疏图用节点图优于矩阵**。
 * 所以做法是:聚合到「页面组 → 后端模块」两列(实测 45-70 个节点),
 * **1061 个端点一个都不画成节点** —— 它们变成边的粗细,点边才出明细列表。
 *
 * 为什么不需要 dagre 之类的布局库:Sugiyama 最贵的一步是给跨层长边插 dummy 节点,
 * 而我们的层次是**业务语义直接给定**的(页面组=0 层、模块=1 层)、边**全部是相邻层边**,
 * dummy 节点恒为零。于是只剩「层内排序减交叉」,几十行 barycenter 就够 —— 零新依赖。
 */
import { scan, type PageEntry } from "./model";

export interface GraphNode {
  id: string;
  kind: "group" | "module";
  label: string;
  /** 组=页面数;模块=端点数 */
  size: number;
  tables: number;
  /** 模块没有任何门户前端调用(不等于死代码:legacy HTML 也会打它) */
  orphan: boolean;
  x: number;
  y: number;
}

export interface GraphEdge {
  source: string;
  target: string;
  /** 这条边背后有多少次接口调用 */
  weight: number;
  /** 其中有多少条后端找不到对应端点 */
  broken: number;
  calls: Array<{ method: string; url: string; page: string; matched: boolean }>;
}

export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
  /** 折叠掉的东西要说出来,不能让人以为图上就是全部 */
  hidden: { endpoints: number; tables: number; pages: number };
}

const groupKey = (p: PageEntry) =>
  p.group || "/" + (p.path.split("/")[1] || "");

/** 边宽分三档,不做线性映射 —— 最粗的一条边权重是中位数的 8 倍,线性会把其它边压成看不见 */
export function edgeWidth(weight: number) {
  return weight >= 5 ? 3 : weight >= 2 ? 2 : 1;
}

export function buildGraph(pages: PageEntry[]): GraphData {
  const groups = new Map<string, { pages: PageEntry[] }>();
  const edgeMap = new Map<string, GraphEdge>();

  let hiddenPages = 0;
  for (const p of pages) {
    // iframe / 外链页的接口调用在它自己的 HTML 里,扫不到 —— 画上去只会是个孤点
    if (!p.view || !p.calls.length) {
      hiddenPages++;
      continue;
    }
    const g = groupKey(p);
    if (!groups.has(g)) groups.set(g, { pages: [] });
    groups.get(g)!.pages.push(p);

    for (const c of p.calls) {
      if (!c.module) continue;
      const id = `g:${g}|m:${c.module}`;
      if (!edgeMap.has(id))
        edgeMap.set(id, {
          source: `g:${g}`,
          target: `m:${c.module}`,
          weight: 0,
          broken: 0,
          calls: []
        });
      const e = edgeMap.get(id)!;
      e.weight++;
      if (!c.matched) e.broken++;
      e.calls.push({
        method: c.method,
        url: c.url,
        page: p.path,
        matched: c.matched
      });
    }
  }

  const endpointsByModule = new Map<string, number>();
  for (const e of scan.backend.endpoints)
    endpointsByModule.set(e.module, (endpointsByModule.get(e.module) ?? 0) + 1);
  const tablesByModule = new Map<string, number>();
  for (const t of scan.backend.tables)
    tablesByModule.set(t.module, (tablesByModule.get(t.module) ?? 0) + 1);

  const usedModules = new Set(
    [...edgeMap.values()].map(e => e.target.slice(2))
  );
  const allModules = [
    ...new Set(scan.backend.routers.map(r => r.moduleDir).filter(Boolean))
  ];

  const nodes: GraphNode[] = [];
  for (const [g, v] of groups)
    nodes.push({
      id: `g:${g}`,
      kind: "group",
      label: g,
      size: v.pages.length,
      tables: 0,
      orphan: false,
      x: 0,
      y: 0
    });
  for (const m of allModules)
    nodes.push({
      id: `m:${m}`,
      kind: "module",
      label: m,
      size: endpointsByModule.get(m) ?? 0,
      tables: tablesByModule.get(m) ?? 0,
      orphan: !usedModules.has(m),
      x: 0,
      y: 0
    });

  const edges = [...edgeMap.values()];
  layout(nodes, edges);

  return {
    nodes,
    edges,
    hidden: {
      endpoints: scan.backend.endpoints.length,
      tables: scan.backend.tables.length,
      pages: hiddenPages
    }
  };
}

/**
 * 两列分层 + barycenter 层内排序(4 轮)。
 * 只做 Sugiyama 的第②③步 —— 第①步(层次赋值)由业务语义白给,见文件头。
 */
function layout(nodes: GraphNode[], edges: GraphEdge[]) {
  const groups = nodes.filter(n => n.kind === "group");
  // 没被调用的模块永远排在最后,自成一段,不参与减交叉(它们没有边,参与了只会乱跳)
  const mods = nodes.filter(n => n.kind === "module" && !n.orphan);
  const orphans = nodes.filter(n => n.kind === "module" && n.orphan);

  const adj = new Map<string, string[]>();
  for (const e of edges) {
    if (!adj.has(e.source)) adj.set(e.source, []);
    if (!adj.has(e.target)) adj.set(e.target, []);
    adj.get(e.source)!.push(e.target);
    adj.get(e.target)!.push(e.source);
  }

  groups.sort((a, b) => a.label.localeCompare(b.label));
  mods.sort((a, b) => a.label.localeCompare(b.label));

  const bary = (list: GraphNode[], indexOf: Map<string, number>) =>
    list
      .map(n => {
        const ns = (adj.get(n.id) ?? [])
          .map(id => indexOf.get(id))
          .filter(v => v !== undefined) as number[];
        return {
          n,
          key: ns.length
            ? ns.reduce((s, v) => s + v, 0) / ns.length
            : Number.MAX_SAFE_INTEGER
        };
      })
      .sort((a, b) => a.key - b.key || a.n.label.localeCompare(b.n.label))
      .map(x => x.n);

  let g = groups;
  let m = mods;
  for (let i = 0; i < 4; i++) {
    const mIndex = new Map(m.map((n, idx) => [n.id, idx]));
    g = bary(g, mIndex);
    const gIndex = new Map(g.map((n, idx) => [n.id, idx]));
    m = bary(m, gIndex);
  }

  // 坐标。⚠️ ECharts layout:'none' 会把整组坐标**按比例缩放**到容器里,所以列间距不能写死:
  // 列越高、列距就得越宽,否则 40 个节点压进 420px 高的画布时,每个节点只剩 10px,标签必然叠死。
  // 做法是让列距跟着最高那一列的高度走,把整张图的长宽比锁在大致横向。
  const GAP = 34;
  const tallest = Math.max(g.length, m.length, 1);
  const H = (tallest - 1) * GAP;
  const COL = Math.max(360, H * 0.62);

  const place = (list: GraphNode[], x: number) => {
    const h = (list.length - 1) * GAP;
    list.forEach((n, i) => {
      n.x = x;
      n.y = i * GAP - h / 2;
    });
  };
  place(g, 0);
  place(m, COL);

  // 未被调用的模块是「场外席」:单独拉开、且**折成多列网格**而不是一根长柱 ——
  // 它们没有边,排成长柱只会把整张图的纵向空间吃掉一半,把真正有关系的部分压扁。
  const PER_COL = 12;
  orphans.forEach((n, i) => {
    const col = Math.floor(i / PER_COL);
    const row = i % PER_COL;
    const rows = Math.min(PER_COL, orphans.length - col * PER_COL);
    n.x = COL * 1.5 + col * 150;
    n.y = row * GAP - ((rows - 1) * GAP) / 2;
  });
}

/** 某个节点的下游/上游明细,给右侧详情面板用 */
export function neighborsOf(id: string, data: GraphData) {
  const ins = data.edges.filter(e => e.target === id);
  const outs = data.edges.filter(e => e.source === id);
  return { ins, outs };
}
