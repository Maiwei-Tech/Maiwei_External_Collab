<script setup lang="ts">
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  ref,
  shallowRef,
  watch
} from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import { useUserStoreHook } from "@/store/modules/user";
import type { BetaAccess } from "@/api/listing-beta";
import type { RestockDetail } from "@/api/restock-board";
import {
  fetchOpsProductDetail,
  fetchOpsTerminal,
  type OpsProductRow,
  type OpsActionLog
} from "@/api/ops-terminal";
import {
  fetchTrackTask,
  lookupTrackTasks,
  type TrackTaskDetail,
  type TrackDecisionResult
} from "@/api/restock-tracking";
import {
  isExactProduct,
  mergeProductRows,
  matchingActionLogs
} from "../ops-terminal/model";
import { decisionStockMetrics } from "../ops-terminal/decision-stock-metrics";
import {
  readDispatchSummary,
  type DispatchSummary
} from "../ops-terminal/dispatch-summary";
import DecisionPanel from "../ops-terminal/components/DecisionPanel.vue";
import DailySalesChart from "../ops-terminal/components/DailySalesChart.vue";
import PurchaseLogistics from "../ops-terminal/components/PurchaseLogistics.vue";
import DecisionDialog from "../restock-tracking/DecisionDialog.vue";
import PurchaseDialog from "../restock-tracking/PurchaseDialog.vue";
import QuantityEvidence from "../restock-tracking/QuantityEvidence.vue";
import {
  canDecide,
  defaultDecision,
  decisionBlockedReason
} from "../restock-tracking/decision";
import { trackingReadError } from "../restock-tracking/copy";
import {
  sameOperationsOffer,
  singleTaskMatch,
  type OperationsIdentity
} from "./operations-context";

const props = defineProps<{
  identity: OperationsIdentity | null;
  access: BetaAccess;
  area: string;
  active: boolean;
}>();
const emit = defineEmits<{
  navigate: [area: string];
  "dirty-change": [dirty: boolean];
  "saving-change": [saving: boolean];
}>();
const user = useUserStoreHook();
const viewActive = ref(true);
const scope = computed(() =>
  JSON.stringify([user.username, props.identity, props.access])
);
const enabled = computed(
  () => props.active && viewActive.value && !!props.identity
);
const detail = shallowRef<RestockDetail | null>(null);
const row = shallowRef<OpsProductRow | null>(null);
const logs = ref<OpsActionLog[]>([]);
const factsError = ref("");
const snapshotError = ref("");
const factsLoading = ref(false);
const snapshotLoading = ref(false);
const factsScope = ref("");
const snapshotScope = ref("");
const task = shallowRef<TrackTaskDetail | null>(null);
const taskError = ref("");
const taskLoading = ref(false);
const taskScope = ref("");
const stock = shallowRef<DispatchSummary | null>(null);
const stockError = ref("");
const stockLoading = ref(false);
const stockScope = ref("");
const decisionOpen = ref(false);
const purchaseOpen = ref(false);
const decisionSaving = ref(false);
const taskRefreshPending = ref(false);
let factsSequence = 0,
  taskSequence = 0;
let stockSequence = 0;
let stockAbort: AbortController | null = null;
let taskAbort: AbortController | null = null;
const metrics = computed(() =>
  row.value
    ? decisionStockMetrics({
        ...row.value,
        currentShippingWarehouseQuantity: stock.value?.local ?? null,
        currentShippingWarehouseStatus:
          stock.value?.local == null
            ? "unknown"
            : stock.value.local > 0
              ? "available"
              : "unavailable",
        currentShippingSignedQuantity: stock.value?.signed ?? null,
        currentShippingReservedQuantity: stock.value?.reserved ?? null,
        currentShippingStockQuantity: stock.value?.available ?? null,
        currentShippingStockStatus:
          stock.value?.available == null
            ? "unknown"
            : stock.value.available > 0
              ? "available"
              : "unavailable",
        currentShippingStockCheckedAt: stock.value?.checkedAt ?? null,
        currentShippingStockReason:
          stockError.value || stock.value?.reason || "仓库当前净可用量尚未核实"
      })
    : []
);
const latestLog = computed(() => logs.value[0] || null);
const warehouseMetric = computed(() =>
  metrics.value.find(item => item.key === "warehouseBuying")
);
const factsReady = computed(
  () =>
    enabled.value &&
    factsScope.value === scope.value &&
    !factsError.value &&
    !factsLoading.value
);
const taskReady = computed(
  () =>
    enabled.value &&
    taskScope.value === scope.value &&
    !taskError.value &&
    !taskLoading.value
);
const purchaseIdentity = computed(() => ({
  sid: props.identity!.sid,
  asin: props.identity!.asin,
  seller_sku: props.identity!.sellerSku
}));
const originalProductUrl = computed(() => ({
  path: "/ops-terminal/product",
  query: { ...props.identity, returnPath: "/ops-terminal/index" }
}));
const originalTaskUrl = computed(() => ({
  path: "/restock-tracking/index",
  query: task.value
    ? { taskId: String(task.value.id) }
    : { store: props.identity?.shop }
}));
const number = (value: number | null | undefined) =>
  value == null ? "未取得" : value.toLocaleString("zh-CN");

function resetStock() {
  stockSequence++;
  stockAbort?.abort();
  stockLoading.value = false;
  stock.value = null;
  stockScope.value = stockError.value = "";
}

async function loadFacts() {
  if (!enabled.value || !props.access.operations) return;
  const request = ++factsSequence;
  const requested = scope.value;
  const identity = { ...props.identity! };
  factsLoading.value = snapshotLoading.value = true;
  factsScope.value = snapshotScope.value = "";
  detail.value = row.value = null;
  logs.value = [];
  resetStock();
  factsError.value = snapshotError.value = "";
  const current = () =>
    request === factsSequence && requested === scope.value && enabled.value;
  // The detail owns current facts; the original snapshot owns decisions and their revisions.
  let incoming: RestockDetail | null = null;
  let original: OpsProductRow | null = null;
  let publishedSource: OpsProductRow | null = null;
  let publishedDetail: RestockDetail | null = null;
  let history: OpsActionLog[] = [];
  function publish() {
    if (!current()) return;
    let chosen = original;
    if (incoming?.precision_product) {
      if (isExactProduct(incoming.precision_product, identity))
        chosen = incoming.precision_product;
      else {
        chosen = null;
        snapshotError.value = "精铺经营资料与当前商品不一致。";
      }
    }
    detail.value = incoming;
    logs.value = history.sort((a, b) => b.createdAt.localeCompare(a.createdAt));
    // A late history response must not remount an already editable precision row.
    if (chosen === publishedSource && incoming === publishedDetail) return;
    publishedSource = chosen;
    publishedDetail = incoming;
    // A's actual order-profit evidence supersedes old margin estimates.
    if (chosen && incoming) {
      const profit = incoming.profit_evidence;
      chosen = {
        ...chosen,
        monthProfit: profit?.available ? profit.profitCny : null,
        profitCny: profit?.available ? profit.unitProfitCny : null,
        marginSource: "order_profit_sync"
      };
      if (chosen.method?.includes("负毛利"))
        chosen = {
          ...chosen,
          method: "补货建议待复核（原估算负毛利）",
          suggestAir: undefined,
          suggestKahang: undefined,
          suggestSea: undefined,
          suggestTotal: undefined
        };
    }
    if (row.value !== chosen) resetStock();
    row.value = chosen;
  }
  const factsRequest = fetchOpsProductDetail(identity)
    .then(result => {
      if (!current()) return;
      if (
        sameOperationsOffer(
          {
            sid: result.sid,
            asin: result.asin,
            sellerSku: result.seller_sku,
            localSku: result.local_sku
          },
          identity
        )
      )
        incoming = result;
      else
        factsError.value = "经营详情与当前商品身份不一致，已停止展示和办理。";
      publish();
    })
    .catch(cause => {
      if (current()) factsError.value = trackingReadError(cause, "经营详情");
    })
    .finally(() => {
      if (current()) {
        factsLoading.value = false;
        factsScope.value = requested;
      }
    });
  const snapshotRequest = fetchOpsTerminal({
    shop: identity.shop,
    search: identity.sellerSku,
    action_asin: identity.asin,
    action_local_sku: identity.localSku || undefined,
    // A's single-product view uses full snapshot fields for its decision panel.
    limit: 500,
    include_history: true,
    include_grade_changes: false
  })
    .then(snapshot => {
      if (!current()) return;
      const matches = mergeProductRows(snapshot).filter(item =>
        isExactProduct(item, identity)
      );
      if (matches.length === 1) original = matches[0];
      else
        snapshotError.value = matches.length
          ? "原快照身份存在歧义，暂不能记录判断。"
          : "当前商品暂无完全匹配的经营快照。";
      if (original)
        history = matchingActionLogs(original, snapshot.actionLogs || []);
      publish();
    })
    .catch(cause => {
      if (current())
        snapshotError.value = trackingReadError(cause, "经营快照与判断记录");
    })
    .finally(() => {
      if (current()) {
        snapshotLoading.value = false;
        snapshotScope.value = requested;
      }
    });
  await Promise.all([factsRequest, snapshotRequest]);
}

async function loadStock() {
  if (!factsReady.value || !row.value || !props.access.operations) return;
  const request = ++stockSequence;
  const requested = scope.value;
  const target = row.value;
  stockAbort?.abort();
  stockAbort = new AbortController();
  stockLoading.value = true;
  stockScope.value = "";
  stock.value = null;
  stockError.value = "";
  const current = () =>
    request === stockSequence &&
    requested === scope.value &&
    enabled.value &&
    row.value === target;
  try {
    stock.value = null;
    const result = await readDispatchSummary(target, true, stockAbort.signal);
    if (current()) stock.value = result;
  } catch (cause) {
    if (current()) stockError.value = trackingReadError(cause, "仓库当前库存");
  } finally {
    if (current()) {
      stockLoading.value = false;
      stockScope.value = requested;
    }
  }
}

async function loadTask() {
  if (!enabled.value || !props.access.tracking) return;
  const request = ++taskSequence;
  const requested = scope.value;
  const identity = { ...props.identity! };
  taskAbort?.abort();
  taskAbort = new AbortController();
  task.value = null;
  taskScope.value = "";
  taskError.value = "";
  taskLoading.value = true;
  const current = () =>
    request === taskSequence && requested === scope.value && enabled.value;
  try {
    const result = await lookupTrackTasks(
      [
        {
          sid: identity.sid,
          asin: identity.asin,
          sellerSku: identity.sellerSku
        }
      ],
      taskAbort.signal
    );
    if (!current()) return;
    if (!result.ready)
      throw new Error("原任务数据尚未就绪，暂不能判断是否有任务。");
    const match = singleTaskMatch(result.items, identity);
    if (match) {
      const found = await fetchTrackTask(match.taskId);
      if (!current()) return;
      if (found.id !== match.taskId || !sameOperationsOffer(found, identity))
        throw new Error("原任务身份与当前商品不一致，已停止办理。");
      task.value = found;
    }
  } catch (cause) {
    if (current()) taskError.value = trackingReadError(cause, "原任务");
  } finally {
    if (current()) {
      taskLoading.value = false;
      taskScope.value = requested;
    }
  }
}

function invalidate() {
  factsSequence++;
  taskSequence++;
  taskAbort?.abort();
  stockSequence++;
  stockAbort?.abort();
  stockLoading.value = false;
  factsLoading.value = snapshotLoading.value = taskLoading.value = false;
}
watch(
  scope,
  () => {
    invalidate();
    detail.value = row.value = task.value = null;
    logs.value = [];
    factsScope.value = snapshotScope.value = taskScope.value = "";
    stock.value = null;
    stockScope.value = stockError.value = "";
    factsError.value = snapshotError.value = taskError.value = "";
    decisionOpen.value = purchaseOpen.value = false;
    emit("dirty-change", false);
  },
  { flush: "sync" }
);
watch(
  [enabled, () => props.area, scope],
  () => {
    if (!enabled.value) {
      invalidate();
      return;
    }
    if (
      ["diagnosis", "supply"].includes(props.area) &&
      (factsScope.value !== scope.value ||
        snapshotScope.value !== scope.value) &&
      !factsLoading.value &&
      !snapshotLoading.value
    )
      void loadFacts();
    if (
      props.area === "tasks" &&
      taskScope.value !== scope.value &&
      !taskLoading.value
    )
      void loadTask();
  },
  { immediate: true }
);
watch([enabled, () => props.area, factsReady, stockScope, row], () => {
  if (
    enabled.value &&
    props.area === "supply" &&
    factsReady.value &&
    stockScope.value !== scope.value &&
    !stockLoading.value
  )
    void loadStock();
});
async function savedDecision() {
  emit("dirty-change", false);
  await loadFacts();
  taskScope.value = "";
}
function settled(results: TrackDecisionResult[]) {
  if (results.some(result => result.ok)) {
    factsScope.value = "";
    taskRefreshPending.value = true;
  }
}
function closeTaskDialog() {
  decisionOpen.value = purchaseOpen.value = false;
  if (taskRefreshPending.value) {
    taskRefreshPending.value = false;
    void loadTask();
  }
}
function purchaseUpdated() {
  taskRefreshPending.value = true;
  factsScope.value = "";
}
watch([decisionOpen, purchaseOpen, decisionSaving], () =>
  emit(
    "saving-change",
    decisionOpen.value || purchaseOpen.value || decisionSaving.value
  )
);
onActivated(() => {
  viewActive.value = true;
});
onDeactivated(() => {
  viewActive.value = false;
  invalidate();
});
onBeforeUnmount(invalidate);
</script>

<template>
  <div class="operations-view">
    <SectionCard v-if="!identity">
      <EmptyState
        title="还不能定位经营商品"
        description="需要从原店铺目录取得 SID、ASIN 和 Seller SKU。请返回目录重新选择；不会用店铺编号或内部 SKU 猜测。"
      />
    </SectionCard>
    <template v-else>
      <div
        v-show="area === 'diagnosis' || area === 'supply'"
        class="operations-stack"
      >
        <SectionCard v-if="!access.operations">
          <EmptyState
            title="尚无产品经营访问权限"
            description="B 内测资格不会扩大业务权限。请由管理员在门户配置原产品经营菜单及店铺范围。"
          />
        </SectionCard>
        <template v-else>
          <div class="operations-toolbar">
            <span class="muted"
              >原产品经营 · {{ identity.shop }} · {{ identity.asin }}</span
            >
            <div class="actions">
              <el-button
                :loading="factsLoading || snapshotLoading"
                @click="loadFacts"
                >重新读取经营资料</el-button
              >
              <router-link :to="originalProductUrl" target="_blank"
                ><el-button>完整产品分析</el-button></router-link
              >
            </div>
          </div>
          <NoticeBar v-if="factsLoading" tone="info"
            >正在读取当前商品经营资料…</NoticeBar
          >
          <NoticeBar v-if="snapshotLoading" tone="info"
            >正在读取原运营判断与记录，经营事实取得后先展示。</NoticeBar
          >
          <NoticeBar v-if="factsError" tone="danger" role="alert">{{
            factsError
          }}</NoticeBar>
          <NoticeBar v-if="snapshotError" tone="warning">{{
            snapshotError
          }}</NoticeBar>
          <div v-show="factsReady" class="operations-stack">
            <template v-if="detail">
              <div v-show="area === 'diagnosis'" class="operations-stack">
                <SectionCard
                  title="先看问题，再决定做什么"
                  subtitle="沿用原产品经营诊断与数据口径"
                >
                  <div class="diagnosis-lines">
                    <div>
                      <span>库存与补货</span
                      ><strong>{{
                        detail.advice.stock || "依据尚未取得"
                      }}</strong
                      ><el-button @click="emit('navigate', 'supply')"
                        >看供应链路</el-button
                      >
                    </div>
                    <div>
                      <span>价格</span
                      ><strong>{{
                        detail.advice.price || "依据尚未取得"
                      }}</strong
                      ><el-button @click="emit('navigate', 'content')"
                        >看线上商品</el-button
                      >
                    </div>
                    <div>
                      <span>广告</span
                      ><strong>{{ detail.advice.ad || "依据尚未取得" }}</strong
                      ><router-link :to="originalProductUrl" target="_blank"
                        ><el-button>看完整证据</el-button></router-link
                      >
                    </div>
                  </div>
                </SectionCard>
                <MetricGrid>
                  <MetricCard
                    label="近 7 天销量"
                    :value="number(detail.sales_7d)"
                    unit="件"
                    caption="原产品经营逐日销量口径"
                  />
                  <MetricCard
                    label="近 30 天销量"
                    :value="number(detail.sales_30d)"
                    unit="件"
                    caption="当前店铺、ASIN、Seller SKU"
                  />
                  <MetricCard
                    label="实际利润"
                    :value="
                      number(
                        detail.profit_evidence?.available
                          ? detail.profit_evidence.profitCny
                          : null
                      )
                    "
                    unit="元"
                    :caption="
                      detail.profit_evidence?.note || '实际订单利润尚未取得'
                    "
                  />
                </MetricGrid>
                <SectionCard title="近 30 天销量与断货">
                  <DailySalesChart
                    v-if="area === 'diagnosis' && factsReady"
                    :sid="identity.sid"
                    :asin="identity.asin"
                    :seller-sku="identity.sellerSku"
                  />
                </SectionCard>
              </div>
              <div v-show="area === 'supply'" class="operations-stack">
                <SectionCard
                  title="库存供应，一条线核对"
                  subtitle="FBA → 在途 → 国内仓与采购 → 原任务"
                >
                  <template #extra
                    ><el-button
                      v-if="row"
                      :loading="stockLoading"
                      @click="loadStock"
                      >核对当前仓库库存</el-button
                    ></template
                  >
                  <NoticeBar v-if="stockError" tone="warning">{{
                    stockError
                  }}</NoticeBar>
                  <p v-if="stockLoading" class="muted">
                    正在核对仓库当前净可用量…
                  </p>
                  <MetricGrid v-if="metrics.length" plain>
                    <MetricCard
                      v-for="metric in metrics.filter(item =>
                        ['fba', 'transit'].includes(item.key)
                      )"
                      :key="metric.key"
                      :label="metric.label"
                      :value="metric.valueLabel"
                      :unit="metric.unit"
                      :caption="metric.caption"
                    />
                    <MetricCard
                      v-if="warehouseMetric?.parts"
                      label="国内仓净可用"
                      :value="number(warehouseMetric.parts.warehouse)"
                      unit="件"
                    />
                    <MetricCard
                      v-if="warehouseMetric?.parts"
                      label="采购中"
                      :value="number(warehouseMetric.parts.buying)"
                      :unit="warehouseMetric.parts.buyingUnit"
                    />
                  </MetricGrid>
                  <template v-else>
                    <MetricGrid plain>
                      <MetricCard
                        label="FBA 可售"
                        :value="
                          number(
                            detail.fba_total_available
                              ? detail.fba_breakdown?.sellable
                              : null
                          )
                        "
                        unit="件"
                        :caption="
                          detail.fba_scope?.inventory_pool_shared
                            ? '卖家共享库存池，不能当作本店独占'
                            : '原经营库存来源；预留另列'
                        "
                      />
                      <MetricCard
                        label="FBA 在途"
                        :value="
                          number(
                            detail.fba_total_available
                              ? detail.fba_inbound
                              : null
                          )
                        "
                        unit="件"
                        caption="已发货＋接收中，不含待发计划"
                      />
                      <MetricCard
                        label="国内仓"
                        :value="
                          number(
                            detail.local_qty_available ? detail.local_qty : null
                          )
                        "
                        unit="件"
                        :caption="
                          detail.local_qty_store_attribution
                            ? '按原店铺归属'
                            : '跨店共享证据，不是本店独占'
                        "
                      />
                    </MetricGrid>
                  </template>
                  <p v-if="warehouseMetric" class="muted">
                    {{ warehouseMetric.caption }}
                  </p>
                  <p class="muted">
                    {{ row?.inventoryEvidence?.note || "原经营库存证据" }}
                    <template v-if="row?.inventoryEvidence?.fetchedAt">
                      · 库存读取 {{ row.inventoryEvidence.fetchedAt }}</template
                    >
                    <template v-else-if="detail.fba_scope?.sync_time">
                      · 库存源同步 {{ detail.fba_scope.sync_time }}</template
                    >
                    <template v-else> · 库存源时间未返回</template>
                  </p>
                  <p v-if="row" class="muted">
                    仓库核对 {{ stock?.checkedAt || "未取得" }} · 建议快照
                    {{ row.snapshotDate || "未取得" }}
                  </p>
                  <div class="actions">
                    <el-button type="primary" @click="emit('navigate', 'tasks')"
                      >跟进原备货任务</el-button
                    ><router-link :to="originalProductUrl" target="_blank"
                      ><el-button>原采购与发货办理</el-button></router-link
                    >
                  </div>
                </SectionCard>
                <SectionCard title="国内采购与到仓物流">
                  <PurchaseLogistics
                    v-if="area === 'supply' && factsReady"
                    :identity="purchaseIdentity"
                  />
                </SectionCard>
                <SectionCard
                  title="发货与 FBA 接收证据"
                  :subtitle="
                    detail.shipping_scope?.offer_attribution === false
                      ? '店铺＋内部 SKU 共享记录；不能全部归因到当前 Seller SKU，数量不累加为库存。'
                      : '沿用原单据状态及核验说明'
                  "
                  flush
                >
                  <el-table
                    :data="detail.shipping.slice(0, 10)"
                    class="studio-table"
                  >
                    <el-table-column
                      prop="serial_number"
                      label="原单号"
                      min-width="170"
                    />
                    <el-table-column label="数量" width="100"
                      ><template #default="{ row: shipment }">{{
                        shipment.qty ?? "未记录"
                      }}</template></el-table-column
                    >
                    <el-table-column label="进度" min-width="160"
                      ><template #default="{ row: shipment }">{{
                        shipment.progress_label ||
                        shipment.status_label ||
                        "状态未核实"
                      }}</template></el-table-column
                    >
                    <el-table-column label="预计到达" min-width="145"
                      ><template #default="{ row: shipment }">{{
                        shipment.progress_eta || "未记录"
                      }}</template></el-table-column
                    >
                    <el-table-column label="依据" min-width="260"
                      ><template #default="{ row: shipment }">{{
                        shipment.progress_policy_note ||
                        "原单据记录，不等于 Amazon 回传"
                      }}</template></el-table-column
                    >
                  </el-table>
                  <p class="table-note">
                    展示原接口顺序前
                    {{ Math.min(10, detail.shipping.length) }} 条 / 共
                    {{ detail.shipping.length }} 条。完整记录见原产品分析。
                  </p>
                </SectionCard>
              </div>
            </template>
            <SectionCard
              v-if="row"
              v-show="area === 'diagnosis'"
              title="记录原运营判断"
              subtitle="保存到原经营记录；备货执行仍在原任务办理"
            >
              <div
                @input="emit('dirty-change', true)"
                @change="emit('dirty-change', true)"
              >
                <KeepAlive :max="1">
                  <DecisionPanel
                    v-if="area === 'diagnosis'"
                    :row="row"
                    :latest-log="latestLog"
                    actions-only
                    @saved="savedDecision"
                    @conflict="loadFacts"
                    @saving-change="decisionSaving = $event"
                  />
                </KeepAlive>
              </div>
            </SectionCard>
            <SectionCard
              v-if="logs.length"
              v-show="area === 'diagnosis'"
              title="已有判断与复核"
            >
              <ol class="event-list">
                <li v-for="log in logs.slice(0, 5)" :key="log.id">
                  <strong>{{ log.action }}</strong
                  ><span>{{ log.note || "未记录说明" }}</span
                  ><span class="muted"
                    >{{ log.createdBy }} · {{ log.createdAt
                    }}<template v-if="log.nextDate">
                      · 复核 {{ log.nextDate }}</template
                    ></span
                  >
                </li>
              </ol>
            </SectionCard>
          </div>
        </template>
      </div>
      <div v-show="area === 'tasks'" class="operations-stack">
        <SectionCard v-if="!access.tracking"
          ><EmptyState
            title="尚无备货跟踪访问权限"
            description="沿用原备货跟踪菜单、负责人及试点范围，请由管理员在门户设置。"
        /></SectionCard>
        <template v-else>
          <div class="operations-toolbar">
            <span class="muted">只关联当前商品已有的备货任务</span
            ><el-button :loading="taskLoading" @click="loadTask"
              >重新读取原任务</el-button
            >
          </div>
          <NoticeBar v-if="taskError" tone="danger" role="alert">{{
            taskError
          }}</NoticeBar>
          <SectionCard v-if="taskLoading"
            ><p>正在按店铺、ASIN、Seller SKU 查找原任务…</p></SectionCard
          >
          <SectionCard v-else-if="taskReady && !task"
            ><EmptyState
              title="当前范围内没有未关闭的备货任务"
              description="此结果仅限原备货跟踪权限及试点范围；B 不自动创建任务。原任务页可按 Seller SKU 搜索，并切换查看已关闭记录。"
            /><router-link :to="originalTaskUrl" target="_blank"
              ><el-button>查看原任务页</el-button></router-link
            ></SectionCard
          >
          <template v-if="taskReady && task">
            <SectionCard
              :title="`原任务 #${task.id} · ${task.productName || task.sellerSku}`"
            >
              <template #extra
                ><StatusBadge tone="neutral">{{
                  task.status
                }}</StatusBadge></template
              >
              <div class="task-facts">
                <span
                  >负责人 <strong>{{ task.owner || "未记录" }}</strong></span
                ><span
                  >下一责任方
                  <strong>{{ task.responsibility || "未记录" }}</strong></span
                ><span
                  >处理期限 <strong>{{ task.dueAt || "未记录" }}</strong></span
                ><span
                  >原版本 <strong>{{ task.version }}</strong></span
                >
              </div>
              <p>{{ task.openReason || "原任务未记录建立原因" }}</p>
              <div class="actions">
                <el-button
                  v-if="canDecide(task)"
                  type="primary"
                  @click="decisionOpen = true"
                  >处理原任务</el-button
                ><el-button
                  v-if="task.canManagePurchase"
                  @click="purchaseOpen = true"
                  >原采购办理与结果</el-button
                ><router-link :to="originalTaskUrl" target="_blank"
                  ><el-button>完整任务与发货跟进</el-button></router-link
                ><el-button @click="emit('navigate', 'supply')"
                  >返回供应依据</el-button
                >
              </div>
              <p v-if="!canDecide(task)" class="muted">
                {{ decisionBlockedReason(task) }}
              </p>
              <p v-if="task.decisionInfo" class="muted">
                已记录：{{ task.decision }} · {{ task.decisionInfo.reason
                }}<template v-if="task.decisionInfo.reviewDate">
                  · 复核日 {{ task.decisionInfo.reviewDate }}</template
                >
              </p>
            </SectionCard>
            <SectionCard title="原建议与数量依据"
              ><QuantityEvidence
                :evidence="task.quantityEvidence"
                :latest="task.latest"
            /></SectionCard>
            <SectionCard title="采购 → 发货 → 到货" flush>
              <el-table :data="task.links" class="studio-table"
                ><el-table-column
                  prop="type"
                  label="单据类型"
                  min-width="130" /><el-table-column
                  prop="key"
                  label="原单号"
                  min-width="180" /><el-table-column label="数量" width="100"
                  ><template #default="{ row: link }">{{
                    link.qty ?? "未记录"
                  }}</template></el-table-column
                ><el-table-column
                  prop="match"
                  label="关联依据"
                  min-width="180" /><el-table-column
                  prop="updatedAt"
                  label="原更新时间"
                  min-width="180"
              /></el-table>
              <p class="table-note">
                采购：{{ task.purchaseStage || "未记录" }} · 发货：{{
                  task.shipStage || "未记录"
                }}。关联单据不等于已完成。
              </p>
            </SectionCard>
            <SectionCard title="原任务处理记录"
              ><ol v-if="task.events.length" class="event-list">
                <li v-for="(event, index) in task.events" :key="index">
                  <strong
                    >{{ event.type === "开" ? "任务建立" : event.type
                    }}<template v-if="event.after?.decision">
                      · {{ event.after.decision }}</template
                    ></strong
                  ><span v-if="event.after?.status"
                    >{{ event.before?.status || "未记录" }} →
                    {{ event.after.status }}</span
                  ><span>{{
                    event.after?.reason ||
                    event.after?.decisionInfo?.reason ||
                    ""
                  }}</span
                  ><span class="muted"
                    >{{ event.actor || "操作者未记录" }} ·
                    {{ event.at || "时间未记录" }}</span
                  >
                </li>
              </ol>
              <p v-else>原任务暂无事件记录。</p></SectionCard
            >
          </template>
        </template>
      </div>
      <DecisionDialog
        v-if="decisionOpen && taskReady && task"
        :key="task.id"
        :tasks="[task]"
        :batch="false"
        :initial-action="defaultDecision(task)"
        @close="closeTaskDialog"
        @settled="settled"
        @reload="loadTask"
      />
      <PurchaseDialog
        v-if="purchaseOpen && taskReady && task?.canManagePurchase"
        :key="task.id"
        :task="task"
        @close="closeTaskDialog"
        @updated="purchaseUpdated"
      />
    </template>
  </div>
</template>

<style scoped lang="scss">
.operations-view,
.operations-stack {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.operations-toolbar,
.actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.operations-toolbar {
  justify-content: space-between;
}
.muted,
.table-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.table-note {
  padding: 12px 16px;
}
.diagnosis-lines > div {
  display: grid;
  grid-template-columns: 100px minmax(0, 1fr) auto;
  gap: 16px;
  align-items: center;
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
}
.diagnosis-lines > div:last-child {
  border-bottom: 0;
}
.diagnosis-lines span {
  color: var(--ink-muted);
}
.diagnosis-lines strong {
  font-size: var(--text-reading);
  font-weight: 500;
}
.task-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 16px 32px;
}
.task-facts span {
  color: var(--ink-muted);
}
.task-facts strong {
  display: block;
  color: var(--ink-strong);
  font-size: var(--text-reading);
  margin-top: 8px;
  overflow-wrap: anywhere;
}
.event-list {
  list-style: none;
  margin: 0;
  padding: 0;
}
.event-list li {
  display: grid;
  gap: 8px;
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
}
.event-list li:last-child {
  border-bottom: 0;
}
.operations-view :deep(.el-table) {
  max-width: 100%;
}
.operations-view :deep(.decision-panel) {
  max-height: none;
  overflow: visible;
}
@media (max-width: 640px) {
  .operations-view :deep(.portal-metric-grid.is-plain) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .operations-view
    :deep(
      .portal-metric-grid.is-plain > .portal-metric:last-child:nth-child(odd)
    ) {
    grid-column: 1 / -1;
  }
  .diagnosis-lines > div {
    grid-template-columns: minmax(0, 1fr);
    gap: 12px;
  }
  .diagnosis-lines .el-button {
    justify-self: start;
  }
  .task-facts {
    display: grid;
    grid-template-columns: 1fr 1fr;
  }
}
</style>
