import { http } from "@/utils/http";

const BASE = "/api/fba-automation/admin/jobs";

export type AutomationStatus =
  | "REJECTED"
  | "QUEUED"
  | "RUNNING"
  | "WAITING_DATA"
  | "FAILED"
  | "PARTIAL_SUCCESS"
  | "NEEDS_RECONCILIATION"
  | "MANUAL_TAKEN_OVER"
  | "COMPLETED";
export type Artifact = {
  filename: string;
  sha256: string;
  bytes: number;
  url: string;
};
export type ManualRun = {
  runId: number;
  status: string;
  inboundPlanId: string | null;
  shipmentCodes: string[];
  warehouses: string[];
  confirmationNeedsReview?: boolean;
};
export type AutomationJob = {
  recordType?: "job" | "request";
  eventId?: string;
  jobId: string;
  clientId: string;
  serialNumber: string;
  shopName: string;
  vendor: string | null;
  status: AutomationStatus;
  step: string;
  attempt: number;
  runId: number | null;
  invoiceId: number | null;
  materialRequestId?: string | null;
  manualRun?: ManualRun | null;
  relatedManualRun?: ManualRun | null;
  manualInvoice?: { invoiceId: number; fbaCode: string } | null;
  shipmentCodes: string[];
  artifacts: {
    label?: Artifact;
    invoice?: Artifact;
    comments?: Record<string, string>;
    warehouses?: string[];
  };
  comments: Record<string, string>;
  error: { code: string; message: string } | null;
  originalError?: {
    code: string;
    message: string;
    step?: string;
    at: string;
  } | null;
  warnings: string[];
  allowedActions: string[];
  createdAt: string;
  updatedAt: string;
  heartbeatAt: string | null;
};
export type JobDetail = AutomationJob & {
  filename: string;
  planUrl: string;
  catalogReport?: {
    summary: string;
    nextStep: string;
    groups: {
      title: string;
      summary: string;
      count: number;
      instruction: string;
      items: { msku: string; asin?: string | null; what?: string }[];
    }[];
  } | null;
  approvalInitiator?: string | null;
  inputs: Record<string, any>;
  steps: {
    id: string;
    step_key: string;
    attempt: number;
    state: string;
    operation_id: string | null;
    created_at: string;
    updated_at: string;
  }[];
  events: {
    id: string;
    kind: string;
    message: string;
    catalogSummary?: string;
    created_at: string;
    notify_state: string;
    notify_attempts: number;
    detail: Record<string, any>;
  }[];
};
export const statusLabels: Record<AutomationStatus, string> = {
  REJECTED: "未接单",
  QUEUED: "排队中",
  RUNNING: "执行中",
  WAITING_DATA: "等待补资料",
  FAILED: "执行失败",
  PARTIAL_SUCCESS: "部分完成",
  NEEDS_RECONCILIATION: "待核实",
  MANUAL_TAKEN_OVER: "已转人工",
  COMPLETED: "已完成"
};
export const statusTones: Record<
  AutomationStatus,
  "neutral" | "brand" | "danger" | "warning" | "success"
> = {
  REJECTED: "warning",
  QUEUED: "neutral",
  RUNNING: "brand",
  WAITING_DATA: "warning",
  FAILED: "danger",
  PARTIAL_SUCCESS: "warning",
  NEEDS_RECONCILIATION: "warning",
  MANUAL_TAKEN_OVER: "neutral",
  COMPLETED: "success"
};
export const listAutomationJobs = (params: {
  page: number;
  pageSize: number;
  status?: string;
  serial?: string;
  shop?: string;
  start?: string;
  end?: string;
}) =>
  http.request<{ items: AutomationJob[]; total: number }>("get", BASE, {
    params
  });
export const getAutomationJob = (id: string) =>
  http.request<JobDetail>("get", BASE + "/" + id);
export type ProductProblems = {
  operationId: string | null;
  failedAt: string;
  source: "saved" | "amazon";
  summary: string;
  items: { msku: string; reasons: { code: string; reason: string }[] }[];
  note: string;
  nextStep: string;
};
export const getAutomationProductProblems = (id: string) =>
  http.request<ProductProblems>("get", BASE + "/" + id + "/product-problems", {
    timeout: 120000
  });
export const retryAutomationJob = (id: string) =>
  http.request<JobDetail>("post", BASE + "/" + id + "/retry");
export const forceManualAutomationJob = (id: string) =>
  http.request<JobDetail>("post", BASE + "/" + id + "/force-manual");
export const reconcileAutomationJob = (id: string) =>
  http.request<JobDetail>("post", BASE + "/" + id + "/reconcile", {
    timeout: 300000
  });
export const confirmAbsentAutomationJob = (
  id: string,
  checkId: string,
  target: "automatic" | "manual"
) =>
  http.request<JobDetail>("post", BASE + "/" + id + "/confirm-absent", {
    data: { checkId, confirmedAbsent: true, target },
    timeout: 300000
  });
export const downloadAutomationFile = (
  id: string,
  kind: "plan" | "label" | "invoice"
) =>
  http.request<Blob>("get", BASE + "/" + id + "/files/" + kind, {
    responseType: "blob"
  } as any);

export type SubmissionDetail = {
  requestId: string;
  eventId: string;
  serialNumber: string;
  shopName: string;
  vendor: string | null;
  filename: string;
  createdAt: string;
  error: { code: string; message: string };
  manualRunId: number | null;
  manualRun?: ManualRun | null;
  duplicateMskus?: { msku: string; rows: number[] }[];
  relatedUrl: string | null;
  relatedJobId?: string;
  allowedActions: string[];
  nextStep: string;
  notifyState: string;
};
export const getSubmission = (id: string) =>
  http.request<SubmissionDetail>(
    "get",
    "/api/fba-automation/admin/requests/" + id
  );

export function resubmitSubmission(eventId: string, file?: File) {
  const data = new FormData();
  if (file) data.append("file", file);
  return http.request<{ jobId: string; reused: boolean }>(
    "post",
    "/api/fba-automation/admin/requests/" + eventId + "/resubmit",
    file
      ? {
          data,
          headers: { "Content-Type": "multipart/form-data" },
          timeout: 120000
        }
      : { timeout: 120000 }
  );
}
