import { http } from "@/utils/http";

const BASE = "/api/fba-tax-upload";

export interface TaxUploadRecord {
  id: number;
  uploader: string;
  filename: string;
  size_bytes: number;
  status: "saving" | "success" | "failed";
  message: string;
  created_at: string;
  finished_at: string | null;
}

export interface TaxUploadMeta {
  destination: string;
  max_files: number;
  max_file_bytes: number;
}

export const getTaxUploadMeta = () =>
  http.request<TaxUploadMeta>("get", `${BASE}/meta`);

export const getTaxUploadHistory = (page: number) =>
  http.request<{ items: TaxUploadRecord[]; total: number }>(
    "get",
    `${BASE}/history`,
    { params: { page, page_size: 20 } }
  );

export function uploadTaxPdf(
  file: File,
  onProgress: (percent: number) => void
) {
  const data = new FormData();
  data.append("files", file, file.name);
  return http.request<{ results: TaxUploadRecord[] }>(
    "post",
    `${BASE}/uploads`,
    {
      data,
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 180_000,
      onUploadProgress: event => {
        if (event.total)
          onProgress(Math.round((event.loaded / event.total) * 100));
      }
    }
  );
}
