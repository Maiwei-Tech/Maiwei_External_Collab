<script setup lang="ts">
/**
 * 历史详情抽屉 — 大图 + 产品名 + 3 段文本 + 删除按钮。
 *
 * v-model:open 控制显示。row 为 null 时不显示内容。
 */
import { ref, watch, computed, onBeforeUnmount } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { HistoryRow, ImagePromptResult, Angle } from "@/api/prompt-gen";
import {
  loadImageBlob,
  deleteHistory,
  regeneratePrompt
} from "@/api/prompt-gen";
import { useClipboard } from "@/composables/useClipboard";
import ResultPanel from "./ResultPanel.vue";

// —— Icons (同主页一套 mapping) ——
import IconBox from "~icons/ri/box-3-line";
import IconMacro from "~icons/ri/focus-3-line";
import IconScene from "~icons/ri/landscape-line";
import IconAngle from "~icons/ri/compass-3-line";
import IconDefault from "~icons/ri/image-line";
import IconCopy from "~icons/ri/file-copy-line";
import IconGlobe from "~icons/ri/global-line";
import IconRefresh from "~icons/ri/refresh-line";

function angleIconComp(key: string) {
  const k = (key || "").toLowerCase();
  if (/hero|main|float|silhouette/.test(k)) return IconBox;
  if (/detail|macro|close|texture|material/.test(k)) return IconMacro;
  if (/lifestyle|scenario|scene|context|life/.test(k)) return IconScene;
  if (/three|quarter|angle|perspective|side|view/.test(k)) return IconAngle;
  return IconDefault;
}

const { copy } = useClipboard();

// 用户在抽屉里"刷新"过的 prompts (key → new ImagePromptResult)。
// 只是前端临时显示, 不写回 DB, 不污染 props.row。关抽屉 / 切 row 时清空。
const overrides = ref(new Map<string, ImagePromptResult>());
const refreshing = ref(new Set<string>());

const props = defineProps<{
  open: boolean;
  row: HistoryRow | null;
  currentUserId: number;
  isAdmin: boolean;
}>();
const emit = defineEmits<{
  "update:open": [v: boolean];
  deleted: [id: number];
}>();

const imgUrl = ref<string>("");

let imageGeneration = 0;
let imageRequest: AbortController | null = null;
function clearImg() {
  imageGeneration++;
  imageRequest?.abort();
  imageRequest = null;
  if (imgUrl.value) URL.revokeObjectURL(imgUrl.value);
  imgUrl.value = "";
}
onBeforeUnmount(clearImg);
async function loadImg(id: number) {
  clearImg();
  const generation = imageGeneration;
  imageRequest = new AbortController();
  try {
    const blob = await loadImageBlob(id, false, imageRequest.signal);
    if (generation === imageGeneration) imgUrl.value = URL.createObjectURL(blob);
  } catch {
    /* leave empty */
  }
}

watch(
  () => props.row?.id,
  id => {
    if (id != null && props.open) loadImg(id);
    else clearImg();
    // 切 row 时清空 override(避免污染下一条记录)
    overrides.value = new Map();
    refreshing.value = new Set();
  }
);
watch(
  () => props.open,
  o => {
    if (o && props.row?.id != null) loadImg(props.row.id);
    if (!o) clearImg();
    // 关抽屉时 reset override(下次打开同 row 也是原始 prompt)
    if (!o) {
      overrides.value = new Map();
      refreshing.value = new Set();
    }
  }
);

const canDelete = computed(() => {
  if (!props.row) return false;
  return props.isAdmin || props.row.uploader_id === props.currentUserId;
});

function fmtDate(s: string): string {
  const d = new Date(s);
  if (isNaN(d.getTime())) return s;
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/**
 * 按 key 找 angle 对应的 prompt 结果。**优先返回 override**(刷新过的临时版本)
 * fallback 到 row.prompts(DB 持久版本)。可能为 undefined 表示该 angle 没出 prompt。
 */
function getPromptResult(key: string): ImagePromptResult | undefined {
  return (
    overrides.value.get(key) ?? props.row?.prompts?.find(p => p.key === key)
  );
}

function copyPromptEN(key: string) {
  const r = getPromptResult(key);
  if (!r?.ok || !r.prompt) return;
  copy(r.prompt, "已复制英文 prompt");
}
function copyPromptCN(key: string) {
  const r = getPromptResult(key);
  if (!r?.ok || !r.prompt_cn) return;
  copy(r.prompt_cn, "已复制中文 prompt");
}

async function onRefreshAngle(angleKey: string) {
  if (refreshing.value.has(angleKey) || !props.row) return;
  const angle = props.row.angles?.find(a => a.key === angleKey);
  if (!angle) return;

  // 弹 ElMessageBox.prompt 输 hint(可留空)
  let hint: string | null = null;
  try {
    const ans = await ElMessageBox.prompt(
      "可选: 输入方向提示;留空也行",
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

  refreshing.value = new Set(refreshing.value).add(angleKey);
  try {
    const res: any = await regeneratePrompt({
      product_name: props.row.product_name,
      analysis_cn: props.row.analysis_cn,
      angle: {
        key: angle.key,
        label: angle.label,
        description: angle.description,
        rationale: angle.rationale,
        source: angle.source
      } as Angle,
      hint
    });
    const data = res.data ?? res;
    const m = new Map(overrides.value);
    m.set(angleKey, {
      key: data.key,
      ok: true,
      prompt: data.prompt || "",
      prompt_cn: data.prompt_cn || "",
      error: null
    });
    overrides.value = m;
    ElMessage.success(
      `已刷新「${angle.label_cn || angle.label}」(仅本次会话生效, 未存档)`
    );
  } catch (e: any) {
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

async function doDelete() {
  if (!props.row) return;
  try {
    await ElMessageBox.confirm(
      `确定删除「${props.row.product_name}」?\n图片文件也会一并清理。`,
      "删除确认",
      {
        type: "warning",
        confirmButtonText: "删除",
        cancelButtonText: "取消"
      }
    );
  } catch {
    return;
  }

  try {
    await deleteHistory(props.row.id);
    ElMessage.success("已删除");
    emit("deleted", props.row.id);
    emit("update:open", false);
  } catch (e: any) {
    ElMessage.error("删除失败");
  }
}
</script>

<template>
  <el-drawer
    :model-value="open"
    direction="rtl"
    size="56%"
    :with-header="false"
    :destroy-on-close="false"
    @update:model-value="$emit('update:open', $event)"
  >
    <div v-if="row" class="dd">
      <header class="dd-head">
        <div class="dd-eyebrow mono">HISTORY · 历史详情</div>
        <button class="dd-x" title="关闭" @click="$emit('update:open', false)">
          ✕
        </button>
      </header>

      <div class="dd-title">{{ row.product_name }}</div>
      <div class="dd-meta">
        <span class="dd-meta-item mono">
          <i>UPLOAD</i><b>{{ row.uploader_name || "—" }}</b>
        </span>
        <span class="dd-meta-item mono">
          <i>TIME</i><b>{{ fmtDate(row.created_at) }}</b>
        </span>
        <span class="dd-meta-item mono">
          <i>LATENCY</i><b>{{ row.latency_ms }} ms</b>
        </span>
        <span class="dd-meta-item mono">
          <i>FILE</i><b>{{ row.image_filename }}</b>
        </span>
      </div>

      <div v-if="row.warnings && row.warnings.length" class="dd-warn">
        <span class="dd-warn-tag mono">WARNINGS</span>
        <ul>
          <li v-for="(w, i) in row.warnings" :key="i" class="mono">{{ w }}</li>
        </ul>
      </div>

      <div class="dd-img-wrap">
        <img
          v-if="imgUrl"
          :src="imgUrl"
          :alt="row.product_name"
          class="dd-img"
        />
        <div v-else class="dd-img-loading mono">载入图片中…</div>
      </div>

      <ResultPanel eyebrow="中文卖点" :text="row.analysis_cn" />
      <ResultPanel
        eyebrow="ENGLISH"
        :text="row.analysis_en"
        :empty="!row.analysis_en"
        empty-hint="翻译那段未返回(generate 时上游失败)"
      />

      <!-- ═══ 新 API 记录:5 段 GPT Image 2 prompts ═══ -->
      <section
        v-if="!row.is_legacy && row.angles && row.angles.length"
        class="dd-prompts"
      >
        <header class="dd-prompts-head">
          <span class="dd-prompts-eyebrow mono">
            GPT IMAGE 2 PROMPTS · 5 段动态视角
          </span>
        </header>
        <article
          v-for="(angle, idx) in row.angles"
          :key="angle.key"
          class="dd-prompt-card"
          :data-state="
            getPromptResult(angle.key)?.ok === false ? 'failed' : 'done'
          "
        >
          <!-- 左外装饰栏 — brand 蓝大数字 + 短竖线 + 类型 icon -->
          <aside class="dd-prompt-deco" aria-hidden="true">
            <div class="dd-prompt-num">
              {{ String(idx + 1).padStart(2, "0") }}
            </div>
            <span class="dd-prompt-divider" />
            <div class="dd-prompt-icon">
              <component :is="angleIconComp(angle.key)" />
            </div>
          </aside>
          <!-- 右内主内容 -->
          <div class="dd-prompt-body-wrap">
            <header class="dd-prompt-head">
              <div class="dd-prompt-titles">
                <div class="dd-prompt-label">
                  {{ angle.label_cn || angle.label }}
                </div>
                <div
                  v-if="angle.label_cn && angle.label"
                  class="dd-prompt-label-en"
                >
                  {{ angle.label }}
                </div>
              </div>
              <span class="dd-prompt-key mono">{{
                angle.key.toUpperCase().replace(/_/g, " ")
              }}</span>
              <span
                v-if="angle.source === 'custom'"
                class="dd-prompt-source mono"
                >CUSTOM</span
              >
              <span class="dd-prompt-spacer" />
              <button
                class="dd-btn dd-btn-primary"
                :disabled="!getPromptResult(angle.key)?.ok"
                title="复制英文 prompt — 喂给 GPT Image 2"
                @click="copyPromptEN(angle.key)"
              >
                <IconCopy /><span>复制英文</span>
              </button>
              <button
                class="dd-btn dd-btn-ghost"
                :disabled="!getPromptResult(angle.key)?.prompt_cn"
                title="复制中文 prompt"
                @click="copyPromptCN(angle.key)"
              >
                <IconGlobe /><span>复制中文</span>
              </button>
              <button
                class="dd-btn dd-btn-link"
                :disabled="
                  refreshing.has(angle.key) || !getPromptResult(angle.key)?.ok
                "
                :title="
                  refreshing.has(angle.key)
                    ? '生成中… 约 3-5 秒'
                    : '重新生成 prompt (~3-5s, 仅本次会话生效)'
                "
                @click="onRefreshAngle(angle.key)"
              >
                <IconRefresh /><span>{{
                  refreshing.has(angle.key) ? "生成中…" : "重新生成"
                }}</span>
              </button>
            </header>
            <div class="dd-prompt-desc">
              {{ angle.description_cn || angle.description }}
            </div>
            <div class="dd-prompt-rationale">
              <span class="dd-prompt-rat-mark">✦</span>
              <span>{{ angle.rationale }}</span>
            </div>
            <!-- 单角度刷新中 — skeleton 占位 -->
            <div v-if="refreshing.has(angle.key)" class="dd-prompt-regen">
              <div class="dd-prompt-skel">
                <div class="dd-skel-bar" />
                <div class="dd-skel-bar" />
                <div class="dd-skel-bar dd-skel-bar-short" />
              </div>
              <div class="dd-prompt-regen-hint mono">
                <span class="live-dot" />
                <span>正在重新生成 · 约 3-5 秒</span>
              </div>
            </div>
            <pre
              v-else-if="getPromptResult(angle.key)?.ok"
              class="dd-prompt-text"
              >{{
                getPromptResult(angle.key)?.prompt_cn ||
                getPromptResult(angle.key)?.prompt
              }}</pre
            >
            <div
              v-else-if="getPromptResult(angle.key)"
              class="dd-prompt-err mono"
            >
              FAILED · {{ getPromptResult(angle.key)?.error || "未知错误" }}
            </div>
            <div v-else class="dd-prompt-missing mono">— 未生成 —</div>
          </div>
        </article>
      </section>

      <!-- ═══ 老 API 记录(legacy):单段 Nano Banana prompt ═══ -->
      <section v-else-if="row.is_legacy" class="dd-legacy">
        <span class="dd-legacy-tag mono">LEGACY · 单段 NANO BANANA PROMPT</span>
        <ResultPanel
          eyebrow="NANO BANANA PROMPT"
          :text="row.nano_banana_prompt"
          mono
          :empty="!row.nano_banana_prompt"
          empty-hint="prompt 那段未返回(generate 时上游失败)"
        />
      </section>

      <!-- ═══ 既没新数据也没老数据(异常)═══ -->
      <section v-else class="dd-legacy">
        <span class="dd-legacy-tag mono">NO PROMPTS</span>
        <div class="dd-empty-prompts">该条记录的 prompt 数据缺失</div>
      </section>

      <footer class="dd-foot">
        <button
          class="dd-del"
          :disabled="!canDelete"
          :title="canDelete ? '删除这条记录' : '只能删除自己上传的记录'"
          @click="doDelete"
        >
          删除此记录
        </button>
        <button class="dd-close" @click="$emit('update:open', false)">
          关闭
        </button>
      </footer>
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
.dd {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 4px 4px 16px;
}
.dd-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
}
.dd-eyebrow {
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
}
.dd-x {
  background: transparent;
  border: 0;
  font-size: 18px;
  color: var(--ink-muted);
  cursor: pointer;
  padding: 4px 10px;
  &:hover {
    color: var(--ink-strong);
  }
}
.dd-title {
  font-size: 22px;
  font-weight: 500;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
  padding-left: 12px;
  position: relative;
  line-height: 1.3;
  &::before {
    content: "";
    position: absolute;
    left: 0;
    top: 4px;
    bottom: 4px;
    width: 3px;
    background: var(--brand-600);
  }
}
.dd-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px 22px;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
}
.dd-meta-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  i {
    font-style: normal;
    font-family: var(--font-mono);
    font-size: 10.5px;
    letter-spacing: 0.18em;
    text-transform: uppercase;
    color: var(--ink-faint);
    font-weight: 500;
  }
  b {
    font-family: var(--font-mono);
    font-size: 13px;
    font-weight: 500;
    color: var(--ink-strong);
    letter-spacing: 0.01em;
    word-break: break-all;
  }
}
.dd-warn {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  padding: 12px 14px;
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  border: 1px solid color-mix(in srgb, var(--warning) 28%, transparent);
  border-radius: var(--radius-sm);
  .dd-warn-tag {
    font-family: var(--font-mono);
    font-size: 11px;
    letter-spacing: 0.18em;
    text-transform: uppercase;
    color: var(--warning);
    font-weight: 600;
    flex-shrink: 0;
  }
  ul {
    margin: 0;
    padding-left: 16px;
    li {
      font-size: 12.5px;
      color: var(--ink-body);
      line-height: 1.6;
    }
  }
}
.dd-img-wrap {
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  padding: 16px;
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 180px;
}
.dd-img {
  max-width: 100%;
  max-height: 480px;
  object-fit: contain;
}
.dd-img-loading {
  font-size: 12px;
  color: var(--ink-muted);
  letter-spacing: 0.1em;
  text-transform: uppercase;
}
/* ═══ 5 段 GPT Image 2 Prompts(新 API)═══ */
.dd-prompts {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.dd-prompts-head {
  display: flex;
  align-items: center;
  padding: 6px 4px;
}
.dd-prompts-eyebrow {
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
}

.dd-prompt-card {
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 0;
  position: relative;
  display: grid;
  grid-template-columns: 100px 1fr;
  overflow: hidden;

  &[data-state="failed"] {
    .dd-prompt-num {
      color: var(--danger);
    }
    .dd-prompt-divider {
      background: var(--danger);
    }
    .dd-prompt-icon {
      border-color: var(--danger);
      color: var(--danger);
    }
  }
}

/* 左外装饰栏 — 同主页 .rs-deco, 抽屉空间紧略小一档 */
.dd-prompt-deco {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 24px 14px 20px;
  gap: 12px;
}
.dd-prompt-num {
  font-family: var(--font-sans);
  font-size: 34px;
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
.dd-prompt-divider {
  width: 1px;
  height: 22px;
  background: var(--line);
  transition: background 0.25s;
}
.dd-prompt-icon {
  width: 34px;
  height: 34px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  background: white;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-muted);
  transition: all 0.2s;
  svg {
    width: 16px;
    height: 16px;
  }
}

/* 右内主内容 */
.dd-prompt-body-wrap {
  padding: 22px 22px 20px;
  border-left: 1px solid var(--line);
  background: white;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.dd-prompt-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 4px;
  flex-wrap: wrap;
}
.dd-prompt-titles {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  flex: 0 1 auto;
}
.dd-prompt-key {
  font-size: 11px;
  letter-spacing: 0.16em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
  flex-shrink: 0;
}
.dd-prompt-source {
  font-size: 9.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--warning);
  padding: 1px 5px;
  border: 1px solid color-mix(in srgb, var(--warning) 30%, transparent);
  border-radius: var(--radius-sm);
  font-weight: 600;
  flex-shrink: 0;
}
.dd-prompt-spacer {
  flex: 1;
}

/* 按钮三档主次 — 跟主页 .rs-btn-* 同款语言, scope 独立 */
.dd-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-family: var(--font-sans);
  font-size: 12px;
  font-weight: 500;
  padding: 6px 12px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s;
  letter-spacing: 0.01em;
  line-height: 1.4;
  white-space: nowrap;
  flex-shrink: 0;

  svg {
    width: 13px;
    height: 13px;
    flex-shrink: 0;
  }
}
.dd-btn-primary {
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
.dd-btn-ghost {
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
.dd-btn-link {
  background: transparent;
  border: 1px solid transparent;
  color: var(--ink-muted);
  padding: 5px 6px;
  &:hover:not(:disabled) {
    color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

/* editorial 大标题 — 升 14→19px */
.dd-prompt-label {
  font-size: 19px;
  font-weight: 600;
  color: var(--ink-strong);
  letter-spacing: -0.015em;
  line-height: 1.25;
}
/* 英文 italic 副标 — editorial 手势 */
.dd-prompt-label-en {
  font-family: var(--font-sans);
  font-size: 13px;
  font-style: italic;
  color: var(--ink-faint);
  letter-spacing: 0;
  font-weight: 400;
  margin-top: 2px;
}
.dd-prompt-desc {
  font-size: 13.5px;
  color: var(--ink-body);
  line-height: 1.65;
  margin-top: 4px;
}
.dd-prompt-rationale {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  font-size: 12px;
  color: var(--ink-faint);
  letter-spacing: 0.01em;
  font-style: italic;
  line-height: 1.6;
  margin-top: 2px;
}
.dd-prompt-rat-mark {
  color: var(--brand-500);
  font-size: 10px;
  font-style: normal;
  flex-shrink: 0;
  padding-top: 2px;
  line-height: 1;
}
.dd-prompt-text {
  /* 微凹 sunken 嵌入, 无 border, 纯 sans 字体 — 跟主页 .rs-body 同款手势 */
  margin: 14px 0 0;
  padding: 16px 18px 14px;
  font-family: var(--font-sans);
  font-size: 14px;
  line-height: 1.85;
  background: var(--surface-sunken);
  border: 0;
  border-radius: var(--radius-sm);
  color: var(--ink-strong);
  white-space: pre-wrap;
  word-break: break-word;
  letter-spacing: 0;
  transition:
    background 0.25s,
    color 0.25s;

  .dd-prompt-card[data-state="failed"] & {
    background: color-mix(in srgb, var(--danger) 4%, var(--surface-sunken));
    color: var(--danger);
  }
}
.dd-prompt-err {
  margin-top: 6px;
  padding: 10px 12px;
  font-size: 12px;
  background: color-mix(in srgb, var(--danger) 6%, transparent);
  border: 1px solid color-mix(in srgb, var(--danger) 22%, transparent);
  border-radius: var(--radius-sm);
  color: var(--danger);
  letter-spacing: 0.04em;
}
.dd-prompt-missing {
  margin-top: 6px;
  font-size: 11px;
  color: var(--ink-faint);
  text-align: center;
  letter-spacing: 0.16em;
  text-transform: uppercase;
}

/* 单角度刷新中(/regenerate)— skeleton 占位
 * 跟主页 .rs-regen 同款语言, 样式独立(scoped CSS 不跨组件) */
.dd-prompt-regen {
  margin-top: 6px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}
.dd-prompt-skel {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
/* shimmer bar — 跟 index.vue 的 .rs-skel-bar 同算法, 命名独立避免 scoped 冲突 */
.dd-skel-bar {
  display: block;
  height: 14px;
  border-radius: 2px;
  background: linear-gradient(
    90deg,
    var(--surface-sunken) 0%,
    var(--surface-base) 50%,
    var(--surface-sunken) 100%
  );
  background-size: 200% 100%;
  animation: dd-skel-shimmer 1.6s linear infinite;

  &:nth-child(2) {
    max-width: 92%;
  }
  &.dd-skel-bar-short {
    max-width: 58%;
  }
}
@keyframes dd-skel-shimmer {
  0% {
    background-position: 200% 0;
  }
  100% {
    background-position: -200% 0;
  }
}
.dd-prompt-regen-hint {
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

/* ═══ Legacy 老记录(单段 Nano Banana)═══ */
.dd-legacy {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.dd-legacy-tag {
  align-self: flex-start;
  font-size: 10px;
  letter-spacing: 0.22em;
  text-transform: uppercase;
  color: var(--warning);
  padding: 3px 8px;
  border: 1px solid color-mix(in srgb, var(--warning) 30%, transparent);
  background: color-mix(in srgb, var(--warning) 6%, transparent);
  border-radius: var(--radius-sm);
  font-weight: 600;
}
.dd-empty-prompts {
  padding: 14px;
  text-align: center;
  font-size: 13px;
  color: var(--ink-muted);
  background: var(--surface-base);
  border: 1px dashed var(--line);
  border-radius: var(--radius-sm);
}

.dd-foot {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  margin-top: 8px;
}
.dd-del,
.dd-close {
  padding: 10px 18px;
  font-size: 13.5px;
  font-weight: 500;
  font-family: var(--font-sans);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.15s;
}
.dd-del {
  background: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--danger) 40%, transparent);
  color: var(--danger);
  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--danger) 6%, transparent);
    border-color: var(--danger);
  }
  &:disabled {
    opacity: 0.35;
    cursor: not-allowed;
  }
}
.dd-close {
  background: var(--ink-strong);
  border: 1px solid var(--ink-strong);
  color: var(--surface-panel);
  &:hover {
    opacity: 0.85;
  }
}
</style>
