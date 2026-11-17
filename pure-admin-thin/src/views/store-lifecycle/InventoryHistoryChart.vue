<script setup lang="ts">
import { nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import echarts from "@/plugins/echarts";
import type { ECharts, EChartsCoreOption } from "echarts/core";
import type { StoreDetails } from "@/api/store-lifecycle";

const props = defineProps<{ points: NonNullable<StoreDetails["trend"]> }>();
const element = ref<HTMLDivElement>();
let chart: ECharts | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
function draw() {
  if (!element.value) return;
  if (!chart) chart = echarts.init(element.value);
  const css = getComputedStyle(document.documentElement);
  const token = (name: string) => css.getPropertyValue(name).trim();
  const font = parseFloat(token("--text-reading"));
  const lines = [
    { name: "可售（已观察）", key: "available", color: "--bi-units" },
    { name: "在途（已观察）", key: "in_transit", color: "--bi-mode-sea" },
    {
      name: "不可售（已观察）",
      key: "unsellable",
      color: "--bi-opening-target"
    }
  ] as const;
  const option: EChartsCoreOption = {
    animation: false,
    textStyle: {
      fontFamily: token("--font-sans"),
      fontSize: font,
      color: token("--ink-body")
    },
    legend: {
      top: 0,
      type: "scroll",
      textStyle: { color: token("--ink-body"), fontSize: font }
    },
    grid: { top: 60, left: 12, right: 16, bottom: 50, containLabel: true },
    tooltip: {
      trigger: "axis",
      backgroundColor: token("--surface-panel"),
      borderColor: token("--line"),
      textStyle: { color: token("--ink-body"), fontSize: font }
    },
    xAxis: {
      type: "category",
      data: props.points.map(row => row.date),
      axisLabel: { color: token("--ink-muted"), fontSize: font },
      axisLine: { lineStyle: { color: token("--line") } }
    },
    yAxis: {
      type: "value",
      name: "件",
      min: 0,
      axisLabel: { color: token("--ink-muted"), fontSize: font },
      nameTextStyle: { color: token("--ink-muted"), fontSize: font },
      splitLine: { lineStyle: { color: token("--line") } }
    },
    dataZoom: [
      {
        type: "slider",
        bottom: 0,
        height: 24,
        textStyle: { color: token("--ink-muted"), fontSize: font }
      }
    ],
    series: lines.map(line => ({
      name: line.name,
      type: "line",
      connectNulls: false,
      showSymbol: props.points.length < 45,
      data: props.points.map(row => row[line.key]),
      itemStyle: { color: token(line.color) }
    }))
  };
  chart.setOption(option, { notMerge: true });
}
onMounted(() => {
  resize = new ResizeObserver(() => chart?.resize());
  if (element.value) resize.observe(element.value);
  theme = new MutationObserver(draw);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
  draw();
});
watch(
  () => props.points,
  () => void nextTick(draw)
);
onUnmounted(() => {
  resize?.disconnect();
  theme?.disconnect();
  chart?.dispose();
});
</script>
<template>
  <figure class="sl-history-figure">
    <figcaption>每日观察库存 · 件</figcaption>
    <div
      ref="element"
      class="sl-history-chart"
      role="img"
      aria-label="每日观察库存趋势：可售、在途与不可售；缺少记录的日期留空。逐日数值见下方明细。"
    />
  </figure>
</template>
<style scoped>
.sl-history-figure {
  min-width: 0;
  margin: 0;
}
.sl-history-figure figcaption {
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-strong);
}
.sl-history-chart {
  width: 100%;
  height: 320px;
  min-width: 0;
}
</style>
