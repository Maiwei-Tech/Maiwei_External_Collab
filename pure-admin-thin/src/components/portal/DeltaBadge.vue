<script setup lang="ts">
/**
 * 涨跌徽章 · 好坏色(2026-09-24 定) · STYLE.md §5.6
 * 颜色表示好坏,箭头表示方向:变好绿、变差红、持平灰。
 * better 说明指标「越高越好」还是「越低越好」—— ACOS、退款率、库龄这类要传 "down",
 * 否则 ACOS 上升会被画成绿色。
 */
import { computed } from "vue";

defineOptions({ name: "DeltaBadge" });

const props = withDefaults(
  defineProps<{
    /** 变化量,正数为上升 */
    value: number;
    /** 单位:百分比 "%"(默认),百分点 "pt",绝对值传 "" */
    unit?: string;
    /** 越高越好 "up"(默认)/ 越低越好 "down" */
    better?: "up" | "down";
    /** 最多保留几位小数 */
    digits?: number;
  }>(),
  { unit: "%", better: "up", digits: 1 }
);

const dir = computed(() =>
  props.value > 0 ? "up" : props.value < 0 ? "down" : "flat"
);
const tone = computed(() =>
  dir.value === "flat" ? "flat" : dir.value === props.better ? "good" : "bad"
);
const text = computed(
  () =>
    new Intl.NumberFormat("zh-CN", {
      maximumFractionDigits: props.digits
    }).format(Math.abs(props.value)) + props.unit
);
const arrow = computed(() => ({ up: "▲", down: "▼", flat: "–" })[dir.value]);
const verdict = computed(
  () => ({ good: "变好", bad: "变差", flat: "持平" })[tone.value]
);
</script>

<template>
  <span :class="['portal-delta', `is-${tone}`]" :title="verdict">
    <span class="pd-arrow" aria-hidden="true">{{ arrow }}</span>
    <span class="pd-num">{{ text }}</span>
    <span class="pd-sr">,{{ verdict }}</span>
  </span>
</template>

<style scoped lang="scss">
.portal-delta {
  position: relative;
  display: inline-flex;
  gap: 3px;
  align-items: center;
  padding: 0 8px;
  font-size: var(--text-sm);
  font-weight: 600;
  line-height: 1.6;
  white-space: nowrap;
  border: 1px solid color-mix(in srgb, currentcolor 16%, transparent);
  border-radius: var(--radius-pill);
}

.pd-arrow {
  font-size: 10px;
}

.pd-num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}

.pd-sr {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  white-space: nowrap;
  clip-path: inset(50%);
}

.is-good {
  color: var(--success-ink);
  background: var(--success-bg);
}

.is-bad {
  color: var(--danger-ink);
  background: var(--danger-bg);
}

.is-flat {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}
</style>
