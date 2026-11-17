<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { usePurchaseCartHook } from "@/store/modules/purchaseCart";
import { useUserStoreHook } from "@/store/modules/user";
import PurchasePlanBatch from "./PurchasePlanBatch.vue";
import CatalogPurchasePlanBatch from "./CatalogPurchasePlanBatch.vue";
import PurchasePlanRecords from "./PurchasePlanRecords.vue";
import { catalogPurchaseKey, type CatalogIdentity } from "@/api/catalog-purchase";
import { mergePurchaseCart, purchaseCartKey, validPurchaseCartQuantity } from "../purchase-cart";
import { mergeCatalogCart } from "../catalog-purchase-cart";
import { parsePlanSkuInput } from "../plan-sku-input";
import { resolvePurchaseCartSkus } from "../purchase-cart-sku";

const props = defineProps<{ defaultOperator?: string; operatorOptions?: string[] }>();
const emit = defineEmits<{updated:[]; "busy-change":[value:boolean]; created:[rows:CatalogIdentity[]]}>();
const cart = usePurchaseCartHook(), user = useUserStoreHook();
const visible = ref(false), operator = ref("");
const view = ref<"cart" | "records">("cart");
const plan = ref<InstanceType<typeof PurchasePlanBatch>>();
const catalogPlan = ref<InstanceType<typeof CatalogPurchasePlanBatch>>();
const source = ref<"offer" | "catalog">("offer");
const skuInput = ref(""), skuNotice = ref("");
const importing = ref(false), planBusy = ref(false);
const panelActive = ref(false), panelLocked = ref(false);
const catalogClearable = ref(false);
let generation = 0;
let controller: AbortController | undefined;
const busy = computed(() => importing.value || planBusy.value);
const canClear = computed(() => !importing.value && (source.value === "catalog"
  ? catalogClearable.value : !busy.value && !panelLocked.value));
const cartOperators = computed(() => [...new Set([...cart.items, ...cart.catalogItems].map(row => row.operator.trim()).filter(Boolean))]);
const operators = computed(() => [...new Set([...(props.operatorOptions || []), ...cartOperators.value,
  props.defaultOperator || "", panelActive.value ? operator.value : ""].map(name => name.trim()).filter(name => name && name !== "all"))]);
const rows = computed(() => cart.items.filter(row => row.operator.trim() === operator.value));
const catalogRows = computed(() => cart.catalogItems.filter(row => row.operator.trim() === operator.value));
const selectedCount = computed(() => source.value === "catalog" ? catalogRows.value.length : rows.value.length);
const currentPanel = () => source.value === "catalog" ? catalogPlan.value : plan.value;
function catalogCreated(values: CatalogIdentity[]) {
  values.forEach(row => cart.removeCatalog(row));
  emit("created", values);
}
function chooseOperator() {
  const preferred = cartOperators.value[0] || props.defaultOperator?.trim();
  operator.value = preferred && operators.value.includes(preferred) ? preferred
    : operators.value.length === 1 ? operators.value[0] : "";
}
watch(operators, values => { if (!values.includes(operator.value)) chooseOperator(); }, {immediate:true});
function cancelImport() {
  generation++;
  controller?.abort();
  controller = undefined;
  importing.value = false;
}
function stopPanels() {
  plan.value?.stop(); catalogPlan.value?.stop();
  panelActive.value = false; panelLocked.value = false; planBusy.value = false; catalogClearable.value = false;
}
function close() { visible.value = false; cancelImport(); stopPanels(); skuInput.value = ""; skuNotice.value = ""; view.value = "cart"; }
async function initializePanel() {
  if (!visible.value || panelActive.value || !selectedCount.value) return;
  const version = generation, account = user.username, selectedOperator = operator.value, selectedSource = source.value;
  await nextTick();
  if (!visible.value || panelActive.value || generation !== version || account !== user.username || selectedOperator !== operator.value || selectedSource !== source.value) return;
  if (!currentPanel()) return;
  panelActive.value = true;
  if (source.value === "catalog") await catalogPlan.value?.open([...catalogRows.value]);
  else await plan.value?.open([...rows.value], Object.fromEntries(rows.value.filter(row => validPurchaseCartQuantity(row.cartQuantity))
    .map(row => [purchaseCartKey(row), row.cartQuantity!])));
}
watch([operator, source], (values, previous) => {
  cancelImport(); stopPanels(); skuNotice.value = "";
  if (values[0] !== previous[0] && !selectedCount.value && (rows.value.length || catalogRows.value.length))
    source.value = rows.value.length ? "offer" : "catalog";
  if (visible.value) void initializePanel();
}, {flush:"sync"});
watch(visible, value => {
  if (!value) { cancelImport(); stopPanels(); skuInput.value = ""; skuNotice.value = ""; }
  else {
    if (!cart.count) chooseOperator();
    if (!selectedCount.value && (rows.value.length || catalogRows.value.length)) source.value = rows.value.length ? "offer" : "catalog";
    void initializePanel();
  }
}, {flush:"sync"});
watch(() => user.username, close, {flush:"sync"});
watch(busy, value => emit("busy-change", value), {flush:"sync"});
onBeforeUnmount(close);
onDeactivated(close);
async function importSkus() {
  if (busy.value || panelLocked.value || !visible.value) return;
  skuNotice.value = "";
  if (!operator.value) { skuNotice.value = "请先选择运营，再匹配SKU。"; return; }
  const parsed = parsePlanSkuInput(skuInput.value);
  if (parsed.issues.length || !parsed.items.length) {
    skuNotice.value = parsed.issues.join("\n") || "请输入SKU。"; return;
  }
  if (parsed.items.length > 100) { skuNotice.value = "每批最多100个商品，请分批导入。"; return; }
  cancelImport();
  const version = generation, account = user.username, selectedOperator = operator.value;
  if (!account) { skuNotice.value = "请登录后加入采购清单。"; return; }
  const request = new AbortController();
  controller = request;
  importing.value = true;
  const active = () => generation === version && visible.value && account === user.username && selectedOperator === operator.value;
  let initializeAfterImport = false;
  try {
    const result = await resolvePurchaseCartSkus(parsed.items, selectedOperator, cart.items, cart.catalogItems, request.signal);
    if (!active()) return;
    if (!result.offers.length && !result.catalog.length) {
      skuNotice.value = result.issues.join("\n") || "未匹配到可加入的商品，请核对SKU与运营范围。"; return;
    }
    const quantities = new Map(parsed.items.filter(item => item.quantity !== undefined)
      .map(item => [item.sku.trim().toLowerCase(), item.quantity!]));
    const offerQuantities: Record<string, number> = {}, catalogQuantities: Record<string, number> = {};
    for (const row of result.offers) {
      const quantity = quantities.get(row.localSku.trim().toLowerCase());
      if (quantity !== undefined) offerQuantities[purchaseCartKey(row)] = quantity;
    }
    for (const row of result.catalog) {
      const quantity = quantities.get(row.local_sku.trim().toLowerCase());
      if (quantity !== undefined) catalogQuantities[catalogPurchaseKey(row)] = quantity;
    }
    // Check the combined draft before either source is changed.
    const offers = mergePurchaseCart(cart.items, result.offers, offerQuantities);
    const catalog = mergeCatalogCart(cart.catalogItems, result.catalog, catalogQuantities, 100 - offers.items.length);
    if (offers.error || catalog.error) { skuNotice.value = offers.error || catalog.error; return; }
    if (panelActive.value) {
      const incoming = source.value === "catalog" ? result.catalog : result.offers;
      const accepted = !incoming.length ? true : source.value === "catalog"
        ? await catalogPlan.value?.appendRows(result.catalog, catalogQuantities)
        : await plan.value?.appendRows(result.offers, offerQuantities);
      if (!active()) return;
      if (accepted !== true) { skuNotice.value = "本批暂不能加入或改量，请先处理计划中的提示。"; return; }
    }
    const previousCount = cart.count;
    const error = cart.add(result.offers, offerQuantities) || cart.addCatalog(result.catalog, catalogQuantities);
    if (error) { skuNotice.value = error; return; }
    skuNotice.value = [`已加入 ${cart.count - previousCount} 个商品，匹配 ${result.offers.length + result.catalog.length} 个SKU；可继续核对采购计划。`,
      ...result.issues].join("\n");
    initializeAfterImport = !panelActive.value;
  } catch (e) {
    if (active() && !request.signal.aborted) {
      const detail = (e as any)?.response?.data?.detail;
      skuNotice.value = typeof detail === "string" ? detail : e instanceof Error ? e.message : "SKU匹配读取失败，请重试。";
    }
  } finally {
    if (active()) { importing.value = false; controller = undefined; }
  }
  if (active() && initializeAfterImport) {
    if (!selectedCount.value) source.value = rows.value.length ? "offer" : "catalog";
    else await initializePanel();
  }
}
function clearBatch() {
  if (!canClear.value) return;
  currentPanel()?.clearDrafts();
}
defineExpose({ open: (records = false) => { if (busy.value) return; view.value = records ? "records" : "cart"; visible.value = true; } });
</script>

<template>
  <el-button class="studio-ghost" @click="visible = true">采购清单（{{ cart.count }}）</el-button>
  <el-drawer v-model="visible" title="采购清单" class="studio-drawer purchase-cart-panel" append-to-body
    size="min(1450px, calc(100vw - 24px))" :close-on-click-modal="!planBusy" :close-on-press-escape="!planBusy" :show-close="!planBusy"
    @opened="initializePanel">
    <div class="cart-content">
    <el-radio-group v-model="view" class="cart-view" :disabled="busy" aria-label="采购清单与提交记录">
      <el-radio-button value="cart">当前清单</el-radio-button><el-radio-button value="records">提交记录</el-radio-button>
    </el-radio-group>
    <PurchasePlanRecords v-if="view === 'records'" :active="visible" @busy-change="planBusy = $event" @updated="emit('updated')" />
    <div v-show="view === 'cart'" class="cart-context">
    <el-select v-model="operator" aria-label="采购清单运营" class="cart-operator" filterable :disabled="busy || panelLocked" placeholder="先选择运营">
      <el-option v-for="name in operators" :key="name" :label="name" :value="name" />
    </el-select>
    <el-radio-group v-if="(rows.length || (panelActive && source === 'offer')) && (catalogRows.length || (panelActive && source === 'catalog'))"
      v-model="source" :disabled="busy || panelLocked" aria-label="采购商品来源">
      <el-radio-button value="offer">已建链接（{{ rows.length }}）</el-radio-button>
      <el-radio-button value="catalog">本地SKU新品（{{ catalogRows.length }}）</el-radio-button>
    </el-radio-group>
    <el-button v-if="panelActive" class="studio-ghost" :disabled="!canClear" @click="clearBatch">清空本批</el-button>
    </div>
    <section v-show="view === 'cart'" class="cart-import" aria-label="批量SKU加入采购清单">
      <label for="purchase-cart-skus">批量SKU输入</label>
      <el-input id="purchase-cart-skus" v-model="skuInput" type="textarea" :rows="2" :disabled="busy || panelLocked"
        aria-label="采购清单批量SKU输入" placeholder="每行一个SKU，或从表格复制：SKU、品名、采购量" />
      <div class="cart-import-actions">
        <el-button class="studio-ghost" :loading="importing" :disabled="busy || panelLocked || !operator || !skuInput.trim()"
          aria-label="匹配并加入清单" @click="importSkus">匹配并加入清单</el-button>
      </div>
      <p v-if="skuNotice" class="cart-import-notice" role="status">{{ skuNotice }}</p>
    </section>
    <EmptyState v-if="!panelActive && view === 'cart'" title="还没有商品" size="compact" />
    <div v-show="view === 'cart' && panelActive && source === 'offer'" class="cart-plan-host" :inert="importing || source !== 'offer'">
    <PurchasePlanBatch ref="plan" embedded
      @busy-change="source === 'offer' && (planBusy = $event)" @locked-change="source === 'offer' && (panelLocked = $event)"
      @submitted="view = 'records'" @closed="close" @updated="emit('updated')" @created="values => values.forEach(row => cart.remove(row))" @removed="cart.remove($event)" />
    </div>
    <div v-show="view === 'cart' && panelActive && source === 'catalog'" class="cart-plan-host" :inert="importing || source !== 'catalog'">
    <CatalogPurchasePlanBatch ref="catalogPlan" embedded
      @busy-change="source === 'catalog' && (planBusy = $event)" @locked-change="source === 'catalog' && (panelLocked = $event)"
      @clearable-change="catalogClearable = $event"
      @submitted="view = 'records'" @closed="close" @updated="emit('updated')" @created="catalogCreated" @removed="cart.removeCatalog($event)" />
    </div>
    <div v-if="!panelActive" class="cart-empty-footer"><el-button class="studio-ghost" @click="close">关闭</el-button></div>
    </div>
  </el-drawer>
</template>

<style scoped>
.cart-content { display: flex; flex-direction: column; height: 100%; min-height: 0; min-width: 0; }
.cart-view { margin-bottom: 12px; }
.cart-context { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-bottom: 12px; }
.cart-operator { min-width: 160px; flex: 1; }
.cart-empty-footer { margin-top: auto; padding-top: 12px; text-align: right; }
.cart-content > :not(.cart-plan-host) { flex-shrink: 0; }
.cart-plan-host { display: flex; flex: 1; min-height: 0; min-width: 0; }
.cart-import { display: grid; gap: 8px; margin-bottom: 16px; font-size: var(--text-reading); }
.cart-import label { font-weight: 600; color: var(--ink-strong); }
.cart-import :deep(.el-textarea__inner) { font-size: var(--text-reading); }
.cart-import-actions { display: flex; flex-wrap: wrap; gap: 8px; justify-content: flex-end; align-items: center; color: var(--ink-body); }
.cart-import-notice { margin: 0; white-space: pre-line; overflow-wrap: anywhere; color: var(--ink-body); }
</style>

<style>
.purchase-cart-panel .el-drawer__body { overflow: hidden; }
</style>
