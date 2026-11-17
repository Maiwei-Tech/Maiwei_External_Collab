<script setup lang="ts">
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import {
  computed,
  onBeforeUnmount,
  onDeactivated,
  ref,
  shallowReactive,
  shallowRef,
  watch
} from "vue";
import { ElMessage } from "element-plus";
import { useUserStoreHook } from "@/store/modules/user";
import {
  catalogPurchaseKey,
  type CatalogIdentity
} from "@/api/catalog-purchase";
import {
  catalogPurchaseOptions,
  catalogPurchaseOptionsBatch,
  checkCatalogPurchases,
  executeCatalogPurchaseAction,
  previewCatalogPurchaseBatch,
  readCatalogPurchaseAction,
  type CatalogPurchaseAction,
  type CatalogPurchaseCheck,
  type CatalogPurchaseCheckRow,
  type CatalogPurchaseOptions,
  type CatalogPlanItem
} from "@/api/catalog-purchase-actions";
import {
  validCatalogQuantity,
  type CatalogCartItem
} from "../catalog-purchase-cart";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StepList, {
  type StepItem,
  type StepStatus
} from "@/components/portal/StepList.vue";
import PurchasePlanShell from "./PurchasePlanShell.vue";

interface Entry {
  row: CatalogCartItem;
  planSid: string;
  quantity: number | undefined;
  wid: number | undefined;
  expectDate: string;
  remark: string;
  remarkEdited?: boolean;
  options?: CatalogPurchaseOptions;
  action?: CatalogPurchaseAction;
  check?: CatalogPurchaseCheckRow;
  allowFingerprint?: string;
  confirmed: boolean;
  skip: boolean;
  submitted: boolean;
  blocked: boolean;
  error: string;
}
const props = defineProps<{ embedded?: boolean }>();
const emit = defineEmits<{
  "busy-change": [value: boolean];
  "locked-change": [value: boolean];
  "clearable-change": [value: boolean];
  closed: [];
  updated: [];
  submitted: [];
  created: [rows: CatalogIdentity[]];
  removed: [row: CatalogIdentity];
}>();
const user = useUserStoreHook();
const drawer = ref(false),
  busy = ref(false),
  owner = ref(""),
  batchOperator = ref("");
const entries = shallowRef<Entry[]>([]);
const localProductImage = usePublicImageDisplay(() => drawer.value || props.embedded ? entries.value.map(entry => entry.row.image_url) : []);
const syncWarning = computed(() =>
  [
    ...new Set(
      entries.value.map(entry => entry.check?.sync_warning).filter(Boolean)
    )
  ].join("；")
);
const bulkShop = ref<string | undefined>();
const bulkWarehouse = ref<number | undefined>();
const bulkEntries = computed(() => entries.value.filter(entry => editable(entry)));
const bulkShops = computed(() => (bulkEntries.value[0]?.options?.shops || []).filter(
  shop => bulkEntries.value.every(entry => entry.options?.shops.some(value => value.sid === shop.sid))
));
const bulkWarehouses = computed(() => (bulkEntries.value[0]?.options?.warehouses || []).filter(
  warehouse => bulkEntries.value.every(entry => entry.options?.warehouses.some(value => value.wid === warehouse.wid))
));
// Reactive row identity is shared with Element Table; frozen action receipts stay shallow.
const error = ref(""),
  progress = ref(""),
  checkedAt = ref(""),
  sharedRemark = ref("");
const storageBlocked = ref(false);
const submissionStage = ref<number | null>(null),
  submissionState = ref<StepStatus>("wait"),
  elapsedSeconds = ref(0);
let submissionStartedAt = 0;
let submissionTimer: ReturnType<typeof setInterval> | undefined;
const submissionStages = [
  { key: "check", title: "核对采购信息" },
  { key: "preview", title: "保存采购批次" },
  { key: "recheck", title: "提交前复核" },
  { key: "create", title: "创建采购计划" }
];
const submissionSteps = computed<StepItem[]>(() =>
  submissionStages.map((step, index) => ({
    ...step,
    status:
      submissionStage.value == null || index > submissionStage.value
        ? "wait"
        : index < submissionStage.value
          ? "done"
          : submissionState.value
  }))
);
const submissionDescription = computed(() => {
  const batch = entries.value.find(entry => entry.action?.status === "success")
    ?.action?.result.ppg_sn;
  if (submissionStage.value === 3 && submissionState.value === "done" && batch)
    return `采购批次 ${batch} 已创建，可在提交记录中查看。`;
  if (submissionState.value === "unknown")
    return error.value || (submissionStage.value === 3
      ? "提交结果暂未确认，请刷新原提交结果；不会重复创建。"
      : "采购信息尚未核实，本次未发送创建请求，请查看商品行提示。");
  return error.value || progress.value || "核对已结束，请查看商品行中的结果。";
});
function stopSubmissionClock() {
  if (submissionTimer !== undefined) clearInterval(submissionTimer);
  submissionTimer = undefined;
  if (submissionStartedAt)
    elapsedSeconds.value = Math.floor(
      (Date.now() - submissionStartedAt) / 1000
    );
}
function startSubmission(stage: number, reset = false) {
  stopSubmissionClock();
  if (reset || !submissionStartedAt) {
    submissionStartedAt = Date.now();
    elapsedSeconds.value = 0;
  }
  submissionStage.value = stage;
  submissionState.value = "run";
  submissionTimer = setInterval(() => {
    elapsedSeconds.value = Math.floor(
      (Date.now() - submissionStartedAt) / 1000
    );
  }, 1000);
}
function finishSubmission(status: StepStatus) {
  submissionState.value = status;
  stopSubmissionClock();
}
function resetSubmission() {
  stopSubmissionClock();
  submissionStage.value = null;
  submissionState.value = "wait";
  submissionStartedAt = 0;
  elapsedSeconds.value = 0;
}
const reading = ref(false), readTotal = ref(0), readCompleted = ref(0), readFailures = ref(0);
const canClear = computed(() => drawer.value && owner.value === user.username && (!busy.value || reading.value));
const readSummary = computed(() => {
  const pending = entries.value.filter(entry => entry.options?.blocked_by_pending || entry.submitted && entry.action?.status !== "success").length;
  return `${reading.value ? "正在读取采购资料" : "采购资料读取结束"}：已处理 ${readCompleted.value}/${readTotal.value} 个商品 · 原提交待核 ${pending} · 读取异常 ${readFailures.value}`;
});
function beginReading(total: number) {
  busy.value = true;
  reading.value = true;
  readTotal.value = total;
  readCompleted.value = 0;
  readFailures.value = 0;
}
let generation = 0;
let controller: AbortController | undefined;
const identities = (entry: Entry): CatalogIdentity => ({
  source_kind: "catalog",
  product_id: entry.row.product_id,
  local_sku: entry.row.local_sku
});
const identityKey = (entry: Entry) => catalogPurchaseKey(entry.row);
const receiptKey = (entry: Entry, account: string) =>
  `catalog-purchase-action:${JSON.stringify([account, entry.row.product_id, entry.row.local_sku])}`;
const draftKey = (entry: Entry, account: string) =>
  `${receiptKey(entry, account)}:fields:${entry.row.operator}`;
const batchRemarkKey = (account: string, operator: string) =>
  `catalog-purchase-batch-remark:${JSON.stringify([account, operator.trim(), entries.value.map(identityKey).sort()])}`;
function saveFields() {
  if (!drawer.value || owner.value !== user.username) return;
  try {
    const key = batchRemarkKey(owner.value, batchOperator.value);
    if (sharedRemark.value.trim() && entries.value.some(entry => !entry.submitted && entry.action?.status !== "success"))
      sessionStorage.setItem(key, sharedRemark.value);
    else sessionStorage.removeItem(key);
  } catch { ElMessage.warning("批次备注未能保存，请保持页面并检查浏览器存储。"); }
  for (const entry of entries.value) {
    try {
      if (entry.action || entry.submitted) sessionStorage.removeItem(draftKey(entry, owner.value));
      else sessionStorage.setItem(draftKey(entry, owner.value), JSON.stringify({
        quantity: entry.quantity ?? null, planSid: entry.planSid, wid: entry.wid ?? null,
        expectDate: entry.expectDate, remark: entry.remark, sourceQuantity: entry.row.quantity ?? null
      }));
    } catch { ElMessage.warning("采购填写内容未能保存，请保持页面并检查浏览器存储。"); }
  }
}
const submittedKey = (account: string, id: string) =>
  `catalog-purchase-submitted:${JSON.stringify([account, id])}`;
const unresolved = computed(
  () =>
    storageBlocked.value ||
    entries.value.some(
      entry =>
        entry.blocked ||
        (entry.submitted && entry.action?.status !== "success") ||
        (entry.action && !["prepared", "success"].includes(entry.action.status))
    )
);
const needsRefresh = computed(() => unresolved.value || readFailures.value > 0);
const refreshLabel = computed(() => entries.value.some(entry => entry.action &&
  entry.action.status !== "success" && (entry.submitted ||
    ["checking", "running", "unknown"].includes(entry.action.status)))
  ? "刷新提交结果" : "重新读取资料");
const unresolvedDescription = computed(() => {
  const ids = [...new Set(entries.value.filter(entry => entry.action &&
    (entry.submitted || ["checking", "running", "unknown"].includes(entry.action.status)))
    .map(entry => entry.action!.id))];
  return (ids.length ? `原操作编号：${ids.join("、")}。` : "") +
    `点击右下角“${refreshLabel.value}”查看；结果未核实前不能重复创建。未提交商品仍可填写备注；清空本批不删除提交记录。`;
});
const locked = computed(() => unresolved.value || entries.value.some(entry =>
  entry.submitted || (entry.action && entry.action.status !== "prepared")));
const drafts = computed(() =>
  entries.value.filter(
    entry => !entry.skip && entry.action?.status !== "success"
  )
);
const prepared = computed(() =>
  drafts.value.filter(
    entry =>
      entry.action?.status === "prepared" && entry.confirmed && !entry.error
  )
);
const ready = computed(
  () =>
    !unresolved.value &&
    drafts.value.length > 0 &&
    drafts.value.every(
      entry =>
        entry.action?.status === "prepared" && entry.confirmed && !entry.error
    ) &&
    prepared.value.every(
      entry => entry.action?.id === prepared.value[0]?.action?.id
    )
);
const summary = computed(() => {
  const active = entries.value.filter(entry => !entry.skip);
  return {
    count: active.length,
    quantity: active.reduce(
      (sum, entry) =>
        sum + (validCatalogQuantity(entry.quantity) ? entry.quantity : 0),
      0
    ),
    unfilled: active.filter(entry => !validCatalogQuantity(entry.quantity))
      .length,
    skipped: entries.value.length - active.length
  };
});
const touch = () => {
  entries.value = [...entries.value];
};
const active = (version: number, account: string) =>
  generation === version &&
  drawer.value &&
  owner.value === account &&
  user.username === account;
const message = (cause: unknown) => {
  const detail = (cause as { response?: { data?: { detail?: unknown } } })
    ?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : cause instanceof Error && /[\u4e00-\u9fff]/.test(cause.message)
      ? cause.message
      : "操作未完成，请读取原操作结果，勿重复创建。";
};
function editable(entry: Entry) {
  return (
    !busy.value &&
    !unresolved.value &&
    !entry.submitted &&
    (!entry.action || entry.action.status === "prepared")
  );
}
function remarkEditable(entry: Entry) {
  return (!busy.value || reading.value) && !entry.submitted &&
    (!entry.action || entry.action.status === "prepared");
}
function frozen(entry: Entry, action: CatalogPurchaseAction) {
  if (
    typeof action.id !== "string" ||
    !action.id ||
    action.kind !== "plan" ||
    action.payload.catalog_batch !== true ||
    action.payload.plan_batch !== true ||
    !Array.isArray(action.payload.catalog_items)
  )
    throw new Error("已保存操作不是本次登记商品采购批次，请核实原回执。");
  const items = action.payload.catalog_items.filter(
    item => catalogPurchaseKey(item) === identityKey(entry)
  );
  if (items.length !== 1)
    throw new Error("商品ID或SKU与已保存采购批次不一致，请核实原回执。");
  const item = items[0];
  const targets =
    action.payload.targets?.filter(
      target =>
        catalogPurchaseKey(target) === identityKey(entry) &&
        target.plan_sid === item.plan_sid
    ) || [];
  if (
    targets.length !== 1 ||
    action.payload.targets.length !== action.payload.catalog_items.length
  )
    throw new Error("已保存整批的登记商品身份范围不完整，请读取原回执。");
  const rows =
    action.payload.request?.data.filter(
      row => row.sku === item.local_sku && String(row.sid || "") === item.plan_sid
    ) || [];
  if (
    rows.length !== 1 ||
    rows[0].quantity_plan !== item.quantity ||
    rows[0].wid !== item.wid ||
    !validCatalogQuantity(item.quantity) ||
    !Number.isSafeInteger(item.wid) ||
    item.wid <= 0
  )
    throw new Error("采购回执的数量、仓库或店铺映射不完整，请核实原操作。");
  return { item, row: rows[0] };
}
function remember(entry: Entry, account = owner.value) {
  if (!entry.action) return;
  frozen(entry, entry.action);
  try {
    sessionStorage.setItem(
      receiptKey(entry, account),
      JSON.stringify({ id: entry.action.id, submitted: entry.submitted })
    );
  } catch {
    storageBlocked.value = true;
    throw new Error("采购操作编号未能保存，请恢复浏览器存储后刷新提交结果。");
  }
}
function hydrate(entry: Entry, action: CatalogPurchaseAction) {
  const { item, row } = frozen(entry, action);
  entry.planSid = item.plan_sid;
  entry.quantity = item.quantity;
  entry.wid = item.wid;
  entry.expectDate = row.expect_arrive_time || item.expect_date || "";
  entry.remark = item.remark;
}
function applyAction(
  entry: Entry,
  action: CatalogPurchaseAction,
  submitted = entry.submitted
) {
  hydrate(entry, action);
  if (action.status === "failed") {
    sessionStorage.removeItem(receiptKey(entry, owner.value));
    sessionStorage.removeItem(submittedKey(owner.value, action.id));
    entry.action = undefined;
    entry.submitted = false;
    entry.confirmed = false;
    entry.check = undefined;
    entry.allowFingerprint = undefined;
    entry.skip = false;
    entry.error = "";
    error.value = action.result.note || "原提交已确认失败，记录已保留，可重新核对。";
    return;
  }
  entry.action = action;
  entry.submitted =
    submitted ||
    ["checking", "running", "unknown", "success"].includes(action.status);
  entry.confirmed = false;
  entry.skip = false;
  entry.error = "";
  remember(entry);
}
function invalidate(draftsOnly = false) {
  if (
    !draftsOnly &&
    entries.value.some(
      entry =>
        entry.action && (entry.action.status !== "prepared" || entry.submitted)
    )
  )
    throw new Error("原批次已提交或结果待核，请先读取原回执。");
  try {
    for (const entry of entries.value)
      if (entry.action?.status === "prepared" && !entry.submitted)
        sessionStorage.removeItem(receiptKey(entry, owner.value));
  } catch {
    throw new Error("浏览器存储不可用，暂不能修改已核对批次。");
  }
  for (const entry of entries.value) {
    if (entry.submitted || entry.action && entry.action.status !== "prepared") continue;
    entry.action = undefined;
    entry.confirmed = false;
    entry.check = undefined;
    entry.allowFingerprint = undefined;
    entry.skip = false;
    entry.error = "";
  }
  checkedAt.value = "";
  resetSubmission();
  touch();
}
async function batchOptions(values: Entry[]) {
  const found = new Map<string, CatalogPurchaseOptions>();
  if (values.length < 2) return found;
  const response = await catalogPurchaseOptionsBatch(values.map(entry => ({
    ...identities(entry), ...(entry.planSid ? { plan_sid: entry.planSid } : {})
  })), controller?.signal);
  const wanted = new Set(values.map(identityKey));
  if (response.items.length !== wanted.size) throw new Error("整批采购选项范围不一致，请重新读取。");
  for (const value of response.items) {
    const key = catalogPurchaseKey(value.identity);
    if (!wanted.has(key) || found.has(key)) throw new Error("整批采购商品身份不一致，请重新读取。");
    found.set(key, value);
  }
  return found;
}
async function options(entry: Entry, version: number, account: string,
  loaded?: CatalogPurchaseOptions, receipts?: Map<string, Promise<CatalogPurchaseAction>>) {
  const data = loaded || await catalogPurchaseOptions(
    {
      ...identities(entry),
      ...(entry.planSid ? { plan_sid: entry.planSid } : {})
    },
    controller?.signal
  );
  if (!active(version, account)) return;
  if (
    catalogPurchaseKey(data.identity) !== identityKey(entry) ||
    data.operator !== entry.row.operator
  )
    throw new Error("商品注册身份或运营归属已变化，请刷新新品清单。");
  entry.options = data;
  entry.blocked = data.blocked_by_pending;
  if (!entry.action) {
    if (!entry.planSid) entry.planSid = data.default_plan_sid || "";
    if (entry.wid === undefined) entry.wid = data.default_wid ?? undefined;
  }
  const saved = sessionStorage.getItem(receiptKey(entry, account));
  const record: { id: string; submitted?: boolean } | undefined = saved
    ? JSON.parse(saved)
    : undefined;
  const ids = [
    ...new Set([
      ...(record ? [record.id] : []),
      ...(data.pending_actions || []).map(action => action.id)
    ])
  ];
  const recovered: CatalogPurchaseAction[] = [];
  for (const id of ids) {
    let reading = receipts?.get(id);
    if (!reading) {
      reading = readCatalogPurchaseAction(id, controller?.signal);
      receipts?.set(id, reading);
    }
    const action = await reading;
    if (!active(version, account)) return;
    if (action.id !== id) throw new Error("原操作编号不一致，请核实回执。");
    frozen(entry, action);
    if (action.status === "failed") {
      hydrate(entry, action);
      sessionStorage.removeItem(receiptKey(entry, account));
      sessionStorage.removeItem(submittedKey(account, action.id));
      entry.submitted = false;
      continue;
    }
    if (action.status !== "superseded") recovered.push(action);
  }
  if (recovered.length > 1) {
    entry.blocked = true;
    throw new Error("该商品有多个已保存采购操作，请先在原批次核实回执。");
  }
  if (recovered.length) {
    const action = recovered[0];
    applyAction(
      entry,
      action,
      (action.id === record?.id && Boolean(record?.submitted)) ||
        sessionStorage.getItem(submittedKey(account, action.id)) === "1"
    );
  }
  touch();
}
function validRows(rows: CatalogCartItem[]) {
  const unique = new Set(rows.map(catalogPurchaseKey));
  return !(
    !rows.length ||
    rows.length > 100 ||
    unique.size !== rows.length ||
    rows.some(
      row =>
        row.source_kind !== "catalog" ||
        !Number.isSafeInteger(row.product_id) ||
        row.product_id <= 0 ||
        !row.local_sku.trim() ||
        !row.operator?.trim() ||
        row.can_purchase !== true
    ) ||
    new Set(rows.map(row => row.operator?.trim())).size !== 1
  );
}
function newEntry(row: CatalogCartItem): Entry {
  return shallowReactive<Entry>({
    row: { ...row },
    planSid: "",
    quantity: row.quantity,
    wid: undefined,
    expectDate: "",
    remark: "",
    confirmed: false,
    skip: false,
    submitted: false,
    blocked: false,
    error: ""
  });
}
async function open(rows: CatalogCartItem[]) {
  if (busy.value || !user.username) return;
  if (!validRows(rows)) {
    ElMessage.warning(
      "请选择同一运营的1至100个已核实登记商品，不可重复商品身份。"
    );
    return;
  }
  stop();
  const version = ++generation,
    account = user.username;
  owner.value = account;
  batchOperator.value = rows[0].operator!.trim();
  entries.value = rows.map(newEntry);
  try { sharedRemark.value = sessionStorage.getItem(batchRemarkKey(account, batchOperator.value)) || ""; }
  catch { ElMessage.warning("批次备注草稿读取失败，请核对本批备注。"); }
  drawer.value = true;
  beginReading(rows.length);
  controller = new AbortController();
  try {
    progress.value = "读取整批店铺、仓库和原回执…";
    const loaded = await batchOptions(entries.value);
    const receipts = new Map<string, Promise<CatalogPurchaseAction>>();
    for (const entry of entries.value) {
      if (!active(version, account)) return;
      try {
        const saved = JSON.parse(sessionStorage.getItem(draftKey(entry, account)) || "null");
        const useDraft = saved && saved.sourceQuantity === (entry.row.quantity ?? null);
        await options(entry, version, account, loaded.get(identityKey(entry)), receipts);
        if (active(version, account) && useDraft && !entry.action && !entry.submitted &&
            (saved.planSid === "" || entry.options?.shops.some(shop => shop.sid === saved.planSid)) && entry.planSid !== saved.planSid) {
          entry.planSid = saved.planSid;
          entry.wid = undefined;
          await options(entry, version, account);
        }
        if (active(version, account) && useDraft && !entry.action && !entry.submitted) {
          entry.quantity = saved.quantity ?? undefined;
          entry.expectDate = saved.expectDate;
          if (!entry.remarkEdited) entry.remark = saved.remark;
          entry.wid = saved.wid != null && entry.options?.warehouses.some(row => row.wid === saved.wid)
            ? saved.wid : undefined;
          if (saved.planSid !== "" && !entry.options?.shops.some(shop => shop.sid === saved.planSid)) {
            entry.planSid = "";
            entry.wid = undefined;
            entry.error = "原草稿店铺已不可用，请重新选择采购店铺并核对。";
          }
          touch();
        }
      } catch (cause) {
        if (active(version, account)) {
          readFailures.value++;
          entry.error = message(cause);
          entry.blocked = true;
          touch();
        }
      } finally {
        if (active(version, account)) readCompleted.value++;
      }
    }
  } catch (cause) {
    if (active(version, account)) {
      error.value = message(cause);
      readFailures.value = entries.value.length;
      entries.value.forEach(entry => { entry.blocked = true; });
      touch();
    }
  } finally {
    if (active(version, account)) {
      busy.value = false;
      reading.value = false;
      progress.value = "";
    }
  }
}
async function appendRows(rows: CatalogCartItem[], quantities: Record<string, number> = {}): Promise<boolean> {
  if (busy.value || locked.value || !drawer.value || owner.value !== user.username)
    return false;
  error.value = "";
  const existing = new Map(entries.value.map(entry => [identityKey(entry), entry]));
  const additions = rows.filter(row => !existing.has(catalogPurchaseKey(row)));
  if (!validRows(rows) || !validRows([...entries.value.map(entry => entry.row), ...additions]) ||
    rows.some(row => row.operator?.trim() !== batchOperator.value)) {
    error.value = "请选择同一运营的1至100个已核实登记商品，不可重复商品身份。";
    return false;
  }
  for (const row of rows) {
    const key = catalogPurchaseKey(row);
    if ((Object.hasOwn(quantities, key) && !validCatalogQuantity(quantities[key])) ||
      (!existing.has(key) && row.quantity !== undefined && !validCatalogQuantity(row.quantity))) {
      error.value = `SKU ${row.local_sku} 的采购量须为1至1000000的整数。`;
      return false;
    }
  }
  if (additions.length) {
    try { invalidate(); }
    catch (cause) { error.value = message(cause); return false; }
  }
  for (const row of rows) {
    const key = catalogPurchaseKey(row), entry = existing.get(key);
    if (!entry || !Object.hasOwn(quantities, key)) continue;
    update(entry, "quantity", quantities[key]);
    if (entry.quantity !== quantities[key] || error.value) return false;
    entry.row.quantity = quantities[key];
  }
  if (!additions.length) return true;
  const added = additions.map(row => {
    const key = catalogPurchaseKey(row);
    return newEntry({ ...row, quantity: Object.hasOwn(quantities, key) ? quantities[key] : row.quantity });
  });
  entries.value = [...entries.value, ...added];
  const version = generation, account = owner.value;
  beginReading(added.length);
  controller = new AbortController();
  try {
    const loaded = await batchOptions(added);
    const receipts = new Map<string, Promise<CatalogPurchaseAction>>();
    for (const entry of added) {
      if (!active(version, account)) return false;
      try { await options(entry, version, account, loaded.get(identityKey(entry)), receipts); }
      catch (cause) {
        if (active(version, account)) {
          readFailures.value++;
          entry.error = message(cause);
          entry.blocked = true;
          touch();
        }
      }
      if (active(version, account)) readCompleted.value++;
    }
    return active(version, account);
  } catch (cause) {
    if (!active(version, account)) return false;
    error.value = message(cause);
    readFailures.value = added.length;
    added.forEach(entry => { entry.blocked = true; entry.error = error.value; });
    touch();
    return true;
  } finally {
    if (active(version, account)) { busy.value = false; reading.value = false; progress.value = ""; }
  }
}
function update<K extends "quantity" | "wid" | "expectDate" | "remark">(
  entry: Entry,
  key: K,
  value: Entry[K]
) {
  if (
    !(key === "remark" ? remarkEditable(entry) : editable(entry)) ||
    !entries.value.includes(entry) ||
    entry[key] === value
  )
    return;
  try {
    invalidate(key === "remark");
    entry[key] = value;
    if (key === "remark") entry.remarkEdited = true;
    error.value = "";
    touch();
  } catch (cause) {
    error.value = message(cause);
  }
}
async function changeShop(entry: Entry, value: unknown) {
  if (
    !editable(entry) ||
    typeof value !== "string" ||
    (value !== "" && !entry.options?.shops.some(shop => shop.sid === value)) ||
    value === entry.planSid
  )
    return;
  try {
    invalidate();
  } catch (cause) {
    error.value = message(cause);
    return;
  }
  entry.planSid = value;
  entry.wid = undefined;
  const version = generation,
    account = owner.value;
  beginReading(1);
  controller = new AbortController();
  progress.value = "读取目标店铺的仓库推荐…";
  try {
    await options(entry, version, account);
  } catch (cause) {
    if (active(version, account)) {
      entry.error = message(cause);
      readFailures.value++;
      entry.blocked = true;
      touch();
    }
  } finally {
    if (active(version, account)) {
      busy.value = false;
      reading.value = false;
      readCompleted.value = 1;
      progress.value = "";
    }
  }
}
function remove(entry: Entry) {
  if (!editable(entry) || !entries.value.includes(entry)) return;
  try {
    invalidate();
    sessionStorage.removeItem(draftKey(entry, owner.value));
    entries.value = entries.value.filter(item => item !== entry);
    emit("removed", identities(entry));
  } catch (cause) {
    error.value = message(cause);
  }
}
function clearDrafts(): boolean {
  if (!canClear.value) return false;
  try {
    sessionStorage.removeItem(batchRemarkKey(owner.value, batchOperator.value));
    for (const entry of entries.value) {
      sessionStorage.removeItem(draftKey(entry, owner.value));
      if (entry.action?.status === "prepared" && !entry.submitted)
        sessionStorage.removeItem(receiptKey(entry, owner.value));
    }
  } catch (cause) {
    error.value = message(cause);
    return false;
  }
  cancelReading();
  const removed = entries.value;
  entries.value = [];
  resetSubmission();
  sharedRemark.value = "";
  checkedAt.value = "";
  readTotal.value = readCompleted.value = readFailures.value = 0;
  error.value = "";
  storageBlocked.value = false;
  removed.forEach(entry => emit("removed", identities(entry)));
  return true;
}
function cancelReading() {
  if (!reading.value) return;
  generation++;
  controller?.abort();
  controller = undefined;
  reading.value = false;
  busy.value = false;
  progress.value = "";
  for (const entry of entries.value) {
    if (!entry.action) {
      entry.blocked = true;
      entry.error = "读取已停止，请重新读取资料后再提交。";
    }
  }
  touch();
}
async function fillDestinations() {
  const values = bulkEntries.value;
  const sid = bulkShop.value, wid = bulkWarehouse.value;
  if (!values.length || busy.value || unresolved.value ||
      (sid === undefined && wid === undefined)) return;
  if ((sid && !bulkShops.value.some(shop => shop.sid === sid)) ||
      (wid !== undefined && !bulkWarehouses.value.some(warehouse => warehouse.wid === wid))) return;
  try { invalidate(); } catch (cause) { error.value = message(cause); return; }
  for (const entry of values) {
    if (sid !== undefined) entry.planSid = sid;
    if (wid !== undefined) entry.wid = wid;
  }
  touch();
  if (sid === undefined) return;
  const version = generation, account = owner.value;
  beginReading(values.length);
  controller = new AbortController();
  try {
    const loaded = await batchOptions(values);
    for (const entry of values) {
      if (!active(version, account)) return;
      await options(entry, version, account, loaded.get(identityKey(entry)));
      if (active(version, account)) readCompleted.value++;
    }
    touch();
  } catch (cause) {
    if (active(version, account)) {
      error.value = message(cause);
      readFailures.value++;
      values.forEach(entry => { entry.blocked = true; });
      touch();
    }
  } finally {
    if (active(version, account)) { busy.value = false; reading.value = false; }
  }
}
function checkTargets(values: Entry[]) {
  return values.map(entry => ({
    ...identities(entry),
    plan_sid: entry.planSid,
    ...(entry.action ? { exclude_action_id: entry.action.id } : {})
  }));
}
function matchChecks(values: Entry[], result: CatalogPurchaseCheck) {
  if (result.rows.length !== values.length)
    throw new Error("即时采购核对未完整返回，请重试核对。");
  return values.map(entry => {
    const matches = result.rows.filter(
      row =>
        catalogPurchaseKey(row.identity) === identityKey(entry) &&
        row.plan_sid === entry.planSid
    );
    if (matches.length !== 1 || !/^[a-f0-9]{64}$/i.test(matches[0].fingerprint))
      throw new Error("即时采购核对的商品身份或指纹不完整，请重试核对。");
    return matches[0];
  });
}
function destinationError(entry: Entry) {
  return entry.planSid && !entry.options?.shops.some(shop => shop.sid === entry.planSid)
    ? "请选择当前有效的目标店铺。"
    : "";
}
function inputError(entry: Entry) {
  return (
    destinationError(entry) ||
    (!entry.options?.warehouses.some(warehouse => warehouse.wid === entry.wid)
      ? "请选择当前有效的收货仓库。"
      : !validCatalogQuantity(entry.quantity)
        ? "采购量须手填1至1000000的整数。"
        : "")
  );
}
async function preview() {
  if (
    busy.value ||
    unresolved.value ||
    !drawer.value ||
    user.username !== owner.value
  )
    return;
  const values = entries.value.filter(
    entry => entry.action?.status !== "success"
  );
  if (!values.length) return;
  if (values.some(entry => !entry.options || destinationError(entry))) {
    values.forEach(entry => {
      entry.error = destinationError(entry);
    });
    touch();
    return;
  }
  const version = generation,
    account = owner.value;
  busy.value = true;
  error.value = "";
  controller = new AbortController();
  startSubmission(0, true);
  try {
    // Current checks exclude the same saved preview; no new execution is inferred from lifetime status.
    progress.value = "即时核对全局采购计划、采购单和当前供应…";
    const result = await checkCatalogPurchases(
      checkTargets(values),
      controller.signal
    );
    if (!active(version, account)) return;
    const checks = matchChecks(values, result);
    checkedAt.value = result.checked_at;
    for (let index = 0; index < values.length; index++) {
      const entry = values[index],
        check = checks[index];
      entry.check = check;
      entry.skip =
        check.status === "existing" &&
        entry.allowFingerprint !== check.fingerprint;
      entry.confirmed = false;
      entry.error =
        check.status === "unknown"
          ? check.note || "当前采购供应尚未核实，本次不能创建。"
          : "";
    }
    touch();
    if (checks.some(check => check.status === "unknown")) {
      finishSubmission("unknown");
      return;
    }
    const batch = values.filter(entry => !entry.skip);
    if (!batch.length) return;
    for (const entry of batch) {
      entry.error = inputError(entry);
      if (entry.error) {
        touch();
        return;
      }
    }
    const items: CatalogPlanItem[] = batch.map(entry => ({
      ...identities(entry),
      plan_sid: entry.planSid,
      quantity: entry.quantity!,
      wid: entry.wid!,
      expect_date: entry.expectDate || null,
      remark: entry.remark,
      check_fingerprint: entry.check!.fingerprint,
      allow_existing: entry.check!.status === "existing"
    }));
    progress.value = "预览整批采购计划…";
    startSubmission(1);
    const action = await previewCatalogPurchaseBatch(items, sharedRemark.value);
    if (!active(version, account)) return;
    if (action.payload.catalog_items.length !== batch.length)
      throw new Error("整批预览范围与本次选品不一致，请核实原操作。");
    for (const entry of batch) {
      frozen(entry, action);
      entry.action = action;
      entry.submitted = false;
      entry.confirmed = action.status === "prepared";
      remember(entry);
    }
    touch();
  } catch (cause) {
    if (active(version, account)) {
      error.value = message(cause);
      values.forEach(entry => {
        entry.confirmed = false;
      });
      touch();
    }
  } finally {
    if (active(version, account)) {
      if (submissionState.value === "run")
        finishSubmission(
          error.value || values.some(entry => entry.error) ? "fail" : "done"
        );
      busy.value = false;
      progress.value = "";
    }
  }
}
function allowAdditional(entry: Entry) {
  if (!editable(entry) || entry.check?.status !== "existing" || !entry.skip)
    return;
  entry.allowFingerprint = entry.check.fingerprint;
  entry.skip = false;
  entry.confirmed = false;
  touch();
}
function complete(action: CatalogPurchaseAction, values: Entry[]) {
  if (action.status === "success") emit("created", values.map(identities));
}
async function followSubmission(
  action: CatalogPurchaseAction,
  version: number,
  account: string
) {
  for (
    let attempt = 0;
    attempt < 3 && ["checking", "running", "unknown"].includes(action.status);
    attempt++
  ) {
    error.value = "";
    progress.value = "正在读取原提交结果，不会再次发送创建请求…";
    await new Promise(resolve => setTimeout(resolve, 1500));
    if (!active(version, account)) return action;
    const latest = await readCatalogPurchaseAction(action.id);
    if (!active(version, account)) return action;
    if (latest.id !== action.id)
      throw new Error("返回操作编号不一致，请读取原回执。");
    action = latest;
  }
  return action;
}
function showSubmissionResult(action: CatalogPurchaseAction) {
  if (action.status === "success") {
    error.value = "";
    finishSubmission("done");
    ElMessage.success(`采购批次 ${action.result.ppg_sn || ""} 已创建`);
  } else {
    error.value = action.result.note || error.value || (["checking", "running", "unknown"].includes(action.status)
      ? "提交结果暂未确认，请刷新原提交结果，勿重复创建。"
      : "本次创建未成功，请查看提交记录中的原因。");
    finishSubmission(
      ["checking", "running", "unknown"].includes(action.status)
        ? "unknown"
        : "fail"
    );
  }
}
async function createPlans() {
  if (busy.value || unresolved.value || !drawer.value || owner.value !== user.username) return;
  const version = generation, account = owner.value;
  if (!ready.value) await preview();
  if (active(version, account) && ready.value) await submit();
}
async function submit() {
  if (
    busy.value ||
    !ready.value ||
    user.username !== owner.value ||
    !drawer.value
  )
    return;
  const values = [...prepared.value],
    action = values[0]?.action;
  if (
    !action ||
    values.some(entry => entry.action?.id !== action.id) ||
    action.payload.catalog_items.length !== values.length
  ) {
    error.value = "请恢复完整原批次，不能只提交已保存批次的一部分。";
    return;
  }
  const version = generation,
    account = owner.value;
  let executionStarted = false;
  busy.value = true;
  error.value = "";
  controller = new AbortController();
  startSubmission(
    2,
    submissionStage.value !== 1 || submissionState.value !== "done"
  );
  try {
    progress.value = "提交前再次核对采购事实…";
    const checked = await checkCatalogPurchases(
      checkTargets(values),
      controller.signal
    );
    if (!active(version, account)) return;
    const checks = matchChecks(values, checked);
    if (
      checks.some(
        (check, index) =>
          check.status === "unknown" ||
          check.fingerprint !== values[index].check?.fingerprint ||
          check.status !== values[index].check?.status
      )
    ) {
      values.forEach((entry, index) => {
        entry.confirmed = false;
        entry.check = checks[index];
        entry.allowFingerprint = undefined;
        entry.skip = checks[index].status === "existing";
        entry.error =
          checks[index].status === "unknown" ? checks[index].note : "";
      });
      checkedAt.value = checked.checked_at;
      error.value = "采购信息已变化，请重新核对。本次未调用创建。";
      touch();
      return;
    }
    values.forEach(entry => {
      frozen(entry, action);
      remember(entry, account);
    });
    try {
      sessionStorage.setItem(submittedKey(account, action.id), "1");
    } catch {
      storageBlocked.value = true;
      throw new Error(
        "原操作提交标记未能保存，本次尚未调用创建；恢复存储后刷新提交结果。"
      );
    }
    values.forEach(entry => {
      entry.submitted = true;
    });
    touch();
    progress.value = "创建中，请勿重复提交…";
    startSubmission(3);
    executionStarted = true;
    let result = await executeCatalogPurchaseAction(action.id);
    if (!active(version, account)) return;
    if (result.id !== action.id)
      throw new Error("返回操作编号不一致，请读取原回执。");
    values.forEach(entry => applyAction(entry, result, true));
    touch();
    result = await followSubmission(result, version, account);
    if (!active(version, account)) return;
    values.forEach(entry => applyAction(entry, result, true));
    touch();
    showSubmissionResult(result);
    complete(result, values);
  } catch (cause) {
    if (active(version, account)) {
      error.value = message(cause);
      if (values.some(entry => entry.submitted)) {
        try {
          let result = await readCatalogPurchaseAction(action.id);
          if (!active(version, account)) return;
          if (result.id !== action.id) throw new Error("返回操作编号不一致");
          const status = (cause as { response?: { status?: number } })?.response
            ?.status;
          const rejected =
            typeof status === "number" &&
            status >= 400 &&
            status < 500 &&
            result.status === "prepared";
          if (rejected)
            sessionStorage.removeItem(submittedKey(account, action.id));
          values.forEach(entry =>
            applyAction(entry, result, executionStarted && !rejected)
          );
          touch();
          if (!rejected)
            result = await followSubmission(result, version, account);
          if (!active(version, account)) return;
          values.forEach(entry =>
            applyAction(entry, result, executionStarted && !rejected)
          );
          touch();
          showSubmissionResult(result);
          complete(result, values);
        } catch {
          /* Keep the original submitted ID. Never retry or create another operation. */
        }
      }
      touch();
    }
  } finally {
    if (active(version, account)) {
      if (submissionState.value === "run")
        finishSubmission(executionStarted ? "unknown" : "fail");
      busy.value = false;
      progress.value = "";
      emit("updated");
      if (executionStarted) emit("submitted");
    }
  }
}
async function refreshResults() {
  if (busy.value || !drawer.value || owner.value !== user.username) return;
  const version = generation,
    account = owner.value;
  beginReading(entries.value.length);
  error.value = "";
  progress.value = "读取原采购回执…";
  controller = new AbortController();
  try {
    const actions = [
      ...new Set(
        entries.value
          .map(entry => entry.action?.id)
          .filter((id): id is string => Boolean(id))
      )
    ];
    for (const id of actions) {
      const action = await readCatalogPurchaseAction(id, controller.signal);
      if (!active(version, account)) return;
      if (action.id !== id) throw new Error("原操作编号不一致，请核实回执。");
      const values = entries.value.filter(entry => entry.action?.id === id);
      readCompleted.value += values.length;
      if (action.status === "superseded") {
        values.forEach(entry => {
          entry.action = undefined;
          entry.submitted = false;
          entry.confirmed = false;
          entry.check = undefined;
          entry.allowFingerprint = undefined;
          entry.skip = false;
          entry.error = "";
        });
        touch();
        continue;
      }
      values.forEach(entry => applyAction(entry, action));
      if (["checking", "running", "unknown"].includes(action.status)) {
        error.value = action.result.note || (action.status === "unknown"
          ? "领星创建结果仍待核验，请保留原操作编号，勿重复创建。"
          : "原采购操作仍在处理中，请稍后读取原回执，勿重复创建。");
        touch();
        continue;
      }
      const loaded = await batchOptions(values);
      for (const entry of values) {
        const latest = loaded.get(identityKey(entry)) || await catalogPurchaseOptions(
          { ...identities(entry), plan_sid: entry.planSid },
          controller.signal
        );
        if (!active(version, account)) return;
        if (
          catalogPurchaseKey(latest.identity) !== identityKey(entry) ||
          latest.operator !== entry.row.operator
        )
          throw new Error("当前商品注册或运营归属已变化，请核实原回执。");
        entry.options = latest;
        entry.blocked = latest.blocked_by_pending;
      }
      touch();
      complete(action, values);
    }
    storageBlocked.value = false;
    const drafts = entries.value.filter(entry => !entry.action);
    const loaded = await batchOptions(drafts);
    const receipts = new Map<string, Promise<CatalogPurchaseAction>>();
    for (const entry of drafts) {
      if (!active(version, account)) return;
      entry.blocked = false;
      entry.error = "";
      await options(entry, version, account, loaded.get(identityKey(entry)), receipts);
      if (active(version, account)) readCompleted.value = Math.min(readTotal.value, readCompleted.value + 1);
    }
    touch();
  } catch (cause) {
    if (active(version, account)) {
      error.value = message(cause);
      readFailures.value++;
    }
  } finally {
    if (active(version, account)) {
      busy.value = false;
      reading.value = false;
      progress.value = "";
      emit("updated");
    }
  }
}
function changeSharedRemark(value: string) {
  if (
    busy.value && !reading.value
  )
    return;
  try {
    invalidate(true);
    sharedRemark.value = value;
    error.value = "";
  } catch (cause) {
    error.value = message(cause);
  }
}
function stop() {
  resetSubmission();
  saveFields();
  generation++;
  controller?.abort();
  controller = undefined;
  drawer.value = false;
  busy.value = false;
  reading.value = false;
  readTotal.value = readCompleted.value = readFailures.value = 0;
  owner.value = "";
  batchOperator.value = "";
  entries.value = [];
  error.value = "";
  progress.value = "";
  checkedAt.value = "";
  sharedRemark.value = "";
  storageBlocked.value = false;
  bulkShop.value = undefined;
  bulkWarehouse.value = undefined;
}
function requestClose() {
  if (busy.value) return;
  if (props.embedded) { stop(); emit("closed"); }
  else drawer.value = false;
}
function panelClosed() { stop(); emit("closed"); }
watch(() => user.username, stop, { flush: "sync" });
watch(busy, value => emit("busy-change", value), { flush: "sync" });
watch(locked, value => emit("locked-change", value), { immediate: true, flush: "sync" });
watch(canClear, value => emit("clearable-change", value), { immediate: true, flush: "sync" });
onBeforeUnmount(stop);
onDeactivated(stop);
defineExpose({ open, appendRows, clearDrafts, stop, refreshResults });
const statusLabel = (entry: Entry) =>
  entry.skip
    ? "本次跳过"
    : entry.blocked
      ? "原操作待核"
      : entry.action
        ? {
            prepared: entry.confirmed ? "已核对" : "需重新核对",
            checking: "提交前核查中",
            running: "执行中",
            unknown: "结果待核",
            success: "已创建"
          }[entry.action.status] || "状态待核"
        : entry.submitted
          ? "原提交结果待核"
          : "待核对";
const warehouseLabel = (entry: Entry) =>
  entry.options?.warehouses.find(warehouse => warehouse.wid === entry.wid)
    ?.name ||
  (entry.wid ? `仓库ID ${entry.wid}（历史冻结）` : "请选择收货仓库");
const displayTime = (value: string | null | undefined) =>
  value?.replace("T", " ").slice(0, 19) || "未提供";
const quantityLabel = (quantity: number | null) =>
  quantity == null ? "数量待核" : `${quantity} 件`;
const purchaseSummary = (entry: Entry) => {
  const facts: string[] = [];
  if (entry.action?.result.ppg_sn)
    facts.push(`采购批次 ${entry.action.result.ppg_sn}`);
  for (const purchase of entry.check?.purchases || []) {
    facts.push(
      `${purchase.plan_sn || "计划编号待核"} · ${purchase.status_text} · ${quantityLabel(purchase.quantity)}`
    );
    for (const order of purchase.orders)
      facts.push(
        `${order.order_sn} · ${order.status_text} · ${quantityLabel(order.quantity)}`
      );
  }
  if (!facts.length && entry.check)
    facts.push(
      entry.check.status === "unknown"
        ? "当前供应待核"
        : entry.check.first_purchase_label
    );
  if (entry.check?.hidden_history_exists) facts.push("另有权限外采购历史");
  return facts.join("；") || statusLabel(entry);
};
</script>

<template>
  <PurchasePlanShell
    v-model="drawer"
    :embedded="props.embedded"
    title="新品采购计划"
    :busy="busy"
    @closed="panelClosed"
  >
    <div class="catalog-plan">
      <div class="catalog-plan-summary">
        <span
          >{{ entries[0]?.row.operator || "本批新品" }} ·
          {{ entries.length }} 个商品</span
        ><span v-if="checkedAt">核对 {{ displayTime(checkedAt) }}</span>
      </div>
      <div class="catalog-bulk-destination">
        <el-select v-model="bulkShop" filterable placeholder="统一采购店铺（选填）" aria-label="统一采购店铺" :disabled="!bulkEntries.length">
          <el-option label="不填店铺" value="" />
          <el-option v-for="shop in bulkShops" :key="shop.sid" :label="shop.name" :value="shop.sid" />
        </el-select>
        <el-select v-model="bulkWarehouse" filterable clearable placeholder="统一收货仓库" aria-label="统一收货仓库" :disabled="!bulkEntries.length">
          <el-option v-for="warehouse in bulkWarehouses" :key="warehouse.wid" :label="warehouse.name" :value="warehouse.wid" />
        </el-select>
        <el-button class="studio-ghost" :disabled="!bulkEntries.length || (bulkShop === undefined && bulkWarehouse === undefined)" @click="fillDestinations">一键填写</el-button>
        <span>应用到当前可编辑商品，填写后需重新核对</span>
      </div>
      <NoticeBar
        v-if="syncWarning"
        title="采购数据同步较早"
        :description="syncWarning"
      />
      <NoticeBar
        v-if="unresolved && !busy"
        title="上次采购提交结果待核实"
        :description="unresolvedDescription"
      />
      <div class="catalog-shared-remark">
        <label for="catalog-shared-remark">批次备注</label>
        <el-input
          id="catalog-shared-remark"
          :model-value="sharedRemark"
          :disabled="busy && !reading"
          :maxlength="500"
          placeholder="选填，无需手填姓名"
          @update:model-value="changeSharedRemark"
        />
      </div>
      <p v-if="unresolved && sharedRemark" class="catalog-plan-note">当前批次备注用于下次提交，已提交记录的备注保持不变。</p>
      <p v-if="error" class="catalog-plan-error" role="alert">{{ error }}</p>
      <div
        v-if="readTotal && (reading || (!busy && submissionStage === null))"
        class="catalog-read-summary"
        role="status"
      >
        <span>{{ readSummary }}</span>
        <el-button v-if="reading" text @click="cancelReading">停止读取</el-button>
      </div>
      <section
        v-if="submissionStage !== null"
        class="catalog-submit-status"
        :aria-busy="busy && !reading"
        aria-label="采购提交进度"
      >
        <div class="catalog-submit-heading">
          <strong>{{
            submissionState === "done" && submissionStage === 3
              ? "采购计划已创建"
              : "采购提交进度"
          }}</strong>
          <span>已用 {{ elapsedSeconds }} 秒</span>
        </div>
        <StepList :steps="submissionSteps" />
        <p role="status" aria-live="polite">{{ submissionDescription }}</p>
      </section>
      <p v-else-if="progress && !reading" role="status">{{ progress }}</p>
      <div class="catalog-plan-table-wrap">
        <el-table
          :data="entries"
          :row-key="identityKey"
          class="studio-table"
          aria-label="新品采购核对列表"
        >
          <el-table-column width="56" fixed="left"
            ><template #default="{ row: entry }"
              ><el-button
                text
                class="catalog-plan-remove"
                :disabled="!editable(entry)"
                :aria-label="`删除 ${entry.row.local_sku}`"
                @click="remove(entry)"
                >删除</el-button
              ></template
            ></el-table-column
          >
          <el-table-column label="SKU / 商品" min-width="240"
            ><template #default="{ row: entry }">
              <div class="catalog-plan-product">
                <img
                  v-if="entry.row.image_url"
                  :src="localProductImage(entry.row.image_url || '', true)"
                  alt=""
                  referrerpolicy="no-referrer"
                />
                <span v-else class="catalog-plan-image-fallback">无图</span>
                <div>
                  <strong
                    :title="`${entry.row.local_sku} · 商品ID ${entry.row.product_id}`"
                    >{{ entry.row.local_sku }}</strong
                  ><span :title="entry.row.product_name">{{
                    entry.row.product_name || "品名未提供"
                  }}</span>
                </div>
              </div>
            </template></el-table-column
          >
          <el-table-column label="采购员" min-width="120">
            <template #default="{ row: entry }">{{
              (entry.options ? entry.options.purchaser : entry.row.purchaser) || "未设置"
            }}</template>
          </el-table-column>
          <el-table-column label="采购店铺（选填）" width="180"
            ><template #default="{ row: entry }">
              <div class="catalog-plan-shop">
                <el-select
                  v-if="
                    !entry.action ||
                    (entry.action.status === 'prepared' && !entry.submitted)
                  "
                  :model-value="entry.planSid"
                  :disabled="!editable(entry) || !entry.options"
                  filterable
                  clearable
                  placeholder="选填，可不指定店铺"
                  :aria-label="`${entry.row.local_sku} 采购店铺`"
                  @update:model-value="changeShop(entry, $event)"
                >
                  <el-option
                    v-for="shop in entry.options?.shops"
                    :key="shop.sid"
                    :value="shop.sid"
                    :label="shop.name"
                /></el-select>
                <span
                  v-else
                  class="catalog-plan-shop-name"
                  :title="
                    entry.options?.shops.find(
                      shop => shop.sid === entry.planSid
                    )?.name || (entry.planSid ? `SID ${entry.planSid}` : '未指定店铺')
                  "
                >
                  {{
                    entry.options?.shops.find(
                      shop => shop.sid === entry.planSid
                    )?.name || (entry.planSid ? `SID ${entry.planSid}` : '未指定店铺')
                  }}
                </span>
              </div>
            </template></el-table-column
          >
          <el-table-column label="收货仓库" width="180"
            ><template #default="{ row: entry }">
              <el-select
                v-if="editable(entry)"
                :model-value="entry.wid"
                clearable
                filterable
                placeholder="请选择收货仓库"
                :aria-label="`${entry.row.local_sku} 收货仓库`"
                @update:model-value="update(entry, 'wid', $event || undefined)"
              >
                <el-option
                  v-for="warehouse in entry.options?.warehouses"
                  :key="warehouse.wid"
                  :value="warehouse.wid"
                  :label="warehouse.name" /></el-select
              ><span
                v-else
                class="catalog-plan-value"
                :title="warehouseLabel(entry)"
                >{{ warehouseLabel(entry) }}</span
              >
            </template></el-table-column
          >
          <!-- Refresh Element Plus' mount-only input aria-disabled when the lock changes. -->
          <el-table-column label="采购量（件）" width="140"
            ><template #default="{ row: entry }"
              ><el-input-number
                :key="editable(entry) ? 'editable' : 'locked'"
                :model-value="entry.quantity"
                :min="1"
                :max="1000000"
                :precision="0"
                controls-position="right"
                :disabled="!editable(entry)"
                :aria-label="`${entry.row.local_sku} 采购量`"
                @update:model-value="
                  update(entry, 'quantity', $event)
                " /></template
          ></el-table-column>
          <el-table-column label="期望到货时间" width="160"
            ><template #default="{ row: entry }"
              ><el-date-picker
                :model-value="entry.expectDate"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="选填"
                :disabled="!editable(entry)"
                :aria-label="`${entry.row.local_sku} 到货时间`"
                @update:model-value="
                  update(entry, 'expectDate', $event || '')
                " /></template
          ></el-table-column>
          <el-table-column label="产品备注" min-width="180"
            ><template #default="{ row: entry }"
              ><el-input
                :model-value="entry.remark"
                :maxlength="500"
                :disabled="!remarkEditable(entry)"
                placeholder="选填产品说明"
                :aria-label="`${entry.row.local_sku} 产品备注`"
                @update:model-value="
                  update(entry, 'remark', $event)
                " /></template
          ></el-table-column>
          <el-table-column label="采购计划信息" min-width="235"
            ><template #default="{ row: entry }">
              <div class="catalog-plan-information">
                <span
                  v-if="entry.error"
                  class="catalog-plan-value catalog-plan-error"
                  :title="entry.error"
                  role="alert"
                  >{{ entry.error }}</span
                >
                <span
                  v-else-if="entry.check || entry.action"
                  class="catalog-plan-state"
                  >{{ statusLabel(entry) }}</span
                >
                <el-popover
                  v-if="!entry.error && (entry.check || entry.action)"
                  trigger="click"
                  placement="top-start"
                  :width="440"
                  :popper-style="{ maxWidth: 'calc(100vw - 32px)' }"
                >
                  <template #reference>
                    <el-button
                      text
                      class="catalog-plan-record-link"
                      :title="purchaseSummary(entry)"
                      :aria-label="`${entry.row.local_sku} 采购计划信息：${purchaseSummary(entry)}`"
                      >{{ purchaseSummary(entry) }}</el-button
                    >
                  </template>
                  <div class="catalog-purchase-details">
                    <p v-if="entry.action">操作 {{ entry.action.id }}</p>
                    <p v-if="entry.action?.result.ppg_sn">
                      采购批次 {{ entry.action.result.ppg_sn }}
                    </p>
                    <p v-if="entry.check">
                      {{ entry.check.first_purchase_label }}
                    </p>
                    <p v-if="entry.check?.hidden_history_exists">
                      另有权限外采购历史
                    </p>
                    <div
                      v-for="(purchase, index) in entry.check?.purchases || []"
                      :key="`${purchase.plan_sn}:${index}`"
                      class="catalog-purchase-record"
                    >
                      <span
                        >采购计划 {{ purchase.plan_sn || "编号未取得" }} ·
                        {{ purchase.status_text }} ·
                        {{ quantityLabel(purchase.quantity) }}</span
                      >
                      <span>创建 {{ displayTime(purchase.created_at) }}</span>
                      <template
                        v-for="order in purchase.orders"
                        :key="order.order_sn"
                      >
                        <span
                          >采购单 {{ order.order_sn }} ·
                          {{ order.status_text }} ·
                          {{ quantityLabel(order.quantity) }}</span
                        >
                        <span>下单 {{ displayTime(order.order_time) }}</span>
                      </template>
                    </div>
                  </div>
                </el-popover>
                <span v-else-if="!entry.error" class="catalog-plan-value">{{
                  purchaseSummary(entry)
                }}</span>
                <el-button
                  v-if="entry.skip && entry.check?.status === 'existing'"
                  text
                  class="catalog-plan-additional"
                  :disabled="!editable(entry)"
                  @click="allowAdditional(entry)"
                  >仍需追加</el-button
                >
              </div>
            </template></el-table-column
          >
          <template #empty
            ><EmptyState
              size="compact"
              title="本批没有商品"
          /></template>
        </el-table>
      </div>
    </div>
    <template #footer
      ><div class="catalog-plan-footer">
        <span class="catalog-footer-summary"
          >本次 {{ summary.count }} 个SKU ·
          {{ summary.unfilled ? "采购量待填写" : `采购 ${summary.quantity} 件`
          }}<template v-if="summary.skipped">
            · 跳过 {{ summary.skipped }} 个SKU</template
          ></span
        >
        <span
          v-if="busy && !reading && submissionStage !== null"
          class="catalog-footer-progress"
          role="status"
        >
          第 {{ submissionStage + 1 }}/4 步 ·
          {{ submissionStages[submissionStage].title }} · 已用
          {{ elapsedSeconds }} 秒
        </span>
        <div>
          <el-button
            class="studio-ghost"
            :disabled="busy"
            @click="requestClose"
            >关闭</el-button
          >
          <el-button
            v-if="needsRefresh && !busy"
            class="studio-ghost"
            :disabled="busy"
            @click="refreshResults"
            >{{ refreshLabel }}</el-button
          >
          <el-button
            v-if="ready"
            class="studio-primary"
            :loading="busy && !reading"
            :disabled="busy"
            @click="submit"
            >{{
              busy && !reading
                ? "正在处理采购批次…"
                : `创建一个采购批次（${prepared.length}个商品）`
            }}</el-button
          >
          <el-button
            v-else
            class="studio-primary"
            :loading="busy && !reading"
            :disabled="
              busy ||
              unresolved ||
              !entries.length ||
              entries.every(entry => entry.action?.status === 'success')
            "
            @click="createPlans"
            >{{
              busy && !reading
                ? "正在处理采购批次…"
                : `创建采购计划（${drafts.length}）`
            }}</el-button
          >
        </div>
      </div></template
    >
  </PurchasePlanShell>
</template>

<style scoped>
.catalog-bulk-destination {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.catalog-bulk-destination .el-select {
  flex: 1 1 200px;
  max-width: 320px;
}
.catalog-plan {
  display: grid;
  gap: 12px;
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-body);
}
.catalog-plan-summary,
.catalog-read-summary,
.catalog-plan-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
}
.catalog-plan-note {
  margin: 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.catalog-footer-summary {
  flex: 1 1 200px;
}
.catalog-footer-progress {
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.catalog-submit-status {
  display: grid;
  gap: 12px;
  padding: 12px 0;
  border-block: 1px solid var(--line);
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.catalog-submit-heading {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
}
.catalog-submit-heading strong {
  color: var(--ink-strong);
}
.catalog-submit-status p {
  margin: 0;
  overflow-wrap: anywhere;
}
.catalog-submit-status :deep(.portal-steps) {
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
.catalog-submit-status :deep(.pstep) {
  padding-bottom: 0;
}
.catalog-submit-status :deep(.pstep::before),
.catalog-submit-status :deep(.pstep::after) {
  display: none;
}
@media (width <= 760px) {
  .catalog-submit-status :deep(.portal-steps) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.catalog-shared-remark {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.catalog-shared-remark label {
  font-weight: 600;
  color: var(--ink-strong);
}
.catalog-shared-remark .el-input {
  flex: 1 1 240px;
}
.catalog-plan-error {
  margin: 4px 0;
  color: var(--danger-ink);
  font-size: var(--text-base);
  overflow-wrap: anywhere;
}
.catalog-plan-table-wrap {
  min-width: 0;
  overflow-x: auto;
}
.catalog-plan-table-wrap :deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
.catalog-plan-table-wrap :deep(.el-input-number),
.catalog-plan-table-wrap :deep(.el-date-editor),
.catalog-plan-table-wrap :deep(.el-select) {
  width: 100%;
}
.catalog-plan-table-wrap :deep(th.el-table__cell),
.catalog-plan-table-wrap :deep(td.el-table__cell),
.catalog-plan :deep(.el-input__inner),
.catalog-plan :deep(.el-select__selected-item) {
  font-size: var(--text-md);
}
.catalog-plan-table-wrap :deep(.el-table__cell) {
  padding: 8px 0;
}
.catalog-plan-product {
  display: flex;
  align-items: center;
  gap: 8px;
}
.catalog-plan-product img,
.catalog-plan-image-fallback {
  flex: 0 0 36px;
  width: 36px;
  height: 36px;
  object-fit: contain;
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
}
.catalog-plan-image-fallback {
  display: grid;
  place-items: center;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.catalog-plan-product > div {
  display: grid;
  gap: 2px;
  min-width: 0;
  line-height: 1.25;
}
.catalog-plan-product strong,
.catalog-plan-product > div > span,
.catalog-plan-shop-name,
.catalog-plan-value {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.catalog-plan-product strong {
  font-size: var(--text-md);
}
.catalog-plan-product > div > span {
  font-size: var(--text-base);
}
.catalog-plan-shop,
.catalog-plan-information {
  display: flex;
  gap: 8px;
  align-items: center;
  min-width: 0;
}
.catalog-plan-shop .el-select,
.catalog-plan-record-link,
.catalog-plan-information > .catalog-plan-value {
  flex: 1;
  min-width: 0;
}
.catalog-plan-information .catalog-plan-error {
  margin: 0;
}
.catalog-plan-state {
  flex: none;
  color: var(--ink-body);
  font-size: var(--text-base);
  white-space: nowrap;
}
.catalog-plan-remove,
.catalog-plan-record-link,
.catalog-plan-additional {
  padding: 0;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.catalog-plan-remove:not(:disabled):hover {
  color: var(--danger-ink);
  background: var(--danger-bg);
}
.catalog-plan-record-link {
  justify-content: flex-start;
  overflow: hidden;
}
.catalog-plan-record-link :deep(span) {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.catalog-plan-record-link:hover:not(:disabled),
.catalog-plan-additional:hover:not(:disabled) {
  color: var(--ink-strong);
  background: var(--surface-sunken);
}
.catalog-purchase-details {
  max-height: 320px;
  overflow-y: auto;
  color: var(--ink-body);
  font-size: var(--text-base);
  overflow-wrap: anywhere;
}
.catalog-purchase-details p {
  margin: 0 0 6px;
}
.catalog-purchase-record {
  display: grid;
  gap: 4px;
  padding: 6px 0;
  border-top: 1px solid var(--line);
}
.catalog-plan-footer > div {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.catalog-plan-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}
</style>
