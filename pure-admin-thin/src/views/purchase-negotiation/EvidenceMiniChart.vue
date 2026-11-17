<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import { computed, onMounted, onBeforeUnmount, ref, watch } from "vue";
import echarts from "@/plugins/echarts";
import { priceScale } from "./price-evidence";
import {
  chartTooltip,
  chartTooltipPosition,
  type TooltipPoint
} from "./chart-tooltip";
const props = defineProps<{
  title: string;
  unit: string;
  price?: boolean;
  currency?: string;
  expanded?: boolean;
  emptyReason?: string;
  points: TooltipPoint[];
}>();
const root = ref<HTMLElement>();
const hasValues = computed(() =>
  props.points.some(p => p.value !== null && Number.isFinite(p.value))
);
const emptyMessage = computed(
  () =>
    props.emptyReason ||
    (props.price
      ? "未取得有效采购价\n请查看原始采购行核对"
      : "本范围无采购记录\n可调整查询日期")
);
let chart: ReturnType<typeof echarts.init> | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
let observer: IntersectionObserver | undefined;
let visible = false;
const number = (n: number | null | undefined) =>
  n == null ? "—" : businessNumber(n);
function tooltip(index: number) {
  const p = props.points[index];
  if (!p) return "";
  const content = chartTooltip(
    p,
    !!props.price,
    props.unit,
    props.currency || ""
  );
  const el = document.createElement("div");
  const title = document.createElement("div");
  title.className = "purchase-chart-tip-title";
  title.textContent = props.title;
  el.append(title);
  for (const metric of content.metrics) {
    const row = document.createElement("div"),
      label = document.createElement("span"),
      v = document.createElement("strong");
    row.className = "purchase-chart-tip-metric";
    label.textContent = metric.label;
    v.textContent = metric.value;
    row.append(label, v);
    el.append(row);
  }
  const details = document.createElement("div");
  details.className = "purchase-chart-tip-details";
  for (const detail of content.details) {
    const row = document.createElement("div");
    row.textContent = detail;
    details.append(row);
  }
  el.append(details);
  return el;
}
function render() {
  if (!visible || !root.value?.clientWidth) return;
  // Thin labels when space is limited; keep every observation in the series.
  const labelSlots = Math.max(2, Math.floor(root.value.clientWidth / 64));
  const labelStep = Math.max(
    1,
    Math.ceil((props.points.length - 1) / (labelSlots - 1))
  );
  chart ||= echarts.init(root.value);
  const css = getComputedStyle(document.documentElement);
  const color = (key: string) => css.getPropertyValue(key).trim();
  const fontSize = parseFloat(css.getPropertyValue("--text-reading")) || 14;
  chart.setOption(
    {
      animation: false,
      grid: {
        left: 46,
        right: 18,
        top: 22,
        bottom: props.expanded ? 48 : 24
      },
      textStyle: { fontSize, color: color("--ink-muted") },
      xAxis: {
        show: hasValues.value,
        type: "category",
        data: props.points.map(p => p.label),
        axisTick: { show: false },
        axisLabel: {
          fontSize,
          interval: "auto",
          hideOverlap: true,
          formatter: (value: string) =>
            props.expanded ? value : value.split("\n")[0]
        },
        axisLine: { lineStyle: { color: color("--line") } }
      },
      yAxis: {
        show: hasValues.value,
        type: "value",
        splitNumber: 2,
        ...(props.price
          ? priceScale(
              props.points.flatMap(p => (p.value === null ? [] : [p.value]))
            )
          : { min: 0 }),
        axisLabel: {
          show: true,
          fontSize,
          formatter: (value: number) => number(value)
        },
        splitLine: { lineStyle: { color: color("--line") } }
      },
      tooltip: {
        axisPointer: { type: "line" },
        trigger: "axis",
        triggerOn: "mousemove|click",
        renderMode: "html",
        appendTo: "body",
        className: "purchase-chart-tooltip",
        confine: false,
        transitionDuration: 0,
        backgroundColor: color("--surface-panel"),
        borderColor: color("--line-strong"),
        textStyle: { fontSize, color: color("--ink-body") },
        extraCssText:
          "max-width:min(360px,calc(100vw - 24px));max-height:calc(100dvh - 24px);white-space:normal;overflow:auto;box-sizing:border-box;box-shadow:var(--shadow-3);",
        position: (
          point: number[],
          _params: unknown,
          _dom: unknown,
          _rect: unknown,
          size: { contentSize: number[] }
        ) =>
          chartTooltipPosition(
            point,
            root.value!.getBoundingClientRect(),
            size.contentSize,
            [document.documentElement.clientWidth, window.innerHeight]
          ),
        formatter: (values: any) => tooltip(values?.[0]?.dataIndex)
      },
      series: [
        {
          type: "line",
          symbolSize: props.points.length > 25 ? 3 : 6,
          showAllSymbol: true,
          connectNulls: false,
          data: props.points.map(p => p.value),
          itemStyle: { color: color("--brand-600") },
          label: {
            show: !props.price || props.expanded || props.points.length <= 6,
            position: "top",
            color: color("--ink-strong"),
            fontSize,
            formatter: (p: any) =>
              p.value === null ||
              (p.dataIndex % labelStep !== 0 &&
                p.dataIndex !== props.points.length - 1)
                ? ""
                : number(p.value)
          },
          labelLayout: { hideOverlap: true }
        }
      ],
      graphic: []
    },
    true
  );
  chart.resize();
}
watch(() => [props.points, props.expanded, props.title], render, {
  deep: true
});
onMounted(() => {
  resize = new ResizeObserver(render);
  resize.observe(root.value!);
  theme = new MutationObserver(render);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
  observer = new IntersectionObserver(entries => {
    visible = entries.some(e => e.isIntersecting);
    render();
  });
  observer.observe(root.value!);
});
onBeforeUnmount(() => {
  resize?.disconnect();
  theme?.disconnect();
  observer?.disconnect();
  chart?.dispose();
});
</script>
<template>
  <section class="mini-evidence">
    <div class="mini-title">
      <strong>{{ title }}</strong
      ><span>{{ unit }}</span>
    </div>
    <div class="mini-scroll" :aria-label="`${title}完整期间趋势`">
      <div
        ref="root"
        class="mini-plot"
        :class="{ 'expanded-plot': expanded }"
        role="img"
        :aria-label="`${title}：${points.map(p => `${p.order || p.label} ${number(p.value)}`).join('，')}`"
      />
      <p v-if="!hasValues" class="empty-chart" role="status">
        {{ emptyMessage }}
      </p>
    </div>
  </section>
</template>
<style scoped>
.mini-evidence {
  min-width: 0;
}
.mini-title {
  display: flex;
  gap: 8px;
  align-items: baseline;
  font-size: var(--text-reading);
}
.mini-title strong {
  color: var(--ink-strong);
  font-weight: 600;
}
.mini-title span {
  color: var(--ink-muted);
}
.mini-plot {
  height: 124px;
  width: 100%;
}
.expanded-plot {
  height: 230px;
}
</style>
<style>
.purchase-chart-tip-title {
  color: var(--ink-muted);
  margin-bottom: 6px;
}
.purchase-chart-tip-metric {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 16px;
  line-height: 1.7;
}
.purchase-chart-tip-metric strong {
  color: var(--ink-strong);
  font-size: var(--text-md);
  font-variant-numeric: tabular-nums;
}
.purchase-chart-tip-details {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--line);
  color: var(--ink-muted);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
</style>

<style scoped>
.mini-scroll {
  position: relative;
  max-width: 100%;
  overflow: hidden;
}
.empty-chart {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 0;
  padding: 4px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.5;
  text-align: center;
  white-space: pre-line;
  pointer-events: none;
}
</style>
