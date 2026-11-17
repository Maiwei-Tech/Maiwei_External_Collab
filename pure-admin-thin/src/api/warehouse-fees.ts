import { http } from "@/utils/http";
const base = "/api/warehouse-fees";
export const feeLineSource = (id: number) =>
  http.request<{
    sheet: string;
    sourceRow: number;
    source: { values: unknown[]; formulas: Record<string, string> };
  }>("get", `${base}/lines/${id}/source`);
export const feeAdjustments = (id: string) =>
  http.request<{
    items: {
      lineId: number;
      actorId: number;
      createdAt: string;
      reason: string;
      before: object;
      after: object;
    }[];
  }>("get", `${base}/imports/${id}/adjustments`);
export interface FeeLine {
  id: number;
  batchId: string;
  month: string;
  project: string;
  grain: string;
  feeType: string;
  feeName: string;
  sku: string;
  group: string;
  owner: string;
  warehouse: string;
  documentNo: string;
  businessDate: string;
  quantity: string | null;
  amount: string | null;
  unitAmount: string | null;
  sheet: string;
  sourceRow: number;
}
export interface FeeSummary {
  declaredTotal: string | null;
  skuTotal: string;
  groupTotal: string | null;
  balanced: boolean;
  blockingErrors: number;
  warningCount: number;
  skuCount: number;
  lineCount: number;
  issueDetailsTruncated: boolean;
  byType: {
    type: string;
    name: string;
    skuAmount: string;
    groupAmount: string;
    difference: string | null;
  }[];
}
export interface FeeBatch {
  sourceRestored?: boolean;
  id: string;
  month: string;
  project: string;
  filename: string;
  status: string;
  version: number;
  createdBy: string;
  createdAt: string;
  confirmedAt: string | null;
  summary: FeeSummary;
  issues: { sheet: string; row: number; message: string; severity: string }[];
}
export interface FeeDashboard {
  scopeNote?: string;
  missingAmounts?: number;
  warnings?: string[];
  total: string;
  inbound: string;
  outbound: string;
  storage: string;
  skuCount: number;
  byType: {
    type: string;
    name: string;
    amount: string;
    quantity: string | null;
    unitAmount: string | null;
    previousAmount: string | null;
    changeAmount: string | null;
    previousQuantity: string | null;
    quantityImpact: string | null;
    unitImpact: string | null;
  }[];
  previousMonth: string;
  hasPrevious: boolean;
  groups: { name: string; amount: string }[];
  trend: { month: string; amount: string }[];
  months: string[];
  projects: string[];
}
export const feePermissions = () =>
  http.request<{
    canManage: boolean;
    types: Record<string, string>;
    scope: "self" | "team" | "all";
    scopeLabel: string;
  }>("get", `${base}/permissions`);
export const feeDashboard = (params: object) =>
  http.request<FeeDashboard>("get", `${base}/dashboard`, { params });
export const feeLines = (params: object) =>
  http.request<{
    items: FeeLine[];
    total: number;
    amount: string | null;
    missingAmounts: number;
  }>("get", `${base}/lines`, { params });
export const feeImports = () =>
  http.request<{ items: FeeBatch[] }>("get", `${base}/imports`);
export const feeImportDetail = (id: string) =>
  http.request<FeeBatch>("get", `${base}/imports/${id}`);
export const feeUpload = (data: FormData) =>
  http.request<FeeBatch>("post", `${base}/imports`, {
    data,
    timeout: 180000,
    headers: { "Content-Type": undefined }
  });
export const feeConfirm = (row: FeeBatch, acknowledge: boolean) =>
  http.request<FeeBatch>("post", `${base}/imports/${row.id}/confirm`, {
    data: { version: row.version, acknowledge }
  });
export const feeAdjust = (batch: FeeBatch, line: number, data: object) =>
  http.request<FeeBatch>("put", `${base}/imports/${batch.id}/lines/${line}`, {
    data: { ...data, version: batch.version }
  });
export const feeDownload = (endpoint: string, params = {}) =>
  http.request<Blob>("get", `${base}/${endpoint}`, {
    params,
    responseType: "blob",
    timeout: 180000
  });
