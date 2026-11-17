import { http } from "@/utils/http";

const BASE = "/api/fba-precheck";

export type CheckStatus = "pass" | "blocked" | "review" | "unknown";
export interface PrecheckItem {
  row_number: number;
  sku: string;
  name: string;
  msku: string;
  fnsku: string;
  asin: string;
  quantity: number | null;
  input_issues: string[];
}
export interface PrecheckPlan {
  store_id: number;
  shop_name: string;
  items: PrecheckItem[];
  skipped_zero: number;
}
export interface PrecheckFinding {
  key: string;
  label: string;
  status: CheckStatus;
  message: string;
  action: string;
  codes: string[];
}
export interface PrecheckResult {
  row_number: number;
  amazon_asin: string;
  amazon_fnsku: string;
  amazon_name: string;
  status: CheckStatus;
  complete: boolean;
  checked_at: string;
  checks: PrecheckFinding[];
}
export interface PrecheckMeta {
  max_file_bytes: number;
  max_items: number;
  batch_size: number;
}

export interface PrecheckRecordSummary {
  id: string;
  store_id: number;
  shop_name: string;
  file_name: string;
  total_rows: number;
  checked_rows: number;
  completed_rows: number;
  created_at: string;
  updated_at: string;
  last_checked_at: string | null;
  running: boolean;
}
export interface PrecheckRecord extends PrecheckPlan, PrecheckRecordSummary {
  results: PrecheckResult[];
  active_rows: number[];
  reused: boolean;
}
export interface PrecheckBatch extends PrecheckRecordSummary {
  results: PrecheckResult[];
}

export const getPrecheckRecords = (page: number, signal?: AbortSignal) =>
  http.request<{ items: PrecheckRecordSummary[]; total: number }>(
    "get",
    `${BASE}/records`,
    { params: { page }, signal }
  );

export const getPrecheckRecord = (id: string, signal?: AbortSignal) =>
  http.request<PrecheckRecord>("get", `${BASE}/records/${id}`, { signal });

export const getPrecheckMeta = (signal?: AbortSignal) =>
  http.request<PrecheckMeta>("get", `${BASE}/meta`, { signal });

export function previewPrecheck(file: File, signal: AbortSignal) {
  const data = new FormData();
  data.append("file", file, file.name);
  return http.request<PrecheckRecord>("post", `${BASE}/preview`, {
    data,
    signal,
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 60_000
  });
}

export const checkPrecheckBatch = (
  recordId: string,
  rowNumbers: number[],
  refresh: boolean,
  signal: AbortSignal
) =>
  http.request<PrecheckBatch>("post", `${BASE}/records/${recordId}/check`, {
    data: { row_numbers: rowNumbers, refresh },
    signal,
    timeout: 180_000
  });
