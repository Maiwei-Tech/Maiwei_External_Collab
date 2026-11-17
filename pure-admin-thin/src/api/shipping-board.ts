import { http } from "@/utils/http";

export interface ShippingSummary {
  overdue_count: number;
  pending_count: number;
  done_this_week: number;
  avg_hours: number | null;
  scope_kind: "all" | "group" | "self";
  scope_label: string;
  overdue_days: number;
}

export interface ShippingRow {
  serial_number: string;
  status: string;
  initiator?: string | null;
  initiator_department?: string | null;
  department?: string | null;
  delivery_store?: string | null;
  delivery_country?: string | null;
  transport_mode?: string | null;
  start_time?: string | null;
  end_time?: string | null;
  current_node?: string | null;
  current_handler?: string | null;
  elapsed_minutes?: number | null;
  is_overdue: boolean;
}

export interface ScopeNode {
  id: number;
  name: string;
  type: "dept" | "user";
  children?: ScopeNode[];
}

export interface ShippingDetail {
  serial_number: string;
  status: string;
  approval_name?: string;
  start_time?: string;
  end_time?: string;
  initiator?: string;
  initiator_department?: string;
  current_handler?: string;
  current_node?: string;
  department?: string;
  delivery_store?: string;
  delivery_country?: string;
  delivery_date?: string;
  transport_mode?: string;
  first_plan?: string;
  detail_requirement?: string;
  detail_form_url?: string;
  is_charged?: string;
}

export interface ListResponse {
  rows: ShippingRow[];
  total: number;
  page: number;
  size: number;
}

export const fetchSummary = (overdue_days = 3) =>
  http.request<ShippingSummary>("get", "/api/shipping-board/summary", {
    params: { overdue_days }
  });

export const fetchList = (params: {
  status?: string;
  overdue_days?: number;
  filter_mode?: "initiator" | "store";
  initiator_user_ids?: string;
  initiator_dept_ids?: string;
  store_code?: string;
  page?: number;
  size?: number;
}) => http.request<ListResponse>("get", "/api/shipping-board/list", { params });

export const fetchScopeOptions = () =>
  http.request<ScopeNode[]>("get", "/api/shipping-board/scope-options");

export const fetchStores = () =>
  http.request<string[]>("get", "/api/shipping-board/stores");

export const fetchDetail = (serial_number: string) =>
  http.request<ShippingDetail>(
    "get",
    `/api/shipping-board/detail/${serial_number}`
  );
