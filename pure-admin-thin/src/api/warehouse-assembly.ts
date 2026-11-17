import { http } from "@/utils/http";
import type { AssemblyExceptionReceipt } from "./warehouse-assembly-exceptions";

const BASE = "/api/purchase-warehouse/assembly";

/**
 * 云仓组装(048)后台页用的接口。现场打卡走的是免登录 H5(assembly.html + 一次性 token),
 * 不经过这里。
 *
 * 本端点挂在 `issue_router` 上,门禁是 `require_any_menu("warehouse", "warehouse_qc")`
 * —— 看记录的是仓库管理和质检员,与签发组装单的是同一批人。组装模块**没有自己的
 * 菜单 key**(现场页免登录,key 对它无意义)。
 *
 * 字段与 backend/purchase_warehouse/assembly/schemas.py 一一对应,改后端要同步改这里
 * —— 挂了 response_model 的端点,漏在这边只是类型对不上,漏在那边会被 FastAPI 静默丢掉。
 */

/** 板上一种交付 SKU。数量与难度都来自质检(047),组装侧只读不算。 */
export interface AssemblyPlanItem {
  unit_id?: number;
  exception_ids?: number[];
  assembly_exception_reports?: AssemblyExceptionReceipt[];
  sku: string | null;
  product_name: string | null;
  /** single | combo */
  kind: string | null;
  /** 应组装数量。null 表示原始资料未记录，不代表 0。 */
  qty: number | null;
  /** 打包难度 —— `warehouse_qc_units.grade`,那一单质检**确认过的快照**
   *  (不是 SKU 表里的当前值:组装记录是历史,SKU 表后来被改不该让历史跟着变)。
   *  **字符串**:新写入是 "1"–"10",存量有 A/B/C 之类的老自由文本 */
  pack_grade: string | null;
}

/** 一行 = 一次组装。同一块板多次使用时，各轮货品和人员分别展示。 */
export interface AssemblyRecord {
  /** 本轮第一条组装事件 ID；旧接口兼容时可能缺失。 */
  round_id?: number;
  board_no: string;
  /** 待组装 | 组装中 | 组装完成 */
  status: string;
  table_no: string | null;
  /** 开工时现场手填的负责人。2026-08-17 之前的老记录没有,是 null */
  operator_name: string | null;
  started_at: string | null;
  finished_at: string | null;
  /** 第一次开工 → 最后一次完工的秒数。没完工就是 null(不猜) */
  duration_seconds: number | null;
  items: AssemblyPlanItem[];
  /** 本轮货品查询结果，不能把查询失败当作历史不存在。 */
  items_state?: "ready" | "error" | "unlinked";
  /** 只查到有证据的一部分货品，合计应为 null。 */
  items_partial?: boolean;
  /** 板应完成合计。null 表示未知或资料不完整，不代表 0。 */
  total: number | null;
  /** 旧接口兼容字段，新页面使用 items_state 判断。 */
  items_lost?: boolean;
}

export interface AssemblyRecordFilters {
  board_no?: string;
  operator?: string;
  /** 含当天 —— 后端负责 +1 天转成开区间 */
  date_from?: string;
  date_to?: string;
  offset?: number;
  limit?: number;
}

/** 组装记录列表,最近有动作的板在前。筛选一律交给后端(端点是分页的)。 */
export const listAssemblyRecords = (params: AssemblyRecordFilters = {}) =>
  http.request<AssemblyRecord[]>("get", `${BASE}/records`, { params });
