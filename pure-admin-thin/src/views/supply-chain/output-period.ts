import type { Performance } from "../../api/supply-chain";

export type OutputPeriod =
  | "today"
  | "yesterday"
  | "thisMonth"
  | "lastMonth"
  | "month";

export interface OutputRange {
  month: string;
  day: string;
}

export function resolveOutputPeriod(
  period: OutputPeriod,
  month: string,
  today: string
): OutputRange {
  if (period === "today") return { month: today.slice(0, 7), day: today };
  if (period === "thisMonth") return { month: today.slice(0, 7), day: "" };
  if (period === "yesterday" || period === "lastMonth") {
    const [year, number, day] = today.split("-").map(Number);
    const date = new Date(
      year,
      number - 1,
      period === "yesterday" ? day - 1 : 0
    );
    const targetMonth = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
    return {
      month: targetMonth,
      day:
        period === "yesterday"
          ? `${targetMonth}-${String(date.getDate()).padStart(2, "0")}`
          : ""
    };
  }
  return { month, day: "" };
}

export function summarizeOutput(
  data: Performance | null,
  loadedMonth: string,
  range: OutputRange
) {
  const dailyCounts = new Map<string, number>();
  if (!data || loadedMonth !== range.month)
    return {
      items: [] as (Performance["items"][number] & {
        approved_period: number;
      })[],
      total: null as number | null,
      dailyCounts
    };

  // Older responses can omit daily; only effective approval evidence is a fallback.
  const daily =
    data.daily ??
    data.details
      .filter(row => !row.revoked_at)
      .map(row => ({
        user_id: row.user_id,
        date: row.approved_at.slice(0, 10),
        approved_count: 1
      }));
  for (const row of daily) {
    if (row.date.slice(0, 7) !== loadedMonth) continue;
    const key = `${row.user_id}:${row.date}`;
    dailyCounts.set(key, (dailyCounts.get(key) ?? 0) + row.approved_count);
  }
  const items = data.items.map(person => ({
    ...person,
    approved_period: range.day
      ? (dailyCounts.get(`${person.user_id}:${range.day}`) ?? 0)
      : person.approved_month
  }));
  const total = range.day
    ? items.reduce((sum, person) => sum + person.approved_period, 0)
    : data.totals.approved_month;
  return { items, total, dailyCounts };
}
