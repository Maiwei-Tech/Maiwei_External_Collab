<script setup lang="ts">
/**
 * 批量操作条 · 质感光影(方案 B) · STYLE.md §5.6
 * 勾选后**原地替换**工具条(外面包 <Transition name="motion-swap" mode="out-in">,动效件 ⑤),
 * 不在列表上方插一行。三段:左「已选 N 人」、中间操作(窄了就折行)、右「取消选择」——
 * 两端固定,按钮再多也不会把计数和取消挤到单独一行;条本身窄于 520px(手机、窄栏)时,
 * 计数和「取消选择」占第一行,按钮整行放第二行,不在窄窄的中间栏里叠成四五行。
 * 操作按钮用 el-button size="small" + studio-ghost / studio-danger。
 */
defineOptions({ name: "SelectionBar" });

withDefaults(
  defineProps<{
    count: number;
    /** 计数单位:人 / 项 / 条 */
    unit?: string;
  }>(),
  { unit: "项" }
);

const emit = defineEmits<{ clear: [] }>();
</script>

<template>
  <div class="portal-selbar-wrap">
    <div class="portal-selbar" role="toolbar" aria-label="批量操作">
      <span class="psb-count">
        已选<b>{{ count }}</b
        >{{ unit }}
      </span>
      <span class="psb-actions"><slot /></span>
      <button type="button" class="psb-clear" @click="emit('clear')">
        取消选择
      </button>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* 按条自己的宽度换排法(容器查询),不看屏幕宽:三栏布局里的中栏在大屏上也可能很窄 */
.portal-selbar-wrap {
  width: 100%;
  container-type: inline-size;
}

.portal-selbar {
  display: grid;
  grid-template-areas: "count actions clear";
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 6px 12px;
  align-items: center;
}

@container (width < 520px) {
  .portal-selbar {
    grid-template-areas:
      "count clear"
      "actions actions";
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 8px 12px;
  }
}

.psb-count {
  grid-area: count;
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-strong);
  white-space: nowrap;

  b {
    margin: 0 3px;
    font-family: var(--font-mono);
    font-size: var(--text-base);
    font-variant-numeric: tabular-nums;
    color: var(--brand-ink);
  }
}

.psb-actions {
  display: flex;
  flex-wrap: wrap;
  grid-area: actions;
  gap: 6px;
  min-width: 0;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}

.psb-clear {
  grid-area: clear;
  padding: 2px 0;
  font-family: inherit;
  font-size: var(--text-reading);
  font-weight: 500;
  color: var(--ink-muted);
  white-space: nowrap;
  cursor: pointer;
  background: none;
  border: 0;
  transition: color var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-strong);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}
</style>
