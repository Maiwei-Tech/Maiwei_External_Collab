// 数字化提需拆为独立工具；旧菜单缓存须重新取服务端授权路由。
export const PORTAL_ROUTE_CACHE_VERSION = "digital-work-split-20261110";

const retiredPaths = [
  "/bi",
  "/portal/dashboards",
  "/portal/admin/portal-content",
  "/portal/admin/dashboards"
];

export function isRetiredPortalRoute(path?: string): boolean {
  const pathname = (path ?? "").split(/[?#]/, 1)[0];
  return retiredPaths.some(
    retired => pathname === retired || pathname.startsWith(`${retired}/`)
  );
}

export function hasRetiredPortalRoutes(routes: any[]): boolean {
  return routes.some(
    route =>
      isRetiredPortalRoute(route.path) ||
      hasRetiredPortalRoutes(route.children ?? [])
  );
}

export function removeRetiredPortalRoutes(routes: any[]): any[] {
  return routes.flatMap(route => {
    if (isRetiredPortalRoute(route.path)) return [];
    const next = { ...route };
    if (route.children?.length) {
      next.children = removeRetiredPortalRoutes(route.children);
      if (!next.children.length) return [];
    }
    return [next];
  });
}
