<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import PageHeader from "@/components/portal/PageHeader.vue";
import {
  getStaffStats,
  getOpsStats,
  getTimingStats,
  getOverview,
  getCharts,
  getWorkRows,
  fetchBiMonthXlsx,
  type Stage as StaffStage,
  type StaffStats,
  type OpsCard,
  type OpsStats,
  type TimingRow,
  type TimingStats,
  type OverviewCell,
  type ChartBlock,
  type WorkRow
} from "@/api/warehouse-bi-staff";

defineOptions({ name: "PurchaseWarehouseDashboard" });

type FlowStatus = "待到货" | "待质检" | "异常" | "组装中" | "待入库" | "已入库";
type SkuStatus = Exclude<FlowStatus, "待到货">;
type TagType = "primary" | "success" | "warning" | "danger" | "info";

type FilterKind =
  | "all"
  | "arrival"
  | "status"
  | "urgent"
  | "warehouse"
  | "supplier";

interface ArrivalBatch {
  id: number;
  purchaseOrderSn: string;
  logisticsOrderNos: string[];
  relatedSkus: string[];
  supplierName: string;
  warehouseName: string;
  skuCount: number;
  expectedQuantity: number;
  urgent: boolean;
  urgentReason: string;
  arrivalRisk: string;
  handlerName: string;
  nextAction: string;
  updatedAt: string;
}

interface DashboardRow {
  id: number;
  logisticsOrderNo: string;
  orderSn: string;
  purchaseOrderSn: string;
  sku: string;
  productName: string;
  supplierName: string;
  warehouseName: string;
  status: SkuStatus;
  quantity: number;
  urgent: boolean;
  urgentReason: string;
  exceptionType: string;
  handlerName: string;
  nextAction: string;
  updatedAt: string;
}

interface ActiveFilter {
  kind: FilterKind;
  value: string;
  label: string;
}

interface UrgentDetailRow {
  id: string;
  objectType: string;
  primaryNo: string;
  secondaryText: string;
  supplierName: string;
  warehouseName: string;
  quantityText: string;
  reason: string;
  handlerName: string;
  nextAction: string;
}

interface AllDetailRow {
  id: string;
  objectType: "采购 / 物流" | "SKU";
  status: FlowStatus;
  primaryNo: string;
  secondaryNo: string;
  skuText: string;
  supplierName: string;
  warehouseName: string;
  quantity: number;
  riskText: string;
  handlerName: string;
  nextAction: string;
  updatedAt: string;
}

interface DetailField {
  label: string;
  value: string | number;
  wide?: boolean;
}

interface DetailDrawerData {
  id: string;
  typeLabel: "采购 / 物流" | "SKU";
  title: string;
  subtitle: string;
  status: FlowStatus;
  quantity: string;
  basicFields: DetailField[];
  processFields: DetailField[];
}

const activeFilter = ref<ActiveFilter>({
  kind: "arrival",
  value: "待到货",
  label: "待到货批次"
});
const detailSearch = ref("");
const detailStatus = ref<"全部" | FlowStatus>("全部");
const detailHandler = ref("全部");
const pageSize = ref(20);
const currentPage = ref(1);
const detailDrawerVisible = ref(false);
const selectedDetail = ref<DetailDrawerData | null>(null);
const selectedDetailId = ref("");

const nodePieEl = ref<HTMLDivElement | null>(null);
const warehouseBarEl = ref<HTMLDivElement | null>(null);
const stockInLineEl = ref<HTMLDivElement | null>(null);
const supplierBarEl = ref<HTMLDivElement | null>(null);

const chartRefs: ECharts[] = [];
const resizeObservers: ResizeObserver[] = [];
let themeObserver: MutationObserver | null = null;

const flowStatuses: FlowStatus[] = [
  "待到货",
  "待质检",
  "异常",
  "组装中",
  "待入库",
  "已入库"
];

const stockInTrend = computed(() => chartItems("stock_in"));

const cssVar = (name: string, fallback: string) => {
  if (typeof window === "undefined") return fallback;
  return (
    getComputedStyle(document.documentElement).getPropertyValue(name).trim() ||
    fallback
  );
};

const palette = () => ({
  brand: cssVar("--brand-600", "#024eba"),
  success: cssVar("--success", "#0f9d58"),
  warning: cssVar("--warning", "#e8a93b"),
  danger: cssVar("--danger", "#e0433c"),
  inkMuted: cssVar("--ink-muted", "#5e6472"),
  inkStrong: cssVar("--ink-strong", "#14181f"),
  inkFaint: cssVar("--ink-faint", "#8b93a3"),
  line: cssVar("--line", "#e5e8ed"),
  surface: cssVar("--surface-panel", "#ffffff")
});

const isArrivalDetail = computed(() => activeFilter.value.kind === "arrival");
const isUrgentDetail = computed(() => activeFilter.value.kind === "urgent");
const isAllDetail = computed(() => activeFilter.value.kind === "all");

// ── 四张图的真数据(2026-08-20 从模拟数组换过来)──────────────────
//
// 🔴 **节点分布与顶部七个数同源**(后端内部调 overview)——各自查的话
//    同一页上两处数字对不上,而看的人分不出该信哪个。
const chartBlocks = ref<ChartBlock[]>([]);
const chartsLoading = ref(false);

function chartItems(key: string) {
  return chartBlocks.value.find(c => c.key === key)?.items ?? [];
}

/** 这张图是查挂了还是真的没数据 —— 两者要分开显示 */
function chartError(key: string) {
  return chartBlocks.value.find(c => c.key === key)?.error || "";
}

async function loadCharts() {
  chartsLoading.value = true;
  try {
    chartBlocks.value = (await getCharts())?.charts ?? [];
    // 🔴 数据后到,必须重绘 —— 图表是 onMounted 时按空数据初始化的,
    //    不重绘的话页面上永远是空图。
    await nextTick();
    renderCharts();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "图表加载失败");
  } finally {
    chartsLoading.value = false;
  }
}

const nodeDistribution = computed(() => chartItems("nodes"));

const warehouseDistribution = computed(() => chartItems("warehouses"));

const supplierExceptions = computed(() => chartItems("suppliers"));

function setFilter(filter: ActiveFilter) {
  activeFilter.value = filter;
  currentPage.value = 1;
  nextTick(renderCharts);
}

function clearFilter() {
  activeFilter.value = { kind: "all", value: "", label: "全部明细" };
  detailSearch.value = "";
  detailStatus.value = "全部";
  detailHandler.value = "全部";
  currentPage.value = 1;
  nextTick(renderCharts);
}

function resetAllFilters() {
  detailSearch.value = "";
  detailStatus.value = "全部";
  detailHandler.value = "全部";
  currentPage.value = 1;
}

// ════════════════════════════════════════════════════════════════════
// 岗位数据 —— 各环节按人的当日完成量(需求 Excel 第二块)
//
// 🔴 **这一块是真数据**,与本页其余部分(模拟数组)不同。七个环节:
//    收货 / 质检 / 上板 / 组装 / 入库(PG 主库)+ 拣货 / 打包 / 物流(业务库)。
//    两个库不能 join,后端各查各的再拼。
// ════════════════════════════════════════════════════════════════════

// ── 在手上的活(底部明细表)—— **真数据** ──
const workRows = ref<WorkRow[]>([]);
const rowsLoading = ref(false);
const rowStatus = ref("");

/** 状态取值域跟后端推导的口径一致(见 bi/rows.py) */
const ROW_STATUSES = ["待质检", "待组装", "组装中", "待入库", "已入库"];

async function loadRows() {
  rowsLoading.value = true;
  try {
    const res = await getWorkRows(rowStatus.value || undefined);
    workRows.value = res?.rows ?? [];
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "明细加载失败");
  } finally {
    rowsLoading.value = false;
  }
}

function rowTagType(status: string): TagType {
  if (status === "已入库") return "success";
  if (status === "待入库") return "primary";
  if (status === "组装中") return "warning";
  if (status === "待质检") return "info";
  return "info";
}

// ── 顶部七个数 —— 「现在各节点堆了多少活」,**真数据** ──
//
// 🔴 原来这七个数是本页硬编码的模拟数组(刷新提示原文就是「已刷新模拟 BI 数据」)。
//    2026-08-20 换成真接口。**下面的明细表和图表仍是模拟数据** ——
//    那是页面原有的演示部分,与本次 Excel 需求不是一回事,没有一起动。
const overview = ref<OverviewCell[]>([]);
const overviewLoading = ref(false);

async function loadOverview() {
  overviewLoading.value = true;
  try {
    overview.value = (await getOverview())?.cells ?? [];
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "概览加载失败");
  } finally {
    overviewLoading.value = false;
  }
}

// ── 月度汇总表 —— 三块需求都写着「月度可下载当月所有数据汇总表」──
const exporting = ref(false);

/**
 * 下载当月汇总表(四个 sheet:运营/岗位/时效/口径说明)。
 *
 * 🔴 走 fetch + blob,**不能 window.open** —— 新标签页不带 Authorization 头,
 *    端点挂着登录态依赖,直接开就是 Not authenticated。
 */
async function exportMonth() {
  exporting.value = true;
  try {
    const blob = await fetchBiMonthXlsx();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `仓库BI月报-${ops.value?.month || "本月"}.xlsx`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    ElMessage.success("已下载。最后一个 sheet 是口径说明，先看那个");
  } catch (e: any) {
    ElMessage.error(`导出失败: ${e?.message || e}`);
  } finally {
    exporting.value = false;
  }
}

// ── 运营数据(需求 Excel 第一块)—— 各端应完成 vs 未完成,**真数据** ──
const ops = ref<OpsStats | null>(null);
const opsLoading = ref(false);

async function loadOps() {
  opsLoading.value = true;
  try {
    ops.value = await getOpsStats();
  } catch (e: any) {
    ElMessage.error(
      e?.response?.data?.detail || e?.message || "运营数据加载失败"
    );
  } finally {
    opsLoading.value = false;
  }
}

/** 完成率。**分母为 0 时给 null 不给 0** —— 「没有该做的」和「一件没做」是两回事 */
function donePct(c: OpsCard): number | null {
  return c.should > 0 ? Math.round((c.done / c.should) * 100) : null;
}

// ── 时效数据(需求 Excel 第三块)—— 各环节耗时,**真数据** ──
const timing = ref<TimingStats | null>(null);
const timingLoading = ref(false);

async function loadTiming() {
  timingLoading.value = true;
  try {
    timing.value = await getTimingStats();
  } catch (e: any) {
    ElMessage.error(
      e?.response?.data?.detail || e?.message || "时效数据加载失败"
    );
  } finally {
    timingLoading.value = false;
  }
}

/** 超时占比 —— 超时线由后端按环节给(打包几小时 vs 配货一两天,差得远) */
function slowPct(r: TimingRow): number | null {
  return r.count > 0 && r.slow_h ? Math.round((r.slow / r.count) * 100) : null;
}

function hrs(v: number | null) {
  return v === null ? "—" : `${v}h`;
}

const staff = ref<StaffStats | null>(null);
const staffLoading = ref(false);
const staffDay = ref(todayStr());

function todayStr() {
  const d = new Date();
  const p = (x: number) => String(x).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

async function loadStaff() {
  staffLoading.value = true;
  try {
    staff.value = await getStaffStats(staffDay.value || undefined);
  } catch (e: any) {
    ElMessage.error(
      e?.response?.data?.detail || e?.message || "岗位数据加载失败"
    );
  } finally {
    staffLoading.value = false;
  }
}

/** 往前/往后挪一天 —— 看昨天的产量最常见,不该逼人开日历 */
function shiftStaffDay(days: number) {
  const d = new Date(staffDay.value || todayStr());
  d.setDate(d.getDate() + days);
  const p = (x: number) => String(x).padStart(2, "0");
  staffDay.value = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  loadStaff();
}

/** 细分列的中文表头。后端只给 key —— 中文是展示措辞,不该进数据契约 */
const STAFF_COL_LABEL: Record<string, string> = {
  new_single: "新品单品",
  new_combo: "新品组合",
  old_single: "老品单品",
  old_combo: "老品组合",
  single: "单品",
  combo: "组合品"
};

function staffCol(p: Record<string, any>, key: string) {
  return p[key] ?? 0;
}

/** 🔴 查挂了(null)和真的没人干活(0)必须分开显示 —— 0 会被读成「今天没产量」 */
function staffBroken(st: StaffStage) {
  return st.total === null;
}

function refreshMock() {
  loadOverview();
  loadCharts();
  loadRows();
  loadOps();
  loadTiming();
  loadStaff();
  ElMessage.success("已刷新");
  renderCharts();
}

function metricClass(tone: string) {
  return `metric-${tone}`;
}

function tagType(row: DashboardRow): TagType {
  if (row.urgent || row.status === "异常") return "danger";
  if (row.status === "组装中" || row.status === "待质检") return "warning";
  if (row.status === "待入库" || row.status === "已入库") return "success";
  return "info";
}

function statusTagType(status: FlowStatus): TagType {
  if (status === "异常") return "danger";
  if (status === "组装中" || status === "待质检") return "warning";
  if (status === "待入库" || status === "已入库") return "success";
  return "info";
}

function baseGrid() {
  const colors = palette();
  return {
    backgroundColor: "transparent",
    textStyle: { color: colors.inkStrong, fontFamily: "Microsoft YaHei" },
    tooltip: {
      trigger: "item",
      backgroundColor: colors.surface,
      borderColor: colors.line,
      textStyle: { color: colors.inkStrong }
    }
  };
}

function nodePieOption() {
  const colors = palette();
  const current = activeFilter.value;
  return {
    ...baseGrid(),
    color: [
      colors.brand,
      "#5c8ee8",
      colors.danger,
      colors.warning,
      colors.success,
      "#9aa4b2"
    ],
    legend: {
      bottom: 0,
      textStyle: { color: colors.inkMuted, fontSize: 12 }
    },
    series: [
      {
        name: "节点",
        type: "pie",
        radius: ["48%", "72%"],
        center: ["50%", "43%"],
        avoidLabelOverlap: true,
        label: { formatter: "{b}\n{c}", color: colors.inkMuted },
        data: nodeDistribution.value.map(item => {
          const selected =
            (item.name === "待到货" && current.kind === "arrival") ||
            (current.kind === "status" && current.value === item.name);
          return {
            ...item,
            itemStyle: selected
              ? { borderColor: colors.surface, borderWidth: 3 }
              : undefined,
            label: selected
              ? { color: colors.inkStrong, fontWeight: 650 }
              : undefined
          };
        })
      }
    ]
  };
}

function warehouseBarOption() {
  const colors = palette();
  const selectedWarehouse =
    activeFilter.value.kind === "warehouse" ? activeFilter.value.value : "";
  return {
    ...baseGrid(),
    grid: { top: 18, right: 20, bottom: 26, left: 44, containLabel: true },
    xAxis: {
      type: "category",
      data: warehouseDistribution.value.map(item => item.name),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: colors.line } },
      axisLabel: { color: colors.inkMuted }
    },
    yAxis: {
      type: "value",
      minInterval: 1,
      axisLabel: { color: colors.inkMuted },
      splitLine: { lineStyle: { color: colors.line, type: "dashed" } }
    },
    series: [
      {
        name: "待处理",
        type: "bar",
        data: warehouseDistribution.value.map(item => ({
          value: item.value,
          itemStyle: {
            color:
              item.name === selectedWarehouse ? colors.warning : colors.brand,
            borderRadius: [4, 4, 0, 0]
          }
        })),
        barMaxWidth: 32,
        itemStyle: { color: colors.brand, borderRadius: [4, 4, 0, 0] }
      }
    ]
  };
}

function stockInLineOption() {
  const colors = palette();
  const isSelected =
    activeFilter.value.kind === "status" &&
    activeFilter.value.value === "已入库";
  return {
    ...baseGrid(),
    tooltip: { ...baseGrid().tooltip, trigger: "axis" },
    grid: { top: 20, right: 24, bottom: 26, left: 44, containLabel: true },
    xAxis: {
      type: "category",
      data: stockInTrend.value.map(item => item.name),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: colors.line } },
      axisLabel: { color: colors.inkMuted }
    },
    yAxis: {
      type: "value",
      axisLabel: { color: colors.inkMuted },
      splitLine: { lineStyle: { color: colors.line, type: "dashed" } }
    },
    series: [
      {
        name: "入库件数",
        type: "line",
        smooth: 0.25,
        symbol: "circle",
        symbolSize: isSelected ? 9 : 7,
        data: stockInTrend.value.map(item => item.value),
        lineStyle: { color: colors.success, width: isSelected ? 3 : 2 },
        itemStyle: { color: colors.success },
        areaStyle: { color: "rgba(15, 157, 88, 0.12)" }
      }
    ]
  };
}

function supplierBarOption() {
  const colors = palette();
  const selectedSupplier =
    activeFilter.value.kind === "supplier" ? activeFilter.value.value : "";
  const rankedSuppliers = supplierExceptions.value.slice().reverse();
  return {
    ...baseGrid(),
    grid: { top: 18, right: 20, bottom: 26, left: 58, containLabel: true },
    xAxis: {
      type: "value",
      minInterval: 1,
      axisLabel: { color: colors.inkMuted },
      splitLine: { lineStyle: { color: colors.line, type: "dashed" } }
    },
    yAxis: {
      type: "category",
      data: rankedSuppliers.map(item => item.name),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: colors.line } },
      axisLabel: { color: colors.inkMuted }
    },
    series: [
      {
        name: "异常",
        type: "bar",
        data: rankedSuppliers.map(item => ({
          value: item.value,
          itemStyle: {
            color:
              item.name === selectedSupplier ? colors.warning : colors.danger,
            borderRadius: [0, 4, 4, 0]
          }
        })),
        barMaxWidth: 20,
        itemStyle: { color: colors.danger, borderRadius: [0, 4, 4, 0] }
      }
    ]
  };
}

watch(
  [
    detailSearch,
    detailStatus,
    detailHandler,
    pageSize,
    () => activeFilter.value.kind,
    () => activeFilter.value.value
  ],
  () => {
    currentPage.value = 1;
  }
);

function initChart(el: HTMLDivElement | null, option: Record<string, unknown>) {
  if (!el) return null;
  const chart = echarts.init(el);
  chart.setOption(option);
  chartRefs.push(chart);
  if (typeof ResizeObserver !== "undefined") {
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(el);
    resizeObservers.push(observer);
  }
  return chart;
}

function renderCharts() {
  chartRefs[0]?.setOption(nodePieOption(), { notMerge: true });
  chartRefs[1]?.setOption(warehouseBarOption(), { notMerge: true });
  chartRefs[2]?.setOption(stockInLineOption(), { notMerge: true });
  chartRefs[3]?.setOption(supplierBarOption(), { notMerge: true });
}

onMounted(async () => {
  // 这两块是真接口,**不 await** —— 图表初始化不该等网络,它们自带 loading
  loadOverview();
  loadCharts();
  loadRows();
  loadOps();
  loadTiming();
  loadStaff();
  await nextTick();
  const nodeChart = initChart(nodePieEl.value, nodePieOption());
  const warehouseChart = initChart(warehouseBarEl.value, warehouseBarOption());
  initChart(stockInLineEl.value, stockInLineOption());
  const supplierChart = initChart(supplierBarEl.value, supplierBarOption());

  nodeChart?.on("click", params => {
    if (typeof params.name === "string") {
      if (params.name === "待到货") {
        setFilter({
          kind: "arrival",
          value: "待到货",
          label: "待到货批次"
        });
      } else {
        setFilter({
          kind: "status",
          value: params.name,
          label: `${params.name}明细`
        });
      }
    }
  });

  warehouseChart?.on("click", params => {
    if (typeof params.name === "string") {
      setFilter({
        kind: "warehouse",
        value: params.name,
        label: `${params.name}明细`
      });
    }
  });

  supplierChart?.on("click", params => {
    if (typeof params.name === "string") {
      setFilter({
        kind: "supplier",
        value: params.name,
        label: `${params.name}异常明细`
      });
    }
  });

  themeObserver = new MutationObserver(mutations => {
    if (mutations.some(item => item.attributeName === "class")) renderCharts();
  });
  themeObserver.observe(document.documentElement, { attributes: true });
});

onUnmounted(() => {
  resizeObservers.forEach(item => item.disconnect());
  themeObserver?.disconnect();
  chartRefs.forEach(chart => chart.dispose());
});
</script>

<template>
  <div class="purchase-bi-page">
    <PageHeader
      title="仓库 BI 看板"
      subtitle="待到货按采购 / 物流批次，质检、组装、入库按 SKU 作业行"
    >
      <el-tag type="info" effect="plain">今日</el-tag>
      <el-tag type="info" effect="plain">全部仓库</el-tag>
      <el-button :loading="exporting" @click="exportMonth">
        下载月报
      </el-button>
      <el-button type="primary" @click="refreshMock">刷新</el-button>
    </PageHeader>

    <!-- ══════════════════════════════════════════════════════════════
         运营数据(需求 Excel 第一块)—— 各端应完成 vs 未完成,**真数据**。
         放在最前:它回答的是「整体还差多少」,比下面按 SKU 的作业明细更该先看到。
         ══════════════════════════════════════════════════════════════ -->
    <section v-loading="opsLoading" class="ops-panel">
      <div class="panel-head">
        <div>
          <h3>运营数据 · {{ ops?.month || "本月" }}</h3>
          <span>应完成 vs 未完成（不含作废单）</span>
        </div>
      </div>

      <div v-if="ops" class="ops-sections">
        <article v-for="sec in ops.sections" :key="sec.key" class="ops-section">
          <h4 class="os-name">{{ sec.name }}</h4>
          <p v-if="sec.error" class="os-err">{{ sec.error }}</p>
          <div v-else class="os-cards">
            <div v-for="c in sec.cards" :key="c.key" class="os-card">
              <span class="oc-label">{{ c.name }}</span>
              <span class="oc-main">
                <b class="undone">{{ c.undone }}</b>
                <span class="oc-slash">/</span>
                <span class="oc-should">{{ c.should }}</span>
                <small>{{ c.unit }}</small>
              </span>
              <span class="oc-foot">
                未完成 / 应完成
                <em v-if="donePct(c) !== null"> · 完成 {{ donePct(c) }}%</em>
              </span>
            </div>
          </div>
        </article>
      </div>
    </section>

    <!-- 七个数 = 现在各节点堆了多少活,**真数据**。
         🔴 不再可点:原来点一下会筛下面那张**模拟**明细表 ——
            真数字点开假明细,只会让人以为数据错了。 -->
    <section v-loading="overviewLoading" class="metric-grid">
      <div
        v-for="cell in overview"
        :key="cell.key"
        :class="['metric-card', 'static', metricClass(cell.tone)]"
      >
        <span class="metric-label">{{ cell.label }}</span>
        <span class="metric-value">
          <!-- null = 查挂了。写「—」不写 0:0 会被读成「这一步没积压」 -->
          <template v-if="cell.value === null">—</template>
          <template v-else>
            {{ cell.value }}
            <small v-if="cell.unit">{{ cell.unit }}</small>
          </template>
        </span>
        <span class="metric-caption">
          {{ cell.error ? "取不到" : cell.caption }}
        </span>
      </div>
    </section>

    <section class="chart-grid">
      <article
        :class="[
          'chart-panel',
          {
            active:
              activeFilter.kind === 'status' || activeFilter.kind === 'arrival'
          }
        ]"
      >
        <div class="panel-head">
          <div>
            <h3>节点分布</h3>
            <span>待到货看批次，其余节点看 SKU 明细</span>
          </div>
        </div>
        <div ref="nodePieEl" class="chart-box" />
      </article>

      <article
        :class="['chart-panel', { active: activeFilter.kind === 'warehouse' }]"
      >
        <div class="panel-head">
          <div>
            <h3>各仓库 SKU 待处理</h3>
            <span>点击柱子查看已到仓 SKU 作业</span>
          </div>
        </div>
        <div ref="warehouseBarEl" class="chart-box" />
      </article>

      <article
        :class="[
          'chart-panel',
          {
            active:
              activeFilter.kind === 'status' && activeFilter.value === '已入库'
          }
        ]"
      >
        <div class="panel-head">
          <div>
            <h3>近 7 日入库数量</h3>
            <span>按入库完成时间统计</span>
          </div>
        </div>
        <div ref="stockInLineEl" class="chart-box" />
      </article>

      <article
        :class="['chart-panel', { active: activeFilter.kind === 'supplier' }]"
      >
        <div class="panel-head">
          <div>
            <h3>供应商异常排行</h3>
            <span>点击供应商查看异常明细</span>
          </div>
        </div>
        <div ref="supplierBarEl" class="chart-box" />
      </article>
    </section>

    <!-- ══════════════════════════════════════════════════════════════
         岗位数据(需求 Excel 第二块)—— **本页唯一的真数据区**。
         七个环节的计量单位各不相同(快递单/单元/板/笔/票),彼此不能加总,
         人也不跨环节,所以是七组独立排行而不是一张大表。
         ══════════════════════════════════════════════════════════════ -->
    <section v-loading="staffLoading" class="staff-panel">
      <div class="panel-head">
        <div>
          <h3>岗位数据</h3>
          <span>各环节按人的当日完成量 · 真实数据</span>
        </div>
        <div class="staff-day">
          <el-button text size="small" @click="shiftStaffDay(-1)"
            >← 前一天</el-button
          >
          <el-date-picker
            v-model="staffDay"
            type="date"
            value-format="YYYY-MM-DD"
            :clearable="false"
            size="small"
            style="width: 140px"
            @change="loadStaff"
          />
          <el-button text size="small" @click="shiftStaffDay(1)"
            >后一天 →</el-button
          >
        </div>
      </div>

      <div v-if="staff" class="staff-grid">
        <article v-for="st in staff.stages" :key="st.key" class="staff-stage">
          <header class="ss-head">
            <h4>{{ st.name }}</h4>
            <!-- 挂了写「取不到」,不写 0 —— 0 是「没人干活」,含义完全不同 -->
            <span v-if="staffBroken(st)" class="ss-broken">取不到</span>
            <span v-else class="ss-total">
              <b>{{ st.total }}</b> {{ st.unit }}
              <em v-if="st.qty"> · {{ st.qty }} 件</em>
            </span>
            <!-- 出库三环节按整票完成时间归属,不是各环节自己的完成时刻 -->
            <span
              v-if="st.approx"
              class="ss-approx"
              title="按整票完成时间归属，非各环节实际完成时刻"
            >
              近似
            </span>
          </header>

          <p v-if="st.error" class="ss-err">{{ st.error }}</p>
          <p v-else-if="!st.people.length" class="ss-none">这一天没有记录</p>

          <table v-else class="ss-table">
            <thead v-if="st.columns?.length">
              <tr>
                <th class="who">姓名</th>
                <th class="num">合计</th>
                <th v-for="c in st.columns" :key="c" class="num">
                  {{ STAFF_COL_LABEL[c] || c }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in st.people" :key="p.name">
                <td class="who">{{ p.name }}</td>
                <td class="num strong">{{ p.count }}</td>
                <td v-for="c in st.columns" :key="c" class="num faint">
                  {{ staffCol(p, c) }}
                </td>
              </tr>
            </tbody>
          </table>
        </article>
      </div>
    </section>

    <!-- ══════════════════════════════════════════════════════════════
         时效数据(需求 Excel 第三块)—— **真数据**。
         给中位数和 P90 不给平均:一票卡三天就能把平均拉到没法看,而那是异常。
         ══════════════════════════════════════════════════════════════ -->
    <section v-loading="timingLoading" class="timing-panel">
      <div class="panel-head">
        <div>
          <h3>时效数据 · {{ timing?.month || "本月" }}</h3>
          <span>中位数 / P90 · 超时线按环节各自设定</span>
        </div>
      </div>

      <div v-if="timing" class="timing-sections">
        <article
          v-for="sec in timing.sections"
          :key="sec.key"
          class="timing-section"
        >
          <h4 class="ts-name">{{ sec.name }}</h4>
          <p v-if="sec.error" class="ts-err">{{ sec.error }}</p>
          <table v-else class="ts-table">
            <thead>
              <tr>
                <th class="who">环节</th>
                <th class="num">样本</th>
                <th class="num">中位</th>
                <th class="num">P90</th>
                <th class="num">最长</th>
                <th class="num">超时</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in sec.rows" :key="r.key">
                <td class="who">{{ r.name }}</td>
                <td class="num faint">{{ r.count || "—" }}</td>
                <td class="num strong">{{ hrs(r.median) }}</td>
                <td class="num">{{ hrs(r.p90) }}</td>
                <td class="num faint">{{ hrs(r.max) }}</td>
                <td class="num">
                  <span v-if="!r.count" class="faint">—</span>
                  <span v-else :class="{ bad: r.slow > 0 }">
                    {{ r.slow }}
                    <em v-if="slowPct(r) !== null">({{ slowPct(r) }}%)</em>
                  </span>
                </td>
              </tr>
            </tbody>
          </table>

          <!-- 🔴 还卡着的 PO —— 这一段才是能拿去干活的:时效只统计走完的单子,
               不列出来的话「收了半个月还没入库」的那批就从视野里消失了。 -->
          <div v-if="sec.pending?.length" class="ts-pending">
            <div class="tp-head">
              收了货还没入库
              <b>{{ sec.pending_total }}</b> 张 PO
              <em v-if="(sec.pending_total || 0) > sec.pending.length">
                （列出等最久的 {{ sec.pending.length }} 张）
              </em>
            </div>
            <ul class="tp-list">
              <li v-for="p in sec.pending" :key="p.order_sn">
                <span class="mono">{{ p.order_sn }}</span>
                <b :class="{ bad: p.hours > 48 }">{{ Math.round(p.hours) }}h</b>
              </li>
            </ul>
          </div>
        </article>
      </div>

      <!-- 🔴 这句不能省:需求原文要求剔除等待时间,而库里没有那些字段,剔不掉。
           不说明的话,这个数会被当成纯作业耗时拿去考核人。 -->
      <p class="ts-tip">
        质检时效是<b>从开工到提交的墙上时间</b>，
        <b>未剔除</b>等待开发 / 采购回复的时间（库里没有记录那些时段）——
        别当成纯作业耗时用来考核。
      </p>
    </section>

    <!-- ══════════════════════════════════════════════════════════════
         在手上的活(2026-08-20 从模拟数组换成真数据)。
         一行 = 一个质检单元 —— 面单条码编的就是它,贯穿质检 → 组装 → 入库。
         🔴 状态是后端**推**出来的:单元自己的 status 只到「质检完成」,
            后面的进度在板状态和入库记录里,按「最靠后的事实」倒推。
         ══════════════════════════════════════════════════════════════ -->
    <section v-loading="rowsLoading" class="detail-panel active">
      <div class="detail-head">
        <div>
          <h3>在手上的活</h3>
          <span>共 {{ workRows.length }} 条 · 一行一个质检单元</span>
        </div>
        <el-select
          v-model="rowStatus"
          placeholder="全部状态"
          clearable
          style="width: 140px"
          @change="loadRows"
        >
          <el-option v-for="s in ROW_STATUSES" :key="s" :label="s" :value="s" />
        </el-select>
      </div>

      <div class="table-wrap">
        <table class="detail-table">
          <thead>
            <tr>
              <th>SKU</th>
              <th>品名</th>
              <th>状态</th>
              <th>板号</th>
              <th class="num-cell">已入库</th>
              <th>质检人</th>
              <th>标记</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in workRows" :key="r.unit_id" class="detail-row">
              <td data-label="SKU">
                <strong class="mono">{{ r.sku || "—" }}</strong>
              </td>
              <td data-label="品名">{{ r.product_name || "—" }}</td>
              <td data-label="状态">
                <el-tag
                  size="small"
                  :type="rowTagType(r.status)"
                  effect="light"
                >
                  {{ r.status }}
                </el-tag>
              </td>
              <td data-label="板号" class="mono">{{ r.board_no || "—" }}</td>
              <td data-label="已入库" class="num-cell">
                {{ r.inbound_qty || "—" }}
              </td>
              <td data-label="质检人">{{ r.qc_by || "—" }}</td>
              <td data-label="标记">
                <el-tag
                  v-if="r.urgent"
                  size="small"
                  type="danger"
                  effect="light"
                >
                  加急
                </el-tag>
                <el-tag
                  v-if="r.kind === 'combo'"
                  size="small"
                  type="info"
                  effect="light"
                >
                  组合品
                </el-tag>
                <el-tag
                  v-if="r.is_new"
                  size="small"
                  type="warning"
                  effect="light"
                >
                  新品
                </el-tag>
              </td>
            </tr>
            <tr v-if="!workRows.length && !rowsLoading">
              <td colspan="7" class="empty-cell">没有符合条件的记录</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <el-drawer
      v-model="detailDrawerVisible"
      class="single-detail-drawer"
      direction="rtl"
      size="420px"
    >
      <template #header>
        <div v-if="selectedDetail" class="drawer-head-content">
          <el-tag
            :type="
              selectedDetail.typeLabel === '采购 / 物流' ? 'info' : 'success'
            "
            effect="light"
          >
            {{ selectedDetail.typeLabel }}
          </el-tag>
          <div>
            <h3>{{ selectedDetail.title }}</h3>
            <span>{{ selectedDetail.subtitle }}</span>
          </div>
        </div>
      </template>

      <div v-if="selectedDetail" class="drawer-detail">
        <div class="drawer-summary">
          <div>
            <span>当前状态</span>
            <el-tag :type="statusTagType(selectedDetail.status)" effect="light">
              {{ selectedDetail.status }}
            </el-tag>
          </div>
          <div>
            <span>数量</span>
            <strong>{{ selectedDetail.quantity }}</strong>
          </div>
        </div>

        <section class="drawer-section">
          <h4>基础信息</h4>
          <div class="drawer-field-grid">
            <div
              v-for="field in selectedDetail.basicFields"
              :key="field.label"
              :class="['drawer-field', { wide: field.wide }]"
            >
              <span>{{ field.label }}</span>
              <strong>{{ field.value }}</strong>
            </div>
          </div>
        </section>

        <section class="drawer-section">
          <h4>处理信息</h4>
          <div class="drawer-field-grid">
            <div
              v-for="field in selectedDetail.processFields"
              :key="field.label"
              :class="['drawer-field', { wide: field.wide }]"
            >
              <span>{{ field.label }}</span>
              <strong>{{ field.value }}</strong>
            </div>
          </div>
        </section>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
/* 还卡着的 PO 清单 —— 时效表下面那一块 */
.ts-pending {
  padding: 8px 10px;
  margin-top: 8px;
  background: var(--fill, #f3f4f6);
  border-radius: 6px;
}

.tp-head {
  font-size: 12.5px;
  opacity: 0.8;

  b {
    font-family: var(--font-mono, monospace);
    font-size: 15px;
    color: var(--danger, #c0392b);
  }

  em {
    font-style: normal;
    opacity: 0.7;
  }
}

.tp-list {
  max-height: 150px;
  padding: 0;
  margin: 6px 0 0;
  overflow-y: auto;
  font-size: 12.5px;
  list-style: none;

  li {
    display: flex;
    justify-content: space-between;
    padding: 2px 0;
  }

  .mono {
    font-family: var(--font-mono, monospace);
  }

  b {
    font-family: var(--font-mono, monospace);
    font-weight: 400;
  }

  .bad {
    font-weight: 600;
    color: var(--danger, #c0392b);
  }
}

/* ── 时效数据(真数据区)──────────────────────────────────────────── */
.timing-panel {
  padding: 16px 18px;
  margin-bottom: 16px;
  background: var(--surface-panel, #fff);
  border: 1px solid var(--line, #e5e7eb);
  border-radius: 10px;
}

.timing-sections {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: 16px 28px;
  margin-top: 8px;
}

.ts-name {
  margin: 0 0 6px;
  font-size: 13.5px;
  font-weight: 600;
  opacity: 0.75;
}

.ts-err {
  margin: 0;
  font-size: 13px;
  color: var(--warning, #d97706);
}

.ts-table {
  width: 100%;
  font-size: 13.5px;
  border-collapse: collapse;

  th {
    padding: 3px 6px;
    font-size: 12px;
    font-weight: 400;
    text-align: right;
    opacity: 0.55;
    border-bottom: 1px solid var(--line, #e5e7eb);
  }

  td {
    padding: 4px 6px;
  }

  tr + tr td {
    border-top: 1px solid var(--line, #e5e7eb);
  }

  .who {
    text-align: left;
  }

  .num {
    font-family: var(--font-mono, monospace);
    text-align: right;
  }

  .strong {
    font-weight: 600;
  }

  .faint {
    opacity: 0.55;
  }

  /* 超时是要被看见的,给语义色 */
  .bad {
    font-weight: 600;
    color: var(--danger, #c0392b);

    em {
      font-style: normal;
      font-weight: 400;
      opacity: 0.8;
    }
  }
}

.ts-tip {
  padding: 8px 10px;
  margin: 12px 0 0;
  font-size: 12.5px;
  line-height: 1.7;
  background: var(--fill, #f3f4f6);
  border-radius: 6px;
  opacity: 0.85;
}

/* ── 运营数据(真数据区)────────────────────────────────────────────
   一格一个口径。**未完成放大、应完成放小** —— 人来这一页是看「还差多少」,
   不是看「一共多少」。各卡单位不同(单/件/个/票/行),刻意不做汇总行。 */
.ops-panel {
  padding: 16px 18px;
  margin-bottom: 16px;
  background: var(--surface-panel, #fff);
  border: 1px solid var(--line, #e5e7eb);
  border-radius: 10px;
}

.ops-sections {
  display: flex;
  flex-wrap: wrap;
  gap: 18px 32px;
  margin-top: 10px;
}

.ops-section {
  flex: 1 1 320px;
}

.os-name {
  margin: 0 0 8px;
  font-size: 13.5px;
  font-weight: 600;
  opacity: 0.75;
}

.os-err {
  margin: 0;
  font-size: 13px;
  color: var(--warning, #d97706);
}

.os-cards {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 20px;
}

.os-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 132px;
}

.oc-label {
  font-size: 13px;
  opacity: 0.7;
}

.oc-main {
  display: flex;
  gap: 4px;
  align-items: baseline;
  font-family: var(--font-mono, monospace);

  /* 未完成是这一页的主角,给它最大字号和语义色 */
  .undone {
    font-size: 22px;
    font-weight: 700;
    color: var(--danger, #c0392b);
  }

  .oc-slash,
  .oc-should {
    font-size: 15px;
    opacity: 0.55;
  }

  small {
    font-family: var(--font-sans, inherit);
    font-size: 12px;
    opacity: 0.6;
  }
}

.oc-foot {
  font-size: 11.5px;
  opacity: 0.5;

  em {
    font-style: normal;
  }
}

/* ── 岗位数据(真数据区)────────────────────────────────────────────
   七个环节计量单位各不相同(快递单/单元/板/笔/票),彼此不能加总,人也不跨环节
   —— 所以是七组独立排行,用 hairline 分段而不是卡片墙。 */
.staff-panel {
  padding: 16px 18px;
  margin-bottom: 16px;
  background: var(--surface-panel, #fff);
  border: 1px solid var(--line, #e5e7eb);
  border-radius: 10px;
}

.staff-day {
  display: flex;
  gap: 4px;
  align-items: center;
}

.staff-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 4px 28px;
  margin-top: 8px;
}

.staff-stage {
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line, #e5e7eb);
}

.ss-head {
  display: flex;
  gap: 10px;
  align-items: baseline;
  padding: 10px 0 6px;

  h4 {
    margin: 0;
    font-size: 14.5px;
    font-weight: 600;
  }
}

.ss-total {
  font-size: 14px;

  b {
    font-family: var(--font-mono, monospace);
    font-size: 18px;
    color: var(--brand-600, #024eba);
  }

  em {
    font-style: normal;
    opacity: 0.7;
  }
}

.ss-broken {
  font-size: 13.5px;
  color: var(--warning, #d97706);
}

.ss-approx {
  padding: 1px 6px;
  font-size: 12px;
  cursor: help;
  background: var(--fill, #f3f4f6);
  border-radius: 4px;
  opacity: 0.8;
}

.ss-err {
  margin: 0;
  font-size: 13px;
  color: var(--warning, #d97706);
}

.ss-none {
  margin: 0;
  font-size: 13.5px;
  opacity: 0.6;
}

.ss-table {
  width: 100%;
  font-size: 14px;
  border-collapse: collapse;

  th {
    padding: 3px 8px;
    font-size: 12.5px;
    font-weight: 400;
    text-align: right;
    opacity: 0.6;
    border-bottom: 1px solid var(--line, #e5e7eb);
  }

  td {
    padding: 4px 8px;
  }

  tr + tr td {
    border-top: 1px solid var(--line, #e5e7eb);
  }

  .who {
    text-align: left;
  }

  .num {
    width: 70px;
    font-family: var(--font-mono, monospace);
    text-align: right;
  }

  .strong {
    font-weight: 600;
  }

  .faint {
    opacity: 0.65;
  }
}

.purchase-bi-page {
  min-height: 100%;
  padding: 20px 24px 24px;
  color: var(--ink-strong);
}

.metric-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(128px, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}

.metric-card {
  position: relative;
  display: grid;
  gap: 6px;
  min-height: 104px;
  padding: 14px 16px;
  text-align: left;
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
  border-radius: var(--radius-lg);
  transition:
    border-color 0.16s ease,
    box-shadow 0.16s ease,
    transform 0.16s ease;

  &:hover {
    border-color: color-mix(in srgb, var(--brand-600) 38%, var(--line));
    box-shadow: var(--shadow-2);
    transform: translateY(-1px);
  }

  &.active {
    background: color-mix(in srgb, var(--brand-50) 72%, var(--surface-panel));
    border-color: var(--brand-600);
    box-shadow:
      inset 0 0 0 1px var(--brand-600),
      var(--shadow-2);
    transform: translateY(-1px);
  }

  &.active::before {
    position: absolute;
    inset: 0 auto 0 0;
    width: 4px;
    content: "";
    background: var(--brand-600);
  }
}

.metric-label {
  font-size: 12.5px;
  color: var(--ink-muted);
}

.active-mark {
  position: absolute;
  top: 10px;
  right: 12px;
  padding: 2px 7px;
  font-size: 11.5px;
  font-weight: 650;
  line-height: 1.35;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-50) 86%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, var(--line));
  border-radius: 999px;
}

.metric-value {
  font-family: var(--font-mono);
  font-size: 25px;
  font-weight: 650;
  line-height: 1.12;
  color: var(--ink-strong);

  small {
    margin-left: 3px;
    font-family: var(--font-sans);
    font-size: 12px;
    font-weight: 500;
    color: var(--ink-faint);
  }
}

.metric-caption {
  font-size: 11.5px;
  color: var(--ink-faint);
}

.metric-brand .metric-value {
  color: var(--brand-600);
}

.metric-warning .metric-value {
  color: var(--warning);
}

.metric-danger .metric-value {
  color: var(--danger);
}

.metric-success .metric-value {
  color: var(--success);
}

.chart-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  margin-bottom: 16px;
}

.chart-panel,
.detail-panel {
  position: relative;
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-2);
}

.chart-panel.active,
.detail-panel.active {
  border-color: color-mix(in srgb, var(--brand-600) 48%, var(--line));
  box-shadow:
    inset 0 0 0 1px color-mix(in srgb, var(--brand-600) 28%, transparent),
    var(--shadow-2);
}

.chart-panel.active::before,
.detail-panel.active::before {
  position: absolute;
  top: 0;
  right: 0;
  left: 0;
  z-index: 1;
  height: 3px;
  content: "";
  background: var(--brand-600);
}

.panel-head,
.detail-head {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  min-height: 56px;
  padding: 0 14px;
  border-bottom: 1px solid var(--line);

  h3 {
    margin: 0;
    font-size: 15px;
    font-weight: 650;
    color: var(--ink-strong);
  }

  span {
    display: block;
    margin-top: 2px;
    font-size: 12.5px;
    color: var(--ink-muted);
  }
}

.detail-head {
  background: color-mix(in srgb, var(--brand-50) 46%, var(--surface-panel));
}

.chart-box {
  width: 100%;
  height: 292px;
}

.table-wrap {
  overflow: auto;
}

.detail-filter-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  padding: 12px 14px;
  background: color-mix(
    in srgb,
    var(--surface-sunken) 72%,
    var(--surface-panel)
  );
  border-bottom: 1px solid var(--line);
}

.detail-search {
  width: 280px;
  max-width: 100%;
}

.filter-select {
  width: 148px;
}

.detail-table {
  width: 100%;
  min-width: 1080px;
  border-collapse: collapse;

  th,
  td {
    padding: 11px 12px;
    font-size: 13.5px;
    text-align: left;
    vertical-align: top;
    border-bottom: 1px solid color-mix(in srgb, var(--line) 76%, transparent);
  }

  th {
    font-weight: 500;
    color: var(--ink-muted);
    background: var(--surface-sunken);
  }

  strong {
    display: block;
    color: var(--ink-strong);
  }

  :deep(.el-tag) {
    width: auto;
    min-width: 0;
    margin: 0;
  }

  :deep(.el-tag__content) {
    display: inline-flex;
    margin: 0;
  }

  tbody tr:hover {
    background: color-mix(in srgb, var(--brand-50) 58%, transparent);
  }

  tbody tr.detail-row {
    cursor: pointer;
    outline: none;
  }

  tbody tr.detail-row.selected {
    background: color-mix(in srgb, var(--brand-50) 72%, transparent);
    box-shadow: inset 3px 0 0 var(--brand-600);
  }

  tbody tr.detail-row:focus-visible {
    outline: 2px solid color-mix(in srgb, var(--brand-600) 54%, transparent);
    outline-offset: -2px;
  }
}

.detail-subtext {
  display: block;
  margin-top: 3px;
  color: var(--ink-muted);
}

.tag-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.num-cell {
  font-family: var(--font-mono);
  color: var(--ink-strong);
}

.detail-pagination {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  min-height: 54px;
  padding: 10px 14px;
  background: var(--surface-panel);
  border-top: 1px solid var(--line);
}

.page-summary,
.page-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.page-size-select {
  width: 112px;
}

.page-actions :deep(.el-button) {
  min-width: 32px;
  margin-left: 0;
}

.page-ellipsis {
  padding: 0 2px;
  color: var(--ink-faint);
}

:deep(.single-detail-drawer) {
  background: var(--surface-panel);
}

:deep(.single-detail-drawer .el-drawer__header) {
  padding: 16px;
  margin-bottom: 0;
  border-bottom: 1px solid var(--line);
}

:deep(.single-detail-drawer .el-drawer__body) {
  padding: 0;
  background: var(--surface-base);
}

.drawer-head-content {
  display: flex;
  gap: 10px;
  align-items: flex-start;

  h3 {
    margin: 0;
    font-size: 16px;
    font-weight: 650;
    line-height: 1.35;
    color: var(--ink-strong);
  }

  span {
    display: block;
    margin-top: 3px;
    font-size: 13.5px;
    line-height: 1.45;
    color: var(--ink-muted);
    word-break: break-word;
  }
}

.drawer-detail {
  display: grid;
  gap: 12px;
  padding: 14px;
}

.drawer-summary {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;

  > div {
    display: grid;
    gap: 8px;
    min-height: 76px;
    padding: 12px;
    background: var(--surface-panel);
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }

  span {
    font-size: 13px;
    color: var(--ink-muted);
  }

  strong {
    font-family: var(--font-mono);
    font-size: 20px;
    color: var(--ink-strong);
  }
}

.drawer-section {
  padding: 14px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);

  h4 {
    margin: 0 0 12px;
    font-size: 14px;
    font-weight: 650;
    color: var(--ink-strong);
  }
}

.drawer-field-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 12px;
}

.drawer-field {
  min-width: 0;

  &.wide {
    grid-column: 1 / -1;
  }

  span {
    display: block;
    margin-bottom: 4px;
    font-size: 12.5px;
    color: var(--ink-muted);
  }

  strong {
    display: block;
    font-size: 14px;
    font-weight: 500;
    line-height: 1.55;
    color: var(--ink-strong);
    word-break: break-word;
  }
}

@media (max-width: 1420px) {
  .metric-grid {
    grid-template-columns: repeat(4, minmax(128px, 1fr));
  }
}

@media (max-width: 1080px) {
  .chart-grid {
    grid-template-columns: 1fr;
  }

  .metric-grid {
    grid-template-columns: repeat(2, minmax(128px, 1fr));
  }
}

@media (max-width: 640px) {
  .purchase-bi-page {
    padding: 16px;
  }

  .metric-grid {
    grid-template-columns: 1fr;
  }

  .detail-filter-bar,
  .detail-pagination {
    align-items: stretch;
  }

  .detail-search,
  .filter-select,
  .page-size-select {
    width: 100%;
  }

  .page-summary,
  .page-actions {
    width: 100%;
  }

  :deep(.single-detail-drawer) {
    width: min(420px, 92vw) !important;
  }
}

@media (max-width: 760px) {
  /* 手机断点 —— 与 layout/index.vue 的 ResizeObserver 阈值(width <= 760)对齐。
     本块全部为新增规则,> 760px 的桌面渲染路径不受影响;规则靠源码顺序覆盖上面
     同优先级的桌面规则,必须留在样式块末尾。
     注意:本注释必须留在 @media 内 —— 放到 @media 之前会触发 stylelint
     order/order,而 `lint:stylelint` 带 --fix,会把整个 @media 重排到普通规则
     之前,同优先级覆盖随之失效(实测会让 min-width:1080px 复活)。

     7 张指标卡单列要滚 700px+ 才能看到图表,双列更实用;
     2 × 128px + 12px gap + 32px 页边距 = 300px,375px 下有余量 */
  .metric-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .metric-label {
    font-size: 13.5px;
  }

  .metric-caption {
    font-size: 12.5px;
  }

  .detail-head {
    flex-wrap: wrap;
    padding: 12px 14px;
  }

  /* 表格 → 卡片流:解除 .detail-table 的 min-width:1080px 横向滚动 */
  .table-wrap {
    padding: 12px;
    overflow: visible;
  }

  .detail-table {
    display: block;
    min-width: 0;

    thead {
      display: none;
    }

    tbody {
      display: block;
    }

    tbody tr {
      display: block;
      padding: 12px 14px;
      background: var(--surface-panel);
      border: 1px solid var(--line);
      border-radius: calc(var(--radius-lg) + 4px);
    }

    tbody tr + tr {
      margin-top: 10px;
    }

    /* 表头文字改由 td::before 以「标签栏 + 值」呈现 */
    td {
      position: relative;
      display: block;
      padding: 5px 0 5px 94px;
      font-size: 14px;
      line-height: 1.45;
      border-bottom: none;
    }

    td::before {
      position: absolute;
      top: 5px;
      left: 0;
      width: 84px;
      color: var(--ink-muted);
      content: attr(data-label);
    }

    /* 卡片自带描边,选中改用描边高亮而非左侧内阴影 */
    tbody tr.detail-row.selected {
      border-color: var(--brand-600);
      box-shadow: inset 0 0 0 1px var(--brand-600);
    }
  }

  /* 640 块已把 page-summary / page-actions 设为 width:100%,
     但容器仍是 row,两个 100% 会被挤压;这里改成纵向堆叠 */
  .detail-pagination {
    flex-direction: column;
    align-items: stretch;
  }

  /* 触控目标 ≥44×44(方案 §3.1,仓库场景戴手套取 AAA 档) */
  .detail-head :deep(.el-button),
  .detail-filter-bar :deep(.el-button) {
    min-height: 44px;
  }

  .page-actions :deep(.el-button) {
    min-width: 44px;
    min-height: 44px;
  }

  .detail-filter-bar :deep(.el-input__wrapper),
  .detail-filter-bar :deep(.el-select__wrapper),
  .page-size-select :deep(.el-select__wrapper) {
    min-height: 44px;
  }

  /* iOS 聚焦 ≤15px 的输入框会强制缩放整页(方案 §3.4) */
  .detail-filter-bar :deep(.el-input__inner) {
    font-size: 16px;
  }
}
</style>
