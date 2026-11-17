<script setup lang="ts">
import type { ShippingTraceCheck } from "../shipping-trace-precheck";
defineProps<{ state?: ShippingTraceCheck; disabled?: boolean }>();
defineEmits<{ open: [] }>();
</script>

<template>
  <div v-if="state" class="shipping-trace-status" role="status" aria-live="polite">
    <el-button v-if="state.phase === 'checking'" class="studio-ghost" loading disabled>检查采购签收资料</el-button>
    <span>{{ state.message }}</span>
    <el-button v-if="state.needsReview" class="studio-ghost" :disabled="disabled" @click="$emit('open')">核查采购物流</el-button>
  </div>
</template>

<style scoped>
.shipping-trace-status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5em;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
</style>
