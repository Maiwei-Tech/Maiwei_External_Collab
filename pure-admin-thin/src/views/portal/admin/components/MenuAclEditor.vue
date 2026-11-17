<script setup lang="ts">
/**
 * 单个菜单 key 的授权编辑器 —— 显示设置 + 部门树 + 单独员工 + 实际生效预览。
 * 模块本身和子页用的是同一套编辑逻辑,所以抽出来复用(子页在 drawer 里编辑)。
 *
 * 四个可改字段走 v-model 显式双向绑定,不直接改父组件传下来的对象:
 * 保存由父组件负责,这里只负责编辑。
 */
import { computed, ref } from "vue";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import EmptyState from "@/components/portal/EmptyState.vue";
import UserPicker from "@/components/UserPicker/index.vue";

defineOptions({ name: "MenuAclEditor" });

const IconSearch = useRenderIcon("ph/magnifying-glass");

export interface DeptNode {
  id: number;
  name: string;
  parent_id: number | null;
  children?: DeptNode[];
}
export interface UserOpt {
  id: number;
  username: string;
  full_name: string | null;
  department: { id: number; name: string } | null;
}

const props = withDefaults(
  defineProps<{
    deptTree: DeptNode[];
    users: UserOpt[];
    defaultLabel: string;
    /** 固定对全员可见的菜单只能改显示设置,不接受部门/员工 ACL */
    aclEditable?: boolean;
  }>(),
  { aclEditable: true }
);

const displayLabel = defineModel<string>("displayLabel", { required: true });
const sort = defineModel<number>("sort", { required: true });
const icon = defineModel<string>("icon", { required: true });
const departmentIds = defineModel<number[]>("departmentIds", {
  required: true
});
const userIds = defineModel<number[]>("userIds", { required: true });

interface FlatDept {
  id: number;
  name: string;
  depth: number;
  hasChildren: boolean;
  parentChain: number[];
  descendantIds: number[];
}

const deptIndex = computed<Map<number, FlatDept>>(() => {
  const map = new Map<number, FlatDept>();
  const walk = (nodes: DeptNode[], depth: number, parents: number[]) => {
    for (const n of nodes) {
      const desc: number[] = [];
      const collect = (children?: DeptNode[]) => {
        if (!children) return;
        for (const c of children) {
          desc.push(c.id);
          collect(c.children);
        }
      };
      collect(n.children);
      map.set(n.id, {
        id: n.id,
        name: n.name,
        depth,
        hasChildren: !!n.children?.length,
        parentChain: [...parents],
        descendantIds: desc
      });
      if (n.children?.length) walk(n.children, depth + 1, [...parents, n.id]);
    }
  };
  walk(props.deptTree, 0, []);
  return map;
});

const collapsed = ref<Set<number>>(new Set());
function toggleCollapse(id: number) {
  const next = new Set(collapsed.value);
  next.has(id) ? next.delete(id) : next.add(id);
  collapsed.value = next;
}
const keyword = ref("");

const visibleRows = computed<FlatDept[]>(() => {
  const kw = keyword.value.trim().toLowerCase();
  const all = [...deptIndex.value.values()];
  if (!kw) {
    return all.filter(d => !d.parentChain.some(p => collapsed.value.has(p)));
  }
  const hit = new Set<number>();
  for (const d of all) {
    if (d.name.toLowerCase().includes(kw)) {
      hit.add(d.id);
      d.parentChain.forEach(p => hit.add(p));
    }
  }
  return all.filter(d => hit.has(d.id));
});

function checkState(id: number): "none" | "some" | "all" {
  const set = new Set(departmentIds.value || []);
  const node = deptIndex.value.get(id);
  if (!node) return "none";
  const self = set.has(id);
  if (!node.hasChildren) return self ? "all" : "none";
  const checked = node.descendantIds.filter(d => set.has(d)).length;
  if (self && checked === node.descendantIds.length) return "all";
  if (self || checked > 0) return "some";
  return "none";
}

function toggleDept(id: number) {
  const node = deptIndex.value.get(id);
  if (!node) return;
  const set = new Set(departmentIds.value || []);
  const targets = [id, ...node.descendantIds];
  if (checkState(id) === "all") targets.forEach(t => set.delete(t));
  else targets.forEach(t => set.add(t));
  departmentIds.value = [...set];
}

function selectVisible() {
  const set = new Set(departmentIds.value || []);
  visibleRows.value.forEach(d => set.add(d.id));
  departmentIds.value = [...set];
}
function clearVisible() {
  const ids = new Set(visibleRows.value.map(d => d.id));
  departmentIds.value = (departmentIds.value || []).filter(x => !ids.has(x));
}
function expandAll() {
  collapsed.value = new Set();
}
function collapseAll() {
  collapsed.value = new Set(
    [...deptIndex.value.values()].filter(d => d.hasChildren).map(d => d.id)
  );
}

function countBadge(id: number): string {
  const node = deptIndex.value.get(id);
  if (!node?.hasChildren) return "";
  const set = new Set(departmentIds.value || []);
  const total = node.descendantIds.length + 1;
  const checked =
    node.descendantIds.filter(d => set.has(d)).length + (set.has(id) ? 1 : 0);
  return `${checked}/${total}`;
}

function userById(id: number) {
  return props.users.find(u => u.id === id);
}
function userLabel(u: UserOpt): string {
  return u.full_name ? `${u.full_name} · ${u.username}` : u.username;
}

const effectiveUsers = computed<UserOpt[]>(() => {
  const set = new Set<number>(userIds.value || []);
  for (const u of props.users) {
    if (u.department && departmentIds.value?.includes(u.department.id)) {
      set.add(u.id);
    }
  }
  return [...set].map(id => userById(id)).filter(Boolean) as UserOpt[];
});
</script>

<template>
  <div class="acl-editor">
    <section class="ae-sec">
      <h3 class="ae-title">显示设置</h3>
      <div class="ae-display">
        <label class="ae-field">
          <span class="ae-label">显示名称</span>
          <el-input
            v-model="displayLabel"
            :placeholder="defaultLabel"
            clearable
          />
        </label>
        <label class="ae-field ae-field-icon">
          <span class="ae-label">图标</span>
          <IconField v-model="icon" />
        </label>
        <label class="ae-field ae-field-sort">
          <span class="ae-label">排序</span>
          <el-input-number
            v-model="sort"
            :min="1"
            :max="9999"
            :step="5"
            controls-position="right"
          />
        </label>
      </div>
      <p class="ae-hint">
        留空使用默认名称「{{
          defaultLabel
        }}」。数字越小越靠前。图标留空则跟随系统默认图标；侧栏图标颜色跟随菜单选中状态，这里选的配色不会在侧栏生效。
      </p>
    </section>

    <section v-if="aclEditable" class="ae-sec">
      <h3 class="ae-title">
        可见部门
        <span class="ae-count">
          已选 <b>{{ departmentIds?.length || 0 }}</b> / {{ deptIndex.size }}
        </span>
      </h3>

      <div class="ae-tools">
        <el-input
          v-model="keyword"
          class="ae-search"
          :prefix-icon="IconSearch"
          placeholder="搜索部门"
        />
        <div class="ae-tool-btns">
          <el-button class="studio-ghost" @click="selectVisible">
            全选{{ keyword ? "匹配项" : "" }}
          </el-button>
          <el-button class="studio-ghost" @click="clearVisible">
            清空{{ keyword ? "匹配项" : "" }}
          </el-button>
          <el-button class="studio-ghost" @click="expandAll">展开</el-button>
          <el-button class="studio-ghost" @click="collapseAll">折叠</el-button>
        </div>
      </div>

      <div v-if="visibleRows.length" class="ae-tree">
        <div
          v-for="d in visibleRows"
          :key="d.id"
          class="ae-row"
          :class="'state-' + checkState(d.id)"
          :style="{ '--depth': d.depth }"
          @click="toggleDept(d.id)"
        >
          <button
            v-if="d.hasChildren && !keyword"
            class="ae-caret"
            type="button"
            :title="collapsed.has(d.id) ? '展开' : '折叠'"
            :aria-label="`${collapsed.has(d.id) ? '展开' : '折叠'}「${d.name}」`"
            :aria-expanded="!collapsed.has(d.id)"
            @click.stop="toggleCollapse(d.id)"
          >
            <IconifyIconOffline
              :icon="collapsed.has(d.id) ? 'ph/caret-right' : 'ph/caret-down'"
            />
          </button>
          <span v-else class="ae-caret-blank" aria-hidden="true" />

          <!-- 半选 = 本部门或部分下级部门勾上了;点勾选框和点整行效果相同 -->
          <el-checkbox
            :model-value="checkState(d.id) === 'all'"
            :indeterminate="checkState(d.id) === 'some'"
            :aria-label="`勾选「${d.name}」`"
            @click.stop
            @change="toggleDept(d.id)"
          />

          <span class="ae-name">{{ d.name }}</span>
          <span v-if="d.hasChildren" class="ae-badge">
            {{ countBadge(d.id) }}
          </span>
        </div>
      </div>
      <div v-else class="ae-tree-empty">
        <EmptyState
          size="compact"
          icon="ph/magnifying-glass"
          title="没有匹配的部门"
        />
      </div>

      <p class="ae-hint">
        勾父部门会连同所有子部门一起选上，部分选中时父部门显示半选。
      </p>
    </section>

    <section v-if="aclEditable" class="ae-sec">
      <h3 class="ae-title">
        单独员工
        <span class="ae-count"
          ><b>{{ userIds?.length || 0 }}</b> 人</span
        >
      </h3>

      <UserPicker
        v-model="userIds"
        :users="users"
        title=""
        placeholder="添加员工（本人不在上述部门时用）"
      />
    </section>

    <section v-if="aclEditable && effectiveUsers.length" class="ae-sec">
      <h3 class="ae-title">
        实际生效
        <span class="ae-count"
          ><b>{{ effectiveUsers.length }}</b> 人</span
        >
      </h3>
      <div class="ae-chips">
        <span
          v-for="u in effectiveUsers.slice(0, 40)"
          :key="u.id"
          class="ae-chip"
          :title="userLabel(u)"
        >
          {{ u.full_name || u.username }}
        </span>
        <span v-if="effectiveUsers.length > 40" class="ae-more">
          还有 {{ effectiveUsers.length - 40 }} 人
        </span>
      </div>
    </section>
  </div>
</template>

<style scoped lang="scss">
/* 授权编辑器:几段细线分开的表单段(STYLE.md §5.2),模块详情和子页浮动面板共用 */
.acl-editor {
  display: grid;
  gap: 16px;
}

.ae-sec {
  display: grid;
  gap: 10px;
  min-width: 0;
}

.ae-sec + .ae-sec {
  padding-top: 16px;
  border-top: 1px solid color-mix(in srgb, var(--line) 80%, transparent);
}

.ae-title {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: baseline;
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--ink-strong);
}

.ae-count {
  font-size: var(--text-sm);
  font-weight: 400;
  color: var(--ink-muted);

  b {
    font-family: var(--font-mono);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }
}

.ae-display {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.ae-field {
  display: flex;
  flex: 1 1 220px;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.ae-field-icon {
  flex: 0 0 auto;
}

.ae-field-sort {
  flex: 0 0 140px;

  /* el-input-number 默认宽 150px,比这一栏宽,会伸出卡片内边距 */
  :deep(.el-input-number) {
    width: 100%;
  }
}

.ae-label {
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.ae-hint {
  margin: 0;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);
}

/* ---------- 可见部门 ---------- */
.ae-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.ae-search {
  flex: 1 1 180px;
  min-width: 0;
}

.ae-tool-btns {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.ae-tree {
  max-height: 300px;
  overflow-y: auto;
  border: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
  border-radius: var(--radius-card);
}

.ae-tree-empty {
  border: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
  border-radius: var(--radius-card);
}

.ae-row {
  display: flex;
  gap: 8px;
  align-items: center;
  min-height: 38px;
  padding: 4px 12px 4px calc(12px + var(--depth) * 18px);
  font-size: var(--text-reading);
  color: var(--ink-body);
  cursor: pointer;
  transition: background-color var(--motion-fast) var(--ease-out);

  & + & {
    border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
  }

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 4%, transparent);
  }

  &.state-all,
  &.state-some {
    color: var(--ink-strong);
  }

  :deep(.el-checkbox) {
    height: auto;
    margin-right: 0;
  }
}

.ae-caret,
.ae-caret-blank {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  color: var(--ink-muted);
  background: none;
  border: none;

  :deep(svg) {
    width: 14px;
    height: 14px;
  }
}

.ae-caret {
  cursor: pointer;
  border-radius: var(--radius-control);
  transition:
    color var(--motion-fast) var(--ease-out),
    background-color var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 1px;
  }
}

.ae-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ae-badge {
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
  color: var(--ink-muted);
}

/* ---------- 单独员工 / 实际生效 ---------- */

.ae-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.ae-chip {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  padding: 2px 8px;
  font-size: var(--text-sm);
  color: var(--ink-body);
  white-space: nowrap;
  background: var(--surface-sunken);
  border: 1px solid color-mix(in srgb, var(--line) 90%, transparent);
  border-radius: var(--radius-control);
}

.ae-more {
  display: inline-flex;
  align-items: center;
  padding: 2px 4px;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}
</style>
