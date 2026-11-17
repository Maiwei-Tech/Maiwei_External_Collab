<script setup lang="ts">
import "./clearance-ui.scss";
import {
  computed,
  nextTick,
  onMounted,
  onActivated,
  onBeforeUnmount,
  ref,
  watch
} from "vue";
import echarts from "@/plugins/echarts";
import { http } from "@/utils/http";
import { clearanceError } from "@/api/procurement-clearance";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
const props = withDefaults(
  defineProps<{
    role: "owner" | "purchase" | "warehouse";
    owner?: number | "";
    query?: string;
  }>(),
  { query: "" }
);
type Amount = string | null;
interface ForecastRow {
  sku: string;
  name: string;
  owner: string;
  group: string;
  warehouse: string;
  aged120: number;
  near120: number;
  agedMonthly: string;
  nearMonthly: string;
  predicted: Amount;
  budgetPending: boolean;
  plan: string;
  deadline: string;
  advice: string;
}
interface ActualRow {
  sku: string;
  owner: string;
  group: string;
  warehouse: string;
  amount: Amount;
  quantity: Amount;
  source: string;
  month: string;
  project: string;
}
interface CostData {
  ready: boolean;
  warning: string;
  queriedAt: string;
  sourceNote: string;
  asOf: string;
  basis: string;
  owners: { id: number; name: string; groups?: string[] }[];
  warehouses: string[];
  summary: {
    agedMonthly: Amount;
    predicted: Amount;
    budgetPending: number;
    knownProducts: number;
    budgetComplete: boolean;
    agedQuantity: number;
    products: number;
    nearMonthly: Amount;
    actual: Amount;
    actualMonth: string;
    previousMonth: string;
    delta: Amount;
    comparisonNote: string;
  };
  forecast: ForecastRow[];
  future: { month: string; amount: Amount; missing: number }[];
  byWarehouse: {
    warehouse: string;
    amount: string;
    quantity: number;
    products: number;
  }[];
  actual: {
    months: string[];
    periods: {
      month: string;
      amount: Amount;
      quantity: Amount;
      available: boolean;
      reason: string;
      rows: ActualRow[];
    }[];
    warning: string;
  };
}
const data = ref<CostData>();
const loading = ref(false);
const error = ref("");
const selectedOwner = ref<number | "">("");
const warehouse = ref("");
const month = ref("");
const mode = ref("stock");
const chartElement = ref<HTMLElement>();
const drawer = ref(false);
const drawerTitle = ref("");
const drill = ref("forecast");
const drillWarehouse = ref("");
const drillMonth = ref("");
const pendingOnly = ref(false);
const page = ref(1);
let chart: ReturnType<typeof echarts.init> | undefined;
let resize: ResizeObserver | undefined;
let theme: MutationObserver | undefined;
let generation = 0;
let poll: ReturnType<typeof setInterval> | undefined;
const amount = (value: Amount | number | undefined) =>
  value === null || value === undefined
    ? "暂无数据"
    : Number(value).toLocaleString("zh-CN", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2
      });
const rows = computed(() =>
  drill.value === "actual"
    ? data.value?.actual.periods.find(p => p.month === drillMonth.value)
        ?.rows || []
    : (data.value?.forecast || []).filter(
        r =>
          r.aged120 > 0 &&
          (!drillWarehouse.value || r.warehouse === drillWarehouse.value) &&
          (!pendingOnly.value || r.budgetPending)
      )
);
const shownRows = computed(() =>
  rows.value.slice((page.value - 1) * 10, page.value * 10)
);
const selectedPeriod = computed(() =>
  data.value?.actual.periods.find(p => p.month === drillMonth.value)
);
const chartNote = computed(() =>
  mode.value === "actual"
    ? data.value?.summary.comparisonNote
    : mode.value === "future"
      ? "仅计算已补齐截止日期的超120天库存；未补期限未计入，不将未知费用记为0。"
      : "当前快照：柱形为月费估算，折线为超120天数量；使用左右两个坐标轴。点击图形查看商品。"
);
async function load() {
  const current = ++generation;
  loading.value = true;
  error.value = "";
  try {
    const result = await http.request<CostData>(
      "get",
      "/api/procurement-clearance/cost-overview",
      {
        timeout: 60000,
        params: {
          role: props.role,
          owner_id:
            (props.owner === undefined ? selectedOwner.value : props.owner) ||
            undefined,
          warehouse: warehouse.value,
          month: month.value || undefined,
          q: props.query
        }
      }
    );
    if (current !== generation) return;
    data.value = result;
    if (!month.value) month.value = result.summary.actualMonth;
    await nextTick();
    render();
  } catch (e) {
    if (current === generation) {
      if (import.meta.env.DEV && e instanceof Error)
        console.error("费用展示加载失败:", e.message, e.stack);
      error.value = clearanceError(e);
      data.value = undefined;
      chart?.dispose();
      chart = undefined;
      resize?.disconnect();
      resize = undefined;
    }
  } finally {
    if (current === generation) loading.value = false;
  }
}
function openForecast(pending = false, wh = "", targetMonth = "") {
  drill.value = "forecast";
  pendingOnly.value = pending;
  drillWarehouse.value = wh;
  drillMonth.value = targetMonth;
  drawerTitle.value = pending
    ? "预算待补商品"
    : targetMonth
      ? `${targetMonth}预测依据`
      : `${wh || "当前范围"} · 费用预测明细`;
  page.value = 1;
  drawer.value = true;
}
function openActual(targetMonth: string) {
  drill.value = "actual";
  drillMonth.value = targetMonth;
  drawerTitle.value = `${targetMonth} · 已确认延长费用原表明细`;
  page.value = 1;
  drawer.value = true;
}
function render() {
  if (!data.value || !chartElement.value) return;
  if (!resize) {
    resize = new ResizeObserver(() => {
      chart?.resize();
      render();
    });
    resize.observe(chartElement.value);
  }
  if (!chartElement.value.clientWidth) return;
  if (!chart)
    chart = echarts.init(chartElement.value, undefined, { renderer: "svg" });
  const css = getComputedStyle(document.documentElement);
  const ink = css.getPropertyValue("--ink-muted").trim();
  const blue = css.getPropertyValue("--brand-600").trim();
  const green = css.getPropertyValue("--success-ink").trim();
  const size = parseFloat(css.getPropertyValue("--text-reading")) || 14;
  const d = data.value;
  const points =
    mode.value === "actual"
      ? d.actual.periods.map(p => ({
          name: p.month,
          amount: p.amount,
          quantity: p.quantity
        }))
      : mode.value === "future"
        ? d.future.map(p => ({
            name: p.month,
            amount: p.amount,
            quantity: null
          }))
        : d.byWarehouse.map(p => ({
            name: p.warehouse,
            amount: p.amount,
            quantity: p.quantity
          }));
  const hasValues =
    points.some(p => p.amount !== null) && (mode.value === "actual" || d.ready);
  const hasQuantity =
    mode.value !== "future" && points.some(p => p.quantity !== null);
  const label =
    mode.value === "actual"
      ? "已确认实际费用（元）"
      : mode.value === "future"
        ? "已知部分预测费用（元）"
        : "月费估算（元）";
  chart.setOption(
    {
      animation: false,
      textStyle: { color: ink, fontSize: size },
      color: [blue, green],
      tooltip: {
        trigger: "axis",
        renderMode: "richText",
        valueFormatter: (v: unknown) =>
          v === null || v === undefined ? "暂无数据" : amount(Number(v))
      },
      legend: {
        top: 0,
        textStyle: { color: ink, fontSize: size },
        data: hasQuantity ? [label, "对应数量（个）"] : [label]
      },
      grid: { left: 80, right: hasQuantity ? 80 : 30, top: 60, bottom: 55 },
      xAxis: {
        type: "category",
        data: points.map(p => p.name),
        axisLabel: {
          color: ink,
          fontSize: size,
          interval: 0,
          hideOverlap: true
        }
      },
      yAxis: [
        {
          type: "value",
          name: "费用（元）",
          nameTextStyle: { color: ink },
          axisLabel: { color: ink, fontSize: size }
        },
        {
          type: "value",
          name: "数量（个）",
          show: hasQuantity,
          nameTextStyle: { color: ink },
          axisLabel: { color: ink, fontSize: size },
          splitLine: { show: false }
        }
      ],
      graphic: hasValues
        ? []
        : [
            {
              type: "text",
              left: "center",
              top: "middle",
              style: {
                text:
                  mode.value === "actual"
                    ? "暂无已确认费用，无法比较"
                    : mode.value === "future"
                      ? "暂无可计算预算，请补充计划截止日期"
                      : "当前范围暂无可用超120天库存",
                fill: ink,
                fontSize: size
              }
            }
          ],
      series: hasValues
        ? [
            {
              type: "bar",
              name: label,
              barMaxWidth: 64,
              data: points.map(p =>
                p.amount === null ? null : Number(p.amount)
              ),
              label: {
                show: true,
                position: "top",
                color: ink,
                fontSize: size,
                formatter: (p: { value: unknown }) =>
                  p.value === null ? "" : amount(Number(p.value))
              }
            },
            ...(hasQuantity
              ? [
                  {
                    type: "line",
                    name: "对应数量（个）",
                    yAxisIndex: 1,
                    data: points.map(p =>
                      p.quantity === null ? null : Number(p.quantity)
                    ),
                    symbolSize: 8
                  }
                ]
              : [])
          ]
        : []
    },
    true
  );
  chart.off("click");
  chart.on("click", (p: { name?: string }) => {
    if (!p.name) return;
    if (mode.value === "actual") openActual(p.name);
    else if (mode.value === "future") openForecast(false, "", p.name);
    else openForecast(false, p.name);
  });
}
watch(
  () => [props.owner, props.query],
  () => load()
);
watch(mode, () => nextTick(render));
onMounted(() => {
  void load();
  poll = setInterval(() => {
    if (!loading.value && !drawer.value) void load();
  }, 30000);
  theme = new MutationObserver(() => render());
  theme.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class", "style"]
  });
});
onActivated(() => {
  if (!loading.value && !drawer.value) void load();
});
onBeforeUnmount(() => {
  ++generation;
  if (poll) clearInterval(poll);
  resize?.disconnect();
  theme?.disconnect();
  chart?.dispose();
  chart = undefined;
});
defineExpose({ refresh: load });
</script>
<template>
  <SectionCard
    :variant="props.owner !== undefined ? 'plain' : 'default'"
    title="延长费用与预算预测"
    :subtitle="
      props.role === 'warehouse'
        ? '当前库存测算含未批准方案；实际费用来自月度原表，留仓许可请查看批准留仓核对。'
        : '实际费用来自已确认月度原表；预测依据当前库存和处理计划。'
    "
  >
    <div class="cost-tools">
      <el-select
        v-if="props.owner === undefined"
        v-model="selectedOwner"
        clearable
        filterable
        placeholder="全部可见负责人"
        aria-label="费用负责人"
        @change="load"
        ><el-option label="全部可见负责人" value="" /><el-option
          v-for="person in data?.owners || []"
          :key="person.id"
          :label="`${person.name} · ${person.groups?.join('、') || '组别待核对'}`"
          :value="person.id"
      /></el-select>
      <el-select
        v-model="warehouse"
        clearable
        placeholder="全部仓库"
        aria-label="费用仓库"
        @change="load"
        ><el-option label="全部仓库" value="" /><el-option
          v-for="wh in data?.warehouses || []"
          :key="wh"
          :label="wh"
          :value="wh"
      /></el-select>
      <el-date-picker
        v-model="month"
        type="month"
        value-format="YYYY-MM"
        placeholder="实际费用月份"
        aria-label="实际费用月份"
        :clearable="false"
        @change="load"
      />
      <el-button :loading="loading" @click="load">刷新费用</el-button>
    </div>
    <el-alert
      v-if="error || data?.warning"
      :title="error || data?.warning || ''"
      type="warning"
      :closable="false"
    />
    <template v-if="data">
      <MetricGrid>
        <MetricCard
          label="当前超120天月费估算"
          :value="amount(data.summary.agedMonthly)"
          :unit="data.summary.agedMonthly === null ? '' : '元'"
          :caption="`${data.summary.agedQuantity}个 · ${data.summary.products}项商品/仓库`"
          clickable
          @click="openForecast()"
        />
        <MetricCard
          :label="
            data.summary.budgetPending
              ? '已知部分预算预测'
              : '按方案预计延长费用'
          "
          :value="amount(data.summary.predicted)"
          :unit="data.summary.predicted === null ? '' : '元'"
          :caption="`已知${data.summary.knownProducts}项；另${data.summary.budgetPending}项待补，未计入`"
          clickable
          @click="openForecast()"
        />
        <MetricCard
          :label="`已确认实际费用 · ${data.summary.actualMonth}`"
          :value="amount(data.summary.actual)"
          :unit="data.summary.actual === null ? '' : '元'"
          caption="月度原表延长在仓费用，非预测"
          clickable
          @click="openActual(data.summary.actualMonth)"
        />
        <MetricCard
          label="预算待补商品"
          :value="data.ready ? data.summary.budgetPending : '数据未就绪'"
          caption="缺少计划截止日期，不能完整测算"
          :tone="data.summary.budgetPending ? 'warning' : 'default'"
          clickable
          @click="openForecast(true)"
        />
      </MetricGrid>
      <div class="cost-context">
        <span
          >预测测算日 {{ data.asOf }} · 库存取数
          {{
            data.queriedAt
              ? new Date(data.queriedAt).toLocaleString("zh-CN", {
                  hour12: false
                })
              : "暂无"
          }}</span
        >
        <span
          >临界库存跨线后潜在新增月费：{{
            amount(data.summary.nearMonthly)
          }}元（单独估算，不计入预算）</span
        >
      </div>
      <SegmentedControl
        v-model="mode"
        :options="[
          { value: 'stock', label: '费用与数量' },
          { value: 'actual', label: '实际费用·上月对比' },
          { value: 'future', label: '预测分月' }
        ]"
        aria-label="费用图表视图"
      />
      <el-alert
        v-if="mode === 'actual' && data.summary.delta === null"
        :title="data.summary.comparisonNote"
        type="info"
        :closable="false"
      />
      <el-alert
        v-if="mode === 'future' && data.summary.budgetPending"
        :title="`仅展示已知部分预测；${data.summary.budgetPending}项缺少截止日期，完整预算尚不可得。`"
        type="warning"
        :closable="false"
      />
      <div
        ref="chartElement"
        v-loading="loading"
        class="cost-chart"
        role="img"
        aria-label="费用与数量关联图，点击数据查看明细"
      />
      <div class="cost-context">
        <span>{{ chartNote }}</span>
        <el-button
          link
          @click="
            mode === 'actual'
              ? openActual(data.summary.actualMonth)
              : openForecast()
          "
          >查看对应明细</el-button
        >
      </div>
      <p
        v-if="mode === 'actual' && data.summary.delta !== null"
        class="cost-note"
      >
        相较{{ data.summary.previousMonth }}，已确认延长费用变动
        {{ Number(data.summary.delta) > 0 ? "+" : ""
        }}{{ amount(data.summary.delta) }}元。仅比较同条件已确认费用。
      </p>
      <p v-if="mode === 'future'" class="cost-note">
        {{
          data.future
            .map(
              p => `${p.month}：${amount(p.amount)}元，${p.missing}项预算待补`
            )
            .join("；")
        }}
      </p>
      <details class="cost-note clearance-disclosure">
        <summary>
          <span>费用口径与数据来源</span
          ><span class="disclosure-action"
            ><span class="when-closed">展开查看</span
            ><span class="when-open">收起</span
            ><span aria-hidden="true" class="disclosure-chevron">⌄</span></span
          >
        </summary>
        {{ data.sourceNote }}。{{ data.basis }}
      </details>
    </template>
    <el-drawer
      v-model="drawer"
      :title="drawerTitle"
      size="86%"
      class="studio-drawer"
    >
      <template v-if="drill === 'actual'">
        <el-alert
          v-if="!selectedPeriod?.available"
          :title="selectedPeriod?.reason || '暂无已确认月度费用数据'"
          type="info"
          :closable="false"
        />
        <el-table
          :data="shownRows"
          class="clearance-data-table studio-table"
          empty-text="当前范围暂无可关联的原表费用"
        >
          <el-table-column label="原表组别" min-width="120">
            <template #default="{ row }">{{
              row.group || "组别待核对"
            }}</template> </el-table-column
          ><el-table-column
            prop="owner"
            label="负责人"
            min-width="120"
          /><el-table-column prop="warehouse" label="仓库" min-width="130" />
          <el-table-column label="实际费用（元）" width="150"
            ><template #default="{ row }">{{
              amount(row.amount)
            }}</template></el-table-column
          >
          <el-table-column label="数量" width="100"
            ><template #default="{ row }">{{
              row.quantity ?? "原表未登记"
            }}</template></el-table-column
          >
          <el-table-column prop="source" label="原文件依据" min-width="300" />
        </el-table>
      </template>
      <template v-else>
        <p class="cost-note">
          当前日常方案的费用预测，不等同审批额度或实际账单。缺少期限的金额显示待补；临界库存不推断精确跨线日期。
        </p>
        <el-table
          :data="shownRows"
          class="clearance-data-table studio-table"
          empty-text="当前条件下暂无商品"
        >
          <el-table-column label="商品 / 负责人" min-width="220"
            ><template #default="{ row }"
              ><strong>{{ row.sku }}</strong>
              <div>{{ row.name }}</div>
              <span class="cost-note"
                >{{ row.owner }} · {{ row.group || "组别待核对" }}</span
              ></template
            ></el-table-column
          >
          <el-table-column prop="warehouse" label="仓库" min-width="120" />
          <el-table-column label="超120 / 临界数量" width="140"
            ><template #default="{ row }"
              >{{ row.aged120 }} / {{ row.near120 }}</template
            ></el-table-column
          >
          <el-table-column label="月费估算（元）" width="145"
            ><template #default="{ row }">{{
              amount(row.agedMonthly)
            }}</template></el-table-column
          >
          <el-table-column label="方案 / 截止日" min-width="180"
            ><template #default="{ row }"
              >{{ row.plan || "空白（默认延长）" }}
              <div class="cost-note">
                {{ row.deadline || "未填截止日期" }}
              </div></template
            ></el-table-column
          >
          <el-table-column
            :label="
              drillMonth ? `${drillMonth}预测（元）` : '按方案预计费用（元）'
            "
            width="180"
            ><template #default="{ row }">{{
              row.budgetPending
                ? "待补期限"
                : amount(drillMonth ? row.months[drillMonth] : row.predicted)
            }}</template></el-table-column
          >
          <el-table-column
            prop="advice"
            label="提醒 / 下一步"
            min-width="230"
          />
        </el-table>
      </template>
      <el-pagination
        v-model:current-page="page"
        :page-size="10"
        :total="rows.length"
        layout="total, prev, pager, next"
      />
    </el-drawer>
  </SectionCard>
</template>
<style scoped>
.cost-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
.cost-tools :deep(.el-select) {
  width: 200px;
}
.cost-context {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  margin: 12px 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.cost-chart {
  width: 100%;
  height: 320px;
  margin-top: 12px;
}
.cost-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
</style>
