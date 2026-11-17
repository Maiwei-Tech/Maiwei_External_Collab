<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from "vue";
import { ElMessage } from "element-plus";
import dayjs from "dayjs";
import { Download, Refresh, Search } from "@element-plus/icons-vue";
import type { ECharts, EChartsCoreOption } from "echarts/core";
import echarts from "@/plugins/echarts";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  exportAttendance,
  getAttendanceOverview,
  type AttendanceCounts,
  type AttendanceDepartment,
  type AttendanceFilters,
  type AttendanceMeasuredTotals,
  type AttendanceOverview,
  type AttendanceMetric,
  type AttendancePersonRow,
  type AttendanceRow,
  type AttendanceStatus
} from "@/api/attendance-bi";
import {
  formatMeasuredValue,
  measuredPendingNote,
  type MeasuredMetric
} from "./metrics";

defineOptions({ name: "AttendanceBi" });

const dateFormatter = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit"
});
const timeFormatter = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23"
});
const today = () => dateFormatter.format(new Date());
type RangePreset = "today" | "7d" | "15d" | "1m" | "6m" | "custom";
const rangePresets: { value: RangePreset; label: string }[] = [
  { value: "today", label: "今日" },
  { value: "7d", label: "近 7 天" },
  { value: "15d", label: "近 15 天" },
  { value: "1m", label: "近 1 个月" },
  { value: "6m", label: "近半年" },
  { value: "custom", label: "自定义范围" }
];

function presetRange(preset: Exclude<RangePreset, "custom">): [string, string] {
  const end = today();
  const anchor = dayjs(end);
  const start =
    preset === "7d"
      ? anchor.subtract(6, "day")
      : preset === "15d"
        ? anchor.subtract(14, "day")
        : preset === "1m" || preset === "6m"
          ? anchor.subtract(preset === "1m" ? 1 : 6, "month").add(1, "day")
          : anchor;
  return [start.format("YYYY-MM-DD"), end];
}

const activePreset = ref<RangePreset>("7d");
const dateRange = ref<[string, string]>(presetRange("7d"));
const datePicker = ref<{ handleOpen: () => void }>();
const dateError = computed(() => {
  const range = dateRange.value;
  if (!range || range.length !== 2) return "请选择完整的开始与结束日期。";
  const [start, end] = range;
  if (
    ![start, end].every(
      value =>
        dayjs(value).isValid() && dayjs(value).format("YYYY-MM-DD") === value
    )
  )
    return "请输入有效日期。";
  if (start < "2000-01-01") return "开始日期不能早于 2000 年 1 月 1 日。";
  if (end > today()) return "结束日期不能晚于北京时间今天。";
  if (end < start) return "结束日期不能早于开始日期。";
  if (dayjs(end).diff(dayjs(start), "day") + 1 > 366)
    return "一次最多查看 366 天，请缩短日期范围。";
  return "";
});

function selectPreset(preset: RangePreset) {
  activePreset.value = preset;
  if (preset === "custom") {
    datePicker.value?.handleOpen();
    return;
  }
  dateRange.value = presetRange(preset);
  applyFilters();
}

function applyCustomRange() {
  activePreset.value = "custom";
  applyFilters();
}

function disabledDate(date: Date) {
  // Date-picker cells are calendar dates in the browser's local time zone.
  const value = dayjs(date).format("YYYY-MM-DD");
  return value < "2000-01-01" || value > today();
}
const departmentId = ref<number>();
const keyword = ref("");
const status = ref<AttendanceStatus>();
const page = ref(1);
const pageSize = ref(10);
const paginationTotal = ref(0);
const loading = ref(false);
const exporting = ref(false);
const error = ref("");
const overview = ref<AttendanceOverview | null>(null);
const departments = ref<AttendanceDepartment[]>([]);
const loadedFilters = ref<AttendanceFilters | null>(null);
const drawerOpen = ref(false);
const drawerLoading = ref(false);
const drawerExporting = ref(false);
const drawerError = ref("");
const drawerData = ref<AttendanceOverview | null>(null);
const drawerPage = ref(1);
const drawerTotal = ref(0);
type DetailSnapshot = {
  filters: AttendanceFilters;
  title: string;
  scope: string;
  dayCount: number;
  workdayCount: number;
};
const drawerSnapshot = ref<DetailSnapshot | null>(null);
const drawerParent = ref<{ snapshot: DetailSnapshot; page: number } | null>(
  null
);
const drawerIsDaily = computed(
  () => drawerSnapshot.value?.filters.view === "daily"
);
const peopleRows = computed(
  () => (overview.value?.rows || []) as AttendancePersonRow[]
);
let drawerRequestId = 0;
let drawerController: AbortController | null = null;
const trendElement = ref<HTMLDivElement>();
let requestId = 0;
let requestController: AbortController | null = null;
let trendChart: ECharts | null = null;
let resizeObserver: ResizeObserver | null = null;
let themeObserver: MutationObserver | null = null;

const statusOptions: { value: AttendanceStatus; label: string }[] = [
  { value: "normal", label: "正常" },
  { value: "late", label: "迟到" },
  { value: "early_leave", label: "早退" },
  { value: "missing", label: "缺卡" },
  { value: "leave", label: "请假" },
  { value: "absent", label: "缺勤" },
  { value: "rest", label: "休息" },
  { value: "business_trip", label: "出差" },
  { value: "outside", label: "外出" },
  { value: "pending", label: "考勤进行中" },
  { value: "unknown", label: "待核实" }
];
const personColumns = [
  { prop: "expected_days", label: "应到天数" },
  { prop: "attended_days", label: "出勤天数" },
  { prop: "late_count", label: "迟到次数" },
  { prop: "leave_minutes", label: "请假小时数" },
  { prop: "overtime_days", label: "加班天数" },
  { prop: "overtime_pending_days", label: "加班待确认天数" },
  { prop: "missing_count", label: "缺卡次数" },
  { prop: "pending_days", label: "待完成天数" },
  { prop: "unknown_days", label: "待核实天数" }
] as const;
type PersonColumn = (typeof personColumns)[number]["prop"];
const dailyMeasureColumns: { prop: MeasuredMetric; label: string }[] = [
  { prop: "late_count", label: "迟到次数" },
  { prop: "leave_minutes", label: "请假小时数" },
  { prop: "missing_count", label: "缺卡次数" }
];

const count = (value: number | null | undefined) =>
  value == null ? "—" : value.toLocaleString("zh-CN");
const rate = (value: number | null | undefined) =>
  value == null ? "—" : `${value.toFixed(1)}%`;
const groupRate = (group: AttendanceCounts) =>
  group.expected ? group.arrival_rate : null;
const barWidth = (group: AttendanceCounts) =>
  `${Math.max(0, Math.min(100, groupRate(group) ?? 0))}%`;

function isMeasuredMetric(prop: PersonColumn): prop is MeasuredMetric {
  return ["late_count", "leave_minutes", "missing_count"].includes(prop);
}

function personValue(row: AttendancePersonRow, prop: PersonColumn) {
  return isMeasuredMetric(prop)
    ? formatMeasuredValue(row[prop], prop)
    : count(row[prop]);
}

function personPendingNote(row: AttendancePersonRow, prop: PersonColumn) {
  return isMeasuredMetric(prop)
    ? measuredPendingNote(row[prop], row[`${prop}_pending_days`])
    : "";
}

function measuredFact(row: AttendanceMeasuredTotals, metric: MeasuredMetric) {
  return [
    formatMeasuredValue(row[metric], metric, true),
    measuredPendingNote(row[metric], row[`${metric}_pending_days`])
  ]
    .filter(Boolean)
    .join(" · ");
}

function measuredSummary(metric: MeasuredMetric) {
  const value = summary.value?.[metric];
  return [
    value == null
      ? "待核实"
      : `累计 ${formatMeasuredValue(value, metric, true)}`,
    measuredPendingNote(
      value,
      summary.value?.[`${metric}_pending_days`],
      "人天"
    )
  ]
    .filter(Boolean)
    .join(" · ");
}

function formatTimestamp(value: string | null | undefined) {
  if (!value) return "尚未同步";
  const date = new Date(value);
  return `${dateFormatter.format(date)} ${timeFormatter.format(date)}`;
}

function formatClock(value: string | null, workDate: string) {
  if (!value) return "—";
  const date = new Date(value);
  const recordDay = dateFormatter.format(date);
  const time = timeFormatter.format(date);
  return recordDay === workDate
    ? time
    : `${recordDay.slice(5).replace("-", "/")} ${time}`;
}

function formatDuration(value: number | null | undefined) {
  if (value == null) return "待确认";
  const hours = Math.floor(value / 60);
  const minutes = value % 60;
  return hours ? `${count(hours)}小时${minutes}分钟` : `${minutes}分钟`;
}

function personOvertime(row: AttendancePersonRow) {
  return row.overtime_minutes == null && row.overtime_pending_days === 0
    ? "不计入"
    : formatDuration(row.overtime_minutes);
}

function dailyOvertime(row: AttendanceRow) {
  return row.overtime_status === "not_applicable"
    ? "不计入"
    : formatDuration(row.overtime_minutes);
}

function expectedCheckout(row: AttendanceRow) {
  if (row.expected_check_out)
    return formatClock(row.expected_check_out, row.work_date);
  return row.overtime_status === "not_applicable" ? "不计入" : "待确认";
}

const summary = computed(() => overview.value?.summary);
const hasUnknown = computed(() => (summary.value?.unknown || 0) > 0);
const hasPending = computed(() => (summary.value?.pending || 0) > 0);
const hasLeaveUnknown = computed(() => (summary.value?.leave_unknown || 0) > 0);
const noWorkdays = computed(() => overview.value?.workday_count === 0);
const isMultiDay = computed(() =>
  overview.value
    ? overview.value.day_count > 1
    : dateRange.value?.[0] !== dateRange.value?.[1]
);
const countUnit = "人";
const rangeApplied = computed(
  () =>
    !dateError.value &&
    dateRange.value?.[0] === loadedFilters.value?.start_date &&
    dateRange.value?.[1] === loadedFilters.value?.end_date
);
const keywordApplied = computed(
  () => keyword.value.trim() === (loadedFilters.value?.keyword || "")
);
const hasTrend = computed(() =>
  overview.value?.trend.some(point => point.arrival_rate != null)
);
const metricCards = computed(() => [
  {
    key: "expected" as const,
    label: "应到人数",
    value: count(
      summary.value?.expected == null ? null : summary.value.expected_people
    ),
    unit: countUnit,
    tone: "default" as const,
    caption: `累计应到 ${count(summary.value?.expected)} 人天`
  },
  {
    key: "attended" as const,
    label: "已到岗",
    value: count(
      summary.value?.attended == null ? null : summary.value.attended_people
    ),
    unit: countUnit,
    tone: "success" as const,
    caption: `累计出勤 ${count(summary.value?.attended)} 人天`
  },
  {
    key: "confirmed" as const,
    label: "到岗率",
    value: rate(summary.value?.arrival_rate),
    unit: "",
    tone: "brand" as const,
    caption: "按出勤天数 / 应到天数计算"
  },
  {
    key: "late" as const,
    label: "迟到",
    value: count(
      summary.value?.late == null ? null : summary.value.late_people
    ),
    unit: countUnit,
    tone: "warning" as const,
    caption: measuredSummary("late_count")
  },
  {
    key: "leave" as const,
    label: hasLeaveUnknown.value ? "已确认请假" : "请假",
    value: count(
      summary.value?.leave == null ? null : summary.value.leave_people
    ),
    unit: countUnit,
    tone: "brand" as const,
    caption: `${measuredSummary("leave_minutes")} · 不含调休、年假`
  },
  {
    key: "missing" as const,
    label: "缺卡",
    value: overview.value ? count(summary.value?.missing_people) : "—",
    unit: countUnit,
    tone: "danger" as const,
    caption: measuredSummary("missing_count")
  }
]);
const currentGroup = computed(() => {
  const id = loadedFilters.value?.department_id;
  return departments.value.find(item => item.id === id)?.name;
});
const periodLabel = computed(() =>
  overview.value
    ? `${overview.value.start_date} 至 ${overview.value.end_date} · 所选 ${overview.value.day_count} 天 · 统计工作日 ${overview.value.workday_count} 天 · ${currentGroup.value || overview.value.scope.label}`
    : "按所选日期与授权范围统计"
);
const syncNotice = computed(() => {
  const data = overview.value;
  if (!data) return "";
  if (noWorkdays.value) return "所选日期均为休息日，不计考勤。";
  const incomplete =
    data.summary.unknown > 0
      ? `有 ${count(data.summary.unknown_people)} 人考勤来源或判定待核实；未取得的数据不代表未到岗。`
      : "";
  if (data.sync.last_status === "failed") {
    return [
      data.sync.message || "最近一次考勤更新失败，下方仅展示已入库的记录。",
      incomplete
    ]
      .filter(Boolean)
      .join(" ");
  }
  if (data.sync.last_status === "running")
    return `考勤正在更新，完成后可刷新查看。${incomplete}`;
  if (data.sync.last_status === "never") {
    return data.sync.message || "考勤尚未同步，首次更新后将显示到岗统计。";
  }
  if (data.sync.last_status === "partial" || !data.sync.coverage_complete) {
    return [
      `所选 ${data.day_count} 天中已有 ${data.sync.covered_days} 天同步完成，其余日期待同步。`,
      incomplete
    ]
      .filter(Boolean)
      .join(" ");
  }
  return incomplete;
});

function statusLabel(value: AttendanceStatus, row?: AttendanceRow) {
  return (
    statusOptions.find(item => item.value === value)?.label ||
    row?.status_label ||
    "待核实"
  );
}

function statusTone(value: AttendanceStatus) {
  if (value === "normal") return "success";
  if (value === "late" || value === "early_leave") return "warning";
  if (value === "absent" || value === "missing") return "danger";
  if (["leave", "business_trip", "outside"].includes(value)) return "primary";
  return "info";
}

function rowStatuses(row: AttendanceRow) {
  return [...new Set(row.statuses.length ? row.statuses : [row.status])];
}

function leaveTypeLabel(row: Pick<AttendanceRow, "leave_types">) {
  if (row.leave_types == null) return "类型待核实";
  return row.leave_types.length ? row.leave_types.join("、") : "—";
}

function personFacts(row: AttendancePersonRow) {
  return [
    ["已知排班应到", `${row.expected_days} 天`],
    ["出勤天数", `${row.attended_days} 天`],
    ["迟到次数", measuredFact(row, "late_count")],
    ["请假小时数", measuredFact(row, "leave_minutes")],
    ["累计加班时长", personOvertime(row)],
    ["加班天数", `${row.overtime_days} 天`],
    ["加班待确认", `${row.overtime_pending_days} 天`],
    ["缺卡次数", measuredFact(row, "missing_count")],
    ["全天待完成", `${row.pending_days} 天`],
    ["来源或判定待核实", `${row.unknown_days} 天`],
    ["假种待核实", `${row.leave_unknown_days} 天`],
    ["请假类型", leaveTypeLabel(row)],
    ["最近记录更新", formatTimestamp(row.updated_at)]
  ];
}

function isConfirmed(row: AttendanceRow) {
  return (
    row.status !== "unknown" &&
    !rowStatuses(row).includes("pending") &&
    row.expected != null &&
    (row.expected === false || row.attended != null)
  );
}

function sourceLabel(row: AttendanceRow) {
  return {
    ok: "飞书考勤记录已同步",
    unmapped: "未匹配到飞书账号",
    no_data: "未取得该日飞书考勤记录"
  }[row.source_status];
}

function recordFacts(row: AttendanceRow) {
  return [
    ["数据来源", sourceLabel(row)],
    ["迟到次数", formatMeasuredValue(row.late_count, "late_count", true)],
    [
      "请假小时数",
      formatMeasuredValue(row.leave_minutes, "leave_minutes", true)
    ],
    ["缺卡次数", formatMeasuredValue(row.missing_count, "missing_count", true)],
    ["请假类型", leaveTypeLabel(row)],
    ["应下班时间", expectedCheckout(row)],
    ["加班时长", dailyOvertime(row)],
    ["加班计算说明", row.overtime_note || "—"],
    [
      "全天考勤",
      rowStatuses(row).includes("pending")
        ? "全天待完成"
        : isConfirmed(row)
          ? "已确认"
          : "待核实"
    ],
    [
      "是否应到",
      row.expected == null ? "待核实" : row.expected ? "应出勤" : "无需出勤"
    ],
    [
      "到岗情况",
      row.attended == null
        ? "待核实"
        : row.attended
          ? "已到岗"
          : "暂无有效到岗记录"
    ],
    [
      "应打卡次数",
      row.expected_punches == null ? "未提供" : `${row.expected_punches} 次`
    ],
    [
      "实际打卡次数",
      row.actual_punches == null ? "未提供" : `${row.actual_punches} 次`
    ],
    ["记录更新时间", formatTimestamp(row.updated_at)]
  ];
}

function closeMetric() {
  drawerOpen.value = false;
  ++drawerRequestId;
  drawerController?.abort();
  drawerLoading.value = false;
  drawerData.value = null;
  drawerParent.value = null;
}

function openMetric(metric: AttendanceMetric) {
  if (!overview.value || !loadedFilters.value || loading.value) return;
  const titles: Record<AttendanceMetric, string> = {
    expected: "应到记录",
    attended: "已到岗记录",
    confirmed: "到岗率计算明细",
    late: "迟到记录",
    leave: "已确认请假记录",
    leave_unknown: "假种待核实记录",
    missing: "缺卡记录",
    pending: "考勤进行中名单",
    unknown: "待核实考勤名单",
    overtime: "加班人员明细",
    overtime_pending: "加班待确认名单"
  };
  drawerSnapshot.value = {
    filters: {
      start_date: loadedFilters.value.start_date,
      end_date: loadedFilters.value.end_date,
      department_id: loadedFilters.value.department_id,
      metric: metric === "confirmed" ? "expected" : metric,
      view: "people"
    },
    title: titles[metric],
    scope: currentGroup.value || overview.value.scope.label,
    dayCount: overview.value.day_count,
    workdayCount: overview.value.workday_count
  };
  drawerParent.value = null;
  drawerPage.value = 1;
  drawerTotal.value = 0;
  drawerOpen.value = true;
  void loadMetric();
}

function openPersonDaily(row: AttendancePersonRow, fromDrawer = false) {
  if (
    !overview.value ||
    !loadedFilters.value ||
    loading.value ||
    drawerLoading.value
  )
    return;
  const parent = fromDrawer ? drawerSnapshot.value : null;
  drawerParent.value = parent
    ? { snapshot: parent, page: drawerPage.value }
    : null;
  const filters = parent?.filters || loadedFilters.value;
  drawerSnapshot.value = {
    filters: {
      start_date: filters.start_date,
      end_date: filters.end_date,
      department_id: filters.department_id,
      view: "daily",
      user_id: row.user_id
    },
    title: `${row.name} · 每日考勤`,
    scope: parent?.scope || currentGroup.value || overview.value.scope.label,
    dayCount: parent?.dayCount ?? overview.value.day_count,
    workdayCount: parent?.workdayCount ?? overview.value.workday_count
  };
  drawerPage.value = 1;
  drawerTotal.value = 0;
  drawerOpen.value = true;
  void loadMetric();
}

function backToPeople() {
  if (!drawerParent.value) return;
  drawerSnapshot.value = drawerParent.value.snapshot;
  drawerPage.value = drawerParent.value.page;
  drawerParent.value = null;
  void loadMetric();
}

async function loadMetric() {
  if (!drawerSnapshot.value || !drawerOpen.value) return;
  const id = ++drawerRequestId;
  drawerController?.abort();
  drawerController = new AbortController();
  drawerLoading.value = true;
  drawerError.value = "";
  drawerData.value = null;
  try {
    const result = await getAttendanceOverview(
      {
        ...drawerSnapshot.value.filters,
        page: drawerPage.value,
        page_size: 20
      },
      drawerController.signal
    );
    if (id !== drawerRequestId || !drawerOpen.value) return;
    drawerData.value = result;
    drawerPage.value = result.page;
    drawerTotal.value = result.total;
  } catch (cause) {
    if (id !== drawerRequestId) return;
    const detail = (cause as { response?: { data?: { detail?: unknown } } })
      ?.response?.data?.detail;
    drawerError.value =
      typeof detail === "string" ? detail : "明细加载失败，请重试。";
  } finally {
    if (id === drawerRequestId) drawerLoading.value = false;
  }
}

function currentFilters(): AttendanceFilters {
  return {
    view: "people",
    start_date: dateRange.value[0],
    end_date: dateRange.value[1],
    department_id: departmentId.value || undefined,
    keyword: keyword.value.trim() || undefined,
    status: status.value || undefined
  };
}

async function load() {
  closeMetric();
  const id = ++requestId;
  requestController?.abort();
  requestController = new AbortController();
  error.value = "";
  overview.value = null;
  loadedFilters.value = null;
  renderTrend();
  loading.value = !dateError.value;
  if (dateError.value) return;
  const filters = currentFilters();
  try {
    const result = await getAttendanceOverview(
      { ...filters, page: page.value, page_size: pageSize.value },
      requestController.signal
    );
    if (id !== requestId) return;
    overview.value = result;
    departments.value = result.departments;
    loadedFilters.value = filters;
    page.value = result.page;
    pageSize.value = result.page_size;
    paginationTotal.value = result.total;
    await nextTick();
    if (id === requestId) {
      initTrend();
      trendChart?.resize();
      renderTrend();
    }
  } catch (cause) {
    if (id !== requestId) return;
    const detail = (cause as { response?: { data?: { detail?: unknown } } })
      ?.response?.data?.detail;
    error.value =
      typeof detail === "string" ? detail : "考勤数据加载失败，请稍后重试。";
  } finally {
    if (id === requestId) loading.value = false;
  }
}

function applyFilters() {
  page.value = 1;
  void load();
}

async function saveReport(filters: AttendanceFilters, suffix = "") {
  const blob = await exportAttendance(filters);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `员工考勤_${filters.start_date}_${filters.end_date}${suffix}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function downloadMetric() {
  if (!drawerSnapshot.value || !drawerData.value || drawerLoading.value) return;
  drawerExporting.value = true;
  try {
    await saveReport(
      { ...drawerSnapshot.value.filters },
      `_${drawerSnapshot.value.title}`
    );
  } catch {
    ElMessage.error("明细导出失败，请稍后重试。");
  } finally {
    drawerExporting.value = false;
  }
}

async function downloadReport() {
  if (
    !loadedFilters.value ||
    !overview.value ||
    loading.value ||
    !rangeApplied.value
  )
    return;
  exporting.value = true;
  const filters = { ...loadedFilters.value };
  try {
    await saveReport(filters);
  } catch {
    ElMessage.error("考勤报表导出失败，请稍后重试。");
  } finally {
    exporting.value = false;
  }
}

function renderTrend() {
  if (!trendChart) return;
  const css = getComputedStyle(document.documentElement);
  const token = (name: string) => css.getPropertyValue(name).trim();
  const fontSize = parseFloat(token("--text-base"));
  const points = overview.value?.trend || [];
  const option: EChartsCoreOption = {
    animation: false,
    backgroundColor: "transparent",
    textStyle: {
      fontFamily: token("--font-sans"),
      fontSize,
      color: token("--ink-muted")
    },
    grid: {
      left: 12,
      right: 30,
      top: 36,
      bottom: points.length > 31 ? 42 : 12,
      containLabel: true
    },
    tooltip: {
      trigger: "axis",
      renderMode: "richText",
      backgroundColor: token("--surface-panel"),
      borderColor: token("--line"),
      textStyle: { color: token("--ink-strong") },
      formatter: (params: { dataIndex: number } | { dataIndex: number }[]) => {
        const point =
          points[(Array.isArray(params) ? params[0] : params).dataIndex];
        return [
          point.day,
          `到岗率：${rate(point.arrival_rate)}`,
          `已知排班应到：${count(point.expected)} 人`,
          `已到岗：${count(point.attended)} 人`,
          `全天待完成：${count(point.pending)} 人`,
          `待核实：${count(point.unknown)} 人`
        ].join("\n");
      }
    },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: points.map(point => point.day),
      axisLine: { lineStyle: { color: token("--line") } },
      axisTick: { show: false },
      axisLabel: {
        color: token("--ink-muted"),
        fontSize,
        hideOverlap: true,
        formatter: (value: string) => value.slice(5).replace("-", "/")
      }
    },
    yAxis: {
      type: "value",
      min: 0,
      max: 100,
      axisLabel: {
        formatter: "{value}%",
        color: token("--ink-muted"),
        fontSize
      },
      splitLine: { lineStyle: { color: token("--line"), type: "dashed" } }
    },
    dataZoom:
      points.length > 31
        ? [
            { type: "inside", filterMode: "none" },
            {
              type: "slider",
              filterMode: "none",
              height: 18,
              bottom: 0,
              borderColor: token("--line"),
              textStyle: { color: token("--ink-muted"), fontSize }
            }
          ]
        : [],
    series: [
      {
        name: "到岗率",
        type: "line",
        data: points.map((point, index) => ({
          value: point.arrival_rate,
          label: {
            align:
              index === 0
                ? "left"
                : index === points.length - 1
                  ? "right"
                  : "center"
          }
        })),
        connectNulls: false,
        symbol: "circle",
        showSymbol: points.length <= 31,
        symbolSize: 8,
        lineStyle: { width: 2, color: token("--brand-600") },
        itemStyle: { color: token("--brand-600") },
        areaStyle: { color: token("--brand-600"), opacity: 0.08 },
        label: {
          show: points.length <= 15,
          position: "top",
          color: token("--brand-600"),
          fontSize,
          formatter: params =>
            typeof params.value === "number" ? rate(params.value) : ""
        },
        labelLayout: { hideOverlap: true }
      }
    ]
  };
  trendChart.setOption(option, { notMerge: true });
}

function initTrend() {
  if (trendElement.value && hasTrend.value && !trendChart) {
    trendChart = echarts.init(trendElement.value);
    resizeObserver = new ResizeObserver(() => trendChart?.resize());
    resizeObserver.observe(trendElement.value);
  }
}

onMounted(() => {
  themeObserver = new MutationObserver(renderTrend);
  themeObserver.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["class"]
  });
  void load();
});

onUnmounted(() => {
  closeMetric();
  ++requestId;
  requestController?.abort();
  resizeObserver?.disconnect();
  themeObserver?.disconnect();
  trendChart?.dispose();
  trendChart = null;
});
</script>

<template>
  <div class="attendance-page">
    <PageHeader title="员工考勤总览" subtitle="掌握每日出勤，及时跟进异常">
      <el-tag v-if="overview" effect="plain" type="info" class="scope-tag">
        {{ overview.scope.label }}
      </el-tag>
      <el-button
        :icon="Refresh"
        :loading="loading"
        title="重新读取已入库的考勤数据"
        @click="load"
        >刷新</el-button
      >
      <el-button
        type="primary"
        plain
        :icon="Download"
        :loading="exporting"
        :disabled="
          loading ||
          !overview ||
          !overview.total ||
          !keywordApplied ||
          !rangeApplied
        "
        @click="downloadReport"
        >导出报表</el-button
      >
    </PageHeader>

    <div class="period-filter">
      <div class="range-shortcuts" role="group" aria-label="考勤日期快捷范围">
        <button
          v-for="preset in rangePresets"
          :key="preset.value"
          type="button"
          :class="{ selected: activePreset === preset.value }"
          :aria-pressed="activePreset === preset.value"
          @click="selectPreset(preset.value)"
        >
          {{ preset.label }}
        </button>
      </div>
      <el-date-picker
        ref="datePicker"
        v-model="dateRange"
        class="range-picker"
        type="daterange"
        format="YYYY-MM-DD"
        value-format="YYYY-MM-DD"
        range-separator="至"
        start-placeholder="开始日期"
        end-placeholder="结束日期"
        popper-class="attendance-range-popper"
        :clearable="false"
        :disabled-date="disabledDate"
        unlink-panels
        aria-label="考勤日期范围"
        @change="applyCustomRange"
      />
    </div>
    <el-alert
      v-if="dateError"
      class="sync-notice"
      :title="dateError"
      type="warning"
      :closable="false"
      show-icon
    />

    <div class="data-meta" aria-live="polite">
      <span>{{ periodLabel }}</span>
      <span v-if="overview">
        数据更新 {{ formatTimestamp(overview.sync.last_success_at) }} ·
        {{ overview.sync.schedule }} · 已同步 {{ overview.sync.covered_days }} /
        {{ overview.day_count }} 自然日
      </span>
      <span v-else>{{ loading ? "正在读取考勤数据…" : "数据未加载" }}</span>
    </div>
    <p class="calculation-note">
      人数按所选区间去重，天数仅累计周一至周五；到岗率按出勤人天 /
      应到人天计算。有效打卡或飞书已确认结果计入已到岗，统计截至最近同步；刷新仅重读已入库数据，并非实时飞书数据。
    </p>

    <el-alert
      v-if="syncNotice"
      class="sync-notice"
      :title="syncNotice"
      :type="overview?.sync.last_status === 'failed' ? 'warning' : 'info'"
      :closable="false"
      show-icon
    />
    <div
      v-if="hasPending || hasUnknown || hasLeaveUnknown"
      class="status-actions"
    >
      <span v-if="hasPending">
        已到岗 {{ count(summary?.attended_people) }} 人；有待完成考勤
        {{ count(summary?.pending_people) }} 人。
      </span>
      <el-button
        v-if="hasPending"
        type="primary"
        link
        @click="openMetric('pending')"
      >
        查看考勤进行中名单
      </el-button>
      <el-button
        v-if="hasUnknown"
        type="primary"
        link
        @click="openMetric('unknown')"
      >
        查看待核实名单（{{ count(summary?.unknown_people) }} 人）
      </el-button>
      <el-button
        v-if="hasLeaveUnknown"
        type="primary"
        link
        @click="openMetric('leave_unknown')"
      >
        查看假种待核实（{{ count(summary?.leave_unknown_people) }} 人）
      </el-button>
    </div>
    <EmptyState v-if="error" title="未能读取考勤数据" :description="error">
      <el-button :icon="Refresh" @click="load">重新加载</el-button>
    </EmptyState>

    <div v-show="!error" class="dashboard-body" :aria-busy="loading">
      <MetricGrid class="attendance-metrics">
        <button
          v-for="card in metricCards"
          :key="card.key"
          class="metric-trigger"
          type="button"
          :aria-label="`${card.label} ${card.value}${card.unit}，${card.caption}`"
          :disabled="loading || !overview"
          @click="openMetric(card.key)"
        >
          <MetricCard
            :label="card.label"
            :value="card.value"
            :unit="card.unit"
            :tone="card.tone"
            :caption="`${card.caption} ›`"
          />
        </button>
      </MetricGrid>

      <section class="panel overtime-panel" aria-labelledby="overtime-title">
        <div class="panel-heading">
          <h3 id="overtime-title">加班统计（打卡）</h3>
          <div class="overtime-actions">
            <el-button
              type="primary"
              link
              :disabled="loading || !overview"
              @click="openMetric('overtime')"
            >
              累计加班
              {{
                noWorkdays
                  ? "不计入"
                  : formatDuration(summary?.overtime_minutes)
              }}
              · {{ count(summary?.overtime_people) }} 人 ·
              {{ count(summary?.overtime_days) }} 人天 ›
            </el-button>
            <el-button
              v-if="summary?.overtime_pending_days"
              type="primary"
              link
              :disabled="loading"
              @click="openMetric('overtime_pending')"
            >
              待确认 {{ count(summary.overtime_pending_people) }} 人 ·
              {{ count(summary.overtime_pending_days) }} 人天 ›
            </el-button>
          </div>
        </div>
        <p class="calculation-note">
          按当前规则回算工作日：08:30 对应
          18:00，晚到几分钟，下班顺延几分钟；08:50 对应
          18:20。加班从个人应下班时间起算，按有效上下班卡计到分钟；早于 08:30
          到岗仍按 18:00
          起算。超出弹性上班范围、缺少有效上下班卡或排班待核实的记录单列待确认。
        </p>
      </section>

      <div class="chart-grid">
        <section class="panel trend-panel" aria-labelledby="trend-title">
          <div class="panel-heading">
            <h3 id="trend-title">
              {{ isMultiDay ? "每日" : "近 7 日" }}到岗趋势
            </h3>
            <span>仅工作日 · 已到岗 / 已知排班应到</span>
          </div>
          <div class="trend-content">
            <div
              v-show="hasTrend"
              ref="trendElement"
              class="trend-chart"
              role="img"
              :aria-label="`${isMultiDay ? '所选期间每日' : '近七日'}到岗率折线图，无已知排班应到记录的日期留空`"
            />
            <EmptyState
              v-if="!hasTrend"
              :title="
                loading
                  ? '正在加载到岗趋势…'
                  : noWorkdays
                    ? '休息日不计考勤'
                    : '暂无可计算的到岗趋势'
              "
              :description="
                noWorkdays
                  ? '所选日期不含工作日，周六、周日不纳入趋势统计。'
                  : '没有已知排班应到记录；来源或判定待核实的记录可从上方名单查看。'
              "
            />
          </div>
        </section>

        <section class="panel groups-panel" aria-labelledby="groups-title">
          <div class="panel-heading">
            <h3 id="groups-title">各组到岗</h3>
            <span>去重到岗 / 应到人数 · 比例按出勤天数计算</span>
          </div>
          <div v-if="!noWorkdays && overview?.groups.length" class="group-list">
            <div
              v-for="group in overview.groups"
              :key="group.id"
              class="group-row"
            >
              <span class="group-name" :title="group.name">{{
                group.name
              }}</span>
              <div class="group-track" aria-hidden="true">
                <div
                  class="group-fill"
                  :class="{
                    'is-low': groupRate(group) != null && groupRate(group)! < 90
                  }"
                  :style="{ width: barWidth(group) }"
                />
              </div>
              <span class="group-count"
                >{{
                  count(group.attended == null ? null : group.attended_people)
                }}
                /
                {{
                  count(group.expected == null ? null : group.expected_people)
                }}</span
              >
              <strong class="group-rate">{{ rate(groupRate(group)) }}</strong>
            </div>
          </div>
          <EmptyState
            v-else
            :title="
              loading
                ? '正在加载各组到岗…'
                : noWorkdays
                  ? '休息日不计考勤'
                  : '当前范围暂无小组数据'
            "
            :description="
              noWorkdays
                ? '所选日期不含工作日，不统计各组应到与到岗。'
                : '仅展示你有权查看的小组。'
            "
          />
        </section>
      </div>
    </div>

    <section class="panel details-panel" aria-labelledby="details-title">
      <div class="details-heading">
        <div>
          <h3 id="details-title">员工考勤明细</h3>
          <p>
            每人一行，迟到和缺卡按次数，请假按小时累计；未取得的次数或时长标为待核实。姓名和状态仅筛选人员，可查看每日打卡。
          </p>
        </div>
        <form class="detail-filters" @submit.prevent="applyFilters">
          <el-input
            v-model="keyword"
            clearable
            maxlength="100"
            placeholder="姓名 · 回车搜索"
            :prefix-icon="Search"
            aria-label="搜索姓名"
            @clear="applyFilters"
          />
          <el-select
            v-model="departmentId"
            clearable
            placeholder="全部小组"
            aria-label="筛选小组"
            @change="applyFilters"
          >
            <el-option
              v-for="group in departments"
              :key="group.id"
              :label="group.name"
              :value="group.id"
            />
          </el-select>
          <el-select
            v-model="status"
            clearable
            placeholder="全部状态"
            aria-label="筛选考勤状态"
            @change="applyFilters"
          >
            <el-option
              v-for="option in statusOptions"
              :key="option.value"
              :label="option.label"
              :value="option.value"
            />
          </el-select>
          <el-button native-type="submit" :disabled="loading">搜索</el-button>
        </form>
      </div>
      <el-table v-loading="loading" :data="peopleRows" stripe row-key="user_id">
        <el-table-column type="expand" width="44">
          <template #default="{ row }">
            <dl class="record-facts">
              <div v-for="fact in personFacts(row)" :key="fact[0]">
                <dt>{{ fact[0] }}</dt>
                <dd>{{ fact[1] }}</dd>
              </div>
            </dl>
            <p class="record-note">
              缺卡不代表缺勤。当前看板未收录请假事由及审批附件。
            </p>
          </template>
        </el-table-column>
        <el-table-column prop="name" label="姓名" min-width="130" />
        <el-table-column label="所属小组" min-width="190">
          <template #default="{ row }">
            {{
              row.departments
                .map((group: AttendanceDepartment) => group.name)
                .join("、") || "未分组"
            }}
          </template>
        </el-table-column>
        <el-table-column label="累计加班时长" min-width="160" align="right">
          <template #default="{ row }">{{ personOvertime(row) }}</template>
        </el-table-column>
        <el-table-column
          v-for="column in personColumns"
          :key="column.prop"
          :prop="column.prop"
          :label="column.label"
          :min-width="
            [
              'late_count',
              'leave_minutes',
              'missing_count',
              'overtime_pending_days'
            ].includes(column.prop)
              ? 140
              : 105
          "
          align="right"
        >
          <template #default="{ row }">
            {{ personValue(row, column.prop) }}
            <span
              v-if="personPendingNote(row, column.prop)"
              class="metric-pending"
            >
              {{ personPendingNote(row, column.prop) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="请假类型" min-width="155">
          <template #default="{ row }">{{ leaveTypeLabel(row) }}</template>
        </el-table-column>
        <el-table-column label="明细" width="110" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openPersonDaily(row)"
              >每日明细</el-button
            >
          </template>
        </el-table-column>
        <template #empty>
          <EmptyState
            :title="
              loading
                ? '正在加载员工考勤…'
                : error
                  ? '考勤数据未加载'
                  : noWorkdays
                    ? '休息日不计考勤'
                    : '没有符合条件的员工记录'
            "
            :description="
              error
                ? '请重新加载后查看。'
                : noWorkdays
                  ? '周六、周日不纳入统计、人员明细和导出。'
                  : '可调整日期、小组或状态筛选。'
            "
          />
        </template>
      </el-table>
      <div class="table-footer">
        <span
          >{{ overview ? `共 ${count(overview.total)} 人` : "人数待加载"
          }}<template v-if="summary?.missing">
            · 当前统计范围缺卡 {{ count(summary.missing_people) }} 人，
            {{ measuredSummary("missing_count") }}</template
          ></span
        >
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :total="paginationTotal"
          :page-sizes="[10, 20, 50, 100]"
          :pager-count="5"
          :disabled="loading || !overview"
          layout="sizes, prev, pager, next"
          @current-change="load"
          @size-change="applyFilters"
        />
      </div>
    </section>

    <el-drawer
      v-model="drawerOpen"
      :title="drawerSnapshot?.title"
      size="min(1100px, 100vw)"
      append-to-body
      @close="closeMetric"
    >
      <div v-if="drawerSnapshot" class="metric-details">
        <div class="metric-detail-head">
          <el-button v-if="drawerParent" @click="backToPeople"
            >返回人数名单</el-button
          >
          <p>
            {{ drawerSnapshot.filters.start_date }} 至
            {{ drawerSnapshot.filters.end_date }} · 所选
            {{ drawerSnapshot.dayCount }} 天 · 统计工作日
            {{ drawerSnapshot.workdayCount }} 天 · {{ drawerSnapshot.scope }}
          </p>
          <el-button
            :icon="Download"
            :loading="drawerExporting"
            :disabled="drawerLoading || !drawerData || !drawerData.total"
            @click="downloadMetric"
            >导出全部明细</el-button
          >
        </div>
        <p v-if="!drawerIsDaily" class="metric-explanation">
          按所点击指标筛选去重人员；次数、时长和天数均累计完整所选工作日，另列待核实天数。点击每日明细可查看该员工的打卡记录。
        </p>
        <p
          v-if="drawerSnapshot.filters.metric === 'expected'"
          class="metric-explanation"
        >
          列出已有应到排班的去重人员；到岗率 = 累计出勤人天 /
          累计应到人天。有效打卡或飞书已确认结果计入已到岗，无需等到全天考勤结束。
        </p>
        <p
          v-else-if="drawerSnapshot.filters.metric === 'overtime'"
          class="metric-explanation"
        >
          仅列出有已计算加班时长的人员。时长按当前弹性规则回算所选工作日，待确认记录尚未计入累计；每日明细可查看个人应下班时间和计算依据。
        </p>
        <p
          v-else-if="drawerSnapshot.filters.metric === 'overtime_pending'"
          class="metric-explanation"
        >
          以下人员存在无法计算加班时长的工作日；缺少有效打卡、超出弹性上班范围、排班或请假安排待确认时，不按零加班处理。每日明细展开后可查看具体原因。
        </p>
        <p
          v-else-if="drawerSnapshot.filters.metric === 'pending'"
          class="metric-explanation"
        >
          以下记录的全天考勤尚未完成，例如尚未到下班时间；已有有效到岗证据的员工已计入已到岗，进行中不代表考勤异常。
        </p>
        <p
          v-else-if="drawerSnapshot.filters.metric === 'missing'"
          class="metric-explanation"
        >
          以下记录来自飞书缺卡结果，同日多次缺卡分别累计。缺卡不代表缺勤，可能仍需补卡或人工核实。
        </p>
        <p
          v-else-if="drawerSnapshot.filters.metric === 'late'"
          class="metric-explanation"
        >
          迟到按飞书打卡结果累计次数，同日多次迟到分别计数；未取得原始次数的历史记录标为待核实。
        </p>
        <p
          v-else-if="drawerSnapshot.filters.metric === 'unknown'"
          class="metric-explanation"
        >
          以下记录的来源或判定尚待核实，与正常考勤进行中分开。已有有效到岗证据仍计入已到岗；展开行可查看来源、到岗情况与打卡次数。
        </p>
        <p
          v-else-if="drawerSnapshot.filters.metric === 'leave'"
          class="metric-explanation"
        >
          仅统计已有明确假种且非调休、年假的请假小时数；无准确时长的记录标为待核实，不按整天折算。同日如还有未知假种，也会出现在待核实名单。当前看板未收录请假事由及审批附件。
        </p>
        <p
          v-else-if="drawerSnapshot.filters.metric === 'leave_unknown'"
          class="metric-explanation"
        >
          以下记录存在未核实的假种，未知部分暂不计入请假指标；同日如另有明确计入的假种，也会出现在已确认请假明细。已知名称与待核实标记分别保留，不推测原因。
        </p>
        <EmptyState
          v-if="drawerError"
          title="明细未能加载"
          :description="drawerError"
        >
          <el-button @click="loadMetric">重试</el-button>
        </EmptyState>
        <el-table
          v-else
          :key="drawerIsDaily ? 'daily' : 'people'"
          v-loading="drawerLoading"
          :data="drawerData?.rows || []"
          :row-key="
            (row: AttendanceRow | AttendancePersonRow) =>
              'work_date' in row
                ? `${row.work_date}:${row.user_id}`
                : String(row.user_id)
          "
        >
          <el-table-column type="expand" width="44">
            <template #default="{ row }">
              <dl class="record-facts">
                <div
                  v-for="fact in drawerIsDaily
                    ? recordFacts(row)
                    : personFacts(row)"
                  :key="fact[0]"
                >
                  <dt>{{ fact[0] }}</dt>
                  <dd>{{ fact[1] }}</dd>
                </div>
              </dl>
            </template>
          </el-table-column>
          <el-table-column
            v-if="drawerIsDaily"
            prop="work_date"
            label="考勤日期"
            min-width="130"
          />
          <el-table-column prop="name" label="姓名" min-width="110" />
          <el-table-column label="所属小组" min-width="140">
            <template #default="{ row }">{{
              row.departments
                .map((group: AttendanceDepartment) => group.name)
                .join("、") || "未分组"
            }}</template>
          </el-table-column>
          <template v-if="drawerIsDaily">
            <el-table-column label="上班打卡" min-width="145">
              <template #default="{ row }">{{
                formatClock(row.check_in, row.work_date)
              }}</template>
            </el-table-column>
            <el-table-column label="下班打卡" min-width="145">
              <template #default="{ row }">{{
                formatClock(row.check_out, row.work_date)
              }}</template>
            </el-table-column>
            <el-table-column label="应下班时间" min-width="145">
              <template #default="{ row }">{{
                expectedCheckout(row)
              }}</template>
            </el-table-column>
            <el-table-column label="加班时长" min-width="150" align="right">
              <template #default="{ row }">{{ dailyOvertime(row) }}</template>
            </el-table-column>
            <el-table-column
              v-for="column in dailyMeasureColumns"
              :key="column.prop"
              :label="column.label"
              min-width="120"
              align="right"
            >
              <template #default="{ row }">{{
                formatMeasuredValue(row[column.prop], column.prop)
              }}</template>
            </el-table-column>
            <el-table-column label="状态" min-width="150">
              <template #default="{ row }"
                ><div class="status-list">
                  <el-tag
                    v-for="item in rowStatuses(row)"
                    :key="item"
                    :type="statusTone(item)"
                    >{{ statusLabel(item, row) }}</el-tag
                  >
                </div></template
              >
            </el-table-column>
          </template>
          <template v-else>
            <el-table-column label="累计加班时长" min-width="160" align="right">
              <template #default="{ row }">{{ personOvertime(row) }}</template>
            </el-table-column>
            <el-table-column
              v-for="column in personColumns"
              :key="column.prop"
              :prop="column.prop"
              :label="column.label"
              :min-width="
                [
                  'late_count',
                  'leave_minutes',
                  'missing_count',
                  'overtime_pending_days'
                ].includes(column.prop)
                  ? 140
                  : 105
              "
              align="right"
            >
              <template #default="{ row }">
                {{ personValue(row, column.prop) }}
                <span
                  v-if="personPendingNote(row, column.prop)"
                  class="metric-pending"
                >
                  {{ personPendingNote(row, column.prop) }}
                </span>
              </template>
            </el-table-column>
          </template>
          <el-table-column label="请假类型" min-width="140">
            <template #default="{ row }">{{ leaveTypeLabel(row) }}</template>
          </el-table-column>
          <el-table-column
            v-if="!drawerIsDaily"
            label="明细"
            width="110"
            fixed="right"
          >
            <template #default="{ row }">
              <el-button link type="primary" @click="openPersonDaily(row, true)"
                >每日明细</el-button
              >
            </template>
          </el-table-column>
          <template #empty>
            <EmptyState
              :title="
                drawerLoading
                  ? '正在加载明细…'
                  : drawerData?.workday_count === 0
                    ? '休息日不计考勤'
                    : `当前范围没有${drawerSnapshot.title}`
              "
              :description="
                drawerData?.workday_count === 0
                  ? '周六、周日不纳入统计、人员明细和导出。'
                  : '明细按所点击指标及当时的日期、小组范围查询。'
              "
            />
          </template>
        </el-table>
        <div class="table-footer">
          <span>{{
            drawerData
              ? `共 ${count(drawerData.total)} ${drawerIsDaily ? "条记录" : "人"}`
              : "数量待加载"
          }}</span>
          <el-pagination
            v-model:current-page="drawerPage"
            :page-size="20"
            :total="drawerTotal"
            :pager-count="5"
            :disabled="drawerLoading || !drawerData"
            layout="prev, pager, next"
            @current-change="loadMetric"
          />
        </div>
      </div>
    </el-drawer>

    <footer class="permission-strip">
      <strong>按权限查看</strong>
      <span><b>个人</b>仅查看本人</span>
      <span><b>组长</b>查看自己负责的小组</span>
      <span><b>指定人员</b>查看全公司</span>
      <span class="source-note">飞书考勤 · IT-机器人同步</span>
    </footer>
  </div>
</template>

<style scoped lang="scss">
.attendance-page {
  padding: 20px;
  font-family: var(--font-sans);
  font-size: var(--text-base);
  color: var(--ink-strong);

  :deep(.pph-titles),
  :deep(.pph-actions) {
    flex-wrap: wrap;
    min-width: 0;
  }

  :deep(.pph-actions) {
    flex-shrink: 1;
  }

  :deep(.pm-label),
  :deep(.pm-unit),
  :deep(.pm-caption),
  :deep(.pe-desc),
  :deep(.el-alert__title),
  :deep(.el-input__inner),
  :deep(.el-range-input),
  :deep(.el-select__wrapper),
  :deep(.el-table),
  :deep(.el-tag) {
    font-size: var(--text-base);
  }

  :deep(.pm-num) {
    font-size: var(--text-2xl);
  }

  :deep(.el-table__header th) {
    color: var(--ink-body);
    background: var(--surface-sunken);
  }

  :deep(.el-table__empty-text) {
    width: 100%;
    line-height: 1.6;
  }

  :deep(.el-table .portal-empty),
  .trend-content :deep(.portal-empty),
  .groups-panel :deep(.portal-empty) {
    border: 0;
  }
}

.period-filter {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 20px;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}

.range-shortcuts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;

  button {
    min-height: 34px;
    padding: 6px 12px;
    font: inherit;
    color: var(--ink-body);
    cursor: pointer;
    background: var(--surface-panel);
    border: 1px solid var(--line);
    border-radius: var(--radius-md);

    &:hover,
    &:focus-visible {
      color: var(--brand-600);
      border-color: var(--brand-600);
    }

    &.selected {
      font-weight: 600;
      color: var(--brand-600);
      background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
      border-color: var(--brand-600);
    }
  }
}

.range-picker {
  flex: 0 1 320px;
  max-width: 100%;
}

.data-meta,
.panel-heading,
.details-heading,
.table-footer {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: center;
  justify-content: space-between;
}

.data-meta {
  margin-bottom: 16px;
  color: var(--ink-muted);
}

.sync-notice {
  margin-bottom: 16px;
}

.calculation-note {
  margin: 0 0 16px;
  font-size: var(--text-base);
  line-height: 1.7;
  color: var(--ink-muted);
}

.status-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
  margin-bottom: 16px;
  color: var(--ink-muted);

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.metric-trigger {
  min-width: 0;
  padding: 0;
  font: inherit;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--radius-lg);

  :deep(.portal-metric) {
    height: 100%;
  }

  &:hover:not(:disabled) :deep(.portal-metric) {
    border-color: var(--brand-600);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }

  &:disabled {
    cursor: default;
  }
}

.record-facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 12px 20px;
  padding: 16px;
  margin: 0;
  font-size: var(--text-base);
  background: var(--surface-sunken);

  dt {
    color: var(--ink-muted);
  }

  dd {
    margin: 4px 0 0;
    color: var(--ink-strong);
    overflow-wrap: anywhere;
  }
}

.record-note,
.metric-explanation,
.metric-pending {
  font-size: var(--text-base);
  color: var(--ink-muted);
}

.metric-pending {
  display: block;
}

.record-note {
  padding: 0 16px 16px;
  margin: 0;
  background: var(--surface-sunken);
}

.metric-details {
  container-type: inline-size;
  font-family: var(--font-sans);
  font-size: var(--text-base);

  .record-facts {
    position: sticky;
    left: 0;
    width: 100cqw;
  }

  :deep(.el-table),
  :deep(.el-tag),
  :deep(.pe-desc) {
    font-size: var(--text-base);
  }

  :deep(.el-table__empty-text) {
    width: 100%;
    line-height: 1.6;
  }

  :deep(.portal-empty) {
    border: 0;
  }
}

.metric-detail-head {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;

  p {
    margin: 0;
    color: var(--ink-body);
  }
}

.attendance-metrics {
  grid-template-columns: repeat(6, minmax(0, 1fr));
  margin-bottom: 16px;
}

.chart-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
  gap: 16px;
  margin-bottom: 16px;
}

.overtime-panel {
  margin-bottom: 16px;

  .panel-heading {
    margin-bottom: 8px;
  }

  .calculation-note {
    margin: 0;
  }
}

.overtime-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;

  :deep(.el-button) {
    height: auto;
    margin-left: 0;
    font-size: var(--text-base);
    line-height: 1.6;
    text-align: left;
    white-space: normal;
  }
}

.panel {
  min-width: 0;
  padding: 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
}

.panel h3 {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
}

.panel-heading {
  margin-bottom: 14px;

  span {
    color: var(--ink-muted);
  }
}

.trend-content,
.trend-chart {
  height: 256px;
}

.trend-content :deep(.portal-empty) {
  justify-content: center;
  height: 100%;
}

.group-list {
  display: flex;
  flex-direction: column;
  gap: 20px;
  max-height: 256px;
  padding: 12px 0;
  overflow-y: auto;
}

.group-row {
  display: grid;
  grid-template-columns: minmax(84px, 1fr) minmax(40px, 2fr) max-content 64px;
  gap: 12px;
  align-items: center;
}

.group-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.group-track {
  height: 12px;
  overflow: hidden;
  background: var(--surface-sunken);
  border-radius: var(--radius-lg);
}

.group-fill {
  height: 100%;
  background: var(--success);
  border-radius: inherit;

  &.is-low {
    background: var(--warning);
  }
}

.group-count,
.group-rate {
  font-family: var(--font-mono);
  font-size: var(--text-base);
  text-align: right;
}

.details-heading {
  margin-bottom: 16px;

  p {
    margin: 6px 0 0;
    color: var(--ink-muted);
  }
}

.detail-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;

  .el-input {
    width: 180px;
  }

  .el-select {
    width: 140px;
  }
}

.status-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.table-footer {
  margin-top: 16px;
  color: var(--ink-muted);
}

.permission-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 16px 24px;
  align-items: center;
  padding: 16px 18px;
  margin-top: 16px;
  color: var(--ink-muted);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);

  strong,
  b {
    font-weight: 600;
    color: var(--ink-strong);
  }

  b {
    margin-right: 10px;
  }
}

.source-note {
  margin-left: auto;
}

@media (width <= 1200px) {
  .attendance-metrics {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .chart-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (width <= 640px) {
  .attendance-page {
    padding: 12px;
  }

  .attendance-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .panel {
    padding: 14px;
  }

  .detail-filters {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;

    .el-input,
    .el-select {
      width: 100%;
    }
  }

  .group-row {
    grid-template-columns: minmax(60px, 1fr) minmax(28px, 1fr) max-content 54px;
    gap: 8px;
  }

  .table-footer :deep(.el-pagination) {
    max-width: 100%;
    overflow-x: auto;
  }

  .source-note {
    width: 100%;
    margin-left: 0;
  }

  .range-picker {
    flex-basis: 100%;
    width: 100%;
  }
}
</style>

<style lang="scss">
@media (width <= 640px) {
  .attendance-range-popper.el-picker__popper {
    max-width: calc(100vw - 24px);

    .el-date-range-picker {
      width: 100%;
    }

    .el-picker-panel__body {
      display: block;
      min-width: 0;
      max-height: min(55vh, 440px);
      overflow-y: auto;
    }

    .el-date-range-picker__content {
      float: none;
      display: block;
      width: 100%;
    }
  }
}
</style>
