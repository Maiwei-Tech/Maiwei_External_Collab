/**
 * listing 模块只读/编辑端点的门户封装(给 product_ops 页全量平替 products.html 用)。
 *
 * 这些端点由 listing 同事维护,门户与 listing app 同源、同一套 JWT 鉴权,
 * `@/utils/http` 拦截器自动带 Authorization,可直接调用。**契约来源**:
 *   - backend/listing/schemas.py:64-199(ProductOut / ProductListOut / ProductDetailOut)
 *   - backend/listing/router.py:410-465(/products 入参,均带 camelCase alias)
 *   - backend/listing/router.py:498(/product-detail)、1300(/developers)、2584(/upload-main-image)
 * ProductOut 用 `extra=allow`,字段多且会增减 —— 前端用宽松 interface(带索引签名),勿严格校验。
 * listing 契约若变更,本文件类型与调用需同步。
 */
import { http } from "@/utils/http";
import { getToken, formatToken } from "@/utils/auth";

const LONG_TIMEOUT = 30_000;

// ────────────────────────────────────────────────────────────
// 类型(宽松对齐 backend/listing/schemas.py;允许额外字段透传)
// ────────────────────────────────────────────────────────────

export interface ListingProduct {
  sku: string;
  spu?: string | null;
  productName?: string | null;
  brandName?: string | null;
  imageUrl?: string | null;
  categoryName?: string | null;
  price?: number | null;
  purchaseCost?: number | null;
  supplierName?: string | null;
  supplierPrice?: number | null;
  supplierCurrencyIcon?: string | null;
  primarySupplier?: Record<string, any> | null;
  developer?: string | null;
  mysqlDeveloper?: string | null;
  feishuDeveloper?: string | null;
  inMysql?: boolean;
  hasFeishuData?: boolean;
  imageStatus?: string | null;
  hasArtworkImages?: boolean;
  copyStatus?: string | null;
  artworkRequired?: number | null;
  artworkRequiredStatus?: string | null;
  artworkRequiredSets?: number | null;
  imageCompletedSets?: number | null;
  artworkImageSets?: number | null;
  artworkReturned?: boolean;
  artworkReturnedAt?: string | null;
  artworkReturnedBy?: string | null;
  artworkReturnReason?: string | null;
  artworkDesigner?: string | null;
  createdAt?: string | null;
  isNewToday?: boolean;
  isCombo?: boolean;
  isVariant?: boolean;
  variantGroupKey?: string | null;
  variantFamilySize?: number;
  variantColorSetCount?: number;
  variantBadgeLabel?: string | null;
  listedShops?: Array<Record<string, any>>;
  listedCount?: number;
  // ProductOut extra=allow:其余透传字段
  [k: string]: any;
}

export interface ListingProductListResponse {
  items: ListingProduct[];
  total: number;
  page: number;
  pageSize: number;
  mysqlCount: number;
  feishuCount: number;
  newTodayCount: number;
  totalPages: number;
  currentPage: number;
}

export interface ListingProductListParams {
  search?: string;
  developer?: string;
  artworkState?: "done" | "in_progress" | "to_assign" | "";
  newToday?: "1" | "";
  skus?: string; // 逗号/空白分隔,≤500
  createdFrom?: string; // YYYY-MM-DD
  createdTo?: string;
  page?: number;
  pageSize?: number; // ≤200
}

/** 详情:sources.mysql.data / sources.feishu.{data,parsedCopy,rawFields} + 三类图片数组 */
export interface ListingProductDetail {
  sku: string;
  sources: {
    mysql: { found: boolean; data: Record<string, any> | null };
    feishu: {
      configured: boolean;
      found: boolean;
      recordId?: string | null;
      fallback?: boolean;
      warning?: string;
      data: Record<string, any> | null;
      parsedCopy: Record<string, any> | null;
      rawFields: Record<string, any>;
    };
  };
  images: string[];
  productImages: string[];
  artworkImages: string[];
  [k: string]: any;
}

export interface ArtworkWorkbenchMainImage {
  filename: string;
  contentType: string;
  base64: string;
  size?: number;
}

export interface ArtworkWorkbenchInput {
  sku: string;
  productName: string;
  dimensions: string;
  competitorUrl?: string | null;
  mainImage?: ArtworkWorkbenchMainImage | null;
}

export interface ArtworkGroupDrawdevInput {
  sku: string;
  productName: string;
  dimensions: string;
  competitorUrl?: string | null;
  mainImage?: ArtworkWorkbenchMainImage | null;
  referenceImages: ArtworkWorkbenchMainImage[];
}

// ────────────────────────────────────────────────────────────
// 端点
// ────────────────────────────────────────────────────────────

export const fetchListingProducts = (params: ListingProductListParams = {}) =>
  http.request<ListingProductListResponse>("get", "/api/listing/products", {
    params,
    timeout: LONG_TIMEOUT
  } as any);

export const fetchListingDetail = (sku: string) =>
  http.request<ListingProductDetail>("get", "/api/listing/product-detail", {
    params: { sku },
    timeout: LONG_TIMEOUT
  } as any);

export const fetchListingDevelopers = () =>
  http.request<{ items: string[] }>("get", "/api/listing/developers", {
    timeout: LONG_TIMEOUT
  } as any);

export const fetchArtworkWorkbenchInput = (sku: string) => {
  const encodedSku = encodeURIComponent(sku);
  return http.request<ArtworkWorkbenchInput>(
    "get",
    `/api/listing/artwork-ai-workbench-input/${encodedSku}`,
    { timeout: LONG_TIMEOUT } as any
  );
};

/** combo 组导入作图台:代表 SKU 主图 + 其余成员主图(作参考图)。 */
export const fetchArtworkGroupDrawdevInput = (groupId: number | string) => {
  const encodedGroupId = encodeURIComponent(String(groupId));
  return http.request<ArtworkGroupDrawdevInput>(
    "get",
    `/api/listing/artwork-group-drawdev-input/${encodedGroupId}`,
    { timeout: LONG_TIMEOUT } as any
  );
};

/** 上传/替换 SKU 主图(multipart);后端自带 developer owner 校验(非 owner 403) */
export const uploadMainImage = (sku: string, file: File) => {
  const form = new FormData();
  form.append("sku", sku);
  form.append("file", file);
  // 不手动设 Content-Type,交给 axios 自动带 multipart boundary
  return http.request<{ ok: boolean; url?: string; [k: string]: any }>(
    "post",
    "/api/listing/upload-main-image",
    { data: form, timeout: LONG_TIMEOUT } as any
  );
};

/**
 * 加载需鉴权的 listing 图片为 blob(飞书 drive 图走 /api/listing/feishu-image 代理,
 * <img src> 不走 http 拦截器、必须带 token)。公网/图床直链图无需走这里,直接 <img src>。
 */
export async function loadListingImageBlob(url: string): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const resp = await fetch(url, { headers });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

/** 全屏/下载用:给图片 URL 拼出带 token 的下载代理链接(public 直链原样返回) */
export function listingImageDownloadUrl(url: string): string {
  if (!url) return url;
  const token = getToken();
  const t = token?.accessToken
    ? `&token=${encodeURIComponent(token.accessToken)}`
    : "";
  return `/api/listing/image-download?download=1&url=${encodeURIComponent(url)}${t}`;
}

export interface ArtworkGroupOut {
  id: number;
  groupId: number;
  groupType: "variant" | "variant_shared" | "combo";
  groupLabel: string;
  requiredSets: number;
  skus: string[];
  members: Array<{ sku: string; [k: string]: any }>;
  skuCount: number;
  designer?: string | null;
  taskStatus?: string;
  note?: string | null;
  status?: string;
  [k: string]: any;
}

export interface ArtworkGroupWriteIn {
  groupType: "variant" | "variant_shared" | "combo";
  skus: string[];
  note?: string;
}

export const fetchArtworkGroups = (skus: string[]) =>
  http.request<{ items: ArtworkGroupOut[]; total: number }>(
    "get",
    "/api/listing/artwork-groups",
    { params: { skus: skus.join(",") } }
  );

export const createArtworkGroup = (body: ArtworkGroupWriteIn) =>
  http.request<ArtworkGroupOut>("post", "/api/listing/artwork-groups", {
    data: body
  });

export const updateArtworkGroup = (id: number, body: ArtworkGroupWriteIn) =>
  http.request<ArtworkGroupOut>("put", `/api/listing/artwork-groups/${id}`, {
    data: body
  });

export const deleteArtworkGroup = (id: number) =>
  http.request<{ ok: boolean }>("delete", `/api/listing/artwork-groups/${id}`);
