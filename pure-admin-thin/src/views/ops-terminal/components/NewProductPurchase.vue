<script setup lang="ts">
import { localProductImage } from "@/utils/imageDisplay";
import { prefetchPublicImages } from "@/utils/publicImageCache";
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  ref,
  shallowRef,
  watch
} from "vue";
import {
  catalogPurchaseKey,
  fetchCatalogPurchaseQueue,
  type CatalogFirstPurchaseStatus,
  type CatalogPurchaseQueue,
  type CatalogPurchaseRow
} from "@/api/catalog-purchase";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import { useUserStoreHook } from "@/store/modules/user";
import { parsePlanSkuInput } from "../plan-sku-input";

const props = withDefaults(
  defineProps<{
    shop: string;
    operator: string;
    keyword: string;
    firstPurchaseStatus?: CatalogFirstPurchaseStatus | "all";
    busy?: boolean;
    addedKeys?: string[];
  }>(),
  { firstPurchaseStatus: "all", busy: false, addedKeys: () => [] }
);
const emit = defineEmits<{
  "add-catalog": [
    rows: CatalogPurchaseRow[],
    quantities: Record<string, number>
  ];
  selected: [rows: CatalogPurchaseRow[]];
  "scope-options": [operators: string[]];
}>();
const user = useUserStoreHook();
const result = shallowRef<CatalogPurchaseQueue | null>(null);
const loading = ref(false);
const importing = ref(false);
const error = ref("");
const page = ref(1);
const selected = ref<CatalogPurchaseRow[]>([]);
const skuNotice = ref("");
const rows = computed(() => result.value?.items || []);
const entryTimeFormat = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23"
});
function lingxingCreatedAt(value: CatalogPurchaseRow["created_at"]) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? entryTimeFormat.format(date) : "—";
}
const historyAsOf = computed(() => {
  const history = result.value?.history;
  if (!history || history.status === "unavailable" || !history.synced_at)
    return "";
  const value = history.synced_at.trim().replace(" ", "T");
  const match =
    /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$/.exec(
      value
    );
  if (!match || !Number.isFinite(new Date(value).getTime())) return "";
  const calendar = new Date(`${match[1]}Z`);
  if (
    !Number.isFinite(calendar.getTime()) ||
    calendar.toISOString().slice(0, 19) !== match[1]
  )
    return "";
  return match[1].slice(0, 16).replace("T", " ");
});
const historyIssue = computed(() => {
  const history = result.value?.history;
  if (!history || historyAsOf.value) return null;
  return {
    title: rows.value.some(row => row.first_purchase_label === "核对失败")
      ? "采购记录核对失败"
      : "采购记录核对未完成",
    description: history.note || "未取得有效的采购记录同步时间，请刷新后重试。"
  };
});
const locked = computed(() => props.busy || loading.value || importing.value);
const scope = computed(() =>
  JSON.stringify([
    props.shop,
    props.operator,
    props.keyword,
    props.firstPurchaseStatus,
    user.username
  ])
);
const visibleSelectable = computed(() => rows.value.filter(canSelect));
const selectedKeys = computed(() => selected.value.map(catalogPurchaseKey));
const allVisibleSelected = computed(
  () =>
    visibleSelectable.value.length > 0 &&
    visibleSelectable.value.every(row =>
      selectedKeys.value.includes(catalogPurchaseKey(row))
    )
);
const someVisibleSelected = computed(() =>
  visibleSelectable.value.some(row =>
    selectedKeys.value.includes(catalogPurchaseKey(row))
  )
);
let generation = 0;
let controller: AbortController | undefined;
let importController: AbortController | undefined;
let refreshAfterBusy = false;

function validIdentity(row: CatalogPurchaseRow) {
  return (
    row.source_kind === "catalog" &&
    Number.isSafeInteger(row.product_id) &&
    row.product_id > 0 &&
    Boolean(row.local_sku.trim())
  );
}
function canPurchase(row: CatalogPurchaseRow) {
  return (
    validIdentity(row) && row.can_purchase && Boolean(row.operator?.trim())
  );
}
function isAdded(row: CatalogPurchaseRow) {
  return props.addedKeys.includes(catalogPurchaseKey(row));
}
function canSelect(row: CatalogPurchaseRow) {
  return canPurchase(row) && !isAdded(row);
}
function statusLabel(row: CatalogPurchaseRow) {
  if (row.first_purchase_status === "planned") return "首采计划处理中";
  if (row.first_purchase_status === "ordered") return "采购中";
  if (row.first_purchase_status === "purchased") return "已采购过";
  if (row.first_purchase_label === "采购计划已作废") return row.first_purchase_label;
  if (historyAsOf.value) return "未查到采购记录";
  return ["核对时间未取得", "核对失败"].includes(row.first_purchase_label)
    ? row.first_purchase_label
    : "核对未完成";
}
function statusTone(row: CatalogPurchaseRow) {
  if (row.first_purchase_status === "planned") return "brand";
  if (row.first_purchase_status === "ordered") return "warning";
  if (row.first_purchase_status === "purchased") return "success";
  if (!historyAsOf.value && row.first_purchase_label === "核对失败")
    return "danger";
  return "warning";
}
function blockedReason(row: CatalogPurchaseRow) {
  return (
    row.reason ||
    (!validIdentity(row)
      ? "商品注册身份未完成"
      : !row.operator?.trim()
        ? "商品归属待核"
        : "商品注册或采购权限待核")
  );
}
function updateSelected(values: CatalogPurchaseRow[]) {
  selected.value = values;
  emit("selected", values);
}
function selectRow(row: CatalogPurchaseRow, checked: boolean) {
  if (locked.value || !canSelect(row)) return;
  const key = catalogPurchaseKey(row);
  updateSelected(
    checked
      ? [
          ...selected.value.filter(item => catalogPurchaseKey(item) !== key),
          row
        ]
      : selected.value.filter(item => catalogPurchaseKey(item) !== key)
  );
}
function selectPage(checked: boolean) {
  if (locked.value) return;
  const keys = visibleSelectable.value.map(catalogPurchaseKey);
  const other = selected.value.filter(
    row => !keys.includes(catalogPurchaseKey(row))
  );
  updateSelected(checked ? [...other, ...visibleSelectable.value] : other);
}
function addRows(values: CatalogPurchaseRow[]) {
  if (locked.value) return;
  const eligible = values.filter(canSelect);
  if (!eligible.length) return;
  emit("add-catalog", eligible, {});
  updateSelected([]);
}
function clear() {
  refreshAfterBusy = false;
  generation++;
  controller?.abort();
  importController?.abort();
  controller = undefined;
  importController = undefined;
  loading.value = false;
  importing.value = false;
  result.value = null;
  error.value = "";
  updateSelected([]);
}
async function load(liveRefresh = false) {
  controller?.abort();
  const current = ++generation;
  const currentScope = scope.value;
  result.value = null;
  error.value = "";
  if (!user.username || props.busy) return;
  controller = new AbortController();
  loading.value = true;
  try {
    const data = await fetchCatalogPurchaseQueue(
      {
        operator: props.operator === "all" ? undefined : props.operator,
        search: props.keyword.trim() || undefined,
        first_purchase_status:
          props.firstPurchaseStatus === "all"
            ? undefined
            : props.firstPurchaseStatus,
        page: page.value,
        page_size: 50,
        ...(liveRefresh ? { refresh: true } : {})
      },
      controller.signal
    );
    if (current !== generation || currentScope !== scope.value) return;
    await prefetchPublicImages(data.items.map(item => item.image_url), controller.signal);
    if (current !== generation || currentScope !== scope.value || controller.signal.aborted) return;
    result.value = data;
    emit("scope-options", data.operators);
  } catch (cause) {
    if (current === generation) {
      const detail = (cause as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      error.value = typeof detail === "string" ? detail : liveRefresh
        ? "领星实时核对未完成，请稍后刷新；本次未将旧记录当作最新结果。"
        : "新品采购资料读取失败，请重试。";
    }
  } finally {
    if (current === generation) loading.value = false;
  }
}
function refresh() {
  if (props.busy) { refreshAfterBusy = true; return; }
  if (loading.value) return;
  return load(true);
}
defineExpose({ refresh, loading, importSkus, importing, skuNotice });
async function importSkus(input: string) {
  if (locked.value || !user.username) return;
  skuNotice.value = "";
  const parsed = parsePlanSkuInput(input);
  if (
    parsed.issues.length ||
    !parsed.items.length ||
    parsed.items.length > 100
  ) {
    skuNotice.value =
      parsed.issues.join("；") ||
      (parsed.items.length > 100 ? "每批最多100个商品。" : "请输入SKU。");
    return;
  }
  const current = generation;
  const currentScope = scope.value;
  importController = new AbortController();
  importing.value = true;
  try {
    const candidates: CatalogPurchaseRow[] = [];
    for (let lookupPage = 1; ; lookupPage++) {
      const data = await fetchCatalogPurchaseQueue(
        {
          operator: props.operator === "all" ? undefined : props.operator,
          search: parsed.items.map(item => item.sku).join(" "),
          page: lookupPage,
          page_size: 100
        },
        importController.signal
      );
      if (current !== generation || currentScope !== scope.value) return;
      if (data.total > 1000)
        throw new Error("匹配结果过多，请缩小SKU范围后重试。");
      candidates.push(...data.items);
      if (candidates.length >= data.total) break;
      if (!data.items.length || lookupPage >= 10)
        throw new Error("商品查询未完整返回，请重试。");
    }
    const matched: CatalogPurchaseRow[] = [];
    const quantities: Record<string, number> = {};
    const issues: string[] = [];
    for (const input of parsed.items) {
      const values = candidates.filter(
        row => row.local_sku.trim().toUpperCase() === input.sku.toUpperCase()
      );
      if (values.length !== 1) {
        issues.push(
          `${input.sku}：${values.length ? "商品身份不唯一，未加入" : "当前授权范围未找到"}`
        );
        continue;
      }
      const row = values[0];
      if (!canPurchase(row)) {
        issues.push(`${input.sku}：${blockedReason(row)}`);
        continue;
      }
      matched.push(row);
      if (input.quantity !== undefined)
        quantities[catalogPurchaseKey(row)] = input.quantity;
    }
    if (matched.length) emit("add-catalog", matched, quantities);
    skuNotice.value = [
      matched.length
        ? `已匹配${matched.length}个商品并请求加入采购清单；数量在清单核对。`
        : "没有可加入的商品。",
      ...issues
    ].join("；");
  } catch (cause) {
    if (current === generation)
      skuNotice.value =
        cause instanceof Error &&
        /^(匹配结果过多|商品查询未完整)/.test(cause.message)
          ? cause.message
          : "SKU资料读取失败，请重试；没有加入商品。";
  } finally {
    if (current === generation) importing.value = false;
  }
}
watch(
  scope,
  () => {
    clear();
    page.value = 1;
    skuNotice.value = "";
    void load();
  },
  { immediate: true, flush: "sync" }
);
watch(
  () => props.busy,
  value => {
    if (value) clear();
    else {
      const liveRefresh = refreshAfterBusy;
      refreshAfterBusy = false;
      void load(liveRefresh);
    }
  },
  { flush: "sync" }
);
watch(
  () => props.addedKeys,
  () => updateSelected(selected.value.filter(canSelect)),
  { deep: true }
);
onBeforeUnmount(clear);
onDeactivated(() => {
  clear();
  skuNotice.value = "";
});
onActivated(() => {
  if (!result.value && !loading.value && !props.busy) void load();
});
</script>

<template>
  <SectionCard
    title="新品首采"
    :subtitle="result ? `共 ${result.total} 个商品` : ''"
    variant="strong"
    flush
  >
    <div class="catalog-intro">
      <p>
        采购记录按同步时间核对，运营移交或切换店铺不改变商品身份；目标店铺、数量和收货仓库在采购清单核对。
      </p>
      <NoticeBar
        v-if="historyIssue"
        tone="warning"
        :title="historyIssue.title"
        :description="historyIssue.description"
      />
    </div>
    <p v-if="historyAsOf" class="catalog-notice catalog-as-of">
      数据库采购记录截至 {{ historyAsOf }}；此后新增采购以实际单据为准。
    </p>
    <p v-if="result?.history.live_checked_at" class="catalog-notice catalog-as-of" role="status">
      本次范围已与领星实时核对：{{ result.history.live_checked_at.replace("T", " ").slice(0, 19) }}，包含创建、作废和后续采购状态。
    </p>
    <div class="catalog-toolbar" :inert="locked || undefined">
      <SelectionBar
        v-if="selected.length"
        :count="selected.length"
        unit="个商品"
        @clear="updateSelected([])"
      >
        <el-button
          size="small"
          class="studio-primary"
          @click="addRows(selected)"
          >加入采购清单（{{ selected.length }}）</el-button
        >
      </SelectionBar>
      <template v-else
        ><span>勾选商品后统一加入采购清单</span
        ><el-button
          class="studio-ghost"
          :loading="loading"
          :disabled="props.busy"
          @click="
            updateSelected([]);
            refresh();
          "
          >刷新</el-button
        ></template
      >
    </div>
    <NoticeBar
      v-if="error"
      tone="danger"
      title="新品采购资料读取失败"
      :description="error"
      class="catalog-error"
    >
      <template #actions
        ><el-button class="studio-ghost" :loading="loading" :disabled="props.busy" @click="refresh"
          >重试</el-button
        ></template
      >
    </NoticeBar>
    <div
      v-loading="loading"
      class="catalog-table-wrap"
      :inert="locked || undefined"
    >
      <el-table
        :data="rows"
        :row-key="catalogPurchaseKey"
        class="studio-table catalog-table"
        stripe
        aria-label="新品采购商品"
      >
        <el-table-column width="48">
          <template #header
            ><el-checkbox
              :model-value="allVisibleSelected"
              :indeterminate="someVisibleSelected && !allVisibleSelected"
              :disabled="!visibleSelectable.length"
              aria-label="选择本页可采购商品"
              @change="selectPage(Boolean($event))"
          /></template>
          <template #default="{ row }"
            ><el-checkbox
              :model-value="selectedKeys.includes(catalogPurchaseKey(row))"
              :disabled="!canSelect(row)"
              :aria-label="`选择 ${row.local_sku}`"
              @change="selectRow(row, Boolean($event))"
          /></template>
        </el-table-column>
        <el-table-column label="SKU / 商品" min-width="270">
          <template #default="{ row }"
            ><div class="catalog-product">
              <img
                v-if="row.image_url"
                :src="localProductImage(row.image_url || '', true)"
                alt=""
                loading="lazy"
                referrerpolicy="no-referrer"
              />
              <div>
                <strong :title="row.local_sku">{{ row.local_sku }}</strong
                ><span :title="row.product_name || '品名未取得'">{{
                  row.product_name || "品名未取得"
                }}</span>
              </div>
            </div></template
          >
        </el-table-column>
        <el-table-column label="采购员" min-width="120">
          <template #default="{ row }">{{ row.purchaser || "未设置" }}</template>
        </el-table-column>
        <el-table-column label="录入领星时间" min-width="185">
          <template #default="{ row }">
            <time
              class="catalog-entry-time"
              :datetime="row.created_at || undefined"
              >{{ lingxingCreatedAt(row.created_at) }}</time
            >
          </template>
        </el-table-column>
        <el-table-column label="生命周期" min-width="100"
          ><template #default="{ row }"
            ><StatusBadge
              :tone="row.product_status === '待核对' ? 'warning' : 'neutral'"
              >{{ row.product_status }}</StatusBadge
            ></template
          ></el-table-column
        >
        <el-table-column label="首次采购状态" min-width="190"
          ><template #default="{ row }"
            ><StatusBadge :tone="statusTone(row)">{{
              statusLabel(row)
            }}</StatusBadge>
            <p
              v-if="row.hidden_history_exists"
              class="catalog-row-note"
              title="存在其他归属采购记录，明细不展示"
            >
              存在其他归属采购记录，明细不展示
            </p></template
          ></el-table-column
        >
        <el-table-column label="运营 / 登记" min-width="210"
          ><template #default="{ row }"
            ><span>{{ row.operator || "归属待核" }}</span>
            <p
              class="catalog-row-note"
              :class="canPurchase(row) ? 'catalog-verified' : 'catalog-pending'"
              :title="canPurchase(row) ? '注册身份已核实' : blockedReason(row)"
            >
              {{ canPurchase(row) ? "注册身份已核实" : blockedReason(row) }}
            </p></template
          ></el-table-column
        >
        <el-table-column label="链接" min-width="110"
          ><template #default="{ row }"
            ><span
              :class="row.has_offer ? 'catalog-verified' : 'catalog-muted'"
              >{{ row.has_offer ? "已有链接" : "未建链接" }}</span
            ></template
          ></el-table-column
        >
        <el-table-column label="操作" min-width="155"
          ><template #default="{ row }"
            ><el-button
              class="studio-ghost"
              :disabled="!canSelect(row)"
              @click="addRows([row])"
              >{{ isAdded(row) ? "已加入采购清单" : "加入采购清单" }}</el-button
            ></template
          ></el-table-column
        >
        <template #empty
          ><EmptyState
            size="compact"
            :title="
              loading
                ? '正在读取新品采购资料'
                : error
                  ? '资料暂未取得'
                  : '当前范围没有登记商品'
            "
            description="可调整运营、首次采购状态或SKU关键词；未完成注册或归属核实的商品暂不能加入。"
        /></template>
      </el-table>
    </div>
    <template #footer
      ><el-pagination
        v-if="result && result.total > 50"
        :current-page="page"
        :page-size="50"
        :total="result.total"
        layout="prev, pager, next"
        :disabled="locked"
        @current-change="
          page = $event;
          load();
        "
    /></template>
  </SectionCard>
</template>

<style scoped>
.catalog-intro {
  display: grid;
  gap: 12px;
  padding: 16px;
}
.catalog-intro > p {
  margin: 0;
  font-size: var(--text-reading);
  color: var(--ink-body);
  line-height: 1.7;
}
.catalog-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  justify-content: space-between;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.catalog-notice {
  margin: 0;
  font-size: var(--text-base);
  color: var(--ink-body);
  overflow-wrap: anywhere;
}
.catalog-as-of {
  padding: 0 16px 12px;
}
.catalog-toolbar {
  min-height: 48px;
  padding: 8px 16px;
  border-block: 1px solid var(--line);
}
.catalog-error {
  margin: 16px;
}
.catalog-table-wrap {
  min-width: 0;
  overflow-x: auto;
}
.catalog-table-wrap :deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
.catalog-table {
  /* Restore table text hierarchy beneath the workbench's strong-text overrides. */
  --ink-body: var(--ink-700);
  --ink-muted: var(--ink-600);
  --ink-faint: var(--ink-500);
  --el-fill-color-lighter: color-mix(
    in srgb,
    var(--surface-sunken) 45%,
    var(--surface-panel)
  );
}
html.dark .catalog-table {
  --ink-body: var(--ink-200);
  --ink-muted: var(--ink-400);
}
.catalog-table :deep(th.el-table__cell) {
  color: var(--ink-body);
  background: var(--surface-sunken);
}
.catalog-table :deep(td.el-table__cell) {
  padding: 8px 0;
  font-size: var(--text-reading);
}
.catalog-table :deep(td.el-table__cell .cell) {
  line-height: 1.4;
}
.catalog-product {
  display: flex;
  gap: 10px;
  align-items: center;
}
.catalog-product img {
  width: 36px;
  height: 36px;
  object-fit: contain;
  flex: none;
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
}
.catalog-product > div {
  display: grid;
  gap: 2px;
  min-width: 0;
  line-height: 1.25;
}
.catalog-product strong,
.catalog-product span {
  font-size: var(--text-base);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.catalog-product strong {
  color: var(--ink-strong);
}
.catalog-product span,
.catalog-entry-time,
.catalog-muted {
  color: var(--ink-muted);
}
.catalog-entry-time {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.catalog-row-note {
  margin: 2px 0 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.catalog-verified {
  color: var(--success-ink);
}
.catalog-pending {
  color: var(--warning-ink);
}
</style>
