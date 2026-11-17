import { http } from "@/utils/http";

const BASE = "/api/purchase-warehouse/qc";

/**
 * 全流程追溯（2026-08-19）—— 「这票货现在在哪、走过哪些环节」。
 *
 * 后端 `trace.py` 从设计之初就在（愿景 §0.1），一直没有前端在用它。
 * 追溯端点挂在独立 `trace_router` 上，允许质检、入库、云仓管理查看。
 */

/** 一条时间线节点。**只有确实发生过的才出现** —— 不给未来节点占位 */
export interface TraceNode {
  stage: "receiving" | "qc" | "assembly" | "inbound" | string;
  what: string;
  at?: string | null;
  who?: string | null;
  detail?: string | null;
}

export interface TraceLocation {
  /** 一句话「现在在哪」；算不出来时是「位置不明」 */
  primary: string;
  spots: {
    stage: string;
    where: string;
    sku?: string | null;
    at?: string | null;
  }[];
}

export interface TracePackage {
  package_id: number;
  logistics_no: string;
  status: string;
  staging_location?: string | null;
  company?: string | null;
  is_resupply: boolean;
  received_by_name?: string | null;
  received_at?: string | null;
  order_sns: string[];
  location: TraceLocation;
  units: any[];
  boards: any[];
  assembly: any[];
  inbounds: any[];
  /** false = 入库模块的表还没建 —— 显示「尚未上线」而不是「还没入库」 */
  inbound_live: boolean;
  /** 读组装事件成没成。空列表 + false = 没查成；空列表 + true = 确实没组装过 */
  assembly_live: boolean;
  timeline: TraceNode[];
}

export interface TraceExceptionRelation {
  kind:
    | "qc_item"
    | "assembly_report"
    | "resupply_package"
    | "order_related"
    | "sku_related";
  label: string;
  package_id?: number | null;
  logistics_no?: string | null;
  unit_id?: number | null;
  qc_item_id?: number | null;
  inspection_round?: number | null;
  assembly_round_id?: number | null;
  board_no?: string | null;
  report_id?: number | null;
  needs_review: boolean;
}

export interface TraceExceptionEvent {
  id: string;
  kind: string;
  title: string;
  detail: string | null;
  at: string | null;
  recorded_by: string | null;
  source: "record" | "lingxing_manual" | "legacy";
  voided: boolean;
  domain?: string | null;
  quantity?: number | null;
  actual_handler?: string | null;
  actual_at?: string | null;
}

export interface TraceException {
  id: number;
  order_sn: string | null;
  sku: string | null;
  product_name: string | null;
  item_id: number | null;
  exception_type: string | null;
  quantity_exception: number | null;
  status: string;
  reported_at: string | null;
  reported_by_name: string | null;
  owner_user_id: number | null;
  owner_name: string | null;
  relations: TraceExceptionRelation[];
  handling: {
    id: number;
    quantity: number | null;
    status: string;
    summary: string;
    return_state: string;
    resupply_state: string;
    warehouse_state: string;
    legacy: boolean;
    assignee: { user_id: number; name: string | null } | null;
    reply_state: string;
  }[];
  history: TraceExceptionEvent[];
  history_truncated: boolean;
  notes: string[];
  can_view_detail: boolean;
  detail_url: string | null;
}

export interface TraceExceptionTrace {
  records: TraceException[];
  truncated: boolean;
  availability: Record<
    | "exceptions"
    | "handling"
    | "assembly_reports"
    | "handling_events"
    | "procurement_corrections",
    "available" | "not_deployed" | "unavailable"
  >;
  warnings: string[];
}

export interface TraceResult {
  packages: TracePackage[];
  /** 异常按原单去重；没有包裹也可以有采购单异常。旧接口未提供时不能当作无异常。 */
  exception_trace?: TraceExceptionTrace;
  label?: {
    kind: "text" | "package" | "unit" | "kid" | "board";
    value: string;
    unit_id?: number;
    qc_item_id?: number;
    board_no?: string;
    sku?: string;
    status?: string;
  };
  [k: string]: any;
}

/** 仅发送已提取的标签身份，完整二维码 URL / token 不离开浏览器。 */
export const resolveTraceLabel = (
  kind: "text" | "package" | "unit" | "kid" | "board",
  value: string,
  signal?: AbortSignal
) =>
  http.request<TraceResult>(
    "get",
    `${BASE}/trace/resolve`,
    {
      params: { kind, value }
    },
    { signal }
  );

/** 五个入口任选其一：快递单 / PO / SKU / 加工计划 / 板号 */
export const getTrace = (params: {
  logistics_no?: string;
  order_sn?: string;
  sku?: string;
  ptp_sn?: string;
  board_no?: string;
}) => http.request<TraceResult>("get", `${BASE}/trace`, { params });

/**
 * 追溯的**统一模糊搜索**（用户 2026-08-20：「允许模糊匹配，用户输入即开始查询」）。
 *
 * 🔴 **为什么不用上面那个 `getTrace`**：它是五选一，前端只能「按 PO 查一次、
 * 没结果再按 SKU 查一次…」串行试四回 —— 一个查不到的词就是 **4 个往返**，
 * 其中两回还会跨库。改成输入即查之后，那等于每敲一个字符打 4 个请求。
 *
 * 本端点一次往返试完四种码：本库模糊、跨库精确且只在本库一无所获时才跑。
 *
 * 🔴 `signal` **必须传** —— 光有防抖挡不住竞态：防抖只是推迟发起，
 * 挡不住「已经在路上的那个慢请求」。慢的旧响应会盖掉快的新响应，
 * 屏幕上就是「输得越快结果越旧」。调用方每次发新请求前 abort 上一个。
 */
export const searchTrace = (q: string, signal?: AbortSignal) =>
  http.request<TraceResult & { q: string; min_chars: number }>(
    "get",
    `${BASE}/trace/search`,
    { params: { q } },
    { signal }
  );

/** 一张 PO 的概览行 */
export interface RecentOrder {
  order_sn: string;
  /** 这张 PO 收到了几个包裹 */
  packages: number;
  sku_count: number;
  /** 各阶段各多少个单元。键就是 units.status，**不是**另造的词。
   *  **空对象 = 已收货但还没在质检台扫过** —— 不是「没有数据」 */
  by_status: Record<string, number>;
  received_at?: string | null;
  last_qc_at?: string | null;
}

/**
 * 最近处理过的 PO —— **以包裹为起点**，按收货时间倒序。
 *
 * PO↔快递单的映射在 ERP 同步表 `erp_purchase_order_logistics` 里，所以
 * **已收货、还没在质检台扫过的 PO 照样列得出来**（那一行的 `by_status` 是空对象）。
 *
 * `complete=false` = 上游（收货的包裹表 / ERP 映射）这会儿读不全，
 * 只列出了质检那边已知的 PO ——
 * 页面必须把这句说出去，静默少列一半会让人以为货没到。
 */
export const getRecentOrders = (
  params: { limit?: number; q?: string } = {},
  signal?: AbortSignal
) =>
  http.request<{ rows: RecentOrder[]; q: string; complete: boolean }>(
    "get",
    `${BASE}/recent-orders`,
    { params },
    { signal }
  );
