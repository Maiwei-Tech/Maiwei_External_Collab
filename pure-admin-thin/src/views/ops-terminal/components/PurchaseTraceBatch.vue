<script setup lang="ts">
import { computed, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { useUserStoreHook } from "@/store/modules/user";
import type { OpsProductRow } from "@/api/ops-terminal";
import {
  executePurchaseTraceBatch,
  previewPurchaseTraceBatch,
  purchaseTraceBatchSource,
  purchaseTraceShopTargets,
  readPurchaseTraceBatch,
  retryPurchaseTraceBatch,
  type PurchaseAction,
  type PurchaseTraceBatchPreview,
  type PurchaseTraceBatchSource,
  type TraceResult
} from "@/api/purchase-actions";
import {
  assertTraceBatchAction,
  freezeTraceTargets,
  runTraceBatches,
  traceActionComplete,
  traceActionCanContinue,
  traceActionUnresolved,
  traceBatchStorageKey,
  traceBatchErrorMessage,
  traceOrderEligible,
  traceTargetsMatch,
  type TraceBatchTarget
} from "../purchase-trace-batch";
import PurchaseTraceHistory from "./PurchaseTraceHistory.vue";

const props = defineProps<{ refreshQueue: () => Promise<void> }>();
const emit = defineEmits<{ "busy-change": [value: boolean] }>();
const userStore = useUserStoreHook();
const drawer = ref(false);
const busy = ref(false);
const owner = ref("");
const targets = ref<readonly TraceBatchTarget[]>([]);
const source = ref<PurchaseTraceBatchSource | null>(null);
type TraceProduct = { sku: string; product_name: string | null };
const productOrders = ref<Array<{ order_sn: string; products: TraceProduct[] }>>([]);
const selected = ref<string[]>([]);
const manifest = ref<PurchaseTraceBatchPreview | null>(null);
const actions = ref<PurchaseAction[]>([]);
const phase = ref<"selection" | "ready" | "running" | "done" | "paused">(
  "selection"
);
const error = ref("");
const progress = ref("");
const scopeShop = ref("");
const queryingKey = ref("");
const queryKeys = ref<string[]>([]);
const receiverTels = ref<Record<string, string>>({});
const verificationRequests = new Map<string, string>();
let generation = 0;
let previewRequestId = "";
let recoveringIds: string[] = [];
const active = (version: number) =>
  generation === version && drawer.value && owner.value === userStore.username;
const requestTargets = () =>
  targets.value.map(({ sid, asin, seller_sku }) => ({ sid, asin, seller_sku }));
const storageKey = () => traceBatchStorageKey(owner.value, targets.value);
const eligible = computed(() =>
  (source.value?.orders || []).filter(traceOrderEligible)
);
const allSelected = computed({
  get: () =>
    eligible.value.length > 0 &&
    eligible.value.every(order => selected.value.includes(order.order_sn)),
  set: value => {
    if (!busy.value)
      selected.value = value ? eligible.value.map(order => order.order_sn) : [];
  }
});
const partiallySelected = computed(
  () => selected.value.length > 0 && !allSelected.value
);
const results = computed(() =>
  actions.value.flatMap((action, batch) =>
    (action.payload.tracks || []).map((track, index) => ({
      key: `${action.id}:${index}`,
      batch,
      index,
      actionStatus: action.status,
      track,
      products: productsForOrders(track.order_sns),
      result:
        (action.result[String(index)] as TraceResult | undefined) ||
        track.cached
    }))
  )
);
type ResultRow = (typeof results.value)[number];
const displayProgress = computed(() => {
  if (phase.value !== "running" || !queryKeys.value.length) return progress.value;
  const returned = results.value.filter(row => queryKeys.value.includes(row.key) &&
    ["signed", "warehouse_received", "not_confirmed", "unavailable"].includes(
      (actions.value[row.batch].result[String(row.index)] as TraceResult | undefined)?.status || ""
    )).length;
  return `本次核查已返回 ${returned}/${queryKeys.value.length} 个运单 · ${progress.value}`;
});
const remainingCount = computed(() => results.value.filter(row =>
  !(String(row.index) in actions.value[row.batch].result)
).length);
const canContinue = computed(() => phase.value === "paused" && remainingCount.value > 0 &&
  allBatchesLoaded() && actions.value.every(traceActionCanContinue));

function allBatchesLoaded() {
  return !recoveringIds.length || (recoveringIds.length === actions.value.length &&
    recoveringIds.every((id, index) => actions.value[index].id === id));
}

function clearCompletedVerifications(action: PurchaseAction) {
  if (traceActionUnresolved(action)) return;
  (action.payload.tracks || []).forEach((_track, index) => {
    const key = `${action.id}:${index}`;
    const outcome = action.result[String(index)] as TraceResult | undefined;
    if (outcome?.verification_request_id === verificationRequests.get(key))
      verificationRequests.delete(key);
  });
}

function canRetryPhone(row: ResultRow) {
  const action = actions.value[row.batch];
  if (!allBatchesLoaded() || !action || row.key !== `${action.id}:${row.index}` ||
    ["failed", "error"].includes(action.status) || traceActionUnresolved(action)) return false;
  const outcome = action.result[String(row.index)] as TraceResult | undefined;
  return outcome?.status === "unavailable" && outcome.error_kind === "phone_verification";
}

function saveRecovery() {
  recoveringIds = actions.value.map(action => action.id);
  sessionStorage.setItem(storageKey(), JSON.stringify({
    ids: recoveringIds, product_orders: productOrders.value
  }));
}

async function retryPhone(row: ResultRow) {
  if (busy.value || !canRetryPhone(row)) return;
  const receiverTel = (receiverTels.value[row.key] || "").trim();
  if (receiverTel && !/^(?:[0-9]{4}|1[0-9]{10})$/.test(receiverTel)) {
    error.value = "请输入11位收件手机号或后四位";
    return;
  }
  const action = actions.value[row.batch];
  const version = generation;
  const requestId = verificationRequests.get(row.key) || crypto.randomUUID();
  verificationRequests.set(row.key, requestId);
  busy.value = true;
  error.value = "";
  const update = (value: PurchaseAction) => {
    assertTraceBatchAction(value, targets.value);
    if (value.id !== action.id) throw new Error("核查结果不一致，请读取已保存结果。");
    actions.value[row.batch] = value;
    const outcome = value.result[String(row.index)] as TraceResult | undefined;
    clearCompletedVerifications(value);
    if (actions.value.every(traceActionComplete)) {
      phase.value = "done";
      sessionStorage.removeItem(storageKey());
      recoveringIds = [];
    } else phase.value = "paused";
    return outcome;
  };
  try {
    saveRecovery();
    const value = await retryPurchaseTraceBatch(action.id, row.index, {
      ...(receiverTel ? { receiver_tel: receiverTel } : {}),
      request_id: requestId,
      expected_attempt: row.result?.verification_attempt ?? 0
    });
    if (!active(version)) return;
    const outcome = update(value);
    error.value = outcome?.error_message || "";
    progress.value = canContinue.value ? "本单已更新，可继续核查剩余运单。" : "已读取本单核查结果。";
    await props.refreshQueue();
  } catch (e) {
    if (!active(version)) return;
    error.value = message(e);
    try {
      const value = await readPurchaseTraceBatch(action.id);
      if (active(version)) update(value);
    } catch {
      // Recover by the original ID; never repeat a paid request automatically.
    }
  } finally {
    if (active(version)) {
      delete receiverTels.value[row.key];
      busy.value = false;
    }
  }
}
function restoreProductOrders(value: unknown) {
  if (!Array.isArray(value)) return [];
  return value.filter(order => typeof order?.order_sn === "string" && Array.isArray(order.products))
    .map(order => ({
      order_sn: order.order_sn as string,
      products: order.products.filter(product => typeof product?.sku === "string")
        .map(product => ({
          sku: product.sku as string,
          product_name: typeof product.product_name === "string" ? product.product_name : null
        })) as TraceProduct[]
    }));
}
function productsForOrders(orderSns: string[]) {
  const products = new Map<string, TraceProduct>();
  for (const order of productOrders.value) {
    if (!orderSns.includes(order.order_sn)) continue;
    for (const product of order.products) {
      if (!products.get(product.sku)?.product_name) products.set(product.sku, product);
    }
  }
  return [...products.values()];
}
const skipped = computed(() => {
  const items = [
    ...(source.value?.skipped || []),
    ...actions.value.flatMap(action => action.payload.skipped || [])
  ];
  return [
    ...new Map(
      items.map(item => [`${item.order_sn}:${item.reason}`, item])
    ).values()
  ];
});
const signedCount = computed(
  () =>
    new Set(
      results.value
        .filter(row =>
          ["signed", "warehouse_received"].includes(row.result?.status || "")
        )
        .map(row => row.track.key)
    ).size
);
const skippedCount = computed(
  () =>
    new Set(
      results.value
        .filter(row => row.result?.status === "skipped")
        .map(row => row.track.key)
    ).size
);
const failedCount = computed(
  () => new Set(results.value
    .filter(row => row.result?.status === "unavailable")
    .map(row => row.track.key)).size
);
const message = (e: unknown) => {
  return traceBatchErrorMessage(e);
};
const statusLabel = (result?: TraceResult | null, actionStatus?: string, key?: string) => {
  const status = result?.status;
  const label = ({
    signed: "物流已签收",
    warehouse_received: "仓库已签收",
    not_confirmed: "尚未签收",
    unavailable: "查询失败",
    failed: "查询失败",
    error: "查询失败",
    running: "结果待核",
    unknown: "结果待核",
    skipped: "未查询"
  })[status || ""];
  if (label) return label;
  if (result?.error_kind || result?.error_message) return "查询失败";
  if (result || ["running", "unknown"].includes(actionStatus || "")) return "结果待核";
  if (phase.value === "running" && key && key === queryingKey.value) return "查询中";
  if (phase.value === "paused") return "未查询（批次已暂停）";
  return phase.value === "done" ? "未查询" : "待查询";
};
const dateText = (value?: string | null) =>
  value?.replace("T", " ").slice(0, 19) || "时间未提供";

function resetPreview() {
  if (
    busy.value ||
    phase.value === "running" ||
    phase.value === "paused" ||
    phase.value === "done"
  )
    return;
  manifest.value = null;
  actions.value = [];
  phase.value = "selection";
  previewRequestId = "";
  error.value = "";
}
watch(selected, resetPreview, { deep: true, flush: "sync" });

function toggleOrder(orderSn: string, checked: boolean) {
  if (
    busy.value ||
    phase.value !== "selection" ||
    !eligible.value.some(order => order.order_sn === orderSn)
  )
    return;
  selected.value = checked
    ? [...new Set([...selected.value, orderSn])]
    : selected.value.filter(sn => sn !== orderSn);
}

function onOrderRowClick(
  row: PurchaseTraceBatchSource["orders"][number],
  _column: unknown,
  event: MouseEvent
) {
  if ((event.target as Element | null)?.closest(
    "a, button, input, label, select, textarea, details, summary, .el-checkbox, [role='button'], [role='checkbox'], [role='link'], [contenteditable='true']"
  )) return;
  toggleOrder(row.order_sn, !selected.value.includes(row.order_sn));
}

function orderRowClass({ row }: { row: PurchaseTraceBatchSource["orders"][number] }) {
  return [
    !busy.value && traceOrderEligible(row) ? "is-selectable" : "",
    selected.value.includes(row.order_sn) ? "is-picked" : ""
  ].join(" ");
}

async function loadSource(version: number) {
  const data = await purchaseTraceBatchSource(requestTargets());
  if (!active(version)) return;
  if (
    data.selected_count !== targets.value.length ||
    !traceTargetsMatch(targets.value, data.targets)
  )
    throw new Error("商品关联已变化，请刷新页面后重新勾选。");
  source.value = data;
  productOrders.value = restoreProductOrders(data.orders);
  selected.value = data.orders
    .filter(traceOrderEligible)
    .map(order => order.order_sn);
}

async function restoreIds(ids: string[], version: number) {
  const restored: PurchaseAction[] = [];
  for (const id of ids) {
    const action = await readPurchaseTraceBatch(id);
    if (!active(version)) return;
    assertTraceBatchAction(action, targets.value);
    clearCompletedVerifications(action);
    restored.push(action);
    actions.value = restored.slice();
  }
  if (restored.every(traceActionComplete)) {
    phase.value = "done";
    progress.value = "已读取本批保存结果。";
    sessionStorage.removeItem(storageKey());
    recoveringIds = [];
  } else {
    phase.value = "paused";
    error.value = restored.some(traceActionUnresolved)
      ? "部分查询结果待核，请勿重新发起。"
      : "本批已暂停；已保存结果不会重新查询。";
  }
}

async function open(rows: Array<Pick<OpsProductRow, "sid" | "asin" | "sku" | "localSku">>, shopName = "") {
  stop();
  scopeShop.value = shopName;
  drawer.value = true;
  owner.value = userStore.username;
  const version = generation;
  busy.value = true;
  try {
    targets.value = freezeTraceTargets(rows);
    if (!owner.value) throw new Error("登录状态已变化，请重新登录。");
    const saved = sessionStorage.getItem(storageKey());
    if (saved) {
      const data = JSON.parse(saved);
      if (
        !Array.isArray(data.ids) ||
        !data.ids.length ||
        !data.ids.every((id: unknown) => typeof id === "string" && id)
      )
        throw new Error("恢复记录不完整，请联系管理员核查原结果。");
      recoveringIds = data.ids;
      productOrders.value = restoreProductOrders(data.product_orders);
      phase.value = "paused";
      await restoreIds(recoveringIds, version);
    } else await loadSource(version);
  } catch (e) {
    if (active(version)) error.value = message(e);
  } finally {
    if (active(version)) busy.value = false;
  }
}
async function openShop(shop: string, operator: string, options?: import("@/api/purchase-actions").PurchaseTraceShopScope) {
  if (busy.value) return;
  stop(); drawer.value = true; owner.value = userStore.username;
  const version = generation;
  busy.value = true;
  progress.value = `正在读取 ${shop} 的全部商品，不受关键词及分页限制。`;
  try {
    const scope = await purchaseTraceShopTargets(shop, operator, options);
    if (!active(version)) return;
    if (!scope.targets.length) throw new Error("所选店铺暂无已配对的有效商品链接。");
    await open(scope.targets.map(item => ({ sid: item.sid, asin: item.asin, sku: item.seller_sku, localSku: item.local_sku })), scope.shop);
  } catch (e) { if (active(version)) error.value = message(e); }
  finally { if (active(version)) busy.value = false; }
}

defineExpose({ open, openShop });

async function preview() {
  if (
    busy.value ||
    !source.value ||
    !selected.value.length ||
    phase.value !== "selection"
  )
    return;
  if (selected.value.length > 500) {
    error.value = "本次最多核查500个采购单，请减少勾选后预览。";
    return;
  }
  const version = generation;
  busy.value = true;
  error.value = "";
  try {
    previewRequestId ||= crypto.randomUUID();
    const data = await previewPurchaseTraceBatch({
      targets: requestTargets(),
      order_sns: [...selected.value],
      request_id: previewRequestId
    });
    if (!active(version)) return;
    if (
      data.selected_count !== targets.value.length ||
      data.order_count !== new Set(selected.value).size ||
      !Number.isSafeInteger(data.query_count) ||
      data.query_count < 0 ||
      !Number.isSafeInteger(data.track_count) ||
      data.track_count < 0 ||
      !data.actions.length
    )
      throw new Error("预览范围或查询次数不一致，请重新读取采购单。");
    data.actions.forEach(action =>
      assertTraceBatchAction(action, targets.value)
    );
    if (
      data.actions.some(action =>
        action.payload.order_sns?.some(sn => !selected.value.includes(sn))
      )
    )
      throw new Error("预览包含未勾选采购单，请重新读取。");
    manifest.value = data;
    actions.value = data.actions;
    phase.value = "ready";
  } catch (e) {
    if (active(version)) error.value = message(e);
  } finally {
    if (active(version)) busy.value = false;
  }
}

async function execute() {
  if (
    busy.value ||
    phase.value !== "ready" ||
    !manifest.value ||
    !actions.value.length ||
    (manifest.value.query_count > 0 && !manifest.value.enabled)
  )
    return;
  await runActions();
}

async function continueRemaining() {
  if (busy.value || !canContinue.value) return;
  await runActions();
}

async function runActions() {
  const version = generation;
  busy.value = true;
  error.value = "";
  try {
    saveRecovery();
    queryKeys.value = results.value.filter(row => row.track.can_query &&
      !(String(row.index) in actions.value[row.batch].result)).map(row => row.key);
    queryingKey.value = "";
    phase.value = "running";
    const result = await runTraceBatches({
      actions: actions.value,
      targets: targets.value,
      active: () => active(version),
      execute: executePurchaseTraceBatch,
      read: readPurchaseTraceBatch,
      progress: (batch, track, stage) => {
        queryingKey.value = stage === "query" ? `${actions.value[batch].id}:${track}` : "";
        if (stage === "refresh") {
          progress.value = actions.value.every(traceActionComplete)
            ? "物流核查已结束，正在更新页面数据。"
            : "本批物流核查已结束，正在更新页面数据。";
        } else if (stage === "reuse") {
          progress.value = "正在读取已查询记录，不重复收费查询。";
        } else {
          const current = actions.value[batch].payload.tracks![track];
          progress.value = `正在查询：${current.company} ${current.tracking}`;
        }
      },
      updated: value => {
        actions.value = value;
      },
      refresh: async () => {
        if (active(version)) await props.refreshQueue();
      }
    });
    if (!active(version)) return;
    phase.value = result.complete ? "done" : "paused";
    error.value = result.error;
    if (result.complete) {
      sessionStorage.removeItem(storageKey());
      recoveringIds = [];
      progress.value = "本批处理结束，请核对逐单结果及更新后的可发量。";
    }
  } catch (e) {
    if (active(version)) {
      if (phase.value !== "ready") phase.value = "paused";
      error.value = message(e);
    }
  } finally {
    if (active(version)) busy.value = false;
  }
}

async function readSaved() {
  if (busy.value || !recoveringIds.length) return;
  const version = generation;
  busy.value = true;
  error.value = "";
  try {
    await restoreIds(recoveringIds, version);
    if (active(version)) await props.refreshQueue();
  } catch (e) {
    if (active(version)) error.value = message(e);
  } finally {
    if (active(version)) busy.value = false;
  }
}

async function newSelection() {
  if (busy.value || (phase.value === "paused" && !canContinue.value)) return;
  const version = generation;
  sessionStorage.removeItem(storageKey());
  recoveringIds = [];
  receiverTels.value = {};
  verificationRequests.clear();
  phase.value = "selection";
  actions.value = [];
  manifest.value = null;
  previewRequestId = "";
  progress.value = "";
  busy.value = true;
  try {
    await loadSource(version);
  } catch (e) {
    if (active(version)) error.value = message(e);
  } finally {
    if (active(version)) busy.value = false;
  }
}

function stop() {
  generation++;
  drawer.value = false;
  busy.value = false;
  source.value = null;
  scopeShop.value = "";
  productOrders.value = [];
  targets.value = [];
  selected.value = [];
  manifest.value = null;
  actions.value = [];
  error.value = "";
  progress.value = "";
  queryingKey.value = "";
  queryKeys.value = [];
  receiverTels.value = {};
  verificationRequests.clear();
  phase.value = "selection";
  previewRequestId = "";
  recoveringIds = [];
}
watch(() => userStore.username, stop, { flush: "sync" });
watch(drawer, visible => {
  if (!visible) stop();
});
watch(busy, value => emit("busy-change", value), { flush: "sync" });
onBeforeUnmount(stop);
onDeactivated(stop);
</script>

<template>
  <el-drawer
    v-model="drawer"
    append-to-body
    class="studio-drawer"
    title="核查采购物流"
    size="min(1080px, calc(100vw - 24px))"
    :close-on-click-modal="!busy"
    :close-on-press-escape="!busy"
    :show-close="!busy"
  >
    <div class="trace-batch" :aria-busy="busy">
      <p v-if="scopeShop">{{ scopeShop }} · 全店 {{ targets.length }} 个商品 · 不受关键词和分页限制，仅核查关联的未入库采购</p>
      <p v-else>本次勾选 {{ targets.length }} 个商品 · 仅核查关联采购单</p>
      <p v-if="error" class="trace-error" role="alert">{{ error }}</p>
      <p v-if="progress" role="status">{{ displayProgress }}</p>
      <template v-if="phase === 'selection' && source">
        <div class="trace-selection">
          <el-checkbox
            v-model="allSelected"
            :indeterminate="partiallySelected"
            :disabled="busy || !eligible.length"
            >全选可核查</el-checkbox
          >
          <el-button
            class="studio-ghost"
            size="small"
            :disabled="busy || !selected.length"
            @click="selected = []"
            >清空</el-button
          >
          <span>
            已选 {{ selected.length }} 单 · 未签收两小时内复用，已签收永久复用
          </span>
        </div>
        <el-table
          :data="source.orders"
          class="studio-table trace-selection-table"
          max-height="440"
          :inert="busy || undefined"
          :row-class-name="orderRowClass"
          @row-click="onOrderRowClick"
        >
          <el-table-column width="48">
            <template #default="{ row }"
              ><el-checkbox
                :model-value="selected.includes(row.order_sn)"
                :disabled="busy || !traceOrderEligible(row)"
                :aria-label="`选择采购单 ${row.order_sn}`"
                @change="toggleOrder(row.order_sn, Boolean($event))"
            /></template>
          </el-table-column>
          <el-table-column label="采购单 / 下单时间" min-width="180"
            ><template #default="{ row }"
              ><strong>{{ row.order_sn }}</strong>
              <div :title="row.order_time || ''">
                {{ dateText(row.order_time) }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="商品 / 待入库" min-width="210"
            ><template #default="{ row }"
              ><div v-for="product in row.products" :key="product.sku" class="trace-product">
                <div class="trace-product-name" :title="product.product_name || '品名未提供'">
                  {{ product.product_name || "品名未提供" }}
                </div>
                <div>{{ product.sku }} · 待入库 {{ product.pending ?? "待核" }} 件</div>
              </div></template
            ></el-table-column
          >
          <el-table-column label="物流 / 签收" min-width="330"
            ><template #default="{ row }">
              <div
                v-for="log in row.logistics"
                :key="`${log.company}:${log.tracking}`"
                class="trace-track"
              >
                <span
                  >{{ log.company || "承运商待核" }}
                  {{ log.tracking || "无运单" }}</span
                >
                <span>{{
                  log.reason ||
                  (log.cached
                    ? statusLabel(log.cached)
                    : log.can_query
                      ? "待核查"
                      : "暂不可查询")
                }}</span>
                <details v-if="log.cached">
                  <summary>物流详情</summary>
                  <PurchaseTraceHistory :trace="log.cached" />
                </details>
              </div>
              <span v-if="!row.logistics.length">无运单</span>
            </template></el-table-column
          >
          <template #empty>所选商品暂无可核查的未入库采购</template>
        </el-table>
      </template>
      <template v-if="phase !== 'selection'">
        <p v-if="manifest">
          {{ manifest.order_count }} 单 · {{ actions.length }} 批 ·
          {{ manifest.track_count }} 个运单 · 首次最多
          {{ manifest.query_count }} 次收费查询
        </p>
        <p
          v-if="phase === 'ready' && manifest?.query_count && !manifest.enabled"
          class="trace-error"
        >
          付费查询未开通，请联系管理员。
        </p>
        <p v-if="phase === 'done'">
          核查结束 · 签收 {{ signedCount }} 个运单<template v-if="skippedCount">
            · {{ skippedCount }} 个已跳过</template
          ><template v-if="failedCount">
            · {{ failedCount }} 个查询失败（签收状态未知，未自动重试）</template
          >；未确认签收的货物继续跟进。
        </p>
        <el-table :data="results" class="studio-table" max-height="440">
          <el-table-column label="采购单 / 运单" min-width="230"
            ><template #default="{ row }"
              ><div>{{ row.track.order_sns.join("、") }}</div>
              <div>
                {{ row.track.company }} {{ row.track.tracking }}
              </div></template
            ></el-table-column
          >
          <el-table-column label="SKU / 品名" min-width="210">
            <template #default="{ row }">
              <div v-for="product in row.products" :key="product.sku" class="trace-product">
                <div class="trace-product-name" :title="product.product_name || '品名未提供'">
                  {{ product.product_name || "品名未提供" }}
                </div>
                <div>{{ product.sku }}</div>
              </div>
              <span v-if="!row.products.length">—</span>
            </template>
          </el-table-column>
          <el-table-column label="核查结果" min-width="220"
            ><template #default="{ row }"
              ><div>{{ statusLabel(row.result, row.actionStatus, row.key) }}</div>
              <div v-if="row.result?.signed_at">
                {{ row.result.signed_at.replace("T", " ").slice(0, 19) }}
              </div>
              <div v-if="row.result?.source === 'stock_query_cache'">复用批量库存查询 · {{ dateText(row.result.queried_at) }}</div>
              <span v-if="row.result?.error_message" class="trace-error">{{
                row.result.error_message
              }}</span
              ><span v-else-if="row.track.reason">{{
                row.track.reason
              }}</span>
              <div v-if="canRetryPhone(row)" class="trace-track">
                <el-input
                  v-model="receiverTels[row.key]"
                  type="password"
                  show-password
                  maxlength="11"
                  autocomplete="off"
                  :disabled="busy"
                  aria-label="更换收件手机号或后四位（选填）"
                  placeholder="留空使用默认号码"
                />
                <el-button class="studio-ghost" :disabled="busy" @click="retryPhone(row)">
                  重查此单（最多收费1次）
                </el-button>
              </div></template
            ></el-table-column
          >
          <el-table-column label="签收详情" min-width="290"
            ><template #default="{ row }"
              ><div>{{ row.result?.signed_detail || "—" }}</div>
              <details v-if="row.result">
                <summary>物流详情</summary>
                <PurchaseTraceHistory :trace="row.result" /></details></template
          ></el-table-column>
        </el-table>
      </template>
      <details v-if="skipped.length" class="trace-skipped">
        <summary>{{ skipped.length }} 条未查询原因</summary>
        <p v-for="item in skipped" :key="`${item.order_sn}:${item.reason}`">
          {{ item.order_sn }} · {{ item.reason }}
        </p>
      </details>
      <p v-if="phase === 'paused'">
        已停止后续查询；读取保存结果不会再次收费。
      </p>
    </div>
    <template #footer>
      <div class="trace-footer">
        <el-button class="studio-ghost" :disabled="busy" @click="drawer = false"
          >关闭</el-button
        >
        <el-button
          v-if="phase === 'ready' || phase === 'done' || canContinue"
          class="studio-ghost"
          :disabled="busy"
          @click="newSelection"
          >重新选择采购单</el-button
        >
        <el-button
          v-if="phase === 'selection'"
          class="studio-primary"
          :loading="busy"
          :disabled="!source || !selected.length"
          @click="preview"
          >预览查询次数</el-button
        >
        <el-button
          v-if="phase === 'ready'"
          class="studio-primary"
          :disabled="
            busy ||
            !manifest?.track_count ||
            Boolean(manifest?.query_count && !manifest?.enabled)
          "
          @click="execute"
          >{{
            manifest?.query_count
              ? `确认核查（最多 ${manifest.query_count} 次）`
              : "确认复用已有记录"
          }}</el-button
        >
        <el-button
          v-if="phase === 'paused'"
          :class="canContinue ? 'studio-ghost' : 'studio-primary'"
          :loading="busy"
          :disabled="!recoveringIds.length"
          @click="readSaved"
          >读取已保存结果</el-button
        >
        <el-button
          v-if="canContinue"
          class="studio-primary"
          :disabled="busy"
          @click="continueRemaining"
        >继续核查剩余（{{ remainingCount }}）</el-button>
      </div>
    </template>
  </el-drawer>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.trace-batch {
  font-size: var(--ops-reading-size, var(--text-md));
  color: var(--ink-strong);
}
.trace-batch p {
  margin: 8px 0;
}
.trace-selection,
.trace-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.trace-selection {
  margin-bottom: 8px;
}
.trace-selection-table :deep(.el-table__row.is-selectable) {
  cursor: pointer;
}
.trace-selection-table :deep(.el-table__row.is-picked > td.el-table__cell) {
  @include studio.row-active;
}
.trace-selection-table :deep(.el-table__row.is-picked > td.el-table__cell + td.el-table__cell) {
  box-shadow: none;
}
.trace-footer {
  justify-content: flex-end;
}
.trace-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}
.trace-batch :deep(.el-table),
.trace-batch :deep(.el-checkbox__label) {
  font-size: inherit;
}
.trace-product-name {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.trace-track {
  display: grid;
  gap: 2px;
  padding: 4px 0;
  overflow-wrap: anywhere;
}
.trace-error {
  color: var(--danger-ink);
}
.trace-skipped {
  margin-top: 8px;
}
</style>
