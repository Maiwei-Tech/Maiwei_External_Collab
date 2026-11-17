<script setup lang="ts">
/**
 * 清退平台 BI —— eMAG / Temu / SHEIN 三个平台的周销量 + 平台仓 / 本地仓库存,逐周留档。
 *
 * 页面只读 `/api/clearance-bi/weekly`(门户库 clearance_platform_weekly 表);
 * 表由 portal-scheduler 每周一 08:00 采集,页面刷新就是最新一周。
 *
 * ★ 视觉跟「亚马逊运营」组的 legacy 看板走(靛蓝顶栏 + 白卡 + 彩色大数字),不是门户极简风 ——
 *   见 STYLE.md §0.3 的豁免条款。它是原生 Vue 页(不是 iframe),所以暗色下要跟随门户主题:
 *   局部 token 在 `html.dark` 重定义,顶栏保持靛蓝(它是这组看板的身份色,不跟随明暗)。
 * ★ 图表三件套照 warehouse-bi:主题 MutationObserver + ResizeObserver + onUnmounted dispose。
 */
import { computed, nextTick, onMounted, onUnmounted, ref } from "vue";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import { weeklyTotal } from "./weekly-total";
import { salesCoverage } from "./sales-coverage";
import {
  getClearanceWeekly,
  type ClearancePlatform,
  type ClearancePlatformSeries,
  type ClearanceWeekRow,
  type ClearanceWeeklyResponse,
  type WeekStatus
} from "@/api/clearance-bi";

defineOptions({ name: "ClearanceBi" });

const WEEK_OPTIONS = [8, 12, 26, 52] as const;
type WeekWindow = (typeof WEEK_OPTIONS)[number];

type PlatformFilter = ClearancePlatform | "all";
const PLATFORM_FILTERS: Array<{ value: PlatformFilter; label: string }> = [
  { value: "all", label: "全部" },
  { value: "emag", label: "eMAG" },
  { value: "temu", label: "Temu" },
  { value: "shein", label: "SHEIN" }
];

const loading = ref(true);
const firstLoad = ref(true);
const refreshing = ref(false);
const weeksWindow = ref<WeekWindow>(12);
const platformFilter = ref<PlatformFilter>("all");
const data = ref<ClearanceWeeklyResponse | null>(null);
const loadError = ref("");
const loadedWeeks = ref<WeekWindow>(12);
let requestSequence = 0;

const salesChartEl = ref<HTMLDivElement | null>(null);
const stockChartEl = ref<HTMLDivElement | null>(null);
let salesChart: ECharts | null = null;
let stockChart: ECharts | null = null;
let resizeOb: ResizeObserver | null = null;
let themeOb: MutationObserver | null = null;

const platforms = computed<ClearancePlatformSeries[]>(
  () => data.value?.platforms || []
);
const hasData = computed(() => (data.value?.weeks.length || 0) > 0);
const weekAxis = computed(() => data.value?.weeks || []);

/** 当前筛选命中的平台(全部 = 三个) */
const activePlatforms = computed(() =>
  platformFilter.value === "all"
    ? platforms.value
    : platforms.value.filter(p => p.platform === platformFilter.value)
);

const fetchData = async (silent = false) => {
  const sequence = ++requestSequence;
  const requestedWeeks = weeksWindow.value;
  try {
    if (!silent) loading.value = true;
    refreshing.value = true;
    const response = await getClearanceWeekly(requestedWeeks);
    if (sequence !== requestSequence) return;
    data.value = response;
    loadedWeeks.value = requestedWeeks;
    loadError.value = "";
    await nextTick();
    renderCharts();
  } catch {
    if (sequence !== requestSequence) return;
    loadError.value = "清退平台数据读取失败，请重试。";
  } finally {
    if (sequence === requestSequence) {
      loading.value = false;
      firstLoad.value = false;
      refreshing.value = false;
    }
  }
};

const selectWindow = (n: WeekWindow) => {
  if (weeksWindow.value === n) return;
  weeksWindow.value = n;
  fetchData(true);
};

const selectPlatform = (v: PlatformFilter) => {
  if (platformFilter.value === v) return;
  platformFilter.value = v;
  nextTick(renderCharts);
};

// ─ 格式化 ─
const nf = new Intl.NumberFormat("zh-CN");
const fmt = (v: number | null | undefined) =>
  v === null || v === undefined ? "—" : nf.format(v);
const shortDate = (iso: string | null | undefined) =>
  iso ? iso.slice(5).replace("-", "/") : "—";
const weekLabel = (row: { week_start: string; week_end: string } | null) =>
  row ? `${shortDate(row.week_start)} ~ ${shortDate(row.week_end)}` : "—";
const salesPeriodText = (row: ClearanceWeekRow) =>
  `数据统计区间 ${weekLabel(row)}`;
const consumptionText = (value: number | null | undefined) => {
  if (value === null || value === undefined) return "—";
  return value < 0
    ? `库存增加 ${nf.format(Math.abs(value))}`
    : nf.format(value);
};
const collectedText = computed(() => {
  const iso = data.value?.last_collected_at;
  if (!iso) return "";
  return iso.replace("T", " ").slice(0, 16);
});
const latestWeekText = computed(() => {
  const w = data.value?.latest_week;
  if (!w) return "";
  const row = platforms.value
    .flatMap(p => p.weeks)
    .find(r => r.week_start === w.week_start);
  return row ? weekLabel(row) : shortDate(w.week_start);
});

const STATUS_TEXT: Record<WeekStatus, string> = {
  ok: "采集成功",
  partial: "有缺项",
  failed: "未采到"
};

const coverageWarning = computed(() =>
  activePlatforms.value
    .filter(p => p.latest && salesCoverage(p.platform, p.latest).incomplete)
    .map(p => `${p.label}：${salesCoverage(p.platform, p.latest!).text}`)
    .join("；")
);

// ─ 顶部 KPI:按当前筛选把命中平台的最新周加总 ─
/** 把一组数相加;**全是 null 才返回 null**,有一个是数就按有效值加(缺的算 0 会低估,故同时给出缺项数) */
function sumOrNull(values: Array<number | null | undefined>) {
  const nums = values.filter((v): v is number => typeof v === "number");
  return nums.length ? nums.reduce((a, b) => a + b, 0) : null;
}
function missingCount(values: Array<number | null | undefined>) {
  return values.filter(v => typeof v !== "number").length;
}

interface KpiBundle {
  sales: number | null;
  salesMissing: number;
  salesPrev: number | null;
  platformStock: number | null;
  localStock: number | null;
  totalStock: number | null;
  consumption: number | null;
}

const kpi = computed<KpiBundle>(() => {
  const latest = activePlatforms.value
    .map(p => p.latest)
    .filter(Boolean) as ClearanceWeekRow[];
  // 上一周(用于销量环比):每个平台自己倒数第二条
  const prev = activePlatforms.value
    .map(p => (p.weeks.length >= 2 ? p.weeks[p.weeks.length - 2] : null))
    .filter(Boolean) as ClearanceWeekRow[];

  const sales = sumOrNull(latest.map(r => r.sales_qty));
  const platformStock = sumOrNull(latest.map(r => r.platform_stock));
  const localStock = sumOrNull(latest.map(r => r.local_stock));
  const totalStock =
    platformStock === null && localStock === null
      ? null
      : (platformStock ?? 0) + (localStock ?? 0);
  const consumption = sumOrNull(latest.map(r => r.consumption));

  return {
    sales,
    salesMissing: missingCount(latest.map(r => r.sales_qty)),
    salesPrev: sumOrNull(prev.map(r => r.sales_qty)),
    platformStock,
    localStock,
    totalStock,
    consumption
  };
});

/** 销量环比:本周 vs 上周,两边都有数才给 */
const salesGrowth = computed(() => {
  const { sales, salesPrev } = kpi.value;
  if (sales === null || salesPrev === null || salesPrev === 0) return null;
  return ((sales - salesPrev) / salesPrev) * 100;
});
const growthText = (pct: number | null) =>
  pct === null ? "" : `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}% 环比`;

const inventoryChangeHint = computed(() => {
  const value = kpi.value.consumption;
  if (value === null) return "缺少相邻两周库存数据";
  if (value === 0) return "库存总量与上周持平";
  return value > 0
    ? "库存较上周净减少（已计入补货等变动）"
    : "库存较上周净增加（已计入补货等变动）";
});

// ─ 逐周表:按周倒序、平台固定顺序 ─
interface TableRow extends ClearanceWeekRow {
  platform: ClearancePlatform;
  label: string;
}
const PLATFORM_ORDER: Record<ClearancePlatform, number> = {
  emag: 0,
  temu: 1,
  shein: 2
};
const tableRows = computed<TableRow[]>(() => {
  const rows: TableRow[] = [];
  for (const p of activePlatforms.value) {
    for (const w of p.weeks)
      rows.push({ ...w, platform: p.platform, label: p.label });
  }
  return rows.sort(
    (a, b) =>
      b.week_start.localeCompare(a.week_start) ||
      PLATFORM_ORDER[a.platform] - PLATFORM_ORDER[b.platform]
  );
});
const rowTitle = (row: TableRow) =>
  [row.platform_stock_note, row.local_stock_note, row.error]
    .filter(Boolean)
    .join("\n");

// ─ 图表 ─
const cssVar = (name: string, fallback: string) => {
  if (typeof window === "undefined") return fallback;
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
  return value || fallback;
};
const isDark = () =>
  typeof document !== "undefined" &&
  document.documentElement.classList.contains("dark");

/** 平台系列色 —— 沿用「多平台」页的习惯:Temu 蓝 / SHEIN 紫,eMAG 取本组顶栏的靛蓝 */
const SERIES_COLOR: Record<ClearancePlatform, string> = {
  emag: "#4338ca",
  temu: "#3b82f6",
  shein: "#a855f7"
};

const chartTheme = () => ({
  ink: isDark() ? cssVar("--ink-strong", "#e8eaee") : "#1f2937",
  inkSub: isDark() ? cssVar("--ink-muted", "#9aa1ad") : "#6b7280",
  line: isDark() ? cssVar("--line", "#2c313a") : "#e5e7eb",
  surface: isDark() ? cssVar("--surface-panel", "#1b1f26") : "#ffffff"
});

const trendSeries = (pick: (row: ClearanceWeekRow) => number | null) => {
  const weeks = weekAxis.value;
  const series = activePlatforms.value.map(p => {
    const rows = new Map(p.weeks.map(row => [row.week_start, pick(row)]));
    return {
      label: p.label,
      color: SERIES_COLOR[p.platform],
      values: weeks.map(week => rows.get(week.week_start) ?? null),
      total: false
    };
  });
  if (platformFilter.value === "all") {
    series.push({
      label: "三平台合计",
      color: cssVar("--warning", "#e8a93b"),
      values: weeklyTotal(platforms.value, weeks, pick),
      total: true
    });
  }
  return series;
};

const lineOption = (
  pick: (row: ClearanceWeekRow) => number | null,
  unit: string
) => {
  const t = chartTheme();
  // 快照:formatter 是渲染后才跑的回调,跟 data 取同一份才不会错位
  const weeks = weekAxis.value;
  // 横轴一格是一整周,写法跟 tooltip 标题一致(`09/07 ~ 09/13`)。
  // 周数多了标签会挤,交给 ECharts 默认的 interval:"auto" 跳着显示,不缩写、不旋转。
  const axis = weeks.map(weekLabel);
  return {
    backgroundColor: "transparent",
    grid: { top: 40, right: 24, bottom: 28, left: 52, containLabel: true },
    legend: {
      top: 4,
      left: "center",
      icon: "roundRect",
      itemWidth: 14,
      itemHeight: 8,
      itemGap: 20,
      textStyle: { color: t.inkSub, fontSize: 13 }
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: t.surface,
      borderColor: t.line,
      borderWidth: 1,
      padding: [10, 14],
      textStyle: { color: t.ink, fontSize: 13 },
      axisPointer: {
        type: "line",
        lineStyle: { color: t.line, type: "dashed" }
      },
      // 标题写整周的起止日:X 轴刻度为省地方缩过,这里空间够,写全免得被当成某一天
      formatter: (params: any[]) => {
        const w = weeks[params[0]?.dataIndex ?? -1];
        const title = w ? weekLabel(w) : "";
        const rows = params
          .map(
            p =>
              `<div style="display:flex;justify-content:space-between;gap:20px;line-height:1.7">` +
              `<span>${p.marker}${p.seriesName}</span>` +
              `<b>${p.value === null || p.value === undefined ? "—" : `${nf.format(p.value)} ${unit}`}</b>` +
              `</div>`
          )
          .join("");
        return `<div style="font-weight:600;margin-bottom:4px">${title}</div>${rows}`;
      },
      extraCssText: "border-radius:8px; box-shadow:0 4px 12px rgba(0,0,0,0.1);"
    },
    xAxis: {
      type: "category",
      data: axis,
      boundaryGap: false,
      axisLine: { lineStyle: { color: t.line } },
      // 每个分类就是一整周:刻度和竖向分隔线让相邻周的线段边界可见。
      axisTick: {
        show: true,
        alignWithLabel: true,
        length: 5,
        lineStyle: { color: t.line }
      },
      splitLine: {
        show: true,
        lineStyle: { color: t.line, type: "dashed", width: 1 }
      },
      axisLabel: { color: t.inkSub, fontSize: 12.5 }
    },
    yAxis: {
      type: "value",
      name: unit,
      minInterval: 1,
      nameTextStyle: { color: t.inkSub, fontSize: 12.5 },
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: t.inkSub, fontSize: 12.5 },
      splitLine: { lineStyle: { color: t.line, type: "dashed" } }
    },
    series: trendSeries(pick).map(p => ({
      name: p.label,
      type: "line",
      data: p.values,
      connectNulls: false,
      smooth: false,
      showSymbol: true,
      showAllSymbol: true,
      symbol: "circle",
      symbolSize: 9,
      lineStyle: { color: p.color, width: p.total ? 3.5 : 2.5 },
      itemStyle: { color: p.color },
      // 只看一个平台时给条面积渐变。**用 8 位 hex 不用 color-mix**:
      // 图表是 canvas 画的,颜色字符串走 Canvas2D 解析,CSS 的 color-mix() 在这里不可靠。
      areaStyle:
        platformFilter.value !== "all"
          ? {
              color: {
                type: "linear",
                x: 0,
                y: 0,
                x2: 0,
                y2: 1,
                colorStops: [
                  { offset: 0, color: `${p.color}45` },
                  { offset: 1, color: `${p.color}05` }
                ]
              }
            }
          : undefined
    }))
  };
};

/** 分割圆点只标记两周之间的线段中点,不向周数据中插入虚构的数值。 */
const renderWeekDividers = (
  chart: ECharts | null,
  pick: (row: ClearanceWeekRow) => number | null
) => {
  if (!chart) return;
  const weeks = weekAxis.value;
  chart.setOption({
    series: trendSeries(pick).map((p, seriesIndex) => {
      return {
        name: p.label,
        markPoint: {
          symbol: "circle",
          symbolSize: 12,
          label: { show: false },
          itemStyle: {
            color: p.color,
            borderColor: chartTheme().surface,
            borderWidth: 2
          },
          tooltip: { trigger: "item", formatter: (params: any) => params.name },
          data: weeks.slice(1).flatMap((week, index) => {
            const left = weeks[index];
            const right = week;
            const a = p.values[index];
            const b = p.values[index + 1];
            if (a === null || b === null) return [];
            const from = chart.convertToPixel({ seriesIndex }, [index, a]);
            const to = chart.convertToPixel({ seriesIndex }, [index + 1, b]);
            return [
              {
                x: (from[0] + to[0]) / 2,
                y: (from[1] + to[1]) / 2,
                name: `${p.label}<br>${weekLabel(left)}：${fmt(a)} 件<br>${weekLabel(right)}：${fmt(b)} 件`
              }
            ];
          })
        }
      };
    })
  });
};

const renderCharts = () => {
  if (!hasData.value) return;
  if (salesChartEl.value && !salesChart) {
    salesChart = echarts.init(salesChartEl.value);
    salesChart.on("legendselectchanged", () =>
      renderWeekDividers(salesChart, r => r.sales_qty)
    );
  }
  if (stockChartEl.value && !stockChart) {
    stockChart = echarts.init(stockChartEl.value);
    stockChart.on("legendselectchanged", () =>
      renderWeekDividers(stockChart, r => r.total_stock)
    );
  }
  salesChart?.setOption(
    lineOption(r => r.sales_qty, "件"),
    { notMerge: true }
  );
  stockChart?.setOption(
    lineOption(r => r.total_stock, "件"),
    {
      notMerge: true
    }
  );
  renderWeekDividers(salesChart, r => r.sales_qty);
  renderWeekDividers(stockChart, r => r.total_stock);

  if (typeof ResizeObserver !== "undefined" && !resizeOb) {
    resizeOb = new ResizeObserver(() => {
      salesChart?.resize();
      stockChart?.resize();
      renderWeekDividers(salesChart, r => r.sales_qty);
      renderWeekDividers(stockChart, r => r.total_stock);
    });
    if (salesChartEl.value) resizeOb.observe(salesChartEl.value);
    if (stockChartEl.value) resizeOb.observe(stockChartEl.value);
  }
};

const initThemeObserver = () => {
  if (themeOb) return;
  themeOb = new MutationObserver(mutations => {
    if (mutations.some(m => m.attributeName === "class")) renderCharts();
  });
  themeOb.observe(document.documentElement, { attributes: true });
};

onMounted(() => {
  initThemeObserver();
  fetchData();
});

onUnmounted(() => {
  requestSequence++;
  resizeOb?.disconnect();
  themeOb?.disconnect();
  salesChart?.dispose();
  stockChart?.dispose();
  resizeOb = null;
  themeOb = null;
  salesChart = null;
  stockChart = null;
});
</script>

<template>
  <div
    v-loading="loading"
    class="clearance-page"
    element-loading-text="正在加载清退平台数据…"
  >
    <!-- 靛蓝顶栏:本组看板的身份条 -->
    <header class="cl-header">
      <h1 class="cl-title">清退平台数据看板</h1>
      <div class="cl-controls">
        <div class="cl-switch" role="group" aria-label="平台筛选">
          <button
            v-for="f in PLATFORM_FILTERS"
            :key="f.value"
            type="button"
            class="cl-btn"
            :class="{ active: platformFilter === f.value }"
            @click="selectPlatform(f.value)"
          >
            {{ f.label }}
          </button>
        </div>

        <span v-if="latestWeekText" class="cl-week"
          >最近一周 {{ latestWeekText }}</span
        >

        <select
          class="cl-select"
          :value="weeksWindow"
          aria-label="查看最近几周"
          @change="
            selectWindow(
              Number(($event.target as HTMLSelectElement).value) as WeekWindow
            )
          "
        >
          <option v-for="n in WEEK_OPTIONS" :key="n" :value="n">
            近 {{ n }} 周
          </option>
        </select>

        <button
          type="button"
          class="cl-refresh"
          :disabled="refreshing"
          @click="fetchData(true)"
        >
          {{ refreshing && !firstLoad ? "刷新中…" : "刷新数据" }}
        </button>
      </div>
    </header>

    <div class="cl-body">
      <div v-if="loadError" class="cl-error" role="alert">
        {{ loadError }}
        <template v-if="data"
          >下面保留上次已加载的近 {{ loadedWeeks }} 周结果。</template
        >
      </div>
      <div v-if="coverageWarning" class="cl-error" role="status">
        {{
          coverageWarning
        }}。采集成功不代表销售日期齐全，未覆盖日期不按零补齐。
      </div>
      <div v-if="!loading && !loadError && !hasData" class="cl-card cl-empty">
        <div class="cl-empty-title">还没有周记录</div>
        <div class="cl-empty-sub">
          每周一 08:00 自动采集上一周;管理员可在「系统 →
          定时任务」手动执行一次。
        </div>
      </div>

      <template v-else-if="hasData">
        <!-- KPI 三卡 -->
        <div class="cl-grid-kpi">
          <div class="cl-card">
            <h3 class="cl-card-title">最近一周销量（件）</h3>
            <div class="cl-metric-row">
              <span class="cl-metric text-orange">{{ fmt(kpi.sales) }}</span>
              <span
                v-if="salesGrowth !== null"
                class="cl-growth"
                :class="salesGrowth >= 0 ? 'up' : 'down'"
                >{{ growthText(salesGrowth) }}</span
              >
            </div>
            <div class="cl-metric-sub">
              {{
                kpi.salesMissing
                  ? `${kpi.salesMissing} 个平台这周没采到销量`
                  : "三平台合计"
              }}
            </div>
          </div>

          <div class="cl-card">
            <h3 class="cl-card-title">当前库存合计（件）</h3>
            <div class="cl-metric-row">
              <span class="cl-metric text-indigo">{{
                fmt(kpi.totalStock)
              }}</span>
            </div>
            <div class="cl-split">
              <div class="cl-split-cell">
                <span class="cl-split-label">平台仓</span>
                <span class="cl-split-value">{{ fmt(kpi.platformStock) }}</span>
              </div>
              <div class="cl-split-cell">
                <span class="cl-split-label">本地仓</span>
                <span class="cl-split-value">{{ fmt(kpi.localStock) }}</span>
              </div>
            </div>
          </div>

          <div class="cl-card">
            <h3 class="cl-card-title">最近一周库存净变化（件）</h3>
            <div class="cl-metric-row">
              <span
                class="cl-metric"
                :class="
                  kpi.consumption !== null && kpi.consumption < 0
                    ? 'text-amber'
                    : 'text-teal'
                "
                >{{ consumptionText(kpi.consumption) }}</span
              >
            </div>
            <div class="cl-metric-sub">
              {{ inventoryChangeHint }}
            </div>
          </div>
        </div>

        <!-- 各平台最近一周概览 -->
        <div class="cl-card cl-platforms">
          <h3 class="cl-card-title-lg">各平台最近一周概览</h3>
          <div class="cl-platform-grid">
            <section
              v-for="p in platforms"
              :key="p.platform"
              class="cl-platform"
              :class="{ dimmed: !activePlatforms.includes(p) }"
            >
              <div class="cl-platform-head">
                <span
                  class="cl-dot"
                  :style="{ background: SERIES_COLOR[p.platform] }"
                />
                <span class="cl-platform-name">{{ p.label }}</span>
                <span v-if="p.latest" class="cl-tag" :class="p.latest.status">{{
                  STATUS_TEXT[p.latest.status]
                }}</span>
              </div>

              <div v-if="p.latest" class="cl-facts">
                <div class="cl-fact">
                  <span class="cl-fact-label">周销量</span>
                  <span class="cl-fact-value">{{
                    fmt(p.latest.sales_qty)
                  }}</span>
                  <span class="cl-fact-sub">{{
                    salesPeriodText(p.latest)
                  }}</span>
                  <span
                    class="cl-fact-sub"
                    :class="{
                      warn: salesCoverage(p.platform, p.latest).incomplete
                    }"
                  >
                    {{ salesCoverage(p.platform, p.latest).text }}
                  </span>
                </div>
                <div class="cl-fact">
                  <span class="cl-fact-label">平台仓</span>
                  <span class="cl-fact-value">{{
                    fmt(p.latest.platform_stock)
                  }}</span>
                  <span
                    class="cl-fact-sub"
                    :title="p.latest.platform_stock_note || ''"
                    >{{
                      p.latest.stat_date
                        ? `${shortDate(p.latest.stat_date)} 的值`
                        : "—"
                    }}</span
                  >
                </div>
                <div class="cl-fact">
                  <span class="cl-fact-label">本地仓</span>
                  <span class="cl-fact-value">{{
                    fmt(p.latest.local_stock)
                  }}</span>
                  <span
                    class="cl-fact-sub"
                    :title="p.latest.local_stock_note || ''"
                    >{{ p.local_warehouse }}</span
                  >
                </div>
                <div class="cl-fact">
                  <span class="cl-fact-label">库存合计</span>
                  <span class="cl-fact-value">{{
                    fmt(p.latest.total_stock)
                  }}</span>
                  <span class="cl-fact-sub">{{
                    p.latest.total_stock === null
                      ? "平台仓或本地仓缺项"
                      : "平台仓 + 本地仓"
                  }}</span>
                </div>
                <div class="cl-fact cl-fact-wide">
                  <span class="cl-fact-label">周消耗</span>
                  <span
                    class="cl-fact-value"
                    :class="{
                      warn:
                        p.latest.consumption !== null &&
                        p.latest.consumption < 0
                    }"
                    >{{ consumptionText(p.latest.consumption) }}</span
                  >
                  <span class="cl-fact-sub">
                    {{
                      p.latest.consumption === null
                        ? "相邻两周有一周库存缺项"
                        : p.latest.consumption < 0
                          ? "补货 / 退货 / 盘点导致库存增加"
                          : "上一周合计 − 这一周合计"
                    }}
                  </span>
                </div>
              </div>

              <div v-if="p.latest?.error" class="cl-error">
                {{ p.latest.error }}
              </div>
              <div v-if="!p.latest" class="cl-platform-empty">
                这个平台还没有采到过数据
              </div>
            </section>
          </div>
        </div>

        <!-- 趋势图 -->
        <div class="cl-grid-charts">
          <div class="cl-card">
            <h3 class="cl-card-title-lg">近 {{ loadedWeeks }} 周销量趋势</h3>
            <div ref="salesChartEl" class="cl-chart" />
          </div>
          <div class="cl-card">
            <h3 class="cl-card-title-lg">
              近 {{ loadedWeeks }} 周库存剩余趋势
            </h3>
            <div ref="stockChartEl" class="cl-chart" />
          </div>
        </div>

        <!-- 逐周明细 -->
        <div class="cl-card">
          <h3 class="cl-card-title-lg">逐周明细</h3>
          <div class="cl-table-hint">
            每行一个平台的一周 · 销量按周一至周日 · 库存为采集当天的值 ·
            悬停查看数据来源
          </div>
          <div class="cl-table-scroll">
            <table class="cl-table">
              <thead>
                <tr>
                  <th>统计周</th>
                  <th>平台</th>
                  <th class="num">周销量</th>
                  <th>销售日期覆盖</th>
                  <th class="num">平台仓</th>
                  <th class="num">本地仓</th>
                  <th class="num">合计库存</th>
                  <th class="num">周消耗</th>
                  <th>采集状态</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in tableRows"
                  :key="row.platform + row.week_start"
                  :title="rowTitle(row)"
                >
                  <td class="nowrap">{{ weekLabel(row) }}</td>
                  <td class="nowrap">
                    <span
                      class="cl-dot"
                      :style="{ background: SERIES_COLOR[row.platform] }"
                    />
                    {{ row.label }}
                  </td>
                  <td class="num">{{ fmt(row.sales_qty) }}</td>
                  <td
                    :class="{
                      warn: salesCoverage(row.platform, row).incomplete
                    }"
                  >
                    {{ salesCoverage(row.platform, row).text }}
                  </td>
                  <td class="num">{{ fmt(row.platform_stock) }}</td>
                  <td class="num">{{ fmt(row.local_stock) }}</td>
                  <td class="num strong">{{ fmt(row.total_stock) }}</td>
                  <td
                    class="num"
                    :class="{
                      warn: row.consumption !== null && row.consumption < 0
                    }"
                  >
                    {{ consumptionText(row.consumption) }}
                  </td>
                  <td class="nowrap">
                    <span
                      v-if="row.status !== 'ok'"
                      class="cl-tag"
                      :class="row.status"
                      >{{ STATUS_TEXT[row.status] }}</span
                    >
                    <span v-else class="cl-ok">采集成功</span>
                  </td>
                </tr>
              </tbody>
            </table>
            <div v-if="tableRows.length === 0" class="cl-platform-empty">
              这个平台还没有记录
            </div>
          </div>
        </div>

        <div v-if="collectedText" class="cl-foot">
          最近采集 {{ collectedText }} · 数据每周一 08:00 自动更新
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* ===========================================================================
 * 清退平台 BI · 视觉跟「亚马逊运营」组的 legacy 看板(STYLE.md §0.3 豁免)。
 * 亮色沿用那套 HTML 页的硬值(靛蓝顶栏 / 白卡 / 彩色大数字);
 * 暗色把承载面与文字换成门户 token —— 它是原生 Vue 页,活在门户外壳里,
 * 不能像 iframe 那样在暗色下继续糊一片纯白。顶栏靛蓝两种模式都保持。
 * ======================================================================== */
.clearance-page {
  --cl-page: #f3f4f6;
  --cl-card: #ffffff;
  --cl-ink: #1f2937;
  --cl-ink-2: #374151;
  --cl-ink-3: #6b7280;
  --cl-ink-4: #9ca3af;
  --cl-line: #e5e7eb;
  --cl-line-soft: #eef2f7;
  --cl-hover: #f9fafb;
  --cl-shadow: 0 1px 3px rgb(0 0 0 / 10%), 0 1px 2px rgb(0 0 0 / 6%);
  --cl-shadow-hover:
    0 4px 6px -1px rgb(0 0 0 / 10%), 0 2px 4px -1px rgb(0 0 0 / 6%);

  min-height: 100%;
  background: var(--cl-page);
}

html.dark .clearance-page {
  --cl-page: var(--surface-base, #14181f);
  --cl-card: var(--surface-panel, #1b1f26);
  --cl-ink: var(--ink-strong, #e8eaee);
  --cl-ink-2: var(--ink-body, #ccd1d9);
  --cl-ink-3: var(--ink-muted, #9aa1ad);
  --cl-ink-4: var(--ink-faint, #79808c);
  --cl-line: var(--line, #2c313a);
  --cl-line-soft: var(--line, #2c313a);
  --cl-hover: var(--surface-sunken, #20242c);
  --cl-shadow: none;
  --cl-shadow-hover: none;
}

/* ─ 顶栏 ─ */
.cl-header {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: center;
  justify-content: space-between;
  padding: 10px 20px;
  color: #fff;
  background: #4338ca;
  box-shadow: 0 4px 6px -1px rgb(0 0 0 / 10%);
}

.cl-title {
  margin: 0;
  font-size: 1.25rem;
  font-weight: 800;
  line-height: 1.2;
  white-space: nowrap;
}

.cl-controls {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-end;
}

.cl-switch {
  display: inline-flex;
  overflow: hidden;
  border-radius: 6px;
}

.cl-btn {
  padding: 6px 14px;
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 600;
  color: #e0e7ff;
  cursor: pointer;
  background: rgb(255 255 255 / 12%);
  border: 0;
  transition:
    background 0.15s ease,
    color 0.15s ease;

  & + & {
    border-left: 1px solid rgb(255 255 255 / 18%);
  }

  &:hover:not(.active) {
    color: #fff;
    background: rgb(255 255 255 / 22%);
  }

  &.active {
    color: #3730a3;
    background: #fff;
  }
}

.cl-week {
  font-size: 13.5px;
  color: #c7d2fe;
  white-space: nowrap;
}

.cl-select {
  height: 32px;
  padding: 0 10px;
  font-family: var(--font-sans);
  font-size: 14px;
  color: #1f2937;
  cursor: pointer;
  background: #fff;
  border: 0;
  border-radius: 6px;
}

.cl-refresh {
  height: 32px;
  padding: 0 16px;
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 600;
  color: #fff;
  cursor: pointer;
  background: #6366f1;
  border: 0;
  border-radius: 6px;
  transition: background 0.15s ease;

  &:hover:not(:disabled) {
    background: #818cf8;
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.6;
  }
}

/* ─ 正文 ─ */
.cl-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 16px 20px 32px;
}

.cl-card {
  display: flex;
  flex-direction: column;
  padding: 16px;
  background: var(--cl-card);
  border: 1px solid transparent;
  border-radius: 8px;
  box-shadow: var(--cl-shadow);
  transition: box-shadow 0.2s ease;

  &:hover {
    box-shadow: var(--cl-shadow-hover);
  }
}

html.dark .cl-card {
  border-color: var(--line, #2c313a);
}

.cl-card-title {
  margin: 0 0 12px;
  font-size: 1.125rem;
  font-weight: 600;
  color: var(--cl-ink-2);
  text-align: center;
}

.cl-card-title-lg {
  margin: 0 0 6px;
  font-size: 1.375rem;
  font-weight: 700;
  color: var(--cl-ink);
  text-align: center;
}

/* ─ KPI ─ */
.cl-grid-kpi {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}

.cl-metric-row {
  display: flex;
  gap: 12px;
  align-items: baseline;
  justify-content: center;
}

.cl-metric {
  font-family: var(--font-sans);
  font-size: 2.2rem;
  font-weight: 800;
  line-height: 1.05;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

.text-orange {
  color: #f97316;
}

.text-indigo {
  color: #4f46e5;
}

.text-teal {
  color: #0d9488;
}

.text-amber {
  color: #d97706;
}

html.dark {
  .text-orange {
    color: #fb923c;
  }

  .text-indigo {
    color: #818cf8;
  }

  .text-teal {
    color: #2dd4bf;
  }

  .text-amber {
    color: #fbbf24;
  }
}

.cl-growth {
  font-size: 15px;
  font-weight: 600;
  white-space: nowrap;

  &.up {
    color: #ef4444;
  }

  &.down {
    color: #22c55e;
  }
}

.cl-metric-sub {
  margin-top: 8px;
  font-size: 14px;
  color: var(--cl-ink-3);
  text-align: center;
}

.cl-split {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 12px;
}

.cl-split-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  align-items: center;
  padding: 8px 4px;
  background: var(--cl-hover);
  border-radius: 8px;
}

.cl-split-label {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--cl-ink-3);
}

.cl-split-value {
  font-size: 1.25rem;
  font-weight: 700;
  color: var(--cl-ink);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

/* ─ 各平台概览 ─ */
.cl-platform-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  margin-top: 10px;
}

.cl-platform {
  padding: 14px;
  background: var(--cl-hover);
  border-radius: 8px;
  transition: opacity 0.15s ease;

  &.dimmed {
    opacity: 0.42;
  }
}

.cl-platform-head {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 12px;
}

.cl-dot {
  display: inline-block;
  flex: none;
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

.cl-platform-name {
  font-size: 1.05rem;
  font-weight: 700;
  color: var(--cl-ink);
}

.cl-tag {
  padding: 2px 8px;
  font-size: 12.5px;
  font-weight: 600;
  border-radius: 999px;

  &.partial {
    color: #b45309;
    background: #fef3c7;
  }

  &.failed {
    color: #b91c1c;
    background: #fee2e2;
  }
}

.cl-ok {
  font-size: 13.5px;
  color: var(--cl-ink-4);
}

.cl-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.cl-fact {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

/* 周消耗独占一行:它的副文案最长(「相邻两周有一周库存缺项」),挤在半列里会被截断 */
.cl-fact-wide {
  grid-column: 1 / -1;
}

.cl-fact-label {
  font-size: 13.5px;
  color: var(--cl-ink-3);
}

.cl-fact-value {
  font-size: 1.5rem;
  font-weight: 700;
  line-height: 1.15;
  color: var(--cl-ink);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;

  &.warn {
    color: #d97706;
  }
}

.cl-fact-sub {
  overflow: hidden;
  font-size: 12.5px;
  color: var(--cl-ink-4);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cl-error {
  padding: 8px 10px;
  margin-top: 12px;
  font-size: 13px;
  line-height: 1.5;
  color: #b91c1c;
  word-break: break-all;
  background: #fef2f2;
  border-radius: 6px;
}

html.dark .cl-error {
  color: #fca5a5;
  background: rgb(185 28 28 / 16%);
}

.cl-platform-empty {
  padding: 28px 12px;
  font-size: 14px;
  color: var(--cl-ink-4);
  text-align: center;
}

/* ─ 图表 ─ */
.cl-grid-charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.cl-chart {
  height: 340px;
  margin-top: 8px;
}

/* ─ 表格 ─ */
.cl-table-hint {
  margin-bottom: 12px;
  font-size: 13.5px;
  color: var(--cl-ink-3);
  text-align: center;
}

.cl-table-scroll {
  overflow-x: auto;
}

.cl-table {
  width: 100%;
  min-width: 900px;
  border-collapse: collapse;

  th,
  td {
    padding: 11px 14px;
    font-size: 14px;
    text-align: left;
    border-bottom: 1px solid var(--cl-line-soft);
  }

  th {
    font-size: 13.5px;
    font-weight: 600;
    color: var(--cl-ink-3);
    white-space: nowrap;
    background: var(--cl-hover);
  }

  td {
    color: var(--cl-ink-2);
  }

  tbody tr:hover td {
    background: var(--cl-hover);
  }

  tbody tr:last-child td {
    border-bottom: 0;
  }

  .num {
    text-align: right;
    white-space: nowrap;
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }

  td.num {
    font-size: 15px;
    font-weight: 600;
    color: var(--cl-ink);
  }

  td.strong {
    font-weight: 800;
  }

  td.warn {
    color: #d97706;
  }

  .nowrap {
    white-space: nowrap;
  }

  td .cl-dot {
    margin-right: 6px;
  }
}

/* ─ 空态 / 页脚 ─ */
.cl-empty {
  padding: 56px 24px;
  text-align: center;
}

.cl-empty-title {
  font-size: 1.125rem;
  font-weight: 600;
  color: var(--cl-ink);
}

.cl-empty-sub {
  margin-top: 8px;
  font-size: 14px;
  color: var(--cl-ink-3);
}

.cl-foot {
  padding-bottom: 4px;
  font-size: 13.5px;
  color: var(--cl-ink-4);
  text-align: center;
}

/* ─ 响应式 ─ */
@media (max-width: 1280px) {
  .cl-grid-charts {
    grid-template-columns: 1fr;
  }

  .cl-platform-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 900px) {
  .cl-grid-kpi {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 640px) {
  .cl-header {
    padding: 10px 14px;
  }

  .cl-title {
    font-size: 1.125rem;
  }

  .cl-body {
    padding: 14px 12px 28px;
  }

  .cl-facts {
    grid-template-columns: 1fr;
  }
}
</style>
