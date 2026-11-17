<script setup lang="ts">
/**
 * 图片上传 — 拖拽 / 点击 / 粘贴 三入口 + 预览。
 *
 * - 客户端校验 ≤5MB,扩展名 jpg/jpeg/png/webp
 * - FileReader → base64,**剥 data:image/...;base64, 前缀**
 * - 双向 v-model:外面拿到 { base64, filename, preview, size }
 * - emit("image-loaded", filename) — 成功落图后,把原始文件名抛给父级,
 *   父级用 prettyName 自动填产品名(仅产品名为空时)
 * - 全局 paste 监听:无图时全局 Ctrl+V 粘贴图片直接接管;有图时让出,
 *   方便用户在其他输入框正常粘贴
 */
import {
  computed,
  ref,
  watch,
  onMounted,
  onBeforeUnmount,
  onActivated,
  onDeactivated
} from "vue";
import { ElMessage } from "element-plus";

export type UploadImage = {
  base64: string;
  filename: string;
  preview: string;
  size: number;
  hint?: string;
};
type UploadModel = UploadImage | UploadImage[] | null;

const props = defineProps<{
  modelValue: UploadModel;
  disabled?: boolean;
  multiple?: boolean;
  maxFiles?: number;
}>();
const emit = defineEmits<{
  "update:modelValue": [v: UploadModel];
  "image-loaded": [filename: string];
}>();

const fileInput = ref<HTMLInputElement | null>(null);
const dragging = ref(false);
const pasted = ref(false); // 粘贴成功后 1s 视觉反馈

const ALLOWED = ["jpg", "jpeg", "png", "webp"];
const MAX = 5 * 1024 * 1024;

const isMulti = computed(() => !!props.multiple);
const maxFiles = computed(() => props.maxFiles ?? 6);
const files = computed<UploadImage[]>(() => {
  if (Array.isArray(props.modelValue)) return props.modelValue;
  return props.modelValue ? [props.modelValue] : [];
});
const selectedIdx = ref(0);
const selectedFile = computed(
  () => files.value[selectedIdx.value] || files.value[0] || null
);
const referenceFiles = computed(() => files.value.slice(1));

watch(files, next => {
  if (!next.length) {
    selectedIdx.value = 0;
  } else if (selectedIdx.value >= next.length) {
    selectedIdx.value = next.length - 1;
  }
});

function fmtSize(b: number) {
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / 1024 / 1024).toFixed(2)} MB`;
}

function openPicker() {
  if (props.disabled) return;
  fileInput.value?.click();
}

function onPick(e: Event) {
  const picked = Array.from((e.target as HTMLInputElement).files || []);
  if (picked.length) loadFiles(isMulti.value ? picked : [picked[0]]);
  (e.target as HTMLInputElement).value = "";
}

function onDrop(e: DragEvent) {
  e.preventDefault();
  dragging.value = false;
  if (props.disabled) return;
  const dropped = Array.from(e.dataTransfer?.files || []);
  if (dropped.length) loadFiles(isMulti.value ? dropped : [dropped[0]]);
}

function onDragOver(e: DragEvent) {
  e.preventDefault();
  if (!props.disabled) dragging.value = true;
}
function onDragLeave() {
  dragging.value = false;
}

function emitFiles(next: UploadImage[]) {
  emit("update:modelValue", isMulti.value ? next : (next[0] ?? null));
}

function loadFiles(nextFiles: File[]) {
  for (const f of nextFiles) loadFile(f);
}

function loadFile(f: File) {
  if (isMulti.value && files.value.length >= maxFiles.value) {
    ElMessage.warning(`最多上传 ${maxFiles.value} 张图`);
    return;
  }
  const ext = f.name.split(".").pop()?.toLowerCase() || "";
  if (!ALLOWED.includes(ext)) {
    ElMessage.error(`扩展名 ${ext || "未知"} 不支持,仅 ${ALLOWED.join(" / ")}`);
    return;
  }
  if (f.size > MAX) {
    ElMessage.error(`图片 ${fmtSize(f.size)} 超过上限 5 MB`);
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    const dataUrl = reader.result as string;
    const base64 = dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : dataUrl;
    const item = {
      base64,
      filename: f.name,
      preview: dataUrl,
      size: f.size,
      hint: ""
    };
    emitFiles(
      isMulti.value ? [...files.value, item].slice(0, maxFiles.value) : [item]
    );
    emit("image-loaded", f.name);
  };
  reader.onerror = () => {
    ElMessage.error("文件读取失败");
  };
  reader.readAsDataURL(f);
}

function clearFile() {
  if (props.disabled) return;
  emit("update:modelValue", isMulti.value ? [] : null);
}

function removeFile(idx: number) {
  if (props.disabled) return;
  const next = files.value.filter((_, i) => i !== idx);
  emitFiles(next);
  if (selectedIdx.value === idx) selectedIdx.value = Math.max(0, idx - 1);
}

function makePrimary(idx: number) {
  if (props.disabled || idx <= 0) return;
  const next = [...files.value];
  const [picked] = next.splice(idx, 1);
  emitFiles([picked, ...next]);
  selectedIdx.value = 0;
}

function selectFile(idx: number) {
  selectedIdx.value = idx;
}

function updateHint(idx: number, value: string) {
  if (props.disabled) return;
  const next = files.value.map((f, i) =>
    i === idx ? { ...f, hint: value.slice(0, 500) } : f
  );
  emitFiles(next);
}

function onHintInput(idx: number, e: Event) {
  updateHint(idx, (e.target as HTMLTextAreaElement).value);
}

/**
 * 剪贴板按钮:调 navigator.clipboard.read() 找 image/* 项。
 * 失败分三档:不支持 / 拒绝授权 / 没图。
 */
async function pasteFromClipboard() {
  if (props.disabled) return;
  if (isMulti.value && files.value.length >= maxFiles.value) {
    ElMessage.warning(`最多上传 ${maxFiles.value} 张图`);
    return;
  }
  if (!navigator.clipboard || !navigator.clipboard.read) {
    ElMessage.error("浏览器不支持剪贴板图片读取,请用拖拽或选文件");
    return;
  }
  try {
    const items = await navigator.clipboard.read();
    for (const item of items) {
      for (const type of item.types) {
        if (type.startsWith("image/")) {
          const blob = await item.getType(type);
          let ext = type.split("/")[1] || "png";
          if (ext === "jpeg") ext = "jpg";
          const fname = `pasted-${Date.now()}.${ext}`;
          const file = new File([blob], fname, { type });
          loadFile(file);
          pasted.value = true;
          setTimeout(() => (pasted.value = false), 900);
          return;
        }
      }
    }
    ElMessage.warning("剪贴板里没有图片");
  } catch (e: any) {
    if (e?.name === "NotAllowedError") {
      ElMessage.error("剪贴板访问被拒绝 — 浏览器需要授权");
    } else {
      ElMessage.error("剪贴板读取失败,请用拖拽或选文件");
    }
  }
}

// 被 keep-alive 缓存(隐藏)时暂停全局 paste,避免看不见的 composer 抢走 Ctrl+V
let pasteActive = true;

/**
 * 全局 paste 监听 — 用户在页面任何位置 Ctrl+V 都能上传。
 * 但已有图时 return,让出 Ctrl+V 给其他输入框(避免抢用户的文字粘贴)。
 */
function onGlobalPaste(e: ClipboardEvent) {
  if (!pasteActive) return;
  if (props.disabled) return;
  if (!isMulti.value && props.modelValue) return;
  if (isMulti.value && files.value.length >= maxFiles.value) return;
  const items = e.clipboardData?.items;
  if (!items) return;
  for (const it of Array.from(items)) {
    if (it.kind === "file" && it.type.startsWith("image/")) {
      const file = it.getAsFile();
      if (file) {
        e.preventDefault();
        loadFile(file);
        pasted.value = true;
        setTimeout(() => (pasted.value = false), 900);
        return;
      }
    }
  }
}

onMounted(() => document.addEventListener("paste", onGlobalPaste));
onBeforeUnmount(() => document.removeEventListener("paste", onGlobalPaste));
// keep-alive:被切到「历史」等隐藏时暂停 paste 接管,激活时恢复
onActivated(() => (pasteActive = true));
onDeactivated(() => (pasteActive = false));
</script>

<template>
  <div class="up">
    <input
      ref="fileInput"
      type="file"
      :multiple="multiple"
      accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
      class="up-hidden"
      @change="onPick"
    />

    <!-- 多图模式:空态/有图态共用 dock,参考图栏第一层即显 -->
    <div v-if="multiple" class="up-have up-have-multi">
      <div class="up-media-dock">
        <figure
          v-if="files.length"
          class="up-primary-stage"
          :class="{ 'is-selected': selectedIdx === 0 }"
        >
          <button class="up-stage-hit" type="button" @click="selectFile(0)">
            <img :src="files[0].preview" :alt="files[0].filename" />
            <span class="up-tile-role">主图</span>
          </button>
          <figcaption class="up-stage-meta">
            <span class="up-name mono">{{ files[0].filename }}</span>
            <span class="up-size mono">{{ fmtSize(files[0].size) }}</span>
          </figcaption>
          <button
            class="up-tile-x"
            type="button"
            :disabled="disabled"
            title="移除这张"
            @click="removeFile(0)"
          >
            ×
          </button>
        </figure>

        <div v-else class="up-stage-empty">
          <div
            class="up-drop up-drop-stage"
            :class="{
              'is-drag': dragging,
              'is-disabled': disabled,
              'is-pasted': pasted
            }"
            title="第 1 张为主图；其余仅作最终出图参考。"
            @click="openPicker"
            @drop="onDrop"
            @dragover="onDragOver"
            @dragleave="onDragLeave"
          >
            <div class="up-drop-icon mono">+</div>
            <div class="up-drop-title">上传产品图</div>
          </div>
          <div class="up-foot">
            <button
              class="upf-btn"
              type="button"
              :disabled="disabled"
              @click="pasteFromClipboard"
            >
              <span class="upf-mark mono">⌘V</span>
              <span class="upf-label">粘贴</span>
            </button>
            <button
              class="upf-btn"
              type="button"
              :disabled="disabled"
              @click="openPicker"
            >
              <span class="upf-mark mono">↑</span>
              <span class="upf-label">选文件</span>
            </button>
          </div>
        </div>

        <aside class="up-ref-panel">
          <div class="up-ref-head">
            <span class="up-ref-head-label">
              参考图
              <el-tooltip
                placement="top"
                :show-after="80"
                content="参考图仅在最终出图时作为额外视觉参考喂给模型;不参与主图识别与提示词生成。第 1 张为主图,其余为参考图(连主图最多 6 张)。"
              >
                <span class="up-ref-help" role="img" aria-label="参考图说明"
                  >?</span
                >
              </el-tooltip>
            </span>
            <span class="mono">{{ files.length }}/{{ maxFiles }}</span>
          </div>
          <div class="up-ref-rail">
            <button
              class="up-ref-add"
              type="button"
              :disabled="disabled || files.length >= maxFiles"
              :title="files.length ? '添加参考图' : '添加图片(第 1 张为主图)'"
              @click="openPicker"
            >
              <span class="mono">+</span>
            </button>
            <figure
              v-for="(f, refIdx) in referenceFiles"
              :key="`${f.filename}-${refIdx + 1}`"
              class="up-ref-tile"
              :class="{ 'is-selected': selectedIdx === refIdx + 1 }"
            >
              <button
                class="up-ref-hit"
                type="button"
                @click="selectFile(refIdx + 1)"
              >
                <img :src="f.preview" :alt="f.filename" />
                <span class="up-tile-role">参考 {{ refIdx + 1 }}</span>
              </button>
              <button
                class="up-tile-primary"
                type="button"
                :disabled="disabled"
                @click="makePrimary(refIdx + 1)"
              >
                设为主图
              </button>
              <button
                class="up-tile-x"
                type="button"
                :disabled="disabled"
                title="移除这张"
                @click="removeFile(refIdx + 1)"
              >
                ×
              </button>
            </figure>
          </div>
        </aside>
      </div>

      <div v-if="selectedFile" class="up-selected-note">
        <div class="up-selected-title">
          <span>{{
            selectedIdx === 0 ? "主图说明" : `参考 ${selectedIdx} 说明`
          }}</span>
          <span class="mono">{{ (selectedFile.hint || "").length }}/500</span>
        </div>
        <textarea
          class="up-hint"
          :value="selectedFile.hint || ''"
          :disabled="disabled"
          maxlength="500"
          placeholder="说明，可空"
          @input="onHintInput(selectedIdx, $event)"
        />
      </div>

      <div v-if="files.length" class="up-actions">
        <button
          class="up-btn"
          :disabled="disabled || files.length >= maxFiles"
          @click="openPicker"
        >
          添加
        </button>
        <button class="up-btn ghost" :disabled="disabled" @click="clearFile">
          清除
        </button>
      </div>
    </div>

    <!-- 单图空态:拖拽区 + 底部 segmented footer -->
    <template v-else-if="files.length === 0">
      <div
        class="up-drop"
        :class="{
          'is-drag': dragging,
          'is-disabled': disabled,
          'is-pasted': pasted
        }"
        title="支持 JPG / PNG / WEBP，≤ 5 MB"
        @click="openPicker"
        @drop="onDrop"
        @dragover="onDragOver"
        @dragleave="onDragLeave"
      >
        <div class="up-drop-icon mono">+</div>
        <div class="up-drop-title">上传产品图</div>
      </div>
      <div class="up-foot">
        <button
          class="upf-btn"
          type="button"
          :disabled="disabled"
          @click="pasteFromClipboard"
        >
          <span class="upf-mark mono">⌘V</span>
          <span class="upf-label">粘贴</span>
        </button>
        <button
          class="upf-btn"
          type="button"
          :disabled="disabled"
          @click="openPicker"
        >
          <span class="upf-mark mono">↑</span>
          <span class="upf-label">选文件</span>
        </button>
      </div>
    </template>

    <!-- 单图有图态 -->
    <div v-else class="up-have">
      <div class="up-preview">
        <img :src="files[0].preview" :alt="files[0].filename" />
      </div>
      <div class="up-meta">
        <span class="up-name mono">{{ files[0].filename }}</span>
        <span class="up-size mono">{{ fmtSize(files[0].size) }}</span>
      </div>
      <div class="up-actions">
        <button class="up-btn" :disabled="disabled" @click="openPicker">
          换一张
        </button>
        <button class="up-btn ghost" :disabled="disabled" @click="clearFile">
          清除
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.up {
  display: flex;
  flex-direction: column;
  height: 100%;
  gap: 0;
}
.up-hidden {
  display: none;
}

/* ─── 拖拽区(无图态主体)─── */
.up-drop {
  flex: 1;
  min-height: 320px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding: 32px 28px;
  background:
    radial-gradient(
      circle at 50% 42%,
      color-mix(in srgb, var(--brand-600) 5%, transparent),
      transparent 38%
    ),
    linear-gradient(
      145deg,
      color-mix(in srgb, var(--surface-panel) 94%, var(--brand-50)),
      color-mix(in srgb, var(--surface-base) 88%, var(--surface-panel))
    );
  border: 1px solid color-mix(in srgb, var(--line) 90%, var(--brand-600));
  border-radius: calc(var(--radius-lg) + 10px) calc(var(--radius-lg) + 10px) 0 0;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 78%, transparent);
  cursor: pointer;
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--ink-0) 78%, transparent),
    0 14px 34px color-mix(in srgb, var(--ink-900) 7%, transparent);
  transition:
    border-color 0.18s ease-out,
    background 0.2s ease-out,
    box-shadow 0.2s ease-out;

  &:hover:not(.is-disabled) {
    border-color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 3%, transparent);
    box-shadow:
      inset 0 1px 0 color-mix(in srgb, var(--ink-0) 78%, transparent),
      0 18px 42px color-mix(in srgb, var(--brand-600) 12%, transparent);
  }
  &.is-drag {
    border-color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  }
  &.is-pasted {
    border-color: var(--brand-600);
    animation: up-paste-flash 0.9s ease-out;
  }
  &.is-disabled {
    cursor: not-allowed;
    opacity: 0.5;
  }
}
@keyframes up-paste-flash {
  0% {
    background: color-mix(in srgb, var(--brand-600) 18%, transparent);
    box-shadow: inset 0 0 0 2px var(--brand-600);
  }
  100% {
    background: var(--surface-base);
    box-shadow: inset 0 0 0 0 transparent;
  }
}

.up-drop-icon {
  width: 54px;
  height: 54px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 32px;
  font-weight: 300;
  border: 1px solid color-mix(in srgb, var(--brand-600) 24%, var(--line));
  border-radius: calc(var(--radius-lg) + 8px);
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
  margin-bottom: 2px;
}
.up-drop-title {
  font-size: 15px;
  font-weight: 500;
  color: var(--ink-strong);
  letter-spacing: -0.005em;
}
/* ─── Segmented footer · §3.12 inspector + segmented action ─── */
.up-foot {
  display: grid;
  grid-template-columns: 1fr 1fr;
  background: color-mix(in srgb, var(--surface-panel) 92%, var(--surface-base));
  border: 1px solid color-mix(in srgb, var(--line) 90%, var(--brand-600));
  border-top: 0;
  border-radius: 0 0 calc(var(--radius-lg) + 10px) calc(var(--radius-lg) + 10px);
}
.upf-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 12px 8px;
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 500;
  background: transparent;
  border: 0;
  cursor: pointer;
  color: var(--ink-muted);
  transition: all 0.15s ease-out;
  letter-spacing: 0.01em;

  /* 中间 1px hairline 分隔 */
  & + & {
    border-left: 1px solid var(--line);
  }

  .upf-mark {
    font-size: 13px;
    color: var(--ink-faint);
    letter-spacing: 0.05em;
    font-weight: 600;
    transition: color 0.15s ease-out;
  }

  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
    color: var(--brand-600);
    .upf-mark {
      color: var(--brand-600);
    }
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}

/* ─── 有图态 ─── */
.up-have {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
}
.up-have-multi {
  min-height: 100%;
  gap: 12px;
}
.up-media-dock {
  display: grid;
  grid-template-columns: minmax(300px, 500px) 108px;
  align-items: start;
  gap: 12px;
  width: 100%; /* flex 容器里 margin auto 会 shrink-to-fit,空态内容窄会塌成一条 */
  max-width: 620px;
  margin-inline: auto; /* 窄屏单列时居中,不靠左留白 */
}
/* dock 内空态:拖拽区 + footer 竖向拼接,占主图格位置 */
.up-stage-empty {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.up-drop-stage {
  min-height: 400px;
}
.up-primary-stage {
  position: relative;
  margin: 0;
  min-height: 0;
  aspect-ratio: 1 / 1;
  display: flex;
  flex-direction: column;
  background: linear-gradient(
    145deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    color-mix(in srgb, var(--surface-base) 88%, var(--surface-panel))
  );
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  border-radius: calc(var(--radius-lg) + 10px);
  overflow: hidden;
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--ink-0) 78%, transparent),
    0 14px 34px color-mix(in srgb, var(--ink-900) 8%, transparent);
  transition:
    border-color 0.15s ease-out,
    box-shadow 0.15s ease-out;

  &.is-selected {
    border-color: color-mix(in srgb, var(--brand-600) 58%, var(--line));
    box-shadow:
      inset 0 1px 0 color-mix(in srgb, var(--ink-0) 78%, transparent),
      0 18px 42px color-mix(in srgb, var(--brand-600) 14%, transparent),
      0 0 0 4px color-mix(in srgb, var(--brand-600) 9%, transparent);
  }
}
.up-stage-hit,
.up-ref-hit {
  width: 100%;
  padding: 0;
  background: transparent;
  border: 0;
  cursor: pointer;
  font-family: var(--font-sans);
  color: inherit;
}
.up-stage-hit {
  position: relative;
  flex: 1;
  min-height: 0;
  display: flex;
  align-items: center;
  justify-content: center;

  img {
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
}
.up-tile-role {
  position: absolute;
  left: 10px;
  top: 10px;
  padding: 4px 9px;
  font-size: 12.5px;
  font-weight: 650;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--surface-panel) 92%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, var(--line));
  border-radius: 999px;
  backdrop-filter: blur(4px);
}
.up-stage-meta {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 10px;
  padding: 10px 12px 12px;
  border-top: 1px solid color-mix(in srgb, var(--line) 76%, transparent);
}
.up-ref-head,
.up-selected-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--ink-muted);
  font-size: 13.5px;
  font-weight: 650;

  .mono {
    color: var(--ink-faint);
    font-size: 11.5px;
    letter-spacing: 0.04em;
  }
}
.up-ref-head-label {
  display: inline-flex;
  align-items: center;
}
.up-ref-help {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 15px;
  height: 15px;
  margin-left: 5px;
  font-size: 10.5px;
  font-weight: 700;
  line-height: 1;
  color: var(--ink-faint);
  background: color-mix(in srgb, var(--ink-faint) 14%, transparent);
  border: 1px solid color-mix(in srgb, var(--line) 90%, transparent);
  border-radius: 999px;
  cursor: help;
  transition:
    color 0.15s,
    background 0.15s,
    border-color 0.15s;
  &:hover {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
    border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
  }
}
.up-ref-panel {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
.up-ref-rail {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 500px;
  overflow-y: auto;
  padding: 2px 2px 4px;
  scrollbar-width: thin;
}
.up-ref-add,
.up-ref-tile {
  flex: 0 0 96px;
  width: 96px;
  height: 96px;
  aspect-ratio: 1 / 1;
  border-radius: calc(var(--radius-lg) + 6px);
}
.up-ref-add {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--surface-panel) 82%, var(--surface-base));
  border: 1px dashed color-mix(in srgb, var(--brand-600) 32%, var(--line));
  color: var(--brand-600);
  cursor: pointer;
  transition:
    background 0.15s ease-out,
    border-color 0.15s ease-out;

  span {
    width: 34px;
    height: 34px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border-radius: 999px;
    background: color-mix(in srgb, var(--brand-600) 9%, transparent);
    font-size: 22px;
    line-height: 1;
  }

  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
    border-color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.42;
    cursor: not-allowed;
  }
}
.up-ref-tile {
  position: relative;
  margin: 0;
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  transition:
    border-color 0.15s ease-out,
    box-shadow 0.15s ease-out;

  &.is-selected {
    border-color: var(--brand-600);
    box-shadow: 0 0 0 4px color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
}
.up-ref-hit {
  position: relative;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--surface-base) 86%, var(--surface-panel));

  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }

  .up-tile-role {
    left: 6px;
    top: 6px;
    padding: 2px 6px;
    font-size: 11.5px;
  }
}
.up-tile-primary {
  position: absolute;
  left: 6px;
  right: 6px;
  bottom: 6px;
  padding: 4px 6px;
  font-family: var(--font-sans);
  font-size: 12.5px;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--surface-panel) 92%, transparent);
  border: 1px solid color-mix(in srgb, var(--brand-600) 28%, var(--line));
  border-radius: 999px;
  cursor: pointer;
  transition:
    background 0.15s,
    border-color 0.15s;
  &:hover:not(:disabled) {
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
    border-color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}
.up-selected-note {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  max-width: 620px;
  margin-inline: auto;
  width: 100%;
  background: color-mix(in srgb, var(--surface-panel) 84%, var(--surface-base));
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  border-radius: calc(var(--radius-lg) + 6px);
}
.up-hint {
  width: 100%;
  min-height: 72px;
  margin: 0;
  padding: 10px 12px;
  resize: vertical;
  font-family: var(--font-sans);
  font-size: 13.5px;
  line-height: 1.45;
  color: var(--ink-strong);
  background: color-mix(in srgb, var(--surface-panel) 90%, var(--surface-base));
  border: 1px solid color-mix(in srgb, var(--line) 84%, transparent);
  border-radius: calc(var(--radius-lg) + 2px);
  outline: none;
  transition:
    border-color 0.15s,
    background 0.15s;
  &::placeholder {
    color: var(--ink-faint);
  }
  &:focus {
    border-color: var(--brand-600);
    background: var(--surface-panel);
  }
  &:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }
}
.up-tile-x {
  position: absolute;
  top: 8px;
  right: 8px;
  width: 26px;
  height: 26px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-muted);
  background: color-mix(in srgb, var(--surface-panel) 92%, transparent);
  border: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
  border-radius: 999px;
  cursor: pointer;
  transition:
    color 0.15s,
    border-color 0.15s;
  &:hover:not(:disabled) {
    color: var(--danger);
    border-color: color-mix(in srgb, var(--danger) 36%, var(--line));
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
}
.up-preview {
  width: 100%;
  min-height: 320px;
  background: linear-gradient(
    145deg,
    color-mix(in srgb, var(--surface-panel) 94%, var(--brand-50)),
    color-mix(in srgb, var(--surface-base) 88%, var(--surface-panel))
  );
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  border-radius: calc(var(--radius-lg) + 10px);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  box-shadow:
    inset 0 1px 0 color-mix(in srgb, var(--ink-0) 78%, transparent),
    0 14px 34px color-mix(in srgb, var(--ink-900) 8%, transparent);
  img {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
  }
}
.up-meta {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 8px;
  padding: 0 2px;
}
.up-name {
  font-size: 13.5px;
  color: var(--ink-strong);
  font-weight: 500;
  word-break: break-all;
  flex: 1;
}
.up-size {
  font-size: 12px;
  color: var(--ink-muted);
  letter-spacing: 0.04em;
  white-space: nowrap;
}
.up-actions {
  display: flex;
  gap: 8px;
  margin-top: auto; /* 顶到底,让 preview 占多余空间 */
  max-width: 540px;
}
.up-have-multi .up-actions {
  width: 100%;
  max-width: 620px;
  margin-inline: auto; /* 多图态:跟 dock 一起居中 */
}
.up-btn {
  flex: 1;
  padding: 10px 14px;
  font-size: 13.5px;
  font-weight: 500;
  font-family: var(--font-sans);
  border: 1px solid var(--line);
  background: var(--surface-panel);
  color: var(--ink-strong);
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition:
    border-color 0.15s,
    background 0.15s;
  &:hover:not(:disabled) {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.4;
    cursor: not-allowed;
  }
  &.ghost {
    background: transparent;
    color: var(--ink-muted);
  }
}

@media (max-width: 720px) {
  .up-drop,
  .up-preview {
    min-height: 240px;
  }
  .up-media-dock {
    grid-template-columns: 1fr;
    max-width: none;
  }
  .up-ref-rail {
    flex-direction: row;
    max-height: none;
    overflow-x: auto;
    overflow-y: hidden;
  }
  .up-primary-stage {
    min-height: 0;
  }
  .up-stage-hit {
    min-height: 0;
  }
  .up-ref-add,
  .up-ref-tile {
    flex-basis: 96px;
    width: 96px;
    height: 96px;
  }
}
</style>
