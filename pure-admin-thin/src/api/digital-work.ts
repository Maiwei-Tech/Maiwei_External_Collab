import { http } from "@/utils/http";
import { emitter } from "@/utils/mitt";
import { ElMessage } from "element-plus";

// 最多 10 位开发成员及需求人；每次身份核验/发送均有服务端请求超时。
const taskWriteTimeout = 240000;

function notifyTaskChange<T>(result: T, showWarning = true): T {
  emitter.emit("digitalWorkChanged");
  const notice = (result as { notification?: { ok: boolean; message: string } })
    ?.notification;
  if (showWarning && notice && !notice.ok) ElMessage.warning(notice.message);
  return result;
}

export interface Person {
  id: number;
  name: string;
}
export interface Meta {
  can_access_workspace: boolean;
  can_view_cycles: boolean;
  can_view_roi: boolean;
  workspace_role: "manager" | "developer" | "requester";
  coordinator_id: number;
  coordinator_name: string;
  user_id: number;
  is_admin: boolean;
  can_manage: boolean;
  people: Person[];
  developers?: Person[];
  managed_ids: number[];
}
export interface DemandInput {
  title: string;
  description: string;
  requester_id: number | null;
  owner_id: number | null;
  priority: string;
  cycle: string;
  cycle_note: string;
  frequency: number;
  baseline_hours: number;
  baseline_unknown?: boolean;
  estimated_hours: number;
  due_date: string | null;
  acceptance: string;
  sop_url: string;
  recording_url: string;
}
export interface DevelopmentMember {
  completed_at?: string | null;
  completion_note?: string;
  user_id: number;
  name?: string;
  responsibility: string;
}
export interface DeliveryTestRecord {
  scenario: string;
  steps: string;
  expected: string;
  actual: string;
  result: "passed" | "failed";
}
export interface DeliveryEvidence {
  entry_url: string;
  entry_note: string;
  screenshot_ids: number[];
  tests: DeliveryTestRecord[];
}
export interface DemandDelivery extends DeliveryEvidence {
  id: number;
  evidence_complete?: boolean;
  author_name: string;
  created_at: string;
  screenshots: DemandAttachment[];
}
export interface DeliveryContextRecord {
  author_id: number;
  author_name: string;
  created_at: string;
  content: string;
}
export interface Demand extends DemandInput {
  delivery?: DemandDelivery | null;
  delivery_note?: DeliveryContextRecord | null;
  requester_feedback?:
    | (DeliveryContextRecord & { outcome: "accepted" | "rework" })
    | null;
  can_submit_delivery?: boolean;
  requester_approval?: {
    author_id: number;
    author_name: string;
    created_at: string;
    content: string;
  } | null;
  development_mode?: "single" | "multiple";
  developers?: DevelopmentMember[];
  can_log_time?: boolean;
  cycle_times?: CycleTimes;
  can_transfer_feedback?: boolean;
  can_change_requester?: boolean;
  can_close_own_request?: boolean;
  can_complete_member_task?: boolean;
  can_reopen_member_task?: boolean;
  personal_task_stage?: string;
  personal_task_action?: string;
  created_by: number;
  attachments?: DemandAttachment[];
  notification?: { ok: boolean; message: string };
  coordinator_id: number | null;
  coordinator_name: string;
  current_handler_id: number | null;
  current_handler_name: string;
  task_stage: string;
  task_action: string;
  is_my_task: boolean;
  can_assign: boolean;
  return_target: string;
  assigned_at: string | null;
  started_at: string | null;
  delivered_at: string | null;
  flow_history?: Entry[];
  id: number;
  requester_name: string;
  owner_name: string;
  progress: number;
  status: string;
  version: number;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  testing_started_at?: string | null;
  total_minutes?: number;
  source?: {
    code: string;
    imported_at: string;
    warnings: string[];
    fields: Record<string, string | number | null>;
  };
  can_edit: boolean;
  can_feedback: boolean;
  can_transition: boolean;
  next_statuses: string[];
}
export interface Entry {
  requester_confirmed?: boolean;
  flow_snapshot?: {
    action: string;
    from_stage: string;
    to_stage: string;
    from_handler: string;
    to_handler: string;
    from_handler_id: number | null;
    to_handler_id: number | null;
  } | null;
  id: number;
  demand_id: number;
  demand_title: string;
  kind: string;
  content: string;
  author_name: string;
  created_at: string;
  work_date: string | null;
  minutes: number | null;
  rating: number | null;
  outcome: string | null;
  link: string;
}
export type Dimension =
  | "efficiency"
  | "delivery"
  | "process"
  | "teamwork"
  | "communication";
export type Scores = Record<Dimension, number>;
export interface Review {
  id: number;
  month: string;
  subject_id: number;
  reviewer_id: number;
  template: string;
  subject_name: string;
  reviewer_name: string;
  self_scores: Scores | null;
  reviewer_scores: Scores | null;
  self_comment: string;
  reviewer_comment: string;
  status: string;
  version: number;
  score: number | null;
  can_self: boolean;
  can_review: boolean;
}
export interface Evidence {
  minutes: number;
  completed: {
    id: number;
    title: string;
    due_date: string | null;
    completed_at: string;
  }[];
  feedback: Entry[];
  history: {
    id: number;
    author_name: string;
    action: string;
    created_at: string;
    snapshot: Record<string, unknown>;
  }[];
  note: string;
}
export interface Page<T> {
  total: number;
  items: T[];
}
const base = "/api/digital-work";
export const getMeta = () => http.request<Meta>("get", `${base}/meta`);
export const getDemands = (params: Record<string, unknown>) =>
  http.request<Page<Demand>>("get", `${base}/demands`, { params });
export const getMyDigitalTasks = (params: Record<string, unknown> = {}) =>
  http.request<Page<Demand> & { available: boolean }>(
    "get",
    `${base}/my-tasks`,
    { params }
  );
export const assignDemand = (
  id: number,
  data: {
    version: number;
    owner_id: number;
    due_date: string | null;
    estimated_hours: number;
    note: string;
    development_mode?: "single" | "multiple";
    developers?: DevelopmentMember[];
    schedules?: DevelopmentSchedule[];
  }
) =>
  http
    .request<Demand>("post", `${base}/demands/${id}/assign`, {
      data,
      timeout: taskWriteTimeout
    })
    .then(result => notifyTaskChange(result, false));
export const getDemand = (id: number) =>
  http.request<Demand>("get", `${base}/demands/${id}`);
export interface DemandAttachment {
  purpose?: "delivery";
  id: number;
  filename: string;
  size: number;
  uploaded_by: number;
  created_at: string;
  /** 仅服务端实际解码核验的图片返回这些字段。 */
  content_type?: string;
  width?: number;
  height?: number;
}
export const submitDemandWithFiles = (data: DemandInput, files: File[]) => {
  const body = new FormData();
  body.append("payload", JSON.stringify(data));
  files.forEach(file => body.append("files", file));
  return http
    .request<Demand>("post", `${base}/demands/submit`, {
      data: body,
      headers: { "Content-Type": "multipart/form-data" },
      timeout: taskWriteTimeout
    })
    .then(notifyTaskChange);
};
export const uploadDemandFiles = (id: number, files: File[]) => {
  const body = new FormData();
  files.forEach(file => body.append("files", file));
  return http.request<DemandAttachment[]>(
    "post",
    `${base}/demands/${id}/attachments`,
    {
      data: body,
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 120000
    }
  );
};
export const uploadDeliveryScreenshots = (id: number, files: File[]) => {
  const body = new FormData();
  files.forEach(file => body.append("files", file));
  return http.request<DemandAttachment[]>(
    "post",
    `${base}/demands/${id}/delivery/screenshots`,
    {
      data: body,
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 120000
    }
  );
};
export const downloadDemandFile = (id: number, file: DemandAttachment) =>
  http.request<Blob>("get", `${base}/demands/${id}/attachments/${file.id}`, {
    responseType: "blob"
  });
export const saveDemand = (data: DemandInput, id?: number) =>
  http
    .request<Demand>(
      id ? "put" : "post",
      id ? `${base}/demands/${id}` : `${base}/demands`,
      { data, timeout: taskWriteTimeout }
    )
    .then(notifyTaskChange);
export const moveDemand = (
  id: number,
  data: {
    version: number;
    status: string;
    reason: string;
    acceptance?: string;
    delivery?: DeliveryEvidence;
  }
) =>
  http
    .request<Demand>("post", `${base}/demands/${id}/transition`, {
      data,
      timeout: taskWriteTimeout
    })
    .then(notifyTaskChange);
export const completeDevelopment = (
  id: number,
  data: {
    version: number;
    mode: "self" | "transfer";
    delivery_note: string;
    acceptance?: string;
    feedback_note?: string;
    requester_confirmed?: boolean;
    requester_id?: number | null;
    transfer_note?: string;
    link?: string;
    delivery?: DeliveryEvidence;
  }
) =>
  http
    .request<Demand>("post", `${base}/demands/${id}/complete-development`, {
      data,
      timeout: taskWriteTimeout
    })
    .then(notifyTaskChange);
export const saveDemandDelivery = (
  id: number,
  data: { version: number; delivery: DeliveryEvidence }
) =>
  http
    .request<Demand>("post", `${base}/demands/${id}/delivery`, {
      data,
      timeout: taskWriteTimeout
    })
    .then(notifyTaskChange);
export const getEntries = (params: Record<string, unknown>) =>
  http.request<Page<Entry>>("get", `${base}/entries`, { params });
export const addEntry = (id: number, data: Record<string, unknown>) =>
  http
    .request<Entry>("post", `${base}/demands/${id}/entries`, {
      data,
      timeout: taskWriteTimeout
    })
    .then(notifyTaskChange);

export interface TimeBackfillItem {
  demand_id: number;
  title: string;
  month: string;
  status: string;
  activity: string[];
  min_date: string;
  max_date: string;
  suggested_date: string;
}
export interface TimeBackfill {
  months: string[];
  items: TimeBackfillItem[];
}
export const getTimeBackfill = () =>
  http.request<TimeBackfill>("get", `${base}/time-backfill`);
export const saveTimeBackfill = (data: {
  items: {
    demand_id: number;
    month: string;
    work_date: string;
    minutes: number;
  }[];
}) =>
  http
    .request<{ saved: number }>("post", `${base}/time-backfill`, { data })
    .then(notifyTaskChange);
export const getReviews = (month: string) =>
  http.request<Review[]>("get", `${base}/reviews`, { params: { month } });
export const createReview = (data: Record<string, unknown>) =>
  http.request<Review>("post", `${base}/reviews`, { data });
export const updateReview = (id: number, data: Record<string, unknown>) =>
  http.request<Review>("put", `${base}/reviews/${id}`, { data });
export const getEvidence = (id: number) =>
  http.request<Evidence>("get", `${base}/reviews/${id}/evidence`);

export type TeamDemand = Pick<
  Demand,
  | "id"
  | "title"
  | "priority"
  | "status"
  | "progress"
  | "owner_id"
  | "owner_name"
  | "development_mode"
  | "developers"
  | "requester_name"
  | "due_date"
  | "created_at"
  | "updated_at"
  | "assigned_at"
  | "started_at"
  | "delivered_at"
  | "completed_at"
  | "testing_started_at"
  | "return_target"
  | "coordinator_name"
  | "current_handler_name"
  | "task_stage"
  | "task_action"
  | "flow_history"
> & {
  overdue: boolean;
  can_handle: boolean;
  description?: string;
  acceptance?: string;
  communication?: Entry[];
};
export const getTeamProgress = (params: Record<string, unknown>) =>
  http.request<
    Page<TeamDemand> & {
      developers: { id: number; name: string; count: number }[];
    }
  >("get", `${base}/team-progress`, { params });
export const getTeamProgressDetail = (id: number) =>
  http.request<TeamDemand>("get", `${base}/team-progress/${id}`);

export interface ProgressSummary {
  total: number;
  counts: Record<string, number>;
  unfinished: number;
  missing_dates: { delivered: number; completed: number };
  weeks: { start: string; end: string; delivered: number; completed: number }[];
}
export const getProgressSummary = (params: Record<string, unknown>) =>
  http.request<ProgressSummary>("get", `${base}/team-progress-summary`, {
    params
  });

export interface Workload {
  id: number;
  name: string;
  total: number;
  planned: number;
  developing: number;
  acceptance: number;
  done: number;
  returned: number;
  overdue: number;
  estimated_hours: number;
  minutes: number;
  time_entries: number;
}
export const getWorkload = () =>
  http.request<Workload[]>("get", `${base}/workload`);

export interface MonthlyPerformance {
  month: string;
  scope: string;
  developers: {
    id: number;
    name: string;
    tasks: number;
    assigned: number;
    started: number;
    delivered: number;
    completed: number;
    minutes: number;
    time_entries: number;
    unlogged: number;
  }[];
  tasks: {
    id: number;
    title: string;
    developer_id: number;
    developer_name: string;
    requester_name: string;
    department: string;
    status: string;
    progress: number;
    assigned: boolean;
    started: boolean;
    delivered: boolean;
    completed: boolean;
    minutes: number;
    time_entries: number;
  }[];
  time_records: {
    id: number;
    demand_id: number;
    title: string;
    developer_id: number;
    developer_name: string;
    work_date: string;
    minutes: number;
    content: string;
  }[];
  departments: {
    id: string;
    name: string;
    submitted: number;
    done: number;
    cancelled: number;
    pending: number;
    accepted: number;
    completion_rate: number | null;
  }[];
  department_tasks: {
    id: number;
    title: string;
    department_id: string;
    department: string;
    requester_name: string;
    owner_name: string;
    status: string;
    created_at: string;
    completed_at: string | null;
    submitted: boolean;
    accepted: boolean;
  }[];
}
export const getMonthlyPerformance = (month: string, includeTrials = false) =>
  http.request<MonthlyPerformance>("get", `${base}/performance`, {
    params: { month, include_trials: includeTrials }
  });
export interface RoiItem {
  id: number;
  title: string;
  status: string;
  cycle: string;
  frequency: number;
  baseline_hours: number;
  requester_name: string;
  owner_name: string;
  completed_at: string | null;
  invested_hours: number;
  unlogged: boolean;
  saved_hours?: number;
  net_hours?: number;
}
export interface RoiReport {
  as_of: string;
  kpi: {
    done_count: number;
    measured_count: number;
    unmeasured_count: number;
    unlogged_done_count: number;
    cancelled_count: number;
    in_progress_count: number;
    saved_hours_total: number;
    invested_hours_measured: number;
    invested_hours_done: number;
    invested_hours_cancelled: number;
    invested_hours_in_progress: number;
    net_hours_total: number;
  };
  items: RoiItem[];
  unmeasured: RoiItem[];
  cancelled: RoiItem[];
}
export const getRoi = (includeTrials = false) =>
  http.request<RoiReport>("get", `${base}/roi`, {
    params: { include_trials: includeTrials }
  });
export const startTesting = (
  id: number,
  data: { version: number; content: string }
) =>
  http.request<Demand>("post", `${base}/demands/${id}/start-testing`, { data });
export const createFollowUp = (
  id: number,
  data: { version: number; content: string }
) =>
  http
    .request<Demand>("post", `${base}/demands/${id}/follow-up`, {
      data,
      timeout: taskWriteTimeout
    })
    .then(notifyTaskChange);

export interface OverviewMember {
  id: number;
  name: string;
  total: number;
  counts: Record<string, number>;
  month_assigned: number;
  month_completed: number;
  month_history: {
    month: string;
    assigned: number;
    delivered: number;
    completed: number;
  }[];
}
export interface DepartmentOverview {
  developers: OverviewMember[];
  requesters: OverviewMember[];
  counts: Record<string, number>;
}
export const getDepartmentOverview = () =>
  http.request<DepartmentOverview>("get", `${base}/overview`);

export const actOnMemberTask = (
  id: number,
  memberId: number,
  data: { version: number; action: "complete" | "reopen"; note: string }
) =>
  http
    .request<Demand>(
      "post",
      `${base}/demands/${id}/developers/${memberId}/task`,
      { data, timeout: taskWriteTimeout }
    )
    .then(notifyTaskChange);

export const transferDemandFeedback = (
  id: number,
  data: { version: number; requester_id: number; note: string }
) =>
  http
    .request<Demand>("post", `${base}/demands/${id}/transfer-feedback`, {
      data,
      timeout: taskWriteTimeout
    })
    .then(notifyTaskChange);

export const changeDemandRequester = (
  id: number,
  data: { version: number; requester_id: number; note: string }
) =>
  http
    .request<Demand>("post", `${base}/demands/${id}/requester`, {
      data,
      timeout: taskWriteTimeout
    })
    .then(notifyTaskChange);

export interface CycleTimes {
  seconds: Record<string, number>;
  total_seconds: number | null;
  unknown_seconds: number | null;
  complete: boolean;
  current_phase: string | null;
  current_seconds: number | null;
  as_of: string;
  self_accepted: boolean;
}
export interface CycleReport {
  total: number;
  items: {
    id: number;
    title: string;
    status: string;
    cycle_times: CycleTimes;
  }[];
  phases: Record<string, string>;
  summary: {
    completed_samples: number;
    incomplete_records: number;
    average_total_seconds: number | null;
    phase_samples: Record<string, number>;
    average_seconds: Record<string, number | null>;
  };
}
export const getCycleTimes = (params: Record<string, unknown>) =>
  http.request<CycleReport>("get", `${base}/cycle-times`, { params });

export const getDeveloperProgress = () =>
  http.request<{ items: (TeamDemand & { cycle_times: CycleTimes })[] }>(
    "get",
    `${base}/developer-progress`
  );

export interface DevelopmentSchedule {
  user_id: number;
  expected_date: string | null;
  start_date: string | null;
  end_date: string | null;
  remaining_hours: number | null;
  confirmed: boolean;
  note: string;
  updated_at?: string;
}
export interface SchedulingContext {
  user_id: number;
  name: string;
  full_visibility: boolean;
  current: DevelopmentSchedule | null;
  items: {
    id: number;
    title: string;
    status: string;
    due_date: string | null;
    version: number;
    return_target: string;
    estimated_hours: number;
    schedule: DevelopmentSchedule | null;
    can_edit: boolean;
  }[];
}
export const getSchedulingContext = (demand_id: number, user_id: number) =>
  http.request<SchedulingContext>("get", `${base}/scheduling-context`, {
    params: { demand_id, user_id }
  });
export const updateDevelopmentSchedule = (
  id: number,
  data: DevelopmentSchedule & { version: number }
) =>
  http.request<{ version: number }>("put", `${base}/demands/${id}/schedule`, {
    data
  });

export interface CapacityTask {
  id: number;
  title: string;
  status: string;
  priority: string;
  progress: number;
  version: number;
  created_at: string;
  started_at: string | null;
  due_date: string | null;
  estimated_hours: number;
  remaining_hours: number;
  overdue: boolean;
  schedulable: boolean;
  schedule: DevelopmentSchedule | null;
}
export interface CapacityPerson {
  id: number;
  name: string;
  counts: Record<string, number>;
  month_assigned: number;
  month_completed: number;
  overdue: number;
  unestimated: number;
  schedulable_count: number;
  confirmed_count: number;
  confirmed_through: string | null;
  tasks: CapacityTask[];
}
export interface CapacityBoard {
  people: CapacityPerson[];
}
export interface CapacityPlanInput {
  start_date: string;
  daily_hours: number;
  note: string;
  items: {
    demand_id: number;
    version: number;
    remaining_hours: number;
  }[];
}
export interface CapacityPlanPreview {
  items: {
    demand_id: number;
    start_date: string | null;
    end_date: string | null;
    remaining_hours: number;
  }[];
  through: string | null;
  calendar_basis: "company_calendar";
}
export const getCapacityBoard = () =>
  http.request<CapacityBoard>("get", `${base}/capacity-board`);
export const previewCapacityPlan = (userId: number, data: CapacityPlanInput) =>
  http.request<CapacityPlanPreview>(
    "post",
    `${base}/capacity-board/${userId}/preview`,
    { data }
  );
export const confirmCapacityPlan = (userId: number, data: CapacityPlanInput) =>
  http
    .request<CapacityBoard>("put", `${base}/capacity-board/${userId}`, {
      data
    })
    .then(notifyTaskChange);
