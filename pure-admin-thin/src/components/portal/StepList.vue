<script setup lang="ts">
/**
 * 步骤进度 · 质感光影(方案 B) · STYLE.md §5.6
 * 几步有先后的长任务(从飞书同步、以后的批量导入这类):每步一个圆点 + 标题 + 状态标签 + 说明,
 * 上一步完成时连线从上往下填成绿色。
 *
 *   <StepList :steps="[{ key: 'pull', title: '拉取飞书通讯录', status: 'run' }, …]">
 *     <template #pull="{ step }">已用 0:18</template>
 *   </StepList>
 *
 * - status:wait 等待 / run 进行中 / done 已完成 / fail 失败 / unknown 结果未知 / skip 没有执行
 * - 每一步一个同名插槽(按 key),放计时、结果数字;不写插槽就显示 desc(失败时红字)。
 * - 只显示真的知道的状态:后端不回报中间进度时,别把「进行中」往后推,也别画百分比。
 * 进行中的转圈在「减少动态效果」时停转;勾 / 叉出现走 motion-pop(动效件,index.scss 的 --m-pop)。
 */
import StatusBadge from "./StatusBadge.vue";

defineOptions({ name: "StepList" });

export type StepStatus = "wait" | "run" | "done" | "fail" | "unknown" | "skip";

export interface StepItem {
  key: string;
  title: string;
  status: StepStatus;
  desc?: string;
}

defineProps<{ steps: StepItem[] }>();

const STATUS: Record<
  StepStatus,
  {
    tone: "neutral" | "brand" | "success" | "danger" | "warning";
    text: string;
  }
> = {
  wait: { tone: "neutral", text: "等待" },
  run: { tone: "brand", text: "进行中" },
  done: { tone: "success", text: "已完成" },
  fail: { tone: "danger", text: "失败" },
  unknown: { tone: "warning", text: "结果未知" },
  skip: { tone: "neutral", text: "没有执行" }
};

const NODE_ICON: Partial<Record<StepStatus, string>> = {
  done: "ph/check",
  fail: "ph/x",
  unknown: "ri/question-line"
};
</script>

<template>
  <ol class="portal-steps">
    <li
      v-for="(s, i) in steps"
      :key="s.key"
      :class="['pstep', `is-${s.status}`]"
      :aria-current="s.status === 'run' ? 'step' : undefined"
    >
      <span class="pstep-node" aria-hidden="true">
        <IconifyIconOffline
          v-if="NODE_ICON[s.status]"
          :key="s.status"
          :icon="NODE_ICON[s.status]"
          class="pstep-icon"
        />
        <template v-else>{{ i + 1 }}</template>
      </span>
      <div class="pstep-main">
        <div class="pstep-head">
          <span class="pstep-title">{{ s.title }}</span>
          <StatusBadge :tone="STATUS[s.status].tone">{{
            STATUS[s.status].text
          }}</StatusBadge>
        </div>
        <slot :name="s.key" :step="s">
          <div
            v-if="s.desc"
            :class="['pstep-desc', { 'is-error': s.status === 'fail' }]"
          >
            {{ s.desc }}
          </div>
        </slot>
      </div>
    </li>
  </ol>
</template>

<style scoped lang="scss">
.portal-steps {
  display: grid;
  padding: 0;
  margin: 0;
  list-style: none;
}

.pstep {
  position: relative;
  display: grid;
  grid-template-columns: 28px minmax(0, 1fr);
  column-gap: 12px;
  padding-bottom: 20px;

  &:last-child {
    padding-bottom: 0;
  }

  /* 和下一步之间的连线:灰底一根,完成时上面再盖一根绿的,从上往下填 */
  &::before,
  &::after {
    position: absolute;
    top: 32px;
    bottom: 4px;
    left: 13px;
    width: 2px;
    content: "";
    border-radius: 1px;
  }

  &::before {
    background: var(--line);
  }

  &::after {
    background: var(--success);
    transform: scaleY(0);
    transform-origin: top;
    transition: transform var(--motion-slow) var(--ease-out);
  }

  &.is-done::after {
    transform: scaleY(1);
  }

  &:last-child::before,
  &:last-child::after {
    display: none;
  }
}

.pstep-node {
  position: relative;
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  font-weight: 600;
  line-height: 1;
  color: var(--ink-faint);
  background: var(--surface-panel);
  border-radius: 50%;
  box-shadow: inset 0 0 0 2px var(--line-strong);
}

.pstep-icon {
  font-size: 16px;
  animation: motion-pop 320ms var(--ease-spring) both;
}

.is-run .pstep-node {
  color: var(--brand-ink);
  box-shadow: inset 0 0 0 2px
    color-mix(in srgb, var(--brand-600) 22%, transparent);

  &::after {
    position: absolute;
    inset: 0;
    content: "";
    border: 2px solid transparent;
    border-top-color: var(--brand-600);
    border-right-color: var(--brand-600);
    border-radius: 50%;
    animation: pstep-spin 900ms linear infinite;
  }
}

@keyframes pstep-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .is-run .pstep-node::after {
    animation: none;
  }
}

.is-done .pstep-node {
  color: var(--ink-0);
  background: var(--success);
  box-shadow: none;
}

.is-fail .pstep-node {
  color: var(--ink-0);
  background: var(--danger);
  box-shadow: none;
}

.is-unknown .pstep-node {
  color: var(--warning-ink);
  background: var(--warning-bg);
  box-shadow: inset 0 0 0 2px
    color-mix(in srgb, var(--warning) 40%, transparent);
}

.is-skip .pstep-node {
  color: var(--ink-ghost);
  box-shadow: inset 0 0 0 2px var(--line);
}

.pstep-main {
  display: grid;
  gap: 4px;
  min-width: 0;
  padding-top: 3px;
}

.pstep-head {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  align-items: center;
}

.pstep-title {
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--ink-strong);
}

.is-skip .pstep-title {
  color: var(--ink-muted);
}

.pstep-desc {
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);

  &.is-error {
    color: var(--danger-ink);
  }
}
</style>
