<script setup lang="ts">
/**
 * 单段结果面板 — 中文 / 英文 / Nano Banana prompt 共用。
 *
 * - 头部 mono eyebrow + 标题(中英对照) + 复制按钮
 * - 内容区 pre-wrap 渲染,保留换行
 * - mono prop = true 时正文走 mono 字体(给 Nano Banana prompt 用)
 */
import { ref } from "vue";
import { useClipboard } from "@/composables/useClipboard";

defineProps<{
  eyebrow: string; // "中文卖点" / "ENGLISH" / "NANO BANANA PROMPT"
  text: string;
  mono?: boolean;
  empty?: boolean; // 该段失败时 (text==="") 灰显
  emptyHint?: string;
}>();

const copied = ref(false);
const { copy } = useClipboard();

function copyText(t: string) {
  const ok = copy(t, "已复制到剪贴板");
  if (ok) {
    copied.value = true;
    setTimeout(() => (copied.value = false), 1600);
  }
}
</script>

<template>
  <section class="rp" :class="{ 'is-empty': empty }">
    <header class="rp-head">
      <span class="rp-eyebrow mono">{{ eyebrow }}</span>
      <button
        class="rp-copy mono"
        :disabled="empty || !text"
        @click="copyText(text)"
      >
        <span v-if="copied">✓ 已复制</span>
        <span v-else>复制</span>
      </button>
    </header>
    <div v-if="empty" class="rp-body rp-empty">
      {{ emptyHint || "本段未返回(可重新生成)" }}
    </div>
    <pre v-else class="rp-body" :class="{ 'is-mono': mono }">{{ text }}</pre>
  </section>
</template>

<style scoped lang="scss">
.rp {
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  overflow: hidden;
  &.is-empty {
    background: var(--surface-base);
  }
}
.rp-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 16px;
  background: var(--surface-base);
  border-bottom: 1px solid var(--line);
}
.rp-eyebrow {
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--brand-600);
  font-weight: 600;
}
.rp-copy {
  font-family: var(--font-mono);
  font-size: 12.5px;
  letter-spacing: 0.12em;
  padding: 4px 10px;
  border: 1px solid var(--line);
  background: var(--surface-panel);
  color: var(--ink-strong);
  border-radius: var(--radius-sm);
  cursor: pointer;
  font-weight: 600;
  transition:
    border-color 0.15s,
    color 0.15s;
  &:hover:not(:disabled) {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
  &:disabled {
    opacity: 0.35;
    cursor: not-allowed;
  }
}
.rp-body {
  margin: 0;
  padding: 18px 20px;
  /* BI 红线:核心输出 14px */
  font-size: 14px;
  line-height: 1.75;
  color: var(--ink-strong);
  white-space: pre-wrap;
  word-break: break-word;
  font-family: var(--font-sans);
  &.is-mono {
    font-family: var(--font-mono);
    font-size: 14px;
    line-height: 1.7;
    letter-spacing: 0.005em;
    font-feature-settings:
      "tnum" 1,
      "lnum" 1;
  }
}
.rp-empty {
  color: var(--ink-muted);
  font-size: 13.5px;
  font-style: italic;
}
</style>
