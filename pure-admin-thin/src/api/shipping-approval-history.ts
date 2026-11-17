import { http } from "@/utils/http";

export interface SubmissionRecord {
  kind: "direct" | "tracking";
  record_id: string;
  source: string;
  owner_id: number;
  applicant: string;
  request_id: string;
  store: string;
  ship_date: string;
  lane: string;
  file_name: string;
  status:
    | "succeeded"
    | "unknown"
    | "submitting"
    | "upload_failed"
    | "create_failed";
  instance_code: string | null;
  serial_number: string | null;
  updated_at: string;
}
export interface SubmissionDetail extends SubmissionRecord {
  transfer_note?: string;
  department_name: string | null;
  approval_name: string | null;
  batch_id: string | null;
  ticket_id: number | null;
  file_hash: string | null;
  country: string | null;
  quantity: number | null;
  battery: string | null;
  product_attribute: string | null;
  transport_preference: string | null;
  transport_preference_label: string | null;
  requirements: string | null;
  note: string | null;
  feedback: string | null;
  ledger_status: string | null;
  ledger_error: string | null;
  lines: {
    sku: string;
    msku: string;
    fnsku: string | null;
    name: string | null;
    quantity: number;
  }[];
}
export interface SubmissionFilters {
  source?: string;
  status?: string;
  keyword?: string;
  start_date?: string;
  end_date?: string;
}
const base = "/api/shipping-approval/admin/submissions";
const recordUrl = (record: SubmissionRecord) =>
  `${base}/${record.kind}/${encodeURIComponent(record.record_id)}`;
export const getSubmissions = (
  params: SubmissionFilters & { page: number; page_size: number }
) =>
  http.request<{
    items: SubmissionRecord[];
    total: number;
    page: number;
    page_size: number;
  }>("get", base, { params });
export const getSubmissionDetail = (record: SubmissionRecord) =>
  http.request<SubmissionDetail>("get", recordUrl(record));
export const lookupSubmissionNumber = (record: SubmissionRecord) =>
  http.request<{ serial_number: string }>(
    "post",
    `${recordUrl(record)}/number`,
    { timeout: 65000 }
  );
export async function downloadSubmissionFile(record: SubmissionRecord) {
  const blob = await http.request<Blob>("get", `${recordUrl(record)}/file`, {
    responseType: "blob"
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = record.file_name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
