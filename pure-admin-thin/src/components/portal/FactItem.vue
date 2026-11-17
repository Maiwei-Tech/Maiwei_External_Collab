<script setup lang="ts">
/** 事实列表的一项,放在 <FactList> 里。label 左列,默认插槽右列。 */
defineOptions({ name: "FactItem" });

defineProps<{ label: string }>();
</script>

<template>
  <dt class="pf-label">{{ label }}</dt>
  <dd class="pf-value"><slot /></dd>
</template>

<style scoped lang="scss">
.pf-label {
  padding-top: 1px;
  font-size: var(--text-sm);
  color: var(--ink-muted);
  white-space: nowrap;
}

.pf-value {
  min-width: 0;
  margin: 0;
  font-size: var(--text-reading);
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}
</style>
