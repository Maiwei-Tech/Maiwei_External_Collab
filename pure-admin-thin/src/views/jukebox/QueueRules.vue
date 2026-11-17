<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";

/** 触屏没有 hover，所以问号也能点开；点页面别处收起。 */
const open = ref(false);
function close() {
  open.value = false;
}
onMounted(() => document.addEventListener("click", close));
onBeforeUnmount(() => document.removeEventListener("click", close));
</script>

<template>
  <span class="rules" :class="{ 'is-open': open }">
    <button
      type="button"
      class="rules-btn"
      aria-label="点歌队列规则"
      aria-describedby="jb-rules-tip"
      @click.stop="open = !open"
    >
      ?
    </button>
    <span id="jb-rules-tip" class="rules-tip" role="tooltip">
      <strong>点歌队列怎么排</strong>
      <ul>
        <!-- 先给结论再给机制：只说「你只占一个位置」，读的人不知道那对自己
             意味着什么，甚至会当成限制而不敢多点。 -->
        <li>
          <b>想点几首点几首</b>，公共队列里你始终只占一个位置，多点不会挤到别人
        </li>
        <li>轮到你时，播<b>「我的」列表里最前面那首</b></li>
        <li>想先听哪首，把它拖到第一位就行</li>
        <li>每人最多存 <b>10 首</b>；正在播的那首会锁住，不能调整</li>
      </ul>
    </span>
  </span>
</template>

<style scoped lang="scss">
.rules {
  position: relative;
  z-index: 40;
  flex: none;
}

/* 幽灵按钮：静止时只是一个淡问号，悬停才长出底色。
   在分段控件旁边不再是「第二个有边框的东西」。 */
.rules-btn {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  /* ⚠️ 不要改回 --ink-faint(#8b93a3)。它在这块底上只有 3.09:1，
     而这是个 13px 的可点控件，WCAG AA 要 4.5:1。--ink-muted 是 6.2:1。
     「淡」靠的是 26px 的尺寸和无边框，不是靠把字调到看不清。 */
  color: var(--ink-muted);
  font: inherit;
  font-size: 13px;
  line-height: 1;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--jb-r-pill);
  transition:
    background 0.15s ease,
    color 0.15s ease;
}

.rules-btn:hover {
  color: var(--ink-strong);
  background: var(--surface-inset, var(--jb-accent-soft));
}

.rules-btn:focus-visible {
  outline: 2px solid var(--jb-accent);
  outline-offset: 2px;
}

.rules-tip {
  position: absolute;
  top: 30px;
  right: 0;
  z-index: 40;
  width: 272px;
  padding: 12px 14px;
  visibility: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 12px;
  box-shadow: var(--jb-panel-shadow, 0 12px 34px rgb(16 24 40 / 16%));
  opacity: 0;
  transform: translateY(-4px);
  transition:
    opacity 0.16s ease,
    transform 0.16s ease,
    visibility 0.16s;
}

.rules:hover .rules-tip,
.rules:focus-within .rules-tip,
.rules.is-open .rules-tip {
  visibility: visible;
  opacity: 1;
  transform: none;
}

.rules-tip strong {
  display: block;
  margin-bottom: 7px;
  color: var(--ink-strong);
  font-weight: 600;
  font-size: 12.5px;
}

.rules-tip ul {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin: 0;
  padding-left: 16px;
}

.rules-tip li {
  color: var(--ink-muted);
  font-size: 12.5px;
  line-height: 1.55;
}

.rules-tip li b {
  color: var(--ink-strong);
  font-weight: 500;
}

@media (width <= 760px) {
  .rules-tip {
    right: auto;
    left: 0;
    width: min(272px, calc(100vw - 64px));
  }
}

@media (prefers-reduced-motion: reduce) {
  .rules-tip {
    transition: none;
  }
}
</style>
