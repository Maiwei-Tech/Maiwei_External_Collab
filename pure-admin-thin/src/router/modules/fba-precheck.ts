const Layout = () => import("@/layout/index.vue");

export default {
  path: "/fba-precheck",
  component: Layout,
  redirect: "/fba-precheck/index",
  meta: { title: "FBA 发货前检查", icon: "ri/search-line", showLink: false },
  children: [
    {
      path: "/fba-precheck/index",
      name: "FbaPrecheck",
      component: () => import("@/views/fba-precheck/index.vue"),
      meta: {
        title: "FBA 发货前检查",
        showLink: false,
        hiddenTag: false,
        reuseByPath: true
      }
    }
  ]
} satisfies RouteConfigsTable;
