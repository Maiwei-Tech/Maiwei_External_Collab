import { http } from "@/utils/http";
import type { NegotiationItem, PurchaseBatch } from "./purchase-negotiation";

export interface CandidateRank {
  sku: string;
  product_name: string | null;
  currency: string;
  supplier_id: number | null;
  quantity: number | null;
  amount: number | null;
  quantity_delta: number | null;
  high_price: boolean;
}

export interface Candidate extends NegotiationItem {
  supplier_context_id?: number | null;
  negotiation_preparation?: NegotiationPreparation;
  product_profile?: {
    status: "ready" | "unavailable";
    matched: boolean;
    developer: string | null;
    responsibility?: {
      status: "ready" | "unmatched" | "unavailable";
      names: string[];
      group: string | null;
      basis: string | null;
      reason: string | null;
      rule_version: string | null;
      source: string;
      queried_at: string | null;
    };
    recent_buyer: string | null;
    recent_order_sn: string | null;
    updated_at: string | null;
    source: string;
  };
  plan_summary?: PurchasePlanSummary;
  attention_task?: SharedNegotiation | null;
  active_task?: SharedNegotiation | null;
  negotiators?: SharedNegotiation[];
  supplier_id: number | null;
  price_points: PurchaseBatch[];
  price_min: number | null;
  price_max: number | null;
  price_drop: boolean;
  price_rise: boolean;
  quantity_delta: number | null;
  continuous_order_up?: boolean;
  order_trend?: {
    order_count: number;
    increasing_orders: number;
    delta: number | null;
    growth_percent: number | null;
    recent: { order_sn: string; order_time: string; quantity: number }[];
  };
  signal: string;
  start?: string;
  end?: string;
}
export interface NegotiationScript {
  id: string;
  status: "ready" | "failed";
  text?: string;
  message?: string;
  model?: string;
  generated_at?: string;
  basis?: Record<string, any>;
}
export interface ScriptContext {
  product: { sku: string; currency: string; supplier_id: number };
  group: string;
  start: string;
  end: string;
  inquiry_quantity?: number;
  target_price?: number;
}
export const previewNegotiationScript = (
  data: ScriptContext & { request_id: string }
) =>
  http.request<NegotiationScript>(
    "post",
    "/api/purchase-negotiation/collaboration/scripts/preview",
    { data, timeout: 90000 }
  );
export const latestPreviewScript = (
  data: ScriptContext & { request_id: string }
) =>
  http.request<{ item: NegotiationScript | null }>(
    "post",
    "/api/purchase-negotiation/collaboration/scripts/preview/latest",
    { data }
  );
export const taskNegotiationScript = (id: string, data: object) =>
  http.request<NegotiationScript>(
    "post",
    `/api/purchase-negotiation/collaboration/tasks/${id}/script`,
    { data, timeout: 90000 }
  );
export const latestTaskScript = (id: string, params = {}) =>
  http.request<{ item: NegotiationScript | null }>(
    "get",
    `/api/purchase-negotiation/collaboration/tasks/${id}/script`,
    { params }
  );
export interface SupplierQuote {
  supplier_id: string | null;
  supplier_name: string;
  links: string[];
  delivery_days: number | null;
  remark: string;
  quotes: {
    currency: string | null;
    is_tax: number | null;
    tax_rate: number | null;
    steps: {
      moq: number | null;
      price: number | null;
      price_with_tax: number | null;
    }[];
  }[];
}
export interface QuoteReference {
  sku: string;
  supplier_id: number;
  currency: string;
  status: "ready" | "missing" | "unavailable";
  supplier: SupplierQuote | null;
  other_suppliers: SupplierQuote[];
  product_updated_at: string | null;
  captured_at: string;
}
export interface NegotiationPreparation {
  inquiry_quantity: number | null;
  target_price: number | null;
  currency: string;
  quote_reference?: QuoteReference;
  note?: string;
}
export interface PurchasePlanSummary {
  associated_count?: number;
  pending_count: number;
  pending_quantity: number | null;
  partial_count: number;
  partial_quantity: number | null;
  recent_count: number;
  recent_quantity: number | null;
  completed_count: number;
  other_count: number;
  total: number;
  valid_total?: number;
  void_count?: number;
  latest_created_at: string | null;
  preview_records?: PurchasePlanRecord[];
  records?: PurchasePlanRecord[];
}
export interface PurchasePlanRecord {
  plan_sku?: string;
  product_name?: string;
  image_url?: string | null;
  match_kind?: "direct" | "purchase_order";
  associated_orders?: string[];
  associated_order_count?: number;
  plan_sn: string;
  status: number | null;
  status_text: string;
  quantity: number | null;
  created_at: string | null;
  creator: string;
  supplier: string;
  warehouse: string;
  outside_window: boolean;
}
export interface PurchasePlanReport {
  items: Record<string, PurchasePlanSummary>;
  start: string | null;
  end: string;
  synced_at: string;
  stale: boolean;
  group: string;
  history?: boolean;
}
export interface ProductSalesTrend {
  sku: string;
  group: string;
  platform: "amazon";
  unit: string;
  start: string;
  end: string;
  status: "ready" | "unmatched" | "no_coverage";
  points: {
    date: string;
    quantity: number | null;
    covered_stores: number;
    missing_stores: number;
    invalid: boolean;
  }[];
  link_count: number;
  store_count: number;
  reporting_stores: number;
  known_total: number | null;
  unknown_days: number;
  partial_days: number;
  complete: boolean;
  synced_at: string | null;
  listing_synced_at: string | null;
  scope: string;
  reason: string;
}
export const collaborationSales = (params: object) =>
  http.request<ProductSalesTrend>(
    "get",
    "/api/purchase-negotiation/collaboration/sales-trend",
    { params, timeout: 20000 }
  );
export interface SupplierCandidate {
  supplier_id: number | null;
  name: string;
  currency: string;
  quantity: number | null;
  amount: number | null;
  sku_count: number;
  order_count: number;
}
export interface SharedNegotiation {
  id: string;
  status: string;
  assignee_id: number | null;
  assignee_name: string;
  group_key: string;
  updated_at: string;
  can_view: boolean;
}
export type ProgressItem = SharedNegotiation & {
  sku: string;
  currency: string;
  supplier_key: string;
};
export interface ProgressReceipt {
  items: ProgressItem[];
  checked_skus?: string[];
  attention_count: number;
  attention_groups: Record<string, number>;
  attention_revision?: number;
}
export interface ProcurementContext {
  actor: { id: number; name: string };
  actor_role: "admin" | "procurement" | "reader";
  administrators: { id: number; name: string }[];
  manager: boolean;
  can_start: boolean;
  admin: boolean;
  preview: boolean;
  environment: string;
  people: { id: number; name: string }[];
  scope_label: string;
  statuses: Record<string, string>;
  outcomes: Record<string, string>;
}
export interface TaskEvent {
  id: number;
  actor_name: string;
  action: string;
  created_at: string;
  payload: Record<string, any>;
}
export interface ResultScreenshot {
  id: string;
  name: string;
  size: number;
  content_type: string;
}
export type BenefitType = "unit_price" | "freight" | "other";
export interface NegotiationResultDraft {
  benefit_types: BenefitType[];
  before_price?: number;
  after_price?: number;
  freight_terms: string;
  other_terms: string;
  quantity_min?: number;
  quantity_max?: number;
  price_scope: string;
  files: File[];
}
export interface NegotiationTask {
  id: string;
  group_key: string;
  sku: string;
  currency: string;
  supplier_key: string;
  assignee_id: number | null;
  assignee_name: string;
  manager_name: string;
  status: string;
  priority: string;
  reason: string;
  goal: string;
  follow_date: string | null;
  needs_help: boolean;
  outcome: string;
  snapshot: Candidate;
  product_profile?: Candidate["product_profile"];
  version: number;
  updated_at: string;
  latest_note?: string;
  latest_quoted_price?: number | null;
  events?: TaskEvent[];
  deleted?: boolean;
  deletion?: { by: string; at: string; reason: string } | null;
  active_negotiation?: SharedNegotiation | null;
}
export interface TaskReport {
  attention_revision?: number;
  attention_count?: number;
  attention_groups?: Record<string, number>;
  items: NegotiationTask[];
  total: number;
  counts: Record<string, number>;
  workload: { id: number; name: string; open: number }[];
  admin_workload?: { id: number; name: string; open: number }[];
}
const base = "/api/purchase-negotiation/collaboration";
export const collaborationQuoteReferences = (params: object) =>
  http.request<{ items: QuoteReference[] }>("get", `${base}/quote-reference`, {
    params,
    timeout: 20000
  });
export const collaborationPlans = (params: object) =>
  http.request<PurchasePlanReport>("get", `${base}/plans`, {
    params,
    timeout: 20000
  });
export const collaborationSuppliers = (params: object) =>
  http.request<{
    start: string;
    end: string;
    source_watermark: string;
    groups: {
      items: SupplierCandidate[];
      matched_count: number;
      currencies: string[];
    }[];
  }>("get", `${base}/suppliers`, { params, timeout: 60000 });
export const collaborationContext = (params = {}) =>
  http.request<ProcurementContext>("get", `${base}/context`, { params });
export const collaborationProgress = (params: object) =>
  http.request<ProgressReceipt>("get", `${base}/progress`, { params });
export const collaborationCandidates = (params: object) =>
  http.request<{
    start: string;
    end: string;
    source_watermark: string;
    attention_count?: number;
    attention_revision?: number;
    attention_error?: string;
    collaboration_ready?: boolean;
    groups: {
      key: string;
      matched_count: number;
      items: Candidate[];
      ranking?: CandidateRank[];
    }[];
  }>("get", `${base}/candidates`, { params, timeout: 60000 });
export const collaborationTasks = (params: object) =>
  http.request<TaskReport>("get", `${base}/tasks`, { params });
export const collaborationTask = (id: string, params = {}) =>
  http.request<NegotiationTask>("get", `${base}/tasks/${id}`, { params });
export const collaborationCurrent = (id: string, params = {}) =>
  http.request<{
    item: Candidate | null;
    start: string;
    end: string;
    supplier_changed: boolean;
    note: string;
  }>("get", `${base}/tasks/${id}/current`, { params, timeout: 60000 });
export const createNegotiationTasks = (data: object) =>
  http.request<
    {
      saved: number;
      ids: string[];
      pending_count: number;
    } & Partial<ProgressReceipt>
  >("post", `${base}/tasks`, {
    data,
    timeout: 60000
  });
export const startNegotiationTask = (id: string, data: object) =>
  http.request<{ id: string; saved: boolean } & Partial<ProgressReceipt>>(
    "post",
    `${base}/tasks/${id}/start`,
    {
      data
    }
  );
export const followNegotiationTask = (id: string, data: object) =>
  http.request("post", `${base}/tasks/${id}/follow`, { data });
export const saveNegotiationResult = (
  id: string,
  value: NegotiationResultDraft & { version: number; request_id: string }
) => {
  const data = new FormData();
  for (const key of [
    "before_price",
    "after_price",
    "freight_terms",
    "other_terms",
    "quantity_min",
    "quantity_max",
    "price_scope",
    "version",
    "request_id"
  ] as const)
    if (value[key] !== undefined) data.append(key, String(value[key]));
  data.append("benefit_types", JSON.stringify(value.benefit_types));
  value.files.forEach(file => data.append("files", file, file.name));
  return http.request<{ saved: boolean; status: string }>(
    "post",
    `${base}/tasks/${id}/result`,
    {
      data,
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 60000
    }
  );
};
export const negotiationResultImage = (
  id: string,
  imageId: string,
  params = {}
) =>
  http.request<Blob>("get", `${base}/tasks/${id}/result-images/${imageId}`, {
    params,
    responseType: "blob",
    timeout: 30000
  });
export const saveAttentionNote = (id: string, data: object) =>
  http.request("post", `${base}/tasks/${id}/attention`, { data });
export const deleteNegotiationRecord = (id: string, data: object) =>
  http.request("post", `${base}/tasks/${id}/delete`, { data });
export const restoreNegotiationRecord = (id: string, data: object) =>
  http.request("post", `${base}/tasks/${id}/restore`, { data });
export const generateTaskAI = (id: string, data: object) =>
  http.request<{ status: string; message?: string }>(
    "post",
    `${base}/tasks/${id}/ai`,
    { data, timeout: 180000 }
  );
export const exportNegotiationTasks = (params: object) =>
  http.request<Blob>("get", `${base}/tasks/export`, {
    params,
    responseType: "blob",
    timeout: 60000
  });
