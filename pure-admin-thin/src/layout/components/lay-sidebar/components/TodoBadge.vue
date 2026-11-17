<script setup lang="ts">
import { onScopeDispose } from "vue";
import { getTodoPendingCount } from "@/api/todo";
import { emitter } from "@/utils/mitt";
import { useBadgeCount } from "./useBadgeCount";

defineProps<{ compact?: boolean }>();

const { count, refresh } = useBadgeCount(async () => {
  const result = await getTodoPendingCount();
  return result.count;
}, "todoChanged");
emitter.on("digitalWorkChanged", refresh);
onScopeDispose(() => emitter.off("digitalWorkChanged", refresh));
</script>

<template>
  <b
    v-if="count > 0"
    class="todo-count"
    :class="{ 'is-compact': compact }"
    :title="`我的未完成待办 ${count} 条`"
    :aria-label="`我的未完成待办 ${count} 条`"
    >{{ count > 99 ? "99+" : count }}</b
  >
</template>

<style scoped>
.todo-count {
  flex: none;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  margin-left: 8px;
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  line-height: 18px;
  color: var(--ink-0);
  text-align: center;
  pointer-events: none;
  background: var(--danger);
  border-radius: var(--radius-pill);
}

.todo-count.is-compact {
  align-self: flex-start;
  height: 16px;
  margin-top: -6px;
  margin-left: 2px;
  line-height: 16px;
}

:global(.el-menu-item.is-active .todo-count) {
  color: var(--brand-700);
  background: var(--ink-0);
}
</style>
