import { http } from "@/utils/http";

export interface PayrollContext {
  user_id: number;
  configured: boolean;
  default_week_start: string;
  hourly_rate: number;
  rules: {
    key: string;
    label: string;
    date_range: string;
    periods: { label: string; start: string; end: string | null }[];
  }[];
}

export interface PayrollDay {
  date: string;
  status:
    | "calculated"
    | "no_records"
    | "missing_punch"
    | "source_error"
    | "invalid_record"
    | "cross_day";
  message: string;
  punches: string[];
  segments: { label: string; start: string; end: string; minutes: number }[];
  minutes: number | null;
  hours: number | null;
  wages: number | null;
}

export interface PayrollEmployee {
  user_id: string;
  name: string;
  name_error?: string;
  status: "complete" | "pending";
  known_hours: number;
  known_wages: number;
  total_hours: number | null;
  total_wages: number | null;
  pending_days: string[];
  days: PayrollDay[];
}

export interface PayrollReport {
  id: number;
  request_id: string;
  week_start: string;
  status: "queued" | "running" | "complete" | "partial" | "failed";
  creator_user_id: number;
  created_at: string;
  started_at: string | null;
  updated_at: string;
  finished_at: string | null;
  progress: { completed: number; total: number; message: string };
  error: string | null;
  interrupted: boolean;
  result: {
    week_start: string;
    week_end: string;
    hourly_rate: number;
    employees: PayrollEmployee[];
    summary: {
      employee_count: number;
      complete_employees: number;
      pending_employees: number;
      pending_days: number;
      known_hours: number;
      known_wages: number;
      total_hours: number | null;
      total_wages: number | null;
    };
  } | null;
}

const root = "/api/warehouse-payroll";
export const payrollContext = (signal?: AbortSignal) =>
  http.request<PayrollContext>("get", `${root}/context`, { signal });
export const payrollReports = (
  params: { week_start?: string; request_id?: string } = {},
  signal?: AbortSignal
) =>
  http.request<{ items: PayrollReport[]; total: number }>(
    "get",
    `${root}/reports`,
    { params, signal }
  );
export const payrollReport = (id: number, signal?: AbortSignal) =>
  http.request<PayrollReport>("get", `${root}/reports/${id}`, { signal });
export const generatePayroll = (data: {
  week_start: string;
  request_id: string;
}) => http.request<PayrollReport>("post", `${root}/reports`, { data });
export const exportPayroll = (id: number) =>
  http.request<Blob>("get", `${root}/reports/${id}/export`, {
    responseType: "blob"
  });
