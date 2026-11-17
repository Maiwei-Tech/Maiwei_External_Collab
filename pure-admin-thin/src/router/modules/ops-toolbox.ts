/**
 * 跨境运营工具箱 — 静态内部工具页。
 *
 * showLink: false → 路由注册但不参与左菜单;菜单入口由 portal Tool 表
 * (open_mode=internal, route=/ops-toolbox/index)控制。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/ops-toolbox",
  component: Layout,
  redirect: "/ops-toolbox/index",
  meta: {
    title: "运营工具箱",
    icon: "ep:suitcase",
    showLink: false,
    rank: 105
  },
  children: [
    {
      path: "/ops-toolbox/index",
      name: "OpsToolbox",
      component: () => import("@/views/ops-toolbox/index.vue"),
      meta: { title: "运营工具箱", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
