<script setup lang="ts">
/**
 * KPI 指标卡容器 · 自适应栅格,窄屏两列。直接在内部放 <MetricCard> 即可。
 * 指标张数会随状态增减时传 nowrap:强制单行、窄屏横向滚动 —— 默认的 auto-fit
 * 会让多出来的最后一张掉到第二行独占一排,看着像出了什么事。
 * 放在卡片里的一排数字传 plain:里面的 MetricCard 自动变平(不再各套一个小框),
 * 用细竖线分开 —— STYLE.md §1「卡片里面是平的」。
 */
import { computed, provide } from "vue";
import { metricGridPlainKey } from "./metricGrid";

defineOptions({ name: "MetricGrid" });

const props = withDefaults(
  defineProps<{ nowrap?: boolean; plain?: boolean }>(),
  {
    nowrap: false,
    plain: false
  }
);

provide(
  metricGridPlainKey,
  computed(() => props.plain)
);
</script>

<template>
  <div
    :class="['portal-metric-grid', { 'is-nowrap': nowrap, 'is-plain': plain }]"
  >
    <slot />
  </div>
</template>

<style scoped lang="scss">
.portal-metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}

.portal-metric-grid.is-nowrap {
  grid-template-columns: none;
  grid-auto-columns: minmax(136px, 1fr);
  grid-auto-flow: column;
  overflow-x: auto;
}

/* 平铺:列之间的竖线由每张卡左侧 1px 画出,第一列那根被这里的 overflow 裁掉 */
.portal-metric-grid.is-plain {
  grid-template-columns: repeat(auto-fit, minmax(88px, 1fr));
  gap: 12px 0;
  overflow: hidden;
}

@media (width <= 640px) {
  .portal-metric-grid:not(.is-nowrap, .is-plain) {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>
