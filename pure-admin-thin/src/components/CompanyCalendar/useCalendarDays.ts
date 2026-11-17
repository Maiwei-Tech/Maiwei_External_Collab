import {
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch,
  type Ref
} from "vue";
import { listCalendarDays } from "@/api/company-calendar";
import type { DayOverride } from "@/utils/companyCalendar";

export const CALENDAR_DAYS_CHANGED = "portal-calendar-days-changed";

/** 作息以每次查询的完整区间为准，包含人事已删除的例外。 */
export function useCalendarDays(range: Ref<{ start: string; end: string }>) {
  const overrides = ref(new Map<string, DayOverride>());
  const loading = ref(false);
  const loadError = ref(false);
  let request = 0;
  let active = true;
  let activated = false;

  async function reload() {
    if (!active) return;
    const ticket = ++request;
    loading.value = true;
    loadError.value = false;
    try {
      const rows = await listCalendarDays(range.value.start, range.value.end);
      if (ticket !== request) return;
      overrides.value = new Map(rows.map(row => [row.day, row]));
    } catch {
      if (ticket !== request) return;
      loadError.value = true;
    } finally {
      if (ticket === request) loading.value = false;
    }
  }

  watch([() => range.value.start, () => range.value.end], reload, {
    immediate: true
  });
  onActivated(() => {
    active = true;
    if (activated) reload();
    activated = true;
  });
  onDeactivated(() => {
    active = false;
    ++request;
    loading.value = false;
  });
  onMounted(() => {
    window.addEventListener(CALENDAR_DAYS_CHANGED, reload);
    window.addEventListener("focus", reload);
  });
  onBeforeUnmount(() => {
    active = false;
    ++request;
    window.removeEventListener(CALENDAR_DAYS_CHANGED, reload);
    window.removeEventListener("focus", reload);
  });
  return { overrides, loading, loadError, reload };
}
