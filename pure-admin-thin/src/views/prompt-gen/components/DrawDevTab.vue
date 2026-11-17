<script setup lang="ts">
/**
 * 套图直出(draw-dev):一次提交持久任务,服务端自动执行 prompts → images → 围栏落库。
 * 页面只负责提交、恢复任务列表和读取最终历史；刷新/离页不影响服务端执行。
 * 排队与真实执行进度分开显示；部分成功保留已生成图片。
 * 旧的分步流函数仅供已落库结果的单图/兼容编辑路径使用。
 * STYLE.md:token only、任务 hairline 列表、可读文字和操作 ≥14px。
 */
import {
  ref,
  reactive,
  computed,
  onBeforeUnmount,
  onMounted,
  watch
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { useRoute } from "vue-router";
import {
  drawDevImagesStream,
  loadDrawDevLiveBlob,
  editDrawDevImage,
  regenerateDrawDevPrompts,
  drawDevRoleLabel as roleLabel,
  blobUrlToBase64,
  base64ToBlobUrl,
  cancelDrawDevJob,
  dismissDrawDevJob,
  enqueueDrawDevFullJob,
  fetchDrawDevCapabilities,
  fetchDrawDevJob,
  fetchDrawDevHistory,
  fetchLingxingSkuInput,
  fetchSkuQcImages,
  loadLingxingQcImageBlob,
  searchLingxingSkus,
  type LingxingSkuInput,
  type LingxingSkuItem,
  listMyDrawDevJobs,
  loadDrawDevImageBlob,
  loadDrawDevJobInputBlob,
  loadDrawDevJobProgressBlob,
  loadDrawDevOutputBlob,
  markDrawDevJobNotificationRead,
  type DrawDevImagesEvent,
  type DrawDevImagePayload,
  type DrawDevRole,
  type MegaPromptMetadata,
  type DrawDevHistoryRow,
  type AnalyzeStreamController,
  type DrawDevFullJobDetail,
  type DrawDevFullJobSummary,
  type DrawDevJobProgressEvent,
  type DrawDevJobListResponse
} from "@/api/prompt-gen";
import { useClipboard } from "@/composables/useClipboard";
import {
  isCurrentDrawDevPageFocused,
  registerFocusedDrawDevPage
} from "@/composables/useDrawDevPresence";
import {
  conciseDrawDevProgressMessage,
  describeDrawDevProgressStage,
  describeDrawDevJob,
  drawDevProgressPercent,
  drawDevProgressTiming,
  drawDevVNextSteps,
  formatDrawDevDuration,
  isDrawDevJobFinal,
  isReusablePendingDrawDevRequest,
  replayDrawDevJobEvents,
  resolveDrawDevCanvasState,
  resolveDrawDevOutputState,
  settleDrawDevStages,
  shouldAcknowledgeDrawDevJobInPage,
  type PendingDrawDevRequestIdentity
} from "../drawdev-job-state";
import {
  addReferenceImage,
  applySkuInput as applySkuPick,
  base64Size,
  buildPurchaseRows,
  MAX_COMPOSER_IMAGES,
  hasPurchaseInfo as skuHasPurchaseInfo,
  purchaseUrlLabel as skuPurchaseUrlLabel,
  type PurchaseItem
} from "../drawdev-sku-pick";
import UploadCard from "./UploadCard.vue";
import DrawDevTaskQueue from "./DrawDevTaskQueue.vue";
import ImageLightbox from "./ImageLightbox.vue";
import MegaRegeneratePanel from "./MegaRegeneratePanel.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StepList from "@/components/portal/StepList.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";

defineOptions({ name: "DrawDevTab" });

// 成功出图落库后通知父级(index.vue 刷新「套图直出历史」tab 计数/列表)
const emit = defineEmits<{
  persisted: [row: DrawDevHistoryRow];
}>();

const { copy } = useClipboard();
const route = useRoute();

type UploadImage = {
  base64: string;
  filename: string;
  preview: string;
  size: number;
  hint?: string;
};
export type DrawDevInitialInput = {
  requestKey: string;
  sku: string;
  productName: string;
  dimensions: string;
  competitorUrl: string;
  mainImage: UploadImage | null;
  referenceImages?: UploadImage[]; // 组合参考成员主图,顺序即 reference_1..N
};
const props = defineProps<{
  initialInput?: DrawDevInitialInput | null;
  /**
   * 由所在 tab 决定,页面上不能切换:「套图直出」= legacy(8100),
   * 「套图直出 测试版」= vnext。任务列表、历史、提交都只走这一条。
   */
  engine: "legacy" | "vnext";
}>();
const pendingInitialInput = ref<DrawDevInitialInput | null>(null);

const images = ref<UploadImage[]>([]);
const primaryImage = computed(() => images.value[0] || null);
const productName = ref("");
const dimensions = ref("");
const competitorUrl = ref("");
const engine = computed(() => props.engine);
/** 测试版能否提交(服务端开关);null = 还在问,别先闪一下「暂未开放」 */
const vnextAvailable = ref<boolean | null>(null);

// ── 领星 SKU 选择器 ────────────────────────────────────────────────────────
// 这是一条**可选捷径**:不碰它时,上传图 + 手打品名的老流程一个字节都不变。
// 采购选项 / 采购链接只供人点开找素材,不进 requestImages() 也不进任何请求体。
const skuKeyword = ref("");
const skuSuggestions = ref<LingxingSkuItem[]>([]);
const skuSearching = ref(false);
const skuMenuOpen = ref(false);
const skuActiveIndex = ref(-1);
const skuLoading = ref(false);
/** 「没搜到」和「没查成」是两件事,分开显示;这个只装后者 */
const skuError = ref("");
const pickedSku = ref<LingxingSkuItem | null>(null);
const purchases = ref<PurchaseItem[]>([]);
// 领星质检图:选中 SKU 后异步拉,**不阻塞**主图和品名的填充。
// 图要 fetch+blob(端点挂登录态,<img src> 不带 Authorization 头),首次 1.1s/张。
const qcFileIds = ref<number[]>([]);
const qcTotalCount = ref(0);
const qcThumbs = ref<Record<number, string>>({});
const qcLoadingIds = ref<number[]>([]);
let qcSeq = 0;
let skuSearchTimer: ReturnType<typeof setTimeout> | null = null;
let skuSearchSeq = 0;
let skuPickSeq = 0;
const drawDevJobs = ref<DrawDevFullJobSummary[]>([]);
const allDrawDevJobs = ref<DrawDevFullJobSummary[]>([]);
const taskDrawerTotal = ref(0);
const drawDevJobActiveCount = ref(0);
const taskDrawerOpen = ref(false);
const taskDrawerLoading = ref(false);
const taskDrawerPage = ref(1);
let taskDrawerRequestGeneration = 0;
const TASK_PAGE_SIZE = 20;
const selectedJobId = ref<number | null>(null);
const selectedJobDetail = ref<DrawDevFullJobDetail | null>(null);
const selectedTaskRestoring = ref(false);
const submitting = ref(false);
const jobsLoading = ref(false);
let jobsPollTimer: ReturnType<typeof setInterval> | null = null;
let detailPollTimer: ReturnType<typeof setTimeout> | null = null;
let jobsRefreshPromise: Promise<void> | null = null;
let stopPresence: (() => void) | null = null;
let drawDevMounted = false;
let pendingRequestKey = "";
let pendingRequestFingerprint = "";
let jobsInitialized = false;
let selectionGeneration = 0;
let selectionAbort: AbortController | null = null;
let lastAppliedEventSeq = 0;
let restoredInputJobId: number | null = null;
let restoreMetricJobId: number | null = null;
const knownJobStatuses = new Map<number, string>();
// 两个 tab 各记各的:共用一个键时,在另一个 tab 提交一次就会冲掉这边断网待确认的请求键,
// 回来重试时换了新键,服务端的幂等就拦不住重复出图。正式版沿用原键名,发版前留下的记录照样认。
const PENDING_REQUEST_STORAGE_KEY =
  props.engine === "vnext"
    ? "mw:drawdev:pending-request-v1:vnext"
    : "mw:drawdev:pending-request-v1";

const selectedJob = computed(
  () =>
    selectedJobDetail.value ||
    drawDevJobs.value.find(job => job.id === selectedJobId.value) ||
    allDrawDevJobs.value.find(job => job.id === selectedJobId.value) ||
    null
);
const activeProgress = computed(() => selectedJob.value?.progress || null);
const progressClock = ref(Date.now());
let progressClockTimer: ReturnType<typeof setInterval> | null = null;
const progressTiming = computed(() =>
  drawDevProgressTiming(activeProgress.value, progressClock.value)
);
const vnextStepItems = computed(() =>
  selectedJob.value ? drawDevVNextSteps(selectedJob.value) : []
);
const activeProgressPercent = computed(() =>
  selectedJob.value ? drawDevProgressPercent(selectedJob.value) : null
);
const activeProgressWaiting = computed(
  () =>
    activeProgress.value?.stage === "planning.designing_suite" &&
    Number(activeProgress.value.current || 0) === 0
);
const activeProgressLabel = computed(() => {
  const progress = activeProgress.value;
  if (!progress) return "正在处理任务";
  if (activeProgressWaiting.value) return "正在编排整套图片方案";
  return conciseDrawDevProgressMessage(progress.message);
});
const activeProgressDetail = computed(() =>
  describeDrawDevProgressStage(activeProgress.value?.stage)
);
const activeProgressElapsed = computed(
  () => `任务已运行 ${formatDrawDevDuration(elapsed.value)}`
);
const activeProgressCount = computed(() => {
  const progress = activeProgress.value;
  if (
    !progress ||
    progress.total <= 0 ||
    activeProgressWaiting.value ||
    (engine.value === "vnext" && activeProgressPercent.value === null)
  )
    return "";
  return `${progress.current}/${progress.total}`;
});
const activeProgressMeta = computed(() => {
  const progress = activeProgress.value;
  if (!progress) return activeProgressElapsed.value;
  if (activeProgressCount.value)
    return `${activeProgressCount.value} · ${activeProgressElapsed.value}`;
  return activeProgressElapsed.value;
});
const sourceInspectionItems = computed(() => {
  const preview = activeProgress.value?.preview;
  return preview?.kind === "source_inspections" ? preview.items : [];
});
const sourceInspectionTotal = computed(() =>
  Math.max(
    sourceInspectionItems.value.length,
    selectedJobDetail.value?.input_snapshot.images.length || 0
  )
);

/** 当前是否有流在跑 + 哪一步的流 */
const streaming = ref(false);
const subPhase = ref<"prompts" | "images" | null>(null);
/** 编辑参数 → 把 composer 弹回来(保留输入) */
const showComposer = ref(false);

const elapsed = ref(0);
let timer: ReturnType<typeof setInterval> | null = null;
// 兼容“按已落库结果重出整套”的旧图片流；首次生成走服务端完整任务。
let imagesCtl: AnalyzeStreamController | null = null;
let imagesStreamGeneration = 0;
const hasCompetitor = ref(false);

/** 第一步流式增量(镜像 mega + N 段 prompt) */
const live = reactive<{
  analysisEn: string;
  analysisCn: string;
  competitor: {
    ok: boolean;
    title?: string;
    bullets?: number;
    chars?: number;
  } | null;
  prompts: DrawDevRole[];
  metadata: MegaPromptMetadata | null;
  metadataCn: MegaPromptMetadata | null;
  competitorInsights: string;
  competitorInsightsCn: string;
  error: { error_type: string; message: string; user_hint?: string } | null;
  historyId: number | null;
}>({
  analysisEn: "",
  analysisCn: "",
  competitor: null,
  prompts: [],
  metadata: null,
  metadataCn: null,
  competitorInsights: "",
  competitorInsightsCn: "",
  error: null,
  historyId: null
});

/** 第二步出图 gallery — 按 role 存(blobUrl 为渐进拉到的 object URL) */
type Shot = {
  ok: boolean;
  loading: boolean;
  blobUrl: string | null;
  attempts?: number;
  error?: string | null;
};
const gallery = reactive<Record<string, Shot>>({});
const batchId = ref("");
let blobUrls: string[] = [];

/** 灯箱(点图放大) */
const lightboxOpen = ref(false);
const lightboxIndex = ref(0);
const openPrompts = reactive<Record<string, boolean>>({});
const regenning = reactive<Record<string, boolean>>({});
const regenerating = ref(false);
const regenError = ref<string | null>(null);

const showAnalysis = ref(false);
const showCompetitor = ref(false);

const autofilled = ref(false);
let autofilledTimer: ReturnType<typeof setTimeout> | null = null;

function prettyName(filename: string): string {
  let s = filename.replace(/\.[^.]+$/, "");
  s = s
    .replace(/[_\-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return s.slice(0, 200);
}
function flashAutofilled() {
  autofilled.value = true;
  if (autofilledTimer) clearTimeout(autofilledTimer);
  autofilledTimer = setTimeout(() => (autofilled.value = false), 800);
}
function onImageLoaded(filename: string) {
  if (!productName.value.trim()) {
    productName.value = prettyName(filename);
    flashAutofilled();
  }
}

// ── 领星 SKU 选择器 ────────────────────────────────────────────────────────
// 「覆盖主图但保留参考图」等语义在 ../drawdev-sku-pick.ts 里,那边有单测覆盖。
const hasPurchaseInfo = computed(() => skuHasPurchaseInfo(purchases.value));
const purchaseRows = computed(() => buildPurchaseRows(purchases.value));

function closeSkuMenu() {
  skuMenuOpen.value = false;
  skuActiveIndex.value = -1;
  skuSuggestions.value = [];
}

/**
 * 清 SKU 选择 —— **只清 SKU 与采购资料**,不动已经填进去的图和品名。
 * 用户可能已经手改过品名,一起清掉很恼人。
 */
function resetSkuPicker() {
  if (skuSearchTimer) clearTimeout(skuSearchTimer);
  revokeQcThumbs();
  skuSearchTimer = null;
  skuSearchSeq += 1;
  skuPickSeq += 1;
  skuKeyword.value = "";
  skuSearching.value = false;
  skuLoading.value = false;
  skuError.value = "";
  pickedSku.value = null;
  purchases.value = [];
  resetQcImages();
  closeSkuMenu();
}

function onSkuInput() {
  skuError.value = "";
  if (skuSearchTimer) clearTimeout(skuSearchTimer);
  const kw = skuKeyword.value.trim();
  if (kw.length < 2) {
    closeSkuMenu();
    return;
  }
  skuSearchTimer = setTimeout(() => void runSkuSearch(kw), 300);
}

async function runSkuSearch(kw: string) {
  const seq = ++skuSearchSeq;
  skuSearching.value = true;
  try {
    const res = await searchLingxingSkus(kw);
    if (seq !== skuSearchSeq) return; // 只认最后一次输入的结果
    skuSuggestions.value = res.items || [];
    skuActiveIndex.value = skuSuggestions.value.length ? 0 : -1;
    skuMenuOpen.value = true;
  } catch (e: any) {
    if (seq !== skuSearchSeq) return;
    skuSuggestions.value = [];
    skuActiveIndex.value = -1;
    skuMenuOpen.value = true;
    skuError.value =
      e?.response?.data?.detail ||
      e?.message ||
      "搜索没查成,不是「没有这个 SKU」";
  } finally {
    if (seq === skuSearchSeq) skuSearching.value = false;
  }
}

function moveSkuActive(delta: number) {
  if (!skuMenuOpen.value || !skuSuggestions.value.length) return;
  const total = skuSuggestions.value.length;
  skuActiveIndex.value = (skuActiveIndex.value + delta + total) % total;
}

/**
 * Enter:选中高亮项;没有高亮项时按当前输入值直接精确取(D11,粘贴全码即走)。
 * ★ 必须挡住冒泡 —— 同面板的尺寸/竞品链接输入框绑了 enter 触发生成套图,
 *   漏一个 .stop 就会「粘完 SKU 一回车把两三分钟的出图任务提交出去」。
 */
function onSkuEnter() {
  if (skuLoading.value) return;
  const active = skuSuggestions.value[skuActiveIndex.value];
  const target = active?.sku || skuKeyword.value.trim();
  if (target) void pickSku(target);
}

async function pickSku(sku: string) {
  const seq = ++skuPickSeq;
  skuLoading.value = true;
  skuError.value = "";
  closeSkuMenu();
  try {
    const input = await fetchLingxingSkuInput(sku);
    if (seq !== skuPickSeq) return;
    applySkuInput(input);
  } catch (e: any) {
    if (seq !== skuPickSeq) return;
    skuError.value =
      e?.response?.data?.detail || e?.message || "读取该 SKU 失败";
  } finally {
    if (seq === skuPickSeq) skuLoading.value = false;
  }
}

const qcHiddenCount = computed(() =>
  Math.max(0, qcTotalCount.value - qcFileIds.value.length)
);

function revokeQcThumbs() {
  for (const url of Object.values(qcThumbs.value)) URL.revokeObjectURL(url);
  qcThumbs.value = {};
}

function resetQcImages() {
  qcSeq += 1;
  revokeQcThumbs();
  qcFileIds.value = [];
  qcTotalCount.value = 0;
  qcLoadingIds.value = [];
}

/**
 * 拉该 SKU 的质检图。**整条 fail-soft** —— 领星限流/没配凭证/没有图,
 * 都只是这块不显示,绝不能把「选 SKU 填主图」这件主线带走。
 */
async function loadQcImages(sku: string) {
  const seq = ++qcSeq;
  try {
    const res = await fetchSkuQcImages(sku);
    if (seq !== qcSeq) return;
    qcFileIds.value = res.fileIds || [];
    qcTotalCount.value = res.count || 0;
  } catch {
    if (seq === qcSeq) resetQcImages();
    return;
  }
  // 领星附件下载令牌桶=1(服务端已按 1.1s/张串行),这里也串行发,别一次全打过去
  for (const fileId of qcFileIds.value) {
    if (seq !== qcSeq) return;
    qcLoadingIds.value = [...qcLoadingIds.value, fileId];
    try {
      const blob = await loadLingxingQcImageBlob(fileId);
      if (seq !== qcSeq) return;
      qcThumbs.value = {
        ...qcThumbs.value,
        [fileId]: URL.createObjectURL(blob)
      };
    } catch {
      // 单张取不到就空着这一格,继续下一张
    } finally {
      qcLoadingIds.value = qcLoadingIds.value.filter(id => id !== fileId);
    }
  }
}

/** 点缩略图看大图 —— 64px 看不出产品细节。blob 直接开新标签,不引灯箱组件。 */
function openQcImage(fileId: number) {
  const url = qcThumbs.value[fileId];
  if (url) window.open(url, "_blank", "noopener");
}

/** 把一张质检图加进作图区当参考图(用户 2026-09-02:展示 + 一键加,不自动填)。 */
async function addQcImageAsReference(fileId: number) {
  const preview = qcThumbs.value[fileId];
  if (!preview) return;
  const filename = `qc-${fileId}.jpg`;
  try {
    const base64 = await blobUrlToBase64(preview);
    const res = addReferenceImage(images.value, {
      base64,
      filename,
      preview,
      size: base64Size(base64)
    });
    if (!res.added) {
      ElMessage.warning(
        res.reason === "full"
          ? `最多 ${MAX_COMPOSER_IMAGES} 张图,先删一张再加`
          : "这张质检图已经在作图区了"
      );
      return;
    }
    images.value = res.images;
    ElMessage.success(
      res.becamePrimary ? "已加入,当前它是主图" : "已加为参考图"
    );
  } catch {
    ElMessage.error("这张质检图加不进去,请重试");
  }
}

function applySkuInput(input: LingxingSkuInput) {
  // 覆盖主图与品名、保留参考图的语义都在 applySkuPick 里(有单测)
  const next = applySkuPick(input, images.value);
  pickedSku.value = next.picked;
  images.value = next.images;
  productName.value = next.productName;
  purchases.value = next.purchases;
  flashAutofilled();
  skuKeyword.value = "";
  resetQcImages();
  void loadQcImages(input.sku);
  if (!input.mainImage) {
    ElMessage.warning(`${input.sku} 在领星没有主图,请手动上传产品图`);
  }
}

// dimensions 改可选(2026-06+):不填上游不出尺寸图,其余照常。
const canSubmit = computed(
  () =>
    !submitting.value &&
    images.value.length > 0 &&
    productName.value.trim().length > 0 &&
    (engine.value === "legacy" || vnextAvailable.value === true)
);

const RETRYABLE = new Set([
  "PROMPT_ERROR",
  "INTERNAL_ERROR",
  "UPSTREAM_ERROR",
  "UPSTREAM_TIMEOUT",
  "UPSTREAM_UNREACHABLE",
  "NETWORK_ERROR",
  "STREAM_READ_ERROR"
]);
const canRetry = computed(
  () => !!live.error && RETRYABLE.has(live.error.error_type)
);

const hasPrompts = computed(() => live.prompts.length > 0);
const promptingActive = computed(
  () => streaming.value && subPhase.value === "prompts"
);
const imagingActive = computed(
  () => streaming.value && subPhase.value === "images"
);
const hasImages = computed(() => Object.keys(gallery).length > 0);

/** 跑过一次(或正在跑/出错)→ 切到结果区;否则停在 composer */
const started = computed(
  () => streaming.value || hasPrompts.value || hasImages.value || !!live.error
);
const canvasState = computed(() =>
  resolveDrawDevCanvasState({
    showComposer: showComposer.value,
    restoring: selectedTaskRestoring.value,
    selectedStatus: selectedJobDetail.value?.status || null,
    streaming: streaming.value,
    started: started.value
  })
);
const outputState = computed(() =>
  resolveDrawDevOutputState(
    canvasState.value,
    selectedJobDetail.value?.status || null,
    !!live.error
  )
);

const vnextInterrupted = computed(
  () =>
    engine.value === "vnext" &&
    ["failed", "cancelled"].includes(selectedJob.value?.status || "")
);

function startTimer() {
  elapsed.value = 0;
  if (timer) clearInterval(timer);
  timer = setInterval(() => (elapsed.value += 1), 1000);
}
function stopTimer() {
  if (timer) clearInterval(timer);
  timer = null;
}
function revokeBlobs() {
  for (const u of blobUrls) {
    try {
      URL.revokeObjectURL(u);
    } catch {
      /* ignore */
    }
  }
  blobUrls = [];
}
function revokeTrackedBlobUrl(url: string) {
  try {
    URL.revokeObjectURL(url);
  } catch {
    /* ignore */
  }
  blobUrls = blobUrls.filter(item => item !== url);
}
function createRestoreBlobOwner(signal: AbortSignal) {
  const localUrls = new Set<string>();
  let committed = false;
  const cleanup = () => {
    if (committed) return;
    for (const url of localUrls) revokeTrackedBlobUrl(url);
    localUrls.clear();
  };
  signal.addEventListener("abort", cleanup, { once: true });
  return {
    track(url: string) {
      localUrls.add(url);
      if (signal.aborted) cleanup();
      return !signal.aborted;
    },
    commit() {
      if (signal.aborted) {
        cleanup();
        return false;
      }
      blobUrls.push(...localUrls);
      localUrls.clear();
      committed = true;
      signal.removeEventListener("abort", cleanup);
      return true;
    },
    dispose() {
      signal.removeEventListener("abort", cleanup);
      cleanup();
    }
  };
}
function clearGallery() {
  revokeBlobs();
  for (const k of Object.keys(gallery)) delete gallery[k];
}

function resetLive() {
  live.analysisEn = "";
  live.analysisCn = "";
  live.competitor = null;
  live.prompts = [];
  live.metadata = null;
  live.metadataCn = null;
  live.competitorInsights = "";
  live.competitorInsightsCn = "";
  live.error = null;
  live.historyId = null;
  clearGallery();
  batchId.value = "";
}

function resetSelectedTaskView() {
  imagesCtl?.abort();
  imagesCtl = null;
  imagesStreamGeneration += 1;
  stopTimer();
  if (detailPollTimer) clearTimeout(detailPollTimer);
  detailPollTimer = null;
  selectedTaskRestoring.value = false;
  streaming.value = false;
  subPhase.value = null;
  showComposer.value = false;
  showAnalysis.value = false;
  showCompetitor.value = false;
  lightboxOpen.value = false;
  lightboxIndex.value = 0;
  for (const role of Object.keys(openPrompts)) delete openPrompts[role];
  for (const role of Object.keys(regenning)) delete regenning[role];
  regenerating.value = false;
  regenError.value = null;
  autofilled.value = false;
  elapsed.value = 0;
  images.value = [];
  productName.value = "";
  dimensions.value = "";
  competitorUrl.value = "";
  resetSkuPicker();
  hasCompetitor.value = false;
  selectedJobDetail.value = null;
  restoredInputJobId = null;
  restoreMetricJobId = null;
  resetLive();
  lastAppliedEventSeq = 0;
}

function invalidateTaskSelection() {
  selectionAbort?.abort();
  selectionAbort = null;
  selectionGeneration += 1;
  selectedTaskRestoring.value = false;
  if (detailPollTimer) clearTimeout(detailPollTimer);
  detailPollTimer = null;
}

function beginTaskSelection(jobId: number) {
  invalidateTaskSelection();
  pendingInitialInput.value = null;
  resetSelectedTaskView();
  selectedJobId.value = jobId;
  selectionAbort = new AbortController();
  selectedTaskRestoring.value = true;
  return {
    generation: selectionGeneration,
    signal: selectionAbort.signal
  };
}

function abandonSelectedTaskForComposer() {
  invalidateTaskSelection();
  selectedJobId.value = null;
  selectedJobDetail.value = null;
  restoredInputJobId = null;
  restoreMetricJobId = null;
  lastAppliedEventSeq = 0;
}

function isCurrentTaskSelection(jobId: number, generation: number): boolean {
  return (
    selectedJobId.value === jobId &&
    selectionGeneration === generation &&
    !selectionAbort?.signal.aborted
  );
}

function finishSelectedTaskRestore(jobId: number, generation: number): boolean {
  if (!isCurrentTaskSelection(jobId, generation)) return false;
  selectedTaskRestoring.value = false;
  return true;
}

function isCurrentUiGeneration(
  generation: number,
  jobId: number | null
): boolean {
  return selectionGeneration === generation && selectedJobId.value === jobId;
}

function applyInitialInput(input: DrawDevInitialInput) {
  invalidateTaskSelection();
  resetSelectedTaskView();
  pendingInitialInput.value = null;
  selectedJobId.value = null;
  pendingRequestKey = "";
  showComposer.value = true;
  hasCompetitor.value = !!input.competitorUrl.trim();
  images.value = input.mainImage
    ? [
        { ...input.mainImage },
        ...(input.referenceImages || []).map(r => ({ ...r }))
      ]
    : [];
  productName.value = input.productName || input.sku || "";
  dimensions.value = input.dimensions || "";
  competitorUrl.value = input.competitorUrl || "";
}

function applyOrQueueInitialInput(input: DrawDevInitialInput) {
  if (streaming.value) {
    pendingInitialInput.value = input;
    return;
  }
  applyInitialInput(input);
}

watch(
  () => props.initialInput?.requestKey,
  () => {
    const input = props.initialInput;
    if (!input) return;
    applyOrQueueInitialInput(input);
  },
  { immediate: true }
);

watch(streaming, isStreaming => {
  if (isStreaming || !pendingInitialInput.value) return;
  const input = pendingInitialInput.value;
  applyInitialInput(input);
});

watch(
  () => route.query.job,
  value => {
    const jobId = Number(Array.isArray(value) ? value[0] : value) || 0;
    if (!jobId || jobId === selectedJobId.value) return;
    void openDrawDevJob(jobId);
  }
);

function requestImages(): DrawDevImagePayload[] {
  return images.value.map((img, idx) => ({
    base64: img.base64,
    filename: img.filename,
    slot: idx === 0 ? "primary" : `reference_${idx}`,
    hint: (img.hint || "").trim()
  }));
}

function fallbackHash(value: string): string {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return `fallback-${(hash >>> 0).toString(16).padStart(8, "0")}-${value.length}`;
}

async function sha256Text(value: string): Promise<string> {
  if (typeof crypto === "undefined" || !crypto.subtle)
    return fallbackHash(value);
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(value)
  );
  return Array.from(new Uint8Array(digest), byte =>
    byte.toString(16).padStart(2, "0")
  ).join("");
}

async function currentRequestFingerprint(): Promise<string> {
  const imageFingerprints = [];
  for (const image of images.value) {
    imageFingerprints.push({
      filename: image.filename,
      size: image.size,
      hint: image.hint || "",
      digest: await sha256Text(image.base64)
    });
  }
  // 不放 engine:两个 tab 的待确认请求已按存储键分开;指纹格式与发版前保持一致,
  // 发版时刚好断网待确认的正式版请求,回来重试仍能认出原请求键。
  return sha256Text(
    JSON.stringify({
      productName: productName.value.trim(),
      dimensions: dimensions.value.trim(),
      competitorUrl: competitorUrl.value.trim(),
      images: imageFingerprints
    })
  );
}

function readPendingDrawDevRequest(): PendingDrawDevRequestIdentity | null {
  try {
    const value = JSON.parse(
      sessionStorage.getItem(PENDING_REQUEST_STORAGE_KEY) || "null"
    );
    if (
      value &&
      typeof value.key === "string" &&
      typeof value.fingerprint === "string" &&
      typeof value.createdAt === "number"
    ) {
      return value;
    }
  } catch {
    /* In-memory idempotency still works when session storage is unavailable. */
  }
  return null;
}

function writePendingDrawDevRequest(identity: PendingDrawDevRequestIdentity) {
  try {
    sessionStorage.setItem(
      PENDING_REQUEST_STORAGE_KEY,
      JSON.stringify(identity)
    );
  } catch {
    /* In-memory idempotency still works when session storage is unavailable. */
  }
}

function clearPendingDrawDevRequest(expectedKey?: string) {
  try {
    const stored = readPendingDrawDevRequest();
    if (!expectedKey || !stored || stored.key === expectedKey) {
      sessionStorage.removeItem(PENDING_REQUEST_STORAGE_KEY);
    }
  } catch {
    /* No cleanup is needed when session storage is unavailable. */
  }
}

async function doGeneratePrompts() {
  if (!canSubmit.value || images.value.length === 0) return;
  abandonSelectedTaskForComposer();
  const submitGeneration = selectionGeneration;
  submitting.value = true;
  try {
    const fingerprint = await currentRequestFingerprint();
    if (!isCurrentUiGeneration(submitGeneration, null)) return;
    const stored = readPendingDrawDevRequest();
    if (isReusablePendingDrawDevRequest(stored, fingerprint)) {
      pendingRequestKey = stored!.key;
      pendingRequestFingerprint = fingerprint;
    } else if (
      !pendingRequestKey ||
      pendingRequestFingerprint !== fingerprint
    ) {
      pendingRequestKey =
        typeof crypto !== "undefined" && "randomUUID" in crypto
          ? crypto.randomUUID()
          : `drawdev-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      pendingRequestFingerprint = fingerprint;
    }
    writePendingDrawDevRequest({
      key: pendingRequestKey,
      fingerprint,
      createdAt: Date.now()
    });
    const response: any = await enqueueDrawDevFullJob({
      request_key: pendingRequestKey,
      engine: engine.value,
      product_name: productName.value.trim(),
      dimensions: dimensions.value.trim(),
      images: requestImages(),
      competitor_url: competitorUrl.value.trim() || undefined
    });
    const job = (response.data ?? response) as DrawDevFullJobSummary & {
      created: boolean;
    };
    clearPendingDrawDevRequest(pendingRequestKey);
    pendingRequestKey = "";
    pendingRequestFingerprint = "";
    if (!isCurrentUiGeneration(submitGeneration, null)) {
      await refreshDrawDevJobs();
      return;
    }
    ElMessage.success(
      job.created ? "任务已加入队列，可离开页面" : "该任务已提交，已恢复原任务"
    );
    await openDrawDevJob(job.id);
    await refreshDrawDevJobs();
  } catch (error: any) {
    if (isCurrentUiGeneration(submitGeneration, null)) {
      ElMessage.error(error?.message || "任务提交失败，请重试");
    }
  } finally {
    submitting.value = false;
  }
}

function unwrapApi<T>(response: any): T {
  return (response?.data ?? response) as T;
}

async function loadDrawDevJobResult(
  job: DrawDevFullJobDetail,
  generation: number,
  signal: AbortSignal
): Promise<boolean> {
  if (!job.result_history_id) return false;
  const jobId = job.id;
  const urlOwner = createRestoreBlobOwner(signal);
  try {
    const response = await fetchDrawDevHistory(job.result_history_id, signal);
    if (!isCurrentTaskSelection(jobId, generation)) return false;
    const row = unwrapApi<DrawDevHistoryRow>(response);
    const restoredInputs: UploadImage[] = [];
    const restoredGallery: Record<string, Shot> = {};

    for (const input of row.input_images || []) {
      const blob = await loadDrawDevImageBlob(row.id, input.slot, signal);
      if (!isCurrentTaskSelection(jobId, generation)) return false;
      const preview = URL.createObjectURL(blob);
      if (!urlOwner.track(preview)) return false;
      const base64 = await blobUrlToBase64(preview);
      if (!isCurrentTaskSelection(jobId, generation)) return false;
      restoredInputs.push({
        base64,
        filename: input.filename || `${input.slot}.png`,
        preview,
        size: input.size || blob.size,
        hint: input.hint || ""
      });
    }

    for (const image of row.images || []) {
      if (!isCurrentTaskSelection(jobId, generation)) return false;
      const slot = (restoredGallery[image.role] = {
        ok: image.ok,
        loading: false,
        blobUrl: null,
        attempts: image.attempts,
        error: image.error
      });
      if (!image.ok) continue;
      try {
        const blob = await loadDrawDevOutputBlob(row.id, image.role, signal);
        if (!isCurrentTaskSelection(jobId, generation)) return false;
        const url = URL.createObjectURL(blob);
        if (!urlOwner.track(url)) return false;
        slot.blobUrl = url;
      } catch {
        if (!isCurrentTaskSelection(jobId, generation) || signal.aborted)
          return false;
        slot.error = "图片加载失败";
      }
    }

    if (!isCurrentTaskSelection(jobId, generation)) return false;
    resetLive();
    images.value = [];
    if (!urlOwner.commit()) return false;
    productName.value = row.product_name;
    dimensions.value = row.dimensions || "";
    competitorUrl.value = row.competitor_url || "";
    live.analysisEn = row.analysis_en || "";
    live.analysisCn = row.analysis_cn || "";
    live.prompts = row.prompts || [];
    live.metadata = row.metadata || null;
    live.competitorInsights = row.competitor_insights || "";
    live.competitorInsightsCn = row.competitor_insights_cn || "";
    live.historyId = row.id;
    batchId.value = row.batch_id || "";
    elapsed.value = job.execution_elapsed_seconds || 0;
    showComposer.value = false;
    images.value = restoredInputs;
    for (const [role, slot] of Object.entries(restoredGallery)) {
      gallery[role] = slot;
    }
    emit("persisted", row);
    return true;
  } finally {
    urlOwner.dispose();
  }
}

async function restoreTaskInputs(
  detail: DrawDevFullJobDetail,
  generation: number,
  signal: AbortSignal
): Promise<boolean> {
  const jobId = detail.id;
  const restored: UploadImage[] = [];
  const urlOwner = createRestoreBlobOwner(signal);
  try {
    for (const input of detail.input_snapshot?.images || []) {
      const blob = await loadDrawDevJobInputBlob(jobId, input.slot, signal);
      if (!isCurrentTaskSelection(jobId, generation)) return false;
      const preview = URL.createObjectURL(blob);
      if (!urlOwner.track(preview)) return false;
      const base64 = await blobUrlToBase64(preview);
      if (!isCurrentTaskSelection(jobId, generation)) return false;
      restored.push({
        base64,
        filename: input.filename || `${input.slot}.png`,
        preview,
        size: input.size || blob.size,
        hint: input.hint || undefined
      });
    }

    if (!isCurrentTaskSelection(jobId, generation)) return false;
    if (restored.length === 0) {
      live.error = {
        error_type: "TASK_INPUT_LOAD_FAILED",
        message: "任务原图加载失败，请刷新后重试",
        user_hint: "任务原图加载失败，请刷新后重试"
      };
      return false;
    }
    if (!urlOwner.commit()) return false;
    productName.value =
      detail.input_snapshot.product_name || detail.display_name || "";
    dimensions.value = detail.input_snapshot.dimensions || "";
    competitorUrl.value = detail.input_snapshot.competitor_url || "";
    hasCompetitor.value = Boolean(competitorUrl.value);
    images.value = restored;
    return true;
  } catch {
    if (!isCurrentTaskSelection(jobId, generation) || signal.aborted)
      return false;
    live.error = {
      error_type: "TASK_INPUT_LOAD_FAILED",
      message: "任务原图加载失败，请刷新后重试",
      user_hint: "任务原图加载失败，请刷新后重试"
    };
    return false;
  } finally {
    urlOwner.dispose();
  }
}

async function applyPersistedJobEvent(
  event: DrawDevJobProgressEvent,
  jobId: number,
  generation: number,
  signal: AbortSignal
): Promise<boolean> {
  if (!isCurrentTaskSelection(jobId, generation)) return false;
  const replayed = replayDrawDevJobEvents([event]);

  if (event.type === "phase") {
    streaming.value =
      event.phase === "prompts" ||
      event.phase === "images" ||
      event.phase === "persisting";
    subPhase.value =
      event.phase === "images" || event.phase === "persisting"
        ? "images"
        : "prompts";
  } else if (event.type === "analysis_en") {
    live.analysisEn = replayed.analysisEn;
    showAnalysis.value = true;
  } else if (event.type === "analysis_cn") {
    live.analysisCn = replayed.analysisCn;
  } else if (event.type === "competitor") {
    live.competitor = replayed.competitor;
    hasCompetitor.value = true;
  } else if (event.type === "prompts") {
    live.prompts = replayed.prompts;
    live.metadata = replayed.metadata;
    live.competitorInsights = replayed.competitorInsights;
  } else if (event.type === "metadata_cn") {
    live.metadataCn = replayed.metadataCn;
    live.competitorInsightsCn = replayed.competitorInsightsCn;
  } else if (event.type === "error") {
    if (replayed.error) {
      live.error = {
        error_type: replayed.error.error_type,
        message: replayed.error.message,
        user_hint: replayed.error.message
      };
    }
  } else if (event.type === "image") {
    if (!gallery[event.role]) {
      gallery[event.role] = { ok: false, loading: false, blobUrl: null };
    }
    // 读取代理后再异步写入,首张图片也会刷新下载列表与计数。
    const slot = gallery[event.role];
    if (slot.blobUrl) {
      revokeTrackedBlobUrl(slot.blobUrl);
      slot.blobUrl = null;
    }
    slot.ok = event.ok;
    slot.attempts = event.attempts;
    slot.error = event.error || null;
    if (!event.ok || !event.url) {
      slot.loading = false;
      return true;
    }
    slot.loading = true;
    try {
      const blob = await loadDrawDevJobProgressBlob(jobId, event.role, signal);
      if (!isCurrentTaskSelection(jobId, generation)) return false;
      const url = URL.createObjectURL(blob);
      blobUrls.push(url);
      slot.blobUrl = url;
      slot.loading = false;
    } catch {
      if (!isCurrentTaskSelection(jobId, generation) || signal.aborted)
        return false;
      slot.loading = false;
      slot.error = "图片加载失败";
      return false;
    }
  }
  return isCurrentTaskSelection(jobId, generation);
}

function scheduleSelectedJobDetailPoll(
  detail: Pick<DrawDevFullJobSummary, "status">,
  jobId: number,
  generation: number,
  signal: AbortSignal
) {
  const active = detail.status === "queued" || detail.status === "running";
  if (!active || !isCurrentTaskSelection(jobId, generation)) return;
  if (detailPollTimer) clearTimeout(detailPollTimer);
  detailPollTimer = setTimeout(
    () => void refreshSelectedJob(jobId, generation, signal),
    2_000
  );
}

function applySelectedJobStatus(detail: DrawDevFullJobDetail) {
  streaming.value = detail.status === "running";
  subPhase.value = streaming.value
    ? detail.phase === "images" || detail.phase === "persisting"
      ? "images"
      : "prompts"
    : null;

  if (detail.status === "failed" || detail.status === "cancelled") {
    const message =
      detail.status === "cancelled"
        ? detail.error_message || "任务已取消"
        : describeDrawDevJob(detail);
    live.error = {
      error_type:
        detail.status === "cancelled" ? "JOB_CANCELLED" : "JOB_FAILED",
      message,
      user_hint: message
    };
  }
}

async function refreshSelectedJob(
  jobId: number,
  generation: number,
  signal: AbortSignal
) {
  const firstRestore = restoreMetricJobId !== jobId;
  let detailResponse: any;
  try {
    detailResponse = await fetchDrawDevJob(jobId, signal, firstRestore);
  } catch {
    if (!isCurrentTaskSelection(jobId, generation) || signal.aborted) return;
    live.error = {
      error_type: "TASK_LOAD_FAILED",
      message: "任务状态加载失败，请刷新后重试",
      user_hint: "任务状态加载失败，请刷新后重试"
    };
    const summary =
      drawDevJobs.value.find(job => job.id === jobId) ||
      allDrawDevJobs.value.find(job => job.id === jobId);
    finishSelectedTaskRestore(jobId, generation);
    if (summary)
      scheduleSelectedJobDetailPoll(summary, jobId, generation, signal);
    return;
  }
  if (!isCurrentTaskSelection(jobId, generation)) return;
  if (firstRestore) restoreMetricJobId = jobId;

  const serverDetail = unwrapApi<DrawDevFullJobDetail>(detailResponse);
  const summary =
    drawDevJobs.value.find(job => job.id === jobId) ||
    allDrawDevJobs.value.find(job => job.id === jobId);
  const detail: DrawDevFullJobDetail = {
    ...serverDetail,
    queued_for_seconds:
      serverDetail.queued_for_seconds ?? summary?.queued_for_seconds,
    execution_elapsed_seconds:
      serverDetail.execution_elapsed_seconds ??
      summary?.execution_elapsed_seconds
  };
  selectedJobDetail.value = detail;
  if (live.error?.error_type === "TASK_LOAD_FAILED") live.error = null;
  elapsed.value =
    detail.status === "running"
      ? detail.execution_elapsed_seconds || 0
      : detail.queued_for_seconds || 0;

  if (detail.status === "succeeded" && detail.result_history_id) {
    selectedTaskRestoring.value = true;
    streaming.value = false;
    subPhase.value = null;
    try {
      const restored = await loadDrawDevJobResult(detail, generation, signal);
      if (!isCurrentTaskSelection(jobId, generation)) return;
      if (!restored) throw new Error("Task result restore did not commit");
    } catch {
      if (!isCurrentTaskSelection(jobId, generation)) return;
      revokeBlobs();
      images.value = [];
      for (const role of Object.keys(gallery)) delete gallery[role];
      live.error = {
        error_type: "TASK_RESULT_LOAD_FAILED",
        message: "任务结果加载失败，请刷新后重试",
        user_hint: "任务结果加载失败，请刷新后重试"
      };
    }
    finishSelectedTaskRestore(jobId, generation);
    return;
  }

  if (restoredInputJobId !== jobId) {
    const restored = await restoreTaskInputs(detail, generation, signal);
    if (!isCurrentTaskSelection(jobId, generation)) return;
    if (!restored) {
      finishSelectedTaskRestore(jobId, generation);
      scheduleSelectedJobDetailPoll(detail, jobId, generation, signal);
      return;
    }
    restoredInputJobId = jobId;
    if (live.error?.error_type === "TASK_INPUT_LOAD_FAILED") live.error = null;
  }

  const newEvents = detail.events
    .filter(event => event.seq > lastAppliedEventSeq)
    .sort((left, right) => left.seq - right.seq);
  for (const event of newEvents) {
    const applied = await applyPersistedJobEvent(
      event,
      jobId,
      generation,
      signal
    );
    if (!applied) {
      if (!isCurrentTaskSelection(jobId, generation)) return;
      applySelectedJobStatus(detail);
      finishSelectedTaskRestore(jobId, generation);
      scheduleSelectedJobDetailPoll(detail, jobId, generation, signal);
      return;
    }
    lastAppliedEventSeq = Math.max(lastAppliedEventSeq, event.seq);
  }

  applySelectedJobStatus(detail);
  finishSelectedTaskRestore(jobId, generation);
  scheduleSelectedJobDetailPoll(detail, jobId, generation, signal);
}

async function openDrawDevJob(jobId: number) {
  const { generation, signal } = beginTaskSelection(jobId);
  await refreshSelectedJob(jobId, generation, signal);
}

async function selectDrawDevJob(job: DrawDevFullJobSummary) {
  handleTaskDrawerOpenChange(false);
  return openDrawDevJob(job.id);
}

async function performDrawDevJobsRefresh() {
  jobsLoading.value = true;
  let nextPollMs = 15_000;
  try {
    const response = await listMyDrawDevJobs({
      view: "recent",
      engine: engine.value
    });
    const data = unwrapApi<DrawDevJobListResponse>(response);
    const rows = data.items || [];
    const previousStatuses = new Map(knownJobStatuses);

    for (const job of rows) {
      if (
        shouldAcknowledgeDrawDevJobInPage(job, isCurrentDrawDevPageFocused())
      ) {
        try {
          await markDrawDevJobNotificationRead(job.id);
          job.notification_read_at = new Date().toISOString();
        } catch {
          /* The next focused poll retries the idempotent acknowledgement. */
        }
      }
      const previous = previousStatuses.get(job.id);
      if (
        jobsInitialized &&
        previous &&
        !["succeeded", "failed", "cancelled"].includes(previous) &&
        isDrawDevJobFinal(job)
      ) {
        if (job.status === "succeeded") {
          ElMessage.success(
            job.outcome === "partial"
              ? `部分成功，已保留 ${job.images_ok}/${job.images_total} 张`
              : "套图生成完成"
          );
        } else {
          ElMessage.error(describeDrawDevJob(job));
        }
      }
      knownJobStatuses.set(job.id, job.status);
    }
    drawDevJobs.value = data.items || [];
    drawDevJobActiveCount.value = data.active_count || 0;
    nextPollMs = rows.some(job => !isDrawDevJobFinal(job)) ? 3_000 : 15_000;

    const routeJobId =
      Number(
        Array.isArray(route.query.job) ? route.query.job[0] : route.query.job
      ) || 0;
    if (!jobsInitialized && !selectedJobId.value) {
      const initialJobId = routeJobId || drawDevJobs.value[0]?.id || 0;
      if (initialJobId && (routeJobId || !showComposer.value)) {
        await openDrawDevJob(initialJobId);
      }
    }
    jobsInitialized = true;
  } catch (error: any) {
    console.warn("[drawdev] 任务列表刷新失败", error?.message || error);
    nextPollMs = 30_000;
  } finally {
    jobsLoading.value = false;
    if (drawDevMounted) scheduleDrawDevJobsPoll(nextPollMs);
  }
}

function refreshDrawDevJobs(): Promise<void> {
  if (jobsRefreshPromise) return jobsRefreshPromise;
  const refresh = performDrawDevJobsRefresh();
  const trackedRefresh = refresh.finally(() => {
    if (jobsRefreshPromise === trackedRefresh) jobsRefreshPromise = null;
  });
  jobsRefreshPromise = trackedRefresh;
  return trackedRefresh;
}

function scheduleDrawDevJobsPoll(delayMs: number) {
  if (jobsPollTimer) clearTimeout(jobsPollTimer);
  jobsPollTimer = setTimeout(() => void refreshDrawDevJobs(), delayMs);
}

function isCurrentTaskDrawerRequest(
  requestGeneration: number,
  requestedPage: number
): boolean {
  return (
    requestGeneration === taskDrawerRequestGeneration &&
    taskDrawerOpen.value &&
    requestedPage === taskDrawerPage.value
  );
}

async function refreshAllDrawDevJobs() {
  const requestedPage = taskDrawerPage.value;
  const requestGeneration = ++taskDrawerRequestGeneration;
  taskDrawerLoading.value = true;
  try {
    const response = await listMyDrawDevJobs({
      view: "all",
      engine: engine.value,
      limit: TASK_PAGE_SIZE,
      offset: (requestedPage - 1) * TASK_PAGE_SIZE
    });
    const data = unwrapApi<DrawDevJobListResponse>(response);
    if (!isCurrentTaskDrawerRequest(requestGeneration, requestedPage)) return;
    allDrawDevJobs.value = data.items || [];
    taskDrawerTotal.value = data.total || 0;
    drawDevJobActiveCount.value = data.active_count || 0;
  } catch {
    if (isCurrentTaskDrawerRequest(requestGeneration, requestedPage)) {
      ElMessage.error("全部任务加载失败，请稍后重试");
    }
  } finally {
    if (isCurrentTaskDrawerRequest(requestGeneration, requestedPage)) {
      taskDrawerLoading.value = false;
    }
  }
}

function handleTaskDrawerOpenChange(open: boolean) {
  taskDrawerOpen.value = open;
  if (!open) {
    taskDrawerRequestGeneration += 1;
    taskDrawerLoading.value = false;
  }
}

async function openTaskDrawer() {
  handleTaskDrawerOpenChange(true);
  taskDrawerPage.value = 1;
  await refreshAllDrawDevJobs();
}

async function changeTaskDrawerPage(page: number) {
  taskDrawerPage.value = page;
  await refreshAllDrawDevJobs();
}

async function refreshTaskListsAfterAction() {
  const inFlightRefresh = jobsRefreshPromise;
  if (inFlightRefresh) await inFlightRefresh;
  await refreshDrawDevJobs();
  if (taskDrawerOpen.value) await refreshAllDrawDevJobs();
}

async function cancelQueuedDrawDevJob(
  job: Pick<DrawDevFullJobSummary, "id" | "status">
) {
  if (job.status !== "queued") {
    ElMessage.warning("只有仍在排队的任务可以取消，已刷新最新状态");
    await refreshTaskListsAfterAction();
    return;
  }
  try {
    await ElMessageBox.confirm(
      "只取消排队任务，不会启动出图。是否继续？",
      "取消任务",
      {
        type: "warning",
        confirmButtonText: "取消排队任务",
        cancelButtonText: "返回"
      }
    );
  } catch {
    return;
  }
  try {
    await cancelDrawDevJob(job.id);
    ElMessage.success("排队任务已取消");
    await refreshTaskListsAfterAction();
  } catch (error: unknown) {
    const response = (error as { response?: { status?: number } }).response;
    if (response?.status === 409) {
      ElMessage.warning("任务已开始执行，不能取消，已刷新最新状态");
      await refreshTaskListsAfterAction();
      return;
    }
    ElMessage.error("取消任务失败，请刷新后重试");
  }
}

async function cancelSelectedQueuedJob() {
  if (!selectedJob.value) return;
  await cancelQueuedDrawDevJob(selectedJob.value);
}

async function dismissTerminalDrawDevJob(job: DrawDevFullJobSummary) {
  if (!isDrawDevJobFinal(job)) {
    ElMessage.warning("任务仍在进行中，暂时不能移除");
    await refreshTaskListsAfterAction();
    return;
  }
  const confirmation =
    job.status === "succeeded"
      ? "只从任务列表移除，正式历史和图片仍会保留。"
      : "移除后将清理该任务的原图、参数和过程文件，无法恢复。";
  try {
    await ElMessageBox.confirm(confirmation, "从列表移除", {
      type: "warning",
      confirmButtonText: "确认移除",
      cancelButtonText: "取消"
    });
  } catch {
    return;
  }
  try {
    const response = await dismissDrawDevJob(job.id);
    const result = unwrapApi<{ success: boolean; cleanup_pending: boolean }>(
      response
    );
    if (result.cleanup_pending) {
      ElMessage.info("任务已从列表隐藏，部分文件将在后台继续清理");
    } else {
      ElMessage.success("任务已从列表移除");
    }
    if (selectedJobId.value === job.id && job.status !== "succeeded") {
      invalidateTaskSelection();
      selectedJobId.value = null;
      resetSelectedTaskView();
    }
    await refreshTaskListsAfterAction();
  } catch (error: unknown) {
    const response = (error as { response?: { status?: number } }).response;
    if (response?.status === 409) {
      ElMessage.warning("任务状态已变化，暂时不能移除，已刷新最新状态");
      await refreshTaskListsAfterAction();
      return;
    }
    ElMessage.error("移除任务失败，请刷新后重试");
  }
}

async function prepareManualRetry(job: DrawDevFullJobSummary) {
  handleTaskDrawerOpenChange(false);
  if (selectedJobId.value !== job.id || images.value.length === 0) {
    await openDrawDevJob(job.id);
  }
  if (selectedJobId.value !== job.id) return;
  if (images.value.length === 0) {
    ElMessage.error("任务原图加载失败，请刷新后重试");
    return;
  }
  clearPendingDrawDevRequest();
  pendingRequestKey = "";
  pendingRequestFingerprint = "";
  abandonSelectedTaskForComposer();
  showComposer.value = true;
  streaming.value = false;
  subPhase.value = null;
  live.error = null;
  ElMessage.info("已恢复原任务资料，请确认后重新生成");
}

// ─────────────────────────── 第二步:出图(自动接力 / 重出整套)───────────────────────────
function handleImagesEvent(ev: DrawDevImagesEvent, runGeneration: number) {
  if (runGeneration !== imagesStreamGeneration) return;
  switch (ev.type) {
    case "start":
      batchId.value = ev.batch_id || "";
      break;
    case "image": {
      const role = ev.role;
      const slot =
        gallery[role] ||
        (gallery[role] = { ok: false, loading: false, blobUrl: null });
      slot.ok = ev.ok;
      slot.attempts = ev.attempts;
      slot.error = ev.error || null;
      if (ev.ok && ev.url) {
        slot.loading = true;
        // fire-and-forget:不在同步事件里 await,保证 NDJSON reader 继续渐进读
        loadDrawDevLiveBlob(ev.url)
          .then(blob => {
            if (runGeneration !== imagesStreamGeneration) return;
            const u = URL.createObjectURL(blob);
            blobUrls.push(u);
            slot.blobUrl = u;
            slot.loading = false;
          })
          .catch(() => {
            if (runGeneration !== imagesStreamGeneration) return;
            slot.loading = false;
            slot.error = "图片加载失败";
          });
      } else {
        slot.loading = false;
      }
      break;
    }
    case "persisted":
      live.historyId = ev.history.id;
      emit("persisted", ev.history);
      break;
    case "warning":
      break;
    case "error":
      live.error = {
        error_type: (ev as any).error_type,
        message: (ev as any).message,
        user_hint: (ev as any).user_hint
      };
      break;
    case "done":
      break;
  }
}

async function runImages() {
  if (images.value.length === 0 || !hasPrompts.value) return;
  const prompts = live.prompts.map(p => ({
    role: p.role,
    prompt_en: (p.prompt_en || "").trim()
  }));
  if (prompts.some(p => !p.prompt_en)) {
    ElMessage.warning("有空的提示词,无法出图");
    streaming.value = false;
    subPhase.value = null;
    stopTimer();
    return;
  }
  imagesCtl?.abort();
  const runGeneration = ++imagesStreamGeneration;
  clearGallery();
  // 预置 N 个槽位(随 prompts 数量)→ 立即显示骨架
  for (const p of prompts) {
    gallery[p.role] = { ok: false, loading: true, blobUrl: null };
  }
  live.error = null;
  live.historyId = null;
  streaming.value = true;
  subPhase.value = "images";
  startTimer();

  const md: MegaPromptMetadata = live.metadata || {
    palette_hint: "",
    lighting_hint: "",
    material_hint: "",
    style_anchor: "",
    product_name_en: ""
  };

  const controller = drawDevImagesStream(
    {
      image: requestImages()[0],
      images: requestImages(),
      prompts,
      context: {
        product_name: productName.value.trim(),
        dimensions: dimensions.value.trim(),
        analysis_en: live.analysisEn,
        analysis_cn: live.analysisCn,
        metadata: md,
        competitor_url: competitorUrl.value.trim() || null,
        competitor_insights: live.competitorInsights,
        competitor_insights_cn: live.competitorInsightsCn
      }
    },
    ev => handleImagesEvent(ev, runGeneration)
  );
  imagesCtl = controller;

  try {
    await controller.done;
    if (runGeneration !== imagesStreamGeneration) return;
    if (!live.error) {
      const ok = Object.values(gallery).filter(s => s.ok).length;
      if (ok > 0) ElMessage.success(`已出图 ${ok}/${prompts.length} 张`);
      else ElMessage.warning("本次未出成功的图,可重试");
    }
  } catch (e: any) {
    if (runGeneration !== imagesStreamGeneration) return;
    live.error = {
      error_type: "STREAM_READ_ERROR",
      message: e?.message || "流读取失败"
    };
  } finally {
    if (runGeneration !== imagesStreamGeneration) return;
    streaming.value = false;
    subPhase.value = null;
    // 收尾把仍 loading 但没成功的槽位标失败
    for (const s of Object.values(gallery)) {
      if (s.loading && !s.blobUrl) {
        s.loading = false;
        if (!s.error) s.error = s.ok ? "图片加载超时" : "未出图";
      }
    }
    stopTimer();
    if (imagesCtl === controller) imagesCtl = null;
  }
}

function cancelStream() {
  if (imagesCtl) {
    imagesCtl.abort();
    imagesCtl = null;
    imagesStreamGeneration += 1;
    streaming.value = false;
    subPhase.value = null;
    stopTimer();
    ElMessage.info("已取消");
  }
}
function editParams() {
  if (streaming.value) cancelStream();
  abandonSelectedTaskForComposer();
  showComposer.value = true;
}
function resetAll() {
  invalidateTaskSelection();
  pendingInitialInput.value = null;
  selectedJobId.value = null;
  resetSelectedTaskView();
  clearPendingDrawDevRequest();
  pendingRequestKey = "";
  pendingRequestFingerprint = "";
  showComposer.value = false;
}

function startBlankDrawDevTask() {
  resetAll();
  showComposer.value = true;
}

function copyPrompt(p: DrawDevRole) {
  if (p.prompt_en) copy(p.prompt_en, `已复制「${roleLabel(p.role)}」提示词`);
}

// ── chips / 文本 ──
const metaChips = computed(() => {
  const m = live.metadata;
  if (!m) return [];
  const cn = live.metadataCn;
  const pick = (en: string, c?: string) => (c && c.trim() ? c : en);
  return [
    { k: "PALETTE", v: pick(m.palette_hint, cn?.palette_hint) },
    { k: "LIGHTING", v: pick(m.lighting_hint, cn?.lighting_hint) },
    { k: "MATERIAL", v: pick(m.material_hint, cn?.material_hint) },
    { k: "STYLE", v: pick(m.style_anchor, cn?.style_anchor) }
  ].filter(c => !!c.v);
});
const titleName = computed(
  () =>
    live.metadata?.product_name_en ||
    productName.value ||
    primaryImage.value?.filename ||
    ""
);
const analysisText = computed(() => live.analysisCn || live.analysisEn || "");
const competitorInsightsText = computed(
  () => live.competitorInsightsCn || live.competitorInsights || ""
);

// ── 左侧进度 ──
type StageState = "pending" | "active" | "done" | "failed";
const stages = computed<
  Record<"vision" | "competitor" | "prompts" | "images", StageState>
>(() => {
  const detailedStage = activeProgress.value?.stage || "";
  if (detailedStage) {
    const competitorActive =
      detailedStage === "planning.researching_competitor";
    const inspecting =
      detailedStage === "planning.preparing" ||
      detailedStage === "planning.waiting" ||
      detailedStage === "planning.inspecting_sources" ||
      competitorActive;
    const planning = detailedStage.startsWith("planning.") && !inspecting;
    const generating =
      detailedStage.startsWith("generation.") ||
      detailedStage.startsWith("portal.");
    // 结局只看任务状态:live.error 还装「状态拉取失败」这种一过性错误,任务其实还在跑。
    const status = selectedJob.value?.status;
    return settleDrawDevStages(
      {
        vision: competitorActive ? "pending" : inspecting ? "active" : "done",
        competitor: competitorActive
          ? "active"
          : inspecting
            ? "pending"
            : "done",
        prompts: planning ? "active" : generating ? "done" : "pending",
        images:
          detailedStage === "generation.completed"
            ? "done"
            : generating
              ? "active"
              : "pending"
      },
      status === "succeeded"
        ? "succeeded"
        : status === "failed" || status === "cancelled"
          ? "failed"
          : "running"
    );
  }
  const err = !!live.error;
  const visionArrived = !!(live.analysisEn || live.analysisCn);
  const compArrived = !!live.competitor;
  const promptsArrived = hasPrompts.value;
  const imgArrived = hasImages.value;
  const imgOk = Object.values(gallery).filter(s => s.ok).length;
  const imgDone = imgArrived && !imagingActive.value;

  const vision: StageState = visionArrived
    ? "done"
    : promptingActive.value
      ? "active"
      : err
        ? "failed"
        : "pending";

  const competitor: StageState = !hasCompetitor.value
    ? "done"
    : compArrived
      ? "done"
      : !visionArrived
        ? "pending"
        : promptingActive.value
          ? "active"
          : "done";

  const prompts: StageState = promptsArrived
    ? "done"
    : !visionArrived
      ? "pending"
      : promptingActive.value
        ? "active"
        : err
          ? "failed"
          : "pending";

  const images: StageState = imagingActive.value
    ? "active"
    : imgDone
      ? imgOk > 0
        ? "done"
        : "failed"
      : "pending";

  return { vision, competitor, prompts, images };
});

const imagingProgress = computed(() => {
  const slots = Object.values(gallery);
  const arrived = slots.filter(s => s.ok || s.error).length;
  return { arrived, total: slots.length || live.prompts.length };
});

/** 已加载(可看可下载)的产出图 — 灯箱 / 下载整套 都用它,按 prompts 顺序 */
const loadedShots = computed(() =>
  live.prompts
    .filter(p => !!gallery[p.role]?.blobUrl)
    .map(p => ({
      role: p.role,
      label: roleLabel(p.role),
      url: gallery[p.role]!.blobUrl as string,
      prompt: p.prompt_en
    }))
);

function openLightbox(role: string) {
  const i = loadedShots.value.findIndex(s => s.role === role);
  if (i >= 0) {
    lightboxIndex.value = i;
    lightboxOpen.value = true;
  }
}

/** 一键下载整套图 — 逐张触发 <a download>(220ms 间隔,浏览器可能提示允许多文件) */
function downloadAll() {
  loadedShots.value.forEach((s, i) => {
    setTimeout(() => {
      const a = document.createElement("a");
      a.href = s.url;
      a.download = `${s.role}.png`;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }, i * 220);
  });
}

/** 每张图下方折叠的提示词 — 展开/收起 */
function togglePrompt(role: string) {
  openPrompts[role] = !openPrompts[role];
}

/** 每张图重绘中标记(按 role,可并发多张;灯箱 / gallery 据此显示进度)*/
const busyRoles = computed(() =>
  Object.keys(regenning).filter(r => regenning[r])
);

/** 灯箱里「涂蒙版 + 改提示词」重绘单张 → 调 /draw-dev/edit,后台进行(不阻塞浏览),成功就地换图 */
async function onRegenerate(p: {
  role: string;
  prompt: string;
  mask: string | null;
  quality: string;
}) {
  const slot = gallery[p.role];
  if (!slot?.blobUrl || regenning[p.role]) return;
  const operationGeneration = selectionGeneration;
  const operationJobId = selectedJobId.value;
  regenning[p.role] = true;
  ElMessage.info(
    `已提交「${roleLabel(p.role)}」重绘,约 30 秒–2 分钟,可继续看别的图,完成自动更新`
  );
  try {
    const imgB64 = await blobUrlToBase64(slot.blobUrl);
    if (!isCurrentUiGeneration(operationGeneration, operationJobId)) return;
    const resp: any = await editDrawDevImage({
      image: { base64: imgB64, filename: `${p.role}.png` },
      prompt: p.prompt,
      mask: p.mask ? { base64: p.mask, filename: "mask.png" } : undefined,
      quality: p.quality,
      history_id: live.historyId ?? undefined,
      role: p.role
    });
    if (!isCurrentUiGeneration(operationGeneration, operationJobId)) return;
    const data = resp?.data ?? resp;
    const b64 = data?.image_b64;
    if (b64) {
      const newUrl = base64ToBlobUrl(b64);
      blobUrls.push(newUrl);
      if (slot.blobUrl) {
        try {
          URL.revokeObjectURL(slot.blobUrl);
        } catch {
          /* ignore */
        }
      }
      slot.blobUrl = newUrl;
      slot.ok = true;
      slot.error = null;
      const pr = live.prompts.find(x => x.role === p.role);
      if (pr) pr.prompt_en = p.prompt;
      ElMessage.success(`「${roleLabel(p.role)}」已重绘完成`);
    } else {
      ElMessage.error("重绘未返回图片");
    }
  } catch (e: any) {
    if (!isCurrentUiGeneration(operationGeneration, operationJobId)) return;
    const detail = e?.response?.data?.detail ?? e?.response?.data;
    ElMessage.error(
      detail?.message || detail?.user_hint || e?.message || "重绘失败,请重试"
    );
  } finally {
    if (isCurrentUiGeneration(operationGeneration, operationJobId)) {
      delete regenning[p.role];
    }
  }
}

// ─────────────────────────── 重出整套(改风格锚点,复用同一套图)───────────────────────────
/** 改 5 锚点 + hint → /draw-dev/regenerate 复用同一套角色重写 prompt(仅 composer),拿到即接力出图 */
async function doRegenerateDrawDev(p: {
  metadata: MegaPromptMetadata;
  hint: string;
}) {
  if (!live.analysisEn) {
    regenError.value = "缺少产品分析(analysis),无法重出 —— 请先完整生成一次";
    return;
  }
  if (live.prompts.length === 0) {
    regenError.value = "缺少上一轮提示词,无法复用重出";
    return;
  }
  const operationGeneration = selectionGeneration;
  const operationJobId = selectedJobId.value;
  // 取消进行中的流,避免和重出后的出图打架
  imagesCtl?.abort();
  imagesCtl = null;
  imagesStreamGeneration += 1;
  regenerating.value = true;
  regenError.value = null;
  let ok = false;
  try {
    const resp: any = await regenerateDrawDevPrompts({
      product_name: productName.value.trim(),
      dimensions: dimensions.value.trim() || undefined,
      analysis_en: live.analysisEn,
      metadata: p.metadata,
      hint: p.hint || undefined,
      roles: live.prompts.map(x => x.role)
    });
    if (!isCurrentUiGeneration(operationGeneration, operationJobId)) return;
    const data = resp?.data ?? resp;
    const newPrompts = (data.prompts || [])
      .map((x: any) => ({ role: x.role, prompt_en: x.prompt_en }))
      .filter((x: any) => x.role && x.prompt_en);
    if (!newPrompts.length) {
      regenError.value = "重出未返回可用提示词,请重试";
      return;
    }
    live.prompts = newPrompts;
    live.metadata = data.metadata || live.metadata;
    if (data.metadata_cn) live.metadataCn = data.metadata_cn;
    ok = true;
    ElMessage.success("已按新锚点重出提示词,开始出图");
  } catch (e: any) {
    if (!isCurrentUiGeneration(operationGeneration, operationJobId)) return;
    const detail = e?.response?.data?.detail ?? e?.response?.data;
    regenError.value =
      detail?.user_hint ||
      detail?.message ||
      (typeof detail === "string" ? detail : "") ||
      e?.message ||
      "重出失败,请重试";
  } finally {
    if (isCurrentUiGeneration(operationGeneration, operationJobId)) {
      regenerating.value = false;
    }
  }
  // 拿到新 prompts → 接力第二步出图(runImages 用 live.prompts + live.metadata)
  if (ok && isCurrentUiGeneration(operationGeneration, operationJobId)) {
    await runImages();
  }
}

const stepHeadline = computed<{ num: string; label: string }>(() => {
  if (activeProgress.value) {
    const { current, total, message } = activeProgress.value;
    return {
      num:
        total > 1 || current > 0
          ? `${current}/${total}`
          : activeProgressWaiting.value
            ? "规划中"
            : "进行中",
      label: activeProgressWaiting.value ? activeProgressLabel.value : message
    };
  }
  if (imagingActive.value) {
    const { arrived, total } = imagingProgress.value;
    return { num: "出图", label: `用提示词出图 ${arrived}/${total}…` };
  }
  const s = stages.value;
  const total = hasCompetitor.value ? 4 : 3;
  if (s.vision !== "done")
    return { num: `STEP 1/${total}`, label: "分析产品图像" };
  if (hasCompetitor.value && s.competitor !== "done")
    return { num: `STEP 2/${total}`, label: "抓取竞品卖点" };
  return {
    num: `STEP ${hasCompetitor.value ? 3 : 2}/${total}`,
    label: "生成套图提示词"
  };
});

onMounted(() => {
  drawDevMounted = true;
  stopPresence = registerFocusedDrawDevPage(engine.value);
  void refreshDrawDevJobs();
  if (engine.value === "vnext") {
    progressClockTimer = setInterval(
      () => (progressClock.value = Date.now()),
      1_000
    );
    void fetchDrawDevCapabilities()
      .then(response => {
        const capabilities = (response as any).data ?? response;
        vnextAvailable.value = capabilities.vnext_available === true;
      })
      .catch(() => {
        vnextAvailable.value = false;
      });
  }
});

onBeforeUnmount(() => {
  drawDevMounted = false;
  invalidateTaskSelection();
  imagesCtl?.abort();
  imagesCtl = null;
  imagesStreamGeneration += 1;
  stopTimer();
  if (autofilledTimer) clearTimeout(autofilledTimer);
  if (skuSearchTimer) clearTimeout(skuSearchTimer);
  if (jobsPollTimer) clearInterval(jobsPollTimer);
  jobsPollTimer = null;
  if (progressClockTimer) clearInterval(progressClockTimer);
  progressClockTimer = null;
  stopPresence?.();
  stopPresence = null;
  revokeBlobs();
});
</script>

<template>
  <section class="mega">
    <DrawDevTaskQueue
      :recent-jobs="drawDevJobs"
      :all-jobs="allDrawDevJobs"
      :selected-job-id="selectedJobId"
      :loading="jobsLoading"
      :drawer-loading="taskDrawerLoading"
      :drawer-open="taskDrawerOpen"
      :total="taskDrawerTotal"
      :active-count="drawDevJobActiveCount"
      :page="taskDrawerPage"
      :page-size="TASK_PAGE_SIZE"
      @create="startBlankDrawDevTask"
      @select="selectDrawDevJob"
      @cancel="cancelQueuedDrawDevJob"
      @dismiss="dismissTerminalDrawDevJob"
      @retry="prepareManualRetry"
      @open-all="openTaskDrawer"
      @update:drawer-open="handleTaskDrawerOpenChange"
      @page-change="changeTaskDrawerPage"
    />

    <Transition name="composer-flip" mode="out-in">
      <!-- ═══════════ COMPOSER (新建或编辑参数) ═══════════ -->
      <section
        v-if="canvasState === 'composer'"
        key="composer"
        class="composer"
      >
        <header class="cmp-head">
          <span class="cmp-eyebrow">{{
            engine === "vnext" ? "套图直出 测试版" : "套图直出"
          }}</span>
          <span class="cmp-eyebrow-pipe mono">·</span>
          <span class="cmp-eyebrow-sub">{{
            engine === "vnext"
              ? "新版出图流程，生成后可审核、续改与交付"
              : "主图识别，参考图只用于最终出图；自动直出整套套图"
          }}</span>
          <span class="cmp-eyebrow-spacer" />
          <span v-if="engine === 'legacy'" class="cmp-eyebrow-time mono"
            >~2-4MIN</span
          >
        </header>

        <div v-if="live.error" class="mp-err">
          <span class="mp-err-tag mono">{{ live.error.error_type }}</span>
          <span class="mp-err-text">{{
            live.error.user_hint || live.error.message
          }}</span>
          <button
            v-if="canRetry"
            class="mp-err-retry"
            type="button"
            @click="doGeneratePrompts"
          >
            重试
          </button>
        </div>

        <div class="cmp-body">
          <div class="cmp-image">
            <UploadCard
              v-model="images"
              multiple
              :max-files="6"
              :disabled="streaming"
              @image-loaded="onImageLoaded"
            />
          </div>

          <div class="cmp-form">
            <div class="cmp-panel-title">产品信息</div>

            <!-- 测试版被服务端开关挡住时常驻说明(STYLE.md §4.3「能力被开关挡住时的常驻提示」) -->
            <div
              v-if="engine === 'vnext' && vnextAvailable === false"
              class="cmp-gate"
              role="note"
            >
              <IconifyIconOffline class="cmp-gate-icon" icon="ph/info" />
              <span>
                <b>测试版暂未开放，现在提交不了。</b
                >新版出图服务还没接通，正式出图请用「套图直出」。
              </span>
            </div>

            <!-- 领星 SKU:可选捷径。不碰它时,下面传图 + 手打品名的流程零改动。 -->
            <label class="cmp-label"
              >领星 SKU <span class="cmp-label-opt">可选</span></label
            >
            <div v-if="pickedSku" class="sku-chip">
              <img
                v-if="pickedSku.picUrl"
                :src="pickedSku.picUrl"
                alt=""
                class="sku-chip-img"
              />
              <span v-else class="sku-chip-img sku-chip-img--empty mono"
                >无图</span
              >
              <span class="sku-chip-text">
                <span class="sku-chip-code mono">{{ pickedSku.sku }}</span>
                <span class="sku-chip-name">{{ pickedSku.productName }}</span>
              </span>
              <button
                class="sku-chip-clear"
                type="button"
                aria-label="清除已选 SKU"
                @click="resetSkuPicker"
              >
                ✕
              </button>
            </div>
            <div v-else class="sku-field">
              <div class="cmp-input-wrap">
                <input
                  v-model="skuKeyword"
                  type="text"
                  class="cmp-input"
                  placeholder="输入领星 SKU"
                  maxlength="120"
                  role="combobox"
                  aria-label="领星 SKU 搜索"
                  :aria-expanded="skuMenuOpen"
                  :disabled="streaming || skuLoading"
                  @input="onSkuInput"
                  @keydown.down.prevent="moveSkuActive(1)"
                  @keydown.up.prevent="moveSkuActive(-1)"
                  @keydown.enter.stop.prevent="onSkuEnter"
                  @keydown.esc="closeSkuMenu"
                  @blur="closeSkuMenu"
                />
                <span
                  v-if="skuSearching || skuLoading"
                  class="sku-busy mono"
                  aria-hidden="true"
                  >···</span
                >
              </div>
              <!-- 浮层:绝对定位,不撑高面板,下面的字段一格不动 -->
              <div v-if="skuMenuOpen" class="sku-menu" role="listbox">
                <div v-if="skuError" class="sku-menu-msg is-err">
                  {{ skuError }}
                </div>
                <template v-else-if="skuSuggestions.length">
                  <button
                    v-for="(s, i) in skuSuggestions"
                    :key="s.sku"
                    type="button"
                    class="sku-opt"
                    :class="{ 'is-active': i === skuActiveIndex }"
                    role="option"
                    :aria-selected="i === skuActiveIndex"
                    @mouseenter="skuActiveIndex = i"
                    @mousedown.prevent="pickSku(s.sku)"
                  >
                    <img
                      v-if="s.picUrl"
                      :src="s.picUrl"
                      alt=""
                      class="sku-opt-img"
                      loading="lazy"
                    />
                    <span v-else class="sku-opt-img is-empty mono">无图</span>
                    <span class="sku-opt-text">
                      <span class="sku-opt-code mono">{{ s.sku }}</span>
                      <span class="sku-opt-name">{{
                        s.productName || "—"
                      }}</span>
                    </span>
                  </button>
                </template>
                <div v-else-if="!skuSearching" class="sku-menu-msg">
                  没搜到这个 SKU
                </div>
              </div>
            </div>

            <label class="cmp-label">产品名称</label>
            <div
              class="cmp-input-wrap"
              :class="{ 'is-autofilled': autofilled }"
            >
              <input
                v-model="productName"
                type="text"
                class="cmp-input"
                placeholder="产品名称"
                maxlength="200"
              />
              <span v-if="productName" class="cmp-counter mono"
                >{{ productName.length }}<i>/200</i></span
              >
            </div>
            <label class="cmp-label"
              >尺寸 <span class="cmp-label-opt">可选</span></label
            >
            <div class="cmp-input-wrap">
              <input
                v-model="dimensions"
                type="text"
                class="cmp-input"
                placeholder="尺寸(不填则不出尺寸图)"
                maxlength="500"
                @keyup.enter="doGeneratePrompts"
              />
            </div>
            <label class="cmp-label"
              >竞品链接 <span class="cmp-label-opt">可选</span></label
            >
            <div class="cmp-input-wrap">
              <input
                v-model="competitorUrl"
                type="text"
                class="cmp-input"
                placeholder="竞品链接 / ASIN"
                maxlength="2000"
                @keyup.enter="doGeneratePrompts"
              />
            </div>
            <!-- 采购资料:纯展示,供人点开找素材。不进任何出图请求体。 -->
            <div v-if="hasPurchaseInfo" class="purchase-brief">
              <div class="purchase-brief-head">
                <span class="purchase-brief-title">采购资料</span>
                <span class="purchase-brief-tag">不参与出图</span>
              </div>
              <div
                v-for="(row, i) in purchaseRows"
                :key="`${row.sku}-${i}`"
                class="purchase-entry"
              >
                <div v-if="row.sku" class="purchase-entry-sku mono">
                  {{ row.sku }}
                </div>
                <div v-if="row.option" class="purchase-row">
                  <span class="purchase-key">采购选项</span>
                  <span class="purchase-val">{{ row.option }}</span>
                </div>
                <div v-if="row.showUrl" class="purchase-row">
                  <span class="purchase-key">采购链接</span>
                  <a
                    class="purchase-val purchase-link"
                    :href="row.url"
                    target="_blank"
                    rel="noopener noreferrer"
                    >{{ skuPurchaseUrlLabel(row.url) }} ↗</a
                  >
                </div>
              </div>
            </div>

            <!-- 领星质检图:展示 + 一键加为参考图。不自动进作图区。 -->
            <div v-if="qcFileIds.length" class="qc-brief">
              <div class="qc-brief-head">
                <span class="qc-brief-title">质检图</span>
                <span class="qc-brief-count mono"
                  >{{ qcFileIds.length }} 张</span
                >
                <span v-if="qcHiddenCount" class="qc-brief-note"
                  >领星共 {{ qcTotalCount }} 张,另
                  {{ qcHiddenCount }} 张取不到</span
                >
              </div>
              <div class="qc-thumbs">
                <div v-for="fid in qcFileIds" :key="fid" class="qc-thumb">
                  <img
                    v-if="qcThumbs[fid]"
                    :src="qcThumbs[fid]"
                    alt=""
                    class="qc-thumb-img"
                    @click="openQcImage(fid)"
                  />
                  <span v-else class="qc-thumb-img is-loading mono">
                    {{ qcLoadingIds.includes(fid) ? "···" : "×" }}
                  </span>
                  <button
                    v-if="qcThumbs[fid]"
                    class="qc-thumb-add"
                    type="button"
                    :disabled="streaming"
                    @click="addQcImageAsReference(fid)"
                  >
                    ＋ 参考图
                  </button>
                </div>
              </div>
            </div>

            <div class="cmp-action">
              <button
                class="cmp-submit"
                :disabled="!canSubmit"
                @click="doGeneratePrompts"
              >
                <span class="cmp-submit-text">{{
                  submitting
                    ? "正在提交…"
                    : engine === "vnext"
                      ? "生成测试版套图"
                      : "生成套图"
                }}</span>
                <span class="cmp-submit-arrow mono">→</span>
              </button>
              <button
                v-if="
                  images.length ||
                  productName ||
                  dimensions ||
                  competitorUrl ||
                  pickedSku
                "
                class="cmp-reset"
                @click="resetAll"
              >
                清空
              </button>
            </div>
          </div>
        </div>
      </section>

      <section
        v-else-if="canvasState === 'restoring'"
        key="restoring"
        class="task-state task-state--restoring"
        aria-live="polite"
      >
        <span class="task-state__eyebrow mono">TASK STATUS</span>
        <h2>正在读取任务状态…</h2>
        <p>正在安全恢复该任务的图片与进度，请稍候。</p>
      </section>

      <section
        v-else-if="canvasState === 'queued'"
        key="queued"
        class="task-state task-state--queued"
        aria-live="polite"
      >
        <div class="task-state__product">
          <img
            v-if="primaryImage?.preview"
            :src="primaryImage.preview"
            :alt="titleName"
          />
          <div v-else class="task-state__image-empty mono">NO IMAGE</div>
          <div class="task-state__product-copy">
            <span class="task-state__eyebrow mono">QUEUED · 排队等待</span>
            <h2>{{ titleName }}</h2>
            <p class="mono">{{ primaryImage?.filename || "正在读取原图" }}</p>
          </div>
        </div>

        <p class="task-state__summary">
          {{
            selectedJob ? describeDrawDevJob(selectedJob) : "正在读取排队信息…"
          }}
        </p>

        <dl class="task-state__facts">
          <div>
            <dt>当前排位</dt>
            <dd>
              {{ selectedJob?.position ? `#${selectedJob.position}` : "—" }}
            </dd>
          </div>
          <div>
            <dt>前方任务</dt>
            <dd>{{ selectedJob?.ahead_count || 0 }}</dd>
          </div>
          <div>
            <dt>已等待</dt>
            <dd>
              {{ formatDrawDevDuration(selectedJob?.queued_for_seconds || 0) }}
            </dd>
          </div>
        </dl>

        <div class="task-state__footer">
          <p class="task-state__notice">
            开始执行后可离开页面，后台会继续运行；真实进度将在这里持续更新。
          </p>
          <button
            class="task-state__cancel"
            type="button"
            @click="cancelSelectedQueuedJob"
          >
            取消排队任务
          </button>
        </div>
      </section>

      <!-- ═══════════ RESULT GRID (streaming / done) ═══════════ -->
      <div
        v-else
        key="result"
        class="result-grid"
        :class="{ 'is-vnext': engine === 'vnext' }"
        :data-state="outputState"
      >
        <!-- ─── 左侧 sticky 侧栏 ─── -->
        <aside class="stream-side">
          <div class="ss-image">
            <img
              v-if="primaryImage?.preview"
              :src="primaryImage.preview"
              :alt="titleName"
            />
            <div v-else class="ss-image-empty mono">NO IMAGE</div>
            <span class="ss-image-badge" :data-state="outputState">
              <span v-if="outputState === 'streaming'" class="live-dot" />
              <span class="mono">{{
                outputState === "streaming"
                  ? `T+${elapsed}S`
                  : outputState === "failed"
                    ? "FAILED"
                    : outputState === "cancelled"
                      ? "CANCELLED"
                      : "DONE"
              }}</span>
            </span>
            <span v-if="images.length > 1" class="ss-image-count mono"
              >+{{ images.length - 1 }} REF</span
            >
          </div>

          <div class="ss-name">
            <div class="ss-name-text">{{ titleName }}</div>
            <div class="ss-name-sub mono">{{ primaryImage?.filename }}</div>
            <div v-if="images.length > 1" class="ss-name-dim mono">
              参考图 {{ images.length - 1 }} 张
            </div>
            <div v-if="dimensions" class="ss-name-dim mono">
              {{ dimensions }}
            </div>
          </div>

          <div
            v-if="outputState === 'streaming' && engine !== 'vnext'"
            class="ss-step-headline"
          >
            <span class="ss-step-num mono">{{ stepHeadline.num }}</span>
            <span class="ss-step-label">{{ stepHeadline.label }}</span>
          </div>

          <div
            v-if="
              outputState === 'streaming' &&
              activeProgress &&
              engine !== 'vnext'
            "
            class="ss-live-progress"
            aria-live="polite"
          >
            <div class="ss-live-progress__track">
              <span
                v-if="activeProgressPercent !== null"
                :style="{ width: `${activeProgressPercent}%` }"
              />
              <span v-else class="is-indeterminate" />
            </div>
            <div class="ss-live-progress__meta mono">
              <span>{{ activeProgressDetail }}</span>
              <span>{{ activeProgressMeta }}</span>
            </div>
          </div>

          <StepList
            v-if="engine === 'vnext'"
            :steps="vnextStepItems"
            class="vnext-steps"
          />
          <div v-else class="ss-progress">
            <div
              class="ss-progress-row"
              :data-active="stages.vision === 'active'"
            >
              <span class="ss-progress-label mono">VISION · 产品分析</span>
              <span class="sbar-dot" :data-state="stages.vision" />
            </div>
            <div
              v-if="hasCompetitor"
              class="ss-progress-row"
              :data-active="stages.competitor === 'active'"
            >
              <span class="ss-progress-label mono">COMPETITOR · 竞品</span>
              <span class="sbar-dot" :data-state="stages.competitor" />
            </div>
            <div
              class="ss-progress-row"
              :data-active="stages.prompts === 'active'"
            >
              <span class="ss-progress-label mono">
                {{ activeProgress ? "PLAN · 套图规划" : "PROMPTS · 提示词"
                }}<template v-if="hasPrompts">
                  {{ live.prompts.length }} 段</template
                >
              </span>
              <span class="sbar-dot" :data-state="stages.prompts" />
            </div>
            <div
              class="ss-progress-row"
              :data-active="stages.images === 'active'"
            >
              <span class="ss-progress-label mono">
                IMAGES · 出图<template
                  v-if="activeProgress?.stage.startsWith('generation.')"
                >
                  {{ activeProgress.current }}/{{
                    activeProgress.total
                  }}</template
                ><template v-else-if="hasImages">
                  {{ imagingProgress.arrived }}/{{
                    imagingProgress.total
                  }}</template
                >
              </span>
              <span class="sbar-dot" :data-state="stages.images" />
            </div>
          </div>

          <p v-if="engine === 'vnext' && streaming" class="vnext-side-note">
            可离开页面，任务会在后台继续。
          </p>
          <div v-else-if="engine !== 'vnext'" class="ss-status mono">
            <template v-if="outputState === 'streaming'"
              >STREAMING · T+{{ elapsed }}S</template
            >
            <template v-else-if="outputState === 'failed'"
              >FAILED · 任务失败</template
            >
            <template v-else-if="outputState === 'cancelled'"
              >CANCELLED · 已取消</template
            >
            <template v-else>DONE · 用时 {{ elapsed }}S</template>
          </div>

          <div class="ss-actions">
            <button
              class="sbar-btn sbar-btn-edit ss-btn-full"
              type="button"
              @click="editParams"
            >
              <span class="mono">✎</span>
              <span>编辑参数</span>
            </button>
            <button
              v-if="
                outputState === 'streaming' &&
                !selectedTaskRestoring &&
                imagesCtl
              "
              class="sbar-btn sbar-btn-stop ss-btn-full"
              type="button"
              @click="cancelStream"
            >
              <span class="mono">⏹</span>
              <span>停止</span>
            </button>
          </div>
        </aside>

        <!-- ─── 右侧阅读区 ─── -->
        <article class="reading reading-in-grid">
          <!-- 错误条 -->
          <div v-if="live.error && !vnextInterrupted" class="reading-err">
            <span class="re-tag mono">{{ live.error.error_type }}</span>
            <span class="re-text">{{
              live.error.user_hint || live.error.message
            }}</span>
            <button
              v-if="canRetry && !hasPrompts"
              class="re-retry"
              type="button"
              @click="doGeneratePrompts"
            >
              重试
            </button>
          </div>

          <NoticeBar
            v-if="vnextInterrupted"
            tone="warning"
            :title="
              selectedJob?.status === 'cancelled'
                ? '门户任务已取消'
                : '门户任务未完成'
            "
            class="vnext-feedback vnext-interruption"
          >
            <p>{{ live.error?.user_hint || live.error?.message }}</p>
            <p v-if="activeProgress">
              上次同步：{{ activeProgressLabel }}。这是中断前的记录，不能代表
              Draw 的最终结果。
            </p>
            <p>
              已显示的
              {{ loadedShots.length }}
              张图片仍可查看和下载；尚未同步的图片请先核对 Draw
              端已有结果，避免重复生成。
            </p>
            <p v-if="selectedJobDetail?.input_snapshot.vnext_project_id">
              Draw 项目：<span class="mono">{{
                selectedJobDetail.input_snapshot.vnext_project_id
              }}</span>
            </p>
          </NoticeBar>

          <SectionCard
            v-if="engine === 'vnext' && streaming"
            :title="activeProgressLabel"
            :subtitle="activeProgressDetail"
            class="vnext-feedback"
          >
            <template #extra>
              <StatusBadge :tone="progressTiming.stale ? 'warning' : 'brand'">
                {{ progressTiming.stale ? "等待响应" : "进行中" }}
              </StatusBadge>
            </template>
            <div class="vnext-feedback__times">
              <span v-if="progressTiming.stageSeconds !== null"
                >本步骤已用
                <b>{{
                  formatDrawDevDuration(progressTiming.stageSeconds)
                }}</b></span
              >
              <span>{{ activeProgressElapsed }}</span>
              <span v-if="activeProgressCount"
                >当前步骤 {{ activeProgressCount }}</span
              >
            </div>
            <div
              v-if="activeProgressPercent !== null"
              class="vnext-feedback__meter"
              role="progressbar"
              aria-label="当前步骤进度"
              :aria-valuenow="activeProgressPercent"
              :aria-valuemin="0"
              :aria-valuemax="100"
            >
              <span :style="{ width: `${activeProgressPercent}%` }" />
            </div>
            <p
              class="vnext-feedback__response"
              :class="{ 'is-stale': progressTiming.stale }"
              role="status"
            >
              {{ progressTiming.observationLabel }}
            </p>
            <template #footer>
              <span class="vnext-feedback__hint"
                >图片会逐张显示，自动检查和修图期间预览可能继续更新。可以离开页面，稍后回到「我的任务」查看。</span
              >
            </template>
          </SectionCard>

          <!-- metadata chips -->
          <details
            v-if="metaChips.length && engine === 'vnext'"
            class="vnext-style"
          >
            <summary>查看套图配色与风格</summary>
            <div class="mp-meta-chips">
              <span v-for="c in metaChips" :key="c.k" class="mp-chip">
                <span class="mp-chip-k">{{ c.k }}</span>
                <span class="mp-chip-v">{{ c.v }}</span>
              </span>
            </div>
          </details>
          <div v-else-if="metaChips.length" class="mp-meta">
            <span class="mp-meta-eyebrow mono"
              >STYLE ANCHORS · composer 选定风格</span
            >
            <div class="mp-meta-chips">
              <span v-for="c in metaChips" :key="c.k" class="mp-chip">
                <span class="mp-chip-k mono">{{ c.k }}</span>
                <span class="mp-chip-v">{{ c.v }}</span>
              </span>
            </div>
          </div>

          <!-- 重出整套(改风格锚点,复用同一套图;复用 mega 的重生成面板)-->
          <MegaRegeneratePanel
            v-if="live.metadata && !selectedJob"
            :metadata="live.metadata"
            :busy="regenerating"
            :disabled="streaming"
            :error="regenError"
            subtitle="改风格锚点 + 一句提示,复用同一套图重出(仅 composer,~1.5-2.5min)"
            submit-label="重出整套图"
            busy-label="重新组装中…(~1.5-2.5min)"
            foot-hint="5 个锚点逐字锁定贯穿每段;复用上一轮同一套角色;竞品洞察不参与(保留原值)。出完提示词自动接力出图。"
            progress-label="正在按新锚点重组提示词…"
            est-label="~1.5-2.5min"
            est-duration="120s"
            @regenerate="doRegenerateDrawDev"
          />

          <section
            v-if="sourceInspectionItems.length"
            class="inspection-feed"
            aria-live="polite"
          >
            <header class="inspection-feed__head">
              <div>
                <span class="inspection-feed__eyebrow mono">素材识别结果</span>
                <strong
                  >已经读完 {{ sourceInspectionItems.length }} 张素材</strong
                >
              </div>
              <span class="inspection-feed__count mono">
                {{ sourceInspectionItems.length }}/{{ sourceInspectionTotal }}
                已完成
              </span>
            </header>
            <div class="inspection-feed__grid">
              <article
                v-for="item in sourceInspectionItems"
                :key="item.source_number"
                class="inspection-card"
              >
                <div class="inspection-card__head">
                  <span class="inspection-card__index mono">
                    {{ String(item.source_number).padStart(2, "0") }}
                  </span>
                  <strong>{{ item.label }}</strong>
                  <span class="inspection-card__done mono">已识别</span>
                </div>
                <dl class="inspection-card__facts">
                  <template
                    v-for="fact in item.facts"
                    :key="`${item.source_number}-${fact.label}`"
                  >
                    <dt>{{ fact.label }}</dt>
                    <dd>{{ fact.value }}</dd>
                  </template>
                </dl>
                <p
                  v-if="item.uncertainties.length"
                  class="inspection-card__uncertainty"
                >
                  未确认：{{ item.uncertainties.join("；") }}
                </p>
              </article>
            </div>
          </section>

          <!-- 模型识别折叠 -->
          <section
            v-if="analysisText"
            class="mp-analysis"
            :class="{ open: showAnalysis }"
          >
            <button
              class="mp-analysis-bar"
              type="button"
              @click="showAnalysis = !showAnalysis"
            >
              <span class="mp-analysis-eyebrow mono">模型识别 · ANALYSIS</span>
              <span class="mp-analysis-hint"
                >点击查看视觉模型读到的产品卖点(仅审阅)</span
              >
              <span class="mp-analysis-spacer" />
              <span class="mp-analysis-toggle mono">{{
                showAnalysis ? "收起" : "展开"
              }}</span>
            </button>
            <pre v-if="showAnalysis" class="mp-analysis-body">{{
              analysisText
            }}</pre>
          </section>
          <div
            v-else-if="engine !== 'vnext' && promptingActive && !live.error"
            class="rs-progress"
            :class="{ 'is-live': !!activeProgress }"
            data-running="true"
          >
            <div class="rs-progress-head">
              <span class="rs-progress-label">{{
                activeProgress ? activeProgressLabel : "正在分析产品图像…"
              }}</span>
              <span class="rs-progress-time mono">{{
                activeProgress ? activeProgressMeta : "处理中"
              }}</span>
            </div>
            <p v-if="activeProgress" class="rs-progress-detail">
              {{ activeProgressDetail }}
            </p>
            <div class="rs-progress-track">
              <div class="rs-progress-fill" />
            </div>
          </div>

          <!-- 竞品洞察(紧跟模型识别下方)-->
          <section
            v-if="hasCompetitor && (competitorInsightsText || live.competitor)"
            class="mp-analysis"
            :class="{ open: showCompetitor }"
          >
            <button
              class="mp-analysis-bar"
              type="button"
              @click="showCompetitor = !showCompetitor"
            >
              <span class="mp-analysis-eyebrow mono"
                >竞品洞察 · COMPETITOR</span
              >
              <span class="mp-analysis-hint">
                <template v-if="live.competitor && live.competitor.ok">
                  {{ live.competitor.title || "已抓取竞品" }} ·
                  {{ live.competitor.bullets || 0 }} 卖点
                </template>
                <template v-else-if="live.competitor"
                  >未抓到竞品文字(已降级)</template
                >
                <template v-else>抓取中…</template>
              </span>
              <span class="mp-analysis-spacer" />
              <span
                v-if="competitorInsightsText"
                class="mp-analysis-toggle mono"
              >
                {{ showCompetitor ? "收起" : "展开" }}
              </span>
            </button>
            <pre
              v-if="showCompetitor && competitorInsightsText"
              class="mp-analysis-body"
              >{{ competitorInsightsText }}</pre
            >
          </section>

          <!-- 准备套图中占位(自动出图,不展示可编辑 prompt;prompt 出图后折在每张图下方)-->
          <div
            v-if="
              engine !== 'vnext' &&
              promptingActive &&
              analysisText &&
              !hasImages
            "
            class="rs-progress"
            data-running="true"
            style="--est-duration: 90s"
          >
            <div class="rs-progress-head">
              <span class="rs-progress-label">正在生成套图提示词…</span>
              <span class="rs-progress-time mono">~1-3min</span>
            </div>
            <div class="rs-progress-track">
              <div class="rs-progress-fill" />
            </div>
          </div>

          <!-- ═══ 提示词就绪 → 出图 交接条 ═══ -->
          <div
            v-if="hasPrompts && !vnextInterrupted"
            class="dd-handoff"
            :data-active="imagingActive"
          >
            <span class="dd-handoff-mark mono">✓</span>
            <span class="dd-handoff-text">
              <template v-if="engine === 'vnext'"
                >已确定 <b>{{ live.prompts.length }}</b> 张图片方案</template
              >
              <template v-else
                >已生成 <b>{{ live.prompts.length }}</b> 段提示词</template
              ><template v-if="engine === 'vnext' && streaming">
                · {{ activeProgressLabel }}</template
              ><template v-else-if="imagingActive">
                · 正在用提示词逐张出图</template
              ><template
                v-else-if="
                  engine === 'vnext' && selectedJob?.outcome === 'partial'
                "
              >
                · 图片已保存，部分仍待处理</template
              ><template v-else> · 出图完成</template>
            </span>
            <span class="dd-handoff-spacer" />
            <span v-if="hasImages" class="dd-handoff-count mono">
              <span v-if="imagingActive" class="live-dot" />
              {{
                engine === "vnext"
                  ? loadedShots.length
                  : imagingProgress.arrived
              }}/{{
                engine === "vnext" ? live.prompts.length : imagingProgress.total
              }}
            </span>
          </div>

          <!-- ═══ 出图 gallery ═══ -->
          <section
            v-if="hasImages || (engine === 'vnext' && hasPrompts)"
            class="dd-gallery-sec"
          >
            <header class="dd-sec-head">
              <span class="dd-sec-eyebrow mono">{{
                engine === "vnext" ? "图片预览" : "IMAGES · 出图结果"
              }}</span>
              <span class="dd-sec-hint">
                <template v-if="engine === 'vnext'">{{
                  imagingActive
                    ? "生成后立即预览，自动修图时会更新版本"
                    : vnextInterrupted
                      ? "门户已同步的预览，点图放大或下载"
                      : "点图放大或下载，修改与审核请在历史中查看"
                }}</template>
                <template v-else-if="imagingActive"
                  >出图中…完成即显示,点图放大</template
                >
                <template v-else
                  >点图可放大涂蒙版改 · 提示词折在图下 ·
                  可逐张/整套下载</template
                >
              </span>
              <span class="dd-sec-spacer" />
              <span class="dd-gallery-count mono"
                >{{ loadedShots.length }}/{{ live.prompts.length }}</span
              >
              <button
                v-if="!vnextInterrupted"
                class="mp-btn mp-btn-ghost"
                :disabled="streaming"
                title="换一套(重新跑提示词 + 自动出图)"
                @click="doGeneratePrompts"
              >
                重出整套
              </button>
              <button
                class="mp-btn mp-btn-primary"
                :disabled="loadedShots.length === 0"
                title="逐张触发下载;浏览器可能提示「允许下载多个文件」"
                @click="downloadAll"
              >
                <span class="mono">⤓</span>
                <span
                  >{{
                    engine === "vnext" && (streaming || vnextInterrupted)
                      ? "下载已显示图片"
                      : "下载整套图"
                  }}<template v-if="loadedShots.length"
                    >({{ loadedShots.length }})</template
                  ></span
                >
              </button>
            </header>
            <div class="dd-gallery">
              <figure
                v-for="(p, i) in live.prompts"
                :key="p.role"
                class="dd-shot"
                :data-state="
                  gallery[p.role]?.blobUrl
                    ? 'ok'
                    : gallery[p.role]?.error
                      ? 'failed'
                      : vnextInterrupted
                        ? 'unknown'
                        : 'loading'
                "
              >
                <div
                  v-if="gallery[p.role]?.blobUrl"
                  class="dd-shot-frame is-clickable"
                  role="button"
                  tabindex="0"
                  :title="`放大 ${roleLabel(p.role)}`"
                  @click="openLightbox(p.role)"
                  @keydown.enter="openLightbox(p.role)"
                >
                  <img
                    :src="gallery[p.role]!.blobUrl!"
                    :alt="roleLabel(p.role)"
                  />
                  <span class="dd-shot-overlay"
                    ><span class="dd-shot-zoom mono">⤢ 放大</span></span
                  >
                  <a
                    :href="gallery[p.role]!.blobUrl!"
                    :download="`${p.role}.png`"
                    class="dd-shot-dl mono"
                    title="下载本张"
                    @click.stop
                    >↓</a
                  >
                  <div v-if="regenning[p.role]" class="dd-shot-regen">
                    <span class="dd-mini-spinner" />
                    <span class="mono">重绘中…</span>
                  </div>
                </div>
                <div v-else-if="gallery[p.role]?.error" class="dd-shot-frame">
                  <div class="dd-shot-fail">
                    <span class="dd-shot-fail-mark mono">×</span>
                    <span class="dd-shot-fail-text">{{
                      gallery[p.role]?.error
                    }}</span>
                  </div>
                </div>
                <div
                  v-else
                  class="dd-shot-frame"
                  :class="{ 'motion-skeleton': imagingActive }"
                >
                  <div class="dd-shot-skel">
                    <span v-if="imagingActive" class="live-dot" />
                    <span>{{
                      gallery[p.role]?.loading
                        ? "正在加载图片…"
                        : imagingActive
                          ? engine === "vnext"
                            ? "等待这张图片返回"
                            : "按提示词出图中…"
                          : vnextInterrupted
                            ? "门户尚未同步这张图片"
                            : "本次未生成这张图片"
                    }}</span>
                  </div>
                </div>
                <figcaption class="dd-shot-cap">
                  <span class="dd-shot-idx mono">{{
                    String(i + 1).padStart(2, "0")
                  }}</span>
                  <span class="dd-shot-role">{{ roleLabel(p.role) }}</span>
                  <!-- 出图中不显折叠钮(提示词已在下方自动展示);完成/失败后才折叠看全文 -->
                  <button
                    v-if="
                      engine === 'vnext' ||
                      gallery[p.role]?.blobUrl ||
                      gallery[p.role]?.error
                    "
                    class="dd-shot-pbar"
                    type="button"
                    :title="openPrompts[p.role] ? '收起提示词' : '查看提示词'"
                    @click="togglePrompt(p.role)"
                  >
                    <span class="mono">提示词</span>
                    <span class="dd-shot-pbar-x mono">{{
                      openPrompts[p.role] ? "▾" : "▸"
                    }}</span>
                  </button>
                </figcaption>
                <!-- 生成中:直接显示这张正在画的提示词片段(prompt↔图 可见) -->
                <div
                  v-if="
                    engine !== 'vnext' &&
                    !gallery[p.role]?.blobUrl &&
                    !gallery[p.role]?.error
                  "
                  class="dd-shot-genprompt"
                >
                  <span class="dd-shot-genprompt-tag mono">按此提示词出图</span>
                  <p class="dd-shot-genprompt-text">{{ p.prompt_en }}</p>
                </div>
                <!-- 已出图/失败:可折叠看全文 -->
                <div v-else-if="openPrompts[p.role]" class="dd-shot-prompt">
                  <pre class="dd-shot-prompt-body">{{ p.prompt_en }}</pre>
                  <button
                    class="dd-shot-prompt-copy mono"
                    type="button"
                    @click="copyPrompt(p)"
                  >
                    复制
                  </button>
                </div>
              </figure>
            </div>
          </section>

          <ImageLightbox
            v-model:open="lightboxOpen"
            v-model:index="lightboxIndex"
            :shots="loadedShots"
            :editable="engine !== 'vnext'"
            :busy-roles="busyRoles"
            @regenerate="onRegenerate"
          />
        </article>
      </div>
    </Transition>
  </section>
</template>

<style scoped lang="scss">
/* 测试版先呈现当前工作和逐张产物,阶段说明沿用门户步骤组件。 */
.vnext-steps {
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
}
.vnext-side-note,
.vnext-feedback__hint,
.vnext-feedback__response {
  margin: 0;
  color: var(--ink-muted);
  font-family: var(--font-sans);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.vnext-side-note {
  margin-top: 12px;
}
.vnext-feedback__times {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  color: var(--ink-body);
  font-size: var(--text-base);
  b {
    color: var(--ink-strong);
    font-weight: 600;
  }
}
.vnext-feedback__response {
  margin-top: 10px;
}
.vnext-feedback__response.is-stale {
  color: var(--warning-ink);
}
.vnext-feedback__meter {
  height: 5px;
  margin-top: 12px;
  overflow: hidden;
  background: var(--surface-inset);
  border-radius: var(--radius-pill);
  > span {
    display: block;
    height: 100%;
    background: var(--brand-600);
    transition: width var(--motion-base) var(--ease-out);
  }
}
.vnext-style {
  padding: 12px 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
  summary {
    color: var(--ink-body);
    font-size: var(--text-base);
    cursor: pointer;
  }
  .mp-meta-chips {
    margin-top: 12px;
  }
}
.vnext-interruption p {
  margin: 0;
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
  & + p {
    margin-top: 8px;
  }
}
.is-vnext {
  .vnext-feedback {
    order: -3;
  }
  .dd-handoff {
    order: -2;
  }
  .dd-gallery-sec {
    order: -1;
  }
  .ss-name-dim,
  .inspection-feed__eyebrow,
  .inspection-feed__count,
  .inspection-card__done,
  .dd-sec-eyebrow,
  .dd-gallery-count,
  .dd-shot-pbar,
  .dd-shot-skel,
  .mp-chip-k,
  .mp-chip-v {
    font-family: var(--font-sans);
    font-size: var(--text-reading);
    letter-spacing: normal;
  }
  .dd-sec-hint,
  .dd-shot-role {
    font-size: var(--text-base);
  }
}

.mega {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

/* studio 卡片质感(与 composer 统一:浅渐变底 + 大圆角 + 顶部高光 + 柔和投影) */
@mixin studio-card($radius: calc(var(--radius-lg) + 8px)) {
  background: linear-gradient(
    145deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    color-mix(in srgb, var(--surface-panel) 88%, var(--surface-base))
  );
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  border-radius: $radius;
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--ink-0) 82%, transparent),
    0 10px 28px color-mix(in srgb, var(--ink-900) 6%, transparent);
}

/* ═══════════════ COMPOSER ═══════════════ */
.composer {
  position: relative;
  background: linear-gradient(
    145deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    color-mix(in srgb, var(--surface-panel) 88%, var(--surface-base))
  );
  border: 1px solid color-mix(in srgb, var(--line) 94%, var(--brand-600));
  border-radius: calc(var(--radius-lg) + 10px);
  padding: 18px;
  overflow: hidden;
  transform-origin: top center;
  box-shadow: 0 18px 48px color-mix(in srgb, var(--ink-900) 10%, transparent);
}
.cmp-head {
  display: none;
}
.cmp-eyebrow {
  font-size: 15px;
  letter-spacing: 0;
  color: var(--ink-strong);
  font-weight: 650;
}
.cmp-eyebrow-pipe {
  font-size: 13px;
  color: var(--ink-300);
}
.cmp-eyebrow-sub {
  font-size: 13.5px;
  color: var(--ink-body);
  letter-spacing: -0.005em;
}
.cmp-eyebrow-spacer {
  flex: 1;
}
.cmp-eyebrow-time {
  font-size: 11.5px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 500;
}
.cmp-body {
  display: grid;
  /* 居中两栏:左图区贴住内容(≤620 = 主图+参考栏宽度)、右表单 ~560,整体居中
     —— 消除多图态「图区窄 + 右侧一大片留白」的歪斜 */
  grid-template-columns: minmax(440px, 620px) minmax(380px, 560px);
  gap: 24px;
  align-items: stretch;
  justify-content: center;
}
.cmp-image {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.cmp-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 100%;
  padding: 18px;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    color-mix(in srgb, var(--surface-base) 86%, var(--surface-panel))
  );
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  border-radius: calc(var(--radius-lg) + 8px);
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--ink-0) 82%, transparent),
    0 10px 28px color-mix(in srgb, var(--ink-900) 6%, transparent);
}
.cmp-panel-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 15px;
  line-height: 1.2;
  font-weight: 720;
  color: var(--ink-strong);
  letter-spacing: -0.01em;

  &::before {
    content: "";
    width: 8px;
    height: 8px;
    border-radius: 999px;
    background: var(--brand-600);
    box-shadow: 0 0 0 5px color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
}
.cmp-label {
  font-size: 13.5px;
  letter-spacing: 0;
  color: var(--ink-muted);
  font-weight: 650;
  margin-top: 6px;
  &:first-of-type {
    margin-top: 0;
  }
}
.cmp-label-opt {
  margin-left: 6px;
  padding: 1px 5px;
  font-size: 10px;
  letter-spacing: 0.1em;
  color: var(--ink-muted);
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: 3px;
}
.cmp-input-wrap {
  position: relative;
  border-radius: var(--radius-sm);
  transition: background 0.6s ease-out;
  &.is-autofilled {
    animation: cmp-autofill-flash 0.8s ease-out;
  }
}
@keyframes cmp-autofill-flash {
  0% {
    background: color-mix(in srgb, var(--brand-600) 15%, transparent);
  }
  100% {
    background: transparent;
  }
}
.cmp-input {
  width: 100%;
  padding: 14px 16px;
  font-size: 15px;
  font-family: var(--font-sans);
  font-weight: 500;
  background: color-mix(in srgb, var(--surface-panel) 88%, var(--surface-base));
  border: 1px solid color-mix(in srgb, var(--line) 84%, transparent);
  border-radius: calc(var(--radius-lg) + 2px);
  color: var(--ink-strong);
  letter-spacing: -0.005em;
  transition:
    border-color 0.15s,
    background 0.15s,
    box-shadow 0.15s;
  &::placeholder {
    color: var(--ink-faint);
    font-weight: 400;
  }
  &:focus {
    outline: none;
    border-color: var(--brand-600);
    background: var(--surface-panel);
    box-shadow:
      0 0 0 4px color-mix(in srgb, var(--brand-600) 10%, transparent),
      0 10px 24px color-mix(in srgb, var(--brand-600) 9%, transparent);
  }
}
.cmp-counter {
  position: absolute;
  right: 14px;
  top: 50%;
  transform: translateY(-50%);
  font-size: 12px;
  color: var(--ink-faint);
  pointer-events: none;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  i {
    font-style: normal;
    opacity: 0.55;
    margin-left: 1px;
  }
}
.cmp-action {
  display: flex;
  gap: 10px;
  margin-top: auto;
  padding-top: 12px;
}
/* ── 领星 SKU 选择器 ──────────────────────────────────────────────────── */
.sku-field {
  /* 浮层锚点:下拉走绝对定位,面板高度不随打字跳动 */
  position: relative;
}
.sku-busy {
  position: absolute;
  top: 50%;
  right: 14px;
  font-size: 13px;
  color: var(--ink-muted);
  pointer-events: none;
  transform: translateY(-50%);
}
.sku-menu {
  position: absolute;
  z-index: 20;
  top: calc(100% + 6px);
  right: 0;
  left: 0;
  max-height: 288px;
  padding: 4px;
  overflow-y: auto;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 14px;
  box-shadow: 0 8px 24px color-mix(in srgb, var(--ink-strong) 10%, transparent);
}
.sku-opt {
  display: flex;
  gap: 10px;
  align-items: center;
  width: 100%;
  padding: 8px 10px;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 10px;
  &.is-active {
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
}
.sku-opt-img,
.sku-chip-img {
  flex: none;
  width: 34px;
  height: 34px;
  object-fit: cover;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: 8px;
}
.sku-opt-img.is-empty,
.sku-chip-img--empty {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  color: var(--ink-muted);
}
.sku-opt-text,
.sku-chip-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.sku-opt-code,
.sku-chip-code {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-strong);
}
.sku-opt-name,
.sku-chip-name {
  overflow: hidden;
  font-size: 13.5px;
  color: var(--ink-muted);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sku-menu-msg {
  padding: 12px 10px;
  font-size: 13.5px;
  color: var(--ink-muted);
  &.is-err {
    color: var(--danger);
  }
}
.sku-chip {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 8px 10px;
  background: color-mix(in srgb, var(--brand-600) 7%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, transparent);
  border-radius: 12px;
}
.sku-chip-text {
  flex: 1;
}
.sku-chip-clear {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  font-size: 13px;
  color: var(--ink-muted);
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 8px;
  &:hover {
    color: var(--ink-strong);
    background: var(--surface-base);
  }
}

/* ── 领星质检图(展示 + 一键加为参考图)────────────────────────────────── */
.qc-brief {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
.qc-brief-head {
  display: flex;
  gap: 8px;
  align-items: baseline;
  margin-bottom: 10px;
}
.qc-brief-title {
  font-size: 13.5px;
  font-weight: 650;
  color: var(--ink-strong);
}
.qc-brief-count {
  font-size: 12px;
  color: var(--ink-muted);
}
.qc-brief-note {
  font-size: 12px;
  color: var(--warning);
}
.qc-thumbs {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}
.qc-thumb {
  display: flex;
  flex-direction: column;
  gap: 4px;
  align-items: center;
}
.qc-thumb-img {
  width: 64px;
  height: 64px;
  object-fit: cover;
  cursor: zoom-in;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: 10px;
}
.qc-thumb-img.is-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  color: var(--ink-muted);
  cursor: default;
}
.qc-thumb-add {
  padding: 2px 8px;
  font-size: 12px;
  color: var(--brand-600);
  cursor: pointer;
  background: transparent;
  border: 1px solid color-mix(in srgb, var(--brand-600) 30%, transparent);
  border-radius: 8px;
  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  }
  &:disabled {
    color: var(--ink-muted);
    cursor: not-allowed;
    border-color: var(--line);
  }
}

/* ── 采购资料(只读;不进出图请求体)──────────────────────────────────── */
.purchase-brief {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
.purchase-brief-head {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 10px;
}
.purchase-brief-title {
  font-size: 13.5px;
  font-weight: 650;
  color: var(--ink-strong);
}
.purchase-brief-tag {
  padding: 2px 8px;
  font-size: 11px;
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 12%, transparent);
  border-radius: 6px;
}
.purchase-row {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 6px 12px;
  align-items: baseline;
  margin-bottom: 6px;
}
.purchase-key {
  font-size: 13px;
  color: var(--ink-muted);
}
.purchase-val {
  font-size: 13.5px;
  color: var(--ink-body);
  word-break: break-word;
  white-space: pre-wrap;
}
.purchase-link {
  color: var(--brand-600);
  text-decoration: none;
  &:hover {
    text-decoration: underline;
  }
}
/* 一个子件一组。组合品常常父件没资料、每个子件各一套(颜色/规格不同) */
.purchase-entry + .purchase-entry {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed color-mix(in srgb, var(--line) 70%, transparent);
}
.purchase-entry-sku {
  margin-bottom: 4px;
  font-size: 12px;
  color: var(--ink-muted);
}

.cmp-submit {
  flex: 1;
  padding: 15px 24px;
  font-size: 16px;
  font-weight: 720;
  font-family: var(--font-sans);
  background: linear-gradient(135deg, var(--brand-500), var(--brand-700));
  color: var(--ink-0);
  border: 1px solid color-mix(in srgb, var(--brand-600) 72%, var(--brand-300));
  border-radius: calc(var(--radius-lg) + 4px);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  letter-spacing: 0;
  box-shadow: 0 16px 34px color-mix(in srgb, var(--brand-600) 22%, transparent);
  transition:
    opacity 0.15s,
    transform 0.12s ease-out,
    box-shadow 0.15s ease-out;
  &:hover:not(:disabled) {
    transform: translateY(-1px);
    box-shadow: 0 20px 42px
      color-mix(in srgb, var(--brand-600) 28%, transparent);
  }
  &:active:not(:disabled) {
    transform: translateY(1px);
  }
  &:disabled {
    opacity: 0.42;
    cursor: not-allowed;
    box-shadow: none;
  }
}
.cmp-submit-text {
  letter-spacing: 0.01em;
}
.cmp-submit-arrow {
  font-size: 17px;
  font-weight: 600;
  transition: transform 0.18s ease-out;
}
.cmp-submit:hover:not(:disabled) .cmp-submit-arrow {
  transform: translateX(4px);
}
.cmp-reset {
  padding: 0 18px;
  font-size: 14px;
  font-weight: 500;
  font-family: var(--font-sans);
  background: color-mix(in srgb, var(--surface-panel) 74%, transparent);
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  color: var(--ink-muted);
  border-radius: calc(var(--radius-lg) + 4px);
  cursor: pointer;
  transition: all 0.15s;
  &:hover {
    color: var(--ink-strong);
    border-color: var(--ink-muted);
  }
}

/* composer ↔ result-grid 过渡 */
.composer-flip-enter-active,
.composer-flip-leave-active {
  overflow: hidden;
}
.composer-flip-enter-active {
  transition:
    opacity 320ms ease-out,
    transform 380ms cubic-bezier(0.34, 1.56, 0.64, 1),
    max-height 380ms cubic-bezier(0.34, 1.56, 0.64, 1);
}
.composer-flip-leave-active {
  transition:
    opacity 200ms ease-in,
    transform 280ms cubic-bezier(0.55, 0, 0.55, 1),
    max-height 280ms cubic-bezier(0.55, 0, 0.55, 1);
}
.composer-flip-enter-from,
.composer-flip-leave-to {
  opacity: 0;
  transform: translateY(-6px) scale(0.985);
  max-height: 0;
}
.composer-flip-enter-to,
.composer-flip-leave-from {
  opacity: 1;
  transform: translateY(0) scale(1);
  max-height: 2400px;
}

/* ═══════════════ 错误条 ═══════════════ */
.mp-err {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 18px;
  padding: 12px 16px;
  background: color-mix(in srgb, var(--danger) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
  border-radius: var(--radius-sm);
}
.mp-err-tag {
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--danger);
  font-weight: 700;
  flex-shrink: 0;
}
.mp-err-text {
  flex: 1;
  font-size: 13.5px;
  color: var(--ink-strong);
  line-height: 1.5;
}
.mp-err-retry {
  padding: 5px 14px;
  font-size: 11.5px;
  font-weight: 600;
  font-family: var(--font-mono);
  letter-spacing: 0.1em;
  background: var(--surface-panel);
  border: 1px solid var(--danger);
  color: var(--danger);
  border-radius: var(--radius-sm);
  cursor: pointer;
  &:hover {
    background: color-mix(in srgb, var(--danger) 8%, var(--surface-panel));
  }
}

/* 测试版被服务端开关挡住:常驻说明(STYLE.md「边界要常驻」:--warning-bg 整条 + 16px 信息图标) */
.cmp-gate {
  display: flex;
  gap: 8px;
  align-items: flex-start;
  padding: 10px 14px;
  margin-bottom: 14px;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-body);
  background: var(--warning-bg);
  border-radius: var(--radius-md);

  b {
    color: var(--ink-strong);
  }
}
.cmp-gate-icon {
  flex-shrink: 0;
  margin-top: 2px;

  :deep(svg) {
    width: 16px;
    height: 16px;
    color: var(--warning);
  }
}

/* ═══════════════ RESULT GRID ═══════════════ */
.task-state {
  min-height: 280px;
  padding: 28px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 18px;
  color: var(--ink-strong);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  box-shadow: inset 3px 0 0 var(--brand-600);
}

.task-state--restoring {
  align-items: flex-start;
}

.task-state h2,
.task-state p {
  margin: 0;
}

.task-state h2 {
  font-size: 20px;
  font-weight: 700;
  line-height: 1.35;
}

.task-state--restoring p,
.task-state__summary,
.task-state__notice {
  color: var(--ink-muted);
  font-size: 14px;
  line-height: 1.65;
}

.task-state__eyebrow {
  color: var(--brand-600);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.16em;
}

.task-state__product {
  display: grid;
  grid-template-columns: 120px minmax(0, 1fr);
  align-items: center;
  gap: 20px;
}

.task-state__product img,
.task-state__image-empty {
  width: 120px;
  height: 120px;
  object-fit: cover;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.task-state__image-empty {
  display: grid;
  place-items: center;
  color: var(--ink-faint);
  font-size: 11px;
  letter-spacing: 0.08em;
}

.task-state__product-copy {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.task-state__product-copy h2,
.task-state__product-copy p {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.task-state__product-copy p {
  color: var(--ink-muted);
  font-size: 14px;
}

.task-state__summary {
  padding-top: 16px;
  border-top: 1px solid var(--line);
}

.task-state__facts {
  margin: 0;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border-block: 1px solid var(--line);
}

.task-state__facts > div {
  min-width: 0;
  padding: 16px;
}

.task-state__facts > div + div {
  border-left: 1px solid var(--line);
}

.task-state__facts dt {
  color: var(--ink-muted);
  font-size: 14px;
}

.task-state__facts dd {
  margin: 8px 0 0;
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: 18px;
  font-weight: 700;
}

.task-state__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.task-state__cancel {
  min-height: 38px;
  padding: 8px 14px;
  flex-shrink: 0;
  color: var(--danger);
  background: transparent;
  border: 1px solid color-mix(in srgb, var(--danger) 50%, var(--line));
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 14px;
  cursor: pointer;
}

.task-state__cancel:hover {
  background: color-mix(in srgb, var(--danger) 7%, transparent);
  border-color: var(--danger);
}

.task-state__cancel:focus-visible {
  outline: 2px solid var(--danger);
  outline-offset: 2px;
}

.result-grid {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 28px;
  align-items: start;
}
.stream-side {
  position: sticky;
  top: 16px;
  align-self: start;
  z-index: 1;
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 18px;
  @include studio-card;
  max-height: calc(100vh - 32px);
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--ink-faint) 50%, transparent)
    transparent;
  &::-webkit-scrollbar {
    width: 6px;
  }
  &::-webkit-scrollbar-thumb {
    background: color-mix(in srgb, var(--ink-faint) 35%, transparent);
    border-radius: 3px;
  }
  .result-grid[data-state="streaming"] & {
    border-color: color-mix(in srgb, var(--brand-600) 24%, var(--line));
  }
  .result-grid[data-state="done"] & {
    border-color: color-mix(in srgb, var(--success) 24%, var(--line));
  }
  .result-grid[data-state="failed"] & {
    border-color: color-mix(in srgb, var(--danger) 30%, var(--line));
  }
}
.ss-image {
  position: relative;
  width: 100%;
  aspect-ratio: 1 / 1;
  background: var(--surface-base);
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  border-radius: calc(var(--radius-lg) + 2px);
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  img {
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
}
.ss-image-empty {
  font-size: 11px;
  letter-spacing: 0.2em;
  color: var(--ink-faint);
  font-weight: 500;
}
.ss-image-count {
  position: absolute;
  left: 8px;
  bottom: 8px;
  padding: 3px 8px;
  font-size: 10.5px;
  letter-spacing: 0.08em;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--surface-panel) 90%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, var(--line));
  border-radius: var(--radius-sm);
  backdrop-filter: blur(6px);
}
.ss-image-badge {
  position: absolute;
  top: 8px;
  right: 8px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 9px;
  font-size: 11px;
  letter-spacing: 0.12em;
  font-weight: 600;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  background: color-mix(in srgb, var(--surface-panel) 92%, transparent);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  backdrop-filter: blur(6px);
  &[data-state="streaming"] {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 30%, var(--line));
  }
  &[data-state="done"] {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 30%, var(--line));
  }
  &[data-state="failed"] {
    color: var(--danger);
    border-color: color-mix(in srgb, var(--danger) 35%, var(--line));
  }
  &[data-state="cancelled"] {
    color: var(--ink-muted);
  }
}
.ss-name {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}
.ss-name-text {
  font-size: 17px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
  line-height: 1.35;
  word-break: break-word;
}
.ss-name-sub {
  font-size: 11.5px;
  letter-spacing: 0.04em;
  color: var(--ink-faint);
  word-break: break-all;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.ss-name-dim {
  font-size: 11.5px;
  letter-spacing: 0.04em;
  color: var(--ink-muted);
}
.ss-step-headline {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding: 8px 12px;
  margin-bottom: 10px;
  background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  border-left: 3px solid var(--brand-600);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  .ss-step-num {
    font-size: 10.5px;
    letter-spacing: 0.14em;
    color: var(--brand-600);
    font-weight: 600;
    flex-shrink: 0;
  }
  .ss-step-label {
    font-size: 14px;
    color: var(--ink-strong);
    font-weight: 500;
    line-height: 1.3;
  }
}
.ss-live-progress {
  margin: -2px 0 12px;
}
.ss-live-progress__track {
  position: relative;
  height: 5px;
  overflow: hidden;
  background: color-mix(in srgb, var(--brand-600) 12%, var(--surface-base));
  border-radius: 999px;

  > span {
    display: block;
    height: 100%;
    background: var(--brand-600);
    border-radius: inherit;
    transition: width 0.35s ease;
  }

  > .is-indeterminate {
    width: 42%;
    animation: ss-live-progress 1.4s ease-in-out infinite;
  }
}
.ss-live-progress__meta {
  margin-top: 6px;
  display: flex;
  justify-content: space-between;
  gap: 10px;
  color: var(--ink-muted);
  font-size: 10.5px;
  letter-spacing: 0.08em;

  > span:first-child {
    flex: 1;
    line-height: 1.45;
  }

  > span:last-child {
    flex-shrink: 0;
    white-space: nowrap;
  }
}
@keyframes ss-live-progress {
  0% {
    transform: translateX(-110%);
  }
  100% {
    transform: translateX(260%);
  }
}
.ss-progress {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}
.ss-progress-row {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 3px 0 3px 8px;
  transition: all 0.15s ease-out;
  &[data-active="true"] {
    .ss-progress-label {
      color: var(--brand-600);
      font-weight: 600;
    }
    &::before {
      content: "";
      position: absolute;
      left: 0;
      top: 4px;
      bottom: 4px;
      width: 2px;
      background: var(--brand-600);
      border-radius: 1px;
    }
  }
}
.ss-progress-label {
  font-size: 11.5px;
  letter-spacing: 0.12em;
  color: var(--ink-muted);
  font-weight: 500;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.ss-status {
  font-size: 11.5px;
  letter-spacing: 0.16em;
  color: var(--ink-muted);
  font-weight: 500;
  line-height: 1.55;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  padding-bottom: 4px;
}
.ss-actions {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ss-btn-full {
  width: 100%;
  justify-content: center;
}

.sbar-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--line);
  border: 1px solid var(--line);
  transition: all 0.2s;
  flex-shrink: 0;
  &[data-state="active"] {
    background: var(--brand-600);
    border-color: var(--brand-600);
    animation: sbar-dot-pulse 1.3s ease-in-out infinite;
  }
  &[data-state="done"] {
    background: var(--success);
    border-color: var(--success);
  }
  &[data-state="failed"] {
    background: var(--danger);
    border-color: var(--danger);
  }
}
@keyframes sbar-dot-pulse {
  0%,
  100% {
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--brand-600) 36%, transparent);
  }
  50% {
    box-shadow: 0 0 0 5px color-mix(in srgb, var(--brand-600) 0%, transparent);
  }
}
.sbar-btn {
  padding: 7px 13px;
  font-size: 13px;
  font-weight: 500;
  font-family: var(--font-sans);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  color: var(--ink-strong);
  border-radius: var(--radius-sm);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: all 0.15s;
  letter-spacing: -0.005em;
  .mono {
    color: var(--brand-600);
    font-size: 14px;
    font-weight: 500;
  }
  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &.sbar-btn-stop {
    border-color: color-mix(in srgb, var(--danger) 40%, var(--line));
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 5%, var(--surface-panel));
    font-weight: 600;
    .mono {
      color: var(--danger);
    }
    &:hover {
      background: var(--danger);
      color: #fff;
      border-color: var(--danger);
      .mono {
        color: #fff;
      }
    }
  }
}

/* ═══════════════ 错误条(reading) ═══════════════ */
.reading-err {
  margin: 0 0 16px;
  padding: 12px 16px;
  border-radius: var(--radius-sm);
  display: flex;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  background: color-mix(in srgb, var(--danger) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
}
.re-tag {
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--danger);
  font-weight: 700;
  flex-shrink: 0;
}
.re-text {
  flex: 1;
  font-size: 13px;
  color: var(--ink-strong);
  line-height: 1.5;
}
.re-retry {
  padding: 5px 12px;
  font-size: 11.5px;
  font-weight: 600;
  font-family: var(--font-mono);
  letter-spacing: 0.1em;
  background: var(--surface-panel);
  border: 1px solid var(--danger);
  color: var(--danger);
  border-radius: var(--radius-sm);
  cursor: pointer;
  &:hover {
    background: color-mix(in srgb, var(--danger) 8%, var(--surface-panel));
  }
}

/* ═══════════════ READING ═══════════════ */
.reading {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 20px;
  &.reading-in-grid {
    max-width: none;
    margin: 0;
  }
}

/* metadata chips */
.mp-meta {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px 18px;
  @include studio-card;
}
.mp-meta-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 600;
}
.mp-meta-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.mp-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 12px;
  background: color-mix(in srgb, var(--surface-panel) 90%, var(--surface-base));
  border: 1px solid color-mix(in srgb, var(--line) 84%, transparent);
  border-radius: 999px;
  max-width: 100%;
}
.mp-chip-k {
  font-size: 10px;
  letter-spacing: 0.14em;
  color: var(--brand-600);
  font-weight: 600;
  flex-shrink: 0;
}
.mp-chip-v {
  font-size: 13px;
  color: var(--ink-body);
  letter-spacing: 0;
  word-break: break-word;
}

/* 已完成素材识别：真实结果逐张长出来，不让用户只盯着等待文案。 */
.inspection-feed {
  @include studio-card;
  padding: 18px;
  border-color: color-mix(in srgb, var(--brand-600) 24%, var(--line));
  background: color-mix(in srgb, var(--brand-600) 2.5%, var(--surface-base));
}
.inspection-feed__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
  margin-bottom: 14px;

  > div {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  strong {
    color: var(--ink-strong);
    font-size: 15px;
    font-weight: 650;
  }
}
.inspection-feed__eyebrow,
.inspection-feed__count {
  color: var(--brand-600);
  font-size: 10.5px;
  letter-spacing: 0.12em;
}
.inspection-feed__count {
  flex-shrink: 0;
  padding-top: 2px;
}
.inspection-feed__grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 10px;
}
.inspection-card {
  min-width: 0;
  padding: 13px 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-base);
}
.inspection-card__head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line);

  strong {
    flex: 1;
    color: var(--ink-strong);
    font-size: 13px;
  }
}
.inspection-card__index {
  color: var(--ink-faint);
  font-size: 10px;
}
.inspection-card__done {
  color: var(--success);
  font-size: 10px;
  letter-spacing: 0.1em;
}
.inspection-card__facts {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 7px 10px;
  margin: 11px 0 0;
  font-size: 12px;
  line-height: 1.45;

  dt {
    color: var(--ink-faint);
  }

  dd {
    min-width: 0;
    margin: 0;
    color: var(--ink-muted);
    overflow-wrap: anywhere;
  }
}
.inspection-card__uncertainty {
  margin: 10px 0 0;
  padding-top: 9px;
  border-top: 1px dashed var(--line);
  color: var(--warning);
  font-size: 11.5px;
  line-height: 1.45;
}

/* analysis / competitor 折叠 */
.mp-analysis {
  @include studio-card;
  overflow: hidden;
  transition:
    border-color 0.15s ease-out,
    box-shadow 0.15s ease-out;
  &.open {
    border-color: color-mix(in srgb, var(--brand-600) 30%, var(--line));
  }
}
.mp-analysis-bar {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 18px;
  background: transparent;
  border: 0;
  cursor: pointer;
  font-family: inherit;
  text-align: left;
  transition: background 0.12s ease-out;
  &:hover {
    background: var(--surface-sunken);
  }
}
.mp-analysis-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
  flex-shrink: 0;
}
.mp-analysis-hint {
  font-size: 12.5px;
  color: var(--ink-muted);
}
.mp-analysis-spacer {
  flex: 1;
}
.mp-analysis-toggle {
  font-size: 11px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 500;
}
.mp-analysis-body {
  margin: 0;
  padding: 16px 20px;
  border-top: 1px solid var(--line);
  background: color-mix(in srgb, var(--brand-600) 3%, transparent);
  font-family: var(--font-sans);
  font-size: 13.5px;
  line-height: 1.75;
  color: var(--ink-body);
  white-space: pre-wrap;
  word-break: break-word;
}

/* 假进度条 */
.rs-progress {
  padding: 14px 16px 13px;
  @include studio-card;
}
.rs-progress-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.rs-progress-label {
  font-size: 13.5px;
  color: var(--ink-body);
  font-weight: 500;
  letter-spacing: 0;
}
.rs-progress-time {
  font-size: 11px;
  color: var(--ink-faint);
  letter-spacing: 0.06em;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.rs-progress-track {
  height: 3px;
  background: var(--surface-sunken);
  border-radius: 2px;
  overflow: hidden;
}
.rs-progress-fill {
  height: 100%;
  width: 0;
  background: var(--brand-600);
  border-radius: 2px;
  box-shadow: 0 0 8px 0 color-mix(in srgb, var(--brand-600) 35%, transparent);
}
.rs-progress[data-running="true"] .rs-progress-fill {
  animation: rs-fake-progress var(--est-duration, 10s)
    cubic-bezier(0.25, 0.46, 0.45, 0.94) forwards;
}
.rs-progress-detail {
  margin: -2px 0 10px;
  color: var(--ink-muted);
  font-size: 12px;
  line-height: 1.55;
}
.rs-progress.is-live .rs-progress-fill {
  width: 38%;
  animation: rs-live-progress 1.35s ease-in-out infinite;
}
@keyframes rs-live-progress {
  from {
    transform: translateX(-110%);
  }
  to {
    transform: translateX(290%);
  }
}
@keyframes rs-fake-progress {
  0% {
    width: 0%;
  }
  100% {
    width: 90%;
  }
}

/* 按钮三档 */
.mp-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-family: var(--font-sans);
  font-size: 12.5px;
  font-weight: 500;
  padding: 8px 14px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s;
  letter-spacing: 0.01em;
  white-space: nowrap;
  flex-shrink: 0;
  svg {
    width: 14px;
    height: 14px;
    flex-shrink: 0;
  }
}
.mp-btn-primary {
  background: var(--brand-600);
  color: #fff;
  border: 1px solid var(--brand-600);
  .mono {
    color: #fff;
  }
  &:hover:not(:disabled) {
    background: var(--brand-700);
    border-color: var(--brand-700);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}
.mp-btn-ghost {
  background: transparent;
  border: 1px solid var(--line);
  color: var(--ink-strong);
  &:hover:not(:disabled) {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

/* ═══════════════ N 段可编辑 prompt ═══════════════ */
.dd-sec-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.dd-sec-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 700;
  flex-shrink: 0;
}
.dd-sec-hint {
  font-size: 12.5px;
  color: var(--ink-muted);
}
.dd-sec-spacer {
  flex: 1;
}

/* 每张图下方折叠的提示词 */
.dd-shot-pbar {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  font-size: 11px;
  letter-spacing: 0.04em;
  color: var(--ink-muted);
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s;
  &:hover {
    color: var(--brand-600);
    border-color: var(--brand-600);
  }
}
.dd-shot-pbar-x {
  color: var(--ink-faint);
}
.dd-shot-prompt {
  position: relative;
  border-top: 1px solid var(--line);
  background: color-mix(in srgb, var(--brand-600) 3%, transparent);
}
.dd-shot-prompt-body {
  margin: 0;
  padding: 10px 12px;
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--ink-body);
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 200px;
  overflow-y: auto;
}
.dd-shot-prompt-copy {
  position: absolute;
  top: 6px;
  right: 6px;
  padding: 2px 9px;
  font-size: 11px;
  letter-spacing: 0.06em;
  color: var(--ink-muted);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  cursor: pointer;
  &:hover {
    color: var(--brand-600);
    border-color: var(--brand-600);
  }
}

/* 生成中:卡上自动显示正在画的提示词片段(prompt↔图 可见) */
.dd-shot-genprompt {
  border-top: 1px solid var(--line);
  background: color-mix(in srgb, var(--brand-600) 4%, transparent);
  padding: 8px 12px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.dd-shot-genprompt-tag {
  font-size: 10px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
}
.dd-shot-genprompt-text {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--ink-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}

/* ═══════════════ 提示词就绪 → 出图 交接条 ═══════════════ */
.dd-handoff {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 14px;
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  border-left: 3px solid var(--success);
  background: color-mix(in srgb, var(--success) 7%, transparent);
  &[data-active="true"] {
    border-left-color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  }
}
.dd-handoff-mark {
  flex-shrink: 0;
  font-size: 13px;
  font-weight: 700;
  color: var(--success);
  .dd-handoff[data-active="true"] & {
    color: var(--brand-600);
  }
}
.dd-handoff-text {
  font-size: 13.5px;
  color: var(--ink-strong);
  letter-spacing: -0.005em;
  b {
    font-weight: 700;
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
}
.dd-handoff-spacer {
  flex: 1;
}
.dd-handoff-count {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  letter-spacing: 0.08em;
  color: var(--ink-muted);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  .dd-handoff[data-active="true"] & {
    color: var(--brand-600);
  }
}

/* ═══════════════ 出图 gallery ═══════════════ */
.dd-gallery-sec {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.dd-gallery-count {
  font-size: 12px;
  color: var(--ink-muted);
  letter-spacing: 0.08em;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.dd-gallery {
  display: grid;
  /* 固定 3 列,行数随张数自适应(默认 9 = 3×3,最多 12 = 3×4) */
  grid-template-columns: repeat(3, 1fr);
  gap: 14px;
}
.dd-shot {
  margin: 0;
  @include studio-card(calc(var(--radius-lg) + 4px));
  overflow: hidden;
  transition:
    border-color 0.15s,
    box-shadow 0.15s ease-out,
    transform 0.15s ease-out;
  &[data-state="ok"]:hover {
    transform: translateY(-1px);
    box-shadow: 0 16px 32px color-mix(in srgb, var(--ink-900) 10%, transparent);
  }
  &[data-state="ok"] {
    border-color: color-mix(in srgb, var(--success) 26%, var(--line));
  }
  &[data-state="failed"] {
    border-color: color-mix(in srgb, var(--danger) 30%, var(--line));
  }
}
.dd-shot-frame {
  position: relative;
  width: 100%;
  aspect-ratio: 1 / 1;
  background: var(--surface-base);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  /* ok 态是 <button>,重置原生样式 */
  margin: 0;
  padding: 0;
  border: 0;
  font: inherit;
  color: inherit;
  text-align: inherit;
  img {
    width: 100%;
    height: 100%;
    object-fit: contain;
    display: block;
  }
  &.is-clickable {
    cursor: zoom-in;
  }
}
.dd-shot-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--ink-strong) 26%, transparent);
  opacity: 0;
  transition: opacity 0.15s ease-out;
}
.dd-shot-frame.is-clickable:hover .dd-shot-overlay {
  opacity: 1;
}
.dd-shot-zoom {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 13px;
  font-size: 12px;
  letter-spacing: 0.1em;
  color: #fff;
  background: color-mix(in srgb, var(--ink-strong) 52%, transparent);
  border: 1px solid rgba(255, 255, 255, 0.28);
  border-radius: var(--radius-sm);
}
.dd-shot-dl {
  position: absolute;
  top: 8px;
  right: 8px;
  width: 28px;
  height: 28px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  color: #fff;
  text-decoration: none;
  background: color-mix(in srgb, var(--ink-strong) 58%, transparent);
  border: 1px solid rgba(255, 255, 255, 0.22);
  border-radius: var(--radius-sm);
  opacity: 0;
  transition:
    opacity 0.15s,
    background 0.15s,
    border-color 0.15s;
  &:hover {
    background: var(--brand-600);
    border-color: var(--brand-600);
  }
}
.dd-shot-frame.is-clickable:hover .dd-shot-dl {
  opacity: 1;
}
.dd-shot-regen {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-size: 11.5px;
  letter-spacing: 0.1em;
  color: #fff;
  background: color-mix(in srgb, var(--ink-strong) 60%, transparent);
}
.dd-mini-spinner {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  border: 2.5px solid rgba(255, 255, 255, 0.25);
  border-top-color: #fff;
  animation: dd-spin 0.8s linear infinite;
}
@keyframes dd-spin {
  to {
    transform: rotate(360deg);
  }
}
.dd-shot-cap {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 9px 12px;
  border-top: 1px solid var(--line);
}
.dd-shot-idx {
  font-size: 11px;
  color: var(--brand-600);
  font-weight: 700;
  letter-spacing: 0.08em;
}
.dd-shot-role {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink-strong);
}
.dd-shot-key {
  font-size: 10.5px;
  color: var(--ink-faint);
  letter-spacing: 0.04em;
  margin-left: auto;
}
.dd-shot-skel {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  letter-spacing: 0.12em;
  color: var(--ink-faint);
  font-family: var(--font-mono);
}
.dd-shot-fail {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 12px;
  text-align: center;
}
.dd-shot-fail-mark {
  font-size: 22px;
  color: var(--danger);
  font-weight: 700;
}
.dd-shot-fail-text {
  font-size: 12px;
  color: var(--ink-muted);
  line-height: 1.4;
  word-break: break-word;
}

/* ═══════════════ 响应式 ═══════════════ */
/* 加宽后两列下限 ~844px,侧边栏展开的中等视口先收单列,避免挤爆 composer */
@media (max-width: 1140px) {
  .cmp-body {
    grid-template-columns: 1fr;
    gap: 18px;
  }
  .cmp-form {
    min-height: auto;
  }
}
@media (max-width: 1080px) {
  .cmp-body {
    grid-template-columns: 1fr;
    gap: 18px;
  }
  .cmp-form {
    min-height: auto;
  }
  .result-grid {
    grid-template-columns: 1fr;
    gap: 20px;
  }
  .is-vnext .reading-in-grid {
    order: -1;
  }
  .stream-side {
    position: static;
    display: grid;
    grid-template-columns: 200px 1fr;
    gap: 18px;
    padding: 16px;
    max-height: none;
  }
  .ss-image {
    max-width: 200px;
    grid-row: span 5;
  }
  .ss-name {
    padding-bottom: 12px;
  }
  .ss-progress {
    padding-bottom: 12px;
  }
  .ss-actions {
    flex-direction: row;
  }
}
@media (max-width: 720px) {
  .composer {
    padding: 14px;
  }
  .task-state {
    padding: 20px;
  }
  .task-state__product {
    grid-template-columns: 88px minmax(0, 1fr);
    gap: 14px;
  }
  .task-state__product img,
  .task-state__image-empty {
    width: 88px;
    height: 88px;
  }
  .task-state__facts {
    grid-template-columns: 1fr;
  }
  .task-state__facts > div + div {
    border-left: 0;
    border-top: 1px solid var(--line);
  }
  .task-state__footer {
    align-items: flex-start;
    flex-direction: column;
  }
  .cmp-eyebrow-time {
    display: none;
  }
  .stream-side {
    grid-template-columns: 1fr;
  }
  .ss-image {
    max-width: none;
    grid-row: auto;
  }
  .ss-actions {
    flex-direction: column;
  }
  .dd-gallery {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>
