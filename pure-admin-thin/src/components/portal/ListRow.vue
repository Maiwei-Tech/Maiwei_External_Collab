<script setup lang="ts">
/**
 * 细线行 · 质感光影(方案 B) · STYLE.md §5.6
 * 一行一个对象:行首状态圆点(tone)或图标(#leading)+ 标题 + 灰字说明 + 行尾(#trailing)。
 * 相邻两行之间自动画细线;卡片里的列表不再一条一张小卡(§1「卡片里面是平的」)。
 * as="button" 时整行是原生按钮:悬停变底色,默认行尾带 › ;点击直接写 @click。
 * active:选中行(淡蓝底 + 左 2px 蓝条,STYLE.md §4.2),比如右侧详情正在看的那一行。
 * 默认插槽:说明下面再放一行(字段差异、标签组),不限单行、可折行。
 * 列表要有进出场动画时,外面包一层 MotionList。
 */
import { computed } from "vue";

defineOptions({ name: "ListRow" });

const props = withDefaults(
  defineProps<{
    title?: string;
    meta?: string;
    /** 行首圆点的状态色;muted = 空心圆(比如「未设截止」) */
    tone?: "danger" | "warning" | "success" | "brand" | "neutral" | "muted";
    /** div 只读;button 整行可点 */
    as?: "div" | "button";
    /** 可点的行默认带 › ,传 false 去掉 */
    chevron?: boolean;
    /** 选中行 */
    active?: boolean;
  }>(),
  { as: "div", chevron: undefined, active: false }
);

const clickable = computed(() => props.as === "button");
const showChevron = computed(() => props.chevron ?? clickable.value);
</script>

<template>
  <component
    :is="as"
    :type="clickable ? 'button' : undefined"
    :class="['portal-row', { 'is-clickable': clickable, 'is-active': active }]"
  >
    <span
      v-if="tone"
      :class="['prow-dot', `tone-${tone}`]"
      aria-hidden="true"
    />
    <slot name="leading" />
    <span class="prow-main">
      <span class="prow-title">
        <slot name="title">{{ title }}</slot>
      </span>
      <span v-if="meta || $slots.meta" class="prow-meta">
        <slot name="meta">{{ meta }}</slot>
      </span>
      <span v-if="$slots.default" class="prow-extra">
        <slot />
      </span>
    </span>
    <span v-if="$slots.trailing" class="prow-trail">
      <slot name="trailing" />
    </span>
    <IconifyIconOffline
      v-if="showChevron"
      icon="ph/caret-right"
      class="prow-chev"
      aria-hidden="true"
    />
  </component>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.portal-row {
  display: flex;
  gap: 12px;
  align-items: center;
  width: 100%;
  min-width: 0;
  min-height: 52px;
  padding: 9px 16px;
  font: inherit;
  color: inherit;
  text-align: left;
  background: transparent;
  border: 0;
}

.portal-row + .portal-row {
  border-top: 1px solid color-mix(in srgb, var(--line) 72%, transparent);
}

.portal-row.is-clickable {
  cursor: pointer;
  transition: background-color var(--motion-fast) var(--ease-out);

  &:hover {
    background: color-mix(in srgb, var(--brand-600) 4%, transparent);
  }

  &:active {
    background: color-mix(in srgb, var(--brand-600) 7%, transparent);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: -2px;
  }
}

/* 选中行:和表格 / 部门树的选中行同一种样式 */
.portal-row.is-active {
  @include studio.row-active;

  &.is-clickable:hover {
    background: color-mix(in srgb, var(--brand-600) 8%, transparent);
  }
}

.prow-dot {
  flex: none;
  width: 8px;
  height: 8px;
  background: var(--ink-ghost);
  border-radius: 50%;
}

.prow-dot.tone-danger {
  background: var(--danger);
}

.prow-dot.tone-warning {
  background: var(--warning);
}

.prow-dot.tone-success {
  background: var(--success);
}

.prow-dot.tone-brand {
  background: var(--brand-600);
}

.prow-dot.tone-neutral {
  background: var(--ink-faint);
}

.prow-dot.tone-muted {
  background: transparent;
  box-shadow: inset 0 0 0 1.5px var(--ink-ghost);
}

.prow-main {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}

.prow-title {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: var(--text-base);
  font-weight: 500;
  line-height: 1.45;
  color: var(--ink-strong);
  white-space: nowrap;
}

.prow-meta {
  overflow: hidden;
  text-overflow: ellipsis;
  font-size: var(--text-reading);
  line-height: 1.45;
  color: var(--ink-muted);
  white-space: nowrap;
}

.prow-extra {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-top: 4px;
}

.prow-trail {
  display: flex;
  flex: none;
  gap: 8px;
  align-items: center;
}

.prow-chev {
  flex: none;
  font-size: 16px;
  color: var(--ink-ghost);
  transition:
    transform var(--motion-base) var(--ease-out),
    color var(--motion-fast) var(--ease-out);
}

.portal-row.is-clickable:hover .prow-chev {
  color: var(--ink-muted);
  transform: translateX(2px);
}
</style>
