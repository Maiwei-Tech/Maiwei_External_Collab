<script setup lang="ts">
import type { JobDetail } from "@/api/fba-automation";

defineProps<{ groups: NonNullable<JobDetail["catalogReport"]>["groups"] }>();
</script>

<template>
  <div class="catalog-groups">
    <div v-for="group in groups" :key="group.title">
      <strong>{{ group.title }}（{{ group.count }} 个）</strong>
      <ul v-if="group.items.length" class="catalog-items">
        <li v-for="item in group.items" :key="item.msku">
          MSKU <span class="identifier">{{ item.msku }}</span>
          <span v-if="item.asin" class="muted"> · ASIN {{ item.asin }}</span>
          <span v-if="item.what"> · 缺{{ item.what }}</span>
        </li>
      </ul>
      <p v-if="group.items.length < group.count" class="muted">
        原记录只保留了 {{ group.items.length }} 个商品的明细。
      </p>
      <p>{{ group.instruction }}</p>
    </div>
  </div>
</template>

<style scoped lang="scss">
.catalog-groups {
  display: grid;
  gap: 16px;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
  font-size: var(--text-reading);
}
.catalog-groups p,
.catalog-items {
  margin: 6px 0 0;
}
.catalog-items {
  padding-inline-start: 20px;
  overflow-wrap: anywhere;
}
.identifier {
  overflow-wrap: anywhere;
  font-family: var(--font-mono);
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
</style>
