<script setup lang="ts">
/**
 * 备货跟踪（阶段 2：记录运营决定，不创建外部单据）。
 * 方案：docs/operations/2026-09-24-备货执行跟踪-最终方案.md 4.6。
 * 版式：PageHeader → 只读边界 → 分组状态筛选 → 任务表格 → 数据来源；详情在表格行内展开。
 */
import {
  computed,
  nextTick,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  reactive,
  ref,
  watch
} from "vue";
import { useRoute, useRouter } from "vue-router";
import { useUserStoreHook } from "@/store/modules/user";
import { Refresh, Search } from "@element-plus/icons-vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import QuantityEvidence from "./QuantityEvidence.vue";
import { quantitySummary, trackingReadError } from "./copy";
import DecisionDialog from "./DecisionDialog.vue";
import PurchaseDialog from "./PurchaseDialog.vue";
import ShippingPanel from "./ShippingPanel.vue";
import BatchPanel from "./BatchPanel.vue";
import ReportPanel from "./ReportPanel.vue";
import ArrangementDialog from "./ArrangementDialog.vue";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import {
  canDecide,
  defaultDecision,
  channels,
  decisionBlockedReason,
  todayInShanghai
} from "./decision";
import {
  fetchTrackSummary,
  fetchTrackTask,
  fetchTrackTasks,
  type TrackDecisionResult,
  type TrackBatch,
  type TrackSummary,
  type TrackTask,
  type TrackTaskDetail
} from "@/api/restock-tracking";

defineOptions({ name: "RestockTracking" });

type Tone = "success" | "warning" | "danger" | "brand" | "neutral";
const route = useRoute();
const router = useRouter();
const userStore = useUserStoreHook();
const trackingPath = "/restock-tracking/index";
const focusedTaskId = ref<number | null>(null);
const focusError = ref("");
const isTaskFocus = computed(
  () => route.query.taskId != null && route.query.taskId !== ""
);
let active = true;
let activations = 0;
let appliedEntry = "";
let summaryRequest = 0;

const summary = ref<TrackSummary | null>(null);
const summaryError = ref("");
const rows = ref<TrackTask[]>([]);
const total = ref(0);
const loading = ref(false);
const listError = ref("");
const details = reactive<Record<number, TrackTaskDetail | "loading" | "error">>(
  {}
);
const expanded = ref<number[]>([]);
const showHeadPending = ref(false);
const selectedTasks = ref<TrackTask[]>([]);
const decisionDialog = ref<{
  tasks: TrackTask[];
  batch: boolean;
  initialAction: "确认" | "改量" | "暂缓" | "不补";
  localOnly?: boolean;
} | null>(null);
const selectedBatch = ref<TrackBatch | null>(null);
const purchasingTask = ref<TrackTask | null>(null);
const shippingPanel = ref<{ taskId?: number } | null>(null);
const reportPanel = ref(false);
function closeReport() {
  reportPanel.value = false;
  if (route.query.view === "reports") {
    const { view: _view, ...query } = route.query;
    void router.replace({ path: trackingPath, query });
  }
}
function purchaseUpdated() {
  for (const key of Object.keys(details)) delete details[Number(key)];
  void loadTasks();
}
const arrangingTask = ref<TrackTask | null>(null);
function selectBatch(batch: TrackBatch | null) {
  selectedBatch.value = batch;
  arrangingTask.value = null;
  clearFilters();
}
function arrangementSaved() {
  arrangingTask.value = null;
  void loadTasks();
}
let listRequest = 0;
let detailEpoch = 0;
let restoringSelection = false;
const decisionGroups = [
  { key: "buy", label: "新采购" },
  { key: "local", label: "本地仓发" }
] as const;

const filters = reactive({
  workView: "" as "" | "action" | "arrival",
  card: "" as string,
  store: "",
  owner: "",
  urgency: "",
  category: "",
  q: "",
  closed: false,
  page: 1,
  size: 20
});

const summaryScope = computed(() => {
  const scope = summary.value?.scope;
  return `统计范围：${scope?.owner || "全部可见负责人"} · ${scope?.store || "全部授权店铺"}的未关闭任务`;
});

/** 顶部按店铺、负责人统计；其他任务筛选不改变统计口径。 */
const cards = computed(() => {
  const s = summary.value?.byStatus ?? {};
  const r = summary.value?.byResponsibility ?? {};
  const overdue = summary.value?.overdue ?? 0;
  return [
    {
      key: "待运营确认",
      label: "待运营确认",
      value: s["待运营确认"] ?? 0,
      caption: "尚未确认补货建议"
    },
    {
      key: "overdue",
      label: "已逾期",
      value: overdue,
      caption: "运营 / 采购 / 审批节点"
    },
    {
      key: "系统判断不补",
      label: "建议0件待复核",
      value: s["系统判断不补"] ?? 0,
      caption: "需确认是否确实不补"
    },
    {
      key: "物流",
      label: "物流在途",
      value: r["物流"] ?? 0,
      caption: "待 FBA 收货"
    },
    {
      key: "供应",
      label: "采购在途",
      value: r["供应"] ?? 0,
      caption: "待采购到货"
    },
    {
      key: "系统问题",
      label: "系统问题",
      value: s["系统问题"] ?? 0,
      caption: "缺备货建议或负责人账号"
    }
  ] as {
    key: string;
    label: string;
    value: number;
    caption: string;
  }[];
});

function cardQuery(key: string) {
  if (!key) return {};
  if (key === "overdue") return { overdue: true };
  if (key === "物流" || key === "供应") return { responsibility: key };
  return { status: key };
}

const latestRun = computed(() => summary.value?.latestRun ?? null);
const dataRun = computed(() => summary.value?.lastSuccess ?? null);
const staleDataDate = computed(() => {
  const snapshotDate = dataRun.value?.snapshotDate;
  return snapshotDate && snapshotDate < todayInShanghai() ? snapshotDate : "";
});
const isAdmin = computed(() => summary.value?.access?.admin === true);
const runSummary = computed(() =>
  isAdmin.value ? (dataRun.value?.summary ?? {}) : {}
);
const canBatchDecide = computed(
  () =>
    !loading.value &&
    !listError.value &&
    selectedTasks.value.length > 0 &&
    selectedTasks.value.length <= 50 &&
    selectedTasks.value.every(canDecide)
);

function currentRequest(request: number, account: string) {
  return (
    request === listRequest &&
    active &&
    route.path === trackingPath &&
    account === userStore.username
  );
}

function focusTask() {
  if (!active || route.path !== trackingPath || !focusedTaskId.value) return;
  const element = document.getElementById(
    `restock-task-${focusedTaskId.value}`
  );
  const productRow = tableRef.value?.$el?.querySelector(".rt-target");
  productRow?.scrollIntoView({ block: "start" });
  element?.focus({ preventScroll: true });
}

async function loadSummary() {
  const request = ++summaryRequest;
  const account = userStore.username;
  summaryError.value = "";
  try {
    const result = await fetchTrackSummary({
      store: filters.store,
      owner: filters.owner
    });
    if (
      request !== summaryRequest ||
      account !== userStore.username ||
      !active ||
      route.path !== trackingPath
    )
      return;
    summary.value = result;
    await nextTick();
    focusTask();
  } catch (e: any) {
    if (
      request === summaryRequest &&
      active &&
      account === userStore.username &&
      route.path === trackingPath
    )
      summaryError.value = trackingReadError(e, "汇总");
  }
}

function clearDetails() {
  detailEpoch++;
  for (const id of Object.keys(details)) delete details[Number(id)];
}

async function loadTasks() {
  const request = ++listRequest;
  const account = userStore.username;
  const taskId = focusedTaskId.value;
  clearDetails();
  loading.value = true;
  listError.value = "";
  try {
    if (focusError.value) throw new Error(focusError.value);
    // 先取授权详情，确定开/关状态，再按 ID 查询；不使用商品关键词近似定位。
    const focused = taskId ? await fetchTrackTask(taskId) : null;
    if (!currentRequest(request, account)) return;
    if (focused) {
      filters.closed = !!focused.closedAt;
      filters.page = 1;
    }
    const res = await fetchTrackTasks(
      focused
        ? {
            task_id: taskId,
            closed: !!focused.closedAt,
            page: 1,
            size: filters.size
          }
        : {
            ...cardQuery(filters.card),
            work_view: filters.workView || undefined,
            batch_id: selectedBatch.value?.id,
            store: filters.store || undefined,
            owner: filters.owner || undefined,
            urgency: filters.urgency || undefined,
            category: filters.category || undefined,
            q: filters.q.trim() || undefined,
            closed: filters.closed || undefined,
            page: filters.page,
            size: filters.size
          }
    );
    if (!currentRequest(request, account)) return;
    if (focused) {
      res.items = res.items.filter(row => row.id === taskId);
      res.total = res.items.length;
      if (!res.items.length)
        throw new Error("任务状态已变化或不在可见范围内，请重新加载核对。");
      if (res.items[0].version === focused.version) details[taskId] = focused;
      expanded.value = [taskId];
    }
    const lastPage = Math.max(1, Math.ceil(res.total / filters.size));
    if (filters.page > lastPage) {
      filters.page = lastPage;
      await loadTasks();
      return;
    }
    restoringSelection = true;
    rows.value = res.items;
    total.value = res.total;
    expanded.value = expanded.value.filter(id =>
      rows.value.some(row => row.id === id)
    );
    selectedTasks.value = selectedTasks.value.map(
      task => rows.value.find(row => row.id === task.id) || task
    );
    await nextTick();
    if (!currentRequest(request, account)) return;
    tableRef.value?.clearSelection();
    for (const task of selectedTasks.value)
      tableRef.value?.toggleRowSelection(task, true);
    restoringSelection = false;
    for (const row of rows.value) {
      if (expanded.value.includes(row.id)) void loadDetail(row);
    }
  } catch (e: any) {
    if (currentRequest(request, account)) {
      listError.value =
        taskId && e?.response?.status === 404
          ? "找不到这条备货任务，可能已删除或不在你的可见范围内。"
          : taskId && e?.response?.status === 403
            ? "你当前无权查看这条备货任务，请联系管理员核对访问范围。"
            : focusError.value || trackingReadError(e, "任务列表");
    }
  } finally {
    if (currentRequest(request, account)) {
      loading.value = false;
      restoringSelection = false;
      if (taskId) {
        await nextTick();
        if (currentRequest(request, account)) focusTask();
      }
    }
  }
}

async function refresh() {
  if (!active || route.path !== trackingPath) return;
  await Promise.all([loadSummary(), loadTasks()]);
}

function entryKey() {
  return JSON.stringify([
    userStore.username,
    route.query.taskId,
    route.query.view,
    route.query.owner,
    route.query.store
  ]);
}

function applyEntry() {
  const key = entryKey();
  if (key === appliedEntry) return;
  appliedEntry = key;
  reportPanel.value = route.query.view === "reports";
  listRequest++;
  summaryRequest++;
  clearDetails();
  clearSelection();
  rows.value = [];
  expanded.value = [];
  summary.value = null;
  decisionDialog.value = null;
  selectedBatch.value = null;
  arrangingTask.value = null;
  total.value = 0;
  Object.assign(filters, {
    workView: "",
    card: "",
    store: "",
    owner: "",
    urgency: "",
    category: "",
    q: "",
    closed: false,
    page: 1
  });
  const raw = route.query.taskId;
  focusedTaskId.value =
    typeof raw === "string" &&
    /^[1-9]\d*$/.test(raw) &&
    Number.isSafeInteger(Number(raw))
      ? Number(raw)
      : null;
  focusError.value =
    isTaskFocus.value && !focusedTaskId.value
      ? "任务编号无效，请从产品经营入口重新打开。"
      : "";
  if (!isTaskFocus.value) {
    filters.owner =
      typeof route.query.owner === "string" ? route.query.owner : "";
    filters.store =
      typeof route.query.store === "string" && route.query.store !== "all"
        ? route.query.store
        : "";
  }
}

function leaveTaskFocus() {
  const { taskId: _taskId, ...query } = route.query;
  void router.replace({ path: trackingPath, query });
}

function productLocation(row: TrackTask) {
  return {
    name: "OpsTerminalProduct",
    query: {
      sid: row.sid,
      asin: row.asin,
      sellerSku: row.sellerSku,
      localSku: row.localSku || "",
      shop: row.store
    }
  };
}

function search() {
  clearSelection();
  filters.page = 1;
  loadTasks();
  if (
    !summary.value ||
    summary.value.scope?.store !== filters.store ||
    summary.value.scope?.owner !== filters.owner
  )
    void loadSummary();
}

function pickWorkView() {
  filters.card = "";
  filters.closed = false;
  search();
}

function pickCard(key: string) {
  filters.closed = false;
  filters.workView = "";
  filters.card = filters.card === key ? "" : key;
  search();
}

function toggleClosed() {
  if (filters.closed) {
    filters.card = "";
    filters.workView = "";
  }
  search();
}

function clearFilters() {
  filters.workView = "";
  filters.card = "";
  filters.store = "";
  filters.owner = "";
  filters.urgency = "";
  filters.category = "";
  filters.q = "";
  filters.closed = false;
  search();
}

const tableRef = ref();

function changePage() {
  if (loading.value) return;
  clearSelection();
  void loadTasks();
}

function clearSelection() {
  selectedTasks.value = [];
  tableRef.value?.clearSelection();
}

function selectable(row: TrackTask) {
  return (
    canDecide(row) &&
    (selectedTasks.value.length < 50 ||
      selectedTasks.value.some(task => task.id === row.id))
  );
}

function onSelectionChange(tasks: TrackTask[]) {
  if (restoringSelection) return;
  // 表头全选可能一次选中整页，在这里同样限制为 50 条。
  selectedTasks.value = tasks.slice(0, 50);
  if (tasks.length > 50) {
    restoringSelection = true;
    for (const task of tasks.slice(50))
      tableRef.value?.toggleRowSelection(task, false);
    restoringSelection = false;
  }
}

function openDecision(
  tasks: TrackTask[],
  batch = false,
  initialAction?: "改量" | "暂缓" | "不补"
) {
  if (
    loading.value ||
    listError.value ||
    !tasks.length ||
    tasks.length > 50 ||
    tasks.some(task => !canDecide(task))
  )
    return;
  decisionDialog.value = {
    tasks: tasks.map(task => ({ ...task })),
    batch,
    initialAction: initialAction || (batch ? "暂缓" : defaultDecision(tasks[0]))
  };
}

async function onDecisionSettled(results: TrackDecisionResult[]) {
  const saved = results.filter(result => result.ok);
  if (!saved.length) return;
  const savedIds = new Set(saved.map(result => result.taskId));
  selectedTasks.value = selectedTasks.value.filter(
    task => !savedIds.has(task.id)
  );
  for (const result of saved) {
    const row = rows.value.find(task => task.id === result.taskId);
    if (row && result.task) Object.assign(row, result.task);
  }
  await refresh();
}

function openLocalReview(row: TrackTask) {
  if (loading.value || listError.value || !row.canReviewLocal) return;
  decisionDialog.value = {
    tasks: [{ ...row }],
    batch: false,
    initialAction: "改量",
    localOnly: true
  };
}

function reloadDecision() {
  decisionDialog.value = null;
  void refresh();
}

/** 点整行展开 / 收起；点小箭头时表格自己会切换，这里不再重复切一次 */
function onRowClick(row: TrackTask, _column: unknown, event: MouseEvent) {
  if (
    (event.target as HTMLElement | null)?.closest(
      ".el-table__expand-icon, .el-table-column--selection, .el-checkbox, button, a, input, [role='button']"
    )
  )
    return;
  tableRef.value?.toggleRowExpansion(row);
}

/** 展开时才去取详情；加载失败的下次展开重取 */
function onExpand(row: TrackTask, expandedRows: TrackTask[]) {
  if (loading.value) return;
  expanded.value = expandedRows.map(r => r.id);
  if (expanded.value.includes(row.id)) void loadDetail(row);
}

async function loadDetail(row: TrackTask) {
  if (details[row.id] && details[row.id] !== "error") return;
  const epoch = detailEpoch;
  details[row.id] = "loading";
  try {
    const detail = await fetchTrackTask(row.id);
    if (epoch !== detailEpoch || !active || route.path !== trackingPath) return;
    details[row.id] = detail;
    Object.assign(row, detail);
  } catch {
    if (epoch === detailEpoch) details[row.id] = "error";
  }
}

function detailOf(id: number): TrackTaskDetail | null {
  const d = details[id];
  return d && typeof d === "object" ? d : null;
}

const nf = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 });
function qty(n: unknown) {
  const v = Number(n ?? 0);
  return Number.isFinite(v) ? nf.format(v) : "未登记";
}
function dt(iso: string | null | undefined) {
  if (!iso) return "";
  const s = String(iso).replace("T", " ");
  return s.slice(5, 16);
}
function fullDt(iso: string | null | undefined) {
  return iso ? String(iso).replace("T", " ").slice(0, 16) : "未设置";
}
function day(iso: string | null | undefined) {
  return iso ? String(iso).slice(0, 10) : "";
}

const CHAIN_CHANNEL: Record<string, string> = {
  air: "空派",
  kahang: "卡航",
  sea: "海运"
};
const URGENCY_TONE: Record<string, Tone> = {
  已断货: "danger",
  紧急: "warning"
};
const RUN_LABEL: Record<string, string> = {
  success: "成功",
  running: "进行中",
  failed: "失败",
  no_data: "建议未生成"
};
function statusTone(row: TrackTask): Tone {
  if (row.overdue) return "danger";
  if (row.closedAt) return "success";
  if (row.responsibility === "系统") return "warning";
  if (
    [
      "待运营确认",
      "系统判断不补",
      "待采购下单",
      "发货审批中",
      "待提采购计划",
      "待提交发货",
      "待复核",
      "已暂缓"
    ].includes(row.status)
  )
    return "warning";
  return "neutral";
}
function statusLabel(
  status: string,
  decision?: string | null,
  responsibility?: string
) {
  if (status === "系统判断不补" && responsibility === "运营")
    return "建议0件复核逾期";
  if (status === "待采购下单" && responsibility === "采购")
    return "采购下单逾期";
  if (status === "发货审批中" && responsibility === "审批")
    return "发货审批逾期";
  if (status === "已暂缓 / 不补" && decision)
    return decision === "暂缓" ? "已暂缓" : decision;
  return status === "系统判断不补" ? "建议0件待复核" : status;
}
const ALERT_LABEL: Record<string, string> = {
  urgent: "连续断货",
  second: "二次补货"
};
const SOURCE_LABEL: Record<string, string> = {
  建议: "备货建议",
  预警: "补货预警",
  断货品: "断货品筛查"
};
function sourceLabel(source: string | undefined) {
  return source ? SOURCE_LABEL[source] || source : "未记录";
}
const BRIDGE_LABEL: Record<string, string> = {
  covered: "已有补入预计能衔接销售需求",
  gap: "预计会断货",
  no_supply: "无后续补入",
  no_sales: "无销量",
  eta_unknown: "到货时间未知"
};

/** 建议列：要采购 / 要本地发；建议为 0 时说明货在不在路上 */
function suggestion(row: TrackTask) {
  const l = row.latest || {};
  const parts: string[] = [];
  if (l.buy_total > 0) parts.push(quantitySummary(l, "buy"));
  if (l.local_total > 0) parts.push(quantitySummary(l, "local"));
  if (row.category !== "系统问题") {
    if (l.buy_total == null) parts.push("建议新采购数量未提供");
    if (l.local_total == null) parts.push("建议从本地仓发数量未提供");
  }
  if (parts.length) return parts;
  if (row.category === "系统问题") return ["建议表无此商品"];
  const existing = ["建议补 0 件"];
  if (l.transit > 0) existing.push(`FBA 在途 ${qty(l.transit)} 件`);
  if (l.buying > 0) existing.push(`采购中 ${qty(l.buying)} 件`);
  return [existing.join(" · ")];
}

function reviewEvidence(row: TrackTask) {
  if (row.category === "系统问题")
    return "预警命中，但建议表没有该商品，需核对数据";
  const l = row.latest || {};
  const facts: string[] = [];
  if (l.transit_unknown > 0)
    facts.push(
      `运输方式未确认的在途 ${qty(l.transit_unknown)} 件 · 到货时间待确认`
    );
  if (l.fba_available != null)
    facts.push(`FBA 可售 ${qty(l.fba_available)} 件`);
  if (l.sales_14d > 0) facts.push(`近 14 天销量 ${qty(l.sales_14d)} 件`);
  else if (l.sales_14d === 0) facts.push("近 14 天无销量，需核对历史销速");
  if (l.bridge_state === "gap" && l.gap_days > 0)
    facts.push(`预计缺货 ${qty(l.gap_days)} 天`);
  return facts.join(" · ") || "该建议缺少库存、销量等风险数据";
}

function deadlineText(iso: string | null | undefined) {
  return iso ? `截止 ${fullDt(iso)}` : "未设置期限";
}

function canPurchase(row: TrackTask) {
  return (
    !!row.canManagePurchase &&
    !row.closedAt &&
    ((["确认", "改量"].includes(row.decision || "") &&
      !row.decisionInfo?.reviewExpired &&
      Object.values(row.decisionInfo?.buy || {}).some(n => n > 0)) ||
      ["采购结果待核", "采购进度待同步", "待采购下单", "采购在途"].includes(
        row.purchaseStage || ""
      ))
  );
}
function primaryAction(row: TrackTask) {
  if (row.canReviewLocal && row.status === "待复核") return "复核本地发货量";
  if (
    canPurchase(row) &&
    [
      "采购结果待核",
      "采购进度待同步",
      "待提采购计划",
      "待采购下单",
      "采购在途"
    ].includes(row.status)
  )
    return row.status === "采购结果待核" ? "核实采购结果" : "办理采购 / 结果";
  if (canDecide(row) && !["确认", "改量"].includes(row.decision || ""))
    return "处理备货建议";
  if (
    ["待提交发货", "发货审批中", "发货待核实", "物流在途"].includes(row.status)
  )
    return "查看发货进度";
  if (canDecide(row)) return "处理备货建议";
  return "查看依据";
}
function runPrimary(row: TrackTask) {
  const label = primaryAction(row);
  if (label === "核实采购结果" || label === "办理采购 / 结果")
    purchasingTask.value = row;
  else if (label === "复核本地发货量") openLocalReview(row);
  else if (label === "处理备货建议") openDecision([row]);
  else if (label === "查看发货进度") shippingPanel.value = { taskId: row.id };
  else tableRef.value?.toggleRowExpansion(row);
}

/** 卡在哪 / 下一步 */
function stuck(row: TrackTask) {
  if (row.closedAt) return row.closeReason || "任务已关闭";
  if (
    row.status === "待复核" &&
    row.canReviewLocal &&
    row.decisionInfo?.reviewExpired
  )
    return "建议或库存已变化，请复核本地发货量；原采购量保持不变";
  if (row.status === "系统问题") {
    return row.ownerUserId == null && row.category !== "系统问题"
      ? "负责人未关联门户账号"
      : "建议表中没有该商品";
  }
  switch (row.status) {
    case "采购进度待同步":
      return "原采购计划已完成，等待采购单据同步；不代表货已到，请查看采购记录，不要重复创建";
    case "采购结果待核":
      return "点击“核实采购结果”，到领星核实原提交；不要重复创建";
    case "待运营确认":
      return `运营尚未确认建议 · ${deadlineText(row.dueAt)}`;
    case "运营逾期":
      return `运营确认已超期 · 原期限 ${fullDt(row.dueAt)}`;
    case "系统判断不补":
      return row.responsibility === "运营"
        ? `复核已逾期，请确认是否不补 · 原期限 ${fullDt(row.dueAt)}`
        : `待运营确认是否不补 · ${deadlineText(row.dueAt)}`;
    case "待提采购计划":
      return `补货数量已保存，尚未匹配到采购计划，请先查询办理结果 · ${deadlineText(row.decisionInfo?.actionDueAt)}`;
    case "待提交发货":
      return `发货数量已保存，尚未匹配到发货审批，请查看发货计划及提交结果 · ${deadlineText(row.decisionInfo?.actionDueAt)}`;
    case "待复核":
      return `待运营重新核对 · ${deadlineText(row.decisionInfo?.actionDueAt)}`;
    case "已暂缓":
    case "已暂缓 / 不补":
    case "不补":
      return `已记录${row.decision || row.status}${row.decisionInfo?.reviewDate ? ` · ${row.decisionInfo.reviewDate} 复核` : ""}`;
    case "待采购下单":
      return row.responsibility === "采购"
        ? `采购下单已超期，请跟进采购负责人 · 原期限 ${fullDt(row.purchaseDueAt)}`
        : `已有采购计划，待下单 · ${deadlineText(row.purchaseDueAt)}`;
    case "采购在途":
      return `等待采购到货${row.purchaseLate ? " · 已过预计到货日期，请核实到货情况" : ""}`;
    case "发货审批中":
      return row.responsibility === "审批"
        ? `发货审批已超期，请跟进当前审批人 · 原期限 ${fullDt(row.shipDueAt)}`
        : `待发货审批完成 · ${deadlineText(row.shipDueAt)}`;
    case "发货待核实":
      return "发货关联或发出证据需核对，请查看详情中的发货进度；此状态不代表审批已通过";
    case "物流在途":
      return `已记录在途，等待FBA收货${row.shipLate ? " · 已到预计到货日期，需核实收货情况" : ""}`;
    default:
      return row.status;
  }
}

const compareRows = [
  { label: "新采购量", key: "buy_total" },
  { label: "本地仓发", key: "local_total" },
  { label: "FBA 可售", key: "fba_available" },
  { label: "近 14 天销量", key: "sales_14d" },
  { label: "FBA 在途", key: "transit" },
  { label: "采购中", key: "buying" }
];

const filterOptions = computed(
  () => summary.value?.filters ?? { stores: [], owners: [] }
);
/** 有没有加筛选：决定空态说「筛空」还是「还没有任务」 */
const filtering = computed(() =>
  Boolean(
    filters.card ||
      filters.store ||
      filters.owner ||
      filters.urgency ||
      filters.category ||
      filters.q.trim() ||
      filters.closed
  )
);

watch(
  () => [route.path, entryKey()],
  () => {
    if (!active || route.path !== trackingPath || entryKey() === appliedEntry)
      return;
    applyEntry();
    void refresh();
  }
);

onMounted(() => {
  applyEntry();
  void refresh();
});
onActivated(() => {
  active = true;
  if (activations++ === 0) return;
  applyEntry();
  void refresh();
});
function suspend() {
  active = false;
  reportPanel.value = false;
  listRequest++;
  summaryRequest++;
  clearDetails();
  loading.value = false;
}
onDeactivated(suspend);
onBeforeUnmount(suspend);
</script>

<template>
  <div class="rt-page">
    <PageHeader
      icon="ph/package"
      title="备货跟踪"
      subtitle="查看铺货补货任务的处理状态、负责人和期限"
    >
      <el-button class="studio-ghost" @click="reportPanel = true"
        >卡点报表与提醒</el-button
      >
      <el-button class="studio-ghost" @click="shippingPanel = {}"
        >发货计划</el-button
      >
      <el-button
        class="studio-ghost"
        :icon="Refresh"
        :loading="loading"
        @click="refresh"
      >
        刷新
      </el-button>
    </PageHeader>

    <ReportPanel
      v-if="reportPanel"
      :key="userStore.username"
      :stores="summary?.filters?.stores || []"
      :owners="summary?.filters?.owners || []"
      :initial-store="filters.store"
      :initial-owner="filters.owner"
      @close="closeReport"
    />

    <div class="rt-body">
      <NoticeBar
        tone="info"
        :title="summary?.access?.pilotEnabled ? '运营处理试点' : '备货跟踪'"
      >
        先核对建议数量并保存补货决定，再通过“办理采购 /
        结果”创建领星采购计划。在“发货计划”中选货、合并生成计划和
        Excel，再选择运输要求提交审批并跟踪进度。
      </NoticeBar>

      <NoticeBar
        v-if="staleDataDate"
        tone="warning"
        title="任务数据尚未更新到今天"
      >
        当前任务依据为 {{ staleDataDate }}
        的建议；库存、执行进度和逾期统计尚未按今天的数据更新，不能据此判断今天是否逾期。“刷新”只重新读取已生成的任务，不会重新生成或计算任务。
      </NoticeBar>

      <NoticeBar
        v-if="isTaskFocus"
        tone="info"
        :title="focusedTaskId ? `定位任务 #${focusedTaskId}` : '任务链接无效'"
      >
        当前按任务编号定位；返回任务列表后可筛选其他记录。
        <template #actions
          ><el-button class="studio-ghost" @click="leaveTaskFocus"
            >返回任务列表</el-button
          ></template
        >
      </NoticeBar>

      <EmptyState
        v-if="summaryError"
        icon="ph/warning"
        title="汇总没加载出来"
        :description="summaryError"
      >
        <el-button class="studio-ghost" @click="loadSummary"
          >重试汇总</el-button
        >
      </EmptyState>

      <SectionCard v-else-if="summary && !summary.ready" title="还没有数据">
        <EmptyState
          icon="ph/tray"
          title="备货跟踪暂未准备好"
          description="请联系管理员完成系统初始化，再刷新查看补货任务。"
        />
      </SectionCard>

      <template v-if="summary?.ready !== false">
        <p
          v-if="summary && !summaryError"
          class="rt-summary-scope"
          role="status"
        >
          {{ summaryScope }}；其他筛选只影响下方列表。
        </p>
        <div
          v-if="summary && !summaryError"
          class="rt-overview"
          aria-label="按进度筛选任务"
          :inert="isTaskFocus || undefined"
        >
          <section class="rt-overview-group rt-overview-action">
            <div class="rt-overview-heading">
              <h3>待处理与逾期</h3>
              <span>运营待确认、复核及各环节逾期</span>
            </div>
            <MetricGrid nowrap>
              <MetricCard
                v-for="c in cards.slice(0, 3)"
                :key="c.key"
                :label="c.label"
                :value="c.value"
                :caption="c.caption"
                :tone="
                  c.value
                    ? c.key === 'overdue'
                      ? 'danger'
                      : 'warning'
                    : 'default'
                "
                clickable
                :active="filters.card === c.key"
                @click="pickCard(c.key)"
              />
            </MetricGrid>
          </section>
          <section class="rt-overview-group rt-overview-flow">
            <div class="rt-overview-heading">
              <h3>在途跟踪</h3>
              <span>采购中或运输中，继续跟踪到货</span>
            </div>
            <MetricGrid nowrap>
              <MetricCard
                v-for="c in cards.slice(3, 5)"
                :key="c.key"
                :label="c.label"
                :value="c.value"
                :caption="c.caption"
                clickable
                :active="filters.card === c.key"
                @click="pickCard(c.key)"
              />
            </MetricGrid>
          </section>
          <section class="rt-overview-group rt-overview-data">
            <div class="rt-overview-heading">
              <h3>已开任务的数据问题</h3>
              <span>{{
                isAdmin ? "未开任务的待核实名单见下方" : "缺少建议或负责人信息"
              }}</span>
            </div>
            <MetricGrid nowrap>
              <MetricCard
                :label="cards[5].label"
                :value="cards[5].value"
                :caption="cards[5].caption"
                :tone="cards[5].value ? 'warning' : 'default'"
                clickable
                :active="filters.card === '系统问题'"
                @click="pickCard('系统问题')"
              />
            </MetricGrid>
          </section>
        </div>

        <BatchPanel
          v-if="!isTaskFocus"
          :key="userStore.username"
          :selected="selectedBatch"
          :stores="filterOptions.stores"
          :owners="filterOptions.owners"
          :initial-store="filters.store"
          :initial-owner="filters.owner"
          :is-admin="isAdmin"
          @select="selectBatch"
          @shipped="
            purchaseUpdated();
            shippingPanel = {};
          "
        />
        <SectionCard
          :title="
            selectedBatch ? `本批任务 · ${selectedBatch.name}` : '补货任务'
          "
          :subtitle="`${filters.closed ? '已关闭' : '未关闭'}任务 ${total} 条 · 建议数据日期 ${dataRun?.snapshotDate || (summaryError ? '汇总读取失败，请核对单条任务日期' : '读取中')} · ${selectedBatch ? '按人工优先级、系统急缓排序' : '数据问题排后，其余按系统急缓排序'}`"
          variant="strong"
          flush
        >
          <template #extra>
            <span class="rt-summary-scope"
              >上方统计随店铺、负责人筛选；仅列常用状态</span
            >
            <el-button
              class="studio-ghost"
              :disabled="isTaskFocus"
              @click="clearFilters"
              >重置筛选</el-button
            >
          </template>
          <div v-if="!isTaskFocus" class="rt-toolbar">
            <SegmentedControl
              v-model="filters.workView"
              aria-label="任务处理范围"
              :options="[
                { label: '全部任务', value: '' },
                { label: '需要我处理', value: 'action' },
                { label: '跟踪到货', value: 'arrival' }
              ]"
              @update:model-value="pickWorkView"
            />
            <span class="rt-summary-scope"
              >需要我处理：确认、复核、办理采购或发货，以及异常进度跟进；跟踪到货：暂时只需等待收货。</span
            >
          </div>
          <div
            v-if="selectedTasks.length"
            class="rt-toolbar"
            :inert="loading || undefined"
          >
            <SelectionBar
              :count="selectedTasks.length"
              unit="条"
              @clear="clearSelection"
            >
              <el-button
                class="studio-ghost"
                :disabled="!canBatchDecide"
                @click="openDecision(selectedTasks, true, '暂缓')"
                >批量暂缓</el-button
              >
              <el-button
                class="studio-ghost"
                :disabled="!canBatchDecide"
                @click="openDecision(selectedTasks, true, '不补')"
                >批量不补</el-button
              >
              <span class="rt-summary-scope"
                >最多 50 条 · 未确认保存的任务保留选择</span
              >
              <span
                v-if="selectedTasks.some(task => !canDecide(task))"
                class="rt-warn"
                >部分任务当前不能修改补货决定，请调整选择</span
              >
            </SelectionBar>
          </div>
          <div v-else class="rt-toolbar" :inert="isTaskFocus || undefined">
            <div class="rt-filter-field">
              <label>店铺</label>
              <el-select
                v-model="filters.store"
                aria-label="筛选店铺"
                placeholder="全部店铺"
                clearable
                filterable
                @change="search"
              >
                <el-option
                  v-for="s in filterOptions.stores"
                  :key="s"
                  :label="s"
                  :value="s"
                />
              </el-select>
            </div>
            <div class="rt-filter-field">
              <label>负责人</label>
              <el-select
                v-model="filters.owner"
                aria-label="筛选负责人"
                placeholder="全部负责人"
                clearable
                filterable
                @change="search"
              >
                <el-option
                  v-for="o in filterOptions.owners"
                  :key="o"
                  :label="o"
                  :value="o"
                />
              </el-select>
            </div>
            <div class="rt-filter-field">
              <label>急缓</label>
              <el-select
                v-model="filters.urgency"
                aria-label="筛选急缓"
                placeholder="全部急缓"
                clearable
                @change="search"
              >
                <el-option
                  v-for="u in ['已断货', '紧急', '二次补货', '常规']"
                  :key="u"
                  :label="u"
                  :value="u"
                />
              </el-select>
            </div>
            <div class="rt-filter-field">
              <label>分类</label>
              <el-select
                v-model="filters.category"
                aria-label="筛选分类"
                placeholder="全部分类"
                clearable
                @change="search"
              >
                <el-option
                  v-for="c in [
                    '要采购',
                    '要本地发',
                    '系统判断不补',
                    '物流在途',
                    '采购在途',
                    '系统问题'
                  ]"
                  :key="c"
                  :label="c === '系统判断不补' ? '建议0件待复核' : c"
                  :value="c"
                />
              </el-select>
            </div>
            <div class="rt-filter-field rt-filter-search">
              <label>搜索产品</label>
              <el-input
                v-model="filters.q"
                class="rt-search"
                aria-label="搜索产品"
                placeholder="ASIN / SKU / 品名"
                clearable
                @keyup.enter="search"
                @clear="search"
              />
            </div>
            <el-button type="primary" :icon="Search" @click="search"
              >查询</el-button
            >
            <el-checkbox v-model="filters.closed" @change="toggleClosed"
              >只看已关闭</el-checkbox
            >
          </div>

          <EmptyState
            v-if="listError"
            size="compact"
            icon="ph/warning"
            title="任务没加载出来"
            :description="listError"
          >
            <el-button class="studio-ghost" @click="loadTasks">重试</el-button>
          </EmptyState>

          <div v-else v-loading="loading" :inert="loading || undefined">
            <el-table
              ref="tableRef"
              :data="rows"
              class="studio-table rt-table"
              row-key="id"
              :expand-row-keys="expanded.map(String)"
              :row-class-name="
                ({ row }) =>
                  [
                    expanded.includes(row.id) ? 'rt-open' : '',
                    row.id === focusedTaskId ? 'rt-target' : ''
                  ].join(' ')
              "
              @row-click="onRowClick"
              @expand-change="onExpand"
              @selection-change="onSelectionChange"
            >
              <el-table-column
                type="selection"
                width="44"
                :selectable="selectable"
                reserve-selection
              />
              <el-table-column type="expand" width="36">
                <template #default="{ row }">
                  <div
                    :id="`restock-task-${row.id}`"
                    class="rt-detail"
                    tabindex="-1"
                  >
                    <p v-if="details[row.id] === 'loading'" class="rt-dim">
                      正在加载详情…
                    </p>
                    <p v-else-if="details[row.id] === 'error'" class="rt-warn">
                      详情没加载出来，再点一次这行重试。
                    </p>
                    <template v-else-if="detailOf(row.id)">
                      <div class="rt-detail-card">
                        <div class="rt-detail-lead">
                          <div>
                            <span class="rt-detail-kicker">当前环节</span>
                            <div class="rt-detail-current">
                              <StatusBadge :tone="statusTone(row)">{{
                                statusLabel(
                                  row.status,
                                  row.decision,
                                  row.responsibility
                                )
                              }}</StatusBadge>
                              <strong>{{ stuck(row) }}</strong>
                            </div>
                          </div>
                          <div class="rt-detail-dates">
                            <RouterLink
                              v-if="
                                router.hasRoute('OpsTerminalProduct') &&
                                row.sid &&
                                row.asin &&
                                row.sellerSku
                              "
                              :to="productLocation(row)"
                              class="rt-product-link"
                              @click.stop
                              >查看产品经营 →</RouterLink
                            >
                            <el-button
                              v-if="canDecide(detailOf(row.id)!)"
                              class="studio-ghost"
                              @click.stop="openDecision([detailOf(row.id)!])"
                              >处理备货建议</el-button
                            >
                            <span v-else>{{
                              decisionBlockedReason(detailOf(row.id)!)
                            }}</span>
                            <span
                              v-if="detailOf(row.id)!.decisionInfo?.actionDueAt"
                              >当前处理期限
                              {{
                                fullDt(
                                  detailOf(row.id)!.decisionInfo!.actionDueAt
                                )
                              }}</span
                            >
                            <span>首次进入跟踪 {{ fullDt(row.openedAt) }}</span>
                            <span v-if="row.dueAt"
                              >首次确认截止 {{ fullDt(row.dueAt) }}</span
                            >
                          </div>
                        </div>
                        <div class="rt-detail-grid">
                          <section class="rt-detail-section">
                            <h4 class="rt-sub">任务依据</h4>
                            <FactList>
                              <FactItem label="最初生成任务的依据">
                                {{ sourceLabel(row.openReason) }}
                                <span v-if="row.initial" class="rt-dim"
                                  >（功能启用时已有的补货需求）</span
                                >
                              </FactItem>
                              <FactItem label="当前分类">
                                {{ statusLabel(row.category) }}
                              </FactItem>
                              <FactItem
                                v-if="row.alertKinds.length"
                                label="当前预警"
                              >
                                {{
                                  row.alertKinds
                                    .map(k => ALERT_LABEL[k] || k)
                                    .join("、")
                                }}
                              </FactItem>
                              <FactItem
                                v-if="row.latest?.head_status"
                                label="头部品状态"
                              >
                                {{ row.latest.head_status }}
                              </FactItem>
                              <FactItem label="预计断货日">
                                {{ row.latest?.stockout_date || "未登记" }}
                              </FactItem>
                              <FactItem label="最早一批补货及预计到货日">
                                {{ row.latest?.earliest_supply || "未登记" }}
                              </FactItem>
                              <FactItem label="补货能否接上销售需求">
                                {{
                                  BRIDGE_LABEL[row.latest?.bridge_state] ||
                                  row.latest?.bridge_state ||
                                  "未登记"
                                }}
                                <span v-if="row.latest?.gap_days">
                                  · {{ row.latest.gap_days }} 天</span
                                >
                              </FactItem>
                              <FactItem
                                v-if="row.latest?.transit_unknown > 0"
                                label="运输方式未确认的在途数量"
                              >
                                {{ qty(row.latest.transit_unknown) }} 件 ·
                                到货时间待确认（已包含在 FBA 在途总量内）
                              </FactItem>
                              <FactItem label="风险核对依据">
                                {{ reviewEvidence(row) }}
                              </FactItem>
                            </FactList>

                            <QuantityEvidence
                              :evidence="detailOf(row.id)!.quantityEvidence"
                              :latest="row.latest"
                            />

                            <h4 class="rt-sub">当前运营决定</h4>
                            <FactList>
                              <FactItem label="处理决定">{{
                                detailOf(row.id)!.decision || "尚未记录"
                              }}</FactItem>
                              <FactItem
                                v-if="detailOf(row.id)!.decisionInfo?.reason"
                                label="处理原因"
                                >{{
                                  detailOf(row.id)!.decisionInfo!.reason
                                }}</FactItem
                              >
                              <FactItem
                                v-if="
                                  detailOf(row.id)!.decisionInfo?.reviewDate
                                "
                                label="复核日"
                              >
                                {{ detailOf(row.id)!.decisionInfo!.reviewDate }}
                                <span
                                  v-if="
                                    detailOf(row.id)!.decisionInfo!
                                      .reviewExpired
                                  "
                                  class="rt-warn"
                                  >已到复核期，请重新核对</span
                                >
                              </FactItem>
                              <FactItem
                                v-if="
                                  detailOf(row.id)!.decisionInfo?.actor ||
                                  detailOf(row.id)!.decisionInfo?.decidedAt
                                "
                                label="处理人 · 时间"
                              >
                                {{
                                  detailOf(row.id)!.decisionInfo!.actor ||
                                  "未记录"
                                }}
                                ·
                                {{
                                  fullDt(
                                    detailOf(row.id)!.decisionInfo!.decidedAt
                                  )
                                }}
                              </FactItem>
                            </FactList>
                            <table class="rt-mini">
                              <thead>
                                <tr>
                                  <th>渠道</th>
                                  <th class="num">系统建议（件）</th>
                                  <th class="num">运营量（件）</th>
                                </tr>
                              </thead>
                              <tbody>
                                <template
                                  v-for="group in decisionGroups"
                                  :key="group.key"
                                >
                                  <tr
                                    v-for="channel in channels"
                                    :key="channel.key"
                                  >
                                    <td>
                                      {{ group.label }} · {{ channel.label }}
                                    </td>
                                    <td class="num">
                                      {{
                                        row.latest?.[group.key]?.[
                                          channel.key
                                        ] == null
                                          ? "未记录"
                                          : qty(
                                              row.latest[group.key][channel.key]
                                            )
                                      }}
                                    </td>
                                    <td class="num">
                                      {{
                                        detailOf(row.id)!.decisionInfo?.[
                                          group.key
                                        ]?.[channel.key] == null
                                          ? "未记录"
                                          : qty(
                                              detailOf(row.id)!.decisionInfo![
                                                group.key
                                              ]![channel.key]
                                            )
                                      }}
                                    </td>
                                  </tr>
                                </template>
                              </tbody>
                            </table>
                            <p class="rt-dim">
                              这里显示已保存的补货数量；保存决定本身不创建采购或发货计划。是否已办理，请看右侧进度及办理结果。
                            </p>

                            <h4 class="rt-sub">
                              建议变化 · 首次进入跟踪时与当前
                            </h4>
                            <table class="rt-mini">
                              <thead>
                                <tr>
                                  <th />
                                  <th class="num">首次进入跟踪时（件）</th>
                                  <th class="num">最新（件）</th>
                                </tr>
                              </thead>
                              <tbody>
                                <tr v-for="c in compareRows" :key="c.key">
                                  <td>{{ c.label }}</td>
                                  <td class="num">
                                    {{ qty(detailOf(row.id)!.first?.[c.key]) }}
                                  </td>
                                  <td class="num">
                                    {{
                                      qty(detailOf(row.id)!.latestFull?.[c.key])
                                    }}
                                  </td>
                                </tr>
                              </tbody>
                            </table>
                          </section>
                          <section class="rt-detail-section">
                            <h4 class="rt-sub">
                              采购进度
                              <span class="rt-dim"
                                >按本地SKU匹配，可能供多个店铺共用，不代表全部数量都属于本店</span
                              >
                            </h4>
                            <p
                              v-if="
                                !(detailOf(row.id)!.purchase?.plans || [])
                                  .length &&
                                !(detailOf(row.id)!.purchase?.orders || [])
                                  .length
                              "
                              class="rt-dim"
                            >
                              尚未匹配到本任务建立后的采购计划或采购单；如果已办理，请查询采购提交结果。
                            </p>
                            <table v-else class="rt-mini">
                              <thead>
                                <tr>
                                  <th>单号</th>
                                  <th>建立</th>
                                  <th class="num">数量</th>
                                  <th class="num">待到货</th>
                                  <th class="num">已入库</th>
                                  <th>状态</th>
                                </tr>
                              </thead>
                              <tbody>
                                <tr
                                  v-for="p in detailOf(row.id)!.purchase.plans"
                                  :key="p.plan_sn"
                                >
                                  <td class="mono">{{ p.plan_sn }}</td>
                                  <td>{{ dt(p.created_at) }}</td>
                                  <td class="num">{{ qty(p.qty) }}</td>
                                  <td class="num" />
                                  <td class="num" />
                                  <td>采购计划 · {{ p.status || "未登记" }}</td>
                                </tr>
                                <tr
                                  v-for="o in detailOf(row.id)!.purchase
                                    .orders || []"
                                  :key="o.order_sn"
                                >
                                  <td class="mono">{{ o.order_sn }}</td>
                                  <td>{{ dt(o.created_at) }}</td>
                                  <td class="num">{{ qty(o.purchased) }}</td>
                                  <td class="num">{{ qty(o.pending) }}</td>
                                  <td class="num">{{ qty(o.entered) }}</td>
                                  <td>
                                    采购单 · {{ o.status || "未登记" }}
                                    <span v-if="o.expect_arrive" class="rt-dim"
                                      >预计 {{ day(o.expect_arrive) }}</span
                                    >
                                  </td>
                                </tr>
                              </tbody>
                            </table>

                            <h4 class="rt-sub">
                              发货进度
                              <span class="rt-dim">按店铺和 MSKU 匹配</span>
                            </h4>
                            <p
                              v-if="
                                !(detailOf(row.id)!.ship?.approvals || [])
                                  .length
                              "
                              class="rt-dim"
                            >
                              尚未匹配到本任务建立后、同店铺同MSKU的发货审批；这不代表一定没有提交。
                            </p>
                            <table v-else class="rt-mini">
                              <thead>
                                <tr>
                                  <th>审批号</th>
                                  <th>发起</th>
                                  <th class="num">数量</th>
                                  <th>进度</th>
                                  <th>当前节点</th>
                                  <th>FBA 货件号</th>
                                </tr>
                              </thead>
                              <tbody>
                                <tr
                                  v-for="a in detailOf(row.id)!.ship.approvals"
                                  :key="a.serial"
                                >
                                  <td class="mono">{{ a.serial }}</td>
                                  <td>{{ dt(a.started_at) }}</td>
                                  <td class="num">{{ qty(a.qty) }}</td>
                                  <td>
                                    {{ a.label || "进度未提供" }}
                                    <span
                                      v-if="
                                        row.shipStage === '发货待核实' &&
                                        !(a.fba_codes || []).length
                                      "
                                      class="rt-dim"
                                      >尚未匹配FBA货件号，请核实发出情况</span
                                    >
                                    <span v-if="a.eta" class="rt-dim"
                                      >预计 {{ day(a.eta) }}</span
                                    >
                                  </td>
                                  <td>
                                    {{
                                      [a.current_node, a.current_handler]
                                        .filter(Boolean)
                                        .join(" · ") || "—"
                                    }}
                                  </td>
                                  <td class="mono">
                                    {{ (a.fba_codes || []).join("、") }}
                                  </td>
                                </tr>
                              </tbody>
                            </table>

                            <p
                              v-if="
                                (detailOf(row.id)!.ship?.suspected || []).length
                              "
                              class="rt-dim"
                            >
                              另有
                              {{ detailOf(row.id)!.ship.suspected!.length }}
                              条同店铺、同本地 SKU 的审批缺少
                              MSKU，暂不计入发货进度：{{
                                detailOf(row.id)!
                                  .ship.suspected!.map(a => a.serial)
                                  .join("、")
                              }}。
                            </p>

                            <h4 class="rt-sub">事件记录</h4>
                            <ul class="rt-events">
                              <li
                                v-for="(e, i) in detailOf(row.id)!.events"
                                :key="i"
                              >
                                <span class="rt-dim mono">{{
                                  fullDt(e.at)
                                }}</span>
                                <b>{{
                                  e.type === "开" ? "任务建立" : e.type
                                }}</b>
                                <span v-if="e.after?.decision">{{
                                  e.after.decision
                                }}</span>
                                <span v-if="e.type === '状态变化'">
                                  {{ e.before?.status }} → {{ e.after?.status }}
                                </span>
                                <span
                                  v-if="
                                    e.after?.reason ||
                                    e.after?.decisionInfo?.reason
                                  "
                                  >{{
                                    sourceLabel(
                                      e.after.reason ||
                                        e.after.decisionInfo?.reason
                                    )
                                  }}</span
                                >
                                <span
                                  v-if="
                                    e.after?.reviewDate ||
                                    e.after?.decisionInfo?.reviewDate
                                  "
                                  class="rt-dim"
                                  >复核日
                                  {{
                                    e.after.reviewDate ||
                                    e.after.decisionInfo?.reviewDate
                                  }}</span
                                >
                                <span v-if="e.actor" class="rt-dim">{{
                                  e.actor
                                }}</span>
                              </li>
                            </ul>
                          </section>
                        </div>
                      </div>
                    </template>
                  </div>
                </template>
              </el-table-column>

              <el-table-column label="产品 · SKU" min-width="250">
                <template #default="{ row }">
                  <div class="rt-product">
                    <b>{{ row.productName || "（建议表里没有品名）" }}</b>
                    <span class="mono"
                      >{{ row.asin }} · {{ row.sellerSku }}</span
                    >
                    <span v-if="row.localSku" class="mono">{{
                      row.localSku
                    }}</span>
                    <div class="rt-mobile-status">
                      <StatusBadge :tone="statusTone(row)">{{
                        statusLabel(
                          row.status,
                          row.decision,
                          row.responsibility
                        )
                      }}</StatusBadge>
                      <span>{{ stuck(row) }}</span>
                      <span v-if="row.blockers?.length > 1"
                        >其他待办：{{
                          row.blockers
                            .slice(1)
                            .map(b => b.label)
                            .join("；")
                        }}</span
                      >
                      <el-button
                        type="primary"
                        plain
                        size="small"
                        @click.stop="runPrimary(row)"
                        >{{ primaryAction(row) }}</el-button
                      >
                      <el-button
                        v-if="
                          canPurchase(row) &&
                          !['办理采购 / 结果', '核实采购结果'].includes(
                            primaryAction(row)
                          )
                        "
                        text
                        @click.stop="purchasingTask = row"
                        >办理采购 / 结果</el-button
                      >
                      <el-button
                        v-if="
                          row.canReviewLocal &&
                          primaryAction(row) !== '复核本地发货量'
                        "
                        text
                        @click.stop="openLocalReview(row)"
                        >复核本地发货量</el-button
                      >
                      <el-button
                        v-if="primaryAction(row) !== '查看依据'"
                        text
                        @click.stop="tableRef?.toggleRowExpansion(row)"
                      >
                        {{
                          expanded.includes(row.id) ? "收起依据" : "查看依据"
                        }}
                      </el-button>
                    </div>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="店铺 · 负责人" min-width="130">
                <template #default="{ row }">
                  <div class="rt-product">
                    <span>{{ row.store }}</span>
                    <span class="rt-dim">{{ row.owner || "未登记" }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column
                v-if="selectedBatch"
                label="本批安排"
                width="190"
              >
                <template #default="{ row }">
                  <StatusBadge
                    :tone="
                      row.arrangement?.priority === '优先'
                        ? 'warning'
                        : 'neutral'
                    "
                    >{{ row.arrangement?.priority || "正常" }}</StatusBadge
                  >
                  <p class="rt-batch-note">
                    {{ row.arrangement?.note || "未填写备注" }}
                  </p>
                  <el-button
                    v-if="row.arrangement?.canEdit"
                    text
                    @click.stop="arrangingTask = row"
                    >调整安排</el-button
                  >
                </template>
              </el-table-column>
              <el-table-column label="急缓 · 断货日" width="150">
                <template #default="{ row }">
                  <div class="rt-product">
                    <StatusBadge
                      :tone="URGENCY_TONE[row.urgency] || 'neutral'"
                      :dot="!!URGENCY_TONE[row.urgency]"
                    >
                      {{ row.urgency }}
                    </StatusBadge>
                    <span class="mono rt-risk-date">
                      {{
                        day(row.stockoutDate) ||
                        row.latest?.stockout_date ||
                        "断货日未登记"
                      }}
                    </span>
                    <span
                      v-if="row.chainKind === 'missed'"
                      class="rt-chain rt-chain-missed"
                      >已错过最晚日</span
                    >
                    <span v-else-if="row.chainDeadline" class="rt-chain">
                      最晚{{ row.chainKind === "ship" ? "发货" : "下单" }}
                      <b class="mono">{{ day(row.chainDeadline) }}</b>
                      <template v-if="CHAIN_CHANNEL[row.chainChannel]">
                        · {{ CHAIN_CHANNEL[row.chainChannel] }}
                      </template>
                    </span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="建议数量 · 核对依据" min-width="260">
                <template #default="{ row }">
                  <div class="rt-product">
                    <span v-for="line in suggestion(row)" :key="line">{{
                      line
                    }}</span>
                    <span class="rt-dim"
                      >核对线索：{{ reviewEvidence(row) }}</span
                    >
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="当前环节 · 下一步" min-width="250">
                <template #default="{ row }">
                  <div class="rt-product">
                    <StatusBadge :tone="statusTone(row)">{{
                      statusLabel(row.status, row.decision, row.responsibility)
                    }}</StatusBadge>
                    <span class="rt-next">{{ stuck(row) }}</span>
                    <span v-if="row.blockers?.length > 1" class="rt-dim"
                      >其他待办：{{
                        row.blockers
                          .slice(1)
                          .map(b => b.label)
                          .join("；")
                      }}</span
                    >
                    <span v-if="row.decision" class="rt-dim"
                      >运营决定：{{ row.decision
                      }}<template v-if="row.decisionInfo?.reviewDate">
                        · {{ row.decisionInfo.reviewDate }} 复核</template
                      ></span
                    >
                    <span
                      v-if="row.decisionInfo?.localDecidedAt"
                      class="rt-dim"
                    >
                      本地发货量已单独复核 ·
                      {{ fullDt(row.decisionInfo.localDecidedAt) }}
                    </span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="140" align="center">
                <template #default="{ row }">
                  <div class="rt-row-actions" @click.stop>
                    <el-button
                      type="primary"
                      plain
                      size="small"
                      @click="runPrimary(row)"
                      >{{ primaryAction(row) }}</el-button
                    >
                    <el-button
                      v-if="
                        row.canReviewLocal &&
                        primaryAction(row) !== '复核本地发货量'
                      "
                      text
                      @click="openLocalReview(row)"
                      >复核本地发货量</el-button
                    >
                    <el-button
                      v-if="
                        canDecide(row) && primaryAction(row) !== '处理备货建议'
                      "
                      text
                      @click="openDecision([row])"
                      >修改备货决定</el-button
                    >
                    <el-button
                      v-if="
                        canPurchase(row) &&
                        !['办理采购 / 结果', '核实采购结果'].includes(
                          primaryAction(row)
                        )
                      "
                      text
                      @click="purchasingTask = row"
                      >办理采购 / 结果</el-button
                    >
                    <el-button
                      v-if="primaryAction(row) !== '查看发货进度'"
                      text
                      @click="shippingPanel = { taskId: row.id }"
                      >查看发货进度</el-button
                    >
                    <el-button
                      v-if="primaryAction(row) !== '查看依据'"
                      text
                      @click.stop="tableRef?.toggleRowExpansion(row)"
                    >
                      {{ expanded.includes(row.id) ? "收起" : "查看依据" }}
                    </el-button>
                  </div>
                </template>
              </el-table-column>

              <template #empty>
                <EmptyState
                  size="compact"
                  icon="ph/tray"
                  :title="
                    filters.closed
                      ? '当前条件下没有已关闭任务'
                      : filtering
                        ? '没有符合条件的任务'
                        : '还没有补货任务'
                  "
                  :description="
                    filtering
                      ? '换个筛选条件试试。'
                      : '当前范围没有未关闭的任务。数据是否已更新，请查看下方“数据来源与生成记录”。'
                  "
                />
              </template>
            </el-table>
          </div>

          <template #footer>
            <div class="rt-pager">
              <el-pagination
                v-model:current-page="filters.page"
                v-model:page-size="filters.size"
                :total="total"
                :page-sizes="[20, 50, 100]"
                layout="total, sizes, prev, pager, next"
                :disabled="loading || isTaskFocus"
                @current-change="changePage"
                @size-change="search"
              />
            </div>
          </template>
        </SectionCard>

        <details class="rt-source">
          <summary>
            <span>数据来源与生成记录</span>
            <span class="rt-source-meta">
              建议数据日期 {{ dataRun?.snapshotDate || "尚未生成" }} ·
              最近运行：{{ RUN_LABEL[latestRun?.status] || "未运行" }}
              <template v-if="(runSummary.alertsMissing || []).length">
                · {{ runSummary.alertsMissing.length }} 位运营的预警数据未取到
              </template>
              <template v-if="runSummary.headPending">
                · 另有 {{ runSummary.headPending }} 条头部产品待核实，未生成任务
              </template>
            </span>
            <span class="rt-source-toggle">展开记录</span>
          </summary>
          <div class="rt-source-content">
            <SectionCard title="数据来源" variant="plain">
              <FactList>
                <FactItem label="数据日期">
                  <template v-if="dataRun?.snapshotDate">
                    {{ dataRun.snapshotDate }}
                    <span class="rt-dim"
                      >建议快照 {{ dt(dataRun.snapshotGeneratedAt) }} 生成</span
                    >
                  </template>
                  <span v-else class="rt-dim">尚无成功生成任务的数据记录</span>
                </FactItem>
                <FactItem label="最近一次运行">
                  <template v-if="latestRun">
                    <StatusBadge
                      :tone="
                        latestRun.status === 'success'
                          ? 'success'
                          : latestRun.status === 'running'
                            ? 'brand'
                            : 'warning'
                      "
                      :dot="false"
                    >
                      {{ RUN_LABEL[latestRun.status] ?? latestRun.status }}
                    </StatusBadge>
                    <span class="rt-dim">
                      {{
                        dt(latestRun.finishedAt || latestRun.startedAt) ||
                        latestRun.runDate
                      }}
                      <template v-if="isAdmin && latestRun.trigger">
                        ·
                        {{
                          latestRun.trigger === "manual" ? "手动触发" : "定时"
                        }}</template
                      >
                    </span>
                    <span v-if="isAdmin && latestRun.error" class="rt-warn">{{
                      latestRun.error
                    }}</span>
                  </template>
                  <span v-else class="rt-dim">还没有跑过</span>
                </FactItem>
                <FactItem v-if="isAdmin" label="预警数据">
                  <template v-if="(runSummary.alertsMissing || []).length">
                    未取到以下运营的数据：{{
                      runSummary.alertsMissing
                        .map((m: any) => m.operator)
                        .join("、")
                    }}
                    <span class="rt-dim">（本次预警信息不完整）</span>
                  </template>
                  <span v-else class="rt-dim">本次未记录预警数据缺失</span>
                </FactItem>
                <FactItem v-if="isAdmin" label="未开任务的头部品「待核实」">
                  {{ runSummary.headPending ?? 0 }} 条
                  <span class="rt-dim">数据待补齐，暂不生成任务</span>
                  <el-button
                    v-if="(runSummary.headPendingItems || []).length"
                    text
                    @click="showHeadPending = !showHeadPending"
                  >
                    {{ showHeadPending ? "收起清单" : "查看清单" }}
                  </el-button>
                </FactItem>
              </FactList>
              <el-table
                v-if="
                  isAdmin &&
                  showHeadPending &&
                  (runSummary.headPendingItems || []).length
                "
                :data="runSummary.headPendingItems"
                max-height="360"
              >
                <el-table-column prop="store" label="店铺" min-width="120" />
                <el-table-column prop="asin" label="ASIN" min-width="130" />
                <el-table-column
                  prop="seller_sku"
                  label="Seller SKU"
                  min-width="170"
                />
                <el-table-column prop="operator" label="运营" min-width="100" />
              </el-table>
            </SectionCard>
          </div>
        </details>
      </template>
    </div>
    <ArrangementDialog
      v-if="selectedBatch && arrangingTask"
      :batch-id="selectedBatch.id"
      :task="arrangingTask"
      @close="arrangingTask = null"
      @saved="arrangementSaved"
    />
    <ShippingPanel
      v-if="shippingPanel"
      v-bind="shippingPanel"
      @close="shippingPanel = null"
    />
    <PurchaseDialog
      v-if="purchasingTask"
      :task="purchasingTask"
      @close="purchasingTask = null"
      @updated="purchaseUpdated"
    />
    <DecisionDialog
      v-if="decisionDialog"
      v-bind="decisionDialog"
      @close="decisionDialog = null"
      @settled="onDecisionSettled"
      @reload="reloadDecision"
    />
  </div>
</template>

<style scoped lang="scss">
.rt-batch-note {
  margin: 8px 0;
  font-size: var(--text-base);
  color: var(--ink-body);
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.rt-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.rt-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.rt-overview {
  display: grid;
  grid-template-columns: minmax(0, 3fr) minmax(0, 2fr) minmax(0, 1.2fr);
  gap: 16px;
}

.rt-overview-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.rt-overview-heading {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: baseline;

  h3 {
    margin: 0;
    font-size: var(--text-md);
    font-weight: 600;
    color: var(--ink-strong);
  }

  span {
    font-size: var(--text-reading);
    color: var(--ink-muted);
  }
}

.rt-product-link {
  font-size: var(--text-reading);
  color: var(--brand-ink);
}

.rt-summary-scope {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.rt-dim {
  margin-left: 6px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.rt-warn {
  margin-left: 6px;
  font-size: var(--text-reading);
  color: var(--warning-ink);
}

.mono {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-body);
}

.rt-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: end;
  padding: 12px 16px;
  background: var(--surface-sunken);
  border-bottom: 1px solid var(--line-strong);

  .el-select {
    width: 100%;
  }
}

.rt-filter-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 150px;

  label {
    font-size: var(--text-reading);
    font-weight: 600;
    color: var(--ink-body);
  }
}

.rt-filter-search {
  width: 220px;
}

.rt-search {
  width: 100%;
}

.rt-table {
  font-size: var(--text-reading);

  :deep(.el-table__row) {
    cursor: pointer;
  }

  :deep(.rt-open > td.el-table__cell),
  :deep(.el-table__expanded-cell) {
    background: var(--surface-sunken);
  }

  :deep(.rt-open > td.el-table__cell) {
    border-bottom-color: var(--line-strong);
  }

  :deep(.el-table__empty-text) {
    width: 100%;
    line-height: normal;
  }
}

.rt-product {
  display: flex;
  flex-direction: column;
  gap: 2px;
  align-items: flex-start;

  b {
    font-weight: 600;
    color: var(--ink-strong);
  }

  .rt-dim {
    margin-left: 0;
  }
}

.rt-row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
  align-items: center;
  justify-content: center;

  .el-button + .el-button {
    margin-left: 0;
  }

  .el-button {
    color: var(--ink-muted);
  }

  .el-button:hover {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }
}

.rt-readonly {
  padding: 0 6px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.rt-risk-date {
  color: var(--ink-muted);
}

/* 补货链路最晚日:系统推算,只作提示;已错过用中性灰底,不用红色 / 逾期色 */
.rt-chain {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.rt-chain-missed {
  padding: 0 6px;
  background: var(--surface-sunken);
  border-radius: var(--radius-md);
}

.rt-next {
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-body);
}

.rt-mobile-status {
  display: none;
}

.rt-detail {
  padding: 12px 16px 18px 40px;
}

.rt-detail-card {
  padding: 16px 20px 20px;
  background: var(--surface-panel);
  border: 1px solid var(--line-strong);
  border-left: 3px solid var(--brand-600);
  border-radius: var(--radius-card);
}

.rt-detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 24px;
}

.rt-detail-section {
  min-width: 0;
  overflow-x: auto;
}

.rt-detail-lead {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 24px;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}

.rt-detail-kicker {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.rt-detail-current,
.rt-detail-dates {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  align-items: center;
}

.rt-detail-current {
  margin-top: 4px;

  strong {
    font-size: var(--text-base);
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.rt-detail-dates {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.rt-sub {
  padding-top: 12px;
  margin: 16px 0 8px;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--ink-strong);
  border-top: 1px solid var(--line);
}

.rt-mini {
  width: 100%;
  max-width: 880px;
  border-collapse: collapse;

  th {
    padding: 4px 12px 6px 0;
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--ink-muted);
    text-align: left;
    border-bottom: 1px solid var(--line);
  }

  td {
    padding: 6px 12px 6px 0;
    font-size: var(--text-reading);
    vertical-align: top;
    color: var(--ink-body);
    border-bottom: 1px solid color-mix(in srgb, var(--line) 60%, transparent);
  }

  .num {
    font-variant-numeric: tabular-nums;
    text-align: right;
  }
}

.rt-events {
  padding: 0;
  margin: 0;
  list-style: none;

  li {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 10px;
    align-items: baseline;
    padding: 4px 0;
    font-size: var(--text-reading);
    color: var(--ink-body);
  }

  .rt-dim {
    margin-left: 0;
  }
}

.rt-pager {
  display: flex;
  justify-content: flex-end;
}

.rt-source {
  font-size: var(--text-reading);
  color: var(--ink-body);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-card);

  summary {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 12px;
    align-items: center;
    padding: 12px 16px;
    cursor: pointer;
    list-style: none;

    &::-webkit-details-marker {
      display: none;
    }

    > span:first-child {
      font-weight: 600;
      color: var(--ink-strong);
    }
  }
}

.rt-source-meta {
  color: var(--ink-muted);
}

.rt-source-toggle {
  margin-left: auto;
  color: var(--ink-muted);
}

.rt-source[open] .rt-source-toggle {
  display: none;
}

.rt-source-content {
  padding: 0 12px 12px;
}

@media (width <= 1200px) {
  .rt-overview {
    grid-template-columns: 1fr 1fr;
  }

  .rt-overview-action {
    grid-column: 1 / -1;
  }

  .rt-detail-grid {
    grid-template-columns: 1fr;
  }
}

@media (width <= 720px) {
  .rt-overview {
    grid-template-columns: 1fr;
  }

  .rt-overview-action {
    grid-column: auto;
  }

  .rt-filter-field {
    width: 100%;
  }

  .rt-mobile-status {
    display: flex;
    flex-direction: column;
    gap: 4px;
    align-items: flex-start;
    max-width: calc(100vw - 184px);
    margin-top: 6px;
    font-size: var(--text-reading);
    color: var(--ink-body);
    overflow-wrap: anywhere;
  }

  .rt-detail {
    box-sizing: border-box;
    width: calc(100vw - 32px);
    padding: 10px;
  }

  .rt-detail-card {
    width: 100%;
    padding: 14px;
    overflow-wrap: anywhere;
  }
}
</style>
