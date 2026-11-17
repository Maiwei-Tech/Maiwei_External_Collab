<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { getImageBlob, type ImageSearchResult } from "@/api/image-search";
import { formatCost, formatScore } from "../logic";

defineOptions({ name: "ImageSearchResultItem" });

const props = defineProps<{
  result: ImageSearchResult;
  index: number;
  showDetails: boolean;
}>();
const emit = defineEmits<{
  preview: [payload: { result: ImageSearchResult; url: string }];
}>();

const rootRef = ref<HTMLElement | null>(null);
const imageUrl = ref("");
const imageLoading = ref(false);
const imageFailed = ref(false);
const expanded = ref(false);
let observer: IntersectionObserver | null = null;
let controller: AbortController | null = null;

const scoreText = computed(() => formatScore(props.result.score));
const costText = computed(() => formatCost(props.result.purchase_cost ?? 0));

async function loadImage() {
  if (imageUrl.value || imageLoading.value || imageFailed.value) return;
  imageLoading.value = true;
  controller = new AbortController();
  try {
    const blob = await getImageBlob(props.result.id, controller.signal);
    imageUrl.value = URL.createObjectURL(blob);
  } catch (error) {
    if ((error as Error)?.name !== "AbortError") imageFailed.value = true;
  } finally {
    imageLoading.value = false;
  }
}

function openPreview() {
  if (imageUrl.value)
    emit("preview", { result: props.result, url: imageUrl.value });
}

onMounted(() => {
  if (!("IntersectionObserver" in window)) {
    void loadImage();
    return;
  }
  observer = new IntersectionObserver(
    entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      observer?.disconnect();
      void loadImage();
    },
    { rootMargin: "240px" }
  );
  if (rootRef.value) observer.observe(rootRef.value);
});

onBeforeUnmount(() => {
  observer?.disconnect();
  controller?.abort();
  if (imageUrl.value) URL.revokeObjectURL(imageUrl.value);
});
</script>

<template>
  <article
    ref="rootRef"
    class="result-item"
    :style="{ '--result-index': Math.min(index, 10) }"
  >
    <button
      class="image-canvas"
      type="button"
      :disabled="!imageUrl"
      :aria-label="
        imageUrl
          ? `查看 ${(showDetails && result.sku_code) || '商品'} 大图`
          : '商品图片加载中'
      "
      @click="openPreview"
    >
      <img
        v-if="imageUrl"
        :src="imageUrl"
        :alt="
          (showDetails && (result.product_name || result.sku_code)) ||
          '搜索结果商品'
        "
        loading="lazy"
      />
      <span v-else-if="imageFailed" class="image-fallback">
        <IconifyIconOffline icon="ph/image-square-duotone" />
        图片暂不可用
      </span>
      <span v-else class="image-loading" aria-label="正在加载商品图片" />
    </button>

    <div class="result-copy">
      <div class="identity-row">
        <h3 v-if="showDetails">{{ result.sku_code || "未识别 SKU" }}</h3>
        <span class="score-text" :aria-label="`相似度 ${scoreText}`">
          <span>相似度</span>
          {{ scoreText }}
        </span>
      </div>

      <p v-if="showDetails && result.product_name" class="product-name">
        {{ result.product_name }}
      </p>

      <dl
        v-if="showDetails && (result.supplier_name || costText)"
        class="meta-list"
      >
        <div v-if="result.supplier_name">
          <dt>供应商</dt>
          <dd>{{ result.supplier_name }}</dd>
        </div>
        <div v-if="costText">
          <dt>采购成本</dt>
          <dd>{{ costText }}</dd>
        </div>
      </dl>

      <div
        v-if="showDetails && result.similar_items?.length"
        class="similar-section"
      >
        <button
          type="button"
          class="similar-toggle"
          :aria-expanded="expanded"
          @click="expanded = !expanded"
        >
          <span>+{{ result.similar_items.length }} 个同款</span>
          <span class="toggle-action">
            {{ expanded ? "收起" : "查看同款" }}
            <IconifyIconOffline
              :icon="expanded ? 'ph/caret-down' : 'ph/caret-right'"
            />
          </span>
        </button>
        <div v-if="expanded" class="similar-list">
          <div
            v-for="item in result.similar_items"
            :key="item.id"
            class="similar-row"
          >
            <span>{{ item.sku_code || "未识别 SKU" }}</span>
            <span>同款图片</span>
          </div>
        </div>
      </div>
    </div>
  </article>
</template>

<style scoped lang="scss">
.result-item {
  min-width: 0;
  animation: result-in 260ms ease both;
  animation-delay: calc(var(--result-index) * 32ms);
}

.image-canvas {
  position: relative;
  display: grid;
  width: 100%;
  aspect-ratio: 1 / 0.82;
  padding: 18px;
  overflow: hidden;
  cursor: zoom-in;
  background: var(--surface-sunken);
  border: 0;
  border-radius: var(--radius-sm);
}

.image-canvas:disabled {
  cursor: default;
}

.image-canvas:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 3px;
}

.image-canvas img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  transition: transform 180ms ease;
}

.image-canvas:not(:disabled):hover img {
  transform: scale(1.018);
}

.image-fallback {
  display: grid;
  gap: 8px;
  place-content: center;
  font-size: 13.5px;
  color: var(--ink-muted);
}

.image-fallback :deep(svg) {
  width: 27px;
  height: 27px;
  margin: 0 auto;
}

.image-loading {
  width: 24px;
  height: 24px;
  place-self: center;
  border: 2px solid color-mix(in srgb, var(--brand-600) 18%, transparent);
  border-top-color: var(--brand-600);
  border-radius: 50%;
  animation: spin 700ms linear infinite;
}

.result-copy {
  padding: 13px 3px 0;
}

.identity-row {
  display: flex;
  gap: 12px;
  align-items: baseline;
  justify-content: space-between;
}

.identity-row h3 {
  min-width: 0;
  margin: 0;
  overflow: hidden;
  font-family: var(--font-mono);
  font-size: 15px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--ink-strong);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.product-name {
  display: -webkit-box;
  margin: 4px 0 0;
  overflow: hidden;
  font-size: 14px;
  line-height: 1.5;
  color: var(--ink-body);
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.score-text {
  flex: 0 0 auto;
  font-family: var(--font-mono);
  font-size: 14px;
  font-weight: 600;
  color: var(--brand-600);
  white-space: nowrap;
}

.score-text span {
  margin-right: 4px;
  font-family: var(--font-sans);
  font-weight: 400;
  color: var(--ink-muted);
}

.meta-list {
  display: grid;
  gap: 4px;
  margin: 10px 0 0;
  font-size: 13.5px;
}

.meta-list div {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 8px;
}

.meta-list dt {
  color: var(--ink-muted);
}

.meta-list dd {
  min-width: 0;
  margin: 0;
  overflow: hidden;
  color: var(--ink-body);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.similar-section {
  margin-top: 12px;
  border-top: 1px solid var(--line);
}

.similar-toggle {
  display: flex;
  width: 100%;
  min-height: 38px;
  padding: 0;
  align-items: center;
  justify-content: space-between;
  font: inherit;
  font-size: 13.5px;
  color: var(--brand-600);
  cursor: pointer;
  background: transparent;
  border: 0;
}

.toggle-action {
  display: inline-flex;
  gap: 4px;
  align-items: center;
}

.similar-list {
  border-top: 1px solid var(--line);
}

.similar-row {
  display: flex;
  min-height: 35px;
  align-items: center;
  justify-content: space-between;
  font-size: 13.5px;
  color: var(--ink-body);
  border-bottom: 1px solid var(--line);
}

.similar-row:last-child {
  border-bottom: 0;
}

.similar-row span:last-child {
  font-size: 11px;
  color: var(--ink-faint);
}

@keyframes result-in {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .result-item,
  .image-loading {
    animation: none;
  }

  .image-canvas img {
    transition: none;
  }
}
</style>
