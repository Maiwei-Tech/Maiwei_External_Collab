export type ExecutionView =
  | "all"
  | "execution_purchase"
  | "execution_dispatch"
  | "air_dispatch"
  | "kahang_dispatch"
  | "sea_dispatch"
  | "purchase"
  | "dispatch"
  | "purchase_arrival"
  | "plan_pending"
  | "gap"
  | "signed"
  | "followup"
  | "consolidation"
  | "verify";
export type ProcurementStatus =
  | "no_new_purchase"
  | "wait_consolidation"
  | "verify_supply_before_purchase"
  | "review_purchase"
  | "price_observation"
  | "price_review_due"
  | "price_evidence_missing"
  | "recommendation_unknown";
export interface ExecutionChannels {
  air: number | null;
  kahang: number | null;
  sea: number | null;
  total: number | null;
}
export interface ProcurementCalculationEvidence {
  version: "snapshot-procurement-basis-v1";
  status: "available" | "partial" | "unavailable";
  source: {
    snapshotId: number | null;
    snapshotDate: string | null;
    generatedAt: string | null;
    table: string;
    mode: "saved_snapshot";
    ruleVersion: string | null;
  };
  quantityUnit: "parent_sets" | "pieces";
  dailySales: number | null;
  rateWindow: string | null;
  rateBasis: {
    windowDays: number | null;
    windowUnits: number | null;
    factor: number | null;
    note: string;
  };
  targetDays: number | null;
  targetAnchor: string | null;
  grossDemandQty: number | null;
  deductions: Array<{
    key: string;
    label: string;
    quantity: number | null;
    note?: string;
  }>;
  totalDeductionQty: number | null;
  rawPurchaseQty: number | null;
  rounding: {
    version: string | null;
    rawTotal: number | null;
    roundedTotal: number | null;
    extraQty: number | null;
    step: number | null;
    minimum: number | null;
  } | null;
  formalChannels: ExecutionChannels;
  rawChannels: ExecutionChannels | null;
  channelExplanation: string | null;
  checks: {
    quantityChain: boolean | null;
    rounding: boolean | null;
    channels: boolean | null;
  };
  note: string;
  issues: string[];
}
export interface DispatchAllocation {
  version: "signed-ready-v1";
  status: "review_dispatch" | "no_dispatch" | "observation_hold";
  readyQty: number;
  availableLocal: number;
  availableSigned: number;
  heldQty: number;
  channels: ExecutionChannels;
  sources: Record<"air" | "kahang" | "sea", { local: number; signed: number }>;
  unsignedChannels: ExecutionChannels;
  input: {
    mode: "fresh_demand" | "legacy_route_reclassification" | "first-replenishment-arrival-30-v2" | "stable-arrival-85-v1";
    enabled?: boolean;
    targetAnchor?: string;
    targetDays?: number;
    targetDate?: string;
  };
  targetDays: number | null;
  targetAnchor: string;
  targetDate?: string;
  realtimeVerified: false;
  writesBusinessOrder: false;
  timing?: {
    mode: string;
    earliestSupplyEta: string | null;
    gapDays: number | null;
    gapQty: number | null;
    bridgeStatus: string;
    includesNewPurchase?: boolean;
  };
}
export interface RestockExecutionAdvice {
  version: "restock-execution-v1";
  mode: "execution_read_model";
  formalQuantitiesChanged: false;
  identity: {
    snapshotId: number | null;
    snapshotDate: string;
    shop: string;
    asin: string;
    sellerSku: string;
    localSku: string;
  };
  source: {
    table: string;
    scope: "puhuo" | "jingpu";
    generatedAt: string | null;
    realtimeVerified: false;
    adapter?: string;
  };
  adviceValidity?: {
    hold: boolean;
    status: string;
    label: string;
    reasons: string[];
    reviewOn: string | null;
    earlyReview?: boolean;
    postChange?: {
      completeDays?: number;
      units?: number;
      orders?: number;
      profit?: number | null;
    };
  };
  inventory: {
    immediateSellable: number | null;
    reserved: number | null;
    immediateCoverageDays: number | null;
    depletionWithoutNewSupply: string | null;
    historicalCoverageDays?: number | null;
    historicalDepletionDate?: string | null;
    coverageBasis?: string;
    freeLocal: number | null;
    readyToDispatch?: number | null;
    signedReady?: number | null;
  };
  procurement: {
    calculationEvidence?: ProcurementCalculationEvidence | null;
    status: ProcurementStatus;
    formalChannels: ExecutionChannels;
    moq: number;
    moqSource: string;
    targetDays: number | null;
    targetAnchor: string;
    netEligible: boolean | null;
    latestOrderDateWithoutNewSupply: string | null;
    leadDays: number | null;
    timingSource: string;
  };
  shipping: {
    status: string;
    localChannels: ExecutionChannels;
    pendingPurchaseChannels: ExecutionChannels;
    pendingPlanChannels: ExecutionChannels;
    pendingRoutingIsDispatchable: false;
    allocationVersion?: string | null;
    allocation?: DispatchAllocation | null;
    executionSummary?: string;
    dispatchAllocationStatus?: "available" | "not_generated" | "invalid" | "observation_hold";
  };
  demandSignal: {
    accelerating: boolean;
    buyerStructureVerified: false;
    automaticMultiplierApplied: false;
    reason: string;
  };
  forecast: {
    mode: string;
    horizonDays?: number;
    firstGapDate: string | null;
    completeSupplyTimeline: false;
    reason: string;
  };
  actions: Array<{
    kind: string;
    qty: number | null;
    ownerRole: string;
    reason: string;
    reviewOn?: string | null;
    earlyReview?: boolean;
    escalateReview?: boolean;
  }>;
  issues: Array<{ code: string; message: string }>;
}
