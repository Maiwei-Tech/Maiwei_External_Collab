<script setup lang="ts">
import { useI18n } from "vue-i18n";
import LayFrame from "../lay-frame/index.vue";
import { useGlobal, isNumber } from "@pureadmin/utils";
import BackTopIcon from "@/assets/svg/back_top.svg?component";
import { h, computed, Transition, defineComponent } from "vue";
import { usePermissionStoreHook } from "@/store/modules/permission";
import { useMultiTagsStoreHook } from "@/store/modules/multiTags";
import { useAppStoreHook } from "@/store/modules/app";
import { useSettingStoreHook } from "@/store/modules/settings";

const props = defineProps({
  fixedHeader: Boolean
});

const { t } = useI18n();
const { $storage, $config } = useGlobal<GlobalPropertiesApi>();
const multiTagsStore = useMultiTagsStoreHook();
const pureApp = useAppStoreHook();
const pureSetting = useSettingStoreHook();

/** vertical 布局下顶部合并为一行（与 LayHeader 的合并条件一致） */
const isMergedTopBar = computed(() => {
  return (
    $storage?.layout?.layout === "vertical" &&
    !pureSetting.hiddenSideBar &&
    pureApp.device !== "mobile"
  );
});

const isKeepAlive = computed(() => {
  return $config?.KeepAlive;
});

const transitions = computed(() => {
  return route => {
    return route.meta.transition;
  };
});

const hideTabs = computed(() => {
  return $storage?.configure.hideTabs;
});

const stretch = computed(() => {
  return $storage?.configure.stretch;
});

const getMainWidth = computed(() => {
  return isNumber(stretch.value)
    ? stretch.value + "px"
    : stretch.value
      ? "1440px"
      : "100%";
});

const hasTagRail = computed(() => {
  // 手机端不渲染标签栏（见 layout/index.vue 的 LayHeader），此处同步收缩顶部预留
  return (
    pureApp.device !== "mobile" &&
    !hideTabs.value &&
    (multiTagsStore.multiTags?.length ?? 0) > 0
  );
});

const getSectionStyle = computed(() => {
  // 合并为一行时，标签页与 navbar 同行，按单行高度预留，避免顶部出现空白带
  const fixedHeaderPaddingTop =
    hasTagRail.value && !isMergedTopBar.value ? "88px" : "58px";
  const noFixedMinHeight =
    hasTagRail.value && !isMergedTopBar.value
      ? "calc(100svh - 78px)"
      : "calc(100svh - 48px)";

  return [
    props.fixedHeader ? `padding-top: ${fixedHeaderPaddingTop};` : "",
    props.fixedHeader ? "" : `padding-top: 0;min-height: ${noFixedMinHeight};`
  ];
});

const transitionMain = defineComponent({
  props: {
    route: {
      type: undefined,
      required: true
    }
  },
  render() {
    // 默认切页 = 动效件 ①「落定」:旧页 120ms 淡出、新页 240ms 淡入上浮(style/motion.scss)。
    // 2026-09-24 前是 PureAdmin 的 fade-transform,0.5s 滑出 + 0.5s 滑入,每次切页约 1 秒。
    const transitionName = transitions.value(this.route)?.name || "motion-page";
    const enterTransition = transitions.value(this.route)?.enterTransition;
    const leaveTransition = transitions.value(this.route)?.leaveTransition;
    return h(
      Transition,
      {
        name: enterTransition ? "pure-classes-transition" : transitionName,
        enterActiveClass: enterTransition
          ? `animate__animated ${enterTransition}`
          : undefined,
        leaveActiveClass: leaveTransition
          ? `animate__animated ${leaveTransition}`
          : undefined,
        mode: "out-in",
        appear: true
      },
      {
        default: () => [this.$slots.default()]
      }
    );
  }
});
</script>

<template>
  <section
    :class="[fixedHeader ? 'app-main' : 'app-main-nofixed-header']"
    :style="getSectionStyle"
  >
    <router-view>
      <template #default="{ Component, route }">
        <LayFrame :currComp="Component" :currRoute="route">
          <template #default="{ Comp, fullPath, frameInfo }">
            <el-scrollbar
              v-if="fixedHeader"
              :wrap-style="{
                display: 'flex',
                'flex-wrap': 'wrap',
                'max-width': getMainWidth,
                margin: '0 auto',
                transition: 'all 300ms cubic-bezier(0.4, 0, 0.2, 1)'
              }"
              :view-style="{
                display: 'flex',
                flex: 'auto',
                // 必须 minWidth:0 —— view 是 .el-scrollbar__wrap 的 flex 子项,
                // flex 子项默认 min-width:auto,收不到比自身 min-content 更窄。
                // 页面里任何一个宽 min-content 的块(如 KPI 的 5 列网格)都会把它顶宽,
                // 而 .main-content / 页面根都是 width:100%,于是整页按那个宽度放大,
                // 超出视口的部分被 .app-main 的 overflow-x:clip 裁掉 —— 手机上表现为
                // 右侧内容凭空消失(实测 393px 视口下页面根被顶到 922px)。
                minWidth: 0,
                // overflow: visible 让 sticky 能锚到外层 .el-scrollbar__wrap 的滚动容器,
                // 而不是 view 自己(view 不滚,会让 sticky 永不触发)。横向溢出由
                // .el-scrollbar__wrap 的 overflow:auto + .app-main 的 overflow-x:clip 兜底。
                overflow: 'visible',
                'flex-direction': 'column'
              }"
            >
              <!-- 手机端不出回到顶部:触屏上滑就能回顶,而它是固定在右下角的浮层,
                   正好压在底部导航「菜单」那一格上,挡住真正要点的东西 -->
              <el-backtop
                v-if="pureApp.device !== 'mobile'"
                :title="t('buttons.pureBackTop')"
                target=".app-main .el-scrollbar__wrap"
              >
                <BackTopIcon />
              </el-backtop>
              <div class="grow">
                <transitionMain :route="route">
                  <keep-alive
                    v-if="isKeepAlive"
                    :include="usePermissionStoreHook().cachePageList"
                  >
                    <component
                      :is="Comp"
                      :key="route.meta?.reuseByPath ? route.path : fullPath"
                      :frameInfo="frameInfo"
                      class="main-content"
                    />
                  </keep-alive>
                  <component
                    :is="Comp"
                    v-else
                    :key="route.meta?.reuseByPath ? route.path : fullPath"
                    :frameInfo="frameInfo"
                    class="main-content"
                  />
                </transitionMain>
              </div>
            </el-scrollbar>
            <div v-else class="grow">
              <transitionMain :route="route">
                <keep-alive
                  v-if="isKeepAlive"
                  :include="usePermissionStoreHook().cachePageList"
                >
                  <component
                    :is="Comp"
                    :key="route.meta?.reuseByPath ? route.path : fullPath"
                    :frameInfo="frameInfo"
                    class="main-content"
                  />
                </keep-alive>
                <component
                  :is="Comp"
                  v-else
                  :key="route.meta?.reuseByPath ? route.path : fullPath"
                  :frameInfo="frameInfo"
                  class="main-content"
                />
              </transitionMain>
            </div>
          </template>
        </LayFrame>
      </template>
    </router-view>
  </section>
</template>

<style scoped>
.app-main {
  position: relative;
  width: 100%;
  height: 100svh;
  /* stylelint-disable comment-empty-line-before */
  /* 用 clip 而不是 hidden — clip 视觉跟 hidden 一致(都防横向滚条), */
  /* 但 clip 不创建 BFC,不会把内部 position:sticky 当成自己的 scroll container, */
  /* 让 sticky 能正确锚到真正的滚动容器 .el-scrollbar__wrap                       */
  /* stylelint-enable comment-empty-line-before */
  overflow-x: clip;
}

.app-main-nofixed-header {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
}

.main-content {
  box-sizing: border-box;
  width: calc(100% - 48px);
  max-width: calc(100% - 48px);
  margin: 16px 24px 24px;
}

/* 手机端（等价 max-width:760px，与 layout/index.vue 的 ResizeObserver 阈值对齐；
   range 记法是 stylelint media-feature-range-notation 要求）：
   撤掉左右 24px 外边距占掉的 48px 宽度，让内容（含 frame.vue 的 iframe）全宽 */
@media (width <= 760px) {
  .main-content {
    width: 100%;
    max-width: 100%;
    /* 底部留出底栏高度 + 安全区,否则最后一屏被固定底栏盖住。
       --mobile-tabbar-h 由 lay-mobile-tabbar 按「当前页是否隐藏底栏」写入,
       自带底部操作条的页面(收货/质检)置 0,不留多余空白。 */
    margin: 8px 0
      calc(
        env(safe-area-inset-bottom, 0px) + var(--mobile-tabbar-h, 0px) + 12px
      );
  }
}
</style>
