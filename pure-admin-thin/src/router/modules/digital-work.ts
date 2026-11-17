const Layout = () => import("@/layout/index.vue");

export default [
  {
    path: "/digital-requests",
    component: Layout,
    redirect: "/digital-requests/index",
    meta: { title: "提交数字化需求", showLink: false },
    children: [
      {
        path: "/digital-requests/index",
        name: "DigitalRequests",
        component: () => import("@/views/digital-work/requests.vue"),
        meta: { title: "提交数字化需求", showLink: false }
      }
    ]
  },
  {
    // 历史待办、通知及收藏保持可寻址；工作台组件按服务端权限引导到独立需求工具。
    path: "/digital-work",
    name: "DigitalWorkIndexParent",
    component: Layout,
    redirect: "/digital-work/index",
    meta: { title: "数字化工作台", showLink: false },
    children: [
      {
        path: "/digital-work/index",
        name: "DigitalWorkIndex",
        component: () => import("@/views/digital-work/index.vue"),
        meta: { title: "数字化工作台", showLink: false }
      },
      {
        path: "/digital-work/ai-scenarios",
        name: "AiScenarioReviews",
        component: () => import("@/views/digital-work/ai-scenarios.vue"),
        meta: { title: "AI场景五步确认", showLink: false }
      }
    ]
  }
] satisfies RouteConfigsTable[];
