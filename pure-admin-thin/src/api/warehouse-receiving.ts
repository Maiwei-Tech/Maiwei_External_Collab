import { http } from "@/utils/http";
import { formatToken, getToken } from "@/utils/auth";

const BASE = "/api/purchase-warehouse/receiving";

/** 与 backend/purchase_warehouse/receiving/schemas.py 的 COMPANIES 保持一致 */
export const COMPANIES = [
  "迈为",
  "智汇创富",
  "火唛",
  "鼎诺",
  "众鑫环"
] as const;

export const MATCH_STATUS_TEXT: Record<string, string> = {
  matched: "已匹配",
  unmatched: "未匹配",
  pending: "源库不可达"
};

export const ARRIVAL_STATUS_TEXT: Record<string, string> = {
  normal: "正常",
  partial: "部分到货",
  damaged: "破损到货"
};

/**
 * 暂存位名录。
 *
 * ⚠️ 包裹上的 staging_location 是**收货那一刻的名字快照**,与这张名录之间没有外键。
 * 在这里改名或删除,只影响之后新登记的记录,历史记录原样保留旧名字。
 */
export interface StagingLocation {
  id: number;
  name: string;
}

const LOC = `${BASE}/staging-locations`;

export const listStagingLocations = () =>
  http.request<StagingLocation[]>("get", LOC);

export const createStagingLocation = (name: string) =>
  http.request<StagingLocation>("post", LOC, { data: { name } });

export const updateStagingLocation = (id: number, name: string) =>
  http.request<StagingLocation>("put", `${LOC}/${id}`, { data: { name } });

export const deleteStagingLocation = (id: number) =>
  http.request<{ ok: boolean }>("delete", `${LOC}/${id}`);

export interface ReceivingFilters {
  /** 起始日(含),YYYY-MM-DD */
  date_from?: string;
  /** 结束日(含),YYYY-MM-DD —— 后端自行转成开区间 */
  date_to?: string;
  company?: string;
  match_status?: string;
  arrival_status?: string;
  staging_location?: string;
  received_by_name?: string;
  /** 快递单号 / 采购单号 模糊匹配 */
  keyword?: string;
}

/** 同 PO 的独立收货箱统计，不受当前列表筛选日期、分页限制。 */
export interface ReceivingOrderProgress {
  order_sn: string;
  received_boxes: number;
  total_boxes: null;
  total_known: false;
}

/** 采购商品分别统计；未记录数量时保留 null，不以采购数或箱数补齐。 */
export interface PurchaseGoodsProgress {
  arrival_judgement?: "unknown" | "likely_complete" | "incomplete";
  order_sn: string;
  item_id: number;
  sku: string;
  product_name?: string | null;
  unit_label: string | null;
  purchase_quantity: number | null;
  purchase_quantity_source?: string | null;
  purchase_quantity_at?: string | null;
  purchase_quantity_lookup_at?: string | null;
  received_scope_confirmed?: boolean;
  quantity_note?: string | null;
  received_quantity: number | null;
  received_known_quantity: number;
  unrecorded_arrivals: number;
  checked_quantity: number | null;
  checked_known_quantity: number;
  unrecorded_batches: number;
  pending_quantity: number | null;
  not_arrived_quantity: number | null;
  exception_quantity: number | null;
}

export interface ReceivingPackage {
  package_id: number;
  logistics_no: string;
  match_status: string;
  matched_orders: {
    order_sn?: string;
    supplier_name?: string;
    sku_count?: number;
  }[];
  order_sns: string[];
  order_progress?: ReceivingOrderProgress[];
  goods_progress?: PurchaseGoodsProgress[];
  staging_location: string | null;
  arrival_status: string;
  company: string | null;
  remark: string | null;
  no_source: string;
  received_by_name: string | null;
  label_photo_url: string | null;
  package_photo_url: string | null;
  received_at: string | null;
}

export interface ReceivingPage {
  total: number;
  has_more: boolean;
  items: ReceivingPackage[];
}

export const listReceivingPackages = (
  params: ReceivingFilters & { offset?: number; limit?: number }
) => http.request<ReceivingPage>("get", `${BASE}/packages`, { params });

/**
 * 导出 xlsx。走原生 fetch 而非 http 实例 —— 需要拿 Content-Disposition 里的文件名,
 * 且返回的是二进制不是 JSON。与 api/daily-sales-sheet.ts 的导出同一套写法。
 */
export async function exportReceivingPackages(
  filters: ReceivingFilters
): Promise<{ blob: Blob; filename: string }> {
  const qs = new URLSearchParams();
  Object.entries(filters).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") qs.append(k, String(v));
  });
  const token = getToken();
  const resp = await fetch(`${BASE}/export?${qs.toString()}`, {
    headers: token?.accessToken
      ? { Authorization: formatToken(token.accessToken) }
      : {}
  });
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const data = await resp.json();
      if (typeof data?.detail === "string") msg = data.detail;
    } catch {
      // 二进制/空响应,保留 HTTP 状态
    }
    throw new Error(msg);
  }
  const disposition = resp.headers.get("content-disposition");
  const utf8 = disposition?.match(/filename\*=UTF-8''([^;]+)/i);
  const plain = disposition?.match(/filename="?([^";]+)"?/i);
  return {
    blob: await resp.blob(),
    filename: utf8?.[1]
      ? decodeURIComponent(utf8[1])
      : plain?.[1] || "收货记录.xlsx"
  };
}
