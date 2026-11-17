/**
 * 网站地图的数据装配层 —— 纯函数,不碰 DOM、不发请求,方便单测。
 *
 * 两个数据源刻意分开:
 *   · 构建期扫描(virtual:dev-sitemap):源码里能看出来的东西 —— 静态路由 / 页面→接口 / 后端前缀 / 表 / 文档
 *   · 运行时向后端要:权限形态的东西 —— 动态路由树、菜单 key 注册表、DB 驱动的工具
 * 后者不能在源码里猜:菜单是 DB 驱动的,而路由树是按**当前登录用户**的 ACL 拼出来的。
 */
import scanned from "virtual:dev-sitemap";
import { transformI18n } from "@/plugins/i18n";

export const scan = scanned;

/**
 * 静态路由的 title 有一部分写成 `$t("menus.pureHome")`,扫描器只能拿到 key。
 * 这里还原成中文;取不到就原样显示 key —— 显示 key 不好看,但比瞎猜一个名字诚实。
 */
function label(title: string): string {
  if (!title.includes(".")) return title;
  try {
    const t = transformI18n(title);
    return typeof t === "string" && t && t !== title ? t : title;
  } catch {
    return title;
  }
}

/** 一条「页面」= 用户能到达的一个地址 */
export interface PageEntry {
  path: string;
  title: string;
  name: string;
  /** 路由是谁给的 */
  source: "静态路由" | "后端下发" | "工具表";
  /** 这个地址打开的是什么 */
  kind: "Vue 页面" | "iframe" | "外链" | "重定向" | "未知";
  /** src/views 下的键,如 purchase-warehouse/inbound-records */
  view: string;
  file: string;
  menuKey: string;
  group: string;
  target: string;
  hidden: boolean;
  devOnly: boolean;
  /** 该页会打到的后端接口 */
  calls: PageCall[];
  modules: string[];
  /** 扫描器没找到这个 view 文件 —— 线上会落到 error/unavailable.vue */
  missingView: boolean;
}

export interface PageCall {
  method: string;
  url: string;
  router: string;
  module: string;
  matched: boolean;
  from: string;
}

type AnyRoute = {
  path?: string;
  name?: string;
  component?: string;
  redirect?: string;
  meta?: Record<string, any>;
  children?: AnyRoute[];
};

/** 后端下发的路由树拍平成叶子;顺手记住它属于哪个顶层分组 */
export function flattenRuntime(
  tree: AnyRoute[],
  group = "",
  groupTitle = ""
): Array<AnyRoute & { group: string; groupTitle: string }> {
  const out: Array<AnyRoute & { group: string; groupTitle: string }> = [];
  for (const r of tree || []) {
    const g = group || r.path || "";
    const gt = groupTitle || r.meta?.title || "";
    if (r.children?.length) out.push(...flattenRuntime(r.children, g, gt));
    else if (r.path) out.push({ ...r, group: g, groupTitle: gt });
  }
  return out;
}

/** method|url → 这条边落到哪个 router / 模块,以及后端到底有没有这个端点 */
function buildCallIndex() {
  const idx = new Map<
    string,
    { router: string; module: string; matched: boolean }
  >();
  for (const c of scan.feCalls) {
    const k = c.method + "|" + c.url;
    if (!idx.has(k))
      idx.set(k, { router: c.router, module: c.module, matched: c.matched });
  }
  return idx;
}

/**
 * 一个页面会打到的接口 = 它 import 的 api 模块里那几个函数 + 它自己直连的调用。
 * 具名 import 能对上函数名时只算那几个;对不上(命名空间对象 / `import * as`)就整模块算上,
 * 并在来源里标出来 —— 宁可说「可能用到」,不要假装精确。
 */
export function callsForView(viewKey: string): PageCall[] {
  const idx = buildCallIndex();
  const v = scan.views.find(x => x.key === viewKey);
  if (!v) return [];
  const out: PageCall[] = [];
  const seen = new Set<string>();
  const add = (method: string, url: string | null, from: string) => {
    if (!url) return;
    const k = method + "|" + url;
    if (seen.has(k + from)) return;
    seen.add(k + from);
    const hit = idx.get(k);
    out.push({
      method,
      url,
      from,
      router: hit?.router ?? "",
      module: hit?.module ?? "",
      matched: hit?.matched ?? false
    });
  };

  for (const imp of v.imports) {
    const mod = scan.apiModules.find(m => m.name === imp.module);
    if (!mod) continue;
    const named = !imp.namespace && imp.names.length;
    const known = new Set(imp.names);
    // 该模块里能对上导出名的调用集合;一个都对不上说明是命名空间对象那种形态
    const picked = named ? mod.calls.filter(c => c.fn && known.has(c.fn)) : [];
    const list = picked.length ? picked : mod.calls;
    const label = picked.length ? `api/${mod.name}` : `api/${mod.name}(整模块)`;
    for (const c of list) add(c.method, c.url, label);
  }
  for (const c of v.direct) add(c.method, c.url, `本页直连(${c.via})`);
  return out;
}

/** 把构建期扫描 + 运行时路由 / 菜单 / 工具 合成一张页面清单 */
export function buildPages(opts: {
  runtimeRoutes: AnyRoute[];
  menuByRoute: Map<string, string>;
  tools: Array<{
    id: number;
    name: string;
    route?: string;
    open_mode?: string;
    url?: string;
  }>;
  viewFiles: Set<string>;
}): PageEntry[] {
  const { runtimeRoutes, menuByRoute, tools, viewFiles } = opts;
  const byPath = new Map<string, PageEntry>();

  const attach = (e: PageEntry) => {
    e.calls = e.view ? callsForView(e.view) : [];
    e.modules = [...new Set(e.calls.map(c => c.module).filter(Boolean))].sort();
    e.missingView = !!e.view && !viewFiles.has(e.view);
    if (!byPath.has(e.path)) byPath.set(e.path, e);
    return e;
  };

  for (const r of scan.staticRoutes) {
    attach({
      path: r.path,
      title: label(r.title) || r.name,
      name: r.name,
      source: "静态路由",
      kind: r.redirect ? "重定向" : "Vue 页面",
      view: r.isLayoutComp ? "" : r.view,
      file: r.file,
      menuKey: "",
      group: "",
      target: r.redirect ?? "",
      hidden: !r.showLink,
      devOnly: !!r.devOnly,
      calls: [],
      modules: [],
      missingView: false
    });
  }

  for (const r of flattenRuntime(runtimeRoutes)) {
    const frameSrc = r.meta?.frameSrc as string | undefined;
    const externalUrl = r.meta?.externalUrl as string | undefined;
    const view = (r.component as string) || "";
    const existing = byPath.get(r.path!);
    const menuKey = menuByRoute.get(r.group) ?? menuByRoute.get(r.path!) ?? "";
    if (existing) {
      // 后端下发的 path 命中了一条已注册的静态路由(工具的 internal 模式就是这么走的)
      existing.menuKey ||= menuKey;
      existing.group ||= r.group;
      existing.title = (r.meta?.title as string) || existing.title;
      existing.hidden = r.meta?.showLink === false;
      continue;
    }
    attach({
      path: r.path!,
      title: (r.meta?.title as string) || r.name || "",
      name: r.name || "",
      source: "后端下发",
      kind: frameSrc
        ? "iframe"
        : externalUrl
          ? "外链"
          : view
            ? "Vue 页面"
            : "未知",
      view: frameSrc || externalUrl ? "" : view,
      file: "",
      menuKey,
      group: r.group,
      target: frameSrc || externalUrl || "",
      hidden: r.meta?.showLink === false,
      devOnly: false,
      calls: [],
      modules: [],
      missingView: false
    });
  }

  for (const t of tools) {
    const path =
      t.open_mode === "internal" ? t.route || "" : `/tools/ext/${t.id}`;
    if (!path) continue;
    const hit = byPath.get(path);
    if (hit) {
      hit.source = "工具表";
      hit.title = hit.title || t.name;
      continue;
    }
    attach({
      path,
      title: t.name,
      name: `Tool_${t.id}`,
      source: "工具表",
      kind:
        t.open_mode === "iframe"
          ? "iframe"
          : t.open_mode === "newtab"
            ? "外链"
            : "Vue 页面",
      view: t.open_mode === "internal" ? "" : "",
      file: "",
      menuKey: "tools",
      group: "/tools",
      target: t.url ?? "",
      hidden: true,
      devOnly: false,
      calls: [],
      modules: [],
      missingView: false
    });
  }

  return [...byPath.values()].sort((a, b) => a.path.localeCompare(b.path));
}

/** 后端模块视角:一个 router 一行,带上一句话职责、文档、表、被谁调用 */
export interface ModuleEntry {
  var: string;
  prefix: string;
  module: string;
  file: string;
  line: number;
  endpoints: SitemapData["backend"]["endpoints"];
  tables: SitemapData["backend"]["tables"];
  duty: string;
  docs: Array<{ text: string; href: string }>;
  usedBy: string[];
}

export function buildModules(pages: PageEntry[]): ModuleEntry[] {
  const usedBy = new Map<string, Set<string>>();
  for (const p of pages)
    for (const c of p.calls) {
      if (!c.router) continue;
      if (!usedBy.has(c.router)) usedBy.set(c.router, new Set());
      usedBy.get(c.router)!.add(p.path);
    }

  return scan.backend.routers
    .map(r => {
      const row =
        scan.docs.rows.find(x => x.tokens.includes(r.var)) ??
        scan.docs.rows.find(x => x.prefix && x.prefix === r.prefix);
      return {
        var: r.var,
        prefix: r.prefix,
        module: r.moduleDir,
        file: r.file,
        line: r.line,
        endpoints: scan.backend.endpoints.filter(
          e => e.file === r.file && e.obj === r.obj
        ),
        tables: scan.backend.tables.filter(t => t.module === r.moduleDir),
        duty: row?.duty ?? "",
        docs: row?.links ?? [],
        usedBy: [...(usedBy.get(r.var) ?? [])].sort()
      };
    })
    .sort(
      (a, b) => a.prefix.localeCompare(b.prefix) || a.var.localeCompare(b.var)
    );
}

/** 运行时才算得出来的两条体检:没人指向的页面文件、指向了不存在文件的路由 */
export function runtimeHealth(pages: PageEntry[], viewFiles: Set<string>) {
  const used = new Set(pages.map(p => p.view).filter(Boolean));
  const orphans = [...viewFiles].filter(f => !used.has(f)).sort();
  const missing = pages
    .filter(p => p.missingView)
    .map(p => `${p.path}  →  views/${p.view}`);
  return { orphans, missing };
}
