import { http } from "@/utils/http";

// 云仓异常台 —— 退货/补货 2×2 决策 + 数量守恒。后端 snake_case,前端直接用。
// 契约见 docs/operations/2026-08-12-warehouse-api-contract.md

const BASE = "/api/purchase-warehouse/exception-center";

/** 实物去向。「不退货」必须再分让步接收与报废 —— 二者对库存影响正好相反。 */
export type GoodsDisposition =
  | "退回供应商"
  | "让步接收入库"
  | "报废"
  | "留仓待定";

/** qc = 质检员。组装全检发现的不良本质是抽检漏网,第一站退回该批次质检员复核。 */
export type OwnerRole = "ops" | "purchase" | "qc";

/** 退货方式 —— 决策时选,自寄必须带寄件信息,上门取件靠退货码。 */
export type ReturnMethod = "自寄" | "上门取件";

export interface AssigneeOption {
  user_id: number;
  name: string;
}

/** 按姓名搜负责人候选。项目里没有面向普通用户的选人接口,这是本模块的最小实现。 */
export const listAssigneeOptions = (q?: string) =>
  http.request<{ options: AssigneeOption[] }>(
    "get",
    `${BASE}/assignee-options`,
    { params: { q } }
  );

export interface ExceptionBrief {
  id: number;
  sku: string | null;
  product_name: string | null;
  order_sn: string | null;
  item_id: number | null;
  quantity_exception: number;
  /** 原异常事实以外，采购另行明确的实物处理范围；旧接口可缺失。 */
  handling_quantity?: number;
  /** 已分配到处理明细的数量 */
  allocated_quantity: number;
  /** 还剩多少没有处理结论;必须为 0 才能申请关闭 */
  remaining_quantity: number;
  exception_type: string | null;
  exception_detail: string | null;
  photos: string[];
  status: string;
  source_type: string;
  source_ref: number | null;
  /** 发现环节的人话(质检抽检发现 / 组装全检发现 / 入库复核差异),后端 SOURCE_LABELS */
  source_label?: string | null;
  owner_role: OwnerRole | null;
  owner_user_id: number | null;
  owner_name: string | null;
  close_reject_reason: string | null;
  reported_at: string | null;
  /**
   * 报异常的人（`reported_by` 反查）。2026-09-17 反馈 ⑭：以前只有详情/票据有，
   * 列表上看不到是谁报的。老接口不回这个字段时是 undefined —— 界面要如实留白，
   * 不许填一个假名字。
   */
  reporter_name?: string | null;
}

export interface Resolution {
  id: number;
  quantity: number;
  /** 退不退货 —— 决定实物走不走 */
  return_decision: boolean;
  /** 补不补货 —— 决定未来还有没有第二批 */
  resupply_decision: boolean;
  /** 实物去向 —— 决定留下的部分能不能变成库存 */
  goods_disposition: GoodsDisposition | null;
  warehouse_instruction?: string | null;
  return_tracking_no: string | null;
  /** 补发快递单号:收货环节识别到它就自动回挂本条明细 */
  resupply_tracking_no: string | null;
  resupply_logistics_revision?: number | null;
  resupply_logistics_managed?: boolean;
  refund_amount: number | null;
  deduction_amount: number | null;
  return_done: boolean;
  resupply_done: boolean;
  status: string;
  // ---- 退货执行域(2026-08-28):决策归采购,执行归退货员,以下为服务端派生/回填 ----
  /** 退货方式:自寄 / 上门取件;不退货为 null */
  return_method: ReturnMethod | null;
  /** 退货码(上门取件),可晚补 */
  pickup_code: string | null;
  /** 取件日:码填入那天(过 12:00 不许填),以服务器时钟为准 */
  pickup_date: string | null;
  /** 寄件信息(自寄必填,自由文本) */
  return_ship_to: string | null;
  /** 运费截图 URL 列表 */
  return_receipt_json: string[];
  /** 已发飞书卡片记录 —— 抽屉据此显示「通知到谁了没有」。
   *  老数据只有 sent(没有 name / pushed_at),渲染时都要当可能缺失处理。 */
  return_card_json: ReturnCardRecord | null;
  return_handled_by: number | null;
  return_handled_by_name: string | null;
  return_handled_at: string | null;
  /** 记录这条结论的时间 —— 详情端点贴上的(退货手机页那份没有),执行时间线第一步用 */
  created_at?: string | null;
  /** 人工补记仅收尾对应网站事项，不覆写原退货/到货实际链。 */
  warehouse_manual_completion?: { return: boolean; resupply: boolean };
  warehouse_scope_quantity?: number | null;
  warehouse_decision_revision?: number | null;
}

/** 退货卡发送记录。`sent` 为空 / 整个字段为 null = 一张都没发出去。 */
export interface ReturnCardRecord {
  sent?: {
    portal_uid: number;
    message_id?: string;
    /** 发卡那刻的姓名快照(2026-09-17 起写入,老记录没有) */
    name?: string;
  }[];
  /** 最近一次发卡时间(2026-09-17 起写入,老记录没有) */
  pushed_at?: string;
}

export interface ExceptionDetail {
  current_user?: { user_id: number; name: string };
  processing_sources?: ExceptionProcessingSource[];
  exception: ExceptionBrief;
  resolutions: Resolution[];
  allocated_quantity: number;
  remaining_quantity: number;
  /** 当前用户是不是这张单的决策人(负责人 ∪ admin)—— 服务端口径,前端别自己算 */
  can_decide: boolean;
  /** 退货员名录为空:发不出退货卡,票据要常驻提示 */
  return_roster_empty: boolean;
  /** 后端判定的视图:all = 仓库操作台 / admin;mine = 决策人(2026-09-17) */
  scope?: "all" | "mine";
  /** 报的人姓名(reported_by 反查) */
  reporter_name?: string | null;
  /** 发现环节的人话 */
  source_label?: string | null;
}

export interface ListParams {
  status?: string;
  owner_user_id?: number;
  sku?: string;
  order_sn?: string;
  /** 按**报异常的人**姓名模糊搜(2026-09-17 反馈 ⑭)。查不到这个人回空列表，不是忽略 */
  reporter?: string;
  /** 1 = 只看还有退货动作没执行完的(忽略其它筛选条件) */
  pending_return?: number;
}

/** `scope` 由后端按身份判:mine 时 owner_user_id 参数会被忽略、只回指派给我的(2026-09-17)。 */
export const listExceptions = (params?: ListParams) =>
  http.request<{ scope?: "all" | "mine"; records: ExceptionBrief[] }>(
    "get",
    `${BASE}/list`,
    { params }
  );

export const getException = (id: number) =>
  http.request<ExceptionDetail>("get", `${BASE}/${id}`);

export interface ExceptionCreatePayload {
  source_type: "qc" | "assembly" | "stock_in";
  source_ref?: number;
  sku?: string;
  product_name?: string;
  order_sn?: string;
  item_id?: number;
  quantity_exception: number;
  exception_type?: string;
  exception_detail?: string;
  photos?: string[];
  owner_role?: OwnerRole;
  owner_user_id?: number;
  owner_name?: string;
}

/** 登记结果 —— 每个字段都是「后端**真的**做了什么」,界面必须照它措辞。
 *
 *  · `id`              最终那张单的号:新建的那张,或撞单时被并进的那张老单。打标签打它。
 *  · `existing`        真 = 并进了已有的未关闭单(同一 采购单 + SKU),不是新建。
 *  · `notified`        这次**真的**给负责人建了通知行没有。
 *  · `quantity_merged` 本次填的件数**进没进** `quantity_exception`。
 *  · `owner_ignored`   本次选的负责人是否被忽略(老单已有别人在处理)。
 *
 *  🔴 后三个不是装饰:并单里「同类型重试 + 老单已有负责人」那一支是**一条通知都不发、
 *     件数不进总数、负责人也不换**的(后端 `service.notify_after_merge` 末行
 *     `return None`),而界面此前无条件写「已通知负责人」—— 假成功提示。 */
export interface ExceptionCreateResult {
  id: number;
  existing: boolean;
  notified: boolean;
  quantity_merged: boolean;
  owner_ignored: boolean;
}

export const createException = (data: ExceptionCreatePayload) =>
  http.request<ExceptionCreateResult>("post", BASE, { data });

export interface ResolutionPayload {
  request_id?: string;
  source_allocations?: { qc_item_id: number; quantity: number }[];
  quantity: number;
  return_decision: boolean;
  resupply_decision: boolean;
  goods_disposition?: GoodsDisposition;
  return_tracking_no?: string | null;
  resupply_tracking_no?: string | null;
  refund_amount?: number | null;
  deduction_amount?: number | null;
  // ---- 退货执行域(2026-08-28):决策时选方式 + 填码/寄件信息 ----
  return_method?: ReturnMethod | null;
  pickup_code?: string | null;
  return_ship_to?: string | null;
  warehouse_instruction?: string | null;
}

export interface ExceptionProcessingSource {
  qc_item_id: number;
  row_id: number;
  unit_id: number;
  sku: string;
  order_sn: string;
  logistics_no: string | null;
  capacity: number;
  available_quantity: number;
}

export const getExceptionWorkRequest = (id: string) =>
  http.request<{ found: boolean; receipt?: { resolution_id?: number } }>(
    "get",
    `${BASE}/work-requests/${id}`
  );

export function newExceptionRequestId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const value = [...bytes].map(v => v.toString(16).padStart(2, "0")).join("");
  return `${value.slice(0, 8)}-${value.slice(8, 12)}-${value.slice(12, 16)}-${value.slice(16, 20)}-${value.slice(20)}`;
}

/** 超出剩余数量时后端返回 400,message 形如「超出异常总数:已分配 12,本次 20,总数 25」。
 * roster_empty:退货员名录为空时为 true,提示去云仓管理页加人。 */
export const addResolution = (id: number, data: ResolutionPayload) =>
  http.request<{
    id: number;
    remaining_quantity: number;
    roster_empty: boolean;
  }>("post", `${BASE}/${id}/resolutions`, { data });

/** 改明细。数量不可改(会破坏守恒),要改先删了重加。 */
export type ResolutionUpdatePayload = Partial<
  Omit<ResolutionPayload, "quantity">
> & {
  return_done?: boolean;
  resupply_done?: boolean;
  expected_decision_revision?: number;
  expected_revision?: number;
};

export interface WarehouseOpinionContext {
  resolution: Resolution;
  handoff: {
    decision_revision: number;
    revision: number;
    decision: { scope_is_remaining?: boolean; scope_quantity?: number | null };
    completed_quantity: number | null;
    remaining_quantity: number | null;
    result_status: string;
  };
}

export const getWarehouseOpinion = (rid: number) =>
  http.request<WarehouseOpinionContext>(
    "get",
    `${BASE}/resolutions/${rid}/warehouse`
  );

export interface ResupplyShipmentValues {
  tracking_no: string | null;
  note: string | null;
  quantity: number | null;
}
export interface ResupplyShipment extends ResupplyShipmentValues {
  id: number;
  cancelled: boolean;
  created_by: { id: number; name: string };
  created_at: string;
  updated_by: { id: number; name: string };
  updated_at: string;
}
export interface ResupplyLogisticsContext {
  current_user: { id: number; name: string };
  resolution: {
    id: number;
    exception_id: number;
    order_sn: string | null;
    sku: string | null;
    product_name: string | null;
    quantity: number;
    resupply_decision: boolean;
    status: string;
    exception_status: string;
  };
  revision: number;
  managed: boolean;
  can_write: boolean;
  read_only_reason: string | null;
  rows: ResupplyShipment[];
  legacy_reference: {
    value: string | null;
    kind: "number" | "note" | "empty" | "unconfirmed";
    label: string;
  };
  history: {
    id: number;
    shipment_id: number;
    action: "create" | "correct" | "cancel" | "restore";
    revision: number;
    changed: boolean;
    actor: { id: number; name: string };
    at: string;
    before: (ResupplyShipmentValues & { cancelled: boolean }) | null;
    after: ResupplyShipmentValues & { cancelled: boolean };
  }[];
  truncated: boolean;
  warnings: string[];
}
export type ResupplyLogisticsAction =
  | "create"
  | "correct"
  | "cancel"
  | "restore";
export interface ResupplyLogisticsRequest {
  request_id: string;
  expected_revision: number;
  action: ResupplyLogisticsAction;
  shipment_id?: number;
  tracking_no?: string | null;
  note?: string | null;
  quantity?: number | null;
}
export interface ResupplyLogisticsReceipt {
  ok: true;
  request_id: string;
  resolution_id: number;
  shipment_id: number;
  revision: number;
  managed: true;
  changed: boolean;
  existing: boolean;
}
export const getResupplyLogistics = (rid: number) =>
  http.request<ResupplyLogisticsContext>(
    "get",
    `${BASE}/resolutions/${rid}/resupply-logistics`
  );
export const saveResupplyLogistics = (
  rid: number,
  data: ResupplyLogisticsRequest
) =>
  http.request<ResupplyLogisticsReceipt>(
    "post",
    `${BASE}/resolutions/${rid}/resupply-logistics/actions`,
    { data }
  );
export const getResupplyLogisticsRequest = (rid: number, requestId: string) =>
  http.request<{ found: boolean; receipt?: ResupplyLogisticsReceipt }>(
    "get",
    `${BASE}/resolutions/${rid}/resupply-logistics/requests/${requestId}`
  );

export const updateResolution = (rid: number, data: ResolutionUpdatePayload) =>
  http.request<{
    ok: boolean;
    status: string;
    pickup_date: string | null;
    code_changed: boolean;
  }>("put", `${BASE}/resolutions/${rid}`, { data });

/** 重发退货员卡片(2026-09-17)。不动任何业务字段 —— 此前唯一的再次发卡途径是改退货码,
 *  而那意味着码真的变了。名录空 / 已办结 / 还没填码时后端 400,detail 里写明原因。
 *  发卡本身在后台任务里,`handlers` 是这次发给几个人,不是成功几张。 */
export const resendReturnCard = (rid: number) =>
  http.request<{ ok: boolean; handlers: number }>(
    "post",
    `${BASE}/resolutions/${rid}/resend-card`
  );

/** 改指派 —— 决策人是「运营或采购」,不固定 */
export const changeOwner = (
  id: number,
  data: { owner_role: OwnerRole; owner_user_id?: number; owner_name?: string }
) =>
  http.request<{ ok: boolean; owner_role: string; owner_name: string | null }>(
    "put",
    `${BASE}/${id}/owner`,
    { data }
  );

/** 申请关闭。前置:remaining_quantity === 0 且所有明细已了结,否则后端 400。 */
export const requestClose = (id: number) =>
  http.request<{ ok: boolean; status: string }>(
    "post",
    `${BASE}/${id}/request-close`
  );

/** 关闭复核 —— 仅管理员。reject 时 reason 必填。 */
export const reviewException = (
  id: number,
  data: { action: "approve" | "reject"; reason?: string }
) =>
  http.request<{ ok: boolean; status: string }>(
    "post",
    `${BASE}/${id}/review`,
    {
      data
    }
  );

/**
 * 本人待处理的新品质检资料条数 —— 仓库确认计数的新品来源。
 *
 * ★ 专门的计数端点，不要改成拉 `/review/pending` 再数长度：那个端点每条都要拼
 *   明细和图（最多 200 条），而红点每 30 秒轮一次、每个在线运营一份。
 */
export function getQcReviewPendingCount() {
  return http.request<{ count: number }>(
    "get",
    "/api/purchase-warehouse/qc/review/pending-count"
  );
}

/** 本人待处理异常条数；独立计数，避免为菜单轮询读取整份异常列表。 */
export function getExceptionPendingCount() {
  return http.request<{ count: number }>("get", `${BASE}/pending-count`);
}
