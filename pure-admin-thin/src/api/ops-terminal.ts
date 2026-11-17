import { http } from "@/utils/http";
import type {
  OfferLaunchInfo,
  RestockDetail,
  ShippingReceiptEvidence
} from "@/api/restock-board";

export type OpsQueueState =
  | "pending"
  | "review"
  | "tracking"
  | "blocked"
  | "all";
export type OpsItemState = Exclude<OpsQueueState, "all"> | "quiet";
export type OpsWorkspace = "business" | "ads" | "restock" | "listing";
export type OpsDiagnosisAction =
  | "强制清仓"
  | "止损清仓"
  | "优化广告"
  | "观察"
  | "加码";

export interface OpsTerminalSummary {
  skuCount: number;
  needProcessSku: number;
  stockoutRiskSku: number | null;
  suggestedTotalQty: number | null;
  suggestedAirQty: number;
  suggestedKahangQty: number;
  suggestedSeaQty: number;
  monthProfitImpact: number | null;
}

export interface SubmittedShippingPlans {
  status: "available" | "unknown";
  quantity: number | null;
  scope: "shop_local_sku";
  checkedAt: string;
  note: string;
  records: Array<{
    id: number; serial: string; quantity: number; plannedQuantity: number;
    actualQuantity: number | null; status: "PENDING" | "APPROVED";
    statusLabel: string; date: string; channel: string;
  }>;
}

export interface OpsProductRow {
  restockDaysSetting?: RestockDaysSetting;
  submittedShippingPlans?: SubmittedShippingPlans;
  currentShippingWarehouseQuantity?: number | null;
  currentShippingWarehouseStatus?: "available" | "unavailable" | "unknown";
  currentShippingStockReason?: string | null;
  currentShippingStockCheckedAt?: string | null;
  currentShippingStockQuantity?: number | null;
  currentShippingStockStatus?: "available" | "unavailable" | "unknown";
  currentShippingSignedQuantity?: number | null;
  currentShippingPendingQuantity?: number | null;
  currentShippingReservedQuantity?: number | null;
  executionAdvice?: import("./restock-execution").RestockExecutionAdvice | null;
  executionAdviceStatus?: "available" | "not_generated" | "unsupported_version" | "identity_mismatch" | "invalid";
  executionAdviceNote?: string;
  executionProblem?: {
    code: string;
    title: string;
    owner: string;
    description: string;
    action: string;
    evidence: string;
  };
  executionStop?: {
    label: string;
    note: string;
    recordId: number;
    recordedAt: string;
    action: string;
    source: "restock_stage_action_log" | "ops_action_log";
  };
  restockRemark?: {
    choice: "yes" | "no";
    label: string;
    reason: string;
    createdBy: string;
    createdAt: string;
    id: number;
    source: "restock_stage_action_log" | "ops_action_log";
  };
  rawSuggestTotal?: number | null;
  recommendationPending?: boolean;
  canFeedback?: boolean;
  feedbackCount?: number;
  feedbackHistory?: Array<{
    id: number;
    note: string;
    evidenceText?: string;
    createdBy: string;
    createdAt: string;
  }>;
  gradeSource?: string;
  salesSource?: string;
  listingSyncedAt?: string;
  listingStatus?: string | null;
  listingStatusLabel?: "停售" | "在售" | "状态待核";
  observationCategory?: string;
  observationReason?: string;
  observationEvidence?: {
    available: boolean;
    date: string;
    note: string;
    fileName?: string;
  };
  formalRestock?: Record<string, number | string | null>;
  inventoryEvidence?: {
    available: boolean;
    shared: boolean;
    note: string;
    fetchedAt?: string;
  };
  operatorSharedBuying?: number | null;
  operatorSharedLocal?: number | null;
  localOwnershipNote?: string;
  purchaseOwnershipNote?: string;
  weeklyPriority?: { kind?: string; action?: string; basis?: string } | null;
  id: number;
  gradeSnapshotId?: number;
  sid: string;
  source?: string;
  canSave?: boolean;
  blockingReason?: "identity_missing" | "identity_conflict" | "recommendation_missing" | "inactive_offer" | null;
  missingIdentityFields?: string[];
  snapshotDate?: string;
  generatedAt?: string | null;
  opsUpdatedAt?: string | null;
  feedbackVersion?: string;
  shop: string;
  /** 经营汇总入口；实际业务操作继续使用 sid / shop。 */
  displayShop?: string;
  panEu?: boolean;
  panEuMembers?: Array<{
    sid: string;
    shop: string;
    asin: string;
    sellerSku: string;
    localSku: string;
  }>;
  panEuSalesComplete?: boolean;
  operator: string;
  team?: string;
  asin: string;
  sku: string;
  localSku: string;
  imageUrl: string;
  largeImageUrl?: string;
  grade: string;
  listingTime?: string;
  shelfTime?: string;
  listingDays?: number;
  seasonalFlag?: string;
  name: string;
  englishName?: string;
  category?: string;
  price?: number;
  currency?: string;
  sales90Note?: string;
  s7?: number;
  s14?: number;
  s30: number;
  s90?: number;
  rate: number;
  rateSource?: string;
  rateWindow?: string;
  fba: number;
  reserved?: number;
  local: number | null;
  buying: number | null;
  airTransit: number;
  seaTransit: number;
  stockDays: number | null;
  stockAirDays?: number | null;
  totalDays?: number | null;
  method?: string;
  suggestAir?: number;
  suggestKahang?: number;
  suggestSea?: number;
  suggestTotal?: number;
  inputSuggestAir: number;
  inputSuggestKahang: number;
  inputSuggestSea: number;
  inputSuggestTotal: number;
  localAir?: number;
  localKahang?: number;
  localSea?: number;
  buyAir?: number;
  buyKahang?: number;
  buySea?: number;
  planShipDateText?: string;
  planEtaDateText?: string;
  inboundAirShipDate?: string;
  inboundAirEtaDate?: string;
  inboundSeaShipDate?: string;
  inboundSeaEtaDate?: string;
  planAirQty?: number | null;
  planSeaQty?: number | null;
  purchasePlanQty?: number;
  operatorAdvice?: string;
  postSuggestionDays?: number | null;
  profitCny?: number | null;
  monthProfit?: number | null;
  marginSource?: string;
  profitEvidence?: {
    available?: boolean;
    note?: string;
    unitProfitCny?: number | null;
    profitCny?: number | null;
    revenueCny?: number | null;
    margin?: number | null;
    identityScope?: "shop_asin";
    periodStart?: string | null;
    periodEnd?: string | null;
  };
  cartonWeight?: number;
  airSaving?: number | null;
  seaSaving?: number | null;
  trend?: string;
  tier?: string;
  risk?: string;
  adOn?: boolean;
  planSn?: string;
  planQty?: number;
  planTime?: string;
  planCreator?: string;
  planStatus?: string;
  planEvidenceScope?: "local_sku";
  planOfferAttribution?: boolean;
  shipQty?: number;
  shipDate?: string;
  shipStore?: string;
  shipChannel?: string;
  shipInitiator?: string;
  shipSerial?: string;
  shipArrived?: boolean;
  shipEvidenceScope?: "shop_local_sku";
  shipOfferAttribution?: boolean;
  /** 后端统一发货进度；历史缺号单可能按运营兼容规则标记，不等于 Amazon 回传。 */
  shipStage?:
    | "received_inferred"
    | "received_legacy"
    | "transit"
    | "arrival_due"
    | "receipt_missing"
    | "destocked"
    | "planned"
    | "unknown";
  shipStageLabel?: string;
  /** 按审批/登记日期及渠道时效推算的到达日期，不是签收日期。 */
  shipEta?: string;
  shipStages?: OpsShipStage[];
  /** 亚马逊入库四态(领星 fba_v2)。undefined = 未同步到,不是 0。 */
  fbaInboundWorking?: number;
  fbaInboundShipped?: number;
  fbaInboundReceiving?: number;
  /** 该店铺近180天「入库中」连续段的平均天数(推断);样本<5段时后端不下发。 */
  fbaInboundAvgReceivingDays?: number;
  fbaInboundReceivingSamples?: number;
  /** 父 ASIN(仅真变体)。队列按它把同款变体排在一起。 */
  variantParent?: string;
  /** 产品诊断最新日快照的系统经营动作；缺失表示未进入诊断范围。 */
  diagnosisAction?: OpsDiagnosisAction | null;
}

/** 店铺 + 本地 SKU 级发货进度；批准单可由详情覆盖为 Amazon 货件实况。 */
export interface OpsShipStage {
  stage:
    | "received_inferred"
    | "received_legacy"
    | "transit"
    | "arrival_due"
    | "destocked"
    | "planned"
    | "unknown"
    | "amazon-working"
    | "amazon-shipped"
    | "amazon-receiving"
    | "amazon-closed"
    | "amazon-canceled"
    | "amazon-error"
    | "amazon-mixed";
  label: string;
  qty: number;
  date: string;
  serial: string;
  channel: string;
  mode: string;
  store: string;
  initiator: string;
  /** 审批/登记日期加渠道时效，仅供预计到达参考。 */
  eta: string;
  kind: "air" | "slow_truck" | "slow_sea";
  receipt?: ShippingReceiptEvidence | null;
  overdueDays?: number;
  fbaCode?: string;
  amazonStatus?: string | null;
  checkedAt?: string;
}

export interface OpsActionLog {
  id: number;
  restockId: number;
  gradeSnapshotId?: number;
  snapshotDate: string;
  shop: string;
  operator: string;
  asin: string;
  sellerSku: string;
  localSku: string;
  grade: string;
  action: string;
  nextDate?: string;
  note?: string;
  adviceText?: string;
  evidenceSnapshot?: {
    available: boolean;
    snapshotDate: string;
    grade: string;
    price: number | null;
    sales30: number | null;
    fba: number | null;
    reserved: number | null;
    stockDays: number | null;
    suggestedTotal: number | null;
    monthProfit: number | null;
    unitProfit: number | null;
  };
  createdBy?: string;
  createdAt: string;
}

export interface OpsQueueItem extends OpsProductRow {
  queueState: OpsItemState;
  latestActionLog: OpsActionLog | null;
  reviewDate: string | null;
}

export interface OpsQueueStateCounts {
  pending: number;
  review: number;
  tracking: number;
  blocked: number;
  quiet: number;
  all: number;
}

export interface OpsSearchSummary {
  terms: string[];
  inputCount: number;
  matchedCount: number;
  unmatchedTerms: string[];
  resultCount: number;
}

export interface OpsQueuePayload {
  searchSummary?: OpsSearchSummary | null;
  /** Database snapshot evidence in the authorized query scope; not Excel output status. */
  snapshotSources?: Record<"puhuo" | "jingpu", {
    snapshotDate: string | null;
    generatedAt: string | null;
    matchedCount: number;
    candidateCount?: number;
  }>;
  statePages?: Partial<
    Record<
      OpsQueueState,
      { items: OpsQueueItem[]; pagination: OpsQueuePayload["pagination"]; searchSummary?: OpsSearchSummary | null }
    >
  >;
  snapshotDate: string | null;
  gradeSnapshotDate: string | null;
  generatedAt: string | null;
  items: OpsQueueItem[];
  stateCounts: OpsQueueStateCounts;
  pendingBreakdown?: {
    promotion: number;
    stopLoss: number;
    supply: number;
    other: number;
  };
  diagnosisSnapshotDate?: string | null;
  /** 与产品诊断同口径(source=diagnosis);用了等级 / 关键词 / 标签筛选时退回经营队列口径(source=queue) */
  diagnosisCounts: Record<OpsDiagnosisAction, number>;
  /** 其中在经营队列里、点动作能列出来的数量 */
  diagnosisQueueCounts?: Record<OpsDiagnosisAction, number>;
  diagnosisCountsSource?: "diagnosis" | "queue";
  pagination: {
    page: number;
    size: number;
    total: number;
    totalPages: number;
    hasPrevious: boolean;
    hasNext: boolean;
  };
  summary: OpsTerminalSummary;
  filterOptions: {
    shops: string[];
    operators: string[];
    teams: string[];
    dates: string[];
    relations?: Array<{
      shop: string;
      operator: string;
      team: string;
      memberShops?: string[];
    }>;
    noDataShops?: string[];
  };
  resultMeta: {
    mode: "server_paged";
    countsExact: boolean;
    sourceComplete: boolean;
    sortVersion: string;
    asOfDate: string;
    compact: boolean;
    restockCandidates: number;
    gradeCandidates: number;
  };
}

export type ShippingLaunchStatus =
  | "all"
  | "launched"
  | "pending"
  | "unresolved";

export interface ShippingLaunchItem {
  sid: string;
  shop: string;
  displayShop?: string;
  operator: string;
  team: string;
  localSku: string;
  asin: string;
  sellerSku: string;
  name: string;
  imageUrl: string;
  shipmentCount: number;
  approvedShipmentCount: number;
  shippedQty: number;
  latestShipDate: string | null;
  latestApprovedAt: string | null;
  firstAvailableAt: string | null;
  launchStatus: Exclude<ShippingLaunchStatus, "all">;
  identityNote: string;
}

export interface ShippingLaunchPayload {
  asOf: string;
  summary: {
    shipmentProducts: number;
    launchedProducts: number;
    pendingLaunchProducts: number;
    unresolvedProducts: number;
  };
  items: ShippingLaunchItem[];
  pagination: {
    page: number;
    size: number;
    total: number;
    totalPages: number;
  };
}

export interface OpsTerminalPayload {
  snapshotDate: string | null;
  gradeSnapshotDate: string | null;
  generatedAt: string | null;
  rows: OpsProductRow[];
  gradeRows: OpsProductRow[];
  actionLogs: OpsActionLog[];
  latestActionLogs?: OpsActionLog[];
  gradeChangeLogs: Array<Record<string, unknown>>;
  resultMeta?: {
    limit: number;
    restockTotal: number;
    gradeTotal: number;
    restockReturned: number;
    gradeReturned: number;
    truncated: boolean;
    compact?: boolean;
  };
  summary: OpsTerminalSummary;
  filterOptions: {
    shops: string[];
    operators: string[];
    teams?: string[];
    dates: string[];
  };
}

export interface SaveOpsDecisionBody {
  feedbackVersion?: string;
  opsSuggestedAirQty: number;
  opsSuggestedKahangQty: number;
  opsSuggestedSeaQty: number;
  opsActualAdvice: string;
  stageAction: string;
  stageNextDate: string;
  stageNote: string;
  stageEvidenceText: string;
}

export interface SaveOpsDecisionResponse {
  row: OpsProductRow | null;
  actionLog: OpsActionLog | null;
}

const LONG_TIMEOUT = 60_000;

export const fetchOpsTerminal = (params: {
  shop?: string;
  operator?: string;
  grade?: string;
  suggest?: "all" | "yes" | "no";
  search?: string;
  action_asin?: string;
  action_local_sku?: string;
  limit?: number;
  compact?: boolean;
  include_history?: boolean;
  include_grade_changes?: boolean;
}) =>
  http.request<OpsTerminalPayload>("get", "/api/restock-suggestions", {
    params,
    timeout: LONG_TIMEOUT
  } as any);

export const fetchOpsTerminalQueue = (
  params: {
    tag?: string;
    shop?: string;
    operator?: string;
    team?: string;
    grade?: string;
    search?: string;
    diagnosis_action?: OpsDiagnosisAction | "all";
    restock_suggestion?: "all" | "yes" | "no" | "purchase" | "shipping_stock";
    execution_view?: import("./restock-execution").ExecutionView;
    state: OpsQueueState;
    page: number;
    size: number;
    compact?: boolean;
    include_state_pages?: boolean;
  },
  signal?: AbortSignal
) =>
  http.request<OpsQueuePayload>(
    "get",
    "/api/restock-suggestions/queue",
    {
      params,
      timeout: LONG_TIMEOUT
    } as any,
    { signal } as any
  );

export const fetchShippingLaunchProgress = (
  params: {
    shop?: string;
    operator?: string;
    team?: string;
    search?: string;
    status?: ShippingLaunchStatus;
    page?: number;
    size?: number;
  },
  signal?: AbortSignal
) =>
  http.request<ShippingLaunchPayload>(
    "get",
    "/api/restock-suggestions/shipping-launch",
    { params, timeout: LONG_TIMEOUT } as any,
    { signal } as any
  );

export let opsDecisionRevision = 0;
export interface RestockDaysSetting {
  status: "available" | "unavailable";
  days: number | null;
  revision: number | null;
  previousDays?: number | null;
  createdBy?: string;
  createdAt?: string;
}
export interface RestockDaysResult {
  setting: RestockDaysSetting;
  history: RestockDaysSetting[];
}
export const restockDaysIdentity = (row: OpsProductRow) => ({
  sid: String(row.sid), asin: row.asin, sellerSku: row.sku, localSku: row.localSku
});
export const readRestockDays = (row: OpsProductRow, signal?: AbortSignal) =>
  http.request<RestockDaysResult>("get", "/api/restock-board/restock-days",
    { params: restockDaysIdentity(row), timeout: LONG_TIMEOUT } as any, { signal } as any);
export const saveRestockDays = async (row: OpsProductRow, days: number | null, revision: number) => {
  const result = await http.request<RestockDaysResult>("patch", "/api/restock-board/restock-days", {
    data: { ...restockDaysIdentity(row), days, revision }, timeout: LONG_TIMEOUT
  } as any);
  opsDecisionRevision++;
  return result;
};
export const savePrecisionFeedback = async (
  row: OpsProductRow,
  note: string,
  evidenceText = ""
) => {
  const result = await http.request(
    "post",
    "/api/restock-board/precision-feedback",
    {
      data: {
        sid: row.sid,
        asin: row.asin,
        sellerSku: row.sku,
        note,
        evidenceText
      }
    }
  );
  opsDecisionRevision++;
  return result;
};
export const fetchMyTagNames = () =>
  http.request<{ tags: string[] }>("get", "/api/restock-board/personal-tags");

export const fetchMyOfferTags = (
  asin: string,
  sid: string,
  sellerSku: string
) =>
  http.request<{ tags: string[] }>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(asin)}/personal-tags`,
    {
      params: { sid, seller_sku: sellerSku }
    }
  );

export const saveMyOfferTags = async (
  asin: string,
  sid: string,
  sellerSku: string,
  tags: string[]
) => {
  const result = await http.request<{ tags: string[] }>(
    "put",
    `/api/restock-board/detail/${encodeURIComponent(asin)}/personal-tags`,
    {
      params: { sid, seller_sku: sellerSku },
      data: { tags }
    }
  );
  opsDecisionRevision++;
  return result;
};
export const saveOpsDecision = async (
  rowId: number,
  body: SaveOpsDecisionBody
) => {
  const response = await http.request<SaveOpsDecisionResponse>(
    "patch",
    `/api/restock-suggestions/${rowId}`,
    { data: body, timeout: LONG_TIMEOUT } as any
  );
  opsDecisionRevision++;
  return response;
};

export interface OfferChangeEvent {
  id?: string;
  date: string;
  kind:
    | "price"
    | "price_inferred"
    | "copy"
    | "lifecycle"
    | "operation"
    | "judgment";
  title: string;
  before: string;
  after: string;
  actor: string;
  note: string;
  sourceLabel?: string;
  scope?: "offer" | "local_sku";
  statusLabel?: string;
  verifiedAt?: string;
  recordedAt?: string;
  reviewDate?: string;
  evidence?: string;
  aiDecision?: string;
  decisionSource?: string;
  decisionReason?: string;
  snapshotData?: string;
  dataBasis?: string;
  dataComparison?: string;
  fields?: { label: string; before: string; after: string }[];
}

export interface ChangesPayload {
  asin: string;
  available: boolean;
  events: OfferChangeEvent[];
  adChangeNote: string;
  officialAdHistory?: {
    checkedAt: string;
    note: string;
    sources: {
      key: string;
      label: string;
      timeLabel: string;
      status: "available" | "partial" | "unavailable" | "unmatched";
      note: string;
      events: {
        id: string;
        date: string;
        campaignId: string;
        adGroupId: string;
        scopeLabel: string;
        actor: string;
        fields: { label: string; before: string; after: string }[];
      }[];
    }[];
  };
  adChanges?: {
    status: "available" | "unavailable";
    partial: boolean;
    note: string;
    events: {
      id: string;
      date: string;
      recordedAt: string;
      title: string;
      action: string;
      before: string;
      after: string;
      note: string;
      campaignId: string;
      campaignName: string;
      adGroupId: string;
      targetId: string;
      entityLevel: string;
      scopeLabel: string;
      statusLabel: string;
      actor: string;
      sourceLabel: string;
    }[];
  };
}

export const fetchOfferChanges = (identity: {
  asin: string;
  sid: string;
  sellerSku: string;
  localSku?: string;
  verifyLive?: boolean;
}) =>
  http.request<ChangesPayload>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(identity.asin)}/changes`,
    {
      params: {
        sid: identity.sid,
        seller_sku: identity.sellerSku,
        local_sku: identity.localSku || "",
        verify_live: identity.verifyLive === true
      },
      timeout: identity.verifyLive ? 120_000 : LONG_TIMEOUT
    } as any
  );

export interface ListingCopyContent {
  title: string;
  itemHighlights: string[];
  bullets: string[];
  description: string;
  searchTerms: string;
  translationCn?: {
    status: "translated" | "unavailable";
    title: string;
    itemHighlights: string[];
    bullets: string[];
    description: string;
    note: string;
  };
}

export interface ListingInfoPayload {
  asin: string;
  launch?: OfferLaunchInfo;
  online: {
    title: string;
    price: string;
    currency: string;
    reviewNum: string;
    lastStar: string;
    category?: string;
    categoryRank?: string;
    smallCategory?: { name: string; rank: number | null };
    syncedNote: string;
    syncedAt?: string;
  } | null;
  workspaceCopy:
    | (ListingCopyContent & {
        versionNo: string;
        status: string;
        isCurrent: boolean;
        titlePreview: string;
        bulletCount: number;
        hasSearchTerms: boolean;
        searchTermsPreview: string;
        updatedBy: string;
        updatedAt: string;
      })
    | null;
  verifiedCopy?:
    | (ListingCopyContent & {
        actionId: string;
        executedAt: string;
        verifiedAt: string;
        actor: string;
        sourceNote: string;
      })
    | null;
  liveCopy?:
    | (ListingCopyContent & {
        checkedAt: string;
        sourceNote: string;
      })
    | null;
  liveCopyStatus?:
    | "not_checked"
    | "verified"
    | "empty"
    | "mismatch"
    | "not_found"
    | "unavailable";
  liveCopyNote?: string;
  reviewInsights?: {
    status:
      | "not_checked"
      | "available"
      | "no_data"
      | "forbidden"
      | "unsupported"
      | "unavailable";
    detail: string;
    source: string;
    dateRange?: { startDate?: string; endDate?: string } | null;
    positiveTopics: ReviewInsightTopic[];
    negativeTopics: ReviewInsightTopic[];
  };
  publicReviews?: {
    status:
      | "not_checked"
      | "available"
      | "no_data"
      | "unsupported"
      | "unavailable";
    detail: string;
    source: string;
    reviews: PublicAmazonReview[];
  };
  copyNotice?: string;
  images: {
    total: number;
    mainCount?: number;
    artworkCount?: number;
    primaryReady: boolean;
    items?: {
      id: string;
      url: string;
      imageType: string;
      isPrimary: boolean;
    }[];
  };
  localSku: string;
  spApiNote: string;
}

export interface ReviewInsightTopic {
  topic: string;
  mentions?: number | null;
  occurrencePercentage?: number | null;
  starRatingImpact?: number | null;
  snippets: string[];
}

export interface PublicAmazonReview {
  id: string;
  rating?: number | null;
  title: string;
  dateText: string;
  verifiedPurchase: boolean;
  body: string;
  translationCn?: {
    status: "translated" | "unavailable";
    title: string;
    body: string;
    note: string;
  };
}

export const fetchListingInfo = (identity: {
  asin: string;
  sid: string;
  sellerSku: string;
  localSku?: string;
  verifyLive?: boolean;
  refreshReviews?: boolean;
  translateCn?: boolean;
}) =>
  http.request<ListingInfoPayload>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(identity.asin)}/listing-info`,
    {
      params: {
        sid: identity.sid,
        seller_sku: identity.sellerSku,
        local_sku: identity.localSku || "",
        verify_live: Boolean(identity.verifyLive && !identity.refreshReviews),
        translate_cn: Boolean(identity.translateCn || identity.refreshReviews),
        refresh_reviews: identity.refreshReviews || false
      },
      timeout: LONG_TIMEOUT
    } as any
  );

export interface AiDiagnosisStatus {
  status: "idle" | "running" | "done" | "error";
  result?: string | null;
  model?: string;
  error?: string | null;
  generatedAt?: string;
  createdBy?: string;
}

export const startAiDiagnosis = (body: {
  sid: string;
  asin: string;
  sellerSku: string;
  refresh?: boolean;
}) =>
  http.request<AiDiagnosisStatus>("post", "/api/ops-ai/diagnose", {
    data: body,
    timeout: 30_000
  } as any);

export const fetchAiDiagnosis = (params: {
  sid: string;
  asin: string;
  sellerSku: string;
}) =>
  http.request<AiDiagnosisStatus>("get", "/api/ops-ai/diagnose", {
    params
  } as any);

export const fetchOpsQueueFacts = (row: OpsProductRow, signal?: AbortSignal) =>
  http.request<Partial<OpsProductRow>>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(row.asin)}/queue-facts`,
    {
      params: { sid: row.sid, seller_sku: row.sku },
      signal,
      timeout: LONG_TIMEOUT
    } as any
  );

export const fetchOpsProductDetail = (identity: {
  asin: string;
  sid: string;
  sellerSku: string;
}) =>
  http.request<RestockDetail>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(identity.asin)}`,
    {
      params: {
        sid: identity.sid,
        seller_sku: identity.sellerSku
      },
      timeout: LONG_TIMEOUT
    } as any
  );

/** 单 offer 逐日销量 + 逐日 FBA 快照。units 缺日 = 0 单;fba 缺日 = null(未知,非 0)。 */
export interface DailySalesPoint {
  date: string;
  units: number;
  fba: number | null;
}

export interface DailySalesPayload {
  asin: string;
  sid: string;
  sellerSku: string;
  days: number;
  series: DailySalesPoint[];
  /** 去年同期(按 52 周平移保持星期对齐)。null = 该 offer 当时不存在,不是 0 销量。 */
  lastYear: { date: string; units: number }[] | null;
  lastYearShiftDays: number;
}

/** 单 offer 商品广告：日报业绩 + 活动快照 + 运营主动触发的外部在线核验。 */
export interface AdDailyPoint {
  date: string;
  impressions: number;
  clicks: number;
  cost: number;
  sales: number;
  orders: number;
  units: number;
  cpc: number;
  cpa: number | null;
  acos: number;
}

export interface AdWindow {
  days: number;
  activeDays: number;
  impressions: number;
  clicks: number;
  orders: number;
  units: number;
  cost: number;
  sales: number;
  /** 期间口径(总花费÷总销售额),无销售额时为 null,不返回 0 */
  acos: number | null;
  cpc: number | null;
  /** 每次广告订单成本(总花费÷订单数),无订单时为 null */
  cpa: number | null;
}

export type AdSourceStatus =
  | "matched"
  | "no_match"
  | "not_checked"
  | "not_applicable"
  | "partial"
  | "verified"
  | "mismatch"
  | "not_found"
  | "unavailable";

export interface AdSourceEvidence {
  key: string;
  label: string;
  status: AdSourceStatus;
  asOf?: string | null;
  dataCutoff?: string | null;
  syncedAt?: string | null;
  detail: string;
}

export interface AdCampaignEvidence {
  campaignId: string;
  name: string;
  state: string;
  stateLevel: "campaign" | "advertised_product";
  adState?: string;
  adGroupState?: string;
  dailyBudget: number | null;
  stateSource: "sp_report" | "amazon_ads_api" | "lingxing_api";
  stateAt?: string | null;
  verifiedAt?: string | null;
  reportPeriod?: string;
  previousState?: string | null;
  stateConflict?: boolean;
}

export interface AdPayload {
  asin: string;
  sid: string;
  sellerSku: string;
  shopName: string;
  currency?: string;
  days: number;
  series: AdDailyPoint[];
  windows: { d7?: AdWindow; d30?: AdWindow };
  /** 兼容旧调用：只表示 sp_report_daily 有可归属业绩，不代表其它来源都为空。 */
  available: boolean;
  metricsAvailable: boolean;
  evidenceAvailable: boolean;
  dataStatus: "metrics" | "campaigns_only" | "no_match" | "unavailable";
  campaigns: AdCampaignEvidence[];
  sources: AdSourceEvidence[];
  liveVerificationRequested: boolean;
  offerAttribution?: boolean;
  source?: string;
  note?: string;
}

export const fetchOfferAds = (
  identity: { asin: string; sid: string; sellerSku: string },
  days = 90,
  verifyLive = false
) =>
  http.request<AdPayload>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(identity.asin)}/ads`,
    {
      params: {
        sid: identity.sid,
        seller_sku: identity.sellerSku,
        days,
        verify_live: verifyLive
      },
      timeout: LONG_TIMEOUT
    } as any
  );

/** Sorftime 反查流量词。available=false 表示该 ASIN 还没被轮询到,不是没有词。 */
export const submitOperatorMarketKeywords = (sid: string, keywords: string[]) =>
  http.request<{
    marketplace: string;
    keywords: { keyword: string; marketplace: string }[];
  }>("post", "/api/restock-board/operator-market-keywords", {
    data: { sid, keywords }
  });

export interface OfferKeyword {
  keyword: string;
  monthlySearchVolume: number | null;
  exposurePosition: string;
  organicPosition: string;
  organicExposureTime: string;
}

export interface KeywordPayload {
  asin: string;
  available: boolean;
  note?: string;
  source?: string;
  snapshotDate?: string;
  fetchedAt?: string;
  keywords?: OfferKeyword[];
}

export const fetchOfferKeywords = (identity: { asin: string; sid: string }) =>
  http.request<KeywordPayload>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(identity.asin)}/keywords`,
    { params: { sid: identity.sid }, timeout: LONG_TIMEOUT } as any
  );

/** 产品生命周期时间轴(复用 product_lifecycle 物化表,本地 SKU 级共享证据)。 */
export interface LifecycleNode {
  kind: string;
  label: string;
  at: string | null;
  confidence: number | null;
  confidenceLabel: string | null;
  refTable?: string | null;
  refId?: string | null;
}

export interface LifecyclePayload {
  localSku: string;
  launch?: OfferLaunchInfo;
  clearanceEvidence?: {
    status: "confirmed" | "candidate" | "none" | "unknown";
    scope: "offer" | "local_sku";
  };
  available: boolean;
  note?: string;
  productName?: string;
  developer?: string;
  supplierName?: string;
  stage?: string;
  stageLabel?: string;
  stageSince?: string | null;
  nodes?: LifecycleNode[];
  /** 算不出就是 null,不填 0;负数是数据信号不清洗 */
  durations?: Record<string, number | null>;
  restockRounds?: number | null;
  dataAsOf?: string | null;
}

export const fetchOfferLifecycle = (identity: {
  asin: string;
  sid: string;
  localSku: string;
  sellerSku: string;
}) =>
  http.request<LifecyclePayload>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(identity.asin)}/lifecycle`,
    {
      params: {
        sid: identity.sid,
        local_sku: identity.localSku,
        seller_sku: identity.sellerSku
      },
      timeout: LONG_TIMEOUT
    } as any
  );

export const fetchDailySales = (
  identity: { asin: string; sid: string; sellerSku: string },
  days = 90
) =>
  http.request<DailySalesPayload>(
    "get",
    `/api/restock-board/detail/${encodeURIComponent(identity.asin)}/daily-sales`,
    {
      params: {
        sid: identity.sid,
        seller_sku: identity.sellerSku,
        days
      },
      timeout: LONG_TIMEOUT
    } as any
  );
