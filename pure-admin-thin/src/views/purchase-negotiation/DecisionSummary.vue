<script setup lang="ts">
import { computed } from "vue";
import type { AdviceItem } from "@/api/purchase-negotiation";
import { decisionSummary } from "./decisionSummary";
const props = defineProps<{ item: AdviceItem; basisOnly?: boolean }>();
const summary = computed(() => decisionSummary(props.item));
</script>

<template>
  <div v-if="basisOnly" class="decision-basis">
    <div>{{ summary.volume }}</div>
    <div>
      现价 <strong>{{ summary.latest }}</strong>
    </div>
    <div class="hint">{{ summary.history }}</div>
    <div v-if="summary.highPrice" class="price-focus">
      单价＞15元 · 重点关注
    </div>
  </div>
  <div v-else class="decision-summary">
    <p>{{ summary.reason }}</p>
    <p v-if="summary.opening && summary.target" class="decision-price">
      <span
        >起谈 <strong>{{ summary.opening }}</strong></span
      >
      <span
        >争取 <strong>{{ summary.target }}</strong> {{ summary.currency }}</span
      >
      <span class="hint">拟议价</span>
    </p>
    <p v-else class="hint">暂无明确拟议价，先核对同条件报价。</p>
    <p v-if="summary.issue" class="hint">{{ summary.issue }}</p>
  </div>
</template>

<style scoped>
.decision-summary,
.decision-basis {
  font-size: var(--text-reading);
  line-height: 1.55;
  font-variant-numeric: tabular-nums;
}
p {
  margin: 0 0 5px;
}
p:last-child {
  margin-bottom: 0;
}
.decision-price {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 16px;
}
.decision-price strong {
  color: var(--ink-strong);
}
.decision-basis > div + div {
  margin-top: 4px;
}
.price-focus {
  color: var(--el-color-warning-dark-2);
}
</style>
