import { http } from "@/utils/http";

const root = "/api/product-lifecycle";
export interface QuoteTier {
  tier: string;
  price: string;
  price_ref: string;
}
export interface QuoteDraftRow {
  id: string;
  target_id?: number;
  country: string;
  channel: string;
  origin: string;
  destination: string;
  cargo: string;
  tax: string;
  transport: string;
  currency: string;
  unit: string;
  effective_from: string;
  aging_text: string;
  volumetric_divisor: string;
  fees_note: string;
  terms: string;
  adjustment: string;
  delta: string;
  manual_reason: string;
  confirmed: boolean;
  suspended: boolean;
  replace_manual: boolean;
  tiers: QuoteTier[];
  source_refs: string[];
  questions: string[];
}
export interface QuoteDraft {
  id: number;
  filename: string;
  carrier: string;
  status: string;
  revision: number;
  rows: QuoteDraftRow[];
  chunks_total: number;
  chunks_done: number[];
  error?: string;
  document: {
    auto_header_refs?: string[];
    chunk_sheets?: string[];
    needs_preparation?: boolean;
    prepared_sheets?: string[];
    cells: Record<string, string>;
    warnings: string[];
    unassigned_terms?: {
      fees_note: string;
      terms: string;
      source_refs: string[];
      chunk_index: number;
    }[];
    sheets: { name: string; hidden: boolean; cells?: number; rows?: number }[];
    layout_hint?: string;
    notice_text?: string;
  };
}
export interface QuoteCheck {
  ready: boolean;
  token: string;
  revision: number;
  items: {
    id: string;
    target_id?: number;
    scheduled_after?: string[];
    change: string;
    before: Record<string, any>;
    after: Record<string, any>;
    issues: { field: string; message: string }[];
  }[];
}
export const quoteImportApi = {
  capabilities: () =>
    http.request<{ can_manage: boolean; ai_configured: boolean }>(
      "get",
      `${root}/quote-imports/capabilities`
    ),
  list: () => http.request<{ batches: any[] }>("get", `${root}/quote-imports`),
  get: (id: number) =>
    http.request<QuoteDraft>("get", `${root}/quote-imports/${id}`),
  upload: (file: File, carrier: string, notice = "") => {
    const data = new FormData();
    data.append("file", file);
    data.append("carrier", carrier);
    data.append("notice_text", notice);
    return http.request<QuoteDraft & { duplicate?: boolean }>(
      "post",
      `${root}/quote-imports`,
      {
        data,
        headers: { "Content-Type": "multipart/form-data" },
        timeout: 120000
      }
    );
  },
  save: (draft: QuoteDraft) =>
    http.request<QuoteDraft>("put", `${root}/quote-imports/${draft.id}`, {
      data: {
        revision: draft.revision,
        carrier: draft.carrier,
        rows: draft.rows,
        layout_hint: draft.document.layout_hint,
        notice_text: draft.document.notice_text || ""
      }
    }),
  recognize: (draft: QuoteDraft, index: number) =>
    http.request<QuoteDraft>(
      "post",
      `${root}/quote-imports/${draft.id}/recognize`,
      {
        data: { revision: draft.revision, chunk_index: index },
        timeout: 600000
      }
    ),
  prepare: (draft: QuoteDraft, sheets: string[]) =>
    http.request<QuoteDraft>(
      "post",
      `${root}/quote-imports/${draft.id}/prepare`,
      { data: { revision: draft.revision, sheets }, timeout: 120000 }
    ),
  preview: (draft: QuoteDraft, selected: string[]) =>
    http.request<QuoteCheck>(
      "post",
      `${root}/quote-imports/${draft.id}/preview`,
      { data: { revision: draft.revision, selected } }
    ),
  publish: (draft: QuoteDraft, selected: string[], token: string) =>
    http.request<any>("post", `${root}/quote-imports/${draft.id}/publish`, {
      data: { revision: draft.revision, selected, token }
    }),
  quotes: () =>
    http.request<{ quotes: Record<string, any>[] }>(
      "get",
      `${root}/quotes?summary=true`
    ),
  history: () =>
    http.request<{ versions: Record<string, any>[] }>(
      "get",
      `${root}/quote-versions`
    ),
  restore: (id: number) =>
    http.request<QuoteDraft>(
      "post",
      `${root}/quote-versions/${id}/restore-draft`
    ),
  original: (id: number) =>
    http.request<Blob>("get", `${root}/quote-imports/${id}/download`, {
      responseType: "blob"
    })
};
