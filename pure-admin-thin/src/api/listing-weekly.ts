import { http } from "@/utils/http";
import type { SchedulerJobRow, SchedulerSummary } from "@/api/scheduler-admin";

export interface WeekPeriod {
  week_start: string;
  week_end: string;
  baseline_start: string;
  baseline_end: string;
}
export interface WeeklyAlert {
  asin: string;
  flags: string[];
  units: number | null;
  previous_units: number | null;
  sessions?: number;
  previous_sessions?: number;
  unit_session_pct?: number;
  previous_unit_session_pct?: number;
  advice: string;
  sorftime?: {
    available: boolean;
    market?: string;
    fetchedAt?: string;
    keywords?: {
      keyword: string;
      monthlySearchVolume?: number;
      organicPosition?: string;
    }[];
  };
}
export interface TrafficGap {
  asin: string;
  periods: { shop: string; week_start: string; reason: string }[];
}
export interface WeeklyDelivery {
  part: number;
  person: string;
  status: string;
  message_id?: string;
  problem?: string;
  updated_at?: string;
}
export interface WeeklyReport extends WeekPeriod {
  id: number;
  shop: string;
  person: string;
  status: string;
  message: string;
  checked_count: number | null;
  comparable_count: number | null;
  alert_count: number | null;
  gap_count: number;
  reports_complete: boolean;
  updated_at: string;
  alerts?: WeeklyAlert[];
  traffic_gaps?: TrafficGap[];
  missing_days?: string[];
  sales_scope?: string;
  problem?: string;
  traffic?: {
    shop: string;
    week_start: string;
    week_end: string;
    status: string;
    problem?: string;
    next_attempt_at?: string;
  }[];
  deliveries?: WeeklyDelivery[];
}
export interface WeeklyMeta {
  admin: boolean;
  default_week: string;
  weeks: WeekPeriod[];
  shops: { shop: string; person: string }[];
}
export interface PreviewCard {
  header: { title: { content: string } };
  body?: {
    elements: {
      tag: string;
      content?: string;
      rows?: { product: string; metrics: string; action: string }[];
    }[];
  };
  elements?: { tag: string; content?: string }[];
}
export interface WeeklyTestRun {
  run_id: number;
  shop: string;
  week_start: string;
  recipient: { name: string; user_id: string };
  stage: string;
  status: string;
  message: string;
  cards?: PreviewCard[];
  deliveries?: { status: string; message_id?: string }[];
}
const root = "/api/amz-daily-sheet";
export const getWeeklyMeta = () =>
  http.request<WeeklyMeta>("get", `${root}/weekly-reports/meta`);
export const getWeeklyReports = (params: {
  week_start?: string;
  shop?: string;
  page: number;
}) =>
  http.request<{ total: number; items: WeeklyReport[] }>(
    "get",
    `${root}/weekly-reports`,
    { params }
  );
export const getWeeklyReport = (id: number) =>
  http.request<WeeklyReport>("get", `${root}/weekly-reports/${id}`);
export const getWeeklySettings = () =>
  http.request<{ scheduler: SchedulerSummary; jobs: SchedulerJobRow[] }>(
    "get",
    `${root}/weekly-reports/settings`
  );
export const getWeeklyTestOptions = () =>
  http.request<{
    shops: string[];
    recipients: { name: string; user_id: string }[];
    runs: WeeklyTestRun[];
  }>("get", `${root}/weekly-test-runs/options`);
export const getWeeklyTestRun = (id: number) =>
  http.request<WeeklyTestRun>("get", `${root}/weekly-test-runs/${id}`);
export const createWeeklyTestRun = (data: {
  shop: string;
  recipient_user_id: string;
}) => http.request<WeeklyTestRun>("post", `${root}/weekly-test-runs`, { data });
export const sendWeeklyTestRun = (id: number) =>
  http.request<WeeklyTestRun>("post", `${root}/weekly-test-runs/${id}/send`);
export const retryWeeklyTestRun = (id: number) =>
  http.request<WeeklyTestRun>("post", `${root}/weekly-test-runs/${id}/retry`);

export const setWeeklyJobEnabled = (id: string, enabled: boolean) =>
  http.request("put", `/api/admin/scheduler/jobs/${id}`, { data: { enabled } });
