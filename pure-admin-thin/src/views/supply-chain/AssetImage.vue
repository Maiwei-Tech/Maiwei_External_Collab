<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { Picture, Refresh } from "@element-plus/icons-vue";
import { getAsset, getReferenceReviewAsset } from "@/api/supply-chain";
import { useProtectedBlob } from "./useProtectedBlob";
import { safeExternalUrl } from "./logic";
import { localProductImage } from "@/utils/imageDisplay";
import { prefetchPublicImages } from "@/utils/publicImageCache";
const props = defineProps<{
  assetId?: number | null;
  reviewId?: number;
  fallbackSrc?: string;
  alt: string;
}>();
const { url, loading, error, load, clear } = useProtectedBlob();
const failed = ref(false);
const fallbackReady = ref(false);
let fallbackController: AbortController | undefined;
function imageSource() {
  return props.assetId ? url.value : safeExternalUrl(props.fallbackSrc);
}
const source = computed(() =>
  !props.assetId && !fallbackReady.value ? "" : imageSource()
);
function reload() {
  failed.value = false;
  if (props.assetId)
    void load(
      signal =>
        props.reviewId
          ? getReferenceReviewAsset(props.reviewId, props.assetId, signal)
          : getAsset(props.assetId, signal),
      "image"
    );
  else clear();
}
watch(() => [props.assetId, props.reviewId], reload, { immediate: true });
watch(
  () => [props.assetId, props.fallbackSrc],
  async () => {
    failed.value = false;
    fallbackReady.value = false;
    fallbackController?.abort();
    if (props.assetId) return;
    const controller = new AbortController();
    fallbackController = controller;
    await prefetchPublicImages(
      [safeExternalUrl(props.fallbackSrc)],
      controller.signal
    );
    if (
      !controller.signal.aborted &&
      fallbackController === controller &&
      !props.assetId
    )
      fallbackReady.value = true;
  },
  { immediate: true }
);
onBeforeUnmount(() => fallbackController?.abort());
</script>

<template>
  <div v-loading="loading" class="sc-image" :aria-label="alt">
    <el-image
      v-if="source && !failed"
      :src="assetId ? source : localProductImage(source, true)"
      :alt="alt"
      fit="contain"
      :preview-src-list="[assetId ? source : localProductImage(source)]"
      preview-teleported
      referrerpolicy="no-referrer"
      @error="failed = true"
    />
    <el-tooltip v-else-if="error || failed" :content="error || '图片加载失败'">
      <el-button
        :icon="Refresh"
        text
        aria-label="重新加载图片"
        @click.stop="reload"
      />
    </el-tooltip>
    <el-icon v-else :aria-label="loading ? '加载中' : '暂无图片'"
      ><Picture
    /></el-icon>
  </div>
</template>

<style scoped>
.sc-image {
  display: grid;
  place-items: center;
  width: 56px;
  height: 56px;
  flex-shrink: 0;
  overflow: hidden;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  color: var(--ink-muted);
}
.el-image {
  width: 100%;
  height: 100%;
}
</style>
