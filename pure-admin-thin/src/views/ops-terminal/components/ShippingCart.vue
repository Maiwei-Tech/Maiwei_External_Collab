<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { useUserStoreHook } from "@/store/modules/user";
import { useShippingCartHook } from "@/store/modules/shippingCart";
import type { OpsProductRow } from "@/api/ops-terminal";
import ShippingPlanBatch from "./ShippingPlanBatch.vue";
import ShippingTraceStatus from "./ShippingTraceStatus.vue";
import type { ShippingTraceCheck } from "../shipping-trace-precheck";
import ShippingPlanRecords from "./ShippingPlanRecords.vue";
import ApprovalRecords from "@/views/shipping-approval/ApprovalRecords.vue";
import { mergeShippingCart, shippingCartKey, validShippingCartQuantity, validShippingCartChannel, type ShippingCartChannel, type ShippingCartItem } from "../shipping-cart";
import { shippingPlanTarget, shippingTransportOptions } from "../shipping-plan-batch";
import { parsePlanSkuInput } from "../plan-sku-input";
import { resolvePlanSkuRows } from "../plan-sku-lookup";

const props = defineProps<{ defaultOperator?: string; operatorOptions?: string[]; traceCheck?: ShippingTraceCheck }>();
const emit = defineEmits<{ "busy-change": [value: boolean]; "check-logistics": [] }>();
const cart = useShippingCartHook();
const user = useUserStoreHook();
const visible = ref(false);
const operator = ref("");
const plan = ref<InstanceType<typeof ShippingPlanBatch>>();
let savedDrafts: ReturnType<InstanceType<typeof ShippingPlanBatch>["draftRows"]> = [];
const skuInput = ref(""), skuNotice = ref("");
const batchChannel = ref<ShippingCartChannel | "">("");
const importing = ref(false), planBusy = ref(false);
const panelActive = ref(false);
const busy = computed(() => importing.value || planBusy.value);
const cartOperators = computed(() => [...new Set(cart.items.map(row => row.operator.trim()).filter(Boolean))]);
const operators = computed(() => [...new Set([...(props.operatorOptions || []), ...cartOperators.value,
  props.defaultOperator || "", panelActive.value ? operator.value : ""].map(name => name.trim()).filter(name => name && name !== "all"))]);
const rows = computed(() => cart.items.filter(row => row.operator.trim() === operator.value));
let generation = 0;
let controller: AbortController | undefined;
function chooseOperator() {
  const preferred = props.defaultOperator?.trim();
  operator.value = preferred && operators.value.includes(preferred) ? preferred
    : cartOperators.value.includes(cart.lastOperator) ? cart.lastOperator
    : cartOperators.value[0] || (operators.value.length === 1 ? operators.value[0] : "");
}
watch(operators, values => {
  if (!values.includes(operator.value)) chooseOperator();
}, { immediate: true });
function cancelImport() {
  generation++;
  controller?.abort();
  controller = undefined;
  importing.value = false;
}
function stopPlan() {
  if (panelActive.value && !planBusy.value) {
    const drafts = plan.value?.draftRows() || [];
    const keys = new Set(drafts.map(row => row.offerKey));
    savedDrafts = [...savedDrafts.filter(row => !keys.has(row.offerKey)), ...drafts];
  }
  plan.value?.stop(); panelActive.value = false; planBusy.value = false;
}
function close() { visible.value = false; cancelImport(); stopPlan(); skuInput.value = ""; skuNotice.value = ""; batchChannel.value = ""; }
async function initializePanel() {
  if (!visible.value || panelActive.value || !rows.value.length || importing.value) return;
  const version = generation, account = user.username, selectedOperator = operator.value;
  await nextTick();
  if (!visible.value || panelActive.value || version !== generation || account !== user.username || selectedOperator !== operator.value || !plan.value || !rows.value.length) return;
  panelActive.value = true;
  await plan.value.open([...rows.value], Object.fromEntries(rows.value.filter(row => validShippingCartQuantity(row.cartQuantity))
    .map(row => [shippingCartKey(row), row.cartQuantity!])), Object.fromEntries(rows.value.filter(row => validShippingCartChannel(row.cartChannel))
    .map(row => [shippingCartKey(row), row.cartChannel!])));
  if (visible.value && version === generation && account === user.username && selectedOperator === operator.value)
    plan.value?.restoreDrafts(savedDrafts);
}
watch(() => cart.items.map(shippingCartKey).join("\n"), () => {
  const keys = new Set(cart.items.map(shippingCartKey));
  savedDrafts = savedDrafts.filter(row => keys.has(row.offerKey));
}, { flush: "sync" });
watch(operator, () => {
  cancelImport(); stopPlan(); skuNotice.value = ""; batchChannel.value = "";
  if (visible.value) void initializePanel();
}, { flush: "sync" });
watch(visible, value => {
  if (!value) { cancelImport(); stopPlan(); skuInput.value = ""; skuNotice.value = ""; batchChannel.value = ""; }
  else { chooseOperator(); void initializePanel(); }
}, { flush: "sync" });
watch(() => user.username, () => { close(); savedDrafts = []; }, { flush: "sync" });
watch(busy, value => emit("busy-change", value), { flush: "sync" });
onBeforeUnmount(close);
onDeactivated(close);
async function importSkus() {
  if (busy.value || !visible.value) return;
  skuNotice.value = "";
  if (!operator.value) { skuNotice.value = "请先选择运营，再匹配SKU。"; return; }
  const parsed = parsePlanSkuInput(skuInput.value, { shipping: true });
  if (parsed.issues.length || !parsed.items.length) {
    skuNotice.value = parsed.issues.join("\n") || "请输入SKU。"; return;
  }
  const selectedChannel = batchChannel.value;
  const account = user.username, selectedOperator = operator.value;
  if (!account) { skuNotice.value = "请登录后加入发货清单。"; return; }
  cancelImport();
  const version = generation, request = new AbortController();
  controller = request;
  importing.value = true;
  const active = () => generation === version && visible.value && account === user.username && selectedOperator === operator.value;
  const skuKey = (sku: string) => sku.trim().toLowerCase();
  let initializeAfterImport = false;
  try {
    const existing: ShippingCartItem[] = [], missing: string[] = [], issues: string[] = [];
    for (const item of parsed.items) {
      const matches = rows.value.filter(row => skuKey(row.localSku) === skuKey(item.sku));
      if (matches.length > 1) issues.push(`${item.sku}：清单中有多个链接，请保留指定商品后导入。`);
      else if (matches.length === 1) {
        if (shippingPlanTarget(matches[0])) existing.push(matches[0]);
        else issues.push(`${item.sku}：已有商品身份不完整，请刷新后核对。`);
      } else missing.push(item.sku);
    }
    const result = missing.length ? await resolvePlanSkuRows(missing, selectedOperator, request.signal) : { items: [], issues: [] };
    if (!active()) return;
    issues.push(...result.issues);
    const requested = new Set(missing.map(skuKey));
    const incoming = [...existing];
    for (const row of result.items) {
      if (!requested.has(skuKey(row.localSku || ""))) continue;
      const target = shippingPlanTarget(row);
      if (target?.operator === selectedOperator) incoming.push(row);
      else issues.push(`${row.localSku}：商品身份或运营不完整，请刷新后核对。`);
    }
    if (!incoming.length) { skuNotice.value = issues.join("\n") || "未匹配到可加入的商品，请核对SKU与运营范围。"; return; }
    const quantitiesBySku = new Map(parsed.items.filter(item => item.quantity !== undefined).map(item => [skuKey(item.sku), item.quantity!]));
    const quantities = Object.fromEntries(incoming.filter(row => quantitiesBySku.has(skuKey(row.localSku)))
      .map(row => [shippingCartKey(row), quantitiesBySku.get(skuKey(row.localSku))!]));
    const channelsBySku = new Map(parsed.items.filter(item => selectedChannel || item.channel !== undefined)
      .map(item => [skuKey(item.sku), selectedChannel || item.channel!]));
    const channels = Object.fromEntries(incoming.filter(row => channelsBySku.has(skuKey(row.localSku)))
      .map(row => [shippingCartKey(row), channelsBySku.get(skuKey(row.localSku))!]));
    const merged = mergeShippingCart(cart.items, incoming, quantities, channels);
    if (merged.error) { skuNotice.value = merged.error; return; }
    if (panelActive.value) {
      const accepted = await plan.value?.appendRows(incoming, quantities, channels);
      if (!active()) return;
      if (!accepted) { skuNotice.value = "发货库存核对未完成，本次未加入，请重试。"; return; }
    } else initializeAfterImport = true;
    const invalid = cart.add(incoming, quantities, channels);
    if (invalid) { skuNotice.value = invalid; return; }
    skuNotice.value = [`已加入 ${merged.added} 个商品，匹配 ${incoming.length} 个SKU；请在下方核对数量和运输方式。`, ...issues].join("\n");
  } catch (e) {
    if (active() && !request.signal.aborted) {
      const detail = (e as any)?.response?.data?.detail;
      skuNotice.value = typeof detail === "string" ? detail : e instanceof Error ? e.message : "SKU匹配读取失败，请重试。";
    }
  } finally {
    if (active()) { importing.value = false; controller = undefined; }
  }
  if (active() && initializeAfterImport) await initializePanel();
}
function applyBatchChannel(channel: unknown) {
  if (busy.value || !visible.value || !validShippingCartChannel(channel)) return;
  const keys = new Set(plan.value?.applyBatchChannel(channel) || []);
  const applied = rows.value.filter(row => keys.has(shippingCartKey(row)));
  if (!applied.length) return;
  const invalid = cart.add(applied, {}, Object.fromEntries(applied.map(row => [shippingCartKey(row), channel])));
  if (invalid) skuNotice.value = invalid;
}
function applyAvailableStock() {
  if (busy.value || !visible.value || !panelActive.value) return;
  const quantities = plan.value?.applyAvailableStock() || {};
  const applied = rows.value.filter(row =>
    Object.hasOwn(quantities, shippingCartKey(row))
  );
  if (!applied.length) return;
  const invalid = cart.add(applied, quantities);
  if (invalid) skuNotice.value = invalid;
}
function applySuggestedShipping() {
  if (busy.value || !visible.value || !panelActive.value) return;
  const quantities = plan.value?.applySuggestedShipping() || {};
  const applied = rows.value.filter(row => Object.hasOwn(quantities, shippingCartKey(row)));
  if (!applied.length) return;
  const invalid = cart.add(applied, quantities);
  if (invalid) skuNotice.value = invalid;
}
function removeUnavailable() {
  if (busy.value || !visible.value || !panelActive.value) return;
  plan.value?.removeUnavailable();
}
function removed(values: OpsProductRow[]) { values.forEach(row => cart.remove(row)); }
function clearBatch() {
  if (busy.value) return;
  batchChannel.value = "";
  if (panelActive.value) plan.value?.clearDrafts(); else cart.clear(operator.value);
}
defineExpose({ open: () => { if (!busy.value) visible.value = true; } });
</script>

<template>
  <el-button class="studio-ghost" :disabled="planBusy" @click="visible = true">发货清单（{{ cart.count }}）</el-button>
  <el-drawer v-model="visible" title="发货清单" class="studio-drawer shipping-cart-panel" append-to-body
    size="min(1280px, calc(100vw - 24px))" :close-on-click-modal="!planBusy" :close-on-press-escape="!planBusy"
    @opened="initializePanel">
    <div class="cart-content">
    <ShippingTraceStatus :state="traceCheck" :disabled="busy" @open="$emit('check-logistics')" />
    <p class="cart-hint">加入商品后在此核对数量和运输方式，预览后下载草稿。</p>
    <div class="cart-context">
    <el-select v-model="operator" aria-label="发货清单运营" class="cart-operator" filterable :disabled="busy" placeholder="先选择运营">
      <el-option v-for="name in operators" :key="name" :label="name" :value="name" />
    </el-select>
    <el-button v-if="rows.length" class="studio-ghost" :disabled="busy" @click="clearBatch">清空本批</el-button>
    <ShippingPlanRecords :active="visible" :disabled="busy" />
    <ApprovalRecords source="restock" :active="visible" :disabled="busy" />
    </div>
    <section class="cart-import" aria-label="批量SKU加入发货清单">
      <label for="shipping-cart-skus">批量SKU输入</label>
      <el-input id="shipping-cart-skus" v-model="skuInput" type="textarea" :rows="2" :disabled="busy"
        aria-label="发货清单批量SKU输入" placeholder="每行一个SKU，或从表格复制：SKU、品名、发货量" />
      <div class="cart-import-actions">
        <span>每批最多500个商品；所选运输方式立即应用于已勾选行。</span>
        <div class="cart-import-submit">
            <el-button
              class="studio-ghost"
              :disabled="busy || !panelActive"
              aria-label="将已勾选商品的发货量填为可用库存"
              @click="applyAvailableStock"
              >一键使用可用库存</el-button
            >
        <el-button class="studio-ghost" :disabled="busy || !panelActive"
          aria-label="按当前运输方式应用已勾选商品的建议发货数量"
          @click="applySuggestedShipping">应用建议发货数量</el-button>
        <el-button class="studio-ghost" :disabled="busy || !panelActive || !plan?.unavailableCount"
          @click="removeUnavailable">一键移除不可发货（{{ plan?.unavailableCount || 0 }}）</el-button>
        <label for="shipping-cart-batch-channel">批量运输方式</label>
        <el-select id="shipping-cart-batch-channel" v-model="batchChannel" class="cart-batch-channel"
          aria-label="发货清单批量运输方式" placeholder="保留原方式" clearable :disabled="busy" @change="applyBatchChannel">
          <el-option v-for="channel in shippingTransportOptions" :key="channel" :label="channel" :value="channel" />
        </el-select>
        <el-button class="studio-ghost" :loading="importing" :disabled="busy || !operator || !skuInput.trim()"
          aria-label="匹配并加入发货清单" @click="importSkus">匹配并加入清单</el-button>
        </div>
      </div>
      <p v-if="skuNotice" class="cart-import-notice" role="status">{{ skuNotice }}</p>
    </section>
    <EmptyState v-if="!panelActive" title="还没有商品" description="可在上方批量输入SKU，也可从经营商品加入清单。" size="compact" />
    <ShippingPlanBatch v-show="panelActive" ref="plan" embedded :inert="importing"
      @busy-change="planBusy = $event" @removed="removed" @closed="close" />
    <div v-if="!panelActive" class="cart-empty-footer">
      <el-button class="studio-ghost" @click="close">关闭</el-button>
    </div>
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
.cart-hint { margin: 0 0 16px; color: var(--ink-muted); font-size: var(--text-reading); }
.cart-content { display: flex; flex-direction: column; height: 100%; min-height: 0; min-width: 0; }
.cart-context { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 12px; }
.cart-operator { min-width: 160px; flex: 1; }
.cart-empty-footer { margin-top: auto; padding-top: 12px; text-align: right; }
.cart-content > :not(.shipping-plan-shell) { flex-shrink: 0; }
.cart-import { display: grid; gap: 8px; margin-bottom: 16px; font-size: var(--text-reading); }
.cart-import label { font-weight: 600; color: var(--ink-strong); }
.cart-import :deep(.el-textarea__inner) { font-size: var(--text-reading); }
.cart-import-actions { display: flex; flex-wrap: wrap; gap: 8px; justify-content: space-between; align-items: center; color: var(--ink-body); }
.cart-import-submit { display: flex; flex-wrap: wrap; align-items: center; gap: inherit; }
.cart-batch-channel { width: 11em; font-size: var(--text-reading); }
.cart-import-notice { margin: 0; white-space: pre-line; overflow-wrap: anywhere; color: var(--ink-body); }
</style>

<style>
.shipping-cart-panel .el-drawer__body { overflow: hidden; }
</style>
