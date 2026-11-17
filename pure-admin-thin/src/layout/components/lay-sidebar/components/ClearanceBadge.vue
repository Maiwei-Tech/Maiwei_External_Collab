<script setup lang="ts">
import { watch } from "vue";
import { useRoute } from "vue-router";
import {
  clearanceWorkspace,
  pendingClearance,
  myPlanTasks
} from "@/api/procurement-clearance";
import { useBadgeCount } from "./useBadgeCount";

const route = useRoute();
const { count, refresh } = useBadgeCount(async () => {
  const workspace = await clearanceWorkspace();
  const [purchases, plans] = await Promise.all([
    workspace.canManage ? pendingClearance(1) : Promise.resolve({ total: 0 }),
    myPlanTasks()
  ]);
  return (
    purchases.total +
    plans.items.filter(
      task => !["submitted", "finalized"].includes(task.status)
    ).length
  );
}, "clearanceChanged");
watch(
  () => route.fullPath,
  () => void refresh()
);
</script>

<template>
  <el-badge
    v-if="count > 0"
    class="clearance-badge"
    :value="count"
    :max="99"
    :title="`采购清仓待办 ${count} 条`"
    :aria-label="`采购清仓待办 ${count} 条`"
  />
</template>

<style scoped>
.clearance-badge {
  position: absolute;
  top: -8px;
  left: 12px;
  line-height: 1;
  pointer-events: none;
}
.clearance-badge :deep(.el-badge__content) {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  background: var(--danger);
}
</style>
