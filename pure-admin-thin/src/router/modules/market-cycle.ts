/**
 * 市场周期分析 — 静态内部工具页。
 *
 * showLink: false → 路由注册但不参与左菜单;菜单入口由 portal Tool 表
 * (open_mode=internal, route=/market-cycle/index)控制。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/market-cycle",
  component: Layout,
  redirect: "/market-cycle/index",
  meta: {
    title: "市场周期分析",
    icon: "ep:data-analysis",
    showLink: false,
    rank: 106
  },
  children: [
    {
      path: "/market-cycle/index",
      name: "MarketCycle",
      component: () => import("@/views/market-cycle/index.vue"),
      meta: { title: "市场周期分析", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
