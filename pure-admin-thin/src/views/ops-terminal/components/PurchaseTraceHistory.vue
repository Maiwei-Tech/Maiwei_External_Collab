<script setup lang="ts">
import type { TraceResult } from "@/api/purchase-actions";
defineProps<{ trace?: TraceResult | null }>();
</script>

<template>
  <div v-if="trace" class="trace-history">
    <p>商品签收数量：未提供</p>
    <details v-if="trace.history?.length">
      <summary>历史轨迹（{{ trace.history.length }} 条）</summary>
      <ol>
        <li v-for="(event, index) in trace.history" :key="index">
          <time>{{
            event.time
              ? event.time.replace("T", " ").slice(0, 19)
              : "时间未提供"
          }}</time>
          <div>{{ event.description }}</div>
        </li>
      </ol>
    </details>
    <p v-else-if="trace.status !== 'unavailable'">
      此结果未包含历史轨迹，可重新查询。
    </p>
  </div>
</template>

<style scoped>
.trace-history {
  font-size: var(--text-base);
  color: var(--ink-body);
  line-height: 1.65;
  overflow-wrap: anywhere;
}
p {
  margin: 8px 0;
}
summary {
  cursor: pointer;
  color: var(--brand-ink);
}
ol {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  max-height: 360px;
  overflow-y: auto;
}
li {
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
  white-space: pre-wrap;
}
time {
  color: var(--ink-muted);
}
</style>
