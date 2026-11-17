/**
 * 运营产品列表(product_ops)API。
 *
 * 读:本模块后端 /api/product-ops/*(领星只读 PG + mwkj 作图状态 enrich)。
 * 写:直调 listing 模块(同事维护)现成端点 —— 契约见
 *     backend/listing/schemas.py:312-347(ArtworkRequired*In/Out)
 *     backend/listing/router.py:2489-2564(单 SKU / batch,自带 developer ACL)
 *     若那边契约变更,本文件类型与调用需同步。
 */
import { http } from "@/utils/http";
import { getToken, formatToken } from "@/utils/auth";

const LONG_TIMEOUT = 30_000;

// ────────────────────────────────────────────────────────────
// 类型(camelCase 对齐 backend/product_ops/schemas.py)
// ────────────────────────────────────────────────────────────

export interface ArtworkInfo {
  artworkRequired: number | null; // 1 要作图 / 0 不作图 / null 未设置
  requiredSets: number;
  completedSets: number;
  artworkStatus: string | null;
  /** 美工真人出图是否完成(口径对齐 products.html「已出图」),配合 designer 派生「已出图·{designer}」 */
  artworkDone?: boolean;
  designer: string | null;
  /** 作图备注(给美工的说明);前端预填、可补充 */
  artworkNote?: string | null;
  /** listing 主表/任务表登记的开发人 — 与 lx 开发人不一致时前端禁用编辑 */
  listingDeveloper: string | null;
}

export interface ComboChild {
  sku: string;
  productName?: string | null;
  picUrl?: string | null;
}

export interface ListedShop {
  shopName?: string | null;
  marketplace?: string | null;
  asin?: string | null;
  status?: string | null;
}

export interface ProductRow {
  sku: string;
  spu: string | null;
  productName: string | null;
  picUrl: string | null;
  brandName: string | null;
  categoryName: string | null;
  cgPrice: number | null;
  productDeveloper: string | null;
  openStatus: number | null;
  statusText: string | null;
  supplierName?: string | null;
  isCombo: boolean;
  // 组合产品:子件清单 + 明细(子件本身不独立出图,整组由本父 SKU 一起出图)
  comboChildSkus?: string[];
  comboChildCount?: number;
  comboChildren?: ComboChild[];
  // 已上架店铺(领星同步)+ 同款变体徽章(页内分组,对齐 products.html)
  listedShops?: ListedShop[];
  listedCount?: number;
  isVariant?: boolean;
  variantBadgeLabel?: string | null;
  variantGroupKey?: string | null;
  inMysql?: boolean; // 在 productList 有行
  hasFeishuData?: boolean; // 在 fs_data 有行(文案库)
  createTime: number | null; // 秒级时间戳
  updateTime: number | null;
  artwork: ArtworkInfo | null; // null = 未进入 listing 主表(或 enrich 降级)
  aiStatus: string | null;
  aiLatestSetId: number | null;
  aiDecision: string | null;
  aiImagesOk: number | null;
  aiImagesTotal: number | null;
  aiVersion: number | null;
}

export interface ProductListOut {
  rows: ProductRow[];
  total: number;
  page: number;
  size: number;
  newToday?: number; // 统计条:今日新增(同筛选范围)
  artworkAvailable: boolean;
  hint: string | null;
}

export interface OptionsOut {
  brands: string[];
  categories: string[];
  developers: string[]; // 仅 admin 非空
  isAdmin: boolean;
  artworkFilterAvailable: boolean;
  dataAsOf: number | null;
}

export type ArtworkFilter = "" | "required" | "not_required" | "unset";

/** 美工真人「出图状态」维度(口径对齐 products.html):已出图 / 待出图(已分配) / 待分配 */
export type ArtworkStateFilter = "" | "done" | "in_progress" | "to_assign";

/** 出图结果维度:已作图(最新套图 images_ok>0)/ 未作图(其补集) */
export type AiResultFilter = "" | "has_images" | "no_images";

/** 处理状态维度:按 sku_state.status 精确匹配(不含 seen) */
export type AiStatusFilter =
  | ""
  | "pending_review"
  | "accepted"
  | "sent_to_artwork"
  | "generating"
  | "queued"
  | "waiting_input"
  | "failed";

export interface ProductListParams {
  keyword?: string;
  brand?: string;
  category?: string;
  open_status?: number;
  // 工作阶段主轴(待处理/美工流程/可建Listing/已有Listing);后端把 AI×美工×listing 三状态组合
  stage?: "processing" | "artwork" | "listing_ready" | "listed" | "all";
  artwork?: ArtworkFilter; // 作图要求(要/不要/未设置)—— 更多筛选
  artwork_state?: ArtworkStateFilter; // 美工出图状态(已出图/待出图/待分配)—— 更多筛选
  ai?: AiResultFilter; // 出图结果 —— 更多筛选
  ai_status?: AiStatusFilter; // 处理状态 —— 更多筛选
  createdFrom?: string; // 创建时间起 YYYY-MM-DD(含当天)
  createdTo?: string; // 创建时间止 YYYY-MM-DD(含当天)
  developer?: string;
  page?: number;
  size?: number;
  order_by?: "update_time" | "create_time" | "sku";
  order_desc?: boolean;
}

// ────────────────────────────────────────────────────────────
// 本模块端点(只读)
// ────────────────────────────────────────────────────────────

export const fetchProducts = (params: ProductListParams = {}) =>
  http.request<ProductListOut>("get", "/api/product-ops/products", {
    params,
    timeout: LONG_TIMEOUT
  } as any);

export const fetchOptions = () =>
  http.request<OptionsOut>("get", "/api/product-ops/options", {
    timeout: LONG_TIMEOUT
  } as any);

/** AI 派生状态(给"全量平替"门户页:列表主数据走 listing /products,再叠加 AI 状态) */
export interface AiStateOverlay {
  aiStatus: string | null;
  aiLatestSetId: number | null;
  aiDecision: string | null;
  aiImagesOk: number | null;
  aiImagesTotal: number | null;
  aiVersion: number | null;
}

export interface AiStatesOut {
  states: Record<string, AiStateOverlay>;
}

/** 批量叠加 SKU 的 AI 状态(≤200);后端 POST /api/product-ops/ai/states */
export const fetchAiStates = (skus: string[]) =>
  http.request<AiStatesOut>("post", "/api/product-ops/ai/states", {
    data: { skus },
    timeout: LONG_TIMEOUT
  } as any);

// ────────────────────────────────────────────────────────────
// listing 模块写端点(同事维护;契约来源见文件头)
// ────────────────────────────────────────────────────────────

export type ArtworkStatus = "required" | "not_required" | "unset";

export interface ArtworkRequiredOut {
  ok: boolean;
  sku: string;
  artworkRequired: number | null;
  artworkRequiredSets: number | null;
  status: ArtworkStatus;
  imageCompletedSets: number;
  artworkImageSets: number;
}

export interface ArtworkRequiredBatchOut {
  ok: boolean;
  requested: number;
  updated: number;
  missing: string[];
  artworkRequired: number | null;
  artworkRequiredSets: number | null;
  status: ArtworkStatus;
  imageCompletedSets: number;
  artworkImageSets: number;
}

export const setArtworkRequired = (body: {
  sku: string;
  status: ArtworkStatus;
  note?: string;
}) =>
  http.request<ArtworkRequiredOut>("post", "/api/listing/artwork-required", {
    data: body,
    timeout: LONG_TIMEOUT
  } as any);

export const setArtworkRequiredBatch = (body: {
  skus: string[];
  status: ArtworkStatus;
}) => {
  if (body.skus.length > 500) {
    return Promise.reject(new Error("批量上限 500 个 SKU"));
  }
  return http.request<ArtworkRequiredBatchOut>(
    "post",
    "/api/listing/artwork-required-batch",
    { data: body, timeout: LONG_TIMEOUT } as any
  );
};

// ────────────────────────────────────────────────────────────
// product_ops AI 审图契约
// ────────────────────────────────────────────────────────────

export interface AiInputImage {
  base64: string;
  filename: string;
  slot?: string;
  hint?: string;
}

export interface AiGenerateIn {
  product_name?: string;
  dimensions?: string;
  competitor_url?: string | null;
  images?: AiInputImage[];
  /** 自有审定文案(可选):{seo_title, bullets[], highlights[]} — 图上文字用真实 listing 文案 */
  listing_copy?: Record<string, any> | null;
}

/** 风格重出入参:编辑 5 个风格锚点 + hint(analysis_en/roles 后端从 history 取) */
export interface AiRegenerateIn {
  metadata: Record<string, string>;
  hint?: string;
  listing_copy?: Record<string, any> | null;
}

export interface AiImageOut {
  role: string;
  ok: boolean;
  filename: string;
  size: number;
  error: string | null;
  url: string | null;
  /** 图床(Superbed)公网直链:有则前端直接 <img src> 原生加载(绕开 blob/后端重定向) */
  bedUrl?: string | null;
}

export interface AiImageSetOut {
  id: number;
  sku: string;
  version: number;
  drawdevHistoryId: number | null;
  source: "auto" | "manual" | string;
  status: string;
  decision:
    | "pending_review"
    | "accepted"
    | "sent_to_artwork"
    | "failed"
    | string;
  inputSnapshot: Record<string, any>;
  prompts: Array<Record<string, any>>;
  images: AiImageOut[];
  /** 5 个风格锚点(palette/lighting/material/style/product_name_en);仅最新套图填充,供「调整风格重出」预填 */
  metadata?: Record<string, any>;
  imagesOk: number;
  imagesTotal: number;
  decisionByName: string;
  decidedAt: string | null;
  errorMessage: string;
  createdAt: string | null;
  updatedAt: string | null;
}

export interface AiSkuStateOut {
  sku: string;
  status: string;
  latestSetId: number | null;
  seenAt: string | null;
  autoQueuedAt: string | null;
  autoStartedAt: string | null;
  autoFinishedAt: string | null;
  generationAttempts: number;
  lastError: string;
  lastErrorAt: string | null;
}

export interface AiSuggestedInputOut {
  productName: string;
  dimensions: string;
  mainImageUrl: string | null;
  competitorUrl: string | null;
  missing: string[];
}

export interface AiSkuOut {
  sku: string;
  state: AiSkuStateOut | null;
  latest: AiImageSetOut | null;
  suggestedInput: AiSuggestedInputOut | null;
  history: AiImageSetOut[];
}

export type AiDecision = "pending_review" | "accepted" | "sent_to_artwork";

export const fetchSkuAi = (sku: string) =>
  http.request<AiSkuOut>(
    "get",
    `/api/product-ops/ai/sku/${encodeURIComponent(sku)}`,
    {
      timeout: LONG_TIMEOUT
    } as any
  );

export const decideSkuAi = (sku: string, decision: AiDecision) =>
  http.request<AiImageSetOut>(
    "post",
    `/api/product-ops/ai/sku/${encodeURIComponent(sku)}/decision`,
    {
      data: { decision },
      timeout: LONG_TIMEOUT
    } as any
  );

/** 单张重绘(蒙版 inpainting):只换某 role 那一张,返回更新后的套图。image 不传则后端读当前图。 */
export const editSkuImage = (
  sku: string,
  body: {
    image_set_id: number;
    role: string;
    prompt: string;
    image?: { base64: string; filename: string };
    mask?: { base64: string; filename: string };
    quality?: string;
  }
) =>
  http.request<AiImageSetOut>(
    "post",
    `/api/product-ops/ai/sku/${encodeURIComponent(sku)}/edit-image`,
    { data: body, timeout: 320_000 } as any
  );

/** 补尺寸图(单张):运营手填真实尺寸 → 上游 /dimension-image 出 1 张 dimension_chart,合并进当前套图。 */
export const dimensionImageSku = (
  sku: string,
  body: { dimensions: string; image_set_id?: number; product_name?: string }
) =>
  http.request<AiImageSetOut>(
    "post",
    `/api/product-ops/ai/sku/${encodeURIComponent(sku)}/dimension-image`,
    { data: body, timeout: 320_000 } as any
  );

/** 美工名字 → 飞书直达链接(聊天窗 open_id 优先,降级联系人卡片);查不到 url 为空 */
export interface DesignerContactOut {
  designer: string;
  userId: string | null;
  openId: string | null;
  url: string | null;
}
export const fetchDesignerContact = (designer: string) =>
  http.request<DesignerContactOut>(
    "get",
    "/api/listing/artwork-designer-contact",
    {
      params: { designer },
      timeout: LONG_TIMEOUT
    } as any
  );

export type ProductOpsGenerateEvent =
  | { type: "queued"; jobId?: number; source?: string; position?: number }
  | { type: "stage"; stage: string }
  | { type: "progress"; phase: "prompts" | "images"; event: any }
  | { type: "persisted"; imageSet: AiImageSetOut }
  | { type: "warning"; message: string }
  | { type: "error"; error_type?: string; message: string; user_hint?: string }
  | { type: "done" };

export interface ProductOpsStreamController {
  abort: () => void;
  done: Promise<void>;
}

/** 共享:POST 一个 NDJSON 流式端点,逐行把事件回调出去。generate / regenerate 复用。 */
function consumeNdjsonStream(
  path: string,
  body: any,
  onEvent: (ev: ProductOpsGenerateEvent) => void
): ProductOpsStreamController {
  const ac = new AbortController();
  const token = getToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/x-ndjson"
  };
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);

  const done = (async () => {
    let resp: Response;
    try {
      resp = await fetch(path, {
        method: "POST",
        headers,
        body: JSON.stringify(body),
        signal: ac.signal
      });
    } catch (e: any) {
      if (e?.name === "AbortError") return;
      onEvent({ type: "error", message: e?.message || "网络不可达" });
      onEvent({ type: "done" });
      return;
    }

    if (!resp.ok) {
      try {
        const err = await resp.json();
        onEvent({
          type: "error",
          error_type: err.error_type || `HTTP_${resp.status}`,
          message: err.detail || err.message || "请求失败"
        });
      } catch {
        onEvent({
          type: "error",
          error_type: `HTTP_${resp.status}`,
          message: "请求失败"
        });
      }
      onEvent({ type: "done" });
      return;
    }

    const reader = resp.body?.getReader();
    if (!reader) {
      onEvent({
        type: "error",
        error_type: "NO_STREAM",
        message: "浏览器不支持流式读取"
      });
      onEvent({ type: "done" });
      return;
    }
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    try {
      while (true) {
        const { done: ended, value } = await reader.read();
        if (ended) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() || "";
        for (const raw of lines) {
          const line = raw.trim();
          if (!line) continue;
          try {
            const ev = JSON.parse(line) as ProductOpsGenerateEvent;
            onEvent(ev);
            if (ev.type === "done") return;
          } catch {
            // 跳过坏行,后端日志会记录真实错误
          }
        }
      }
    } finally {
      try {
        reader.releaseLock();
      } catch {
        /* ignore */
      }
    }
    onEvent({ type: "done" });
  })();

  return { abort: () => ac.abort(), done };
}

/** 手动作图 / 重跑:流式出图(prompts → images) */
export function generateSkuAiStream(
  sku: string,
  body: AiGenerateIn,
  onEvent: (ev: ProductOpsGenerateEvent) => void
): ProductOpsStreamController {
  return consumeNdjsonStream(
    `/api/product-ops/ai/sku/${encodeURIComponent(sku)}/generate`,
    body,
    onEvent
  );
}

/** 风格重出:改 5 个风格锚点 + hint,复用同套图位重出新版套图(regenerate → images) */
export function regenerateSkuAiStream(
  sku: string,
  body: AiRegenerateIn,
  onEvent: (ev: ProductOpsGenerateEvent) => void
): ProductOpsStreamController {
  return consumeNdjsonStream(
    `/api/product-ops/ai/sku/${encodeURIComponent(sku)}/regenerate`,
    body,
    onEvent
  );
}

// ───────── Listing 文案 manual 覆盖层(审图台 prepare 显示+编辑) ─────────

export interface ListingCopyOut {
  title: string;
  bullets: string[];
  highlights: string[];
  overridden: boolean; // 是否运营覆盖(否则飞书原文)
  feishu: { title?: string; bullets?: string[]; highlights?: string[] };
}

/** 有效文案(manual 覆盖优先,否则飞书镜像)+ 是否覆盖 + 飞书原文 */
export const fetchListingCopy = (sku: string) =>
  http.request<ListingCopyOut>(
    "get",
    `/api/product-ops/ai/sku/${encodeURIComponent(sku)}/listing-copy`,
    { timeout: LONG_TIMEOUT } as any
  );

/** 保存运营覆盖(写 manual 版本);后端 owner 校验 */
export const saveListingCopy = (
  sku: string,
  body: { title: string; bullets: string[]; highlights: string[] }
) =>
  http.request<ListingCopyOut>(
    "put",
    `/api/product-ops/ai/sku/${encodeURIComponent(sku)}/listing-copy`,
    { data: body, timeout: LONG_TIMEOUT } as any
  );

/** 恢复飞书原文(manual 版本下线) */
export const restoreListingCopy = (sku: string) =>
  http.request<ListingCopyOut>(
    "delete",
    `/api/product-ops/ai/sku/${encodeURIComponent(sku)}/listing-copy`,
    { timeout: LONG_TIMEOUT } as any
  );

export async function loadProductOpsAiImageBlob(url: string): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const resp = await fetch(url, { headers, cache: "no-store" });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}
