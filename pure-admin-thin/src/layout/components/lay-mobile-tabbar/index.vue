<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { emitter } from "@/utils/mitt";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import { useAppStoreHook } from "@/store/modules/app";
import Menu2Fill from "~icons/ri/menu-2-fill";
import LayBottomSheet from "../lay-bottom-sheet/index.vue";
import TabPicker from "./TabPicker.vue";
import { useMobileNav, type NavDest } from "./useMobileNav";

defineOptions({ name: "LayMobileTabbar" });

const route = useRoute();
const router = useRouter();
const appStore = useAppStoreHook();
const { tabs, load } = useMobileNav();

const pickerVisible = ref(false);

const activePath = computed(() =>
  typeof route.meta?.activePath === "string"
    ? route.meta.activePath
    : route.path
);

/** 父菜单 tab 被点开后,浮层里要展示的子项 */
const childSheet = ref<NavDest | null>(null);
/** 弹层的开关与内容分开:关闭动画播完前内容不能被清掉,否则会先变空再收起 */
const childOpen = ref(false);

/** 高亮:自身命中,或(父菜单)其任一子页命中 */
function isActive(t: NavDest) {
  return (
    activePath.value === t.path ||
    !!t.children?.some(c => c.path === activePath.value)
  );
}

/** 父菜单不导航,浮出子项让用户选 —— 直接跳第一个子页等于替他做了没做过的选择 */
function onTab(t: NavDest) {
  if (t.group && t.children?.length) {
    childSheet.value = t;
    childOpen.value = true;
    return;
  }
  if (t.path !== route.path) router.push(t.path);
}

function goChild(path: string) {
  if (path !== route.path) router.push(path);
}

function openDrawer() {
  if (!appStore.sidebar.opened) appStore.toggleSideBar();
}

/* 长按任意位置进入自定义(仿 iOS 长按主屏编辑);
   抽屉里另有一个显式入口,不依赖用户猜到长按。 */
let timer: ReturnType<typeof setTimeout> | null = null;
function pressStart() {
  timer = setTimeout(() => {
    pickerVisible.value = true;
    navigator.vibrate?.(30);
  }, 600);
}
function pressEnd() {
  if (timer) {
    clearTimeout(timer);
    timer = null;
  }
}

/* 把底栏占位高度暴露成全局 CSS 变量,由内容区(lay-content 的 .main-content 与
   frame.vue 的 .frame)统一读取 —— 免得两处各写一份高度、改一处忘一处。
   本组件只在手机端渲染,卸载时清掉变量,桌面端读到的是 var(...,0px) 兜底值。

   值 = 底部间距 8px + 胶囊本体 56px。它是「安全区之上还需让出多少」,
   安全区本身由各使用处自己加 env(safe-area-inset-bottom),不重复计入。

   底栏在所有页面常驻(含收货/质检):菜单位置固定在右下角不再随页面移动。
   内嵌 H5 自己的固定操作条(确认收货)会落在 iframe 视口底部,而 frame.vue 已按
   本变量把 iframe 底部抬到底栏之上 —— 两条横条自然上下相叠,不会互相遮挡。 */
const TABBAR_H = 64;

/** 抽屉里的「自定义底部导航」入口(长按只是快捷方式,不能只靠它 —— 不可发现)。 */
function onPickerRequest() {
  pickerVisible.value = true;
}

onMounted(() => {
  load();
  document.documentElement.style.setProperty(
    "--mobile-tabbar-h",
    `${TABBAR_H}px`
  );
  emitter.on("openMobileNavPicker", onPickerRequest);
});
onUnmounted(() => {
  emitter.off("openMobileNavPicker", onPickerRequest);
  document.documentElement.style.removeProperty("--mobile-tabbar-h");
});

defineExpose({ openPicker: () => (pickerVisible.value = true) });
</script>

<template>
  <nav
    class="mobile-tabbar"
    @touchstart.passive="pressStart"
    @touchend.passive="pressEnd"
    @touchmove.passive="pressEnd"
    @contextmenu.prevent
  >
    <button
      v-for="t in tabs"
      :key="t.path"
      type="button"
      class="mt-item"
      :class="{ on: isActive(t) }"
      @click="onTab(t)"
    >
      <component :is="useRenderIcon(t.icon)" v-if="t.icon" class="mt-icon" />
      <span class="mt-label">{{ t.title }}</span>
      <!-- 小圆点:提示这一格点开是子项列表,不是直接跳页 -->
      <span v-if="t.group" class="mt-more" />
    </button>

    <button type="button" class="mt-item" @click="openDrawer">
      <component :is="useRenderIcon(Menu2Fill)" class="mt-icon" />
      <span class="mt-label">菜单</span>
    </button>
  </nav>

  <!-- 父菜单 tab 的子项浮层:与菜单、tab 选择器共用同一个底部弹层组件 -->
  <LayBottomSheet v-model="childOpen">
    <template #default="{ dismiss }">
      <div class="cs-head">
        <component
          :is="useRenderIcon(childSheet?.icon)"
          v-if="childSheet?.icon"
          class="cs-head-icon"
        />
        <span>{{ childSheet?.title }}</span>
      </div>
      <button
        v-for="c in childSheet?.children ?? []"
        :key="c.path"
        type="button"
        class="cs-item"
        :class="{ on: activePath === c.path }"
        @click="
          dismiss();
          goChild(c.path);
        "
      >
        <component :is="useRenderIcon(c.icon)" v-if="c.icon" class="cs-icon" />
        <span class="cs-title">{{ c.title }}</span>
      </button>
    </template>
  </LayBottomSheet>

  <TabPicker v-model="pickerVisible" />
</template>

<style scoped>
/* 浮起的圆角胶囊,而非平贴屏幕底边的满宽条 —— 与顶栏对称:
   .navbar 本身就是「圆角 + 描边 + 投影」的浮起 pill(lay-navbar),
   底部做成平条会让上下两端语言不一致。
   左右各留 10px、底部留 8px,让它真的"浮"在内容之上。 */
.mobile-tabbar {
  position: fixed;
  right: 10px;
  bottom: calc(env(safe-area-inset-bottom, 0px) + 8px);
  left: 10px;
  z-index: 999;
  display: flex;
  overflow: hidden;
  background: color-mix(in srgb, var(--surface-panel) 92%, transparent);
  border: 1px solid color-mix(in srgb, var(--line) 84%, transparent);
  border-radius: 22px;
  box-shadow:
    inset 0 1px 0 var(--studio-topline),
    0 8px 24px color-mix(in srgb, var(--ink-900) 12%, transparent);
  backdrop-filter: blur(14px);
}

.mt-item {
  position: relative; /* 供 .mt-more 小圆点定位 */
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 3px;
  align-items: center;
  justify-content: center;
  min-width: 0;
  /* 命中区 ≥44px:56px 高 × 四等分宽(390px 屏约 97px) */
  min-height: 56px;
  padding: 6px 4px;
  color: var(--ink-muted);
  cursor: pointer;
  background: transparent;
  border: none;
  -webkit-tap-highlight-color: transparent;
}

.mt-item.on {
  color: var(--brand-600);
}

/* 父菜单那格右上角的小圆点:点它出的是子项列表,不是直接跳页 */
.mt-more {
  position: absolute;
  top: 10px;
  right: 50%;
  width: 4px;
  height: 4px;
  margin-right: -16px;
  background: currentcolor;
  border-radius: 50%;
  opacity: 0.5;
}

/* ---- 子项浮层内容(外壳由 LayBottomSheet 提供) ---- */
.cs-head {
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 4px 14px 10px;
  font-size: 13px;
  color: var(--ink-faint);
  border-bottom: 1px solid var(--line);
}

.cs-head-icon {
  width: 16px;
  height: 16px;
}

.cs-item {
  display: flex;
  gap: 12px;
  align-items: center;
  width: 100%;
  /* 命中区 ≥44px */
  min-height: 52px;
  padding: 0 14px;
  font-size: 15.5px;
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: none;
}

.cs-item.on {
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 8%, transparent);
}

.cs-icon {
  flex: none;
  width: 19px;
  height: 19px;
}

.cs-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mt-icon {
  width: 22px;
  height: 22px;
}

.mt-label {
  max-width: 100%;
  overflow: hidden;
  /* 可点击文字 ≥13px(STYLE.md §3.2) */
  font-size: 13px;
  line-height: 1.2;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
