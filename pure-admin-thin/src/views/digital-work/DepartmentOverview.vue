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
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import DeveloperCapacityBoard from "./DeveloperCapacityBoard.vue";
import TimeBackfill from "./TimeBackfill.vue";
import {
  getDepartmentOverview,
  getProgressSummary,
  type DepartmentOverview,
  type ProgressSummary,
  type Meta
} from "@/api/digital-work";
import { errorText } from "./constants";
const props = defineProps<{ refreshKey: number; meta: Meta }>();
const emit = defineEmits<{ handle: [id: number] }>();
const data = ref<DepartmentOverview | null>(null);
const history = ref<ProgressSummary | null>(null);
const loading = ref(false),
  error = ref("");
const chartEl = ref<HTMLElement>();
const personal = computed(() => props.meta.workspace_role === "developer");
const developers = computed(() =>
  (data.value?.developers || []).filter(person => person.id)
);
const personalMonths = computed(() => developers.value[0]?.month_history || []);
let chart: ECharts | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
let requestId = 0;
async function load() {
  const request = ++requestId;
  loading.value = true;
  error.value = "";
  try {
    const [overview, weeks] = await Promise.all([
      getDepartmentOverview(),
      getProgressSummary(personal.value ? { owner_id: props.meta.user_id } : {})
    ]);
    if (request !== requestId) return;
    data.value = overview;
    history.value = weeks;
    await nextTick();
    draw();
  } catch (e) {
    if (request === requestId) error.value = errorText(e);
  } finally {
    if (request === requestId) loading.value = false;
  }
}
function draw() {
  if (!chartEl.value || !data.value) return;
  chart ||= echarts.init(chartEl.value);
  const style = getComputedStyle(chartEl.value);
  const token = (key: string) => style.getPropertyValue(key).trim();
  const horizontal = !personal.value && developers.value.length > 10;
  const categories = personal.value
    ? personalMonths.value.map(item => item.month)
    : developers.value.map(person => person.name);
  const category = {
    type: "category" as const,
    data: categories,
    axisLabel: { interval: 0, hideOverlap: true },
    inverse: horizontal
  };
  const value = {
    type: "value" as const,
    minInterval: 1,
    splitLine: { lineStyle: { color: token("--line") } }
  };
  chart.setOption(
    {
      backgroundColor: "transparent",
      textStyle: {
        color: token("--ink-body"),
        fontFamily: token("--font-sans"),
        fontSize: 14
      },
      color: [token("--brand-400"), token("--brand-600"), token("--ink-muted")],
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        axisPointer: { type: "shadow" }
      },
      legend: {
        type: "scroll",
        top: 0,
        textStyle: { color: token("--ink-body"), fontSize: 14 }
      },
      grid: { left: 20, right: 50, top: 60, bottom: 36, containLabel: true },
      xAxis: horizontal ? value : category,
      yAxis: horizontal ? category : value,
      dataZoom: horizontal
        ? [
            {
              type: "slider",
              yAxisIndex: 0,
              right: 0,
              startValue: 0,
              endValue: 9
            }
          ]
        : [],
      series: personal.value
        ? [
            {
              type: "bar",
              name: "分配需求",
              barMaxWidth: 34,
              data: personalMonths.value.map(item => item.assigned)
            },
            {
              type: "bar",
              name: "开发交付",
              barMaxWidth: 34,
              data: personalMonths.value.map(item => item.delivered)
            },
            {
              type: "bar",
              name: "验收完成",
              barMaxWidth: 34,
              data: personalMonths.value.map(item => item.completed)
            }
          ]
        : [
            {
              type: "bar",
              name: "本月分配",
              barMaxWidth: 34,
              data: developers.value.map(person => person.month_assigned || 0)
            },
            {
              type: "bar",
              name: "本月完成",
              barMaxWidth: 34,
              data: developers.value.map(person => person.month_completed || 0)
            },
            {
              type: "bar",
              name: "当前开发中",
              barMaxWidth: 34,
              data: developers.value.map(
                person => person.counts.developing || 0
              )
            }
          ]
    },
    { notMerge: true }
  );
}
watch(() => props.refreshKey, load, { immediate: true });
onMounted(() => {
  if (chartEl.value) {
    resize = new ResizeObserver(() => chart?.resize());
    resize.observe(chartEl.value);
  }
  theme = new MutationObserver(draw);
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
});
onBeforeUnmount(() => {
  requestId++;
  resize?.disconnect();
  theme?.disconnect();
  chart?.dispose();
});
</script>

<template>
  <section class="overview" aria-label="数字化部门需求总览">
    <details class="overview-scope">
      <summary>查看范围与分工</summary>
      <p class="note">
        <template v-if="personal">
          这里仅展示我的需求、开发进度和排期；由
          {{ meta.coordinator_name }} 统一分配与核实排期。
        </template>
        <template v-else>
          部门内部共享进度。业务同事通过“提交数字化需求”工具提需，在“我的需求”测试和反馈；开发在“开发任务”记录进度和交付；由
          {{ meta.coordinator_name }} 统一分配与统筹。
        </template>
      </p>
    </details>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <div v-loading="loading" :inert="loading || !!error">
      <template v-if="data">
        <SectionCard class="overview-totals">
          <MetricGrid plain>
            <MetricCard
              :label="personal ? '我的累计需求' : '累计需求'"
              :value="history?.total || 0"
              unit="条"
              caption="含已取消及明确标记的流程试运行"
            />
            <MetricCard
              label="未开始开发"
              :value="data.counts.planned || 0"
              unit="条"
              caption="已分配，等待开发人开始"
            />
            <MetricCard
              label="正在开发"
              :value="data.counts.developing || 0"
              unit="条"
              tone="brand"
            />
            <MetricCard
              label="开发完成 · 待验收"
              :value="data.counts.acceptance || 0"
              unit="条"
              tone="warning"
              caption="开发已交付状态，仍需需求人测试反馈"
            />
            <MetricCard
              label="已验收完成"
              :value="data.counts.done || 0"
              unit="条"
              tone="success"
              caption="需求人验收通过，流程闭环"
            />
          </MetricGrid>
        </SectionCard>
        <DeveloperCapacityBoard
          v-if="meta.can_view_cycles || personal"
          :refresh-key="refreshKey"
          :readonly="!meta.can_view_cycles"
          :personal="personal"
          @handle="id => emit('handle', id)"
        />
        <TimeBackfill
          v-if="personal"
          :refresh-key="refreshKey"
          @changed="load"
        />
        <SectionCard
          v-else
          title="各开发人待开发需求"
          class="overview-block"
          flush
        >
          <el-table
            :data="data.developers.filter(p => p.id)"
            class="studio-table"
            aria-label="各开发人需求状态"
          >
            <el-table-column prop="name" label="开发人" min-width="180" />
            <el-table-column label="未开始" min-width="110" align="right"
              ><template #default="{ row }">{{
                row.counts.planned || 0
              }}</template></el-table-column
            >
            <el-table-column label="开发中" min-width="110" align="right"
              ><template #default="{ row }">{{
                row.counts.developing || 0
              }}</template></el-table-column
            >
            <el-table-column label="待验收" min-width="110" align="right"
              ><template #default="{ row }">{{
                row.counts.acceptance || 0
              }}</template></el-table-column
            >
            <el-table-column label="已验收" min-width="110" align="right"
              ><template #default="{ row }">{{
                row.counts.done || 0
              }}</template></el-table-column
            >
          </el-table>
        </SectionCard>
      </template>
      <SectionCard
        :title="personal ? '我的近 6 个月开发进展' : '本月个人开发进展'"
        class="overview-block"
      >
        <p class="note">
          <template v-if="personal">
            按自然月统计实际分配、开发交付和需求人验收归档数量；未记录对应节点的历史需求不计入该月。
          </template>
          <template v-else>
            本月需求按实际分配时间统计，本月完成按需求人验收归档时间统计；“当前开发中”是此刻仍在开发的需求。
          </template>
        </p>
        <div
          ref="chartEl"
          class="chart"
          :class="{ 'is-personal': personal }"
          role="img"
          :aria-label="
            personal ? '我的近六个月开发进展图' : '各开发人本月开发进展图'
          "
        />
        <el-table
          v-if="personal && personalMonths.length"
          :data="personalMonths"
          aria-label="我的近六个月开发进展明细"
        >
          <el-table-column prop="month" label="月份" min-width="150" />
          <el-table-column
            prop="assigned"
            label="分配需求"
            min-width="130"
            align="right"
          />
          <el-table-column
            prop="delivered"
            label="开发交付"
            min-width="130"
            align="right"
          />
          <el-table-column
            prop="completed"
            label="验收完成"
            min-width="130"
            align="right"
          />
        </el-table>
        <el-table
          v-else-if="developers.length"
          :data="developers"
          aria-label="本月个人开发进展明细"
          max-height="420"
        >
          <el-table-column prop="name" label="开发人" min-width="160" fixed />
          <el-table-column
            prop="month_assigned"
            label="本月需求"
            min-width="130"
            align="right"
          />
          <el-table-column
            prop="month_completed"
            label="本月完成"
            min-width="130"
            align="right"
          />
          <el-table-column label="当前开发中" min-width="140" align="right">
            <template #default="{ row }">{{
              row.counts.developing || 0
            }}</template>
          </el-table-column>
          <el-table-column label="当前待开始" min-width="140" align="right">
            <template #default="{ row }">{{
              row.counts.planned || 0
            }}</template>
          </el-table-column>
          <el-table-column label="当前待验收" min-width="140" align="right">
            <template #default="{ row }">{{
              row.counts.acceptance || 0
            }}</template>
          </el-table-column>
        </el-table>
        <EmptyState
          v-else-if="!loading && !error"
          title="暂无需求数据"
          description="业务同事提交需求后，将自动计入部门总览。"
        />
      </SectionCard>
      <SectionCard
        v-if="history"
        title="每周开发交付与需求验收"
        class="overview-block"
      >
        <p class="note">
          近 12
          周，周一至周日；同需求同周去重，跨周返工交付各计一次。缺失交付时间
          {{ history.missing_dates.delivered }} 条、验收时间
          {{ history.missing_dates.completed }} 条未计入周统计。
        </p>
        <el-table
          :data="history.weeks"
          max-height="280"
          aria-label="部门每周完成统计"
        >
          <el-table-column label="周期间" min-width="230"
            ><template #default="{ row }"
              >{{ row.start }} ～ {{ row.end }}</template
            ></el-table-column
          >
          <el-table-column
            prop="delivered"
            label="开发交付（条）"
            align="right"
          />
          <el-table-column
            prop="completed"
            label="验收完成（条）"
            align="right"
          />
        </el-table>
      </SectionCard>
    </div>
  </section>
</template>
<style scoped>
.overview {
  min-width: 0;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.note {
  color: var(--ink-muted);
  line-height: 1.7;
  margin: 12px 0;
}
.overview-scope {
  margin: 0 0 16px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.overview-scope summary {
  cursor: pointer;
  width: fit-content;
}
.overview-totals,
.overview-block {
  margin-bottom: 16px;
}
.overview-totals :deep(.portal-metric-grid) {
  grid-template-columns: repeat(5, minmax(0, 1fr));
}
.chart {
  width: 100%;
  height: 460px;
}
.chart.is-personal {
  height: 340px;
}
:deep(.pm-label),
:deep(.pm-caption),
:deep(.el-table),
:deep(.el-radio-button__inner) {
  font-size: var(--text-base);
}
@media (max-width: 700px) {
  .overview-totals :deep(.portal-metric-grid) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
