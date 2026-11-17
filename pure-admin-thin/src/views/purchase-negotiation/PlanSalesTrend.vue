<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from "vue";
import echarts from "@/plugins/echarts";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import {
  collaborationSales,
  type ProductSalesTrend
} from "@/api/purchase-collaboration";
import { businessNumber } from "../../utils/business-number.mjs";

const props = defineProps<{
  sku: string;
  group: string;
  previewUserId?: number;
}>();
const days = ref("30");
const options = [
  { label: "近15天", value: "15" },
  { label: "近30天", value: "30" },
  { label: "近90天", value: "90" }
];
const data = ref<ProductSalesTrend>();
const loading = ref(false);
const error = ref("");
const plot = ref<HTMLElement>();
const hasValues = computed(
  () => data.value?.points.some(p => p.quantity !== null) || false
);
const warning = computed(() => {
  const d = data.value;
  if (!d || d.status !== "ready" || d.complete) return "";
  return (
    [
      d.partial_days
        ? `${d.reporting_stores}/${d.store_count}家关联店铺有日销量记录，仅汇总已同步部分`
        : "",
      d.unknown_days
        ? `${d.unknown_days}天未取得有效销量，图中留空，不计入累计`
        : ""
    ]
      .filter(Boolean)
      .join("；") + "。"
  );
});
const description = computed(() =>
  !data.value
    ? "销量趋势尚未读取"
    : `亚马逊已同步销量，单位件，${data.value.start}至${data.value.end}。` +
      data.value.points
        .map(
          p =>
            `${p.date}：${p.quantity === null ? "未取得" : businessNumber(p.quantity)}`
        )
        .join("；")
);
let serial = 0;
let context = "";
let chart: ReturnType<typeof echarts.init> | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
let timer: ReturnType<typeof setInterval> | undefined;

async function load() {
  const current = JSON.stringify([
    props.sku,
    props.group,
    props.previewUserId,
    days.value
  ]);
  if (current !== context) data.value = undefined;
  context = current;
  const id = ++serial;
  loading.value = true;
  error.value = "";
  try {
    const result = await collaborationSales({
      sku: props.sku,
      group: props.group,
      days: Number(days.value),
      ...(props.previewUserId ? { preview_user_id: props.previewUserId } : {})
    });
    if (id !== serial) return;
    data.value = result;
  } catch (e: any) {
    if (id !== serial) return;
    error.value =
      e?.response?.data?.detail ||
      "销量暂未读取成功，请重试；采购计划仍可正常查看。";
  } finally {
    if (id === serial) {
      loading.value = false;
      await nextTick();
      render();
    }
  }
}

function tooltip(index: number) {
  const p = data.value?.points[index];
  if (!p) return "";
  const box = document.createElement("div");
  for (const value of [
    p.date,
    `已同步销量：${p.quantity === null ? "未取得" : businessNumber(p.quantity) + " 件"}`,
    p.invalid
      ? "源销量存在异常，未计入累计"
      : p.missing_stores
        ? `${p.missing_stores}家关联店铺当日尚无日销量源覆盖，未计入`
        : "关联店铺当日已有日销量源记录"
  ]) {
    const row = document.createElement("div");
    row.textContent = value;
    box.append(row);
  }
  return box.outerHTML;
}

function render() {
  if (!plot.value) return;
  if (!hasValues.value) {
    chart?.clear();
    return;
  }
  chart ??= echarts.init(plot.value);
  const css = getComputedStyle(document.documentElement);
  const color = (key: string) => css.getPropertyValue(key).trim();
  const fontSize = parseFloat(css.getPropertyValue("--text-reading")) || 14;
  const points = data.value!.points;
  const step = Math.max(1, Math.ceil(points.length / 8));
  chart.setOption(
    {
      animation: false,
      textStyle: { color: color("--ink-muted"), fontSize },
      grid: { left: 48, right: 24, top: 26, bottom: 28 },
      xAxis: {
        type: "category",
        data: points.map(p => p.date),
        axisTick: { show: false },
        axisLine: { lineStyle: { color: color("--line") } },
        axisLabel: { hideOverlap: true, formatter: (v: string) => v.slice(5) }
      },
      yAxis: {
        type: "value",
        min: 0,
        minInterval: 1,
        splitNumber: 3,
        axisLabel: { formatter: (v: number) => businessNumber(v) },
        splitLine: { lineStyle: { color: color("--line") } }
      },
      tooltip: {
        trigger: "axis",
        triggerOn: "mousemove|click",
        confine: true,
        axisPointer: { type: "line" },
        formatter: (items: any) => tooltip(items?.[0]?.dataIndex),
        textStyle: { fontSize },
        extraCssText: "max-width: min(320px, 80vw); white-space: normal;"
      },
      series: [
        {
          type: "line",
          data: points.map(p => p.quantity),
          connectNulls: false,
          showAllSymbol: true,
          symbolSize: points.length > 45 ? 3 : 5,
          itemStyle: { color: color("--brand-600") },
          lineStyle: { width: 2 },
          label: {
            show: true,
            position: "top",
            color: color("--ink-strong"),
            fontSize,
            formatter: (p: any) =>
              p.value !== null &&
              (p.dataIndex % step === 0 || p.dataIndex === points.length - 1)
                ? businessNumber(p.value)
                : ""
          },
          labelLayout: { hideOverlap: true }
        }
      ]
    },
    true
  );
  chart.resize();
}
watch(
  () => [props.sku, props.group, props.previewUserId, days.value],
  () => void load(),
  { immediate: true }
);
onMounted(() => {
  resize = new ResizeObserver(render);
  if (plot.value) resize.observe(plot.value);
  theme = new MutationObserver(render);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style", "data-theme"]
  });
  timer = setInterval(() => {
    if (!loading.value && document.visibilityState === "visible") void load();
  }, 15 * 60_000);
});
onBeforeUnmount(() => {
  serial++;
  resize?.disconnect();
  theme?.disconnect();
  chart?.dispose();
  if (timer) clearInterval(timer);
});
</script>

<template>
  <section class="plan-sales" aria-label="商品销量趋势">
    <div class="sales-toolbar">
      <div class="sales-title">
        <strong>销量趋势</strong><span>亚马逊 · 已同步销量（件）</span>
      </div>
      <div class="sales-actions">
        <span>销量范围</span
        ><SegmentedControl
          v-model="days"
          :options="options"
          aria-label="销量日期范围"
        />
        <el-button class="studio-ghost" :loading="loading" @click="load()"
          >刷新销量</el-button
        >
        <el-popover width="350" trigger="click">
          <p>
            {{
              data?.scope ||
              "仅展示当前商品精确配对的亚马逊链接，不包含其他平台，不换算采购单位。"
            }}
          </p>
          <p>
            默认截至昨天，排除今天未结束的数据。已覆盖店铺日销量源中无销售行按0；尚未覆盖的店铺或日期不补0。销量与计划原数量分别显示，由采购自行判断。
          </p>
          <p>
            销量随每日数据同步更新；每次打开或刷新读取最新结果。保持页面打开时也会定期检查更新。
          </p>
          <p>商品配对同步：{{ data?.listing_synced_at || "未取得" }}</p>
          <template #reference
            ><el-button class="studio-ghost">口径说明</el-button></template
          >
        </el-popover>
      </div>
    </div>
    <div v-if="data" class="sales-summary">
      <span>{{ data.start }} — {{ data.end }} · 截至昨日</span>
      <template v-if="data.status === 'ready'">
        <span
          >已同步累计
          <strong>{{ businessNumber(data.known_total) }}</strong> 件</span
        >
        <span>{{ data.link_count }}个配对链接</span>
        <span>销量同步 {{ data.synced_at || "未提供" }}</span>
      </template>
    </div>
    <el-alert
      v-if="error"
      :title="`${error}${data ? '（保留上次成功读取结果）' : ''}`"
      type="error"
      :closable="false"
    />
    <p v-if="warning" class="sales-warning">{{ warning }}</p>
    <div
      v-loading="loading"
      class="sales-content"
      :class="{ 'sales-unavailable': !hasValues && !loading }"
    >
      <div
        v-show="hasValues"
        ref="plot"
        class="sales-plot"
        role="img"
        :aria-label="description"
      />
      <div v-if="!hasValues" class="sales-empty" role="status">
        {{
          loading
            ? "正在读取当前商品销量…"
            : error
              ? "销量未读取成功，可点击“刷新销量”重试，采购计划不受影响。"
              : data?.reason || "等待读取销量趋势"
        }}
      </div>
    </div>
  </section>
</template>

<style scoped>
.plan-sales {
  margin-block: 12px 16px;
  border-block: 1px solid var(--line);
  padding-block: 12px;
}
.sales-toolbar,
.sales-actions,
.sales-title,
.sales-summary {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 14px;
}
.sales-toolbar {
  justify-content: space-between;
}
.sales-title strong,
.sales-summary strong {
  color: var(--ink-strong);
}
.sales-title span,
.sales-summary {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.sales-actions {
  gap: 8px;
}
.sales-summary {
  margin-top: 8px;
}
.sales-warning {
  margin-block: 8px 0;
  color: var(--warning-ink);
  font-size: var(--text-reading);
}
.sales-content {
  min-height: 190px;
}
.sales-content.sales-unavailable {
  min-height: 0;
}
.sales-plot {
  width: 100%;
  height: 200px;
}
.sales-empty {
  min-height: 64px;
  display: grid;
  place-items: center;
  color: var(--ink-muted);
  padding: 12px;
  text-align: center;
}
@media (max-width: 680px) {
  .sales-title,
  .sales-actions {
    width: 100%;
  }
  .sales-actions {
    gap: 8px;
  }
  .sales-plot {
    height: 190px;
  }
  .sales-summary {
    gap: 4px 12px;
  }
}
</style>
