/**
 * 全流程指南 — 静态内部工具页。
 *
 * showLink: false → 路由注册但不参与左菜单;菜单入口由 portal Tool 表
 * (open_mode=internal, route=/document-center/index)控制。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/document-center",
  component: Layout,
  redirect: "/document-center/index",
  meta: {
    title: "全流程指南",
    icon: "ep:folder-opened",
    showLink: false,
    rank: 106
  },
  children: [
    {
      path: "/document-center/index",
      name: "DocumentCenter",
      component: () => import("@/views/document-center/index.vue"),
      meta: { title: "全流程指南", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
