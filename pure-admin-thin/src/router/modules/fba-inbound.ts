/**
 * FBA 补货入库。
 * showLink: false —— 入口由门户 Tool 行控制(open_mode=internal),与业务数据表同规矩。
 * path 必须与 tools.route 逐字相同('/fba-inbound/index'),差一个字符就是点进去 404。
 */
const Layout = () => import("@/layout/index.vue");

export default [
  {
    path: "/fba-inbound",
    component: Layout,
    redirect: "/fba-inbound/index",
    meta: {
      title: "FBA补货入库",
      icon: "ri/truck-line",
      showLink: false,
      rank: 112
    },
    children: [
      {
        path: "/fba-inbound/index",
        name: "FbaInbound",
        component: () => import("@/views/fba-inbound/index.vue"),
        meta: { title: "FBA补货入库", showLink: false, hiddenTag: false }
      }
    ]
  }
] satisfies Array<RouteConfigsTable>;
