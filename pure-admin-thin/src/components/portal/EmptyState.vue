<script setup lang="ts">
/**
 * 统一空态 · 质感光影(方案 B) · STYLE.md §5.6
 * 图标徽章 + 主文案 + 可选次级说明 + 可选操作(默认插槽)。
 * 默认标题「暂无数据」只是兜底:能说清是哪一种空(还没建 / 筛掉了 / 加载失败)、
 * 下一步做什么,就用 title / description / 插槽写出来。
 * icon 走离线 iconify token(斜杠写法,需已在 phIcons/offlineIcon 注册)。
 * size="compact":放在卡片里用的小号空态,图标小一号,不再自带卡片底和边框。
 * ⚠️ 不加投影:好几个页面只把背景和边框清掉(点歌台舞台、影刀面板),
 *    投影清不掉会在彩色底上留一条白线。
 */
defineOptions({ name: "EmptyState" });

withDefaults(
  defineProps<{
    icon?: string;
    title?: string;
    description?: string;
    size?: "default" | "compact";
  }>(),
  {
    title: "暂无数据",
    size: "default"
  }
);
</script>

<template>
  <div :class="['portal-empty', { 'is-compact': size === 'compact' }]">
    <span v-if="icon" class="pe-icon" aria-hidden="true">
      <IconifyIconOffline :icon="icon" />
    </span>
    <div class="pe-title">{{ title }}</div>
    <div v-if="description" class="pe-desc">{{ description }}</div>
    <div v-if="$slots.default" class="pe-actions">
      <slot />
    </div>
  </div>
</template>

<style scoped lang="scss">
.portal-empty {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: center;
  padding: 40px 24px;
  text-align: center;
  background: linear-gradient(
    160deg,
    color-mix(in srgb, var(--surface-panel) 96%, var(--brand-50)),
    var(--surface-panel)
  );
  background-color: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  border-radius: var(--radius-card);
}

.pe-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  margin-bottom: 6px;
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
  border: 1px solid color-mix(in srgb, var(--brand-600) 16%, var(--line));
  border-radius: var(--radius-card);

  :deep(svg) {
    width: 22px;
    height: 22px;
  }
}

.pe-title {
  font-family: var(--font-sans);
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--ink-body);
}

.pe-desc {
  max-width: 42ch;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.pe-actions {
  margin-top: 10px;
}

.portal-empty.is-compact {
  gap: 2px;
  padding: 18px 16px;
  background: none;
  border: 0;
  border-radius: 0;

  .pe-icon {
    width: 32px;
    height: 32px;
    margin-bottom: 4px;
    border-radius: var(--radius-control);

    :deep(svg) {
      width: 18px;
      height: 18px;
    }
  }
}
</style>
