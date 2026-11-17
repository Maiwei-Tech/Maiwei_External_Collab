<script setup lang="ts">
import type {
  Candidate,
  SharedNegotiation
} from "@/api/purchase-collaboration";
import StatusBadge from "@/components/portal/StatusBadge.vue";

defineProps<{
  product: Candidate;
  statuses?: Record<string, string>;
  actorId?: number;
  canParticipate: boolean;
  readonly: boolean;
  ready: boolean;
  starting?: boolean;
  marking?: boolean;
}>();
defineEmits<{
  start: [];
  mark: [];
  task: [task: SharedNegotiation];
}>();
const warehouses: Record<string, string> = {
  jingpu: "精铺",
  puhuo: "铺货",
  australia: "澳洲铺货",
  shein: "希音"
};
</script>
<template>
  <div class="candidate-actions">
    <template v-if="product.negotiators?.length">
      <div
        v-for="active in product.negotiators"
        :key="active.id"
        class="negotiation-progress"
      >
        <StatusBadge
          class="progress-badge"
          :tone="active.assignee_id === actorId ? 'brand' : 'warning'"
          >{{ active.assignee_name }} ·
          {{ statuses?.[active.status] || "议价中" }}
        </StatusBadge>
        <span>{{ warehouses[active.group_key] || active.group_key }}</span>
      </div>
    </template>
    <span v-else-if="canParticipate && !ready" class="muted"
      >议价进度暂未确认</span
    >
    <StatusBadge
      v-else-if="product.attention_task"
      tone="warning"
      class="progress-badge"
      >我已关注 · 尚未发起</StatusBadge
    >
    <span v-else class="muted">尚未发起议价</span>
    <div class="action-buttons">
      <el-button
        v-if="canParticipate && !product.active_task?.assignee_id"
        class="studio-primary select-assign"
        :loading="starting"
        :disabled="readonly || !product.supplier_id || !ready"
        @click="$emit('start')"
        >发起议价</el-button
      >
      <el-button
        v-else-if="product.active_task?.can_view"
        class="studio-ghost negotiation-action"
        @click="$emit('task', product.active_task)"
        >{{
          product.active_task.assignee_id === actorId
            ? "继续我的议价"
            : "查看跟进"
        }}</el-button
      >
      <el-button
        v-else-if="product.active_task?.assignee_id"
        class="studio-ghost negotiation-action"
        disabled
        >同事跟进中</el-button
      >
      <el-button
        v-if="canParticipate && !product.attention_task"
        class="studio-ghost negotiation-action"
        :loading="marking"
        :disabled="readonly || !product.supplier_id || !ready"
        :aria-busy="!!marking"
        @click="$emit('mark')"
        >{{ marking ? "加入中…" : "加入待办" }}</el-button
      >
      <el-button
        v-else-if="product.attention_task"
        class="studio-ghost negotiation-action"
        @click="$emit('task', product.attention_task)"
        >已在待办 / 备注</el-button
      >
    </div>
  </div>
</template>
<style scoped>
.candidate-actions,
.action-buttons,
.negotiation-progress {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  font-size: var(--text-reading);
}
.action-buttons :deep(.el-button) {
  margin: 0;
}
.negotiation-progress {
  gap: 2px;
}
.progress-badge {
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
}
.muted,
.negotiation-progress span {
  color: var(--ink-muted);
}
.select-assign {
  min-height: 34px;
  padding: 6px 14px;
  font-weight: 600;
}
@media (max-width: 1023px) {
  .candidate-actions {
    margin-top: 8px;
  }
  .action-buttons {
    flex-direction: row;
    flex-wrap: wrap;
  }
}
</style>
