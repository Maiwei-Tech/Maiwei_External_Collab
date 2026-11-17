<script setup lang="ts">
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import { computed, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import type { OpsProductRow } from "@/api/ops-terminal";
import { parsePlanSkuInput } from "../plan-sku-input";
import { resolvePlanSkuRows } from "../plan-sku-lookup";
import { purchaseCartKey, validPurchaseCartQuantity } from "../purchase-cart";
import PurchasePlanShell from "./PurchasePlanShell.vue";
import {
  checkPurchasePlans,
  executePurchasePlanBatch,
  previewPurchasePlanBatch,
  readPurchasePlanBatch,
  purchasePlanOptions,
  purchasePlanOptionsBatch,
  type PurchasePlanOptions,
  readPurchaseAction,
  type PurchaseAction,
  type PurchaseIdentity,
  type WarehouseRecommendation,
  type PurchasePlanCheckTarget,
  type PurchasePlanCheckRow
} from "@/api/purchase-actions";
import {
  matchPurchasePlanCheck,
  purchasePlanSummary,
  purchaseSupplySummary,
  purchasePlanData,
  purchasePlanStorageKey,
  purchasePlanTarget,
  purchaseQuantitySuggestion,
  validatePlanShops,
  validatePlanTargets,
  type PlanBatchEntry
} from "../purchase-plan-batch";

interface PlanEntry extends PlanBatchEntry {
  planSid: string;
  shops: { sid: string; name: string }[];
  warehouses?: { wid: number; name: string }[];
  warehouseRecommendation?: WarehouseRecommendation;
  warehouseCleared?: boolean;
  quantity: number | undefined;
  wid: number | undefined;
  expectDate: string;
  remark: string;
  optionsLoaded: boolean;
  sourceIdentity?: PurchaseIdentity;
  check?: PurchasePlanCheckRow;
  checkConfirmed?: boolean;
  additionalFingerprint?: string;
}
const props = defineProps<{ embedded?: boolean }>();
const emit = defineEmits<{ updated: []; submitted: []; created: [rows: OpsProductRow[]]; removed: [row: OpsProductRow]; closed: []; "busy-change": [value: boolean]; "locked-change": [value: boolean] }>();
const userStore = useUserStoreHook();
const submitterSignature = computed(
  () =>
    `（${(userStore.nickname || userStore.username).trim().replace(/\s+/g, " ")}）`
);
const drawer = ref(false);
const busy = ref(false);
const owner = ref("");
const batchOperator = ref("");
const entries = ref<PlanEntry[]>([]);
const localProductImage = usePublicImageDisplay(() => drawer.value || props.embedded ? entries.value.map(entry => entry.target.imageUrl) : []);
const totals = computed(() => purchasePlanSummary(entries.value));
const error = ref("");
const progress = ref("");
const sharedRemark = ref("");
const checkedAt = ref("");
const syncWarning = computed(() => [...new Set(
  entries.value.map(entry => entry.check?.sync_warning).filter(Boolean)
)].join("；"));
const skuInput = ref("");
const skuNotice = ref("");
let skuController: AbortController | undefined;
let generation = 0;
let closedEmitted = false;
let sourceRows: OpsProductRow[] = [];
let sourceQuantities: Record<string, number> = {};
const draftKey = (entry: PlanEntry, account: string) =>
  `purchase-fields:${JSON.stringify([account, entry.target.operator, entry.target.localSku, entry.target.identity])}`;
const batchRemarkKey = (account: string, operator: string) =>
  `purchase-batch-remark:${JSON.stringify([account, operator.trim(), entries.value.map(entry =>
    JSON.stringify([entry.target.identity.sid, entry.target.identity.asin, entry.target.identity.seller_sku, entry.target.localSku])).sort()])}`;
function saveFields() {
  if (!drawer.value || owner.value !== userStore.username) return;
  try {
    const key = batchRemarkKey(owner.value, batchOperator.value);
    if (sharedRemark.value.trim() && entries.value.some(entry => !entry.submitted && entry.action?.status !== "success"))
      sessionStorage.setItem(key, sharedRemark.value);
    else sessionStorage.removeItem(key);
  } catch { ElMessage.warning("批次备注未能保存，请保持页面并检查浏览器存储。"); }
  for (const entry of entries.value) {
    const key = draftKey(entry, owner.value);
    try {
      if (entry.action || entry.submitted) sessionStorage.removeItem(key);
      else sessionStorage.setItem(key, JSON.stringify({
        quantity: entry.quantity ?? null, planSid: entry.planSid, wid: entry.wid ?? null,
        warehouseCleared: Boolean(entry.warehouseCleared),
        expectDate: entry.expectDate, remark: entry.remark,
        sourceQuantity: sourceQuantities[purchaseCartKey({sid:entry.target.identity.sid,localSku:entry.target.localSku})] ?? null
      }));
    } catch { ElMessage.warning("采购填写内容未能保存，请保持页面并检查浏览器存储。"); }
  }
}
const drafts = computed(() =>
  entries.value.filter(
    entry =>
      !entry.skip &&
      entry.action?.status !== "success" &&
      (!entry.action || !entry.checkConfirmed)
  )
);
const prepared = computed(() =>
  entries.value.filter(
    entry => !entry.skip && entry.action?.status === "prepared"
  )
);
const skippedCount = computed(
  () =>
    new Set(
      entries.value
        .filter(entry => entry.skip)
        .map(entry => entry.target.localSku.toLocaleLowerCase("en-US"))
    ).size
);
const existingCount = computed(
  () =>
    new Set(
      entries.value
        .filter(entry => entry.check?.status === "existing")
        .map(entry => entry.target.localSku.toLocaleLowerCase("en-US"))
    ).size
);
const ready = computed(
  () =>
    entries.value.length > 0 &&
    !validatePlanShops(entries.value) &&
    entries.value.every(
      entry =>
        entry.skip ||
        (!entry.error &&
          (entry.action?.status === "success" ||
            (entry.action?.status === "prepared" && entry.checkConfirmed)))
    )
);
const unresolved = computed(() =>
  entries.value.some(
    entry =>
      ["checking", "running", "unknown"].includes(entry.action?.status || "") ||
      (entry.submitted && (!entry.action || entry.action.status === "prepared"))
  )
);
const pendingNotice = computed(() => unresolved.value && !busy.value
  ? "原采购请求的结果待确认，请勿重复创建。请点击“刷新提交结果”，或到“提交记录”核查原结果。"
  : "");
const locked = computed(() => drawer.value && (unresolved.value || entries.value.some(
  entry => entry.submitted || (entry.action && entry.action.status !== "prepared")
)));
watch(locked, value => emit("locked-change", value), {immediate:true,flush:"sync"});
const identityKey = (entry: PlanEntry) => JSON.stringify(entry.target.identity);
const legacyKey = (entry: PlanEntry) =>
  `purchase-action:${identityKey(entry)}:plan`;
const storageKey = (entry: PlanEntry, account: string) =>
  purchasePlanStorageKey(account, entry.target);
const shopStorageKey = (entry: PlanEntry, account: string, sid: string) =>
  purchasePlanStorageKey(account, {
    ...entry.target,
    identity: { ...entry.target.identity, sid }
  });
const message = (e: unknown) => {
  const detail = (e as any)?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : e instanceof Error && /[\u4e00-\u9fff]/.test(e.message)
      ? e.message
      : "操作未完成。请读取已保存结果，勿重复创建。";
};
function remember(entry: PlanBatchEntry, account: string) {
  if (!entry.action) return;
  const row = entry as PlanEntry;
  try {
    assertMapping(row, entry.action);
    const saved = JSON.stringify({
      id: entry.action.id,
      submitted: Boolean(entry.submitted),
      planSid: row.planSid,
      rawRemark: row.remark,
      batch: entry.action.payload.plan_batch === true,
      identity: row.sourceIdentity || row.target.identity
    });
    sessionStorage.setItem(storageKey(row, account), saved);
    sessionStorage.setItem(shopStorageKey(row, account, row.planSid), saved);
    sessionStorage.setItem(legacyKey(row), entry.action.id);
  } catch {
    throw new Error("操作编号未能保存，请检查浏览器存储后重试核对。");
  }
}
function assertMapping(
  entry: PlanEntry,
  action: PurchaseAction,
  planSid = entry.planSid
) {
  const row = purchasePlanData({...entry, action, planSid});
  if (
    action.kind !== "plan" ||
    !row ||
    row.sku !== entry.target.localSku ||
    String(row.sid) !== planSid
  )
    throw new Error("商品映射与已保存计划不一致，请到领星核对原计划。");
}
async function restore(
  entry: PlanEntry,
  account: string,
  key = storageKey(entry, account)
) {
  const saved = sessionStorage.getItem(key);
  const legacy =
    key === storageKey(entry, account) &&
    !saved &&
    sessionStorage.getItem(legacyKey(entry));
  if (!saved && !legacy) return;
  const record = saved ? JSON.parse(saved) : { id: legacy, submitted: true };
  try {
    const action = await (record.batch ? readPurchasePlanBatch(record.id) : readPurchaseAction(record.id));
    const planSid = record.planSid || entry.target.identity.sid;
    assertMapping(entry, action, planSid);
    if (action.status === "cancelled") return;
    entry.planSid = planSid;
    entry.action = action;
    entry.submitted = Boolean(record.submitted);
    entry.sourceIdentity = record.identity || entry.target.identity;
    hydratePlan(entry, record.rawRemark);
    if (action.status === "failed") {
      sessionStorage.removeItem(key);
      entry.action = undefined;
      entry.submitted = false;
      return;
    }
    remember(entry, account);
  } catch (e) {
    // An old unscoped key can belong to another login; the API still checks owner.
    if (legacy && [403, 404].includes((e as any)?.response?.status)) return;
    entry.submitted = true;
    throw e;
  }
}
async function loadOptions(entry: PlanEntry) {
  const options = await purchasePlanOptions({
    ...entry.target.identity,
    ...(entry.planSid !== entry.target.identity.sid ? { plan_sid: entry.planSid } : {})
  });
  applyOptions(entry, options);
}
function applyOptions(entry: PlanEntry, options: PurchasePlanOptions) {
  if (
    options.sku !== entry.target.localSku ||
    String(options.sid) !== entry.target.identity.sid
  )
    throw new Error(
      "本地SKU映射已变化，请刷新建议后重新核对，不能沿用原数量。"
    );
  if (
    !Array.isArray(options.shops) ||
    !options.shops.some(shop => shop.sid === options.default_plan_sid) ||
    options.default_plan_sid !== entry.target.identity.sid
  )
    throw new Error("采购店铺选项未就绪，请刷新后重试。");
  if (options.warehouse_recommendation && options.warehouse_recommendation.plan_sid !== entry.planSid)
    throw new Error("仓库推荐归属已变化，请重新读取采购店铺。");
  entry.shops = options.shops;
  entry.warehouses = options.warehouses;
  entry.warehouseRecommendation = options.warehouse_recommendation;
  if (!entry.action && !entry.shops.some(shop => shop.sid === entry.planSid))
    entry.planSid = options.default_plan_sid;
  if (!entry.action) {
    entry.wid = options.default_wid ?? undefined;
    entry.warehouseCleared = false;
  }
  entry.optionsLoaded = true;
}
async function loadOptionsBatch(rows: PlanEntry[], version: number, account: string) {
  if (!rows.length) return;
  progress.value = `批量读取 ${rows.length} 个商品的店铺和仓库资料…`;
  const result = await purchasePlanOptionsBatch(rows.map(entry => ({
    ...entry.target.identity,
    ...(entry.planSid !== entry.target.identity.sid ? { plan_sid: entry.planSid } : {})
  })));
  if (!active(version, account)) return;
  if (!Array.isArray(result.items) || result.items.length !== rows.length)
    throw new Error("采购资料未读取完整，请重新读取。");
  result.items.forEach((options, index) => {
    const entry = rows[index];
    try {
      if ("error" in options) throw new Error(options.error);
      applyOptions(entry, options);
    } catch (cause) {
      entry.error = message(cause);
    }
  });
}
function planWarehouseLabel(entry: PlanEntry) {
  const frozen = entry.action ? purchasePlanData(entry) : undefined;
  if (entry.action && !frozen) return "仓库待核";
  const wid = entry.action ? frozen?.wid : entry.wid;
  if (wid == null)
    return entry.action || entry.optionsLoaded
      ? "未指定仓库"
      : entry.error ? "未取得" : "读取中";
  const saved = entry.action?.payload.warehouse;
  const name = (saved?.wid === wid ? saved.name.trim() : "") ||
    entry.warehouses?.find(warehouse => warehouse.wid === wid)?.name.trim();
  return name || `仓库编号 ${wid}（名称待核）`;
}
async function changePlanShop(entry: PlanEntry, sid: string) {
  if (!drawer.value || owner.value !== userStore.username || !entries.value.includes(entry) || sid === entry.planSid || unresolved.value) return;
  updatePlan(entry, "planSid", sid);
  if (entry.planSid !== sid) return;
  const version = generation, account = owner.value;
  entry.optionsLoaded = false;
  entry.warehouseRecommendation = undefined;
  busy.value = true;
  progress.value = "读取采购店铺的历史仓库推荐…";
  try { await loadOptions(entry); }
  catch (e) { if (active(version, account)) entry.error = message(e); }
  finally { if (active(version, account)) { busy.value = false; progress.value = ""; } }
}
function updateWarehouse(entry: PlanEntry, value: unknown) {
  if (!drawer.value || owner.value !== userStore.username || !entries.value.includes(entry) || busy.value || unresolved.value || !entry.optionsLoaded || !canEditPlanEntry(entry)) return;
  let wid: number | undefined;
  if (value == null || value === "") wid = undefined;
  else if (typeof value === "number" && Number.isInteger(value) && value > 0 && entry.warehouses?.some(row => row.wid === value)) wid = value;
  else {
    entry.error = "请选择当前有效的收货仓库。";
    return;
  }
  updatePlan(entry, "wid", wid);
  if (entry.wid === wid) entry.warehouseCleared = wid === undefined;
}
function active(version: number, account: string) {
  return (
    generation === version && drawer.value && userStore.username === account
  );
}
async function open(rows: OpsProductRow[], quantities: Record<string, number> = {}) {
  if (busy.value) return;
  const importedQuantities = new Map<string, number>();
  for (const row of rows) {
    const key = purchaseCartKey(row);
    if (!Object.hasOwn(quantities, key)) continue;
    const quantity = quantities[key];
    if (!validPurchaseCartQuantity(quantity)) {
      ElMessage.warning(`SKU ${row.localSku} 的采购量须为1至1000000的整数。`);
      return;
    }
    importedQuantities.set(key, quantity);
  }
  const targets = rows
    .map(row => purchasePlanTarget(row))
    .filter(target => target != null);
  const invalid = validatePlanTargets(targets);
  if (invalid) {
    ElMessage.warning(invalid);
    return;
  }
  const version = ++generation;
  const account = userStore.username;
  saveFields();
  owner.value = account;
  closedEmitted = false;
  batchOperator.value = targets[0].operator;
  sourceRows = [...rows];
  sourceQuantities = {...quantities};
  entries.value = targets.map(target => ({
    target,
    error: "",
    quantity: target.suggestedQty,
    planSid: target.identity.sid,
    shops: [],
    wid: undefined,
    expectDate: "",
    remark: "",
    optionsLoaded: false
  }));
  error.value = "";
  sharedRemark.value = "";
  try { sharedRemark.value = sessionStorage.getItem(batchRemarkKey(account, batchOperator.value)) || ""; }
  catch { ElMessage.warning("批次备注草稿读取失败，请核对本批备注。"); }
  checkedAt.value = "";
  quantityNotice.value = "";
  skuInput.value = "";
  skuNotice.value = "";
  drawer.value = true;
  busy.value = true;
  try {
    const drafts = new Map<PlanEntry, Pick<PlanEntry, "planSid" | "quantity" | "expectDate" | "remark" | "wid" | "warehouseCleared">>();
    const editable: PlanEntry[] = [];
    for (const entry of entries.value) {
      if (!active(version, account)) break;
      try {
        progress.value = `读取 ${entry.target.localSku} 的原提交记录…`;
        await restore(entry, account);
      } catch (e) {
        entry.error = message(e);
        entry.submitted = true;
        continue;
      }
      if (!active(version, account)) break;
      if (!entry.action && !entry.submitted) {
        const quantity = importedQuantities.get(purchaseCartKey({
          sid: entry.target.identity.sid, localSku: entry.target.localSku
        }));
        if (quantity !== undefined) entry.quantity = quantity;
      }
      if (isEditable(entry)) {
        try {
          const saved = JSON.parse(sessionStorage.getItem(draftKey(entry, account)) || "null");
          const useDraft = !entry.action && !entry.submitted && saved && saved.sourceQuantity ===
            (sourceQuantities[purchaseCartKey({sid:entry.target.identity.sid,localSku:entry.target.localSku})] ?? null);
          if (useDraft) drafts.set(entry, saved);
          editable.push(entry);
        } catch (e) { entry.error = message(e); }
      }
    }
    if (!active(version, account)) return;
    await loadOptionsBatch(editable, version, account);
    if (!active(version, account)) return;
    const changedDestinations: PlanEntry[] = [];
    for (const entry of editable) {
      const saved = drafts.get(entry);
      if (saved && entry.optionsLoaded && entry.shops.some(shop => shop.sid === saved.planSid) && entry.planSid !== saved.planSid) {
        entry.planSid = saved.planSid;
        entry.optionsLoaded = false;
        entry.wid = undefined;
        changedDestinations.push(entry);
      }
    }
    await loadOptionsBatch(changedDestinations, version, account);
    if (!active(version, account)) return;
    for (const entry of editable) {
      const saved = drafts.get(entry);
      if (!saved || !entry.optionsLoaded) continue;
      entry.quantity = saved.quantity ?? undefined;
      entry.expectDate = saved.expectDate;
      entry.remark = saved.remark;
      if (saved.wid != null) {
        entry.wid = entry.warehouses?.some(row => row.wid === saved.wid) ? saved.wid : undefined;
      } else if (saved.warehouseCleared === true) {
        entry.wid = undefined;
      }
      entry.warehouseCleared = saved.warehouseCleared === true && saved.wid == null;
      if (!entry.shops.some(shop => shop.sid === saved.planSid)) {
        entry.planSid = "";
        entry.wid = undefined;
        entry.error = "原草稿店铺已不可用，请重新选择采购店铺并核对。";
      }
    }
  } catch (e) {
    if (active(version, account)) error.value = message(e);
  } finally {
    if (active(version, account)) {
      busy.value = false;
      progress.value = "";
    }
  }
}
async function appendRows(rows: OpsProductRow[], quantities: Record<string, number> = {}): Promise<boolean> {
  if (busy.value || locked.value || !drawer.value || owner.value !== userStore.username) return false;
  const entryKey = (entry: PlanEntry) => purchaseCartKey({sid:entry.target.identity.sid,localSku:entry.target.localSku});
  const current = new Map(entries.value.map(entry => [entryKey(entry),entry]));
  const incoming = new Map<string, {row:OpsProductRow;target:NonNullable<ReturnType<typeof purchasePlanTarget>>}>();
  const explicit = new Map<string, number>();
  for (const row of rows) {
    const target = purchasePlanTarget(row), key = purchaseCartKey(row);
    const previous = current.get(key);
    if (!target || target.operator !== batchOperator.value || (previous && (
      target.identity.asin !== previous.target.identity.asin ||
      target.identity.seller_sku !== previous.target.identity.seller_sku
    ))) {
      error.value = "商品身份或运营已变化，请刷新采购清单后核对。";
      return false;
    }
    if (Object.hasOwn(quantities,key)) {
      if (!validPurchaseCartQuantity(quantities[key])) {
        error.value = `SKU ${row.localSku} 的采购量须为1至1000000的整数。`;
        return false;
      }
      explicit.set(key,quantities[key]);
    }
    incoming.set(key,{row,target});
  }
  const added = [...incoming].filter(([key]) => !current.has(key));
  const invalid = validatePlanTargets([...entries.value.map(entry=>entry.target),...added.map(([,value])=>value.target)]);
  if (invalid || entries.value.length + added.length > 100) {
    error.value = invalid || "采购计划每批最多100个商品，请分批导入。";
    return false;
  }
  const changes = [...explicit].filter(([key,quantity]) => current.has(key) && current.get(key)!.quantity !== quantity);
  if (!added.length && !changes.length) {
    for (const [key, quantity] of explicit) sourceQuantities[key] = quantity;
    return true;
  }
  const version = generation, account = owner.value, additions:PlanEntry[] = [];
  busy.value = true;
  try {
    for (const [key,{target}] of added) {
      const entry:PlanEntry = {target,error:"",quantity:target.suggestedQty,planSid:target.identity.sid,
        shops:[],wid:undefined,expectDate:"",remark:"",optionsLoaded:false};
      progress.value = `读取 ${target.localSku} 的采购信息…`;
      try { await restore(entry,account); }
      catch (cause) { if (active(version,account)) error.value = message(cause); return false; }
      if (!active(version,account)) return false;
      if (!entry.action && !entry.submitted && explicit.has(key)) entry.quantity = explicit.get(key);
      if (!active(version,account)) return false;
      additions.push(entry);
    }
    if (!active(version,account)) return false;
    try { await loadOptionsBatch(additions.filter(isEditable), version, account); }
    catch (cause) {
      if (!active(version,account)) return false;
      for (const entry of additions) entry.error = message(cause);
    }
    if (!active(version,account) || locked.value) return false;
    const affected = entries.value.filter(entry=>entry.action?.status === "prepared");
    try { for (const entry of affected) forgetPlan(entry); }
    catch {
      error.value = "浏览器存储不可用，暂不能修改采购清单。";
      for (const entry of affected) entry.error = error.value;
      return false;
    }
    for (const entry of entries.value) {
      entry.action = undefined;
      entry.sourceIdentity = undefined;
      entry.check = undefined;
      entry.checkConfirmed = false;
      entry.additionalFingerprint = undefined;
      entry.skip = false;
    }
    entries.value.push(...additions);
    sourceRows.push(...added.map(([,value])=>value.row));
    checkedAt.value = "";
    error.value = "";
  } finally {
    if (active(version,account)) { busy.value = false; progress.value = ""; }
  }
  if (!active(version,account)) return false;
  for (const [key,quantity] of explicit) sourceQuantities[key] = quantity;
  for (const [key,quantity] of changes) updatePlan(current.get(key)!,"quantity",quantity);
  return true;
}
function clearDrafts(): boolean {
  if (busy.value || locked.value || !drawer.value || owner.value !== userStore.username) return false;
  const remarkKey = batchRemarkKey(owner.value, batchOperator.value);
  for (const entry of [...entries.value]) {
    removePlanEntry(entry);
    if (entries.value.includes(entry)) return false;
  }
  try { sessionStorage.removeItem(remarkKey); }
  catch { error.value = "批次备注草稿清理失败，请检查浏览器存储。"; return false; }
  sharedRemark.value = "";
  return true;
}
function closePanel() {
  stop();
  if (!closedEmitted) { closedEmitted = true; emit("closed"); }
}
defineExpose({ open, appendRows, clearDrafts, stop });
function inputError(entry: PlanEntry) {
  if (!entry.shops.some(shop => shop.sid === entry.planSid))
    return "请选择有效店铺。";
  if (!entry.warehouses?.some(warehouse => warehouse.wid === entry.wid))
    return "请选择有效收货仓库，不能以空仓库创建采购计划。";
  return !Number.isInteger(entry.quantity) ||
    entry.quantity! <= 0 ||
    entry.quantity! > 1000000
    ? "采购量须为1–1,000,000的整数。"
    : "";
}
function checkTargets(rows: PlanEntry[]): PurchasePlanCheckTarget[] {
  return rows.map(entry => ({
    ...entry.target.identity,
    plan_sid: entry.planSid,
    ...(entry.target.snapshotId
      ? {
          snapshot_id: entry.target.snapshotId,
          snapshot_scope: entry.target.snapshotScope
        }
      : {}),
    ...(entry.action ? { exclude_action_id: entry.action.id } : {})
  }));
}
function batchItems(rows: PlanEntry[]) {
  return rows.map(entry => ({
    ...entry.target.identity, plan_sid: entry.planSid, quantity: entry.quantity!, wid: entry.wid!,
    expect_date: entry.expectDate || null, remark: entry.remark,
    ...(entry.target.snapshotId ? {snapshot_id:entry.target.snapshotId, snapshot_scope:entry.target.snapshotScope} : {}),
    check_fingerprint: entry.check!.fingerprint,
    allow_existing: entry.check!.status === "existing" && !entry.skip
  }));
}
async function preview() {
  if (busy.value || unresolved.value) return;
  error.value = validatePlanShops(entries.value);
  if (error.value) return;
  const version = generation;
  const account = owner.value;
  busy.value = true;
  error.value = "";
  let candidates: PlanEntry[] = [];
  try {
    await loadOptionsBatch(entries.value.filter(entry => !entry.optionsLoaded && entry.action?.status !== "success" && !entry.submitted), version, account);
    if (!active(version, account)) return;
    for (const entry of entries.value) {
      if (!active(version, account)) return;
      if (entry.action?.status === "success") continue;
      progress.value = `核对 ${entry.target.localSku}…`;
      try {
        if (!entry.optionsLoaded) throw new Error(entry.error || "采购资料未就绪，请重新读取。");
        if (!active(version, account)) return;
        if (!entry.action && !entry.submitted)
          await restore(
            entry,
            account,
            shopStorageKey(entry, account, entry.planSid)
          );
        if (!active(version, account)) return;
        const conflict = validatePlanShops(entries.value);
        if (conflict) throw new Error(conflict);
        if (unresolved.value) return;
        if (entry.action?.status === "success") continue;
        entry.error = inputError(entry);
        if (entry.error) return;
        entry.checkConfirmed = false;
        candidates.push(entry);
      } catch (e) {
        entry.error = message(e);
        return;
      }
    }
    if (!candidates.length || !active(version, account)) return;
    progress.value = "即时核查最新采购计划和采购单…";
    const result = await checkPurchasePlans(checkTargets(candidates));
    if (!active(version, account)) return;
    const checks = matchPurchasePlanCheck(candidates, result);
    checkedAt.value = result.checked_at;
    for (let index = 0; index < candidates.length; index++) {
      const entry = candidates[index];
      entry.check = checks[index];
      entry.skip =
        entry.check.status === "existing" &&
        entry.additionalFingerprint !== entry.check.fingerprint;
      entry.checkConfirmed =
        entry.check.status === "clear" ||
        (entry.check.status === "existing" && !entry.skip);
      entry.error =
        entry.check.status === "unknown"
          ? entry.check.note || "采购情况暂无法确认，请重新核对后再创建。"
          : "";
    }
    if (candidates.some(entry => entry.check?.status === "unknown")) return;
    const batch = candidates.filter(entry => !entry.skip);
    if (!batch.length) return;
    progress.value = "核对整批采购清单…";
    const batchAction = await previewPurchasePlanBatch(batchItems(batch), sharedRemark.value);
    if (!active(version, account)) return;
    for (const entry of batch) {
      assertMapping(entry, batchAction);
      entry.action = batchAction;
      entry.sourceIdentity = undefined;
      remember(entry, account);
    }
  } catch (e) {
    error.value = message(e);
    checkedAt.value = "";
    for (const entry of candidates) {
      entry.checkConfirmed = false;
      entry.error = error.value;
    }
  } finally {
    if (active(version, account)) {
      busy.value = false;
      progress.value = "";
    }
  }
}
async function submit() {
  if (busy.value || !ready.value || !prepared.value.length) return;
  const version = generation;
  const account = owner.value;
  let executionStarted = false;
  busy.value = true;
  error.value = "";
  progress.value = "创建中，请勿重复提交…";
  try {
    const candidates = prepared.value;
    progress.value = "提交前再次核查最新采购…";
    const result = await checkPurchasePlans(checkTargets(candidates));
    if (!active(version, account)) return;
    const checks = matchPurchasePlanCheck(candidates, result);
    const changed = checks.some((check, index) => {
      const previous = candidates[index].check;
      return (
        check.status === "unknown" ||
        !previous ||
        check.fingerprint !== previous.fingerprint ||
        check.baseline_at !== previous.baseline_at ||
        check.baseline_kind !== previous.baseline_kind
      );
    });
    checkedAt.value = result.checked_at;
    if (changed) {
      for (let index = 0; index < candidates.length; index++) {
        const entry = candidates[index];
        entry.check = checks[index];
        entry.checkConfirmed = false;
        entry.additionalFingerprint = undefined;
        entry.skip = entry.check.status === "existing";
        entry.error =
          entry.check.status === "unknown"
            ? entry.check.note || "采购情况暂无法确认，请重新核对后再创建。"
            : "";
      }
      error.value = "采购信息已变化，请重新核对。本次尚未创建采购计划。";
      return;
    }
    progress.value = "创建中，请勿重复提交…";
    const action = candidates[0].action!;
    if (!action.payload.plan_batch || candidates.some(entry => entry.action?.id !== action.id))
      throw new Error("请重新核对整批，不能逐项提交旧预览。");
    for (const entry of candidates) { entry.submitted = true; remember(entry, account); }
    executionStarted = true;
    const resultAction = await executePurchasePlanBatch(action.id);
    if (!active(version, account)) return;
    for (const entry of candidates) { assertMapping(entry, resultAction); entry.action = resultAction; remember(entry, account); }
    if (resultAction.status === "success") {
      progress.value = `已创建采购批次 ${resultAction.result.ppg_sn}`;
      emit("created", sourceRows.filter(row => candidates.some(entry => entry.target.identity.sid === row.sid && entry.target.localSku === row.localSku)));
    }
  } catch (e) {
    if (active(version, account)) {
      error.value = message(e);
      const submitted = entries.value.filter(entry => entry.submitted && entry.action?.payload.plan_batch);
      const id = submitted[0]?.action?.id;
      if (id) {
        try {
          const action = await readPurchasePlanBatch(id);
          if (!active(version, account)) return;
          for (const entry of submitted) {
            assertMapping(entry, action); entry.action = action;
            if (action.status === "prepared" && (e as any)?.response?.status) entry.submitted = false;
            remember(entry, account);
          }
        } catch { /* 保留同一个操作编号；结果待核时不另建或自动重发。 */ }
      }
      for (const entry of entries.value) entry.checkConfirmed = false;
      checkedAt.value = "";
    }
  } finally {
    if (active(version, account)) {
      busy.value = false;
      progress.value = "";
      emit("updated");
      if (executionStarted) emit("submitted");
    }
  }
}
async function refreshResults() {
  if (busy.value) return;
  const version = generation;
  const account = owner.value;
  busy.value = true;
  error.value = "";
  try {
    for (const entry of entries.value) {
      if (!active(version, account)) break;
      try {
        const expired = previewExpired(entry);
        if (entry.action) {
          const action = await (entry.action.payload.plan_batch ? readPurchasePlanBatch(entry.action.id) : readPurchaseAction(entry.action.id));
          assertMapping(entry, action);
          entry.action = action;
          if (action.status === "failed") {
            hydratePlan(entry);
            sessionStorage.removeItem(storageKey(entry, account));
            entry.action = undefined;
            entry.submitted = false;
            entry.checkConfirmed = false;
          }
          remember(entry, account);
        } else if (entry.submitted) {
          await restore(entry, account);
          if (!entry.action)
            throw new Error("原操作尚未取得，请核对后再创建。");
        } else if (!entry.optionsLoaded) await loadOptions(entry);
        entry.error =
          expired && entry.action?.status === "prepared"
            ? "采购计划预览已过期，请重新填写"
            : "";
      } catch (e) {
        entry.error = message(e);
      }
    }
  } finally {
    if (active(version, account)) {
      busy.value = false;
      emit("updated");
      const completed = entries.value.filter(entry => entry.action?.payload.plan_batch && entry.action.status === "success");
      if (completed.length) emit("created", sourceRows.filter(row => completed.some(entry =>
        entry.target.identity.sid === row.sid && entry.target.localSku === row.localSku)));
    }
  }
}
const previewExpired = (entry: PlanEntry) =>
  entry.error === "采购计划预览已过期，请重新填写";
const canEdit = (entry: PlanEntry) =>
  entry.action?.status === "success" ||
  (entry.action?.status === "prepared" &&
    (!entry.submitted || previewExpired(entry)));
const isEditable = (entry: PlanEntry) =>
  !entry.submitted && (!entry.action || entry.action.status === "prepared");
const canEditPlanEntry = (entry: PlanEntry) =>
  isEditable(entry) && (!entry.action?.payload.plan_batch ||
    entries.value.filter(row => row.action?.id === entry.action?.id).every(isEditable));
const canRemovePlanEntry = canEditPlanEntry;
function hydratePlan(entry: PlanEntry, rawRemark?: string) {
  const request = entry.action?.payload.request;
  const row = purchasePlanData(entry);
  if (!row) return;
  entry.planSid = String(row.sid);
  entry.quantity = row.quantity_plan;
  entry.wid = row.wid ?? undefined;
  entry.expectDate = row.expect_arrive_time || "";
  const note = row.remark ?? request?.remark ?? "";
  const identity = entry.sourceIdentity || entry.target.identity;
  const item = entry.action?.payload.items?.find(item => item.sid === identity.sid && item.asin === identity.asin
    && item.seller_sku === identity.seller_sku && item.plan_sid === entry.planSid);
  const signature = submitterSignature.value;
  entry.remark =
    typeof rawRemark === "string"
      ? rawRemark
      : item
        ? item.remark
        : note.endsWith(signature)
          ? note.slice(0, -signature.length)
          : note;
}
function forgetPlan(entry: PlanEntry) {
  const keys = new Set([
    storageKey(entry, owner.value),
    shopStorageKey(entry, owner.value, entry.planSid),
    shopStorageKey(
      entry,
      owner.value,
      entry.sourceIdentity?.sid || entry.target.identity.sid
    )
  ]);
  for (const key of keys) {
    const saved = sessionStorage.getItem(key);
    if (saved && JSON.parse(saved).id === entry.action?.id)
      sessionStorage.removeItem(key);
  }
  const legacyKeys = new Set([
    legacyKey(entry),
    `purchase-action:${JSON.stringify(entry.sourceIdentity || entry.target.identity)}:plan`
  ]);
  for (const key of legacyKeys) {
    if (sessionStorage.getItem(key) === entry.action?.id)
      sessionStorage.removeItem(key);
  }
}
function updatePlan<K extends "planSid" | "quantity" | "expectDate" | "remark" | "wid">(
  entry: PlanEntry,
  key: K,
  value: PlanEntry[K]
) {
  if (busy.value || !canEditPlanEntry(entry) || entry[key] === value) return;
  if (entry.action) {
    try {
      const affected = entry.action.payload.plan_batch
        ? entries.value.filter(row => row.action?.id === entry.action?.id) : [entry];
      for (const row of affected) forgetPlan(row);
      for (const row of affected) {
        row.action = undefined; row.sourceIdentity = undefined; row.checkConfirmed = false;
      }
    } catch {
      entry.error = "浏览器存储不可用，暂不能修改计划。";
      return;
    }
    entry.action = undefined;
    entry.sourceIdentity = undefined;
  }
  entry[key] = value;
  entry.check = undefined;
  entry.checkConfirmed = false;
  entry.additionalFingerprint = undefined;
  entry.skip = false;
  checkedAt.value = "";
  entry.error = "";
  error.value = "";
}
function removePlanEntry(entry: PlanEntry) {
  if (busy.value || !drawer.value || owner.value !== userStore.username || unresolved.value || !canRemovePlanEntry(entry) || !entries.value.includes(entry)) return;
  const affected = entry.action?.payload.plan_batch
    ? entries.value.filter(row => row.action?.id === entry.action!.id)
    : [entry];
  const previousAction = entry.action;
  try {
    sessionStorage.removeItem(draftKey(entry, owner.value));
    for (const row of affected) if (row.action) forgetPlan(row);
  } catch {
    entry.error = "浏览器存储不可用，暂不能删除该行。";
    return;
  }
  for (const row of affected) {
    row.action = undefined;
    row.sourceIdentity = undefined;
  }
  const source = sourceForEntry(entry);
  entries.value = entries.value.filter(row => row !== entry);
  if (source) {
    sourceRows = sourceRows.filter(row => row !== source);
    emit("removed", source);
  }
  if (!entries.value.some(row => row.check)) checkedAt.value = "";
  error.value = "";
  if (previousAction?.payload.plan_batch) rebuildAfterRemoval(previousAction, affected);
}
const queuedRebuilds = new Set<string>();
function rebuildAfterRemoval(previous: PurchaseAction, affected: PlanEntry[]) {
  if (queuedRebuilds.has(previous.id)) return;
  queuedRebuilds.add(previous.id);
  const version = generation, account = owner.value;
  // Bulk deletion finishes synchronously; compose just one remaining subset afterwards.
  void Promise.resolve().then(async () => {
    queuedRebuilds.delete(previous.id);
    if (!active(version, account) || busy.value || unresolved.value) return;
    const batch = entries.value.filter(row => affected.includes(row) && !row.skip && !row.action && isEditable(row));
    if (!batch.length || batch.some(row => !row.checkConfirmed || row.error || !row.check)) return;
    busy.value = true;
    progress.value = "更新剩余采购清单…";
    try {
      const action = await previewPurchasePlanBatch(batchItems(batch), sharedRemark.value, previous.id);
      if (!active(version, account)) return;
      for (const row of batch) { assertMapping(row, action); row.action = action; remember(row, account); }
    } catch (e) {
      if (!active(version, account)) return;
      error.value = message(e);
      for (const row of batch) row.checkConfirmed = false;
    } finally {
      if (active(version, account)) { busy.value = false; progress.value = ""; }
    }
  });
}
const quantityNotice = ref("");
const hasNoQuantity = (entry: PlanEntry) => entry.quantity == null || entry.quantity === 0;
function sourceForEntry(entry: PlanEntry) {
  return sourceRows.find(row => row.sid?.trim() === entry.target.identity.sid &&
    row.asin?.trim() === entry.target.identity.asin && row.sku?.trim() === entry.target.identity.seller_sku &&
    row.localSku?.trim().toLowerCase() === entry.target.localSku.toLowerCase());
}
function quantitySuggestion(entry: PlanEntry) {
  const source = sourceForEntry(entry);
  return source ? purchaseQuantitySuggestion(source)
    : { quantity: undefined, reason: "未取得来源商品，请重新加入清单或手填数量" };
}
function quantityReason(entry: PlanEntry) {
  return isEditable(entry) && hasNoQuantity(entry) ? quantitySuggestion(entry).reason : "";
}
const applicableSuggestions = computed(() => entries.value.filter(entry =>
  canEditPlanEntry(entry) && !entry.skip && hasNoQuantity(entry) && quantitySuggestion(entry).quantity !== undefined));
const emptyPurchases = computed(() => entries.value.filter(entry => canRemovePlanEntry(entry) && hasNoQuantity(entry)));
const existingPlanPurchases = computed(() => entries.value.filter(entry => canRemovePlanEntry(entry)
  && entry.check?.status === "existing" && (
    entry.check.purchases.some(plan => plan.plan_sn || plan.ppg_sn)
    || entry.check.in_progress_purchases?.some(item => item.kind === "plan" && item.plan_sn))));
function canChangeQuantities() {
  return drawer.value && owner.value === userStore.username && !busy.value && !unresolved.value;
}
function applySuggestedPurchases() {
  if (!canChangeQuantities()) return;
  let count = 0;
  for (const entry of applicableSuggestions.value) {
    const quantity = quantitySuggestion(entry).quantity;
    if (quantity === undefined) continue;
    updatePlan(entry, "quantity", quantity);
    if (entry.quantity === quantity && !entry.error) count++;
  }
  saveFields();
  quantityNotice.value = count ? `已应用 ${count} 个商品的建议采购量，已填写数量保持不变。`
    : "没有可应用的建议，请查看空数量下方的原因。";
}
function removeEmptyPurchases() {
  if (!canChangeQuantities()) return;
  const before = entries.value.length;
  for (const entry of [...emptyPurchases.value]) removePlanEntry(entry);
  const removed = before - entries.value.length;
  quantityNotice.value = `已移除 ${removed} 个无采购量商品，未移除已提交或待确认的记录。`;
  saveFields();
}
function removeExistingPlans() {
  if (!canChangeQuantities()) return;
  const before = entries.value.length;
  for (const entry of [...existingPlanPurchases.value]) removePlanEntry(entry);
  quantityNotice.value = `已从清单移除 ${before - entries.value.length} 个已有有效采购计划的商品。`;
  saveFields();
}
function applySharedRemark() {
  if (busy.value || !sharedRemark.value.trim()) return;
  let count = 0;
  for (const entry of entries.value) {
    if (!isEditable(entry)) continue;
    updatePlan(entry, "remark", sharedRemark.value);
    if (entry.remark === sharedRemark.value && !entry.error) count++;
  }
  if (count) ElMessage.success(`已填入 ${count} 行`);
}
async function importSkuPlans() {
  if (busy.value || unresolved.value) return;
  const parsed = parsePlanSkuInput(skuInput.value);
  skuNotice.value = "";
  if (parsed.issues.length || !parsed.items.length) {
    skuNotice.value = parsed.issues.join("\n") || "请输入SKU。";
    return;
  }
  if (parsed.items.length > 100) {
    skuNotice.value = "采购计划每批最多100个商品，请分批导入。";
    return;
  }
  const key = (value: string) => value.trim().toLowerCase();
  const missing = parsed.items.filter(item => !entries.value.some(entry =>
    key(entry.target.localSku) === key(item.sku)));
  const version = generation;
  const account = owner.value;
  const issues: string[] = [];
  const additions: PlanEntry[] = [];
  let addedRows: OpsProductRow[] = [];
  skuController?.abort();
  skuController = new AbortController();
  busy.value = true;
  try {
    progress.value = "匹配批量SKU…";
    const result = await resolvePlanSkuRows(
      missing.map(item => item.sku), batchOperator.value, skuController.signal
    );
    if (!active(version, account)) return;
    issues.push(...result.issues);
    const targets = result.items.map(row => purchasePlanTarget(row)).filter(target => target != null);
    if (targets.length !== result.items.length) issues.push("部分SKU身份不完整，未加入。" );
    const invalid = validatePlanTargets([...entries.value.map(entry => entry.target), ...targets]);
    if (invalid) { skuNotice.value = [...issues, invalid].join("\n"); return; }
    if (entries.value.length + targets.length > 100) {
      skuNotice.value = "采购计划每批最多100个商品，请分批导入。";
      return;
    }
    addedRows = result.items.filter(row => targets.some(target =>
      target.identity.sid === row.sid && target.localSku === row.localSku));
    for (const target of targets) {
      const entry: PlanEntry = { target, error: "", quantity: target.suggestedQty,
        planSid: target.identity.sid, shops: [], wid: undefined, expectDate: "", remark: "", optionsLoaded: false };
      additions.push(entry);
      try {
        progress.value = `读取 ${target.localSku} 的采购信息…`;
        await restore(entry, account);
      } catch (e) {
        entry.error = message(e);
        entry.submitted = true;
      }
      if (!active(version, account)) return;
      if (isEditable(entry)) {
        try { await loadOptions(entry); }
        catch (e) { entry.error = message(e); }
      }
      if (!active(version, account)) return;
    }
  } catch (e) {
    if (active(version, account)) skuNotice.value = message(e);
    return;
  } finally {
    if (active(version, account)) {
      busy.value = false;
      progress.value = "";
      skuController = undefined;
    }
  }
  if (!active(version, account)) return;
  if (additions.length) {
    checkedAt.value = "";
    entries.value.forEach(entry => { if (isEditable(entry)) entry.checkConfirmed = false; });
  }
  entries.value.push(...additions);
  sourceRows.push(...addedRows);
  let filled = 0;
  for (const item of parsed.items) {
    const matches = entries.value.filter(entry => key(entry.target.localSku) === key(item.sku));
    if (matches.length !== 1) {
      if (matches.length) issues.push(`${item.sku}：本批存在多个店铺，请逐行填写数量。`);
      continue;
    }
    if (item.quantity === undefined) continue;
    const entry = matches[0];
    if (!isEditable(entry) || !entry.optionsLoaded) {
      issues.push(`${item.sku}：当前状态不能填量，请先核对该行。`);
      continue;
    }
    updatePlan(entry, "quantity", item.quantity);
    if (!entry.error && entry.quantity === item.quantity) filled++;
    else issues.push(`${item.sku}：${entry.error || "数量未填入，请核对该行。"}`);
  }
  skuNotice.value = [`已加入 ${additions.length} 个商品，已填量 ${filled} 个SKU。`, ...issues].join("\n");
}
watch(sharedRemark, () => {
  if (busy.value) return;
  const editable = entries.value.filter(entry => entry.action?.status === "prepared" && !entry.submitted);
  try {
    for (const entry of editable) forgetPlan(entry);
    for (const entry of editable) { entry.action = undefined; entry.checkConfirmed = false; }
  } catch { error.value = "浏览器存储不可用，请读取原操作后再修改。"; }
});
async function editAgain(entry: PlanEntry) {
  if (
    busy.value ||
    !entry.action ||
    !["prepared", "success"].includes(entry.action.status) ||
    !canEdit(entry)
  )
    return;
  try {
    forgetPlan(entry);
  } catch {
    entry.error = "浏览器存储不可用，暂不能另建计划。";
    return;
  }
  entry.action = undefined;
  entry.sourceIdentity = undefined;
  entry.submitted = false;
  entry.error = "";
  entry.check = undefined;
  entry.checkConfirmed = false;
  entry.additionalFingerprint = undefined;
  entry.skip = false;
  checkedAt.value = "";
  entry.optionsLoaded = false;
  const version = generation;
  const account = owner.value;
  busy.value = true;
  try {
    await loadOptions(entry);
  } catch (e) {
    entry.error = message(e);
  } finally {
    if (active(version, account)) busy.value = false;
  }
}
function stop() {
  saveFields();
  skuController?.abort();
  skuController = undefined;
  generation++;
  drawer.value = false;
  busy.value = false;
}
watch(() => userStore.username, stop);
onBeforeUnmount(stop);
onDeactivated(stop);
watch(busy, value => emit("busy-change", value));
function allowAdditional(entry: PlanEntry) {
  if (busy.value || !entry.skip || entry.check?.status !== "existing") return;
  entry.additionalFingerprint = entry.check.fingerprint;
  entry.skip = false;
  entry.checkConfirmed = false;
  entry.error = "";
}
const displayTime = (value: string | null | undefined) =>
  value ? value.replace("T", " ").slice(0, 19) : "未提供";
const statusLabel = (entry: PlanEntry) =>
  entry.skip
    ? "本次跳过"
    : !entry.checkConfirmed && entry.action?.status === "prepared"
      ? "待核对"
      : entry.action
        ? {
            prepared: "已核对",
            checking: "提交前核查中",
            success: "已创建",
            running: "执行中",
            unknown: "结果待核"
          }[entry.action.status] || "状态待核"
        : entry.submitted
          ? "结果待核"
          : "待核对";
function planInfo(entry: PlanEntry) {
  if (entry.error) return entry.error;
  if (entry.sourceIdentity && JSON.stringify(entry.sourceIdentity) !== identityKey(entry))
    return `已有关联计划：${entry.sourceIdentity.asin} · ${entry.sourceIdentity.seller_sku}，请先核对。`;
  if (entry.action?.status === "unknown") return `操作编号 ${entry.action.id}`;
  if (entry.action?.result.ppg_sn) return `采购批次 ${entry.action.result.ppg_sn}`;
  if (entry.check?.status === "existing")
    return entry.skip ? "已有采购" : `已有采购 · ${entry.checkConfirmed ? "已确认追加" : "追加待核对"}`;
  return entry.check ? purchaseSupplySummary(entry.check) : statusLabel(entry);
}
function planFacts(entry: PlanEntry) {
  const facts: string[] = [];
  if (entry.action?.status === "unknown" || (entry.submitted && entry.action?.status === "prepared")) {
    facts.push(`操作编号 ${entry.action.id}`);
    if (entry.action.status === "unknown" && entry.action.result.note)
      facts.push(entry.action.result.note.split("操作编号：")[0].trim());
  }
  if (entry.action?.result.ppg_sn) facts.push(`采购批次 ${entry.action.result.ppg_sn}`);
  const documentKey = (kind: "plan" | "order" | "batch", sn: string | null | undefined, plans = "") => {
    const number = sn?.trim();
    return number && !(kind === "order" && number.includes(" / "))
      ? JSON.stringify([kind, number, plans]) : null;
  };
  const current = (entry.check?.in_progress_purchases || []).map(purchase => {
    const unit = purchase.unit || "件";
    const plans = purchase.kind === "order" ? purchase.plan_sn?.trim() || "" : "";
    const entered = purchase.kind === "order" ? ` · 已入库 ${purchase.entered_qty ?? "—"} ${unit}` : "";
    return {
      key: documentKey(purchase.kind, purchase.kind === "order" ? purchase.order_sn : purchase.plan_sn, plans),
      quantity: purchase.pending_qty,
      unit,
      text: `${purchase.scope === "public" ? "公共" : "本店"}${purchase.kind === "order" ? "采购单" : "计划"} ${purchase.order_sn || purchase.plan_sn || "编号待核"}${plans ? ` · 关联 ${plans}` : ""} · ${purchase.status_text || "状态待核"} · 未完成 ${purchase.pending_qty ?? "—"} ${unit}${entered} · ${displayTime(purchase.order_time || purchase.created_at)}`
    };
  });
  const snapshots: typeof current = [];
  const addSnapshot = (kind: "plan" | "order" | "batch", sn: string | null | undefined, quantity: number | null, text: string, plans = "") => {
    const key = documentKey(kind, sn, plans);
    const matches = key ? current.filter(row => row.key === key) : [];
    if (!matches.length) {
      snapshots.push({ key, quantity, unit: "件", text });
      return;
    }
    for (const row of matches) {
      if (row.quantity === quantity && row.unit === "件") continue;
      const amount = `${kind === "plan" ? "计划量" : "采购量"} ${quantity ?? "—"} 件`;
      if (!row.text.includes(amount)) row.text += ` · ${amount}`;
    }
  };
  for (const purchase of entry.check?.purchases || []) {
    if (purchase.plan_sn || purchase.ppg_sn)
      addSnapshot(purchase.plan_sn ? "plan" : "batch", purchase.plan_sn || purchase.ppg_sn, purchase.quantity,
        `${purchase.plan_sn ? "计划" : "批次"} ${purchase.plan_sn || purchase.ppg_sn} · ${purchase.status_text} · ${purchase.quantity ?? "—"} 件 · ${displayTime(purchase.created_at)}`);
    const plans = [...new Set((purchase.related_plan_sns?.length ? purchase.related_plan_sns : [purchase.plan_sn || ""]).map(sn => sn.trim()).filter(Boolean))].sort().join(" / ");
    for (const order of purchase.orders)
      addSnapshot("order", order.order_sn, order.quantity,
        `采购单 ${order.order_sn}${plans ? ` · 关联 ${plans}` : ""} · ${order.status_text} · ${order.quantity ?? "—"} 件 · ${displayTime(order.order_time || order.created_at)}`, plans);
  }
  const seen = new Set<string>();
  for (const row of [...current, ...snapshots]) {
    const key = row.key ? JSON.stringify([row.key, row.text]) : null;
    if (key && seen.has(key)) continue;
    if (key) seen.add(key);
    facts.push(row.text);
  }
  return facts;
}
</script>

<template>
  <PurchasePlanShell
    v-model="drawer"
    :embedded="props.embedded"
    title="下采购计划"
    :busy="busy"
    @closed="closePanel"
  >
    <div class="plan-batch">
      <div class="plan-summary">
        <span
          >{{ batchOperator }} · {{ entries.length }} 个商品</span
        >
      </div>
      <div v-if="!props.embedded" class="plan-sku-input">
        <label for="purchase-batch-skus">批量SKU输入</label>
        <el-input id="purchase-batch-skus" v-model="skuInput" type="textarea"
          :autosize="{ minRows: 2, maxRows: 5 }" :disabled="busy || unresolved"
          placeholder="每行一个SKU，或从表格复制：SKU、品名、采购量" />
        <div class="plan-sku-tools">
          <el-button class="studio-ghost" :disabled="busy || unresolved || !skuInput.trim()"
            @click="importSkuPlans">导入并填量</el-button>
        </div>
        <p v-if="skuNotice" class="plan-sku-notice" role="status">{{ skuNotice }}</p>
      </div>
      <div class="plan-quantity-tools">
        <el-button class="studio-ghost" :disabled="busy || unresolved || !applicableSuggestions.length"
          @click="applySuggestedPurchases">一键应用建议采购（{{ applicableSuggestions.length }}）</el-button>
        <el-button class="studio-ghost" :disabled="busy || unresolved || !emptyPurchases.length"
          @click="removeEmptyPurchases">一键移除无采购量（{{ emptyPurchases.length }}）</el-button>
        <el-button class="studio-ghost" :disabled="busy || unresolved || !existingPlanPurchases.length"
          @click="removeExistingPlans">一键移除已有采购计划（{{ existingPlanPurchases.length }}）</el-button>
        <span>仅补空数量或 0，保留已填写数量</span>
      </div>
      <p v-if="quantityNotice" class="plan-quantity-notice" role="status">{{ quantityNotice }}</p>
      <div class="plan-batch-remark">
        <label for="purchase-batch-remark">批次备注</label>
        <el-input
          id="purchase-batch-remark"
          v-model="sharedRemark"
          :maxlength="500"
          :disabled="busy"
          placeholder="选填，无需手填姓名"
        />
        <el-button
          class="studio-ghost"
          :disabled="busy || !sharedRemark.trim() || !entries.some(isEditable)"
          @click="applySharedRemark"
          >同步到产品备注</el-button
        >
      </div>
      <p v-if="error" class="plan-error" role="alert">{{ error }}</p>
      <p v-if="progress" role="status">{{ progress }}</p>
      <p v-if="checkedAt" class="plan-check-time" role="status">
        即时校验 {{ displayTime(checkedAt) }}
        <span v-if="existingCount"> · 已有采购 {{ existingCount }} 个 SKU</span>
      </p>
      <el-alert v-if="syncWarning" title="采购同步提示" :description="syncWarning"
        type="warning" :closable="false" show-icon />
      <el-table
        :data="entries"
        :row-key="identityKey"
        class="studio-table plan-table"
        aria-label="采购计划列表"
      >
        <el-table-column width="56" align="center" fixed="left">
          <template #default="{ row: entry }">
            <el-button text class="plan-remove"
              :disabled="busy || unresolved || !canRemovePlanEntry(entry)"
              :aria-label="`删除 ${entry.target.localSku} ${entry.target.shop}`"
              title="从本次采购计划移除" @click="removePlanEntry(entry)">删除</el-button>
          </template>
        </el-table-column>
        <el-table-column label="SKU / 商品" min-width="240">
          <template #default="{ row: entry }">
            <div class="plan-info">
              <el-image class="plan-thumb" :src="localProductImage(entry.target.imageUrl, true)"
                :alt="entry.target.name || entry.target.localSku" fit="contain" lazy>
                <template #error><span class="plan-image-fallback">无图</span></template>
              </el-image>
              <div class="plan-info-text">
                <strong :title="entry.target.localSku">{{ entry.target.localSku }}</strong>
                <span class="plan-name" :title="entry.target.name || '未返回品名'">{{ entry.target.name || "未返回品名" }}</span>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="采购店铺" min-width="160">
          <template #default="{ row: entry }">
            <el-select v-if="isEditable(entry)" class="plan-shop" :modelValue="entry.planSid"
              @update:model-value="changePlanShop(entry, $event)" filterable
              :disabled="busy || !entry.optionsLoaded" placeholder="选择店铺"
              :aria-label="`${entry.target.localSku} 采购店铺`">
              <el-option v-for="shop in entry.shops" :key="shop.sid" :value="shop.sid" :label="shop.name" />
            </el-select>
            <span v-else class="plan-text" :title="entry.action?.payload.shop || '店铺待核'">{{ entry.action?.payload.shop || "店铺待核" }}</span>
          </template>
        </el-table-column>
        <el-table-column label="收货仓库" min-width="180">
          <template #default="{ row: entry }">
            <el-select v-if="canEditPlanEntry(entry)" class="plan-warehouse-select"
              :model-value="entry.wid" @update:model-value="updateWarehouse(entry, $event)"
              filterable clearable :disabled="busy || unresolved || !entry.optionsLoaded || !entry.warehouses?.length"
              placeholder="请选择收货仓库" :aria-label="`${entry.target.localSku} 收货仓库`">
              <el-option-group v-if="entry.warehouseRecommendation?.recommended_wid"
                :label="entry.warehouseRecommendation.source === 'policy' ? '默认备选' : '历史推荐'">
                <el-option v-for="warehouse in entry.warehouses?.filter(row => row.wid === entry.warehouseRecommendation?.recommended_wid)"
                  :key="warehouse.wid" :value="warehouse.wid" :label="warehouse.name" />
              </el-option-group>
              <el-option-group label="有效本地仓库">
                <el-option v-for="warehouse in entry.warehouses?.filter(row => row.wid !== entry.warehouseRecommendation?.recommended_wid)"
                  :key="warehouse.wid" :value="warehouse.wid" :label="warehouse.name" />
              </el-option-group>
            </el-select>
            <span v-else class="plan-text" :title="planWarehouseLabel(entry)">{{ planWarehouseLabel(entry) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="采购量（件）" min-width="185" align="right">
          <template #default="{ row: entry }">
            <!-- Element Plus initializes aria-disabled only when mounted. -->
            <el-input-number
              v-if="isEditable(entry)"
              :key="String(busy)"
              :modelValue="entry.quantity"
              @update:model-value="updatePlan(entry, 'quantity', $event)"
              :min="1"
              :max="1000000"
              :precision="0"
              controls-position="right"
              placeholder="填写数量"
              :disabled="busy"
              :aria-label="`${entry.target.localSku} 采购量`"
            />
            <span v-else class="plan-number">{{
              purchasePlanData(entry)?.quantity_plan ?? "待核"
            }}</span>
            <p v-if="quantityReason(entry)" class="plan-quantity-reason">{{ quantityReason(entry) }}</p>
          </template>
        </el-table-column>
        <el-table-column label="期望到货时间" min-width="160">
          <template #default="{ row: entry }">
            <el-date-picker
              v-if="isEditable(entry)"
              :modelValue="entry.expectDate"
              @update:model-value="
                updatePlan(entry, 'expectDate', $event || '')
              "
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="选填"
              :disabled="busy"
              :aria-label="`${entry.target.localSku} 期望到货日期`"
            />
            <span v-else>{{
              entry.action
                ? purchasePlanData(entry)?.expect_arrive_time ||
                  "—"
                : "待核"
            }}</span>
          </template>
        </el-table-column>
        <el-table-column label="产品备注" min-width="180">
          <template #default="{ row: entry }">
            <el-input
              v-if="isEditable(entry)"
              :modelValue="entry.remark"
              @update:model-value="updatePlan(entry, 'remark', $event)"
              :maxlength="500"
              :disabled="busy"
              placeholder="选填产品说明"
              :aria-label="`${entry.target.localSku} 产品备注`"
            />
            <span
              v-else
              class="plan-remark"
              :title="purchasePlanData(entry)?.remark || entry.action?.payload.request?.remark"
              >{{
                entry.action
                  ? purchasePlanData(entry)?.remark || entry.action.payload.request?.remark || "—"
                  : "待核"
              }}</span
            >
          </template>
        </el-table-column>
        <el-table-column label="采购计划信息" min-width="235">
          <template #default="{ row: entry }">
            <div class="plan-purchase-info" :class="{ 'plan-purchase-info-error': entry.error }">
              <span v-if="planInfo(entry) !== statusLabel(entry)" class="plan-state">{{ statusLabel(entry) }}</span>
              <el-popover v-if="planFacts(entry).length" trigger="click" placement="top-start"
                :width="440" popper-style="max-width: calc(100vw - 32px)">
                <template #reference>
                  <button type="button" class="plan-info-trigger plan-text" :class="{ 'plan-error': entry.error }"
                    :title="planInfo(entry)" :aria-label="`${entry.target.localSku} 采购计划信息`">
                    <span :role="entry.error ? 'alert' : undefined">{{ planInfo(entry) }}</span>
                  </button>
                </template>
                <div class="plan-facts">
                  <p v-for="fact in planFacts(entry)" :key="fact">{{ fact }}</p>
                </div>
              </el-popover>
              <span v-else class="plan-text" :class="{ 'plan-error': entry.error }"
                :title="planInfo(entry)" :role="entry.error ? 'alert' : undefined">{{ planInfo(entry) }}</span>
              <el-button v-if="entry.check?.status === 'existing' && entry.skip" text class="plan-edit"
                :disabled="busy" @click="allowAdditional(entry)">仍需追加</el-button>
              <el-button v-if="canEdit(entry) && !isEditable(entry)" text class="plan-edit"
                :disabled="busy" @click="editAgain(entry)">{{
                  entry.action.status === "success" ? "另建计划" : previewExpired(entry) ? "重新核对" : "修改"
                }}</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>
      <p v-if="pendingNotice" class="plan-error" role="alert">{{ pendingNotice }}</p>
    </div>
    <template #footer>
      <div class="plan-footer">
        <div class="plan-footer-total" role="status" aria-label="本批采购汇总">
          本次创建 <strong>{{ totals.skuCount }}</strong> 个 SKU · 采购
          <strong>{{ totals.quantity.toLocaleString("zh-CN") }}</strong> 件
          <span v-if="skippedCount"> · 已跳过 {{ skippedCount }} 个 SKU</span>
        </div>
        <el-button class="studio-ghost" :disabled="busy" @click="closePanel"
          >关闭</el-button
        >
        <el-button
          v-if="
            entries.some(
              entry => entry.action || entry.error || entry.submitted
            )
          "
          class="studio-ghost"
          :disabled="busy"
          @click="refreshResults"
          >刷新结果</el-button
        >
        <el-button
          v-if="drafts.length && !unresolved"
          class="studio-primary"
          :loading="busy"
          @click="preview"
          >核对计划（{{ drafts.length }}）</el-button
        >
        <el-button
          v-else-if="prepared.length && ready"
          class="studio-primary"
          :loading="busy"
          @click="submit"
          >创建一个采购批次（{{ prepared.length }} 个商品）</el-button
        >
      </div>
    </template>
  </PurchasePlanShell>
</template>

<style scoped>
.plan-batch {
  color: var(--ink-strong);
  font-size: var(--text-md);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.plan-batch p {
  margin: 8px 0;
}
.plan-summary,
.plan-footer {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: space-between;
}
.plan-summary {
  margin-bottom: 12px;
}
.plan-shop,
.plan-warehouse-select { width: 100%; }
.plan-warehouse-select :deep(.el-select__wrapper) { font-size: var(--text-md); }
.plan-summary span:last-child {
  color: var(--ink-body);
}
.plan-remove {
  padding: 0;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.plan-remove:not(:disabled):hover {
  color: var(--danger-ink);
  background: var(--danger-bg);
}
.plan-sku-input {
  display: grid;
  gap: 8px;
  margin-bottom: 12px;
}
.plan-sku-input label {
  font-weight: 600;
}
.plan-sku-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.plan-sku-notice {
  white-space: pre-wrap;
}
.plan-sku-input :deep(.el-textarea__inner) {
  font-size: var(--text-md);
}
.plan-quantity-tools {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}
.plan-quantity-tools span,
.plan-quantity-reason {
  color: var(--ink-body);
  font-size: var(--text-md);
}
.plan-quantity-reason { text-align: left; }
.plan-batch-remark {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}
.plan-batch-remark label,
.plan-batch-remark .el-button {
  flex: none;
}
.plan-batch-remark .el-input {
  flex: 1;
  min-width: 200px;
}
.plan-info {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
}
.plan-thumb {
  flex: 0 0 36px;
  width: 36px;
  height: 36px;
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
  background: var(--surface-base);
}
.plan-image-fallback {
  display: grid;
  place-items: center;
  width: 100%;
  height: 100%;
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.plan-info-text {
  display: grid;
  gap: 2px;
  min-width: 0;
  line-height: 1.25;
}
.plan-info strong,
.plan-name {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.plan-name {
  color: var(--ink-body);
  font-size: var(--text-base);
}
.plan-state {
  display: flex;
  flex: none;
  align-items: center;
  gap: 4px;
  color: var(--ink-body);
  font-size: var(--text-base);
  white-space: nowrap;
}
.plan-edit.el-button {
  color: var(--ink-body);
  font-size: var(--text-base);
  padding: 2px 6px;
}
.plan-edit.el-button:hover:not(:disabled) {
  color: var(--ink-strong);
  background: var(--surface-sunken);
}
.plan-number {
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}
.plan-remark,
.plan-text {
  display: block;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.plan-table :deep(.el-input-number),
.plan-table :deep(.el-date-editor) {
  width: 100%;
}
.plan-table :deep(th.el-table__cell),
.plan-table :deep(td.el-table__cell),
.plan-batch :deep(.el-input__inner),
.plan-batch :deep(.el-select__selected-item) {
  font-size: var(--text-md);
}
.plan-table :deep(th.el-table__cell),
.plan-table :deep(td.el-table__cell) {
  color: var(--ink-strong);
}
.plan-table :deep(.el-table__cell) {
  padding: 8px 0;
}
.plan-table :deep(.cell) {
  overflow-wrap: normal;
}
.plan-error {
  color: var(--danger-ink);
  white-space: pre-wrap;
}
.plan-check-time {
  color: var(--ink-body);
  font-size: var(--text-base);
}
.plan-purchase-info {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  white-space: nowrap;
}
.plan-purchase-info > .plan-text {
  flex: 1;
}
.plan-purchase-info .plan-error {
  white-space: normal;
  overflow: visible;
  text-overflow: clip;
  overflow-wrap: anywhere;
}
.plan-purchase-info-error {
  display: grid;
  white-space: normal;
}
.plan-info-trigger {
  padding: 0;
  color: inherit;
  text-align: left;
  cursor: pointer;
  background: none;
  border: 0;
  font: inherit;
}
.plan-info-trigger:hover {
  color: var(--ink-strong);
}
.plan-info-trigger.plan-error {
  color: var(--danger-ink);
}
.plan-facts {
  color: var(--ink-body);
  font-size: var(--text-md);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.plan-facts p {
  margin: 0;
}
.plan-facts p + p {
  margin-top: 8px;
}
.plan-footer {
  justify-content: flex-end;
  align-items: center;
}
.plan-footer-total {
  margin-right: auto;
  color: var(--ink-body);
  font-size: var(--text-md);
  white-space: nowrap;
}
.plan-footer-total strong {
  color: var(--ink-strong);
  font-variant-numeric: tabular-nums;
}
.plan-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}
</style>
