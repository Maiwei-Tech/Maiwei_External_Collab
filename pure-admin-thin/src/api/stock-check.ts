import { http } from "@/utils/http";

const BASE = "/api/stock-check";

/** 在途拆开看(件数;组合品整套一致时是套数)。说法和发货审批里的「库存查询」评论一样。 */
export interface StockBreakdown {
  /** 已签收未入库:快递已签收、领星还没入库 */
  signed: number;
  /** 签收时间(ISO);多个取最早,组合品取子件里最晚 */
  signed_at: string;
  /** 已发货未签收 */
  shipping: number;
  /** 已下单未发货:采购单还没有快递单号 */
  not_shipped: number;
  /** 已发货物流不明:有单号但查不到轨迹 */
  unknown: number;
  /** 未找到采购单:领星有待到货,门户同步的采购单里找不到 */
  other: number;
  /** 采购未下单:待采购的计划 + 建了还没下的采购单(不算在途) */
  planned: number;
  /**
   * 每个快递单一条(页面点「快递 N 单」看轨迹原文)。组合子件各挂各的，整套采购单挂主 SKU;
   * feishu-app1 部署 2026-09-30 第三版之前的回包里没有这个字段。
   */
  shipments?: StockShipment[];
}

/** 一条轨迹:时间(ISO,认不出是空串)+ 快递公司给的原文 */
export interface StockTraceEvent {
  time: string;
  desc: string;
}

export interface StockShipment {
  /** 采购单号;qty 是这张采购单待到货几件(一单几个快递单时每个都写同一个数) */
  order_sn: string;
  qty: number;
  /** 这张采购单有几个快递单 */
  parcels: number;
  unit?: "件" | "套";
  number: string;
  company: string;
  /** signed 已签收 / shipping 运输中 / unavailable 查不到轨迹 */
  status: "signed" | "shipping" | "unavailable";
  signed_at: string;
  /** 查不到轨迹的原因(认不出快递公司、物流服务超时……) */
  detail: string;
  /** 轨迹原文,新的在前 */
  events: StockTraceEvent[];
  carrier?: string;
  queried_at?: string;
}

/** 异常表的一条记录；只作提示，不从库存或计划数量扣除。 */
export interface StockException {
  /** 旧浏览器草稿未保存来源时按 2026 新品异常表处理。 */
  source_id?: 1 | 2;
  source_name?: string;
  source_row: number;
  sku: string;
  combo_sku: string;
  purchase_order: string;
  bad_quantity: number | null;
  quantity_scope: "row" | "merged";
  merged_bad_quantity: number | null;
  quantity_range: string;
  quantity_status: "present" | "missing" | "invalid";
  kind: "matched" | "needs_review";
  handling_result: string;
  handling_date: string;
  replenishment: string;
  detail: string;
  source_url: string;
}

export interface StockExceptionSync {
  status: "ready" | "stale" | "never" | "unavailable";
  synced_at?: string | null;
  revision?: number;
  sources?: StockExceptionSourceSync[];
}

export interface StockExceptionSourceSync {
  source_id: 1 | 2;
  source_name: string;
  status: StockExceptionSync["status"];
  synced_at?: string | null;
  revision?: number;
}

export type StockPurchasePlanStatus = "ready" | "review" | "unavailable";

/** 待采购计划仅供参考，不能计入可用库存或自动填充发货数量。 */
export interface StockPurchasePlanFields {
  purchase_plan_quantity?: number | null;
  purchase_plan_status?: StockPurchasePlanStatus;
  purchase_plan_note?: string;
}

export interface StockPurchasePlans {
  enabled: boolean;
  synced_at: string | null;
  status: "ready" | "stale" | "unavailable";
}

/** 所选仓库按库存归属汇总；seller_id=0 为公共库存，仅计一次。 */
export interface StockInventorySource {
  seller_id: string;
  store: string;
  available: number;
  transit: number;
}

export interface StockInventoryFields {
  /** 已从可用量排除，展示和导出均不再次扣减。旧子件快照可能没有该字段。 */
  locked?: number;
  stock_lock?: StockLock;
  /** 旧查询结果可能没有来源；组合主品只包含已组装的整套。 */
  inventory_sources?: StockInventorySource[];
  processing_reservation?: StockProcessingReservation;
  combo_supply?: StockComboSupply;
}

export interface StockLock {
  status: "ready" | "review" | "unavailable";
  checked_at: string;
  note: string;
  details: {
    shipment_sn: string;
    store: string;
    status: -1 | 0;
    status_name: string;
    warehouse: string;
    source: string;
    /** 单据产品数量，不能当成逐单锁定量重复扣库存。跨仓分摊未知为null。 */
    quantity: number | null;
  }[];
}

/** 组合采购按本款 PP/PTP/PO 核对；成品现货不包含未加工的子件。 */
export interface StockComboSupply {
  status: "ready" | "review";
  checked_at: string;
  finished_quantity: number | null;
  pending_quantity: number | null;
  ready_quantity: number | null;
  processing_quantity: number | null;
  incomplete_quantity: number | null;
  available_signed: number | null;
  signed_quantity: number | null;
  note: string;
  plans: {
    ptp_sn: string;
    purchase_plan_sn: string;
    warehouse: string;
    pending_quantity: number;
    ready_quantity: number;
    processing_quantity: number;
    incomplete_quantity: number;
    notes: string[];
  }[];
}

export interface StockProcessingReservation {
  status: "ready" | "review" | "unavailable";
  quantity: number | null;
  reference_quantity: number | null;
  checked_at: string;
  note: string;
  affected_parts?: string[];
  details: {
    ptp_sn: string;
    combo_sku: string;
    purchase_orders: string[];
    warehouse: string;
    source: string;
    quantity: number;
    verified: boolean;
  }[];
}

export interface StockPart
  extends StockPurchasePlanFields,
    StockInventoryFields {
  sku: string;
  exceptions?: StockException[];
  available_signed?: number | null;
  /** 子件纯签收件数，未知为 null。 */
  signed_quantity?: number | null;
  per_set: number;
  available: number;
  transit: number;
  known: boolean;
  breakdown: StockBreakdown | null;
}

export interface StockItem
  extends StockPurchasePlanFields,
    StockInventoryFields {
  /** 归属核验后现货仅含成品，components_available=0；components_transit 为本款待完成套数。 */
  components_available?: number;
  components_transit?: number;
  sku: string;
  /** 本次查询同步资料中的商品图，缺失不影响库存。 */
  image_url?: string | null;
  exceptions?: StockException[];
  /** 子件记录仍按件显示，不与母品套数相加。 */
  parts_exceptions?: StockException[];
  parts_has_exceptions?: boolean;
  warehouse_ids?: number[];
  stores?: string[];
  available_signed?: number | null;
  /** 普通品为签收件数；组合为本款齐货待加工和直接采购成品签收套数，未知为 null。 */
  signed_quantity?: number | null;
  name?: string;
  msku?: string;
  fnsku?: string;
  listing_issue?: string;
  mapping_ambiguous?: boolean;
  mappings?: { store: string; msku: string; fnsku: string }[];
  wid: string;
  warehouse: string;
  /** 计划发货;贴 SKU 时没填数量是 null(不判够不够,但照样拆在途明细) */
  planned: number | null;
  /** 组合品是套数 */
  available: number;
  /** 被占用:在仓库里但被别的单子锁定 */
  locked: number;
  transit: number;
  /** 领星这个仓里有没有它;false = 查不到、按 0 算 */
  known: boolean;
  combo: boolean;
  /** 组合品子件不齐:看子件行 */
  uneven: boolean;
  short: boolean;
  /** 只给可用不够的(和没填数量的)拆;够的是 null */
  breakdown: StockBreakdown | null;
  parts: StockPart[];
}

export interface StockResult {
  store: string;
  processing_reservations?: Pick<
    StockProcessingReservation,
    "status" | "checked_at" | "note"
  >;
  purchase_plans?: StockPurchasePlans;
  exception_sync?: StockExceptionSync;
  warehouse_ids?: number[];
  stores?: string[];
  store_ids?: number[];
  store_matched: boolean;
  /** 特殊情况一句话(店铺没对上、没填店铺……) */
  note: string;
  items: StockItem[];
  seconds: number | null;
  queried_at?: string;
  /** 以下由上传计划表或整店查询返回 */
  shipper?: string;
  text?: string;
  file_name?: string;
  file_b64?: string;
}

export interface StockMeta {
  warehouses: { wid: string; name: string }[];
  rule: string;
  max_lines: number;
  store_query_enabled: boolean;
  multi_store_query_enabled?: boolean;
  max_store_skus: number;
}

export interface StockStores {
  stores: { id: number; name: string; region: string }[];
  shipper: string;
}

export interface StockQueryLine {
  sku: string;
  qty?: number | null;
}

/**
 * 一次查询十几秒到一两分钟(逐个问领星、缺货的还要查快递),在 174 上还可能排队。
 * PureHttp 默认 timeout 10s,不覆盖的话正常查询都会被前端提前掐断。
 */
const QUERY_TIMEOUT = 15 * 60_000;

export const getStockMeta = () =>
  http.request<StockMeta>("get", `${BASE}/meta`);

export const queryStock = (
  body: {
    store?: string;
    store_ids?: number[];
    shipper?: string;
    warehouse?: string;
    warehouse_ids?: number[];
    include_purchase_plans?: boolean;
    lines: StockQueryLine[];
  },
  signal?: AbortSignal
) =>
  http.request<StockResult>("post", `${BASE}/query`, {
    data: body,
    signal,
    timeout: QUERY_TIMEOUT
  });

export const getStockStores = () =>
  http.request<StockStores>("get", `${BASE}/stores`);

export const queryStockByStore = (
  body: {
    store_ids: number[];
    shipper: string;
    warehouse_ids?: number[];
    include_purchase_plans?: boolean;
  },
  signal?: AbortSignal
) =>
  http.request<StockResult>("post", `${BASE}/store`, {
    data: body,
    signal,
    timeout: QUERY_TIMEOUT
  });

export const queryStockByPlan = (
  file: File,
  signal?: AbortSignal,
  includePurchasePlans = false
) => {
  const data = new FormData();
  data.append("file", file, file.name);
  data.append("include_purchase_plans", String(includePurchasePlans));
  return http.request<StockResult>("post", `${BASE}/plan`, {
    data,
    signal,
    headers: { "Content-Type": "multipart/form-data" },
    timeout: QUERY_TIMEOUT
  });
};

export interface StockWeight {
  sku: string;
  weight_g: number | null;
  /** 采购包装尺寸（cm）；各边可独立缺失，status 仅表示毛重查询状态。 */
  length_cm: number | null;
  width_cm: number | null;
  height_cm: number | null;
  status: "ok" | "missing" | "error";
}

export const getStockWeights = (skus: string[], signal?: AbortSignal) =>
  http.request<{ items: StockWeight[] }>("post", `${BASE}/weights`, {
    data: { skus },
    signal,
    timeout: QUERY_TIMEOUT
  });

export const exportStockPlan = (
  body: {
    store_ids: number[];
    export_store_id?: number;
    shipper: string;
    items: {
      sku: string;
      name: string;
      planned: number;
      msku?: string;
      fnsku?: string;
      product_type?: string;
      processing_reservation_note?: string;
    }[];
  },
  signal?: AbortSignal
) =>
  http.request<{ file_name: string; file_b64: string }>(
    "post",
    `${BASE}/export`,
    { data: body, signal, timeout: 60_000 }
  );

/** 已查询结果的数量快照；与发货勾选、计划数量和发货店铺无关。 */
export interface StockQuantityExportRow extends StockPurchasePlanFields {
  sku: string;
  name: string;
  kind: "普通品" | "组合品" | "组合子件";
  parent_sku: string;
  per_set: number | null;
  warehouse: string;
  stores: string;
  known: boolean;
  excluded: boolean;
  quantity_review?: boolean;
  available_signed: number | null;
  available: number | null;
  signed_quantity: number | null;
  transit: number | null;
  inventory_available_sources: string;
  inventory_transit_sources: string;
  locked: number | null;
  stock_lock_note: string;
  breakdown_note: string;
}

export const exportStockQuantities = (
  body: {
    query_scope: string;
    queried_at: string;
    include_purchase_plans?: boolean;
    rows: StockQuantityExportRow[];
  },
  signal?: AbortSignal
) =>
  http.request<{ file_name: string; file_b64: string }>(
    "post",
    `${BASE}/export-quantities`,
    { data: body, signal, timeout: 60_000 }
  );
