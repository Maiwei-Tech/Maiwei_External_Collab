import type { CalendarEvent, EventCountry } from "@/api/company-calendar";

export const EVENT_COUNTRIES: Record<EventCountry, string> = {
  AU: "澳洲",
  UK: "英国",
  FR: "法国",
  DE: "德国"
};
export const EVENT_KINDS = {
  holiday: "节日",
  promotion: "促销活动",
  season: "季节机会"
};
export const EVENT_DATE_STATUSES = {
  confirmed: "日期已确认",
  reference: "参考时段",
  pending: "待公布"
};

/** 待公布及参考时段只进列表，不把规划区间画成确定节日。 */
export function calendarEventsOn(
  events: CalendarEvent[],
  day: string
): CalendarEvent[] {
  return events.filter(
    event =>
      event.date_status === "confirmed" &&
      event.start_date &&
      event.end_date &&
      event.start_date <= day &&
      event.end_date >= day
  );
}

export function eventDateLabel(event: CalendarEvent): string {
  if (!event.start_date) return `${event.year}年`;
  return event.end_date && event.end_date !== event.start_date
    ? `${event.start_date} 至 ${event.end_date}`
    : event.start_date;
}
