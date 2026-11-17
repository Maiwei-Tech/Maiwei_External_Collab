/**
 * 商品图 AI 工作台 — 内部工具页的静态路由注册(只挂载组件,不出菜单)。
 *
 * showLink: false → 路由保持可达(直接访问 /prompt-gen/index 能进页面),
 * 但不参与左侧菜单渲染。菜单显示由 portal 的 tools 表(open_mode=internal,
 * pinned_to_menu=true)统一控制。
 *
 * 新增其他内部工具页时,同样的模式:
 *   1. 这里建静态路由(showLink: false)
 *   2. 部署迁移注册 open_mode=internal 的 tool 记录及显式授权
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/prompt-gen",
  component: Layout,
  redirect: "/prompt-gen/index",
  meta: {
    title: "商品图 AI 工作台",
    icon: "ep:magic-stick",
    showLink: false, // 菜单由 portal tools 表控制
    rank: 80
  },
  children: [
    {
      path: "/prompt-gen/index",
      name: "PromptGen",
      component: () => import("@/views/prompt-gen/index.vue"),
      // hiddenTag: false → 不在左菜单(showLink: false),但点击后进多标签页
      meta: { title: "商品图 AI 工作台", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
