<script setup lang="ts">
import PriceInput from "./PriceInput.vue";
import SmartScript from "./SmartScript.vue";
import type {
  NegotiationScript,
  ScriptContext
} from "@/api/purchase-collaboration";
import { businessNumber } from "../../utils/business-number.mjs";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  computed,
  nextTick,
  onMounted,
  onUnmounted,
  reactive,
  ref,
  useId,
  watch
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { useWindowSize } from "@vueuse/core";
import CandidateActions from "./CandidateActions.vue";
import {
  onBeforeRouteLeave,
  onBeforeRouteUpdate,
  useRoute,
  useRouter
} from "vue-router";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import ProductIdentity from "./ProductIdentity.vue";
import ProductContacts from "./ProductContacts.vue";
import ProductDrawer from "./ProductDrawer.vue";
import PurchaseTrendPair from "./PurchaseTrendPair.vue";
import PurchasePlanSummary from "./PurchasePlanSummary.vue";
import PlanSalesTrend from "./PlanSalesTrend.vue";
import ProductRanking from "./ProductRanking.vue";
import { rankKey, type RankMetric } from "./ranking-metrics";
import { candidateProgress, currentAttention } from "./collaboration-state";
import CandidateScale from "./CandidateScale.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import SupplierQuotePanel from "./SupplierQuotePanel.vue";
import NegotiationResultForm from "./NegotiationResultForm.vue";
import NegotiationResultSummary from "./NegotiationResultSummary.vue";
import { trendGrains, type TrendGrain } from "./collaboration-trends";
import { purchaseDateShortcuts } from "./date-shortcuts";
import { saveDownload } from "@/utils/received-download";
import {
  collaborationContext,
  collaborationProgress,
  collaborationCandidates,
  collaborationPlans,
  collaborationSuppliers,
  collaborationQuoteReferences,
  collaborationTasks,
  collaborationTask,
  collaborationCurrent,
  createNegotiationTasks,
  startNegotiationTask,
  followNegotiationTask,
  saveNegotiationResult,
  type NegotiationResultDraft,
  saveAttentionNote,
  deleteNegotiationRecord,
  restoreNegotiationRecord,
  generateTaskAI,
  exportNegotiationTasks,
  type Candidate,
  type CandidateRank,
  type ProcurementContext,
  type NegotiationTask,
  type TaskEvent,
  type TaskReport,
  type ProgressReceipt,
  type SupplierCandidate,
  type PurchasePlanReport,
  type PurchasePlanRecord,
  type QuoteReference
} from "@/api/purchase-collaboration";

const filterId = useId();
const props = defineProps<{
  mode: "discover" | "tasks" | "watchlist";
  embedded?: boolean;
  active?: boolean;
  previewUserId?: number;
}>();
const emit = defineEmits<{
  tasks: [];
  role: [manager: boolean];
  attentionCount: [count: number];
  changed: [];
}>();
const isWatchlist = computed(() => props.mode === "watchlist");
const { width: viewportWidth } = useWindowSize();
const compact = computed(() => viewportWidth.value < 1024);
const discoveryCompact = computed(() => viewportWidth.value < 1100);
const filtersExpanded = ref(false);
const resultRegion = ref<HTMLElement>();
async function turnDiscoveryPage() {
  await load();
  await nextTick();
  resultRegion.value?.scrollIntoView({ block: "start" });
}
const route = useRoute();
const router = useRouter();
const context = ref<ProcurementContext>();
const preview = ref<number>(props.previewUserId);
const readonly = computed(() => !!context.value?.preview);
const manager = computed(() => !!context.value?.manager);
const canParticipate = computed(() => !!context.value?.can_start);
const collaborationReady = ref(false);
const warehouse = ref(
  props.mode !== "discover"
    ? ""
    : typeof route.query.group === "string" && route.query.group !== "all"
      ? route.query.group
      : "jingpu"
);
const warehouses = [
  { label: "精铺", value: "jingpu" },
  { label: "铺货", value: "puhuo" },
  { label: "澳洲铺货", value: "australia" },
  { label: "希音", value: "shein" }
];
const attentionWarehouses = computed(() => [
  { label: "全部仓库", value: "", count: taskData.value.attention_count },
  ...warehouses.map(w => ({
    ...w,
    count: taskData.value.attention_groups?.[w.value]
  }))
]);
const warehouseName = (key: string) =>
  warehouses.find(w => w.value === key)?.label || key;
const period = ref<string[]>(
  typeof route.query.start === "string" && typeof route.query.end === "string"
    ? [route.query.start, route.query.end]
    : []
);
const keyword = ref(
  props.mode === "discover" && typeof route.query.keyword === "string"
    ? route.query.keyword
    : ""
);
const signal = ref("");
const sort = ref<RankMetric>("quantity");
const discoveryView = ref(
  route.query.presentation === "ranking" ? "ranking" : "list"
);
const rankingRows = ref<CandidateRank[]>([]);
const rankingProduct = ref<Candidate>();
const rankingSelectedKey = ref("");
const rankingDetailLoading = ref(false);
const rankingDetailError = ref("");
let rankingDetailSerial = 0;
watch(discoveryView, value => {
  void router.replace({ query: { ...route.query, presentation: value } });
  if (value === "ranking") void load();
});
const scope = ref("top");
const trendGrain = ref<TrendGrain>(
  ["month", "order"].includes(String(route.query.grain))
    ? (route.query.grain as TrendGrain)
    : "order"
);
watch(trendGrain, value => {
  void router.replace({ query: { ...route.query, grain: value } });
});
const status = ref("");
const taskView = ref("mine");
const isDeletedView = computed(
  () => !isWatchlist.value && taskView.value === "deleted"
);
const taskViewOptions = [
  { label: "我的议价", value: "mine" },
  { label: "团队议价", value: "team" },
  { label: "已删除记录", value: "deleted" }
];
const assignee = ref<number>();
const helpOnly = ref(false);
const page = ref(1);
const loading = ref(true);
const error = ref("");
const products = ref<Candidate[]>([]);
const discoveryMode = ref("products");
const supplierRows = ref<SupplierCandidate[]>([]);
const supplierSort = ref("amount");
const supplierCurrency = ref("");
const supplierCurrencies = ref<string[]>([]);
const selectedSupplier = ref<SupplierCandidate>();
const supplierOpen = ref(false);
const supplierProducts = ref<Candidate[]>([]);
const supplierProductsLoading = ref(false);
const supplierProductsError = ref("");
const supplierProductsPage = ref(1);
const supplierProductsTotal = ref(0);
const supplierProductsSort = ref("quantity");
const expandedSupplierKeys = ref<string[]>([]);
const planOpen = ref(false);
const planProduct = ref<Candidate>();
const planDetail = ref<PurchasePlanReport>();
const planDetailLoading = ref(false);
const planDetailError = ref("");
const planPage = ref(1);
const planTotal = ref(0);
const planContext = ref({ group: "", window: "30", start: "", end: "" });
let planDetailSerial = 0;
function openPlans(product: Candidate) {
  planProduct.value = product;
  planContext.value = {
    group: warehouse.value,
    window: "all",
    start: product.start || "",
    end: product.end || ""
  };
  planPage.value = 1;
  planTotal.value = 0;
  planDetail.value = undefined;
  planOpen.value = true;
  void loadPlanDetail();
}
async function loadPlanDetail() {
  const id = ++planDetailSerial;
  if (!planProduct.value) return;
  planDetailLoading.value = true;
  planDetailError.value = "";
  planDetail.value = undefined;
  try {
    const data = await collaborationPlans({
      ...planContext.value,
      ...previewParams(),
      skus: JSON.stringify([planProduct.value.sku]),
      details: true,
      page: planPage.value,
      page_size: 20
    });
    if (id !== planDetailSerial || !planOpen.value) return;
    planDetail.value = data;
    planTotal.value = data.items[planProduct.value.sku]?.total || 0;
  } catch (e) {
    if (id === planDetailSerial) planDetailError.value = failure(e);
  } finally {
    if (id === planDetailSerial) planDetailLoading.value = false;
  }
}
const visiblePlan = computed(
  () => planProduct.value && planDetail.value?.items[planProduct.value.sku]
);
function planRecordProduct(record: PurchasePlanRecord) {
  const direct = record.match_kind !== "purchase_order";
  return {
    sku: record.plan_sku || planProduct.value?.sku || "",
    product_name:
      record.product_name || (direct ? planProduct.value?.product_name : ""),
    image_url:
      record.image_url || (direct ? planProduct.value?.image_url : null)
  };
}
function closePlanDetail() {
  if (!planOpen.value) planDetailSerial++;
}
let supplierSerial = 0;
const supplierRanking = computed(() => discoveryMode.value === "suppliers");
function changeDiscoveryMode() {
  search();
}
function openSupplier(supplier: SupplierCandidate) {
  selectedSupplier.value = supplier;
  supplierProducts.value = [];
  supplierProductsPage.value = 1;
  supplierProductsSort.value = "quantity";
  expandedSupplierKeys.value = [];
  supplierOpen.value = true;
  void loadSupplierProducts();
}
function openSupplierProduct(product: Candidate) {
  const expanded = expandedSupplierKeys.value.includes(product.sku);
  expandedSupplierKeys.value = expanded ? [] : [product.sku];
}
function closeSupplierProducts() {
  if (supplierOpen.value) return;
  supplierSerial++;
  selectedSupplier.value = undefined;
  supplierProducts.value = [];
  expandedSupplierKeys.value = [];
}
async function loadSupplierProducts() {
  const id = ++supplierSerial;
  if (!supplierOpen.value || !selectedSupplier.value) return;
  supplierProductsLoading.value = true;
  supplierProductsError.value = "";
  try {
    const data = await collaborationCandidates({
      ...params.value,
      ...previewParams(),
      scope: "all",
      signal: "",
      keyword: "",
      supplier_id: selectedSupplier.value.supplier_id,
      supplier_currency: selectedSupplier.value.currency,
      sort: supplierProductsSort.value,
      page: supplierProductsPage.value,
      page_size: 20
    });
    if (id !== supplierSerial || !supplierOpen.value) return;
    supplierProducts.value = (data.groups[0]?.items || []).map(item => ({
      ...item,
      supplier_context_id: selectedSupplier.value?.supplier_id,
      start: data.start,
      end: data.end
    }));

    supplierProductsTotal.value = data.groups[0]?.matched_count || 0;
    collaborationReady.value = !!data.collaboration_ready;
    supplierProductsError.value = data.attention_error || "";
    applyAttention(data);
  } catch (e) {
    if (id === supplierSerial) {
      supplierProductsError.value = failure(e);
      collaborationReady.value = false;
    }
  } finally {
    if (id === supplierSerial) supplierProductsLoading.value = false;
  }
}
const total = ref(0);
const source = ref("");
const attentionError = ref("");
const taskData = ref<TaskReport>({
  items: [],
  total: 0,
  counts: {},
  workload: []
});
let attentionRevision = 0;
let progressEpoch = 0;
function applyAttention(data: {
  attention_count?: number;
  attention_groups?: Record<string, number>;
  attention_revision?: number;
}) {
  if (
    data.attention_count === undefined ||
    !currentAttention(attentionRevision, data.attention_revision)
  )
    return;
  attentionRevision = data.attention_revision ?? attentionRevision;
  emit("attentionCount", data.attention_count);
  taskData.value.attention_count = data.attention_count;
  if (data.attention_groups)
    taskData.value.attention_groups = data.attention_groups;
}
function visibleCandidates() {
  return [
    ...new Set([
      ...products.value,
      ...(rankingProduct.value ? [rankingProduct.value] : []),
      ...(supplierOpen.value ? supplierProducts.value : [])
    ])
  ];
}
function applyProgress(
  data: ProgressReceipt,
  checked = data.checked_skus || []
) {
  const skus = new Set(checked);
  for (const item of visibleCandidates()) {
    if (!skus.has(item.sku)) continue;
    Object.assign(item, candidateProgress(item, warehouse.value, data.items));
    if (
      item.active_task?.assignee_id &&
      selectedProducts.value.includes(item)
    ) {
      productTable.value?.toggleRowSelection(item, false);
      selectedProducts.value = selectedProducts.value.filter(p => p !== item);
    }
  }
  applyAttention(data);
}
const selectedProducts = ref<Candidate[]>([]);
const productTable = ref();
const selectedCount = computed(() => selectedProducts.value.length);
const administratorOptions = computed(() => [
  ...new Map([
    ...(context.value?.administrators || []).map(p => [p.id, p] as const),
    ...(taskData.value.admin_workload || []).map(p => [p.id, p] as const)
  ]).values()
]);
const detail = ref<InstanceType<typeof ProductDrawer>>();
const params = computed(() => ({
  start: period.value?.[0],
  end: period.value?.[1],
  group: warehouse.value || "all",
  date_basis: "order_time"
}));
const previewParams = () =>
  preview.value ? { preview_user_id: preview.value } : {};
function newRequestId() {
  return typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}_${Math.random().toString(36).slice(2)}_${Math.random().toString(36).slice(2)}`;
}
const n = (v: number | null | undefined) =>
  v == null ? "—" : businessNumber(v);
function failure(e: any) {
  return typeof e?.response?.data?.detail === "string"
    ? e.response.data.detail
    : "读取或保存失败，请稍后重试；已有记录保留";
}
const counts = computed(() => taskData.value.counts);
const stateOptions = computed(() => [
  { label: "全部任务", value: "" },
  ...Object.entries(context.value?.statuses || {})
    .filter(([key]) => key !== "unassigned")
    .map(([value, label]) => ({
      label: `${value === "closed" ? "已结束/取消" : label} ${loading.value || error.value ? "—" : (counts.value[value] ?? 0)}`,
      value
    }))
]);
let serial = 0;
async function loadContext() {
  context.value = await collaborationContext(previewParams());
  emit("role", context.value.can_start);
}
async function load() {
  const id = ++serial;
  const epoch = progressEpoch;
  loading.value = true;
  error.value = "";
  clearSelection();
  rankingDetailSerial++;
  rankingProduct.value = undefined;
  rankingRows.value = [];
  try {
    if (!context.value) await loadContext();
    if (id !== serial) return;
    if (props.mode === "discover") {
      if (supplierRanking.value) {
        const data = await collaborationSuppliers({
          ...params.value,
          ...previewParams(),
          keyword: keyword.value,
          sort: supplierSort.value,
          currency: supplierCurrency.value,
          page: page.value,
          page_size: 30
        });
        if (id !== serial) return;
        supplierRows.value = data.groups[0]?.items || [];
        supplierCurrencies.value = data.groups[0]?.currencies || [];
        total.value = data.groups[0]?.matched_count || 0;
        source.value = data.source_watermark || "未提供同步时间";
        products.value = [];
        if (!period.value.length) period.value = [data.start, data.end];
        if (supplierOpen.value) await loadSupplierProducts();
        return;
      }
      const data = await collaborationCandidates({
        ...params.value,
        ...previewParams(),
        keyword: keyword.value,
        scope: scope.value,
        signal: signal.value,
        sort: sort.value,
        ranking: discoveryView.value === "ranking",
        page: page.value,
        page_size: 30
      });
      if (id !== serial) return;
      if (
        discoveryView.value === "ranking" &&
        data.groups[0] &&
        !Array.isArray(data.groups[0].ranking)
      ) {
        throw new Error("Ranking response unavailable");
      }
      products.value = (data.groups[0]?.items || []).map(item => ({
        ...item,
        start: data.start,
        end: data.end
      }));

      rankingRows.value = data.groups[0]?.ranking || [];
      total.value = data.groups[0]?.matched_count || 0;
      source.value = data.source_watermark || "未提供同步时间";
      attentionError.value = data.attention_error || "";
      collaborationReady.value = !!data.collaboration_ready;
      applyAttention(data);
      if (!period.value.length) period.value = [data.start, data.end];
    } else {
      const data = await collaborationTasks(taskParams());
      if (id !== serial) return;
      taskData.value = currentAttention(
        attentionRevision,
        data.attention_revision
      )
        ? data
        : {
            ...data,
            attention_count: taskData.value.attention_count,
            attention_groups: taskData.value.attention_groups
          };
      total.value = data.total;
      applyAttention(data);
    }
  } catch (e) {
    if (id === serial) error.value = failure(e);
  } finally {
    if (id === serial) {
      loading.value = false;
      // A save may finish while a user starts another source query.
      // Reconcile its work state without reading purchase history again.
      if (props.mode === "discover" && epoch !== progressEpoch)
        void refreshProgress();
    }
  }
}
async function selectRanking(row: CandidateRank) {
  rankingSelectedKey.value = rankKey(row);
  const id = ++rankingDetailSerial;
  const token = serial;
  rankingProduct.value = undefined;
  rankingDetailError.value = "";
  rankingDetailLoading.value = true;
  try {
    const existing = products.value.find(
      item => rankKey(item) === rankKey(row)
    );
    if (existing) {
      rankingProduct.value = existing;
      return;
    }
    const data = await collaborationCandidates({
      ...params.value,
      ...previewParams(),
      keyword: keyword.value,
      scope: scope.value,
      signal: signal.value,
      sort: sort.value,
      exact_sku: row.sku,
      supplier_currency: row.currency,
      page: 1,
      page_size: 10
    });
    if (id !== rankingDetailSerial || token !== serial) return;
    const product = data.groups[0]?.items.find(
      item => rankKey(item) === rankKey(row)
    );
    if (!product) {
      rankingDetailError.value = "该商品已不在当前结果中，请重新查询排名";
      return;
    }
    rankingProduct.value = { ...product, start: data.start, end: data.end };
    if (!data.collaboration_ready) collaborationReady.value = false;
  } catch (e) {
    if (id === rankingDetailSerial && token === serial)
      rankingDetailError.value = failure(e);
  } finally {
    if (id === rankingDetailSerial) rankingDetailLoading.value = false;
  }
}
function retryRankingDetail() {
  const row = rankingRows.value.find(
    row => rankKey(row) === rankingSelectedKey.value
  );
  if (row) void selectRanking(row);
}
function taskParams() {
  return {
    group: warehouse.value,
    status: isWatchlist.value
      ? "unassigned"
      : isDeletedView.value
        ? ""
        : status.value,
    assignee_id: isWatchlist.value ? undefined : assignee.value,
    mine: !isWatchlist.value && taskView.value === "mine",
    deleted: isDeletedView.value,
    keyword: keyword.value,
    help_only:
      isWatchlist.value || isDeletedView.value ? false : helpOnly.value,
    page: page.value,
    size: 30,
    ...previewParams()
  };
}
function clearSelection() {
  selectedProducts.value = [];
  productTable.value?.clearSelection();
}
function search() {
  page.value = 1;
  rankingSelectedKey.value = "";
  void load();
}
function broadenSearch() {
  keyword.value = "";
  if (props.mode === "discover") {
    scope.value = "all";
    signal.value = "";
  } else {
    warehouse.value = "";
    status.value = "";
    assignee.value = undefined;
    helpOnly.value = false;
  }
  search();
}
function goDiscovery() {
  void router.replace({ query: { ...route.query, view: "discover" } });
}
function changeTaskView() {
  assignee.value = undefined;
  status.value = "";
  helpOnly.value = false;
  search();
}
async function showMyTasks() {
  if (drawer.value && !(await canCloseTask())) return;
  drawer.value = false;
  taskView.value = "mine";
  warehouse.value = "";
  status.value = "";
  assignee.value = undefined;
  keyword.value = "";
  helpOnly.value = false;
  if (props.mode === "tasks") search();
  else emit("tasks");
}
const taskStatus = (task: NegotiationTask) =>
  task.deleted
    ? "已删除"
    : task.status === "closed" && task.outcome === "cancelled"
      ? "已取消"
      : context.value?.statuses[task.status];
watch(warehouse, () => {
  supplierOpen.value = false;
  if (props.mode === "discover")
    void router.replace({ query: { ...route.query, group: warehouse.value } });
  search();
});

const marking = reactive<Record<string, boolean>>({});
const markKeys = new Map<string, string>();
const productKey = (p: Candidate) =>
  JSON.stringify([warehouse.value, p.sku, p.currency, p.supplier_id]);
async function markAttention(rows: Candidate[]) {
  if (
    !canParticipate.value ||
    readonly.value ||
    !collaborationReady.value ||
    !rows.length
  )
    return;
  const pending = rows.filter(
    p => !p.attention_task && !!p.supplier_id && !marking[productKey(p)]
  );
  if (!pending.length) {
    ElMessage.info("这些商品已保存，可从关注待办或议价任务继续查看");
    return;
  }
  const key = pending.map(productKey).sort().join("|");
  const requestId = markKeys.get(key) || newRequestId();
  markKeys.set(key, requestId);
  const busyKeys = pending.map(productKey);
  const actor = context.value?.actor.id;
  progressEpoch++;
  busyKeys.forEach(key => {
    marking[key] = true;
  });
  try {
    const result = await createNegotiationTasks({
      start: params.value.start,
      end: params.value.end,
      group: warehouse.value,
      products: pending.map(p => ({
        sku: p.sku,
        currency: p.currency,
        supplier_id: p.supplier_id
      })),
      assignee_id: null,
      save_only: true,
      supplier_context_id: supplierOpen.value
        ? selectedSupplier.value?.supplier_id
        : undefined,
      request_id: requestId
    });
    markKeys.delete(key);
    progressEpoch++;
    if (actor === context.value?.actor.id && !readonly.value) {
      if (result.items && result.attention_count !== undefined)
        applyProgress(
          result as ProgressReceipt,
          pending.map(p => p.sku)
        );
      else void refreshProgress();
    }
    ElMessage.success(
      result.pending_count === result.saved
        ? "已加入我的关注待办"
        : "已保存；部分商品已在议价中，请查看跟进人，勿重复发起"
    );
  } catch (e) {
    ElMessage.error(failure(e));
  } finally {
    busyKeys.forEach(key => {
      marking[key] = false;
    });
  }
}
watch(
  () => props.mode,
  value => {
    taskView.value = "mine";
    warehouse.value =
      value === "discover"
        ? typeof route.query.group === "string" &&
          warehouses.some(w => w.value === route.query.group)
          ? route.query.group
          : "jingpu"
        : "";
    page.value = 1;
    keyword.value = "";
    void load();
  }
);
async function switchPerson() {
  attentionRevision = 0;
  progressEpoch++;
  clearSelection();
  selectedTask.value = undefined;
  drawer.value = false;
  assignee.value = undefined;
  status.value = "";
  taskView.value = "mine";
  await loadContext();
  await load();
}
onMounted(async () => {
  try {
    await loadContext();
    await load();
  } catch (e) {
    error.value = failure(e);
    loading.value = false;
  }
});
async function refresh() {
  if (props.mode === "discover") await refreshProgress();
  else await load();
}
function refreshWorkState() {
  progressEpoch++;
  if (props.mode === "discover") void refreshProgress();
  else void load();
}

defineExpose({
  previewUserId: preview,
  refresh,
  filters: computed<Record<string, string | number>>(
    () =>
      Object.fromEntries(
        Object.entries({ ...params.value, keyword: keyword.value }).filter(
          ([, value]) => value != null
        )
      ) as Record<string, string | number>
  )
});

const startOpen = ref(false);
const startForm = reactive({
  reason: "",
  goal: "",
  priority: "normal",
  follow_date: ""
});
const startProducts = ref<Candidate[]>([]);
const startTasks = ref<NegotiationTask[]>([]);
const saving = ref(false);
const requestKey = ref("");
const startSupplierContextId = ref<number>();
const openingStart = ref("");
const startItems = computed(() => [
  ...startProducts.value,
  ...startTasks.value.map(t => t.snapshot)
]);
const preparationForm = reactive({
  inquiry_quantity: undefined as number | undefined,
  target_price: undefined as number | undefined
});
const startScripts = reactive<Record<string, NegotiationScript | null>>({});
const scriptBusy = reactive<Record<string, boolean>>({});
const taskScriptBusy = ref(false);
const scriptKey = (p: Candidate) => `${p.sku}:${p.currency}:${p.supplier_id}`;
const anyScriptBusy = computed(() => Object.values(scriptBusy).some(Boolean));
function scriptContext(
  p: Candidate,
  group = warehouse.value,
  preparation?: { inquiry_quantity?: number; target_price?: number }
): ScriptContext {
  const draft =
    preparation || (startItems.value.length === 1 ? preparationForm : {});
  return {
    product: { sku: p.sku, currency: p.currency, supplier_id: p.supplier_id },
    group,
    start: p.start || String(params.value.start || ""),
    end: p.end || String(params.value.end || ""),
    inquiry_quantity: draft.inquiry_quantity,
    target_price: draft.target_price
  };
}
const quoteData = ref<QuoteReference[]>([]);
const quoteLoading = ref(false);
const quoteError = ref("");
let quoteSerial = 0;
const quoteFor = (p: Candidate) =>
  quoteData.value.find(
    q =>
      q.sku === p.sku &&
      q.supplier_id === p.supplier_id &&
      q.currency === p.currency
  );
async function loadQuoteReferences(items: Candidate[]) {
  const products = items
    .filter(p => p.supplier_id)
    .map(p => ({
      sku: p.sku,
      currency: p.currency,
      supplier_id: p.supplier_id
    }));
  if (!products.length) return;
  const id = ++quoteSerial;
  quoteLoading.value = true;
  quoteError.value = "";
  try {
    const data = await collaborationQuoteReferences({
      products: JSON.stringify(products),
      ...previewParams()
    });
    if (id !== quoteSerial) return;
    quoteData.value = data.items;
  } catch (e) {
    if (id === quoteSerial) quoteError.value = failure(e);
  } finally {
    if (id === quoteSerial) quoteLoading.value = false;
  }
}
watch(startOpen, open => {
  if (open) {
    quoteData.value = [];
    Object.assign(preparationForm, {
      inquiry_quantity: undefined,
      target_price: undefined
    });
    void loadQuoteReferences(startItems.value);
  } else quoteSerial++;
});
async function startProduct(p: Candidate) {
  if (
    !canParticipate.value ||
    props.mode !== "discover" ||
    readonly.value ||
    !collaborationReady.value ||
    openingStart.value
  )
    return;
  if (p.active_task?.assignee_id) {
    if (p.active_task.can_view) await openTask(p.active_task);
    else
      ElMessage.info(
        `${p.active_task.assignee_name}正在跟进此商品，无需重复发起`
      );
    return;
  }
  if (!p.active_task) {
    openStart(p);
    return;
  }
  openingStart.value = productKey(p);
  try {
    const saved = await collaborationTask(p.active_task.id, previewParams());
    if (saved.status !== "unassigned") {
      ElMessage.info("该商品进度已变化，请刷新后查看跟进人");
      await load();
      return;
    }
    openStart(undefined, saved);
  } catch (e) {
    ElMessage.error(failure(e));
    await refreshProgress();
  } finally {
    openingStart.value = "";
  }
}
function openStart(p?: Candidate, t?: NegotiationTask) {
  if (!canParticipate.value || readonly.value) return;
  if (
    !p &&
    !t &&
    selectedProducts.value.some(i => i.active_task?.assignee_id)
  ) {
    ElMessage.info(
      "所选商品中已有同事正在议价，请取消选择这些商品后再发起；仍可加入个人待办"
    );
    return;
  }
  if (t?.active_negotiation) {
    if (t.active_negotiation.can_view) void openTask(t.active_negotiation);
    else
      ElMessage.info(
        `${t.active_negotiation.assignee_name}正在跟进此商品，无需重复发起`
      );
    return;
  }
  startProducts.value = p ? [p] : selectedProducts.value;
  startTasks.value = t ? [t] : [];
  startSupplierContextId.value = supplierOpen.value
    ? (selectedSupplier.value?.supplier_id ?? undefined)
    : undefined;
  Object.assign(startForm, {
    reason: p?.signal || t?.reason || "",
    goal: "",
    priority: "normal",
    follow_date: ""
  });
  requestKey.value = newRequestId();
  startOpen.value = true;
}
async function saveStart() {
  if (
    !canParticipate.value ||
    readonly.value ||
    saving.value ||
    anyScriptBusy.value
  )
    return;
  saving.value = true;
  progressEpoch++;
  try {
    let ids: string[];
    let progress: ProgressReceipt | undefined;
    if (startTasks.value.length) {
      const task = startTasks.value[0];
      const result = await startNegotiationTask(task.id, {
        ...preparationForm,
        script_id: startScripts[scriptKey(task.snapshot)]?.id,
        version: task.version,
        request_id: requestKey.value
      });
      ids = [result.id];
      if (result.items) progress = result as ProgressReceipt;
    } else {
      const result = await createNegotiationTasks({
        start: params.value.start,
        end: params.value.end,
        group: warehouse.value,
        supplier_context_id: startSupplierContextId.value,
        products: startProducts.value.map(p => ({
          sku: p.sku,
          currency: p.currency,
          supplier_id: p.supplier_id,
          script_id: startScripts[scriptKey(p)]?.id
        })),
        ...startForm,
        ...(startItems.value.length === 1 ? preparationForm : {}),
        follow_date: startForm.follow_date || null,
        request_id: requestKey.value
      });
      ids = result.ids;
      if (result.items) progress = result as ProgressReceipt;
    }
    ElMessage.success(
      "已由你发起，可从顶部“我的议价”统一查看；同事能看到跟进状态"
    );
    startOpen.value = false;
    progressEpoch++;
    if (progress)
      applyProgress(
        progress,
        progress.checked_skus || startItems.value.map(p => p.sku)
      );
    emit("changed");
    if (props.mode !== "discover" || !progress) refreshWorkState();
    if (ids.length === 1) await openTask({ id: ids[0] });
  } catch (e) {
    ElMessage.error(failure(e));
    if (e?.response?.status === 409) {
      startOpen.value = false;
      await load();
      emit("changed");
    }
  } finally {
    saving.value = false;
  }
}

let progressTimer: ReturnType<typeof setInterval> | undefined;
let progressBusy = false;
let progressAgain = false;
async function refreshProgress() {
  if (
    !canParticipate.value ||
    props.mode !== "discover" ||
    loading.value ||
    props.active === false ||
    document.visibilityState !== "visible"
  )
    return;
  if (progressBusy) {
    progressAgain = true;
    return;
  }
  progressBusy = true;
  const token = serial;
  const epoch = progressEpoch;
  const selectedPerson = preview.value;
  const skus = [...new Set(visibleCandidates().map(p => p.sku))];
  try {
    const result = await collaborationProgress({
      skus: JSON.stringify(skus),
      ...previewParams()
    });
    if (
      token !== serial ||
      epoch !== progressEpoch ||
      selectedPerson !== preview.value
    )
      return;
    applyProgress(result, result.checked_skus || skus);
    attentionError.value = "";
    collaborationReady.value = true;
  } catch {
    if (
      token === serial &&
      epoch === progressEpoch &&
      selectedPerson === preview.value &&
      props.mode === "discover"
    ) {
      collaborationReady.value = false;
      attentionError.value =
        "议价进度暂时不可用，请刷新后再发起，避免重复联系供应商";
    }
  } finally {
    progressBusy = false;
    if (progressAgain) {
      progressAgain = false;
      void refreshProgress();
    }
  }
}

onMounted(() => {
  progressTimer = setInterval(() => {
    void refreshProgress();
  }, 20000);
});
onUnmounted(() => {
  if (progressTimer) clearInterval(progressTimer);
  planDetailSerial++;
  rankingDetailSerial++;
});
watch(
  () => props.active,
  active => {
    if (active) void refreshProgress();
  }
);

const drawer = ref(false);
const detailLoading = ref(false);
const taskDetailError = ref("");
const requestedTask = ref<{ id: string }>();
const selectedTask = ref<NegotiationTask>();
const currentEvidence = ref<Awaited<ReturnType<typeof collaborationCurrent>>>();
const currentLoading = ref(false);
const currentError = ref("");
async function loadCurrent() {
  const task = selectedTask.value;
  if (!task) return;
  currentLoading.value = true;
  currentError.value = "";
  try {
    const data = await collaborationCurrent(task.id, previewParams());
    if (selectedTask.value?.id === task.id) currentEvidence.value = data;
  } catch (e) {
    if (selectedTask.value?.id === task.id) currentError.value = failure(e);
  } finally {
    currentLoading.value = false;
  }
}
const resultForm = ref<{ submit: () => void; dirty: boolean }>();
const detailSections = ref<string[]>([]);
const taskImageParams = computed(() => ({
  ...previewParams(),
  deleted: !!selectedTask.value?.deleted
}));
let detailSerial = 0;
const attentionNote = reactive({
  note: "",
  priority: "normal",
  follow_date: ""
});
const attentionBaseline = ref("");
async function canCloseTask() {
  if (saving.value || aiLoading.value) return false;
  const changed =
    selectedTask.value?.status === "unassigned"
      ? JSON.stringify(attentionNote) !== attentionBaseline.value
      : resultForm.value?.dirty;
  if (!changed || readonly.value) return true;
  try {
    await ElMessageBox.confirm(
      "当前填写内容尚未保存，离开后将丢弃。可以选择继续填写后保存。",
      "有未保存的内容",
      {
        confirmButtonText: "继续填写",
        cancelButtonText: "丢弃并关闭",
        type: "warning",
        distinguishCancelAndClose: true
      }
    );
    return false;
  } catch (reason) {
    return reason === "cancel";
  }
}
async function closeTask(done?: () => void) {
  if (await canCloseTask()) {
    if (typeof done === "function") done();
    else drawer.value = false;
  }
}
onBeforeRouteLeave(() => (drawer.value ? canCloseTask() : true));
onBeforeRouteUpdate(async (to, from) => {
  if (!drawer.value || to.query.view === from.query.view) return true;
  if (!(await canCloseTask())) return false;
  drawer.value = false;
  return true;
});
async function openTask(t: { id: string }) {
  const id = ++detailSerial;
  drawer.value = true;
  requestedTask.value = { id: t.id };
  taskDetailError.value = "";
  detailLoading.value = true;
  selectedTask.value = undefined;
  currentEvidence.value = undefined;
  currentError.value = "";
  try {
    const data = await collaborationTask(t.id, {
      ...previewParams(),
      deleted: isDeletedView.value
    });
    if (id !== detailSerial) return;
    selectedTask.value = data;
    detailSections.value = [];
    quoteData.value = [];
    quoteError.value = "";
    quoteLoading.value = false;
    quoteSerial++;
    if (!data.snapshot.negotiation_preparation?.quote_reference)
      void loadQuoteReferences([data.snapshot]);
    Object.assign(attentionNote, {
      note:
        data.events?.find(e => e.action === "watch_note")?.payload.note || "",
      priority: data.priority,
      follow_date: data.follow_date || ""
    });
    attentionBaseline.value = JSON.stringify(attentionNote);
    requestKey.value = newRequestId();
  } catch (e) {
    if (id === detailSerial) taskDetailError.value = failure(e);
  } finally {
    if (id === detailSerial) detailLoading.value = false;
  }
}
async function saveWatchNote() {
  const task = selectedTask.value;
  if (!task || readonly.value || !canParticipate.value || saving.value) return;
  if (!attentionNote.note.trim()) {
    ElMessage.warning("请填写关注备注");
    return;
  }
  saving.value = true;
  try {
    const result = await saveAttentionNote(task.id, {
      ...attentionNote,
      follow_date: attentionNote.follow_date || null,
      version: task.version,
      request_id: requestKey.value
    });
    ElMessage.success("个人关注备注已保存");
    emit("changed");
    await openTask(task);
    refreshWorkState();
  } catch (e) {
    ElMessage.error(failure(e));
  } finally {
    saving.value = false;
  }
}
const latestAI = computed(
  () => selectedTask.value?.events?.find(e => e.action === "ai_ready")?.payload
);
function readableAIText(value: unknown) {
  if (typeof value !== "string") return "";
  // Older saved outputs retain their original text. Display a decline magnitude
  // after an explicit direction; signed comparisons such as 环比-100% stay intact.
  return value.replace(
    /(减少|下降|下滑|降幅)[−-](\d[\d,]*(?:\.\d+)?)(采购单位|%)/g,
    "$1$2$3"
  );
}
const latestAIFailure = computed(() => {
  const event = selectedTask.value?.events?.find(e =>
    ["ai_ready", "ai_failed"].includes(e.action)
  );
  return event?.action === "ai_failed" ? event.payload : null;
});
const lastFollow = (t: NegotiationTask) =>
  t.updated_at.slice(0, 16).replace("T", " ");
function eventLabel(event: TaskEvent) {
  if (event.payload.result_kind === "supplier_agreement")
    return "议价结果已保存";
  if (event.action === "follow" && event.payload.outcome === "cancelled")
    return "取消本轮议价";
  return (
    {
      assign: "历史分配 / 改派",
      select: "加入关注 / 选品",
      start: "本人发起议价",
      watch_note: "关注备注",
      follow: "跟进",
      ai_ready: "AI已保存",
      ai_failed: "AI生成未通过",
      ai_pending: "AI生成中",
      delete: "删除记录",
      restore: "恢复为历史记录"
    }[event.action] || event.action
  );
}
async function changeRecord(task: NegotiationTask, restore = false) {
  if (!manager.value || readonly.value || saving.value) return;
  let reason: string;
  try {
    const response = await ElMessageBox.prompt(
      restore
        ? `将 ${task.sku} 恢复到已结束的历史记录，不自动重启议价；当前同事的议价不受影响。`
        : `将 ${task.sku} 的整轮议价移至“已删除记录”，不再计入日常列表、统计和下载。沟通、报价和AI记录保留，负责人或管理员可恢复；进行中占用会释放。`,
      restore ? "恢复议价记录" : "删除团队议价记录",
      {
        customStyle: { width: "min(420px, calc(100vw - 32px))" },
        inputType: "textarea",
        inputPlaceholder: restore ? "请填写恢复原因" : "请填写删除原因",
        inputValidator: value =>
          (!!value?.trim() && value.trim().length <= 1000) ||
          "请填写1至1000字的操作原因",
        confirmButtonText: restore ? "确认恢复历史记录" : "确认删除本轮记录",
        cancelButtonText: "返回",
        closeOnClickModal: false
      }
    );
    reason = response.value.trim();
  } catch {
    return;
  }
  saving.value = true;
  try {
    const result = await (
      restore ? restoreNegotiationRecord : deleteNegotiationRecord
    )(task.id, {
      reason,
      version: task.version,
      request_id: newRequestId()
    });
    ElMessage.success(
      restore
        ? "已恢复到历史记录，未重新开始议价"
        : "已删除，可由负责人或管理员在已删除记录中恢复"
    );
    drawer.value = false;
    selectedTask.value = undefined;
    emit("changed");
    refreshWorkState();
  } catch (e) {
    ElMessage.error(failure(e));
  } finally {
    saving.value = false;
  }
}
async function cancelNegotiation() {
  const task = selectedTask.value;
  if (
    !task ||
    readonly.value ||
    saving.value ||
    ["closed", "unassigned"].includes(task.status)
  )
    return;
  let reason: string;
  try {
    const response = await ElMessageBox.prompt(
      `取消 ${task.sku} 本轮议价后，将解除进行中占用，其他采购可重新发起。已有依据、沟通、报价及AI记录保留。`,
      "取消本次议价",
      {
        inputType: "textarea",
        inputPlaceholder: "填写取消原因，例如误点发起、暂不推进",
        inputValidator: value =>
          (!!value?.trim() && value.trim().length <= 1900) ||
          "请填写1至1900字的取消原因",
        confirmButtonText: "确认取消本轮",
        cancelButtonText: "继续保留",
        closeOnClickModal: false
      }
    );
    reason = response.value.trim();
  } catch {
    return;
  }
  if (selectedTask.value?.id !== task.id || readonly.value) return;
  saving.value = true;
  try {
    const result = await followNegotiationTask(task.id, {
      version: task.version,
      request_id: newRequestId(),
      status: "closed",
      outcome: "cancelled",
      note: `取消原因：${reason}`
    });
    ElMessage.success("本轮议价已取消，历史记录保留，可在我的议价查看");
    emit("changed");
    await openTask(task);
    refreshWorkState();
  } catch (e) {
    ElMessage.error(failure(e));
  } finally {
    saving.value = false;
  }
}
async function saveAgreement(value: NegotiationResultDraft) {
  const task = selectedTask.value;
  if (!task || readonly.value || saving.value || taskScriptBusy.value) return;
  saving.value = true;
  try {
    const result = await saveNegotiationResult(task.id, {
      ...value,
      version: task.version,
      request_id: requestKey.value
    });
    ElMessage.success("议价结果与聊天截图已保存，本轮议价已完成");
    await openTask(task);
    refreshWorkState();
    emit("changed");
  } catch (e) {
    ElMessage.error(failure(e));
  } finally {
    saving.value = false;
  }
}
const aiLoading = ref(false);
async function generateAI() {
  const task = selectedTask.value;
  if (!task || readonly.value || aiLoading.value) return;
  aiLoading.value = true;
  try {
    const result = await generateTaskAI(task.id, {
      version: task.version,
      request_id: newRequestId()
    });
    if (selectedTask.value?.id === task.id) {
      // Do not overwrite an unsaved follow-up form after a long model request.
      const updated = await collaborationTask(task.id, previewParams());
      if (selectedTask.value?.id === task.id)
        selectedTask.value.events = updated.events;
    }
    result.status === "ready"
      ? ElMessage.success("单品AI参考已保存")
      : ElMessage.warning(result.message || "本次生成未通过，请查看记录");
  } catch (e) {
    ElMessage.error(failure(e));
  } finally {
    aiLoading.value = false;
  }
}
const downloading = ref(false);
async function withdraw(t: NegotiationTask) {
  if (!canParticipate.value || readonly.value) return;
  try {
    await ElMessageBox.confirm(
      "确认从个人关注待办移出该商品？标记时的依据与历史备注仍会保留。",
      "移出关注待办",
      {
        confirmButtonText: "移出待办",
        cancelButtonText: "返回"
      }
    );
    await followNegotiationTask(t.id, {
      version: t.version,
      request_id: newRequestId(),
      note: "",
      status: "closed",
      outcome: "cancelled"
    });
    ElMessage.success("已移出关注待办，历史记录保留");
    emit("changed");
    refreshWorkState();
  } catch (e) {
    if (e !== "cancel" && e !== "close") ElMessage.error(failure(e));
  }
}
async function download() {
  if (loading.value || error.value || downloading.value) return;
  downloading.value = true;
  try {
    const { page: _page, size: _size, ...filters } = taskParams();
    const blob = await exportNegotiationTasks(filters);
    await saveDownload(
      blob,
      isWatchlist.value
        ? "议价关注待办与备注.xlsx"
        : isDeletedView.value
          ? "已删除议价记录与操作历史.xlsx"
          : "议价任务与跟进记录.xlsx"
    );
  } catch (e) {
    ElMessage.error(failure(e));
  } finally {
    downloading.value = false;
  }
}
</script>

<template>
  <div class="collaboration-workspace">
    <div v-if="!embedded" class="scope-toolbar">
      <SegmentedControl
        v-model="warehouse"
        :options="
          mode === 'discover'
            ? warehouses
            : [{ label: '全部仓库', value: '' }, ...warehouses]
        "
        aria-label="议价仓库"
      />
      <span class="scope-label"
        >{{
          context?.scope_label ||
          (error ? "采购身份未读取，请重新读取" : "正在核对采购身份")
        }}<template v-if="context"> · {{ context.actor.name }}</template></span
      >
      <el-select
        v-if="context?.admin"
        v-show="!compact || filtersExpanded || readonly || mode !== 'discover'"
        v-model="preview"
        clearable
        placeholder="管理员只读预览人员视角"
        aria-label="预览采购视角"
        @change="switchPerson"
      >
        <el-option
          v-for="p in context.people"
          :key="p.id"
          :label="p.name"
          :value="p.id"
        />
      </el-select>
    </div>
    <el-alert
      v-if="readonly"
      :closable="false"
      type="info"
      title="只读预览：可查看公共选品与本人任务，不能发起、保存跟进或生成AI。"
    />
    <el-alert v-if="error" :closable="false" type="error" :title="error"
      ><el-button class="studio-ghost negotiation-action" @click="load"
        >重新读取</el-button
      ></el-alert
    >

    <el-alert
      v-if="mode === 'discover' && attentionError"
      :closable="false"
      type="warning"
      :title="attentionError"
    />
    <SectionCard v-if="mode === 'discover'" flush>
      <div v-if="compact" class="action-row compact-discovery-head">
        <div class="discovery-field">
          <span class="discovery-field-label">选品视角</span>
          <SegmentedControl
            v-model="discoveryMode"
            :options="[
              { label: '商品选品', value: 'products' },
              { label: '供应商选品', value: 'suppliers' }
            ]"
            aria-label="选品视角"
            @update:model-value="changeDiscoveryMode"
          />
        </div>
        <el-button
          class="studio-ghost negotiation-action"
          :aria-expanded="filtersExpanded"
          @click="filtersExpanded = !filtersExpanded"
          >{{ filtersExpanded ? "收起筛选" : "筛选 / 排序" }}</el-button
        >
        <span class="compact-query-summary"
          >{{ period[0] }}—{{ period[1] }} ·
          {{
            supplierRanking
              ? "供应商排名"
              : scope === "top"
                ? "采购量Top候选"
                : "全部商品"
          }}</span
        >
      </div>
      <div
        v-show="!compact || filtersExpanded"
        class="filter-row discovery-path"
      >
        <div v-if="!compact" class="discovery-field discovery-view-field">
          <span class="discovery-field-label">选品视角</span>
          <SegmentedControl
            v-model="discoveryMode"
            :options="[
              { label: '商品选品', value: 'products' },
              { label: '供应商选品', value: 'suppliers' }
            ]"
            aria-label="选品视角"
            @update:model-value="changeDiscoveryMode"
          />
        </div>
        <div class="discovery-field discovery-period-field">
          <label class="discovery-field-label" :for="`${filterId}-start`"
            >采购日期</label
          >
          <el-date-picker
            :id="[`${filterId}-start`, `${filterId}-end`]"
            v-model="period"
            type="daterange"
            value-format="YYYY-MM-DD"
            start-placeholder="开始日期"
            end-placeholder="结束日期"
            aria-label="采购统计日期"
            :shortcuts="purchaseDateShortcuts"
          />
        </div>
        <div class="discovery-field discovery-keyword-field">
          <label class="discovery-field-label" :for="`${filterId}-keyword`"
            >关键词</label
          >
          <el-input
            :id="`${filterId}-keyword`"
            v-model="keyword"
            clearable
            :placeholder="
              supplierRanking ? '供应商名称、编码或SKU' : 'SKU、品名或供应商'
            "
            :aria-label="supplierRanking ? '查找供应商' : '查找议价商品'"
            @keyup.enter="search"
          />
        </div>
        <div
          v-if="discoveryMode === 'products'"
          class="discovery-field discovery-select-field"
        >
          <label class="discovery-field-label" :for="`${filterId}-scope`"
            >商品范围</label
          >
          <el-select
            :id="`${filterId}-scope`"
            v-model="scope"
            aria-label="候选范围"
            @change="search"
            ><el-option label="采购量Top候选" value="top" /><el-option
              label="全部商品"
              value="all"
          /></el-select>
        </div>
        <div
          v-if="discoveryMode === 'products'"
          class="discovery-field discovery-select-field"
        >
          <label class="discovery-field-label" :for="`${filterId}-signal`"
            >量价筛选</label
          >
          <el-select
            :id="`${filterId}-signal`"
            v-model="signal"
            :empty-values="[null, undefined]"
            aria-label="量价信号"
            @change="search"
            ><el-option label="全部量价变化" value="" /><el-option
              label="最近一单采购量增长"
              value="up" /><el-option
              label="持续单量增长"
              value="continuous_up" /><el-option
              label="历史有过降价"
              value="drop" /><el-option
              label="可比价格上涨"
              value="rise" /><el-option label="单价超过15元" value="high_price"
          /></el-select>
        </div>
        <div
          v-if="supplierRanking"
          class="discovery-field discovery-currency-field"
        >
          <label class="discovery-field-label" :for="`${filterId}-currency`"
            >供应商币种</label
          >
          <el-select
            :id="`${filterId}-currency`"
            v-model="supplierCurrency"
            clearable
            aria-label="供应商排名币种"
            placeholder="全部币种（金额分币种排序）"
            @change="search"
          >
            <el-option
              v-for="code in supplierCurrencies"
              :key="code"
              :value="code"
              :label="code"
            />
          </el-select>
        </div>
        <el-button class="studio-primary" :loading="loading" @click="search"
          >查询</el-button
        >
      </div>
      <p v-show="!compact || filtersExpanded" class="discovery-query-help">
        <template v-if="!supplierRanking && scope === 'top'"
          >Top候选先看采购量靠前的商品，可切换全部商品。</template
        >
        采购日期和关键词填写后点查询，下拉选项切换后自动更新。
      </p>
      <div class="action-row discovery-display">
        <div
          v-if="supplierRanking"
          class="discovery-field discovery-sort-field"
        >
          <label
            class="discovery-field-label"
            :for="`${filterId}-supplier-sort`"
            >供应商排序</label
          >
          <el-select
            :id="`${filterId}-supplier-sort`"
            v-model="supplierSort"
            aria-label="供应商排序"
            @change="search"
          >
            <el-option label="采购金额最多（同币种）" value="amount" />
            <el-option label="采购数量最多" value="quantity" />
            <el-option label="采购单数最多" value="orders" />
          </el-select>
        </div>
        <div
          v-else
          v-show="!compact || filtersExpanded"
          class="discovery-field discovery-sort-field"
        >
          <label class="discovery-field-label" :for="`${filterId}-sort`"
            >结果排序</label
          >
          <el-select
            :id="`${filterId}-sort`"
            v-model="sort"
            aria-label="选品排序"
            @change="search"
          >
            <el-option label="采购量优先" value="quantity" /><el-option
              label="采购金额优先（同币种比较）"
              value="amount"
            /><el-option label="最近一单采购增量优先" value="delta" />
          </el-select>
        </div>
        <div v-if="!supplierRanking" class="discovery-field">
          <span class="discovery-field-label">展示方式</span>
          <SegmentedControl
            v-model="discoveryView"
            :options="[
              { label: '列表', value: 'list' },
              { label: '排名图', value: 'ranking' }
            ]"
            aria-label="选品展示方式"
          />
        </div>
        <div v-if="!supplierRanking" class="discovery-field">
          <span class="discovery-field-label">量价查看方式</span>
          <SegmentedControl
            v-model="trendGrain"
            :options="trendGrains"
            aria-label="统一量价周期"
          />
        </div>
        <el-popover trigger="click" width="min(480px, calc(100vw - 40px))">
          <template #reference
            ><el-button class="studio-ghost negotiation-action"
              >口径说明</el-button
            ></template
          >
          <p v-if="supplierRanking">
            按当前日期和仓库内全部有效采购记录统计，不受商品Top限制；金额不跨币种混排。数量为不同商品采购单位累计，不能直接当作同规格件数。点击供应商查看其实际供货商品。
          </p>
          <p v-else>
            <strong v-if="signal === 'high_price'"
              >最近成交单价＞15元（CNY）；当前范围：{{
                scope === "top" ? "采购量Top候选" : "全部商品"
              }}，可自行切换。</strong
            >
            <strong v-if="signal === 'continuous_up'"
              >最近至少三张采购单的采购量连续增加；同一采购单拆行合并计算。</strong
            >
            数量与金额：{{ "全部供方" }}；单价：{{
              "当前供方"
            }}同税费记录按量加权，缺价留空。各商品可单独切换周期，规格需核对。
          </p>
        </el-popover>
        <div
          v-if="canParticipate && !supplierRanking && discoveryView === 'list'"
          class="selection-action"
        >
          <span>{{
            selectedCount ? `已选 ${selectedCount} 项` : "勾选后启用"
          }}</span>
          <el-button
            v-if="selectedCount"
            class="studio-ghost negotiation-action"
            @click="clearSelection"
            >清空</el-button
          >
          <el-button
            class="studio-ghost negotiation-action"
            :disabled="
              !selectedCount ||
              loading ||
              readonly ||
              !collaborationReady ||
              Object.values(marking).some(Boolean)
            "
            @click="markAttention(selectedProducts)"
            >批量加入待办{{
              selectedCount ? `（${selectedCount}）` : ""
            }}</el-button
          >
          <el-button
            class="studio-primary"
            :disabled="
              !selectedCount || loading || readonly || !collaborationReady
            "
            @click="openStart()"
            >批量发起议价{{
              selectedCount ? `（${selectedCount}）` : ""
            }}</el-button
          >
        </div>
      </div>
      <p
        v-if="signal === 'continuous_up' && !supplierRanking"
        class="trend-basis"
      >
        持续增长：最近至少三张采购单采购量连续增加，同单拆行合并计算。
      </p>
      <div
        ref="resultRegion"
        v-loading="loading"
        class="table-region"
        :inert="loading || !!error || undefined"
      >
        <el-table
          v-if="supplierRanking"
          :data="supplierRows"
          border
          class="studio-table selection-table"
        >
          <el-table-column label="供应商" min-width="280"
            ><template #default="{ row }"
              ><strong>{{ row.name }}</strong>
              <div class="muted">
                编码 {{ row.supplier_id ?? "待核对" }} · {{ row.currency }}
              </div></template
            ></el-table-column
          >
          <el-table-column
            label="采购数量（采购单位）"
            min-width="170"
            align="right"
            ><template #default="{ row }">{{
              n(row.quantity)
            }}</template></el-table-column
          >
          <el-table-column label="采购金额" min-width="170" align="right"
            ><template #default="{ row }"
              ><strong>{{ n(row.amount) }} {{ row.currency }}</strong>
              <div v-if="row.amount == null" class="muted">
                部分明细缺金额
              </div></template
            ></el-table-column
          >
          <el-table-column
            prop="sku_count"
            label="供货商品数"
            width="115"
            align="right"
          />
          <el-table-column
            prop="order_count"
            label="采购单数"
            width="105"
            align="right"
          />
          <el-table-column label="操作" width="180"
            ><template #default="{ row }"
              ><el-button
                class="studio-primary"
                :disabled="!row.supplier_id"
                @click="openSupplier(row)"
                >查看供货商品</el-button
              ></template
            ></el-table-column
          >
          <template #empty
            ><el-empty
              :description="
                loading
                  ? '正在读取供应商采购记录…'
                  : error
                    ? '供应商数据读取失败，请重试'
                    : '当前条件没有供应商采购记录'
              "
          /></template>
        </el-table>
        <ProductRanking
          v-else-if="discoveryView === 'ranking' && !loading && !error"
          :rows="rankingRows"
          :metric="sort"
          :selected="rankingSelectedKey"
          :caption="`${warehouseName(warehouse)} · ${period[0] || ''} 至 ${period[1] || ''} · ${scope === 'top' ? '采购量Top候选' : '全部商品'} · 数据水位 ${source}`"
          @select="selectRanking"
        >
          <div
            v-loading="rankingDetailLoading"
            class="ranking-detail"
            :inert="rankingDetailLoading || undefined"
          >
            <p class="ranking-detail-title">选中商品</p>
            <el-alert
              v-if="rankingDetailError"
              :title="rankingDetailError"
              type="error"
              :closable="false"
              ><el-button class="studio-ghost" @click="retryRankingDetail"
                >重新读取商品</el-button
              ></el-alert
            >
            <template v-if="rankingProduct">
              <ProductIdentity
                :product="rankingProduct"
                link
                @open="detail?.open(rankingProduct)"
              />
              <StatusBadge
                v-if="rankingProduct.high_price"
                tone="warning"
                class="price-focus"
                >单价＞15元 · 重点关注</StatusBadge
              >
              <CandidateActions
                class="ranking-detail-actions"
                :product="rankingProduct"
                :statuses="context?.statuses"
                :actor-id="context?.actor.id"
                :can-participate="canParticipate"
                :readonly="readonly"
                :ready="collaborationReady"
                :starting="openingStart === productKey(rankingProduct)"
                :marking="marking[productKey(rankingProduct)]"
                @start="startProduct(rankingProduct)"
                @mark="markAttention([rankingProduct])"
                @task="openTask"
              />
              <PurchasePlanSummary @open="openPlans(rankingProduct)" />
              <div class="supplier-name">
                {{ rankingProduct.latest_supplier || "尚无已下单供应商" }}
              </div>
              <ProductContacts :profile="rankingProduct.product_profile" />
              <CandidateScale :product="rankingProduct" />
              <PurchaseTrendPair
                :key="rankingSelectedKey"
                :product="rankingProduct"
                :default-grain="trendGrain"
                @details="grain => detail?.open(rankingProduct, { grain })"
              />
            </template>
            <el-empty
              v-else-if="!rankingDetailLoading && !rankingDetailError"
              description="选择左侧商品，查看量价和议价操作"
            />
          </div>
        </ProductRanking>
        <div
          v-else-if="discoveryView === 'list' && discoveryCompact"
          class="compact-products"
        >
          <article
            v-for="row in products"
            :key="productKey(row)"
            class="compact-product"
          >
            <el-checkbox
              v-if="canParticipate && !readonly"
              :model-value="selectedProducts.includes(row)"
              :disabled="!row.supplier_id"
              :aria-label="`选择商品 ${row.sku}`"
              @change="
                value =>
                  (selectedProducts = value
                    ? [...selectedProducts, row]
                    : selectedProducts.filter(p => p !== row))
              "
              >选择商品</el-checkbox
            >
            <ProductIdentity :product="row" link @open="detail?.open(row)" />
            <StatusBadge v-if="row.high_price" tone="warning"
              >单价＞15元 · 重点关注</StatusBadge
            >
            <div class="supplier-name">
              {{ row.latest_supplier || "尚无已下单供应商" }}
            </div>
            <details class="compact-contacts">
              <summary>负责人 / 开发人信息</summary>
              <ProductContacts :profile="row.product_profile" />
            </details>
            <CandidateScale :product="row" />
            <PurchaseTrendPair
              :key="JSON.stringify([row.sku, row.currency, period])"
              :product="row"
              :default-grain="trendGrain"
              @details="grain => detail?.open(row, { grain })"
            />
            <CandidateActions
              :product="row"
              :statuses="context?.statuses"
              :actor-id="context?.actor.id"
              :can-participate="canParticipate"
              :readonly="readonly"
              :ready="collaborationReady"
              :starting="openingStart === productKey(row)"
              :marking="marking[productKey(row)]"
              @start="startProduct(row)"
              @mark="markAttention([row])"
              @task="openTask"
            />
            <PurchasePlanSummary @open="openPlans(row)" />
          </article>
          <el-empty
            v-if="!products.length"
            :description="
              loading
                ? '正在读取采购量价…'
                : error
                  ? '本次读取失败，请使用上方重新读取'
                  : '当前仓库、日期与筛选未匹配商品，可扩大范围或调整日期'
            "
            ><el-button
              v-if="!loading && !error"
              class="studio-ghost negotiation-action"
              @click="broadenSearch"
              >清空关键词，查看全部商品</el-button
            ></el-empty
          >
        </div>
        <el-table
          v-else-if="discoveryView === 'list'"
          ref="productTable"
          :data="products"
          :row-key="(row: Candidate) => JSON.stringify([row.sku, row.currency])"
          border
          class="studio-table selection-table"
          @selection-change="selectedProducts = $event"
        >
          <el-table-column
            v-if="canParticipate && !readonly"
            type="selection"
            width="42"
            :selectable="(row: Candidate) => !!row.supplier_id"
          />
          <el-table-column :label="'商品 / 当前供应商'" width="300"
            ><template #default="{ row }"
              ><ProductIdentity :product="row" link @open="detail?.open(row)" />
              <StatusBadge
                v-if="row.high_price"
                tone="warning"
                class="price-focus"
              >
                单价＞15元 · 重点关注
              </StatusBadge>
              <div class="supplier-name">
                {{ row.latest_supplier || "尚无已下单供应商" }}
              </div>
              <ProductContacts :profile="row.product_profile" />
              <CandidateActions
                v-if="discoveryCompact"
                class="inline-candidate-actions"
                :product="row"
                :statuses="context?.statuses"
                :actor-id="context?.actor.id"
                :can-participate="canParticipate"
                :readonly="readonly"
                :ready="collaborationReady"
                :starting="openingStart === productKey(row)"
                :marking="marking[productKey(row)]"
                @start="startProduct(row)"
                @mark="markAttention([row])"
                @task="openTask"
              />
              <PurchasePlanSummary
                v-if="discoveryCompact"
                class="inline-plan-action"
                @open="openPlans(row)"
              /> </template
          ></el-table-column>
          <el-table-column label="采购量与单价变化" min-width="360"
            ><template #default="{ row }"
              ><PurchaseTrendPair
                :key="JSON.stringify([row.sku, row.currency, period])"
                :product="row"
                :default-grain="trendGrain"
                @details="grain => detail?.open(row, { grain })" /></template
          ></el-table-column>
          <el-table-column label="采购规模 / 近价" width="195" align="right"
            ><template #default="{ row }"
              ><CandidateScale :product="row" /></template
          ></el-table-column>
          <el-table-column
            v-if="!discoveryCompact"
            label="议价进度 / 计划 / 操作"
            width="180"
            fixed="right"
            ><template #default="{ row }"
              ><CandidateActions
                :product="row"
                :statuses="context?.statuses"
                :actor-id="context?.actor.id"
                :can-participate="canParticipate"
                :readonly="readonly"
                :ready="collaborationReady"
                :starting="openingStart === productKey(row)"
                :marking="marking[productKey(row)]"
                @start="startProduct(row)"
                @mark="markAttention([row])"
                @task="openTask"
              />
              <PurchasePlanSummary
                class="inline-plan-action"
                @open="openPlans(row)"
              /> </template
          ></el-table-column>
          <template #empty
            ><el-empty
              :description="
                loading
                  ? '正在读取商品采购量价…'
                  : error
                    ? '本次采购数据读取失败，尚不能判断是否有商品，请使用上方重新读取'
                    : '当前仓库、日期和筛选未匹配商品；不表示该商品从未采购，可扩大范围或调整日期'
              "
              ><el-button
                v-if="!loading && !error"
                class="studio-ghost negotiation-action"
                @click="broadenSearch"
                >清空关键词，查看全部商品</el-button
              ></el-empty
            ></template
          >
        </el-table>
        <div v-else class="ranking-loading" role="status">
          {{
            loading ? "正在读取整体商品排名…" : "排名暂未读取成功，请重新查询"
          }}
        </div>
      </div>
      <div class="list-footer">
        <span v-if="loading">正在读取采购量价与议价进度…</span>
        <span v-else-if="error"
          >本次查询未成功，不能确认符合条件的数量；请重新读取</span
        >
        <span v-else
          >符合条件 {{ total }}
          {{ supplierRanking ? "组供应商 / 币种" : "项商品" }} · 采购同步
          {{ source }}</span
        ><el-pagination
          v-if="supplierRanking || discoveryView === 'list'"
          v-model:current-page="page"
          :disabled="loading"
          :page-size="30"
          :total="total"
          layout="prev, pager, next"
          @current-change="turnDiscoveryPage"
        />
      </div>
    </SectionCard>

    <SectionCard
      v-else
      :variant="embedded ? 'plain' : 'default'"
      :title="
        isWatchlist
          ? '我的关注商品'
          : isDeletedView
            ? '已删除议价记录'
            : taskView === 'team'
              ? '团队议价'
              : '我的议价'
      "
      :subtitle="
        isWatchlist
          ? '仅本人可见的兴趣标记与备注；跨仓库保存，不受月份或Top名单限制'
          : isDeletedView
            ? '仅负责人和管理员可见；恢复为已结束的历史记录，不自动重启议价'
            : taskView === 'team'
              ? '查看权限内团队已发起的议价与进展；个人关注待办不在此展示'
              : '本人发起的议价、沟通与报价长期保存，数据刷新不清空任务'
      "
      flush
    >
      <template v-if="isWatchlist" #extra>
        <el-button
          class="studio-ghost negotiation-action"
          :loading="downloading"
          :disabled="loading || !!error"
          @click="download"
          >{{
            warehouse || keyword ? "下载筛选待办" : "下载全部待办"
          }}</el-button
        >
      </template>
      <div v-if="isWatchlist" class="filter-row">
        <SegmentedControl
          v-model="warehouse"
          :options="attentionWarehouses"
          aria-label="关注待办仓库"
        />
      </div>
      <div v-if="!isWatchlist" class="filter-row">
        <SegmentedControl
          v-if="manager"
          v-model="taskView"
          :options="taskViewOptions"
          aria-label="任务查看范围"
          @update:model-value="changeTaskView"
        />
        <SegmentedControl
          v-if="!isWatchlist && !isDeletedView"
          v-model="status"
          :options="stateOptions"
          aria-label="议价任务状态"
          @update:model-value="search"
        /><el-button
          class="studio-ghost negotiation-action"
          :loading="downloading"
          :disabled="loading || !!error"
          @click="download"
          >{{
            isDeletedView ? "下载已删除记录" : "下载筛选任务与跟进"
          }}</el-button
        >
      </div>
      <div class="filter-row task-filters">
        <el-input
          v-model="keyword"
          clearable
          placeholder="SKU、商品、供应商或选品原因"
          aria-label="查找议价任务"
          @keyup.enter="search"
        /><el-select
          v-if="manager && !isWatchlist && taskView !== 'mine'"
          v-model="assignee"
          clearable
          placeholder="全部负责人"
          aria-label="任务采购成员"
          @change="search"
          ><el-option-group
            :label="`采购成员（${context?.people.length || 0}人）`"
          >
            <el-option
              v-for="p in context?.people"
              :key="p.id"
              :label="p.name"
              :value="p.id"
            />
          </el-option-group>
          <el-option-group v-if="administratorOptions.length" label="管理员">
            <el-option
              v-for="p in administratorOptions"
              :key="p.id"
              :label="p.name"
              :value="p.id"
            /> </el-option-group></el-select
        ><el-checkbox
          v-if="!isWatchlist && !isDeletedView"
          v-model="helpOnly"
          @change="search"
          >需要协助</el-checkbox
        ><el-button class="studio-primary" :loading="loading" @click="search">{{
          isWatchlist ? "查询待办" : "查询任务"
        }}</el-button>
      </div>
      <div class="action-row">
        <span v-if="loading">正在读取已保存的清单…</span>
        <span v-else-if="error"
          >清单暂未读取成功，数量未知；已保存记录保留</span
        >
        <span v-else-if="isWatchlist"
          >当前筛选 {{ total }} 项 · 全仓关注
          {{ taskData.attention_count ?? "—" }} 项 · 到期复看
          {{ counts.attention_due || 0 }}</span
        >
        <span v-else-if="isDeletedView"
          >已删除 {{ total }} 项 · 不计入日常任务和在手统计</span
        >
        <span v-else
          >到期跟进 {{ counts.due || 0 }} · 需要协助
          {{ counts.help || 0 }}</span
        >
        <span
          v-if="manager && !isWatchlist && taskView === 'team'"
          class="workloads"
          >采购在手：{{
            taskData.workload.map(p => `${p.name} ${p.open}`).join(" · ")
          }}</span
        >
        <span
          v-if="
            manager &&
            !isWatchlist &&
            taskView === 'team' &&
            taskData.admin_workload?.length
          "
          class="workloads"
        >
          管理员在手：{{
            taskData.admin_workload.map(p => `${p.name} ${p.open}`).join(" · ")
          }}
        </span>
      </div>
      <div
        v-loading="loading"
        class="table-region"
        :inert="loading || !!error || undefined"
      >
        <el-table
          :data="taskData.items"
          row-key="id"
          border
          class="studio-table"
        >
          <el-table-column
            :label="isWatchlist ? '商品 / 仓库 / 供应商' : '商品 / 供应商'"
            min-width="280"
            ><template #default="{ row }"
              ><ProductIdentity :product="row.snapshot" />
              <div v-if="isWatchlist" class="muted">
                所属仓库：<strong>{{ warehouseName(row.group_key) }}</strong>
              </div>
              <div class="supplier-name">
                {{ row.snapshot.latest_supplier }}
              </div>
              <ProductContacts
                :profile="row.product_profile"
                selection-period
              />
              <div v-if="compact" class="row-actions compact-task-actions">
                <span>{{ taskStatus(row) }} · {{ row.assignee_name }}</span
                ><el-button
                  class="studio-ghost negotiation-action"
                  @click="openTask(row)"
                  >{{
                    row.deleted
                      ? "查看已删除"
                      : row.status === "unassigned"
                        ? "查看 / 备注"
                        : readonly || row.status === "closed"
                          ? "查看记录"
                          : "查看 / 跟进"
                  }}</el-button
                ><el-button
                  v-if="
                    canParticipate &&
                    row.status === 'unassigned' &&
                    !row.active_negotiation
                  "
                  class="studio-primary"
                  :disabled="readonly"
                  @click="openStart(undefined, row)"
                  >发起议价</el-button
                ><span
                  v-if="row.active_negotiation && row.status === 'unassigned'"
                  >{{ row.active_negotiation.assignee_name }}正在议价</span
                ><el-button
                  v-if="canParticipate && row.status === 'unassigned'"
                  class="studio-ghost negotiation-action"
                  :disabled="readonly"
                  @click="withdraw(row)"
                  >移出待办</el-button
                >
                <el-button
                  v-if="manager && !readonly && !isWatchlist"
                  :class="
                    row.deleted
                      ? 'studio-ghost negotiation-action'
                      : 'studio-danger negotiation-action'
                  "
                  :disabled="saving"
                  @click="changeRecord(row, !!row.deleted)"
                  >{{ row.deleted ? "恢复记录" : "删除记录" }}</el-button
                >
              </div></template
            ></el-table-column
          >
          <el-table-column
            :label="isWatchlist ? '关注原因 / 备注' : '选品原因 / 目标'"
            min-width="280"
            ><template #default="{ row }"
              ><div>{{ row.reason }}</div>
              <div
                v-if="row.latest_note"
                class="latest-note"
                :title="row.latest_note"
              >
                最近：{{ row.latest_note }}
              </div>
              <div v-if="row.goal" class="muted">目标：{{ row.goal }}</div>
              <div v-if="row.deletion" class="muted">
                删除：{{ row.deletion.by }} ·
                {{ row.deletion.at.slice(0, 16).replace("T", " ")
                }}<br />原因：{{ row.deletion.reason }}
              </div>
              <div class="muted">
                选品时：{{ n(row.snapshot.latest_price) }} {{ row.currency }} ·
                {{ n(row.snapshot.quantity) }}采购单位
              </div></template
            ></el-table-column
          >
          <el-table-column
            :label="isWatchlist ? '关注人 / 议价状态' : '采购 / 进展'"
            width="165"
            ><template #default="{ row }"
              ><strong>{{
                isWatchlist ? row.manager_name : row.assignee_name
              }}</strong>
              <div>
                {{
                  row.active_negotiation && row.status === "unassigned"
                    ? `${row.active_negotiation.assignee_name}正在议价`
                    : taskStatus(row)
                }}<span v-if="row.priority === 'high'"> · 优先</span>
              </div>
              <div v-if="row.needs_help" class="help-text">需要协助</div>
              <div v-if="row.outcome">
                {{ context?.outcomes[row.outcome] }}
              </div></template
            ></el-table-column
          >
          <el-table-column
            :label="isWatchlist ? '下次复看 / 最近更新' : '下次跟进 / 最近更新'"
            width="190"
            ><template #default="{ row }"
              ><div>{{ row.follow_date || "尚未约定" }}</div>
              <div class="muted">{{ lastFollow(row) }}</div></template
            ></el-table-column
          >
          <el-table-column v-if="!compact" label="操作" width="155"
            ><template #default="{ row }"
              ><div class="row-actions">
                <el-button
                  class="studio-ghost negotiation-action"
                  @click="openTask(row)"
                  >{{
                    row.deleted
                      ? "查看已删除"
                      : row.status === "unassigned"
                        ? "查看 / 备注"
                        : readonly || row.status === "closed"
                          ? "查看记录"
                          : "查看 / 跟进"
                  }}</el-button
                ><el-button
                  v-if="
                    canParticipate &&
                    row.status === 'unassigned' &&
                    !row.active_negotiation
                  "
                  class="studio-primary"
                  :disabled="readonly"
                  @click="openStart(undefined, row)"
                  >发起议价</el-button
                >
                <el-button
                  v-else-if="
                    row.status === 'unassigned' &&
                    row.active_negotiation?.can_view
                  "
                  class="studio-ghost negotiation-action"
                  @click="openTask(row.active_negotiation)"
                  >查看正在议价</el-button
                >
                <el-button
                  v-if="canParticipate && row.status === 'unassigned'"
                  class="studio-ghost negotiation-action"
                  :disabled="readonly"
                  @click="withdraw(row)"
                  >移出待办</el-button
                >
                <el-button
                  v-if="manager && !readonly && !isWatchlist"
                  :class="
                    row.deleted
                      ? 'studio-ghost negotiation-action'
                      : 'studio-danger negotiation-action'
                  "
                  :disabled="saving"
                  @click="changeRecord(row, !!row.deleted)"
                  >{{ row.deleted ? "恢复记录" : "删除记录" }}</el-button
                >
              </div></template
            ></el-table-column
          >
          <template #empty
            ><el-empty
              :description="
                loading
                  ? '正在读取已保存的商品…'
                  : error
                    ? '未能读取本次清单，请重新读取；已保存内容不会清空'
                    : isWatchlist
                      ? taskData.attention_count
                        ? `当前筛选没有关注商品；全仓仍有${taskData.attention_count}项，可切换全部仓库或清空搜索`
                        : '还没有关注商品，回到量价选品点击加入待办即可，下次可继续查看'
                      : isDeletedView
                        ? '没有符合当前筛选的已删除记录'
                        : manager && taskView === 'team'
                          ? '还没有符合条件的议价任务，采购可在量价选品自行发起'
                          : '当前仓库、状态或关键词下没有本人可见议价记录；可清空筛选，或到量价选品发起'
              "
              ><template v-if="!loading && !error"
                ><el-button
                  class="studio-ghost negotiation-action"
                  @click="broadenSearch"
                  >清空筛选，查看全部仓库</el-button
                ><el-button class="studio-primary" @click="goDiscovery"
                  >去量价选品</el-button
                ></template
              ></el-empty
            ></template
          >
        </el-table>
      </div>
      <div class="list-footer">
        <span>{{
          loading
            ? "正在读取清单…"
            : error
              ? "清单暂未读取成功"
              : isWatchlist
                ? `筛选结果 ${total} 项 · 关注与议价进度沿用已保存记录`
                : `${total} 项 · 报价与实际采购成交分开记录`
        }}</span
        ><el-pagination
          v-model:current-page="page"
          :page-size="30"
          :total="total"
          layout="prev, pager, next"
          :disabled="loading || !!error"
          @current-change="load"
        />
      </div>
    </SectionCard>

    <el-dialog
      v-model="planOpen"
      title="销量与采购计划"
      class="studio-dialog procurement-plans-dialog"
      width="min(1100px, calc(100vw - 32px))"
      append-to-body
      destroy-on-close
      :close-on-click-modal="false"
      @closed="closePlanDetail"
    >
      <ProductIdentity v-if="planProduct" :product="planProduct" />
      <PlanSalesTrend
        v-if="planOpen && planProduct"
        :sku="planProduct.sku"
        :group="planContext.group"
        :preview-user-id="preview"
      />
      <div class="plan-detail-meta">
        <span>{{ warehouseName(planContext.group) }} · 全部已同步历史计划</span>
        <span v-if="planDetail"
          >计划同步 {{ planDetail.synced_at
          }}{{ planDetail.stale ? "（超过90分钟）" : "" }}</span
        >
        <el-popover width="340" trigger="click">
          <p>
            同仓直采计划及采购单明确关联的计划，不受选品日期限制；含已完成、已作废记录，作废不计入有效计划。
          </p>
          <p>
            状态为领星当前状态，不自动归给历史供应商。套装计划标明原商品及关联单，原计划量不换算为配件数量，也不是剩余待买量；已完成不等同于已到货。
          </p>
          <template #reference
            ><el-button class="studio-ghost">计划口径</el-button></template
          >
        </el-popover>
      </div>
      <el-alert
        v-if="planDetailError"
        :title="planDetailError"
        type="error"
        :closable="false"
      />
      <div
        v-loading="planDetailLoading"
        :inert="planDetailLoading || undefined"
      >
        <div v-if="viewportWidth < 1000" class="plan-mobile-records">
          <article
            v-for="row in visiblePlan?.records || []"
            :key="row.plan_sn"
            class="plan-mobile-record"
          >
            <div class="plan-mobile-heading">
              <strong>{{ row.plan_sn }}</strong
              ><span :class="{ 'plan-pending': [2, 3].includes(row.status) }">{{
                row.status_text
              }}</span>
            </div>
            <ProductIdentity
              :product="planRecordProduct(row)"
              :copyable="false"
            />
            <div>
              原计划量：<strong>{{ n(row.quantity) }}</strong
              >（{{
                row.match_kind === "purchase_order"
                  ? "原计划商品量"
                  : "采购单位以计划为准"
              }}）
            </div>
            <div>
              {{ row.created_at || "创建时间未提供" }} ·
              {{ row.creator || "创建人未提供" }}
            </div>
            <div v-if="row.outside_window" class="muted">区间外当前未完成</div>
            <div v-if="![2, 3, -2, -3].includes(row.status)" class="muted">
              状态码 {{ row.status ?? "缺失" }}
            </div>
            <div>计划供应商：{{ row.supplier || "未指定" }}</div>
            <div class="muted">
              {{
                row.match_kind === "purchase_order"
                  ? `采购单关联：${row.associated_orders?.join("、") || "未提供"}${row.associated_order_count > 3 ? `等${row.associated_order_count}单` : ""}`
                  : "同SKU直采计划"
              }}
            </div>
          </article>
          <el-empty
            v-if="!visiblePlan?.records?.length"
            :description="
              planDetailLoading
                ? '正在读取采购计划…'
                : planDetailError
                  ? '采购计划未读取成功，请重试'
                  : '已同步历史中暂无该仓的直采或明确关联计划'
            "
          />
        </div>
        <el-table
          v-else
          :data="visiblePlan?.records || []"
          border
          class="studio-table"
        >
          <el-table-column label="计划编号 / 状态" min-width="150"
            ><template #default="{ row }"
              ><strong>{{ row.plan_sn }}</strong>
              <div>{{ row.status_text }}</div>
              <div v-if="![2, 3, -2, -3].includes(row.status)" class="muted">
                状态码 {{ row.status ?? "缺失" }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="计划商品 / 关联依据" min-width="290">
            <template #default="{ row }">
              <ProductIdentity
                :product="planRecordProduct(row)"
                :copyable="false"
              />
              <div v-if="row.match_kind === 'purchase_order'" class="muted">
                采购单关联：{{ row.associated_orders?.join("、") }}
                <span v-if="row.associated_order_count > 3"
                  >等{{ row.associated_order_count }}单</span
                >
              </div>
              <div v-else class="muted">同SKU直采计划</div>
            </template>
          </el-table-column>
          <el-table-column label="原计划量" min-width="110" align="right"
            ><template #default="{ row }"
              >{{ n(row.quantity) }}
              <div v-if="row.match_kind === 'purchase_order'" class="muted">
                原计划商品量
              </div>
            </template></el-table-column
          >
          <el-table-column label="创建时间 / 来源" min-width="180"
            ><template #default="{ row }"
              >{{ row.created_at || "未提供" }}
              <div>{{ row.creator || "创建人未提供" }}</div>
              <div v-if="row.outside_window" class="muted">
                区间外当前未完成
              </div></template
            ></el-table-column
          >
          <el-table-column label="计划指定供应商" min-width="170"
            ><template #default="{ row }">{{
              row.supplier || "未指定供应商"
            }}</template></el-table-column
          >
          <template #empty
            ><el-empty
              :description="
                planDetailLoading
                  ? '正在读取采购计划…'
                  : planDetailError
                    ? '采购计划未读取成功，请重试'
                    : '已同步历史中暂无该仓的直采或明确关联计划；不代表未来无采购需求'
              "
          /></template>
        </el-table>
      </div>
      <div class="list-footer">
        <span
          >共 {{ visiblePlan?.total ?? "—" }}条（有效
          {{ visiblePlan?.valid_total ?? "—" }}条 / 作废
          {{ visiblePlan?.void_count ?? "—" }}条）
          <span v-if="visiblePlan?.associated_count"
            >· 含{{ visiblePlan.associated_count }}条采购单关联计划</span
          >
          · 采购单位与商品规格以原计划为准</span
        ><el-pagination
          v-model:current-page="planPage"
          :disabled="planDetailLoading || !!planDetailError"
          :page-size="20"
          :total="planTotal"
          layout="prev, pager, next"
          @current-change="loadPlanDetail"
        />
      </div>
      <template #footer
        ><el-button
          class="studio-ghost"
          :loading="planDetailLoading"
          @click="loadPlanDetail"
          >刷新计划</el-button
        ><el-button class="studio-ghost" @click="planOpen = false">{{
          supplierOpen ? "关闭，返回供货商品" : "关闭，返回选品"
        }}</el-button></template
      >
    </el-dialog>
    <el-dialog
      v-model="supplierOpen"
      :title="`供货商品 · ${selectedSupplier?.name || ''}`"
      class="studio-dialog supplier-products-dialog"
      width="min(1240px, calc(100vw - 32px))"
      :close-on-click-modal="false"
      append-to-body
      destroy-on-close
      @closed="closeSupplierProducts"
    >
      <p class="supplier-product-basis">
        {{ warehouseName(warehouse) }} · {{ period[0] }} 至 {{ period[1] }} ·
        {{
          selectedSupplier?.currency
        }}；展开商品即可看量价、加入个人待办或发起议价。背景排名和筛选保持。
      </p>
      <el-alert
        v-if="readonly"
        type="info"
        :closable="false"
        title="只读预览，不能加入个人待办、发起或保存议价。"
      />
      <el-alert
        v-if="supplierProductsError"
        type="warning"
        :closable="false"
        :title="supplierProductsError"
      >
        <el-button
          class="studio-ghost negotiation-action"
          @click="loadSupplierProducts"
          >重新读取供货商品</el-button
        >
      </el-alert>
      <div class="action-row">
        <el-select
          v-model="supplierProductsSort"
          aria-label="供货商品排序"
          @change="
            supplierProductsPage = 1;
            loadSupplierProducts();
          "
        >
          <el-option label="采购数量最多" value="quantity" /><el-option
            label="采购金额最多"
            value="amount"
          /><el-option label="最近一单采购增量优先" value="delta" />
        </el-select>
        <span>{{
          supplierProductsLoading
            ? "正在读取供货商品…"
            : supplierProductsError
              ? "最新数据暂未确认，保留已读取的商品"
              : `共 ${supplierProductsTotal} 项商品`
        }}</span>
      </div>
      <p class="trend-basis">
        通过商品行的“销量与采购计划”查看销量趋势、已同步历史及明确关联的采购计划；计划不计入该供方采购金额。
      </p>
      <div
        v-loading="supplierProductsLoading"
        class="table-region"
        :inert="supplierProductsLoading || undefined"
      >
        <el-table
          v-if="selectedSupplier"
          row-key="sku"
          :expand-row-keys="expandedSupplierKeys"
          :data="supplierProducts"
          border
          class="studio-table selection-table"
          @expand-change="
            (row: Candidate, expanded: Candidate[]) =>
              (expandedSupplierKeys = expanded.some(p => p.sku === row.sku)
                ? [row.sku]
                : [])
          "
        >
          <el-table-column type="expand" width="42">
            <template #default="{ row }">
              <div class="supplier-product-expanded">
                <p class="supplier-product-basis">
                  {{ row.sku }} · {{ selectedSupplier?.name }} ·
                  {{
                    row.currency
                  }}；数量、金额及价格均仅含该供方的采购。缺价格留空，税运条件仍需核对。
                </p>
                <PurchaseTrendPair
                  :product="row"
                  :default-grain="trendGrain"
                  @details="grain => detail?.open(row, { grain })"
                />
                <CandidateActions
                  :product="row"
                  :statuses="context?.statuses"
                  :actor-id="context?.actor.id"
                  :can-participate="canParticipate"
                  :readonly="readonly"
                  :ready="collaborationReady"
                  :starting="openingStart === productKey(row)"
                  :marking="marking[productKey(row)]"
                  @start="startProduct(row)"
                  @mark="markAttention([row])"
                  @task="openTask"
                />
              </div>
            </template>
          </el-table-column>
          <el-table-column label="供货商品" min-width="225"
            ><template #default="{ row }"
              ><ProductIdentity
                :product="row"
                link
                @open="openSupplierProduct(row)" />
              <StatusBadge
                v-if="row.high_price"
                tone="warning"
                class="price-focus"
              >
                单价＞15元 · 重点关注
              </StatusBadge>
              <ProductContacts :profile="row.product_profile" /></template
          ></el-table-column>
          <el-table-column
            label="该供方采购规模 / 近价"
            min-width="200"
            align="right"
            ><template #default="{ row }"
              ><CandidateScale :product="row" supplier-only /></template
          ></el-table-column>
          <el-table-column label="议价进度" min-width="130"
            ><template #default="{ row }"
              ><div v-for="t in row.negotiators" :key="t.id">
                {{ t.assignee_name }} · {{ context?.statuses[t.status] }}
              </div>
              <span v-if="!row.negotiators?.length">尚未发起</span></template
            ></el-table-column
          >
          <el-table-column label="操作" width="160"
            ><template #default="{ row }"
              ><el-button
                class="studio-primary"
                @click="openSupplierProduct(row)"
                >{{
                  expandedSupplierKeys.includes(row.sku)
                    ? "收起量价"
                    : "展开量价与操作"
                }}</el-button
              ><PurchasePlanSummary
                class="inline-plan-action"
                @open="openPlans(row)" /></template
          ></el-table-column>
          <template #empty
            ><el-empty
              :description="
                supplierProductsLoading
                  ? '正在读取该供应商的供货商品…'
                  : '当前日期内没有该供应商的有效供货商品'
              "
          /></template>
        </el-table>
      </div>
      <div class="list-footer">
        <span
          >仅当前所选供应商；金额
          {{ selectedSupplier?.currency }}，数量为采购单位。</span
        >
        <el-pagination
          v-model:current-page="supplierProductsPage"
          :disabled="supplierProductsLoading"
          :page-size="20"
          :total="supplierProductsTotal"
          layout="prev, pager, next"
          @current-change="loadSupplierProducts"
        />
      </div>
      <template #footer
        ><el-button
          class="studio-ghost negotiation-action"
          @click="supplierOpen = false"
          >关闭，返回供应商排名</el-button
        ></template
      >
    </el-dialog>

    <ProductDrawer ref="detail" :params="params" :group="warehouse" />
    <el-drawer
      v-model="startOpen"
      title="发起议价"
      class="studio-drawer"
      size="min(520px, calc(100vw - 24px))"
      append-to-body
      :close-on-click-modal="!saving"
    >
      <div class="assignment-products">
        <p>
          <strong>本次负责人：{{ context?.actor.name }}（本人）</strong>
        </p>
        <p class="muted">
          发起后，同事会在公共选品页看到你正在跟进，避免重复联系供应商。
        </p>
        <div
          v-for="p in startProducts"
          :key="JSON.stringify([p.sku, p.currency])"
        >
          <ProductIdentity :product="p" />
          <p>{{ p.latest_supplier }}</p>
        </div>
        <div v-for="t in startTasks" :key="t.id">
          <ProductIdentity :product="t.snapshot" />
          <p>
            {{ warehouseName(t.group_key) }} · {{ t.snapshot.latest_supplier }}
          </p>
          <p>关注原因：{{ t.reason }}</p>
          <p class="muted">沿用已保存的备注和选品依据。</p>
        </div>
      </div>
      <SmartScript
        v-for="p in startItems"
        :key="`script:${scriptKey(p)}`"
        :context="scriptContext(p, startTasks[0]?.group_key || warehouse)"
        :readonly="readonly"
        @draft="startScripts[scriptKey(p)] = $event"
        @busy="scriptBusy[scriptKey(p)] = $event"
      />
      <SupplierQuotePanel
        v-for="p in startItems"
        :key="productKey(p)"
        :product="p"
        :reference="quoteFor(p)"
        :loading="quoteLoading"
        :error="quoteError"
        :preparation="preparationForm"
        @refresh="loadQuoteReferences(startItems)"
      >
        <template #preparation>
          <el-form
            v-if="startItems.length === 1"
            label-position="top"
            class="inquiry-preparation-form"
          >
            <div class="form-pair">
              <el-form-item label="本次拟询价数量（可选）"
                ><el-input-number
                  v-model="preparationForm.inquiry_quantity"
                  :min="1"
                  :max="1000000000000"
                  :precision="0"
                  :controls="false"
                  aria-label="本次拟询价数量"
              /></el-form-item>
              <el-form-item
                :label="`拟争取目标价（${startItems[0]?.currency}，可选）`"
                ><PriceInput
                  v-model="preparationForm.target_price"
                  :min="0.000001"
                  :max="1000000000"
                  aria-label="拟争取目标价"
              /></el-form-item>
            </div>
            <p class="muted">
              由采购本人拟定，不是下单承诺或已获得的供方报价。留空也可发起。
            </p>
          </el-form>
        </template>
      </SupplierQuotePanel>
      <el-collapse v-if="!startTasks.length"
        ><el-collapse-item title="补充原因、目标与跟进提醒（可选）">
          <el-form label-position="top">
            <el-form-item label="为什么值得议价（可选）"
              ><el-input
                v-model="startForm.reason"
                type="textarea"
                :rows="3"
                maxlength="1000"
                show-word-limit
            /></el-form-item>
            <el-form-item label="议价目标（可选）"
              ><el-input
                v-model="startForm.goal"
                type="textarea"
                :rows="2"
                maxlength="1000"
                placeholder="例如尝试12.00元，或争取累计采购阶梯价"
            /></el-form-item>
            <el-form-item label="优先级"
              ><el-radio-group v-model="startForm.priority"
                ><el-radio value="normal">普通</el-radio
                ><el-radio value="high">优先处理</el-radio></el-radio-group
              ></el-form-item
            >
            <el-form-item label="下次跟进日期（可选）"
              ><el-date-picker
                v-model="startForm.follow_date"
                value-format="YYYY-MM-DD"
            /></el-form-item>
          </el-form> </el-collapse-item
      ></el-collapse>
      <template #footer
        ><el-button
          class="studio-ghost negotiation-action"
          :disabled="saving"
          @click="startOpen = false"
          >返回选品</el-button
        ><el-button
          class="studio-primary"
          :loading="saving"
          :disabled="readonly || anyScriptBusy"
          @click="saveStart"
          >确认由我发起</el-button
        ></template
      >
    </el-drawer>

    <el-drawer
      v-model="drawer"
      :title="
        selectedTask?.deleted
          ? '已删除议价记录'
          : selectedTask?.status === 'unassigned'
            ? '关注商品'
            : '议价跟进'
      "
      class="studio-drawer"
      size="min(800px, calc(100vw - 24px))"
      :close-on-click-modal="!saving"
      :close-on-press-escape="!saving"
      :show-close="!saving"
      :before-close="closeTask"
      append-to-body
    >
      <div v-loading="detailLoading" class="task-detail">
        <el-alert
          v-if="taskDetailError"
          type="error"
          :closable="false"
          :title="taskDetailError"
        >
          本次议价记录未读取成功，暂不判断记录是否已删除或权限是否变更。
          <el-button
            class="studio-ghost negotiation-action"
            @click="requestedTask && openTask(requestedTask)"
            >重新读取议价记录</el-button
          >
        </el-alert>
        <template v-if="selectedTask">
          <ProductIdentity :product="selectedTask.snapshot" />
          <el-alert
            v-if="selectedTask.deleted"
            type="warning"
            :closable="false"
            :title="`已删除 · ${selectedTask.deletion?.by || ''} · ${selectedTask.deletion?.reason || ''}`"
          />
          <p>
            {{ warehouseName(selectedTask.group_key) }} ·
            {{ selectedTask.snapshot.latest_supplier }} ·
            {{ selectedTask.assignee_name }} ·
            {{ taskStatus(selectedTask) }}
          </p>
          <SupplierQuotePanel
            :product="selectedTask.snapshot"
            :started="selectedTask.status !== 'unassigned'"
            :reference="
              quoteFor(selectedTask.snapshot) ||
              selectedTask.snapshot.negotiation_preparation?.quote_reference
            "
            :loading="quoteLoading"
            :error="quoteError"
            links-only
            @refresh="loadQuoteReferences([selectedTask.snapshot])"
          />
          <SmartScript
            v-if="!selectedTask.deleted"
            :key="`task-script:${selectedTask.id}`"
            :context="
              scriptContext(
                selectedTask.snapshot,
                selectedTask.group_key,
                selectedTask.snapshot.negotiation_preparation || {}
              )
            "
            :task="selectedTask"
            :readonly="readonly || !!selectedTask.deleted"
            :closed="['closed', 'unassigned'].includes(selectedTask.status)"
            :preview-params="previewParams()"
            @busy="taskScriptBusy = $event"
          />
          <NegotiationResultForm
            v-if="selectedTask.status !== 'unassigned'"
            ref="resultForm"
            :key="selectedTask.id"
            :task="selectedTask"
            :readonly="readonly || !!selectedTask.deleted"
            :busy="saving"
            :image-params="taskImageParams"
            @submit="saveAgreement"
          />
          <div
            v-if="selectedTask.status === 'unassigned' && canParticipate"
            class="detail-section"
          >
            <strong>我的关注备注 · 尚未发起</strong>
            <p class="muted">
              先留下关注原因，决定后由本人发起议价；保留原始量价依据。
            </p>
            <el-form v-if="!readonly" label-position="top">
              <el-form-item label="关注备注" required
                ><el-input
                  v-model="attentionNote.note"
                  type="textarea"
                  :rows="3"
                  maxlength="2000"
                  show-word-limit
                  placeholder="例如等下一批采购量确认后再联系该供应商，关注历史降价空间"
              /></el-form-item>
              <div class="form-pair">
                <el-form-item label="关注优先级"
                  ><el-select v-model="attentionNote.priority"
                    ><el-option label="普通关注" value="normal" /><el-option
                      label="优先复看"
                      value="high" /></el-select
                ></el-form-item>
                <el-form-item label="下次复看日期（仅清单提示）"
                  ><el-date-picker
                    v-model="attentionNote.follow_date"
                    value-format="YYYY-MM-DD"
                /></el-form-item>
              </div>
            </el-form>
          </div>
          <el-collapse v-model="detailSections" class="task-extra-details">
            <el-collapse-item
              title="量价依据与 AI 参考（按需查看）"
              name="reference"
            >
              <template v-if="detailSections.includes('reference')">
                <ProductContacts
                  :profile="selectedTask.product_profile"
                  selection-period
                />
                <div class="detail-section">
                  <strong>为什么选它</strong>
                  <p>{{ selectedTask.reason }}</p>
                  <p v-if="selectedTask.goal">目标：{{ selectedTask.goal }}</p>
                  <p class="muted">
                    选品依据：{{ selectedTask.snapshot.start }} 至
                    {{ selectedTask.snapshot.end }}；任务不随Top更新移除。
                  </p>
                  <PurchaseTrendPair
                    :key="selectedTask.id"
                    :product="selectedTask.snapshot"
                    :default-grain="trendGrain"
                    frozen
                    @details="
                      grain =>
                        detail?.open(selectedTask.snapshot, {
                          grain,
                          frozen: true,
                          group: selectedTask.group_key
                        })
                    "
                  />
                  <el-button
                    v-if="!selectedTask.deleted"
                    class="studio-ghost negotiation-action"
                    :loading="currentLoading"
                    @click="loadCurrent"
                    >对照最新量价</el-button
                  >
                  <el-alert
                    v-if="currentError"
                    type="error"
                    :closable="false"
                    :title="
                      currentError +
                      '；本次对照未成功，下方如有数据为上次成功结果，原选品依据保留。'
                    "
                  />
                  <template v-if="currentEvidence"
                    ><p class="muted">
                      {{ currentEvidence.start }} 至 {{ currentEvidence.end }} ·
                      {{ currentEvidence.note }}
                    </p>
                    <p v-if="currentEvidence.item">
                      最新采购量 {{ n(currentEvidence.item.quantity) }}采购单位
                      · 最近单价 {{ n(currentEvidence.item.latest_price) }}
                      {{ selectedTask.currency }}
                    </p>
                    <p v-else class="muted">
                      最新窗口暂无该商品采购记录，原任务与选品依据继续保留。
                    </p></template
                  >
                </div>
                <div
                  v-if="selectedTask.status !== 'unassigned'"
                  class="detail-section"
                >
                  <div class="section-heading">
                    <strong>单品AI参考</strong
                    ><el-button
                      class="studio-ghost negotiation-action"
                      :disabled="
                        readonly ||
                        ['unassigned', 'closed'].includes(selectedTask.status)
                      "
                      :loading="aiLoading"
                      @click="generateAI"
                      >{{
                        aiLoading
                          ? "正在生成并校验…"
                          : latestAI
                            ? "重新生成DeepSeek参考"
                            : "按需生成DeepSeek参考"
                      }}</el-button
                    >
                  </div>
                  <NoticeBar
                    v-if="latestAIFailure && !aiLoading"
                    tone="warning"
                    :title="
                      latestAIFailure.message || '上次AI生成未成功，可重新生成'
                    "
                    :description="
                      [
                        latestAIFailure.validation_reason,
                        latestAIFailure.code
                          ? `问题代码：${latestAIFailure.code}`
                          : '',
                        latestAI
                          ? '下方保留上次成功的参考；本次失败未覆盖。'
                          : '采购依据、沟通及报价记录均已保留。'
                      ]
                        .filter(Boolean)
                        .join('；')
                    "
                  />
                  <template v-if="latestAI"
                    ><p class="muted">
                      {{ latestAI.model }} · {{ latestAI.generated_at }} ·
                      {{ latestAI.note }}
                    </p>
                    <p>
                      {{
                        readableAIText(
                          latestAI.plan?.negotiation?.position ||
                            latestAI.plan?.conclusion
                        )
                      }}
                    </p>
                    <div
                      v-for="(angle, i) in latestAI.plan?.negotiation?.angles ||
                      []"
                      :key="i"
                      class="ai-angle"
                    >
                      <p>{{ readableAIText(angle.diagnosis) }}</p>
                      <p><strong>怎么谈：</strong>{{ angle.request }}</p>
                      <p v-if="angle.target">{{ angle.target }}</p>
                      <p><strong>备选：</strong>{{ angle.fallback }}</p>
                    </div></template
                  >
                  <p v-else class="muted">
                    看过量价后再生成。本次仅分析当前商品与供方，历史结果保留；不会批量调用模型。
                  </p>
                </div>
              </template>
            </el-collapse-item>
            <el-collapse-item
              :title="`历史记录（${selectedTask.events?.length || 0}）`"
              name="history"
            >
              <template v-if="detailSections.includes('history')">
                <div class="detail-section">
                  <strong>沟通、报价与交接记录</strong
                  ><el-empty
                    v-if="!selectedTask.events?.length"
                    description="尚无跟进记录"
                  />
                  <div
                    v-for="event in selectedTask.events"
                    :key="event.id"
                    class="event-row"
                  >
                    <div class="muted">
                      {{ event.actor_name }} ·
                      {{ event.created_at.slice(0, 16).replace("T", " ") }} ·
                      {{ eventLabel(event) }}
                    </div>
                    <p>
                      {{
                        event.payload.note ||
                        event.payload.reason ||
                        event.payload.message ||
                        (event.action === "ai_ready"
                          ? "已保存一版单品参考，可在上方查看最近结果"
                          : "")
                      }}
                    </p>
                    <p v-if="event.action === 'assign'">
                      分配给：{{ event.payload.assignee_name || "采购成员"
                      }}<template v-if="event.payload.previous_assignee_name">
                        · 原采购：{{
                          event.payload.previous_assignee_name
                        }}</template
                      >
                    </p>
                    <template
                      v-if="event.payload.result_kind === 'supplier_agreement'"
                    >
                      <NegotiationResultSummary
                        :result="event.payload"
                        :task-id="selectedTask.id"
                        :currency="selectedTask.currency"
                        :image-params="taskImageParams"
                      />
                    </template>
                    <p v-else-if="event.payload.quoted_price">
                      报价 {{ n(event.payload.quoted_price) }}
                      {{ selectedTask.currency }} · 起订量
                      {{ n(event.payload.min_quantity) }} ·
                      {{ event.payload.quote_terms
                      }}<template v-if="event.payload.valid_until">
                        · 有效至 {{ event.payload.valid_until }}</template
                      >
                    </p>
                    <p v-if="event.payload.outcome">
                      本轮结果：{{ context?.outcomes[event.payload.outcome] }}
                    </p>
                  </div>
                </div>
              </template>
            </el-collapse-item>
          </el-collapse>
        </template>
      </div>
      <template #footer>
        <div class="task-footer-actions">
          <el-button
            v-if="
              selectedTask?.deleted &&
              manager &&
              !readonly &&
              selectedTask.status !== 'unassigned'
            "
            :class="
              selectedTask.deleted
                ? 'studio-ghost negotiation-action'
                : 'studio-danger negotiation-action'
            "
            :disabled="saving || aiLoading || taskScriptBusy"
            @click="changeRecord(selectedTask, !!selectedTask.deleted)"
            >{{ selectedTask.deleted ? "恢复记录" : "删除记录" }}</el-button
          >
          <el-button
            class="studio-ghost negotiation-action"
            :disabled="saving"
            @click="closeTask()"
            >关闭</el-button
          ><el-button
            v-if="
              selectedTask &&
              selectedTask.status !== 'unassigned' &&
              mode !== 'tasks'
            "
            class="studio-ghost negotiation-action"
            @click="showMyTasks"
            >查看我的议价</el-button
          ><el-button
            v-if="
              selectedTask &&
              !readonly &&
              !['closed', 'unassigned'].includes(selectedTask.status)
            "
            class="studio-danger negotiation-action"
            :disabled="saving || aiLoading || taskScriptBusy"
            @click="cancelNegotiation"
            >取消本次议价</el-button
          ><el-button
            v-if="
              selectedTask?.status === 'unassigned' &&
              !selectedTask.active_negotiation &&
              canParticipate &&
              !readonly
            "
            class="studio-primary negotiation-action"
            @click="openStart(undefined, selectedTask)"
            >由我发起议价</el-button
          >
          <el-button
            v-if="
              selectedTask?.status === 'unassigned' &&
              canParticipate &&
              !readonly
            "
            class="studio-ghost negotiation-action"
            :loading="saving"
            @click="saveWatchNote"
            >保存关注备注</el-button
          >
          <el-button
            v-if="
              selectedTask &&
              !readonly &&
              !['closed', 'unassigned'].includes(selectedTask.status)
            "
            class="studio-primary"
            :loading="saving"
            :disabled="taskScriptBusy"
            @click="resultForm?.submit()"
            >保存并完成议价</el-button
          >
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.selection-table :deep(.product-contacts) {
  color: var(--ink-muted);
}
.selection-table :deep(.sku-detail-button) {
  font-weight: 600;
  color: var(--ink-strong);
}
.selection-table :deep(.identity-name) {
  color: var(--ink-strong);
}
.inline-candidate-actions {
  margin-top: 8px;
}
.inline-plan-action {
  margin-top: 6px;
}
.compact-products {
  display: grid;
  min-width: 0;
}
.compact-product {
  display: grid;
  gap: 8px;
  padding: 14px;
  border-bottom: 1px solid var(--line-strong);
  min-width: 0;
}
.compact-product :deep(.action-buttons) {
  flex-direction: row;
  flex-wrap: wrap;
}
.compact-product :deep(.candidate-scale) {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 4px 10px;
  text-align: left;
}
.compact-product :deep(.scale-quantity) {
  justify-content: flex-start;
}
.compact-product :deep(.scale-price) {
  grid-column: 2;
  grid-row: 1;
  margin-top: 0;
}
.compact-product :deep(.scale-background),
.compact-product :deep(.scale-evidence) {
  grid-column: 1 / -1;
}
.compact-contacts summary {
  cursor: pointer;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-control);
  padding: 6px 10px;
  width: fit-content;
}
.compact-contacts summary:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.compact-query-summary {
  flex-basis: 100%;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}
.follow-quick-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 10px 0;
}
.follow-quick-actions .el-button {
  margin: 0;
}
.inquiry-preparation-form {
  padding-top: 8px;
}
.latest-communication {
  padding: 10px 0;
  border-top: 1px solid var(--line-strong);
  font-size: var(--text-reading);
}
.latest-communication p {
  margin: 4px 0;
  overflow-wrap: anywhere;
}
.inline-candidate-actions :deep(.action-buttons) {
  flex-direction: row;
  flex-wrap: wrap;
}
.plan-detail-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
  margin: 8px 0 12px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  line-height: 1.5;
}
.plan-mobile-records {
  display: grid;
  gap: 12px;
}
.plan-mobile-record {
  display: grid;
  gap: 8px;
  padding-block: 12px;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.plan-mobile-heading {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}
.plan-mobile-heading .plan-pending {
  color: var(--warning-ink);
  font-weight: 600;
}
.collaboration-workspace {
  display: grid;
  gap: 12px;
  min-width: 0;
  color: var(--ink-body);
  font-size: var(--text-reading);
  font-variant-numeric: tabular-nums;
}
.task-footer-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}
.task-footer-actions :deep(.el-button) {
  margin: 0;
}
.scope-toolbar,
.filter-row,
.action-row,
.list-footer,
.section-heading {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.scope-toolbar > .el-select {
  width: 240px;
  margin-left: auto;
}
.scope-label,
.muted,
.supplier-name,
.action-row,
.list-footer {
  color: var(--ink-muted);
}
.filter-row {
  padding: 10px 16px 6px;
}
.discovery-path,
.discovery-display {
  align-items: flex-end;
}
.discovery-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  max-width: 100%;
}
.discovery-field-label {
  color: var(--ink-strong);
  font-size: var(--text-reading);
  font-weight: 600;
  line-height: 1.4;
}
.discovery-field > .el-input,
.discovery-field > .el-select {
  width: 100%;
}
.discovery-view-field {
  width: 188px;
}
.discovery-period-field {
  width: 270px;
}
.discovery-keyword-field {
  width: 200px;
}
.discovery-select-field {
  width: 160px;
}
.discovery-currency-field,
.discovery-sort-field {
  width: 240px;
}
.discovery-path .discovery-period-field :deep(.el-date-editor) {
  width: 100%;
  max-width: 100%;
}
.discovery-query-help {
  margin: 0;
  padding: 2px 16px 10px;
  color: var(--ink-body);
  font-size: var(--text-reading);
  line-height: 1.5;
}
.action-row.discovery-display {
  padding-block: 10px;
  background: var(--surface-sunken);
  border-top: 1px solid var(--line);
}
@media (max-width: 600px) {
  .discovery-path .discovery-field {
    width: 100%;
  }
  .discovery-display .discovery-sort-field {
    width: 100%;
  }
}
.price-focus {
  margin-top: 6px;
  color: var(--warning-ink);
  font-size: var(--text-reading);
  font-weight: 600;
}
.filter-row > .el-input {
  width: 200px;
}
.filter-row > .el-select {
  width: 160px;
}
.filter-row :deep(.el-date-editor) {
  max-width: 270px;
  flex-grow: 0;
}
.action-row {
  min-height: 40px;
  padding: 6px 16px;
  border-bottom: 1px solid var(--line);
}
.action-row > .el-select {
  width: 200px;
}
.table-region {
  min-width: 0;
  overflow: auto;
  scroll-margin-top: 104px;
}
.table-region :deep(.el-table) {
  --el-table-border-color: var(--line-strong, var(--line));
  font-size: var(--text-reading);
}
.table-region :deep(.el-table .cell) {
  font-size: var(--text-reading);
  line-height: 1.5;
  padding: 10px;
}
.table-region :deep(.el-table__cell) {
  padding: 0;
  vertical-align: top;
}
.table-region :deep(.el-table__header .cell) {
  padding: 7px 10px;
}
.table-region :deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
.chart-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.supplier-name {
  margin-top: 6px;
  overflow-wrap: anywhere;
}
.compact-task-actions {
  margin-top: 8px;
}
.row-actions {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}
.row-actions :deep(.el-button) {
  margin: 0;
}
.row-actions :deep(.el-button.is-link) {
  color: var(--ink-muted);
}
.row-actions :deep(.el-button.is-link:hover) {
  color: var(--ink-strong);
}
.list-footer {
  justify-content: space-between;
  padding: 10px 16px;
}
.help-text {
  color: var(--warning-ink);
}
.workloads {
  margin-left: auto;
}
.assignment-products > div {
  padding-bottom: 12px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--line);
}
.task-detail,
.assignment-products {
  font-size: var(--text-reading);
  line-height: 1.6;
}
.detail-section {
  padding: 16px 0;
  border-top: 1px solid var(--line);
}
.section-heading {
  justify-content: space-between;
}
.form-pair {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.form-pair :deep(.el-input-number),
.form-pair :deep(.el-date-editor) {
  width: 100%;
}
.event-row,
.ai-angle {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.event-row p,
.ai-angle p {
  margin: 4px 0;
}
.task-filters .el-input {
  width: min(400px, 100%);
}
@media (max-width: 768px) {
  .table-region {
    scroll-margin-top: 184px;
  }
  .scope-toolbar > .el-select {
    margin-left: 0;
  }
  .filter-row > .el-input {
    width: 100%;
  }
  .list-footer {
    align-items: flex-start;
    flex-direction: column;
  }
  .form-pair,
  .task-detail .chart-pair {
    grid-template-columns: 1fr;
  }
}
</style>

<style scoped>
.latest-note {
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  margin-top: 4px;
}
</style>

<style scoped>
.selection-action {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-left: auto;
}
.trend-basis {
  margin: 0;
  padding: 6px 16px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  border-bottom: 1px solid var(--line);
}
</style>

<style scoped>
.supplier-product-expanded {
  padding: 12px 16px;
  border-block: 1px solid var(--line);
  background: var(--surface-sunken);
}
.supplier-product-basis {
  margin: 0 0 12px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.supplier-product-expanded :deep(.candidate-actions) {
  margin-top: 12px;
}
.supplier-product-expanded :deep(.action-buttons) {
  flex-direction: row;
  flex-wrap: wrap;
}
</style>

<style>
.el-dialog.supplier-products-dialog,
.el-dialog.procurement-plans-dialog {
  display: flex;
  flex-direction: column;
  max-height: calc(100dvh - 24px);
  margin: 12px auto;
  overflow: hidden;
}
.supplier-products-dialog > .el-dialog__body,
.procurement-plans-dialog > .el-dialog__body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.supplier-products-dialog > .el-dialog__header,
.supplier-products-dialog > .el-dialog__footer,
.procurement-plans-dialog > .el-dialog__header,
.procurement-plans-dialog > .el-dialog__footer {
  flex-shrink: 0;
}
@media (max-width: 768px) {
  .el-dialog.supplier-products-dialog,
  .el-dialog.procurement-plans-dialog {
    max-height: calc(100dvh - 16px);
    margin: 8px auto;
  }
}
</style>

<style scoped>
.ranking-detail {
  display: grid;
  gap: 12px;
  min-height: 160px;
}
.ranking-loading {
  display: grid;
  place-items: center;
  min-height: 360px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.ranking-detail-title {
  margin: 0;
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-muted);
}
.ranking-detail :deep(.candidate-scale) {
  border-block: 1px solid var(--line);
  padding-block: 8px;
}
.ranking-detail-actions :deep(.action-buttons) {
  flex-direction: row;
  flex-wrap: wrap;
}
</style>
