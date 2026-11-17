/**
 * 产品图像搜索 — 静态内部工具页。
 *
 * showLink:false → 路由注册但不参与左菜单；菜单入口与 ACL 由 portal tools 表控制。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/image-search",
  component: Layout,
  redirect: "/image-search/index",
  meta: {
    title: "产品图像搜索",
    icon: "ep:picture",
    showLink: false,
    rank: 109
  },
  children: [
    {
      path: "/image-search/index",
      name: "ImageSearch",
      component: () => import("@/views/image-search/index.vue"),
      meta: { title: "产品图像搜索", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
