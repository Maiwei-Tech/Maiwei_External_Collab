<script setup lang="ts">
import { ref, watch, computed, nextTick } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  updateTodo,
  deleteTodo,
  completeTodo,
  uncompleteTodo,
  createSubtask,
  updateSubtask,
  deleteSubtask,
  type Todo,
  type TodoList,
  type Subtask
} from "@/api/todo";
import TodoAttachments from "./TodoAttachments.vue";
import NotificationState from "./NotificationState.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import { getWorkflowDestination } from "../workflow";

defineOptions({ name: "TaskDrawer" });

const props = defineProps<{
  open: boolean;
  todo: Todo | null;
  lists: TodoList[];
}>();

const emit = defineEmits<{
  "update:open": [open: boolean];
  updated: []; // 任务字段变化时通知父组件 refresh
  deleted: [id: number];
}>();
const router = useRouter();
function openWorkflow() {
  if (!props.todo) return;
  const destination = getWorkflowDestination(props.todo);
  if (!destination) return;
  if (destination.standalone)
    window.open(destination.path, "_blank", "noopener");
  else void router.push(destination.path);
}

// ---------- 本地编辑缓冲 ----------
// drawer 打开时把 todo 复制进来,编辑后 blur/Enter 自动 PUT
const buffer = ref<{
  title: string;
  description: string;
  due_at: string | null;
  list_id: number | null;
}>({
  title: "",
  description: "",
  due_at: null,
  list_id: null
});

const newSubtaskTitle = ref("");
const newSubtaskInput = ref<HTMLInputElement | null>(null);
const addingSubtask = ref(false);

watch(
  () => props.todo,
  t => {
    if (!t) return;
    buffer.value = {
      title: t.title,
      description: t.description ?? "",
      due_at: t.due_at ?? null,
      list_id: t.list_id ?? null
    };
    addingSubtask.value = false;
    newSubtaskTitle.value = "";
  },
  { immediate: true }
);

// ---------- 标题/备注自动保存 ----------
async function saveField(field: "title" | "description") {
  if (!props.todo) return;
  const newVal = buffer.value[field].trim();
  // 标题不能为空 — 失败回滚
  if (field === "title" && !newVal) {
    buffer.value.title = props.todo.title;
    ElMessage.warning("标题不能为空");
    return;
  }
  if (props.todo[field] === newVal) return; // 无变化不发请求
  try {
    await updateTodo(props.todo.id, { [field]: newVal });
    emit("updated");
  } catch {
    ElMessage.error("保存失败");
  }
}

async function saveDue(val: string | null) {
  if (!props.todo) return;
  if ((props.todo.due_at ?? null) === val) return;
  try {
    await updateTodo(props.todo.id, { due_at: val });
    emit("updated");
  } catch {
    ElMessage.error("保存失败");
  }
}

async function saveList(val: number | null) {
  if (!props.todo) return;
  if ((props.todo.list_id ?? null) === val) return;
  try {
    await updateTodo(props.todo.id, { list_id: val });
    emit("updated");
  } catch {
    ElMessage.error("移动清单失败");
  }
}

// ---------- 状态(complete) ----------
async function toggleComplete() {
  if (!props.todo) return;
  try {
    if (props.todo.status === "done") await uncompleteTodo(props.todo.id);
    else await completeTodo(props.todo.id);
    emit("updated");
  } catch {
    ElMessage.error("操作失败");
  }
}

// ---------- 删除 ----------
async function remove() {
  if (!props.todo) return;
  try {
    await ElMessageBox.confirm(`删除「${props.todo.title}」?`, "确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消"
    });
    const id = props.todo.id;
    await deleteTodo(id);
    emit("deleted", id);
    emit("update:open", false);
  } catch {
    // 取消
  }
}

// ---------- 子任务 ----------
const subtasks = computed<Subtask[]>(() => props.todo?.subtasks ?? []);
const subtaskProgress = computed(() => {
  const total = subtasks.value.length;
  if (total === 0) return "0/0";
  const done = subtasks.value.filter(s => s.completed).length;
  return `${done}/${total}`;
});

async function startAddSubtask() {
  addingSubtask.value = true;
  newSubtaskTitle.value = "";
  await nextTick();
  newSubtaskInput.value?.focus();
}

function cancelAddSubtask() {
  addingSubtask.value = false;
  newSubtaskTitle.value = "";
}

async function confirmAddSubtask() {
  if (!props.todo) return;
  const title = newSubtaskTitle.value.trim();
  if (!title) {
    cancelAddSubtask();
    return;
  }
  try {
    await createSubtask(props.todo.id, title);
    newSubtaskTitle.value = "";
    emit("updated");
    // 保留焦点,允许连续添加
    await nextTick();
    newSubtaskInput.value?.focus();
  } catch {
    ElMessage.error("添加子任务失败");
  }
}

async function toggleSubtaskCompleted(s: Subtask) {
  try {
    await updateSubtask(s.id, { completed: !s.completed });
    emit("updated");
  } catch {
    ElMessage.error("操作失败");
  }
}

async function renameSubtask(s: Subtask, newTitle: string) {
  const trimmed = newTitle.trim();
  if (!trimmed || trimmed === s.title) return;
  try {
    await updateSubtask(s.id, { title: trimmed });
    emit("updated");
  } catch {
    ElMessage.error("保存失败");
  }
}

async function removeSubtask(s: Subtask) {
  try {
    await deleteSubtask(s.id);
    emit("updated");
  } catch {
    ElMessage.error("删除失败");
  }
}

// ---------- 工具 ----------
const listLabel = computed(() => {
  const id = buffer.value.list_id;
  if (!id) return "未分类";
  return props.lists.find(l => l.id === id)?.name ?? "未分类";
});
</script>

<template>
  <el-drawer
    class="studio-drawer"
    append-to-body
    :model-value="open"
    direction="rtl"
    size="480px"
    :with-header="false"
    :before-close="
      (done: () => void) => {
        emit('update:open', false);
        done();
      }
    "
  >
    <div v-if="todo" class="drawer-body">
      <!-- 顶部:面包屑 + 操作按钮 -->
      <header class="drawer-head">
        <span class="breadcrumb">{{ listLabel }}</span>
        <div class="head-actions">
          <button
            v-if="!todo.workflow"
            class="head-btn"
            :class="{ active: todo.status === 'done' }"
            :title="todo.status === 'done' ? '取消完成' : '标记完成'"
            @click="toggleComplete"
          >
            ✓
          </button>
          <button
            v-if="!todo.workflow"
            class="head-btn head-btn-danger"
            title="删除"
            @click="remove"
          >
            ✕
          </button>
          <button
            class="head-btn"
            title="关闭"
            @click="emit('update:open', false)"
          >
            →
          </button>
        </div>
      </header>

      <!-- 标题(失焦自动保存) -->
      <textarea
        v-if="!todo.workflow"
        v-model="buffer.title"
        class="drawer-title"
        rows="1"
        placeholder="任务标题"
        @blur="saveField('title')"
        @keydown.enter.prevent="saveField('title')"
      />
      <template v-else>
        <h3 class="workflow-title">{{ todo.title }}</h3>
        <FactList>
          <FactItem label="截止时间">{{
            todo.due_at?.replace("T", " ") || "未排期"
          }}</FactItem>
          <FactItem label="待办状态">{{
            todo.status === "pending" ? "待处理" : "本轮已流转"
          }}</FactItem>
        </FactList>
        <p class="workflow-description">
          {{
            todo.workflow.module === "monthly_targets"
              ? "请进入月度目标确认并填写反馈，满24小时自动确认；反馈可在负责人看板查看。"
              : todo.status === "pending"
                ? "到工作台处理，待办状态会自动同步。"
                : "本轮待办已结束，需求最新进展以工作台为准。"
          }}
          <template v-if="todo.workflow.module === 'digital_work'"
            >需求图片、文件和交付记录也在工作台查看。</template
          >
        </p>
        <el-button class="studio-primary" @click="openWorkflow">{{
          todo.workflow.module === "monthly_targets"
            ? "查看目标与反馈"
            : todo.workflow.module === "supply_chain_reference"
              ? "查看并审批类似产品"
              : "前往数字化工作台"
        }}</el-button>
      </template>

      <!-- 胶囊按钮组:截止 / 优先级 / 清单 -->
      <div v-if="!todo.workflow" class="pill-row">
        <el-date-picker
          v-model="buffer.due_at"
          type="datetime"
          placeholder="截止时间"
          value-format="YYYY-MM-DDTHH:mm:ss"
          format="MM-DD HH:mm"
          :clearable="true"
          class="pill-picker"
          @update:model-value="saveDue"
        />

        <el-dropdown
          trigger="click"
          @command="
            (id: number | null) => {
              buffer.list_id = id;
              saveList(id);
            }
          "
        >
          <button class="pill">
            <span>{{ listLabel }}</span>
            <span class="pill-caret">▾</span>
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item :command="null">未分类</el-dropdown-item>
              <el-dropdown-item
                v-for="lst in lists"
                :key="lst.id"
                :command="lst.id"
                divided
              >
                {{ lst.name }}
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>

      <!-- 备注 -->
      <section v-if="todo.dispatch" class="drawer-section">
        <p class="task-source">来源：{{ todo.dispatch.source_name }}</p>
        <a
          v-if="todo.dispatch.source_url && !todo.workflow"
          :href="todo.dispatch.source_url"
          target="_blank"
          rel="noopener noreferrer"
          class="task-source-link"
          >打开业务来源</a
        >
        <NotificationState
          :dispatch="todo.dispatch"
          :inactive="
            todo.status !== 'pending' ||
            todo.workflow?.module === 'monthly_targets'
          "
          @changed="emit('updated')"
        />
      </section>
      <section class="drawer-section">
        <div class="eyebrow">备注</div>
        <textarea
          v-if="!todo.workflow"
          v-model="buffer.description"
          class="drawer-notes"
          rows="4"
          placeholder="补充说明,失焦自动保存"
          @blur="saveField('description')"
        />
        <p v-else class="workflow-description">{{ todo.description }}</p>
      </section>

      <section v-if="!todo.workflow" class="drawer-section">
        <div class="attachment-label">图片与文件</div>
        <TodoAttachments
          :files="todo.attachments || []"
          :todo-id="todo.id"
          @changed="emit('updated')"
        />
      </section>

      <!-- 子任务 -->
      <section v-if="!todo.workflow" class="drawer-section">
        <div class="eyebrow">
          子任务
          <span class="eyebrow-count mono">· {{ subtaskProgress }}</span>
        </div>

        <div class="subtask-list">
          <div v-for="s in subtasks" :key="s.id" class="subtask-row">
            <button
              class="checkbox checkbox-sm"
              :class="{ checked: s.completed }"
              :title="s.completed ? '取消完成' : '标记完成'"
              @click="toggleSubtaskCompleted(s)"
            >
              <span v-if="s.completed">✓</span>
            </button>
            <input
              :value="s.title"
              class="subtask-title"
              :class="{ done: s.completed }"
              @blur="
                (e: Event) =>
                  renameSubtask(s, (e.target as HTMLInputElement).value)
              "
              @keydown.enter="
                (e: Event) => (e.target as HTMLInputElement).blur()
              "
            />
            <button
              class="subtask-remove"
              title="删除"
              @click="removeSubtask(s)"
            >
              ✕
            </button>
          </div>

          <form
            v-if="addingSubtask"
            class="subtask-add-form"
            @submit.prevent="confirmAddSubtask"
          >
            <span class="checkbox checkbox-sm checkbox-disabled" />
            <input
              ref="newSubtaskInput"
              v-model="newSubtaskTitle"
              placeholder="子任务标题,Enter 添加"
              maxlength="200"
              @keydown.esc="cancelAddSubtask"
              @blur="confirmAddSubtask"
            />
          </form>
          <button v-else class="subtask-add-btn" @click="startAddSubtask">
            + 添加子任务
          </button>
        </div>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
.workflow-title {
  font-size: var(--text-md);
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}
.workflow-description {
  font-size: var(--text-base);
  color: var(--ink-body);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.6;
}
.task-source,
.task-source-link,
.attachment-label {
  font-size: var(--text-base);
  color: var(--ink-body);
  overflow-wrap: anywhere;
}
.task-source-link {
  display: inline-block;
  margin-bottom: 8px;
  text-decoration: underline;
}
.attachment-label {
  margin-bottom: 8px;
  font-weight: 600;
}
.drawer-body {
  padding: 22px 24px 32px;
  display: flex;
  flex-direction: column;
  gap: 18px;
  height: 100%;
  overflow-y: auto;

  > * {
    flex-shrink: 0;
  }
}

/* ---- 顶部 ---- */
.drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
  margin: -8px -4px 0;
  padding-left: 4px;
  padding-right: 4px;

  .breadcrumb {
    font-family: var(--font-sans);
    font-size: 13px;
    color: var(--ink-muted);
    font-weight: 500;
  }
}
.head-actions {
  display: flex;
  gap: 6px;
}
.head-btn {
  width: 28px;
  height: 28px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--line);
  background: transparent;
  color: var(--ink-muted);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  padding: 0;
  transition:
    color 0.12s,
    border-color 0.12s,
    background 0.12s;

  &:hover {
    color: var(--ink-strong);
    border-color: var(--ink-strong);
  }
  &.active {
    color: var(--brand-600);
    border-color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
  &.head-btn-danger:hover {
    color: var(--danger);
    border-color: var(--danger);
  }
}

/* ---- 标题 ---- */
.drawer-title {
  font-size: 22px;
  font-weight: 600;
  color: var(--ink-strong);
  line-height: 1.32;
  border: none;
  outline: none;
  resize: none;
  background: transparent;
  padding: 0;
  margin: 6px 0 10px;
  width: 100%;
  font-family: inherit;
  letter-spacing: -0.005em;

  &::placeholder {
    color: var(--ink-faint);
  }
}

/* ---- 胶囊按钮组 ---- */
.pill-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--ink-strong);
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: 9999px;
  cursor: pointer;
  transition:
    border-color 0.12s,
    color 0.12s,
    background 0.12s;

  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }

  .pill-caret {
    font-size: 9px;
    color: var(--ink-faint);
    margin-left: 2px;
  }
}

/* el-date-picker 胶囊化 */
:deep(.pill-picker .el-input__wrapper) {
  border: 1px solid var(--line);
  background: var(--surface-base);
  box-shadow: none !important;
  border-radius: 9999px;
  padding: 0 14px;
  height: 30px;

  .el-input__inner {
    font-size: 12.5px;
    color: var(--ink-strong);
  }

  &.is-focus,
  &:hover {
    border-color: var(--brand-600) !important;
  }
}

/* ---- 区块通用 ---- */
.drawer-section {
  padding-top: 6px;
}
.eyebrow {
  font-family: var(--font-sans);
  font-size: 13px;
  letter-spacing: 0.01em;
  color: var(--ink-muted);
  font-weight: 600;
  margin-bottom: 10px;
  display: flex;
  align-items: center;
  gap: 4px;

  .eyebrow-count {
    font-weight: 500;
    color: var(--ink-faint);
    letter-spacing: 0.1em;
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
}

/* ---- 备注 textarea ---- */
.drawer-notes {
  width: 100%;
  background: var(--surface-base);
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  font-family: inherit;
  font-size: 13.5px;
  color: var(--ink-strong);
  line-height: 1.55;
  resize: vertical;
  outline: none;
  transition: border-color 0.12s;

  &::placeholder {
    color: var(--ink-faint);
  }
  &:focus {
    border-color: var(--brand-600);
  }
}

/* ---- 子任务 ---- */
.subtask-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.subtask-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 6px;
  border-radius: var(--radius-sm);
  transition: background 0.12s;

  &:hover {
    background: var(--surface-sunken);
    .subtask-remove {
      opacity: 1;
    }
  }

  .subtask-title {
    flex: 1;
    background: transparent;
    border: none;
    outline: none;
    color: var(--ink-strong);
    font-size: 13.5px;
    padding: 4px 0;
    min-width: 0;

    &.done {
      color: var(--ink-faint);
      text-decoration: line-through;
    }
    &:focus {
      color: var(--brand-600);
    }
  }

  .subtask-remove {
    opacity: 0;
    background: transparent;
    border: none;
    color: var(--ink-faint);
    font-size: 12px;
    cursor: pointer;
    padding: 2px 6px;
    transition: opacity 0.12s;

    &:hover {
      color: var(--danger);
    }
  }
}

.subtask-add-form {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 6px;

  input {
    flex: 1;
    background: var(--surface-base);
    border: 1px solid var(--line-strong);
    border-radius: var(--radius-md);
    padding: 5px 10px;
    font-size: 13.5px;
    color: var(--ink-strong);
    outline: none;
    min-width: 0;
    transition:
      border-color 0.12s,
      box-shadow 0.12s;
    &::placeholder {
      color: var(--ink-faint);
    }
    &:focus {
      border-color: var(--brand-600);
      box-shadow: 0 0 0 3px
        color-mix(in srgb, var(--brand-600) 14%, transparent);
    }
  }
}

.subtask-add-btn {
  margin-top: 4px;
  background: transparent;
  border: 1px dashed var(--line);
  border-radius: var(--radius-sm);
  padding: 8px 12px;
  font-size: 12.5px;
  color: var(--ink-muted);
  cursor: pointer;
  text-align: left;
  width: 100%;
  transition:
    color 0.12s,
    border-color 0.12s;

  &:hover {
    color: var(--brand-600);
    border-color: var(--brand-600);
  }
}

/* ---- 复选框(小号版,subtask 用) ---- */
.checkbox {
  flex-shrink: 0;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  border: 1.5px solid var(--line-strong);
  background: transparent;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #fff;
  font-size: 11px;
  font-weight: 700;
  padding: 0;
  transition:
    background 0.15s,
    border-color 0.15s;

  &:hover {
    border-color: var(--brand-600);
  }
  &.checked {
    background: var(--brand-600);
    border-color: var(--brand-600);
  }
}
.checkbox-sm {
  width: 16px;
  height: 16px;
}
.checkbox-disabled {
  cursor: default;
  opacity: 0.4;
  &:hover {
    border-color: var(--line-strong);
  }
}
</style>
