<script setup lang="ts">
/**
 * UserPicker — 「单独指定员工」多选:已选的人排成中性标签(可单个移除),下面一个可搜索的下拉加人。
 *
 * 用法:
 *   <UserPicker v-model="form.user_ids" :users="allUsers" />
 *
 * 复用方:菜单权限(MenuAclEditor 的「单独员工」)等需要按个人授权的表单。
 * 视觉按 STYLE.md 质感光影:标签中性色、不用品牌蓝;阅读文字 ≥13.5px;移除按钮带 aria-label。
 * 外面要分段线、上下间距由调用方给,组件自己不画边框。
 */
import { computed, ref } from "vue";

export interface UserOpt {
  id: number;
  username: string;
  full_name: string | null;
  department?: { id: number; name: string } | null;
}

const props = withDefaults(
  defineProps<{
    modelValue: number[];
    users: UserOpt[];
    /** 段标题;传空字符串则不画标题行(调用方自己有标题和计数时) */
    title?: string;
    /** 下拉占位文案 */
    placeholder?: string;
    /** 下方说明,空字符串不显示 */
    hint?: string;
    /** 一个人都没选时的说明 */
    emptyText?: string;
  }>(),
  {
    title: "单独员工",
    placeholder: "添加员工",
    hint: "",
    emptyText: "没有单独指定的员工"
  }
);

const emit = defineEmits<{
  (e: "update:modelValue", v: number[]): void;
}>();

const selected = computed<number[]>({
  get: () => props.modelValue || [],
  set: (v: number[]) => emit("update:modelValue", v)
});

function nameOf(id: number): string {
  const u = props.users.find(x => x.id === id);
  return u ? u.full_name || u.username : `#${id}`;
}

function userLabel(u: UserOpt): string {
  return u.full_name ? `${u.full_name} · ${u.username}` : u.username;
}

function removeUser(id: number) {
  selected.value = selected.value.filter(x => x !== id);
}

// 自己接管搜索:为了知道「正在输入」,好把输入框里的灰字「添加员工」藏起来。
// 匹配规则和 el-select 默认一样:选项文字(姓名 · 账号)里包含输入,不分大小写
const query = ref("");
const shownUsers = computed(() => {
  const q = query.value.trim().toLowerCase();
  return q
    ? props.users.filter(u => userLabel(u).toLowerCase().includes(q))
    : props.users;
});
function onFilter(q: string) {
  query.value = q;
}
function onVisibleChange(open: boolean) {
  if (!open) query.value = "";
}
</script>

<template>
  <section class="up">
    <h3 v-if="title" class="up-title">
      {{ title }}
      <span class="up-count"
        ><b>{{ selected.length }}</b> 人</span
      >
    </h3>

    <div v-if="selected.length" class="up-chips">
      <span v-for="uid in selected" :key="uid" class="up-chip">
        {{ nameOf(uid) }}
        <button
          class="up-chip-x"
          type="button"
          :aria-label="`移除 ${nameOf(uid)}`"
          @click="removeUser(uid)"
        >
          <IconifyIconOffline icon="ph/x" />
        </button>
      </span>
    </div>
    <p v-else class="up-empty">{{ emptyText }}</p>

    <!-- 已选的人只在上面那排标签里出现一次;输入框里不再重复一遍人名,
         有人时也照样显示「添加员工」,下拉里打勾、可连续勾多个 -->
    <el-select
      v-model="selected"
      multiple
      filterable
      :filter-method="onFilter"
      :placeholder="placeholder"
      class="up-select"
      @visible-change="onVisibleChange"
    >
      <template #prefix>
        <IconifyIconOffline icon="ri/user-add-line" class="up-select-icon" />
      </template>
      <!-- 用 v-show 不用 v-if:插槽渲染成空时 Element 会退回默认,把人名标签又画一遍 -->
      <template #tag>
        <span v-show="selected.length && !query" class="up-select-hint">{{
          placeholder
        }}</span>
      </template>
      <el-option
        v-for="u in shownUsers"
        :key="u.id"
        :label="userLabel(u)"
        :value="u.id"
      >
        <div class="up-option">
          <span>{{ u.full_name || u.username }}</span>
          <span class="up-option-dept">{{
            u.department?.name || "未分配部门"
          }}</span>
        </div>
      </el-option>
    </el-select>

    <p v-if="hint" class="up-hint">{{ hint }}</p>
  </section>
</template>

<style scoped lang="scss">
.up {
  display: grid;
  gap: 10px;
  min-width: 0;
}

.up-title {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: baseline;
  justify-content: space-between;
  margin: 0;
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-strong);
}

.up-count {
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

.up-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.up-chip {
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

.up-chip-x {
  display: inline-grid;
  place-items: center;
  width: 18px;
  height: 18px;
  padding: 0;
  margin-right: -4px;
  color: var(--ink-muted);
  cursor: pointer;
  background: none;
  border: 0;
  border-radius: var(--radius-control);
  transition: color var(--motion-fast) var(--ease-out);

  :deep(svg) {
    width: 12px;
    height: 12px;
  }

  &:hover {
    color: var(--danger-ink);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 1px;
  }
}

.up-empty,
.up-hint {
  margin: 0;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);
}

.up-select {
  width: 100%;
}

.up-select-icon {
  width: 16px;
  height: 16px;
  color: var(--ink-muted);
}

.up-select-hint {
  font-size: var(--text-reading);
  color: var(--el-text-color-placeholder);
  white-space: nowrap;
}

.up-option {
  display: flex;
  gap: 12px;
  justify-content: space-between;
}

.up-option-dept {
  /* 已选项右侧有 Element 的勾号,留出空隙别贴上 */
  margin-right: 10px;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}
</style>
