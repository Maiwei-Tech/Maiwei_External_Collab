import type { MenuItem } from "@/api/portal";

export interface MenuRouteNode {
  path: string;
  meta?: { title?: string; icon?: string; showLink?: boolean };
  children?: MenuRouteNode[];
}

export interface MenuPermissionNode {
  id: string;
  label: string;
  path?: string;
  itemKey?: string;
  ownerKey?: string;
  icon?: string;
  searchText: string;
  children: MenuPermissionNode[];
}

// 仅用于编辑页的展示归属，不参与权限继承或 API 判定。
const capabilityOwners: Record<string, string> = {
  store_lifecycle_manage: "store_lifecycle",
  store_lifecycle_finance: "store_lifecycle",
  store_lifecycle_ads: "store_lifecycle",
  ops_opening_manage: "ops_opening",
  logistics_quote_manage: "logistics_bi_view"
};

export function flattenMenuPermissionTree(
  nodes: MenuPermissionNode[]
): MenuPermissionNode[] {
  return nodes.flatMap(node => [
    node,
    ...flattenMenuPermissionTree(node.children)
  ]);
}

export function buildMenuPermissionTree(
  items: MenuItem[],
  routes: MenuRouteNode[]
): MenuPermissionNode[] {
  const byRoute = new Map(
    items
      .filter(item => item.route && item.key !== "amz")
      .map(item => [item.route, item])
  );
  const placed = new Map<string, MenuPermissionNode>();
  const permissionNode = (item: MenuItem): MenuPermissionNode => ({
    id: `permission:${item.key}`,
    label: item.key === "amz" ? item.default_label : item.label,
    path: item.route || undefined,
    itemKey: item.key,
    icon: item.icon,
    searchText: [item.label, item.default_label, item.key, item.route].join(
      " "
    ),
    children: []
  });
  const walk = (
    route: MenuRouteNode,
    ownerKey?: string
  ): MenuPermissionNode => {
    const item = byRoute.get(route.path);
    const node: MenuPermissionNode = {
      id: `route:${route.path}`,
      label: route.meta?.title || item?.label || route.path,
      path: route.path,
      itemKey: item?.key,
      ownerKey,
      icon: item?.icon || route.meta?.icon,
      searchText: [
        route.meta?.title,
        route.path,
        item?.label,
        item?.default_label,
        item?.key
      ].join(" "),
      children: (route.children || [])
        .filter(child => child.meta?.showLink !== false)
        .map(child => walk(child, item?.key || ownerKey))
    };
    if (item) placed.set(item.key, node);
    return node;
  };
  const tree = routes
    .filter(route => route.meta?.showLink !== false)
    .map(route => walk(route));
  const routeNodes = flattenMenuPermissionTree(tree);
  const extra: MenuPermissionNode = {
    id: "other-permissions",
    label: "兼容授权与其他权限",
    searchText: "兼容授权 其他权限 内部能力",
    children: []
  };

  const append = (item: MenuItem, parent?: MenuPermissionNode) => {
    const node = permissionNode(item);
    (parent || extra).children.push(node);
    placed.set(item.key, node);
  };
  const remaining = [...items].sort(
    (a, b) => a.sort - b.sort || a.key.localeCompare(b.key)
  );
  // 先放菜单项，再把相关操作能力收进页面下，确保不依赖返回顺序。
  for (const item of remaining.filter(item => item.surface === "navigation")) {
    if (placed.has(item.key)) continue;
    const group = item.render_group
      ? routeNodes.find(node => node.label === item.render_group)
      : undefined;
    append(
      item,
      item.key === "amz"
        ? undefined
        : group || placed.get(item.parent_key || "")
    );
  }
  for (const item of remaining.filter(item => item.surface === "capability")) {
    if (!placed.has(item.key)) {
      append(
        item,
        placed.get(capabilityOwners[item.key] || item.parent_key || "")
      );
    }
  }

  // 不显示首页等与菜单授权无关的顶级入口；保留有效分组内的无独立 key 子页供搜索。
  const relevant = tree.filter(root =>
    flattenMenuPermissionTree([root]).some(node => Boolean(node.itemKey))
  );
  if (extra.children.length) relevant.push(extra);
  return relevant;
}

export function filterMenuPermissionTree(
  nodes: MenuPermissionNode[],
  keyword: string
): MenuPermissionNode[] {
  const query = keyword.trim().toLocaleLowerCase();
  if (!query) return nodes;
  return nodes.flatMap(node => {
    // 匹配分组时保留整组，匹配子页时保留完整祖先路径。
    if (`${node.label} ${node.searchText}`.toLocaleLowerCase().includes(query))
      return [node];
    const children = filterMenuPermissionTree(node.children, query);
    return children.length ? [{ ...node, children }] : [];
  });
}
