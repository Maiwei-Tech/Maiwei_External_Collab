<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  createTodo,
  completeTodo,
  uncompleteTodo,
  type Todo,
  type TodoList
} from "@/api/todo";
import EmptyState from "@/components/portal/EmptyState.vue";
import type { View } from "../types";
import { getTodoPresentation } from "../presentation";
import { getWorkflowDestination } from "../workflow";
import DuePickerPanel from "./DuePickerPanel.vue";

defineOptions({ name: "TaskList" });
const props = defineProps<{
  view: View;
  todos: Todo[];
  lists: TodoList[];
  now: number;
  composerOpen: boolean;
  loading?: boolean;
  loadError?: boolean;
  hasFilters?: boolean;
}>();
const emit = defineEmits<{
  "open-detail": [todo: Todo];
  refresh: [];
  "composer-close": [];
  retry: [];
}>();
const router = useRouter();
const day = 24 * 3600 * 1000;
const todayStart = computed(() => {
  const date = new Date(props.now);
  return new Date(
    date.getFullYear(),
    date.getMonth(),
    date.getDate()
  ).getTime();
});

interface Group {
  key: string;
  label: string;
  todos: Todo[];
  tone?: "danger";
}
function sortByListThenDue(a: Todo, b: Todo): number {
  const aId = a.list_id ?? Number.POSITIVE_INFINITY;
  const bId = b.list_id ?? Number.POSITIVE_INFINITY;
  if (aId !== bId) return aId - bId;
  const aDue = a.due_at
    ? new Date(a.due_at).getTime()
    : Number.POSITIVE_INFINITY;
  const bDue = b.due_at
    ? new Date(b.due_at).getTime()
    : Number.POSITIVE_INFINITY;
  return aDue - bDue;
}
const groups = computed<Group[]>(() => {
  if (!["all", "list", "uncategorized"].includes(props.view.kind))
    return [
      {
        key: "flat",
        label: "",
        todos: [...props.todos].sort(sortByListThenDue)
      }
    ];
  const result: Group[] = [
    { key: "overdue", label: "已逾期", todos: [], tone: "danger" },
    { key: "today", label: "今天", todos: [] },
    { key: "tomorrow", label: "明天", todos: [] },
    { key: "upcoming", label: "未来 7 天", todos: [] },
    { key: "later", label: "更久", todos: [] },
    { key: "someday", label: "无期限", todos: [] }
  ];
  for (const todo of props.todos) {
    const due = todo.due_at ? new Date(todo.due_at).getTime() : NaN;
    let index = 5;
    if (Number.isFinite(due)) {
      if (due < props.now && todo.status === "pending") index = 0;
      else if (due >= todayStart.value && due < todayStart.value + day)
        index = 1;
      else if (
        due >= todayStart.value + day &&
        due < todayStart.value + 2 * day
      )
        index = 2;
      else if (
        due >= todayStart.value + 2 * day &&
        due < todayStart.value + 7 * day
      )
        index = 3;
      else if (due >= todayStart.value + 7 * day) index = 4;
    }
    result[index].todos.push(todo);
  }
  return result
    .filter(group => group.todos.length)
    .map(group => ({ ...group, todos: group.todos.sort(sortByListThenDue) }));
});

const quickTitle = ref("");
const quickDue = ref<string | null>(null);
const quickListId = ref<number | null>(null);
const quickInputRef = ref<HTMLInputElement | null>(null);
const creating = ref(false);
const isFocus = ref(false);
let blurTimer: number | null = null;
let pendingComposerFocus = false;
watch(
  () => props.view,
  view => {
    if (view.kind === "list") quickListId.value = view.listId;
    else if (view.kind === "uncategorized") quickListId.value = null;
    else if (quickListId.value == null && props.lists.length)
      quickListId.value = props.lists[0].id;
  },
  { immediate: true }
);
watch(
  () => props.lists,
  lists => {
    if (
      quickListId.value != null &&
      !lists.some(list => list.id === quickListId.value)
    )
      quickListId.value = null;
    if (
      quickListId.value == null &&
      lists.length &&
      !["list", "uncategorized"].includes(props.view.kind)
    )
      quickListId.value = lists[0].id;
  },
  { immediate: true }
);
async function focusComposer() {
  pendingComposerFocus = true;
  await nextTick();
  if (!props.composerOpen) {
    pendingComposerFocus = false;
    return;
  }
  if (props.loading || props.loadError || creating.value) return;
  pendingComposerFocus = false;
  quickInputRef.value?.focus();
}
defineExpose({ focusComposer });
watch(
  () => props.loading,
  loading => {
    if (!loading && pendingComposerFocus && props.composerOpen)
      void focusComposer();
  }
);
watch(
  () => props.composerOpen,
  open => {
    if (open) void focusComposer();
    else pendingComposerFocus = false;
  }
);
async function quickAdd() {
  const title = quickTitle.value.trim();
  if (!title || creating.value) return;
  creating.value = true;
  try {
    await createTodo({
      title,
      due_at: quickDue.value || undefined,
      priority: "normal",
      list_id: quickListId.value
    });
    quickTitle.value = "";
    quickDue.value = null;
    emit("refresh");
  } catch {
    ElMessage.error("创建失败，请重试");
  } finally {
    creating.value = false;
    await focusComposer();
  }
}
function onComposerKeydown(event: KeyboardEvent) {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === "Enter") {
    event.preventDefault();
    void quickAdd();
  } else if (event.key === "Escape") {
    event.preventDefault();
    closeComposer();
  }
}
function closeComposer() {
  if (creating.value) return;
  quickTitle.value = "";
  quickDue.value = null;
  isFocus.value = false;
  emit("composer-close");
}
function onInputFocus() {
  if (blurTimer != null) window.clearTimeout(blurTimer);
  isFocus.value = true;
}
function onInputBlur() {
  blurTimer = window.setTimeout(() => {
    isFocus.value = false;
    blurTimer = null;
  }, 200);
}
onBeforeUnmount(() => {
  if (blurTimer != null) window.clearTimeout(blurTimer);
});
const showDuePanel = computed(() => isFocus.value && !!quickTitle.value.trim());
const quickListLabel = computed(
  () =>
    props.lists.find(list => list.id === quickListId.value)?.name ?? "未分类"
);

function formatDate(date: Date) {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
function dueLabel(todo: Todo) {
  if (!todo.due_at) return { text: "未设截止", detail: "", overdue: false };
  const date = new Date(todo.due_at);
  const time = date.getTime();
  if (!Number.isFinite(time))
    return { text: "截止时间待核对", detail: "", overdue: false };
  if (time < props.now && todo.status === "pending") {
    const minutes = Math.max(1, Math.round((props.now - time) / 60000));
    const hours = Math.round(minutes / 60);
    const elapsed =
      minutes < 60
        ? `${minutes} 分钟`
        : hours < 24
          ? `${hours} 小时`
          : `${Math.round(hours / 24)} 天`;
    return { text: `逾期 ${elapsed}`, detail: formatDate(date), overdue: true };
  }
  const clock = formatDate(date).slice(6);
  if (time >= todayStart.value && time < todayStart.value + day)
    return { text: `今天 ${clock}`, detail: "", overdue: false };
  if (time >= todayStart.value + day && time < todayStart.value + 2 * day)
    return { text: `明天 ${clock}`, detail: "", overdue: false };
  return { text: formatDate(date), detail: "", overdue: false };
}
const taskDetails = computed(
  () =>
    new Map(
      props.todos.map(todo => [
        todo.id,
        {
          ...getTodoPresentation(todo),
          due: dueLabel(todo),
          list: props.lists.find(list => list.id === todo.list_id)?.name,
          subtask: todo.subtasks?.length
            ? `${todo.subtasks.filter(subtask => subtask.completed).length}/${todo.subtasks.length} 子任务`
            : ""
        }
      ])
    )
);
const updatingIds = ref<Set<number>>(new Set());
async function toggleComplete(todo: Todo, event: Event) {
  const input = event.currentTarget as HTMLInputElement;
  if (todo.workflow || updatingIds.value.has(todo.id)) {
    input.checked = todo.status === "done";
    return;
  }
  updatingIds.value.add(todo.id);
  try {
    if (todo.status === "done") await uncompleteTodo(todo.id);
    else await completeTodo(todo.id);
    emit("refresh");
  } catch {
    input.checked = todo.status === "done";
    ElMessage.error("操作失败，请重试");
  } finally {
    updatingIds.value.delete(todo.id);
  }
}
function openWorkflow(todo: Todo) {
  const destination = getWorkflowDestination(todo);
  if (!destination) emit("open-detail", todo);
  else if (destination.standalone)
    window.open(destination.path, "_blank", "noopener");
  else void router.push(destination.path);
}
</script>

<template>
  <main class="todo-main" :aria-busy="loading">
    <div v-if="composerOpen" class="composer" :inert="loading || loadError">
      <div class="composer-row">
        <input
          ref="quickInputRef"
          v-model="quickTitle"
          class="composer-input"
          aria-label="个人待办标题"
          placeholder="要做什么？输入标题后按 Enter 连续创建"
          maxlength="200"
          :disabled="creating"
          @focus="onInputFocus"
          @blur="onInputBlur"
          @keydown="onComposerKeydown"
        />
        <button
          type="button"
          class="composer-option"
          @mousedown.prevent
          @click="focusComposer"
        >
          {{ quickDue ? formatDate(new Date(quickDue)) : "设置截止" }}
        </button>
        <button
          type="button"
          class="composer-option"
          @mousedown.prevent
          @click="focusComposer"
        >
          {{ quickListLabel }}
        </button>
        <el-button
          class="studio-primary"
          :loading="creating"
          :disabled="!quickTitle.trim()"
          @click="quickAdd"
          >创建</el-button
        >
        <el-button
          class="studio-ghost"
          :disabled="creating"
          @click="closeComposer"
          >收起</el-button
        >
      </div>
      <Transition name="motion-settle"
        ><DuePickerPanel
          v-if="showDuePanel"
          v-model:due="quickDue"
          v-model:list="quickListId"
          :lists="lists"
      /></Transition>
    </div>
    <EmptyState
      v-if="loadError"
      size="compact"
      icon="ph/tray"
      title="待办加载失败"
      description="请重新加载后再处理待办。"
      ><el-button class="studio-ghost" @click="emit('retry')"
        >重新加载</el-button
      ></EmptyState
    >
    <div
      v-else-if="loading && !todos.length"
      class="loading-state"
      role="status"
    >
      正在加载待办…
    </div>
    <table v-else-if="todos.length" class="task-table" :inert="loading">
      <caption class="sr-only">
        我的待办，按截止时间分组
      </caption>
      <colgroup>
        <col class="col-task" />
        <col class="col-next" />
        <col class="col-contact" />
        <col class="col-due" />
        <col class="col-actions" />
      </colgroup>
      <thead>
        <tr>
          <th scope="col">任务</th>
          <th scope="col">下一步</th>
          <th scope="col">对接人</th>
          <th scope="col">截止时间</th>
          <th scope="col">操作</th>
        </tr>
      </thead>
      <tbody v-for="group in groups" :key="group.key">
        <tr v-if="group.label" class="group-row" :data-tone="group.tone">
          <th colspan="5" scope="rowgroup">
            {{ group.label
            }}<span class="group-count">· {{ group.todos.length }}</span>
          </th>
        </tr>
        <tr
          v-for="todo in group.todos"
          :key="todo.id"
          class="task-row"
          :class="{ done: todo.status === 'done' }"
        >
          <td class="task-cell">
            <div class="task-heading">
              <input
                v-if="!todo.workflow"
                class="task-checkbox"
                type="checkbox"
                :checked="todo.status === 'done'"
                :disabled="updatingIds.has(todo.id)"
                :aria-label="`${todo.status === 'done' ? '取消完成' : '标记完成'}：${todo.title}`"
                @change="toggleComplete(todo, $event)"
              /><button
                type="button"
                class="task-title"
                @click="emit('open-detail', todo)"
              >
                {{ taskDetails.get(todo.id)?.title }}
              </button>
            </div>
            <div class="task-meta">
              <span
                v-if="taskDetails.get(todo.id)?.reference"
                class="task-reference"
                >{{ taskDetails.get(todo.id)?.reference }}</span
              ><span>{{ taskDetails.get(todo.id)?.sourceLabel }}</span
              ><span v-if="taskDetails.get(todo.id)?.list">{{
                taskDetails.get(todo.id)?.list
              }}</span
              ><span v-if="todo.attachments?.length"
                >{{ todo.attachments.length }} 个附件</span
              ><span v-if="taskDetails.get(todo.id)?.subtask">{{
                taskDetails.get(todo.id)?.subtask
              }}</span>
            </div>
          </td>
          <td class="next-cell">
            <span class="cell-mobile-label">下一步</span
            ><span class="next-action">{{
              taskDetails.get(todo.id)?.nextAction ||
              (todo.status === "done" ? "已完成" : "查看任务详情")
            }}</span
            ><span v-if="taskDetails.get(todo.id)?.stage" class="task-stage">{{
              taskDetails.get(todo.id)?.stage
            }}</span>
          </td>
          <td class="contact-cell">
            <span class="cell-mobile-label">对接人</span
            ><span>{{ taskDetails.get(todo.id)?.contact || "—" }}</span>
          </td>
          <td
            class="due-cell"
            :class="{ overdue: taskDetails.get(todo.id)?.due.overdue }"
          >
            <span class="due-main">{{
              taskDetails.get(todo.id)?.due.text
            }}</span
            ><span
              v-if="taskDetails.get(todo.id)?.due.detail"
              class="due-detail"
              >{{ taskDetails.get(todo.id)?.due.detail }}</span
            >
          </td>
          <td class="actions-cell">
            <div class="row-actions">
              <button
                v-if="todo.workflow"
                type="button"
                class="row-action"
                @click="openWorkflow(todo)"
              >
                {{ todo.status === "pending" ? "去处理" : "已流转"
                }}<IconifyIconOffline
                  icon="ph/arrow-right"
                  aria-hidden="true"
                /></button
              ><button
                type="button"
                class="row-action secondary"
                @click="emit('open-detail', todo)"
              >
                详情
              </button>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
    <EmptyState
      v-else
      size="compact"
      :icon="
        view.kind === 'done' || view.kind === 'overdue'
          ? 'ph/check-circle'
          : 'ph/tray'
      "
      :title="
        hasFilters
          ? '没有符合条件的待办'
          : view.kind === 'done'
            ? '还没有完成的待办'
            : view.kind === 'overdue'
              ? '没有逾期待办'
              : '暂无待办'
      "
      :description="hasFilters ? '调整搜索词或筛选条件后再试。' : undefined"
    />
  </main>
</template>

<style scoped lang="scss">
.todo-main {
  min-width: 0;
  font-size: var(--text-base);
  color: var(--ink-body);
}

.task-table {
  width: 100%;
  text-align: left;
  table-layout: fixed;
  border-collapse: collapse;
}

.col-task {
  width: 40%;
}

.col-next {
  width: 22%;
}

.col-contact {
  width: 10%;
}

.col-due {
  width: 14%;
}

.col-actions {
  width: 14%;
}

.task-table th,
.task-table td {
  padding: 20px 16px;
  vertical-align: middle;
}

.task-table th:first-child,
.task-table td:first-child {
  padding-left: 24px;
}

.task-table th:last-child,
.task-table td:last-child {
  padding-right: 24px;
}

.task-table thead th {
  height: 48px;
  padding-top: 12px;
  padding-bottom: 12px;
  font-weight: 400;
  color: var(--ink-muted);
  background: color-mix(
    in srgb,
    var(--surface-sunken) 45%,
    var(--surface-panel)
  );
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.group-row th {
  height: 40px;
  padding-top: 10px;
  padding-bottom: 10px;
  font-weight: 600;
  color: var(--ink-body);
  background: color-mix(
    in srgb,
    var(--surface-sunken) 45%,
    var(--surface-panel)
  );
}

.group-row[data-tone="danger"] th {
  color: var(--danger-ink);
  background: color-mix(in srgb, var(--danger-bg) 35%, var(--surface-panel));
}

.group-count {
  margin-left: 8px;
  font-weight: 400;
  font-variant-numeric: tabular-nums;
}

.task-row {
  height: 100px;
  border-bottom: 1px solid var(--line);
  transition: background var(--motion-fast) var(--ease-out);
}

.task-row:last-child {
  border-bottom: 0;
}

.task-row:hover,
.task-row:focus-within {
  background: var(--surface-sunken);
}

.task-heading {
  display: flex;
  gap: 10px;
  align-items: baseline;
  min-width: 0;
}

.task-title {
  display: block;
  min-width: 0;
  padding: 0;
  font-family: var(--font-sans);
  font-size: var(--text-md);
  font-weight: 600;
  line-height: 1.5;
  color: var(--ink-strong);
  text-align: left;
  overflow-wrap: anywhere;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--radius-control);
}

.task-checkbox {
  flex: none;
  width: 18px;
  height: 18px;
  margin: 0;
  accent-color: var(--brand-600);
  cursor: pointer;
}

.task-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  margin-top: 6px;
  font-size: var(--text-base);
  line-height: 1.5;
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.task-meta > span + span::before {
  margin-right: 8px;
  color: var(--ink-muted);
  content: "·";
}

.task-reference {
  font-variant-numeric: tabular-nums;
}

.next-action {
  display: -webkit-box;
  overflow: hidden;
  -webkit-line-clamp: 2;
  line-height: 1.6;
  overflow-wrap: anywhere;
  -webkit-box-orient: vertical;
}

.task-stage {
  display: block;
  margin-top: 6px;
  font-size: var(--text-base);
  line-height: 1.5;
  color: var(--ink-muted);
}

.contact-cell {
  overflow-wrap: anywhere;
}

.due-main,
.due-detail {
  display: block;
  font-variant-numeric: tabular-nums;
  line-height: 1.6;
}

.due-cell {
  color: var(--ink-body);
}

.due-detail {
  margin-top: 4px;
  color: var(--ink-muted);
}

.due-cell.overdue .due-main {
  color: var(--danger-ink);
}

.row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  align-items: center;
}

.row-action {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  justify-content: center;
  min-height: 36px;
  padding: 6px 8px;
  font-family: var(--font-sans);
  font-size: var(--text-base);
  line-height: 1.5;
  color: var(--ink-body);
  white-space: nowrap;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--radius-control);
  transition:
    background var(--motion-fast) var(--ease-out),
    color var(--motion-fast) var(--ease-out);
}

.row-action:hover {
  color: var(--ink-strong);
  background: var(--surface-inset);
}

.row-action.secondary {
  color: var(--ink-muted);
}

.row-action :deep(svg) {
  width: 14px;
  height: 14px;
}

.task-title:focus-visible,
.row-action:focus-visible,
.composer-option:focus-visible,
.composer-input:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 3px;
}

.done .task-title {
  color: var(--ink-muted);
}

.done .task-cell:has(.task-checkbox) .task-title {
  text-decoration: line-through;
}

.cell-mobile-label {
  display: none;
}

.loading-state {
  padding: 64px 24px;
  color: var(--ink-muted);
  text-align: center;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  white-space: nowrap;
  border: 0;
  clip: rect(0, 0, 0, 0);
}

.composer {
  position: relative;
  padding: 16px 24px;
  background: var(--surface-sunken);
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.composer-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.composer-input {
  flex: 1;
  min-width: 200px;
  min-height: 36px;
  padding: 8px 12px;
  font-family: var(--font-sans);
  font-size: var(--text-base);
  color: var(--ink-strong);
  background: var(--surface-panel);
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-control);
}

.composer-input::placeholder {
  color: var(--ink-muted);
}

.composer-option {
  min-height: 36px;
  padding: 6px 10px;
  font-family: var(--font-sans);
  font-size: var(--text-base);
  color: var(--ink-body);
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-control);
}

.composer :deep(.due-panel) {
  top: calc(100% - 8px);
  left: 24px;
  max-width: calc(100% - 48px);
}

@media (width <= 1100px) and (width >= 721px) {
  .col-task {
    width: 35%;
  }

  .col-next {
    width: 23%;
  }

  .col-contact {
    width: 10%;
  }

  .col-due {
    width: 16%;
  }

  .col-actions {
    width: 16%;
  }

  .task-table th,
  .task-table td {
    padding-right: 10px;
    padding-left: 10px;
  }
}

@media (width <= 720px) {
  .task-table,
  .task-table tbody,
  .task-table tr,
  .task-table td,
  .task-table th {
    display: block;
    width: auto;
  }

  .task-table thead,
  .task-table colgroup {
    display: none;
  }

  .task-row {
    display: grid !important;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 10px 12px;
    height: auto;
    padding: 16px;
  }

  .task-table .task-row td {
    min-width: 0;
    padding: 0;
  }

  .task-cell,
  .next-cell {
    grid-column: 1 / -1;
  }

  .task-title {
    font-size: var(--text-base);
  }

  .task-meta {
    gap: 2px 6px;
    margin-top: 4px;
  }

  .task-meta > span + span::before {
    margin-right: 6px;
  }

  .next-cell {
    display: flex !important;
    gap: 6px;
    align-items: baseline;
  }

  .next-cell .next-action {
    flex: 1;
  }

  .task-stage {
    display: none;
  }

  .cell-mobile-label {
    display: inline;
    flex: none;
    color: var(--ink-muted);
  }

  .contact-cell {
    display: flex !important;
    grid-row: 3;
    grid-column: 1;
    gap: 6px;
    align-items: baseline;
  }

  .due-cell {
    display: flex !important;
    flex-wrap: wrap;
    grid-row: 4;
    grid-column: 1;
    gap: 4px 8px;
    align-items: baseline;
  }

  .due-detail {
    margin-top: 0;
  }

  .actions-cell {
    grid-row: 3 / 5;
    grid-column: 2;
    align-self: end;
  }

  .row-actions {
    gap: 2px;
    justify-content: flex-end;
  }

  .row-action {
    gap: 4px;
    min-height: 44px;
    padding: 8px 4px;
  }

  .task-table .group-row th {
    padding: 10px 16px;
  }

  .composer {
    padding: 12px 16px;
  }

  .composer-input {
    flex-basis: 100%;
    min-width: 0;
  }

  .composer :deep(.due-panel) {
    left: 16px;
    max-width: calc(100% - 32px);
  }
}
</style>
