import { http } from "@/utils/http";

export interface ArrivalCompensationIdentity {
  sid: string;
  asin: string;
  seller_sku: string;
}

export type ArrivalExceptionSyncStatus =
  | "ready"
  | "stale"
  | "never"
  | "unavailable";

export interface ArrivalExceptionRecord {
  source_id: number;
  source_name: string;
  source_row: number;
  sku: string;
  combo_sku: string;
  purchase_order: string;
  bad_quantity: number | null;
  quantity_status: "present" | "missing" | "invalid";
  quantity_scope: "row" | "merged";
  merged_bad_quantity: number | null;
  quantity_range: string;
  detail: string;
  handling_result: string;
  handling_date: string;
  replenishment: string;
  source_url: string;
  kind: "matched" | "needs_review";
  scope: "product" | "component" | "reference";
}

export interface ArrivalExceptionSourceSummary {
  source_id: number;
  source_name: string;
  registeredBadQuantity: number | null;
  numericRowCount: number;
  reviewRowCount: number;
}

/** 异常数量只作标注；null 表示未取得，不是已核实的 0。 */
export interface ArrivalCompensation {
  status: ArrivalExceptionSyncStatus | "pending_source";
  identity: ArrivalCompensationIdentity & {
    local_sku: string | null;
    shop: string | null;
    operator: string | null;
  };
  source: { name: string | null; checkedAt: string | null };
  exceptionSync?: {
    status: ArrivalExceptionSyncStatus;
    synced_at: string | null;
    revision: number;
    sources: Array<{
      source_id: number;
      source_name: string;
      status: ArrivalExceptionSyncStatus;
      synced_at: string | null;
      revision: number;
    }>;
  };
  purchaseEvidence?: {
    status: "complete" | "pending" | "unavailable";
    signedPurchaseOrders: string[];
    syncedAt?: string | null;
    note: string;
  };
  sourceSummaries?: ArrivalExceptionSourceSummary[];
  matchStatus?: "matched" | "none" | "pending";
  adjustmentQuantity: null;
  includedInAvailable: false;
  records: ArrivalExceptionRecord[] | null;
  note: string;
}

export const fetchArrivalCompensation = (
  identity: ArrivalCompensationIdentity,
  signal?: AbortSignal
) =>
  http.request<ArrivalCompensation>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(identity.asin)}/arrival-compensation`,
    {
      params: { sid: identity.sid, seller_sku: identity.seller_sku },
      signal
    }
  );
