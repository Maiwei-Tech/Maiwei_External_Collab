/**
 * 前端埋点(仅页面访问)。
 *
 * 通过新增一个 router.afterEach 钩子,在每次路由切换后向后端上报「谁、何时、进了哪个页面」。
 * 设计要点:
 *   - 零侵入:不改 router/index.ts 已有 guard(Vue Router 支持多个 afterEach)。
 *   - 只在已登录(有 token)时上报;未登录 / 候选人白名单页不采集。
 *   - fire-and-forget:全程 try/catch,埋点失败绝不影响导航。
 */
import type { Router, RouteLocationNormalized } from "vue-router";
import { getToken } from "@/utils/auth";
import { trackPageView } from "@/api/analytics";

// 不采集的路径前缀(登录 / 内部重定向中转 / 空路径)
const SKIP_PREFIXES = ["/login", "/redirect", "/exam", "/disc"];
const initializedRouters = new WeakSet<Router>();

function shouldTrack(path: string): boolean {
  if (!path) return false;
  return !SKIP_PREFIXES.some(p => path === p || path.startsWith(p + "/"));
}

export function initAnalytics(router: Router): void {
  if (initializedRouters.has(router)) return;
  initializedRouters.add(router);

  function trackRoute(to: RouteLocationNormalized): void {
    try {
      // 未登录不采集(候选人白名单页本就无 token)
      if (!getToken()) return;
      if (!shouldTrack(to.path)) return;
      // 动态路由首开时 isReady 可能早于 initRouter；等同路径重新匹配成功。
      if (!to.matched.length) return;

      // 只规范化新记录：实体详情使用叶路由模板，别名归到原路由。
      const matched = to.matched.at(-1);
      const path = matched?.aliasOf?.path || matched?.path || to.path;

      const title =
        (to.meta?.title as string) ||
        (typeof document !== "undefined" ? document.title : "") ||
        "";

      // fire-and-forget,吞掉任何错误
      trackPageView({ path, title, collection_version: 2 }).catch(() => {
        /* 埋点失败静默 */
      });
    } catch {
      /* 绝不影响导航 */
    }
  }

  router.afterEach((to, from, failure) => {
    // 取消/失败的导航不算访问；同页 query/hash 更新沿用原去重口径。
    if (failure || (to.path === from.path && from.matched.length > 0)) return;
    trackRoute(to);
  });
  // main.ts 在 router.isReady() 后初始化；首次打开和刷新需要显式补记。
  trackRoute(router.currentRoute.value);
}
