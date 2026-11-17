/**
 * 定时任务执行记录内页 — 静态路由(showLink: false,不进左菜单)。
 *
 * 入口在 /system/scheduler(定时任务管理页)的「Todo 每日推送」行的「记录」按钮。
 * 父路径用 /system/scheduler-runs(与后端动态菜单的 /system/scheduler 区分,避免冲突)。
 * 仅管理员可用:后端 /api/admin/scheduler/* 走 require_admin,入口仅在管理页可见。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/system/scheduler-runs",
  component: Layout,
  redirect: "/system/scheduler-runs/index",
  meta: {
    title: "定时任务执行记录",
    icon: "ep:document",
    showLink: false,
    rank: 102
  },
  children: [
    {
      path: "/system/scheduler-runs/index",
      name: "SchedulerJobRuns",
      component: () => import("@/views/system/scheduler/runs.vue"),
      meta: { title: "执行记录", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
