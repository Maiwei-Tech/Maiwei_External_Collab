/**
 * 公司作息日历 —— 默认规则 + 覆盖合并 + 月历网格构造。
 *
 * 后端表**只存例外**,查不到的日期在这里按默认规则算(周末休息 / 平日上班)。
 * 这样即使 HR 没维护、或者只维护到今年为止,日历依然显示正确,不会变成一片空白。
 */
// @ts-expect-error Node's experimental TypeScript runner needs the extension.
import { lunarOf, type LunarInfo } from "./lunar/index.ts";

export type DayType = "workday" | "rest" | "holiday" | "makeup";

export const DAY_TYPE_LABEL: Record<DayType, string> = {
  workday: "工作日",
  rest: "休息日",
  holiday: "假期",
  makeup: "调休补班"
};

export interface DayOverride {
  day: string; // YYYY-MM-DD
  day_type: DayType;
  note?: string | null;
  updated_by_name?: string | null;
  updated_at?: string | null;
}

export interface DayCell {
  dateKey: string;
  date: Date;
  day: number;
  inCurrentMonth: boolean;
  isToday: boolean;
  /** 0 = 周日 */
  weekday: number;
  dayType: DayType;
  note?: string | null;
  /** true = 这一天是 HR 录的例外,false = 按默认规则算出来的 */
  fromOverride: boolean;
  lunar: LunarInfo | null;
}

export function dateKeyOf(date: Date): string {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function defaultDayType(date: Date): DayType {
  const wd = date.getDay();
  return wd === 0 || wd === 6 ? "rest" : "workday";
}

export function isRestType(t: DayType): boolean {
  return t === "rest" || t === "holiday";
}

/**
 * 构造 6×7 = 42 格月历。首格恒为当月 1 号所在周的周日。
 *
 * 前后补格**也吃覆盖**:不然 9 月网格里的 10-01 会显示成普通工作日,
 * 而 10 月网格里同一天是国庆,同一个日期两种说法。
 */
export function buildMonthCells(
  year: number,
  month0: number,
  overrides: Map<string, DayOverride>,
  today: Date = new Date()
): DayCell[] {
  const todayKey = dateKeyOf(today);
  const firstWeekday = new Date(year, month0, 1).getDay();
  const cells: DayCell[] = [];

  for (let i = 0; i < 42; i += 1) {
    const date = new Date(year, month0, 1 - firstWeekday + i);
    const dateKey = dateKeyOf(date);
    const ov = overrides.get(dateKey);
    cells.push({
      dateKey,
      date,
      day: date.getDate(),
      inCurrentMonth: date.getMonth() === month0 && date.getFullYear() === year,
      isToday: dateKey === todayKey,
      weekday: date.getDay(),
      dayType: ov ? ov.day_type : defaultDayType(date),
      note: ov?.note ?? null,
      fromOverride: !!ov,
      lunar: lunarOf(date)
    });
  }
  return cells;
}

/**
 * 某一天的作息类型。HR 录过就用录的,没录按默认规则算。
 *
 * 这是 `buildMonthCells` 之外的单日入口 —— 开品周计划要按这个判「这天上不上班」,
 * 不能自己写一份「周一到周五」:2026-09-20 是中秋调休**补班**(周日要上班),
 * 2026-09-25 是中秋**假期**(周五不上班),写死星期几两头都错。
 */
export function dayTypeAt(
  dateKey: string,
  overrides: Map<string, DayOverride>
): DayType {
  const hit = overrides.get(dateKey);
  if (hit) return hit.day_type;
  const [y, m, d] = dateKey.split("-").map(Number);
  return defaultDayType(new Date(y, m - 1, d));
}

/** 这天要不要上班。makeup(调休补班)算上班,holiday / rest 不算。 */
export function isWorkdayAt(
  dateKey: string,
  overrides: Map<string, DayOverride>
): boolean {
  return !isRestType(dayTypeAt(dateKey, overrides));
}

/**
 * 表头小标签 —— **只标 HR 录的例外**,默认规则算出来的那些不标。
 *
 * 普通周六写「休息日」是噪音;2026-09-26(周六)被录成 holiday 就要写「假期」,
 * 因为「这天是中秋假不是普通周末」是排计划时真的要看见的一条信息。
 */
export function dayTypeTag(
  dateKey: string,
  overrides: Map<string, DayOverride>
): string {
  const type = dayTypeAt(dateKey, overrides);
  const [y, m, d] = dateKey.split("-").map(Number);
  return type === defaultDayType(new Date(y, m - 1, d))
    ? ""
    : DAY_TYPE_LABEL[type];
}
