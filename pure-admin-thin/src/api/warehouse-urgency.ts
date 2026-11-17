import { http } from "@/utils/http";

const BASE = "/api/purchase-warehouse/urgency";

export interface UrgencyBadge {
  id: number;
  order_sn: string;
  whole_order: boolean;
  skus: string[];
  reason: string;
  marked_by_name: string;
}
export interface UrgencyTarget {
  sku: string;
  product_name?: string;
  quantity: number;
  inbound: number;
  remaining: number;
}
export interface PoUrgency {
  id: number;
  order_sn: string;
  whole_order: boolean;
  items: UrgencyTarget[];
  reason: string;
  status: "active" | "completed" | "cancelled";
  marked_by_name: string;
  marked_at: string;
  completed_at?: string;
  cancelled_at?: string;
  cancelled_by_name?: string;
  assignment?: UrgencyAssignment;
}
export interface UrgencyAssignment {
  version: number;
  assignee_id: number | null;
  assignee_name: string | null;
  status: "unassigned" | "pending" | "accepted";
  accepted_at: string | null;
  notification_state: string | null;
}
export interface UrgencyPerson {
  id: number;
  name: string;
  pending: number;
  accepted: number;
  feishu_ok: boolean | null;
}
export interface UrgencyOrder {
  order_sn: string;
  supplier_name?: string;
  create_time?: string;
  status_text?: string;
  items: (UrgencyTarget & { quantity_known: boolean; received: number })[];
  urgency?: PoUrgency;
}
export interface UrgencySelection {
  order_sn: string;
  whole_order: boolean;
  skus: string[];
}
export interface UrgencyStatusRequest {
  package_ids?: number[];
  unit_ids?: number[];
  order_sns?: string[];
}
export interface UrgencyStatus {
  packages: Record<number, UrgencyBadge[]>;
  units: Record<number, UrgencyBadge[]>;
  orders: Record<string, UrgencyBadge[]>;
}

export const searchUrgencyOrders = (
  q: string,
  offset = 0,
  signal?: AbortSignal
) =>
  http.request<{ rows: UrgencyOrder[]; has_more: boolean }>(
    "get",
    `${BASE}/orders`,
    { params: { q, offset } },
    { signal }
  );
export const listPoUrgencies = (
  active_only = true,
  offset = 0,
  signal?: AbortSignal
) =>
  http.request<{ rows: PoUrgency[] }>(
    "get",
    `${BASE}/flags`,
    { params: { active_only, offset } },
    { signal }
  );
export const markPoUrgency = (
  orders: UrgencySelection[],
  reason: string,
  assignee_id: number | null = null,
  request_id?: string
) =>
  http.request<{
    rows: PoUrgency[];
    created: number;
    notification_count: number;
    notification_failed: boolean;
    replayed: boolean;
  }>("post", `${BASE}/flags`, {
    data: { orders, reason, assignee_id, request_id }
  });
export const listUrgencyPeople = (q = "", offset = 0) =>
  http.request<{
    rows: UrgencyPerson[];
    has_more: boolean;
    current_user_id: number;
  }>("get", `${BASE}/people`, { params: { q, offset } });
export const getUrgencyRequest = (id: string) =>
  http.request<{ found: boolean; result: unknown }>(
    "get",
    `${BASE}/work-requests/${encodeURIComponent(id)}`
  );
export const cancelPoUrgency = (id: number) =>
  http.request<PoUrgency>("delete", `${BASE}/flags/${id}`);
export const getUrgencyStatus = (
  data: UrgencyStatusRequest,
  signal?: AbortSignal
) =>
  http.request<UrgencyStatus>("post", `${BASE}/status`, { data }, { signal });
