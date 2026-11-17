import { http } from "@/utils/http";

/**
 * 物流数据分析(云仓管理 › 物流数据分析)。
 *
 * 后端直接读两张飞书表(物流表 + 运营表,按货件号合并),不存库。门禁 `warehouse_admin`。
 * 字段与 backend/logistics_analysis/analysis.py 的 build_overview 一一对应。
 */

export interface LaStats {
  shipments: number;
  /** 算得出时效的票数(已签收且日期齐全) */
  days_n: number;
  /** 时效中位数(天) */
  p50: number | null;
  /** 慢的时候:十票里九票在这个天数内签收 */
  p90: number | null;
  /** 单价 = Σ运费 ÷ Σ计费重(元/kg) */
  ykg: number | null;
}

export interface LaCarrier extends LaStats {
  name: string;
  /** 占这条线票数的百分比(整数) */
  share: number;
  /** 按旧名合并进来的票:{旧名: 票数} */
  merged_from: Record<string, number>;
  /** 单价和同方式主力差两倍以上,多半是渠道填错 */
  price_flag: boolean;
}

export interface LaTier {
  label: string;
  shipments: number;
  /** 这一重量段每票单价的中位数 */
  ykg: number | null;
}

export interface LaTax extends LaStats {
  tax: "递延" | "包税" | "不包税";
}

export interface LaMonth {
  month: string;
  shipments: number;
  signed: number;
  days_n: number;
  p50: number | null;
  ykg: number | null;
}

export interface LaLane extends LaStats {
  /** 大国家是方式名(空派);「其它」里是「加拿大·空派」 */
  label: string;
  country: string;
  mode: "空派" | "卡航" | "铁路" | "海派";
  carriers: LaCarrier[];
  tiers: LaTier[];
  taxes: LaTax[];
  monthly: LaMonth[];
  signed: number;
  /** 签收栏写了字(多为「已上架」)、没有日期 */
  sign_text: number;
  /** 既没签收日期也没写字:在途 */
  unsigned: number;
}

export interface LaCountry {
  key: string;
  label: string;
  shipments: number;
  kg: number;
  fee: number;
  ykg: number | null;
  signed: number;
  sign_text: number;
  unsigned: number;
  countries: string[];
  lanes: LaLane[];
}

export interface LaIssue {
  code: string;
  title: string;
  count: number;
  /** 计数单位:「票」或「个工作表」 */
  unit: string;
  detail: string;
  impact: string;
}

export interface LogisticsOverview {
  year: number;
  fetched_at: string;
  fetch_seconds: number;
  sources: { title: string; sheets: number; rows: number }[];
  months: string[];
  countries: LaCountry[];
  shipments: number;
  recognized: number;
  issues: LaIssue[];
  thresholds: { thin_days: number; min_country: number };
  /** 飞书这次没读成功,返回的是上一次的数据 */
  stale: boolean;
  error: string | null;
}

/** 冷启动要连调十来次飞书接口(实测 5 秒上下),超时放宽到 60 秒 */
export const getLogisticsOverview = (refresh = false) =>
  http.request<LogisticsOverview>("get", "/api/logistics-analysis/overview", {
    params: refresh ? { refresh: true } : {},
    timeout: 60000
  });
