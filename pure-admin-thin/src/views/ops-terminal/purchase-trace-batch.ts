import type { OpsProductRow } from "@/api/ops-terminal";
import type {
  PurchaseAction,
  PurchaseIdentity,
  PurchaseTraceBatchSource,
  PurchaseTrack,
  TraceResult
} from "@/api/purchase-actions";

export interface TraceBatchTarget extends PurchaseIdentity {
  local_sku: string;
}
const text = (value: unknown) =>
  typeof value === "string" ? value.trim() : "";
const normalized = (value: unknown) => text(value).toLocaleLowerCase("en-US");
const identityKey = (target: PurchaseIdentity) =>
  JSON.stringify([target.sid, target.asin, target.seller_sku].map(normalized));

export function freezeTraceTargets(
  rows: Array<Pick<OpsProductRow, "sid" | "asin" | "sku" | "localSku">>
): readonly TraceBatchTarget[] {
  if (!rows.length || rows.length > 1000)
    throw new Error("请选择1至1000个商品。");
  const targets = new Map<string, TraceBatchTarget>();
  for (const row of rows) {
    const target = {
      sid: text(row.sid),
      asin: text(row.asin),
      seller_sku: text(row.sku),
      local_sku: text(row.localSku)
    };
    if (!Object.values(target).every(Boolean))
      throw new Error(
        `${row.localSku || row.sku || "所选商品"}身份不完整，请刷新后重新勾选。`
      );
    const key = identityKey(target);
    if (
      targets.has(key) &&
      normalized(targets.get(key)!.local_sku) !== normalized(target.local_sku)
    )
      throw new Error("所选商品身份冲突，请刷新后重新勾选。");
    if (!targets.has(key)) targets.set(key, Object.freeze(target));
  }
  return Object.freeze([...targets.values()]);
}

export function traceTargetsMatch(
  expected: readonly TraceBatchTarget[],
  actual?: TraceBatchTarget[]
) {
  if (!Array.isArray(actual) || expected.length !== actual.length) return false;
  const indexed = new Map(
    expected.map(target => [identityKey(target), normalized(target.local_sku)])
  );
  return (
    new Set(actual.map(identityKey)).size === expected.length &&
    actual.every(
      target =>
        Object.values(target).every(Boolean) &&
        indexed.get(identityKey(target)) === normalized(target.local_sku)
    )
  );
}

export function traceOrderEligible(
  order: PurchaseTraceBatchSource["orders"][number]
) {
  return order.logistics.some(
    log =>
      Boolean(text(log.key)) &&
      (log.can_query ||
        ["signed", "warehouse_received"].includes(log.cached?.status || ""))
  );
}

export function assertTraceBatchAction(
  action: PurchaseAction,
  targets: readonly TraceBatchTarget[]
) {
  if (
    !action?.id ||
    action.kind !== "trace" ||
    action.payload.selected_batch !== true ||
    !traceTargetsMatch(targets, action.payload.targets) ||
    !Array.isArray(action.payload.tracks) ||
    action.payload.tracks.length > 20 ||
    !Array.isArray(action.payload.order_sns) ||
    action.payload.order_sns.length > 20
  )
    throw new Error("采购核查范围已变化，请重新读取原结果。");
}

// A persisted query failure is handled for this run, with receipt still unknown.
// Only absent results may be executed; failed parcels are never retried here.
const finished = new Set([
  "signed", "warehouse_received", "not_confirmed", "unavailable"
]);
function outcomeFinished(track: PurchaseTrack, outcome?: TraceResult) {
  return Boolean(
    outcome &&
      (finished.has(outcome.status) ||
        (outcome.status === "skipped" &&
          track.can_query === false &&
          !["running", "unknown"].includes(track.cached?.status || "")))
  );
}
export function traceActionComplete(action: PurchaseAction) {
  return (
    !["running", "unknown", "failed", "error"].includes(action.status) &&
    (action.payload.tracks || []).every((track, index) =>
      outcomeFinished(
        track,
        action.result[String(index)] as TraceResult | undefined
      )
    )
  );
}
export function traceActionUnresolved(action: PurchaseAction) {
  return (
    ["running", "unknown"].includes(action.status) ||
    Object.values(action.result).some(
      result =>
        result &&
        typeof result === "object" &&
        ["running", "unknown"].includes((result as TraceResult).status)
    )
  );
}
export function traceActionCanContinue(action: PurchaseAction) {
  return !["running", "unknown", "failed", "error"].includes(action.status) &&
    (action.payload.tracks || []).every((track, index) =>
      !(String(index) in action.result) ||
      outcomeFinished(track, action.result[String(index)] as TraceResult)
    );
}
export function traceBatchStorageKey(
  owner: string,
  targets: readonly TraceBatchTarget[]
) {
  return `purchase-trace-batch:${owner}:${JSON.stringify(targets.map(target => [identityKey(target), normalized(target.local_sku)]).sort())}`;
}

export function traceBatchErrorMessage(error: unknown) {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === "string"
    ? detail
    : error instanceof Error
      ? error.message
      : "核查已停止，请读取已保存结果。";
}

export async function runTraceBatches(options: {
  actions: PurchaseAction[];
  targets: readonly TraceBatchTarget[];
  active: () => boolean;
  execute: (id: string, index: number) => Promise<PurchaseAction>;
  read: (id: string) => Promise<PurchaseAction>;
  progress: (batch: number, track: number, stage: "query" | "reuse" | "refresh") => void;
  updated: (actions: PurchaseAction[]) => void;
  refresh: () => Promise<void>;
}) {
  const actions = options.actions.slice();
  let currentBatch = -1;
  const publish = () => {
    if (options.active()) options.updated(actions.slice());
  };
  try {
    for (let batch = 0; batch < actions.length; batch++) {
      currentBatch = batch;
      let action = actions[batch];
      assertTraceBatchAction(action, options.targets);
      if (["running", "unknown", "failed", "error"].includes(action.status))
        throw new Error("部分查询未完成，请读取已保存结果。");
      for (let index = 0; index < action.payload.tracks!.length; index++) {
        if (!options.active()) return { complete: false, error: "" };
        if (!(String(index) in action.result)) {
          options.progress(batch, index, action.payload.tracks![index].can_query ? "query" : "reuse");
          const result = await options.execute(action.id, index);
          if (!options.active()) return { complete: false, error: "" };
          if (result.id !== action.id)
            throw new Error("核查结果不一致，请读取已保存结果。");
          assertTraceBatchAction(result, options.targets);
          action = actions[batch] = result;
          publish();
        }
        const outcome = action.result[String(index)] as TraceResult | undefined;
        if (
          !outcomeFinished(action.payload.tracks![index], outcome) ||
          ["running", "unknown", "failed", "error"].includes(action.status)
        )
          throw new Error(
            outcome?.error_message || "本批查询未完成，请读取已保存结果。"
          );
      }
      if (!options.active()) return { complete: false, error: "" };
      options.progress(batch, -1, "refresh");
      await options.refresh();
      if (!options.active()) return { complete: false, error: "" };
    }
    return { complete: true, error: "" };
  } catch (error) {
    if (!options.active()) return { complete: false, error: "" };
    const action = actions[currentBatch];
    if (action) {
      try {
        const saved = await options.read(action.id);
        if (!options.active()) return { complete: false, error: "" };
        assertTraceBatchAction(saved, options.targets);
        if (saved.id === action.id) actions[currentBatch] = saved;
        publish();
      } catch {
        /* Only read the original ID; never repeat execution. */
      }
      if (
        options.active() &&
        Object.keys(actions[currentBatch].result).length
      ) {
        try {
          await options.refresh();
        } catch {
          /* Keep the query error. */
        }
      }
    }
    return {
      complete: false,
      error: traceBatchErrorMessage(error)
    };
  }
}
