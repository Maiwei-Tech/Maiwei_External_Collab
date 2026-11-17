<script setup lang="ts">
import { computed, ref } from "vue";
import type { ImageSearchMode } from "@/api/image-search";

defineOptions({ name: "ImageSearchInputPanel" });

const props = defineProps<{
  file: File | null;
  previewUrl: string;
  topK: number;
  mode: ImageSearchMode;
  loading: boolean;
  elapsedSeconds: number;
}>();

const emit = defineEmits<{
  select: [file: File];
  clear: [];
  search: [];
  "update:topK": [value: number];
  "update:mode": [value: ImageSearchMode];
}>();

const inputRef = ref<HTMLInputElement | null>(null);
const dragDepth = ref(0);
const dragging = computed(() => dragDepth.value > 0);

function openPicker() {
  if (!props.loading) inputRef.value?.click();
}

function emitFirstFile(files: FileList | null) {
  const file = files?.item(0);
  if (file) emit("select", file);
}

function handleInput(event: Event) {
  const input = event.target as HTMLInputElement;
  emitFirstFile(input.files);
  input.value = "";
}

function handleKeydown(event: KeyboardEvent) {
  if (event.key !== "Enter" && event.key !== " ") return;
  event.preventDefault();
  openPicker();
}

function handleDragEnter(event: DragEvent) {
  event.preventDefault();
  dragDepth.value += 1;
}

function handleDragLeave(event: DragEvent) {
  event.preventDefault();
  dragDepth.value = Math.max(0, dragDepth.value - 1);
}

function handleDrop(event: DragEvent) {
  event.preventDefault();
  dragDepth.value = 0;
  emitFirstFile(event.dataTransfer?.files ?? null);
}

function updateTopK(value: number | undefined) {
  emit("update:topK", typeof value === "number" ? value : 10);
}
</script>

<template>
  <section class="search-workstation" aria-label="图片搜索输入">
    <div
      class="media-well"
      :class="{ 'is-dragging': dragging, 'has-image': Boolean(previewUrl) }"
      role="button"
      tabindex="0"
      aria-label="选择产品图片，也可以拖放或粘贴图片"
      @click="openPicker"
      @keydown="handleKeydown"
      @dragenter="handleDragEnter"
      @dragover.prevent
      @dragleave="handleDragLeave"
      @drop="handleDrop"
    >
      <input
        ref="inputRef"
        class="file-input"
        type="file"
        accept=".jpg,.jpeg,.png,.webp,.bmp,image/jpeg,image/png,image/webp,image/bmp"
        @change="handleInput"
      />

      <img
        v-if="previewUrl"
        class="query-preview"
        :src="previewUrl"
        :alt="file ? `待搜索图片：${file.name}` : '待搜索图片'"
      />
      <div v-else class="empty-media">
        <IconifyIconOffline icon="ph/upload-simple" class="empty-icon" />
        <strong>放入一张产品图片</strong>
        <span>点击、拖放，或直接 Ctrl+V 粘贴</span>
      </div>
    </div>

    <div class="command-bar">
      <div class="source-summary">
        <IconifyIconOffline icon="ph/upload-simple" class="source-icon" />
        <div>
          <p>{{ file?.name || "支持 JPG、PNG、WEBP、BMP" }}</p>
          <span>{{ file ? "点击图片区可更换" : "单张图片，最大 20MB" }}</span>
        </div>
      </div>

      <div class="command-controls">
        <div class="mode-switch" role="radiogroup" aria-label="搜索方式">
          <button
            type="button"
            :class="{ active: mode === 'whole' }"
            role="radio"
            :aria-checked="mode === 'whole'"
            :disabled="loading"
            @click="emit('update:mode', 'whole')"
          >
            整图搜索
          </button>
          <button
            type="button"
            :class="{ active: mode === 'parts' }"
            role="radio"
            :aria-checked="mode === 'parts'"
            :disabled="loading"
            @click="emit('update:mode', 'parts')"
          >
            部件搜索
          </button>
        </div>

        <label class="count-control" for="image-search-top-k">
          <span>返回数量</span>
          <el-input-number
            id="image-search-top-k"
            :model-value="topK"
            :min="1"
            :max="50"
            :step="1"
            controls-position="right"
            :disabled="loading"
            @update:model-value="updateTopK"
          />
        </label>

        <el-button
          text
          class="clear-action"
          :disabled="loading || !file"
          @click="emit('clear')"
        >
          清除
        </el-button>
        <el-button
          type="primary"
          class="search-action"
          :loading="loading"
          :disabled="!file || loading"
          @click="emit('search')"
        >
          {{ loading ? `搜索中 ${elapsedSeconds}s` : "搜索相似商品" }}
        </el-button>
      </div>
    </div>
  </section>
</template>

<style scoped lang="scss">
.search-workstation {
  margin: 16px 0 18px;
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
}

.media-well {
  display: grid;
  min-height: 220px;
  padding: 18px 24px;
  place-items: center;
  cursor: pointer;
  background: var(--surface-sunken);
  border: 0;
  border-bottom: 1px solid var(--line);
  outline: none;
  transition:
    background-color 160ms ease,
    box-shadow 160ms ease;
}

.media-well:hover,
.media-well:focus-visible,
.media-well.is-dragging {
  background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));
  box-shadow: 0 0 0 2px color-mix(in srgb, var(--brand-600) 30%, transparent)
    inset;
}

.file-input {
  display: none;
}

.query-preview {
  width: 100%;
  height: 184px;
  object-fit: contain;
}

.empty-media {
  display: grid;
  gap: 7px;
  place-items: center;
  font-size: 14px;
  color: var(--ink-muted);
  text-align: center;
}

.empty-media strong {
  font-size: 16px;
  font-weight: 600;
  color: var(--ink-strong);
}

.empty-icon {
  width: 30px;
  height: 30px;
  margin-bottom: 2px;
  color: var(--brand-600);
}

.command-bar {
  display: flex;
  gap: 24px;
  min-height: 68px;
  padding: 10px 12px 10px 18px;
  align-items: center;
  justify-content: space-between;
}

.source-summary {
  display: flex;
  flex: 1 1 220px;
  gap: 11px;
  min-width: 0;
  align-items: center;
}

.source-summary > div {
  min-width: 0;
}

.source-summary p,
.source-summary span {
  margin: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-summary p {
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-strong);
}

.source-summary span {
  display: block;
  margin-top: 2px;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.source-icon {
  flex: 0 0 auto;
  width: 24px;
  height: 24px;
  color: var(--brand-600);
}

.command-controls {
  display: flex;
  flex: 0 0 auto;
  gap: 16px;
  align-items: center;
}

.mode-switch {
  display: flex;
  align-items: stretch;
}

.mode-switch button {
  position: relative;
  min-height: 44px;
  padding: 0 14px;
  font: inherit;
  font-size: 14px;
  color: var(--ink-body);
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 0;
}

.mode-switch button.active {
  font-weight: 600;
  color: var(--brand-600);
  box-shadow: 0 -2px 0 var(--brand-600) inset;
}

.mode-switch button:focus-visible {
  z-index: 2;
  outline: 2px solid color-mix(in srgb, var(--brand-600) 30%, transparent);
  outline-offset: -2px;
}

.count-control {
  display: flex;
  gap: 9px;
  align-items: center;
  font-size: 14px;
  font-weight: 500;
  color: var(--ink-strong);
  white-space: nowrap;
}

.count-control :deep(.el-input-number) {
  width: 92px;
}

.count-control :deep(.el-input__wrapper) {
  min-height: 36px;
  font-size: 14px;
  background: var(--surface-panel);
  border-radius: var(--radius-sm);
  box-shadow: 0 0 0 1px var(--line) inset;
}

.clear-action,
.search-action {
  min-height: 42px;
  margin: 0;
  font-size: 14px;
  border-radius: var(--radius-sm);
}

.search-action {
  min-width: 146px;
}

@media (max-width: 1080px) {
  .command-bar {
    display: grid;
    gap: 6px;
    padding: 10px 12px 12px 18px;
  }

  .command-controls {
    width: 100%;
    justify-content: flex-end;
  }
}

@media (max-width: 720px) {
  .media-well {
    min-height: 210px;
    padding: 16px;
  }

  .command-controls {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 8px 12px;
    justify-content: stretch;
  }

  .mode-switch {
    grid-column: 1 / -1;
  }

  .mode-switch button {
    flex: 1 1 50%;
  }

  .clear-action {
    justify-self: end;
  }

  .search-action {
    grid-column: 1 / -1;
    width: 100%;
  }
}

@media (max-width: 560px) {
  .search-workstation {
    margin-top: 10px;
  }

  .media-well {
    min-height: 190px;
  }

  .query-preview {
    height: 158px;
  }

  .command-bar {
    padding: 12px;
  }

  .source-summary {
    flex-basis: auto;
  }

  .command-controls {
    grid-template-columns: 1fr auto;
  }
}

@media (prefers-reduced-motion: reduce) {
  .media-well {
    transition: none;
  }
}
</style>
