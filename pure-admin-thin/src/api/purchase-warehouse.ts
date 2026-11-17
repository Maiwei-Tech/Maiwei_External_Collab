import { http } from "@/utils/http";

// 采购仓库 · 来货异常列表(§8.6)。后端 snake_case,前端映射为 exceptions.vue 的 ExceptionRecord。
export interface PurchaseExceptionRaw {
  id: number;
  source_row_id: number;
  order_sn: string;
  purchase_order_sn: string;
  item_id: number;
  product_name: string;
  sku: string;
  supplier_name: string;
  warehouse_name: string;
  logistics_company: string;
  logistics_order_no: string;
  node_code: string;
  node_name: string;
  node_status: string;
  attempt_no: number;
  quantity_expected: number;
  quantity_actual: number;
  quantity_exception: number;
  exception_type: string;
  exception_detail: string;
  size_remark: string;
  remark: string;
  handler_name: string;
  reviewer_name: string;
  developer?: string | null;
  purchaser?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  attachments?: { url: string; name?: string }[];
  extra: {
    resolution_status: string;
    prev_status?: string;
    reject_reason?: string;
    reviewed_at?: string;
    reviewer_name?: string;
  };
}

export const getPurchaseExceptions = () =>
  http.request<{ records: PurchaseExceptionRaw[] }>(
    "get",
    "/api/purchase-warehouse/exceptions"
  );

// 采购明细行(item_id 稳定键)的真实节点时间线 —— 异常详情主时间线用。
export interface FlowTimelineNode {
  id: number;
  node_code: string;
  node_name: string;
  node_status: string;
  attempt_no: number;
  is_current: boolean;
  handler_name?: string | null;
  quantity_expected?: number | null;
  quantity_actual?: number | null;
  quantity_exception?: number | null;
  exception_type?: string | null;
  exception_detail?: string | null;
  remark?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  created_at?: string | null;
}

export const getItemTimeline = (itemId: number) =>
  http.request<{ item_id: number; nodes: FlowTimelineNode[] }>(
    "get",
    `/api/purchase-warehouse/items/by-item-id/${itemId}/timeline`
  );

// 异常处理落库(轻量:处理状态/备注/补充图片)
export interface ExceptionUpdatePayload {
  resolution_status?: string;
  remark?: string;
  add_attachments?: { url: string; name?: string; kind?: string }[];
}

export const updateException = (id: number, data: ExceptionUpdatePayload) =>
  http.request<{ ok: boolean; node_id: number }>(
    "put",
    `/api/purchase-warehouse/exceptions/${id}`,
    { data }
  );

// 异常「申请关闭」复核(仅管理员):approve→已关闭;reject→回退 prev_status + 驳回原因
export const reviewException = (
  id: number,
  action: "approve" | "reject",
  reason?: string
) =>
  http.request<{ ok: boolean; node_id: number; action: string }>(
    "post",
    `/api/purchase-warehouse/exceptions/${id}/review`,
    { data: { action, reason } }
  );

/* 商品图片先保存本地，再经 COS 源对象与 CDN 字节校验后返回。
   使用独立 90s 上传预算，避免公共 HTTP 的 10s 默认值在外部核验时提前中断。
   失败保留原图，不能将超时视为已上传成功；不回退旧图床。 */
const UPLOAD_TIMEOUT = 90_000;

// 上传图片到图床,返回公网 URL(补充异常图片用,复用后端 /upload)
export const uploadWarehouseImage = (file: File) => {
  const fd = new FormData();
  fd.append("file", file);
  return http.request<{ ok: boolean; url: string; name?: string }>(
    "post",
    "/api/purchase-warehouse/upload",
    {
      data: fd,
      headers: { "Content-Type": "multipart/form-data" },
      timeout: UPLOAD_TIMEOUT
    }
  );
};
