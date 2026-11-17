import { http } from "@/utils/http";

export interface PurchaseBatch {
  image_url?: string | null;
  sku: string;
  product_name: string;
  order_sn: string;
  item_id: number;
  order_time: string | null;
  create_time: string;
  supplier: string;
  supplier_id: number | null;
  quantity: number | null;
  price: number | null;
  amount: number | null;
  currency: string;
  status: string;
  tax_rate: string;
  is_tax: number | null;
}
export interface MonthlyTrend {
  months: {
    month: string;
    complete: boolean;
    quantity: number;
    amount: number | null;
    order_count: number;
  }[];
  comparison: {
    previous_month: string;
    latest_month: string;
    previous_quantity: number;
    latest_quantity: number;
    delta: number;
    growth_percent: number | null;
    signal: "new" | "up" | "down" | "flat";
    pattern?: string;
    baseline_month?: string | null;
    baseline_quantity?: number | null;
  } | null;
  excluded_lines: number;
  basis: string;
}
export interface NegotiationItem {
  image_url?: string | null;
  monthly_trend?: MonthlyTrend;
  high_price?: boolean;
  rank: number;
  sku: string;
  product_name: string;
  currency: string;
  quantity: number;
  amount: number | null;
  latest_price: number | null;
  latest_supplier: string | null;
  latest_order_time: string | null;
  order_count: number;
  supplier_count: number;
  suppliers: string[];
  reasons: string[];
  warnings: string[];
  batches: PurchaseBatch[];
}
export interface NegotiationGroup {
  key: string;
  label: string;
  warehouse: string;
  top: number;
  sku_count: number;
  candidate_count: number;
  total_quantity: number;
  selected_quantity: number;
  items: NegotiationItem[];
  matched_count: number;
  record_count: number;
  supplier_count: number;
  records: PurchaseBatch[];
  suppliers: {
    name: string;
    currency: string;
    sku_count: number;
    order_count: number;
    records: number;
    quantity: number | null;
    amount: number | null;
  }[];
}
export interface NegotiationReport {
  start: string;
  end: string;
  date_basis: string;
  generated_at: string;
  source_watermark: string | null;
  groups: NegotiationGroup[];
  notes: string[];
  issues: Record<string, number>;
  scope: "all" | "top";
}
export interface LinkedProduct extends NegotiationItem {
  price_ranges?: {
    is_tax: number | null;
    tax_rate: string;
    min: number;
    max: number;
    count: number;
  }[];
  matched_exceptions?: number;
  review_exceptions?: number;
  associations: {
    product_status: string;
    product: {
      category_name: string;
      product_developer: string;
      cg_price: number | null;
      update_time: string;
    } | null;
    sources: { source_id: number; status: string; synced_at: string | null }[];
    exceptions: {
      source_id: number;
      source_row: number;
      purchase_order: string;
      kind: string;
      bad_quantity: number | null;
      quantity_scope: string;
      quantity_status: string;
      detail: string;
      handling_result: string;
      replenishment: string;
      source_url: string;
    }[];
  };
}
export const negotiationProduct = (params: object) =>
  http.request<LinkedProduct>("get", "/api/purchase-negotiation/product", {
    params,
    timeout: 60000
  });
export const negotiationOverview = (params: object) =>
  http.request<NegotiationReport>("get", "/api/purchase-negotiation/overview", {
    params,
    timeout: 60000
  });
export const negotiationReport = (params: object) =>
  http.request<NegotiationReport>("get", "/api/purchase-negotiation/report", {
    params,
    timeout: 60000
  });
export const negotiationDownload = (params: object) =>
  http.request<Blob>("get", "/api/purchase-negotiation/export", {
    params,
    responseType: "blob",
    timeout: 90000
  });

export interface AdviceMetric {
  label: string;
  value: number | string | null;
  unit: string;
  dimension: string;
}
export interface AdviceStrategy {
  code: string;
  title: string;
  action: string;
  refs: string[];
  conditions: string[];
  priority: number;
}
export interface AdviceRun {
  id: string;
  status: string;
  phase: string;
  message: string;
  created_at: string;
  updated_at?: string;
  completed_at?: string;
  count: number;
  ai_done: number;
  ai_cached: number;
  ai_failed: number;
  request: Record<string, string | number>;
  model: {
    provider: string;
    model: string;
    configured: boolean;
    enabled: boolean;
  };
}
export interface AdviceItem {
  image_url?: string | null;
  chart_data?: {
    quantity: MonthlyTrend | null;
    prices: {
      id: string;
      order_sn: string;
      item_id: number | string;
      order_time: string;
      price: number;
      quantity: number;
      amount: number | null;
    }[];
    price_basis: string;
  };
  monthly_trend?: MonthlyTrend;
  current_monthly_trend?: MonthlyTrend;
  high_price?: boolean;
  top_rank?: number;
  warnings?: string[];
  id: string;
  sku: string;
  name: string;
  group: string;
  warehouse: string;
  currency: string;
  supplier: string;
  playbook?: {
    version: string;
    title: string;
    brief: string;
    summary?: string;
    price_history?: {
      text: string;
      basis: string;
      samples: number;
      latest: number | null;
      low: number | null;
      high: number | null;
      change_percent: number | null;
    };
    angles: BuyerAngle[];
    proposal: {
      kind: string;
      opening_low: number;
      opening_high: number;
      target_low: number;
      target_high: number;
      opening_discount_low: number;
      opening_discount_high: number;
      currency: string;
      basis: string;
      condition: string;
    } | null;
    opening_script: string;
    checks: string[];
    stop_conditions: string;
  };
  metrics: Record<string, AdviceMetric>;
  fingerprint: string;
  quality_sources: {
    source_id: number;
    status: string;
    synced_at: string | null;
  }[];
  base: {
    title: string;
    primary: string;
    conclusion: string;
    confidence: string;
    strategies: AdviceStrategy[];
    constraints: string[];
    price_reference: {
      low: number | null;
      high: number | null;
      currency: string;
      meaning: string;
    };
  };
  ai_status: string;
  ai_message: string;
  ai_plan: {
    conclusion: string;
    reasons: { text: string; refs: string[] }[];
    actions: { strategy: string; text: string; refs: string[] }[];
    tradeoffs: { text: string; refs: string[] }[];
    negotiation?: {
      position: string;
      angles: {
        id: string;
        diagnosis: string;
        request: string;
        target?: string | null;
        fallback: string;
        exchange: string;
        objection_response: string;
        refs: string[];
        evidence_ids: string[];
      }[];
      opening_script: string;
      stop_conditions: string;
    } | null;
  } | null;
  feedback: {
    status?: string;
    note?: string;
    at?: string;
    quoted_price?: number;
    actor?: { id: number; name: string };
  };
  feedback_changed: boolean;
  evidence?: {
    id: string;
    kind: string;
    order_sn?: string;
    item_id?: number;
    order_time?: string;
    supplier?: string;
    quantity?: number;
    price?: number;
    amount?: number;
    status?: string;
    purchase_order?: string;
    detail?: string;
    handling_result?: string;
    source_url?: string;
    first_receive_time?: string;
    last_receive_time?: string;
    pending_quantity?: number;
    entry_quantity?: number;
    issue_types?: string[];
    replenishment?: string;
  }[];
}
export interface BuyerAngle {
  id: string;
  title: string;
  subject: string;
  why: string;
  request: string;
  target: string;
  fallback: string;
  exchange: string;
  objection: string;
  response: string;
  refs: string[];
  evidence_ids: string[];
}
export interface AdviceReport {
  group: AdviceWarehouse | "all";
  batch_count: number;
  group_counts: Record<AdviceWarehouse, number>;
  ai_done: number;
  ai_failed: number;
  run: AdviceRun;
  scope: Record<string, string | number>;
  source: {
    purchase_watermark?: string;
    read_at?: string;
    catalog?: { status: string };
  };
  total: number;
  all_count: number;
  items: AdviceItem[];
  strategy_counts: Record<string, number>;
}
export interface AdviceSettings {
  auto_refresh?: import("./purchase-supplier-refresh").AutoRefreshState;
  ai_enabled: boolean;
  ai_limit: number;
  daily_call_cap: number;
  weekly_enabled: boolean;
  weekday: number;
  hour: number;
  minute: number;
  window_days: number;
  group: string;
  ai: { configured: boolean; provider: string; model: string };
  timezone: string;
}
export const adviceSettings = () =>
  http.request<AdviceSettings>(
    "get",
    "/api/purchase-negotiation/advice/settings"
  );
export const saveAdviceSettings = (data: object) =>
  http.request<AdviceSettings>(
    "put",
    "/api/purchase-negotiation/advice/settings",
    {
      data
    }
  );
export const adviceRuns = (page = 1) =>
  http.request<{
    total: number;
    items: AdviceRun[];
    default_run?: AdviceRun | null;
  }>("get", "/api/purchase-negotiation/advice/runs", { params: { page } });

export const createAdvice = (data: object) =>
  http.request<AdviceRun>("post", "/api/purchase-negotiation/advice/runs", {
    data
  });
export const adviceRun = (id: string) =>
  http.request<AdviceRun>("get", `/api/purchase-negotiation/advice/runs/${id}`);
export const resumeAdvice = (id: string) =>
  http.request<AdviceRun>(
    "post",
    `/api/purchase-negotiation/advice/runs/${id}/resume`
  );
export const adviceReport = (id: string, params: object) =>
  http.request<AdviceReport>(
    "get",
    `/api/purchase-negotiation/advice/runs/${id}/items`,
    { params }
  );
export const adviceDetail = (id: string, item: string) =>
  http.request<{
    run: AdviceRun;
    scope: AdviceReport["scope"];
    source: AdviceReport["source"];
    item: AdviceItem;
    feedback_history: AdviceItem["feedback"][];
  }>("get", `/api/purchase-negotiation/advice/runs/${id}/items/${item}`);
export const adviceFeedback = (id: string, item: string, data: object) =>
  http.request(
    "post",
    `/api/purchase-negotiation/advice/runs/${id}/items/${item}/feedback`,
    { data }
  );
export type AdviceSort =
  | "priority"
  | "top_asc"
  | "top_desc"
  | "volume_delta"
  | "volume_growth";
export type AdviceWarehouse = "jingpu" | "puhuo" | "australia" | "shein";
export const adviceExport = (
  id: string,
  sort: AdviceSort = "priority",
  group: AdviceWarehouse | "all" = "all"
) =>
  http.request<Blob>(
    "get",
    `/api/purchase-negotiation/advice/runs/${id}/export`,
    {
      params: { sort, group },
      responseType: "blob",
      timeout: 90000
    }
  );
export const advicePreview = (params: object) =>
  http.request<{
    run: AdviceRun | null;
    item: AdviceItem | null;
    historical?: boolean;
    source?: AdviceReport["source"];
  }>("get", "/api/purchase-negotiation/advice/preview", { params });
