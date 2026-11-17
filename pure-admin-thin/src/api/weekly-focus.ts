import { http } from "@/utils/http";

export type FocusState = "pending" | "review" | "tracking" | "pool";
export interface FocusRank {
  ranks: { value: number; category: string; kind: string }[];
  source: string; asOf: string; reason: string;
}
export const fetchFocusRank = (sid: string, asin: string, signal: AbortSignal) =>
  http.request<FocusRank>("get", "/api/restock-suggestions/listing-queue/rank", {
    params: { sid, asin }, signal, timeout: 30000
  });
export interface FocusChild {
  sid: string; asin: string; sellerSku: string; localSku: string;
  name: string; shop: string; grade: string | null;
}
export interface FocusListing {
  sid: string; listingAsin: string; operator: string | null;
  children: FocusChild[]; isParent: boolean; queueState: FocusState;
  dataIncomplete: boolean; canReview: boolean;
  metrics: { sales30d: number | null; rank: { value: number; category: string; asOf: string } | null };
  cycle: { weekStart: string; selectedOn: string; dueOn: string; daysRemaining: number; completedOn?: string | null } | null;
  focusEvidence: {
    band?: "top" | "bottom";
    priority?: {
      action: string; basis: string; opportunityCny: number;
      offer?: { sid: string; asin: string; sellerSku: string; localSku?: string };
      sourceAsOf?: string;
    };
    review?: { note: string; reviewedOn: string; kind: "internal_review"; externalExecutionVerified: false };
  } | null;
}
export interface FocusQueue {
  noDataShops?: string[];
  scopeOptions: { shop: string; operator: string; team: string }[];
  items: FocusListing[];
  stateCounts: Record<FocusState | "all", number>;
  pagination: { total: number; page: number; size: number };
  weeklyStatus: { initializedOperators: number; mappedOperators: number; unmappedOperators: number; weekStart: string };
}
export const fetchFocusQueue = (params: {
  state: FocusState; page: number; size: number; grade: string; search: string;
  shop: string; operator: string; team: string;
  tag: string;
}, signal: AbortSignal) => http.request<FocusQueue>("get", "/api/restock-suggestions/listing-queue", {
  params, signal, timeout: 60000
});

export const saveFocusReview = (data: {
  week: string; sid: string; listing_asin: string; note: string;
}) => http.request<{ completedOn: string; externalExecutionVerified: false }>(
  "post", "/api/restock-suggestions/listing-queue/review", { data, timeout: 30000 }
);

export const generateFocusWeek = () => http.request<{
  weekStart: string; reused: boolean; externalActions: false;
}>("post", "/api/restock-suggestions/listing-queue/generate", { timeout: 60000 });
