/**
 * 毛利计算器 — 静态内部工具页。
 *
 * showLink: false → 路由注册但不参与左菜单;菜单入口由 portal Tool 表
 * (open_mode=internal, route=/profit-calculator/index)控制。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/profit-calculator",
  component: Layout,
  redirect: "/profit-calculator/index",
  meta: {
    title: "毛利计算器",
    icon: "ep:coin",
    showLink: false,
    rank: 104
  },
  children: [
    {
      path: "/profit-calculator/index",
      name: "ProfitCalculator",
      component: () => import("@/views/profit-calculator/index.vue"),
      meta: { title: "毛利计算器", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
