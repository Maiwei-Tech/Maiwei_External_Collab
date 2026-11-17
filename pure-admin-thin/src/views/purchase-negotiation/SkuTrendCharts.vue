<script setup lang="ts">
import { businessNumber } from "../../utils/business-number.mjs";
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from "vue";
import echarts from "@/plugins/echarts";
import type { AdviceItem } from "@/api/purchase-negotiation";
import { priceScale, priceStageEndpoints } from "./price-evidence";

const props = defineProps<{
  item: AdviceItem;
  compact?: boolean;
  sideBySide?: boolean;
}>();
const root = ref<HTMLElement>();
const volumeEl = ref<HTMLElement>();
const priceEl = ref<HTMLElement>();
const months = computed(() => props.item.chart_data?.quantity?.months || []);
const prices = computed(() => props.item.chart_data?.prices || []);
const allBatches = ref(true);
const stagePrices = computed(() => priceStageEndpoints(prices.value));
const shownPrices = computed(() =>
  allBatches.value ? prices.value : stagePrices.value
);
const densePrices = computed(() => props.compact || !allBatches.value);
const n = (v: number | null | undefined) =>
  v == null ? "—" : businessNumber(v);
const volumeWidth = computed(() =>
  Math.max(
    props.compact ? 260 : 300,
    months.value.length * (props.compact ? 56 : 80) + (props.compact ? 66 : 90)
  )
);
const priceWidth = computed(() =>
  Math.max(
    props.compact ? 260 : 300,
    shownPrices.value.length *
      Math.max(
        densePrices.value ? 46 : 54,
        ...shownPrices.value.map(
          p =>
            n(p.price).length * (densePrices.value ? 8 : 9) +
            (densePrices.value ? 10 : 16)
        )
      ) +
      (densePrices.value ? 72 : 90)
  )
);
let charts: ReturnType<typeof echarts.init>[] = [];
let intersection: IntersectionObserver | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
let visible = false;
let alive = true;
function dispose() {
  charts.forEach(c => c.dispose());
  charts = [];
}
function render() {
  if (
    !alive ||
    !visible ||
    !volumeEl.value ||
    !priceEl.value ||
    !volumeEl.value.clientWidth
  )
    return;
  if (!charts.length)
    charts = [echarts.init(volumeEl.value), echarts.init(priceEl.value)];
  const css = getComputedStyle(document.documentElement);
  const ink = css.getPropertyValue("--ink-muted").trim();
  const strong = css.getPropertyValue("--ink-strong").trim();
  const color = css.getPropertyValue("--brand-600").trim();
  const line = css.getPropertyValue("--line").trim();
  const fontSize = parseFloat(css.getPropertyValue("--text-reading")) || 14;
  const common = {
    animation: false,
    color: [color],
    textStyle: { color: ink, fontSize },
    grid: props.compact
      ? { left: 48, right: 16, top: 20, bottom: 26 }
      : { left: 65, right: 30, top: 30, bottom: 48 },
    yAxis: {
      type: "value",
      min: 0,
      splitNumber: props.compact ? 2 : 3,
      axisLabel: { color: ink, fontSize, formatter: (v: number) => n(v) },
      splitLine: { lineStyle: { color: line } }
    }
  };
  const axis = {
    type: "category",
    boundaryGap: true,
    axisTick: { show: false },
    axisLine: { lineStyle: { color: line } },
    axisLabel: { color: ink, fontSize, interval: 0 }
  };
  const series = {
    type: "line",
    symbolSize: 7,
    label: {
      show: true,
      position: "top",
      fontSize,
      color: strong,
      formatter: (p: any) => n(p.value)
    }
  };
  const empty = (text: string) => [
    {
      type: "text",
      left: "center",
      top: "middle",
      style: { text, fill: ink, fontSize }
    }
  ];
  charts[0].setOption(
    {
      ...common,
      xAxis: {
        ...axis,
        data: months.value.map(m => m.month + (m.complete ? "" : "*"))
      },
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        confine: true,
        formatter: (points: any) => {
          const m = months.value[points?.[0]?.dataIndex];
          return m
            ? `${props.item.sku} · ${m.month}${m.complete ? "" : "（非完整月）"}\n采购数量 ${n(m.quantity)} 采购单位 · ${m.order_count} 单\n采购金额 ${n(m.amount)} ${props.item.currency}\n当前供方 · 已保存批次`
            : "";
        }
      },
      series: [
        {
          ...series,
          data: months.value.map(m => ({
            value: m.quantity,
            symbol: m.complete ? "circle" : "emptyCircle"
          }))
        }
      ],
      graphic: months.value.length ? [] : empty("该批次暂无可用月度数量")
    },
    true
  );
  charts[1].setOption(
    {
      ...common,
      yAxis: { ...common.yAxis, ...priceScale(prices.value.map(p => p.price)) },
      xAxis: {
        ...axis,
        data: shownPrices.value.map(p => p.order_time.slice(5, 10))
      },
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        confine: true,
        formatter: (points: any) => {
          const p = shownPrices.value[points?.[0]?.dataIndex];
          return p
            ? `${props.item.sku} · ${p.order_sn}\n${p.order_time} · 单价 ${n(p.price)} ${props.item.currency}\n采购数量 ${n(p.quantity)} 采购单位\n采购金额 ${n(p.amount)} ${props.item.currency}`
            : "";
        }
      },
      series: [{ ...series, data: shownPrices.value.map(p => p.price) }],
      graphic: prices.value.length ? [] : empty("暂无同条件正价采购明细")
    },
    true
  );
  charts.forEach(c => c.resize());
}
watch(
  () => [props.item.chart_data, props.compact, allBatches.value],
  async () => {
    await nextTick();
    render();
  },
  { deep: true }
);
onMounted(() => {
  if (!root.value) return;
  intersection = new IntersectionObserver(
    entries => {
      visible = entries.some(e => e.isIntersecting);
      if (visible) render();
      else dispose();
    },
    { rootMargin: "100px 0px" }
  );
  intersection.observe(root.value);
  resize = new ResizeObserver(render);
  if (volumeEl.value) resize.observe(volumeEl.value);
  if (priceEl.value) resize.observe(priceEl.value);
  theme = new MutationObserver(render);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
});
onBeforeUnmount(() => {
  alive = false;
  intersection?.disconnect();
  resize?.disconnect();
  theme?.disconnect();
  dispose();
});
</script>

<template>
  <div
    ref="root"
    class="sku-trends"
    :class="{ 'is-compact': compact, 'is-side-by-side': compact && sideBySide }"
  >
    <section class="sku-trend" :aria-label="`${item.sku}月采购量变化`">
      <div class="plot-heading">
        <h4>月采购量变化</h4>
        <span>当前供方 · 采购单位</span>
      </div>
      <div class="plot-scroll">
        <div
          ref="volumeEl"
          class="sku-plot"
          role="img"
          :aria-label="`${item.sku}月采购数量折线图，数值常显`"
          :style="{ minWidth: `${volumeWidth}px` }"
        />
      </div>
      <p v-if="months.length" class="plot-note">
        采购单数：{{
          months
            .map(m => `${m.month.slice(5)}月${m.order_count}单`)
            .join(" · ")
        }}<template v-if="months.some(m => !m.complete)"
          >；* 为非完整月</template
        >
      </p>
      <p v-else class="plot-note">该保存批次缺少可用日期范围，不补造零采购。</p>
    </section>
    <section class="sku-trend" :aria-label="`${item.sku}采购单价变化`">
      <div class="plot-heading">
        <h4>采购单价变化</h4>
        <span>{{ item.currency }} / 采购单位</span>
      </div>
      <div class="plot-scroll">
        <div
          ref="priceEl"
          class="sku-plot"
          role="img"
          :aria-label="`${item.sku}同条件批次单价折线图，数值常显`"
          :style="{ minWidth: `${priceWidth}px` }"
        />
      </div>
      <div class="plot-note price-mode">
        <span
          >同条件 · {{ prices.length }}条明细<template
            v-if="stagePrices.length < prices.length"
          >
            · {{ allBatches ? "全部批次" : "同价段起止单" }}</template
          ></span
        >
        <el-button
          v-if="stagePrices.length < prices.length"
          class="studio-ghost negotiation-action"
          :aria-label="`${item.sku}${allBatches ? '查看价格阶段' : '查看逐单价格'}`"
          @click="allBatches = !allBatches"
          >{{ allBatches ? "阶段" : "逐单" }}</el-button
        >
      </div>
    </section>
  </div>
</template>

<style scoped>
.sku-trends {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
  gap: 16px;
  min-width: 0;
  margin-top: 16px;
  border-top: 1px solid var(--line);
  padding-top: 12px;
}
.sku-trend {
  min-width: 0;
  max-width: 100%;
}
.sku-trends.is-compact {
  grid-template-columns: minmax(0, 1fr);
  gap: 6px;
  margin: 0;
  padding: 0;
  border: 0;
}
.is-compact .sku-plot {
  height: 88px;
}
.sku-trends.is-compact.is-side-by-side {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.is-compact .plot-heading {
  gap: 0 6px;
  line-height: 1.4;
}
.is-compact .plot-note {
  margin-top: 0;
  line-height: 1.4;
}
.plot-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  line-height: 1.6;
  font-size: var(--text-reading);
}
.plot-heading h4 {
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-reading);
  font-weight: 600;
}
.plot-heading span,
.plot-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.price-mode {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
}
.plot-scroll {
  width: 100%;
  max-width: 100%;
  overflow: auto;
}
.sku-plot {
  width: 100%;
  height: 160px;
}
.plot-note {
  margin: 4px 0 0;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
</style>
