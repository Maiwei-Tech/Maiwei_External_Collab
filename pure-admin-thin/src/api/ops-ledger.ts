import { http } from "@/utils/http";

/** 响应账本 —— 后端 `backend/ops_ledger/router.py` 的契约(admin-only)。 */

export interface LedgerSource {
  source: string;
  label: string;
  issued: number;
  acted: number;
  acknowledged: number;
  pending: number;
  overdue: number;
}

export interface LedgerOverdue {
  source: string;
  object: string;
  owner: string;
  deadline_at: string;
  days_over: number;
  evidence: Record<string, unknown> | null;
}

export interface LedgerSummary {
  week_start: string | null;
  as_of?: string;
  kpi: {
    issued: number;
    acted: number;
    acknowledged: number;
    pending: number;
    overdue: number;
  };
  sources: LedgerSource[];
  overdue: LedgerOverdue[];
}

export interface LedgerTicket {
  id: number;
  source: string;
  source_label: string;
  object: string;
  owner: string;
  status: "pending" | "acknowledged" | "acted";
  issued_at: string;
  deadline_at: string;
  responded_at: string | null;
  response_note: string;
  evidence: Record<string, unknown> | null;
}

export const getLedgerSummary = (weekStart?: string) =>
  http.request<LedgerSummary>("get", "/api/ops-ledger/summary", {
    params: weekStart ? { week_start: weekStart } : {}
  });

export const getLedgerTickets = (weekStart?: string) =>
  http.request<{ week_start: string | null; items: LedgerTicket[] }>(
    "get",
    "/api/ops-ledger/tickets",
    { params: weekStart ? { week_start: weekStart } : {} }
  );

export const runLedgerCollect = () =>
  http.request<{ week_start: string; puhuo_watch: number; restock: number }>(
    "post",
    "/api/ops-ledger/collect",
    { timeout: 120000 } // 采集要跑预警全量计算,给足冷算时间
  );
