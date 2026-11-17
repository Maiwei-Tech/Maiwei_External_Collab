<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { downloadDemandFile, type DemandAttachment } from "@/api/digital-work";
import { isVerifiedScreenshot } from "./deliveryEvidence";

const props = defineProps<{
  demandId: number;
  screenshots: DemandAttachment[];
}>();
const files = computed(() => props.screenshots.filter(isVerifiedScreenshot));
const container = ref<HTMLElement>();
const urls = ref<Record<number, string>>({});
const errors = ref<Record<number, boolean>>({});
const pending = new Set<number>();
const blobs = new Map<number, Blob>();
const viewerUrl = ref("");
let observer: IntersectionObserver | undefined;
let generation = 0;

function closeViewer() {
  if (viewerUrl.value) URL.revokeObjectURL(viewerUrl.value);
  viewerUrl.value = "";
}

function clear() {
  generation += 1;
  observer?.disconnect();
  closeViewer();
  Object.values(urls.value).forEach(url => URL.revokeObjectURL(url));
  urls.value = {};
  errors.value = {};
  pending.clear();
  blobs.clear();
}

async function load(file: DemandAttachment) {
  if (urls.value[file.id] || pending.has(file.id)) return;
  const activeGeneration = generation;
  const demandId = props.demandId;
  pending.add(file.id);
  delete errors.value[file.id];
  try {
    const response = await downloadDemandFile(demandId, file);
    if (activeGeneration !== generation) return;
    // 附件接口为强制下载；只使用后端逐张解码核验的 MIME 创建图片 Blob。
    const blob = new Blob([response], { type: file.content_type });
    blobs.set(file.id, blob);
    urls.value[file.id] = URL.createObjectURL(blob);
  } catch {
    if (activeGeneration === generation) errors.value[file.id] = true;
  } finally {
    if (activeGeneration === generation) pending.delete(file.id);
  }
}

async function show(file: DemandAttachment) {
  const activeGeneration = generation;
  await load(file);
  if (activeGeneration !== generation) return;
  const blob = blobs.get(file.id);
  if (!blob) return;
  closeViewer();
  viewerUrl.value = URL.createObjectURL(blob);
}

function imageError(file: DemandAttachment) {
  const url = urls.value[file.id];
  if (url) URL.revokeObjectURL(url);
  delete urls.value[file.id];
  blobs.delete(file.id);
  errors.value[file.id] = true;
}

watch(
  () =>
    JSON.stringify([
      props.demandId,
      props.screenshots.map(file => [
        file.id,
        file.content_type,
        file.width,
        file.height
      ])
    ]),
  async () => {
    clear();
    const activeGeneration = generation;
    await nextTick();
    if (activeGeneration !== generation) return;
    const elements =
      container.value?.querySelectorAll<HTMLElement>("[data-shot-id]");
    if (!elements?.length) return;
    if (typeof IntersectionObserver === "undefined") {
      files.value.forEach(file => void load(file));
      return;
    }
    observer = new IntersectionObserver(
      entries => {
        entries.forEach(entry => {
          if (!entry.isIntersecting) return;
          observer?.unobserve(entry.target);
          const id = Number((entry.target as HTMLElement).dataset.shotId);
          const file = files.value.find(item => item.id === id);
          if (file) void load(file);
        });
      },
      { rootMargin: "200px" }
    );
    elements.forEach(element => observer?.observe(element));
  },
  { immediate: true, flush: "post" }
);
onBeforeUnmount(clear);
</script>

<template>
  <div ref="container" class="delivery-shots">
    <div v-for="file in files" :key="file.id" class="delivery-shot">
      <button
        type="button"
        :data-shot-id="file.id"
        class="delivery-shot__image"
        :style="{
          aspectRatio: Math.min(1.5, Math.max(0.75, file.width! / file.height!))
        }"
        :aria-label="
          errors[file.id]
            ? `重新加载截图：${file.filename}`
            : `查看大图：${file.filename}`
        "
        @click="errors[file.id] ? load(file) : show(file)"
      >
        <img
          v-if="urls[file.id]"
          :src="urls[file.id]"
          :alt="file.filename"
          loading="lazy"
          @error="imageError(file)"
        />
        <span v-else>{{
          errors[file.id] ? "加载失败，点击重试" : "截图加载中…"
        }}</span>
      </button>
      <span class="delivery-shot__name" :title="file.filename">{{
        file.filename
      }}</span>
    </div>
    <el-image-viewer
      v-if="viewerUrl"
      :url-list="[viewerUrl]"
      teleported
      hide-on-click-modal
      @close="closeViewer"
    />
  </div>
</template>

<style scoped lang="scss">
.delivery-shots {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(112px, 1fr));
  gap: 12px;
}

.delivery-shot {
  min-width: 0;
}

.delivery-shot__image {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  overflow: hidden;
  font: inherit;
  color: var(--ink-muted);
  appearance: none;
  cursor: zoom-in;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-control);

  &:hover,
  &:focus-visible {
    border-color: var(--brand-600);
  }

  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }

  span {
    padding: 10px;
    font-size: var(--text-reading);
  }
}

.delivery-shot__name {
  display: block;
  margin-top: 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  white-space: nowrap;
}

@media (width <= 640px) {
  .delivery-shots {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 8px;
  }
}
</style>
