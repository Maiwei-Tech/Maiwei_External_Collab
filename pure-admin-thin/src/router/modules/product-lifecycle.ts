/**
 * 产品生命全周期 — 静态路由。
 *
 * showLink:false → 路由注册但不参与左菜单；入口由后端下发在「云仓管理」中。
 * 导航跟随 warehouse_admin，接口另校验 product_lifecycle 权限。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/product-lifecycle",
  component: Layout,
  redirect: "/product-lifecycle/index",
  meta: {
    title: "产品生命全周期",
    icon: "ep:data-line",
    showLink: false,
    rank: 111
  },
  children: [
    {
      path: "/product-lifecycle/index",
      name: "ProductLifecycle",
      component: () => import("@/views/product-lifecycle/index.vue"),
      meta: { title: "产品生命全周期", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
