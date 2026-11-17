/**
 * 批量库存查询 — 运营工具页。
 *
 * showLink: false → 路由注册但不参与左菜单;入口由 portal Tool 表
 * (open_mode=internal, route=/stock-check/index)控制,可见性走 Tool ACL。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/stock-check",
  component: Layout,
  redirect: "/stock-check/index",
  meta: {
    title: "批量库存查询",
    icon: "ri/box-3-line",
    showLink: false,
    rank: 116
  },
  children: [
    {
      path: "/stock-check/index",
      name: "StockCheck",
      component: () => import("@/views/stock-check/index.vue"),
      meta: { title: "批量库存查询", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
