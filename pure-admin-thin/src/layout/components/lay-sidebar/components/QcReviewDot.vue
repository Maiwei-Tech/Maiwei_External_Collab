<script setup lang="ts">
import { useWarehouseConfirmationCount } from "./useWarehouseConfirmationCount";

// 运营工作台父组红点与「仓库确认」行尾共用本人新品、异常的待处理总数。
const { count, productCount, exceptionCount } = useWarehouseConfirmationCount();
</script>

<template>
  <i
    v-if="count > 0"
    class="qc-review-dot"
    :title="`仓库确认：待处理共 ${count} 项（新品 ${productCount} 项，异常 ${exceptionCount} 项）`"
    :aria-label="`仓库确认：待处理共 ${count} 项（新品 ${productCount} 项，异常 ${exceptionCount} 项）`"
  />
</template>

<style scoped>
/* 挂在 .sub-menu-icon(position: relative)右上角。用 <i> 不用 span / div:
   侧栏样式把菜单里的 span / div 一律钉成整行高(sidebar.scss),会把点撑成竖条 */
.qc-review-dot {
  position: absolute;
  top: -2px;
  right: -4px;
  width: 9px;
  height: 9px;
  pointer-events: none;
  background: var(--danger);
  border-radius: var(--radius-pill);
  outline: 2px solid var(--surface-panel);
}
</style>
