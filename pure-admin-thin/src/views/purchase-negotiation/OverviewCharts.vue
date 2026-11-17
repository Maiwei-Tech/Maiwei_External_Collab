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
import SectionCard from "@/components/portal/SectionCard.vue";
import ProductThumbnail from "./ProductThumbnail.vue";
import { priceEvidence, priceScale } from "./price-evidence";
import type {
  LinkedProduct,
  NegotiationGroup
} from "@/api/purchase-negotiation";
const props = defineProps<{
  items: LinkedProduct[];
  suppliers: NegotiationGroup["suppliers"];
  selected?: LinkedProduct;
}>();
const emit = defineEmits<{
  select: [row: LinkedProduct];
  details: [row: LinkedProduct];
}>();
const currency = ref("");
const context = ref("");
const currencies = computed(() => [
  ...new Set(props.suppliers.map(s => s.currency))
]);
const contexts = computed(() => props.selected?.price_ranges || []);
const selectedProduct = computed({
  get: () => (props.selected ? productKey(props.selected) : ""),
  set: value => {
    const row = props.items.find(i => productKey(i) === value);
    if (row) emit("select", row);
  }
});
function productKey(row: LinkedProduct) {
  return `${row.sku}\u0000${row.currency}`;
}
const selectedIndex = computed(() =>
  props.items.findIndex(row => productKey(row) === selectedProduct.value)
);
function move(direction: number) {
  const row = props.items[selectedIndex.value + direction];
  if (row) emit("select", row);
}
function number(value: number | null | undefined) {
  return value == null ? "—" : businessNumber(value);
}
const productChart = ref<HTMLElement>();
const supplierChart = ref<HTMLElement>();
const priceChart = ref<HTMLElement>();
let charts: ReturnType<typeof echarts.init>[] = [];
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
let alive = true;
const supplierTop = computed(() =>
  props.suppliers
    .filter(s => s.currency === currency.value && s.amount !== null)
    .slice()
    .sort((a, b) => b.amount! - a.amount!)
    .slice(0, 10)
    .reverse()
);
const points = computed(() =>
  priceEvidence(
    props.selected?.batches || [],
    contexts.value[Number(context.value)]
  )
);
const prices = computed(() => points.value.map(point => point.batch.price!));
const bounds = computed(() => priceScale(prices.value));
const latest = computed(() => points.value.at(-1)?.batch.price);
const lowest = computed(() =>
  prices.value.length ? Math.min(...prices.value) : undefined
);
const highest = computed(() =>
  prices.value.length ? Math.max(...prices.value) : undefined
);
const priceWidth = computed(() =>
  Math.max(360, points.value.length * 132 + 90)
);
const repeatedOrders = computed(() => {
  const counts = new Map<string, number>();
  points.value.forEach(p =>
    counts.set(p.batch.order_sn, (counts.get(p.batch.order_sn) || 0) + 1)
  );
  return new Set(
    [...counts].filter(([, count]) => count > 1).map(([order]) => order)
  );
});
const priceHeight = computed(() => (repeatedOrders.value.size ? 270 : 245));
function amount(value: number | null | undefined, currency: string) {
  return value == null ? "金额未完整，需核对" : `${number(value)} ${currency}`;
}
function render() {
  if (!alive || !charts.length) return;
  const css = getComputedStyle(document.documentElement);
  const color = css.getPropertyValue("--brand-600").trim();
  const ink = css.getPropertyValue("--ink-muted").trim();
  const valueInk = css.getPropertyValue("--ink-strong").trim();
  const line =
    css.getPropertyValue("--line-soft").trim() ||
    css.getPropertyValue("--surface-sunken").trim();
  const fontSize = parseFloat(css.getPropertyValue("--text-reading")) || 14;
  const axis = {
    axisLabel: {
      color: ink,
      fontSize,
      hideOverlap: true,
      formatter: (v: number) => number(v)
    },
    axisLine: { show: false, lineStyle: { color: line } },
    axisTick: { show: false },
    splitLine: { lineStyle: { color: line } },
    splitNumber: 4
  };
  const common = {
    animation: false,
    color: [color],
    textStyle: { color: ink, fontSize },
    tooltip: { trigger: "axis", renderMode: "richText" },
    grid: { left: 145, right: 38, top: 12, bottom: 30 }
  };
  const top = props.items.slice(0, 12).reverse();
  const valueLabel = {
    show: true,
    position: "right",
    color: valueInk,
    opacity: 1,
    fontSize,
    formatter: (p: any) => number(p.value)
  };
  const labelMargin = (values: number[]) =>
    Math.max(65, ...values.map(v => number(v).length * fontSize * 0.65 + 20));
  charts[0].setOption(
    {
      ...common,
      grid: { ...common.grid, right: labelMargin(top.map(i => i.quantity)) },
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        confine: true,
        formatter: (rows: any) => {
          const item = top[rows?.[0]?.dataIndex];
          return item
            ? `${item.sku}\n${item.product_name}\n采购数量 ${number(item.quantity)}\n采购金额 ${amount(item.amount, item.currency)}\n采购单数 ${number(item.order_count)}`
            : "";
        }
      },
      xAxis: { type: "value", ...axis },
      yAxis: {
        type: "category",
        data: top.map(i => `${i.sku} (${i.currency})`),
        ...axis,
        axisLabel: { color: ink, fontSize, interval: 0 }
      },
      series: [
        {
          type: "bar",
          data: top.map(i => ({
            value: i.quantity,
            itemStyle: {
              opacity: productKey(i) === selectedProduct.value ? 1 : 0.55
            }
          })),
          label: valueLabel,
          barMaxWidth: 14
        }
      ],
      graphic: top.length
        ? []
        : [
            {
              type: "text",
              left: "center",
              top: "middle",
              style: { text: "当前范围暂无Top产品", fill: ink, fontSize }
            }
          ]
    },
    true
  );
  charts[1].setOption(
    {
      ...common,
      grid: {
        ...common.grid,
        left: 170,
        right: labelMargin(supplierTop.value.map(s => s.amount!))
      },
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        confine: true,
        formatter: (rows: any) => {
          const supplier = supplierTop.value[rows?.[0]?.dataIndex];
          return supplier
            ? `${supplier.name}\n采购金额 ${amount(supplier.amount, supplier.currency)}\n采购数量 ${number(supplier.quantity)}\n采购单数 ${number(supplier.order_count)}\n统计范围：当前仓Top产品`
            : "";
        }
      },
      xAxis: { type: "value", ...axis },
      yAxis: {
        type: "category",
        data: supplierTop.value.map(s => s.name),
        ...axis,
        axisLabel: {
          color: ink,
          fontSize,
          width: 145,
          overflow: "truncate",
          interval: 0
        }
      },
      series: [
        {
          type: "bar",
          data: supplierTop.value.map(s => s.amount),
          label: valueLabel,
          barMaxWidth: 14,
          itemStyle: { opacity: 0.75 }
        }
      ],
      graphic: supplierTop.value.length
        ? []
        : [
            {
              type: "text",
              left: "center",
              top: "middle",
              style: { text: "暂无金额完整的供应商记录", fill: ink, fontSize }
            }
          ]
    },
    true
  );
  charts[2].setOption(
    {
      ...common,
      grid: {
        left: 65,
        right: 25,
        top: 32,
        bottom: repeatedOrders.value.size ? 95 : 75
      },
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        confine: true,
        formatter: (rows: any) => {
          const point = points.value[rows?.[0]?.dataIndex];
          return point
            ? `${point.batch.order_time}\n${point.batch.order_sn}\n${point.batch.supplier}\n单价 ${number(point.batch.price)} ${point.batch.currency}\n采购数量 ${number(point.batch.quantity)}\n采购金额 ${amount(point.batch.amount, point.batch.currency)}`
            : "";
        }
      },
      xAxis: {
        type: "category",
        data: points.value.map((_, i) => String(i)),
        boundaryGap: true,
        ...axis,
        splitLine: { show: false },
        axisLabel: {
          color: ink,
          fontSize,
          interval: 0,
          hideOverlap: false,
          lineHeight: 20,
          margin: 12,
          formatter: (index: string) => {
            const batch = points.value[Number(index)]?.batch;
            return batch
              ? `${batch.order_time!.slice(5, 10)}\n${batch.order_sn}${repeatedOrders.value.has(batch.order_sn) ? `\n明细 ${batch.item_id}` : ""}`
              : "";
          }
        }
      },
      yAxis: {
        type: "value",
        scale: true,
        ...axis,
        min: bounds.value?.min,
        max: bounds.value?.max,
        axisLabel: {
          color: ink,
          fontSize,
          formatter: (value: number) => number(value)
        }
      },
      series: [
        {
          type: "line",
          data: points.value.map(point => ({
            name: point.batch.order_sn,
            value: point.batch.price
          })),
          showSymbol: true,
          symbolSize: 7,
          label: {
            show: true,
            position: "top",
            color: valueInk,
            fontSize,
            formatter: (p: any) => number(p.value)
          },
          lineStyle: { width: 2 }
        }
      ],
      graphic: points.value.length
        ? []
        : [
            {
              type: "text",
              left: "center",
              top: "middle",
              style: {
                text: "暂无已下单且价格有效的可比批次",
                fill: ink,
                fontSize
              }
            }
          ]
    },
    true
  );
}
watch(
  currencies,
  values => {
    if (!values.includes(currency.value)) currency.value = values[0] || "";
  },
  { immediate: true }
);
watch(
  () => props.selected,
  () => {
    context.value = "0";
  },
  { immediate: true }
);
watch(
  [
    () => props.items,
    () => props.suppliers,
    () => props.selected,
    currency,
    context
  ],
  async () => {
    await nextTick();
    render();
  }
);
onMounted(async () => {
  await nextTick();
  if (!alive) return;
  charts = [productChart.value, supplierChart.value, priceChart.value].map(el =>
    echarts.init(el!)
  );
  charts[0].on("click", p => {
    const row = props.items.slice(0, 12).reverse()[p.dataIndex];
    if (row) emit("select", row);
  });
  resize = new ResizeObserver(() => charts.forEach(c => c.resize()));
  [productChart.value, supplierChart.value, priceChart.value].forEach(el =>
    resize!.observe(el!)
  );
  theme = new MutationObserver(render);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style", "data-theme"]
  });
  render();
});
onBeforeUnmount(() => {
  alive = false;
  resize?.disconnect();
  theme?.disconnect();
  charts.forEach(c => c.dispose());
  charts = [];
});
</script>
<template>
  <div class="charts">
    <SectionCard
      title="Top产品采购量"
      subtitle="前12组SKU · 数量常显，悬停查看金额"
      ><div class="chart-scroll">
        <div
          ref="productChart"
          class="chart"
          role="img"
          aria-label="Top产品采购量柱状图"
        /></div
    ></SectionCard>
    <SectionCard
      title="供应商采购金额"
      :subtitle="`Top产品范围 · 金额常显（${currency}），悬停查看数量`"
    >
      <template #extra
        ><el-select
          v-model="currency"
          aria-label="供应商图表币种"
          class="currency"
          ><el-option
            v-for="c in currencies"
            :key="c"
            :label="c"
            :value="c" /></el-select
      ></template>
      <div class="chart-scroll">
        <div
          ref="supplierChart"
          class="chart"
          role="img"
          :aria-label="`供应商采购金额柱状图 ${currency}`"
        />
      </div>
    </SectionCard>
    <SectionCard
      class="price"
      title="批次价格走势"
      :subtitle="`每点对应一条采购明细 · 单价常显（${selected?.currency || '币种待定'}）`"
    >
      <div class="product-tools">
        <ProductThumbnail
          v-if="selected"
          :url="selected.image_url"
          :sku="selected.sku"
          :name="selected.product_name"
        />
        <span class="product-label">分析商品</span>
        <el-select
          v-model="selectedProduct"
          aria-label="价格走势商品"
          placeholder="搜索SKU或品名切换走势"
          filterable
          :disabled="!items.length"
          class="product-select"
        >
          <el-option
            v-for="item in items"
            :key="productKey(item)"
            :value="productKey(item)"
            :label="`${item.sku} · ${item.product_name} · ${item.currency}`"
          />
        </el-select>
        <div class="product-stepper">
          <el-button :disabled="selectedIndex <= 0" @click="move(-1)"
            >上一个</el-button
          >
          <el-button
            :disabled="selectedIndex < 0 || selectedIndex >= items.length - 1"
            @click="move(1)"
            >下一个</el-button
          >
          <span class="product-position"
            >{{ selectedIndex + 1 }} / {{ items.length }}</span
          >
        </div>
        <el-select
          v-model="context"
          aria-label="批次税费口径"
          class="tax"
          :disabled="!contexts.length"
          ><el-option
            v-for="(c, i) in contexts"
            :key="i"
            :value="String(i)"
            :label="`含税标识 ${c.is_tax ?? '未知'} / 税率 ${c.tax_rate || '未知'}`"
          />
        </el-select>
      </div>
      <p v-if="!selected" class="price-hint">
        当前范围暂无商品，可调整日期、仓库或搜索条件。
      </p>
      <div class="price-body">
        <div class="price-scroll">
          <div
            ref="priceChart"
            class="price-chart"
            role="img"
            aria-label="选中产品批次采购价格折线图"
            :style="{ minWidth: `${priceWidth}px`, height: `${priceHeight}px` }"
          />
        </div>
        <div class="price-evidence">
          <dl>
            <div>
              <dt>最新批次单价</dt>
              <dd>
                {{ number(latest) }} <span>{{ selected?.currency }}</span>
              </dd>
            </div>
            <div>
              <dt>区间最低价</dt>
              <dd>
                {{ number(lowest) }} <span>{{ selected?.currency }}</span>
              </dd>
            </div>
            <div>
              <dt>区间最高价</dt>
              <dd>
                {{ number(highest) }} <span>{{ selected?.currency }}</span>
              </dd>
            </div>
            <div>
              <dt>有效批次</dt>
              <dd>{{ points.length }}</dd>
            </div>
          </dl>
          <el-button
            :disabled="!selected"
            @click="selected && emit('details', selected)"
            >查看采购单据</el-button
          >
        </div>
      </div>
      <p class="price-hint">
        按下单时间先后等距排列，横向滚动查看全部批次；悬停查看采购数量和金额。
      </p>
      <p class="price-hint">
        价差仅作核查依据，不等于已实现降本；采购单位、规格与交付条件仍需核对。
      </p>
    </SectionCard>
  </div>
</template>
<style scoped>
.charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  min-width: 0;
}
.chart {
  height: 280px;
  min-width: 0;
}
.chart-scroll,
.price-scroll {
  min-width: 0;
  overflow: auto;
}
.price-scroll {
  max-height: 420px;
}
.price {
  grid-column: 1/-1;
  min-width: 0;
}
.price-chart {
  min-width: 0;
}
.currency {
  width: 100px;
}
.product-select {
  flex: 1 1 320px;
  min-width: 0;
  max-width: 100%;
}
.price-hint {
  margin: 8px 0 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.tax {
  width: 220px;
  max-width: 100%;
}
.product-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
}
.product-label {
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.product-stepper {
  display: flex;
  gap: 8px;
  align-items: center;
}
.product-position {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  white-space: nowrap;
}
.product-stepper :deep(.el-button + .el-button) {
  margin-left: 0;
}
.price-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
}
.price-evidence {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
.price-evidence dl {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  flex: 1 1 600px;
  gap: 16px;
  margin: 0;
}
.price-evidence dl > div {
  display: grid;
  gap: 4px;
  padding: 4px 0;
  line-height: 1.5;
  font-size: var(--text-reading);
}
.price-evidence dt {
  color: var(--ink-muted);
}
.price-evidence dd {
  margin: 0;
  color: var(--ink-strong);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.price-evidence dd span {
  color: var(--ink-muted);
  font-weight: 400;
}
@media (max-width: 1100px) {
  .charts {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 640px) {
  .price-evidence {
    padding-top: 10px;
  }
  .price-evidence dl {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .product-label {
    width: 100%;
  }
  .product-select {
    flex-basis: 100%;
  }
  .tax {
    flex: 1 1 180px;
  }
  .product-stepper :deep(.el-button),
  .price-evidence :deep(.el-button) {
    min-height: 44px;
  }
}
</style>
