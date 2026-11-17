import { http } from "@/utils/http";

const base = "/api/procurement-clearance";
export interface ClearanceResult {
  canEdit?: boolean;
  ownerName?: string;
  openFeedbackCount?: number;
  id: string;
  createdAt: string;
  status: "draft" | "processing" | "succeeded" | "failed";
  step: number;
  taskProgress?: { total: number; submitted: number } | null;
  inventoryName: string;
  pricesName: string;
  error: string;
  summary: {
    liveInventory?: {
      processingMonth: string;
      queriedAt: string;
      startedAt: string;
      source: string;
      warehouseRows: Record<string, number>;
    };
    extensionPeriod?: {
      defaultDate: string;
      overrides: Record<string, string>;
      savedAt: string;
    };
    priceFiles?: Partial<
      Record<
        "multi" | "amazon",
        {
          name: string;
          uploadedAt: string;
          inheritedFromDaily?: boolean;
          sourceVersion?: string;
        }
      >
    >;
    returnSupply?: { id: string; name: string; uploadedAt: string };
    approvals?: Partial<Record<ApprovalKind, ApprovalState>>;
    transfer?: TransferFiles;
    disposal?: {
      id: string;
      generatedAt: string;
      withoutReturn: boolean;
      files: { key: string; name: string; rows: number }[];
    };
    savedAt?: string;
    filterRule?: string;
    groupRule?: string;
    inputRows: number;
    retainedRows: number;
    removedRows: number;
    childRows: number;
    missingPriceRows: number;
    unresolvedGroupRows: number;
  };
  issuesCount: number;
  files: {
    key: string;
    name: string;
    rows: number;
    sheets: { name: string; rows: number }[];
  }[];
}
export interface ClearanceRow {
  [key: string]: string | number | boolean | string[] | null;
  SKU: string;
  品名: string;
  组别: string;
  parents: string[];
  issues: string[];
}
export const convertClearance = (data: FormData) =>
  http.request<ClearanceResult>("post", `${base}/conversions`, {
    data,
    headers: { "Content-Type": undefined },
    timeout: 900000
  });
export const previewClearance = (
  id: string,
  file: string,
  sheet: string,
  page: number
) =>
  http.request<{ headers: string[]; total: number; items: ClearanceRow[] }>(
    "get",
    `${base}/conversions/${id}/preview`,
    { params: { file, sheet, page, page_size: 20 } }
  );
export const downloadClearance = (id: string, key: string) =>
  http.request<{ url: string }>(
    "post",
    `${base}/conversions/${id}/download-ticket`,
    {
      params: { key },
      timeout: 120000
    }
  );
export const clearanceHistory = (page: number) =>
  http.request<{ total: number; items: ClearanceResult[] }>(
    "get",
    `${base}/conversions`,
    {
      params: { page, page_size: 10 }
    }
  );
export const clearanceDetail = (id: string) =>
  http.request<ClearanceResult>("get", `${base}/conversions/${id}`);

export interface PlanTask {
  groups?: string[];
  returnNote?: { note: string; at: string } | null;
  openFeedbackCount: number;
  feedback: AssignmentFeedback[];
  id: string;
  conversionId: string;
  file: string;
  group: string;
  name: string;
  createdAt: string;
  userId: number;
  status: string;
  filled: number;
  total: number;
  notification: string;
  notificationNote: string;
}
export interface ReviewFile {
  openProductExceptions?: number;
  missingPlanRows?: number;
  planChanges?: {
    rowId: string;
    sku: string;
    before: string;
    after: string;
    name: string;
    note: string;
    at: string;
  }[];
  feedback: AssignmentFeedback[];
  key: string;
  name: string;
  rows: number;
  version: number;
  status: string;
  source: string;
  uploadName: string;
  groups: {
    group: string;
    rows: number;
    rowIds?: string[];
    items?: {
      rowId: string;
      sku: string;
      product: string;
      warehouse: string;
    }[];
    skus?: string[];
    userIds: number[];
    name: string;
    error: string;
  }[];
  tasks: PlanTask[];
  events: { at: string; userId: number; action: string }[];
}
export interface WorkflowState {
  disposalAmountConfirmed: boolean;
  id: string;
  files: ReviewFile[];
  allSubmitted: boolean;
  ready: boolean;
  notificationWarning: string;
}
export interface AssignmentFeedback {
  id: string;
  rowIds: string[];
  skus: string[];
  reporter: string;
  reason: string;
  suggestion: string;
  status: "open" | "kept" | "reassigned";
  resolution: string;
  targetName?: string;
  createdAt: string;
}
export const reportAssignment = (
  id: string,
  version: number,
  rowIds: string[],
  reason: string,
  suggestion: string
) =>
  http.request<PlanDetail>("post", `${base}/plan-tasks/${id}/feedback`, {
    data: { version, rowIds, reason, suggestion }
  });
export const resolveAssignment = (
  id: string,
  file: ReviewFile,
  feedbackId: string,
  action: string,
  targetId: number | undefined,
  note: string
) =>
  http.request<WorkflowState>(
    "post",
    `${base}/conversions/${id}/review/${file.key}/feedback/${feedbackId}`,
    { data: { version: file.version, action, targetId, note } }
  );
export const clearanceAssignees = (q = "") =>
  http.request<{ items: { id: number; name: string }[] }>(
    "get",
    `${base}/assignees`,
    { params: { q } }
  );
export interface PlanDetail extends PlanTask {
  version: number;
  rows: (ClearanceRow & { rowId: string; sheet: string; 运营方案: string })[];
}
export const clearanceWorkflow = (id: string, initialize = false) =>
  http.request<WorkflowState>(
    initialize ? "post" : "get",
    `${base}/conversions/${id}/workflow`
  );
export const reviewAction = (id: string, file: ReviewFile, action: string) =>
  http.request<WorkflowState>(
    "post",
    `${base}/conversions/${id}/review/${file.key}/${action}`,
    {
      data: { version: file.version }
    }
  );
export const uploadReview = (id: string, file: ReviewFile, upload: File) => {
  const data = new FormData();
  data.append("file", upload);
  data.append("version", String(file.version));
  return http.request<WorkflowState>(
    "post",
    `${base}/conversions/${id}/review/${file.key}/upload`,
    {
      data,
      headers: { "Content-Type": undefined },
      timeout: 180000
    }
  );
};
export const reviewPreview = (
  id: string,
  key: string,
  page: number,
  exceptionsOnly = false
) =>
  http.request<{ total: number; exceptions?: number; items: ClearanceRow[] }>(
    "get",
    `${base}/conversions/${id}/review/${key}/preview`,
    { params: { page, exceptions_only: exceptionsOnly } }
  );
export const selectMissingRecipient = (
  id: string,
  file: ReviewFile,
  group: string,
  targetId: number,
  rowId?: string
) =>
  http.request<WorkflowState>(
    "put",
    `${base}/conversions/${id}/review/${file.key}/missing-recipient`,
    { data: { version: file.version, group, targetId, rowId } }
  );
export const editReviewRow = (
  id: string,
  file: ReviewFile,
  data: {
    rowId: string;
    group: string;
    price: number | null;
    plan: string;
  }
) =>
  http.request<WorkflowState>(
    "put",
    `${base}/conversions/${id}/review/${file.key}/row`,
    {
      data: { version: file.version, ...data }
    }
  );
export const myPlanTasks = () =>
  http.request<{ items: PlanTask[] }>("get", `${base}/plan-tasks`);

export interface OwnerWorkspaceTask extends PlanTask {
  groups?: string[];
  category: string;
  batchName: string;
  canEdit: boolean;
  updatedAt: string;
}
export interface OwnerWorkspaceData {
  ownerScope?: { kind: "self" | "team" | "all"; label: string };
  owners: { id: number; name: string; groups?: string[] }[];
  summary: Record<string, number | null>;
  total: number;
  items: OwnerWorkspaceTask[];
}
export const clearanceOwnerWorkspace = (params: {
  owner_id?: number;
  state?: string;
  q?: string;
  page?: number;
}) =>
  http.request<OwnerWorkspaceData>("get", `${base}/owner-workspace`, {
    params
  });
export const clearanceOwnerTask = (id: string) =>
  http.request<PlanDetail & { canEdit: boolean }>(
    "get",
    `${base}/owner-workspace/${id}`
  );
export const planTask = (id: string) =>
  http.request<PlanDetail>("get", `${base}/plan-tasks/${id}`);
export const savePlanTask = (
  id: string,
  version: number,
  plans: Record<string, string>,
  submit: boolean
) =>
  http.request<PlanDetail>("put", `${base}/plan-tasks/${id}`, {
    data: { version, plans, submit }
  });
export const taskAction = (
  id: string,
  action: string,
  data?: { version: number; note?: string }
) =>
  http.request<{ ok: boolean }>("post", `${base}/plan-tasks/${id}/${action}`, {
    data
  });
export const saveOwnerPlan = (
  id: string,
  file: ReviewFile,
  rowId: string,
  plan: string,
  note: string
) =>
  http.request<WorkflowState>(
    "put",
    `${base}/conversions/${id}/review/${file.key}/owner-plan`,
    { data: { version: file.version, rowId, plan, note } }
  );

export const clearanceWorkspace = () =>
  http.request<{
    canManage: boolean;
    canWarehouse: boolean;
    remindersEnabled: boolean;
  }>("get", `${base}/workspace`);
export const createClearanceDraft = () =>
  http.request<ClearanceResult>("post", `${base}/drafts`);
export const cancelClearance = (id: string) =>
  http.request<{ ok: boolean }>("delete", `${base}/conversions/${id}`);
export const saveClearanceExit = (id: string) =>
  http.request<ClearanceResult>("post", `${base}/conversions/${id}/save`);
export const advanceClearance = (id: string) =>
  http.request<ClearanceResult>("post", `${base}/conversions/${id}/advance`);
export const pendingClearance = (page: number) =>
  http.request<{ total: number; items: ClearanceResult[] }>(
    "get",
    `${base}/my-records`,
    { params: { page } }
  );
export const uploadClearanceDraft = (id: string, data: FormData) =>
  http.request<ClearanceResult>("post", `${base}/conversions/${id}/upload`, {
    data,
    headers: { "Content-Type": undefined },
    timeout: 900000
  });
export function clearanceError(e: unknown) {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response
    ?.data?.detail;
  return typeof d === "string" ? d : "操作未完成，请刷新查看当前记录后重试。";
}

export interface ReminderItem {
  id: string;
  version: number;
  name: string;
  file: string;
  scope: string;
  rows: number;
  deliveryStatus: string;
  note: string;
  eligible: boolean;
}
export interface ReminderPreview {
  items: ReminderItem[];
  warning: string;
  botName: string;
}
export const clearanceReminderPreview = (id: string) =>
  http.request<ReminderPreview>("get", `${base}/conversions/${id}/reminders`);
export const sendClearanceReminders = (
  id: string,
  requestId: string,
  tasks: { id: string; version: number }[]
) =>
  http.request<{ queued: number; repeat: boolean }>(
    "post",
    `${base}/conversions/${id}/reminders`,
    { data: { requestId, tasks } }
  );

export const uploadSupplierReturn = (id: string, data: FormData) =>
  http.request<ClearanceResult>(
    "post",
    `${base}/conversions/${id}/supplier-return`,
    { data, headers: { "Content-Type": undefined }, timeout: 180000 }
  );
export const prepareDisposal = (id: string, withoutReturn: boolean) =>
  http.request<ClearanceResult>("post", `${base}/conversions/${id}/disposal`, {
    data: { withoutReturn },
    timeout: 180000
  });

export const returnClearanceToPlans = (id: string) =>
  http.request<ClearanceResult>(
    "post",
    `${base}/conversions/${id}/return-to-plans`
  );

export type ApprovalKind = "disposal" | "extension";
export interface ApprovalFields {
  title: string;
  reason: string;
  group: string;
  date: string;
}
export interface TransferFiles {
  id: string;
  queriedAt: string;
  startedAt: string;
  source: string;
  files: {
    key: string;
    name: string;
    warehouse: string;
    rows: number;
    quantity: number;
    zeroRows: number;
  }[];
}
export const refreshTransferFiles = (id: string) =>
  http.request<TransferFiles>(
    "post",
    `${base}/conversions/${id}/transfer/refresh`,
    { timeout: 600000 }
  );
export interface ApprovalState {
  tasks?: {
    id: string;
    userName: string;
    user_id: string;
    node_id: string;
    node_name: string;
    status: string;
    start_time: string;
    end_time: string;
  }[];
  executionGate?: { eligible: boolean; reason: string; approverName?: string };
  id: string;
  status: string;
  applicantName: string;
  remoteStatus?: string;
  instanceCode?: string;
  serialNumber?: string;
  link?: string;
  error?: string;
  lastSyncedAt?: string;
}
export interface ApprovalPreview {
  kind: ApprovalKind;
  name: string;
  applicantName: string;
  inputs: ApprovalFields;
  fingerprint: string;
  rows: number;
  attachments: { name: string }[];
  details: {
    platform: string;
    quantity: string;
    amount: string;
    rows: number;
  }[];
}
export const previewClearanceApproval = (
  id: string,
  kind: ApprovalKind,
  data: ApprovalFields
) =>
  http.request<ApprovalPreview>(
    "post",
    `${base}/conversions/${id}/approvals/${kind}/preview`,
    { data, timeout: 180000 }
  );
export const submitClearanceApproval = (
  id: string,
  kind: ApprovalKind,
  data: ApprovalFields & { fingerprint: string }
) =>
  http.request<ApprovalState>(
    "post",
    `${base}/conversions/${id}/approvals/${kind}/submit`,
    { data, timeout: 180000 }
  );
export const refreshClearanceApproval = (id: string, kind: ApprovalKind) =>
  http.request<ApprovalState>(
    "post",
    `${base}/conversions/${id}/approvals/${kind}/refresh`,
    { timeout: 60000 }
  );

export const returnClearanceToReview = (id: string) =>
  http.request<ClearanceResult>(
    "post",
    `${base}/conversions/${id}/return-to-review`
  );

export const uploadPurchasePlans = (id: string, file: File) => {
  const data = new FormData();
  data.append("file", file);
  return http.request<{ matchedRows: number; rows: number; name: string }>(
    "post",
    `${base}/conversions/${id}/purchase-plans`,
    { data, timeout: 180000 }
  );
};

export const fetchClearanceInventory = (id: string, data: FormData) =>
  http.request<ClearanceResult>(
    "post",
    `${base}/conversions/${id}/fetch-inventory`,
    { data, headers: { "Content-Type": undefined }, timeout: 600000 }
  );
export const clearanceLedgerSource = () =>
  http.request<{
    warning?: string;
    ready: boolean;
    rows: number;
    queriedAt: string;
    error: string;
  }>("get", `${base}/ledger-source`);
export const buildClearanceFromLedger = (id: string, data: FormData) =>
  http.request<ClearanceResult>(
    "post",
    `${base}/conversions/${id}/from-ledger`,
    { data, headers: { "Content-Type": undefined }, timeout: 120000 }
  );
export interface LedgerBatch {
  id: string;
  name: string;
  owner: string;
  createdAt: string;
}
export interface LedgerRow {
  attention?: string;
  daysRemaining?: number;
  id: string;
  sku: string;
  name: string;
  warehouse: string;
  group: string;
  assignedNames: string;
  stock: number;
  aged120: number;
  averageAge?: number;
  plan: string;
  outcome: string;
  status: string;
  deadline?: string;
  retentionStatus?: string;
  snapshotAt: string;
  lastSyncedAt?: string;
  approvalCode?: string;
}
export interface LedgerLive {
  status: string;
  stock?: number;
  available?: number;
  averageAge?: number;
  aged120?: number;
  ages?: Record<string, number>;
  queriedAt?: string;
  reason?: string;
}
export const clearanceLedgerBatches = (page: number, approved_only = false) =>
  http.request<{ total: number; items: LedgerBatch[] }>(
    "get",
    `${base}/ledger/batches`,
    { params: { page, approved_only } }
  );
export const clearanceLedger = (
  id: string,
  params: {
    page?: number;
    warehouse?: string;
    outcome?: string;
    approved_only?: boolean;
    attention?: string;
  }
) =>
  http.request<{
    total: number;
    items: LedgerRow[];
    summary: Record<string, number | null>;
  }>("get", `${base}/ledger/${id}`, { params });
export const refreshLedgerInventory = (id: string, ids: string[]) =>
  http.request<Record<string, LedgerLive>>(
    "post",
    `${base}/ledger/${id}/live`,
    { data: { ids }, timeout: 600000 }
  );
export const exportClearanceLedger = (
  id: string,
  params: {
    warehouse?: string;
    outcome?: string;
    approved_only?: boolean;
    attention?: string;
  }
) =>
  http.request<Blob>("get", `${base}/ledger/${id}/export`, {
    params,
    responseType: "blob"
  });
export const saveExtensionPeriod = (
  id: string,
  data: {
    generation: string;
    defaultDate: string;
    overrides: Record<string, string>;
  }
) =>
  http.request<ClearanceResult>(
    "put",
    `${base}/conversions/${id}/extension-period`,
    { data }
  );
