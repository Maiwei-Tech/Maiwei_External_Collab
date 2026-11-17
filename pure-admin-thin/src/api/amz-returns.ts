import { http } from "@/utils/http";

export interface ReturnsProduct {
  asin: string;
  product_name: string;
  product_name_original?: string;
  quantity: number;
  problem: string;
  action: string;
}
export interface ReturnsRow {
  row_id: number;
  asin: string;
  quantity: number;
  comment_cn: string;
  customer_comment: string;
  primary_category: string;
  evidence_quote: string;
  analysis_status: string;
}
export interface ReturnsReport {
  method: string;
  ai_complete: boolean;
  products: ReturnsProduct[];
  rows: ReturnsRow[];
}
export interface ReturnsJob {
  id: string;
  shop: string;
  month: string;
  status: string;
  stage: string;
  message: string;
  data_complete: boolean;
  summary: Record<string, number>;
  error_code?: string;
  updated_at: string;
  next_run_at?: string;
  progress?: Record<string, number>;
  recipient?: { person: string; configured: boolean; names?: string[] };
  report?: ReturnsReport;
  previous_delivery?: boolean;
}
export interface ReturnsSettings {
  digital_recipients?: string[];
  shops: string[];
  activation_month: string;
  send_enabled: boolean;
}
const root = "/api/amz-returns";
export const getReturnsMeta = () =>
  http.request<{ admin: boolean; shops: string[] }>("get", `${root}/meta`);
export const getReturnsJobs = (params: {
  month?: string;
  shop?: string;
  page: number;
}) =>
  http.request<{ items: ReturnsJob[]; total: number }>("get", `${root}/jobs`, {
    params
  });
export const getReturnsJob = (id: string) =>
  http.request<ReturnsJob>("get", `${root}/jobs/${id}`);
export const createReturnsJobs = (data: { month: string; shops: string[] }) =>
  http.request("post", `${root}/jobs`, { data });
export const resumeReturnsJob = (id: string) =>
  http.request("post", `${root}/jobs/${id}/resume`, {
    data: { confirm: true }
  });
export const sendReturnsJob = (id: string, allowPartial: boolean) =>
  http.request("post", `${root}/jobs/${id}/send`, {
    data: { confirm: true, allow_partial: allowPartial }
  });
export const getReturnsSettings = () =>
  http.request<ReturnsSettings>("get", `${root}/settings`);
export const getReturnsRecipientOptions = () =>
  http.request<{ names: string[] }>("get", `${root}/recipient-options`);
export const saveReturnsSettings = (data: ReturnsSettings) =>
  http.request<ReturnsSettings>("put", `${root}/settings`, {
    data: {
      shops: data.shops,
      digital_recipients: data.digital_recipients,
      activation_month: data.activation_month,
      send_enabled: data.send_enabled
    }
  });
export const downloadReturnsReport = (id: string) =>
  http.request<Blob>("get", `${root}/jobs/${id}/download`, {
    responseType: "blob"
  });
