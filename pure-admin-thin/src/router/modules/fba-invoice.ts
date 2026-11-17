/**
 * 服务商发票。
 * showLink: false —— 入口由门户 Tool 行控制(open_mode=internal),与 FBA 补货入库同规矩。
 * path 必须与 tools.route 逐字相同('/fba-invoice/index'),差一个字符就是点进去 404。
 */
const Layout = () => import("@/layout/index.vue");

export default [
  {
    path: "/fba-invoice",
    component: Layout,
    redirect: "/fba-invoice/index",
    meta: {
      title: "服务商发票",
      icon: "ri/file-excel-2-line",
      showLink: false,
      rank: 113
    },
    children: [
      {
        path: "/fba-invoice/index",
        name: "FbaInvoice",
        component: () => import("@/views/fba-invoice/index.vue"),
        meta: { title: "服务商发票", showLink: false, hiddenTag: false }
      }
    ]
  }
] satisfies Array<RouteConfigsTable>;
