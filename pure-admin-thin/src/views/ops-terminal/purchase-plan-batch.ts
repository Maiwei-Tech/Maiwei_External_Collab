import type { OpsProductRow } from "@/api/ops-terminal";
import type {
  PurchaseAction,
  PurchaseIdentity,
  PurchasePlanCheckResult,
  PurchasePlanCheckRow
} from "@/api/purchase-actions";
import type { ProcurementStatus } from "@/api/restock-execution";

export interface PurchasePlanTarget {
  identity: PurchaseIdentity;
  localSku: string;
  name: string;
  imageUrl: string;
  shop: string;
  operator: string;
  suggestedQty: number | undefined;
  snapshotDate: string;
  snapshotId?: number;
  snapshotScope?: "puhuo" | "jingpu";
  note: string;
  status: ProcurementStatus;
}

function text(value: unknown) {
  return typeof value === "string" ? value.trim() : "";
}

function validQuantity(value: unknown): value is number {
  return (
    typeof value === "number" &&
    Number.isInteger(value) &&
    value > 0 &&
    value <= 1000000
  );
}

export function purchasePlanTarget(
  row: OpsProductRow
): PurchasePlanTarget | null {
  if (row.executionStop) return null;
  const advice = row.source === "listing_search" || row.listingStatus?.trim() === "0"
    ? null
    : row.executionAdvice;
  const quantity = advice?.procurement.formalChannels.total;
  const identity = {
    sid: text(row.sid),
    asin: text(row.asin),
    seller_sku: text(row.sku)
  };
  const localSku = text(row.localSku);
  const matchesSuggestion =
    advice &&
    [
      [advice.identity.localSku, localSku],
      [advice.identity.asin, identity.asin],
      [advice.identity.sellerSku, identity.seller_sku]
    ].every(
      ([source, current]) =>
        text(source).toLocaleLowerCase("en-US") ===
        text(current).toLocaleLowerCase("en-US")
    );
  if (
    !Object.values(identity).every(Boolean) ||
    !localSku ||
    !text(row.operator)
  )
    return null;

  const suggestedQty =
    matchesSuggestion &&
    advice.procurement.status !== "recommendation_unknown" &&
    validQuantity(quantity)
      ? quantity
      : undefined;

  const notes = {
    no_new_purchase: "当前无新增采购建议，提交前核对建议状态与数量",
    wait_consolidation: "待凑单，提交前确认起订量与已有供应",
    verify_supply_before_purchase: "采购前核对供应与交期",
    review_purchase: "核对采购建议与已有供应",
    recommendation_unknown: "填写采购量"
  };
  return {
    identity,
    localSku,
    name: text(row.name) || text(row.englishName),
    imageUrl: text(row.imageUrl),
    shop: text(row.shop),
    operator: text(row.operator),
    suggestedQty,
    snapshotDate: text(advice?.identity.snapshotDate),
    ...(matchesSuggestion &&
    Number.isInteger(advice.identity.snapshotId) &&
    advice.identity.snapshotId! > 0 &&
    ["puhuo", "jingpu"].includes(advice.source?.scope)
      ? {
          snapshotId: advice.identity.snapshotId!,
          snapshotScope: advice.source.scope
        }
      : {}),
    status: advice?.procurement.status || "recommendation_unknown",
    note:
      suggestedQty === undefined
        ? "填写采购量"
        : notes[advice!.procurement.status]
  };
}

export function purchaseQuantitySuggestion(row: OpsProductRow) {
  const unavailable = (reason: string) => ({ quantity: undefined as number | undefined, reason });
  if (row.executionStop) return unavailable("商品已暂停采购，暂无可应用建议");
  const advice = row.executionAdvice;
  if (!advice) return unavailable("未取得采购建议，请手填数量或刷新建议");
  if ((row.executionAdviceStatus && row.executionAdviceStatus !== "available") ||
      row.recommendationPending || advice.adviceValidity?.hold)
    return unavailable("采购建议待重新核实，请手填数量或刷新建议");
  if (row.source === "listing_search") return unavailable("搜索补录商品未关联正式采购建议，请手填数量");
  const identity = advice.identity;
  if (!identity || ![
    [identity.localSku, row.localSku], [identity.asin, row.asin],
    [identity.sellerSku, row.sku], [identity.shop, row.shop]
  ].every(([suggested, current]) => text(suggested) && text(suggested).toLowerCase() === text(current).toLowerCase()))
    return unavailable("采购建议与当前商品身份不一致，请刷新建议");
  const procurement = advice.procurement;
  if (!procurement || procurement.status === "recommendation_unknown")
    return unavailable("采购建议待核，暂不能应用数量");
  const quantity = procurement.formalChannels?.total;
  if (quantity === 0 || procurement.status === "no_new_purchase")
    return unavailable("当前建议无需新增采购，请确认是否移除");
  if (!validQuantity(quantity)) return unavailable("采购建议数量缺失或异常，请手填或刷新建议");
  if (!["review_purchase", "verify_supply_before_purchase", "wait_consolidation"].includes(procurement.status))
    return unavailable("当前采购建议状态暂不支持应用，请核实后手填数量");
  return { quantity, reason: row.listingStatus?.trim() === "0"
    ? `停售商品未自动带入；可手填或应用建议 ${quantity} 件`
    : `当前采购量为空，可应用建议 ${quantity} 件` };
}

export function validatePlanTargets(targets: PurchasePlanTarget[]): string {
  if (!targets.length) return "请选择可创建采购计划的商品。";
  const operator = text(targets[0].operator);
  const seen = new Set<string>();
  for (const target of targets) {
    if (
      !text(target.identity.sid) ||
      !text(target.identity.asin) ||
      !text(target.identity.seller_sku) ||
      !text(target.localSku) ||
      (!validQuantity(target.suggestedQty) && target.suggestedQty !== undefined)
    )
      return "商品身份或采购数量不完整，请重新核对。";
    if (!operator || text(target.operator) !== operator)
      return "一次只能处理同一位已明确归属运营的商品。";
    const key = JSON.stringify([
      text(target.identity.sid),
      text(target.localSku).toLocaleLowerCase("en-US")
    ]);
    if (seen.has(key))
      return "所选商品包含同店铺、同本地SKU，请核对后保留一条，避免重复采购。";
    seen.add(key);
  }
  return "";
}

export interface PlanBatchEntry {
  target: PurchasePlanTarget;
  planSid?: string;
  action?: PurchaseAction;
  error: string;
  submitted?: boolean;
  skip?: boolean;
}

export function purchaseSupplySummary(check: PurchasePlanCheckRow): string {
  const records = check.in_progress_purchases;
  if (check.supply_status !== "complete" || !Array.isArray(records))
    return "采购中数据待核";
  if (!records.length) return "当前无有效采购中记录";
  const unit = records[0].unit || "件";
  const quantities = {
    shop_order: 0,
    shop_plan: 0,
    public_order: 0,
    public_plan: 0
  };
  for (const record of records) {
    if (
      !["shop", "public"].includes(record.scope) ||
      !["order", "plan"].includes(record.kind) ||
      !["件", "套"].includes(record.unit || "件") ||
      (record.unit || "件") !== unit ||
      !Number.isSafeInteger(record.pending_qty) ||
      record.pending_qty! < 0
    )
      return "采购中数量待核";
    quantities[`${record.scope}_${record.kind}`] += record.pending_qty!;
  }
  const labels = [
    [quantities.shop_order, "本店采购中"],
    [quantities.shop_plan, "本店未转单计划"],
    [quantities.public_order, "公共采购中"],
    [quantities.public_plan, "公共未转单计划"]
  ]
    .filter(([quantity]) => Number(quantity) > 0)
    .map(([quantity, label]) => `${label} ${quantity} ${unit}`);
  return labels.length ? labels.join(" · ") : "当前无待到货或未转单数量";
}

export function matchPurchasePlanCheck(
  entries: PlanBatchEntry[],
  result: PurchasePlanCheckResult
): PurchasePlanCheckRow[] {
  const key = (identity: PurchaseIdentity, sku: string, sid: string) =>
    JSON.stringify(
      [identity.sid, identity.asin, identity.seller_sku, sku, sid].map(value =>
        text(value).toLocaleLowerCase("en-US")
      )
    );
  if (
    result.source !== "lingxing_live" ||
    !text(result.checked_at) ||
    !Array.isArray(result.rows) ||
    result.rows.length !== entries.length
  )
    throw new Error("即时校验结果不完整，请重新核对计划。");
  const rows = new Map<string, PurchasePlanCheckRow>();
  for (const row of result.rows) {
    if (
      !row?.identity ||
      !text(row.local_sku) ||
      !text(row.plan_sid) ||
      !["clear", "existing", "unknown"].includes(row.status) ||
      !["snapshot", "today"].includes(row.baseline_kind) ||
      !text(row.baseline_at) ||
      !Array.isArray(row.purchases) ||
      (row.status !== "unknown" && !text(row.fingerprint)) ||
      (row.status === "existing" && !row.purchases.length) ||
      (row.status === "clear" && row.purchases.length > 0)
    )
      throw new Error("即时校验结果不完整，请重新核对计划。");
    const id = key(row.identity, row.local_sku, row.plan_sid);
    if (rows.has(id)) throw new Error("即时校验商品重复，请重新核对计划。");
    rows.set(id, row);
  }
  return entries.map(entry => {
    const row = rows.get(
      key(
        entry.target.identity,
        entry.target.localSku,
        entry.planSid || entry.target.identity.sid
      )
    );
    if (!row) throw new Error("即时校验商品或店铺不一致，请重新核对计划。");
    return row;
  });
}

export function purchasePlanSummary(
  entries: (PlanBatchEntry & { quantity?: number })[]
) {
  const skus = new Set<string>();
  let quantity = 0;
  for (const entry of entries) {
    if (entry.skip) continue;
    const amount =
      purchasePlanData(entry)?.quantity_plan ?? entry.quantity;
    if (!validQuantity(amount)) continue;
    skus.add(text(entry.target.localSku).toLocaleLowerCase("en-US"));
    quantity += amount;
  }
  return { skuCount: skus.size, quantity };
}

export function validatePlanShops(entries: PlanBatchEntry[]): string {
  const seen = new Set<string>();
  for (const entry of entries) {
    const sid = text(
      purchasePlanData(entry)?.sid ??
        entry.planSid ??
        entry.target.identity.sid
    );
    const key = JSON.stringify([
      sid,
      text(entry.target.localSku).toLocaleLowerCase("en-US")
    ]);
    if (seen.has(key))
      return "所选店铺包含同一本地SKU，请保留一条，避免重复采购。";
    seen.add(key);
  }
  return "";
}

export function purchasePlanData(entry: PlanBatchEntry) {
  const data = entry.action?.payload.request?.data;
  return entry.action?.payload.plan_batch
    ? data?.find(row => row.sku === entry.target.localSku && String(row.sid) === (entry.planSid || entry.target.identity.sid))
    : data?.[0];
}

export function purchasePlanStorageKey(
  account: string,
  target: PurchasePlanTarget
): string {
  return `purchase-plan:${JSON.stringify([
    text(account),
    text(target.identity.sid),
    text(target.localSku).toLocaleLowerCase("en-US")
  ])}`;
}

export async function executePlanBatch(
  entries: PlanBatchEntry[],
  ports: {
    execute: (id: string) => Promise<PurchaseAction>;
    read: (id: string) => Promise<PurchaseAction>;
    remember: (entry: PlanBatchEntry) => void;
    isActive: () => boolean;
    pause: () => Promise<void>;
  }
): Promise<void> {
  for (const entry of entries) {
    if (!ports.isActive()) return;
    if (entry.skip) continue;
    if (entry.error || !entry.action) return;
    if (entry.action.kind !== "plan") return;
    if (entry.action.status === "success") continue;
    if (entry.action.status !== "prepared") return;
    await ports.pause();
    if (!ports.isActive() || entry.error || entry.action.status !== "prepared")
      return;
    const id = entry.action.id;
    entry.submitted = true;
    ports.remember(entry);
    try {
      entry.action = await ports.execute(id);
      ports.remember(entry);
      if (entry.action.status !== "success") return;
    } catch (error) {
      const detail = (
        error as { response?: { data?: { detail?: unknown } } } | null
      )?.response?.data?.detail;
      entry.error =
        typeof detail === "string"
          ? detail
          : error instanceof Error
            ? error.message
            : "提交结果待核，请读取原操作结果，不要重复创建。";
      ports.remember(entry);
      try {
        entry.action = await ports.read(id);
        ports.remember(entry);
      } catch {
        // Keep the original operation ID for a later read; never recreate it.
      }
      return;
    }
  }
}
