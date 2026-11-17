<script setup lang="ts">
import { ref, watch, nextTick, onUnmounted } from "vue";

/**
 * 手机端底部弹层 —— 菜单 / 子项列表 / tab 选择器共用。
 *
 * 抽出来的起因:此前菜单是「把桌面侧边栏改造成底部面板」,子项列表是 el-drawer,
 * 两者外观与行为都不一致(一个有手柄没动画收尾、一个有动画但样式不对)。
 * 同一种东西不该有两套实现。
 *
 * 三条关闭路径(拖拽 / 点遮罩 / 选中某项)全部走同一个 dismiss(),因此动画一致;
 * 且都从**当前位置**开始收,不会先跳回原位再播动画。
 */

const open = defineModel<boolean>({ required: true });

const props = withDefaults(
  defineProps<{
    /** 关闭阈值:下滑超过这个距离松手即收起 */
    closeAt?: number;
    /** 面板最大高度;内容不足时自适应变矮 */
    maxHeight?: string;
  }>(),
  { closeAt: 70, maxHeight: "min(72vh, 560px)" }
);

const DURATION = 260;

const mounted = ref(false); // 元素是否在 DOM 里
const shown = ref(false); // 是否处于"已升起"状态(驱动 CSS 过渡)
const sheetRef = ref<HTMLElement | null>(null);
const bodyRef = ref<HTMLElement | null>(null);

let timer: ReturnType<typeof setTimeout> | null = null;
function clearTimer() {
  if (timer) {
    clearTimeout(timer);
    timer = null;
  }
}

watch(
  open,
  v => {
    clearTimer();
    if (v) {
      mounted.value = true;
      // 先挂载在「收起位」,下一帧再升起,否则没有过渡起点
      nextTick(() => requestAnimationFrame(() => (shown.value = true)));
    } else if (mounted.value) {
      dismiss(false);
    }
  },
  { immediate: true }
);

/** 唯一的关闭入口:从当前位置(含拖拽中的位移)平滑收起 */
function dismiss(notify = true) {
  const el = sheetRef.value;
  if (el) {
    el.style.transition = `transform ${DURATION}ms cubic-bezier(.32,.72,0,1)`;
    el.style.transform = "translate3d(0, 100%, 0)";
  }
  shown.value = false; // 遮罩同步淡出
  clearTimer();
  timer = setTimeout(() => {
    mounted.value = false;
    if (el) {
      el.style.transition = "";
      el.style.transform = "";
    }
    if (notify) open.value = false;
  }, DURATION);
}

/* ---------- 下滑关闭 ----------
 * 两种起手都算数:
 *   1) 从顶部手柄起手 —— 任何时候都能拖
 *   2) 从内容区起手,且列表**已滚到顶** —— 继续下滑就接力成拖拽面板
 * 第 2 条是关键:滚到顶后手指还在往下,用户的意图就是收起面板,而不是继续滚。 */
let startY = 0;
let dy = 0;
let dragging = false;
let armed = false;

function onStart(e: TouchEvent) {
  startY = e.touches[0].clientY;
  dy = 0;
  dragging = false;
  const fromHandle = !!(e.target as HTMLElement)?.closest?.(".bs-handle");
  armed = fromHandle || (bodyRef.value?.scrollTop ?? 0) <= 0;
}

function onMove(e: TouchEvent) {
  if (!armed) return;
  const delta = e.touches[0].clientY - startY;
  if (!dragging) {
    if (delta <= 6) return; // 6px 内不抢手势,避免误触
    dragging = true;
    if (sheetRef.value) sheetRef.value.style.transition = "none";
  }
  dy = Math.max(0, delta);
  // 阻止列表继续滚 / 页面橡皮筋。此监听未加 .passive,可以 preventDefault
  e.preventDefault();
  if (sheetRef.value) {
    sheetRef.value.style.transform = `translate3d(0, ${dy}px, 0)`;
  }
}

function onEnd() {
  if (!dragging) return;
  dragging = false;
  if (dy > props.closeAt) {
    dismiss();
  } else {
    // 不够阈值:弹回原位(同样是动画,不瞬移)
    const el = sheetRef.value;
    if (el) {
      el.style.transition = `transform ${DURATION}ms cubic-bezier(.32,.72,0,1)`;
      el.style.transform = "";
    }
  }
}

onUnmounted(clearTimer);

defineExpose({ dismiss });
</script>

<template>
  <Teleport to="body">
    <div v-if="mounted" class="bs-root">
      <div class="bs-mask" :class="{ shown }" @click="dismiss()" />
      <div
        ref="sheetRef"
        class="bs-sheet"
        :class="{ shown }"
        :style="{ maxHeight: props.maxHeight }"
        @touchstart.passive="onStart"
        @touchmove="onMove"
        @touchend="onEnd"
        @touchcancel="onEnd"
      >
        <div class="bs-handle"><span /></div>
        <div ref="bodyRef" class="bs-body"><slot :dismiss="dismiss" /></div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.bs-root {
  position: fixed;
  inset: 0;
  z-index: 2100;
}

.bs-mask {
  position: absolute;
  inset: 0;
  background: color-mix(in srgb, var(--ink-1000) 42%, transparent);
  opacity: 0;
  transition: opacity 260ms ease;
}

.bs-mask.shown {
  opacity: 1;
}

.bs-sheet {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  padding-bottom: env(safe-area-inset-bottom, 0px);
  background: var(--surface-panel);
  /* Apple HIG 面板圆角,弹层取更大值 */
  border-radius: 18px 18px 0 0;
  box-shadow: 0 -10px 34px color-mix(in srgb, var(--ink-900) 16%, transparent);
  transform: translate3d(0, 100%, 0);
  transition: transform 260ms cubic-bezier(0.32, 0.72, 0, 1);
}

.bs-sheet.shown {
  transform: none;
}

/* 手柄:整块 22px 作触摸区(4px 的视觉条抓不住);touch-action 交给 JS 判定 */
.bs-handle {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  height: 22px;
}

.bs-handle span {
  width: 36px;
  height: 4px;
  background: var(--line-strong);
  border-radius: 2px;
}

.bs-body {
  flex: 1;
  min-height: 0;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  overflow-y: auto;
}
</style>
