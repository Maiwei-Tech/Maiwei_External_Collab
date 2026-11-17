<script setup lang="ts">
/**
 * 商品图 AI 工作台 — 独立工具页(左输入 / 右输出 工作站布局)。
 *
 * 上传白底产品图 + 输入产品名 → 调用后端 /api/prompt-gen/analyze
 * → 12-18 秒返回中文卖点 / 英文卖点 / Nano Banana 出图提示词。
 *
 * 布局:
 *   左栏(sticky 420px):INPUT —— 图、名、生成按钮、进度
 *   右栏(1fr):       OUTPUT —— 空态 / 加载 / 3 段结果 + meta
 *
 * STYLE.md:无 page-head 折叠、token only、mono eyebrow、字号红线 ≥14px(输出正文)
 */
import {
  ref,
  computed,
  onBeforeUnmount,
  onMounted,
  reactive,
  watch
} from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  analyzeStream,
  listHistory,
  regeneratePrompt,
  listDrawDevHistory,
  type HistoryRow,
  type Angle,
  type ImagePromptResult,
  type StreamEvent,
  type AnalyzeStreamController,
  type DrawDevHistoryRow
} from "@/api/prompt-gen";
import { useUserStoreHook } from "@/store/modules/user";
import { getToken } from "@/utils/auth";
import { useRoute, useRouter } from "vue-router";

import UploadCard from "./components/UploadCard.vue";
import ResultPanel from "./components/ResultPanel.vue";
import HistoryGrid from "./components/HistoryGrid.vue";
import HistoryDetailDrawer from "./components/HistoryDetailDrawer.vue";
import DrawDevTab from "./components/DrawDevTab.vue";
import DrawDevHistoryGrid from "./components/DrawDevHistoryGrid.vue";
import DrawDevHistoryDetailDrawer from "./components/DrawDevHistoryDetailDrawer.vue";
import { useClipboard } from "@/composables/useClipboard";
import {
  fetchArtworkWorkbenchInput,
  type ArtworkWorkbenchInput,
  fetchArtworkGroupDrawdevInput,
  type ArtworkGroupDrawdevInput
} from "@/api/listing";

// —— Icons (RemixIcon via vite-plugin-icons, 按需 tree-shake) ——
// angle 类型 5 个变体, 给每段 prompt 独立 identity
import IconBox from "~icons/ri/box-3-line";
import IconMacro from "~icons/ri/focus-3-line";
import IconScene from "~icons/ri/landscape-line";
import IconAngle from "~icons/ri/compass-3-line";
import IconDefault from "~icons/ri/image-line";
// 按钮 icon
import IconCopy from "~icons/ri/file-copy-line";
import IconGlobe from "~icons/ri/global-line";
import IconRefresh from "~icons/ri/refresh-line";

defineOptions({ name: "PromptGen" });

// 统一文本复制(内置 navigator → execCommand fallback,内网 HTTP 也能用)
const { copy } = useClipboard();

/**
 * 按 angle.key 关键词智能选 icon — 给每段 prompt "独立 identity"。
 * 5 类:
 *   - hero / main / float / silhouette → Box(立方体)
 *   - detail / macro / close / texture / material → Macro(对焦圈)
 *   - lifestyle / scenario / scene / context / life → Scene(山景)
 *   - three / quarter / angle / perspective / side / view → Angle(光圈)
 *   - 其他 → Default(图像)
 */
function angleIconComp(key: string) {
  const k = (key || "").toLowerCase();
  if (/hero|main|float|silhouette/.test(k)) return IconBox;
  if (/detail|macro|close|texture|material/.test(k)) return IconMacro;
  if (/lifestyle|scenario|scene|context|life/.test(k)) return IconScene;
  if (/three|quarter|angle|perspective|side|view/.test(k)) return IconAngle;
  return IconDefault;
}

const userStore = useUserStoreHook();

/** 从 JWT payload 解出 user_id(sub 字段)。后端无独立 me id 字段时的兜底。 */
function decodeJwtSub(): number {
  try {
    const t = getToken()?.accessToken;
    if (!t) return 0;
    const seg = t.split(".")[1];
    const json = atob(seg.replace(/-/g, "+").replace(/_/g, "/"));
    return Number(JSON.parse(json).sub) || 0;
  } catch {
    return 0;
  }
}

const currentUserId = computed(() => decodeJwtSub());
const isAdmin = computed(() => {
  const roles = (userStore as any).roles ?? [];
  return (
    Array.isArray(roles) &&
    (roles.includes("admin") || roles.includes("super_admin"))
  );
});

// drawdev =「套图直出」(正式版,旧 8100 流程);drawdev_vnext =「套图直出 测试版」(Draw vNext)。
// 两个 tab 共用 DrawDevTab,各自只看、只提交自己那条流程的任务和历史。
type Tab = "analyze" | "drawdev" | "drawdev_vnext";
type WorkflowPanel = "generate" | "history";
type DrawDevInitialInput = {
  requestKey: string;
  sku: string;
  productName: string;
  dimensions: string;
  competitorUrl: string;
  mainImage: {
    base64: string;
    filename: string;
    preview: string;
    size: number;
  } | null;
  referenceImages?: {
    base64: string;
    filename: string;
    preview: string;
    size: number;
  }[];
};

// tab / 子面板同步进 URL query(?tab=&panel=),F5 刷新 / 分享链接都保持当前位置。
const route = useRoute();
const router = useRouter();
const TAB_VALUES: Tab[] = ["analyze", "drawdev", "drawdev_vnext"];
const PANEL_VALUES: WorkflowPanel[] = ["generate", "history"];
function _qv(v: unknown): string {
  return Array.isArray(v) ? String(v[0] ?? "") : v == null ? "" : String(v);
}
function _parseTab(v: unknown): Tab {
  const s = _qv(v);
  return (TAB_VALUES as string[]).includes(s) ? (s as Tab) : "analyze";
}
function _parsePanel(v: unknown): WorkflowPanel {
  const s = _qv(v);
  return (PANEL_VALUES as string[]).includes(s)
    ? (s as WorkflowPanel)
    : "generate";
}

const tab = ref<Tab>(_parseTab(route.query.tab));
const workflowPanels = reactive<Record<Tab, WorkflowPanel>>({
  analyze: "generate",
  drawdev: "generate",
  drawdev_vnext: "generate"
});
// 只恢复当前 tab 的子面板(其余 tab 不可见,进默认即可)
workflowPanels[tab.value] = _parsePanel(route.query.panel);
const drawDevInitialInput = ref<DrawDevInitialInput | null>(null);
let artworkSkuPrefillSeq = 0;
// 组导入用独立计数器:与单 SKU 分开,避免 watch 同轮先后调用时互相把对方的在途 seq 顶失效
let artworkGroupPrefillSeq = 0;

function syncTabToUrl(dropJobLink = false) {
  const query = { ...route.query };
  // 铃铛通知带来的 ?job= 只属于它来时的那个 tab。换 tab 还带着的话,另一个套图直出 tab
  // 挂载时会把不属于自己流程的任务打开(页面按 fullPath 重挂载,DrawDevTab 首次加载读它)。
  if (dropJobLink) delete query.job;
  router
    .replace({
      query: {
        ...query,
        tab: tab.value,
        panel: workflowPanels[tab.value]
      }
    })
    .catch(() => {}); // 忽略 NavigationDuplicated
}

function base64Size(base64: string): number {
  const normalized = (base64 || "").replace(/\s/g, "");
  const padding = normalized.endsWith("==")
    ? 2
    : normalized.endsWith("=")
      ? 1
      : 0;
  return Math.max(0, Math.floor((normalized.length * 3) / 4) - padding);
}

function toUploadImage(
  image: ArtworkWorkbenchInput["mainImage"],
  fallbackName: string
) {
  if (!image?.base64) return null;
  return {
    base64: image.base64,
    filename: image.filename || fallbackName,
    preview: `data:${image.contentType || "image/png"};base64,${image.base64}`,
    size: image.size ?? base64Size(image.base64)
  };
}

function toDrawDevInitialInput(
  input: ArtworkWorkbenchInput,
  requestKey: string
): DrawDevInitialInput {
  return {
    requestKey,
    sku: input.sku,
    productName: input.productName || input.sku || "",
    dimensions: input.dimensions || "",
    competitorUrl: input.competitorUrl || "",
    mainImage: toUploadImage(input.mainImage, `${input.sku || "sku"}-main.png`)
  };
}

function toDrawDevGroupInitialInput(
  input: ArtworkGroupDrawdevInput,
  requestKey: string
): DrawDevInitialInput {
  return {
    requestKey,
    sku: input.sku,
    productName: input.productName || input.sku || "",
    dimensions: input.dimensions || "",
    competitorUrl: input.competitorUrl || "",
    mainImage: toUploadImage(input.mainImage, `${input.sku || "sku"}-main.png`),
    referenceImages: (input.referenceImages || [])
      .map((r, i) => toUploadImage(r, `${input.sku || "sku"}-ref-${i + 1}.png`))
      .filter((r): r is NonNullable<typeof r> => !!r)
  };
}

function isActiveArtworkSkuPrefill(
  seq: number,
  path: string,
  source: string,
  sku: string
) {
  return (
    seq === artworkSkuPrefillSeq &&
    route.path === path &&
    _qv(route.query.source) === source &&
    _qv(route.query.sku).trim() === sku
  );
}

async function prefillDrawDevFromArtworkSkuRoute() {
  const source = _qv(route.query.source);
  const sku = _qv(route.query.sku).trim();
  const path = route.path;
  const seq = ++artworkSkuPrefillSeq;
  if (source !== "artwork-sku" || !sku) return;
  // 面板由 URL 决定;仅在 generate 面板时预填 —— 避免切到「历史」时被顶回 generate,
  // 也避免 lay-content 按 :key=fullPath 重挂载时在非 generate 面板做无谓的重取。
  if (workflowPanels.drawdev !== "generate") return;

  const requestKey = `artwork-sku:${sku}:${seq}`;

  try {
    // source=artwork-sku: only SKU context is fetched; existing AI images are not imported.
    const input = await fetchArtworkWorkbenchInput(sku);
    if (!isActiveArtworkSkuPrefill(seq, path, source, sku)) return;
    drawDevInitialInput.value = toDrawDevInitialInput(input, requestKey);
  } catch (e: any) {
    if (!isActiveArtworkSkuPrefill(seq, path, source, sku)) return;
    ElMessage.error(
      e?.response?.data?.detail || e?.message || "加载 SKU 作图上下文失败"
    );
  }
}

function isActiveArtworkGroupPrefill(
  seq: number,
  path: string,
  source: string,
  groupId: string
) {
  return (
    seq === artworkGroupPrefillSeq &&
    route.path === path &&
    _qv(route.query.source) === source &&
    _qv(route.query.groupId).trim() === groupId
  );
}

async function prefillDrawDevFromArtworkGroupRoute() {
  const source = _qv(route.query.source);
  const groupId = _qv(route.query.groupId).trim();
  const path = route.path;
  const seq = ++artworkGroupPrefillSeq;
  if (source !== "artwork-combo" || !groupId) return;
  if (workflowPanels.drawdev !== "generate") return;

  const requestKey = `artwork-combo:${groupId}:${seq}`;

  try {
    // source=artwork-combo: 代表 SKU 主图 + 其余组员主图作参考图,不导入已有 AI 套图。
    const input = await fetchArtworkGroupDrawdevInput(groupId);
    if (!isActiveArtworkGroupPrefill(seq, path, source, groupId)) return;
    drawDevInitialInput.value = toDrawDevGroupInitialInput(input, requestKey);
  } catch (e: any) {
    if (!isActiveArtworkGroupPrefill(seq, path, source, groupId)) return;
    ElMessage.error(
      e?.response?.data?.detail || e?.message || "加载组合作图上下文失败"
    );
  }
}

watch(
  () =>
    `${_qv(route.query.source)}\u0000${_qv(route.query.sku)}\u0000${_qv(route.query.groupId)}`,
  () => {
    void prefillDrawDevFromArtworkSkuRoute();
    void prefillDrawDevFromArtworkGroupRoute();
  },
  { immediate: true }
);

// ── 分析 tab 状态 ──
const productName = ref("");
const image = ref<{
  base64: string;
  filename: string;
  preview: string;
  size: number;
} | null>(null);
const submitting = ref(false);
const elapsed = ref(0);
let timer: any = null;

/**
 * 产品名是否刚被自动填(从文件名)— UI 闪一下 brand 灰底提示用户「可编辑」。
 * 800ms 后退回。
 */
const autofilled = ref(false);
// 6.5.2:autofilled 800ms timer,onBeforeUnmount 必须清,避免组件卸载后回调操作已 disposed 的 ref
const autofilledTimer = ref<ReturnType<typeof setTimeout> | null>(null);

/**
 * 控制 composer 显示。
 *  - outputState === 'idle'           → 永远显示 composer
 *  - outputState === 'streaming/done' → 默认 false(显示 sbar),用户点 sbar 上
 *                                       「编辑参数」按钮才切 true 把 composer 弹回来
 */
const showComposer = ref(false);

/**
 * 文件名 → 产品名美化:去扩展名 + `_/-` → 空格 + trim + 截 200 字符。
 * 保留原大小写(kitchenaid_mixer-pro → "kitchenaid mixer pro")。
 */
function prettyName(filename: string): string {
  let s = filename.replace(/\.[^.]+$/, "");
  s = s
    .replace(/[_\-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return s.slice(0, 200);
}

/**
 * UploadCard 成功落图时触发 — 仅在产品名为空时填,不覆盖用户已输入。
 */
function onImageLoaded(filename: string) {
  if (!productName.value.trim()) {
    productName.value = prettyName(filename);
    autofilled.value = true;
    if (autofilledTimer.value) clearTimeout(autofilledTimer.value);
    autofilledTimer.value = setTimeout(() => {
      autofilled.value = false;
      autofilledTimer.value = null;
    }, 800);
  }
}

// 流式状态 — 事件到达即增量更新,UI 渐进渲染
//  · live.cn / live.en 流过来填(目前后端一次性 set,不分 chunk)
//  · live.angles 在 angle_plan 事件后定型(顺序就是渲染顺序)
//  · live.prompts 按 key 索引,prompt 完一个填一个,UI 槽位等位填充
//  · live.warnings 累加
//  · live.error 硬失败时设,流停止
//  · result 是 persisted 事件带回的完整 HistoryRow,等同最终态
const live = reactive<{
  cn: string;
  en: string;
  angles: Angle[];
  prompts: Map<string, ImagePromptResult>;
  warnings: string[];
  error: { error_type: string; message: string } | null;
}>({
  cn: "",
  en: "",
  angles: [],
  prompts: new Map(),
  warnings: [],
  error: null
});

const result = ref<HistoryRow | null>(null);
let streamCtl: AnalyzeStreamController | null = null;

const canSubmit = computed(
  () =>
    !submitting.value && !!image.value && productName.value.trim().length > 0
);

/** 重置流式状态(开始新一次分析前调) */
function resetLive() {
  live.cn = "";
  live.en = "";
  live.angles = [];
  live.prompts = new Map();
  live.warnings = [];
  live.error = null;
  result.value = null;
}

function handleStreamEvent(ev: StreamEvent) {
  switch (ev.type) {
    case "analysis_cn":
      live.cn = ev.text || "";
      break;
    case "analysis_en":
      live.en = ev.text || "";
      break;
    case "angle_plan":
      live.angles = Array.isArray(ev.angles) ? ev.angles : [];
      break;
    case "image_prompt": {
      // prompts.set 不会触发 reactive — 用新 Map 替换
      const m = new Map(live.prompts);
      m.set(ev.key, {
        key: ev.key,
        ok: ev.ok,
        prompt: ev.prompt || "",
        prompt_cn: ev.prompt_cn || "",
        error: ev.error
      });
      live.prompts = m;
      break;
    }
    case "warning":
      if (ev.message) live.warnings.push(ev.message);
      break;
    case "error":
      live.error = {
        error_type: (ev as any).error_type,
        message: (ev as any).message
      };
      ElMessage.error(`[${(ev as any).error_type}] ${(ev as any).message}`);
      break;
    case "persisted":
      // 后端完成落库,带回完整 HistoryRow — 同步 result + 顺手刷新历史
      result.value = (ev as any).history;
      refreshHistory();
      break;
    case "done":
      // 由 analyzeStream 内部 reader 循环识别并 return,不需要在这里 do anything
      break;
  }
}

async function doAnalyze() {
  if (!canSubmit.value || !image.value) return;
  submitting.value = true;
  showComposer.value = false; // 提交后默认收起 composer,改用 sbar
  elapsed.value = 0;
  resetLive();
  timer = setInterval(() => (elapsed.value += 1), 1000);

  streamCtl = analyzeStream(
    {
      product_name: productName.value.trim(),
      image: { base64: image.value.base64, filename: image.value.filename }
    },
    handleStreamEvent
  );

  try {
    await streamCtl.done;
    // 流自然结束
    if (live.error) {
      // 错误已在 handleStreamEvent 里 ElMessage.error 过,不重复
    } else if (result.value) {
      const warnCount = live.warnings.length;
      if (warnCount > 0) {
        ElMessage.warning(`部分子任务失败(${warnCount} 条 warning),可重试`);
      } else {
        ElMessage.success("分析完成");
      }
    }
  } catch (e: any) {
    ElMessage.error(e?.message || "流读取失败");
  } finally {
    submitting.value = false;
    clearInterval(timer);
    timer = null;
    streamCtl = null;
  }
}

function cancelAnalyze() {
  if (streamCtl) {
    streamCtl.abort();
    ElMessage.info("已取消");
  }
}

function resetForm() {
  if (streamCtl) streamCtl.abort();
  image.value = null;
  productName.value = "";
  resetLive();
  showComposer.value = false;
}

/**
 * sbar 「编辑参数」按钮 — 把 composer 弹回来让用户继续改。
 *  - streaming 时:二次确认取消当前生成,确认后取消 + 展开 composer
 *  - done 时:不取消任何东西(读区保留),直接展开 composer 让用户改一遍重生成
 *  - image / productName 保留,允许用户在原内容上微调
 */
async function onEdit() {
  if (submitting.value) {
    try {
      await ElMessageBox.confirm("取消当前生成并返回编辑?", "确认", {
        confirmButtonText: "取消并编辑",
        cancelButtonText: "继续等结果",
        confirmButtonClass: "el-button--danger"
      });
    } catch {
      return;
    }
    cancelAnalyze();
  }
  showComposer.value = true;
}

// 渐进渲染 helpers
const liveCNHasContent = computed(() => live.cn.length > 0);
const liveENHasContent = computed(() => live.en.length > 0);
const liveAngleCount = computed(() => live.angles.length);
const livePromptDoneCount = computed(() => live.prompts.size);

/** 英文 prompt(下游 GPT Image 2 用)— 优先 live,落库后回 result。失败时返空。 */
function getPromptEN(key: string): string {
  const fromLive = live.prompts.get(key);
  if (fromLive) return fromLive.ok ? fromLive.prompt : "";
  const fromResult = result.value?.prompts?.find(p => p.key === key);
  if (fromResult) return fromResult.ok ? fromResult.prompt : "";
  return "";
}
/** 中文 prompt(给中文用户读懂)— 同样优先 live,fallback result。老记录可能空。 */
function getPromptCN(key: string): string {
  const fromLive = live.prompts.get(key);
  if (fromLive) return fromLive.ok ? fromLive.prompt_cn || "" : "";
  const fromResult = result.value?.prompts?.find(p => p.key === key);
  if (fromResult) return fromResult.ok ? fromResult.prompt_cn || "" : "";
  return "";
}
/** 失败时取 error 文本,成功 / pending 时返回空。 */
function getPromptError(key: string): string {
  const fromLive = live.prompts.get(key);
  if (fromLive) return fromLive.ok ? "" : fromLive.error || "未知错误";
  const fromResult = result.value?.prompts?.find(p => p.key === key);
  if (fromResult) return fromResult.ok ? "" : fromResult.error || "未知错误";
  return "";
}
function copyPromptEN(key: string) {
  const text = getPromptEN(key);
  if (!text) return;
  copy(text, "已复制英文 prompt");
}
function copyPromptCN(key: string) {
  const text = getPromptCN(key);
  if (!text) return;
  copy(text, "已复制中文 prompt");
}

/** 复制 CN / EN 任一段 */
function copyText(text: string, label: string) {
  if (!text) return;
  copy(text, `已复制 ${label}`);
}

// ────────────────────────────────────────────────────────────────────────────
// 单角度刷新 prompt — 调 /api/prompt-gen/regenerate(~3-5s, temperature=0.7)
// ────────────────────────────────────────────────────────────────────────────

/** 哪些 angle.key 当前在 regenerate 调用中。Set 而非 boolean,允许多 angle 并发刷新 */
const refreshing = ref(new Set<string>());

async function onRefreshAngle(angleKey: string) {
  if (refreshing.value.has(angleKey)) return; // 并发保护

  // 当前 angle 完整对象(streaming 时 live.angles 有,done 后 result.angles 有)
  const angle =
    live.angles.find(a => a.key === angleKey) ??
    result.value?.angles?.find(a => a.key === angleKey);
  if (!angle) return;

  // 弹 ElMessageBox.prompt 输 hint(可留空)
  let hint: string | null = null;
  try {
    const ans = await ElMessageBox.prompt(
      '可选: 输入方向提示 (例如 "更欧美风" / "冷色调" / "去掉所有人物");留空也行',
      `刷新「${angle.label_cn || angle.label}」`,
      {
        confirmButtonText: "刷新",
        cancelButtonText: "取消",
        inputPlaceholder: "留空 = 不带 hint",
        inputValidator: (v: string) =>
          !v || v.length <= 200 || "hint 最长 200 字符",
        inputValue: ""
      }
    );
    hint = (ans.value as string).trim() || null;
  } catch {
    return; // 用户取消
  }

  // 找出 product_name / analysis_cn(优先当前页表单, fallback result)
  const pName = productName.value.trim() || result.value?.product_name || "";
  const aCn = live.cn || result.value?.analysis_cn || "";
  if (!pName || !aCn) {
    ElMessage.warning("当前没有可用的产品名或卖点分析,无法刷新");
    return;
  }

  // 标记 refreshing — Vue 不感知 Set 内部变动,要重新赋值
  refreshing.value = new Set(refreshing.value).add(angleKey);
  try {
    const res: any = await regeneratePrompt({
      product_name: pName,
      analysis_cn: aCn,
      angle: {
        key: angle.key,
        label: angle.label,
        description: angle.description,
        rationale: angle.rationale,
        source: angle.source
      } as Angle,
      hint
    });
    const data = res.data ?? res; // 适配 axios 拦截器
    // 用新 prompt 覆盖 live.prompts(响应式 Map 重赋触发 reactivity)
    const newMap = new Map(live.prompts);
    newMap.set(angleKey, {
      key: data.key,
      ok: true,
      prompt: data.prompt || "",
      prompt_cn: data.prompt_cn || "",
      error: null
    });
    live.prompts = newMap;
    // 同步到 result.prompts(如果存在),保证关掉后再看还是新版
    if (result.value?.prompts) {
      const idx = result.value.prompts.findIndex(p => p.key === angleKey);
      const newEntry: ImagePromptResult = {
        key: data.key,
        ok: true,
        prompt: data.prompt || "",
        prompt_cn: data.prompt_cn || "",
        error: null
      };
      if (idx >= 0) result.value.prompts[idx] = newEntry;
      else result.value.prompts.push(newEntry);
    }
    ElMessage.success(`已刷新「${angle.label_cn || angle.label}」`);
  } catch (e: any) {
    // 后端把上游错误透传成 {detail: {error_type, message}} 形式
    const detail = e?.response?.data?.detail ?? e?.response?.data;
    const errType = detail?.error_type;
    if (errType === "PROMPT_ERROR") {
      ElMessage.error("上游 writer LLM 返回无效, 请稍后再试");
    } else if (errType === "VALIDATION_ERROR") {
      ElMessage.error("参数校验失败 (上游)");
    } else {
      ElMessage.error(
        `刷新失败: ${detail?.message || e?.message || "未知错误"}`
      );
    }
  } finally {
    const s = new Set(refreshing.value);
    s.delete(angleKey);
    refreshing.value = s;
  }
}

/** 文本统一访问器(优先 live,fallback result),给 reading-section 渲染用 */
const cnText = computed(() => live.cn || result.value?.analysis_cn || "");
const enText = computed(() => live.en || result.value?.analysis_en || "");

/** 5 个 angle 的显示数据 — streaming 用 live,done 用 result */
const displayedAngles = computed(() =>
  live.angles.length ? live.angles : result.value?.angles || []
);

/** 用于 status bar 的 5 个 prompt 进度点 */
const promptProgressDots = computed(() => {
  const total = displayedAngles.value.length || 5;
  const dots: Array<"done" | "failed" | "pending"> = [];
  for (let i = 0; i < total; i++) {
    const a = displayedAngles.value[i];
    if (!a) {
      dots.push("pending");
      continue;
    }
    const r =
      live.prompts.get(a.key) ||
      result.value?.prompts.find(p => p.key === a.key);
    if (!r) dots.push("pending");
    else dots.push(r.ok ? "done" : "failed");
  }
  return dots;
});

/** 5 段 prompt 是否全到位(用来决定 footer "已生成" 文案) */
const allPromptsArrived = computed(() => {
  if (live.angles.length === 0) return false;
  return live.angles.every(a => live.prompts.has(a.key));
});

// 离页时强制取消正在进行的流,避免后台残留
onBeforeUnmount(() => {
  if (streamCtl) streamCtl.abort();
  if (timer) clearInterval(timer);
  if (autofilledTimer.value) clearTimeout(autofilledTimer.value);
});

// ── 历史 tab 状态 ──
const histLoading = ref(false);
const histRows = ref<HistoryRow[]>([]);
const histTotal = ref(0);
const histQuery = ref("");
const histMine = ref(false);
const histLimit = 50;
const histOffset = ref(0);

async function refreshHistory() {
  histLoading.value = true;
  try {
    const r: any = await listHistory({
      limit: histLimit,
      offset: histOffset.value,
      q: histQuery.value.trim() || undefined,
      mine: histMine.value ? 1 : 0
    });
    const body = (r.data ?? r) as { items: HistoryRow[]; total: number };
    histRows.value = body.items;
    histTotal.value = body.total;
  } catch (e: any) {
    ElMessage.error("历史加载失败");
  } finally {
    histLoading.value = false;
  }
}

function onSearch() {
  histOffset.value = 0;
  refreshHistory();
}

function refreshWorkflowHistory(t: Tab) {
  if (t === "analyze") refreshHistory();
  if (t === "drawdev") refreshDrawDevHistory();
  if (t === "drawdev_vnext") refreshVNextHistory();
}

function onTabChange(t: Tab) {
  const switching = t !== tab.value;
  tab.value = t;
  if (workflowPanels[t] === "history") refreshWorkflowHistory(t);
  syncTabToUrl(switching);
}

function setWorkflowPanel(t: Tab, panel: WorkflowPanel) {
  workflowPanels[t] = panel;
  if (panel === "history") refreshWorkflowHistory(t);
  syncTabToUrl();
}

onMounted(() => {
  // 从 URL 恢复出来若是历史面板,主动拉一次历史(否则历史区空白)
  if (workflowPanels[tab.value] === "history")
    refreshWorkflowHistory(tab.value);
});

// ── 详情抽屉 ──
const drawerOpen = ref(false);
const drawerRow = ref<HistoryRow | null>(null);

function openDrawer(r: HistoryRow) {
  drawerRow.value = r;
  drawerOpen.value = true;
}

function onDeleted(id: number) {
  histRows.value = histRows.value.filter(r => r.id !== id);
  histTotal.value = Math.max(0, histTotal.value - 1);
  if (result.value?.id === id) result.value = null;
}

// ── 套图直出历史 tab 状态 ──
const drawdevHistLoading = ref(false);
const drawdevHistRows = ref<DrawDevHistoryRow[]>([]);
const drawdevHistTotal = ref(0);
const drawdevHistQuery = ref("");
const drawdevHistMine = ref(false);
const drawdevHistLimit = 50;
const drawdevHistOffset = ref(0);

async function refreshDrawDevHistory() {
  drawdevHistLoading.value = true;
  try {
    const r: any = await listDrawDevHistory({
      limit: drawdevHistLimit,
      offset: drawdevHistOffset.value,
      q: drawdevHistQuery.value.trim() || undefined,
      mine: drawdevHistMine.value ? 1 : 0,
      engine: "legacy"
    });
    const body = (r.data ?? r) as { items: DrawDevHistoryRow[]; total: number };
    drawdevHistRows.value = body.items;
    drawdevHistTotal.value = body.total;
  } catch {
    ElMessage.error("套图直出历史加载失败");
  } finally {
    drawdevHistLoading.value = false;
  }
}

function onDrawDevSearch() {
  drawdevHistOffset.value = 0;
  refreshDrawDevHistory();
}

// 套图直出出图成功落库 → 角标 +1;若正停在该 tab 则整列表刷新
function onDrawDevPersisted(_row: DrawDevHistoryRow) {
  drawdevHistTotal.value += 1;
  if (tab.value === "drawdev" && workflowPanels.drawdev === "history")
    refreshDrawDevHistory();
}

const drawdevDrawerOpen = ref(false);
const drawdevDrawerRow = ref<DrawDevHistoryRow | null>(null);

function openDrawDevDrawer(r: DrawDevHistoryRow) {
  drawdevDrawerRow.value = r;
  drawdevDrawerOpen.value = true;
}

function onDrawDevDeleted(id: number) {
  drawdevHistRows.value = drawdevHistRows.value.filter(r => r.id !== id);
  drawdevHistTotal.value = Math.max(0, drawdevHistTotal.value - 1);
}

function onDrawDevUpdated(row: DrawDevHistoryRow) {
  const index = drawdevHistRows.value.findIndex(item => item.id === row.id);
  if (index >= 0) drawdevHistRows.value[index] = row;
  if (drawdevDrawerRow.value?.id === row.id) drawdevDrawerRow.value = row;
}

// ── 套图直出 测试版(vNext)历史:与正式版分开取、分开计数 ──
const vnextHistLoading = ref(false);
const vnextHistRows = ref<DrawDevHistoryRow[]>([]);
const vnextHistTotal = ref(0);
const vnextHistQuery = ref("");
const vnextHistMine = ref(false);
const vnextHistLimit = 50;
const vnextHistOffset = ref(0);

async function refreshVNextHistory() {
  vnextHistLoading.value = true;
  try {
    const r: any = await listDrawDevHistory({
      limit: vnextHistLimit,
      offset: vnextHistOffset.value,
      q: vnextHistQuery.value.trim() || undefined,
      mine: vnextHistMine.value ? 1 : 0,
      engine: "vnext"
    });
    const body = (r.data ?? r) as { items: DrawDevHistoryRow[]; total: number };
    vnextHistRows.value = body.items;
    vnextHistTotal.value = body.total;
  } catch {
    ElMessage.error("测试版历史加载失败");
  } finally {
    vnextHistLoading.value = false;
  }
}

function onVNextSearch() {
  vnextHistOffset.value = 0;
  refreshVNextHistory();
}

function onVNextPersisted(_row: DrawDevHistoryRow) {
  vnextHistTotal.value += 1;
  if (
    tab.value === "drawdev_vnext" &&
    workflowPanels.drawdev_vnext === "history"
  )
    refreshVNextHistory();
}

const vnextDrawerOpen = ref(false);
const vnextDrawerRow = ref<DrawDevHistoryRow | null>(null);

function openVNextDrawer(r: DrawDevHistoryRow) {
  vnextDrawerRow.value = r;
  vnextDrawerOpen.value = true;
}

function onVNextDeleted(id: number) {
  vnextHistRows.value = vnextHistRows.value.filter(r => r.id !== id);
  vnextHistTotal.value = Math.max(0, vnextHistTotal.value - 1);
}

// 审核区「正式交付」同步后,历史行的图片与张数会变
function onVNextUpdated(row: DrawDevHistoryRow) {
  const index = vnextHistRows.value.findIndex(item => item.id === row.id);
  if (index >= 0) vnextHistRows.value[index] = row;
  if (vnextDrawerRow.value?.id === row.id) vnextDrawerRow.value = row;
}

/**
 * 输出区状态机:
 *  - idle:    无数据,显示空态占位
 *  - streaming: 流进行中(submitting=true),渐进渲染 live.* 内容
 *  - done:    persisted 收到、流自然结束,result.value 设置完毕
 *  注:streaming 跟 done 渲染同一套 skeleton(CN/EN/5 angle slot),只是 done 多展示 meta footer
 */
const outputState = computed<"idle" | "streaming" | "done">(() => {
  if (submitting.value) return "streaming";
  if (result.value) return "done";
  return "idle";
});

/**
 * 流式 4 大子任务的进度态 — 给左栏 progress list 用。
 * 每一项有 pending / active / done / failed 四态。
 */
type StageState = "pending" | "active" | "done" | "failed";
const stageStates = computed<
  Record<"cn" | "en" | "plan" | "prompts", StageState>
>(() => {
  // 没在跑 → 全 pending
  if (outputState.value === "idle") {
    return {
      cn: "pending",
      en: "pending",
      plan: "pending",
      prompts: "pending"
    };
  }
  // CN
  const cn: StageState = live.cn ? "done" : "active";
  // EN — CN 完后才轮到;warning 里包含 "translation_failed" → failed
  const enFailed = live.warnings.some(w => w.startsWith("translation_failed"));
  const en: StageState = live.en
    ? "done"
    : enFailed
      ? "failed"
      : live.cn
        ? "active"
        : "pending";
  // angle_plan
  const planFailed = live.warnings.some(w =>
    w.startsWith("image_prompts_failed")
  );
  const plan: StageState =
    live.angles.length > 0
      ? "done"
      : planFailed
        ? "failed"
        : live.cn
          ? "active"
          : "pending";
  // prompts
  const promptCount = live.prompts.size;
  const expected = live.angles.length || 5;
  const prompts: StageState =
    live.angles.length > 0 && promptCount >= expected
      ? "done"
      : live.angles.length > 0
        ? "active"
        : "pending";
  return { cn, en, plan, prompts };
});

/**
 * 从 stageStates 推导出当前在哪一步 + 友好中文标签 — 给 sticky bar 顶端大字提示用。
 *
 * 4 阶段顺序:CN → EN/plan(并行) → 5×prompt。
 * 当 EN 还没 done 时停在 step 2;plan 慢于 EN 时进 step 3;最后才是 step 4。
 * outputState === 'idle' 时 stageStates 全 pending,这里照样走 step 1 兜底
 * (但 template 上用 v-if="outputState === 'streaming'" 隐藏整个 headline,
 *  所以 idle 状态实际上不会显示)。
 */
const currentStep = computed<{ num: number; label: string; total: number }>(
  () => {
    const total = 4;
    const s = stageStates.value;
    if (s.cn !== "done") return { num: 1, label: "解析中文卖点", total };
    if (s.en !== "done" && s.en !== "failed")
      return { num: 2, label: "翻译英文版", total };
    if (s.plan !== "done" && s.plan !== "failed")
      return { num: 3, label: "规划 5 个拍摄角度", total };
    return {
      num: 4,
      label: `生成 5 段 prompt · ${livePromptDoneCount.value}/${liveAngleCount.value || 5}`,
      total
    };
  }
);
</script>

<template>
  <main class="pg">
    <header class="workbench-nav">
      <div class="workbench-title">
        <span class="workbench-title-mark" aria-hidden="true">
          <IconifyIconOffline
            icon="ph/image-square-duotone"
            class="workbench-title-icon"
          />
        </span>
        <div class="workbench-title-copy">
          <h1>商品图 AI 工作台</h1>
          <span class="mono">PRODUCT IMAGE STUDIO</span>
        </div>
      </div>

      <div class="workbench-controls">
        <div class="pg-tabs" role="tablist" aria-label="商品图 AI 工作台">
          <button
            class="pg-tab"
            :class="{ active: tab === 'analyze' }"
            type="button"
            @click="onTabChange('analyze')"
          >
            <span class="pg-tab-label">卖点分析</span>
            <!-- 流进行中 → 呼吸点;done 时不挂(避免误以为是计数)-->
            <span
              v-if="submitting"
              class="live-dot pg-tab-live"
              :title="`T+${elapsed}s 生成中`"
            />
          </button>
          <button
            class="pg-tab"
            :class="{ active: tab === 'drawdev' }"
            type="button"
            @click="onTabChange('drawdev')"
          >
            <span class="pg-tab-label">套图直出</span>
          </button>
          <button
            class="pg-tab"
            :class="{ active: tab === 'drawdev_vnext' }"
            type="button"
            @click="onTabChange('drawdev_vnext')"
          >
            <span class="pg-tab-label">套图直出 测试版</span>
          </button>
        </div>

        <div
          v-if="tab === 'analyze'"
          class="workflow-switch"
          aria-label="卖点分析视图"
        >
          <button
            type="button"
            :class="{ active: workflowPanels.analyze === 'generate' }"
            @click="setWorkflowPanel('analyze', 'generate')"
          >
            生成
          </button>
          <button
            type="button"
            :class="{ active: workflowPanels.analyze === 'history' }"
            @click="setWorkflowPanel('analyze', 'history')"
          >
            历史
            <span v-if="histTotal > 0" class="workflow-count mono">{{
              histTotal
            }}</span>
          </button>
        </div>
        <div
          v-else-if="tab === 'drawdev'"
          class="workflow-switch"
          aria-label="套图直出视图"
        >
          <button
            type="button"
            :class="{ active: workflowPanels.drawdev === 'generate' }"
            @click="setWorkflowPanel('drawdev', 'generate')"
          >
            生成
          </button>
          <button
            type="button"
            :class="{ active: workflowPanels.drawdev === 'history' }"
            @click="setWorkflowPanel('drawdev', 'history')"
          >
            历史
            <span v-if="drawdevHistTotal > 0" class="workflow-count mono">{{
              drawdevHistTotal
            }}</span>
          </button>
        </div>
        <div v-else class="workflow-switch" aria-label="套图直出 测试版视图">
          <button
            type="button"
            :class="{ active: workflowPanels.drawdev_vnext === 'generate' }"
            @click="setWorkflowPanel('drawdev_vnext', 'generate')"
          >
            生成
          </button>
          <button
            type="button"
            :class="{ active: workflowPanels.drawdev_vnext === 'history' }"
            @click="setWorkflowPanel('drawdev_vnext', 'history')"
          >
            历史
            <span v-if="vnextHistTotal > 0" class="workflow-count mono">{{
              vnextHistTotal
            }}</span>
          </button>
        </div>
      </div>
    </header>

    <section v-if="tab === 'analyze'" class="workflow">
      <section v-if="workflowPanels.analyze === 'generate'" class="analyze">
        <!-- ─── composer / sbar 之间用 Transition 切换,串行动画(out-in)─── -->
        <Transition name="composer-flip" mode="out-in">
          <!-- ─── Composer:idle 时强制显示;streaming/done 时仅 showComposer === true 才显示 ─── -->
          <section
            v-if="outputState === 'idle' || showComposer"
            key="composer"
            class="composer"
          >
            <header class="cmp-head">
              <span class="cmp-eyebrow">卖点分析</span>
              <span class="cmp-eyebrow-pipe mono">·</span>
              <span class="cmp-eyebrow-sub"
                >上传产品图 + 产品名，输出卖点和单图提示词</span
              >
              <span class="cmp-eyebrow-spacer" />
              <span class="cmp-eyebrow-time mono">~25-50S TOTAL</span>
            </header>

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
                    :disabled="submitting"
                    maxlength="200"
                    @keyup.enter="doAnalyze"
                  />
                  <span v-if="productName" class="cmp-counter mono">
                    {{ productName.length }}<i>/200</i>
                  </span>
                </div>
                <!-- 操作组贴底 -->
                <div class="cmp-action">
                  <button
                    class="cmp-submit"
                    :disabled="!canSubmit"
                    @click="doAnalyze"
                  >
                    <span class="cmp-submit-text">开始分析</span>
                    <span class="cmp-submit-arrow mono">→</span>
                  </button>
                  <button
                    v-if="image || productName"
                    class="cmp-reset"
                    @click="resetForm"
                  >
                    清空
                  </button>
                </div>
              </div>
            </div>
          </section>

          <!-- ─── Result grid:左侧大缩略图 sidebar + 右侧阅读栏 ─── -->
          <div
            v-else
            key="result"
            class="result-grid"
            :data-state="outputState"
          >
            <!-- ─── Sticky 侧栏:大图 + 名 + 进度 + 操作按钮 ─── -->
            <aside class="stream-side">
              <!-- 大图(260×260,跟产品图同比例)-->
              <div class="ss-image">
                <img
                  v-if="image?.preview"
                  :src="image.preview"
                  :alt="productName"
                />
                <div v-else class="ss-image-empty mono">NO IMAGE</div>
                <!-- 状态徽标贴右上 -->
                <span class="ss-image-badge" :data-state="outputState">
                  <span v-if="outputState === 'streaming'" class="live-dot" />
                  <span class="mono">
                    {{ outputState === "streaming" ? `T+${elapsed}S` : "DONE" }}
                  </span>
                </span>
              </div>

              <!-- 产品名 + 文件名 -->
              <div class="ss-name">
                <div class="ss-name-text">{{ productName }}</div>
                <div class="ss-name-sub mono">
                  {{ result?.image_filename || image?.filename }}
                </div>
              </div>

              <!-- 大字阶段提示 — 显眼告诉用户"现在在做什么 / 共几步" -->
              <div v-if="outputState === 'streaming'" class="ss-step-headline">
                <span class="ss-step-num mono"
                  >STEP {{ currentStep.num }}/{{ currentStep.total }}</span
                >
                <span class="ss-step-label">{{ currentStep.label }}</span>
              </div>

              <!-- 进度区:4 行 stage row + 5 prompt mini-dot -->
              <div class="ss-progress">
                <div
                  class="ss-progress-row"
                  :data-active="stageStates.cn === 'active'"
                >
                  <span class="ss-progress-label mono">VISION · 中文卖点</span>
                  <span class="sbar-dot" :data-state="stageStates.cn" />
                </div>
                <div
                  class="ss-progress-row"
                  :data-active="stageStates.en === 'active'"
                >
                  <span class="ss-progress-label mono">TRANSLATE · 英文版</span>
                  <span class="sbar-dot" :data-state="stageStates.en" />
                </div>
                <div
                  class="ss-progress-row"
                  :data-active="stageStates.plan === 'active'"
                >
                  <span class="ss-progress-label mono"
                    >ANGLE PLAN · 拍摄角度</span
                  >
                  <span class="sbar-dot" :data-state="stageStates.plan" />
                </div>
                <div
                  class="ss-progress-row"
                  :data-active="stageStates.prompts === 'active'"
                >
                  <span class="ss-progress-label mono">
                    PROMPTS · 5 段提示词 · {{ livePromptDoneCount }}/{{
                      liveAngleCount || 5
                    }}
                  </span>
                  <div class="ss-progress-dots">
                    <span
                      v-for="(d, i) in promptProgressDots"
                      :key="`pp-${i}`"
                      class="sbar-dot sbar-dot-sm"
                      :data-state="d"
                    />
                  </div>
                </div>
              </div>

              <!-- 状态文字(streaming 时的实时延迟 / done 时的 latency · id)-->
              <div class="ss-status mono">
                <template v-if="outputState === 'streaming'">
                  STREAMING · T+{{ elapsed }}S
                </template>
                <template v-else>
                  LATENCY · {{ result?.latency_ms }}MS<br />
                  HISTORY · #{{ result?.id }}
                </template>
              </div>

              <!-- 操作按钮:编辑参数 + 停止生成/再来一张(全宽,堆叠)-->
              <div class="ss-actions">
                <button
                  class="sbar-btn sbar-btn-edit ss-btn-full"
                  type="button"
                  @click="onEdit"
                >
                  <span class="mono">✎</span>
                  <span>编辑参数</span>
                </button>
                <button
                  v-if="outputState === 'streaming'"
                  class="sbar-btn sbar-btn-stop ss-btn-full"
                  type="button"
                  @click="cancelAnalyze"
                >
                  <span class="mono">⏹</span>
                  <span>停止生成</span>
                </button>
                <button
                  v-else
                  class="sbar-btn ss-btn-full"
                  type="button"
                  @click="resetForm"
                >
                  <span class="mono">↻</span>
                  <span>再来一张</span>
                </button>
              </div>
            </aside>

            <!-- ─── 右侧阅读区 ─── -->
            <article class="reading reading-in-grid">
              <!-- 错误 / 警告条 -->
              <div v-if="live.error" class="reading-err">
                <span class="re-tag mono">{{ live.error.error_type }}</span>
                <span class="re-text">{{ live.error.message }}</span>
                <button class="re-retry" @click="doAnalyze">重试</button>
              </div>
              <div v-if="live.warnings.length" class="reading-warn">
                <span class="rw-tag mono"
                  >PARTIAL · {{ live.warnings.length }} 条子任务失败</span
                >
                <ul class="rw-list">
                  <li v-for="(w, i) in live.warnings" :key="i" class="mono">
                    {{ w }}
                  </li>
                </ul>
                <button class="re-retry" @click="doAnalyze">重试整个</button>
              </div>

              <!-- ─── 产品卖点(中英合并:body 显中文, 英文用按钮复制)+ 5 段动态视角 ─── -->
              <section class="rs rs-analysis" :data-stage="stageStates.cn">
                <header class="rs-head">
                  <span class="rs-idx">CN</span>
                  <h3 class="rs-title">产品卖点分析</h3>
                  <span class="rs-spacer" />
                  <button
                    class="rs-btn rs-btn-primary"
                    :disabled="!cnText"
                    title="复制中文卖点"
                    @click="copyText(cnText, '中文卖点')"
                  >
                    <IconCopy /><span>复制中文</span>
                  </button>
                  <button
                    class="rs-btn rs-btn-ghost"
                    :disabled="!enText"
                    title="复制英文翻译版(默认不展示)"
                    @click="copyText(enText, 'English')"
                  >
                    <IconGlobe /><span>复制英文</span>
                  </button>
                </header>
                <div v-if="stageStates.cn === 'failed'" class="rs-failed mono">
                  VISION FAILED · 可点上方「重试整个」
                </div>
                <!-- 假进度条 — VISION 处理中(预计 10s) -->
                <div
                  v-else-if="!cnText"
                  class="rs-progress"
                  data-running="true"
                  style="--est-duration: 10s"
                >
                  <div class="rs-progress-head">
                    <span class="rs-progress-label">正在解析产品图像…</span>
                    <span class="rs-progress-time mono">~10s</span>
                  </div>
                  <div class="rs-progress-track">
                    <div class="rs-progress-fill" />
                  </div>
                </div>
                <pre v-else class="rs-body">{{ cnText }}</pre>
              </section>

              <!-- 5 段 GPT Image 2 prompts — angle_plan 没到时显示 skeleton -->
              <template v-if="!displayedAngles.length">
                <section
                  v-for="i in 5"
                  :key="`skel-${i}`"
                  class="rs rs-prompt rs-skel"
                  data-stage="pending"
                >
                  <aside class="rs-deco" aria-hidden="true">
                    <div class="rs-deco-num">
                      {{ String(i).padStart(2, "0") }}
                    </div>
                    <span class="rs-deco-divider" />
                    <div class="rs-deco-icon"><IconDefault /></div>
                  </aside>
                  <div class="rs-card">
                    <header class="rs-head">
                      <h3 class="rs-title rs-title-skel">等待视角规划…</h3>
                      <span class="rs-spacer" />
                      <span class="rs-copy-skel mono">—</span>
                    </header>
                    <span class="rs-skel-bar" />
                    <span class="rs-skel-bar rs-skel-bar-short" />
                  </div>
                </section>
              </template>

              <template v-else>
                <section
                  v-for="(angle, idx) in displayedAngles"
                  :key="angle.key"
                  class="rs rs-prompt"
                  :data-stage="
                    live.prompts.get(angle.key) ||
                    result?.prompts.find(p => p.key === angle.key)
                      ? (live.prompts.get(angle.key) ||
                          result?.prompts.find(p => p.key === angle.key))!.ok
                        ? 'done'
                        : 'failed'
                      : 'pending'
                  "
                >
                  <!-- 左外装饰栏: brand 蓝大数字 + 短竖线 + 类型 icon -->
                  <aside class="rs-deco" aria-hidden="true">
                    <div class="rs-deco-num">
                      {{ String(idx + 1).padStart(2, "0") }}
                    </div>
                    <span class="rs-deco-divider" />
                    <div class="rs-deco-icon">
                      <component :is="angleIconComp(angle.key)" />
                    </div>
                  </aside>
                  <!-- 右内主内容卡 -->
                  <div class="rs-card">
                    <header class="rs-head">
                      <h3 class="rs-title">
                        {{ angle.label_cn || angle.label }}
                      </h3>
                      <span
                        v-if="angle.label_cn && angle.label"
                        class="rs-label-en"
                        >{{ angle.label }}</span
                      >
                      <span class="rs-key mono">{{
                        angle.key.toUpperCase().replace(/_/g, " ")
                      }}</span>
                      <span
                        v-if="angle.source === 'custom'"
                        class="rs-source mono"
                        >CUSTOM</span
                      >
                      <span class="rs-spacer" />
                      <button
                        class="rs-btn rs-btn-primary"
                        :disabled="!getPromptEN(angle.key)"
                        title="复制英文 prompt — 喂给 GPT Image 2"
                        @click="copyPromptEN(angle.key)"
                      >
                        <IconCopy /><span>复制英文</span>
                      </button>
                      <button
                        class="rs-btn rs-btn-ghost"
                        :disabled="!getPromptCN(angle.key)"
                        title="复制中文 prompt"
                        @click="copyPromptCN(angle.key)"
                      >
                        <IconGlobe /><span>复制中文</span>
                      </button>
                      <button
                        class="rs-btn rs-btn-link"
                        :disabled="
                          refreshing.has(angle.key) || !getPromptEN(angle.key)
                        "
                        :title="
                          refreshing.has(angle.key)
                            ? '生成中… 约 3-5 秒'
                            : '重新生成 prompt (~3-5s, temperature 0.7)'
                        "
                        @click="onRefreshAngle(angle.key)"
                      >
                        <IconRefresh /><span>{{
                          refreshing.has(angle.key) ? "生成中…" : "重新生成"
                        }}</span>
                      </button>
                    </header>
                    <p class="rs-meta">
                      {{ angle.description_cn || angle.description }}
                    </p>
                    <p class="rs-rationale">
                      <span class="rs-rat-mark">✦</span>
                      <span>{{ angle.rationale }}</span>
                    </p>
                    <!-- 单角度刷新中 — skeleton 占位 -->
                    <div v-if="refreshing.has(angle.key)" class="rs-regen">
                      <div class="rs-skel rs-skel-regen">
                        <div class="rs-skel-bar" />
                        <div class="rs-skel-bar" />
                        <div class="rs-skel-bar rs-skel-bar-short" />
                      </div>
                      <div class="rs-regen-hint mono">
                        <span class="live-dot" />
                        <span>正在重新生成 · 约 3-5 秒</span>
                      </div>
                    </div>
                    <pre
                      v-else-if="
                        getPromptCN(angle.key) || getPromptEN(angle.key)
                      "
                      class="rs-body"
                      >{{
                        getPromptCN(angle.key) || getPromptEN(angle.key)
                      }}</pre
                    >
                    <div
                      v-else-if="getPromptError(angle.key)"
                      class="rs-failed mono"
                    >
                      FAILED · {{ getPromptError(angle.key) }}
                    </div>
                    <!-- 假进度条 — pending 状态(生成中)用 CSS animation 0→90% -->
                    <div
                      v-else
                      class="rs-progress"
                      data-running="true"
                      style="--est-duration: 8s"
                    >
                      <div class="rs-progress-head">
                        <span class="rs-progress-label"
                          >生成第 {{ idx + 1 }} 段 prompt…</span
                        >
                        <span class="rs-progress-time mono">~8s</span>
                      </div>
                      <div class="rs-progress-track">
                        <div class="rs-progress-fill" />
                      </div>
                    </div>
                  </div>
                </section>
              </template>

              <!-- done footer -->
              <footer v-if="result" class="reading-foot mono">
                <span>LATENCY · {{ result.latency_ms }}MS</span>
                <span class="rf-sep">·</span>
                <span>ID · #{{ result.id }}</span>
                <span class="rf-sep">·</span>
                <span>SAVED TO HISTORY</span>
              </footer>
            </article>
          </div>
        </Transition>
      </section>

      <section v-else class="pg-history">
        <div class="pg-history-toolbar">
          <div class="pg-search">
            <input
              v-model="histQuery"
              type="text"
              class="pg-input"
              placeholder="搜索产品名…"
              @keyup.enter="onSearch"
            />
            <button class="pg-search-btn mono" @click="onSearch">SEARCH</button>
          </div>
          <label class="pg-checkbox">
            <input v-model="histMine" type="checkbox" @change="onSearch" />
            <span>只看我上传的</span>
          </label>
          <span class="pg-history-count mono">
            {{ histLoading ? "载入中…" : `共 ${histTotal} 条` }}
          </span>
        </div>

        <HistoryGrid :rows="histRows" @open="openDrawer" />
      </section>
    </section>

    <section v-else-if="tab === 'drawdev'" class="workflow">
      <keep-alive>
        <DrawDevTab
          v-if="workflowPanels.drawdev === 'generate'"
          engine="legacy"
          :initial-input="drawDevInitialInput"
          @persisted="onDrawDevPersisted"
        />
      </keep-alive>

      <section v-if="workflowPanels.drawdev === 'history'" class="pg-history">
        <div class="pg-history-toolbar">
          <div class="pg-search">
            <input
              v-model="drawdevHistQuery"
              type="text"
              class="pg-input"
              placeholder="搜索产品名…"
              @keyup.enter="onDrawDevSearch"
            />
            <button class="pg-search-btn mono" @click="onDrawDevSearch">
              SEARCH
            </button>
          </div>
          <label class="pg-checkbox">
            <input
              v-model="drawdevHistMine"
              type="checkbox"
              @change="onDrawDevSearch"
            />
            <span>只看我上传的</span>
          </label>
          <span class="pg-history-count mono">
            {{ drawdevHistLoading ? "载入中…" : `共 ${drawdevHistTotal} 条` }}
          </span>
        </div>

        <DrawDevHistoryGrid :rows="drawdevHistRows" @open="openDrawDevDrawer" />
      </section>
    </section>

    <section v-else-if="tab === 'drawdev_vnext'" class="workflow">
      <!-- 美工台带过来的 SKU / 组合预填只进正式版,测试版从空白开始 -->
      <keep-alive>
        <DrawDevTab
          v-if="workflowPanels.drawdev_vnext === 'generate'"
          engine="vnext"
          @persisted="onVNextPersisted"
        />
      </keep-alive>

      <section
        v-if="workflowPanels.drawdev_vnext === 'history'"
        class="pg-history"
      >
        <div class="pg-history-toolbar">
          <div class="pg-search">
            <input
              v-model="vnextHistQuery"
              type="text"
              class="pg-input"
              placeholder="搜索产品名…"
              @keyup.enter="onVNextSearch"
            />
            <button class="pg-search-btn mono" @click="onVNextSearch">
              SEARCH
            </button>
          </div>
          <label class="pg-checkbox">
            <input
              v-model="vnextHistMine"
              type="checkbox"
              @change="onVNextSearch"
            />
            <span>只看我上传的</span>
          </label>
          <span class="pg-history-count mono">
            {{ vnextHistLoading ? "载入中…" : `共 ${vnextHistTotal} 条` }}
          </span>
        </div>

        <DrawDevHistoryGrid
          :rows="vnextHistRows"
          tab-label="套图直出 测试版"
          @open="openVNextDrawer"
        />
      </section>
    </section>

    <HistoryDetailDrawer
      v-model:open="drawerOpen"
      :row="drawerRow"
      :current-user-id="currentUserId"
      :is-admin="isAdmin"
      @deleted="onDeleted"
    />

    <DrawDevHistoryDetailDrawer
      v-model:open="drawdevDrawerOpen"
      :row="drawdevDrawerRow"
      :current-user-id="currentUserId"
      :is-admin="isAdmin"
      @deleted="onDrawDevDeleted"
      @updated="onDrawDevUpdated"
    />

    <DrawDevHistoryDetailDrawer
      v-model:open="vnextDrawerOpen"
      :row="vnextDrawerRow"
      :current-user-id="currentUserId"
      :is-admin="isAdmin"
      @deleted="onVNextDeleted"
      @updated="onVNextUpdated"
    />
  </main>
</template>

<style scoped lang="scss">
.pg {
  --studio-radius: calc(var(--radius-lg) + 10px);
  --studio-panel: color-mix(in srgb, var(--surface-panel) 92%, var(--brand-50));
  --studio-panel-strong: color-mix(
    in srgb,
    var(--surface-panel) 96%,
    var(--brand-50)
  );
  --studio-canvas: color-mix(in srgb, var(--surface-base) 88%, var(--brand-50));
  --studio-line: color-mix(in srgb, var(--line) 94%, var(--brand-600));
  --studio-shadow: 0 18px 48px
    color-mix(in srgb, var(--ink-900) 12%, transparent);
  --studio-soft-shadow: 0 12px 30px
    color-mix(in srgb, var(--ink-900) 8%, transparent);
  --studio-glow: 0 16px 34px
    color-mix(in srgb, var(--brand-600) 18%, transparent);

  padding: 4px 32px 48px;
  max-width: 1380px;
  margin: 0 auto;
  min-height: 100%;
  color: var(--ink-strong);
}

.workbench-nav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  margin-bottom: 16px;
  padding: 12px 16px;
  background: linear-gradient(
    135deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    color-mix(in srgb, var(--surface-panel) 88%, var(--brand-100))
  );
  border: 1px solid var(--studio-line);
  border-radius: var(--studio-radius);
  box-shadow: var(--studio-soft-shadow);
}
.workbench-title {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  min-width: 230px;
}
.workbench-title-mark {
  width: 38px;
  height: 38px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: calc(var(--radius-lg) + 8px);
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 10%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 20%, var(--line));
  box-shadow: 0 10px 24px color-mix(in srgb, var(--brand-600) 12%, transparent);
}
.workbench-title-icon {
  width: 22px;
  height: 22px;
}
.workbench-title-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;

  h1 {
    margin: 0;
    font-size: 20px;
    line-height: 1.2;
    font-weight: 750;
    letter-spacing: -0.02em;
    color: var(--ink-strong);
  }

  span {
    font-size: 10.5px;
    letter-spacing: 0.14em;
    color: var(--ink-faint);
  }
}
.workbench-controls {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.pg-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  margin: 0;
  padding: 4px;
  background: color-mix(in srgb, var(--surface-base) 72%, transparent);
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  border-radius: calc(var(--radius-lg) + 8px);
}
.pg-tab {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  padding: 0 14px;
  background: transparent;
  border: 0;
  border-radius: calc(var(--radius-lg) + 4px);
  cursor: pointer;
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 620;
  color: var(--ink-muted);
  letter-spacing: 0;
  transition:
    color 0.15s ease-out,
    background 0.15s ease-out,
    box-shadow 0.15s ease-out;
  position: relative;

  &:hover:not(.active) {
    color: var(--ink-strong);
  }
  &.active {
    color: var(--brand-700);
    background: var(--surface-panel);
    box-shadow:
      0 8px 22px color-mix(in srgb, var(--ink-900) 8%, transparent),
      inset 0 0 0 1px color-mix(in srgb, var(--brand-600) 18%, transparent);
  }
}
.pg-tab-live {
  /* .live-dot 全局,这里只是放在 tab 内的位置微调 */
  margin-left: 0;
}

.workflow {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.workflow-switch {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 4px;
  background: color-mix(in srgb, var(--surface-base) 74%, transparent);
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  border-radius: calc(var(--radius-lg) + 6px);
  flex-shrink: 0;

  button {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    min-height: 34px;
    padding: 0 13px;
    border: 0;
    border-radius: calc(var(--radius-lg) + 2px);
    background: transparent;
    color: var(--ink-muted);
    cursor: pointer;
    font-family: var(--font-sans);
    font-size: 13.5px;
    font-weight: 620;
    transition:
      background 0.15s,
      color 0.15s,
      box-shadow 0.15s;

    &:hover:not(.active) {
      color: var(--ink-strong);
    }
    &.active {
      background: var(--ink-strong);
      color: var(--surface-panel);
      box-shadow: 0 8px 18px color-mix(in srgb, var(--ink-900) 14%, transparent);
    }
  }
}
.workflow-count {
  font-size: 11.5px;
  letter-spacing: 0.02em;
  opacity: 0.7;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

/* ============================================================
 * ANALYZE TAB — Editorial layout
 *   idle:           composer band(单行,图+名+按钮)
 *   streaming/done: sticky status bar + 880px 居中阅读栏
 * ============================================================ */
.analyze {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

/* ─────────────────────────────────────────────────────────────
   IDLE: Composer band — §3.12 inspector 手势(3px brand 左竖条)
   ───────────────────────────────────────────────────────────── */
.composer {
  position: relative;
  background: linear-gradient(
    145deg,
    var(--studio-panel-strong),
    color-mix(in srgb, var(--studio-panel) 88%, var(--surface-base))
  );
  border: 1px solid var(--studio-line);
  border-radius: var(--studio-radius);
  padding: 18px;
  overflow: hidden;
  transform-origin: top center;
  box-shadow: var(--studio-shadow);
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
  align-items: stretch; /* 右栏拉到左栏一样高 */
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
  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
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
  margin-top: auto; /* 推到 form 底部 */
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
  box-shadow: var(--studio-glow);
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

/* ─── composer ↔ sbar 折叠/展开过渡 ─── */
/* overflow:hidden 只在过渡期(active 类)应用,enter-to / leave-from 不带 — */
/* 过渡完成后 Vue 移除 transition class,result-grid 恢复 overflow:visible,    */
/* .stream-side 的 sticky 才能正确锚到 .el-scrollbar__wrap                    */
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
  /* overflow 已经在 -active 里,不重复 */
}
.composer-flip-enter-to,
.composer-flip-leave-from {
  opacity: 1;
  transform: translateY(0) scale(1);
  max-height: 720px;
  /* 去掉 overflow:hidden — 过渡完成后 class 移除,result-grid 恢复 visible,sticky 才能生效 */
}

/* ═════════════════════════════════════════════════════════════
   STREAMING / DONE:左侧大图 sticky 侧栏 + 右侧阅读栏
   ═════════════════════════════════════════════════════════════ */

/* 整个 result 视图:2 列 grid */
.result-grid {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 28px;
  align-items: start;
}

/* ─── 左侧 sticky 侧栏 ─── */
/* sticky 锚到 .el-scrollbar__wrap;内容超 viewport 时左栏自己内部滚 */
.stream-side {
  position: sticky;
  top: 16px;
  align-self: start;
  z-index: 1; /* 确保不被相邻元素压住 */
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 18px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);

  /* 超 viewport 时左栏自己内部滚 — 防止 "sticky 卡底" */
  max-height: calc(100vh - 32px);
  overflow-y: auto;
  /* 细滚条美化 (Firefox + Webkit) */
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
  &::-webkit-scrollbar-thumb:hover {
    background: color-mix(in srgb, var(--ink-faint) 60%, transparent);
  }

  /* streaming 时 brand 描边,done 时 success 描边 */
  .result-grid[data-state="streaming"] & {
    border-color: color-mix(in srgb, var(--brand-600) 24%, var(--line));
  }
  .result-grid[data-state="done"] & {
    border-color: color-mix(in srgb, var(--success) 24%, var(--line));
  }
}

/* 大图:占满侧栏宽度,1:1 比例 */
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
/* 右上角状态徽标 */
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
  background: rgb(255 255 255 / 0.92);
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

/* 名 + 文件名 */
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

/* 进度区:4 行(VISION / TRANSLATE / PLAN / PROMPTS),每行 label + dot */
/* 大字阶段提示 — sticky bar 顶端, 显眼告诉用户"现在在做什么"
 * 视觉手势:6% brand 染色 + 3px 左竖条 (跟 STYLE.md §3.1 / §3.12 同语言) */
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

  /* active 行: brand 加粗 + 左 2px 品牌竖条, 突出"现在在做这一段" */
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
  /* 中文部分浏览器 fallback 到 sans, 英文部分仍是 mono(.mono class) */
}
.ss-progress-dots {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

/* 状态文字:streaming 时实时延迟,done 时 latency · id */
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

/* 操作按钮:堆叠全宽 */
.ss-actions {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ss-btn-full {
  width: 100%;
  justify-content: center;
}

/* 通用 dot 颜色规则 — 跟原 .sbar-dot 一致 */
.sbar-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--line);
  border: 1px solid var(--line);
  transition: all 0.2s;

  &.sbar-dot-sm {
    width: 7px;
    height: 7px;
  }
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

  /* 编辑参数 — 中性,brand 字标 */
  &.sbar-btn-edit {
    .mono {
      color: var(--brand-600);
    }
  }

  /* 停止生成 — danger 描边 + 字,hover 实色 danger 白字,跟 stop 语义对齐 */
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

  /* 老的 cancel 变体保留兼容,跟 stop 视觉一致 */
  &.sbar-btn-cancel {
    border-color: color-mix(in srgb, var(--danger) 32%, var(--line));
    color: var(--danger);
    &:hover {
      background: color-mix(in srgb, var(--danger) 8%, transparent);
      border-color: var(--danger);
    }
  }
}

/* ─────────────────────────────────────────────────────────────
   错误 / 警告条
   ───────────────────────────────────────────────────────────── */
.reading-err,
.reading-warn {
  /* 默认无 result-grid 包裹时 880 居中;在 reading-in-grid 内则全宽(继承容器) */
  margin: 0 0 16px;
  padding: 12px 16px;
  border-radius: var(--radius-sm);
  display: flex;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}
.reading-err {
  background: color-mix(in srgb, var(--danger) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--danger) 30%, transparent);
}
.reading-warn {
  background: color-mix(in srgb, var(--warning) 7%, transparent);
  border: 1px solid color-mix(in srgb, var(--warning) 28%, transparent);
}
.re-tag {
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--danger);
  font-weight: 700;
  flex-shrink: 0;
}
.rw-tag {
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--warning);
  font-weight: 700;
  flex-shrink: 0;
}
.re-text {
  flex: 1;
  font-size: 13px;
  color: var(--ink-strong);
  line-height: 1.5;
}
.rw-list {
  flex: 1 1 100%;
  margin: 4px 0 0;
  padding-left: 18px;
  li {
    font-size: 12px;
    color: var(--ink-body);
    line-height: 1.6;
  }
}
.re-retry {
  padding: 5px 12px;
  font-size: 11.5px;
  font-weight: 600;
  font-family: var(--font-mono);
  letter-spacing: 0.1em;
  background: var(--surface-panel);
  border: 1px solid currentColor;
  color: inherit;
  border-radius: var(--radius-sm);
  cursor: pointer;
  &:hover {
    background: color-mix(in srgb, currentColor 8%, var(--surface-panel));
  }
}
.reading-warn .re-retry {
  color: var(--warning);
}
.reading-err .re-retry {
  color: var(--danger);
}

/* ─────────────────────────────────────────────────────────────
   READING: 编辑器风格 880px 居中阅读区
   每个 section 用 mono eyebrow + sans title + 3px brand 左竖条
   hairline 分隔
   ───────────────────────────────────────────────────────────── */
.reading {
  max-width: 880px;
  margin: 0 auto;
  width: 100%;

  /* 在 result-grid 里时 sidebar 已经分走 300px,reading 自然填满 1fr,
     不需要再 800 居中。改 max-width: 100% 让它跟列同宽 */
  &.reading-in-grid {
    max-width: none;
    margin: 0;
  }
}

.rs {
  position: relative;
  padding: 26px 22px 26px 26px;
  margin-bottom: 24px;
  animation: rs-in 0.45s cubic-bezier(0.16, 1, 0.3, 1) both;

  /* §3.12 — 3px brand 左竖条,根据 stage 染色 (单栏 ANALYSIS 段用; .rs-prompt 双栏会覆盖) */
  &::before {
    content: "";
    position: absolute;
    top: 30px;
    left: 0;
    width: 3px;
    height: 22px;
    background: var(--ink-300);
    transition: background 0.25s;
  }
  &[data-stage="done"]::before {
    background: var(--brand-600);
  }
  &[data-stage="failed"]::before {
    background: var(--danger);
  }
  &[data-stage="active"]::before {
    background: var(--brand-600);
    animation: rs-bar-breath 1.6s ease-in-out infinite;
  }

  &:last-child {
    margin-bottom: 0;
  }

  /* pending 状态整体淡化 */
  &[data-stage="pending"] {
    .rs-title {
      color: var(--ink-muted);
    }
  }
}

/* —— Editorial 双栏卡片(只 angle 5 段用, ANALYSIS 段维持单栏) —— */
.rs.rs-prompt {
  display: grid;
  grid-template-columns: 120px 1fr;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 0;
  overflow: hidden;
  position: relative;

  /* 删原 3px brand 左竖条 — 装饰栏取代 */
  &::before {
    display: none;
  }

  &[data-stage="pending"] {
    .rs-deco-num {
      color: var(--ink-faint);
    }
  }
  &[data-stage="failed"] {
    .rs-deco-num {
      color: var(--danger);
    }
    .rs-deco-divider {
      background: var(--danger);
    }
    .rs-deco-icon {
      border-color: var(--danger);
      color: var(--danger);
    }
  }
}

.rs-deco {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 32px 16px 24px;
  gap: 14px;
}
.rs-deco-num {
  font-family: var(--font-sans);
  font-size: 40px;
  font-weight: 600;
  line-height: 1;
  letter-spacing: -0.04em;
  color: var(--brand-600);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  user-select: none;
  transition: color 0.25s;
}
.rs-deco-divider {
  width: 1px;
  height: 28px;
  background: var(--line);
  transition: background 0.25s;
}
.rs-deco-icon {
  width: 40px;
  height: 40px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  background: white;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-muted);
  transition: all 0.2s;
  svg {
    width: 18px;
    height: 18px;
  }
}

.rs-card {
  padding: 30px 32px 26px;
  border-left: 1px solid var(--line);
  background: white;
  min-width: 0;
}

/* 窄屏 fallback — 装饰栏改横置 */
@media (max-width: 720px) {
  .rs-prompt {
    grid-template-columns: 1fr;
  }
  .rs-deco {
    flex-direction: row;
    padding: 16px 22px 12px;
    border-bottom: 1px solid var(--line);
    gap: 12px;
  }
  .rs-deco-num {
    font-size: 28px;
  }
  .rs-deco-divider {
    width: 16px;
    height: 1px;
  }
  .rs-deco-icon {
    width: 32px;
    height: 32px;
    svg {
      width: 16px;
      height: 16px;
    }
  }
  .rs-card {
    border-left: 0;
    padding: 22px 22px 20px;
  }
}
@keyframes rs-in {
  from {
    opacity: 0;
    transform: translateY(8px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
@keyframes rs-bar-breath {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.45;
  }
}

.rs-head {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}
.rs-num {
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.18em;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  padding: 4px 9px;
  border-radius: var(--radius-sm);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  flex-shrink: 0;

  /* failed 时染 danger,pending 时灰化 */
  .rs[data-stage="failed"] & {
    color: var(--danger);
    background: color-mix(in srgb, var(--danger) 8%, transparent);
  }
  .rs[data-stage="pending"] & {
    color: var(--ink-muted);
    background: var(--surface-sunken);
  }
}

/* 小巧 inline 序号 — 跟标题 baseline 自然对齐, 不抢戏
 * (Refined Editorial 风: 序号是装饰性辅助信息, 不是视觉锚点) */
.rs-idx {
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--ink-faint);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  flex-shrink: 0;
  align-self: baseline;
}
.rs[data-stage="done"] .rs-idx {
  color: var(--ink-strong);
}
.rs[data-stage="failed"] .rs-idx {
  color: var(--danger);
}
.rs[data-stage="pending"] .rs-idx {
  color: var(--ink-ghost);
}
.rs-title {
  margin: 0;
  font-family: var(--font-sans);
  font-size: 19px;
  font-weight: 500;
  letter-spacing: -0.01em;
  color: var(--ink-strong);
  flex: 0 1 auto;
}
/* 双栏卡片里的标题升级 — editorial 大字号 */
.rs-prompt .rs-title {
  font-size: 24px;
  font-weight: 600;
  letter-spacing: -0.015em;
  line-height: 1.25;
}
/* 英文副标 — italic sans 灰色, editorial 手势 */
.rs-label-en {
  font-family: var(--font-sans);
  font-size: 14px;
  font-style: italic;
  color: var(--ink-faint);
  letter-spacing: 0;
  font-weight: 400;
}
.rs-title-skel {
  color: var(--ink-faint);
  font-weight: 400;
}
.rs-key {
  font-size: 11px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--ink-faint);
  padding: 3px 7px;
  border: 1px solid var(--line);
  border-radius: 2px;
  font-weight: 500;
}
.rs-source {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--warning);
  padding: 2px 6px;
  border: 1px solid color-mix(in srgb, var(--warning) 30%, transparent);
  background: color-mix(in srgb, var(--warning) 6%, transparent);
  border-radius: 2px;
  font-weight: 600;
}
/* 英文 label 副标 — 装饰性 mono,跟在中文 h3 后面 */
.rs-spacer {
  flex: 1;
}

/* 按钮三档主次体系(Refined Editorial)
 * primary: brand 实心 — 主操作 (复制英文 — 用户最常做的事)
 * ghost:   outline       — 次操作 (复制中文)
 * link:    纯文字链接    — 辅助操作 (重新生成) */
.rs-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-family: var(--font-sans);
  font-size: 12.5px;
  font-weight: 500;
  padding: 7px 14px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s;
  letter-spacing: 0.01em;
  line-height: 1.4;
  white-space: nowrap;
  flex-shrink: 0;

  svg {
    width: 14px;
    height: 14px;
    flex-shrink: 0;
  }
}
.rs-btn-primary {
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
.rs-btn-ghost {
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
.rs-btn-link {
  background: transparent;
  border: 1px solid transparent;
  color: var(--ink-muted);
  padding: 6px 8px;
  &:hover:not(:disabled) {
    color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

.rs-copy-skel {
  font-size: 11px;
  color: var(--ink-faint);
  padding: 4px 10px;
  border: 1px dashed var(--line);
  border-radius: var(--radius-sm);
}

/* 中间描述行(只 prompt section 有) */
.rs-meta {
  margin: 0 0 12px;
  font-size: 15px;
  line-height: 1.7;
  color: var(--ink-body);
  letter-spacing: 0;
}
.rs-rationale {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin: 0 0 20px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--ink-faint);
  letter-spacing: 0.01em;
  font-style: italic;
}
.rs-rat-mark {
  color: var(--brand-500);
  font-size: 11px;
  font-style: normal;
  flex-shrink: 0;
  padding-top: 2px;
  line-height: 1;
}

/* 主 body — 微凹 sunken 嵌入, 无 border, 纯 sans 字体
 * (不用 mono — prompt 是指令不是代码, 人不需要 mono 读;
 *  不用 hairline border — 白底嵌白底+border 看着像"凹陷盒子") */
.rs-body {
  margin: 18px 0 0;
  padding: 18px 22px 16px;
  font-family: var(--font-sans);
  font-size: 15px;
  line-height: 1.85;
  color: var(--ink-strong);
  background: var(--surface-sunken);
  border: 0;
  border-radius: var(--radius-sm);
  white-space: pre-wrap;
  word-break: break-word;
  letter-spacing: 0;
  transition:
    background 0.25s,
    color 0.25s;

  .rs[data-stage="failed"] & {
    background: color-mix(in srgb, var(--danger) 4%, var(--surface-sunken));
    color: var(--danger);
  }
}

/* 假进度条 — VISION/TRANSLATE/PROMPTS 等待状态用 (用户具体诉求)
 * 用 CSS animation 在 --est-duration 内 0→90% 推进, ease-out 函数前快后慢
 * 完成时 v-if 切到 <pre class="rs-body">, 不需要 JS 跑到 100% */
.rs-progress {
  margin-top: 14px;
  padding: 14px 16px 13px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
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
/* CSS 动画驱动 — 通过 inline style --est-duration 控制时长 (8s/10s 等) */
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

/* pending / failed 状态 */
.rs-pending {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 11px 16px;
  background: var(--surface-sunken);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--ink-muted);
  font-weight: 500;
}
.rs-failed {
  padding: 11px 14px;
  font-size: 13px;
  letter-spacing: 0.04em;
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 6%, transparent);
  border: 1px solid color-mix(in srgb, var(--danger) 22%, transparent);
  border-radius: var(--radius-sm);
}

/* skeleton 行 */
.rs-skel .rs-skel-bar {
  display: block;
  height: 10px;
  background: linear-gradient(
    90deg,
    var(--surface-sunken) 0%,
    var(--surface-base) 50%,
    var(--surface-sunken) 100%
  );
  background-size: 200% 100%;
  animation: rs-skel-shimmer 1.6s linear infinite;
  border-radius: 2px;
  margin-top: 10px;
  &.rs-skel-bar-short {
    max-width: 40%;
  }
}
@keyframes rs-skel-shimmer {
  0% {
    background-position: 200% 0;
  }
  100% {
    background-position: -200% 0;
  }
}

/* 单角度刷新中(/regenerate)— skeleton 占位, 跟"初次等待"同款语言, 用户已被训练 */
.rs-regen {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}
/* 在 regen 上下文里, bar 高度对齐正文 mono 14.5px 行高, 比 plan 阶段的 10px 略高一点
   让"换内容"的感受更明显 */
.rs-skel-regen .rs-skel-bar {
  height: 14px;
  margin-top: 0;
  &:nth-child(2) {
    max-width: 92%;
  }
  &.rs-skel-bar-short {
    max-width: 58%;
  }
}
.rs-regen-hint {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 11.5px;
  letter-spacing: 0.08em;
  color: var(--ink-faint);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}

/* 完成 footer */
.reading-foot {
  max-width: 880px;
  margin: 16px auto 0;
  padding: 16px 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 18px;
  flex-wrap: wrap;
  font-size: 11.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 500;
  border-top: 1px dashed var(--line);
  .rf-sep {
    opacity: 0.5;
  }
}

/* —— History tab —— */
.pg-history {
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.pg-history-toolbar {
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
}
.pg-search {
  display: flex;
  flex: 1;
  max-width: 420px;
  gap: 6px;
}
.pg-search-btn {
  padding: 0 16px;
  font-size: 12px;
  font-weight: 600;
  font-family: var(--font-mono);
  letter-spacing: 0.14em;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  color: var(--ink-strong);
  border-radius: var(--radius-sm);
  cursor: pointer;
  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
}
.pg-checkbox {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--ink-body);
  cursor: pointer;
  user-select: none;
  input {
    accent-color: var(--brand-600);
  }
}
.pg-history-count {
  font-family: var(--font-mono);
  font-size: 11.5px;
  color: var(--ink-muted);
  letter-spacing: 0.1em;
  margin-left: auto;
}

/* —— 响应式 —— */
@media (max-width: 1080px) {
  /* composer 双列 → 单列 */
  .cmp-body {
    grid-template-columns: 1fr;
    gap: 18px;
  }
  .cmp-form {
    min-height: auto;
  }

  /* result grid 单列堆叠:image 在上,reading 在下 */
  .result-grid {
    grid-template-columns: 1fr;
    gap: 20px;
  }
  /* 侧栏不再 sticky,改成横向布局 */
  .stream-side {
    position: static;
    display: grid;
    grid-template-columns: 200px 1fr;
    gap: 18px;
    padding: 16px;
  }
  .ss-image {
    aspect-ratio: 1 / 1;
    max-width: 200px;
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
  .ss-image {
    grid-row: span 4;
  }
}
@media (max-width: 720px) {
  .pg {
    padding: 4px 16px 32px;
  }

  .workbench-nav {
    align-items: stretch;
    flex-direction: column;
    gap: 10px;
    margin-bottom: 12px;
    padding: 12px;
  }
  .workbench-title {
    min-width: 0;
  }
  .workbench-controls {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
  }
  .pg-tabs {
    gap: 4px;
    overflow-x: auto;
    scrollbar-width: none;
    &::-webkit-scrollbar {
      display: none;
    }
  }
  .pg-tab {
    flex: 0 0 auto;
    font-size: 13.5px;
    padding: 0 12px;
  }
  .workflow-switch {
    width: 100%;
    button {
      flex: 1;
      justify-content: center;
    }
  }

  /* composer 紧凑 */
  .composer {
    padding: 14px;
  }
  .cmp-eyebrow-time {
    display: none;
  }
  .cmp-action {
    flex-wrap: wrap;
  }

  /* 侧栏移动端再堆成单列 */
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

  /* reading 收紧 padding */
  .rs {
    padding: 22px 16px 22px 22px;
  }
  .rs-title {
    font-size: 17px;
  }
}
</style>
