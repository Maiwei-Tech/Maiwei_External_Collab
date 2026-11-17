<script setup lang="ts">
import type { FbaCatalogIssue } from "@/api/fba-inbound";
import ListRow from "@/components/portal/ListRow.vue";
import { useClipboard } from "@/composables/useClipboard";

defineProps<{ issues: FbaCatalogIssue[] }>();
const { copy } = useClipboard();
</script>

<template>
  <div class="catalog-issues">
    <ListRow v-for="issue in issues" :key="issue.msku" tone="warning">
      <template #title><span class="issue-name">{{ issue.name || "未提供商品名" }}</span></template>
      <template #meta>
        <span class="issue-identifiers">MSKU：{{ issue.msku }} · ASIN：{{ issue.asin || "未取得" }}</span>
      </template>
      <span class="issue-missing">缺失项：{{ issue.what }}</span>
      <template #trailing>
        <el-button class="studio-ghost" size="small" :aria-label="`复制 MSKU ${issue.msku}`" @click="copy(issue.msku, '已复制 MSKU')">
          复制 MSKU
        </el-button>
      </template>
    </ListRow>
  </div>
</template>

<style scoped>
.issue-name,
.issue-identifiers {
  white-space: normal;
  overflow-wrap: anywhere;
  font-size: var(--text-base);
}
.issue-missing {
  color: var(--warning-ink);
  font-size: var(--text-reading);
}
@media (max-width: 600px) {
  .catalog-issues :deep(.portal-row) { flex-wrap: wrap; }
  .catalog-issues :deep(.prow-main) { flex-basis: calc(100% - 32px); }
  .catalog-issues :deep(.prow-trail) { margin-left: auto; }
}
</style>
