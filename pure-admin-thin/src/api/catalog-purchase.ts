import { http } from "@/utils/http";

export interface CatalogIdentity {
  source_kind: "catalog";
  product_id: number;
  local_sku: string;
}

export type CatalogFirstPurchaseStatus =
  | "first_pending"
  | "planned"
  | "ordered"
  | "purchased"
  | "unknown";

export interface CatalogPurchaseRow extends CatalogIdentity {
  product_name: string;
  purchaser: string | null;
  image_url: string | null;
  created_at: string | null;
  operator: string | null;
  ownership_source:
    | "catalog_developer"
    | "supply_chain_requester"
    | "ownership_transfer"
    | "unknown";
  product_status: "新品" | "老品" | "待核对";
  first_purchase_status: CatalogFirstPurchaseStatus | "pending_verification";
  first_purchase_label: string;
  can_purchase: boolean;
  reason: string | null;
  has_offer: boolean;
  hidden_history_exists: boolean;
}

export interface CatalogPurchaseQueue {
  items: CatalogPurchaseRow[];
  total: number;
  page: number;
  page_size: number;
  operators: string[];
  history: {
    status: "partial" | "complete" | "unavailable";
    synced_at: string | null;
    live_checked_at?: string | null;
    note: string;
  };
}

export interface CatalogPurchaseQuery {
  operator?: string;
  first_purchase_status?: CatalogFirstPurchaseStatus;
  search?: string;
  page?: number;
  page_size?: number;
  refresh?: boolean;
}

/** 商品身份不随目标店铺或运营移交改变。 */
export const catalogPurchaseKey = (row: CatalogIdentity) =>
  JSON.stringify([row.product_id, row.local_sku.trim()]);

export const fetchCatalogPurchaseQueue = (
  query: CatalogPurchaseQuery,
  signal?: AbortSignal
) =>
  http.request<CatalogPurchaseQueue>(
    "get",
    "/api/restock-board/purchase-actions/catalog/queue",
    { params: query, signal, timeout: query.refresh ? 90_000 : 60_000 }
  );
