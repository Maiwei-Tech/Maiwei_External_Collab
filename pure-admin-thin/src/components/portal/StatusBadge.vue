<script setup lang="ts">
/**
 * 状态标签 · 质感光影(方案 B) · STYLE.md §5.6
 * 一个状态一个标签:圆点 + 文字,颜色永远和文字一起出现,不单靠颜色表达。
 * tone:success 完成 / 达标,warning 待处理 / 有风险,danger 异常 / 亏损,
 *       brand 进行中 / 当前,neutral 未开始 / 已停用。
 * 文字取 --*-ink(白底 ≥ 4.5:1),圆点和描边取点色。
 */
defineOptions({ name: "StatusBadge" });

withDefaults(
  defineProps<{
    tone?: "success" | "warning" | "danger" | "brand" | "neutral";
    /** 是否显示前面的圆点 */
    dot?: boolean;
  }>(),
  { tone: "neutral", dot: true }
);
</script>

<template>
  <span :class="['portal-status', `tone-${tone}`]">
    <i v-if="dot" class="pst-dot" aria-hidden="true" />
    <slot />
  </span>
</template>

<style scoped lang="scss">
.portal-status {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 0 8px;
  font-family: var(--font-sans);
  font-size: var(--text-sm);
  font-weight: 600;
  line-height: 1.7;
  color: var(--pst-ink);
  white-space: nowrap;
  background: var(--pst-bg);
  border: 1px solid color-mix(in srgb, var(--pst-dot) 26%, transparent);
  border-radius: var(--radius-md);
}

.pst-dot {
  flex: none;
  width: 6px;
  height: 6px;
  background: var(--pst-dot);
  border-radius: 50%;
}

.tone-success {
  --pst-dot: var(--success);
  --pst-ink: var(--success-ink);
  --pst-bg: var(--success-bg);
}

.tone-warning {
  --pst-dot: var(--warning);
  --pst-ink: var(--warning-ink);
  --pst-bg: var(--warning-bg);
}

.tone-danger {
  --pst-dot: var(--danger);
  --pst-ink: var(--danger-ink);
  --pst-bg: var(--danger-bg);
}

.tone-brand {
  --pst-dot: var(--brand-600);
  --pst-ink: var(--brand-ink);
  --pst-bg: color-mix(in srgb, var(--brand-600) 10%, var(--surface-panel));
}

.tone-neutral {
  --pst-dot: var(--ink-faint);
  --pst-ink: var(--ink-body);
  --pst-bg: var(--surface-sunken);
}
</style>
