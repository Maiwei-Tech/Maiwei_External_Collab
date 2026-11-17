/**
 * 今天中午吃什么 — 静态内部工具页。
 *
 * showLink: false → 路由注册但不参与左菜单;菜单入口由 portal Tool 表
 * (open_mode=internal, route=/lunch-roulette/index)控制。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/lunch-roulette",
  component: Layout,
  redirect: "/lunch-roulette/index",
  meta: {
    title: "今天中午吃什么",
    icon: "ep:food",
    showLink: false,
    rank: 103
  },
  children: [
    {
      path: "/lunch-roulette/index",
      name: "LunchRoulette",
      component: () => import("@/views/lunch-roulette/index.vue"),
      meta: { title: "今天中午吃什么", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
