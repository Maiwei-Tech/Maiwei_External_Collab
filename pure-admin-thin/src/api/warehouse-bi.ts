import { http } from "@/utils/http";

export type ReviewPeriod = "7d" | "14d" | "30d" | "month";

export interface PlanSummary {
  today_new_count: number;
  yesterday_pending_count: number;
  backlog_count: number;
  pending_sku_count: number;
  pending_total_quantity: number;
}

export interface ShippingPlan {
  serial_number: string;
  status: string;
  approval_name: string;
  start_time: string;
  initiator: string;
  initiator_department: string;
  delivery_store: string;
  delivery_country: string;
  delivery_date: string;
  transport_mode: string;
  current_node?: string;
}

export interface PendingSku {
  sku_code: string;
  product_name: string;
  total_quantity: number;
  delivery_store: string;
  transport_channel: string;
  serial_number?: string;
}

export interface WorkloadKpi {
  completed_count: number;
  completed_quantity: number;
  avg_hours: number | null;
  issue_count: number;
  week_completed_count: number;
  week_completed_quantity: number;
}

export interface WorkloadTrendPoint {
  date: string;
  completed_count: number;
  quantity: number;
}

export interface RoleWorkload {
  role_key: string;
  role_name: string;
  order_count: number;
  sku_line_count: number;
  quantity: number;
  handler_count: number;
  missing_handler_count: number;
}

export interface HandlerWorkload {
  handler: string;
  role_key: string;
  role_name: string;
  order_count: number;
  sku_line_count: number;
  quantity: number;
}

export interface WorkloadIssue {
  key: string;
  label: string;
  count: number;
  description: string;
}

export interface WorkloadReview {
  period_code: ReviewPeriod;
  period_label: string;
  period_days: number;
  period_start: string;
  period_end: string;
  kpi: WorkloadKpi;
  trend: WorkloadTrendPoint[];
  role_summary: RoleWorkload[];
  top_handlers: HandlerWorkload[];
  issues: WorkloadIssue[];
}

export interface WarehouseBISummaryResponse {
  summary: PlanSummary;
  today_plans: ShippingPlan[];
  yesterday_plans: ShippingPlan[];
  backlog_plans: ShippingPlan[];
  pending_skus: PendingSku[];
  workload_review?: WorkloadReview;
  scope_label?: string;
}

export const getWarehouseBISummary = (reviewPeriod: ReviewPeriod = "30d") => {
  return http.request<WarehouseBISummaryResponse>(
    "get",
    "/api/warehouse-bi/summary",
    {
      params: { review_period: reviewPeriod }
    }
  );
};
