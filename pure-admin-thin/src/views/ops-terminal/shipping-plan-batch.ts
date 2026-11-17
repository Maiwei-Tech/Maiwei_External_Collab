import type { OpsProductRow } from "@/api/ops-terminal";
import type {
  RestockShippingCandidate,
  RestockShippingSelection,
  RestockShippingTarget
} from "@/api/restock-shipping";
import { parseDispatchAllocation, validExecutionChannels } from "./execution-advice";

export interface ShippingPlanTarget extends RestockShippingTarget {
  operator: string;
}

export interface ShippingPlanEdit
  extends Omit<RestockShippingCandidate, "quantity"> {
  selected: boolean;
  quantity: number | undefined;
  sourceKey?: string;
  original_channel?: string;
  original_quantity?: number;
  deviation_reason?: string;
  transferSourceSid?: string;
  transferBaseMax?: number;
  transferBaseRemaining?: number;
  transferBaseStatus?: string;
  manualStock?: boolean;
  manualStockBase?: { max: number | null; remaining: number | null; status: string };
}

export function applyManualShippingStock(row: ShippingPlanEdit, enabled: boolean) {
  if (enabled) {
    if (!row.manual_stock_allowed || row.transferSourceSid) return;
    row.manualStockBase ??= { max: row.max_quantity, remaining: row.remaining, status: row.status };
    row.manualStock = true;
    row.max_quantity = row.remaining = 1000000;
    row.status = "可发货";
    row.selected = true;
  } else if (row.manualStockBase) {
    row.max_quantity = row.manualStockBase.max;
    row.remaining = row.manualStockBase.remaining;
    row.status = row.manualStockBase.status;
    row.manualStock = false;
    row.manualStockBase = undefined;
    if (row.status !== "可发货") row.selected = false;
  }
}

export function applyShippingTransfer(row: ShippingPlanEdit, sid: string) {
  if (row.max_quantity == null || row.remaining == null) return;
  row.transferBaseMax ??= row.max_quantity;
  row.transferBaseRemaining ??= row.remaining;
  row.transferBaseStatus ??= row.status;
  const source = row.transfer_sources?.find(item => item.sid === sid);
  row.transferSourceSid = source?.sid || "";
  row.max_quantity = row.transferBaseMax + (source?.available || 0);
  row.remaining = row.transferBaseRemaining + (source?.available || 0);
  row.status = source ? "可发货" : row.transferBaseStatus;
}

const text = (value: unknown) =>
  typeof value === "string" ? value.trim() : "";
const same = (left: unknown, right: unknown) =>
  text(left).toLocaleLowerCase("en-US") ===
  text(right).toLocaleLowerCase("en-US");

export const shippingTransportOptions = ["空派", "海派", "卡航"] as const;

export function shippingCandidateReady(row: RestockShippingCandidate, manual = false) {
  if (manual)
    return row.planning_mode === "manual" && row.status === "可发货" &&
      Number.isSafeInteger(row.max_quantity) && row.max_quantity! > 0 &&
      Number.isSafeInteger(row.remaining) && row.remaining! >= row.max_quantity!;
  if (row.planning_mode === "manual") return false;
  return row.status === "可发货" && (row.max_quantity ?? 0) > 0 &&
    row.allocation_version === "signed-ready-v1" && row.dispatch_allocation?.version === "signed-ready-v1" &&
    row.dispatch_allocation.status === "review_dispatch" &&
    Number.isSafeInteger(row.snapshot_id) && row.snapshot_id! > 0 &&
    Boolean(row.snapshot_generated_at && Number.isFinite(Date.parse(row.snapshot_generated_at))) &&
    validExecutionChannels(row.executable_channels) && row.executable_channels!.total === row.quantity &&
    row.quantity <= row.dispatch_allocation.readyQty;
}

export function shippingAdjustmentRequired(row: ShippingPlanEdit, rows?: ShippingPlanEdit[]) {
  if (row.planning_mode === "manual") return false;
  const edited = (row.original_channel != null && text(row.channel) !== row.original_channel) ||
    (row.original_quantity != null && row.quantity !== row.original_quantity);
  if (edited || !rows) return edited;
  const key = row.sourceKey || row.key;
  return rows.some(other => (other.sourceKey || other.key) === key &&
    ((other.original_quantity ?? 0) > 0 && !other.selected || shippingAdjustmentRequired(other)));
}

export function shippingTransportMode(
  row: Pick<ShippingPlanEdit, "suggested_channels">
): string {
  const modes = (
    [
      ["空派", row.suggested_channels?.air],
      ["海派", row.suggested_channels?.sea],
      ["卡航", row.suggested_channels?.kahang]
    ] as const
  ).filter(([, quantity]) => typeof quantity === "number" && quantity > 0);
  return modes.length === 1 ? modes[0][0] : "";
}

export function shippingPlanTarget(
  row: OpsProductRow,
  manual = true
): ShippingPlanTarget | null {
  if (row.executionStop) return null;
  const advice = row.executionAdvice;
  const target = {
    sid: text(row.sid),
    asin: text(row.asin),
    seller_sku: text(row.sku),
    local_sku: text(row.localSku),
    operator: text(row.operator)
  };
  if (manual) return Object.values(target).every(Boolean) ? target : null;
  if (
    !advice ||
    !Object.values(target).every(Boolean) ||
    !same(advice.identity.localSku, target.local_sku) ||
    !same(advice.identity.asin, target.asin) ||
    !same(advice.identity.sellerSku, target.seller_sku) ||
    !same(advice.identity.shop, row.shop) ||
    !parseDispatchAllocation(advice).executable
  )
    return null;
  return target;
}

export function validateShippingTargets(targets: ShippingPlanTarget[], manual = true): string {
  if (!targets.length) return manual ? "请选择发货商品。" : "请选择有发货建议的商品。";
  if (targets.length > 500) return "每次最多 500 个商品。";
  const operator = targets[0].operator;
  const seen = new Set<string>();
  for (const target of targets) {
    if (!Object.values(target).every(value => text(value)))
      return "商品身份不完整，请重新选择。";
    if (target.operator !== operator) return "请选择同一运营的商品。";
    const key = text(target.local_sku).toLocaleLowerCase("en-US");
    if (seen.has(key)) return "同一 SKU 请仅保留一条，避免重复分配。";
    seen.add(key);
  }
  return "";
}

export function shippingSelectionError(
  rows: ShippingPlanEdit[],
  planDate: string,
  manual = false
): string {
  if (
    !/^\d{4}-\d{2}-\d{2}$/.test(planDate) ||
    Number.isNaN(Date.parse(planDate)) ||
    new Date(planDate).toISOString().slice(0, 10) !== planDate
  )
    return "请选择计划日期。";
  const selected = rows.filter(row => row.selected);
  if (!selected.length) return "请选择本次发货商品。";
  const totals = new Map<string, number>();
  const sourceTotals = new Map<string, number>();
  const sourceChannels = new Set<string>();
  for (const row of selected) {
    if (row.manualStock && selected.some(other => other !== row && other.sid === row.sid && same(other.sku, row.sku)))
      return `${row.sku} 人工填报商品请保留一行。`;
    if (row.status !== "可发货") return `${row.sku} 当前不可发货。`;
    if (manual && row.planning_mode !== "manual")
      return `${row.sku} 请重新读取发货库存。`;
    if (!manual && row.planning_mode === "manual")
      return `${row.sku} 请重新读取发货建议。`;
    if (!manual && (row.allocation_version !== "signed-ready-v1" ||
      !Number.isSafeInteger(row.snapshot_id) || row.snapshot_id! <= 0 ||
      !row.snapshot_generated_at || !Number.isFinite(Date.parse(row.snapshot_generated_at))))
      return `${row.sku} 建议版本待核，请重新读取。`;
    if (
      !Number.isInteger(row.quantity) ||
      row.quantity! <= 0 ||
      row.max_quantity == null ||
      (manual && !Number.isSafeInteger(row.max_quantity)) ||
      row.quantity! > row.max_quantity ||
      row.quantity! > 1000000
    )
      return row.max_quantity == null
        ? `${row.sku} 可发量待核，请重新读取库存。`
        : `${row.sku} 发货量须为 1–${row.max_quantity} 件。`;
    if (!shippingTransportOptions.some(mode => mode === text(row.channel)))
      return `${row.sku} 请选择空派、海派或卡航。`;
    if (!manual && shippingAdjustmentRequired(row, rows) && !selected.some(other =>
      (other.sourceKey || other.key) === (row.sourceKey || row.key) && text(other.deviation_reason)))
      return `${row.sku} 请填写调整理由。`;
    if (text(row.deviation_reason).length > 180) return `${row.sku} 调整理由最多180字。`;
    if (!text(row.product_group) || text(row.product_group).length > 120)
      return `${row.sku} 请填写合并品名。`;
    if (manual) {
      const sourceKey = row.sourceKey || row.key;
      const sourceQuantity = (sourceTotals.get(sourceKey) || 0) + row.quantity!;
      sourceTotals.set(sourceKey, sourceQuantity);
      if (sourceQuantity > row.max_quantity!)
        return `${row.sku} 本仓合计超过可发量。`;
      const channelKey = `${sourceKey}|${text(row.channel)}`;
      if (sourceChannels.has(channelKey))
        return `${row.sku} 本仓同一运输方式请合并为一行。`;
      sourceChannels.add(channelKey);
    }
    const key = text(row.sku).toLocaleLowerCase("en-US");
    const total = (totals.get(key) || 0) + row.quantity!;
    totals.set(key, total);
    if (
      row.remaining == null ||
      (manual && !Number.isSafeInteger(row.remaining)) ||
      total > row.remaining ||
      (!manual && (row.suggested_quantity == null || total > row.suggested_quantity))
    )
      return manual
        ? `${row.sku} 合计超过可发余额。`
        : `${row.sku} 合计超过建议量或可发余额。`;
  }
  return "";
}

export function shippingSelections(
  rows: ShippingPlanEdit[],
  manual = false
): RestockShippingSelection[] {
  return rows
    .filter(row => row.selected)
    .map(row => ({
      key: row.sourceKey || row.key,
      quantity: row.quantity!,
      product_group: text(row.product_group),
      channel: text(row.channel),
      ...(row.manualStock ? { manual_stock: true } : {}),
      ...(row.transferSourceSid && row.quantity! > (row.transferBaseMax ?? row.max_quantity!) ? {
        transfer_source_sid: row.transferSourceSid,
        transfer_quantity: row.quantity! - (row.transferBaseMax ?? row.max_quantity!)
      } : {}),
      ...(manual ? {} : {
        snapshot_id: row.snapshot_id,
        snapshot_generated_at: row.snapshot_generated_at,
        allocation_version: row.allocation_version,
        deviation_reason: text(row.deviation_reason)
      })
    }));
}

export function shippingSelectionTotals(rows: ShippingPlanEdit[]) {
  const selected = rows.filter(row => row.selected);
  return {
    skuCount: new Set(selected.map(row => text(row.sku).toLocaleLowerCase("en-US"))).size,
    quantity: selected.reduce((total, row) => total +
      (Number.isSafeInteger(row.quantity) && row.quantity! > 0 ? row.quantity! : 0), 0)
  };
}
