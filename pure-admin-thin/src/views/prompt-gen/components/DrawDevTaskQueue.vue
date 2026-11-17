<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { DrawDevFullJobSummary } from "@/api/prompt-gen";
import {
  conciseDrawDevProgressMessage,
  describeDrawDevJob,
  drawDevProgressPercent
} from "../drawdev-job-state";

defineOptions({ name: "DrawDevTaskQueue" });

const props = defineProps<{
  recentJobs: DrawDevFullJobSummary[];
  allJobs: DrawDevFullJobSummary[];
  selectedJobId: number | null;
  loading: boolean;
  drawerLoading: boolean;
  drawerOpen: boolean;
  total: number;
  activeCount: number;
  page: number;
  pageSize: number;
}>();

const emit = defineEmits<{
  create: [];
  select: [job: DrawDevFullJobSummary];
  cancel: [job: DrawDevFullJobSummary];
  dismiss: [job: DrawDevFullJobSummary];
  retry: [job: DrawDevFullJobSummary];
  "open-all": [];
  "update:drawerOpen": [value: boolean];
  "page-change": [page: number];
}>();

const hasActive = computed(() =>
  props.recentJobs.some(
    job => job.status === "queued" || job.status === "running"
  )
);
const recentCollapsed = ref(!hasActive.value);

watch(hasActive, active => {
  recentCollapsed.value = !active;
});

function toggleRecent() {
  if (hasActive.value) {
    recentCollapsed.value = false;
    return;
  }
  recentCollapsed.value = !recentCollapsed.value;
}

const isFailedOrCancelled = (job: DrawDevFullJobSummary) =>
  job.status === "failed" || job.status === "cancelled";
const isTerminal = (job: DrawDevFullJobSummary) =>
  job.status === "succeeded" || isFailedOrCancelled(job);

function statusLabel(job: DrawDevFullJobSummary): string {
  if (job.status === "queued") return "排队中";
  if (job.status === "running") return "执行中";
  if (job.status === "succeeded") {
    return job.outcome === "partial" ? "部分成功" : "已完成";
  }
  if (job.status === "failed") return "失败";
  return "已取消";
}

const progressPercent = (job: DrawDevFullJobSummary) =>
  drawDevProgressPercent(job);
</script>

<template>
  <section class="task-queue" aria-label="套图直出任务">
    <header class="task-queue__head">
      <button
        class="task-queue__toggle"
        type="button"
        :aria-expanded="!recentCollapsed"
        aria-controls="drawdev-recent-tasks"
        @click="toggleRecent"
      >
        <span class="task-queue__title">我的任务</span>
        <span class="task-queue__summary">
          {{ hasActive ? `${activeCount} 个进行中` : "最近任务" }}
        </span>
        <span class="task-queue__chevron" aria-hidden="true">
          {{ recentCollapsed ? "▸" : "▾" }}
        </span>
      </button>
      <div class="task-queue__head-actions">
        <button
          class="task-action task-queue__create"
          type="button"
          @click="emit('create')"
        >
          ＋ 新建任务
        </button>
        <button class="task-action" type="button" @click="emit('open-all')">
          查看全部任务
        </button>
      </div>
    </header>

    <div
      v-show="!recentCollapsed"
      id="drawdev-recent-tasks"
      v-loading="loading"
      class="task-list"
    >
      <div
        v-for="job in recentJobs"
        :key="job.id"
        class="task-row"
        :class="{ 'is-selected': selectedJobId === job.id }"
      >
        <button
          class="task-row__select"
          type="button"
          :aria-pressed="selectedJobId === job.id"
          @click="emit('select', job)"
        >
          <strong>{{ job.display_name || `任务 #${job.id}` }}</strong>
          <span>{{ describeDrawDevJob(job) }}</span>
          <span
            v-if="job.status === 'running' && job.progress"
            class="task-row__meter"
            role="progressbar"
            :aria-label="
              job.progress?.message
                ? conciseDrawDevProgressMessage(job.progress.message)
                : '任务进度'
            "
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuenow="progressPercent(job) ?? undefined"
          >
            <i
              :class="{ 'is-indeterminate': progressPercent(job) === null }"
              :style="
                progressPercent(job) === null
                  ? undefined
                  : { width: `${progressPercent(job)}%` }
              "
            />
          </span>
        </button>
        <span
          class="task-status"
          :data-status="job.status"
          :data-outcome="job.outcome"
        >
          {{ statusLabel(job) }}
        </span>
        <div v-if="job.status !== 'running'" class="task-row__actions">
          <button
            v-if="job.status === 'queued'"
            class="task-action is-danger"
            type="button"
            @click="emit('cancel', job)"
          >
            取消任务
          </button>
          <button
            v-else-if="job.status === 'succeeded'"
            class="task-action"
            type="button"
            @click="emit('select', job)"
          >
            查看结果
          </button>
          <button
            v-else-if="isFailedOrCancelled(job)"
            class="task-action"
            type="button"
            @click="emit('retry', job)"
          >
            使用这些资料重新发起
          </button>
          <button
            v-if="isTerminal(job)"
            class="task-action"
            type="button"
            @click="emit('dismiss', job)"
          >
            从列表移除
          </button>
        </div>
      </div>
      <p v-if="!recentJobs.length" class="task-queue__empty">
        还没有套图直出任务
      </p>
    </div>
  </section>

  <el-drawer
    :model-value="drawerOpen"
    title="全部套图直出任务"
    size="min(760px, 92vw)"
    @update:model-value="emit('update:drawerOpen', $event)"
  >
    <div v-loading="drawerLoading" class="task-list task-list--drawer">
      <div
        v-for="job in allJobs"
        :key="job.id"
        class="task-row"
        :class="{ 'is-selected': selectedJobId === job.id }"
      >
        <button
          class="task-row__select"
          type="button"
          :aria-pressed="selectedJobId === job.id"
          @click="emit('select', job)"
        >
          <strong>{{ job.display_name || `任务 #${job.id}` }}</strong>
          <span>{{ describeDrawDevJob(job) }}</span>
          <span
            v-if="job.status === 'running' && job.progress"
            class="task-row__meter"
            role="progressbar"
            :aria-label="
              job.progress?.message
                ? conciseDrawDevProgressMessage(job.progress.message)
                : '任务进度'
            "
            aria-valuemin="0"
            aria-valuemax="100"
            :aria-valuenow="progressPercent(job) ?? undefined"
          >
            <i
              :class="{ 'is-indeterminate': progressPercent(job) === null }"
              :style="
                progressPercent(job) === null
                  ? undefined
                  : { width: `${progressPercent(job)}%` }
              "
            />
          </span>
        </button>
        <span
          class="task-status"
          :data-status="job.status"
          :data-outcome="job.outcome"
        >
          {{ statusLabel(job) }}
        </span>
        <div v-if="job.status !== 'running'" class="task-row__actions">
          <button
            v-if="job.status === 'queued'"
            class="task-action is-danger"
            type="button"
            @click="emit('cancel', job)"
          >
            取消任务
          </button>
          <button
            v-else-if="job.status === 'succeeded'"
            class="task-action"
            type="button"
            @click="emit('select', job)"
          >
            查看结果
          </button>
          <button
            v-else-if="isFailedOrCancelled(job)"
            class="task-action"
            type="button"
            @click="emit('retry', job)"
          >
            使用这些资料重新发起
          </button>
          <button
            v-if="isTerminal(job)"
            class="task-action"
            type="button"
            @click="emit('dismiss', job)"
          >
            从列表移除
          </button>
        </div>
      </div>
      <p v-if="!allJobs.length && !drawerLoading" class="task-queue__empty">
        还没有套图直出任务
      </p>
    </div>
    <el-pagination
      class="task-pagination"
      background
      layout="prev, pager, next"
      :current-page="page"
      :page-size="pageSize"
      :total="total"
      :disabled="drawerLoading"
      @current-change="emit('page-change', $event)"
    />
  </el-drawer>
</template>

<style scoped lang="scss">
.task-queue {
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  background: var(--surface-panel);
}

.task-queue__head {
  min-height: 48px;
  padding: 0 14px;
  display: flex;
  align-items: center;
  gap: 12px;
}

.task-queue__toggle {
  min-width: 0;
  min-height: 40px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--ink-strong);
  background: transparent;
  border: 0;
  font-family: var(--font-sans);
  font-size: 14px;
  text-align: left;
  cursor: pointer;
}

.task-queue__title {
  font-weight: 650;
}

.task-queue__summary {
  color: var(--ink-muted);
}

.task-queue__chevron {
  color: var(--ink-muted);
}

.task-queue__head-actions {
  margin-left: auto;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-shrink: 0;
  flex-wrap: wrap;
}

.task-queue__create {
  color: var(--ink-0);
  background: var(--brand-600);
  border-color: var(--brand-600);
}

.task-queue__create:hover {
  color: var(--ink-0);
  background: color-mix(in srgb, var(--brand-600) 88%, var(--ink-strong));
}

.task-list {
  max-height: min(420px, 45vh);
  overflow-y: auto;
  overscroll-behavior: contain;
  border-top: 1px solid var(--line);
}

.task-row {
  min-height: 64px;
  padding: 10px 14px;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 12px;
  border-bottom: 1px solid var(--line);
  font-size: 14px;
  transition:
    background 0.15s,
    box-shadow 0.15s;
}

.task-row:last-child {
  border-bottom: 0;
}

.task-row:hover,
.task-row.is-selected {
  background: color-mix(in srgb, var(--brand-600) 6%, var(--surface-panel));
}

.task-row.is-selected {
  box-shadow: inset 3px 0 0 var(--brand-600);
}

.task-row__select {
  min-width: 0;
  min-height: 44px;
  padding: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  color: inherit;
  background: transparent;
  border: 0;
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 14px;
  line-height: 1.45;
  text-align: left;
  cursor: pointer;
}

.task-row__select strong {
  overflow: hidden;
  color: var(--ink-strong);
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.task-row__select span {
  color: var(--ink-muted);
}

.task-row__meter {
  width: min(360px, 100%);
  height: 4px;
  margin-top: 2px;
  overflow: hidden;
  background: color-mix(in srgb, var(--brand-600) 12%, var(--surface-base));
  border-radius: 999px;
}

.task-row__meter i {
  display: block;
  height: 100%;
  background: var(--brand-600);
  border-radius: inherit;
  transition: width 0.35s ease;
}

.task-row__meter i.is-indeterminate {
  width: 38%;
  animation: task-row-meter-live 1.35s ease-in-out infinite;
}

@keyframes task-row-meter-live {
  from {
    transform: translateX(-110%);
  }
  to {
    transform: translateX(290%);
  }
}

.task-row__select:focus-visible,
.task-queue__toggle:focus-visible,
.task-action:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}

.task-status {
  min-width: 76px;
  padding: 5px 8px;
  color: var(--ink-muted);
  background: var(--surface-base);
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 14px;
  font-weight: 650;
  text-align: center;
}

.task-status[data-status="running"] {
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 10%, var(--surface-panel));
}

.task-status[data-status="succeeded"] {
  color: var(--success);
  background: color-mix(in srgb, var(--success) 10%, var(--surface-panel));
}

.task-status[data-status="succeeded"][data-outcome="partial"] {
  color: var(--warning);
  background: color-mix(in srgb, var(--warning) 10%, var(--surface-panel));
}

.task-status[data-status="failed"],
.task-status[data-status="cancelled"] {
  color: var(--danger);
  background: color-mix(in srgb, var(--danger) 9%, var(--surface-panel));
}

.task-row__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}

.task-action {
  min-height: 32px;
  padding: 6px 10px;
  color: var(--brand-600);
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  font-size: 14px;
  cursor: pointer;
}

.task-action:hover {
  border-color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 7%, transparent);
}

.task-action.is-danger {
  color: var(--danger);
}

.task-action.is-danger:hover {
  border-color: var(--danger);
  background: color-mix(in srgb, var(--danger) 7%, transparent);
}

.task-queue__empty {
  margin: 0;
  padding: 20px 14px;
  color: var(--ink-muted);
  font-size: 14px;
  line-height: 1.5;
  text-align: center;
}

.task-list--drawer {
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
}

.task-pagination {
  margin-top: 16px;
  justify-content: flex-end;
}

@media (max-width: 720px) {
  .task-queue__head {
    align-items: flex-start;
    padding-block: 8px;
    flex-wrap: wrap;
  }

  .task-queue__toggle {
    flex-wrap: wrap;
  }

  .task-queue__head-actions {
    width: 100%;
    margin-left: 0;
    justify-content: flex-start;
  }

  .task-row {
    grid-template-columns: minmax(0, 1fr) auto;
  }

  .task-row__actions {
    grid-column: 1 / -1;
    justify-content: flex-start;
  }
}
</style>
