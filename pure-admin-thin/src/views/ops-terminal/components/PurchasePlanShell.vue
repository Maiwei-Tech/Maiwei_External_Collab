<script setup lang="ts">
defineProps<{ embedded?: boolean; modelValue: boolean; title: string; busy: boolean }>();
const emit = defineEmits<{ "update:modelValue": [value: boolean]; closed: [] }>();
</script>

<template>
  <div v-if="embedded" v-show="modelValue" class="purchase-plan-shell">
    <div class="purchase-plan-shell-body"><slot /></div>
    <div class="purchase-plan-shell-footer"><slot name="footer" /></div>
  </div>
  <el-drawer v-else :model-value="modelValue" class="studio-drawer" append-to-body
    :title="title" size="min(1450px, calc(100vw - 24px))"
    :close-on-click-modal="!busy" :close-on-press-escape="!busy" :show-close="!busy"
    @update:model-value="emit('update:modelValue', $event)" @closed="emit('closed')">
    <slot />
    <template #footer><slot name="footer" /></template>
  </el-drawer>
</template>

<style scoped>
.purchase-plan-shell { display: flex; flex: 1; flex-direction: column; min-height: 0; min-width: 0; }
.purchase-plan-shell-body { flex: 1; min-height: 0; overflow: auto; }
.purchase-plan-shell-footer { flex-shrink: 0; padding-top: 12px; border-top: 1px solid var(--line); }
</style>
