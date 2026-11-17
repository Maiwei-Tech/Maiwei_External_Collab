import { http } from "@/utils/http";
import type { OpsProductRow } from "./ops-terminal";
import type {
  RestockSnapshotMetrics,
  RestockSnapshotRisk
} from "./restock-snapshot";

export interface TodayRestockRow extends OpsProductRow {
  riskFlags: string[];
  operationsAllowed: boolean;
  operationBlockedReason: string | null;
  snapshotFacts: {
    fbaAvailable: number | null;
    dailySales: number | null;
    stockDays: number | null;
    suggestedTotalQty: number | null;
    bridgeState: string | null;
    generatedAt: string | null;
  };
}

export interface TodayRestockPage extends RestockSnapshotMetrics {
  items: TodayRestockRow[];
  filterOptions: { shops: string[]; operators: string[] };
  pagination: { page: number; size: number; total: number };
  isHistorical: boolean;
  operationsAllowed: boolean;
  businessDate: string;
}

export const getTodayRestock = (
  params: {
    date?: string;
    risk: RestockSnapshotRisk;
    shop: string;
    operator: string;
    search: string;
    page: number;
    size: number;
    publication_version?: string;
  },
  signal: AbortSignal
) =>
  http.request<TodayRestockPage>("get", "/api/restock-snapshot-workbench", {
    params,
    signal,
    timeout: 45000
  });
