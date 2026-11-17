// 2026-10-21 暂不开放，管理员也不能通过缓存菜单、标签或旧链接进入。
export function isStorageFeesRoute(path?: string): boolean {
  const pathname = (path ?? "").split(/[?#]/, 1)[0].toLowerCase();
  return (
    pathname === "/warehouse-admin/storage-fees" ||
    pathname.startsWith("/warehouse-admin/storage-fees/")
  );
}

export function removeStorageFeesRoutes(routes: any[]): any[] {
  return routes.flatMap(route => {
    if (isStorageFeesRoute(route.path)) return [];
    const next = { ...route };
    if (route.children?.length) {
      next.children = removeStorageFeesRoutes(route.children);
      if (!next.children.length) return [];
    }
    if (
      typeof next.redirect === "string" &&
      isStorageFeesRoute(next.redirect)
    ) {
      next.redirect = next.children?.[0]?.path ?? "/welcome";
    }
    return [next];
  });
}
