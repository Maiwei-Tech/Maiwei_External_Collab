<script setup lang="ts">
/**
 * 套图提示词历史详情抽屉 —— HistoryDetailDrawer 的 mega 版(独立组件,不动「卖点分析」侧)。
 *
 * 外壳(el-drawer / head / title / meta / 图片 / 删除 footer)照搬「分析」详情抽屉,
 * 正文换成 mega 内容:模型识别 → 风格 metadata chips → mega prompt(英文粘贴 / 中文审阅)
 * → 竞品洞察(有则展示)。不渲染 5 段 angle / regenerate / legacy。
 *
 * v-model:open 控制显示。row 为 null 时不渲染内容。
 */
import { ref, watch, computed, onBeforeUnmount } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { MegaHistoryRow, MegaPromptMetadata } from "@/api/prompt-gen";
import {
  loadMegaImageBlob,
  deleteMegaHistory,
  regenerateMegaPrompt
} from "@/api/prompt-gen";
import ResultPanel from "./ResultPanel.vue";
import MegaRegeneratePanel from "./MegaRegeneratePanel.vue";

const props = defineProps<{
  open: boolean;
  row: MegaHistoryRow | null;
  currentUserId: number;
  isAdmin: boolean;
}>();
const emit = defineEmits<{
  "update:open": [v: boolean];
  deleted: [id: number];
  updated: [row: MegaHistoryRow];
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
    const blob = await loadMegaImageBlob(id, false, imageRequest.signal);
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
  }
);
watch(
  () => props.open,
  o => {
    if (o && props.row?.id != null) loadImg(props.row.id);
    if (!o) clearImg();
  }
);

const canDelete = computed(() => {
  if (!props.row) return false;
  return props.isAdmin || props.row.uploader_id === props.currentUserId;
});

/** 重生成并覆盖落库:同删除 ACL —— 仅本人或 admin */
const canRegenerate = computed(() => {
  if (!props.row) return false;
  return props.isAdmin || props.row.uploader_id === props.currentUserId;
});
const regenerating = ref(false);
const regenError = ref<string | null>(null);

async function doRegenerate(p: { metadata: MegaPromptMetadata; hint: string }) {
  const row = props.row;
  if (!row || regenerating.value || !canRegenerate.value) return;
  if (!row.analysis_en) {
    regenError.value = "该记录缺少 analysis_en, 无法重生成";
    return;
  }
  regenerating.value = true;
  regenError.value = null;
  try {
    const resp: any = await regenerateMegaPrompt({
      product_name: row.product_name,
      dimensions: row.dimensions,
      analysis_en: row.analysis_en,
      metadata: p.metadata,
      hint: p.hint || undefined,
      history_id: row.id
    });
    const data = resp?.data ?? resp; // 适配 axios 拦截器(同 onRefreshAngle / listMegaHistory)
    if (data.history) {
      emit("updated", data.history);
      ElMessage.success("已重新生成并更新该记录");
    } else {
      ElMessage.warning("已重新生成, 但未返回更新行");
    }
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

function fmtDate(s: string): string {
  const d = new Date(s);
  if (isNaN(d.getTime())) return s;
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** 风格 chips — 过滤空值(有中文镜像无所谓,历史只存英文 metadata)。 */
const metaChips = computed(() => {
  const m = props.row?.metadata;
  if (!m) return [];
  return [
    { k: "PALETTE", v: m.palette_hint },
    { k: "LIGHTING", v: m.lighting_hint },
    { k: "MATERIAL", v: m.material_hint },
    { k: "STYLE", v: m.style_anchor }
  ].filter(c => !!(c.v && c.v.trim()));
});

const competitorText = computed(
  () =>
    props.row?.competitor_insights_cn || props.row?.competitor_insights || ""
);
const hasCompetitor = computed(
  () => !!(props.row?.competitor_url || competitorText.value)
);

async function doDelete() {
  if (!props.row) return;
  try {
    await ElMessageBox.confirm(
      `确定删除「${props.row.product_name}」?\n图片文件也会一并清理。`,
      "删除确认",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" }
    );
  } catch {
    return;
  }
  try {
    await deleteMegaHistory(props.row.id);
    ElMessage.success("已删除");
    emit("deleted", props.row.id);
    emit("update:open", false);
  } catch {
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
        <div class="dd-eyebrow mono">PROMPT HISTORY · 套图提示词历史</div>
        <button class="dd-x" title="关闭" @click="$emit('update:open', false)">
          ✕
        </button>
      </header>

      <div class="dd-title">{{ row.product_name }}</div>
      <div
        v-if="row.metadata && row.metadata.product_name_en"
        class="dd-title-en"
      >
        {{ row.metadata.product_name_en }}
      </div>

      <div class="dd-meta">
        <span class="dd-meta-item mono"
          ><i>UPLOAD</i><b>{{ row.uploader_name || "—" }}</b></span
        >
        <span class="dd-meta-item mono"
          ><i>TIME</i><b>{{ fmtDate(row.created_at) }}</b></span
        >
        <span class="dd-meta-item mono"
          ><i>LATENCY</i><b>{{ row.latency_ms }} ms</b></span
        >
        <span v-if="row.dimensions" class="dd-meta-item mono"
          ><i>DIMENSIONS</i><b>{{ row.dimensions }}</b></span
        >
        <span class="dd-meta-item mono"
          ><i>FILE</i><b>{{ row.image_filename }}</b></span
        >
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

      <!-- 风格 chips -->
      <div v-if="metaChips.length" class="ddm-meta">
        <span class="ddm-meta-eyebrow mono"
          >STYLE ANCHORS · composer 选定风格</span
        >
        <div class="ddm-chips">
          <span v-for="c in metaChips" :key="c.k" class="ddm-chip">
            <span class="ddm-chip-k mono">{{ c.k }}</span>
            <span class="ddm-chip-v">{{ c.v }}</span>
          </span>
        </div>
      </div>

      <!-- 重生成:改风格旋钮 + hint 重跑 composer, 覆盖更新该记录 -->
      <MegaRegeneratePanel
        v-if="row.metadata"
        :metadata="row.metadata"
        :busy="regenerating"
        :disabled="!canRegenerate"
        :error="regenError"
        @regenerate="doRegenerate"
      />
      <p v-if="row.metadata && !canRegenerate" class="dd-acl-hint mono">
        仅本人 / 管理员可重生成并保存
      </p>

      <!-- 模型识别 -->
      <ResultPanel
        eyebrow="模型识别 · ANALYSIS"
        :text="row.analysis_cn || row.analysis_en"
        :empty="!row.analysis_cn && !row.analysis_en"
        empty-hint="分析那段未返回"
      />

      <!-- 套图提示词 — 英文(粘 ChatGPT)/ 中文(仅审阅) -->
      <ResultPanel
        eyebrow="套图提示词 · 英文(粘 ChatGPT Image 2)"
        :text="row.megaprompt_en"
        :empty="!row.megaprompt_en"
        empty-hint="英文套图提示词缺失"
      />
      <div class="dd-note">中文版仅供审阅,<b>请勿粘贴到 ChatGPT</b>。</div>
      <ResultPanel
        eyebrow="套图提示词 · 中文(仅审阅)"
        :text="row.megaprompt_cn"
        :empty="!row.megaprompt_cn"
        empty-hint="中文镜像未返回(看英文版即可)"
      />

      <!-- 竞品洞察(仅传过竞品 URL 时) -->
      <ResultPanel
        v-if="hasCompetitor"
        eyebrow="竞品洞察 · COMPETITOR"
        :text="competitorText"
        :empty="!competitorText"
        empty-hint="未抓到竞品文字(已降级,不影响出图)"
      />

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
.dd-title-en {
  padding-left: 12px;
  font-size: 14px;
  font-style: italic;
  color: var(--ink-faint);
  letter-spacing: 0;
  margin-top: -6px;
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

/* —— 风格 chips —— */
.ddm-meta {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}
.ddm-meta-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--ink-faint);
  font-weight: 600;
}
.ddm-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.ddm-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 12px;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  max-width: 100%;
}
.ddm-chip-k {
  font-size: 10px;
  letter-spacing: 0.14em;
  color: var(--brand-600);
  font-weight: 600;
  flex-shrink: 0;
}
.ddm-chip-v {
  font-size: 13px;
  color: var(--ink-body);
  letter-spacing: 0;
  word-break: break-word;
}

/* —— 重生成 ACL 提示 —— */
.dd-acl-hint {
  margin: -8px 0 0;
  font-size: 11px;
  letter-spacing: 0.04em;
  color: var(--ink-faint);
}

/* —— 中文勿粘提示 —— */
.dd-note {
  margin: -6px 0 0;
  padding: 8px 14px;
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--ink-body);
  background: color-mix(in srgb, var(--warning) 8%, transparent);
  border: 1px solid color-mix(in srgb, var(--warning) 28%, transparent);
  border-radius: var(--radius-sm);
  b {
    font-weight: 600;
    color: var(--warning);
  }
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
