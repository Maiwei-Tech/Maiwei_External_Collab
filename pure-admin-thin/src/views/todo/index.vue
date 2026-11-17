<script setup lang="ts">
import {
  ref,
  computed,
  onMounted,
  onActivated,
  onUnmounted,
  watch,
  nextTick
} from "vue";
import { emitter } from "@/utils/mitt";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import {
  getTodo,
  getTodoAssignmentOptions,
  listTodos,
  listTodoLists,
  type AssignmentUser,
  type Todo,
  type TodoList
} from "@/api/todo";
import SidebarLists from "./components/SidebarLists.vue";
import TaskList from "./components/TaskList.vue";
import TaskDrawer from "./components/TaskDrawer.vue";
import DigitalTasks from "@/views/digital-work/DigitalTasks.vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import AssignmentDrawer from "./components/AssignmentDrawer.vue";
import AssignedTasks from "./components/AssignedTasks.vue";
import type { View } from "./types";
import {
  filterTodosByView,
  getTodoCounts,
  getTodoSourceKey,
  getTodoPresentation,
  matchesTodoQuery
} from "./presentation";

defineOptions({ name: "TodoIndex" });

// ---------- 数据 ----------
const todos = ref<Todo[]>([]);
const lists = ref<TodoList[]>([]);
const loading = ref(false);
const loadError = ref(false);
const query = ref("");
const source = ref("");
const listsOpen = ref(false);
const composerOpen = ref(false);
const taskList = ref<InstanceType<typeof TaskList>>();
const now = ref(Date.now());
let clockTimer: ReturnType<typeof setInterval>;
let initialized = false;
let refreshQueued = false;
const route = useRoute();
const mode = ref("mine");
const assignmentUsers = ref<AssignmentUser[]>([]);
const assignmentFailed = ref(false);
const assignmentOpen = ref(false);
const assignedPanel = ref<InstanceType<typeof AssignedTasks>>();
const modeOptions = [
  { value: "mine", label: "我的待办" },
  { value: "assigned", label: "我指派的" }
];

async function loadAssignmentOptions() {
  assignmentFailed.value = false;
  try {
    const response = await getTodoAssignmentOptions();
    const result = (response as any).data ?? response;
    assignmentUsers.value = result.can_assign ? result.users : [];
  } catch {
    assignmentFailed.value = true;
  }
}

async function onAssigned() {
  mode.value = "assigned";
  await nextTick();
  await assignedPanel.value?.reload();
}

const currentView = ref<View>({ kind: "all" });

// 详情抽屉
const drawerOpen = ref(false);
const currentTodoId = ref<number | null>(null);
const currentTodo = computed<Todo | null>(() => {
  if (currentTodoId.value == null) return null;
  return todos.value.find(t => t.id === currentTodoId.value) ?? null;
});

// ---------- 加载 ----------
async function loadAll() {
  if (loading.value) {
    refreshQueued = true;
    return;
  }
  loading.value = true;
  loadError.value = false;
  try {
    const [resTodos, resLists] = await Promise.all([
      listTodos(),
      listTodoLists()
    ]);
    todos.value = ((resTodos as any).data ?? resTodos) as Todo[];
    lists.value = ((resLists as any).data ?? resLists) as TodoList[];
  } catch {
    loadError.value = true;
  } finally {
    loading.value = false;
    if (refreshQueued) {
      refreshQueued = false;
      void loadAll();
    }
  }
}

async function refresh() {
  await loadAll();
}

async function openLinkedTask() {
  const id = String(route.query.task ?? "");
  if (!/^[1-9]\d*$/.test(id)) return;
  try {
    const response = await getTodo(Number(id));
    const task = (response as any).data ?? response;
    const index = todos.value.findIndex(item => item.id === task.id);
    if (index < 0) todos.value.push(task);
    else todos.value[index] = task;
    currentTodoId.value = task.id;
    mode.value = "mine";
    drawerOpen.value = true;
  } catch {
    ElMessage.warning("该待办已删除或不属于当前账号，请核对接收人");
  }
}
onMounted(async () => {
  clockTimer = setInterval(updateClock, 30_000);
  window.addEventListener("focus", updateClock);
  document.addEventListener("visibilitychange", updateClock);
  await Promise.all([loadAll(), loadAssignmentOptions()]);
  await openLinkedTask();
  initialized = true;
});
onActivated(() => {
  updateClock();
  if (initialized) void refresh();
});
emitter.on("digitalWorkChanged", refresh);
onUnmounted(() => {
  emitter.off("digitalWorkChanged", refresh);
  clearInterval(clockTimer);
  window.removeEventListener("focus", updateClock);
  document.removeEventListener("visibilitychange", updateClock);
});
watch(
  () => route.query.task,
  () => {
    if (!loading.value) void openLinkedTask();
  }
);

function updateClock() {
  now.value = Date.now();
}

const scopedTodos = computed(() =>
  todos.value.filter(
    todo =>
      (!source.value || getTodoSourceKey(todo) === source.value) &&
      matchesTodoQuery(todo, query.value)
  )
);
const smartCounts = computed(() => getTodoCounts(scopedTodos.value, now.value));
const listCounts = computed(() => getTodoCounts(todos.value, now.value));
const filteredTodos = computed(() =>
  filterTodosByView(scopedTodos.value, currentView.value, now.value)
);
const timeViews = computed(() => [
  { kind: "all", label: "全部", count: smartCounts.value.all },
  { kind: "today", label: "今日", count: smartCounts.value.today },
  { kind: "overdue", label: "逾期", count: smartCounts.value.overdue },
  { kind: "done", label: "已完成", count: smartCounts.value.done }
]);
const sourceOptions = computed(() => {
  const options = new Map<string, string>();
  for (const todo of todos.value) {
    options.set(getTodoSourceKey(todo), getTodoPresentation(todo).sourceLabel);
  }
  return [...options].map(([value, label]) => ({ value, label }));
});
const selectedListLabel = computed(() => {
  const view = currentView.value;
  if (view.kind === "uncategorized") return "未分类";
  if (view.kind !== "list") return "";
  return lists.value.find(list => list.id === view.listId)?.name ?? "清单";
});
const hasFilters = computed(
  () => !!query.value.trim() || !!source.value || !!selectedListLabel.value
);

function setTimeView(kind: string) {
  if (["all", "today", "overdue", "done"].includes(kind)) {
    currentView.value = { kind } as View;
  }
}

function selectList(command: string | number) {
  if (command === "manage") {
    listsOpen.value = true;
  } else if (command === "uncategorized") {
    currentView.value = { kind: "uncategorized" };
  } else if (command === "all") {
    currentView.value = { kind: "all" };
  } else {
    currentView.value = { kind: "list", listId: Number(command) };
  }
}

function clearFilters() {
  query.value = "";
  source.value = "";
  currentView.value = { kind: "all" };
}

async function startPersonalTodo() {
  mode.value = "mine";
  query.value = "";
  source.value = "";
  if (!["list", "uncategorized"].includes(currentView.value.kind)) {
    currentView.value = { kind: "all" };
  }
  composerOpen.value = true;
  await nextTick();
  taskList.value?.focusComposer();
}

// ---------- 抽屉:打开/关闭 ----------
function openDetail(t: Todo) {
  currentTodoId.value = t.id;
  drawerOpen.value = true;
}

function onDeleted(id: number) {
  if (currentTodoId.value === id) {
    currentTodoId.value = null;
  }
  refresh();
}

function onListsChanged() {
  emitter.emit("todoChanged");
  void refresh();
}
</script>

<template>
  <div class="todo-page">
    <PageHeader title="我的待办">
      <SegmentedControl
        v-if="assignmentUsers.length"
        v-model="mode"
        :options="modeOptions"
      />
      <el-button
        class="studio-primary new-personal"
        :disabled="loading || loadError"
        @click="startPersonalTodo"
        ><span class="desktop-label">新建个人待办</span
        ><span class="mobile-label">新建</span></el-button
      >
      <el-button
        v-if="assignmentUsers.length"
        class="studio-ghost assign-todo"
        @click="assignmentOpen = true"
        ><span class="desktop-label">指派待办</span
        ><span class="mobile-label">指派</span></el-button
      >
    </PageHeader>
    <NoticeBar
      v-if="assignmentFailed"
      title="指派人员加载失败"
      description="个人待办仍可使用，请重试加载人员。"
      ><template #actions
        ><el-button class="studio-ghost" @click="loadAssignmentOptions"
          >重试</el-button
        ></template
      ></NoticeBar
    >
    <DigitalTasks v-show="mode === 'mine'" />
    <SectionCard v-show="mode === 'mine'" flush class="todo-surface">
      <div class="todo-toolbar">
        <div class="time-views" role="group" aria-label="待办时间范围">
          <button
            v-for="item in timeViews"
            :key="item.kind"
            type="button"
            class="time-view"
            :class="{
              active: currentView.kind === item.kind,
              'is-overdue': item.kind === 'overdue' && item.count > 0
            }"
            :aria-pressed="currentView.kind === item.kind"
            @click="setTimeView(item.kind)"
          >
            {{ item.label }}
            <span>{{
              loadError || (loading && !todos.length) ? "—" : item.count
            }}</span>
          </button>
        </div>
        <div class="todo-filters">
          <el-input
            v-model="query"
            class="todo-search"
            placeholder="搜索任务、编号、对接人"
            aria-label="搜索任务、编号、对接人"
            clearable
          >
            <template #prefix>
              <IconifyIconOffline icon="ph/magnifying-glass" />
            </template>
          </el-input>
          <el-select
            v-model="source"
            class="todo-source"
            aria-label="待办来源"
            placeholder="全部来源"
          >
            <el-option label="全部来源" value="" />
            <el-option
              v-for="option in sourceOptions"
              :key="option.value"
              :label="option.label"
              :value="option.value"
            />
          </el-select>
          <el-dropdown trigger="click" @command="selectList">
            <el-button class="studio-ghost lists-trigger">
              {{ selectedListLabel || "我的清单" }}
              <IconifyIconOffline icon="ph/caret-down" />
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="all">全部清单</el-dropdown-item>
                <el-dropdown-item
                  v-for="list in lists"
                  :key="list.id"
                  :command="list.id"
                  >{{ list.name }}</el-dropdown-item
                >
                <el-dropdown-item command="uncategorized"
                  >未分类</el-dropdown-item
                >
                <el-dropdown-item command="manage" divided
                  >管理清单与批量导入</el-dropdown-item
                >
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </div>
      <div v-if="hasFilters" class="filter-summary" role="status">
        <span>
          <template v-if="selectedListLabel"
            >{{ selectedListLabel }} ·
          </template>
          找到 {{ filteredTodos.length }} 条待办
        </span>
        <el-button text @click="clearFilters">清除筛选</el-button>
      </div>
      <div v-loading="loading" :aria-busy="loading">
        <TaskList
          ref="taskList"
          :view="currentView"
          :todos="filteredTodos"
          :lists="lists"
          :now="now"
          :composer-open="composerOpen"
          :loading="loading"
          :load-error="loadError"
          :has-filters="hasFilters"
          @composer-close="composerOpen = false"
          @retry="refresh"
          @open-detail="openDetail"
          @refresh="refresh"
        />
      </div>
    </SectionCard>
    <AssignedTasks v-if="mode === 'assigned'" ref="assignedPanel" />
    <AssignmentDrawer
      v-model:open="assignmentOpen"
      :users="assignmentUsers"
      @created="onAssigned"
    />

    <TaskDrawer
      v-model:open="drawerOpen"
      :todo="currentTodo"
      :lists="lists"
      @updated="refresh"
      @deleted="onDeleted"
    />
    <el-drawer
      v-model="listsOpen"
      title="管理我的清单"
      class="studio-drawer todo-lists-drawer"
      size="min(420px, calc(100vw - 16px))"
      append-to-body
    >
      <SidebarLists
        v-model="currentView"
        :lists="lists"
        :smart-counts="listCounts"
        hide-smart-views
        @lists-changed="onListsChanged"
      />
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.todo-page {
  position: relative;
  min-height: 100%;
}

.todo-page :deep(.portal-page-header) {
  min-height: 84px;
}

.todo-surface {
  min-height: calc(100vh - 192px);
}

.mobile-label {
  display: none;
}

.todo-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
  align-items: center;
  justify-content: space-between;
  min-height: 68px;
  padding: 8px 24px;
  border-bottom: 1px solid var(--line);
}

.time-views {
  display: flex;
  gap: 24px;
  align-self: stretch;
}

.time-view {
  display: inline-flex;
  gap: 8px;
  align-items: center;
  justify-content: center;
  min-height: 44px;
  padding: 0 2px;
  font: inherit;
  font-size: var(--text-base);
  color: var(--ink-body);
  white-space: nowrap;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-bottom: 2px solid transparent;
  transition: color var(--motion-fast) var(--ease-out);

  span {
    font-variant-numeric: tabular-nums;
  }

  &:hover {
    color: var(--ink-strong);
  }

  &.is-overdue {
    color: var(--danger-ink);
  }

  &.active {
    font-weight: 600;
    color: var(--brand-ink);
    border-bottom-color: var(--brand-600);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 3px;
    border-radius: var(--radius-control);
  }
}

.todo-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  min-width: 0;
}

.todo-search {
  width: 280px;
}

.todo-source {
  width: 136px;
}

.todo-filters :deep(.el-input__wrapper),
.todo-filters :deep(.el-select__wrapper) {
  min-height: 36px;
  font-size: var(--text-base);
  border-radius: var(--radius-control);
}

.lists-trigger {
  display: inline-flex;
  gap: 12px;
  max-width: 180px;
  min-height: 36px;
}

.filter-summary {
  display: flex;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 4px 24px;
  font-size: var(--text-base);
  color: var(--ink-muted);
  border-bottom: 1px solid var(--line);
}

@media (width <= 720px) {
  .todo-page :deep(.portal-page-header),
  .todo-surface {
    min-height: auto;
  }

  .todo-page :deep(.pph-titles) {
    flex: 1 1 auto;
  }

  .todo-page :deep(.pph-actions) {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto auto;
    gap: 8px;
    width: 100%;
    margin-left: 0;
  }

  .todo-page :deep(.portal-segmented) {
    min-width: 0;
  }

  .desktop-label {
    display: none;
  }

  .mobile-label {
    display: inline;
  }

  .todo-toolbar {
    gap: 4px;
    padding: 8px 12px 0;
  }

  .todo-filters {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 8px;
    order: -1;
    width: 100%;
  }

  .todo-search {
    grid-column: 1 / -1;
    width: 100%;
  }

  .todo-source {
    width: 100%;
  }

  .time-views {
    gap: 8px;
    justify-content: space-between;
    width: 100%;
  }

  .time-view {
    gap: 4px;
    min-height: 44px;
    font-size: var(--text-base);
  }

  .filter-summary {
    padding: 4px 12px;
  }
}
</style>
