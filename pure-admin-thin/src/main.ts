import App from "./App.vue";
import router from "./router";
import { setupStore } from "@/store";
import { useI18n } from "@/plugins/i18n";
import { getPlatformConfig } from "./config";
import { MotionPlugin } from "@vueuse/motion";
// import { useEcharts } from "@/plugins/echarts";
import { createApp, type Directive } from "vue";
import { useElementPlus } from "@/plugins/elementPlus";
import { injectResponsiveStorage } from "@/utils/responsive";
import { initAnalytics } from "@/utils/analytics";
import { renderBootError } from "@/utils/bootError";
import {
  installChunkReloadGuard,
  clearChunkReloadCount
} from "@/utils/chunkReload";

import Table from "@pureadmin/table";
// import PureDescriptions from "@pureadmin/descriptions";

// 引入重置样式
import "./style/reset.scss";
// 本地字体
/* 字体:
 * - Smiley Sans:src/style/index.scss 的 @font-face 加载(本地 woff2)
 * - Inter:英文 / 数字,300–700 五档
 * - JetBrains Mono:表格/SKU 等宽数字
 * - Noto Sans SC:中文字符兜底(若用户机器没装 YaHei Light / PingFang)
 */
import "@fontsource/inter/300.css";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
// 600 / 700:全站写了约 900 处 font-weight ≥ 600。只载到 500 时浏览器把 500 硬描粗,
// 2026-09-24 实测字宽与 500 相同、墨量比真 600 还多 18%(发糊)。
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "@fontsource/jetbrains-mono/600.css";
import "@fontsource/jetbrains-mono/700.css";
import "@fontsource/noto-sans-sc/chinese-simplified-300.css";
import "@fontsource/noto-sans-sc/chinese-simplified-400.css";
// 500 给点歌台歌词用(24px + 模糊梯度)。实测糊化率 0.653,优于微软雅黑 500 的 0.788。
// 这个 CSS 文件本身只有 300 字节;1.1MB 的 woff2 只在真有元素匹配到「Noto Sans SC
// 且字重 500」时才下载 —— 别的页面字体栈里雅黑排在前面,不会触发。
import "@fontsource/noto-sans-sc/chinese-simplified-500.css";
// 导入公共样式
import "./style/index.scss";
// 一定要在main.ts中导入tailwind.css，防止vite每次hmr都会请求src/style/index.scss整体css文件导致热更新慢的问题
import "./style/tailwind.css";
import "element-plus/dist/index.css";
// 导入字体图标
import "./assets/iconfont/iconfont.js";
import "./assets/iconfont/iconfont.css";

// 发版后旧页面去要已被删除的 chunk → 自动刷新一次(带防死循环闸)。
// 越早挂越好:懒加载路由随时可能触发。
installChunkReloadGuard();

const app = createApp(App);

// 自定义指令
import * as directives from "@/directives";
Object.keys(directives).forEach(key => {
  app.directive(key, (directives as { [key: string]: Directive })[key]);
});

// 全局注册@iconify/vue图标库
import {
  IconifyIconOffline,
  IconifyIconOnline,
  FontIcon
} from "./components/ReIcon";
app.component("IconifyIconOffline", IconifyIconOffline);
app.component("IconifyIconOnline", IconifyIconOnline);
app.component("FontIcon", FontIcon);

// 图标统一渲染 / 选择控件(工具·看板·书签复用)
import EntityIcon from "@/components/IconField/EntityIcon.vue";
import IconField from "@/components/IconField/IconField.vue";
app.component("EntityIcon", EntityIcon);
app.component("IconField", IconField);

// 注:全局按钮级别权限组件 <Auth /> 和 <Perms /> 已删除(ACL 重构 2026-05)。
// 它们包装的 hasAuth/hasPerms 函数早已是僵尸(view 文件 0 处引用)。

// 全局注册vue-tippy
import "tippy.js/dist/tippy.css";
import "tippy.js/themes/light.css";
import VueTippy from "vue-tippy";
app.use(VueTippy);

getPlatformConfig(app)
  .then(async config => {
    setupStore(app);
    app.use(router);
    await router.isReady();
    // 页面访问埋点(零侵入,挂新增的 afterEach)
    initAnalytics(router);
    injectResponsiveStorage(app, config);
    app.use(MotionPlugin).use(useI18n).use(useElementPlus).use(Table);
    // .use(PureDescriptions)
    // .use(useEcharts);
    app.mount("#app");
    // 启动成功 → chunk 自动刷新的连续失败计数清零
    clearChunkReloadCount();
  })
  // 没有这个 catch 的话,启动链上任何一步失败(最常见:发版重启那几十秒里
  // platform-config.json 打空)都不会 mount,index.html 那个内联转圈就永远转下去,
  // 既不报错也不刷新。宁可给一句人话 + 一个重试按钮。
  .catch(error => {
    console.error("[boot] 启动失败", error);
    renderBootError(error);
  });
