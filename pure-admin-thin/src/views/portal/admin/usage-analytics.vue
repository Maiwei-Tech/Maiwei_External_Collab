<script setup lang="ts">
import { ref, reactive, computed, onMounted, onUnmounted, nextTick } from "vue";
import { ElMessage } from "element-plus";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import ListRow from "@/components/portal/ListRow.vue";
import {
  getUsageSummary,
  getUsageUserDetail,
  getUsagePageDetail,
  type UsageSummary,
  type UsageUserDetail,
  type UsagePageDetail
} from "@/api/analytics";

defineOptions({ name: "AdminUsageAnalytics" });

const IconRefresh = useRenderIcon("ph/arrow-clockwise");

const loading = ref(false);
/** 第一次加载结束(成功或失败)之前出加载占位,不用整页 v-loading(STYLE.md §5.10 ⑥) */
const loaded = ref(false);
const days = ref(14);
const lastUpdated = ref<Date | null>(null);
const detailDrawer = ref<"user" | "page" | null>(null);
const detailLoading = ref(false);
const userDetail = ref<UsageUserDetail | null>(null);
const pageDetail = ref<UsagePageDetail | null>(null);
const activeUserId = ref<number | null>(null);
const activePagePath = ref<string | null>(null);
let detailSeq = 0;

const summary = reactive<UsageSummary>({
  days: 14,
  kpi: { active_today: 0, views_today: 0, active_7d: 0, users_total_seen: 0 },
  trend: [],
  top_pages: [],
  user_activity: []
});

const trendEl = ref<HTMLDivElement | null>(null);
const pagesEl = ref<HTMLDivElement | null>(null);
let trendChart: ECharts | null = null;
let pagesChart: ECharts | null = null;
let resizeOb: ResizeObserver | null = null;
let themeOb: MutationObserver | null = null;

/** 图表颜色、字体、字号一律从 CSS token 实时读:暗色切换时重绘就跟上,不维护第二套色表 */
function palette() {
  const css = getComputedStyle(document.documentElement);
  const token = (name: string) => css.getPropertyValue(name).trim();
  return {
    brand: token("--brand-600"),
    inkStrong: token("--ink-strong"),
    inkBody: token("--ink-body"),
    inkMuted: token("--ink-muted"),
    line: token("--line"),
    surface: token("--surface-panel"),
    sans: token("--font-sans"),
    mono: token("--font-mono"),
    /** mono 机器角标(日期、刻度数字)可用 12px;中文标签不小于 13px */
    sizeTick: parseFloat(token("--text-xs")),
    sizeLabel: parseFloat(token("--text-sm")),
    sizeReading: parseFloat(token("--text-reading"))
  };
}

/** tooltip 是页面里的 DOM,圆角和投影直接用 CSS 变量 */
const TOOLTIP_CSS =
  "border-radius: var(--radius-control); box-shadow: var(--studio-soft-shadow);";

/** 自定义 tooltip 走 innerHTML:页面标题 / 路径来自埋点上报,先转义再拼 */
function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function tooltipBase(c: ReturnType<typeof palette>) {
  return {
    backgroundColor: c.surface,
    borderColor: c.line,
    borderWidth: 1,
    padding: [8, 12],
    textStyle: {
      color: c.inkStrong,
      fontFamily: c.sans,
      fontSize: c.sizeReading
    },
    extraCssText: TOOLTIP_CSS
  };
}

function trendOption() {
  const c = palette();
  const x = summary.trend.map(t => t.date.slice(5));
  return {
    backgroundColor: "transparent",
    grid: { top: 40, right: 12, bottom: 8, left: 8, containLabel: true },
    // 图例居中:放右上角会压住右轴名「活跃用户」
    legend: {
      top: 0,
      itemWidth: 14,
      itemHeight: 8,
      itemGap: 16,
      textStyle: {
        fontFamily: c.sans,
        fontSize: c.sizeLabel,
        color: c.inkMuted
      }
    },
    tooltip: { trigger: "axis", ...tooltipBase(c) },
    xAxis: {
      type: "category",
      data: x,
      boundaryGap: true,
      axisLine: { lineStyle: { color: c.line } },
      axisTick: { show: false },
      axisLabel: {
        color: c.inkMuted,
        fontFamily: c.mono,
        fontSize: c.sizeTick,
        hideOverlap: true
      }
    },
    yAxis: [
      {
        type: "value",
        name: "访问",
        nameTextStyle: {
          color: c.inkMuted,
          fontFamily: c.sans,
          fontSize: c.sizeLabel
        },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: c.inkMuted,
          fontFamily: c.mono,
          fontSize: c.sizeTick
        },
        splitLine: { lineStyle: { color: c.line, type: "dashed" } },
        minInterval: 1
      },
      {
        type: "value",
        name: "活跃用户",
        nameTextStyle: {
          color: c.inkMuted,
          fontFamily: c.sans,
          fontSize: c.sizeLabel
        },
        position: "right",
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: {
          color: c.inkMuted,
          fontFamily: c.mono,
          fontSize: c.sizeTick
        },
        splitLine: { show: false },
        minInterval: 1
      }
    ],
    series: [
      {
        name: "页面访问",
        type: "bar",
        yAxisIndex: 0,
        data: summary.trend.map(t => t.views),
        // 柱子是底,浅品牌色;线是重点,用正文深色 —— 不再借状态绿当系列色
        itemStyle: { color: c.brand, opacity: 0.3, borderRadius: [2, 2, 0, 0] },
        emphasis: { itemStyle: { opacity: 0.5 } },
        barMaxWidth: 22
      },
      {
        name: "活跃用户",
        type: "line",
        yAxisIndex: 1,
        data: summary.trend.map(t => t.active_users),
        smooth: 0.3,
        symbol: "circle",
        symbolSize: 5,
        lineStyle: { color: c.inkStrong, width: 2 },
        itemStyle: { color: c.inkStrong }
      }
    ]
  };
}

const pageChartRows = computed(() =>
  summary.top_pages.slice(0, 10).slice().reverse()
);

function pagesOption() {
  const c = palette();
  const rows = pageChartRows.value;
  return {
    backgroundColor: "transparent",
    grid: { top: 4, right: 40, bottom: 4, left: 8, containLabel: true },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      ...tooltipBase(c),
      formatter: (p: any) => {
        const row = rows[p[0].dataIndex];
        if (!row) return "";
        const label = escapeHtml(row.title || row.path);
        return `${label}<br/><span style="font-family: var(--font-mono); color: var(--ink-muted)">${escapeHtml(row.path)} · ${row.views} 次</span>`;
      }
    },
    xAxis: {
      type: "value",
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: {
        color: c.inkMuted,
        fontFamily: c.mono,
        fontSize: c.sizeTick
      },
      splitLine: { lineStyle: { color: c.line, type: "dashed" } },
      minInterval: 1
    },
    yAxis: {
      type: "category",
      data: rows.map(row => row.title || row.path),
      axisLine: { lineStyle: { color: c.line } },
      axisTick: { show: false },
      axisLabel: {
        color: c.inkBody,
        fontFamily: c.sans,
        fontSize: c.sizeLabel,
        width: 150,
        overflow: "truncate"
      }
    },
    series: [
      {
        type: "bar",
        data: rows.map(row => row.views),
        itemStyle: {
          color: c.brand,
          opacity: 0.78,
          borderRadius: [0, 3, 3, 0]
        },
        emphasis: { itemStyle: { opacity: 1 } },
        barMaxWidth: 16,
        label: {
          show: true,
          position: "right",
          color: c.inkMuted,
          fontFamily: c.mono,
          fontSize: c.sizeTick
        }
      }
    ]
  };
}

function renderCharts() {
  if (trendChart) trendChart.setOption(trendOption(), { notMerge: true });
  if (pagesChart) pagesChart.setOption(pagesOption(), { notMerge: true });
}

function initCharts() {
  if (trendEl.value && !trendChart) trendChart = echarts.init(trendEl.value);
  if (pagesEl.value && !pagesChart) pagesChart = echarts.init(pagesEl.value);
  pagesChart?.off("click");
  pagesChart?.on("click", (params: any) => {
    const row = pageChartRows.value[params.dataIndex];
    if (row) openPageDetail(row.path);
  });
  renderCharts();
  if (typeof ResizeObserver !== "undefined" && !resizeOb) {
    resizeOb = new ResizeObserver(() => {
      trendChart?.resize();
      pagesChart?.resize();
    });
    if (trendEl.value) resizeOb.observe(trendEl.value);
    if (pagesEl.value) resizeOb.observe(pagesEl.value);
  }
}

function initThemeObserver() {
  const html = document.documentElement;
  themeOb = new MutationObserver(mutations => {
    mutations.forEach(mutation => {
      if (mutation.attributeName === "class") renderCharts();
    });
  });
  themeOb.observe(html, { attributes: true });
}

async function load() {
  loading.value = true;
  try {
    const result = await getUsageSummary(days.value);
    Object.assign(summary, result);
    lastUpdated.value = new Date();
    await nextTick();
    initCharts();
  } catch {
    ElMessage.error("加载使用情况失败");
  } finally {
    loading.value = false;
    loaded.value = true;
  }
}

function setDays(value: number) {
  if (value === days.value) return;
  days.value = value;
  void load().then(() => refreshOpenDetail());
}

async function openUserDetail(row: { user_id: number | null }) {
  if (row.user_id == null) return;
  activeUserId.value = row.user_id;
  activePagePath.value = null;
  const seq = ++detailSeq;
  detailDrawer.value = "user";
  detailLoading.value = true;
  userDetail.value = null;
  try {
    const detail = await getUsageUserDetail(row.user_id, days.value);
    if (seq !== detailSeq) return;
    userDetail.value = detail;
  } catch {
    if (seq !== detailSeq) return;
    ElMessage.error("加载用户明细失败");
  } finally {
    if (seq === detailSeq) detailLoading.value = false;
  }
}

async function openPageDetail(path: string | null | undefined) {
  if (!path) return;
  activePagePath.value = path;
  activeUserId.value = null;
  const seq = ++detailSeq;
  detailDrawer.value = "page";
  detailLoading.value = true;
  pageDetail.value = null;
  try {
    const detail = await getUsagePageDetail(path, days.value);
    if (seq !== detailSeq) return;
    pageDetail.value = detail;
  } catch {
    if (seq !== detailSeq) return;
    ElMessage.error("加载页面明细失败");
  } finally {
    if (seq === detailSeq) detailLoading.value = false;
  }
}

async function refreshOpenDetail() {
  if (detailDrawer.value === "user" && activeUserId.value != null) {
    await openUserDetail({ user_id: activeUserId.value });
    return;
  }
  if (detailDrawer.value === "page" && activePagePath.value) {
    await openPageDetail(activePagePath.value);
  }
}

function closeDetailDrawer() {
  detailDrawer.value = null;
  userDetail.value = null;
  pageDetail.value = null;
  activeUserId.value = null;
  activePagePath.value = null;
}

function trendBarWidth(value: number, rows: Array<{ views: number }>) {
  const max = Math.max(1, ...rows.map(row => Number(row.views) || 0));
  return `${Math.max(4, ((Number(value) || 0) / max) * 100)}%`;
}

onMounted(() => {
  initThemeObserver();
  load();
});

onUnmounted(() => {
  resizeOb?.disconnect();
  themeOb?.disconnect();
  trendChart?.dispose();
  pagesChart?.dispose();
  trendChart = null;
  pagesChart = null;
});

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const DAY_OPTIONS = [7, 14, 30];
const dayOptions = DAY_OPTIONS.map(d => ({ label: `${d} 天`, value: d }));

const headerSubtitle = computed(() =>
  lastUpdated.value
    ? `用户页面访问埋点 · 更新于 ${fmtTime(lastUpdated.value.toISOString())}`
    : "用户页面访问埋点"
);

/** 排行表里能点开明细的行(有 user_id)才给手型和悬停底色 */
function userRowClass({ row }: { row: { user_id: number | null } }) {
  return row.user_id != null ? "is-clickable" : "";
}
</script>

<template>
  <div class="usage">
    <PageHeader
      title="使用情况"
      :subtitle="headerSubtitle"
      icon="ri/line-chart-line"
    >
      <!-- 加载中不接受切换:和原先整页遮罩一样,避免两次请求先后落地 -->
      <SegmentedControl
        :model-value="days"
        :options="dayOptions"
        aria-label="时间窗"
        :inert="loading"
        @update:model-value="setDays"
      />
      <el-button
        class="studio-ghost"
        :icon="IconRefresh"
        :loading="loading"
        @click="load"
      >
        刷新
      </el-button>
    </PageHeader>

    <!-- 指标:首次加载出同形状占位,之后数字从旧值滚到新值 -->
    <MetricGrid v-if="loaded">
      <MetricCard
        label="今日活跃用户"
        :value="summary.kpi.active_today"
        unit="人"
        caption="今天有访问的不同用户"
        animate
      />
      <MetricCard
        label="今日访问数"
        :value="summary.kpi.views_today"
        unit="次"
        caption="今天的页面访问次数"
        animate
      />
      <MetricCard
        label="近 7 日活跃"
        :value="summary.kpi.active_7d"
        unit="人"
        caption="最近 7 天活跃用户"
        animate
      />
      <MetricCard
        label="覆盖用户"
        :value="summary.kpi.users_total_seen"
        unit="人"
        caption="有过访问记录的用户总数"
        animate
      />
    </MetricGrid>
    <div v-else class="metric-sk-grid" aria-hidden="true">
      <div v-for="i in 4" :key="i" class="metric-sk">
        <span class="motion-skeleton sk-label" />
        <span class="motion-skeleton sk-num" />
        <span class="motion-skeleton sk-caption" />
      </div>
    </div>

    <!-- 换时间窗 / 刷新时旧内容置灰 + inert,等新数据 -->
    <div
      :class="['us-body', { 'is-refreshing': loading && loaded }]"
      :inert="loading && loaded"
    >
      <div class="us-charts">
        <SectionCard
          class="trend-card"
          title="访问 / 活跃趋势"
          :subtitle="`近 ${days} 天`"
        >
          <div class="chart-wrap is-fill">
            <div ref="trendEl" class="chart" />
            <div v-if="!loaded" class="chart-cover" aria-hidden="true">
              <span class="motion-skeleton chart-sk" />
            </div>
            <EmptyState
              v-else-if="!summary.trend.some(t => t.views > 0)"
              class="chart-cover"
              size="compact"
              icon="ph/chart-line-up"
              title="暂无访问数据"
              description="这段时间里没有页面访问记录。"
            />
          </div>
        </SectionCard>

        <SectionCard title="最常访问页面" subtitle="前 10 名 · 点击查看明细">
          <div class="chart-wrap">
            <div ref="pagesEl" class="chart" />
            <div v-if="!loaded" class="chart-cover" aria-hidden="true">
              <span class="motion-skeleton chart-sk" />
            </div>
            <EmptyState
              v-else-if="!summary.top_pages.length"
              class="chart-cover"
              size="compact"
              icon="ph/browser"
              title="暂无数据"
              description="这段时间里没有页面被访问。"
            />
          </div>
          <template v-if="summary.top_pages.length" #footer>
            <div class="page-chips">
              <span class="chips-label">页面明细</span>
              <button
                v-for="p in summary.top_pages.slice(0, 5)"
                :key="p.path"
                type="button"
                class="page-chip"
                @click="openPageDetail(p.path)"
              >
                <span class="page-chip-name">{{ p.title || p.path }}</span>
                <span class="num">{{ p.views }} 次</span>
              </button>
            </div>
          </template>
        </SectionCard>
      </div>

      <SectionCard
        title="用户活跃排行"
        :subtitle="`近 ${days} 天 · 点一行查看明细`"
        flush
      >
        <div v-if="!loaded" class="table-sk" aria-hidden="true">
          <div v-for="i in 6" :key="i" class="table-sk-row">
            <span class="motion-skeleton" style="width: 24px" />
            <span
              class="motion-skeleton"
              :style="{ width: `${18 + ((i * 7) % 12)}%` }"
            />
            <span class="motion-skeleton" style="width: 12%" />
            <span class="motion-skeleton" style="width: 30%" />
          </div>
        </div>
        <el-table
          v-else
          :data="summary.user_activity"
          class="studio-table us-table"
          :row-class-name="userRowClass"
          @row-click="openUserDetail"
        >
          <el-table-column label="排名" width="68">
            <template #default="{ $index }">
              <span class="num is-muted">{{ $index + 1 }}</span>
            </template>
          </el-table-column>
          <el-table-column label="用户" min-width="120">
            <template #default="{ row }">
              <span class="cell-user">{{ row.username || "（未知）" }}</span>
            </template>
          </el-table-column>
          <el-table-column label="访问数" align="right" width="96">
            <template #default="{ row }">
              <span class="num">{{ row.views }}</span>
            </template>
          </el-table-column>
          <el-table-column label="活跃天数" align="right" width="96">
            <template #default="{ row }">
              <span class="num">{{ row.active_days }}</span>
            </template>
          </el-table-column>
          <el-table-column label="最近活跃" width="132">
            <template #default="{ row }">
              <span class="num">{{ fmtTime(row.last_active) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="最常去页面" min-width="200">
            <template #default="{ row }">
              <span class="cell-path">{{ row.top_path || "—" }}</span>
            </template>
          </el-table-column>
          <el-table-column label="明细" align="right" width="80">
            <template #default="{ row }">
              <button
                v-if="row.user_id != null"
                type="button"
                class="link-btn"
                :aria-label="`查看 ${row.username || '该用户'} 的访问明细`"
                @click.stop="openUserDetail(row)"
              >
                查看
              </button>
              <span v-else class="is-muted">—</span>
            </template>
          </el-table-column>
          <template #empty>
            <EmptyState
              size="compact"
              icon="ri/team-line"
              title="暂无访问数据"
              description="这段时间里没有用户访问记录。"
            />
          </template>
        </el-table>
      </SectionCard>
    </div>

    <el-drawer
      :model-value="detailDrawer !== null"
      class="studio-drawer"
      :title="detailDrawer === 'user' ? '用户访问明细' : '页面访问明细'"
      size="560px"
      append-to-body
      destroy-on-close
      @close="closeDetailDrawer"
    >
      <div class="ud">
        <div v-if="detailLoading" class="ud-sk" aria-hidden="true">
          <span class="motion-skeleton" style="width: 40%; height: 20px" />
          <span class="motion-skeleton" style="width: 24%; height: 13px" />
          <span class="motion-skeleton" style="width: 100%; height: 72px" />
          <span
            v-for="i in 5"
            :key="i"
            class="motion-skeleton"
            :style="{ width: `${55 + ((i * 11) % 35)}%`, height: '13px' }"
          />
        </div>

        <template v-else-if="detailDrawer === 'user' && userDetail">
          <div class="ud-head">
            <strong class="ud-name">
              {{ userDetail.user.username || "（未知用户）" }}
            </strong>
            <span class="ud-meta">近 {{ userDetail.days }} 天</span>
          </div>
          <MetricGrid plain class="ud-metrics">
            <MetricCard
              label="访问数"
              :value="userDetail.kpi.views"
              unit="次"
            />
            <MetricCard
              label="活跃天数"
              :value="userDetail.kpi.active_days"
              unit="天"
            />
            <MetricCard
              label="访问页面"
              :value="userDetail.kpi.page_count"
              unit="个"
            />
            <MetricCard
              label="最近活跃"
              :value="fmtTime(userDetail.kpi.last_active)"
            />
          </MetricGrid>
          <SectionCard variant="plain" title="每日趋势">
            <div class="mini-bars">
              <div
                v-for="p in userDetail.trend"
                :key="p.date"
                class="mini-bar-row"
              >
                <span class="num">{{ p.date.slice(5) }}</span>
                <i
                  :style="{ width: trendBarWidth(p.views, userDetail.trend) }"
                />
                <b class="num">{{ p.views }}</b>
              </div>
            </div>
          </SectionCard>
          <SectionCard variant="plain" title="访问最多的页面" flush>
            <ListRow
              v-for="p in userDetail.top_pages"
              :key="p.path"
              as="button"
              :title="p.title || p.path"
              :meta="p.title ? p.path : ''"
              @click="openPageDetail(p.path)"
            >
              <template #trailing>
                <span class="num">{{ p.views }} 次</span>
              </template>
            </ListRow>
            <EmptyState
              v-if="!userDetail.top_pages.length"
              size="compact"
              title="这段时间没有访问页面"
            />
          </SectionCard>
          <SectionCard variant="plain" title="最近访问" flush>
            <ListRow
              v-for="e in userDetail.recent_events"
              :key="`${e.path}-${e.created_at}`"
              :title="e.title || e.path"
              :meta="e.title ? e.path : ''"
            >
              <template #trailing>
                <span class="num is-muted">{{ fmtTime(e.created_at) }}</span>
              </template>
            </ListRow>
            <EmptyState
              v-if="!userDetail.recent_events.length"
              size="compact"
              title="这段时间没有访问记录"
            />
          </SectionCard>
        </template>

        <template v-else-if="detailDrawer === 'page' && pageDetail">
          <div class="ud-head">
            <strong class="ud-name">
              {{ pageDetail.page.title || pageDetail.page.path }}
            </strong>
            <span class="ud-meta num">{{ pageDetail.page.path }}</span>
          </div>
          <MetricGrid plain class="ud-metrics">
            <MetricCard
              label="访问数"
              :value="pageDetail.kpi.views"
              unit="次"
            />
            <MetricCard
              label="访问用户"
              :value="pageDetail.kpi.active_users"
              unit="人"
            />
            <MetricCard
              label="活跃天数"
              :value="pageDetail.kpi.active_days"
              unit="天"
            />
            <MetricCard
              label="最近访问"
              :value="fmtTime(pageDetail.kpi.last_active)"
            />
          </MetricGrid>
          <SectionCard variant="plain" title="每日趋势">
            <div class="mini-bars">
              <div
                v-for="p in pageDetail.trend"
                :key="p.date"
                class="mini-bar-row"
              >
                <span class="num">{{ p.date.slice(5) }}</span>
                <i
                  :style="{ width: trendBarWidth(p.views, pageDetail.trend) }"
                />
                <b class="num">{{ p.views }}</b>
              </div>
            </div>
          </SectionCard>
          <SectionCard variant="plain" title="访问用户排行" flush>
            <ListRow
              v-for="u in pageDetail.top_users"
              :key="u.user_id ?? u.username"
              as="button"
              :title="u.username || '（未知用户）'"
              @click="openUserDetail(u)"
            >
              <template #trailing>
                <span class="num">{{ u.views }} 次</span>
              </template>
            </ListRow>
            <EmptyState
              v-if="!pageDetail.top_users.length"
              size="compact"
              title="这段时间没有人访问"
            />
          </SectionCard>
          <SectionCard variant="plain" title="最近访问" flush>
            <ListRow
              v-for="e in pageDetail.recent_events"
              :key="`${e.user_id}-${e.created_at}`"
              :title="e.username || '（未知用户）'"
            >
              <template #trailing>
                <span class="num is-muted">{{ fmtTime(e.created_at) }}</span>
              </template>
            </ListRow>
            <EmptyState
              v-if="!pageDetail.recent_events.length"
              size="compact"
              title="这段时间没有访问记录"
            />
          </SectionCard>
        </template>

        <EmptyState
          v-else-if="detailDrawer"
          size="compact"
          icon="ph/warning"
          title="明细没有加载出来"
          description="关掉面板再点一次试试。"
        />
      </div>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* ============================================================
 * 使用情况 · 原生 BI(STYLE.md §4.4)
 *   PageHeader(时间窗 + 刷新)→ 四张指标卡 → 两张图(趋势 / 最常访问页面)
 *   → 用户活跃排行(studio-table)→ 明细浮动面板(用户 / 页面)
 * ============================================================ */
@use "@/style/studio-mixins" as studio;

.usage {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  container: usage / inline-size;
}

.num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}

.is-muted {
  color: var(--ink-muted);
}

/* ---------- 指标占位 ---------- */
.metric-sk-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}

.metric-sk {
  @include studio.card;

  display: grid;
  gap: 10px;
  padding: 14px 16px;
}

.sk-label {
  width: 45%;
  height: 13px;
}

.sk-num {
  width: 30%;
  height: 24px;
}

.sk-caption {
  width: 70%;
  height: 12px;
}

/* ---------- 刷新中:旧内容置灰,不盖遮罩 ---------- */
.us-body {
  display: grid;
  gap: 16px;
  min-width: 0;
  margin-top: 16px;
  transition: opacity var(--motion-fast) var(--ease-out);

  &.is-refreshing {
    opacity: 0.55;
  }
}

/* ---------- 两张图 ---------- */
.us-charts {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 16px;
}

@container usage (width >= 900px) {
  .us-charts {
    grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
  }
}

/* 左边趋势卡被右边(多一行页面明细)撑高时,图跟着长,不在卡片底部留白 */
.trend-card :deep(.psc-body) {
  display: flex;
  flex: 1;
  flex-direction: column;
}

.chart-wrap {
  position: relative;
  height: 300px;

  &.is-fill {
    flex: 1;
    height: auto;
    min-height: 300px;
  }
}

.chart {
  position: absolute;
  inset: 0;
}

.chart-cover {
  position: absolute;
  inset: 0;
  justify-content: center;
  pointer-events: none;
}

.chart-sk {
  width: 100%;
  height: 100%;
  border-radius: var(--radius-control);
}

.page-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.chips-label {
  margin-right: 4px;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.page-chip {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  max-width: 100%;
  padding: 2px 10px;
  font-family: inherit;
  font-size: var(--text-sm);
  color: var(--ink-body);
  cursor: pointer;
  background: var(--surface-sunken);
  border: 1px solid color-mix(in srgb, var(--line) 90%, transparent);
  border-radius: var(--radius-control);
  transition:
    color var(--motion-fast) var(--ease-out),
    border-color var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-strong);
    border-color: var(--ink-faint);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 1px;
  }

  .num {
    flex: none;
    color: var(--ink-muted);
  }
}

.page-chip-name {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ---------- 用户活跃排行 ---------- */
.us-table {
  :deep(tr.is-clickable) {
    cursor: pointer;
  }
}

.cell-user {
  font-weight: 500;
  color: var(--ink-strong);
}

.cell-path {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-muted);
  white-space: nowrap;
}

.link-btn {
  padding: 2px 0;
  font-family: inherit;
  font-size: var(--text-reading);
  font-weight: 500;
  color: var(--ink-muted);
  cursor: pointer;
  background: none;
  border: 0;
  transition: color var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-strong);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

.table-sk {
  padding-bottom: 6px;
}

.table-sk-row {
  display: flex;
  gap: 24px;
  align-items: center;
  padding: 14px 16px;

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }

  .motion-skeleton {
    height: 13px;
    border-radius: var(--radius-md);
  }
}

/* ---------- 明细浮动面板(teleport 到 body 后仍带本组件的 scoped 哈希) ---------- */
.ud {
  display: grid;
  gap: 16px;
}

.ud-sk {
  display: grid;
  gap: 12px;

  .motion-skeleton {
    border-radius: var(--radius-md);
  }
}

.ud-head {
  display: grid;
  gap: 4px;
}

.ud-name {
  font-size: var(--text-md);
  font-weight: 600;
  line-height: 1.4;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.ud-meta {
  font-size: var(--text-reading);
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

/* 面板窄,四个数排成两列两行;「最近活跃」是时间串,一列放不下。
   多挂一个 is-plain 压过 MetricGrid 自己的 auto-fit 列 */
.ud .ud-metrics.is-plain {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.mini-bars {
  display: grid;
  gap: 7px;
}

.mini-bar-row {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr) 44px;
  gap: 8px;
  align-items: center;
  font-size: var(--text-xs);
  color: var(--ink-muted);

  i {
    display: block;
    min-width: 4px;
    height: 8px;
    background: color-mix(in srgb, var(--brand-600) 42%, transparent);
    border-radius: var(--radius-pill);
  }

  b {
    font-size: var(--text-reading);
    font-weight: 600;
    color: var(--ink-body);
    text-align: right;
  }
}
</style>
