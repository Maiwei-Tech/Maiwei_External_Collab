<script setup lang="ts">
/**
 * 迈为科技品牌组合标识。
 * 左:logo svg · 右:字标 MAIWEI + 细线 + 子标 CROSS-BORDER COMMERCE
 * 变体:compact 只显示 logo + 「M」简字
 */
interface Props {
  variant?: "full" | "compact";
  size?: number;
}
const props = withDefaults(defineProps<Props>(), {
  variant: "full",
  size: 28
});
</script>

<template>
  <div
    class="brand-logo"
    :class="variant"
    :style="{ '--mark': props.size + 'px' }"
  >
    <img src="/logo.svg" alt="迈为科技" class="mark" />
    <template v-if="variant === 'full'">
      <div class="wordmark">
        <div class="primary">MAIWEI</div>
        <div class="rule" />
        <div class="secondary">迈为科技 · CROSS-BORDER</div>
      </div>
    </template>
  </div>
</template>

<style scoped lang="scss">
.brand-logo {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  user-select: none;
}
.mark {
  width: var(--mark);
  height: var(--mark);
  display: block;
  /* Logo 是蓝色矢量,深色模式下反色 */
  :deep(html.dark) & {
    filter: brightness(1.15);
  }
}
.wordmark {
  display: flex;
  flex-direction: column;
  line-height: 1;
}
.primary {
  font-family: var(--font-sans);
  font-weight: 600;
  font-size: 15px;
  letter-spacing: 0.14em;
  color: var(--ink-strong);
}
.rule {
  width: 100%;
  height: 1px;
  background: var(--brand-600);
  margin: 4px 0 3px;
}
.secondary {
  font-family: var(--font-mono);
  font-size: 9px;
  font-weight: 500;
  letter-spacing: 0.2em;
  color: var(--ink-faint);
}
</style>
