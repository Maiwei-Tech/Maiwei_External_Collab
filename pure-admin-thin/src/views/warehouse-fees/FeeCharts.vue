<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import echarts from "@/plugins/echarts";
import type { FeeDashboard } from "@/api/warehouse-fees";
import SectionCard from "@/components/portal/SectionCard.vue";
const props = defineProps<{ data: FeeDashboard }>();
const trend = ref<HTMLElement>();
const types = ref<HTMLElement>();
const groups = ref<HTMLElement>();
let charts: (ReturnType<typeof echarts.init> | undefined)[] = [];
let resize: ResizeObserver;
let theme: MutationObserver;
let active = true;
function render() {
  if (!active || !charts.length) return;
  const css = getComputedStyle(document.documentElement);
  const ink = css.getPropertyValue("--ink-muted").trim();
  const color = css.getPropertyValue("--brand-600").trim();
  const fontSize = parseFloat(css.getPropertyValue("--text-reading")) || 14;
  const formatMoney = (value: unknown) =>
    Number(value).toLocaleString("zh-CN", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2
    });
  const label = (position: "top" | "right") => ({
    show: true,
    position,
    color: ink,
    fontSize,
    formatter: (p: { value: unknown }) => formatMoney(p.value)
  });
  const axis = { axisLabel: { color: ink, fontSize } };
  const common = {
    textStyle: { color: ink, fontSize },
    tooltip: {
      trigger: "axis" as const,
      renderMode: "richText" as const,
      valueFormatter: formatMoney
    },
    grid: { left: 75, right: 25, top: 20, bottom: 65 },
    color: [color]
  };
  charts[0]?.setOption(
    {
      ...common,
      graphic: props.data.trend.length
        ? []
        : [
            {
              type: "text",
              left: "center",
              top: "middle",
              style: { text: "暂无已确认月度费用", fill: ink, fontSize }
            }
          ],
      xAxis: {
        type: "category",
        data: props.data.trend.map(x => x.month),
        ...axis
      },
      yAxis: { type: "value", ...axis },
      series: [
        {
          type: "line",
          label: label("top"),
          data: props.data.trend.map(x => Number(x.amount))
        }
      ]
    },
    true
  );
  charts[1]?.setOption(
    {
      ...common,
      grid: { ...common.grid, top: 75 },
      xAxis: {
        type: "category",
        data: props.data.byType.map(x => x.name),
        axisLabel: { ...axis.axisLabel, rotate: 25 }
      },
      yAxis: { type: "value", ...axis },
      series: [
        {
          type: "bar",
          label: {
            ...label("top"),
            rotate: 45,
            align: "left",
            verticalAlign: "middle"
          },
          data: props.data.byType.map(x => Number(x.amount))
        }
      ]
    },
    true
  );
  const top = props.data.groups.slice(0, 12).reverse();
  charts[2]?.setOption(
    {
      ...common,
      grid: { left: 140, right: 130, top: 15, bottom: 45 },
      xAxis: {
        type: "value",
        splitNumber: 3,
        axisLabel: {
          ...axis.axisLabel,
          formatter: (value: number) =>
            Math.abs(value) >= 10000 ? `${value / 10000}万` : String(value)
        }
      },
      yAxis: { type: "category", data: top.map(x => x.name), ...axis },
      series: [
        {
          type: "bar",
          label: label("right"),
          data: top.map(x => Number(x.amount))
        }
      ]
    },
    true
  );
}
onMounted(async () => {
  await nextTick();
  if (!active) return;
  const elements = [trend.value!, types.value!, groups.value!];
  const syncCharts = () => {
    if (!active) return;
    elements.forEach((el, index) => {
      if (!el.clientWidth || !el.clientHeight) return;
      if (!charts[index]) charts[index] = echarts.init(el);
      else charts[index]?.resize();
    });
    render();
  };
  resize = new ResizeObserver(syncCharts);
  elements.forEach(el => resize.observe(el));
  syncCharts();
  theme = new MutationObserver(render);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
  render();
});
watch(() => props.data, render, { deep: true });
onBeforeUnmount(() => {
  active = false;
  resize?.disconnect();
  theme?.disconnect();
  charts.forEach(c => c?.dispose());
  charts = [];
});
</script>
<template>
  <div class="fee-charts">
    <SectionCard title="月度费用趋势" subtitle="元 · 仅已确认有效版本"
      ><div
        ref="trend"
        class="fee-chart"
        role="img"
        aria-label="月度费用趋势图"
    /></SectionCard>
    <SectionCard title="费用构成" subtitle="元 · 各费用项目互不重复"
      ><div
        ref="types"
        class="fee-chart"
        role="img"
        aria-label="费用构成柱状图"
    /></SectionCard>
    <SectionCard
      title="组别费用"
      subtitle="元 · 金额最高的12组，来自原表组别汇总"
      ><div
        ref="groups"
        class="fee-chart"
        role="img"
        aria-label="组别费用对比图"
    /></SectionCard>
  </div>
</template>
<style scoped>
.fee-charts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 400px), 1fr));
  gap: 16px;
}
.fee-chart {
  height: 340px;
  width: 100%;
}
</style>
