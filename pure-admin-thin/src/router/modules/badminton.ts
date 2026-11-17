const Layout = () => import("@/layout/index.vue");

export default {
  path: "/badminton",
  component: Layout,
  redirect: "/badminton/index",
  meta: {
    title: "羽毛球报名",
    icon: "ri/team-line",
    showLink: false,
    rank: 109
  },
  children: [
    {
      path: "/badminton/index",
      name: "BadmintonRegistration",
      component: () => import("@/views/badminton/index.vue"),
      meta: { title: "羽毛球报名", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
