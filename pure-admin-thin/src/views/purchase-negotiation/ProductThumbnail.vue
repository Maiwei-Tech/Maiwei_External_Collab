<script setup lang="ts">
import { computed, ref, watch } from "vue";
const props = defineProps<{
  url?: string | null;
  sku: string;
  name?: string;
}>();
const failed = ref(false);
const preview = ref(false);
const source = computed(() => {
  if (!props.url || !/^https?:\/\//i.test(props.url)) return "";
  try {
    const url = new URL(props.url);
    return url.username || url.password ? "" : props.url;
  } catch {
    return "";
  }
});
watch(source, () => {
  failed.value = false;
  preview.value = false;
});
</script>

<template>
  <button
    v-if="source && !failed"
    type="button"
    class="product-thumbnail thumbnail-button"
    :aria-label="`放大 ${sku} 商品图片`"
    @click.stop="preview = true"
  >
    <el-image
      :key="source"
      class="thumbnail-image"
      :src="source"
      :alt="`${name || sku} 商品图，点击放大`"
      fit="contain"
      loading="lazy"
      referrerpolicy="no-referrer"
      @error="
        failed = true;
        preview = false;
      "
    >
      <template #placeholder
        ><span class="thumbnail-state">加载中</span></template
      >
    </el-image>
    <span class="thumbnail-action" aria-hidden="true">放大</span>
  </button>
  <span
    v-else
    class="product-thumbnail thumbnail-state"
    :aria-label="`${sku} ${failed ? '图片加载失败' : '暂无商品图'}`"
    >{{ failed ? "图失效" : "暂无图" }}</span
  >
  <el-image-viewer
    v-if="preview && source && !failed"
    :url-list="[source]"
    teleported
    hide-on-click-modal
    @close="preview = false"
  />
</template>

<style scoped>
.product-thumbnail {
  display: inline-flex;
  flex: 0 0 48px;
  width: 48px;
  height: 48px;
  overflow: hidden;
  vertical-align: top;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-control);
  background: var(--surface-panel);
}
.thumbnail-state {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  background: var(--surface-sunken);
}
.product-thumbnail.thumbnail-state {
  width: 48px;
  height: 48px;
}
.thumbnail-button {
  flex-direction: column;
  height: 70px;
  padding: 0;
  cursor: zoom-in;
}
.thumbnail-button:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.thumbnail-action {
  display: block;
  width: 100%;
  line-height: 20px;
  font-size: var(--text-reading);
  color: var(--ink-body);
  background: var(--surface-sunken);
  border-top: 1px solid var(--line-strong);
}
.thumbnail-image {
  flex: 0 0 48px;
  width: 100%;
  height: 48px;
}
</style>
