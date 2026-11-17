<script setup lang="ts">
/**
 * 统一 KPI 指标卡 · 质感光影(方案 B) · STYLE.md §5.6
 * label(灰) + 大等宽数字(可带单位) + 可选涨跌徽章 + 可选副说明。
 * tone 只在「这个数本身就是状态」时用(紧急补货 18、异常 3);普通数保持正文色。
 * 放在 <MetricGrid plain> 里时自动变平:不画卡片框,用细竖线和邻居分开。
 * animate:数字走动效件 ③(首次从 0 滚起,之后旧值滚到新值),value 必须是数字;
 * 要带单位格式就传 format(见 AnimatedNumber 的说明:单位按终值定)。
 * clickable:整张卡变成按钮,当筛选用(点「默认密码 3」= 只看这 3 人),按压走动效件 ②(缩得更轻);
 * active:当前筛选,蓝描边 + 蓝色标签。只在不画卡片框的 plain 网格之外用。
 * ⚠️ 内部类名(portal-metric / pm-*)有多个页面用 :deep 覆盖,改样式别改名。
 */
import { computed, inject } from "vue";
import DeltaBadge from "./DeltaBadge.vue";
import AnimatedNumber from "./AnimatedNumber.vue";
import { metricGridPlainKey } from "./metricGrid";

defineOptions({ name: "MetricCard" });

withDefaults(
  defineProps<{
    label: string;
    /** 已注册的离线图标 token；用于提醒类别 */
    icon?: string;
    value: string | number;
    unit?: string;
    caption?: string;
    tone?: "default" | "brand" | "success" | "warning" | "danger";
    /** 变化量(正数为上升),不传则不显示涨跌徽章 */
    delta?: number | null;
    /** 变化量单位:"%"(默认)/ "pt" / "" */
    deltaUnit?: string;
    /** 越高越好 "up"(默认)/ 越低越好 "down" */
    better?: "up" | "down";
    /** 徽章右侧的灰字,如「环比」「比近 7 日均值」 */
    deltaNote?: string;
    /** 数字值的显示格式;不传就原样显示 */
    format?: (n: number) => string;
    /** 数字过渡(动效件 ③) */
    animate?: boolean;
    /** 整张卡是按钮(当筛选用) */
    clickable?: boolean;
    /** 当前选中的筛选 */
    active?: boolean;
  }>(),
  {
    tone: "default",
    delta: null,
    deltaUnit: "%",
    better: "up",
    deltaNote: "",
    format: undefined,
    animate: false,
    clickable: false,
    active: false
  }
);

const gridPlain = inject(metricGridPlainKey, undefined);
const plain = computed(() => gridPlain?.value ?? false);
</script>

<template>
  <component
    :is="clickable ? 'button' : 'div'"
    :type="clickable ? 'button' : undefined"
    :aria-pressed="clickable ? active : undefined"
    :class="[
      'portal-metric',
      `tone-${tone}`,
      { 'is-plain': plain, 'is-clickable': clickable, 'is-active': active }
    ]"
  >
    <div class="pm-label">
      <IconifyIconOffline v-if="icon" :icon="icon" aria-hidden="true" />
      {{ label }}
    </div>
    <div class="pm-value">
      <span class="pm-num">
        <AnimatedNumber
          v-if="animate && typeof value === 'number'"
          :value="value"
          :format="format"
        />
        <template v-else>{{
          typeof value === "number" && format ? format(value) : value
        }}</template>
      </span>
      <span v-if="unit" class="pm-unit">{{ unit }}</span>
    </div>
    <div v-if="delta !== null && delta !== undefined" class="pm-delta">
      <DeltaBadge :value="delta" :unit="deltaUnit" :better="better" />
      <span v-if="deltaNote">{{ deltaNote }}</span>
    </div>
    <div v-if="caption" class="pm-caption">{{ caption }}</div>
  </component>
</template>

<style scoped lang="scss">
@use "@/style/studio-mixins" as studio;

.portal-metric {
  @include studio.card;

  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding: 14px 16px;
}

/* 当筛选用:整张卡是按钮 */
.portal-metric.is-clickable {
  @include studio.press-surface($scale: studio.$press-gentle);

  width: 100%;
  font: inherit;
  color: inherit;
  text-align: left;
  cursor: pointer;

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

.portal-metric.is-active {
  border-color: color-mix(in srgb, var(--brand-600) 50%, transparent);
  box-shadow:
    inset 0 1px 0 var(--studio-topline),
    0 0 0 3px color-mix(in srgb, var(--brand-600) 14%, transparent),
    0 10px 28px color-mix(in srgb, var(--ink-900) 6%, transparent);

  .pm-label {
    font-weight: 600;
    color: var(--brand-ink);
  }

  /* 悬停抬起时保留选中圈 */
  &.is-clickable:hover {
    box-shadow:
      inset 0 1px 0 var(--studio-lift-topline),
      0 0 0 3px color-mix(in srgb, var(--brand-600) 14%, transparent),
      0 14px 28px color-mix(in srgb, var(--ink-900) 13%, transparent);
  }
}

/* MetricGrid plain 里:去掉卡片框,左侧 1px 竖线和邻居分开(第一列那根由容器裁掉) */
.portal-metric.is-plain {
  gap: 4px;
  padding: 2px 16px;
  background: none;
  border: 0;
  border-radius: 0;
  box-shadow: -1px 0 0 0 color-mix(in srgb, var(--line) 90%, transparent);
}

.pm-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.is-plain .pm-label {
  font-size: var(--text-sm);
}

.pm-value {
  display: flex;
  gap: 4px;
  align-items: baseline;
}

.pm-num {
  font-family: var(--font-mono);
  font-size: var(--text-xl);
  font-weight: 600;
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
  line-height: 1.15;
  color: var(--ink-strong);
  letter-spacing: -0.01em;
}

.pm-unit {
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.pm-delta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
  font-size: var(--text-sm);
  color: var(--ink-muted);
}

.pm-caption {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

/* 主数字当字用:一律取 *-ink(白底 ≥ 4.5:1),不用点色 --warning 等 */
.tone-brand .pm-num {
  color: var(--brand-ink);
}

.tone-success .pm-num {
  color: var(--success-ink);
}

.tone-warning .pm-num {
  color: var(--warning-ink);
}

.tone-danger .pm-num {
  color: var(--danger-ink);
}
</style>
