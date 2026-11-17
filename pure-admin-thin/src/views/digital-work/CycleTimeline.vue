<script setup lang="ts">
import { computed } from "vue";
import type { CycleTimes } from "@/api/digital-work";
import { duration } from "./cycleTimes";
const props = defineProps<{ cycle: CycleTimes; status: string }>();
const stages = computed(() => [
  {
    key: "intake",
    phases: ["intake"],
    title: "需求提交",
    action: "等待分配",
    seconds: props.cycle.seconds.intake
  },
  {
    key: "development",
    phases: ["preparation", "development"],
    title: "需求对接 / 开发",
    action: "含开工准备、开发与返工",
    seconds:
      (props.cycle.seconds.preparation || 0) +
      (props.cycle.seconds.development || 0)
  },
  {
    key: "feedback",
    phases: ["feedback"],
    title: "交付验收",
    action: "测试 / 反馈",
    seconds: props.cycle.seconds.feedback
  }
]);
</script>
<template>
  <div class="lifecycle" aria-label="需求生命周期及阶段耗时">
    <ol class="node-line">
      <li
        v-for="stage in stages"
        :key="stage.key"
        class="node"
        :class="{ current: stage.phases.includes(cycle.current_phase || '') }"
        :aria-current="
          stage.phases.includes(cycle.current_phase || '') ? 'step' : undefined
        "
      >
        <div class="node-marker" aria-hidden="true" />
        <strong class="node-title">{{ stage.title }}</strong>
        <div class="interval">
          <span>{{ stage.action }}</span>
          <strong>{{
            !cycle.complete && !stage.seconds
              ? "记录缺失"
              : stage.seconds
                ? duration(stage.seconds)
                : "暂无耗时"
          }}</strong>
          <span
            v-if="stage.phases.includes(cycle.current_phase || '')"
            class="current-note"
            >当前阶段 · 本轮 {{ duration(cycle.current_seconds) }}</span
          >
          <span v-else class="interval-note">阶段累计</span>
        </div>
      </li>
      <li class="node terminal" :class="{ finished: status === 'done' }">
        <div class="node-marker" aria-hidden="true" />
        <strong class="node-title">反馈完成</strong>
        <div class="interval">
          <span>{{
            status === "done"
              ? "已归档"
              : status === "cancelled"
                ? "已取消 · 流程终止"
                : "尚未完成"
          }}</span>
        </div>
      </li>
    </ol>
    <div class="cycle-notes">
      <span v-if="cycle.current_phase === 'supplement'" class="current-note"
        >当前退回补充需求 · 本轮 {{ duration(cycle.current_seconds) }}</span
      >
      <span
        >需求补充累计：{{
          !cycle.complete && !cycle.seconds.supplement
            ? "记录缺失"
            : duration(cycle.seconds.supplement)
        }}</span
      >
      <span>返工按对应阶段累计 · 自然经过时间</span>
      <span v-if="!cycle.complete">历史节点不完整，仅展示已记录耗时。</span>
    </div>
  </div>
</template>
<style scoped>
.lifecycle {
  padding: 24px;
  color: var(--ink-strong);
  font-size: var(--text-md);
}
.node-line {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr)) minmax(110px, 0.65fr);
  list-style: none;
  padding: 0;
  margin: 0;
}
.node {
  position: relative;
  padding-right: 20px;
  min-width: 0;
}
.node:not(:last-child)::before {
  content: "";
  position: absolute;
  top: 7px;
  left: 18px;
  right: 4px;
  height: 2px;
  background: var(--line-strong);
}
.node-marker {
  position: relative;
  width: 16px;
  height: 16px;
  border: 2px solid var(--line-strong);
  border-radius: 50%;
  background: var(--surface-panel);
  margin-bottom: 14px;
}
.node-title {
  display: block;
  line-height: 1.5;
}
.interval {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  padding: 14px 0 20px;
  color: var(--ink-muted);
  font-size: var(--text-base);
}
.interval > strong {
  color: var(--ink-strong);
  font-size: var(--text-lg);
  font-variant-numeric: tabular-nums;
}
.current .node-marker {
  border-color: var(--brand-600);
  background: var(--brand-600);
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--brand-600) 12%, transparent);
}
.current::before {
  background: var(--brand-600) !important;
}
.current .node-title,
.current-note {
  color: var(--brand-600);
}
.finished .node-marker {
  border-color: var(--success);
  background: var(--success);
}
.cycle-notes {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 24px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  color: var(--ink-muted);
  font-size: var(--text-base);
}
@media (max-width: 900px) {
  .node-line {
    display: block;
  }
  .node {
    padding: 0 0 20px 32px;
  }
  .node-marker {
    position: absolute;
    left: 0;
    top: 4px;
  }
  .node:not(:last-child)::before {
    left: 7px;
    top: 24px;
    bottom: 0;
    right: auto;
    width: 2px;
    height: auto;
  }
  .interval {
    padding-bottom: 0;
  }
}
</style>
