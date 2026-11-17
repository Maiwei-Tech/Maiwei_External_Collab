import { http } from "@/utils/http";

/** 市场周期分析 —— 只读运营导出到共享盘的卖家精灵市场文件。 */
export interface MarketRow {
  site: string;
  siteLabel: string;
  keyword: string;
  mainKeyword?: string;
  trafficPeak: string;
  trafficMonths: number;
  salesPeak: string;
  salesMonths: number;
  /** 流量峰领先销量峰几个月;负数=销量在前;null=样本不足不给结论 */
  leadMonths: number | null;
  /** 季节指数极差,越大越吃季节 */
  seasonalStrength: number | null;
  trafficIndex: Record<string, number>;
  salesIndex: Record<string, number>;
  error?: string;
}

export interface MarketOverview {
  available: boolean;
  root: string;
  rows: MarketRow[];
}

export interface MarketPoint {
  month: string;
  value: number;
  revenue?: number | null;
}

export interface MarketDetail {
  site: string;
  siteLabel: string;
  keyword: string;
  mainKeyword: string;
  relatedKeywords: string[];
  window: string;
  source?: {
    kind: string;
    fileName: string;
    updatedAt: string;
  };
  overview: Record<string, string>;
  traffic: {
    months: number;
    range: string[];
    index: Record<string, number>;
    peakMonth: number | null;
    peakLabel: string;
    series: MarketPoint[];
  };
  sales: {
    months: number;
    range: string[];
    index: Record<string, number>;
    peakMonth: number | null;
    peakLabel: string;
    series: MarketPoint[];
  };
  leadMonths: number | null;
  seasonalStrength: number | null;
  competitors?: MarketTable;
  distributions?: Record<string, MarketTable>;
  capabilities?: {
    marketOverview: boolean;
    searchTrend: boolean;
    salesTrend: boolean;
    competitors: boolean;
    distributions: string[];
    abaRankTrend: boolean;
    googleTrend: boolean;
    ppcBidTrend: boolean;
  };
}

export interface MarketTable {
  columns: string[];
  rows: Array<Record<string, string | number | boolean | null>>;
}

export interface ProductMarketMatch {
  configured: boolean;
  file: string;
  matchedBy: "asin" | "local_sku" | "";
  marketExists: boolean;
  note: string;
  mapping: null | {
    site: string;
    asin: string;
    localSku: string;
    keyword: string;
    note: string;
  };
}

export const fetchMarketOverview = () =>
  http.request<MarketOverview>("get", "/api/market-cycle/overview", {
    timeout: 60000
  } as any);

export const fetchMarketDetail = (site: string, keyword: string) =>
  http.request<MarketDetail>("get", "/api/market-cycle/detail", {
    params: { site, keyword },
    timeout: 60000
  } as any);

export const fetchProductMarketMatch = (params: {
  site: string;
  asin?: string;
  localSku?: string;
}) =>
  http.request<ProductMarketMatch>("get", "/api/market-cycle/product-match", {
    params: {
      site: params.site,
      asin: params.asin || "",
      local_sku: params.localSku || ""
    },
    timeout: 60000
  } as any);
