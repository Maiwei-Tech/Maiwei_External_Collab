import type { FocusQueue } from "../../api/weekly-focus";

// Memory only, capped and short-lived. Never reuse data across login tokens.
export function createWeeklyCache() {
  let scope = "";
  const entries = new Map<string, { at: number; value: FocusQueue }>();
  function authorize(token: string) {
    if (scope !== token) { entries.clear(); scope = token; }
    return Boolean(token);
  }
  return {
    get(token: string, key: string, now = Date.now()) {
      if (!authorize(token)) return undefined;
      const item = entries.get(key);
      if (!item || now - item.at >= 30_000 || now < item.at) {
        entries.delete(key); return undefined;
      }
      return item.value;
    },
    set(token: string, key: string, value: FocusQueue, now = Date.now()) {
      if (!authorize(token)) return;
      entries.delete(key);
      entries.set(key, { at: now, value });
      if (entries.size > 20) entries.delete(entries.keys().next().value!);
    },
    clear() { entries.clear(); }
  };
}

export const weeklyCache = createWeeklyCache();
