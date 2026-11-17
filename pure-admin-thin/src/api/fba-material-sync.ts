import { http } from "@/utils/http";

const BASE = "/api/fba-invoice/material-sync";
export type SyncGroup = {
  department: string;
  enabled: boolean;
  countries: string[];
};
export type SyncData = {
  enabled: boolean;
  hour: number;
  minute: number;
  groups: SyncGroup[];
};
export type SyncSettings = {
  version: number;
  data: SyncData;
  writable: boolean;
  available: Record<string, string[]>;
  fields: Record<string, string>;
};
export type SyncRun = {
  id: string;
  department: string;
  status: string;
  kind: string;
  actor: string;
  settings_version: number;
  source_version: number | null;
  error: string | null;
  created_at: string;
  updated_at: string;
  summary: {
    digest?: string;
    changes?: number;
    holds?: number;
    conflicts?: number;
    initial?: boolean;
    countries?: string[];
    not_before?: string;
  };
};
export type SyncCategory = "changes" | "holds" | "conflicts";
export type SyncItem = {
  country: string;
  sku?: string;
  field?: string;
  fields?: string[];
  side?: string;
  kind?: string;
  reason?: string;
  message?: string;
  before?: unknown;
  after?: unknown;
  local?: unknown;
  online?: unknown;
  baseline?: unknown;
  row?: number;
  first_row?: number;
};
export const getSyncSettings = () =>
  http.request<SyncSettings>("get", `${BASE}/settings`);
export const saveSyncSettings = (data: SyncData, version: number) =>
  http.request<{ version: number; data: SyncData }>("put", `${BASE}/settings`, {
    data: { data, version }
  });
export const previewMaterialSync = (
  department: string,
  fill_initial_blanks: boolean
) =>
  http.request<{ id: string }>("post", `${BASE}/previews`, {
    data: { department, fill_initial_blanks }
  });
export const listSyncRuns = () =>
  http.request<{ items: SyncRun[] }>("get", `${BASE}/runs`);
export const getSyncRun = (id: string, category: SyncCategory, page: number) =>
  http.request<{ run: SyncRun; items: SyncItem[]; total: number }>(
    "get",
    `${BASE}/runs/${id}`,
    { params: { category, page, page_size: 30 } }
  );
export const applyMaterialSync = (id: string, digest: string) =>
  http.request<{ id: string }>("post", `${BASE}/runs/${id}/apply`, {
    data: { digest }
  });
export const scheduleInitialMaterialSync = (id: string, digest: string) =>
  http.request<{ id: string }>("post", `${BASE}/runs/${id}/bootstrap`, {
    data: { digest }
  });
export const downloadSyncBackup = (id: string) =>
  http.request<Blob>("get", `${BASE}/runs/${id}/backup`, {
    responseType: "blob"
  } as any);
