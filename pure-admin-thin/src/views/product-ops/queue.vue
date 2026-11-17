<script setup lang="ts">
/**
 * AI 作图流水线(仅管理员)。
 * - 待生成 SKU:作图需求命中的 SKU 自动进入 queued,按 auto_queued_at FIFO。
 * - 出图执行:Product Ops 与 Prompt Gen 各自 FIFO、共用一个执行槽(「套图直出 测试版」例外,单独一个槽),保留成功、失败和取消记录。
 * - 批量操作:跳过(queued|waiting_input|failed→skipped)/ 恢复(skipped→queued)/ 重新入队(failed|waiting_input→queued)。
 * - 生成结果与图床上传:生成成功后记录套图版本,再由独立上传任务处理图床地址。
 * 后端 require_admin 兜底;入口仅 admin 可见。
 */
import { computed, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import {
  cancelAiGenerationJob,
  getAiGenerationJobs,
  getProductOpsBedUploadQueue,
  getProductOpsDiagnostics,
  getProductOpsQueue,
  productOpsQueueAction,
  getProductOpsAutoImageHistory,
  loadSchedulerAdminImageBlob,
  type AiGenerationJobItem,
  type AiGenerationJobsSummary,
  type AiGenerationQueueType,
  type ProductOpsBedUploadItem,
  type ProductOpsBedUploadSummary,
  type ProductOpsDiagnostics,
  type ProductOpsAutoImageSet,
  type QueueItem,
  type QueueAction
} from "@/api/scheduler-admin";

defineOptions({ name: "ProductOpsQueue" });

const tab = ref<"execution" | "bed" | "candidates" | "history">("execution");

// ── 诊断计数 ──
const diag = ref<ProductOpsDiagnostics | null>(null);

// ── 出图执行 ──
const jobs = ref<AiGenerationJobItem[]>([]);
const jobSummary = ref<AiGenerationJobsSummary | null>(null);
const jobsTotal = ref(0);
const jobsPage = ref(1);
const jobsSize = ref(50);
const jobStatusFilter = ref("");
const jobSourceFilter = ref("");
const jobQueueTypeFilter = ref<AiGenerationQueueType | "">("");
const jobSearchDraft = ref("");
const jobSearch = ref("");
const jobsLoading = ref(false);

// ── 队列 ──
// 图床上传
const bedRows = ref<ProductOpsBedUploadItem[]>([]);
const bedSummary = ref<ProductOpsBedUploadSummary | null>(null);
const bedTotal = ref(0);
const bedPage = ref(1);
const bedSize = ref(50);
const bedStatusFilter = ref("");
const bedSourceFilter = ref("");
const bedSearchDraft = ref("");
const bedSearch = ref("");
const bedLoading = ref(false);
const bedSchemaError = ref("");

const rows = ref<QueueItem[]>([]);
const total = ref(0);
const page = ref(1);
const size = ref(50);
const statusFilter = ref("");
const searchDraft = ref("");
const search = ref("");
const queueLoading = ref(false);
const acting = ref(false);
const selected = ref<Set<string>>(new Set());

// ── 历史 ──
const history = ref<ProductOpsAutoImageSet[]>([]);
const historyTotal = ref(0);
const historyPage = ref(1);
const historySize = 6;
const historyLoading = ref(false);
const historyImageUrls = reactive<Record<string, string>>({});

function unwrap<T>(res: any): T {
  return (res?.data ?? res) as T;
}

const STATUS_LABEL: Record<string, string> = {
  seen: "已入基线",
  queued: "排队中",
  running: "执行中",
  generating: "生成中",
  waiting_input: "待补信息",
  pending_review: "待判断",
  accepted: "AI 可用",
  sent_to_artwork: "发美工",
  failed: "失败",
  skipped: "已跳过",
  succeeded: "成功",
  pending: "待上传",
  partial_failed: "部分失败",
  cancelled: "已取消"
};
function statusLabel(s?: string | null): string {
  return s ? STATUS_LABEL[s] || s : "—";
}
function candidateStatusLabel(s?: string | null): string {
  return s === "queued" ? "待生成" : statusLabel(s);
}
function executionStatusLabel(s?: string | null): string {
  return s === "queued" ? "等待执行" : statusLabel(s);
}
function statusTone(s?: string | null): string {
  if (s === "accepted") return "success";
  if (s === "succeeded") return "success";
  if (s === "pending") return "brand";
  if (s === "partial_failed") return "warning";
  if (s === "queued" || s === "generating" || s === "sent_to_artwork")
    return "brand";
  if (s === "running") return "warning";
  if (s === "failed") return "danger";
  if (s === "waiting_input" || s === "failed") return "warning";
  if (s === "pending_review") return "ink";
  return "muted";
}
function sourceLabel(s?: string | null): string {
  if (s === "manual") return "人工";
  if (s === "auto") return "自动";
  return s || "—";
}
function sourceTone(s?: string | null): string {
  if (s === "manual") return "brand";
  if (s === "auto") return "ink";
  return "muted";
}

function fmtTime(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

// 摘要计数:只看在途集合
const SUMMARY_KEYS: Array<[string, string]> = [
  ["queued", "待生成"],
  ["waiting_input", "待补信息"],
  ["generating", "生成中"],
  ["failed", "失败"],
  ["skipped", "已跳过"]
];
type MetricTone = "default" | "brand" | "success" | "warning" | "danger";
type QueueMetric = {
  key: string;
  label: string;
  value: string | number;
  tone: MetricTone;
  caption?: string;
};
function metricTone(tone: string): MetricTone {
  if (
    tone === "brand" ||
    tone === "success" ||
    tone === "warning" ||
    tone === "danger"
  ) {
    return tone;
  }
  return "default";
}
const summaryCells = computed(() => {
  const counts = diag.value?.status_counts || {};
  return SUMMARY_KEYS.map(([key, label]) => ({
    key,
    label,
    value: counts[key] || 0
  }));
});
const candidateMetrics = computed<QueueMetric[]>(() =>
  summaryCells.value.map(cell => {
    return {
      ...cell,
      tone: metricTone(statusTone(cell.key))
    };
  })
);
const jobMetrics = computed<QueueMetric[]>(() => {
  const statusCounts = jobSummary.value?.statusCounts || {};
  const sourceCounts = jobSummary.value?.sourceCounts || {};
  return [
    {
      key: "queued",
      label: "待执行",
      value: statusCounts.queued || 0,
      tone: "brand" as const,
      caption: statusCounts.queued ? "两条业务队列分别排序" : "暂无等待任务"
    },
    {
      key: "running",
      label: "执行中",
      value: statusCounts.running || 0,
      tone: "warning" as const,
      caption: jobSummary.value?.runningLabel
        ? `当前 ${jobSummary.value.runningLabel}`
        : "当前空闲"
    },
    {
      key: "failed",
      label: "失败",
      value: statusCounts.failed || 0,
      tone: "danger" as const,
      caption: "出图执行失败记录"
    },
    {
      key: "manual",
      label: "人工请求",
      value: sourceCounts.manual || 0,
      tone: "brand" as const,
      caption: "Product Ops 队列内优先于自动请求"
    },
    {
      key: "auto",
      label: "自动请求",
      value: sourceCounts.auto || 0,
      tone: "default" as const,
      caption: "scheduler 自动触发"
    }
  ];
});

const bedMetrics = computed<QueueMetric[]>(() => {
  const statusCounts = bedSummary.value?.statusCounts || {};
  return [
    {
      key: "pending",
      label: "待上传",
      value: statusCounts.pending || 0,
      tone: "brand" as const,
      caption: bedSummary.value?.nextSku
        ? `下一套 ${bedSummary.value.nextSku}`
        : "暂无等待上传"
    },
    {
      key: "running",
      label: "上传中",
      value: statusCounts.running || 0,
      tone: "warning" as const,
      caption: bedSummary.value?.runningSku
        ? `当前 ${bedSummary.value.runningSku}`
        : "当前空闲"
    },
    {
      key: "partial_failed",
      label: "部分失败",
      value: statusCounts.partial_failed || 0,
      tone: "warning" as const,
      caption: "已有部分图上传成功"
    },
    {
      key: "failed",
      label: "失败",
      value: statusCounts.failed || 0,
      tone: "danger" as const,
      caption: "等待下次重试或人工排查"
    },
    {
      key: "succeeded",
      label: "已完成",
      value: statusCounts.succeeded || 0,
      tone: "success" as const,
      caption: "已写回图床地址"
    }
  ];
});

const activeMetrics = computed<QueueMetric[]>(() => {
  if (tab.value === "candidates") {
    return [
      ...candidateMetrics.value,
      {
        key: "next",
        label: "下一条",
        value: diag.value?.next_queued_sku || "—",
        tone: "brand" as const,
        caption: "按进入待生成池的时间排序"
      }
    ];
  }
  if (tab.value === "execution") return jobMetrics.value;
  if (tab.value === "bed") return bedMetrics.value;
  return [];
});

const tabDescription = computed(() => {
  if (tab.value === "candidates") {
    return "运营标记“要作图”后进入这里；待生成不代表已经开始出图。";
  }
  if (tab.value === "execution") {
    return "Product Ops 与正式版套图直出各自排队、共用一个执行槽；「套图直出 测试版」单独一个执行槽。排位只表示所在队列内的顺序。";
  }
  if (tab.value === "history") {
    return "这里只展示自动生成的 AI 套图版本；人工重跑结果仍在审图台查看。";
  }
  return "套图生成后才会进入图床上传；没有生成结果时不会产生上传任务。";
});

async function loadDiagnostics() {
  try {
    diag.value = unwrap<ProductOpsDiagnostics>(
      await getProductOpsDiagnostics()
    );
  } catch {
    diag.value = null;
  }
}

let jobsSeq = 0;
async function loadGenerationJobs() {
  const seq = ++jobsSeq;
  jobsLoading.value = true;
  try {
    const body = unwrap<any>(
      await getAiGenerationJobs({
        status: jobStatusFilter.value || undefined,
        source: jobSourceFilter.value || undefined,
        queueType: jobQueueTypeFilter.value || undefined,
        search: jobSearch.value || undefined,
        page: jobsPage.value,
        size: jobsSize.value
      })
    );
    if (seq !== jobsSeq) return;
    jobs.value = body.rows || [];
    jobsTotal.value = body.total || 0;
    jobSummary.value = body.summary || null;
  } catch (e: any) {
    if (seq !== jobsSeq) return;
    jobs.value = [];
    jobsTotal.value = 0;
    jobSummary.value = null;
    ElMessage.error(
      e?.response?.data?.detail || e?.message || "出图执行加载失败(需管理员)"
    );
  } finally {
    if (seq === jobsSeq) jobsLoading.value = false;
  }
}

function applyJobSearch() {
  jobSearch.value = jobSearchDraft.value.trim();
}

watch([jobStatusFilter, jobSourceFilter, jobQueueTypeFilter, jobSearch], () => {
  if (jobsPage.value !== 1) jobsPage.value = 1;
  else loadGenerationJobs();
});
watch([jobsPage, jobsSize], loadGenerationJobs);

let bedSeq = 0;
async function loadBedQueue() {
  const seq = ++bedSeq;
  bedLoading.value = true;
  try {
    const body = unwrap<any>(
      await getProductOpsBedUploadQueue({
        status: bedStatusFilter.value || undefined,
        source: bedSourceFilter.value || undefined,
        search: bedSearch.value || undefined,
        page: bedPage.value,
        size: bedSize.value
      })
    );
    if (seq !== bedSeq) return;
    bedRows.value = body.rows || [];
    bedTotal.value = body.total || 0;
    bedSummary.value = body.summary || null;
    bedSchemaError.value =
      body.schemaReady === false
        ? body.schemaError || "图床上传字段尚未就绪"
        : "";
  } catch (e: any) {
    if (seq !== bedSeq) return;
    bedRows.value = [];
    bedTotal.value = 0;
    bedSummary.value = null;
    bedSchemaError.value = "";
    ElMessage.error(
      e?.response?.data?.detail ||
        e?.message ||
        "图床上传任务加载失败(需管理员)"
    );
  } finally {
    if (seq === bedSeq) bedLoading.value = false;
  }
}

function applyBedSearch() {
  bedSearch.value = bedSearchDraft.value.trim();
}

watch([bedStatusFilter, bedSourceFilter, bedSearch], () => {
  if (bedPage.value !== 1) bedPage.value = 1;
  else loadBedQueue();
});
watch([bedPage, bedSize], loadBedQueue);

let queueSeq = 0;
async function loadQueue() {
  const seq = ++queueSeq;
  queueLoading.value = true;
  try {
    const body = unwrap<any>(
      await getProductOpsQueue({
        status: statusFilter.value || undefined,
        search: search.value || undefined,
        page: page.value,
        size: size.value
      })
    );
    if (seq !== queueSeq) return;
    rows.value = body.rows || [];
    total.value = body.total || 0;
    selected.value = new Set();
  } catch (e: any) {
    if (seq !== queueSeq) return;
    rows.value = [];
    total.value = 0;
    ElMessage.error(
      e?.response?.data?.detail || e?.message || "待生成 SKU 加载失败(需管理员)"
    );
  } finally {
    if (seq === queueSeq) queueLoading.value = false;
  }
}

function applySearch() {
  search.value = searchDraft.value.trim();
}

watch([statusFilter, search], () => {
  if (page.value !== 1) page.value = 1;
  else loadQueue();
});
watch([page, size], loadQueue);

// ── 选择 ──
function toggleSelect(sku: string) {
  const next = new Set(selected.value);
  next.has(sku) ? next.delete(sku) : next.add(sku);
  selected.value = next;
}
const allSelected = computed(
  () =>
    rows.value.length > 0 && rows.value.every(r => selected.value.has(r.sku))
);
function toggleAll() {
  selected.value = allSelected.value
    ? new Set()
    : new Set(rows.value.map(r => r.sku));
}
const selectedRows = computed(() =>
  rows.value.filter(r => selected.value.has(r.sku))
);
const canSkip = computed(() =>
  selectedRows.value.some(
    r =>
      r.status === "queued" ||
      r.status === "waiting_input" ||
      r.status === "failed"
  )
);
const canStop = computed(() =>
  selectedRows.value.some(r => r.status === "generating")
);
const canUnskip = computed(() =>
  selectedRows.value.some(r => r.status === "skipped")
);
const canRequeue = computed(() =>
  selectedRows.value.some(
    r => r.status === "failed" || r.status === "waiting_input"
  )
);

const ACTION_LABEL: Record<QueueAction, string> = {
  skip: "跳过",
  stop: "停止",
  unskip: "恢复",
  requeue: "重新入队"
};

// 跳审图台(可带 ?sku= 定位)。审图台与本页同属 /product-ops 父路由,框架对同父 child
// 软导航偶发不刷新 router-view;用整页跳转确保审图台可靠加载并按 ?sku= 定位。
function gotoAudit(sku?: string) {
  location.hash = sku
    ? `#/product-ops/index?sku=${encodeURIComponent(sku)}`
    : "#/product-ops/index";
  location.reload();
}

async function runAction(action: QueueAction) {
  const skus = [...selected.value];
  if (!skus.length || acting.value) return;
  if (action === "skip") {
    try {
      await ElMessageBox.confirm(
        `将选中的 ${skus.length} 个 SKU 移出自动作图队列(排队中 / 待补信息 / 失败 均生效),不再自动出图。可随时「恢复」。`,
        "跳过作图",
        { confirmButtonText: "跳过", cancelButtonText: "取消" }
      );
    } catch {
      return;
    }
  } else if (action === "stop") {
    try {
      await ElMessageBox.confirm(
        "将选中的「生成中」标记为已跳过(释放卡住的生成中;无法中断已在上游跑的那次,它跑完仍可能落 待判断/失败)。可随时「恢复」。",
        "停止生成",
        { confirmButtonText: "停止", cancelButtonText: "取消" }
      );
    } catch {
      return;
    }
  }
  acting.value = true;
  try {
    const res = unwrap<any>(await productOpsQueueAction({ skus, action }));
    const parts = [`${ACTION_LABEL[action]} ${res.changed} 个`];
    if (res.ineligible) parts.push(`${res.ineligible} 个状态不符跳过`);
    if (res.not_found) parts.push(`${res.not_found} 个未找到`);
    ElMessage.success(parts.join(","));
    await Promise.all([loadQueue(), loadDiagnostics()]);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "操作失败");
  } finally {
    acting.value = false;
  }
}

// ── 历史 ──
function revokeHistoryImages() {
  for (const url of Object.values(historyImageUrls)) URL.revokeObjectURL(url);
  Object.keys(historyImageUrls).forEach(k => delete historyImageUrls[k]);
}
function historyImageKey(set: ProductOpsAutoImageSet, role: string): string {
  return `${set.id}:${role}`;
}
async function loadHistory() {
  historyLoading.value = true;
  revokeHistoryImages();
  try {
    const body = unwrap<any>(
      await getProductOpsAutoImageHistory({
        limit: historySize,
        offset: (historyPage.value - 1) * historySize
      })
    );
    history.value = body.items || [];
    historyTotal.value = body.total || 0;
    for (const set of history.value) {
      for (const image of set.images || []) {
        if (!image.ok || !image.url) continue;
        try {
          const blob = await loadSchedulerAdminImageBlob(image.url);
          historyImageUrls[historyImageKey(set, image.role)] =
            URL.createObjectURL(blob);
        } catch {
          // 单图失败不挡
        }
      }
    }
  } catch (e: any) {
    history.value = [];
    historyTotal.value = 0;
    ElMessage.error(e?.response?.data?.detail || e?.message || "历史加载失败");
  } finally {
    historyLoading.value = false;
  }
}
watch(historyPage, loadHistory);
watch(tab, t => {
  if (t === "bed" && !bedRows.value.length) loadBedQueue();
  if (t === "history" && !history.value.length) loadHistory();
});

function roleLabel(role: string): string {
  const map: Record<string, string> = {
    hero_white: "白底主图",
    dimension_chart: "尺寸图",
    icon_usecase: "卖点图",
    multi_scene_grid: "组合图",
    packaging: "包装图",
    sku_comparison: "规格对比图"
  };
  if (map[role]) return map[role];
  if (role.startsWith("close_detail")) return "细节图";
  if (role.startsWith("wide_scene"))
    return role.endsWith("_clean") ? "场景图(无字)" : "场景图";
  return role.replace(/_/g, " ");
}
function snapshotText(set: ProductOpsAutoImageSet): string {
  const s = set.inputSnapshot || {};
  return String(s.product_name || set.sku || "");
}

function refreshAll() {
  loadGenerationJobs();
  loadBedQueue();
  loadDiagnostics();
  loadQueue();
  if (tab.value === "history") loadHistory();
}

function jobPosition(row: AiGenerationJobItem): string {
  if (row.status === "queued" && row.position) return String(row.position);
  if (row.status === "running") return "执行中";
  return "—";
}

function jobTailText(row: AiGenerationJobItem): string {
  if (row.errorMessage) return row.errorMessage;
  if (row.leaseOwner) return `租约至 ${fmtTime(row.leaseExpiresAt)}`;
  return "—";
}

function bedProgress(row: ProductOpsBedUploadItem): string {
  const totalCount = row.totalCount || row.imagesOk || row.imagesTotal || 0;
  return `${row.uploadedCount || 0}/${totalCount}`;
}

function bedTailText(row: ProductOpsBedUploadItem): string {
  if (row.error) return row.error;
  if (row.leaseOwner) return `租约至 ${fmtTime(row.leaseExpiresAt)}`;
  return "—";
}

// 只有 queued / 租约已过期的孤儿 running 可取消(后端同口径兜底,活 running 会 409)
function jobCancellable(row: AiGenerationJobItem): boolean {
  if (row.status === "queued") return true;
  if (row.status === "running") {
    const t = row.leaseExpiresAt ? new Date(row.leaseExpiresAt).getTime() : 0;
    return !t || t <= Date.now();
  }
  return false;
}

async function cancelJob(row: AiGenerationJobItem) {
  try {
    await ElMessageBox.confirm(
      `取消 ${row.business} 任务 #${row.id}(${row.taskName} · ${row.target})?等待执行的任务会立即取消。`,
      "取消任务",
      {
        type: "warning",
        confirmButtonText: "取消任务",
        cancelButtonText: "再想想"
      }
    );
  } catch {
    return;
  }
  try {
    await cancelAiGenerationJob(row.queueType, row.id);
    ElMessage.success("已取消");
    await loadGenerationJobs();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "取消失败");
  }
}

onMounted(() => {
  loadGenerationJobs();
  loadBedQueue();
  loadDiagnostics();
  loadQueue();
});
onUnmounted(revokeHistoryImages);
</script>

<template>
  <div class="queue-page">
    <PageHeader
      title="AI 作图队列"
      subtitle="全站出图执行与 Product Ops 自动作图流水线监控"
    >
      <button class="q-btn ghost" type="button" @click="gotoAudit()">
        返回审图台
      </button>
      <button class="q-btn" type="button" @click="refreshAll">刷新</button>
    </PageHeader>

    <div class="tabs">
      <button
        class="tab"
        :class="{ on: tab === 'candidates' }"
        type="button"
        @click="tab = 'candidates'"
      >
        待生成 SKU
      </button>
      <button
        class="tab"
        :class="{ on: tab === 'execution' }"
        type="button"
        @click="tab = 'execution'"
      >
        出图执行
      </button>
      <button
        class="tab"
        :class="{ on: tab === 'history' }"
        type="button"
        @click="tab = 'history'"
      >
        生成结果
      </button>
      <button
        class="tab"
        :class="{ on: tab === 'bed' }"
        type="button"
        @click="tab = 'bed'"
      >
        图床上传
      </button>
    </div>
    <p class="stage-note">{{ tabDescription }}</p>
    <MetricGrid v-if="activeMetrics.length" class="queue-metrics">
      <MetricCard
        v-for="cell in activeMetrics"
        :key="cell.key"
        :label="cell.label"
        :value="cell.value"
        :caption="cell.caption"
        :tone="cell.tone"
      />
    </MetricGrid>

    <!-- ── 出图执行 ── -->
    <section v-show="tab === 'execution'" v-loading="jobsLoading" class="panel">
      <div class="filters">
        <input
          v-model="jobSearchDraft"
          class="q-input"
          type="text"
          placeholder="搜索 SKU / 任务 / 请求人"
          @keyup.enter="applyJobSearch"
        />
        <button class="q-btn ghost" type="button" @click="applyJobSearch">
          搜索
        </button>
        <el-select
          v-model="jobStatusFilter"
          clearable
          placeholder="全部状态"
          class="status-select"
        >
          <el-option label="等待执行" value="queued" />
          <el-option label="执行中" value="running" />
          <el-option label="成功" value="succeeded" />
          <el-option label="失败" value="failed" />
          <el-option label="已取消" value="cancelled" />
        </el-select>
        <el-select
          v-model="jobSourceFilter"
          clearable
          placeholder="全部来源"
          class="status-select"
        >
          <el-option label="人工" value="manual" />
          <el-option label="自动" value="auto" />
        </el-select>
        <el-select
          v-model="jobQueueTypeFilter"
          clearable
          placeholder="全部业务"
          class="status-select"
        >
          <el-option label="Product Ops" value="product_ops" />
          <el-option label="Prompt Gen" value="prompt_gen" />
        </el-select>
        <span class="grow" />
        <span class="count mono">{{ jobsTotal }}</span>
      </div>

      <div v-if="!jobsLoading && !jobs.length" class="empty">
        <span class="empty-mark" aria-hidden="true" />
        <strong>暂无出图执行记录</strong>
        <span class="empty-sub">没有符合条件的 AI 出图请求</span>
      </div>

      <div v-else class="q-list">
        <div class="q-row q-head job-row">
          <span class="job-pos">业务内排位</span>
          <span class="job-id">Job</span>
          <span class="job-business">业务</span>
          <span class="job-task">任务 / 目标</span>
          <span class="job-source">来源</span>
          <span class="job-status">状态</span>
          <span class="job-requester">请求人</span>
          <span class="r-time">创建</span>
          <span class="r-time">开始/结束</span>
          <span class="num">次数</span>
          <span class="r-err">错误 / 租约</span>
          <span class="job-act">操作</span>
        </div>
        <div
          v-for="row in jobs"
          :key="`${row.queueType}:${row.id}`"
          class="q-row job-row"
        >
          <span class="job-pos mono">{{ jobPosition(row) }}</span>
          <span class="job-id mono">#{{ row.id }}</span>
          <span class="job-business">{{ row.business }}</span>
          <span class="job-task">
            <span class="job-task-name">{{ row.taskName }}</span>
            <button
              v-if="row.queueType === 'product_ops'"
              class="r-sku mono"
              type="button"
              title="在审图台查看该 SKU"
              @click="gotoAudit(row.target)"
            >
              {{ row.target }}
            </button>
            <span v-else class="job-target mono">{{ row.target }}</span>
          </span>
          <span class="job-source">
            <span class="status-chip" :data-tone="sourceTone(row.source)">{{
              sourceLabel(row.source)
            }}</span>
          </span>
          <span class="job-status">
            <span class="status-chip" :data-tone="statusTone(row.status)">{{
              executionStatusLabel(row.status)
            }}</span>
          </span>
          <span class="job-requester">{{ row.requestedByName || "—" }}</span>
          <span class="r-time mono">{{ fmtTime(row.createdAt) }}</span>
          <span class="r-time mono">{{
            fmtTime(row.finishedAt || row.startedAt)
          }}</span>
          <span class="num mono">{{ row.attempts }}</span>
          <span class="r-err" :title="jobTailText(row)">{{
            jobTailText(row)
          }}</span>
          <span class="job-act">
            <button
              v-if="jobCancellable(row)"
              class="q-btn ghost job-cancel"
              type="button"
              :title="
                row.status === 'running'
                  ? '租约已过期的孤儿任务,可安全取消'
                  : '取消等待执行的任务'
              "
              @click="cancelJob(row)"
            >
              取消
            </button>
            <span v-else class="mono">—</span>
          </span>
        </div>
      </div>

      <div v-if="jobsTotal > jobsSize" class="pager">
        <el-pagination
          v-model:current-page="jobsPage"
          v-model:page-size="jobsSize"
          :total="jobsTotal"
          :page-sizes="[50, 100, 200]"
          layout="prev, pager, next, sizes"
          small
        />
      </div>
    </section>

    <!-- ── 图床上传 ── -->
    <section v-show="tab === 'bed'" v-loading="bedLoading" class="panel">
      <div class="filters">
        <input
          v-model="bedSearchDraft"
          class="q-input"
          type="text"
          placeholder="搜索 SKU"
          @keyup.enter="applyBedSearch"
        />
        <button class="q-btn ghost" type="button" @click="applyBedSearch">
          搜索
        </button>
        <el-select
          v-model="bedStatusFilter"
          clearable
          placeholder="默认未完成"
          class="status-select"
        >
          <el-option label="上传中" value="running" />
          <el-option label="待上传" value="pending" />
          <el-option label="部分失败" value="partial_failed" />
          <el-option label="失败" value="failed" />
          <el-option label="已完成" value="succeeded" />
          <el-option label="全部" value="all" />
        </el-select>
        <el-select
          v-model="bedSourceFilter"
          clearable
          placeholder="全部来源"
          class="status-select"
        >
          <el-option label="人工" value="manual" />
          <el-option label="自动" value="auto" />
        </el-select>
        <span class="grow" />
        <span class="count mono">{{ bedTotal }}</span>
      </div>

      <div v-if="bedSchemaError" class="schema-warning">
        {{ bedSchemaError }}
      </div>

      <div v-if="!bedLoading && !bedRows.length" class="empty">
        <span class="empty-mark" aria-hidden="true" />
        <strong>暂无图床上传任务</strong>
        <span class="empty-sub">没有符合条件的 AI 套图图床上传任务</span>
      </div>

      <div v-else class="q-list">
        <div class="q-row q-head bed-row">
          <span>Set</span>
          <span>SKU</span>
          <span>来源</span>
          <span>状态</span>
          <span class="num">进度</span>
          <span class="num">次数</span>
          <span class="r-time">入队</span>
          <span class="r-time">开始/结束</span>
          <span class="r-err">错误 / 租约</span>
        </div>
        <div v-for="row in bedRows" :key="row.id" class="q-row bed-row">
          <span class="job-id mono">#{{ row.id }} v{{ row.version }}</span>
          <button
            class="r-sku mono"
            type="button"
            title="在审图台查看该 SKU"
            @click="gotoAudit(row.sku)"
          >
            {{ row.sku }}
          </button>
          <span>
            <span class="status-chip" :data-tone="sourceTone(row.source)">{{
              sourceLabel(row.source)
            }}</span>
          </span>
          <span>
            <span class="status-chip" :data-tone="statusTone(row.status)">{{
              statusLabel(row.status)
            }}</span>
          </span>
          <span class="num mono">{{ bedProgress(row) }}</span>
          <span class="num mono">{{ row.attempts }}</span>
          <span class="r-time mono">{{ fmtTime(row.queuedAt) }}</span>
          <span class="r-time mono">{{
            fmtTime(row.finishedAt || row.startedAt)
          }}</span>
          <span class="r-err" :title="bedTailText(row)">{{
            bedTailText(row)
          }}</span>
        </div>
      </div>

      <div v-if="bedTotal > bedSize" class="pager">
        <el-pagination
          v-model:current-page="bedPage"
          v-model:page-size="bedSize"
          :total="bedTotal"
          :page-sizes="[50, 100, 200]"
          layout="prev, pager, next, sizes"
          small
        />
      </div>
    </section>

    <!-- ── 待生成 SKU ── -->
    <section
      v-show="tab === 'candidates'"
      v-loading="queueLoading"
      class="panel"
    >
      <div class="filters">
        <input
          v-model="searchDraft"
          class="q-input"
          type="text"
          placeholder="搜索 SKU"
          @keyup.enter="applySearch"
        />
        <button class="q-btn ghost" type="button" @click="applySearch">
          搜索
        </button>
        <el-select
          v-model="statusFilter"
          clearable
          placeholder="全部在途"
          class="status-select"
        >
          <el-option label="待生成" value="queued" />
          <el-option label="待补信息" value="waiting_input" />
          <el-option label="生成中" value="generating" />
          <el-option label="失败" value="failed" />
          <el-option label="已跳过" value="skipped" />
        </el-select>
        <span class="grow" />
        <span class="count mono">{{ total }}</span>
      </div>

      <!-- 批量操作条 -->
      <div v-if="selected.size" class="batch-bar">
        <span class="batch-count mono">已选 {{ selected.size }}</span>
        <button
          class="q-btn"
          type="button"
          :disabled="!canSkip || acting"
          @click="runAction('skip')"
        >
          跳过
        </button>
        <button
          class="q-btn"
          type="button"
          :disabled="!canStop || acting"
          @click="runAction('stop')"
        >
          停止
        </button>
        <button
          class="q-btn"
          type="button"
          :disabled="!canUnskip || acting"
          @click="runAction('unskip')"
        >
          恢复
        </button>
        <button
          class="q-btn"
          type="button"
          :disabled="!canRequeue || acting"
          @click="runAction('requeue')"
        >
          重新入队
        </button>
        <button class="batch-clear" type="button" @click="selected = new Set()">
          取消选择
        </button>
      </div>

      <div v-if="!queueLoading && !rows.length" class="empty">
        <span class="empty-mark" aria-hidden="true" />
        <strong>暂无待生成 SKU</strong>
        <span class="empty-sub">没有符合当前条件的自动作图需求</span>
      </div>

      <div v-else class="q-list">
        <div class="q-row q-head">
          <label class="check">
            <input type="checkbox" :checked="allSelected" @change="toggleAll" />
          </label>
          <span>SKU</span>
          <span class="r-name">产品名</span>
          <span>状态</span>
          <span class="r-err">错误</span>
          <span class="r-time">入队</span>
          <span class="num">重试</span>
        </div>
        <button
          v-for="row in rows"
          :key="row.sku"
          class="q-row"
          :class="{ active: selected.has(row.sku) }"
          type="button"
          @click="toggleSelect(row.sku)"
        >
          <label class="check" @click.stop>
            <input
              type="checkbox"
              :checked="selected.has(row.sku)"
              @change="toggleSelect(row.sku)"
            />
          </label>
          <button
            class="r-sku mono"
            type="button"
            title="在审图台查看该 SKU"
            @click.stop="gotoAudit(row.sku)"
          >
            {{ row.sku }}
          </button>
          <span class="r-name">{{ row.productName || "—" }}</span>
          <span class="r-status">
            <span class="status-chip" :data-tone="statusTone(row.status)">{{
              candidateStatusLabel(row.status)
            }}</span>
          </span>
          <span class="r-err" :title="row.lastError">{{
            row.lastError || "—"
          }}</span>
          <span class="r-time mono">{{ fmtTime(row.autoQueuedAt) }}</span>
          <span class="num mono">{{ row.generationAttempts }}</span>
        </button>
      </div>

      <div v-if="total > size" class="pager">
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="size"
          :total="total"
          :page-sizes="[50, 100, 200]"
          layout="prev, pager, next, sizes"
          small
        />
      </div>
    </section>

    <!-- ── 生成结果 ── -->
    <section
      v-show="tab === 'history'"
      v-loading="historyLoading"
      class="panel"
    >
      <div v-if="!historyLoading && !history.length" class="empty">
        <span class="empty-mark" aria-hidden="true" />
        <strong>暂无自动生成结果</strong>
        <span class="empty-sub"
          >只展示自动生成的套图；人工重跑结果在审图台查看</span
        >
      </div>

      <div v-else class="hist-list">
        <article v-for="set in history" :key="set.id" class="hist-row">
          <div class="hist-meta">
            <span class="mono">{{ set.sku }}</span>
            <span class="hist-sub"
              >v{{ set.version }} · {{ set.imagesOk }}/{{ set.imagesTotal }} 图
              · {{ fmtTime(set.createdAt) }}</span
            >
            <span class="status-chip" :data-tone="statusTone(set.status)">{{
              statusLabel(set.status)
            }}</span>
            <span class="hist-name">{{ snapshotText(set) }}</span>
            <span v-if="set.errorMessage" class="r-err">{{
              set.errorMessage
            }}</span>
          </div>
          <div class="hist-thumbs">
            <div v-for="image in set.images" :key="image.role" class="thumb">
              <img
                v-if="
                  image.ok && historyImageUrls[historyImageKey(set, image.role)]
                "
                :src="historyImageUrls[historyImageKey(set, image.role)]"
              />
              <div v-else class="thumb-empty">{{ image.ok ? "…" : "×" }}</div>
              <span>{{ roleLabel(image.role) }}</span>
            </div>
          </div>
        </article>
      </div>

      <div v-if="historyTotal > historySize" class="pager">
        <el-pagination
          v-model:current-page="historyPage"
          :total="historyTotal"
          :page-size="historySize"
          layout="prev, pager, next"
          small
        />
      </div>
    </section>
  </div>
</template>

<style scoped lang="scss">
.queue-page {
  min-height: 100%;
  padding: 8px 12px 16px;
}
.mono {
  font-family: var(--font-mono);
}

.q-btn {
  min-height: 32px;
  padding: 6px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
  color: var(--ink-body);
  font-size: 13.5px;
  cursor: pointer;

  &:hover:not(:disabled) {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 44%, var(--line));
  }
  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
  &.ghost {
    background: transparent;
  }
}

.queue-metrics {
  margin-bottom: 12px;
}

.tabs {
  display: flex;
  gap: 4px;
  border-bottom: 1px solid var(--line);
}
.tab {
  padding: 8px 14px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--ink-muted);
  font-size: 14px;
  cursor: pointer;

  &.on {
    color: var(--brand-600);
    border-bottom-color: var(--brand-600);
    font-weight: 600;
  }
}

.stage-note {
  min-height: 20px;
  margin: 8px 0 10px;
  color: var(--ink-muted);
  font-size: 13.5px;
}

.panel {
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--surface-panel);
  overflow: hidden;
}

.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 12px;
  border-bottom: 1px solid var(--line);

  .grow {
    flex: 1;
  }
  .count {
    color: var(--ink-muted);
    font-size: 13px;
  }
  .status-select {
    width: 140px;
  }
}
.q-input {
  min-height: 32px;
  padding: 6px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  outline: none;
  color: var(--ink-strong);
  background: var(--surface-panel);
  font-size: 14px;

  &:focus {
    border-color: color-mix(in srgb, var(--brand-600) 58%, var(--line));
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
}

.batch-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--line);
  background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));

  .batch-count {
    color: var(--ink-body);
    font-size: 13.5px;
  }
  .batch-clear {
    margin-left: auto;
    border: 0;
    background: transparent;
    color: var(--ink-muted);
    font-size: 13px;
    cursor: pointer;
    &:hover {
      color: var(--ink-body);
    }
  }
}

.q-list {
  display: flex;
  flex-direction: column;
  max-height: calc(100dvh - 360px);
  min-height: 200px;
  overflow: auto;
}
.q-row {
  display: grid;
  /* 内容自适应、整体左对齐:短品名不再撑出超宽空列(宽屏下原 1fr 会变成 1000px+ 空白) */
  grid-template-columns:
    40px 132px minmax(150px, 280px) 96px minmax(0, 520px)
    160px 56px;
  justify-content: start;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 44px;
  padding: 8px 12px;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: transparent;
  text-align: left;
  font-size: 13.5px;
  color: var(--ink-body);
  cursor: pointer;
  transition: background 0.12s ease-out;

  &:last-child {
    border-bottom: 0;
  }
  &:hover:not(.q-head) {
    background: var(--surface-sunken);
  }
  &.active {
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
    box-shadow: inset 2px 0 0 var(--brand-600);
  }

  &.q-head {
    position: sticky;
    top: 0;
    z-index: 1;
    cursor: default;
    color: var(--ink-muted);
    font-size: 12px;
    background: var(--surface-panel);
  }

  .check {
    display: inline-flex;
    cursor: pointer;
  }
  .r-sku {
    overflow: hidden;
    padding: 0;
    border: 0;
    background: transparent;
    color: var(--brand-600);
    font-size: 13.5px;
    text-align: left;
    text-overflow: ellipsis;
    white-space: nowrap;
    cursor: pointer;

    &:hover {
      text-decoration: underline;
    }
  }
  .r-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .r-status {
    display: flex;
    align-items: center;
    min-width: 0;
  }
  .r-err {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--ink-muted);
    font-size: 13.5px;
  }
  .r-time {
    color: var(--ink-muted);
    font-size: 13.5px;
  }
  .num {
    text-align: right;
    color: var(--ink-muted);
  }
}

.job-row {
  grid-template-columns:
    58px 70px 100px minmax(160px, 240px)
    80px 88px 120px 150px 150px 56px minmax(180px, 300px) 64px;
  cursor: default;

  .job-cancel {
    padding: 2px 10px;
    font-size: 13px;
  }

  .job-pos,
  .job-id {
    color: var(--ink-muted);
    font-size: 13.5px;
    font-feature-settings: "tnum" 1;
  }

  .job-requester {
    overflow: hidden;
    color: var(--ink-body);
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .job-business {
    color: var(--ink-body);
    font-size: 13.5px;
  }

  .job-task {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 8px;
    overflow: hidden;
  }

  .job-task-name {
    flex: 0 0 auto;
    color: var(--ink-body);
    font-size: 13.5px;
  }

  .job-target {
    overflow: hidden;
    color: var(--ink-muted);
    font-size: 13.5px;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.bed-row {
  grid-template-columns: 92px 132px 80px 100px 72px 56px 150px 150px minmax(
      180px,
      360px
    );
  cursor: default;

  .job-id {
    color: var(--ink-muted);
    font-size: 12.5px;
    font-feature-settings: "tnum" 1;
  }
}

.schema-warning {
  padding: 10px 12px;
  border-bottom: 1px solid color-mix(in srgb, var(--warning) 30%, var(--line));
  background: color-mix(in srgb, var(--warning) 8%, var(--surface-panel));
  color: var(--warning);
  font-size: 13.5px;
}

.status-chip {
  display: inline-flex;
  align-items: center;
  flex: 0 0 auto;
  min-height: 22px;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  color: var(--ink-muted);
  background: var(--surface-panel);
  font-size: 13.5px;
  line-height: 1.25;

  &[data-tone="brand"] {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 36%, var(--line));
    background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  }
  &[data-tone="success"] {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 36%, var(--line));
    background: color-mix(in srgb, var(--success) 7%, transparent);
  }
  &[data-tone="warning"] {
    color: var(--warning);
    border-color: color-mix(in srgb, var(--warning) 42%, var(--line));
    background: color-mix(in srgb, var(--warning) 8%, transparent);
  }
  &[data-tone="danger"] {
    color: var(--danger);
    border-color: color-mix(in srgb, var(--danger) 42%, var(--line));
    background: color-mix(in srgb, var(--danger) 8%, transparent);
  }
  &[data-tone="ink"] {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }
}

.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 48px 24px;
  text-align: center;

  strong {
    color: var(--ink-body);
    font-size: 15px;
    font-weight: 600;
  }
  .empty-sub {
    color: var(--ink-muted);
    font-size: 13px;
  }
}
.empty-mark {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-sunken);

  &::after {
    content: "";
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--ink-ghost);
  }
}

.pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 12px;
  border-top: 1px solid var(--line);
}

/* 历史 */
.hist-list {
  display: flex;
  flex-direction: column;
}
.hist-row {
  padding: 12px;
  border-bottom: 1px solid var(--line);
  &:last-child {
    border-bottom: 0;
  }
}
.hist-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 13.5px;
  color: var(--ink-body);

  .hist-sub {
    color: var(--ink-muted);
    font-size: 12.5px;
  }
  .hist-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    max-width: 280px;
    color: var(--ink-body);
  }
}
.hist-thumbs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.thumb {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  width: 64px;

  img,
  .thumb-empty {
    width: 64px;
    height: 64px;
    border-radius: var(--radius-md);
    border: 1px solid var(--line);
    object-fit: cover;
    background: var(--surface-base);
  }
  .thumb-empty {
    display: grid;
    place-items: center;
    color: var(--ink-faint);
    font-size: 16px;
  }
  span {
    color: var(--ink-muted);
    font-size: 11px;
    text-align: center;
  }
}

@media (max-width: 760px) {
  .q-row {
    grid-template-columns: 32px 1fr auto;
  }
  .q-row > .r-name,
  .q-row > .r-err,
  .q-row > .r-time,
  .q-row > .num {
    display: none;
  }

  .job-row {
    grid-template-columns: 48px minmax(0, 1fr) 80px 58px;
    gap: 8px;
  }

  .bed-row {
    grid-template-columns: 92px 1fr auto;
  }

  .job-row > .job-id,
  .job-row > .job-business,
  .job-row > .job-source,
  .job-row > .job-requester,
  .job-row > .r-time,
  .job-row > .num,
  .job-row > .r-err {
    display: none;
  }

  .bed-row > span:nth-child(3),
  .bed-row > .num,
  .bed-row > .r-time,
  .bed-row > .r-err {
    display: none;
  }
}
</style>
