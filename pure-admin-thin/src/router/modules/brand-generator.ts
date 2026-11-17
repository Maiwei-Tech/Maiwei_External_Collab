/**
 * Brand Generator — 内部工具页的静态路由注册(只挂载组件,不出菜单)。
 *
 * showLink: false → 路由保持可达(直接访问 /brand-generator/index 能进页面),
 * 但不参与左侧菜单渲染。菜单显示由 portal 的 tools 表(open_mode=internal,
 * pinned_to_menu=true)统一控制。
 *
 * 新增其他内部工具页时,同样的模式:
 *   1. 这里建静态路由(showLink: false)
 *   2. 管理员在「工具管理」配 open_mode=internal 的 tool 记录
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/brand-generator",
  component: Layout,
  redirect: "/brand-generator/index",
  meta: {
    title: "商标名生成",
    icon: "ep:magic-stick",
    showLink: false,
    rank: 81
  },
  children: [
    {
      path: "/brand-generator/index",
      name: "BrandGenerator",
      component: () => import("@/views/brand-generator/index.vue"),
      // hiddenTag: false → 不在左菜单(showLink: false),但点击后进多标签页
      meta: { title: "商标名生成", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
