<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import { fetchSkuQcImages, loadLingxingQcImageBlob } from "@/api/prompt-gen";
import { createLingxingQcLoader } from "./lingxing-qc-loader";

const props = defineProps<{ sku: string }>();
const loader = createLingxingQcLoader({
  list: fetchSkuQcImages,
  image: loadLingxingQcImageBlob
});
const { state } = loader;
const grid = ref<HTMLElement>();
const viewerId = ref<number | null>(null);
const viewerUrl = computed(
  () => state.images.find(image => image.id === viewerId.value)?.url || ""
);
const hiddenCount = computed(() =>
  Math.max(0, state.total - state.images.length)
);
let observer: IntersectionObserver | undefined;
let renderSequence = 0;

async function refresh() {
  const current = ++renderSequence;
  observer?.disconnect();
  viewerId.value = null;
  await loader.load(props.sku);
  await nextTick();
  if (current !== renderSequence || !grid.value) return;
  if (!("IntersectionObserver" in window)) {
    state.images.forEach(image => void loader.enqueue(image.id));
    return;
  }
  observer = new IntersectionObserver(
    entries => {
      if (current !== renderSequence) return;
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        observer?.unobserve(entry.target);
        void loader.enqueue(Number((entry.target as HTMLElement).dataset.qcId));
      }
    },
    { rootMargin: "200px" }
  );
  grid.value
    .querySelectorAll("[data-qc-id]")
    .forEach(element => observer?.observe(element));
}

watch(() => props.sku, refresh, { immediate: true });
onBeforeUnmount(() => {
  renderSequence += 1;
  observer?.disconnect();
  viewerId.value = null;
  loader.dispose();
});
</script>

<template>
  <section class="lingxing-qc-images" aria-label="领星质检图">
    <header class="qc-header">
      <div>
        <h3>领星质检图</h3>
        <p v-if="state.sku" class="qc-sku">本地 SKU：{{ state.sku }}</p>
      </div>
      <el-button
        class="studio-ghost"
        :loading="state.phase === 'loading'"
        :disabled="!sku.trim()"
        @click="refresh"
      >
        刷新
      </el-button>
    </header>
    <p class="qc-source">
      按本地 SKU 查询领星质检图，同一 SKU 的不同店铺商品共享这组图片。
    </p>
    <EmptyState
      v-if="state.phase === 'missing'"
      title="暂无法查询质检图"
      description="当前商品尚未匹配本地 SKU。"
    />
    <p v-else-if="state.phase === 'loading'" role="status">
      正在读取领星质检图…
    </p>
    <EmptyState
      v-else-if="state.phase === 'error'"
      title="质检图列表读取失败"
      description="请重试读取，当前结果不能判断是否有质检图。"
      role="alert"
    >
      <el-button class="studio-ghost" @click="refresh">重试</el-button>
    </EmptyState>
    <template v-else>
      <p v-if="hiddenCount" class="qc-unavailable" role="status">
        领星记录 {{ state.total }} 张，其中
        {{ hiddenCount }} 张暂不可展示，当前可读取
        {{ state.images.length }} 张。
      </p>
      <EmptyState
        v-if="!state.images.length"
        title="暂无可展示的领星质检图"
        description="可稍后刷新，或在领星核对该本地 SKU 的质检资料。"
      />
      <div v-else ref="grid" class="qc-grid">
        <figure v-for="(image, index) in state.images" :key="image.id">
          <button
            type="button"
            class="qc-thumbnail"
            :data-qc-id="image.id"
            :disabled="!image.url"
            :aria-label="`查看 ${state.sku} 的第 ${index + 1} 张质检图`"
            @click="viewerId = image.id"
          >
            <img
              v-if="image.url"
              :src="image.url"
              :alt="`${state.sku} 质检图 ${index + 1}`"
              @error="loader.imageFailed(image.id, image.url)"
            />
            <span v-else>
              {{
                image.status === "error"
                  ? "图片加载失败"
                  : image.status === "loading"
                    ? "正在加载…"
                    : "等待加载"
              }}
            </span>
          </button>
          <figcaption>
            质检图 {{ index + 1 }}
            <el-button
              v-if="image.status === 'error'"
              class="studio-ghost"
              :aria-label="`重试第 ${index + 1} 张质检图`"
              @click="loader.enqueue(image.id)"
            >
              重试
            </el-button>
          </figcaption>
        </figure>
      </div>
    </template>
    <el-image-viewer
      v-if="viewerUrl"
      :url-list="[viewerUrl]"
      teleported
      hide-on-click-modal
      @close="viewerId = null"
    />
  </section>
</template>

<style scoped>
.lingxing-qc-images {
  min-width: 0;
  color: var(--ink-strong);
  font-size: var(--text-md);
  line-height: 1.6;
}
.qc-header,
figcaption {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
  justify-content: space-between;
}
.qc-header {
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
}
h3 {
  margin: 0;
  font-size: var(--text-md);
}
.qc-sku,
.qc-source {
  margin: 8px 0;
  overflow-wrap: anywhere;
}
.qc-unavailable {
  padding: 12px;
  color: var(--warning-ink, var(--ink-strong));
  background: var(
    --warning-bg,
    color-mix(in srgb, var(--warning) 12%, transparent)
  );
  border-radius: var(--radius-control, var(--radius-lg));
}
.qc-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(112px, 1fr));
  gap: 16px 8px;
  margin-top: 16px;
}
figure {
  min-width: 0;
  margin: 0;
}
.qc-thumbnail {
  display: grid;
  width: 100%;
  aspect-ratio: 1;
  padding: 0;
  overflow: hidden;
  appearance: none;
  place-items: center;
  font: inherit;
  color: var(--ink-strong);
  cursor: zoom-in;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-control, var(--radius-lg));
}
.qc-thumbnail:not(:disabled):hover,
.qc-thumbnail:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.qc-thumbnail:disabled {
  cursor: default;
}
.qc-thumbnail img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.qc-thumbnail span {
  padding: 8px;
}
figcaption {
  margin-top: 8px;
}
:deep(.pe-title),
:deep(.pe-desc),
:deep(.el-button) {
  font-size: var(--text-md);
  color: var(--ink-strong);
}
:deep(.portal-empty) {
  background: var(--surface-panel);
}
@media (width <= 480px) {
  .qc-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
</style>
