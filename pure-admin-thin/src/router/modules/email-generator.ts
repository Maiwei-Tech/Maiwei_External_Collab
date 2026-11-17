/**
 * Email Generator — 邮箱用户名生成器(反字典攻击)。
 *
 * 跟 brand-generator 同模式:静态路由保持可达(/email-generator/index),
 * 不参与左侧菜单。如需在工具卡片 / 菜单露出,管理员在 portal「工具管理」
 * 加一条 open_mode=internal 的 tool 记录。
 *
 * docs/mail.md 算法 spec。
 */
const Layout = () => import("@/layout/index.vue");

export default {
  path: "/email-generator",
  component: Layout,
  redirect: "/email-generator/index",
  meta: {
    title: "邮箱名生成",
    icon: "ep:message",
    showLink: false,
    rank: 82
  },
  children: [
    {
      path: "/email-generator/index",
      name: "EmailGenerator",
      component: () => import("@/views/email-generator/index.vue"),
      // hiddenTag: false → 不在左菜单(showLink: false),但点击后进多标签页
      meta: { title: "邮箱名生成", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;
