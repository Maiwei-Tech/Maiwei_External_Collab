<script setup lang="ts">
/**
 * 整图 mega prompt — NDJSON 流式 + 两栏布局(对齐「分析」tab 的 streaming UX)。
 *
 * 上传产品图 + 名 + 尺寸(+ 可选竞品 URL)→ 调 /api/prompt-gen/analyze-dev NDJSON 流:
 *   analysis_en → analysis_cn → competitor? → megaprompt → megaprompt_cn → done
 * → 一段可直接粘进 ChatGPT Image 2 的英文 mega prompt(一次出 6 张色调统一图)
 *   + 中文审阅镜像 + composer metadata + 竞品洞察(可选)。
 *
 * 跟「分析」tab(5 段独立 prompt)不同:这里一段整合 prompt,不持久化(不进历史)。
 *
 * 布局(照搬 index.vue 分析 tab 的 composer ↔ result-grid):
 *   idle:           composer 卡(图 + 名 + 尺寸 + 竞品 URL + 生成)
 *   streaming/done: 左 sticky 大图 + STEP 进度 + 阶段点 + 计时 + 操作;
 *                   右 reading 渐进:模型识别 → 风格 chips → mega prompt(EN/CN)→ 竞品洞察
 *
 * STYLE.md:token only、mono eyebrow、字号红线 ≥13.5px、3px brand 竖条手势。
 */
import { ref, reactive, computed, onBeforeUnmount } from "vue";
import { ElMessage } from "element-plus";
import {
  analyzeDevStream,
  regenerateMegaPrompt,
  type MegaStreamEvent,
  type MegaPromptMetadata,
  type MegaHistoryRow,
  type AnalyzeStreamController
} from "@/api/prompt-gen";
import { useClipboard } from "@/composables/useClipboard";
import UploadCard from "./UploadCard.vue";
import MegaRegeneratePanel from "./MegaRegeneratePanel.vue";

import IconCopy from "~icons/ri/file-copy-line";
import IconGlobe from "~icons/ri/global-line";

defineOptions({ name: "MegaPromptTab" });

// 成功收录后通知父级(index.vue 刷新「套图提示词」历史计数/列表)
const emit = defineEmits<{
  persisted: [row: MegaHistoryRow];
  updated: [row: MegaHistoryRow];
}>();

const { copy } = useClipboard();

const image = ref<{
  base64: string;
  filename: string;
  preview: string;
  size: number;
} | null>(null);
const productName = ref("");
const dimensions = ref("");
const competitorUrl = ref("");

const submitting = ref(false);
const started = ref(false); // 点过生成 → 切到 result-grid(即便还没数据)
const elapsed = ref(0);
let timer: ReturnType<typeof setInterval> | null = null;
let streamCtl: AnalyzeStreamController | null = null;
/** 本次运行是否带竞品(锁定在 doGenerate,决定 competitor 阶段是否计入) */
const hasCompetitor = ref(false);

/** 流式增量状态 — 事件到达即填,UI 渐进渲染 */
const live = reactive<{
  analysisEn: string;
  analysisCn: string;
  competitor: {
    ok: boolean;
    title?: string;
    bullets?: number;
    chars?: number;
  } | null;
  megapromptEn: string;
  metadata: MegaPromptMetadata | null;
  competitorInsights: string;
  megapromptCn: string;
  metadataCn: MegaPromptMetadata | null;
  competitorInsightsCn: string;
  error: { error_type: string; message: string; user_hint?: string } | null;
  /** 后端落库后的历史行 id — 重生成覆盖该行(两处都覆盖) */
  historyId: number | null;
}>({
  analysisEn: "",
  analysisCn: "",
  competitor: null,
  megapromptEn: "",
  metadata: null,
  competitorInsights: "",
  megapromptCn: "",
  metadataCn: null,
  competitorInsightsCn: "",
  error: null,
  historyId: null
});

/** 输出 prompt 视图:en(粘贴用, 默认)/ cn(审阅用) */
const promptView = ref<"en" | "cn">("en");
/** analysis_cn 折叠 — 核心是 prompt, 识别默认收起 */
const showAnalysis = ref(false);
/** 竞品洞察折叠 */
const showCompetitor = ref(false);
/** 编辑参数 → 把 composer 弹回来(保留输入) */
const showComposer = ref(false);

/** 产品名刚从文件名自动填 → 闪一下提示可编辑 */
const autofilled = ref(false);
let autofilledTimer: ReturnType<typeof setTimeout> | null = null;

function prettyName(filename: string): string {
  let s = filename.replace(/\.[^.]+$/, "");
  s = s
    .replace(/[_\-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return s.slice(0, 200);
}
function onImageLoaded(filename: string) {
  if (!productName.value.trim()) {
    productName.value = prettyName(filename);
    autofilled.value = true;
    if (autofilledTimer) clearTimeout(autofilledTimer);
    autofilledTimer = setTimeout(() => (autofilled.value = false), 800);
  }
}

const canSubmit = computed(
  () =>
    !submitting.value &&
    !!image.value &&
    productName.value.trim().length > 0 &&
    dimensions.value.trim().length > 0
);

/** 可重试错误类型(校验类 + ANALYZE_ERROR 不可重试, 让用户换图/改输入) */
const RETRYABLE = new Set([
  "PROMPT_ERROR",
  "INTERNAL_ERROR",
  "UPSTREAM_ERROR",
  "UPSTREAM_TIMEOUT",
  "UPSTREAM_UNREACHABLE",
  "NETWORK_ERROR",
  "STREAM_READ_ERROR"
]);
const canRetry = computed(
  () => !!live.error && RETRYABLE.has(live.error.error_type)
);

function resetLive() {
  live.analysisEn = "";
  live.analysisCn = "";
  live.competitor = null;
  live.megapromptEn = "";
  live.metadata = null;
  live.competitorInsights = "";
  live.megapromptCn = "";
  live.metadataCn = null;
  live.competitorInsightsCn = "";
  live.error = null;
  live.historyId = null;
}

function handleEvent(ev: MegaStreamEvent) {
  switch (ev.type) {
    case "analysis_en":
      live.analysisEn = ev.text || "";
      break;
    case "analysis_cn":
      live.analysisCn = ev.text || "";
      break;
    case "competitor":
      live.competitor = {
        ok: ev.ok,
        title: ev.title,
        bullets: ev.bullets,
        chars: ev.chars
      };
      break;
    case "megaprompt":
      live.megapromptEn = ev.megaprompt_en || "";
      live.metadata = ev.metadata || null;
      live.competitorInsights = ev.competitor_insights || "";
      break;
    case "megaprompt_cn":
      live.megapromptCn = ev.megaprompt_cn || "";
      live.metadataCn = ev.metadata_cn || null;
      live.competitorInsightsCn = ev.competitor_insights_cn || "";
      break;
    case "persisted":
      // 后端成功落库套图提示词历史 → 记下 id(供重生成覆盖)+ 通知父级刷新
      live.historyId = ev.history.id;
      emit("persisted", ev.history);
      break;
    case "error":
      live.error = {
        error_type: (ev as any).error_type,
        message: (ev as any).message,
        user_hint: (ev as any).user_hint
      };
      break;
    case "done":
      // helper 内部 reader 看到 done 即 return,这里不需要 do anything
      break;
  }
}

async function doGenerate() {
  if (!canSubmit.value || !image.value) return;
  if (streamCtl) streamCtl.abort(); // 重生成前掐掉残留流
  submitting.value = true;
  started.value = true;
  showComposer.value = false;
  resetLive();
  elapsed.value = 0;
  promptView.value = "en";
  showAnalysis.value = false;
  showCompetitor.value = false;
  hasCompetitor.value = !!competitorUrl.value.trim();
  timer = setInterval(() => (elapsed.value += 1), 1000);

  streamCtl = analyzeDevStream(
    {
      product_name: productName.value.trim(),
      dimensions: dimensions.value.trim(),
      image: { base64: image.value.base64, filename: image.value.filename },
      competitor_url: competitorUrl.value.trim() || undefined
    },
    handleEvent
  );

  try {
    await streamCtl.done;
    if (live.error) {
      // 错误已在 reading-err / mp-err 条里持久展示, 不弹 toast(避免双重打扰)
    } else if (live.megapromptEn) {
      ElMessage.success("套图提示词已生成");
    }
  } catch (e: any) {
    live.error = {
      error_type: "STREAM_READ_ERROR",
      message: e?.message || "流读取失败"
    };
  } finally {
    submitting.value = false;
    if (timer) clearInterval(timer);
    timer = null;
    streamCtl = null;
  }
}

/** 停止生成(streaming 时) */
function cancelGenerate() {
  if (streamCtl) {
    streamCtl.abort();
    ElMessage.info("已取消");
  }
}

/** 编辑参数:保留输入, 把 composer 弹回(streaming 时先取消) */
function editParams() {
  if (submitting.value) cancelGenerate();
  showComposer.value = true;
}
/** 换产品:全清重来 */
function resetAll() {
  if (streamCtl) streamCtl.abort();
  image.value = null;
  productName.value = "";
  dimensions.value = "";
  competitorUrl.value = "";
  started.value = false;
  showComposer.value = false;
  resetLive();
}

/** 重生成:编辑 5 旋钮 + hint, 只重跑 composer 覆盖当前结果 + 覆盖落库(两处都覆盖) */
const regenerating = ref(false);
const regenError = ref<string | null>(null);

async function doRegenerateMega(p: {
  metadata: MegaPromptMetadata;
  hint: string;
}) {
  if (regenerating.value || submitting.value) return;
  if (live.historyId == null) {
    regenError.value = "找不到已保存的记录, 无法重生成(请先重新生成一次)";
    return;
  }
  if (!live.analysisEn) {
    regenError.value = "缺少产品分析(analysis_en), 无法重生成";
    return;
  }
  regenerating.value = true;
  regenError.value = null;
  try {
    const resp: any = await regenerateMegaPrompt({
      product_name: productName.value.trim(),
      dimensions: dimensions.value.trim(),
      analysis_en: live.analysisEn,
      metadata: p.metadata,
      hint: p.hint || undefined,
      history_id: live.historyId
    });
    const data = resp?.data ?? resp; // 适配 axios 拦截器(同 onRefreshAngle / listMegaHistory)
    live.megapromptEn = data.megaprompt_en || "";
    live.megapromptCn = data.megaprompt_cn || "";
    live.metadata = data.metadata || live.metadata;
    live.metadataCn = data.metadata_cn || null;
    // competitor_insights* 不动 → 保留原值
    promptView.value = "en";
    if (data.history) emit("updated", data.history);
    ElMessage.success("套图提示词已重新生成");
  } catch (e: any) {
    // 后端两种错误体:UpstreamError → {error_type,message};HTTPException(403/404)→ {detail:"…"}
    const detail = e?.response?.data?.detail ?? e?.response?.data;
    regenError.value =
      detail?.user_hint ||
      detail?.message ||
      (typeof detail === "string" ? detail : "") ||
      e?.message ||
      "重生成失败, 请重试";
  } finally {
    regenerating.value = false;
  }
}

function copyEN() {
  if (live.megapromptEn)
    copy(live.megapromptEn, "已复制英文套图提示词 — 粘到 ChatGPT Image 2");
}
function copyCN() {
  if (live.megapromptCn) copy(live.megapromptCn, "已复制中文版(仅供审阅)");
}

const displayPrompt = computed(() =>
  promptView.value === "en" ? live.megapromptEn : live.megapromptCn
);

/** metadata chips — 过滤空值;有中文镜像值则展示中文 */
const metaChips = computed(() => {
  const m = live.metadata;
  if (!m) return [];
  const cn = live.metadataCn;
  const pick = (en: string, c?: string) => (c && c.trim() ? c : en);
  return [
    { k: "PALETTE", v: pick(m.palette_hint, cn?.palette_hint) },
    { k: "LIGHTING", v: pick(m.lighting_hint, cn?.lighting_hint) },
    { k: "MATERIAL", v: pick(m.material_hint, cn?.material_hint) },
    { k: "STYLE", v: pick(m.style_anchor, cn?.style_anchor) }
  ].filter(c => !!c.v);
});

const titleName = computed(
  () =>
    live.metadata?.product_name_en ||
    productName.value ||
    image.value?.filename ||
    ""
);
const analysisText = computed(() => live.analysisCn || live.analysisEn || "");
const competitorInsightsText = computed(
  () => live.competitorInsightsCn || live.competitorInsights || ""
);

// ── 输出状态机 + 阶段进度(对齐 index.vue 562-612) ──
type OutputState = "idle" | "streaming" | "done";
const outputState = computed<OutputState>(() => {
  if (!started.value) return "idle";
  if (submitting.value) return "streaming";
  return "done";
});

type StageState = "pending" | "active" | "done" | "failed";
/** 4 阶段:vision → competitor?(仅带 url)→ composer → translate */
const stages = computed<
  Record<"vision" | "competitor" | "composer" | "translate", StageState>
>(() => {
  const running = submitting.value;
  const err = !!live.error;
  const visionArrived = !!(live.analysisEn || live.analysisCn);
  const compArrived = !!live.competitor;
  const megaArrived = !!live.megapromptEn;
  const cnArrived = !!live.megapromptCn;

  const vision: StageState = visionArrived
    ? "done"
    : err
      ? "failed"
      : running
        ? "active"
        : "pending";

  const competitor: StageState = !hasCompetitor.value
    ? "done" // 不显示, 占位
    : compArrived
      ? "done"
      : !visionArrived
        ? "pending"
        : err
          ? "failed"
          : running
            ? "active"
            : "done";

  const composerPrereq = visionArrived && (!hasCompetitor.value || compArrived);
  const composer: StageState = megaArrived
    ? "done"
    : !composerPrereq
      ? "pending"
      : err
        ? "failed"
        : running
          ? "active"
          : "failed"; // 流结束却没 megaprompt = 失败

  const translate: StageState = cnArrived
    ? "done"
    : !megaArrived
      ? "pending"
      : running
        ? "active"
        : "done"; // 中文软失败回退英文, 算收尾, 不标红

  return { vision, competitor, composer, translate };
});

/** STEP n/N 大字提示(仅 streaming 时显示) */
const currentStep = computed<{ num: number; label: string; total: number }>(
  () => {
    const total = hasCompetitor.value ? 4 : 3;
    const s = stages.value;
    if (s.vision !== "done") return { num: 1, label: "分析产品图像", total };
    if (hasCompetitor.value && s.competitor !== "done")
      return { num: 2, label: "抓取竞品卖点", total };
    const composerNum = hasCompetitor.value ? 3 : 2;
    if (s.composer !== "done" && s.composer !== "failed")
      return { num: composerNum, label: "组装套图提示词", total };
    return { num: total, label: "翻译中文镜像", total };
  }
);

onBeforeUnmount(() => {
  if (streamCtl) streamCtl.abort();
  if (timer) clearInterval(timer);
  if (autofilledTimer) clearTimeout(autofilledTimer);
});
</script>

<template>
  <section class="mega">
    <Transition name="composer-flip" mode="out-in">
      <!-- ═══════════ COMPOSER (idle 或 编辑参数) ═══════════ -->
      <section
        v-if="outputState === 'idle' || showComposer"
        key="composer"
        class="composer"
      >
        <header class="cmp-head">
          <span class="cmp-eyebrow">套图提示词</span>
          <span class="cmp-eyebrow-pipe mono">·</span>
          <span class="cmp-eyebrow-sub"
            >产品图 + 名 + 尺寸，生成一段可直接粘贴的套图提示词</span
          >
          <span class="cmp-eyebrow-spacer" />
          <span class="cmp-eyebrow-time mono">~20-25S</span>
        </header>

        <!-- 错误条(回到 composer 时仍显示上次失败 + 重试) -->
        <div v-if="live.error" class="mp-err">
          <span class="mp-err-tag mono">{{ live.error.error_type }}</span>
          <span class="mp-err-text">{{
            live.error.user_hint || live.error.message
          }}</span>
          <button
            v-if="canRetry"
            class="mp-err-retry"
            type="button"
            @click="doGenerate"
          >
            重试
          </button>
        </div>

        <div class="cmp-body">
          <div class="cmp-image">
            <UploadCard
              v-model="image"
              :disabled="submitting"
              @image-loaded="onImageLoaded"
            />
          </div>

          <div class="cmp-form">
            <div class="cmp-panel-title">产品信息</div>
            <label class="cmp-label">产品名称</label>
            <div
              class="cmp-input-wrap"
              :class="{ 'is-autofilled': autofilled }"
            >
              <input
                v-model="productName"
                type="text"
                class="cmp-input"
                placeholder="产品名称"
                maxlength="200"
              />
              <span v-if="productName" class="cmp-counter mono"
                >{{ productName.length }}<i>/200</i></span
              >
            </div>
            <label class="cmp-label">尺寸</label>
            <div class="cmp-input-wrap">
              <input
                v-model="dimensions"
                type="text"
                class="cmp-input"
                placeholder="尺寸"
                maxlength="500"
                @keyup.enter="doGenerate"
              />
            </div>
            <label class="cmp-label"
              >竞品链接 <span class="cmp-label-opt">可选</span></label
            >
            <div class="cmp-input-wrap">
              <input
                v-model="competitorUrl"
                type="text"
                class="cmp-input"
                placeholder="竞品链接 / ASIN"
                maxlength="2000"
                @keyup.enter="doGenerate"
              />
            </div>
            <div class="cmp-action">
              <button
                class="cmp-submit"
                :disabled="!canSubmit"
                @click="doGenerate"
              >
                <span class="cmp-submit-text">生成提示词</span>
                <span class="cmp-submit-arrow mono">→</span>
              </button>
              <button
                v-if="image || productName || dimensions || competitorUrl"
                class="cmp-reset"
                @click="resetAll"
              >
                清空
              </button>
            </div>
          </div>
        </div>
      </section>

      <!-- ═══════════ RESULT GRID (streaming / done) ═══════════ -->
      <div v-else key="result" class="result-grid" :data-state="outputState">
        <!-- ─── 左侧 sticky 侧栏:大图 + 名 + 进度 + 操作 ─── -->
        <aside class="stream-side">
          <div class="ss-image">
            <img v-if="image?.preview" :src="image.preview" :alt="titleName" />
            <div v-else class="ss-image-empty mono">NO IMAGE</div>
            <span class="ss-image-badge" :data-state="outputState">
              <span v-if="outputState === 'streaming'" class="live-dot" />
              <span class="mono">{{
                outputState === "streaming" ? `T+${elapsed}S` : "DONE"
              }}</span>
            </span>
          </div>

          <div class="ss-name">
            <div class="ss-name-text">{{ titleName }}</div>
            <div class="ss-name-sub mono">{{ image?.filename }}</div>
            <div v-if="dimensions" class="ss-name-dim mono">
              {{ dimensions }}
            </div>
          </div>

          <!-- 大字阶段提示(streaming) -->
          <div v-if="outputState === 'streaming'" class="ss-step-headline">
            <span class="ss-step-num mono"
              >STEP {{ currentStep.num }}/{{ currentStep.total }}</span
            >
            <span class="ss-step-label">{{ currentStep.label }}</span>
          </div>

          <!-- 进度区:阶段行 + dot -->
          <div class="ss-progress">
            <div
              class="ss-progress-row"
              :data-active="stages.vision === 'active'"
            >
              <span class="ss-progress-label mono">VISION · 产品分析</span>
              <span class="sbar-dot" :data-state="stages.vision" />
            </div>
            <div
              v-if="hasCompetitor"
              class="ss-progress-row"
              :data-active="stages.competitor === 'active'"
            >
              <span class="ss-progress-label mono">COMPETITOR · 竞品</span>
              <span class="sbar-dot" :data-state="stages.competitor" />
            </div>
            <div
              class="ss-progress-row"
              :data-active="stages.composer === 'active'"
            >
              <span class="ss-progress-label mono">COMPOSER · 套图提示词</span>
              <span class="sbar-dot" :data-state="stages.composer" />
            </div>
            <div
              class="ss-progress-row"
              :data-active="stages.translate === 'active'"
            >
              <span class="ss-progress-label mono">TRANSLATE · 中文镜像</span>
              <span class="sbar-dot" :data-state="stages.translate" />
            </div>
          </div>

          <div class="ss-status mono">
            <template v-if="outputState === 'streaming'"
              >STREAMING · T+{{ elapsed }}S</template
            >
            <template v-else>DONE · 用时 {{ elapsed }}S</template>
          </div>

          <div class="ss-actions">
            <button
              class="sbar-btn sbar-btn-edit ss-btn-full"
              type="button"
              @click="editParams"
            >
              <span class="mono">✎</span>
              <span>编辑参数</span>
            </button>
            <button
              v-if="outputState === 'streaming'"
              class="sbar-btn sbar-btn-stop ss-btn-full"
              type="button"
              @click="cancelGenerate"
            >
              <span class="mono">⏹</span>
              <span>停止生成</span>
            </button>
            <button
              v-else
              class="sbar-btn ss-btn-full"
              type="button"
              @click="resetAll"
            >
              <span class="mono">↻</span>
              <span>换产品</span>
            </button>
          </div>
        </aside>

        <!-- ─── 右侧阅读区 ─── -->
        <article class="reading reading-in-grid">
          <!-- 错误条 -->
          <div v-if="live.error" class="reading-err">
            <span class="re-tag mono">{{ live.error.error_type }}</span>
            <span class="re-text">{{
              live.error.user_hint || live.error.message
            }}</span>
            <button
              v-if="canRetry"
              class="re-retry"
              type="button"
              @click="doGenerate"
            >
              重试
            </button>
          </div>

          <!-- metadata chips -->
          <div v-if="metaChips.length" class="mp-meta">
            <span class="mp-meta-eyebrow mono"
              >STYLE ANCHORS · composer 选定风格</span
            >
            <div class="mp-meta-chips">
              <span v-for="c in metaChips" :key="c.k" class="mp-chip">
                <span class="mp-chip-k mono">{{ c.k }}</span>
                <span class="mp-chip-v">{{ c.v }}</span>
              </span>
            </div>
          </div>

          <!-- 重生成:改风格旋钮 + hint 重跑 composer(出图完成且已落库后可用) -->
          <MegaRegeneratePanel
            v-if="
              outputState === 'done' &&
              live.metadata &&
              live.historyId != null &&
              !live.error
            "
            :metadata="live.metadata"
            :busy="regenerating"
            :error="regenError"
            @regenerate="doRegenerateMega"
          />

          <!-- 模型识别:有内容 → 折叠;vision 进行中 → 假进度条 -->
          <section
            v-if="analysisText"
            class="mp-analysis"
            :class="{ open: showAnalysis }"
          >
            <button
              class="mp-analysis-bar"
              type="button"
              @click="showAnalysis = !showAnalysis"
            >
              <span class="mp-analysis-eyebrow mono">模型识别 · ANALYSIS</span>
              <span class="mp-analysis-hint"
                >点击查看视觉模型读到的产品卖点(仅审阅)</span
              >
              <span class="mp-analysis-spacer" />
              <span class="mp-analysis-toggle mono">{{
                showAnalysis ? "收起" : "展开"
              }}</span>
            </button>
            <pre v-if="showAnalysis" class="mp-analysis-body">{{
              analysisText
            }}</pre>
          </section>
          <div
            v-else-if="submitting && !live.error"
            class="rs-progress"
            data-running="true"
            style="--est-duration: 10s"
          >
            <div class="rs-progress-head">
              <span class="rs-progress-label">正在分析产品图像…</span>
              <span class="rs-progress-time mono">~10s</span>
            </div>
            <div class="rs-progress-track">
              <div class="rs-progress-fill" />
            </div>
          </div>

          <!-- 套图提示词主卡(composer active/done 时显示) -->
          <section
            v-if="stages.composer === 'active' || stages.composer === 'done'"
            class="mp-prompt"
          >
            <header class="mp-prompt-head">
              <div class="mp-toggle">
                <button
                  class="mp-toggle-btn"
                  :class="{ active: promptView === 'en' }"
                  type="button"
                  @click="promptView = 'en'"
                >
                  English<span class="mp-toggle-tag mono">粘贴</span>
                </button>
                <button
                  class="mp-toggle-btn"
                  :class="{ active: promptView === 'cn' }"
                  type="button"
                  @click="promptView = 'cn'"
                >
                  中文<span class="mp-toggle-tag mono">审阅</span>
                </button>
              </div>
              <span class="mp-prompt-spacer" />
              <button
                class="mp-btn mp-btn-primary"
                :disabled="!live.megapromptEn"
                @click="copyEN"
              >
                <IconCopy /><span>复制英文</span>
              </button>
              <button
                class="mp-btn mp-btn-ghost"
                :disabled="!live.megapromptCn"
                @click="copyCN"
              >
                <IconGlobe /><span>复制中文</span>
              </button>
            </header>

            <div
              class="mp-note"
              :data-tone="promptView === 'cn' ? 'warn' : 'info'"
            >
              <span v-if="promptView === 'en'">
                <b>复制英文</b> → 粘到 ChatGPT Image 2 网页端输入框 → 一次出 6
                张图。 不要在这里改写, 要调整直接去 ChatGPT 里追问。
              </span>
              <span v-else>
                中文版<b>仅供审阅</b>判断意图是否符合预期,
                <b>请勿粘贴到 ChatGPT</b>。
              </span>
            </div>

            <!-- composer 进行中 → 假进度条;英文未到 → 等待;否则正文 -->
            <div
              v-if="!live.megapromptEn"
              class="rs-progress"
              data-running="true"
              style="--est-duration: 8s"
            >
              <div class="rs-progress-head">
                <span class="rs-progress-label">正在组装套图提示词…</span>
                <span class="rs-progress-time mono">~8s</span>
              </div>
              <div class="rs-progress-track">
                <div class="rs-progress-fill" />
              </div>
            </div>
            <pre
              v-else-if="promptView === 'cn' && !live.megapromptCn"
              class="mp-prompt-body mp-prompt-pending"
            >
中文镜像翻译中…(英文已就绪, 可先切到 English 复制粘贴)</pre
            >
            <pre v-else class="mp-prompt-body" :data-view="promptView">{{
              displayPrompt
            }}</pre>
          </section>

          <!-- 竞品洞察(仅传了竞品 URL 时) -->
          <section
            v-if="hasCompetitor && (competitorInsightsText || live.competitor)"
            class="mp-analysis"
            :class="{ open: showCompetitor }"
          >
            <button
              class="mp-analysis-bar"
              type="button"
              @click="showCompetitor = !showCompetitor"
            >
              <span class="mp-analysis-eyebrow mono"
                >竞品洞察 · COMPETITOR</span
              >
              <span class="mp-analysis-hint">
                <template v-if="live.competitor && live.competitor.ok">
                  {{ live.competitor.title || "已抓取竞品" }} ·
                  {{ live.competitor.bullets || 0 }} 卖点
                </template>
                <template v-else-if="live.competitor"
                  >未抓到竞品文字(已降级, 不影响出图)</template
                >
                <template v-else>抓取中…</template>
              </span>
              <span class="mp-analysis-spacer" />
              <span
                v-if="competitorInsightsText"
                class="mp-analysis-toggle mono"
              >
                {{ showCompetitor ? "收起" : "展开" }}
              </span>
            </button>
            <pre
              v-if="showCompetitor && competitorInsightsText"
              class="mp-analysis-body"
              >{{ competitorInsightsText }}</pre
            >
          </section>
        </article>
      </div>
    </Transition>
  </section>
</template>

<style scoped lang="scss">
.mega {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

/* ═══════════════ COMPOSER (复用「分析」tab 的 §3.12 inspector 手势) ═══════════════ */
.composer {
  position: relative;
  background: linear-gradient(
    145deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    color-mix(in srgb, var(--surface-panel) 88%, var(--surface-base))
  );
  border: 1px solid color-mix(in srgb, var(--line) 94%, var(--brand-600));
  border-radius: calc(var(--radius-lg) + 10px);
  padding: 18px;
  overflow: hidden;
  transform-origin: top center;
  box-shadow: 0 18px 48px color-mix(in srgb, var(--ink-900) 10%, transparent);
}
.cmp-head {
  display: none;
}
.cmp-eyebrow {
  font-size: 15px;
  letter-spacing: 0;
  color: var(--ink-strong);
  font-weight: 650;
}
.cmp-eyebrow-pipe {
  font-size: 13px;
  color: var(--ink-300);
}
.cmp-eyebrow-sub {
  font-size: 13.5px;
  color: var(--ink-body);
  letter-spacing: -0.005em;
}
.cmp-eyebrow-spacer {
  flex: 1;
}
.cmp-eyebrow-time {
  font-size: 11.5px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 500;
}

.cmp-body {
  display: grid;
  grid-template-columns: minmax(360px, 1fr) minmax(320px, 410px);
  gap: 18px;
  align-items: stretch;
}
.cmp-image {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.cmp-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-height: 100%;
  padding: 18px;
  background: linear-gradient(
    180deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    color-mix(in srgb, var(--surface-base) 86%, var(--surface-panel))
  );
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  border-radius: calc(var(--radius-lg) + 8px);
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--ink-0) 82%, transparent),
    0 10px 28px color-mix(in srgb, var(--ink-900) 6%, transparent);
}
.cmp-panel-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 15px;
  line-height: 1.2;
  font-weight: 720;
  color: var(--ink-strong);
  letter-spacing: -0.01em;

  &::before {
    content: "";
    width: 8px;
    height: 8px;
    border-radius: 999px;
    background: var(--brand-600);
    box-shadow: 0 0 0 5px color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
}
.cmp-label {
  font-size: 13.5px;
  letter-spacing: 0;
  color: var(--ink-muted);
  font-weight: 650;
  margin-top: 6px;
  &:first-of-type {
    margin-top: 0;
  }
}
.cmp-label-opt {
  margin-left: 6px;
  padding: 1px 5px;
  font-size: 10px;
  letter-spacing: 0.1em;
  color: var(--ink-muted);
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: 3px;
}
.cmp-input-wrap {
  position: relative;
  border-radius: var(--radius-sm);
  transition: background 0.6s ease-out;
  &.is-autofilled {
    animation: cmp-autofill-flash 0.8s ease-out;
  }
}
@keyframes cmp-autofill-flash {
  0% {
    background: color-mix(in srgb, var(--brand-600) 15%, transparent);
  }
  100% {
    background: transparent;
  }
}
.cmp-input {
  width: 100%;
  padding: 14px 16px;
  font-size: 15px;
  font-family: var(--font-sans);
  font-weight: 500;
  background: color-mix(in srgb, var(--surface-panel) 88%, var(--surface-base));
  border: 1px solid color-mix(in srgb, var(--line) 84%, transparent);
  border-radius: calc(var(--radius-lg) + 2px);
  color: var(--ink-strong);
  letter-spacing: -0.005em;
  transition:
    border-color 0.15s,
    background 0.15s,
    box-shadow 0.15s;
  &::placeholder {
    color: var(--ink-faint);
    font-weight: 400;
  }
  &:focus {
    outline: none;
    border-color: var(--brand-600);
    background: var(--surface-panel);
    box-shadow:
      0 0 0 4px color-mix(in srgb, var(--brand-600) 10%, transparent),
      0 10px 24px color-mix(in srgb, var(--brand-600) 9%, transparent);
  }
}
.cmp-counter {
  position: absolute;
  right: 14px;
  top: 50%;
  transform: translateY(-50%);
  font-size: 12px;
  color: var(--ink-faint);
  pointer-events: none;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  i {
    font-style: normal;
    opacity: 0.55;
    margin-left: 1px;
  }
}
.cmp-action {
  display: flex;
  gap: 10px;
  margin-top: auto;
  padding-top: 12px;
}
.cmp-submit {
  flex: 1;
  padding: 15px 24px;
  font-size: 16px;
  font-weight: 720;
  font-family: var(--font-sans);
  background: linear-gradient(135deg, var(--brand-500), var(--brand-700));
  color: var(--ink-0);
  border: 1px solid color-mix(in srgb, var(--brand-600) 72%, var(--brand-300));
  border-radius: calc(var(--radius-lg) + 4px);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  letter-spacing: 0;
  box-shadow: 0 16px 34px color-mix(in srgb, var(--brand-600) 22%, transparent);
  transition:
    opacity 0.15s,
    transform 0.12s ease-out,
    box-shadow 0.15s ease-out;
  &:hover:not(:disabled) {
    transform: translateY(-1px);
    box-shadow: 0 20px 42px
      color-mix(in srgb, var(--brand-600) 28%, transparent);
  }
  &:active:not(:disabled) {
    transform: translateY(1px);
  }
  &:disabled {
    opacity: 0.42;
    cursor: not-allowed;
    box-shadow: none;
  }
}
.cmp-submit-text {
  letter-spacing: 0.01em;
}
.cmp-submit-arrow {
  font-size: 17px;
  font-weight: 600;
  transition: transform 0.18s ease-out;
}
.cmp-submit:hover:not(:disabled) .cmp-submit-arrow {
  transform: translateX(4px);
}
.cmp-reset {
  padding: 0 18px;
  font-size: 14px;
  font-weight: 500;
  font-family: var(--font-sans);
  background: color-mix(in srgb, var(--surface-panel) 74%, transparent);
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  color: var(--ink-muted);
  border-radius: calc(var(--radius-lg) + 4px);
  cursor: pointer;
  transition: all 0.15s;
  &:hover {
    color: var(--ink-strong);
    border-color: var(--ink-muted);
  }
}

/* ─── composer ↔ result-grid 折叠/展开过渡(照搬分析 tab) ─── */
.composer-flip-enter-active,
.composer-flip-leave-active {
  overflow: hidden;
}
.composer-flip-enter-active {
  transition:
    opacity 320ms ease-out,
    transform 380ms cubic-bezier(0.34, 1.56, 0.64, 1),
    max-height 380ms cubic-bezier(0.34, 1.56, 0.64, 1);
}
.composer-flip-leave-active {
  transition:
    opacity 200ms ease-in,
    transform 280ms cubic-bezier(0.55, 0, 0.55, 1),
    max-height 280ms cubic-bezier(0.55, 0, 0.55, 1);
}
.composer-flip-enter-from,
.composer-flip-leave-to {
  opacity: 0;
  transform: translateY(-6px) scale(0.985);
  max-height: 0;
}
.composer-flip-enter-to,
.composer-flip-leave-from {
  opacity: 1;
  transform: translateY(0) scale(1);
  max-height: 1200px;
}

/* ═══════════════ 错误条 ═══════════════ */
.mp-err {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 18px;
  padding: 12px 16px;
  background: color-mix(in srgb, var(--danger) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
  border-radius: var(--radius-sm);
}
.mp-err-tag {
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--danger);
  font-weight: 700;
  flex-shrink: 0;
}
.mp-err-text {
  flex: 1;
  font-size: 13.5px;
  color: var(--ink-strong);
  line-height: 1.5;
}
.mp-err-retry {
  padding: 5px 14px;
  font-size: 11.5px;
  font-weight: 600;
  font-family: var(--font-mono);
  letter-spacing: 0.1em;
  background: var(--surface-panel);
  border: 1px solid var(--danger);
  color: var(--danger);
  border-radius: var(--radius-sm);
  cursor: pointer;
  &:hover {
    background: color-mix(in srgb, var(--danger) 8%, var(--surface-panel));
  }
}

/* ═══════════════ RESULT GRID:左 sticky 侧栏 + 右阅读区(照搬分析 tab) ═══════════════ */
.result-grid {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 28px;
  align-items: start;
}

.stream-side {
  position: sticky;
  top: 16px;
  align-self: start;
  z-index: 1;
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);

  max-height: calc(100vh - 32px);
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--ink-faint) 50%, transparent)
    transparent;
  &::-webkit-scrollbar {
    width: 6px;
  }
  &::-webkit-scrollbar-thumb {
    background: color-mix(in srgb, var(--ink-faint) 35%, transparent);
    border-radius: 3px;
  }

  .result-grid[data-state="streaming"] & {
    border-color: color-mix(in srgb, var(--brand-600) 24%, var(--line));
  }
  .result-grid[data-state="done"] & {
    border-color: color-mix(in srgb, var(--success) 24%, var(--line));
  }
}

.ss-image {
  position: relative;
  width: 100%;
  aspect-ratio: 1 / 1;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  img {
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
}
.ss-image-empty {
  font-size: 11px;
  letter-spacing: 0.2em;
  color: var(--ink-faint);
  font-weight: 500;
}
.ss-image-badge {
  position: absolute;
  top: 8px;
  right: 8px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 9px;
  font-size: 11px;
  letter-spacing: 0.12em;
  font-weight: 600;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  background: color-mix(in srgb, var(--surface-panel) 92%, transparent);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  backdrop-filter: blur(6px);

  &[data-state="streaming"] {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 30%, var(--line));
  }
  &[data-state="done"] {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 30%, var(--line));
  }
}

.ss-name {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}
.ss-name-text {
  font-size: 17px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
  line-height: 1.35;
  word-break: break-word;
}
.ss-name-sub {
  font-size: 11.5px;
  letter-spacing: 0.04em;
  color: var(--ink-faint);
  word-break: break-all;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.ss-name-dim {
  font-size: 11.5px;
  letter-spacing: 0.04em;
  color: var(--ink-muted);
}

.ss-step-headline {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding: 8px 12px;
  margin-bottom: 10px;
  background: color-mix(in srgb, var(--brand-600) 6%, transparent);
  border-left: 3px solid var(--brand-600);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;

  .ss-step-num {
    font-size: 10.5px;
    letter-spacing: 0.14em;
    color: var(--brand-600);
    font-weight: 600;
    flex-shrink: 0;
  }
  .ss-step-label {
    font-size: 14px;
    color: var(--ink-strong);
    font-weight: 500;
    line-height: 1.3;
  }
}

.ss-progress {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--line);
}
.ss-progress-row {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 3px 0 3px 8px;
  transition: all 0.15s ease-out;

  &[data-active="true"] {
    .ss-progress-label {
      color: var(--brand-600);
      font-weight: 600;
    }
    &::before {
      content: "";
      position: absolute;
      left: 0;
      top: 4px;
      bottom: 4px;
      width: 2px;
      background: var(--brand-600);
      border-radius: 1px;
    }
  }
}
.ss-progress-label {
  font-size: 11.5px;
  letter-spacing: 0.12em;
  color: var(--ink-muted);
  font-weight: 500;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

.ss-status {
  font-size: 11.5px;
  letter-spacing: 0.16em;
  color: var(--ink-muted);
  font-weight: 500;
  line-height: 1.55;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  padding-bottom: 4px;
}

.ss-actions {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ss-btn-full {
  width: 100%;
  justify-content: center;
}

/* dot 颜色规则(照搬 .sbar-dot) */
.sbar-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--line);
  border: 1px solid var(--line);
  transition: all 0.2s;

  &[data-state="active"] {
    background: var(--brand-600);
    border-color: var(--brand-600);
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--brand-600) 30%, transparent);
    animation: sbar-dot-pulse 1.3s ease-in-out infinite;
  }
  &[data-state="done"] {
    background: var(--success);
    border-color: var(--success);
  }
  &[data-state="failed"] {
    background: var(--danger);
    border-color: var(--danger);
  }
}
@keyframes sbar-dot-pulse {
  0%,
  100% {
    box-shadow: 0 0 0 0 color-mix(in srgb, var(--brand-600) 36%, transparent);
  }
  50% {
    box-shadow: 0 0 0 5px color-mix(in srgb, var(--brand-600) 0%, transparent);
  }
}

.sbar-btn {
  padding: 7px 13px;
  font-size: 13px;
  font-weight: 500;
  font-family: var(--font-sans);
  background: var(--surface-panel);
  border: 1px solid var(--line);
  color: var(--ink-strong);
  border-radius: var(--radius-sm);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: all 0.15s;
  letter-spacing: -0.005em;
  .mono {
    color: var(--brand-600);
    font-size: 14px;
    font-weight: 500;
  }
  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }

  &.sbar-btn-edit {
    .mono {
      color: var(--brand-600);
    }
  }
  &.sbar-btn-stop {
    border-color: color-mix(in srgb, var(--danger) 40%, var(--line));
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 5%, var(--surface-panel));
    font-weight: 600;
    .mono {
      color: var(--danger);
    }
    &:hover {
      background: var(--danger);
      color: #fff;
      border-color: var(--danger);
      box-shadow: 0 2px 8px color-mix(in srgb, var(--danger) 30%, transparent);
      .mono {
        color: #fff;
      }
    }
  }
}

/* ═══════════════ 错误条(reading 区) ═══════════════ */
.reading-err {
  margin: 0 0 16px;
  padding: 12px 16px;
  border-radius: var(--radius-sm);
  display: flex;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  background: color-mix(in srgb, var(--danger) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
}
.re-tag {
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--danger);
  font-weight: 700;
  flex-shrink: 0;
}
.re-text {
  flex: 1;
  font-size: 13px;
  color: var(--ink-strong);
  line-height: 1.5;
}
.re-retry {
  padding: 5px 12px;
  font-size: 11.5px;
  font-weight: 600;
  font-family: var(--font-mono);
  letter-spacing: 0.1em;
  background: var(--surface-panel);
  border: 1px solid var(--danger);
  color: var(--danger);
  border-radius: var(--radius-sm);
  cursor: pointer;
  &:hover {
    background: color-mix(in srgb, var(--danger) 8%, var(--surface-panel));
  }
}

/* ═══════════════ READING 区 ═══════════════ */
.reading {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 20px;
  &.reading-in-grid {
    max-width: none;
    margin: 0;
  }
}

/* metadata chips */
.mp-meta {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
.mp-meta-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 600;
}
.mp-meta-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.mp-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 12px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  max-width: 100%;
}
.mp-chip-k {
  font-size: 10px;
  letter-spacing: 0.14em;
  color: var(--brand-600);
  font-weight: 600;
  flex-shrink: 0;
}
.mp-chip-v {
  font-size: 13px;
  color: var(--ink-body);
  letter-spacing: 0;
  word-break: break-word;
}

/* analysis / competitor 折叠(§3.8 内嵌折叠面板) */
.mp-analysis {
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--surface-panel);
  transition: border-color 0.15s ease-out;
  &.open {
    border-color: color-mix(in srgb, var(--brand-600) 24%, transparent);
  }
}
.mp-analysis-bar {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 18px;
  background: transparent;
  border: 0;
  cursor: pointer;
  font-family: inherit;
  text-align: left;
  transition: background 0.12s ease-out;
  &:hover {
    background: var(--surface-sunken);
  }
}
.mp-analysis-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
  flex-shrink: 0;
}
.mp-analysis-hint {
  font-size: 12.5px;
  color: var(--ink-muted);
}
.mp-analysis-spacer {
  flex: 1;
}
.mp-analysis-toggle {
  font-size: 11px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 500;
}
.mp-analysis-body {
  margin: 0;
  padding: 16px 20px;
  border-top: 1px solid var(--line);
  background: color-mix(in srgb, var(--brand-600) 3%, transparent);
  font-family: var(--font-sans);
  font-size: 13.5px;
  line-height: 1.75;
  color: var(--ink-body);
  white-space: pre-wrap;
  word-break: break-word;
}

/* mega prompt 主卡 */
.mp-prompt {
  display: flex;
  flex-direction: column;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.mp-prompt-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line);
  background: var(--surface-panel);
}
.mp-prompt-spacer {
  flex: 1;
}

.mp-toggle {
  display: inline-flex;
  padding: 3px;
  gap: 2px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}
.mp-toggle-btn {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 14px;
  background: transparent;
  border: 0;
  border-radius: 2px;
  cursor: pointer;
  font-family: var(--font-sans);
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink-muted);
  transition: all 0.15s ease-out;
  &:hover:not(.active) {
    color: var(--ink-strong);
  }
  &.active {
    background: var(--brand-600);
    color: #fff;
  }
}
.mp-toggle-tag {
  font-size: 10px;
  letter-spacing: 0.1em;
  opacity: 0.7;
}

.mp-note {
  padding: 9px 18px;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--ink-body);
  border-bottom: 1px solid var(--line);
  b {
    font-weight: 600;
    color: var(--ink-strong);
  }
  &[data-tone="info"] {
    background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  }
  &[data-tone="warn"] {
    background: color-mix(in srgb, var(--warning) 8%, transparent);
    b {
      color: var(--warning);
    }
  }
}

.mp-prompt-body {
  margin: 0;
  padding: 20px 24px;
  font-family: var(--font-sans);
  font-size: 14.5px;
  line-height: 1.8;
  color: var(--ink-strong);
  background: var(--surface-panel);
  white-space: pre-wrap;
  word-break: break-word;
  letter-spacing: 0;
  max-height: 540px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--ink-faint) 50%, transparent)
    transparent;
  &::-webkit-scrollbar {
    width: 7px;
  }
  &::-webkit-scrollbar-thumb {
    background: color-mix(in srgb, var(--ink-faint) 35%, transparent);
    border-radius: 3px;
  }
  &[data-view="cn"] {
    color: var(--ink-body);
  }
}
.mp-prompt-pending {
  color: var(--ink-muted);
  font-style: italic;
  max-height: none;
}

/* 假进度条(照搬分析 tab .rs-progress) */
.rs-progress {
  padding: 14px 16px 13px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
.mp-prompt .rs-progress {
  border: 0;
  border-radius: 0;
  background: var(--surface-base);
}
.rs-progress-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.rs-progress-label {
  font-size: 13.5px;
  color: var(--ink-body);
  font-weight: 500;
  letter-spacing: 0;
}
.rs-progress-time {
  font-size: 11px;
  color: var(--ink-faint);
  letter-spacing: 0.06em;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.rs-progress-track {
  height: 3px;
  background: var(--surface-sunken);
  border-radius: 2px;
  overflow: hidden;
}
.rs-progress-fill {
  height: 100%;
  width: 0;
  background: var(--brand-600);
  border-radius: 2px;
  box-shadow: 0 0 8px 0 color-mix(in srgb, var(--brand-600) 35%, transparent);
}
.rs-progress[data-running="true"] .rs-progress-fill {
  animation: rs-fake-progress var(--est-duration, 10s)
    cubic-bezier(0.25, 0.46, 0.45, 0.94) forwards;
}
@keyframes rs-fake-progress {
  0% {
    width: 0%;
  }
  100% {
    width: 90%;
  }
}

/* 按钮三档(跟「分析」tab 一致) */
.mp-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-family: var(--font-sans);
  font-size: 12.5px;
  font-weight: 500;
  padding: 8px 14px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s;
  letter-spacing: 0.01em;
  white-space: nowrap;
  flex-shrink: 0;
  svg {
    width: 14px;
    height: 14px;
    flex-shrink: 0;
  }
}
.mp-btn-primary {
  background: var(--brand-600);
  color: #fff;
  border: 1px solid var(--brand-600);
  &:hover:not(:disabled) {
    background: var(--brand-700);
    border-color: var(--brand-700);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}
.mp-btn-ghost {
  background: transparent;
  border: 1px solid var(--line);
  color: var(--ink-strong);
  &:hover:not(:disabled) {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

/* ═══════════════ 响应式(照搬分析 tab) ═══════════════ */
@media (max-width: 1080px) {
  .cmp-body {
    grid-template-columns: 1fr;
    gap: 18px;
  }
  .cmp-form {
    min-height: auto;
  }

  .result-grid {
    grid-template-columns: 1fr;
    gap: 20px;
  }
  .stream-side {
    position: static;
    display: grid;
    grid-template-columns: 200px 1fr;
    gap: 18px;
    padding: 16px;
    max-height: none;
  }
  .ss-image {
    max-width: 200px;
    grid-row: span 5;
  }
  .ss-name {
    padding-bottom: 12px;
  }
  .ss-progress {
    padding-bottom: 12px;
  }
  .ss-actions {
    flex-direction: row;
  }
}
@media (max-width: 720px) {
  .composer {
    padding: 14px;
  }
  .cmp-eyebrow-time {
    display: none;
  }
  .stream-side {
    grid-template-columns: 1fr;
  }
  .ss-image {
    max-width: none;
    grid-row: auto;
  }
  .ss-actions {
    flex-direction: column;
  }
}
</style>
