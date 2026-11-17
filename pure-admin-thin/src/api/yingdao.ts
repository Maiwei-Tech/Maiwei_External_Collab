import { http } from "@/utils/http";

export interface ShippingOrderRow {
  serial_number: string;
  instance_code: string;
  status: string;
  current_node: string;
  initiator: string;
  delivery_store: string;
  can_trigger: boolean;
  refuse_reason: string;
  trigger_mode: "api" | "file";
}

export interface ShippingOrderDetail extends ShippingOrderRow {
  approval_links: { pc: string; mobile: string };
}

export interface TriggerResult {
  outcome: "ok" | "rejected" | "unknown" | "queued";
  job_uuid?: string;
  task_id?: string;
  error?: string;
  notified?: boolean;
}

export interface FileTaskStatus {
  task_id: string;
  serial_number: string;
  status: "queued" | "leased" | "emitted" | "uncertain";
  error?: string;
}

/**
 * 触发端点同步执行,后端注释算过**最坏 ~90 秒**
 * (取 token 10s + job/start 30s + 鉴权失败重签重发 10+30s + 群通知 10s)。
 * PureHttp 默认 timeout 是 10s —— 不覆盖的话正常单子都会被前端提前掐断,
 * 而后端还在跑:用户看到的是网络错误,实际可能已经拉起了影刀,
 * 这正是最不该发生的那种「不知道到底跑没跑」。留 20s 余量。
 */
const TRIGGER_TIMEOUT = 110_000;

export const listShippingOrders = (params: {
  q?: string;
  days?: number;
  page?: number;
  page_size?: number;
}) =>
  http.request<{ total: number; items: ShippingOrderRow[] }>(
    "get",
    "/api/yingdao/shipping-orders",
    { params }
  );

export const getShippingOrder = (serial: string) =>
  http.request<ShippingOrderDetail>(
    "get",
    `/api/yingdao/shipping-orders/${serial}`
  );

export const triggerShippingOrder = (serial: string) =>
  http.request<TriggerResult>(
    "post",
    `/api/yingdao/shipping-orders/${serial}/trigger`,
    { timeout: TRIGGER_TIMEOUT }
  );

export const getShippingOrderFileTask = (taskId: string) =>
  http.request<FileTaskStatus>(
    "get",
    `/api/yingdao/file-tasks/${encodeURIComponent(taskId)}`
  );
