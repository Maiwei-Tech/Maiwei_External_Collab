/**
 * 重新生成发货单 — 内部工具页。
 *
 * showLink: false → 路由注册但不参与左菜单;入口由 portal Tool 表
 * (open_mode=internal, route=/yingdao/index)控制,可见性走 Tool ACL。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/yingdao",
  component: Layout,
  redirect: "/yingdao/index",
  meta: {
    title: "重新生成发货单",
    icon: "ri/refresh-line",
    showLink: false,
    rank: 110
  },
  children: [
    {
      path: "/yingdao/index",
      name: "YingdaoShippingOrder",
      component: () => import("@/views/yingdao/index.vue"),
      meta: { title: "重新生成发货单", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
