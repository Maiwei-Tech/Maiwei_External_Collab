<script setup lang="ts">
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  ref,
  watch
} from "vue";
import { useRoute, useRouter } from "vue-router";
import { useUserStoreHook } from "@/store/modules/user";
import { usePurchaseCartHook } from "@/store/modules/purchaseCart";
import { useShippingCartHook } from "@/store/modules/shippingCart";
import SectionCard from "@/components/portal/SectionCard.vue";
import TodayRestockEvidence from "./TodayRestockEvidence.vue";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  getTodayRestock,
  type TodayRestockPage,
  type TodayRestockRow
} from "@/api/today-restock";
import type { OpsProductRow } from "@/api/ops-terminal";
import type { RestockSnapshotRisk } from "@/api/restock-snapshot";
import {
  snapshotDate,
  snapshotRiskOptions,
  snapshotRoute,
  snapshotCount
} from "../restock-snapshot-metrics";
import {
  todayRestockTask,
  todayRestockStage,
  normalizeTodayView
} from "../today-restock-model";
import { useRestockTracking } from "../useRestockTracking";
import { createPublicationCursor } from "../publication-cursor";

const props = defineProps<{ active: boolean }>();
const emit = defineEmits<{
  "open-purchase": [records: boolean];
  "open-shipping": [];
  "add-purchase": [rows: OpsProductRow[]];
  "add-shipping": [rows: OpsProductRow[]];
  analyze: [row: OpsProductRow];
  "scope-options": [scope: { operators: string[] }];
}>();
const route = useRoute();
const router = useRouter();
const user = useUserStoreHook();
const purchaseCart = usePurchaseCartHook();
const shippingCart = useShippingCartHook();
const data = ref<TodayRestockPage | null>(null);
const loading = ref(false);
const error = ref("");
const publication = createPublicationCursor();
const publicationChanged = ref(false);
const mountedActive = ref(true);
const selection = ref<number[]>([]);
const text = (value: unknown) => (typeof value === "string" ? value : "");
const positive = (value: unknown) =>
  Math.max(1, Math.floor(Number(text(value))) || 1);
const query = computed(() => ({
  date: snapshotDate(route.query.restockDate) || undefined,
  risk: (snapshotRiskOptions.find(
    item => item.risk === text(route.query.restockRisk)
  )?.risk || "pending") as RestockSnapshotRisk,
  shop: text(route.query.restockShop) || "all",
  operator: text(route.query.restockOperator) || "all",
  search: text(route.query.restockSearch).slice(0, 120),
  page: positive(route.query.restockPage),
  size: [25, 50, 100].includes(Number(route.query.restockSize))
    ? Number(route.query.restockSize)
    : 25
}));
const view = computed(() => normalizeTodayView(route.query.restockView));
const action = computed(() => text(route.query.restockAction) || "all");
const searchDraft = ref(query.value.search);
const requestKey = computed(() =>
  JSON.stringify([
    props.active,
    mountedActive.value,
    user.username,
    query.value
  ])
);
let sequence = 0;
let controller: AbortController | null = null;
function cancel() {
  sequence++;
  controller?.abort();
  controller = null;
  loading.value = false;
  selection.value = [];
}
async function refresh() {
  cancel();
  if (!props.active || !mountedActive.value || !user.username) return;
  const key = requestKey.value;
  const current = sequence;
  controller = new AbortController();
  loading.value = true;
  error.value = "";
  publicationChanged.value = false;
  data.value = null;
  emit("scope-options", { operators: [] });
  try {
    const pin = publication.params(
      JSON.stringify([user.username, query.value.date])
    );
    const result = await getTodayRestock(
      {
        ...query.value,
        date: pin.date || query.value.date,
        publication_version: pin.publication_version
      },
      controller.signal
    );
    if (current !== sequence || key !== requestKey.value) return;
    data.value = result;
    publication.accept(result);
    emit("scope-options", { operators: result.filterOptions.operators });
  } catch (cause: any) {
    if (current !== sequence || key !== requestKey.value) return;
    publicationChanged.value = cause?.response?.status === 409;
    error.value = publicationChanged.value
      ? "备货快照已重新发布，请刷新后从第一页查看。"
      : cause?.response?.status === 403
        ? "当前账号无备货访问权限。"
        : "备货数据加载失败，请重试。";
  } finally {
    if (current === sequence) loading.value = false;
  }
}
function reloadPublication() {
  publication.reset();
  if (query.value.page !== 1) void setQuery({ restockPage: 1 });
  else void refresh();
}
watch(requestKey, () => void refresh(), { immediate: true });
watch(
  () => query.value.search,
  value => {
    searchDraft.value = value;
  }
);
watch([view, action], () => {
  selection.value = [];
});
onActivated(() => {
  mountedActive.value = true;
});
onDeactivated(() => {
  mountedActive.value = false;
  cancel();
});
onBeforeUnmount(cancel);
defineExpose({ refresh: reloadPublication, loading });

async function setQuery(values: Record<string, string | number | undefined>) {
  await router.replace({
    path: route.path,
    query: {
      ...route.query,
      purchaseView: "today",
      restockPage: undefined,
      ...Object.fromEntries(
        Object.entries(values).map(([key, value]) => [
          key,
          value == null ? undefined : String(value)
        ])
      )
    }
  });
}
const rows = computed(() =>
  (data.value?.items || []).map(row => ({
    row,
    task: todayRestockTask(row, data.value?.operationsAllowed === true)
  }))
);
const tracking = useRestockTracking(() => ({
  enabled:
    props.active &&
    mountedActive.value &&
    router.hasRoute("RestockTracking") &&
    !loading.value &&
    data.value?.operationsAllowed === true,
  scope: JSON.stringify([user.username, query.value]),
  items: rows.value.map(({ row }) => ({
    sid: row.sid,
    asin: row.asin,
    sellerSku: row.sku
  }))
}));
const tracked = (row: TodayRestockRow) =>
  tracking.taskFor({ sid: row.sid, asin: row.asin, sellerSku: row.sku });
const stage = (item: (typeof rows.value)[number]) =>
  data.value?.operationsAllowed !== true
    ? "verify"
    : todayRestockStage(
        item.task,
        purchaseCart.contains(item.row) || shippingCart.contains(item.row),
        Boolean(tracked(item.row))
      );
const hasProgress = (item: (typeof rows.value)[number]) =>
  stage(item) === "progress";
const actionable = (item: (typeof rows.value)[number]) =>
  stage(item) === "actionable";
const needsVerify = (item: (typeof rows.value)[number]) =>
  stage(item) === "verify";
const viewOptions = computed(() => [
  { value: "all", label: "全部", count: rows.value.length },
  {
    value: "actionable",
    label: "可办理",
    count: rows.value.filter(actionable).length
  },
  {
    value: "verify",
    label: "待核实",
    count: rows.value.filter(needsVerify).length
  },
  {
    value: "progress",
    label: "办理进度",
    count: rows.value.filter(hasProgress).length
  }
]);
const displayed = computed(() =>
  rows.value
    .filter(
      item =>
        view.value === "all" ||
        (view.value === "actionable"
          ? actionable(item)
          : view.value === "verify"
            ? needsVerify(item)
            : hasProgress(item))
    )
    .filter(
      item =>
        view.value === "progress" ||
        view.value === "verify" ||
        action.value === "all" ||
        (action.value === "dispatch"
          ? item.task.canDispatch
          : action.value === "purchase"
            ? item.task.canPurchase
            : item.task.progress &&
              !item.task.canDispatch &&
              !item.task.canPurchase)
    )
);
const actionOptions = computed(() => [
  { value: "all", label: "全部动作" },
  { value: "dispatch", label: "发本地现货" },
  { value: "purchase", label: "新增采购" },
  { value: "followup", label: "跟进已有供应" }
]);
const urgentCount = computed(
  () =>
    rows.value.filter(item => item.task.tone === "danger" && !hasProgress(item))
      .length
);
function openProgress(row: TodayRestockRow) {
  const task = tracked(row);
  if (task && router.hasRoute("RestockTracking"))
    void router.push({
      name: "RestockTracking",
      query: { taskId: String(task.taskId) }
    });
  else analyze(row);
}
function nextAction(item: (typeof rows.value)[number]) {
  if (data.value?.isHistorical) return "只读核对";
  if (item.row.listingStatus === "0") return "核对上架状态";
  if (
    item.row.blockingReason ||
    /身份|归属/.test(item.row.operationBlockedReason || "")
  )
    return "核对商品身份";
  if (item.task.canPurchase || item.task.canDispatch)
    return item.task.label === "发现货" ? "发本地现货" : item.task.label;
  const status = tracked(item.row)?.status || "";
  if (/审批/.test(status)) return "跟进发货审批";
  if (/物流|签收/.test(status)) return "核对到货 / 签收";
  if ((item.task.buying ?? 0) > 0 || /采购/.test(status))
    return "确认采购到仓日期";
  return "核对库存与供应";
}
function supplyQuantity(label: string, quantity: number | null, unit = "件") {
  return quantity == null
    ? `${label}待核实`
    : `${label} ${quantity.toLocaleString("zh-CN")} ${unit}`;
}
const selectedPurchase = computed(() =>
  displayed.value
    .filter(
      item =>
        selection.value.includes(item.row.id) &&
        item.task.canPurchase &&
        !purchaseCart.contains(item.row)
    )
    .map(item => item.row)
);
const selectedShipping = computed(() =>
  displayed.value
    .filter(
      item =>
        selection.value.includes(item.row.id) &&
        item.task.canDispatch &&
        !shippingCart.contains(item.row)
    )
    .map(item => item.row)
);
const selectable = (item: (typeof rows.value)[number]) =>
  (item.task.canPurchase && !purchaseCart.contains(item.row)) ||
  (item.task.canDispatch && !shippingCart.contains(item.row));
const selectableRows = computed(() => displayed.value.filter(selectable));
const allSelected = computed(
  () =>
    selectableRows.value.length > 0 &&
    selectableRows.value.every(item => selection.value.includes(item.row.id))
);
function selectAll(value: unknown) {
  selection.value = value ? selectableRows.value.map(item => item.row.id) : [];
}
function selectRow(id: number, value: unknown) {
  selection.value = value
    ? [...new Set([...selection.value, id])]
    : selection.value.filter(item => item !== id);
}
function add(kind: "purchase" | "shipping", selected: TodayRestockRow[]) {
  if (loading.value || !props.active || !data.value?.operationsAllowed) return;
  const permitted = selected.filter(row =>
    rows.value.some(
      item =>
        item.row.id === row.id &&
        (kind === "purchase" ? item.task.canPurchase : item.task.canDispatch)
    )
  );
  if (!permitted.length) return;
  if (kind === "purchase") {
    emit("add-purchase", permitted);
    if (
      permitted.length === 1 &&
      todayRestockTask(permitted[0], true).manualPurchase
    )
      emit("open-purchase", false);
  } else
    emit(
      "add-shipping",
      permitted.map(row => {
        const task = todayRestockTask(row, true);
        return {
          ...row,
          cartQuantity: task.dispatchCartQuantity,
          ...(task.dispatchCartChannel
            ? { cartChannel: task.dispatchCartChannel }
            : {})
        };
      })
    );
  selection.value = [];
}
function analyze(row: TodayRestockRow) {
  if (row.sid && row.asin && row.sku) emit("analyze", row);
}
const emptyReason = computed(() =>
  data.value?.reason === "scope_empty"
    ? "当前账号没有可见备货店铺。"
    : !data.value?.available &&
        (query.value.shop !== "all" ||
          query.value.operator !== "all" ||
          query.value.search)
      ? "当前筛选没有匹配商品，请调整店铺、运营或关键词。"
      : "该日期暂无已发布备货快照，可切换最新数据重试。"
);
</script>

<template>
  <div class="today-restock" :aria-busy="loading">
    <NoticeBar
      v-if="data?.isHistorical"
      tone="warning"
      title="历史快照 · 只读核对"
    >
      {{ data.snapshotDate }}
      的建议仅供核对，不按当前数据重算，也不能加入办理清单。
      <template #actions
        ><el-button
          class="studio-ghost"
          @click="setQuery({ restockDate: undefined })"
          >切换最新数据</el-button
        ></template
      >
    </NoticeBar>
    <SectionCard class="today-brief">
      <div class="brief-main">
        <div>
          <h3>
            {{
              urgentCount
                ? `本页先处理 ${urgentCount} 项断货事项`
                : "我的今日备货"
            }}
          </h3>
          <p>
            {{ data?.snapshotDate || query.date || "最新已发布快照" }} ·
            当前筛选共 {{ snapshotCount(data?.pagination.total) }} 个商品行
          </p>
        </div>
        <div class="brief-progress">
          <strong
            >FBA 无可售 {{ snapshotCount(data?.summary.fbaZeroSku) }} 行</strong
          ><span>全筛选范围统计 · 商品行可能跨店重复</span>
        </div>
      </div>
    </SectionCard>
    <SectionCard flush>
      <div class="today-stages">
        <SegmentedControl
          :model-value="view"
          :options="viewOptions"
          aria-label="备货处理阶段"
          @update:model-value="
            setQuery({
              restockView: $event,
              restockPage: query.page,
              restockAction: undefined
            })
          "
        />
        <span>分类数量按本页 {{ rows.length }} 行统计 · 已断货优先</span>
        <button class="row-action" @click="emit('open-purchase', true)">
          采购提交记录
        </button>
      </div>
      <div class="today-filters">
        <SelectionBar
          v-if="selection.length"
          :count="selection.length"
          unit="行"
          @clear="selection = []"
        >
          <el-button
            v-if="selectedPurchase.length"
            class="studio-primary"
            @click="add('purchase', selectedPurchase)"
            >加入采购清单 {{ selectedPurchase.length }}</el-button
          >
          <el-button
            v-if="selectedShipping.length"
            :class="selectedPurchase.length ? 'studio-ghost' : 'studio-primary'"
            @click="add('shipping', selectedShipping)"
            >加入发货清单 {{ selectedShipping.length }}</el-button
          >
        </SelectionBar>
        <template v-else>
          <label
            >店铺<el-select
              :model-value="query.shop"
              aria-label="备货店铺"
              filterable
              @update:model-value="setQuery({ restockShop: $event })"
              ><el-option label="全部可见店铺" value="all" /><el-option
                v-for="name in data?.filterOptions.shops || []"
                :key="name"
                :label="name"
                :value="name" /></el-select
          ></label>
          <label
            >运营<el-select
              :model-value="query.operator"
              aria-label="备货运营"
              filterable
              @update:model-value="setQuery({ restockOperator: $event })"
              ><el-option label="全部可见运营" value="all" /><el-option
                v-for="name in data?.filterOptions.operators || []"
                :key="name"
                :label="name"
                :value="name" /></el-select
          ></label>
          <label class="today-search"
            >商品<el-input
              v-model="searchDraft"
              aria-label="搜索备货商品"
              maxlength="120"
              placeholder="SKU / ASIN / 品名"
              @keyup.enter="setQuery({ restockSearch: searchDraft.trim() })"
          /></label>
          <el-button
            class="studio-primary"
            @click="setQuery({ restockSearch: searchDraft.trim() })"
            >搜索</el-button
          >
          <el-button
            class="studio-ghost"
            @click="
              setQuery({
                restockShop: undefined,
                restockOperator: undefined,
                restockSearch: undefined,
                restockView: undefined,
                restockAction: undefined,
                restockRisk: undefined
              })
            "
            >重置筛选</el-button
          >
        </template>
      </div>
      <div
        v-if="view === 'all' || view === 'actionable'"
        class="action-filters"
      >
        <button
          v-for="option in actionOptions"
          :key="option.value"
          :aria-pressed="action === option.value"
          :class="{ active: action === option.value }"
          @click="
            setQuery({ restockAction: option.value, restockPage: query.page })
          "
        >
          {{ option.label }}
        </button>
      </div>
      <p class="queue-caption">
        {{
          view === "progress"
            ? "清单待核对不代表已提交；采购、物流进度不代表已到货。"
            : "按下一步动作办理；具体原因、库存及交期依据展开查看。"
        }}
      </p>
      <div v-if="query.risk !== 'pending'" class="queue-caption">
        来源分类：{{
          snapshotRiskOptions.find(item => item.risk === query.risk)?.label
        }}
        <button
          class="row-action"
          @click="setQuery({ restockRisk: undefined })"
        >
          查看全部待处理
        </button>
      </div>
      <div v-if="error" class="today-error" role="alert">
        {{ error }}
        <el-button
          class="studio-ghost"
          @click="publicationChanged ? reloadPublication() : refresh()"
          >{{ publicationChanged ? "刷新快照" : "重试" }}</el-button
        >
      </div>
      <div v-else-if="loading" class="today-loading" role="status">
        正在读取备货快照与建议…
      </div>
      <EmptyState
        v-else-if="!data?.available"
        title="备货快照暂不可用"
        :description="emptyReason"
      />
      <template v-else>
        <p v-if="!data.publicationVersion" class="queue-caption">
          此快照尚未提供发布版本；翻页期间如有重新生成，请刷新后核对。
        </p>
        <el-table
          ref="table"
          :data="displayed"
          row-key="row.id"
          class="studio-table today-table"
          :row-class-name="
            ({ row: item }) => (item.task.fba === 0 ? 'is-stockout' : '')
          "
        >
          <el-table-column width="36"
            ><template #header
              ><el-checkbox
                :model-value="allSelected"
                :disabled="!selectableRows.length"
                aria-label="选择本页可办理商品"
                @change="selectAll" /></template
            ><template #default="{ row: item }"
              ><el-checkbox
                :model-value="selection.includes(item.row.id)"
                :disabled="!selectable(item)"
                :aria-label="`选择 ${item.row.localSku} ${item.row.shop}`"
                @change="selectRow(item.row.id, $event)" /></template
          ></el-table-column>
          <el-table-column type="expand" width="32"
            ><template #default="{ row: item }"
              ><div class="row-evidence">
                <TodayRestockEvidence
                  v-if="active"
                  :key="item.row.id"
                  :row="item.row"
                  :historical="data.isHistorical"
                /></div></template
          ></el-table-column>
          <el-table-column label="商品 / 店铺" min-width="240"
            ><template #default="{ row: { row, task } }"
              ><div class="stack-cell">
                <div class="product-title">
                  <StatusBadge :tone="task.tone">{{
                    task.fba === 0
                      ? "已断货"
                      : task.tone === "warning"
                        ? "优先"
                        : "常规"
                  }}</StatusBadge
                  ><strong>{{
                    row.name || row.englishName || row.localSku
                  }}</strong>
                </div>
                <span>{{ row.shop }} · {{ row.operator || "运营待核" }}</span
                ><span
                  >{{ row.localSku }} · {{ row.asin }} · {{ row.sku }}</span
                >
              </div></template
            ></el-table-column
          >
          <el-table-column label="下一步动作" min-width="170"
            ><template #default="{ row: item }"
              ><div class="stack-cell">
                <strong>{{ nextAction(item) }}</strong>
              </div></template
            ></el-table-column
          >
          <el-table-column label="数量 / 供应" min-width="320"
            ><template #default="{ row: { task } }"
              ><div class="stack-cell">
                <strong v-if="task.canDispatch"
                  >发货 · {{ task.dispatchChannels }}</strong
                ><strong v-if="task.canPurchase && !task.manualPurchase"
                  >采购 · {{ task.purchaseChannels }}</strong
                ><span v-if="task.manualPurchase"
                  >原建议 0 件 · 补采量在清单填写</span
                ><span
                  title="FBA 数量单位为件；可售与预留来自备货快照，预留不代表即时可售；今日在途读取领星同步库存的已发在途与入库中，不含计划入库。"
                  >FBA（件）：可售 {{ snapshotCount(task.fba) }} · 预留
                  {{ snapshotCount(task.reserved) }} · 在途
                  {{ snapshotCount(task.transit) }}</span
                ><span
                  >{{ supplyQuantity("本地", task.warehouse) }} ·
                  {{
                    supplyQuantity("采购中", task.buying, task.buyingUnit)
                  }}</span
                >
              </div></template
            ></el-table-column
          >
          <el-table-column label="进度 / 时间" min-width="150"
            ><template #default="{ row: item }"
              ><div class="stack-cell">
                <strong>{{
                  purchaseCart.contains(item.row) ||
                  shippingCart.contains(item.row)
                    ? "清单待核对"
                    : tracked(item.row)?.status || item.task.due
                }}</strong>
              </div></template
            ></el-table-column
          >
          <el-table-column label="办理" width="150"
            ><template #default="{ row: item }"
              ><div class="row-actions">
                <button
                  v-if="purchaseCart.contains(item.row)"
                  class="row-action"
                  @click="emit('open-purchase', false)"
                >
                  核对采购草稿</button
                ><button
                  v-else-if="item.task.canPurchase"
                  class="row-action"
                  @click="add('purchase', [item.row])"
                >
                  {{ item.task.manualPurchase ? "核对补采" : "加入采购清单" }}
                </button>
                <button
                  v-if="shippingCart.contains(item.row)"
                  class="row-action"
                  @click="emit('open-shipping')"
                >
                  核对发货草稿</button
                ><button
                  v-else-if="item.task.canDispatch"
                  class="row-action"
                  @click="add('shipping', [item.row])"
                >
                  加入发货清单
                </button>
                <button
                  v-if="item.task.progress || tracked(item.row)"
                  class="row-action"
                  :disabled="!item.row.sid || !item.row.asin || !item.row.sku"
                  @click="openProgress(item.row)"
                >
                  {{
                    data.isHistorical
                      ? "查看当前跟进 →"
                      : (item.task.buying ?? 0) > 0
                        ? "查看采购"
                        : "查看跟进"
                  }}
                </button>
                <button
                  v-else
                  class="row-action"
                  :disabled="!item.row.sid || !item.row.asin || !item.row.sku"
                  @click="analyze(item.row)"
                >
                  {{
                    data.isHistorical
                      ? "查看当前分析 →"
                      : item.task.needsVerify
                        ? "核实 / 跟进 →"
                        : "查看分析 →"
                  }}
                </button>
              </div></template
            ></el-table-column
          >
          <template #empty
            ><EmptyState
              title="本页当前分类暂无商品"
              description="可切换办理分类、调整筛选或翻页查看。"
          /></template>
        </el-table>
        <p v-if="tracking.error.value" class="queue-caption">
          {{ tracking.error.value }}
        </p>
        <footer class="today-pagination">
          <span
            >第 {{ query.page }} 页 · 当前筛选 {{ data.pagination.total }} 行 ·
            分类筛选本页商品</span
          ><el-pagination
            :current-page="query.page"
            :page-size="query.size"
            :page-sizes="[25, 50, 100]"
            :total="data.pagination.total"
            layout="sizes, prev, pager, next"
            @current-change="setQuery({ restockPage: $event })"
            @size-change="setQuery({ restockSize: $event })"
          /><router-link
            v-if="data.snapshotDate"
            :to="snapshotRoute(data.snapshotDate, query.risk)"
            >查看快照明细 →</router-link
          >
        </footer>
      </template>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
.today-restock {
  display: grid;
  gap: 16px;
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-strong);
}

.brief-main {
  display: flex;
  gap: 24px;
  align-items: center;
  justify-content: space-between;
}

.brief-main h3 {
  margin: 0 0 8px;
  font-size: var(--text-lg);
}

.brief-main p {
  margin: 0;
  color: var(--ink-muted);
}

.brief-progress {
  display: flex;
  flex-direction: column;
  gap: 6px;
  text-align: right;
}

.brief-progress strong {
  font-size: var(--text-xl);
  color: var(--danger-ink);
}

.brief-progress span {
  color: var(--ink-muted);
}

.today-stages {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  align-items: center;
  padding: 16px;
  border-bottom: 1px solid var(--line);
}

.today-stages > span {
  margin-left: auto;
  color: var(--ink-muted);
}

.today-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  padding: 20px 16px 12px;
}

.today-filters label {
  display: flex;
  gap: 10px;
  align-items: center;
}

.today-filters :deep(.el-select) {
  width: 180px;
}

.today-search {
  flex: 1 1 250px;
}

.today-search :deep(.el-input) {
  flex: 1;
}

.action-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 0 16px;
}

.action-filters button {
  padding: 8px 12px;
  font: inherit;
  color: var(--ink-muted);
  cursor: pointer;
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-control);
}

.action-filters button.active {
  color: var(--brand-ink);
  background: var(--brand-bg);
  border-color: var(--brand-200);
}

.queue-caption {
  padding: 12px 16px;
  margin: 0;
  color: var(--ink-muted);
}

.stack-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.stack-cell > span {
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.product-title {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.row-actions {
  display: flex;
  flex-direction: column;
  gap: 4px;
  align-items: flex-start;
}

.row-action {
  padding: 5px 6px;
  font: inherit;
  font-weight: 600;
  color: var(--ink-muted);
  text-align: left;
  cursor: pointer;
  background: none;
  border: 0;
  border-radius: var(--radius-control);
}

.row-action:hover {
  color: var(--ink-strong);
  background: var(--surface-sunken);
}

.row-action:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.row-action:focus-visible,
.action-filters button:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}

.today-table :deep(.el-table__cell) {
  padding: 16px 0;
  font-size: var(--text-base);
  vertical-align: top;
  border-bottom-color: var(--line-strong);
}

.today-table :deep(.cell) {
  line-height: 1.6;
}

.today-table :deep(.el-table__cell:first-child .cell) {
  padding: 0 8px;
  text-overflow: clip;
}

.today-table :deep(.is-stockout) {
  --el-table-tr-bg-color: color-mix(
    in srgb,
    var(--danger-bg) 25%,
    var(--surface-panel)
  );
}

.today-table :deep(tbody tr + tr > td) {
  border-top: 5px solid var(--surface-panel);
}

.today-table :deep(.is-stockout td:first-child) {
  box-shadow: inset 3px 0 var(--danger);
}

.today-table :deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}

.row-evidence {
  padding: 20px 28px;
  background: var(--surface-sunken);
}

.today-pagination {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 16px;
  color: var(--ink-muted);
}

.today-loading,
.today-error {
  padding: 32px 20px;
}

.today-error {
  color: var(--danger-ink);
}

@media (width <= 760px) {
  .brief-main {
    flex-direction: column;
    gap: 12px;
    align-items: flex-start;
  }

  .brief-progress {
    text-align: left;
  }

  .today-filters label {
    width: 100%;
  }

  .today-filters :deep(.el-select) {
    flex: 1;
    width: auto;
  }

  .today-stages > span {
    margin-left: 0;
  }
}
</style>
