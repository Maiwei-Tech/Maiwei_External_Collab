<script setup lang="ts">
import { localProductImage } from "@/utils/imageDisplay";
import { prefetchPublicImages } from "@/utils/publicImageCache";
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  operatingCoverage,
  refreshedCoverage,
  totalInventoryCoverage,
  formalRestockAdvice
} from "./formal-restock";
import { ArrowLeft, Link, Refresh } from "@element-plus/icons-vue";
import {
  fetchAiDiagnosis,
  fetchListingInfo,
  fetchOfferAds,
  fetchOfferChanges,
  fetchOfferKeywords,
  fetchOfferLifecycle,
  fetchOpsProductDetail,
  fetchOpsTerminal,
  startAiDiagnosis,
  type AdCampaignEvidence,
  type AdPayload,
  type AiDiagnosisStatus,
  type ChangesPayload,
  type ListingInfoPayload,
  type KeywordPayload,
  type LifecyclePayload,
  type OpsProductRow,
  type OpsShipStage,
  type OpsTerminalPayload,
  type OpsWorkspace
} from "@/api/ops-terminal";
import {
  refreshFbaInventory,
  type LiveFbaInventory,
  type RestockDetail
} from "@/api/restock-board";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import DecisionPanel from "./components/DecisionPanel.vue";
import ExecutionAdvice from "./components/ExecutionAdvice.vue";
import ArrivalCompensation from "./components/ArrivalCompensation.vue";
import ProcurementBasis from "./components/ProcurementBasis.vue";
import RestockChain from "./components/RestockChain.vue";
import { fetchChain, type ChainView } from "@/api/restock-chain";
import { summaryText } from "./restock-chain";
import { procurementBasisFor } from "./procurement-basis";
import { parseDispatchAllocation, priceObservationSummary } from "./execution-advice";
import { supplyRisks } from "./supply-risk";
import ShippingCart from "./components/ShippingCart.vue";
import { useShippingCartHook } from "@/store/modules/shippingCart";
import VariantFamily from "./components/VariantFamily.vue";
import DailySalesChart from "./components/DailySalesChart.vue";
import ListingCopyContent from "./components/ListingCopyContent.vue";
import LingxingQcImages from "./components/LingxingQcImages.vue";
import MarketDataPanel from "./components/MarketDataPanel.vue";
import OperatorKeywords from "./components/OperatorKeywords.vue";
import PersonalTags from "./components/PersonalTags.vue";
import PurchaseActions from "./components/PurchaseActions.vue";
import PurchaseCart from "./components/PurchaseCart.vue";
import { usePurchaseCartHook } from "@/store/modules/purchaseCart";
import { purchasePlanTarget } from "./purchase-plan-batch";
import PurchaseLogistics from "./components/PurchaseLogistics.vue";
import AdInsights from "./components/AdInsights.vue";
import {
  actionLabel,
  decisionActionEvents,
  isExactProduct,
  latestActionLog,
  formatDate as formatReviewDay,
  reviewDate,
  matchingActionLogs,
  mergeProductRows,
  amazonListingUrl,
  amazonReviewUrl,
  productState,
  stateLabel
} from "./model";

defineOptions({ name: "OpsTerminalProduct" });

type DetailSection =
  | "business"
  | "ads"
  | "ai"
  | "listing"
  | "qc"
  | "market"
  | "shipping"
  | "lifecycle"
  | "actions";

const route = useRoute();
const router = useRouter();

onMounted(() => {
  const container = document.querySelector<HTMLElement>(
    ".app-main .el-scrollbar__wrap"
  );
  if (container) container.scrollTop = 0;
  else window.scrollTo(0, 0);
});

function queryText(value: unknown) {
  return Array.isArray(value) ? String(value[0] || "") : String(value || "");
}

const identity = computed(() => ({
  sid: queryText(route.query.sid),
  asin: queryText(route.query.asin),
  sellerSku: queryText(route.query.sellerSku),
  localSku: queryText(route.query.localSku),
  shop: queryText(route.query.shop)
}));

const identityKey = computed(() =>
  [
    identity.value.sid,
    identity.value.asin,
    identity.value.sellerSku,
    identity.value.localSku,
    identity.value.shop
  ].join("|")
);

const hasExactIdentity = computed(() =>
  Boolean(identity.value.sid && identity.value.asin && identity.value.sellerSku)
);

function initialSection(): DetailSection {
  const direct = queryText(route.query.section);
  // 2026-09-05 起库存备货并入经营 tab(运营要在经营数据旁直接看见备货建议);
  // 旧书签/队列 restock 工作区的链接一律落到合并后的 tab。
  const allowed: DetailSection[] = [
    "business",
    "ads",
    "ai",
    "listing",
    "qc",
    "market",
    "shipping",
    "lifecycle",
    "actions"
  ];
  if (allowed.includes(direct as DetailSection)) return direct as DetailSection;
  if (direct === "restock") return "business";
  const sourceWorkspace = queryText(
    route.query.returnWorkspace
  ) as OpsWorkspace;
  if (sourceWorkspace === "restock") return "business";
  return ["business", "ads", "listing"].includes(sourceWorkspace)
    ? (sourceWorkspace as DetailSection)
    : "business";
}

const loading = ref(false);
const snapshotLoading = ref(false);
const detail = ref<RestockDetail | null>(null);
const payload = ref<OpsTerminalPayload | null>(null);
const row = ref<OpsProductRow | null>(null);
// 质检图按详情接口确认的本地 SKU 查询，不把路由提示或 Seller SKU 当成领星 SKU。
const qcLocalSku = computed(
  () => detail.value?.local_sku?.trim() || row.value?.localSku?.trim() || ""
);
const errors = ref<string[]>([]);
const activeSection = ref<DetailSection>(initialSection());
let requestSequence = 0;

// 补货链路:按路由身份取(与本页 PurchaseActions 同一 seller SKU),不等详情行回来。
const chainView = ref<ChainView | null>(null);
const chainError = ref("");
let chainSequence = 0;
async function loadChain() {
  const { sid, asin, sellerSku } = identity.value;
  const request = ++chainSequence;
  chainError.value = "";
  if (!sid || !asin || !sellerSku) return void (chainView.value = null);
  try {
    const view = await fetchChain({ sid, asin, seller_sku: sellerSku });
    if (request === chainSequence) chainView.value = view;
  } catch {
    if (request !== chainSequence) return;
    chainView.value = null;
    chainError.value = "链路读取失败,稍后刷新";
  }
}
watch(
  () => [identity.value.sid, identity.value.asin, identity.value.sellerSku],
  loadChain,
  { immediate: true }
);
const chainSummary = computed(() =>
  chainView.value?.recommended
    ? summaryText({
        ...chainView.value.recommended,
        status: chainView.value.status,
        kind: chainView.value.kind
      })
    : ""
);

const sections: Array<{ key: DetailSection; label: string }> = [
  { key: "business", label: "经营总览" },
  { key: "ads", label: "广告" },
  { key: "ai", label: "AI 诊断" },
  { key: "listing", label: "Listing" },
  { key: "qc", label: "质检图" },
  { key: "market", label: "市场数据" },
  { key: "shipping", label: "采购发货" },
  { key: "lifecycle", label: "生命周期" },
  { key: "actions", label: "动作记录" }
];

const actionLogs = computed(() => {
  if (!row.value) return [];
  return matchingActionLogs(row.value, payload.value?.actionLogs || []).sort(
    (a, b) =>
      String(b.createdAt).localeCompare(String(a.createdAt)) || b.id - a.id
  );
});

const stateActionLogs = computed(
  () => payload.value?.latestActionLogs || payload.value?.actionLogs || []
);

/**
 * AI 诊断:异步任务 + 按产品按日缓存。
 * 通道延迟极不稳定(实测 3s~70s、偶发 524),所以发起后轮询,绝不同步等待。
 */
const aiStatus = ref<AiDiagnosisStatus>({ status: "idle" });
const aiBusy = ref(false);
let aiPollTimer: ReturnType<typeof setInterval> | null = null;

function stopAiPolling() {
  if (aiPollTimer) {
    clearInterval(aiPollTimer);
    aiPollTimer = null;
  }
}

async function pollAiOnce() {
  if (!hasExactIdentity.value) return;
  const requestedIdentity = identityKey.value;
  const sequence = requestSequence;
  try {
    const res = await fetchAiDiagnosis({
      sid: identity.value.sid,
      asin: identity.value.asin,
      sellerSku: identity.value.sellerSku
    });
    if (requestedIdentity !== identityKey.value || sequence !== requestSequence)
      return;
    aiStatus.value = (res as any)?.data ?? (res as any);
    if (aiStatus.value.status !== "running") stopAiPolling();
  } catch {
    // 轮询失败不打断:下一轮再试;任务本身在服务端继续跑
  }
}

function ensureAiPolling() {
  if (aiPollTimer) return;
  aiPollTimer = setInterval(pollAiOnce, 5000);
}

async function runAiDiagnosis(refresh = false) {
  if (!hasExactIdentity.value || aiBusy.value) return;
  const requestedIdentity = identityKey.value;
  const sequence = requestSequence;
  aiBusy.value = true;
  try {
    const res = await startAiDiagnosis({
      sid: identity.value.sid,
      asin: identity.value.asin,
      sellerSku: identity.value.sellerSku,
      refresh
    });
    if (requestedIdentity !== identityKey.value || sequence !== requestSequence)
      return;
    aiStatus.value = (res as any)?.data ?? (res as any);
    if (aiStatus.value.status === "running") ensureAiPolling();
  } catch (error: any) {
    if (requestedIdentity !== identityKey.value || sequence !== requestSequence)
      return;
    ElMessage.error(error?.response?.data?.detail || "AI 诊断发起失败");
  } finally {
    if (requestedIdentity === identityKey.value && sequence === requestSequence)
      aiBusy.value = false;
  }
}

onBeforeUnmount(() => {
  stopAiPolling();
  requestSequence += 1;
  adsRequestSequence += 1;
  listingRequestSequence += 1;
  changesRequestSequence += 1;
});

/** 销量图上的动作竖线:每天最多一条(同日多动作取最新),标签用动作名。 */
const chartEvents = computed(() => {
  const byDate = new Map<string, string>();
  for (const log of actionLogs.value) {
    const date = String(log.createdAt || "").slice(0, 10);
    if (date && !byDate.has(date)) byDate.set(date, log.action || "动作");
  }
  return [...byDate].map(([date, label]) => ({ date, label }));
});

const latestLog = computed(() =>
  row.value ? latestActionLog(row.value, payload.value?.actionLogs || []) : null
);

const profitEvidence = computed(() => detail.value?.profit_evidence);
const currentProfit = computed(() =>
  profitEvidence.value?.available ? profitEvidence.value.profitCny : null
);
const currentUnitProfit = computed(() =>
  profitEvidence.value?.available ? profitEvidence.value.unitProfitCny : null
);
const currentProfitCaption = computed(() => profitEvidence.value
  ? `人民币 · 领星 ${profitEvidence.value.periodStart} 至 ${profitEvidence.value.periodEnd}`
  : "人民币 · 领星订单利润未取得");
const arrivedAllocation = computed(() => parseDispatchAllocation(row.value?.executionAdvice));
const procurementBasisView = computed(() => procurementBasisFor(row.value));
const overviewInventory = computed(() =>
  snapshotLoading.value ? null : row.value?.executionAdvice?.inventory
);
const overviewObservation = computed(() =>
  snapshotLoading.value ? null : priceObservationSummary(row.value?.executionAdvice)
);
const overviewCoverageCaption = computed(() => {
  if (snapshotLoading.value) return "正在读取备货快照";
  const inventory = overviewInventory.value;
  if (!inventory) return row.value?.executionAdviceNote || "备货快照未取得";
  if (overviewObservation.value)
    return `FBA可售 ${formatNumber(inventory.immediateSellable)} 件 · 调价观察，覆盖天数待核`;
  return `预计售罄 ${inventory.depletionWithoutNewSupply || "日期待核"} · 快照 ${row.value?.executionAdvice?.identity.snapshotDate || "日期待核"}`;
});
const overviewRisk = computed(() => {
  if (!row.value || snapshotLoading.value) return null;
  const risks = supplyRisks(row.value, latestLog.value, formatReviewDay(reviewDate(latestLog.value)));
  return risks.find(risk => risk.key === "supply-gap") ||
    risks.find(risk => risk.key === "review-conflict") || null;
});
const overviewAdDate = computed(() => detail.value?.overview?.ads.dataThrough?.slice(0, 10));
const overviewAdHistory = computed(() => {
  if (!detail.value?.overview?.ads.available || !overviewAdDate.value ||
    !/^\d{4}-\d{2}-\d{2}$/.test(overviewAdDate.value)) return false;
  const yesterday = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit"
  }).format(new Date(Date.now() - 86400000));
  return overviewAdDate.value < yesterday;
});
const unsignedPurchase = computed(() => {
  if (!arrivedAllocation.value.valid) return null;
  const action = row.value?.executionAdvice?.actions.find(action => action.kind === "purchase_followup");
  return action?.qty ?? 0;
});
const gradeTone = computed(() => {
  const grade = String(row.value?.grade || "")
    .trim()
    .toUpperCase();
  if (grade.endsWith("S")) return "premium";
  return grade.endsWith("A")
    ? "success"
    : grade.endsWith("B")
      ? "brand"
      : grade.endsWith("C")
        ? "warning"
        : grade.endsWith("D")
          ? "danger"
          : "muted";
});
const aiSections = computed(() => {
  const result = aiStatus.value.result || "";
  return [...result.matchAll(/【([^】]+)】([\s\S]*?)(?=【|$)/g)].map(match => ({
    title: match[1],
    body: match[2].trim()
  }));
});

type ShippingRow = RestockDetail["shipping"][number];

function isReceivedShippingStage(value: unknown) {
  return ["received_legacy", "received_inferred", "amazon-closed"].includes(
    String(value || "").toLowerCase()
  );
}

function isReceivedFbaShipment(
  shipment: NonNullable<ShippingRow["fba_shipments"]>[number]
) {
  return (
    String(shipment.status || "").toUpperCase() === "CLOSED" ||
    isReceivedShippingStage(shipment.stage)
  );
}

function isReceivedShippingRow(item: ShippingRow) {
  if (isReceivedShippingStage(item.progress_stage)) return true;
  const shipments = item.fba_shipments || [];
  return shipments.length > 0 && shipments.every(isReceivedFbaShipment);
}

function shippingProgressLabel(item: ShippingRow) {
  const shipments = item.fba_shipments || [];
  if (!shipments.length) return item.progress_label || "运输进度待核实";
  const counts = new Map<string, number>();
  for (const shipment of shipments) {
    const label = shipment.statusLabel || "状态未取得";
    counts.set(label, (counts.get(label) || 0) + 1);
  }
  return `Amazon：${[...counts.entries()]
    .map(([label, count]) => `${label}${count > 1 ? ` ${count}` : ""}`)
    .join(" · ")}`;
}

const allShippingRows = computed(() => detail.value?.shipping || []);
const pendingShippingRows = computed(() =>
  allShippingRows.value.filter(item => !isReceivedShippingRow(item))
);
const approvedShipmentStatusSummary = computed(() => {
  const approved = pendingShippingRows.value.filter(
    item => String(item.sp_status || "").toUpperCase() === "APPROVED"
  );
  if (!approved.length) return "";
  const counts = new Map<string, number>();
  for (const row of approved) {
    const shipments = row.fba_shipments || [];
    if (!shipments.length) {
      const label = row.progress_label || "状态未取得";
      counts.set(label, (counts.get(label) || 0) + 1);
      continue;
    }
    for (const shipment of shipments.filter(
      item => !isReceivedFbaShipment(item)
    )) {
      const label = shipment.statusLabel || "状态未取得";
      counts.set(label, (counts.get(label) || 0) + 1);
    }
  }
  return `已批准发货单（全周期） · ${[...counts.entries()]
    .map(([label, count]) => `${label} ${count}`)
    .join(" · ")}`;
});

/** 右侧只留最新一张未完成发货计划；同单拆分的多个 FBA 货件仍一起展示。 */
const decisionRow = computed<OpsProductRow | null>(() => {
  if (!row.value) return null;
  return {
    ...row.value,
    submittedShippingPlans: detail.value?.submitted_shipping_plans,
    s7: detail.value?.sales_7d ?? null,
    s14: detail.value?.sales_14d ?? null,
    s30: detail.value?.sales_30d ?? null,
    s90: detail.value?.sales_90d ?? null,
    shipStages: detail.value
      ? (
          detail.value as RestockDetail & {
            pending_shipping_stages?: OpsShipStage[];
          }
        ).pending_shipping_stages || []
      : [],
    marginSource: "order_profit_sync",
    monthProfit: currentProfit.value,
    profitCny: currentUnitProfit.value
  };
});

// 发货摘要与逐票明细由后端同一规则生成；不把商品库存池分摊成单票签收。
/** 本年度采购计划（本地 SKU 级共享证据）。 */
const purchaseRows = computed<PurchasePlanRow[]>(
  () => (detail.value as any)?.purchase_plans || []
);
const purchaseActionsRef = ref<InstanceType<typeof PurchaseActions>>();
const purchaseLogisticsRef = ref<InstanceType<typeof PurchaseLogistics>>();
const purchaseCart = usePurchaseCartHook();
function addToPurchaseCart(row: OpsProductRow) {
  const error = purchaseCart.add([row]);
  if (error) ElMessage.warning(error);
  else ElMessage.success("已加入采购清单，可继续加品后统一核对创建。");
}
const purchaseBusy = ref(false);
const shippingCart = useShippingCartHook();
function addToShippingCart(row: OpsProductRow) {
  const error = shippingCart.add([row]);
  if (error) ElMessage.warning(error);
  else ElMessage.success("已加入发货清单，可继续加品后统一核对计划。");
}
const shippingBusy = ref(false);
const planYear = computed(
  () => (detail.value as any)?.plan_year || new Date().getFullYear()
);
const purchasePage = ref(1);
const shippingPage = ref(1);
const planPageSize = 10;
const latestPurchasePlan = computed(() => purchaseRows.value[0]);
const pagedPurchaseRows = computed(() =>
  purchaseRows.value.slice(
    (purchasePage.value - 1) * planPageSize,
    purchasePage.value * planPageSize
  )
);
const pagedShippingRows = computed(() =>
  allShippingRows.value.slice(
    (shippingPage.value - 1) * planPageSize,
    shippingPage.value * planPageSize
  )
);
watch([purchaseRows, allShippingRows], () => {
  purchasePage.value = 1;
  shippingPage.value = 1;
});
const displayName = computed(
  () =>
    detail.value?.product_name?.trim() ||
    row.value?.name?.trim() ||
    identity.value.localSku ||
    "未返回产品名称"
);
const displaySku = computed(
  () =>
    row.value?.localSku ||
    identity.value.localSku ||
    row.value?.sku ||
    identity.value.sellerSku
);
const displayImage = computed(
  () =>
    row.value?.largeImageUrl ||
    row.value?.imageUrl ||
    detail.value?.image_url ||
    ""
);

const localStock = computed(() => {
  if (detail.value?.local_qty_available) return detail.value.local_qty;
  // 只有真实备货快照可以作为降级证据；等级快照没有本地库存字段。
  if (row.value && row.value.id > 0 && row.value.canSave !== false) {
    return row.value.local;
  }
  return null;
});

const localStockScope = computed(() => {
  if (detail.value?.precision_product) return "采购人归属的当前店铺";
  if (detail.value?.local_qty_available) return "ASIN + Seller SKU，跨店";
  if (row.value && row.value.id > 0 && row.value.canSave !== false) {
    return "备货快照";
  }
  return "数据源未返回";
});

const fbaAvailable = computed(() => {
  if (detail.value) {
    return detail.value.fba_total_available
      ? detail.value.fba_breakdown.sellable
      : null;
  }
  return row.value?.fba ?? null;
});

const inventoryRefreshing = ref(false);
const liveInventory = ref<LiveFbaInventory | null>(null);
async function refreshInventory() {
  if (!detail.value || inventoryRefreshing.value || !hasExactIdentity.value)
    return;
  const target = detail.value;
  const key = identityKey.value;
  inventoryRefreshing.value = true;
  try {
    const fresh = unwrap<LiveFbaInventory>(
      await refreshFbaInventory({
        sid: identity.value.sid,
        asin: identity.value.asin,
        seller_sku: identity.value.sellerSku
      })
    );
    if (key !== identityKey.value || target !== detail.value) return;
    const sum = (a: number | null, b: number | null) =>
      a == null || b == null ? null : a + b;
    const current = sum(fresh.fba, fresh.reserved);
    target.fba_breakdown = {
      sellable: fresh.fba,
      reserved: fresh.reserved,
      reserved_fc_transfers: fresh.transfers,
      reserved_fc_processing: fresh.processing,
      reserved_customer_orders: fresh.customerOrders,
      inbound_working: fresh.fbaInboundWorking,
      inbound_shipped: fresh.fbaInboundShipped,
      inbound_receiving: fresh.fbaInboundReceiving,
      total_fulfillable: fresh.totalFulfillable,
      unsellable: fresh.unsellable,
      researching: fresh.researching
    };
    target.fba_total_available = true;
    target.fba_breakdown_complete = Object.values(target.fba_breakdown).every(
      value => value != null
    );
    target.fba_source = "lingxing_api";
    target.fba_scope = undefined;
    target.fba_current = target.fba_total = current;
    target.fba_inbound = sum(
      fresh.fbaInboundShipped,
      fresh.fbaInboundReceiving
    );
    target.fba_planned = fresh.fbaInboundWorking;
    target.covered_30d =
      !fresh.inventoryEvidence.shared && current != null && target.avg_30d > 0
        ? current / target.avg_30d
        : null;
    liveInventory.value = fresh;
    ElMessage.success("领星库存已刷新");
  } catch (error) {
    if (key === identityKey.value && target === detail.value)
      ElMessage.error(errorMessage(error, "刷新失败，保留原库存数据"));
  } finally {
    if (key === identityKey.value && target === detail.value)
      inventoryRefreshing.value = false;
  }
}

const fbaReserved = computed(() =>
  detail.value?.fba_total_available ? detail.value.fba_breakdown.reserved : null
);

const committedInbound = computed(() =>
  detail.value?.fba_total_available ? detail.value.fba_inbound : null
);

const plannedInbound = computed(() =>
  detail.value?.fba_total_available ? detail.value.fba_planned : null
);

const formalAdvice = computed(() => formalRestockAdvice(row.value));
const currentStockAdvice = computed(() => {
  const current = row.value;
  if (!current?.formalRestock)
    return current?.method || detail.value?.advice.stock || "未返回";
  const parts = [
    `${formalAdvice.value.conclusion}；${formalAdvice.value.reason}`
  ];
  for (const channel of ["空派", "卡航", "海派"]) {
    const quantity = current.formalRestock[`本地仓发${channel}`];
    if (typeof quantity === "number" && quantity > 0) {
      parts.push(`本地仓建议发${channel} ${formatNumber(quantity)} 件`);
    }
  }
  return parts.join("；");
});

const formalRate = computed(() => {
  const value = row.value?.formalRestock?.["销速/天"];
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
});
const stockCoverage = computed(() =>
  operatingCoverage(row.value, detail.value)
);
const totalCoverage = computed(() => totalInventoryCoverage(row.value));

const fbaSourceNote = computed(() => {
  if (liveInventory.value) return liveInventory.value.inventoryEvidence.note;
  const current = detail.value;
  if (current?.precision_product) {
    return (
      current.precision_product.inventoryEvidence?.note || "领星库存待核验"
    );
  }
  if (current?.fba_source === "fba_history_fallback") {
    return `当前快照缺失，使用 ${current.fba_scope?.sync_time} 的历史库存（非实时）。仅采用72小时内的最后一轮记录，发货前请核实。`;
  }
  if (!current || current.fba_breakdown_complete) return "";
  return "领星 FBA 快照未匹配当前店铺组 + ASIN + Seller SKU；没有借用其他库存池或陈旧 Listing 数量，库存数量与分项暂时未知。";
});

const fbaPoolNote = computed(() => {
  if (liveInventory.value)
    return `领星 API · 查询时间 ${liveInventory.value.inventoryEvidence.fetchedAt || "未返回"} · 仅刷新当前商品库存，备货建议仍按原快照`;
  const scope = detail.value?.fba_scope;
  if (!scope?.offer_attribution) return "";
  const warehouses = scope.warehouses.join("、") || "未标注仓库";
  const pool = scope.inventory_pool_shared ? "共享库存池" : "独立店铺库存";
  return `${pool} · ${warehouses} · ${scope.sync_time || "同步时间未知"} · 预留总量与子状态不强制配平`;
});

function unwrap<T>(response: any): T {
  return (response?.data ?? response) as T;
}

function errorMessage(reason: any, fallback: string) {
  return reason?.response?.data?.detail || reason?.message || fallback;
}

async function loadData() {
  salesTrendOpen.value = false;
  salesChartDays.value = 30;
  snapshotLoading.value = true;
  liveInventory.value = null;
  inventoryRefreshing.value = false;
  const sequence = ++requestSequence;
  stopAiPolling();
  aiStatus.value = { status: "idle" };
  aiBusy.value = false;
  keywords.value = null;
  lifecycle.value = null;
  lifecycleLoading.value = false;
  lifecycleError.value = false;
  detail.value = null;
  row.value = null;
  payload.value = null;
  // 身份切换先清掉上一个 offer 的分区数据；各分区按需重新读取。
  adsRequestSequence += 1;
  ads.value = null;
  adsLoading.value = false;
  adsVerifying.value = false;
  adsError.value = false;
  listingRequestSequence += 1;
  changesRequestSequence += 1;
  listingInfo.value = null;
  changes.value = null;
  listingLoading.value = false;
  changesLoading.value = false;
  listingError.value = false;
  changesError.value = false;
  if (!hasExactIdentity.value) {
    detail.value = null;
    payload.value = null;
    row.value = null;
    errors.value = ["缺少 SID、ASIN 或 Seller SKU，无法确定唯一店铺产品。"];
    snapshotLoading.value = false;
    loading.value = false;
    return;
  }

  loading.value = true;
  errors.value = [];
  const currentIdentity = { ...identity.value };
  const requestedIdentity = identityKey.value;
  const [detailResult, terminalResult] = await Promise.allSettled([
    fetchOpsProductDetail({
      sid: currentIdentity.sid,
      asin: currentIdentity.asin,
      sellerSku: currentIdentity.sellerSku
    }).then(async result => {
      if (sequence === requestSequence && requestedIdentity === identityKey.value) {
        const incoming = unwrap<RestockDetail>(result);
        await prefetchPublicImages([incoming.image_url, incoming.precision_product?.imageUrl, incoming.precision_product?.largeImageUrl]);
        if (sequence !== requestSequence || requestedIdentity !== identityKey.value) return result;
        detail.value = incoming;
        loading.value = false;
      }
      return result;
    }),
    fetchOpsTerminal({
      shop: currentIdentity.shop || undefined,
      search:
        currentIdentity.sellerSku ||
        currentIdentity.localSku ||
        currentIdentity.asin,
      action_asin: currentIdentity.asin,
      action_local_sku: currentIdentity.localSku || undefined,
      limit: 500,
      include_grade_changes: false
    })
  ]);

  if (sequence !== requestSequence || requestedIdentity !== identityKey.value) return;
  const nextErrors: string[] = [];
  let terminalRow: OpsProductRow | null = null;

  if (detailResult.status === "fulfilled") {
    detail.value = unwrap<RestockDetail>(detailResult.value);
  } else {
    detail.value = null;
    nextErrors.push(
      `库存与广告详情：${errorMessage(detailResult.reason, "加载失败")}`
    );
  }

  if (terminalResult.status === "fulfilled") {
    const incoming = unwrap<OpsTerminalPayload>(terminalResult.value);
    terminalRow =
      mergeProductRows(incoming).find(item =>
        isExactProduct(item, currentIdentity)
      ) || null;
    await prefetchPublicImages([terminalRow?.imageUrl, terminalRow?.largeImageUrl]);
    if (sequence !== requestSequence || requestedIdentity !== identityKey.value) return;
    payload.value = incoming;
    row.value = terminalRow;
    if (!row.value) {
      nextErrors.push(
        "每日快照中未找到完全一致的店铺产品；右侧不能安全记录运营判断。"
      );
    }
  } else {
    payload.value = null;
    row.value = null;
    nextErrors.push(
      `经营与动作快照：${errorMessage(terminalResult.reason, "加载失败")}`
    );
  }

  if (detail.value?.precision_product) {
    // 详情接口负责最新经营事实，工作台快照负责队列来源。两者合并后，进入
    // 产品详情仍能说明这条待判断来自推广、补货/发货、止损或普通备货建议。
    row.value = {
      ...detail.value.precision_product,
      weeklyPriority:
        terminalRow?.weeklyPriority ||
        detail.value.precision_product.weeklyPriority ||
        null,
      ...((terminalRow as any)?.queueState
        ? { queueState: (terminalRow as any).queueState }
        : {})
    };
    const missing = nextErrors.indexOf(
      "每日快照中未找到完全一致的店铺产品；右侧不能安全记录运营判断。"
    );
    if (missing >= 0) nextErrors.splice(missing, 1);
  }
  errors.value = nextErrors;
  if (row.value) {
    row.value.monthProfit = currentProfit.value;
    row.value.profitCny = currentUnitProfit.value;
    row.value.marginSource = "order_profit_sync";
    if (row.value.method?.includes("负毛利")) {
      row.value.method = "补货建议待复核（原估算负毛利）";
      row.value.suggestAir =
        row.value.suggestKahang =
        row.value.suggestSea =
        row.value.suggestTotal =
          undefined;
    }
  }
  if (!detail.value && !row.value) ElMessage.error("产品分析数据加载失败");
  snapshotLoading.value = false;
  loading.value = false;
  // 首屏只读本地快照；进入对应页签后才做一次在线核验，结果缓存 10 分钟。
  loadKeywords();
  void loadActiveSection();
}

function backToQueue() {
  const businessQuery = {
    state: queryText(route.query.returnState) || "pending",
    workspace: queryText(route.query.returnWorkspace) || "business",
    shop: queryText(route.query.returnShop) || "all",
    search: queryText(route.query.returnSearch) || undefined,
    operator: queryText(route.query.returnOperator) || "all",
    team: queryText(route.query.returnTeam) || "all",
    tag: queryText(route.query.returnTag) || undefined,
    restockSuggestion: queryText(route.query.returnRestockSuggestion) || undefined,
    executionView: queryText(route.query.returnExecutionView) || undefined,
    grade: queryText(route.query.returnGrade) || undefined,
    page: queryText(route.query.returnPage) || "1",
    size: queryText(route.query.returnSize) || "25"
  };
  if (queryText(route.query.returnPurchaseView) === "today") {
    router.push({
      path: "/amz/restock-workbench",
      query: {
        ...businessQuery,
        purchaseView: "today",
        restockDate: queryText(route.query.returnRestockDate) || undefined,
        restockRisk: queryText(route.query.returnRestockRisk) || undefined,
        restockView: queryText(route.query.returnRestockView) || undefined,
        restockAction: queryText(route.query.returnRestockAction) || undefined,
        restockShop: queryText(route.query.returnRestockShop) || undefined,
        restockOperator: queryText(route.query.returnRestockOperator) || undefined,
        restockSearch: queryText(route.query.returnRestockSearch) || undefined,
        restockPage: queryText(route.query.returnRestockPage) || undefined,
        restockSize: queryText(route.query.returnRestockSize) || undefined
      }
    });
    return;
  }
  const requestedPath = queryText(route.query.returnPath);
  const returnPath =
    requestedPath.startsWith("/") && !requestedPath.startsWith("//")
      ? requestedPath
      : "/amz/restock-workbench";
  router.push({
    path: returnPath,
    query: businessQuery
  });
}

const onlineListingUrl = computed(() => {
  const search =
    row.value?.localSku ||
    identity.value.localSku ||
    row.value?.sku ||
    identity.value.sellerSku ||
    identity.value.asin;
  return search
    ? `/listing-app/store-listings.html?search=${encodeURIComponent(search)}`
    : "";
});

const amazonUrl = computed(() =>
  amazonListingUrl({
    asin: row.value?.asin || identity.value.asin,
    shop: row.value?.shop || identity.value.shop
  })
);

const reviewCount = computed(() => {
  const raw = String(listingInfo.value?.online?.reviewNum || "").replace(
    /,/g,
    ""
  );
  const value = Number(raw);
  return Number.isFinite(value) && value > 0 ? Math.trunc(value) : 0;
});

const reviewRating = computed(() => {
  const value = Number(listingInfo.value?.online?.lastStar);
  return reviewCount.value > 0 && Number.isFinite(value) && value > 0
    ? value
    : null;
});

const reviewsUrl = computed(() =>
  amazonReviewUrl({
    asin: row.value?.asin || identity.value.asin,
    shop: row.value?.shop || identity.value.shop
  })
);

function openListing() {
  if (!onlineListingUrl.value) return;
  window.open(onlineListingUrl.value, "_blank", "noopener");
}

function formatNumber(value: number | null | undefined, digits = 0) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return Number(value).toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  });
}

interface PurchasePlanRow {
  plan_sn: string;
  sku: string;
  qty: number;
  create_time: string;
  creator: string;
  remark?: string;
  status_text: string;
}

const ads = ref<AdPayload | null>(null);
const adsLoading = ref(false);
const adsVerifying = ref(false);
const adsError = ref(false);
let adsRequestSequence = 0;

const keywords = ref<KeywordPayload | null>(null);
/** 产品旁只放前 6 个,更多进 Listing 分区;词太多会把身份信息挤下去 */
const topKeywords = computed(() =>
  keywords.value?.available ? (keywords.value.keywords || []).slice(0, 6) : []
);

const changes = ref<ChangesPayload | null>(null);
const listingInfo = ref<ListingInfoPayload | null>(null);
const offerLaunch = computed(
  () => detail.value?.launch ?? listingInfo.value?.launch ?? null
);
const launchDate = computed(() =>
  offerLaunch.value?.status && offerLaunch.value.status !== "unknown"
    ? offerLaunch.value.shelfDate || offerLaunch.value.firstAvailableAt
    : null
);
const launchDays = computed(() =>
  offerLaunch.value?.status && offerLaunch.value.status !== "unknown"
    ? offerLaunch.value.days
    : null
);
const currentStockRisk = computed(
  () => detail.value?.stock_risk_label || row.value?.risk
);
const listingLoading = ref(false);
const reviewsLoading = ref(false);
const publicReviewsSection = ref<HTMLElement | null>(null);
const listingError = ref(false);
const changesLoading = ref(false);
const changesError = ref(false);
let listingRequestSequence = 0;
let changesRequestSequence = 0;
const internalDecisionEvents = computed(() =>
  row.value
    ? decisionActionEvents(row.value, payload.value?.actionLogs || [])
    : []
);
const actionTimelineEvents = computed(() => {
  const seen = new Set<string>();
  return [...(changes.value?.events || []), ...internalDecisionEvents.value].filter(event => {
    if (!event.id) return true;
    if (seen.has(event.id)) return false;
    seen.add(event.id);
    return true;
  }).sort(
    (a, b) => String(b.date || "").localeCompare(String(a.date || ""))
  );
});
const internalHistoryLimit = ref(3);
const recentInternalEvents = computed(() => internalDecisionEvents.value.slice(0, internalHistoryLimit.value));
watch(identityKey, () => { internalHistoryLimit.value = 3; });
const actionRecordCount = computed(() => actionTimelineEvents.value.length);
const actionRecordSummary = computed(() => {
  const internalCount = internalDecisionEvents.value.length;
  if (changesLoading.value) {
    return internalCount
      ? `${internalCount} 条运营填写，其他记录读取中…`
      : "读取中…";
  }
  if (changesError.value && !actionTimelineEvents.value.length)
    return "读取失败";
  const counts = `${actionTimelineEvents.value.length} 条记录 · 运营填写 ${internalCount} 条`;
  return changesError.value ? `${counts}，部分来源读取失败` : counts;
});
const failedListingImageIds = ref<Set<string>>(new Set());
const listingImages = computed(() =>
  (listingInfo.value?.images.items || []).filter(
    item => !failedListingImageIds.value.has(item.id)
  )
);
const listingImageUrls = computed(() =>
  listingImages.value.map(item => localProductImage(item.url))
);
const listingMainImageCount = computed(
  () => listingImages.value.filter(item => item.imageType === "main").length
);
const listingArtworkImageCount = computed(
  () => listingImages.value.filter(item => item.imageType === "artwork").length
);
function hideUnavailableListingImage(id: string) {
  failedListingImageIds.value = new Set([...failedListingImageIds.value, id]);
}
function listingImageLabel(
  item: { imageType: string; isPrimary: boolean },
  index: number
) {
  const kind = item.imageType === "artwork" ? "美工图" : "商品图";
  return `${kind} ${index + 1}${item.isPrimary ? " · 主图" : ""}`;
}
const listingCopySource = ref("liveCopy");
const listingCopyOptions = computed(() =>
  [
    {
      value: "liveCopy",
      label: "Amazon 在线文案",
      copy: listingInfo.value?.liveCopy
    },
    {
      value: "verifiedCopy",
      label: "历史核验文案",
      copy: listingInfo.value?.verifiedCopy
    },
    {
      value: "workspaceCopy",
      label: "工作台草稿",
      copy: listingInfo.value?.workspaceCopy
    }
  ].filter(item => item.copy)
);
const selectedListingCopy = computed(
  () =>
    listingCopyOptions.value.find(
      item => item.value === listingCopySource.value
    ) || listingCopyOptions.value[0]
);
watch(identityKey, () => {
  listingCopySource.value = "liveCopy";
});
const listingAnalysis = computed(() =>
  aiSections.value.find(section => section.title === "Listing核对")
);
const copyTitlesDiffer = computed(() => {
  const info = listingInfo.value;
  return Boolean(
    info?.verifiedCopy?.title &&
      ((info.online?.title && info.online.title !== info.verifiedCopy.title) ||
        (info.workspaceCopy?.title &&
          info.workspaceCopy.title !== info.verifiedCopy.title))
  );
});

async function loadListingInfo(verifyLive = false, refreshReviews = false) {
  const sequence = ++listingRequestSequence;
  const requestedIdentity = identityKey.value;
  const id = identity.value;
  const asin = row.value?.asin || id.asin;
  if (!asin || !id.sid || !id.sellerSku) {
    listingInfo.value = null;
    return;
  }
  listingLoading.value = true;
  listingError.value = false;
  try {
    const result = await fetchListingInfo({
      asin,
      sid: id.sid,
      sellerSku: id.sellerSku,
      localSku: row.value?.localSku || id.localSku,
      verifyLive,
      refreshReviews
    });
    if (
      sequence !== listingRequestSequence ||
      requestedIdentity !== identityKey.value
    )
      return;
    const incoming = unwrap<ListingInfoPayload>(result);
    await prefetchPublicImages(incoming.images?.items?.map(item => item.url) || []);
    if (sequence !== listingRequestSequence || requestedIdentity !== identityKey.value) return;
    if (refreshReviews && listingInfo.value) {
      listingInfo.value = {
        ...listingInfo.value,
        reviewInsights: incoming.reviewInsights,
        publicReviews: incoming.publicReviews
      };
    } else {
      listingInfo.value = {
        ...incoming,
        reviewInsights:
          incoming.reviewInsights?.status === "not_checked"
            ? listingInfo.value?.reviewInsights || incoming.reviewInsights
            : incoming.reviewInsights,
        publicReviews:
          incoming.publicReviews?.status === "not_checked"
            ? listingInfo.value?.publicReviews || incoming.publicReviews
            : incoming.publicReviews
      };
    }
    failedListingImageIds.value = new Set();
    if (verifyLive && !refreshReviews) {
      // Publish online copy/images first; translation must not block the source.
      void fetchListingInfo({
        asin,
        sid: id.sid,
        sellerSku: id.sellerSku,
        localSku: row.value?.localSku || id.localSku,
        verifyLive: true,
        translateCn: true
      })
        .then(response => {
          if (
            sequence !== listingRequestSequence ||
            requestedIdentity !== identityKey.value ||
            !listingInfo.value
          )
            return;
          const translated = unwrap<ListingInfoPayload>(response);
          for (const key of [
            "liveCopy",
            "verifiedCopy",
            "workspaceCopy"
          ] as const) {
            const current = listingInfo.value[key];
            if (current && translated[key]?.translationCn) {
              current.translationCn = translated[key].translationCn;
            }
          }
        })
        .catch(() => {
          if (
            sequence === listingRequestSequence &&
            requestedIdentity === identityKey.value
          ) {
            ElMessage.warning("中文翻译未完成，已保留原文和图片");
          }
        });
    }
  } catch {
    if (
      sequence !== listingRequestSequence ||
      requestedIdentity !== identityKey.value
    )
      return;
    listingError.value = true;
  } finally {
    if (sequence === listingRequestSequence) listingLoading.value = false;
  }
}

async function loadAmazonReviews() {
  if (
    reviewsLoading.value ||
    listingLoading.value ||
    !hasExactIdentity.value ||
    reviewCount.value <= 0
  )
    return;
  reviewsLoading.value = true;
  try {
    await loadListingInfo(true, true);
    const reviews = listingInfo.value?.publicReviews;
    if (reviews?.status === "available" && reviews.reviews.length) {
      const translated = reviews.reviews.filter(
        review => review.translationCn?.status === "translated"
      ).length;
      ElMessage.success(
        `已获取 ${reviews.reviews.length} 条评论${translated ? `，已翻译 ${translated} 条` : "；中文翻译未返回"}`
      );
    } else {
      ElMessage.warning(reviews?.detail || "本次没有获取到可展示的逐条评论");
    }
    await nextTick();
    publicReviewsSection.value?.scrollIntoView({
      behavior: "smooth",
      block: "start"
    });
  } finally {
    reviewsLoading.value = false;
  }
}

async function loadChanges(verifyLive = false) {
  const sequence = ++changesRequestSequence;
  const requestedIdentity = identityKey.value;
  const id = identity.value;
  const asin = row.value?.asin || id.asin;
  if (!asin || !id.sid || !id.sellerSku) {
    changes.value = null;
    return;
  }
  changesLoading.value = true;
  changesError.value = false;
  try {
    const result = await fetchOfferChanges({
      asin,
      sid: id.sid,
      sellerSku: id.sellerSku,
      localSku: row.value?.localSku || id.localSku,
      verifyLive
    });
    if (
      sequence !== changesRequestSequence ||
      requestedIdentity !== identityKey.value
    )
      return;
    changes.value = unwrap<ChangesPayload>(result);
  } catch {
    if (
      sequence !== changesRequestSequence ||
      requestedIdentity !== identityKey.value
    )
      return;
    changesError.value = true;
    if (changes.value) ElMessage.warning("记录更新失败，已保留上次结果");
  } finally {
    if (sequence === changesRequestSequence) changesLoading.value = false;
  }
}

async function loadKeywords() {
  const sequence = requestSequence;
  const requestedIdentity = identityKey.value;
  const id = identity.value;
  const asin = row.value?.asin || id.asin;
  if (!asin || !id.sid) {
    keywords.value = null;
    return;
  }
  try {
    const result = await fetchOfferKeywords({ asin, sid: id.sid });
    if (sequence !== requestSequence || requestedIdentity !== identityKey.value)
      return;
    keywords.value = result;
  } catch {
    if (sequence !== requestSequence || requestedIdentity !== identityKey.value)
      return;
    keywords.value = null;
  }
}

/** 34971 → 3.5万,产品头部放不下完整数字 */
function formatCompact(v: number) {
  if (v >= 10000) return `${(v / 10000).toFixed(1)}万`;
  return String(v);
}

const lifecycle = ref<LifecyclePayload | null>(null);
const lifecycleLoading = ref(false);
const lifecycleError = ref(false);
const salesChartDays = ref<30 | 90>(30);
const salesTrendOpen = ref(false);

/** 只显示已到达的锚点;未到达的点在时间轴上留空位但不给日期 */
const lifecycleNodes = computed(() => lifecycle.value?.nodes || []);

const lifecycleDurations = computed(() => {
  const d = lifecycle.value?.durations || {};
  return Object.entries(d).filter(([, v]) => v != null) as [string, number][];
});

async function loadLifecycle() {
  const sequence = requestSequence;
  const requestedIdentity = identityKey.value;
  const id = identity.value;
  const sku = row.value?.localSku || id.localSku;
  if (!id.sid || !id.asin || !id.sellerSku || !sku) {
    lifecycle.value = null;
    return;
  }
  lifecycleLoading.value = true;
  lifecycleError.value = false;
  try {
    const result = await fetchOfferLifecycle({
      asin: id.asin,
      sid: id.sid,
      localSku: sku,
      sellerSku: id.sellerSku
    });
    if (sequence !== requestSequence || requestedIdentity !== identityKey.value)
      return;
    lifecycle.value = result;
  } catch {
    if (sequence !== requestSequence || requestedIdentity !== identityKey.value)
      return;
    lifecycle.value = null;
    lifecycleError.value = true;
  } finally {
    if (sequence === requestSequence && requestedIdentity === identityKey.value)
      lifecycleLoading.value = false;
  }
}

const adWindows = computed(() => {
  const w = ads.value?.windows;
  if (!w) return [];
  return [
    w.d7 ? { label: "近 7 天", ...w.d7 } : null,
    w.d30 ? { label: "近 30 天", ...w.d30 } : null
  ].filter(Boolean) as ({ label: string } & NonNullable<typeof w.d7>)[];
});

/** 明细倒序:最近的在最上面 */
const adSeriesDesc = computed(() => [...(ads.value?.series || [])].reverse());
const adHistoryPage = ref(1);
const AD_HISTORY_PAGE_SIZE = 7;
const adHistoryRows = computed(() =>
  adSeriesDesc.value.slice(
    (adHistoryPage.value - 1) * AD_HISTORY_PAGE_SIZE,
    adHistoryPage.value * AD_HISTORY_PAGE_SIZE
  )
);
watch(adSeriesDesc, () => {
  adHistoryPage.value = 1;
});
const adCampaigns = computed(() => ads.value?.campaigns || []);
const adSources = computed(() => ads.value?.sources || []);
const adMetricsAvailable = computed(() =>
  Boolean(ads.value?.metricsAvailable ?? ads.value?.available)
);

function adSourceStatusText(status: string) {
  return (
    {
      matched: "已匹配",
      no_match: "未匹配",
      not_checked: "未在线核对",
      not_applicable: "无法精确核对",
      partial: "部分匹配",
      verified: "已在线确认",
      mismatch: "身份不一致",
      not_found: "在线未找到",
      unavailable: "本次不可用"
    }[status] || "状态未知"
  );
}

function adSourceTone(status: string) {
  if (["matched", "verified"].includes(status)) return "ok";
  if (["mismatch", "not_found"].includes(status)) return "danger";
  if (["no_match", "partial", "unavailable"].includes(status)) return "warn";
  return "muted";
}

function campaignStateTone(state: string) {
  const value = String(state || "").toLowerCase();
  if (value.includes("enable") || value.includes("启用")) return "ok";
  if (value.includes("pause") || value.includes("暂停")) return "warn";
  if (value.includes("archive") || value.includes("归档")) return "muted";
  return "muted";
}

function campaignStateText(state: string) {
  const value = String(state || "").toLowerCase();
  if (value.includes("enable")) return "已启用";
  if (value.includes("pause")) return "已暂停";
  if (value.includes("archive")) return "已归档";
  if (value.includes("delete")) return "已删除";
  return state || "未知";
}

function campaignIsInactive(state: string) {
  const value = String(state || "").toLowerCase();
  return [
    "pause",
    "archive",
    "delete",
    "disable",
    "end",
    "暂停",
    "归档",
    "删除",
    "停用",
    "结束"
  ].some(token => value.includes(token));
}

const adCampaignConclusion = computed(() => {
  const campaigns = adCampaigns.value;
  if (!campaigns.length) return null;
  const inactive = campaigns.filter(item => campaignIsInactive(item.state));
  const enabled = campaigns.filter(
    item => campaignStateTone(item.state) === "ok"
  );
  const liveChecked = campaigns.some(
    item =>
      item.stateSource === "lingxing_api" ||
      item.stateSource === "amazon_ads_api"
  );
  const evidence = liveChecked ? "广告接口在线核验" : "最新本地活动快照";
  if (inactive.length === campaigns.length) {
    return {
      tone: "warn",
      title: adMetricsAvailable.value
        ? "近 30 天有广告历史，当前没有活动在投放"
        : "已找到关联活动，当前没有活动在投放",
      detail: `${evidence}显示：${inactive.length} 个关联活动均已暂停或归档。`
    };
  }
  if (enabled.length) {
    return {
      tone: "ok",
      title: `${enabled.length} 个广告活动层处于启用状态`,
      detail: `${evidence}；实际能否投放还要同时满足广告组和商品广告层可用。`
    };
  }
  return {
    tone: "muted",
    title: "已找到关联活动，当前投放状态尚不能完全确认",
    detail: `${evidence}存在未知或混合状态，请查看下方分层状态。`
  };
});

const currentAdAdvice = computed(() => {
  const base = detail.value?.advice.ad || "未返回";
  if (
    adCampaigns.value.length > 0 &&
    adCampaigns.value.every(item => campaignIsInactive(item.state))
  ) {
    return "广告已暂停；先处理缺货风险，再评估是否恢复";
  }
  return base;
});

type DecisionAdviceKind = "stock" | "price" | "ads";

function decisionAdviceTone(kind: DecisionAdviceKind, value?: string | null) {
  const text = String(value || "");
  if (!text || text.includes("未返回")) return "tone-muted";
  if (kind === "ads" && /(已暂停|已关闭|已归档)/.test(text)) {
    return "tone-success";
  }
  if (kind === "stock" && /(紧急|断货|缺货)/.test(text)) {
    return "tone-danger";
  }
  if (kind === "price" && /(上调|下调|观察|延缓)/.test(text)) {
    return "tone-warning";
  }
  return "tone-brand";
}

const adsOnlineChecked = computed(() =>
  adSources.value.some(
    source =>
      ["amazon_ads_api", "lingxing_api", "amazon_sp_api"].includes(
        source.key
      ) && source.status !== "not_checked"
  )
);

function campaignStateScope(campaign: AdCampaignEvidence) {
  if (campaign.stateSource === "lingxing_api") return "领星活动状态";
  if (campaign.stateSource === "amazon_ads_api") return "Amazon Ads 在线状态";
  return campaign.stateLevel === "campaign" ? "活动状态" : "商品广告状态";
}

async function loadAds(verifyLive = false) {
  const id = identity.value;
  if (!id.sid || !id.asin || !id.sellerSku) {
    ads.value = null;
    return;
  }
  const sequence = ++adsRequestSequence;
  const isInitialLoad = !ads.value;
  if (verifyLive) {
    adsVerifying.value = true;
    if (isInitialLoad) {
      adsLoading.value = true;
      adsError.value = false;
    }
  } else {
    adsLoading.value = true;
    adsError.value = false;
  }
  try {
    const result = await fetchOfferAds(
      { asin: id.asin, sid: id.sid, sellerSku: id.sellerSku },
      30,
      verifyLive
    );
    if (sequence !== adsRequestSequence) return;
    ads.value = result;
  } catch {
    if (sequence !== adsRequestSequence) return;
    if (verifyLive) {
      if (isInitialLoad) adsError.value = true;
      ElMessage.warning(
        isInitialLoad
          ? "广告数据与在线状态核对未完成"
          : "在线核对未完成，已保留本地广告数据"
      );
    } else {
      ads.value = null;
      adsError.value = true;
    }
  } finally {
    if (sequence === adsRequestSequence) {
      adsLoading.value = false;
      adsVerifying.value = false;
    }
  }
}

async function loadActiveSection() {
  const section = activeSection.value;
  const sequence = requestSequence;
  if (!hasExactIdentity.value) return;
  if (section === "ai" || section === "ads" || section === "listing") {
    void pollAiOnce().then(() => {
      if (sequence === requestSequence && aiStatus.value.status === "running")
        ensureAiPolling();
    });
  }
  if (section === "ads" && !adsLoading.value && !adsOnlineChecked.value) {
    if (!ads.value) await loadAds(false);
    if (sequence !== requestSequence || activeSection.value !== section) return;
    if (!adsOnlineChecked.value) await loadAds(true);
  }
  if (
    section === "listing" &&
    !listingLoading.value &&
    (!listingInfo.value || listingInfo.value.liveCopyStatus === "not_checked")
  ) {
    await loadListingInfo(true);
  }
  if (section === "lifecycle" && !lifecycle.value && !lifecycleLoading.value)
    void loadLifecycle();
  if (section === "actions" && !changes.value && !changesLoading.value)
    void loadChanges();
}
watch(activeSection, loadActiveSection);

function formatMoneyPlain(value: number | null | undefined) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return Number(value).toLocaleString("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  });
}

function formatPercent(value: number | null | undefined) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return `${(Number(value) * 100).toFixed(1)}%`;
}

/** 销速悬浮:与队列同一套说明,强调门户不另算,口径来自建议备货表快照。 */
function rateExplain() {
  const r = row.value;
  const rate = r?.rate ?? detail.value?.avg_30d;
  if (rate == null) return "备货快照未返回销速";
  const lines = [
    `销速 ${formatNumber(rate, 2)} 件/天`,
    "来源:建议备货表同一份快照(restock daily_sales),门户不另算"
  ];
  if (r?.rateWindow) lines.push(`采用窗口:${r.rateWindow}`);
  if (r?.rateSource) lines.push(`销速口径:${r.rateSource}`);
  const windows = [
    r?.s7 != null ? `近7天 ${r.s7} 件` : "",
    r?.s14 != null ? `近14天 ${r.s14} 件` : "",
    r?.s30 != null ? `近30天 ${r.s30} 件` : "",
    r?.s90 != null ? `近90天 ${r.s90} 件` : ""
  ].filter(Boolean);
  if (windows.length) lines.push(`销量:${windows.join(" · ")}`);
  return lines.join("\n");
}

function formatQuantity(value: number | null | undefined) {
  const formatted = formatNumber(value);
  return formatted === "—" ? formatted : `${formatted} 件`;
}

function formatMoney(value: number | null | undefined) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return `¥${Number(value).toLocaleString("zh-CN", {
    maximumFractionDigits: 0
  })}`;
}

function formatSitePrice(value: number | null | undefined) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return Number(value).toLocaleString("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2
  });
}

function formatDate(value?: string | null) {
  return value ? String(value).slice(0, 10) : "—";
}

function formatRisk(value?: string | null) {
  const raw = String(value || "").trim();
  if (!raw) return "当前接口未返回";
  const labels: Record<string, string> = {
    oos: "缺货风险",
    stockout: "缺货风险",
    overstock: "库存偏高",
    normal: "暂无明显库存风险",
    unknown: "覆盖天数待观察",
    // 备货快照的四档库存风险(stock_days 阈值 7/15/30),别把英文原值漏给运营
    critical: "紧急（可售不足 7 天）",
    warning: "偏紧（可售不足 15 天）",
    watch: "关注（可售不足 30 天）",
    safe: "安全（可售 30 天以上）"
  };
  return labels[raw.toLowerCase()] || raw;
}

function riskTone(value?: string | null) {
  const raw = String(value || "")
    .trim()
    .toLowerCase();
  if (
    ["critical", "oos", "stockout", "暂无可售库存", "已断货", "紧急"].includes(
      raw
    )
  )
    return "v-neg";
  if (
    [
      "warning",
      "watch",
      "偏紧",
      "关注",
      "缺货风险",
      "关注补货",
      "库存待核实",
      "可售库存待核实"
    ].includes(raw)
  )
    return "v-warn";
  return "";
}

/**
 * ACOS 分档 —— 对齐店铺经营页广告块的既有档位(≥45% 高风险 / ≥25% 观察 / >0 正常),
 * 同一指标在所有页面同一套颜色。
 */
function acosClass(v: number | null | undefined) {
  if (v == null || !Number.isFinite(Number(v))) return "";
  const n = Number(v);
  if (n >= 0.45) return "v-neg";
  if (n >= 0.25) return "v-warn";
  return n > 0 ? "v-pos" : "";
}

function shippingStatus(value: RestockDetail["shipping"][number]) {
  return value.status_label || value.sp_current_node || "状态未返回";
}

watch(identityKey, loadData, { immediate: true });
</script>

<template>
  <div v-loading="loading" class="product-detail-page" :inert="purchaseBusy || shippingBusy || undefined">
    <PageHeader
      title="产品分析"
      :subtitle="`${identity.shop || '店铺未返回'} · ${displaySku || 'SKU 未返回'}`"
    >
      <PurchaseCart :default-operator="row?.operator || ''" :operator-options="row?.operator ? [row.operator] : []"
        @busy-change="purchaseBusy = $event" @updated="purchaseLogisticsRef?.reload()" />
      <ShippingCart :default-operator="row?.operator || ''" :operator-options="row?.operator ? [row.operator] : []" @busy-change="shippingBusy = $event" />
      <el-button class="studio-ghost" :icon="ArrowLeft" @click="backToQueue"
        >返回工作台</el-button
      >
      <el-button
        class="studio-ghost"
        :icon="Refresh"
        :loading="loading"
        @click="loadData"
        >刷新</el-button
      >
    </PageHeader>

    <div class="boundary-note">
      <span
        >“保存内部判断”仅保存内部建议，不会执行领星采购、发货或广告动作。</span
      >
    </div>

    <div v-if="errors.length" class="data-errors" role="alert">
      <strong>部分数据不可用</strong>
      <span v-for="item in errors" :key="item">{{ item }}</span>
    </div>

    <EmptyState
      v-if="!hasExactIdentity"
      icon="ri/error-warning-line"
      title="无法确定唯一产品"
      description="请从产品经营工作台点击“分析”，以携带 SID、ASIN 和 Seller SKU。"
    >
      <el-button class="studio-primary" @click="backToQueue"
        >返回工作台</el-button
      >
    </EmptyState>

    <template v-else>
      <section class="product-summary">
        <a
          v-if="displayImage && amazonUrl"
          class="product-image-link"
          :href="amazonUrl"
          target="_blank"
          rel="noopener"
          title="点击图片，在新窗口打开亚马逊商品页"
          aria-label="查看亚马逊商品前台（新窗口打开）"
        >
          <img :src="localProductImage(displayImage, true)" alt="" />
          <span class="product-front-link-label">查看前台 ↗</span>
        </a>
        <div v-else class="product-image-empty">
          {{ (displaySku || "?").slice(0, 1) }}
        </div>
        <div class="product-title-block">
          <h3>{{ displayName }}</h3>
          <dl class="product-facts product-business-facts">
            <div>
              <dt>店铺</dt>
              <dd>{{ row?.shop || identity.shop || "—" }}</dd>
            </div>
            <div>
              <dt>负责人</dt>
              <dd>{{ row?.operator || "—" }}</dd>
            </div>
          </dl>
          <dl class="product-facts product-identity-facts">
            <div>
              <dt>本地 SKU</dt>
              <dd>{{ row?.localSku || identity.localSku || "—" }}</dd>
            </div>
            <div>
              <dt>Seller SKU</dt>
              <dd>{{ row?.sku || identity.sellerSku || "—" }}</dd>
            </div>
            <div>
              <dt>ASIN</dt>
              <dd>{{ row?.asin || identity.asin }}</dd>
            </div>
            <div>
              <dt>SID</dt>
              <dd>{{ row?.sid || identity.sid }}</dd>
            </div>
          </dl>
          <!-- 流量词:Sorftime 反查,按月搜索量排序取前 6;未覆盖时如实说明 -->
          <div v-if="topKeywords.length" class="kw-row">
            <span class="kw-label">流量词</span>
            <span
              v-for="k in topKeywords"
              :key="k.keyword"
              class="kw-chip"
              :title="`月搜索量 ${k.monthlySearchVolume ?? '—'}｜${k.exposurePosition || '曝光位未返回'}${k.organicPosition ? '｜' + k.organicPosition : ''}`"
            >
              {{ k.keyword }}
              <b v-if="k.monthlySearchVolume != null">{{
                formatCompact(k.monthlySearchVolume)
              }}</b>
            </span>
            <small v-if="keywords?.snapshotDate"
              >取自 {{ keywords.snapshotDate }}</small
            >
          </div>
          <div v-else-if="keywords && !keywords.available" class="kw-row">
            <span class="kw-label">流量词</span>
            <small>{{ keywords.note || "暂未反查" }}</small>
          </div>
          <OperatorKeywords
            :key="`${identity.sid}:${identity.asin}:${identity.sellerSku}`"
            :sid="identity.sid"
          />
        </div>
        <div class="summary-status">
          <PersonalTags
            v-if="hasExactIdentity"
            :key="`${identity.sid}:${identity.asin}:${identity.sellerSku}`"
            :sid="identity.sid"
            :asin="identity.asin"
            :seller-sku="identity.sellerSku"
          />
          <span
            v-if="row"
            :class="[
              'state-chip',
              `state-${productState(row, stateActionLogs)}`
            ]"
          >
            {{
              row.formalRestock
                ? "正式备货已接入"
                : stateLabel(productState(row, stateActionLogs))
            }}
          </span>
          <span :class="['grade-chip', `grade-${gradeTone}`]"
            >{{
              row?.gradeSource === "temporary_default" ? "临时等级" : "等级"
            }}
            {{ row?.grade || "—" }}</span
          >
          <span
            :class="[
              'grade-chip',
              offerLaunch?.status === 'new' ? 'grade-success' : 'grade-muted'
            ]"
            >{{
              offerLaunch?.status === "new"
                ? "新品 · 30天观察期"
                : offerLaunch?.status === "selling"
                  ? "非新品"
                  : "新品状态待核实"
            }}</span
          >
          <small
            >快照 {{ row?.snapshotDate || payload?.snapshotDate || "—" }}</small
          >
        </div>
      </section>

      <div class="product-layout">
        <main class="analysis-panel">
          <nav class="section-tabs" aria-label="产品分析分区">
            <button
              v-for="item in sections"
              :key="item.key"
              type="button"
              :class="{ active: activeSection === item.key }"
              @click="activeSection = item.key"
            >
              {{ item.label }}
              <b v-if="item.key === 'actions'">{{
                changesLoading && !actionRecordCount
                  ? "…"
                  : changesError && !actionRecordCount
                    ? "—"
                    : actionRecordCount
              }}</b>
            </button>
          </nav>

          <section
            v-if="activeSection === 'business'"
            class="section-content compact-business"
          >
            <NoticeBar
              v-if="overviewObservation"
              tone="warning"
              :title="overviewObservation.label"
              :description="[overviewObservation.review, overviewObservation.evidence, ...overviewObservation.reasons].filter(Boolean).join('；')"
            />
            <NoticeBar
              v-if="overviewRisk"
              class="overview-risk"
              :tone="overviewRisk.tone"
              :title="overviewRisk.key === 'supply-gap' ? overviewRisk.label.replace('假设今天发出，', '') : overviewRisk.shortLabel"
              :description="overviewRisk.key === 'supply-gap' ? '假设今天发出 · 仍需关注到货衔接' : overviewRisk.label"
            />
            <div class="overview-block overview-results">
              <header class="section-head">
                <h4>销量与利润</h4>
                <span v-if="row?.salesSource === 'listing'">
                  Listing 同步：{{ row.listingSyncedAt || "时间未返回" }}
                </span>
              </header>
              <MetricGrid plain class="business-focus-grid">
                <MetricCard label="近 30 天销量" :value="formatNumber(detail?.sales_30d)" unit="件" />
                <MetricCard label="近 30 天利润（人民币）" :value="formatMoney(currentProfit)"
                  :caption="!profitEvidence?.available ? '订单利润未取得' : undefined"
                  :tone="currentProfit != null && currentProfit < 0 ? 'danger' : 'default'" />
                <MetricCard label="FBA现货覆盖"
                  :value="snapshotLoading ? '读取中' : formatNumber(overviewInventory?.immediateCoverageDays, 1)" unit="天"
                  :caption="overviewCoverageCaption" />
                <MetricCard label="当前售价（站点币）"
                  :value="row && row.price > 0 ? formatSitePrice(row.price) : '—'" :unit="row?.currency" />
              </MetricGrid>
              <div class="overview-inline-facts">
                <span>近 7 天 <strong>{{ formatNumber(detail?.sales_7d) }} 件</strong></span>
                <span>近 14 天 <strong>{{ formatNumber(detail?.sales_14d) }} 件</strong></span>
                <span :title="row?.sales90Note">近 90 天 <strong>{{ formatNumber(detail?.sales_90d) }} 件</strong></span>
              </div>
            </div>
            <div class="overview-block overview-inventory">
              <div class="section-head">
                <h4>库存与采购</h4>
                <div class="inventory-actions">
                  <ArrivalCompensation
                    :identity="{ sid: identity.sid, asin: identity.asin, seller_sku: identity.sellerSku }"
                    :disabled="!detail || !hasExactIdentity"
                  />
                  <el-button
                    class="studio-ghost"
                    :icon="Refresh"
                    :loading="inventoryRefreshing"
                    :disabled="!detail || !hasExactIdentity"
                    @click="refreshInventory"
                    >刷新领星库存</el-button
                  >
                </div>
              </div>
              <div v-if="fbaSourceNote" class="boundary-note section-boundary">
                <strong>{{
                  liveInventory
                    ? "领星最新库存"
                    : detail?.fba_source === "fba_history_fallback"
                      ? "历史库存兜底"
                      : row?.inventoryEvidence?.available
                        ? "库存口径"
                        : "FBA 证据不完整"
                }}</strong>
                <span>{{ fbaSourceNote }}</span>
              </div>
              <MetricGrid class="inventory-focus-grid">
                <MetricCard
                  label="FBA 可售"
                  :value="formatNumber(fbaAvailable)"
                  unit="件"
                  tone="warning"
                />
                <MetricCard
                  label="已发在途 + 入库中"
                  :value="formatNumber(committedInbound)"
                  unit="件"
                  tone="brand"
                />
                <MetricCard
                  label="FBA 预留"
                  :value="formatNumber(fbaReserved)"
                  unit="件"
                />
                <MetricCard
                  label="计划入库"
                  :value="formatNumber(plannedInbound)"
                  unit="件"
                />
              </MetricGrid>
              <dl class="fact-grid compact-grid inventory-context-grid">
                <div class="inventory-local">
                  <dt>本地库存（{{ localStockScope }}）</dt>
                  <dd>{{ formatQuantity(localStock) }}</dd>
                </div>
                <div class="inventory-local">
                  <dt>{{ arrivedAllocation.valid ? '采购未签收' : '采购来源待核' }}</dt>
                  <dd>
                    {{ formatQuantity(unsignedPurchase) }}
                  </dd>
                </div>
                <div class="inventory-local">
                  <dt>已签收未入库（可分配）</dt>
                  <dd>{{ formatQuantity(arrivedAllocation.valid ? arrivedAllocation.allocation?.availableSigned : null) }}</dd>
                </div>
                <div class="inventory-fba">
                  <dt>FBA · 待调仓</dt>
                  <dd>
                    {{
                      formatQuantity(detail?.fba_breakdown?.reserved_fc_transfers)
                    }}
                  </dd>
                </div>
                <div class="inventory-fba">
                  <dt>FBA · 仓库处理中</dt>
                  <dd>
                    {{
                      formatQuantity(
                        detail?.fba_breakdown?.reserved_fc_processing
                      )
                    }}
                  </dd>
                </div>
                <div class="inventory-fba">
                  <dt>FBA · 客户订单预留</dt>
                  <dd>
                    {{
                      formatQuantity(
                        detail?.fba_breakdown?.reserved_customer_orders
                      )
                    }}
                  </dd>
                </div>
              </dl>
              <VariantFamily
                :sid="identity.sid"
                :asin="identity.asin"
                :seller-sku="identity.sellerSku"
                :shop="row?.shop || identity.shop || ''"
              />
            </div>
            <details
              v-if="identity.sid && identity.asin && identity.sellerSku"
              class="overview-fold"
              :open="salesTrendOpen"
              @toggle="salesTrendOpen = ($event.target as HTMLDetailsElement).open"
            >
              <summary><strong>近 {{ salesChartDays }} 天逐日销量</strong></summary>
              <div v-if="salesTrendOpen" class="daily-trend-block">
                <div class="daily-trend-head">
                  <div class="trend-range-switch" aria-label="销量时间范围">
                    <button
                      v-for="days in [30, 90] as const"
                      :key="days"
                      type="button"
                      :class="{ active: salesChartDays === days }"
                      @click="salesChartDays = days"
                    >
                      {{ days }} 天
                    </button>
                  </div>
                  <small
                    >灰底 = FBA 断货 · 灰虚竖线 = 已记录的内部动作 · 精确到当前
                    offer；库存回升不推断为到货</small
                  >
                </div>
                <DailySalesChart
                  :sid="identity.sid"
                  :asin="identity.asin"
                  :seller-sku="identity.sellerSku"
                  :height="240"
                  :days="salesChartDays"
                  :events="chartEvents"
                  show-events
                />
              </div>
            </details>
            <div class="overview-block">
              <header class="section-head overview-evidence-head">
                <h4>链接转化（近 30 天）</h4>
                <span :title="detail?.overview?.conversion.note">
                  {{ detail?.overview?.conversion.available ? `店铺 + 子ASIN · 截至 ${detail.overview.conversion.periodEnd || '日期未取得'}` : '链接转化数据未取得' }}
                </span>
              </header>
              <MetricGrid plain class="overview-evidence-grid">
                <MetricCard label="链接转化率" :value="formatPercent(detail?.overview?.conversion.rate)" />
                <MetricCard label="会话数" :value="formatNumber(detail?.overview?.conversion.sessions)" />
                <MetricCard label="已订购商品数量" :value="formatNumber(detail?.overview?.conversion.unitsOrdered)" unit="件" />
                <MetricCard label="浏览量" :value="formatNumber(detail?.overview?.conversion.pageViews)" />
              </MetricGrid>
            </div>
            <div class="overview-block">
              <header class="section-head overview-evidence-head">
                <h4>广告摘要（近 30 天）</h4>
                <span :class="{ 'overview-history': overviewAdHistory }" :title="detail?.overview?.ads.note">
                  {{ detail?.overview?.ads.available ? `${overviewAdHistory ? '历史数据 · ' : ''}截至 ${overviewAdDate || '日期未取得'}` : '广告数据未取得' }}
                </span>
              </header>
              <MetricGrid plain class="overview-evidence-grid">
                <MetricCard label="ACOS" :value="formatPercent(detail?.overview?.ads.acos)" />
                <MetricCard label="广告花费（站点币）" :value="formatMoneyPlain(detail?.overview?.ads.cost)" :unit="row?.currency" />
                <MetricCard label="广告销售额（站点币）" :value="formatMoneyPlain(detail?.overview?.ads.sales)" :unit="row?.currency" />
                <MetricCard label="CTR" :value="formatPercent(detail?.overview?.ads.ctr)" />
              </MetricGrid>
              <div class="overview-inline-facts">
                <span>曝光 <strong>{{ formatNumber(detail?.overview?.ads.impressions) }}</strong></span>
                <span>点击 <strong>{{ formatNumber(detail?.overview?.ads.clicks) }}</strong></span>
              </div>
            </div>
            <details class="overview-fold">
              <summary>
                <strong>评价与排名</strong>
                <span>评论 {{ formatNumber(detail?.overview?.listing.reviewCount) }} · 评分 {{ formatNumber(detail?.overview?.listing.rating, 1) }} · 大类 BSR {{ detail?.overview?.listing.categoryRank || '—' }} · 小类 BSR {{ formatNumber(detail?.overview?.listing.subCategoryRank) }}</span>
              </summary>
              <p class="metric-source-note">{{ detail?.overview?.listing.note || 'Listing 快照未取得' }}</p>
              <MetricGrid plain class="overview-evidence-grid">
              <MetricCard
                label="评论数"
                :value="formatNumber(detail?.overview?.listing.reviewCount)"
                unit="条"
              />
              <MetricCard
                label="评分"
                :value="formatNumber(detail?.overview?.listing.rating, 1)"
              />
              <MetricCard
                label="大类 BSR"
                :value="detail?.overview?.listing.categoryRank || '—'"
                :caption="detail?.overview?.listing.category || undefined"
              />
              <MetricCard
                label="小类 BSR"
                :value="formatNumber(detail?.overview?.listing.subCategoryRank)"
                :caption="detail?.overview?.listing.subCategory || undefined"
              />
              </MetricGrid>
            </details>
            <details class="overview-fold">
              <summary><strong>计算与建议</strong></summary>
            <p v-if="snapshotLoading" class="listing-source-note" role="status">
              正在读取备货销速与建议…
            </p>
            <template v-else>
            <p class="listing-source-note">
              备货快照：{{
                row?.snapshotDate || payload?.snapshotDate || "日期未返回"
              }}
              · 非实时建议
            </p>
            <MetricGrid class="business-context-grid">
              <MetricCard
                :label="
                  row?.gradeSource === 'temporary_default'
                    ? '单店近30天日均（Listing）'
                    : '当前销速'
                "
                :value="formatNumber(row?.rate, 2)"
                unit="件/天"
                tone="brand"
              />
              <MetricCard
                label="单件订单利润（人民币）"
                :value="formatMoney(currentUnitProfit)"
                :caption="currentProfitCaption"
                :tone="Number(currentUnitProfit) < 0 ? 'danger' : 'default'"
              />
              <MetricCard
                :label="stockCoverage.label"
                :value="formatNumber(stockCoverage.value, 1)"
                :caption="stockCoverage.caption"
                unit="天"
                tone="warning"
              />
              <MetricCard
                v-if="liveInventory"
                label="最新FBA可售天数（估算）"
                :value="formatNumber(refreshedCoverage(row, liveInventory.fba), 1)"
                :caption="`${liveInventory.inventoryEvidence.fetchedAt || '查询时间待核'} · 按快照销速估算，非正式建议`"
                unit="天"
              />
              <MetricCard
                label="本次新增采购"
                :value="formatNumber(row?.executionAdvice?.procurement.formalChannels.total ?? row?.inputSuggestTotal)"
                unit="件"
                :caption="
                  row?.formalRestock
                    ? `${formalAdvice.conclusion}；${formalAdvice.reason}`
                    : '仅新增采购；发货建议在底部单列'
                "
                tone="brand"
              />
              <MetricCard
                v-if="row?.formalRestock"
                label="备货销速（正式表）"
                :value="formatNumber(formalRate, 2)"
                unit="件/天"
                :caption="
                  String(row.formalRestock['销速口径'] || '表内未填写口径')
                "
                tone="brand"
              />
              <MetricCard
                v-if="row?.formalRestock"
                label="本地仓发空派（正式表）"
                :value="
                  formatNumber(
                    typeof row.formalRestock['本地仓发空派'] === 'number'
                      ? row.formalRestock['本地仓发空派']
                      : null
                  )
                "
                unit="件"
                caption="已有库存发货分配，单独于新增备货建议"
                tone="brand"
              />
            </MetricGrid>
            <ProcurementBasis :evidence="procurementBasisView.evidence" :channels-verified="procurementBasisView.channelsVerified" :missing-note="procurementBasisView.note" />
            <dl v-if="!procurementBasisView.channelsVerified" class="fact-grid compact-grid inventory-context-grid">
              <div>
                <dt>采购空派</dt>
                <dd :class="{ 'v-sales': Number(row?.inputSuggestAir) > 0 }">
                  {{ formatNumber(row?.inputSuggestAir) }}<i>件</i>
                </dd>
              </div>
              <div>
                <dt>采购卡航</dt>
                <dd :class="{ 'v-sales': Number(row?.inputSuggestKahang) > 0 }">
                  {{ formatNumber(row?.inputSuggestKahang) }}<i>件</i>
                </dd>
              </div>
              <div>
                <dt>采购海派</dt>
                <dd :class="{ 'v-sales': Number(row?.inputSuggestSea) > 0 }">
                  {{ formatNumber(row?.inputSuggestSea) }}<i>件</i>
                </dd>
              </div>
            </dl>
            <div class="business-status-row">
              <div>
                <span>经营等级</span
                ><strong :class="['grade-chip', `grade-${gradeTone}`]">{{
                  row?.grade || "未返回"
                }}</strong>
              </div>
              <div>
                <span>趋势 / 等级原因</span
                ><strong>{{ row?.trend || "当前接口未返回解释" }}</strong>
              </div>
              <div :class="['business-risk-cell', riskTone(currentStockRisk)]">
                <span
                  ><IconifyIconOffline
                    v-if="riskTone(currentStockRisk)"
                    icon="ph/warning"
                    aria-hidden="true"
                  />风险提示</span
                ><strong
                  :class="['business-risk-chip', riskTone(currentStockRisk)]"
                  >{{ formatRisk(currentStockRisk) }}</strong
                >
              </div>
            </div>
            <details v-if="row?.formalRestock" class="record-fold">
              <summary>
                正式备货表 · {{ row.observationEvidence?.date }} · 查看明细
              </summary>
              <p class="listing-source-note">
                销速口径：{{ row.formalRestock["销速口径"] || "表内未填写" }}。
                以下为正式表快照；本地仓发货分配与新增备货建议分别展示，空白字段保留为“—”。
              </p>
              <dl class="fact-grid compact-grid">
                <div v-for="(value, field) in row.formalRestock" :key="field">
                  <dt>{{ field }}</dt>
                  <dd>
                    {{
                      typeof value === "number"
                        ? value.toLocaleString("zh-CN", {
                            maximumFractionDigits: 2
                          })
                        : value || "—"
                    }}
                  </dd>
                </div>
              </dl>
            </details>
            <div class="explanation-row decision-highlight-row">
              <div v-if="!row.executionAdvice" :class="decisionAdviceTone('stock', currentStockAdvice)">
                <span>备货方式 / 原因</span
                ><strong>{{ currentStockAdvice }}</strong>
              </div>
              <div :class="decisionAdviceTone('price', detail?.advice.price)">
                <span>售价建议</span
                ><strong>{{ detail?.advice.price || "未返回" }}</strong>
              </div>
              <div :class="decisionAdviceTone('ads', currentAdAdvice)">
                <span>广告建议</span><strong>{{ currentAdAdvice }}</strong>
              </div>
            </div>
            <details class="record-fold business-data-notes">
              <summary>数据说明</summary>
              <p v-if="row.executionAdvice" class="listing-source-note">
                备货快照原说明：{{ currentStockAdvice }}；当前采购与发货办理以底部备货办理为准。
              </p>
              <p class="listing-source-note">
                全链路数量覆盖 {{ formatNumber(totalCoverage.value, 1) }} 天：{{ totalCoverage.caption }}；仅作总量参考，不代表不会断货。
              </p>
              <p class="listing-source-note">
                采购未签收与签收未入库分别显示；签收转入库只改变来源，不重复增加库存。计划占用已在可分配量中扣除。
              </p>
              <p class="listing-source-note">
                <template v-if="detail?.precision_product">
                  精铺销量来自 Listing（{{
                    row?.listingSyncedAt || "同步时间未返回"
                  }}）；等级暂统一 D。 库存来自领星 API，建议来自运营 NAS
                  当日文件。
                </template>
                <template v-else
                  >销量采用库存详情聚合结果；当前销速、等级与售价采用经营快照。</template
                >
                售价为站点本币，利润为人民币。
              </p>
              <p v-if="profitEvidence" class="listing-source-note">
                领星利润统计：{{ profitEvidence.periodStart }} 至
                {{ profitEvidence.periodEnd }} · {{ profitEvidence.note }} ·
                查询于 {{ profitEvidence.dataThrough }}
              </p>
              <p class="listing-source-note">
                库存按领星店铺组 + ASIN + Seller SKU
                归属；建议量来自每日备货快照。 来源：fba_v2 / 本地仓 / 采购同步
                + 建议快照。
              </p>
              <p class="listing-source-note">
                总库存覆盖优先采用正式表填写值；空白时按同表可售、本地与已知在途合计除以备货销速估算。
              </p>
              <p v-if="fbaPoolNote" class="listing-source-note">
                {{ fbaPoolNote }}
              </p>
              <p
                v-if="approvedShipmentStatusSummary"
                class="listing-source-note"
              >
                计划入库依据：{{ approvedShipmentStatusSummary }}
              </p>
              <p class="listing-source-note">
                以下含系统计算结果及备货快照建议，非实时库存。备货快照：{{
                  row?.snapshotDate || payload?.snapshotDate || "日期未返回"
                }}；现货覆盖天数按当前备货销速计算，正式表结果单独标注。
              </p>
              <p v-if="stockCoverage.supplement" class="listing-source-note">
                覆盖天数口径：{{ stockCoverage.supplement }}
              </p>
              <p v-if="totalCoverage.supplement" class="listing-source-note">
                总库存覆盖口径：{{ totalCoverage.supplement }}
              </p>
            </details>
            </template>
            </details>
            <ExecutionAdvice
              v-if="row && !snapshotLoading"
              class="business-execution"
              :row="row"
              :latest-log="latestLog"
              hide-coverage
            />
          </section>

          <section v-else-if="activeSection === 'ads'" class="section-content">
            <AdInsights
              :sid="identity.sid"
              :asin="identity.asin"
              :seller-sku="identity.sellerSku"
              :ai="aiStatus"
              :busy="aiBusy"
              @analyze="runAiDiagnosis(aiStatus.status === 'done')"
            />
            <header class="section-head">
              <div>
                <h4>商品广告表现</h4>
                <p>
                  业绩与活动状态分开取证，均精确到当前 offer（店铺 + Seller SKU
                  + ASIN）。
                </p>
              </div>
              <div class="ad-head-actions">
                <span>本地双表只读 · 进入页面自动核对 · 不执行广告动作</span>
                <el-button
                  plain
                  size="small"
                  :icon="Refresh"
                  :loading="adsVerifying"
                  :disabled="adsLoading || !hasExactIdentity"
                  @click="loadAds(true)"
                >
                  重新核对
                </el-button>
              </div>
            </header>

            <div v-if="adsLoading" class="availability-note">
              <strong>正在读取本地广告数据并核对在线状态…</strong>
            </div>
            <div v-else-if="adsError" class="availability-note">
              <strong>广告数据未获取到</strong>
              <span>接口异常，不代表没有投放。</span>
            </div>
            <template v-else>
              <div
                v-if="adCampaignConclusion"
                class="availability-note ad-current-note"
                :class="`tone-${adCampaignConclusion.tone}`"
              >
                <strong>{{ adCampaignConclusion.title }}</strong>
                <span>{{ adCampaignConclusion.detail }}</span>
              </div>
              <div
                v-if="ads && !adMetricsAvailable"
                class="availability-note"
                :class="{ 'neutral-note': adCampaigns.length > 0 }"
              >
                <strong>
                  {{
                    adCampaigns.length
                      ? "已找到广告活动，近 30 天暂无可归属业绩"
                      : "两份本地广告源暂未匹配当前商品"
                  }}
                </strong>
                <span>{{ ads.note }}</span>
              </div>
              <dl v-if="adMetricsAvailable" class="fact-grid compact-grid">
                <div v-for="w in adWindows" :key="w.label">
                  <dt>{{ w.label }} 花费 / 广告销售额</dt>
                  <dd>
                    <span class="v-cost">{{ formatMoneyPlain(w.cost) }}</span> /
                    <span class="v-sales">{{ formatMoneyPlain(w.sales) }}</span>
                  </dd>
                </div>
                <div v-for="w in adWindows" :key="`${w.label}-acos`">
                  <dt>{{ w.label }} ACOS / CPC / CPA</dt>
                  <dd>
                    <span :class="acosClass(w.acos)">{{
                      w.acos == null ? "无销售额" : formatPercent(w.acos)
                    }}</span>
                    /
                    {{ w.cpc == null ? "无点击" : formatMoneyPlain(w.cpc) }}
                    /
                    {{ w.cpa == null ? "无订单" : formatMoneyPlain(w.cpa) }}
                  </dd>
                </div>
                <div v-for="w in adWindows" :key="`${w.label}-clk`">
                  <dt>{{ w.label }} 曝光 / 点击 / 订单</dt>
                  <dd>
                    {{ formatNumber(w.impressions) }} /
                    {{ formatNumber(w.clicks) }} /
                    {{ formatNumber(w.orders) }}
                  </dd>
                </div>
                <div v-for="w in adWindows" :key="`${w.label}-days`">
                  <dt>{{ w.label }} 有投放天数</dt>
                  <dd>{{ w.activeDays }} / {{ w.days }} 天</dd>
                </div>
              </dl>

              <div v-if="adCampaigns.length" class="ad-campaigns">
                <div class="daily-trend-head">
                  <span>关联广告活动（{{ adCampaigns.length }}）</span>
                  <small
                    >活动暂停时，即使商品广告层启用也不会投放；在线核对后以实时活动状态为准</small
                  >
                </div>
                <div class="shipping-table-wrap">
                  <table class="shipping-table ad-campaign-table">
                    <thead>
                      <tr>
                        <th>广告活动</th>
                        <th>最新状态</th>
                        <th class="numeric">日预算</th>
                        <th>状态证据</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr
                        v-for="campaign in adCampaigns"
                        :key="campaign.campaignId"
                      >
                        <td>
                          <strong>{{
                            campaign.name || `活动 ${campaign.campaignId}`
                          }}</strong>
                          <small>{{ campaign.campaignId }}</small>
                        </td>
                        <td>
                          <span
                            :class="[
                              'ad-state',
                              `tone-${campaignStateTone(campaign.state)}`
                            ]"
                          >
                            {{ campaignStateText(campaign.state) }}
                          </span>
                          <small v-if="campaign.stateConflict">
                            本地
                            {{
                              campaign.previousState || "未知"
                            }}，在线结果已覆盖
                          </small>
                          <small
                            v-if="
                              campaign.stateLevel === 'campaign' &&
                              campaign.adState
                            "
                          >
                            商品广告层：{{ campaign.adState }}
                          </small>
                        </td>
                        <td class="numeric">
                          {{
                            campaign.dailyBudget == null
                              ? "未返回"
                              : formatMoneyPlain(campaign.dailyBudget)
                          }}
                        </td>
                        <td>
                          {{ campaignStateScope(campaign) }}
                          <small>
                            {{
                              campaign.verifiedAt
                                ? `核验 ${campaign.verifiedAt}`
                                : campaign.stateAt || "时间未知"
                            }}
                          </small>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>

              <div v-if="ads?.series?.length" class="ad-history">
                <div class="daily-trend-head">
                  <span>逐日投放明细（近 30 天，仅列有投放的日期）</span>
                  <small>ACOS 按期间总花费 ÷ 总销售额重算，不取日均</small>
                </div>
                <div class="shipping-table-wrap">
                  <table class="shipping-table">
                    <thead>
                      <tr>
                        <th>日期</th>
                        <th class="numeric">曝光</th>
                        <th class="numeric">点击</th>
                        <th class="numeric">花费</th>
                        <th class="numeric">广告销售额</th>
                        <th class="numeric">订单</th>
                        <th class="numeric">ACOS</th>
                        <th class="numeric">CPC</th>
                        <th class="numeric">CPA</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr v-for="d in adHistoryRows" :key="d.date">
                        <td>{{ d.date }}</td>
                        <td class="numeric">
                          {{ formatNumber(d.impressions) }}
                        </td>
                        <td class="numeric">{{ formatNumber(d.clicks) }}</td>
                        <td class="numeric">{{ formatMoneyPlain(d.cost) }}</td>
                        <td class="numeric">{{ formatMoneyPlain(d.sales) }}</td>
                        <td class="numeric">{{ formatNumber(d.orders) }}</td>
                        <td class="numeric">
                          <span
                            :class="
                              acosClass(d.sales > 0 ? d.cost / d.sales : null)
                            "
                          >
                            {{
                              d.sales > 0
                                ? formatPercent(d.cost / d.sales)
                                : "—"
                            }}
                          </span>
                        </td>
                        <td class="numeric">
                          {{ d.clicks > 0 ? formatMoneyPlain(d.cpc) : "—" }}
                        </td>
                        <td class="numeric">
                          {{ d.cpa == null ? "—" : formatMoneyPlain(d.cpa) }}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>

              <el-pagination
                v-if="adSeriesDesc.length"
                v-model:current-page="adHistoryPage"
                :page-size="AD_HISTORY_PAGE_SIZE"
                :total="adSeriesDesc.length"
                layout="total, prev, pager, next"
                class="ad-history-pagination"
              />

              <div v-if="adSources.length" class="ad-source-audit">
                <div class="daily-trend-head">
                  <span>数据来源核验</span>
                  <small>在线结果缓存 10 分钟</small>
                </div>
                <ul>
                  <li
                    v-for="source in adSources"
                    :key="source.key"
                    :title="source.detail"
                  >
                    <span
                      :class="[
                        'source-status',
                        `tone-${adSourceTone(source.status)}`
                      ]"
                    >
                      {{
                        adsVerifying && source.status === "not_checked"
                          ? "在线核对中…"
                          : adSourceStatusText(source.status)
                      }}
                    </span>
                    <strong>{{ source.label }}</strong>
                    <time v-if="source.asOf">
                      {{ String(source.asOf).replace("T", " ").slice(0, 16) }}
                    </time>
                  </li>
                </ul>
              </div>
            </template>
          </section>

          <section v-else-if="activeSection === 'ai'" class="section-content">
            <header class="section-head">
              <div>
                <h4>AI 诊断</h4>
                <p>
                  输入含经营快照、90 天销量、30 天广告、Amazon 在线
                  Listing、批准货件实况与近 5
                  条内部动作；同一产品每天缓存一次结果。
                </p>
              </div>
              <span>
                来源：业务库 + Amazon SP-API → APINebula · 只分析，不执行动作
              </span>
            </header>

            <div class="ai-toolbar">
              <el-button
                class="studio-primary"
                :loading="aiBusy || aiStatus.status === 'running'"
                :disabled="!hasExactIdentity"
                @click="runAiDiagnosis(aiStatus.status === 'done')"
              >
                {{
                  aiStatus.status === "running"
                    ? "正在分析…"
                    : aiStatus.status === "done"
                      ? "重新生成（重新消耗额度）"
                      : "生成今日诊断"
                }}
              </el-button>
              <small v-if="aiStatus.status === 'done'">
                {{ aiStatus.model }} · {{ aiStatus.generatedAt }} ·
                {{ aiStatus.createdBy || "—" }} 发起 · 今日缓存
              </small>
            </div>

            <div v-if="aiStatus.status === 'running'" class="availability-note">
              <strong>模型正在分析…</strong>
              <span>
                通道延迟不稳定（几秒到两分钟不等），可切到其他
                tab，回来结果还在。
              </span>
            </div>
            <div
              v-else-if="aiStatus.status === 'error'"
              class="availability-note"
            >
              <strong>诊断未完成</strong>
              <span>{{ aiStatus.error || "通道异常，可重新发起。" }}</span>
            </div>
            <div
              v-else-if="aiStatus.status === 'done' && aiStatus.result"
              class="ai-diagnosis-sections"
            >
              <article
                v-for="section in aiSections"
                :key="section.title"
                :class="[
                  'ai-diagnosis-section',
                  {
                    'ai-key-section': ['结论', '建议动作'].includes(
                      section.title
                    )
                  }
                ]"
              >
                <h4>{{ section.title }}</h4>
                <p>{{ section.body }}</p>
              </article>
              <p v-if="!aiSections.length">{{ aiStatus.result }}</p>
            </div>
            <div v-else class="availability-note">
              <strong>今天还没有生成过诊断</strong>
              <span>点上方按钮发起；结果会按产品缓存到当天结束。</span>
            </div>

            <div class="availability-note neutral-note">
              <strong>AI 内部建议，不代表领星执行</strong>
              <span
                >分析只依据门户可见的快照与只读业务表；数字请以各 tab
                的原始事实为准。</span
              >
            </div>
          </section>

          <section
            v-else-if="activeSection === 'listing'"
            class="section-content"
          >
            <header class="section-head">
              <h4>Listing 分析与优化</h4>
              <div class="listing-head-actions">
                <el-button
                  class="studio-ghost"
                  :loading="aiBusy || aiStatus.status === 'running'"
                  :disabled="!hasExactIdentity"
                  @click="runAiDiagnosis(aiStatus.status === 'done')"
                  >{{
                    aiStatus.status === "done"
                      ? "重新分析 Listing"
                      : "AI 分析 Listing"
                  }}</el-button
                >
                <el-button
                  class="studio-ghost"
                  :icon="Refresh"
                  :loading="listingLoading"
                  :disabled="!hasExactIdentity"
                  @click="loadListingInfo(true)"
                  >刷新内容</el-button
                >
                <el-button
                  class="studio-ghost"
                  :icon="Link"
                  :disabled="!row?.localSku && !identity.localSku"
                  @click="openListing"
                  >打开在线 Listing</el-button
                >
              </div>
            </header>
            <p v-if="aiStatus.status === 'running'" role="status">
              正在分析文案与改进动作…
            </p>
            <p v-else-if="aiStatus.status === 'error'" role="alert">
              {{ aiStatus.error || "分析未完成，请重试" }}
            </p>
            <article v-else-if="listingAnalysis" class="listing-analysis">
              <h4>分析与行动建议</h4>
              <p>{{ listingAnalysis.body }}</p>
              <small>{{ aiStatus.model }} · {{ aiStatus.generatedAt }}</small>
            </article>
            <p v-else class="listing-source-note">
              点击 AI 分析 Listing，查看文案依据、改进动作及验证方法。
            </p>
            <div
              v-if="listingLoading && !listingInfo"
              class="listing-load-note"
              role="status"
            >
              正在读取文案与图片…
            </div>
            <EmptyState
              v-else-if="listingError && !listingInfo"
              title="文案与图片读取失败"
              description="本次未能读取数据，不能据此判断没有文案或图片。"
            >
              <el-button
                class="studio-ghost"
                :icon="Refresh"
                @click="loadListingInfo(true)"
                >重新读取</el-button
              >
            </EmptyState>
            <template v-else-if="listingInfo">
              <p v-if="listingError" class="listing-source-note" role="alert">
                本次刷新失败，已保留此前取得的文案、图片和评价；请重试，旧内容不代表本次在线核验成功。
              </p>
              <dl class="fact-grid compact-grid listing-rating-grid">
                <div>
                  <dt>售价（领星同步）</dt>
                  <dd>
                    {{
                      listingInfo.online
                        ? `${listingInfo.online.currency} ${listingInfo.online.price}`
                        : "未同步到"
                    }}
                  </dd>
                </div>
                <div>
                  <dt>综合评分</dt>
                  <dd>
                    {{
                      reviewRating == null ? "暂无评价" : `${reviewRating} / 5`
                    }}
                  </dd>
                </div>
                <div>
                  <dt>评价数量</dt>
                  <dd>{{ reviewCount }} 条</dd>
                </div>
                <div>
                  <dt>首次可售日期</dt>
                  <dd>{{ formatDate(launchDate) }}</dd>
                </div>
                <div>
                  <dt>开售天数</dt>
                  <dd>{{ launchDays == null ? "—" : `${launchDays} 天` }}</dd>
                </div>
                <div>
                  <dt>数据时间</dt>
                  <dd>
                    {{ listingInfo.online?.syncedAt || "来源未提供同步时间" }}
                  </dd>
                </div>
              </dl>
              <div v-if="reviewCount > 0" class="listing-review-note">
                <div class="listing-review-actions">
                  <el-button
                    class="studio-primary"
                    :loading="reviewsLoading"
                    :disabled="
                      listingLoading || reviewCount <= 0 || !hasExactIdentity
                    "
                    @click="loadAmazonReviews"
                  >
                    获取并翻译评论
                  </el-button>
                  <a
                    v-if="reviewsUrl && reviewCount > 0"
                    :href="reviewsUrl"
                    target="_blank"
                    rel="noopener noreferrer"
                    >在 Amazon 查看评价</a
                  >
                </div>
              </div>

              <section
                v-if="
                  listingInfo.reviewInsights?.status === 'available' &&
                  (listingInfo.reviewInsights.positiveTopics.length ||
                    listingInfo.reviewInsights.negativeTopics.length)
                "
                class="review-insights"
              >
                <div class="review-insights-head">
                  <div>
                    <h4>Amazon 评论洞察</h4>
                  </div>
                </div>
                <div
                  v-if="listingInfo.reviewInsights.status === 'available'"
                  class="review-topic-grid"
                >
                  <div>
                    <h5>正面主题</h5>
                    <article
                      v-for="topic in listingInfo.reviewInsights.positiveTopics"
                      :key="`positive-${topic.topic}`"
                      class="review-topic positive"
                    >
                      <strong>{{ topic.topic }}</strong>
                      <small v-if="topic.mentions != null"
                        >{{ topic.mentions }} 次提及</small
                      >
                      <blockquote
                        v-for="snippet in topic.snippets"
                        :key="snippet"
                      >
                        {{ snippet }}
                      </blockquote>
                    </article>
                    <p v-if="!listingInfo.reviewInsights.positiveTopics.length">
                      本次未返回正面主题。
                    </p>
                  </div>
                  <div>
                    <h5>负面主题</h5>
                    <article
                      v-for="topic in listingInfo.reviewInsights.negativeTopics"
                      :key="`negative-${topic.topic}`"
                      class="review-topic negative"
                    >
                      <strong>{{ topic.topic }}</strong>
                      <small v-if="topic.mentions != null"
                        >{{ topic.mentions }} 次提及</small
                      >
                      <blockquote
                        v-for="snippet in topic.snippets"
                        :key="snippet"
                      >
                        {{ snippet }}
                      </blockquote>
                    </article>
                    <p v-if="!listingInfo.reviewInsights.negativeTopics.length">
                      本次未返回负面主题。
                    </p>
                  </div>
                </div>
              </section>

              <section
                v-if="
                  listingInfo.publicReviews?.status === 'available' &&
                  listingInfo.publicReviews.reviews.length > 0
                "
                ref="publicReviewsSection"
                class="public-reviews"
              >
                <div class="review-insights-head">
                  <div>
                    <h4>
                      Amazon 前台评价
                      <small v-if="listingInfo.publicReviews.reviews.length">
                        {{ listingInfo.publicReviews.reviews.length }} 条
                      </small>
                    </h4>
                  </div>
                </div>
                <div
                  v-if="listingInfo.publicReviews.status === 'available'"
                  class="public-review-list"
                >
                  <article
                    v-for="review in listingInfo.publicReviews.reviews"
                    :key="review.id"
                    class="public-review"
                  >
                    <header>
                      <strong>{{ review.rating ?? "—" }} / 5</strong>
                      <span>{{ review.dateText || "评价日期未返回" }}</span>
                      <small v-if="review.verifiedPurchase">已验证购买</small>
                    </header>
                    <div class="review-language-row">
                      <span>EN</span>
                      <div>
                        <strong>{{ review.title || "未提供标题" }}</strong>
                        <p>{{ review.body || "未提供评价正文" }}</p>
                      </div>
                    </div>
                    <div
                      v-if="review.translationCn?.status === 'translated'"
                      class="review-language-row cn"
                    >
                      <span>中文</span>
                      <div>
                        <strong>{{ review.translationCn.title }}</strong>
                        <p>{{ review.translationCn.body }}</p>
                      </div>
                    </div>
                    <p
                      v-else-if="review.translationCn"
                      class="review-translation-note"
                    >
                      {{ review.translationCn.note }}
                    </p>
                  </article>
                </div>
              </section>

              <div class="merged-restock-head">
                <h4>{{ selectedListingCopy?.label || "文案" }}</h4>
                <el-select
                  v-if="listingCopyOptions.length > 1"
                  :model-value="selectedListingCopy?.value"
                  aria-label="文案来源"
                  style="width: 200px"
                  @update:model-value="listingCopySource = $event"
                >
                  <el-option
                    v-for="option in listingCopyOptions"
                    :key="option.value"
                    :value="option.value"
                    :label="option.label"
                  />
                </el-select>
              </div>
              <p
                v-if="
                  selectedListingCopy &&
                  selectedListingCopy.value !== 'liveCopy'
                "
                class="listing-source-note"
              >
                {{ selectedListingCopy.label }}，不代表当前在线内容。
              </p>
              <ListingCopyContent
                v-if="selectedListingCopy?.copy"
                :copy="selectedListingCopy.copy"
                :show-notes="false"
              />
              <p v-else class="listing-source-note">
                {{
                  listingInfo.liveCopyNote || "本次未取得完整文案，请刷新重试。"
                }}
              </p>

              <div class="merged-restock-head">
                <div>
                  <h4>
                    工作台可用图片 · 主图 {{ listingMainImageCount }} / 美工图
                    {{ listingArtworkImageCount }}
                  </h4>
                </div>
                <span>{{
                  listingInfo.images.primaryReady
                    ? "工作台已设主图"
                    : "工作台未设主图"
                }}</span>
              </div>
              <div v-if="listingImages.length" class="listing-image-strip">
                <figure v-for="(item, index) in listingImages" :key="item.id">
                  <el-image
                    :src="localProductImage(item.url, true)"
                    :alt="`${listingInfo.localSku} ${listingImageLabel(item, index)}`"
                    fit="contain"
                    :preview-src-list="listingImageUrls"
                    :initial-index="index"
                    preview-teleported
                    lazy
                    @error="hideUnavailableListingImage(item.id)"
                  />
                  <figcaption>
                    {{ listingImageLabel(item, index) }}
                  </figcaption>
                </figure>
              </div>
              <EmptyState
                v-else
                title="暂无可预览的工作台图片"
                description="当前来源未返回可用的图片地址。"
              />
              <details class="ship-receipt-detail">
                <summary>数据说明</summary>
                <p>
                  分析按当前店铺、ASIN 和 Seller SKU 取证，复用今日 AI 诊断。AI
                  建议需人工核对，编辑与提交在在线 Listing
                  页面完成；刷新内容不会自动重算 AI。
                </p>
                <p>
                  默认展示 Amazon
                  在线文案；历史核验文案和工作台草稿可切换查看，均不代表当前发布内容。原文为准，中文翻译仅供审阅。后台搜索词不代表已被
                  Amazon 收录。
                </p>
                <p v-if="listingInfo.copyNotice || copyTitlesDiffer">
                  {{
                    listingInfo.copyNotice ||
                    "历史核验标题与同步或草稿标题存在差异，请以在线核验为准。"
                  }}
                </p>
                <p>
                  {{ listingInfo.liveCopyNote }}
                  {{
                    selectedListingCopy?.value === "liveCopy"
                      ? listingInfo.liveCopy?.sourceNote
                      : selectedListingCopy?.value === "verifiedCopy"
                        ? listingInfo.verifiedCopy?.sourceNote
                        : ""
                  }}
                  {{ selectedListingCopy?.copy?.translationCn?.note }}
                </p>
                <p>
                  Amazon 官方 API
                  提供评论主题片段，逐条评论来自公开评价页；样本不代表全部买家意见。无可展示评论时隐藏面板，读取失败不代表零评论。
                </p>
                <p>
                  {{ listingInfo.reviewInsights?.detail }}
                  {{ listingInfo.publicReviews?.detail }}
                </p>
                <p>
                  售价、评分、评价数与类目排名来自领星同步，时间：{{
                    listingInfo.online?.syncedAt || "未提供"
                  }}。
                </p>
                <p>
                  大类：{{ listingInfo.online?.category || "未返回" }} · 排名
                  {{ listingInfo.online?.categoryRank || "未返回" }}；小类：{{
                    listingInfo.online?.smallCategory?.name || "未返回"
                  }}
                  · 排名
                  {{ listingInfo.online?.smallCategory?.rank || "未返回" }}。
                </p>
                <p v-if="offerLaunch">
                  首次可售：{{ formatDate(launchDate) }} · 首次可售至今
                  {{ launchDays == null ? "—" : `${launchDays} 天` }} ·
                  {{ offerLaunch.source }}；不以 Listing 创建日期替代。
                </p>
                <p>工作台图片按本地 SKU 关联，不代表 Amazon 当前在线图库。</p>
              </details>
            </template>
          </section>

          <section v-else-if="activeSection === 'qc'" class="section-content">
            <LingxingQcImages :key="identityKey" :sku="qcLocalSku" />
          </section>

          <section
            v-else-if="activeSection === 'market'"
            class="section-content"
          >
            <MarketDataPanel
              :product-title="displayName"
              :listing-title="
                listingInfo?.liveCopy?.title || listingInfo?.online?.title || ''
              "
              :traffic-words="
                keywords?.available
                  ? keywords.keywords.map(word => word.keyword)
                  : []
              "
              :shop="row?.shop || identity.shop"
              :asin="row?.asin || identity.asin"
              :local-sku="row?.localSku || identity.localSku"
            />
          </section>

          <section
            v-else-if="activeSection === 'shipping'"
            class="section-content purchase-shipping-section"
          >
            <header class="section-head">
              <div>
                <h4>采购与发货</h4>
              </div>
            </header>
            <RestockChain
              :view="chainView"
              :error="chainError"
              :identity="{
                sid: identity.sid,
                asin: identity.asin,
                sellerSku: identity.sellerSku
              }"
              @changed="loadChain"
            />
            <dl class="fact-grid compact-grid">
              <div>
                <dt>本年度最新采购计划</dt>
                <dd>
                  {{
                    latestPurchasePlan
                      ? `${formatNumber(latestPurchasePlan.qty)} 件`
                      : "本年度暂无采购计划"
                  }}
                </dd>
              </div>
              <div>
                <dt>采购计划号</dt>
                <dd>{{ latestPurchasePlan?.plan_sn || "—" }}</dd>
              </div>
              <div>
                <dt>采购提交时间</dt>
                <dd>{{ formatDate(latestPurchasePlan?.create_time) }}</dd>
              </div>
              <div>
                <dt>计划状态 / 创建人</dt>
                <dd>
                  {{
                    [
                      latestPurchasePlan?.status_text,
                      latestPurchasePlan?.creator
                    ]
                      .filter(Boolean)
                      .join(" · ") || "—"
                  }}
                </dd>
              </div>
            </dl>

            <div class="supply-section-head">
              <h4>
                采购计划 · {{ planYear }} 年
                <small>{{ purchaseRows.length }} 条</small>
              </h4>
              <div class="supply-section-actions">
                <el-button
                  v-if="row && purchasePlanTarget(row)"
                  class="studio-ghost"
                  @click="addToPurchaseCart(row)"
                >
                  {{ purchaseCart.contains(row) ? "已加入采购清单" : "加入采购清单" }}
                </el-button>
                <PurchaseActions
                  trace-only
                  ref="purchaseActionsRef"
                  :identity="{
                    sid: identity.sid,
                    asin: identity.asin,
                    seller_sku: identity.sellerSku
                  }"
                  @updated="purchaseLogisticsRef?.reload()"
                />
              </div>
            </div>
            <div
              v-if="purchaseRows.length"
              class="shipping-table-wrap supply-table-wrap"
            >
              <table class="shipping-table">
                <thead>
                  <tr>
                    <th>计划单号</th>
                    <th>创建时间</th>
                    <th class="numeric">计划数量</th>
                    <th>本地 SKU</th>
                    <th>创建人</th>
                    <th>计划状态</th>
                    <th>备注</th>
                    <th>查询</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="p in pagedPurchaseRows" :key="p.plan_sn">
                    <td>{{ p.plan_sn || "—" }}</td>
                    <td>{{ p.create_time || "—" }}</td>
                    <td class="numeric">{{ formatNumber(p.qty) }}</td>
                    <td>{{ p.sku || "—" }}</td>
                    <td>{{ p.creator || "—" }}</td>
                    <td>{{ p.status_text || "—" }}</td>
                    <td class="purchase-plan-remark">{{ p.remark || "—" }}</td>
                    <td>
                      <el-button
                        link
                        type="primary"
                        @click="purchaseActionsRef?.openForPlan(p.plan_sn)"
                        >查看物流</el-button
                      >
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-else class="empty-inline">该本地 SKU 本年度没有采购计划记录</p>
            <el-pagination
              v-if="purchaseRows.length > planPageSize"
              v-model:current-page="purchasePage"
              :page-size="planPageSize"
              :total="purchaseRows.length"
              :pager-count="5"
              layout="total, prev, pager, next"
            />

            <PurchaseLogistics
              ref="purchaseLogisticsRef"
              :identity="{
                sid: identity.sid,
                asin: identity.asin,
                seller_sku: identity.sellerSku
              }"
            />

            <div class="supply-section-head">
              <h4>
                发货计划 · {{ planYear }} 年
                <small>{{ allShippingRows.length }} 条</small>
              </h4>
            </div>
            <div
              v-if="allShippingRows.length"
              class="shipping-table-wrap supply-table-wrap"
            >
              <table class="shipping-table">
                <thead>
                  <tr>
                    <th>发货单</th>
                    <th>发货登记日期</th>
                    <th class="numeric">数量</th>
                    <th>发货进度</th>
                    <th>依据</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="item in pagedShippingRows"
                    :key="`${item.serial_number}-${item.sku}-${item.msku}`"
                  >
                    <td>{{ item.serial_number || "—" }}</td>
                    <td class="ship-identity-cell">
                      {{ formatDate(item.ship_date) }}
                    </td>
                    <td class="numeric">{{ item.qty ?? "—" }}</td>
                    <td>
                      <span
                        :class="[
                          'ship-progress',
                          `progress-${item.progress_stage || 'unknown'}`
                        ]"
                      >
                        {{ shippingProgressLabel(item) }}
                      </span>
                      <small
                        v-if="item.fba_codes?.length"
                        class="ship-fba-code"
                      >
                        {{ item.fba_codes.join(" / ") }}
                      </small>
                    </td>
                    <td>
                      <details class="ship-receipt-detail">
                        <summary>查看依据</summary>
                        <p>店铺：{{ item.shop_code || item.country || "—" }}</p>
                        <p>
                          <strong
                            >物流渠道：{{
                              item.channel_evidence?.display || "待核验"
                            }}</strong
                          >
                        </p>
                        <details>
                          <summary>原始填写（不作为渠道依据）</summary>
                          <p>渠道：{{ item.channel || "未填写" }}</p>
                          <p>运输方式：{{ item.transport_mode || "未填写" }}</p>
                        </details>
                        <p v-if="item.channel_evidence?.warning">
                          ⚠ {{ item.channel_evidence.warning }}
                        </p>
                        <template
                          v-if="item.channel_evidence?.attachment_names?.length"
                        >
                          <p>来源：{{ item.channel_evidence.source }}</p>
                          <p
                            v-for="name in item.channel_evidence
                              .attachment_names"
                            :key="name"
                          >
                            附件：{{ name }}
                          </p>
                        </template>
                        <p>
                          源 SKU {{ item.sku || "—" }} · MSKU
                          {{ item.msku || "—" }} · FNSKU {{ item.fnsku || "—" }}
                        </p>
                        <p>审批状态：{{ shippingStatus(item) }}</p>
                        <template v-if="item.fba_shipments?.length">
                          <p
                            v-for="shipment in item.fba_shipments"
                            :key="shipment.shipmentId"
                          >
                            {{ shipment.shipmentId }} ·
                            {{ shipment.statusLabel }}
                            <template v-if="shipment.status">
                              （{{ shipment.status }}）
                            </template>
                            · {{ shipment.destination || "目的仓未返回" }}
                          </p>
                          <p>
                            Amazon SP-API 核验：{{
                              item.fba_shipments[0].checkedAt
                            }}
                          </p>
                        </template>
                        <p
                          v-else-if="item.progress_stage === 'received_legacy'"
                        >
                          {{ item.progress_policy_note }}
                        </p>
                        <p v-else>
                          审批记录未取得可查询的 FBA
                          货件号，未使用日期或库存变化推演状态。
                        </p>
                      </details>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div v-else class="inline-empty">本年度暂无发货计划记录</div>
            <el-pagination
              v-if="allShippingRows.length > planPageSize"
              v-model:current-page="shippingPage"
              :page-size="planPageSize"
              :total="allShippingRows.length"
              :pager-count="5"
              layout="total, prev, pager, next"
            />
            <footer class="supply-help">
              <details>
                <summary>数据说明</summary>
                <div class="supply-help-content">
                  <p>
                    采购计划、发货计划按本年度展示，记录较多时可翻页查看。采购计划完成
                    ≠ 采购到货 ≠ 仓库入库。
                  </p>
                  <p>
                    采购物流来自领星采购单及物流同步表，按当前店铺和公共采购开发人权限展示。未关联计划的采购单单独标记，不按日期或数量猜测关联。
                  </p>
                  <p>
                    物流签收是采购单或包裹级依据，部分包裹签收不表示整单到齐，也不代表全部数量已入库。
                  </p>
                  <p>
                    发货进度结合审批记录与可核验的 FBA
                    货件状态展示；历史签收单独标记，不通过日期或库存变化推算签收。
                  </p>
                  <p>
                    每条发货计划的“查看依据”可展开渠道来源、附件、原始填写、审批状态和
                    FBA 核验时间；未取得的数据显示待核验。
                  </p>
                </div>
              </details>
              <details>
                <summary>使用说明</summary>
                <div class="supply-help-content">
                  <p>
                    <strong>查询采购到货：</strong
                    >采购物流表直接展示已同步的物流公司、运单号及采购到货状态；“刷新物流记录”仅读取本地同步数据，不调用付费物流。计划行“查看物流”可查看关联采购单；勾选采购单后点击“查询”直接查最新签收状态，“重新查询”重新请求接口，不复用旧结果。物流为采购单级证据，签收不等于入库；公共采购仍按商品开发人授权。
                  </p>
                  <p>
                    <strong>创建领星采购计划：</strong
                    >填写数量、仓库、期望到货日期及备注，点击“核对采购计划”后确认创建。提交后生成真实的领星待采购计划；结果待核验时先读取结果，避免重复创建。
                  </p>
                  <p>
                    <strong>查看依据：</strong
                    >点击采购单“退换货依据”或发货计划“查看依据”展开，再次点击收起。查看已有依据不会触发付费物流查询。
                  </p>
                </div>
              </details>
            </footer>
          </section>

          <section
            v-else-if="activeSection === 'lifecycle'"
            class="section-content"
          >
            <header class="section-head">
              <div>
                <h4>产品生命周期</h4>
              </div>
              <details class="ship-receipt-detail">
                <summary>查看依据</summary>
                <p>
                  时间轴取 plc_timeline 夜间快照，按本地 SKU
                  共享；当前店铺商品的首次可售取 fba_history。
                </p>
                <p>
                  快照时间
                  {{
                    lifecycle?.dataAsOf || "未返回"
                  }}；虚线节点为推断，不是实测时间。
                </p>
                <p>耗时缺失不补 0；负数表示源记录时间顺序待核实。</p>
                <p v-if="lifecycle?.launch">
                  首次可售
                  {{ lifecycle.launch.firstAvailableAt || "暂无记录" }} ·
                  {{ lifecycle.launch.label }}
                </p>
                <p v-if="lifecycle?.clearanceEvidence">
                  清仓依据：{{
                    {
                      confirmed: "已确认",
                      candidate: "候选记录，尚未确认",
                      none: "暂无确认记录",
                      unknown: "待核实"
                    }[lifecycle.clearanceEvidence.status]
                  }}
                  ·
                  {{
                    lifecycle.clearanceEvidence.scope === "offer"
                      ? "当前店铺商品"
                      : "本地 SKU 共享记录"
                  }}。
                </p>
              </details>
            </header>

            <div v-if="lifecycleLoading" class="availability-note">
              <strong>正在读取生命周期…</strong>
            </div>
            <div v-else-if="lifecycleError" class="availability-note">
              <strong>生命周期数据未获取到</strong>
              <span>接口异常，不代表该产品没有生命周期记录。</span>
            </div>
            <div v-else-if="!lifecycle?.available" class="availability-note">
              <strong>暂无生命周期记录</strong>
              <span>{{ lifecycle?.note || "该本地 SKU 不在物化表中。" }}</span>
            </div>
            <template v-else>
              <dl class="fact-grid compact-grid">
                <div>
                  <dt>当前阶段</dt>
                  <dd>
                    {{ lifecycle.stageLabel || "—" }}
                    <small v-if="lifecycle.stageSince">
                      自 {{ String(lifecycle.stageSince).slice(0, 10) }}
                    </small>
                  </dd>
                </div>
                <div>
                  <dt>补货轮次</dt>
                  <dd>
                    {{
                      lifecycle.restockRounds == null
                        ? "—"
                        : `${lifecycle.restockRounds} 轮`
                    }}
                  </dd>
                </div>
                <div>
                  <dt>开发人 / 供应商</dt>
                  <dd>
                    {{
                      [lifecycle.developer, lifecycle.supplierName]
                        .filter(Boolean)
                        .join(" · ") || "—"
                    }}
                  </dd>
                </div>
                <div>
                  <dt>本地 SKU</dt>
                  <dd>{{ lifecycle.localSku }}</dd>
                </div>
              </dl>

              <div class="daily-trend-head purchase-head">
                <span>时间轴</span>
              </div>
              <ol class="lc-timeline">
                <li
                  v-for="n in lifecycleNodes"
                  :key="`${n.kind}-${n.at || 'empty'}`"
                  :class="{
                    reached: !!n.at,
                    proxy: n.confidence === 3
                  }"
                >
                  <span class="lc-dot" />
                  <div class="lc-body">
                    <strong>{{
                      n.kind === "listed" ? "Listing 刊登" : n.label
                    }}</strong>
                    <span>{{
                      n.at ? String(n.at).slice(0, 10) : "暂无记录"
                    }}</span>
                    <small
                      v-if="n.at && n.confidence === 3"
                      class="lc-inference"
                      >推断</small
                    >
                    <details
                      v-if="n.at || n.confidenceLabel || n.refTable || n.refId"
                      class="ship-receipt-detail"
                    >
                      <summary>查看依据</summary>
                      <p>
                        {{ n.at || "暂无记录" }} ·
                        {{ n.confidenceLabel || "可信度未返回" }}
                      </p>
                      <p v-if="n.refTable || n.refId">
                        来源 {{ n.refTable || "未返回" }} · 记录
                        {{ n.refId || "未返回" }}
                      </p>
                    </details>
                  </div>
                </li>
              </ol>

              <div v-if="lifecycleDurations.length" class="lc-durations">
                <div class="daily-trend-head purchase-head">
                  <span>各段耗时</span>
                </div>
                <dl class="fact-grid compact-grid">
                  <div v-for="[k, v] in lifecycleDurations" :key="k">
                    <dt>{{ k }}</dt>
                    <dd :class="{ negative: v < 0 }">
                      {{ v < 0 ? "节点时间倒置 · 待核实" : `${v} 天` }}
                    </dd>
                    <small v-if="v < 0"
                      >相差
                      {{ Math.abs(v) }}
                      天；可能涉及推断日期或不同批次，不能作为实际耗时。</small
                    >
                  </div>
                </dl>
              </div>
            </template>
          </section>

          <section v-else class="section-content">
            <p
              v-if="changesError && changes"
              class="listing-load-note"
              role="status"
            >
              更新失败，当前显示上次读取的记录。
              <el-button text @click="loadChanges()">重试</el-button>
            </p>
            <details class="record-fold">
              <summary>
                <strong>动作记录</strong>
                <span>{{ actionRecordSummary }}</span>
              </summary>
              <header class="section-head">
                <div>
                  <h4>运营执行与变更记录</h4>
                </div>
                <span>{{ actionRecordSummary }}</span>
              </header>
              <p
                v-if="internalDecisionEvents.length"
                class="listing-source-note"
              >
                已合并
                {{ internalDecisionEvents.length }}
                条运营填写记录，时间线中标记为“运营判断”。
              </p>
              <div
                v-if="changesLoading"
                class="listing-load-note"
                role="status"
              >
                正在读取其余执行与变更记录…
              </div>
              <EmptyState
                v-if="changesError && !changes && !actionTimelineEvents.length"
                title="执行与变更记录读取失败"
                description="无法确认是否有记录，请重新读取。"
              >
                <el-button
                  class="studio-ghost"
                  :icon="Refresh"
                  @click="loadChanges()"
                  >重新读取</el-button
                >
              </EmptyState>
              <ol v-if="actionTimelineEvents.length" class="action-timeline">
                <li
                  v-for="(e, i) in actionTimelineEvents"
                  :key="e.id || `${e.date}-${i}`"
                >
                  <time>{{ e.date }}</time>
                  <div>
                    <strong>
                      <span :class="['change-kind', `kind-${e.kind}`]">{{
                        e.kind === "price"
                          ? "价格"
                          : e.kind === "price_inferred"
                            ? "价格·推断"
                            : e.kind === "copy"
                              ? "文案"
                              : e.kind === "operation"
                                ? "运营"
                                : e.kind === "judgment"
                                  ? "运营判断"
                                  : "生命周期"
                      }}</span>
                      {{ e.title }}
                    </strong>
                    <p v-if="e.statusLabel || e.scope">
                      {{ e.statusLabel }}
                      {{
                        e.scope === "offer"
                          ? " · 当前店铺商品"
                          : e.scope === "local_sku"
                            ? " · 本地 SKU 共享记录，不代表当前店铺已发布"
                            : ""
                      }}
                    </p>
                    <p v-if="!e.fields?.length && (e.before || e.after)">
                      {{ e.before || "(空)" }} → {{ e.after || "(空)" }}
                    </p>
                    <p v-if="e.note">{{ e.note }}</p>
                    <p v-if="e.evidence" class="action-evidence">
                      {{ e.evidence }}
                    </p>
                    <div
                      v-if="e.kind === 'judgment'"
                      class="action-evidence judgment-evidence"
                    >
                      <strong
                        >系统判断：{{ e.aiDecision || "经营观察" }}</strong
                      >
                      <p>待判断来源：{{ e.decisionSource || "未保存" }}</p>
                      <p>为什么处理：{{ e.decisionReason || "未保存" }}</p>
                      <p>当时数据：{{ e.snapshotData || "未保存" }}</p>
                      <p v-if="e.dataComparison">{{ e.dataComparison }}</p>
                    </div>
                    <p v-if="e.kind === 'judgment'">
                      复盘 {{ e.reviewDate || "未指定" }}
                    </p>
                    <span
                      >操作方 {{ e.actor || "—"
                      }}<template v-if="e.sourceLabel">
                        · {{ e.sourceLabel }}</template
                      ></span
                    >
                    <p v-if="e.verifiedAt || e.recordedAt" class="change-times">
                      <template v-if="e.verifiedAt"
                        >核验 {{ e.verifiedAt }}（北京时间）</template
                      >
                      <template v-if="e.recordedAt">
                        · 入库 {{ e.recordedAt }}</template
                      >
                    </p>
                    <details v-if="e.fields?.length" class="change-fields">
                      <summary>
                        查看 {{ e.fields.length }} 项{{
                          e.scope === "offer" ? "修改前后全文" : "记录内容"
                        }}
                      </summary>
                      <div
                        v-for="(field, fieldIndex) in e.fields"
                        :key="fieldIndex"
                        class="change-field"
                      >
                        <h5>{{ field.label }}</h5>
                        <dl class="change-diff-grid">
                          <div>
                            <dt>修改前</dt>
                            <dd>{{ field.before || "（空 / 未记录）" }}</dd>
                          </div>
                          <div>
                            <dt>修改后</dt>
                            <dd>{{ field.after || "（空 / 未记录）" }}</dd>
                          </div>
                        </dl>
                      </div>
                    </details>
                  </div>
                </li>
              </ol>
              <EmptyState
                v-else-if="!changesLoading && !changesError"
                title="暂无匹配的动作或判断记录"
                description="仅表示当前已接入来源未匹配，不代表从未操作过。"
              />
            </details>
            <details class="record-fold">
              <summary>
                <strong>广告记录</strong>
                <span>{{
                  changesLoading
                    ? "读取中…"
                    : changesError ||
                        changes?.adChanges?.status === "unavailable"
                      ? "读取失败"
                      : changes?.adChanges
                        ? `${changes.adChanges.events.length} 条${changes.adChanges.partial ? "（部分记录）" : "记录"}`
                        : "等待读取"
                }}</span>
              </summary>
              <el-button
                class="studio-ghost"
                :icon="Refresh"
                :loading="changesLoading"
                @click="loadChanges(true)"
                >读取官方广告历史</el-button
              >
              <template v-if="changes?.officialAdHistory">
                <p class="listing-source-note">
                  {{ changes.officialAdHistory.note }}
                </p>
                <details
                  v-for="source in changes.officialAdHistory.sources"
                  :key="source.key"
                  class="record-fold"
                  open
                >
                  <summary>
                    <strong>{{ source.label }}</strong
                    ><span>{{
                      source.status === "unavailable"
                        ? "读取失败"
                        : source.status === "unmatched"
                          ? "缺少关联"
                          : `${source.events.length} 条记录${source.status === "partial" ? "（部分范围）" : ""}`
                    }}</span>
                  </summary>
                  <p class="listing-source-note">
                    {{ source.timeLabel }} · {{ source.note
                    }}<template v-if="source.status === 'partial'">
                      受分页或时间限制，本次未读完。</template
                    >
                  </p>
                  <ol v-if="source.events.length" class="action-timeline">
                    <li v-for="event in source.events" :key="event.id">
                      <time>{{ event.date }}</time>
                      <div>
                        <strong
                          >{{ event.scopeLabel }} ·
                          {{ event.adGroupId || event.campaignId }}</strong
                        >
                        <p v-for="(field, i) in event.fields" :key="i">
                          {{ field.label }}：{{
                            field.before || "（未记录）"
                          }}
                          → {{ field.after || "（未记录）" }}
                        </p>
                        <span>操作人：{{ event.actor }}</span>
                      </div>
                    </li>
                  </ol>
                  <EmptyState
                    v-else-if="source.status === 'available'"
                    title="该来源在查询范围内暂无匹配记录"
                  />
                </details>
              </template>
              <p class="listing-source-note">
                {{
                  changes?.adChangeNote ||
                  "读取广告调整台账后显示来源与覆盖范围。"
                }}
              </p>
              <p v-if="changesLoading" class="listing-load-note" role="status">
                正在读取广告记录…
              </p>
              <EmptyState
                v-else-if="
                  (changesError && !changes) ||
                  changes?.adChanges?.status === 'unavailable'
                "
                title="广告记录读取失败"
                description="无法确认是否有广告动作，请重试。"
              >
                <el-button
                  class="studio-ghost"
                  :icon="Refresh"
                  @click="loadChanges()"
                  >重新读取</el-button
                >
              </EmptyState>
              <ol
                v-else-if="changes?.adChanges?.events.length"
                class="action-timeline"
              >
                <li v-for="event in changes.adChanges.events" :key="event.id">
                  <time>{{ event.date }}</time>
                  <div>
                    <strong
                      >{{ event.title }} ·
                      {{
                        event.campaignName || event.campaignId || "未记录活动"
                      }}</strong
                    >
                    <p>
                      {{ event.before || "（未记录）" }} →
                      {{ event.after || "（未记录）" }}
                    </p>
                    <p>{{ event.statusLabel }} · {{ event.scopeLabel }}</p>
                    <details class="change-fields">
                      <summary>查看原因与来源</summary>
                      <p>{{ event.note || "源记录未填写原因" }}</p>
                      <p>{{ event.sourceLabel }} · 操作人：{{ event.actor }}</p>
                      <p>
                        活动 {{ event.campaignId || "—" }} · 广告组
                        {{ event.adGroupId || "—" }} · 投放对象
                        {{ event.targetId || "—" }}
                      </p>
                      <p>
                        原始动作 {{ event.action }} · 层级
                        {{ event.entityLevel || "—" }}
                      </p>
                      <p>
                        变更日期 {{ event.date }} · 入库时间
                        {{
                          event.recordedAt || "未记录"
                        }}（北京时间；不代表精确操作时刻）
                      </p>
                    </details>
                  </div>
                </li>
              </ol>
              <EmptyState
                v-else-if="changes?.adChanges?.status === 'available'"
                title="近 90 天暂无匹配的广告调整记录"
                description="仅表示已接入台账未匹配，不代表未操作广告。"
              />
              <p v-if="changes?.adChanges?.partial" class="listing-source-note">
                当前仅展示最近 100 条及最多 200
                组活动/广告组关联范围内的记录，并非完整历史。
              </p>
            </details>
            <details class="record-fold">
              <summary>
                <strong>内部判断与复盘安排</strong>
                <span>{{ internalDecisionEvents.length }} 条记录</span>
              </summary>
              <div v-if="row?.operatorAdvice && !internalDecisionEvents.length" class="current-advice">
                <span>快照当前运营说明</span>
                <strong>{{ row.operatorAdvice }}</strong>
              </div>
              <ol
                v-if="internalDecisionEvents.length"
                class="action-timeline decision-timeline"
              >
                <li v-for="event in recentInternalEvents" :key="event.id">
                  <div>
                    <div class="decision-record-grid">
                      <section>
                        <small>运营记录</small>
                        <strong>{{ event.title }}</strong>
                        <p>{{ event.note || "未填写备注" }}</p>
                      </section>
                      <section>
                        <small>AI 判断</small>
                        <strong>{{ event.aiDecision || "经营观察" }}</strong>
                        <p>
                          待判断来源：{{ event.decisionSource || "未保存" }}
                        </p>
                      </section>
                      <section>
                        <small>判断数据依据</small>
                        <strong>为什么处理</strong>
                        <p>{{ event.decisionReason }}</p>
                        <strong class="decision-data-label">当时数据</strong>
                        <p>{{ event.snapshotData }}</p>
                        <p
                          v-if="event.dataComparison"
                          class="decision-comparison"
                        >
                          {{ event.dataComparison }}
                        </p>
                      </section>
                    </div>
                    <span class="decision-record-meta">
                      记录 {{ event.date || "—" }} · 复盘
                      {{ event.reviewDate || "未指定" }} ·
                      {{ event.actor || "—" }}
                    </span>
                  </div>
                </li>
              </ol>
              <EmptyState v-else title="尚未填写内部判断或复盘安排" />
              <el-button v-if="internalDecisionEvents.length > internalHistoryLimit" class="studio-ghost" @click="internalHistoryLimit += 3">加载更多记录</el-button>
            </details>
            <details class="record-fold action-source-notes">
              <summary>数据说明 · 记录来源</summary>
              <div class="shipping-table-wrap">
                <table class="shipping-table">
                  <thead>
                    <tr>
                      <th>记录分类</th>
                      <th>数据来源</th>
                      <th>记录内容与范围</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>动作记录</td>
                      <td>
                        运营执行日志（ops_action_log）、Listing
                        文案历史（listing_copy_audit_backup /
                        listing_product_events）、系统调价日志（ad_ops_price_log）、生命周期日志（plc_change_log）及价格快照（puhuo_listing_grade_snapshot）。
                        运营填写的内部判断与复盘安排来自
                        restock_stage_action_log。
                      </td>
                      <td>
                        近 90
                        天的文案生成与编辑、商品映射、提交与核验、系统调价和生命周期字段变更，按已有记录展示操作人、时间及修改前后内容。本地
                        SKU
                        稿件是共享记录，不代表当前店铺已发布；快照差分标记为“价格·推断”，不能确认操作人。
                        内部判断会标记为“未核验外部执行”，不代表领星采购、发货、广告或价格动作已经完成。
                      </td>
                    </tr>
                    <tr>
                      <td>广告记录</td>
                      <td>
                        广告调整台账（ad_adjustment_log）；点击“读取官方广告历史”后，分别读取
                        Amazon 官方历史及领星 ERP 操作历史。
                      </td>
                      <td>
                        台账展示近 90
                        天的竞价、预算、广告位、投放策略、创建、暂停、恢复及否定投放等调整和原因。官方历史展示已关联
                        SP
                        活动与广告组的名称、状态、预算、竞价等变更；按各来源返回的时间和覆盖范围展示。活动级动作可能影响多个商品，台账与官方历史可能重叠，条数不能相加当作操作次数。
                      </td>
                    </tr>
                    <tr>
                      <td>内部判断与复盘安排</td>
                      <td>
                        工作台“保存内部判断”及相关备货处理记录（restock_stage_action_log）。
                      </td>
                      <td>
                        保留原有运营说明、判断动作、复盘日期、记录人和保存时间；新保存的判断同时展示保存时经营数据与系统判断依据。内部记录不会自动执行领星采购、发货或广告动作。
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p>
                记录中的执行状态与核验结果分别展示：接口受理或台账有记录，不等于操作已经生效。0
                条仅表示当前权限、关联和查询范围内未匹配到记录；读取失败会单独提示。
              </p>
            </details>
          </section>
        </main>

        <DecisionPanel
          :inert="snapshotLoading || undefined"
          :aria-busy="snapshotLoading"
          :row="decisionRow"
          :latest-log="latestLog"
          :chain-summary="chainSummary"
          actions-only
          hide-reason
          @saved="loadData"
          @conflict="loadData"
        />
      </div>
    </template>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.product-detail-page {
  min-width: 0;
  min-height: 100%;
  padding: 0 24px 40px;
  font-family: var(--font-sans);
  color: var(--ink-body);
}

.boundary-note,
.data-errors {
  display: flex;
  gap: 8px 14px;
  align-items: baseline;
  padding: 10px 12px;
  margin-bottom: 14px;
  border-radius: var(--radius-control);

  strong,
  span {
    font-size: 13.5px;
    line-height: 1.55;
  }

  strong {
    flex: 0 0 auto;
    color: var(--ink-strong);
  }

  span {
    color: var(--ink-muted);
    overflow-wrap: anywhere;
  }
}

.boundary-note {
  background: var(--warning-bg);
}

.section-boundary {
  margin-bottom: 14px;
}

.source-line {
  padding-bottom: 10px;
  margin: -2px 0 14px;
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--ink-muted);
  border-bottom: 1px solid var(--line);
}

.data-errors {
  flex-wrap: wrap;
  background: var(--danger-bg);
}

.product-summary {
  display: flex;
  gap: 14px;
  align-items: center;
  min-width: 0;
  padding: 14px 16px;

  @include studio.card;

  .product-image-link,
  .product-image-empty {
    flex: 0 0 64px;
    width: 64px;
    height: 64px;
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }

  .product-image-link {
    display: flex;
    flex: 0 0 92px;
    width: 92px;
    height: auto;
    flex-direction: column;
    align-items: center;
    gap: 4px;
    padding: 4px;
    overflow: hidden;
    background: var(--surface-base);
    transition:
      border-color 0.18s ease,
      box-shadow 0.18s ease;

    &:hover,
    &:focus-visible {
      outline: 0;
      border-color: var(--brand-600);
      box-shadow: 0 0 0 2px
        color-mix(in srgb, var(--brand-600) 12%, transparent);
    }

    img {
      width: 64px;
      height: 64px;
      object-fit: contain;
    }

    .product-front-link-label {
      font-size: var(--text-base);
      line-height: 1.4;
      color: var(--brand-ink);
      white-space: nowrap;
    }
  }
}

.product-image-empty {
  display: grid;
  place-items: center;
  font-family: var(--font-mono);
  font-size: 20px;
  color: var(--ink-muted);
  background: var(--surface-sunken);
}

.product-title-block {
  flex: 1;
  min-width: 0;

  h3 {
    margin: 0 0 7px;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 17px;
    font-weight: 600;
    line-height: 1.35;
    color: var(--ink-strong);
    white-space: nowrap;
  }
}

.product-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 0;
  padding: 0;
  margin: 0;

  > div {
    display: grid;
    gap: 2px;
    min-width: 96px;
    padding: 0 14px;
    border-left: 1px solid var(--line);

    &:first-child {
      padding-left: 0;
      border-left: 0;
    }
  }

  dt {
    font-size: 13px;
    line-height: 1.3;
    color: var(--ink-muted);
  }

  dd {
    margin: 0;
    font-size: 14px;
    line-height: 1.4;
    color: var(--ink-strong);
    overflow-wrap: anywhere;
  }
}

.product-business-facts {
  margin-top: 6px;

  dd {
    font-weight: 600;
  }
}

.product-identity-facts {
  margin-top: 8px;

  > div {
    min-width: 118px;
  }

  dd {
    font-family: var(--font-mono);
    color: var(--ink-body);
  }
}

.summary-status {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  gap: 7px;
  align-items: flex-end;

  small {
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--ink-faint);
  }
}

.state-chip,
.grade-chip {
  display: inline-flex;
  min-height: 26px;
  padding: 3px 9px;
  font-size: 13.5px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.state-pending {
  color: var(--danger-ink);
  background: color-mix(in srgb, var(--danger) 7%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--danger) 25%, var(--line));
}

.state-review {
  color: var(--warning-ink);
  background: color-mix(in srgb, var(--warning) 8%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--warning) 28%, var(--line));
}

.state-tracking {
  color: var(--success-ink);
  background: color-mix(in srgb, var(--success) 7%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--success) 25%, var(--line));
}

.state-blocked {
  color: var(--warning-ink);
  background: color-mix(in srgb, var(--warning) 8%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--warning) 28%, var(--line));
}

.state-quiet,
.grade-chip {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}

.product-layout {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  margin-top: 14px;
}

.analysis-panel {
  flex: 1;
  min-width: 0;
  max-height: calc(100dvh - 140px);
  overflow-x: hidden;
  overflow-y: auto;

  @include studio.card-strong;
}

.section-tabs {
  margin: 14px 18px 0;
  overflow-x: auto;

  @include studio.toolbar;

  button {
    flex: 1 0 112px;
    justify-content: center;
    min-height: 36px;

    @include studio.toolbar-item;
  }

  b {
    font-family: var(--font-mono);
    font-size: 12px;
  }
}

.section-content {
  min-height: 440px;
  padding: 18px;
}

.inventory-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;

  :deep(.el-button + .el-button) { margin-left: 0; }
}

.section-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 14px;

  h4 {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    color: var(--ink-strong);
  }

  p {
    margin: 4px 0 0;
    font-size: 13.5px;
    line-height: 1.5;
    color: var(--ink-muted);
  }

  > span {
    font-size: 13.5px;
    color: var(--ink-faint);
  }
}

.ad-head-actions {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  gap: 7px;
  align-items: flex-end;

  > span {
    font-size: 13.5px;
    color: var(--ink-faint);
  }
}

.listing-head-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.listing-analysis {
  padding-block: 16px;
  border-bottom: 1px solid var(--line);
}
.listing-analysis p {
  white-space: pre-wrap;
  font-size: var(--text-base);
  line-height: 1.7;
}

/* Listing 标题/搜索词是长文本,不吃大数值样式,回到正文字号换行展示 */
.listing-title-dd {
  font-family: var(--font-sans) !important;
  font-size: 13.5px !important;
  font-weight: 400 !important;
  line-height: 1.55 !important;
}

.listing-source-note,
.listing-load-note {
  margin: 14px 0;
  font-size: var(--text-base);
  line-height: 1.6;
  color: var(--ink-muted);
}

.workspace-copy-fold {
  margin-top: 20px;
  border-bottom: 1px solid var(--line);
}

.workspace-copy-fold > summary,
.change-fields > summary {
  padding: 12px 0;
  font-size: var(--text-base);
  color: var(--ink-strong);
  cursor: pointer;
}

.listing-image-strip {
  display: flex;
  gap: 14px;
  max-width: 100%;
  padding-bottom: 12px;
  overflow-x: auto;

  figure {
    flex: 0 0 140px;
    margin: 0;
  }

  .el-image {
    width: 140px;
    height: 140px;
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }

  figcaption {
    font-size: var(--text-base);
    color: var(--ink-muted);
  }

  figcaption {
    margin-top: 6px;
  }
}

.change-field {
  padding: 12px 0;
  border-top: 1px solid var(--line);

  h5 {
    margin: 0 0 8px;
    font-size: var(--text-base);
    color: var(--ink-strong);
  }
}

.change-diff-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  margin: 0;
  font-size: var(--text-base);
  line-height: 1.7;

  dt {
    color: var(--ink-muted);
  }

  dd {
    margin: 6px 0 0;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
}

/* 变更类别小标:价格=橙 / 价格推断=灰 / 文案=蓝 / 判断=品牌色 / 生命周期=绿 */
.change-kind {
  display: inline-block;
  padding: 0 6px;
  margin-right: 6px;
  font-size: 11px;
  font-weight: 500;
  border-radius: var(--radius-md);

  &.kind-price {
    color: var(--warning-ink);
    background: color-mix(in srgb, var(--warning) 12%, transparent);
  }

  &.kind-price_inferred {
    color: var(--ink-muted);
    background: var(--surface-sunken);
  }

  &.kind-operation {
    color: var(--ink-body);
    background: var(--surface-sunken);
  }

  &.kind-copy {
    color: var(--brand-ink);
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  }

  &.kind-judgment {
    color: var(--brand-ink);
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  }

  &.kind-lifecycle {
    color: var(--success-ink);
    background: color-mix(in srgb, var(--success) 10%, transparent);
  }
}

.ai-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  align-items: center;
  margin-bottom: 14px;

  small {
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--ink-faint);
  }
}

/* AI 输出:纯文本按段落展示;13.5px 起步(正文阅读下限) */
.ai-diagnosis-sections {
  display: grid;
  gap: 16px;
}

.ai-diagnosis-section {
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);

  h4 {
    margin: 0 0 10px;
    color: var(--brand-ink);
    font-size: 16px;
  }
  p {
    margin: 0;
    white-space: pre-wrap;
    font-size: 14px;
    line-height: 1.9;
    color: var(--ink-strong);
  }
}

.ai-key-section {
  background: var(--surface-sunken);
  border-left: 3px solid var(--line-strong);
}

.online-copy-collapse {
  margin-top: 18px;
  summary {
    padding: 14px 0;
    cursor: pointer;
    font-size: 14px;
    font-weight: 600;
    color: var(--brand-ink);
  }
}

.grade-chip.grade-premium {
  --grade-color: color-mix(in srgb, var(--brand-600) 60%, var(--danger));

  color: var(--grade-color);
  background: color-mix(in srgb, var(--grade-color) 20%, var(--surface-panel));
  border-color: var(--grade-color);
  box-shadow: inset 0 0 0 1px var(--grade-color);
  font-weight: 700;
}

.grade-chip.grade-success {
  color: var(--success-ink);
  background: color-mix(in srgb, var(--success) 20%, var(--surface-panel));
  border-color: var(--success);
  font-weight: 700;
}
.grade-chip.grade-brand {
  color: var(--brand-ink);
  background: color-mix(in srgb, var(--brand-600) 20%, var(--surface-panel));
  border-color: var(--brand-600);
  font-weight: 700;
}
.grade-chip.grade-warning {
  color: var(--warning-ink);
  background: color-mix(in srgb, var(--warning) 20%, var(--surface-panel));
  border-color: var(--warning);
  font-weight: 700;
}
.grade-chip.grade-danger {
  color: var(--danger-ink);
  background: color-mix(in srgb, var(--danger) 20%, var(--surface-panel));
  border-color: var(--danger);
  font-weight: 700;
}

/* 合并进经营 tab 的库存备货分区头:同 section-head 视觉,但作为页内二级分隔 */
.merged-restock-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: flex-start;
  justify-content: space-between;
  padding-top: 18px;
  margin: 18px 0 14px;
  border-top: 1px solid var(--line);

  h4 {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    color: var(--ink-strong);
  }

  p {
    margin: 4px 0 0;
    font-size: 13.5px;
    line-height: 1.5;
    color: var(--ink-muted);
  }

  > span {
    font-size: 13.5px;
    color: var(--ink-faint);
  }
}

.fact-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin: 0;
  border-top: 1px solid var(--line);
  border-left: 1px solid var(--line);

  > div {
    min-width: 0;
    padding: 12px 14px;
    border-right: 1px solid var(--line);
    border-bottom: 1px solid var(--line);
  }

  dt,
  dd {
    margin: 0;
  }

  dt {
    margin-bottom: 5px;
    font-size: 13.5px;
    color: var(--ink-muted);
  }

  dd {
    font-family: var(--font-mono);
    font-size: 15px;
    line-height: 1.4;
    color: var(--ink-strong);
    overflow-wrap: anywhere;
  }
}

/* 经营事实是这一屏的主数字,放大到 21px 让「重点突出」;单位降到 13px
   常规字重,免得「件 / 件/天」和数值抢注意力。只作用于主网格 ——
   compact-grid 装的是 SKU / 日期一类文本,放大反而挤。 */
.fact-grid:not(.compact-grid) dd {
  display: flex;
  gap: 4px;
  align-items: baseline;
  font-size: 21px;
  font-weight: 600;
  font-feature-settings: "tnum" 1;
  line-height: 1.25;
  letter-spacing: -0.01em;

  i {
    font-family: var(--font-sans);
    font-size: 13px;
    font-style: normal;
    font-weight: 400;
    color: var(--ink-faint);
  }
}

/* 决策 KPI 用共享 MetricCard；周期与库存拆解退到紧凑 hairline 网格。 */
.business-focus-grid,
.overview-evidence-grid,
.inventory-focus-grid {
  margin-bottom: 10px;
}

.business-context-grid {
  :deep(.pm-label),
  :deep(.pm-unit) {
    font-size: var(--text-base);
  }

  :deep(.pm-num) {
    font-size: var(--text-xl);
  }
}

/* 仅压缩产品经营详情的留白，不改变共享指标组件和其他页面。 */
.compact-business {
  min-height: 0;
  font-size: var(--text-md);

  .overview-risk {
    margin-bottom: 12px;
    font-size: inherit;
    :deep(.pn-title) { color: var(--danger-ink); }
  }

  .overview-block {
    padding-bottom: 12px;
    margin-bottom: 12px;
    border-bottom: 1px solid var(--line);
  }

  .section-head {
    align-items: center;
    margin-bottom: 8px;
    h4 { font-size: var(--text-md); }
    > span {
      font-size: var(--text-reading);
      color: var(--ink-body);
    }
    > .overview-history {
      padding: 3px 8px;
      color: var(--warning-ink);
      background: var(--warning-bg);
      border-radius: var(--radius-control);
    }
  }

  .overview-inline-facts {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 24px;
    align-items: baseline;
    margin-top: 8px;
    font-size: var(--text-reading);
    color: var(--ink-body);
    strong { color: var(--ink-strong); }
  }

  .overview-results .overview-inline-facts {
    padding: 6px 10px;
    background: var(--surface-sunken);
    border-radius: var(--radius-control);
  }

  .overview-fold {
    margin-bottom: 8px;
    border-bottom: 1px solid var(--line);
    > summary {
      display: flex;
      flex-wrap: wrap;
      gap: 4px 16px;
      align-items: baseline;
      padding: 10px 0;
      color: var(--ink-strong);
      cursor: pointer;
      &::after {
        margin-left: auto;
        color: var(--ink-body);
        content: "⌄";
      }
      > span {
        flex: 1 1 240px;
        min-width: 0;
        font-size: var(--text-reading);
        color: var(--ink-body);
        overflow-wrap: anywhere;
      }
    }
    &[open] > summary::after { content: "⌃"; }
    > summary:focus-visible {
      outline: 2px solid var(--brand-600);
      outline-offset: 2px;
    }
  }

  .business-execution {
    padding-top: 8px;
  }

  .business-focus-grid,
  .overview-evidence-grid,
  .inventory-focus-grid,
  .business-context-grid {
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr));
    align-items: stretch;
    gap: 8px;
    margin-bottom: 8px;

    :deep(.portal-metric) {
      min-width: 0;
      padding: 8px 10px;
      gap: 4px;
      border-radius: var(--radius-md);
    }

    :deep(.pm-label),
    :deep(.pm-caption),
    :deep(.pm-unit) {
      font-size: var(--text-base);
      color: var(--ink-strong);
      line-height: 1.35;
      overflow-wrap: anywhere;
    }

    :deep(.pm-num) {
      font-size: var(--text-xl);
    }
  }

  .business-focus-grid,
  .overview-evidence-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 8px 0;
    margin-bottom: 0;
    :deep(.portal-metric) {
      padding: 2px 12px;
      border-radius: 0;
    }
    :deep(.portal-metric:first-child) { padding-left: 0; }
    :deep(.pm-label) { font-size: var(--text-reading); }
    :deep(.pm-unit),
    :deep(.pm-caption) { color: var(--ink-body); }
  }

  .metric-source-note {
    margin: 4px 0 8px;
    font-size: var(--text-base);
    color: var(--ink-strong);
    line-height: 1.4;
    overflow-wrap: anywhere;
  }

  .merged-restock-head {
    padding-top: 12px;
    margin: 12px 0 8px;
    align-items: center;
  }

  .inventory-context-grid > div {
    padding: 8px 10px;
  }
}

@media (width <= 1100px) {
  .compact-business .business-focus-grid,
  .compact-business .overview-evidence-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    :deep(.portal-metric:nth-child(odd)) { padding-left: 0; }
  }
}

.fact-grid.inventory-context-grid {
  grid-template-columns: repeat(5, minmax(0, 1fr));
}

.inventory-context-grid {
  background: var(--surface-sunken);

  > .inventory-local {
    background: color-mix(in srgb, var(--brand-600) 12%, var(--surface-panel));
  }

  > .inventory-fba {
    background: color-mix(in srgb, var(--success) 12%, var(--surface-panel));
  }

  > .inventory-local,
  > .inventory-fba {
    dt,
    dd {
      color: var(--ink-strong);
    }
  }
}

.business-status-row {
  display: grid;
  grid-template-columns: 0.65fr 1.35fr 1fr;
  gap: 0;
  margin-top: 14px;
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-card);

  > div > span {
    font-size: var(--text-base);
    color: var(--ink-muted);
  }

  strong {
    align-self: flex-start;
    max-width: 100%;
    font-size: var(--text-base);
    font-weight: 600;
    line-height: 1.5;
    overflow-wrap: anywhere;
  }

  .business-risk-chip {
    padding: 3px 9px;
    color: var(--ink-body);
    background: var(--surface-sunken);
    border: 1px solid var(--line);
    border-radius: var(--radius-md);

    &.v-neg {
      color: var(--danger-ink);
      background: color-mix(in srgb, var(--danger) 10%, var(--surface-panel));
      border-color: color-mix(in srgb, var(--danger) 30%, var(--line));
    }

    &.v-warn {
      color: var(--warning-ink);
      background: color-mix(in srgb, var(--warning) 12%, var(--surface-panel));
      border-color: color-mix(in srgb, var(--warning) 30%, var(--line));
    }
  }

  > .business-risk-cell {
    &.v-neg,
    &.v-warn {
      --risk-color: var(--danger);
      background: color-mix(
        in srgb,
        var(--risk-color) 12%,
        var(--surface-panel)
      );
      box-shadow: inset 4px 0 var(--risk-color);

      > span {
        display: flex;
        align-items: center;
        gap: 8px;
        color: var(--ink-strong);
        font-weight: 700;
      }

      .business-risk-chip {
        padding: 8px 12px;
        color: var(--ink-strong);
        font-size: var(--text-md);
        font-weight: 700;
        background: var(--surface-panel);
        border: 2px solid var(--risk-color);
      }
    }

    &.v-warn {
      --risk-color: var(--warning);
    }
  }

  > div {
    display: flex;
    flex-direction: column;
    min-width: 0;
    gap: 8px;
    padding: 14px 16px;
    margin: 0;
    border: 0;
    border-right: 1px solid var(--line);

    &:last-child {
      border-right: 0;
    }
  }
}

.listing-live-head {
  border-top-color: color-mix(in srgb, var(--brand-600) 35%, var(--line));
}

.compact-grid {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.listing-rating-grid {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.listing-title-fact {
  grid-column: 1 / -1;
}

.listing-review-note {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  margin-bottom: 14px;
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
  border-left: 3px solid var(--line-strong);
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--ink-muted);

  a {
    flex: 0 0 auto;
    color: var(--brand-ink);
    font-weight: 600;
    text-decoration: none;

    &:hover {
      text-decoration: underline;
    }
  }
}

.listing-review-actions {
  display: flex;
  flex-wrap: wrap;
  flex: 0 0 auto;
  gap: 10px;
  align-items: center;
}

.review-insights {
  margin: 14px 0 18px;
  border-top: 1px solid var(--line);
  border-left: 3px solid var(--line-strong);
}

.public-reviews {
  margin: 14px 0 18px;
  border-top: 1px solid var(--line);
  border-left: 3px solid var(--line-strong);
}

.review-insights-head h4 small {
  margin-left: 6px;
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 400;
  color: var(--ink-muted);
}

.public-review-list {
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.public-review {
  padding: 14px;

  & + & {
    border-top: 1px solid var(--line);
  }

  header {
    display: flex;
    flex-wrap: wrap;
    gap: 8px 14px;
    align-items: baseline;
    margin-bottom: 10px;

    strong {
      font-family: var(--font-mono);
      font-size: 15px;
      color: var(--warning-ink);
    }

    span {
      font-size: 13.5px;
      color: var(--ink-muted);
    }

    small {
      font-size: 13px;
      color: var(--success-ink);
    }
  }
}

.review-language-row {
  display: grid;
  grid-template-columns: 42px minmax(0, 1fr);
  gap: 10px;

  > span {
    font-size: 13px;
    color: var(--ink-muted);
  }

  strong {
    font-size: 14px;
    color: var(--ink-strong);
  }

  p {
    margin: 5px 0 0;
    font-size: 13.5px;
    line-height: 1.6;
    color: var(--ink-body);
  }

  &.cn {
    padding-top: 10px;
    margin-top: 10px;
    border-top: 1px dashed var(--line);
  }
}

.review-translation-note {
  margin: 8px 0 0 52px;
  font-size: 13.5px;
  color: var(--warning-ink);
}

.review-insights-head {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  justify-content: space-between;
  padding: 12px 14px;
  background: var(--surface-sunken);
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);

  h4,
  p {
    margin: 0;
  }

  h4 {
    font-size: var(--text-base);
    color: var(--ink-strong);
  }

  p {
    margin-top: 4px;
    font-size: 13.5px;
    color: var(--ink-muted);
  }

  > span {
    flex: 0 0 auto;
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--ink-faint);
  }
}

.review-topic-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  border-right: 1px solid var(--line);
  border-bottom: 1px solid var(--line);

  > div {
    min-width: 0;
    padding: 14px;

    & + div {
      border-left: 1px solid var(--line);
    }
  }

  h5,
  p {
    margin: 0;
  }

  h5 {
    margin-bottom: 10px;
    font-size: 13.5px;
    color: var(--ink-strong);
  }
}

.review-topic {
  padding: 10px 12px;
  background: color-mix(in srgb, var(--success) 6%, transparent);
  border-left: 3px solid var(--success);

  & + & {
    margin-top: 10px;
  }

  &.negative {
    background: color-mix(in srgb, var(--danger) 5%, transparent);
    border-left-color: var(--danger);
  }

  strong,
  small {
    display: inline;
  }

  strong {
    font-size: 14px;
    color: var(--ink-strong);
  }

  small {
    margin-left: 8px;
    font-size: 13px;
    color: var(--ink-muted);
  }

  blockquote {
    margin: 8px 0 0;
    font-size: 13.5px;
    line-height: 1.55;
    color: var(--ink-body);
  }
}

.explanation-row {
  margin-top: 14px;
  border-top: 1px solid var(--line);

  > div {
    display: grid;
    grid-template-columns: 150px minmax(0, 1fr);
    gap: 12px;
    padding: 11px 4px;
    border-bottom: 1px solid var(--line);
  }

  span,
  strong {
    font-size: 13.5px;
    line-height: 1.5;
  }

  span {
    color: var(--ink-muted);
  }

  strong {
    font-weight: 500;
    color: var(--ink-strong);
  }
}

/* 经营结论不是普通字段：三项连成一条决策摘要，整格浅染 + 3px 状态量规。
   颜色表达风险/动作状态，正文仍保持深色与 14px 阅读下限。 */
.decision-highlight-row {
  display: grid;
  grid-template-columns: 1fr 1fr 1.55fr;
  margin-top: 14px;
  overflow: hidden;
  border: 1px solid var(--line);

  > div {
    --decision-tone: var(--brand-600);

    position: relative;
    display: block;
    min-width: 0;
    padding: 12px 14px 13px 17px;
    overflow: hidden;
    background: color-mix(
      in srgb,
      var(--decision-tone) 7%,
      var(--surface-panel)
    );
    border: 0;
    border-right: 1px solid var(--line);

    &::before {
      position: absolute;
      inset: 0 auto 0 0;
      width: 3px;
      content: "";
      background: var(--decision-tone);
    }

    &:last-child {
      border-right: 0;
    }

    &.tone-danger {
      --decision-tone: var(--danger);
    }

    &.tone-warning {
      --decision-tone: var(--warning);
    }

    &.tone-success {
      --decision-tone: var(--success);
    }

    &.tone-muted {
      --decision-tone: var(--ink-faint);
    }
  }

  span {
    display: block;
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 600;
    color: var(--decision-tone);
    letter-spacing: 0.04em;
  }

  strong {
    display: block;
    margin-top: 5px;
    font-size: 14px;
    font-weight: 600;
    line-height: 1.55;
    color: var(--ink-strong);
    overflow-wrap: anywhere;
  }
}

.daily-trend-block {
  padding-top: 14px;
  margin-top: 14px;
  border-top: 1px solid var(--line);
}

.daily-trend-head {
  display: flex;
  gap: 10px;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 8px;

  span {
    font-size: 13.5px;
    font-weight: 600;
    color: var(--ink-strong);
  }

  small {
    font-size: 11px;
    color: var(--ink-faint);
  }
}

.availability-note,
.current-advice {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 12px 14px;
  margin-bottom: 14px;
  background: color-mix(in srgb, var(--warning) 8%, var(--surface-panel));
  border-left: 3px solid var(--warning);

  strong,
  span {
    font-size: 13.5px;
    line-height: 1.55;
  }

  strong {
    color: var(--ink-strong);
  }

  span {
    color: var(--ink-muted);
  }
}

.neutral-note,
.current-advice {
  margin-top: 14px;
  background: var(--surface-sunken);
  border-left-color: var(--line-strong);
}

.ad-current-note {
  &.tone-ok {
    background: color-mix(in srgb, var(--success) 7%, var(--surface-panel));
    border-left-color: var(--success);
  }

  &.tone-muted {
    background: var(--surface-sunken);
    border-left-color: var(--line-strong);
  }
}

/* 统一指标色卡(跨队列/详情/广告页同色):
   v-sales=销量/销速/广告销售额(品牌蓝) · v-cost=广告花费(橙) ·
   v-neg=亏损/高风险(红) · v-warn=观察档(橙) · v-pos=正常档(绿)。
   只染数值文本不铺底色;表格列仍只给异常上色(STYLE §5.3)。 */
.v-sales {
  color: var(--brand-ink);
}

.v-cost {
  color: var(--warning-ink);
}

.v-neg {
  font-weight: 600;
  color: var(--danger-ink);
}

.v-warn {
  font-weight: 600;
  color: var(--warning-ink);
}

.v-pos {
  color: var(--success-ink);
}

/* 流量词:产品身份下面一行,灰底 chip + mono 搜索量,不抢身份信息的视觉 */
.kw-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  margin-top: 6px;

  small {
    font-size: 13px;
    line-height: 1.45;
    color: var(--ink-faint);
  }
}

.kw-label {
  font-size: 13.5px;
  color: var(--ink-muted);
}

.kw-chip {
  display: inline-flex;
  gap: 5px;
  align-items: baseline;
  padding: 2px 8px;
  font-size: 13px;
  color: var(--ink-body);
  cursor: help;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);

  b {
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 600;
    color: var(--brand-ink);
  }
}

.purchase-head {
  margin-top: 18px;
}

.purchase-actions-head {
  flex-wrap: wrap;
  align-items: center;
}

.lc-timeline {
  display: flex;
  gap: 0;
  padding: 8px 0 12px;
  margin: 0;
  overflow-x: auto;
  list-style: none;

  li {
    position: relative;
    flex: 0 0 150px;
    min-width: 0;
    padding: 22px 14px 0 0;
    border-top: 1px solid var(--line);

    &:last-child {
      border-top-color: transparent;
    }
  }

  .lc-dot {
    position: absolute;
    top: -5px;
    left: 0;
    width: 9px;
    height: 9px;
    background: var(--surface-panel);
    border: 1px solid var(--ink-faint);
    border-radius: 50%;
  }

  /* 已到达=实心品牌色;代理值=虚线圈(推算,不是实测时间) */
  li.reached .lc-dot {
    background: var(--brand-600);
    border-color: var(--brand-600);
  }

  li.reached.proxy .lc-dot {
    background: var(--surface-panel);
    border: 1px dashed var(--warning);
  }

  .lc-body {
    display: flex;
    flex-direction: column;
    gap: 4px;
    align-items: flex-start;
  }

  strong {
    font-size: 13.5px;
    color: var(--ink-strong);
  }

  span {
    font-family: var(--font-mono);
    font-size: 13px;
    color: var(--ink-muted);
  }

  li:not(.reached) span {
    color: var(--ink-faint);
  }

  small {
    font-size: 11px;
    color: var(--ink-faint);
  }

  .lc-inference {
    font-size: 13.5px;
    color: var(--ink-muted);
  }
}

.lc-durations .negative {
  color: var(--danger-ink);
}

.ad-history {
  margin-top: 18px;
}

.ad-campaigns,
.ad-source-audit {
  margin-top: 18px;
}

.ad-campaigns .shipping-table-wrap {
  overflow-x: hidden;
}

.ad-campaign-table {
  min-width: 0;
  table-layout: fixed;

  th:nth-child(1) {
    width: 42%;
  }

  th:nth-child(2) {
    width: 18%;
  }

  th:nth-child(3) {
    width: 14%;
  }

  th:nth-child(4) {
    width: 26%;
  }

  td {
    overflow-wrap: anywhere;
  }

  td strong,
  td small {
    display: block;
  }

  td strong {
    font-size: 13.5px;
    font-weight: 500;
    color: var(--ink-strong);
  }

  td small {
    margin-top: 3px;
    font-family: var(--font-mono);
    font-size: 11px;
    line-height: 1.45;
    color: var(--ink-faint);
  }
}

.ad-state,
.source-status {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  padding: 2px 7px;
  font-size: 13.5px;
  line-height: 1.35;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);

  &.tone-ok {
    color: var(--success-ink);
    background: color-mix(in srgb, var(--success) 8%, var(--surface-panel));
    border-color: color-mix(in srgb, var(--success) 24%, var(--line));
  }

  &.tone-warn {
    color: var(--warning-ink);
    background: color-mix(in srgb, var(--warning) 8%, var(--surface-panel));
    border-color: color-mix(in srgb, var(--warning) 26%, var(--line));
  }

  &.tone-danger {
    color: var(--danger-ink);
    background: color-mix(in srgb, var(--danger) 7%, var(--surface-panel));
    border-color: color-mix(in srgb, var(--danger) 24%, var(--line));
  }

  &.tone-muted {
    color: var(--ink-muted);
    background: var(--surface-sunken);
  }
}

.ad-source-audit ul {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
  padding: 0;
  margin: 0;
  list-style: none;
}

.ad-source-audit li {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  min-height: 96px;
  padding: 10px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);

  strong {
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 13.5px;
    font-weight: 500;
    line-height: 1.5;
    color: var(--ink-strong);
    white-space: nowrap;
  }

  time {
    margin-top: auto;
    font-family: var(--font-mono);
    font-size: 11px;
    line-height: 1.5;
    color: var(--ink-faint);
    white-space: nowrap;
  }
}

.trend-range-switch {
  display: inline-flex;
  gap: 2px;
  padding: 2px;
  margin-left: auto;
  background: var(--surface-sunken);
  border: 1px solid var(--line);

  button {
    min-height: 28px;
    padding: 3px 10px;
    font-size: 13.5px;
    color: var(--ink-muted);
    cursor: pointer;
    background: transparent;
    border: 0;

    &.active {
      font-weight: 600;
      color: var(--brand-ink);
      background: var(--surface-panel);
      box-shadow: inset 0 -2px 0 var(--brand-600);
    }
  }
}

.empty-inline {
  margin: 8px 0 0;
  font-size: 13.5px;
  color: var(--ink-muted);
}

/* 审批后优先用 Amazon 货件状态；历史缺号单按明确兼容规则显示成功态。 */
.ship-progress {
  display: inline-block;
  padding: 1px 7px;
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--ink-muted);
  cursor: help;
  background: var(--surface-sunken);
  border-radius: var(--radius-md);

  &.progress-planned,
  &.progress-destocked,
  &.progress-arrival_due,
  &.progress-receipt_missing {
    color: var(--warning-ink);
    background: color-mix(in srgb, var(--warning) 13%, transparent);
  }

  &.progress-transit {
    color: var(--brand-ink);
    background: color-mix(in srgb, var(--brand-600) 9%, transparent);
  }

  &.progress-amazon-working,
  &.progress-amazon-shipped,
  &.progress-amazon-mixed {
    color: var(--brand-ink);
    background: color-mix(in srgb, var(--brand-600) 9%, transparent);
  }

  &.progress-amazon-receiving {
    color: var(--warning-ink);
    background: color-mix(in srgb, var(--warning) 13%, transparent);
  }

  &.progress-amazon-closed,
  &.progress-received_legacy {
    color: var(--success-ink);
    background: color-mix(in srgb, var(--success) 10%, transparent);
  }

  &.progress-amazon-canceled,
  &.progress-amazon-error {
    color: var(--danger-ink);
    background: color-mix(in srgb, var(--danger) 9%, transparent);
  }
}

.ship-fba-code,
.planned-shipment-status {
  display: block;
  margin-top: 4px;
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 1.5;
  color: var(--ink-faint);
}

.planned-shipment-status {
  font-family: var(--font-sans);
  font-size: 13.5px;
}

.ship-stage-line {
  padding: 3px 0;
  line-height: 1.5;

  & + & {
    border-top: 1px dashed var(--line);
  }

  small {
    display: block;
    font-family: var(--font-mono);
    font-size: 10.5px;
    color: var(--ink-faint);
  }
}

.ship-receipt-note,
.ship-stage-line .ship-receipt-note {
  display: block;
  margin-top: 4px;
  font-family: var(--font-sans);
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.ship-receipt-detail {
  max-width: 22em;
  margin-top: 4px;
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--ink-muted);
  overflow-wrap: anywhere;

  summary {
    cursor: pointer;
  }

  p {
    margin: 4px 0 0;
  }
}

.ship-identity-cell {
  white-space: nowrap;
}

.action-source-notes {
  margin-top: 24px;
  font-size: var(--text-base);
  line-height: 1.7;
  color: var(--ink-muted);

  td {
    vertical-align: top;
    overflow-wrap: anywhere;
  }

  th:first-child {
    width: 18%;
  }

  th:nth-child(2) {
    width: 34%;
  }
}

.purchase-shipping-section {
  > .compact-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }

  .supply-section-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding-top: 24px;

    h4 {
      margin: 0;
      font-size: var(--text-base);
      color: var(--ink-strong);
    }

    small {
      margin-left: 12px;
      font-size: var(--text-base);
      font-weight: 400;
      color: var(--ink-muted);
    }
  }

  .supply-section-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }

  .supply-table-wrap {
    overflow-x: auto;

    .shipping-table {
      min-width: 850px;
    }

    td {
      vertical-align: top;
    }

    summary {
      color: var(--brand-ink);
      cursor: pointer;
    }
  }

  > .el-pagination {
    justify-content: flex-end;
    margin-top: 12px;
  }

  .supply-help {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    align-items: start;
    gap: 16px;
    padding-top: 20px;
    margin-top: 24px;
    border-top: 1px solid var(--line);

    summary {
      width: fit-content;
      padding: 8px 12px;
      font-size: var(--text-base);
      color: var(--ink-strong);
      cursor: pointer;
      border: 1px solid var(--line);
      border-radius: var(--radius-control);
    }
  }

  .supply-help-content {
    font-size: var(--text-base);
    line-height: 1.7;
    color: var(--ink-muted);
    overflow-wrap: anywhere;
  }

  @media (max-width: 760px) {
    > .compact-grid {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .supply-help {
      grid-template-columns: minmax(0, 1fr);
    }
  }
}

.shipping-table-wrap.supply-table-wrap {
  overflow-x: visible;

  .shipping-table {
    min-width: 0;
    table-layout: fixed;

    th,
    td {
      overflow-wrap: anywhere;
    }
  }

  .ship-identity-cell {
    white-space: normal;
  }

  .purchase-plan-remark {
    white-space: pre-wrap;
    line-height: 1.65;
    font-size: var(--text-base);
  }

  .ship-receipt-detail {
    max-width: 100%;
  }
}

.shipping-table-wrap {
  margin-top: 14px;
  overflow-x: auto;
  border: 1px solid var(--line);
}

.shipping-table {
  width: 100%;
  min-width: 760px;
  border-spacing: 0;
  border-collapse: collapse;

  th,
  td {
    padding: 10px 12px;
    font-size: 13.5px;
    text-align: left;
    border-bottom: 1px solid var(--line);
  }

  th {
    font-size: 13.5px;
    font-weight: 500;
    color: var(--ink-muted);
    background: var(--surface-sunken);
  }

  tr:last-child td {
    border-bottom: 0;
  }

  .numeric {
    font-family: var(--font-mono);
    text-align: right;
  }
}

.inline-empty {
  padding: 24px 14px;
  margin-top: 14px;
  font-size: 13.5px;
  line-height: 1.55;
  color: var(--ink-muted);
  text-align: center;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
}

.record-fold {
  border-bottom: 1px solid var(--line);

  > summary {
    padding: 16px 0;
    font-size: var(--text-base);
    color: var(--ink-strong);
    cursor: pointer;

    span {
      margin-left: 12px;
      font-weight: 400;
      color: var(--ink-muted);
    }

    &:focus-visible {
      outline: 2px solid var(--brand-600);
      outline-offset: 2px;
    }
  }

  &[open] {
    padding-bottom: 16px;
  }
}

.action-timeline {
  padding: 0;
  margin: 0;
  list-style: none;

  li {
    display: grid;
    grid-template-columns: 150px minmax(0, 1fr);
    gap: 16px;
    padding: 13px 4px;
    border-bottom: 1px solid var(--line);
  }

  time {
    font-family: var(--font-mono);
    font-size: 12px;
    color: var(--ink-faint);
  }

  div {
    min-width: 0;
  }

  strong {
    font-size: 14px;
    color: var(--ink-strong);
  }

  p,
  span {
    font-size: 13.5px;
    line-height: 1.55;
  }

  p {
    margin: 5px 0;
    color: var(--ink-body);
    overflow-wrap: anywhere;
  }

  .action-evidence {
    padding: 7px 9px;
    color: var(--ink-muted);
    background: var(--surface-sunken);
    border-left: 3px solid var(--line-strong);
  }

  span {
    color: var(--ink-muted);
  }
}

.decision-record-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0;
  margin-bottom: 5px;
  border: 1px solid var(--line);

  section {
    min-width: 0;
    padding: 8px 11px;
    border-right: 1px solid var(--line);

    &:nth-child(2) {
      border-right: 0;
    }

    &:last-child {
      grid-column: 1 / -1;
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      gap: 3px 10px;
      align-items: baseline;
      padding-block: 7px;
      border-top: 1px solid var(--line);
      border-right: 0;

      small,
      .decision-comparison {
        grid-column: 1 / -1;
      }

      p {
        margin: 0;
      }

      .decision-data-label {
        margin-top: 0;
      }
    }
  }

  small,
  strong {
    display: block;
  }

  small {
    margin-bottom: 3px;
    font-family: var(--font-mono);
    font-size: 11px;
    color: var(--ink-faint);
  }

  .decision-comparison {
    color: var(--brand-700);
  }

  .decision-data-label {
    margin-top: 8px;
  }
}

.decision-timeline {
  li {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
    padding-block: 8px;
  }
}

.record-fold > .current-advice {
  flex-direction: row;
  gap: 8px;
  align-items: baseline;
  padding: 7px 10px;
  margin-block: 8px;

  span {
    flex: 0 0 auto;
  }
}

.judgment-evidence {
  margin-top: 7px;

  p {
    margin: 3px 0 0;
  }
}

.decision-record-meta {
  display: block;
  font-size: var(--text-sm);
}

@media (width <= 1180px) {
  .ad-source-audit ul {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .product-layout {
    flex-direction: column;
  }

  .analysis-panel {
    max-height: none;
    width: 100%;
  }
}

@media (width <= 900px) {
  .ad-source-audit ul {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .decision-record-grid {
    grid-template-columns: 1fr;

    section {
      border-right: 0;
      border-bottom: 1px solid var(--line);

      &:last-child {
        border-bottom: 0;
      }
    }
  }

  .fact-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .fact-grid.inventory-context-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .business-status-row {
    grid-template-columns: 1fr;

    > div {
      border-right: 0;
      border-bottom: 1px solid var(--line);

      &:last-child {
        border-bottom: 0;
      }
    }
  }

  .decision-highlight-row {
    grid-template-columns: 1fr;

    > div {
      border-right: 0;
      border-bottom: 1px solid var(--line);

      &:last-child {
        border-bottom: 0;
      }
    }
  }
}

@media (width <= 640px) {
  .ad-source-audit ul {
    grid-template-columns: 1fr;
  }

  .change-diff-grid {
    grid-template-columns: 1fr;
    gap: 12px;
  }

  .product-detail-page {
    padding: 0 12px 32px;
  }

  .boundary-note,
  .data-errors {
    flex-direction: column;
    align-items: flex-start;
  }

  .ad-head-actions {
    align-items: flex-start;
  }

  .ad-source-audit li {
    grid-template-columns: 1fr;
    gap: 6px;

    time {
      white-space: normal;
    }
  }

  .product-summary {
    flex-wrap: wrap;
    align-items: flex-start;
  }

  .product-title-block {
    flex-basis: calc(100% - 82px);

    h3 {
      white-space: normal;
    }
  }

  .product-facts {
    > div {
      flex: 1 1 46%;
      min-width: 0;
      padding: 0 10px;

      &:nth-child(odd) {
        padding-left: 0;
        border-left: 0;
      }
    }
  }

  .product-identity-facts > div:nth-child(n + 3) {
    margin-top: 8px;
  }

  .summary-status {
    flex-flow: row wrap;
    align-items: flex-start;
    width: 100%;
  }

  .section-content {
    min-height: 0;
    padding: 14px;
  }

  .fact-grid,
  .compact-grid {
    grid-template-columns: 1fr;
  }

  .listing-review-note {
    align-items: flex-start;
    flex-direction: column;
    gap: 4px;
  }

  .review-insights-head {
    flex-direction: column;
    gap: 6px;
  }

  .review-topic-grid {
    grid-template-columns: 1fr;

    > div + div {
      border-top: 1px solid var(--line);
      border-left: 0;
    }
  }

  .explanation-row > div,
  .action-timeline li {
    grid-template-columns: 1fr;
    gap: 4px;
  }
}
</style>
