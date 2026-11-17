import type { OpsProductRow } from "@/api/ops-terminal";
import type { ExecutionChannels } from "@/api/restock-execution";
import { fetchRestockShippingCandidates, type RestockShippingCandidate } from "@/api/restock-shipping";
import { parseDispatchAllocation } from "./execution-advice";
import { useUserStoreHook } from "@/store/modules/user";

export interface DispatchSummary {
  local: number | null;
  signed: number | null;
  reserved: number | null;
  available: number | null;
  quantity: number;
  channels: ExecutionChannels;
  stale: boolean;
  reason?: string;
  checkedAt?: string | null;
}

export function summarizeDispatch(items: RestockShippingCandidate[], row?: OpsProductRow): DispatchSummary {
  const text = (value: unknown) => typeof value === "string" ? value.trim().toLocaleLowerCase("en-US") : "";
  const blockedSource = new Set(["SKU未登记", "产品登记冲突", "目标店铺链接匹配冲突", "目标店铺待补链接", "仓库库存待核对"]);
  const sourceMatches = items.every(item => !blockedSource.has(item.status) && (!row ||
    [[item.sid, row.sid], [item.shop, row.shop], [item.operator, row.operator],
      [item.sku, row.localSku], [item.msku, row.sku], [item.asin, row.asin]]
      .every(([actual, expected]) => Boolean(text(actual) && text(actual) === text(expected))) && Boolean(text(item.fnsku))));
  const knownQuantity = (value: unknown): value is number => typeof value === "number" &&
    Number.isSafeInteger(value) && value >= 0;
  const local = sourceMatches && items.length && items.every(item => knownQuantity(item.available))
    ? items.reduce((sum, item) => sum + item.available!, 0) : null;
  const signed = sourceMatches && items.length && items.every(item => knownQuantity(item.signed_available))
    ? items.reduce((sum, item) => sum + item.signed_available, 0) : null;
  const reserved = sourceMatches && items.length && knownQuantity(items[0].global_pending_reserved) &&
    items.every(item => item.global_pending_reserved === items[0].global_pending_reserved)
    ? items[0].global_pending_reserved : null;
  const ready = items[0]?.current_ready_quantity;
  const available = sourceMatches && typeof ready === "number" && Number.isInteger(ready) && ready >= 0 &&
    items.every(item => item.current_ready_quantity === ready) ? ready : null;
  const quantity = sourceMatches && items.every(item => knownQuantity(item.quantity))
    ? items.reduce((sum, item) => sum + item.quantity, 0) : 0;
  const parsed = parseDispatchAllocation(row?.executionAdvice);
  const stale = Boolean(row && items.some(item => item.planning_mode !== "manual" && (
    item.snapshot_id !== row.executionAdvice?.identity.snapshotId ||
    item.snapshot_generated_at !== row.executionAdvice?.source.generatedAt ||
    item.allocation_version !== row.executionAdvice?.shipping.allocationVersion)));
  const channels = parsed.allocation?.channels || { air: null, kahang: null, sea: null, total: null };
  const reason = !sourceMatches ? `商品库存来源或店铺链接待核${items.some(item => blockedSource.has(item.status))
    ? `：${[...new Set(items.map(item => item.status).filter(status => blockedSource.has(status)))].join("；")}`
    : "：返回商品与当前SKU、店铺或ASIN/MSKU/FNSKU不一致，请核对链接"}`
    : available != null ? "" : !items.length ? "未匹配到当前商品库存来源，请核对商品和店铺链接"
    : items.some(item => item.current_ready_quantity !== ready) ? "同一商品的可用余额不一致，请核对仓库与计划占用"
    : [...new Set(items.map(item => item.current_stock_reason?.trim()).filter(Boolean))].join("；") ||
      [...new Set(items.map(item => item.status?.trim()).filter(Boolean))].join("；") || "库存或计划占用量不完整，请核对原库存与发货计划";
  return { local, signed, reserved, available, quantity: stale ? 0 : quantity, channels, stale, reason };
}

// Main area and right panel share one read. Never cache a failure or a business write.
const pending = new Map<string, { row: OpsProductRow; request: Promise<DispatchSummary> }>();
export function readDispatchSummary(row: OpsProductRow, refresh = false, signal?: AbortSignal): Promise<DispatchSummary> {
  const owner = useUserStoreHook().username;
  const key = [owner, row.operator, row.sid, row.asin, row.sku, row.localSku, row.executionAdvice?.identity.snapshotId,
    row.executionAdvice?.source.generatedAt, row.executionAdvice?.shipping.allocationVersion].join("|");
  const existing = pending.get(key);
  if (!signal && existing && (!refresh || existing.row === row)) return existing.request;
  const request = fetchRestockShippingCandidates({ operator: row.operator, planning_mode: "manual", targets: [{
    sid: String(row.sid), asin: row.asin, seller_sku: row.sku, local_sku: row.localSku
  }] }, signal).then(result => {
    if (owner !== useUserStoreHook().username) throw new Error("账号已变化，请重新读取库存。");
    return { ...summarizeDispatch(result.items, row), checkedAt: typeof result.queried_at === "string" &&
      Number.isFinite(Date.parse(result.queried_at)) ? result.queried_at : null };
  }).finally(() => {
    if (pending.get(key)?.request === request) pending.delete(key);
  });
  // A panel owns its abortable read; it must not cancel another panel's shared read.
  if (!signal) pending.set(key, { row, request });
  return request;
}
