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
import type { ECharts } from "echarts/core";
import {
  bilingualMarketKeyword,
  suggestProductMarkets,
  automaticMarketCandidate
} from "../market-keywords";
import {
  fetchMarketDetail,
  fetchMarketOverview,
  fetchProductMarketMatch,
  type MarketDetail,
  type MarketRow,
  type ProductMarketMatch
} from "@/api/market-cycle";

const props = defineProps<{
  shop?: string;
  asin?: string;
  localSku?: string;
  productTitle?: string;
  listingTitle?: string;
  trafficWords?: string[];
}>();

const SITE_MAP: Record<string, string> = {
  UK: "GB",
  GB: "GB",
  DE: "DE",
  FR: "FR",
  ES: "ES",
  IT: "IT",
  US: "US",
  CA: "CA",
  AU: "AU"
};

const site = computed(() => {
  const raw = String(props.shop || "")
    .trim()
    .toUpperCase();
  const suffix = raw.split("-").pop() || raw;
  return SITE_MAP[suffix] || suffix;
});
const loading = ref(false);
const error = ref("");
const markets = ref<MarketRow[]>([]);
const match = ref<ProductMarketMatch | null>(null);
const selectedKey = ref("");
const detail = ref<MarketDetail | null>(null);
const manuallySelected = ref(false);
let loadSequence = 0;
let detailSequence = 0;
const candidates = computed(() =>
  suggestProductMarkets(
    markets.value,
    site.value,
    [props.productTitle || "", props.listingTitle || ""],
    props.trafficWords || []
  )
);
const selectedCandidate = computed(() =>
  candidates.value.find(c => `${c.site}|${c.keyword}` === selectedKey.value)
);
function chooseMarket(key: string) {
  manuallySelected.value = true;
  selectedKey.value = key;
}
function selectSuggestion() {
  if (manuallySelected.value || selectedKey.value || match.value?.mapping)
    return;
  const candidate = automaticMarketCandidate(candidates.value);
  if (candidate) selectedKey.value = `${candidate.site}|${candidate.keyword}`;
}
watch(candidates, selectSuggestion);

const chartEl = ref<HTMLDivElement | null>(null);
let chart: ECharts | null = null;
let resizeObserver: ResizeObserver | null = null;
let themeObserver: MutationObserver | null = null;

const siteMarkets = computed(() =>
  markets.value.filter(row => !site.value || row.site === site.value)
);
const selectedMarket = computed(() =>
  markets.value.find(row => `${row.site}|${row.keyword}` === selectedKey.value)
);
const overviewFacts = computed(() => {
  const values = detail.value?.overview || {};
  return [
    ["样本商品", values["样本商品数"] ? `${values["样本商品数"]} 个` : "—"],
    ["月均销量", values["月均销量"] ? `${values["月均销量"]} 件` : "—"],
    ["平均价格", values["平均价格(£)"] ? `GBP ${values["平均价格(£)"]}` : "—"],
    ["平均星级", values["平均星级"] ? `${values["平均星级"]} / 5` : "—"]
  ];
});
const competitors = computed(() =>
  (detail.value?.competitors?.rows || []).slice(0, 10)
);

function cssVar(name: string, fallback: string) {
  if (typeof window === "undefined") return fallback;
  return (
    getComputedStyle(document.documentElement).getPropertyValue(name).trim() ||
    fallback
  );
}

function chartOption() {
  const data = detail.value;
  if (!data) return {};
  const months = Array.from(
    new Set([
      ...data.traffic.series.map(point => point.month),
      ...data.sales.series.map(point => point.month)
    ])
  ).sort();
  const traffic = new Map(
    data.traffic.series.map(point => [point.month, point.value])
  );
  const sales = new Map(
    data.sales.series.map(point => [point.month, point.value])
  );
  const brand = cssVar("--brand-600", "#024EBA");
  const unitsColor = cssVar("--bi-units", "#10b981");
  const line = cssVar("--line", "#e8eaf0");
  const ink = cssVar("--ink-muted", "#667085");
  const surface = cssVar("--surface-panel", "#fff");
  return {
    animationDuration: 300,
    grid: { top: 36, right: 58, bottom: 58, left: 60 },
    legend: { top: 2, textStyle: { color: ink, fontSize: 12 } },
    tooltip: { trigger: "axis", backgroundColor: surface, borderColor: line },
    dataZoom: [{ type: "inside" }, { type: "slider", height: 18, bottom: 8 }],
    xAxis: {
      type: "category",
      data: months,
      axisLabel: { color: ink, fontSize: 11 },
      axisLine: { lineStyle: { color: line } }
    },
    yAxis: [
      {
        type: "value",
        name: "搜索量",
        axisLabel: { color: ink },
        splitLine: { lineStyle: { color: line, type: "dashed" } }
      },
      {
        type: "value",
        name: "行业销量",
        axisLabel: { color: ink },
        splitLine: { show: false }
      }
    ],
    series: [
      {
        name: "搜索量",
        type: "bar",
        data: months.map(month => traffic.get(month) ?? null),
        itemStyle: { color: brand },
        barMaxWidth: 18
      },
      {
        name: "行业销量",
        type: "line",
        yAxisIndex: 1,
        smooth: 0.25,
        showSymbol: false,
        data: months.map(month => sales.get(month) ?? null),
        lineStyle: { color: unitsColor, width: 2 },
        itemStyle: { color: unitsColor }
      }
    ]
  };
}

function renderChart() {
  if (!chart || !detail.value) return;
  chart.setOption(chartOption(), { notMerge: true });
}

function ensureChart() {
  if (chart || !chartEl.value) return;
  chart = echarts.init(chartEl.value);
  resizeObserver = new ResizeObserver(() => chart?.resize());
  resizeObserver.observe(chartEl.value);
  themeObserver = new MutationObserver(renderChart);
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class"]
  });
}

function destroyChart() {
  resizeObserver?.disconnect();
  themeObserver?.disconnect();
  resizeObserver = null;
  themeObserver = null;
  chart?.dispose();
  chart = null;
}

async function loadDetail() {
  const request = ++detailSequence;
  const market = selectedMarket.value;
  error.value = "";
  destroyChart();
  detail.value = null;
  if (!market) return;
  try {
    const result = await fetchMarketDetail(market.site, market.keyword);
    if (request !== detailSequence) return;
    detail.value = result;
    await nextTick();
    if (request !== detailSequence) return;
    ensureChart();
    renderChart();
  } catch {
    if (request === detailSequence) error.value = "市场文件解析失败";
  }
}

async function load() {
  const request = ++loadSequence;
  ++detailSequence;
  manuallySelected.value = false;
  match.value = null;
  markets.value = [];
  destroyChart();
  loading.value = true;
  error.value = "";
  selectedKey.value = "";
  detail.value = null;
  try {
    const [overview, matched] = await Promise.all([
      fetchMarketOverview(),
      fetchProductMarketMatch({
        site: site.value || "GB",
        asin: props.asin,
        localSku: props.localSku
      })
    ]);
    if (request !== loadSequence) return;
    markets.value = overview.rows || [];
    if (!overview.available || !markets.value.length) {
      error.value =
        "服务器未读取到市场文件，请联系管理员检查共享目录挂载和读取权限。";
      return;
    }
    match.value = matched;
    const keyword = matched.marketExists ? matched.mapping?.keyword : "";
    const mapped = markets.value.find(
      row =>
        row.site === site.value &&
        row.keyword.toLowerCase() === keyword?.toLowerCase()
    );
    if (mapped) selectedKey.value = `${mapped.site}|${mapped.keyword}`;
    else selectSuggestion();
  } catch {
    if (request !== loadSequence) return;
    error.value = "卖家精灵文件数据读取失败";
    markets.value = [];
    match.value = null;
  } finally {
    if (request === loadSequence) loading.value = false;
  }
}

watch(selectedKey, loadDetail);
watch(() => [props.shop, props.asin, props.localSku], load);

onMounted(async () => {
  await load();
});

onBeforeUnmount(() => {
  ++loadSequence;
  ++detailSequence;
  destroyChart();
});
</script>

<template>
  <section class="market-data-panel">
    <header class="market-head">
      <div>
        <h4>卖家精灵市场数据</h4>
      </div>
      <span class="source-tag">FILE · XLSX</span>
    </header>

    <div class="market-toolbar">
      <label for="market-file-select">市场词</label>
      <select
        id="market-file-select"
        :value="selectedKey"
        :disabled="loading || !siteMarkets.length"
        @change="chooseMarket(($event.target as HTMLSelectElement).value)"
      >
        <option value="">
          {{
            loading
              ? "正在读取市场文件…"
              : !markets.length
                ? "暂无可用市场文件"
                : !siteMarkets.length
                  ? "当前站点暂无市场文件"
                  : "请选择已有市场文件"
          }}
        </option>
        <option
          v-for="item in siteMarkets"
          :key="`${item.site}|${item.keyword}`"
          :value="`${item.site}|${item.keyword}`"
        >
          {{ bilingualMarketKeyword(item.keyword) }} · {{ item.siteLabel }}
        </option>
      </select>
      <button type="button" :disabled="loading" @click="load">
        {{ loading ? "读取中…" : "刷新文件" }}
      </button>
    </div>

    <p
      v-if="
        match?.mapping &&
        match.marketExists &&
        selectedKey === `${site}|${match.mapping.keyword}`
      "
      class="mapping-note matched"
    >
      已按
      {{ match.matchedBy === "asin" ? "ASIN" : "本地 SKU" }} 映射打开市场数据。
    </p>
    <p v-else-if="selectedCandidate" class="mapping-note">
      {{ manuallySelected ? "候选预览" : "推测关联 · 自动预览" }}：{{
        selectedCandidate.reason
      }}。请核对产品用途，尚未写入正式映射。
    </p>
    <p v-else-if="selectedKey" class="mapping-note">
      手动市场预览，尚未确认产品关联。
    </p>
    <div v-if="candidates.length && !match?.mapping" class="market-toolbar">
      <span>相关市场候选</span>
      <button
        v-for="candidate in candidates.slice(0, 6)"
        :key="candidate.keyword"
        type="button"
        :title="candidate.reason"
        @click="chooseMarket(`${candidate.site}|${candidate.keyword}`)"
      >
        {{ bilingualMarketKeyword(candidate.keyword) }}
      </button>
    </div>

    <div v-if="error" class="market-empty">{{ error }}</div>
    <div v-else-if="loading && !detail" class="market-empty">
      正在读取市场文件…
    </div>
    <div v-else-if="!siteMarkets.length" class="market-empty">
      当前站点 {{ site }} 暂无市场文件。已读取
      {{ markets.length }} 个文件，覆盖站点：{{
        [...new Set(markets.map(item => item.siteLabel || item.site))].join(
          "、"
        )
      }}。请补充当前站点文件后刷新。
    </div>
    <div v-else-if="!detail" class="market-empty">
      {{
        candidates.length
          ? "存在多个或待核对候选，请点击市场词查看。"
          : "现有同站点市场文件中未找到足够明确的关联，可手动选择预览。"
      }}
    </div>
    <template v-else>
      <div class="source-line">
        <strong>{{ bilingualMarketKeyword(detail.keyword) }}</strong>
        <span>{{ detail.source?.fileName }}</span>
        <time>{{ detail.source?.updatedAt || "时间未返回" }}</time>
      </div>

      <dl class="market-facts">
        <div v-for="fact in overviewFacts" :key="fact[0]">
          <dt>{{ fact[0] }}</dt>
          <dd>{{ fact[1] }}</dd>
        </div>
      </dl>

      <div class="coverage-row">
        <span>本文件已接入：概况、搜索趋势、销售趋势、竞品、10 类分布</span>
        <span class="pending"
          >待后续文件：ABA 排名、Google Trends、PPC 竞价</span
        >
      </div>

      <div class="chart-block">
        <header>
          <strong>搜索量与行业销量趋势</strong>
          <span>原始月度值 · 可缩放时间范围</span>
        </header>
        <div ref="chartEl" class="market-chart" />
      </div>

      <div v-if="competitors.length" class="competitor-block">
        <header>
          <strong>头部商品样本</strong>
          <span>卖家精灵导出前 {{ competitors.length }} 条</span>
        </header>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>排名</th>
                <th>ASIN / 标题</th>
                <th>配送</th>
                <th>月销量</th>
                <th>价格</th>
                <th>星级</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in competitors" :key="String(item.ASIN)">
                <td>{{ item["排名"] }}</td>
                <td>
                  <b>{{ item["ASIN"] }}</b>
                  <span>{{ item["商品标题"] }}</span>
                </td>
                <td>{{ item["配送方式"] || "—" }}</td>
                <td>{{ item["月销量"] ?? "—" }}</td>
                <td>
                  {{ item["价格(£)"] != null ? `GBP ${item["价格(£)"]}` : "—" }}
                </td>
                <td>{{ item["星级"] ?? "—" }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </template>
    <details class="market-explanation">
      <summary>数据说明</summary>
      <p>
        优先采用 ASIN/本地 SKU 的人工映射；未映射时，按同站点产品名称、已读取的
        Listing
        标题及反查流量词匹配内部市场词。唯一强候选自动预览，多个候选不替运营决定；相似不代表正式归属，也不代表该产品具有市场文件中的销量或搜索量。
      </p>
      <p>{{ match?.note }} {{ match?.file }}</p>
      <p>
        只读内部文件，不发起外部 AI
        或付费查询；文件缓存15分钟。缺少对应市场文件时不会生成虚拟数据。
      </p>
    </details>
  </section>
</template>

<style scoped lang="scss">
.market-explanation {
  margin-top: 16px;
  border-top: 1px solid var(--line);
  padding-top: 12px;
  font-size: var(--text-base);
}
.market-explanation summary {
  cursor: pointer;
}
.market-explanation p {
  line-height: 1.65;
}

.market-data-panel {
  min-height: 360px;
  color: var(--ink-body);
}

.market-head,
.market-toolbar,
.source-line,
.chart-block header,
.competitor-block header {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.market-head {
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);

  h4 {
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

.source-tag {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--brand-ink);
}

.market-toolbar {
  justify-content: flex-start;
  padding: 12px 0;

  label {
    font-size: 13.5px;
    color: var(--ink-muted);
  }

  select {
    min-width: 280px;
    max-width: 100%;
    min-height: 34px;
    padding: 5px 10px;
    font: inherit;
    font-size: 13.5px;
    color: var(--ink-strong);
    background: var(--surface-panel);
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }

  button {
    min-height: 34px;
    padding: 5px 12px;
    font: inherit;
    font-size: 13.5px;
    color: var(--brand-ink);
    cursor: pointer;
    background: transparent;
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }
}

.mapping-note {
  display: grid;
  grid-template-columns: auto 1fr auto;
  gap: 10px;
  padding: 10px 12px;
  font-size: 13.5px;
  background: color-mix(in srgb, var(--warning) 9%, transparent);
  border-left: 3px solid var(--warning);

  strong {
    color: var(--ink-strong);
  }

  span {
    color: var(--ink-body);
  }

  small {
    font: 11px var(--font-mono);
    color: var(--ink-faint);
  }

  &.matched {
    background: color-mix(in srgb, var(--success) 8%, transparent);
    border-color: var(--success);
  }
}

.market-empty {
  padding: 64px 20px;
  font-size: 14px;
  color: var(--ink-muted);
  text-align: center;
}

.source-line {
  justify-content: flex-start;
  padding: 14px 0 8px;
  font-size: 13.5px;

  strong {
    font-size: 16px;
    color: var(--ink-strong);
  }

  span {
    color: var(--ink-muted);
  }

  time {
    margin-left: auto;
    font: 11px var(--font-mono);
    color: var(--ink-faint);
  }
}

.market-facts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin: 0;
  border-top: 1px solid var(--line);
  border-left: 1px solid var(--line);

  div {
    padding: 10px 12px;
    border-right: 1px solid var(--line);
    border-bottom: 1px solid var(--line);
  }

  dt {
    font-size: 13.5px;
    color: var(--ink-muted);
  }

  dd {
    margin: 4px 0 0;
    font: 600 17px var(--font-mono);
    color: var(--ink-strong);
  }
}

.coverage-row {
  display: flex;
  gap: 16px;
  justify-content: space-between;
  padding: 9px 12px;
  margin-top: 12px;
  font-size: 13.5px;
  background: var(--surface-sunken);
  border-left: 3px solid var(--line-strong);

  .pending {
    color: var(--ink-muted);
  }
}

.chart-block,
.competitor-block {
  margin-top: 18px;
}

.chart-block header,
.competitor-block header {
  margin-bottom: 6px;

  strong {
    font-size: 14px;
    color: var(--ink-strong);
  }

  span {
    font-size: 11px;
    color: var(--ink-faint);
  }
}

.market-chart {
  width: 100%;
  height: 310px;
}

.table-wrap {
  overflow-x: auto;
  border: 1px solid var(--line);
}

table {
  width: 100%;
  min-width: 820px;
  font-size: 13.5px;
  border-collapse: collapse;
}

th,
td {
  padding: 8px 10px;
  text-align: left;
  border-bottom: 1px solid var(--line);
}

th {
  font-weight: 500;
  color: var(--ink-muted);
  background: var(--surface-sunken);
}

td {
  color: var(--ink-body);
}

td:nth-child(n + 3) {
  font-family: var(--font-mono);
  white-space: nowrap;
}

td b,
td span {
  display: block;
}

td b {
  font: 12px var(--font-mono);
  color: var(--brand-ink);
}

td span {
  max-width: 560px;
  margin-top: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  color: var(--ink-muted);
  white-space: nowrap;
}

@media (width <= 1000px) {
  .market-facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .coverage-row {
    flex-direction: column;
    gap: 4px;
  }
}
</style>
