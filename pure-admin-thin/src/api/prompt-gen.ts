/**
 * Prompt 生成 — 后端代理 Draw Analyze API(2026-05 改造为 NDJSON 流式)。
 *
 * 端点:
 *   POST /api/prompt-gen/analyze   NDJSON 流 — analysis_cn → analysis_en →
 *                                  angle_plan → 5×image_prompt → warning? →
 *                                  persisted → done
 *   GET  /api/prompt-gen/history              分页列表(同步 JSON)
 *   GET  /api/prompt-gen/history/:id          单条详情
 *   GET  /api/prompt-gen/history/:id/image    图二进制(鉴权)
 *   DEL  /api/prompt-gen/history/:id          删除一条(本人或 admin)
 */
import { http } from "@/utils/http";
import { getToken, formatToken } from "@/utils/auth";

// ────────────────────────────────────────────────────────────────────────────
// 数据结构
// ────────────────────────────────────────────────────────────────────────────

export interface Angle {
  key: string;
  /** 英文短标题(内部 / 调用方用) */
  label: string;
  /** 中文短标题 — 前端展示主推 (老记录可能空,fallback 到 label) */
  label_cn?: string;
  /** 英文 1-2 句描述(内部喂给 writer LLM 用) */
  description: string;
  /** 中文 1-2 句描述 — 前端展示主推 (老记录可能空,fallback 到 description) */
  description_cn?: string;
  /** 中文 1 句话:为什么这个产品需要这张图(本来就是中文) */
  rationale: string;
  source: "canonical" | "custom" | string;
}

export interface ImagePromptResult {
  key: string;
  ok: boolean;
  /** 英文 prompt — 喂给下游 GPT Image 2 */
  prompt: string;
  /** 中文译版 — 给中文用户读懂 (老记录可能空,fallback 到 prompt) */
  prompt_cn?: string;
  error: string | null;
}

export interface HistoryRow {
  id: number;
  uploader_id: number;
  uploader_name: string;
  product_name: string;
  image_filename: string;
  image_size_bytes: number;
  analysis_cn: string;
  analysis_en: string;
  /** 新 API:5 个动态视角元数据(老记录为 []) */
  angles: Angle[];
  /** 新 API:5 段 GPT Image 2 prompt 结果,按 key 跟 angles 对应(老记录为 []) */
  prompts: ImagePromptResult[];
  /** 老 API 留存的单段 Nano Banana prompt(新记录为 "") */
  nano_banana_prompt: string;
  /** angles/prompts 都空 + nano_banana_prompt 非空 → 老记录 */
  is_legacy: boolean;
  warnings: string[];
  latency_ms: number;
  created_at: string;
}

export interface HistoryListResponse {
  items: HistoryRow[];
  total: number;
  limit: number;
  offset: number;
}

// ────────────────────────────────────────────────────────────────────────────
// NDJSON 流式事件
// ────────────────────────────────────────────────────────────────────────────

export type StreamEvent =
  | { type: "analysis_cn"; text: string }
  | { type: "analysis_en"; text: string }
  | { type: "angle_plan"; angles: Angle[] }
  | {
      type: "image_prompt";
      key: string;
      label?: string;
      label_cn?: string;
      description?: string;
      description_cn?: string;
      rationale?: string;
      source?: string;
      ok: boolean;
      prompt: string;
      prompt_cn?: string;
      error: string | null;
    }
  | { type: "warning"; message: string }
  | { type: "error"; error_type: string; message: string; user_hint?: string }
  | { type: "persisted"; history: HistoryRow }
  | { type: "done" };

export interface AnalyzeRequest {
  product_name: string;
  image: { base64: string; filename: string };
}

export interface PromptImagePayload {
  base64: string;
  filename: string;
}

// ────────────────────────────────────────────────────────────────────────────
// 流式 analyze — fetch + ReadableStream + NDJSON 解析
// ────────────────────────────────────────────────────────────────────────────

/**
 * 调用 /api/prompt-gen/analyze 并逐行解析 NDJSON,把每个事件推给 onEvent。
 *
 * 用法:
 *   const ctl = await analyzeStream(body, (ev) => { switch (ev.type) { ... } });
 *   // 需要中途取消:ctl.abort();
 *
 * 返回的 controller 可用来 abort(用户切页 / 重新生成)。
 * resolve 时机:看到 type==='done' 或上游中断。
 */
export interface AnalyzeStreamController {
  abort: () => void;
  /** 流结束后 resolve(看到 done 或被 abort) */
  done: Promise<void>;
}

/**
 * 通用 NDJSON 流式读取 — fetch + ReadableStream 逐行 JSON.parse,每个事件推给 onEvent。
 * analyze / analyze-dev 共用同一套流式经验:
 *   - 鉴权:带 Authorization: Bearer <accessToken>
 *   - 4xx 非流式 JSON(流还没开始):翻成 error 事件 + done
 *   - 200 流:逐行解析,看到 type==='done' 即 return
 *   - abort:用户切页 / 重新生成时调 ctl.abort()
 *
 * 泛型 E 是该端点的事件联合类型(StreamEvent / MegaStreamEvent)。内部统一以
 * 鸭子类型 {type,...} 处理,合成的 error/done 事件 cast 成 E 推出去。
 */
function streamNdjson<E>(
  url: string,
  body: unknown,
  onEvent: (ev: E) => void
): AnalyzeStreamController {
  const ac = new AbortController();
  const token = getToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/x-ndjson"
  };
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);

  const emit = onEvent as (ev: any) => void;

  const done = (async () => {
    let resp: Response;
    try {
      resp = await fetch(url, {
        method: "POST",
        headers,
        body: JSON.stringify(body),
        signal: ac.signal
      });
    } catch (e: any) {
      if (e?.name === "AbortError") return;
      emit({
        type: "error",
        error_type: "NETWORK_ERROR",
        message: e?.message || "网络不可达"
      });
      emit({ type: "done" });
      return;
    }

    // 校验错误 — 4xx 非流式 JSON
    if (!resp.ok) {
      try {
        const err = await resp.json();
        emit({
          type: "error",
          error_type: err.error_type || "HTTP_" + resp.status,
          message: err.message || JSON.stringify(err.errors || err)
        });
      } catch {
        emit({
          type: "error",
          error_type: "HTTP_" + resp.status,
          message: `请求失败: ${resp.status}`
        });
      }
      emit({ type: "done" });
      return;
    }

    const reader = resp.body?.getReader();
    if (!reader) {
      emit({
        type: "error",
        error_type: "NO_STREAM",
        message: "浏览器不支持流式读取"
      });
      emit({ type: "done" });
      return;
    }

    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    try {
      while (true) {
        const { done: streamDone, value } = await reader.read();
        if (streamDone) break;
        buffer += decoder.decode(value, { stream: true });
        let nl: number;
        while ((nl = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, nl).trim();
          buffer = buffer.slice(nl + 1);
          if (!line) continue;
          let ev: any = null;
          try {
            ev = JSON.parse(line);
          } catch {
            continue;
          }
          if (ev) {
            emit(ev);
            if (ev.type === "done") return;
          }
        }
      }
    } catch (e: any) {
      if (e?.name === "AbortError") return;
      emit({
        type: "error",
        error_type: "STREAM_READ_ERROR",
        message: e?.message || "读取流失败"
      });
      emit({ type: "done" });
    }
  })();

  return { abort: () => ac.abort(), done };
}

export function analyzeStream(
  body: AnalyzeRequest,
  onEvent: (ev: StreamEvent) => void
): AnalyzeStreamController {
  return streamNdjson<StreamEvent>("/api/prompt-gen/analyze", body, onEvent);
}

// ────────────────────────────────────────────────────────────────────────────
// 同步端点(列表 / 详情 / 删除 / 图片)
// ────────────────────────────────────────────────────────────────────────────

export const listHistory = (params: {
  limit?: number;
  offset?: number;
  q?: string;
  mine?: 0 | 1;
}) =>
  http.request<HistoryListResponse>("get", "/api/prompt-gen/history", {
    params
  });

export const fetchHistory = (id: number) =>
  http.request<HistoryRow>("get", `/api/prompt-gen/history/${id}`);

export const deleteHistory = (id: number) =>
  http.request<{ success: boolean }>("delete", `/api/prompt-gen/history/${id}`);

/**
 * 图片走鉴权端点,需要 Authorization 头 → 必须 fetch + blob.
 */
export async function loadImageBlob(
  id: number,
  thumbnail = false,
  signal?: AbortSignal
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const resp = await fetch(
    `/api/prompt-gen/history/${id}/image${thumbnail ? "?size=thumb" : ""}`,
    { headers, signal }
  );
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

// ────────────────────────────────────────────────────────────────────────────
// 单角度刷新(/regenerate) — 同步 JSON,不流式
// ────────────────────────────────────────────────────────────────────────────

export interface RegenerateRequest {
  product_name: string;
  analysis_cn: string;
  /** 完整 angle 对象 — 可原样转发 /analyze 给的 image_prompt;后端 extra=ignore 会丢多余字段 */
  angle: Angle;
  /** 方向提示,≤200 字符;留空 / null 等价 */
  hint?: string | null;
}

export interface RegenerateResponse {
  ok: boolean;
  /** 原样回传请求里的 angle.key */
  key: string;
  /** 新版英文 prompt — 喂给 GPT Image 2 */
  prompt: string;
  /** 新版中文译版 — 给中文用户看;偶尔会空(warnings 里会有 prompt_cn_missing) */
  prompt_cn: string;
  /** 软警告数组 */
  warnings: string[];
}

/**
 * 单角度刷新 — 服务端用 temperature=0.7 重跑 writer LLM(~3-5s)。
 * 同样输入每次结果都不同(随机性来自温度)。
 *
 * timeout: 60s — 全局 axios 默认 10s 太短(LLM 慢一点就超),这里单独放宽。
 *   后端 UPSTREAM_TIMEOUT_S = 120s 兜底,所以 60s 也是合理上限。
 *
 * 失败:
 *   - 400 VALIDATION_ERROR — 字段不合规
 *   - 502 PROMPT_ERROR     — writer LLM 这次完全挂了,建议自动重试 1 次
 */
export const regeneratePrompt = (data: RegenerateRequest) =>
  http.request<RegenerateResponse>("post", "/api/prompt-gen/regenerate", {
    data,
    timeout: 60000
  });

// ────────────────────────────────────────────────────────────────────────────
// 整图 mega prompt(analyze-dev) — POST /api/prompt-gen/analyze-dev
//   上传产品图 + 名 + 尺寸(+ 可选竞品 URL)→ NDJSON 流式:
//     analysis_en → analysis_cn → competitor? → megaprompt → megaprompt_cn → done
//   一段英文 mega prompt 粘进 ChatGPT Image 2 一次出 6 张统一图。后端透传上游, 不持久化。
// ────────────────────────────────────────────────────────────────────────────

export interface MegaPromptMetadata {
  /** composer 选定的 2-3 个色调(英文) */
  palette_hint: string;
  /** composer 选定的光线措辞(英文) */
  lighting_hint: string;
  /** composer 选定的 1-3 个材质特征(英文) */
  material_hint: string;
  /** composer 选定的风格锚点(英文) */
  style_anchor: string;
  /** 产品名的英文形态(展示标题用) */
  product_name_en: string;
}

/** 单条整套出图历史 — 列表 / 详情 / persisted 事件共用(镜像后端 MegaHistoryRow)。 */
export interface MegaHistoryRow {
  id: number;
  uploader_id: number;
  uploader_name: string;
  product_name: string;
  dimensions: string;
  image_filename: string;
  image_size_bytes: number;
  analysis_cn: string;
  analysis_en: string;
  /** 核心:粘 ChatGPT Image 2 的英文 mega prompt */
  megaprompt_en: string;
  /** 中文审阅镜像 */
  megaprompt_cn: string;
  metadata: MegaPromptMetadata;
  competitor_url: string | null;
  competitor_insights: string;
  competitor_insights_cn: string;
  latency_ms: number;
  created_at: string;
}

export interface MegaHistoryListResponse {
  items: MegaHistoryRow[];
  total: number;
  limit: number;
  offset: number;
}

export interface AnalyzeDevRequest {
  product_name: string;
  /** 产品尺寸, 自由文本(如 长 50cm 宽 25cm 高 30cm) */
  dimensions: string;
  image: { base64: string; filename: string };
  /** 竞品 Amazon 链接或 ASIN, 可选;抓取失败不阻断主流程 */
  competitor_url?: string;
}

/**
 * analyze-dev NDJSON 流式事件(透传上游, 见 draw analyze-dev-api 文档 §3.2)。
 *
 * 顺序保证:analysis_en 第一、megaprompt 一定早于其 megaprompt_cn 镜像、done 最后。
 * analysis_cn 与 composer 并发,翻完即发,不保证排在 megaprompt 之前 — 按 type 分发,
 * 别按行号假设。中文镜像(megaprompt_cn / metadata_cn / competitor_insights_cn)软失败时
 * 回退空串,前端遇空中文应回退展示英文。
 */
export type MegaStreamEvent =
  | { type: "analysis_en"; text: string }
  | { type: "analysis_cn"; text: string }
  | {
      type: "competitor";
      ok: boolean;
      title?: string;
      bullets?: number;
      chars?: number;
    }
  | {
      type: "megaprompt";
      megaprompt_en: string;
      metadata: MegaPromptMetadata;
      competitor_insights?: string;
    }
  | {
      type: "megaprompt_cn";
      megaprompt_cn: string;
      metadata_cn?: MegaPromptMetadata;
      competitor_insights_cn?: string;
    }
  | { type: "persisted"; history: MegaHistoryRow }
  | { type: "error"; error_type: string; message: string; user_hint?: string }
  | { type: "done" };

/**
 * 整图 mega prompt 流式调用 — 复用 analyze 的 streamNdjson 经验。
 *
 * 事件渐进到达:analysis_en(~10s)→ analysis_cn(并发)→ competitor?(仅传 url)→
 * megaprompt(英文核心, 到了就能复制)→ megaprompt_cn(中文镜像)→ done。
 * 失败走流内 error 事件:
 *   - ANALYZE_ERROR — 图片识别失败, 让用户换图, 不自动重试
 *   - PROMPT_ERROR / INTERNAL_ERROR / UPSTREAM_* — 可重试
 *   - BAD_BASE64 / PAYLOAD_TOO_LARGE / VALIDATION_ERROR — 客户端错, 不重试
 *
 * 返回 controller:ctl.abort() 取消(切页 / 重新生成);ctl.done 流结束时 resolve。
 */
export function analyzeDevStream(
  body: AnalyzeDevRequest,
  onEvent: (ev: MegaStreamEvent) => void
): AnalyzeStreamController {
  return streamNdjson<MegaStreamEvent>(
    "/api/prompt-gen/analyze-dev",
    body,
    onEvent
  );
}

// ────────────────────────────────────────────────────────────────────────────
// 整套出图历史(mega-history) — 跟「分析」历史(/history)物理隔离
//   收录来源:/analyze-dev 成功生成自动落库。
// ────────────────────────────────────────────────────────────────────────────

export const listMegaHistory = (params: {
  limit?: number;
  offset?: number;
  q?: string;
  mine?: 0 | 1;
}) =>
  http.request<MegaHistoryListResponse>("get", "/api/prompt-gen/mega-history", {
    params
  });

export const fetchMegaHistory = (id: number) =>
  http.request<MegaHistoryRow>("get", `/api/prompt-gen/mega-history/${id}`);

export const deleteMegaHistory = (id: number) =>
  http.request<{ success: boolean }>(
    "delete",
    `/api/prompt-gen/mega-history/${id}`
  );

/** 整套出图历史图片 — 鉴权端点,fetch + blob(同 loadImageBlob)。 */
export async function loadMegaImageBlob(
  id: number,
  thumbnail = false,
  signal?: AbortSignal
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const resp = await fetch(
    `/api/prompt-gen/mega-history/${id}/image${thumbnail ? "?size=thumb" : ""}`,
    { headers, signal }
  );
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

// ────────────────────────────────────────────────────────────────────────────
// 整图 mega prompt 重生成(analyze-dev/regenerate) — POST /api/prompt-gen/mega-regenerate
//   编辑 5 个风格旋钮 + 一句 hint,只重跑上游 composer 重写整段 mega prompt(同步, ~40-60s)。
//   不重跑 vision / 不重传图 / 不涉及竞品。成功后后端覆盖式更新该 history 行并回显 history。
// ────────────────────────────────────────────────────────────────────────────

export interface MegaRegenerateRequest {
  product_name: string;
  dimensions: string;
  /** 主端点返回的 analysis_en 原样回传(英文,不是 CN) */
  analysis_en: string;
  /** 5 个风格旋钮,全部回传(改过的 + 没改的) */
  metadata: MegaPromptMetadata;
  /** 自由指令,≤300 字符;留空 / null 等价 */
  hint?: string | null;
  /** 待覆盖的 mega-history 行 id */
  history_id: number;
}

export interface MegaRegenerateResponse {
  ok: boolean;
  megaprompt_en: string;
  megaprompt_cn: string;
  metadata: MegaPromptMetadata;
  metadata_cn: MegaPromptMetadata;
  warnings: string[];
  /** 覆盖落库成功后回显的刷新行(失败 / 未落库时缺省) */
  history?: MegaHistoryRow;
}

/**
 * 整图 mega prompt 重生成 — 同步 JSON,不流式。
 *
 * 上游只重跑 composer(~40-60s),所以 timeout 放到 95s(≥ 上游 90s 建议;
 * 后端 UPSTREAM_TIMEOUT_S=120 兜底)。每次哪怕同样输入也可能不同(temperature=0.3)。
 *
 * 失败:
 *   - 400 VALIDATION_ERROR — 字段不合规
 *   - 403 — 非本人 / 管理员不能覆盖该记录
 *   - 404 — history_id 不存在(可能已删)
 *   - 502 PROMPT_ERROR     — composer 这次没过,建议让用户点重试
 */
export const regenerateMegaPrompt = (data: MegaRegenerateRequest) =>
  http.request<MegaRegenerateResponse>(
    "post",
    "/api/prompt-gen/mega-regenerate",
    {
      data,
      timeout: 95000
    }
  );

// ────────────────────────────────────────────────────────────────────────────
// 套图直出(draw-dev,两步出图) — 跟 analyze / mega 物理隔离
//   第一步 POST /api/prompt-gen/draw-dev/prompts  图+名+尺寸 → N 段角色 prompt(默认 9,可变;NDJSON 流)
//   第二步 POST /api/prompt-gen/draw-dev/images   N 段 prompt+图 → N 张图(NDJSON 流,落库)
//   历史 GET/DELETE /api/prompt-gen/drawdev-history*;图片走鉴权 blob 端点。
// ────────────────────────────────────────────────────────────────────────────

/** 单段角色 prompt(role 是上游任意 variant_id,prompt_en 英文出图 prompt)。 */
export interface DrawDevRole {
  role: string;
  prompt_en: string;
}

/**
 * variant_id(role)→ 中文标签。上游数量/角色可变(默认 9),已知 variant_id 给精确标签,
 * 未命中按 family 前缀兜底,再不行 prettify(下划线转空格)。新增上游 variant 时只补此表。
 */
const DRAWDEV_ROLE_LABELS: Record<string, string> = {
  hero_white: "主图 · 纯白底",
  dimension_chart: "尺寸标注图",
  icon_usecase: "图标 · 使用场景",
  close_detail: "细节特写",
  close_detail_scene: "细节特写", // 旧合同兼容键
  close_detail_back: "细节 · 背面",
  close_detail_macro: "细节 · 微距",
  wide_scene: "全景场景", // 旧合同兼容键
  wide_scene_a_text: "场景 A · 带字",
  wide_scene_a_clean: "场景 A · 无字",
  wide_scene_b: "场景 B",
  multi_scene_grid: "多场景拼图",
  packaging: "包装图",
  sku_comparison: "规格对比"
};
export function drawDevRoleLabel(role: string): string {
  if (!role) return "";
  if (DRAWDEV_ROLE_LABELS[role]) return DRAWDEV_ROLE_LABELS[role];
  if (role.startsWith("hero")) return "主图";
  if (role.startsWith("dimension")) return "尺寸标注图";
  if (role.startsWith("icon")) return "图标 · 使用场景";
  if (role.startsWith("close_detail")) return "细节特写";
  if (role.startsWith("wide_scene")) return "全景场景";
  if (role.startsWith("multi_scene")) return "多场景拼图";
  if (role.startsWith("packaging")) return "包装图";
  if (role.startsWith("sku_comparison")) return "规格对比";
  return role.replace(/_/g, " ");
}

/** 单角色产出图(出参 + 审计元数据)。 */
export interface DrawDevImageItem {
  role: string;
  ok: boolean;
  filename: string;
  size: number;
  error?: string | null;
  path?: string;
  upstream_url?: string;
  proxy_url?: string;
  attempts?: number | null;
  upstream_filename?: string;
  download_error?: string | null;
}

export interface DrawDevImagePayload extends PromptImagePayload {
  slot?: string;
  hint?: string;
}

/** 第一步入参 — 仅使用主图;images 为旧调用兼容,后端只取第 1 张。 */
export interface DrawDevPromptsRequest {
  product_name: string;
  dimensions: string;
  image?: DrawDevImagePayload;
  images?: DrawDevImagePayload[];
  competitor_url?: string;
}

/** 第二步落库专用上下文 — 第一步聚合到的内容原样回传,后端只用于落库,不转发上游。 */
export interface DrawDevPersistContext {
  product_name: string;
  dimensions: string;
  analysis_en: string;
  analysis_cn: string;
  metadata: MegaPromptMetadata;
  competitor_url?: string | null;
  competitor_insights: string;
  competitor_insights_cn: string;
}

/** 第二步入参 — 主图 + 全量参考图 + 每图 hint + N 段(可编辑过的)prompt + 落库上下文。 */
export interface DrawDevImagesRequest {
  image?: DrawDevImagePayload;
  images?: DrawDevImagePayload[];
  prompts: DrawDevRole[];
  context: DrawDevPersistContext;
}

/** 套图直出历史里的输入图元数据。 */
export interface DrawDevInputImageItem {
  slot: string;
  filename: string;
  path: string;
  size: number;
  hint: string;
}

export interface DrawDevInputSnapshot {
  product_name: string;
  dimensions: string;
  competitor_url: string | null;
  workflow?: string;
  vnext_project_id?: string;
  images: DrawDevInputImageItem[];
}

/** 单条套图直出历史 — 列表 / 详情 / persisted 事件共用(镜像后端 DrawDevHistoryRow)。 */
export interface DrawDevHistoryRow {
  id: number;
  uploader_id: number;
  uploader_name: string;
  product_name: string;
  dimensions: string;
  image_filename: string;
  image_size_bytes: number;
  input_images: DrawDevInputImageItem[];
  input_snapshot: DrawDevInputSnapshot;
  analysis_cn: string;
  analysis_en: string;
  /** 实际送第二步的 N 段角色 prompt(默认 9,可变;可能被编辑过) */
  prompts: DrawDevRole[];
  /** N 张产出图的产出情况(失败角色 ok=false 带 error) */
  images: DrawDevImageItem[];
  metadata: MegaPromptMetadata;
  competitor_url: string | null;
  competitor_insights: string;
  competitor_insights_cn: string;
  /** 成功张数 / 角色总数 — grid 直接显示「5/6 图」 */
  images_ok: number;
  images_total: number;
  batch_id: string;
  latency_ms: number;
  created_at: string;
}

export interface DrawDevHistoryListResponse {
  items: DrawDevHistoryRow[];
  total: number;
  limit: number;
  offset: number;
}

/**
 * 第一步 NDJSON 事件(透传上游 /api/v1/draw-dev/prompts,见 draw draw-dev-api 文档 §2.2)。
 * 顺序:analysis_en 第一 → prompts 必早于其 metadata_cn 镜像 → done 最后;
 * analysis_cn / competitor 完成即发,不严格定序 —— 按 type 分发,别按行号假设。
 */
export type DrawDevPromptsEvent =
  | { type: "analysis_en"; text: string }
  | { type: "analysis_cn"; text: string }
  | {
      type: "competitor";
      ok: boolean;
      title?: string;
      bullets?: number;
      chars?: number;
    }
  | {
      type: "prompts";
      prompts: DrawDevRole[];
      metadata: MegaPromptMetadata;
      competitor_insights?: string;
    }
  | {
      type: "metadata_cn";
      metadata_cn?: MegaPromptMetadata;
      competitor_insights_cn?: string;
    }
  | { type: "error"; error_type: string; message: string; user_hint?: string }
  | { type: "done" };

/**
 * 第二步 NDJSON 事件(透传上游 /api/v1/draw-dev/images + 后端补 persisted)。
 * image.url 已被后端改写成 /api/prompt-gen/draw-dev/file/...(鉴权代理),用
 * loadDrawDevLiveBlob 拉 blob 显示。某张失败 ok=false 不影响其余;出≥1 张图落库后补 persisted。
 */
export type DrawDevImagesEvent =
  | { type: "start"; batch_id: string; count: number }
  | {
      type: "image";
      role: string;
      ok: boolean;
      url?: string;
      attempts?: number;
      error?: string | null;
    }
  | { type: "persisted"; history: DrawDevHistoryRow }
  | { type: "warning"; message: string }
  | { type: "error"; error_type: string; message: string; user_hint?: string }
  | {
      type: "done";
      batch_id?: string;
      ok?: number;
      total?: number;
      download_all_url?: string;
    };

/**
 * 套图直出 第一步 — 出 N 段角色 prompt(默认 9,可变)。复用 analyze 的 streamNdjson 经验。
 * ctl.abort() 取消;ctl.done 流结束 resolve。失败走流内 error 事件(同 analyze-dev)。
 */
export interface PromptGenJobEnqueued {
  id: number;
  job_type: string;
  status: string;
  position: number;
}

export interface PromptGenJobStatus<E> {
  id: number;
  job_type: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  position: number;
  events: E[];
  error_message?: string;
}

export type DrawDevFullJobStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled";

export interface DrawDevSourceInspectionPreviewItem {
  source_number: number;
  label: string;
  facts: Array<{ label: string; value: string }>;
  uncertainties: string[];
}

export interface DrawDevProgressPreview {
  kind: "source_inspections";
  items: DrawDevSourceInspectionPreviewItem[];
}

export interface DrawDevJobProgress {
  stage: string;
  current: number;
  total: number;
  message: string;
  updated_at?: string;
  stage_started_at?: string;
  observed_at?: string;
  preview?: DrawDevProgressPreview | null;
}

export interface DrawDevFullJobSummary {
  id: number;
  job_type: "drawdev_full" | string;
  display_name: string;
  engine: "legacy" | "vnext";
  status: DrawDevFullJobStatus;
  phase:
    | "queued"
    | "prompts"
    | "images"
    | "persisting"
    | "completed"
    | "failed"
    | string;
  outcome: "" | "full" | "partial";
  position: number;
  ahead_count: number;
  queued_for_seconds: number;
  execution_elapsed_seconds: number;
  images_ok: number;
  images_total: number;
  result_history_id?: number | null;
  error_message: string;
  progress?: DrawDevJobProgress | null;
  created_at?: string | null;
  started_at?: string | null;
  deadline_at?: string | null;
  finished_at?: string | null;
  notification_read_at?: string | null;
}

export interface DrawDevJobInputImage {
  slot: string;
  filename: string;
  size: number;
  hint: string;
  url: string;
}

export interface DrawDevJobInputSnapshot {
  product_name: string;
  dimensions: string;
  competitor_url?: string | null;
  workflow?: string;
  vnext_project_id?: string;
  images: DrawDevJobInputImage[];
}

export type DrawDevJobProgressEvent =
  | { type: "phase"; seq: number; phase: string }
  | ({ type: "progress"; seq: number } & DrawDevJobProgress)
  | { type: "analysis_en" | "analysis_cn"; seq: number; text: string }
  | {
      type: "competitor";
      seq: number;
      ok: boolean;
      title?: string;
      bullets?: number;
      chars?: number;
    }
  | {
      type: "prompts";
      seq: number;
      prompts: DrawDevRole[];
      metadata: Partial<MegaPromptMetadata>;
      competitor_insights?: string;
    }
  | {
      type: "metadata_cn";
      seq: number;
      metadata_cn?: Partial<MegaPromptMetadata>;
      competitor_insights_cn?: string;
    }
  | {
      type: "image";
      seq: number;
      role: string;
      ok: boolean;
      url?: string;
      attempts?: number;
      error?: string;
    }
  | { type: "error"; seq: number; error_type: string; message: string }
  | { type: "persisted" | "done"; seq: number };

export interface DrawDevFullJobDetail
  extends Omit<
    DrawDevFullJobSummary,
    "queued_for_seconds" | "execution_elapsed_seconds"
  > {
  queued_for_seconds?: number;
  execution_elapsed_seconds?: number;
  events: DrawDevJobProgressEvent[];
  input_snapshot: DrawDevJobInputSnapshot;
  attempts: number;
}

export interface DrawDevJobListResponse {
  items: DrawDevFullJobSummary[];
  total: number;
  active_count: number;
  limit: number;
  offset: number;
}

export interface DrawDevFullJobEnqueued extends DrawDevFullJobSummary {
  created: boolean;
}

export interface DrawDevFullJobRequest extends DrawDevPromptsRequest {
  request_key: string;
  engine?: "legacy" | "vnext";
}

export const fetchDrawDevCapabilities = () =>
  http.request<{ vnext_available: boolean }>(
    "get",
    "/api/prompt-gen/jobs/draw-dev/capabilities"
  );

export const enqueueDrawDevFullJob = (data: DrawDevFullJobRequest) =>
  http.request<DrawDevFullJobEnqueued>(
    "post",
    "/api/prompt-gen/jobs/draw-dev/full",
    { data, timeout: 30000 }
  );

export interface DrawDevJobListParams {
  view?: "recent" | "all";
  /** legacy=「套图直出」/ vnext=「套图直出 测试版」;不传=两边都要 */
  engine?: "legacy" | "vnext";
  limit?: number;
  offset?: number;
}

export function listMyDrawDevJobs(
  params?: DrawDevJobListParams
): Promise<DrawDevJobListResponse>;
/** @deprecated Pass `{ limit }`; retained for existing callers. */
export function listMyDrawDevJobs(
  limit: number
): Promise<DrawDevJobListResponse>;
export function listMyDrawDevJobs(
  params: DrawDevJobListParams | number = {}
): Promise<DrawDevJobListResponse> {
  const requestParams = typeof params === "number" ? { limit: params } : params;
  return http.request<DrawDevJobListResponse>(
    "get",
    "/api/prompt-gen/jobs/mine",
    { params: requestParams, timeout: 30000 }
  );
}

export const fetchDrawDevJob = (
  jobId: number,
  signal?: AbortSignal,
  restore = false
) =>
  http.request<DrawDevFullJobDetail>("get", `/api/prompt-gen/jobs/${jobId}`, {
    params: restore ? { restore: 1 } : undefined,
    signal,
    timeout: 30000
  });

export const cancelDrawDevJob = (jobId: number) =>
  http.request<{ success: boolean; job: DrawDevFullJobSummary }>(
    "post",
    `/api/prompt-gen/jobs/${jobId}/cancel`
  );

export const dismissDrawDevJob = (jobId: number) =>
  http.request<{ success: boolean; cleanup_pending: boolean }>(
    "post",
    `/api/prompt-gen/jobs/${jobId}/dismiss`
  );

async function loadAuthenticatedDrawDevTaskBlob(
  url: string,
  signal?: AbortSignal
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const response = await fetch(url, { headers, signal, cache: "no-store" });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.blob();
}

export const loadDrawDevJobInputBlob = (
  jobId: number,
  slot: string,
  signal?: AbortSignal
) =>
  loadAuthenticatedDrawDevTaskBlob(
    `/api/prompt-gen/jobs/${jobId}/input-image/${encodeURIComponent(slot)}`,
    signal
  );

export const loadDrawDevJobProgressBlob = (
  jobId: number,
  role: string,
  signal?: AbortSignal
) =>
  loadAuthenticatedDrawDevTaskBlob(
    `/api/prompt-gen/jobs/${jobId}/progress-image/${encodeURIComponent(role)}`,
    signal
  );

export const markDrawDevJobNotificationRead = (jobId: number) =>
  http.request<{ success: boolean }>(
    "post",
    `/api/prompt-gen/jobs/${jobId}/notification-read`
  );

const PROMPT_GEN_FINAL_JOB_STATUSES = new Set([
  "succeeded",
  "failed",
  "cancelled"
]);

function sleep(ms: number) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function unwrapResponse<T>(resp: any): T {
  return (resp?.data ?? resp) as T;
}

function queuedPromptGenStream<E extends { type: string }>(
  enqueueUrl: string,
  body: unknown,
  onEvent: (ev: E) => void
): AnalyzeStreamController {
  let aborted = false;
  let emittedDone = false;
  const emit = onEvent as (ev: any) => void;

  const done = (async () => {
    try {
      const created = unwrapResponse<PromptGenJobEnqueued>(
        await http.request<PromptGenJobEnqueued>("post", enqueueUrl, {
          data: body,
          timeout: 30000
        })
      );
      let seen = 0;
      while (!aborted) {
        const status = unwrapResponse<PromptGenJobStatus<E>>(
          await http.request<PromptGenJobStatus<E>>(
            "get",
            `/api/prompt-gen/jobs/${created.id}`,
            { timeout: 30000 }
          )
        );
        const events = Array.isArray(status.events) ? status.events : [];
        for (; seen < events.length; seen += 1) {
          const ev = events[seen];
          emit(ev);
          if ((ev as any).type === "done") emittedDone = true;
        }
        if (PROMPT_GEN_FINAL_JOB_STATUSES.has(status.status)) {
          if (
            status.status === "failed" &&
            !events.some((ev: any) => ev?.type === "error")
          ) {
            emit({
              type: "error",
              error_type: "JOB_FAILED",
              message: status.error_message || "任务执行失败"
            });
          }
          if (!emittedDone) emit({ type: "done" });
          return;
        }
        await sleep(2000);
      }
    } catch (e: any) {
      if (aborted) return;
      emit({
        type: "error",
        error_type: "JOB_POLL_ERROR",
        message: e?.message || "任务状态读取失败"
      });
      emit({ type: "done" });
    }
  })();

  return {
    abort: () => {
      aborted = true;
    },
    done
  };
}

export function drawDevPromptsStream(
  body: DrawDevPromptsRequest,
  onEvent: (ev: DrawDevPromptsEvent) => void
): AnalyzeStreamController {
  return queuedPromptGenStream<DrawDevPromptsEvent>(
    "/api/prompt-gen/jobs/draw-dev/prompts",
    body,
    onEvent
  );
}

/**
 * 套图直出 第二步 — N 段 prompt + 图 → N 张图(默认 9,可变;~1-3min)。逐张 image 事件渐进到达。
 * ctl.abort() 取消(切页 / 停止);中途取消后端会兜底落库(已出≥1 张图时)。
 */
export function drawDevImagesStream(
  body: DrawDevImagesRequest,
  onEvent: (ev: DrawDevImagesEvent) => void
): AnalyzeStreamController {
  return queuedPromptGenStream<DrawDevImagesEvent>(
    "/api/prompt-gen/jobs/draw-dev/images",
    body,
    onEvent
  );
}

// ── 套图直出 重出(draw-dev/regenerate)— POST /api/prompt-gen/draw-dev/regenerate ──
//   改 5 风格锚点 + hint,复用同一套图(回传上一轮 roles)只重跑 composer(同步,M3 ~1.5-2.5min)。
//   不重跑视觉/竞品、不落库;拿回新 prompts 后前端接力第二步出图。

export interface DrawDevRegenerateRequest {
  product_name: string;
  /** 可选;不给 / 无数字 → 上游不出尺寸图 */
  dimensions?: string;
  /** 上一轮英文分析原样回传,不重跑视觉 */
  analysis_en: string;
  /** 5 个风格锚点,全部回传(改过 + 没改) */
  metadata: MegaPromptMetadata;
  /** 自由指令,≤300;留空 / null 等价 */
  hint?: string | null;
  /** 上一轮各 prompt 的 role,复用同一套;不给则上游回退默认集 */
  roles?: string[];
}

export interface DrawDevRegenerateResponse {
  ok: boolean;
  prompts: DrawDevRole[];
  metadata: MegaPromptMetadata;
  metadata_cn: MegaPromptMetadata;
  warnings: string[];
}

/**
 * 套图直出 重出 — 同步 JSON,不流式。上游 composer 走 M3(~1.5-2.5min),
 * timeout 给 250s(≥ 后端 UPSTREAM_TIMEOUT_S=240,略大于它好让后端先返回结果/错误)。
 * 失败:502 PROMPT_ERROR(composer 没过,可重试)/ 400 VALIDATION_ERROR。
 */
export const regenerateDrawDevPrompts = (data: DrawDevRegenerateRequest) =>
  http.request<DrawDevRegenerateResponse>(
    "post",
    "/api/prompt-gen/draw-dev/regenerate",
    { data, timeout: 250000 }
  );

export const listDrawDevHistory = (params: {
  limit?: number;
  offset?: number;
  q?: string;
  mine?: 0 | 1;
  /** legacy=「套图直出」/ vnext=「套图直出 测试版」;不传=两边都要 */
  engine?: "legacy" | "vnext";
}) =>
  http.request<DrawDevHistoryListResponse>(
    "get",
    "/api/prompt-gen/drawdev-history",
    {
      params
    }
  );

export const fetchDrawDevHistory = (id: number, signal?: AbortSignal) =>
  http.request<DrawDevHistoryRow>(
    "get",
    `/api/prompt-gen/drawdev-history/${id}`,
    { signal }
  );

export const deleteDrawDevHistory = (id: number) =>
  http.request<{ success: boolean }>(
    "delete",
    `/api/prompt-gen/drawdev-history/${id}`
  );

/**
 * 补写滞后到的中文竞品洞察 — 前端提前出图(prompts 一到就出),metadata_cn 里的
 * competitor_insights_cn 可能晚于第二步落库才到;出图成功后回填到历史行(本人/admin)。
 */
export const updateDrawDevInsightsCn = (
  id: number,
  competitor_insights_cn: string
) =>
  http.request<{ success: boolean }>(
    "post",
    `/api/prompt-gen/drawdev-history/${id}/competitor-insights-cn`,
    { data: { competitor_insights_cn } }
  );

/** 输入产品图 — 鉴权端点,fetch + blob(同 loadMegaImageBlob);slot 缺省取 primary。 */
export async function loadDrawDevImageBlob(
  id: number,
  slot?: string,
  signal?: AbortSignal,
  thumbnail = false
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const params = new URLSearchParams();
  if (slot) params.set("slot", slot);
  if (thumbnail) params.set("size", "thumb");
  const qs = params.size ? `?${params}` : "";
  const resp = await fetch(`/api/prompt-gen/drawdev-history/${id}/image${qs}`, {
    headers,
    signal,
    cache: "no-store"
  });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

/** 某角色产出图(历史)— 鉴权 blob 端点。 */
export async function loadDrawDevOutputBlob(
  id: number,
  role: string,
  signal?: AbortSignal
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const resp = await fetch(
    `/api/prompt-gen/drawdev-history/${id}/image/${encodeURIComponent(role)}`,
    { headers, signal, cache: "no-store" }
  );
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

export interface VNextHistoryIssue {
  issue_code: string;
  severity: string;
  status: string;
  evidence: string;
}

export interface VNextHistoryAsset {
  asset_id: string;
  title: string;
  display_order: number;
  status: string;
  version_id: string;
  version_number: number;
  qa_status: string;
  issues: VNextHistoryIssue[];
}

export interface VNextHistoryState {
  project_id: string;
  status: string;
  active: boolean;
  question: string;
  assets: VNextHistoryAsset[];
  feedback: { status: string; error_code: string } | null;
  can_deliver: boolean;
  delivered: boolean;
  synced: boolean;
}

export const fetchVNextHistoryState = (id: number) =>
  http.request<VNextHistoryState>(
    "get",
    `/api/prompt-gen/drawdev-history/${id}/vnext`
  );

export const submitVNextHistoryFeedback = (
  id: number,
  data: { asset_id: string; message: string; request_key: string }
) =>
  http.request<{ run_id: string; created: boolean }>(
    "post",
    `/api/prompt-gen/drawdev-history/${id}/vnext/feedback`,
    { data }
  );

export const decideVNextHistoryReview = (
  id: number,
  data: {
    asset_id: string;
    version_id: string;
    decision: "approve" | "reject";
    reason: string;
    request_key: string;
  }
) =>
  http.request<{ created: boolean }>(
    "post",
    `/api/prompt-gen/drawdev-history/${id}/vnext/review`,
    { data }
  );

export const deliverVNextHistory = (id: number) =>
  http.request<DrawDevHistoryRow>(
    "post",
    `/api/prompt-gen/drawdev-history/${id}/vnext/delivery`,
    { timeout: 180000 }
  );

export async function loadVNextHistoryImageBlob(
  id: number,
  assetId: string,
  versionId: string
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const response = await fetch(
    `/api/prompt-gen/drawdev-history/${id}/vnext/image/${encodeURIComponent(assetId)}/${encodeURIComponent(versionId)}`,
    { headers, cache: "no-store" }
  );
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.blob();
}

export async function loadVNextDeliveryBlob(id: number): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const response = await fetch(
    `/api/prompt-gen/drawdev-history/${id}/vnext/delivery/zip`,
    { headers, cache: "no-store" }
  );
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.blob();
}

/**
 * 出图过程中拉某张产出图 — url 是 image 事件里后端已改写好的即时代理路径
 * (/api/prompt-gen/draw-dev/file/...)。鉴权 blob(<img src> 带不了 bearer)。
 */
export async function loadDrawDevLiveBlob(url: string): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const resp = await fetch(url, { headers });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

// ── 单图重绘(蒙版 inpainting)— POST /api/prompt-gen/draw-dev/edit ──

export interface DrawDevEditRequest {
  image: { base64: string; filename: string };
  prompt: string;
  /** 可选蒙版(透明区=要改的区域),需与图同尺寸带 alpha */
  mask?: { base64: string; filename: string };
  size?: string;
  quality?: string;
  /** 给了 history_id + role 则把结果覆盖存回该历史行 */
  history_id?: number;
  role?: string;
}

export interface DrawDevEditResponse {
  ok: boolean;
  image_b64: string;
  role?: string | null;
}

/**
 * 套图直出 单图重绘 — 蒙版 inpainting,同步代理上游 /api/v1/image/edit。
 * 复杂/高质量最长 ~2min,后端 DRAW_DEV_EDIT_TIMEOUT_S=300s;axios 给 320s(略 > 后端,
 * 让后端先返回结果/错误而不是被前端提前掐断)。
 * 给 history_id + role 则覆盖落库(本人/admin)。
 */
export const editDrawDevImage = (data: DrawDevEditRequest) =>
  http.request<DrawDevEditResponse>("post", "/api/prompt-gen/draw-dev/edit", {
    data,
    timeout: 320000
  });

/** blob object URL → 纯 base64(剥 data: 前缀)。重绘时把当前显示图转 base64 回传。 */
export async function blobUrlToBase64(url: string): Promise<string> {
  const resp = await fetch(url);
  const blob = await resp.blob();
  return await new Promise<string>((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => {
      const s = r.result as string;
      resolve(s.includes(",") ? s.split(",", 2)[1] : s);
    };
    r.onerror = () => reject(new Error("blob 读取失败"));
    r.readAsDataURL(blob);
  });
}

/** base64(PNG)→ object URL(供 <img> 显示);用完记得 revokeObjectURL。 */
export function base64ToBlobUrl(b64: string, type = "image/png"): string {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([bytes], { type }));
}

// ── 领星 SKU 选择器(套图直出 composer 的可选捷径)──────────────────────────

/** 搜索建议里的一行。picUrl 是领星原图直链,前端 <img> 直连(与运营工作台同做法)。 */
export interface LingxingSkuItem {
  sku: string;
  productName: string;
  picUrl: string;
}

/** 一条采购资料。`sku` 为空 = 属于被查的 SKU 自己;非空 = 来自该组合子件。 */
export interface LingxingPurchaseItem {
  sku: string;
  option: string;
  url: string;
}

/** 选中 SKU 后的预填载荷。`purchases` **只供人点开找素材**,不进任何出图请求体。 */
export interface LingxingSkuInput {
  sku: string;
  productName: string;
  mainImage: {
    filename: string;
    contentType: string;
    base64: string;
  } | null;
  purchases: LingxingPurchaseItem[];
}

/** 按 SKU 模糊搜领星商品 —— 只匹配 SKU,不匹配品名。少于 2 字后端返 422。 */
export const searchLingxingSkus = (q: string, signal?: AbortSignal) =>
  http.request<{ items: LingxingSkuItem[] }>(
    "get",
    "/api/prompt-gen/sku-search",
    {
      params: { q },
      signal
    } as any
  );

/** 取该 SKU 的领星主图 + 品名 + 采购资料。主图取不到时 mainImage 为 null,不是错误。 */
export const fetchLingxingSkuInput = (sku: string, signal?: AbortSignal) =>
  http.request<LingxingSkuInput>(
    "get",
    `/api/prompt-gen/sku-input/${encodeURIComponent(sku)}`,
    { signal } as any
  );

// ── 领星质检图 ──────────────────────────────────────────────────────────────

/** `count` 是领星里的总张数,可能大于 fileIds —— 没有 file_id 的那些下不下来。 */
export interface LingxingQcImages {
  fileIds: number[];
  count: number;
}

/** 该 SKU 有哪几张质检图。多打一次领星 productInfo(~700ms),所以单独一个端点。 */
export const fetchSkuQcImages = (sku: string, signal?: AbortSignal) =>
  http.request<LingxingQcImages>(
    "get",
    `/api/prompt-gen/sku-qc-images/${encodeURIComponent(sku)}`,
    { signal } as any
  );

/**
 * 取一张质检图的字节。
 *
 * 🔴 必须 fetch + blob,**不能直接塞 `<img src>`** —— 该端点挂登录态依赖,
 * 而 `<img src>` 是浏览器自己发的请求、不带 Authorization 头,直接塞就是 401。
 * 首次约 1.1s/张(领星令牌桶=1),之后走服务端缓存 + 浏览器 24h 缓存。
 */
export async function loadLingxingQcImageBlob(
  fileId: number,
  signal?: AbortSignal
): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = {};
  if (token?.accessToken)
    headers.Authorization = formatToken(token.accessToken);
  const resp = await fetch(`/api/prompt-gen/qc-image/${fileId}`, {
    headers,
    signal
  });
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}
