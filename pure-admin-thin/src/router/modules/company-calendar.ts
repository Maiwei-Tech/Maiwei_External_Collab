/**
 * 公司日历 — 静态内部工具页。
 *
 * showLink: false → 路由注册但不参与左菜单;菜单入口由 portal Tool 表
 * (open_mode=internal, route=/company-calendar/index)控制。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/company-calendar",
  component: Layout,
  redirect: "/company-calendar/index",
  meta: {
    title: "公司日历",
    icon: "ri/calendar-line",
    showLink: false,
    rank: 108
  },
  children: [
    {
      path: "/company-calendar/index",
      name: "CompanyCalendar",
      component: () => import("@/views/company-calendar/index.vue"),
      meta: { title: "公司日历", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
