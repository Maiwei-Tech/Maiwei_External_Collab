import { http } from "@/utils/http";
import { getToken, formatToken } from "@/utils/auth";

const BASE = "/api/purchase-warehouse/inbound";

/**
 * 云仓入库(049)后台页用的接口。现场作业走的是 H5(inbound.html),不经过这里。
 *
 * 整个 router 挂 `require_menu("warehouse_inbound")`,菜单没授权的人调任何一条都是 403。
 * 字段与 backend/purchase_warehouse/inbound/schemas.py 一一对应,改后端要同步改这里
 * —— 挂了 response_model 的端点,漏在这边只是类型对不上,漏在那边会被 FastAPI 静默丢掉。
 */

/** 领星同步结果。`ok=false && skipped=true` 是「没发出去」,不是「发了失败」 */
export interface LingxingResult {
  ok?: boolean;
  /** 已有单号 / 未配置凭证 / 良品数为 0 / 缺 SKU —— 四种都不算失败,也不消耗 attempts */
  skipped?: boolean;
  msg?: string;
  attempts?: number;
  /** 加工单专有:超时,不确定领星建没建单,重推前要人去 ERP 后台核对 */
  uncertain?: boolean;
  /** 已进入原单核对或因数据问题停止重推。 */
  retry_blocked?: string;
  /** 加工待办的人工确认留痕，不代表领星接口核验。 */
  done_by?: string;
  done_at?: string;
  /** 仓库人工确认已在领星处理，不代表接口已核验或同步成功。 */
  offline_completed?: {
    at: string;
    by_id?: number;
    by_name?: string;
    note?: string;
    reference?: string;
  };
}

export interface InboundChild {
  sku?: string;
  order_sn?: string | null;
  good_num?: number;
  ok?: boolean;
  msg?: string;
  lingxing_order_sn?: string | null;
  reconciliation_hold?: boolean | Record<string, unknown>;
}

/**
 * 一条入库记录。列表 / 提交 / 重推**共用同一份出参**(后端 InboundRecordOut)。
 *
 * 一条记录 = 一个货架 = 一个数量(1:1)。同一个 SKU 放两个架子就是两条独立记录,
 * 各自有独立幂等码、领星那边各一张入库单 —— 所以这里没有「绑定进度」这种东西。
 */
export interface InboundRecord {
  id: number;
  /** 溯源锚点:扫 10×10 面单条码扫出来的**质检单元** id(`warehouse_qc_units.id`)。
   *  2026-08-15 随 047 单元化从 `qc_item_id` 改名 —— 后者已降级成单元下的点数明细行。 */
  unit_id: number | null;
  sku: string | null;
  /** 品名 —— **反查质检单元得来的,不落库**。质检改了名这里自动跟着变 */
  product_name: string | null;
  /** single / combo。组合品在后台展开成「N 张子件入库单 + 1 张加工单」,
   *  现场流程与单品完全一样(扫面单 → 填主 SKU 数量 → 扫货架) */
  kind: string | null;
  /** 加工计划号(仅 combo) */
  ptp_sn: string | null;
  /** 组合品展开的过程与结果。后端**故意留成自由 dict**(service 以后加的键不被丢掉),
   *  这里只标注前端用得到的那几个 —— 其余键照样在,只是没类型 */
  combo: {
    children?: InboundChild[];
    process?: Record<string, any>;
    recipe?: { sku?: string; rate?: number }[];
  } | null;
  /** 🔴 组合品恒为空 —— 主 SKU 自己没有采购单,货是几个子件分别采购来的。
   *  显示时走 `combo.children[].order_sn`(见入库记录页的 poList) */
  order_sn: string | null;
  /** 报给领星的良品数,**同时就是放上这个货架的数量** */
  good_num: number;
  /** 不良数**只存本地不进领星**,现场只填不查 —— 后台页是唯一能看到它的地方 */
  bad_num: number;
  /** 确认跳过防重复扫闸时选的原因(2026-09-17);正常提交为 null。
   *  有值 = 现场在「疑似重复扫」那一屏拍板说「确实是另一笔」—— 事后分辨真两批还是手滑就靠它 */
  force_reason?: string | null;
  /** 报领星的两个必填 id —— 领星报错时要看它们对不对 */
  wid: number | null;
  supplier_id: number | null;
  /** 🔴 货架**条形码**(系统发的、永不变),不是名字 */
  shelf_code: string | null;
  /** 反查出来的货架别名,**不落库** —— 改别名后历史自动显示新名字。
   *  查不到(货架被删了)时为 null,显示时回落到 shelf_code */
  shelf_name: string | null;
  /** 重推复用同一个 —— 换一个就是重复建单 */
  idempotent_code: string | null;
  /** 空 = 还没报成领星(真失败 / 受理未回单号 / 未配置跳过),据此给「重推」 */
  lingxing_order_sn: string | null;
  lingxing: LingxingResult | null;
  operator_name: string | null;
  created_at: string | null;
}

export interface InboundRecordFilters {
  /** 起始日(含),YYYY-MM-DD */
  date_from?: string;
  /** 结束日(含),YYYY-MM-DD —— 后端自己 +1 天转成开区间 */
  date_to?: string;
  /** **精确**匹配,现场扫出来的整串 —— 要模糊找用 keyword */
  sku?: string;
  /** SKU / 采购单号 模糊匹配 */
  keyword?: string;
  /** 操作人姓名 模糊匹配 */
  operator?: string;
  /** 只看还没拿到领星单号的(可重推) */
  lingxing_failed?: boolean;
}

export const listInboundRecords = (
  params: InboundRecordFilters & { offset?: number; limit?: number }
) => http.request<InboundRecord[]>("get", `${BASE}/records`, { params });

/**
 * 重推一条没报成的入库记录。**后端复用原幂等码**,已经拿到单号的记录一个请求都不会发出去,
 * 所以这里点重了也不会重复建单。
 */
export const retryInboundPush = (recordId: number) =>
  http.request<InboundRecord>("post", `${BASE}/records/${recordId}/retry`);

/** 仓库登记本笔已在领星处理完成，结束网站待办。 */
export const completeInboundOffline = (recordId: number) =>
  http.request<InboundRecord>(
    "post",
    `${BASE}/records/${recordId}/offline-complete`
  );

/**
 * 货架 = **一个不变的条形码 + 一个可改的别名**(2026-08-17 最终形态)。
 *
 * · `code` 条形码 —— 系统生成的纯数字,唯一,**永不改**。贴在架子上,现场扫的就是它,
 *   入库记录里存的也是它
 * · `name` 别名 —— 人看的,随时可改。改别名**不动任何记录、也不用重印标签**
 *
 * 没有「停用」(现场扫码进来,停用拦不住);删除要求架子上没货。
 */
export interface Shelf {
  id: number;
  code: string;
  name: string;
}

const SHELVES = `${BASE}/shelves`;

/** 货架名录,按录入顺序。去掉停用之后每一行都是在用的,没有筛选参数 */
export const listShelves = () => http.request<Shelf[]>("get", SHELVES);

/** 新增:人只给**别名**,条形码由系统发(不接受外部指定) */
export const createShelf = (name: string) =>
  http.request<Shelf>("post", SHELVES, { data: { name } });

/** 改名 —— **只改别名**,条形码不动,入库记录一行都不用改 */
export const renameShelf = (id: number, name: string) =>
  http.request<Shelf>("put", `${SHELVES}/${id}`, { data: { name } });

/** 删除 —— 架子上还有货时后端返 400,detail 里带中文原因 */
export const deleteShelf = (id: number) =>
  http.request<{ id: number; code: string; deleted: boolean }>(
    "delete",
    `${SHELVES}/${id}`
  );

/**
 * 货架标签 PDF。`ids` 为空 = 全部;`w`/`h` 是**实际热敏纸**的毫米数。
 *
 * 🔴 **必须 fetch + blob,不能 `window.open(url)`。** 新标签页不会带
 *    Authorization 头(token 在 localStorage 里、靠 JS 拼进请求头),而这条端点
 *    挂着登录态依赖 —— 直接开就是 `{"detail":"Not authenticated"}`。
 *    2026-08-19 质检那边的下载按钮就是这么挂的,别再走一遍。
 */
export async function fetchShelfLabelsPdf(
  ids: number[],
  w: number,
  h: number
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const qs = new URLSearchParams({ w: String(w), h: String(h) });
  if (ids.length) qs.set("ids", ids.join(","));
  const resp = await fetch(`${SHELVES}/labels.pdf?${qs}`, { headers });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

/**
 * 加工单三态。与 backend/purchase_warehouse/inbound/models.py 的
 * PROCESS_ORDER_STATUSES 一字不差 —— 后端按字符串等值筛,写错就是永远查不到。
 */
export const PROCESS_ORDER_STATUSES = ["待创建", "已创建", "已完成"] as const;

/**
 * 一张组合品加工单。
 *
 * 🔴 `status="已创建"` 是**显式的中间态**:领星没有开放「完成加工单」的接口,建完之后
 * 要人工去 ERP 后台点完成,系统无法自动确认。它会长期挂着 —— 不是 bug,但必须盯着。
 */
export interface ProcessOrder {
  id: number;
  /** 本笔真实入库；历史未建立可靠关联时为空 */
  inbound_record_id: number | null;
  ptp_no: string | null;
  /** 领星回的加工单号 PTxxxxxxx,未成功时为空 */
  lingxing_process_sn: string | null;
  combo_sku: string | null;
  quantity_num: number;
  status: string;
  lingxing: LingxingResult | null;
  created_at: string | null;
  updated_at: string | null;
}

export const listProcessOrders = (params: {
  status?: string;
  ptp_no?: string;
  /** 最久没动的排最前 —— 排序在 SQL 里做,翻页后前端再排只排得动当前这一页 */
  stale_first?: boolean;
  offset?: number;
  limit?: number;
}) => http.request<ProcessOrder[]>("get", `${BASE}/process-orders`, { params });

/** 只登记本笔已在领星办完的人工确认，不调用领星建单或核验。 */
export const markProcessOrderDone = (id: number) =>
  http.request<ProcessOrder>("post", `${BASE}/process-orders/${id}/done`);

/**
 * 数量核对的一行 = 一个质检单元。四个数放一起对(交接单 §5)。
 *
 * 🔴 三处 `null` 与 `0` **语义完全不同**,渲染时不许折成 0:
 *   · `plan_sets` = null —— 业务库拿不到 / 那张表当晚还没重灌(T+1)
 *   · `expected_sets` = null —— 有子件还没点数,套数算不出来
 *   · `diff` = null —— 同上,没有应收就谈不上差额
 */
export interface ReconcileRow {
  unit_id: number | null;
  sku: string | null;
  kind: string | null;
  ptp_sn: string | null;
  board_no: string | null;
  /** ① 应做套数 —— process_plan.group_quantity_process_plan(跨库) */
  plan_sets: number | null;
  /** 那张表每晚 22:00 全量重灌,停更时看着仍「有数据」,所以要显示同步时间 */
  plan_sync_time: string | null;
  /** ② 应收套数 —— 实收扣掉「退回供应商 + 报废」后按配比取木桶最小值 */
  expected_sets: number | null;
  /** ③ 异常:已扣掉的件数 / 还没结论的件数(后者**没扣**,只是标出来提醒) */
  gone_qty: number;
  pending_qty: number;
  /** ④ 实入 */
  inbound_sets: number;
  bad_num: number;
  /** 提交了几次(一个 SKU 放几个货架就是几次,多次是正常的) */
  times: number;
  last_at: string | null;
  /** 应收 − 实入 */
  diff: number | null;
}

/** 数量核对 —— 入库最后一道关。`only_diff` 会**保留**算不出来的行(那正是要看的) */
export const reconcileInbound = (params: {
  only_diff?: boolean;
  date_from?: string;
  date_to?: string;
  offset?: number;
  limit?: number;
}) => http.request<ReconcileRow[]>("get", `${BASE}/reconcile`, { params });
