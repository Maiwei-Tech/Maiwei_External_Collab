import { http } from "@/utils/http";

/**
 * 云仓出库后台页用的接口。现场作业走的是 H5(outbound.html),不经过这里。
 *
 * 🔴 **没有领星相关的任何东西** —— 下架在别处做(2026-08-27 用户明确),
 *    所以这里既没有 `retry` 重推,也没有 `lingxing` 出参。别照着
 *    `warehouse-inbound.ts` 把那几样一起抄过来。
 */
const BASE = "/api/purchase-warehouse/outbound";

export interface OutboundRecord {
  id: number;
  /** 溯源锚点:质检单元 id(10×10 面单条码编的就是它,与入库同一个) */
  unit_id?: number | null;
  sku?: string | null;
  /** 品名 —— 后端**反查**出来的,不落库:质检那边改了名这里自动跟着变 */
  product_name?: string | null;
  /** single / combo */
  kind?: string | null;
  order_sn?: string | null;
  board_no?: string | null;
  /** 货架**条形码**(系统发的、永不变) */
  shelf_code?: string | null;
  /** 货架别名 —— 同样是反查的。**列表要显示这个**,条形码只作回落:
   *  别名给人看,条形码给扫码枪看(用户 2026-08-19) */
  shelf_name?: string | null;
  quantity: number;
  operator_name?: string | null;
  created_at?: string | null;
}

export interface OutboundRecordFilters {
  /** **精确**匹配(现场扫出来的整串) */
  sku?: string;
  /** SKU / 采购单号 模糊匹配 —— 后台页手输半截用这个 */
  keyword?: string;
  operator?: string;
  /** 含当天(后端换算成开区间) */
  date_from?: string;
  date_to?: string;
  offset?: number;
  limit?: number;
}

export const listOutboundRecords = (params: OutboundRecordFilters = {}) =>
  http.request<OutboundRecord[]>("get", `${BASE}/records`, { params });

/** 某个质检单元的可出库存(按货架分)。后台页用来核对,现场靠 H5 那份。 */
export interface OutboundStock {
  unit_id: number;
  sku?: string | null;
  product_name?: string | null;
  kind?: string | null;
  board_no?: string | null;
  inbound_qty: number;
  outbound_qty: number;
  available_qty: number;
  shelves: Array<{
    shelf_code?: string | null;
    shelf_name?: string | null;
    inbound_qty: number;
    outbound_qty: number;
    available_qty: number;
  }>;
}

export const getOutboundStock = (unitId: number) =>
  http.request<OutboundStock>("get", `${BASE}/stock/${unitId}`);

/**
 * 库位查询的一行 = **一个 SKU 在一个货架上**还剩多少。
 *
 * 同一个 SKU 分批到货(多个质检单元)会被汇总进同一行:`units` 说明它是几批凑的,
 * `board_nos` 是那几批各自的板号。**只返回还有货的**,出空的架子不列。
 */
export interface StockLocation {
  sku?: string | null;
  shelf_code?: string | null;
  shelf_name?: string | null;
  quantity: number;
  units: number;
  board_nos: string[];
}

export const listStockLocations = (sku: string, limit = 200) =>
  http.request<StockLocation[]>("get", `${BASE}/locations`, {
    params: { sku, limit }
  });
