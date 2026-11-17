<script setup lang="ts">
import type { Demand, Meta } from "@/api/digital-work";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import QuickAssign from "./QuickAssign.vue";
import MeetingLink from "./MeetingLink.vue";
import { priorities, formatTime, today } from "./constants";

withDefaults(
  defineProps<{ demands: Demand[]; meta: Meta; assignment?: boolean }>(),
  { assignment: false }
);
const archived = (row: Demand) => ["done", "cancelled"].includes(row.status);
const emit = defineEmits<{ open: [id: number]; changed: [] }>();
</script>

<template>
  <div
    class="inbox-list"
    :aria-label="assignment ? '需求分配列表' : '我的流程待办列表'"
  >
    <div class="list-head" aria-hidden="true">
      <span>需求 / 对接人员</span><span>当前节点 / 下一步</span>
      <span>时间安排</span><span>操作</span>
    </div>
    <article v-for="row in demands" :key="row.id" class="task-row">
      <div class="task-main">
        <div class="task-meta">
          <span class="task-id">DW-{{ row.id }}</span>
          <span :class="['priority', row.priority]"
            >{{ priorities[row.priority] }}优先级</span
          >
        </div>
        <button class="task-title" @click="emit('open', row.id)">
          {{ row.title }}
        </button>
        <div class="people">
          <span
            ><span class="field-label">需求人</span
            >{{ row.requester_name }}</span
          >
          <span
            ><span class="field-label">开发人</span>{{ row.owner_name
            }}{{
              row.development_mode === "multiple" ? "（主负责人）" : ""
            }}</span
          >
          <span v-if="row.development_mode === 'multiple'"
            >多人开发 · {{ row.developers?.length }} 人</span
          >
        </div>
        <div class="updated">更新于 {{ formatTime(row.updated_at) }}</div>
      </div>
      <div class="task-stage">
        <StatusBadge
          :tone="
            row.status === 'done'
              ? 'success'
              : ['acceptance', 'returned'].includes(row.status)
                ? 'warning'
                : 'neutral'
          "
          >{{
            row.status === "done"
              ? "已完成 · 已归档"
              : row.status === "cancelled"
                ? "已取消 · 已归档"
                : row.personal_task_stage || row.task_stage
          }}</StatusBadge
        >
        <p v-if="archived(row)" class="field-label">下一步：—</p>
        <p v-else>
          <strong v-if="assignment">{{ row.current_handler_name }}<br /></strong
          >{{ row.personal_task_action || row.task_action }}
        </p>
        <div v-if="row.status !== 'cancelled'" class="progress-line">
          <progress
            :value="row.progress"
            max="100"
            :aria-label="`${row.title}开发进度`"
          />
          <span>{{ row.progress }}%</span>
        </div>
      </div>
      <div class="times">
        <div
          :class="{
            overdue: !archived(row) && row.due_date && row.due_date < today()
          }"
        >
          <span class="field-label">计划完成</span>
          <span>{{ row.due_date || (archived(row) ? "—" : "未排期") }}</span>
        </div>
        <div>
          <span class="field-label">提交时间</span
          ><time>{{ formatTime(row.created_at) }}</time>
        </div>
      </div>
      <div class="actions">
        <el-button
          class="handle-button studio-ghost"
          @click="emit('open', row.id)"
          >{{
            archived(row) ? "查看记录" : assignment ? "查看 / 处理" : "处理任务"
          }}
          <IconifyIconOffline icon="ep/arrow-right" aria-hidden="true"
        /></el-button>
        <div v-if="!archived(row)" class="secondary-actions">
          <QuickAssign
            v-if="row.can_assign"
            :demand="row"
            :meta="meta"
            @changed="emit('changed')"
          />
          <MeetingLink
            :demand="row"
            :user-id="meta.user_id"
            :manager="meta.workspace_role === 'manager'"
          />
        </div>
      </div>
    </article>
  </div>
</template>

<style scoped lang="scss">
.inbox-list {
  container-type: inline-size;
  font: var(--text-base) var(--font-sans);
  color: var(--ink-body);
}
.list-head,
.task-row {
  display: grid;
  grid-template-columns:
    minmax(250px, 1.6fr) minmax(170px, 1fr)
    minmax(160px, 0.8fr) 140px;
  gap: 20px;
  padding: 20px;
  align-items: center;
}
.list-head {
  background: var(--surface-sunken);
  color: var(--ink-muted);
  border-block: 1px solid var(--line);
  padding-block: 10px;
  font-size: var(--text-reading);
}
.task-row {
  min-height: 144px;
  & + & {
    border-top: 1px solid var(--line);
  }
}
.task-row:hover {
  background: color-mix(in srgb, var(--ink-muted) 3%, var(--surface-panel));
}
.task-row > div {
  min-width: 0;
}
.task-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  color: var(--ink-muted);
}
.task-id {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
}
.priority {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  white-space: nowrap;
}
.priority.high {
  color: var(--warning-ink);
}
.priority.urgent {
  color: var(--danger-ink);
  font-weight: 600;
}
.task-title {
  display: block;
  text-align: left;
  font: inherit;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--ink-strong);
  background: none;
  border: 0;
  padding: 4px 0 8px;
  cursor: pointer;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.task-title:hover {
  color: var(--brand-600);
}
.task-title:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.updated {
  margin-top: 6px;
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.times {
  display: grid;
  gap: 8px;
}
.times > div {
  display: grid;
  gap: 2px;
}
.people {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  font-size: var(--text-reading);
  line-height: 1.6;
  .field-label {
    margin-right: 6px;
  }
}
.field-label {
  color: var(--ink-muted);
}
.times time {
  white-space: nowrap;
}
.task-stage p {
  margin: 8px 0;
  line-height: 1.6;
  font-size: var(--text-reading);
}
.progress-line {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--ink-muted);
}
progress {
  appearance: none;
  border: 0;
  height: 4px;
  width: 90px;
  border-radius: var(--radius-pill);
  overflow: hidden;
  background: var(--line);
}
progress::-webkit-progress-bar {
  background: var(--line);
}
progress::-webkit-progress-value {
  background: var(--ink-muted);
}
progress::-moz-progress-bar {
  background: var(--ink-muted);
}
.overdue {
  color: var(--danger-ink);
}
.actions {
  display: grid;
  gap: 8px;
  justify-items: start;
}
.handle-button {
  color: var(--ink-body);
  min-width: 116px;
}
.handle-button :deep(svg) {
  margin-left: 8px;
}
.secondary-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
}
.secondary-actions :deep(.el-button) {
  margin-left: 0;
  color: var(--ink-muted);
  font-size: var(--text-base);
}
@container (max-width: 840px) {
  .list-head {
    display: none;
  }
  .task-row {
    grid-template-columns: minmax(220px, 1.4fr) minmax(160px, 1fr) 140px;
    gap: 12px 20px;
  }
  .task-main {
    grid-column: 1;
    grid-row: 1 / 3;
  }
  .task-stage {
    grid-column: 2;
    grid-row: 1;
  }
  .times {
    grid-column: 2;
    grid-row: 2;
  }
  .actions {
    grid-column: 3;
    grid-row: 1 / 3;
  }
}
@container (max-width: 620px) {
  .task-row {
    display: flex;
    flex-direction: column;
    align-items: stretch;
    gap: 16px;
    padding: 20px 16px;
  }
  .times {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 12px 20px;
  }
}
</style>
