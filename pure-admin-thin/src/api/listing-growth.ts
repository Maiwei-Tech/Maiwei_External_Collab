import { http } from "@/utils/http";

export interface GrowthPeriod {
  run_date: string;
  previous_start: string;
  previous_end: string;
  current_start: string;
  current_end: string;
}
export interface GrowthAlert {
  asin: string;
  previous_units: number;
  units: number;
  multiple: number;
  increase: number;
  ranking: {
    ranks: { kind: string; category: string; value: number }[];
    as_of?: string;
    complete: boolean;
    reason: string;
  };
}
export interface GrowthReport extends GrowthPeriod {
  id: number;
  shop: string;
  person: string;
  market: string;
  status: string;
  message: string;
  checked_count: number | null;
  alert_count: number | null;
  rank_complete_count: number;
  rank_missing_count: number;
  updated_at: string;
  alerts?: GrowthAlert[];
  missing_days?: string[];
  verified_zero_days?: string[];
  invalid_asins?: string[];
  problem?: string;
  deliveries?: {
    part: number;
    person: string;
    status: string;
    message_id?: string;
    problem?: string;
    updated_at?: string;
  }[];
}
export interface GrowthMeta {
  default_run_date: string;
  periods: GrowthPeriod[];
  shops: { shop: string; person: string }[];
}
const root = "/api/amz-daily-sheet/growth-reports";
export const getGrowthMeta = () =>
  http.request<GrowthMeta>("get", `${root}/meta`);
export const getGrowthReports = (params: {
  run_date?: string;
  shop?: string;
  page: number;
}) =>
  http.request<{ total: number; items: GrowthReport[] }>("get", root, {
    params
  });
export const getGrowthReport = (id: number) =>
  http.request<GrowthReport>("get", `${root}/${id}`);
