<script setup lang="ts">
import type { ImageSearchResult } from "@/api/image-search";
import { formatCost, formatScore } from "../logic";

defineOptions({ name: "ImageSearchPreviewDialog" });

defineProps<{
  modelValue: boolean;
  imageUrl: string;
  result: ImageSearchResult | null;
  showDetails: boolean;
}>();

const emit = defineEmits<{ "update:modelValue": [value: boolean] }>();
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    class="image-preview-dialog"
    width="min(920px, calc(100vw - 32px))"
    append-to-body
    destroy-on-close
    align-center
    aria-label="商品大图预览"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div
      v-if="result"
      class="preview-layout"
      :class="{ 'is-image-only': !showDetails }"
    >
      <div class="preview-canvas">
        <img
          :src="imageUrl"
          :alt="
            (showDetails && (result.product_name || result.sku_code)) ||
            '商品大图'
          "
        />
      </div>
      <div class="preview-info">
        <span class="preview-score"
          >相似度 {{ formatScore(result.score) }}</span
        >
        <h3 v-if="showDetails">{{ result.sku_code || "未识别 SKU" }}</h3>
        <p v-if="showDetails && result.product_name">
          {{ result.product_name }}
        </p>
        <dl v-if="showDetails">
          <div v-if="result.supplier_name">
            <dt>供应商</dt>
            <dd>{{ result.supplier_name }}</dd>
          </div>
          <div v-if="formatCost(result.purchase_cost ?? 0)">
            <dt>采购成本</dt>
            <dd>{{ formatCost(result.purchase_cost ?? 0) }}</dd>
          </div>
          <div>
            <dt>同款图片</dt>
            <dd>{{ result.similar_items?.length ?? 0 }} 张</dd>
          </div>
        </dl>
      </div>
    </div>
  </el-dialog>
</template>

<style lang="scss">
.image-preview-dialog {
  .el-dialog__header {
    padding: 16px 20px 0;
  }

  .el-dialog__body {
    padding: 14px 20px 22px;
  }
}

.preview-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 250px;
  gap: 24px;
  align-items: center;
}

.preview-layout.is-image-only {
  grid-template-columns: minmax(0, 1fr);
}

.preview-canvas {
  display: grid;
  min-height: min(66vh, 620px);
  padding: 24px;
  place-items: center;
  background: var(--surface-sunken);
  border-radius: var(--radius-md);
}

.preview-canvas img {
  width: 100%;
  max-height: min(60vh, 560px);
  object-fit: contain;
}

.preview-info {
  min-width: 0;
}

.preview-score {
  font-family: var(--font-mono);
  font-size: var(--text-reading);
  color: var(--brand-600);
}

.preview-info h3 {
  margin: 10px 0 6px;
  font-family: var(--font-mono);
  font-size: 20px;
  color: var(--ink-strong);
}

.preview-info p {
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--ink-body);
}

.preview-info dl {
  margin: 22px 0 0;
}

.preview-info dl div {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr);
  gap: 8px;
  padding: 9px 0;
  font-size: 13.5px;
  border-top: 1px solid var(--line);
}

.preview-info dt {
  color: var(--ink-muted);
}

.preview-info dd {
  margin: 0;
  color: var(--ink-strong);
}

@media (max-width: 720px) {
  .preview-layout {
    grid-template-columns: 1fr;
  }

  .preview-canvas {
    min-height: 42vh;
  }
}
</style>
