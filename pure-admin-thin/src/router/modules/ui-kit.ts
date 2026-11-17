/**
 * 组件库 — 门户视觉规范(质感光影 / 方案 B)的活样例,STYLE.md 指定的金标页。
 *
 * showLink: false → 不进左菜单,按地址 /ui-kit/index 打开。
 * 前端 meta.roles 守卫 2026-05 已删,静态路由等于所有登录用户可达;
 * 这页只有示意数据、不调任何接口,所以可以这样挂(会摊开真实数据的页面不行,见 PROJECT_DOCUMENTATION §十四)。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/ui-kit",
  component: Layout,
  redirect: "/ui-kit/index",
  meta: {
    title: "组件库",
    icon: "ep:magic-stick",
    showLink: false,
    rank: 115
  },
  children: [
    {
      path: "/ui-kit/index",
      name: "UiKit",
      component: () => import("@/views/ui-kit/index.vue"),
      meta: { title: "组件库", showLink: false }
    }
  ]
} satisfies RouteConfigsTable;
