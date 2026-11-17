<script setup lang="ts">
import {
  computed,
  onMounted,
  onBeforeUnmount,
  ref,
  shallowRef,
  watch
} from "vue";
import { onBeforeRouteLeave, useRoute, useRouter } from "vue-router";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import CatalogView from "./CatalogView.vue";
import OperationsView from "./OperationsView.vue";
import { operationsIdentity } from "./operations-context";
import {
  catalogIdentity,
  catalogStateFromQuery,
  exactListingRows,
  internalSkuFromLookup,
  type CatalogState
} from "./catalog-context";
import {
  listingRead,
  toolUrl,
  type Context,
  type Shop,
  type Product,
  type Source,
  type ProductDetail,
  type CopyDocument,
  type EffectiveCopy,
  type Review,
  type LegacyBridge,
  type ToolKind,
  type OnlineListing,
  type Timeline
} from "@/api/listing-beta";
import type { BetaAccess } from "@/api/listing-beta";

defineOptions({ name: "ListingWorkbenchBeta" });
const route = useRoute(),
  router = useRouter();
// Reuse this B instance across catalog/workspace query changes, including cached routes.
route.meta.reuseByPath = true;
const matchedRoute = route.matched[route.matched.length - 1];
if (matchedRoute) matchedRoute.meta.reuseByPath = true;
let handledRoute = route.fullPath;
const catalogState = ref(catalogStateFromQuery(route.query));
const sellerSku = ref(
  typeof route.query.sellerSku === "string" ? route.query.sellerSku : ""
);
const catalogVisible = ref(
  route.query.view === "catalog" ||
    (!route.query.sku && !sellerSku.value && route.query.view !== "workspace")
);
const currentListing = shallowRef<OnlineListing | null>(null);
const workAreas = [
  { value: "diagnosis", label: "经营诊断" },
  { value: "supply", label: "库存供应" },
  { value: "content", label: "图文与刊登" },
  { value: "tasks", label: "任务跟进" }
];
const workArea = ref(
  workAreas.some(item => item.value === route.query.area)
    ? String(route.query.area)
    : "diagnosis"
);
const contentVisible = computed(
  () => !sellerSku.value || workArea.value === "content"
);
const operationsAccess = ref<BetaAccess>({
  allowed: false,
  operations: false,
  tracking: false
});
const operationsDirty = ref(false),
  operationsSaving = ref(false);
const query = ref(String(route.query.sku || "")),
  sku = ref(query.value),
  page = ref(1),
  total = ref(0);
const products = ref<Product[]>([]),
  shops = ref<Shop[]>([]),
  shopId = ref(Number(route.query.shopId) || undefined);
const locale = ref(String(route.query.locale || "")),
  stage = ref("assets"),
  allowed = ref(false),
  preview = ref(false);
const source = shallowRef<Source | null>(null),
  detail = shallowRef<ProductDetail | null>(null),
  document = shallowRef<CopyDocument | null>(null);
const errors = ref<Record<string, string>>({}),
  searchError = ref(""),
  error = ref(""),
  success = ref(""),
  busy = ref(false),
  loading = ref(false),
  searching = ref(false);
const loadedAt = ref(""),
  contentScope = ref(""),
  listings = ref<OnlineListing[]>([]),
  onlineError = ref(""),
  onlineLoading = ref(false),
  timeline = shallowRef<Timeline | null>(null);
const frames = ref<{ kind: ToolKind; url: string }[]>([]),
  activeTool = ref<ToolKind | "">("");
const toolErrors = ref<Partial<Record<ToolKind, string>>>({});
const frameElements = new Map<ToolKind, HTMLIFrameElement>();
const review = shallowRef<
  | (Review & { effective: EffectiveCopy; fingerprint: string; key: string })
  | null
>(null);
const selected = ref<string[]>([]);
let sequence = 0,
  searchSequence = 0,
  onlineSequence = 0,
  controller = new AbortController();
const shop = computed(() => shops.value.find(item => item.id === shopId.value));
const offerIdentity = computed(() =>
  operationsIdentity(
    currentListing.value,
    shop.value,
    sellerSku.value,
    sku.value
  )
);
const ready = computed(() => !!(sku.value && shop.value && locale.value));
const context = computed<Context>(() => ({
  sku: sku.value,
  shopId: shopId.value!,
  marketplaceId: shop.value?.marketplaceId || "",
  locale: locale.value
}));
const languages = computed(
  () =>
    source.value?.markets.find(
      item => item.marketplaceId === shop.value?.marketplaceId
    )?.locales || []
);
const copy = computed(() => document.value?.effective || null);
const copyStateLabel = computed(() => {
  if (loading.value) return "正在读取采用状态";
  if (
    errors.value.copy ||
    errors.value.source ||
    (ready.value && !document.value)
  )
    return "采用状态未核实";
  if (!ready.value) return "尚未选定目标";
  return copy.value ? `已采用 v${copy.value.version}` : "尚未采用";
});
const productName = computed(
  () =>
    detail.value?.sources.mysql.data?.productName ||
    source.value?.source.facts.find(item => item.id === "name")?.value ||
    currentListing.value?.itemName ||
    (sku.value
      ? `内部商品 ${sku.value}`
      : sellerSku.value
        ? "店铺商品 · 尚未关联内部 SKU"
        : "尚未选择商品")
);
const facts = computed(
  () =>
    document.value?.document?.draft.facts || source.value?.source.facts || []
);
const sourceChanged = computed(
  () =>
    !!(
      document.value?.document?.draft.sourceFingerprint &&
      source.value?.source.fingerprint &&
      document.value.document.draft.sourceFingerprint !==
        source.value.source.fingerprint
    )
);
const stages = [
  { value: "facts", label: "1 商品资料" },
  { value: "assets", label: "2 图片与文案" },
  { value: "form", label: "3 刊登核对" },
  { value: "online", label: "4 提交与线上结果" }
];
const toolTitles: Record<ToolKind, string> = {
  create: "原刊登 / 线上编辑",
  copy: "原文案工作台",
  products: "原商品资料与作图",
  online: "原在线 Listing"
};
const contracts = [
  [
    "商品与图片",
    "/products、/product-detail",
    "原接口只读，图片数量不替代验收"
  ],
  [
    "事实与采用版",
    "/copy-workbench/source、/document",
    "原文案台编辑，按商品 / 站点 / 语言读取"
  ],
  [
    "文案交接",
    "setValueAtPathFromSource / onFieldChange",
    "直接调用原方法，逐字段核对带入"
  ],
  [
    "预检与提交",
    "原 app.js / runValidation",
    "保持原按钮与逻辑；B 的本地刊登草稿隔离"
  ],
  [
    "结果",
    "/store-listings、/listing-timeline",
    "展示原记录，不推断本次采用版已上线"
  ]
];
const message = (reason: unknown) =>
  (reason as { response?: { data?: { detail?: string } }; message?: string })
    ?.response?.data?.detail ||
  (reason as Error)?.message ||
  "读取失败，请重试。";
const key = () =>
  JSON.stringify([
    context.value,
    catalogIdentity(shopId.value, sellerSku.value)
  ]);
const showValue = (value: unknown) =>
  typeof value === "string" ? value : JSON.stringify(value, null, 2);
const changed = (row: Review["rows"][number]) =>
  JSON.stringify(row.before) !== JSON.stringify(row.after);
const onlineEditUrl = (item: OnlineListing) =>
  "/listing-app/index.html?" +
  new URLSearchParams({
    sku: item.sellerSku,
    shopId: String(item.shopId),
    live: "1"
  });
const originalToolUrl = computed(() =>
  activeTool.value === "create" && sellerSku.value
    ? onlineEditUrl({ shopId: shopId.value!, sellerSku: sellerSku.value })
    : activeTool.value
      ? toolUrl(
          activeTool.value,
          {
            ...context.value,
            sku:
              activeTool.value === "online"
                ? sellerSku.value || sku.value
                : sku.value
          },
          true
        )
      : ""
);
async function persistRoute() {
  const state = catalogState.value;
  await router.replace({
    path: "/listing-beta/index",
    query: {
      view: catalogVisible.value ? "catalog" : "workspace",
      area: sellerSku.value ? workArea.value : undefined,
      sku: sku.value || undefined,
      sellerSku: sellerSku.value || undefined,
      shopId: shopId.value?.toString(),
      locale: locale.value || undefined,
      catalogShopId: state.shopId?.toString(),
      catalogSearch: state.search || undefined,
      catalogStatus: state.status || undefined,
      catalogPage: String(state.page),
      catalogSize: String(state.pageSize)
    }
  });
}
function onCatalogState(value: CatalogState) {
  catalogState.value = value;
  if (catalogVisible.value) void persistRoute();
}
async function returnCatalog() {
  if (busy.value || operationsSaving.value) return;
  error.value = "";
  catalogVisible.value = true;
  await persistRoute();
}
async function openCatalogListing(item: OnlineListing, records = false) {
  if (busy.value || operationsSaving.value) return;
  await run(() => enterListing(item, records));
}
async function enterListing(
  item: OnlineListing,
  records = false,
  preserveArea = false
) {
  if (
    !item.sellerSku ||
    !shops.value.some(shop => shop.id === Number(item.shopId))
  )
    throw new Error("店铺或 Seller SKU 不完整，不能进入办理。");
  const lookup = await listingRead<unknown>("/store-listing-local-sku", {
    shopId: item.shopId,
    sellerSku: item.sellerSku
  });
  const local = internalSkuFromLookup(lookup) || "";
  const same =
    Number(item.shopId) === shopId.value &&
    item.sellerSku === sellerSku.value &&
    local === sku.value;
  if (!same && !mayChange()) return;
  if (!same) clearTools();
  currentListing.value = { ...item, localSku: local || undefined };
  sellerSku.value = item.sellerSku;
  shopId.value = Number(item.shopId);
  sku.value = local;
  query.value = local;
  if (!same) locale.value = "";
  catalogVisible.value = false;
  stage.value = records || !local ? "online" : "assets";
  if (!same)
    workArea.value =
      preserveArea && workAreas.some(item => item.value === route.query.area)
        ? String(route.query.area)
        : records
          ? "content"
          : "diagnosis";
  if (local && contentVisible.value) await load();
  if (stage.value === "online" || !offerIdentity.value) await loadOnline();
  await persistRoute();
}
async function openDevelopment() {
  if (busy.value || operationsSaving.value || !mayChange()) return;
  clearTools();
  sellerSku.value = "";
  currentListing.value = null;
  sku.value = "";
  query.value = "";
  catalogVisible.value = false;
  stage.value = "assets";
  shopId.value = catalogState.value.shopId || shopId.value;
  await persistRoute();
}
async function openOnlineEditor(item: OnlineListing) {
  if (
    item.sellerSku !== sellerSku.value ||
    Number(item.shopId) !== shopId.value
  )
    throw new Error("线上编辑对象已变化，请从店铺目录重新进入。");
  const local =
    internalSkuFromLookup(
      await listingRead<unknown>("/store-listing-local-sku", {
        shopId: item.shopId,
        sellerSku: item.sellerSku
      })
    ) || "";
  if (local !== sku.value)
    throw new Error(
      "内部商品关联已变化，请返回目录重新进入；未打开旧商品编辑器。"
    );
  if (!frames.value.some(frame => frame.kind === "create"))
    frames.value.push({
      kind: "create",
      url:
        toolUrl("create", { ...context.value, sku: item.sellerSku }) + "&live=1"
    });
  activeTool.value = "create";
}

async function search(next = 1) {
  if (!query.value.trim()) return;
  const current = ++searchSequence;
  searching.value = true;
  searchError.value = "";
  products.value = [];
  try {
    const data = await listingRead<{ items: Product[]; total: number }>(
      "/products",
      { search: query.value.trim(), page: next, pageSize: 12 }
    );
    if (current !== searchSequence) return;
    if (!Array.isArray(data.items)) throw new Error("产品列表响应不完整");
    products.value = data.items;
    total.value = data.total;
    page.value = next;
  } catch (reason) {
    if (current === searchSequence) searchError.value = message(reason);
  } finally {
    if (current === searchSequence) searching.value = false;
  }
}
async function load() {
  const current = ++sequence;
  controller.abort();
  controller = new AbortController();
  const signal = controller.signal;
  loading.value = true;
  errors.value = {};
  document.value = null;
  try {
    if (!sku.value) return false;
    const results = await Promise.allSettled([
      listingRead<ProductDetail>("/product-detail", { sku: sku.value }, signal),
      listingRead<Source>("/copy-workbench/source", { sku: sku.value }, signal)
    ]);
    if (current !== sequence) return false;
    const [d, s] = results;
    detail.value = d.status === "fulfilled" ? d.value : null;
    source.value = s.status === "fulfilled" ? s.value : null;
    if (d.status === "rejected") errors.value.detail = message(d.reason);
    if (s.status === "rejected") errors.value.source = message(s.reason);
    const canonical =
      source.value?.source.canonicalSku || detail.value?.sku || sku.value;
    if (
      source.value?.source.canonicalSku &&
      detail.value?.sku &&
      source.value.source.canonicalSku !== detail.value.sku
    )
      throw new Error("商品资料的 SKU 不一致，已停止交接。");
    sku.value = canonical;
    if (!languages.value.includes(locale.value))
      locale.value = languages.value[0] || "";
    if (ready.value) {
      try {
        const data = await listingRead<CopyDocument>(
          "/copy-workbench/document",
          {
            sku: sku.value,
            marketplaceId: shop.value!.marketplaceId,
            locale: locale.value
          },
          signal
        );
        if (current !== sequence) return false;
        if (!data || data.effective === undefined)
          throw new Error("采用版响应不完整，状态尚未核实，请重试。");
        document.value = data;
      } catch (reason) {
        if (current === sequence) errors.value.copy = message(reason);
      }
    }
    if (current !== sequence) return false;
    loadedAt.value = new Date().toLocaleTimeString("zh-CN", { hour12: false });
    await persistRoute();
    return true;
  } finally {
    if (current === sequence) {
      loading.value = false;
      contentScope.value = key();
    }
  }
}
function saveFrames() {
  frameElements.forEach(frame => {
    try {
      (
        frame.contentWindow as Window & { saveDraftNow?: () => void }
      )?.saveDraftNow?.();
    } catch {
      /* The original editor may be navigating. */
    }
  });
}
function mayChange() {
  if (operationsSaving.value) return false;
  return (
    (!frames.value.length && !operationsDirty.value) ||
    window.confirm(
      "请先保存当前经营判断或文案草稿。切换商品、店铺或语言会关闭工具；未保存的判断会丢失，B 的本地刊登草稿会单独保留。继续？"
    )
  );
}
function clearTools() {
  operationsDirty.value = false;
  saveFrames();
  frames.value = [];
  frameElements.clear();
  activeTool.value = "";
  toolErrors.value = {};
  review.value = null;
  timeline.value = null;
  success.value = "";
  listings.value = [];
  onlineError.value = "";
  detail.value = null;
  source.value = null;
  document.value = null;
  loadedAt.value = "";
  contentScope.value = "";
}
async function selectProduct(product: Product) {
  if (busy.value || !mayChange()) return;
  clearTools();
  sellerSku.value = "";
  currentListing.value = null;
  sku.value = product.sku;
  stage.value = "assets";
  await run(load);
}
async function selectShop(value: number) {
  if (!mayChange()) return;
  clearTools();
  shopId.value = value;
  locale.value = "";
  await run(load);
}
async function selectLocale(value: string) {
  if (!mayChange()) return;
  clearTools();
  locale.value = value;
  await run(load);
}
function openTool(kind: ToolKind) {
  if (busy.value) return;
  if (kind === "create" && sellerSku.value) return;
  if (
    kind === "online"
      ? !shop.value || !(sellerSku.value || sku.value)
      : kind !== "products" && !ready.value
  )
    return;
  if (kind === "create") stage.value = "form";
  if (!frames.value.some(frame => frame.kind === kind))
    frames.value.push({
      kind,
      url: toolUrl(kind, {
        ...context.value,
        sku: kind === "online" ? sellerSku.value || sku.value : sku.value
      })
    });
  activeTool.value = kind;
}
function setFrame(kind: ToolKind, element: unknown) {
  if (element) frameElements.set(kind, element as HTMLIFrameElement);
  else frameElements.delete(kind);
}
function onToolLoaded(kind: ToolKind) {
  const frame = frameElements.get(kind);
  if (!frame) return;
  delete toolErrors.value[kind];
  try {
    const page = frame.contentDocument;
    if (page?.contentType === "application/json") {
      const result = JSON.parse(page.body.textContent || "{}");
      throw new Error(
        result.detail === "Not authenticated"
          ? "原工具未取得登录认证，请重新登录后重试。"
          : String(result.detail || "原工具返回了错误，请重试。")
      );
    }
    const child = frame.contentWindow as Window & {
      ListingWorkbenchBetaBridge?: LegacyBridge;
    };
    if (!child?.ListingWorkbenchBetaBridge?.storageIsolated)
      throw new Error("原工具未完成加载或草稿隔离，请重新加载工具。");
  } catch (reason) {
    toolErrors.value[kind] = message(reason);
  }
}
function retryTool() {
  const frame = frames.value.find(item => item.kind === activeTool.value);
  if (!frame) return;
  delete toolErrors.value[frame.kind];
  const url = new URL(frame.url, location.origin);
  url.searchParams.set("reload", String(Date.now()));
  frame.url = url.pathname + url.search;
}
function bridge(): LegacyBridge {
  const frame = frameElements.get("create");
  if (!frame) throw new Error("先打开原刊登表单，并选好当前商品类目。");
  const child = frame.contentWindow as Window & {
    ListingWorkbenchBetaBridge?: LegacyBridge;
  };
  if (
    child.location.origin !== location.origin ||
    !child.location.pathname.endsWith("/page/create") ||
    !child.ListingWorkbenchBetaBridge?.storageIsolated
  )
    throw new Error("原表单仍在加载或已经切换页面，请回当前商品重新打开。");
  return child.ListingWorkbenchBetaBridge;
}
async function makeReview() {
  if (sellerSku.value)
    throw new Error("已有店铺 SKU 请使用原线上编辑流程，不带入新建表单。");
  if (!(await load())) return;
  if (
    !copy.value ||
    !source.value?.canWrite ||
    errors.value.source ||
    errors.value.copy ||
    sourceChanged.value
  )
    throw new Error("请先取得当前可写商品的采用版，并在原文案台核对来源。");
  const result = bridge().review(context.value, copy.value);
  review.value = {
    ...result,
    effective: copy.value,
    fingerprint: source.value.source.fingerprint,
    key: key()
  };
  selected.value = result.rows.filter(changed).map(row => row.attr);
}
async function applyReview() {
  if (sellerSku.value)
    throw new Error("当前为店铺线上商品，不能带入新建表单。");
  const prior = review.value;
  if (!prior || prior.key !== key()) throw new Error("请重新核对差异。");
  if (!selected.value.length) throw new Error("请至少勾选一个字段。");
  const current = sequence;
  const [freshSource, freshDoc] = await Promise.all([
    listingRead<Source>("/copy-workbench/source", { sku: sku.value }),
    listingRead<CopyDocument>("/copy-workbench/document", {
      sku: sku.value,
      marketplaceId: shop.value!.marketplaceId,
      locale: locale.value
    })
  ]);
  if (current !== sequence || prior.key !== key()) return;
  if (
    !freshSource.canWrite ||
    freshSource.source.fingerprint !== prior.fingerprint ||
    JSON.stringify(freshDoc.effective) !== JSON.stringify(prior.effective)
  )
    throw new Error("资料、权限或采用版已经变化，请重新刷新差异。");
  const result = bridge().apply(
    context.value,
    freshDoc.effective!,
    selected.value,
    prior.signature
  );
  review.value = null;
  success.value = `已带入${result.fields.join("、")} · 采用 v${result.version}。仅更新 B 内的原表单，尚未预检或提交。`;
}
async function loadOnline() {
  if (!shop.value || !(sku.value || sellerSku.value)) return;
  const current = ++onlineSequence,
    identity = key();
  onlineLoading.value = true;
  onlineError.value = "";
  listings.value = [];
  timeline.value = null;
  try {
    const data = await listingRead<{ items: OnlineListing[]; total: number }>(
      "/store-listings",
      {
        shopId: shopId.value,
        search: sellerSku.value || sku.value,
        page: 1,
        pageSize: 20
      }
    );
    if (current !== onlineSequence || identity !== key()) return;
    if (!Array.isArray(data.items)) throw new Error("在线记录响应不完整。");
    listings.value = exactListingRows(
      data.items,
      shopId.value!,
      sellerSku.value
    );
    if (sellerSku.value && listings.value.length === 1)
      currentListing.value = {
        ...listings.value[0],
        localSku: sku.value || undefined
      };
  } catch (reason) {
    if (current === onlineSequence) onlineError.value = message(reason);
  } finally {
    if (current === onlineSequence) onlineLoading.value = false;
  }
}
async function loadTimeline(item: OnlineListing) {
  const identity = key();
  const data = await listingRead<Timeline>("/listing-timeline", {
    shopId: shopId.value,
    sku: item.sellerSku
  });
  if (identity !== key()) return;
  if (
    String(data.shopId) !== String(shopId.value) ||
    data.sku !== item.sellerSku ||
    !Array.isArray(data.events)
  )
    throw new Error("过程记录与所选店铺、Seller SKU 不一致。");
  timeline.value = data;
}
async function run(action: () => unknown | Promise<unknown>) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await action();
  } catch (reason) {
    if ((reason as { code?: string }).code !== "ERR_CANCELED")
      error.value = message(reason);
  } finally {
    busy.value = false;
  }
}
watch(stage, value => {
  review.value = null;
  timeline.value = null;
  const tools: Record<string, ToolKind> = {
    facts: "products",
    assets: "copy",
    form: "create",
    online: sellerSku.value ? "create" : "online"
  };
  const tool = tools[value];
  activeTool.value = frames.value.some(frame => frame.kind === tool)
    ? tool
    : "";
  if (contentVisible.value) {
    if (value === "online") void run(loadOnline);
    else if (sku.value) void run(load);
  }
});
watch(workArea, value => {
  if (allowed.value && sellerSku.value && !catalogVisible.value) {
    void persistRoute();
    if (
      value === "content" &&
      sku.value &&
      contentScope.value !== key() &&
      !busy.value
    )
      void run(load);
  }
});
onBeforeRouteLeave((to, from) => to.path === from.path || mayChange());
watch(
  () => [route.fullPath, busy.value, allowed.value] as const,
  () => {
    if (!allowed.value || busy.value) return;
    if (handledRoute === route.fullPath) return;
    handledRoute = route.fullPath;
    const incomingSeller =
      typeof route.query.sellerSku === "string" ? route.query.sellerSku : "";
    const incomingSku =
      typeof route.query.sku === "string" ? route.query.sku : "";
    const incomingShop = Number(route.query.shopId) || undefined;
    const incomingLocale =
      typeof route.query.locale === "string" ? route.query.locale : "";
    catalogState.value = catalogStateFromQuery(route.query);
    const showCatalog =
      route.query.view === "catalog" ||
      (!incomingSeller && !incomingSku && route.query.view !== "workspace");
    if (showCatalog) {
      error.value = "";
      catalogVisible.value = true;
      return;
    }
    catalogVisible.value = false;
    if (workAreas.some(item => item.value === route.query.area))
      workArea.value = String(route.query.area);
    if (
      incomingSeller === sellerSku.value &&
      incomingSku === sku.value &&
      incomingShop === shopId.value &&
      incomingLocale === locale.value
    )
      return;
    if (!mayChange()) {
      void persistRoute();
      return;
    }
    clearTools();
    currentListing.value = null;
    sellerSku.value = incomingSeller;
    sku.value = incomingSeller ? "" : incomingSku;
    query.value = sku.value;
    shopId.value = incomingShop;
    locale.value = incomingLocale;
    void run(async () => {
      if (incomingSeller) {
        if (!shop.value)
          throw new Error("店铺不存在或无权访问，未读取商品资料。");
        await enterListing(
          { shopId: incomingShop!, sellerSku: incomingSeller },
          true,
          true
        );
      } else if (sku.value) await load();
    });
  }
);
onBeforeUnmount(() => {
  sequence++;
  controller.abort();
  saveFrames();
});
onMounted(async () => {
  await run(async () => {
    const access = await listingRead<BetaAccess>("/workbench-beta/access");
    if (!access.allowed) throw new Error("B 内测尚未授权。");
    allowed.value = true;
    operationsAccess.value = access;
    preview.value = !!access.preview;
    const data = await listingRead<{ items: Shop[] }>("/shops");
    if (!Array.isArray(data.items)) throw new Error("店铺资料暂不可用。");
    shops.value = data.items;
    if (!shop.value) shopId.value = undefined;
    if (!catalogVisible.value && sellerSku.value) {
      if (!shop.value)
        throw new Error("店铺不存在或无权访问，未读取商品资料。");
      await enterListing(
        { shopId: shopId.value!, sellerSku: sellerSku.value },
        true,
        true
      );
    } else if (!catalogVisible.value && sku.value) {
      void search();
      await load();
    }
  });
});
</script>

<template>
  <div class="listing-beta-page">
    <PageHeader
      title="运营工作台 · B 内测"
      icon="ri/file-list-3-line"
      :subtitle="
        preview
          ? '本地隔离预览 · 示例资料 · 未连接生产库、AI、Amazon 或领星'
          : '单 SKU 连续办理 · 原店铺与商品权限 · 与 A 并行'
      "
    >
      <el-button
        v-if="allowed && !catalogVisible"
        :disabled="busy || operationsSaving"
        @click="returnCatalog"
        >返回店铺 SKU 列表</el-button
      >
      <el-button
        tag="a"
        href="/listing-app/products.html"
        target="_blank"
        rel="noopener"
        >打开原版 A</el-button
      >
    </PageHeader>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      show-icon
    />
    <el-alert
      v-if="success"
      :title="success"
      type="success"
      :closable="false"
      show-icon
    />
    <EmptyState
      v-if="!allowed && !busy"
      title="B 内测暂不可用"
      description="需要原运营工作台权限与独立 B 内测授权。"
    />
    <CatalogView
      v-if="allowed"
      v-show="catalogVisible"
      :shops="shops"
      :active="catalogVisible"
      :booting="busy && !shops.length"
      :initial="catalogState"
      :opening="busy"
      @state="onCatalogState"
      @open="openCatalogListing"
      @develop="openDevelopment"
    />
    <div
      v-if="allowed"
      v-show="!catalogVisible"
      :class="['beta-layout', { 'from-catalog': sellerSku }]"
    >
      <SectionCard
        v-if="!sellerSku"
        title="选一个内部商品，准备上新"
        class="beta-queue"
      >
        <form class="search-row" @submit.prevent="search()">
          <el-input
            v-model="query"
            aria-label="SKU 或商品名称"
            placeholder="SKU / 商品名称"
            clearable
          /><el-button native-type="submit" :loading="searching"
            >查找</el-button
          >
        </form>
        <p v-if="searchError" class="read-error">{{ searchError }}</p>
        <button
          v-for="product in products"
          :key="product.sku"
          type="button"
          class="product-row"
          :aria-pressed="product.sku === sku"
          :disabled="busy"
          @click="selectProduct(product)"
        >
          <strong>{{ product.sku }}</strong
          ><span>{{ product.productName || "名称未记录" }}</span
          ><span>{{ product.developer || "归属未记录" }}</span>
        </button>
        <EmptyState
          v-if="!products.length && !searching"
          size="compact"
          title="查询后选择商品"
          description="使用 A 的原产品列表权限。"
        />
        <div class="pager">
          <el-button
            :disabled="page <= 1 || searching"
            @click="search(page - 1)"
            >上一页</el-button
          ><span>{{ page }}</span
          ><el-button
            :disabled="page * 12 >= total || searching"
            @click="search(page + 1)"
            >下一页</el-button
          >
        </div>
      </SectionCard>
      <div class="beta-main">
        <SectionCard>
          <div class="context-row">
            <div>
              <p class="sku">{{ sellerSku || sku || "尚未选商品" }}</p>
              <h3>{{ productName }}</h3>
              <p v-if="sellerSku" class="muted">
                {{ shop?.shopName }} · 内部 SKU {{ sku || "尚未关联" }} · ASIN
                {{ currentListing?.asin || "未取得目录元信息" }}
              </p>
              <p class="muted">
                {{
                  detail?.sources.mysql.data?.developer
                    ? "负责人：" + detail.sources.mysql.data.developer
                    : "商品归属与可见范围沿用 A"
                }}
              </p>
            </div>
            <div v-show="contentVisible" class="context-fields">
              <label for="beta-shop">目标店铺 / 站点</label
              ><el-select
                id="beta-shop"
                :model-value="shopId"
                aria-label="目标店铺 / 站点"
                :disabled="busy || !!sellerSku"
                placeholder="请选择店铺"
                @change="selectShop"
                ><el-option
                  v-for="item in shops"
                  :key="item.id"
                  :label="
                    item.shopName + (item.hasAuth ? '' : ' · 未授权 SP-API')
                  "
                  :value="item.id" /></el-select
              ><label for="beta-language">文案语言</label
              ><el-select
                id="beta-language"
                :model-value="locale"
                aria-label="文案语言"
                :disabled="busy || !languages.length"
                @change="selectLocale"
                ><el-option
                  v-for="language in languages"
                  :key="language"
                  :label="language"
                  :value="language"
              /></el-select>
            </div>
          </div>
        </SectionCard>
        <SegmentedControl
          v-if="sellerSku"
          v-model="workArea"
          :options="
            workAreas.map(item => ({
              ...item,
              disabled: busy || operationsSaving
            }))
          "
          aria-label="SKU 工作区"
        />
        <OperationsView
          v-if="sellerSku"
          v-show="workArea !== 'content'"
          :identity="offerIdentity"
          :access="operationsAccess"
          :area="workArea"
          :active="!catalogVisible && workArea !== 'content' && !busy"
          @navigate="workArea = $event"
          @dirty-change="operationsDirty = $event"
          @saving-change="operationsSaving = $event"
        />
        <div v-show="contentVisible" class="stage-row">
          <SegmentedControl
            v-model="stage"
            :options="
              (sellerSku
                ? [
                    { value: 'facts', label: '商品资料' },
                    { value: 'assets', label: '图片与文案' },
                    { value: 'online', label: '线上编辑与结果' }
                  ]
                : stages
              ).map(item => ({
                ...item,
                disabled:
                  busy ||
                  (!!sellerSku &&
                    (item.value === 'form' ||
                      (!sku && item.value !== 'online')))
              }))
            "
            aria-label="商品办理环节"
          /><span v-if="loading" class="muted">正在读取原资料…</span>
        </div>
        <SectionCard v-show="contentVisible">
          <EmptyState
            v-if="!sku && !sellerSku"
            title="从左边选一个商品"
            description="再选择目标店铺，图文与刊登保留同一商品上下文。"
          />
          <template v-else-if="stage === 'facts'">
            <h3>商品事实与来源</h3>
            <p class="muted">
              待核实、冲突与已确认分别记录，详细编辑沿用原文案台。
            </p>
            <dl class="facts">
              <div v-for="fact in facts" :key="fact.id">
                <dt>{{ fact.label }}</dt>
                <dd>
                  {{ fact.value }}
                  <p class="muted">{{ fact.source }}</p>
                </dd>
                <dd>
                  <StatusBadge
                    :tone="fact.status === 'confirmed' ? 'success' : 'neutral'"
                    >{{
                      {
                        confirmed: "已核实",
                        pending: "待核实",
                        conflict: "有冲突",
                        excluded: "已排除"
                      }[fact.status] || "未确认"
                    }}</StatusBadge
                  >
                </dd>
              </div>
            </dl>
            <div class="actions">
              <el-button
                type="primary"
                :disabled="!ready || busy"
                @click="openTool('copy')"
                >在原文案台核对资料</el-button
              ><el-button :disabled="busy" @click="openTool('products')"
                >查看原商品资料与作图</el-button
              >
            </div>
          </template>
          <template v-else-if="stage === 'assets'">
            <h3>图片与文案，围绕同一件商品准备</h3>
            <p class="muted">
              {{ shop?.shopName || "先选择目标店铺" }} ·
              {{ locale || "语言未选" }}
            </p>
            <div class="readiness">
              <div>
                <h4>图片交付</h4>
                <StatusBadge>{{
                  errors.detail
                    ? "读取失败"
                    : detail
                      ? detail.artworkImages?.length
                        ? detail.artworkImages.length + " 张交付图片"
                        : "未记录交付图片"
                      : "尚未取得"
                }}</StatusBadge>
                <p>图片数量不代表已验收或刊登已选图，仍需在原工具核对。</p>
                <el-button :disabled="busy" @click="openTool('products')"
                  >查看商品与作图资料</el-button
                >
              </div>
              <div>
                <h4>本站点文案</h4>
                <StatusBadge :tone="copy ? 'success' : 'neutral'">{{
                  copyStateLabel
                }}</StatusBadge>
                <p>
                  {{
                    copy
                      ? copy.locale +
                        " · " +
                        (copy.adoptedAt || "采用时间未记录")
                      : "不跨站点或语言借用完成状态。"
                  }}
                </p>
                <el-button :disabled="!ready || busy" @click="openTool('copy')"
                  >进入原文案台</el-button
                >
              </div>
            </div>
            <div class="next-action">
              <p class="muted">下一步</p>
              <h3>
                {{
                  sellerSku
                    ? "核对本站点内容与原线上记录"
                    : !ready
                      ? "选择目标店铺与语言"
                      : copy
                        ? "核对采用版与刊登表单"
                        : "先准备本站点文案"
                }}
              </h3>
              <p>
                {{
                  sellerSku
                    ? "已有店铺 SKU 沿用原线上编辑，不进入新建流程。"
                    : "已打开的表单保留输入，带入前先看差异。"
                }}
              </p>
              <div class="actions">
                <el-button
                  type="primary"
                  :disabled="!ready || busy"
                  @click="
                    sellerSku
                      ? (stage = 'online')
                      : copy
                        ? (stage = 'form')
                        : openTool('copy')
                  "
                  >{{
                    sellerSku
                      ? "查看当前店铺提交与结果"
                      : copy
                        ? "进入刊登核对"
                        : "准备本站点文案"
                  }}</el-button
                ><el-button :disabled="busy" @click="run(load)"
                  >刷新准备状态</el-button
                >
              </div>
            </div>
          </template>
          <template v-else-if="stage === 'form'">
            <h3>刊登核对与原表单</h3>
            <p class="muted">
              先在原表单选好商品类目，再逐项核对采用版。价格、库存、图片和配送继续在原表单处理。
            </p>
            <div class="actions">
              <el-button
                type="primary"
                :disabled="!ready || !shop?.hasAuth || busy"
                @click="openTool('create')"
                >打开 / 继续原刊登表单</el-button
              ><el-button
                :loading="busy"
                :disabled="!copy || !source?.canWrite || sourceChanged"
                @click="run(makeReview)"
                >刷新版本并核对差异</el-button
              >
            </div>
            <p v-if="sourceChanged" class="read-error">
              来源资料已变化，请先回原文案台核对。
            </p>
            <p v-if="source && !source.canWrite" class="muted">
              该商品仅可读，B 不提供文案带入。
            </p>
          </template>
          <template v-else>
            <h3>原提交过程与线上记录</h3>
            <p v-if="sellerSku && !sku" class="muted">
              原接口尚未匹配内部 SKU；只按当前店铺和精确 Seller SKU
              查看，不猜测商品资料。
            </p>
            <p class="muted">
              内部采用
              {{
                copy ? "v" + copy.version : "尚未取得"
              }}。历史在售不代表本次采用版已上线。
            </p>
            <p v-if="onlineError" class="read-error">{{ onlineError }}</p>
            <p v-else-if="onlineLoading">正在读取原在线记录…</p>
            <div
              v-for="item in listings"
              :key="item.shopId + ':' + item.sellerSku"
              class="online-row"
            >
              <strong>{{ item.sellerSku }}</strong>
              <p>{{ item.itemName || item.title || "标题未记录" }}</p>
              <p class="muted">
                ASIN {{ item.asin || "未记录" }} · 原状态
                {{ item.status ?? "未知" }} · 查询匹配结果，请核对本地 SKU。
              </p>
              <el-button @click="run(() => loadTimeline(item))"
                >查看原过程记录</el-button
              ><el-button
                v-if="sellerSku"
                :disabled="!shop?.hasAuth || busy"
                @click="run(() => openOnlineEditor(item))"
                >在 B 内继续原线上编辑</el-button
              ><el-button
                tag="a"
                :href="onlineEditUrl(item)"
                target="_blank"
                rel="noopener"
                >在 A 中编辑线上商品</el-button
              >
            </div>
            <p
              v-if="!onlineLoading && !onlineError && !listings.length"
              class="muted"
            >
              当前店铺与条件下未查到匹配记录，结果未知。
            </p>
            <div class="actions">
              <el-button
                type="primary"
                :disabled="!shop || !(sellerSku || sku) || busy"
                :loading="onlineLoading"
                @click="loadOnline"
                >刷新线上记录</el-button
              ><el-button
                v-if="sellerSku"
                :disabled="!shop || busy"
                @click="run(() => loadTimeline({ shopId: shopId!, sellerSku }))"
                >查看当前 SKU 精确提交记录</el-button
              ><el-button
                :disabled="!shop || !(sellerSku || sku) || busy"
                @click="openTool('online')"
                >查看原在线 Listing</el-button
              >
            </div>
          </template>
          <p v-for="(value, name) in errors" :key="name" class="read-error">
            资料读取失败：{{ value }}；未按空数据或零数量处理。
          </p>
          <p v-if="loadedAt" class="source-time">
            本页读取 {{ loadedAt }} · 沿用原数据源，不表示外部平台刚刚同步。
          </p>
        </SectionCard>
        <SectionCard
          v-if="review"
          v-show="contentVisible"
          title="采用版与原表单逐项核对"
          :subtitle="
            '本站点采用 v' + review.effective.version + ' · 仅带入勾选字段'
          "
        >
          <el-checkbox-group v-model="selected"
            ><div v-for="row in review.rows" :key="row.attr" class="diff-row">
              <el-checkbox :value="row.attr"
                >{{ row.label
                }}{{ changed(row) ? "" : " · 内容一致" }}</el-checkbox
              >
              <div class="diff-values">
                <div>
                  <span>原表单当前值</span>
                  <pre>{{ showValue(row.before) || "未填写" }}</pre>
                </div>
                <div>
                  <span>本站点采用版</span>
                  <pre>{{
                    showValue(row.after) || "空值（勾选将清空本字段）"
                  }}</pre>
                </div>
              </div>
            </div></el-checkbox-group
          >
          <div class="actions">
            <el-button
              type="primary"
              :loading="busy"
              :disabled="!selected.length"
              @click="run(applyReview)"
              >确认带入勾选字段</el-button
            >
          </div>
          <p class="muted">
            仅更新 B 内表单，未预检或提交。原表单或采用版变化时需重新核对。
          </p>
        </SectionCard>
        <SectionCard
          v-if="timeline"
          v-show="contentVisible"
          title="原提交过程记录"
          :subtitle="timeline.sku"
          ><p class="muted">
            {{ timeline.historyNote || "早期记录可能不完整。" }}
            已受理、确认存在与确认可售分别展示。
          </p>
          <ol class="events">
            <li v-for="(event, index) in timeline.events" :key="index">
              <time>{{ event.occurredAt || "时间未记录" }}</time
              ><strong>{{ event.label || "已记录节点" }}</strong>
              <p>
                {{ event.status }}
                {{ event.submissionId ? " · 回执 " + event.submissionId : "" }}
              </p>
              <p
                v-for="(issue, issueIndex) in event.issues || []"
                :key="issueIndex"
              >
                {{ issue.message || issue.code }}
              </p>
            </li>
          </ol>
          <p v-if="!timeline.events.length">
            未查到过程记录，结果未知。
          </p></SectionCard
        >
        <SectionCard
          v-show="contentVisible && activeTool"
          v-if="frames.length"
          :title="activeTool ? toolTitles[activeTool] : '原工具'"
          subtitle="切换环节保留当前工具；更换商品或店铺前先保存。"
          flush
          ><template #extra
            ><el-button
              v-if="activeTool"
              tag="a"
              :href="originalToolUrl"
              target="_blank"
              rel="noopener"
              >在 A 中继续</el-button
            ></template
          >
          <p v-if="activeTool === 'online'" class="muted">
            下方原目录展示你有权限的全部店铺；当前店铺的结果见上方记录。
          </p>
          <div
            v-if="activeTool && toolErrors[activeTool]"
            class="read-error"
            role="alert"
          >
            <p>{{ toolErrors[activeTool] }}</p>
            <el-button @click="retryTool">重新加载工具</el-button>
          </div>
          <iframe
            v-for="frame in frames"
            v-show="frame.kind === activeTool && !toolErrors[frame.kind]"
            :key="frame.kind"
            :ref="element => setFrame(frame.kind, element)"
            :src="frame.url"
            :title="toolTitles[frame.kind]"
            class="legacy-tool"
            @load="onToolLoaded(frame.kind)"
        /></SectionCard>
        <details v-show="contentVisible" class="contract-notes">
          <summary>内测范围与 A 的逐项复用清单</summary>
          <el-table
            :data="
              contracts.map(row => ({
                step: row[0],
                source: row[1],
                use: row[2]
              }))
            "
            class="studio-table"
            ><el-table-column prop="step" label="环节" /><el-table-column
              prop="source"
              label="A 的能力" /><el-table-column prop="use" label="B 的处理"
          /></el-table>
          <p class="muted">
            店铺目录、精确提交记录和线上编辑复用原接口与方法；采用版逐字段带入仍仅支持单
            SKU 新建。变体和详细验收继续原流程。内测资格不扩大原业务权限。A
            的页面、脚本与接口未改动。
          </p>
        </details>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.listing-beta-page {
  font-size: var(--text-base);
  color: var(--ink-body);
  :deep(.el-alert) {
    margin-bottom: 16px;
  }
}
.beta-layout {
  display: grid;
  grid-template-columns: 240px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.beta-layout.from-catalog {
  grid-template-columns: minmax(0, 1fr);
}
.beta-queue {
  position: sticky;
  top: 16px;
}
.beta-main {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.search-row {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
}
.product-row {
  display: block;
  width: 100%;
  padding: 14px 0;
  border: 0;
  border-top: 1px solid var(--line);
  background: transparent;
  text-align: left;
  font: inherit;
  color: var(--ink-body);
  cursor: pointer;
  overflow-wrap: anywhere;
  strong,
  span {
    display: block;
  }
  span {
    color: var(--ink-muted);
    margin-top: 4px;
  }
  &[aria-pressed="true"] {
    color: var(--brand-ink);
  }
  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}
.pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-top: 16px;
}
.context-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
}
.context-row > div:first-child {
  flex: 1;
  min-width: 0;
}
.context-row h3 {
  margin: 4px 0;
  font-size: var(--text-md);
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}
.sku {
  font-family: var(--font-mono);
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.context-fields {
  display: grid;
  grid-template-columns: auto minmax(150px, 230px);
  gap: 10px 12px;
  align-items: center;
  label {
    font-size: var(--text-reading);
    color: var(--ink-muted);
  }
}
.stage-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.readiness {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 28px;
  margin: 20px 0;
}
.readiness > div {
  padding-bottom: 18px;
  border-bottom: 1px solid var(--line);
  h4 {
    margin-bottom: 12px;
    font-size: var(--text-base);
    color: var(--ink-strong);
  }
  p {
    margin: 10px 0 14px;
    color: var(--ink-muted);
  }
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin: 18px 0 8px;
  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}
.next-action {
  padding: 18px;
  background: var(--surface-sunken);
  border-radius: var(--radius-card);
  h3 {
    margin: 6px 0;
    font-size: var(--text-md);
  }
  p {
    color: var(--ink-muted);
  }
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.read-error {
  color: var(--danger-ink);
  margin: 12px 0;
  overflow-wrap: anywhere;
  font-size: var(--text-reading);
}
.source-time {
  padding-top: 14px;
  margin-top: 16px;
  border-top: 1px solid var(--line);
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.facts > div {
  display: grid;
  grid-template-columns: 120px minmax(0, 1fr) auto;
  gap: 14px;
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
}
.facts dt {
  color: var(--ink-muted);
}
.facts dd {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.diff-row {
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
}
.diff-values {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 22px;
  margin-top: 10px;
  span {
    display: block;
    color: var(--ink-muted);
    font-size: var(--text-reading);
    margin-bottom: 8px;
  }
  pre {
    font: inherit;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    line-height: 1.7;
  }
}
.online-row,
.events li {
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
  p {
    margin: 6px 0;
  }
}
.events {
  list-style: none;
  padding: 0;
  margin: 0;
  time {
    display: block;
    color: var(--ink-muted);
    font-size: var(--text-reading);
  }
}
.legacy-tool {
  display: block;
  width: 100%;
  height: 800px;
  border: 0;
  background: var(--surface-panel);
}
.contract-notes {
  padding: 16px 0;
  summary {
    cursor: pointer;
    margin-bottom: 12px;
  }
  p {
    margin-top: 12px;
  }
}
@media (max-width: 1150px) {
  .beta-layout {
    grid-template-columns: 210px minmax(0, 1fr);
  }
  .context-row {
    flex-direction: column;
    align-items: stretch;
  }
  .context-fields {
    grid-template-columns: auto minmax(0, 1fr);
  }
}
@media (max-width: 760px) {
  .beta-layout {
    grid-template-columns: 1fr;
  }
  .beta-queue {
    position: static;
  }
  .readiness,
  .diff-values {
    grid-template-columns: 1fr;
    gap: 16px;
  }
  .context-fields {
    grid-template-columns: 1fr;
    gap: 6px;
  }
  .facts > div {
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 8px;
  }
  .facts dt {
    grid-column: 1/-1;
  }
  .actions :deep(.el-button) {
    margin-left: 0;
  }
  .legacy-tool {
    height: 900px;
  }
}
</style>
