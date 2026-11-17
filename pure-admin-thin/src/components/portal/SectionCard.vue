<script setup lang="ts">
/**
 * 区块卡片 · 质感光影(方案 B) · STYLE.md §5.6
 * 页面里的一块内容:可选标题行(标题 + 灰副标题 + 右侧 extra 插槽)+ 正文 + 可选 footer 插槽。
 *
 * variant:
 *   default 普通卡(浅渐变 + 顶部高光 + 柔影)
 *   strong  主承载面,面板圆角 + 深一档投影;一页最多一两块
 *   plain   嵌在别的卡里时用:只有底色和细线,不叠投影
 * flush:正文不留左右内边距,给贴边的表格 / 列表用。
 * #title 插槽:标题里要放帮助问号、计数这类东西时用,纯文字标题照旧传 title。
 */
defineOptions({ name: "SectionCard" });

withDefaults(
  defineProps<{
    title?: string;
    subtitle?: string;
    variant?: "default" | "strong" | "plain";
    flush?: boolean;
  }>(),
  { variant: "default", flush: false }
);
</script>

<template>
  <section :class="['portal-section-card', `is-${variant}`]">
    <header v-if="title || $slots.title || $slots.extra" class="psc-head">
      <div class="psc-titles">
        <h3 v-if="title || $slots.title" class="psc-title">
          <slot name="title">{{ title }}</slot>
        </h3>
        <span v-if="subtitle" class="psc-sub">{{ subtitle }}</span>
      </div>
      <div v-if="$slots.extra" class="psc-extra">
        <slot name="extra" />
      </div>
    </header>
    <div :class="['psc-body', { 'is-flush': flush }]">
      <slot />
    </div>
    <footer v-if="$slots.footer" class="psc-foot">
      <slot name="footer" />
    </footer>
  </section>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.portal-section-card {
  display: flex;
  flex-direction: column;
  min-width: 0;

  /* clip 而不是 hidden:不生成滚动容器,里面的 sticky 表头照常吸顶 */
  overflow: clip;
}

.is-default {
  @include studio.card;
}

.is-strong {
  @include studio.card-strong;
}

.is-plain {
  background: var(--surface-panel);
  border: 1px solid color-mix(in srgb, var(--line) 82%, transparent);
  border-radius: var(--radius-card);
}

.psc-head {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  align-items: center;
  padding: 14px 16px 0;
}

.psc-titles {
  display: flex;
  flex: 1 1 auto;
  flex-wrap: wrap;
  gap: 2px 10px;
  align-items: baseline;
  min-width: 0;
}

.psc-title {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
  line-height: 1.4;
  color: var(--ink-strong);
}

.psc-sub {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.psc-extra {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin-left: auto;
}

.psc-body {
  min-width: 0;
  padding: 14px 16px 16px;
}

.psc-body.is-flush {
  padding: 10px 0 0;
}

.psc-body.is-flush:first-child {
  padding-top: 0;
}

.psc-foot {
  padding: 12px 16px;
  border-top: 1px solid color-mix(in srgb, var(--line) 86%, transparent);
}
</style>
