<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from "vue";
import { ElMessage } from "element-plus";
import {
  getWarehouseBISummary,
  type PendingSku,
  type PlanSummary,
  type ReviewPeriod,
  type ShippingPlan,
  type WorkloadReview
} from "@/api/warehouse-bi";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";

defineOptions({
  name: "WarehouseBI"
});

type PlanLaneKey = "today" | "yesterday" | "backlog";
type PlanTone = "brand" | "warning" | "danger";

interface PlanLane {
  key: PlanLaneKey;
  title: string;
  subtitle: string;
  tone: PlanTone;
  count: number;
  plans: ShippingPlan[];
  emptyText: string;
}

interface PlanEntry {
  laneKey: PlanLaneKey;
  plan: ShippingPlan;
}

const emptyWorkloadReview = (): WorkloadReview => ({
  period_code: "30d",
  period_label: "近 30 天",
  period_days: 30,
  period_start: "",
  period_end: "",
  kpi: {
    completed_count: 0,
    completed_quantity: 0,
    avg_hours: null,
    issue_count: 0,
    week_completed_count: 0,
    week_completed_quantity: 0
  },
  trend: [],
  role_summary: [],
  top_handlers: [],
  issues: []
});

const loading = ref(true);
const firstLoad = ref(true);
const refreshing = ref(false);
const lastUpdated = ref<Date | null>(null);
const loadError = ref("");
let requestSequence = 0;
const scopeLabel = ref("");
const selectedPlanKey = ref("");
const reviewPeriod = ref<ReviewPeriod>("30d");

const summary = ref<PlanSummary>({
  today_new_count: 0,
  yesterday_pending_count: 0,
  backlog_count: 0,
  pending_sku_count: 0,
  pending_total_quantity: 0
});
const todayPlans = ref<ShippingPlan[]>([]);
const yesterdayPlans = ref<ShippingPlan[]>([]);
const backlogPlans = ref<ShippingPlan[]>([]);
const pendingSkus = ref<PendingSku[]>([]);
const workloadReview = ref<WorkloadReview>(emptyWorkloadReview());

const reviewTrendEl = ref<HTMLDivElement | null>(null);
let reviewTrendChart: ECharts | null = null;
let reviewResizeOb: ResizeObserver | null = null;
let reviewThemeOb: MutationObserver | null = null;

const REFRESH_INTERVAL = 180000;
let timer: ReturnType<typeof setInterval> | null = null;

const reviewPeriodOptions: Array<{ label: string; value: ReviewPeriod }> = [
  { label: "近7天", value: "7d" },
  { label: "近14天", value: "14d" },
  { label: "近30天", value: "30d" },
  { label: "本月", value: "month" }
];

const fetchData = async (silent = false) => {
  const sequence = ++requestSequence;
  try {
    if (!silent) loading.value = true;
    refreshing.value = true;
    const res = await getWarehouseBISummary(reviewPeriod.value);
    if (sequence !== requestSequence) return;
    summary.value = res.summary;
    todayPlans.value = res.today_plans || [];
    yesterdayPlans.value = res.yesterday_plans || [];
    backlogPlans.value = res.backlog_plans || [];
    pendingSkus.value = res.pending_skus || [];
    workloadReview.value = res.workload_review || emptyWorkloadReview();
    scopeLabel.value = res.scope_label || "";
    lastUpdated.value = new Date();
    loadError.value = "";
    await nextTick();
    initReviewTrendChart();
  } catch (error) {
    if (sequence !== requestSequence) return;
    loadError.value = "未能读取仓库数据，请稍后重试。";
  } finally {
    if (sequence === requestSequence) {
      loading.value = false;
      firstLoad.value = false;
      refreshing.value = false;
    }
  }
};

const lastUpdatedText = computed(() => {
  if (!lastUpdated.value) return "";
  return lastUpdated.value.toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false
  });
});

onMounted(() => {
  initReviewThemeObserver();
  fetchData();
  timer = setInterval(() => fetchData(true), REFRESH_INTERVAL);
});

onUnmounted(() => {
  requestSequence++;
  if (timer) clearInterval(timer);
  reviewResizeOb?.disconnect();
  reviewThemeOb?.disconnect();
  reviewTrendChart?.dispose();
  reviewResizeOb = null;
  reviewThemeOb = null;
  reviewTrendChart = null;
});

const formatDate = (dateStr: string | null) => {
  if (!dateStr) return "-";
  return dateStr.split("T")[0];
};

const formatDateTime = (dateStr: string | null) => {
  if (!dateStr) return "-";
  return dateStr.replace("T", " ").slice(0, 19);
};

const formatNumber = (value: number | null | undefined) => {
  return Number(value || 0).toLocaleString("zh-CN");
};

const hotspotSkus = computed(() => pendingSkus.value);

const maxQuantity = computed(() => {
  if (hotspotSkus.value.length === 0) return 1;
  return Math.max(...hotspotSkus.value.map(s => Number(s.total_quantity) || 0));
});

const workloadKpi = computed(() => workloadReview.value.kpi);

const workloadPeriodText = computed(
  () => workloadReview.value.period_label || "近 30 天"
);

const workloadDateRangeText = computed(() => {
  const start = workloadReview.value.period_start;
  const end = workloadReview.value.period_end;
  if (!start || !end) return "";
  return `${formatDate(start)} 至 ${formatDate(end)}`;
});

const selectReviewPeriod = (period: ReviewPeriod) => {
  if (reviewPeriod.value === period) return;
  reviewPeriod.value = period;
  fetchData(true);
};

const roleSummary = computed(() => workloadReview.value.role_summary || []);

const topHandlers = computed(() =>
  (workloadReview.value.top_handlers || []).slice(0, 6)
);

const workloadIssues = computed(() => workloadReview.value.issues || []);

const maxRoleQuantity = computed(() => {
  if (roleSummary.value.length === 0) return 1;
  return Math.max(
    ...roleSummary.value.map(item => Number(item.quantity) || 0),
    1
  );
});

const roleWidth = (quantity: number) => {
  return `${Math.max(4, Math.round(((Number(quantity) || 0) / maxRoleQuantity.value) * 100))}%`;
};

const formatHours = (value: number | null | undefined) => {
  if (value === null || value === undefined) return "-";
  return Number(value).toFixed(1);
};

const shortDate = (dateStr: string) => {
  if (!dateStr) return "-";
  return dateStr.slice(5);
};

const hasWorkloadData = computed(() => {
  return (
    Number(workloadKpi.value.completed_count) > 0 ||
    workloadReview.value.trend.some(
      item => Number(item.completed_count) > 0 || Number(item.quantity) > 0
    )
  );
});

const cssVar = (name: string, fallback: string) => {
  if (typeof window === "undefined") return fallback;
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
  return value || fallback;
};

const MONO = "JetBrains Mono, Menlo, Consolas, monospace";

const chartPalette = () => ({
  brand: cssVar("--brand-600", "#024EBA"),
  brandSoft: "rgba(2, 78, 186, 0.28)",
  success: cssVar("--success", "#0f9d58"),
  inkMuted: cssVar("--ink-muted", "#5e6472"),
  inkFaint: cssVar("--ink-faint", "#8b93a3"),
  inkStrong: cssVar("--ink-strong", "#14181f"),
  line: cssVar("--line", "#e5e8ed"),
  surface: cssVar("--surface-panel", "#ffffff")
});

const reviewTrendOption = () => {
  const colors = chartPalette();
  const rows = workloadReview.value.trend || [];
  return {
    backgroundColor: "transparent",
    grid: { top: 36, right: 52, bottom: 26, left: 46, containLabel: true },
    legend: {
      top: 2,
      left: "center",
      icon: "rect",
      itemWidth: 12,
      itemHeight: 6,
      itemGap: 16,
      textStyle: { color: colors.inkMuted, fontFamily: MONO, fontSize: 10.5 }
    },
    tooltip: {
      trigger: "axis",
      backgroundColor: colors.surface,
      borderColor: colors.line,
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: colors.inkStrong, fontSize: 12 },
      extraCssText:
        "border-radius:4px; box-shadow:0 2px 8px rgba(10,14,20,0.06);"
    },
    xAxis: {
      type: "category",
      data: rows.map(item => shortDate(item.date)),
      axisLine: { lineStyle: { color: colors.line } },
      axisTick: { show: false },
      axisLabel: { color: colors.inkFaint, fontFamily: MONO, fontSize: 10.5 }
    },
    yAxis: [
      {
        type: "value",
        name: "单",
        minInterval: 1,
        nameTextStyle: {
          color: colors.inkFaint,
          fontFamily: MONO,
          fontSize: 10
        },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: colors.inkFaint, fontFamily: MONO, fontSize: 10.5 },
        splitLine: { lineStyle: { color: colors.line, type: "dashed" } }
      },
      {
        type: "value",
        name: "件",
        position: "right",
        nameTextStyle: {
          color: colors.inkFaint,
          fontFamily: MONO,
          fontSize: 10
        },
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: colors.inkFaint, fontFamily: MONO, fontSize: 10.5 },
        splitLine: { show: false }
      }
    ],
    series: [
      {
        name: "完成单",
        type: "bar",
        yAxisIndex: 0,
        data: rows.map(item => item.completed_count),
        itemStyle: { color: colors.brandSoft, borderRadius: [2, 2, 0, 0] },
        barMaxWidth: 22
      },
      {
        name: "完成件数",
        type: "line",
        yAxisIndex: 1,
        data: rows.map(item => item.quantity),
        smooth: 0.25,
        symbol: "circle",
        symbolSize: 5,
        lineStyle: { color: colors.success, width: 1.8 },
        itemStyle: { color: colors.success }
      }
    ]
  };
};

const renderReviewTrendChart = () => {
  reviewTrendChart?.setOption(reviewTrendOption(), { notMerge: true });
};

const initReviewTrendChart = () => {
  if (reviewTrendEl.value && !reviewTrendChart) {
    reviewTrendChart = echarts.init(reviewTrendEl.value);
  }
  renderReviewTrendChart();

  if (
    typeof ResizeObserver !== "undefined" &&
    !reviewResizeOb &&
    reviewTrendEl.value
  ) {
    reviewResizeOb = new ResizeObserver(() => reviewTrendChart?.resize());
    reviewResizeOb.observe(reviewTrendEl.value);
  }
};

const initReviewThemeObserver = () => {
  if (reviewThemeOb) return;
  reviewThemeOb = new MutationObserver(mutations => {
    mutations.forEach(mutation => {
      if (mutation.attributeName === "class") renderReviewTrendChart();
    });
  });
  reviewThemeOb.observe(document.documentElement, { attributes: true });
};

const planLanes = computed<PlanLane[]>(() => [
  {
    key: "today",
    title: "今日新增",
    subtitle: "今天新建的 PENDING 计划",
    tone: "brand",
    count: summary.value.today_new_count,
    plans: todayPlans.value,
    emptyText: "暂无今日新增"
  },
  {
    key: "yesterday",
    title: "昨日未完成",
    subtitle: "昨日仍未完成的计划",
    tone: "warning",
    count: summary.value.yesterday_pending_count,
    plans: yesterdayPlans.value,
    emptyText: "暂无昨日遗留"
  },
  {
    key: "backlog",
    title: "积压未完成",
    subtitle: "超过 1 天仍 PENDING",
    tone: "danger",
    count: summary.value.backlog_count,
    plans: backlogPlans.value,
    emptyText: "暂无积压计划"
  }
]);

const planKeyOf = (laneKey: PlanLaneKey, plan: ShippingPlan) => {
  return `${laneKey}:${plan.serial_number}`;
};

const planEntries = computed<PlanEntry[]>(() => {
  const priority: PlanLaneKey[] = ["backlog", "yesterday", "today"];
  return priority.flatMap(laneKey => {
    const lane = planLanes.value.find(item => item.key === laneKey);
    return (lane?.plans || []).map(plan => ({ laneKey, plan }));
  });
});

const selectedEntry = computed<PlanEntry | null>(() => {
  const exact = planEntries.value.find(
    entry => planKeyOf(entry.laneKey, entry.plan) === selectedPlanKey.value
  );
  return exact || planEntries.value[0] || null;
});

const selectedPlan = computed(() => selectedEntry.value?.plan || null);

const selectedLane = computed(() => {
  if (!selectedEntry.value) return null;
  return (
    planLanes.value.find(lane => lane.key === selectedEntry.value?.laneKey) ||
    null
  );
});

const selectedPlanSkus = computed(() => {
  const plan = selectedPlan.value;
  if (!plan) return [];
  return pendingSkus.value.filter(sku => {
    const serials = String(sku.serial_number || "")
      .split(",")
      .map(item => item.trim())
      .filter(Boolean);
    return serials.includes(plan.serial_number);
  });
});

const selectedPlanQuantity = computed(() => {
  return selectedPlanSkus.value.reduce(
    (sum, sku) => sum + (Number(sku.total_quantity) || 0),
    0
  );
});

const selectedPlanSubtitle = computed(() => {
  const plan = selectedPlan.value;
  if (!plan) return "从左侧看板选择一条计划";
  return [
    plan.current_node || plan.approval_name || plan.status,
    plan.delivery_country,
    plan.delivery_store
  ]
    .filter(Boolean)
    .join(" · ");
});

const selectPlan = (laneKey: PlanLaneKey, plan: ShippingPlan) => {
  selectedPlanKey.value = planKeyOf(laneKey, plan);
};

const isSelected = (laneKey: PlanLaneKey, plan: ShippingPlan) => {
  const entry = selectedEntry.value;
  return (
    !!entry && planKeyOf(laneKey, plan) === planKeyOf(entry.laneKey, entry.plan)
  );
};

const laneToneClass = (tone: PlanTone) => `tone-${tone}`;

const skuHeatLevel = (sku: PendingSku) => {
  const ratio = (Number(sku.total_quantity) || 0) / maxQuantity.value;
  if (ratio >= 0.75) return "high";
  if (ratio >= 0.45) return "mid";
  return "low";
};

const copySelectedSerial = async () => {
  const serial = selectedPlan.value?.serial_number;
  if (!serial) return;
  try {
    await navigator.clipboard.writeText(serial);
    ElMessage.success("已复制审批编号");
  } catch {
    ElMessage.error("复制失败，请手动复制");
  }
};
</script>

<template>
  <div
    v-loading="loading"
    class="warehouse-bi"
    element-loading-text="正在加载仓库 BI 数据…"
  >
    <transition name="refresh-bar">
      <div v-if="refreshing && !firstLoad" class="refresh-bar">
        <span class="dot" />
        正在刷新数据…
      </div>
    </transition>

    <PageHeader title="仓库 BI" subtitle="三段看板 · 计划详情常驻">
      <span v-if="scopeLabel" class="scope-pill">{{ scopeLabel }}</span>
      <span v-if="lastUpdated" class="wh-updated">
        页面读取于（北京时间）
        <span class="updated-value mono">{{ lastUpdatedText }}</span>
      </span>
      <el-button
        class="studio-ghost"
        :loading="refreshing"
        @click="fetchData(true)"
      >
        刷新
      </el-button>
    </PageHeader>

    <EmptyState
      v-if="loadError && !lastUpdated"
      title="未能读取仓库数据"
      :description="loadError"
    >
      <el-button
        class="studio-primary"
        :loading="refreshing"
        @click="fetchData()"
        >重试</el-button
      >
    </EmptyState>
    <NoticeBar
      v-if="loadError && lastUpdated"
      tone="warning"
      title="刷新失败，下面是上次已加载结果"
      :description="`${loadError} 页面上次读取于 ${lastUpdatedText}（北京时间），不代表源数据更新时间。`"
    />

    <MetricGrid v-if="lastUpdated" class="wh-kpi">
      <MetricCard
        label="积压未完成"
        :value="summary.backlog_count"
        tone="danger"
        caption="优先看第三列"
      />
      <MetricCard
        label="今日新增"
        :value="summary.today_new_count"
        tone="brand"
        caption="今天新建发货计划"
      />
      <MetricCard
        label="昨日未完成"
        :value="summary.yesterday_pending_count"
        tone="warning"
        caption="需要跟进"
      />
      <MetricCard
        label="待发商品数"
        :value="formatNumber(summary.pending_sku_count)"
        caption="待发明细广度"
      />
      <MetricCard
        label="待发总件数"
        :value="formatNumber(summary.pending_total_quantity)"
        caption="全部待发数量"
      />
    </MetricGrid>

    <div v-if="lastUpdated" class="board-layout">
      <div class="board-main">
        <div class="lane-grid">
          <section
            v-for="lane in planLanes"
            :key="lane.key"
            class="lane"
            :data-tone="lane.tone"
          >
            <div class="lane-head">
              <div>
                <div class="lane-title">{{ lane.title }}</div>
                <div class="lane-sub">{{ lane.subtitle }}</div>
              </div>
              <span class="lane-total mono" :class="laneToneClass(lane.tone)">
                {{ lane.count }}
              </span>
            </div>

            <div class="lane-list scroll-area">
              <button
                v-for="plan in lane.plans"
                :key="plan.serial_number"
                type="button"
                class="lane-card"
                :class="{ active: isSelected(lane.key, plan) }"
                @click="selectPlan(lane.key, plan)"
              >
                <span class="lane-card-top">
                  <span class="lane-code mono">{{ plan.serial_number }}</span>
                  <span class="status-badge" :data-tone="lane.tone">
                    {{ lane.title.replace("未完成", "") }}
                  </span>
                </span>
                <span class="lane-meta">
                  <span>{{ plan.delivery_country || "-" }}</span>
                  <span>{{ plan.delivery_store || "-" }}</span>
                  <span>{{
                    plan.current_node || plan.approval_name || "-"
                  }}</span>
                </span>
                <span class="lane-date mono">{{
                  formatDate(plan.start_time)
                }}</span>
              </button>

              <div v-if="lane.plans.length === 0" class="lane-empty">
                {{ lane.emptyText }}
              </div>
            </div>
          </section>
        </div>

        <section class="panel sku-panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">待发商品热点</div>
              <div class="panel-sub">
                用格子强度表达待发数量，快速找异常商品
              </div>
            </div>
            <span class="count-pill">共 {{ hotspotSkus.length }}</span>
          </div>

          <div v-if="hotspotSkus.length > 0" class="heat-grid scroll-area">
            <div
              v-for="sku in hotspotSkus"
              :key="`${sku.sku_code}-${sku.delivery_store}-${sku.transport_channel}`"
              class="heat-cell"
              :data-level="skuHeatLevel(sku)"
            >
              <div class="heat-sku mono">{{ sku.sku_code }}</div>
              <div class="heat-name">{{ sku.product_name || "-" }}</div>
              <div class="heat-foot">
                <span class="heat-store">{{ sku.delivery_store || "-" }}</span>
                <span class="heat-qty mono">{{
                  formatNumber(sku.total_quantity)
                }}</span>
              </div>
            </div>
          </div>
          <div v-if="hotspotSkus.length > 0" class="heat-summary">
            <span>
              共 {{ hotspotSkus.length }} 个待发商品，按待发件数由高到低排列
            </span>
            <span>盒内滚动查看全部</span>
          </div>

          <div v-else class="block-empty">暂无待发商品</div>
        </section>
      </div>

      <aside class="panel inspector">
        <div class="panel-head">
          <div>
            <div class="panel-title">计划详情</div>
            <div class="panel-sub">点击左侧计划查看关键字段</div>
          </div>
          <span
            v-if="selectedLane"
            class="status-badge"
            :data-tone="selectedLane.tone"
          >
            {{ selectedLane.title.replace("未完成", "") }}
          </span>
        </div>

        <div v-if="selectedPlan" class="inspector-body">
          <div class="detail-title mono">
            {{ selectedPlan.serial_number }}
          </div>
          <div class="detail-sub">{{ selectedPlanSubtitle }}</div>

          <div class="detail-grid">
            <div class="detail-field">
              <div class="detail-label">发起人</div>
              <div class="detail-value">
                {{ selectedPlan.initiator || "-" }}
              </div>
            </div>
            <div class="detail-field">
              <div class="detail-label">发起部门</div>
              <div class="detail-value">
                {{ selectedPlan.initiator_department || "-" }}
              </div>
            </div>
            <div class="detail-field">
              <div class="detail-label">国家</div>
              <div class="detail-value">
                {{ selectedPlan.delivery_country || "-" }}
              </div>
            </div>
            <div class="detail-field">
              <div class="detail-label">店铺</div>
              <div class="detail-value mono">
                {{ selectedPlan.delivery_store || "-" }}
              </div>
            </div>
            <div class="detail-field">
              <div class="detail-label">开始时间</div>
              <div class="detail-value mono">
                {{ formatDateTime(selectedPlan.start_time) }}
              </div>
            </div>
            <div class="detail-field">
              <div class="detail-label">交付日期</div>
              <div class="detail-value mono">
                {{ formatDate(selectedPlan.delivery_date) }}
              </div>
            </div>
            <div class="detail-field">
              <div class="detail-label">运输方式</div>
              <div class="detail-value">
                {{ selectedPlan.transport_mode || "-" }}
              </div>
            </div>
            <div class="detail-field">
              <div class="detail-label">关联明细 / 件数</div>
              <div class="detail-value">
                {{ selectedPlanSkus.length }} /
                {{ formatNumber(selectedPlanQuantity) }}
              </div>
            </div>
          </div>

          <div v-if="selectedPlanSkus.length > 0" class="detail-skus">
            <div class="detail-section-title">
              <span>关联明细</span>
              <span class="detail-section-count"
                >共 {{ selectedPlanSkus.length }} 条</span
              >
            </div>
            <div class="detail-sku-list scroll-area">
              <div
                v-for="sku in selectedPlanSkus"
                :key="`${selectedPlan.serial_number}-${sku.sku_code}`"
                class="detail-sku-row"
              >
                <div>
                  <div class="detail-sku-code mono">{{ sku.sku_code }}</div>
                  <div class="detail-sku-name">
                    {{ sku.product_name || "-" }}
                  </div>
                </div>
                <span class="detail-sku-qty mono">{{
                  formatNumber(sku.total_quantity)
                }}</span>
              </div>
            </div>
            <div class="detail-sku-more">明细较多时可在此区域内滚动查看</div>
          </div>

          <div class="detail-actions">
            <button type="button" class="tiny-btn" @click="copySelectedSerial">
              复制编号
            </button>
          </div>
        </div>

        <div v-else class="block-empty">暂无可查看的计划</div>
      </aside>
    </div>

    <section v-if="lastUpdated" class="review-section">
      <div class="review-toolbar">
        <div>
          <div class="review-title">周/月复盘</div>
          <div class="review-sub">
            {{ workloadPeriodText }}
            <template v-if="workloadDateRangeText">
              · {{ workloadDateRangeText }}</template
            >
            · 已完成单 · 数据来自发货流程和明细表
          </div>
        </div>
        <div class="review-meta">
          <div class="period-switch" role="group" aria-label="复盘时间范围">
            <button
              v-for="option in reviewPeriodOptions"
              :key="option.value"
              type="button"
              class="period-btn"
              :class="{ active: reviewPeriod === option.value }"
              @click="selectReviewPeriod(option.value)"
            >
              {{ option.label }}
            </button>
          </div>
          <span class="count-pill"
            >本周完成
            {{ formatNumber(workloadKpi.week_completed_count) }} 单</span
          >
          <span class="count-pill"
            >本周
            {{ formatNumber(workloadKpi.week_completed_quantity) }} 件</span
          >
        </div>
      </div>

      <MetricGrid class="review-kpi">
        <MetricCard
          label="完成业务单"
          :value="formatNumber(workloadKpi.completed_count)"
          unit="单"
          tone="brand"
          :caption="`${workloadPeriodText}完成量`"
        />
        <MetricCard
          label="完成件数"
          :value="formatNumber(workloadKpi.completed_quantity)"
          unit="件"
          tone="success"
          caption="优先使用实发件数"
        />
        <MetricCard
          label="平均处理时效"
          :value="formatHours(workloadKpi.avg_hours)"
          unit="小时"
          caption="完成时间减开始时间"
        />
        <MetricCard
          label="异常待复盘"
          :value="formatNumber(workloadKpi.issue_count)"
          unit="单"
          tone="warning"
          caption="未归因 / 无明细 / 超时"
        />
      </MetricGrid>

      <div class="review-grid">
        <section class="panel trend-panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">{{ workloadPeriodText }}完成趋势</div>
              <div class="panel-sub">柱形为完成单量，折线为完成件数</div>
            </div>
            <span class="count-pill">完成日口径</span>
          </div>
          <div ref="reviewTrendEl" class="review-chart" />
          <div v-if="!hasWorkloadData" class="chart-empty">暂无已完成数据</div>
        </section>

        <section class="panel handler-panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">人员贡献榜</div>
              <div class="panel-sub">按处理人字段拆分后的参与单量</div>
            </div>
            <span class="count-pill">前 {{ topHandlers.length }}</span>
          </div>

          <div v-if="topHandlers.length > 0" class="leader-list">
            <div
              v-for="(handler, index) in topHandlers"
              :key="`${handler.handler}-${handler.role_key}`"
              class="leader-row"
            >
              <span class="leader-rank mono">{{ index + 1 }}</span>
              <div class="leader-main">
                <div class="leader-name">
                  <span>{{ handler.handler }}</span>
                  <span class="status-badge" data-tone="brand">{{
                    handler.role_name
                  }}</span>
                </div>
                <div class="leader-sub">
                  {{ formatNumber(handler.order_count) }} 单 ·
                  {{ formatNumber(handler.quantity) }} 件 ·
                  {{ formatNumber(handler.sku_line_count) }} 明细行
                </div>
              </div>
            </div>
          </div>
          <div v-else class="block-empty">暂无人员归因数据</div>
        </section>
      </div>

      <div class="review-bottom-grid">
        <section class="panel role-panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">岗位结构</div>
              <div class="panel-sub">
                按配货、打包、发票、物流四类处理人聚合
              </div>
            </div>
          </div>

          <div class="role-list">
            <div
              v-for="role in roleSummary"
              :key="role.role_key"
              class="role-row"
            >
              <div class="role-head">
                <span class="role-name">{{ role.role_name }}</span>
                <span>{{ formatNumber(role.order_count) }} 单</span>
              </div>
              <div class="role-track">
                <span
                  class="role-fill"
                  :style="{ width: roleWidth(role.quantity) }"
                />
              </div>
              <div class="role-foot">
                <span>{{ formatNumber(role.quantity) }} 件</span>
                <span>{{ formatNumber(role.sku_line_count) }} 明细行</span>
                <span v-if="role.missing_handler_count > 0">
                  未归因 {{ formatNumber(role.missing_handler_count) }}
                </span>
              </div>
            </div>
          </div>
        </section>

        <section class="panel issue-panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">复盘清单</div>
              <div class="panel-sub">只提示数据质量和处理时效问题</div>
            </div>
          </div>

          <div class="issue-list">
            <div
              v-for="issue in workloadIssues"
              :key="issue.key"
              class="issue-row"
            >
              <div>
                <div class="issue-label">{{ issue.label }}</div>
                <div class="issue-desc">{{ issue.description }}</div>
              </div>
              <span class="issue-count mono">{{
                formatNumber(issue.count)
              }}</span>
            </div>
          </div>
        </section>
      </div>
    </section>
  </div>
</template>

<style scoped lang="scss">
.warehouse-bi {
  position: relative;
  min-height: 100%;
  padding: 16px 32px 40px;
  isolation: isolate;
}

.refresh-bar {
  position: absolute;
  top: 24px;
  right: 32px;
  z-index: 50;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--brand-600);
  letter-spacing: 0.02em;
  background: var(--surface-panel);
  border: 1px solid var(--brand-600);
  border-radius: 999px;
  box-shadow: 0 2px 8px rgb(10 14 20 / 8%);

  .dot {
    width: 6px;
    height: 6px;
    background: var(--brand-600);
    border-radius: 50%;
    animation: refresh-dot 0.8s ease-in-out infinite alternate;
  }
}

@keyframes refresh-dot {
  from {
    opacity: 0.3;
  }
  to {
    opacity: 1;
  }
}

.refresh-bar-enter-active,
.refresh-bar-leave-active {
  transition:
    opacity 0.2s ease-out,
    transform 0.2s ease-out;
}

.refresh-bar-enter-from,
.refresh-bar-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

.wh-updated,
.scope-pill {
  font-size: 13px;
  color: var(--ink-faint);
  white-space: nowrap;
}

.scope-pill {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  padding: 2px 8px;
  color: var(--ink-muted);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.updated-value {
  color: var(--ink-muted);
  letter-spacing: 0.04em;
}

.wh-kpi {
  margin-bottom: 16px;
}

.board-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 16px;
  align-items: start;
}

.board-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.lane-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(220px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.lane,
.panel {
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.lane-head,
.panel-head {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  justify-content: space-between;
  min-height: 56px;
  padding: 12px 14px;
  background: var(--surface-sunken);
  border-bottom: 1px solid var(--line);
}

.lane-title,
.panel-title {
  font-size: 15px;
  font-weight: 650;
  line-height: 1.35;
  color: var(--ink-strong);
}

.lane-sub,
.panel-sub {
  margin-top: 2px;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.lane-total {
  font-size: 22px;
  font-weight: 750;
  line-height: 1.1;
}

.tone-brand {
  color: var(--brand-600);
}

.tone-warning {
  color: var(--warning);
}

.tone-danger {
  color: var(--danger);
}

.scroll-area {
  scrollbar-color: color-mix(in srgb, var(--ink-faint) 42%, transparent)
    transparent;
  scrollbar-width: thin;

  &::-webkit-scrollbar {
    width: 8px;
    height: 8px;
  }

  &::-webkit-scrollbar-track {
    background: transparent;
  }

  &::-webkit-scrollbar-thumb {
    background: color-mix(in srgb, var(--ink-faint) 34%, transparent);
    border: 2px solid transparent;
    border-radius: 999px;
    background-clip: content-box;
  }

  &::-webkit-scrollbar-thumb:hover {
    background: color-mix(in srgb, var(--ink-muted) 48%, transparent);
    background-clip: content-box;
  }
}

.lane-list {
  display: grid;
  gap: 0;
  max-height: 312px;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.lane-card {
  display: block;
  width: 100%;
  padding: 12px 14px;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-bottom: 1px solid var(--line);
  transition:
    background 0.15s ease-out,
    box-shadow 0.15s ease-out;

  &:last-child {
    border-bottom: 0;
  }

  &:hover,
  &.active {
    background: var(--brand-50);
  }

  &.active {
    box-shadow: inset 3px 0 0 var(--brand-600);
  }
}

.lane-card-top {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
}

.lane-code {
  min-width: 0;
  overflow: hidden;
  font-size: 14px;
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.lane-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
  font-size: 13.5px;
  color: var(--ink-muted);

  span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.lane-date {
  display: block;
  margin-top: 6px;
  font-size: 12px;
  color: var(--ink-faint);
}

.lane-empty,
.block-empty {
  padding: 42px 16px;
  font-size: 13.5px;
  color: var(--ink-faint);
  text-align: center;
}

.status-badge,
.count-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 24px;
  padding: 2px 8px;
  font-size: 13px;
  line-height: 1.3;
  white-space: nowrap;
  background: var(--surface-panel);
  border: 1px solid var(--line-strong);
  border-radius: 999px;
}

.status-badge[data-tone="brand"] {
  color: var(--brand-700);
  background: var(--brand-50);
  border-color: var(--brand-200);
}

.status-badge[data-tone="warning"] {
  color: color-mix(in srgb, var(--warning) 70%, var(--ink-strong));
  background: color-mix(in srgb, var(--warning) 12%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--warning) 35%, var(--line));
}

.status-badge[data-tone="danger"] {
  color: color-mix(in srgb, var(--danger) 76%, var(--ink-strong));
  background: color-mix(in srgb, var(--danger) 10%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--danger) 35%, var(--line));
}

.count-pill {
  color: var(--ink-muted);
  border-radius: var(--radius-md);
}

.sku-panel {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  min-width: 0;
}

.heat-grid {
  display: grid;
  flex: 0 0 auto;
  grid-template-columns: repeat(auto-fit, minmax(196px, 1fr));
  gap: 8px;
  grid-auto-rows: 126px;
  align-content: start;
  height: 414px;
  max-height: 414px;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 12px 16px;
}

.heat-cell {
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
  min-width: 0;
  min-height: 104px;
  padding: 10px 12px;
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.heat-cell[data-level="high"] {
  background: color-mix(in srgb, var(--danger) 8%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--danger) 35%, var(--line));

  .heat-qty {
    color: var(--danger);
  }
}

.heat-cell[data-level="mid"] {
  background: color-mix(in srgb, var(--warning) 9%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--warning) 35%, var(--line));
}

.heat-sku {
  overflow: hidden;
  font-size: 13.5px;
  font-weight: 650;
  line-height: 1.3;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.heat-name {
  display: -webkit-box;
  flex: 1;
  min-height: 36px;
  margin-top: 6px;
  overflow: hidden;
  font-size: 13.5px;
  line-height: 1.35;
  color: var(--ink-muted);
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.heat-foot {
  display: flex;
  gap: 8px;
  align-items: flex-end;
  justify-content: space-between;
  min-height: 22px;
  margin-top: 8px;
}

.heat-store {
  min-width: 0;
  overflow: hidden;
  font-size: 13px;
  line-height: 1.3;
  color: var(--ink-faint);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.heat-qty {
  flex: 0 0 auto;
  font-size: 19px;
  font-weight: 750;
  line-height: 1;
}

.heat-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  justify-content: space-between;
  margin-top: 0;
  padding: 8px 16px;
  font-size: 13px;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border-top: 1px solid var(--line);
}

.inspector {
  position: sticky;
  top: 72px;
}

.inspector-body {
  padding: 16px;
}

.detail-title {
  overflow: hidden;
  font-size: 18px;
  font-weight: 700;
  line-height: 1.3;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detail-sub {
  margin-top: 4px;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.detail-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 16px;
}

.detail-field {
  min-width: 0;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.detail-label {
  font-size: 13px;
  color: var(--ink-muted);
}

.detail-value {
  min-width: 0;
  margin-top: 4px;
  overflow: hidden;
  font-size: 14px;
  font-weight: 650;
  color: var(--ink-strong);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detail-skus {
  margin-top: 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
}

.detail-section-title {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  padding: 9px 10px;
  font-size: 13px;
  font-weight: 650;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border-bottom: 1px solid var(--line);
}

.detail-section-count {
  font-weight: 500;
  color: var(--ink-faint);
}

.detail-sku-list {
  max-height: 304px;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.detail-sku-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  padding: 10px;
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: 0;
  }
}

.detail-sku-code {
  font-weight: 650;
}

.detail-sku-name {
  margin-top: 2px;
  overflow: hidden;
  font-size: 13px;
  color: var(--ink-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detail-sku-qty {
  font-weight: 650;
}

.detail-sku-more {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
  padding: 10px;
  font-size: 13px;
  color: var(--ink-muted);
  background: var(--surface-sunken);
}

.detail-actions {
  margin-top: 16px;
}

.tiny-btn {
  min-height: 32px;
  padding: 5px 10px;
  font-family: var(--font-sans);
  font-size: 13px;
  color: var(--ink-body);
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-md);
}

.review-section {
  margin-top: 18px;
}

.review-toolbar {
  display: flex;
  gap: 16px;
  align-items: flex-end;
  justify-content: space-between;
  padding: 2px 0 12px;
  border-bottom: 1px solid var(--line);
}

.review-title {
  font-size: 17px;
  font-weight: 700;
  line-height: 1.35;
  color: var(--ink-strong);
}

.review-sub {
  margin-top: 3px;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.review-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-end;
}

.period-switch {
  display: inline-flex;
  min-height: 32px;
  padding: 2px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.period-btn {
  min-width: 54px;
  min-height: 26px;
  padding: 3px 9px;
  font-family: var(--font-sans);
  font-size: 13px;
  line-height: 1.3;
  color: var(--ink-muted);
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: calc(var(--radius-md) - 2px);

  &:hover {
    color: var(--ink-strong);
  }

  &.active {
    color: var(--brand-700);
    background: var(--surface-panel);
    box-shadow: inset 0 0 0 1px var(--brand-200);
  }
}

.review-kpi {
  margin: 14px 0 16px;
}

.review-grid,
.review-bottom-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 16px;
  align-items: stretch;
}

.review-bottom-grid {
  grid-template-columns: minmax(0, 1fr) minmax(320px, 0.72fr);
  margin-top: 16px;
}

.trend-panel,
.handler-panel,
.role-panel,
.issue-panel {
  min-width: 0;
}

.trend-panel {
  position: relative;
}

.review-chart {
  height: 280px;
  padding: 8px 10px 14px;
}

.chart-empty {
  position: absolute;
  inset: 56px 0 0;
  display: grid;
  place-items: center;
  font-size: 13.5px;
  color: var(--ink-faint);
  pointer-events: none;
  background: color-mix(in srgb, var(--surface-panel) 72%, transparent);
}

.leader-list {
  display: grid;
  gap: 0;
}

.leader-row {
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr);
  gap: 10px;
  align-items: center;
  min-height: 64px;
  padding: 11px 14px;
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: 0;
  }
}

.leader-rank {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  color: var(--brand-700);
  background: var(--brand-50);
  border: 1px solid var(--brand-200);
  border-radius: var(--radius-md);
}

.leader-main {
  min-width: 0;
}

.leader-name {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;

  > span:first-child {
    min-width: 0;
    overflow: hidden;
    font-size: 14px;
    font-weight: 650;
    color: var(--ink-strong);
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.leader-sub {
  margin-top: 5px;
  overflow: hidden;
  font-size: 12.5px;
  color: var(--ink-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.role-list,
.issue-list {
  display: grid;
  gap: 0;
}

.role-row {
  padding: 13px 14px;
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: 0;
  }
}

.role-head,
.role-foot {
  display: flex;
  gap: 10px;
  align-items: center;
  justify-content: space-between;
}

.role-head {
  font-size: 14px;
  color: var(--ink-strong);
}

.role-name {
  font-weight: 650;
}

.role-track {
  position: relative;
  height: 8px;
  margin: 9px 0;
  overflow: hidden;
  background: var(--surface-sunken);
  border-radius: 999px;
}

.role-fill {
  display: block;
  height: 100%;
  background: var(--brand-600);
  border-radius: inherit;
}

.role-foot {
  justify-content: flex-start;
  font-size: 12.5px;
  color: var(--ink-muted);
}

.issue-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 12px;
  align-items: center;
  min-height: 66px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: 0;
  }
}

.issue-label {
  font-size: 14px;
  font-weight: 650;
  color: var(--ink-strong);
}

.issue-desc {
  margin-top: 3px;
  font-size: 13px;
  color: var(--ink-muted);
}

.issue-count {
  min-width: 40px;
  font-size: 22px;
  font-weight: 750;
  color: var(--warning);
  text-align: right;
}

.mono {
  font-family: var(--font-mono);
}

@media (max-width: 1360px) {
  .board-layout {
    grid-template-columns: 1fr;
  }

  .inspector {
    position: static;
  }

  .review-grid,
  .review-bottom-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 1180px) {
  .lane-grid,
  .heat-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .warehouse-bi {
    padding: 12px 12px 28px;
  }

  .refresh-bar {
    right: 12px;
  }

  .lane-grid,
  .heat-grid,
  .detail-grid {
    grid-template-columns: 1fr;
  }

  .lane-head,
  .panel-head,
  .review-toolbar {
    flex-direction: column;
    align-items: stretch;
  }

  .review-meta {
    justify-content: flex-start;
  }
}
</style>
