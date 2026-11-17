<script setup lang="ts">
/**
 * 市场周期分析 —— 从卖家精灵导出的市场文件看「什么时候起量、什么时候该下单」。
 *
 * 两个产出:
 * 1. 季节指数(某月均值 ÷ 全期均值),>1 旺季 <1 淡季;
 * 2. 流量峰领先销量峰几个月 —— 配上备货提前期,倒推最晚下单月。
 *
 * 数据是运营手工导出的,页面只读文件、不写任何库;目录不可达时如实说明。
 */
import { computed, onBeforeUnmount, onMounted, nextTick, ref, watch } from "vue";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import {
  fetchMarketDetail,
  fetchMarketOverview,
  type MarketDetail,
  type MarketRow
} from "@/api/market-cycle";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";

defineOptions({ name: "MarketCycle" });

const MONTHS = ["1月", "2月", "3月", "4月", "5月", "6月",
  "7月", "8月", "9月", "10月", "11月", "12月"];

/** 备货提前期(mwkj2 备货文档 §四/§5.4):采购4 + 质检打包2 + 运输 */
const LEAD_TIMES = [
  { key: "air", label: "空派", days: 21 },
  { key: "truck", label: "卡航", days: 41 },
  { key: "sea", label: "海派", days: 66 }
];

const loading = ref(false);
const error = ref("");
const rows = ref<MarketRow[]>([]);
const root = ref("");
const selected = ref<MarketRow | null>(null);
const detail = ref<MarketDetail | null>(null);
const detailLoading = ref(false);

const chartEl = ref<HTMLDivElement | null>(null);
let chart: ECharts | null = null;
let resizeOb: ResizeObserver | null = null;
let themeOb: MutationObserver | null = null;

function cssVar(name: string, fallback: string) {
  if (typeof window === "undefined") return fallback;
  return (
    getComputedStyle(document.documentElement).getPropertyValue(name).trim() ||
    fallback
  );
}

async function loadOverview() {
  loading.value = true;
  error.value = "";
  try {
    const res = await fetchMarketOverview();
    rows.value = res.rows || [];
    root.value = res.root || "";
    if (rows.value.length && !selected.value) selectRow(rows.value[0]);
  } catch {
    error.value = "市场数据读取失败";
    rows.value = [];
  } finally {
    loading.value = false;
  }
}

async function selectRow(row: MarketRow) {
  selected.value = row;
  if (row.error) {
    detail.value = null;
    return;
  }
  detailLoading.value = true;
  try {
    detail.value = await fetchMarketDetail(row.site, row.keyword);
    await nextTick();
    render();
  } catch {
    detail.value = null;
  } finally {
    detailLoading.value = false;
  }
}

function leadText(v: number | null) {
  if (v == null) return "—";
  if (v === 0) return "同月起量";
  return v > 0 ? `流量早 ${v} 个月` : `销量早 ${Math.abs(v)} 个月`;
}

/**
 * 旺季倒推最晚下单月。峰值月往前推(提前期 + 流量领先量),
 * 得到「货要在这个月之前下单，才能赶上旺季」。
 */
const orderDeadlines = computed(() => {
  const d = detail.value;
  if (!d?.sales?.peakMonth) return [];
  const peak = d.sales.peakMonth;
  return LEAD_TIMES.map(t => {
    const monthsAhead = Math.ceil(t.days / 30);
    const m = ((peak - monthsAhead - 1 + 24) % 12) + 1;
    return { ...t, month: MONTHS[m - 1], monthsAhead };
  });
});

const peakMonths = computed(() => {
  const idx = detail.value?.traffic?.index || {};
  return Object.entries(idx)
    .map(([m, v]) => ({ m: Number(m), v }))
    .sort((a, b) => b.v - a.v)
    .slice(0, 3)
    .filter(x => x.v > 1);
});

function buildOption() {
  const d = detail.value;
  if (!d) return {};
  const brand = cssVar("--brand-600", "#024EBA");
  const warning = cssVar("--warning", "#e8a93b");
  const line = cssVar("--line", "#e8eaf0");
  const inkFaint = cssVar("--ink-faint", "#9aa3b2");
  const inkStrong = cssVar("--ink-strong", "#18181b");
  const surface = cssVar("--surface-panel", "#ffffff");
  const mono = "JetBrains Mono, Menlo, monospace";
  const t = MONTHS.map((_, i) => d.traffic.index[String(i + 1)] ?? null);
  const s = MONTHS.map((_, i) => d.sales.index[String(i + 1)] ?? null);

  return {
    backgroundColor: "transparent",
    grid: { top: 34, right: 16, bottom: 26, left: 44, containLabel: true },
    legend: {
      top: 2,
      itemWidth: 12,
      itemHeight: 6,
      textStyle: { fontSize: 12, color: inkFaint }
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: surface,
      borderColor: line,
      borderWidth: 1,
      textStyle: { color: inkStrong, fontSize: 12 },
      valueFormatter: (v: any) => (v == null ? "—" : `${Number(v).toFixed(2)}×`)
    },
    xAxis: {
      type: "category",
      data: MONTHS,
      axisLine: { lineStyle: { color: line } },
      axisTick: { show: false },
      axisLabel: { color: inkFaint, fontSize: 11 }
    },
    yAxis: {
      type: "value",
      name: "季节指数",
      nameTextStyle: { color: inkFaint, fontSize: 10 },
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: inkFaint, fontFamily: mono, fontSize: 11 },
      splitLine: { lineStyle: { color: line, type: "dashed" } }
    },
    series: [
      {
        name: "流量(搜索量)",
        type: "bar",
        data: t,
        itemStyle: { color: brand, borderRadius: [2, 2, 0, 0] },
        barMaxWidth: 20,
        // 1.0 = 全年平均线,一眼看出哪些月在平均以上
        markLine: {
          silent: true,
          symbol: "none",
          data: [{ yAxis: 1 }],
          lineStyle: { color: inkFaint, type: "dashed" },
          label: { formatter: "全年平均", fontSize: 10, color: inkFaint }
        }
      },
      {
        name: "销量",
        type: "line",
        data: s,
        smooth: 0.25,
        symbol: "circle",
        symbolSize: 5,
        lineStyle: { color: warning, width: 1.8 },
        itemStyle: { color: warning }
      }
    ]
  };
}

function render() {
  if (!chart) return;
  chart.setOption(buildOption(), { notMerge: true });
}

onMounted(async () => {
  await nextTick();
  if (chartEl.value) {
    chart = echarts.init(chartEl.value);
    if (typeof ResizeObserver !== "undefined") {
      resizeOb = new ResizeObserver(() => chart?.resize());
      resizeOb.observe(chartEl.value);
    }
    themeOb = new MutationObserver(() => render());
    themeOb.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class"]
    });
  }
  loadOverview();
});

onBeforeUnmount(() => {
  resizeOb?.disconnect();
  themeOb?.disconnect();
  chart?.dispose();
  chart = null;
});

watch(detail, () => nextTick(render));
</script>

<template>
  <div class="market-cycle-page">
    <PageHeader
      title="市场周期分析"
      subtitle="卖家精灵市场导出 · 看什么时候起量、什么时候该下单"
    >
      <button class="refresh-btn" type="button" @click="loadOverview">
        刷新
      </button>
    </PageHeader>

    <EmptyState
      v-if="!loading && !rows.length"
      icon="ri/line-chart-line"
      title="暂无市场数据"
      :description="
        error || `未能从共享盘读取到市场文件${root ? `（${root}）` : ''}`
      "
    />

    <div v-else class="cycle-layout">
      <section class="list-panel">
        <div class="list-head">
          <span>共 {{ rows.length }} 个市场</span>
          <small>按季节强度排序</small>
        </div>
        <ul class="market-list">
          <li
            v-for="r in rows"
            :key="`${r.site}-${r.keyword}`"
            :class="{
              active:
                selected?.keyword === r.keyword && selected?.site === r.site
            }"
            tabindex="0"
            @click="selectRow(r)"
            @keydown.enter="selectRow(r)"
          >
            <div class="mk-name">
              <strong>{{ r.keyword }}</strong>
              <span>{{ r.siteLabel }}</span>
            </div>
            <div v-if="r.error" class="mk-error">{{ r.error }}</div>
            <div v-else class="mk-meta">
              <span class="mk-peak">旺季 {{ r.salesPeak || "—" }}</span>
              <span class="mk-lead">{{ leadText(r.leadMonths) }}</span>
              <b v-if="r.seasonalStrength != null">{{ r.seasonalStrength }}×</b>
            </div>
          </li>
        </ul>
      </section>

      <section class="detail-panel">
        <template v-if="detail">
          <header class="detail-head">
            <div>
              <h3>{{ detail.keyword }}</h3>
              <p>
                {{ detail.siteLabel }} · 主词 {{ detail.mainKeyword }} ·
                流量 {{ detail.traffic.months }} 个月 / 销量
                {{ detail.sales.months }} 个月
              </p>
            </div>
          </header>

          <dl class="cycle-facts">
            <div>
              <dt>流量旺季</dt>
              <dd>{{ detail.traffic.peakLabel || "—" }}</dd>
            </div>
            <div>
              <dt>销量旺季</dt>
              <dd>{{ detail.sales.peakLabel || "—" }}</dd>
            </div>
            <div>
              <dt>提前量</dt>
              <dd>{{ leadText(detail.leadMonths) }}</dd>
            </div>
            <div>
              <dt>季节强度</dt>
              <dd>
                {{
                  detail.seasonalStrength != null
                    ? `${detail.seasonalStrength}×`
                    : "—"
                }}
              </dd>
            </div>
          </dl>

          <div class="chart-block">
            <div class="chart-caption">
              <span>月度季节指数</span>
              <small>柱=流量搜索量 · 线=行业销量 · 1.0 为全年平均</small>
            </div>
            <div ref="chartEl" class="cycle-chart" />
          </div>

          <div v-if="orderDeadlines.length" class="deadline-block">
            <div class="chart-caption">
              <span>倒推最晚下单月（赶上 {{ detail.sales.peakLabel }} 旺季）</span>
              <small>含采购 4 天 + 质检打包 2 天，按 30 天/月折算</small>
            </div>
            <div class="deadline-row">
              <div v-for="d in orderDeadlines" :key="d.key" class="deadline-card">
                <span>{{ d.label }}</span>
                <strong>{{ d.month }}</strong>
                <small>{{ d.days }} 天 · 提前 {{ d.monthsAhead }} 个月</small>
              </div>
            </div>
          </div>

          <p v-if="peakMonths.length" class="peak-note">
            流量高于全年平均的月份：{{
              peakMonths
                .map(p => `${MONTHS[p.m - 1]}（${p.v.toFixed(2)}×）`)
                .join("、")
            }}
          </p>
        </template>
        <div v-else-if="detailLoading" class="detail-empty">正在解析市场文件…</div>
        <div v-else class="detail-empty">选择左侧市场查看周期</div>
      </section>
    </div>
  </div>
</template>

<style scoped lang="scss">
.market-cycle-page {
  min-height: 100%;
  padding: 0 24px 40px;
  font-family: var(--font-sans);
  color: var(--ink-body);
}

.refresh-btn {
  min-height: 32px;
  padding: 5px 12px;
  font: inherit;
  font-size: 13.5px;
  color: var(--brand-600);
  cursor: pointer;
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);

  &:hover {
    border-color: var(--brand-600);
  }
}

.cycle-layout {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  margin-top: 14px;
}

.list-panel {
  flex-shrink: 0;
  width: 300px;
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.list-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);

  span {
    font-size: 13.5px;
    font-weight: 600;
    color: var(--ink-strong);
  }

  small {
    font-size: 11px;
    color: var(--ink-faint);
  }
}

.market-list {
  max-height: calc(100vh - 230px);
  padding: 0;
  margin: 0;
  overflow-y: auto;
  list-style: none;

  li {
    padding: 10px 14px;
    cursor: pointer;
    border-bottom: 1px solid var(--line);

    &:hover {
      background: var(--surface-sunken);
    }

    &.active {
      background: color-mix(in srgb, var(--brand-600) 7%, transparent);
      box-shadow: inset 3px 0 0 var(--brand-600);
    }
  }
}

.mk-name {
  display: flex;
  gap: 8px;
  align-items: baseline;
  justify-content: space-between;

  strong {
    overflow: hidden;
    font-size: 13.5px;
    font-weight: 600;
    color: var(--ink-strong);
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  span {
    flex-shrink: 0;
    font-size: 11px;
    color: var(--ink-faint);
  }
}

.mk-meta {
  display: flex;
  gap: 8px;
  align-items: baseline;
  margin-top: 3px;
  font-size: 12px;
  color: var(--ink-muted);

  b {
    margin-left: auto;
    font-family: var(--font-mono);
    font-size: 12px;
    color: var(--brand-600);
  }
}

.mk-peak {
  color: var(--warning);
}

.mk-error {
  margin-top: 3px;
  font-size: 12px;
  color: var(--danger);
}

.detail-panel {
  flex: 1;
  min-width: 0;
  padding: 16px 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.detail-head {
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);

  h3 {
    margin: 0;
    font-size: 17px;
    color: var(--ink-strong);
  }

  p {
    margin: 4px 0 0;
    font-size: 13.5px;
    color: var(--ink-muted);
  }
}

.cycle-facts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin: 14px 0;
  border-top: 1px solid var(--line);
  border-left: 1px solid var(--line);

  div {
    padding: 9px 12px;
    border-right: 1px solid var(--line);
    border-bottom: 1px solid var(--line);
  }

  dt {
    font-size: 13.5px;
    color: var(--ink-muted);
  }

  dd {
    margin: 3px 0 0;
    font-size: 16px;
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.chart-caption {
  display: flex;
  gap: 10px;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 6px;

  span {
    font-size: 13.5px;
    font-weight: 600;
    color: var(--ink-strong);
  }

  small {
    font-size: 11px;
    color: var(--ink-faint);
  }
}

.cycle-chart {
  width: 100%;
  height: 260px;
}

.deadline-block {
  margin-top: 18px;
}

.deadline-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.deadline-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  background: var(--surface-sunken);
  border-left: 3px solid var(--brand-600);

  span {
    font-size: 13px;
    color: var(--ink-muted);
  }

  strong {
    font-size: 18px;
    color: var(--ink-strong);
  }

  small {
    font-size: 11px;
    color: var(--ink-faint);
  }
}

.peak-note {
  margin: 14px 0 0;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-muted);
}

.detail-empty {
  padding: 60px 0;
  font-size: 13.5px;
  color: var(--ink-faint);
  text-align: center;
}

@media (width <= 1180px) {
  .cycle-layout {
    flex-direction: column;
  }

  .list-panel {
    width: 100%;
  }

  .market-list {
    max-height: 300px;
  }
}
</style>
