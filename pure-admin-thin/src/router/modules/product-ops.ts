/**
 * 运营产品列表 — 静态路由。
 *
 * showLink: false → 路由注册但不参与左菜单;菜单入口由 portal Tool 表
 * (open_mode=internal, route=/product-ops/index)控制。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/product-ops",
  component: Layout,
  redirect: "/product-ops/index",
  meta: {
    title: "运营产品列表",
    icon: "ep:goods",
    showLink: false,
    rank: 101
  },
  children: [
    {
      path: "/product-ops/index",
      name: "ProductOps",
      component: () => import("@/views/product-ops/index.vue"),
      meta: { title: "运营产品列表", showLink: false, hiddenTag: false }
    },
    {
      // 作图队列(仅管理员;后端 require_admin 兜底,入口仅 admin 可见)
      path: "/product-ops/queue",
      name: "ProductOpsQueue",
      component: () => import("@/views/product-ops/queue.vue"),
      meta: { title: "作图队列", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
