import { http } from "@/utils/http";

export type TaskStatus =
  | "pending_assignment"
  | "assigned"
  | "sourcing"
  | "pending_review"
  | "approved"
  | "rejected"
  | "failed"
  | "returned"
  | "needs_info"
  | "cancelled";
export type Scope =
  | "mine"
  | "created"
  | "all"
  | "review"
  | "revision"
  | "references"
  | "registration";
export type Requirements = Record<string, unknown>;
export interface RegistrationCorrectionData {
  version: number;
  product_name: string;
  requirements: Requirements;
  candidate?: Candidate;
}
export interface CancelledProductData {
  version: number;
  product_name: string;
  requirements: Requirements;
  candidate: Candidate;
}
export interface Staff {
  id: number;
  name: string;
}
export interface Meta {
  user_id: number;
  can_manage: boolean;
  can_import: boolean;
  can_source: boolean;
  can_preview_staff?: boolean;
  preview_staff?: Staff[];
  coordinator_name: string;
  staff: Staff[];
  reference: { title: string; effective_date: string; url: string };
}
export interface SourceData {
  lingxing_status?: "uploaded" | "not_uploaded" | "unknown";
  match_state?: string;
  product_name?: string;
  developer?: string;
  main_image_url?: string;
  purchase_notes?: string;
  supplier_name?: string;
  supplier_url?: string;
  purchase_url?: string;
  competitor_asin?: string;
  amazon_refs?: unknown;
  package_length_cm?: number;
  package_width_cm?: number;
  package_height_cm?: number;
  gross_weight_g?: number;
  unit_price?: number | null;
  unit_price_with_tax?: number | null;
  purchase_cost?: number | null;
}
export interface ProcurementComponent {
  product_name: string;
  supplier_name?: string;
  platform?: string;
  url?: string;
  sku_spec?: string;
  quantity: number;
  product_price?: number | null;
  moq?: number | null;
  lead_days?: number | null;
}
export interface Candidate {
  components?: ProcurementComponent[];
  id?: number;
  supplier_name?: string;
  platform?: string;
  url?: string;
  sku_spec?: string;
  price?: number | null;
  product_price?: number | null;
  purchase_freight?: number | null;
  currency?: string;
  moq?: number | null;
  lead_days?: number | null;
  product_length_cm?: number | null;
  product_width_cm?: number | null;
  product_height_cm?: number | null;
  net_weight_g?: number | null;
  package_length_cm?: number | null;
  package_width_cm?: number | null;
  package_height_cm?: number | null;
  gross_weight_g?: number | null;
  measure_source?: string;
  notes?: string;
  evidence_asset_ids?: number[];
  photo_asset_ids?: number[];
}
export interface Asset {
  id: number;
  filename: string;
  size: number;
  mime: string;
  kind: string;
  can_delete?: boolean;
  is_historical?: boolean;
}
export interface TaskEvent {
  id: number;
  action: string;
  actor_name?: string;
  created_at: string;
  note?: string;
  snapshot?: Record<string, unknown>;
}
export interface Task {
  uploaded_at?: string | null;
  workflow_version?: number;
  read_only?: boolean;
  lingxing_status?: "uploaded" | "not_uploaded" | "unknown";
  registration_status?: string;
  id: number;
  version: number;
  sku: string;
  product_name: string;
  status: TaskStatus;
  requester_id: number;
  requester_name: string;
  reviewer_id?: number | null;
  reviewer_name?: string | null;
  assignee_id: number | null;
  assignee_name: string | null;
  due_date: string | null;
  created_at: string;
  updated_at: string;
  requirements: Requirements;
  source_data: SourceData | null;
  image_asset_id: number | null;
  writeback_status: string | null;
  writeback_message?: string;
  can_retry_writeback?: boolean;
  can_assign?: boolean;
  can_cancel?: boolean;
  cancellation?: {
    reason: string;
    actor_id: number | null;
    actor_name: string | null;
    created_at: string;
  } | null;
}
export interface ProfitEstimate {
  country: string;
  supported: boolean;
  basis_note?: string;
  currency: string;
  rate?: number | null;
  rates?: Record<string, number | null>;
  first_leg_basis?: {
    unit_price: number | null;
    source: string;
    samples: number;
    start?: string;
    end?: string;
    message?: string;
  };
  commission_source?: string;
  chargeable_kg?: number | null;
  first_leg_cny?: number | null;
  deductions?: Record<string, number | null>;
  deduction_sources?: Record<string, string>;
  missing: string[];
  total_cost: number | null;
  profit: number | null;
  margin: number | null;
  roi: number | null;
}
export interface TaskDetail extends Task {
  procurement_parent_id?: number | null;
  procurement_children?: {
    id: number;
    sku: string;
    product_name: string;
    status: TaskStatus;
    registration_message: string;
  }[];
  is_reference?: boolean;
  can_forward_reference?: boolean;
  can_edit_cancelled_product?: boolean;
  profit?: ProfitEstimate | null;
  review_notification?: {
    status: string;
    message: string;
    recipient_name?: string;
    message_id?: string | null;
  } | null;
  archive?: ArchiveState | null;
  registration?: {
    id: number;
    status: string;
    message: string;
    purchaser_name?: string | null;
    supplier_moq_default?: {
      value: number;
      source: string;
      label: string;
    } | null;
    purchase_freight_default?: {
      value: number;
      source: string;
      label: string;
    } | null;
    entry_mode?: "sourcing" | "direct";
    can_retry?: boolean;
    can_correct?: boolean;
    can_skip_risk?: boolean;
    can_direct_register?: boolean;
    reference_review?: ReferenceReviewState;
    direct_registration_block_reason?: string;
    direct_registration?: {
      actor_name: string;
      actor_role: "admin" | "requester";
      reason: string;
      confirmed_at: string;
      skipped_steps: string[];
    } | null;
    risk_waiver?: {
      actor_name: string;
      reason: string;
      confirmed_at: string;
    } | null;
    correction_block_reason?: string;
    supplier_identity_locked?: boolean;
    category_options?: string[];
    correction?: Omit<RegistrationCorrectionData, "version"> | null;
    attempts?: number;
    start_at?: string | null;
    can_clear_intent?: boolean;
    steps?: { key: string; label: string; status: string; message: string }[];
    created_at: string;
    updated_at: string;
  } | null;
  current_source_data?: SourceData | null;
  candidates: Candidate[];
  assets: Asset[];
  events: TaskEvent[];
  can_edit_requirements: boolean;
  requirements_edit_block_reason?: string;
  requirement_category_options?: string[];
  can_edit_assets?: boolean;
  can_source: boolean;
  can_review: boolean;
  can_revoke: boolean;
  can_withdraw_requirements?: boolean;
  can_withdraw_submission?: boolean;
  outcome?: "found" | "not_found" | null;
  selected_candidate_id?: number | null;
  reason_code?: string | null;
  reason?: string | null;
}
export interface Page<T> {
  items: T[];
  total: number;
}
export interface TaskPage extends Page<Task> {
  counts: Partial<Record<TaskStatus, number>>;
}
export interface PersonalWorkSummary {
  user_id: number;
  today: string;
  month: string;
  counts: Record<TaskStatus, number>;
  approved_today: number;
  approved_month: number;
}
export interface TaskQuery {
  scope: Scope;
  preview_user_id?: number;
  status?: string;
  q?: string;
  assignee_id?: number;
  page: number;
  page_size: number;
}
export interface ImportRow {
  jingpu_api_direct?: number;
  reference?: ImportComponentReference | null;
  parent_skus?: string[];
  component_references?: ImportComponentReference[];
  direct_role?: "single" | "component" | "combo";
  can_edit?: boolean;
  edit_version?: number;
  registration?: {
    status: string;
    reference_review?: ReferenceReviewState | null;
    message?: string;
    next_attempt_at?: string;
    product_id?: number;
    verified?: boolean;
    steps?: { key: string; label: string; status: string; message: string }[];
  } | null;
  sheet_name?: string;
  excel_row_number?: number;
  workflow_version?: number;
  warnings?: string[];
  image_asset_ids?: number[];
  result?: ImportRowResult | null;
  row_number: number;
  sku: string;
  product_name: string;
  requirements: Requirements;
  errors: string[];
  duplicate: boolean;
  source_data: SourceData | null;
  image_asset_id: number | null;
}
export interface ImportWorksheet {
  index: number;
  name: string;
  active: boolean;
}
export interface ImportIssue {
  message: string;
  fields: string[];
}
export interface ImportComposition {
  product_type: "single" | "combo";
  components: { sku: string; quantity: number; existing?: boolean }[];
}
export interface ImportComponentReference {
  sku: string;
  product_id: string;
  product_name: string;
  product_price: string | null;
  purchase_freight: string | null;
  purchase_cost: string | null;
  cost_issue: string;
  verified_at: string;
}
export interface ImportPrecheck {
  batch_id: number;
  fingerprint: string;
  ready: number;
  blocked: number;
  note: string;
  rows: {
    row_number: number;
    sku: string;
    status: "ready" | "blocked" | "processed" | "referenced";
    issues: ImportIssue[];
    preview: Record<string, unknown> & {
      components: { sku: string; quantity: number }[];
      image_asset_ids: number[];
    };
  }[];
}
export interface ImportRowResult {
  status: "pending" | "created" | "skipped" | "referenced";
  task_id?: number;
  reason?: string;
}
export interface ImportReceipt {
  direct_mode?: "standard" | "jingpu";
  referenced?: number;
  uploaded_at?: string | null;
  confirmed_at?: string | null;
  notifications?: ImportNotification[];
  entry_mode?: "sourcing" | "direct";
  archive?: ArchiveState | null;
  status: string;
  created: number;
  skipped: number;
  pending: number;
  task_ids: number[];
  results: (ImportRowResult & { row_number: number; sku: string })[];
}
export interface ImportNotification {
  id: number;
  status: string;
  message: string;
  recipient_name?: string;
  count?: number;
  uploaded_at?: string | null;
  confirmed_at?: string | null;
  sent_at?: string | null;
  message_id?: string | null;
  can_retry: boolean;
}
export interface ImportPreview {
  category_options?: string[];
  id: number;
  filename: string;
  status: string;
  receipt: ImportReceipt;
  rows: ImportRow[];
  counts: Record<string, number>;
}
export interface ImportHistory {
  id: number;
  receipt: ImportReceipt;
  filename?: string;
  created_at?: string;
  status?: string;
  confirmed_at?: string | null;
  row_count: number;
}
export interface Performance {
  daily?: { date: string; user_id: number; approved_count: number }[];
  items: {
    user_id: number;
    name: string;
    approved_today: number;
    approved_month: number;
    workload: number;
    pending_review: number;
    failed_month: number;
  }[];
  details: {
    task_id: number;
    sku: string;
    product_name: string;
    user_id: number;
    name: string;
    approved_at: string;
    revoked_at: string | null;
  }[];
  totals: Record<string, number>;
}
export type AssignmentOutcome =
  | "approved"
  | "cancelled"
  | "in_progress"
  | "rejected"
  | "failed"
  | "direct"
  | "other";
export type AssignmentTotals = Record<AssignmentOutcome | "assigned", number>;
export interface AssignmentProgress {
  week_start: string;
  week_end: string;
  as_of: string;
  assignee_id: number | null;
  totals: AssignmentTotals;
  daily: (AssignmentTotals & { date: string })[];
  people: (AssignmentTotals & { user_id: number | null; name: string })[];
  tasks: {
    task_id: number;
    sku: string;
    product_name: string;
    assigned_at: string;
    assigned_date: string;
    user_id: number | null;
    name: string;
    current_assignee_name: string;
    status: TaskStatus;
    workflow_version: number;
    outcome: AssignmentOutcome;
  }[];
  basis: string;
}
export const getAssignmentProgress = (
  weekStart: string,
  assigneeId?: number,
  signal?: AbortSignal
) =>
  http.request<AssignmentProgress>("get", `${base}/assignment-progress`, {
    params: { week_start: weekStart, assignee_id: assigneeId },
    signal
  });
export interface Assignment {
  assignee_id: number;
  due_date?: string | null;
  reason?: string;
}
export interface Submission {
  version: number;
  outcome: "found" | "not_found";
  candidate_id?: number;
  reason_code?: string;
  reason?: string;
}
export interface ArchiveState {
  batch_id: number;
  status: string;
  message: string;
  can_retry: boolean;
  paths: {
    workbook: string;
    working_images: string;
    daily_images: string;
    shared_images: string;
  };
}
const base = "/api/supply-chain";
export const retryImportNotification = (batchId: number, eventId: number) =>
  http.request<ImportReceipt>(
    "post",
    `${base}/imports/${batchId}/notifications/${eventId}/retry`,
    { timeout: 120000 }
  );
export const retryArchive = (batchId: number) =>
  http.request<ImportReceipt>(
    "post",
    `${base}/imports/${batchId}/archive/retry`
  );
export const getProductTemplate = (
  signal?: AbortSignal,
  mode: "sourcing" | "direct" = "sourcing",
  businessLine?: "jingpu" | "puhuo"
) =>
  http.request<Blob>("get", `${base}/template`, {
    params: { mode, business_line: businessLine },
    responseType: "blob",
    signal
  });
export const getMeta = (signal?: AbortSignal) =>
  http.request<Meta>("get", `${base}/meta`, { signal });
export const forwardReference = (
  id: number,
  data: {
    version: number;
    recipient_ids: number[];
    note: string;
  }
) =>
  http.request<{ forwarded: number; already_forwarded: number }>(
    "post",
    `${base}/tasks/${id}/forward-reference`,
    { data }
  );
export const getPersonalSummary = (
  previewUserId?: number,
  signal?: AbortSignal
) =>
  http.request<PersonalWorkSummary>("get", `${base}/my-summary`, {
    signal,
    params:
      previewUserId === undefined
        ? undefined
        : { preview_user_id: previewUserId }
  });
export const getTasks = (params: TaskQuery, signal?: AbortSignal) =>
  http.request<TaskPage>("get", `${base}/tasks`, { params, signal });
export const getTask = (
  id: number,
  signal?: AbortSignal,
  previewUserId?: number
) =>
  http.request<TaskDetail>("get", `${base}/tasks/${id}`, {
    signal,
    params:
      previewUserId === undefined
        ? undefined
        : { preview_user_id: previewUserId }
  });
export const getImports = (
  page: number,
  pageSize: number,
  signal?: AbortSignal,
  entryMode?: "sourcing" | "direct",
  directMode?: "standard" | "jingpu"
) =>
  http.request<Page<ImportHistory>>("get", `${base}/imports`, {
    params: {
      page,
      page_size: pageSize,
      entry_mode: entryMode,
      ...(directMode ? { direct_mode: directMode } : {})
    },
    signal
  });
export const getImport = (id: number, signal?: AbortSignal) =>
  http.request<ImportPreview>("get", `${base}/imports/${id}`, { signal });
export const editImportRow = (
  id: number,
  row: number,
  data: {
    version: number;
    sku?: string;
    product_name: string;
    requirements: Requirements;
    composition?: ImportComposition;
  }
) =>
  http.request<ImportPreview>("put", `${base}/imports/${id}/rows/${row}`, {
    data
  });
export const cancelImport = (id: number) =>
  http.request<ImportReceipt>("post", `${base}/imports/${id}/cancel`);
export const keepDuplicateImportRow = (
  id: number,
  row: number,
  version: number
) =>
  http.request<ImportPreview>(
    "post",
    `${base}/imports/${id}/rows/${row}/keep-duplicate`,
    { data: { version } }
  );
export function getImportWorksheets(file: File, signal?: AbortSignal) {
  const data = new FormData();
  data.append("file", file);
  return http.request<{ worksheets: ImportWorksheet[] }>(
    "post",
    `${base}/imports/worksheets`,
    {
      data,
      signal,
      timeout: 120000,
      headers: { "Content-Type": "multipart/form-data" }
    }
  );
}
export function previewImport(
  file: File,
  defaults: {
    country?: string;
    sale_price?: number;
    shipping_mode?: string;
    entry_mode?: "sourcing" | "direct";
    direct_mode?: "standard" | "jingpu";
    supplier_moq?: number;
    product_measurements_confirmed?: boolean;
    sheet_index?: number;
  },
  signal?: AbortSignal
) {
  const data = new FormData();
  data.append("file", file);
  data.append("defaults", JSON.stringify(defaults));
  return http.request<ImportPreview>("post", `${base}/imports/preview`, {
    data,
    signal,
    timeout: 120000,
    headers: { "Content-Type": "multipart/form-data" }
  });
}
export const precheckImport = (id: number, signal?: AbortSignal) =>
  http.request<ImportPrecheck>("post", `${base}/imports/${id}/precheck`, {
    signal
  });
export const refreshImportComponents = (id: number) =>
  http.request<ImportPreview>(
    "post",
    `${base}/imports/${id}/refresh-components`,
    { timeout: 120000 }
  );
export const lookupImportComponent = (
  id: number,
  sku: string,
  signal?: AbortSignal
) =>
  http.request<ImportComponentReference>(
    "get",
    `${base}/imports/${id}/components/lookup`,
    { params: { sku }, signal }
  );
export const mergeIdenticalImportRows = (
  id: number,
  row: number,
  version: number
) =>
  http.request<ImportPreview>(
    "post",
    `${base}/imports/${id}/rows/${row}/merge-identical`,
    { data: { version } }
  );
export const confirmImport = (
  id: number,
  rowNumbers: number[],
  fingerprint?: string
) =>
  http.request<ImportReceipt>("post", `${base}/imports/${id}/confirm`, {
    data: {
      row_numbers: rowNumbers,
      ...(fingerprint ? { precheck_fingerprint: fingerprint } : {})
    },
    timeout: 120000
  });
export const assignTask = (
  id: number,
  data: Assignment & { version: number }
) => http.request<TaskDetail>("post", `${base}/tasks/${id}/assign`, { data });
export const assignBatch = (
  data: Assignment & { items: { id: number; version: number }[] }
) =>
  http.request<{ assigned: number }>("post", `${base}/tasks/assign-batch`, {
    data,
    timeout: 60000
  });
export const startTask = (id: number, version: number) =>
  http.request<TaskDetail>("post", `${base}/tasks/${id}/start`, {
    data: { version }
  });
export const saveRequirements = (
  id: number,
  data: { version: number; product_name: string; requirements: Requirements }
) =>
  http.request<TaskDetail>("put", `${base}/tasks/${id}/requirements`, { data });
export const resubmitTask = (id: number, version: number) =>
  http.request<TaskDetail>("post", `${base}/tasks/${id}/resubmit`, {
    data: { version }
  });
export const saveCandidate = (
  id: number,
  data: { version: number; candidate: Candidate }
) => http.request<TaskDetail>("put", `${base}/tasks/${id}/candidate`, { data });
export const previewCancelledProduct = (
  id: number,
  data: CancelledProductData,
  signal?: AbortSignal
) =>
  http.request<{ profit: ProfitEstimate }>(
    "post",
    `${base}/tasks/${id}/cancelled-product/preview`,
    { data, signal }
  );
export const saveCancelledProduct = (id: number, data: CancelledProductData) =>
  http.request<TaskDetail>("put", `${base}/tasks/${id}/cancelled-product`, {
    data
  });
export function uploadAssets(id: number, files: File[], version: number) {
  const data = new FormData();
  data.append("version", String(version));
  files.forEach(file => data.append("files", file));
  return http.request<{ assets: Asset[]; version: number }>(
    "post",
    `${base}/tasks/${id}/assets`,
    {
      data,
      timeout: 120000,
      headers: { "Content-Type": "multipart/form-data" }
    }
  );
}
export const deleteAsset = (taskId: number, assetId: number, version: number) =>
  http.request<TaskDetail>(
    "delete",
    `${base}/tasks/${taskId}/assets/${assetId}`,
    { data: { version } }
  );
export const getAsset = (id: number, signal?: AbortSignal) =>
  http.request<Blob>("get", `${base}/assets/${id}`, {
    responseType: "blob",
    signal,
    timeout: 60000
  });
export const submitTask = (id: number, data: Submission) =>
  http.request<TaskDetail>("post", `${base}/tasks/${id}/submit`, { data });
export const reviewTask = (
  id: number,
  data: {
    version: number;
    decision:
      | "approve"
      | "reject"
      | "return"
      | "return_to_operator"
      | "close_failed";
    reason?: string;
  }
) =>
  http.request<TaskDetail>("post", `${base}/tasks/${id}/review`, {
    data,
    timeout: 60000
  });
export const reasonAction = (
  id: number,
  action: "return-to-operator" | "cancel" | "revoke" | "withdraw",
  data: { version: number; reason: string }
) =>
  http.request<TaskDetail>("post", `${base}/tasks/${id}/${action}`, { data });
export function returnWithImages(
  id: number,
  version: number,
  reason: string,
  files: File[]
) {
  if (!files.length)
    return reasonAction(id, "return-to-operator", { version, reason });
  const data = new FormData();
  data.append("version", String(version));
  data.append("reason", reason);
  files.forEach(file => data.append("files", file));
  return http.request<TaskDetail>(
    "post",
    `${base}/tasks/${id}/return-to-operator/images`,
    {
      data,
      timeout: 120000,
      headers: { "Content-Type": "multipart/form-data" }
    }
  );
}
export const retryWriteback = (id: number, version: number) =>
  http.request<TaskDetail>("post", `${base}/tasks/${id}/writeback`, {
    data: { version },
    timeout: 60000
  });
export const retryRegistration = (id: number, version: number) =>
  http.request<TaskDetail>("post", `${base}/tasks/${id}/registration/retry`, {
    data: { version }
  });
export const directRegisterProduct = (
  id: number,
  data: { version: number; job_id: number; reason: string; acknowledged: true }
) =>
  http.request<TaskDetail>("post", `${base}/tasks/${id}/registration/direct`, {
    data
  });
export const skipRegistrationRisk = (
  id: number,
  data: { version: number; job_id: number; reason: string; acknowledged: true }
) =>
  http.request<TaskDetail>(
    "post",
    `${base}/tasks/${id}/registration/skip-risk`,
    { data }
  );
export async function getRegistrationExport(
  id: number,
  signal?: AbortSignal,
  previewUserId?: number
) {
  let disposition = "";
  let blob: Blob;
  try {
    blob = await http.request<Blob>(
      "get",
      `${base}/tasks/${id}/registration/export.xlsx`,
      {
        responseType: "blob",
        signal,
        params: { preview_user_id: previewUserId },
        timeout: 120000
      },
      {
        beforeResponseCallback: response => {
          disposition = String(response.headers["content-disposition"] || "");
        }
      }
    );
  } catch (error) {
    const body = (error as { response?: { data?: unknown } })?.response?.data;
    if (body instanceof Blob && body.size < 65536) {
      let detail: unknown;
      try {
        detail = JSON.parse(await body.text()).detail;
      } catch {
        /* Keep the original network error for non-JSON responses. */
      }
      if (typeof detail === "string") throw new Error(detail);
    }
    throw error;
  }
  if (
    !blob.size ||
    ![
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      "application/octet-stream"
    ].includes(blob.type.split(";")[0])
  )
    throw new Error("未收到有效的 Excel 文件，请重试下载");
  const utf8 = disposition.match(/filename\*=UTF-8''([^;]+)/i);
  const plain = disposition.match(/filename="?([^";]+)"?/i);
  let filename = plain?.[1] || `领星最终录入资料-${id}.xlsx`;
  if (utf8?.[1]) {
    try {
      filename = decodeURIComponent(utf8[1]);
    } catch {
      /* A malformed optional header does not invalidate the workbook. */
    }
  }
  filename = filename.replace(/[\\/:*?"<>|\x00-\x1f]/g, "_").trim();
  if (!/\.xlsx$/i.test(filename)) filename = `领星最终录入资料-${id}.xlsx`;
  return { blob, filename };
}
export const correctRegistration = (
  id: number,
  data: RegistrationCorrectionData
) =>
  http.request<TaskDetail>(
    "post",
    `${base}/tasks/${id}/registration/correction`,
    {
      data
    }
  );
// 主管人工去领星核对过「确实没有」，才解除已发送标记。这是 verification_required
// 唯一的出口，系统自己永远不解。
export const confirmRegistrationAbsent = (
  id: number,
  version: number,
  reason: string
) =>
  http.request<TaskDetail>(
    "post",
    `${base}/tasks/${id}/registration/confirm-absent`,
    { data: { version, reason } }
  );
export const getPerformance = (month: string, signal?: AbortSignal) =>
  http.request<Performance>("get", `${base}/performance`, {
    params: { month },
    signal
  });
export const getReference = (signal?: AbortSignal) =>
  http.request<Blob>("get", `${base}/reference`, {
    responseType: "blob",
    signal,
    timeout: 60000
  });

export interface ReferenceReviewState {
  id?: number | null;
  status?: string | null;
  reviewer_names: string[];
  can_request?: boolean;
}
export interface ReferenceReviewDetail {
  id: number;
  version: number;
  task_id: number;
  task_version: number;
  sku: string;
  product_name: string;
  requester_name: string;
  reviewer_names: string[];
  status: string;
  matches: { sku: string; asin: string; site: string; owner_name: string }[];
  image_asset_ids: number[];
  can_decide: boolean;
  created_at: string;
  decided_at?: string;
  decided_by_name?: string;
  note?: string;
  registration_status: string;
  registration_message: string;
}
export const requestReferenceReview = (
  id: number,
  version: number,
  job_id: number
) =>
  http.request<ReferenceReviewDetail>(
    "post",
    `${base}/tasks/${id}/reference-review`,
    {
      data: { version, job_id }
    }
  );
export const getReferenceReview = (id: number, signal?: AbortSignal) =>
  http.request<ReferenceReviewDetail>(
    "get",
    `${base}/reference-reviews/${id}`,
    { signal }
  );
export const decideReferenceReview = (
  id: number,
  data: {
    version: number;
    task_version: number;
    decision: "approve" | "reject";
    note: string;
  }
) =>
  http.request<ReferenceReviewDetail>(
    "post",
    `${base}/reference-reviews/${id}/decision`,
    { data }
  );
export const getReferenceReviewAsset = (
  rid: number,
  aid: number,
  signal?: AbortSignal
) =>
  http.request<Blob>("get", `${base}/reference-reviews/${rid}/assets/${aid}`, {
    responseType: "blob",
    signal
  });
