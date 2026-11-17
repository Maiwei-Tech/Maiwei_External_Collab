/**
 * 开发者网站地图(/dev/sitemap)的数据形状。
 * 产出方是 build/sitemap/scan.mjs(构建期扫全仓),经 vite 虚拟模块 `virtual:dev-sitemap` 交给页面。
 */

declare interface SitemapCall {
  method: string;
  /** 归一后的路径(`/api/x/{id}`);静态不可解时为 null */
  url: string | null;
  fn?: string;
  via: string;
  line: number;
}

declare interface SitemapData {
  scannedAt: string;
  /** 扫描器自身的问题(某一段挂了),不是被扫代码的问题 */
  errors: string[];
  staticRoutes: Array<{
    path: string;
    name: string;
    title: string;
    view: string;
    isLayoutComp?: boolean;
    showLink: boolean;
    devOnly?: boolean;
    redirect?: string;
    file: string;
    line: number;
  }>;
  apiModules: Array<{
    name: string;
    file: string;
    exportCount: number;
    calls: SitemapCall[];
  }>;
  views: Array<{
    key: string;
    file: string;
    kind: "view" | "component";
    imports: Array<{ module: string; names: string[]; namespace?: boolean }>;
    direct: SitemapCall[];
  }>;
  backend: {
    routers: Array<{
      var: string;
      obj: string;
      includeLine: number;
      module: string;
      moduleDir: string;
      file: string;
      line: number;
      prefix: string;
      tags: string;
      resolved: boolean;
    }>;
    endpoints: Array<{
      method: string;
      path: string;
      fn: string;
      obj: string;
      file: string;
      line: number;
      module: string;
    }>;
    tables: Array<{
      table: string;
      cls: string;
      file: string;
      line: number;
      module: string;
    }>;
    mounts: Array<{ url: string; line: number }>;
    notes: string[];
  };
  docs: {
    rows: Array<{
      tokens: string[];
      raw: string;
      prefix: string;
      duty: string;
      dutyFull: string;
      links: Array<{ text: string; href: string }>;
    }>;
    moduleDocs: string[];
  };
  feCalls: Array<{
    method: string;
    url: string;
    owner: string;
    fn: string;
    via: string;
    matched: boolean;
    router: string;
    module: string;
  }>;
  health: Array<{
    kind: string;
    severity: "danger" | "warn" | "info";
    title: string;
    count: number;
    items: string[];
  }>;
  stats: Record<string, number>;
}

declare module "virtual:dev-sitemap" {
  const data: SitemapData;
  export default data;
}
