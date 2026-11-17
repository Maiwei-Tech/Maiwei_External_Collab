/**
 * 产品经营工作台详情 — 静态隐藏路由。
 *
 * 主入口仍由后端动态路由 `/amz/restock-workbench` 注册，component 指向
 * `ops-terminal/index`；这里只注册需要独立 URL、但不应出现在侧栏的详情页。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/ops-terminal",
  component: Layout,
  meta: {
    title: "产品经营工作台",
    showLink: false
  },
  children: [
    ...(import.meta.env.DEV ? [{
      path: "/ops-terminal/restock-demo",
      name: "RestockWorkflowDemo",
      component: () => import("@/views/ops-terminal/restock-demo.vue"),
      meta: { title: "今日备货 · 演示", showLink: false, hiddenTag: true, activePath: "/amz/restock-workbench" }
    }] : []),
    {
      path: "/ops-terminal/restock-snapshot",
      name: "RestockSnapshot",
      component: () => import("@/views/ops-terminal/restock-snapshot.vue"),
      meta: {
        title: "铺货备货快照",
        showLink: false,
        hiddenTag: true,
        activePath: "/amz/restock-workbench"
      }
    },
    ...(import.meta.env.DEV ? [{
      path: "/ops-terminal/weekly-preview",
      name: "WeeklyFocusPreview",
      component: () => import("@/views/ops-terminal/weekly.vue"),
      meta: { title: "周重点预览", showLink: false, reuseByPath: true, activePath: "/amz/restock-workbench" }
    }] : []),
    {
      path: "/ops-terminal/product",
      name: "OpsTerminalProduct",
      component: () => import("@/views/ops-terminal/product.vue"),
      meta: {
        title: "产品分析",
        showLink: false,
        hiddenTag: false,
        activePath: "/amz/restock-workbench"
      }
    }
  ]
} satisfies RouteConfigsTable;
