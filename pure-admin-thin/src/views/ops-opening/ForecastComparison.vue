<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import echarts from "@/plugins/echarts";

const props = defineProps<{
  title: string;
  actualLabel: string;
  referenceLabel: string;
  actual: number | null;
  reference: number | null;
  maximum: number;
  comparable: boolean;
  estimated?: boolean;
}>();

const format = (value: number | null) =>
  value == null
    ? "暂无数据"
    : value.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
const difference = computed(() =>
  props.comparable && props.actual != null && props.reference != null
    ? props.actual - props.reference
    : null
);
const verdict = computed(() => {
  const delta = difference.value;
  if (delta == null) return "暂不能判断";
  if (delta === 0) return "刚好够用";
  const amount = Math.abs(delta);
  const count =
    amount < 1
      ? "不到 1"
      : (props.estimated && !Number.isInteger(amount) ? "约 " : "") +
        format(Math.round(amount));
  return (delta > 0 ? "富余 " : "还差 ") + count + " 个";
});
const description = computed(
  () =>
    `${props.actualLabel} ${format(props.actual)}，${props.referenceLabel} ${format(props.reference)}，单位 SKU`
);
const chartEl = ref<HTMLDivElement>();
let chart: ReturnType<typeof echarts.init> | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;

function draw() {
  const el = chartEl.value;
  if (!el?.clientWidth || props.actual == null || props.reference == null)
    return;
  chart ??= echarts.init(el, undefined, { renderer: "svg" });
  const style = getComputedStyle(el);
  const token = (name: string) => style.getPropertyValue(name).trim();
  const fontSize = parseFloat(style.fontSize);
  const values = [props.actual, props.reference];
  // A common zero and maximum keep the two comparisons on the same SKU scale.
  const overlap = Math.min(...values);
  const extraColor =
    difference.value == null
      ? token("--ink-muted")
      : token(difference.value < 0 ? "--warning" : "--success");
  chart.setOption({
    animation: false,
    textStyle: { fontFamily: style.fontFamily, fontSize },
    grid: { left: fontSize * 4 + 8, top: 2, right: fontSize * 4.5, bottom: 2 },
    xAxis: { type: "value", min: 0, max: props.maximum, show: false },
    yAxis: {
      type: "category",
      inverse: true,
      data: [props.actualLabel, props.referenceLabel],
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { interval: 0, color: token("--ink-body"), fontSize }
    },
    series: [
      {
        type: "bar",
        stack: "sku",
        barWidth: 14,
        silent: true,
        data: ["--bi-opening-records", "--ink-400"].map(color => ({
          value: overlap,
          itemStyle: { color: token(color) }
        }))
      },
      {
        type: "bar",
        stack: "sku",
        barWidth: 14,
        silent: true,
        itemStyle: { color: extraColor },
        data: values.map(value => ({
          value: value - overlap,
          label: {
            show: true,
            position: "right",
            distance: 6,
            formatter: format(value),
            color: token("--ink-strong"),
            fontSize,
            fontWeight: 600
          }
        }))
      }
    ]
  });
}

watch(
  chartEl,
  element => {
    resize?.disconnect();
    chart?.dispose();
    chart = undefined;
    if (!element) return;
    resize = new ResizeObserver(() => {
      chart?.resize();
      draw();
    });
    resize.observe(element);
    draw();
  },
  { flush: "post" }
);
watch(
  () => [
    props.actual,
    props.reference,
    props.maximum,
    props.comparable,
    props.referenceLabel
  ],
  draw,
  { flush: "post" }
);
onMounted(() => {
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
  <figure class="comparison">
    <figcaption>
      <span>{{ title }}</span>
      <strong
        :class="{
          surplus: difference != null && difference > 0,
          shortfall: difference != null && difference < 0
        }"
      >
        {{ verdict }}
      </strong>
    </figcaption>
    <div
      v-if="actual != null && reference != null"
      ref="chartEl"
      class="bars"
      role="img"
      :aria-label="description"
    />
    <p v-else>{{ description }}</p>
  </figure>
</template>

<style scoped>
.comparison {
  margin: 0;
  min-width: 0;
}
figcaption {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--ink-muted);
}
figcaption strong {
  color: var(--ink-strong);
  font-size: var(--text-2xl);
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}
.surplus {
  color: var(--success-ink);
}
.shortfall {
  color: var(--warning-ink);
}
.bars {
  height: 78px;
  margin-top: 10px;
  font-size: var(--text-reading);
}
.comparison p {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
</style>
