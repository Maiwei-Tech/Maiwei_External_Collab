<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import {
  getImageSearchHealth,
  searchImages,
  type ImageSearchHealth,
  type ImageSearchMode,
  type ImageSearchResult
} from "@/api/image-search";
import {
  bindImagePaste,
  clampTopK,
  imageSearchErrorMessage,
  validateSelectedImage
} from "./logic";
import ImageInputPanel from "./components/ImageInputPanel.vue";
import ImagePreviewDialog from "./components/ImagePreviewDialog.vue";
import ImageResultItem from "./components/ImageResultItem.vue";

defineOptions({ name: "ImageSearchWorkbench" });

const selectedFile = ref<File | null>(null);
const previewUrl = ref("");
const topK = ref(10);
const mode = ref<ImageSearchMode>("whole");
const searching = ref(false);
const elapsedSeconds = ref(0);
const results = ref<ImageSearchResult[]>([]);
const canViewDetails = ref(false);
const didSearch = ref(false);
const errorMessage = ref("");
const health = ref<ImageSearchHealth | null>(null);
const healthOffline = ref(false);
const previewOpen = ref(false);
const previewImageUrl = ref("");
const previewResult = ref<ImageSearchResult | null>(null);

let unbindPaste: (() => void) | null = null;
let healthTimer: ReturnType<typeof setTimeout> | null = null;
let elapsedTimer: ReturnType<typeof setInterval> | null = null;

const healthLabel = computed(() => {
  if (healthOffline.value) return "服务未连接";
  if (!health.value) return "正在检查服务";
  if (health.value.status !== "ready") return "服务正在启动";
  if (health.value.sync?.stale) return "服务就绪 · 图库待同步";
  return "服务就绪";
});

const healthTone = computed(() => {
  if (healthOffline.value) return "offline";
  if (!health.value || health.value.status !== "ready") return "loading";
  return health.value.sync?.stale ? "warning" : "ready";
});

function revokePreviewUrl() {
  if (!previewUrl.value) return;
  URL.revokeObjectURL(previewUrl.value);
  previewUrl.value = "";
}

function closeResultPreview() {
  previewOpen.value = false;
  previewImageUrl.value = "";
  previewResult.value = null;
}

function clearResults() {
  closeResultPreview();
  results.value = [];
  canViewDetails.value = false;
  didSearch.value = false;
}

function selectFile(file: File) {
  const validationError = validateSelectedImage(file);
  if (validationError) {
    errorMessage.value = validationError;
    return;
  }
  revokePreviewUrl();
  selectedFile.value = file;
  previewUrl.value = URL.createObjectURL(file);
  errorMessage.value = "";
  clearResults();
}

function clearSelection() {
  if (searching.value) return;
  revokePreviewUrl();
  selectedFile.value = null;
  errorMessage.value = "";
  clearResults();
}

function startElapsedTimer() {
  elapsedSeconds.value = 0;
  if (elapsedTimer) clearInterval(elapsedTimer);
  elapsedTimer = setInterval(() => {
    elapsedSeconds.value += 1;
  }, 1000);
}

function stopElapsedTimer() {
  if (elapsedTimer) clearInterval(elapsedTimer);
  elapsedTimer = null;
}

async function runSearch() {
  if (searching.value || !selectedFile.value) return;
  searching.value = true;
  errorMessage.value = "";
  clearResults();
  startElapsedTimer();
  topK.value = clampTopK(topK.value);
  try {
    const response = await searchImages(
      selectedFile.value,
      topK.value,
      mode.value
    );
    canViewDetails.value = response.can_view_details === true;
    results.value = response.results;
    didSearch.value = true;
  } catch (error) {
    errorMessage.value = imageSearchErrorMessage(error);
  } finally {
    searching.value = false;
    stopElapsedTimer();
  }
}

function openResultPreview(payload: {
  result: ImageSearchResult;
  url: string;
}) {
  previewResult.value = payload.result;
  previewImageUrl.value = payload.url;
  previewOpen.value = true;
}

async function probeHealth() {
  if (healthTimer) clearTimeout(healthTimer);
  try {
    health.value = await getImageSearchHealth();
    healthOffline.value = false;
    if (health.value.status !== "ready") {
      healthTimer = setTimeout(() => void probeHealth(), 5000);
    }
  } catch {
    health.value = null;
    healthOffline.value = true;
  }
}

onMounted(() => {
  unbindPaste = bindImagePaste(document, selectFile);
  void probeHealth();
});

onBeforeUnmount(() => {
  unbindPaste?.();
  if (healthTimer) clearTimeout(healthTimer);
  stopElapsedTimer();
  revokePreviewUrl();
  closeResultPreview();
});
</script>

<template>
  <main class="image-search-page">
    <PageHeader
      title="产品图像搜索"
      subtitle="上传、拖放或粘贴产品图片，查找相似商品"
    >
      <div
        class="service-status"
        :class="healthTone"
        role="status"
        aria-live="polite"
      >
        <span class="status-dot" aria-hidden="true" />
        <span>{{ healthLabel }}</span>
      </div>
    </PageHeader>

    <ImageInputPanel
      :file="selectedFile"
      :preview-url="previewUrl"
      :top-k="topK"
      :mode="mode"
      :loading="searching"
      :elapsed-seconds="elapsedSeconds"
      @select="selectFile"
      @clear="clearSelection"
      @search="runSearch"
      @update:top-k="topK = clampTopK($event)"
      @update:mode="mode = $event"
    />

    <div v-if="errorMessage" class="feedback-band error" role="alert">
      <div>
        <strong>{{ errorMessage }}</strong>
        <span>可以保留当前图片并再次尝试。</span>
      </div>
      <el-button v-if="selectedFile" plain @click="runSearch">重试</el-button>
    </div>

    <div
      v-if="searching"
      class="search-progress"
      role="status"
      aria-live="polite"
    >
      <span class="progress-spinner" aria-hidden="true" />
      <div>
        <strong>正在搜索相似商品</strong>
        <span>
          {{
            mode === "parts" ? "正在识别图片中的商品部件" : "正在比对整张产品图"
          }}
          · {{ elapsedSeconds }} 秒
        </span>
      </div>
    </div>

    <section
      v-else-if="results.length"
      class="results-section"
      aria-labelledby="result-heading"
    >
      <header class="results-heading">
        <div>
          <h2 id="result-heading">搜索结果</h2>
          <span>{{ results.length }} 组结果</span>
        </div>
        <span v-if="health?.sync?.last_sync" class="sync-time">
          图库同步 {{ health.sync.last_sync }}
        </span>
      </header>
      <div class="results-grid">
        <ImageResultItem
          v-for="(result, index) in results"
          :key="result.id"
          :result="result"
          :index="index"
          :show-details="canViewDetails"
          @preview="openResultPreview"
        />
      </div>
    </section>

    <section v-else-if="didSearch" class="empty-result" aria-live="polite">
      <IconifyIconOffline icon="ph/magnifying-glass" />
      <h2>未找到相似商品</h2>
      <p>可以换一张角度更正、主体更清晰的图片再试。</p>
    </section>

    <ImagePreviewDialog
      v-model="previewOpen"
      :image-url="previewImageUrl"
      :result="previewResult"
      :show-details="canViewDetails"
    />
  </main>
</template>

<style scoped lang="scss">
.image-search-page {
  min-height: calc(100svh - 112px);
  padding: 16px 20px 36px;
  font-family: var(--font-sans);
  color: var(--ink-body);
  background: var(--surface-panel);
}

.service-status {
  display: inline-flex;
  gap: 7px;
  align-items: center;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.status-dot {
  width: 8px;
  height: 8px;
  background: var(--ink-faint);
  border-radius: 50%;
}

.service-status.ready .status-dot {
  background: var(--success);
}

.service-status.warning .status-dot,
.service-status.loading .status-dot {
  background: var(--warning);
}

.service-status.loading .status-dot {
  animation: status-pulse 1.4s ease-in-out infinite;
}

.service-status.offline .status-dot {
  background: var(--danger);
}

.feedback-band,
.search-progress {
  display: flex;
  gap: 18px;
  min-height: 70px;
  padding: 15px 18px;
  align-items: center;
  justify-content: space-between;
  background: var(--surface-sunken);
  border-radius: var(--radius-sm);
}

.feedback-band.error {
  background: color-mix(in srgb, var(--danger) 7%, var(--surface-panel));
}

.feedback-band div,
.search-progress div {
  display: grid;
  gap: 3px;
}

.feedback-band strong,
.search-progress strong {
  font-size: 14px;
  color: var(--ink-strong);
}

.feedback-band span,
.search-progress span {
  font-size: 13.5px;
  color: var(--ink-muted);
}

.search-progress {
  justify-content: flex-start;
}

.progress-spinner {
  width: 26px;
  height: 26px;
  border: 2px solid color-mix(in srgb, var(--brand-600) 16%, transparent);
  border-top-color: var(--brand-600);
  border-radius: 50%;
  animation: spin 700ms linear infinite;
}

.results-section {
  padding-top: 0;
}

.results-heading {
  display: flex;
  gap: 16px;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 16px;
  padding: 14px 0 11px;
  border-bottom: 1px solid var(--line);
}

.results-heading > div {
  display: flex;
  gap: 14px;
  align-items: baseline;
}

.results-heading h2 {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
  color: var(--ink-strong);
}

.results-heading span {
  font-size: 13.5px;
  color: var(--ink-muted);
}

.sync-time {
  font-family: var(--font-mono);
  font-size: 10.5px !important;
  color: var(--ink-faint) !important;
}

.results-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(250px, 1fr));
  gap: 28px 20px;
}

.empty-result {
  display: grid;
  min-height: 260px;
  place-content: center;
  color: var(--ink-muted);
  text-align: center;
}

.empty-result :deep(svg) {
  width: 34px;
  height: 34px;
  margin: 0 auto 12px;
  color: var(--brand-600);
}

.empty-result h2 {
  margin: 0;
  font-size: 17px;
  color: var(--ink-strong);
}

.empty-result p {
  margin: 7px 0 0;
  font-size: 13.5px;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes status-pulse {
  50% {
    opacity: 0.35;
  }
}

@media (max-width: 720px) {
  .image-search-page {
    padding: 12px 14px 28px;
  }

  .image-search-page :deep(.portal-page-header) {
    display: grid;
    grid-template-columns: 1fr;
    gap: 5px;
  }

  .image-search-page :deep(.pph-titles) {
    display: grid;
    gap: 3px;
  }

  .image-search-page :deep(.pph-title) {
    white-space: nowrap;
  }

  .results-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 24px 14px;
  }

  .results-heading {
    align-items: flex-start;
  }

  .sync-time {
    display: none;
  }
}

@media (max-width: 420px) {
  .results-grid {
    grid-template-columns: 1fr;
  }
}

@media (prefers-reduced-motion: reduce) {
  .progress-spinner,
  .service-status.loading .status-dot {
    animation: none;
  }
}
</style>
