import { http } from "@/utils/http";

/** 操作日志一条记录 */
export interface OpLogItem {
  id: number;
  sku: string | null;
  groupId: number | null;
  eventType: string;
  eventLabel: string;
  module: string | null; // 'artwork' | 'ops' | null
  actor: string | null;
  actorUid: string | null;
  title: string | null;
  detail: any;
  occurredAt: string | null;
}

export interface OpLogResponse {
  total: number;
  page: number;
  pageSize: number;
  items: OpLogItem[];
  canViewAll?: boolean;
}

export interface OpLogQuery {
  module?: string;
  event_type?: string;
  actor?: string;
  actor_uid?: string;
  sku?: string;
  group_id?: number;
  date_from?: string;
  date_to?: string;
  real_only?: boolean;
  page?: number;
  page_size?: number;
}

export interface OpLogFilters {
  eventTypes: { value: string; label: string }[];
  actors: { actorUid: string; actor: string; count: number }[];
  modules: { value: string; label: string }[];
  canViewAll?: boolean;
}

/** 查询操作日志(admin / 授权主管) */
export const getOpLogRecords = (params: OpLogQuery = {}) =>
  http.request<OpLogResponse>("get", "/api/op-log/records", { params });

/** 下拉筛选项(动作枚举 + 近 30 天真人操作人) */
export const getOpLogFilters = () =>
  http.request<OpLogFilters>("get", "/api/op-log/filters");

/** 前端点击埋点上报(工作台按钮调用;fire-and-forget) */
export const trackOp = (body: {
  module?: string;
  action: string;
  target?: string;
  sku?: string;
  group_id?: number;
  detail?: any;
}) => http.request("post", "/api/op-log/track", { data: body });
