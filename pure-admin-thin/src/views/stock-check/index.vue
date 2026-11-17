<script setup lang="ts">
import { prefetchPublicImages } from "@/utils/publicImageCache";
/**
 * 批量库存查询 —— 运营发货前自己先看库存够不够(2026-09-30)。
 *
 * 三种查法:贴 SKU(默认)、按授权店铺查库存(可多选合并)、上传发货计划表。
 * 库存计算在门户后端直接运行，上传模式保持审批口径。
 * 店铺和 SKU 列表共享多仓、筛选、勾选、计划填写、重量汇总与导出；物流说法与审批一致，
 * 运营在审批评论里看到的就是这些词。
 *
 * 查询期间按钮转圈，结果区显示已用时间；SKU 或快递较多时可能需要几分钟。
 * 桌面工作台版式按 2026-10-10 概念稿与 STYLE 拼装，局部约定见 docs/ui-page-recipes.md「批量库存查询」。
 */
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  shallowRef,
  watch
} from "vue";
import { ElMessage, type TableInstance } from "element-plus";
import { getCurrentUserInfo } from "@/api/user";
import { useUserStoreHook } from "@/store/modules/user";
import { userKey } from "@/utils/auth";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import ShipmentList from "./ShipmentList.vue";
import InventorySources from "./InventorySources.vue";
import ProcessingReservation from "./ProcessingReservation.vue";
import ComboSupply from "./ComboSupply.vue";
import StockLocks from "./StockLocks.vue";
import ProductThumbnail from "./ProductThumbnail.vue";
import ExceptionList from "./ExceptionList.vue";
import QueryWaiting from "./QueryWaiting.vue";
import QueryFeedback from "./QueryFeedback.vue";
import ApprovalEntry from "@/views/shipping-approval/ApprovalEntry.vue";
import {
  classifyQueryFailure,
  formatQueryTime,
  queryElapsedSeconds,
  queryErrorText,
  waitingBand,
  waitingMessage,
  type QueryFailure,
  type QueryScope
} from "./queryFeedback";
import {
  exceptionSummary,
  exceptionQuantityLabel,
  exceptionReviewDescription,
  exceptionSyncNotice,
  uniqueExceptionRecords
} from "./exceptions";
import {
  getStockMeta,
  queryStock,
  queryStockByPlan,
  getStockStores,
  queryStockByStore,
  getStockWeights,
  exportStockPlan,
  exportStockQuantities,
  type StockWeight,
  type StockStores,
  type StockBreakdown,
  type StockItem,
  type StockMeta,
  type StockResult,
  type StockShipment
} from "@/api/stock-check";
import {
  availableSigned as stockAvailableSigned,
  signedQuantity as stockSignedQuantity,
  defaultCollapsedPartSkus,
  filterAndSort,
  fillPlanned,
  sortedExportItems,
  quantityExportRows,
  purchasePlanQuantity,
  weightBatchFailed,
  freightWeights,
  formatWeightKg,
  freightWeightReason,
  shipmentTotals,
  sharedShipmentComponents,
  type ShipmentWeightTotal,
  type PlannerItem,
  type PlannerFilters,
  type SortField
} from "./planner";
import { readDraft, writeDraft, removeDraft, type StockDraft } from "./draft";
import { cleanPastedSkus, parseLines } from "./paste";

defineOptions({ name: "StockCheck" });

type Mode = "plan" | "paste" | "store";
const modeOptions = [
  { label: "贴 SKU", value: "paste" as Mode },
  { label: "按店铺查询", value: "store" as Mode },
  { label: "上传发货计划表", value: "plan" as Mode }
];
const mode = ref<Mode>("paste");
const userStore = useUserStoreHook();
const draftBusy = ref(true);
const draftFailure = ref("");
const draftNotice = ref("");
const draftRestored = ref(false);
const draftSaving = ref(false);
const draftSaved = ref(false);
let draftOwner = "";
let draftReady = false;
let hydrationVersion = 0;
let saveVersion = 0;
let disposed = false;

const meta = ref<StockMeta | null>(null);
const warehouseIds = ref<number[]>([]);
const includePurchasePlans = ref(false);
const storeOptions = ref<StockStores["stores"]>([]);
const storeGroups = computed(() => {
  const groups = new Map<string, StockStores["stores"]>();
  for (const option of storeOptions.value) {
    const region = option.region || "其他";
    if (!groups.has(region)) groups.set(region, []);
    groups.get(region)!.push(option);
  }
  return [...groups].map(([label, options]) => ({ label, options }));
});
const storeIds = ref<number[]>([]);
const shipper = ref("");
const storesLoading = ref(false);
const storesFailure = ref("");
const resultPage = ref(1);
const pageSize = 50;

async function loadStores() {
  if (running.value || storesLoading.value) return;
  const version = hydrationVersion;
  storesLoading.value = true;
  storesFailure.value = "";
  try {
    const res = await getStockStores();
    if (disposed || version !== hydrationVersion) return;
    storeOptions.value = res.stores;
    if (!shipper.value) shipper.value = res.shipper;
    if (!storeIds.value.length && res.stores.length === 1)
      storeIds.value = [res.stores[0].id];
  } catch (e: any) {
    if (!disposed && version === hydrationVersion)
      storesFailure.value = errMsg(e);
  } finally {
    if (!disposed && version === hydrationVersion) storesLoading.value = false;
  }
}

watch(mode, next => {
  if (draftBusy.value) return;
  clearResult();
  if (next !== "plan" && !storeOptions.value.length) loadStores();
});
watch(
  [storeIds, shipper, warehouseIds],
  () => {
    if (draftBusy.value) return;
    if (resultMode.value !== "plan") clearResult();
  },
  { deep: true }
);
const pasted = ref("");
const file = ref<File | null>(null);
const fileInput = ref<HTMLInputElement | null>(null);
const dragging = ref(false);

const running = ref(false);
const elapsed = ref(0);
let ticker: ReturnType<typeof setInterval> | null = null;
let queryStartedAt = 0;
let lastCompletedScopeKey = "";
const queryScope = ref<QueryScope | null>(null);
const previousQuerySeconds = ref<number | null>(null);
const queryFailure = ref<QueryFailure | null>(null);
const queryAnnouncement = ref("");
// 查询结果只整份替换；计划和毛重独立响应式，不代理完整物流轨迹。
const result = shallowRef<StockResult | null>(null);
const resultMode = ref<Mode>("plan");
const failure = ref("");
const planned = ref<Record<string, number | null>>({});
const planInputRevisions = ref<Record<string, number>>(Object.create(null));
const excludedSkus = ref(new Set<string>());
const selectedSkus = ref(new Set<string>());
const collapsedPartSkus = ref(new Set<string>());
const weights = ref<Record<string, StockWeight>>(Object.create(null));
const volumeDivisor = ref<number | undefined>(5000);
const volumeDivisorInputRevision = ref(0);
type ResultView = "inventory" | "freight" | "all";
const resultView = ref<ResultView>("inventory");
const resultTable = ref<TableInstance>();
const resultViews = [
  { value: "inventory" as ResultView, label: "库存与计划" },
  { value: "freight" as ResultView, label: "毛重与尺寸" },
  { value: "all" as ResultView, label: "全部列" }
];
const showInventory = computed(() => resultView.value !== "freight");
const showFreight = computed(() => resultView.value !== "inventory");
const dimensionColumns = [
  { field: "length_cm", label: "长" },
  { field: "width_cm", label: "宽" },
  { field: "height_cm", label: "高" }
] as const;
const sortLabels: Record<SortField, string> = {
  sku: "SKU",
  available: "可用",
  available_signed: "现货＋签收／齐货",
  signed_quantity: "已签收／齐货待加工",
  transit: "待到货／加工",
  purchase_plan_quantity: "待采购计划量",
  planned: "计划发货",
  weight_g: "单品毛重",
  length_cm: "包装长",
  width_cm: "包装宽",
  height_cm: "包装高",
  volume_weight_kg: "体积重",
  chargeable_weight_kg: "计费重"
};
const resultStoreIds = ref<number[]>([]);
const exportStoreId = ref<number | undefined>();
const exporting = ref(false);
const quantityExporting = ref(false);
const exportFailure = ref("");
const weightsRunning = ref(false);
const weightsProgress = ref("");
const weightsFailure = ref("");
const filters = ref<PlannerFilters>({
  keyword: "",
  store: "",
  productType: "all",
  quantity: "all"
});
const sort = ref<{
  field: SortField | "";
  order: "ascending" | "descending" | null;
}>({
  field: "",
  order: null
});
let requestVersion = 0;
let queryController: AbortController | null = null;
let weightsController: AbortController | null = null;
let exportController: AbortController | null = null;
let quantityExportController: AbortController | null = null;
let weightAttempts = new Set<string>();

function stopWeights() {
  weightsController?.abort();
  weightsController = null;
  weightsRunning.value = false;
  weightsProgress.value = "";
}

function clearResult() {
  draftRestored.value = false;
  draftNotice.value = "";
  requestVersion += 1;
  stopWeights();
  exportController?.abort();
  exporting.value = false;
  quantityExportController?.abort();
  quantityExporting.value = false;
  result.value = null;
  failure.value = "";
  queryFailure.value = null;
  queryScope.value = null;
  previousQuerySeconds.value = null;
  queryAnnouncement.value = "";
  exportFailure.value = "";
  weightsFailure.value = "";
  planned.value = {};
  planInputRevisions.value = Object.create(null);
  excludedSkus.value = new Set();
  selectedSkus.value = new Set();
  collapsedPartSkus.value = new Set();
  weights.value = Object.create(null);
  weightAttempts = new Set();
}

watch(pasted, () => {
  if (draftBusy.value) return;
  if (resultMode.value === "paste") clearResult();
});

// ---------- 贴进来的文字 → SKU 列表 ----------
const parsed = computed(() => parseLines(pasted.value));
const maxLines = computed(() => meta.value?.max_lines || 300);
const tooMany = computed(() => parsed.value.lines.length > maxLines.value);
const pastePreview = computed(() => parsed.value.lines.slice(0, 6));
const canTidyPasted = computed(
  () =>
    !running.value &&
    parsed.value.lines.length > 0 &&
    pasted.value !== parsed.value.lines.map(line => line.sku).join("\n")
);
function tidyPasted() {
  if (!canTidyPasted.value) return;
  pasted.value = cleanPastedSkus(pasted.value);
}

/** 识别数量按去重后的 SKU 计算，忽略的行可展开核对。 */
const pasteNote = computed(() => {
  const n = parsed.value.lines.length;
  if (tooMany.value) {
    return `${n} 个 SKU，一次最多 ${maxLines.value} 个，请分几次查`;
  }
  const parts: string[] = [];
  if (parsed.value.blankRows) {
    parts.push(`忽略 ${parsed.value.blankRows} 行空白`);
  }
  if (parsed.value.duplicates) {
    parts.push(`合并 ${parsed.value.duplicates} 个重复项`);
  }
  if (parsed.value.skipped) parts.push(`忽略 ${parsed.value.skipped} 行无效项`);
  return (
    parts.join(" · ") || (n ? "计划数量在查询结果中填写" : "粘贴列表后自动识别")
  );
});

const canRun = computed(() =>
  running.value || draftBusy.value
    ? false
    : mode.value === "store"
      ? storeIds.value.length > 0 &&
        (storeIds.value.length === 1 ||
          !!meta.value?.multi_store_query_enabled) &&
        !!shipper.value.trim() &&
        !storesLoading.value &&
        !!meta.value?.store_query_enabled
      : mode.value === "paste"
        ? parsed.value.lines.length > 0 &&
          !tooMany.value &&
          !!shipper.value.trim() &&
          !storesLoading.value &&
          (storeIds.value.length <= 1 ||
            !!meta.value?.multi_store_query_enabled)
        : !!file.value
);

// ---------- 上传 ----------
function setFile(f: File | null) {
  if (f && !/\.xlsx?$/i.test(f.name)) {
    ElMessage.warning("只认发货计划表（Excel：.xls 或 .xlsx）");
    return;
  }
  file.value = f;
}

function pick() {
  if (!running.value) fileInput.value?.click();
}

function pickFile(event: Event) {
  const input = event.target as HTMLInputElement;
  setFile(input.files?.[0] ?? null);
  input.value = "";
}

/** 没选文件时整块投放区都能点;选了文件后只认「换一个」「清除」两个按钮 */
function onDropClick() {
  if (!file.value) pick();
}

function onDropKey(event: KeyboardEvent) {
  if (file.value || event.target !== event.currentTarget) return;
  event.preventDefault();
  pick();
}

function onDrop(event: DragEvent) {
  dragging.value = false;
  const dropped = event.dataTransfer?.files?.[0];
  if (dropped && !running.value) setFile(dropped);
}

const fileSize = computed(() => {
  const size = file.value?.size ?? 0;
  return size >= 1024 * 1024
    ? `${(size / 1024 / 1024).toFixed(1)} MB`
    : `${Math.max(1, Math.round(size / 1024))} KB`;
});

// ---------- 查 ----------
function errMsg(e: any): string {
  return queryErrorText(e);
}

function updateElapsed() {
  if (running.value)
    elapsed.value = queryElapsedSeconds(queryStartedAt, performance.now());
}

function startTicker() {
  stopTicker();
  elapsed.value = 0;
  queryStartedAt = performance.now();
  ticker = setInterval(updateElapsed, 1000);
}

function stopTicker() {
  if (ticker) clearInterval(ticker);
  ticker = null;
}

async function run() {
  if (!canRun.value) return;
  const scopeKey = JSON.stringify({
    mode: mode.value,
    stores: storeIds.value,
    shipper: shipper.value.trim(),
    warehouses: warehouseIds.value,
    includePurchasePlans: includePurchasePlans.value,
    skus:
      mode.value === "paste" ? parsed.value.lines.map(line => line.sku) : [],
    file:
      mode.value === "plan" && file.value
        ? [file.value.name, file.value.size, file.value.lastModified]
        : null
  });
  const priorSeconds =
    result.value &&
    scopeKey === lastCompletedScopeKey &&
    Number.isFinite(result.value.seconds) &&
    (result.value.seconds ?? 0) > 0
      ? result.value.seconds
      : null;
  clearResult();
  const version = requestVersion;
  const selectedMode = mode.value;
  const selectedStores = [...storeIds.value];
  const selectedShipper = shipper.value.trim();
  const selectedWarehouses = [...warehouseIds.value];
  const selectedPurchasePlans = includePurchasePlans.value;
  queryScope.value = {
    mode: selectedMode,
    includePurchasePlans: selectedPurchasePlans,
    stores: selectedStores.map(
      id =>
        storeOptions.value.find(option => option.id === id)?.name ||
        `店铺 ${id}`
    ),
    warehouses: selectedWarehouses.map(
      id =>
        meta.value?.warehouses.find(warehouse => Number(warehouse.wid) === id)
          ?.name || `仓库 ${id}`
    ),
    skuCount: selectedMode === "paste" ? parsed.value.lines.length : 0,
    fileName: selectedMode === "plan" ? file.value?.name || "" : ""
  };
  previousQuerySeconds.value = priorSeconds;
  queryController = new AbortController();
  const signal = queryController.signal;
  running.value = true;
  startTicker();
  queryAnnouncement.value = waitingMessage(0, selectedMode);
  try {
    const res =
      selectedMode === "store"
        ? await queryStockByStore(
            {
              store_ids: selectedStores,
              shipper: selectedShipper,
              warehouse_ids: selectedWarehouses,
              include_purchase_plans: selectedPurchasePlans
            },
            signal
          )
        : selectedMode === "paste"
          ? await queryStock(
              {
                store_ids: selectedStores,
                shipper: selectedShipper,
                warehouse_ids: selectedWarehouses,
                include_purchase_plans: selectedPurchasePlans,
                lines: parsed.value.lines
              },
              signal
            )
          : await queryStockByPlan(
              file.value as File,
              signal,
              selectedPurchasePlans
            );
    if (version !== requestVersion || signal.aborted) return;
    // Large result sets resolve as each thumbnail enters the viewport, across all pages.
    await prefetchPublicImages(
      res.items.length <= 100 ? res.items.map(item => item.image_url) : [],
      signal
    );
    if (version !== requestVersion || signal.aborted) return;
    result.value = res;
    lastCompletedScopeKey = scopeKey;
    queryAnnouncement.value = `库存查询完成，共 ${res.items.length} 个 SKU。`;
    resultMode.value = selectedMode;
    resultStoreIds.value = selectedStores;
    exportStoreId.value = selectedStores[0] ?? storeOptions.value[0]?.id;
    planned.value = Object.fromEntries(
      res.items.map(item => [item.sku, item.planned])
    );
    collapsedPartSkus.value = new Set(defaultCollapsedPartSkus(res.items));
    weights.value = Object.create(null);
    filters.value = {
      keyword: "",
      store: "",
      productType: "all",
      quantity: "all"
    };
    sort.value = { field: "", order: null };
    resultView.value = "inventory";
    openKeys.value = [];
    resultPage.value = 1;
  } catch (e: any) {
    if (version !== requestVersion || signal.aborted) return;
    failure.value = errMsg(e);
    queryFailure.value = classifyQueryFailure(e);
    queryAnnouncement.value = `${queryFailure.value.title}。${queryFailure.value.description}`;
  } finally {
    if (version === requestVersion) {
      running.value = false;
      queryController = null;
      stopTicker();
    }
  }
}

const clock = computed(() => formatQueryTime(elapsed.value));
const failureFeedback = computed<QueryFailure>(
  () => queryFailure.value || classifyQueryFailure({ message: failure.value })
);
// Announce only coarse changes; an every-second clock is not a live region.
watch(
  () => waitingBand(elapsed.value),
  () => {
    if (running.value && queryScope.value)
      queryAnnouncement.value = waitingMessage(
        elapsed.value,
        queryScope.value.mode
      );
  }
);

// ---------- 结果 ----------
const plannerMode = computed(() => resultMode.value !== "plan");
const hasPurchasePlans = computed(
  () => result.value?.purchase_plans?.enabled === true
);
const missingInventorySources = computed(() =>
  (result.value?.items ?? []).some(item => !item.inventory_sources)
);
const purchasePlanSettingChanged = computed(
  () => !!result.value && includePurchasePlans.value !== hasPurchasePlans.value
);
const purchasePlanSyncTime = computed(() => {
  const stamp = result.value?.purchase_plans?.synced_at;
  return stamp ? formatStockTime(stamp) : "尚无同步记录";
});
const purchasePlanNotice = computed(() => {
  if (!hasPurchasePlans.value) return "";
  if (result.value?.purchase_plans?.status === "unavailable")
    return "采购计划暂未查成，相关数量显示未查询。";
  if (result.value?.purchase_plans?.status === "stale")
    return "采购计划同步有延迟，当前显示上次同步的数据。";
  return "";
});
const allItems = computed<PlannerItem[]>(() =>
  (result.value?.items ?? []).map(item => ({
    ...item,
    excluded: plannerMode.value && excludedSkus.value.has(item.sku),
    selected: plannerMode.value && selectedSkus.value.has(item.sku),
    planned: plannerMode.value
      ? (planned.value[item.sku] ?? null)
      : item.planned,
    weight_g: weights.value[item.sku]?.weight_g ?? null,
    length_cm: weights.value[item.sku]?.length_cm ?? null,
    width_cm: weights.value[item.sku]?.width_cm ?? null,
    height_cm: weights.value[item.sku]?.height_cm ?? null,
    ...freightWeights(weights.value[item.sku], volumeDivisor.value)
  }))
);
const sortedItems = computed(() => {
  const items =
    !plannerMode.value && !sort.value.field
      ? [
          ...allItems.value.filter(item => item.short),
          ...allItems.value.filter(item => !item.short)
        ]
      : allItems.value;
  return filterAndSort(items, filters.value, sort.value);
});
const resultStores = computed(() => [
  ...new Set(allItems.value.flatMap(item => item.stores ?? []))
]);
const resultStoreOptions = computed(() =>
  resultStoreIds.value.length
    ? storeOptions.value.filter(option =>
        resultStoreIds.value.includes(option.id)
      )
    : storeOptions.value
);
const exportStoreName = computed(
  () =>
    resultStoreOptions.value.find(option => option.id === exportStoreId.value)
      ?.name
);
const exportRows = computed(() =>
  sortedExportItems(allItems.value, sort.value, exportStoreName.value)
);
const shipment = computed(() => shipmentTotals(allItems.value));
const sharedComponents = computed(() =>
  sharedShipmentComponents(allItems.value)
);
const sharedNoticeVisible = ref(false);
const sharedNoticeTrigger = ref<HTMLButtonElement>();
const sharedNoticePanel = ref<HTMLElement>();
watch(sharedComponents, value => {
  if (!value.length) sharedNoticeVisible.value = false;
});
function closeSharedNotice() {
  sharedNoticeVisible.value = false;
  sharedNoticeTrigger.value?.focus({ preventScroll: true });
}
const selectableItems = computed(() =>
  sortedItems.value.filter(item => !item.excluded)
);
const filteredSelected = computed(() =>
  selectableItems.value.filter(item => item.selected)
);
const allFilteredSelected = computed(
  () =>
    selectableItems.value.length > 0 &&
    filteredSelected.value.length === selectableItems.value.length
);
const filteredIndeterminate = computed(
  () => filteredSelected.value.length > 0 && !allFilteredSelected.value
);
const canFill = computed(() =>
  filteredSelected.value.some(item => stockAvailableSigned(item) !== null)
);
const fillableCount = computed(() => filteredSelected.value.length);
const activeFilters = computed(
  () =>
    !!filters.value.keyword.trim() ||
    !!filters.value.store ||
    !!filters.value.excludedOnly ||
    filters.value.productType !== "all" ||
    filters.value.quantity !== "all"
);
const exportDisabledReason = computed(() => {
  if (!resultStoreOptions.value.length)
    return "没有授权发货店铺，请联系管理员分配权限";
  if (!exportStoreId.value) return "先选择发货店铺";
  if (!shipment.value.selectedSkus) return "勾选要发货的 SKU 后可导出";
  return exportRows.value.length ? "" : "填写大于 0 的计划数量后可导出";
});
const missingExportCodes = computed(() =>
  exportStoreId.value
    ? exportRows.value.filter(item => !item.msku || !item.fnsku).length
    : 0
);
function clearFilters() {
  filters.value = {
    keyword: "",
    store: "",
    productType: "all",
    quantity: "all"
  };
}
function clearSort() {
  sort.value = { field: "", order: null };
  resultTable.value?.clearSort();
  resultPage.value = 1;
  openKeys.value = [];
}

watch(
  filters,
  () => {
    if (draftBusy.value) return;
    resultPage.value = 1;
    openKeys.value = [];
  },
  { deep: true }
);
watch(
  () => sortedItems.value.length,
  length => {
    if (draftBusy.value) return;
    resultPage.value = Math.min(
      resultPage.value,
      Math.max(1, Math.ceil(length / pageSize))
    );
  }
);
function changeSort(event: {
  prop: SortField;
  order: "ascending" | "descending" | null;
}) {
  if (!event.prop) return;
  const field = event.order ? event.prop : "";
  if (sort.value.field === field && sort.value.order === event.order) return;
  sort.value = { field, order: event.order };
  resultPage.value = 1;
  openKeys.value = [];
}
function setPlanned(sku: string, quantity: number | undefined | null) {
  if (excludedSkus.value.has(sku)) return;
  planned.value[sku] =
    quantity == null ? null : Math.max(0, Math.floor(quantity));
  exportFailure.value = "";
}
async function commitNumberInput(
  event: FocusEvent,
  currentValue: () => number | undefined | null,
  rebuildInput: () => void
) {
  // InputNumber 2.11.5 can clear userInput on blur without syncing its cached
  // currentValue after an input-only update. Inspect after its render flush.
  const target = event.target;
  const input =
    target instanceof HTMLInputElement
      ? target
      : target instanceof HTMLElement
        ? target.querySelector("input")
        : null;
  await nextTick();
  if (!input?.isConnected || document.activeElement === input) return;
  const value = currentValue();
  const expected = value == null ? "" : String(value);
  if (
    input.value === expected &&
    (input.getAttribute("aria-valuenow") ?? "") === expected
  )
    return;
  rebuildInput();
}
function commitPlannedInput(sku: string, event: FocusEvent) {
  return commitNumberInput(
    event,
    () => planned.value[sku],
    () => {
      planInputRevisions.value[sku] = (planInputRevisions.value[sku] ?? 0) + 1;
    }
  );
}
function commitVolumeDivisor(event: FocusEvent) {
  return commitNumberInput(
    event,
    () => volumeDivisor.value,
    () => {
      volumeDivisorInputRevision.value += 1;
    }
  );
}
function setSelected(sku: string, checked: unknown) {
  if (exporting.value || excludedSkus.value.has(sku)) return;
  if (checked === true) selectedSkus.value.add(sku);
  else selectedSkus.value.delete(sku);
  exportFailure.value = "";
}
function toggleFilteredSelection(checked: unknown) {
  if (exporting.value) return;
  for (const item of selectableItems.value) {
    if (checked === true) selectedSkus.value.add(item.sku);
    else selectedSkus.value.delete(item.sku);
  }
  exportFailure.value = "";
}
function clearSelection() {
  if (!exporting.value) selectedSkus.value = new Set();
}
function toggleExcluded(sku: string) {
  if (exporting.value || !plannerMode.value) return;
  if (excludedSkus.value.has(sku)) excludedSkus.value.delete(sku);
  else {
    excludedSkus.value.add(sku);
    selectedSkus.value.delete(sku);
  }
  exportFailure.value = "";
}
function restoreExcluded() {
  if (exporting.value) return;
  excludedSkus.value = new Set();
  filters.value.excludedOnly = false;
  exportFailure.value = "";
}
function fillFromTotal() {
  const update = fillPlanned(
    sortedItems.value,
    planned.value,
    result.value?.processing_reservations?.status
  );
  planned.value = update.planned;
  exportFailure.value = "";
  ElMessage.success(
    `已填写 ${update.filled} 个 SKU${update.reservationReview ? `，${update.reservationReview} 个加工预留待核，保留原数量` : ""}${update.unknown ? `，${update.unknown} 个合计未查询，保留原数量` : ""}`
  );
}
function pendingSelectedWeights() {
  return allItems.value
    .filter(
      item =>
        item.selected &&
        !item.excluded &&
        !weights.value[item.sku] &&
        !weightAttempts.has(item.sku)
    )
    .map(item => item.sku);
}
async function loadWeights(requested: string[] = pendingSelectedWeights()) {
  if (!result.value || !requested.length || weightsRunning.value) return;
  const version = requestVersion;
  const queue = [...new Set(requested)];
  const queued = new Set(queue);
  const controller = new AbortController();
  weightsController = controller;
  weightsRunning.value = true;
  weightsFailure.value = "";
  let finished = 0;
  let failed = 0;
  weightsProgress.value = `已查询 0 / ${queued.size}`;
  try {
    while (queue.length) {
      const batch = queue.splice(0, 100);
      batch.forEach(sku => weightAttempts.add(sku));
      try {
        const response = await getStockWeights(batch, controller.signal);
        if (version !== requestVersion || controller.signal.aborted) return;
        const fetched = new Map(response.items.map(item => [item.sku, item]));
        const batchWeights = batch.map(
          sku =>
            fetched.get(sku) ?? {
              sku,
              weight_g: null,
              length_cm: null,
              width_cm: null,
              height_cm: null,
              status: "error" as const
            }
        );
        for (const weight of batchWeights) {
          weights.value[weight.sku] = weight;
          if (weight.status === "error") failed += 1;
        }
        if (weightBatchFailed(batchWeights)) {
          finished += batch.length;
          weightsProgress.value = `已查询 ${finished} / ${queued.size}`;
          const remaining = queue.length;
          queue.forEach(sku => weightAttempts.add(sku));
          weightsFailure.value = `本批毛重和尺寸全部查询失败，已停止后续查询。${remaining ? `剩余 ${remaining} 个未查询。` : "稍后重试。"}`;
          break;
        }
      } catch (e: any) {
        if (version !== requestVersion || controller.signal.aborted) return;
        for (const sku of batch) {
          weights.value[sku] = {
            sku,
            weight_g: null,
            length_cm: null,
            width_cm: null,
            height_cm: null,
            status: "error"
          };
        }
        failed += batch.length;
        queue.forEach(sku => weightAttempts.add(sku));
        weightsFailure.value = errMsg(e);
        // A transport/auth/source failure stops remaining calls; success batches stay visible.
        break;
      }
      finished += batch.length;
      for (const sku of pendingSelectedWeights()) {
        if (!queued.has(sku)) {
          queued.add(sku);
          queue.push(sku);
        }
      }
      weightsProgress.value = `已查询 ${finished} / ${queued.size}`;
    }
    if (failed && !weightsFailure.value)
      weightsFailure.value = `${failed} 个 SKU 毛重未查成，可重新查询。`;
  } finally {
    if (version === requestVersion && weightsController === controller) {
      weightsRunning.value = false;
      weightsController = null;
    }
  }
}
function lookupWeights() {
  if (weightsRunning.value) return;
  const requested =
    plannerMode.value && selectedSkus.value.size
      ? allItems.value.filter(item => item.selected && !item.excluded)
      : sortedItems.value;
  resultView.value = "freight";
  void loadWeights(requested.map(item => item.sku));
}
watch(
  () => [...selectedSkus.value],
  () => {
    if (!draftBusy.value && plannerMode.value) void loadWeights();
  }
);
function shipmentWeightValue(total: ShipmentWeightTotal) {
  if (!shipment.value.selectedSkus) return "待选择";
  if (!shipment.value.plannedSkus) return "待填写";
  return total.knownSkus ? formatWeightKg(total.kg) : "待查询";
}
function shipmentWeightCaption(total: ShipmentWeightTotal) {
  if (!shipment.value.plannedSkus) return undefined;
  if (total.missingUnits)
    return `${total.knownSkus ? "已知小计 · " : ""}${total.missingUnits} 件未计入`;
  return undefined;
}
function weightLabel(sku: string) {
  const weight = weights.value[sku];
  if (!weight) return "未查询";
  if (weight.status === "missing") return "未维护";
  if (weight.status === "error") return "查询失败";
  return weight.weight_g ?? "未维护";
}
function dimensionLabel(
  sku: string,
  field: (typeof dimensionColumns)[number]["field"]
) {
  const measurement = weights.value[sku];
  if (!measurement) return "未查询";
  if (measurement[field] != null) return measurement[field];
  return measurement.status === "error" ? "查询失败" : "未维护";
}
function freightWeightLabel(
  item: PlannerItem,
  field: "volume_weight_kg" | "chargeable_weight_kg"
) {
  return item[field] != null
    ? formatWeightKg(item[field])
    : freightWeightReason(
        weights.value[item.sku],
        volumeDivisor.value,
        field === "volume_weight_kg" ? "volume" : "chargeable"
      );
}
async function exportPlan() {
  if (
    !result.value ||
    !exportRows.value.length ||
    !exportStoreId.value ||
    exporting.value
  )
    return;
  const version = requestVersion;
  const controller = new AbortController();
  exportController = controller;
  exporting.value = true;
  exportFailure.value = "";
  try {
    const response = await exportStockPlan(
      {
        store_ids: [...resultStoreIds.value],
        export_store_id: exportStoreId.value,
        shipper: result.value.shipper ?? shipper.value.trim(),
        items: exportRows.value
      },
      controller.signal
    );
    if (version !== requestVersion || controller.signal.aborted) return;
    downloadFile(response.file_b64, response.file_name);
  } catch (e: any) {
    if (version !== requestVersion || controller.signal.aborted) return;
    exportFailure.value = errMsg(e);
  } finally {
    if (version === requestVersion && exportController === controller) {
      exporting.value = false;
      exportController = null;
    }
  }
}

function approvalInput() {
  return {
    store_ids: [...resultStoreIds.value],
    export_store_id: exportStoreId.value,
    shipper: result.value?.shipper ?? shipper.value.trim(),
    warehouse_ids: [...(result.value?.warehouse_ids ?? [])],
    items: exportRows.value
  };
}

/** 表格一行:一个 SKU,或组合品下面的一个子件(紧跟在组合品后面,缩进显示) */
interface Row {
  key: string;
  item?: PlannerItem;
  part?: StockItem["parts"][number];
  excluded?: boolean;
  selected?: boolean;
}

const tableRows = computed<Row[]>(() =>
  sortedItems.value
    .slice((resultPage.value - 1) * pageSize, resultPage.value * pageSize)
    .flatMap(item => [
      { key: item.sku, item, excluded: item.excluded, selected: item.selected },
      ...(showInventory.value && !collapsedPartSkus.value.has(item.sku)
        ? item.parts.map(part => ({
            key: `${item.sku}/${part.sku}`,
            part,
            excluded: item.excluded,
            selected: item.selected
          }))
        : [])
    ])
);

const shortCount = computed(() => allItems.value.filter(i => i.short).length);
const hasPlan = computed(
  () => !plannerMode.value && allItems.value.some(i => i.planned !== null)
);
const unknownSkus = computed(() =>
  allItems.value.filter(i => !i.known).map(i => i.sku)
);
const exceptionNotice = computed(() =>
  exceptionSyncNotice(result.value?.exception_sync)
);
function formatStockTime(value?: string | null) {
  if (!value) return "";
  // Old stock snapshots stored local UTC+8 times without an offset.
  const normalized = value.replace(" ", "T");
  const date = new Date(
    /(?:Z|[+-]\d{2}:\d{2})$/i.test(normalized)
      ? normalized
      : `${normalized}+08:00`
  );
  return Number.isFinite(date.getTime())
    ? date.toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })
    : "时间未知";
}
const exceptionSyncTime = computed(() =>
  formatStockTime(result.value?.exception_sync?.synced_at)
);
const collectionTime = computed(() =>
  formatStockTime(result.value?.queried_at)
);
/** 全表都是同一个仓:仓库写进灰字,不单占一列 */
const uniformWarehouse = computed(() => {
  const names = new Set(allItems.value.map(i => i.warehouse));
  return names.size === 1 ? [...names][0] : "";
});
const resultWarehouseNames = computed(() => {
  const ids = result.value?.warehouse_ids;
  return ids?.length
    ? ids
        .map(
          id =>
            meta.value?.warehouses.find(w => Number(w.wid) === id)?.name ||
            String(id)
        )
        .join("、")
    : uniformWarehouse.value;
});

/** 例:「10 个 SKU · 店铺 DEMO-EFAB-UK · 发货人 演示人员001 · 全部查演示业务组07 · 用时 15 秒」 */
const resultSubtitle = computed(() => {
  const r = result.value;
  if (!r || running.value) return "";
  const parts: string[] = [];
  if (r.store)
    parts.push(
      r.stores && r.stores.length > 1
        ? `合并 ${r.stores.length} 个店铺：${r.store}`
        : `店铺 ${r.store}`
    );
  if (r.shipper) parts.push(`发货人 ${r.shipper}`);
  if (resultWarehouseNames.value)
    parts.push(`查询仓库 ${resultWarehouseNames.value}`);
  if (r.seconds !== null && r.seconds !== undefined)
    parts.push(`用时 ${Math.round(r.seconds)} 秒`);
  return parts.join(" · ");
});

function day(iso: string): string {
  const m = /^\d{4}-(\d{2})-(\d{2})/.exec(iso || "");
  return m ? `${Number(m[1])}/${Number(m[2])}` : "";
}

/** 在途后面那串明细,和审批评论同样的说法和顺序(离能发货的远近) */
function breakdownText(d: StockBreakdown | null, unit = ""): string {
  if (!d) return "";
  const parts: string[] = [];
  if (d.signed) {
    const when = day(d.signed_at);
    parts.push(
      `已签收未入库 ${d.signed}${unit}${when ? `（${when} 签收）` : ""}`
    );
  }
  const rest: [string, number][] = [
    ["已发货未签收", d.shipping],
    ["已发货物流不明", d.unknown],
    ["已下单未发货", d.not_shipped],
    ["未找到采购单", d.other]
  ];
  for (const [label, n] of rest) if (n) parts.push(`${label} ${n}${unit}`);
  return parts.join("；");
}

/** 这一行的快递单；组合品子件各挂各的，已组装整套的采购单挂主行。 */
function shipmentsOf(row: Row): StockShipment[] {
  const detail = row.item ? row.item.breakdown : row.part?.breakdown;
  return detail?.shipments ?? [];
}

/** 新引擎返回组合品合计；旧回包未拆物流时不把未知签收量当成零。 */
function availableSigned(row: Row): number | null {
  const stock = row.item ?? row.part;
  if (!stock) return null;
  return stockAvailableSigned(stock);
}

function signedQuantity(row: Row): number | null {
  const stock = row.item ?? row.part;
  return stock ? stockSignedQuantity(stock) : null;
}

function partExceptions(item: StockItem) {
  const records = [
    ...(item.parts_exceptions ?? []),
    ...item.parts.flatMap(part => part.exceptions ?? [])
  ];
  return uniqueExceptionRecords(records);
}

function exceptionsOf(row: Row) {
  return row.item
    ? [...(row.item.exceptions ?? []), ...partExceptions(row.item)]
    : (row.part?.exceptions ?? []);
}

function exceptionLabels(row: Row) {
  const records = (row.item ?? row.part)?.exceptions ?? [];
  const summary = exceptionSummary(records);
  const unit = row.item?.combo ? "套" : "件";
  return {
    confirmed: exceptionQuantityLabel(records, unit),
    review: summary.review,
    description: exceptionReviewDescription(records)
  };
}

/** 异常和快递共用展开行；切换结果时清空，草稿恢复时保留。 */
const openKeys = ref<string[]>([]);

function toggleShipments(row: Row) {
  openKeys.value = openKeys.value.includes(row.key)
    ? openKeys.value.filter(k => k !== row.key)
    : [...openKeys.value, row.key];
}

function toggleParts(item: StockItem) {
  if (collapsedPartSkus.value.has(item.sku))
    collapsedPartSkus.value.delete(item.sku);
  else {
    collapsedPartSkus.value.add(item.sku);
    openKeys.value = openKeys.value.filter(
      key => !item.parts.some(part => key === `${item.sku}/${part.sku}`)
    );
  }
}

function rowClass({ row }: { row: Row }) {
  return [
    row.part ? "is-part" : "",
    row.excluded ? "is-excluded" : "",
    row.selected && !row.excluded ? "is-selected" : "",
    !plannerMode.value && row.item?.short ? "is-short" : ""
  ]
    .filter(Boolean)
    .join(" ");
}

function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

function downloadFile(encoded: string, name: string) {
  const bin = atob(encoded);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  saveBlob(
    new Blob([bytes], {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    }),
    name
  );
}
function downloadPlan() {
  const r = result.value;
  if (r?.file_b64)
    downloadFile(r.file_b64, r.file_name || "发货计划表_已查库存.xlsx");
}

async function exportQuantities() {
  if (
    !result.value ||
    running.value ||
    quantityExporting.value ||
    !sortedItems.value.length
  )
    return;
  const rows = quantityExportRows(
    sortedItems.value,
    breakdownText,
    hasPurchasePlans.value
  );
  if (rows.length > 50_000) {
    ElMessage.warning("包含子件超过 50,000 行，请缩小筛选范围后导出。");
    return;
  }
  const version = requestVersion;
  const controller = new AbortController();
  quantityExportController = controller;
  quantityExporting.value = true;
  exportFailure.value = "";
  try {
    const response = await exportStockQuantities(
      {
        query_scope: [
          result.value.store || "公共库存",
          resultWarehouseNames.value
        ]
          .filter(Boolean)
          .join(" · "),
        queried_at: collectionTime.value,
        include_purchase_plans: hasPurchasePlans.value,
        rows
      },
      controller.signal
    );
    if (version !== requestVersion || controller.signal.aborted) return;
    downloadFile(response.file_b64, response.file_name);
  } catch (error) {
    if (version !== requestVersion || controller.signal.aborted) return;
    exportFailure.value = errMsg(error);
  } finally {
    if (quantityExportController === controller) {
      quantityExporting.value = false;
      quantityExportController = null;
    }
  }
}

// ---------- 当前账号的浏览器工作草稿 ----------
function draftSnapshot(): StockDraft {
  return {
    version: 1,
    savedAt: Date.now(),
    mode: mode.value,
    resultMode: resultMode.value,
    storeIds: storeIds.value,
    shipper: shipper.value,
    warehouseIds: warehouseIds.value,
    includePurchasePlans: includePurchasePlans.value,
    pasted: pasted.value,
    result: result.value,
    planned: planned.value,
    selectedSkus: [...selectedSkus.value],
    excludedSkus: [...excludedSkus.value],
    weights: weights.value,
    volumeDivisor: volumeDivisor.value ?? null,
    resultView: resultView.value,
    filters: filters.value,
    sort: sort.value,
    resultPage: resultPage.value,
    exportStoreId: exportStoreId.value ?? null,
    resultStoreIds: resultStoreIds.value,
    openKeys: openKeys.value,
    collapsedPartSkus: [...collapsedPartSkus.value],
    weightAttempts: [...weightAttempts]
  };
}

async function saveWork() {
  if (!draftReady || draftBusy.value || disposed || !draftOwner) return;
  const owner = draftOwner;
  const version = ++saveVersion;
  draftSaving.value = true;
  try {
    // writeDraft 在入队时取快照，不等异步写入开始才读取响应式状态。
    await writeDraft(owner, draftSnapshot());
    if (disposed || owner !== draftOwner || version !== saveVersion) return;
    draftSaved.value = true;
    draftFailure.value = "";
  } catch {
    if (disposed || owner !== draftOwner || version !== saveVersion) return;
    draftSaved.value = false;
    draftFailure.value =
      "浏览器存储不可用或空间不足，当前工作尚未保存。请释放空间后重试保存。";
  } finally {
    if (owner === draftOwner && version === saveVersion)
      draftSaving.value = false;
  }
}

let saveScheduled = false;
function scheduleSave() {
  if (!draftReady || draftBusy.value || saveScheduled || disposed) return;
  saveScheduled = true;
  queueMicrotask(() => {
    saveScheduled = false;
    void saveWork();
  });
}
// 结果只做浅监听；不在每次填数量时遍历最多 10,000 行的完整物流结果。
watch(result, scheduleSave, { flush: "post" });
watch(
  [
    mode,
    storeIds,
    shipper,
    warehouseIds,
    includePurchasePlans,
    pasted,
    planned,
    selectedSkus,
    excludedSkus,
    weights,
    volumeDivisor,
    resultView,
    filters,
    sort,
    resultPage,
    exportStoreId,
    resultStoreIds,
    openKeys,
    collapsedPartSkus,
    weightsRunning
  ],
  scheduleSave,
  { deep: true, flush: "post" }
);

function interruptWork() {
  queryController?.abort();
  queryController = null;
  running.value = false;
  stopTicker();
  clearResult();
}

function applyDraft(draft: StockDraft) {
  mode.value = draft.mode;
  resultMode.value = draft.resultMode;
  storeIds.value = draft.storeIds;
  shipper.value = draft.shipper;
  warehouseIds.value = draft.warehouseIds;
  includePurchasePlans.value = draft.includePurchasePlans ?? false;
  pasted.value = draft.pasted;
  result.value = draft.result;
  planned.value = draft.planned;
  selectedSkus.value = new Set(draft.selectedSkus);
  excludedSkus.value = new Set(draft.excludedSkus);
  weights.value = draft.weights;
  volumeDivisor.value = draft.volumeDivisor ?? undefined;
  resultView.value = draft.resultView;
  filters.value = draft.filters;
  sort.value = draft.sort;
  resultPage.value = Math.min(
    draft.resultPage,
    Math.max(1, Math.ceil(sortedItems.value.length / pageSize))
  );
  exportStoreId.value = draft.exportStoreId ?? undefined;
  resultStoreIds.value = draft.resultStoreIds;
  openKeys.value = draft.openKeys;
  collapsedPartSkus.value = new Set(
    draft.collapsedPartSkus ??
      defaultCollapsedPartSkus(draft.result?.items ?? [])
  );
  weightAttempts = new Set(draft.weightAttempts);
  draftRestored.value = !!draft.result;
  draftSaved.value = true;
}

async function restoreWork() {
  const version = ++hydrationVersion;
  draftBusy.value = true;
  draftReady = false;
  draftOwner = "";
  saveVersion += 1;
  draftSaving.value = false;
  draftSaved.value = false;
  draftFailure.value = "";
  interruptWork();
  file.value = null;
  pasted.value = "";
  mode.value = "paste";
  storeIds.value = [];
  warehouseIds.value = [];
  includePurchasePlans.value = false;
  shipper.value = "";
  storesLoading.value = true;
  storesFailure.value = "";
  storeOptions.value = [];
  meta.value = null;
  try {
    const [identity, stores, metadata] = await Promise.allSettled([
      getCurrentUserInfo(),
      getStockStores(),
      getStockMeta()
    ]);
    if (disposed || version !== hydrationVersion) return;
    if (stores.status === "fulfilled") {
      storeOptions.value = stores.value.stores;
      shipper.value = stores.value.shipper;
      if (stores.value.stores.length === 1)
        storeIds.value = [stores.value.stores[0].id];
    } else storesFailure.value = errMsg(stores.reason);
    if (metadata.status === "fulfilled") meta.value = metadata.value;
    else failure.value = errMsg(metadata.reason);
    if (
      identity.status !== "fulfilled" ||
      !identity.value.success ||
      !identity.value.data.username
    ) {
      draftFailure.value = "未能确认当前账号，上次工作暂未恢复，请重试。";
      return;
    }
    draftOwner = identity.value.data.username;
    if (stores.status !== "fulfilled" || metadata.status !== "fulfilled") {
      draftFailure.value = "未能核对店铺和仓库权限，上次工作暂未恢复，请重试。";
      return;
    }
    const draft = await readDraft(draftOwner);
    if (disposed || version !== hydrationVersion) return;
    if (draft) {
      const allowedStores = new Set(
        storeOptions.value.map(option => option.id)
      );
      const allowedWarehouses = new Set(
        meta.value!.warehouses.map(warehouse => Number(warehouse.wid))
      );
      const uploadedResult = draft.result && draft.resultMode === "plan";
      const storesToCheck = uploadedResult
        ? []
        : [
            ...draft.storeIds,
            ...draft.resultStoreIds,
            ...(draft.result?.store_ids ?? [])
          ];
      const warehousesToCheck = uploadedResult
        ? []
        : [...draft.warehouseIds, ...(draft.result?.warehouse_ids ?? [])];
      if (
        storesToCheck.some(id => !allowedStores.has(id)) ||
        warehousesToCheck.some(id => !allowedWarehouses.has(id))
      ) {
        // 多店合并后的数量无法剥离某店；拒绝整份旧结果，不在本地重算。
        await removeDraft(draftOwner);
        if (disposed || version !== hydrationVersion) return;
        draftNotice.value = "上次查询的店铺或仓库权限已改变，请重新查询。";
      } else {
        // 上传表沿用登录态规则；隐藏的网页查询条件不扩大原表权限要求。
        draft.storeIds = draft.storeIds.filter(id => allowedStores.has(id));
        draft.warehouseIds = draft.warehouseIds.filter(id =>
          allowedWarehouses.has(id)
        );
        if (draft.exportStoreId && !allowedStores.has(draft.exportStoreId))
          draft.exportStoreId = null;
        applyDraft(draft);
      }
    }
    draftReady = true;
  } catch {
    if (disposed || version !== hydrationVersion) return;
    draftFailure.value =
      "浏览器未能读取上次工作，请重试；新查询完成后会尝试自动保存。";
    draftReady = !!draftOwner;
  } finally {
    // 恢复产生的 watch 必须在保护标记内跑完，避免清结果或自动重查毛重。
    await nextTick();
    if (!disposed && version === hydrationVersion) {
      storesLoading.value = false;
      draftBusy.value = false;
    }
  }
}

async function clearSavedWork() {
  if (draftBusy.value || !draftOwner) return;
  draftBusy.value = true;
  saveVersion += 1;
  interruptWork();
  const owner = draftOwner;
  try {
    await removeDraft(owner);
    if (disposed || owner !== draftOwner) return;
    draftSaved.value = false;
    draftSaving.value = false;
    draftFailure.value = "";
  } catch {
    if (disposed || owner !== draftOwner) return;
    draftFailure.value = "浏览器未能清除保存的工作，请重试。";
  } finally {
    await nextTick();
    if (!disposed && owner === draftOwner) draftBusy.value = false;
  }
}

function retryDraft() {
  if (!draftReady || !result.value) void restoreWork();
  else void saveWork();
}
function onAccountStorage(event: StorageEvent) {
  if (event.key === null) void restoreWork();
  else if (event.key === userKey) {
    try {
      // 同账号的滑动续期也会写 user-info，不能打断正在进行的查询。
      if (
        JSON.parse(event.oldValue || "null")?.username !==
        JSON.parse(event.newValue || "null")?.username
      )
        void restoreWork();
    } catch {
      void restoreWork();
    }
  }
}
watch(
  () => userStore.username,
  () => void restoreWork(),
  { flush: "sync" }
);

onMounted(() => {
  window.addEventListener("pagehide", saveWork);
  window.addEventListener("storage", onAccountStorage);
  document.addEventListener("visibilitychange", updateElapsed);
  void restoreWork();
});

onBeforeUnmount(() => {
  void saveWork();
  disposed = true;
  hydrationVersion += 1;
  window.removeEventListener("pagehide", saveWork);
  window.removeEventListener("storage", onAccountStorage);
  document.removeEventListener("visibilitychange", updateElapsed);
  requestVersion += 1;
  queryController?.abort();
  weightsController?.abort();
  exportController?.abort();
  quantityExportController?.abort();
  stopTicker();
});
</script>

<template>
  <div class="stock-check">
    <PageHeader
      class="sc-page-header"
      icon="ri/box-3-line"
      title="批量库存查询"
    >
      <div class="sc-draft-actions">
        <span role="status" class="sc-help">
          {{
            draftBusy
              ? "正在恢复上次工作…"
              : running
                ? "本次结果尚未返回"
                : draftFailure
                  ? "尚未保存"
                  : draftSaving
                    ? "正在保存…"
                    : draftSaved
                      ? "已自动保存到此浏览器"
                      : ""
          }}
        </span>
        <el-button
          v-if="result || draftSaved"
          class="studio-ghost"
          :disabled="draftBusy || running"
          @click="clearSavedWork"
          >清除本次查询</el-button
        >
      </div>
    </PageHeader>
    <span
      class="sc-feedback-live"
      role="status"
      aria-live="polite"
      aria-atomic="true"
      >{{ queryAnnouncement }}</span
    >

    <div class="sc-body">
      <NoticeBar v-if="draftFailure" tone="warning" :title="draftFailure">
        <template #actions>
          <el-button
            class="studio-ghost"
            :disabled="draftBusy"
            @click="retryDraft"
          >
            {{ result ? "重试保存" : "重试恢复" }}
          </el-button>
        </template>
      </NoticeBar>
      <NoticeBar v-if="draftNotice" tone="warning" :title="draftNotice" />
      <SectionCard class="sc-query-card" title="查询条件" :inert="draftBusy">
        <template #extra>
          <el-popover placement="bottom-end" trigger="click" :width="420">
            <template #reference>
              <button
                type="button"
                class="sc-text-btn"
                aria-label="查看库存查询口径说明"
              >
                口径说明
              </button>
            </template>
            <div class="sc-query-rules">
              <p>
                所选店铺库存相加，公共库存只算一次；不选店铺时只查公共库存。
              </p>
              <p>
                按店铺查询先选有量 SKU，再实时核查数量。贴 SKU
                每行取第一列，计划数量在结果里填写。
              </p>
              <p>
                {{
                  meta?.rule ||
                  "仓库留空时按 SKU 和发货人规则查询；明确选择覆盖自动规则。"
                }}
              </p>
              <p>
                组合品按套，子件按件。组合现货仅含已组装成品，齐货待加工、加工中和未齐货按本款采购/加工归属分别展示，不用其他款或单品采购凑套。异常仅标注，不扣库存或计划数量。
              </p>
              <p>勾选、数量和排除在筛选与翻页时保留。上传计划表按原表核对。</p>
              <p>
                开启“包含待采购计划”后，单独展示待采购计划量，整店也包含只有计划量的
                SKU；计划量不计入可用合计或自动填量。
              </p>
            </div>
          </el-popover>
          <SegmentedControl
            v-model="mode"
            :options="
              modeOptions.map(option => ({
                ...option,
                disabled: running || draftBusy
              }))
            "
            aria-label="查询方式"
          />
        </template>

        <Transition name="motion-swap" mode="out-in">
          <div v-if="mode === 'plan'" key="plan">
            <div
              :class="[
                'sc-drop',
                {
                  'is-over': dragging,
                  'has-file': !!file,
                  'is-disabled': running
                }
              ]"
              :role="file ? undefined : 'button'"
              :tabindex="file || running ? -1 : 0"
              :aria-label="file ? undefined : '选择发货计划表'"
              @click="onDropClick"
              @keydown.enter="onDropKey"
              @keydown.space="onDropKey"
              @dragover.prevent="dragging = true"
              @dragleave.prevent="dragging = false"
              @drop.prevent="onDrop"
            >
              <span class="sc-drop-icon" aria-hidden="true">
                <IconifyIconOffline
                  :icon="file ? 'ph/file' : 'ph/upload-simple'"
                />
              </span>
              <span v-if="file" class="sc-drop-text">
                <span class="sc-drop-main sc-drop-file" :title="file.name">{{
                  file.name
                }}</span>
                <span class="sc-drop-sub">{{ fileSize }}</span>
              </span>
              <span v-else class="sc-drop-text">
                <span class="sc-drop-main"
                  >把发货计划表拖到这里，或<b>选择文件</b></span
                >
                <span class="sc-drop-sub"
                  >.xls / .xlsx，和提审批用的是同一张</span
                >
              </span>
              <span v-if="file" class="sc-drop-actions">
                <button
                  type="button"
                  class="sc-text-btn"
                  :disabled="running"
                  @click.stop="pick"
                >
                  <IconifyIconOffline icon="ph/arrow-clockwise" />换一个
                </button>
                <button
                  type="button"
                  class="sc-text-btn"
                  title="清除"
                  aria-label="清除文件"
                  :disabled="running"
                  @click.stop="file = null"
                >
                  <IconifyIconOffline icon="ph/x" />
                </button>
              </span>
            </div>
            <input
              ref="fileInput"
              type="file"
              accept=".xlsx,.xls"
              hidden
              @change="pickFile"
            />
          </div>

          <div v-else key="planner" class="sc-form">
            <label class="sc-field">
              <span class="sc-label"
                >店铺<em v-if="mode === 'paste'">选填</em></span
              >
              <el-select
                v-model="storeIds"
                multiple
                filterable
                clearable
                aria-label="查询店铺，可多选"
                :placeholder="
                  mode === 'paste'
                    ? '选择店铺；留空只查公共库存'
                    : '选择店铺，可多选'
                "
                :loading="storesLoading"
                :disabled="running || storesLoading"
              >
                <template v-if="storeOptions.length > 20">
                  <el-option-group
                    v-for="group in storeGroups"
                    :key="group.label"
                    :label="`${group.label}（${group.options.length}）`"
                  >
                    <el-option
                      v-for="s in group.options"
                      :key="s.id"
                      :label="s.name"
                      :value="s.id"
                    />
                  </el-option-group>
                </template>
                <template v-else>
                  <el-option
                    v-for="s in storeOptions"
                    :key="s.id"
                    :label="s.name"
                    :value="s.id"
                  />
                </template>
              </el-select>
            </label>
            <label class="sc-field">
              <span class="sc-label">查询仓库<em>可多选</em></span>
              <el-select
                v-model="warehouseIds"
                multiple
                clearable
                :disabled="running"
                aria-label="查询仓库，可多选"
                placeholder="留空按 SKU、发货人自动选仓"
              >
                <el-option
                  v-for="w in meta?.warehouses || []"
                  :key="w.wid"
                  :label="w.name"
                  :value="Number(w.wid)"
                />
              </el-select>
            </label>
            <label class="sc-field">
              <span class="sc-label">发货人</span>
              <el-input
                v-model="shipper"
                :maxlength="80"
                :disabled="running"
                placeholder="填写计划表里的发货人"
              />
            </label>
            <div
              v-if="
                storesFailure ||
                (mode === 'store' && meta && !meta.store_query_enabled) ||
                (storeIds.length > 1 &&
                  meta &&
                  !meta.multi_store_query_enabled) ||
                (mode === 'store' && !storesLoading && !storeOptions.length)
              "
              class="sc-field-wide"
            >
              <NoticeBar
                v-if="storesFailure"
                tone="warning"
                :title="storesFailure"
              >
                <template #actions>
                  <el-button
                    class="studio-ghost"
                    :disabled="running || storesLoading"
                    :loading="storesLoading"
                    @click="loadStores"
                    >重试加载店铺</el-button
                  >
                </template>
              </NoticeBar>
              <NoticeBar
                v-else-if="
                  mode === 'store' && meta && !meta.store_query_enabled
                "
                tone="warning"
                title="整店查询需要更新库存查询服务，请联系数字化部。"
              />
              <NoticeBar
                v-else-if="
                  storeIds.length > 1 && meta && !meta.multi_store_query_enabled
                "
                tone="warning"
                title="多店铺查询服务尚未更新，请联系数字化部。"
              />
              <NoticeBar
                v-else-if="
                  mode === 'store' && !storesLoading && !storeOptions.length
                "
                tone="info"
                title="尚未分配可查询的店铺，请联系管理员配置店铺权限。"
              />
            </div>
            <div
              v-if="mode === 'paste'"
              class="sc-paste-workspace sc-field-wide"
            >
              <div class="sc-paste-editor">
                <div class="sc-paste-label">
                  <label class="sc-label" for="sc-skus">SKU 列表</label>
                  <button
                    type="button"
                    class="sc-text-btn"
                    :disabled="!canTidyPasted"
                    title="移除空行、重复及无效项，保留已识别 SKU 的顺序"
                    @click="tidyPasted"
                  >
                    整理列表
                  </button>
                </div>
                <textarea
                  id="sc-skus"
                  v-model="pasted"
                  class="sc-paste-input"
                  wrap="off"
                  spellcheck="false"
                  aria-describedby="sc-skus-help sc-skus-note"
                  :aria-invalid="tooMany"
                  :disabled="running"
                  :placeholder="'PHY26L0036\nPHY26L0186\nTJ26B20114'"
                />
                <p id="sc-skus-help" class="sc-help">
                  每行一个；直接粘贴 Excel 时，只取第一列
                </p>
              </div>
              <div class="sc-paste-summary">
                <div
                  id="sc-skus-note"
                  :class="['sc-paste-status', { 'is-bad': tooMany }]"
                  aria-live="polite"
                  aria-atomic="true"
                >
                  <div class="sc-paste-count">
                    <strong>{{ parsed.lines.length }}</strong>
                    <span>个有效 SKU</span>
                  </div>
                  <p class="sc-note">{{ pasteNote }}</p>
                </div>
                <div
                  v-if="pastePreview.length"
                  class="sc-paste-preview"
                  aria-label="已识别 SKU 预览"
                >
                  <span v-for="line in pastePreview" :key="line.sku">{{
                    line.sku
                  }}</span>
                  <span
                    v-if="parsed.lines.length > pastePreview.length"
                    class="sc-paste-more"
                    >另 {{ parsed.lines.length - pastePreview.length }} 个</span
                  >
                </div>
                <p v-else class="sc-paste-empty">
                  <IconifyIconOffline icon="ph/copy" aria-hidden="true" />
                  将商品 SKU 粘贴到左侧
                </p>
                <details
                  v-if="parsed.ignoredRows.length"
                  class="sc-paste-ignored"
                >
                  <summary>
                    查看忽略的 {{ parsed.ignoredRows.length }} 行
                  </summary>
                  <ul>
                    <li v-for="row in parsed.ignoredRows" :key="row.line">
                      <span>第 {{ row.line }} 行</span>
                      <span class="sc-paste-original">{{ row.text }}</span>
                      <span>{{ row.reason }}</span>
                    </li>
                  </ul>
                </details>
              </div>
            </div>
          </div>
        </Transition>
        <div class="sc-query-footer">
          <div class="sc-query-option">
            <el-switch
              v-model="includePurchasePlans"
              :disabled="running || draftBusy"
              aria-label="包含待采购计划"
              active-text="包含待采购计划"
            />
            <span class="sc-help">
              {{
                purchasePlanSettingChanged
                  ? "设置已变更，重新查询后生效"
                  : includePurchasePlans
                    ? "单列展示，不计入可用合计"
                    : "按需查看尚待采购的数量"
              }}
            </span>
          </div>
          <div class="sc-query-submit">
            <span class="sc-help">
              <template v-if="mode === 'plan'">{{
                file ? "按表内店铺与发货人核对" : "先选择发货计划表"
              }}</template>
              <template v-else-if="mode === 'store'">{{
                storeIds.length
                  ? `已选 ${storeIds.length} 个店铺＋公共库存`
                  : "先选择查询店铺"
              }}</template>
              <template v-else
                >{{ parsed.lines.length }} 个 SKU ·
                {{
                  storeIds.length ? "所选店铺＋公共库存" : "公共库存"
                }}</template
              >
            </span>
            <el-button
              class="studio-primary"
              :disabled="!canRun"
              :loading="running"
              @click="run"
            >
              <template v-if="!running" #icon
                ><IconifyIconOffline icon="ph/magnifying-glass"
              /></template>
              {{ running ? `正在查 ${clock}` : "查库存" }}
            </el-button>
          </div>
        </div>
      </SectionCard>

      <SectionCard
        class="sc-result-card"
        variant="strong"
        :subtitle="resultSubtitle"
        flush
      >
        <template #title>
          <span>库存结果</span>
          <span v-if="result && !running" class="sc-result-total"
            >{{ allItems.length }} 个 SKU</span
          >
          <StatusBadge v-if="hasPurchasePlans && !running" tone="neutral"
            >含待采购计划</StatusBadge
          >
          <StatusBadge
            v-if="result && !running && hasPlan && shortCount"
            tone="danger"
            class="sc-title-badge"
            >可用不够 {{ shortCount }} 个</StatusBadge
          >
        </template>
        <template v-if="result && !running && !draftBusy && !failure" #extra>
          <span class="sc-help sc-quantity-export-scope"
            >当前筛选 {{ sortedItems.length }} 个 SKU · 全部页</span
          >
          <el-tooltip
            :trigger="['hover', 'focus']"
            :trigger-keys="[]"
            :content="`导出当前筛选的 ${sortedItems.length} 个主 SKU（全部页）及组合子件，沿用当前排序；无需勾选或填写计划数量，已排除项也会保留。`"
            :popper-style="{
              maxWidth: '440px',
              fontSize: 'var(--text-reading)'
            }"
          >
            <el-button
              class="studio-ghost"
              :loading="quantityExporting"
              :disabled="!sortedItems.length"
              @click="exportQuantities"
            >
              <IconifyIconOffline icon="ph/download-simple" />
              导出库存数量
            </el-button>
          </el-tooltip>
        </template>

        <div v-if="draftBusy" class="sc-state">
          <EmptyState size="compact" icon="ph/tray" title="正在恢复上次工作…" />
        </div>
        <QueryWaiting
          v-else-if="running && queryScope"
          :elapsed="elapsed"
          :scope="queryScope"
          :previous-seconds="previousQuerySeconds"
        />
        <QueryFeedback
          v-else-if="failure"
          :feedback="failureFeedback"
          :scope="queryScope"
          :can-retry="canRun"
          @retry="run"
        />
        <div v-else-if="!result" class="sc-state">
          <EmptyState
            size="compact"
            icon="ph/tray"
            title="还没查"
            description="贴入 SKU 后查库存，也可按店铺查询或上传发货计划表"
          />
        </div>
        <template v-else>
          <div v-if="result.note || unknownSkus.length" class="sc-notice">
            <NoticeBar
              tone="warning"
              :title="result.note || '所查仓库缺少库存记录'"
            >
              <template v-if="unknownSkus.length">
                以下 SKU 或组合品所需子件在本次查询仓库内未找到完整库存记录，按
                0 显示；请核对查询仓库和 SKU：{{ unknownSkus.join("、") }}
              </template>
            </NoticeBar>
          </div>
          <div class="sc-exception-sync">
            <div class="sc-result-timestamps">
              <span v-if="result.queried_at">
                库存采集 {{ collectionTime }}
              </span>
              <el-popover placement="bottom-start" trigger="click" :width="360">
                <template #reference
                  ><button
                    type="button"
                    class="sc-text-btn"
                    aria-label="查看数据同步时间"
                  >
                    数据时间<IconifyIconOffline icon="ph/caret-down" /></button
                ></template>
                <div class="sc-source-times">
                  <div>
                    <span>库存实时核查</span
                    ><strong>{{ collectionTime || "时间未知" }}</strong>
                  </div>
                  <div>
                    <span>异常表同步</span
                    ><strong>{{ exceptionSyncTime || "尚无同步记录" }}</strong>
                  </div>
                  <div v-if="hasPurchasePlans">
                    <span>采购计划同步</span
                    ><strong>{{ purchasePlanSyncTime }}</strong>
                  </div>
                  <p v-if="hasPurchasePlans">
                    采购计划读取定时同步的数据，库存数量实时核查。
                  </p>
                </div>
              </el-popover>
              <span v-if="draftRestored">已恢复上次查询 · 库存未重新查询</span>
              <span v-if="missingInventorySources"
                >部分商品未保存库存归属，重新查询后可查看各店与公共量。</span
              >
              <span v-if="!result.exception_sync"
                >本次未核对异常表，请重新查询后查看异常标注。</span
              >
              <span
                v-if="
                  result.processing_reservations &&
                  result.processing_reservations.status !== 'ready'
                "
              >
                {{
                  result.processing_reservations.status === "unavailable"
                    ? "加工预留暂未核实，有在途商品请手动填量。"
                    : "加工预留仅标注已查到的关联；历史预留可能不完整。"
                }}
              </span>
            </div>
            <NoticeBar
              v-if="exceptionNotice && result.exception_sync"
              tone="warning"
              :title="exceptionNotice"
            >
              <span v-if="exceptionSyncTime"
                >上次同步：{{ exceptionSyncTime }}</span
              >
            </NoticeBar>
            <NoticeBar
              v-if="purchasePlanNotice"
              tone="warning"
              :title="purchasePlanNotice"
            >
              上次同步：{{ purchasePlanSyncTime }}
            </NoticeBar>
          </div>

          <div
            v-if="plannerMode && selectedSkus.size"
            class="sc-selection-strip"
            :class="{ 'is-selecting': selectedSkus.size }"
          >
            <Transition name="motion-swap" mode="out-in">
              <SelectionBar
                v-if="selectedSkus.size"
                key="selected"
                :count="shipment.selectedSkus"
                unit="个 SKU"
                @clear="clearSelection"
              >
                <span class="sc-help"
                  >当前筛选已选 {{ filteredSelected.length }} 个<template
                    v-if="shipment.selectedSkus > filteredSelected.length"
                  >
                    · 另有
                    {{ shipment.selectedSkus - filteredSelected.length }}
                    个在筛选外</template
                  ></span
                >
                <el-button
                  class="studio-ghost"
                  size="small"
                  :loading="weightsRunning"
                  :disabled="exporting"
                  @click="lookupWeights"
                  >重查已选毛重和尺寸</el-button
                >
              </SelectionBar>
            </Transition>
          </div>
          <div class="sc-toolbar">
            <SegmentedControl
              v-model="resultView"
              :options="resultViews"
              aria-label="结果列视图"
            />
            <el-input
              v-model="filters.keyword"
              class="sc-search"
              clearable
              placeholder="筛选 SKU / 产品中文名"
              aria-label="筛选 SKU 或产品中文名"
            >
              <template #prefix
                ><IconifyIconOffline icon="ph/magnifying-glass"
              /></template>
            </el-input>
            <el-select
              v-if="resultStores.length > 1"
              v-model="filters.store"
              clearable
              placeholder="SKU 归属店铺"
              class="sc-filter"
              aria-label="筛选 SKU 归属店铺"
            >
              <el-option
                v-for="name in resultStores"
                :key="name"
                :label="name"
                :value="name"
              />
            </el-select>
            <el-select
              v-model="filters.productType"
              class="sc-filter"
              aria-label="筛选产品类型"
            >
              <el-option label="全部产品类型" value="all" />
              <el-option label="普通产品" value="normal" />
              <el-option label="组合产品" value="combo" />
            </el-select>
            <el-select
              v-model="filters.quantity"
              class="sc-filter"
              aria-label="筛选数量状态"
            >
              <el-option label="全部数量状态" value="all" />
              <el-option label="合计大于 0" value="available" />
              <el-option label="已填计划数量" value="planned" />
              <el-option
                v-if="hasPurchasePlans"
                label="有待采购计划"
                value="purchase_planned"
              />
              <el-option
                v-if="hasPurchasePlans"
                label="采购计划待核对"
                value="purchase_review"
              />
            </el-select>
            <button
              v-if="activeFilters"
              class="sc-text-btn"
              type="button"
              @click="clearFilters"
            >
              清空筛选
            </button>
            <el-button
              v-if="plannerMode && !selectedSkus.size"
              class="studio-ghost sc-weight-lookup"
              :loading="weightsRunning"
              :disabled="!sortedItems.length || exporting"
              @click="lookupWeights"
              >查毛重和尺寸</el-button
            >
            <div v-if="!plannerMode" class="sc-weight-tools">
              <label v-if="showFreight" class="sc-volume-divisor">
                <span>体积重系数</span>
                <el-input-number
                  :key="volumeDivisorInputRevision"
                  v-model="volumeDivisor"
                  :min="1"
                  :precision="0"
                  :controls="false"
                  aria-label="体积重系数"
                  placeholder="正整数"
                  @blur="commitVolumeDivisor"
                />
              </label>
              <el-button
                class="studio-ghost"
                :loading="weightsRunning"
                :disabled="!sortedItems.length || exporting"
                @click="lookupWeights"
              >
                查毛重和尺寸
              </el-button>
            </div>
          </div>
          <div
            v-if="
              activeFilters ||
              sort.field ||
              (weightsRunning && weightsProgress) ||
              (plannerMode && excludedSkus.size)
            "
            class="sc-result-context"
          >
            <span v-if="activeFilters" class="sc-results-count">
              筛选 <b class="sc-num">{{ sortedItems.length }}</b> /
              {{ allItems.length }} 个 SKU
            </span>
            <span v-if="filters.store && resultStoreIds.length > 1">
              仅筛选 SKU 归属，数量仍为查询店铺合计
            </span>
            <div
              v-if="plannerMode && (excludedSkus.size || filters.excludedOnly)"
              class="sc-exclusion-tools"
            >
              <StatusBadge tone="warning">
                已排除发货 {{ excludedSkus.size }} 个
              </StatusBadge>
              <button
                class="sc-text-btn"
                :class="{ 'is-active': filters.excludedOnly }"
                type="button"
                :aria-pressed="!!filters.excludedOnly"
                @click="filters.excludedOnly = !filters.excludedOnly"
              >
                {{ filters.excludedOnly ? "查看全部" : "仅看已排除" }}
              </button>
              <el-button
                v-if="excludedSkus.size"
                class="studio-ghost sc-restore-all"
                :disabled="exporting"
                title="保留计划数量，取消排除后需重新勾选发货"
                @click="restoreExcluded"
              >
                <IconifyIconOffline icon="ph/arrow-counter-clockwise" />
                取消全部排除
              </el-button>
              <span class="sc-help">取消排除后需重新勾选</span>
            </div>
            <span v-if="weightsRunning && weightsProgress" aria-live="polite">
              {{ weightsProgress }} 个 SKU 的毛重和尺寸
            </span>
            <span v-if="sort.field && sort.order" class="sc-sort-state">
              按{{ sortLabels[sort.field]
              }}{{ sort.order === "ascending" ? "升序" : "降序" }}
              <button class="sc-text-btn" type="button" @click="clearSort">
                清除排序
              </button>
            </span>
          </div>
          <div
            v-if="weightsFailure || exportFailure"
            class="sc-result-feedback"
            aria-live="polite"
          >
            <span v-if="weightsFailure" class="sc-error">{{
              weightsFailure
            }}</span>
            <span v-if="exportFailure" class="sc-error"
              >导出失败：{{ exportFailure }}</span
            >
          </div>
          <el-table
            ref="resultTable"
            :key="resultView"
            :default-sort="{ prop: sort.field, order: sort.order }"
            :max-height="640"
            scrollbar-always-on
            :data="tableRows"
            class="studio-table sc-table"
            row-key="key"
            :expand-row-keys="showInventory ? openKeys : []"
            :row-class-name="rowClass"
            @sort-change="changeSort"
          >
            <template #empty>
              <EmptyState
                size="compact"
                icon="ph/tray"
                title="没有符合筛选的 SKU"
                description="调整筛选条件后再查看。"
              />
            </template>
            <el-table-column
              v-if="plannerMode"
              label="选择 / 排除"
              width="132"
              class-name="sc-pick-column"
              fixed="left"
            >
              <template #header>
                <span class="sc-pick-cell">
                  <el-checkbox
                    :model-value="allFilteredSelected"
                    :indeterminate="filteredIndeterminate"
                    :disabled="!selectableItems.length || exporting"
                    aria-label="选择当前筛选全部页的 SKU"
                    @change="toggleFilteredSelection"
                  />
                  <span>发货选择</span>
                </span>
              </template>
              <template #default="{ row }">
                <span v-if="row.item" class="sc-pick-cell">
                  <el-checkbox
                    :model-value="row.item.selected"
                    :disabled="exporting || row.item.excluded"
                    :aria-label="`选择发货 ${row.item.sku}`"
                    @change="checked => setSelected(row.item.sku, checked)"
                  />
                  <el-button
                    class="studio-ghost sc-exclusion-action"
                    :class="{ 'is-undo': row.item.excluded }"
                    :disabled="exporting"
                    :aria-label="`${row.item.excluded ? '取消排除' : '排除'} ${row.item.sku}${row.item.excluded ? '，需重新勾选发货' : '，不参与发货表导出和重量汇总'}`"
                    :title="
                      row.item.excluded
                        ? '保留计划数量，取消排除后需重新勾选发货'
                        : '排除此 SKU，不参与发货表导出和重量汇总'
                    "
                    @click="toggleExcluded(row.item.sku)"
                  >
                    <IconifyIconOffline
                      :icon="
                        row.item.excluded
                          ? 'ph/arrow-counter-clockwise'
                          : 'ph/minus'
                      "
                    />
                    {{ row.item.excluded ? "取消排除" : "排除" }}
                  </el-button>
                </span>
              </template>
            </el-table-column>
            <el-table-column
              label="商品 / SKU"
              prop="sku"
              sortable="custom"
              :width="320"
              class-name="sc-sku-column"
              fixed="left"
            >
              <template #default="{ row }">
                <template v-if="row.item">
                  <div class="sc-product-cell">
                    <ProductThumbnail
                      :url="row.item.image_url"
                      :sku="row.item.sku"
                      :name="row.item.name"
                    />
                    <div class="sc-product-copy">
                      <span
                        class="sc-product-name"
                        :title="row.item.name || row.item.sku"
                        >{{ row.item.name || "未维护品名" }}</span
                      >
                      <span class="sc-sku-line">
                        <span class="sc-sku">{{ row.item.sku }}</span>
                        <StatusBadge v-if="row.item.excluded" tone="warning"
                          >已排除发货</StatusBadge
                        >
                        <StatusBadge
                          v-if="row.item.combo"
                          tone="neutral"
                          :dot="false"
                          >组合 · 按套</StatusBadge
                        >
                        <StatusBadge
                          v-if="
                            row.item.parts_has_exceptions ||
                            partExceptions(row.item).length
                          "
                          tone="warning"
                          :dot="false"
                          >子件有异常 · 按件</StatusBadge
                        >
                        <el-tooltip
                          v-if="result.stores && result.stores.length > 1"
                          :trigger="['hover', 'focus']"
                          :popper-style="{
                            maxWidth: 'calc(100vw - 24px)',
                            fontSize: 'var(--text-reading)',
                            lineHeight: 1.6
                          }"
                          :content="
                            row.item.stores?.join('、') || '未标注店铺归属'
                          "
                        >
                          <button
                            type="button"
                            class="sc-text-btn sc-store-scope"
                            :aria-label="`所属店铺：${row.item.stores?.join('、') || '未标注'}`"
                          >
                            {{ row.item.stores?.length || 0 }} 店
                          </button>
                        </el-tooltip>
                      </span>
                      <span v-if="row.item.listing_issue" class="sc-muted">
                        {{ row.item.listing_issue }}
                      </span>
                      <button
                        v-if="showInventory && row.item.parts.length"
                        type="button"
                        class="sc-parcel-btn sc-parts-toggle"
                        :aria-expanded="!collapsedPartSkus.has(row.item.sku)"
                        :aria-label="`${collapsedPartSkus.has(row.item.sku) ? '展开' : '收起'}${row.item.sku}的${row.item.parts.length}个子件`"
                        @click="toggleParts(row.item)"
                      >
                        <IconifyIconOffline
                          :icon="
                            collapsedPartSkus.has(row.item.sku)
                              ? 'ph/caret-right'
                              : 'ph/caret-down'
                          "
                        />{{
                          collapsedPartSkus.has(row.item.sku) ? "展开" : "收起"
                        }}子件
                        {{ row.item.parts.length }}
                      </button>
                    </div>
                  </div>
                </template>
                <template v-else>
                  <span class="sc-sku">{{ row.part.sku }}</span>
                  <span class="sc-muted">每套 {{ row.part.per_set }} 个</span>
                  <span v-if="row.excluded" class="sc-part-excluded"
                    >随主 SKU 排除</span
                  >
                </template>
              </template>
            </el-table-column>
            <el-table-column
              v-if="showInventory && !uniformWarehouse"
              label="仓库"
              min-width="110"
            >
              <template #default="{ row }">
                <span v-if="row.item">{{ row.item.warehouse }}</span>
              </template>
            </el-table-column>
            <el-table-column
              v-if="plannerMode || hasPlan"
              label="计划发货数量"
              prop="planned"
              sortable="custom"
              align="right"
              :width="plannerMode ? 220 : 136"
              class-name="sc-planned-column"
            >
              <template #header>
                <span class="sc-plan-head">
                  <span class="sc-plan-head-row">
                    <span>计划发货数量</span>
                    <el-tooltip
                      v-if="plannerMode"
                      :trigger="['hover', 'focus']"
                      :popper-style="{
                        maxWidth: 'calc(100vw - 24px)',
                        fontSize: 'var(--text-reading)',
                        lineHeight: 1.6
                      }"
                      :content="`填写当前筛选的 ${fillableCount} 个已选 SKU（所有页）；加工预留已核对时按扣预留后的参考量填，待核对或合计未知时保留原值；跳过已排除，其余覆盖已填数量。`"
                    >
                      <el-button
                        aria-label="按合计填充数量"
                        class="studio-ghost sc-fill-head"
                        :disabled="!canFill || exporting"
                        @click.stop="fillFromTotal"
                        @keydown.stop
                        >按合计填</el-button
                      >
                    </el-tooltip>
                  </span>
                </span>
              </template>
              <template #default="{ row }">
                <!-- 禁用切换或编辑失焦后重建，仅从页面计划状态读取；输入期间保留焦点。 -->
                <el-input-number
                  v-if="row.item && plannerMode"
                  :key="`${row.item.sku}:${exporting || row.item.excluded ? 'disabled' : 'editable'}:${planInputRevisions[row.item.sku] ?? 0}`"
                  :model-value="planned[row.item.sku] ?? null"
                  :min="0"
                  :max="10000000"
                  :precision="0"
                  :controls="false"
                  :disabled="exporting || row.item.excluded"
                  class="sc-planned-input"
                  :aria-label="`计划发货数量 ${row.item.sku}`"
                  placeholder="填写数量"
                  @blur="commitPlannedInput(row.item.sku, $event)"
                  @update:model-value="
                    quantity => setPlanned(row.item.sku, quantity)
                  "
                />
                <span
                  v-else-if="row.item && row.item.planned !== null"
                  class="sc-num"
                  >{{ row.item.planned }}</span
                >
              </template>
            </el-table-column>
            <el-table-column
              label="现货＋签收／齐货"
              prop="available_signed"
              sortable="custom"
              align="right"
              width="184"
              class-name="sc-total-column"
            >
              <template #default="{ row }">
                <span v-if="availableSigned(row) === null" class="sc-muted">{{
                  (row.item || row.part).combo_supply?.status === "review"
                    ? "待核对"
                    : "未查询"
                }}</span>
                <span v-else class="sc-num">{{ availableSigned(row) }}</span>
                <ProcessingReservation :stock="row.item || row.part" />
              </template>
            </el-table-column>
            <el-table-column
              v-if="showInventory"
              label="现货可用"
              prop="available"
              sortable="custom"
              align="right"
              width="130"
            >
              <template #default="{ row }">
                <div class="sc-available-source">
                  <span
                    v-if="row.item?.combo_supply?.finished_quantity === null"
                    class="sc-muted"
                    >待核对</span
                  >
                  <span v-else-if="row.item && !row.item.known" class="sc-muted"
                    >无记录</span
                  >
                  <span v-else class="sc-num">{{
                    (row.item || row.part).available
                  }}</span>
                  <InventorySources
                    v-if="(row.item || row.part).inventory_sources?.length"
                    :stock="row.item || row.part"
                  />
                </div>
              </template>
            </el-table-column>
            <el-table-column
              v-if="showInventory"
              label="锁定数量"
              align="right"
              width="140"
            >
              <template #default="{ row }">
                <span
                  v-if="(row.item || row.part).locked === undefined"
                  class="sc-muted"
                  >未查询</span
                >
                <span v-else class="sc-num">{{
                  (row.item || row.part).locked
                }}</span>
                <button
                  v-if="(row.item || row.part).locked > 0"
                  type="button"
                  class="sc-parcel-btn"
                  :aria-label="`查看 ${row.item?.sku || row.part.sku} 的锁定及发货单`"
                  :aria-expanded="openKeys.includes(row.key)"
                  @click="toggleShipments(row)"
                >
                  <IconifyIconOffline
                    :icon="
                      openKeys.includes(row.key)
                        ? 'ph/caret-down'
                        : 'ph/caret-right'
                    "
                  />
                  {{
                    (row.item || row.part).stock_lock?.details.length
                      ? "发货单明细"
                      : "占用待核对"
                  }}
                </button>
              </template>
            </el-table-column>
            <el-table-column
              v-if="showInventory"
              label="已签收／齐货待加工"
              prop="signed_quantity"
              sortable="custom"
              align="right"
              width="184"
            >
              <template #default="{ row }">
                <span v-if="signedQuantity(row) === null" class="sc-muted">{{
                  (row.item || row.part).combo_supply?.status === "review"
                    ? "待核对"
                    : "未查询"
                }}</span>
                <span v-else class="sc-num">{{ signedQuantity(row) }}</span>
                <div v-if="exceptionsOf(row).length" class="sc-exception-cell">
                  <div class="sc-exception-summary">
                    <span
                      v-if="exceptionLabels(row).confirmed"
                      class="sc-exception-quantity"
                    >
                      {{ exceptionLabels(row).confirmed }}
                    </span>
                    <el-tooltip
                      v-if="exceptionLabels(row).review"
                      :trigger="['hover', 'focus']"
                      :trigger-keys="[]"
                      :content="exceptionLabels(row).description"
                      :popper-style="{
                        maxWidth: 'calc(100vw - 24px)',
                        fontSize: 'var(--text-reading)',
                        lineHeight: 1.6
                      }"
                    >
                      <button
                        type="button"
                        class="sc-text-btn sc-exception-review"
                        :aria-label="`${row.item?.sku || row.part.sku} 待核对 ${exceptionLabels(row).review} 条：${exceptionLabels(row).description}`"
                        :aria-expanded="openKeys.includes(row.key)"
                        @click="toggleShipments(row)"
                      >
                        待核对 {{ exceptionLabels(row).review }} 条
                      </button>
                    </el-tooltip>
                  </div>
                  <button
                    type="button"
                    class="sc-parcel-btn"
                    :aria-expanded="openKeys.includes(row.key)"
                    :aria-label="`查看 ${row.item?.sku || row.part.sku} 的 ${exceptionsOf(row).length} 条异常记录`"
                    @click="toggleShipments(row)"
                  >
                    <IconifyIconOffline
                      :icon="
                        openKeys.includes(row.key)
                          ? 'ph/caret-down'
                          : 'ph/caret-right'
                      "
                    />
                    查看异常 {{ exceptionsOf(row).length }} 条
                  </button>
                </div>
              </template>
            </el-table-column>

            <el-table-column
              v-if="showFreight"
              label="单品毛重（g）"
              prop="weight_g"
              sortable="custom"
              align="right"
              width="135"
            >
              <template #default="{ row }">
                <span
                  v-if="row.item"
                  :class="
                    weights[row.item.sku]?.status === 'ok'
                      ? 'sc-num'
                      : 'sc-weight-status'
                  "
                  >{{ weightLabel(row.item.sku) }}</span
                >
              </template>
            </el-table-column>
            <el-table-column
              v-if="showFreight"
              label="采购包装尺寸（cm）"
              align="center"
            >
              <el-table-column
                v-for="column in dimensionColumns"
                :key="column.field"
                :label="column.label"
                :prop="column.field"
                sortable="custom"
                align="right"
                width="92"
              >
                <template #default="{ row }">
                  <span
                    v-if="row.item"
                    :class="
                      row.item[column.field] != null
                        ? 'sc-num'
                        : 'sc-weight-status'
                    "
                  >
                    {{ dimensionLabel(row.item.sku, column.field) }}
                  </span>
                </template>
              </el-table-column>
            </el-table-column>
            <el-table-column
              v-if="showFreight"
              label="体积重（kg）"
              prop="volume_weight_kg"
              sortable="custom"
              align="right"
              width="140"
            >
              <template #header>
                <span class="sc-formula-head"
                  >体积重（kg）
                  <el-tooltip
                    :trigger="['hover', 'focus']"
                    :popper-style="{
                      maxWidth: 'calc(100vw - 24px)',
                      fontSize: 'var(--text-reading)',
                      lineHeight: 1.6
                    }"
                    content="采购包装长 × 宽 × 高（cm）÷ 体积重系数；单位 kg"
                  >
                    <button
                      type="button"
                      class="sc-formula-help"
                      aria-label="体积重（kg）计算公式"
                      @click.stop
                      @keydown.stop
                    >
                      <span aria-hidden="true">?</span>
                    </button>
                  </el-tooltip>
                </span>
              </template>
              <template #default="{ row }">
                <span
                  v-if="row.item"
                  :class="
                    row.item.volume_weight_kg != null
                      ? 'sc-num'
                      : 'sc-weight-status'
                  "
                  >{{ freightWeightLabel(row.item, "volume_weight_kg") }}</span
                >
              </template>
            </el-table-column>
            <el-table-column
              v-if="showFreight"
              label="计费重（kg）"
              prop="chargeable_weight_kg"
              sortable="custom"
              align="right"
              width="140"
            >
              <template #header>
                <span class="sc-formula-head"
                  >计费重（kg）
                  <el-tooltip
                    :trigger="['hover', 'focus']"
                    :popper-style="{
                      maxWidth: 'calc(100vw - 24px)',
                      fontSize: 'var(--text-reading)',
                      lineHeight: 1.6
                    }"
                    content="取单品毛重（g）÷ 1000 与体积重（kg）的较大值"
                  >
                    <button
                      type="button"
                      class="sc-formula-help"
                      aria-label="计费重（kg）计算公式"
                      @click.stop
                      @keydown.stop
                    >
                      <span aria-hidden="true">?</span>
                    </button>
                  </el-tooltip>
                </span>
              </template>
              <template #default="{ row }">
                <span
                  v-if="row.item"
                  :class="
                    row.item.chargeable_weight_kg != null
                      ? 'sc-num'
                      : 'sc-weight-status'
                  "
                  >{{
                    freightWeightLabel(row.item, "chargeable_weight_kg")
                  }}</span
                >
              </template>
            </el-table-column>
            <el-table-column
              v-if="showInventory && hasPlan"
              label="够不够"
              width="96"
            >
              <template #default="{ row }">
                <template v-if="row.item">
                  <span v-if="row.item.planned === null" class="sc-muted"
                    >没填数量</span
                  >
                  <StatusBadge v-else-if="row.item.short" tone="danger"
                    >差 {{ row.item.planned - row.item.available }}</StatusBadge
                  >
                  <StatusBadge v-else tone="success">够</StatusBadge>
                </template>
              </template>
            </el-table-column>
            <el-table-column
              v-if="showInventory"
              label="待到货／加工"
              prop="transit"
              sortable="custom"
              align="right"
              width="96"
            >
              <template #default="{ row }">
                <span
                  v-if="row.item?.combo_supply?.status === 'review'"
                  class="sc-muted"
                  >待核对</span
                >
                <span v-else class="sc-num">{{
                  row.item ? row.item.transit : row.part.transit
                }}</span>
              </template>
            </el-table-column>
            <el-table-column
              v-if="showInventory && hasPurchasePlans"
              label="待采购计划量"
              prop="purchase_plan_quantity"
              sortable="custom"
              align="right"
              width="156"
            >
              <template #header>
                <span class="sc-formula-head"
                  >待采购计划量
                  <el-tooltip
                    :trigger="['hover', 'focus']"
                    :trigger-keys="[]"
                    content="有效待采购计划的数量；组合母品按套，子件按件。已转单或余额不明确时待核对，不计入可用合计和自动填量。"
                  >
                    <button
                      type="button"
                      class="sc-formula-help"
                      aria-label="待采购计划量口径"
                      @click.stop
                      @keydown.stop
                    >
                      ?
                    </button>
                  </el-tooltip>
                </span>
              </template>
              <template #default="{ row }">
                <span
                  v-if="purchasePlanQuantity(row.item || row.part) !== null"
                  class="sc-num"
                  >{{ purchasePlanQuantity(row.item || row.part) }}</span
                >
                <el-tooltip
                  v-else
                  :trigger="['hover', 'focus']"
                  :trigger-keys="[]"
                  :content="
                    (row.item || row.part).purchase_plan_note ||
                    '本次未取得可确认的采购计划数量'
                  "
                >
                  <button
                    type="button"
                    class="sc-text-btn sc-plan-status"
                    :class="{
                      'is-review':
                        (row.item || row.part).purchase_plan_status === 'review'
                    }"
                    :aria-label="`${(row.item || row.part).sku} 采购计划：${(row.item || row.part).purchase_plan_note || '未查询'}`"
                  >
                    <IconifyIconOffline
                      v-if="
                        (row.item || row.part).purchase_plan_status === 'review'
                      "
                      icon="ph/warning"
                      aria-hidden="true"
                    />
                    {{
                      (row.item || row.part).purchase_plan_status === "review"
                        ? "待核对"
                        : "未查询"
                    }}
                  </button>
                </el-tooltip>
              </template>
            </el-table-column>
            <el-table-column
              v-if="showInventory"
              label="在途明细"
              min-width="300"
            >
              <template #default="{ row }">
                <ComboSupply v-if="row.item?.combo_supply" :stock="row.item" />
                <span v-else-if="row.item && row.item.uneven" class="sc-muted"
                  >子件不齐，看下面各子件</span
                >
                <span
                  v-else-if="
                    row.item && row.item.transit && !row.item.breakdown
                  "
                  class="sc-muted"
                  >可用够，没拆</span
                >
                <span v-else class="sc-detail">
                  <span>{{
                    row.item
                      ? breakdownText(
                          row.item.breakdown,
                          row.item.combo ? " 套" : ""
                        )
                      : breakdownText(row.part.breakdown)
                  }}</span>
                  <button
                    v-if="shipmentsOf(row).length"
                    type="button"
                    class="sc-parcel-btn"
                    :aria-expanded="openKeys.includes(row.key)"
                    @click="toggleShipments(row)"
                  >
                    <IconifyIconOffline
                      :icon="
                        openKeys.includes(row.key)
                          ? 'ph/caret-down'
                          : 'ph/caret-right'
                      "
                    />快递 {{ shipmentsOf(row).length }} 单
                  </button>
                </span>
              </template>
            </el-table-column>
            <!-- 物流与异常共用受控展开行，展开列本身不显示。 -->
            <el-table-column
              v-if="showInventory"
              type="expand"
              width="1"
              class-name="sc-expand-col"
              label-class-name="sc-expand-col"
            >
              <template #default="{ row }">
                <div class="sc-shipments">
                  <StockLocks :stock="row.item || row.part" />
                  <ExceptionList
                    v-if="exceptionsOf(row).length"
                    :records="exceptionsOf(row)"
                    :sku="row.item?.sku || row.part.sku"
                    :combo="!!row.item?.combo"
                  />
                  <ShipmentList :shipments="shipmentsOf(row)" />
                </div>
              </template>
            </el-table-column>
          </el-table>
          <div v-if="sortedItems.length > pageSize" class="sc-pagination">
            <el-pagination
              v-model:current-page="resultPage"
              :page-size="pageSize"
              :total="sortedItems.length"
              layout="total, prev, pager, next"
              @current-change="openKeys = []"
            />
          </div>
        </template>
      </SectionCard>
      <aside
        v-if="result && !running && !draftBusy && !failure"
        class="sc-shipment-dock"
        :class="{
          'is-upload': !plannerMode,
          'is-idle': plannerMode && !selectedSkus.size
        }"
        aria-label="发货计划与导出"
      >
        <div v-if="plannerMode && !selectedSkus.size" class="sc-shipment-start">
          <IconifyIconOffline icon="ph/package" aria-hidden="true" />
          <div>
            <strong>制作发货计划</strong
            ><span>勾选要发货的商品，再填写数量</span>
          </div>
        </div>
        <div
          v-if="plannerMode && selectedSkus.size"
          class="sc-shipment-summary"
        >
          <MetricGrid
            plain
            class="sc-shipment-metrics"
            aria-label="已选发货汇总"
          >
            <MetricCard
              label="发货件数"
              :value="shipment.plannedUnits"
              unit="件"
              :caption="`已选 ${shipment.selectedSkus} 个 SKU${shipment.unplannedSkus ? ` · ${shipment.unplannedSkus} 个待填数量` : ''}`"
            />
            <MetricCard
              label="实重合计"
              :value="shipmentWeightValue(shipment.gross)"
              :unit="shipment.gross.knownSkus ? 'kg' : undefined"
              :caption="shipmentWeightCaption(shipment.gross)"
            />
            <MetricCard
              label="体积重合计"
              :value="shipmentWeightValue(shipment.volume)"
              :unit="shipment.volume.knownSkus ? 'kg' : undefined"
              :caption="shipmentWeightCaption(shipment.volume)"
            />
            <MetricCard
              label="计费重合计"
              :value="shipmentWeightValue(shipment.chargeable)"
              :unit="shipment.chargeable.knownSkus ? 'kg' : undefined"
              :caption="shipmentWeightCaption(shipment.chargeable)"
            />
          </MetricGrid>
          <div class="sc-shipment-factor">
            <label class="sc-volume-divisor">
              <span>体积重系数</span>
              <el-input-number
                :key="volumeDivisorInputRevision"
                v-model="volumeDivisor"
                :min="1"
                :precision="0"
                :controls="false"
                aria-label="体积重系数"
                placeholder="正整数"
                @blur="commitVolumeDivisor"
              />
            </label>
            <el-tooltip
              :trigger="['hover', 'focus']"
              content="计费重逐 SKU 取单件实重与体积重的较大值，乘计划数量后相加；资料缺失部分不按 0 计入。"
              :popper-style="{
                maxWidth: '420px',
                fontSize: 'var(--text-reading)',
                lineHeight: 1.6
              }"
            >
              <button
                type="button"
                class="sc-text-btn"
                aria-label="查看整批计费重口径"
              >
                计费口径
              </button>
            </el-tooltip>
          </div>
        </div>
        <div v-if="plannerMode" class="sc-export-group">
          <div class="sc-export-actions">
            <label v-if="resultStoreOptions.length" class="sc-export-store">
              <span>发货店铺</span>
              <el-select
                v-if="!resultStoreIds.length || resultStoreOptions.length > 1"
                v-model="exportStoreId"
                :disabled="exporting"
                aria-label="导出发货计划表的店铺"
              >
                <el-option
                  v-for="option in resultStoreOptions"
                  :key="option.id"
                  :value="option.id"
                  :label="option.name"
                />
              </el-select>
              <span v-else class="sc-target-name">{{ exportStoreName }}</span>
            </label>
            <span v-if="selectedSkus.size" class="sc-export-count"
              >待导出 <b class="sc-num">{{ exportRows.length }}</b> 个</span
            >
            <el-button
              class="studio-primary"
              :loading="exporting"
              :disabled="!!exportDisabledReason"
              @click="exportPlan"
            >
              <IconifyIconOffline icon="ph/download-simple" />导出迈为发货计划表
            </el-button>
            <ApprovalEntry
              source="stock_check"
              :get-input="approvalInput"
              :disabled="!!exportDisabledReason || exporting"
            />
          </div>
          <el-popover
            v-if="sharedComponents.length"
            v-model:visible="sharedNoticeVisible"
            trigger="click"
            placement="top-end"
            :width="400"
            role="dialog"
            aria-label="核对共用子件"
            @after-enter="sharedNoticePanel?.focus({ preventScroll: true })"
          >
            <template #reference>
              <button
                ref="sharedNoticeTrigger"
                type="button"
                class="sc-text-btn sc-shared-check"
                :aria-expanded="sharedNoticeVisible"
                aria-haspopup="dialog"
                @keydown.esc.stop.prevent="closeSharedNotice"
              >
                共用子件需核对 · {{ sharedComponents.length }} 种
                <IconifyIconOffline icon="ph/caret-down" />
              </button>
            </template>
            <section
              ref="sharedNoticePanel"
              class="sc-shared-detail"
              tabindex="-1"
              @keydown.esc.stop.prevent="closeSharedNotice"
            >
              <div class="sc-shared-heading">
                <strong>共用子件需核对</strong
                ><button
                  type="button"
                  class="sc-text-btn"
                  @click="closeSharedNotice"
                >
                  关闭
                </button>
              </div>
              <p>
                以下已勾选且填写发货数量的商品使用相同子件，请核对实际分配；数量未自动调整。
              </p>
              <ul>
                <li v-for="shared in sharedComponents" :key="shared.sku">
                  <strong>{{ shared.sku }}</strong
                  ><span>用于 {{ shared.products.join("、") }}</span>
                </li>
              </ul>
            </section>
          </el-popover>
          <span
            v-if="exportDisabledReason && selectedSkus.size"
            class="sc-help sc-export-reason"
            >{{ exportDisabledReason }}</span
          >
          <span
            v-else-if="missingExportCodes"
            class="sc-export-reason sc-code-warning"
            >{{ missingExportCodes }} 行店铺编码待补</span
          >
        </div>
        <el-button
          v-else-if="result.file_b64"
          class="studio-primary"
          @click="downloadPlan"
        >
          <IconifyIconOffline icon="ph/download-simple" />
          下载插好两列的计划表
        </el-button>
      </aside>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.sc-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sc-page-header {
  margin-bottom: 12px;
}

.sc-feedback-live {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  white-space: nowrap;
  clip-path: inset(50%);
}

.sc-query-card :deep(.psc-head) {
  padding: 10px 16px 0;
}

.sc-query-card :deep(.psc-body) {
  padding-top: 10px;
}

.sc-query-rules {
  display: grid;
  gap: 10px;
  font-size: var(--text-base);
  line-height: 1.55;
  color: var(--ink-body);

  p {
    margin: 0;
  }
}

.sc-draft-actions {
  display: flex;
  gap: 12px;
  align-items: center;
}

.sc-form {
  display: grid;
  grid-template-columns: minmax(280px, 1.7fr) minmax(240px, 1.2fr) 180px;
  gap: 12px 16px;
}

.sc-query-footer {
  display: flex;
  flex-wrap: wrap;
  gap: 12px 24px;
  align-items: center;
  justify-content: space-between;
  padding-top: 12px;
  margin-top: 16px;
  border-top: 1px solid var(--line);
}

.sc-query-option,
.sc-query-submit {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
}

.sc-query-option :deep(.el-switch__label) {
  font-size: var(--text-base);
  color: var(--ink-body);
}

.sc-query-submit {
  margin-left: auto;
}

.sc-query-submit .el-button {
  min-width: 112px;
  height: 36px;
  margin-left: 0;
}

.sc-source-times {
  display: grid;
  gap: 12px;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  > div {
    display: flex;
    gap: 12px;
    align-items: baseline;
    justify-content: space-between;
  }

  strong {
    font-weight: 500;
    color: var(--ink-body);
  }

  p {
    padding-top: 12px;
    margin: 0;
    border-top: 1px solid var(--line);
  }
}

.sc-weight-lookup {
  margin-left: auto;
}

.sc-plan-status {
  padding-right: 0;

  &.is-review {
    color: var(--warning-ink);
  }
}

.sc-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.sc-product-name {
  display: -webkit-box;
  overflow: hidden;
  -webkit-line-clamp: 2;
  font-size: var(--text-base);
  font-weight: 500;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
}

.sc-product-cell {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}

.sc-product-copy {
  flex: 1;
  min-width: 0;

  .sc-sku-line {
    margin-top: 4px;
  }

  .sc-sku {
    font-size: var(--text-base);
    color: var(--ink-muted);
  }

  .sc-parts-toggle {
    margin-top: 4px;
  }
}

.sc-pagination {
  display: flex;
  justify-content: flex-end;
  padding: 16px;
  overflow-x: auto;
}

.sc-field-wide {
  grid-column: 1 / -1;
}

.sc-field :deep(.el-select) {
  width: 100%;
}

.sc-field :deep(.el-select__selection) {
  flex-wrap: wrap;
}

.sc-field :deep(.el-select__tags-text) {
  font-size: var(--text-reading);
}

.sc-label {
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-body);

  em {
    margin-left: 6px;
    font-style: normal;
    font-weight: 400;
    color: var(--ink-muted);
  }
}

.sc-help {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

/* ---------- 上传:投放区 ---------- */
.sc-drop {
  display: flex;
  gap: 14px;
  align-items: center;
  min-height: 76px;
  padding: 12px 18px;
  cursor: pointer;
  background: color-mix(in srgb, var(--surface-base) 60%, transparent);
  border: 1px dashed var(--line-strong);
  border-radius: var(--radius-card);
  transition:
    border-color var(--motion-fast) var(--ease-out),
    background var(--motion-fast) var(--ease-out);

  &:hover {
    border-color: var(--ink-faint);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }

  &.is-over {
    background: var(--surface-sunken);
    border-color: var(--brand-600);
  }

  &.has-file {
    cursor: default;
    background: var(--surface-panel);
    border-color: color-mix(in srgb, var(--brand-600) 45%, var(--line));
    border-style: solid;
  }

  &.is-disabled {
    cursor: not-allowed;
  }
}

.sc-drop-icon {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border-radius: var(--radius-control);

  :deep(svg) {
    width: 20px;
    height: 20px;
  }

  .has-file & {
    color: var(--success-ink);
    background: var(--success-bg);
  }
}

.sc-drop-text {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
}

.sc-drop-main {
  font-size: var(--text-base);
  font-weight: 500;
  color: var(--ink-strong);

  b {
    margin-left: 4px;
    font-weight: 600;
    color: var(--brand-ink);
  }
}

.sc-drop-file {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sc-drop-sub {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.sc-drop-actions {
  display: flex;
  flex: none;
  gap: 4px;
  margin-left: auto;
}

/* 中性文字按钮(STYLE §5.3 行尾操作的写法) */
.sc-text-btn {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  padding: 4px 8px;
  font-size: var(--text-sm);
  color: var(--ink-muted);
  cursor: pointer;
  background: none;
  border: 0;
  border-radius: var(--radius-control);
  transition:
    color var(--motion-fast) var(--ease-out),
    background var(--motion-fast) var(--ease-out);

  &:hover:not(:disabled) {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }

  &:disabled {
    cursor: not-allowed;
    opacity: 0.5;
  }
}

/* ---------- 贴 SKU:录入与识别同一工作面，查询动作共用底部操作行 ---------- */
.sc-paste-workspace {
  display: grid;
  grid-template-columns: minmax(360px, 640px) minmax(280px, 1fr);
  gap: 24px;
  align-items: stretch;
  padding-top: 16px;
  margin-top: 4px;
  border-top: 1px solid var(--line);
}

.sc-paste-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;

  > .sc-help {
    margin: 0;
  }
}

.sc-paste-label {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.sc-paste-input {
  @include studio.input;

  min-width: 0;
  height: 144px;
  padding: 12px 14px;
  font-family: var(--font-mono);
  font-size: var(--text-base);
  font-weight: 400;
  line-height: 1.6;
  white-space: pre;
  resize: none;
  transition:
    border-color var(--motion-fast) var(--ease-out),
    background var(--motion-fast) var(--ease-out),
    box-shadow var(--motion-fast) var(--ease-out);

  &:focus {
    box-shadow: 0 0 0 4px color-mix(in srgb, var(--brand-600) 10%, transparent);
  }

  &:disabled {
    color: var(--ink-muted);
    cursor: not-allowed;
    background: var(--surface-sunken);
  }

  &[aria-invalid="true"] {
    border-color: var(--danger);
  }
}

.sc-paste-summary {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  padding: 8px 0 0 24px;
  border-left: 1px solid var(--line);
}

.sc-paste-status {
  .sc-note {
    margin: 6px 0 0;
  }

  &.is-bad .sc-note,
  &.is-bad strong {
    color: var(--danger-ink);
  }
}

.sc-paste-count {
  display: flex;
  gap: 8px;
  align-items: baseline;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  strong {
    font-family: var(--font-mono);
    font-size: var(--text-xl);
    font-weight: 600;
    line-height: 1.2;
    color: var(--ink-strong);
  }
}

.sc-paste-preview {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  max-width: 560px;

  > span {
    max-width: 100%;
    padding: 4px 8px;
    font-family: var(--font-mono);
    font-size: var(--text-base);
    color: var(--ink-body);
    overflow-wrap: anywhere;
    background: var(--surface-sunken);
    border-radius: var(--radius-control);
  }

  > .sc-paste-more {
    padding-left: 4px;
    font-family: var(--font-sans);
    color: var(--ink-muted);
    background: none;
  }
}

.sc-paste-empty {
  display: flex;
  gap: 8px;
  align-items: center;
  margin: 4px 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  :deep(svg) {
    width: 20px;
    height: 20px;
  }
}

.sc-paste-ignored {
  max-width: 100%;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  summary {
    cursor: pointer;
  }

  ul {
    max-height: 160px;
    padding: 8px 0 0;
    margin: 0;
    overflow-y: auto;
    list-style: none;
  }

  li {
    display: flex;
    gap: 12px;
    align-items: baseline;
    padding: 6px 0;
    border-bottom: 1px solid var(--line);
  }

  .sc-paste-original {
    flex: 1;
    min-width: 0;
    color: var(--ink-body);
    overflow-wrap: anywhere;
  }
}

.sc-note {
  min-width: 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  strong {
    margin-left: 4px;
    font-weight: 600;
    color: var(--ink-strong);
    word-break: break-all;
  }

  &.is-bad {
    color: var(--danger-ink);
  }
}

/* ---------- 结果 ---------- */
.sc-title-badge {
  margin-left: 10px;
  vertical-align: middle;
}

.sc-state {
  padding: 24px 16px;
}

.sc-notice {
  padding: 12px 16px 4px;
}

.sc-exception-sync {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 8px 16px;
  font-size: var(--text-reading);
}

.sc-result-timestamps {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  align-items: baseline;
  color: var(--ink-muted);
}

.sc-exception-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: flex-end;
  margin-top: 6px;
  font-size: var(--text-reading);
}

.sc-exception-quantity {
  font-weight: 600;
  color: var(--warning-ink);
}

.sc-exception-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: baseline;
  justify-content: flex-end;
}

.sc-exception-review {
  padding: 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  &:focus-visible {
    outline: 2px solid var(--ink-strong);
    outline-offset: 2px;
  }
}

.sc-table {
  font-size: var(--text-base);

  :deep(th.el-table__cell) {
    padding: 8px 0;
    font-size: var(--text-base);
    color: var(--ink-body);
  }

  :deep(td.el-table__cell) {
    padding: 8px 0;
  }

  :deep(.cell) {
    line-height: 1.5;
  }

  :deep(.sc-total-column .sc-num) {
    font-weight: 600;
    color: var(--ink-strong);
  }
}

/* 固定列的交互底色保持不透明，避免暗色和横向滚动时露出底下内容。 */
.sc-table :deep(.el-table__body-wrapper) {
  --el-table-row-hover-bg-color: color-mix(
    in srgb,
    var(--brand-600) 4%,
    var(--surface-panel)
  );
  --el-table-current-row-bg-color: color-mix(
    in srgb,
    var(--brand-600) 8%,
    var(--surface-panel)
  );
}

.sc-sku {
  font-family: var(--font-mono);
  color: var(--ink-strong);
}

.sc-sku-line {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
}

.sc-store-scope {
  padding: 0 4px;
  font-size: var(--text-reading);

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

.sc-result-total {
  margin-left: 10px;
  font-size: var(--text-reading);
  font-weight: 400;
  color: var(--ink-muted);
}

.sc-num {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}

.sc-muted {
  margin-left: 6px;
  color: var(--ink-muted);
}

.sc-sub {
  display: block;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.sc-detail {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  align-items: center;
}

.sc-available-source {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: flex-end;
}

.sc-parcel-btn {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  padding: 0 8px;
  font-size: var(--text-sm);
  font-weight: 500;
  line-height: 1.7;
  color: var(--ink-muted);
  white-space: nowrap;
  cursor: pointer;
  background: none;
  border: 1px solid color-mix(in srgb, var(--line-strong) 80%, transparent);
  border-radius: var(--radius-pill);
  transition:
    color var(--motion-fast) var(--ease-out),
    background var(--motion-fast) var(--ease-out);

  &:hover,
  &[aria-expanded="true"] {
    color: var(--ink-strong);
    background: var(--surface-sunken);
    border-color: var(--line-strong);
  }
}

.sc-table :deep(tr.is-short) {
  background: var(--danger-bg);
}

.sc-table :deep(.is-short td.el-table__cell:first-child) {
  box-shadow: inset 3px 0 0 var(--danger);
}

.sc-table :deep(tr.is-part) {
  background: var(--surface-sunken);
}

.sc-table :deep(tr.is-selected) {
  --el-table-row-hover-bg-color: color-mix(
    in srgb,
    var(--brand-600) 8%,
    var(--surface-panel)
  );

  @include studio.row-active;
}

.sc-table :deep(.is-selected td.el-table__cell.el-table-fixed-column--left) {
  background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
}

.sc-table
  :deep(.is-selected:hover td.el-table__cell.el-table-fixed-column--left),
.sc-table
  :deep(.is-selected.hover-row td.el-table__cell.el-table-fixed-column--left) {
  background: var(--el-table-row-hover-bg-color);
}

.sc-table :deep(.is-selected td.el-table__cell:first-child) {
  box-shadow: inset 2px 0 0 var(--brand-600);
}

.sc-table :deep(tr.is-excluded) {
  --el-table-row-hover-bg-color: var(--surface-inset);

  background: var(--surface-sunken);

  .sc-sku,
  .sc-num {
    color: var(--ink-muted);
  }
}

.sc-table :deep(.is-excluded td.el-table__cell.el-table-fixed-column--left) {
  background: var(--surface-sunken);
}

.sc-table
  :deep(.is-excluded:hover td.el-table__cell.el-table-fixed-column--left),
.sc-table
  :deep(.is-excluded.hover-row td.el-table__cell.el-table-fixed-column--left) {
  background: var(--el-table-row-hover-bg-color);
}

.sc-table :deep(.is-excluded td.el-table__cell:first-child) {
  box-shadow: inset 2px 0 0 var(--warning);
}

.sc-exclusion-action.el-button {
  flex: none;
  min-width: 72px;
  min-height: 32px;
  padding: 6px 10px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  background: transparent;
  border-color: var(--line);
  box-shadow: none;
  transition:
    color var(--motion-fast) var(--ease-out),
    background-color var(--motion-fast) var(--ease-out),
    border-color var(--motion-fast) var(--ease-out);

  &:focus-visible {
    outline: 2px solid var(--ink-strong);
    outline-offset: 2px;
  }

  :deep(svg) {
    width: 16px;
    height: 16px;
    margin-right: 6px;
  }

  &:hover:not(:disabled),
  &:focus-visible:not(:disabled) {
    color: var(--danger-ink);
    background: var(--danger-bg);
    border-color: color-mix(in srgb, var(--danger) 40%, var(--line));
  }

  &.is-undo {
    font-weight: 600;
    color: var(--ink-strong);
    background: var(--surface-panel);
    border-color: var(--line-strong);

    &:hover:not(:disabled),
    &:focus-visible:not(:disabled) {
      color: var(--ink-strong);
      background: var(--surface-inset);
      border-color: var(--ink-muted);
    }
  }
}

.sc-restore-all :deep(svg) {
  width: 16px;
  height: 16px;
  margin-right: 6px;
}

.sc-part-excluded {
  display: block;
  margin-top: 4px;
  font-size: var(--text-reading);
  color: var(--warning-ink);
}

.sc-table :deep(tr.is-part td.sc-sku-column .cell) {
  padding-left: 24px;
}

/* 展开列只是 el-table 画展开行的必需品,不显示 */
.sc-table :deep(.sc-expand-col) {
  padding: 0;

  .cell {
    display: none;
  }
}

/* 展开行:底色放在里面那层 —— Element 悬停时把展开格的底色强制成透明 */
.sc-table :deep(td.el-table__expanded-cell) {
  padding: 0;
}

.sc-shipments {
  background: var(--surface-sunken);
}

/* 不够的那行展开后,左边红条接着往下画(画在里层,画在格子上会被里层底色盖住) */
.sc-table :deep(tr.is-short + tr .sc-shipments) {
  box-shadow: inset 3px 0 0 var(--danger);
}

@media (width <= 720px) {
  .sc-form {
    grid-template-columns: minmax(0, 1fr);
  }

  .sc-paste-workspace {
    grid-template-columns: minmax(0, 1fr);
    gap: 16px;
  }

  .sc-paste-summary {
    padding: 0;
    border-left: 0;
  }

  .sc-drop {
    flex-wrap: wrap;
  }

  .sc-query-submit .el-button {
    min-height: 44px;
  }
}

.sc-result-card :deep(.psc-head) {
  align-items: center;
}

.sc-result-card :deep(.psc-titles) {
  flex: 1 1 360px;
  gap: 6px 10px;
  align-items: flex-start;
}

.sc-result-card :deep(.psc-sub) {
  width: 100%;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.sc-export-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: flex-end;
  max-width: 100%;
}

.sc-export-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  max-width: 100%;
}

.sc-export-store {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  min-width: 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);

  :deep(.el-select) {
    width: 160px;
  }
}

.sc-target-name {
  font-weight: 600;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.sc-export-count {
  font-size: var(--text-reading);
  color: var(--ink-muted);
  white-space: nowrap;

  b {
    color: var(--ink-strong);
  }
}

.sc-export-reason {
  font-size: var(--text-reading);
  text-align: right;
}

.sc-code-warning {
  color: var(--warning-ink);
}

.sc-shared-check {
  color: var(--warning-ink);
}

.sc-shared-detail {
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-body);
}

.sc-shared-heading {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
}

.sc-shared-detail p {
  margin: 8px 0;
}

.sc-shared-detail ul {
  max-height: 260px;
  padding: 0;
  margin: 0;
  overflow: auto;
  list-style: none;
}

.sc-shared-detail li {
  padding: 8px 0;
  overflow-wrap: anywhere;
  border-top: 1px solid var(--line);
}

.sc-shared-detail li strong {
  display: block;
  font-family: var(--font-mono);
}

.sc-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 10px;
  align-items: center;
  padding: 12px 16px;
  border-bottom: 1px solid var(--line);
}

.sc-shipment-summary {
  display: grid;
  grid-template-columns: minmax(0, 1fr) max-content;
  gap: 16px;
  align-items: center;
  min-width: 0;
}

.sc-shipment-dock {
  @include studio.card-strong;

  position: sticky;
  bottom: 0;
  z-index: 12;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 320px;
  gap: 16px;
  align-items: center;
  padding: 12px 16px;
  margin-top: 0;

  &.is-upload {
    display: flex;
    justify-content: flex-end;
  }

  &.is-idle {
    grid-template-columns: minmax(0, 1fr) max-content;
  }
}

.sc-shipment-start {
  display: flex;
  gap: 12px;
  align-items: center;
  color: var(--ink-muted);

  > :first-child {
    width: 24px;
    height: 24px;
  }

  > div {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 16px;
    align-items: baseline;
    font-size: var(--text-reading);
  }

  strong {
    font-size: var(--text-base);
    font-weight: 600;
    color: var(--ink-strong);
  }
}

.sc-shipment-metrics {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.sc-shipment-metrics :deep(.portal-metric) {
  gap: 4px;
  padding: 0 12px;
}

.sc-shipment-metrics :deep(.pm-num) {
  font-size: var(--text-md);
}

.sc-shipment-metrics :deep(.pm-caption) {
  font-size: var(--text-reading);
}

.sc-shipment-metrics :deep(.pm-label) {
  font-size: var(--text-reading);
}

.sc-shipment-factor {
  display: grid;
  gap: 8px;
  padding-left: 16px;
  border-left: 1px solid var(--line);
}

.sc-selection-strip {
  display: flex;
  align-items: center;
  min-height: 52px;
  padding: 8px 16px;
  border-bottom: 1px solid var(--line);

  &.is-selecting {
    background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));
  }
}

.sc-selection-strip :deep(.psb-actions) {
  gap: 16px;
  align-items: center;
}

.sc-pick-cell {
  display: flex;
  gap: 6px;
  align-items: center;

  :deep(.el-checkbox) {
    height: 32px;
    margin-right: 0;
  }
}

.sc-search {
  flex: 1 1 240px;
  min-width: 200px;
  max-width: 360px;
}

.sc-filter {
  width: 140px;
}

.sc-result-context {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  align-items: center;
  padding: 8px 16px;
  font-size: var(--text-reading);
  line-height: 1.5;
  color: var(--ink-muted);
}

.sc-sort-state {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px 6px;
  align-items: center;
  margin-left: auto;
}

.sc-exclusion-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;

  .is-active {
    color: var(--brand-ink);
    background: var(--surface-sunken);
  }
}

.sc-weight-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-left: auto;
}

.sc-plan-head {
  display: inline-flex;
  flex-shrink: 0;
  align-items: flex-end;
  min-width: 0;
}

.sc-plan-head-row {
  display: inline-flex;
  gap: 6px;
  align-items: center;

  > span {
    white-space: nowrap;
  }
}

.sc-fill-head {
  min-height: 32px;
  padding: 0 8px;
  font-size: var(--text-sm);
}

.sc-table :deep(th.sc-planned-column > .cell) {
  display: flex;
  gap: 4px;
  align-items: center;
  justify-content: flex-end;

  .caret-wrapper {
    flex-shrink: 0;
  }
}

.sc-volume-divisor {
  display: flex;
  gap: 8px;
  align-items: center;
  font-size: var(--text-reading);
  color: var(--ink-body);

  :deep(.el-input-number) {
    width: 112px;
  }

  :deep(.el-input__inner) {
    font-size: var(--text-base);
  }
}

.sc-shipment-factor .sc-volume-divisor {
  flex-direction: column;
  gap: 4px;
  align-items: flex-start;
}

.sc-result-feedback {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  padding: 0 16px 12px;
  font-size: var(--text-reading);
}

.sc-error {
  color: var(--danger-ink);
}

.sc-weight-status {
  font-family: var(--font-sans);
  color: var(--ink-muted);
}

.sc-formula-head {
  display: inline-flex;
  gap: 6px;
  align-items: center;
}

.sc-formula-help {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  padding: 0;
  font-family: var(--font-sans);
  font-size: var(--text-sm);
  line-height: 1;
  color: var(--ink-muted);
  cursor: help;
  background: none;
  border: 0;

  span {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    background: var(--surface-panel);
    border: 1px solid var(--line-strong);
    border-radius: var(--radius-pill);
  }

  &:hover {
    color: var(--ink-strong);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

.sc-planned-input {
  width: 112px;

  :deep(.el-input__inner) {
    font-family: var(--font-mono);
    font-size: var(--text-base);
    text-align: right;
  }
}

.sc-table :deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}

@media (width <= 720px) {
  .sc-result-card :deep(.psc-titles) {
    flex-basis: 100%;
    width: 100%;
  }

  .sc-export-group {
    align-items: stretch;
    width: 100%;
  }

  .sc-export-actions {
    width: 100%;

    > .el-button {
      width: 100%;
      margin-left: 0;
    }
  }

  .sc-export-store {
    flex: 1;

    :deep(.el-select) {
      flex: 1;
      min-width: 110px;
    }
  }

  .sc-export-reason {
    text-align: left;
  }

  .sc-search {
    flex: 1 1 100%;
    min-width: 0;
    max-width: none;
  }

  .sc-fill-head {
    min-height: 44px;
  }

  .sc-filter {
    flex: 1 1 calc(50% - 5px);
    width: auto;
    min-width: 0;
  }

  .sc-toolbar :deep(.portal-segmented) {
    width: 100%;

    .pseg-item {
      flex: 1;
    }
  }

  .sc-sort-state {
    width: 100%;
    margin-left: 0;
  }

  .sc-weight-tools {
    justify-content: space-between;
    width: 100%;
    margin-left: 0;
  }

  .sc-table :deep(.sc-sku-column .cell) {
    overflow-wrap: anywhere;
  }

  .sc-table :deep(.sc-sku-column .sc-sku) {
    word-break: break-all;
  }

  .sc-formula-help {
    width: 44px;
    height: 44px;
  }

  .sc-export-actions > .el-button,
  .sc-toolbar .el-button,
  .sc-text-btn,
  .sc-field :deep(.el-input__wrapper),
  .sc-field :deep(.el-select__wrapper),
  .sc-toolbar :deep(.el-input__wrapper),
  .sc-toolbar :deep(.el-select__wrapper),
  .sc-planned-input :deep(.el-input__wrapper),
  .sc-volume-divisor :deep(.el-input__wrapper) {
    min-height: 44px;
  }
}
</style>
