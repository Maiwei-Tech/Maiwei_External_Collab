import { $t } from "@/plugins/i18n";
const Layout = () => import("@/layout/index.vue");

export default [
  {
    path: "/supply-chain-reference-review",
    component: Layout,
    redirect: "/supply-chain-reference-review/index",
    meta: { title: "类似产品组长复核", showLink: false },
    children: [
      {
        path: "/supply-chain-reference-review/index",
        name: "SupplyChainReferenceReview",
        component: () => import("@/views/supply-chain/reference-review.vue"),
        meta: { title: "类似产品组长复核", showLink: false }
      }
    ]
  },
  // 通知直达和首页待办使用登录态入口；菜单ACL保持原样，数据仍由owner接口校验。
  {
    path: "/todo-inbox",
    component: Layout,
    redirect: "/todo-inbox/index",
    meta: { title: "我的待办", showLink: false },
    children: [
      {
        path: "/todo-inbox/index",
        name: "TodoInbox",
        component: () => import("@/views/todo/index.vue"),
        meta: { title: "我的待办", showLink: false }
      }
    ]
  },
  {
    path: "/embedded/shipping-approval",
    name: "EmbeddedShippingApproval",
    component: () => import("@/views/shipping-approval/index.vue"),
    meta: { title: "发货计划审批", showLink: false }
  },
  // 登录态嵌入页，无独立菜单；API 继续按账号店铺范围鉴权。
  {
    path: "/embedded/weekly-assessment",
    name: "EmbeddedWeeklyAssessment",
    component: () => import("@/views/puhuo-weekly-trend/index.vue"),
    meta: { title: "周趋势考核", showLink: false }
  },
  {
    path: "/amz/weekly-trend",
    redirect: to => ({ path: "/amz/merchandising", query: to.query }),
    meta: { title: "店铺经营复盘", showLink: false }
  },
  {
    path: "/login",
    name: "Login",
    component: () => import("@/views/login/index.vue"),
    meta: {
      title: $t("menus.pureLogin"),
      showLink: false
    }
  },
  // 全屏403（无权访问）页面
  {
    path: "/access-denied",
    name: "AccessDenied",
    component: () => import("@/views/error/403.vue"),
    meta: {
      title: $t("menus.pureAccessDenied"),
      showLink: false
    }
  },
  // 全屏500（服务器出错）页面
  {
    path: "/server-error",
    name: "ServerError",
    component: () => import("@/views/error/500.vue"),
    meta: {
      title: $t("menus.pureServerError"),
      showLink: false
    }
  },
  // 面试考试(无需登录,独立路由)
  {
    path: "/exam/start",
    name: "ExamStart",
    component: () => import("@/views/exam/start.vue"),
    meta: { title: "面试考试", showLink: false }
  },
  {
    path: "/exam/start/:code",
    name: "ExamStartByCode",
    component: () => import("@/views/exam/start.vue"),
    meta: { title: "面试考试", showLink: false }
  },
  {
    path: "/exam/take/:id",
    name: "ExamTake",
    component: () => import("@/views/exam/take.vue"),
    meta: { title: "答题中", showLink: false }
  },
  {
    path: "/exam/result/:id",
    name: "ExamResult",
    component: () => import("@/views/exam/result.vue"),
    meta: { title: "考试结果", showLink: false }
  },
  // 员工在职考试 · 登录态全屏答题页(设计 §8.1)。
  // 复用候选人答题页的全屏视觉体系,但走门户 JWT + get_current_active_user,
  // 不在 isPublicAssessmentRoute 白名单里 —— 未登录会被 router.beforeEach 正常拦到 /login。
  // 菜单入口 /online-exam(列表)与隐藏的 /online-exam/review/:attemptId 走后端
  // /get-async-routes 动态路由(套 Layout);本页需要沉浸式全屏,独立注册在此,不套 Layout。
  {
    path: "/online-exam/take/:attemptId",
    name: "OnlineExamTake",
    component: () => import("@/views/online-exam/take.vue"),
    meta: { title: "答题中", showLink: false }
  },
  // DISC 测评(无需登录,独立路由)
  {
    path: "/disc/start",
    name: "DiscStart",
    component: () => import("@/views/disc/start.vue"),
    meta: { title: "DISC 测评", showLink: false }
  },
  {
    path: "/disc/take/:id",
    name: "DiscTake",
    component: () => import("@/views/disc/take.vue"),
    meta: { title: "DISC 测评中", showLink: false }
  },
  {
    path: "/disc/result/:id",
    name: "DiscResult",
    component: () => import("@/views/disc/result.vue"),
    meta: { title: "DISC 测评结果", showLink: false }
  },
  // MBTI 十六型测评(候选人免登录;登录员工从「在线考试 → 性格测评」页签进来,
  // 走的是同一套页面 —— 作答链路只认 X-Mbti-Token,不分登录态)。
  // ⚠️ 还必须在 router/index.ts 的 isPublicAssessmentRoute() 放行 /mbti/,
  //    否则未登录会被守卫重定向到 /login(DISC 踩过这个坑)。
  {
    path: "/mbti/start",
    name: "MbtiStart",
    component: () => import("@/views/mbti/start.vue"),
    meta: { title: "性格测评", showLink: false }
  },
  {
    path: "/mbti/take/:id",
    name: "MbtiTake",
    component: () => import("@/views/mbti/take.vue"),
    meta: { title: "性格测评中", showLink: false }
  },
  {
    path: "/mbti/result/:id",
    name: "MbtiResult",
    component: () => import("@/views/mbti/result.vue"),
    meta: { title: "性格测评结果", showLink: false }
  },
  {
    path: "/redirect",
    component: Layout,
    meta: {
      title: $t("status.pureLoad"),
      showLink: false
    },
    children: [
      {
        path: "/redirect/:path(.*)",
        name: "Redirect",
        component: () => import("@/layout/redirect.vue")
      }
    ]
  }
] satisfies Array<RouteConfigsTable>;
