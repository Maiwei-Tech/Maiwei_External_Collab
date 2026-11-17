<script setup lang="ts">
/**
 * 路径 · 质感光影(方案 B) · STYLE.md §5.6
 * 一串层级名字用灰色斜杠连起来,比如部门路径「迈为科技 / 供应链 / 采购组」。
 *
 *   <PathTrail :segs="['迈为科技', '供应链', '采购组']" leaf />   最后一段加粗(当前对象)
 *   <PathTrail :segs="['迈为科技', '供应链']" />                  只列上级,末尾留一个「/」,下面紧跟标题
 *
 * 只是显示,不可点;要当导航用请换面包屑。
 */
defineOptions({ name: "PathTrail" });

withDefaults(
  defineProps<{
    segs: string[];
    /** 最后一段是当前对象:加粗,后面不再跟「/」 */
    leaf?: boolean;
  }>(),
  { leaf: false }
);
</script>

<template>
  <span class="portal-path">
    <template v-for="(s, i) in segs" :key="i">
      <span :class="{ 'ppt-leaf': leaf && i === segs.length - 1 }">{{
        s
      }}</span>
      <span
        v-if="i < segs.length - 1 || !leaf"
        class="ppt-sep"
        aria-hidden="true"
        >/</span
      >
    </template>
  </span>
</template>

<style scoped lang="scss">
.portal-path {
  display: flex;
  flex-wrap: wrap;
  gap: 2px 6px;
  align-items: center;
  min-width: 0;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.ppt-sep {
  color: var(--ink-ghost);
}

.ppt-leaf {
  font-weight: 600;
  color: var(--ink-strong);
}
</style>
