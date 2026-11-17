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
import type { CandidateRank } from "@/api/purchase-collaboration";
import {
  RANKING_PAGE_SIZE,
  rankingWindow,
  rankingWheel
} from "./ranking-window";
import {
  rankCurrencies,
  rankKey,
  rankRows,
  rankValue,
  type RankMetric
} from "./ranking-metrics";

const props = defineProps<{
  rows: CandidateRank[];
  metric: RankMetric;
  selected?: string;
  caption: string;
}>();
const emit = defineEmits<{ select: [row: CandidateRank] }>();
const currency = ref("");
const currencies = computed(() => rankCurrencies(props.rows));
const rows = computed(() => rankRows(props.rows, props.metric, currency.value));
const title = computed(
  () =>
    ({
      quantity: "累计采购量排名",
      amount: "采购金额排名",
      delta: "最近一单采购增量排名"
    })[props.metric]
);
const unit = computed(() =>
  props.metric === "amount" ? currency.value : "采购单位"
);
const selectedKey = computed({
  get: () => props.selected || "",
  set: key => select(key)
});
const root = ref<HTMLElement>();
const windowStart = ref(0);
const windowRange = computed(() =>
  rankingWindow(rows.value.length, windowStart.value)
);
let wheelRemainder = 0;
let chart: ReturnType<typeof echarts.init> | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
const n = (value: number | null) =>
  value == null ? "暂无可比数据" : businessNumber(value);
function select(key: string) {
  const row = rows.value.find(row => rankKey(row) === key);
  if (row) emit("select", row);
}
function ensureSelection() {
  if (rows.value.length)
    emit(
      "select",
      rows.value.find(row => rankKey(row) === props.selected) || rows.value[0]
    );
}
watch(
  currencies,
  values => {
    if (!values.includes(currency.value))
      currency.value = values.includes("CNY") ? "CNY" : values[0] || "";
  },
  { immediate: true }
);
watch(
  rows,
  () => {
    windowStart.value = 0;
    wheelRemainder = 0;
    ensureSelection();
    void nextTick(render);
  },
  { immediate: true }
);
watch(
  () => props.selected,
  () => {
    const selected = rows.value.findIndex(
      row => rankKey(row) === props.selected
    );
    if (
      selected >= 0 &&
      (selected < windowRange.value.start || selected >= windowRange.value.end)
    )
      windowStart.value = rankingWindow(rows.value.length, selected).start;
    void nextTick(render);
  }
);
watch(
  () => props.metric,
  () => {
    windowStart.value = 0;
    wheelRemainder = 0;
    void nextTick(render);
  }
);
function render() {
  if (!root.value?.clientWidth) return;
  if (chart && chart.getDom() !== root.value) {
    chart.dispose();
    chart = undefined;
  }
  chart ||= echarts.init(root.value);
  const style = getComputedStyle(document.documentElement);
  const color = (key: string) => style.getPropertyValue(key).trim();
  const font = parseFloat(style.getPropertyValue("--text-reading")) || 14;
  const { start, end: exclusiveEnd } = windowRange.value;
  const end = exclusiveEnd - 1;
  chart.setOption(
    {
      animation: false,
      textStyle: { color: color("--ink-strong"), fontSize: font },
      grid: {
        left: root.value.clientWidth < 480 ? 118 : 170,
        right: root.value.clientWidth < 480 ? 72 : 92,
        top: 12,
        bottom: 42
      },
      tooltip: {
        trigger: "item",
        renderMode: "richText",
        confine: true,
        formatter: (item: { dataIndex: number }) => {
          const row = rows.value[item.dataIndex];
          return row
            ? `${row.sku} · ${row.product_name || "未登记品名"}\n${title.value}：${n(rankValue(row, props.metric))} ${unit.value}\n点击查看商品与议价操作`
            : "";
        }
      },
      xAxis: {
        type: "value",
        min: props.metric === "delta" ? undefined : 0,
        axisLabel: {
          color: color("--ink-muted"),
          fontSize: font,
          formatter: (v: number) => n(v)
        },
        splitLine: { lineStyle: { color: color("--line") } }
      },
      yAxis: {
        type: "category",
        inverse: true,
        triggerEvent: true,
        data: rows.value.map((row, i) => `${i + 1}. ${row.sku}`),
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: color("--ink-strong"),
          fontSize: font,
          width: root.value.clientWidth < 480 ? 104 : 150,
          overflow: "truncate"
        }
      },
      dataZoom:
        rows.value.length > 12
          ? [
              {
                type: "slider",
                yAxisIndex: 0,
                right: 4,
                width: 14,
                startValue: start,
                endValue: end,
                zoomLock: true,
                showDetail: false,
                brushSelect: false
              },
              {
                type: "inside",
                yAxisIndex: 0,
                startValue: start,
                endValue: end,
                zoomLock: true,
                zoomOnMouseWheel: false,
                moveOnMouseWheel: false,
                moveOnMouseMove: true
              }
            ]
          : [],
      series: [
        {
          type: "bar",
          barMaxWidth: 22,
          cursor: "pointer",
          label: {
            show: true,
            position: "right",
            color: color("--ink-strong"),
            fontSize: font,
            formatter: (item: { dataIndex: number }) =>
              n(rankValue(rows.value[item.dataIndex], props.metric))
          },
          data: rows.value.map(row => ({
            value: rankValue(row, props.metric),
            itemStyle: {
              color: color(
                rankKey(row) === props.selected ? "--brand-ink" : "--ink-400"
              )
            }
          }))
        }
      ]
    },
    { replaceMerge: ["series", "dataZoom"], lazyUpdate: false }
  );
  chart.off("click");
  chart.off("datazoom");
  chart.on("datazoom", () => {
    const zoom = (
      chart?.getOption().dataZoom as { startValue?: number }[]
    )?.[0];
    if (typeof zoom?.startValue === "number")
      windowStart.value = rankingWindow(
        rows.value.length,
        zoom.startValue
      ).start;
  });
  chart.on("click", (event: any) => {
    const index =
      event.componentType === "yAxis"
        ? Number(String(event.value).split(".")[0]) - 1
        : event.dataIndex;
    if (rows.value[index]) emit("select", rows.value[index]);
  });
}
function moveWindow(start: number) {
  windowStart.value = rankingWindow(rows.value.length, start).start;
  chart?.dispatchAction({
    type: "dataZoom",
    startValue: windowRange.value.start,
    endValue: windowRange.value.end - 1
  });
}
function wheel(event: WheelEvent) {
  // Capture before ECharts' roam controller consumes the native wheel event.
  // Stopping propagation leaves normal page scrolling available at both ends.
  event.stopPropagation();
  if (
    event.ctrlKey ||
    Math.abs(event.deltaX) > Math.abs(event.deltaY) ||
    !event.deltaY
  )
    return;
  const range = windowRange.value;
  if (
    (event.deltaY < 0 && range.start === 0) ||
    (event.deltaY > 0 && range.end === rows.value.length)
  ) {
    wheelRemainder = 0;
    return;
  }
  event.preventDefault();
  const motion = rankingWheel(event.deltaY, event.deltaMode, wheelRemainder);
  wheelRemainder = motion.remainder;
  if (motion.rows) moveWindow(range.start + motion.rows);
}
function keyboard(event: KeyboardEvent) {
  if (!["ArrowDown", "ArrowUp"].includes(event.key) || !rows.value.length)
    return;
  event.preventDefault();
  const index = rows.value.findIndex(row => rankKey(row) === props.selected);
  emit(
    "select",
    rows.value[
      Math.max(
        0,
        Math.min(
          rows.value.length - 1,
          index + (event.key === "ArrowDown" ? 1 : -1)
        )
      )
    ]
  );
}
watch(root, element => {
  resize?.disconnect();
  if (element) resize?.observe(element);
});
onMounted(() => {
  resize = new ResizeObserver(() => {
    chart?.resize();
    render();
  });
  if (root.value) resize.observe(root.value);
  theme = new MutationObserver(render);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
  render();
});
onBeforeUnmount(() => {
  resize?.disconnect();
  theme?.disconnect();
  chart?.dispose();
});
</script>

<template>
  <section class="ranking-explorer" aria-label="整体商品排名">
    <div class="ranking-chart-panel">
      <div class="ranking-heading">
        <strong>{{ title }}</strong
        ><span>{{ unit }}</span>
      </div>
      <p class="ranking-caption">
        {{ caption }} · 点击条形或SKU查看商品，滚轮上下浏览排名。
      </p>
      <div class="ranking-controls">
        <el-select
          v-if="metric === 'amount'"
          v-model="currency"
          aria-label="排名币种"
          ><el-option
            v-for="code in currencies"
            :key="code"
            :label="code"
            :value="code"
        /></el-select>
        <el-select
          v-model="selectedKey"
          filterable
          fit-input-width
          placeholder="搜索排名中的SKU或品名"
          aria-label="选择排名商品"
        >
          <el-option
            v-for="(row, i) in rows"
            :key="rankKey(row)"
            :value="rankKey(row)"
            :label="`${i + 1}. ${row.sku} · ${row.product_name || '未登记品名'} · ${n(rankValue(row, metric))}`"
          />
        </el-select>
      </div>
      <div v-if="rows.length" class="ranking-navigation" aria-label="排名浏览">
        <div class="ranking-range" role="status" aria-live="polite">
          <strong
            >第 {{ windowRange.start + 1 }}–{{ windowRange.end }} 名 / 共
            {{ rows.length }} 项</strong
          >
          <span v-if="windowRange.end < rows.length"
            >下方还有 {{ rows.length - windowRange.end }} 项 ↓</span
          >
          <span v-else>已到最后一组</span>
        </div>
        <div class="ranking-page-actions">
          <el-button
            class="studio-ghost"
            :disabled="windowRange.start === 0"
            @click="moveWindow(windowRange.start - RANKING_PAGE_SIZE)"
            >↑ 上一组</el-button
          >
          <el-button
            class="studio-primary"
            :disabled="windowRange.end === rows.length"
            @click="moveWindow(windowRange.start + RANKING_PAGE_SIZE)"
            >下一组 ↓</el-button
          >
        </div>
      </div>
      <div
        v-if="rows.length"
        ref="root"
        class="ranking-chart"
        tabindex="0"
        role="group"
        :aria-label="`${title}，${rows.length}项商品，可用上下方向键选择或使用商品搜索框`"
        @wheel.capture="wheel"
        @keydown="keyboard"
      />
      <el-empty
        v-else
        description="当前筛选或所选币种下没有排名商品，可在本页调整日期、候选范围或币种；不会自动创建议价"
      />
      <p class="ranking-caption">
        {{
          metric === "delta"
            ? "增量为最近两张有效采购单之差，负值表示减少；没有可比数据时留空。"
            : metric === "amount"
              ? "金额仅在所选币种内比较，缺失金额不补零。"
              : "数量为采购单位，不表示不同商品具有相同规格。"
        }}
      </p>
    </div>
    <aside class="ranking-product-panel" aria-label="排名选中商品详情">
      <slot />
    </aside>
  </section>
</template>

<style scoped>
.ranking-explorer {
  display: grid;
  grid-template-columns: minmax(0, 1.8fr) minmax(340px, 1fr);
  border-block: 1px solid var(--line);
}
.ranking-chart-panel {
  min-width: 0;
  padding: 16px;
}
.ranking-product-panel {
  min-width: 0;
  padding: 16px;
  border-left: 1px solid var(--line);
  background: var(--surface-sunken);
}
.ranking-heading {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: var(--text-reading);
}
.ranking-caption {
  margin: 8px 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.5;
}
.ranking-controls {
  display: flex;
  gap: 8px;
  margin: 12px 0;
}
.ranking-controls .el-select {
  min-width: 0;
  flex: 1;
}
.ranking-controls .el-select:first-child:not(:last-child) {
  max-width: 110px;
}
.ranking-chart {
  height: 440px;
  width: 100%;
}
.ranking-navigation {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px;
  background: var(--surface-sunken);
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-control);
}
.ranking-range {
  display: grid;
  gap: 4px;
  font-size: var(--text-reading);
}
.ranking-range strong {
  color: var(--ink-strong);
}
.ranking-range span {
  color: var(--brand-ink);
}
.ranking-page-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.ranking-page-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
.ranking-chart:focus-visible {
  outline: 2px solid var(--brand-ink);
  outline-offset: 2px;
}
@media (max-width: 1024px) {
  .ranking-explorer {
    grid-template-columns: minmax(0, 1fr);
  }
  .ranking-product-panel {
    border-left: 0;
    border-top: 1px solid var(--line);
  }
  .ranking-chart {
    height: 380px;
  }
}
@media (max-width: 480px) {
  .ranking-chart-panel,
  .ranking-product-panel {
    padding: 12px;
  }
  .ranking-controls :deep(.el-select__wrapper) {
    min-height: 44px;
  }
}
</style>
