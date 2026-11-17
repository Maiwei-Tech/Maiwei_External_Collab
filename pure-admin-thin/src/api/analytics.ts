import { http } from "@/utils/http";

/** 埋点上报入参(仅页面访问) */
export interface TrackPayload {
  path: string;
  title?: string;
  collection_version?: 1 | 2;
}

export interface UsageKpi {
  active_today: number;
  views_today: number;
  active_7d: number;
  users_total_seen: number;
}

export interface TrendPoint {
  date: string;
  views: number;
  active_users: number;
}

export interface TopPage {
  path: string;
  title?: string | null;
  views: number;
}

export interface UserActivityRow {
  user_id: number | null;
  username: string | null;
  views: number;
  active_days: number;
  last_active: string | null;
  top_path: string | null;
}

export interface UsageSummary {
  days: number;
  kpi: UsageKpi;
  trend: TrendPoint[];
  top_pages: TopPage[];
  user_activity: UserActivityRow[];
}

export interface UsageEventRow {
  user_id: number | null;
  username: string | null;
  path: string;
  title?: string | null;
  created_at?: string | null;
}

export interface UserTrendPoint {
  date: string;
  views: number;
}

export interface UsageUserDetail {
  days: number;
  user: {
    user_id: number | null;
    username: string | null;
  };
  kpi: {
    views: number;
    active_days: number;
    last_active: string | null;
    page_count: number;
  };
  trend: UserTrendPoint[];
  top_pages: TopPage[];
  recent_events: UsageEventRow[];
}

export interface UsagePageDetail {
  days: number;
  page: {
    path: string;
    title?: string | null;
  };
  kpi: {
    views: number;
    active_users: number;
    last_active: string | null;
    active_days: number;
  };
  trend: TrendPoint[];
  top_users: Array<{
    user_id: number | null;
    username: string | null;
    views: number;
    last_active: string | null;
  }>;
  recent_events: UsageEventRow[];
}

export interface FrequentShortcut {
  type: "tool";
  id: number;
  name: string;
  icon?: string | null;
  route: string;
  views: number;
  last_visited: string | null;
}

/** 上报一条页面访问(fire-and-forget,失败无副作用) */
export const trackPageView = (data: TrackPayload) =>
  http.request<{ ok: boolean }>("post", "/api/usage-analytics/track", { data });

/** 使用情况聚合(admin) */
export const getUsageSummary = (days = 14) =>
  http.request<UsageSummary>("get", "/api/usage-analytics/summary", {
    params: { days }
  });

export const getUsageUserDetail = (userId: number, days = 14) =>
  http.request<UsageUserDetail>(
    "get",
    `/api/usage-analytics/users/${userId}/detail`,
    { params: { days } }
  );

export const getUsagePageDetail = (path: string, days = 14) =>
  http.request<UsagePageDetail>("get", "/api/usage-analytics/pages/detail", {
    params: { path, days }
  });

export const getMyFrequentShortcuts = (days = 30, limit = 8) =>
  http.request<FrequentShortcut[]>(
    "get",
    "/api/usage-analytics/me/frequent-shortcuts",
    { params: { days, limit } }
  );
