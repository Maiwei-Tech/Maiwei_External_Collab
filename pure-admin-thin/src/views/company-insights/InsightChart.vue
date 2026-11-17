<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import echarts from "@/plugins/echarts";
import type { ECharts, EChartsCoreOption } from "echarts/core";

export type ChartFactory = (
  token: (name: string) => string
) => EChartsCoreOption;
const props = defineProps<{ factory: ChartFactory; label: string }>();
const emit = defineEmits<{ choose: [index: number] }>();
const container = ref<HTMLDivElement>();
let chart: ECharts | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
function draw() {
  if (!container.value) return;
  chart ??= echarts.init(container.value);
  const css = getComputedStyle(document.documentElement);
  const token = (name: string) => css.getPropertyValue(name).trim();
  chart.setOption(
    {
      animation: false,
      textStyle: {
        fontFamily: token("--font-sans"),
        fontSize: parseFloat(token("--text-reading")),
        color: token("--ink-body")
      },
      ...props.factory(token)
    },
    true
  );
}
watch(() => props.factory, draw);
onMounted(() => {
  draw();
  chart?.on("click", item => emit("choose", item.dataIndex));
  resize = new ResizeObserver(() => chart?.resize());
  if (container.value) resize.observe(container.value);
  theme = new MutationObserver(draw);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
});
onBeforeUnmount(() => {
  resize?.disconnect();
  theme?.disconnect();
  chart?.dispose();
});
</script>

<template>
  <div ref="container" class="insight-chart" role="img" :aria-label="label" />
</template>

<style scoped>
.insight-chart {
  width: 100%;
  min-width: 0;
  height: clamp(240px, 35vh, 310px);
}
@media (max-width: 640px) {
  .insight-chart {
    height: 270px;
  }
}
</style>
