import { http } from "@/utils/http";
export interface CatalogProfile {
  id: string;
  name: string;
  main_category: string;
  confidence: string;
  main_share: number;
  focus: string;
  activity: string;
  purchase_state: string;
  erp_state: string;
  order_count: number;
  ordered_count: number;
  sku_count: number;
  quoted_sku_count: number;
  last_order: string | null;
  first_order: string | null;
  flags: string[];
  categories: Record<string, number>;
  quote_categories: Record<string, number>;
  aliases: string[];
  developers: string[];
  warehouses: string[];
  amounts: Record<string, { known: number | null; complete: boolean }>;
  abc: Record<string, string>;
  exception_count: number;
  overdue_records: number;
  return_records: number;
  master: {
    supplier_code: string;
    url: string;
    status_text: string;
    address_full: string;
    level_text: string;
    payment_method_text: string;
    settlement_method_text: string;
    period_config_text: string;
  } | null;
}
export interface CatalogProduct {
  image_url?: string | null;
  sku: string;
  name: string;
  category: string;
  erp_category: string;
  confidence: string;
  method: string;
  evidence: string;
  candidates: string[];
  developer: string;
  kind: string;
}
export interface CatalogMeta {
  management?: ManagementSummary;
  field_contract_version?: string;
  generated_at: string;
  rule_version: string;
  scope: string;
  source_watermark: string;
  master_count: number;
  purchase_records: number;
  products: number;
  supplier_count: number;
  purchase_start: string;
  purchase_end: string;
  notes: string[];
  exception_sources: {
    id: number;
    status: string;
    last_success_at: string | null;
  }[];
}
export interface CatalogReport {
  metadata: CatalogMeta;
  total: number;
  items: CatalogProfile[];
  options: Record<string, string[]>;
  summary: {
    categories: Record<string, number>;
    purchase_states: Record<string, number>;
    tags: Record<string, number>;
    high_confidence: number;
    needs_review: number;
    purchased: number;
  };
}
export interface CatalogDetail {
  counts: Record<string, number>;
  total: number;
  view: string;
  profile: CatalogProfile;
  metadata: CatalogMeta;
  products: CatalogProduct[];
  purchase_total: number;
  page: number;
  purchases: {
    image_url?: string | null;
    order_sn: string;
    item_id: number;
    sku: string;
    product_name: string;
    quantity_real: number | null;
    price: number | null;
    amount: number | null;
    order_time: string | null;
    purchase_currency: string;
    status_text: string;
    quantity_receive: number | null;
    quantity_entry?: number | null;
    opt_realname?: string;
    quantity_return: number | null;
    quantity_exchange: number | null;
    expect_arrive_time: string | null;
  }[];
  quotes: {
    image_url?: string | null;
    supplier_id: string;
    sku: string;
    currency: string;
    is_tax: number | null;
    tax_rate: number | string | null;
    moq: number | null;
    price: number | null;
    lead_days: number | null;
    is_primary: number | null;
    source_date: string | null;
  }[];
  exceptions: {
    image_url?: string | null;
    supplier_id: string;
    source_id: number;
    source_row: number;
    sku: string;
    purchase_order: string;
    bad_quantity: number | null;
    quantity_scope: string;
    quantity_status: string;
    detail: string;
    handling_result: string;
    source_url: string;
  }[];
}
export interface CatalogStatus {
  auto_refresh?: import("./purchase-supplier-refresh").AutoRefreshState;
  status: string;
  message: string;
  has_snapshot?: boolean;
  started_at?: string;
  finished_at?: string;
}
export const catalogReport = (params: object) =>
  http.request<CatalogReport>("get", "/api/supplier-catalog/report", {
    params,
    timeout: 60000
  });
export type CatalogSummary = Pick<
  CatalogReport,
  "metadata" | "total" | "summary"
>;
export const catalogSummary = () =>
  http.request<CatalogSummary>("get", "/api/supplier-catalog/summary", {
    timeout: 60000
  });
export const catalogDetail = (id: string, page = 1, options: object = {}) =>
  http.request<CatalogDetail>(
    "get",
    `/api/supplier-catalog/supplier/${encodeURIComponent(id)}`,
    { params: { page, ...options }, timeout: 60000 }
  );
export const catalogStatus = () =>
  http.request<CatalogStatus>("get", "/api/supplier-catalog/status");
export const catalogRefresh = () =>
  http.request<CatalogStatus>("post", "/api/supplier-catalog/refresh");
export const catalogDownload = (params: object, database = false) =>
  http.request<Blob>(
    "get",
    `/api/supplier-catalog/${database ? "database" : "export"}`,
    { params: database ? {} : params, responseType: "blob", timeout: 90000 }
  );
export interface ManagementCase {
  image_url?: string | null;
  code: string;
  title: string;
  sku: string;
  currency: string;
  product_name: string;
  category: string;
  recent_sources: number;
  history_sources: number;
  recent_order_count: number;
  recent_amount: number | null;
  known_amount: number;
  anchor_supplier_id: string;
  anchor_supplier: string;
  anchor_basis: string;
  anchor_share: number | null;
  history_backup_count: number;
  quote_backup_count: number;
  priority: string;
}
export interface ManagementSummary {
  version: string;
  window_start: string;
  window_end: string;
  notes: string[];
  stats: {
    historical_sku_groups: number;
    historical_single_source: number;
    quote_only_sku_groups: number;
    recent_sku_groups: number;
    recent_single_source: number;
    actions: Record<string, number>;
  };
  coverage: {
    key: string;
    title: string;
    present: number;
    total: number;
    state: string;
    meaning: string;
  }[];
}
export interface ManagementReport {
  metadata: CatalogMeta;
  summary: ManagementSummary;
  total: number;
  page: number;
  page_size: number;
  items: ManagementCase[];
  actions: Record<string, string>;
  categories: string[];
}
export interface ProductNetwork extends Omit<ManagementCase, "code" | "title"> {
  warehouse_quality: {
    kind: string;
    id: number;
    order_sn: string;
    item_id: number;
    status: string;
    quantity_actual?: number | null;
    exception_quantity?: number | null;
    quantity_exception?: number | null;
    qc_at?: string | null;
    reported_at?: string | null;
    link_method: string;
  }[];
  nodes: {
    id: string;
    name: string;
    erp_state: string;
    roles: string[];
    independence: string;
    historical_orders: number;
    last_order: string | null;
    quote_count: number;
    backup_candidate: boolean;
    operators: string[];
  }[];
  trades: CatalogDetail["purchases"];
  quotes: CatalogDetail["quotes"];
  exceptions: CatalogDetail["exceptions"];
  price_comparisons: {
    currency: string;
    is_tax: number;
    tax_rate: string;
    low_supplier_id: string;
    high_supplier_id: string;
    low_price: number;
    high_price: number;
    gap_percent: number;
    low_order: string;
    high_order: string;
    low_quantity: number;
    high_quantity: number;
  }[];
  quote_reviews: {
    supplier_id: string;
    currency: string;
    is_tax: number;
    tax_rate: string;
    price: number;
    moq: number;
    source_date: string | null;
    reference_supplier_id: string;
    reference_order: string;
    reference_price: number;
    reference_quantity: number;
  }[];
}
export const managementReport = (params: object) =>
  http.request<ManagementReport>("get", "/api/supplier-catalog/management", {
    params,
    timeout: 60000
  });
export const productNetwork = (sku: string, currency = "") =>
  http.request<{ metadata: CatalogMeta; networks: ProductNetwork[] }>(
    "get",
    "/api/supplier-catalog/network",
    { params: { sku, currency }, timeout: 60000 }
  );
export const managementDownload = (params: object) =>
  http.request<Blob>("get", "/api/supplier-catalog/management/export", {
    params,
    responseType: "blob",
    timeout: 90000
  });
