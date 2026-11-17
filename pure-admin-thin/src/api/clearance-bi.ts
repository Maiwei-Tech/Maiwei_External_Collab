import { http } from "@/utils/http";

/** 清退平台 BI(eMAG / Temu / SHEIN)—— 后端 `backend/clearance_bi/router.py` 的契约。 */

export type ClearancePlatform = "emag" | "temu" | "shein";
export type WeekStatus = "ok" | "partial" | "failed";

export interface ClearanceWeekRow {
  week_start: string;
  week_end: string;
  /** null = 这一项没采到(不是 0),原因见 error */
  sales_qty: number | null;
  /** SHEIN / Temu:这周有几天有数据(< 7 说明采集缺天);eMAG 无每日明细为 null */
  sales_days: number | null;
  sales_note: string | null;
  platform_stock: number | null;
  platform_stock_note: string | null;
  local_stock: number | null;
  local_stock_note: string | null;
  /** 平台仓 + 本地仓;任一项缺则 null */
  total_stock: number | null;
  /** 上周合计库存 − 本周合计库存;任一周缺或中间断周则 null */
  consumption: number | null;
  stat_date: string | null;
  collected_at: string | null;
  status: WeekStatus;
  error: string | null;
}

export interface ClearancePlatformSeries {
  platform: ClearancePlatform;
  label: string;
  local_warehouse: string;
  /** 按 week_start 升序 */
  weeks: ClearanceWeekRow[];
  latest: ClearanceWeekRow | null;
}

export interface ClearanceWeeklyResponse {
  weeks: Array<{ week_start: string; week_end: string }>;
  platforms: ClearancePlatformSeries[];
  latest_week: { week_start: string } | null;
  last_collected_at: string | null;
}

export const getClearanceWeekly = (weeks = 12) => {
  return http.request<ClearanceWeeklyResponse>(
    "get",
    "/api/clearance-bi/weekly",
    { params: { weeks } }
  );
};
