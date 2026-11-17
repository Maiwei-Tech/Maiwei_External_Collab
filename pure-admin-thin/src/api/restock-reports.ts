import { http } from "@/utils/http";

const root = "/api/puhuo-supply";
export interface BlockItem {
  taskId: number;
  store: string;
  owner: string;
  productName: string;
  asin: string;
  sellerSku: string;
  blockLabel: string;
  dueAt: string | null;
  overdue: boolean;
  blockers?: {
    key: string;
    label: string;
    overdue: boolean;
    dueAt: string | null;
  }[];
}
export interface ReportQuery {
  start?: string;
  end?: string;
  store?: string;
  owner?: string;
  block?: string;
  page?: number;
}
export interface RestockReport {
  asOf: string;
  snapshotDate: string | null;
  updatedAt: string | null;
  fresh: boolean;
  totalOpen: number;
  totalBlocked: number;
  overdue: number;
  blocks: { key: string; label: string; count: number }[];
  groups: {
    store: string;
    owner: string;
    open: number;
    blocked: number;
    byBlock: Record<string, number>;
  }[];
  trend: {
    date: string;
    observed: boolean;
    open: number | null;
    overdue: number | null;
  }[];
  items: BlockItem[];
  total: number;
}
export interface ReminderSettings {
  enabled: boolean;
  version: number;
  purchaseUserIds?: number[];
  canManage?: boolean;
  users?: { id: number; name: string }[];
  botName: string;
  schedule: string;
}
export interface ReminderInput {
  enabled: boolean;
  version: number;
  purchaseUserIds: number[];
  previewToken?: string;
  confirmed?: boolean;
}
export interface ReminderPreview {
  botName: string;
  previewToken: string;
  fresh: boolean;
  missingPurchaseRecipient: boolean;
  items: {
    recipientId: number;
    recipient: string;
    content: string;
    url: string;
  }[];
  blocked: { recipientId: number; reason: string }[];
}
export interface ReminderRecord {
  id: number;
  date: string;
  recipient: string;
  status: string;
  statusLabel: string;
  attempts: number;
  sentAt: string | null;
  diagnostic: string | null;
  content: string;
}
export const fetchRestockReport = (params: ReportQuery) =>
  http.request<RestockReport>("get", `${root}/reports`, { params });
export const exportRestockReport = (params: ReportQuery) =>
  http.request<Blob>("get", `${root}/reports/export`, {
    params,
    responseType: "blob"
  });
export const fetchReminderSettings = () =>
  http.request<ReminderSettings>("get", `${root}/reminders/settings`);
export const previewReminders = (data: ReminderInput) =>
  http.request<ReminderPreview>("post", `${root}/reminders/preview`, { data });
export const saveReminderSettings = (data: ReminderInput) =>
  http.request<ReminderSettings>("put", `${root}/reminders/settings`, { data });
export const fetchReminderRecords = (page: number) =>
  http.request<{ items: ReminderRecord[]; total: number }>(
    "get",
    `${root}/reminders/records`,
    { params: { page } }
  );
