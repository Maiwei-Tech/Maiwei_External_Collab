import { http } from "@/utils/http";
import type { PurchaseAction } from "./purchase-actions";

export interface PurchasePlanRecord extends PurchaseAction {
  owner_id: number;
  owner_name: string;
  updated_at: string;
  sku_count: number;
  quantity: number;
  source: "catalog" | "offer";
  can_retry: boolean;
  can_reconcile: boolean;
  rows: Array<{ sku: string; sid: string; wid: number | null; shop_name?: string; warehouse_name?: string; quantity: number; remark: string; expect_date?: string; purchaser?: string }>;
}
const base = "/api/restock-board/purchase-actions/records/plans";
export const fetchPurchasePlanRecords = (page: number, signal?: AbortSignal) =>
  http.request<{ items: PurchasePlanRecord[]; total: number; scope: "all" | "mine" }>("get", base, { params: { page, page_size: 20 }, signal });
export const reconcilePurchasePlanRecord = (id: string, signal?: AbortSignal) =>
  http.request<PurchaseAction>("post", `${base}/${encodeURIComponent(id)}/reconcile`, { signal, timeout: 90_000 });
export const retryPurchasePlanRecord = (id: string) =>
  http.request<PurchaseAction>("post", `${base}/${encodeURIComponent(id)}/retry`, { timeout: 180_000 });
