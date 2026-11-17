<script setup lang="ts">
/**
 * 数字过渡 · 动效件 ③ · STYLE.md §5.10
 * 第一次出现从 0 滚到目标值,之后值变了就从旧值滚到新值 —— 一眼看出变没变。
 * format 按终值定单位,过渡中途不换单位:写 n => `$${(n / 1e4).toFixed(2)}W`,
 * 别写「不到一万显示整数、过一万显示 W」这种,滚到一半格式会跳。
 * 系统开了「减少动态效果」时直接显示终值。
 */
import { computed, onMounted, ref, watch } from "vue";
import { usePreferredReducedMotion, useTransition } from "@vueuse/core";

defineOptions({ name: "AnimatedNumber" });

const props = withDefaults(
  defineProps<{
    value: number;
    format?: (n: number) => string;
    /** 毫秒,默认 600(= --motion-number) */
    duration?: number;
  }>(),
  {
    format: (n: number) => Math.round(n).toLocaleString("zh-CN"),
    duration: 600
  }
);

const reduced = usePreferredReducedMotion();
const target = ref(0);
onMounted(() => {
  target.value = props.value;
});
watch(
  () => props.value,
  v => {
    target.value = v;
  }
);

const shown = useTransition(target, {
  duration: computed(() => props.duration),
  // = --ease-out:快出慢停
  easing: [0.22, 1, 0.36, 1],
  disabled: computed(() => reduced.value === "reduce")
});

const text = computed(() => props.format(shown.value));
</script>

<template>
  <span class="portal-anum">{{ text }}</span>
</template>

<style scoped lang="scss">
.portal-anum {
  font-variant-numeric: tabular-nums;
}
</style>
