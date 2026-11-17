import { http } from "@/utils/http";

/** 备货执行跟踪：运营决定只保存在门户，不创建外部采购或发货单。 */

export interface TrackRun {
  id?: number;
  runDate: string;
  trigger?: string;
  status: "running" | "success" | "failed" | "no_data" | string;
  snapshotDate: string | null;
  snapshotGeneratedAt: string | null;
  startedAt: string;
  finishedAt: string | null;
  error?: string | null;
  summary?: Record<string, any>;
}

export interface TrackSummary {
  ready: boolean;
  access: { admin: boolean; pilotEnabled: boolean };
  message?: string;
  latestRun?: TrackRun | null;
  lastSuccess?: TrackRun | null;
  open?: number;
  byStatus?: Record<string, number>;
  byResponsibility?: Record<string, number>;
  dueToday?: number;
  overdue?: number;
  filters?: { stores: string[]; owners: string[] };
  scope?: { store: string; owner: string };
}

export interface TrackChannels {
  air: number;
  kahang: number;
  sea: number;
}

export interface TrackDecisionInfo {
  actionDueAt: string | null;
  reason?: string;
  reviewDate?: string;
  buy?: TrackChannels;
  local?: TrackChannels;
  actor?: string;
  decidedAt?: string;
  reviewExpired?: boolean;
  localDecidedAt?: string;
  localReviewReason?: string;
  localReviewedBy?: string;
  localReviewerUserId?: number;
}

export type TrackDecisionAction = "改量" | "暂缓" | "不补" | "确认";

export interface TrackDecisionBody {
  version: number;
  action: TrackDecisionAction;
  reason: string;
  reviewDate?: string;
  buy?: TrackChannels;
  local?: TrackChannels;
  supplyChecked?: boolean;
}

export interface TrackDecisionResult {
  taskId: number;
  ok: boolean;
  status?: number;
  detail?: string;
  task?: TrackTask;
}

export interface TrackBatchDecisionBody {
  items: Array<{ taskId: number; version: number }>;
  action: "暂缓" | "不补";
  reason: string;
  reviewDate: string;
}

export interface TrackTask {
  canReviewLocal?: boolean;
  blockers?: {
    key: string;
    label: string;
    status: string;
    dueAt: string | null;
    overdue: boolean;
  }[];
  canManagePurchase?: boolean;
  arrangement?: TrackArrangement;
  version: number;
  decision: string | null;
  decisionInfo: TrackDecisionInfo | null;
  canDecide: boolean;
  decisionBlockedReason: string | null;
  id: number;
  sid: string;
  store: string;
  asin: string;
  sellerSku: string;
  localSku: string | null;
  productName: string | null;
  owner: string | null;
  ownerUserId: number | null;
  openedAt: string;
  dueAt: string | null;
  initial: boolean;
  category: string;
  openReason: string;
  urgency: "已断货" | "紧急" | "二次补货" | "常规" | string;
  alertKinds: string[];
  stockoutDate: string | null;
  /** 补货链路(只读展示):最晚下单 / 发货日,系统推算,不进逾期 */
  chainDeadline: string | null;
  chainChannel: "air" | "kahang" | "sea" | null;
  chainKind: "order" | "ship" | "missed" | null;
  status: string;
  responsibility: string;
  overdue: boolean;
  purchaseStage: string | null;
  purchaseDueAt: string | null;
  purchaseLate: boolean;
  shipStage: string | null;
  shipDueAt: string | null;
  shipLate: boolean;
  latest: Record<string, any> & { transit_unknown?: number };
  closedAt: string | null;
  closeReason: string | null;
}

export interface TrackLink {
  type: string;
  key: string;
  qty: number | null;
  match: string;
  detail: Record<string, any>;
  updatedAt: string;
}

export interface TrackEvent {
  type: string;
  before: Record<string, any> | null;
  after: Record<string, any> | null;
  actor: string;
  at: string;
}

export interface TrackQuantityEvidence {
  status: "partial" | "conflict" | "unavailable";
  /** 旧快照兼容字段；已废弃，不作为确认权限。 */
  canConfirmSystemQuantity?: false;
  note: string;
  source: {
    table: string;
    snapshotId: number;
    snapshotDate: string;
    generatedAt: string;
    mode: "saved" | "historical_lookup";
  } | null;
  facts: Array<{ label: string; value: string }>;
  channels: Array<{
    channel: string;
    purchase: number | null;
    local: number | null;
    pendingPurchase: number | null;
    pendingPlan: number | null;
  }>;
  actions: Array<{
    kind: string;
    qty: number | null;
    reason: string;
    ownerRole: string;
  }>;
  issues: string[];
}

export interface TrackTaskDetail extends TrackTask {
  quantityEvidence?: TrackQuantityEvidence;
  first: Record<string, any>;
  latestFull: Record<string, any>;
  purchase: { plans?: any[]; orders?: any[]; late?: boolean };
  ship: {
    approvals?: any[];
    suspected?: any[];
    late?: boolean;
    inbound_seen?: boolean;
  };
  links: TrackLink[];
  events: TrackEvent[];
}

export interface TrackTaskPage {
  ready: boolean;
  message?: string;
  items: TrackTask[];
  total: number;
  page: number;
  size: number;
}

export interface TrackTaskQuery {
  work_view?: "" | "action" | "arrival";
  batch_id?: number;
  task_id?: number;
  status?: string;
  responsibility?: string;
  category?: string;
  urgency?: string;
  store?: string;
  owner?: string;
  overdue?: boolean;
  q?: string;
  closed?: boolean;
  page?: number;
  size?: number;
}

export const fetchTrackSummary = (params?: { store: string; owner: string }) =>
  http.request<TrackSummary>("get", "/api/puhuo-supply/summary", { params });

export const fetchTrackTasks = (params: TrackTaskQuery) =>
  http.request<TrackTaskPage>("get", "/api/puhuo-supply/tasks", { params });

export const fetchTrackTask = (id: number) =>
  http.request<TrackTaskDetail>("get", `/api/puhuo-supply/tasks/${id}`);

export const saveTrackDecision = (id: number, data: TrackDecisionBody) =>
  http.request<{ task: TrackTask; externalWrites: false }>(
    "post",
    `/api/puhuo-supply/tasks/${id}/decision`,
    { data }
  );

export const saveTrackLocalDecision = (
  id: number,
  data: {
    version: number;
    local: TrackChannels;
    reason: string;
    supplyChecked: boolean;
  }
) =>
  http.request<{ task: TrackTask; externalWrites: false }>(
    "post",
    `/api/puhuo-supply/tasks/${id}/local-decision`,
    { data }
  );

export const saveTrackBatchDecision = (data: TrackBatchDecisionBody) =>
  http.request<{ results: TrackDecisionResult[]; externalWrites: false }>(
    "post",
    "/api/puhuo-supply/decisions/batch",
    { data }
  );

export interface TrackLookupIdentity {
  sid: string;
  asin: string;
  sellerSku: string;
}

/** 匹配成功后回显请求的 trim 身份（保留大小写）；不同拼写可对应同一 taskId。 */
export interface TrackLookupItem extends TrackLookupIdentity {
  taskId: number;
  status: string;
}

export const lookupTrackTasks = (
  items: TrackLookupIdentity[],
  signal?: AbortSignal
) =>
  http.request<{ ready: boolean; items: TrackLookupItem[] }>(
    "post",
    "/api/puhuo-supply/tasks/lookup",
    { data: { items }, signal },
    { skipMenuPermissionStaleRedirect: true }
  );

export interface TrackArrangement {
  priority: "优先" | "正常" | "靠后";
  note: string;
  version: number;
  canEdit: boolean;
  updatedAt: string;
}
export interface TrackBatch {
  id: number;
  name: string;
  startDate: string;
  endDate: string;
  includeBacklog: boolean;
  store: string;
  owner: string;
  creator: string;
  createdAt: string;
  archived: boolean;
  version: number;
  total: number;
  closed: number;
}
export interface TrackBatchRange {
  startDate: string;
  endDate: string;
  includeBacklog: boolean;
  store: string;
  owner: string;
}
export const fetchTrackBatches = (params: {
  archived: boolean;
  page: number;
}) =>
  http.request<{ ready: boolean; items: TrackBatch[]; total: number }>(
    "get",
    "/api/puhuo-supply/batches",
    { params }
  );
export const previewTrackBatch = (data: TrackBatchRange) =>
  http.request<{ items: TrackTask[]; total: number }>(
    "post",
    "/api/puhuo-supply/batches/preview",
    { data }
  );
export const createTrackBatch = (
  data: TrackBatchRange & {
    name: string;
    requestKey: string;
    items: Array<{ taskId: number; version: number }>;
  }
) =>
  http.request<{ batch: TrackBatch }>("post", "/api/puhuo-supply/batches", {
    data
  });
export const archiveTrackBatch = (
  id: number,
  data: { version: number; archived: boolean }
) =>
  http.request<{ batch: TrackBatch }>(
    "patch",
    `/api/puhuo-supply/batches/${id}`,
    { data }
  );
export const saveTrackArrangement = (
  batchId: number,
  taskId: number,
  data: Pick<TrackArrangement, "priority" | "note" | "version">
) =>
  http.request<{ item: TrackArrangement }>(
    "patch",
    `/api/puhuo-supply/batches/${batchId}/items/${taskId}`,
    { data }
  );
export const exportTrackBatch = (id: number) =>
  http.request<Blob>("get", `/api/puhuo-supply/batches/${id}/export`, {
    responseType: "blob"
  });
