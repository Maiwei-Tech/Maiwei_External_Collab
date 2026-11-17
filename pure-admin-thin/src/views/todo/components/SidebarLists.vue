<script setup lang="ts">
import { ref, nextTick, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  createTodoList,
  updateTodoList,
  deleteTodoList,
  type TodoList
} from "@/api/todo";
import { type View, type SmartCounts, viewsEqual } from "../types";
import ListColorPicker from "./ListColorPicker.vue";
import BulkImportButton from "@/components/BulkImportButton.vue";

defineOptions({ name: "SidebarLists" });

const props = defineProps<{
  modelValue: View;
  lists: TodoList[];
  smartCounts: SmartCounts;
  hideSmartViews?: boolean;
}>();

const emit = defineEmits<{
  "update:modelValue": [view: View];
  "lists-changed": [];
}>();

const DEFAULT_COLOR = "#024EBA"; // brand-600 兜底色

// ---------- 新建分类 ----------
const addingList = ref(false);
const newListName = ref("");
const newListColor = ref<string>(DEFAULT_COLOR);
const addInput = ref<HTMLInputElement | null>(null);

function isActive(view: View): boolean {
  return viewsEqual(view, props.modelValue);
}

function select(view: View) {
  emit("update:modelValue", view);
}

// 用户切换视图(主区状态变化)时自动清掉侧栏的编辑/新建态 — 避免编辑残留
watch(
  () => props.modelValue,
  (next, prev) => {
    if (!prev) return;
    if (!viewsEqual(next, prev)) {
      if (addingList.value) cancelAddList();
      if (editingListId.value != null) cancelEditList();
    }
  }
);

async function startAddList() {
  // 退出任何编辑态
  cancelEditList();
  addingList.value = true;
  newListName.value = "";
  newListColor.value = DEFAULT_COLOR;
  await nextTick();
  addInput.value?.focus();
}

function cancelAddList() {
  addingList.value = false;
  newListName.value = "";
  newListColor.value = DEFAULT_COLOR;
}

async function confirmAddList() {
  const name = newListName.value.trim();
  if (!name) {
    cancelAddList();
    return;
  }
  try {
    await createTodoList({ name, color: newListColor.value });
    cancelAddList();
    emit("lists-changed");
  } catch {
    ElMessage.error("创建分类失败");
  }
}

// ---------- 编辑分类(inline,原地替换 list item)----------
const editingListId = ref<number | null>(null);
const editingName = ref("");
const editingColor = ref<string>(DEFAULT_COLOR);
const editInputEl = ref<HTMLInputElement | null>(null);

function bindEditInput(el: unknown) {
  editInputEl.value = (el as HTMLInputElement | null) ?? null;
}

async function startEditList(lst: TodoList) {
  // 退出任何新建态
  if (addingList.value) cancelAddList();
  editingListId.value = lst.id;
  editingName.value = lst.name;
  editingColor.value = lst.color || DEFAULT_COLOR;
  await nextTick();
  editInputEl.value?.focus();
  editInputEl.value?.select();
}

function cancelEditList() {
  editingListId.value = null;
  editingName.value = "";
  editingColor.value = DEFAULT_COLOR;
}

async function confirmEditList() {
  if (editingListId.value == null) return;
  const name = editingName.value.trim();
  if (!name) {
    ElMessage.warning("名称不能为空");
    return;
  }
  try {
    await updateTodoList(editingListId.value, {
      name,
      color: editingColor.value
    });
    cancelEditList();
    emit("lists-changed");
  } catch {
    ElMessage.error("保存失败");
  }
}

// ---------- 删除分类 ----------
async function removeList(lst: TodoList) {
  try {
    const detail =
      lst.task_count > 0
        ? `该分类下的 ${lst.task_count} 个任务会自动移到「未分类」。`
        : "确定要删除吗?";
    await ElMessageBox.confirm(`删除分类「${lst.name}」?\n${detail}`, "确认", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消"
    });
    await deleteTodoList(lst.id);
    if (
      props.modelValue.kind === "list" &&
      props.modelValue.listId === lst.id
    ) {
      emit("update:modelValue", { kind: "all" });
    }
    emit("lists-changed");
  } catch {
    // 用户取消
  }
}
</script>

<template>
  <aside class="todo-rail" :class="{ 'is-embedded': hideSmartViews }">
    <!-- 智能视图区 -->
    <div v-if="!hideSmartViews" class="rail-section">
      <div
        class="rail-item"
        role="button"
        tabindex="0"
        :class="{ active: isActive({ kind: 'all' }) }"
        @click="select({ kind: 'all' })"
        @keyup.enter="select({ kind: 'all' })"
      >
        <span class="rail-label">全部</span>
        <span class="rail-count mono">{{ smartCounts.all }}</span>
      </div>
      <div
        class="rail-item"
        role="button"
        tabindex="0"
        :class="{ active: isActive({ kind: 'today' }) }"
        @click="select({ kind: 'today' })"
        @keyup.enter="select({ kind: 'today' })"
      >
        <span class="rail-label">今日</span>
        <span class="rail-count mono">{{ smartCounts.today }}</span>
      </div>
      <div
        v-if="smartCounts.overdue > 0 || isActive({ kind: 'overdue' })"
        class="rail-item rail-item-danger"
        role="button"
        tabindex="0"
        :class="{ active: isActive({ kind: 'overdue' }) }"
        @click="select({ kind: 'overdue' })"
        @keyup.enter="select({ kind: 'overdue' })"
      >
        <span class="rail-label">逾期</span>
        <span class="rail-count mono">{{ smartCounts.overdue }}</span>
      </div>
      <div
        class="rail-item rail-item-muted"
        role="button"
        tabindex="0"
        :class="{ active: isActive({ kind: 'done' }) }"
        @click="select({ kind: 'done' })"
        @keyup.enter="select({ kind: 'done' })"
      >
        <span class="rail-label">已完成</span>
        <span class="rail-count mono">{{ smartCounts.done }}</span>
      </div>
    </div>

    <!-- 分类区 -->
    <div class="rail-section">
      <div class="rail-section-head">
        <span class="rail-section-title">我的清单</span>
        <button
          v-if="!addingList && editingListId == null"
          class="rail-section-add"
          title="新建分类"
          @click="startAddList"
        >
          +
        </button>
      </div>

      <!-- 新建分类:inline form -->
      <form
        v-if="addingList"
        class="rail-form rail-form-new"
        @submit.prevent="confirmAddList"
      >
        <input
          ref="addInput"
          v-model="newListName"
          placeholder="分类名"
          maxlength="80"
          @keydown.esc="cancelAddList"
        />
        <div class="rail-form-color" @mousedown.prevent>
          <ListColorPicker v-model="newListColor" />
        </div>
        <div class="rail-form-foot">
          <button type="submit" class="rf-btn rf-btn-primary">添加</button>
          <button type="button" class="rf-btn" @click="cancelAddList">
            取消
          </button>
          <span class="rail-form-hint"><kbd>↵</kbd> · <kbd>Esc</kbd></span>
        </div>
      </form>

      <!-- 分类列表 -->
      <template v-for="lst in lists" :key="lst.id">
        <!-- 编辑态:inline form 原地替换 -->
        <form
          v-if="editingListId === lst.id"
          class="rail-form rail-form-edit"
          @submit.prevent="confirmEditList"
        >
          <input
            :ref="bindEditInput"
            v-model="editingName"
            placeholder="分类名"
            maxlength="80"
            @keydown.esc="cancelEditList"
          />
          <div class="rail-form-color" @mousedown.prevent>
            <ListColorPicker v-model="editingColor" />
          </div>
          <div class="rail-form-foot">
            <button type="submit" class="rf-btn rf-btn-primary">保存</button>
            <button type="button" class="rf-btn" @click="cancelEditList">
              取消
            </button>
            <span class="rail-form-hint"><kbd>↵</kbd> · <kbd>Esc</kbd></span>
          </div>
        </form>

        <!-- 正常态:list item -->
        <div
          v-else
          class="rail-item"
          role="button"
          tabindex="0"
          :class="{ active: isActive({ kind: 'list', listId: lst.id }) }"
          @click="select({ kind: 'list', listId: lst.id })"
          @keyup.enter="select({ kind: 'list', listId: lst.id })"
        >
          <span
            class="list-color-dot"
            :style="{ background: lst.color || DEFAULT_COLOR }"
            aria-hidden="true"
          />
          <span class="rail-label">{{ lst.name }}</span>
          <span class="rail-count mono">{{ lst.task_count }}</span>
          <el-dropdown
            trigger="click"
            placement="bottom-end"
            @click.stop
            @command="
              (cmd: string) =>
                cmd === 'edit' ? startEditList(lst) : removeList(lst)
            "
          >
            <span class="rail-more" @click.stop>···</span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="edit">编辑</el-dropdown-item>
                <el-dropdown-item command="delete" divided
                  >删除</el-dropdown-item
                >
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </template>

      <!-- "未分类" 特殊行(只在有 list_id IS NULL 的任务时显示) -->
      <div
        v-if="
          smartCounts.uncategorized > 0 || isActive({ kind: 'uncategorized' })
        "
        class="rail-item rail-item-muted"
        role="button"
        tabindex="0"
        :class="{ active: isActive({ kind: 'uncategorized' }) }"
        @click="select({ kind: 'uncategorized' })"
        @keyup.enter="select({ kind: 'uncategorized' })"
      >
        <span class="list-color-dot dashed" aria-hidden="true" />
        <span class="rail-label">未分类</span>
        <span class="rail-count mono">{{ smartCounts.uncategorized }}</span>
      </div>
    </div>

    <!-- 侧栏底部:辅助操作(批量导入) -->
    <div class="rail-footer">
      <BulkImportButton
        label="批量导入"
        variant="link"
        template-url="/api/todos/import-template"
        import-url="/api/todos/bulk-import"
        template-filename="todo 批量模板.xlsx"
        @success="emit('lists-changed')"
      />
    </div>
  </aside>
</template>

<style scoped lang="scss">
.todo-rail {
  width: 240px;
  flex-shrink: 0;
  border-right: 1px solid var(--line);
  background: var(--surface-panel);
  position: sticky;
  top: 0;
  align-self: flex-start;
  max-height: 100vh;
  overflow-y: auto;
  padding: 20px 0 24px;

  scrollbar-width: thin;
  &::-webkit-scrollbar {
    width: 6px;
  }
  &::-webkit-scrollbar-thumb {
    background: var(--line);
    border-radius: 3px;
  }
}

.todo-rail.is-embedded {
  position: static;
  width: 100%;
  max-height: none;
  padding: 0;
  border-right: 0;

  .rail-section {
    padding: 0 0 16px;
    border-top: 0;
  }

  .rail-item {
    min-height: 44px;
  }

  .rail-label,
  .rail-section-title {
    font-size: var(--text-base);
  }
}

.rail-section {
  padding: 0 12px 16px;
  & + .rail-section {
    border-top: 1px solid var(--line);
    padding-top: 16px;
  }
}

/* 侧栏底部:辅助操作区(批量导入等) */
.rail-footer {
  padding: 12px;
  border-top: 1px solid var(--line);
  display: flex;
  justify-content: center;
}

.rail-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 8px 10px;

  .rail-section-title {
    font-family: var(--font-sans);
    font-size: 13px;
    letter-spacing: 0.01em;
    color: var(--ink-muted);
    font-weight: 600;
  }

  .rail-section-add {
    background: transparent;
    border: 1px solid var(--line);
    width: 22px;
    height: 22px;
    border-radius: 4px;
    color: var(--ink-muted);
    cursor: pointer;
    font-size: 14px;
    line-height: 1;
    padding: 0;
    transition:
      color 0.12s,
      border-color 0.12s;

    &:hover {
      color: var(--brand-600);
      border-color: var(--brand-600);
    }
  }
}

/* ============================================================
 * inline form — 新建 / 编辑分类公用样式(STYLE.md §3.13)
 * 编辑态原地替换 list item;新建态在分类列表上方
 * ============================================================ */
.rail-form {
  padding: 0 4px 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;

  input {
    width: 100%;
    padding: 8px 10px;
    font-size: 13.5px;
    background: var(--surface-base);
    border: 1px solid var(--line-strong);
    border-radius: var(--radius-md);
    outline: none;
    color: var(--ink-strong);
    font-family: inherit;
    transition:
      border-color 0.12s ease,
      box-shadow 0.12s ease;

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

/* 编辑态:用中性 sunken 背景标记"编辑中",不堆品牌蓝 */
.rail-form-edit {
  background: var(--surface-sunken);
  border-radius: var(--radius-md);
  margin: 0 -4px 4px;
  padding: 10px 8px;
}

.rail-form-color {
  padding: 0 2px;
}

.rail-form-hint {
  font-family: var(--font-sans);
  font-size: 12px;
  letter-spacing: 0.01em;
  color: var(--ink-faint);
  font-weight: 400;
  padding: 0 2px;
  display: flex;
  gap: 8px;
  align-items: center;

  kbd {
    font-family: var(--font-mono);
    font-size: 11px;
    padding: 1px 6px;
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
    background: var(--surface-sunken);
    color: var(--ink-strong);
    letter-spacing: 0;
    font-weight: 600;
  }
}

/* 可点击的 保存/取消 操作行(键盘快捷键仍保留为右侧提示) */
.rail-form-foot {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 2px 2px 0;

  .rail-form-hint {
    margin-left: auto;
    font-size: 11px;
  }
}

.rf-btn {
  flex: 0 0 auto;
  height: 28px;
  padding: 0 14px;
  font-family: var(--font-sans);
  font-size: 13px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  color: var(--ink-muted);
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  cursor: pointer;
  transition:
    color 0.15s ease-out,
    background 0.15s ease-out,
    border-color 0.15s ease-out;

  &:hover {
    color: var(--ink-strong);
    background: color-mix(in srgb, var(--ink-900) 5%, transparent);
  }
}

.rf-btn-primary {
  color: var(--ink-0);
  background: var(--brand-600);
  border-color: var(--brand-600);

  &:hover {
    color: var(--ink-0);
    background: color-mix(in srgb, var(--brand-600) 86%, black);
    border-color: color-mix(in srgb, var(--brand-600) 86%, black);
  }
}

.rail-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  color: var(--ink-strong);
  position: relative;
  transition: background 0.12s ease-out;
  user-select: none;

  &:hover {
    background: var(--surface-sunken);

    .rail-more {
      opacity: 1;
    }
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: -2px;
  }

  .list-color-dot {
    flex-shrink: 0;
    width: 8px;
    height: 8px;
    border-radius: 50%;

    /* dashed 状态 — 未分类专用 */
    &.dashed {
      background: transparent !important;
      border: 1px dashed var(--ink-faint);
    }
  }

  .rail-label {
    flex: 1;
    font-size: 13.5px;
    font-weight: 500;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .rail-count {
    font-size: 11px;
    color: var(--ink-faint);
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
    letter-spacing: 0.06em;
    min-width: 18px;
    text-align: right;
  }

  .rail-more {
    opacity: 0;
    font-size: 14px;
    color: var(--ink-muted);
    padding: 0 4px;
    line-height: 1;
    transition: opacity 0.12s;
    cursor: pointer;

    &:hover {
      color: var(--ink-strong);
    }
  }

  /* —— active 选中态:左 3px 品牌竖条 + color-mix 整格染色 —— */
  &.active {
    background: color-mix(in srgb, var(--brand-600) 10%, transparent);
    color: var(--brand-600);

    .rail-label {
      font-weight: 600;
    }
    .rail-count {
      color: var(--brand-600);
    }
    &::before {
      content: "";
      position: absolute;
      left: -12px;
      top: 6px;
      bottom: 6px;
      width: 3px;
      background: var(--brand-600);
      border-radius: 0 2px 2px 0;
    }
  }

  /* —— 变体 —— */
  &.rail-item-danger {
    .rail-label,
    .rail-count {
      color: var(--danger);
    }
    &.active {
      background: color-mix(in srgb, var(--danger) 10%, transparent);
      .rail-label,
      .rail-count {
        color: var(--danger);
      }
      &::before {
        background: var(--danger);
      }
    }
  }

  &.rail-item-muted {
    .rail-label {
      color: var(--ink-muted);
    }
  }
}

/* 在窄屏(手机)下侧栏自动收起 — 让父组件用 media query 控制 */
@media (max-width: 720px) {
  .todo-rail {
    width: 200px;
  }
}
</style>
