import { http } from "@/utils/http";

export interface InvestmentAllocation {
  sid: string;
  sku: string;
  amount: string;
  basis: string;
}
export interface InvestmentEntry {
  id: string;
  sourceKind: string;
  source: {
    reference?: string;
    description?: string;
    status?: string;
    paymentStatus?: string;
    note?: string;
    fundingOnly?: boolean;
    parserIssue?: string | null;
  };
  amount: string | null;
  visibleAmount: string | null;
  currency: string | null;
  category: string;
  state: string;
  sourceChanged: boolean;
  period: string;
  occurredOn: string;
  dateBasis: string;
  shopHints: string[];
  skuHint: string;
  allocations: InvestmentAllocation[];
  linkedTo: string | null;
  paymentState: string;
  paymentReference: string;
  note: string;
  version: number;
  updatedAt: string;
  fetchedAt: string;
  audit?: {
    actorUid: number;
    event: string;
    at: string;
    before: Record<string, unknown>;
    after: Record<string, unknown>;
  }[];
}
export interface InvestmentProduct {
  sid: string;
  shop: string;
  sku: string;
  name?: string;
  image?: string;
  knownCny: number;
  categories: Record<string, number>;
  unknownFx: number;
}
export interface InvestmentReport {
  summary: {
    knownCny: number;
    unknownFx: number;
    unallocatedCny: number;
    counts: Record<string, number>;
  };
  categories: { key: string; label: string; knownCny: number }[];
  shops: {
    sid: string;
    name: string;
    knownCny: number;
    categories: Record<string, number>;
    unknownFx: number;
  }[];
  products: InvestmentProduct[];
  productTotal: number;
  entries: InvestmentEntry[];
  total: number;
  page: number;
  productPage: number;
  pageSize: number;
  canManage: boolean;
  availableShops: { sid: string; name: string; team: string }[];
  lastRefresh: {
    period: string;
    at: string;
    results: { kind: string; status: string; error?: string }[];
  } | null;
  basis: string;
}
export interface InvestmentDecision {
  expectedVersion: number;
  state: "pending" | "confirmed" | "funding" | "excluded" | "linked";
  category: "purchase" | "freight" | "advertising" | "store" | "unknown";
  currency: string;
  occurredOn: string;
  allocations: InvestmentAllocation[];
  linkedTo?: string | null;
  paymentState: "unverified" | "paid";
  paymentReference: string;
  independentExpenseConfirmed: boolean;
  note: string;
}
export const fetchInvestments = (params: Record<string, unknown>) =>
  http.request<InvestmentReport>("get", "/api/company-insights/investments", {
    params,
    timeout: 30000
  });
export const fetchInvestmentEntry = (id: string) =>
  http.request<InvestmentEntry>(
    "get",
    `/api/company-insights/investments/${encodeURIComponent(id)}`
  );
export const refreshInvestments = (params: Record<string, unknown>) =>
  http.request<{
    results: { kind: string; status: string; error?: string }[];
    message: string;
  }>("post", "/api/company-insights/investments/refresh", {
    params,
    timeout: 60000
  });
export const reviewInvestment = (id: string, data: InvestmentDecision) =>
  http.request<InvestmentEntry>(
    "post",
    `/api/company-insights/investments/${encodeURIComponent(id)}/review`,
    { data }
  );
export const createInvestment = (data: {
  requestKey: string;
  reference: string;
  amount: string;
  currency: string;
  occurredOn: string;
}) =>
  http.request<{ id: string; message: string }>(
    "post",
    "/api/company-insights/investments/manual",
    { data }
  );

export interface Forecast {
  available: boolean;
  reason?: string;
  methodLabel?: string;
  predictedUnits?: number;
  backtestWape?: number | null;
  intervalLabel?: string;
  note?: string;
  points: { day: string; units: number; lower: number; upper: number }[];
}
export interface TrendPoint {
  day: string;
  units: number | null;
  revenueCny?: number | null;
}
export interface Shop {
  sid: string;
  name: string;
  site: string;
  business: string;
  team: string;
  operator: string;
  status: string | null;
  offers: number;
  unbound?: number;
  products: number;
  units: number | null;
  revenueCny: number | null;
  profitCny: number | null;
  growth: number | null;
  observedDays: number;
  periodDays: number;
  latestSalesDay: string | null;
  history: TrendPoint[];
  forecast: Forecast;
  context: { season: string; hemisphere: string; note: string };
}
export interface Overview {
  asOf: string;
  scopeLabel: string;
  periodStart?: string;
  periodDays?: number;
  shops: Shop[];
  trend: TrendPoint[];
  trendCoverage?: { cohortShops: number; visibleShops: number };
  summary: Record<string, number | null>;
  warnings: string[];
  filters: { sites: string[]; teams: string[] };
  matrix?: {
    categories: string[];
    cells: Record<string, Record<string, number>>;
    metric: string;
    sources?: Record<string, string[]>;
  };
}
export interface MarketEvent {
  id: string;
  title: string;
  date: string;
  endDate?: string | null;
  kind: string;
  dateStatus: string;
  arrivalBy: string;
  dispatchBy: string;
  prepareBy: string;
  planningStatus: string;
  source: string;
}
export interface MarketCalendar {
  site: string;
  context: { season: string; hemisphere: string; note: string };
  events: MarketEvent[];
  notices: string[];
}
export interface Product {
  listing_id: string;
  asin: string;
  local_sku: string | null;
  seller_sku: string;
  name: string;
  category: string | null;
  image: string | null;
  inventory: number | null;
  units28: number | null;
  revenueCny: number | null;
  profitCny: number | null;
}
export interface Opportunity {
  sku: string;
  asin: string;
  name: string;
  event: string;
  eventDate: string;
  prepareBy: string;
  status: string;
  basis: string;
  risk: string;
}
export interface Portfolio {
  products: Product[];
  opportunities: Opportunity[];
  opportunityScope: string;
  total: number;
  calendar: MarketCalendar;
}

export function fetchCompanyOverview(params: Record<string, unknown>) {
  return http.request<Overview>("get", "/api/company-insights/overview", {
    params,
    timeout: 60000
  });
}
export function fetchShopPortfolio(
  sid: string,
  params: Record<string, unknown>
) {
  return http.request<Portfolio>(
    "get",
    `/api/company-insights/shops/${encodeURIComponent(sid)}/products`,
    {
      params,
      timeout: 45000
    }
  );
}
export function fetchMarketCalendar(params: Record<string, unknown>) {
  return http.request<MarketCalendar>("get", "/api/company-insights/calendar", {
    params
  });
}
export interface CrossShop {
  sku: string;
  offers: {
    shop: string;
    site: string;
    asin: string;
    seller_sku: string;
    status: number;
    cachedUnits30: number | null;
    updatedAt: string | null;
  }[];
  developers: {
    id: string;
    name: string;
    sourceId: string | null;
    products: number;
    candidateProducts: number;
    candidateRate: number | null;
    shops: number;
  }[];
  note: string;
  truncated: boolean;
}
export function fetchCrossShop(sku: string, scope: Record<string, unknown>) {
  return http.request<CrossShop>("get", "/api/company-insights/cross-shop", {
    params: { sku, ...scope }
  });
}

export interface OriginFamily {
  id: string;
  category: string;
  seed: string;
  user: string;
  scene: string;
  job: string;
  pain: string;
  value: string;
  season: string;
  checks: string;
  status: string;
  matchedProducts: number;
  references: { title: string; url: string; reviewedOn: string }[];
  anchors: {
    sku: string;
    name: string;
    shops: number;
    offers: number;
    powerStatus: string;
  }[];
  extensions: { relation: string; product: string; reason: string }[];
  contexts: {
    site: string;
    season: string;
    hemisphere: string;
    note: string;
    events: Pick<
      MarketEvent,
      "title" | "date" | "prepareBy" | "planningStatus" | "source"
    >[];
  }[];
}
export interface Origins {
  asOf: string;
  catalogProducts: number;
  screenedOut: number;
  truncated: boolean;
  families: OriginFamily[];
  notes: string[];
  sources: { title: string; url: string }[];
}
export function fetchOrigins(params: Record<string, unknown>) {
  return http.request<Origins>("get", "/api/company-insights/origins", {
    params,
    timeout: 45000
  });
}

export interface SimilarityMember {
  sku: string;
  name: string;
  image: string;
  developer: string;
  openedAt: string | null;
  sid: string;
  shop: string;
  site: string;
  operator: string;
  competitors: [string, string][];
}
export interface SimilarityGroup {
  id: string;
  kind: string;
  label: string;
  reference: string;
  region: string;
  score: number | null;
  total: number;
  members: SimilarityMember[];
}
export interface SimilarityRank {
  id: string;
  name: string;
  site: string;
  operator: string;
  team: string;
  products: number;
  sharedProducts: number;
  candidateProducts: number;
  crossOperatorProducts: number;
  sharedRate: number | null;
  candidateRate: number | null;
  withCompetitor: number;
  withImage: number;
  imageChecked: number;
}
export interface SimilarityReport {
  asOf: string;
  catalogNote: string;
  summary: Record<string, number>;
  sameSite: boolean;
  imageScoreCutoff: number;
  shops: SimilarityRank[];
  operators: {
    name: string;
    products: number;
    candidateProducts: number;
    candidateRate: number | null;
    shops: number;
  }[];
  groups: SimilarityGroup[];
  developers: {
    id: string;
    name: string;
    sourceId: string | null;
    products: number;
    candidateProducts: number;
    candidateRate: number | null;
    shops: number;
  }[];
  groupTotal: number;
  page: number;
  pageSize: number;
  notes: string[];
}
export function fetchSimilarity(params: Record<string, unknown>) {
  return http.request<SimilarityReport>(
    "get",
    "/api/company-insights/similarity",
    { params, timeout: 60000 }
  );
}
export function fetchSimilarityGroup(params: Record<string, unknown>) {
  return http.request<SimilarityGroup>(
    "get",
    "/api/company-insights/similarity",
    { params, timeout: 60000 }
  );
}
export function scanSimilarityImages(params: Record<string, unknown>) {
  return http.request<{
    receipts: { sku: string; status: string; reason?: string }[];
    note: string;
  }>("post", "/api/company-insights/similarity/scan-images", {
    params,
    data: { max_images: 3 },
    timeout: 150000
  });
}

export interface ReferenceLink {
  id: string;
  sid: string;
  shop: string;
  sku: string;
  asin: string;
  msku: string;
  name: string;
  image: string;
  archiveImage?: string;
  imageSource: string;
  listedOn: string | null;
  dateIssue: string;
  rawDate: string;
  sellerState: string;
}
export interface ReferencePerson {
  id: string;
  name: string;
  verified: boolean;
}
export interface ReferenceSide {
  person: ReferencePerson;
  links: ReferenceLink[];
  linkTotal: number;
  shops: string[];
  skus: string[];
  listedOn: string | null;
  dateIssues: string[];
  preview: ReferenceLink;
}
export interface ReferencePair {
  id: string;
  sourceSku: string;
  site: string;
  referenceSite: string;
  referenceAsin: string;
  status: string;
  statusLabel: string;
  days: number | null;
  reasons: string[];
  sellerState: string;
  source: ReferenceSide;
  target: ReferenceSide;
}
export interface ReferenceReport {
  asOf: string;
  summary: Record<string, number>;
  statuses: { value: string; label: string; count: number }[];
  people: (ReferencePerson & { count: number })[];
  paths: { target: ReferencePerson; source: ReferencePerson; count: number }[];
  pairs: ReferencePair[];
  total: number;
  page: number;
  pageSize: number;
  notes: string[];
}
export function fetchReferenceReport(params: Record<string, unknown>) {
  return http.request<ReferenceReport>(
    "get",
    "/api/company-insights/references",
    { params, timeout: 90000 }
  );
}
export function fetchReferencePair(params: Record<string, unknown>) {
  return http.request<ReferencePair>(
    "get",
    "/api/company-insights/references",
    { params, timeout: 90000 }
  );
}
