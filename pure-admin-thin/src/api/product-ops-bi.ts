import { http } from "@/utils/http";

export interface ProductOpsTopProduct {
  sid: string;
  shop: string;
  operator: string;
  asin: string;
  sellerSku: string;
  localSku: string;
  name: string;
  imageUrl: string;
  grade: string;
  category: string;
  sales30: number;
  fbaAvailable: number;
  bigRank: number | null;
  bigCategory: string;
  smallRank: number | null;
  smallCategory: string;
}

export interface ProductOpsBiResponse {
  asOf: string | null;
  filters: { operators: string[]; teams: string[]; sites: string[] };
  kpis: {
    products: number;
    operators: number;
    highGradeProducts: number;
    weeklyTotal: number;
    weeklyCompleted: number;
    weeklyRate: number | null;
    clearanceProducts: number;
    clearanceTracked: number;
    clearanceInventory: number;
    clearanceTrackedInventory: number;
  };
  actions: Array<{
    action: string;
    total: number;
    tracked: number;
    pending: number;
    inventory: number;
    trackedInventory: number;
    trackedRate: number | null;
  }>;
  benchmarks: Record<
    "clearanceSku" | "clearanceInventory" | "agedOver90",
    {
      numerator: number;
      denominator: number;
      overallRate: number | null;
      operatorAverageRate: number | null;
      operatorMedianRate: number | null;
      nonZeroOperatorMedianRate?: number | null;
      positiveOperatorCount?: number;
      validOperatorCount?: number;
    }
  >;
  teams: Array<{
    team: string;
    operators: number;
    total: number;
    clearanceProducts: number;
    clearanceSkuRate: number | null;
    inventory: number;
    clearanceInventory: number;
    clearanceInventoryRate: number | null;
    agedOver90: number;
    agedOver90Rate: number | null;
  }>;
  operators: Array<{
    rank: number;
    operator: string;
    shopSites: Array<{ shop: string; site: string; country: string }>;
    total: number;
    grades: Record<string, number>;
    highGrade: number;
    highGradeRate: number | null;
    sales30: number;
    weeklyTotal: number;
    weeklyCompleted: number;
    weeklyOverdue: number;
    weeklyRate: number | null;
    clearanceProducts: number;
    clearanceSkuRate: number | null;
    inventory: number;
    clearanceInventory: number;
    clearanceInventoryRate: number | null;
    agedOver90: number;
    agedOver90Rate: number | null;
    strengths: Array<{
      category: string;
      products: number;
      highGrade: number;
      sales30: number;
    }>;
    topProducts: ProductOpsTopProduct[];
  }>;
  categoryLeaders: Array<{
    operator: string;
    category: string;
    products: number;
    highGrade: number;
    sales30: number;
  }>;
  sites: Array<{
    site: string;
    country: string;
    total: number;
    highGrade: number;
    highGradeRate: number | null;
    sales30: number;
    rankedProducts: number;
    topProducts: ProductOpsTopProduct[];
  }>;
}

export interface ProductOpsWorkflowResponse {
  asOf: string | null;
  stateCounts: {
    pending: number;
    review: number;
    tracking: number;
    blocked: number;
    quiet: number;
    all: number;
  };
  pendingBreakdown: {
    promotion: number;
    stopLoss: number;
    supply: number;
    other: number;
  };
  weeklyFocus: {
    weekStart: string | null;
    total: number;
    completed: number;
    remaining: number;
    reopened: number;
    completionRate: number | null;
    groups: Array<{
      team: string;
      total: number;
      completed: number;
      remaining: number;
      reopened: number;
      completionRate: number | null;
      operators: string[];
      items: Array<{
        sid: string;
        asin: string;
        sellerSku: string;
        localSku: string;
        name: string;
        shop: string;
        operator: string;
        team: string;
        kind: string;
        action: string;
        dueOn: string | null;
        completedOn: string | null;
        processed: boolean;
        currentPending: boolean;
        status: "remaining" | "completed" | "reopened" | "other";
      }>;
    }>;
  };
}

export function fetchProductOpsBi(params: {
  operator?: string;
  team?: string;
  site?: string;
}) {
  return http.request<ProductOpsBiResponse>(
    "get",
    "/api/product-ops-bi/overview",
    { params }
  );
}

export function fetchProductOpsWorkflow(params: {
  operator?: string;
  team?: string;
}) {
  return http.request<ProductOpsWorkflowResponse>(
    "get",
    "/api/product-ops-bi/workflow",
    // 全范围状态计算可能超过通用的 10 秒，不改变其他接口的超时。
    { params, timeout: 60000 }
  );
}

export function fetchOperatorFirstSaleDates() {
  return http.request<Record<string, string>>(
    "get",
    "/api/operator-first-sale-date",
    { params: { group_type: "ph" } }
  );
}
