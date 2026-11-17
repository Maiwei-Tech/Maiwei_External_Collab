<script setup lang="ts">
/**
 * 8 色 swatch 颜色选择器 — 给 TodoList 选颜色用。
 *
 * 视觉签名(STYLE.md §3.23):
 *  - 8 个 22px 圆形 swatch · 4×2 grid 排列(在 ~190px 窄容器里也能呼吸)
 *  - hover 缩放 1.12
 *  - active 中心一个 6×6 白点(radio button 风,不抢色)
 *
 * 8 色覆盖:warm / cool / neutral 三类,饱和度适中,适合长期看的业务工具。
 * 第一个固定是 brand-600(#024EBA)— 默认/兜底色,也是新建 list 默认选中态。
 */
defineOptions({ name: "ListColorPicker" });

defineProps<{
  modelValue: string | null | undefined;
}>();

const emit = defineEmits<{
  "update:modelValue": [v: string];
}>();

/** 8 色 — 业务工具向,饱和度受控不刺眼 */
const COLORS: ReadonlyArray<{ hex: string; label: string }> = [
  { hex: "#024EBA", label: "默认蓝" },
  { hex: "#1E40AF", label: "深蓝" },
  { hex: "#0F9D58", label: "绿" },
  { hex: "#E8A93B", label: "琥珀" },
  { hex: "#C2410C", label: "砖红" },
  { hex: "#7C3AED", label: "紫" },
  { hex: "#0891B2", label: "青" },
  { hex: "#6B7280", label: "灰" }
];
</script>

<template>
  <div class="lcp" role="radiogroup" aria-label="选择分类颜色">
    <button
      v-for="c in COLORS"
      :key="c.hex"
      type="button"
      class="lcp-swatch"
      :class="{ active: modelValue === c.hex }"
      :style="{ '--swatch-color': c.hex }"
      :title="c.label"
      :aria-label="c.label"
      :aria-checked="modelValue === c.hex"
      role="radio"
      @click="emit('update:modelValue', c.hex)"
    />
  </div>
</template>

<style scoped lang="scss">
.lcp {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  justify-items: center;
  gap: 10px 12px;
}

.lcp-swatch {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  padding: 0;
  border: 0;
  background: var(--swatch-color);
  cursor: pointer;
  position: relative;
  outline: 0;
  transition:
    transform 0.12s ease,
    box-shadow 0.12s ease;

  /* 浅色 swatch(灰、琥珀等)在白底易跟背景混 — 加 inset 内描边给一个边界 */
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--swatch-color) 70%, #000);

  &:hover {
    transform: scale(1.12);
  }

  /* 选中态:中心一个 6×6 白点(radio 风,不抢 swatch 颜色) */
  &::after {
    content: "";
    position: absolute;
    top: 50%;
    left: 50%;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #fff;
    transform: translate(-50%, -50%) scale(0.4);
    opacity: 0;
    transition:
      opacity 0.15s ease,
      transform 0.2s cubic-bezier(0.32, 0.72, 0.4, 1);
    pointer-events: none;
  }
  &.active::after {
    opacity: 1;
    transform: translate(-50%, -50%) scale(1);
  }

  /* 键盘 focus 单独样式 — outline 不易跟 swatch 颜色融合 */
  &:focus-visible {
    box-shadow:
      inset 0 0 0 1px color-mix(in srgb, var(--swatch-color) 70%, #000),
      0 0 0 2px var(--surface-panel),
      0 0 0 4px var(--brand-600);
  }
}
</style>
