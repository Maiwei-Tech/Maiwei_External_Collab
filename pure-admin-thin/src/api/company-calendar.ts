import { http } from "@/utils/http";
import type { DayOverride, DayType } from "@/utils/companyCalendar";

export interface CalendarRangePayload {
  start: string; // YYYY-MM-DD
  end: string;
  day_type: DayType;
  note?: string | null;
}

/** 只回覆盖行 —— 默认规则(周末休息)由前端 buildMonthCells 补。 */
export const listCalendarDays = (start: string, end: string) =>
  http.request<DayOverride[]>("get", "/api/company-calendar/days", {
    params: { start, end }
  });

export const setCalendarDays = (data: CalendarRangePayload) =>
  http.request<DayOverride[]>("put", "/api/company-calendar/days", { data });

export const clearCalendarDays = (start: string, end: string) =>
  http.request<{ deleted: number }>("delete", "/api/company-calendar/days", {
    params: { start, end }
  });

export type EventCountry = "AU" | "UK" | "FR" | "DE";
export type CalendarEventKind = "holiday" | "promotion" | "season";
export type CalendarDateStatus = "confirmed" | "reference" | "pending";

export interface CalendarEventInput {
  country: EventCountry;
  year: number;
  title: string;
  kind: CalendarEventKind;
  date_status: CalendarDateStatus;
  start_date: string | null;
  end_date: string | null;
  timing_note: string;
  description: string;
  product_tags: string;
  source_url: string | null;
  reviewed_on: string | null;
}

export interface CalendarEvent extends CalendarEventInput {
  id: number;
  version: number;
  updated_by_name: string | null;
  updated_at: string;
}

export interface CalendarEventList {
  countries: EventCountry[];
  events: CalendarEvent[];
  can_manage: boolean;
}

export const listCalendarEvents = (params: {
  start: string;
  end: string;
  scope?: "all" | "mine";
  countries?: string;
  kind?: CalendarEventKind;
}) =>
  http.request<CalendarEventList>("get", "/api/company-calendar/events", {
    params
  });

export const createCalendarEvent = (data: CalendarEventInput) =>
  http.request<CalendarEvent>("post", "/api/company-calendar/events", { data });

export const updateCalendarEvent = (
  id: number,
  data: CalendarEventInput & { version: number }
) =>
  http.request<CalendarEvent>("put", `/api/company-calendar/events/${id}`, {
    data
  });

export const deleteCalendarEvent = (id: number, version: number) =>
  http.request<{ deleted: number }>(
    "delete",
    `/api/company-calendar/events/${id}`,
    { params: { version } }
  );
