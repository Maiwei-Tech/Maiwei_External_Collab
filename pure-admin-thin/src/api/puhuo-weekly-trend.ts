import { http } from "@/utils/http";

/** 周趋势考核 —— 后端 `backend/mwkj2_api/inventory_router.py` `/api/puhuo-weekly-trend` 的契约。 */

export interface TrendWeek {
  week_start: string;
  week_end: string;
  period: string;
  has_data: boolean;
  profit: number;
  sales: number;
  revenue: number;
  revenue_usd: number;
  active_asins: number;
  active_days: number;
  profit_change: number | null;
  sales_change: number | null;
  profit_effective_decline: boolean;
  sales_effective_decline: boolean;
}

export interface Governance {
  code:
    | "observe"
    | "relaxed"
    | "normal"
    | "warning"
    | "remediation_1"
    | "remediation_2"
    | "elimination";
  label: string;
  tone: "neutral" | "positive" | "warning" | "danger";
  metric: string | null;
  streak: number;
  latest_change: number | null;
  profit_streak: number;
  sales_streak: number;
  action: string;
  next_check: string;
}

export interface TrendOperator {
  operator_name: string;
  team: string | null;
  leader: string | null;
  assess_month: number | null;
  sell_start: string | null;
  last_month_profit: number | null;
  forecast_expected: number | null;
  governance: Governance;
  weeks: TrendWeek[];
}

export interface WeeklyTrendReport {
  period?: {
    month: string;
    start: string;
    end: string;
    historical: boolean;
    review: boolean;
  } | null;
  as_of: string;
  latest_week_start: string;
  params: {
    effective_decline_pct: number;
    observe_weeks: number;
    relax_profit_cny: number;
    remediation_trigger: number;
    weeks: number;
  };
  restatement_note: string;
  /** 全公司匿名执行统计(状态标签→人数),制度在动的证据;失败为 null */
  company_summary?: Record<string, number> | null;
  operators: TrendOperator[];
}

/** 预警队列富信息(与负责人看板同一接口同一缓存);运营账号只拿到自己。
 *  字段口径以 person.html 的 render(r) 为准 —— 本页卡片是那一行的复刻。 */
export interface WatchTrendPoint {
  period?: string;
  profit: number;
  sales: number;
  has_data: boolean;
}
export interface SiteAssessmentStage {
  status: string;
  reason?: string | null;
  month: number | null;
  minimum: number | null;
  actual?: number | null;
  at_risk?: boolean | null;
}
export interface WatchRow {
  operator_name: string;
  team?: string | null;
  assess_month: number | null;
  /** 与负责人看板同源的周治理状态 */
  governance?: Governance;
  watch?: { level: string; reasons?: string[] };
  absolute: {
    assessment_configured?: boolean;
    target_status?: string | null;
    target_reason?: string | null;
    site_assessments?: {
      site: string;
      current: SiteAssessmentStage;
      next: SiteAssessmentStage;
    }[];
    mtd: number | null;
    current_target: number | null;
    current_target_upper?: number | null;
    current_target_cultivate?: number | null;
    personal_goal?: number | null;
    historical_goal?: {
      target: number;
      reported_actual: number;
    } | null;
    verdict: string | null;
    next_assess_month: number | null;
    next_target: number | null;
    next_at_risk: boolean | null;
    next_pace_lift?: number | null;
    next_outlook_status?: string | null;
    next_projected_profit?: number | null;
    next_projection_method?: string | null;
    current_week_growth?: number | null;
    next_growth_gap?: number | null;
    required_daily?: number | null;
    recent_daily?: number | null;
  };
  trend?: WatchTrendPoint[];
  cohort: {
    cohort_label?: string | null;
    rank: number | null;
    peers: number | null;
    assess_month?: number | null;
    median_mtd?: number | null;
    metrics?: Record<string, { rank?: number | null }>;
    members?: { rank: number; name: string; mtd: number }[];
  } | null;
  operations: Record<string, number | boolean | null>;
  talking_point: string | null;
  /** 真实考核动作(与铺货店铺总览一致,含资金宽限/超额倒计时) */
  policy?: { status: string; tone: string; action: string };
}

export interface ConversationAction {
  id: number;
  operator_name: string;
  action_text: string;
  created_by_name: string;
  created_at: string;
}

export const getWatchlistSelf = (options?: {
  operator?: string;
  signal?: AbortSignal;
  period?: AssessmentPeriod;
}) =>
  http.request<{ as_of: string; operators: WatchRow[] }>(
    "get",
    "/api/puhuo-watchlist",
    {
      timeout: 60000,
      params: {
        include_policy: false,
        ...options?.period,
        ...(options?.operator ? { operator: options.operator } : {})
      },
      signal: options?.signal
    }
  );

export interface AssessmentPeriod {
  start_date?: string;
  end_date?: string;
}

export const getAssessmentCard = (
  operator: string,
  signal?: AbortSignal,
  period?: AssessmentPeriod
) =>
  http.request<
    Omit<WeeklyTrendReport, "operators"> & {
      operator: TrendOperator | null;
      watch: WatchRow | null;
    }
  >("get", "/api/puhuo-assessment-card", {
    params: { operator, ...period },
    signal,
    timeout: 30000
  });

// 冷缓存时要等铺货考核全量重算(实测 ~10s),不能用通用 10s 超时(同数字化分配 60s 先例)。
export const getWeeklyTrend = (
  operator?: string,
  signal?: AbortSignal,
  period?: AssessmentPeriod
) =>
  http.request<WeeklyTrendReport>("get", "/api/puhuo-weekly-trend", {
    timeout: 60000,
    params: { ...(operator ? { operator } : {}), ...period },
    signal
  });

export const getConversationActions = (operatorNames: string[]) =>
  http.request<{
    actions: Record<string, ConversationAction[]>;
    writable_operators: string[];
  }>("get", "/api/puhuo-watchlist/conversation-actions", {
    params: { operator_names: operatorNames },
    timeout: 30000
  });

export const createConversationAction = (payload: {
  operator_name: string;
  action_text: string;
}) =>
  http.request<ConversationAction>(
    "post",
    "/api/puhuo-watchlist/conversation-actions",
    { data: payload, timeout: 30000 }
  );
