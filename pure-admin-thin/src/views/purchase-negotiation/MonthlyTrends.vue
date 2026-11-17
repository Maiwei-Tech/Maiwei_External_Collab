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
import ProductIdentity from "./ProductIdentity.vue";
import ProductThumbnail from "./ProductThumbnail.vue";
import type { LinkedProduct } from "@/api/purchase-negotiation";

const props = defineProps<{
  items: LinkedProduct[];
  selected?: LinkedProduct;
}>();
const emit = defineEmits<{ select: [row: LinkedProduct] }>();
const sort = ref("delta");
const signal = ref("up");
const highOnly = ref(false);
const page = ref(1);
const key = (r: LinkedProduct) => `${r.sku}\u0000${r.currency}`;
const n = (v: number | null | undefined) =>
  v == null ? "—" : businessNumber(v);
const rows = computed(() =>
  props.items
    .filter(r => {
      const c = r.monthly_trend?.comparison;
      return (
        (!highOnly.value || r.high_price) &&
        (signal.value === "all" || c?.signal === signal.value)
      );
    })
    .slice()
    .sort((a, b) => {
      const x = a.monthly_trend?.comparison,
        y = b.monthly_trend?.comparison;
      const av =
        sort.value === "growth"
          ? x?.growth_percent
          : sort.value === "delta"
            ? x?.delta
            : a.quantity;
      const bv =
        sort.value === "growth"
          ? y?.growth_percent
          : sort.value === "delta"
            ? y?.delta
            : b.quantity;
      return (
        (av == null ? 1 : 0) - (bv == null ? 1 : 0) ||
        (bv ?? 0) - (av ?? 0) ||
        a.rank - b.rank
      );
    })
);
const current = computed(() =>
  rows.value.length ? props.selected || rows.value[0] : undefined
);
const choices = computed(() =>
  current.value && !rows.value.some(r => key(r) === key(current.value))
    ? [current.value, ...rows.value]
    : rows.value
);
const visible = computed(() =>
  rows.value.slice((page.value - 1) * 6, page.value * 6)
);
const months = computed(() => current.value?.monthly_trend?.months || []);
const comparison = computed(() => current.value?.monthly_trend?.comparison);
const product = computed({
  get: () => (current.value ? key(current.value) : ""),
  set: value => {
    const row = choices.value.find(r => key(r) === value);
    if (row) emit("select", row);
  }
});
function growth(row: LinkedProduct) {
  const c = row.monthly_trend?.comparison;
  return !c
    ? "待完整月"
    : c.signal === "new"
      ? c.pattern === "resumed"
        ? "恢复采购"
        : "本月新增"
      : c.growth_percent == null
        ? "两月均无采购"
        : `${c.growth_percent > 0 ? "+" : ""}${n(c.growth_percent)}%${c.pattern === "rebound" ? "（回升）" : ""}`;
}
const chartEl = ref<HTMLElement>();
let chart: ReturnType<typeof echarts.init> | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
let alive = true;
function render() {
  if (!chart) return;
  const css = getComputedStyle(document.documentElement);
  const ink = css.getPropertyValue("--ink-muted").trim();
  const strong = css.getPropertyValue("--ink-strong").trim();
  const color = css.getPropertyValue("--brand-600").trim();
  const line = css.getPropertyValue("--line").trim();
  const fontSize = parseFloat(css.getPropertyValue("--text-reading")) || 14;
  chart.setOption(
    {
      animation: false,
      color: [color],
      textStyle: { color: ink, fontSize },
      grid: { left: 68, right: 40, top: 40, bottom: 40 },
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        confine: true,
        formatter: (points: any) => {
          const m = months.value[points?.[0]?.dataIndex];
          return m
            ? `${m.month}${m.complete ? "" : "（非完整月）"}\n采购量 ${n(m.quantity)} 采购单位\n商品金额 ${n(m.amount)} ${current.value?.currency}\n采购单数 ${m.order_count}`
            : "";
        }
      },
      xAxis: {
        type: "category",
        boundaryGap: true,
        data: months.value.map(m => m.month + (m.complete ? "" : "*")),
        axisTick: { show: false },
        axisLine: { lineStyle: { color: line } },
        axisLabel: { color: ink, fontSize }
      },
      yAxis: {
        type: "value",
        min: 0,
        splitNumber: 3,
        axisLabel: { color: ink, fontSize, formatter: (v: number) => n(v) },
        splitLine: { lineStyle: { color: line } }
      },
      series: [
        {
          type: "line",
          symbolSize: 8,
          data: months.value.map(m => ({
            value: m.quantity,
            symbol: m.complete ? "circle" : "emptyCircle"
          })),
          label: {
            show: true,
            position: "top",
            color: strong,
            fontSize,
            formatter: (p: any) => n(p.value)
          }
        }
      ],
      graphic: months.value.length
        ? []
        : [
            {
              type: "text",
              left: "center",
              top: "middle",
              style: { text: "当前筛选无采购趋势", fill: ink, fontSize }
            }
          ]
    },
    true
  );
}
watch(
  [sort, signal, highOnly, () => props.items],
  () => {
    page.value = 1;
    if (
      props.items.length &&
      !props.items.some(r => r.monthly_trend?.comparison)
    )
      signal.value = "all";
    if (
      rows.value.length &&
      !rows.value.some(r => props.selected && key(r) === key(props.selected))
    )
      emit("select", rows.value[0]);
  },
  { immediate: true }
);
watch(months, async () => {
  await nextTick();
  if (alive) render();
});
onMounted(() => {
  if (!chartEl.value) return;
  chart = echarts.init(chartEl.value);
  resize = new ResizeObserver(() => chart?.resize());
  resize.observe(chartEl.value);
  theme = new MutationObserver(render);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
  render();
});
onBeforeUnmount(() => {
  alive = false;
  resize?.disconnect();
  theme?.disconnect();
  chart?.dispose();
  chart = undefined;
});
</script>

<template>
  <SectionCard
    title="采购量变化与议价重点"
    subtitle="每月滚动看最近三个完整月；在当前仓Top榜中找增长商品，单品按原采购单位比较"
  >
    <div class="trend-tools">
      <label
        >排序<el-select v-model="sort" aria-label="采购变化排序"
          ><el-option label="采购增量优先" value="delta" /><el-option
            label="采购增幅优先"
            value="growth" /><el-option
            label="Top采购量顺序"
            value="quantity" /></el-select
      ></label>
      <label
        >变化<el-select v-model="signal" aria-label="采购变化筛选"
          ><el-option label="全部变化" value="all" /><el-option
            label="采购量增长"
            value="up" /><el-option
            label="上月零采购，本月有量"
            value="new" /><el-option
            label="采购量下降"
            value="down" /></el-select
      ></label>
      <el-checkbox v-model="highOnly">仅看单价＞15元（CNY）</el-checkbox>
      <span class="hint">{{ rows.length }} / {{ items.length }} 组Top</span>
    </div>
    <p
      v-if="items.length && !items.some(r => r.monthly_trend?.comparison)"
      class="hint"
    >
      当前口径不足两个完整月，或使用创建时间选单，仅展示所选记录的下单月份分布，不计算完整月环比。
    </p>
    <div class="trend-layout">
      <div class="trend-list">
        <el-table
          :data="visible"
          class="studio-table"
          :row-class-name="
            ({ row }) =>
              current && key(row) === key(current) ? 'is-selected-product' : ''
          "
          empty-text="当前筛选无商品，可调整变化类型或价格条件"
          @row-click="row => emit('select', row)"
        >
          <el-table-column label="商品 / 最近单价" min-width="175"
            ><template #default="{ row }"
              ><ProductIdentity
                :product="row"
                link
                @open="emit('select', row)"
              />
              <div class="hint">
                Top{{ row.rank }} · {{ n(row.latest_price) }} {{ row.currency }}
              </div>
              <span v-if="row.high_price" class="price-focus"
                >单价＞15元</span
              ></template
            ></el-table-column
          >
          <el-table-column label="月采购增量" width="115" align="right"
            ><template #default="{ row }"
              >{{ row.monthly_trend?.comparison?.delta > 0 ? "+" : ""
              }}{{ n(row.monthly_trend?.comparison?.delta) }}
              <div class="hint">{{ growth(row) }}</div></template
            ></el-table-column
          >
        </el-table>
        <div class="trend-pages">
          <el-pagination
            v-model:current-page="page"
            :page-size="6"
            :total="rows.length"
            layout="prev, pager, next"
            :pager-count="5"
          />
        </div>
        <p class="hint">
          增量按最近两个完整月计算。新增采购不计算增幅；增幅需结合基数判断，不能直接视为持续增长。
        </p>
      </div>
      <div class="trend-detail">
        <div class="trend-product-picker" :class="{ 'has-photo': current }">
          <ProductThumbnail
            v-if="current"
            :url="current.image_url"
            :sku="current.sku"
            :name="current.product_name"
          />
          <el-select
            v-model="product"
            filterable
            aria-label="采购量趋势商品"
            :disabled="!rows.length"
            ><el-option
              v-for="row in choices"
              :key="key(row)"
              :value="key(row)"
              :label="`${row.sku} · ${row.product_name} · ${row.currency}`"
          /></el-select>
        </div>
        <div
          ref="chartEl"
          class="volume-chart"
          role="img"
          aria-label="单品月度采购量趋势，点位常显采购数量"
        />
        <div class="month-values">
          <div v-for="m in months" :key="m.month">
            <span>{{ m.month }}{{ m.complete ? "" : "（非完整月）" }}</span
            ><strong>{{ n(m.quantity) }} <small>采购单位</small></strong
            ><span
              >{{ n(m.amount) }} {{ current?.currency }} ·
              {{ m.order_count }}单</span
            >
          </div>
        </div>
        <p v-if="comparison && current" class="trend-conclusion">
          <strong
            >{{ comparison.previous_month }} → {{ comparison.latest_month }}：{{
              growth(current)
            }}</strong
          >，增量 {{ n(comparison.delta) }} 采购单位。<template
            v-if="comparison.signal === 'up'"
            >可凭历史增长询问累计量阶梯价、返利或免运条件；先核对是否一次性补货，再确认后续真实需求。</template
          ><template v-else-if="comparison.signal === 'new'"
            >先确认新增或转单原因，以实际批量询价。</template
          ><template v-else
            >结合复购规模和历史价格谈条件，避免承诺加量。</template
          >
          <template v-if="comparison.pattern === 'rebound'"
            >仍低于{{ comparison.baseline_month }}的{{
              n(comparison.baseline_quantity)
            }}采购单位，属于单月回升。</template
          >
        </p>
        <p class="hint">
          {{ current?.monthly_trend?.basis
          }}<template v-if="current?.monthly_trend?.excluded_lines">
            {{
              current.monthly_trend.excluded_lines
            }}条无有效下单时间或不在该下单窗口，未计入趋势。</template
          >
          本图含窗口内该商品各供方；议价方案另按当前供方计算增长。单价标识仅限CNY最近成交单价严格超过15元，不表示报价不合理。
        </p>
      </div>
    </div>
  </SectionCard>
</template>

<style scoped>
.trend-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.trend-tools label {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.trend-tools .el-select {
  width: 165px;
}
.trend-layout {
  display: grid;
  grid-template-columns: minmax(300px, 0.8fr) minmax(0, 1.2fr);
  gap: 24px;
}
.trend-product-picker {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-items: center;
  gap: 8px;
}
.trend-product-picker.has-photo {
  grid-template-columns: 48px minmax(0, 1fr);
}
.trend-list,
.trend-detail {
  min-width: 0;
}
.trend-pages {
  display: flex;
  justify-content: flex-end;
  margin: 12px 0;
}
.volume-chart {
  height: 230px;
  width: 100%;
}
.month-values {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(135px, 1fr));
  gap: 12px;
  border-top: 1px solid var(--line);
  padding-top: 12px;
}
.month-values > div {
  display: grid;
  gap: 4px;
  font-variant-numeric: tabular-nums;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.month-values strong {
  color: var(--ink-strong);
}
.month-values small {
  font-size: var(--text-reading);
  font-weight: 400;
}
.hint,
.trend-conclusion {
  font-size: var(--text-reading);
  line-height: 1.7;
  margin: 8px 0 0;
  color: var(--ink-muted);
}
.trend-conclusion {
  color: var(--ink-body);
}
.price-focus {
  color: var(--warning-ink);
  font-size: var(--text-reading);
  font-weight: 600;
}
:deep(.is-selected-product) {
  --el-table-tr-bg-color: var(--surface-sunken);
}
@media (max-width: 960px) {
  .trend-layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }
}
@media (max-width: 640px) {
  .trend-tools label {
    flex: 1 1 140px;
  }
  .trend-tools .el-select {
    width: 100%;
    min-width: 0;
  }
  .trend-tools :deep(.el-checkbox__label) {
    white-space: normal;
  }
  .trend-pages {
    justify-content: center;
  }
}
</style>
