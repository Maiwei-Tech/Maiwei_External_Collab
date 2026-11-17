const Layout = () => import("@/layout/index.vue");

export default [
  {
    path: "/fba-automation",
    component: Layout,
    redirect: "/fba-automation/index",
    meta: {
      title: "FBA 自动服务任务",
      icon: "ri/task-line",
      showLink: false,
      rank: 114
    },
    children: [
      {
        path: "/fba-automation/requests/:requestId",
        name: "FbaAutomationRequest",
        component: () => import("@/views/fba-automation/request.vue"),
        meta: {
          title: "FBA 提交详情",
          showLink: false,
          hiddenTag: false,
          roles: ["admin"],
          keepAlive: false
        }
      },
      {
        path: "/fba-automation/index",
        name: "FbaAutomation",
        component: () => import("@/views/fba-automation/index.vue"),
        meta: {
          title: "FBA 自动服务任务",
          showLink: false,
          hiddenTag: false,
          reuseByPath: true,
          roles: ["admin"]
        }
      },
      {
        path: "/fba-automation/jobs/:jobId",
        name: "FbaAutomationJob",
        component: () => import("@/views/fba-automation/detail.vue"),
        meta: {
          title: "FBA 自动任务详情",
          showLink: false,
          hiddenTag: false,
          roles: ["admin"],
          keepAlive: false
        }
      }
    ]
  }
] satisfies Array<RouteConfigsTable>;
