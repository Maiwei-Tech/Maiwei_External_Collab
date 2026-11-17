<script setup lang="ts">
defineEmits<{ open: [] }>();
</script>
<template>
  <el-button
    type="primary"
    plain
    class="plan-history-action"
    @click="$emit('open')"
  >
    销量与采购计划 <span aria-hidden="true">→</span>
  </el-button>
</template>
<style scoped>
.plan-history-action.el-button {
  width: 100%;
  max-width: 100%;
  margin-inline: 0;
  height: auto;
  padding: 8px 10px;
  min-height: 36px;
  font-weight: 600;
  border-color: var(--brand-ink);
}
.plan-history-action :deep(span) {
  white-space: normal;
}
@media (max-width: 640px) {
  .plan-history-action.el-button {
    min-height: 44px;
  }
}
</style>
