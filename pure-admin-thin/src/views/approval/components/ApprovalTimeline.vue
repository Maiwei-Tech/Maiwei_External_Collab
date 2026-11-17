<script setup lang="ts">
import type { ApprovalNodeRun, ApprovalTask } from "../types";

defineProps<{
  nodes: ApprovalNodeRun[];
  tasks: ApprovalTask[];
}>();
</script>

<template>
  <div class="approval-timeline">
    <div v-for="node in nodes" :key="node.id" class="timeline-row">
      <div class="dot" :class="node.status" />
      <div class="timeline-main">
        <div class="node-head">
          <strong>{{ node.name }}</strong>
          <el-tag size="small" effect="plain">{{ node.status }}</el-tag>
        </div>
        <div class="task-list">
          <span
            v-for="task in tasks.filter(item => item.nodeRunId === node.id)"
            :key="task.id"
            class="task-chip"
          >
            {{ task.assignee || `#${task.assigneeUid}` }} · {{ task.status }}
          </span>
        </div>
      </div>
      <div class="time">{{ node.completedAt || node.startedAt || "" }}</div>
    </div>
  </div>
</template>

<style scoped>
.approval-timeline {
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
}
.timeline-row {
  display: grid;
  grid-template-columns: 18px 1fr auto;
  gap: 10px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);
}
.timeline-row:last-child {
  border-bottom: 0;
}
.dot {
  width: 10px;
  height: 10px;
  margin-top: 5px;
  border-radius: 50%;
  background: var(--ink-muted);
}
.dot.done {
  background: var(--success);
}
.dot.running {
  background: var(--warning);
}
.node-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
}
.task-list {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.task-chip {
  font-size: 13px;
  color: var(--ink-muted);
}
.time {
  font-size: 12px;
  color: var(--ink-muted);
  white-space: nowrap;
}
</style>
