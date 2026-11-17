import { http } from "@/utils/http";

export type ChainChannel = "air" | "kahang" | "sea";
export type ChainStatus =
  | "ok"
  | "missed"
  | "no_target"
  | "no_transit"
  | "no_data";

export interface ChainChannelRow {
  channel: ChainChannel;
  label: string;
  transitDays: number;
  samples: number;
  window: "30" | "90" | "param";
  latest: string;
  shipBy: string;
  eta: string;
  feasible: boolean;
  daysLeft: number;
}

export interface ChainEvent {
  eventId: number;
  name: string;
  start: string;
  end: string;
  autoJoin: boolean;
  basis: "history" | "category" | "none";
  override: boolean | null;
  overrideReason: string | null;
  overrideBy: string | null;
  lyPeakWeek: number | null;
  lyBaseline: number | null;
  lyPeakUnits: number | null;
  join: boolean;
}

export interface ChainPurchase {
  sku: string | null;
  days: number;
  source: "manual" | "adopted" | "default";
  suggestion: {
    days: number;
    level: "sku" | "supplier" | "default";
    samples: number;
    from_: string | null;
    to: string | null;
  } | null;
  updatedBy: string | null;
}

export interface ChainView {
  status: ChainStatus;
  action?: string;
  kind?: "order" | "ship";
  target?: {
    date: string;
    reason: "stockout" | "event";
    eventId: number | null;
    name: string;
  } | null;
  recommended?: ChainChannelRow | null;
  remedies?: ChainChannelRow[];
  channels?: ChainChannelRow[];
  purchaseDays?: number;
  coverageShort?: boolean;
  coverageQty?: number;
  lyPeakUnits?: number | null;
  purchase?: ChainPurchase;
  events?: ChainEvent[];
  site?: string | null;
  snapshotDate?: string;
}

export interface ChainSummaryItem {
  sid: string;
  asin: string;
  sellerSku: string;
  status: ChainStatus;
  action: string;
  latest: string | null;
  daysLeft: number | null;
  channel: ChainChannel | null;
  label: string | null;
  kind: "order" | "ship" | null;
}

export const fetchChain = (
  params: {
    sid: string;
    asin: string;
    seller_sku: string;
  },
  signal?: AbortSignal
) =>
  http.request<ChainView>("get", "/api/restock-chain/product", {
    params,
    signal,
    timeout: 45000
  });

export const fetchChainSummary = (
  offers: Array<{ sid: string; asin: string; seller_sku: string }>
) =>
  http.request<{ items: ChainSummaryItem[] }>(
    "post",
    "/api/restock-chain/queue-summary",
    { data: { offers } }
  );

export const savePurchaseCycle = (data: {
  sku: string;
  days?: number | null;
  adopt?: boolean;
}) =>
  http.request<ChainPurchase>("put", "/api/restock-chain/purchase-cycle", {
    data
  });

export const saveProductEvent = (data: {
  sid: string;
  asin: string;
  seller_sku: string;
  event_id: number;
  join: boolean | null;
  reason?: string;
}) =>
  http.request<{ eventId: number; override: boolean | null }>(
    "put",
    "/api/restock-chain/product-event",
    { data }
  );
