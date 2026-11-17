<script setup lang="ts">
/**
 * 部门树 · 质感光影(方案 B) · STYLE.md §5.6
 * 员工管理(按部门筛员工)和部门管理(选部门看详情)共用的那部分:搜索部门、单选当前部门、
 * 选中行用选中样式(淡蓝底 + 左 2px 蓝条)、每行右侧一个数字、默认展开到第一层部门。
 *
 *   <DeptTree v-model="deptId" :data="tree" :count="n => memberCount(n.id)" all-label="全部" :all-count="30" />
 *
 * - v-model:选中的部门 id;传 allLabel 时顶上多一行「全部」,选它 = null。
 * - count:每行右侧的数字,返回 undefined 就不显示。
 * - expandDepth:默认展开几层;顶层只有一个节点(公司)时它不算一层。
 * - 插槽 #extra="{ data }":数字前的附加信息(如组长数);#action="{ data }":悬停才出现的操作(如 + 新建子部门)。
 * 底层是 el-tree,展开收起动画和键盘操作沿用 Element。
 */
import { computed, nextTick, ref, watch } from "vue";

defineOptions({ name: "DeptTree" });

interface DeptNode {
  id: number;
  name: string;
  children?: DeptNode[];
  [key: string]: any;
}

const props = withDefaults(
  defineProps<{
    data: DeptNode[];
    allLabel?: string;
    allCount?: number;
    count?: (node: DeptNode) => number | string | undefined;
    searchable?: boolean;
    searchPlaceholder?: string;
    expandDepth?: number;
  }>(),
  { searchable: true, searchPlaceholder: "搜索部门", expandDepth: 1 }
);

const model = defineModel<number | null>({ default: null });
const emit = defineEmits<{ select: [node: DeptNode | null] }>();

const treeRef = ref<any>();
const keyword = ref("");
watch(keyword, v => treeRef.value?.filter(v));
// 部门增删改后外面会重新拉整棵树,搜索词还在就重新过滤一次
watch(
  () => props.data,
  () => nextTick(() => keyword.value && treeRef.value?.filter(keyword.value))
);

function filterNode(value: string, node: DeptNode) {
  if (!value) return true;
  return (node.name || "").toLowerCase().includes(value.toLowerCase());
}

const expandedKeys = computed(() => {
  const keys: number[] = [];
  // 顶层只有一个节点(公司)时它不算一层,否则 expandDepth=1 只能看到「公司」下面几个大组
  const lone = props.data.length === 1;
  const walk = (nodes: DeptNode[], depth: number) => {
    for (const n of nodes) {
      if (!n.children?.length) continue;
      if (depth < props.expandDepth) {
        keys.push(n.id);
        walk(n.children, depth + 1);
      }
    }
  };
  walk(props.data, lone ? -1 : 0);
  return keys;
});

// el-tree 的「当前行」跟着 v-model 走:外面把它改回 null(点「全部」)时要清掉高亮。
// 外面直接改选中(?focus= 跳进来、点详情里的下级部门)时,setCurrentKey 会展开上级,
// 等展开动画走完再把当前行滚进视野;点树本身时那一行已经看得见,nearest 不会动。
const rootRef = ref<HTMLElement>();
watch(model, id =>
  nextTick(() => {
    treeRef.value?.setCurrentKey(id ?? null);
    if (id == null) return;
    setTimeout(() => {
      rootRef.value
        ?.querySelector(".el-tree-node.is-current > .el-tree-node__content")
        ?.scrollIntoView({ block: "nearest" });
    }, 320);
  })
);

function pick(node: DeptNode | null) {
  model.value = node?.id ?? null;
  emit("select", node);
}
</script>

<template>
  <div ref="rootRef" class="portal-dept-tree">
    <div v-if="searchable" class="pdt-search">
      <el-input v-model="keyword" :placeholder="searchPlaceholder" clearable>
        <template #prefix>
          <IconifyIconOffline icon="ph/magnifying-glass" />
        </template>
      </el-input>
    </div>

    <button
      v-if="allLabel"
      type="button"
      :class="['pdt-all', { active: model == null }]"
      @click="pick(null)"
    >
      <span class="pdt-name">{{ allLabel }}</span>
      <span v-if="allCount !== undefined" class="pdt-count">{{
        allCount
      }}</span>
    </button>

    <el-tree
      ref="treeRef"
      :data="data"
      :props="{ label: 'name', children: 'children' }"
      node-key="id"
      :expand-on-click-node="false"
      :filter-node-method="filterNode"
      :default-expanded-keys="expandedKeys"
      :current-node-key="model ?? undefined"
      highlight-current
      class="pdt-tree"
      @node-click="(node: DeptNode) => pick(node)"
    >
      <template #default="{ data: node }">
        <span class="pdt-node">
          <span class="pdt-name">{{ node.name }}</span>
          <span class="pdt-meta">
            <slot name="extra" :data="node" />
            <span v-if="count && count(node) !== undefined" class="pdt-count">{{
              count(node)
            }}</span>
          </span>
          <span v-if="$slots.action" class="pdt-action" @click.stop>
            <slot name="action" :data="node" />
          </span>
        </span>
      </template>
    </el-tree>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.portal-dept-tree {
  min-width: 0;
}

.pdt-search {
  padding: 0 12px 10px;
}

/* 「全部」和树节点同一行高、同一种选中样式 */
.pdt-all {
  display: flex;
  gap: 8px;
  align-items: center;
  width: 100%;
  height: 34px;

  /* 24px = el-tree 一级节点展开箭头的宽度,让「全部」和一级部门名左对齐 */
  padding: 0 12px 0 24px;
  font-family: inherit;
  font-size: var(--text-reading);
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
  background: none;
  border: 0;
  transition: background-color var(--motion-fast) var(--ease-out);

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 4%, transparent);
  }

  &.active {
    @include studio.row-active;

    font-weight: 600;
    color: var(--ink-strong);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: -2px;
  }
}

.pdt-tree {
  --el-tree-node-hover-bg-color: color-mix(
    in srgb,
    var(--brand-600) 4%,
    transparent
  );

  font-size: var(--text-reading);
  color: var(--ink-body);
  background: transparent;

  :deep(.el-tree-node__content) {
    height: 34px;
    padding-right: 12px;
    transition: background-color var(--motion-fast) var(--ease-out);
  }

  :deep(.el-tree-node__expand-icon) {
    color: var(--ink-faint);
  }

  :deep(.el-tree-node__expand-icon.is-leaf) {
    color: transparent;
  }
}

/* 选中行:和列表的选中行同一种样式(STYLE.md §4.2) */
.pdt-tree.el-tree--highlight-current
  :deep(.el-tree-node.is-current > .el-tree-node__content) {
  @include studio.row-active;

  font-weight: 600;
  color: var(--ink-strong);
}

.pdt-node {
  display: flex;
  flex: 1;
  gap: 8px;
  align-items: center;
  min-width: 0;
}

.pdt-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pdt-meta {
  display: inline-flex;
  flex: none;
  gap: 8px;
  align-items: center;
}

.pdt-count {
  margin-left: auto;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  color: var(--ink-faint);
}

/* 悬停才出现的操作;键盘聚焦进来也出现 */
.pdt-action {
  display: inline-flex;
  flex: none;
  opacity: 0;
  transition: opacity var(--motion-fast) var(--ease-out);
}

:deep(.el-tree-node__content:hover) .pdt-action,
.pdt-action:focus-within {
  opacity: 1;
}
</style>
