import { http } from "@/utils/http";
import { formatToken, getToken } from "@/utils/auth";
import type { AssemblyExceptionReceipt } from "./warehouse-assembly-exceptions";

/** 云仓质检。门禁是菜单 key `warehouse_qc`(后端 purchase_warehouse/qc/router.py 主 router) */
const BASE = "/api/purchase-warehouse/qc";

/**
 * 质检记录的状态词 —— 与后端 service.RECORD_STATUS_LABELS 同序同字。
 * 前九个是质检单元的,后两个是预检过的子件的。
 */
export const QC_RECORD_STATUSES = [
  "待质检",
  "质检中",
  "挂起",
  "运营驳回",
  "待运营确认",
  "待上板",
  "已上板",
  "已入库",
  "已终止",
  "预检通过",
  "预检异常"
] as const;

export interface QcRecordFilters {
  /** 起始日(含),YYYY-MM-DD */
  date_from?: string;
  /** 结束日(含),YYYY-MM-DD —— 后端自行转成开区间 */
  date_to?: string;
  /** 状态词,见 QC_RECORD_STATUSES */
  status?: string;
  /** 人员姓名,模糊匹配开工人 / 提交人 / 最后操作人 / 预检人 */
  operator?: string;
  /** SKU / 快递单 / 采购单 / 板号 */
  q?: string;
}

/**
 * 一行 = 一个质检单元(`row_type: "unit"`),或一件预检过的子件(`row_type: "kid"`)。
 * `at` 是排序与按日期筛选用的时间:单元取 完成 → 开工 → 建单 第一个有值的,子件取预检时间。
 */
export interface QcRecord {
  key: string;
  row_type: "unit" | "kid";
  unit_id: number | null;
  item_id: number | null;
  sku: string | null;
  target_sku: string | null;
  /** 子件行才有:所属组合品的 SKU */
  combo_sku: string | null;
  product_name: string | null;
  kind: string | null;
  kind_label: string;
  is_new_product: boolean;
  status_label: string;
  qc_started_by_name: string | null;
  submitted_by_name: string | null;
  qc_user_name: string | null;
  precheck_by_name: string | null;
  /** 人员一栏的文字(与导出同一份),如「开工 张三 · 提交 李四」 */
  people: string;
  qc_started_at: string | null;
  qc_at: string | null;
  precheck_at: string | null;
  at: string | null;
  logistics_nos: string[];
  order_sns: string[];
  board_no: string | null;
  plan_sn: string | null;
  exception_ids: number[];
  assembly_exception_reports?: AssemblyExceptionReceipt[];
}

export interface QcRecordPage {
  total: number;
  rows: QcRecord[];
}

export const listQcRecords = (
  params: QcRecordFilters & { offset?: number; limit?: number }
) => http.request<QcRecordPage>("get", `${BASE}/records`, { params });

/**
 * 导出 xlsx。走原生 fetch 而非 http 实例 —— 要拿 Content-Disposition 里的文件名和
 * 两个计数响应头,且返回的是二进制不是 JSON。
 * 🔴 不能 `window.open(url)` / `<a href>` 直连:端点要 Authorization 头,那样必 401。
 *
 * `total` 是命中总数,`exported` 是实际导出的条数(后端有上限)—— 两者不等时页面要说出来。
 */
export async function exportQcRecords(filters: QcRecordFilters): Promise<{
  blob: Blob;
  filename: string;
  total: number;
  exported: number;
}> {
  const qs = new URLSearchParams();
  Object.entries(filters).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") qs.append(k, String(v));
  });
  const token = getToken();
  const resp = await fetch(`${BASE}/records/export?${qs.toString()}`, {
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
  const total = Number(resp.headers.get("x-records-total") ?? NaN);
  const exported = Number(resp.headers.get("x-records-exported") ?? NaN);
  return {
    blob: await resp.blob(),
    filename: utf8?.[1]
      ? decodeURIComponent(utf8[1])
      : plain?.[1] || "质检记录.xlsx",
    total,
    exported
  };
}
