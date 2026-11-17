<script setup lang="ts">
import "animate.css";
// 引入 src/components/ReIcon/src/offlineIcon.ts 文件中所有使用addIcon添加过的本地图标
import "@/components/ReIcon/src/offlineIcon";
import { setType } from "./types";
import { useI18n } from "vue-i18n";
import { useLayout } from "./hooks/useLayout";
import { useAppStoreHook } from "@/store/modules/app";
import { useSettingStoreHook } from "@/store/modules/settings";
import { useDataThemeChange } from "@/layout/hooks/useDataThemeChange";
import {
  h,
  ref,
  watch,
  reactive,
  computed,
  onMounted,
  onBeforeMount,
  defineComponent
} from "vue";
import { useRoute } from "vue-router";
import {
  useDark,
  useGlobal,
  deviceDetection,
  useResizeObserver
} from "@pureadmin/utils";

import LayTag from "./components/lay-tag/index.vue";
import LayNavbar from "./components/lay-navbar/index.vue";
import LayContent from "./components/lay-content/index.vue";
import LaySetting from "./components/lay-setting/index.vue";
import NavVertical from "./components/lay-sidebar/NavVertical.vue";
import NavHorizontal from "./components/lay-sidebar/NavHorizontal.vue";
import BackTopIcon from "@/assets/svg/back_top.svg?component";
import LayMobileMenu from "./components/lay-mobile-menu/index.vue";
import LayMobileTabbar from "./components/lay-mobile-tabbar/index.vue";
import ReleaseAnnouncement from "@/components/ReleaseAnnouncement/index.vue";
import MessagePopup from "@/components/MessagePopup/index.vue";
import ImpersonateBanner from "./components/lay-impersonate/Banner.vue";

const { t } = useI18n();
const appWrapperRef = ref();
const { isDark } = useDark();
const { layout } = useLayout();
const route = useRoute();
const isMobile = deviceDetection();
const pureSetting = useSettingStoreHook();
const { $storage } = useGlobal<GlobalPropertiesApi>();

const set: setType = reactive({
  sidebar: computed(() => {
    return useAppStoreHook().sidebar;
  }),

  device: computed(() => {
    return useAppStoreHook().device;
  }),

  fixedHeader: computed(() => {
    return pureSetting.fixedHeader;
  }),

  classes: computed(() => {
    return {
      hideSidebar: !set.sidebar.opened,
      openSidebar: set.sidebar.opened,
      withoutAnimation: set.sidebar.withoutAnimation,
      mobile: set.device === "mobile"
    };
  }),

  hideTabs: computed(() => {
    return $storage?.configure.hideTabs;
  })
});

function setTheme(layoutModel: string) {
  window.document.body.setAttribute("layout", layoutModel);
  $storage.layout = {
    layout: `${layoutModel}`,
    theme: $storage.layout?.theme,
    darkMode: $storage.layout?.darkMode,
    sidebarStatus: $storage.layout?.sidebarStatus,
    epThemeColor: $storage.layout?.epThemeColor,
    themeColor: $storage.layout?.themeColor,
    overallStyle: $storage.layout?.overallStyle
  };
}

function toggle(device: string, bool: boolean) {
  useAppStoreHook().toggleDevice(device);
  useAppStoreHook().toggleSideBar(bool, "resize");
}

function isBiWorkspaceRoute(path: string) {
  return ["/amz/", "/warehouse-bi/", "/shipping/", "/shipping-board/"].some(
    prefix => path.startsWith(prefix)
  );
}

watch(
  () => route.path,
  path => {
    const appStore = useAppStoreHook();
    if (
      appStore.device !== "mobile" &&
      appStore.sidebar.opened &&
      isBiWorkspaceRoute(path)
    ) {
      appStore.toggleSideBar();
    }
  },
  { immediate: true }
);

// 判断是否可自动关闭菜单栏
let isAutoCloseSidebar = true;

useResizeObserver(appWrapperRef, entries => {
  if (isMobile) return;
  const entry = entries[0];
  const [{ inlineSize: width, blockSize: height }] = entry.borderBoxSize;
  useAppStoreHook().setViewportSize({ width, height });
  width <= 760 ? setTheme("vertical") : setTheme(useAppStoreHook().layout);
  /** width app-wrapper类容器宽度
   * 0 < width <= 760 隐藏侧边栏
   * 760 < width <= 990 折叠侧边栏
   * width > 990 展开侧边栏
   */
  if (width > 0 && width <= 760) {
    toggle("mobile", false);
    isAutoCloseSidebar = true;
  } else if (width > 760 && width <= 990) {
    if (isAutoCloseSidebar) {
      toggle("desktop", false);
      isAutoCloseSidebar = false;
    }
  } else if (width > 990 && !set.sidebar.isClickCollapse) {
    toggle("desktop", true);
    isAutoCloseSidebar = true;
  } else {
    toggle("desktop", false);
    isAutoCloseSidebar = false;
  }
});

onMounted(() => {
  if (isMobile) {
    toggle("mobile", false);
  }
});

onBeforeMount(() => {
  useDataThemeChange().dataThemeChange($storage.layout?.overallStyle);
});

const LayHeader = defineComponent({
  name: "LayHeader",
  render() {
    return h(
      "div",
      {
        class: ["layout-chrome", { "fixed-header": set.fixedHeader }],
        style: [
          set.hideTabs && layout.value.includes("horizontal")
            ? isDark.value
              ? "box-shadow: 0 1px 4px #0d0d0d"
              : "box-shadow: 0 1px 4px rgba(0, 21, 41, 0.08)"
            : ""
        ]
      },
      {
        default: () => {
          // vertical 布局：标签页与右侧控件合并为一行（去掉单独的面包屑行）
          const mergeTopBar =
            layout.value === "vertical" &&
            !pureSetting.hiddenSideBar &&
            set.device !== "mobile";
          if (mergeTopBar) {
            return [
              h("div", { class: "chrome-merged" }, [
                h(LayTag, { class: "chrome-tag-grow" }),
                h(LayNavbar, { class: "chrome-nav-inline" })
              ])
            ];
          }
          return [
            !pureSetting.hiddenSideBar &&
            (layout.value.includes("vertical") || layout.value.includes("mix"))
              ? h(LayNavbar)
              : null,
            !pureSetting.hiddenSideBar && layout.value.includes("horizontal")
              ? h(NavHorizontal)
              : null,
            // 手机端标签栏几乎无用，却占约 40px 竖向空间，故隐藏
            // （lay-content 的 hasTagRail 同步把 padding-top 收到 58px）。
            //
            // 必须「渲染但不可见」，不能不渲染：标签注册链路整条都长在 LayTag 内部——
            // 手机抽屉侧边栏用的 NavVertical 点菜单 → useNav.menuSelect 发 changLayoutRoute
            // → 全仓仅 lay-tag/index.vue 一处监听 → dynamicRouteTag 把标签压进 multiTags
            // （router/index.ts 那条 push 兜底被 MultiTagsCache:true 挡住，不执行）。
            // 不渲染 = 连注册一起关掉，手机端访问过的页面会在窗口拉宽后集体缺失。
            //
            // 用内联 style 而非 class + scoped CSS：LayTag 由 LayHeader（本文件 script 里的
            // defineComponent，无 __scopeId）渲染，其根节点拿不到本文件的 data-v-*，scoped
            // 规则会静默失配；内联 style 不涉及 scope-id，且稳压 .tags-view{display:flex}。
            h(
              LayTag,
              set.device === "mobile" ? { style: { display: "none" } } : null
            )
          ];
        }
      }
    );
  }
});
</script>

<template>
  <div ref="appWrapperRef" :class="['app-wrapper', set.classes]">
    <!-- 手机端菜单是底部弹层(自带遮罩与动画,见 lay-bottom-sheet);
         桌面才用侧边栏 NavVertical。二者互斥,不再让同一个组件两头迁就。 -->
    <LayMobileMenu v-if="set.device === 'mobile'" />
    <NavVertical
      v-else
      v-show="
        !pureSetting.hiddenSideBar &&
        (layout.includes('vertical') || layout.includes('mix'))
      "
    />
    <div
      :class="[
        'main-container',
        pureSetting.hiddenSideBar ? 'main-hidden' : ''
      ]"
    >
      <div v-if="set.fixedHeader">
        <LayHeader />
        <!-- 主体内容 -->
        <LayContent :fixed-header="set.fixedHeader" />
      </div>
      <el-scrollbar v-else>
        <!-- 同 lay-content:手机端不出回到顶部(浮层压住底部导航,触屏上滑即可回顶) -->
        <el-backtop
          v-if="set.device !== 'mobile'"
          :title="t('buttons.pureBackTop')"
          target=".main-container .el-scrollbar__wrap"
        >
          <BackTopIcon />
        </el-backtop>
        <LayHeader />
        <!-- 主体内容 -->
        <LayContent :fixed-header="set.fixedHeader" />
      </el-scrollbar>
    </div>
    <!-- 手机端底部导航:3 个用户自定义 tab + 固定的「菜单」(拉起抽屉)。
         抽屉保留,但从左上角唯一入口降级为底部长尾入口 —— 高频页放进拇指区。 -->
    <LayMobileTabbar v-if="set.device === 'mobile'" />

    <!-- 系统设置 -->
    <LaySetting />
    <!-- 发布更新公告:进门户弹一次(按用户记录已读) -->
    <ReleaseAnnouncement />
    <!-- 站内消息弹窗:进门户弹最新一条未读且 popup 的消息(独立于公告) -->
    <MessagePopup />
    <ImpersonateBanner />
  </div>
</template>

<style lang="scss" scoped>
.app-wrapper {
  position: relative;
  width: 100%;
  height: 100%;

  &::after {
    clear: both;
    display: table;
    content: "";
  }

  &.mobile.openSidebar {
    position: fixed;
    top: 0;
  }
}

.app-mask {
  position: absolute;
  top: 0;
  z-index: 2001;
  width: 100%;
  height: 100%;
  background: #000;
  opacity: 0.3;
}

.re-screen {
  margin-top: 12px;
}

.layout-chrome.fixed-header {
  padding: 6px 12px 0;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--surface-base) 96%, transparent),
    color-mix(in srgb, var(--surface-base) 78%, transparent)
  );
  backdrop-filter: blur(10px);
}
</style>
