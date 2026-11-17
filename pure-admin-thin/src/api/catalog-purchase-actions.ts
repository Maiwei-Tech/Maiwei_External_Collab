import { http } from "@/utils/http";
import type { CatalogIdentity, CatalogPurchaseRow } from "./catalog-purchase";
import type {
  PurchaseAction,
  PurchasePlanCheckRow,
  WarehouseRecommendation
} from "./purchase-actions";

export interface CatalogPurchaseOptions {
  identity: CatalogIdentity;
  product_name: string;
  purchaser: string | null;
  operator: string;
  shops: Array<{ sid: string; name: string }>;
  default_plan_sid: string | null;
  warehouses: Array<{ wid: number; name: string }>;
  default_wid: number | null;
  warehouse_recommendation?: WarehouseRecommendation | null;
  pending_actions: Array<{ id: string; status: string }>;
  blocked_by_pending: boolean;
}
export interface CatalogCheckTarget extends CatalogIdentity {
  plan_sid: string;
  exclude_action_id?: string;
}
export interface CatalogPurchaseCheckRow {
  identity: CatalogIdentity;
  plan_sid: string;
  status: "clear" | "existing" | "unknown";
  fingerprint: string;
  first_purchase_status: CatalogPurchaseRow["first_purchase_status"];
  first_purchase_label: string;
  purchases: PurchasePlanCheckRow["purchases"];
  hidden_history_exists: boolean;
  note: string;
  sync_warning?: string;
}
export interface CatalogPurchaseCheck {
  checked_at: string;
  rows: CatalogPurchaseCheckRow[];
}
export interface CatalogPlanItem extends CatalogCheckTarget {
  quantity: number;
  wid: number;
  expect_date: string | null;
  remark: string;
  check_fingerprint: string;
  allow_existing: boolean;
}
export interface CatalogPurchaseAction extends Omit<PurchaseAction, "payload"> {
  payload: Omit<PurchaseAction["payload"], "targets"> & {
    catalog_batch: true;
    catalog_items: CatalogPlanItem[];
    targets: CatalogCheckTarget[];
  };
}
const base = "/api/restock-board/purchase-actions/catalog";
export const catalogPurchaseOptions = (
  identity: CatalogIdentity & { plan_sid?: string },
  signal?: AbortSignal
) =>
  http.request<CatalogPurchaseOptions>("post", `${base}/options`, {
    data: identity,
    signal,
    timeout: 60_000
  });
export const catalogPurchaseOptionsBatch = (
  items: Array<CatalogIdentity & { plan_sid?: string }>,
  signal?: AbortSignal
) => http.request<{ items: CatalogPurchaseOptions[] }>("post", `${base}/options-batch`, {
  data: { items }, signal, timeout: 60_000
});
export const checkCatalogPurchases = (
  targets: CatalogCheckTarget[],
  signal?: AbortSignal
) =>
  http.request<CatalogPurchaseCheck>("post", `${base}/check`, {
    data: { targets },
    signal,
    timeout: 90_000
  });
export const previewCatalogPurchaseBatch = (
  items: CatalogPlanItem[],
  remark: string
) =>
  http.request<CatalogPurchaseAction>("post", `${base}/preview`, {
    data: { items, remark },
    timeout: 90_000
  });
export const readCatalogPurchaseAction = (id: string, signal?: AbortSignal) =>
  http.request<CatalogPurchaseAction>(
    "get",
    `${base}/${encodeURIComponent(id)}`,
    { timeout: 60_000, signal }
  );
export const executeCatalogPurchaseAction = (id: string) =>
  http.request<CatalogPurchaseAction>(
    "post",
    `${base}/${encodeURIComponent(id)}/execute`,
    { timeout: 90_000 }
  );
