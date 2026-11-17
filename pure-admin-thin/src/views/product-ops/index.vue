<script setup lang="ts">
import { localProductImage } from "@/utils/imageDisplay";
/**
 * 运营产品 AI 审图决策台。
 *
 * 本页只改门户原生 product_ops:
 * - AI 图保存在 product_ops/prompt_gen 自己的表里。
 * - 决策写回现有 listing 作图状态。
 * - 创建 Listing 仍跳 listing app,不向 listing 图片表写 AI 图。
 *
 * 2026-06 重构:
 * - 列表改走 /api/product-ops/products(行内含 aiStatus,支持 ai_status 服务端筛选)。
 * - 生成态按 SKU 隔离(genMap),不再用页面级单值 → 切 SKU 不串台,允许多 SKU 并发。
 * - 生成中右栏 = 套图画布网格,逐张渐进出图。
 * - 取消「产品详情 / AI」双 tab,右栏常驻 AI 流;详情走右侧抽屉。
 * - 左栏顶 = 状态分段 AI 出图队列(审核优先:已出 AI 图 / 待 AI 出图 / 待补信息 / AI 生成中 / AI 出图失败 / 全部)+ 批量「开始 AI 出图」。
 */
import {
  computed,
  nextTick,
  onMounted,
  onUnmounted,
  reactive,
  ref,
  watch
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  decideSkuAi,
  dimensionImageSku,
  editSkuImage,
  fetchDesignerContact,
  fetchListingCopy,
  saveListingCopy,
  restoreListingCopy,
  fetchOptions,
  fetchProducts,
  fetchSkuAi,
  generateSkuAiStream,
  regenerateSkuAiStream,
  loadProductOpsAiImageBlob,
  setArtworkRequired,
  setArtworkRequiredBatch,
  type AiImageOut,
  type AiImageSetOut,
  type ListingCopyOut,
  type AiSkuOut,
  type AiStatusFilter,
  type ArtworkStatus,
  type OptionsOut,
  type ProductListParams,
  type ProductOpsGenerateEvent,
  type ComboChild,
  type ProductRow
} from "@/api/product-ops";
import {
  createArtworkGroup,
  deleteArtworkGroup,
  fetchArtworkGroups,
  fetchListingDetail,
  fetchListingDevelopers,
  updateArtworkGroup,
  type ArtworkGroupOut,
  type ArtworkGroupWriteIn,
  uploadMainImage,
  type ListingProductDetail
} from "@/api/listing";
import { resolveListingAppUrl } from "@/utils/listing-app-url";
import { useRoute } from "vue-router";
import DetailPanel from "./components/DetailPanel.vue";
import ImageLightbox from "@/views/prompt-gen/components/ImageLightbox.vue";

defineOptions({ name: "ProductOps" });

/**
 * 列表行:从 product-ops 的 ProductRow 归一成模板需要的展示形状。
 * product-ops /products 的字段比 listing /products 窄(无 supplier / variant 徽章 /
 * listedCount / isNewToday / imageStatus 等),缺的字段在模板里 v-if 兜空,不报错。
 */
type Row = {
  sku: string;
  productName: string | null;
  imageUrl: string | null; // ← picUrl
  price: number | null; // ← cgPrice
  developer: string | null; // ← productDeveloper
  categoryName: string | null;
  createdAt: number | null; // ← createTime(秒级)
  isCombo: boolean;
  comboChildCount: number; // 组合子件数(子件不独立出图,整组一起出图)
  comboChildren: ComboChild[];
  // 已上架 / 变体 / 来源(对齐 products.html)
  listedCount: number;
  isVariant: boolean;
  variantBadgeLabel: string | null;
  inMysql: boolean;
  hasFeishuData: boolean;
  // 作图要求(来自 artwork 嵌套)
  artworkRequired: number | null;
  artworkRequiredSets: number | null;
  artworkStatus: string | null;
  // 美工真人出图状态(口径对齐 products.html):是否已出图 + 美工 + 已完成套数
  artworkDone: boolean;
  designer: string | null;
  artworkCompletedSets: number | null;
  artworkNote: string | null; // 作图备注(给美工);预填可补充
  // AI 状态(行内)
  aiStatus: string | null;
  aiImagesOk: number | null;
  aiImagesTotal: number | null;
  raw: ProductRow;
};

type UploadImage = { base64: string; filename: string; hint: string };

function toRow(r: ProductRow): Row {
  return {
    sku: r.sku,
    productName: r.productName,
    imageUrl: r.picUrl ?? null,
    price: r.cgPrice ?? null,
    developer: r.productDeveloper ?? null,
    categoryName: r.categoryName ?? null,
    createdAt: r.createTime ?? null,
    isCombo: !!r.isCombo,
    comboChildCount: r.comboChildCount ?? r.comboChildSkus?.length ?? 0,
    comboChildren: r.comboChildren ?? [],
    listedCount: r.listedCount ?? r.listedShops?.length ?? 0,
    isVariant: !!r.isVariant,
    variantBadgeLabel: r.variantBadgeLabel ?? null,
    inMysql: !!r.inMysql,
    hasFeishuData: !!r.hasFeishuData,
    artworkRequired: r.artwork?.artworkRequired ?? null,
    artworkRequiredSets: r.artwork?.requiredSets ?? null,
    artworkStatus: r.artwork?.artworkStatus ?? null,
    artworkDone: !!r.artwork?.artworkDone,
    designer: r.artwork?.designer ?? null,
    artworkCompletedSets: r.artwork?.completedSets ?? null,
    artworkNote: r.artwork?.artworkNote ?? null,
    aiStatus: r.aiStatus ?? null,
    aiImagesOk: r.aiImagesOk ?? null,
    aiImagesTotal: r.aiImagesTotal ?? null,
    raw: r
  };
}

// 行级「今日新增」徽章:createTime(秒)>= 今天本地零点
const TODAY_START_TS = Math.floor(
  new Date(new Date().toDateString()).getTime() / 1000
);
function isNewToday(row: Row): boolean {
  return row.createdAt != null && row.createdAt >= TODAY_START_TS;
}

const keyword = ref("");
const keywordDraft = ref("");
const developer = ref("");
const artworkFilter = ref<"" | "required" | "not_required" | "unset">("");
// 美工真人「出图状态」筛选(口径对齐 products.html):已出图 / 待出图 / 待分配
const artworkStateFilter = ref<"" | "done" | "in_progress" | "to_assign">("");
// 工作阶段主轴(单级):由 AI×美工×listing 三状态在后端组合(stage 参数)。运营待办从左到右走流水线。
// 有 listing = 完成(归档);前 3 段隐含无 listing。默认落「待处理」。
type StageKey = "processing" | "artwork" | "listing_ready" | "listed" | "all";
const stageSeg = ref<StageKey>("processing");
const STAGE_SEGMENTS: { key: StageKey; label: string }[] = [
  { key: "processing", label: "待处理" },
  { key: "artwork", label: "美工流程" },
  { key: "listing_ready", label: "可建 Listing" },
  { key: "listed", label: "已有 Listing" },
  { key: "all", label: "全部" }
];
// 原始细分筛选(常显、不折叠);与 stage 主轴叠加取交集
const aiResultFilter = ref<"" | "has_images" | "no_images">("");
const aiStatusFilter = ref<AiStatusFilter>("");
// 排序方向(按入库时间):默认 新→旧;倒序按钮翻转
const orderDesc = ref(true);
// 创建时间范围筛选(YYYY-MM-DD,含止日当天);预设快捷 + 禁未来(最佳实践)
const dateRange = ref<[string, string] | null>(null);
const dateShortcuts = [
  {
    text: "今天",
    value: () => {
      const d = new Date();
      return [d, d];
    }
  },
  {
    text: "近 7 天",
    value: () => {
      const e = new Date();
      const s = new Date();
      s.setDate(s.getDate() - 6);
      return [s, e];
    }
  },
  {
    text: "近 30 天",
    value: () => {
      const e = new Date();
      const s = new Date();
      s.setDate(s.getDate() - 29);
      return [s, e];
    }
  },
  {
    text: "本月",
    value: () => {
      const e = new Date();
      return [new Date(e.getFullYear(), e.getMonth(), 1), e];
    }
  },
  {
    text: "上月",
    value: () => {
      const n = new Date();
      return [
        new Date(n.getFullYear(), n.getMonth() - 1, 1),
        new Date(n.getFullYear(), n.getMonth(), 0)
      ];
    }
  },
  {
    text: "今年",
    value: () => {
      const e = new Date();
      return [new Date(e.getFullYear(), 0, 1), e];
    }
  }
];
const disableFutureDate = (d: Date) => d.getTime() > Date.now();
// 「清除筛选」:任一筛选(开发人/日期/4 原始细分)激活时显示,一键归零(不含搜索词)
const hasAnyFilter = computed(
  () =>
    !!(
      developer.value ||
      (dateRange.value && dateRange.value.length) ||
      aiResultFilter.value ||
      aiStatusFilter.value ||
      artworkFilter.value ||
      artworkStateFilter.value
    )
);
function clearFilters() {
  developer.value = "";
  dateRange.value = null;
  aiResultFilter.value = "";
  aiStatusFilter.value = "";
  artworkFilter.value = "";
  artworkStateFilter.value = "";
}
// 上下文化筛选:每个阶段只显示在该阶段「有区分度」的原始筛选。
// 待处理 by definition 未提需求 → 其中作图要求/美工出图状态全相同(命中全部或零),无意义,不摆出来。
const STAGE_FILTERS_VISIBLE: Record<StageKey, string[]> = {
  processing: ["ai_result", "ai_status"], // 无图 vs 待审 / AI 各处理态
  artwork: ["artwork_state"], // 待分配 vs 待出图
  listing_ready: ["ai_result", "artwork_state"], // 图来源细分(AI 满意 / 美工已出图)
  listed: [], // 已归档,无细分
  all: ["ai_result", "ai_status", "artwork", "artwork_state"] // 全量
};
const visibleFilters = computed(
  () => STAGE_FILTERS_VISIBLE[stageSeg.value] || []
);
// 切阶段:同步设 stageSeg + 清掉在新阶段不可见的筛选值(避免隐形生效);
// 同一 tick 内一起变 → watch 只触发一次重拉。
function setStage(key: StageKey) {
  if (stageSeg.value === key) return;
  stageSeg.value = key;
  const vis = STAGE_FILTERS_VISIBLE[key] || [];
  if (!vis.includes("ai_result")) aiResultFilter.value = "";
  if (!vis.includes("ai_status")) aiStatusFilter.value = "";
  if (!vis.includes("artwork")) artworkFilter.value = "";
  if (!vis.includes("artwork_state")) artworkStateFilter.value = "";
}
const page = ref(1);
const size = ref(50);

const rows = ref<Row[]>([]);
const total = ref(0);
const newToday = ref(0); // 统计条:今日新增(同筛选范围)
const listLoading = ref(false);
const selectedSku = ref("");
// 开发人视角下拉(来自 listing /developers,服务端已按角色 scoped:admin=全部 / 组长=自己+组员 /
// 普通员工=只有自己)。>1 项才显示下拉。
const devOptions = ref<string[]>([]);

// 右侧:listing 全量详情(抽屉)
const detail = ref<ListingProductDetail | null>(null);
const detailLoading = ref(false);
const detailDrawer = ref(false);
// 抽屉按目标 SKU 驱动:父复用已加载的 detail;组合子件点开时单独加载(复用同一 DetailPanel)
const detailSku = ref("");
const drawerDetail = ref<ListingProductDetail | null>(null);
const drawerLoading = ref(false);
// 命令头下的基本信息块:取已自动加载(选中 SKU)的 MySQL 详情(口径同 DetailPanel)
const mysqlInfo = computed<Record<string, any>>(
  () => detail.value?.sources?.mysql?.data || {}
);
// 美工真人做的图(口径同 DetailPanel.artworkImages,图床直链可直接 <img>)
const meishuImages = computed<string[]>(
  () => (detail.value as any)?.artworkImages || []
);
const hasMeishu = computed<boolean>(() => meishuImages.value.length > 0);
// 美工有图 + 选中美工 tab → 显示美工图视图(无判定/无 AI 重出);否则走 AI 工作流
const showMeishuView = computed<boolean>(
  () => hasMeishu.value && stageTab.value === "meishu"
);
const dimText = computed<string>(() => {
  const d = (mysqlInfo.value.dimensions as any) || {};
  return d.lengthCm || d.widthCm || d.heightCm
    ? `${d.lengthCm ?? "-"} × ${d.widthCm ?? "-"} × ${d.heightCm ?? "-"} cm`
    : "—";
});
const options = reactive<OptionsOut>({
  brands: [],
  categories: [],
  developers: [],
  isAdmin: false,
  artworkFilterAvailable: true,
  dataAsOf: null
});
const route = useRoute();

const selectedRow = computed(
  () => rows.value.find(r => r.sku === selectedSku.value) || null
);

const aiLoading = ref(false);
const aiDetail = ref<AiSkuOut | null>(null);
const imageUrls = ref<Record<string, string>>({});
// 审图态:image.ok 但取 blob 失败(后端 404 等)的 role → 显示「无法加载」而非无限转圈
const failedImageRoles = ref<Set<string>>(new Set());
const viewerOpen = ref(false);
const viewerSrc = ref<string[]>([]);
const viewerInitialIndex = ref(0);
// 套图灯箱(蒙版重绘):editable ImageLightbox 复用商品图工作台那套
const lbOpen = ref(false);
const lbIndex = ref(0);
const lbBusy = ref<string[]>([]);
const dispatchOpen = ref(false); // 左行「美工」按钮切换派美工框(默认收起)
const stageTab = ref<"meishu" | "ai">("meishu"); // 右舞台:美工有图时 美工/AI 双 tab(美工在前、默认选中)
const deciding = ref(false);
let aiSeq = 0;

const form = reactive({
  productName: "",
  competitorUrl: ""
});
const uploadInput = ref<HTMLInputElement | null>(null);
const uploadImages = ref<UploadImage[]>([]);

const latest = computed(() => aiDetail.value?.latest || null);
const history = computed(() => aiDetail.value?.history || []);

// ───────── 按 SKU 隔离的生成态(genMap) ─────────
type Shot = {
  role: string;
  ok: boolean;
  blobUrl?: string;
  loading?: boolean;
  error?: string;
};
type GenSlot = {
  active: boolean;
  kind: "generate" | "regenerate";
  stage: string;
  note: string;
  total: number;
  done: number;
  shots: Record<string, Shot>;
  error: string;
  ctl: { abort(): void; done: Promise<void> } | null;
  // 上游实时「读产品」信息(prompts 阶段流式到达,现在不再丢弃)
  analysisCn: string; // 商品分析(中文,~10s 到)
  competitorCn: string; // 竞品洞察(中文,仅填了竞品时有)
  anchors: Record<string, string>; // 风格锚点 metadata_cn(配色/光线/材质/风格)
  promptCount: number; // 提示词段数(prompts 事件到达即知)
};
const genMap = reactive<Record<string, GenSlot>>({});
function genOf(sku: string): GenSlot {
  let slot = genMap[sku];
  if (!slot) {
    slot = {
      active: false,
      kind: "generate",
      stage: "",
      note: "",
      total: 0,
      done: 0,
      shots: {},
      error: "",
      ctl: null,
      analysisCn: "",
      competitorCn: "",
      anchors: {},
      promptCount: 0
    };
    genMap[sku] = slot;
  }
  return slot;
}
function genActive(sku: string): boolean {
  return !!genMap[sku]?.active;
}
function revokeGenShots(slot: GenSlot) {
  for (const s of Object.values(slot.shots)) {
    if (s.blobUrl) URL.revokeObjectURL(s.blobUrl);
  }
  slot.shots = {};
}
// 「已出」只计真正落地的:有 blobUrl(成功)或 error(失败);还在出图中的骨架占位不算
function genDoneCount(slot: GenSlot): number {
  return Object.values(slot.shots).filter(s => !!s.blobUrl || !!s.error).length;
}

const activeGen = computed<GenSlot | null>(() =>
  selectedSku.value ? genMap[selectedSku.value] || null : null
);
const genShotList = computed<Shot[]>(() => {
  const slot = activeGen.value;
  if (!slot) return [];
  return Object.values(slot.shots);
});
// 风格锚点(metadata_cn)→ 4 个中文标签 chip(到一个亮一个,空的不显示)
const genAnchors = computed<{ label: string; value: string }[]>(() => {
  const a = activeGen.value?.anchors || {};
  return [
    { label: "配色", value: String(a.palette_hint || "") },
    { label: "光线", value: String(a.lighting_hint || "") },
    { label: "材质", value: String(a.material_hint || "") },
    { label: "风格", value: String(a.style_anchor || "") }
  ].filter(x => x.value);
});

function copyTextFallback(text: string) {
  const input = document.createElement("textarea");
  input.value = text;
  input.setAttribute("readonly", "");
  input.style.position = "fixed";
  input.style.left = "-9999px";
  document.body.appendChild(input);
  input.select();
  document.execCommand("copy");
  document.body.removeChild(input);
}

async function copySku(sku: string) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(sku);
    } else {
      copyTextFallback(sku);
    }
    ElMessage.success(`已复制 SKU：${sku}`);
  } catch {
    copyTextFallback(sku);
    ElMessage.success(`已复制 SKU：${sku}`);
  }
}

function unwrap<T>(res: any): T {
  return (res?.data ?? res) as T;
}

async function loadOptions() {
  try {
    const body = unwrap<OptionsOut>(await fetchOptions());
    Object.assign(options, {
      brands: body.brands || [],
      categories: body.categories || [],
      developers: body.developers || [],
      isAdmin: body.isAdmin === true,
      artworkFilterAvailable: body.artworkFilterAvailable !== false,
      dataAsOf: body.dataAsOf ?? null
    });
  } catch {
    ElMessage.warning("筛选项加载失败");
  }
}

// 开发人视角下拉的可选项(listing /developers,已按角色 scoped)
async function loadDevelopers() {
  try {
    const body = unwrap<{ items: string[] }>(await fetchListingDevelopers());
    devOptions.value = body.items || [];
  } catch {
    devOptions.value = [];
  }
}

function buildParams(): ProductListParams {
  // stage 主轴(待处理/美工流程/可建Listing/已有Listing);「全部」不加约束。
  // 「更多筛选」的原始细分(ai/ai_status/作图要求/美工出图)选了才带,与 stage 叠加(后端取交集)。
  return {
    keyword: keyword.value || undefined,
    developer: developer.value || undefined,
    stage: stageSeg.value !== "all" ? stageSeg.value : undefined,
    ai: aiResultFilter.value || undefined,
    ai_status: aiStatusFilter.value || undefined,
    artwork: artworkFilter.value || undefined,
    artwork_state: artworkStateFilter.value || undefined,
    createdFrom: dateRange.value?.[0] || undefined,
    createdTo: dateRange.value?.[1] || undefined,
    page: page.value,
    size: size.value,
    order_by: "create_time",
    order_desc: orderDesc.value
  };
}

let listSeq = 0;
async function loadProducts() {
  const seq = ++listSeq;
  listLoading.value = true;
  clearProcessed(); // 重新拉取 → 已处理(暂留)项清空,真正从列表移除
  try {
    let body: any;
    try {
      body = unwrap<any>(await fetchProducts(buildParams()));
    } catch (e: any) {
      // mwkj 新品录入的写入脉冲期,新建连接偶发超时 → 后端 503,下一次连接即自愈。
      // 对 503 延迟 1s 自动重试一次,把偶发脉冲变成用户无感。
      if (e?.response?.status !== 503) throw e;
      await new Promise(r => setTimeout(r, 1000));
      if (seq !== listSeq) return;
      body = unwrap<any>(await fetchProducts(buildParams()));
    }
    if (seq !== listSeq) return;
    const items: Row[] = (body.rows || []).map(toRow);
    if (!items.length && page.value > 1) {
      page.value = 1;
      return;
    }
    rows.value = items;
    total.value = body.total || 0;
    newToday.value = body.newToday || 0;
    if (!rows.value.some(r => r.sku === selectedSku.value)) {
      selectedSku.value = rows.value[0]?.sku || "";
    }
    loadArtworkGroups(
      items.map(r => r.sku),
      seq
    );
  } catch (e: any) {
    if (seq !== listSeq) return;
    rows.value = [];
    total.value = 0;
    newToday.value = 0;
    ElMessage.error(errMsg(e, "加载失败"));
  } finally {
    if (seq === listSeq) listLoading.value = false;
  }
}

// 单行 AI 状态就地刷新(生成结束 / 决策后,避免整列表重拉抖动)
async function refreshRow(sku: string) {
  try {
    const body = unwrap<any>(
      await fetchProducts({
        keyword: sku,
        page: 1,
        size: 1,
        order_by: "create_time",
        order_desc: true
      })
    );
    const fresh = (body.rows || []).find((r: ProductRow) => r.sku === sku);
    if (!fresh) return;
    const idx = rows.value.findIndex(r => r.sku === sku);
    if (idx >= 0) {
      const prev = rows.value[idx];
      const next = toRow(fresh);
      // 单 SKU 取数无同 SPU 兄弟上下文 → 变体徽章无法重算,沿用旧值避免刷新后丢失
      if (prev.isVariant && !next.isVariant) {
        next.isVariant = prev.isVariant;
        next.variantBadgeLabel = prev.variantBadgeLabel;
      }
      rows.value[idx] = next;
    }
  } catch {
    // 行刷新失败不阻塞
  }
}

// ───────── 操作后「暂留不消失」(乐观更新 + 延迟移除)─────────
// 推进阶段的操作(提作图需求 / 判满意)会让该 SKU 离开当前 tab。不再立刻 burn-down 重拉,
// 而是原地标「已处理 · 已移至 X」+ 撤销 / 查看,下次刷新(loadProducts)才清。
type MovedInfo = { movedTo: StageKey; undo: "withdraw" | "pending" };
const processedRows = reactive<Record<string, MovedInfo>>({});
// 客户端阶段分类(镜像后端 _resolve_stage_sku_filter):有 listing→已有;满意 或 美工已出图→可建;要作图→美工流程;否则待处理
function rowStageOf(row: Row): StageKey {
  if ((row.listedCount || 0) > 0) return "listed";
  if (row.aiStatus === "accepted" || row.artworkDone) return "listing_ready";
  if (row.artworkRequired === 1) return "artwork";
  return "processing";
}
function isProcessed(sku: string): boolean {
  return !!processedRows[sku];
}
function movedRow(sku: string): MovedInfo | undefined {
  return processedRows[sku];
}
function stageOfLabel(key: StageKey): string {
  return STAGE_SEGMENTS.find(s => s.key === key)?.label || key;
}
function clearProcessed() {
  Object.keys(processedRows).forEach(k => delete processedRows[k]);
}
// 操作后调用:刷新后若该行已离开当前段(且非「全部」段)→ 标暂留;否则清掉旧标记(自我纠正,失败回滚即不标)
function markProcessed(sku: string, undo: "withdraw" | "pending") {
  if (stageSeg.value === "all") {
    delete processedRows[sku];
    return;
  }
  const row = rows.value.find(r => r.sku === sku);
  if (!row) return;
  if (rowStageOf(row) !== stageSeg.value)
    processedRows[sku] = { movedTo: rowStageOf(row), undo };
  else delete processedRows[sku];
}
function viewMoved(sku: string) {
  const m = processedRows[sku];
  if (m) setStage(m.movedTo);
}
// 撤销:提需求→撤回作图要求(未指派才行);判满意→退回待审。成功后清暂留 + 刷新该行。
async function undoMoved(sku: string) {
  const m = processedRows[sku];
  const row = rows.value.find(r => r.sku === sku);
  if (!m || !row) return;
  try {
    if (m.undo === "withdraw") {
      if (hasDesigner(row)) {
        ElMessage.warning(
          `已派给「${(row.designer || "").trim()}」,无法在此撤回 —— 请联系该美工在美工端撤回`
        );
        return;
      }
      unwrap<any>(await setArtworkRequired({ sku, status: "unset" }));
    } else {
      unwrap<AiImageSetOut>(await decideSkuAi(sku, "pending_review"));
    }
    delete processedRows[sku];
    await refreshRow(sku);
    if (selectedSku.value === sku) hydrateArtwork();
    ElMessage.success("已撤销");
  } catch (e: any) {
    ElMessage.error(errMsg(e, "撤销失败"));
  }
}

function applySearch() {
  keyword.value = keywordDraft.value.trim();
}

watch(
  [
    keyword,
    developer,
    stageSeg,
    aiResultFilter,
    aiStatusFilter,
    artworkFilter,
    artworkStateFilter,
    orderDesc,
    dateRange
  ],
  () => {
    if (page.value !== 1) page.value = 1;
    else loadProducts();
  }
);
watch([page, size], loadProducts);

function selectRow(row: Row) {
  selectedSku.value = row.sku;
  dispatchOpen.value = false; // 纯选中不展开派美工框(只有点「美工」按钮才展开)
}

// 派美工框里的「飞书联系」链接(按 designer 查;查不到则不显示)
const designerContactUrl = ref<string | null>(null);
const designerContactLoading = ref(false);
// 美工名 → 飞书链接缓存:映射极稳定,同名本会话只查一次,避免每次开框都现查飞书(命中即秒出、不闪「查飞书…」)
const designerContactCache = new Map<string, string | null>();
async function loadDesignerContact() {
  designerContactUrl.value = null;
  const r = selectedRow.value;
  const name = (r?.designer || "").trim();
  if (!r || !name || !hasDesigner(r)) return;
  if (designerContactCache.has(name)) {
    designerContactUrl.value = designerContactCache.get(name) ?? null;
    return;
  }
  designerContactLoading.value = true;
  try {
    const res = unwrap<any>(await fetchDesignerContact(name));
    const url = res?.url || null;
    designerContactCache.set(name, url); // 含「查到没映射(null)」也缓存,不再重复现查;网络出错不缓存(下次重试)
    designerContactUrl.value = url;
  } catch {
    designerContactUrl.value = null;
  } finally {
    designerContactLoading.value = false;
  }
}

// 左行「美工」按钮:点击切换派美工框(未选中先选中再展开;已选中则展开/收起)
function toggleDispatch(row: Row) {
  if (selectedSku.value === row.sku) {
    dispatchOpen.value = !dispatchOpen.value;
  } else {
    selectedSku.value = row.sku;
    dispatchOpen.value = true;
  }
  if (dispatchOpen.value) loadDesignerContact();
}

function revokeImages() {
  viewerOpen.value = false;
  viewerSrc.value = [];
  // 只 revoke blob: URL(本地/未镜像走 createObjectURL);图床直链不是 blob,不能也无需 revoke
  for (const url of Object.values(imageUrls.value)) {
    if (url.startsWith("blob:")) URL.revokeObjectURL(url);
  }
  imageUrls.value = {};
  failedImageRoles.value = new Set();
}

async function loadOutputImages(set: AiImageSetOut | null, seq?: number) {
  revokeImages();
  if (!set) return;
  const stale = () => seq !== undefined && seq !== aiSeq;
  // 图床直链:同步一批立即铺上(浏览器原生加载,各格骨架兜底)
  const bed: Record<string, string> = {};
  const blobImgs: AiImageOut[] = [];
  for (const image of set.images || []) {
    if (!image.ok) continue;
    if (image.bedUrl) bed[image.role] = image.bedUrl;
    else if (image.url) blobImgs.push(image);
  }
  if (Object.keys(bed).length) imageUrls.value = { ...imageUrls.value, ...bed };
  // 本地/未镜像:逐张 blob 取图,取到一张刷一张(不整批等最慢那张);切 SKU 即停
  for (const image of blobImgs) {
    if (stale()) return;
    try {
      const blob = await loadProductOpsAiImageBlob(image.url!);
      if (stale()) return;
      imageUrls.value = {
        ...imageUrls.value,
        [image.role]: URL.createObjectURL(blob)
      };
    } catch {
      if (stale()) return;
      // 取 blob 失败:记下该 role,模板显示「无法加载」而非无限转圈
      failedImageRoles.value = new Set(failedImageRoles.value).add(image.role);
    }
  }
}

async function loadAi() {
  const sku = selectedSku.value;
  if (!sku) {
    aiDetail.value = null;
    revokeImages();
    return;
  }
  const seq = ++aiSeq;
  aiLoading.value = true;
  let latest: AiImageSetOut | null = null;
  let ok = false;
  try {
    const body = unwrap<AiSkuOut>(await fetchSkuAi(sku));
    if (seq !== aiSeq) return;
    aiDetail.value = body;
    latest = body.latest;
    ok = true;
    hydrateFormFromCurrent();
    hydrateRestyle();
  } catch (e: any) {
    if (seq !== aiSeq) return;
    aiDetail.value = null;
    revokeImages();
    ElMessage.error(errMsg(e, "AI 状态加载失败"));
  } finally {
    // 数据到手即撤遮罩:面板立即出来,图片随后异步逐张铺(各格骨架兜底),不整面板灰着等图
    if (seq === aiSeq) aiLoading.value = false;
  }
  if (ok) loadOutputImages(latest, seq);
}

watch(selectedSku, () => {
  // 切 SKU 立即清空旧图/旧详情,避免旧图残留到新数据 fetch 回来才替换(观感像没切干净)
  revokeImages(); // AI 套图 imageUrls → {}
  aiDetail.value = null; // 旧套图(galleryItems)即时清空,aiLoading 遮罩覆盖加载态
  detail.value = null; // 旧美工图来源(detail.artworkImages)即时清空
  loadAi();
  loadDetail();
});

let detailSeq = 0;
async function loadDetail() {
  const sku = selectedSku.value;
  if (!sku) {
    detail.value = null;
    return;
  }
  const seq = ++detailSeq;
  detailLoading.value = true;
  try {
    const body = unwrap<ListingProductDetail>(await fetchListingDetail(sku));
    if (seq !== detailSeq) return;
    detail.value = body;
  } catch (e: any) {
    if (seq !== detailSeq) return;
    detail.value = null;
    ElMessage.error(errMsg(e, "详情加载失败"));
  } finally {
    if (seq === detailSeq) detailLoading.value = false;
  }
}

// 打开详情抽屉看任意 SKU(父或组合子件)的全量详情。父复用已加载的 detail 免重复请求。
let drawerSeq = 0;
async function openDetail(sku: string) {
  if (!sku) return;
  detailSku.value = sku;
  detailDrawer.value = true;
  if (sku === selectedSku.value && detail.value) {
    drawerDetail.value = detail.value;
    drawerLoading.value = false;
    return;
  }
  const seq = ++drawerSeq;
  drawerLoading.value = true;
  drawerDetail.value = null;
  try {
    const body = unwrap<ListingProductDetail>(await fetchListingDetail(sku));
    if (seq !== drawerSeq) return;
    drawerDetail.value = body;
  } catch (e: any) {
    if (seq !== drawerSeq) return;
    drawerDetail.value = null;
    ElMessage.error(errMsg(e, "详情加载失败"));
  } finally {
    if (seq === drawerSeq) drawerLoading.value = false;
  }
}

onMounted(async () => {
  // 从作图队列「点开」过来:?sku=XXX → 预填搜索定位该 SKU 并选中
  const qsku = route.query.sku;
  if (qsku) {
    keyword.value = String(qsku);
    keywordDraft.value = String(qsku);
    stageSeg.value = "all"; // 直达单 SKU 时不被阶段挡住
  }
  await Promise.all([loadOptions(), loadDevelopers(), loadProducts()]);
  if (selectedSku.value) {
    loadAi();
    loadDetail();
  }
});

onUnmounted(() => {
  for (const slot of Object.values(genMap)) {
    if (slot.ctl) slot.ctl.abort();
    revokeGenShots(slot);
  }
  revokeImages();
});

function hydrateFormFromCurrent() {
  const row = selectedRow.value;
  const snap = latest.value?.inputSnapshot || {};
  const suggested = aiDetail.value?.suggestedInput || null;
  form.productName = String(
    snap.product_name || suggested?.productName || row?.productName || ""
  );
  form.competitorUrl = String(
    snap.competitor_url || suggested?.competitorUrl || ""
  );
  loadListingCopy(); // 选中行 → 加载有效文案(manual 覆盖优先)填入可编辑区
  uploadImages.value = [];
  nextTick(() => {
    if (uploadInput.value) uploadInput.value.value = "";
  });
}

function errMsg(e: any, fallback: string): string {
  const d = e?.response?.data?.detail;
  if (typeof d === "string" && d) return d;
  return e?.message || fallback;
}

function fmtDate(value?: string | number | null): string {
  if (value === null || value === undefined || value === "") return "—";
  const d =
    typeof value === "number"
      ? new Date(value < 1e12 ? value * 1000 : value)
      : new Date(String(value));
  if (Number.isNaN(d.getTime())) return "—";
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function aiStatusLabel(status?: string | null): string {
  const map: Record<string, string> = {
    seen: "待 AI 出图",
    queued: "待 AI 出图",
    generating: "生成中",
    waiting_input: "待补信息",
    pending_review: "待审",
    accepted: "满意",
    sent_to_artwork: "发美工",
    failed: "AI 出图失败",
    skipped: "已跳过"
  };
  return status ? map[status] || status : "待 AI 出图";
}

function aiTone(status?: string | null): string {
  if (status === "accepted") return "success";
  if (status === "sent_to_artwork") return "brand";
  if (status === "generating") return "brand";
  if (status === "pending_review") return "warning";
  if (status === "waiting_input" || status === "failed") return "warning";
  return "muted";
}

function roleLabel(role: string): string {
  // 上游 draw-dev variant_id 可变(默认 9),已知给中文,未命中 prettify。
  const map: Record<string, string> = {
    hero_white: "白底主图",
    dimension_chart: "尺寸图",
    icon_usecase: "卖点图",
    close_detail: "细节图",
    close_detail_scene: "细节图",
    close_detail_back: "细节图·背面",
    close_detail_macro: "细节图·微距",
    wide_scene: "场景图",
    wide_scene_a_text: "场景图 A·带字",
    wide_scene_a_clean: "场景图 A·无字",
    wide_scene_b: "场景图 B",
    wide_scene_b_text: "场景图 B·带字",
    wide_scene_b_clean: "场景图 B·无字",
    multi_scene_grid: "组合图",
    packaging: "包装图",
    sku_comparison: "规格对比图",
    lifestyle: "场景图",
    dimensions: "尺寸图",
    detail: "细节图",
    infographic: "卖点图",
    package: "包装图"
  };
  return map[role] || role.replace(/_/g, " ");
}

const galleryItems = computed(() => {
  const set = latest.value;
  if (!set) return [];
  const order = (set.prompts || [])
    .map((p: any) => String(p.role || ""))
    .filter(Boolean);
  const images = [...(set.images || [])];
  images.sort((a, b) => {
    const ai = order.indexOf(a.role);
    const bi = order.indexOf(b.role);
    return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi);
  });
  return images;
});

// 灯箱用的套图(只含已成功取到图的 role);editable → 灯箱里可「修改这张」蒙版重绘
const lbShots = computed(() =>
  galleryItems.value
    .filter(im => imageUrls.value[im.role])
    .map(im => ({
      role: im.role,
      label: roleLabel(im.role),
      url: imageUrls.value[im.role],
      prompt:
        (latest.value?.prompts || []).find((p: any) => p.role === im.role)
          ?.prompt_en || ""
    }))
);

function openGalleryImage(role: string) {
  if (!imageUrls.value[role]) return;
  const idx = lbShots.value.findIndex(s => s.role === role);
  if (idx < 0) return;
  lbIndex.value = idx;
  lbOpen.value = true;
}

// 单张重绘:灯箱 emit('regenerate') → 调后端 edit-image → 只局部换这一张(不刷整套)
async function onEditSkuImage(p: {
  role: string;
  prompt: string;
  mask: string | null;
  quality: string;
}) {
  const sku = selectedSku.value;
  const set = latest.value;
  if (!sku || !set || lbBusy.value.includes(p.role)) return;
  lbBusy.value = [...lbBusy.value, p.role];
  try {
    const updated = unwrap<AiImageSetOut>(
      await editSkuImage(sku, {
        image_set_id: set.id,
        role: p.role,
        prompt: p.prompt,
        mask: p.mask ? { base64: p.mask, filename: "mask.png" } : undefined,
        quality: p.quality
      })
    );
    if (aiDetail.value) aiDetail.value = { ...aiDetail.value, latest: updated };
    // 同 URL 被后端标 immutable 缓存 → 加 cache-bust 取新图,局部换这一张
    const img = (updated.images || []).find(i => i.role === p.role && i.url);
    if (img?.url) {
      const blob = await loadProductOpsAiImageBlob(
        `${img.url}?v=${Date.now()}`
      );
      const old = imageUrls.value[p.role];
      imageUrls.value = {
        ...imageUrls.value,
        [p.role]: URL.createObjectURL(blob)
      };
      if (old) {
        try {
          URL.revokeObjectURL(old);
        } catch {
          /* ignore */
        }
      }
    }
    ElMessage.success(`「${roleLabel(p.role)}」已重绘`);
  } catch (e: any) {
    ElMessage.error(errMsg(e, "单张重绘失败"));
  } finally {
    lbBusy.value = lbBusy.value.filter(r => r !== p.role);
  }
}

// 补尺寸图(单张):运营手填真实尺寸 → 后端 /dimension-image 出 1 张 dimension_chart,
// 按 role 合并进当前套图(套图本身全降级不含尺寸图;此入口单独补/换这一张)。
const dimsInput = ref("");
const dimsBusy = ref(false);
const dimsValid = computed(() => /\d/.test(dimsInput.value));
async function runDimensionImage() {
  const sku = selectedSku.value;
  const set = latest.value;
  const dims = dimsInput.value.trim();
  if (!sku || !set || dimsBusy.value) return;
  if (!dimsValid.value) {
    ElMessage.warning("尺寸必须包含数字,例如 30 x 20 x 10 cm");
    return;
  }
  dimsBusy.value = true;
  try {
    const updated = unwrap<AiImageSetOut>(
      await dimensionImageSku(sku, { dimensions: dims, image_set_id: set.id })
    );
    if (aiDetail.value) aiDetail.value = { ...aiDetail.value, latest: updated };
    // dimension_chart 可能是新增/替换;cache-bust 取这张 blob 铺进 gallery
    const img = (updated.images || []).find(
      i => i.role === "dimension_chart" && i.url
    );
    if (img?.url) {
      const blob = await loadProductOpsAiImageBlob(
        `${img.url}?v=${Date.now()}`
      );
      const old = imageUrls.value["dimension_chart"];
      imageUrls.value = {
        ...imageUrls.value,
        dimension_chart: URL.createObjectURL(blob)
      };
      if (old) {
        try {
          URL.revokeObjectURL(old);
        } catch {
          /* ignore */
        }
      }
    }
    ElMessage.success("尺寸图已生成并加入套图");
    dimsInput.value = "";
  } catch (e: any) {
    ElMessage.error(errMsg(e, "生成尺寸图失败"));
  } finally {
    dimsBusy.value = false;
  }
}

function openOriginalImage() {
  const url = selectedRow.value?.imageUrl;
  if (!url) return;
  viewerSrc.value = [localProductImage(url)];
  viewerInitialIndex.value = 0;
  viewerOpen.value = true;
}

// 美工图看大图(普通灯箱,非蒙版编辑 —— 美工图不归 AI 重绘)
function openMeishuViewer(i: number) {
  const list = meishuImages.value;
  if (!list.length) return;
  viewerSrc.value = list.map(url => localProductImage(url));
  viewerInitialIndex.value = Math.max(0, i);
  viewerOpen.value = true;
}

function createListing(sku: string) {
  window.open(
    resolveListingAppUrl(
      `/listing-app/index.html?sku=${encodeURIComponent(sku)}`
    ),
    "_blank"
  );
}

// 审图裁决(三态、可逆):纯 AI 侧状态,不再联动作图要求 / 建 Listing(解耦)。
async function decide(
  decision: "pending_review" | "accepted" | "sent_to_artwork"
) {
  const row = selectedRow.value;
  if (!row || !latest.value) return;
  deciding.value = true;
  try {
    const updated = unwrap<AiImageSetOut>(await decideSkuAi(row.sku, decision));
    ElMessage.success(
      decision === "accepted"
        ? "已标记满意"
        : decision === "sent_to_artwork"
          ? "已标记不满意"
          : "已退回待审"
    );
    if (aiDetail.value) {
      aiDetail.value.latest = updated;
      aiDetail.value.history = aiDetail.value.history.map(item =>
        item.id === updated.id ? updated : item
      );
      if (!aiDetail.value.history.some(item => item.id === updated.id)) {
        aiDetail.value.history.unshift(updated);
      }
      aiDetail.value.state = aiDetail.value.state
        ? { ...aiDetail.value.state, status: decision, latestSetId: updated.id }
        : null;
    }
    // 操作后暂留:不再 burn-down 重拉。就地刷新该行;判满意→已离开本段则标「已处理·已移至可建 Listing」(可撤销退回待审)
    await refreshRow(row.sku);
    if (decision === "accepted") markProcessed(row.sku, "pending");
    else delete processedRows[row.sku];
  } catch (e: any) {
    ElMessage.error(errMsg(e, "判断失败"));
  } finally {
    deciding.value = false;
  }
}

// 当前裁决态(待审/满意/不满意)— 决策区三态分段控件据此高亮 + 切换/退回(可逆)
const verdict = computed<"pending_review" | "accepted" | "sent_to_artwork">(
  () => {
    const s =
      aiDetail.value?.state?.status || selectedRow.value?.aiStatus || "";
    if (s === "accepted") return "accepted";
    if (s === "sent_to_artwork") return "sent_to_artwork";
    return "pending_review";
  }
);
function setVerdict(v: "pending_review" | "accepted" | "sent_to_artwork") {
  if (deciding.value || v === verdict.value) return;
  decide(v);
}
// 不满意 → 显式派给美工:提交作图需求，由美工主管预估套数(复用 saveArtwork,走 listing /artwork-required,owner 校验)
// 提交/保存作图需求:把未设置/不作图置为「要作图」(+ 备注)
async function submitArtworkRequest() {
  awStatus.value = "required";
  await saveArtwork();
  // 提需求后该 SKU 离开「待处理」→ 暂留标记(可撤销 / 查看),不立刻消失
  if (selectedRow.value) markProcessed(selectedRow.value.sku, "withdraw");
}
// 标记不做图(本产品不需要作图)
async function markNotRequired() {
  awStatus.value = "not_required";
  await saveArtwork();
}
// 撤销作图需求:已指派给某美工则不允许(需联系美工在美工端撤回);未指派 → 回未设置
async function withdrawArtworkRequest() {
  const row = selectedRow.value;
  if (!row) return;
  if (hasDesigner(row)) {
    ElMessage.warning(
      `已派给「${(row.designer || "").trim()}」,无法在此撤回 —— 请联系该美工在美工端撤回`
    );
    return;
  }
  awStatus.value = "unset";
  await saveArtwork();
}

function triggerUpload() {
  uploadInput.value?.click();
}

async function onPickFiles(e: Event) {
  const input = e.target as HTMLInputElement;
  const files = Array.from(input.files || []).slice(0, 6);
  uploadImages.value = [];
  for (const file of files) {
    const base64 = await fileToBase64(file);
    uploadImages.value.push({ base64, filename: file.name, hint: "" });
  }
}

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result || "");
      resolve(text.includes(",") ? text.split(",", 2)[1] : text);
    };
    reader.onerror = () => reject(new Error("图片读取失败"));
    reader.readAsDataURL(file);
  });
}

function stageLabel(stage: string): string {
  return (
    {
      download_main_image: "下载主图",
      regenerate: "重写风格提示词",
      prompts: "生成提示词",
      images: "生成图片"
    }[stage] || stage
  );
}

/**
 * 出图事件回调工厂:闭包绑定 sku,只更新 genMap[sku],并带 sku 守卫。
 * 杜绝「切到别的 SKU 后旧流的事件污染当前选中」的串台。
 */
function makeHandler(sku: string) {
  return (ev: ProductOpsGenerateEvent) => {
    const slot = genMap[sku];
    if (!slot) return; // slot 已被清理
    switch (ev.type) {
      case "queued": {
        const pos = Number(ev.position || 0);
        slot.stage = "全局队列排队中";
        slot.note =
          pos > 1 ? `前面还有 ${pos - 1} 个出图任务` : "等待全局出图锁";
        break;
      }
      case "stage":
        slot.stage = stageLabel(ev.stage);
        break;
      case "progress": {
        if (ev.phase === "prompts") {
          const pe: any = ev.event || {};
          if (pe.type === "prompts") {
            slot.note = "提示词已生成,逐张出图中";
            // 预置骨架槽位:拿到角色就铺出 N 个「出图中」占位,随后逐张被真图替换。
            // 对照「套图直出」工作台(DrawDevTab 的 live.prompts 预置),生成早期即给出形态,
            // 不再只摆一张源图等几分钟。
            const prompts: any[] = Array.isArray(pe.prompts) ? pe.prompts : [];
            slot.promptCount = prompts.length;
            if (prompts.length > slot.total) slot.total = prompts.length;
            for (const p of prompts) {
              const role = String(p?.role || "");
              if (role && !slot.shots[role]) {
                slot.shots[role] = { role, ok: true, loading: true };
              }
            }
          } else if (pe.type === "analysis_cn") {
            // 商品分析(中文,~10s 就到)— 实时点亮,替代干等
            slot.analysisCn = String(pe.text || "");
            slot.note = "已读懂商品,生成提示词中";
          } else if (pe.type === "metadata_cn") {
            // 风格锚点(配色/光线/材质/风格)+ 竞品洞察(中文,可能晚到)
            if (pe.metadata_cn && typeof pe.metadata_cn === "object")
              slot.anchors = pe.metadata_cn;
            if (pe.competitor_insights_cn)
              slot.competitorCn = String(pe.competitor_insights_cn);
          } else {
            slot.note = "分析商品信息";
          }
        } else if (ev.phase === "images") {
          const e: any = ev.event || {};
          if (e.type === "start") {
            slot.note = "图片任务已启动";
            if (typeof e.total === "number" && e.total > slot.total)
              slot.total = e.total;
          } else if (e.type === "image" && e.role) {
            const role = String(e.role);
            if (e.ok && e.url) {
              const cur = slot.shots[role];
              if (cur?.blobUrl) URL.revokeObjectURL(cur.blobUrl);
              slot.shots[role] = { role, ok: true, loading: true };
              // 异步取 blob,出一张渲染一张(再次守卫 slot 仍存活 + sku 未被换流)
              loadProductOpsAiImageBlob(String(e.url))
                .then(blob => {
                  const live = genMap[sku];
                  if (!live || live !== slot) {
                    return; // slot 已被新流替换/清理
                  }
                  const url = URL.createObjectURL(blob);
                  slot.shots[role] = { role, ok: true, blobUrl: url };
                  slot.done = genDoneCount(slot);
                })
                .catch(() => {
                  if (slot.shots[role])
                    slot.shots[role] = {
                      role,
                      ok: false,
                      error: "图片加载失败"
                    };
                  slot.done = genDoneCount(slot);
                });
            } else {
              slot.shots[role] = {
                role,
                ok: false,
                error: e.error || "生成失败"
              };
              slot.done = genDoneCount(slot);
            }
            slot.note = `${roleLabel(role)} ${e.ok ? "完成" : "失败"}`;
          }
        }
        break;
      }
      case "warning":
        slot.note = ev.message;
        break;
      case "persisted": {
        slot.active = false;
        slot.total = ev.imageSet.imagesTotal || slot.total;
        slot.done = ev.imageSet.imagesOk || slot.done;
        // 刷新该行状态
        refreshRow(sku);
        // 若仍是当前选中,把套图灌进审图态
        if (sku === selectedSku.value) {
          if (aiDetail.value) {
            aiDetail.value.latest = ev.imageSet;
            aiDetail.value.history = [
              ev.imageSet,
              ...aiDetail.value.history.filter(h => h.id !== ev.imageSet.id)
            ];
            aiDetail.value.state = aiDetail.value.state
              ? {
                  ...aiDetail.value.state,
                  status: "pending_review",
                  latestSetId: ev.imageSet.id
                }
              : null;
          } else {
            aiDetail.value = {
              sku: ev.imageSet.sku,
              latest: ev.imageSet,
              history: [ev.imageSet],
              state: null,
              suggestedInput: null
            };
          }
          loadOutputImages(ev.imageSet);
        }
        ElMessage.success(
          `${sku} AI 套图已生成 ${ev.imageSet.imagesOk}/${ev.imageSet.imagesTotal} 张`
        );
        break;
      }
      case "error":
        slot.error = ev.user_hint || ev.message || "生成失败";
        slot.active = false;
        if (sku === selectedSku.value) {
          ElMessage.error(slot.error);
          loadAi();
        }
        break;
      case "done":
        slot.active = false;
        break;
    }
  };
}

async function runGenerate(sku: string = selectedSku.value) {
  if (!sku) return;
  const slot = genOf(sku);
  if (slot.active) return; // 同 sku 已在跑,忽略重复
  if (slot.ctl) slot.ctl.abort();
  revokeGenShots(slot);
  Object.assign(slot, {
    active: true,
    kind: "generate",
    stage: "准备 AI 出图输入",
    note: "",
    total: 0,
    done: 0,
    error: ""
  });

  // 输入:当前选中 SKU 用右栏 form / 上传图;批量(非选中)只能用 listing 自动输入。
  const useForm = sku === selectedSku.value;
  const row = rows.value.find(r => r.sku === sku) || null;
  const images = useForm
    ? uploadImages.value.map((img, idx) => ({
        base64: img.base64,
        filename: img.filename,
        slot: idx === 0 ? "primary" : `reference_${idx}`,
        hint: img.hint.trim()
      }))
    : [];

  const ctl = generateSkuAiStream(
    sku,
    {
      product_name:
        (useForm ? form.productName.trim() : row?.productName || "") ||
        undefined,
      // 套图全降级:不再传 dimensions → 上游固定不出尺寸图(后端亦兜底)。
      competitor_url: useForm
        ? form.competitorUrl.trim() || undefined
        : undefined,
      images,
      listing_copy: useForm ? buildListingCopy() : undefined
    },
    makeHandler(sku)
  );
  slot.ctl = ctl;
  try {
    await ctl.done;
  } catch {
    // 中止 / 流错误已在 handler 里处理
  } finally {
    if (genMap[sku] === slot) {
      slot.ctl = null;
      slot.active = false;
    }
  }
}

function selectVersion(item: AiImageSetOut) {
  if (!aiDetail.value) return;
  aiDetail.value.latest = item;
  loadOutputImages(item);
}

// ───────── 阶段驱动 ─────────
type Phase = "empty" | "prepare" | "generating" | "review" | "done";
const phase = computed<Phase>(() => {
  if (!selectedRow.value) return "empty";
  if (genActive(selectedSku.value)) return "generating";
  const st = aiDetail.value?.state?.status || selectedRow.value.aiStatus || "";
  if (st === "generating") return "generating";
  if (st === "pending_review") return "review";
  if (st === "accepted" || st === "sent_to_artwork") return "done";
  return latest.value ? "review" : "prepare";
});

// 列表行 AI 状态(行内 aiStatus,生成中实时覆盖)
function rowAiStatus(row: Row): string | null {
  if (genActive(row.sku)) return "generating";
  return row.aiStatus ?? null;
}

// 美工真人作图/出图状态(口径对齐 products.html)
function hasDesigner(row: Row): boolean {
  const d = (row.designer || "").trim();
  return !!d && d !== "未分配" && d !== "待分配";
}
// 左行「美工」按钮文案:只显状态、不带美工名(名字挪到展开的派美工框里)
function meishuStatusLabel(row: Row): string {
  if (row.artworkDone) return "已出图";
  if (hasDesigner(row)) return "待出图";
  if (row.artworkRequired === 1) {
    const n = Number(row.artworkRequiredSets);
    return n > 0 ? `要作图${n}套` : "要作图";
  }
  if (row.artworkRequired === 0) return "不作图";
  return "未设置";
}
// 美工状态彩色:已出图=绿 / 待出图=橙 / 要作图=蓝 / 不作图·未设置=灰
function meishuTone(row: Row): string {
  if (row.artworkDone) return "success";
  if (hasDesigner(row)) return "warning";
  if (row.artworkRequired === 1) return "brand";
  return "muted";
}
// 派美工框里的「作图需求」状态文案
function requirementText(row: Row): string {
  if (row.artworkRequired === 1) {
    const n = Number(row.artworkRequiredSets);
    if (!(n > 0)) return "要作图 · 待美工主管预估";
    return hasDesigner(row) ? `要作图 ${n} 套` : `要作图 ${n} 套 · 待分配`;
  }
  if (row.artworkRequired === 0) return "不作图";
  return "未设置";
}
// 右舞台头部事实用的「出图状态」文案(已出图/待出图/待分配/—)
function artworkOutLabel(row: Row): string {
  const d = (row.designer || "").trim();
  if (row.artworkDone) return hasDesigner(row) ? `已出图 · ${d}` : "已出图";
  if (hasDesigner(row)) return `待出图 · ${d}`;
  if (row.artworkRequired === 1) return "待分配";
  return "—";
}
// 不作图 / 未设置且无任何美工动作 → 不渲染出图 fact(避免噪音)
function showArtworkOut(row: Row): boolean {
  return artworkOutLabel(row) !== "—";
}
// 主管维护的作图套数；仅在有出图动作时随出图状态展示
function artworkProgressText(row: Row): string {
  const req = Number(row.artworkRequiredSets);
  if (!(req > 0)) return "";
  return `作图 ${req} 套`;
}

// ───────── 单 SKU 作图要求(行内设作图要求 + 上传主图,复用 listing 写端点) ─────────
const awStatus = ref<ArtworkStatus>("unset");
const awNote = ref(""); // 作图备注(给美工的说明);随 SKU 切换清空,留空则不覆盖旧备注(后端 COALESCE)
const awSaving = ref(false);
function hydrateArtwork() {
  const row = selectedRow.value;
  awStatus.value =
    row?.artworkRequired === 1
      ? "required"
      : row?.artworkRequired === 0
        ? "not_required"
        : "unset";
  awNote.value = row?.artworkNote || ""; // 预填已发的作图备注,运营可见可补充
}
async function saveArtwork() {
  const row = selectedRow.value;
  if (!row || awSaving.value) return;
  awSaving.value = true;
  try {
    const res = unwrap<any>(
      await setArtworkRequired({
        sku: row.sku,
        status: awStatus.value,
        note: awNote.value.trim() || undefined
      })
    );
    row.artworkRequired = res.artworkRequired ?? null;
    row.artworkStatus = res.status;
    row.artworkRequiredSets = res.artworkRequiredSets ?? null;
    ElMessage.success("作图要求已更新");
  } catch (e: any) {
    ElMessage.error(errMsg(e, "更新失败(可能无权限改非自己名下产品)"));
    hydrateArtwork();
  } finally {
    awSaving.value = false;
  }
}

// 上传/替换主图(listing /upload-main-image,后端 owner 校验)
const mainUploadInput = ref<HTMLInputElement | null>(null);
const mainUploading = ref(false);
function triggerMainUpload() {
  mainUploadInput.value?.click();
}
async function onMainUpload(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  if (input) input.value = "";
  const row = selectedRow.value;
  if (!file || !row || mainUploading.value) return;
  mainUploading.value = true;
  try {
    const res = unwrap<any>(await uploadMainImage(row.sku, file));
    if (res.url) row.imageUrl = res.url;
    ElMessage.success("主图已替换");
    loadDetail();
  } catch (e: any) {
    ElMessage.error(errMsg(e, "上传失败(可能无权限改非自己名下产品)"));
  } finally {
    mainUploading.value = false;
  }
}

// ───────── 批量:多选 + 批量设美工作图状态 + 批量「开始 AI 出图」 ─────────
const selectedSkus = ref<Set<string>>(new Set());
const groupsMap = ref<Map<string, ArtworkGroupOut>>(new Map());
const bulkStatus = ref<ArtworkStatus | "">("");
const bulkSaving = ref(false);

async function loadArtworkGroups(skus: string[], seq: number) {
  if (!skus.length) {
    if (seq === listSeq) groupsMap.value = new Map();
    return;
  }
  try {
    const body = unwrap<{ items: ArtworkGroupOut[] }>(
      await fetchArtworkGroups(skus)
    );
    if (seq !== listSeq) return; // 过期响应:期间已翻页/重拉,丢弃,防旧页组数据盖新页(组框闪没)
    const m = new Map<string, ArtworkGroupOut>();
    for (const g of body.items || []) {
      for (const sku of g.skus || []) m.set(String(sku), g);
    }
    groupsMap.value = m;
  } catch {
    if (seq === listSeq) groupsMap.value = new Map();
  }
}

const groupDialogVisible = ref(false);
const editingGroupId = ref<number | null>(null);
const groupSaving = ref(false);
const groupForm = reactive<{
  groupType: ArtworkGroupWriteIn["groupType"];
  note: string;
  skus: string[];
}>({
  groupType: "variant",
  note: "",
  skus: []
});

function openCreateGroup() {
  if (selectedSkus.value.size < 2) {
    ElMessage.warning("请至少选择 2 个 SKU 再关联");
    return;
  }
  editingGroupId.value = null;
  groupForm.groupType = "variant";
  groupForm.note = "";
  groupForm.skus = [...selectedSkus.value];
  groupDialogVisible.value = true;
}

function removeGroupSku(sku: string) {
  groupForm.skus = groupForm.skus.filter(s => s !== sku);
}

async function saveGroup() {
  const skus = [...groupForm.skus];
  if (skus.length < 2) {
    ElMessage.warning("一个关联至少需要 2 个 SKU");
    return;
  }
  groupSaving.value = true;
  try {
    const body: ArtworkGroupWriteIn = {
      groupType: groupForm.groupType,
      skus,
      note: groupForm.note.trim() || undefined
    };
    if (editingGroupId.value)
      await updateArtworkGroup(editingGroupId.value, body);
    else await createArtworkGroup(body);
    ElMessage.success(editingGroupId.value ? "关联已更新" : "关联已创建");
    groupDialogVisible.value = false;
    clearSelection();
    await loadProducts();
  } catch (e: any) {
    ElMessage.error(errMsg(e, "关联保存失败"));
  } finally {
    groupSaving.value = false;
  }
}

async function dissolveGroup(groupId: number, closeDialog = false) {
  try {
    await ElMessageBox.confirm(
      "解散这个作图关联？成员 SKU 将恢复单独展示。",
      "解散关联",
      {
        type: "warning",
        confirmButtonText: "解散",
        cancelButtonText: "取消"
      }
    );
  } catch {
    return;
  }
  try {
    await deleteArtworkGroup(groupId);
    ElMessage.success("关联已解散");
    if (closeDialog) groupDialogVisible.value = false;
    await loadProducts();
  } catch (e: any) {
    ElMessage.error(errMsg(e, "解散失败"));
  }
}

type DisplayItem =
  | {
      kind: "groupHead";
      key: string;
      group: ArtworkGroupOut;
      present: number;
      total: number;
    }
  | {
      kind: "row";
      key: string;
      row: Row;
      groupId?: number;
      gFirst?: boolean;
      gLast?: boolean;
    };

const displayItems = computed<DisplayItem[]>(() => {
  const out: DisplayItem[] = [];
  const emitted = new Set<number>();
  const arr = rows.value;
  for (const row of arr) {
    const group = groupsMap.value.get(row.sku);
    if (group && !emitted.has(group.groupId)) {
      emitted.add(group.groupId);
      const members = arr.filter(
        r => groupsMap.value.get(r.sku)?.groupId === group.groupId
      );
      out.push({
        kind: "groupHead",
        key: `gh-${group.groupId}`,
        group,
        present: members.length,
        total: (group.skus || []).length
      });
      members.forEach((r, i) =>
        out.push({
          kind: "row",
          key: r.sku,
          row: r,
          groupId: group.groupId,
          gFirst: i === 0,
          gLast: i === members.length - 1
        })
      );
    } else if (group && emitted.has(group.groupId)) {
      continue;
    } else {
      out.push({ kind: "row", key: row.sku, row });
    }
  }
  return out;
});

function openEditGroup(group: ArtworkGroupOut) {
  editingGroupId.value = group.groupId;
  groupForm.groupType = group.groupType;
  groupForm.note = group.note || "";
  groupForm.skus = [...(group.skus || [])];
  groupDialogVisible.value = true;
}

function toggleSelect(sku: string) {
  const s = new Set(selectedSkus.value);
  s.has(sku) ? s.delete(sku) : s.add(sku);
  selectedSkus.value = s;
}
function selectPage() {
  const s = new Set(selectedSkus.value);
  const allOn = rows.value.every(r => s.has(r.sku));
  if (allOn) rows.value.forEach(r => s.delete(r.sku));
  else rows.value.forEach(r => s.add(r.sku));
  selectedSkus.value = s;
}
function clearSelection() {
  selectedSkus.value = new Set();
}
async function applyBulk() {
  const skus = [...selectedSkus.value];
  if (!skus.length || !bulkStatus.value || bulkSaving.value) return;
  bulkSaving.value = true;
  try {
    const status = bulkStatus.value as ArtworkStatus;
    const res = unwrap<any>(
      await setArtworkRequiredBatch({
        skus,
        status
      })
    );
    const updated = res.updated ?? 0;
    const missing = (res.missing || []).length;
    const blocked = (res.blocked || []).length;
    ElMessage.success(
      `已更新 ${updated} 个${missing ? `,${missing} 个无权限/不存在` : ""}`
    );
    if (blocked) {
      ElMessage.warning(
        `${blocked} 个已派美工,未改 —— 请联系美工在美工端「退回运营」后再撤回/取消`
      );
    }
    clearSelection();
    await loadProducts();
  } catch (e: any) {
    ElMessage.error(errMsg(e, "批量更新失败"));
  } finally {
    bulkSaving.value = false;
  }
}

// 批量「开始 AI 出图」:前端并发扇出 runGenerate,并发上限 MAX_CONCURRENT,其余排队
const MAX_CONCURRENT = 2;
const bulkGenerating = ref(false);
async function startBulkGenerate() {
  // 选中里取「待 AI 出图 / 待补信息」且未在跑的 SKU
  const targets = [...selectedSkus.value].filter(sku => {
    const row = rows.value.find(r => r.sku === sku);
    const st = row?.aiStatus || "";
    return (
      (st === "queued" ||
        st === "seen" ||
        st === "waiting_input" ||
        st === "") &&
      !genActive(sku)
    );
  });
  if (!targets.length) {
    ElMessage.warning(
      "选中项里没有可 AI 出图的 SKU(仅「待 AI 出图 / 待补信息」可批量发起)"
    );
    return;
  }
  bulkGenerating.value = true;
  ElMessage.success(
    `开始批量 AI 出图 ${targets.length} 个(并发 ${MAX_CONCURRENT})`
  );
  const queue = [...targets];
  async function worker() {
    while (queue.length) {
      const sku = queue.shift();
      if (!sku) break;
      await runGenerate(sku);
    }
  }
  try {
    await Promise.all(
      Array.from({ length: Math.min(MAX_CONCURRENT, queue.length) }, worker)
    );
  } finally {
    bulkGenerating.value = false;
    clearSelection();
  }
}

// 作图准备校验:产品名 + 主图(自动主图或上传)必备。套图固定不出尺寸图(全降级)。
const hasMainImage = computed(
  () => uploadImages.value.length > 0 || !!selectedRow.value?.imageUrl
);
const canGenerate = computed(
  () => !!form.productName.trim() && hasMainImage.value
);
const missingHint = computed(() => {
  const miss: string[] = [];
  if (!form.productName.trim()) miss.push("产品名");
  if (!hasMainImage.value) miss.push("主图(确认 SKU 有主图或手动上传)");
  return miss.length ? `缺少:${miss.join("、")}` : "";
});

const showHistory = ref(false);
const studioOpen = ref(false); // 大作图台 popup(合并 调整输入 + 调整风格)
const restyle = reactive({
  palette_hint: "",
  lighting_hint: "",
  material_hint: "",
  style_anchor: "",
  product_name_en: "",
  hint: ""
});
function hydrateRestyle() {
  const m = (latest.value?.metadata || {}) as Record<string, any>;
  restyle.palette_hint = String(m.palette_hint || "");
  restyle.lighting_hint = String(m.lighting_hint || "");
  restyle.material_hint = String(m.material_hint || "");
  restyle.style_anchor = String(m.style_anchor || "");
  restyle.product_name_en = String(m.product_name_en || "");
  restyle.hint = "";
}
function openStudio() {
  hydrateRestyle(); // 预填 5 风格锚点(来自最新套图 metadata)
  studioOpen.value = true;
}
watch(selectedSku, () => {
  studioOpen.value = false;
  stageTab.value = "meishu"; // 切 SKU 默认回美工 tab(美工有图时美工在前)
  hydrateArtwork();
});

// prepare 阶段「Listing 文案」可编辑覆盖(标题 + 五点/亮点「每条一框」);保存写 manual 覆盖层(后端持久 + 全局生效)
const MAX_BULLETS = 5; // Amazon 五点上限
const BULLET_LIMIT = 255; // 单条五点字符上限(Amazon)
const copyForm = reactive<{
  title: string;
  bullets: string[];
  highlights: string;
}>({
  title: "",
  bullets: [],
  highlights: "" // 亮点是「一整段」(源数据 100% 单条)→ 单文本框;按换行拆/合数组
});
const copyOverridden = ref(false);
const copySaving = ref(false);
const copyEmpty = computed(
  () =>
    !copyForm.title.trim() &&
    !copyForm.bullets.some(b => b.trim()) &&
    !copyForm.highlights.trim()
);
function cleanList(items: string[]): string[] {
  return items.map(s => s.trim()).filter(Boolean);
}
function toLines(v: string): string[] {
  return v
    .split("\n")
    .map(s => s.trim())
    .filter(Boolean);
}
function applyCopyOut(res: ListingCopyOut) {
  copyForm.title = res.title || "";
  copyForm.bullets = [...(res.bullets || [])];
  copyForm.highlights = (res.highlights || []).join("\n");
  copyOverridden.value = !!res.overridden;
}
async function loadListingCopy() {
  copyForm.title = "";
  copyForm.bullets = [];
  copyForm.highlights = "";
  copyOverridden.value = false;
  const sku = selectedRow.value?.sku;
  if (!sku) return;
  try {
    applyCopyOut(unwrap<ListingCopyOut>(await fetchListingCopy(sku)));
  } catch {
    /* 取文案失败不阻塞出图 */
  }
}
async function saveListingCopyOverride() {
  const sku = selectedRow.value?.sku;
  if (!sku || copySaving.value) return;
  copySaving.value = true;
  try {
    const res = unwrap<ListingCopyOut>(
      await saveListingCopy(sku, {
        title: copyForm.title.trim(),
        bullets: cleanList(copyForm.bullets),
        highlights: toLines(copyForm.highlights)
      })
    );
    copyOverridden.value = !!res.overridden;
    ElMessage.success("文案已保存(覆盖飞书原文,出图/详情生效)");
  } catch (e: any) {
    ElMessage.error(errMsg(e, "保存失败(可能无权限改非自己名下产品)"));
  } finally {
    copySaving.value = false;
  }
}
async function restoreListingCopyOverride() {
  const sku = selectedRow.value?.sku;
  if (!sku) return;
  try {
    applyCopyOut(unwrap<ListingCopyOut>(await restoreListingCopy(sku)));
    ElMessage.success("已恢复飞书原文");
  } catch (e: any) {
    ElMessage.error(errMsg(e, "恢复失败"));
  }
}
// 出图用的 listing_copy = 编辑后的有效文案(标题 + 各条五点/亮点);三项皆空 → 不传(降级到上游默认)
function buildListingCopy(): Record<string, any> | undefined {
  const seo_title = copyForm.title.trim();
  const bullets = cleanList(copyForm.bullets);
  const highlights = toLines(copyForm.highlights);
  if (!seo_title && !bullets.length && !highlights.length) return undefined;
  const lc: Record<string, any> = {};
  if (seo_title) lc.seo_title = seo_title;
  if (bullets.length) lc.bullets = bullets;
  if (highlights.length) lc.highlights = highlights;
  return lc;
}

async function runRegenerate(sku: string = selectedSku.value) {
  if (!sku) return;
  const slot = genOf(sku);
  if (slot.active) return;
  if (slot.ctl) slot.ctl.abort();
  revokeGenShots(slot);
  Object.assign(slot, {
    active: true,
    kind: "regenerate",
    stage: "重写风格",
    note: "",
    total: 0,
    done: 0,
    error: ""
  });

  const metadata = {
    palette_hint: restyle.palette_hint.trim(),
    lighting_hint: restyle.lighting_hint.trim(),
    material_hint: restyle.material_hint.trim(),
    style_anchor: restyle.style_anchor.trim(),
    product_name_en: restyle.product_name_en.trim()
  };
  const ctl = regenerateSkuAiStream(
    sku,
    {
      metadata,
      hint: restyle.hint.trim() || undefined,
      listing_copy: buildListingCopy()
    },
    makeHandler(sku)
  );
  slot.ctl = ctl;
  try {
    await ctl.done;
  } catch {
    // 中止 / 流错误已在 handler 里处理
  } finally {
    if (genMap[sku] === slot) {
      slot.ctl = null;
      slot.active = false;
    }
  }
}
</script>

<template>
  <div class="ops-page">
    <section class="ops-shell">
      <!-- ═════════ 左:完整产品台账(≈一半) ═════════ -->
      <aside v-loading="listLoading" class="ledger">
        <!-- 轻量工具栏:漏斗两级分段 + 搜索/筛选 + 统计 -->
        <div class="ledger-bar">
          <div class="bar-top">
            <div class="seg-row" role="tablist" aria-label="工作阶段">
              <button
                v-for="seg in STAGE_SEGMENTS"
                :key="seg.key"
                class="seg"
                :class="{ on: stageSeg === seg.key }"
                type="button"
                role="tab"
                @click="setStage(seg.key)"
              >
                {{ seg.label }}
              </button>
            </div>
            <div class="bar-stat">
              <el-select
                v-if="devOptions.length > 1"
                v-model="developer"
                class="flt-select dev-select"
                :class="{ active: developer }"
                filterable
                clearable
                size="default"
                placeholder="开发人视角"
              >
                <el-option
                  v-for="d in devOptions"
                  :key="d"
                  :label="d"
                  :value="d"
                />
              </el-select>
              <span
                v-if="newToday"
                class="stat-new"
                title="今日新增(当前筛选范围)"
                >今日 <b class="mono">+{{ newToday }}</b></span
              >
              <span class="stat-total" title="当前筛选总数"
                >共 <b class="mono">{{ total }}</b></span
              >
            </div>
          </div>

          <!-- 第 2 行:搜索 · 录入时间 · 排序(找 / 限定范围) -->
          <div class="filter-row scope-row">
            <div class="search-box">
              <button
                class="search-ico"
                type="button"
                title="搜索"
                aria-label="搜索"
                @click="applySearch"
              >
                <svg
                  viewBox="0 0 24 24"
                  width="16"
                  height="16"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                >
                  <circle cx="11" cy="11" r="7" />
                  <path d="m21 21-4.3-4.3" />
                </svg>
              </button>
              <input
                v-model="keywordDraft"
                class="ipt search"
                type="text"
                placeholder="搜索 SKU / 品名 / SPU"
                @keyup.enter="applySearch"
              />
            </div>
            <el-date-picker
              v-model="dateRange"
              type="daterange"
              unlink-panels
              value-format="YYYY-MM-DD"
              format="MM-DD"
              range-separator="→"
              start-placeholder="录入起"
              end-placeholder="录入止"
              :clearable="true"
              :shortcuts="dateShortcuts"
              :disabled-date="disableFutureDate"
              size="default"
              class="qt-daterange"
              :class="{ active: dateRange }"
            />
            <button
              class="sort-btn"
              type="button"
              :title="
                orderDesc
                  ? '按录入时间:新→旧(点击切换为旧→新)'
                  : '按录入时间:旧→新(点击切换为新→旧)'
              "
              @click="orderDesc = !orderDesc"
            >
              <svg
                v-if="orderDesc"
                viewBox="0 0 24 24"
                width="17"
                height="17"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="m3 16 4 4 4-4" />
                <path d="M7 20V4" />
                <path d="M11 4h10" />
                <path d="M11 8h7" />
                <path d="M11 12h4" />
              </svg>
              <svg
                v-else
                viewBox="0 0 24 24"
                width="17"
                height="17"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="m3 8 4-4 4 4" />
                <path d="M7 4v16" />
                <path d="M11 20h10" />
                <path d="M11 16h7" />
                <path d="M11 12h4" />
              </svg>
            </button>
          </div>
          <!-- 第 3 行:状态筛选(上下文化:仅显示在当前阶段有区分度的筛选) -->
          <div
            v-if="visibleFilters.length || hasAnyFilter"
            class="filter-row filters"
          >
            <el-select
              v-if="visibleFilters.includes('ai_result')"
              v-model="aiResultFilter"
              class="flt-select"
              :class="{ active: aiResultFilter }"
              clearable
              size="default"
              placeholder="AI 出图结果"
            >
              <el-option label="已出 AI 图" value="has_images" />
              <el-option label="未出 AI 图" value="no_images" />
            </el-select>
            <el-select
              v-if="visibleFilters.includes('ai_status')"
              v-model="aiStatusFilter"
              class="flt-select"
              :class="{ active: aiStatusFilter }"
              clearable
              size="default"
              placeholder="AI 处理状态"
            >
              <el-option label="待审" value="pending_review" />
              <el-option label="满意" value="accepted" />
              <el-option label="发美工" value="sent_to_artwork" />
              <el-option label="生成中" value="generating" />
              <el-option label="待出图" value="queued" />
              <el-option label="待补信息" value="waiting_input" />
              <el-option label="失败" value="failed" />
            </el-select>
            <el-select
              v-if="visibleFilters.includes('artwork')"
              v-model="artworkFilter"
              class="flt-select"
              :class="{ active: artworkFilter }"
              clearable
              size="default"
              placeholder="作图要求"
            >
              <el-option label="要作图" value="required" />
              <el-option label="不作图" value="not_required" />
              <el-option label="未设置" value="unset" />
            </el-select>
            <el-select
              v-if="visibleFilters.includes('artwork_state')"
              v-model="artworkStateFilter"
              class="flt-select"
              :class="{ active: artworkStateFilter }"
              clearable
              size="default"
              placeholder="美工出图状态"
            >
              <el-option label="已出图" value="done" />
              <el-option label="待出图" value="in_progress" />
              <el-option label="待分配" value="to_assign" />
            </el-select>
            <button
              v-if="hasAnyFilter"
              class="clear-link"
              type="button"
              @click="clearFilters"
            >
              清除筛选
            </button>
          </div>
        </div>

        <!-- 批量条:选本页 + 批量作图要求 + 开始 AI 出图 + 清空 -->
        <div v-if="rows.length" class="bulk-bar">
          <label class="sel-page">
            <input
              type="checkbox"
              :checked="
                rows.length > 0 && rows.every(r => selectedSkus.has(r.sku))
              "
              @change="selectPage"
            />
            <span>选本页</span>
          </label>
          <span v-if="selectedSkus.size" class="sel-count mono"
            >已选 {{ selectedSkus.size }}</span
          >
          <template v-if="selectedSkus.size">
            <button
              class="btn primary xs"
              type="button"
              :disabled="bulkGenerating"
              @click="startBulkGenerate"
            >
              {{ bulkGenerating ? "AI 出图中…" : "开始 AI 出图" }}
            </button>
            <el-select
              v-model="bulkStatus"
              size="small"
              class="bulk-select"
              placeholder="批量作图要求"
            >
              <el-option label="要作图" value="required" />
              <el-option label="不作图" value="not_required" />
              <el-option label="未设置" value="unset" />
            </el-select>
            <button
              class="btn ghost xs"
              type="button"
              :disabled="!bulkStatus || bulkSaving"
              @click="applyBulk"
            >
              {{ bulkSaving ? "应用中…" : "应用" }}
            </button>
            <button class="btn ghost xs" type="button" @click="openCreateGroup">
              关联作图
            </button>
            <button class="btn ghost xs" type="button" @click="clearSelection">
              清空
            </button>
          </template>
        </div>

        <!-- 富行表格(无表头:状态/操作按钮自带标签) -->
        <div class="row-list">
          <input
            ref="mainUploadInput"
            type="file"
            accept="image/*"
            hidden
            @change="onMainUpload"
          />
          <template v-for="item in displayItems" :key="item.key">
            <div v-if="item.kind === 'groupHead'" class="group-head">
              <span class="gh-eyebrow mono">关联组</span>
              <span class="gh-label"
                >{{ item.group.groupLabel }} ·
                {{ item.group.requiredSets }} 套</span
              >
              <span class="gh-count mono"
                >本页 {{ item.present }} / 共 {{ item.total }}</span
              >
              <span class="gh-actions">
                <button
                  class="btn ghost xs"
                  type="button"
                  @click="openEditGroup(item.group)"
                >
                  编辑
                </button>
                <button
                  class="btn ghost xs"
                  type="button"
                  @click="dissolveGroup(item.group.groupId)"
                >
                  解散
                </button>
              </span>
            </div>
            <template v-for="row in [item.row]" v-else :key="row.sku">
              <div
                class="prod-row"
                :class="{
                  on: row.sku === selectedSku,
                  processed: isProcessed(row.sku),
                  'in-group': !!item.groupId,
                  'group-first': item.gFirst,
                  'group-last': item.gLast
                }"
                role="button"
                tabindex="0"
                @click="selectRow(row)"
                @keydown.enter="selectRow(row)"
              >
                <input
                  type="checkbox"
                  class="row-check"
                  :checked="selectedSkus.has(row.sku)"
                  :aria-label="`选择 ${row.sku}`"
                  @click.stop
                  @change="toggleSelect(row.sku)"
                />
                <span class="row-thumb">
                  <img
                    v-if="row.imageUrl"
                    :src="localProductImage(row.imageUrl, true)"
                    loading="lazy"
                    referrerpolicy="no-referrer"
                  />
                  <span v-else class="thumb-fb mono">{{
                    row.sku.slice(0, 2).toUpperCase()
                  }}</span>
                </span>
                <span class="row-main">
                  <span class="rm-top">
                    <span class="rm-sku mono">{{ row.sku }}</span>
                    <span class="rm-tags">
                      <span
                        v-if="row.isCombo"
                        class="tag t-type"
                        :title="`组合产品${row.comboChildCount ? ` · ${row.comboChildCount} 子件` : ''}`"
                        >组合{{
                          row.comboChildCount ? ` ${row.comboChildCount}` : ""
                        }}</span
                      >
                      <span
                        v-if="row.isVariant"
                        class="tag t-type"
                        :title="row.variantBadgeLabel || '同款变体'"
                        >变体</span
                      >
                      <span
                        v-if="row.listedCount"
                        class="tag t-listed"
                        :title="`已上架 ${row.listedCount} 个店铺`"
                        >已上架 {{ row.listedCount }}</span
                      >
                      <span v-if="isNewToday(row)" class="tag t-new">今日</span>
                    </span>
                  </span>
                  <span class="rm-name">
                    {{ row.productName || "未命名产品" }}
                  </span>
                </span>
                <span class="row-actions" @click.stop>
                  <span
                    class="ai-badge"
                    :data-tone="aiTone(rowAiStatus(row))"
                    :title="`AI 审图状态:${aiStatusLabel(rowAiStatus(row))}`"
                  >
                    AI · {{ aiStatusLabel(rowAiStatus(row))
                    }}<template
                      v-if="genActive(row.sku) && genMap[row.sku].total"
                    >
                      {{ genMap[row.sku].done }}·{{
                        genMap[row.sku].total
                      }}</template
                    >
                  </span>
                  <button
                    class="row-btn"
                    type="button"
                    title="查看产品详情(底部可创建 Listing)"
                    @click="openDetail(row.sku)"
                  >
                    创建 Listing
                  </button>
                  <button
                    class="row-btn meishu"
                    type="button"
                    :data-tone="meishuTone(row)"
                    :class="{ on: row.sku === selectedSku && dispatchOpen }"
                    :title="`美工作图:${meishuStatusLabel(row)} · 点击${row.sku === selectedSku && dispatchOpen ? '收起' : '展开'}派美工`"
                    @click="toggleDispatch(row)"
                  >
                    <span class="rb-txt"
                      >美工 · {{ meishuStatusLabel(row) }}</span
                    >
                    <svg
                      class="caret-ico"
                      viewBox="0 0 16 16"
                      width="13"
                      height="13"
                      aria-hidden="true"
                    >
                      <path
                        d="M4 6l4 4 4-4"
                        fill="none"
                        stroke="currentColor"
                        stroke-width="1.7"
                        stroke-linecap="round"
                        stroke-linejoin="round"
                      />
                    </svg>
                  </button>
                </span>
              </div>

              <!-- 操作后暂留条:该 SKU 已离开当前 tab,不立刻消失 → 已处理 + 撤销 / 查看(下次刷新即清) -->
              <div v-if="movedRow(row.sku)" class="row-moved" @click.stop>
                <svg
                  class="rmv-ico"
                  viewBox="0 0 24 24"
                  width="14"
                  height="14"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                  aria-hidden="true"
                >
                  <path d="M20 6 9 17l-5-5" />
                </svg>
                <span class="rmv-text"
                  >已处理 · 已移至「{{
                    stageOfLabel(movedRow(row.sku)!.movedTo)
                  }}」</span
                >
                <span class="va-spacer" />
                <button
                  class="rmv-btn"
                  type="button"
                  @click="viewMoved(row.sku)"
                >
                  查看
                </button>
                <button
                  class="rmv-btn undo"
                  type="button"
                  @click="undoMoved(row.sku)"
                >
                  撤销
                </button>
              </div>

              <!-- 选中行 + 点了「美工」按钮展开:派给美工工位(作图要求 + 备注 + 替换主图 + 派) -->
              <div
                v-if="row.sku === selectedSku && dispatchOpen"
                class="row-dispatch"
                @click.stop
              >
                <!-- 当前美工(已指派时)+ 飞书直达聊天 -->
                <div v-if="hasDesigner(row)" class="rd-line rd-designer-line">
                  <span class="rd-label">当前美工</span>
                  <span
                    class="rd-status"
                    :data-tone="row.artworkDone ? 'success' : 'warning'"
                    >{{ row.artworkDone ? "已出图" : "待出图" }}</span
                  >
                  <span class="va-spacer" />
                  <a
                    v-if="designerContactUrl"
                    :href="designerContactUrl"
                    target="_blank"
                    rel="noopener"
                    class="rd-feishu"
                    :title="`在飞书里直接联系 ${(row.designer || '').trim()}`"
                  >
                    <svg
                      viewBox="0 0 16 16"
                      width="13"
                      height="13"
                      aria-hidden="true"
                    >
                      <path
                        d="M8 8.2a2.7 2.7 0 1 0 0-5.4 2.7 2.7 0 0 0 0 5.4Zm0 1.2c-2.5 0-4.6 1.3-4.6 3.1v.5h9.2v-.5c0-1.8-2.1-3.1-4.6-3.1Z"
                        fill="currentColor"
                      />
                    </svg>
                    飞书联系{{ (row.designer || "").trim() }}
                  </a>
                  <span v-else-if="designerContactLoading" class="rd-hint"
                    >查飞书 {{ (row.designer || "").trim() }}…</span
                  >
                </div>

                <!-- 作图需求状态与主管预估套数 -->
                <div class="rd-line">
                  <span class="rd-label">作图需求</span>
                  <span class="rd-status" :data-tone="meishuTone(row)">{{
                    requirementText(row)
                  }}</span>
                  <span class="rd-hint">套数由美工主管预估</span>
                </div>

                <!-- 作图备注:预填已发的,可补充 -->
                <textarea
                  v-model="awNote"
                  class="ipt aw-note"
                  rows="2"
                  :placeholder="
                    row.artworkRequired === 1
                      ? '可补充作图备注…'
                      : '作图备注(给美工的说明,可空):如 主图按这张做、突出 XX 卖点、配色参考竞品…'
                  "
                />

                <!-- 操作:替换主图 + 提交/保存需求 / 撤销需求(已指派则禁用) -->
                <div class="rd-line">
                  <button
                    class="btn ghost sm"
                    type="button"
                    :disabled="mainUploading"
                    title="替换给美工/下次出图的源主图(单张)"
                    @click="triggerMainUpload"
                  >
                    {{ mainUploading ? "上传中…" : "替换主图" }}
                  </button>
                  <span class="va-spacer" />
                  <template v-if="row.artworkRequired === 1">
                    <button
                      class="btn ghost sm"
                      type="button"
                      :disabled="awSaving"
                      @click="submitArtworkRequest"
                    >
                      {{ awSaving ? "保存中…" : "保存需求" }}
                    </button>
                    <button
                      class="btn ghost sm"
                      type="button"
                      :disabled="awSaving || hasDesigner(row)"
                      :title="
                        hasDesigner(row)
                          ? `已派给 ${(row.designer || '').trim()},请联系美工在美工端撤回`
                          : '撤销作图需求(回未设置)'
                      "
                      @click="withdrawArtworkRequest"
                    >
                      撤销作图需求
                    </button>
                  </template>
                  <template v-else>
                    <button
                      v-if="row.artworkRequired !== 0"
                      class="btn ghost sm"
                      type="button"
                      :disabled="awSaving"
                      title="标记本产品不需要作图"
                      @click="markNotRequired"
                    >
                      不做图
                    </button>
                    <button
                      class="btn brand sm"
                      type="button"
                      :disabled="awSaving"
                      @click="submitArtworkRequest"
                    >
                      {{ awSaving ? "提交中…" : "提交作图需求" }}
                    </button>
                  </template>
                </div>
                <p
                  v-if="row.artworkRequired === 1 && hasDesigner(row)"
                  class="rd-foot-hint"
                >
                  已分配美工,如需撤回请联系
                  {{ (row.designer || "").trim() }} 在美工端操作。
                </p>
              </div>
            </template>
          </template>

          <div v-if="!listLoading && rows.length === 0" class="empty">
            <span class="empty-mark" aria-hidden="true" />
            <strong>没有匹配的产品</strong>
            <span class="empty-sub">调整分段或搜索条件后重试</span>
          </div>
        </div>

        <!-- 分页 -->
        <div v-if="total > 0" class="ledger-foot">
          <el-pagination
            v-model:current-page="page"
            v-model:page-size="size"
            :total="total"
            :page-sizes="[20, 50, 100, 200]"
            layout="prev, pager, next"
            small
          />
        </div>
      </aside>

      <!-- ═════════ 右:AI 审图舞台(≈一半) ═════════ -->
      <main v-loading="aiLoading" class="stage">
        <template v-if="selectedRow">
          <!-- 产品头:SKU + 状态 + 品名 + 一行 inline facts + 详情/建Listing -->
          <header class="prod-head">
            <button
              class="ph-thumb"
              type="button"
              :disabled="!selectedRow.imageUrl"
              :title="selectedRow.imageUrl ? '商品主图 · 查看大图' : undefined"
              @click="openOriginalImage()"
            >
              <img
                v-if="selectedRow.imageUrl"
                :src="localProductImage(selectedRow.imageUrl, true)"
                referrerpolicy="no-referrer"
              />
              <span v-else class="ph-thumb-empty">无主图</span>
            </button>
            <div class="ph-body">
              <div class="ph-line">
                <button
                  class="sku-copy mono"
                  type="button"
                  title="点击复制 SKU"
                  @click="copySku(selectedRow.sku)"
                >
                  <span>{{ selectedRow.sku }}</span>
                </button>
                <span
                  class="chip lg"
                  :data-tone="
                    aiTone(aiDetail?.state?.status || rowAiStatus(selectedRow))
                  "
                >
                  {{
                    aiStatusLabel(
                      aiDetail?.state?.status || rowAiStatus(selectedRow)
                    )
                  }}
                </span>
              </div>
              <p class="ph-name">
                {{ selectedRow.productName || "未命名产品" }}
              </p>
              <div class="ph-facts">
                <span
                  >类目
                  <b>{{
                    mysqlInfo.categoryName || selectedRow.categoryName || "—"
                  }}</b></span
                >
                <span
                  >品牌 <b>{{ mysqlInfo.brandName || "—" }}</b></span
                >
                <span
                  >开发
                  <b>{{
                    selectedRow.developer || mysqlInfo.developer || "—"
                  }}</b></span
                >
                <span
                  >尺寸 <b>{{ dimText }}</b></span
                >
                <span
                  >入库
                  <b class="mono">{{ fmtDate(selectedRow.createdAt) }}</b></span
                >
                <span v-if="showArtworkOut(selectedRow)"
                  >美工出图 <b>{{ artworkOutLabel(selectedRow) }}</b
                  ><template v-if="artworkProgressText(selectedRow)">
                    ·
                    <b class="mono">{{
                      artworkProgressText(selectedRow)
                    }}</b></template
                  >
                </span>
              </div>
              <!-- 组合子件:并入标题卡(整组一起出图,不单独作图;点子件看详情) -->
              <div
                v-if="selectedRow.isCombo && selectedRow.comboChildren.length"
                class="ph-combo"
              >
                <div class="combo-head">
                  <span class="combo-tag mono"
                    >组合 {{ selectedRow.comboChildCount }} 件</span
                  >
                  <span class="combo-note">整组一起出图 · 点子件看详情</span>
                </div>
                <div class="combo-children">
                  <figure
                    v-for="c in selectedRow.comboChildren"
                    :key="c.sku"
                    class="combo-child"
                    role="button"
                    tabindex="0"
                    :title="`${c.sku} ${c.productName || ''} · 点击看详情`"
                    @click="openDetail(c.sku)"
                    @keydown.enter="openDetail(c.sku)"
                  >
                    <img
                      v-if="c.picUrl"
                      :src="localProductImage(c.picUrl, true)"
                      referrerpolicy="no-referrer"
                      loading="lazy"
                    />
                    <div v-else class="combo-child-empty">无图</div>
                    <figcaption class="mono">{{ c.sku }}</figcaption>
                  </figure>
                </div>
              </div>
            </div>
          </header>

          <!-- 审图主区:美工图 / AI 工作流(美工有图时 tab 切换,美工在前) -->
          <div class="review">
            <!-- tab:仅当美工有图才出现 -->
            <div v-if="hasMeishu" class="stage-tabs">
              <button
                type="button"
                class="stage-tab"
                :class="{ active: stageTab === 'meishu' }"
                @click="stageTab = 'meishu'"
              >
                美工图 · {{ meishuImages.length }}
              </button>
              <button
                type="button"
                class="stage-tab"
                :class="{ active: stageTab === 'ai' }"
                @click="stageTab = 'ai'"
              >
                AI 套图
              </button>
            </div>

            <!-- 美工图视图:只看图,无判定 / 无 AI 重出 -->
            <section v-if="showMeishuView" class="rv-card">
              <header class="card-head">
                <h3>美工作图</h3>
                <span class="card-meta mono">{{ meishuImages.length }} 张</span>
              </header>
              <div class="card-scroll">
                <div class="gallery-grid">
                  <article v-for="(u, i) in meishuImages" :key="u" class="shot">
                    <button
                      class="shot-img"
                      type="button"
                      title="查看大图"
                      @click="openMeishuViewer(i)"
                    >
                      <img
                        :src="localProductImage(u, true)"
                        loading="lazy"
                        referrerpolicy="no-referrer"
                      />
                    </button>
                    <div class="shot-cap">
                      <strong>美工图 {{ i + 1 }}</strong>
                    </div>
                  </article>
                </div>
              </div>
            </section>

            <!-- AI 工作流(美工无图,或切到 AI tab):阶段驱动 -->
            <template v-else>
              <!-- 阶段 prepare:出图准备 -->
              <section v-if="phase === 'prepare'" class="rv-card">
                <div class="card-scroll prep-body">
                  <div class="prep-image">
                    <div class="main-image">
                      <img
                        v-if="selectedRow.imageUrl"
                        :src="localProductImage(selectedRow.imageUrl, true)"
                        referrerpolicy="no-referrer"
                      />
                      <div v-else class="image-empty">无主图 — 需手动上传</div>
                    </div>
                    <span class="auto-tag mono">主图 · listing 自动</span>
                  </div>
                  <div class="prep-fields">
                    <label class="field">
                      <span>产品名</span>
                      <input
                        v-model="form.productName"
                        class="ipt"
                        type="text"
                      />
                    </label>
                    <p class="degrade-note">
                      套图固定不含尺寸图(尺寸数据源不可信);单张尺寸图入口待上线
                    </p>
                    <label class="field">
                      <span>竞品链接 / ASIN</span>
                      <input
                        v-model="form.competitorUrl"
                        class="ipt"
                        type="text"
                      />
                    </label>
                    <div class="upload-line">
                      <input
                        ref="uploadInput"
                        type="file"
                        accept="image/*"
                        multiple
                        hidden
                        @change="onPickFiles"
                      />
                      <button
                        class="btn ghost sm"
                        type="button"
                        @click="triggerUpload"
                      >
                        追加 / 替换图片
                      </button>
                      <span class="upload-hint">
                        {{
                          uploadImages.length
                            ? `${uploadImages.length} 张已选(首张作主图)`
                            : "不选则用上方 listing 主图"
                        }}
                      </span>
                    </div>
                    <div v-if="uploadImages.length" class="upload-list">
                      <div
                        v-for="(img, idx) in uploadImages"
                        :key="img.filename + idx"
                        class="upload-item"
                      >
                        <span class="mono u-role">{{
                          idx === 0 ? "PRIMARY" : `REF ${idx}`
                        }}</span>
                        <strong>{{ img.filename }}</strong>
                        <input
                          v-model="img.hint"
                          class="ipt"
                          type="text"
                          placeholder="参考图提示,可选"
                        />
                      </div>
                    </div>
                    <div class="copy-block">
                      <div class="copy-head">
                        <span class="copy-title">Listing 文案</span>
                        <span class="copy-src mono" :data-on="copyOverridden">{{
                          copyOverridden ? "运营已覆盖" : "飞书原文"
                        }}</span>
                        <span class="va-spacer" />
                        <button
                          v-if="copyOverridden"
                          class="btn ghost xs"
                          type="button"
                          @click="restoreListingCopyOverride"
                        >
                          恢复飞书原文
                        </button>
                        <button
                          class="btn ghost xs"
                          type="button"
                          :disabled="copySaving"
                          @click="saveListingCopyOverride"
                        >
                          {{ copySaving ? "保存中…" : "保存覆盖" }}
                        </button>
                      </div>
                      <label class="field">
                        <span>标题</span>
                        <input
                          v-model="copyForm.title"
                          class="ipt"
                          type="text"
                        />
                      </label>
                      <div class="field copy-list">
                        <span>五点(最多 {{ MAX_BULLETS }} 条)</span>
                        <div
                          v-for="(b, i) in copyForm.bullets"
                          :key="'b' + i"
                          class="copy-item"
                        >
                          <span class="ci-no mono">{{ i + 1 }}</span>
                          <textarea
                            v-model="copyForm.bullets[i]"
                            class="ipt copy-ta"
                            rows="2"
                          />
                          <span class="ci-meta">
                            <button
                              class="ci-del"
                              type="button"
                              title="删除这条"
                              @click="copyForm.bullets.splice(i, 1)"
                            >
                              ×
                            </button>
                            <span
                              class="ci-count"
                              :class="{
                                over:
                                  (copyForm.bullets[i] || '').length >
                                  BULLET_LIMIT
                              }"
                              >{{ (copyForm.bullets[i] || "").length }}/{{
                                BULLET_LIMIT
                              }}</span
                            >
                          </span>
                        </div>
                        <button
                          v-if="copyForm.bullets.length < MAX_BULLETS"
                          class="btn ghost xs ci-add"
                          type="button"
                          @click="copyForm.bullets.push('')"
                        >
                          + 加一条五点
                        </button>
                      </div>
                      <label class="field copy-single">
                        <span>亮点</span>
                        <textarea
                          v-model="copyForm.highlights"
                          class="ipt copy-ta"
                          rows="2"
                        />
                      </label>
                      <p v-if="copyEmpty" class="degrade-note">
                        无文案 ——
                        出图会让上游自行编字(可能不准);建议在此补全,或去飞书填「最终标题/五点」。
                      </p>
                    </div>
                  </div>
                </div>
                <div v-if="aiDetail?.state?.lastError" class="state-error">
                  {{ aiDetail.state.lastError }}
                </div>
                <footer class="card-foot">
                  <button
                    class="btn primary lg"
                    type="button"
                    :disabled="!canGenerate || genActive(selectedSku)"
                    @click="runGenerate()"
                  >
                    开始 AI 出图
                  </button>
                  <span v-if="!canGenerate" class="foot-missing">{{
                    missingHint
                  }}</span>
                </footer>
              </section>

              <!-- 阶段 generating:流式骨架网格 -->
              <section v-else-if="phase === 'generating'" class="rv-card">
                <header class="card-head live">
                  <span class="live-dot" aria-hidden="true" />
                  <h3>正在 AI 出图…</h3>
                  <span class="gen-stage">{{
                    activeGen?.stage || "准备 AI 出图输入"
                  }}</span>
                  <span
                    v-if="activeGen && activeGen.total"
                    class="gen-count mono"
                    >{{ activeGen.done }}/{{ activeGen.total }}</span
                  >
                  <span class="ph-spacer" />
                  <span v-if="activeGen?.note" class="gen-note mono">{{
                    activeGen.note
                  }}</span>
                </header>
                <div class="card-scroll">
                  <!-- AI 读产品:上游实时信息(有图前铺满,有图后收成摘要行) -->
                  <div
                    class="gen-read"
                    :class="{ compact: genShotList.length > 0 }"
                  >
                    <template v-if="genShotList.length">
                      <span class="gr-eyebrow mono">已读懂产品</span>
                      <span v-if="activeGen?.promptCount" class="gr-sum"
                        >提示词 {{ activeGen.promptCount }} 段</span
                      >
                      <span
                        v-if="activeGen && activeGen.total"
                        class="gr-sum mono"
                        >出图 {{ activeGen.done }}/{{ activeGen.total }}</span
                      >
                    </template>
                    <template v-else>
                      <div class="gr-block">
                        <span class="gr-eyebrow mono">商品分析</span>
                        <p v-if="activeGen?.analysisCn" class="gr-text">
                          {{ activeGen.analysisCn }}
                        </p>
                        <p v-else class="gr-text muted">
                          <span class="live-dot" aria-hidden="true" />AI
                          正在读这张主图…
                        </p>
                      </div>
                      <div v-if="activeGen?.competitorCn" class="gr-block">
                        <span class="gr-eyebrow mono">竞品洞察</span>
                        <p class="gr-text">{{ activeGen.competitorCn }}</p>
                      </div>
                      <div v-if="genAnchors.length" class="gr-block">
                        <span class="gr-eyebrow mono">风格锚点</span>
                        <div class="gr-anchors">
                          <span
                            v-for="a in genAnchors"
                            :key="a.label"
                            class="gr-anchor"
                            ><b>{{ a.label }}</b
                            >{{ a.value }}</span
                          >
                        </div>
                      </div>
                      <div class="gr-progress mono">
                        <span v-if="activeGen?.promptCount"
                          >提示词 {{ activeGen.promptCount }} 段已生成 ·
                          逐张出图中</span
                        >
                        <span v-else>{{
                          activeGen?.note || "准备 AI 出图输入"
                        }}</span>
                      </div>
                    </template>
                  </div>
                  <div v-if="genShotList.length" class="gallery-grid">
                    <article
                      v-for="shot in genShotList"
                      :key="shot.role"
                      class="shot"
                      :class="{ failed: !shot.ok }"
                    >
                      <div class="shot-img">
                        <img v-if="shot.blobUrl" :src="shot.blobUrl" />
                        <div v-else-if="shot.error" class="image-empty fail">
                          <span class="fail-mark" aria-hidden="true">!</span>
                          {{ shot.error || "生成失败" }}
                        </div>
                        <div v-else class="image-empty loading">
                          <span class="live-dot" aria-hidden="true" />出图中…
                        </div>
                      </div>
                      <div class="shot-cap">
                        <strong>{{ roleLabel(shot.role) }}</strong>
                        <span v-if="!shot.ok" class="cap-fail">失败</span>
                      </div>
                    </article>
                  </div>
                  <p v-if="activeGen?.error" class="gen-error">
                    {{ activeGen.error }}
                  </p>
                </div>
              </section>

              <!-- 阶段 review / done:商品主图 ↔ AI 套图 + 决策 + 折叠重出 -->
              <section v-else class="rv-card">
                <header class="card-head">
                  <h3>
                    {{ phase === "done" ? "AI 套图" : "AI 套图 · 待判断" }}
                  </h3>
                  <span v-if="latest" class="card-meta mono">
                    v{{ latest.version }} · {{ latest.imagesOk }}/{{
                      latest.imagesTotal
                    }}
                    成功 · {{ fmtDate(latest.createdAt) }}
                  </span>
                </header>

                <!-- 判定(三态可逆,纯个人 AI 标记)— 置于套图正上方 -->
                <div class="verdict-bar">
                  <span class="verdict-label">判定</span>
                  <div class="verdict-seg" role="group" aria-label="审图判定">
                    <button
                      type="button"
                      class="vseg"
                      :class="{ active: verdict === 'pending_review' }"
                      :disabled="!latest || deciding"
                      @click="setVerdict('pending_review')"
                    >
                      待审
                    </button>
                    <button
                      type="button"
                      class="vseg good"
                      :class="{ active: verdict === 'accepted' }"
                      :disabled="!latest || deciding"
                      @click="setVerdict('accepted')"
                    >
                      满意
                    </button>
                    <button
                      type="button"
                      class="vseg bad"
                      :class="{ active: verdict === 'sent_to_artwork' }"
                      :disabled="!latest || deciding"
                      @click="setVerdict('sent_to_artwork')"
                    >
                      不满意
                    </button>
                  </div>
                  <span class="va-spacer" />
                  <button
                    v-if="verdict === 'accepted'"
                    class="btn brand sm"
                    type="button"
                    @click="createListing(selectedRow.sku)"
                  >
                    创建 Listing →
                  </button>
                  <span
                    v-else-if="verdict === 'sent_to_artwork'"
                    class="verdict-hint bad"
                    >← 左侧选中行「派给美工」</span
                  >
                  <span v-else class="verdict-hint muted"
                    >仅个人标记 · 不影响出图/作图</span
                  >
                </div>

                <div class="card-scroll">
                  <div v-if="latest" class="gallery-grid">
                    <article
                      v-for="image in galleryItems"
                      :key="image.role"
                      class="shot"
                      :class="{
                        failed:
                          (!image.ok || failedImageRoles.has(image.role)) &&
                          !imageUrls[image.role]
                      }"
                    >
                      <button
                        class="shot-img"
                        type="button"
                        :disabled="!imageUrls[image.role]"
                        :title="imageUrls[image.role] ? '查看大图' : undefined"
                        @click="openGalleryImage(image.role)"
                      >
                        <img
                          v-if="imageUrls[image.role]"
                          :src="imageUrls[image.role]"
                          loading="lazy"
                          referrerpolicy="no-referrer"
                        />
                        <div
                          v-else-if="
                            image.ok && failedImageRoles.has(image.role)
                          "
                          class="image-empty fail"
                        >
                          <span class="fail-mark" aria-hidden="true">!</span>
                          无法加载
                        </div>
                        <div
                          v-else-if="image.ok"
                          class="shot-skeleton"
                          aria-hidden="true"
                        />
                        <div v-else class="image-empty fail">
                          <span class="fail-mark" aria-hidden="true">!</span>
                          {{ image.error || "生成失败" }}
                        </div>
                      </button>
                      <div class="shot-cap">
                        <strong>{{ roleLabel(image.role) }}</strong>
                        <span
                          v-if="image.ok && failedImageRoles.has(image.role)"
                          class="cap-fail"
                          >无法加载</span
                        >
                        <span v-else-if="image.ok" class="mono"
                          >{{ Math.round((image.size || 0) / 1024) }} KB</span
                        >
                        <span v-else class="cap-fail">失败</span>
                      </div>
                    </article>
                  </div>
                  <div v-else class="empty inline">
                    <span class="empty-mark" aria-hidden="true" />
                    <strong>这一版没有成功 AI 出图</strong>
                    <span class="empty-sub"
                      >可在下方「重新 AI 出图」重新生成</span
                    >
                  </div>

                  <div
                    v-if="aiDetail?.state?.lastError"
                    class="state-error inset"
                  >
                    {{ aiDetail.state.lastError }}
                  </div>

                  <!-- 次级:重新 AI 出图(AI 重跑快捷 / 作图台细调输入+风格) -->
                  <div class="redo">
                    <div class="redo-bar">
                      <span class="redo-label">不满意?重新 AI 出图</span>
                      <button
                        class="btn ghost sm"
                        type="button"
                        :disabled="genActive(selectedSku)"
                        @click="runGenerate()"
                      >
                        {{
                          genActive(selectedSku)
                            ? "AI 重跑中…"
                            : "AI 重跑(同输入)"
                        }}
                      </button>
                      <button
                        class="btn ghost sm"
                        type="button"
                        @click="openStudio()"
                      >
                        作图台 · 调输入/风格
                      </button>
                    </div>
                    <div class="redo-bar dims-bar">
                      <span class="redo-label">补尺寸图 · 手填真实尺寸</span>
                      <input
                        v-model="dimsInput"
                        class="ipt dims-ipt"
                        type="text"
                        placeholder="例如 30 x 20 x 10 cm(必须含数字)"
                        :disabled="dimsBusy"
                        @keyup.enter="runDimensionImage()"
                      />
                      <button
                        class="btn ghost sm"
                        type="button"
                        :disabled="dimsBusy || !dimsValid"
                        @click="runDimensionImage()"
                      >
                        {{ dimsBusy ? "生成中…(约 1–1.5 分钟)" : "生成尺寸图" }}
                      </button>
                    </div>
                  </div>
                </div>
              </section>
            </template>
          </div>

          <!-- 次级紧凑区:版本记录(组合子件已移到产品头下方;作图要求 + 替换主图 在左列表选中行) -->
          <div class="secondary">
            <!-- 版本记录(折叠) -->
            <div v-if="history.length" class="sec-row history-row">
              <button
                class="history-toggle"
                type="button"
                @click="showHistory = !showHistory"
              >
                <span class="sec-label">版本记录</span>
                <span class="mono hist-count">{{ history.length }} 版</span>
                <span class="caret" :class="{ open: showHistory }">▾</span>
              </button>
              <div v-show="showHistory" class="version-list">
                <button
                  v-for="item in history"
                  :key="item.id"
                  class="version-row"
                  :class="{ on: latest && item.id === latest.id }"
                  type="button"
                  @click="selectVersion(item)"
                >
                  <span class="v-no mono">v{{ item.version }}</span>
                  <span class="v-source">{{
                    item.source === "auto" ? "自动生成" : "手动作图"
                  }}</span>
                  <span class="chip" :data-tone="aiTone(item.status)">{{
                    aiStatusLabel(item.status)
                  }}</span>
                  <span class="v-count mono"
                    >{{ item.imagesOk }}/{{ item.imagesTotal }}</span
                  >
                  <span class="v-time mono">{{ fmtDate(item.createdAt) }}</span>
                </button>
              </div>
            </div>
          </div>
        </template>

        <!-- 空态:未选中 SKU -->
        <div v-else class="empty stage-empty">
          <span class="empty-mark" aria-hidden="true" />
          <strong>选择一个 SKU 开始</strong>
          <span class="empty-sub"
            >从左侧台账挑选产品,审图或核对输入后开始 AI 出图</span
          >
        </div>
      </main>
    </section>

    <!-- 产品全量详情抽屉(右侧,窄屏近全屏) -->
    <el-drawer
      v-model="detailDrawer"
      :title="detailSku ? `产品详情 · ${detailSku}` : '产品详情'"
      direction="rtl"
      size="560px"
      class="detail-drawer"
    >
      <DetailPanel
        v-if="detailSku"
        :sku="detailSku"
        :detail="drawerDetail"
        :loading="drawerLoading"
      />
      <template #footer>
        <div class="drawer-foot">
          <span class="drawer-foot-hint">核对详情后创建 Amazon Listing</span>
          <button
            class="btn brand"
            type="button"
            :disabled="!detailSku"
            @click="createListing(detailSku)"
          >
            创建 Listing →
          </button>
        </div>
      </template>
    </el-drawer>

    <el-dialog
      v-model="groupDialogVisible"
      :title="editingGroupId ? `编辑作图关联 #${editingGroupId}` : '关联作图'"
      width="420px"
      append-to-body
    >
      <div class="group-form">
        <label class="gf-row"
          ><span>关联类型</span>
          <el-select v-model="groupForm.groupType" size="small">
            <el-option label="变体(同款不同色/尺码)" value="variant" />
            <el-option label="变体共用套图" value="variant_shared" />
            <el-option label="组合" value="combo" />
          </el-select>
        </label>
        <label class="gf-row gf-col"
          ><span>备注(可选)</span>
          <el-input
            v-model="groupForm.note"
            type="textarea"
            :rows="2"
            placeholder="给美工的说明"
          />
        </label>
        <div class="gf-skus">
          <span class="gf-sub">成员 SKU(≥2)</span>
          <div class="gf-chips">
            <span v-for="sku in groupForm.skus" :key="sku" class="gf-chip mono">
              {{ sku }}
              <button
                type="button"
                class="gf-x"
                :aria-label="`移除 ${sku}`"
                @click="removeGroupSku(sku)"
              >
                ×
              </button>
            </span>
          </div>
        </div>
        <p class="gf-tip">
          保存后这些 SKU 会标记为「要作图」，由美工主管在分配时预估套数。
        </p>
      </div>
      <template #footer>
        <div class="gf-footer">
          <button
            v-if="editingGroupId"
            class="btn ghost sm gf-danger"
            type="button"
            @click="dissolveGroup(editingGroupId, true)"
          >
            解散关联
          </button>
          <span class="gf-spacer" />
          <button
            class="btn ghost sm"
            type="button"
            @click="groupDialogVisible = false"
          >
            取消
          </button>
          <button
            class="btn brand sm"
            type="button"
            :disabled="groupSaving || groupForm.skus.length < 2"
            @click="saveGroup"
          >
            {{ groupSaving ? "保存中…" : "保存关联" }}
          </button>
        </div>
      </template>
    </el-dialog>

    <!-- 作图台 popup:本次输入快览 + 基础输入 + 风格,合并原「调整输入 / 调整风格」 -->
    <el-dialog
      v-model="studioOpen"
      :title="`作图台 · ${selectedRow ? selectedRow.sku : ''}`"
      width="720px"
      :close-on-click-modal="false"
      class="studio-dialog"
    >
      <div v-if="latest && latest.inputSnapshot" class="studio-summary">
        <span class="ss-eyebrow mono">本次作图用了</span>
        <div class="ss-facts">
          <span
            >产品名 <b>{{ latest.inputSnapshot.product_name || "—" }}</b></span
          >
          <span v-if="latest.inputSnapshot.competitor_url">竞品 <b>有</b></span>
          <span v-if="latest.inputSnapshot.listing_copy"
            >listing 文案 <b>已用</b></span
          >
          <span v-if="(latest.inputSnapshot.images || []).length"
            >参考图 <b>{{ latest.inputSnapshot.images.length }} 张</b></span
          >
        </div>
      </div>

      <section class="studio-sec">
        <h4>基础输入</h4>
        <label class="field">
          <span>产品名</span>
          <input v-model="form.productName" class="ipt" type="text" />
        </label>
        <label class="field">
          <span>竞品链接 / ASIN</span>
          <input v-model="form.competitorUrl" class="ipt" type="text" />
        </label>
        <div class="upload-line">
          <input
            ref="uploadInput"
            type="file"
            accept="image/*"
            multiple
            hidden
            @change="onPickFiles"
          />
          <button class="btn ghost sm" type="button" @click="triggerUpload">
            追加 / 替换图片
          </button>
          <span class="upload-hint">
            {{
              uploadImages.length
                ? `${uploadImages.length} 张已选(首张作主图)`
                : "不选则用 SKU 主图"
            }}
          </span>
        </div>
        <div v-if="uploadImages.length" class="upload-list">
          <div
            v-for="(img, idx) in uploadImages"
            :key="img.filename + idx"
            class="upload-item"
          >
            <span class="mono u-role">{{
              idx === 0 ? "PRIMARY" : `REF ${idx}`
            }}</span>
            <strong>{{ img.filename }}</strong>
            <input
              v-model="img.hint"
              class="ipt"
              type="text"
              placeholder="参考图提示,可选"
            />
          </div>
        </div>
        <button
          class="btn brand wide"
          type="button"
          :disabled="!canGenerate || genActive(selectedSku)"
          @click="
            studioOpen = false;
            runGenerate();
          "
        >
          {{ genActive(selectedSku) ? "AI 重跑中…" : "按输入重出" }}
        </button>
      </section>

      <section class="studio-sec">
        <h4>风格调整</h4>
        <p class="restyle-note">
          改风格锚点 +
          一句指令,复用同一套图位重出(只重跑提示词、更快;产品图不变)。
        </p>
        <label class="field">
          <span>调色板</span>
          <input
            v-model="restyle.palette_hint"
            class="ipt"
            type="text"
            placeholder="如 暖棕 + 黄铜"
          />
        </label>
        <label class="field">
          <span>光线</span>
          <input
            v-model="restyle.lighting_hint"
            class="ipt"
            type="text"
            placeholder="如 柔和自然窗光"
          />
        </label>
        <label class="field">
          <span>材质</span>
          <input v-model="restyle.material_hint" class="ipt" type="text" />
        </label>
        <label class="field">
          <span>风格</span>
          <input
            v-model="restyle.style_anchor"
            class="ipt"
            type="text"
            placeholder="如 极简科技产品摄影"
          />
        </label>
        <label class="field">
          <span>英文产品名</span>
          <input v-model="restyle.product_name_en" class="ipt" type="text" />
        </label>
        <label class="field">
          <span>额外指令(hint,可选)</span>
          <input
            v-model="restyle.hint"
            class="ipt"
            type="text"
            placeholder="如 更高级感、更极简"
          />
        </label>
        <button
          class="btn brand wide"
          type="button"
          :disabled="genActive(selectedSku)"
          @click="
            studioOpen = false;
            runRegenerate();
          "
        >
          {{ genActive(selectedSku) ? "AI 重出中…" : "按风格重出" }}
        </button>
      </section>
    </el-dialog>

    <!-- 套图灯箱(可蒙版重绘单张),复用商品图工作台组件 -->
    <ImageLightbox
      v-model:open="lbOpen"
      v-model:index="lbIndex"
      :shots="lbShots"
      editable
      :busy-roles="lbBusy"
      @regenerate="onEditSkuImage"
    />

    <el-image-viewer
      v-if="viewerOpen"
      :url-list="viewerSrc"
      :initial-index="viewerInitialIndex"
      teleported
      hide-on-click-modal
      @close="viewerOpen = false"
    />
  </div>
</template>

<style scoped lang="scss">
/* ════════════════════════════════════════════════════════════
 * 运营 AI 审图台 · Engineered Minimalism / Apple HIG 清晰克制
 * 左 = 完整产品台账;右 = AI 审图舞台。左右一半一半。
 * 圆角走 Apple HIG 大圆角(卡 12 / 面板 16 / 控件 8-10),tokens 派生。
 * ════════════════════════════════════════════════════════════ */
.ops-page {
  --r-panel: 16px; /* 外层面板(台账 / 舞台壳) */
  --r-card: 12px; /* 卡片(审图卡 / 紧凑次级条) */
  --r-ctrl: 9px; /* 控件(按钮 / 输入框 / chip) */
  --r-pill: 7px; /* 小药丸(徽章 / 分段) */

  min-height: 100%;
  padding: 10px 12px 16px;
  background: transparent;
}

.mono {
  font-family: var(--font-mono);
}

.ops-shell {
  display: grid;
  /* 左右一半一半:左略宽以容富行表格,右占剩余 ≥ 52% 给套图舞台 */
  grid-template-columns: minmax(440px, 48%) minmax(0, 1fr);
  gap: 14px;
  height: calc(100dvh - 140px);
  min-height: 620px;
}

/* ════════════ 左:完整产品台账 ════════════ */
.ledger {
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--r-panel);
  box-shadow: var(--shadow-2);
  overflow: hidden;
}

/* 富行/列表头共享栅格:☑ · 缩略图 · 主信息 · AI状态 · 作图 */
.ledger {
  --row-grid: 18px 40px minmax(0, 1fr) auto;
}

/* ── 轻量工具栏 ── */
.ledger-bar {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);
}

.bar-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

/* 工作阶段:iOS 式分段控件(一条沉底轨,激活段浮起) */
.seg-row {
  display: inline-flex;
  flex: 0 1 auto;
  flex-wrap: wrap;
  gap: 2px;
  padding: 2px;
  background: var(--surface-sunken);
  border-radius: var(--r-ctrl);
}
.seg {
  min-height: 28px;
  padding: 4px 13px;
  border: 0;
  border-radius: calc(var(--r-ctrl) - 2px);
  background: transparent;
  color: var(--ink-muted);
  font-size: 13px;
  cursor: pointer;
  transition:
    color 0.12s,
    background 0.12s,
    box-shadow 0.12s;

  &:hover {
    color: var(--ink-strong);
  }
  &.on {
    color: var(--brand-600);
    font-weight: 600;
    background: var(--surface-panel);
    box-shadow: 0 1px 2px color-mix(in srgb, var(--ink-strong) 12%, transparent);
  }
}

.bar-stat {
  display: inline-flex;
  align-items: center;
  gap: 14px;
  flex: 0 0 auto;
}
/* 统计区:安静文字 + ghost 链接,不再用三色药丸 */
.ledger-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--brand-600);
  font-size: 13px;
  cursor: pointer;

  &:hover {
    text-decoration: underline;
  }
}
.stat-total {
  color: var(--ink-muted);
  font-size: 13px;

  b {
    color: var(--ink-strong);
    font-weight: 600;
  }
}
.stat-new {
  color: var(--ink-muted);
  font-size: 13px;

  b {
    color: var(--warning);
    font-weight: 600;
  }
}

.filter-row {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
/* 第 3 行:4 个状态筛选等分铺满一行(无尾部空档) */
.filter-row.filters {
  margin-top: 2px;

  .flt-select {
    flex: 1 1 120px;
    min-width: 0;
  }
}
/* 开发人「视角」切换:置于统计区,紧凑 */
.dev-select {
  width: 140px;
}
.qt-daterange {
  flex: 0 0 auto;
  width: 250px !important;
}
/* 图标式排序切换(替代「新→旧」文字钮) */
.sort-btn {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 32px;
  border: 1px solid var(--line);
  border-radius: var(--r-ctrl);
  background: transparent;
  color: var(--ink-muted);
  cursor: pointer;
  transition:
    color 0.12s,
    border-color 0.12s;
}
.sort-btn:hover {
  color: var(--brand-600);
  border-color: color-mix(in srgb, var(--brand-600) 44%, var(--line));
}
.clear-link {
  flex: 0 0 auto;
  padding: 0 6px;
  border: 0;
  background: transparent;
  color: var(--brand-600);
  font-size: 13px;
  cursor: pointer;
}
.clear-link:hover {
  text-decoration: underline;
}
/* 下拉「轻」化:无值收敛(透明 + hairline),hover/聚焦/有值才点亮 —— 去掉一墙等重灰框 */
.flt-select :deep(.el-select__wrapper) {
  background: transparent !important;
  box-shadow: none !important;
  border: 1px solid var(--line);
  border-radius: var(--r-ctrl);
  min-height: 32px;
}
.flt-select :deep(.el-select__wrapper:hover) {
  border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
}
.flt-select :deep(.el-select__wrapper.is-focused) {
  border-color: var(--brand-600);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 10%, transparent) !important;
}
.flt-select.active :deep(.el-select__wrapper) {
  border-color: color-mix(in srgb, var(--brand-600) 45%, var(--line));
  background: color-mix(in srgb, var(--brand-600) 7%, transparent) !important;
}
.flt-select.active :deep(.el-select__placeholder),
.flt-select.active :deep(.el-select__selected-item) {
  color: var(--brand-600);
}
/* 日期范围:同款轻量盒子 + 有值点亮 */
.qt-daterange.el-date-editor {
  background: transparent !important;
  box-shadow: none !important;
  border: 1px solid var(--line);
  border-radius: var(--r-ctrl);
}
.qt-daterange.el-date-editor:hover {
  border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
}
.qt-daterange.active.el-date-editor {
  border-color: color-mix(in srgb, var(--brand-600) 45%, var(--line));
  background: color-mix(in srgb, var(--brand-600) 7%, transparent) !important;
}
.search-box {
  flex: 1;
  min-width: 220px;
  position: relative;

  .search {
    padding-left: 34px;
  }
}
.search-ico {
  position: absolute;
  left: 11px;
  top: 50%;
  transform: translateY(-50%);
  display: inline-flex;
  align-items: center;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ink-muted);
  cursor: pointer;
}
.search-ico:hover {
  color: var(--brand-600);
}

/* ── 控件:输入框 / 按钮 ── */
.ipt {
  width: 100%;
  min-height: 32px;
  padding: 6px 11px;
  border: 1px solid var(--line);
  border-radius: var(--r-ctrl);
  outline: none;
  color: var(--ink-strong);
  background: var(--surface-panel);
  font-size: 14px;

  &:focus {
    border-color: color-mix(in srgb, var(--brand-600) 58%, var(--line));
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
}

.btn {
  min-height: 32px;
  padding: 6px 13px;
  border: 1px solid var(--line);
  border-radius: var(--r-ctrl);
  background: var(--surface-panel);
  color: var(--ink-body);
  font-size: 13.5px;
  cursor: pointer;
  transition:
    color 0.12s,
    border-color 0.12s,
    background 0.12s;

  &:hover:not(:disabled) {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 44%, var(--line));
  }
  &:disabled {
    opacity: 0.55;
    cursor: not-allowed;
  }

  &.ghost {
    background: transparent;
  }
  &.xs {
    min-height: 28px;
    padding: 4px 10px;
    font-size: 13px;
  }
  &.sm {
    min-height: 30px;
    padding: 5px 11px;
    font-size: 13px;
  }
  &.lg {
    min-height: 42px;
    padding: 10px 26px;
    font-size: 15px;
    font-weight: 600;
  }
  &.wide {
    width: 100%;
    margin-top: 2px;
  }

  &.primary {
    color: var(--ink-0);
    border-color: var(--brand-600);
    background: var(--brand-600);

    &:hover:not(:disabled) {
      color: var(--ink-0);
      border-color: var(--brand-700);
      background: var(--brand-700);
    }
  }
  &.brand,
  &.on {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 44%, var(--line));
    background: color-mix(in srgb, var(--brand-600) 7%, var(--surface-panel));
  }
  &.danger {
    color: var(--danger);
    border-color: color-mix(in srgb, var(--danger) 42%, var(--line));
    background: color-mix(in srgb, var(--danger) 6%, var(--surface-panel));

    &:hover:not(:disabled) {
      color: var(--danger);
      border-color: var(--danger);
      background: color-mix(in srgb, var(--danger) 12%, var(--surface-panel));
    }
  }
}

/* ── 批量条 ── */
.bulk-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 7px 14px;
  border-bottom: 1px solid var(--line);
  color: var(--ink-muted);
  font-size: 13px;

  .sel-page {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    cursor: pointer;
    input {
      accent-color: var(--brand-600);
    }
  }
  .sel-count {
    color: var(--brand-600);
    font-weight: 600;
  }
  .bulk-select {
    width: 130px;
  }
}

/* ── 富行表格(无表头) ── */
.row-list {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 6px 8px;
}

.prod-row {
  display: grid;
  grid-template-columns: var(--row-grid);
  gap: 10px;
  align-items: center;
  min-width: 0;
  padding: 7px 8px;
  border: 1px solid transparent;
  border-radius: var(--r-ctrl);
  cursor: pointer;
  transition:
    background 0.12s ease-out,
    border-color 0.12s ease-out;

  &:hover {
    background: var(--surface-sunken);
  }
  &:focus-visible {
    outline: 2px solid color-mix(in srgb, var(--brand-600) 50%, transparent);
    outline-offset: -1px;
  }
  &.on {
    border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
    background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  }
  /* 操作后暂留:已处理行淡化(下次刷新即清) */
  &.processed {
    opacity: 0.5;
  }
  &.processed:hover {
    opacity: 0.78;
  }
}

.group-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 8px;
  padding: 7px 12px;
  background: color-mix(in srgb, var(--brand-600, #2f6fd8) 7%, transparent);
  border: 1px solid
    color-mix(in srgb, var(--brand-600, #2f6fd8) 30%, transparent);
  border-bottom: none;
  border-radius: 12px 12px 0 0;
}
.group-head .gh-eyebrow {
  font-size: 11px;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--brand-600, #2f6fd8);
}
.group-head .gh-label {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--brand-600, #2f6fd8);
}
.group-head .gh-count {
  font-size: 11.5px;
  color: var(--ink-soft, #8a8a8a);
}
.group-head .gh-actions {
  margin-left: auto;
  display: flex;
  gap: 6px;
}
.prod-row.in-group {
  border-left: 1px solid
    color-mix(in srgb, var(--brand-600, #2f6fd8) 30%, transparent);
  border-right: 1px solid
    color-mix(in srgb, var(--brand-600, #2f6fd8) 30%, transparent);
  background: color-mix(in srgb, var(--brand-600, #2f6fd8) 3%, transparent);
}
.prod-row.group-last {
  border-bottom: 1px solid
    color-mix(in srgb, var(--brand-600, #2f6fd8) 30%, transparent);
  border-radius: 0 0 12px 12px;
}

/* 操作后暂留条:该 SKU 已离开当前 tab,原地标已处理 + 撤销/查看 */
.row-moved {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 6px 6px 42px;
  padding: 5px 10px;
  border-radius: var(--r-ctrl);
  background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 22%, var(--line));
  font-size: 13.5px;
  color: var(--ink-muted);

  .rmv-ico {
    flex: 0 0 auto;
    color: var(--brand-600);
  }
  .rmv-text {
    color: var(--ink-body);
  }
  .rmv-btn {
    flex: 0 0 auto;
    padding: 2px 9px;
    border: 0;
    border-radius: var(--r-ctrl);
    background: transparent;
    color: var(--brand-600);
    font-size: 13px;
    cursor: pointer;
    transition:
      background 0.12s,
      color 0.12s;
  }
  .rmv-btn:hover {
    background: color-mix(in srgb, var(--brand-600) 12%, transparent);
  }
  .rmv-btn.undo {
    color: var(--ink-muted);
  }
  .rmv-btn.undo:hover {
    color: var(--ink-strong);
  }
}

/* 选中行展开:派美工工位 */
.row-dispatch {
  margin: 2px 6px 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, var(--line));
  border-radius: var(--r-card);
  background: var(--surface-panel);
}
.rd-line {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.rd-label {
  flex: 0 0 auto;
  color: var(--ink-muted);
  font-size: 13px;
}
.rd-status {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-body);

  &[data-tone="success"] {
    color: var(--success);
  }
  &[data-tone="warning"] {
    color: var(--warning);
  }
  &[data-tone="brand"] {
    color: var(--brand-600);
  }
  &[data-tone="muted"] {
    color: var(--ink-muted);
  }
}
.rd-foot-hint {
  margin: 2px 0 0;
  color: var(--ink-faint);
  font-size: 12px;
}
.rd-field {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--ink-muted);
  font-size: 13px;
}
.rd-hint {
  color: var(--ink-faint);
  font-size: 12px;
}
.rd-designer-line {
  padding-bottom: 8px;
  border-bottom: 1px dashed var(--line);
}
.rd-designer {
  color: var(--ink-strong);
  font-size: 13.5px;
  font-weight: 600;
}
.rd-feishu {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 10px;
  border: 1px solid color-mix(in srgb, var(--brand-600) 36%, var(--line));
  border-radius: var(--r-pill);
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  font-size: 12.5px;
  text-decoration: none;
  transition: background 0.12s ease;

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 14%, transparent);
  }
}
.row-check {
  justify-self: center;
  accent-color: var(--brand-600);
  cursor: pointer;
}
.row-thumb {
  display: flex;

  img,
  .thumb-fb {
    width: 40px;
    height: 40px;
    border-radius: var(--r-ctrl);
    border: 1px solid var(--line);
    object-fit: cover;
    background: var(--surface-base);
  }
  .thumb-fb {
    display: grid;
    place-items: center;
    color: var(--ink-muted);
    font-size: 12px;
  }
}
.row-main {
  min-width: 0;
  display: grid;
  gap: 2px;
}
.rm-top {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}
.rm-sku {
  flex: 0 0 auto;
  color: var(--ink-strong);
  font-size: 13.5px;
  font-weight: 600;
}
.rm-tags {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  min-width: 0;
}
.rm-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink-body);
  font-size: 13.5px;
}
/* 行右侧簇:AI 状态徽章 + 创建Listing 按钮 + 美工状态(展开/收起派美工)按钮 */
.row-actions {
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}
.ai-badge {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  padding: 2px 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-pill);
  color: var(--ink-muted);
  background: var(--surface-panel);
  font-size: 12.5px;
  white-space: nowrap;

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
}
.row-btn {
  flex: 0 1 auto;
  min-width: 0;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 28px;
  padding: 3px 11px;
  border: 1px solid var(--line);
  border-radius: var(--r-ctrl);
  background: var(--surface-panel);
  color: var(--ink-body);
  font-size: 13px;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background 0.12s ease,
    border-color 0.12s ease;

  &:hover {
    background: var(--surface-sunken);
    border-color: color-mix(in srgb, var(--brand-600) 30%, var(--line));
  }
  &.meishu {
    max-width: 220px;
  }
  /* 美工状态彩色:已出图=绿 / 待出图=橙 / 要作图=蓝 / 其余=灰 */
  &[data-tone="success"] {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 38%, var(--line));
    background: color-mix(in srgb, var(--success) 7%, transparent);
  }
  &[data-tone="warning"] {
    color: var(--warning);
    border-color: color-mix(in srgb, var(--warning) 42%, var(--line));
    background: color-mix(in srgb, var(--warning) 8%, transparent);
  }
  &[data-tone="brand"] {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 38%, var(--line));
    background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  }
  &[data-tone="muted"] {
    color: var(--ink-muted);
  }
  &.meishu.on {
    box-shadow: inset 0 0 0 1px
      color-mix(in srgb, var(--brand-600) 32%, transparent);
  }
  .rb-txt {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .caret-ico {
    flex: 0 0 auto;
    color: currentColor;
    opacity: 0.7;
    transition: transform 0.16s ease;
  }
  &.meishu.on .caret-ico {
    transform: rotate(180deg);
    opacity: 1;
  }
}

/* ── 列表行徽章带 ── 来源/类型/状态各自语义色,tokens 派生暗色自适应 */
.tag {
  display: inline-flex;
  align-items: center;
  min-height: 20px;
  padding: 1px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-pill);
  color: var(--ink-muted);
  background: var(--surface-sunken);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}
.t-type,
.t-copy {
  color: var(--brand-600);
  border-color: color-mix(in srgb, var(--brand-600) 38%, var(--line));
  background: color-mix(in srgb, var(--brand-600) 12%, transparent);
}
.t-mysql {
  color: var(--warning);
  border-color: color-mix(in srgb, var(--warning) 40%, var(--line));
  background: color-mix(in srgb, var(--warning) 14%, transparent);
}
.t-listed {
  color: var(--success);
  border-color: color-mix(in srgb, var(--success) 38%, var(--line));
  background: color-mix(in srgb, var(--success) 12%, transparent);
}
.t-new {
  color: var(--warning);
  border-color: color-mix(in srgb, var(--warning) 46%, var(--line));
  background: color-mix(in srgb, var(--warning) 18%, transparent);
}

/* ── 状态 chip(语义色克制) ── */
.chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 22px;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-pill);
  color: var(--ink-muted);
  background: var(--surface-panel);
  font-size: 13px;
  line-height: 1.25;

  &.lg {
    min-height: 26px;
    padding: 3px 11px;
    font-size: 14px;
  }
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
}

.ledger-foot {
  display: grid;
  gap: 8px;
  padding: 9px 14px 11px;
  border-top: 1px solid var(--line);
  color: var(--ink-muted);
}

/* ── 空态 ── */
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 40px 24px;
  text-align: center;

  strong {
    color: var(--ink-body);
    font-size: 15px;
    font-weight: 600;
  }
  .empty-sub {
    max-width: 38ch;
    color: var(--ink-muted);
    font-size: 13.5px;
    line-height: 1.5;
  }
  &.inline {
    padding: 28px 16px;
  }
}
.empty-mark {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  margin-bottom: 2px;
  border: 1px solid var(--line);
  border-radius: var(--r-card);
  background: var(--surface-sunken);

  &::after {
    content: "";
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--ink-ghost);
  }
}

/* ════════════ 右:AI 审图舞台 ════════════ */
.stage {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: auto;
}

/* ── 产品头:合并 inline facts,不做 KV 卡 ── */
.prod-head {
  flex: 0 0 auto;
  display: flex;
  flex-direction: row;
  align-items: flex-start;
  gap: 14px;
  padding: 12px 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--r-card);
  box-shadow: var(--shadow-2);
}
.ph-thumb {
  position: relative;
  flex: 0 0 auto;
  display: grid;
  place-items: center;
  width: 76px;
  height: 76px;
  padding: 0;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--r-ctrl);
  background: var(--surface-base);
  cursor: zoom-in;

  img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
  &:disabled {
    cursor: default;
  }
  &:not(:disabled):hover,
  &:not(:disabled):focus-visible {
    outline: none;
    box-shadow: inset 0 0 0 2px
      color-mix(in srgb, var(--brand-600) 46%, transparent);
  }
}
.ph-thumb-empty {
  color: var(--ink-faint);
  font-size: 12px;
}
.ph-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ph-line {
  display: flex;
  align-items: center;
  gap: 10px;
}
.ph-spacer {
  flex: 1;
}
.sku-copy {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ink-strong);
  font-family: var(--font-mono);
  font-size: 17px;
  font-weight: 600;
  letter-spacing: -0.01em;
  cursor: pointer;

  span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  &::after {
    content: "复制";
    flex: 0 0 auto;
    padding: 2px 7px;
    border: 1px solid color-mix(in srgb, var(--brand-600) 22%, var(--line));
    border-radius: var(--r-pill);
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
    font-family: var(--font-sans);
    font-size: 12.5px;
    font-weight: 500;
    opacity: 1;
    transform: none;
    transition:
      opacity 0.16s ease,
      transform 0.16s ease;
  }
  &:hover,
  &:focus-visible {
    color: var(--brand-600);
    outline: none;

    &::after {
      opacity: 1;
      transform: translateX(0);
    }
  }
}
.ph-name {
  margin: 0;
  color: var(--ink-body);
  font-size: 14.5px;
  line-height: 1.35;
}
.ph-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  color: var(--ink-muted);
  font-size: 13px;

  span {
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  b {
    color: var(--ink-body);
    font-weight: 600;
  }
}

/* ── 审图主区(视觉焦点) ── */
.review {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.stage-tabs {
  flex: 0 0 auto;
  display: flex;
  gap: 6px;
  margin-bottom: 8px;
}
.stage-tab {
  min-height: 30px;
  padding: 4px 16px;
  border: 1px solid var(--line);
  border-radius: var(--r-pill);
  background: var(--surface-panel);
  color: var(--ink-muted);
  font-size: 13.5px;
  cursor: pointer;
  transition:
    background 0.12s ease,
    color 0.12s ease,
    border-color 0.12s ease;

  &:hover {
    background: var(--surface-sunken);
  }
  &.active {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
    font-weight: 600;
  }
}

.rv-card {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--line);
  border-radius: var(--r-card);
  background: var(--surface-panel);
  box-shadow: var(--shadow-2);
}

.card-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 7px 14px;
  border-bottom: 1px solid var(--line);

  h3 {
    margin: 0;
    color: var(--ink-strong);
    font-size: 14.5px;
    font-weight: 650;
  }
  .card-note {
    flex-basis: 100%;
    margin: 0;
    color: var(--ink-muted);
    font-size: 13.5px;
    line-height: 1.5;
  }
  .card-meta {
    color: var(--ink-muted);
    font-size: 12.5px;
  }
  &.live h3 {
    margin: 0;
  }
  .gen-stage {
    color: var(--ink-body);
    font-size: 14px;
    font-weight: 600;
  }
  .gen-count {
    color: var(--brand-600);
    font-size: 13px;
  }
  .gen-note {
    color: var(--ink-muted);
    font-size: 12.5px;
  }
}

.card-scroll {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow: auto;
  padding: 10px 14px;
}

/* ── 阶段 prepare ── */
.prep-body {
  display: grid;
  grid-template-columns: minmax(190px, 0.42fr) minmax(260px, 0.58fr);
  gap: 14px;
}
.prep-image {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 0;
  /* 图片列与详情列滚动解耦:字段列滚动时图片 sticky 固定在顶,不被带走 */
  align-self: start;
  position: sticky;
  top: 0;

  .main-image {
    flex: 1;
    min-height: 220px;
  }
  .auto-tag {
    align-self: flex-start;
    padding: 2px 8px;
    border: 1px solid var(--line);
    border-radius: var(--r-pill);
    color: var(--ink-muted);
    background: var(--surface-sunken);
    font-size: 11.5px;
  }
}
.prep-fields {
  display: grid;
  align-content: start;
  gap: 10px;
}

.field {
  display: grid;
  gap: 4px;
  color: var(--ink-body);
  font-size: 14px;
}
.degrade-note {
  color: var(--warning);
  font-size: 12.5px;
}

/* prepare:Listing 文案 可编辑覆盖区 */
.copy-block {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--line);
}
.copy-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.copy-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--ink-strong);
}
.copy-src {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: var(--r-pill);
  color: var(--ink-muted);
  background: var(--surface-sunken);
}
.copy-src[data-on="true"] {
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 10%, transparent);
}
/* 五点/亮点:每条一框 repeater(序号 + 计数 + 删除 + 加一条) */
.copy-list > span {
  display: block;
  font-size: 13px;
  color: var(--ink-muted);
  margin-bottom: 4px;
}
.copy-item {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-bottom: 6px;
}
.copy-item .ci-no {
  flex: 0 0 auto;
  width: 18px;
  height: 18px;
  margin-top: 7px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border-radius: var(--r-pill);
}
.copy-item textarea.copy-ta {
  flex: 1;
  min-width: 0;
  resize: vertical;
  font: inherit;
  font-size: 13.5px;
  line-height: 1.5;
}
/* 亮点:单文本框(一整段) */
.copy-single textarea.copy-ta {
  width: 100%;
  resize: vertical;
  font: inherit;
  font-size: 13.5px;
  line-height: 1.5;
}
.ci-meta {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  min-width: 46px;
}
.ci-del {
  border: 0;
  background: transparent;
  color: var(--ink-muted);
  cursor: pointer;
  font-size: 16px;
  line-height: 1;
  padding: 0 4px;
}
.ci-del:hover {
  color: var(--warning);
}
.ci-count {
  font-size: 11px;
  color: var(--ink-muted);
  white-space: nowrap;
}
.ci-count.over {
  color: var(--warning);
}
.ci-add {
  margin-top: 2px;
}

.card-foot {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 16px;
  border-top: 1px solid var(--line);
}
.foot-missing {
  color: var(--warning);
  font-size: 13px;
}

.upload-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;

  .upload-hint {
    color: var(--ink-muted);
    font-size: 13.5px;
  }
}
.upload-list {
  display: grid;
  gap: 8px;
  max-height: 180px;
  overflow: auto;
}
.upload-item {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 8px;
  align-items: center;

  .u-role {
    color: var(--ink-muted);
    font-size: 11px;
  }
  strong {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--ink-body);
    font-size: 13.5px;
  }
  .ipt {
    grid-column: span 2;
  }
}

/* ── 阶段 generating ── */
/* AI 读产品:生成中实时上游信息(分析/竞品/锚点/提示词进度);有图后收成摘要行 */
.gen-read {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 16px 18px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: color-mix(in srgb, var(--brand-600) 4%, transparent);

  .gr-block {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .gr-eyebrow {
    color: var(--ink-muted);
    font-size: 11px;
    letter-spacing: 0.06em;
    text-transform: uppercase;
  }
  .gr-text {
    margin: 0;
    color: var(--ink-body);
    font-size: 14px;
    line-height: 1.6;
    white-space: pre-wrap;
  }
  .gr-text.muted {
    display: flex;
    align-items: center;
    gap: 8px;
    color: var(--ink-muted);
  }
  .gr-anchors {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .gr-anchor {
    display: inline-flex;
    align-items: baseline;
    gap: 6px;
    padding: 4px 10px;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: color-mix(in srgb, var(--ink-strong) 4%, transparent);
    color: var(--ink-body);
    font-size: 13.5px;
  }
  .gr-anchor b {
    color: var(--brand-600);
    font-weight: 600;
    font-size: 12px;
  }
  .gr-progress {
    color: var(--ink-muted);
    font-size: 13px;
  }

  &.compact {
    flex-direction: row;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    padding: 10px 14px;
    margin-bottom: 12px;
  }
  &.compact .gr-sum {
    color: var(--ink-body);
    font-size: 13.5px;
  }
}
.gen-error {
  margin: 12px 0 0;
  color: var(--danger);
  font-size: 13.5px;
}

/* ── 阶段 review / done:原图 ↔ 套图 ── */
/* ── 图片容器通用 ── */
.main-image {
  display: grid;
  place-items: center;
  overflow: hidden;
  border-radius: var(--r-ctrl);
  background: var(--surface-base);
  border: 1px solid var(--line);

  img {
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
}
.image-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  width: 100%;
  height: 100%;
  padding: 16px;
  color: var(--ink-faint);
  font-size: 13.5px;
  text-align: center;

  &.loading {
    color: var(--ink-muted);
  }
  &.fail {
    flex-direction: column;
    gap: 6px;
    color: var(--danger);
    font-size: 13px;
  }
}
.fail-mark {
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: color-mix(in srgb, var(--danger) 14%, transparent);
  color: var(--danger);
  font-weight: 700;
  font-size: 14px;
}

.live-dot {
  flex: 0 0 auto;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--brand-600);
  animation: ops-pulse 1s ease-in-out infinite;
}
@keyframes ops-pulse {
  0%,
  100% {
    opacity: 0.3;
  }
  50% {
    opacity: 1;
  }
}
@keyframes ops-shimmer {
  0% {
    background-position:
      180% 0,
      0 0;
  }
  100% {
    background-position:
      -80% 0,
      0 0;
  }
}

/* ── 套图网格 + 单图卡 ── 商品主图 + AI 套图同一网格,全部一屏可见,点开灯箱看大图 */
.gallery-grid {
  flex: 1;
  min-height: 0;
  display: grid;
  /* 全部一屏可见:固定 2 行 + 5 列(9→5+4,8→5+3),格子填满套图区高度,点开灯箱看最大图 */
  grid-template-columns: repeat(5, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.shot {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--r-ctrl);
  background: var(--surface-panel);

  &.failed {
    border-color: color-mix(in srgb, var(--danger) 45%, var(--line));
  }
}
.shot-img {
  position: relative;
  flex: 1;
  min-height: 0;
  display: grid;
  place-items: center;
  width: 100%;
  padding: 0;
  overflow: hidden;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: var(--surface-base);
  cursor: zoom-in;

  img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
  &:disabled {
    cursor: default;
  }
  &:not(:disabled):hover,
  &:not(:disabled):focus-visible {
    outline: none;
    box-shadow: inset 0 0 0 2px
      color-mix(in srgb, var(--brand-600) 46%, transparent);
  }

  .shot-skeleton {
    width: 100%;
    height: 100%;
    background:
      linear-gradient(
        100deg,
        transparent 30%,
        color-mix(in srgb, var(--line) 55%, transparent) 50%,
        transparent 70%
      ),
      var(--surface-sunken);
    background-size:
      220% 100%,
      100% 100%;
    background-repeat: no-repeat;
    animation: ops-shimmer 1.25s ease-in-out infinite;
  }
}
.shot-cap {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  min-height: 22px;
  padding: 3px 8px;

  strong {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    color: var(--ink-strong);
    font-size: 13px;
  }
  .mono {
    color: var(--ink-muted);
    font-size: 12.5px;
  }
  .cap-fail {
    color: var(--danger);
    font-size: 12.5px;
    font-weight: 600;
  }
}

.state-error {
  margin: 0 0 12px;
  padding: 7px 9px;
  border-radius: var(--r-ctrl);
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  font-size: 13.5px;

  &.inset {
    margin: 0 0 12px;
  }
}

/* ── 次级:重新 AI 出图(折叠) ── */
.redo {
  margin-top: 4px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}
.redo-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;

  .redo-label {
    margin-right: 2px;
    color: var(--ink-muted);
    font-size: 13px;
  }
}
.dims-bar {
  margin-top: 8px;
}
.dims-ipt {
  flex: 1;
  min-width: 160px;
  max-width: 280px;
}
.restyle-note {
  margin: 0;
  color: var(--ink-muted);
  font-size: 12.5px;
  line-height: 1.5;
}

/* ── 作图台 popup ── */
.studio-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  margin-bottom: 14px;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-card);
  background: var(--surface-sunken);
}
.ss-eyebrow {
  color: var(--ink-faint);
  font-size: 11px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
.ss-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  font-size: 13px;
  color: var(--ink-muted);

  b {
    color: var(--ink-strong);
    font-weight: 600;
  }
}
.studio-sec {
  display: grid;
  gap: 10px;
  padding: 14px 0;
  border-top: 1px solid var(--line);

  &:first-of-type {
    border-top: 0;
    padding-top: 0;
  }
  h4 {
    margin: 0;
    font-size: 14.5px;
    color: var(--ink-strong);
  }
}

/* ── 判定条(三态可逆,置于套图正上方)── */
.verdict-label {
  flex: 0 0 auto;
  color: var(--ink-muted);
  font-size: 13px;
}
.verdict-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 9px 14px;
  border-bottom: 1px solid var(--line);
  background: var(--surface-panel);

  .va-spacer {
    flex: 1 1 auto;
  }
}
.verdict-hint {
  font-size: 13px;
  color: var(--ink-muted);

  &.bad {
    color: var(--danger);
  }
  &.muted {
    color: var(--ink-faint);
  }
}
.verdict-seg {
  display: inline-flex;
  border: 1px solid var(--line);
  border-radius: var(--r-ctrl);
  overflow: hidden;
}
.vseg {
  min-height: 36px;
  padding: 0 22px;
  border: 0;
  border-left: 1px solid var(--line);
  background: transparent;
  color: var(--ink-body);
  font-size: 14px;
  cursor: pointer;
  transition:
    background 0.12s ease,
    color 0.12s ease;

  &:first-child {
    border-left: 0;
  }
  &:not(:disabled):hover {
    background: var(--surface-sunken);
  }
  &:disabled {
    cursor: not-allowed;
    opacity: 0.55;
  }
  &.active {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
    font-weight: 600;
  }
  &.good.active {
    color: var(--success);
    background: color-mix(in srgb, var(--success) 12%, transparent);
  }
  &.bad.active {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 12%, transparent);
  }
}
.aw-note {
  width: 100%;
  min-height: 48px;
  padding: 7px 10px;
  resize: vertical;
  font-size: 13.5px;
  line-height: 1.5;
}
.va-spacer {
  flex: 1;
}

/* ════════════ 次级紧凑区:作图要求 / 组合 / 版本 ════════════ */
.secondary {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.sec-row {
  border: 1px solid var(--line);
  border-radius: var(--r-card);
  background: var(--surface-panel);
}
.sec-label {
  color: var(--ink-strong);
  font-size: 13.5px;
  font-weight: 600;
}
.sec-sub {
  color: var(--ink-muted);
  font-size: 12.5px;
}

/* 作图要求条 */
.aw-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 12px;

  .aw-select {
    width: 128px;
  }
  .aw-sets {
    width: 64px;
    min-height: 30px;
    padding: 5px 8px;
  }
}

/* 组合子件:并入标题卡(产品头内 facts 下方);缩略图缩到 44px,复用 combo-head/children/child */
.ph-combo {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--line);
}
.ph-combo .combo-children {
  margin-top: 6px;
  gap: 6px;
}
.ph-combo .combo-child {
  width: 44px;
}
.ph-combo .combo-child img,
.ph-combo .combo-child .combo-child-empty {
  width: 44px;
  height: 44px;
}
.ph-combo .combo-child figcaption {
  font-size: 9px;
}
.combo-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.combo-tag {
  padding: 1px 7px;
  border: 1px solid var(--brand-600);
  border-radius: var(--r-pill);
  color: var(--brand-600);
  font-size: 11.5px;
}
.combo-note {
  color: var(--ink-muted);
  font-size: 12.5px;
}
.combo-children {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}
.combo-child {
  width: 64px;
  margin: 0;
  text-align: center;
  cursor: pointer;

  img,
  .combo-child-empty {
    width: 64px;
    height: 64px;
    object-fit: cover;
    border: 1px solid var(--line);
    border-radius: var(--r-ctrl);
    background: var(--surface-base);
  }
  .combo-child-empty {
    display: flex;
    align-items: center;
    justify-content: center;
    color: var(--ink-muted);
    font-size: 11px;
  }
  figcaption {
    margin-top: 2px;
    overflow: hidden;
    color: var(--ink-muted);
    font-size: 10.5px;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  &:hover img,
  &:hover .combo-child-empty {
    border-color: var(--brand-600);
  }
  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

/* 版本记录(折叠) */
.history-row {
  overflow: hidden;
}
.history-toggle {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 10px 12px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;

  &:hover {
    background: var(--surface-sunken);
  }
  .hist-count {
    color: var(--ink-muted);
    font-size: 12.5px;
  }
  .caret {
    margin-left: auto;
    color: var(--ink-muted);
    font-size: 10px;
    transition: transform 0.15s;
    &.open {
      transform: rotate(180deg);
    }
  }
}
.version-list {
  display: flex;
  flex-direction: column;
  max-height: 240px;
  overflow: auto;
  border-top: 1px solid var(--line);
}
.version-row {
  position: relative;
  display: grid;
  grid-template-columns: 48px minmax(96px, 1fr) auto 64px 140px;
  gap: 12px;
  align-items: center;
  min-height: 42px;
  padding: 9px 12px;
  border: 0;
  border-bottom: 1px solid var(--line);
  background: transparent;
  color: var(--ink-body);
  text-align: left;
  font-size: 13.5px;
  cursor: pointer;
  transition: background 0.12s ease-out;

  &:last-child {
    border-bottom: 0;
  }
  &:hover {
    background: var(--surface-sunken);
  }
  &.on {
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);

    &::before {
      content: "";
      position: absolute;
      left: 0;
      top: 8px;
      bottom: 8px;
      width: 2px;
      background: var(--brand-600);
    }
    .v-no {
      color: var(--brand-600);
    }
  }
  .v-no {
    color: var(--ink-strong);
    font-weight: 600;
  }
  .v-source {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .v-count {
    text-align: right;
    color: var(--ink-muted);
  }
  .v-time {
    text-align: right;
    color: var(--ink-muted);
    font-size: 12.5px;
  }
}

.stage-empty {
  flex: 1;
  min-height: 320px;
}

/* 详情抽屉 */
:deep(.detail-drawer .el-drawer__body) {
  padding: 12px 16px 20px;
}
.drawer-foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
}
.drawer-foot-hint {
  color: var(--ink-muted);
  font-size: 13px;
}

.group-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.group-form .gf-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13.5px;
}
.group-form .gf-row > span {
  width: 96px;
  color: var(--ink-soft, #6a6a6a);
  flex: 0 0 auto;
}
.group-form .gf-col {
  flex-direction: column;
  align-items: stretch;
}
.group-form .gf-col > span {
  width: auto;
}
.gf-skus {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.gf-sub {
  font-size: 12.5px;
  color: var(--ink-soft, #6a6a6a);
}
.gf-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.gf-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  font-size: 12px;
  border: 0.5px solid var(--line, #e3e3e3);
  border-radius: 999px;
}
.gf-x {
  border: none;
  background: none;
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
  color: var(--ink-soft, #999);
}
.gf-tip {
  font-size: 12px;
  line-height: 1.5;
  color: var(--brand-600, #2f6fd8);
  background: color-mix(in srgb, var(--brand-600, #2f6fd8) 8%, transparent);
  padding: 8px 10px;
  border-radius: 8px;
  margin: 0;
}
.gf-footer {
  display: flex;
  align-items: center;
  gap: 8px;
}
.gf-spacer {
  flex: 1;
}
.gf-danger {
  color: var(--danger, #c4453b);
}

/* 左侧筛选 el-select 高度对齐 */
.filter-row :deep(.el-select),
.bulk-bar :deep(.el-select),
.aw-row :deep(.el-select) {
  min-width: 0;
}

/* ════════════ 响应式 ════════════ */
@media (max-width: 1180px) {
  .ops-shell {
    grid-template-columns: 1fr;
    height: auto;
    min-height: 0;
  }
  .ledger {
    max-height: 540px;
  }
  .stage {
    overflow: visible;
  }
  .rv-card {
    min-height: 480px;
  }
}

@media (max-width: 760px) {
  .ops-page {
    padding: 8px 0 20px;
  }
  .ops-shell {
    gap: 10px;
  }
  .bar-top {
    flex-wrap: wrap;
  }
  .filter-row {
    flex-wrap: wrap;

    .flt-select {
      flex: 1 1 140px;
    }
  }
  .prep-body,
  .rv-body {
    grid-template-columns: 1fr;
  }
  .prep-image {
    /* 窄屏堆叠:图片不再 sticky 钉顶,正常随页滚 */
    position: static;
  }
  .gallery-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .verdict-bar {
    flex-wrap: wrap;
  }
  .version-row {
    grid-template-columns: 44px minmax(0, 1fr) auto;
  }
  .version-row .v-count,
  .version-row .v-time {
    display: none;
  }
  :deep(.detail-drawer) {
    width: 92vw !important;
  }
}
</style>
