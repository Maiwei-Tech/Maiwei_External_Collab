<script setup lang="ts">
import type { FieldOrigin } from "../calculatorForm";

defineProps<{
  label: string;
  unit?: string;
  origin: FieldOrigin;
  hint?: string;
}>();
</script>

<template>
  <el-form-item class="origin-item" :class="`is-${origin}`">
    <template #label>
      <span class="origin-label">
        <span
          >{{ label }} <em v-if="unit">{{ unit }}</em></span
        >
        <el-tooltip
          placement="top"
          :content="
            origin === 'system'
              ? '系统预填，可手动修改'
              : '人工填写或已手动修改'
          "
        >
          <IconifyIconOffline
            class="origin-icon"
            :icon="origin === 'system' ? 'ph:sparkle' : 'ph:pencil-simple-line'"
          />
        </el-tooltip>
        <el-tooltip v-if="hint" placement="top" :content="hint">
          <IconifyIconOffline class="hint-icon" icon="ph/info" />
        </el-tooltip>
      </span>
    </template>
    <slot />
  </el-form-item>
</template>

<style scoped lang="scss">
.origin-label {
  display: inline-flex;
  gap: 4px;
  align-items: center;

  em {
    color: var(--ink-faint);
    font-family: var(--font-mono);
    font-size: var(--text-xs);
    font-style: normal;
  }
}

.origin-icon,
.hint-icon {
  flex: 0 0 auto;
  cursor: help;
}

.origin-icon {
  color: var(--ink-ghost);
}

.hint-icon {
  color: var(--ink-faint);
}

.origin-item.is-system {
  :deep(.el-input__wrapper) {
    background: color-mix(in srgb, var(--brand-600) 5%, var(--surface-panel));
    box-shadow: 0 0 0 1px color-mix(in srgb, var(--brand-600) 22%, var(--line))
      inset;
  }

  .origin-icon {
    color: var(--brand-600);
  }
}
</style>
