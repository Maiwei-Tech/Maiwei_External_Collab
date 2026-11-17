import type { ClearancePlatformSeries, ClearanceWeekRow } from "@/api/clearance-bi";

/** 同周三平台数据齐全才给合计，缺行 / 缺值不当作零。 */
export function weeklyTotal(
  platforms: ClearancePlatformSeries[],
  weeks: Array<{ week_start: string }>,
  pick: (row: ClearanceWeekRow) => number | null
): Array<number | null> {
  const maps = ["emag", "temu", "shein"].map(platform =>
    new Map(
      (platforms.find(p => p.platform === platform)?.weeks ?? []).map(row =>
        [row.week_start, pick(row)] as const
      )
    )
  );
  return weeks.map(week => {
    const values = maps.map(rows => rows.get(week.week_start));
    return values.every((value): value is number => typeof value === "number")
      ? values.reduce((sum, value) => sum + value, 0)
      : null;
  });
}
