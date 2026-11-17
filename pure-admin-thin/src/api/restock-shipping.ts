import { http } from "@/utils/http";
import type { DispatchAllocation, ExecutionChannels } from "./restock-execution";

export interface RestockShippingTarget {
  sid: string;
  asin: string;
  seller_sku: string;
  local_sku: string;
  manual_fnsku?: string;
}

export interface RestockShippingFilters {
  operators: string[];
  shops: { sid: string; name: string; operator: string }[];
  channels: Record<string, string[]>;
}

export interface RestockShippingScope {
  operator: string;
  targets: RestockShippingTarget[];
  planning_mode?: "suggestion" | "manual";
}

export interface RestockShippingCandidateRequest extends RestockShippingScope {
  prefill_suggestions?: boolean;
}

export interface RestockShippingCandidate {
  manual_stock_allowed?: boolean;
  manual_stock_record?: { quantity: number; system_available: number | null; system_max_quantity: number | null; system_status: string };
  transfer_sources?: { sid: string; shop: string; available: number; fnsku: string; relabel: boolean }[];
  transfer_record?: { source_sid: string; source_shop: string; target_shop: string; quantity: number; relabel: boolean };
  planning_mode?: "suggestion" | "manual";
  key: string;
  sid: string;
  shop: string;
  operator: string;
  sku: string;
  wid: string;
  warehouse: string;
  msku: string;
  asin: string;
  fnsku: string;
  manual_fnsku_allowed?: boolean;
  fnsku_source?: "manual" | "listing" | "live";
  listing_issue?: string;
  requested_msku?: string;
  requested_asin?: string;
  product_name: string;
  product_group: string;
  product_group_source?: string;
  product_group_previous?: string;
  product_group_remembered?: boolean;
  product_group_suggestion?: string;
  product_group_memory_warning?: string;
  product_group_history?: { before: string; after: string; product_name: string; actor_name: string; at: string }[];
  status: string;
  available: number | null;
  signed_available: number;
  pending_reserved: number | null;
  global_pending_reserved: number | null;
  remaining: number | null;
  current_ready_quantity: number | null;
  current_stock_reason?: string | null;
  max_quantity: number | null;
  quantity: number;
  suggested_quantity: number | null;
  suggested_channels: {
    air: number | null;
    kahang: number | null;
    sea: number | null;
    total: number | null;
  } | null;
  snapshot_date: string;
  snapshot_id: number | null;
  snapshot_generated_at: string | null;
  allocation_version: string | null;
  dispatch_allocation: DispatchAllocation | null;
  executable_channels: ExecutionChannels | null;
  channel: string;
  channel_source: string;
  allocation_note?: string;
}

export interface RestockShippingSelection {
  manual_stock?: boolean;
  transfer_source_sid?: string;
  transfer_quantity?: number;
  key: string;
  sku?: string;
  quantity: number;
  product_group: string;
  channel: string;
  snapshot_id?: number | null;
  snapshot_generated_at?: string | null;
  allocation_version?: string | null;
  deviation_reason?: string;
}

export interface RestockShippingRequest extends RestockShippingScope {
  layout_version?: "operator-summary-v1";
  record_key?: string;
  plan_date: string;
  channel: string;
  product_attribute: string;
  selections: RestockShippingSelection[];
}

export interface RestockShippingTicket {
  ticket: string;
  operator: string;
  shop: string;
  wid: string;
  warehouse: string;
  channel: string;
  cargo_type: string;
  group_count: number;
  sku_count: number;
  quantity: number;
  groups: string[];
  items: RestockShippingCandidate[];
  weight_kg: number | null;
  volume_weight_kg: number | null;
  estimated_chargeable_weight_kg: number | null;
  dispatch_ready: boolean;
  dispatch_note: string;
  packaging_pending_skus?: string[];
  packaging_note?: string;
}

export interface RestockShippingPreview {
  name_memory_warning?: string;
  record_id?: number | null;
  record_status?: "prepared";
  record_warning?: string | null;
  tickets: RestockShippingTicket[];
  summary: {
    sku_count: number;
    quantity: number;
    weight_kg: number | null;
    volume_weight_kg: number | null;
    estimated_chargeable_weight_kg: number | null;
  };
  can_export: boolean;
  queried_at: string;
  draft: true;
}

const base = "/api/restock-shipping";
export function shippingRecordKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = [...bytes].map(value => value.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
export const fetchRestockShippingFilters = (signal?: AbortSignal) =>
  http.request<RestockShippingFilters>("get", `${base}/filters`, {
    signal,
    timeout: 60000
  });

export const fetchRestockShippingCandidates = (
  data: RestockShippingCandidateRequest,
  signal?: AbortSignal
) =>
  http.request<{
    items: RestockShippingCandidate[];
    queried_at: string;
    draft: true;
  }>("post", `${base}/candidates`, { data, signal, params: { defer_names: true }, timeout: 120000 });

export type RestockShippingName = Pick<RestockShippingCandidate, "sid" | "asin" | "msku" | "sku" |
  "product_group" | "product_group_previous" | "product_group_source" | "product_group_suggestion" |
  "product_group_remembered" | "product_group_history" | "product_group_memory_warning">;

export const fetchRestockShippingNames = (data: RestockShippingCandidateRequest, signal?: AbortSignal) =>
  http.request<{ items: RestockShippingName[] }>("post", `${base}/names`, { data, signal, timeout: 120000 });

export const previewRestockShipping = (
  data: RestockShippingRequest,
  signal?: AbortSignal
) =>
  http.request<RestockShippingPreview>("post", `${base}/preview`, {
    data,
    signal,
    timeout: 120000
  });

export async function exportRestockShipping(
  data: RestockShippingRequest,
  signal?: AbortSignal
): Promise<{ blob: Blob; filename: string; recordWarning: string; recordId: string }> {
  let disposition = "";
  let recordWarning = "";
  let recordId = "";
  const blob = await http.request<Blob>(
    "post",
    `${base}/export`,
    { data, signal, responseType: "blob", timeout: 120000 },
    {
      beforeResponseCallback: response => {
        disposition = String(response.headers["content-disposition"] || "");
        recordWarning = String(response.headers["x-shipping-record-warning"] || "");
        recordId = String(response.headers["x-shipping-record-id"] || "");
      }
    }
  );
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  let filename = `备货发货计划草稿-${data.plan_date}.xlsx`;
  if (encoded) {
    try {
      filename = decodeURIComponent(encoded);
    } catch {
      // Keep the local fallback if a proxy damages the response header.
    }
  }
  return { blob, filename, recordWarning, recordId };
}

export interface ShippingPlanRecord {
  id: number;
  creator_name: string;
  owner_id: number;
  created_at: string;
  updated_at: string;
  status: "processing" | "prepared" | "failed" | "completed";
  error_message: string | null;
  plan_date: string;
  operator: string;
  quantity: number;
  sku_count: number;
  item_count: number;
  ticket_count: number;
  shops: string[];
  warehouses: string[];
  channels: string[];
  filename: string | null;
  can_download: boolean;
  preview_only: boolean;
  requested_skus: string[];
  source: "direct" | "restock";
}

export interface ShippingPlanRecordItem {
  product_group_previous?: string;
  sku: string;
  product_name: string;
  product_group: string;
  quantity: number;
  shop: string;
  warehouse: string;
  channel: string;
}

export interface ShippingPlanRecordDetail extends ShippingPlanRecord {
  items: ShippingPlanRecordItem[];
  tickets: RestockShippingTicket[];
}

export interface ShippingPlanRecordList {
  ready: boolean;
  message?: string;
  scope: "mine" | "all";
  total: number;
  items: ShippingPlanRecord[];
}

const recordsBase = "/api/new-product-shipping/records";
export const fetchShippingPlanRecords = (page: number, signal?: AbortSignal) =>
  http.request<ShippingPlanRecordList>("get", recordsBase, {
    params: { offset: (page - 1) * 20, limit: 20 },
    signal,
    timeout: 60000
  });

export const fetchShippingPlanRecord = (id: number, signal?: AbortSignal) =>
  http.request<ShippingPlanRecordDetail>("get", `${recordsBase}/${id}`, {
    signal,
    timeout: 60000
  });

export async function downloadShippingPlanRecord(id: number, signal?: AbortSignal) {
  let disposition = "";
  const blob = await http.request<Blob>(
    "get",
    `${recordsBase}/${id}/download`,
    { signal, responseType: "blob", timeout: 120000 },
    { beforeResponseCallback: response => {
      disposition = String(response.headers["content-disposition"] || "");
    } }
  );
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  let filename = `发货计划草稿-${id}.xlsx`;
  if (encoded) {
    try { filename = decodeURIComponent(encoded); } catch { /* Keep the fallback. */ }
  }
  return { blob, filename };
}
