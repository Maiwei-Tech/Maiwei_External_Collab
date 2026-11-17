import { http } from "@/utils/http";

export interface HistoryCase {
  serial: string;
  instance: string;
  workflow: "payment" | "credit";
  status: string;
  submitted_at: string;
  applicant: string;
  applicant_id: string;
  approvers: string[];
  stores: string[];
  scene: string;
  amounts: { amount: number; currency: string }[];
  facts: string;
  published_comment: string;
  source_note: string;
  business_context?: { note?: string; actor_id?: number; recorded_at?: string };
  relations?: string[];
}
export interface Finding {
  title: string;
  basis: string;
  source_serials: string[];
  action: string;
  owner_role: string;
}
export interface AiReview {
  id: number;
  result: {
    decision: string;
    summary: string;
    findings: Finding[];
    missing_context: string[];
  };
  model: string;
  created_at: string;
  current: boolean;
}
export interface Followup {
  id: number;
  owner_name: string;
  question: string;
  status: string;
  version: number;
  evidence: string;
  updated_by: number;
}
export interface HistoryDetail {
  edit_hash: string;
  case: HistoryCase;
  history: HistoryCase[];
  coverage: string;
  review: AiReview | null;
  review_history: AiReview[];
  followups: Followup[];
}
export interface HistoryList {
  items: HistoryCase[];
  total: number;
  scenes: string[];
  reviews: number;
  open_followups: number;
}
const base = "/api/approval/intelligence";
export interface HistorySignal {
  kind: string;
  object: string;
  count: number;
  serials: string[];
  latest: string;
  through: string;
  action: string;
  rule_status: string;
}
export const getHistorySignals = () =>
  http.request<{ items: HistorySignal[] }>("get", `${base}/signals`);
export const listHistory = (params: Record<string, string | number>) =>
  http.request<HistoryList>("get", base, { params });
export const getHistory = (serial: string) =>
  http.request<HistoryDetail>("get", `${base}/${serial}`);
export const saveHistoryContext = (
  serial: string,
  data: { expected_hash: string; note: string }
) =>
  http.request<{ ok: boolean }>("put", `${base}/${serial}/context`, { data });
export const evaluateHistory = (serial: string) =>
  http.request<{ ok: boolean }>("post", `${base}/${serial}/evaluate`, {
    timeout: 300000
  });
export const importHistory = (data: { records: HistoryCase[] }) =>
  http.request<{ count: number; changed: number }>("post", `${base}/import`, {
    data
  });
export const getHistoryOwners = () =>
  http.request<{ items: { id: number; name: string }[] }>(
    "get",
    `${base}/owners`
  );
export const createHistoryFollowup = (
  serial: string,
  data: { owner_id: number; question: string }
) =>
  http.request<{ id: number }>("post", `${base}/${serial}/followups`, { data });
export const resolveHistoryFollowup = (
  id: number,
  data: { version: number; status: string; evidence: string }
) => http.request<{ ok: boolean }>("put", `${base}/followups/${id}`, { data });
