import { getToken, formatToken } from "@/utils/auth";
import { http } from "@/utils/http";

export type ImageSearchMode = "whole" | "parts";

export interface SimilarImageItem {
  id: number;
  sku_code: string;
}

export interface ImageSearchResult {
  id: number;
  score: number;
  sku_code?: string;
  product_name?: string;
  supplier_name?: string;
  purchase_cost?: number;
  similar_items?: SimilarImageItem[];
}

export interface ImageSearchResponse {
  query_id: string;
  total: number;
  can_view_details: boolean;
  results: ImageSearchResult[];
}

export interface ImageSearchHealth {
  status: string;
  indexed_vectors: number;
  sync?: {
    last_sync: string | null;
    days_ago: number | null;
    stale: boolean;
    note: string;
  } | null;
}

export const getImageSearchHealth = () =>
  http.request<ImageSearchHealth>("get", "/api/image-search/health", {
    timeout: 10000
  });

export const searchImages = (
  file: File,
  topK: number,
  searchMode: ImageSearchMode
) => {
  const data = new FormData();
  data.append("file", file, file.name);
  return http.request<ImageSearchResponse>("post", "/api/image-search/search", {
    data,
    headers: { "Content-Type": "multipart/form-data" },
    params: { top_k: topK, search_mode: searchMode },
    timeout: searchMode === "parts" ? 125000 : 65000
  });
};

export async function getImageBlob(
  imageId: number,
  signal?: AbortSignal
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken) {
    headers.Authorization = formatToken(token.accessToken);
  }
  const response = await fetch(`/api/image-search/image/${imageId}`, {
    headers,
    signal
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.blob();
}
