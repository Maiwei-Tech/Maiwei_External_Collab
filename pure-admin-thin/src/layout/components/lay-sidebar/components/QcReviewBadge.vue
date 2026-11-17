<script setup lang="ts">
import { useWarehouseConfirmationCount } from "./useWarehouseConfirmationCount";

// 「仓库确认」行尾显示本人新品与异常待处理总数，提示中保留两类明细。
const { count, productCount, exceptionCount } = useWarehouseConfirmationCount();
</script>

<template>
  <b
    v-if="count > 0"
    class="qc-review-count"
    :title="`待处理共 ${count} 项（新品 ${productCount} 项，异常 ${exceptionCount} 项）`"
    :aria-label="`待处理共 ${count} 项（新品 ${productCount} 项，异常 ${exceptionCount} 项）`"
    >{{ count > 99 ? "99+" : count }}</b
  >
</template>

<style scoped>
/* 用 <b> 不用 span / div:侧栏样式把菜单项里的 span / div 一律钉成整行高
   (sidebar.scss 飞出面板那段 `.el-menu-item span { height: 36px !important }`),会把计数撑成竖条 */
.qc-review-count {
  flex: none;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  margin-left: 8px;
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  line-height: 18px;
  color: var(--ink-0);
  text-align: center;
  pointer-events: none;
  background: var(--danger);
  border-radius: var(--radius-pill);
}

/* 选中的那一行底是实心品牌蓝:计数改成白底蓝字,不再红压蓝 */
:global(.el-menu-item.is-active .qc-review-count) {
  color: var(--brand-700);
  background: var(--ink-0);
}
</style>
