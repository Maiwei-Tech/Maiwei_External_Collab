<script setup lang="ts">
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import { computed, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { Loading } from "@element-plus/icons-vue";
import { useUserStoreHook } from "@/store/modules/user";
import type { OpsProductRow } from "@/api/ops-terminal";
import {
  exportRestockShipping,
  fetchRestockShippingCandidates,
  fetchRestockShippingNames,
  type RestockShippingName,
  previewRestockShipping,
  shippingRecordKey,
  type RestockShippingPreview,
  type RestockShippingRequest,
  type RestockShippingScope,
  type RestockShippingCandidate
} from "@/api/restock-shipping";
import {
  shippingPlanTarget,
  shippingCandidateReady,
  shippingSelectionError,
  shippingSelections,
  applyShippingTransfer,
  applyManualShippingStock,
  shippingSelectionTotals,
  shippingTransportMode,
  shippingTransportOptions,
  validateShippingTargets,
  type ShippingPlanEdit
} from "../shipping-plan-batch";
import { validExecutionChannels } from "../execution-advice";
import { parsePlanSkuInput } from "../plan-sku-input";
import { resolvePlanSkuRows } from "../plan-sku-lookup";
import { shippingCartKey, validShippingCartQuantity, validShippingCartChannel, type ShippingCartChannel } from "../shipping-cart";
import ShippingPlanShell from "./ShippingPlanShell.vue";
import ShippingPlanRecords from "./ShippingPlanRecords.vue";
import ApprovalEntry from "@/views/shipping-approval/ApprovalEntry.vue";
import ApprovalRecords from "@/views/shipping-approval/ApprovalRecords.vue";

const props = defineProps<{ embedded?: boolean; inert?: boolean }>();
const emit = defineEmits<{ "busy-change": [value: boolean]; removed: [rows: OpsProductRow[]]; closed: [] }>();
const userStore = useUserStoreHook();
const drawer = ref(false);
const busy = ref(false);
const formBusy = computed(() => busy.value || Boolean(props.inert));
const error = ref("");
const notice = ref("");
const batchInput = ref("");
const batchChannel = ref<ShippingCartChannel | "">("");
const inputIssues = ref<string[]>([]);
const importing = ref(false);
const scope = ref<RestockShippingScope>({ operator: "", targets: [] });
type ShippingTableRow = ShippingPlanEdit & { imageUrl: string; manualFnskuInput: string;
  nameLoading: boolean; nameError: boolean; groupEdited: boolean };
type ShippingRowDraft = Pick<ShippingTableRow, "operator" | "wid" | "fnsku" | "quantity" | "channel" | "product_group" | "product_group_previous" | "groupEdited" | "selected" | "transferSourceSid" | "manualStock"> & {
  key: string; offerKey: string;
};
const rows = ref<ShippingTableRow[]>([]);
const candidatesLoaded = ref(false);
const localProductImage = usePublicImageDisplay(() => drawer.value || props.embedded ? rows.value.map(row => row.imageUrl) : []);
const candidateKey = (row: Pick<RestockShippingCandidate, "sid" | "asin" | "msku" | "sku" | "requested_asin" | "requested_msku">) =>
  shippingCartKey({
    sid: row.sid,
    asin: row.requested_asin || row.asin,
    sku: row.requested_msku || row.msku,
    localSku: row.sku
  });
const missingTargets = computed(() => !candidatesLoaded.value ? [] : scope.value.targets.filter(target =>
  !rows.value.some(row => candidateKey(row) === shippingCartKey({
    sid: target.sid, asin: target.asin, sku: target.seller_sku, localSku: target.local_sku
  }))));
const preview = ref<RestockShippingPreview | null>(null);
const previewRequest = ref<RestockShippingRequest | null>(null);
const previewGroupCount = computed(() => new Set(
  preview.value?.tickets.flatMap(ticket => ticket.groups) ?? []
).size);
const canExport = computed(() => preview.value?.can_export !== false &&
  !!preview.value?.tickets.length &&
  preview.value.tickets.every(ticket => ticket.dispatch_ready !== false));
const planDate = ref("");
const selectedCount = computed(
  () => rows.value.filter(row => row.selected).length
);
const selectedTotals = computed(() =>
  preview.value?.summary
    ? { skuCount: preview.value.summary.sku_count, quantity: preview.value.summary.quantity }
    : shippingSelectionTotals(rows.value)
);
const selectable = (row: ShippingPlanEdit | RestockShippingCandidate) =>
  !(row.fnsku_source === "manual" && "manualFnskuInput" in row &&
    String(row.manualFnskuInput).trim() !== row.fnsku) &&
  shippingCandidateReady({ ...row, quantity: row.quantity ?? 0 }, true);
const selectableRows = computed(() => rows.value.filter(selectable));
const unavailableCount = computed(() => rows.value.filter(row => !selectable(row)).length + missingTargets.value.length);
const allSelected = computed({
  get: () =>
    selectableRows.value.length > 0 &&
    selectableRows.value.every(row => row.selected),
  set: (selected: boolean) => {
    if (formBusy.value) return;
    selectableRows.value.forEach(row => {
      row.selected = selected;
    });
  }
});
const partiallySelected = computed(
  () => selectedCount.value > 0 && !allSelected.value
);
const stockSummary = computed(() => {
  const ready = selectableRows.value.length;
  const empty = rows.value.filter(
    row => row.status === "无仓库可用库存"
  ).length;
  return { ready, empty, pending: rows.value.length - ready - empty };
});
let generation = 0;
let owner = "";
let controller: AbortController | undefined;
const nameControllers = new Set<AbortController>();
const pendingNames = new Map<ShippingTableRow, RestockShippingName>();
let sourceRows: OpsProductRow[] = [];
let refreshDraft: { rows: ShippingRowDraft[]; planDate: string } | null = null;

const today = () =>
  new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit"
  }).format(new Date());
const number = (value: number | null | undefined) =>
  typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("zh-CN")
    : "待核";
const kilograms = (value: number | null | undefined) =>
  typeof value === "number" && Number.isFinite(value)
    ? `${value.toFixed(3)} kg`
    : "待核";
const advisedModes = (row: Pick<ShippingPlanEdit, "suggested_channels">) =>
  (
    [
      ["空派", row.suggested_channels?.air],
      ["卡航", row.suggested_channels?.kahang],
      ["海派", row.suggested_channels?.sea]
    ] as const
  ).filter(([, quantity]) => typeof quantity === "number" && quantity > 0);
const executableModes = (row: Pick<ShippingPlanEdit, "executable_channels">) => advisedModes({ suggested_channels: row.executable_channels });
const suggestionLabel = (row: ShippingPlanEdit) => {
  const modes = advisedModes(row);
  return modes.length
    ? modes
        .map(([mode, quantity]) => `${mode} ${number(quantity)} 件`)
        .join(" · ")
    : `${number(row.suggested_quantity)} 件`;
};
function active(version: number) {
  return generation === version && drawer.value && owner === userStore.username;
}
function groupEdited(row: ShippingTableRow) { row.groupEdited = true; }
function applyPendingNames() {
  if (formBusy.value || preview.value) return;
  for (const [row, name] of pendingNames) {
    pendingNames.delete(row);
    if (!rows.value.includes(row)) continue;
    const original = row.product_group;
    const manuallyChanged = row.groupEdited || (row.product_group_previous != null && original !== row.product_group_previous);
    Object.assign(row, { product_group: name.product_group, product_group_previous: name.product_group_previous ?? name.product_group,
      product_group_source: name.product_group_source, product_group_suggestion: name.product_group_suggestion,
      product_group_remembered: name.product_group_remembered, product_group_history: name.product_group_history,
      product_group_memory_warning: name.product_group_memory_warning });
    if (manuallyChanged) row.product_group = original;
  }
}
async function loadNames(selected: ShippingTableRow[], version = generation) {
  const rowKeys = new Set(selected.map(row => row.key));
  const current = rows.value.filter(row => rowKeys.has(row.key) && !row.nameLoading);
  if (!active(version) || !current.length) return;
  const keys = new Set(current.map(candidateKey));
  const targets = scope.value.targets.filter(target => keys.has(shippingCartKey({ sid: target.sid,
    asin: target.asin, sku: target.seller_sku, localSku: target.local_sku })));
  if (!targets.length) return;
  const request = new AbortController();
  nameControllers.add(request);
  current.forEach(row => { row.nameLoading = true; row.nameError = false; });
  try {
    const result = await fetchRestockShippingNames({ operator: scope.value.operator,
      planning_mode: "manual", targets: targets.map(target => ({ ...target })) }, request.signal);
    if (!active(version) || request.signal.aborted) return;
    const indexed = new Map(result.items.map(item => [candidateKey(item), item]));
    for (const row of current) {
      if (!rows.value.includes(row)) continue;
      const name = indexed.get(candidateKey(row));
      if (name) pendingNames.set(row, name);
      row.nameError = !!name?.product_group_source?.includes("读取失败");
    }
    applyPendingNames();
  } catch {
    if (active(version) && !request.signal.aborted)
      current.filter(row => rows.value.includes(row)).forEach(row => { row.nameError = true; });
  } finally {
    nameControllers.delete(request);
    if (active(version)) current.forEach(row => { row.nameLoading = false; });
  }
}
function stopNames() {
  nameControllers.forEach(request => request.abort());
  nameControllers.clear();
  pendingNames.clear();
}
function tableRows(candidates: RestockShippingCandidate[], products: OpsProductRow[]): ShippingTableRow[] {
  return candidates.flatMap(row => {
    const source = products.find(item => shippingCartKey(item) === candidateKey(row));
    const canPrefill = selectable(row) &&
      Number.isSafeInteger(row.quantity) && row.quantity > 0 &&
      row.quantity <= row.max_quantity! &&
      validExecutionChannels(row.executable_channels) &&
      row.executable_channels!.total === row.quantity;
    const modes = canPrefill ? executableModes(row) : [];
    const base = {
      ...row,
      nameLoading: false, nameError: false, groupEdited: false,
      manualFnskuInput: row.fnsku_source === "manual" ? row.fnsku : "",
      channel: canPrefill ? shippingTransportMode({ suggested_channels: row.executable_channels }) : "",
      quantity: canPrefill ? row.quantity : 0,
      imageUrl: source?.imageUrl || "",
      selected: selectable(row)
    };
    if (row.planning_mode === "manual" || modes.length <= 1) return [base];
    return modes.map(([mode, count]) => ({
      ...base, key: `${row.key}-${mode}`, sourceKey: row.key,
      channel: mode, quantity: count,
      executable_channels: { air: mode === "空派" ? count : 0, kahang: mode === "卡航" ? count : 0,
        sea: mode === "海派" ? count : 0, total: count }, selected: count > 0
    }));
  });
}
async function failure(e: unknown): Promise<string> {
  let data = (e as any)?.response?.data;
  if (data instanceof Blob) {
    try {
      data = JSON.parse(await data.text());
    } catch {
      data = null;
    }
  }
  return typeof data?.detail === "string"
    ? data.detail
    : e instanceof Error && /[\u4e00-\u9fff]/.test(e.message)
      ? e.message
      : "读取失败，请重试。";
}
function fillPlanInput(matches: ShippingTableRow[], sku: string, quantity: number | undefined, channel?: ShippingCartChannel) {
  const notApplied = quantity === undefined ? "未填运输方式" : channel === undefined ? "未填量" : "未填量及运输方式";
  const reject = (reason: string) => {
    inputIssues.value.push(reason);
    matches.forEach(row => { row.selected = false; });
    edit();
    return false;
  };
  if (matches.length !== 1) {
    return reject(matches.every(row => row.planning_mode === "manual")
      ? `${sku} 同SKU返回多条发货记录，请刷新后核对，${notApplied}。`
      : `${sku} 有多仓或多运输行，请逐行分配，${notApplied}。`);
  }
  const row = matches[0];
  if (!selectable(row)) {
    return reject(`${sku} ${row.listing_issue || row.status || "可发量待核"}，${notApplied}。`);
  }
  const total = quantity ?? row.quantity;
  if (total !== undefined && (total > row.max_quantity! || total > row.remaining!)) {
    return reject(`${sku} 填写 ${number(total)} 件，超过可发 ${number(Math.min(row.max_quantity!, row.remaining!))} 件，${notApplied}。`);
  }
  if (quantity !== undefined) row.quantity = quantity;
  if (channel !== undefined) row.channel = channel;
  row.selected = true;
  return true;
}
async function open(selected: OpsProductRow[], quantities: Record<string, number> = {}, channels: Record<string, ShippingCartChannel> = {}, manualFnskus: Record<string, string> = {}) {
  if (busy.value) return;
  for (const row of selected) {
    const key = shippingCartKey(row);
    if (Object.hasOwn(quantities, key) && !validShippingCartQuantity(quantities[key])) {
      ElMessage.warning(`SKU ${row.localSku} 的发货量须为1至1000000的整数。`);
      return;
    }
    if (Object.hasOwn(channels, key) && !validShippingCartChannel(channels[key])) {
      ElMessage.warning(`SKU ${row.localSku} 的运输方式须为：空派、卡航或海派。`);
      return;
    }
  }
  const targets = selected
    .map(row => shippingPlanTarget(row))
    .filter(target => target != null);
  const invalid =
    targets.length !== selected.length
      ? "部分商品身份不完整，请重新选择。"
      : validateShippingTargets(targets);
  if (invalid) {
    ElMessage.warning(invalid);
    return;
  }
  refreshDraft = null;
  stopNames();
  controller?.abort();
  controller = new AbortController();
  const version = ++generation;
  owner = userStore.username;
  sourceRows = [...selected];
  scope.value = {
    operator: targets[0].operator,
    targets: targets.map(({ operator: _operator, ...target }) => {
      const value = manualFnskus[shippingCartKey({ sid: target.sid, asin: target.asin,
        sku: target.seller_sku, localSku: target.local_sku })];
      return value ? { ...target, manual_fnsku: value } : target;
    }),
    planning_mode: "manual"
  };
  rows.value = [];
  candidatesLoaded.value = false;
  preview.value = null;
  previewRequest.value = null;
  error.value = "";
  notice.value = "";
  batchInput.value = "";
  batchChannel.value = "";
  inputIssues.value = [];
  planDate.value = today();
  drawer.value = true;
  busy.value = true;
  try {
    const result = await fetchRestockShippingCandidates(
      { ...scope.value, prefill_suggestions: true },
      controller.signal
    );
    if (!active(version)) return;
    rows.value = tableRows(result.items, selected);
    candidatesLoaded.value = true;
    for (const product of selected) {
      const key = shippingCartKey(product);
      if (!Object.hasOwn(quantities, key) && !Object.hasOwn(channels, key)) continue;
      const matches = rows.value.filter(row => candidateKey(row) === key);
      if (!matches.length) inputIssues.value.push(`${product.localSku} 未取得发货库存，未填量。`);
      else fillPlanInput(matches, product.localSku, quantities[key], channels[key]);
    }
    void loadNames([...rows.value], version);
  } catch (e) {
    const detail = await failure(e);
    if (active(version)) error.value = detail;
  } finally {
    if (active(version)) busy.value = false;
  }
}
async function appendRows(products: OpsProductRow[], quantities: Record<string, number> = {}, channels: Record<string, ShippingCartChannel> = {}): Promise<boolean> {
  if (busy.value || !drawer.value || owner !== userStore.username) return false;
  const combined = new Map(sourceRows.map(row => [shippingCartKey(row), row]));
  for (const product of products) {
    const target = shippingPlanTarget(product), key = shippingCartKey(product);
    const original = sourceRows.find(row => row.localSku.trim().toLowerCase() === product.localSku.trim().toLowerCase());
    if (!target || target.operator !== scope.value.operator || (original && shippingCartKey(original) !== key) ||
      (Object.hasOwn(quantities, key) && !validShippingCartQuantity(quantities[key])) ||
      (Object.hasOwn(channels, key) && !validShippingCartChannel(channels[key]))) return false;
    if (!combined.has(key)) combined.set(key, product);
  }
  if (validateShippingTargets([...combined.values()].map(row => shippingPlanTarget(row)!))) return false;
  const unloaded = products.filter(product => !rows.value.some(row => candidateKey(row) === shippingCartKey(product)));
  const version = ++generation;
  controller?.abort();
  controller = new AbortController();
  busy.value = true;
  error.value = "";
  notice.value = "";
  inputIssues.value = [];
  try {
    let fresh: ShippingTableRow[] = [];
    if (unloaded.length) {
      const targets = unloaded.map(product => {
        const { operator: _operator, ...target } = shippingPlanTarget(product)!;
        const manual_fnsku = manualFnskuValues()[shippingCartKey(product)];
        return manual_fnsku ? { ...target, manual_fnsku } : target;
      });
      const result = await fetchRestockShippingCandidates({
        operator: scope.value.operator, targets, planning_mode: "manual", prefill_suggestions: true
      }, controller.signal);
      if (!active(version)) return false;
      fresh = tableRows(result.items.filter(row => row.operator === scope.value.operator &&
        unloaded.some(product => candidateKey(row) === shippingCartKey(product))), unloaded);
    }
    if (!active(version)) return false;
    const changedScope = combined.size !== sourceRows.length;
    sourceRows = [...combined.values()];
    const manualFnskus = manualFnskuValues();
    scope.value.targets = sourceRows.map(product => {
      const { operator: _operator, ...target } = shippingPlanTarget(product)!;
      const manual_fnsku = manualFnskus[shippingCartKey(product)];
      return manual_fnsku ? { ...target, manual_fnsku } : target;
    });
    rows.value.push(...fresh);
    for (const product of products) {
      const key = shippingCartKey(product);
      const matches = rows.value.filter(row => candidateKey(row) === key);
      if (!matches.length) inputIssues.value.push(`${product.localSku} 未取得发货库存，请刷新后核对。`);
      else if (Object.hasOwn(quantities, key) || Object.hasOwn(channels, key))
        fillPlanInput(matches, product.localSku, quantities[key], channels[key]);
    }
    if (changedScope || fresh.length || products.some(product =>
      Object.hasOwn(quantities, shippingCartKey(product)) || Object.hasOwn(channels, shippingCartKey(product)))) {
      refreshDraft = null;
      edit();
    }
    void loadNames(fresh, version);
    return true;
  } catch (e) {
    const detail = await failure(e);
    if (active(version)) error.value = detail;
    return false;
  } finally {
    if (active(version)) busy.value = false;
  }
}
function draftRows(): ShippingRowDraft[] {
  return rows.value.map(row => ({
    key: row.sourceKey || row.key, offerKey: candidateKey(row), operator: row.operator, wid: row.wid, fnsku: row.fnsku,
    quantity: row.quantity, channel: row.channel, product_group: row.product_group, transferSourceSid: row.transferSourceSid, manualStock: row.manualStock,
    product_group_previous: row.product_group_previous, groupEdited: row.groupEdited, selected: row.selected
  }));
}
function restoreDrafts(previous: ShippingRowDraft[]) {
  for (const row of rows.value) {
    const matches = previous.filter(old => old.key === row.key &&
      old.offerKey === candidateKey(row) && old.operator === row.operator && old.wid === row.wid && old.fnsku === row.fnsku);
    if (matches.length !== 1) continue;
    const old = matches[0];
    if (old.transferSourceSid) applyShippingTransfer(row, old.transferSourceSid);
    if (old.manualStock) applyManualShippingStock(row, true);
    row.quantity = old.quantity;
    row.channel = old.channel;
    if (old.groupEdited || old.product_group_previous == null || old.product_group !== old.product_group_previous)
      { row.product_group = old.product_group; row.groupEdited = true; }
    row.selected = old.selected && selectable(row);
  }
}
async function refreshRows() {
  if (formBusy.value || !active(generation)) return;
  const previous = !rows.value.length && refreshDraft ? refreshDraft : {
    rows: draftRows(),
    planDate: planDate.value
  };
  const version = generation + 1;
  await open([...sourceRows], {}, {}, manualFnskuValues());
  if (!active(version)) return;
  planDate.value = previous.planDate;
  if (error.value) {
    refreshDraft = previous;
    return;
  }
  restoreDrafts(previous.rows);
}
function manualFnskuValues(): Record<string, string> {
  return Object.fromEntries(scope.value.targets.filter(target => target.manual_fnsku).map(target => [
    shippingCartKey({ sid: target.sid, asin: target.asin, sku: target.seller_sku, localSku: target.local_sku }),
    target.manual_fnsku!
  ]));
}
function manualFnskuEdited(row: ShippingTableRow) {
  if (formBusy.value || !row.manual_fnsku_allowed) return;
  row.selected = false;
  edit();
}
async function applyManualFnsku(row: ShippingTableRow) {
  if (formBusy.value || !active(generation) || !row.manual_fnsku_allowed) return;
  const value = row.manualFnskuInput.trim();
  if (value && !/^[A-Za-z0-9]{1,80}$/.test(value)) {
    ElMessage.warning("FNSKU只能填写最多80位英文字母或数字。");
    return;
  }
  const target = scope.value.targets.find(target => shippingCartKey({ sid: target.sid,
    asin: target.asin, sku: target.seller_sku, localSku: target.local_sku }) === candidateKey(row));
  if (!target) return;
  if (value) target.manual_fnsku = value;
  else delete target.manual_fnsku;
  await refreshRows();
}
function removeDraft(key: string, rowKey?: string): boolean {
  if (formBusy.value || !active(generation)) return false;
  if (rowKey !== undefined) {
    if (!rows.value.some(row => row.key === rowKey && candidateKey(row) === key)) return false;
    if (rows.value.some(row => row.key !== rowKey && candidateKey(row) === key)) {
      rows.value = rows.value.filter(row => row.key !== rowKey);
      refreshDraft = null;
      inputIssues.value = [];
      edit();
      return true;
    }
  }
  const removed = sourceRows.filter(row => shippingCartKey(row) === key);
  if (!removed.length) return false;
  refreshDraft = null;
  sourceRows = sourceRows.filter(row => shippingCartKey(row) !== key);
  rows.value = rows.value.filter(row => candidateKey(row) !== key);
  scope.value.targets = scope.value.targets.filter(target => shippingCartKey({
    sid: target.sid, asin: target.asin, sku: target.seller_sku, localSku: target.local_sku
  }) !== key);
  inputIssues.value = [];
  edit();
  emit("removed", removed);
  return true;
}
function removeUnavailable(): number {
  if (formBusy.value || !active(generation)) return 0;
  const blocked = rows.value.filter(row => !selectable(row));
  const missing = [...missingTargets.value];
  let count = 0;
  for (const row of blocked) {
    if (removeDraft(candidateKey(row), row.key)) count++;
  }
  for (const target of missing) {
    if (removeDraft(shippingCartKey({ sid: target.sid, asin: target.asin,
      sku: target.seller_sku, localSku: target.local_sku }))) count++;
  }
  notice.value = `已从本地清单移除 ${count} 条不可发货数据。`;
  return count;
}
function clearDrafts(): boolean {
  if (formBusy.value || !active(generation)) return false;
  const removed = [...sourceRows];
  sourceRows = [];
  refreshDraft = null;
  rows.value = [];
  scope.value.targets = [];
  inputIssues.value = [];
  edit();
  emit("removed", removed);
  return true;
}
function applyBatchChannel(channel: unknown): string[] {
  if (formBusy.value || !active(generation) || !validShippingCartChannel(channel)) return [];
  const selected = rows.value.filter(row => row.selected && selectable(row));
  if (!selected.length) return [];
  if (selected.some(row => row.channel !== channel)) {
    selected.forEach(row => { row.channel = channel; });
    refreshDraft = null;
    edit();
  }
  notice.value = `已将 ${selected.length} 行运输方式设为${channel}。`;
  return selected.map(candidateKey).filter(key => rows.value.filter(row => candidateKey(row) === key).length === 1);
}
function changeTransfer(row: ShippingTableRow, sid: string) {
  if (formBusy.value || !active(generation)) return;
  applyShippingTransfer(row, sid);
  refreshDraft = null;
  edit();
}
function changeManualStock(row: ShippingTableRow) {
  if (formBusy.value || !active(generation)) return;
  applyManualShippingStock(row, !row.manualStock);
  refreshDraft = null;
  edit();
}
function applySuggestedShipping(): Record<string, number> {
  if (formBusy.value || !active(generation)) return {};
  const selected = rows.value.filter(row => row.selected);
  const quantities: Record<string, number> = {};
  let applied = 0;
  for (const row of selected) {
    const quantity = advisedModes(row).find(([mode]) => mode === row.channel)?.[1];
    const sameSku = selected.filter(other => other.sku.trim().toLowerCase() === row.sku.trim().toLowerCase());
    if (!selectable(row) || !Number.isSafeInteger(quantity) || quantity! <= 0 ||
      quantity! > 1000000 || quantity! > row.max_quantity! || quantity! > row.remaining! || sameSku.length !== 1) continue;
    row.quantity = quantity!;
    quantities[candidateKey(row)] = quantity!;
    applied++;
  }
  if (applied) { refreshDraft = null; edit(); }
  const skipped = selected.length - applied;
  notice.value = selected.length
    ? `已将 ${applied} 行填为当前运输方式的建议发货数量。${skipped ? `跳过 ${skipped} 行：无对应方式的正数建议、超出可发量、库存待核或同SKU多行，请逐行核对。` : ""}`
    : "请先勾选需要填量的商品。";
  return quantities;
}
function applyAvailableStock(): Record<string, number> {
  if (formBusy.value || !active(generation)) return {};
  const selected = rows.value.filter(row => row.selected);
  const quantities: Record<string, number> = {};
  let skipped = 0;
  for (const row of selected) {
    const sameSku = selected.filter(
      other => other.sku.trim().toLowerCase() === row.sku.trim().toLowerCase()
    );
    if (
      !selectable(row) || row.manualStock ||
      row.max_quantity! > 1000000 ||
      sameSku.length !== 1
    ) {
      skipped++;
      continue;
    }
    row.quantity = row.max_quantity!;
    quantities[candidateKey(row)] = row.quantity;
  }
  if (Object.keys(quantities).length) {
    refreshDraft = null;
    edit();
  }
  notice.value = selected.length
    ? `已将 ${Object.keys(quantities).length} 行发货量填为可用库存。${skipped ? `跳过 ${skipped} 行：库存待核、不可发、超出单行上限或同SKU多行，请逐行核对。` : ""}`
    : "请先勾选需要填量的商品。";
  return quantities;
}
defineExpose({
  open,
  appendRows,
  removeDraft,
  removeUnavailable,
  unavailableCount,
  draftRows,
  restoreDrafts,
  clearDrafts,
  applyBatchChannel,
  applyAvailableStock,
  applySuggestedShipping,
  stop
});

async function importSkus() {
  if (busy.value || !drawer.value || owner !== userStore.username) return;
  const parsed = parsePlanSkuInput(batchInput.value, { shipping: true });
  inputIssues.value = [...parsed.issues];
  if (!parsed.items.length && !parsed.issues.length) inputIssues.value = ["请输入SKU。"];
  if (parsed.issues.length || !parsed.items.length) return;
  const selectedChannel = batchChannel.value;
  const skuKey = (sku: string) => sku.trim().toLocaleLowerCase("en-US");
  const existingSkus = new Set(rows.value.map(row => skuKey(row.sku)));
  const missing = parsed.items.filter(item => !existingSkus.has(skuKey(item.sku)));
  controller?.abort();
  controller = new AbortController();
  const version = ++generation;
  busy.value = true;
  importing.value = true;
  error.value = "";
  notice.value = "";
  try {
    const found = missing.length
      ? await resolvePlanSkuRows(missing.map(item => item.sku), scope.value.operator, controller.signal)
      : { items: [], issues: [] };
    if (!active(version)) return;
    inputIssues.value.push(...found.issues);
    const products: OpsProductRow[] = [];
    const identityFields = ["sid", "asin", "seller_sku", "local_sku"] as const;
    for (const product of found.items) {
      const target = shippingPlanTarget(product);
      if (!target || target.operator !== scope.value.operator) {
        inputIssues.value.push(`${product.localSku} 商品身份或运营待核，未加入。`);
        continue;
      }
      const original = scope.value.targets.find(item => skuKey(item.local_sku) === skuKey(target.local_sku));
      if (original && identityFields.some(field => original[field] !== target[field])) {
        inputIssues.value.push(`${target.local_sku} 商品身份已变化，请刷新后重新选择指定链接，未加入。`);
        continue;
      }
      const targets = [...scope.value.targets.map(item => ({ ...item, operator: scope.value.operator })),
        ...products.map(item => shippingPlanTarget(item)!).filter(item =>
          !scope.value.targets.some(previous => identityFields.every(field => previous[field] === item[field])))]
        .filter(item => skuKey(item.local_sku) !== skuKey(target.local_sku));
      const invalid = validateShippingTargets([...targets, original ? { ...original, operator: scope.value.operator } : target]);
      if (invalid) inputIssues.value.push(`${target.local_sku} ${invalid}`);
      else products.push(product);
    }
    let candidates: ShippingTableRow[] = [];
    if (products.length) {
      const targets = products.map(product => {
        const { operator: _operator, ...target } = shippingPlanTarget(product)!;
        return target;
      });
      const result = await fetchRestockShippingCandidates({
        operator: scope.value.operator, targets, planning_mode: "manual", prefill_suggestions: true
      }, controller.signal);
      if (!active(version)) return;
      candidates = tableRows(result.items.filter(row => row.operator === scope.value.operator &&
        products.some(product => shippingCartKey(product) === candidateKey(row))), products);
    }
    const addedSkus = new Set<string>();
    let filled = 0;
    let changed = false;
    for (const item of parsed.items) {
      const channel = selectedChannel || item.channel;
      const key = skuKey(item.sku);
      const current = rows.value.filter(row => skuKey(row.sku) === key);
      const matches = current.length ? current : candidates.filter(row => skuKey(row.sku) === key);
      if (!matches.length) {
        if (existingSkus.has(key) || products.some(product => skuKey(product.localSku) === key))
          inputIssues.value.push(`${item.sku} 未取得发货库存，未填量。`);
        continue;
      }
      if (item.quantity == null && channel == null) {
        if (!current.length) {
          rows.value.push(...matches);
          addedSkus.add(key);
          changed = true;
        }
        filled++;
        continue;
      }
      if (!fillPlanInput(matches, item.sku, item.quantity, channel)) continue;
      const row = matches[0];
      changed = true;
      if (!current.length) {
        rows.value.push(row);
        addedSkus.add(key);
      }
      filled++;
    }
    for (const product of products.filter(product => addedSkus.has(skuKey(product.localSku)))) {
      if (!scope.value.targets.some(target => skuKey(target.local_sku) === skuKey(product.localSku))) {
        const { operator: _operator, ...target } = shippingPlanTarget(product)!;
        scope.value.targets.push(target);
      }
      if (!sourceRows.some(source => skuKey(source.localSku) === skuKey(product.localSku)))
        sourceRows.push(product);
    }
    void loadNames(rows.value.filter(row => addedSkus.has(skuKey(row.sku))), version);
    if (changed) {
      refreshDraft = null;
      preview.value = null;
      previewRequest.value = null;
    }
    if (filled) {
      notice.value = `已匹配 ${filled} 个 SKU · 新增 ${addedSkus.size} 个；未填数量或运输方式时保留原值。`;
    }
  } catch (e) {
    const detail = await failure(e);
    if (active(version)) error.value = detail;
  } finally {
    if (active(version)) {
      busy.value = false;
      importing.value = false;
    }
  }
}

function request(): RestockShippingRequest {
  const liveSkuByKey = new Map(
    rows.value.filter(row => row.fnsku_source === "live")
      .map(row => [row.sourceKey || row.key, row.sku])
  );
  return {
    layout_version: "operator-summary-v1",
    operator: scope.value.operator,
    targets: scope.value.targets.map(target => ({ ...target })),
    planning_mode: scope.value.planning_mode,
    plan_date: planDate.value,
    channel: "",
    product_attribute: "",
    selections: shippingSelections(rows.value, true).map(selection => {
      const sku = liveSkuByKey.get(selection.key);
      return sku ? { ...selection, sku } : selection;
    })
  };
}
async function previewPlan() {
  if (formBusy.value) return;
  error.value = shippingSelectionError(rows.value, planDate.value, true);
  if (error.value) return;
  const version = generation;
  const payload = request();
  payload.record_key = shippingRecordKey();
  busy.value = true;
  notice.value = "";
  try {
    const result = await previewRestockShipping(payload, controller?.signal);
    if (!active(version)) return;
    if (!result.tickets.length) throw new Error("暂无可汇总商品，请修改选择。");
    preview.value = result;
    previewRequest.value = payload;
    notice.value = [result.record_warning || (result.record_id ? "本次预览已保存到制作记录。" : ""),
      result.name_memory_warning].filter(Boolean).join(" ");
  } catch (e) {
    const detail = await failure(e);
    if (active(version)) error.value = detail;
  } finally {
    if (active(version)) busy.value = false;
  }
}
async function download() {
  if (formBusy.value || !preview.value || !previewRequest.value || !canExport.value) return;
  const version = generation;
  busy.value = true;
  error.value = "";
  notice.value = "";
  try {
    const { blob, filename, recordWarning, recordId } = await exportRestockShipping(
      previewRequest.value,
      controller?.signal
    );
    if (!active(version)) return;
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    // A deliberate new download rechecks current stock. Only an uncertain retry
    // keeps the old key and may recover its already generated file.
    previewRequest.value = { ...previewRequest.value, record_key: shippingRecordKey() };
    notice.value = recordWarning
      ? "草稿已下载，但本次制作记录未保存，请联系管理员核对记录服务。"
      : recordId ? "草稿已下载并保存到制作记录，可再次下载；请按现有流程提计划。"
      : "已下载草稿，请按现有流程提计划。";
  } catch (e) {
    const detail = await failure(e);
    if (active(version)) {
      error.value = detail;
      const status = (e as { response?: { status?: number } })?.response?.status;
      if (status && status >= 400 && status < 500) {
        // A rejected recheck invalidates the old preview. Network and server
        // errors leave the result uncertain, so retries retain the same key.
        preview.value = null;
        previewRequest.value = null;
      } else {
        notice.value = "下载结果尚未确认；可重试本次下载，或在制作记录中查看结果。";
      }
    }
  } finally {
    if (active(version)) busy.value = false;
  }
}
function edit() {
  preview.value = null;
  previewRequest.value = null;
  error.value = "";
  notice.value = "";
}
function stop() {
  stopNames();
  batchChannel.value = "";
  generation++;
  controller?.abort();
  controller = undefined;
  drawer.value = false;
  busy.value = false;
  rows.value = [];
  candidatesLoaded.value = false;
  preview.value = null;
  previewRequest.value = null;
  sourceRows = [];
  refreshDraft = null;
  scope.value = { operator: "", targets: [] };
  batchInput.value = "";
  inputIssues.value = [];
  importing.value = false;
}
function closePanel() { emit("closed"); stop(); }
watch(() => userStore.username, stop);
watch(drawer, visible => {
  if (!visible) stop();
});
watch(busy, value => emit("busy-change", value), { flush: "sync" });
watch(() => [planDate.value, rows.value.map(row => [row.key, row.selected, row.quantity,
  row.channel, row.product_group, row.fnsku, row.manualFnskuInput])], () => {
  preview.value = null;
  previewRequest.value = null;
}, { deep: true, flush: "sync" });
watch([formBusy, preview], applyPendingNames);
onBeforeUnmount(stop);
onDeactivated(stop);
</script>

<template>
  <ShippingPlanShell v-model="drawer" :embedded="props.embedded" :busy="formBusy"
    :inert="props.inert || undefined" @closed="closePanel">
    <div class="shipping-batch">
      <div class="shipping-summary">
        <span>
          {{ scope.operator }} · {{ scope.targets.length }} 个商品 ·
          草稿不锁库存
        </span>
        <ShippingPlanRecords v-if="!props.embedded" :active="drawer" :disabled="formBusy" />
        <ApprovalRecords v-if="!props.embedded" source="restock" :active="drawer" :disabled="formBusy" />
        <span v-if="rows.length && !preview">
          可发 {{ stockSummary.ready }} · 无库存 {{ stockSummary.empty }} ·
          待处理
          {{ stockSummary.pending }}
        </span>
      </div>
      <p
        v-if="rows.some(row => row.signed_available > 0)"
        class="shipping-warning"
      >
        含签收待上架，装箱前核实实物
      </p>
      <p v-if="busy" role="status">正在核对库存与计划…</p>
      <p v-if="error" class="shipping-error" role="alert">{{ error }}</p>
      <p v-if="notice" role="status">{{ notice }}</p>
      <template v-if="!preview">
        <p>品名优先使用在线海关资料，缺少时暂用产品名称；原商品名保留不变。仅汇总数据，不按品名数自动拆票，由运营判断。</p>
        <el-form label-position="top" @submit.prevent>
          <el-form-item v-if="!props.embedded" label="批量SKU输入" class="shipping-sku-input">
            <el-input
              v-model="batchInput"
              type="textarea"
              :autosize="{ minRows: 2, maxRows: 5 }"
              :disabled="formBusy"
              placeholder="每行一个SKU，或从表格复制：SKU、品名、发货量"
              aria-label="批量SKU及发货量"
            />
            <div class="shipping-input-actions">
              <span>所选运输方式立即应用于已勾选行，并用于后续导入。</span>
              <div class="shipping-input-submit">
                <el-button
                  class="studio-ghost"
                  :disabled="formBusy || !selectedCount"
                  aria-label="将已勾选商品的发货量填为可用库存"
                  @click="applyAvailableStock"
                  >一键使用可用库存</el-button
                >
                <el-button class="studio-ghost" :disabled="formBusy || !selectedCount"
                  aria-label="按当前运输方式应用已勾选商品的建议发货数量"
                  @click="applySuggestedShipping">应用建议发货数量</el-button>
                <el-button class="studio-ghost" :disabled="formBusy || !unavailableCount"
                  @click="removeUnavailable">一键移除不可发货（{{ unavailableCount }}）</el-button>
              <label for="shipping-plan-batch-channel">批量运输方式</label>
              <el-select id="shipping-plan-batch-channel" v-model="batchChannel" class="shipping-batch-channel"
                aria-label="计划批量运输方式" placeholder="保留原方式" clearable :disabled="formBusy" @change="applyBatchChannel">
                <el-option v-for="channel in shippingTransportOptions" :key="channel" :label="channel" :value="channel" />
              </el-select>
              <el-button
                class="studio-ghost"
                :disabled="formBusy || !batchInput.trim()"
                :loading="importing"
                @click="importSkus"
              >导入并填入</el-button>
              </div>
            </div>
          </el-form-item>
            <details v-if="inputIssues.length" class="shipping-input-issues" open>
              <summary role="alert">{{ inputIssues.length }} 项未填入，请核对原因</summary>
              <ul>
                <li v-for="(issue, index) in inputIssues" :key="index">{{ issue }}</li>
              </ul>
            </details>
          <el-form-item label="计划日期" required class="plan-date">
            <el-date-picker
              v-model="planDate"
              type="date"
              value-format="YYYY-MM-DD"
              :disabled="formBusy"
              aria-label="发货计划日期"
            />
          </el-form-item>
          <div v-for="target in missingTargets" :key="`${target.sid}/${target.asin}/${target.seller_sku}/${target.local_sku}`" class="shipping-missing">
            <span>{{ target.local_sku }} · 未取得发货库存，请刷新后核对。</span>
            <el-button text class="studio-ghost" :disabled="formBusy" :aria-label="`移除 ${target.local_sku}`"
              @click="removeDraft(shippingCartKey({sid: target.sid, asin: target.asin, sku: target.seller_sku, localSku: target.local_sku}))">移除</el-button>
          </div>
          <el-table
            :data="rows"
            row-key="key"
            class="studio-table shipping-table"
            :aria-busy="busy"
          >
            <el-table-column width="44" align="center">
              <template #header>
                <el-checkbox
                  v-model="allSelected"
                  :indeterminate="partiallySelected"
                  :disabled="formBusy || !selectableRows.length"
                  aria-label="全选可发商品"
                />
              </template>
              <template #default="{ row }">
                <el-checkbox
                  v-model="row.selected"
                  :disabled="formBusy || !selectable(row)"
                  :aria-label="`选择 ${row.sku} ${row.warehouse}`"
                />
              </template>
            </el-table-column>
            <el-table-column label="SKU / 商品" min-width="230">
              <template #default="{ row }">
                <div class="shipping-product">
                  <el-image
                    class="shipping-thumb"
                    :src="localProductImage(row.imageUrl, true)"
                    fit="contain"
                    :alt="row.product_name || row.sku"
                  >
                    <template #error><span>—</span></template>
                  </el-image>
                  <div class="shipping-product-text">
                    <b>{{ row.sku }}</b>
                    <span
                      class="shipping-product-name"
                      :title="row.product_name"
                    >
                      {{ row.product_name || "—" }}
                    </span>
                    <span class="shipping-meta">
                      {{ row.shop }} · {{ row.warehouse }}
                    </span>
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="合并品名" min-width="220">
              <template #default="{ row }">
                <el-input
                  v-model="row.product_group"
                  :maxlength="120"
                  :disabled="formBusy"
                  :aria-label="`${row.sku} ${row.warehouse} 合并品名`"
                  @update:model-value="groupEdited(row)"
                />
                <span v-if="row.nameLoading" class="shipping-meta shipping-name-progress" role="status">
                  <el-icon class="is-loading"><Loading /></el-icon>正在读取合并品名…
                </span>
                <span v-else-if="row.nameError" class="shipping-meta" role="status">
                  品名读取失败，暂用当前品名
                  <el-button link :disabled="formBusy" @click="loadNames([row])">重试</el-button>
                </span>
                <span v-if="row.product_group_source && !row.nameError" class="shipping-meta">{{ row.product_group_source }}</span>
                <span v-if="row.product_group_remembered && row.product_group === row.product_group_previous" class="shipping-meta">已带入本账号记录</span>
                <el-button v-if="row.product_group_suggestion && row.product_group !== row.product_group_suggestion"
                  link :disabled="formBusy"
                  @click="groupEdited(row); row.product_group = row.product_group_suggestion">
                  采用历史品名：{{ row.product_group_suggestion }}
                </el-button>
                <details v-if="row.product_group_history?.length" class="shipping-meta">
                  <summary>最近合并品名记录</summary>
                  <p v-for="(change, index) in row.product_group_history" :key="index">
                    {{ change.before }} → {{ change.after }} · {{ change.actor_name }} · {{ change.at }}
                  </p>
                </details>
              </template>
            </el-table-column>
            <el-table-column label="计划发货量" width="132" align="right">
              <template #default="{ row }">
                <el-input-number
                  v-if="selectable(row)"
                  v-model="row.quantity"
                  :min="0"
                  :max="Math.max(row.max_quantity ?? 0, row.quantity ?? 0)"
                  :precision="0"
                  :disabled="formBusy || !row.selected"
                  :aria-label="`${row.sku} ${row.warehouse} 发货量`"
                />
                <span v-else>—</span>
              </template>
            </el-table-column>
            <el-table-column label="MSKU / FNSKU" min-width="172">
              <template #default="{ row }">
                <div class="shipping-listing">
                  <span>{{ row.msku || "—" }}</span>
                  <template v-if="row.manual_fnsku_allowed">
                    <el-input
                      v-model="row.manualFnskuInput"
                      :disabled="formBusy"
                      :maxlength="80"
                      :aria-label="`${row.sku} 本次计划FNSKU`"
                      placeholder="本次计划FNSKU"
                      @input="manualFnskuEdited(row)"
                    />
                    <span class="shipping-meta">仅本次计划 · 不回写领星</span>
                    <span v-if="row.fnsku_source === 'manual'" class="shipping-meta">已应用人工填写</span>
                    <el-button text class="studio-ghost" :disabled="formBusy" @click="applyManualFnsku(row)">
                      应用并核对库存
                    </el-button>
                  </template>
                  <span v-else class="shipping-meta">{{ row.fnsku || "—" }}</span>
                  <span v-if="row.fnsku_source === 'live'" class="shipping-meta">领星实时回查</span>
                  <span v-if="row.listing_issue" class="shipping-warning">{{ row.listing_issue }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="运输方式" width="132">
              <template #default="{ row }">
                <el-select
                  v-if="selectable(row)"
                  v-model="row.channel"
                  :disabled="formBusy || !row.selected"
                  placeholder="请选择"
                  :aria-label="`${row.sku} ${row.warehouse} 运输方式`"
                >
                  <el-option
                    v-for="channel in shippingTransportOptions"
                    :key="channel"
                    :label="channel"
                    :value="channel"
                  />
                </el-select>
                <span v-else>{{ row.channel || "—" }}</span>
              </template>
            </el-table-column>
            <el-table-column label="可发 / 状态" min-width="162">
              <template #default="{ row }">
                <div v-if="selectable(row)" class="shipping-stock">
                  <b v-if="row.manualStock" class="shipping-warning">人工填报 {{ number(row.quantity) }} 件</b>
                  <b v-else><template v-if="row.transferSourceSid">可安排 </template>{{ number(row.max_quantity) }} 件<template v-if="row.transferSourceSid">（含待调拨）</template></b>
                  <span v-if="row.manualStock" class="shipping-meta">系统仓库 {{ number(row.available) }} 件 · 未核实，待仓库确认；随审批备注提交。</span>
                  <span v-if="row.transferSourceSid" class="shipping-meta">本店可发 {{ number(row.transferBaseMax) }} 件 · 本次待调拨 {{ number(Math.max(0, (row.quantity || 0) - (row.transferBaseMax || 0))) }} 件</span>
                  <span v-if="row.suggested_quantity > 0" class="shipping-meta"
                    >建议 {{ suggestionLabel(row) }}</span
                  >
                </div>
                <div v-else class="shipping-stock">
                  <span class="shipping-warning">{{ row.status }}</span>
                  <span class="shipping-meta"
                    >仓库 {{ number(row.available) }}</span
                  >
                  <span v-if="row.signed_available > 0" class="shipping-meta">
                    签收待上架 {{ number(row.signed_available) }}
                  </span>
                </div>
                <el-button v-if="row.manual_stock_allowed" link :disabled="formBusy || !!row.transferSourceSid"
                  :aria-label="`${row.sku} ${row.manualStock ? '取消人工填报' : '人工填写发货量'}`"
                  @click="changeManualStock(row)">{{ row.manualStock ? '取消人工填报' : '人工填写发货量' }}</el-button>
                <template v-if="row.transfer_sources?.length && !row.manualStock">
                  <el-select v-model="row.transferSourceSid" clearable :disabled="formBusy"
                    :aria-label="`${row.sku} 调出店铺`" placeholder="跨店调拨（仅记录）"
                    @change="value => changeTransfer(row, value || '')">
                    <el-option v-for="source in row.transfer_sources" :key="source.sid" :value="source.sid"
                      :label="`${source.shop} · 可调 ${source.available} 件`" />
                  </el-select>
                  <span v-if="row.transferSourceSid" class="shipping-meta">超出本店可发部分记为调拨，待仓库办理并核对标签；不改库存。</span>
                </template>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="78">
              <template #default="{ row }">
                <el-button text class="studio-ghost" :disabled="formBusy" :aria-label="`移除 ${row.sku} ${row.warehouse} ${row.channel || '未选运输方式'}`"
                  @click="removeDraft(candidateKey(row), row.key)">移除</el-button>
              </template>
            </el-table-column>
            <template #empty>
              {{ busy ? "正在核对库存与计划…" : "暂无可发商品" }}
            </template>
          </el-table>
        </el-form>
      </template>
      <template v-else>
        <div class="shipping-preview-total" role="status" aria-label="本批发货合计">
          <b>本批数据汇总 · {{ planDate }}</b>
          <span v-if="preview.summary">
            {{ previewGroupCount }} 个品名 · {{ preview.summary.sku_count }} 个 SKU · {{ number(preview.summary.quantity) }} 件
          </span>
          <span v-if="preview.summary" class="shipping-total-weight">
            总重量 {{ kilograms(preview.summary.weight_kg) }} · 体积重 {{ kilograms(preview.summary.volume_weight_kg) }} · 计费重估算 {{ kilograms(preview.summary.estimated_chargeable_weight_kg) }}
          </span>
        </div>
        <section
          v-for="ticket in preview.tickets"
          :key="ticket.ticket"
          class="shipping-row"
        >
          <div class="shipping-summary">
            <b
              >{{ ticket.shop }} ·
              {{ ticket.warehouse }} · {{ ticket.channel }}</b
            >
            <span
              >{{ ticket.group_count }} 个品名 · {{ ticket.sku_count }} 个 SKU · {{ number(ticket.quantity) }} 件</span
            >
          </div>
          <p class="shipping-ticket-metrics">
            总重量 {{ kilograms(ticket.weight_kg) }} · 体积重 {{ kilograms(ticket.volume_weight_kg) }} · 计费重估算 {{ kilograms(ticket.estimated_chargeable_weight_kg) }} · {{ ticket.cargo_type }}
          </p>
          <p v-for="item in ticket.items.filter(item => item.transfer_record)" :key="`transfer-${item.key}`" class="shipping-warning">
            调拨安排：{{ item.sku }} · {{ item.transfer_record?.source_shop }} → {{ item.shop }} · {{ item.transfer_record?.quantity }} 件；待仓库实际调拨并核对标签，网站未执行库存变更。
          </p>
          <p v-for="item in ticket.items.filter(item => item.manual_stock_record)" :key="`manual-stock-${item.key}`" class="shipping-warning">
            人工填报：{{ item.sku }} · {{ item.manual_stock_record?.quantity }} 件；库存未核实，待仓库确认，随飞书备注说明提交，网站未修改库存。
          </p>
          <p v-if="ticket.dispatch_ready === false" class="shipping-warning" role="alert">
            待凑货 · {{ ticket.dispatch_note }}
          </p>
          <p v-if="ticket.packaging_note" class="shipping-warning" role="status">
            {{ ticket.packaging_note }}
          </p>
          <el-table
            :data="ticket.items"
            row-key="key"
            class="studio-table shipping-table"
          >
            <el-table-column prop="sku" label="SKU" min-width="170" />
            <el-table-column
              prop="product_name"
              label="产品中文名"
              min-width="240"
              show-overflow-tooltip
            />
            <el-table-column prop="product_group" label="合并品名" min-width="190" show-overflow-tooltip />
            <el-table-column label="计划发货量" width="132" align="right">
              <template #default="{ row }">{{ number(row.quantity) }}</template>
            </el-table-column>
            <el-table-column prop="msku" label="MSKU" min-width="190" />
            <el-table-column prop="fnsku" label="FNSKU" min-width="150" />
          </el-table>
        </section>
        <p>下载时重新核对库存，正式提交前请复查。</p>
      </template>
    </div>
    <template #footer>
      <div class="shipping-footer">
        <span class="shipping-selection-total" role="status" aria-label="所选发货合计">
          合计 {{ selectedTotals.skuCount }} 个 SKU · 发货 {{ number(selectedTotals.quantity) }} 件
        </span>
        <el-button class="studio-ghost" :disabled="formBusy" @click="closePanel"
          >关闭</el-button
        >
        <el-button
          v-if="sourceRows.length"
          class="studio-ghost"
          :disabled="formBusy"
          @click="refreshRows"
          >刷新库存</el-button
        >
        <el-button
          v-if="preview"
          class="studio-ghost"
          :disabled="formBusy"
          @click="edit"
          >返回修改</el-button
        >
        <el-button
          v-if="!preview"
          class="studio-primary"
          :loading="busy"
          :disabled="formBusy || !selectedCount"
          @click="previewPlan"
          >查看数据汇总（{{ selectedCount }}）</el-button
        >
        <el-button
          v-else
          class="studio-primary"
          :loading="busy"
          :disabled="formBusy || !canExport"
          @click="download"
          >下载草稿</el-button
        >
        <ApprovalEntry
          source="restock"
          :active="drawer"
          :get-input="() => previewRequest!"
          :disabled="formBusy || !canExport || !previewRequest"
        />
      </div>
    </template>
  </ShippingPlanShell>
</template>

<style scoped lang="scss">
.shipping-batch {
  color: var(--ink-strong);
  font-size: var(--text-md);
  line-height: 1.6;
  overflow-wrap: anywhere;
  p {
    margin: 8px 0;
  }
  :deep(.el-form-item__label),
  :deep(.el-input__inner),
  :deep(.el-textarea__inner),
  :deep(.el-select__selected-item),
  :deep(.el-checkbox__label) {
    font-size: var(--text-md);
  }
  :deep(.el-checkbox) {
    height: auto;
    white-space: normal;
  }
  :deep(.el-checkbox__label) {
    white-space: normal;
  }
}
.shipping-sku-input {
  margin-top: 16px;
  :deep(.el-form-item__content) {
    display: block;
  }
}
.shipping-input-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
  margin-top: 8px;
  color: var(--ink-muted);
  font-size: var(--text-base);
  :deep(.el-button) {
    margin-left: 0;
  }
}
.shipping-input-issues {
  margin-top: 8px;
  color: var(--warning-ink);
  font-size: var(--text-base);
  ul {
    max-height: 180px;
    margin: 8px 0;
    padding-left: 20px;
    overflow-y: auto;
  }
}
.shipping-input-submit { display: flex; flex-wrap: wrap; align-items: center; gap: inherit; }
.shipping-batch-channel { width: 11em; font-size: var(--text-base); }
.plan-date {
  max-width: 220px;
  margin-top: 16px;
}
.shipping-summary {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px 16px;
}
.shipping-missing { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 0; border-bottom: 1px solid var(--line); color: var(--warning-ink); font-size: var(--text-reading); }
.shipping-table {
  :deep(th.el-table__cell),
  :deep(td.el-table__cell) {
    padding: 8px 0;
    color: var(--ink-strong);
    font-size: var(--text-md);
  }
  :deep(.cell) {
    overflow-wrap: anywhere;
  }
  :deep(.el-input-number),
  :deep(.el-select) {
    width: 100%;
  }
  :deep(.el-input-number__decrease),
  :deep(.el-input-number__increase) {
    width: 24px;
  }
  :deep(.el-input-number .el-input__wrapper) {
    padding-inline: 28px;
  }
}
.shipping-product {
  display: flex;
  align-items: center;
  gap: 8px;
}
.shipping-thumb {
  flex: 0 0 36px;
  width: 36px;
  height: 36px;
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
  background: var(--surface-base);
  :deep(.el-image__error) {
    background: var(--surface-base);
  }
}
.shipping-product-text {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
}
.shipping-product-name {
  overflow: hidden;
  font-size: var(--text-base);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.shipping-meta {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.shipping-listing,
.shipping-stock {
  display: flex;
  flex-direction: column;
}
.shipping-stock b {
  font-variant-numeric: tabular-nums;
}
.shipping-preview-total {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  padding: 12px 0;
  font-variant-numeric: tabular-nums;
  .shipping-total-weight {
    flex-basis: 100%;
    color: var(--ink-body);
  }
}
.shipping-ticket-metrics {
  color: var(--ink-body);
  font-variant-numeric: tabular-nums;
}
.shipping-name-progress {
  display: flex;
  align-items: center;
  gap: 4px;
}
.shipping-row {
  padding: 16px 0;
  border-top: 1px solid var(--line);
}
.shipping-warning {
  color: var(--warning-ink);
}
.shipping-error {
  color: var(--danger-ink);
}
.shipping-footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
  :deep(.el-button) {
    font-size: var(--text-md);
    margin-left: 0;
  }
}
.shipping-selection-total {
  align-self: center;
  margin-right: auto;
  color: var(--ink-strong);
  font-size: var(--text-md);
  font-variant-numeric: tabular-nums;
}
</style>
