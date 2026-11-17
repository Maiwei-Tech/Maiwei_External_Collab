<script setup lang="ts">
import { computed, ref, watch } from "vue";
const props = defineProps<{
  sku: string;
  name?: string;
  imageUrl?: string | null;
}>();
const failed = ref(false),
  preview = ref(false);
const url = computed(() => {
  try {
    const value = new URL(props.imageUrl || "");
    return ["http:", "https:"].includes(value.protocol) &&
      !value.username &&
      !value.password
      ? value.href
      : "";
  } catch {
    return "";
  }
});
watch(url, () => {
  failed.value = false;
  preview.value = false;
});
</script>
<template>
  <div class="clearance-product-identity">
    <button
      v-if="url && !failed"
      type="button"
      class="clearance-product-photo"
      :aria-label="`放大 ${sku} 商品图片`"
      @click.stop="preview = true"
    >
      <el-image
        :src="url"
        fit="contain"
        loading="lazy"
        :alt="name || sku"
        referrerpolicy="no-referrer"
        @error="failed = true"
      />
      <span>放大</span>
    </button>
    <span v-else class="clearance-product-photo clearance-product-missing">{{
      failed ? "图失效" : "暂无图"
    }}</span>
    <div class="clearance-product-text">
      <strong>{{ sku }}</strong>
      <div>{{ name }}</div>
      <slot />
    </div>
  </div>
  <el-image-viewer
    v-if="preview && url && !failed"
    :url-list="[url]"
    teleported
    hide-on-click-modal
    @close="preview = false"
  />
</template>
<style scoped>
.clearance-product-identity {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
}
.clearance-product-photo {
  display: flex;
  flex: 0 0 48px;
  width: 48px;
  min-height: 48px;
  padding: 0;
  flex-direction: column;
  align-items: center;
  overflow: hidden;
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-control);
  background: var(--surface-panel);
  color: var(--ink-body);
  font-size: var(--text-reading);
}
button.clearance-product-photo {
  cursor: zoom-in;
}
.clearance-product-photo:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.clearance-product-photo .el-image {
  width: 46px;
  height: 46px;
}
.clearance-product-photo span {
  border-top: 1px solid var(--line);
  width: 100%;
  text-align: center;
}
.clearance-product-missing {
  justify-content: center;
  color: var(--ink-muted);
  background: var(--surface-sunken);
}
.clearance-product-text {
  min-width: 0;
  overflow-wrap: anywhere;
  line-height: 1.6;
}
</style>
