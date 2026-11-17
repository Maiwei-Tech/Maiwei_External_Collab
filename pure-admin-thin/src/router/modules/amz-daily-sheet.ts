/**
 * 每日单量库存表(原影刀 RPA)。
 * showLink: false —— 入口由门户 Tool 行控制(open_mode=internal),同服务商发票 / FBA 补货入库。
 * path 必须与 tools.route 逐字相同('/amz-daily-sheet/index'),差一个字符就是点进去 404。
 */
const Layout = () => import("@/layout/index.vue");

export default [
  {
    path: "/amz-daily-sheet",
    component: Layout,
    redirect: "/amz-daily-sheet/index",
    meta: {
      title: "每日单量库存表",
      icon: "ri/table-line",
      showLink: false,
      rank: 114
    },
    children: [
      {
        path: "/amz-daily-sheet/index",
        name: "AmzDailySheet",
        component: () => import("@/views/amz-daily-sheet/index.vue"),
        meta: { title: "每日单量库存表", showLink: false, hiddenTag: false }
      }
    ]
  }
] satisfies Array<RouteConfigsTable>;
