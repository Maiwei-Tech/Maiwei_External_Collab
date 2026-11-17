import { http } from "@/utils/http";

export interface Employee {
  id: number;
  name: string;
  team_name: string;
  team_names?: string[];
  active?: boolean;
}
export interface OpeningContext {
  user_id: number;
  can_manage: boolean;
  can_view_team: boolean;
  employees: Employee[];
}
export interface PlanItem {
  employee_id: number;
  employee_name?: string;
  team_name?: string;
  work_date: string;
  target_count: number | null;
  note: string;
}
export interface PlanInput {
  week_start: string;
  title: string;
  items: PlanItem[];
}
export interface Plan extends PlanInput {
  id: number;
  state: "draft" | "published" | "superseded";
  version: number;
  previous_id: number | null;
  reason: string;
  can_edit: boolean;
  people_count: number;
  total_target: number;
  published_at: string | null;
  created_at: string;
  events?: {
    action: string;
    actor_name: string;
    note: string;
    created_at: string;
  }[];
  /** 发布后的飞书任务书发送情况。旧计划（上线前发布的）没有通知行，这里是 null。 */
  notice?: NoticeSummary | null;
}
export interface NoticeSummary {
  total: number;
  sent: number;
  pending: number;
  problems: { employee_name: string; status: string; message: string }[];
}
export interface PlanPage {
  items: Plan[];
  total: number;
  page: number;
  page_size: number;
}
export interface Preview extends Plan {
  preview_token: string;
  day_totals: Record<string, number>;
  errors: string[];
}
export interface Evidence {
  status: string;
  message: string;
  queried_at: string;
  latest_record_sync_at: string | null;
  sync_status: string;
}
export interface ProgressRow extends Employee {
  days: {
    work_date: string;
    target_count: number | null;
    source_count: number | null;
    plan_id: number | null;
    note: string;
  }[];
  target_total: number | null;
  base_target_total?: number | null;
  expired_extra?: number | null;
  source_total: number | null;
}
export interface Progress {
  penalty_status?: "available" | "unavailable";
  week_start: string;
  days: string[];
  rows: ProgressRow[];
  source: Evidence;
}
export interface Product {
  source_id: string;
  sku: string;
  product_name: string;
  image_url: string;
  created_at: string;
  source_developer: string;
  work_date?: string;
  selection_date?: string | null;
  date_basis?: "selection_date" | "direct_confirmed_at" | "lingxing_created_at";
  synced_at: string | null;
  cycle: {
    opened_at?: string;
    copy_done_at?: string;
    artwork_done_at?: string;
    computed_at?: string;
    stage?: string;
  };
}

export interface AnalyticsQuery {
  start: string;
  end: string;
  scope: "mine" | "team";
  team_name?: string;
  employee_id?: number;
}
export interface AnalyticsRow extends Employee {
  base_target_total: number | null;
  source_total: number | null;
  gap: number | null;
  achievement_rate: number | null;
  daily_average: number | null;
  source_status: "records_only" | "unmatched" | "unavailable";
  target_status: "assigned" | "partial" | "unassigned" | "unknown";
}
export interface Analytics {
  start: string;
  end: string;
  workday_count: number | null;
  calendar_status: "available" | "unavailable";
  target_basis: "base_plan_only";
  summary: {
    people_count: number;
    base_target_total: number | null;
    source_total: number | null;
    comparison_source_total: number | null;
    gap: number | null;
    achievement_rate: number | null;
    daily_average: number | null;
    unassigned_count: number;
    partial_assignment_count: number;
    unmatched_count: number;
    shortfall_people: number | null;
    shortfall_total: number | null;
  };
  days: {
    work_date: string;
    is_workday: boolean | null;
    day_type: string | null;
    target_count: number | null;
    source_count: number | null;
  }[];
  rows: AnalyticsRow[];
  teams: {
    team_name: string;
    base_target_total: number | null;
    source_total: number | null;
    comparison_source_total: number | null;
    gap: number | null;
  }[];
  employees: Employee[];
  team_options: string[];
  source: Evidence;
}

const root = "/api/ops-opening";
export type ArtworkSupplyScope = "mine" | "team";
export interface OpeningProductProgress {
  start: string;
  end: string;
  as_of: string;
  source_status:
    | "available"
    | "partial"
    | "unavailable"
    | "unmatched"
    | "empty";
  source_message: string;
  counts: Record<
    "opened" | "purchased" | "submitted" | "in_progress",
    number | null
  > | null;
}
export const openingProductProgress = (
  scope: ArtworkSupplyScope,
  start: string,
  end: string,
  signal?: AbortSignal
) =>
  http.request<OpeningProductProgress>(
    "get",
    `${root}/artwork-product-progress`,
    { params: { scope, start, end }, signal }
  );
export type WeekArtworkEvent =
  | "opened"
  | "requested"
  | "ordered"
  | "received"
  | "submitted"
  | "expected"
  | "inferred_expected";
type ProcurementDateCounts = Record<
  "requested" | "ordered" | "received" | "submitted",
  number | null
>;
export type ArtworkReadySources = Record<
  "from_received" | "from_promised" | "from_inferred",
  number | null
>;
export interface ArtworkForecastDay {
  date: string;
  expected: number | null;
  inferred_expected: number | null;
  ready: number | null;
}

export interface ArtworkCapacityWeek {
  start: string;
  end: string;
  workdays_min: number | null;
  workdays_max: number | null;
  need_sets_min: number | null;
  need_sets_max: number | null;
  gap_sets_min: number | null;
  gap_sets_max: number | null;
  gap_sets_at_least: number | null;
  all_gap_sets_at_least: number | null;
  carry_sets_min: number | null;
  carry_sets_max: number | null;
  unconverted_skus: number | null;
}
export type ArtworkCapacity =
  | { status: "unavailable"; note: string }
  | {
      status: "available" | "partial";
      basis: "all" | "regular";
      basis_label: string;
      headline: string;
      note: string;
      history_start: string;
      history_end: string;
      assigned_sets: number | null;
      assigned_known_sets: number | null;
      assigned_jobs: number;
      unknown_jobs: number;
      all_jobs: number;
      all_unknown_jobs: number;
      all_known_sets: number | null;
      all_history_unknown_jobs: number;
      all_backlog_workdays_max: number | null;
      all_per_person_day_sets_min: number | null;
      all_team_day_sets_min: number | null;
      history_sets: number | null;
      workdays: number | null;
      person_days: number | null;
      artists: number | null;
      per_person_day_sets: number | null;
      per_person_day_sets_min: number | null;
      team_day_sets: number | null;
      team_day_sets_min: number | null;
      backlog_workdays: number | null;
      backlog_workdays_min: number | null;
      backlog_workdays_max: number | null;
      this_week: ArtworkCapacityWeek;
      next_week: ArtworkCapacityWeek;
    };
export interface ArtworkSupplyForecast {
  artwork_capacity?: ArtworkCapacity | null;
  counts: {
    opened: number | null;
    in_progress: number | null;
    delivered: number | null;
  };
  procurement_flow: Record<
    | "requested"
    | "ordered"
    | "awaiting_order"
    | "received"
    | "not_arrived"
    | "partial"
    | "unknown"
    | "submitted"
    | "not_required"
    | "artwork_unknown"
    | "ready",
    number | null
  >;
  week_pipeline: {
    week_start: string;
    week_end: string;
    as_of: string;
    buffer_days: number;
    daily: (ArtworkForecastDay & Record<WeekArtworkEvent, number | null>)[];
    this_week_sources: ArtworkReadySources;
    next_week: ArtworkReadySources & {
      week_start: string;
      week_end: string;
      new_submissions: number | null;
      daily: (ArtworkForecastDay &
        ArtworkReadySources & { total: number | null })[];
    };
    undated: ProcurementDateCounts;
    outside: ProcurementDateCounts;
    ready_now: number | null;
    expected_ready: number | null;
    no_eta: number | null;
    no_eta_note?: string;
    overdue_promised: number | null;
    overdue_inferred: number | null;
    actionable_unknown: number | null;
    after_cutoff: number | null;
    unknown_skus: string[];
    submitted: number | null;
    possible_total: number | null;
    target: number | null;
    gap: number | null;
    headline: string;
    note: string;
  };
}
export interface ArtworkSupplyReport {
  transit_basis?: {
    carrier: string;
    stage: string;
    samples: number;
    mean_hours: number;
    skus: number;
  }[];
  trace_refresh?: {
    eligible: number | null;
    limit: number;
    configured: boolean;
    can_refresh: boolean;
    message?: string;
  };
  queried_at?: string;
  as_of: string;
  week_start: string;
  week_end: string;
  scope: ArtworkSupplyScope;
  source_status:
    | "available"
    | "partial"
    | "unavailable"
    | "unmatched"
    | "empty";
  source_message: string;
  forecast: ArtworkSupplyForecast | null;
}
export const openingArtworkSupply = (
  scope: ArtworkSupplyScope,
  weeklyDemand?: number,
  signal?: AbortSignal
) =>
  http.request<ArtworkSupplyReport>("get", `${root}/artwork-supply-forecast`, {
    params: { scope, weekly_demand: weeklyDemand },
    signal
  });
export const refreshOpeningArtworkLogistics = (params: {
  scope: ArtworkSupplyScope;
  weekly_demand?: number;
  week_start: string;
  max_queries: number;
}) =>
  http.request<ArtworkSupplyReport>(
    "post",
    `${root}/artwork-supply-forecast/refresh-logistics`,
    {
      params,
      timeout: 90000
    }
  );
export const openingContext = () =>
  http.request<OpeningContext>("get", `${root}/context`);
export const openingAnalytics = (params: AnalyticsQuery) =>
  http.request<Analytics>("get", `${root}/analytics`, { params });
export const openingAnalyticsProducts = (
  params: AnalyticsQuery & { employee_id: number }
) =>
  http.request<{ items: Product[]; source: Evidence }>(
    "get",
    `${root}/analytics/products`,
    { params }
  );
export const openingProgress = (week_start: string, scope: "mine" | "team") =>
  http.request<Progress>("get", `${root}/progress`, {
    params: { week_start, scope }
  });
export const openingProducts = (id: number, work_date: string) =>
  http.request<{ items: Product[]; source: Evidence }>(
    "get",
    `${root}/progress/${id}/products`,
    { params: { work_date } }
  );
export const openingPlans = (week_start?: string, page = 1, page_size = 10) =>
  http.request<PlanPage>("get", `${root}/plans`, {
    params: { week_start, page, page_size }
  });
export const openingPlan = (id: number) =>
  http.request<Plan>("get", `${root}/plans/${id}`);
export const createOpeningPlan = (data: PlanInput) =>
  http.request<Plan>("post", `${root}/plans`, { data });
export const saveOpeningPlan = (
  id: number,
  data: PlanInput & { expected_version: number }
) => http.request<Plan>("put", `${root}/plans/${id}`, { data });
export const previewOpeningPlan = (id: number, expected_version: number) =>
  http.request<Preview>("post", `${root}/plans/${id}/preview`, {
    data: { expected_version }
  });
export const publishOpeningPlan = (
  id: number,
  data: { expected_version: number; preview_token: string }
) => http.request<Plan>("post", `${root}/plans/${id}/publish`, { data });

/**
 * 把还没发出去的任务书补发一遍。
 *
 * ★ 只补发**已排队**的 —— 上线前发布的旧计划没有通知行，点这个不会给那些人补发
 *   上周的任务书（用户 2026-09-17 明确不要这个行为）。后端 deliver_notices 保证。
 */
export const notifyOpeningPlan = (id: number) =>
  http.request<{ notice: NoticeSummary | null }>(
    "post",
    `${root}/plans/${id}/notify`
  );
export const reviseOpeningPlan = (
  id: number,
  expected_version: number,
  reason: string
) =>
  http.request<Plan>("post", `${root}/plans/${id}/revise`, {
    data: { expected_version, reason }
  });
export const openingTemplate = (week_start: string) =>
  http.request<Blob>("get", `${root}/template`, {
    params: { week_start },
    responseType: "blob"
  });
export function importOpeningPlan(week_start: string, file: File) {
  const data = new FormData();
  data.append("file", file);
  return http.request<{
    items: PlanItem[];
    errors: string[];
    people_count: number;
    total_target: number | null;
  }>("post", `${root}/import-preview`, {
    params: { week_start },
    headers: { "Content-Type": "multipart/form-data" },
    data
  });
}
