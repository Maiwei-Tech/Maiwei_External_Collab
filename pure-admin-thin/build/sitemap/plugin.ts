import type { PluginOption } from "vite";
import { scan } from "./scan.mjs";

/**
 * 开发者网站地图 · vite 虚拟模块
 *
 * `/dev/sitemap` 这一页 `import data from "virtual:dev-sitemap"` 就拿到全仓扫描结果。
 *
 * 三个设计点:
 * 1. **懒加载**:只在 load() 里扫。这个虚拟模块只被那一个页面 import,而页面是路由懒加载的,
 *    所以开发时不打开这页就一次都不扫;生产构建才扫一次(实测 0.7s,相对整体 20 分钟可忽略)。
 * 2. **失败软着陆**:扫描任何一步抛错都只让地图变空 + 带上错误文案,**绝不能让构建失败** ——
 *    这页只是张地图,不值得为它挡住发版。
 * 3. **根目录传参**:vite 把配置打包到临时目录执行,scan.mjs 里的 import.meta.dirname 不可信,
 *    必须由 configResolved 把真实的 root 传进去。
 */
const VIRTUAL_ID = "virtual:dev-sitemap";
const RESOLVED_ID = "\0" + VIRTUAL_ID;

export function devSitemapPlugin(): PluginOption {
  let root = "";
  return {
    name: "dev-sitemap",
    configResolved(config) {
      root = config.root;
    },
    resolveId(id) {
      if (id === VIRTUAL_ID) return RESOLVED_ID;
      return null;
    },
    load(id) {
      if (id !== RESOLVED_ID) return null;
      let data: unknown;
      try {
        data = scan(root);
      } catch (e: any) {
        data = {
          scannedAt: new Date().toISOString(),
          errors: [`扫描器自身抛错: ${e?.message ?? String(e)}`],
          staticRoutes: [],
          apiModules: [],
          views: [],
          backend: {
            routers: [],
            endpoints: [],
            tables: [],
            mounts: [],
            notes: []
          },
          docs: { rows: [], moduleDocs: [] },
          feCalls: [],
          health: [],
          stats: {}
        };
      }
      return `export default ${JSON.stringify(data)};`;
    },
    /** 开发时改了路由/接口层,下次刷新就能看到新地图,不用重启 dev server */
    handleHotUpdate(ctx) {
      if (!/[\\/]src[\\/](router|api|views|components)[\\/]/.test(ctx.file))
        return;
      const mod = ctx.server.moduleGraph.getModuleById(RESOLVED_ID);
      if (mod) ctx.server.moduleGraph.invalidateModule(mod);
    }
  };
}
