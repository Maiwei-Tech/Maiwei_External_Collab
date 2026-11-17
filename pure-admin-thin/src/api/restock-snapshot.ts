import { http } from "@/utils/http";

export type RestockSnapshotRisk =
  | "pending"
  | "fba_zero"
  | "low_cover"
  | "gap"
  | "eta_unknown"
  | "unestimable"
  | "all";

export interface RestockSnapshotSummary {
  skuCount: number | null;
  needProcessSku: number | null;
  fbaZeroSku: number | null;
  lowCoverSku: number | null;
  gapSku: number | null;
  etaUnknownSku: number | null;
  unestimableSku: number | null;
  suggestedTotalQty: number | null;
}

export interface RestockSnapshotMetrics {
  available: boolean;
  reason?:
    | "no_snapshot"
    | "scope_empty"
    | "source_error"
    | "permission_denied"
    | string;
  snapshotDate: string | null;
  publicationVersion?: string | null;
  generatedAtStart: string | null;
  generatedAtEnd: string | null;
  statisticsGeneratedAt?: string | null;
  scope: "puhuo";
  unit: string;
  countsMayOverlap: boolean;
  summary: RestockSnapshotSummary;
}

export interface RestockSnapshotRow {
  id: number;
  shop: string;
  operator: string;
  asin: string;
  sellerSku: string;
  localSku: string;
  name: string;
  snapshotDate: string;
  generatedAt: string | null;
  fbaAvailable: number | null;
  dailySales: number | null;
  stockDays: number | null;
  suggestedTotalQty: number | null;
  systemSuggestedTotalQty: number | null;
  opsUpdatedAt: string | null;
  bridgeState: string | null;
  riskFlags: string[];
  timelineSource: "stored_snapshot" | "unavailable";
  timeline: {
    version?: string;
    asOf?: string;
    baseline?: {
      bridgeState?: string;
      gapDays?: number | null;
      gapQty?: number | null;
      stockoutDate?: string | null;
      continuousSellThroughDate?: string | null;
      bridgeStatus?: string | null;
      timingConfidence?: string | null;
      earliestSupplyEta?: string | null;
    };
    baselineSupplies?: {
      eta?: string | null;
      qty?: number | null;
      stage?: string;
      channel?: string;
      confidence?: string;
    }[];
  } | null;
}

export interface RestockSnapshotPage extends RestockSnapshotMetrics {
  rows: RestockSnapshotRow[];
  pagination: { page: number; size: number; total: number };
}

export const getRestockSnapshotMetrics = (
  params: {
    date: string;
    risk: RestockSnapshotRisk;
    page: number;
    size: number;
    publication_version?: string;
  },
  signal?: AbortSignal
) =>
  http.request<RestockSnapshotPage>("get", "/api/restock-snapshot-metrics", {
    params,
    signal,
    timeout: 30000
  });
