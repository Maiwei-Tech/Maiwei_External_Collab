import { http } from "@/utils/http";
import { getToken, formatToken } from "@/utils/auth";

const BASE = "/api/purchase-warehouse/bi";

/**
 * 云仓 BI · 岗位数据。需求来源:`演示业务组06数据统计与展示需求汇总.xlsx` 第二块。
 *
 * ⚠️ **不要并进 `warehouse-bi.ts`** —— 那个文件是**发货计划看板**
 * (`views/warehouse-bi/index.vue` + 后端 `warehouse_bi_router.py`)的契约,
 * 跟这里不是一回事。2026-08-20 我把那个文件整个覆盖过一次,直接把那个页面打挂了。
 */
export interface StagePerson {
  name: string;
  count: number;
  /** 质检:新品/老品 × 单品/组合品四象限 */
  new_single?: number;
  new_combo?: number;
  old_single?: number;
  old_combo?: number;
  /** 入库:单品/组合品笔数 + 件数 */
  single?: number;
  combo?: number;
  qty?: number;
}

export interface Stage {
  key: string;
  name: string;
  /** 计量单位:快递单 / 单元 / 板 / 笔 / 票 —— 各环节不同,不能混着加总 */
  unit: string;
  /** 🔴 `null` = 这一格**查挂了**(看 error),不是「没干活」。0 才是没干活 */
  total: number | null;
  people: StagePerson[];
  /** 有细分列时给出列名,前端据此决定表格画几列 */
  columns?: string[];
  /** 入库专有:件数合计 */
  qty?: number;
  /** 🔴 出库三环节为 true —— 日期按**整票完成时间**归属,不是各环节自己的完成时刻 */
  approx?: boolean;
  /** 这一格查挂了的原因 */
  error?: string;
}

export interface StaffStats {
  date: string;
  stages: Stage[];
}

export const getStaffStats = (date?: string) =>
  http.request<StaffStats>("get", `${BASE}/staff`, { params: { date } });

/**
 * 运营数据 —— 各端「应完成 vs 未完成」(需求 Excel 第一块)。
 *
 * 🔴 「应完成」**不含作废**:作废的单子不是「没做完」,是「不用做了」。
 * 🔴 件数用数量列相减,不按状态推 —— 按状态数单会把「到了一半」的整单算成未完成。
 */
export interface OpsCard {
  key: string;
  name: string;
  /** 单 / 件 / 个 / 票 / 行 —— 各卡不同,不能混着加总 */
  unit: string;
  should: number;
  undone: number;
  /** = should - undone,后端算好的(三个数各查一次迟早对不上) */
  done: number;
  /** 节点卡专有:卡在哪个审批节点 */
  node?: string;
}

export interface OpsSection {
  key: string;
  name: string;
  cards: OpsCard[];
  /** 这一段查挂了的原因 —— 只降级这一段,别的照常 */
  error?: string;
}

export interface OpsStats {
  month: string;
  sections: OpsSection[];
}

export const getOpsStats = (month?: string) =>
  http.request<OpsStats>("get", `${BASE}/ops`, { params: { month } });

/**
 * 时效数据 —— 各环节耗时(需求 Excel 第三块)。
 *
 * 🔴 给**中位数和 P90,不给平均** —— 一票卡三天就能把平均拉到没法看,而那是异常。
 *    中位说明「通常多久」,P90 说明「差的时候多久」。
 */
export interface TimingRow {
  key: string;
  name: string;
  /** 样本票数/单元数 */
  count: number;
  median: number | null;
  p90: number | null;
  max: number | null;
  /** 超过 slow_h 的条数 */
  slow: number;
  /** 这一行的超时线(小时)。各环节差得远,由后端按环节给 */
  slow_h: number | null;
}

/** 收了货还没入库的 PO —— 全流程那一段专有 */
export interface PendingPo {
  order_sn: string;
  /** 已经等了多少小时 */
  hours: number;
  since: string;
}

export interface TimingSection {
  key: string;
  name: string;
  rows: TimingRow[];
  /**
   * 🔴 只在「入库全流程」那一段有:收了货但一笔都没入库的 PO。
   * 时效只统计走完的单子,等于把「卡了半个月还没入」的那批从视野里抹掉,
   * 而那恰恰是最该看的 —— 所以单独列出来。
   */
  pending?: PendingPo[];
  pending_total?: number;
  error?: string;
}

export interface TimingStats {
  month: string;
  sections: TimingSection[];
}

export const getTimingStats = (month?: string) =>
  http.request<TimingStats>("get", `${BASE}/timing`, { params: { month } });

/**
 * 月度汇总表(xlsx)。需求三块都写着「月度可下载当月所有数据汇总表」。
 *
 * 🔴 **必须 fetch + blob,不能 `window.open(url)`** —— 新标签页不带
 *    Authorization 头,端点挂着登录态依赖,直接开就是 Not authenticated。
 */
export async function fetchBiMonthXlsx(month?: string): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const qs = month ? `?month=${encodeURIComponent(month)}` : "";
  const resp = await fetch(`${BASE}/export.xlsx${qs}`, { headers });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

/**
 * 看板顶部那七个数 —— 「现在各节点堆了多少活」。
 *
 * 🔴 `value` 为 **null = 这一格查挂了**(看 error),不是「没积压」——
 *    0 会被读成完全相反的结论。
 */
export interface OverviewCell {
  key: string;
  label: string;
  value: number | null;
  caption: string;
  tone: string;
  unit: string;
  error?: string;
}

export const getOverview = () =>
  http.request<{ cells: OverviewCell[] }>("get", `${BASE}/overview`);

/** 看板四张图的真数据。一张查挂了只有那张带 error,别的照常画 */
export interface ChartItem {
  name: string;
  value: number;
}

export interface ChartBlock {
  key: string;
  name: string;
  items: ChartItem[];
  error?: string;
}

export const getCharts = () =>
  http.request<{ charts: ChartBlock[] }>("get", `${BASE}/charts`);

/**
 * 看板底部明细表:一行 = 一个质检单元(贯穿质检 → 组装 → 入库)。
 *
 * 🔴 `status` 是**推出来的**,不是某一列:单元自己的 status 只到「质检完成」,
 *    后面的进度分散在板状态和入库记录里,后端按「最靠后的事实」倒推。
 */
export interface WorkRow {
  unit_id: number;
  sku: string | null;
  product_name: string | null;
  kind: string | null;
  status: string;
  board_no: string | null;
  wid: number | null;
  grade: string | null;
  is_new: boolean;
  qc_by: string | null;
  qc_at: string | null;
  inbound_qty: number;
  urgent: boolean;
}

export const getWorkRows = (status?: string, limit = 300) =>
  http.request<{ rows: WorkRow[]; total: number }>("get", `${BASE}/rows`, {
    params: { status, limit }
  });
