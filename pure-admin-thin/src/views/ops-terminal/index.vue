<script setup lang="ts">
import { localProductImage } from "@/utils/imageDisplay";
import { prefetchPublicImages } from "@/utils/publicImageCache";
import {
  computed,
  nextTick,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch
} from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import { QueuePageCache } from "./queuePageCache";
import { prepareFeedbackWrite } from "./feedback-version";
import { useRestockTracking } from "./useRestockTracking";
import type { ExecutionView } from "@/api/restock-execution";
import { executionViews, normalizeExecutionView, pendingPurchaseDispatchSummary } from "./execution-advice";
import {
  queueStockout
} from "./queue-quantity-columns";
import { queueExecutionColumns } from "./queue-execution-columns";
import ProcurementBasis from "./components/ProcurementBasis.vue";
import RestockRemarkDialog from "./components/RestockRemarkDialog.vue";
import RestockDaysDialog from "./components/RestockDaysDialog.vue";
import { latestRestockRemark, restockRemarkWrite } from "./restock-remark";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import { SharedQueueRequest } from "./sharedQueueRequest";
import {
  scopeOptions,
  reconcileScope,
  canonicalScopeShop,
  type ScopeSelection
} from "./queueFilters";
import { Refresh, Search } from "@element-plus/icons-vue";
import {
  fetchOpsTerminalQueue,
  fetchMyTagNames,
  fetchMyOfferTags,
  saveMyOfferTags,
  opsDecisionRevision,
  saveOpsDecision,
  savePrecisionFeedback,
  type OpsProductRow,
  type OpsDiagnosisAction,
  type OpsQueueItem,
  type OpsQueuePayload,
  type OpsQueueState,
  type OpsWorkspace
} from "@/api/ops-terminal";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import NewProductPurchase from "./components/NewProductPurchase.vue";
import TodayRestock from "./components/TodayRestock.vue";
import { parsePlanSkuInput } from "./plan-sku-input";
import { catalogPurchaseKey, type CatalogFirstPurchaseStatus, type CatalogPurchaseRow } from "@/api/catalog-purchase";
import RestockGuide from "./components/RestockGuide.vue";
import ShippingLaunchPanel from "./components/ShippingLaunchPanel.vue";
import PurchaseCart from "./components/PurchaseCart.vue";
import { usePurchaseCartHook } from "@/store/modules/purchaseCart";
import PurchaseActions from "./components/PurchaseActions.vue";
import PurchaseTraceBatch from "./components/PurchaseTraceBatch.vue";
import ShippingTraceStatus from "./components/ShippingTraceStatus.vue";
import { createShippingTracePrecheck, type ShippingTraceCheck } from "./shipping-trace-precheck";
import { purchaseTraceBatchSource, purchaseTraceShopOptions } from "@/api/purchase-actions";
import { purchasePlanTarget } from "./purchase-plan-batch";
import ShippingCart from "./components/ShippingCart.vue";
import { useShippingCartHook } from "@/store/modules/shippingCart";
import { shippingPlanTarget } from "./shipping-plan-batch";
import { fetchChainSummary, type ChainSummaryItem } from "@/api/restock-chain";
import { chainKey, summaryText, summaryTone } from "./restock-chain";
import {
  amazonListingUrl,
  decisionEvidenceText,
  productIdentity,
  queueStateBadge,
  workReason
} from "./model";

// 动态路由 name=AmzRestockWorkbench 且 keepAlive=true，组件名必须一致。
defineOptions({ name: "AmzRestockWorkbench" });

const route = useRoute();
const router = useRouter();
const STORAGE_KEY = "ops-terminal:workspace";
const RETURN_CONTEXT_KEY = "ops-terminal:return-context";
const RETURN_CONTEXT_TTL = 30 * 60 * 1000;
const PAGE_SIZES = [25, 50, 100];
let loadedAt = 0;
let loadedDecisionRevision = -1;
let loadedCacheScope = "";
const pageCache = new QueuePageCache<OpsQueuePayload>();
const sharedQueueRequest = new SharedQueueRequest<any>();
const userStore = useUserStoreHook();
let activeQueryKey = "";
function cacheScope() {
  return JSON.stringify([
    userStore.username,
    opsDecisionRevision,
    new Date().toDateString()
  ]);
}

const stateKeys: OpsQueueState[] = [
  "pending",
  "review",
  "tracking",
  "blocked",
  "all"
];
const diagnosisActionKeys: OpsDiagnosisAction[] = [
  "强制清仓",
  "止损清仓",
  "优化广告",
  "观察",
  "加码"
];
const workspaceKeys: OpsWorkspace[] = ["business", "ads", "restock", "listing"];

function queryText(value: unknown) {
  return Array.isArray(value) ? String(value[0] || "") : String(value || "");
}

function gradeTone(value: unknown) {
  const grade = String(value || "")
    .trim()
    .toUpperCase();
  if (grade.endsWith("S")) return "premium";
  if (grade.endsWith("A")) return "success";
  if (grade.endsWith("B")) return "brand";
  if (grade.endsWith("C")) return "warning";
  if (grade.endsWith("D")) return "danger";
  return "muted";
}

// 与产品诊断页同一套动作色(index.scss --act-*),不再借用状态色
function diagnosisTone(action: OpsDiagnosisAction | null | undefined) {
  if (action === "强制清仓") return "force";
  if (action === "止损清仓") return "stop";
  if (action === "优化广告") return "ad";
  if (action === "加码") return "push";
  return "watch";
}

function initialState(): OpsQueueState {
  const value = queryText(route.query.state) as OpsQueueState;
  if (stateKeys.includes(value)) return value;
  return queryText(route.query.view) === "restock" ? "all" : "pending";
}

function storedWorkspace(): OpsWorkspace {
  const queryValue = queryText(route.query.workspace) as OpsWorkspace;
  if (workspaceKeys.includes(queryValue)) return queryValue;
  if (queryText(route.query.view) === "restock") return "restock";
  try {
    const saved = localStorage.getItem(STORAGE_KEY) as OpsWorkspace;
    if (workspaceKeys.includes(saved)) return saved;
  } catch {
    // localStorage 被浏览器策略禁用时使用默认视图。
  }
  return "business";
}

const payload = ref<OpsQueuePayload | null>(null);
const loading = ref(false);
const refreshing = ref(false);
const loadError = ref("");
const shop = ref(queryText(route.query.shop) || "all");
const operator = ref(queryText(route.query.operator) || "all");
const team = ref(queryText(route.query.team) || "all");
const tag = ref(queryText(route.query.tag));
const diagnosisAction = ref<OpsDiagnosisAction | "all">(
  diagnosisActionKeys.includes(
    queryText(route.query.action) as OpsDiagnosisAction
  )
    ? (queryText(route.query.action) as OpsDiagnosisAction)
    : "all"
);
const grades = ref(queryText(route.query.grade).split(",").filter(Boolean));
const gradeOptions = [
  "S",
  "A",
  "B",
  "C",
  "D",
  "新S",
  "新A",
  "新B",
  "新C",
  "新D",
  "NEW"
];
const tagOptions = ref<string[]>([]);
const tagLoadError = ref(false);
async function loadTagOptions() {
  try {
    tagOptions.value = (await fetchMyTagNames()).tags;
    tagLoadError.value = false;
  } catch {
    tagLoadError.value = true;
  }
}
const search = ref(queryText(route.query.search));
const searchDraft = ref(search.value);
type PurchaseView = "today" | "offers" | "catalog";
function purchaseViewFromRoute(): PurchaseView {
  const value = queryText(route.query.purchaseView);
  return value === "today" ? "today" : value === "new" ? "catalog" : "offers";
}
const purchaseView = ref<PurchaseView>(purchaseViewFromRoute());
const catalogFirstPurchaseStatusOptions: { label: string; value: CatalogFirstPurchaseStatus | "all" }[] = [
  { label: "全部首次采购状态", value: "all" },
  { label: "首采计划处理中", value: "planned" },
  { label: "采购中", value: "ordered" },
  { label: "已采购过", value: "purchased" },
  { label: "未首单", value: "unknown" }
];
function normalizedCatalogFirstPurchaseStatus(value: unknown): CatalogFirstPurchaseStatus | "all" {
  return catalogFirstPurchaseStatusOptions.find(item => item.value === queryText(value))?.value || "all";
}
const catalogOperator = ref(queryText(route.query.catalogOperator) || operator.value);
const catalogFirstPurchaseStatus = ref(normalizedCatalogFirstPurchaseStatus(route.query.catalogFirstPurchaseStatus));
const catalogSearch = ref(queryText(route.query.catalogSearch));
const catalogSearchDraft = ref(catalogSearch.value);
const catalogOperators = ref<string[]>([]);
const catalogQueueRef = ref<InstanceType<typeof NewProductPurchase>>();
const todayRestockRef = ref<InstanceType<typeof TodayRestock>>();
const todayPurchaseCart = ref<InstanceType<typeof PurchaseCart>>();
const todayShippingCart = ref<InstanceType<typeof ShippingCart>>();
const catalogMode = computed(() => purchaseView.value === "catalog");
const offersMode = computed(() => purchaseView.value === "offers");
const todayMode = computed(() => purchaseView.value === "today");
const todayVisited = ref(todayMode.value);
const todayOperators = ref<string[]>([]);
const purchaseViews = [
  { label: "今日备货", value: "today" as const },
  { label: "经营商品", value: "offers" as const },
  { label: "新品首采", value: "catalog" as const }
];
watch(todayMode, value => { if (value) todayVisited.value = true; });
const SEARCH_MAX_TERMS = 50;
const SEARCH_TERM_MAX_LENGTH = 120;
const queueState = ref<OpsQueueState>(initialState());
const workspace = ref<OpsWorkspace>(storedWorkspace());
const page = ref(Math.max(1, Number(queryText(route.query.page)) || 1));
const pageSize = ref(normalizedPageSize(route.query.size));
const selectedKey = ref("");
const expandedNames = ref<Record<string, boolean>>({});
const expandedDetails = ref<Record<string, boolean>>({});
const desktopTableRef = ref<HTMLElement | null>(null);
const shippingLaunchRef = ref<{ refresh: () => void } | null>(null);
let requestSequence = 0;
let requestController: AbortController | null = null;
let activationCount = 0;
const componentActive = ref(true);
const workbenchPath = route.path;

const executionView = ref<ExecutionView>(normalizeExecutionView(queryText(route.query.executionView)));
const visibleExecutionViews = computed(() => executionViews.filter(item =>
  item.group !== "历史视图" || item.value === executionView.value
));
const executionViewGroups = ["执行清单", "跟进与风险", "历史视图"];
const moreFiltersOpen = ref(false);
const moreFilterCount = computed(() =>
  Number(Boolean(tag.value)) + Number(team.value !== "all") +
  Number(grades.value.length > 0)
);

interface QueueQuery {
  executionView: ExecutionView;
  grade: string;
  tag: string;
  action: OpsDiagnosisAction | "all";
  shop: string;
  operator: string;
  team: string;
  search: string;
  state: OpsQueueState;
  page: number;
  size: number;
}

interface WorkbenchRouteContext extends QueueQuery {
  workspace: OpsWorkspace;
}

interface QueueReturnContext {
  path: string;
  query: QueueQuery;
  workspace: OpsWorkspace;
  selectedKey: string;
  desktopScrollTop: number;
  windowScrollY: number;
  savedAt: number;
}

interface LoadOptions {
  forceRefresh?: boolean;
  forceBlocking?: boolean;
  resetSelection?: boolean;
}

const loadedQuery = ref<QueueQuery | null>(null);
watch(
  () => userStore.username,
  () => {
    pageCache.clear();
    sharedQueueRequest.cancel();
    requestSequence++;
    requestController?.abort();
    requestController = null;
    payload.value = null;
    loadedQuery.value = null;
    loading.value = false;
    refreshing.value = false;
    selectedKey.value = "";
    tagOptions.value = [];
    clearReturnContext();
  },
  { flush: "sync" }
);
const queueBusy = computed(() => loading.value || refreshing.value);
const searchInputTerms = computed(() => {
  const seen = new Set<string>();
  return searchDraft.value.split(/\r?\n/).map(term => term.trim()).filter(term => {
    const key = term.toLocaleLowerCase();
    if (!term || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
});
const searchResultSummary = computed(() => {
  const summary = payload.value?.searchSummary;
  if (queueBusy.value || !summary || JSON.stringify(summary.terms.map(term => term.toLocaleLowerCase())) !==
    JSON.stringify(searchInputTerms.value.map(term => term.toLocaleLowerCase()))) return null;
  return summary;
});
let memoryReturnContext: QueueReturnContext | null = null;

function layoutScrollTop() {
  return (
    document.querySelector<HTMLElement>(".app-main .el-scrollbar__wrap")
      ?.scrollTop || window.scrollY
  );
}

function setLayoutScrollTop(value: number) {
  const top = Math.max(0, Number(value) || 0);
  const container = document.querySelector<HTMLElement>(
    ".app-main .el-scrollbar__wrap"
  );
  if (container) container.scrollTop = top;
  else window.scrollTo(0, top);
}

function normalizedPage(value: unknown) {
  const parsed = Number(queryText(value));
  return Number.isFinite(parsed) && parsed >= 1 ? Math.floor(parsed) : 1;
}

function normalizedPageSize(value: unknown) {
  const parsed = Number(queryText(value));
  return PAGE_SIZES.includes(parsed) ? parsed : 25;
}

function currentQueueQuery(): QueueQuery {
  return {
    shop: shop.value,
    operator: operator.value,
    team: team.value,
    tag: tag.value,
    action: diagnosisAction.value,
    executionView: executionView.value,
    grade: [...grades.value].sort().join(","),
    search: search.value,
    state: queueState.value,
    page: page.value,
    size: pageSize.value
  };
}

function sameQueueQuery(left: QueueQuery, right: QueueQuery) {
  return (
    left.shop === right.shop &&
    left.operator === right.operator &&
    left.team === right.team &&
    left.tag === right.tag &&
    left.action === right.action &&
    left.executionView === right.executionView &&
    left.grade === right.grade &&
    left.search === right.search &&
    left.state === right.state &&
    left.page === right.page &&
    left.size === right.size
  );
}

function routeContext(): WorkbenchRouteContext {
  const rawState = queryText(route.query.state) as OpsQueueState;
  const nextState = stateKeys.includes(rawState)
    ? rawState
    : queryText(route.query.view) === "restock"
      ? "all"
      : "pending";
  const rawWorkspace = queryText(route.query.workspace) as OpsWorkspace;
  const nextWorkspace: OpsWorkspace = workspaceKeys.includes(rawWorkspace)
    ? rawWorkspace
    : queryText(route.query.view) === "restock"
      ? "restock"
      : (() => {
          try {
            const saved = localStorage.getItem(STORAGE_KEY) as OpsWorkspace;
            return workspaceKeys.includes(saved) ? saved : "business";
          } catch {
            return "business";
          }
        })();
  return {
    shop: queryText(route.query.shop) || "all",
    operator: queryText(route.query.operator) || "all",
    team: queryText(route.query.team) || "all",
    tag: queryText(route.query.tag),
    executionView: normalizeExecutionView(queryText(route.query.executionView)),
    action: diagnosisActionKeys.includes(
      queryText(route.query.action) as OpsDiagnosisAction
    )
      ? (queryText(route.query.action) as OpsDiagnosisAction)
      : "all",
    grade: queryText(route.query.grade),
    search: queryText(route.query.search),
    state: nextState,
    page: normalizedPage(route.query.page),
    size: normalizedPageSize(route.query.size),
    workspace: nextWorkspace
  };
}

function routeContextSignature(value = routeContext()) {
  return JSON.stringify([
    value.shop,
    value.operator,
    value.team,
    value.tag,
    value.action,
    value.executionView,
    value.grade,
    value.search,
    value.state,
    value.page,
    value.size,
    value.workspace
  ]);
}

let lastHandledRouteSignature = routeContextSignature();

function applyRouteContext() {
  const next = routeContext();
  const signature = routeContextSignature(next);
  if (signature === lastHandledRouteSignature) {
    return { dataChanged: false, workspaceChanged: false };
  }
  lastHandledRouteSignature = signature;

  const dataChanged = !sameQueueQuery(currentQueueQuery(), next);
  const workspaceChanged = workspace.value !== next.workspace;
  if (dataChanged) {
    shop.value = next.shop;
    operator.value = next.operator;
    team.value = next.team;
    tag.value = next.tag;
    diagnosisAction.value = next.action;
    executionView.value = next.executionView;
    grades.value = next.grade.split(",").filter(Boolean);
    search.value = next.search;
    searchDraft.value = next.search;
    queueState.value = next.state;
    page.value = next.page;
    pageSize.value = next.size;
  }
  if (workspaceChanged) workspace.value = next.workspace;
  return { dataChanged, workspaceChanged };
}

async function syncCommittedRoute(query: QueueQuery) {
  if (route.path !== workbenchPath) return;
  const alreadyCanonical =
    queryText(route.query.state) === query.state &&
    queryText(route.query.workspace) === workspace.value &&
    (queryText(route.query.shop) || "all") === query.shop &&
    (queryText(route.query.operator) || "all") === query.operator &&
    (queryText(route.query.team) || "all") === query.team &&
    queryText(route.query.tag) === query.tag &&
    (queryText(route.query.action) || "all") === query.action &&
    !queryText(route.query.restockSuggestion) &&
    normalizeExecutionView(queryText(route.query.executionView)) === query.executionView &&
    queryText(route.query.grade) === query.grade &&
    queryText(route.query.search) === query.search &&
    normalizedPage(route.query.page) === query.page &&
    normalizedPageSize(route.query.size) === query.size &&
    !queryText(route.query.view);
  if (alreadyCanonical) return;

  const nextQuery: Record<string, any> = {
    ...route.query,
    state: query.state,
    workspace: workspace.value,
    shop: query.shop,
    operator: query.operator,
    team: query.team,
    tag: query.tag || undefined,
    action: query.action === "all" ? undefined : query.action,
    executionView: query.executionView === "all" ? undefined : query.executionView,
    grade: query.grade || undefined,
    page: String(query.page),
    size: String(query.size)
  };
  delete nextQuery.view;
  delete nextQuery.restockSuggestion;
  if (query.search) nextQuery.search = query.search;
  else delete nextQuery.search;

  try {
    await router.replace({ path: workbenchPath, query: nextQuery });
    lastHandledRouteSignature = routeContextSignature();
  } catch {
    // URL 同步失败不撤销已经成功加载的数据；旧签名也不会反向覆盖内存状态。
  }
}

function isAbortError(error: any) {
  return (
    error?.name === "AbortError" ||
    error?.name === "CanceledError" ||
    error?.code === "ERR_CANCELED" ||
    error?.__CANCEL__ === true
  );
}

function persistReturnContext(row: OpsProductRow) {
  const committedQuery = loadedQuery.value;
  if (!committedQuery) return;
  const context: QueueReturnContext = {
    path: workbenchPath,
    query: { ...committedQuery },
    workspace: workspace.value,
    selectedKey: productIdentity(row),
    desktopScrollTop: desktopTableRef.value?.scrollTop || 0,
    windowScrollY: layoutScrollTop(),
    savedAt: Date.now()
  };
  memoryReturnContext = context;
  try {
    sessionStorage.setItem(RETURN_CONTEXT_KEY, JSON.stringify(context));
  } catch {
    // sessionStorage 被浏览器策略禁用时，KeepAlive 内存状态仍可恢复。
  }
}

function readReturnContext() {
  if (memoryReturnContext) return memoryReturnContext;
  try {
    const raw = sessionStorage.getItem(RETURN_CONTEXT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as QueueReturnContext;
    if (
      !parsed ||
      parsed.path !== workbenchPath ||
      Date.now() - Number(parsed.savedAt) > RETURN_CONTEXT_TTL
    ) {
      sessionStorage.removeItem(RETURN_CONTEXT_KEY);
      return null;
    }
    memoryReturnContext = parsed;
    return parsed;
  } catch {
    return null;
  }
}

function clearReturnContext() {
  memoryReturnContext = null;
  try {
    sessionStorage.removeItem(RETURN_CONTEXT_KEY);
  } catch {
    // 不影响当前页面状态。
  }
}

const queueRows = computed(() => payload.value?.items || []);
const {
  pending: trackingPending,
  error: trackingError,
  reload: reloadTracking,
  taskFor
} = useRestockTracking(() => ({
  enabled:
    offersMode.value &&
    componentActive.value &&
    router.hasRoute("RestockTracking") &&
    !queueBusy.value &&
    !!loadedQuery.value &&
    sameQueueQuery(currentQueueQuery(), loadedQuery.value) &&
    loadedCacheScope === cacheScope(),
  scope: JSON.stringify([cacheScope(), currentQueueQuery(), loadedQuery.value]),
  items: queueRows.value.slice(0, pageSize.value).map(row => ({
    sid: String(row.sid || ""),
    asin: row.asin,
    sellerSku: row.sku
  }))
}));

function restockTask(row: OpsQueueItem) {
  return taskFor({
    sid: String(row.sid || ""),
    asin: row.asin,
    sellerSku: row.sku
  });
}

function openRestockTracking(row: OpsQueueItem) {
  const task = restockTask(row);
  if (
    !task ||
    queueBusy.value ||
    !router.hasRoute("RestockTracking")
  )
    return;
  persistReturnContext(row);
  void router.push({
    name: "RestockTracking",
    query: { taskId: String(task.taskId) }
  });
}

// 补货链路徽标:当前页的 offer 批量取一次摘要,和详情页链路同源。
const chainItems = ref<Record<string, ChainSummaryItem>>({});
let chainRequest = 0;
watch(
  () =>
    JSON.stringify(
      (offersMode.value && componentActive.value ? queueRows.value : [])
        .slice(0, pageSize.value)
        .map(r => [String(r.sid || ""), r.asin, r.sku])
    ),
  async key => {
    const request = ++chainRequest;
    chainItems.value = {};
    const offers = (JSON.parse(key) as string[][]).filter(
      ([sid, asin, sku]) => sid && asin && sku
    );
    if (!offers.length) return;
    try {
      const { items } = await fetchChainSummary(
        offers.map(([sid, asin, sku]) => ({ sid, asin, seller_sku: sku }))
      );
      if (request !== chainRequest) return;
      chainItems.value = Object.fromEntries(
        items.map(i => [chainKey(i.sid, i.asin, i.sellerSku), i])
      );
    } catch {
      /* 徽标是附加信息,取不到就不显示,不打断队列 */
    }
  },
  { immediate: true }
);
const chainOf = (row: OpsQueueItem) =>
  chainItems.value[
    chainKey(String(row.sid || ""), row.asin || "", row.sku || "")
  ];

const stateCounts = computed(
  () =>
    payload.value?.stateCounts || {
      pending: 0,
      review: 0,
      tracking: 0,
      blocked: 0,
      quiet: 0,
      all: 0
    }
);
const diagnosisCounts = computed(
  () =>
    payload.value?.diagnosisCounts || {
      强制清仓: 0,
      止损清仓: 0,
      优化广告: 0,
      观察: 0,
      加码: 0
    }
);
// 五个数字与产品诊断同口径;诊断还含断货停售等不在经营队列的链接,点开动作只能列出队列内的
const diagnosisOutsideQueue = computed(() => {
  const queue = payload.value?.diagnosisQueueCounts;
  if (payload.value?.diagnosisCountsSource !== "diagnosis" || !queue) return 0;
  return diagnosisActionKeys.reduce(
    (sum, key) =>
      sum + Math.max(0, (diagnosisCounts.value[key] || 0) - (queue[key] || 0)),
    0
  );
});
const activeDiagnosisFilter = computed(() =>
  diagnosisAction.value === "all" ? "" : diagnosisAction.value
);
const allObjectsLabel = computed(() =>
  activeDiagnosisFilter.value
    ? `${activeDiagnosisFilter.value}对象`
    : "全部经营对象"
);

const stateOptions = computed(() => [
  {
    key: "pending" as const,
    label: "周重点待判断",
    count: stateCounts.value.pending
  },
  {
    key: "review" as const,
    label: "到期复盘",
    count: stateCounts.value.review
  },
  {
    key: "tracking" as const,
    label: "跟踪中",
    count: stateCounts.value.tracking
  },
  {
    key: "blocked" as const,
    label: "产品沉淀池",
    count: stateCounts.value.blocked
  },
  {
    key: "all" as const,
    label: allObjectsLabel.value,
    count: stateCounts.value.all
  }
]);

const diagnosisOptions = computed(() =>
  diagnosisActionKeys.map(action => ({
    action,
    count: diagnosisCounts.value[action],
    tone: diagnosisTone(action)
  }))
);

const selectedRow = computed(
  () =>
    queueRows.value.find(row => productIdentity(row) === selectedKey.value) ||
    null
);

const executionColumns = computed(() => Object.fromEntries(
  queueRows.value.map(row => [productIdentity(row), queueExecutionColumns(row)])
));
function executionOf(row: OpsProductRow) {
  return executionColumns.value[productIdentity(row)];
}

async function restoreReturnContext(
  requestedQuery: QueueQuery,
  sequence: number
) {
  const context = readReturnContext();
  if (!context) return;
  if (
    context.workspace !== workspace.value ||
    !sameQueueQuery(context.query, requestedQuery)
  ) {
    clearReturnContext();
    return;
  }

  await nextTick();
  if (sequence !== requestSequence) return;
  const matchedRow = queueRows.value.find(
    item => productIdentity(item) === context.selectedKey
  );
  selectedKey.value = matchedRow
    ? context.selectedKey
    : queueRows.value[0]
      ? productIdentity(queueRows.value[0])
      : "";
  if (desktopTableRef.value) {
    desktopTableRef.value.scrollTop = matchedRow ? context.desktopScrollTop : 0;
  }
  setLayoutScrollTop(matchedRow ? context.windowScrollY : 0);
  clearReturnContext();
}

const freshness = computed(() => {
  const sources = Object.values(payload.value?.snapshotSources || {})
    .filter(source => source.matchedCount > 0);
  if (!sources.length) return "";
  const timestamps = sources.map(source => {
    const raw = source.generatedAt?.replace(" ", "T") || "";
    return Date.parse(
      /(Z|[+-]\d{2}:?\d{2})$/i.test(raw) ? raw : `${raw}+08:00`
    );
  });
  if (timestamps.some(timestamp => !Number.isFinite(timestamp))) return "";
  return new Date(Math.min(...timestamps) + 8 * 3600000)
    .toISOString().slice(0, 19).replace("T", " ");
});

function scopeNameFor(query: QueueQuery) {
  if (query.tag) return `我的标签「${query.tag}」`;
  if (query.shop !== "all") return query.shop;
  if (query.operator !== "all") return `${query.operator}的经营范围`;
  if (query.team !== "all") return `${query.team}小组`;
  return "全部可见店铺";
}

const scopeName = computed(() => scopeNameFor(currentQueueQuery()));
const loadedScopeName = computed(() =>
  scopeNameFor(loadedQuery.value || currentQueueQuery())
);
const loadedQueueState = computed(
  () => loadedQuery.value?.state || queueState.value
);
const queueLoadingText = computed(() => {
  const state = stateOptions.value.find(item => item.key === queueState.value);
  const keyword = search.value ? ` · 关键词「${search.value}」` : "";
  return `正在查询 ${scopeName.value}${keyword} · ${state?.label || "产品"} · 第 ${page.value} 页`;
});

const hasActiveFilters = computed(
  () =>
    shop.value !== "all" ||
    operator.value !== "all" ||
    team.value !== "all" ||
    Boolean(tag.value) ||
    diagnosisAction.value !== "all" ||
    executionView.value !== "all" ||
    grades.value.length > 0 ||
    Boolean(search.value || searchDraft.value.trim())
);

const scopeCaption = computed(() => {
  return `${loadedScopeName.value}${freshness.value ? ` · 备货更新时间：${freshness.value}` : ""}`;
});

function unwrap<T>(response: any): T {
  return (response?.data ?? response) as T;
}

async function loadData(options: LoadOptions = {}) {
  if (!offersMode.value) return;
  const requestedQuery = currentQueueQuery();
  const requestedKey = JSON.stringify(requestedQuery);
  const requestedScope = cacheScope();
  const inFlightKey = `${requestedScope}:${requestedKey}`;
  // Re-selecting the same in-flight filter must not abort and restart its query.
  if (
    requestController &&
    activeQueryKey === inFlightKey &&
    !options.forceRefresh
  )
    return;
  const sequence = ++requestSequence;
  requestController?.abort();
  const controller = new AbortController();
  requestController = controller;
  activeQueryKey = inFlightKey;
  if (options.forceRefresh) {
    pageCache.clear();
    sharedQueueRequest.cancel();
  }
  const cached = options.forceRefresh
    ? null
    : pageCache.get(requestedScope, requestedKey);
  const queryChanged =
    !loadedQuery.value || !sameQueueQuery(requestedQuery, loadedQuery.value);
  const shouldBlock =
    !payload.value || queryChanged || options.forceBlocking === true;
  loading.value = !cached && shouldBlock;
  refreshing.value = !cached && !shouldBlock;
  loadError.value = "";
  try {
    const response = cached
      ? { data: cached.value, requestedState: requestedQuery.state }
      : await sharedQueueRequest.get(
          `${requestedScope}:${JSON.stringify({ ...requestedQuery, state: requestedQuery.page === 1 && requestedQuery.size === 25 ? "cards" : requestedQuery.state })}`,
          signal =>
            fetchOpsTerminalQueue(
              {
                shop: requestedQuery.shop,
                operator: requestedQuery.operator,
                team: requestedQuery.team,
                tag: requestedQuery.tag || undefined,
                grade: requestedQuery.grade || undefined,
                search: requestedQuery.search || undefined,
                diagnosis_action: requestedQuery.action,
                execution_view: requestedQuery.executionView,
                state: requestedQuery.state,
                page: requestedQuery.page,
                size: requestedQuery.size,
                include_state_pages: requestedQuery.page === 1 && requestedQuery.size === 25,
                compact: true
              },
              signal
            ).then(data => ({
              data: unwrap<OpsQueuePayload>(data),
              requestedState: requestedQuery.state
            }))
        );
    if (sequence !== requestSequence) return;
    // A save or account change while reading invalidates the in-flight result too.
    if (requestedScope !== cacheScope()) {
      requestController = null;
      void loadData({ forceRefresh: true });
      return;
    }
    const { statePages, ...nextPayload } = response.data as OpsQueuePayload;
    const selectedPage = statePages?.[requestedQuery.state];
    if (!selectedPage && response.requestedState !== requestedQuery.state) {
      // Older/error responses without a bundle must never display another card's rows.
      requestController = null;
      void loadData({ forceRefresh: true });
      return;
    }
    if (selectedPage) {
      nextPayload.items = selectedPage.items;
      nextPayload.pagination = selectedPage.pagination;
      nextPayload.searchSummary = selectedPage.searchSummary;
    }
    const canonicalShop = canonicalScopeShop(
      nextPayload.filterOptions.relations || [],
      requestedQuery.shop
    );
    if (canonicalShop !== requestedQuery.shop) {
      shop.value = canonicalShop;
      // 旧国家站点请求仍是单店口径，取得授权分组后重读，不能贴欧洲标签直接展示。
      await loadData({ ...options, forceBlocking: true, forceRefresh: true });
      return;
    }
    if (
      !cached &&
      nextPayload.resultMeta.sourceComplete &&
      nextPayload.resultMeta.countsExact
    ) {
      pageCache.set(requestedScope, JSON.stringify(requestedQuery), nextPayload);
      for (const state of [
        "pending",
        "review",
        "tracking",
        "blocked",
        "all"
      ] as const) {
        const card = statePages?.[state];
        if (!card) continue;
        pageCache.set(
          requestedScope,
          JSON.stringify({ ...requestedQuery, state, page: 1 }),
          {
            ...nextPayload,
            items: card.items,
            pagination: card.pagination,
            searchSummary: card.searchSummary
          }
        );
      }
    }
    await prefetchPublicImages(nextPayload.items.flatMap(item => [item.imageUrl, item.largeImageUrl]), controller.signal);
    if (sequence !== requestSequence || requestedScope !== cacheScope() || controller.signal.aborted) return;
    if (options.resetSelection && queryChanged) selectedKey.value = "";
    if (queryChanged || requestedScope !== loadedCacheScope) batchKeys.value = [];
    payload.value = nextPayload;
    loadedAt = cached?.loadedAt ?? Date.now();
    loadedDecisionRevision = opsDecisionRevision;
    loadedCacheScope = requestedScope;
    page.value = nextPayload.pagination.page;
    loadedQuery.value = {
      ...requestedQuery,
      page: nextPayload.pagination.page
    };
    loadError.value = "";
    await syncCommittedRoute(loadedQuery.value);
    if (sequence !== requestSequence) return;
    await restoreReturnContext(requestedQuery, sequence);
  } catch (error: any) {
    if (sequence !== requestSequence) return;
    if (isAbortError(error)) return;
    loadError.value =
      error?.response?.data?.detail || error?.message || "产品数据加载失败";
    ElMessage.error(
      payload.value ? "刷新失败，已保留上次数据" : "产品数据加载失败"
    );
    if (payload.value && loadedQuery.value) {
      shop.value = loadedQuery.value.shop;
      operator.value = loadedQuery.value.operator;
      team.value = loadedQuery.value.team;
      tag.value = loadedQuery.value.tag;
      diagnosisAction.value = loadedQuery.value.action;
      executionView.value = loadedQuery.value.executionView;
      search.value = loadedQuery.value.search;
      searchDraft.value = loadedQuery.value.search;
      queueState.value = loadedQuery.value.state;
      page.value = loadedQuery.value.page;
      pageSize.value = loadedQuery.value.size;
      await syncCommittedRoute(loadedQuery.value);
    }
  } finally {
    if (sequence === requestSequence) {
      if (requestController === controller) requestController = null;
      loading.value = false;
      refreshing.value = false;
    }
  }
}

function selectRow(row: OpsQueueItem) {
  if (queueBusy.value) return;
  selectedKey.value = productIdentity(row);
}

async function chooseState(value: OpsQueueState) {
  if (queueState.value === value && page.value === 1) return;
  queueState.value = value;
  page.value = 1;
  await loadData({ resetSelection: true });
}

async function chooseDiagnosisAction(value: OpsDiagnosisAction) {
  diagnosisAction.value = diagnosisAction.value === value ? "all" : value;
  page.value = 1;
  await loadData({ resetSelection: true });
}

async function clearDiagnosisAction() {
  if (!activeDiagnosisFilter.value) return;
  diagnosisAction.value = "all";
  page.value = 1;
  await loadData({ resetSelection: true });
}

async function changeShop() {
  page.value = 1;
  await loadData({ resetSelection: true });
}

const linkedOptions = computed(() => {
  const options = payload.value?.filterOptions;
  return options?.relations
    ? scopeOptions(options.relations, {
        shop: shop.value,
        operator: operator.value,
        team: team.value
      })
    : {
        shops: options?.shops || [],
        operators: options?.operators || [],
        teams: options?.teams || []
      };
});

async function changeScope(changed: keyof ScopeSelection) {
  const relations = payload.value?.filterOptions.relations;
  if (relations) {
    const next = reconcileScope(
      relations,
      { shop: shop.value, operator: operator.value, team: team.value },
      changed
    );
    shop.value = next.shop;
    operator.value = next.operator;
    team.value = next.team;
  }
  await changeShop();
}

async function resetFilters() {
  if (!hasActiveFilters.value) return;
  shop.value = "all";
  operator.value = "all";
  team.value = "all";
  tag.value = "";
  diagnosisAction.value = "all";
  executionView.value = "all";
  grades.value = [];
  search.value = "";
  searchDraft.value = "";
  page.value = 1;
  await loadData({ resetSelection: true });
}

async function applySearch() {
  const terms = searchInputTerms.value;
  if (terms.length > SEARCH_MAX_TERMS) {
    ElMessage.warning(`每次最多搜索 ${SEARCH_MAX_TERMS} 个关键词`);
    return;
  }
  if (terms.some(term => term.length > SEARCH_TERM_MAX_LENGTH)) {
    ElMessage.warning(`每个关键词最多 ${SEARCH_TERM_MAX_LENGTH} 个字符`);
    return;
  }
  searchDraft.value = terms.join("\n");
  search.value = searchDraft.value;
  page.value = 1;
  // Explicit search reads newly paired links; state tabs still reuse that result.
  pageCache.clear();
  await loadData({ resetSelection: true });
}

async function changePage(value: number) {
  page.value = value;
  await loadData({ resetSelection: true });
}

async function changePageSize(value: number) {
  pageSize.value = normalizedPageSize(value);
  page.value = 1;
  batchKeys.value = [];
  await loadData({ resetSelection: true });
}

async function refreshAfterDecision() {
  if (todayMode.value) {
    await todayRestockRef.value?.refresh();
    return;
  }
  await loadData({ forceBlocking: true, forceRefresh: true });
}

function canRecordFeedback(row: OpsProductRow) {
  return row.canFeedback || (row.canSave && row.id > 0);
}

async function saveRowFeedback(
  row: OpsProductRow,
  note: string,
  body: Parameters<typeof saveOpsDecision>[1],
  version = feedbackDraftVersions.value[productIdentity(row)]
) {
  if (row.canFeedback)
    return savePrecisionFeedback(row, note, body.stageEvidenceText);
  const owner = userStore.username;
  const prepared = prepareFeedbackWrite(row, version, body);
  if (prepared.reviewMessage) {
    await ElMessageBox.confirm(prepared.reviewMessage, "重新核对反馈", {
      confirmButtonText: "按当前数据保存",
      cancelButtonText: "保留草稿",
      customStyle: { whiteSpace: "pre-wrap" }
    });
  }
  if (userStore.username !== owner || !componentActive.value)
    throw new Error("账号或页面已变化，请重新核对后保存；草稿已保留");
  const result = await saveOpsDecision(row.id, prepared.data);
  if (userStore.username !== owner || !componentActive.value)
    throw new Error("账号或页面已变化，请重新读取保存结果；不要直接重复提交");
  return result;
}

const remarkRow = ref<OpsQueueItem | null>(null);
const daysRow = ref<OpsQueueItem | null>(null);
const remarkBusy = ref(false);
const remarkVersion = ref("");
function openRestockRemark(row: OpsQueueItem) {
  if (queueBusy.value || batchBusy.value || remarkBusy.value || !canRecordFeedback(row)) return;
  remarkVersion.value = row.feedbackVersion || "";
  remarkRow.value = row;
}
async function saveRestockRemark(row: OpsQueueItem, note: string) {
  if (!componentActive.value || !canRecordFeedback(row)) throw new Error("当前商品不可保存，请刷新核对权限");
  return saveRowFeedback(row, note, {
    ...restockRemarkWrite(row, note), stageEvidenceText: decisionEvidenceText(row, reasonFor(row))
  }, remarkVersion.value);
}
async function refreshRemarkConflict() {
  const identity = remarkRow.value ? productIdentity(remarkRow.value) : "";
  await refreshAfterDecision();
  if (identity && remarkRow.value && productIdentity(remarkRow.value) === identity) {
    const latest = queueRows.value.find(row => productIdentity(row) === identity);
    if (latest) remarkRow.value = latest;
  }
}

/** 行内快速反馈:不打开右侧面板,留一句话就走。 */
const feedbackDrafts = ref<Record<string, string>>({});
const feedbackDraftVersions = ref<Record<string, string>>({});
function rememberFeedbackVersion(row: OpsProductRow) {
  const key = productIdentity(row);
  if (!feedbackDraftVersions.value[key])
    feedbackDraftVersions.value[key] = row.feedbackVersion || "";
}
const feedbackSaving = ref<Record<string, boolean>>({});
const batchKeys = ref<string[]>([]);
const batchNote = ref("");
const batchFeedbackOpen = ref(false);
const batchBusy = ref(false);
const batchResult = ref("");
const purchaseCart = usePurchaseCartHook();
function addToPurchaseCart(rows: OpsProductRow[]) {
  const error = purchaseCart.add(rows);
  if (error) ElMessage.warning(error);
  else ElMessage.success("已加入采购清单，可继续加品后统一核对创建。");
}
const purchaseBusy = ref(false);
const purchaseTraceRef = ref<InstanceType<typeof PurchaseTraceBatch>>();
const traceBusy = ref(false);
const shopTraceScopeBusy = ref(false);
async function openShopPurchaseTrace() {
  if (shopTraceScopeBusy.value || traceBusy.value) return;
  const captured = { shop: shop.value, operator: operator.value, team: team.value, owner: userStore.username };
  const unchanged = () => componentActive.value && captured.owner === userStore.username &&
    captured.shop === shop.value && captured.operator === operator.value && captured.team === team.value;
  shopTraceScopeBusy.value = true;
  try {
    if (captured.shop !== "all") {
      await purchaseTraceRef.value?.openShop(captured.shop, captured.operator, { team: captured.team });
      return;
    }
    const { shops } = await purchaseTraceShopOptions(captured.operator, captured.team);
    if (!unchanged()) return;
    if (!shops.length) { ElMessage.warning("当前范围没有可查询的店铺。"); return; }
    await ElMessageBox.confirm(
      `本次将查询 ${shops.length} 个店铺的采购物流：${shops.map(item => item.shop).join("、")}。不受关键词和分页限制。确认后先展示关联采购单，收费查询仍需预览确认。`,
      "确认查询店铺范围",
      { confirmButtonText: `查询这 ${shops.length} 个店铺`, cancelButtonText: "取消", type: "info" }
    );
    if (!unchanged()) { ElMessage.warning("筛选或账号已变化，请重新确认店铺范围。"); return; }
    await purchaseTraceRef.value?.openShop("all", captured.operator, {
      team: captured.team, confirmed_shop_sids: shops.map(item => item.sid)
    });
  } catch (error) {
    if (error !== "cancel" && error !== "close" && unchanged())
      ElMessage.error(error instanceof Error ? error.message : "读取店铺范围失败，请重试。");
  } finally { shopTraceScopeBusy.value = false; }
}
const batchTraceRows = computed(() => queueRows.value.filter(row => batchKeys.value.includes(productIdentity(row))));
const shippingCart = useShippingCartHook();
const shippingTraceCheck = ref<ShippingTraceCheck>();
const shippingTrace = createShippingTracePrecheck(purchaseTraceBatchSource, state => { shippingTraceCheck.value = state; });
watch(() => userStore.username, shippingTrace.clear, { flush: "sync" });
watch(() => shippingCart.items.map(productIdentity).join("\n"), shippingTrace.clear, { flush: "sync" });
onBeforeUnmount(shippingTrace.clear);
onDeactivated(shippingTrace.clear);
function openShippingTrace() {
  const targets = shippingTraceCheck.value?.targets || [];
  if (targets.length) void purchaseTraceRef.value?.open(targets.map(t => ({
    sid: t.sid, asin: t.asin, sku: t.seller_sku, localSku: t.local_sku
  })));
}
function addToShippingCart(rows: OpsProductRow[], replace = false) {
  const error = replace ? shippingCart.replaceSelection(rows) : shippingCart.add(rows);
  if (error) ElMessage.warning(error);
  else {
    ElMessage.success(replace ? "发货清单已更新为本次勾选商品，相同SKU保留已填内容。" : "已加入发货清单，可继续加品后统一核对计划。");
    void shippingTrace.check(rows);
  }
}
const shippingBusy = ref(false);
const batchPurchaseRows = computed(() => queueRows.value.filter(row =>
  batchKeys.value.includes(productIdentity(row)) && purchasePlanTarget(row)
));
const batchShippingRows = computed(() => queueRows.value.filter(row =>
  batchKeys.value.includes(productIdentity(row)) && shippingPlanTarget(row)
));
const batchRows = computed(() =>
  queueRows.value.filter(
    r => canRecordFeedback(r) && batchKeys.value.includes(productIdentity(r))
  )
);
const selectableBatchRows = computed(() =>
  queueRows.value.filter(
    r => (r.canSave && r.id > 0) || (r.sid && r.asin && r.sku)
  )
);
const batchTagRows = computed(() =>
  queueRows.value.filter(
    r =>
      r.sid && r.asin && r.sku && batchKeys.value.includes(productIdentity(r))
  )
);
function batchCommand(command: string) {
  if (command === "tags") openBatchTags();
  if (command === "feedback") batchFeedbackOpen.value = true;
  if (command === "all") selectBatchPage(true);
}
watch(queueRows, () => {
  const available = new Set(selectableBatchRows.value.map(productIdentity));
  batchKeys.value = batchKeys.value.filter(key => available.has(key));
});

function selectBatchPage(checked: boolean) {
  batchKeys.value = checked
    ? selectableBatchRows.value.map(productIdentity)
    : [];
}

function fillBatchFeedback() {
  if (!batchNote.value.trim() || !batchRows.value.length) return;
  let filled = 0;
  for (const row of batchRows.value) {
    const key = productIdentity(row);
    if (feedbackDrafts.value[key]?.trim()) continue;
    feedbackDrafts.value[key] = batchNote.value.trim();
    rememberFeedbackVersion(row);
    filled++;
  }
  batchResult.value = `已填入 ${filled} 条，跳过 ${batchRows.value.length - filled} 条已有草稿；尚未保存，可逐条调整。`;
}

async function saveBatchFeedback() {
  if (
    batchBusy.value ||
    queueBusy.value ||
    Object.values(feedbackSaving.value).some(Boolean)
  )
    return;
  const rows = batchRows.value.map(row => ({
    row,
    note: feedbackDrafts.value[productIdentity(row)]?.trim() || ""
  }));
  if (!rows.length || rows.some(item => !item.note)) {
    ElMessage.warning("请先为所有选中产品填写反馈");
    return;
  }
  const scope = cacheScope();
  const query = JSON.stringify(currentQueueQuery());
  try {
    await ElMessageBox.confirm(
      rows
        .map(({ row, note }) => `${row.localSku || row.sku}：${note}`)
        .join("\n"),
      `确认保存 ${rows.length} 条内部反馈（不执行外部操作）`,
      {
        confirmButtonText: "确认保存",
        cancelButtonText: "取消",
        customStyle: {
          whiteSpace: "pre-wrap",
          maxHeight: "80vh",
          overflow: "auto"
        }
      }
    );
  } catch {
    return;
  }
  if (
    scope !== cacheScope() ||
    query !== JSON.stringify(currentQueueQuery()) ||
    queueBusy.value
  ) {
    ElMessage.warning("筛选或数据已变化，请重新选择后确认");
    return;
  }
  batchBusy.value = true;
  const failed: string[] = [];
  let succeeded = 0;
  const owner = userStore.username;
  try {
    for (const { row, note } of rows) {
      if (userStore.username !== owner || !componentActive.value) {
        failed.push(
          ...rows
            .slice(succeeded + failed.length)
            .map(item => item.row.localSku || item.row.sku)
        );
        break;
      }
      try {
        await saveRowFeedback(row, note, {
          opsSuggestedAirQty: row.inputSuggestAir ?? 0,
          opsSuggestedKahangQty: row.inputSuggestKahang ?? 0,
          opsSuggestedSeaQty: row.inputSuggestSea ?? 0,
          opsActualAdvice: `[等级处理] 动作:观察; 下次:-; 备注:${note}`,
          stageAction: "观察",
          stageNextDate: "",
          stageNote: note,
          stageEvidenceText: decisionEvidenceText(row, reasonFor(row))
        });
        feedbackDrafts.value[productIdentity(row)] = "";
        delete feedbackDraftVersions.value[productIdentity(row)];
        succeeded++;
      } catch {
        failed.push(row.localSku || row.sku);
      }
    }
    batchResult.value = `已保存 ${succeeded} 条；失败或未提交 ${failed.length} 条${failed.length ? `：${failed.join("、")}。草稿已保留，请核实后重试。` : "。"}`;
    if (!failed.length) batchFeedbackOpen.value = false;
  } finally {
    batchBusy.value = false;
    if (componentActive.value && userStore.username === owner)
      await refreshAfterDecision();
  }
}

const batchTagOpen = ref(false);
const batchTagDraft = ref<string[]>([]);
const batchTagTargets = ref<OpsQueueItem[]>([]);
const batchTagOwner = ref("");
const batchTagError = ref("");

function openBatchTags() {
  if (
    queueBusy.value ||
    batchBusy.value ||
    Object.values(feedbackSaving.value).some(Boolean)
  )
    return;
  batchTagTargets.value = [...batchTagRows.value];
  if (!batchTagTargets.value.length) return;
  batchTagDraft.value = [];
  batchTagError.value = "";
  batchTagOwner.value = userStore.username;
  batchTagOpen.value = true;
  void loadTagOptions();
}

async function saveBatchTags() {
  if (batchBusy.value || !batchTagTargets.value.length) return;
  const names = [
    ...new Set(batchTagDraft.value.map(name => name.trim()).filter(Boolean))
  ];
  if (
    !names.length ||
    names.length > 10 ||
    names.some(name => [...name].length > 32)
  ) {
    batchTagError.value = "请选择或输入标签：最多10个，每个1–32字。";
    return;
  }
  const owner = batchTagOwner.value;
  if (userStore.username !== owner || !componentActive.value) {
    batchTagError.value = "账号或页面已变化，请重新选择产品。";
    return;
  }
  batchBusy.value = true;
  batchTagError.value = "";
  const failed: OpsQueueItem[] = [];
  const errors: string[] = [];
  let succeeded = 0;
  try {
    for (const row of batchTagTargets.value) {
      try {
        if (userStore.username !== owner || !componentActive.value)
          throw new Error("账号或页面已变化，未提交");
        const current = await fetchMyOfferTags(row.asin, row.sid, row.sku);
        if (userStore.username !== owner || !componentActive.value)
          throw new Error("账号或页面已变化，未提交");
        const merged = [...new Set([...current.tags, ...names])];
        if (merged.length > 10)
          throw new Error("追加后超过10个标签，请先在详情整理标签");
        if (merged.length !== current.tags.length)
          await saveMyOfferTags(row.asin, row.sid, row.sku, merged);
        succeeded++;
      } catch (error: any) {
        failed.push(row);
        errors.push(
          `${row.shop} / ${row.localSku || row.sku}：${error?.response?.data?.detail || error?.message || "保存失败，请重试"}`
        );
      }
    }
    batchTagTargets.value = failed;
    batchResult.value = `批量标签：完成 ${succeeded} 个，失败或未提交 ${failed.length} 个。`;
    batchTagError.value = errors.join("\n");
    if (!failed.length) batchTagOpen.value = false;
    if (componentActive.value && userStore.username === owner) {
      await loadTagOptions();
      await refreshAfterDecision();
    }
  } finally {
    batchBusy.value = false;
  }
}

async function saveInlineFeedback(row: OpsQueueItem) {
  if (
    batchBusy.value ||
    queueBusy.value ||
    !canRecordFeedback(row)
  )
    return;
  const key = productIdentity(row);
  const note = (feedbackDrafts.value[key] || "").trim();
  if (!note) {
    ElMessage.warning("请先写一句反馈再保存");
    return;
  }
  if (feedbackSaving.value[key]) return;
  feedbackSaving.value[key] = true;
  try {
    // ⚠️ PATCH 是全量覆盖:三个数量列会被无条件 SET。行内只想存备注,
    //   必须带上该行当前数量原样回写,否则已保存的空派/卡航/海派会被清零。
    await saveRowFeedback(row, note, {
      opsSuggestedAirQty: row.inputSuggestAir ?? 0,
      opsSuggestedKahangQty: row.inputSuggestKahang ?? 0,
      opsSuggestedSeaQty: row.inputSuggestSea ?? 0,
      opsActualAdvice: `[等级处理] 动作:观察; 下次:-; 备注:${note}`,
      stageAction: "观察",
      stageNextDate: "",
      stageNote: note,
      stageEvidenceText: decisionEvidenceText(row, reasonFor(row))
    });
    feedbackDrafts.value[key] = "";
    delete feedbackDraftVersions.value[key];
    ElMessage.success(
      `${row.localSku || row.sku || row.asin} 反馈已存为内部记录`
    );
    await refreshAfterDecision();
  } catch (error: any) {
    if (error === "cancel" || error === "close") return;
    ElMessage.error(error?.response?.data?.detail || error?.message || "反馈保存失败");
    if (error?.response?.status === 409) await refreshAfterDecision();
  } finally {
    feedbackSaving.value[key] = false;
  }
}

function refreshData() {
  if (todayMode.value) { void todayRestockRef.value?.refresh(); return; }
  if (catalogMode.value) { void catalogQueueRef.value?.refresh(); return; }
  void loadData({ forceRefresh: true });
  shippingLaunchRef.value?.refresh();
}

function openAnalysis(row: OpsProductRow, section?: "shipping") {
  if (
    queueBusy.value ||
    !row.sid ||
    !row.asin ||
    !row.sku
  )
    return;
  if (offersMode.value) persistReturnContext(row);
  const returnQuery = loadedQuery.value || currentQueueQuery();
  router.push({
    path: "/ops-terminal/product",
    query: {
      section,
      sid: row.sid,
      asin: row.asin,
      sellerSku: row.sku,
      localSku: row.localSku,
      shop: row.shop,
      returnPath: route.path,
      returnState: returnQuery.state,
      returnWorkspace: workspace.value,
      returnShop: returnQuery.shop,
      returnOperator: returnQuery.operator,
      returnTeam: returnQuery.team,
      returnTag: returnQuery.tag || undefined,
      returnExecutionView: returnQuery.executionView,
      returnGrade: returnQuery.grade || undefined,
      returnSearch: returnQuery.search,
      returnPage: String(returnQuery.page),
      returnSize: String(returnQuery.size),
      ...(todayMode.value ? {
        returnPurchaseView: "today",
        returnRestockDate: queryText(route.query.restockDate) || undefined,
        returnRestockRisk: queryText(route.query.restockRisk) || undefined,
        returnRestockShop: queryText(route.query.restockShop) || undefined,
        returnRestockOperator: queryText(route.query.restockOperator) || undefined,
        returnRestockSearch: queryText(route.query.restockSearch) || undefined,
        returnRestockPage: queryText(route.query.restockPage) || undefined,
        returnRestockSize: queryText(route.query.restockSize) || undefined,
        returnRestockView: queryText(route.query.restockView) || undefined,
        returnRestockAction: queryText(route.query.restockAction) || undefined
      } : {})
    }
  });
}

function canAnalyze(row: OpsQueueItem) {
  return (
    !queueBusy.value &&
    Boolean(row.sid && row.asin && row.sku)
  );
}

function reasonFor(row: OpsQueueItem) {
  return workReason(row, row.queueState, row.latestActionLog, row.reviewDate);
}

function formatNumber(value: number | null | undefined, digits = 0) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return Number(value).toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  });
}

function formatMoney(value: number | null | undefined, digits = 0) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  return `¥${Number(value).toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits
  })}`;
}

watch(workspace, value => {
  try {
    localStorage.setItem(STORAGE_KEY, value);
  } catch {
    // 不影响工作台使用。
  }
});

function applyPurchaseViewRoute() {
  const previousView = purchaseView.value;
  purchaseView.value = purchaseViewFromRoute();
  catalogOperator.value = queryText(route.query.catalogOperator) || queryText(route.query.operator) || "all";
  catalogFirstPurchaseStatus.value = normalizedCatalogFirstPurchaseStatus(route.query.catalogFirstPurchaseStatus);
  const nextSearch = queryText(route.query.catalogSearch);
  if (nextSearch !== catalogSearch.value) catalogSearchDraft.value = nextSearch;
  catalogSearch.value = nextSearch;
  return previousView !== purchaseView.value;
}

watch(
  () => route.fullPath,
  () => {
    if (!componentActive.value || route.path !== workbenchPath) return;
    const viewChanged = applyPurchaseViewRoute();
    if (viewChanged && !offersMode.value) {
      sharedQueueRequest.cancel();
      requestSequence++;
      requestController?.abort();
      requestController = null;
      loading.value = false;
      refreshing.value = false;
      batchKeys.value = [];
    }
    const { dataChanged } = applyRouteContext();
    if (offersMode.value && (dataChanged || viewChanged)) {
      void loadTagOptions();
      void loadData({ forceBlocking: true, resetSelection: true });
    }
  }
);

watch(
  queueRows,
  rows => {
    const keys = new Set(rows.map(productIdentity));
    expandedNames.value = Object.fromEntries(Object.entries(expandedNames.value).filter(([key]) => keys.has(key)));
    expandedDetails.value = Object.fromEntries(Object.entries(expandedDetails.value).filter(([key]) => keys.has(key)));
    if (!rows.length) {
      selectedKey.value = "";
      return;
    }
    if (!rows.some(row => productIdentity(row) === selectedKey.value)) {
      selectedKey.value = productIdentity(rows[0]);
    }
  },
  { immediate: true }
);

onMounted(() => {
  if (!offersMode.value) return;
  void loadTagOptions();
  void loadData({ forceBlocking: true });
});

onActivated(() => {
  componentActive.value = true;
  applyPurchaseViewRoute();
  if (offersMode.value) void loadTagOptions();
  // KeepAlive 首次挂载也会触发 activated；首次请求由 onMounted 负责。
  if (activationCount++ === 0) return;
  if (!offersMode.value) return;
  const { dataChanged } = applyRouteContext();
  if (
    !dataChanged &&
    payload.value &&
    loadedQuery.value &&
    sameQueueQuery(currentQueueQuery(), loadedQuery.value) &&
    Date.now() - loadedAt < 5 * 60_000 &&
    loadedDecisionRevision === opsDecisionRevision &&
    loadedCacheScope === cacheScope()
  ) {
    void restoreReturnContext(currentQueueQuery(), requestSequence);
    return;
  }
  void loadData({ resetSelection: dataChanged });
});

onDeactivated(() => {
  sharedQueueRequest.cancel();
  if (offersMode.value && selectedRow.value && !queueBusy.value)
    persistReturnContext(selectedRow.value);
  componentActive.value = false;
  requestSequence++;
  requestController?.abort();
  requestController = null;
  loading.value = false;
  refreshing.value = false;
});

onBeforeUnmount(() => {
  sharedQueueRequest.cancel();
  componentActive.value = false;
  requestSequence++;
  requestController?.abort();
  requestController = null;
});

async function syncCatalogRoute() {
  await router.replace({ path: workbenchPath, query: {
    ...route.query,
    purchaseView: todayMode.value ? "today" : catalogMode.value ? "new" : undefined,
    catalogOperator: catalogMode.value ? catalogOperator.value : undefined,
    catalogFirstPurchaseStatus: catalogMode.value && catalogFirstPurchaseStatus.value !== "all" ? catalogFirstPurchaseStatus.value : undefined,
    catalogSearch: catalogMode.value && catalogSearch.value ? catalogSearch.value : undefined
  } });
}
async function changePurchaseView() {
  sharedQueueRequest.cancel();
  requestSequence++;
  requestController?.abort();
  requestController = null;
  loading.value = false;
  refreshing.value = false;
  batchKeys.value = [];
  await syncCatalogRoute();
  if (offersMode.value) {
    void loadTagOptions();
    await loadData({ forceBlocking: true });
  }
}
async function applyCatalogSearch() {
  const parsed = parsePlanSkuInput(catalogSearchDraft.value);
  const skuRows = /[\t,]/.test(catalogSearchDraft.value) || parsed.items.every(
    item => !item.name || (item.quantity !== undefined && /^[a-z](?=.*\d)[a-z0-9._/-]*$/i.test(item.sku))
  );
  const terms = skuRows && parsed.items.length && !parsed.issues.length
    ? parsed.items.map(item => item.sku)
    : catalogSearchDraft.value.split(/\r?\n/).map(value => value.trim()).filter(Boolean);
  if (terms.length > 50 || terms.some(value => value.length > 120)) {
    ElMessage.warning("每次最多50个关键词，每个不超过120个字符。"); return;
  }
  catalogSearch.value = terms.join("\n");
  await syncCatalogRoute();
}
function addCatalogProducts(rows: CatalogPurchaseRow[], quantities: Record<string, number>) {
  const error = purchaseCart.addCatalog(rows, quantities);
  if (error) ElMessage.warning(error);
  else ElMessage.success("已加入采购清单，可继续加品后统一核对。");
}
watch(() => userStore.username, () => {
  catalogOperators.value = [];
  todayOperators.value = [];
  todayVisited.value = todayMode.value;
}, { flush: "sync" });
</script>

<template>
  <div class="ops-terminal-page" :inert="batchBusy || purchaseBusy || shippingBusy || traceBusy || undefined">
    <PurchaseTraceBatch ref="purchaseTraceRef" :refresh-queue="refreshAfterDecision" @busy-change="traceBusy = $event" />
    <PageHeader title="产品经营工作台" :subtitle="todayMode ? '今日备货 · 按账号授权店铺' : catalogMode ? `${catalogOperator === 'all' ? '全部可见新品' : catalogOperator} · 本地SKU新品首采` : scopeCaption">
      <PurchaseCart ref="todayPurchaseCart" :default-operator="todayMode ? 'all' : catalogMode ? catalogOperator : operator" :operator-options="todayMode ? todayOperators : linkedOptions.operators"
        @busy-change="purchaseBusy = $event" @updated="refreshAfterDecision" @created="catalogMode && catalogQueueRef?.refresh()" />
      <ShippingCart ref="todayShippingCart" :trace-check="shippingTraceCheck" @check-logistics="openShippingTrace" :default-operator="todayMode ? 'all' : operator" :operator-options="todayMode ? todayOperators : linkedOptions.operators" @busy-change="shippingBusy = $event" />
      <el-button
        v-if="router.hasRoute('OpsOpening')"
        class="studio-ghost"
        @click="router.push('/ops-opening/index')"
      >
        开品任务
      </el-button>
      <RestockGuide />
      <el-button
        class="studio-ghost"
        :icon="Refresh"
        :loading="todayMode ? todayRestockRef?.loading : catalogMode ? catalogQueueRef?.loading : queueBusy"
        @click="refreshData"
      >
        刷新
      </el-button>
    </PageHeader>
    <ShippingTraceStatus :state="shippingTraceCheck" :disabled="traceBusy" @open="openShippingTrace" />

    <SegmentedControl v-model="purchaseView" :options="purchaseViews" aria-label="产品经营视图" @update:model-value="changePurchaseView" />

    <div v-if="todayVisited" v-show="todayMode">
      <TodayRestock
        :key="userStore.username"
        ref="todayRestockRef"
        :active="todayMode && componentActive && route.path === workbenchPath"
        @scope-options="todayOperators = $event.operators"
        @add-purchase="addToPurchaseCart"
        @add-shipping="addToShippingCart"
        @analyze="openAnalysis"
        @open-purchase="todayPurchaseCart?.open($event)"
        @open-shipping="todayShippingCart?.open()"
      />
    </div>

    <div v-if="offersMode && loadError" class="data-warning" role="alert">
      <strong>{{
        payload ? "本次刷新失败，仍显示上次成功数据" : "数据加载失败"
      }}</strong>
      <span>{{ loadError }}</span>
    </div>

    <div
      v-if="
        offersMode && payload &&
        (!payload.resultMeta.sourceComplete || !payload.resultMeta.countsExact)
      "
      class="data-warning"
      role="status"
    >
      <strong>当前队列不是完整结果</strong>
      <span>来源或状态计数不完整，请缩小范围后再做判断。</span>
    </div>

    <section v-if="catalogMode" class="command-bar catalog-command" aria-label="筛选新品范围">
      <div class="filter-main">
        <div class="field-group">
          <label for="catalog-operator">运营</label>
          <el-select id="catalog-operator" v-model="catalogOperator" filterable class="scope-select" @change="syncCatalogRoute">
            <el-option label="全部可见运营" value="all" />
            <el-option v-for="name in catalogOperators" :key="name" :label="name" :value="name" />
          </el-select>
        </div>
        <div class="field-group">
          <label for="catalog-first-purchase-status">首次采购状态</label>
          <el-select id="catalog-first-purchase-status" v-model="catalogFirstPurchaseStatus" class="scope-select" @change="syncCatalogRoute">
            <el-option v-for="status in catalogFirstPurchaseStatusOptions" :key="status.value" :label="status.label" :value="status.value" />
          </el-select>
        </div>
        <div class="field-group search-group">
          <label for="catalog-search">SKU / 品名 / 采购量（支持批量）</label>
          <div class="search-control">
            <el-input id="catalog-search" v-model="catalogSearchDraft" type="textarea" :rows="1" :autosize="{minRows:1,maxRows:4}" clearable resize="none" :disabled="catalogQueueRef?.importing || purchaseBusy" placeholder="SKU或品名；也可粘贴：SKU、品名、采购量" @clear="applyCatalogSearch" @keydown.ctrl.enter.prevent="applyCatalogSearch" />
            <el-button class="search-button studio-primary" :icon="Search" :disabled="catalogQueueRef?.importing" @click="applyCatalogSearch">搜索</el-button>
            <el-button class="studio-ghost" :loading="catalogQueueRef?.importing" :disabled="!catalogSearchDraft.trim() || !catalogQueueRef || catalogQueueRef.loading || catalogQueueRef.importing || purchaseBusy" @click="catalogQueueRef?.importSkus(catalogSearchDraft)">批量加入采购清单</el-button>
          </div>
          <p v-if="catalogQueueRef?.skuNotice" class="catalog-input-notice" role="status">{{ catalogQueueRef.skuNotice }}</p>
        </div>
        <el-button class="studio-ghost" @click="catalogOperator='all'; catalogFirstPurchaseStatus='all'; catalogSearchDraft=''; applyCatalogSearch()">重置</el-button>
      </div>
    </section>
    <section
      v-else-if="offersMode"
      class="command-bar"
      aria-label="筛选产品范围"
      :inert="batchBusy || undefined"
    >
      <div class="filter-main">
      <div class="field-group">
        <label for="ops-shop">店铺</label>
        <el-select
          id="ops-shop"
          v-model="shop"
          filterable
          class="shop-select"
          @change="changeScope('shop')"
        >
          <el-option label="全部可见店铺" value="all" />
          <el-option
            v-for="item in linkedOptions.shops"
            :key="item"
            :label="
              payload?.filterOptions.noDataShops?.includes(item)
                ? `${item}（暂无当前经营数据）`
                : item
            "
            :value="item"
          />
        </el-select>
      </div>
      <div class="field-group">
        <label for="ops-operator">运营</label>
        <el-select
          id="ops-operator"
          v-model="operator"
          filterable
          class="scope-select"
          @change="changeScope('operator')"
        >
          <el-option label="全部运营" value="all" />
          <el-option
            v-for="item in linkedOptions.operators"
            :key="item"
            :label="item"
            :value="item"
          />
        </el-select>
      </div>
      <div class="field-group execution-view-group">
        <label for="ops-execution-view">备货执行视图</label>
        <el-select id="ops-execution-view" v-model="executionView" @change="changeShop">
          <el-option label="全部执行清单" value="all" />
          <template v-for="group in executionViewGroups" :key="group">
            <el-option-group v-if="visibleExecutionViews.some(item => item.group === group)" :label="group">
              <el-option v-for="item in visibleExecutionViews.filter(item => item.group === group)" :key="item.value" :label="item.label" :value="item.value" />
            </el-option-group>
          </template>
        </el-select>
      </div>
      <div class="field-group search-group">
        <label for="ops-search">关键词（支持批量）</label>
        <div class="search-control">
          <el-input
            id="ops-search"
            v-model="searchDraft"
            type="textarea"
            :rows="1"
            :autosize="{ minRows: 1, maxRows: 4 }"
            clearable
            resize="none"
            placeholder="SKU / ASIN / 品名"
            title="支持批量粘贴，每行一个；Ctrl + Enter 搜索"
            @clear="applySearch"
            @keydown.ctrl.enter.prevent="applySearch"
            @keydown.meta.enter.prevent="applySearch"
          />
          <el-button
            class="search-button studio-primary"
            :icon="Search"
            title="搜索（Ctrl + Enter）"
            aria-label="搜索关键词"
            @click="applySearch"
          >
            搜索
          </el-button>
          <el-button class="studio-ghost" :loading="traceBusy || shopTraceScopeBusy" :disabled="purchaseBusy || shippingBusy" @click="openShopPurchaseTrace">店铺采购物流</el-button>
        </div>
        <p v-if="searchInputTerms.length" class="search-match-summary" role="status">
          输入 {{ searchInputTerms.length }} 个关键词（去重）
          <template v-if="searchResultSummary">
            · 匹配 {{ searchResultSummary.matchedCount }} 个
            · 未匹配 {{ searchResultSummary.unmatchedTerms.length }} 个
            · {{ searchResultSummary.resultCount }} 条商品结果
          </template>
          <span v-else> · {{ queueBusy ? '查询中…' : '待搜索' }}</span>
        </p>
        <details v-if="searchResultSummary?.unmatchedTerms.length" class="search-match-summary">
          <summary>查看当前筛选下未匹配的关键词（{{ searchResultSummary.unmatchedTerms.length }}）</summary>
          <p>{{ searchResultSummary.unmatchedTerms.join('、') }}</p>
        </details>
      </div>
      <el-button
        class="studio-ghost filter-more"
        :aria-expanded="moreFiltersOpen"
        aria-controls="ops-more-filters"
        @click="moreFiltersOpen = !moreFiltersOpen"
      >{{ moreFiltersOpen ? '收起筛选' : '更多筛选' }}{{ moreFilterCount ? `（${moreFilterCount}）` : '' }}</el-button>
      <el-button
        class="filter-reset studio-ghost"
        :disabled="!hasActiveFilters"
        @click="resetFilters"
      >
        重置
      </el-button>
      </div>
      <div v-show="moreFiltersOpen" id="ops-more-filters" class="filter-extra">
      <div class="field-group">
        <label for="ops-personal-tag">我的标签</label>
        <el-select
          id="ops-personal-tag"
          v-model="tag"
          clearable
          filterable
          class="scope-select"
          placeholder="全部标签"
          @change="changeShop"
          @visible-change="visible => visible && loadTagOptions()"
        >
          <el-option
            v-for="name in tagOptions"
            :key="name"
            :label="name"
            :value="name"
          />
        </el-select>
        <el-button
          v-if="tagLoadError"
          link
          type="danger"
          @click="loadTagOptions"
          >标签读取失败 · 重试</el-button
        >
      </div>
      <div class="field-group">
        <label for="ops-team">小组</label>
        <el-select
          id="ops-team"
          v-model="team"
          filterable
          class="scope-select"
          @change="changeScope('team')"
        >
          <el-option label="全部小组" value="all" />
          <el-option
            v-for="item in linkedOptions.teams"
            :key="item"
            :label="item"
            :value="item"
          />
        </el-select>
      </div>
      <div class="field-group">
        <label for="ops-grade">等级</label>
        <el-select
          id="ops-grade"
          v-model="grades"
          popper-class="ops-queue-options"
          multiple
          filterable
          clearable
          collapse-tags
          placeholder="全部等级"
          @change="changeShop"
        >
          <el-option
            v-for="item in gradeOptions"
            :key="item"
            :label="item"
            :value="item"
          />
        </el-select>
      </div>
      </div>
    </section>

    <NewProductPurchase v-if="catalogMode" ref="catalogQueueRef" :key="userStore.username" shop="all" :operator="catalogOperator" :keyword="catalogSearch" :first-purchase-status="catalogFirstPurchaseStatus" :busy="purchaseBusy" :added-keys="purchaseCart.catalogItems.map(catalogPurchaseKey)" @add-catalog="addCatalogProducts" @scope-options="catalogOperators = $event" />
    <template v-else-if="offersMode">
    <ShippingLaunchPanel
      :key="userStore.username"
      ref="shippingLaunchRef"
      :shop="loadedQuery?.shop ?? shop"
      :operator="loadedQuery?.operator ?? operator"
      :team="loadedQuery?.team ?? team"
      :search="loadedQuery?.search ?? search"
    />

    <section v-if="payload" class="store-overview" aria-label="店铺经营摘要">
      <p v-if="queueBusy" class="overview-loading" role="status">
        {{ loadedScopeName }} · 上次已加载结果；本次查询完成后更新摘要与列表。
      </p>

      <div class="metric-groups">
        <section class="metric-group" aria-label="经营复盘">
          <h3 class="metric-group-title">经营复盘</h3>
          <MetricGrid class="metric-row">
            <button
              type="button"
              class="metric-filter"
              :class="{ active: queueState === 'all' }"
              :aria-pressed="queueState === 'all'"
              @click="chooseState('all')"
            >
              <MetricCard
                :label="allObjectsLabel"
                :value="formatNumber(stateCounts.all)"
              />
            </button>
            <button
              type="button"
              class="metric-filter"
              :class="{ active: queueState === 'pending' }"
              :aria-pressed="queueState === 'pending'"
              title="每周最多10个：重点推广5个、重点整改5个 · 跟踪14天；紧急事项独立处理、不占名额"
              @click="chooseState('pending')"
            >
              <MetricCard
                label="周重点待判断"
                :value="formatNumber(stateCounts.pending)"
                tone="danger"
              />
            </button>
            <button
              type="button"
              class="metric-filter"
              :class="{ active: queueState === 'review' }"
              :aria-pressed="queueState === 'review'"
              title="复盘到期或跟踪期间等级变化"
              @click="chooseState('review')"
            >
              <MetricCard
                label="到期复盘"
                :value="formatNumber(stateCounts.review)"
                tone="warning"
              />
            </button>
            <button
              type="button"
              class="metric-filter"
              :class="{ active: queueState === 'tracking' }"
              :aria-pressed="queueState === 'tracking'"
              title="已有内部记录，等待复盘"
              @click="chooseState('tracking')"
            >
              <MetricCard
                label="跟踪中"
                :value="formatNumber(stateCounts.tracking)"
                tone="success"
              />
            </button>
            <button
              type="button"
              class="metric-filter"
              :class="{ active: queueState === 'blocked' }"
              :aria-pressed="queueState === 'blocked'"
              title="未入选周重点的产品；身份不完整项仍待补齐"
              @click="chooseState('blocked')"
            >
              <MetricCard
                label="产品沉淀池"
                :value="formatNumber(stateCounts.blocked)"
                tone="warning"
              />
            </button>
          </MetricGrid>
        </section>
        <section class="metric-group" aria-label="系统动作">
          <h3 class="metric-group-title">系统动作</h3>
          <MetricGrid class="metric-row">
            <el-tooltip
              v-for="item in diagnosisOptions"
              :key="item.action"
              placement="top"
            >
              <template #content>
                <strong>系统经营动作 · {{ item.action }}</strong>
                <span v-if="payload.diagnosisSnapshotDate">
                  <template v-if="payload.diagnosisCountsSource === 'queue'">
                    已按等级、关键词或标签缩小，按经营队列计数 · 产品诊断
                    {{ payload.diagnosisSnapshotDate }}
                  </template>
                  <template v-else>
                    与产品诊断 {{ payload.diagnosisSnapshotDate }} 一致<template
                      v-if="diagnosisOutsideQueue"
                      >；其中
                      {{ formatNumber(diagnosisOutsideQueue) }}
                      个为断货停售、已下架等不在经营队列的链接，点动作只列出队列内产品</template
                    >
                  </template>
                </span>
                <span v-else>尚无产品诊断快照；先打开产品诊断生成当日结果</span>
              </template>
              <button
                type="button"
                :class="[
                  'diagnosis-filter',
                  `diagnosis-${item.tone}`,
                  { active: diagnosisAction === item.action }
                ]"
                :aria-label="`系统经营动作：${item.action} ${formatNumber(item.count)} 个`"
                :aria-pressed="diagnosisAction === item.action"
                @click="chooseDiagnosisAction(item.action)"
              >
                <span>{{ item.action }}</span>
                <strong>{{ formatNumber(item.count) }}</strong>
              </button>
            </el-tooltip>
          </MetricGrid>
        </section>
      </div>
      <div
        v-if="activeDiagnosisFilter"
        class="diagnosis-active-filter"
        role="status"
      >
        <span>
          当前动作筛选：<strong>{{ activeDiagnosisFilter }}</strong>
          · 上方状态数量和下方列表均已缩小
        </span>
        <button type="button" @click="clearDiagnosisAction">
          取消动作筛选
        </button>
      </div>

      <details v-if="!loadedQuery?.tag" class="snapshot-details">
        <summary>备货快照与指标说明</summary>
        <p>
          先处理需要判断和复盘的产品；广告、库存、利润与 Listing
          维度在单品分析中展开。
        </p>
        <dl class="restock-pulse">
          <div class="pulse-intro">
            <dt>备货快照范围</dt>
            <dd>
              共
              {{ formatNumber(payload.summary.skuCount) }}
              个有备货快照的产品；不等于全部经营对象
            </dd>
          </div>
          <div>
            <dt>缺货风险</dt>
            <dd>{{ formatNumber(payload.summary.stockoutRiskSku) }} 个</dd>
          </div>
          <div>
            <dt>系统建议量</dt>
            <dd>{{ formatNumber(payload.summary.suggestedTotalQty) }} 件</dd>
          </div>
          <div>
            <dt>全量近30天利润（未汇总，单品取领星）</dt>
            <dd>{{ formatMoney(payload.summary.monthProfitImpact) }}</dd>
          </div>
        </dl>
      </details>
    </section>

    <EmptyState
      v-if="!payload && loadError"
      icon="ri/error-warning-line"
      title="产品数据暂时无法加载"
      description="请稍后重试；错误不会被显示成“暂无待办”。"
    >
      <el-button class="studio-primary" :loading="loading" @click="refreshData">
        重新加载
      </el-button>
    </EmptyState>

    <div v-else class="terminal-layout">
      <section class="queue-panel" aria-label="产品工作队列">
        <header class="queue-head">
          <div>
            <strong>{{
              stateOptions.find(item => item.key === loadedQueueState)?.label
            }}</strong>
            <span>
              共 {{ formatNumber(payload?.pagination.total || 0) }} 个产品
            </span>
            <span
              v-if="loadedQueueState === 'pending' && payload?.pendingBreakdown"
              class="pending-breakdown"
            >
              · 推广 {{ formatNumber(payload.pendingBreakdown.promotion) }} 个 ·
              止损 {{ formatNumber(payload.pendingBreakdown.stopLoss) }} 个
              <template v-if="payload.pendingBreakdown.supply">
                · 补货/发货
                {{ formatNumber(payload.pendingBreakdown.supply) }} 个</template
              >
              <template v-if="payload.pendingBreakdown.other">
                · 其他待判断
                {{ formatNumber(payload.pendingBreakdown.other) }} 个</template
              >
            </span>
          </div>
          <span class="queue-rule" title="状态由商品匹配、内部记录与复盘日期派生；办理进度以采购、发货等单据为准">
            办理进度以单据为准
          </span>
        </header>

        <div class="batch-feedback" :inert="batchBusy || undefined">
          <Transition name="motion-swap" mode="out-in">
            <SelectionBar v-if="batchKeys.length" :count="batchKeys.length" unit="条" @clear="batchKeys = []">
              <el-button size="small" class="studio-primary"
                :disabled="queueBusy || !batchPurchaseRows.length || Object.values(feedbackSaving).some(Boolean)"
                @click="addToPurchaseCart(batchPurchaseRows)">加入采购清单（{{ batchPurchaseRows.length }}）</el-button>
              <el-button size="small" class="studio-primary"
                :disabled="queueBusy || !batchShippingRows.length || Object.values(feedbackSaving).some(Boolean)"
                @click="addToShippingCart(batchShippingRows, true)">更新发货清单（{{ batchShippingRows.length }}）</el-button>
              <el-button size="small" class="studio-ghost" :disabled="queueBusy || !batchTraceRows.length || Object.values(feedbackSaving).some(Boolean)"
                @click="purchaseTraceRef?.open(batchTraceRows)">核查采购物流</el-button>
              <el-dropdown trigger="click" @command="batchCommand">
                <el-button size="small" class="studio-ghost" :disabled="queueBusy || Object.values(feedbackSaving).some(Boolean)">更多操作</el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="all">全选本页</el-dropdown-item>
                    <el-dropdown-item command="tags" :disabled="!batchTagRows.length">添加标签</el-dropdown-item>
                    <el-dropdown-item command="feedback" :disabled="!batchRows.length">统一反馈</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </SelectionBar>
            <div v-else class="batch-idle">
              <el-checkbox :disabled="queueBusy" @change="selectBatchPage(Boolean($event))">全选本页</el-checkbox>
              <span>{{ executionView === 'dispatch' ? operator === 'all' ? '先选运营，再勾选商品' : '核对后批量发货' : '勾选商品后可批量办理' }}</span>
            </div>
          </Transition>
        </div>
        <p v-if="batchResult || batchBusy" role="status">
          {{ batchBusy ? "正在逐条保存，请勿重复提交…" : batchResult }}
        </p>

        <p
          v-if="trackingPending || trackingError"
          class="restock-lookup-note"
          role="status"
        >
          {{ trackingError || "正在查询本页备货跟踪状态…" }}
          <button
            v-if="trackingError"
            type="button"
            class="analysis-button"
            :disabled="queueBusy"
            @click="reloadTracking"
          >
            重试备货查询
          </button>
        </p>
        <div v-if="queueBusy" class="queue-loading-note" role="status">
          <strong>{{ queueLoadingText }}</strong>
          <span>{{
            payload
              ? "保留上次结果与当前选择，更新完成后可继续记录判断；上方筛选仍可调整。"
              : "正在读取产品队列，上方筛选仍可调整。"
          }}</span>
        </div>

        <div v-loading="queueBusy" class="queue-content" :aria-busy="queueBusy">
          <EmptyState
            v-if="!queueRows.length && !queueBusy"
            icon="ri/inbox-line"
            :title="search ? '当前筛选没有匹配产品' : '当前状态暂无产品'"
            description="可切换执行视图、工作状态、店铺或清除关键词查看其它产品。"
          />

          <template v-else>
            <div
              ref="desktopTableRef"
              class="desktop-table-wrap"
              :inert="queueBusy || batchBusy || undefined"
            >
              <table class="queue-table" aria-label="经营执行清单">
                <thead>
                  <tr>
                    <th class="product-column">商品／等级</th>
                    <th class="state-column">工作状态</th>
                    <th class="fba-column numeric">FBA及可售天数</th>
                    <th class="stock-column numeric">本地库存</th>
                    <th
                      class="stock-column numeric"
                      title="同快照采购可发余额；不把原始签收数或未签收采购当作可发"
                    >
                      采购可发
                    </th>
                    <th class="purchase-column numeric">新增采购</th>
                    <th class="shipping-column numeric">发货建议／已提交</th>
                    <th class="profit-column numeric">毛利</th>
                    <th class="action-column">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <template v-for="row in queueRows" :key="productIdentity(row)">
                    <tr
                      :class="{
                        selected: selectedKey === productIdentity(row),
                        'stockout-row': queueStockout(row),
                      }"
                      tabindex="0"
                      @click="selectRow(row)"
                      @keydown.enter.self="selectRow(row)"
                    >
                      <td class="product-cell">
                        <div class="product-identity">
                          <div class="product-select" @click.stop>
                            <el-checkbox
                              :model-value="batchKeys.includes(productIdentity(row))"
                              :disabled="!(row.canSave && row.id > 0) && !(row.sid && row.asin && row.sku)"
                              :aria-label="`选择 ${row.localSku || row.sku}`"
                              @change="
                                (checked) =>
                                  (batchKeys = checked
                                    ? [...batchKeys, productIdentity(row)]
                                    : batchKeys.filter((key) => key !== productIdentity(row)))
                              "
                            />
                          </div>
                          <!-- 点图去亚马逊前台。@click.stop 防止顺带选中该行;
                                     站点认不出时退回不可点的普通图,不猜域名。 -->
                          <a
                            v-if="row.imageUrl && amazonListingUrl(row)"
                            :href="amazonListingUrl(row)"
                            target="_blank"
                            rel="noopener noreferrer"
                            class="product-thumb-link"
                            :title="`在亚马逊前台打开 ${row.asin}`"
                            @click.stop
                          >
                            <img :src="localProductImage(row.imageUrl, true)" alt="" loading="lazy" />
                          </a>
                          <img
                            v-else-if="row.imageUrl"
                            :src="localProductImage(row.imageUrl, true)"
                            alt=""
                            loading="lazy"
                          />
                          <div v-else class="image-fallback">
                            {{ (row.localSku || row.sku || "?").slice(0, 1) }}
                          </div>
                          <div class="product-info">
                            <div class="product-sku-line">
                              <strong>{{ row.localSku || row.sku || row.asin }}</strong>
                              <span :class="['grade-badge', `grade-${gradeTone(row.grade)}`]">
                                {{ row.grade || "—" }}
                              </span>
                            </div>
                            <strong class="product-asin">{{ row.asin || "ASIN 未返回" }}</strong>
                            <div class="product-name-line">
                            <div
                              class="product-name"
                              :class="{ expanded: expandedNames[productIdentity(row)] }"
                              :id="`product-name-${productIdentity(row)}`"
                            >
                              {{ row.name || row.englishName || "未返回产品名" }}
                            </div>
                            <button
                              type="button"
                              class="row-detail-toggle"
                              :aria-expanded="Boolean(expandedNames[productIdentity(row)])"
                              :aria-controls="`product-name-${productIdentity(row)}`"
                              @click.stop="
                                expandedNames[productIdentity(row)] = !expandedNames[productIdentity(row)]
                              "
                              @keydown.stop
                            >
                              {{ expandedNames[productIdentity(row)] ? "收起品名" : "展开品名" }}
                            </button>
                            </div>
                            <span class="product-store"
                              >{{ row.displayShop || row.shop || "—" }} ·
                              {{ row.operator || "负责人未返回" }}</span
                            >
                            <em
                              v-if="row.variantParent"
                              class="variant-tag"
                              :title="`父 ASIN ${row.variantParent} · 同款变体已排在一起`"
                              >变体</em
                            >
                          </div>
                        </div>
                      </td>
                      <td>
                        <div class="status-stack">
                          <details v-if="row.executionStop" class="execution-verification-note" @click.stop>
                            <summary>{{ row.executionStop.label }} · 查看原记录</summary>
                            <div>{{ row.executionStop.note }}</div>
                            <div>{{ row.executionStop.recordedAt }} · 记录 #{{ row.executionStop.recordId }}</div>
                          </details>
                          <details v-else-if="row.executionProblem" class="execution-verification-note" @click.stop>
                            <summary>{{ row.executionProblem.title }} · 处理说明</summary>
                            <div>{{ row.executionProblem.description }}</div>
                            <div>{{ row.executionProblem.owner }}：{{ row.executionProblem.action }}</div>
                          </details>
                          <details v-else-if="row.executionAdviceNote" class="execution-verification-note" @click.stop>
                            <summary>{{ row.executionAdviceNote.split('；')[0] }} · 查看原因</summary>
                            <div>{{ row.executionAdviceNote }}</div>
                          </details>
                          <StatusBadge
                            v-if="queueStockout(row)"
                            tone="danger"
                            class="stockout-badge"
                            title="FBA 可售为 0；采购中和在途不计入可售库存"
                            >已断货</StatusBadge
                          >
                          <span v-if="latestRestockRemark(row)?.choice !== 'no' || row.queueState === 'blocked'"
                            :class="['state-badge', queueStateBadge(row).className]">
                            {{ queueStateBadge(row).label }}
                          </span>
                          <button
                            v-if="restockTask(row)"
                            type="button"
                            class="analysis-button"
                            :title="`备货任务 #${restockTask(row)!.taskId} · ${restockTask(row)!.status}（独立于周重点跟踪）`"
                            @keydown.stop
                            @click.stop="openRestockTracking(row)"
                          >
                            备货跟踪中
                          </button>
                          <span
                            v-if="chainOf(row) && summaryText(chainOf(row)!)"
                            :class="[
                                        'chain-badge',
                                        `chain-${summaryTone(chainOf(row)!)}`
                                      ]"
                            >{{ summaryText(chainOf(row)!) }}</span
                          >
                          <span
                            v-if="row.diagnosisAction && !(latestRestockRemark(row)?.choice === 'no' && row.diagnosisAction === '加码')"
                            :class="['diagnosis-badge', `diagnosis-${diagnosisTone(row.diagnosisAction)}`]"
                            >{{ row.diagnosisAction }}</span
                          >
                        </div>
                      </td>
                      <td class="numeric">
                        <div class="queue-number-stack">
                          <strong :title="executionOf(row).fba.caption"
                            >{{ executionOf(row).fba.valueLabel }}<span class="metric-unit">件</span></strong
                          >
                          <span :title="executionOf(row).coverage.caption"
                            >可售 {{ executionOf(row).coverage.valueLabel }} 天</span
                          >
                          <span class="metric-caption" :title="executionOf(row).daily.caption"
                            >日均 {{ executionOf(row).daily.valueLabel }} 件</span
                          >
                          <div class="restock-days-control">
                            <span title="本批建议实际采用的目标备货天数，不是当前库存可售天数">备货 {{ executionOf(row).targetDays == null ? '待核' : `${formatNumber(executionOf(row).targetDays)} 天` }}</span>
                            <button type="button" class="row-detail-toggle"
                              :disabled="queueBusy || batchBusy || !canAnalyze(row) || !row.localSku"
                              :aria-label="`${row.localSku} 修改备货天数`" @click.stop="daysRow = row">修改</button>
                          </div>
                          <span v-if="row.restockDaysSetting?.status === 'unavailable'" class="metric-caption">天数设置暂未读取</span>
                          <span v-else-if="row.restockDaysSetting?.days != null" class="metric-caption">下次目标 {{ row.restockDaysSetting.days }} 天</span>
                        </div>
                      </td>
                      <td
                        class="numeric"
                        :title="row.currentShippingStockReason || '当前仓库库存；没有实时读取时保留来源快照'"
                      >
                        <strong class="queue-main-quantity">{{ formatNumber(executionOf(row).local) }}</strong><span class="metric-unit">件</span>
                      </td>
                      <td class="numeric"><strong class="queue-main-quantity">{{ formatNumber(executionOf(row).signed) }}</strong><span class="metric-unit">件</span></td>
                      <td class="numeric">
                        <strong class="queue-main-quantity">{{ formatNumber(executionOf(row).purchase) }}</strong><span class="metric-unit">{{ executionOf(row).purchaseUnit }}</span>
                      </td>
                      <td class="numeric">
                        <dl class="queue-channel-values">
                          <dt>空派</dt>
                          <dd>{{ formatNumber(executionOf(row).shipping.air) }} 件</dd>
                          <dt>卡航</dt>
                          <dd>{{ formatNumber(executionOf(row).shipping.kahang) }} 件</dd>
                          <dt>海派</dt>
                          <dd>{{ formatNumber(executionOf(row).shipping.sea) }} 件</dd>
                        </dl>
                        <div class="submitted-shipping-summary queue-number-stack" :title="executionOf(row).submittedShipping.note">
                          <span>{{ executionOf(row).submittedShipping.label }}</span>
                          <strong>{{ formatNumber(executionOf(row).submittedShipping.quantity) }} 件</strong>
                        </div>
                      </td>
                      <td class="numeric">
                        <div class="queue-number-stack" :title="executionOf(row).profitNote">
                          <strong :class="{ 'negative-profit': (executionOf(row).unitProfit ?? 0) < 0 }">{{
                            formatMoney(executionOf(row).unitProfit, 2)
                          }}</strong>
                          <span
                            >毛利率 {{ formatNumber(executionOf(row).margin, 2)
                            }}{{ executionOf(row).margin == null ? "" : "%" }}</span
                          >
                          <span class="metric-caption">{{
                            row.profitEvidence?.identityScope === "shop_asin"
                              ? "ASIN单件 · 人民币"
                              : "单件 · 人民币"
                          }}</span>
                        </div>
                      </td>
                      <td class="action-column">
                        <div class="fulfilment-actions">
                          <button
                            type="button"
                            class="row-detail-toggle"
                            :aria-expanded="Boolean(expandedDetails[productIdentity(row)])"
                            @click.stop="
                              expandedDetails[productIdentity(row)] = !expandedDetails[productIdentity(row)]
                            "
                            @keydown.stop
                          >
                            {{ expandedDetails[productIdentity(row)] ? "收起详情" : "展开详情" }}
                          </button>
                          <button type="button" class="row-detail-toggle"
                            :disabled="queueBusy || batchBusy || remarkBusy || !canRecordFeedback(row)"
                            @click.stop="openRestockRemark(row)">填写备注</button>
                          <div
                            v-if="pendingPurchaseDispatchSummary(row.executionAdvice, row)"
                            class="receipt-verification"
                            @click.stop
                            @keydown.stop
                          >
                            <PurchaseActions
                              trace-only
                              confirm-trace
                              trace-label="核查"
                              trace-title="核实物流签收"
                              :identity="{ sid: row.sid, asin: row.asin, seller_sku: row.sku }"
                              @updated="refreshAfterDecision"
                            />
                          </div>
                          <span v-if="shippingCart.contains(row)" class="execution-note">已加入发货清单</span>
                          <button
                            type="button"
                            class="analysis-button"
                            :disabled="!canAnalyze(row)"
                            :title="canAnalyze(row) ? '打开精确店铺产品分析' : '缺少 SID、ASIN 或 Seller SKU'"
                            @click.stop="openAnalysis(row)"
                          >
                            {{ row.executionProblem ? '查看依据并处理 →' : '分析 →' }}
                          </button>
                          <details v-if="latestRestockRemark(row)" class="restock-remark" @click.stop>
                            <summary>备货备注 · {{ latestRestockRemark(row)?.choice === 'no' ? '不备货' : '继续备货' }}</summary>
                            <div class="restock-remark-content">
                              <p>{{ latestRestockRemark(row)?.reason }}</p>
                              <div class="restock-remark-meta">
                                <span>{{ latestRestockRemark(row)?.createdBy }}</span>
                                <time :datetime="latestRestockRemark(row)?.createdAt">{{ latestRestockRemark(row)?.createdAt?.replace('T', ' ').slice(0, 16) }}</time>
                              </div>
                            </div>
                          </details>
                        </div>
                      </td>
                    </tr>
                    <tr v-if="expandedDetails[productIdentity(row)]" class="queue-detail-row">
                      <td colspan="9" @click.stop @keydown.stop>
                        <div class="queue-detail-feedback">
                          <strong>运营反馈</strong>
                          <div class="feedback-cell" @click.stop>
                            <details v-if="row.feedbackHistory?.length" class="feedback-history">
                              <summary>已记录 {{ row.feedbackCount }} 条反馈 · 查看最近10条</summary>
                              <p v-for="entry in row.feedbackHistory" :key="entry.id">
                                {{ entry.note }}<br />{{ entry.createdBy }} ·
                                {{ entry.createdAt }}
                              </p>
                            </details>
                            <div v-if="canRecordFeedback(row)" class="feedback-box">
                              <el-input
                                v-model="feedbackDrafts[productIdentity(row)]"
                                @update:model-value="rememberFeedbackVersion(row)"
                                size="small"
                                maxlength="200"
                                placeholder="填写反馈，回车保存"
                                aria-label="运营反馈，回车保存"
                                :disabled="queueBusy || feedbackSaving[productIdentity(row)]"
                                @keyup.enter="saveInlineFeedback(row)"
                              />
                              <button
                                type="button"
                                class="feedback-save"
                                :disabled="queueBusy || feedbackSaving[productIdentity(row)]"
                                title="保存内部反馈记录"
                                @click="saveInlineFeedback(row)"
                              >
                                存
                              </button>
                            </div>
                            <span v-else class="feedback-disabled" :title="reasonFor(row).detail">—</span>
                          </div>
                        </div>
                        <ProcurementBasis
                          :show-explanations="false"
                          :evidence="executionOf(row).basis.evidence"
                          :channels-verified="executionOf(row).basis.channelsVerified"
                          :missing-note="executionOf(row).basis.note"
                        />
                      </td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>

            <footer class="queue-footer" :inert="queueBusy || undefined">
              <el-pagination
                v-model:current-page="page"
                :page-size="pageSize"
                :page-sizes="PAGE_SIZES"
                :total="payload?.pagination.total || 0"
                layout="sizes, prev, pager, next, total"
                background
                @current-change="changePage"
                @size-change="changePageSize"
              />
            </footer>
          </template>
        </div>
      </section>
    </div>
    <el-dialog v-model="batchFeedbackOpen" title="统一反馈" width="min(560px, calc(100vw - 32px))" append-to-body :close-on-click-modal="false" :close-on-press-escape="!batchBusy" :show-close="!batchBusy">
      <div class="batch-feedback-editor" :inert="batchBusy || queueBusy || undefined">
        <p>已选 {{ batchRows.length }} 条 · 保留已有草稿</p>
        <el-input v-model="batchNote" type="textarea" :rows="3" maxlength="180" show-word-limit placeholder="填写内部反馈" aria-label="批量反馈内容" />
        <p v-if="batchResult" role="status">{{ batchResult }}</p>
      </div>
      <template #footer>
        <el-button class="studio-ghost" :disabled="batchBusy || queueBusy || !batchRows.length || !batchNote.trim()" @click="fillBatchFeedback">填入选中行</el-button>
        <el-button class="studio-primary" :loading="batchBusy" :disabled="queueBusy || !batchRows.length" @click="saveBatchFeedback">保存反馈</el-button>
      </template>
    </el-dialog>

    <RestockDaysDialog :row="daysRow" @close="daysRow = null" @saved="refreshAfterDecision" />
    <RestockRemarkDialog :row="remarkRow" :can-save="Boolean(remarkRow && canRecordFeedback(remarkRow))"
      :save="saveRestockRemark" @close="remarkRow = null" @saved="refreshAfterDecision"
      @conflict="refreshRemarkConflict" @busy-change="remarkBusy = $event" />

    <el-dialog
      v-model="batchTagOpen"
      append-to-body
      title="批量添加我的标签"
      width="min(560px, 92vw)"
      :close-on-click-modal="false"
      :close-on-press-escape="!batchBusy"
      :show-close="!batchBusy"
    >
      <div class="batch-tag-dialog">
        <p>
          为以下
          {{ batchTagTargets.length }}
          个产品追加个人标签，原有标签保留。同名标签自动跳过。
        </p>
        <el-select
          v-model="batchTagDraft"
          multiple
          filterable
          allow-create
          default-first-option
          :multiple-limit="10"
          :disabled="batchBusy"
          placeholder="选择或输入标签后回车"
          aria-label="批量添加的标签"
        >
          <el-option
            v-for="name in tagOptions"
            :key="name"
            :label="name"
            :value="name"
          />
        </el-select>
        <el-button
          v-if="tagLoadError"
          link
          type="danger"
          :disabled="batchBusy"
          @click="loadTagOptions"
          >已有标签读取失败，点击重试</el-button
        >
        <ul>
          <li v-for="row in batchTagTargets" :key="productIdentity(row)">
            {{ row.shop }} · {{ row.localSku || row.sku }} · {{ row.asin }} ·
            {{ row.sku }}
          </li>
        </ul>
        <p v-if="batchTagError" class="batch-tag-error" role="alert">
          {{ batchTagError }}
        </p>
        <p v-if="batchBusy" role="status">正在逐条保存，请稍候…</p>
      </div>
      <template #footer>
        <el-button
          class="studio-ghost"
          :disabled="batchBusy"
          @click="batchTagOpen = false"
          >关闭</el-button
        >
        <el-button
          class="studio-primary"
          :loading="batchBusy"
          :disabled="!batchTagDraft.length || !batchTagTargets.length"
          @click="saveBatchTags"
          >{{ batchTagError ? "重试未完成产品" : "添加标签" }}</el-button
        >
      </template>
    </el-dialog>
    </template>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.restock-lookup-note {
  margin: 8px 16px;
  font-size: var(--ops-reading-size, var(--text-md));
  color: var(--ink-muted);
}

.execution-cell {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  min-width: 0;
  gap: 4px;
  text-align: left;
  font-family: var(--font-sans);
  font-size: var(--ops-reading-size, var(--text-md));
  font-weight: 400;
  color: var(--ink-strong);
  white-space: normal;
  overflow-wrap: anywhere;

  .execution-note {
    color: var(--ink-muted);
  }
}
.supply-risk { color: var(--ink-strong); }

.receipt-verification {
  min-width: 0;
  max-width: 100%;

  :deep(.purchase-actions) {
    min-width: 0;
    max-width: 100%;
  }

  :deep(.purchase-actions > .el-button) {
    min-width: 0;
    max-width: 100%;
    height: auto;
    min-height: var(--el-component-size);
    padding: 0;
    color: var(--ink-muted);
    background: transparent;
    border: 0;
    box-shadow: none;
    white-space: normal;
    line-height: 1.5;
  }

  :deep(.el-button > span) {
    min-width: 0;
    white-space: normal;
    overflow-wrap: anywhere;
  }
}

.fulfilment-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  min-width: 0;

  .analysis-button { padding: 0; }

  > * { min-width: 0; max-width: 100%; }
}

.restock-remark {
  flex-basis: 100%;
  padding-block: 6px;
  border-top: 1px solid var(--line);
  color: var(--ink-body);
  overflow-wrap: anywhere;

  summary {
    color: var(--ink-muted);
    cursor: pointer;
    &:hover { color: var(--ink-strong); }
    &:focus-visible { outline: 2px solid var(--brand-600); outline-offset: 2px; }
  }
}
.restock-remark-content {
  padding-top: 6px;
  line-height: 1.6;
  p { margin: 0 0 6px; white-space: pre-wrap; }
}
.restock-remark-meta {
  display: flex;
  flex-direction: column;
  color: var(--ink-muted);
}

.stock-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;

  span { white-space: nowrap; }
}

.row-context {
  color: var(--ink-body);

  summary {
    cursor: pointer;
  }

  p {
    margin: 4px 0;
  }
}

.batch-tag-dialog {
  font-size: var(--text-base);
  color: var(--ink-strong);

  .el-select {
    width: 100%;
  }
  p {
    margin: 0 0 12px;
  }
  ul {
    max-height: 180px;
    overflow-y: auto;
    padding-left: 20px;
    margin: 12px 0;
  }
  li {
    overflow-wrap: anywhere;
  }
  .batch-tag-error {
    color: var(--danger-ink);
    white-space: pre-wrap;
  }
}

.batch-feedback {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 12px;
  border-bottom: 1px solid var(--line);
  font-size: var(--ops-reading-size, 14px);
}

.batch-idle {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
}

.batch-feedback-editor {
  font-size: var(--text-md);
  color: var(--ink-strong);
}
.ops-terminal-page {
  --ops-reading-size: var(--el-font-size-medium);
  --el-text-color-primary: var(--ink-strong);
  --el-text-color-regular: var(--ink-body);
  --el-text-color-secondary: var(--ink-muted);
  --el-font-size-base: var(--ops-reading-size);
  --el-font-size-small: var(--ops-reading-size);

  font-size: var(--ops-reading-size);
  line-height: 1.6;

  :deep(.pm-label),
  :deep(.pm-caption),
  :deep(.pm-unit),
  :deep(.pph-sub),
  :deep(.el-checkbox__label),
  :deep(.el-button),
  :deep(.el-input__inner),
  :deep(.el-select__wrapper),
  :deep(.el-textarea__inner),
  :deep(.el-form-item__label),
  :deep(.el-pagination),
  :deep(.dsc-yoy),
  :deep(.dsc-note) {
    font-size: var(--ops-reading-size);
  }

  min-width: 0;
  min-height: 100%;
  padding: 0 24px 40px;
  font-family: var(--font-sans);
  color: var(--ink-body);
}

.data-warning {
  display: flex;
  gap: 8px 14px;
  align-items: baseline;
  padding: 10px 12px;
  margin-bottom: 14px;
  background: var(--warning-bg);
  border-radius: var(--radius-control);

  strong,
  span {
    font-size: var(--ops-reading-size, 13.5px);
  }

  strong {
    color: var(--ink-strong);
  }

  span {
    color: var(--ink-muted);
    overflow-wrap: anywhere;
  }
}

.metric-groups {
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr);
  gap: 16px;
}

.metric-group {
  min-width: 0;

  + .metric-group {
    padding-left: 16px;
    border-left: 1px solid var(--line);
  }
}

.metric-group-title {
  margin: 0 0 6px;
  font-size: var(--ops-reading-size);
  font-weight: 600;
  color: var(--ink-strong);
}

.metric-row {
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
}

.metric-filter {
  min-width: 0;
  padding: 0;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--radius-card);

  :deep(.pm-num) {
    font-size: var(--ops-reading-size);
  }

  :deep(.portal-metric) {
    height: 100%;
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    padding: 8px;
    gap: 8px;
    white-space: nowrap;
    transition:
      border-color 160ms ease,
      box-shadow 160ms ease;
  }

  &:hover :deep(.portal-metric),
  &:focus-visible :deep(.portal-metric) {
    border-color: color-mix(in srgb, var(--brand-600) 38%, var(--line));
  }

  &.active :deep(.portal-metric) {
    background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
    border-color: var(--brand-600);
  }
}

.diagnosis-active-filter {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 7px 12px;
  font-size: var(--ops-reading-size, 13.5px);
  color: var(--ink-body);
  background: color-mix(in srgb, var(--brand-600) 7%, var(--surface-panel));
  border-top: 1px solid var(--line);
  border-right: 1px solid var(--line);
  border-left: 1px solid var(--line);

  strong {
    color: var(--brand-ink);
  }

  button {
    flex: 0 0 auto;
    padding: 2px 0;
    font: inherit;
    color: var(--brand-ink);
    cursor: pointer;
    background: transparent;
    border: 0;
  }
}

.diagnosis-filter {
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: space-between;
  min-width: 0;
  padding: 8px;
  white-space: nowrap;
  font: inherit;
  color: var(--ink-body);
  cursor: pointer;

  @include studio.card;

  span,
  strong {
    font-size: var(--ops-reading-size, 13.5px);
  }

  strong {
    font-family: var(--font-mono);
    color: var(--ink-strong);
  }

  &:hover,
  &:focus-visible,
  &.active {
    background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
    border-color: var(--brand-600);
  }
}

.diagnosis-force {
  color: var(--act-force);
}

.diagnosis-stop {
  color: var(--act-stop);
}

.diagnosis-ad {
  color: var(--act-ad);
}

.diagnosis-watch {
  color: var(--act-watch);
}

.diagnosis-push {
  color: var(--act-push);
}

.command-bar {
  padding: 10px 12px;
  margin-bottom: 10px;

  @include studio.card;
}

.filter-main {
  display: grid;
  grid-template-columns: minmax(120px, 1fr) minmax(110px, 1fr) minmax(240px, 1.4fr) minmax(210px, 2fr) auto auto;
  gap: 8px 12px;
  align-items: end;
}

.catalog-command .filter-main {
  grid-template-columns: minmax(160px, 240px) minmax(190px, 240px) minmax(240px, 1fr) auto;
}

.filter-extra {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px 12px;
  padding-top: 12px;
  margin-top: 12px;
  border-top: 1px solid var(--line);
}

.field-group {
  flex: 1 1 140px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;

  label {
    font-size: var(--text-base);
    color: var(--ink-muted);
  }
}

.shop-select,
.scope-select {
  width: 100%;
}

.filter-reset {
  min-width: 0;
  margin-left: 0;
}

.filter-more {
  margin-left: 0;
}

.search-group {
  flex: 2 1 240px;
}

.search-match-summary {
  margin: 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}

.search-control {
  display: flex;
  align-items: stretch;

  :deep(.el-textarea__inner) {
    min-height: 32px !important;
    border-radius: var(--radius-control) 0 0 var(--radius-control);
  }
}

.search-button {
  height: auto;
  min-width: 72px;
  margin-left: -1px;
  border-radius: 0 var(--radius-control) var(--radius-control) 0;
}

.catalog-command .search-control {
  flex-wrap: wrap;
  gap: 8px;

  :deep(.el-textarea) {
    flex: 1 1 240px;
    width: auto;
  }
  :deep(.el-textarea__inner) {
    border-radius: var(--radius-control);
  }
  .el-button {
    margin: 0;
    border-radius: var(--radius-control);
  }
}

.catalog-input-notice {
  margin: 0;
  color: var(--ink-body);
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}

/* 摘要区不再套卡:指标卡和诊断条各自是卡片,避免卡片套卡片(STYLE.md §4.1) */
.store-overview {
  min-width: 0;
}

.overview-loading {
  margin: 0 0 8px;
  font-size: var(--text-base);
}

.snapshot-details {
  margin-top: 8px;
  font-size: var(--text-base);

  summary {
    width: fit-content;
    cursor: pointer;
  }

  p {
    margin: 8px 0;
  }
}

.restock-pulse {
  display: grid;
  grid-template-columns: minmax(260px, 1.7fr) repeat(3, minmax(140px, 1fr));
  margin: 0;
  border-top: 1px solid var(--line);
  border-left: 1px solid var(--line);

  > div {
    min-width: 0;
    padding: 10px 12px;
    border-right: 1px solid var(--line);
    border-bottom: 1px solid var(--line);
  }

  dt,
  dd {
    margin: 0;
    font-size: var(--ops-reading-size, 13.5px);
  }

  dt {
    margin-bottom: 4px;
    color: var(--ink-muted);
  }

  dd {
    font-family: var(--font-mono);
    color: var(--ink-strong);
  }

  .pulse-intro dd {
    font-family: var(--font-sans);
    line-height: 1.5;
    color: var(--ink-muted);
  }
}

.terminal-layout {
  margin-top: 14px;
}

.queue-panel {
  width: 100%;
  min-width: 0;
  overflow: hidden;

  @include studio.card-strong;
}

.queue-head {
  display: flex;
  flex-wrap: nowrap;
  gap: 8px 16px;
  align-items: center;
  justify-content: space-between;
  min-height: 52px;
  padding: 10px 14px;
  overflow-x: auto;
  white-space: nowrap;
  border-bottom: 1px solid var(--line);

  div {
    display: flex;
    flex-shrink: 0;
    gap: 8px;
    align-items: baseline;
  }

  strong {
    font-size: var(--ops-reading-size, 15px);
    color: var(--ink-strong);
  }

  span {
    font-size: var(--ops-reading-size, 13.5px);
    color: var(--ink-muted);
  }
}

.queue-head .queue-rule {
  flex-shrink: 0;
  font-size: var(--text-base);
  line-height: 1.45;
  text-align: right;
}

.queue-head .pending-breakdown {
  font-size: var(--text-base);
}

.queue-loading-note {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  padding: 10px 14px;
  font-size: var(--ops-reading-size, 13.5px);
  line-height: 1.5;
  overflow-wrap: anywhere;
  background: var(--surface-sunken);
  border-bottom: 1px solid var(--line);

  strong {
    color: var(--ink-strong);
  }

  span {
    color: var(--ink-muted);
  }
}

.queue-content {
  min-height: 160px;
}

.desktop-table-wrap {
  min-height: 360px;

  max-height: calc(100vh - 240px);
  // 九列保留阅读字号，小屏仅在表格容器内滚动。
  overflow-x: auto;
  overflow-y: auto;
}

.queue-table {
  width: 100%;
  min-width: 1160px;
  table-layout: fixed;
  border-spacing: 0;
  border-collapse: separate;

  th,
  td {
    padding: 12px;
    font-family: var(--font-sans);
    font-size: var(--ops-reading-size, 13.5px);
    line-height: 1.5;
    vertical-align: middle;
    text-align: left;
    border-bottom: 1px solid var(--line);
  }

  th {
    position: sticky;
    top: 0;
    z-index: 2;
    font-size: var(--ops-reading-size, 13.5px);
    font-weight: 600;
    color: var(--ink-body);
    white-space: normal;
    background: var(--surface-sunken);
  }

  td {
    padding-top: 12px;
    padding-bottom: 12px;
  }

  .status-stack {
    flex-direction: column;
    gap: 6px;
    align-items: flex-start;

    .state-badge {
      order: 1;
      width: auto;
      padding: 2px 8px;
    }

    .analysis-button,
    .chain-badge {
      order: 2;
    }
  }

  .execution-cell {
    gap: 2px;
  }

  tbody tr {
    &:hover,
    &:focus-visible {
      outline: none;
      background: color-mix(in srgb, var(--brand-600) 4%, var(--surface-panel));
    }

    &.selected {
      background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));

      td:first-child {
        box-shadow: inset 2px 0 var(--brand-600);
      }
    }

  }

  .numeric {
    font-family: var(--font-sans);
    font-variant-numeric: tabular-nums;
    font-feature-settings: "tnum" 1;
    text-align: right;
    white-space: nowrap;
  }

  th.numeric { white-space: normal; }
}



.product-column {
  width: 21%;
}



.grade-badge {
  --grade-color: var(--ink-muted);

  display: inline-block;
  padding: 3px 8px;
  font-weight: 700;
  color: color-mix(in srgb, var(--grade-color) 55%, var(--ink-strong));
  white-space: nowrap;
  background: color-mix(in srgb, var(--grade-color) 20%, var(--surface-panel));
  border: 1px solid var(--grade-color);
  border-radius: var(--radius-md);

  &.grade-premium {
    --grade-color: color-mix(in srgb, var(--brand-600) 60%, var(--danger));

    box-shadow: inset 0 0 0 1px var(--grade-color);
  }
  &.grade-success {
    --grade-color: var(--success);
  }
  &.grade-brand {
    --grade-color: var(--brand-600);
  }
  &.grade-warning {
    --grade-color: var(--warning);
  }
  &.grade-danger {
    --grade-color: var(--danger);
  }
}



.state-column {
  width: 13%;
}







/* ⚠️ 这里**不能**用 display:flex —— 它是 <td>。把单元格改成 flex 容器会让它
   脱离表格的行高对齐:vertical-align 失效,border-bottom 按自身内容高度画,
   于是首列的分隔线与同行其它列错位(实测线会穿过 SKU 文本)。
   保持 table-cell,内部用 inline-block 并排。 */
.product-cell {
  .product-identity {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    min-width: 0;
  }

  .product-select { flex: none; }

  img, .image-fallback {
    width: 36px;
    height: 40px;
    flex: none;
    object-fit: contain;
    background: var(--surface-base);
    border: 1px solid var(--line);
    border-radius: var(--radius-md);
  }

  .image-fallback { display: grid; place-items: center; }

  .product-info { flex: 1; min-width: 0; }

  .product-sku-line {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }

  strong {
    font-family: var(--font-mono);
    font-size: var(--ops-reading-size);
    color: var(--ink-strong);
    font-weight: 600;
    overflow-wrap: anywhere;
  }

  .product-asin {
    display: block;
    margin-top: 3px;
    font-weight: 500;
    color: var(--ink-body);
  }

  .product-name-line { display: flex; align-items: baseline; gap: 6px; margin-top: 4px; }
  .product-name-line .row-detail-toggle { flex: none; min-height: 32px; padding: 2px 0; }

  .product-name {
    min-width: 0;
    flex: 1;
    overflow: hidden;
    color: var(--ink-muted);
    text-overflow: ellipsis;
    white-space: nowrap;

    &.expanded { overflow-wrap: anywhere; white-space: normal; }
  }

  .product-store {
    display: block;
    margin-top: 3px;
    color: var(--ink-muted);
    overflow-wrap: anywhere;
  }
}

.fba-column { width: 10%; }
.profit-column { width: 11%; }
.stock-column { width: 7%; }
.purchase-column { width: 8%; }
.shipping-column { width: 11%; }

.queue-number-stack { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }
.restock-days-control { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 4px 8px; color: var(--ink-muted); }
.queue-table .queue-main-quantity, .queue-number-stack > strong {
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--ink-strong);
}
.metric-unit { padding-left: 4px; font-size: var(--ops-reading-size); font-weight: 400; color: var(--ink-muted); }
.queue-number-stack > span { color: var(--ink-muted); }
.metric-caption { color: var(--ink-muted); }
.queue-number-stack > .negative-profit { color: var(--danger-ink); }
.submitted-shipping-summary { margin-top: 8px; padding-top: 6px; border-top: 1px solid var(--line); }
.queue-channel-values {
  display: grid;
  grid-template-columns: auto max-content;
  justify-content: end;
  gap: 4px 12px;
  margin: 0;
  dt { text-align: left; color: var(--ink-muted); }
  dd { margin: 0; text-align: right; }
}
.row-detail-toggle {
  min-height: 32px;
  padding: 4px 0;
  font: inherit;
  color: var(--ink-muted);
  cursor: pointer;
  background: transparent;
  border: 0;
  &:hover:not(:disabled) { color: var(--ink-strong); text-decoration: underline; }
  &:disabled { color: var(--ink-faint); cursor: not-allowed; }
}
.queue-detail-row {
  background: var(--surface-sunken);
  td { padding: 16px !important; }
}
.queue-detail-feedback {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  margin: 14px 0;
  .feedback-cell { flex: 1; min-width: 0; }
}


/* 变体标记:说明「这几行为什么挨着」。不用品牌蓝 —— 该列已有蓝色选中条(§7) */
.variant-tag {
  flex: none;
  padding: 0 5px;
  font-family: var(--font-sans);
  font-size: var(--ops-reading-size, 11px);
  font-style: normal;
  color: var(--ink-muted);
  cursor: help;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.state-badge {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  min-height: 24px;
  padding: 2px 8px;
  font-size: var(--ops-reading-size, 13.5px);
  white-space: normal;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.status-stack {
  display: flex;
  flex-direction: column;
  gap: 5px;
  align-items: flex-start;
}

.execution-verification-note {
  max-width: 100%;
  font-size: var(--ops-reading-size, var(--text-reading));
  color: var(--warning-ink);
  overflow-wrap: anywhere;

  summary { cursor: pointer; }
  div { color: var(--ink-body); }
}

.stockout-row {
  .stockout-badge {
    font-size: var(--ops-reading-size, var(--text-md));
    font-weight: 700;
    color: var(--danger-ink);
    white-space: normal;
  }

  .risk-quantity-cell .stockout-summary {
    font-size: var(--ops-reading-size, var(--text-md));
    font-weight: 600;
    color: var(--ink-strong);
  }

  .state-badge,
  .diagnosis-badge {
    color: var(--ink-body);
    background: var(--surface-sunken);
    border-color: var(--line);
  }
}

.diagnosis-badge {
  display: inline-flex;
  min-height: 22px;
  padding: 1px 7px;
  font-size: var(--ops-reading-size, 13.5px);
  background: color-mix(in srgb, currentColor 7%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, currentColor 25%, var(--line));
  border-radius: var(--radius-md);
}

/* 补货链路徽标:同 diagnosis-badge 写法。补货事项保留品牌蓝;已错过只用中性灰,不算谁的逾期 */
.chain-badge {
  display: inline-flex;
  min-height: 22px;
  padding: 1px 7px;
  font-size: var(--ops-reading-size, var(--text-reading));
  background: color-mix(in srgb, currentColor 7%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, currentColor 25%, var(--line));
  border-radius: var(--radius-md);
}

.chain-warning {
  color: var(--warning-ink);
}

.chain-info {
  color: var(--brand-ink);
}

.chain-neutral {
  color: var(--ink-muted);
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

.state-supply {
  color: var(--brand-ink);
  background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
  border-color: color-mix(in srgb, var(--brand-600) 28%, var(--line));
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

.state-quiet {
  color: var(--ink-muted);
  background: var(--surface-sunken);
}





/* 月利润为负 = 在亏钱,必须一眼看见 */
/* 预警 chip:一行里可能同时断货 + 亏损 + 有建议,逐条列出而不是压成一句话 */
.alert-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin: 5px 0 4px;
}

.alert-chip {
  display: inline-block;
  max-width: 100%;
  padding: 1px 7px;
  font-size: var(--ops-reading-size, 12px);
  line-height: 1.55;
  white-space: normal;
  overflow-wrap: anywhere;
  border-radius: var(--radius-md);

  &.chip-danger {
    color: var(--danger-ink);
    background: color-mix(in srgb, var(--danger) 10%, transparent);
  }

  &.chip-warning {
    color: var(--warning-ink);
    background: color-mix(in srgb, var(--warning) 13%, transparent);
  }
}

.action-column {
  width: 12%;
  padding-right: 8px !important;
  padding-left: 8px !important;
  text-align: left !important;
}



.feedback-cell {
  cursor: default;
}

.feedback-box {
  --ops-reading-size: var(--text-base);

  display: flex;
  gap: 4px;
  align-items: center;
  min-width: 0;

  :deep(.el-input) {
    flex: 1;
    min-width: 0;
  }

  :deep(.el-input__wrapper) {
    min-height: 32px;
  }

  :deep(.el-input__inner) {
    font-size: var(--ops-reading-size, 13.5px);
  }
}

.feedback-save {
  flex: none;
  padding: 4px 9px;
  font-size: var(--ops-reading-size, 13.5px);
  color: var(--brand-ink);
  cursor: pointer;
  background: transparent;
  border: 1px solid color-mix(in srgb, var(--brand-600) 35%, var(--line));
  border-radius: var(--radius-control);

  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  }

  &:disabled {
    color: var(--ink-faint);
    cursor: not-allowed;
    border-color: var(--line);
  }
}

.feedback-disabled {
  color: var(--ink-faint);
  cursor: help;
}

.analysis-button {
  min-height: 32px;
  padding: 5px 9px;
  font: inherit;
  font-size: var(--ops-reading-size, 13.5px);
  color: var(--brand-ink);
  cursor: pointer;
  background: transparent;
  border: 0;

  &:hover:not(:disabled) {
    text-decoration: underline;
  }

  &:disabled {
    color: var(--ink-ghost);
    cursor: not-allowed;
  }
}

.queue-footer {
  display: flex;
  justify-content: flex-end;
  min-height: 52px;
  padding: 10px 14px;
  border-top: 1px solid var(--line);
}

/* 产品图 → 亚马逊前台。只做轻提示,不在列表里加显眼的外链图标(§7 降噪) */
.product-thumb-link {
  display: inline-flex;
  flex-shrink: 0;
  border-radius: var(--radius-md);
  transition: box-shadow 140ms ease;

  &:hover,
  &:focus-visible {
    box-shadow: 0 0 0 2px var(--brand-600);
  }

  img {
    display: block;
  }
}



@media (width <= 1360px) {
  .metric-groups {
    grid-template-columns: minmax(0, 1fr);
  }

  .metric-group + .metric-group {
    padding-left: 0;
    border-left: 0;
  }

  .desktop-table-wrap {
    max-height: none;
  }
}

@media (width <= 1100px) {
  .catalog-command .filter-main {
    grid-template-columns: minmax(0, 1fr);
  }

  .filter-main {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .search-group {
    grid-column: 1 / -1;
  }
}

@media (width <= 960px) {
  .filter-main,
  .filter-extra {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .search-group {
    grid-column: 1 / -1;
  }

  .execution-view-group {
    grid-column: 1 / -1;
  }

  :deep(.pph-actions) {
    flex-wrap: wrap;
    max-width: 100%;
  }

  .ops-terminal-page {
    padding: 0 12px 32px;
  }

  .data-warning {
    flex-direction: column;
    align-items: flex-start;
  }

  .shop-select,
  .scope-select,
  .search-group {
    width: 100%;
  }

  .metric-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .restock-pulse {
    grid-template-columns: repeat(2, minmax(0, 1fr));

    .pulse-intro {
      grid-column: 1 / -1;
    }
  }

  .queue-rule {
    text-align: left;
  }

  .queue-head {
    flex-wrap: wrap;
    white-space: normal;

    div {
      flex-wrap: wrap;
      flex-shrink: 1;
    }

    .queue-rule {
      flex-shrink: 1;
      text-align: left;
    }
  }











  .queue-footer {
    justify-content: center;
    overflow-x: auto;
  }
}
@media (width <= 640px) {
  .metric-filter :deep(.portal-metric) {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>

<style lang="scss">
/* Select menus teleport to body: scope the reading style with a dedicated class. */
.ops-queue-options .el-select-dropdown__item {
  font-size: var(--el-font-size-medium);
  color: var(--ink-strong);
  background-image: none;
}
</style>
