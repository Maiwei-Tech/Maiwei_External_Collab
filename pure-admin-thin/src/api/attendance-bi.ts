import { http } from "@/utils/http";

export type AttendanceStatus =
  | "normal"
  | "late"
  | "early_leave"
  | "missing"
  | "leave"
  | "absent"
  | "rest"
  | "unknown"
  | "pending"
  | "business_trip"
  | "outside";

export interface AttendanceDepartment {
  id: number;
  name: string;
}

export interface AttendanceCounts {
  expected: number | null;
  attended: number | null;
  /** Percentage in the range 0–100; null when attendance is incomplete. */
  attendance_rate: number | null;
  /** Valid arrivals divided by known scheduled attendance, in the range 0–100. */
  arrival_rate: number | null;
  confirmed_expected: number | null;
  confirmed_attended: number | null;
  confirmed_attendance_rate: number | null;
  unknown: number;
  pending: number;
}

export type AttendanceMetric =
  | "expected"
  | "attended"
  | "confirmed"
  | "late"
  | "leave"
  | "leave_unknown"
  | "missing"
  | "pending"
  | "unknown"
  | "overtime"
  | "overtime_pending";

export interface AttendanceMeasuredValues {
  late_count: number | null;
  missing_count: number | null;
  leave_minutes: number | null;
}

export interface AttendanceMeasuredTotals extends AttendanceMeasuredValues {
  late_count_pending_days: number;
  missing_count_pending_days: number;
  leave_minutes_pending_days: number;
}

export interface AttendanceRow extends AttendanceMeasuredValues {
  user_id: number;
  work_date: string;
  name: string;
  departments: AttendanceDepartment[];
  check_in: string | null;
  check_out: string | null;
  expected_check_out: string | null;
  overtime_minutes: number | null;
  overtime_status: "calculated" | "pending" | "not_applicable";
  overtime_note: string | null;
  status: AttendanceStatus;
  status_label: string;
  statuses: AttendanceStatus[];
  updated_at: string | null;
  expected: boolean | null;
  attended: boolean | null;
  expected_punches: number | null;
  actual_punches: number | null;
  source_status: "ok" | "unmapped" | "no_data";
  leave_types: string[] | null;
}

export interface AttendancePersonRow extends AttendanceMeasuredTotals {
  user_id: number;
  name: string;
  departments: AttendanceDepartment[];
  expected_days: number;
  attended_days: number;
  late_days: number;
  leave_days: number;
  missing_days: number;
  pending_days: number;
  unknown_days: number;
  leave_unknown_days: number;
  confirmed_days: number;
  overtime_minutes: number | null;
  overtime_days: number;
  overtime_pending_days: number;
  leave_types: string[] | null;
  updated_at: string | null;
}

export type AttendanceView = "daily" | "people";

export interface AttendanceOverview {
  view: AttendanceView;
  day: string;
  start_date: string;
  end_date: string;
  day_count: number;
  workday_count: number;
  scope: { kind: "all" | "team" | "self"; label: string };
  sync: {
    last_success_at: string | null;
    last_status: "success" | "failed" | "never" | "running" | "partial";
    message: string | null;
    schedule: string;
    covered_days: number;
    coverage_complete: boolean;
  };
  summary: AttendanceCounts &
    AttendanceMeasuredTotals & {
      late: number | null;
      leave: number | null;
      leave_unknown: number;
      absent: number | null;
      missing: number;
      unknown: number;
      expected_people: number;
      attended_people: number;
      late_people: number;
      leave_people: number;
      missing_people: number;
      unknown_people: number;
      pending_people: number;
      leave_unknown_people: number;
      confirmed_people: number;
      overtime_minutes: number | null;
      overtime_days: number;
      overtime_people: number;
      overtime_pending_days: number;
      overtime_pending_people: number;
    };
  trend: (AttendanceCounts & { day: string })[];
  groups: (AttendanceDepartment &
    AttendanceCounts & {
      expected_people: number;
      attended_people: number;
    })[];
  departments: AttendanceDepartment[];
  rows: (AttendanceRow | AttendancePersonRow)[];
  total: number;
  page: number;
  page_size: number;
}

export interface AttendanceFilters {
  start_date: string;
  end_date: string;
  department_id?: number;
  keyword?: string;
  status?: AttendanceStatus;
  metric?: AttendanceMetric;
  view?: AttendanceView;
  user_id?: number;
}

export interface AttendanceQuery extends AttendanceFilters {
  page: number;
  page_size: number;
}

export const getAttendanceOverview = (
  params: AttendanceQuery,
  signal?: AbortSignal
) =>
  http.request<AttendanceOverview>("get", "/api/attendance-bi/overview", {
    params,
    signal
  });

export const exportAttendance = (params: AttendanceFilters) =>
  http.request<Blob>("get", "/api/attendance-bi/export", {
    params,
    responseType: "blob"
  });
