<script setup lang="ts">
import {
  computed,
  nextTick,
  onActivated,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import { InfoFilled, Refresh } from "@element-plus/icons-vue";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  fetchOperatorFirstSaleDates,
  fetchProductOpsBi,
  fetchProductOpsWorkflow,
  type ProductOpsBiResponse,
  type ProductOpsWorkflowResponse,
  type ProductOpsTopProduct
} from "@/api/product-ops-bi";

defineOptions({ name: "AmzProductOpsBi" });

const router = useRouter();
const loading = ref(false);
const data = ref<ProductOpsBiResponse | null>(null);
const workflow = ref<ProductOpsWorkflowResponse | null>(null);
const workflowLoading = ref(false);
const workflowFailed = ref(false);
const firstSaleDates = ref<Record<string, string>>({});
const firstSaleDatesLoading = ref(false);
const weeklyDetailVisible = ref(false);
const weeklyDetailTeam = ref("");
const operator = ref("all");
const team = ref("all");
const site = ref("all");
const actionChartEl = ref<HTMLDivElement | null>(null);
const gradeChartEl = ref<HTMLDivElement | null>(null);
let actionChart: ECharts | null = null;
let gradeChart: ECharts | null = null;
let resizeObserver: ResizeObserver | null = null;
let themeObserver: MutationObserver | null = null;
let requestId = 0;

const nf = new Intl.NumberFormat("zh-CN");
const fmt = (value: number | null | undefined) =>
  value === null || value === undefined ? "—" : nf.format(value);
const pct = (value: number | null | undefined) =>
  value === null || value === undefined ? "—" : `${(value * 100).toFixed(1)}%`;
const pointDelta = (
  value: number | null | undefined,
  average: number | null | undefined,
  basis = "人员均值"
) => {
  if (
    value === null ||
    value === undefined ||
    average === null ||
    average === undefined
  )
    return `暂无可比${basis}`;
  const points = (value - average) * 100;
  if (Math.abs(points) < 0.05) return `与${basis}持平`;
  return `${points > 0 ? "高于" : "低于"}${basis} ${Math.abs(points).toFixed(1)} 个百分点`;
};
const riskTone = (
  value: number | null | undefined,
  average: number | null | undefined
) => {
  if (
    value === null ||
    value === undefined ||
    average === null ||
    average === undefined
  )
    return "";
  return value > average ? "above-average" : "below-average";
};

type OperatorRiskRow = ProductOpsBiResponse["operators"][number] & {
  riskCount: number;
};
type TeamRiskRow = ProductOpsBiResponse["teams"][number] & {
  riskCount: number;
};
type WeeklyFocusGroup =
  ProductOpsWorkflowResponse["weeklyFocus"]["groups"][number];
type WeeklyFocusItem = WeeklyFocusGroup["items"][number];

const weeklyDetailGroup = computed(() =>
  workflow.value?.weeklyFocus.groups.find(
    item => item.team === weeklyDetailTeam.value
  )
);
const weeklyPendingTeams = computed(
  () =>
    workflow.value?.weeklyFocus.groups.filter(item => item.remaining > 0)
      .length || 0
);
const weeklyPendingOperators = (group: WeeklyFocusGroup) =>
  [
    ...new Set(
      group.items
        .filter(item => item.currentPending)
        .map(item => item.operator)
        .filter(Boolean)
    )
  ].sort((left, right) => left.localeCompare(right, "zh-CN"));

const sortRiskValue = (value: number | null | undefined) => value ?? -1;
const compareRiskRows = (left: OperatorRiskRow, right: OperatorRiskRow) =>
  right.riskCount - left.riskCount ||
  sortRiskValue(right.agedOver90Rate) - sortRiskValue(left.agedOver90Rate) ||
  sortRiskValue(right.clearanceInventoryRate) -
    sortRiskValue(left.clearanceInventoryRate) ||
  sortRiskValue(right.clearanceSkuRate) -
    sortRiskValue(left.clearanceSkuRate) ||
  right.inventory - left.inventory ||
  left.operator.localeCompare(right.operator, "zh-CN");
const compareRiskRowsAscending = (
  left: OperatorRiskRow,
  right: OperatorRiskRow
) => -compareRiskRows(left, right);

const riskRows = computed<OperatorRiskRow[]>(() => {
  if (!data.value) return [];
  const benchmarks = data.value.benchmarks;
  const isAbove = (
    value: number | null | undefined,
    average: number | null | undefined
  ) =>
    value !== null &&
    value !== undefined &&
    average !== null &&
    average !== undefined &&
    value > average;
  return data.value.operators
    .map(row => ({
      ...row,
      riskCount: [
        isAbove(
          row.clearanceSkuRate,
          benchmarks.clearanceSku.operatorAverageRate
        ),
        isAbove(
          row.clearanceInventoryRate,
          benchmarks.clearanceInventory.operatorAverageRate
        ),
        isAbove(row.agedOver90Rate, benchmarks.agedOver90.operatorAverageRate)
      ].filter(Boolean).length
    }))
    .sort(compareRiskRows);
});

const teamRiskRows = computed<TeamRiskRow[]>(() => {
  if (!data.value) return [];
  const benchmarks = data.value.benchmarks;
  const isAbove = (
    value: number | null | undefined,
    overall: number | null | undefined
  ) =>
    value !== null &&
    value !== undefined &&
    overall !== null &&
    overall !== undefined &&
    value > overall;
  return data.value.teams
    .map(row => ({
      ...row,
      riskCount: [
        isAbove(row.clearanceSkuRate, benchmarks.clearanceSku.overallRate),
        isAbove(
          row.clearanceInventoryRate,
          benchmarks.clearanceInventory.overallRate
        ),
        isAbove(row.agedOver90Rate, benchmarks.agedOver90.overallRate)
      ].filter(Boolean).length
    }))
    .sort(
      (left, right) =>
        right.riskCount - left.riskCount ||
        sortRiskValue(right.agedOver90Rate) -
          sortRiskValue(left.agedOver90Rate) ||
        sortRiskValue(right.clearanceInventoryRate) -
          sortRiskValue(left.clearanceInventoryRate) ||
        sortRiskValue(right.clearanceSkuRate) -
          sortRiskValue(left.clearanceSkuRate) ||
        right.inventory - left.inventory ||
        left.team.localeCompare(right.team, "zh-CN")
    );
});

const subtitle = computed(() =>
  data.value?.asOf
    ? `等级快照 ${data.value.asOf} · 排名按 A/S 在售链接数，不混算不同类目 BSR`
    : "动作执行、人员等级、品类专长与站点优势"
);

async function loadData() {
  const id = ++requestId;
  loading.value = true;
  void loadWorkflow(id);
  try {
    const result = await fetchProductOpsBi({
      operator: operator.value,
      team: team.value,
      site: site.value
    });
    if (id !== requestId) return;
    data.value = result;
    await nextTick();
    renderCharts();
  } catch (error: any) {
    if (id !== requestId) return;
    ElMessage.error(error?.response?.data?.detail || "产品经营分析加载失败");
  } finally {
    if (id === requestId) loading.value = false;
  }
}

async function loadWorkflow(id: number) {
  workflow.value = null;
  workflowFailed.value = false;
  workflowLoading.value = true;
  try {
    const result = await fetchProductOpsWorkflow({
      operator: operator.value,
      team: team.value
    });
    if (id !== requestId) return;
    workflow.value = result;
  } catch {
    if (id === requestId) workflowFailed.value = true;
  } finally {
    if (id === requestId) workflowLoading.value = false;
  }
}

function cssVar(name: string, fallback: string) {
  return (
    getComputedStyle(document.documentElement).getPropertyValue(name).trim() ||
    fallback
  );
}

// canvas 不认 color-mix():S 级色照 ops-terminal .grade-badge(brand-600 60% + danger)在这里算
function mixHex(a: string, b: string, weight: number) {
  const rgb = (hex: string) =>
    [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
  const [x, y] = [rgb(a), rgb(b)];
  return `rgb(${x.map((v, i) => Math.round(v * weight + y[i] * (1 - weight))).join(",")})`;
}

function renderCharts() {
  if (!data.value || !actionChartEl.value || !gradeChartEl.value) return;
  actionChart ||= echarts.init(actionChartEl.value);
  gradeChart ||= echarts.init(gradeChartEl.value);
  const textColor = cssVar("--ink-body", "#3a4152");
  const gridLine = cssVar("--line", "#e5e8ed");
  const actions = data.value.actions;
  actionChart.setOption({
    animationDuration: 300,
    color: [
      cssVar("--success", "#0f9d58"),
      cssVar("--surface-inset", "#e5e8ed")
    ],
    textStyle: { fontSize: 14 },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    legend: {
      data: ["已跟进", "待跟进"],
      textStyle: { color: textColor, fontSize: 14 }
    },
    grid: { left: 76, right: 24, top: 42, bottom: 24 },
    xAxis: {
      type: "value",
      axisLabel: { color: textColor, fontSize: 14 },
      splitLine: { lineStyle: { color: gridLine } }
    },
    yAxis: {
      type: "category",
      data: actions.map(x => x.action),
      axisLabel: { color: textColor, fontSize: 14 }
    },
    series: [
      {
        name: "已跟进",
        type: "bar",
        stack: "all",
        data: actions.map(x => x.tracked),
        barWidth: 18
      },
      {
        name: "待跟进",
        type: "bar",
        stack: "all",
        data: actions.map(x => x.pending),
        barWidth: 18
      }
    ]
  });

  const people = data.value.operators.slice(0, 12).reverse();
  const brand = cssVar("--brand-600", "#024eba");
  const danger = cssVar("--danger", "#e0433c");
  // 与 ops-terminal 等级徽章同一映射:S 精品 / A 成功 / B 品牌 / C 警示 / D 危险
  const gradeColors: Record<string, string> = {
    S: mixHex(brand, danger, 0.6),
    A: cssVar("--success", "#0f9d58"),
    B: brand,
    C: cssVar("--warning", "#e8a93b"),
    D: danger
  };
  gradeChart.setOption({
    animationDuration: 300,
    textStyle: { fontSize: 14 },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    legend: {
      data: ["S", "A", "B", "C", "D"],
      textStyle: { color: textColor, fontSize: 14 }
    },
    grid: { left: 78, right: 24, top: 42, bottom: 24 },
    xAxis: {
      type: "value",
      axisLabel: { color: textColor, fontSize: 14 },
      splitLine: { lineStyle: { color: gridLine } }
    },
    yAxis: {
      type: "category",
      data: people.map(x => x.operator),
      axisLabel: { color: textColor, fontSize: 14 }
    },
    series: ["S", "A", "B", "C", "D"].map(grade => ({
      name: grade,
      type: "bar",
      stack: "grade",
      data: people.map(x => x.grades[grade] || 0),
      itemStyle: { color: gradeColors[grade] },
      barWidth: 16
    }))
  });
}

function openProduct(product: ProductOpsTopProduct) {
  router.push({
    path: "/ops-terminal/product",
    query: {
      sid: product.sid,
      asin: product.asin,
      sellerSku: product.sellerSku,
      localSku: product.localSku,
      shop: product.shop,
      returnPath: "/amz/product-ops-bi"
    }
  });
}

function openWeeklyDetail(group: WeeklyFocusGroup) {
  weeklyDetailTeam.value = group.team;
  weeklyDetailVisible.value = true;
}

function openWeeklyProduct(product: WeeklyFocusItem) {
  router.push({
    path: "/ops-terminal/product",
    query: {
      sid: product.sid,
      asin: product.asin,
      sellerSku: product.sellerSku,
      localSku: product.localSku,
      shop: product.shop,
      returnPath: "/amz/product-ops-bi"
    }
  });
}

// 与产品诊断 / 产品经营工作台同一套动作色(index.scss --act-*)
const ACTION_COLOR_KEY: Record<string, string> = {
  强制清仓: "force",
  止损清仓: "stop",
  优化广告: "ad",
  观察: "watch",
  加码: "push"
};

function weeklyKindLabel(kind: string) {
  return (
    {
      promotion: "推广机会",
      ads: "紧急止损",
      supply: "补货处理"
    }[kind] || "其他"
  );
}

function weeklyStatusLabel(status: WeeklyFocusItem["status"]) {
  return {
    remaining: "待判断",
    completed: "本周已处理",
    reopened: "需再次判断",
    other: "已转其他状态"
  }[status];
}

function shopSiteSummary(row: ProductOpsBiResponse["operators"][number]) {
  const shops = row.shopSites.map(item => item.shop);
  const sites = [...new Set(row.shopSites.map(item => item.site))];
  const shopText =
    shops.length > 2
      ? `${shops.slice(0, 2).join("、")} 等 ${shops.length} 店`
      : shops.join("、");
  return `${shopText || "—"}${sites.length ? ` · ${sites.join("/")}` : ""}`;
}

function shopSiteDetail(row: ProductOpsBiResponse["operators"][number]) {
  return row.shopSites
    .map(
      item =>
        `${item.shop} · ${item.site}${item.country ? `/${item.country}` : ""}`
    )
    .join("；");
}

async function loadOperatorFirstSaleDates() {
  if (firstSaleDatesLoading.value || Object.keys(firstSaleDates.value).length)
    return;
  firstSaleDatesLoading.value = true;
  try {
    firstSaleDates.value = await fetchOperatorFirstSaleDates();
  } catch {
    firstSaleDates.value = {};
  } finally {
    firstSaleDatesLoading.value = false;
  }
}

watch([operator, team, site], () => void loadData());

onMounted(() => {
  void loadData();
  void loadOperatorFirstSaleDates();
  resizeObserver = new ResizeObserver(() => {
    actionChart?.resize();
    gradeChart?.resize();
  });
  if (actionChartEl.value) resizeObserver.observe(actionChartEl.value);
  if (gradeChartEl.value) resizeObserver.observe(gradeChartEl.value);
  themeObserver = new MutationObserver(() => renderCharts());
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class"]
  });
});

onActivated(() => {
  actionChart?.resize();
  gradeChart?.resize();
});

onBeforeUnmount(() => {
  requestId++;
  resizeObserver?.disconnect();
  themeObserver?.disconnect();
  actionChart?.dispose();
  gradeChart?.dispose();
});
</script>

<template>
  <div v-loading="loading" class="product-ops-bi">
    <PageHeader title="产品经营分析" :subtitle="subtitle">
      <el-select v-model="team" class="filter" aria-label="小组筛选">
        <el-option label="全部小组" value="all" />
        <el-option
          v-for="item in data?.filters.teams || []"
          :key="item"
          :label="item"
          :value="item"
        />
      </el-select>
      <el-select
        v-model="operator"
        class="filter"
        aria-label="运营筛选"
        filterable
      >
        <el-option label="全部运营" value="all" />
        <el-option
          v-for="item in data?.filters.operators || []"
          :key="item"
          :label="item"
          :value="item"
        />
      </el-select>
      <el-select v-model="site" class="filter small" aria-label="站点筛选">
        <el-option label="全部站点" value="all" />
        <el-option
          v-for="item in data?.filters.sites || []"
          :key="item"
          :label="item"
          :value="item"
        />
      </el-select>
      <el-button :icon="Refresh" :loading="loading" @click="loadData"
        >刷新</el-button
      >
    </PageHeader>

    <template v-if="data">
      <MetricGrid>
        <MetricCard
          label="在售链接"
          :value="fmt(data.kpis.products)"
          unit="个"
          :caption="`${data.kpis.operators} 位运营`"
        />
        <MetricCard
          label="A / S 级链接"
          :value="fmt(data.kpis.highGradeProducts)"
          unit="个"
          tone="success"
          caption="人员排名按该数量排序"
        />
        <MetricCard
          label="周重点待判断"
          :value="workflowLoading ? '…' : fmt(workflow?.stateCounts.pending)"
          unit="个"
          :caption="
            workflowFailed
              ? '产品经营状态加载失败'
              : workflow
                ? `推广 ${workflow.pendingBreakdown.promotion} · 止损 ${workflow.pendingBreakdown.stopLoss} · 补货 ${workflow.pendingBreakdown.supply} · 其他 ${workflow.pendingBreakdown.other}`
                : '正在读取产品经营队列'
          "
          tone="danger"
        />
        <MetricCard
          label="跟踪中"
          :value="workflowLoading ? '…' : fmt(workflow?.stateCounts.tracking)"
          unit="个"
          caption="已保存判断，复盘日期尚未到"
          tone="success"
        />
        <MetricCard
          label="到期复盘"
          :value="workflowLoading ? '…' : fmt(workflow?.stateCounts.review)"
          unit="个"
          caption="复盘日期已到或等级发生变化"
          tone="warning"
        />
        <MetricCard
          label="清仓库存跟进"
          :value="`${fmt(data.kpis.clearanceTrackedInventory)} / ${fmt(data.kpis.clearanceInventory)}`"
          unit="件"
          :caption="`${data.kpis.clearanceTracked} / ${data.kpis.clearanceProducts} 个链接有记录`"
          tone="danger"
        />
      </MetricGrid>
      <p v-if="workflow" class="weekly-focus-rule">
        名单每周一生成，待判断预分析与状态每天更新；每位运营每周最多 10
        个（推广最多 5 个、紧急止损最多 5
        个），候选不足或当周完成后均不补位。“跟踪中”是已完成判断、等待复盘的产品。
      </p>
      <p v-if="site !== 'all'" class="workflow-scope-note">
        产品经营状态按当前小组和运营统计；站点筛选只影响本页等级、动作和库存指标。
      </p>

      <section
        v-if="!workflow"
        class="panel weekly-focus-panel"
        :aria-busy="workflowLoading"
      >
        <div class="panel-head">
          <div>
            <h3>周重点执行</h3>
            <p role="status" aria-live="polite">
              {{
                workflowFailed
                  ? '状态数据加载失败，请重试；不代表没有待处理任务。'
                  : '正在加载产品经营状态，请稍候…'
              }}
            </p>
          </div>
          <el-button
            v-if="workflowFailed"
            :icon="Refresh"
            @click="loadWorkflow(requestId)"
          >
            重试
          </el-button>
        </div>
        <el-skeleton v-if="workflowLoading" :rows="4" />
      </section>
      <section v-if="workflow" class="panel weekly-focus-panel">
        <div class="panel-head">
          <div>
            <h3>周重点执行</h3>
            <p>
              当前待判断含仍在 14
              天周期内的跨周任务；本周已处理按本周保存过判断统计
            </p>
          </div>
          <span v-if="workflow.weeklyFocus.weekStart" class="weekly-period">
            本周 {{ workflow.weeklyFocus.weekStart }} 起
          </span>
        </div>
        <div v-if="workflow.weeklyFocus.total" class="weekly-summary">
          <article>
            <span>本周入选</span>
            <strong>{{ fmt(workflow.weeklyFocus.total) }}</strong>
          </article>
          <article>
            <span>已经处理</span>
            <strong class="success">{{
              fmt(workflow.weeklyFocus.completed)
            }}</strong>
          </article>
          <article>
            <span>当前周重点待判断</span>
            <strong class="danger">{{
              fmt(workflow.weeklyFocus.remaining)
            }}</strong>
          </article>
          <article>
            <span>仍未完成的小组</span>
            <strong>{{ fmt(weeklyPendingTeams) }}</strong>
          </article>
        </div>
        <p v-if="workflow.weeklyFocus.reopened" class="weekly-overlap-note">
          其中 {{ fmt(workflow.weeklyFocus.reopened) }}
          个产品本周已处理过，但因状态变化再次进入待判断；因此“本周已处理”和“当前待判断”存在交叉。
        </p>
        <el-table
          v-if="workflow.weeklyFocus.groups.length"
          :data="workflow.weeklyFocus.groups"
          class="weekly-team-table"
          stripe
        >
          <el-table-column prop="team" label="小组" min-width="130" />
          <el-table-column label="未处理待判断运营" min-width="220">
            <template #default="{ row }">
              {{ weeklyPendingOperators(row).join("、") || "—" }}
            </template>
          </el-table-column>
          <el-table-column
            prop="total"
            label="本周入选"
            width="110"
            align="right"
          />
          <el-table-column
            prop="completed"
            label="已经处理"
            width="110"
            align="right"
          >
            <template #default="{ row }">
              <strong class="success">{{ fmt(row.completed) }}</strong>
            </template>
          </el-table-column>
          <el-table-column
            prop="remaining"
            label="当前待判断"
            width="125"
            align="right"
          >
            <template #default="{ row }">
              <strong :class="row.remaining ? 'danger' : 'success'">
                {{ fmt(row.remaining) }}
              </strong>
            </template>
          </el-table-column>
          <el-table-column label="完成率" min-width="170">
            <template #default="{ row }">
              <div class="weekly-progress">
                <el-progress
                  :percentage="Math.round((row.completionRate || 0) * 100)"
                  :stroke-width="7"
                  :show-text="false"
                />
                <span>{{ pct(row.completionRate) }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="明细" width="105" align="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openWeeklyDetail(row)">
                查看明细
              </el-button>
            </template>
          </el-table-column>
        </el-table>
        <EmptyState
          v-else
          title="本周暂无周重点名单"
          description="当前小组和运营范围内尚未生成本周名单。"
        />
      </section>

      <section class="panel benchmark-panel">
        <div class="panel-head">
          <div>
            <h3>经营风险平均水平</h3>
            <p>
              整体占比按数量加权；人员均值为算术平均，人员中位数为排序后的中间值
            </p>
          </div>
        </div>
        <div class="benchmark-grid">
          <article class="benchmark-cell">
            <span>止损清仓链接占比</span>
            <strong>{{ pct(data.benchmarks.clearanceSku.overallRate) }}</strong>
            <small
              >{{ fmt(data.benchmarks.clearanceSku.numerator) }} /
              {{ fmt(data.benchmarks.clearanceSku.denominator) }} 个在售链接 ·
              人员均值
              {{ pct(data.benchmarks.clearanceSku.operatorAverageRate) }} ｜
              人员中位数
              {{ pct(data.benchmarks.clearanceSku.operatorMedianRate) }}</small
            >
          </article>
          <article class="benchmark-cell">
            <span>止损清仓库存占比</span>
            <strong>{{
              pct(data.benchmarks.clearanceInventory.overallRate)
            }}</strong>
            <small
              >{{ fmt(data.benchmarks.clearanceInventory.numerator) }} /
              {{ fmt(data.benchmarks.clearanceInventory.denominator) }} 件 ·
              人员均值
              {{ pct(data.benchmarks.clearanceInventory.operatorAverageRate) }}
              ｜ 人员中位数
              {{
                pct(data.benchmarks.clearanceInventory.operatorMedianRate)
              }}</small
            >
          </article>
          <article class="benchmark-cell">
            <span>90 天以上库存占比</span>
            <strong>{{ pct(data.benchmarks.agedOver90.overallRate) }}</strong>
            <small
              >{{ fmt(data.benchmarks.agedOver90.numerator) }} /
              {{ fmt(data.benchmarks.agedOver90.denominator) }} 件 · 人员均值
              {{ pct(data.benchmarks.agedOver90.operatorAverageRate) }} ｜
              人员中位数
              {{ pct(data.benchmarks.agedOver90.operatorMedianRate) }} ｜
              非零人员中位数
              {{ pct(data.benchmarks.agedOver90.nonZeroOperatorMedianRate) }} ｜
              有超龄库存
              {{ fmt(data.benchmarks.agedOver90.positiveOperatorCount) }}/{{
                fmt(data.benchmarks.agedOver90.validOperatorCount)
              }}
              人</small
            >
          </article>
        </div>
      </section>

      <section class="panel table-panel">
        <div class="panel-head">
          <div>
            <h3>小组风险指标对比</h3>
            <p>
              小组占比按链接数和 FBA
              可售库存件数加权汇总；风险项表示高于当前公司整体水平
            </p>
          </div>
        </div>
        <el-table :data="teamRiskRows" stripe>
          <el-table-column prop="team" min-width="120" fixed>
            <template #header>
              <span class="column-header">
                <span>小组</span>
                <el-tooltip
                  content="按当前在售链接所属的运营小组汇总"
                  placement="top"
                >
                  <el-icon class="header-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </span>
            </template>
          </el-table-column>
          <el-table-column
            prop="riskCount"
            label="风险项"
            width="90"
            sortable
            fixed
          >
            <template #default="{ row }">
              <span :class="['risk-count', { 'is-risk': row.riskCount > 0 }]"
                >{{ row.riskCount }} 项</span
              >
            </template>
          </el-table-column>
          <el-table-column prop="operators" width="110" align="right">
            <template #header>
              <span class="column-header align-right">
                <span>运营人数</span>
                <el-tooltip
                  content="该小组当前拥有在售链接的运营人数"
                  placement="top"
                >
                  <el-icon class="header-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </span>
            </template>
            <template #default="{ row }">{{ fmt(row.operators) }}</template>
          </el-table-column>
          <el-table-column prop="total" width="135" align="right">
            <template #header>
              <span class="column-header align-right">
                <span>全部在售链接</span>
                <el-tooltip
                  content="该小组当前状态为在售且未删除的 Listing 链接数"
                  placement="top"
                >
                  <el-icon class="header-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </span>
            </template>
            <template #default="{ row }">{{ fmt(row.total) }}</template>
          </el-table-column>
          <el-table-column prop="clearanceSkuRate" min-width="215" sortable>
            <template #header>
              <div class="risk-header">
                <span class="column-header">
                  <span>止损清仓链接</span>
                  <el-tooltip
                    content="小组止损清仓链接数 ÷ 小组全部在售链接数"
                    placement="top"
                  >
                    <el-icon class="header-help"><InfoFilled /></el-icon>
                  </el-tooltip>
                </span>
                <small
                  >公司整体
                  {{ pct(data.benchmarks.clearanceSku.overallRate) }}</small
                >
              </div>
            </template>
            <template #default="{ row }">
              <div class="risk-cell">
                <strong
                  >{{ fmt(row.clearanceProducts) }} / {{ fmt(row.total) }} ·
                  {{ pct(row.clearanceSkuRate) }}</strong
                >
                <small
                  :class="
                    riskTone(
                      row.clearanceSkuRate,
                      data.benchmarks.clearanceSku.overallRate
                    )
                  "
                >
                  {{
                    pointDelta(
                      row.clearanceSkuRate,
                      data.benchmarks.clearanceSku.overallRate,
                      "公司整体"
                    )
                  }}
                </small>
              </div>
            </template>
          </el-table-column>
          <el-table-column
            prop="clearanceInventoryRate"
            min-width="230"
            sortable
          >
            <template #header>
              <div class="risk-header">
                <span class="column-header">
                  <span>止损清仓库存</span>
                  <el-tooltip
                    content="小组止损清仓库存 ÷ 小组全部 FBA 可售库存"
                    placement="top"
                  >
                    <el-icon class="header-help"><InfoFilled /></el-icon>
                  </el-tooltip>
                </span>
                <small
                  >公司整体
                  {{
                    pct(data.benchmarks.clearanceInventory.overallRate)
                  }}</small
                >
              </div>
            </template>
            <template #default="{ row }">
              <div class="risk-cell">
                <strong
                  >{{ fmt(row.clearanceInventory) }} /
                  {{ fmt(row.inventory) }} 件 ·
                  {{ pct(row.clearanceInventoryRate) }}</strong
                >
                <small
                  :class="
                    riskTone(
                      row.clearanceInventoryRate,
                      data.benchmarks.clearanceInventory.overallRate
                    )
                  "
                >
                  {{
                    pointDelta(
                      row.clearanceInventoryRate,
                      data.benchmarks.clearanceInventory.overallRate,
                      "公司整体"
                    )
                  }}
                </small>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="agedOver90Rate" min-width="230" sortable>
            <template #header>
              <div class="risk-header">
                <span class="column-header">
                  <span>90 天以上库存</span>
                  <el-tooltip
                    content="小组 FBA 库龄 91 天及以上库存 ÷ 小组全部 FBA 可售库存"
                    placement="top"
                  >
                    <el-icon class="header-help"><InfoFilled /></el-icon>
                  </el-tooltip>
                </span>
                <small
                  >公司整体
                  {{ pct(data.benchmarks.agedOver90.overallRate) }}</small
                >
              </div>
            </template>
            <template #default="{ row }">
              <div class="risk-cell">
                <strong
                  >{{ fmt(row.agedOver90) }} / {{ fmt(row.inventory) }} 件 ·
                  {{ pct(row.agedOver90Rate) }}</strong
                >
                <small
                  :class="
                    riskTone(
                      row.agedOver90Rate,
                      data.benchmarks.agedOver90.overallRate
                    )
                  "
                >
                  {{
                    pointDelta(
                      row.agedOver90Rate,
                      data.benchmarks.agedOver90.overallRate,
                      "公司整体"
                    )
                  }}
                </small>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </section>

      <section class="panel table-panel">
        <div class="panel-head">
          <div>
            <h3>人员风险指标对比</h3>
            <p>
              默认按风险项数、90
              天以上库存、止损清仓库存、止损清仓链接降序；点击表头可排序
            </p>
          </div>
        </div>
        <el-table
          :data="riskRows"
          :default-sort="{ prop: 'riskCount', order: 'descending' }"
          stripe
          max-height="520"
        >
          <el-table-column prop="operator" min-width="100" fixed>
            <template #header>
              <span class="column-header">
                <span>运营</span>
                <el-tooltip
                  content="当前在售链接归属的运营人员"
                  placement="top"
                >
                  <el-icon class="header-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </span>
            </template>
          </el-table-column>
          <el-table-column
            prop="riskCount"
            label="风险项"
            width="90"
            sortable
            fixed
            :sort-method="compareRiskRowsAscending"
          >
            <template #header>
              <span class="column-header">
                <span>风险项</span>
                <el-tooltip
                  content="三项风险指标中高于当前人员均值的项目数；默认按风险项及风险占比降序"
                  placement="top"
                >
                  <el-icon class="header-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </span>
            </template>
            <template #default="{ row }">
              <span :class="['risk-count', { 'is-risk': row.riskCount > 0 }]"
                >{{ row.riskCount }} 项</span
              >
            </template>
          </el-table-column>
          <el-table-column min-width="230" fixed>
            <template #header>
              <span class="column-header">
                <span>店铺 / 站点</span>
                <el-tooltip
                  content="按当前在售链接汇总店铺；站点为 UK、DE、AU 等商城国家代码"
                  placement="top"
                >
                  <el-icon class="header-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </span>
            </template>
            <template #default="{ row }">
              <el-tooltip
                :content="shopSiteDetail(row)"
                placement="top-start"
                :disabled="row.shopSites.length === 0"
              >
                <span class="shop-site-cell">{{ shopSiteSummary(row) }}</span>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column width="120" fixed>
            <template #header>
              <span class="column-header">
                <span>开售日期</span>
                <el-tooltip
                  content="该运营首次产生亚马逊订单的日期；无有效记录时显示为 —"
                  placement="top"
                >
                  <el-icon class="header-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </span>
            </template>
            <template #default="{ row }">
              <span class="first-sale-date">{{
                firstSaleDates[row.operator] ||
                (firstSaleDatesLoading ? "读取中" : "—")
              }}</span>
            </template>
          </el-table-column>
          <el-table-column width="135" align="right">
            <template #header>
              <span class="column-header align-right">
                <span>全部在售链接</span>
                <el-tooltip
                  content="该运营当前状态为在售且未删除的 Listing 链接数"
                  placement="top"
                >
                  <el-icon class="header-help"><InfoFilled /></el-icon>
                </el-tooltip>
              </span>
            </template>
            <template #default="{ row }">{{ fmt(row.total) }}</template>
          </el-table-column>
          <el-table-column prop="clearanceSkuRate" min-width="205" sortable>
            <template #header>
              <div class="risk-header">
                <span class="column-header">
                  <span>止损清仓链接</span>
                  <el-tooltip
                    content="系统诊断为止损清仓的在售链接数 ÷ 该运营全部在售链接数"
                    placement="top"
                  >
                    <el-icon class="header-help"><InfoFilled /></el-icon>
                  </el-tooltip>
                </span>
                <small
                  >人员均值
                  {{
                    pct(data.benchmarks.clearanceSku.operatorAverageRate)
                  }}</small
                >
              </div>
            </template>
            <template #default="{ row }">
              <div class="risk-cell">
                <strong
                  >{{ row.clearanceProducts }} / {{ row.total }} ·
                  {{ pct(row.clearanceSkuRate) }}</strong
                >
                <small
                  :class="
                    riskTone(
                      row.clearanceSkuRate,
                      data.benchmarks.clearanceSku.operatorAverageRate
                    )
                  "
                >
                  {{
                    pointDelta(
                      row.clearanceSkuRate,
                      data.benchmarks.clearanceSku.operatorAverageRate
                    )
                  }}
                </small>
              </div>
            </template>
          </el-table-column>
          <el-table-column
            prop="clearanceInventoryRate"
            min-width="220"
            sortable
          >
            <template #header>
              <div class="risk-header">
                <span class="column-header">
                  <span>止损清仓库存</span>
                  <el-tooltip
                    content="止损清仓链接的 FBA 可售库存 ÷ 该运营全部 FBA 可售库存"
                    placement="top"
                  >
                    <el-icon class="header-help"><InfoFilled /></el-icon>
                  </el-tooltip>
                </span>
                <small
                  >人员均值
                  {{
                    pct(data.benchmarks.clearanceInventory.operatorAverageRate)
                  }}</small
                >
              </div>
            </template>
            <template #default="{ row }">
              <div class="risk-cell">
                <strong
                  >{{ fmt(row.clearanceInventory) }} /
                  {{ fmt(row.inventory) }} 件 ·
                  {{ pct(row.clearanceInventoryRate) }}</strong
                >
                <small
                  :class="
                    riskTone(
                      row.clearanceInventoryRate,
                      data.benchmarks.clearanceInventory.operatorAverageRate
                    )
                  "
                >
                  {{
                    pointDelta(
                      row.clearanceInventoryRate,
                      data.benchmarks.clearanceInventory.operatorAverageRate
                    )
                  }}
                </small>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="agedOver90Rate" min-width="220" sortable>
            <template #header>
              <div class="risk-header">
                <span class="column-header">
                  <span>90 天以上库存</span>
                  <el-tooltip
                    content="FBA 库龄 91 天及以上库存 ÷ 该运营全部 FBA 可售库存"
                    placement="top"
                  >
                    <el-icon class="header-help"><InfoFilled /></el-icon>
                  </el-tooltip>
                </span>
                <small
                  >人员均值
                  {{
                    pct(data.benchmarks.agedOver90.operatorAverageRate)
                  }}</small
                >
              </div>
            </template>
            <template #default="{ row }">
              <div class="risk-cell">
                <strong
                  >{{ fmt(row.agedOver90) }} / {{ fmt(row.inventory) }} 件 ·
                  {{ pct(row.agedOver90Rate) }}</strong
                >
                <small
                  :class="
                    riskTone(
                      row.agedOver90Rate,
                      data.benchmarks.agedOver90.operatorAverageRate
                    )
                  "
                >
                  {{
                    pointDelta(
                      row.agedOver90Rate,
                      data.benchmarks.agedOver90.operatorAverageRate
                    )
                  }}
                </small>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </section>

      <div class="chart-grid">
        <section class="panel">
          <div class="panel-head">
            <div>
              <h3>执行动作跟踪</h3>
              <p>
                五类是系统诊断建议（与产品诊断同名同序），可与待判断、跟踪中、到期复盘交叉；有经营动作记录或周重点已完成才计为已跟进
              </p>
            </div>
          </div>
          <div ref="actionChartEl" class="chart" />
          <div class="action-strip">
            <div
              v-for="item in data.actions"
              :key="item.action"
              class="action-cell"
            >
              <strong
                :class="`act-${ACTION_COLOR_KEY[item.action] || 'watch'}`"
                >{{ item.action }}</strong
              >
              <span>{{ item.tracked }} / {{ item.total }} 已跟进</span>
              <small
                v-if="item.action === '强制清仓' || item.action === '止损清仓'"
                >库存 {{ fmt(item.trackedInventory) }} /
                {{ fmt(item.inventory) }} 件</small
              >
            </div>
          </div>
        </section>
        <section class="panel">
          <div class="panel-head">
            <div>
              <h3>运营在售链接等级分布</h3>
              <p>展示 A/S 在售链接数排名前 12 位及其完整等级构成</p>
            </div>
          </div>
          <div ref="gradeChartEl" class="chart" />
        </section>
      </div>

      <section class="panel table-panel">
        <div class="panel-head">
          <div>
            <h3>人员经营排名与品类专长</h3>
            <p>排名只按 A/S 在售链接数量；“擅长品类”按亚马逊大类统计</p>
          </div>
        </div>
        <el-table :data="data.operators" stripe max-height="520">
          <el-table-column prop="rank" label="排名" width="68" align="center" />
          <el-table-column prop="operator" label="运营" min-width="100" fixed />
          <el-table-column label="等级数量" min-width="250">
            <template #default="{ row }">
              <div class="grade-tags">
                <span
                  v-for="grade in ['S', 'A', 'B', 'C', 'D']"
                  :key="grade"
                  :class="`grade grade-${grade.toLowerCase()}`"
                  >{{ grade }} {{ row.grades[grade] || 0 }}</span
                >
              </div>
            </template>
          </el-table-column>
          <el-table-column label="A/S 占比" width="100" align="right">
            <template #default="{ row }">{{ pct(row.highGradeRate) }}</template>
          </el-table-column>
          <el-table-column label="亚马逊擅长品类" min-width="230">
            <template #default="{ row }">
              <span v-if="row.strengths[0]"
                >{{ row.strengths[0].category }} · A/S
                {{ row.strengths[0].highGrade }} · 30天销量
                {{ fmt(row.strengths[0].sales30) }}</span
              >
              <span v-else>—</span>
            </template>
          </el-table-column>
          <el-table-column label="高排名产品" min-width="260">
            <template #default="{ row }">
              <button
                v-if="row.topProducts[0]"
                class="product-link"
                @click="openProduct(row.topProducts[0])"
              >
                {{ row.topProducts[0].localSku || row.topProducts[0].asin }}
                <span v-if="row.topProducts[0].smallRank">
                  · 小类 #{{ fmt(row.topProducts[0].smallRank) }}</span
                >
                <span v-else-if="row.topProducts[0].bigRank">
                  · 大类 #{{ fmt(row.topProducts[0].bigRank) }}</span
                >
              </button>
              <span v-else>—</span>
            </template>
          </el-table-column>
        </el-table>
      </section>

      <section class="panel">
        <div class="panel-head">
          <div>
            <h3>站点优势产品</h3>
            <p>按站点分别展示 A/S 在售链接、销量和类目内 BSR 靠前产品</p>
          </div>
        </div>
        <div class="site-grid">
          <article
            v-for="item in data.sites"
            :key="`${item.site}-${item.country}`"
            class="site-card"
          >
            <div class="site-head">
              <strong>{{ item.site }}</strong
              ><span>{{ item.country || "国家未同步" }}</span>
            </div>
            <div class="site-metrics">
              <span
                ><b>{{ fmt(item.highGrade) }}</b
                >A/S 链接</span
              >
              <span
                ><b>{{ pct(item.highGradeRate) }}</b
                >优质占比</span
              >
              <span
                ><b>{{ fmt(item.sales30) }}</b
                >30天销量</span
              >
            </div>
            <div class="site-products">
              <button
                v-for="product in item.topProducts.slice(0, 5)"
                :key="`${product.sid}-${product.asin}-${product.sellerSku}`"
                @click="openProduct(product)"
              >
                <span>{{ product.localSku || product.asin }}</span>
                <small
                  >{{
                    product.smallCategory ||
                    product.bigCategory ||
                    product.category
                  }}
                  · #{{ fmt(product.smallRank || product.bigRank) }} ·
                  {{ product.operator }}</small
                >
              </button>
              <p v-if="!item.topProducts.length">暂无可比 BSR 数据</p>
            </div>
          </article>
        </div>
      </section>

      <el-drawer
        v-model="weeklyDetailVisible"
        :title="`${weeklyDetailTeam} · 周重点明细`"
        size="760px"
      >
        <div v-if="weeklyDetailGroup" class="weekly-detail-summary">
          <span>本周入选 {{ fmt(weeklyDetailGroup.total) }}</span>
          <span>已经处理 {{ fmt(weeklyDetailGroup.completed) }}</span>
          <span>当前待判断 {{ fmt(weeklyDetailGroup.remaining) }}</span>
        </div>
        <el-table
          v-if="weeklyDetailGroup"
          :data="weeklyDetailGroup.items"
          stripe
          max-height="calc(100vh - 170px)"
        >
          <el-table-column label="状态" width="105">
            <template #default="{ row }">
              <el-tag
                class="weekly-status-tag"
                :type="
                  row.status === 'completed'
                    ? 'success'
                    : row.status === 'reopened'
                      ? 'warning'
                      : row.status === 'other'
                        ? 'info'
                        : 'danger'
                "
                effect="plain"
              >
                {{ weeklyStatusLabel(row.status) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="产品" min-width="215">
            <template #default="{ row }">
              <button class="product-link" @click="openWeeklyProduct(row)">
                {{ row.localSku || row.asin }}
              </button>
              <small class="weekly-product-name">{{ row.name }}</small>
            </template>
          </el-table-column>
          <el-table-column prop="operator" label="运营" width="100" />
          <el-table-column label="类型" width="105">
            <template #default="{ row }">
              {{ weeklyKindLabel(row.kind) }}
            </template>
          </el-table-column>
          <el-table-column label="处理日期" width="115">
            <template #default="{ row }">
              {{ row.completedOn || "—" }}
            </template>
          </el-table-column>
        </el-table>
      </el-drawer>
    </template>
    <EmptyState
      v-else-if="!loading"
      title="暂无产品经营分析数据"
      description="当前权限范围内没有可用等级快照。"
    />
  </div>
</template>

<style scoped lang="scss">
.product-ops-bi {
  min-height: 100%;
  padding: 12px;
  font-size: 14px;
  background: var(--surface-base);
  color: var(--ink-strong);
}
.filter {
  width: 150px;
}
.filter.small {
  width: 124px;
}
.workflow-scope-note {
  margin: 6px 2px 0;
  font-size: 14px;
  color: var(--ink-muted);
}
.weekly-focus-rule {
  margin: 6px 2px 0;
  font-size: 13.5px;
  color: var(--ink-muted);
}
.chart-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 10px;
}
.panel {
  margin-top: 10px;
  padding: 12px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}
.chart-grid .panel {
  margin-top: 0;
}
.panel-head {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 6px;
}
.panel-head h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
}
.panel-head p {
  margin: 2px 0 0;
  font-size: 14px;
  color: var(--ink-muted);
}
.weekly-focus-panel {
  border-top: 3px solid var(--brand-600);
}
.weekly-period {
  flex: 0 0 auto;
  font-family: var(--font-mono);
  font-size: 13.5px;
  color: var(--ink-muted);
}
.weekly-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin-bottom: 8px;
  border-top: 1px solid var(--line);
  border-left: 1px solid var(--line);
}
.weekly-summary article {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}
.weekly-summary span {
  font-size: 14px;
  color: var(--ink-muted);
}
.weekly-summary strong {
  font-family: var(--font-mono);
  font-size: 22px;
}
.weekly-overlap-note {
  padding: 6px 10px;
  margin: 0 0 8px;
  font-size: 13.5px;
  color: var(--ink-muted);
  background: color-mix(in srgb, var(--warning) 8%, var(--surface-panel));
  border-left: 3px solid var(--warning);
}
.success {
  color: var(--success);
}
.weekly-progress {
  display: grid;
  grid-template-columns: minmax(80px, 1fr) 48px;
  gap: 8px;
  align-items: center;
}
.weekly-progress span {
  font-family: var(--font-mono);
  font-size: 13.5px;
  text-align: right;
}
.weekly-detail-summary {
  display: flex;
  gap: 18px;
  padding: 0 0 10px;
  margin-bottom: 4px;
  font-size: 14px;
  color: var(--ink-muted);
  border-bottom: 1px solid var(--line);
}
/* 状态 chip 走门户语义色,不用 Element Plus 默认色 */
.weekly-status-tag.el-tag {
  --tone: var(--ink-muted);
  --el-tag-font-size: 13.5px;
  --el-tag-text-color: color-mix(in srgb, var(--tone) 70%, var(--ink-strong));
  --el-tag-bg-color: color-mix(in srgb, var(--tone) 12%, transparent);
  --el-tag-border-color: color-mix(in srgb, var(--tone) 30%, transparent);
}
.weekly-status-tag.el-tag--success {
  --tone: var(--success);
}
.weekly-status-tag.el-tag--warning {
  --tone: var(--warning);
  --el-tag-text-color: color-mix(
    in srgb,
    var(--warning) 60%,
    var(--ink-strong)
  );
}
.weekly-status-tag.el-tag--danger {
  --tone: var(--danger);
}
.weekly-product-name {
  display: block;
  margin-top: 2px;
  overflow: hidden;
  font-size: 13.5px;
  color: var(--ink-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.benchmark-panel {
  border-top: 3px solid var(--brand-600);
}
.benchmark-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border-top: 1px solid var(--line);
  border-left: 1px solid var(--line);
}
.benchmark-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}
.benchmark-cell span {
  font-size: 14px;
  color: var(--ink-muted);
}
.benchmark-cell strong {
  font-family: var(--font-mono);
  font-size: 26px;
  color: var(--ink-strong);
}
.benchmark-cell small,
.risk-cell small {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.risk-cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.risk-header {
  display: flex;
  flex-direction: column;
  gap: 2px;
  line-height: 1.35;
}
.column-header {
  display: inline-flex;
  gap: 4px;
  align-items: center;
}
.column-header.align-right {
  justify-content: flex-end;
  width: 100%;
}
.header-help {
  flex: 0 0 auto;
  font-size: 13px;
  color: var(--ink-faint);
  cursor: help;
}
.risk-header small {
  font-family: var(--font-mono);
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink-muted);
}
.risk-cell strong {
  font-family: var(--font-mono);
  font-size: 14.5px;
}
.risk-cell .above-average {
  color: var(--danger);
}
.risk-cell .below-average {
  color: var(--success);
}
.risk-count {
  display: inline-flex;
  padding: 2px 6px;
  font-family: var(--font-mono);
  font-size: 14px;
  color: var(--ink-muted);
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}
.risk-count.is-risk {
  color: color-mix(in srgb, var(--danger) 70%, var(--ink-strong));
  background: color-mix(in srgb, var(--danger) 12%, transparent);
  border-color: color-mix(in srgb, var(--danger) 24%, var(--line));
}
.shop-site-cell {
  display: block;
  overflow: hidden;
  color: var(--ink-strong);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.first-sale-date {
  font-family: var(--font-mono);
  color: var(--ink-muted);
}
.chart {
  width: 100%;
  height: 270px;
}
.action-strip {
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  border-top: 1px solid var(--line);
}
.action-cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 8px 10px;
  border-right: 1px solid var(--line);
}
.action-cell:last-child {
  border-right: 0;
}
.action-cell strong {
  font-size: 14.5px;
}

.act-force {
  color: var(--act-force);
}

.act-stop {
  color: var(--act-stop);
}

.act-ad {
  color: var(--act-ad);
}

.act-watch {
  color: var(--act-watch);
}

.act-push {
  color: var(--act-push);
}
.action-cell span {
  font-family: var(--font-mono);
  font-size: 14px;
}
.action-cell small {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.grade-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.grade {
  padding: 1px 5px;
  font-family: var(--font-mono);
  font-size: 13.5px;
  color: color-mix(in srgb, var(--grade-color) 70%, var(--ink-strong));
  background: color-mix(in srgb, var(--grade-color) 12%, transparent);
  border: 1px solid color-mix(in srgb, var(--grade-color) 30%, var(--line));
  border-radius: 3px;
}
/* 等级映射与 ops-terminal .grade-badge 一致 */
.grade-s {
  --grade-color: color-mix(in srgb, var(--brand-600) 60%, var(--danger));
}
.grade-a {
  --grade-color: var(--success);
}
.grade-b {
  --grade-color: var(--brand-600);
}
.grade-c {
  --grade-color: var(--warning);

  color: color-mix(in srgb, var(--warning) 60%, var(--ink-strong));
}
.grade-d {
  --grade-color: var(--danger);
}
.danger {
  color: var(--danger);
}
.product-link {
  padding: 0;
  color: var(--brand-600);
  text-align: left;
  background: none;
  border: 0;
  cursor: pointer;
}
.site-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}
.site-card {
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
.site-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding-bottom: 7px;
  border-bottom: 1px solid var(--line);
}
.site-head strong {
  font-family: var(--font-mono);
  font-size: 20px;
  color: var(--brand-600);
}
.site-head span {
  font-size: 14px;
  color: var(--ink-muted);
}
.site-metrics {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 4px;
  padding: 8px 0;
}
.site-metrics span {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13.5px;
  color: var(--ink-muted);
}
.site-metrics b {
  font-family: var(--font-mono);
  font-size: 16px;
  color: var(--ink-strong);
}
.site-products {
  display: flex;
  flex-direction: column;
}
.site-products button {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 0;
  font-size: 14px;
  color: var(--ink-strong);
  text-align: left;
  background: none;
  border: 0;
  border-top: 1px solid var(--line);
  cursor: pointer;
}
.site-products button:hover span {
  color: var(--brand-600);
}
.site-products small {
  font-size: 13.5px;
  color: var(--ink-muted);
}
.site-products p {
  margin: 6px 0 0;
  font-size: 14px;
  color: var(--ink-muted);
}
:deep(.portal-page-header) {
  gap: 8px 12px;
  margin-bottom: 10px;
  padding-bottom: 8px;
}
:deep(.pph-title) {
  font-size: 20px;
}
:deep(.pph-sub) {
  font-size: 14px;
}
:deep(.pph-actions) {
  gap: 6px;
}
:deep(.portal-metric-grid) {
  gap: 8px;
}
:deep(.portal-metric) {
  gap: 3px;
  padding: 10px 12px;
}
:deep(.pm-label) {
  font-size: 14px;
}
:deep(.pm-num) {
  font-size: 26px;
}
:deep(.pm-unit),
:deep(.pm-caption) {
  font-size: 13.5px;
}
:deep(.el-input__inner),
:deep(.el-select__placeholder),
:deep(.el-button) {
  font-size: 14px;
}
:deep(.el-table) {
  font-size: 14px;
}
:deep(.el-table th.el-table__cell) {
  padding: 7px 0;
}
:deep(.el-table td.el-table__cell) {
  padding: 6px 0;
}
@media (max-width: 1100px) {
  .chart-grid,
  .site-grid,
  .benchmark-grid,
  .weekly-summary {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 760px) {
  .product-ops-bi {
    padding: 12px;
  }
  .action-strip {
    grid-template-columns: repeat(2, 1fr);
  }
  .site-metrics {
    grid-template-columns: 1fr;
  }
}
</style>
