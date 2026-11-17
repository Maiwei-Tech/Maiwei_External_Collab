<script setup lang="ts" generic="T extends string | number">
/**
 * 分段控件 · 质感光影(方案 B) · STYLE.md §5.6
 * 2–5 个互斥选项的切换(视图、时间窗、状态筛选)。选项再多用下拉。
 * 选中是「位置」,用白片 + 细蓝描边表达,不整块填品牌蓝。
 */
defineOptions({ name: "SegmentedControl" });

defineProps<{
  options: ReadonlyArray<{
    label: string;
    value: T;
    /** 选项后的计数,如「启用 121」 */
    count?: number;
    disabled?: boolean;
  }>;
  /** 给读屏的组名,如「状态筛选」 */
  ariaLabel?: string;
}>();

const model = defineModel<T>({ required: true });
</script>

<template>
  <div class="portal-segmented" role="group" :aria-label="ariaLabel">
    <button
      v-for="o in options"
      :key="String(o.value)"
      type="button"
      :class="['pseg-item', { active: o.value === model }]"
      :aria-pressed="o.value === model"
      :disabled="o.disabled"
      @click="model = o.value"
    >
      <span>{{ o.label }}</span>
      <span v-if="o.count !== undefined" class="pseg-count">{{ o.count }}</span>
    </button>
  </div>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.portal-segmented {
  @include studio.toolbar;

  display: inline-flex;
  flex-wrap: wrap;
  max-width: 100%;
}

.pseg-item {
  @include studio.toolbar-item;

  &:disabled {
    cursor: not-allowed;
    opacity: 0.45;
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 1px;
  }
}

.pseg-count {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--ink-muted);
}

.pseg-item.active .pseg-count {
  color: inherit;
}
</style>
