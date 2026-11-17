<script setup lang="ts">
/**
 * 事实列表 · 质感光影(方案 B) · STYLE.md §5.2「只读资料用事实列表,不用禁用表单冒充查看页」/ §5.6
 *   <FactList>
 *     <FactItem label="部门">运营三部</FactItem>
 *     <FactItem label="店铺权限"><span class="…">未分配店铺</span></FactItem>
 *   </FactList>
 * 左列灰色标签、右列正文,值很长时在右列内折行。
 */
defineOptions({ name: "FactList" });
</script>

<template>
  <dl class="portal-facts"><slot /></dl>
</template>

<style scoped lang="scss">
.portal-facts {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 12px 16px;
  margin: 0;
}
</style>
