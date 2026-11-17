<script setup lang="ts">
/**
 * 常驻提示条 · 质感光影(方案 B) · STYLE.md §4.3「边界要常驻」/ §5.6
 * 浅色整条 + 16px 图标 + ≥13.5px 正文:结果没真的生效、有待处理的差异、账号有风险这类
 * 「要一直看得见」的提示。不用 toast、不靠 tooltip。
 * - tone:warning(默认,浅黄)/ info(浅蓝)/ danger(浅红)
 * - title 一句话结论;description 或默认插槽写细节;#actions 放操作(次按钮 / 文字链接)
 */
defineOptions({ name: "NoticeBar" });

withDefaults(
  defineProps<{
    tone?: "warning" | "info" | "danger";
    title?: string;
    description?: string;
    stacked?: boolean;
  }>(),
  { tone: "warning" }
);
</script>

<template>
  <div
    :class="['portal-notice', `tone-${tone}`, { 'is-stacked': stacked }]"
    role="status"
  >
    <IconifyIconOffline
      :icon="tone === 'info' ? 'ph/info' : 'ph/warning'"
      class="pn-icon"
      aria-hidden="true"
    />
    <span class="pn-main">
      <span v-if="title" class="pn-title">{{ title }}</span>
      <span v-if="description || $slots.default" class="pn-desc">
        <slot>{{ description }}</slot>
      </span>
    </span>
    <span v-if="$slots.actions" class="pn-actions">
      <slot name="actions" />
    </span>
  </div>
</template>

<style scoped lang="scss">
.portal-notice {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 12px;
  align-items: center;
  padding: 10px 14px;
  font-size: var(--text-reading);
  color: var(--ink-body);
  background: var(--pn-bg);
  border: 1px solid color-mix(in srgb, var(--pn-dot) 24%, transparent);
  border-radius: var(--radius-card);
}

.tone-warning {
  --pn-bg: var(--warning-bg);
  --pn-dot: var(--warning);
  --pn-ink: var(--warning-ink);
}

.tone-info {
  --pn-bg: color-mix(in srgb, var(--brand-600) 7%, var(--surface-panel));
  --pn-dot: var(--brand-600);
  --pn-ink: var(--brand-ink);
}

.tone-danger {
  --pn-bg: var(--danger-bg);
  --pn-dot: var(--danger);
  --pn-ink: var(--danger-ink);
}

.pn-icon {
  flex: none;
  font-size: 16px;
  color: var(--pn-ink);
}

.pn-main {
  display: flex;
  flex: 1 1 18em;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: baseline;
  min-width: 0;
}

.pn-title {
  font-weight: 600;
  color: var(--ink-strong);
}

.pn-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-left: auto;

  :deep(.el-button + .el-button) {
    margin-left: 0;
  }
}
.is-stacked {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: start;

  .pn-main {
    flex-direction: column;
    flex-wrap: nowrap;
    gap: 8px;
    align-items: stretch;
  }

  .pn-desc {
    min-width: 0;
    overflow-wrap: anywhere;
  }

  .pn-actions {
    margin-left: 0;
  }
}

@media (max-width: 640px) {
  .is-stacked {
    grid-template-columns: auto minmax(0, 1fr);

    .pn-actions {
      grid-column: 2;
    }
  }
}
</style>
