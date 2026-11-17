<script setup lang="ts">
import ProductThumbnail from "./ProductThumbnail.vue";
import { useClipboard } from "@/composables/useClipboard";
import { ref } from "vue";
import { ElMessage } from "element-plus";
const { copy } = useClipboard();
const copying = ref(false);
async function copySku(sku: string) {
  if (!sku || copying.value) return;
  copying.value = true;
  const message = `采购SKU ${sku} 已复制`;
  try {
    if (window.isSecureContext && navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(sku);
        ElMessage.success(message);
        return;
      } catch {
        // LAN HTTP and browsers denying async clipboard use the portal fallback.
      }
    }
    copy(sku, message, "复制失败，请选中SKU手动复制");
  } finally {
    copying.value = false;
  }
}
withDefaults(
  defineProps<{
    product: {
      sku: string;
      image_url?: string | null;
      product_name?: string;
      name?: string;
    };
    link?: boolean;
    compact?: boolean;
    copyable?: boolean;
  }>(),
  { link: false, compact: true, copyable: true }
);
defineEmits<{ open: [] }>();
</script>
<template>
  <div class="purchase-product-identity">
    <ProductThumbnail
      :url="product.image_url"
      :sku="product.sku"
      :name="product.product_name || product.name"
    />
    <div class="identity-text">
      <el-button
        v-if="link"
        class="studio-ghost negotiation-action sku-detail-button"
        :disabled="!product.sku"
        @click.stop="$emit('open')"
        >{{ product.sku || "缺少SKU" }}</el-button
      >
      <strong v-else>{{ product.sku || "缺少SKU" }}</strong>
      <el-button
        v-if="copyable"
        class="studio-ghost copy-sku"
        :disabled="!product.sku"
        :loading="copying"
        :aria-label="`复制采购SKU ${product.sku}`"
        @click.stop="copySku(product.sku)"
        >复制SKU</el-button
      >
      <div
        v-if="product.product_name || product.name"
        class="identity-name"
        :class="{ compact }"
        :title="product.product_name || product.name"
      >
        {{ product.product_name || product.name }}
      </div>
    </div>
  </div>
</template>
<style scoped>
.purchase-product-identity {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr);
  gap: 8px;
  align-items: start;
  min-width: 0;
}
.sku-detail-button {
  max-width: 100%;
  min-height: 28px;
  padding: 3px 8px;
  margin-bottom: 3px;
  white-space: normal;
  overflow-wrap: anywhere;
  text-align: left;
}
.identity-text {
  min-width: 0;
}
.copy-sku {
  margin: 0 0 3px 6px;
  min-height: 28px;
  padding: 3px 7px;
}
.identity-name {
  font-size: var(--text-reading);
  line-height: 1.5;
  overflow-wrap: anywhere;
}
.identity-name.compact {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
