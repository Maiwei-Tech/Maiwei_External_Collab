import type {
  DrawDevJobProgressEvent,
  DrawDevProgressPreview,
  DrawDevRole,
  MegaPromptMetadata
} from "@/api/prompt-gen";

type CompetitorEvent = Extract<DrawDevJobProgressEvent, { type: "competitor" }>;
type ImageEvent = Extract<DrawDevJobProgressEvent, { type: "image" }>;
type ErrorEvent = Extract<DrawDevJobProgressEvent, { type: "error" }>;

export interface DrawDevRecoveredState {
  analysisEn: string;
  analysisCn: string;
  competitor: CompetitorEvent | null;
  prompts: DrawDevRole[];
  metadata: MegaPromptMetadata | null;
  metadataCn: MegaPromptMetadata | null;
  competitorInsights: string;
  competitorInsightsCn: string;
  images: Record<string, ImageEvent>;
  error: ErrorEvent | null;
  lastSeq: number;
}

export interface DrawDevJobStateLike {
  id: number;
  status: string;
  phase?: string;
  engine?: string;
  outcome?: string;
  position?: number;
  ahead_count?: number;
  queued_for_seconds?: number;
  execution_elapsed_seconds?: number;
  images_ok?: number;
  images_total?: number;
  error_message?: string;
  notification_read_at?: string | null;
  progress?: {
    stage: string;
    current: number;
    total: number;
    message: string;
    updated_at?: string;
    stage_started_at?: string;
    observed_at?: string;
    preview?: DrawDevProgressPreview | null;
  } | null;
}

const FINAL_STATUSES = new Set(["succeeded", "failed", "cancelled"]);
const PENDING_REQUEST_TTL_MS = 60 * 60 * 1000;

export type DrawDevCanvasState =
  | "composer"
  | "restoring"
  | "queued"
  | "running"
  | "terminal";

export type DrawDevOutputState = "streaming" | "done" | "failed" | "cancelled";

export interface DrawDevCanvasStateInput {
  showComposer: boolean;
  restoring: boolean;
  selectedStatus: string | null;
  streaming: boolean;
  started: boolean;
}

export function resolveDrawDevCanvasState(
  input: DrawDevCanvasStateInput
): DrawDevCanvasState {
  if (input.showComposer) return "composer";
  if (input.restoring) return "restoring";
  if (input.selectedStatus === "queued") return "queued";
  if (input.selectedStatus === "running") return "running";
  if (FINAL_STATUSES.has(input.selectedStatus || "")) return "terminal";
  if (input.streaming) return "running";
  return input.started ? "terminal" : "composer";
}

export function resolveDrawDevOutputState(
  canvasState: DrawDevCanvasState,
  selectedStatus: string | null,
  hasError: boolean
): DrawDevOutputState {
  if (canvasState === "running") return "streaming";
  if (selectedStatus === "cancelled") return "cancelled";
  if (selectedStatus === "failed" || hasError) return "failed";
  return "done";
}

export type DrawDevStageState = "pending" | "active" | "done" | "failed";

/**
 * 测试版的阶段圆点按 vNext 最后一条进度推出来;任务结束后那条进度还停在半路,
 * 要按任务结局收尾:成功 = 全部完成;失败 / 取消 = 卡住的那一步标失败,其余照旧。
 */
export function settleDrawDevStages<K extends string>(
  stages: Record<K, DrawDevStageState>,
  outcome: "running" | "succeeded" | "failed"
): Record<K, DrawDevStageState> {
  if (outcome === "running") return stages;
  const settled = { ...stages };
  for (const key of Object.keys(settled) as K[]) {
    if (outcome === "succeeded") settled[key] = "done";
    else if (settled[key] === "active") settled[key] = "failed";
  }
  return settled;
}

export interface PendingDrawDevRequestIdentity {
  key: string;
  fingerprint: string;
  createdAt: number;
}

export function isReusablePendingDrawDevRequest(
  stored: PendingDrawDevRequestIdentity | null,
  fingerprint: string,
  now = Date.now()
): boolean {
  return Boolean(
    stored?.key &&
      stored.fingerprint === fingerprint &&
      now >= stored.createdAt &&
      now - stored.createdAt <= PENDING_REQUEST_TTL_MS
  );
}

export function isDrawDevJobFinal(job: DrawDevJobStateLike): boolean {
  return FINAL_STATUSES.has(job.status);
}

export function formatDrawDevDuration(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  if (minutes === 0) return `${remainder} 秒`;
  return remainder ? `${minutes} 分 ${remainder} 秒` : `${minutes} 分`;
}

/**
 * Provider heartbeats may contain their own liveness/elapsed suffix. The UI
 * renders liveness and elapsed time as separate fields, so keeping that suffix
 * in the headline creates noisy repetitions such as “AI 服务仍在处理” twice.
 */
export function conciseDrawDevProgressMessage(message: string): string {
  const concise = String(message || "")
    .replace(
      /[，,]\s*AI 服务仍在处理(?:，任务未中断)?(?:（已等待[^）]*）)?/gu,
      ""
    )
    .replace(/\s*·\s*AI 服务仍在处理，任务未中断/gu, "")
    .replace(/[，,·\s]+$/gu, "")
    .trim();
  return concise || "正在处理任务";
}

export function describeDrawDevProgressStage(stage?: string): string {
  if (stage === "planning.inspecting_sources")
    return "正在提取颜色、可见部件、视角和遮挡等可核验信息";
  if (stage === "planning.researching_competitor")
    return "正在提炼竞品的信息层级、构图线索和买家问题";
  if (stage === "planning.designing_suite")
    return "正在安排每张图的职责、构图、文案和参考素材";
  if (stage === "planning.validating")
    return "正在核对商品事实、文案、版式和素材权限";
  if (stage === "planning.revising")
    return "发现不合规项，正在自动修正套图方案";
  if (stage === "generation.repairing")
    return "正在修正检查中发现的问题，新版本会自动替换预览";
  if (stage === "generation.reviewing")
    return "正在检查商品外观、画面文字和细节，必要时自动修图";
  if (stage === "generation.reviewing_suite")
    return "正在核对整套图片的配色、风格与商品一致性";
  if (stage === "generation.completed")
    return "生成与自动检查已结束，正在整理可保存的图片";
  if (stage?.startsWith("generation."))
    return "每张图片生成后就会显示预览，检查和修图时可能继续更新";
  if (stage === "portal.saving_images")
    return "图片已生成，正在安全保存到任务结果";
  return "任务正在后台推进，完成的阶段会立即更新";
}

export function drawDevProgressPercent(
  job: DrawDevJobStateLike
): number | null {
  const current = Math.max(0, Number(job.progress?.current) || 0);
  const total = Math.max(0, Number(job.progress?.total) || 0);
  // A single opaque provider call has no measurable percentage before it
  // returns. Keep it indeterminate instead of drawing a frozen 0% bar.
  if (
    !total ||
    (total === 1 && current === 0) ||
    [
      "planning.designing_suite",
      "planning.validating",
      "planning.revising",
      "generation.reviewing_suite"
    ].includes(job.progress?.stage || "")
  )
    return null;
  return Math.max(0, Math.min(100, Math.round((current / total) * 100)));
}

export function drawDevProgressTiming(
  progress: DrawDevJobStateLike["progress"],
  now: number
) {
  const secondsSince = (timestamp?: string): number | null => {
    const parsed = timestamp ? Date.parse(timestamp) : NaN;
    return Number.isFinite(parsed)
      ? Math.max(0, Math.floor((now - parsed) / 1000))
      : null;
  };
  const stageSeconds = secondsSince(progress?.stage_started_at);
  const observedSeconds = secondsSince(progress?.observed_at);
  const stale = observedSeconds !== null && observedSeconds >= 60;
  const observationLabel =
    observedSeconds === null
      ? "正在读取任务进度"
      : stale
        ? `已 ${formatDrawDevDuration(observedSeconds)}未收到任务响应，正在尝试恢复连接`
        : observedSeconds < 20
          ? "刚刚收到任务响应"
          : `${formatDrawDevDuration(observedSeconds)}前收到任务响应`;
  return { stageSeconds, observedSeconds, stale, observationLabel };
}

function isVNextTrackingInterruption(job: DrawDevJobStateLike): boolean {
  return (
    job.engine === "vnext" &&
    (job.status === "cancelled" ||
      (job.status === "failed" &&
        (!job.error_message ||
          /^(门户任务已中断|门户等待超过系统允许时限|生成进程意外中断|生成执行超过系统允许时限|生成服务异常|图片已生成，但保存)/u.test(
            job.error_message
          ))))
  );
}

export function drawDevVNextSteps(job: DrawDevJobStateLike) {
  const stage = job.progress?.stage || "";
  const reading = [
    "planning.preparing",
    "planning.waiting",
    "planning.inspecting_sources",
    "planning.researching_competitor"
  ];
  const index = stage.startsWith("planning.")
    ? reading.includes(stage)
      ? 0
      : 1
    : stage === "generation.generating" || stage === "generation.repairing"
      ? 2
      : stage.startsWith("generation.") ||
          stage.startsWith("portal.") ||
          job.phase === "persisting"
        ? 3
        : job.phase === "images"
          ? 2
          : 0;
  const steps = [
    {
      key: "sources",
      title: "分析产品与参考资料",
      desc: "识别产品外观、素材用途与已确认的事实"
    },
    {
      key: "plan",
      title: "编排套图方案",
      desc: "安排每张图的内容、构图和文案"
    },
    { key: "generate", title: "逐张生成图片", desc: "每生成一张就显示预览" },
    {
      key: "review",
      title: "检查并保存结果",
      desc: "自动检查、修正问题并保存当前版本"
    }
  ];
  const trackingInterrupted = isVNextTrackingInterruption(job);
  return steps.map((step, i) => ({
    ...step,
    desc:
      trackingInterrupted && i === index
        ? "门户已失去跟踪，请核对 Draw 端结果"
        : step.desc,
    status:
      job.status === "succeeded" || i < index
        ? ("done" as const)
        : i > index
          ? ("wait" as const)
          : trackingInterrupted
            ? ("unknown" as const)
            : job.status === "failed" || job.status === "cancelled"
              ? ("fail" as const)
              : ("run" as const)
  }));
}

export function describeDrawDevJob(job: DrawDevJobStateLike): string {
  if (job.status === "queued") {
    const ahead = Math.max(0, Number(job.ahead_count) || 0);
    const place = ahead > 0 ? `前面 ${ahead} 个` : "即将开始";
    return `排队中 · ${place} · 已等待 ${formatDrawDevDuration(job.queued_for_seconds || 0)}`;
  }
  if (job.status === "running") {
    if (job.progress?.message) {
      return `${conciseDrawDevProgressMessage(job.progress.message)} · 已运行 ${formatDrawDevDuration(job.execution_elapsed_seconds || 0)}`;
    }
    const phase =
      job.phase === "images"
        ? "正在生成图片"
        : job.phase === "persisting"
          ? "正在安全保存结果"
          : "正在生成提示词";
    return `${phase} · 已运行 ${formatDrawDevDuration(job.execution_elapsed_seconds || 0)}，完成后自动显示`;
  }
  if (job.status === "succeeded") {
    const count = `${Number(job.images_ok) || 0}/${Number(job.images_total) || 0}`;
    return job.outcome === "partial"
      ? `部分成功 · 已保留 ${count} 张`
      : `已完成 · ${count} 张`;
  }
  if (job.status === "failed") {
    // 旧记录把门户失联写成「安全停止」;Draw 没有取消接口,不能照抄这条提示。
    const message = job.error_message || "";
    if (
      isVNextTrackingInterruption(job) &&
      (!message || /^(生成|图片已生成，但保存结果失败)/u.test(message))
    ) {
      return "门户任务已中断，Draw 端可能仍在运行或已有图片。请先核对已有结果，避免重复生成。";
    }
    return message || "生成失败，请重新发起。";
  }
  return "任务已取消";
}

export function shouldAcknowledgeDrawDevJobInPage(
  job: DrawDevJobStateLike,
  drawDevPageFocused: boolean
): boolean {
  return Boolean(
    drawDevPageFocused && isDrawDevJobFinal(job) && !job.notification_read_at
  );
}

export function sortDrawDevJobs<T extends DrawDevJobStateLike>(rows: T[]): T[] {
  return [...rows].sort((left, right) => {
    const leftFinal = isDrawDevJobFinal(left) ? 1 : 0;
    const rightFinal = isDrawDevJobFinal(right) ? 1 : 0;
    return leftFinal - rightFinal || right.id - left.id;
  });
}

export function emptyDrawDevRecoveredState(): DrawDevRecoveredState {
  return {
    analysisEn: "",
    analysisCn: "",
    competitor: null,
    prompts: [],
    metadata: null,
    metadataCn: null,
    competitorInsights: "",
    competitorInsightsCn: "",
    images: {},
    error: null,
    lastSeq: 0
  };
}

export function recentDrawDevJobs<T extends DrawDevJobStateLike>(
  rows: T[],
  terminalLimit = 3
): T[] {
  const sorted = sortDrawDevJobs(rows);
  const active = sorted.filter(row => !isDrawDevJobFinal(row));
  const limit = Math.max(0, Math.floor(Number(terminalLimit) || 0));
  const terminal = sorted.filter(isDrawDevJobFinal).slice(0, limit);
  return [...active, ...terminal];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function eventSequence(event: { seq?: unknown }): number | null {
  return typeof event.seq === "number" && Number.isFinite(event.seq)
    ? event.seq
    : null;
}

function optionalFiniteNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value)
    ? value
    : undefined;
}

function normalizeDrawDevMetadata(value: unknown): MegaPromptMetadata {
  const source = isRecord(value) && !Array.isArray(value) ? value : {};
  return {
    palette_hint:
      typeof source.palette_hint === "string" ? source.palette_hint : "",
    lighting_hint:
      typeof source.lighting_hint === "string" ? source.lighting_hint : "",
    material_hint:
      typeof source.material_hint === "string" ? source.material_hint : "",
    style_anchor:
      typeof source.style_anchor === "string" ? source.style_anchor : "",
    product_name_en:
      typeof source.product_name_en === "string" ? source.product_name_en : ""
  };
}

export function replayDrawDevJobEvents(
  events: DrawDevJobProgressEvent[]
): DrawDevRecoveredState {
  const state = emptyDrawDevRecoveredState();
  const ordered = [...events]
    .filter(isRecord)
    .map(event => ({ event, seq: eventSequence(event) }))
    .filter(
      (item): item is { event: DrawDevJobProgressEvent; seq: number } =>
        item.seq !== null
    )
    .sort((left, right) => left.seq - right.seq);

  for (const { event, seq } of ordered) {
    state.lastSeq = Math.max(state.lastSeq, seq);
    if (event.type === "analysis_en" && typeof event.text === "string") {
      state.analysisEn = event.text;
    } else if (event.type === "analysis_cn" && typeof event.text === "string") {
      state.analysisCn = event.text;
    } else if (event.type === "competitor" && typeof event.ok === "boolean") {
      const competitor: CompetitorEvent = {
        type: "competitor",
        seq,
        ok: event.ok
      };
      if (typeof event.title === "string") competitor.title = event.title;
      const bullets = optionalFiniteNumber(event.bullets);
      if (bullets !== undefined) competitor.bullets = bullets;
      const chars = optionalFiniteNumber(event.chars);
      if (chars !== undefined) competitor.chars = chars;
      state.competitor = competitor;
    } else if (event.type === "prompts" && Array.isArray(event.prompts)) {
      state.prompts = event.prompts
        .filter(isRecord)
        .filter(
          item =>
            typeof item.role === "string" && typeof item.prompt_en === "string"
        )
        .map(item => ({
          role: item.role as string,
          prompt_en: item.prompt_en as string
        }));
      state.metadata = normalizeDrawDevMetadata(event.metadata);
      state.competitorInsights =
        typeof event.competitor_insights === "string"
          ? event.competitor_insights
          : "";
    } else if (event.type === "metadata_cn") {
      state.metadataCn = normalizeDrawDevMetadata(event.metadata_cn);
      state.competitorInsightsCn =
        typeof event.competitor_insights_cn === "string"
          ? event.competitor_insights_cn
          : "";
    } else if (
      event.type === "image" &&
      typeof event.role === "string" &&
      event.role &&
      typeof event.ok === "boolean"
    ) {
      const image: ImageEvent = {
        type: "image",
        seq,
        role: event.role,
        ok: event.ok
      };
      if (typeof event.url === "string") image.url = event.url;
      const attempts = optionalFiniteNumber(event.attempts);
      if (attempts !== undefined) image.attempts = attempts;
      if (typeof event.error === "string") image.error = event.error;
      state.images[event.role] = image;
    } else if (
      event.type === "error" &&
      typeof event.error_type === "string" &&
      typeof event.message === "string"
    ) {
      state.error = {
        type: "error",
        seq,
        error_type: event.error_type,
        message: event.message
      };
    }
  }
  return state;
}
