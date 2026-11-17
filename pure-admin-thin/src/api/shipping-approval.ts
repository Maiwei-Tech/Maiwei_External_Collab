import { http } from "@/utils/http";

export type ShippingApprovalSource =
  | "merchandising"
  | "restock"
  | "stock_check";
export interface ApprovalStockLink {
  sku: string;
  msku: string;
  asin: string;
  fnsku: string;
}
export interface CheckedApprovalStockLink extends ApprovalStockLink {
  manual_fnsku_allowed: boolean;
  status: string;
}
export interface ApprovalOptions {
  ship_date: string;
  battery: string;
  transport_preference: string;
  lane: string;
  note: string;
  requirements: string;
  product_attribute: string;
  stock_links?: ApprovalStockLink[];
}
export interface ApprovalPlan {
  id: string;
  position: number;
  version: number;
  status: "draft" | "prepared" | "submitting" | "unknown" | "succeeded";
  file_hash: string;
  preview: ApprovalOptions & {
    transfer_note?: string;
    user_note?: string;
    store: string;
    country: string;
    warehouse: string;
    file_name: string;
    applicant: string;
    department_name: string;
    approval_name: string;
    lines: {
      sku: string;
      msku: string;
      fnsku: string;
      fnsku_source?: "manual" | "listing";
      quantity: number;
      name: string;
    }[];
  };
  result: {
    note?: string;
    instance_code?: string;
    serial_number?: string | null;
    failure_stage?: "create";
  };
}
export interface ApprovalBatch {
  id: string;
  source: ShippingApprovalSource;
  enabled: boolean;
  applicant: string;
  plan_date: string;
  product_attribute: string;
  plans: ApprovalPlan[];
}
const base = "/api/shipping-approval";
// getRandomValues also works on the portal's HTTP intranet deployment.
export function approvalRequestId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = [...bytes].map(b => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
export const createApprovalBatch = (
  source: ShippingApprovalSource,
  source_input: object,
  request_id: string
) =>
  http.request<ApprovalBatch>("post", `${base}/batches`, {
    data: { source, source_input, request_id }
  });
export const getApprovalBatch = (id: string, recordsOnly = false) =>
  http.request<ApprovalBatch>("get", `${base}/batches/${id}`, { params: { records_only: recordsOnly } });
export const checkApprovalStockLinks = (id: string) =>
  http.request<{ items: CheckedApprovalStockLink[] }>("post", `${base}/batches/${id}/stock-links`, { timeout: 180000 });
export const recentApprovalBatches = (params?: {
  source?: ShippingApprovalSource;
  submitted_only?: boolean;
  created_only?: boolean;
  recovery_only?: boolean;
  with_plans?: boolean;
}) =>
  http.request<
    { id: string; source: ShippingApprovalSource; created_at: string; plans?: ApprovalPlan[] }[]
  >("get", `${base}/batches`, { params });
export const previewApprovalBatch = (id: string, data: ApprovalOptions) =>
  http.request<ApprovalBatch>("post", `${base}/batches/${id}/preview`, {
    data,
    timeout: 180000
  });
export const executeApprovalPlan = (plan: ApprovalPlan, missingNote?: string) =>
  http.request<ApprovalPlan>("post", `${base}/plans/${plan.id}/execute`, {
    data: {
      version: plan.version,
      confirmed: true,
      missing_erp_note: missingNote
    },
    timeout: 180000
  });
export const recoverApprovalPlan = (id: string) =>
  http.request<ApprovalPlan>("post", `${base}/plans/${id}/recover`, {
    timeout: 90000
  });
export async function downloadApprovalPlan(plan: ApprovalPlan, recordsOnly = false) {
  const blob = await http.request<Blob>(
    "get",
    `${base}/plans/${plan.id}/file`,
    { responseType: "blob", params: { records_only: recordsOnly } }
  );
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = plan.preview.file_name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
