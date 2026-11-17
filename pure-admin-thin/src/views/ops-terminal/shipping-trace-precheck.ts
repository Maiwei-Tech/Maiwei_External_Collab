import type { OpsProductRow } from "@/api/ops-terminal";
import type { PurchaseIdentity, PurchaseTraceBatchSource } from "@/api/purchase-actions";
import { freezeTraceTargets, traceTargetsMatch, type TraceBatchTarget } from "./purchase-trace-batch";

export interface ShippingTraceCheck {
  phase: "checking" | "ready" | "error";
  message: string;
  targets: readonly TraceBatchTarget[];
  needsReview: boolean;
}

// Source inspection only. No trace preview, execution, paid request or stock changes.
export function createShippingTracePrecheck(
  read: (targets: PurchaseIdentity[], signal: AbortSignal) => Promise<PurchaseTraceBatchSource>,
  publish: (state: ShippingTraceCheck | undefined) => void
) {
  let version = 0;
  let controller: AbortController | undefined;
  let pendingKey = "";
  function clear() {
    version++;
    controller?.abort();
    controller = undefined;
    pendingKey = "";
    publish(undefined);
  }
  async function check(rows: Array<Pick<OpsProductRow, "sid" | "asin" | "sku" | "localSku">>) {
    let targets: readonly TraceBatchTarget[];
    try { targets = freezeTraceTargets(rows); }
    catch (e) {
      clear();
      publish({ phase: "error", message: e instanceof Error ? e.message : "商品身份不完整，请重新勾选。", targets: [], needsReview: false });
      return;
    }
    const key = JSON.stringify(targets.map(t => [t.sid, t.asin, t.seller_sku, t.local_sku]).sort());
    if (controller && pendingKey === key) return;
    clear();
    const current = version;
    controller = new AbortController();
    const signal = controller.signal;
    pendingKey = key;
    publish({ phase: "checking", message: "正在检查本次加入商品的采购签收资料…", targets, needsReview: false });
    try {
      const source = await read(targets.map(({ sid, asin, seller_sku }) => ({ sid, asin, seller_sku })), signal);
      if (version !== current || signal.aborted) return;
      if (!traceTargetsMatch(targets, source.targets) || !Array.isArray(source.orders) ||
          !Number.isInteger(source.query_count) || source.query_count < 0)
        throw new Error("签收检查返回范围不完整，请重新核查。");
      const missing = source.orders.filter(order => !order.logistics.some(log => log.key &&
        (log.can_query || ["signed", "warehouse_received"].includes(log.cached?.status || "")))).length;
      const message = !source.orders.length
        ? "本次加入商品未发现需要核查的未入库采购单。"
        : `采购签收资料检查完成：${source.orders.length} 张未入库采购单，${source.query_count} 个运单待核查。${missing ? `另有 ${missing} 张采购单物流资料待处理。` : ""}`;
      publish({ phase: "ready", message, targets, needsReview: source.orders.length > 0 });
    } catch (e: any) {
      if (version !== current || signal.aborted) return;
      publish({ phase: "error", message: `采购签收资料检查未完成：${e?.response?.data?.detail || e?.message || "请稍后重试"}。已加入的发货清单保留。`, targets, needsReview: true });
    } finally {
      if (version === current) { controller = undefined; pendingKey = ""; }
    }
  }
  return { check, clear };
}
