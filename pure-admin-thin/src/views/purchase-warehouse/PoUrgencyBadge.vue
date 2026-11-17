<script setup lang="ts">
import StatusBadge from "@/components/portal/StatusBadge.vue";
import type { UrgencyBadge } from "@/api/warehouse-urgency";
defineProps<{ flags?: UrgencyBadge[]; packageScope?: boolean }>();
</script>
<template>
  <div
    v-for="flag in flags || []"
    :key="flag.id"
    class="po-badge"
    :title="`${flag.order_sn} · ${flag.reason} · ${flag.marked_by_name}`"
  >
    <StatusBadge tone="warning">{{
      packageScope ? "PO 加急" : "采购加急"
    }}</StatusBadge>
    <span>{{ flag.whole_order ? "整单" : `SKU ${flag.skus.join("、")}` }}</span>
  </div>
</template>
<style scoped>
.po-badge {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  align-items: center;
  margin-top: 4px;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--warning-ink);
  overflow-wrap: anywhere;
}
</style>
