import { http } from "@/utils/http";

export interface PurchaseIdentity {
  sid: string;
  asin: string;
  seller_sku: string;
}
export interface WarehouseRecommendation {
  recommended_wid: number | null;
  plan_sid: string;
  source: "store_history" | "operator_history" | "policy" | "unavailable";
  status: "recommended" | "no_history" | "ambiguous" | "unavailable";
  operator: string | null;
  window_days: number;
  sample_orders: number;
  warehouse_orders: number;
  last_order_time: string | null;
  reason: string;
}
export interface TraceResult {
  verification_attempt?: number;
  verification_request_id?: string;
  error_kind?: string;
  error_message?: string;
  http_status?: number;
  provider_code?: string;
  status: string;
  source: string;
  signed_at?: string | null;
  signed_detail?: string | null;
  history?: { time: string | null; description: string }[];
  received_at?: string;
  queried_at?: string;
  arrival_status?: string;
}
export interface PurchaseTrack {
  key: string;
  company: string;
  tracking: string;
  carrier: string;
  order_sns: string[];
  cached: TraceResult | null;
  can_query: boolean;
  reason?: string;
}
export interface PurchaseSource {
  sku: string;
  note: string;
  public_allowed: boolean;
  truncated: boolean;
  orders: {
    order_sn: string;
    purchase_status: string;
    arrival_status: string;
    order_time?: string | null;
    updated_at: string;
    items: {
      plan_sns: string[];
      sku: string;
      warehouse: string;
      purchased: number | null;
      pending: number | null;
      entered: number | null;
      returned: number | null;
      exchanged: number | null;
    }[];
    logistics: { company: string; tracking: string; id: string; trace?: TraceResult }[];
  }[];
}
export interface PurchaseAction {
  id: string;
  kind: "trace" | "plan";
  status: string;
  created_at: string;
  payload: {
    tracks?: PurchaseTrack[];
    query_count?: number;
    enabled?: boolean;
    daily_limit?: number;
    skipped?: { order_sn: string; reason: string }[];
    selected_batch?: boolean;
    plan_batch?: boolean;
    items?: PurchasePlanBatchItem[];
    targets?: Array<PurchaseIdentity & { local_sku: string }>;
    order_sns?: string[];
    reuse_signed_only?: boolean;
    request?: {
      remark: string;
      data: {
        sku: string;
        sid: string;
        quantity_plan: number;
        remark?: string;
        wid?: number;
        expect_arrive_time?: string;
      }[];
    };
    warehouse?: { wid: number; name: string } | null;
    shop?: string;
  };
  result: {
    note?: string;
    plan_sns?: string[];
    ppg_sn?: string;
    [key: string]: unknown;
  };
}
export interface PurchasePlanInput extends PurchaseIdentity {
  plan_sid?: string;
  quantity: number;
  wid: number | null;
  expect_date: string | null;
  remark: string;
}
export interface PurchasePlanCheckTarget extends PurchaseIdentity {
  plan_sid: string;
  snapshot_id?: number;
  snapshot_scope?: "puhuo" | "jingpu";
  exclude_action_id?: string;
}
export interface PurchasePlanCheckRow {
  sync_warning?: string | null;
  identity: PurchaseIdentity;
  local_sku: string;
  plan_sid: string;
  baseline_at: string;
  baseline_kind: "snapshot" | "today";
  status: "clear" | "existing" | "unknown";
  supply_status?: "complete" | "unknown";
  in_progress_purchases?: Array<{
    scope: "shop" | "public";
    kind: "plan" | "order";
    unit?: "件" | "套";
    plan_sn: string | null;
    order_sn: string | null;
    pending_qty: number | null;
    entered_qty: number | null;
    created_at: string | null;
    order_time: string | null;
    status_text: string;
    note?: string;
  }>;
  purchases: Array<{
    plan_sn: string | null;
    ppg_sn?: string | null;
    quantity: number | null;
    created_at: string | null;
    status_text: string;
    related_plan_sns?: string[];
    orders: Array<{
      order_sn: string;
      quantity: number | null;
      order_time: string | null;
      created_at?: string | null;
      status_text: string;
    }>;
  }>;
  fingerprint: string;
  note?: string;
}
export interface PurchasePlanCheckResult {
  checked_at: string;
  source: "lingxing_live";
  rows: PurchasePlanCheckRow[];
}
const base = "/api/restock-board/purchase-actions";
export const checkPurchasePlans = (targets: PurchasePlanCheckTarget[]) =>
  http.request<PurchasePlanCheckResult>("post", `${base}/plan-check`, {
    data: { targets }, timeout: 90000
  });
export const purchaseSource = (data: PurchaseIdentity) =>
  http.request<PurchaseSource>("post", `${base}/source`, { data });
export interface PurchasePlanOptions {
  sku: string;
  sid: string;
  shops: { sid: string; name: string }[];
  default_plan_sid: string;
  warehouses: { wid: number; name: string }[];
  default_wid: number | null;
  warehouse_recommendation?: WarehouseRecommendation;
}
export const purchasePlanOptions = (data: PurchaseIdentity & { plan_sid?: string }) =>
  http.request<PurchasePlanOptions>("post", `${base}/plan-options`, { data, timeout: 60000 });
export const purchasePlanOptionsBatch = (items: Array<PurchaseIdentity & { plan_sid?: string }>) =>
  http.request<{ items: Array<PurchasePlanOptions | { error: string }> }>(
    "post", `${base}/plan-options-batch`, { data: { items }, timeout: 60000 }
  );
export const previewPurchaseTrace = (
  data: PurchaseIdentity & { order_sns: string[]; fresh?: boolean; request_id?: string }
) => http.request<PurchaseAction>("post", `${base}/trace-preview`, { data });
export const previewPurchasePlan = (data: PurchasePlanInput) =>
  http.request<PurchaseAction>("post", `${base}/plan-preview`, {
    data,
    timeout: 60000
  });
export const executePurchaseAction = (id: string, index = 0, receiverTel?: string) =>
  http.request<PurchaseAction>(
    "post",
    `${base}/${encodeURIComponent(id)}/execute`,
    { params: { index }, data: receiverTel ? { receiver_tel: receiverTel } : undefined, timeout: 60000 }
  );
export const readPurchaseAction = (id: string) =>
  http.request<PurchaseAction>("get", `${base}/${encodeURIComponent(id)}`);

export interface PurchasePlanBatchItem extends PurchasePlanInput {
  plan_sid: string;
  wid: number;
  snapshot_id?: number;
  snapshot_scope?: "puhuo" | "jingpu";
  check_fingerprint: string;
  allow_existing: boolean;
}
export const previewPurchasePlanBatch = (items: PurchasePlanBatchItem[], remark: string, reuseActionId?: string) =>
  http.request<PurchaseAction>("post", `${base}/plan-batch/preview`, {
    data:{items,remark,...(reuseActionId ? {reuse_action_id:reuseActionId} : {})},timeout:90000});
export const executePurchasePlanBatch = (id: string) =>
  http.request<PurchaseAction>("post", `${base}/plan-batch/${encodeURIComponent(id)}/execute`, {timeout:90000});
export const readPurchasePlanBatch = (id: string) =>
  http.request<PurchaseAction>("get", `${base}/plan-batch/${encodeURIComponent(id)}`);

export interface PurchaseTraceBatchSource {
  selected_count: number;
  targets: Array<PurchaseIdentity & { local_sku: string }>;
  orders: Array<{
    order_sn: string;
    order_time?: string | null;
    products: Array<{ sku: string; product_name?: string | null; pending: number | null }>;
    logistics: Array<{
      company: string;
      tracking: string;
      key: string;
      cached: TraceResult | null;
      can_query: boolean;
      reason?: string;
    }>;
  }>;
  enabled: boolean;
  daily_limit: number;
  query_count: number;
  skipped: Array<{ order_sn: string; reason: string }>;
}
export interface PurchaseTraceBatchPreview {
  actions: PurchaseAction[];
  query_count: number;
  enabled: boolean;
  daily_limit: number;
  selected_count: number;
  order_count: number;
  track_count: number;
}
const traceBatchBase = `${base}/trace-batch`;
export interface PurchaseTraceShopScope { team?: string; confirmed_shop_sids?: string[] }
export const purchaseTraceShopOptions = (operator: string, team: string) =>
  http.request<{ shops: Array<{ sid: string; shop: string }> }>("post", `${traceBatchBase}/shop-options`, {
    data: { shop: "all", operator, team }, timeout: 60000
  });
export const purchaseTraceShopTargets = (shop: string, operator: string, scope?: PurchaseTraceShopScope) =>
  http.request<{ shop: string; targets: Array<PurchaseIdentity & { local_sku: string }> }>("post", `${traceBatchBase}/shop-targets`, {
    data: { shop, operator, ...scope }, timeout: 60000
  });
export const purchaseTraceBatchSource = (targets: PurchaseIdentity[], signal?: AbortSignal) =>
  http.request<PurchaseTraceBatchSource>("post", `${traceBatchBase}/source`, {
    data: { targets }, timeout: 60000, signal
  });
export const previewPurchaseTraceBatch = (data: {
  targets: PurchaseIdentity[]; order_sns: string[]; request_id: string;
}) => http.request<PurchaseTraceBatchPreview>("post", `${traceBatchBase}/preview`, {
  data, timeout: 60000
});
export const readPurchaseTraceBatch = (id: string) =>
  http.request<PurchaseAction>("get", `${traceBatchBase}/${encodeURIComponent(id)}`);
export const executePurchaseTraceBatch = (id: string, index: number) =>
  http.request<PurchaseAction>("post", `${traceBatchBase}/${encodeURIComponent(id)}/execute`, {
    params: { index }, timeout: 60000
  });
export const retryPurchaseTraceBatch = (id: string, index: number, data: {
  receiver_tel?: string; request_id: string; expected_attempt: number;
}) => http.request<PurchaseAction>("post", `${traceBatchBase}/${encodeURIComponent(id)}/verify-phone`, {
  params: { index }, data, timeout: 60000
});
