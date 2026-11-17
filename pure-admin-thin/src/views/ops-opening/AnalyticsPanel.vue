<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from "vue";
import { Refresh } from "@element-plus/icons-vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import echarts from "@/plugins/echarts";
import * as api from "@/api/ops-opening";
import { requestGate } from "./logic.mjs";
import {
  analyticsRange,
  analyticsRangeError,
  analyticsEmployeeMatchesTeam,
  sortedAnalyticsRows
} from "./analytics.mjs";

const props = defineProps<{ context: api.OpeningContext }>();
const today = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit"
}).format(new Date());
const range = ref<string[]>(analyticsRange("month", today));
const team = ref("");
const employee = ref<number>();
const employees = ref<api.Employee[]>([]);
const teamOptions = ref<string[]>([]);
const employeeGroups = computed(() => {
  const groups = new Map<string, api.Employee[]>();
  for (const person of employees.value) {
    if (!analyticsEmployeeMatchesTeam(person, team.value)) continue;
    const name = person.team_name || "未登记团队";
    groups.set(name, [...(groups.get(name) || []), person]);
  }
  return [...groups].map(([label, items]) => ({ label, items }));
});
const data = ref<api.Analytics>();
const busy = ref(false);
const error = ref("");
const gate = requestGate();
const validation = computed(() => analyticsRangeError(range.value, today));
const query = computed<api.AnalyticsQuery>(() => ({
  start: range.value?.[0],
  end: range.value?.[1],
  scope: props.context.can_view_team ? "team" : "mine",
  ...(props.context.can_view_team && team.value
    ? { team_name: team.value }
    : {}),
  ...(props.context.can_view_team && employee.value
    ? { employee_id: employee.value }
    : {})
}));

function errorMessage(reason: unknown) {
  const problem = reason as { response?: { data?: { detail?: unknown } } };
  const detail = problem?.response?.data?.detail;
  return typeof detail === "string" ? detail : "暂时无法读取统计数据，请重试。";
}
async function load() {
  const ticket = gate.next();
  data.value = undefined;
  error.value = "";
  productOpen.value = false;
  if (validation.value) {
    busy.value = false;
    return;
  }
  busy.value = true;
  try {
    const result = await api.openingAnalytics(query.value);
    if (!gate.current(ticket)) return;
    data.value = result;
    employees.value = result.employees;
    teamOptions.value = result.team_options;
  } catch (reason) {
    if (gate.current(ticket)) error.value = errorMessage(reason);
  } finally {
    if (gate.current(ticket)) busy.value = false;
  }
}
function chooseRange(preset: string) {
  range.value = analyticsRange(preset, today);
}
function presetActive(preset: string) {
  return range.value?.join() === analyticsRange(preset, today).join();
}
function disableDate(date: Date) {
  const selected = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
  return selected >= today;
}
function changeTeam() {
  employee.value = undefined;
}
const number = (value: number | null | undefined, digits = 0) =>
  value == null
    ? "待核实"
    : value.toLocaleString("zh-CN", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits
      });
const gapText = (value: number | null | undefined) =>
  value == null
    ? "待核实"
    : value < 0
      ? `差 ${number(-value)}`
      : value > 0
        ? `超 ${number(value)}`
        : "持平";
const dateTime = (value?: string | null) =>
  value ? value.slice(0, 19).replace("T", " ") : "未记录";
const summaryGap = computed(() =>
  data.value?.summary.base_target_total == null
    ? "未设目标"
    : gapText(data.value?.summary.gap)
);
const summaryRate = computed(() => {
  const summary = data.value?.summary;
  if (summary?.achievement_rate != null)
    return `${number(summary.achievement_rate, 2)}%`;
  if (
    summary?.comparison_source_total == null ||
    data.value?.calendar_status !== "available"
  )
    return summary?.base_target_total == null ? "未设目标" : "待核实";
  return summary.base_target_total === 0 ? "不适用" : "待核实";
});
function gapTone(gap: number | null | undefined) {
  return gap == null ? "warning" : gap < 0 ? "danger" : "success";
}
const summaryTone = computed(() =>
  data.value?.summary.base_target_total == null
    ? "default"
    : gapTone(data.value.summary.gap)
);
const showTeams = computed(
  () => props.context.can_view_team && (data.value?.teams.length || 0) > 1
);
const teamScale = computed(() =>
  Math.max(
    1,
    ...(data.value?.teams || []).flatMap(row => [
      row.base_target_total || 0,
      row.comparison_source_total || 0
    ])
  )
);
const teamBarWidth = (value: number | null) =>
  `${((value || 0) / teamScale.value) * 100}%`;
const averageCaption = computed(() => {
  if (data.value?.workday_count == null) return "公司日历待核实，暂不计算日均";
  if (data.value.workday_count === 0) return "期间没有工作日，日均不适用";
  return `期间开品总数 ÷ ${data.value.workday_count} 个工作日`;
});
function rowGap(row: api.AnalyticsRow) {
  if (row.gap != null) return gapText(row.gap);
  return row.base_target_total == null ? "未设目标" : "待核实";
}
function rowRate(row: api.AnalyticsRow) {
  if (row.achievement_rate != null)
    return `${number(row.achievement_rate, 2)}%`;
  if (row.base_target_total == null) return "未设目标";
  if (row.source_total == null || row.target_status === "unknown")
    return "待核实";
  return row.base_target_total === 0 ? "不适用" : "待核实";
}
const sort = ref({ prop: "gap", order: "ascending" });
const rows = computed<api.AnalyticsRow[]>(() =>
  sortedAnalyticsRows(data.value?.rows || [], sort.value.prop, sort.value.order)
);

const chartEl = ref<HTMLElement>();
let chart: ReturnType<typeof echarts.init> | undefined;
let resizeObserver: ResizeObserver | undefined;
let themeObserver: MutationObserver | undefined;
function paintChart() {
  if (!chart || !data.value) return;
  const style = getComputedStyle(document.documentElement);
  const token = (name: string) => style.getPropertyValue(name).trim();
  const fontSize = parseFloat(token("--text-reading"));
  chart.setOption({
    animation: false,
    textStyle: { fontFamily: token("--font-sans"), fontSize },
    grid: { top: 36, left: 0, right: 12, bottom: 0, containLabel: true },
    legend: {
      top: 0,
      right: 0,
      itemWidth: 14,
      itemHeight: 8,
      data: ["开品记录 SKU", "原计划目标"],
      textStyle: { color: token("--ink-body"), fontSize }
    },
    tooltip: {
      trigger: "axis",
      renderMode: "richText",
      confine: true,
      backgroundColor: token("--surface-panel"),
      borderColor: token("--line"),
      textStyle: { color: token("--ink-strong"), fontSize }
    },
    xAxis: {
      type: "category",
      data: data.value.days.map(day => day.work_date.slice(5)),
      axisLine: { lineStyle: { color: token("--line") } },
      axisTick: { show: false },
      axisLabel: { color: token("--ink-muted"), fontSize, hideOverlap: true }
    },
    yAxis: {
      type: "value",
      name: "个",
      minInterval: 1,
      nameTextStyle: { color: token("--ink-muted"), fontSize },
      axisLabel: { color: token("--ink-muted"), fontSize },
      splitLine: { lineStyle: { color: token("--line"), type: "dashed" } }
    },
    series: [
      {
        name: "开品记录 SKU",
        type: "bar",
        data: data.value.days.map(day => day.source_count),
        barMaxWidth: 28,
        itemStyle: { color: token("--bi-opening-records"), opacity: 0.9 },
        emphasis: { itemStyle: { opacity: 1 } }
      },
      {
        name: "原计划目标",
        type: "line",
        data: data.value.days.map(day => day.target_count),
        connectNulls: false,
        symbol: "circle",
        symbolSize: 5,
        lineStyle: { type: "dashed", width: 2 },
        itemStyle: { color: token("--bi-opening-target") }
      }
    ]
  });
}
watch(
  chartEl,
  element => {
    resizeObserver?.disconnect();
    chart?.dispose();
    chart = undefined;
    if (!element) return;
    chart = echarts.init(element);
    resizeObserver = new ResizeObserver(() => chart?.resize());
    resizeObserver.observe(element);
    paintChart();
  },
  { flush: "post" }
);

const productOpen = ref(false);
const productBusy = ref(false);
const productError = ref("");
const productRow = ref<api.AnalyticsRow>();
const products = ref<{ items: api.Product[]; source: api.Evidence }>();
const productGate = requestGate();
async function inspectProducts(row: api.AnalyticsRow) {
  const ticket = productGate.next();
  productRow.value = row;
  productOpen.value = true;
  productBusy.value = true;
  productError.value = "";
  products.value = undefined;
  try {
    const result = await api.openingAnalyticsProducts({
      ...query.value,
      employee_id: row.id
    });
    if (productGate.current(ticket)) products.value = result;
  } catch (reason) {
    if (productGate.current(ticket)) productError.value = errorMessage(reason);
  } finally {
    if (productGate.current(ticket)) productBusy.value = false;
  }
}
watch(productOpen, open => {
  if (!open) productGate.cancel();
});
watch(query, load);
onMounted(() => {
  themeObserver = new MutationObserver(paintChart);
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
  void load();
});
onBeforeUnmount(() => {
  gate.cancel();
  productGate.cancel();
  resizeObserver?.disconnect();
  themeObserver?.disconnect();
  chart?.dispose();
});
</script>

<template>
  <section class="opening-analytics" aria-label="开品统计分析">
    <div class="analytics-toolbar">
      <div class="range-shortcuts" role="group" aria-label="快捷日期范围">
        <el-button
          class="studio-ghost"
          :class="{ 'is-active': presetActive('month') }"
          :aria-pressed="presetActive('month')"
          @click="chooseRange('month')"
          >本月</el-button
        >
        <el-button
          class="studio-ghost"
          :class="{ 'is-active': presetActive('previous') }"
          :aria-pressed="presetActive('previous')"
          @click="chooseRange('previous')"
          >上月</el-button
        >
        <el-button
          class="studio-ghost"
          :class="{ 'is-active': presetActive('seven') }"
          :aria-pressed="presetActive('seven')"
          @click="chooseRange('seven')"
          >近7天</el-button
        >
      </div>
      <el-date-picker
        v-model="range"
        type="daterange"
        value-format="YYYY-MM-DD"
        format="YYYY-MM-DD"
        start-placeholder="开始日期"
        end-placeholder="结束日期"
        range-separator="至"
        :clearable="false"
        :disabled-date="disableDate"
        aria-label="开品统计日期范围"
      />
      <template v-if="context.can_view_team">
        <el-select
          v-model="team"
          clearable
          placeholder="全部团队"
          aria-label="筛选团队"
          @change="changeTeam"
        >
          <el-option
            v-for="name in teamOptions"
            :key="name"
            :label="name"
            :value="name"
          />
        </el-select>
        <el-select
          v-model="employee"
          clearable
          filterable
          placeholder="全部员工"
          aria-label="筛选员工"
        >
          <el-option-group
            v-for="group in employeeGroups"
            :key="group.label"
            :label="`${group.label}（${group.items.length}）`"
          >
            <el-option
              v-for="person in group.items"
              :key="person.id"
              :label="person.name"
              :value="person.id"
            />
          </el-option-group>
        </el-select>
      </template>
      <el-button
        class="studio-ghost"
        :icon="Refresh"
        :loading="busy"
        :disabled="!!validation"
        @click="load"
        >刷新统计</el-button
      >
    </div>
    <div class="analytics-meta">
      <span>截至昨日 · 日均排除放假、休息日</span>
      <span v-if="data" class="analytics-sync"
        >最近同步 {{ dateTime(data.source.latest_record_sync_at) }}</span
      >
      <StatusBadge
        v-if="data && data.source.sync_status !== 'verified'"
        tone="warning"
        >同步待核实</StatusBadge
      >
      <details class="analytics-method">
        <summary>统计口径与来源</summary>
        <div class="analytics-method-body">
          <p>
            统计截至昨日，单次最多 93
            天。日均排除公司日历中的放假、休息日，调休上班日计入；休息日开品仍计入总量。
          </p>
          <p>
            原计划目标不含周度逾期补开；缺失数据不按零计算。个人缺口与整体差额分开核对。
          </p>
          <p>
            差额、达成比例只对比区间内有目标的人员；部分日期有目标时按已设置目标合计，完全未设目标的人员不参与对比。开品总量和日均包含全部人员的实际开品。
          </p>
          <p v-if="data?.summary.partial_assignment_count">
            {{ data.summary.partial_assignment_count }}
            人仅部分日期设置目标，已按已有目标计算。
          </p>
          <template v-if="data">
            <p>{{ data.source.message }}</p>
            <p>
              查询 {{ dateTime(data.source.queried_at) }} · 同步完整性{{
                data.source.sync_status === "verified" ? "已核实" : "待核实"
              }}
            </p>
          </template>
        </div>
      </details>
    </div>
    <NoticeBar v-if="validation" tone="warning" :title="validation" />
    <NoticeBar
      v-if="error"
      tone="danger"
      title="统计读取失败"
      :description="error"
    >
      <template #actions
        ><el-button class="studio-ghost" @click="load"
          >重试统计</el-button
        ></template
      >
    </NoticeBar>
    <div v-if="busy" class="analytics-loading" role="status" aria-live="polite">
      <el-skeleton :rows="6" animated />
      <span>正在核对开品记录与工作日…</span>
    </div>
    <template v-if="data">
      <NoticeBar
        v-if="data.calendar_status === 'unavailable'"
        title="公司日历暂不可用"
        description="工作日数和日均待核实，请稍后刷新。开品总量仍按源记录展示。"
      />
      <NoticeBar
        v-if="data.source.status === 'unavailable'"
        tone="danger"
        title="开品源记录暂不可用"
        :description="data.source.message"
      />
      <MetricGrid class="analytics-metrics">
        <MetricCard
          label="原计划目标"
          :value="
            data.summary.base_target_total == null
              ? '未安排'
              : number(data.summary.base_target_total)
          "
          caption="所选日期的有效目标"
        />
        <MetricCard
          label="开品记录 SKU"
          :value="number(data.summary.source_total)"
          caption="所选期间按 SKU 去重"
        />
        <MetricCard
          label="整体差额"
          :value="summaryGap"
          :tone="summaryTone"
          :class="`metric-status is-${summaryTone}`"
          :caption="`有目标人员开品 ${number(data.summary.comparison_source_total)} − 原计划目标`"
        />
        <MetricCard
          label="达成比例"
          :value="summaryRate"
          :tone="summaryTone"
          :class="`metric-status is-${summaryTone}`"
          caption="有目标人员开品 ÷ 原计划目标"
        />
        <MetricCard
          label="工作日日均"
          :value="
            data.workday_count === 0
              ? '不适用'
              : number(data.summary.daily_average, 2)
          "
          :caption="averageCaption"
        />
      </MetricGrid>
      <div class="analytics-insights" aria-label="人员完成情况">
        <span class="analytics-headcount"
          >{{ data.summary.people_count }} 人参与</span
        >
        <StatusBadge
          v-if="data.summary.shortfall_people != null"
          :tone="data.summary.shortfall_people ? 'danger' : 'success'"
          >未达标 {{ number(data.summary.shortfall_people) }} 人</StatusBadge
        >
        <span v-if="data.summary.shortfall_total != null"
          >个人缺口合计
          <strong>{{ number(data.summary.shortfall_total) }}</strong> 个</span
        >
        <span v-else>个人缺口待核实</span>
        <span v-if="data.summary.unassigned_count"
          >未设目标 {{ data.summary.unassigned_count }} 人，不参与对比</span
        >
        <StatusBadge v-if="data.summary.unmatched_count" tone="warning"
          >身份待匹配 {{ data.summary.unmatched_count }} 人</StatusBadge
        >
      </div>
      <EmptyState
        v-if="!data.rows.length"
        title="当前范围没有可统计的员工"
        description="可调整日期、团队或员工筛选后重试。"
      />
      <template v-else>
        <div class="analytics-charts" :class="{ 'has-teams': showTeams }">
          <SectionCard
            class="analytics-trend"
            title="每日开品趋势"
            subtitle="单位：个"
          >
            <div
              ref="chartEl"
              class="opening-trend-chart"
              role="img"
              aria-label="每日开品趋势"
            />
            <el-collapse>
              <el-collapse-item title="每日数据与工作日口径" name="days">
                <el-table
                  :data="data.days"
                  class="studio-table"
                  row-key="work_date"
                >
                  <el-table-column
                    prop="work_date"
                    label="日期"
                    min-width="130"
                  />
                  <el-table-column label="公司日历" min-width="140"
                    ><template #default="{ row }">{{
                      row.is_workday == null
                        ? "日历待核实"
                        : row.is_workday
                          ? "工作日"
                          : "放假 / 休息"
                    }}</template></el-table-column
                  >
                  <el-table-column
                    label="原计划目标"
                    min-width="130"
                    align="right"
                    ><template #default="{ row }">{{
                      row.target_count == null
                        ? "未安排"
                        : number(row.target_count)
                    }}</template></el-table-column
                  >
                  <el-table-column
                    label="开品记录 SKU"
                    min-width="140"
                    align="right"
                    ><template #default="{ row }">{{
                      number(row.source_count)
                    }}</template></el-table-column
                  >
                </el-table>
              </el-collapse-item>
            </el-collapse>
          </SectionCard>
          <SectionCard
            v-if="showTeams"
            class="analytics-teams"
            title="团队对比"
            :subtitle="`有目标人员 · ${data.teams.length} 个团队`"
          >
            <div class="team-legend" aria-label="团队图例">
              <span><i class="legend-records" />开品记录</span>
              <span><i class="legend-target" />原计划</span>
            </div>
            <ul class="team-comparison">
              <li
                v-for="row in data.teams"
                :key="row.team_name"
                class="team-row"
              >
                <div class="team-row-head">
                  <strong>{{ row.team_name }}</strong>
                  <span class="team-counts">
                    <b>{{ number(row.comparison_source_total) }}</b>
                    <span
                      >/
                      {{
                        row.base_target_total == null
                          ? "未安排"
                          : number(row.base_target_total)
                      }}</span
                    >
                  </span>
                  <StatusBadge :tone="gapTone(row.gap)" :dot="false">{{
                    row.base_target_total == null
                      ? "未设目标"
                      : row.gap == null
                        ? "待核实"
                        : gapText(row.gap)
                  }}</StatusBadge>
                </div>
                <div
                  v-if="
                    row.comparison_source_total != null &&
                    row.base_target_total != null
                  "
                  class="team-bars"
                  aria-hidden="true"
                >
                  <span
                    class="team-bar-records"
                    :style="{
                      width: teamBarWidth(row.comparison_source_total)
                    }"
                  />
                  <span
                    class="team-bar-target"
                    :style="{ width: teamBarWidth(row.base_target_total) }"
                  />
                </div>
                <div v-else class="team-bars is-unknown" aria-hidden="true" />
              </li>
            </ul>
          </SectionCard>
        </div>
        <SectionCard
          :title="context.can_view_team ? '员工明细' : '我的明细'"
          subtitle="点击开品数量核对 SKU；可按各项数量排序，待核实值置后。"
          flush
        >
          <el-table
            :data="rows"
            class="studio-table"
            row-key="id"
            :default-sort="{ prop: 'gap', order: 'ascending' }"
            @sort-change="sort = $event"
          >
            <el-table-column prop="name" label="员工" min-width="110" fixed />
            <el-table-column prop="team_name" label="团队" min-width="130" />
            <el-table-column
              prop="base_target_total"
              label="原计划目标"
              min-width="150"
              align="right"
              sortable="custom"
              ><template #default="{ row }">{{
                row.base_target_total == null
                  ? "未安排"
                  : number(row.base_target_total)
              }}</template></el-table-column
            >
            <el-table-column
              prop="source_total"
              label="开品记录 SKU"
              min-width="160"
              align="right"
              sortable="custom"
              ><template #default="{ row }"
                ><button
                  v-if="row.source_total != null"
                  class="source-link"
                  :aria-label="`${row.name} 开品 SKU 明细`"
                  @click="inspectProducts(row)"
                >
                  {{ number(row.source_total) }}</button
                ><span v-else>{{
                  row.source_status === "unmatched" ? "身份待匹配" : "待核实"
                }}</span></template
              ></el-table-column
            >
            <el-table-column
              prop="gap"
              label="差额"
              min-width="140"
              align="right"
              sortable="custom"
              ><template #default="{ row }"
                ><StatusBadge :tone="gapTone(row.gap)" :dot="false">{{
                  rowGap(row)
                }}</StatusBadge></template
              ></el-table-column
            >
            <el-table-column
              prop="achievement_rate"
              label="达成比例"
              min-width="145"
              align="right"
              sortable="custom"
              ><template #default="{ row }">{{
                rowRate(row)
              }}</template></el-table-column
            >
            <el-table-column
              prop="daily_average"
              label="工作日日均"
              min-width="150"
              align="right"
              sortable="custom"
              ><template #default="{ row }">{{
                data.workday_count === 0
                  ? "不适用"
                  : number(row.daily_average, 2)
              }}</template></el-table-column
            >
          </el-table>
        </SectionCard>
      </template>
    </template>

    <el-drawer
      v-model="productOpen"
      :title="`${productRow?.name || ''} · 开品 SKU 明细`"
      size="min(920px, 95vw)"
      class="studio-drawer"
      append-to-body
    >
      <div class="analytics-products">
        <p class="analytics-note">
          {{ range?.[0] }} 至 {{ range?.[1] }} ·
          优先按选品日期统计，缺失时使用领星新建日期。
        </p>
        <NoticeBar
          v-if="productError"
          tone="danger"
          title="明细读取失败"
          :description="productError"
          ><template #actions
            ><el-button
              class="studio-ghost"
              @click="inspectProducts(productRow!)"
              >重试明细</el-button
            ></template
          ></NoticeBar
        >
        <el-skeleton
          v-if="productBusy"
          :rows="5"
          animated
          aria-label="正在加载 SKU 明细"
        />
        <template v-if="products">
          <p class="analytics-note">{{ products.source.message }}</p>
          <el-table
            :data="products.items"
            class="studio-table"
            row-key="sku"
            empty-text="当前范围没有可核对的开品源记录"
          >
            <el-table-column prop="sku" label="SKU" min-width="160" />
            <el-table-column prop="product_name" label="产品" min-width="200" />
            <el-table-column label="统计日期" min-width="135"
              ><template #default="{ row }">{{
                row.work_date || "待核实"
              }}</template></el-table-column
            >
            <el-table-column label="日期依据" min-width="140"
              ><template #default="{ row }">{{
                row.date_basis === "selection_date"
                  ? "选品日期"
                  : row.date_basis === "direct_confirmed_at"
                    ? "运营确认提交日"
                    : row.date_basis === "lingxing_created_at"
                      ? "领星新建日期"
                      : "待核实"
              }}</template></el-table-column
            >
            <el-table-column label="选品日期" min-width="140"
              ><template #default="{ row }">{{
                row.selection_date || "未记录"
              }}</template></el-table-column
            >
            <el-table-column label="领星新建时间" min-width="180"
              ><template #default="{ row }">{{
                dateTime(row.created_at)
              }}</template></el-table-column
            >
          </el-table>
        </template>
      </div>
    </el-drawer>
  </section>
</template>

<style scoped lang="scss">
.opening-analytics {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-body);
}

.analytics-toolbar,
.range-shortcuts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.analytics-toolbar :deep(.el-button + .el-button) {
  margin-left: 0;
}

.range-shortcuts :deep(.el-button.studio-ghost.is-active) {
  font-weight: 600;
  color: var(--brand-ink);
  background: var(--brand-100);
  border-color: var(--brand-300);
}

.analytics-toolbar > :deep(.el-select) {
  width: 160px;
}

.analytics-toolbar > :deep(.el-date-editor) {
  flex: 0 1 320px;
  width: 320px;
  min-width: 0;
}

.analytics-note {
  margin: 0;
  font-size: var(--text-reading);
  line-height: 1.7;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.analytics-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  align-items: center;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);
}

.analytics-sync {
  font-variant-numeric: tabular-nums;
}

.analytics-method {
  min-width: 0;
}

.analytics-method summary {
  padding: 2px 0;
  color: var(--ink-body);
  cursor: pointer;
}

.analytics-method summary:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}

.analytics-method[open] {
  flex-basis: 100%;
}

.analytics-method-body {
  padding: 8px 12px;
  margin-top: 6px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
}

.analytics-method-body p {
  margin: 4px 0;
}

.analytics-metrics :deep(.portal-metric) {
  gap: 4px;
  padding: 12px 14px;
}

.metric-status.is-danger {
  background: var(--danger-bg);
  border-color: color-mix(in srgb, var(--danger) 24%, var(--line));
}

.metric-status.is-warning {
  background: var(--warning-bg);
  border-color: color-mix(in srgb, var(--warning) 24%, var(--line));
}

.metric-status.is-success {
  background: var(--success-bg);
  border-color: color-mix(in srgb, var(--success) 24%, var(--line));
}

.analytics-insights {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  align-items: center;
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.analytics-headcount {
  font-weight: 600;
  color: var(--ink-strong);
}

.analytics-insights :deep(.portal-status) {
  max-width: 100%;
  white-space: normal;
}

.analytics-charts {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: stretch;
}

.analytics-charts :deep(.psc-head) {
  padding-top: 12px;
}

.analytics-charts :deep(.psc-body) {
  padding-top: 10px;
  padding-bottom: 10px;
}

.team-legend,
.team-legend > span {
  display: flex;
  gap: 6px;
  align-items: center;
}

.team-legend {
  gap: 16px;
  margin-bottom: 4px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.team-legend i {
  width: 12px;
  height: 5px;
  border-radius: var(--radius-pill);
}

.legend-records,
.team-bar-records {
  background: var(--bi-opening-records);
}

.legend-target,
.team-bar-target {
  background: var(--bi-opening-target);
}

.team-comparison {
  max-height: 280px;
  padding: 0 4px 0 0;
  margin: 0;
  overflow-y: auto;
  list-style: none;
  scrollbar-color: var(--line-strong) transparent;
  scrollbar-width: thin;
}

.team-row {
  padding: 6px 0;
  border-bottom: 1px solid var(--line);
}

.team-row:last-child {
  padding-bottom: 0;
  border-bottom: 0;
}

.team-row-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 8px;
  align-items: center;
  min-height: 24px;
  font-size: var(--text-reading);
}

.team-row-head > strong {
  font-weight: 600;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.team-counts {
  display: flex;
  gap: 6px;
  align-items: baseline;
  font-variant-numeric: tabular-nums;
  color: var(--ink-muted);
}

.team-counts b {
  font-weight: 600;
  color: var(--ink-strong);
}

.team-bars {
  display: flex;
  flex-direction: column;
  gap: 3px;
  height: 11px;
  margin-top: 4px;
}

.team-bars > span {
  height: 4px;
  border-radius: var(--radius-pill);
}

.team-bars.is-unknown {
  background: var(--surface-sunken);
  border: 1px dashed var(--line-strong);
}

.analytics-loading,
.analytics-products {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.analytics-loading {
  padding: 24px 0;
}

.opening-trend-chart {
  width: 100%;
  min-width: 0;
  height: 260px;
}

.source-link {
  min-width: 44px;
  min-height: 36px;
  padding: 4px 8px;
  font: inherit;
  color: var(--ink-strong);
  text-decoration: underline;
  text-underline-offset: 4px;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--radius-control);
}

.source-link:hover {
  background: var(--surface-sunken);
}

.source-link:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}

:deep(.el-table) {
  font-size: var(--text-reading);
  font-variant-numeric: tabular-nums;
}

:deep(.el-collapse-item__header) {
  font-size: var(--text-reading);
}

.analytics-trend :deep(.el-collapse-item__header) {
  height: 34px;
  line-height: 1.5;
}

@media (width >= 1100px) {
  .analytics-charts.has-teams {
    grid-template-columns: minmax(0, 1fr) minmax(320px, 0.5fr);
  }
}

@media (width <= 640px) {
  .analytics-toolbar > :deep(.el-date-editor) {
    flex-basis: 100%;
    width: 100%;
  }

  .analytics-toolbar > :deep(.el-select) {
    flex: 1 1 130px;
    min-width: 0;
  }

  .analytics-metrics :deep(.portal-metric) {
    padding: 12px;
  }

  .analytics-metrics :deep(.portal-metric:last-child) {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    grid-column: 1 / -1;
  }

  .analytics-metrics :deep(.portal-metric:last-child .pm-value) {
    grid-row: 1 / span 2;
    grid-column: 2;
    align-self: center;
  }

  .analytics-metrics :deep(.portal-metric:last-child .pm-caption) {
    grid-column: 1;
  }

  .source-link {
    min-height: 44px;
  }
}
</style>
