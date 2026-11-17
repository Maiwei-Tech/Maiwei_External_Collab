import type { ClearancePlatform, ClearanceWeekRow } from "@/api/clearance-bi";

/** 取数状态与日期覆盖分开；eMAG 只提供周值，不能推断每日覆盖。 */
export function salesCoverage(
  platform: ClearancePlatform,
  row: Pick<ClearanceWeekRow, "sales_qty" | "sales_days">
) {
  if (row.sales_qty === null) return { text: "销量未采到", incomplete: true };
  if (platform === "emag" && row.sales_days === null) {
    return { text: "按周采集，无每日明细", incomplete: false };
  }
  if (row.sales_days === null)
    return { text: "销售日期覆盖未知", incomplete: true };
  return {
    text:
      row.sales_days < 7
        ? `仅覆盖 ${row.sales_days}/7 天`
        : `覆盖 ${row.sales_days}/7 天`,
    incomplete: row.sales_days < 7
  };
}
