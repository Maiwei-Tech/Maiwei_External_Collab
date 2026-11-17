import { http } from "@/utils/http";

export interface RestockRow {
  asin: string;
  sid: string;
  shop_name?: string | null;
  seller_sku: string;
  local_sku: string;
  title: string;
  product_name?: string | null;
  image_url: string | null;
  marketplace: string | null;
  shelf_days: number | null;
  /** 兼容字段：与 fba_current 同义，口径为可售 + 预留。 */
  fba_total: number | null;
  fba_current: number | null;
  /** 已发在途 + 入库中，不含计划入库。 */
  fba_inbound: number | null;
  fba_planned: number | null;
  fba_total_available: boolean;
  fba_source:
    | "fba_v2_seller_group"
    | "fba_history_fallback"
    | "unavailable"
    | "lingxing_api";
  fba_breakdown_complete: boolean;
  fba_breakdown: {
    sellable: number | null;
    reserved: number | null;
    reserved_fc_transfers: number | null;
    reserved_fc_processing: number | null;
    reserved_customer_orders: number | null;
    inbound_working: number | null;
    inbound_shipped: number | null;
    inbound_receiving: number | null;
    total_fulfillable: number | null;
    unsellable: number | null;
    researching: number | null;
  };
  fba_scope?: {
    kind: "seller_group_offer" | "history_offer";
    shop_name: string;
    matched_by: "shop_name_in_seller_group+asin+seller_sku" | "sid+asin+msku";
    offer_attribution: boolean;
    store_attribution: boolean;
    inventory_pool_shared: boolean;
    warehouses: string[];
    fnskus: string[];
    sync_time: string | null;
  };
  local_qty: number | null;
  local_qty_available: boolean;
  local_qty_scope: "asin_seller_sku" | "purchaser_shop";
  local_qty_store_attribution: boolean;
  purchase_pending: number;
  sales_7d: number;
  sales_14d: number;
  sales_30d: number;
  sales_90d: number;
  avg_7d: number;
  avg_14d: number;
  avg_30d: number;
  covered_7d: number | null;
  covered_14d: number | null;
  covered_30d: number | null;
  velocity: number;
  urgency: 1 | 2 | 3 | 4 | 5;
  urgency_label: string;
  urgency_color: "danger" | "warning" | "yellow" | "info" | "muted";
  ad_on: boolean;
  advice: { stock: string; price: string; ad: string };
}

/** 同店同 FNSKU 单票数量与库存变化支持的接收推断；不是逐票签收回执。 */
export interface ShippingReceiptEvidence {
  fnsku: string;
  available: number;
  shippedQty: number;
  observedAt: string;
  inventoryAt: string;
  basis: string;
}

/** 精确 offer 的首次可售记录；缺失不以 Listing 创建日期替代。 */
export interface OfferLaunchInfo {
  firstAvailableAt: string | null;
  shelfDate: string | null;
  days: number | null;
  status: "new" | "selling" | "unknown";
  label: string;
  source: "fba_history";
  scope: "offer";
}

export interface ProductOverviewEvidence {
  conversion: {
    available: boolean;
    sessions: number | null;
    pageViews: number | null;
    unitsOrdered: number | null;
    orderedSales: number | null;
    currency: string;
    rate: number | null;
    buyBoxRate: number | null;
    periodStart: string | null;
    periodEnd: string | null;
    updatedAt: string | null;
    scope: "shop_asin";
    offerAttribution: false;
    note: string;
  };
  ads: {
    available: boolean;
    impressions: number | null;
    clicks: number | null;
    orders: number | null;
    units: number | null;
    cost: number | null;
    sales: number | null;
    ctr: number | null;
    cpc: number | null;
    cvr: number | null;
    acos: number | null;
    activeDays: number;
    dataThrough: string | null;
    scope: "offer";
    offerAttribution: true;
    note: string;
  };
  listing: {
    available: boolean;
    reviewCount: number | null;
    rating: number | null;
    categoryRank: string;
    category: string;
    subCategory: string;
    subCategoryRank: number | null;
    syncedAt: string | null;
    scope: "offer";
    offerAttribution: true;
    note: string;
  };
}

export interface RestockDetail extends RestockRow {
  precision_product?: import("./ops-terminal").OpsProductRow;
  profit_evidence?: {
    available: boolean;
    profitCny: number | null;
    unitProfitCny: number | null;
    periodStart: string;
    periodEnd: string;
    dataThrough: string | null;
    note: string;
  };
  launch?: OfferLaunchInfo;
  overview?: ProductOverviewEvidence;
  stock_risk_label?: string;
  shipping_scope?: {
    kind: "shop_local_sku";
    sid: string;
    asin: string;
    seller_sku: string;
    shipping_sku: string;
    source_has_native_asin: boolean;
    source_has_native_offer_identity: boolean;
    source_has_sign_date: boolean;
    offer_attribution: boolean;
    matched_by: string;
  };
  submitted_shipping_plans?: import("./ops-terminal").SubmittedShippingPlans;
  shipping: Array<{
    serial_number: string | null;
    shop_code: string | null;
    country?: string | null;
    ship_date: string | null;
    plan_date: string | null;
    qty: string | number;
    sku: string | null;
    msku: string | null;
    fnsku?: string | null;
    product_name: string | null;
    sp_status: string | null;
    sp_current_node: string | null;
    carrier: string | null;
    channel: string | null;
    transport_mode?: string | null;
    channel_evidence?: {
      display: string;
      attachment_names: string[];
      warning: string;
      source: string;
    };
    unit_price: string | null;
    sign_date: string | null;
    status_label: string;
    status_color: string;
    /** 后端统一发货进度；历史缺号单可能按运营兼容规则标记，不等于 Amazon 回传。 */
    progress_stage?:
      | "received_inferred"
      | "received_legacy"
      | "transit"
      | "arrival_due"
      | "destocked"
      | "planned"
      | "unknown"
      | "canceled"
      | "rejected"
      | "amazon-working"
      | "amazon-shipped"
      | "amazon-receiving"
      | "amazon-closed"
      | "amazon-canceled"
      | "amazon-error"
      | "amazon-mixed";
    progress_label?: string;
    progress_eta?: string | null;
    progress_date_basis?: string | null;
    progress_policy_note?: string | null;
    progress_receipt?: ShippingReceiptEvidence | null;
    fba_codes?: string[];
    fba_shipments?: Array<{
      shipmentId: string;
      status: string | null;
      statusLabel: string;
      stage: string;
      destination?: string | null;
      name?: string | null;
      checkedAt: string;
      source: "amazon_sp_api";
      available: boolean;
    }>;
  }>;
}

// 全店范围需精确核对广告 offer，生产冷查询可能超过 30 秒。
const LONG_TIMEOUT = 60_000;

export interface LiveFbaInventory {
  fba: number | null;
  reserved: number | null;
  fbaInboundWorking: number | null;
  fbaInboundShipped: number | null;
  fbaInboundReceiving: number | null;
  transfers: number | null;
  processing: number | null;
  customerOrders: number | null;
  unsellable: number | null;
  researching: number | null;
  totalFulfillable: number | null;
  inventoryEvidence: {
    available: boolean;
    fetchedAt?: string;
    note: string;
    shared: boolean;
  };
}

export const refreshFbaInventory = (params: {
  sid: string;
  asin: string;
  seller_sku: string;
}) =>
  http.request<LiveFbaInventory>(
    "post",
    "/api/restock-board/inventory-refresh",
    { params, timeout: LONG_TIMEOUT } as any
  );
