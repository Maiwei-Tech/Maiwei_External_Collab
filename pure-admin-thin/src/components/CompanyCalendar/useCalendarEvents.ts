import {
  onActivated,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
  type Ref
} from "vue";
import {
  listCalendarEvents,
  type CalendarEvent,
  type EventCountry
} from "@/api/company-calendar";

export const CALENDAR_EVENTS_CHANGED = "portal-calendar-events-changed";

export function useCalendarEvents(
  range: Ref<{ start: string; end: string }>,
  scope: "all" | "mine" = "all"
) {
  const events = ref<CalendarEvent[]>([]);
  const countries = ref<EventCountry[]>([]);
  const canManage = ref(false);
  const loading = ref(false);
  const error = ref("");
  let request = 0;
  async function reload() {
    const ticket = ++request;
    events.value = [];
    countries.value = [];
    loading.value = true;
    error.value = "";
    try {
      const response = await listCalendarEvents({ ...range.value, scope });
      if (ticket !== request) return;
      events.value = response.events;
      countries.value = response.countries;
      canManage.value = response.can_manage;
    } catch (e: any) {
      if (ticket !== request) return;
      canManage.value = false;
      const detail = e?.response?.data?.detail;
      error.value =
        typeof detail === "string" ? detail : "运营日历读取失败，请重试";
    } finally {
      if (ticket === request) loading.value = false;
    }
  }
  watch(() => [range.value.start, range.value.end], reload, {
    immediate: true
  });
  const refresh = () => {
    reload();
  };
  onActivated(() => {
    if (!loading.value) reload();
  });
  onMounted(() => {
    window.addEventListener(CALENDAR_EVENTS_CHANGED, refresh);
    window.addEventListener("focus", refresh);
  });
  onBeforeUnmount(() => {
    ++request;
    window.removeEventListener(CALENDAR_EVENTS_CHANGED, refresh);
    window.removeEventListener("focus", refresh);
  });
  return { events, countries, canManage, loading, error, reload };
}
