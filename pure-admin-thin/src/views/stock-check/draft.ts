import localforage from "localforage";
import type {
  StockBreakdown,
  StockItem,
  StockResult,
  StockWeight
} from "@/api/stock-check";
import type { PlannerFilters, SortField } from "./planner";
import { safeExceptionUrl } from "./exceptions";
import { safeProductImageUrl } from "./images";

export type DraftMode = "plan" | "paste" | "store";

/** The latest completed result and its editable plan, scoped to one portal account. */
export interface StockDraft {
  version: 1;
  savedAt: number;
  mode: DraftMode;
  resultMode: DraftMode;
  storeIds: number[];
  shipper: string;
  warehouseIds: number[];
  includePurchasePlans: boolean;
  pasted: string;
  result: StockResult | null;
  planned: Record<string, number | null>;
  selectedSkus: string[];
  excludedSkus: string[];
  weights: Record<string, StockWeight>;
  volumeDivisor: number | null;
  resultView: "inventory" | "freight" | "all";
  filters: PlannerFilters;
  sort: {
    field: SortField | "";
    order: "ascending" | "descending" | null;
  };
  resultPage: number;
  exportStoreId: number | null;
  resultStoreIds: number[];
  openKeys: string[];
  collapsedPartSkus?: string[];
  weightAttempts: string[];
}

const unsafeKeys = new Set(["__proto__", "constructor", "prototype"]);
const sortFields = new Set([
  "sku",
  "available",
  "available_signed",
  "signed_quantity",
  "transit",
  "purchase_plan_quantity",
  "planned",
  "weight_g",
  "length_cm",
  "width_cm",
  "height_cm",
  "volume_weight_kg",
  "chargeable_weight_kg"
]);
const isRecord = (value: unknown): value is Record<string, any> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const isFiniteNumber = (value: unknown): value is number =>
  typeof value === "number" && Number.isFinite(value);
const isMode = (value: unknown): value is DraftMode =>
  value === "plan" || value === "paste" || value === "store";
const ids = (value: unknown): number[] =>
  Array.isArray(value)
    ? [...new Set(value.filter(id => Number.isInteger(id) && id > 0))]
    : [];
const strings = (value: unknown): string[] =>
  Array.isArray(value)
    ? [...new Set(value.filter(entry => typeof entry === "string"))]
    : [];
const measurement = (value: unknown): number | null =>
  isFiniteNumber(value) && value > 0 ? value : null;

interface ResultContext {
  result: StockResult | null;
  skus: Set<string>;
  rowKeys: Set<string>;
  partParents: Set<string>;
  planned: StockDraft["planned"];
}

function resultContext(result: StockResult | null): ResultContext {
  const skus = new Set<string>(result?.items.map(item => item.sku) ?? []);
  const rowKeys = new Set<string>(skus);
  const partParents = new Set<string>();
  const planned: StockDraft["planned"] = Object.create(null);
  for (const item of result?.items ?? []) {
    planned[item.sku] = item.planned;
    if (item.parts.length) partParents.add(item.sku);
    for (const part of item.parts) rowKeys.add(`${item.sku}/${part.sku}`);
  }
  return { result, skus, rowKeys, partParents, planned };
}

function validBreakdown(value: unknown): value is StockBreakdown | null {
  if (value == null) return true;
  if (!isRecord(value)) return false;
  if (
    !["signed", "shipping", "not_shipped", "unknown", "other", "planned"].every(
      field => isFiniteNumber(value[field])
    ) ||
    typeof value.signed_at !== "string"
  )
    return false;
  if (value.shipments === undefined) return true;
  return (
    Array.isArray(value.shipments) &&
    value.shipments.every(
      shipment =>
        isRecord(shipment) &&
        Array.isArray(shipment.events) &&
        shipment.events.every(
          event =>
            isRecord(event) &&
            typeof event.time === "string" &&
            typeof event.desc === "string"
        )
    )
  );
}

function validPurchasePlanFields(value: Record<string, any>): boolean {
  if (
    value.purchase_plan_quantity === undefined &&
    value.purchase_plan_status === undefined &&
    value.purchase_plan_note === undefined
  )
    return true;
  return (
    ["ready", "review", "unavailable"].includes(value.purchase_plan_status) &&
    typeof value.purchase_plan_note === "string" &&
    (value.purchase_plan_status === "ready"
      ? isFiniteNumber(value.purchase_plan_quantity) &&
        value.purchase_plan_quantity >= 0
      : value.purchase_plan_quantity === null)
  );
}

function validPurchasePlans(value: unknown): boolean {
  return (
    value === undefined ||
    (isRecord(value) &&
      typeof value.enabled === "boolean" &&
      ["ready", "stale", "unavailable"].includes(value.status) &&
      (value.synced_at === null || typeof value.synced_at === "string"))
  );
}

function normalizeProcessingReservation(stock: Record<string, any>): void {
  const value = stock.processing_reservation;
  if (value === undefined) return;
  const valid =
    isRecord(value) &&
    ["ready", "review", "unavailable"].includes(value.status) &&
    ["checked_at", "note"].every(key => typeof value[key] === "string") &&
    ["quantity", "reference_quantity"].every(
      key =>
        value[key] === null || (isFiniteNumber(value[key]) && value[key] >= 0)
    ) &&
    (value.affected_parts === undefined ||
      (Array.isArray(value.affected_parts) &&
        value.affected_parts.every(part => typeof part === "string"))) &&
    Array.isArray(value.details) &&
    value.details.every(
      detail =>
        isRecord(detail) &&
        ["ptp_sn", "combo_sku", "warehouse", "source"].every(
          key => typeof detail[key] === "string"
        ) &&
        Array.isArray(detail.purchase_orders) &&
        detail.purchase_orders.every(po => typeof po === "string") &&
        isFiniteNumber(detail.quantity) &&
        detail.quantity >= 0 &&
        typeof detail.verified === "boolean"
    );
  if (!valid)
    stock.processing_reservation = {
      status: "unavailable",
      quantity: null,
      reference_quantity: null,
      checked_at: "",
      note: "保存的加工预留明细不完整，请重新查询后核对。",
      details: []
    };
}

/** Discard a corrupt optional breakdown as a whole; never lose the editable plan. */
function normalizeInventorySources(stock: Record<string, any>): void {
  const sources = stock.inventory_sources;
  if (
    sources !== undefined &&
    (!Array.isArray(sources) ||
      sources.some(
        source =>
          !isRecord(source) ||
          typeof source.seller_id !== "string" ||
          !source.seller_id.trim() ||
          typeof source.store !== "string" ||
          !source.store.trim() ||
          !isFiniteNumber(source.available) ||
          !isFiniteNumber(source.transit)
      ) ||
      new Set(sources.map(source => source.seller_id)).size !== sources.length)
  )
    delete stock.inventory_sources;
  for (const field of ["components_available", "components_transit"])
    if (stock[field] !== undefined && !isFiniteNumber(stock[field]))
      delete stock[field];
}

function normalizeComboSupply(stock: Record<string, any>): void {
  if (!stock.combo) return;
  const value = stock.combo_supply;
  const quantities = [
    "pending_quantity",
    "ready_quantity",
    "processing_quantity",
    "incomplete_quantity"
  ];
  const validQuantity = (number: unknown) =>
    isFiniteNumber(number) && Number.isSafeInteger(number) && number >= 0;
  if (
    isRecord(value) &&
    ["ready", "review"].includes(value.status) &&
    typeof value.note === "string" &&
    typeof value.checked_at === "string" &&
    validQuantity(value.finished_quantity) &&
    quantities.every(key => value[key] === null || validQuantity(value[key])) &&
    ["available_signed", "signed_quantity"].every(
      key => value[key] === null || validQuantity(value[key])
    ) &&
    (value.status !== "ready" ||
      (quantities.every(key => validQuantity(value[key])) &&
        value.pending_quantity ===
          value.ready_quantity +
            value.processing_quantity +
            value.incomplete_quantity)) &&
    Array.isArray(value.plans) &&
    value.plans.every(
      plan =>
        isRecord(plan) &&
        ["ptp_sn", "purchase_plan_sn", "warehouse"].every(
          key => typeof plan[key] === "string"
        ) &&
        quantities.every(key => validQuantity(plan[key])) &&
        Array.isArray(plan.notes) &&
        plan.notes.every(note => typeof note === "string")
    )
  )
    return;
  stock.combo_supply = {
    status: "review",
    checked_at: "",
    finished_quantity: null,
    pending_quantity: null,
    ready_quantity: null,
    processing_quantity: null,
    incomplete_quantity: null,
    available_signed: null,
    signed_quantity: null,
    plans: [],
    note: "保存的组合结果未核验采购/加工归属，请重新查询；人工计划数量保留。"
  };
  stock.available_signed = null;
  stock.signed_quantity = null;
}

function normalizeStockLock(stock: Record<string, any>): void {
  const validNumber = (value: unknown) =>
    typeof value === "number" && Number.isFinite(value) && value >= 0;
  if (
    !("parts" in stock) &&
    stock.locked !== undefined &&
    !validNumber(stock.locked)
  )
    delete stock.locked;
  const value = stock.stock_lock;
  if (value === undefined) return;
  if (
    isRecord(value) &&
    ["ready", "review", "unavailable"].includes(value.status) &&
    typeof value.checked_at === "string" &&
    typeof value.note === "string" &&
    Array.isArray(value.details) &&
    value.details.length <= 600 &&
    value.details.every(
      row =>
        isRecord(row) &&
        ["shipment_sn", "store", "status_name", "warehouse", "source"].every(
          key => typeof row[key] === "string"
        ) &&
        [-1, 0].includes(row.status) &&
        (row.quantity === null || validNumber(row.quantity))
    )
  )
    return;
  stock.stock_lock = {
    status: "review",
    checked_at: "",
    details: [],
    note: "保存的发货单明细不完整，请重新查询；锁定数量和人工计划保留。"
  };
}

function validItem(value: unknown): value is StockItem {
  if (!isRecord(value)) return false;
  return (
    typeof value.sku === "string" &&
    !!value.sku &&
    !unsafeKeys.has(value.sku) &&
    typeof value.wid === "string" &&
    typeof value.warehouse === "string" &&
    ["available", "locked", "transit"].every(field =>
      isFiniteNumber(value[field])
    ) &&
    ["known", "combo", "uneven", "short"].every(
      field => typeof value[field] === "boolean"
    ) &&
    (value.planned === null || isFiniteNumber(value.planned)) &&
    (value.name === undefined || typeof value.name === "string") &&
    validExceptions(value.exceptions) &&
    validPurchasePlanFields(value) &&
    validExceptions(value.parts_exceptions) &&
    (value.parts_has_exceptions === undefined ||
      typeof value.parts_has_exceptions === "boolean") &&
    (value.stores === undefined ||
      (Array.isArray(value.stores) &&
        value.stores.every(store => typeof store === "string"))) &&
    (value.mappings === undefined ||
      (Array.isArray(value.mappings) &&
        value.mappings.every(
          mapping =>
            isRecord(mapping) &&
            ["store", "msku", "fnsku"].every(
              field => typeof mapping[field] === "string"
            )
        ))) &&
    validBreakdown(value.breakdown) &&
    Array.isArray(value.parts) &&
    value.parts.every(
      part =>
        isRecord(part) &&
        typeof part.sku === "string" &&
        typeof part.known === "boolean" &&
        ["per_set", "available", "transit"].every(field =>
          isFiniteNumber(part[field])
        ) &&
        validExceptions(part.exceptions) &&
        validPurchasePlanFields(part) &&
        validBreakdown(part.breakdown)
    )
  );
}

function validExceptions(value: unknown): boolean {
  return (
    value === undefined ||
    (Array.isArray(value) &&
      value.every(
        record =>
          isRecord(record) &&
          (record.source_id === undefined ||
            [1, 2].includes(record.source_id)) &&
          (record.source_name === undefined ||
            typeof record.source_name === "string") &&
          Number.isInteger(record.source_row) &&
          record.source_row >= 1 &&
          [
            "sku",
            "combo_sku",
            "purchase_order",
            "handling_result",
            "handling_date",
            "replenishment",
            "detail",
            "quantity_range"
          ].every(field => typeof record[field] === "string") &&
          ["matched", "needs_review"].includes(record.kind) &&
          ["row", "merged"].includes(record.quantity_scope) &&
          ["present", "missing", "invalid"].includes(record.quantity_status) &&
          (record.bad_quantity === null ||
            (Number.isInteger(record.bad_quantity) &&
              record.bad_quantity >= 0)) &&
          (record.merged_bad_quantity === null ||
            (Number.isInteger(record.merged_bad_quantity) &&
              record.merged_bad_quantity >= 0)) &&
          (record.quantity_scope !== "merged" ||
            record.bad_quantity === null) &&
          !!safeExceptionUrl(
            record.source_url,
            record.source_row,
            record.source_id
          )
      ))
  );
}

function validExceptionSync(value: unknown): boolean {
  return (
    value === undefined ||
    (isRecord(value) &&
      ["ready", "stale", "never", "unavailable"].includes(value.status) &&
      (value.synced_at == null || typeof value.synced_at === "string") &&
      (value.revision === undefined ||
        (Number.isInteger(value.revision) && value.revision >= 0)) &&
      (value.sources === undefined ||
        (Array.isArray(value.sources) &&
          new Set(value.sources.map(source => source?.source_id)).size ===
            value.sources.length &&
          value.sources.every(
            source =>
              isRecord(source) &&
              [1, 2].includes(source.source_id) &&
              typeof source.source_name === "string" &&
              validExceptionSync({
                status: source.status,
                synced_at: source.synced_at,
                revision: source.revision
              })
          ))))
  );
}

/** Reject incompatible/corrupt results; normalize optional editor state without altering stock. */
function normalizeSnapshot(
  raw: unknown,
  prepared?: ResultContext
): StockDraft | null {
  let value: Record<string, any>;
  try {
    // JSON also unwraps Vue proxies, avoids DataCloneError and excludes non-snapshot fields.
    value = JSON.parse(
      JSON.stringify(
        prepared && isRecord(raw) ? { ...raw, result: null } : raw
      ),
      (key, entry) => (unsafeKeys.has(key) ? undefined : entry)
    );
  } catch {
    return null;
  }
  if (
    !isRecord(value) ||
    value.version !== 1 ||
    !isFiniteNumber(value.savedAt) ||
    value.savedAt <= 0 ||
    !isMode(value.mode) ||
    !isMode(value.resultMode)
  )
    return null;
  const result = prepared ? prepared.result : value.result;
  if (
    !prepared &&
    result !== null &&
    (!isRecord(result) ||
      typeof result.store !== "string" ||
      typeof result.store_matched !== "boolean" ||
      typeof result.note !== "string" ||
      !Array.isArray(result.items) ||
      !result.items.every(validItem) ||
      !validExceptionSync(result.exception_sync) ||
      !validPurchasePlans(result.purchase_plans) ||
      (result.queried_at !== undefined &&
        typeof result.queried_at !== "string") ||
      (result.file_b64 !== undefined && typeof result.file_b64 !== "string") ||
      (result.stores !== undefined &&
        (!Array.isArray(result.stores) ||
          !result.stores.every(store => typeof store === "string"))))
  )
    return null;

  if (!prepared && result) {
    const coverage = result.processing_reservations;
    if (
      coverage !== undefined &&
      (!isRecord(coverage) ||
        !["ready", "review", "unavailable"].includes(coverage.status) ||
        typeof coverage.checked_at !== "string" ||
        typeof coverage.note !== "string")
    )
      result.processing_reservations = {
        status: "unavailable",
        checked_at: "",
        note: "保存的加工预留核验不完整，请重新查询。"
      };
    for (const item of result.items) {
      normalizeComboSupply(item);
      normalizeInventorySources(item);
      normalizeProcessingReservation(item);
      normalizeStockLock(item);
      for (const part of item.parts) {
        normalizeInventorySources(part);
        normalizeProcessingReservation(part);
        normalizeStockLock(part);
      }
      const image = safeProductImageUrl(item.image_url);
      if (image) item.image_url = image;
      else delete item.image_url;
    }
  }
  const context = prepared ?? resultContext(result);
  const { skus, rowKeys, partParents } = context;
  const chosen = (entries: unknown) =>
    strings(entries).filter(sku => skus.has(sku));
  const planned: StockDraft["planned"] = Object.assign(
    Object.create(null),
    context.planned
  );
  for (const [sku, amount] of Object.entries(
    isRecord(value.planned) ? value.planned : {}
  )) {
    if (
      skus.has(sku) &&
      (amount === null ||
        (Number.isInteger(amount) &&
          Number(amount) >= 0 &&
          Number(amount) <= 10_000_000))
    )
      planned[sku] = amount as number | null;
  }
  const weights: StockDraft["weights"] = Object.create(null);
  for (const [sku, entry] of Object.entries(
    isRecord(value.weights) ? value.weights : {}
  )) {
    if (
      !skus.has(sku) ||
      !isRecord(entry) ||
      !["ok", "missing", "error"].includes(entry.status)
    )
      continue;
    weights[sku] = {
      sku,
      status: entry.status,
      weight_g: measurement(entry.weight_g),
      length_cm: measurement(entry.length_cm),
      width_cm: measurement(entry.width_cm),
      height_cm: measurement(entry.height_cm)
    };
  }
  const filters = isRecord(value.filters) ? value.filters : {};
  const sort = isRecord(value.sort) ? value.sort : {};
  const excludedSkus = chosen(value.excludedSkus);
  const excluded = new Set(excludedSkus);
  return {
    version: 1,
    savedAt: value.savedAt,
    mode: value.mode,
    resultMode: value.resultMode,
    storeIds: ids(value.storeIds),
    shipper: typeof value.shipper === "string" ? value.shipper : "",
    warehouseIds: ids(value.warehouseIds),
    includePurchasePlans: value.includePurchasePlans === true,
    pasted: typeof value.pasted === "string" ? value.pasted : "",
    result: result as StockResult | null,
    planned,
    selectedSkus: chosen(value.selectedSkus).filter(sku => !excluded.has(sku)),
    excludedSkus,
    weights,
    volumeDivisor:
      Number.isInteger(value.volumeDivisor) && value.volumeDivisor > 0
        ? value.volumeDivisor
        : null,
    resultView: ["inventory", "freight", "all"].includes(value.resultView)
      ? value.resultView
      : "inventory",
    filters: {
      keyword: typeof filters.keyword === "string" ? filters.keyword : "",
      store: typeof filters.store === "string" ? filters.store : "",
      productType: ["all", "normal", "combo"].includes(filters.productType)
        ? filters.productType
        : "all",
      quantity: [
        "all",
        "available",
        "planned",
        "purchase_planned",
        "purchase_review"
      ].includes(filters.quantity)
        ? filters.quantity
        : "all",
      excludedOnly: filters.excludedOnly === true
    },
    sort: {
      field: sortFields.has(sort.field) ? sort.field : "",
      order: ["ascending", "descending"].includes(sort.order)
        ? sort.order
        : null
    },
    resultPage:
      Number.isInteger(value.resultPage) && value.resultPage > 0
        ? Math.min(value.resultPage, Math.max(1, Math.ceil(skus.size / 50)))
        : 1,
    exportStoreId:
      Number.isInteger(value.exportStoreId) && value.exportStoreId > 0
        ? value.exportStoreId
        : null,
    resultStoreIds: ids(value.resultStoreIds),
    openKeys: strings(value.openKeys).filter(key => rowKeys.has(key)),
    ...(Array.isArray(value.collapsedPartSkus)
      ? {
          collapsedPartSkus: strings(value.collapsedPartSkus).filter(sku =>
            partParents.has(sku)
          )
        }
      : {}),
    weightAttempts: chosen(value.weightAttempts)
  };
}

export function normalizeDraft(raw: unknown): StockDraft | null {
  return normalizeSnapshot(raw);
}

interface StoredDraft {
  version: 2;
  resultKey: string | null;
  editor: Omit<StockDraft, "result">;
}

interface StoredResult {
  version: 1;
  result: StockResult;
}

export interface DraftStorage {
  getItem(key: string): Promise<unknown>;
  setItem(key: string, value: StoredDraft | StoredResult): Promise<unknown>;
  removeItem(key: string): Promise<void>;
}

/** Serialize per-account writes/removals, including after a failed write. */
export function createDraftStore(storage: DraftStorage) {
  const queues = new Map<string, Promise<unknown>>();
  const prepared = new Map<
    string,
    {
      source: StockResult | null;
      context: ResultContext;
      resultKey: string | null;
    }
  >();
  function keyFor(username: string) {
    if (typeof username !== "string" || !username.trim())
      throw new Error("库存草稿缺少登录账号");
    return `user:${encodeURIComponent(username)}`;
  }
  function resultKeyFor(key: string, head: unknown): string | null {
    if (!isRecord(head) || head.version !== 2) return null;
    const resultKey = head.resultKey;
    const prefix = `${key}:result:`;
    return typeof resultKey === "string" &&
      resultKey.startsWith(prefix) &&
      /^[a-f\d-]{36}$/i.test(resultKey.slice(prefix.length))
      ? resultKey
      : null;
  }
  const browserLocks =
    typeof navigator !== "undefined" ? navigator.locks : undefined;
  function enqueue<T>(key: string, task: () => Promise<T>): Promise<T> {
    const pending = (queues.get(key) ?? Promise.resolve())
      .catch(() => undefined)
      .then(async () =>
        browserLocks
          ? await browserLocks.request(`stock-check:${key}`, task)
          : await task()
      );
    queues.set(key, pending);
    void pending.then(
      () => {
        if (queues.get(key) === pending) queues.delete(key);
      },
      () => {
        if (queues.get(key) === pending) queues.delete(key);
      }
    );
    return pending;
  }
  return {
    readDraft(username: string): Promise<StockDraft | null> {
      const key = keyFor(username);
      return enqueue(key, async () => {
        const head = await storage.getItem(key);
        let draft: StockDraft | null;
        let resultKey: string | null = null;
        if (isRecord(head) && head.version === 2) {
          resultKey = resultKeyFor(key, head);
          if (head.resultKey !== null && !resultKey) return null;
          const stored = resultKey ? await storage.getItem(resultKey) : null;
          if (
            resultKey &&
            (!isRecord(stored) || stored.version !== 1 || !stored.result)
          )
            return null;
          draft = normalizeDraft({
            ...(isRecord(head.editor) ? head.editor : {}),
            result: isRecord(stored) ? stored.result : null
          });
        } else draft = normalizeDraft(head);
        if (draft)
          prepared.set(key, {
            source: draft.result,
            context: resultContext(draft.result),
            resultKey
          });
        return draft;
      });
    },
    writeDraft(username: string, draft: StockDraft): Promise<void> {
      const key = keyFor(username);
      // Capture now, before an earlier write has finished; callers may keep editing.
      let cached = prepared.get(key);
      const snapshot = normalizeSnapshot(
        draft,
        cached?.source === draft.result ? cached.context : undefined
      );
      if (!snapshot) return Promise.reject(new Error("库存草稿内容无效"));
      if (!cached || cached.source !== draft.result) {
        cached = {
          source: draft.result,
          context: resultContext(snapshot.result),
          resultKey: snapshot.result
            ? `${key}:result:${crypto.randomUUID()}`
            : null
        };
        prepared.set(key, cached);
      } else if (snapshot.result && !cached.resultKey) {
        // A restored V1 draft is migrated on its next normal save.
        cached.resultKey = `${key}:result:${crypto.randomUUID()}`;
      }
      const resultKey = cached.resultKey;
      const { result, ...editor } = snapshot;
      return enqueue(key, async () => {
        const previous = await storage.getItem(key);
        const previousKey = resultKeyFor(key, previous);
        // Commit the reference only after the immutable result is durable.
        if (resultKey && previousKey !== resultKey)
          await storage.setItem(resultKey, { version: 1, result: result! });
        try {
          await storage.setItem(key, { version: 2, resultKey, editor });
        } catch (error) {
          // The old head still points at its complete result if the edit write fails.
          if (browserLocks && resultKey && previousKey !== resultKey)
            await storage.removeItem(resultKey).catch(() => undefined);
          throw error;
        }
        // Without cross-tab locks, retain old records rather than risk a dangling head.
        if (browserLocks && previousKey && previousKey !== resultKey)
          await storage.removeItem(previousKey).catch(() => undefined);
      });
    },
    removeDraft(username: string): Promise<void> {
      const key = keyFor(username);
      prepared.delete(key);
      return enqueue(key, async () => {
        const head = await storage.getItem(key);
        const resultKey = resultKeyFor(key, head);
        await storage.removeItem(key);
        if (browserLocks && resultKey) await storage.removeItem(resultKey);
      });
    }
  };
}

const storage = localforage.createInstance({
  name: "pure-admin",
  storeName: "stock_check_drafts",
  driver: localforage.INDEXEDDB
});

export const { readDraft, writeDraft, removeDraft } = createDraftStore(storage);
