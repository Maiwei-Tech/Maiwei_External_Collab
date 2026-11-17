import { http } from "@/utils/http";
import { getToken, formatToken } from "@/utils/auth";

export type TriggerType = "interval" | "cron";

export interface JobDefinition {
  job_id: string;
  name: string;
  module: string;
  /** 创建人:git 里首次引入该 job 的提交作者(GitHub 账号) */
  author: string;
  description: string;
  default_enabled: boolean;
  trigger_type: TriggerType;
  interval_minutes: number | null;
  cron_day: string | null;
  cron_day_of_week: string | null;
  cron_hour: number | null;
  cron_minute: number | null;
  run_on_startup: boolean;
  max_instances: number;
  coalesce: boolean;
  misfire_grace_time: number | null;
  risk_level: string;
  manual_trigger: boolean;
}

export interface JobSetting {
  job_id: string;
  enabled: boolean;
  trigger_type: TriggerType;
  interval_minutes: number | null;
  cron_day: string | null;
  cron_day_of_week: string | null;
  cron_hour: number | null;
  cron_minute: number | null;
  run_on_startup: boolean;
  saved: boolean;
  updated_by_id: number | null;
  updated_by_name: string | null;
  updated_at: string | null;
  extra: Record<string, any>;
}

export interface JobRuntime {
  registered: boolean;
  next_run_time: string | null;
}

export interface SchedulerJobRow {
  definition: JobDefinition;
  setting: JobSetting;
  runtime: JobRuntime;
}

export interface SchedulerSummary {
  process_role: string;
  scheduler_running_in_this_process: boolean;
  scheduler_alive: boolean;
  last_heartbeat: string | null;
  reload_interval_seconds: number;
}

export interface ProductOpsDiagnostics {
  source_product_count: number;
  state_total: number;
  state_empty: boolean;
  status_counts: Record<string, number>;
  baseline_pending_count: number;
  new_sku_count: number;
  ready_new_count: number;
  waiting_new_count: number;
  new_sku_sample: string[];
  next_queued_sku: string | null;
  latest_source_sku: string | null;
  latest_source_product_name: string | null;
}

export interface ProductOpsAutoImage {
  role: string;
  ok: boolean;
  filename: string;
  size: number;
  error: string | null;
  url: string | null;
}

export interface ProductOpsAutoImageSet {
  id: number;
  sku: string;
  version: number;
  drawdevHistoryId: number | null;
  source: "auto" | string;
  status: string;
  decision: string;
  inputSnapshot: Record<string, any>;
  prompts: Array<Record<string, any>>;
  images: ProductOpsAutoImage[];
  imagesOk: number;
  imagesTotal: number;
  decisionByName: string;
  decidedAt: string | null;
  errorMessage: string;
  createdAt: string | null;
  updatedAt: string | null;
}

export interface ProductOpsAutoImageHistoryResponse {
  items: ProductOpsAutoImageSet[];
  total: number;
  limit: number;
  offset: number;
}

export interface SchedulerJobsResponse {
  scheduler: SchedulerSummary;
  jobs: SchedulerJobRow[];
  product_ops: ProductOpsDiagnostics | null;
  product_ops_error: string | null;
}

export interface SchedulerJobRunLog {
  id: number;
  job_id: string;
  status: "running" | "success" | "failed" | string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  message: string;
  details: Record<string, any>;
}

export interface SchedulerJobRunsResponse {
  items: SchedulerJobRunLog[];
}

export interface JobSettingPayload {
  enabled: boolean;
  trigger_type: TriggerType;
  interval_minutes?: number | null;
  cron_day?: string | null;
  cron_day_of_week?: string | null;
  cron_hour?: number | null;
  cron_minute?: number | null;
  run_on_startup: boolean;
  extra?: Record<string, any>;
}

export const listSchedulerJobs = () =>
  http.request<SchedulerJobsResponse>("get", "/api/admin/scheduler/jobs");

export const updateSchedulerJob = (jobId: string, data: JobSettingPayload) =>
  http.request<{ ok: boolean; job_id: string }>(
    "put",
    `/api/admin/scheduler/jobs/${jobId}`,
    { data }
  );

/** 手动触发一次(仅 manual_trigger=true 的任务;后台执行,进度轮询 runs 接口)。 */
export const runSchedulerJobNow = (jobId: string) =>
  http.request<{ ok: boolean; job_id: string; run_id: number }>(
    "post",
    `/api/admin/scheduler/jobs/${jobId}/run`
  );

export const listSchedulerJobRuns = (
  jobId: string,
  params: { limit?: number } = {}
) =>
  http.request<SchedulerJobRunsResponse>(
    "get",
    `/api/admin/scheduler/jobs/${jobId}/runs`,
    { params }
  );

export const getProductOpsDiagnostics = () =>
  http.request<ProductOpsDiagnostics>(
    "get",
    "/api/admin/scheduler/product-ops/diagnostics"
  );

export const getProductOpsAutoImageHistory = (
  params: {
    limit?: number;
    offset?: number;
  } = {}
) =>
  http.request<ProductOpsAutoImageHistoryResponse>(
    "get",
    "/api/admin/scheduler/product-ops/auto-image-history",
    { params }
  );

// ── AI 出图执行队列(仅管理员) ───────────────────────────────────────
export type GenerationJobSource = "manual" | "auto" | string;
export type GenerationJobStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | string;

export interface GenerationJobItem {
  id: number;
  sku: string;
  source: GenerationJobSource;
  priority: number;
  status: GenerationJobStatus;
  position: number;
  requestedById: number | null;
  requestedByName: string;
  leaseOwner: string;
  leaseExpiresAt: string | null;
  attempts: number;
  errorMessage: string;
  createdAt: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  updatedAt: string | null;
}

export interface GenerationJobsSummary {
  statusCounts: Record<string, number>;
  sourceCounts: Record<string, number>;
  nextJobId: number | null;
  nextSku: string | null;
  runningJobId: number | null;
  runningSku: string | null;
}

export interface GenerationJobsResponse {
  rows: GenerationJobItem[];
  total: number;
  page: number;
  size: number;
  summary: GenerationJobsSummary;
}

export type AiGenerationQueueType = "product_ops" | "prompt_gen";

export interface AiGenerationJobItem {
  queueType: AiGenerationQueueType;
  id: number;
  business: string;
  taskType: string;
  taskName: string;
  target: string;
  source: GenerationJobSource;
  priority: number;
  status: GenerationJobStatus;
  position: number;
  requestedById: number | null;
  requestedByName: string;
  leaseOwner: string;
  leaseExpiresAt: string | null;
  attempts: number;
  errorMessage: string;
  createdAt: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  updatedAt: string | null;
}

export interface AiGenerationJobsSummary {
  statusCounts: Record<string, number>;
  sourceCounts: Record<string, number>;
  queueTypeCounts: Record<string, number>;
  nextQueueType: AiGenerationQueueType | null;
  nextJobId: number | null;
  nextLabel: string | null;
  runningQueueType: AiGenerationQueueType | null;
  runningJobId: number | null;
  runningLabel: string | null;
}

export interface AiGenerationJobsResponse {
  rows: AiGenerationJobItem[];
  total: number;
  page: number;
  size: number;
  positionScope: "business";
  summary: AiGenerationJobsSummary;
}

export interface ProductOpsBedUploadItem {
  id: number;
  sku: string;
  version: number;
  drawdevHistoryId: number | null;
  source: string;
  imageSetStatus: string;
  status: string;
  attempts: number;
  uploadedCount: number;
  totalCount: number;
  imagesOk: number;
  imagesTotal: number;
  error: string;
  leaseOwner: string;
  queuedAt: string | null;
  startedAt: string | null;
  finishedAt: string | null;
  leaseExpiresAt: string | null;
  createdAt: string | null;
  updatedAt: string | null;
}

export interface ProductOpsBedUploadSummary {
  statusCounts: Record<string, number>;
  sourceCounts: Record<string, number>;
  nextSetId: number | null;
  nextSku: string | null;
  runningSetId: number | null;
  runningSku: string | null;
}

export interface ProductOpsBedUploadQueueResponse {
  rows: ProductOpsBedUploadItem[];
  total: number;
  page: number;
  size: number;
  schemaReady: boolean;
  schemaError: string;
  summary: ProductOpsBedUploadSummary;
}

export const getProductOpsGenerationJobs = (
  params: {
    status?: string;
    source?: string;
    search?: string;
    page?: number;
    size?: number;
  } = {}
) =>
  http.request<GenerationJobsResponse>(
    "get",
    "/api/admin/scheduler/product-ops/generation-jobs",
    { params }
  );

export const getAiGenerationJobs = (
  params: {
    status?: string;
    source?: string;
    queueType?: AiGenerationQueueType;
    search?: string;
    page?: number;
    size?: number;
  } = {}
) =>
  http.request<AiGenerationJobsResponse>(
    "get",
    "/api/admin/scheduler/ai-generation-jobs",
    { params }
  );

export const cancelAiGenerationJob = (
  queueType: AiGenerationQueueType,
  jobId: number
) =>
  http.request<{
    ok: boolean;
    queueType: AiGenerationQueueType;
    id: number;
    status: string;
  }>("post", "/api/admin/scheduler/ai-generation-jobs/cancel", {
    data: { queueType, jobId }
  });

/** 取消出图任务:后端只放行 queued / 租约已过期的孤儿 running,其余 409。 */
export const getProductOpsBedUploadQueue = (
  params: {
    status?: string;
    source?: string;
    search?: string;
    page?: number;
    size?: number;
  } = {}
) =>
  http.request<ProductOpsBedUploadQueueResponse>(
    "get",
    "/api/admin/scheduler/product-ops/bed-upload-queue",
    { params }
  );

export const cancelProductOpsGenerationJob = (jobId: number) =>
  http.request<{ ok: boolean; id: number; status: string }>(
    "post",
    "/api/admin/scheduler/product-ops/generation-jobs/cancel",
    { data: { jobId } }
  );

// ── 作图队列(仅管理员) ──────────────────────────────────────────────
export interface QueueItem {
  sku: string;
  productName: string;
  status: string;
  latestSetId: number | null;
  autoQueuedAt: string | null;
  autoStartedAt: string | null;
  generationAttempts: number;
  lastError: string;
  createdAt: string | null;
  updatedAt: string | null;
}

export interface QueueListResponse {
  rows: QueueItem[];
  total: number;
  page: number;
  size: number;
}

export type QueueAction = "skip" | "stop" | "unskip" | "requeue";

export interface QueueActionResult {
  action: QueueAction;
  changed: number;
  ineligible: number;
  not_found: number;
}

export const getProductOpsQueue = (
  params: {
    status?: string;
    search?: string;
    page?: number;
    size?: number;
  } = {}
) =>
  http.request<QueueListResponse>(
    "get",
    "/api/admin/scheduler/product-ops/queue",
    { params }
  );

export const productOpsQueueAction = (body: {
  skus: string[];
  action: QueueAction;
}) =>
  http.request<QueueActionResult>(
    "post",
    "/api/admin/scheduler/product-ops/queue/action",
    { data: body }
  );

export async function loadSchedulerAdminImageBlob(url: string): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const resp = await fetch(url, { headers });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}
