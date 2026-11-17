<script setup lang="ts">
/**
 * 统一页头 · 质感光影(方案 B) · STYLE.md §5.6
 * 浅渐变外壳 + 可选 38px 图标徽章 + 标题 / 灰副标题(左) + 操作槽(右,默认插槽)。
 * ⚠️ 内部类名(portal-page-header / pph-*)有十几个页面用 :deep 覆盖,改样式别改名。
 */
defineOptions({ name: "PageHeader" });

defineProps<{
  title: string;
  /** 灰色副标题,补充说明当前页范围/口径 */
  subtitle?: string;
  /** 标题左侧的图标徽章:离线 iconify token,斜杠写法且须已注册 */
  icon?: string;
  /** 独立业务页可使用h1；默认保持既有页面h2语义。 */
  headingTag?: "h1" | "h2";
}>();
</script>

<template>
  <div class="portal-page-header">
    <span v-if="icon" class="pph-mark" aria-hidden="true">
      <IconifyIconOffline :icon="icon" />
    </span>
    <div class="pph-titles">
      <component :is="headingTag || 'h2'" class="pph-title">{{
        title
      }}</component>
      <span v-if="subtitle" class="pph-sub">{{ subtitle }}</span>
    </div>
    <div v-if="$slots.default" class="pph-actions">
      <slot />
    </div>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.portal-page-header {
  @include studio.nav-shell;

  flex-wrap: wrap;
  gap: 10px 16px;
  margin-bottom: 16px;
  box-shadow:
    inset 0 1px 0 var(--studio-topline),
    var(--studio-soft-shadow);
}

.pph-mark {
  @include studio.title-mark;

  flex: none;

  :deep(svg) {
    width: 20px;
    height: 20px;
  }
}

.pph-titles {
  display: flex;

  /* 基准给 14em 而不是 auto:auto 按整行文字宽度参与换行,窄屏会把标题挤到图标下一行 */
  flex: 1 1 14em;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: baseline;
  min-width: 0;
}

.pph-title {
  margin: 0;
  font-family: var(--font-sans);
  font-size: var(--text-lg);
  font-weight: 700;
  line-height: 1.3;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
}

.pph-sub {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.pph-actions {
  display: inline-flex;
  flex-shrink: 0;
  gap: 8px;
  align-items: center;
  margin-left: auto;
}

@media (width <= 640px) {
  .portal-page-header {
    padding: 10px 12px;
  }

  .pph-title {
    font-size: 17px;
  }
}
</style>
