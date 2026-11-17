// import "@/utils/sso";
import Cookies from "js-cookie";
import { getConfig } from "@/config";
import NProgress from "@/utils/progress";
import { transformI18n } from "@/plugins/i18n";
import { buildHierarchyTree } from "@/utils/tree";
import remainingRouter from "./modules/remaining";
import { isStorageFeesRoute } from "./warehouseStorageFeesAccess";
import { isRetiredPortalRoute } from "./retiredPortalRoutes";
import { useMultiTagsStoreHook } from "@/store/modules/multiTags";
import { usePermissionStoreHook } from "@/store/modules/permission";
import {
  isUrl,
  openLink,
  cloneDeep,
  isAllEmpty,
  storageLocal
} from "@pureadmin/utils";
import {
  ascending,
  getTopMenu,
  initRouter,
  getHistoryMode,
  findRouteByPath,
  handleAliveRoute,
  safeRedirectPath,
  formatTwoStageRoutes,
  formatFlatteningRoutes
} from "./utils";
import {
  type Router,
  type RouteRecordRaw,
  type RouteComponent,
  createRouter
} from "vue-router";
import {
  type DataInfo,
  userKey,
  removeToken,
  multipleTabsKey
} from "@/utils/auth";

/** 自动导入全部静态路由，无需再手动引入！匹配 src/router/modules 目录（任何嵌套级别）中具有 .ts 扩展名的所有文件，除了 remaining.ts 文件
 * 如何匹配所有文件请看：https://github.com/mrmlnc/fast-glob#basic-syntax
 * 如何排除文件请看：https://cn.vitejs.dev/guide/features.html#negative-patterns
 */
const modules: Record<string, any> = import.meta.glob(
  ["./modules/**/*.ts", "!./modules/**/remaining.ts"],
  {
    eager: true
  }
);

/** 原始静态路由（未做任何处理） */
const routes = [];

Object.keys(modules).forEach(key => {
  routes.push(modules[key].default);
});

/** 导出处理后的静态路由（三级及以上的路由全部拍成二级） */
export const constantRoutes: Array<RouteRecordRaw> = formatTwoStageRoutes(
  formatFlatteningRoutes(buildHierarchyTree(ascending(routes.flat(Infinity))))
);

/** 初始的静态路由，用于退出登录时重置路由 */
const initConstantRoutes: Array<RouteRecordRaw> = cloneDeep(constantRoutes);

/** 用于渲染菜单，保持原始层级 */
export const constantMenus: Array<RouteComponent> = ascending(
  routes.flat(Infinity)
).concat(...remainingRouter);

/** 不参与菜单的路由 */
export const remainingPaths = Object.keys(remainingRouter).map(v => {
  return remainingRouter[v].path;
});

/** 创建路由实例 */
export const router: Router = createRouter({
  history: getHistoryMode(import.meta.env.VITE_ROUTER_HISTORY),
  routes: constantRoutes.concat(...(remainingRouter as any)),
  strict: true,
  scrollBehavior(to, from, savedPosition) {
    return new Promise(resolve => {
      if (savedPosition) {
        return savedPosition;
      } else {
        if (from.meta.saveSrollTop) {
          const top: number =
            document.documentElement.scrollTop || document.body.scrollTop;
          resolve({ left: 0, top });
        }
      }
    });
  }
});

/** 记录已经加载的页面路径 */
const loadedPaths = new Set<string>();

/** 重置已加载页面记录 */
export function resetLoadedPaths() {
  loadedPaths.clear();
}

/** 重置路由 */
export function resetRouter() {
  router.clearRoutes();
  for (const route of initConstantRoutes.concat(...(remainingRouter as any))) {
    router.addRoute(route);
  }
  router.options.routes = formatTwoStageRoutes(
    formatFlatteningRoutes(buildHierarchyTree(ascending(routes.flat(Infinity))))
  );
  usePermissionStoreHook().clearAllCachePage();
  resetLoadedPaths();
}

/** 路由白名单(无需登录直接进) */
const whiteList = ["/login"];

/** 考试 / DISC / MBTI 测评路由前缀 — 全部白名单(无需登录,候选人公开作答)
 *
 * ⚠️ /mbti/ 登录员工也走这几个页面(作答链路只认 X-Mbti-Token,不分登录态),
 *    放行不会削弱鉴权:拿不到 token 就读不到任何 attempt。 */
function isPublicAssessmentRoute(path: string): boolean {
  return (
    path.startsWith("/exam/") ||
    path.startsWith("/disc/") ||
    path.startsWith("/mbti/")
  );
}

const { VITE_HIDE_HOME } = import.meta.env;

router.beforeEach((to: ToRouteType, _from, next) => {
  if (isStorageFeesRoute(to.path) || isRetiredPortalRoute(to.path)) {
    next({ path: "/error/404", replace: true });
    return;
  }
  to.meta.loaded = loadedPaths.has(to.path);

  if (!to.meta.loaded) {
    NProgress.start();
  }

  if (to.meta?.keepAlive) {
    handleAliveRoute(to, "add");
    // 页面整体刷新和点击标签页刷新
    if (_from.name === undefined || _from.name === "Redirect") {
      handleAliveRoute(to);
    }
  }
  const userInfo = storageLocal().getItem<DataInfo<number>>(userKey);
  const externalLink = isUrl(to?.name as string);

  // 考试 / DISC 测评路由完全公开,跳过所有鉴权
  if (isPublicAssessmentRoute(to.path)) {
    next();
    return;
  }

  // 必须修改密码 → 除了 login 和 change-password,其他全部强制跳改密页
  if (
    userInfo?.mustChangePassword &&
    to.path !== "/profile/change-password" &&
    to.path !== "/login"
  ) {
    next({ path: "/profile/change-password" });
    return;
  }
  if (!externalLink) {
    to.matched.some(item => {
      if (!item.meta.title) return "";
      const Title = getConfig().Title;
      if (Title)
        document.title = `${transformI18n(item.meta.title)} | ${Title}`;
      else document.title = transformI18n(item.meta.title);
    });
  }
  /** 如果已经登录并存在登录信息后不能跳转到路由白名单，而是继续保持在当前页面 */
  function toCorrectRoute() {
    // 已登录的人落到 /login:有合法 redirect 就直接送去目的地(深链在登录墙前被守卫
    // 存进了 query,见下面未登录分支),否则保持原地。fullPath 会被 ?redirect= 撑开,
    // 所以这里比 path 而不是 fullPath。
    if (whiteList.includes(to.path)) {
      next(safeRedirectPath(to.query.redirect) || _from.fullPath);
    } else next();
  }
  if (Cookies.get(multipleTabsKey) && userInfo) {
    // 注:meta.roles 交集守卫已删除(ACL 重构 2026-05)。
    //   静态路由全无 meta.roles,逻辑空转;真实权限由动态路由控制
    //   (后端 /get-async-routes 按菜单 ACL 拼装,前端拿不到的路由直接 404)。
    // 开启隐藏首页后在浏览器地址栏手动输入首页welcome路由则跳转到404页面
    if (VITE_HIDE_HOME === "true" && to.fullPath === "/welcome") {
      next({ path: "/error/404" });
    }
    if (_from?.name) {
      // name为超链接
      if (externalLink) {
        openLink(to?.name as string);
        NProgress.done();
      } else {
        toCorrectRoute();
      }
    } else {
      // 刷新
      if (
        usePermissionStoreHook().wholeMenus.length === 0 &&
        to.path !== "/login"
      ) {
        initRouter().then((router: Router) => {
          if (!useMultiTagsStoreHook().getMultiTagsCache) {
            const { path } = to;
            const route = findRouteByPath(
              path,
              router.options.routes[0].children
            );
            getTopMenu(true);
            // query、params模式路由传参数的标签页不在此处处理
            if (route && route.meta?.title) {
              if (isAllEmpty(route.parentId) && route.meta?.backstage) {
                // 此处为动态顶级路由（目录）
                const { path, name, meta } = route.children[0];
                useMultiTagsStoreHook().handleTags("push", {
                  path,
                  name,
                  meta
                });
              } else {
                const { path, name, meta } = route;
                useMultiTagsStoreHook().handleTags("push", {
                  path,
                  name,
                  meta
                });
              }
            }
          }
          // 确保动态路由完全加入路由列表并且不影响静态路由（注意：动态路由刷新时router.beforeEach可能会触发两次，第一次触发动态路由还未完全添加，第二次动态路由才完全添加到路由列表，如果需要在router.beforeEach做一些判断可以在to.name存在的条件下去判断，这样就只会触发一次）
          if (isAllEmpty(to.name)) router.push(to.fullPath);
        });
      }
      toCorrectRoute();
    }
  } else {
    if (to.path !== "/login") {
      if (
        whiteList.indexOf(to.path) !== -1 ||
        isPublicAssessmentRoute(to.path)
      ) {
        next();
      } else {
        removeToken();
        // 深链要活过登录墙:把想去的地方带到 /login,登录成功后回跳(login/index.vue 读
        // redirect,经 safeRedirectPath 白名单校验)。飞书卡片的所有深链(新品确认 /
        // 退货任务 / 异常台 ?id= / 异常速览)都靠这一行 —— 此前一律 next({path:"/login"}),
        // 登录后落首页,运营还得回飞书再点一次(2026-09-17)。
        next({ path: "/login", query: { redirect: to.fullPath } });
      }
    } else {
      next();
    }
  }
});

router.afterEach(to => {
  // These workbench tabs represent the latest selected product/filter context,
  // not their parameterless route definitions. Replace stale persisted tabs too.
  if (
    ["/ops-terminal/product", "/amz/restock-workbench"].includes(to.path) ||
    ["FbaAutomation", "FbaAutomationJob", "FbaAutomationRequest"].includes(
      String(to.name)
    )
  ) {
    const tags = useMultiTagsStoreHook();
    const entry = {
      path: to.path,
      name: to.name,
      meta: to.meta,
      query: { ...to.query },
      params: { ...to.params }
    };
    const existing = tags.multiTags.findIndex(tag => tag.path === to.path);
    if (existing >= 0) {
      tags.handleTags(
        "equal",
        tags.multiTags.flatMap((tag, index) =>
          tag.path !== to.path ? [tag] : index === existing ? [entry] : []
        )
      );
    } else {
      tags.handleTags("push", entry);
    }
  }
  loadedPaths.add(to.path);
  NProgress.done();
});

export default router;
