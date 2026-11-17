import { http } from "@/utils/http";

export interface FeeApproval {
  instance_code: string;
  url: string;
  start: string;
  end: string;
  quantity: number;
  status: "approved" | "revoked";
  verified: boolean;
}
export interface FeeRow {
  batch_key: string;
  wid: string;
  warehouse: string;
  sku: string;
  product_name: string;
  batch_no: string;
  store_name: string;
  fnsku: string;
  owner_user_id: number | null;
  owner_name: string;
  product_kind: string;
  age_start: string | null;
  rate: string | null;
  quantity_days: number;
  overdue_days: number;
  unapproved_quantity_days: number;
  amount: string | null;
  issues: string[];
  classification_source: string;
  review_revision: number;
  approval_evidence: FeeApproval[];
  days: {
    date: string;
    age: number | null;
    quantity: number;
    chargeable_quantity: number;
    unapproved_quantity: number;
  }[];
}
export interface FeeSettings {
  warehouses: { id: number; name: string }[];
  effective_from: string | null;
  auto_refresh: boolean;
  version: number;
}
export interface FeeContext {
  can_manage: boolean;
  settings: FeeSettings;
  today: string;
  approval_app: string;
  users: { id: number; name: string }[];
}
export interface FeeReport {
  id: number;
  month: string;
  status: "queued" | "running" | "complete" | "failed";
  progress: string;
  error: string;
  created_at: string;
  finished_at: string | null;
  result?: {
    through: string;
    captured_start: string;
    captured_end: string;
    settings: FeeSettings;
    rows: FeeRow[];
    summary: {
      amount: string;
      batches: number;
      pending_batches: number;
      quantity_days: number;
      unapproved_batches: number;
      unapproved_quantity_days: number;
    };
  } | null;
}
export interface FeeReview {
  request_id?: string;
  run_id?: number;
  revision: number;
  product_kind: "" | "finished" | "component";
  owner_user_id: number | null;
  age_start: string;
  reason: string;
  approvals: FeeApproval[];
}
export interface FeeFilters {
  keyword: string;
  wid: string;
  owner_id?: number;
  state: "" | "pending" | "unapproved";
}
const root = "/api/warehouse-storage-fees";
// 仓库读取及保存会等待领星接口，包含获取/刷新授权与重试。
const settingsTimeout = 60_000;
export const feeContext = () =>
  http.request<FeeContext>("get", root + "/context");
export const feeWarehouses = () =>
  http.request<FeeSettings["warehouses"]>("get", root + "/warehouses", {
    timeout: settingsTimeout
  });
export const saveFeeSettings = (data: {
  warehouse_ids: number[];
  effective_from: string;
  auto_refresh: boolean;
  version: number;
}) =>
  http.request<FeeSettings>("put", root + "/settings", {
    data,
    timeout: settingsTimeout
  });
export const feeReports = (month: string) =>
  http.request<FeeReport[]>("get", root + "/reports", { params: { month } });
export const feeReport = (
  id: number,
  params?: FeeFilters,
  signal?: AbortSignal
) =>
  http.request<FeeReport>("get", root + "/reports/" + id, { params, signal });
export const generateFees = (data: { month: string; request_id: string }) =>
  http.request<FeeReport>("post", root + "/reports", { data });
export const feeReview = (key: string) =>
  http.request<FeeReview | null>("get", root + "/reviews/" + key);
export const saveFeeReview = (key: string, data: FeeReview) =>
  http.request<{ revision: number }>("post", root + "/reviews/" + key, {
    data
  });
export const exportFees = (id: number, params: FeeFilters) =>
  http.request<Blob>("get", root + "/reports/" + id + "/export", {
    params,
    // 每日明细较多时，工作簿生成可能超过通用请求的10秒等待时间。
    timeout: 60_000,
    responseType: "blob"
  });
